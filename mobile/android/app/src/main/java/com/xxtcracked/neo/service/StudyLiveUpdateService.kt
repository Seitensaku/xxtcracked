package com.xxtcracked.neo.service

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.drawable.Icon
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import androidx.annotation.RequiresApi
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.xxtcracked.neo.R
import com.xxtcracked.neo.runtime.PythonBackendManager
import com.xxtcracked.neo.ui.MainActivity

/**
 * Foreground keep-alive service powered by Android 16/17 Live Updates
 * (Promoted Ongoing Notifications + Notification.ProgressStyle).
 *
 * Stays alive even when MainActivity is closed or swiped away so course playback and
 * Live Updates status-bar chips continue uninterrupted until the user explicitly taps
 * "退出后台" on the notification.
 */
class StudyLiveUpdateService : Service() {

    private var wakeLock: PowerManager.WakeLock? = null
    private var isInForeground = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_TOGGLE_PAUSE -> {
                PythonBackendManager.togglePauseCurrentTask()
                val cur = PythonBackendManager.liveState.value
                val nextPaused = !cur.paused
                updateNotification(
                    cur.copy(
                        paused = nextPaused,
                        subtitle = if (nextPaused) "任务已暂停（点击继续恢复）" else cur.subtitle,
                        shortCriticalText = if (nextPaused) "已暂停" else "运行中",
                    )
                )
                return START_NOT_STICKY
            }

            ACTION_STOP_TASK -> {
                PythonBackendManager.stopCurrentTask()
                updateNotification(
                    PythonBackendManager.liveState.value.copy(
                        running = false,
                        subtitle = "已停止当前任务（后台保活中）",
                        shortCriticalText = "已停止",
                    )
                )
                releaseWakeLock()
                return START_NOT_STICKY
            }

            ACTION_SHUTDOWN -> {
                PythonBackendManager.stopCurrentTask()
                releaseWakeLock()
                stopForeground(STOP_FOREGROUND_REMOVE)
                isInForeground = false
                stopSelf()
                return START_NOT_STICKY
            }

            else -> {
                val rawJson = intent?.getStringExtra(EXTRA_STATE_JSON)
                val state = if (!rawJson.isNullOrBlank()) {
                    LiveUpdateState.fromJson(rawJson)
                } else {
                    PythonBackendManager.liveState.value
                }

                if (state.running) {
                    acquireWakeLock()
                    PythonBackendManager.chaoxingController?.keepAliveInBackground()
                } else {
                    releaseWakeLock()
                }
                updateNotification(state)
            }
        }
        return START_NOT_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        // When the user swipes/clears the app from Recents, stop tasks and dismiss the Live Update notification cleanly
        PythonBackendManager.stopCurrentTask()
        releaseWakeLock()
        runCatching { stopForeground(STOP_FOREGROUND_REMOVE) }
        runCatching { getSystemService(NotificationManager::class.java)?.cancel(NOTIFICATION_ID) }
        isInForeground = false
        stopSelf()
        super.onTaskRemoved(rootIntent)
    }

    private fun updateNotification(state: LiveUpdateState) {
        val notification = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.BAKLAVA) {
            runCatching { buildAndroid16PlusLiveUpdate(state) }
                .getOrElse { err ->
                    Log.w("StudyLiveUpdate", "Android 16+ LiveUpdate build failed, fallback to legacy", err)
                    buildLegacyProgressNotification(state)
                }
        } else {
            buildLegacyProgressNotification(state)
        }

        if (!isInForeground) {
            val started = runCatching {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                    startForeground(
                        NOTIFICATION_ID,
                        notification,
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE,
                    )
                } else {
                    startForeground(NOTIFICATION_ID, notification)
                }
                true
            }.getOrElse { err ->
                Log.w("StudyLiveUpdate", "startForeground failed on OEM ROM, falling back to notify()", err)
                false
            }
            if (started) {
                isInForeground = true
            } else {
                runCatching {
                    getSystemService(NotificationManager::class.java)?.notify(NOTIFICATION_ID, notification)
                }
                // Stop service cleanly so ActivityManager does not kill the app with ForegroundServiceDidNotStartInTimeException
                runCatching { stopSelf() }
            }
        } else {
            runCatching {
                getSystemService(NotificationManager::class.java)?.notify(NOTIFICATION_ID, notification)
            }
        }
    }

    @RequiresApi(Build.VERSION_CODES.BAKLAVA)
    private fun buildAndroid16PlusLiveUpdate(state: LiveUpdateState): Notification {
        val openPending = buildOpenAppPendingIntent()
        val togglePausePending = buildTogglePausePendingIntent()
        val exitPending = buildShutdownPendingIntent()

        val activeColor = when {
            state.needsAttention -> Color.parseColor("#E53935")
            state.stage == "pending_submit" -> Color.parseColor("#EF6C00")
            state.stage == "submitted" || state.stage == "sign_success" || state.mode == "sign" -> Color.parseColor("#2E7D32")
            state.mode == "chapter" -> Color.parseColor("#2E7D32")
            state.mode == "exam" -> Color.parseColor("#1565C0")
            else -> Color.parseColor("#6750A4")
        }
        val inactiveColor = Color.parseColor("#9E9E9E")

        val isThreeStageSolve = state.stage in setOf(
            "preview",
            "scanning",
            "browsing",
            "capturing",
            "thinking",
            "filling",
            "submitting",
            "waiting_submit",
            "waiting_complete",
            "retry_submit",
            "pending_submit",
            "submitted",
        ) || (state.kind == "solve" && state.stage != "video")

        val progressStyle = Notification.ProgressStyle()
            .setStyledByProgress(true)
            .setProgressTrackerIcon(Icon.createWithResource(this, R.drawable.ic_tracker_course))

        if (isThreeStageSolve) {
            // 扫题 (0..34) / AI 推理 (34..67) / 填答 (67..100) 三段式进度条 + 2 个分割节点
            val segments = listOf(
                Notification.ProgressStyle.Segment(34).setColor(
                    if (state.segmentIndex >= 0) activeColor else inactiveColor
                ),
                Notification.ProgressStyle.Segment(33).setColor(
                    if (state.segmentIndex >= 1) Color.parseColor("#7C4DFF") else inactiveColor
                ),
                Notification.ProgressStyle.Segment(33).setColor(
                    if (state.segmentIndex >= 2) Color.parseColor("#00897B") else inactiveColor
                ),
            )
            val points = listOf(
                Notification.ProgressStyle.Point(34).setColor(Color.WHITE),
                Notification.ProgressStyle.Point(67).setColor(Color.WHITE),
            )
            progressStyle
                .setProgressSegments(segments)
                .setProgressPoints(points)
        } else {
            // 刷视频播放百分比 / 下载插件 / 签到等单阶段任务：连续单段进度条，不显示分割点
            progressStyle.setProgressSegments(
                listOf(Notification.ProgressStyle.Segment(100).setColor(activeColor))
            )
        }

        if (state.indeterminate) {
            progressStyle.setProgressIndeterminate(true)
        } else {
            progressStyle.setProgress(state.progress.coerceIn(0, 100))
        }

        val subTextParts = buildList {
            if (state.completedTasks > 0) add("已完成 ${state.completedTasks} 项")
            if (state.elapsedSec > 0) add("已运行 ${formatElapsed(state.elapsedSec)}")
        }

        val isActiveCapsule = state.running ||
            state.needsAttention ||
            state.stage == "sign_success" ||
            state.stage == "pending_submit" ||
            state.stage == "submitted"
        val chipText = state.shortCriticalText
            .ifBlank { if (state.running) "运行中" else "保活中" }
            .take(6)

        // IMPORTANT: Do NOT call setExtras(...) after setStyle/setShortCriticalText/setRequestPromotedOngoing,
        // because setExtras() replaces the entire internal Bundle and wipes out shortCriticalText & ProgressStyle metadata!
        val builder = Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification_study)
            .setColor(activeColor)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setContentTitle(state.title.ifBlank { getString(R.string.app_name) })
            .setContentText(state.subtitle.ifBlank { "后台学习服务保活中" })
            .setStyle(progressStyle)
            .setContentIntent(openPending)
            .setOngoing(true)
            .setWhen(System.currentTimeMillis())
            .setShowWhen(true)
            .setOnlyAlertOnce(!state.needsAttention)
            .setRequestPromotedOngoing(isActiveCapsule)
            .setCategory(Notification.CATEGORY_PROGRESS)

        if (isActiveCapsule) {
            builder.setShortCriticalText(chipText)
        }

        if (subTextParts.isNotEmpty()) {
            builder.setSubText(subTextParts.joinToString(" · "))
        }

        if (state.running) {
            val pauseLabel = if (state.paused) "继续任务" else "暂停任务"
            builder.addAction(
                Notification.Action.Builder(null, pauseLabel, togglePausePending).build()
            )
        } else {
            builder.addAction(
                Notification.Action.Builder(null, "退出后台", exitPending).build()
            )
        }
        builder.addAction(
            Notification.Action.Builder(null, getString(R.string.action_open), openPending).build()
        )

        val built = builder.build()
        val promotable = built.hasPromotableCharacteristics()
        lastPromotableCharacteristics = promotable
        Log.d("StudyLiveUpdate", "hasPromotableCharacteristics=$promotable chip=$chipText progress=${state.progress}")
        return built
    }

    private fun buildLegacyProgressNotification(state: LiveUpdateState): Notification {
        val openPending = buildOpenAppPendingIntent()
        val togglePausePending = buildTogglePausePendingIntent()
        val exitPending = buildShutdownPendingIntent()

        val builder = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification_study)
            .setContentTitle(state.title.ifBlank { getString(R.string.app_name) })
            .setContentText(state.subtitle.ifBlank { "后台学习服务保活中" })
            .setContentIntent(openPending)
            .setOngoing(true)
            .setOnlyAlertOnce(!state.needsAttention)
            .setSilent(!state.needsAttention)
            .setCategory(NotificationCompat.CATEGORY_PROGRESS)
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)

        if (state.running) {
            val pauseLabel = if (state.paused) "继续任务" else "暂停任务"
            builder.setProgress(100, state.progress.coerceIn(0, 100), state.indeterminate)
            builder.addAction(0, pauseLabel, togglePausePending)
        } else {
            builder.addAction(0, "退出后台", exitPending)
        }
        builder.addAction(0, getString(R.string.action_open), openPending)
        return builder.build()
    }

    private fun buildOpenAppPendingIntent(): PendingIntent {
        val intent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_NEW_TASK
        }
        return PendingIntent.getActivity(
            this,
            100,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    private fun buildTogglePausePendingIntent(): PendingIntent {
        val intent = Intent(this, StudyLiveUpdateService::class.java).apply {
            action = ACTION_TOGGLE_PAUSE
        }
        return PendingIntent.getService(
            this,
            103,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    private fun buildStopTaskPendingIntent(): PendingIntent {
        val intent = Intent(this, StudyLiveUpdateService::class.java).apply {
            action = ACTION_STOP_TASK
        }
        return PendingIntent.getService(
            this,
            101,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    private fun buildShutdownPendingIntent(): PendingIntent {
        val intent = Intent(this, StudyLiveUpdateService::class.java).apply {
            action = ACTION_SHUTDOWN
        }
        return PendingIntent.getService(
            this,
            102,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    private fun acquireWakeLock() {
        if (wakeLock?.isHeld == true) return
        val pm = getSystemService(PowerManager::class.java) ?: return
        wakeLock = pm.newWakeLock(
            PowerManager.PARTIAL_WAKE_LOCK,
            "xxtcracked::CourseKeepAliveLock",
        ).apply {
            setReferenceCounted(false)
            acquire(4 * 60 * 60 * 1000L)
        }
    }

    private fun releaseWakeLock() {
        runCatching {
            if (wakeLock?.isHeld == true) {
                wakeLock?.release()
            }
        }
        wakeLock = null
    }

    override fun onDestroy() {
        releaseWakeLock()
        runCatching { stopForeground(STOP_FOREGROUND_REMOVE) }
        runCatching { getSystemService(NotificationManager::class.java)?.cancel(NOTIFICATION_ID) }
        isInForeground = false
        super.onDestroy()
    }

    private fun formatElapsed(sec: Int): String {
        val h = sec / 3600
        val m = (sec % 3600) / 60
        val s = sec % 60
        return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%02d:%02d".format(m, s)
    }

    companion object {
        const val CHANNEL_ID = "study_live_updates_v2"
        const val NOTIFICATION_ID = 20261
        const val ACTION_UPDATE = "com.xxtcracked.neo.action.LIVE_UPDATE"
        const val ACTION_TOGGLE_PAUSE = "com.xxtcracked.neo.action.TOGGLE_PAUSE"
        const val ACTION_STOP_TASK = "com.xxtcracked.neo.action.STOP_TASK"
        const val ACTION_SHUTDOWN = "com.xxtcracked.neo.action.SHUTDOWN"
        const val EXTRA_STATE_JSON = "extra_state_json"

        @Volatile
        var lastPromotableCharacteristics: Boolean? = null

        fun postUpdate(context: Context, stateJson: String = "") {
            val intent = Intent(context, StudyLiveUpdateService::class.java).apply {
                action = ACTION_UPDATE
                if (stateJson.isNotBlank()) {
                    putExtra(EXTRA_STATE_JSON, stateJson)
                }
            }
            runCatching { ContextCompat.startForegroundService(context, intent) }
        }

        fun shutdown(context: Context) {
            val intent = Intent(context, StudyLiveUpdateService::class.java).apply {
                action = ACTION_SHUTDOWN
            }
            runCatching { context.startService(intent) }
        }
    }
}
