package com.xxtcracked.neo.webview

import android.annotation.SuppressLint
import android.content.Context
import android.content.MutableContextWrapper
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.Message
import android.util.Base64
import android.view.View
import android.view.ViewGroup
import android.webkit.ConsoleMessage
import android.webkit.CookieManager
import android.webkit.JsResult
import android.webkit.PermissionRequest
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import com.xxtcracked.neo.runtime.DebugLogExporter
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.math.abs

enum class ChaoxingBrowserMode {
    DESKTOP,
    MOBILE_PHONE,
}

/**
 * Manages the Android System WebView hosting Chaoxing (https://i.chaoxing.com).
 *
 * Key guarantees:
 * - Uniform proportional scaling (textZoom = 100, LayoutAlgorithm.NORMAL, no forced viewport width
 *   compression) so desktop Chaoxing elements NEVER wrap or misalign when zooming
 * - MIXED_CONTENT_ALWAYS_ALLOW + loadsImagesAutomatically so HTTP/HTTPS course & formula images load
 * - Scroll-compensated main-thread Bitmap screenshot with exact vw/vh DPR crop & blank fallback
 * - Multi-domain HttpOnly cookie extraction & WebView JS console capture for debug log export
 */
class ChaoxingWebViewController(
    private val appContext: Context,
    private val onUrlChanged: (String) -> Unit,
    private val onPageLoaded: (String) -> Unit,
) {
    private val mainHandler = Handler(Looper.getMainLooper())
    private val mutableContext = MutableContextWrapper(appContext)
    private var webView: KeepAliveWebView? = null
    @Volatile
    private var keepVisibleInBackground: Boolean = false
    private var fileChooserCallback: ((ValueCallback<Array<Uri>>, WebChromeClient.FileChooserParams) -> Boolean)? = null
    private var savedStreamVolume: Int = -1
    private var isStreamFallbackMuted: Boolean = false
    @Volatile
    private var isSoftMuted: Boolean = true
    private val _browserMode = MutableStateFlow(ChaoxingBrowserMode.DESKTOP)
    val browserMode: StateFlow<ChaoxingBrowserMode> = _browserMode.asStateFlow()
    private val _chapterMobileUiEnabled = MutableStateFlow(true)
    val chapterMobileUiEnabled: StateFlow<Boolean> = _chapterMobileUiEnabled.asStateFlow()
    @Volatile
    private var chapterAccentHex: String = "#3b6df6"
    private val desktopChromeUa: String by lazy {
        buildDynamicDesktopChromeUa(appContext)
    }
    private val nativePhoneUa: String by lazy {
        buildRealAndroidWebViewUa(appContext)
    }
    @Volatile
    private var currentUserAgent: String = ""
    private var pendingNavSeq: Long = 0L
    private var pendingNavPreviousUrl: String = ""
    private var pendingNavStarted: Boolean = false
    private var pendingNavCallback: (() -> Unit)? = null
    private var pendingNavTimeoutRunnable: Runnable? = null

    fun setFileChooserHandler(
        handler: ((ValueCallback<Array<Uri>>, WebChromeClient.FileChooserParams) -> Boolean)?,
    ) {
        fileChooserCallback = handler
    }

    fun attachActivityContext(activityContext: Context) {
        mutableContext.baseContext = activityContext
    }

    fun detachActivityContext() {
        mutableContext.baseContext = appContext
    }

    /**
     * Custom WebView that keeps Chromium's WebContents in the VISIBLE state while an automated
     * background task (such as chapter video playback) is running. Without this, Android's
     * ViewRootImpl dispatches onWindowVisibilityChanged(View.GONE) on backgrounding, causing
     * Chromium (AwContents / cr_MediaCodecBridge) to release the hardware video decoder and
     * freeze or throttle HTML5 <video>.currentTime even when onResume()/resumeTimers() are called.
     */
    private inner class KeepAliveWebView(context: Context) : WebView(context) {
        private var lastRealWindowVisibility: Int = View.VISIBLE
        private var lastRealViewVisibility: Int = View.VISIBLE

        override fun onWindowVisibilityChanged(visibility: Int) {
            lastRealWindowVisibility = visibility
            if (visibility != View.VISIBLE && keepVisibleInBackground) {
                super.onWindowVisibilityChanged(View.VISIBLE)
                return
            }
            super.onWindowVisibilityChanged(visibility)
        }

        override fun onVisibilityChanged(changedView: View, visibility: Int) {
            if (changedView === this) {
                lastRealViewVisibility = visibility
            }
            if (visibility != View.VISIBLE && keepVisibleInBackground) {
                super.onVisibilityChanged(changedView, View.VISIBLE)
                return
            }
            super.onVisibilityChanged(changedView, visibility)
        }

        fun syncVisibilityKeepAlive(enabled: Boolean) {
            if (enabled) {
                if (lastRealWindowVisibility != View.VISIBLE) {
                    super.onWindowVisibilityChanged(View.VISIBLE)
                }
                if (lastRealViewVisibility != View.VISIBLE) {
                    super.onVisibilityChanged(this, View.VISIBLE)
                }
                onResume()
                resumeTimers()
            } else {
                if (lastRealWindowVisibility != View.VISIBLE) {
                    super.onWindowVisibilityChanged(lastRealWindowVisibility)
                }
                if (lastRealViewVisibility != View.VISIBLE) {
                    super.onVisibilityChanged(this, lastRealViewVisibility)
                }
            }
        }
    }

    fun setBackgroundKeepAlive(enabled: Boolean) {
        if (keepVisibleInBackground == enabled) return
        keepVisibleInBackground = enabled
        DebugLogExporter.recordAppEvent("WebView", "backgroundKeepAlive=$enabled")
        mainHandler.post {
            webView?.syncVisibilityKeepAlive(enabled)
        }
    }

    fun keepAliveInBackground() {
        mainHandler.post {
            webView?.let { wv ->
                if (keepVisibleInBackground) {
                    wv.syncVisibilityKeepAlive(true)
                } else {
                    wv.onResume()
                    wv.resumeTimers()
                }
            }
        }
    }

    fun invokeFileChooser(
        filePathCallback: ValueCallback<Array<Uri>>,
        fileChooserParams: WebChromeClient.FileChooserParams,
    ): Boolean {
        return fileChooserCallback?.invoke(filePathCallback, fileChooserParams) ?: false
    }

    @SuppressLint("SetJavaScriptEnabled")
    fun getOrCreateWebView(activityContext: Context, alwaysForegroundJs: String): WebView {
        mutableContext.baseContext = activityContext
        webView?.let { existing ->
            existing.layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            )
            existing.onResume()
            existing.resumeTimers()
            return existing
        }

        val wv = KeepAliveWebView(mutableContext).apply {
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            )
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                databaseEnabled = true
                loadsImagesAutomatically = true
                blockNetworkImage = false
                // Pure proportional scaling: textZoom MUST stay 100 and LayoutAlgorithm NORMAL
                // so desktop fixed-size boxes, option circles, and math formulas never misalign.
                useWideViewPort = true
                loadWithOverviewMode = true
                setSupportZoom(true)
                builtInZoomControls = true
                displayZoomControls = false
                textZoom = 100
                layoutAlgorithm = WebSettings.LayoutAlgorithm.NORMAL
                mediaPlaybackRequiresUserGesture = false
                setSupportMultipleWindows(true)
                javaScriptCanOpenWindowsAutomatically = true
                mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
                userAgentString = desktopChromeUa
            }
            currentUserAgent = desktopChromeUa

            val cm = CookieManager.getInstance()
            cm.setAcceptCookie(true)
            cm.setAcceptThirdPartyCookies(this, true)

            if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
                val combinedStartJs = buildString {
                    if (alwaysForegroundJs.isNotBlank()) {
                        append(alwaysForegroundJs)
                        append("\n")
                    }
                    append(ChaoxingChapterMobileUiInjector.buildDocumentStartGuardJs())
                }
                WebViewCompat.addDocumentStartJavaScript(
                    this,
                    combinedStartJs,
                    setOf(
                        "https://*.chaoxing.com",
                        "http://*.chaoxing.com",
                        "https://*.xuexitong.com",
                        "http://*.xuexitong.com",
                        "https://*.chaoxing.cc",
                        "https://*.xueyinonline.com",
                        "http://*.xueyinonline.com",
                        "https://*.erya100.com",
                        "https://*.chaoxing.edu.cn",
                        "http://*.chaoxing.edu.cn",
                    ),
                )
            }
            applyWebViewAudioMuteLocked(this, isSoftMuted)

            webViewClient = object : WebViewClient() {
                override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {
                    super.onPageStarted(view, url, favicon)
                    if (pendingNavCallback != null && url.isNotBlank() && url != "about:blank") {
                        pendingNavStarted = true
                    }
                }

                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    val url = request.url?.toString().orEmpty()
                    if (url.startsWith("http://") || url.startsWith("https://")) {
                        if (_browserMode.value == ChaoxingBrowserMode.MOBILE_PHONE &&
                            url.contains("passport2.chaoxing.com/mlogin", ignoreCase = true)
                        ) {
                            val desktopLoginUrl = url.replace("/mlogin", "/login", ignoreCase = true)
                            DebugLogExporter.recordAppEvent(
                                "WebView",
                                "redirect mlogin -> desktop login: $desktopLoginUrl",
                            )
                            applyBrowserModeInternal(ChaoxingBrowserMode.DESKTOP)
                            onUrlChanged(desktopLoginUrl)
                            view.loadUrl(desktopLoginUrl)
                            return true
                        }
                        DebugLogExporter.recordAppEvent("WebView", "navigate -> $url")
                        onUrlChanged(url)
                        return false
                    }
                    DebugLogExporter.recordAppEvent("WebView", "blocked non-http scheme -> $url")
                    return true
                }

                override fun onRenderProcessGone(
                    view: WebView,
                    detail: android.webkit.RenderProcessGoneDetail,
                ): Boolean {
                    DebugLogExporter.recordAppEvent(
                        "WebView",
                        "ChaoxingWebView renderProcessGone didCrash=${detail.didCrash()} priority=${detail.rendererPriorityAtExit()}",
                    )
                    return true
                }

                override fun onPageFinished(view: WebView, url: String) {
                    CookieManager.getInstance().flush()
                    DebugLogExporter.recordAppEvent("WebView", "pageFinished (${_browserMode.value}) -> $url")
                    // Desktop UA + Mobile Responsive Chapter UI (Plan A): preserves 100% desktop auto-study/quiz DOM
                    if (_chapterMobileUiEnabled.value &&
                        _browserMode.value == ChaoxingBrowserMode.DESKTOP &&
                        ChaoxingChapterMobileUiInjector.shouldInject(url)
                    ) {
                        val injectJs = ChaoxingChapterMobileUiInjector.buildInjectJs(chapterAccentHex)
                        view.evaluateJavascript(injectJs, null)
                        view.postDelayed({ view.evaluateJavascript(injectJs, null) }, 650L)
                    }
                    // Only fix vertical top-clipping on passport2 login card without altering widths/zoom
                    if (url.contains("passport2.chaoxing.com")) {
                        view.evaluateJavascript(
                            """
                            (function(){
                              try {
                                var st = document.getElementById('__neo_login_safe');
                                if (!st) {
                                  st = document.createElement('style');
                                  st.id = '__neo_login_safe';
                                  st.textContent = 'html,body{min-height:100%!important;overflow:auto!important;} .main,.login-box,.wrap{top:auto!important;margin-top:24px!important;transform:none!important;}';
                                  document.head.appendChild(st);
                                }
                              } catch(e) {}
                            })();
                            """.trimIndent(),
                            null,
                        )
                    }
                    onUrlChanged(url)
                    onPageLoaded(url)
                    maybeDispatchPendingNavReady(view, url)
                }
            }

            webChromeClient = object : WebChromeClient() {
                override fun onJsAlert(
                    view: WebView?,
                    url: String?,
                    message: String?,
                    result: JsResult?,
                ): Boolean {
                    val msg = message.orEmpty()
                    if (msg.contains("小窗口") || msg.contains("窗口过小")) {
                        DebugLogExporter.recordAppEvent("WebView", "suppressed small-window alert: $msg")
                        result?.confirm()
                        return true
                    }
                    return super.onJsAlert(view, url, message, result)
                }

                override fun onConsoleMessage(consoleMessage: ConsoleMessage): Boolean {
                    DebugLogExporter.recordWebConsole(
                        source = "chaoxing",
                        level = consoleMessage.messageLevel().name,
                        message = "${consoleMessage.message()} (${consoleMessage.sourceId()}:${consoleMessage.lineNumber()})",
                    )
                    return super.onConsoleMessage(consoleMessage)
                }

                override fun onCreateWindow(
                    view: WebView,
                    isDialog: Boolean,
                    isUserGesture: Boolean,
                    resultMsg: Message?,
                ): Boolean {
                    val transport = resultMsg?.obj as? WebView.WebViewTransport ?: return false
                    val tempWebView = WebView(view.context).apply {
                        webViewClient = object : WebViewClient() {
                            override fun shouldOverrideUrlLoading(
                                popup: WebView,
                                request: WebResourceRequest,
                            ): Boolean {
                                val targetUrl = request.url?.toString().orEmpty()
                                if (targetUrl.startsWith("http://") || targetUrl.startsWith("https://")) {
                                    view.loadUrl(targetUrl)
                                }
                                popup.destroy()
                                return true
                            }
                        }
                    }
                    transport.webView = tempWebView
                    resultMsg.sendToTarget()
                    return true
                }

                override fun onShowFileChooser(
                    webView: WebView,
                    filePathCallback: ValueCallback<Array<Uri>>,
                    fileChooserParams: FileChooserParams,
                ): Boolean {
                    return invokeFileChooser(filePathCallback, fileChooserParams)
                }

                override fun onPermissionRequest(request: PermissionRequest) {
                    mainHandler.post { request.grant(request.resources) }
                }
            }

            loadUrl(CHAOXING_HOME_URL)
        }

        webView = wv
        return wv
    }

    fun navigate(url: String) = mainHandler.post {
        if (url.contains("passport2.chaoxing.com", ignoreCase = true)) {
            applyBrowserModeInternal(ChaoxingBrowserMode.DESKTOP)
        }
        webView?.loadUrl(url)
    }
    fun cancelPendingNavigation() {
        mainHandler.post {
            pendingNavSeq++
            pendingNavCallback = null
            pendingNavStarted = false
            pendingNavTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
            pendingNavTimeoutRunnable = null
        }
    }

    private fun maybeDispatchPendingNavReady(view: WebView, finishedUrl: String) {
        val cb = pendingNavCallback ?: return
        if (finishedUrl.isBlank() || finishedUrl == "about:blank") return
        if (!pendingNavStarted && finishedUrl == pendingNavPreviousUrl) return
        val seq = pendingNavSeq
        pendingNavCallback = null
        pendingNavStarted = false
        pendingNavTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
        pendingNavTimeoutRunnable = null
        // Wait 120ms after onPageFinished so Chromium commits the first painted frame before revealing WebView
        view.postDelayed({
            if (seq == pendingNavSeq) {
                cb()
            }
        }, 120L)
    }

    fun navigateWithMode(
        url: String,
        mode: ChaoxingBrowserMode,
        onPageReady: (() -> Unit)? = null,
    ) {
        mainHandler.post {
            pendingNavSeq++
            val seq = pendingNavSeq
            pendingNavTimeoutRunnable?.let { mainHandler.removeCallbacks(it) }
            pendingNavTimeoutRunnable = null
            pendingNavCallback = onPageReady
            pendingNavPreviousUrl = webView?.url.orEmpty()
            pendingNavStarted = false

            applyBrowserModeInternal(mode)
            val wv = webView
            if (wv == null) {
                pendingNavCallback = null
                onPageReady?.invoke()
                return@post
            }
            if (onPageReady != null) {
                val timeoutTask = Runnable {
                    if (seq == pendingNavSeq && pendingNavCallback != null) {
                        val cb = pendingNavCallback
                        pendingNavCallback = null
                        pendingNavStarted = false
                        pendingNavTimeoutRunnable = null
                        DebugLogExporter.recordAppEvent("WebView", "navigateWithMode timeout fallback -> $url")
                        cb?.invoke()
                    }
                }
                pendingNavTimeoutRunnable = timeoutTask
                mainHandler.postDelayed(timeoutTask, 6500L)
            }
            wv.loadUrl(url)
        }
    }

    fun setBrowserMode(mode: ChaoxingBrowserMode, reloadCurrent: Boolean = false) {
        mainHandler.post {
            val changed = _browserMode.value != mode
            applyBrowserModeInternal(mode)
            if (reloadCurrent && (changed || webView?.url != null)) {
                webView?.reload()
            }
        }
    }

    fun setChapterAccentColor(argb: Int) {
        chapterAccentHex = "#%02x%02x%02x".format((argb shr 16) and 0xFF, (argb shr 8) and 0xFF, argb and 0xFF)
    }

    fun setChapterMobileUiEnabled(enabled: Boolean, reloadCurrent: Boolean = true) {
        mainHandler.post {
            val changed = _chapterMobileUiEnabled.value != enabled
            _chapterMobileUiEnabled.value = enabled
            if (changed) {
                DebugLogExporter.recordAppEvent("WebView", "chapterMobileUi -> $enabled")
            }
            if (reloadCurrent && webView?.url != null) {
                webView?.reload()
            }
        }
    }

    private fun applyBrowserModeInternal(mode: ChaoxingBrowserMode) {
        val targetUa = when (mode) {
            ChaoxingBrowserMode.DESKTOP -> desktopChromeUa
            ChaoxingBrowserMode.MOBILE_PHONE -> nativePhoneUa
        }
        val modeChanged = _browserMode.value != mode || currentUserAgent != targetUa
        _browserMode.value = mode
        currentUserAgent = targetUa
        if (modeChanged) {
            DebugLogExporter.recordAppEvent("WebView", "browserMode -> $mode | ua=$targetUa")
        }
        val wv = webView ?: return
        wv.settings.apply {
            when (mode) {
                ChaoxingBrowserMode.DESKTOP -> {
                    userAgentString = targetUa
                    useWideViewPort = true
                    loadWithOverviewMode = true
                }
                ChaoxingBrowserMode.MOBILE_PHONE -> {
                    userAgentString = targetUa
                    useWideViewPort = true
                    loadWithOverviewMode = false
                }
            }
        }
    }

    fun getCurrentUserAgent(): String = currentUserAgent.ifBlank { desktopChromeUa }

    fun goHome() = navigate(CHAOXING_HOME_URL)
    fun goBack() = mainHandler.post { webView?.let { if (it.canGoBack()) it.goBack() } }
    fun goForward() = mainHandler.post { webView?.let { if (it.canGoForward()) it.goForward() } }
    fun reload() = mainHandler.post { webView?.reload() }
    fun zoomIn() = mainHandler.post { webView?.zoomIn() }
    fun zoomOut() = mainHandler.post { webView?.zoomOut() }
    fun canGoBack(): Boolean = webView?.canGoBack() == true
    fun isReady(): Boolean = webView != null

    fun getCurrentUrlSync(): String {
        val wv = webView ?: return ""
        if (Looper.myLooper() == Looper.getMainLooper()) {
            return wv.url.orEmpty()
        }
        val latch = CountDownLatch(1)
        var url = ""
        mainHandler.post {
            url = webView?.url.orEmpty()
            latch.countDown()
        }
        latch.await(2, TimeUnit.SECONDS)
        return url
    }

    fun evaluateJavascriptAsync(script: String, callback: (String) -> Unit) {
        mainHandler.post {
            val wv = webView
            if (wv == null) {
                callback("null")
                return@post
            }
            wv.evaluateJavascript(script) { result ->
                callback(result ?: "null")
            }
        }
    }

    fun evaluateJavascriptSync(script: String, timeoutMs: Long): String? {
        val wv = webView ?: return null
        val latch = CountDownLatch(1)
        var resultStr: String? = null
        mainHandler.post {
            try {
                wv.evaluateJavascript(script) { result ->
                    resultStr = result ?: "null"
                    latch.countDown()
                }
            } catch (_: Throwable) {
                resultStr = null
                latch.countDown()
            }
        }
        val finished = latch.await(timeoutMs.coerceAtLeast(1000L), TimeUnit.MILLISECONDS)
        return if (finished) resultStr else null
    }

    fun captureRectPngBase64(
        x: Double,
        y: Double,
        width: Double,
        height: Double,
        vw: Double,
        vh: Double,
    ): String? {
        val bytes = captureRectPng(x, y, width, height, vw, vh) ?: return null
        return Base64.encodeToString(bytes, Base64.NO_WRAP)
    }

    fun captureRectPng(
        x: Double,
        y: Double,
        width: Double,
        height: Double,
        vw: Double,
        vh: Double,
    ): ByteArray? {
        val latch = CountDownLatch(1)
        var outBytes: ByteArray? = null

        mainHandler.post {
            try {
                val wv = webView
                if (wv != null && wv.width > 0 && wv.height > 0) {
                    val full = Bitmap.createBitmap(wv.width, wv.height, Bitmap.Config.ARGB_8888)
                    val canvas = Canvas(full)
                    canvas.drawColor(Color.WHITE)
                    canvas.save()
                    canvas.translate(-wv.scrollX.toFloat(), -wv.scrollY.toFloat())
                    wv.draw(canvas)
                    canvas.restore()

                    val density = wv.resources.displayMetrics.density.toDouble()
                    val scaleX = if (vw > 50.0) full.width.toDouble() / vw else density
                    val scaleY = if (vh > 50.0) full.height.toDouble() / vh else scaleX

                    val cx = (x * scaleX).toInt().coerceIn(0, (full.width - 20).coerceAtLeast(0))
                    val cy = (y * scaleY).toInt().coerceIn(0, (full.height - 20).coerceAtLeast(0))
                    val cw = (width * scaleX).toInt().coerceIn(20, (full.width - cx).coerceAtLeast(1))
                    val ch = (height * scaleY).toInt().coerceIn(20, (full.height - cy).coerceAtLeast(1))

                    val cropped = Bitmap.createBitmap(full, cx, cy, cw, ch)
                    val narrowClip = cw < (full.width * 0.25).toInt()
                    val cropBlank = cw < 60 || ch < 36 || narrowClip || looksBlank(cropped)
                    val targetBmp = if (cropBlank) {
                        DebugLogExporter.recordAppEvent(
                            "WebView",
                            "captureRectPng fallback->full (${if (narrowClip) "narrowClip" else "cropBlank"}) rect=(${x.toInt()},${y.toInt()},${width.toInt()}x${height.toInt()}) vw=${vw.toInt()} vh=${vh.toInt()} scroll=(${wv.scrollX},${wv.scrollY}) crop=($cx,$cy,${cw}x$ch) full=(${full.width}x${full.height})",
                        )
                        full
                    } else {
                        cropped
                    }

                    val baos = ByteArrayOutputStream()
                    targetBmp.compress(Bitmap.CompressFormat.PNG, 95, baos)
                    outBytes = baos.toByteArray()

                    cropped.recycle()
                    full.recycle()
                }
            } catch (_: Throwable) {
                outBytes = null
            } finally {
                latch.countDown()
            }
        }

        latch.await(10, TimeUnit.SECONDS)
        return outBytes
    }

    /**
     * Vertically stitches multiple cropped PNG viewport slices (passed as a JSON array of base64 PNGs)
     * into a single crisp tall PNG using native Skia Bitmap/Canvas (fast, zero-OOM cap at 4800px height).
     */
    fun stitchPngsVerticallyBase64(b64ListJson: String): String? {
        return runCatching {
            val arr = JSONArray(b64ListJson)
            if (arr.length() == 0) return null
            if (arr.length() == 1) return arr.optString(0).ifBlank { null }

            val bitmaps = ArrayList<Bitmap>(arr.length())
            try {
                for (i in 0 until arr.length()) {
                    val b64 = arr.optString(i)
                    if (b64.isBlank()) continue
                    val raw = Base64.decode(b64, Base64.DEFAULT)
                    val bmp = BitmapFactory.decodeByteArray(raw, 0, raw.size)
                    if (bmp != null && bmp.width > 0 && bmp.height > 0) {
                        bitmaps.add(bmp)
                    }
                }
                if (bitmaps.isEmpty()) return null
                if (bitmaps.size == 1) {
                    val baos = ByteArrayOutputStream()
                    bitmaps[0].compress(Bitmap.CompressFormat.PNG, 95, baos)
                    return Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP)
                }

                val maxW = bitmaps.maxOf { it.width }.coerceAtMost(2400)
                val rawTotalH = bitmaps.sumOf { it.height }
                val scale = if (rawTotalH > 4800) 4800f / rawTotalH.toFloat() else 1f
                val outW = (maxW * scale).toInt().coerceAtLeast(1)
                val outH = (rawTotalH * scale).toInt().coerceAtLeast(1)

                val stitched = Bitmap.createBitmap(outW, outH, Bitmap.Config.ARGB_8888)
                try {
                    val canvas = Canvas(stitched)
                    canvas.drawColor(Color.WHITE)
                    var curY = 0f
                    for (bmp in bitmaps) {
                        val dstW = (bmp.width * scale).toInt().coerceAtLeast(1)
                        val dstH = (bmp.height * scale).toInt().coerceAtLeast(1)
                        val dstRect = android.graphics.Rect(0, curY.toInt(), dstW, curY.toInt() + dstH)
                        canvas.drawBitmap(bmp, null, dstRect, null)
                        curY += dstH
                    }
                    val baos = ByteArrayOutputStream()
                    stitched.compress(Bitmap.CompressFormat.PNG, 92, baos)
                    Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP)
                } finally {
                    stitched.recycle()
                }
            } finally {
                bitmaps.forEach { runCatching { it.recycle() } }
            }
        }.getOrNull()
    }

    private fun looksBlank(bmp: Bitmap): Boolean {
        val bw = bmp.width
        val bh = bmp.height
        if (bw < 24 || bh < 24) return true
        // Inspect the interior 80% so a thin 1px border/edge along the margin never hides a blank crop
        val xStart = (bw * 0.10).toInt().coerceIn(0, bw - 1)
        val xEnd = (bw * 0.90).toInt().coerceIn(xStart + 1, bw)
        val yStart = (bh * 0.10).toInt().coerceIn(0, bh - 1)
        val yEnd = (bh * 0.90).toInt().coerceIn(yStart + 1, bh)
        val innerW = (xEnd - xStart).coerceAtLeast(1)
        val innerH = (yEnd - yStart).coerceAtLeast(1)
        val stepX = (innerW / 24).coerceAtLeast(1)
        val stepY = (innerH / 18).coerceAtLeast(1)
        val bg = bmp.getPixel(xStart, yStart)
        val r0 = Color.red(bg)
        val g0 = Color.green(bg)
        val b0 = Color.blue(bg)
        var total = 0
        var diff = 0
        var px = xStart
        while (px < xEnd) {
            var py = yStart
            while (py < yEnd) {
                total++
                val p = bmp.getPixel(px, py)
                if (abs(Color.red(p) - r0) + abs(Color.green(p) - g0) + abs(Color.blue(p) - b0) > 25) {
                    diff++
                }
                py += stepY
            }
            px += stepX
        }
        val minDiff = (total * 0.018).toInt().coerceAtLeast(12)
        return diff < minDiff
    }

    fun getChaoxingCookiesJson(): String {
        val cm = CookieManager.getInstance()
        val domains = listOf(
            "https://chaoxing.com/" to ".chaoxing.com",
            "https://i.chaoxing.com/" to ".chaoxing.com",
            "https://passport2.chaoxing.com/" to ".chaoxing.com",
            "https://mooc1.chaoxing.com/" to "mooc1.chaoxing.com",
            "https://mooc1-1.chaoxing.com/" to "mooc1-1.chaoxing.com",
            "https://mooc1-api.chaoxing.com/" to "mooc1-api.chaoxing.com",
            "https://mooc2-ans.chaoxing.com/" to "mooc2-ans.chaoxing.com",
            "https://mobilelearn.chaoxing.com/" to "mobilelearn.chaoxing.com",
            "https://notice.chaoxing.com/" to "notice.chaoxing.com",
            "https://exam-ans.chaoxing.com/" to "exam-ans.chaoxing.com",
            "https://pan-yz.chaoxing.com/" to "pan-yz.chaoxing.com",
        )
        val seen = LinkedHashSet<String>()
        val arr = JSONArray()

        for ((url, domain) in domains) {
            val raw = cm.getCookie(url).orEmpty()
            if (raw.isBlank()) continue
            for (pair in raw.split(';')) {
                val idx = pair.indexOf('=')
                if (idx <= 0) continue
                val name = pair.substring(0, idx).trim()
                val value = pair.substring(idx + 1).trim()
                val dedupeKey = "$domain|$name"
                if (name.isEmpty() || !seen.add(dedupeKey)) continue
                arr.put(
                    JSONObject().apply {
                        put("name", name)
                        put("value", value)
                        put("domain", domain)
                        put("path", "/")
                        put("secure", true)
                    }
                )
            }
        }
        return arr.toString()
    }

    private fun applyWebViewAudioMuteLocked(wv: WebView, muted: Boolean): Boolean {
        if (WebViewFeature.isFeatureSupported(WebViewFeature.MUTE_AUDIO)) {
            val applied = runCatching {
                WebViewCompat.setAudioMuted(wv, muted)
                true
            }.getOrDefault(false)
            if (applied) {
                return true
            }
        }
        return false
    }

    fun setSoftMuted(muted: Boolean): Boolean {
        isSoftMuted = muted
        val supportsWebViewMute = WebViewFeature.isFeatureSupported(WebViewFeature.MUTE_AUDIO)
        if (supportsWebViewMute) {
            // Prefer Chromium per-WebView audio output mute (does NOT touch system STREAM_MUSIC volume,
            // and keeps HTML5 video.muted == false so Chaoxing still detects normal unmuted playback).
            mainHandler.post {
                webView?.let { wv -> applyWebViewAudioMuteLocked(wv, muted) }
            }
            return isSoftMuted
        }
        // Fallback for older WebView runtimes without MUTE_AUDIO support
        val am = appContext.getSystemService(AudioManager::class.java) ?: return isSoftMuted
        runCatching {
            if (muted && !isStreamFallbackMuted) {
                savedStreamVolume = am.getStreamVolume(AudioManager.STREAM_MUSIC)
                am.setStreamVolume(AudioManager.STREAM_MUSIC, 0, 0)
                isStreamFallbackMuted = true
            } else if (!muted && isStreamFallbackMuted) {
                val restore = if (savedStreamVolume >= 0) savedStreamVolume else am.getStreamMaxVolume(AudioManager.STREAM_MUSIC) / 3
                am.setStreamVolume(AudioManager.STREAM_MUSIC, restore, 0)
                isStreamFallbackMuted = false
            }
        }
        return isSoftMuted
    }

    companion object {
        const val CHAOXING_HOME_URL = "https://i.chaoxing.com"
        private const val FALLBACK_CHROME_VERSION = "135.0.0.0"

        @Volatile
        private var cachedChromeVersion: String? = null

        fun resolveRealChromeVersion(context: Context): String {
            cachedChromeVersion?.let { return it }
            val resolved = runCatching {
                val rawVer = WebViewCompat.getCurrentWebViewPackage(context)?.versionName.orEmpty()
                Regex("""\d+(?:\.\d+)+""").find(rawVer)?.value.orEmpty()
            }.getOrDefault("").ifBlank {
                val defaultUa = runCatching { WebSettings.getDefaultUserAgent(context) }.getOrDefault("")
                Regex("""Chrome/([\d.]+)""").find(defaultUa)?.groupValues?.getOrNull(1).orEmpty()
            }.ifBlank { FALLBACK_CHROME_VERSION }
            cachedChromeVersion = resolved
            return resolved
        }

        /** Real unreduced Android System WebView UA built dynamically from this device's OS, model, Build ID, and WebView version. */
        fun buildRealAndroidWebViewUa(context: Context): String {
            val release = Build.VERSION.RELEASE?.trim().orEmpty().ifBlank { "15" }
            val model = Build.MODEL?.trim().orEmpty().ifBlank { "Mobile" }
            val buildId = Build.ID?.trim().orEmpty()
            val devicePart = if (buildId.isNotBlank()) "$model Build/$buildId" else model
            val chromeVersion = resolveRealChromeVersion(context)
            return "Mozilla/5.0 (Linux; Android $release; $devicePart; wv) " +
                "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 " +
                "Chrome/$chromeVersion Mobile Safari/537.36"
        }

        /** Dynamic desktop Chrome UA synchronized with the device's real installed WebView Chromium version. */
        fun buildDynamicDesktopChromeUa(context: Context): String {
            val chromeVersion = resolveRealChromeVersion(context)
            return "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 " +
                "(KHTML, like Gecko) Chrome/$chromeVersion Safari/537.36"
        }
    }
}
