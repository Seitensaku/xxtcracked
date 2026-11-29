package com.xxtcracked.neo.ui.screens.study_v2

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material.icons.automirrored.rounded.Assignment
import androidx.compose.material.icons.automirrored.rounded.Login
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Inbox
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Badge
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshDefaults
import androidx.compose.material3.pulltorefresh.PullToRefreshState
import androidx.compose.material3.pulltorefresh.pullToRefresh
import androidx.compose.material3.pulltorefresh.rememberPullToRefreshState
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.xxtcracked.neo.ui.theme.NeoMotion
import com.xxtcracked.neo.webview.ChaoxingBrowserMode
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun StudyHomeDashboard(
    state: StudyV2StateHolder,
    onGoToAccountSettings: () -> Unit = {},
    modifier: Modifier = Modifier,
) {
    LaunchedEffect(state.homeSubTab) {
        when (state.homeSubTab) {
            StudyHomeSubTab.COURSES -> if (state.courses.isEmpty() && !state.coursesLoading) state.ensureCoursesLoadedOnStartup()
            StudyHomeSubTab.HOMEWORK -> state.ensureHomeworksLoaded()
            StudyHomeSubTab.INBOX -> state.ensureInboxLoaded()
        }
    }

    var selectedMessage by remember { mutableStateOf<StudyInboxMessage?>(null) }

    Column(modifier = modifier.fillMaxSize()) {
        // Segmented top selector: 课程 / 作业 / 收件箱
        val todoHwCount = remember(state.homeworks) {
            state.homeworks.count { it.statusGroup == 0 || it.statusGroup == 1 }
        }
        val unreadInboxCount = remember(state.inboxMessages) {
            state.inboxMessages.count { it.unread }
        }

        SingleChoiceSegmentedButtonRow(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp, vertical = 10.dp),
        ) {
            StudyHomeSubTab.entries.forEachIndexed { idx, tab ->
                val count = when (tab) {
                    StudyHomeSubTab.COURSES -> state.courses.size
                    StudyHomeSubTab.HOMEWORK -> todoHwCount
                    StudyHomeSubTab.INBOX -> unreadInboxCount
                }
                SegmentedButton(
                    selected = state.homeSubTab == tab,
                    onClick = { state.homeSubTab = tab },
                    shape = SegmentedButtonDefaults.itemShape(
                        index = idx,
                        count = StudyHomeSubTab.entries.size,
                    ),
                    icon = {
                        Icon(
                            imageVector = when (tab) {
                                StudyHomeSubTab.COURSES -> Icons.AutoMirrored.Rounded.MenuBook
                                StudyHomeSubTab.HOMEWORK -> Icons.AutoMirrored.Rounded.Assignment
                                StudyHomeSubTab.INBOX -> Icons.Rounded.Inbox
                            },
                            contentDescription = null,
                            modifier = Modifier.size(18.dp),
                        )
                    },
                    label = {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(tab.label, maxLines = 1)
                            if (state.loggedIn && !state.accountSwitching && count > 0 && tab != StudyHomeSubTab.COURSES) {
                                Spacer(Modifier.width(4.dp))
                                Badge { Text(if (count > 99) "99+" else "$count") }
                            }
                        }
                    },
                )
            }
        }

        val dashboardStateKey = when {
            state.accountSwitching -> 0
            !state.loggedIn -> 1
            else -> 2
        }

        AnimatedContent(
            targetState = dashboardStateKey,
            transitionSpec = { NeoMotion.fadeThrough(scaleInitial = 0.96f) },
            label = "studyHomeAuthStateTransition",
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth(),
        ) { authMode ->
            when (authMode) {
                0 -> {
                    LoadingCenter(
                        label = "正在自动登录学习通账号...",
                        scrollable = false,
                    )
                }
                1 -> {
                    StudyPullToRefreshBox(
                        isRefreshing = state.coursesLoading,
                        enabled = state.isCoursesPullRefreshEnabled,
                        onRefresh = { state.refreshCourses(forceProgress = true, userInitiated = true) },
                        modifier = Modifier.fillMaxSize(),
                    ) {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .verticalScroll(rememberScrollState()),
                        ) {
                            LoginRequiredCard(
                                onGoToAccountSettings = onGoToAccountSettings,
                                onOpenLogin = { state.openLoginPage() },
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(16.dp),
                            )
                        }
                    }
                }
                else -> {
                    AnimatedContent(
                        targetState = state.homeSubTab,
                        transitionSpec = {
                            NeoMotion.lateralTabSwitch(movingRight = targetState.ordinal > initialState.ordinal)
                        },
                        label = "studyHomeSubTabTransition",
                        modifier = Modifier.fillMaxSize(),
                    ) { currentSubTab ->
                        when (currentSubTab) {
                            StudyHomeSubTab.COURSES -> CoursesTabContent(state = state)
                            StudyHomeSubTab.HOMEWORK -> HomeworksTabContent(state = state)
                            StudyHomeSubTab.INBOX -> InboxTabContent(
                                state = state,
                                onSelectMessage = { selectedMessage = it },
                            )
                        }
                    }
                }
            }
        }
    }

    selectedMessage?.let { msg ->
        ModalBottomSheet(
            onDismissRequest = { selectedMessage = null },
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 20.dp)
                    .padding(bottom = 28.dp)
                    .verticalScroll(rememberScrollState()),
            ) {
                Text(
                    text = msg.title,
                    style = MaterialTheme.typography.titleLarge,
                    fontWeight = FontWeight.Bold,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    text = msg.detailMeta,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                HorizontalDivider(modifier = Modifier.padding(vertical = 12.dp))
                Text(
                    text = msg.content.ifBlank { msg.summary.ifBlank { "（无正文内容，可在网页中查看完整附件）" } },
                    style = MaterialTheme.typography.bodyMedium,
                )
                Spacer(Modifier.height(20.dp))
                val jumpTarget = remember(msg, state.courses) {
                    state.resolveInboxJumpTarget(msg)
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    OutlinedButton(
                        onClick = { selectedMessage = null },
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("关闭")
                    }
                    if (jumpTarget != null) {
                        Button(
                            onClick = {
                                selectedMessage = null
                                state.openCourseFromInbox(jumpTarget)
                            },
                            modifier = Modifier.weight(1f),
                        ) {
                            Icon(Icons.AutoMirrored.Rounded.ArrowForward, contentDescription = null, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("跳转到")
                        }
                    } else {
                        Button(
                            onClick = {
                                val targetUrl = msg.url.ifBlank { state.inboxWebUrl }
                                selectedMessage = null
                                state.openWebPage(
                                    title = msg.title,
                                    subtitle = msg.sender,
                                    url = targetUrl,
                                    browserMode = ChaoxingBrowserMode.DESKTOP,
                                    fromCourse = null,
                                )
                            },
                            modifier = Modifier.weight(1f),
                        ) {
                            Icon(Icons.Rounded.Language, contentDescription = null, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(6.dp))
                            Text("网页查看")
                        }
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun CoursesTabContent(state: StudyV2StateHolder) {
    val displayed = remember(state.courses, state.searchQuery, state.sortMode, state.openHistory) {
        state.displayedCourses()
    }
    val onOpenCourse: (StudyCourse) -> Unit = remember(state) {
        { course -> state.openCourse(course) }
    }
    var scrollToTopTrigger by remember { mutableStateOf(0) }
    var wasCoursesLoading by remember { mutableStateOf(false) }

    // Pre-warm ICU Pinyin sort keys off the main thread so switching to "按名称 A-Z" is instant
    LaunchedEffect(state.courses) {
        if (state.courses.isNotEmpty()) {
            val names = state.courses.map { it.name }
            withContext(Dispatchers.Default) {
                PinyinSortHelper.warmUp(names)
            }
        }
    }
    LaunchedEffect(state.coursesLoading) {
        if (wasCoursesLoading && !state.coursesLoading) {
            scrollToTopTrigger++
        }
        wasCoursesLoading = state.coursesLoading
    }

    Column(modifier = Modifier.fillMaxSize()) {
        // Search box
        OutlinedTextField(
            value = state.searchQuery,
            onValueChange = { state.searchQuery = it },
            placeholder = { Text("搜索课程名、老师或拼音...") },
            leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
            trailingIcon = {
                AnimatedVisibility(
                    visible = state.searchQuery.isNotEmpty(),
                    enter = fadeIn(NeoMotion.emphasizedEnterTween(160)) + scaleIn(initialScale = 0.8f, animationSpec = NeoMotion.fastSpatialSpring()),
                    exit = fadeOut(NeoMotion.emphasizedExitTween(120)) + scaleOut(targetScale = 0.8f, animationSpec = NeoMotion.fastSpatialSpring()),
                ) {
                    IconButton(onClick = { state.searchQuery = "" }) {
                        Icon(Icons.Rounded.Close, contentDescription = "清空搜索")
                    }
                }
            },
            singleLine = true,
            shape = RoundedCornerShape(16.dp),
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp),
        )

        // Sort chips (scrollable on small screens) + pinned right-aligned progress counter
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                modifier = Modifier
                    .weight(1f)
                    .horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                CourseSortMode.entries.forEach { mode ->
                    FilterChip(
                        selected = state.sortMode == mode,
                        onClick = {
                            if (state.sortMode == mode) {
                                scrollToTopTrigger++
                            } else {
                                state.sortMode = mode
                            }
                        },
                        label = { Text(mode.label, maxLines = 1, softWrap = false) },
                    )
                }
            }
            if (state.progressLoading && state.progressTotalCount > 0) {
                Text(
                    text = "${state.progressDoneCount}/${state.progressTotalCount}",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.primary,
                    maxLines = 1,
                    softWrap = false,
                    modifier = Modifier.padding(start = 8.dp),
                )
            }
        }

        AnimatedVisibility(
            visible = state.progressLoading && state.courses.isNotEmpty(),
            enter = expandVertically(animationSpec = NeoMotion.sizeSpring()) + fadeIn(NeoMotion.emphasizedEnterTween(180)),
            exit = shrinkVertically(animationSpec = NeoMotion.sizeSpring()) + fadeOut(NeoMotion.emphasizedExitTween(140)),
        ) {
            val rawStreamFraction = if (state.progressTotalCount > 0) {
                (state.progressDoneCount.toFloat() / state.progressTotalCount.toFloat()).coerceIn(0f, 1f)
            } else {
                0f
            }
            val animatedStreamFraction by animateFloatAsState(
                targetValue = rawStreamFraction,
                animationSpec = NeoMotion.defaultSpatialSpring(),
                label = "coursesStreamProgress",
            )
            if (rawStreamFraction > 0f) {
                LinearProgressIndicator(
                    progress = { animatedStreamFraction },
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(2.dp),
                )
            } else {
                LinearProgressIndicator(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(2.dp),
                )
            }
        }

        AnimatedVisibility(
            visible = state.rateLimited,
            enter = expandVertically(animationSpec = NeoMotion.sizeSpring()) + fadeIn(NeoMotion.emphasizedEnterTween(200)),
            exit = shrinkVertically(animationSpec = NeoMotion.sizeSpring()) + fadeOut(NeoMotion.emphasizedExitTween(140)),
        ) {
            Surface(
                color = MaterialTheme.colorScheme.errorContainer,
                contentColor = MaterialTheme.colorScheme.onErrorContainer,
                shape = RoundedCornerShape(14.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 6.dp),
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Icon(Icons.Rounded.WarningAmber, contentDescription = null, modifier = Modifier.size(18.dp))
                    Text(
                        text = "触发学习通频率保护（9010），已自动暂停后台抓取。请在网页完成验证后下拉刷新。",
                        style = MaterialTheme.typography.labelMedium,
                        modifier = Modifier.weight(1f),
                    )
                }
            }
        }

        val showInitialCoursesCenterLoader = state.coursesLoading && state.courses.isEmpty() && !state.coursesLoadedOnce
        val coursesStage = when {
            showInitialCoursesCenterLoader -> 0
            state.coursesError != null && state.courses.isEmpty() -> 1
            displayed.isEmpty() -> 2
            else -> 3
        }
        StudyPullToRefreshBox(
            isRefreshing = state.coursesLoading && !showInitialCoursesCenterLoader,
            enabled = state.isCoursesPullRefreshEnabled,
            onRefresh = { state.refreshCourses(forceProgress = true, userInitiated = true) },
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth(),
        ) {
            AnimatedContent(
                targetState = coursesStage to state.sortMode,
                transitionSpec = {
                    if (targetState.second != initialState.second) {
                        NeoMotion.lateralTabSwitch(
                            movingRight = targetState.second.ordinal > initialState.second.ordinal,
                        )
                    } else {
                        NeoMotion.fadeThrough(scaleInitial = 0.97f)
                    }
                },
                label = "coursesSortAndStageTransition",
                modifier = Modifier.fillMaxSize(),
            ) { (stage, activeSortMode) ->
                val sortItems = remember(state.courses, state.searchQuery, activeSortMode, state.openHistory) {
                    state.displayedCourses(activeSortMode)
                }
                when (stage) {
                    0 -> {
                        LoadingCenter("正在抓取「我学的课」（体验新版）...")
                    }
                    1 -> {
                        ErrorRetryCard(
                            message = state.coursesError.orEmpty(),
                            onOpenWeb = { state.openLoginPage() },
                        )
                    }
                    2 -> {
                        EmptyCenter(
                            title = if (state.searchQuery.isNotBlank()) "未找到匹配的课程" else "暂无进行中的课程",
                            subtitle = if (state.searchQuery.isNotBlank()) {
                                "尝试更换关键词，或清空搜索框"
                            } else {
                                "仅展示「我学的课」且未结束的课程；下拉可刷新当前页"
                            },
                        )
                    }
                    else -> {
                        val listState = rememberLazyListState()
                        var lastHandledScrollTrigger by remember { mutableStateOf(scrollToTopTrigger) }
                        LaunchedEffect(scrollToTopTrigger) {
                            if (scrollToTopTrigger > lastHandledScrollTrigger) {
                                lastHandledScrollTrigger = scrollToTopTrigger
                                if (listState.firstVisibleItemIndex > 0 || listState.firstVisibleItemScrollOffset > 0) {
                                    listState.animateScrollToItem(0)
                                }
                            }
                        }
                        LazyColumn(
                            state = listState,
                            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 4.dp, bottom = 96.dp),
                            verticalArrangement = Arrangement.spacedBy(12.dp),
                            modifier = Modifier.fillMaxSize(),
                        ) {
                            items(
                                items = sortItems,
                                key = { it.key },
                                contentType = { "course_card" },
                            ) { course ->
                                CourseProgressCard(
                                    course = course,
                                    progressLoading = state.progressLoading && !course.progressLoaded,
                                    onClick = remember(course, onOpenCourse) { { onOpenCourse(course) } },
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun CourseProgressCard(
    course: StudyCourse,
    progressLoading: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val cardBorder = BorderStroke(0.5.dp, MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.45f))
    Card(
        onClick = onClick,
        shape = RoundedCornerShape(20.dp),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
        ),
        border = cardBorder,
        modifier = modifier.fillMaxWidth(),
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                CourseCoverThumbnail(
                    coverUrl = course.coverUrl,
                    courseTitle = course.name,
                    modifier = Modifier
                        .width(104.dp)
                        .height(68.dp)
                        .clip(RoundedCornerShape(14.dp)),
                )

                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = course.name,
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Spacer(Modifier.height(4.dp))
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            imageVector = Icons.Rounded.Person,
                            contentDescription = null,
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.size(14.dp),
                        )
                        Spacer(Modifier.width(4.dp))
                        Text(
                            text = course.teacher.ifBlank { "未标注教师" },
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    if (course.metaText.isNotBlank()) {
                        Text(
                            text = course.metaText,
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.8f),
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }

            Spacer(Modifier.height(10.dp))

            // 体验新版任务点进度（已完成 / 未完成）
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                when {
                    progressLoading -> {
                        Text(
                            text = "正在获取任务点进度...",
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    course.totalTasks > 0 -> {
                        Text(
                            text = "已完成 ${course.completedTasks} · 未完成 ${course.unfinishedTasks}",
                            style = MaterialTheme.typography.labelMedium,
                            fontWeight = FontWeight.Medium,
                            color = if (course.unfinishedTasks > 0) {
                                MaterialTheme.colorScheme.primary
                            } else {
                                MaterialTheme.colorScheme.tertiary
                            },
                        )
                        val pct = (course.progressFraction * 100).toInt()
                        Text(
                            text = "$pct% (${course.completedTasks}/${course.totalTasks})",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    course.progressLoaded -> {
                        Text(
                            text = "暂无未完成任务点",
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    else -> {
                        Text(
                            text = "点击查看章节任务点",
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }

            if (course.totalTasks > 0) {
                Spacer(Modifier.height(6.dp))
                LinearProgressIndicator(
                    progress = { course.progressFraction },
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(6.dp)
                        .clip(RoundedCornerShape(999.dp)),
                )
            }
        }
    }
}

private val HomeworkCardShape = RoundedCornerShape(18.dp)
private val HomeworkBadgeShape = RoundedCornerShape(8.dp)
private val InboxCardShape = RoundedCornerShape(18.dp)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun HomeworksTabContent(state: StudyV2StateHolder) {
    val displayed = remember(state.homeworks, state.homeworkFilter) {
        state.displayedHomeworks()
    }
    val filterCounts = remember(state.homeworks) {
        var unfinished = 0
        var pendingReview = 0
        var completed = 0
        for (hw in state.homeworks) {
            when (hw.statusGroup) {
                0, 1 -> unfinished++
                2 -> pendingReview++
                3 -> completed++
            }
        }
        mapOf(
            HomeworkFilter.ALL to state.homeworks.size,
            HomeworkFilter.UNFINISHED to unfinished,
            HomeworkFilter.PENDING_REVIEW to pendingReview,
            HomeworkFilter.COMPLETED to completed,
        )
    }
    val onOpenHomework: (StudyHomework) -> Unit = remember(state) {
        { hw ->
            state.openWebPage(
                title = hw.title,
                subtitle = hw.courseName.ifBlank { hw.statusLabel },
                url = hw.url,
                browserMode = ChaoxingBrowserMode.MOBILE_PHONE,
                fromCourse = null,
                isHomework = true,
            )
        }
    }
    var scrollToTopTrigger by remember { mutableStateOf(0) }
    var wasHomeworksLoading by remember { mutableStateOf(false) }
    LaunchedEffect(state.homeworksLoading) {
        if (wasHomeworksLoading && !state.homeworksLoading) {
            scrollToTopTrigger++
        }
        wasHomeworksLoading = state.homeworksLoading
    }

    Column(modifier = Modifier.fillMaxSize()) {
        // Filter chips (pull-to-refresh refreshes ONLY homeworks; 打回 is merged into 未完成)
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .horizontalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            HomeworkFilter.entries.forEach { f ->
                val count = filterCounts[f] ?: 0
                FilterChip(
                    selected = state.homeworkFilter == f,
                    onClick = {
                        if (state.homeworkFilter == f) {
                            scrollToTopTrigger++
                        } else {
                            state.homeworkFilter = f
                        }
                    },
                    label = {
                        Text(if (count > 0) "${f.label} ($count)" else f.label)
                    },
                )
            }
        }

        val showInitialHomeworksCenterLoader = !state.homeworksLoadedOnce && state.homeworks.isEmpty() && state.homeworksError == null
        val homeworksStage = when {
            showInitialHomeworksCenterLoader -> 0
            state.homeworksError != null && state.homeworks.isEmpty() -> 1
            displayed.isEmpty() -> 2
            else -> 3
        }
        StudyPullToRefreshBox(
            isRefreshing = state.homeworksLoading && !showInitialHomeworksCenterLoader,
            enabled = state.isHomeworksPullRefreshEnabled,
            onRefresh = { state.ensureHomeworksLoaded(force = true, userInitiated = true) },
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth(),
        ) {
            AnimatedContent(
                targetState = homeworksStage to state.homeworkFilter,
                transitionSpec = {
                    if (targetState.second != initialState.second) {
                        NeoMotion.lateralTabSwitch(
                            movingRight = targetState.second.ordinal > initialState.second.ordinal,
                        )
                    } else {
                        NeoMotion.fadeThrough(scaleInitial = 0.97f)
                    }
                },
                label = "homeworksFilterAndStageTransition",
                modifier = Modifier.fillMaxSize(),
            ) { (stage, activeFilter) ->
                val filterItems = remember(state.homeworks, activeFilter) {
                    state.displayedHomeworks(activeFilter)
                }
                when (stage) {
                    0 -> {
                        LoadingCenter("正在汇总所有课程的「我的作业」...")
                    }
                    1 -> {
                        ErrorRetryCard(
                            message = state.homeworksError.orEmpty(),
                            onOpenWeb = {
                                state.openWebPage(
                                    title = "我的作业（网页版）",
                                    url = "https://mooc1-api.chaoxing.com/work/stu-work",
                                    browserMode = ChaoxingBrowserMode.MOBILE_PHONE,
                                    isHomework = true,
                                )
                            },
                        )
                    }
                    2 -> {
                        EmptyCenter(
                            title = "暂无对应状态的作业",
                            subtitle = "下拉刷新当前页，或打开网页版「我的作业」查看",
                            actionLabel = "打开网页版作业",
                            onAction = {
                                state.openWebPage(
                                    title = "我的作业（网页版）",
                                    url = "https://mooc1-api.chaoxing.com/work/stu-work",
                                    browserMode = ChaoxingBrowserMode.MOBILE_PHONE,
                                    isHomework = true,
                                )
                            },
                        )
                    }
                    else -> {
                        val listState = rememberLazyListState()
                        var lastHandledScrollTrigger by remember { mutableStateOf(scrollToTopTrigger) }
                        LaunchedEffect(scrollToTopTrigger) {
                            if (scrollToTopTrigger > lastHandledScrollTrigger) {
                                lastHandledScrollTrigger = scrollToTopTrigger
                                if (listState.firstVisibleItemIndex > 0 || listState.firstVisibleItemScrollOffset > 0) {
                                    listState.animateScrollToItem(0)
                                }
                            }
                        }
                        LazyColumn(
                            state = listState,
                            contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 96.dp),
                            verticalArrangement = Arrangement.spacedBy(10.dp),
                            modifier = Modifier.fillMaxSize(),
                        ) {
                            itemsIndexed(
                                items = filterItems,
                                key = { idx, hw -> "${hw.courseId}|${hw.classId}|${hw.id}|$idx" },
                                contentType = { _, _ -> "homework_card" },
                            ) { _, hw ->
                                HomeworkCard(
                                    homework = hw,
                                    onClick = remember(hw, onOpenHomework) { { onOpenHomework(hw) } },
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun HomeworkCard(
    homework: StudyHomework,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    highlightProgress: Float = 0f,
) {
    val colorScheme = MaterialTheme.colorScheme
    val defaultCardBorder = remember(colorScheme.outlineVariant) {
        BorderStroke(0.5.dp, colorScheme.outlineVariant.copy(alpha = 0.45f))
    }
    val hp = highlightProgress.coerceIn(0f, 1f)
    val cardContainer = if (hp > 0f) {
        lerp(colorScheme.surfaceContainerLow, colorScheme.primaryContainer, hp)
    } else {
        colorScheme.surfaceContainerLow
    }
    val cardBorder = if (hp > 0f) {
        BorderStroke(
            width = (0.5f + 1.5f * hp).dp,
            color = lerp(colorScheme.outlineVariant.copy(alpha = 0.45f), colorScheme.primary, hp),
        )
    } else {
        defaultCardBorder
    }
    val badgeContainer = when (homework.statusGroup) {
        0 -> colorScheme.primaryContainer
        1 -> colorScheme.errorContainer
        2 -> colorScheme.secondaryContainer
        else -> colorScheme.tertiaryContainer
    }
    val badgeContent = when (homework.statusGroup) {
        0 -> colorScheme.onPrimaryContainer
        1 -> colorScheme.onErrorContainer
        2 -> colorScheme.onSecondaryContainer
        else -> colorScheme.onTertiaryContainer
    }

    Card(
        onClick = onClick,
        shape = HomeworkCardShape,
        colors = CardDefaults.cardColors(
            containerColor = cardContainer,
        ),
        border = cardBorder,
        modifier = modifier.fillMaxWidth(),
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Surface(
                    color = badgeContainer,
                    contentColor = badgeContent,
                    shape = HomeworkBadgeShape,
                ) {
                    Text(
                        text = homework.statusLabel,
                        style = MaterialTheme.typography.labelSmall,
                        fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                    )
                }

                if (homework.courseName.isNotBlank()) {
                    Text(
                        text = homework.courseName,
                        style = MaterialTheme.typography.labelMedium,
                        color = colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f),
                    )
                }
            }

            Spacer(Modifier.height(6.dp))

            Text(
                text = homework.title,
                style = MaterialTheme.typography.titleSmall,
                fontWeight = FontWeight.SemiBold,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )

            if (homework.remainingText.isNotBlank()) {
                Spacer(Modifier.height(6.dp))
                val isUrgent = homework.isUrgent
                val urgentColor = if (isUrgent) colorScheme.error else colorScheme.onSurfaceVariant
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        imageVector = if (isUrgent) Icons.Rounded.WarningAmber else Icons.Rounded.Schedule,
                        contentDescription = null,
                        tint = urgentColor,
                        modifier = Modifier.size(14.dp),
                    )
                    Spacer(Modifier.width(4.dp))
                    Text(
                        text = homework.remainingText,
                        style = MaterialTheme.typography.labelMedium,
                        color = urgentColor,
                    )
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun InboxTabContent(
    state: StudyV2StateHolder,
    onSelectMessage: (StudyInboxMessage) -> Unit,
) {
    val listState = rememberLazyListState()
    var wasInboxLoading by remember { mutableStateOf(false) }
    LaunchedEffect(state.inboxLoading) {
        if (wasInboxLoading && !state.inboxLoading && (listState.firstVisibleItemIndex > 0 || listState.firstVisibleItemScrollOffset > 0)) {
            listState.animateScrollToItem(0)
        }
        wasInboxLoading = state.inboxLoading
    }
    val showInitialInboxCenterLoader = !state.inboxLoadedOnce && state.inboxMessages.isEmpty() && state.inboxError == null
    val inboxStage = when {
        showInitialInboxCenterLoader -> 0
        state.inboxError != null && state.inboxMessages.isEmpty() -> 1
        state.inboxMessages.isEmpty() -> 2
        else -> 3
    }
    StudyPullToRefreshBox(
        isRefreshing = state.inboxLoading && !showInitialInboxCenterLoader,
        enabled = state.isInboxPullRefreshEnabled,
        onRefresh = { state.ensureInboxLoaded(force = true, userInitiated = true) },
        modifier = Modifier.fillMaxSize(),
    ) {
        AnimatedContent(
            targetState = inboxStage,
            transitionSpec = { NeoMotion.fadeThrough(scaleInitial = 0.97f) },
            label = "inboxStageFadeThrough",
            modifier = Modifier.fillMaxSize(),
        ) { stage ->
            when (stage) {
                0 -> {
                    LoadingCenter("正在抓取收件箱通知...")
                }
                1 -> {
                    ErrorRetryCard(
                        message = state.inboxError.orEmpty(),
                    )
                }
                2 -> {
                    EmptyCenter(
                        title = "收件箱暂无通知",
                        subtitle = "下拉即可刷新收件箱",
                    )
                }
                else -> {
                    LazyColumn(
                        state = listState,
                        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 96.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                        modifier = Modifier.fillMaxSize(),
                    ) {
                        itemsIndexed(
                            items = state.inboxMessages,
                            key = { idx, msg -> "${msg.id}|${msg.timestamp}|$idx" },
                            contentType = { _, _ -> "inbox_card" },
                        ) { _, msg ->
                            InboxMessageCard(
                                message = msg,
                                onClick = remember(msg, onSelectMessage) { { onSelectMessage(msg) } },
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun InboxMessageCard(
    message: StudyInboxMessage,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colorScheme = MaterialTheme.colorScheme
    val cardBorder = remember(colorScheme.outlineVariant) {
        BorderStroke(0.5.dp, colorScheme.outlineVariant.copy(alpha = 0.45f))
    }
    Card(
        onClick = onClick,
        shape = InboxCardShape,
        colors = CardDefaults.cardColors(
            containerColor = colorScheme.surfaceContainerLow,
        ),
        border = cardBorder,
        modifier = modifier.fillMaxWidth(),
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (message.unread) {
                    Surface(
                        color = colorScheme.primary,
                        shape = CircleShape,
                        modifier = Modifier.size(8.dp),
                    ) {}
                }
                Text(
                    text = message.title,
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = if (message.unread) FontWeight.Bold else FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                if (message.timeText.isNotBlank()) {
                    Text(
                        text = message.timeText,
                        style = MaterialTheme.typography.labelSmall,
                        color = colorScheme.onSurfaceVariant,
                    )
                }
            }
            Spacer(Modifier.height(4.dp))
            Text(
                text = message.senderMeta,
                style = MaterialTheme.typography.labelMedium,
                color = colorScheme.primary,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            if (message.summary.isNotBlank()) {
                Spacer(Modifier.height(4.dp))
                Text(
                    text = message.summary,
                    style = MaterialTheme.typography.bodySmall,
                    color = colorScheme.onSurfaceVariant,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

@Composable
private fun LoginRequiredCard(
    onGoToAccountSettings: () -> Unit,
    onOpenLogin: () -> Unit,
    modifier: Modifier = Modifier,
) {
    ElevatedCard(
        shape = RoundedCornerShape(24.dp),
        modifier = modifier,
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(24.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Icon(
                imageVector = Icons.AutoMirrored.Rounded.Login,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.primary,
                modifier = Modifier.size(44.dp),
            )
            Spacer(Modifier.height(12.dp))
            Text(
                text = "暂未登录学习通账号",
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = "在「账号与 AI 设置」中添加并登录学习通账号后，将自动加载课程进度、作业与收件箱。",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.height(18.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Button(
                    onClick = onGoToAccountSettings,
                    modifier = Modifier.weight(1f),
                ) {
                    Text("去配置账号")
                }
                OutlinedButton(
                    onClick = onOpenLogin,
                    modifier = Modifier.weight(1f),
                ) {
                    Text("网页登录")
                }
            }
        }
    }
}

@Composable
internal fun LoadingCenter(label: String, scrollable: Boolean = true) {
    val base = if (scrollable) {
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp)
    } else {
        Modifier
            .fillMaxSize()
            .padding(24.dp)
    }
    Box(
        modifier = base,
        contentAlignment = Alignment.Center,
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            CircularProgressIndicator()
            Spacer(Modifier.height(12.dp))
            Text(
                text = label,
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
internal fun ErrorRetryCard(
    message: String,
    onOpenWeb: (() -> Unit)? = null,
    scrollable: Boolean = true,
) {
    val base = if (scrollable) {
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp)
    } else {
        Modifier
            .fillMaxSize()
            .padding(24.dp)
    }
    Box(
        modifier = base,
        contentAlignment = Alignment.Center,
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Icon(
                imageVector = Icons.Rounded.WarningAmber,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.error,
                modifier = Modifier.size(36.dp),
            )
            Spacer(Modifier.height(10.dp))
            Text(
                text = message.ifBlank { "加载失败，下拉即可重新加载" },
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                text = "下拉即可刷新当前页",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.8f),
            )
            if (onOpenWeb != null) {
                Spacer(Modifier.height(14.dp))
                OutlinedButton(onClick = onOpenWeb) { Text("打开网页版") }
            }
        }
    }
}

@Composable
internal fun EmptyCenter(
    title: String,
    subtitle: String,
    actionLabel: String? = null,
    onAction: (() -> Unit)? = null,
    scrollable: Boolean = true,
) {
    val base = if (scrollable) {
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp)
    } else {
        Modifier
            .fillMaxSize()
            .padding(24.dp)
    }
    Box(
        modifier = base,
        contentAlignment = Alignment.Center,
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Icon(
                imageVector = Icons.Rounded.CheckCircle,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.primary.copy(alpha = 0.7f),
                modifier = Modifier.size(36.dp),
            )
            Spacer(Modifier.height(10.dp))
            Text(
                text = title,
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold,
            )
            Spacer(Modifier.height(4.dp))
            Text(
                text = subtitle,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (actionLabel != null && onAction != null) {
                Spacer(Modifier.height(14.dp))
                TextButton(onClick = onAction) { Text(actionLabel) }
            }
        }
    }
}

/**
 * Pull-to-refresh container that silently ignores pull gestures (`enabled = false`) while loading
 * or during post-load cooldown — zero indicator peek, zero toast, zero callback.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun StudyPullToRefreshBox(
    isRefreshing: Boolean,
    onRefresh: () -> Unit,
    enabled: Boolean,
    modifier: Modifier = Modifier,
    state: PullToRefreshState = rememberPullToRefreshState(),
    contentAlignment: Alignment = Alignment.TopStart,
    content: @Composable BoxScope.() -> Unit,
) {
    Box(
        modifier = modifier.pullToRefresh(
            state = state,
            isRefreshing = isRefreshing,
            enabled = enabled,
            onRefresh = onRefresh,
        ),
        contentAlignment = contentAlignment,
    ) {
        content()
        PullToRefreshDefaults.Indicator(
            modifier = Modifier.align(Alignment.TopCenter),
            isRefreshing = isRefreshing,
            state = state,
        )
    }
}
