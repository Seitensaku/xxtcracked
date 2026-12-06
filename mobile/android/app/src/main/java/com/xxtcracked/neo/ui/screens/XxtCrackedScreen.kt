package com.xxtcracked.neo.ui.screens

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.Crossfade
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandHorizontally
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Computer
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Smartphone
import androidx.compose.material.icons.rounded.ZoomIn
import androidx.compose.material.icons.rounded.ZoomOut
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationDrawerItem
import androidx.compose.material3.NavigationDrawerItemDefaults
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.PermanentDrawerSheet
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.VerticalDivider
import androidx.compose.material3.windowsizeclass.WindowSizeClass
import androidx.compose.material3.windowsizeclass.WindowWidthSizeClass
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.blur
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.xxtcracked.neo.R
import com.xxtcracked.neo.runtime.AndroidCameraQrManager
import com.xxtcracked.neo.runtime.CliPluginManager
import com.xxtcracked.neo.runtime.DebugLogExporter
import com.xxtcracked.neo.runtime.PythonBackendManager
import com.xxtcracked.neo.ui.components.AppTab
import com.xxtcracked.neo.ui.components.BingMapPickerSheet
import com.xxtcracked.neo.ui.components.CliPluginInstallDialog
import com.xxtcracked.neo.ui.components.GeminiStatusPill
import com.xxtcracked.neo.ui.components.NativeCameraQrOverlay
import com.xxtcracked.neo.ui.components.OAuthWebViewDialog
import com.xxtcracked.neo.ui.components.compactPillLabel
import com.xxtcracked.neo.ui.components.shouldShowGeminiGlow
import com.xxtcracked.neo.ui.screens.study_v2.StudyV2Route
import com.xxtcracked.neo.ui.screens.study_v2.StudyWorkspaceV2Content
import com.xxtcracked.neo.ui.screens.study_v2.rememberStudyV2StateHolder
import com.xxtcracked.neo.ui.theme.AndroidUiStyle
import com.xxtcracked.neo.ui.theme.LocalAndroidUiStyle
import com.xxtcracked.neo.ui.theme.Material3WebInjector
import com.xxtcracked.neo.ui.theme.NeoMotion
import com.xxtcracked.neo.webview.ChaoxingBrowserMode
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Adaptive Material 3 shell:
 * - Hosts STUDY workspace (native Courses/Homework/Inbox/CourseDetail + WebView host).
 * - Keeps Sign, Settings, full-screen Onboarding, Live Updates, and OAuth/Map dialogs 100% intact.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun XxtCrackedScreen(
    windowSizeClass: WindowSizeClass,
    showLiveUpdatePromoPrompt: Boolean,
    onRequestLiveUpdatePermission: () -> Unit,
    onRequestLocationPermission: () -> Unit,
    onMoveToBackground: () -> Unit,
    onRegisterGhostPillHandler: (bounds: Rect?, onDoubleTap: () -> Unit) -> Unit,
    onPickLocalPluginApk: (target: String) -> Unit,
) {
    val context = LocalContext.current
    val uiUrl by PythonBackendManager.uiUrl.collectAsState()
    val currentUrl by PythonBackendManager.currentUrl.collectAsState()
    val liveState by PythonBackendManager.liveState.collectAsState()
    val showBingMap by PythonBackendManager.showBingMapPicker.collectAsState()
    val oauthUrl by PythonBackendManager.oauthUrl.collectAsState()
    val initError by PythonBackendManager.initError.collectAsState()
    val onboardingFullscreen by PythonBackendManager.onboardingFullscreen.collectAsState()
    val webModalOpen by PythonBackendManager.webModalOpen.collectAsState()
    val pluginDialogTarget by CliPluginManager.installDialogTarget.collectAsState()
    val cameraQrState by AndroidCameraQrManager.uiState.collectAsState()
    val browserModeFlow = remember { PythonBackendManager.chaoxingController?.browserMode }
    val browserMode by (browserModeFlow?.collectAsState() ?: remember { mutableStateOf(ChaoxingBrowserMode.DESKTOP) })
    val chapterMobileUiFlow = remember { PythonBackendManager.chaoxingController?.chapterMobileUiEnabled }
    val chapterMobileUiEnabled by (chapterMobileUiFlow?.collectAsState() ?: remember { mutableStateOf(true) })

    val coroutineScope = rememberCoroutineScope()
    val snackbarHostState = remember { SnackbarHostState() }

    LaunchedEffect(Unit) {
        CliPluginManager.refreshAll(context)
        CliPluginManager.toastEvents.collect { msg ->
            snackbarHostState.showSnackbar(msg)
        }
    }

    val studyV2State = rememberStudyV2StateHolder()

    var activeTabKey by rememberSaveable { mutableStateOf(AppTab.STUDY.key) }
    val activeTab = AppTab.fromKey(activeTabKey)
    var studyConsoleExpanded by rememberSaveable { mutableStateOf(false) }
    var wasOnboardingFullscreen by remember { mutableStateOf(false) }
    var signDetectRequestSeq by remember { mutableStateOf(0) }

    // After onboarding finishes: land on the native Study home,
    // whether the user entered an account (auto-login runs seamlessly in background) or skipped account setup.
    LaunchedEffect(onboardingFullscreen) {
        if (wasOnboardingFullscreen && !onboardingFullscreen) {
            studyV2State.returnHome()
            activeTabKey = AppTab.STUDY.key
            studyConsoleExpanded = false
        }
        wasOnboardingFullscreen = onboardingFullscreen
    }

    val selectTab: (AppTab) -> Unit = { tab ->
        if (webModalOpen) {
            // 弹窗打开时禁止切换底部/侧边标签
        } else if (tab == AppTab.STUDY) {
            studyConsoleExpanded = false
            // If user has not logged in yet, always display the native Home UI
            if (!studyV2State.loggedIn) {
                studyV2State.returnHome()
            } else if (activeTabKey == tab.key && !liveState.running) {
                studyV2State.returnHome()
            }
            activeTabKey = tab.key
        } else if (activeTabKey != tab.key) {
            activeTabKey = tab.key
            studyConsoleExpanded = false
        }
    }

    val returnToTask: () -> Unit = {
        studyConsoleExpanded = false
        selectTab(AppTab.STUDY)
        if (studyV2State.route !is StudyV2Route.WebPage) {
            studyV2State.resumeLastWebPage()
        }
    }
    val onReturnToTask = returnToTask.takeIf { !webModalOpen }
    val latestReturnToTask by rememberUpdatedState(onReturnToTask)

    // Account switch flow:
    // - While switching: run logout/login silently in the hidden WebView (NEVER show browser UI!)
    // - On completion: return to the native Study home and refresh courses.
    LaunchedEffect(Unit) {
        PythonBackendManager.accountSwitchEvents.collect { payload ->
            when {
                payload.startsWith("done:") -> {
                    val user = payload.removePrefix("done:").trim()
                    studyConsoleExpanded = false
                    studyV2State.onAccountSwitchCompleted()
                    activeTabKey = AppTab.STUDY.key
                    snackbarHostState.showSnackbar(
                        if (user.isNotBlank()) "已切换至账号 $user，正在刷新课程" else "账号切换完成，正在刷新课程",
                    )
                }
                payload.startsWith("fail:") -> {
                    val err = payload.removePrefix("fail:").trim().ifBlank { "账号切换失败" }
                    studyV2State.onAccountSwitchFailed()
                    snackbarHostState.showSnackbar(err)
                }
                else -> {
                    studyV2State.prepareForAccountSwitch()
                    activeTabKey = AppTab.STUDY.key
                    studyConsoleExpanded = false
                    snackbarHostState.showSnackbar("正在后台登录学习通账号...")
                }
            }
        }
    }

    val onShareLogs: () -> Unit = {
        coroutineScope.launch {
            val res = withContext(Dispatchers.IO) {
                DebugLogExporter.exportToDownloads(context)
            }
            res.onSuccess { exported ->
                val kb = (exported.sizeBytes / 1024L).coerceAtLeast(1L)
                snackbarHostState.showSnackbar("已导出完整日志到 ${exported.displayPath} (${kb} KB)")
            }.onFailure { err ->
                snackbarHostState.showSnackbar("导出失败：${err.message}")
            }
        }
    }

    // Predictive Back
    BackHandler {
        when {
            onboardingFullscreen || webModalOpen -> Unit
            activeTab == AppTab.STUDY && studyConsoleExpanded -> {
                studyConsoleExpanded = false
            }
            activeTab != AppTab.STUDY -> {
                selectTab(AppTab.STUDY)
            }
            studyV2State.navigateBack() -> Unit
            else -> {
                onMoveToBackground()
            }
        }
    }

    val colorScheme = MaterialTheme.colorScheme
    val isDark = isSystemInDarkTheme()
    val uiStyle = LocalAndroidUiStyle.current
    val effectiveDark = if (uiStyle == AndroidUiStyle.OLED) true else isDark
    val fontScale = LocalDensity.current.fontScale
    LaunchedEffect(colorScheme.primary) {
        PythonBackendManager.chaoxingController?.setChapterAccentColor(colorScheme.primary.toArgb())
    }
    val m3SkinJs = remember(colorScheme, effectiveDark, fontScale, uiStyle) {
        Material3WebInjector.buildExpressiveSkinJs(colorScheme, effectiveDark, fontScale, uiStyle)
    }

    val topBar: @Composable () -> Unit = {
        var overflowExpanded by remember { mutableStateOf(false) }
        val v2Route = studyV2State.route
        val actionMode = when {
            activeTab != AppTab.STUDY -> 0
            v2Route is StudyV2Route.Home -> 1
            v2Route is StudyV2Route.CourseDetail -> 2
            else -> 3
        }
        LaunchedEffect(actionMode) {
            overflowExpanded = false
        }

        val isOnTaskPage = activeTab == AppTab.STUDY && v2Route is StudyV2Route.WebPage
        val isPostSolveBanner = liveState.stage == "pending_submit" || liveState.stage == "submitted"
        val topPillLabel = liveState.compactPillLabel()
        val hasActiveTaskPill = !onboardingFullscreen && (liveState.running || liveState.needsAttention || isPostSolveBanner) && topPillLabel.isNotBlank()
        val showCenteredTopBarPill = hasActiveTaskPill && !isOnTaskPage
        val density = LocalDensity.current
        val screenWidthDp = LocalConfiguration.current.screenWidthDp.dp
        val rightActionsReserveDp = if (actionMode == 3) 96.dp else 48.dp
        val pillMaxWidthDp = (screenWidthDp / 2f - rightActionsReserveDp).coerceIn(76.dp, 168.dp)

        var topBarWidthPx by remember { mutableStateOf(0) }
        var pillWidthPx by remember { mutableStateOf(0) }
        var awayPillBounds by remember { mutableStateOf<Rect?>(null) }
        val activeAwayBounds = awayPillBounds.takeIf { hasActiveTaskPill }
        DisposableEffect(activeAwayBounds) {
            onRegisterGhostPillHandler(activeAwayBounds) {
                latestReturnToTask?.invoke()
            }
            onDispose {
                onRegisterGhostPillHandler(null) {}
            }
        }

        val rightReservePx = with(density) { (rightActionsReserveDp + 6.dp).toPx() }
        val targetPillX = if (topBarWidthPx > 0 && pillWidthPx > 0) {
            if (isOnTaskPage) {
                // Right-aligned next to right icons, clamped so left edge stops at screen centerline (50%)
                (topBarWidthPx - rightReservePx - pillWidthPx).coerceAtLeast(topBarWidthPx / 2f)
            } else {
                // Horizontally centered at the exact same TopAppBar height
                ((topBarWidthPx - pillWidthPx) / 2f).coerceAtLeast(0f)
            }
        } else {
            0f
        }
        val animatedPillX by animateFloatAsState(
            targetValue = targetPillX,
            animationSpec = spring(dampingRatio = 0.82f, stiffness = 360f),
            label = "topBarPillSlideX",
        )
        val inlineSpacerWidthDp by animateDpAsState(
            targetValue = if (isOnTaskPage && hasActiveTaskPill && pillWidthPx > 0) {
                with(density) { pillWidthPx.toDp() } + 8.dp
            } else {
                0.dp
            },
            animationSpec = spring(dampingRatio = 0.85f, stiffness = 380f),
            label = "topBarTitleReserveWidth",
        )

        Box(
            modifier = Modifier
                .fillMaxWidth()
                .onSizeChanged { topBarWidthPx = it.width },
        ) {
            TopAppBar(
            navigationIcon = {
                val showBack = activeTab == AppTab.STUDY && v2Route !is StudyV2Route.Home
                AnimatedVisibility(
                    visible = showBack,
                    enter = fadeIn(tween(NeoMotion.DURATION_SHORT_3, easing = NeoMotion.StandardEasing)) +
                        expandHorizontally(tween(180, easing = NeoMotion.StandardEasing)),
                    exit = fadeOut(tween(120, easing = NeoMotion.StandardEasing)) +
                        shrinkHorizontally(tween(NeoMotion.DURATION_SHORT_3, easing = NeoMotion.StandardEasing)),
                ) {
                    IconButton(onClick = {
                        studyConsoleExpanded = false
                        studyV2State.navigateBack()
                    }) {
                        Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = "返回上一页")
                    }
                }
            },
            title = {
                val titleText = when {
                    activeTab != AppTab.STUDY -> activeTab.label
                    v2Route is StudyV2Route.CourseDetail -> v2Route.course.name
                    v2Route is StudyV2Route.WebPage -> v2Route.title
                    else -> activeTab.label
                }
                val subtitleText = if (activeTab == AppTab.STUDY) {
                    when (v2Route) {
                        is StudyV2Route.CourseDetail -> v2Route.course.teacher.ifBlank { "课程详情" }
                        is StudyV2Route.WebPage -> v2Route.subtitle.ifBlank { currentUrl }
                        else -> ""
                    }
                } else {
                    ""
                }
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    AnimatedContent(
                        targetState = titleText to subtitleText,
                        transitionSpec = {
                            fadeIn(
                                tween(
                                    durationMillis = NeoMotion.DURATION_SHORT_3,
                                    easing = NeoMotion.StandardEasing,
                                ),
                            ) togetherWith fadeOut(
                                tween(
                                    durationMillis = NeoMotion.DURATION_SHORT_3,
                                    easing = NeoMotion.StandardEasing,
                                ),
                            )
                        },
                        contentAlignment = Alignment.CenterStart,
                        label = "topAppBarTitleCrossfade",
                        modifier = Modifier.weight(1f),
                    ) { (title, subtitle) ->
                        Column {
                            Text(
                                text = title,
                                style = MaterialTheme.typography.titleMedium,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            if (subtitle.isNotBlank()) {
                                Text(
                                    text = subtitle,
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                    }
                    if (inlineSpacerWidthDp > 0.dp) {
                        Spacer(modifier = Modifier.width(inlineSpacerWidthDp))
                    }
                }
            },
            actions = {
                Crossfade(
                    targetState = actionMode,
                    animationSpec = tween(
                        durationMillis = NeoMotion.DURATION_SHORT_3,
                        easing = NeoMotion.StandardEasing,
                    ),
                    label = "topAppBarActionsCrossfade",
                ) { mode ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        when (mode) {
                            1 -> {
                                IconButton(
                                    onClick = {
                                        studyV2State.openWebPage(
                                            title = "学习通网页版",
                                            url = currentUrl.ifBlank { "https://i.chaoxing.com" },
                                            fromCourse = null,
                                        )
                                    },
                                ) {
                                    Icon(Icons.Rounded.Language, contentDescription = "打开学习通网页")
                                }
                            }
                            3 -> {
                                // 1-tap Phone UA <-> Desktop UA switch right on the WebView toolbar!
                                val isMobileMode = browserMode == ChaoxingBrowserMode.MOBILE_PHONE
                                IconButton(
                                    onClick = {
                                        val next = if (isMobileMode) {
                                            ChaoxingBrowserMode.DESKTOP
                                        } else {
                                            ChaoxingBrowserMode.MOBILE_PHONE
                                        }
                                        PythonBackendManager.chaoxingController?.setBrowserMode(
                                            mode = next,
                                            reloadCurrent = true,
                                        )
                                        coroutineScope.launch {
                                            snackbarHostState.showSnackbar(
                                                if (next == ChaoxingBrowserMode.MOBILE_PHONE) {
                                                    "已切换为手机模式（本机 Android UA），正在刷新"
                                                } else {
                                                    "已切换为电脑版模式，正在刷新"
                                                },
                                            )
                                        }
                                    },
                                ) {
                                    Icon(
                                        imageVector = if (isMobileMode) Icons.Rounded.Smartphone else Icons.Rounded.Computer,
                                        contentDescription = if (isMobileMode) "当前手机模式（点此切电脑版）" else "当前电脑版（点此切手机模式）",
                                    )
                                }
                                IconButton(onClick = { overflowExpanded = true }) {
                                    Icon(Icons.Rounded.MoreVert, contentDescription = "网页工具")
                                }
                                DropdownMenu(
                                    expanded = overflowExpanded,
                                    onDismissRequest = { overflowExpanded = false },
                                ) {
                                    DropdownMenuItem(
                                        text = { Text("重新加载当前网页") },
                                        leadingIcon = { Icon(Icons.Rounded.Refresh, contentDescription = null) },
                                        onClick = {
                                            overflowExpanded = false
                                            PythonBackendManager.chaoxingController?.reload()
                                        },
                                    )
                                    DropdownMenuItem(
                                        text = { Text("网页内后退") },
                                        leadingIcon = { Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = null) },
                                        onClick = {
                                            overflowExpanded = false
                                            PythonBackendManager.chaoxingController?.goBack()
                                        },
                                    )
                                    DropdownMenuItem(
                                        text = { Text("放大页面") },
                                        leadingIcon = { Icon(Icons.Rounded.ZoomIn, contentDescription = null) },
                                        onClick = {
                                            overflowExpanded = false
                                            PythonBackendManager.chaoxingController?.zoomIn()
                                        },
                                    )
                                    DropdownMenuItem(
                                        text = { Text("缩小页面") },
                                        leadingIcon = { Icon(Icons.Rounded.ZoomOut, contentDescription = null) },
                                        onClick = {
                                            overflowExpanded = false
                                            PythonBackendManager.chaoxingController?.zoomOut()
                                        },
                                    )
                                    DropdownMenuItem(
                                        text = {
                                            Text(
                                                if (chapterMobileUiEnabled) "恢复章节原电脑排版" else "开启章节手机排版",
                                            )
                                        },
                                        leadingIcon = {
                                            Icon(
                                                if (chapterMobileUiEnabled) Icons.Rounded.Computer else Icons.Rounded.Smartphone,
                                                contentDescription = null,
                                            )
                                        },
                                        onClick = {
                                            overflowExpanded = false
                                            val next = !chapterMobileUiEnabled
                                            PythonBackendManager.chaoxingController?.setChapterMobileUiEnabled(next, reloadCurrent = true)
                                            coroutineScope.launch {
                                                snackbarHostState.showSnackbar(
                                                    if (next) "已开启章节手机排版（保持电脑版刷课内核）" else "已恢复章节原电脑网页排版",
                                                )
                                            }
                                        },
                                    )
                                }
                            }
                            else -> Unit
                        }
                    }
                }
            },
        )
            // Single unified pill at fixed TopAppBar vertical height: smoothly slides between right-side (on task page) and center (away from task page)
            AnimatedVisibility(
                visible = hasActiveTaskPill,
                enter = fadeIn(tween(180)),
                exit = fadeOut(tween(150)),
                modifier = Modifier
                    .align(Alignment.CenterStart)
                    .statusBarsPadding()
                    .graphicsLayer { translationX = animatedPillX }
                    .widthIn(max = pillMaxWidthDp)
                    .onSizeChanged { pillWidthPx = it.width }
                    .onGloballyPositioned { awayPillBounds = it.boundsInWindow() },
            ) {
                GeminiStatusPill(
                    statusLabel = topPillLabel,
                    showGlow = liveState.shouldShowGeminiGlow(),
                    compact = true,
                )
            }
        }
    }

    val mainBody: @Composable (Modifier) -> Unit = { bodyModifier ->
        BackendOrContent(
            initError = initError,
            uiUrl = uiUrl,
            modifier = bodyModifier.fillMaxSize(),
        ) {
            StudyWorkspaceV2Content(
                uiUrl = uiUrl,
                m3SkinJs = m3SkinJs,
                activeTab = activeTab,
                studyState = studyV2State,
                studyConsoleExpanded = studyConsoleExpanded,
                onStudyConsoleExpandedChange = { studyConsoleExpanded = it },
                liveState = liveState,
                showLiveUpdatePromoPrompt = showLiveUpdatePromoPrompt,
                onboardingFullscreen = onboardingFullscreen,
                dialogOverlayOpen = showBingMap || oauthUrl != null || pluginDialogTarget != null,
                onRequestLiveUpdatePermission = onRequestLiveUpdatePermission,
                onExportLogs = onShareLogs,
                onGoToAccountSettings = { selectTab(AppTab.SETTINGS) },
                onJumpToSignAndDetect = {
                    selectTab(AppTab.SIGN)
                    signDetectRequestSeq++
                },
                signDetectRequestSeq = signDetectRequestSeq,
                onReturnToTask = onReturnToTask,
                onGhostPillBoundsChanged = { rect ->
                    onRegisterGhostPillHandler(rect) { latestReturnToTask?.invoke() }
                },
                modifier = Modifier.fillMaxSize(),
            )
        }
    }

    when (windowSizeClass.widthSizeClass) {
        WindowWidthSizeClass.Expanded -> {
            Scaffold(
                contentWindowInsets = WindowInsets.safeDrawing,
                topBar = {
                    if (!onboardingFullscreen) {
                        ModalScrimLockContainer(locked = webModalOpen) { topBar() }
                    }
                },
                snackbarHost = { SnackbarHost(snackbarHostState) },
            ) { innerPadding ->
                Row(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(innerPadding),
                ) {
                    if (!onboardingFullscreen) {
                        ModalScrimLockContainer(locked = webModalOpen) {
                            Row(modifier = Modifier.fillMaxHeight()) {
                                PermanentDrawerSheet(
                                    modifier = Modifier
                                        .width(224.dp)
                                        .fillMaxHeight(),
                                    drawerContainerColor = MaterialTheme.colorScheme.surfaceContainer,
                                ) {
                                    Text(
                                        text = stringResource(R.string.app_name),
                                        style = MaterialTheme.typography.titleLarge,
                                        fontWeight = FontWeight.Bold,
                                        modifier = Modifier.padding(horizontal = 20.dp, vertical = 22.dp),
                                    )
                                    AppTab.entries.forEach { tab ->
                                        NavigationDrawerItem(
                                            selected = activeTab == tab,
                                            onClick = { selectTab(tab) },
                                            icon = { Icon(tab.icon, contentDescription = null) },
                                            label = { Text(tab.label) },
                                            modifier = Modifier.padding(NavigationDrawerItemDefaults.ItemPadding),
                                        )
                                    }
                                }
                                VerticalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                            }
                        }
                    }
                    mainBody(Modifier.weight(1f))
                }
            }
        }

        WindowWidthSizeClass.Medium -> {
            Scaffold(
                contentWindowInsets = WindowInsets.safeDrawing,
                topBar = {
                    if (!onboardingFullscreen) {
                        ModalScrimLockContainer(locked = webModalOpen) { topBar() }
                    }
                },
                snackbarHost = { SnackbarHost(snackbarHostState) },
            ) { innerPadding ->
                Row(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(innerPadding),
                ) {
                    if (!onboardingFullscreen) {
                        ModalScrimLockContainer(locked = webModalOpen) {
                            Row(modifier = Modifier.fillMaxHeight()) {
                                NavigationRail(
                                    containerColor = MaterialTheme.colorScheme.surfaceContainer,
                                ) {
                                    Spacer(Modifier.height(12.dp))
                                    AppTab.entries.forEach { tab ->
                                        NavigationRailItem(
                                            selected = activeTab == tab,
                                            onClick = { selectTab(tab) },
                                            icon = { Icon(tab.icon, contentDescription = tab.label) },
                                            alwaysShowLabel = false,
                                        )
                                    }
                                }
                                VerticalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                            }
                        }
                    }
                    mainBody(Modifier.weight(1f))
                }
            }
        }

        else -> {
            Scaffold(
                contentWindowInsets = WindowInsets.safeDrawing,
                topBar = {
                    if (!onboardingFullscreen) {
                        ModalScrimLockContainer(locked = webModalOpen) { topBar() }
                    }
                },
                snackbarHost = { SnackbarHost(snackbarHostState) },
                bottomBar = {
                    if (!onboardingFullscreen) {
                        ModalScrimLockContainer(locked = webModalOpen) {
                            NavigationBar(
                                containerColor = MaterialTheme.colorScheme.surfaceContainer,
                            ) {
                                AppTab.entries.forEach { tab ->
                                    NavigationBarItem(
                                        selected = activeTab == tab,
                                        onClick = { selectTab(tab) },
                                        icon = {
                                            Icon(tab.icon, contentDescription = null, modifier = Modifier.size(24.dp))
                                        },
                                        label = { Text(tab.label, maxLines = 1, softWrap = false) },
                                    )
                                }
                            }
                        }
                    }
                },
            ) { innerPadding ->
                mainBody(Modifier.padding(innerPadding))
            }
        }
    }

    if (showBingMap && uiUrl.isNotBlank()) {
        BingMapPickerSheet(
            apiBaseUrl = uiUrl,
            onDismiss = { PythonBackendManager.dismissBingMapPicker() },
            onRequestLocationPermission = onRequestLocationPermission,
        )
    }

    oauthUrl?.let { targetUrl ->
        OAuthWebViewDialog(
            url = targetUrl,
            onDismiss = { PythonBackendManager.dismissOAuthDialog() },
        )
    }

    pluginDialogTarget?.let { target ->
        CliPluginInstallDialog(
            target = target,
            onPickLocalApk = onPickLocalPluginApk,
            onDismiss = { CliPluginManager.dismissInstallDialog() },
        )
    }

    if (cameraQrState.active) {
        NativeCameraQrOverlay(
            statusText = cameraQrState.statusText,
            onDismiss = { AndroidCameraQrManager.dismissByUser() },
        )
    }

    // One-time brand-aware Live Updates / Island guide dialog (also triggered manually on Samsung)
    var showBrandLiveGuideDialog by remember { mutableStateOf(false) }
    val manualBrandGuideVisible by com.xxtcracked.neo.runtime.LiveUpdateBrandHelper.manualGuideDialogVisible.collectAsState()
    LaunchedEffect(uiUrl, onboardingFullscreen) {
        if (uiUrl.isNotBlank() && !onboardingFullscreen) {
            kotlinx.coroutines.delay(900L)
            if (com.xxtcracked.neo.runtime.LiveUpdateBrandHelper.shouldAutoPromptOnce(context)) {
                showBrandLiveGuideDialog = true
            }
        }
    }
    if (showBrandLiveGuideDialog || manualBrandGuideVisible) {
        val brandLiveInfo = com.xxtcracked.neo.runtime.LiveUpdateBrandHelper.detectBrandInfo(context)
        val basicNotifOn = com.xxtcracked.neo.runtime.LiveUpdateBrandHelper.areBasicNotificationsEnabled(context)
        val deviceModel = android.os.Build.MODEL.orEmpty().trim()
        val deviceTitle = if (deviceModel.isNotEmpty()) "${brandLiveInfo.brandLabel}（$deviceModel）" else brandLiveInfo.brandLabel
        val isSamsungGuideOnly = basicNotifOn && brandLiveInfo.brandKey == "samsung"
        val dialogTitle = if (!basicNotifOn) "开启通知权限" else "开启 ${brandLiveInfo.featureName}"
        val dialogBody = if (!basicNotifOn) {
            "检测到当前应用通知已关闭，建议开启通知以实时查看刷课、答题与签到进度。\n\n点击「去开启」将跳转到通知管理页。"
        } else {
            "检测到当前设备为 $deviceTitle。\n\n${brandLiveInfo.guideMessage}"
        }
        val dismissGuide = {
            com.xxtcracked.neo.runtime.LiveUpdateBrandHelper.markAutoPromptDismissed(context)
            com.xxtcracked.neo.runtime.LiveUpdateBrandHelper.dismissManualGuideDialog()
            showBrandLiveGuideDialog = false
        }
        androidx.compose.material3.AlertDialog(
            onDismissRequest = dismissGuide,
            title = {
                Text(text = dialogTitle)
            },
            text = {
                Text(text = dialogBody)
            },
            dismissButton = if (isSamsungGuideOnly) {
                null
            } else {
                {
                    androidx.compose.material3.TextButton(onClick = dismissGuide) {
                        Text("暂不开启")
                    }
                }
            },
            confirmButton = {
                androidx.compose.material3.Button(
                    onClick = {
                        dismissGuide()
                        if (!isSamsungGuideOnly) {
                            onRequestLiveUpdatePermission()
                        }
                    },
                ) {
                    Text(if (isSamsungGuideOnly) "我知道了" else "去开启")
                }
            },
        )
    }
}

@Composable
private fun ModalScrimLockContainer(
    locked: Boolean,
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    val blurRadius by animateDpAsState(
        targetValue = if (locked) 8.dp else 0.dp,
        animationSpec = tween(180),
        label = "modalBarBlur",
    )
    val scrimAlpha by animateFloatAsState(
        targetValue = if (locked) 0.48f else 0f,
        animationSpec = tween(180),
        label = "modalBarScrim",
    )
    Box(modifier = modifier) {
        Box(
            modifier = if (blurRadius > 0.dp) Modifier.blur(blurRadius) else Modifier,
        ) {
            content()
        }
        if (locked || scrimAlpha > 0.005f) {
            Box(
                modifier = Modifier
                    .matchParentSize()
                    .background(Color.Black.copy(alpha = scrimAlpha))
                    .then(
                        if (locked) {
                            Modifier.pointerInput(Unit) {
                                awaitPointerEventScope {
                                    while (true) {
                                        val ev = awaitPointerEvent(PointerEventPass.Initial)
                                        ev.changes.forEach { it.consume() }
                                    }
                                }
                            }
                        } else {
                            Modifier
                        },
                    ),
            )
        }
    }
}

@Composable
private fun BackendOrContent(
    initError: String?,
    uiUrl: String,
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    Box(modifier = modifier) {
        when {
            initError != null -> {
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(24.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        text = initError,
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }
            uiUrl.isBlank() -> {
                Box(
                    modifier = Modifier.fillMaxSize(),
                    contentAlignment = Alignment.Center,
                ) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        CircularProgressIndicator()
                        Text(
                            text = "正在初始化跨端 Python 内核与共享前端...",
                            style = MaterialTheme.typography.bodyMedium,
                            modifier = Modifier.padding(top = 12.dp),
                        )
                    }
                }
            }
            else -> content()
        }
    }
}
