package com.xxtcracked.neo.runtime

import android.app.NotificationManager
import android.content.ContentValues
import android.content.Context
import android.os.Build
import android.os.Environment
import android.os.Process
import android.provider.MediaStore
import androidx.webkit.WebViewCompat
import com.xxtcracked.neo.BuildConfig
import java.io.File
import java.io.RandomAccessFile
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

data class LogExportResult(
    val displayPath: String,
    val fileName: String,
    val sizeBytes: Long,
)

/**
 * Unified 2 MB ring-buffer logger and single-file exporter for xxtcracked.
 *
 * ALL runtime logs (App/UI/Navigation events, WebView JS console, Crash & Exit reports,
 * and Python backend / EventBus / StudyV2 logs) are stored in ONE single file:
 *   `<userDataRoot>/data/logs/app.log`
 * capped strictly at 2 MB (oldest front lines are overwritten once size exceeds 2 MB).
 *
 * Exporting writes ONE single file into the public Android Download/ folder.
 */
object DebugLogExporter {
    private const val MAX_UNIFIED_LOG_BYTES = 2 * 1024 * 1024L // 2 MB strict ring cap
    private const val TRIM_TARGET_BYTES = (MAX_UNIFIED_LOG_BYTES * 9L) / 10L // keep newest ~1.8 MB on wrap
    private const val MAX_LOGCAT_LINES = 2000

    @Volatile
    private var unifiedLogFile: File? = null
    private val logFileLock = Any()

    fun getUnifiedLogFile(context: Context): File {
        val root = PythonBackendManager.resolveUserDataRoot(context)
        val logsDir = File(root, "data/logs").apply { mkdirs() }
        return File(logsDir, "app.log")
    }

    fun initRealtimeDiagLog(context: Context) {
        runCatching {
            val root = PythonBackendManager.resolveUserDataRoot(context)
            val logsDir = File(root, "data/logs").apply { mkdirs() }
            // Clean up legacy split log files so only data/logs/app.log exists
            listOf(
                File(logsDir, "startup_diag.log"),
                File(logsDir, "android_runtime_full.log"),
                File(root, "exit_reasons.txt"),
                File(root, "crash_last.txt"),
            ).forEach { legacy ->
                runCatching { if (legacy.isFile) legacy.delete() }
            }

            val f = File(logsDir, "app.log")
            val ts = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(Date())
            val wvInfo = runCatching {
                WebViewCompat.getCurrentWebViewPackage(context)?.let { "${it.packageName} ${it.versionName}" }
            }.getOrNull() ?: "unknown"
            synchronized(logFileLock) {
                unifiedLogFile = f
                appendLocked(
                    f,
                    "\n=== xxtcracked Session Start ($ts) ===\n" +
                        "Device : ${Build.MANUFACTURER} ${Build.MODEL} (${Build.DEVICE})\n" +
                        "Android: ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})\n" +
                        "WebView: $wvInfo\n",
                )
            }
        }
    }

    private fun trimFrontToLimitLocked(file: File) {
        if (!file.isFile) return
        val len = file.length()
        if (len <= MAX_UNIFIED_LOG_BYTES) return
        val target = TRIM_TARGET_BYTES.toInt()
        val tailBytes = RandomAccessFile(file, "r").use { raf ->
            val skip = (len - target).coerceAtLeast(0L)
            raf.seek(skip)
            val buf = ByteArray(target)
            val read = raf.read(buf)
            if (read <= 0) ByteArray(0) else buf.copyOf(read)
        }
        // Align to first newline after cut point so we never leave a broken UTF-8 character or half-line
        var startIdx = 0
        for (i in tailBytes.indices) {
            if (tailBytes[i] == '\n'.code.toByte()) {
                if (i + 1 < tailBytes.size) {
                    startIdx = i + 1
                }
                break
            }
        }
        if (startIdx == 0) {
            while (startIdx < tailBytes.size && (tailBytes[startIdx].toInt() and 0xC0) == 0x80) {
                startIdx++
            }
        }
        val trimmed = if (startIdx > 0 && startIdx < tailBytes.size) {
            tailBytes.copyOfRange(startIdx, tailBytes.size)
        } else {
            tailBytes
        }
        file.writeBytes(trimmed)
    }

    private fun appendLocked(file: File, text: String) {
        file.parentFile?.mkdirs()
        file.appendText(text, Charsets.UTF_8)
        if (file.length() > MAX_UNIFIED_LOG_BYTES) {
            trimFrontToLimitLocked(file)
        }
    }

    private fun appendUnifiedText(text: String) {
        val f = unifiedLogFile ?: return
        runCatching {
            synchronized(logFileLock) {
                appendLocked(f, text)
            }
        }
    }

    private fun nowTimeStamp(): String = SimpleDateFormat("HH:mm:ss.SSS", Locale.US).format(Date())

    fun recordWebConsole(source: String, level: String, message: String) {
        val line = "${nowTimeStamp()} [WEB/$source/$level] ${sanitizeLine(message.take(1200))}\n"
        appendUnifiedText(line)
    }

    fun recordAppEvent(tag: String, message: String) {
        val line = "${nowTimeStamp()} [APP/$tag] ${sanitizeLine(message.take(1500))}\n"
        appendUnifiedText(line)
    }

    fun recordBlock(context: Context, tag: String, block: String) {
        runCatching {
            val f = unifiedLogFile ?: getUnifiedLogFile(context).also { unifiedLogFile = it }
            val ts = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(Date())
            val sanitized = block.lineSequence().joinToString("\n") { sanitizeLine(it) }
            synchronized(logFileLock) {
                appendLocked(f, "\n--- [$tag] ($ts) ---\n$sanitized\n")
            }
        }
    }

    private fun readTailUtf8(file: File, maxBytes: Int): String {
        if (!file.isFile) return ""
        val len = file.length()
        if (len <= maxBytes) {
            return file.readText(Charsets.UTF_8)
        }
        return RandomAccessFile(file, "r").use { raf ->
            val skip = (len - maxBytes).coerceAtLeast(0L)
            raf.seek(skip)
            val buf = ByteArray(maxBytes)
            val read = raf.read(buf)
            if (read <= 0) return@use ""
            val text = String(buf, 0, read, Charsets.UTF_8)
            val firstNl = text.indexOf('\n')
            val clean = if (firstNl >= 0 && firstNl + 1 < text.length) text.substring(firstNl + 1) else text
            "... [truncated earlier ${skip / 1024} KB] ...\n$clean"
        }
    }

    fun buildDiagnosticReport(context: Context): String {
        val sb = StringBuilder(256 * 1024)
        val nowStr = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(Date())
        val webViewPkg = runCatching { WebViewCompat.getCurrentWebViewPackage(context) }.getOrNull()
        val canPromote = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.BAKLAVA) {
            context.getSystemService(NotificationManager::class.java)?.canPostPromotedNotifications() ?: false
        } else {
            false
        }
        val live = PythonBackendManager.liveState.value
        val browserMode = PythonBackendManager.chaoxingController?.browserMode?.value?.name ?: "UNKNOWN"
        val activeUa = PythonBackendManager.chaoxingController?.getCurrentUserAgent().orEmpty().ifBlank { "unknown" }

        sb.appendLine("================ xxtcracked Android Full Debug Report ================")
        sb.appendLine("Generated At : $nowStr")
        sb.appendLine("App Version  : ${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})")
        sb.appendLine("Device       : ${Build.MANUFACTURER} ${Build.MODEL} (${Build.DEVICE})")
        sb.appendLine("Android OS   : Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})")
        sb.appendLine("WebView      : ${webViewPkg?.packageName ?: "unknown"} ${webViewPkg?.versionName ?: ""}")
        sb.appendLine("Browser Mode : $browserMode")
        sb.appendLine("Active UA    : $activeUa")
        sb.appendLine("LiveUpdates  : canPostPromotedNotifications=$canPromote, hasPromotableCharacteristics=${com.xxtcracked.neo.service.StudyLiveUpdateService.lastPromotableCharacteristics}")
        sb.appendLine("Current URL  : ${PythonBackendManager.currentUrl.value}")
        sb.appendLine("Local UI URL : ${PythonBackendManager.uiUrl.value}")
        sb.appendLine("Live State   : running=${live.running}, paused=${live.paused}, mode=${live.mode}, stage=${live.stage}, progress=${live.progress}%, chip=${live.shortCriticalText}")
        sb.appendLine("Live Subtitle: ${live.subtitle}")
        sb.appendLine()

        // 1. Unified single log file (data/logs/app.log, max 2 MB ring buffer: App + WebView + Crash + Python + EventBus)
        val appLog = getUnifiedLogFile(context).takeIf { it.isFile }
            ?: File(context.filesDir, "neo_runtime/data/logs/app.log")
        sb.appendLine("---------------- 1. Unified Runtime Log (data/logs/app.log, max 2 MB) ----------------")
        if (appLog.isFile) {
            runCatching {
                val raw = synchronized(logFileLock) { readTailUtf8(appLog, MAX_UNIFIED_LOG_BYTES.toInt()) }
                if (raw.isBlank()) {
                    sb.appendLine("(empty)")
                } else {
                    raw.lineSequence().forEach { sb.appendLine(sanitizeLine(it)) }
                }
            }.onFailure {
                sb.appendLine("(read failed: ${it.message})")
            }
        } else {
            sb.appendLine("(app.log not found at ${appLog.absolutePath})")
        }
        sb.appendLine()

        // 2. Android Process Logcat (recent lines for native/system diagnostics)
        sb.appendLine("---------------- 2. Android Process Logcat (Last $MAX_LOGCAT_LINES lines) ----------------")
        runCatching {
            val pid = Process.myPid()
            val proc = ProcessBuilder("logcat", "-d", "-v", "time", "--pid=$pid", "-t", MAX_LOGCAT_LINES.toString())
                .redirectErrorStream(true)
                .start()
            val out = proc.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            proc.waitFor()
            if (out.isBlank()) {
                sb.appendLine("(empty logcat)")
            } else {
                out.lineSequence().forEach { sb.appendLine(sanitizeLine(it)) }
            }
        }.onFailure {
            sb.appendLine("(logcat unavailable: ${it.message})")
        }

        return sb.toString()
    }

    private fun sanitizeLine(line: String): String {
        return line
            .replace(Regex("sk-[A-Za-z0-9_-]{12,}"), "sk-***REDACTED***")
            .replace(Regex("(\"[a-z0-9_]*(?:password|passwd|pwd|api_key|token)\"\\s*:\\s*\")[^\"]*(\")", RegexOption.IGNORE_CASE), "$1***$2")
            .replace(Regex("(password|passwd|pwd)\\s*[:=]\\s*[^,&\\s}\"']+", RegexOption.IGNORE_CASE), "$1=***")
            .replace(Regex("(Cookie|vc3|_d)\\s*[:=]\\s*[^;\\s\"']{12,}", RegexOption.IGNORE_CASE), "$1=***")
    }

    /**
     * Exports ALL diagnostic logs into ONE single file in the public Download/ folder.
     * Uses MediaStore.Downloads on Android 10+ (zero runtime storage permissions needed).
     */
    fun exportToDownloads(context: Context): Result<LogExportResult> = runCatching {
        val stamp = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date())
        val fileName = "xxtcracked_debug_$stamp.txt"
        val reportBytes = buildDiagnosticReport(context).toByteArray(Charsets.UTF_8)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val values = ContentValues().apply {
                put(MediaStore.MediaColumns.DISPLAY_NAME, fileName)
                put(MediaStore.MediaColumns.MIME_TYPE, "text/plain")
                put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
                put(MediaStore.MediaColumns.IS_PENDING, 1)
            }
            val resolver = context.contentResolver
            val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: error("无法在系统 Download 目录创建日志文件")
            try {
                resolver.openOutputStream(uri)?.use { out ->
                    out.write(reportBytes)
                    out.flush()
                } ?: error("无法打开 Download 输出流")
                values.clear()
                values.put(MediaStore.MediaColumns.IS_PENDING, 0)
                resolver.update(uri, values, null, null)
            } catch (t: Throwable) {
                runCatching { resolver.delete(uri, null, null) }
                throw t
            }
            LogExportResult(
                displayPath = "Download/$fileName",
                fileName = fileName,
                sizeBytes = reportBytes.size.toLong(),
            )
        } else {
            @Suppress("DEPRECATION")
            val dir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)
                ?.takeIf { it.exists() || it.mkdirs() }
                ?: context.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS)
                ?: File(context.cacheDir, "debug_logs").apply { mkdirs() }
            val outFile = File(dir, fileName)
            outFile.writeBytes(reportBytes)
            LogExportResult(
                displayPath = outFile.absolutePath,
                fileName = fileName,
                sizeBytes = reportBytes.size.toLong(),
            )
        }
    }
}
