package com.xxtcracked.neo.ui.screens.study_v2

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.PlayCircleOutline
import androidx.compose.material.icons.rounded.StopCircle
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.xxtcracked.neo.runtime.PythonBackendManager
import com.xxtcracked.neo.service.LiveUpdateState
import com.xxtcracked.neo.ui.components.AppTab
import com.xxtcracked.neo.ui.components.ChaoxingWebViewSlot
import com.xxtcracked.neo.ui.components.ControlPanelWebViewSlot
import com.xxtcracked.neo.ui.components.FusedLiveConsoleHeader
import com.xxtcracked.neo.ui.components.GeminiAuraBorderOverlay
import com.xxtcracked.neo.ui.components.answeringTouchLockPhase
import com.xxtcracked.neo.ui.components.shouldShowGeminiGlow
import com.xxtcracked.neo.ui.theme.NeoMotion
import kotlinx.coroutines.delay

/**
 * Study Workspace host.
 *
 * Strictly preserves the single-WebView invariants:
 * 1. ONE persistent ChaoxingWebView stays mounted at all times (View.INVISIBLE while browsing native
 *    V2 Courses/Homeworks/Inbox/CourseDetail or Sign/Settings so playing videos NEVER pause).
 * 2. ONE persistent ControlPanelWebView stays mounted for Sign, Settings, full-screen Onboarding,
 *    and the collapsible bottom AI/Auto-Study console when on a V2 WebPage (章节/作业/考试).
 * 3. Top GeminiAuraBorderOverlay status pill works identically across all views.
 */
@Composable
fun StudyWorkspaceV2Content(
    uiUrl: String,
    m3SkinJs: String,
    activeTab: AppTab,
    studyState: StudyV2StateHolder,
    studyConsoleExpanded: Boolean,
    onStudyConsoleExpandedChange: (Boolean) -> Unit,
    liveState: LiveUpdateState,
    showLiveUpdatePromoPrompt: Boolean,
    onboardingFullscreen: Boolean,
    dialogOverlayOpen: Boolean,
    onRequestLiveUpdatePermission: () -> Unit,
    onExportLogs: () -> Unit,
    onGoToAccountSettings: () -> Unit = {},
    onJumpToSignAndDetect: () -> Unit = {},
    signDetectRequestSeq: Int = 0,
    onGhostPillBoundsChanged: (Rect?) -> Unit,
    modifier: Modifier = Modifier,
) {
    val isStudy = activeTab == AppTab.STUDY
    val isV2NativeOverlay = isStudy && !onboardingFullscreen && studyState.route !is StudyV2Route.WebPage
    val isV2WebViewMode = isStudy && !onboardingFullscreen && studyState.route is StudyV2Route.WebPage
    val density = LocalDensity.current

    // Trigger initial course load once the backend is ready (uses local cache if refreshed < 30min ago)
    LaunchedEffect(uiUrl) {
        if (uiUrl.isNotBlank() && studyState.courses.isEmpty() && !studyState.coursesLoading) {
            studyState.ensureCoursesLoadedOnStartup()
        }
    }

    val expandFractionState = animateFloatAsState(
        targetValue = if (isV2WebViewMode && studyConsoleExpanded) 1f else 0f,
        animationSpec = NeoMotion.defaultSpatialSpring(),
        label = "studyV2ConsoleExpandFraction",
    )

    // Track whether this recomposition is a top-level tab switch (STUDY <-> SIGN <-> SETTINGS)
    // vs an in-study WebPage reveal (Home/CourseDetail <-> WebPage) so we choose the exact M3 pattern.
    var previousTab by remember { mutableStateOf(activeTab) }
    val switchingMainTab = previousTab != activeTab
    SideEffect { previousTab = activeTab }

    // Keep the most recent native route (Home / CourseDetail) alive during overlay exit animation
    // so entering a WebPage or switching to Sign/Settings never flashes blank before fading out.
    var lastNativeRoute by remember { mutableStateOf<StudyV2Route>(StudyV2Route.Home) }
    if (studyState.route !is StudyV2Route.WebPage) {
        lastNativeRoute = studyState.route
    }

    // Flicker-free single-WebView tab coordination:
    // - ControlPanelWebView stays at fillMaxSize(), alpha = 1f, scale = 1f for STUDY(Native) / SIGN / SETTINGS
    //   so Android WebView NEVER resizes or flickers its GPU surface on top-level tab switches.
    // - Native Study V2 sits ABOVE ControlPanelWebView:
    //   * STUDY(Native) -> SIGN/SETTINGS: holds opaque until WebView finishes DOM switch (~36ms, capped 120ms),
    //     then cleanly fades out over the already-painted destination.
    //   * SIGN/SETTINGS -> STUDY(Native): keeps ControlPanelWebView visible underneath while Native V2 fades in
    //     on top, then parks ControlPanelWebView offscreen after fade completes.
    val isFullPanel = !isStudy || onboardingFullscreen
    var lastPanelWebTab by remember { mutableStateOf(activeTab.webTab) }
    val targetWebTab = when {
        isV2WebViewMode -> "console"
        !isStudy -> activeTab.webTab
        else -> lastPanelWebTab
    }
    lastPanelWebTab = targetWebTab
    var renderedWebTab by remember { mutableStateOf(targetWebTab) }
    var lastVisibleNativeState by remember { mutableStateOf(isV2NativeOverlay) }
    if (isV2NativeOverlay) {
        lastVisibleNativeState = true
    } else if (isV2WebViewMode || onboardingFullscreen) {
        lastVisibleNativeState = false
    }
    val waitingForWebTab = !isStudy && !onboardingFullscreen && lastVisibleNativeState && renderedWebTab != targetWebTab
    if (!isStudy && !onboardingFullscreen && renderedWebTab == targetWebTab && lastVisibleNativeState) {
        SideEffect { lastVisibleNativeState = false }
    }
    val showNativeOverlay = isV2NativeOverlay || waitingForWebTab

    // Safety cap so switching STUDY -> SIGN/SETTINGS never stalls if WebView JS callback is delayed
    LaunchedEffect(targetWebTab, isFullPanel) {
        if (isFullPanel && renderedWebTab != targetWebTab) {
            delay(120L)
            renderedWebTab = targetWebTab
        }
    }

    // Park ControlPanelWebView offscreen ONLY after Native V2 finishes fading in over SIGN/SETTINGS
    var parkControlPanelOffscreen by remember { mutableStateOf(!isFullPanel) }
    LaunchedEffect(isFullPanel, onboardingFullscreen, showNativeOverlay, parkControlPanelOffscreen, uiUrl) {
        com.xxtcracked.neo.runtime.DebugLogExporter.recordAppEvent(
            "WorkspaceV2",
            "state isStudy=$isStudy onboarding=$onboardingFullscreen isFullPanel=$isFullPanel parkOff=$parkControlPanelOffscreen showNative=$showNativeOverlay uiUrl=$uiUrl",
        )
    }
    LaunchedEffect(isFullPanel, isV2WebViewMode) {
        if (isFullPanel) {
            parkControlPanelOffscreen = false
        } else if (isV2WebViewMode) {
            parkControlPanelOffscreen = true
        } else {
            delay(210L)
            parkControlPanelOffscreen = true
        }
    }

    val panelSurfaceColor = MaterialTheme.colorScheme.surfaceContainerLow

    // Touch lock on ChaoxingWebView while AI is actively collecting questions or filling answers
    // (homework / exam / chapter quiz). Leaves top bar, bottom bar, and console Stop button fully clickable.
    val answeringLockPhase = if (isV2WebViewMode) liveState.answeringTouchLockPhase() else null
    val latestAnsweringLockPhase by rememberUpdatedState(answeringLockPhase)
    var lockToastMessage by remember { mutableStateOf<String?>(null) }
    var lockToastSeq by remember { mutableStateOf(0) }
    var lastLockToastAtMs by remember { mutableLongStateOf(0L) }
    var consoleHeaderHeightPx by remember { mutableIntStateOf(0) }

    val triggerAnsweringLockToast: () -> Unit = {
        val phase = latestAnsweringLockPhase
        if (phase != null) {
            val nowMs = System.currentTimeMillis()
            if (nowMs - lastLockToastAtMs >= 260L || lockToastMessage == null) {
                lastLockToastAtMs = nowMs
                lockToastMessage = phase.promptText
                lockToastSeq++
            }
        }
    }

    LaunchedEffect(lockToastSeq) {
        if (lockToastSeq > 0) {
            delay(2600L)
            lockToastMessage = null
        }
    }

    LaunchedEffect(answeringLockPhase) {
        if (answeringLockPhase == null) {
            lockToastMessage = null
        } else if (lockToastMessage != null) {
            lockToastMessage = answeringLockPhase.promptText
        }
    }

    BoxWithConstraints(
        modifier = modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.surface)
            .clipToBounds(),
    ) {
        val totalHeight = maxHeight
        val expandedStudyWebHeight = (totalHeight * 0.62f).coerceIn(220.dp, 560.dp)
        val collapsedOffsetPx = with(density) { (expandedStudyWebHeight + 1.dp).toPx() }
        val hideCompletelyOffsetPx = with(density) { (totalHeight + 240.dp).toPx() }
        val collapsedCardReserve = when {
            showLiveUpdatePromoPrompt && (liveState.running || liveState.needsAttention) -> 148.dp
            showLiveUpdatePromoPrompt -> 132.dp
            liveState.running || liveState.needsAttention -> 104.dp
            else -> 76.dp
        }

        // Layer 1: Persistent ChaoxingWebView (INVISIBLE on Native V2 / Sign / Settings / Onboarding so video keeps playing!)
        ChaoxingWebViewSlot(
            visible = isV2WebViewMode,
            touchLocked = answeringLockPhase != null,
            onLockedTouch = triggerAnsweringLockToast,
            modifier = Modifier
                .fillMaxSize()
                .padding(bottom = if (isV2WebViewMode) collapsedCardReserve else 0.dp),
        )

        // Layer 1.5: Transparent touch shield over the answering WebView during AI collecting / filling
        // so taps, drags, and pinch-zooms never reach the exam/homework/chapter-quiz DOM.
        if (isV2WebViewMode && answeringLockPhase != null) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(bottom = collapsedCardReserve)
                    .pointerInput(Unit) {
                        awaitPointerEventScope {
                            while (true) {
                                val event = awaitPointerEvent(PointerEventPass.Initial)
                                val hasNewPress = event.changes.any { it.pressed && !it.previousPressed }
                                if (hasNewPress) {
                                    triggerAnsweringLockToast()
                                }
                                event.changes.forEach { it.consume() }
                            }
                        }
                    },
            )
        }

        // Layer 2: Single persistent ControlPanelWebView (NEVER applies alpha/scale to hardware WebView -> zero flicker!)
        // - Sign / Settings / Onboarding: full-screen at alpha=1f (WebView CSS handles clean M3 opacity fade for Sign <-> Settings)
        // - Native Study V2: kept pre-sized at fillMaxSize() (stays underneath during fade-in, parked offscreen once covered)
        // - V2 WebPage mode (章节/作业/考试): collapsible 120fps bottom AI/刷课 console above ChaoxingWebView
        val showControlPanelAtOrigin = isFullPanel || !parkControlPanelOffscreen
        val panelModifier = when {
            isV2WebViewMode -> Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .graphicsLayer {
                    translationY = (1f - expandFractionState.value) * collapsedOffsetPx
                }
            else -> Modifier
                .fillMaxSize()
                .graphicsLayer {
                    translationY = if (showControlPanelAtOrigin) 0f else hideCompletelyOffsetPx
                }
        }

        Surface(
            color = panelSurfaceColor,
            shape = if (isV2WebViewMode) RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp) else RoundedCornerShape(0.dp),
            tonalElevation = if (isV2WebViewMode) 3.dp else 0.dp,
            shadowElevation = if (isV2WebViewMode) 10.dp else 0.dp,
            modifier = panelModifier,
        ) {
            Box(modifier = if (isV2WebViewMode) Modifier.fillMaxWidth() else Modifier.fillMaxSize()) {
                Column(
                    modifier = if (isV2WebViewMode) Modifier.fillMaxWidth() else Modifier.fillMaxSize(),
                ) {
                    if (isV2WebViewMode) {
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .onSizeChanged { consoleHeaderHeightPx = it.height },
                        ) {
                            FusedLiveConsoleHeader(
                                expanded = studyConsoleExpanded,
                                liveState = liveState,
                                showLiveUpdatePromoPrompt = showLiveUpdatePromoPrompt,
                                onToggleExpand = { onStudyConsoleExpandedChange(!studyConsoleExpanded) },
                                onExpand = { onStudyConsoleExpandedChange(true) },
                                onCollapse = { onStudyConsoleExpandedChange(false) },
                                onTogglePauseTask = { PythonBackendManager.togglePauseCurrentTask() },
                                onStopTask = { PythonBackendManager.stopCurrentTask() },
                                onRequestLiveUpdatePermission = onRequestLiveUpdatePermission,
                            )
                        }
                        HorizontalDivider(
                            thickness = 1.dp,
                            color = MaterialTheme.colorScheme.outlineVariant,
                        )
                    }

                    val webSlotInteractive = isFullPanel || (isV2WebViewMode && studyConsoleExpanded)
                    val webSlotModifier = if (isV2WebViewMode) {
                        Modifier
                            .fillMaxWidth()
                            .height(expandedStudyWebHeight)
                    } else {
                        Modifier
                            .fillMaxWidth()
                            .weight(1f)
                    }

                    ControlPanelWebViewSlot(
                        uiUrl = uiUrl,
                        m3SkinJs = m3SkinJs,
                        targetWebTab = targetWebTab,
                        interactive = webSlotInteractive,
                        dialogOverlayOpen = dialogOverlayOpen,
                        backgroundColorArgb = panelSurfaceColor.toArgb(),
                        signDetectRequestSeq = signDetectRequestSeq,
                        onExportLogs = onExportLogs,
                        onTabReady = { readyTab -> renderedWebTab = readyTab },
                        modifier = webSlotModifier,
                    )
                }
            }
        }

        // Layer 3: Native Compose Study V2 screens sitting ABOVE ControlPanelWebView:
        // - Home <-> CourseDetail: M3 Shared Axis X
        // - STUDY <-> SIGN/SETTINGS: clean zero-gap M3 opacity cross-fade (zero flicker!)
        // - Native <-> WebPage: M3 Shared Axis Z reveal
        AnimatedVisibility(
            visible = showNativeOverlay,
            enter = if (switchingMainTab) {
                fadeIn(tween(180, easing = NeoMotion.EmphasizedDecelerate))
            } else {
                NeoMotion.overlayRevealEnter
            },
            exit = if (isV2WebViewMode) {
                NeoMotion.overlayRevealExit
            } else {
                fadeOut(tween(170, easing = NeoMotion.StandardEasing))
            },
            label = "studyV2NativeLayerVisibility",
        ) {
            Surface(
                color = MaterialTheme.colorScheme.surface,
                modifier = Modifier
                    .fillMaxSize()
                    // Consume any stray touches so underlying WebViews never react
                    .pointerInput(Unit) {},
            ) {
                Box(modifier = Modifier.fillMaxSize()) {
                    AnimatedContent(
                        targetState = lastNativeRoute,
                        transitionSpec = {
                            val forward = targetState is StudyV2Route.CourseDetail && initialState is StudyV2Route.Home
                            NeoMotion.sharedAxisX(forward = forward)
                        },
                        contentKey = { route ->
                            when (route) {
                                StudyV2Route.Home -> "home"
                                is StudyV2Route.CourseDetail -> "course_${route.course.key}"
                                is StudyV2Route.WebPage -> "home"
                            }
                        },
                        label = "studyV2RouteSharedAxisX",
                        modifier = Modifier.fillMaxSize(),
                    ) { currentRoute ->
                        when (currentRoute) {
                            StudyV2Route.Home -> StudyHomeDashboard(
                                state = studyState,
                                onGoToAccountSettings = onGoToAccountSettings,
                                modifier = Modifier.fillMaxSize(),
                            )
                            is StudyV2Route.CourseDetail -> StudyCourseDetailScreen(
                                course = currentRoute.course,
                                state = studyState,
                                onJumpToSignAndDetect = onJumpToSignAndDetect,
                                modifier = Modifier.fillMaxSize(),
                            )
                            is StudyV2Route.WebPage -> Unit
                        }
                    }

                    // Loading scrim while target page is pre-loading in ChaoxingWebView before revealing browser
                    AnimatedVisibility(
                        visible = studyState.pendingNavigationTitle != null,
                        enter = fadeIn(tween(150)),
                        exit = fadeOut(tween(150)),
                        modifier = Modifier.fillMaxSize(),
                    ) {
                        Box(
                            contentAlignment = Alignment.Center,
                            modifier = Modifier
                                .fillMaxSize()
                                .background(MaterialTheme.colorScheme.scrim.copy(alpha = 0.28f))
                                .pointerInput(Unit) {},
                        ) {
                            Surface(
                                shape = RoundedCornerShape(22.dp),
                                color = MaterialTheme.colorScheme.surfaceContainerHigh,
                                tonalElevation = 6.dp,
                                shadowElevation = 8.dp,
                                modifier = Modifier.padding(horizontal = 32.dp),
                            ) {
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                                    modifier = Modifier.padding(start = 18.dp, end = 10.dp, top = 14.dp, bottom = 14.dp),
                                ) {
                                    CircularProgressIndicator(
                                        strokeWidth = 2.5.dp,
                                        modifier = Modifier.size(22.dp),
                                    )
                                    Text(
                                        text = "正在加载「${studyState.pendingNavigationTitle.orEmpty()}」...",
                                        style = MaterialTheme.typography.bodyMedium,
                                        fontWeight = FontWeight.Medium,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                        modifier = Modifier.weight(1f, fill = false),
                                    )
                                    TextButton(
                                        onClick = { studyState.cancelPendingNavigation() },
                                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                    ) {
                                        Text("取消")
                                    }
                                }
                            }
                        }
                    }

                    // Floating resume bar with M3 Expressive spring entrance/exit
                    AnimatedVisibility(
                        visible = liveState.running || liveState.needsAttention,
                        enter = slideInVertically(
                            initialOffsetY = { it / 2 },
                            animationSpec = NeoMotion.expressiveSpatialSpring(),
                        ) + fadeIn(NeoMotion.emphasizedEnterTween(220)) + scaleIn(
                            initialScale = 0.92f,
                            animationSpec = NeoMotion.expressiveSpatialSpring(),
                        ),
                        exit = slideOutVertically(
                            targetOffsetY = { it / 2 },
                            animationSpec = NeoMotion.emphasizedExitTween(160),
                        ) + fadeOut(NeoMotion.emphasizedExitTween(130)) + scaleOut(
                            targetScale = 0.94f,
                            animationSpec = NeoMotion.emphasizedExitTween(160),
                        ),
                        modifier = Modifier
                            .align(Alignment.BottomCenter)
                            .padding(horizontal = 16.dp, vertical = 12.dp),
                    ) {
                        BackgroundTaskResumeBar(
                            liveState = liveState,
                            onResumeWeb = { studyState.resumeLastWebPage() },
                            onStopTask = { PythonBackendManager.stopCurrentTask() },
                        )
                    }
                }
            }
        }

        // Layer 4: Floating AI / video / sign status pill
        val isSignSuccessBanner = liveState.stage == "sign_success"
        val isPostSolveBanner = liveState.stage == "pending_submit" || liveState.stage == "submitted"
        val isStatusBanner = isSignSuccessBanner || isPostSolveBanner
        GeminiAuraBorderOverlay(
            active = !onboardingFullscreen && (liveState.running || isStatusBanner),
            showGlow = liveState.shouldShowGeminiGlow(),
            ghosted = (!isStudy || isV2NativeOverlay) && !isSignSuccessBanner,
            statusLabel = when (liveState.stage) {
                "sign_success" -> liveState.title.ifBlank { "签到成功" }
                "pending_submit" -> "待提交"
                "submitted" -> "已提交"
                else -> liveState.subtitle.ifBlank { liveState.title }
            },
            onGhostPillBoundsChanged = onGhostPillBoundsChanged,
            modifier = Modifier.fillMaxSize(),
        )

        // Layer 4.5: Bottom floating warning when user taps the locked answering WebView during AI collecting / filling
        val effectiveConsoleHeaderDp = if (consoleHeaderHeightPx > 0) {
            with(density) { consoleHeaderHeightPx.toDp() }
        } else {
            collapsedCardReserve
        }
        val promptBottomOffset = if (studyConsoleExpanded) {
            12.dp
        } else {
            maxOf(collapsedCardReserve, effectiveConsoleHeaderDp) + 10.dp
        }
        AnimatedVisibility(
            visible = isV2WebViewMode && lockToastMessage != null,
            enter = slideInVertically(
                initialOffsetY = { it / 2 },
                animationSpec = NeoMotion.expressiveSpatialSpring(),
            ) + fadeIn(NeoMotion.emphasizedEnterTween(180)),
            exit = slideOutVertically(
                targetOffsetY = { it / 2 },
                animationSpec = NeoMotion.emphasizedExitTween(160),
            ) + fadeOut(NeoMotion.emphasizedExitTween(130)),
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .padding(bottom = promptBottomOffset),
        ) {
            val msg = lockToastMessage.orEmpty()
            // Keep outer spacing INSIDE AnimatedVisibility so rounded corners and drop shadow are never clipped
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 8.dp),
            ) {
                Surface(
                    color = MaterialTheme.colorScheme.inverseSurface,
                    contentColor = MaterialTheme.colorScheme.inverseOnSurface,
                    shape = RoundedCornerShape(20.dp),
                    border = BorderStroke(
                        0.5.dp,
                        MaterialTheme.colorScheme.inverseOnSurface.copy(alpha = 0.14f),
                    ),
                    shadowElevation = 4.dp,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Row(
                        modifier = Modifier.padding(start = 14.dp, end = 8.dp, top = 8.dp, bottom = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.Lock,
                            contentDescription = null,
                            tint = MaterialTheme.colorScheme.inversePrimary,
                            modifier = Modifier.size(18.dp),
                        )
                        Text(
                            text = msg,
                            style = MaterialTheme.typography.bodyMedium,
                            fontWeight = FontWeight.Medium,
                            modifier = Modifier.weight(1f),
                        )
                        TextButton(
                            onClick = {
                                lockToastMessage = null
                                PythonBackendManager.pauseCurrentTask()
                            },
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                        ) {
                            Text(
                                text = "暂停任务",
                                color = MaterialTheme.colorScheme.inversePrimary,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun BackgroundTaskResumeBar(
    liveState: LiveUpdateState,
    onResumeWeb: () -> Unit,
    onStopTask: () -> Unit,
) {
    Surface(
        color = MaterialTheme.colorScheme.primaryContainer,
        contentColor = MaterialTheme.colorScheme.onPrimaryContainer,
        shape = RoundedCornerShape(20.dp),
        shadowElevation = 6.dp,
        modifier = Modifier
            .fillMaxWidth()
            .clickable { onResumeWeb() },
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Icon(
                imageVector = if (liveState.shouldShowGeminiGlow()) Icons.Rounded.AutoAwesome else Icons.Rounded.PlayCircleOutline,
                contentDescription = null,
                modifier = Modifier.size(22.dp),
            )
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = liveState.title,
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    text = "${liveState.subtitle} · 点此回到网页",
                    style = MaterialTheme.typography.bodySmall,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (liveState.running) {
                FilledTonalIconButton(onClick = onStopTask) {
                    Icon(Icons.Rounded.StopCircle, contentDescription = "停止任务")
                }
            }
        }
    }
}
