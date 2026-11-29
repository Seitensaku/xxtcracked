package com.xxtcracked.neo.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.SystemClock
import android.util.Base64
import android.util.DisplayMetrics
import android.view.WindowManager
import com.xxtcracked.neo.R
import com.xxtcracked.neo.runtime.AndroidScreenShareManager
import com.xxtcracked.neo.ui.MainActivity
import java.io.ByteArrayOutputStream
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Android 14–17 compliant MediaProjection Foreground Service for QR-code sign-in screen sharing.
 *
 * - Captures ONLY screen video pixels (ZERO audio recording / ZERO audio capture).
 * - Matches the Windows version's 65ms scan cadence (~15 fps) and maxSide = 960px scaling.
 * - Keeps running cleanly if the user switches to WeChat/QQ video call on the same device.
 */
class StudyScreenCaptureService : Service() {

    private var mediaProjection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var captureThread: HandlerThread? = null
    private var captureHandler: Handler? = null

    @Volatile
    private var lastFrameMs: Long = 0L

    @Volatile
    private var stopped = false

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            stopCaptureAndSelf()
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopCaptureAndSelf()
                return START_NOT_STICKY
            }
            ACTION_START -> {
                val resultCode = intent.getIntExtra(EXTRA_RESULT_CODE, 0)
                val resultData: Intent? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    intent.getParcelableExtra(EXTRA_RESULT_DATA, Intent::class.java)
                } else {
                    @Suppress("DEPRECATION")
                    intent.getParcelableExtra(EXTRA_RESULT_DATA)
                }
                if (resultData == null) {
                    AndroidScreenShareManager.onCaptureError("AbortError", "未获取到屏幕共享授权数据")
                    stopSelf()
                    return START_NOT_STICKY
                }
                startProjection(resultCode, resultData)
            }
        }
        return START_NOT_STICKY
    }

    private fun startProjection(resultCode: Int, resultData: Intent) {
        stopped = false
        ensureChannel()
        val notification = buildNotification()

        // Android 14–17 (targetSdk >= 34) REQUIRES startForeground(MEDIA_PROJECTION) BEFORE getMediaProjection()
        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                    NOTIF_ID,
                    notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION,
                )
            } else {
                startForeground(NOTIF_ID, notification)
            }
        }.onFailure { err ->
            AndroidScreenShareManager.onCaptureError("AbortError", "前台共享服务启动失败：${err.message}")
            stopSelf()
            return
        }

        releaseProjectionResources()

        val mpm = getSystemService(MediaProjectionManager::class.java)
        val projection = runCatching { mpm?.getMediaProjection(resultCode, resultData) }.getOrNull()
        if (projection == null) {
            AndroidScreenShareManager.onCaptureError("NotAllowedError", "无法创建系统屏幕共享会话")
            stopCaptureAndSelf()
            return
        }
        mediaProjection = projection

        val thread = HandlerThread("ScreenQrCapture").apply { start() }
        val handler = Handler(thread.looper)
        captureThread = thread
        captureHandler = handler

        // Android 14+ REQUIRES registering callback BEFORE createVirtualDisplay()
        projection.registerCallback(projectionCallback, handler)

        val (capW, capH, dpi) = computeCaptureSize()
        val reader = ImageReader.newInstance(capW, capH, PixelFormat.RGBA_8888, 2)
        imageReader = reader

        reader.setOnImageAvailableListener({ ir ->
            if (stopped) return@setOnImageAvailableListener
            val image = runCatching { ir.acquireLatestImage() }.getOrNull() ?: return@setOnImageAvailableListener
            try {
                val now = SystemClock.uptimeMillis()
                if (now - lastFrameMs < FRAME_INTERVAL_MS) {
                    return@setOnImageAvailableListener
                }
                lastFrameMs = now

                val plane = image.planes.firstOrNull() ?: return@setOnImageAvailableListener
                val buffer = plane.buffer ?: return@setOnImageAvailableListener
                val pixelStride = plane.pixelStride
                val rowStride = plane.rowStride
                val rowPadding = rowStride - pixelStride * capW
                val bmpWidth = capW + if (pixelStride > 0) rowPadding / pixelStride else 0

                val rawBitmap = Bitmap.createBitmap(bmpWidth, capH, Bitmap.Config.ARGB_8888)
                rawBitmap.copyPixelsFromBuffer(buffer)
                val finalBitmap = if (bmpWidth != capW) {
                    Bitmap.createBitmap(rawBitmap, 0, 0, capW, capH).also { rawBitmap.recycle() }
                } else {
                    rawBitmap
                }

                val baos = ByteArrayOutputStream(48 * 1024)
                finalBitmap.compress(Bitmap.CompressFormat.JPEG, 82, baos)
                finalBitmap.recycle()

                val b64 = Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP)
                AndroidScreenShareManager.onFrameCaptured(b64)
            } catch (_: Throwable) {
                // Ignore transient frame drops during rotation or display transition
            } finally {
                runCatching { image.close() }
            }
        }, handler)

        val vd = runCatching {
            projection.createVirtualDisplay(
                "xxtcrackedQrScreen",
                capW,
                capH,
                dpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                reader.surface,
                null,
                handler,
            )
        }.getOrNull()

        if (vd == null) {
            AndroidScreenShareManager.onCaptureError("AbortError", "无法创建虚拟屏幕捕获")
            stopCaptureAndSelf()
            return
        }
        virtualDisplay = vd
        AndroidScreenShareManager.onCaptureStarted(capW, capH)
    }

    private fun computeCaptureSize(): Triple<Int, Int, Int> {
        val wm = getSystemService(WindowManager::class.java)
        val (srcW, srcH, dpi) = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && wm != null) {
            val b = wm.maximumWindowMetrics.bounds
            val density = resources.displayMetrics.densityDpi.coerceAtLeast(160)
            Triple(b.width().coerceAtLeast(360), b.height().coerceAtLeast(640), density)
        } else {
            val dm = DisplayMetrics()
            @Suppress("DEPRECATION")
            wm?.defaultDisplay?.getRealMetrics(dm)
            Triple(
                dm.widthPixels.coerceAtLeast(360),
                dm.heightPixels.coerceAtLeast(640),
                dm.densityDpi.coerceAtLeast(160),
            )
        }
        val scale = min(1f, MAX_SIDE.toFloat() / max(srcW, srcH).toFloat())
        val w = ((srcW * scale).roundToInt().coerceAtLeast(160)) and 1.inv()
        val h = ((srcH * scale).roundToInt().coerceAtLeast(160)) and 1.inv()
        return Triple(w, h, dpi)
    }

    private fun ensureChannel() {
        val nm = getSystemService(NotificationManager::class.java) ?: return
        val existing = nm.getNotificationChannel(CHANNEL_ID)
        if (existing != null) return
        val ch = NotificationChannel(
            CHANNEL_ID,
            "屏幕共享二维码识别",
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = "仅识别屏幕画面中的学习通签到二维码（不采集音频）"
            setSound(null, null)
            enableVibration(false)
        }
        nm.createNotificationChannel(ch)
    }

    private fun buildNotification(): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val contentPi = PendingIntent.getActivity(
            this,
            2101,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val stopIntent = Intent(this, StudyScreenCaptureService::class.java).apply {
            action = ACTION_STOP
        }
        val stopPi = PendingIntent.getService(
            this,
            2102,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification_study)
            .setContentTitle("屏幕共享识别二维码中（仅画面）")
            .setContentText("正在高频检测屏幕中的学习通签到二维码，不采集音频")
            .setOngoing(true)
            .setContentIntent(contentPi)
            .addAction(
                Notification.Action.Builder(null as android.graphics.drawable.Icon?, "停止共享", stopPi).build(),
            )
            .build()
    }

    private fun releaseProjectionResources() {
        runCatching { virtualDisplay?.release() }
        virtualDisplay = null

        runCatching { imageReader?.setOnImageAvailableListener(null, null) }
        runCatching { imageReader?.close() }
        imageReader = null

        runCatching { mediaProjection?.unregisterCallback(projectionCallback) }
        runCatching { mediaProjection?.stop() }
        mediaProjection = null

        runCatching { captureThread?.quitSafely() }
        captureThread = null
        captureHandler = null
    }

    private fun stopCaptureAndSelf() {
        if (stopped) {
            stopSelf()
            return
        }
        stopped = true
        releaseProjectionResources()
        AndroidScreenShareManager.onCaptureStopped()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        if (!stopped) {
            stopped = true
            releaseProjectionResources()
            AndroidScreenShareManager.onCaptureStopped()
        }
        super.onDestroy()
    }

    companion object {
        const val ACTION_START = "com.xxtcracked.neo.action.SCREEN_SHARE_START"
        const val ACTION_STOP = "com.xxtcracked.neo.action.SCREEN_SHARE_STOP"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_RESULT_DATA = "result_data"

        private const val CHANNEL_ID = "study_screen_capture_v1"
        private const val NOTIF_ID = 10042

        // Matches Windows web/app.js exact scan cadence (65ms) and maxSide = 960
        private const val FRAME_INTERVAL_MS = 65L
        private const val MAX_SIDE = 960

        fun stop(context: Context) {
            val intent = Intent(context, StudyScreenCaptureService::class.java).apply {
                action = ACTION_STOP
            }
            runCatching { context.stopService(intent) }
        }
    }
}
