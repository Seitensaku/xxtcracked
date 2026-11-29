package com.xxtcracked.neo.runtime

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import androidx.core.content.FileProvider
import com.chaquo.python.Python
import com.xxtcracked.neo.BuildConfig
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.ConcurrentHashMap

data class CliPluginSpec(
    val target: String,
    val displayName: String,
    val packageName: String,
    val apkFileName: String,
    val primaryBinary: String,
)

data class CliPluginUiState(
    val target: String,
    val installed: Boolean = false,
    val bundled: Boolean = false,
    val versionName: String = "",
    val versionCode: Long = 0L,
    val downloading: Boolean = false,
    val checkingUpdate: Boolean = false,
    val updateAvailable: Boolean = false,
    val latestVersion: String = "",
    val percent: Int = 0,
    val message: String = "",
)

/**
 * Manages standalone headless Android CLI plugin APKs (agy / claude / codex).
 *
 * Why standalone plugin APKs?
 * Android 10-17 SELinux W^X strictly forbids executing downloaded binaries inside writable app
 * data directories (app_data_file -> Errno 13). Packaging each CLI as a lightweight headless
 * plugin APK lets Android PackageInstaller extract lib*.so into read-only executable
 * nativeLibraryDir while keeping the main xxtcracked APK slim (~25-35 MB).
 */
object CliPluginManager {

    private const val PREFS_NAME = "cli_plugin_prefs"
    private const val KEY_BASE_URL = "plugin_base_url"

    val specs: Map<String, CliPluginSpec> = linkedMapOf(
        "agy" to CliPluginSpec(
            target = "agy",
            displayName = "Antigravity (Gemini)",
            packageName = "com.xxtcracked.mobile.plugin.agy",
            apkFileName = "xxtcracked-Plugin-agy.apk",
            primaryBinary = "libagy_va39.so",
        ),
        "claude" to CliPluginSpec(
            target = "claude",
            displayName = "Claude Code (Claude)",
            packageName = "com.xxtcracked.mobile.plugin.claude",
            apkFileName = "xxtcracked-Plugin-claude.apk",
            primaryBinary = "libclaude.so",
        ),
        "codex" to CliPluginSpec(
            target = "codex",
            displayName = "Codex (ChatGPT)",
            packageName = "com.xxtcracked.mobile.plugin.codex",
            apkFileName = "xxtcracked-Plugin-codex.apk",
            primaryBinary = "libcodex.so",
        ),
    )

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val mainHandler = Handler(Looper.getMainLooper())
    private val activeJobs = ConcurrentHashMap<String, Job>()

    private val _states = MutableStateFlow<Map<String, CliPluginUiState>>(
        specs.keys.associateWith { CliPluginUiState(target = it) },
    )
    val states: StateFlow<Map<String, CliPluginUiState>> = _states.asStateFlow()

    private val _installDialogTarget = MutableStateFlow<String?>(null)
    val installDialogTarget: StateFlow<String?> = _installDialogTarget.asStateFlow()

    private val _toastEvents = MutableSharedFlow<String>(extraBufferCapacity = 8)
    val toastEvents: SharedFlow<String> = _toastEvents.asSharedFlow()

    @Volatile
    private var pendingInstallApk: File? = null

    fun dismissInstallDialog() {
        _installDialogTarget.value = null
    }

    fun openInstallDialog(target: String) {
        val key = target.trim().lowercase()
        if (specs.containsKey(key)) {
            _installDialogTarget.value = key
        }
    }

    fun getSavedUrlForTarget(context: Context, target: String): String {
        val key = target.trim().lowercase()
        val spec = specs[key] ?: return ""
        val prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val perTarget = prefs.getString("url_$key", "")?.trim().orEmpty()
        if (perTarget.isNotBlank()) return perTarget
        val savedBase = prefs.getString(KEY_BASE_URL, "")?.trim()?.trimEnd('/').orEmpty()
        if (savedBase.isNotBlank()) return "$savedBase/${spec.apkFileName}"
        val buildBase = BuildConfig.PLUGIN_BASE_URL.trim().trimEnd('/')
        if (buildBase.isNotBlank()) return "$buildBase/${spec.apkFileName}"
        return ""
    }

    fun saveCustomUrl(context: Context, target: String, rawUrl: String) {
        val key = target.trim().lowercase()
        val clean = rawUrl.trim()
        val prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        prefs.edit().apply {
            if (clean.endsWith(".apk", ignoreCase = true) || clean.contains(".apk?", ignoreCase = true)) {
                putString("url_$key", clean)
            } else {
                // Treat as a shared release base URL (works for all 3 plugins at once!)
                putString(KEY_BASE_URL, clean.trimEnd('/'))
                remove("url_$key")
            }
            apply()
        }
    }

    fun getPluginNativeLibDir(context: Context, target: String): String {
        val spec = specs[target.trim().lowercase()] ?: return ""
        return runCatching {
            val info = context.applicationContext.packageManager.getApplicationInfo(spec.packageName, 0)
            info.nativeLibraryDir.orEmpty()
        }.getOrDefault("")
    }

    fun getPluginAssetText(context: Context, target: String, assetName: String): String {
        val spec = specs[target.trim().lowercase()] ?: return ""
        return runCatching {
            val pkgCtx = context.applicationContext.createPackageContext(spec.packageName, 0)
            pkgCtx.assets.open(assetName).bufferedReader(Charsets.UTF_8).use { it.readText() }
        }.getOrDefault("")
    }

    fun isPluginInstalled(context: Context, target: String): Boolean {
        val spec = specs[target.trim().lowercase()] ?: return false
        return runCatching {
            context.applicationContext.packageManager.getPackageInfo(spec.packageName, 0)
            true
        }.getOrDefault(false)
    }

    fun isBundledInMainApp(context: Context, target: String): Boolean {
        val spec = specs[target.trim().lowercase()] ?: return false
        val mainLibDir = context.applicationContext.applicationInfo.nativeLibraryDir ?: return false
        return File(mainLibDir, spec.primaryBinary).isFile
    }

    fun refreshAll(context: Context): Map<String, CliPluginUiState> {
        val appCtx = context.applicationContext
        val pm = appCtx.packageManager
        val prefs = appCtx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val current = _states.value
        val updated = LinkedHashMap<String, CliPluginUiState>(specs.size)
        for ((key, spec) in specs) {
            val prev = current[key] ?: CliPluginUiState(target = key)
            val pkgInfo = runCatching { pm.getPackageInfo(spec.packageName, 0) }.getOrNull()
            val installed = pkgInfo != null
            val bundled = isBundledInMainApp(appCtx, key)
            val ver = pkgInfo?.versionName.orEmpty()
            val verCode = if (pkgInfo != null) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) pkgInfo.longVersionCode else @Suppress("DEPRECATION") pkgInfo.versionCode.toLong()
            } else {
                0L
            }
            val upgraded = installed && prev.versionCode > 0L && verCode > prev.versionCode
            if (installed) {
                if (upgraded) {
                    val pendingVer = prefs.getString("pending_upstream_ver_$key", "")?.trim().orEmpty()
                    if (pendingVer.isNotBlank()) {
                        prefs.edit().putString("installed_upstream_ver_$key", pendingVer).remove("pending_upstream_ver_$key").apply()
                    }
                }
                // Clean up temporary signed APK once system installation succeeded
                runCatching {
                    File(File(appCtx.cacheDir, "plugin_apks"), spec.apkFileName).delete()
                }
            }
            updated[key] = prev.copy(
                installed = installed,
                bundled = bundled,
                versionName = ver,
                versionCode = verCode,
                updateAvailable = if (!installed || upgraded) false else prev.updateAvailable,
                message = if (prev.downloading || prev.checkingUpdate) prev.message else when {
                    !installed && bundled -> "已内置在主包"
                    !installed -> ""
                    upgraded -> "插件已更新至最新版本"
                    prev.updateAvailable && prev.latestVersion.isNotBlank() -> "发现新版本 ${prev.latestVersion}"
                    else -> "插件已安装"
                },
            )
        }
        _states.value = updated
        return updated
    }

    fun getAllStatusesJson(context: Context): String {
        val map = refreshAll(context)
        val root = JSONObject()
        for ((key, st) in map) {
            val obj = JSONObject()
            obj.put("target", st.target)
            obj.put("installed", st.installed)
            obj.put("bundled", st.bundled)
            obj.put("version", st.versionName)
            obj.put("versionCode", st.versionCode)
            obj.put("downloading", st.downloading)
            obj.put("checkingUpdate", st.checkingUpdate)
            obj.put("updateAvailable", st.updateAvailable)
            obj.put("latestVersion", st.latestVersion)
            obj.put("percent", st.percent)
            obj.put("message", st.message)
            root.put(key, obj)
        }
        return root.toString()
    }

    fun checkForPluginUpdate(context: Context, target: String) {
        val key = target.trim().lowercase()
        val spec = specs[key] ?: return
        val appCtx = context.applicationContext
        if (activeJobs[key]?.isActive == true) {
            _toastEvents.tryEmit("该插件正在处理中，请稍候...")
            return
        }
        val job = scope.launch {
            try {
                updateState(key) {
                    it.copy(checkingUpdate = true, message = "正在检查 ${spec.displayName} 最新版本...")
                }
                val py = Python.getInstance()
                val builderMod = py.getModule("android_plugin_builder")
                val latestVer = builderMod.callAttr("get_latest_cli_version", key)?.toString()?.trim().orEmpty()
                if (latestVer.isBlank()) {
                    throw IllegalStateException("未能获取最新版本号")
                }
                val prefs = appCtx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                val installedUpstream = getPluginAssetText(appCtx, key, "plugin_cli_version.txt").trim()
                    .ifBlank { prefs.getString("installed_upstream_ver_$key", "")?.trim().orEmpty() }

                val hasUpdate = installedUpstream.isBlank() || installedUpstream != latestVer
                if (hasUpdate) {
                    updateState(key) {
                        it.copy(
                            checkingUpdate = false,
                            updateAvailable = true,
                            latestVersion = latestVer,
                            message = "发现新版本 $latestVer，请点击「更新插件」",
                        )
                    }
                    _toastEvents.tryEmit("${spec.displayName} 发现新版本 $latestVer")
                } else {
                    updateState(key) {
                        it.copy(
                            checkingUpdate = false,
                            updateAvailable = false,
                            latestVersion = latestVer,
                            message = "已是最新版本 ($latestVer)",
                        )
                    }
                    _toastEvents.tryEmit("${spec.displayName} 已是最新版本 ($latestVer)")
                }
            } catch (e: Exception) {
                val rawErr = (e.message ?: "检查更新失败").lineSequence().firstOrNull().orEmpty().take(80)
                updateState(key) {
                    it.copy(checkingUpdate = false, message = "检查更新失败：$rawErr")
                }
                _toastEvents.tryEmit("${spec.displayName} 检查更新失败：$rawErr")
            } finally {
                activeJobs.remove(key)
            }
        }
        activeJobs[key] = job
    }

    private fun updateState(target: String, transform: (CliPluginUiState) -> CliPluginUiState) {
        val key = target.trim().lowercase()
        val cur = _states.value.toMutableMap()
        val prev = cur[key] ?: CliPluginUiState(target = key)
        cur[key] = transform(prev)
        _states.value = cur
    }

    private class PythonProgressBridge(
        private val onUpdate: (percent: Int, message: String) -> Unit,
    ) {
        @Suppress("unused")
        fun onProgress(percent: Int, message: String) {
            onUpdate(percent, message)
        }
    }

    fun requestDownloadOrInstall(context: Context, target: String) {
        val key = target.trim().lowercase()
        if (!specs.containsKey(key)) return
        if (activeJobs[key]?.isActive == true) {
            _toastEvents.tryEmit("该插件正在下载打包中...")
            return
        }
        val resolvedUrl = getSavedUrlForTarget(context, key)
        if (resolvedUrl.startsWith("http://", ignoreCase = true) ||
            resolvedUrl.startsWith("https://", ignoreCase = true)
        ) {
            startRemoteDownload(context, key, resolvedUrl)
        } else {
            // Zero-server 1-tap flow: download official upstream ARM64 CLI -> pack & sign v2 APK locally -> launch Android installer!
            startOnDeviceOfficialBuild(context, key)
        }
    }

    fun startOnDeviceOfficialBuild(context: Context, target: String) {
        val key = target.trim().lowercase()
        val spec = specs[key] ?: return
        val appCtx = context.applicationContext

        activeJobs[key]?.cancel()
        val job = scope.launch {
            val stageDir = File(File(appCtx.cacheDir, "plugin_build"), key)
            val apkDir = File(appCtx.cacheDir, "plugin_apks").apply { mkdirs() }
            val signedApk = File(apkDir, spec.apkFileName)
            try {
                updateState(key) {
                    it.copy(downloading = true, percent = 1, message = "正在连接官方下载源...")
                }

                val progressBridge = PythonProgressBridge { pct, msg ->
                    updateState(key) {
                        it.copy(
                            downloading = true,
                            percent = pct.coerceIn(0, 99),
                            message = msg,
                        )
                    }
                }

                // 1. Download & extract official upstream Linux ARM64 binary (+ glibc/musl loader) via Python stdlib
                val py = Python.getInstance()
                val builderMod = py.getModule("android_plugin_builder")
                builderMod.callAttr(
                    "stage_cli_plugin_files",
                    key,
                    stageDir.absolutePath,
                    progressBridge,
                )

                // 2. Compute strictly higher versionCode when updating an already-installed plugin
                val installedPkg = runCatching {
                    appCtx.packageManager.getPackageInfo(spec.packageName, 0)
                }.getOrNull()
                val installedCode = if (installedPkg != null) {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                        installedPkg.longVersionCode
                    } else {
                        @Suppress("DEPRECATION")
                        installedPkg.versionCode.toLong()
                    }
                } else {
                    0L
                }
                val nextVersionCode = if (installedCode > 0L) (installedCode + 1L).toInt() else 1
                val stagedUpstreamVer = runCatching {
                    File(stageDir, "assets/plugin_cli_version.txt").takeIf { it.isFile }?.readText()?.trim().orEmpty()
                }.getOrDefault("")
                if (stagedUpstreamVer.isNotBlank()) {
                    appCtx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                        .edit()
                        .putString("pending_upstream_ver_$key", stagedUpstreamVer)
                        .apply()
                }

                // 3. Pack into aapt2 headless plugin APK template (with bumped versionCode) & sign v2/v3 on-device
                AndroidApkPluginPacker.packAndSignPluginApk(
                    context = appCtx,
                    target = key,
                    stageDir = stageDir,
                    outSignedApk = signedApk,
                    targetVersionCode = nextVersionCode,
                ) { pct, msg ->
                    updateState(key) {
                        it.copy(
                            downloading = true,
                            percent = pct.coerceIn(0, 99),
                            message = msg,
                        )
                    }
                }

                // 3. Free temporary staging files immediately before launching Android PackageInstaller
                runCatching { stageDir.deleteRecursively() }

                updateState(key) {
                    it.copy(downloading = false, percent = 100, message = "打包完成，正在拉起系统安装器...")
                }
                launchApkInstaller(appCtx, signedApk)
            } catch (e: Exception) {
                runCatching { stageDir.deleteRecursively() }
                val rawErr = (e.message ?: "下载或打包失败").lineSequence().firstOrNull().orEmpty()
                val friendly = if (rawErr.contains("URLError", ignoreCase = true) ||
                    rawErr.contains("timed out", ignoreCase = true) ||
                    rawErr.contains("Connection", ignoreCase = true)
                ) {
                    "连接官方源失败，请检查网络或代理后重试"
                } else {
                    rawErr.take(100)
                }
                updateState(key) {
                    it.copy(downloading = false, percent = 0, message = "失败：$friendly")
                }
                _toastEvents.tryEmit("${spec.displayName} 插件构建失败：$friendly")
            } finally {
                activeJobs.remove(key)
            }
        }
        activeJobs[key] = job
    }

    fun startRemoteDownload(context: Context, target: String, urlStr: String) {
        val key = target.trim().lowercase()
        val spec = specs[key] ?: return
        val appCtx = context.applicationContext

        activeJobs[key]?.cancel()
        val job = scope.launch {
            updateState(key) {
                it.copy(downloading = true, percent = 0, message = "正在连接插件下载源...")
            }
            val dir = File(appCtx.cacheDir, "plugin_apks").apply { mkdirs() }
            val tmpFile = File(dir, "plugin_${key}.apk.part")
            val outFile = File(dir, spec.apkFileName)
            try {
                var currentUrl = urlStr
                var redirects = 0
                lateinit var conn: HttpURLConnection
                while (true) {
                    conn = (URL(currentUrl).openConnection() as HttpURLConnection).apply {
                        connectTimeout = 20_000
                        readTimeout = 60_000
                        instanceFollowRedirects = false
                        setRequestProperty("User-Agent", "xxtcracked-Android/2.2")
                    }
                    val code = conn.responseCode
                    if (code in 300..399) {
                        val loc = conn.getHeaderField("Location")
                        conn.disconnect()
                        if (loc.isNullOrBlank() || redirects >= 6) {
                            throw IllegalStateException("重定向失败 (HTTP $code)")
                        }
                        currentUrl = URL(URL(currentUrl), loc).toString()
                        redirects++
                        continue
                    }
                    if (code !in 200..299) {
                        conn.disconnect()
                        throw IllegalStateException("下载失败 (HTTP $code)")
                    }
                    break
                }

                val totalBytes = conn.contentLengthLong
                var downloaded = 0L
                var lastEmitMs = 0L
                conn.inputStream.use { input ->
                    FileOutputStream(tmpFile).use { output ->
                        val buf = ByteArray(64 * 1024)
                        while (true) {
                            val n = input.read(buf)
                            if (n <= 0) break
                            output.write(buf, 0, n)
                            downloaded += n
                            val now = System.currentTimeMillis()
                            if (now - lastEmitMs >= 180L || (totalBytes > 0 && downloaded >= totalBytes)) {
                                lastEmitMs = now
                                val dlMb = downloaded / (1024.0 * 1024.0)
                                if (totalBytes > 0) {
                                    val totMb = totalBytes / (1024.0 * 1024.0)
                                    val pct = ((downloaded * 100L) / totalBytes).toInt().coerceIn(0, 99)
                                    updateState(key) {
                                        it.copy(
                                            downloading = true,
                                            percent = pct,
                                            message = "下载中 %.1f / %.1f MB (%d%%)".format(dlMb, totMb, pct),
                                        )
                                    }
                                } else {
                                    updateState(key) {
                                        it.copy(
                                            downloading = true,
                                            percent = -1,
                                            message = "已下载 %.1f MB...".format(dlMb),
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
                conn.disconnect()

                // Verify APK (ZIP) magic header PK\x03\x04
                val header = ByteArray(4)
                tmpFile.inputStream().use { it.read(header) }
                if (tmpFile.length() < 64 * 1024 ||
                    header[0] != 0x50.toByte() || header[1] != 0x4B.toByte()
                ) {
                    tmpFile.delete()
                    throw IllegalStateException("下载文件不是有效的 APK 安装包，请检查下载地址")
                }

                if (outFile.exists()) outFile.delete()
                if (!tmpFile.renameTo(outFile)) {
                    tmpFile.copyTo(outFile, overwrite = true)
                    tmpFile.delete()
                }

                updateState(key) {
                    it.copy(downloading = false, percent = 100, message = "下载完成，正在拉起系统安装器...")
                }
                launchApkInstaller(appCtx, outFile)
            } catch (e: Exception) {
                tmpFile.delete()
                val errMsg = e.message ?: "下载失败"
                updateState(key) {
                    it.copy(downloading = false, percent = 0, message = "下载失败：$errMsg")
                }
                _toastEvents.tryEmit("${spec.displayName} 插件下载失败：$errMsg")
                // Offer local APK picker / URL editor as instant fallback
                openInstallDialog(key)
            } finally {
                activeJobs.remove(key)
            }
        }
        activeJobs[key] = job
    }

    fun installFromLocalUri(context: Context, target: String, uri: Uri) {
        val key = target.trim().lowercase()
        val spec = specs[key] ?: return
        val appCtx = context.applicationContext
        dismissInstallDialog()
        scope.launch {
            updateState(key) {
                it.copy(downloading = true, percent = -1, message = "正在读取本地 APK 安装包...")
            }
            val dir = File(appCtx.cacheDir, "plugin_apks").apply { mkdirs() }
            val outFile = File(dir, spec.apkFileName)
            try {
                appCtx.contentResolver.openInputStream(uri)?.use { input ->
                    FileOutputStream(outFile).use { output ->
                        input.copyTo(output, bufferSize = 64 * 1024)
                    }
                } ?: throw IllegalStateException("无法读取所选 APK 文件")

                val header = ByteArray(4)
                outFile.inputStream().use { it.read(header) }
                if (outFile.length() < 32 * 1024 ||
                    header[0] != 0x50.toByte() || header[1] != 0x4B.toByte()
                ) {
                    outFile.delete()
                    throw IllegalStateException("所选文件不是有效的 APK 安装包")
                }
                updateState(key) {
                    it.copy(downloading = false, percent = 100, message = "正在拉起系统安装器...")
                }
                launchApkInstaller(appCtx, outFile)
            } catch (e: Exception) {
                val errMsg = e.message ?: "安装失败"
                updateState(key) {
                    it.copy(downloading = false, percent = 0, message = "安装失败：$errMsg")
                }
                _toastEvents.tryEmit(errMsg)
            }
        }
    }

    fun launchApkInstaller(context: Context, apkFile: File) {
        val appCtx = context.applicationContext
        mainHandler.post {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
                !appCtx.packageManager.canRequestPackageInstalls()
            ) {
                pendingInstallApk = apkFile
                _toastEvents.tryEmit("请先授予「安装未知应用」权限，返回后将自动继续安装插件")
                runCatching {
                    val permIntent = Intent(
                        Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:${appCtx.packageName}"),
                    ).apply {
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    }
                    appCtx.startActivity(permIntent)
                }
                return@post
            }
            pendingInstallApk = null
            runCatching {
                val apkUri = FileProvider.getUriForFile(
                    appCtx,
                    "${appCtx.packageName}.fileprovider",
                    apkFile,
                )
                val installIntent = Intent(Intent.ACTION_VIEW).apply {
                    setDataAndType(apkUri, "application/vnd.android.package-archive")
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                appCtx.startActivity(installIntent)
            }.onFailure { err ->
                _toastEvents.tryEmit("无法拉起系统安装器：${err.message}")
            }
        }
    }

    fun resumePendingInstallIfAllowed(context: Context) {
        val apk = pendingInstallApk ?: return
        if (!apk.isFile) {
            pendingInstallApk = null
            return
        }
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O ||
            context.applicationContext.packageManager.canRequestPackageInstalls()
        ) {
            pendingInstallApk = null
            launchApkInstaller(context, apk)
        }
    }

    fun uninstallPlugin(context: Context, target: String) {
        val key = target.trim().lowercase()
        val spec = specs[key] ?: return
        val appCtx = context.applicationContext
        if (!isPluginInstalled(appCtx, key)) {
            if (isBundledInMainApp(appCtx, key)) {
                _toastEvents.tryEmit("${spec.displayName} 已内置在主包中，无法单独卸载")
            } else {
                _toastEvents.tryEmit("尚未安装 ${spec.displayName} 插件")
            }
            return
        }
        mainHandler.post {
            runCatching {
                val uninstallIntent = Intent(
                    Intent.ACTION_DELETE,
                    Uri.parse("package:${spec.packageName}"),
                ).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                appCtx.startActivity(uninstallIntent)
            }.onFailure { err ->
                _toastEvents.tryEmit("无法打开系统卸载界面：${err.message}")
            }
        }
    }
}
