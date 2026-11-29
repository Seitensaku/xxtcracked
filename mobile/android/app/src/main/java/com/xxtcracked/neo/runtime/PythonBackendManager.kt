package com.xxtcracked.neo.runtime

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.Looper
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.xxtcracked.neo.service.LiveUpdateState
import com.xxtcracked.neo.service.StudyLiveUpdateService
import com.xxtcracked.neo.webview.ChaoxingWebViewController
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Explicit Java/Kotlin method surface exposed to Chaquopy Python (``mobile/android_bridge.py``).
 * Avoids passing Kotlin FunctionN lambdas directly to Python, which are not Python-callable in Chaquopy.
 */
class AndroidHostDelegate(
    private val appContext: Context,
    private val mainHandler: Handler,
    private val webViewController: ChaoxingWebViewController,
    private val themeInfoProvider: () -> String,
    private val onOpenAuthUrl: (String) -> Unit,
    private val onCloseAuthWindow: () -> Unit,
    private val onOpenMapPicker: () -> Unit,
    private val onLiveUpdate: (String) -> Unit,
    private val onAccountSwitch: (String) -> Unit,
    private val onOnboardingFullscreen: (Boolean) -> Unit,
    private val onWebModalOpen: (Boolean) -> Unit = {},
) {
    fun isWebViewReady(): Boolean = webViewController.isReady()

    fun getCurrentUrl(): String = webViewController.getCurrentUrlSync()

    fun navigate(url: String) = webViewController.navigate(url)

    fun goBack() = webViewController.goBack()

    fun goForward() = webViewController.goForward()

    fun reload() = webViewController.reload()

    fun evalJsSync(script: String, frameId: String, timeoutMs: Long): String? {
        return webViewController.evaluateJavascriptSync(script, timeoutMs)
    }

    fun captureRectPngBase64(
        x: Double,
        y: Double,
        width: Double,
        height: Double,
        vw: Double,
        vh: Double,
    ): String? {
        return webViewController.captureRectPngBase64(x, y, width, height, vw, vh)
    }

    fun stitchPngsVerticallyBase64(b64ListJson: String): String? {
        return webViewController.stitchPngsVerticallyBase64(b64ListJson)
    }

    fun getChaoxingCookiesJson(): String = webViewController.getChaoxingCookiesJson()

    fun openExternalUrl(url: String) {
        mainHandler.post {
            runCatching {
                val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                appContext.startActivity(intent)
            }
        }
    }

    fun openAuthUrl(url: String) {
        val lower = url.lowercase()
        // Launch the phone's default system browser for Google / Claude / OpenAI (ChatGPT) OAuth
        // so existing browser logins, Cloudflare checks, and localhost callbacks work natively.
        if (lower.startsWith("https://") || lower.startsWith("http://")) {
            openExternalUrl(url)
            return
        }
        onOpenAuthUrl(url)
    }

    fun closeAuthWindow() {
        onCloseAuthWindow()
        // Gently bring xxtcracked back to foreground once default-browser OAuth succeeds
        mainHandler.post {
            runCatching {
                val launch = appContext.packageManager.getLaunchIntentForPackage(appContext.packageName)
                if (launch != null) {
                    launch.addFlags(
                        Intent.FLAG_ACTIVITY_NEW_TASK or
                            Intent.FLAG_ACTIVITY_SINGLE_TOP or
                            Intent.FLAG_ACTIVITY_REORDER_TO_FRONT,
                    )
                    appContext.startActivity(launch)
                }
            }
        }
    }

    fun openMapPicker() = onOpenMapPicker()

    fun getThemeInfoJson(): String = themeInfoProvider()

    fun setMuted(muted: Boolean): Boolean = webViewController.setSoftMuted(muted)

    fun onLiveUpdateJson(stateJson: String) = onLiveUpdate(stateJson)

    fun onAccountSwitchStarted(username: String) = onAccountSwitch(username)

    fun setOnboardingFullscreen(active: Boolean) = onOnboardingFullscreen(active)

    fun setWebModalOpen(active: Boolean) = onWebModalOpen(active)

    fun getPluginNativeLibDir(target: String): String =
        CliPluginManager.getPluginNativeLibDir(appContext, target)

    fun getPluginAssetText(target: String, assetName: String): String =
        CliPluginManager.getPluginAssetText(appContext, target, assetName)
}

/**
 * Application-scoped bridge between Kotlin UI / Services and the embedded Python ``core/`` server.
 *
 * Ensures Python server & WebView survive configuration changes (foldables, rotation, split-screen)
 * required by Android 17 (API 37).
 */
object PythonBackendManager {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val mainHandler = Handler(Looper.getMainLooper())

    @Volatile
    private var started = false
    private var appContext: Context? = null
    private var pyBridge: PyObject? = null
    private var pyServer: PyObject? = null
    private var pyController: PyObject? = null
    private var pyRelay: PyObject? = null
    private var alwaysForegroundJs: String = ""

    var chaoxingController: ChaoxingWebViewController? = null
        private set

    private val _uiUrl = MutableStateFlow("")
    val uiUrl: StateFlow<String> = _uiUrl.asStateFlow()

    private val _currentUrl = MutableStateFlow("https://i.chaoxing.com")
    val currentUrl: StateFlow<String> = _currentUrl.asStateFlow()

    private val _liveState = MutableStateFlow(LiveUpdateState())
    val liveState: StateFlow<LiveUpdateState> = _liveState.asStateFlow()

    private val _showBingMapPicker = MutableStateFlow(false)
    val showBingMapPicker: StateFlow<Boolean> = _showBingMapPicker.asStateFlow()

    private val _oauthUrl = MutableStateFlow<String?>(null)
    val oauthUrl: StateFlow<String?> = _oauthUrl.asStateFlow()

    private val _initError = MutableStateFlow<String?>(null)
    val initError: StateFlow<String?> = _initError.asStateFlow()

    private val _accountSwitchEvents = MutableSharedFlow<String>(extraBufferCapacity = 4)
    val accountSwitchEvents: SharedFlow<String> = _accountSwitchEvents.asSharedFlow()

    private val _onboardingFullscreen = MutableStateFlow(false)
    val onboardingFullscreen: StateFlow<Boolean> = _onboardingFullscreen.asStateFlow()

    private val _webModalOpen = MutableStateFlow(false)
    val webModalOpen: StateFlow<Boolean> = _webModalOpen.asStateFlow()

    private val _windowFocusEvents = MutableSharedFlow<Long>(extraBufferCapacity = 4)
    val windowFocusEvents: SharedFlow<Long> = _windowFocusEvents.asSharedFlow()

    fun notifyWindowFocusGained() {
        _windowFocusEvents.tryEmit(System.currentTimeMillis())
    }

    @Volatile
    private var themeInfoSupplier: () -> String = { """{"theme":"light","transparent":false}""" }

    fun setThemeInfoSupplier(supplier: () -> String) {
        themeInfoSupplier = supplier
    }

    fun dismissBingMapPicker() {
        _showBingMapPicker.value = false
    }

    fun openBingMapPicker() {
        _showBingMapPicker.value = true
    }

    fun dismissOAuthDialog() {
        _oauthUrl.value = null
    }

    fun getAlwaysForegroundInitJs(): String = alwaysForegroundJs

    /**
     * Returns the external app-specific directory (``Android/data/<pkg>/files``) for user-visible
     * ``config.json`` and ``data/`` (question cache, screenshots, logs, sign history), falling back
     * to internal ``filesDir/neo_runtime`` if external storage is unavailable.
     */
    fun resolveUserDataRoot(context: Context): java.io.File {
        val ext = context.getExternalFilesDir(null)
        if (ext != null && (ext.exists() || ext.mkdirs())) {
            return ext
        }
        return java.io.File(context.filesDir, "neo_runtime").apply { mkdirs() }
    }

    fun ensureStarted(context: Context) {
        if (started) return
        synchronized(this) {
            if (started) return
            started = true
            appContext = context.applicationContext
            chaoxingController = ChaoxingWebViewController(
                appContext = context.applicationContext,
                onUrlChanged = { url ->
                    _currentUrl.value = url
                    scope.launch {
                        runCatching {
                            pyBridge?.callAttr("set_current_url", url)
                            pyController?.callAttr("on_url_changed", url)
                        }
                    }
                },
                onPageLoaded = { url ->
                    scope.launch {
                        runCatching {
                            pyBridge?.callAttr("set_current_url", url)
                            pyController?.callAttr("on_page_loaded", url)
                        }
                    }
                },
            )
        }

        scope.launch {
            try {
                val ctx = appContext!!
                val runtimeRoot = AssetRuntimeSyncer.ensureSynced(ctx)
                val externalUserRoot = resolveUserDataRoot(ctx)
                val py = Python.getInstance()
                val mobileMod = py.getModule("android_bridge")

                mobileMod.callAttr(
                    "bootstrap_android_runtime",
                    runtimeRoot.absolutePath,
                    ctx.applicationInfo.nativeLibraryDir.orEmpty(),
                    "${runtimeRoot.absolutePath}/home",
                    externalUserRoot.absolutePath,
                )
                runCatching {
                    mobileMod.callAttr(
                        "set_runtime_user_agents",
                        ChaoxingWebViewController.buildRealAndroidWebViewUa(ctx),
                        ChaoxingWebViewController.buildDynamicDesktopChromeUa(ctx),
                    )
                }

                alwaysForegroundJs = runCatching {
                    mobileMod.callAttr("get_always_foreground_js").toString()
                }.getOrDefault("")

                val wvCtrl = chaoxingController!!
                val hostDelegate = AndroidHostDelegate(
                    appContext = ctx,
                    mainHandler = mainHandler,
                    webViewController = wvCtrl,
                    themeInfoProvider = { themeInfoSupplier() },
                    onOpenAuthUrl = { url -> _oauthUrl.value = url },
                    onCloseAuthWindow = { _oauthUrl.value = null },
                    onOpenMapPicker = { _showBingMapPicker.value = true },
                    onLiveUpdate = { stateJson -> onLiveUpdateTelemetry(stateJson) },
                    onAccountSwitch = { username -> _accountSwitchEvents.tryEmit(username) },
                    onOnboardingFullscreen = { active -> _onboardingFullscreen.value = active },
                    onWebModalOpen = { open -> _webModalOpen.value = open },
                )

                val bridge = mobileMod.callAttr("create_android_bridge_from_host", hostDelegate)
                val resultTuple = mobileMod.callAttr("start_mobile_backend", bridge, 0).asList()
                pyBridge = bridge
                pyServer = resultTuple[0]
                pyController = resultTuple[1]
                _uiUrl.value = resultTuple[2].toString()
                pyRelay = resultTuple[3]

                // Start Live Updates foreground service immediately so keep-alive is ready
                StudyLiveUpdateService.postUpdate(ctx)
            } catch (t: Throwable) {
                _initError.value = "后端初始化失败：${t.message ?: t}"
                started = false
            }
        }
    }

    @Volatile
    private var lastVideoStateLogMs: Long = 0L

    private fun onLiveUpdateTelemetry(stateJson: String) {
        val prev = _liveState.value
        val prevStage = prev.stage
        val prevSub = prev.subtitle
        val state = LiveUpdateState.fromJson(stateJson)
        _liveState.value = state
        val shouldKeepWebViewVisible = state.running || state.mode == "exam" || state.mode == "homework"
        val prevShouldKeepVisible = prev.running || prev.mode == "exam" || prev.mode == "homework"
        if (shouldKeepWebViewVisible != prevShouldKeepVisible) {
            chaoxingController?.setBackgroundKeepAlive(shouldKeepWebViewVisible)
        }
        if (state.stage != prevStage || state.subtitle != prevSub) {
            val isSameVideoStage = state.stage == "video" && prevStage == "video"
            val nowMs = System.currentTimeMillis()
            if (!isSameVideoStage || state.progress != prev.progress || nowMs - lastVideoStateLogMs >= 9_500L) {
                if (state.stage == "video") {
                    lastVideoStateLogMs = nowMs
                }
                DebugLogExporter.recordAppEvent(
                    "LiveState",
                    "running=${state.running} mode=${state.mode} stage=${state.stage} progress=${state.progress}% sub=${state.subtitle}",
                )
            }
        }
        val ctx = appContext ?: return
        val bannerStages = setOf("sign_success", "pending_submit", "submitted")
        if (state.running ||
            state.needsAttention ||
            state.stage in bannerStages ||
            prevStage in bannerStages ||
            state.stage.isEmpty()
        ) {
            StudyLiveUpdateService.postUpdate(ctx, stateJson)
        }
    }

    fun pauseCurrentTask() {
        scope.launch {
            runCatching { pyController?.callAttr("pause_solve") }
        }
    }

    fun resumeCurrentTask() {
        scope.launch {
            runCatching { pyController?.callAttr("resume_solve") }
        }
    }

    fun togglePauseCurrentTask() {
        scope.launch {
            runCatching { pyController?.callAttr("toggle_pause_solve") }
        }
    }

    fun stopCurrentTask() {
        scope.launch {
            runCatching { pyController?.callAttr("stop_solve") }
        }
    }

    fun openExternalUrl(url: String) {
        val ctx = appContext ?: return
        if (url.isBlank()) return
        mainHandler.post {
            runCatching {
                val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                ctx.startActivity(intent)
            }
        }
    }

    suspend fun fetchStudyCoursesJson(clearRateLimit: Boolean = false): String = withContext(Dispatchers.IO) {
        runCatching {
            val cookies = chaoxingController?.getChaoxingCookiesJson() ?: "[]"
            val py = Python.getInstance()
            val mod = py.getModule("android_study_data")
            if (clearRateLimit) {
                runCatching { mod.callAttr("clear_rate_limit_cooldown") }
            }
            mod.callAttr("fetch_study_courses_json", cookies).toString()
        }.getOrElse { err ->
            """{"ok":false,"error":"${err.message.orEmpty().replace("\"", "'")}","courses":[]}"""
        }
    }

    suspend fun fetchStudyCoursesProgressJson(coursesJson: String): String = withContext(Dispatchers.IO) {
        runCatching {
            val cookies = chaoxingController?.getChaoxingCookiesJson() ?: "[]"
            val py = Python.getInstance()
            val mod = py.getModule("android_study_data")
            mod.callAttr("fetch_study_courses_progress_json", cookies, coursesJson).toString()
        }.getOrElse { err ->
            """{"ok":false,"error":"${err.message.orEmpty().replace("\"", "'")}","progress":[]}"""
        }
    }

    suspend fun fetchSingleCourseProgressJson(
        courseId: String,
        classId: String,
        cpi: String,
        courseUrl: String = "",
        forceRefresh: Boolean = false,
    ): String = withContext(Dispatchers.IO) {
        runCatching {
            val cookies = chaoxingController?.getChaoxingCookiesJson() ?: "[]"
            val py = Python.getInstance()
            val mod = py.getModule("android_study_data")
            mod.callAttr(
                "fetch_single_course_progress_json",
                cookies,
                courseId,
                classId,
                cpi,
                courseUrl,
                forceRefresh,
            ).toString()
        }.getOrElse { err ->
            """{"ok":false,"error":"${err.message.orEmpty().replace("\"", "'")}"}"""
        }
    }

    suspend fun fetchStudyCourseTabJson(
        courseId: String,
        classId: String,
        cpi: String,
        tabKey: String,
        courseName: String = "",
        courseUrl: String = "",
    ): String = withContext(Dispatchers.IO) {
        runCatching {
            val cookies = chaoxingController?.getChaoxingCookiesJson() ?: "[]"
            val py = Python.getInstance()
            val mod = py.getModule("android_study_data")
            mod.callAttr(
                "fetch_study_course_tab_json",
                cookies,
                courseId,
                classId,
                cpi,
                tabKey,
                courseName,
                courseUrl,
            ).toString()
        }.getOrElse { err ->
            """{"ok":false,"error":"${err.message.orEmpty().replace("\"", "'")}"}"""
        }
    }

    suspend fun fetchStudyHomeworksJson(coursesJson: String = ""): String = withContext(Dispatchers.IO) {
        runCatching {
            val cookies = chaoxingController?.getChaoxingCookiesJson() ?: "[]"
            val py = Python.getInstance()
            val mod = py.getModule("android_study_data")
            mod.callAttr("fetch_study_homeworks_json", cookies, coursesJson).toString()
        }.getOrElse { err ->
            """{"ok":false,"error":"${err.message.orEmpty().replace("\"", "'")}","homeworks":[]}"""
        }
    }

    suspend fun fetchStudyInboxJson(lastValue: String = ""): String = withContext(Dispatchers.IO) {
        runCatching {
            val cookies = chaoxingController?.getChaoxingCookiesJson() ?: "[]"
            val py = Python.getInstance()
            val mod = py.getModule("android_study_data")
            mod.callAttr("fetch_study_inbox_json", cookies, lastValue).toString()
        }.getOrElse { err ->
            """{"ok":false,"error":"${err.message.orEmpty().replace("\"", "'")}","messages":[]}"""
        }
    }

    suspend fun fetchStudyCourseDetailJson(
        courseId: String,
        classId: String,
        cpi: String,
        courseName: String = "",
        courseUrl: String = "",
    ): String = withContext(Dispatchers.IO) {
        runCatching {
            val cookies = chaoxingController?.getChaoxingCookiesJson() ?: "[]"
            val py = Python.getInstance()
            val mod = py.getModule("android_study_data")
            mod.callAttr(
                "fetch_study_course_detail_json",
                cookies,
                courseId,
                classId,
                cpi,
                courseName,
                courseUrl,
            ).toString()
        }.getOrElse { err ->
            """{"ok":false,"error":"${err.message.orEmpty().replace("\"", "'")}"}"""
        }
    }

    fun shutdown() {
        val ctx = appContext
        scope.launch {
            runCatching { pyRelay?.callAttr("stop") }
            runCatching { pyServer?.callAttr("stop") }
        }
        if (ctx != null) {
            StudyLiveUpdateService.shutdown(ctx)
        }
    }
}
