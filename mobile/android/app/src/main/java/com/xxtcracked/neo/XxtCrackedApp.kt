package com.xxtcracked.neo

import android.app.ActivityManager
import android.app.Application
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build
import android.util.Log
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import com.xxtcracked.neo.service.StudyLiveUpdateService
import java.io.File
import java.io.PrintWriter
import java.io.StringWriter
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class XxtCrackedApp : Application() {
    override fun onCreate() {
        super.onCreate()
        installCrashLogger()
        com.xxtcracked.neo.runtime.DebugLogExporter.initRealtimeDiagLog(this)
        dumpHistoricalExitReasons()
        com.xxtcracked.neo.runtime.DebugLogExporter.recordAppEvent("App", "xxtcracked App.onCreate started")
        runCatching {
            if (!Python.isStarted()) {
                Python.start(AndroidPlatform(this))
            }
        }.onFailure { err ->
            writeCrashFile("Python.start", err)
        }
        runCatching { createLiveUpdateChannel() }
            .onFailure { err -> writeCrashFile("createLiveUpdateChannel", err) }
    }

    private fun dumpHistoricalExitReasons() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return
        runCatching {
            val am = getSystemService(ActivityManager::class.java) ?: return
            val reasons = am.getHistoricalProcessExitReasons(packageName, 0, 5)
            if (reasons.isEmpty()) return
            val fmt = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US)
            val body = buildString {
                appendLine("Device : ${Build.MANUFACTURER} ${Build.MODEL} (${Build.DEVICE})")
                appendLine("Android: ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})")
                appendLine("ABIs   : ${Build.SUPPORTED_ABIS.joinToString(",")}")
                reasons.forEachIndexed { idx, info ->
                    appendLine("#${idx + 1} time=${fmt.format(Date(info.timestamp))} reason=${info.reason} status=${info.status} importance=${info.importance}")
                    appendLine("   desc=${info.description}")
                    runCatching {
                        info.traceInputStream?.bufferedReader()?.use { br ->
                            val trace = br.readText().take(4000)
                            if (trace.isNotBlank()) {
                                appendLine("   trace:")
                                appendLine(trace)
                            }
                        }
                    }
                }
            }
            com.xxtcracked.neo.runtime.DebugLogExporter.recordBlock(this, "ExitReasons", body)
        }
    }

    private fun installCrashLogger() {
        val prev = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, throwable ->
            writeCrashFile("Uncaught(${thread.name})", throwable)
            prev?.uncaughtException(thread, throwable)
        }
    }

    private fun writeCrashFile(tag: String, err: Throwable) {
        runCatching {
            val sw = StringWriter()
            err.printStackTrace(PrintWriter(sw))
            val body = buildString {
                appendLine("Device : ${Build.MANUFACTURER} ${Build.MODEL} (${Build.DEVICE})")
                appendLine("Android: ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})")
                appendLine("ABIs   : ${Build.SUPPORTED_ABIS.joinToString(",")}")
                append(sw.toString())
            }
            com.xxtcracked.neo.runtime.DebugLogExporter.recordBlock(this, "Crash/$tag", body)
            Log.e("xxtcrackedCrash", body)
        }
    }

    private fun createLiveUpdateChannel() {
        val manager = getSystemService(NotificationManager::class.java) ?: return
        // Clean up legacy v1 channel if present
        runCatching { manager.deleteNotificationChannel("study_live_updates_v1") }

        // Android 16/17 Live Updates & Samsung One UI 8 Now Bar (实时窗):
        // IMPORTANCE_DEFAULT/HIGH + VISIBILITY_PUBLIC + silent sound ensures eligibility for
        // status-bar live chip & lockscreen Now Bar without buzzing on every progress tick.
        val channel = NotificationChannel(
            StudyLiveUpdateService.CHANNEL_ID,
            getString(R.string.live_channel_name),
            NotificationManager.IMPORTANCE_HIGH,
        ).apply {
            description = getString(R.string.live_channel_desc)
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            setSound(null, null)
            enableVibration(false)
            setShowBadge(false)
        }
        manager.createNotificationChannel(channel)
    }
}
