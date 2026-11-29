package com.xxtcracked.neo.runtime

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Handler
import android.os.Looper
import android.webkit.JavascriptInterface
import android.webkit.WebView
import androidx.core.content.ContextCompat
import com.xxtcracked.neo.service.StudyScreenCaptureService
import org.json.JSONObject
import java.lang.ref.WeakReference
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Coordinates Android native MediaProjection (video-only, zero audio) screen sharing
 * with the ControlPanel WebView's ``getDisplayMedia`` QR-scanning polyfill.
 */
object AndroidScreenShareManager {
    private val mainHandler = Handler(Looper.getMainLooper())
    private var panelWebViewRef: WeakReference<WebView>? = null
    private var appContext: Context? = null

    @Volatile
    private var consentLauncher: (() -> Unit)? = null

    private val frameEvalInFlight = AtomicBoolean(false)

    val jsBridge: Any = object {
        @JavascriptInterface
        fun startScreenShare() {
            mainHandler.post {
                val launcher = consentLauncher
                if (launcher == null) {
                    onCaptureError("NotAllowedError", "当前页面未就绪，请重试屏幕共享")
                } else {
                    launcher.invoke()
                }
            }
        }

        @JavascriptInterface
        fun stopScreenShare() {
            mainHandler.post {
                val ctx = appContext ?: panelWebViewRef?.get()?.context?.applicationContext
                if (ctx != null) {
                    StudyScreenCaptureService.stop(ctx)
                }
            }
        }
    }

    fun attachWebView(webView: WebView) {
        panelWebViewRef = WeakReference(webView)
        appContext = webView.context.applicationContext
    }

    fun setRequestConsentHandler(handler: (() -> Unit)?) {
        consentLauncher = handler
    }

    fun onProjectionResult(context: Context, resultCode: Int, data: Intent?) {
        appContext = context.applicationContext
        if (resultCode != Activity.RESULT_OK || data == null) {
            onCaptureError("NotAllowedError", "已取消屏幕共享授权")
            return
        }
        val intent = Intent(context, StudyScreenCaptureService::class.java).apply {
            action = StudyScreenCaptureService.ACTION_START
            putExtra(StudyScreenCaptureService.EXTRA_RESULT_CODE, resultCode)
            putExtra(StudyScreenCaptureService.EXTRA_RESULT_DATA, data)
        }
        runCatching {
            ContextCompat.startForegroundService(context, intent)
        }.onFailure { err ->
            onCaptureError("AbortError", "启动屏幕共享服务失败：${err.message}")
        }
    }

    fun onCaptureStarted(width: Int, height: Int) {
        frameEvalInFlight.set(false)
        evalJs("window.__neoAndroidScreenShareOnStarted && window.__neoAndroidScreenShareOnStarted($width, $height);")
    }

    fun onFrameCaptured(base64Jpeg: String) {
        if (!frameEvalInFlight.compareAndSet(false, true)) {
            return
        }
        val wv = panelWebViewRef?.get()
        if (wv == null) {
            frameEvalInFlight.set(false)
            return
        }
        mainHandler.post {
            val target = panelWebViewRef?.get()
            if (target == null) {
                frameEvalInFlight.set(false)
                return@post
            }
            val js = "window.__neoAndroidScreenShareOnFrame && window.__neoAndroidScreenShareOnFrame(${JSONObject.quote(base64Jpeg)});"
            runCatching {
                target.evaluateJavascript(js) {
                    frameEvalInFlight.set(false)
                }
            }.onFailure {
                frameEvalInFlight.set(false)
            }
        }
    }

    fun onCaptureError(name: String, message: String) {
        frameEvalInFlight.set(false)
        evalJs(
            "window.__neoAndroidScreenShareOnError && window.__neoAndroidScreenShareOnError(" +
                "${JSONObject.quote(name)}, ${JSONObject.quote(message)});",
        )
    }

    fun onCaptureStopped() {
        frameEvalInFlight.set(false)
        evalJs("window.__neoAndroidScreenShareOnEnded && window.__neoAndroidScreenShareOnEnded();")
    }

    private fun evalJs(script: String) {
        mainHandler.post {
            runCatching {
                panelWebViewRef?.get()?.evaluateJavascript(script, null)
            }
        }
    }
}
