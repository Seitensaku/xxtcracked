package com.xxtcracked.neo.ui.components

import android.annotation.SuppressLint
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.webkit.ConsoleMessage
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView
import com.xxtcracked.neo.runtime.AndroidCameraPermissionHelper
import com.xxtcracked.neo.runtime.AndroidCameraQrManager
import com.xxtcracked.neo.runtime.AndroidScreenShareManager
import com.xxtcracked.neo.runtime.CliPluginManager
import com.xxtcracked.neo.runtime.CliPluginUiState
import com.xxtcracked.neo.runtime.DebugLogExporter
import com.xxtcracked.neo.runtime.PythonBackendManager
import com.xxtcracked.neo.service.LiveUpdateState
import com.xxtcracked.neo.ui.theme.Material3WebInjector
import org.json.JSONObject

private val AI_GLOW_STAGES = setOf(
    "inspecting",
    "preview",
    "scanning",
    "browsing",
    "capturing",
    "thinking",
    "filling",
    "video_quiz",
    "submitting",
)

enum class AnsweringTouchLockPhase(val promptText: String) {
    COLLECTING("AI 正在采集数据，手动操作请停止任务后执行"),
    THINKING("AI 正在思考答题，手动操作请停止任务后执行"),
    FILLING("AI 正在填入答案，手动操作请停止任务后执行"),
}

private val COLLECTING_LOCK_STAGES = setOf(
    "inspecting",
    "preview",
    "scanning",
    "browsing",
    "capturing",
)

private val THINKING_LOCK_STAGES = setOf(
    "thinking",
    "video_quiz",
)

private val FILLING_LOCK_STAGES = setOf(
    "filling",
    "submitting",
)

private val ANSWERING_LOCK_MODES = setOf(
    "exam",
    "homework",
    "chapter",
)

fun LiveUpdateState.answeringTouchLockPhase(): AnsweringTouchLockPhase? {
    if (!running || paused) return null
    val isAnsweringScope = mode in ANSWERING_LOCK_MODES || kind == "solve"
    if (!isAnsweringScope) return null
    return when (stage) {
        in COLLECTING_LOCK_STAGES -> {
            if (stage == "inspecting" && kind != "solve" && mode == "chapter") null
            else AnsweringTouchLockPhase.COLLECTING
        }
        in THINKING_LOCK_STAGES -> AnsweringTouchLockPhase.THINKING
        in FILLING_LOCK_STAGES -> AnsweringTouchLockPhase.FILLING
        else -> if (kind == "solve") AnsweringTouchLockPhase.THINKING else null
    }
}

fun LiveUpdateState.shouldShowGeminiGlow(): Boolean {
    return running && (kind == "solve" || stage in AI_GLOW_STAGES)
}

@SuppressLint("ClickableViewAccessibility")
@Composable
fun ChaoxingWebViewSlot(
    visible: Boolean,
    touchLocked: Boolean = false,
    onLockedTouch: () -> Unit = {},
    modifier: Modifier = Modifier,
) {
    val initJs = PythonBackendManager.getAlwaysForegroundInitJs()
    val latestTouchLocked by rememberUpdatedState(touchLocked)
    val latestOnLockedTouch by rememberUpdatedState(onLockedTouch)

    AndroidView(
        modifier = modifier,
        factory = { ctx ->
            val wv = PythonBackendManager.chaoxingController!!.getOrCreateWebView(ctx, initJs)
            (wv.parent as? ViewGroup)?.removeView(wv)
            wv.layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            )
            wv.visibility = if (visible) View.VISIBLE else View.INVISIBLE
            wv.isFocusable = visible
            wv.isFocusableInTouchMode = visible
            wv.descendantFocusability = if (visible) {
                ViewGroup.FOCUS_AFTER_DESCENDANTS
            } else {
                ViewGroup.FOCUS_BLOCK_DESCENDANTS
            }
            wv.setOnTouchListener { _, event ->
                if (latestTouchLocked) {
                    if (event.actionMasked == MotionEvent.ACTION_DOWN) {
                        latestOnLockedTouch()
                    }
                    true
                } else {
                    false
                }
            }
            wv
        },
        update = { wv ->
            val target = if (visible) View.VISIBLE else View.INVISIBLE
            if (wv.visibility != target) {
                wv.visibility = target
                if (visible) {
                    wv.isFocusable = true
                    wv.isFocusableInTouchMode = true
                    wv.descendantFocusability = ViewGroup.FOCUS_AFTER_DESCENDANTS
                    wv.requestLayout()
                } else {
                    // Prevent hidden Chaoxing WebView from stealing focus/IME from Compose or ControlPanelWebView
                    wv.clearFocus()
                    wv.isFocusable = false
                    wv.isFocusableInTouchMode = false
                    wv.descendantFocusability = ViewGroup.FOCUS_BLOCK_DESCENDANTS
                }
            }
            if (touchLocked && wv.hasFocus()) {
                wv.clearFocus()
                wv.cancelLongPress()
            }
        },
    )
}

private class AndroidDebugLogJsBridge(
    private val onExportLogs: () -> Unit,
) {
    @JavascriptInterface
    fun exportLogs() {
        onExportLogs()
    }
}

private class AndroidAuthClipboardJsBridge(
    private val context: Context,
) {
    @JavascriptInterface
    fun readClipboardText(): String {
        return runCatching {
            val cm = context.getSystemService(ClipboardManager::class.java) ?: return ""
            if (!cm.hasPrimaryClip()) return ""
            val clip = cm.primaryClip ?: return ""
            if (clip.itemCount <= 0) return ""
            clip.getItemAt(0)?.coerceToText(context)?.toString()?.trim().orEmpty()
        }.getOrDefault("")
    }
}

private class AndroidCliPluginJsBridge(
    private val context: Context,
) {
    @JavascriptInterface
    fun getPluginStatusesJson(): String = CliPluginManager.getAllStatusesJson(context)

    @JavascriptInterface
    fun downloadPlugin(target: String) {
        CliPluginManager.requestDownloadOrInstall(context, target)
    }

    @JavascriptInterface
    fun checkPluginUpdate(target: String) {
        CliPluginManager.checkForPluginUpdate(context, target)
    }

    @JavascriptInterface
    fun uninstallPlugin(target: String) {
        CliPluginManager.uninstallPlugin(context, target)
    }
}

private class AndroidChaoxingAppJsBridge(
    private val context: Context,
) {
    @JavascriptInterface
    fun openChaoxingApp(): Boolean {
        val launch = runCatching {
            context.packageManager.getLaunchIntentForPackage("com.chaoxing.mobile")
        }.getOrNull()
        if (launch != null) {
            launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            return runCatching {
                context.startActivity(launch)
                true
            }.getOrDefault(false)
        }
        val fallback = Intent(Intent.ACTION_VIEW, Uri.parse("chaoxing://")).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        return runCatching {
            context.startActivity(fallback)
            true
        }.getOrDefault(false)
    }
}

private class AndroidLiveUpdateJsBridge(
    private val context: Context,
) {
    @JavascriptInterface
    fun openSettings() {
        com.xxtcracked.neo.runtime.LiveUpdateBrandHelper.openBrandLiveUpdateSettings(context)
    }

    @JavascriptInterface
    fun getStatusJson(): String {
        return com.xxtcracked.neo.runtime.LiveUpdateBrandHelper.buildStatusJson(context)
    }
}

private class AndroidThemeJsBridge(
    private val context: Context,
) {
    @JavascriptInterface
    fun getStyle(): String {
        com.xxtcracked.neo.ui.theme.AndroidThemePreferences.ensureLoaded(context)
        return com.xxtcracked.neo.ui.theme.AndroidThemePreferences.style.value.key
    }

    @JavascriptInterface
    fun setStyle(style: String) {
        com.xxtcracked.neo.ui.theme.AndroidThemePreferences.setStyle(context, style)
    }
}

private fun serializeCliPluginStates(states: Map<String, CliPluginUiState>): String {
    val root = JSONObject()
    for ((key, st) in states) {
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

@SuppressLint("SetJavaScriptEnabled", "ClickableViewAccessibility")
@Composable
fun ControlPanelWebViewSlot(
    uiUrl: String,
    m3SkinJs: String,
    targetWebTab: String,
    interactive: Boolean,
    dialogOverlayOpen: Boolean,
    onExportLogs: () -> Unit,
    modifier: Modifier = Modifier,
    backgroundColorArgb: Int? = null,
    signDetectRequestSeq: Int = 0,
    onTabReady: ((String) -> Unit)? = null,
) {
    var webViewRef by remember { mutableStateOf<WebView?>(null) }
    val latestSkinJs by rememberUpdatedState(m3SkinJs)
    val latestTargetTab by rememberUpdatedState(targetWebTab)
    val latestOnExportLogs by rememberUpdatedState(onExportLogs)
    val latestOnTabReady by rememberUpdatedState(onTabReady)
    val pluginStates by CliPluginManager.states.collectAsState()
    val pluginStatesJson = remember(pluginStates) { serializeCliPluginStates(pluginStates) }
    val latestPluginStatesJson by rememberUpdatedState(pluginStatesJson)

    LaunchedEffect(m3SkinJs) {
        val wv = webViewRef ?: return@LaunchedEffect
        wv.evaluateJavascript(m3SkinJs, null)
    }

    LaunchedEffect(pluginStatesJson) {
        val wv = webViewRef ?: return@LaunchedEffect
        wv.evaluateJavascript(
            "window.__neoAndroidRefreshPlugins && window.__neoAndroidRefreshPlugins(${JSONObject.quote(pluginStatesJson)});",
            null,
        )
    }

    LaunchedEffect(targetWebTab, interactive) {
        val wv = webViewRef ?: return@LaunchedEffect
        val tab = targetWebTab
        wv.evaluateJavascript(Material3WebInjector.buildSwitchTabJs(tab)) {
            wv.postDelayed({
                if (latestTargetTab == tab) latestOnTabReady?.invoke(tab)
            }, 36L)
        }
    }

    LaunchedEffect(signDetectRequestSeq) {
        if (signDetectRequestSeq <= 0) return@LaunchedEffect
        val wv = webViewRef ?: return@LaunchedEffect
        wv.postDelayed({
            wv.evaluateJavascript(
                """
                (function(){
                  try {
                    if (typeof window.__neoCloseSignHistoryDetail === 'function') {
                      window.__neoCloseSignHistoryDetail();
                    }
                    var tc = document.querySelector('#tab-sign .tab-content') || document.querySelector('.tab-content');
                    if (tc) tc.scrollTop = 0;
                    var card = document.getElementById('signDetectCard');
                    if (card && typeof card.scrollIntoView === 'function') {
                      card.scrollIntoView({ behavior: 'smooth', block: 'start' });
                    }
                    var btn = document.getElementById('btnDetectSigns');
                    if (btn && !btn.disabled) {
                      btn.click();
                    }
                  } catch (_) {}
                })();
                """.trimIndent(),
                null,
            )
        }, 120L)
    }

    LaunchedEffect(Unit) {
        PythonBackendManager.windowFocusEvents.collect {
            webViewRef?.evaluateJavascript(
                "window.__neoAndroidCheckAuthClipboard && window.__neoAndroidCheckAuthClipboard(); window.__neoAndroidRefreshLiveUpdateBtn && window.__neoAndroidRefreshLiveUpdateBtn();",
                null,
            )
        }
    }

    LaunchedEffect(interactive, dialogOverlayOpen) {
        val wv = webViewRef ?: return@LaunchedEffect
        if (interactive && !dialogOverlayOpen) {
            wv.isFocusable = true
            wv.isFocusableInTouchMode = true
            wv.descendantFocusability = ViewGroup.FOCUS_AFTER_DESCENDANTS
            wv.onResume()
            wv.resumeTimers()
            wv.post {
                wv.requestLayout()
                wv.invalidate()
                wv.requestFocus()
            }
            // Force Chromium WebView on OriginOS / HyperOS to rasterize tiles after moving from offscreen -> onscreen
            wv.postDelayed({
                wv.requestLayout()
                wv.invalidate()
                wv.evaluateJavascript(
                    "(function(){try{document.documentElement.style.transform='translateZ(0)';void document.body.offsetHeight;setTimeout(function(){document.documentElement.style.transform='';},40);}catch(_){}})();",
                    null,
                )
            }, 80L)
        } else if (!interactive) {
            wv.clearFocus()
            wv.isFocusable = false
            wv.isFocusableInTouchMode = false
            wv.descendantFocusability = ViewGroup.FOCUS_BLOCK_DESCENDANTS
        }
    }

    AndroidView(
        modifier = modifier,
        factory = { ctx ->
            WebView(ctx).apply {
                webViewRef = this
                if (backgroundColorArgb != null) {
                    setBackgroundColor(backgroundColorArgb)
                }
                isFocusable = true
                isFocusableInTouchMode = true
                AndroidScreenShareManager.attachWebView(this)
                addJavascriptInterface(AndroidScreenShareManager.jsBridge, "AndroidScreenShare")
                AndroidCameraQrManager.attachWebView(this)
                addJavascriptInterface(AndroidCameraQrManager.jsBridge, "AndroidCameraQr")
                addJavascriptInterface(
                    AndroidDebugLogJsBridge { post { latestOnExportLogs() } },
                    "AndroidDebugLogBridge",
                )
                addJavascriptInterface(
                    AndroidAuthClipboardJsBridge(ctx.applicationContext),
                    "AndroidAuthClipboardBridge",
                )
                addJavascriptInterface(
                    AndroidCliPluginJsBridge(ctx.applicationContext),
                    "AndroidCliPluginBridge",
                )
                addJavascriptInterface(
                    AndroidChaoxingAppJsBridge(ctx.applicationContext),
                    "AndroidChaoxingApp",
                )
                addJavascriptInterface(
                    AndroidLiveUpdateJsBridge(ctx.applicationContext),
                    "AndroidLiveUpdateBridge",
                )
                addJavascriptInterface(
                    AndroidThemeJsBridge(ctx.applicationContext),
                    "AndroidThemeBridge",
                )
                layoutParams = ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT,
                )
                isVerticalScrollBarEnabled = false
                isHorizontalScrollBarEnabled = false
                overScrollMode = View.OVER_SCROLL_ALWAYS
                setOnTouchListener { v, event ->
                    when (event.actionMasked) {
                        MotionEvent.ACTION_DOWN -> {
                            v.isFocusable = true
                            v.isFocusableInTouchMode = true
                            if (!v.hasFocus()) {
                                v.requestFocus()
                                v.requestFocusFromTouch()
                            }
                            v.parent?.requestDisallowInterceptTouchEvent(true)
                        }
                        MotionEvent.ACTION_MOVE -> {
                            v.parent?.requestDisallowInterceptTouchEvent(true)
                        }
                        MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                            v.parent?.requestDisallowInterceptTouchEvent(false)
                        }
                    }
                    false
                }
                settings.apply {
                    javaScriptEnabled = true
                    domStorageEnabled = true
                    databaseEnabled = true
                    loadsImagesAutomatically = true
                    blockNetworkImage = false
                    useWideViewPort = true
                    loadWithOverviewMode = true
                    textZoom = 100
                    mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
                    mediaPlaybackRequiresUserGesture = false
                }
                webViewClient = object : WebViewClient() {
                    override fun onPageStarted(view: WebView, url: String, favicon: android.graphics.Bitmap?) {
                        DebugLogExporter.recordAppEvent("PanelWV", "onPageStarted url=$url size=${view.width}x${view.height}")
                        super.onPageStarted(view, url, favicon)
                    }

                    override fun onReceivedError(
                        view: WebView,
                        request: android.webkit.WebResourceRequest,
                        error: android.webkit.WebResourceError,
                    ) {
                        DebugLogExporter.recordAppEvent(
                            "PanelWV",
                            "onReceivedError main=${request.isForMainFrame} code=${error.errorCode} desc=${error.description} url=${request.url}",
                        )
                        super.onReceivedError(view, request, error)
                    }

                    override fun onReceivedHttpError(
                        view: WebView,
                        request: android.webkit.WebResourceRequest,
                        errorResponse: android.webkit.WebResourceResponse,
                    ) {
                        DebugLogExporter.recordAppEvent(
                            "PanelWV",
                            "onReceivedHttpError main=${request.isForMainFrame} status=${errorResponse.statusCode} url=${request.url}",
                        )
                        super.onReceivedHttpError(view, request, errorResponse)
                    }

                    override fun onRenderProcessGone(
                        view: WebView,
                        detail: android.webkit.RenderProcessGoneDetail,
                    ): Boolean {
                        DebugLogExporter.recordAppEvent(
                            "WebView",
                            "ControlPanelWebView renderProcessGone didCrash=${detail.didCrash()} priority=${detail.rendererPriorityAtExit()}",
                        )
                        return true
                    }

                    override fun onPageFinished(view: WebView, url: String) {
                        DebugLogExporter.recordAppEvent("PanelWV", "onPageFinished url=$url size=${view.width}x${view.height}")
                        val tab = latestTargetTab
                        view.evaluateJavascript(latestSkinJs, null)
                        view.evaluateJavascript(Material3WebInjector.buildSwitchTabJs(tab)) {
                            view.postDelayed({ latestOnTabReady?.invoke(tab) }, 70L)
                        }
                        view.evaluateJavascript(
                            "window.__neoAndroidRefreshPlugins && window.__neoAndroidRefreshPlugins(${JSONObject.quote(latestPluginStatesJson)});",
                            null,
                        )
                        view.postDelayed({
                            view.evaluateJavascript(
                                """
                                (function(){
                                  try {
                                    var ob = document.getElementById('onboardingOverlay');
                                    var obSt = ob ? getComputedStyle(ob) : null;
                                    var obRect = ob ? ob.getBoundingClientRect() : null;
                                    var st0 = document.querySelector('.ob-stage.active');
                                    return JSON.stringify({
                                      ready: document.readyState,
                                      vp: window.innerWidth + 'x' + window.innerHeight,
                                      bodyCls: document.body ? document.body.className : '',
                                      bodyLen: document.body ? document.body.innerHTML.length : 0,
                                      obCls: ob ? ob.className : 'null',
                                      obDisp: obSt ? (obSt.display + '/' + obSt.visibility + '/op=' + obSt.opacity + '/bg=' + obSt.backgroundColor) : 'null',
                                      obRect: obRect ? (Math.round(obRect.width) + 'x' + Math.round(obRect.height) + '@' + Math.round(obRect.left) + ',' + Math.round(obRect.top)) : 'null',
                                      activeStage: st0 ? st0.getAttribute('data-stage') : 'none',
                                      rootBg: getComputedStyle(document.documentElement).backgroundColor
                                    });
                                  } catch(e) { return 'ERR:' + e; }
                                })();
                                """.trimIndent(),
                            ) { domInfo ->
                                DebugLogExporter.recordAppEvent("PanelWV-DOM", "view=${view.width}x${view.height} vis=${view.visibility} dom=$domInfo")
                            }
                        }, 600L)
                    }
                }
                webChromeClient = object : WebChromeClient() {
                    override fun onPermissionRequest(request: PermissionRequest) {
                        AndroidCameraPermissionHelper.handleWebPermissionRequest(ctx, request)
                    }

                    override fun onConsoleMessage(consoleMessage: ConsoleMessage): Boolean {
                        DebugLogExporter.recordWebConsole(
                            source = "panel",
                            level = consoleMessage.messageLevel().name,
                            message = "${consoleMessage.message()} (${consoleMessage.sourceId()}:${consoleMessage.lineNumber()})",
                        )
                        return super.onConsoleMessage(consoleMessage)
                    }

                    override fun onShowFileChooser(
                        webView: WebView,
                        filePathCallback: ValueCallback<Array<Uri>>,
                        fileChooserParams: FileChooserParams,
                    ): Boolean {
                        return PythonBackendManager.chaoxingController?.invokeFileChooser(
                            filePathCallback,
                            fileChooserParams,
                        ) ?: false
                    }
                }
                loadUrl(uiUrl)
            }
        },
        update = { wv ->
            if (backgroundColorArgb != null) {
                wv.setBackgroundColor(backgroundColorArgb)
            }
            if (wv.visibility != View.VISIBLE) {
                wv.visibility = View.VISIBLE
            }
            if (wv.url.isNullOrBlank() && uiUrl.isNotBlank()) {
                wv.loadUrl(uiUrl)
            }
        },
    )
}
