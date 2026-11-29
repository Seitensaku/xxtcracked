package com.xxtcracked.neo.runtime

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Handler
import android.os.Looper
import android.webkit.JavascriptInterface
import android.webkit.WebView
import androidx.core.content.ContextCompat
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONObject
import java.lang.ref.WeakReference
import java.util.concurrent.atomic.AtomicBoolean

data class CameraQrUiState(
    val active: Boolean = false,
    val statusText: String = "请将后置摄像头对准签到二维码...",
)

/**
 * Coordinates the native Android Camera2 rear-camera QR scanner overlay with
 * the ControlPanel WebView's QR decoder and sign-in submit pipeline.
 *
 * Uses native TextureView + Camera2 preview instead of WebView getUserMedia
 * to avoid Chromium VideoCapture YUV stalls on Xiaomi/Adreno Android 16 devices.
 */
object AndroidCameraQrManager {
    private val mainHandler = Handler(Looper.getMainLooper())
    private var panelWebViewRef: WeakReference<WebView>? = null
    private var appContext: Context? = null

    @Volatile
    private var permissionRequester: (() -> Unit)? = null

    private var waitingForPermission = false
    private val frameEvalInFlight = AtomicBoolean(false)

    private val _uiState = MutableStateFlow(CameraQrUiState())
    val uiState: StateFlow<CameraQrUiState> = _uiState.asStateFlow()

    val jsBridge: Any = object {
        @JavascriptInterface
        fun startCameraQr() {
            mainHandler.post {
                requestStart()
            }
        }

        @JavascriptInterface
        fun stopCameraQr() {
            mainHandler.post {
                stopInternal(notifyJs = false)
            }
        }

        @JavascriptInterface
        fun updateStatus(text: String) {
            mainHandler.post {
                if (_uiState.value.active && text.isNotBlank()) {
                    _uiState.value = _uiState.value.copy(statusText = text)
                }
            }
        }
    }

    fun attachWebView(webView: WebView) {
        panelWebViewRef = WeakReference(webView)
        appContext = webView.context.applicationContext
    }

    fun setPermissionRequester(handler: (() -> Unit)?) {
        permissionRequester = handler
    }

    private fun requestStart() {
        val ctx = appContext ?: panelWebViewRef?.get()?.context?.applicationContext
        if (ctx == null) {
            notifyError("AbortError", "当前页面未就绪，请重试")
            return
        }
        val granted = ContextCompat.checkSelfPermission(
            ctx,
            Manifest.permission.CAMERA,
        ) == PackageManager.PERMISSION_GRANTED
        if (granted) {
            openOverlay()
            return
        }
        val requester = permissionRequester
        if (requester == null) {
            notifyError("NotAllowedError", "无法请求相机权限，请重试")
            return
        }
        waitingForPermission = true
        requester.invoke()
    }

    fun onPermissionResult(granted: Boolean) {
        mainHandler.post {
            if (!waitingForPermission) return@post
            waitingForPermission = false
            if (granted) {
                openOverlay()
            } else {
                notifyError("NotAllowedError", "未授予相机权限，请在系统设置中允许使用相机")
            }
        }
    }

    private fun openOverlay() {
        frameEvalInFlight.set(false)
        _uiState.value = CameraQrUiState(
            active = true,
            statusText = "正在启动后置摄像头...",
        )
        DebugLogExporter.recordAppEvent("CameraQr", "openOverlay")
    }

    fun onCameraReady() {
        mainHandler.post {
            if (_uiState.value.active) {
                _uiState.value = _uiState.value.copy(
                    statusText = "请将后置摄像头对准签到二维码...",
                )
            }
        }
    }

    fun onCameraFailed(message: String) {
        mainHandler.post {
            stopInternal(notifyJs = false)
            notifyError("CameraError", message)
        }
    }

    fun dismissByUser() {
        mainHandler.post {
            stopInternal(notifyJs = true)
        }
    }

    private fun stopInternal(notifyJs: Boolean) {
        val wasActive = _uiState.value.active
        frameEvalInFlight.set(false)
        waitingForPermission = false
        _uiState.value = CameraQrUiState(active = false)
        if (wasActive && notifyJs) {
            evalJs("window.__neoAndroidCameraOnClosed && window.__neoAndroidCameraOnClosed();")
        }
    }

    fun onFrameCaptured(base64Jpeg: String) {
        if (!_uiState.value.active) return
        if (!frameEvalInFlight.compareAndSet(false, true)) return
        val wv = panelWebViewRef?.get()
        if (wv == null) {
            frameEvalInFlight.set(false)
            return
        }
        mainHandler.post {
            val target = panelWebViewRef?.get()
            if (target == null || !_uiState.value.active) {
                frameEvalInFlight.set(false)
                return@post
            }
            val js = "window.__neoAndroidCameraOnFrame && window.__neoAndroidCameraOnFrame(${JSONObject.quote(base64Jpeg)});"
            runCatching {
                target.evaluateJavascript(js) {
                    frameEvalInFlight.set(false)
                }
            }.onFailure {
                frameEvalInFlight.set(false)
            }
        }
    }

    private fun notifyError(name: String, message: String) {
        DebugLogExporter.recordAppEvent("CameraQr", "error($name): $message")
        evalJs(
            "window.__neoAndroidCameraOnError && window.__neoAndroidCameraOnError(" +
                "${JSONObject.quote(name)}, ${JSONObject.quote(message)});",
        )
    }

    private fun evalJs(script: String) {
        mainHandler.post {
            runCatching {
                panelWebViewRef?.get()?.evaluateJavascript(script, null)
            }
        }
    }
}
