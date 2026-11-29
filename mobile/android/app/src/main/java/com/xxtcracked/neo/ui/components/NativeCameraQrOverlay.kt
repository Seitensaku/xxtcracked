package com.xxtcracked.neo.ui.components

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Matrix
import android.graphics.RectF
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.os.Handler
import android.os.HandlerThread
import android.util.Base64
import android.util.Size
import android.view.Surface
import android.view.TextureView
import android.view.WindowManager
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import com.xxtcracked.neo.runtime.AndroidCameraQrManager
import com.xxtcracked.neo.runtime.DebugLogExporter
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import kotlin.math.abs
import kotlin.math.max

/**
 * Native Android Camera2 rear-camera QR scanner overlay.
 * Renders directly onto a hardware-accelerated TextureView (60fps, continuous autofocus)
 * and periodically samples upright frames for QR decoding in the local web engine.
 */
@Composable
fun NativeCameraQrOverlay(
    statusText: String,
    onDismiss: () -> Unit,
) {
    BackHandler { onDismiss() }

    val context = LocalContext.current
    val controller = remember { RearCamera2Controller(context.applicationContext) }
    var textureViewRef by remember { mutableStateOf<TextureView?>(null) }

    DisposableEffect(controller) {
        onDispose {
            controller.stop()
        }
    }

    // Periodically sample upright frames from TextureView (completely avoids YUV ImageReader stalls!)
    LaunchedEffect(textureViewRef) {
        val tv = textureViewRef ?: return@LaunchedEffect
        val baos = ByteArrayOutputStream(32 * 1024)
        while (isActive) {
            delay(150L)
            if (!tv.isAvailable || tv.width <= 0 || tv.height <= 0 || !controller.isStreaming) {
                continue
            }
            val targetW = 640
            val targetH = ((tv.height.toFloat() / tv.width.toFloat()) * targetW).toInt().coerceIn(360, 960)
            val bmp: Bitmap? = runCatching { tv.getBitmap(targetW, targetH) }.getOrNull()
            if (bmp != null) {
                val b64 = withContext(Dispatchers.Default) {
                    try {
                        baos.reset()
                        bmp.compress(Bitmap.CompressFormat.JPEG, 76, baos)
                        Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP)
                    } catch (_: Throwable) {
                        null
                    } finally {
                        bmp.recycle()
                    }
                }
                if (!b64.isNullOrEmpty()) {
                    AndroidCameraQrManager.onFrameCaptured(b64)
                }
            }
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black),
    ) {
        AndroidView(
            modifier = Modifier.fillMaxSize(),
            factory = { ctx ->
                TextureView(ctx).apply {
                    textureViewRef = this
                    surfaceTextureListener = object : TextureView.SurfaceTextureListener {
                        override fun onSurfaceTextureAvailable(surface: SurfaceTexture, width: Int, height: Int) {
                            controller.start(this@apply, width, height)
                        }

                        override fun onSurfaceTextureSizeChanged(surface: SurfaceTexture, width: Int, height: Int) {
                            controller.configureTransform(this@apply, width, height)
                        }

                        override fun onSurfaceTextureDestroyed(surface: SurfaceTexture): Boolean {
                            controller.stop()
                            return true
                        }

                        override fun onSurfaceTextureUpdated(surface: SurfaceTexture) = Unit
                    }
                }
            },
        )

        // Viewfinder reticle overlay
        Canvas(modifier = Modifier.fillMaxSize()) {
            val boxSize = size.minDimension * 0.66f
            val left = (size.width - boxSize) / 2f
            val top = (size.height - boxSize) / 2f
            val corner = 28.dp.toPx()
            val strokeW = 3.5.dp.toPx()
            val accent = Color(0xFF4FC3F7)

            drawRoundRect(
                color = Color.White.copy(alpha = 0.22f),
                topLeft = Offset(left, top),
                size = androidx.compose.ui.geometry.Size(boxSize, boxSize),
                cornerRadius = CornerRadius(16.dp.toPx(), 16.dp.toPx()),
                style = Stroke(width = 1.dp.toPx()),
            )

            // 4 crisp corner brackets
            val right = left + boxSize
            val bottom = top + boxSize
            // Top-left
            drawLine(accent, Offset(left, top + corner), Offset(left, top), strokeW, StrokeCap.Round)
            drawLine(accent, Offset(left, top), Offset(left + corner, top), strokeW, StrokeCap.Round)
            // Top-right
            drawLine(accent, Offset(right - corner, top), Offset(right, top), strokeW, StrokeCap.Round)
            drawLine(accent, Offset(right, top), Offset(right, top + corner), strokeW, StrokeCap.Round)
            // Bottom-left
            drawLine(accent, Offset(left, bottom - corner), Offset(left, bottom), strokeW, StrokeCap.Round)
            drawLine(accent, Offset(left, bottom), Offset(left + corner, bottom), strokeW, StrokeCap.Round)
            // Bottom-right
            drawLine(accent, Offset(right - corner, bottom), Offset(right, bottom), strokeW, StrokeCap.Round)
            drawLine(accent, Offset(right, bottom - corner), Offset(right, bottom), strokeW, StrokeCap.Round)
        }

        // Top bar
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .align(Alignment.TopCenter)
                .windowInsetsPadding(WindowInsets.safeDrawing)
                .padding(horizontal = 16.dp, vertical = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Surface(
                color = Color.Black.copy(alpha = 0.52f),
                contentColor = Color.White,
                shape = RoundedCornerShape(999.dp),
            ) {
                Text(
                    text = "请扫码签到二维码",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.padding(horizontal = 14.dp, vertical = 8.dp),
                )
            }
            FilledTonalIconButton(
                onClick = onDismiss,
                colors = IconButtonDefaults.filledTonalIconButtonColors(
                    containerColor = Color.Black.copy(alpha = 0.56f),
                    contentColor = Color.White,
                ),
            ) {
                Icon(Icons.Rounded.Close, contentDescription = "关闭相机")
            }
        }

        // Bottom live status pill
        Surface(
            color = Color.Black.copy(alpha = 0.68f),
            contentColor = Color.White,
            shape = RoundedCornerShape(20.dp),
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .windowInsetsPadding(WindowInsets.safeDrawing)
                .padding(horizontal = 20.dp, vertical = 28.dp),
        ) {
            Row(
                modifier = Modifier.padding(horizontal = 16.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                CircularProgressIndicator(
                    color = Color(0xFF4FC3F7),
                    strokeWidth = 2.2.dp,
                    modifier = Modifier.size(16.dp),
                )
                Spacer(Modifier.width(10.dp))
                Text(
                    text = statusText,
                    style = MaterialTheme.typography.bodyMedium,
                    color = Color.White,
                )
            }
        }
    }
}

private class RearCamera2Controller(private val appContext: Context) {
    private var backgroundThread: HandlerThread? = null
    private var backgroundHandler: Handler? = null
    private var cameraDevice: CameraDevice? = null
    private var captureSession: CameraCaptureSession? = null
    private var previewSize: Size = Size(1280, 720)
    private var sensorOrientation: Int = 90
    private var closed = false

    @Volatile
    var isStreaming: Boolean = false
        private set

    @SuppressLint("MissingPermission")
    fun start(textureView: TextureView, viewWidth: Int, viewHeight: Int) {
        stop()
        closed = false
        val camMgr = appContext.getSystemService(Context.CAMERA_SERVICE) as? CameraManager
        if (camMgr == null) {
            AndroidCameraQrManager.onCameraFailed("当前设备不支持相机服务")
            return
        }

        val cameraId = selectRearCameraId(camMgr)
        if (cameraId == null) {
            AndroidCameraQrManager.onCameraFailed("未检测到可用的后置摄像头")
            return
        }

        val chars = runCatching { camMgr.getCameraCharacteristics(cameraId) }.getOrNull()
        sensorOrientation = chars?.get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 90
        val map = chars?.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
        val choices = map?.getOutputSizes(SurfaceTexture::class.java)?.toList().orEmpty()
        previewSize = chooseOptimalSize(choices, viewWidth, viewHeight)

        configureTransform(textureView, viewWidth, viewHeight)

        val thread = HandlerThread("RearCameraQrThread").also { it.start() }
        backgroundThread = thread
        val handler = Handler(thread.looper)
        backgroundHandler = handler

        try {
            camMgr.openCamera(
                cameraId,
                object : CameraDevice.StateCallback() {
                    override fun onOpened(camera: CameraDevice) {
                        if (closed) {
                            runCatching { camera.close() }
                            return
                        }
                        cameraDevice = camera
                        createPreviewSession(camera, textureView, handler)
                    }

                    override fun onDisconnected(camera: CameraDevice) {
                        isStreaming = false
                        runCatching { camera.close() }
                        cameraDevice = null
                    }

                    override fun onError(camera: CameraDevice, error: Int) {
                        isStreaming = false
                        runCatching { camera.close() }
                        cameraDevice = null
                        AndroidCameraQrManager.onCameraFailed("相机打开失败 (code=$error)")
                    }
                },
                handler,
            )
        } catch (t: Throwable) {
            DebugLogExporter.recordAppEvent("CameraQr", "openCamera failed: ${t.message}")
            AndroidCameraQrManager.onCameraFailed("无法打开后置摄像头：${t.message}")
        }
    }

    @Suppress("DEPRECATION")
    private fun createPreviewSession(
        camera: CameraDevice,
        textureView: TextureView,
        handler: Handler,
    ) {
        val st = textureView.surfaceTexture
        if (st == null || closed) {
            runCatching { camera.close() }
            return
        }
        st.setDefaultBufferSize(previewSize.width, previewSize.height)
        val surface = Surface(st)
        try {
            val reqBuilder = camera.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW).apply {
                addTarget(surface)
                set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE)
                set(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_ON)
            }
            camera.createCaptureSession(
                listOf(surface),
                object : CameraCaptureSession.StateCallback() {
                    override fun onConfigured(session: CameraCaptureSession) {
                        if (closed || cameraDevice == null) {
                            runCatching { session.close() }
                            return
                        }
                        captureSession = session
                        runCatching {
                            session.setRepeatingRequest(reqBuilder.build(), null, handler)
                            isStreaming = true
                            DebugLogExporter.recordAppEvent(
                                "CameraQr",
                                "Camera2 rear preview started (${previewSize.width}x${previewSize.height}, sensor=$sensorOrientation)",
                            )
                            AndroidCameraQrManager.onCameraReady()
                        }.onFailure { err ->
                            AndroidCameraQrManager.onCameraFailed("相机预览启动失败：${err.message}")
                        }
                    }

                    override fun onConfigureFailed(session: CameraCaptureSession) {
                        AndroidCameraQrManager.onCameraFailed("相机预览会话配置失败")
                    }
                },
                handler,
            )
        } catch (t: Throwable) {
            AndroidCameraQrManager.onCameraFailed("创建相机预览失败：${t.message}")
        }
    }

    fun configureTransform(textureView: TextureView, viewWidth: Int, viewHeight: Int) {
        if (viewWidth <= 0 || viewHeight <= 0) return
        val rotation = getDisplayRotation()
        val matrix = Matrix()
        val viewRect = RectF(0f, 0f, viewWidth.toFloat(), viewHeight.toFloat())
        val centerX = viewRect.centerX()
        val centerY = viewRect.centerY()

        // Sensor outputs landscape buffer (previewSize.width > previewSize.height).
        // When displayed in portrait, buffer dimensions are swapped relative to view dimensions.
        val isPortraitDisplay = rotation == Surface.ROTATION_0 || rotation == Surface.ROTATION_180
        val bufferW = if (isPortraitDisplay) previewSize.height.toFloat() else previewSize.width.toFloat()
        val bufferH = if (isPortraitDisplay) previewSize.width.toFloat() else previewSize.height.toFloat()

        val scale = max(viewWidth.toFloat() / bufferW, viewHeight.toFloat() / bufferH)
        val scaleX = (bufferW * scale) / viewWidth.toFloat()
        val scaleY = (bufferH * scale) / viewHeight.toFloat()

        if (rotation == Surface.ROTATION_90 || rotation == Surface.ROTATION_270) {
            val bufferRect = RectF(0f, 0f, previewSize.height.toFloat(), previewSize.width.toFloat())
            bufferRect.offset(centerX - bufferRect.centerX(), centerY - bufferRect.centerY())
            matrix.setRectToRect(viewRect, bufferRect, Matrix.ScaleToFit.FILL)
            val rotScale = max(
                viewHeight.toFloat() / previewSize.height.toFloat(),
                viewWidth.toFloat() / previewSize.width.toFloat(),
            )
            matrix.postScale(rotScale, rotScale, centerX, centerY)
            matrix.postRotate((90 * (rotation - 2)).toFloat(), centerX, centerY)
        } else {
            matrix.setScale(scaleX, scaleY, centerX, centerY)
            if (rotation == Surface.ROTATION_180) {
                matrix.postRotate(180f, centerX, centerY)
            }
        }
        textureView.post {
            textureView.setTransform(matrix)
        }
    }

    fun stop() {
        closed = true
        isStreaming = false
        runCatching { captureSession?.close() }
        captureSession = null
        runCatching { cameraDevice?.close() }
        cameraDevice = null
        runCatching {
            backgroundThread?.quitSafely()
            backgroundThread?.join(300L)
        }
        backgroundThread = null
        backgroundHandler = null
    }

    private fun selectRearCameraId(camMgr: CameraManager): String? {
        val ids = runCatching { camMgr.cameraIdList }.getOrNull() ?: return null
        // Strictly prefer LENS_FACING_BACK
        for (id in ids) {
            val facing = runCatching {
                camMgr.getCameraCharacteristics(id).get(CameraCharacteristics.LENS_FACING)
            }.getOrNull()
            if (facing == CameraCharacteristics.LENS_FACING_BACK) return id
        }
        return ids.firstOrNull()
    }

    private fun chooseOptimalSize(choices: List<Size>, viewW: Int, viewH: Int): Size {
        if (choices.isEmpty()) return Size(1280, 720)
        val targetRatio = max(viewW, viewH).toFloat() / max(1, minOf(viewW, viewH)).toFloat()
        val reasonable = choices.filter { it.width in 640..1920 && it.height in 480..1440 }
        val pool = reasonable.ifEmpty { choices }
        return pool.minByOrNull { s ->
            val ratio = max(s.width, s.height).toFloat() / max(1, minOf(s.width, s.height)).toFloat()
            val ratioDiff = abs(ratio - targetRatio)
            val resDiff = abs(s.width - 1280) / 1280f
            ratioDiff * 3f + resDiff
        } ?: Size(1280, 720)
    }

    @Suppress("DEPRECATION")
    private fun getDisplayRotation(): Int {
        val wm = appContext.getSystemService(Context.WINDOW_SERVICE) as? WindowManager
        return runCatching { wm?.defaultDisplay?.rotation ?: Surface.ROTATION_0 }.getOrDefault(Surface.ROTATION_0)
    }
}
