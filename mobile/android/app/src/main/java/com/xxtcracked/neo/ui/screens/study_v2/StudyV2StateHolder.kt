package com.xxtcracked.neo.ui.screens.study_v2

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import com.xxtcracked.neo.runtime.DebugLogExporter
import com.xxtcracked.neo.runtime.PythonBackendManager
import com.xxtcracked.neo.webview.ChaoxingBrowserMode
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

@Stable
class StudyV2StateHolder(
    private val appContext: Context,
    private val scope: CoroutineScope,
) {
    var route by mutableStateOf<StudyV2Route>(StudyV2Route.Home)
        private set

    /** Remembers the last active WebPage so users can jump back to a running chapter/exam in 1 tap. */
    var lastWebPage by mutableStateOf<StudyV2Route.WebPage?>(null)
        private set

    /** Non-null while waiting for ChaoxingWebView to finish loading a target page before revealing the browser. */
    var pendingNavigationTitle by mutableStateOf<String?>(null)
        private set
    private var pendingNavigationSeq: Long = 0L

    var homeSubTab by mutableStateOf(StudyHomeSubTab.COURSES)
    var searchQuery by mutableStateOf("")
    var sortMode by mutableStateOf(CourseSortMode.RECENT_OPEN)
    var homeworkFilter by mutableStateOf(HomeworkFilter.ALL)

    var loggedIn by mutableStateOf(true)
        private set
    var accountSwitching by mutableStateOf(false)
        private set
    var rateLimited by mutableStateOf(false)
        private set

    // Courses state
    var courses by mutableStateOf<List<StudyCourse>>(emptyList())
        private set
    var coursesLoading by mutableStateOf(false)
        private set
    var coursesLoadedOnce by mutableStateOf(false)
        private set
    var progressLoading by mutableStateOf(false)
        private set
    var progressDoneCount by mutableStateOf(0)
        private set
    var progressTotalCount by mutableStateOf(0)
        private set
    var coursesError by mutableStateOf<String?>(null)
        private set
    var openHistory by mutableStateOf<Map<String, Long>>(CourseOpenHistoryStore.loadAll(appContext))
        private set

    // Global Homeworks state
    var homeworks by mutableStateOf<List<StudyHomework>>(emptyList())
        private set
    var homeworksLoading by mutableStateOf(false)
        private set
    var homeworksError by mutableStateOf<String?>(null)
        private set
    var homeworksLoadedOnce by mutableStateOf(false)
        private set

    // Inbox state
    var inboxMessages by mutableStateOf<List<StudyInboxMessage>>(emptyList())
        private set
    var inboxLoading by mutableStateOf(false)
        private set
    var inboxError by mutableStateOf<String?>(null)
        private set
    var inboxWebUrl by mutableStateOf("https://notice.chaoxing.com/pc/notice/myNotice")
        private set
    var inboxLoadedOnce by mutableStateOf(false)
        private set

    // Course detail state
    private val detailCache = mutableStateMapOf<String, CourseDetailData>()
    var activeCourseTab by mutableStateOf(CourseDetailTab.TASKS)
    var courseDetailLoading by mutableStateOf(false)
        private set
    var courseTabRefreshing by mutableStateOf(false)
        private set
    var courseDetailError by mutableStateOf<String?>(null)
        private set
    var pendingCourseHighlight by mutableStateOf<CourseItemHighlightRequest?>(null)
        private set

    // Post-load 5s silent pull-to-refresh cooldown states (homeworks / inbox / course detail tabs)
    var homeworksRefreshCooldown by mutableStateOf(false)
        private set
    var inboxRefreshCooldown by mutableStateOf(false)
        private set
    private val courseTabCooldownMap = mutableStateMapOf<String, Boolean>()

    private var coursesJob: Job? = null
    private var progressJob: Job? = null
    private var homeworksJob: Job? = null
    private var inboxJob: Job? = null
    private var auxiliaryCacheJob: Job? = null
    private var detailJob: Job? = null
    private var tabRefreshJob: Job? = null
    private var homeworksCooldownJob: Job? = null
    private var inboxCooldownJob: Job? = null
    private val courseTabCooldownJobs = mutableMapOf<String, Job>()
    private var cachedUid: String = ""
    private var lastCoursesRefreshedAtMs: Long = 0L
    private var lastHomeworksRefreshedAtMs: Long = 0L
    private var lastInboxRefreshedAtMs: Long = 0L
    private var homeworksCacheUid: String = ""
    private var inboxCacheUid: String = ""
    private var auxiliaryHydratingUid: String = ""
    private var homeworksRequestSeq: Int = 0
    private var inboxRequestSeq: Int = 0
    private var highlightRequestSeq: Long = 0L

    init {
        hydrateAuxiliaryCachesIfNeeded()
    }

    val isCoursesPullRefreshEnabled: Boolean
        get() = !coursesLoading && !progressLoading

    val isHomeworksPullRefreshEnabled: Boolean
        get() = !homeworksLoading && !homeworksRefreshCooldown

    val isInboxPullRefreshEnabled: Boolean
        get() = !inboxLoading && !inboxRefreshCooldown

    fun isCourseTabPullRefreshEnabled(courseKey: String, tab: CourseDetailTab): Boolean {
        if (courseDetailLoading || courseTabRefreshing) return false
        return courseTabCooldownMap["${courseKey}_${tab.name}"] != true
    }

    private fun startHomeworksCooldown() {
        homeworksCooldownJob?.cancel()
        homeworksRefreshCooldown = true
        homeworksCooldownJob = scope.launch {
            delay(REFRESH_COOLDOWN_MS)
            homeworksRefreshCooldown = false
        }
    }

    private fun startInboxCooldown() {
        inboxCooldownJob?.cancel()
        inboxRefreshCooldown = true
        inboxCooldownJob = scope.launch {
            delay(REFRESH_COOLDOWN_MS)
            inboxRefreshCooldown = false
        }
    }

    private fun startCourseTabCooldown(courseKey: String, tab: CourseDetailTab) {
        val k = "${courseKey}_${tab.name}"
        courseTabCooldownJobs[k]?.cancel()
        courseTabCooldownMap[k] = true
        courseTabCooldownJobs[k] = scope.launch {
            delay(REFRESH_COOLDOWN_MS)
            courseTabCooldownMap.remove(k)
            courseTabCooldownJobs.remove(k)
        }
    }

    private fun startAllCourseTabsCooldown(courseKey: String) {
        CourseDetailTab.entries.forEach { tab ->
            startCourseTabCooldown(courseKey, tab)
        }
    }

    private fun clearAllRefreshCooldowns() {
        homeworksCooldownJob?.cancel()
        homeworksCooldownJob = null
        homeworksRefreshCooldown = false
        inboxCooldownJob?.cancel()
        inboxCooldownJob = null
        inboxRefreshCooldown = false
        courseTabCooldownJobs.values.forEach { it.cancel() }
        courseTabCooldownJobs.clear()
        courseTabCooldownMap.clear()
    }

    fun currentCourseDetail(courseKey: String): CourseDetailData? = detailCache[courseKey]

    fun displayedCourses(mode: CourseSortMode = sortMode): List<StudyCourse> {
        val filtered = if (searchQuery.isBlank()) {
            courses
        } else {
            courses.filter { PinyinSortHelper.matchesQuery(it, searchQuery) }
        }
        return when (mode) {
            CourseSortMode.RECENT_OPEN -> {
                filtered.sortedWith(
                    compareByDescending<StudyCourse> { openHistory[it.key] ?: 0L }
                )
            }
            CourseSortMode.LEAST_PROGRESS -> {
                filtered.sortedWith(
                    compareBy<StudyCourse>(
                        // Courses with unfinished tasks first, then loading, then completed courses, then zero-task courses
                        {
                            when {
                                !it.progressLoaded -> 1
                                it.totalTasks > 0 && it.unfinishedTasks > 0 -> 0
                                it.totalTasks > 0 -> 2
                                else -> 3
                            }
                        },
                        { it.progressFraction },
                        { -it.unfinishedTasks },
                        { it.completedTasks },
                    )
                )
            }
            CourseSortMode.NAME_AZ -> {
                filtered.sortedWith { a, b -> PinyinSortHelper.compareNames(a.name, b.name) }
            }
        }
    }

    fun displayedHomeworks(filter: HomeworkFilter = homeworkFilter): List<StudyHomework> {
        return when (filter) {
            HomeworkFilter.ALL -> homeworks
            // Merge 打回 (1) into 未完成 (0) so returned homeworks appear under 未完成
            HomeworkFilter.UNFINISHED -> homeworks.filter { it.statusGroup == 0 || it.statusGroup == 1 }
            else -> homeworks.filter { it.statusGroup == filter.statusGroup }
        }
    }

    private fun persistCoursesSnapshot(refreshedAtMs: Long = lastCoursesRefreshedAtMs) {
        val uid = cachedUid.ifBlank { StudyCourseCacheStore.resolveCurrentChaoxingUid() }
        if (uid.isBlank() || courses.isEmpty()) return
        cachedUid = uid
        StudyCourseCacheStore.save(
            context = appContext,
            uid = uid,
            courses = courses,
            lastRefreshedAtMs = refreshedAtMs,
        )
    }

    /**
     * Hydrates cached homeworks and inbox messages off the Main thread without triggering network
     * requests so the top Homework/Inbox red badges appear immediately on startup even when no
     * auto-refresh runs.
     */
    private fun hydrateAuxiliaryCachesIfNeeded(uidHint: String = "") {
        if (accountSwitching) return
        val knownUid = uidHint.ifBlank { cachedUid }
        if (knownUid.isNotBlank() && homeworksCacheUid == knownUid && inboxCacheUid == knownUid) return
        if (auxiliaryCacheJob?.isActive == true && (knownUid.isBlank() || knownUid == auxiliaryHydratingUid)) return

        auxiliaryCacheJob?.cancel()
        auxiliaryHydratingUid = knownUid
        auxiliaryCacheJob = scope.launch {
            val resolvedUid = knownUid.ifBlank {
                withContext(Dispatchers.IO) { StudyCourseCacheStore.resolveCurrentChaoxingUid() }
            }
            if (resolvedUid.isBlank() || accountSwitching) return@launch
            if (cachedUid.isNotBlank() && cachedUid != resolvedUid) return@launch
            val needHw = homeworksCacheUid != resolvedUid && !homeworksLoading && lastHomeworksRefreshedAtMs == 0L
            val needInbox = inboxCacheUid != resolvedUid && !inboxLoading && lastInboxRefreshedAtMs == 0L
            if (!needHw && !needInbox) return@launch

            val (hwSnap, inboxSnap) = withContext(Dispatchers.IO) {
                val hw = if (needHw) StudyHomeworkCacheStore.load(appContext, resolvedUid) else null
                val inbox = if (needInbox) StudyInboxCacheStore.load(appContext, resolvedUid) else null
                hw to inbox
            }
            if (accountSwitching) return@launch
            if (cachedUid.isNotBlank() && cachedUid != resolvedUid) return@launch
            if (cachedUid.isBlank()) {
                cachedUid = resolvedUid
            }

            if (needHw && !homeworksLoading && lastHomeworksRefreshedAtMs == 0L) {
                homeworksCacheUid = resolvedUid
                if (hwSnap != null) {
                    homeworks = hwSnap.homeworks
                    lastHomeworksRefreshedAtMs = hwSnap.lastRefreshedAtMs
                    homeworksLoadedOnce = true
                    homeworksError = null
                }
            }
            if (needInbox && !inboxLoading && lastInboxRefreshedAtMs == 0L) {
                inboxCacheUid = resolvedUid
                if (inboxSnap != null) {
                    inboxMessages = inboxSnap.messages
                    if (inboxSnap.webUrl.isNotBlank()) inboxWebUrl = inboxSnap.webUrl
                    lastInboxRefreshedAtMs = inboxSnap.lastRefreshedAtMs
                    inboxLoadedOnce = true
                    inboxError = null
                }
            }
            if (hwSnap != null || inboxSnap != null) {
                DebugLogExporter.recordAppEvent(
                    "StudyV2",
                    "hydrated cached auxiliary data: hw=${hwSnap?.homeworks?.size ?: -1}, inbox=${inboxSnap?.messages?.size ?: -1}",
                )
            }
        }
    }

    /**
     * Cold-start / account-ready course loader:
     * - Restores the per-account local progress snapshot immediately if available.
     * - Hydrates cached homeworks & inbox in background for instant top red badges.
     * - If the last full refresh was less than 30 minutes ago, skips auto network scraping
     *   (user can still pull-to-refresh or open any course to refresh that single course).
     * - If there is no local cache or last refresh was >= 30 minutes ago, automatically refreshes.
     */
    fun ensureCoursesLoadedOnStartup() {
        val uid = cachedUid.ifBlank { StudyCourseCacheStore.resolveCurrentChaoxingUid() }
        if (uid.isNotBlank()) {
            hydrateAuxiliaryCachesIfNeeded(uid)
        }
        if (courses.isNotEmpty() || coursesLoading || progressLoading) return
        val snapshot = StudyCourseCacheStore.load(appContext, uid)
        if (snapshot != null && snapshot.courses.isNotEmpty()) {
            cachedUid = uid
            lastCoursesRefreshedAtMs = snapshot.lastRefreshedAtMs
            courses = snapshot.courses
            loggedIn = true
            coursesLoadedOnce = true
            coursesError = null
            val now = System.currentTimeMillis()
            val ageMs = if (snapshot.lastRefreshedAtMs > 0L) now - snapshot.lastRefreshedAtMs else Long.MAX_VALUE
            if (ageMs in 0L until AUTO_REFRESH_INTERVAL_MS) {
                DebugLogExporter.recordAppEvent(
                    "StudyV2",
                    "loaded cached courses: count=${snapshot.courses.size}, age=${ageMs / 1000L}s (<1800s), skip auto refresh",
                )
                return
            }
            DebugLogExporter.recordAppEvent(
                "StudyV2",
                "cached courses stale: count=${snapshot.courses.size}, age=${ageMs / 1000L}s (>=1800s), triggering auto refresh",
            )
        }
        refreshCourses(forceProgress = true)
    }

    fun refreshCourses(forceProgress: Boolean = true, userInitiated: Boolean = false) {
        if (userInitiated && !isCoursesPullRefreshEnabled) return
        coursesJob?.cancel()
        coursesJob = scope.launch {
            coursesLoading = true
            coursesError = null
            val raw = PythonBackendManager.fetchStudyCoursesJson(clearRateLimit = userInitiated)
            val obj = runCatching { JSONObject(raw) }.getOrNull()
            if (obj == null) {
                coursesError = "课程数据解析失败"
                coursesLoadedOnce = true
                coursesLoading = false
                return@launch
            }
            val isLoggedIn = obj.optBoolean("loggedIn", true)
            loggedIn = isLoggedIn
            if (!obj.optBoolean("ok", false)) {
                coursesError = obj.optString("error", "获取课程失败")
                coursesLoadedOnce = true
                coursesLoading = false
                return@launch
            }

            val uid = StudyCourseCacheStore.resolveCurrentChaoxingUid()
            if (uid.isNotBlank()) {
                cachedUid = uid
                hydrateAuxiliaryCachesIfNeeded(uid)
            }

            // Preserve any already-known progress while refreshing so cards never flash 0/0
            val prevByKey = courses.associateBy { it.key }
            val parsed = obj.optJSONArray("courses").toList { StudyCourse.fromJson(it) }.map { c ->
                val prev = prevByKey[c.key]
                if (prev != null && prev.progressLoaded) {
                    c.copy(
                        completedTasks = prev.completedTasks,
                        unfinishedTasks = prev.unfinishedTasks,
                        totalTasks = prev.totalTasks,
                        progressLoaded = true,
                        firstUnfinishedChapterUrl = prev.firstUnfinishedChapterUrl,
                        firstUnfinishedChapterTitle = prev.firstUnfinishedChapterTitle,
                        firstChapterUrl = prev.firstChapterUrl,
                    )
                } else {
                    c
                }
            }
            courses = parsed
            coursesLoadedOnce = true
            val willLoadProgress = parsed.isNotEmpty() && (forceProgress || parsed.any { !it.progressLoaded })
            if (willLoadProgress) {
                persistCoursesSnapshot()
                loadCoursesProgress(parsed, forceRefresh = forceProgress)
            } else if (parsed.isNotEmpty()) {
                lastCoursesRefreshedAtMs = System.currentTimeMillis()
                persistCoursesSnapshot()
            }
            coursesLoading = false
            DebugLogExporter.recordAppEvent(
                "StudyV2",
                "refreshCourses ok: count=${parsed.size}, loggedIn=$isLoggedIn, forceProgress=$forceProgress",
            )
        }
    }

    private fun loadCoursesProgress(targetCourses: List<StudyCourse>, forceRefresh: Boolean = false) {
        progressJob?.cancel()
        val baseList = if (forceRefresh) targetCourses else targetCourses.filter { !it.progressLoaded }
        if (baseList.isEmpty()) {
            progressLoading = false
            if (courses.isNotEmpty()) {
                lastCoursesRefreshedAtMs = System.currentTimeMillis()
                persistCoursesSnapshot()
            }
            return
        }
        // Mark loading synchronously before coursesLoading clears so there is zero frame gap
        progressLoading = true
        progressDoneCount = 0
        progressTotalCount = baseList.size
        rateLimited = false

        progressJob = scope.launch {
            // Prioritize courses currently visible at the top of the user's sorted list
            val visibleOrder = displayedCourses().mapIndexed { idx, c -> c.key to idx }.toMap()
            val orderedTargets = baseList.sortedBy { visibleOrder[it.key] ?: Int.MAX_VALUE }
            progressTotalCount = orderedTargets.size

            var updatedCount = 0
            for (target in orderedTargets) {
                val raw = PythonBackendManager.fetchSingleCourseProgressJson(
                    courseId = target.courseId,
                    classId = target.classId,
                    cpi = target.cpi,
                    courseUrl = target.courseUrl,
                    forceRefresh = forceRefresh,
                )
                val obj = runCatching { JSONObject(raw) }.getOrNull()
                if (obj?.optBoolean("rateLimited", false) == true) {
                    rateLimited = true
                    break
                }
                if (obj != null && obj.optBoolean("ok", false)) {
                    val key = "${obj.optString("courseId", target.courseId)}_${obj.optString("classId", target.classId)}"
                    courses = courses.map { c ->
                        if (c.key == key) {
                            c.copy(
                                completedTasks = obj.optInt("completedTasks", c.completedTasks),
                                unfinishedTasks = obj.optInt("unfinishedTasks", c.unfinishedTasks),
                                totalTasks = obj.optInt("totalTasks", c.totalTasks),
                                progressLoaded = obj.optBoolean("progressLoaded", true),
                                firstUnfinishedChapterUrl = obj.optString("firstUnfinishedChapterUrl", c.firstUnfinishedChapterUrl),
                                firstUnfinishedChapterTitle = obj.optString("firstUnfinishedChapterTitle", c.firstUnfinishedChapterTitle),
                                firstChapterUrl = obj.optString("firstChapterUrl", c.firstChapterUrl),
                            )
                        } else {
                            c
                        }
                    }
                    updatedCount++
                    persistCoursesSnapshot()
                }
                progressDoneCount++
            }
            if (!rateLimited && updatedCount > 0) {
                lastCoursesRefreshedAtMs = System.currentTimeMillis()
                persistCoursesSnapshot()
            }
            progressLoading = false
            DebugLogExporter.recordAppEvent(
                "StudyV2",
                "loadCoursesProgress(stream) done: updated=$updatedCount/${orderedTargets.size}, rateLimited=$rateLimited",
            )
        }
    }

    fun ensureHomeworksLoaded(force: Boolean = false, userInitiated: Boolean = false) {
        if (userInitiated && !isHomeworksPullRefreshEnabled) return
        if (!force && homeworksLoading) return

        // Fast synchronous cache-hit path: avoids coroutine/IO/binder overhead on tab switches within 10 minutes
        if (!force && cachedUid.isNotBlank() && homeworksCacheUid == cachedUid && lastHomeworksRefreshedAtMs > 0L) {
            val ageMs = System.currentTimeMillis() - lastHomeworksRefreshedAtMs
            if (ageMs in 0L until HOMEWORK_INBOX_AUTO_REFRESH_INTERVAL_MS) {
                DebugLogExporter.recordAppEvent(
                    "StudyV2",
                    "homeworks cache fresh: count=${homeworks.size}, age=${ageMs / 1000L}s (<600s), skip auto refresh",
                )
                return
            }
        }

        val reqId = ++homeworksRequestSeq
        homeworksJob?.cancel()
        homeworksJob = scope.launch {
            if (!force) {
                val uid = cachedUid.ifBlank {
                    withContext(Dispatchers.IO) { StudyCourseCacheStore.resolveCurrentChaoxingUid() }
                }
                if (accountSwitching || reqId != homeworksRequestSeq) return@launch
                if (uid.isNotBlank() && homeworksCacheUid != uid) {
                    val snapshot = withContext(Dispatchers.IO) {
                        StudyHomeworkCacheStore.load(appContext, uid)
                    }
                    if (accountSwitching || reqId != homeworksRequestSeq) return@launch
                    if (cachedUid.isBlank()) cachedUid = uid
                    homeworksCacheUid = uid
                    if (snapshot != null) {
                        homeworks = snapshot.homeworks
                        lastHomeworksRefreshedAtMs = snapshot.lastRefreshedAtMs
                        homeworksLoadedOnce = true
                        homeworksError = null
                    }
                }
                val ageMs = if (lastHomeworksRefreshedAtMs > 0L) {
                    System.currentTimeMillis() - lastHomeworksRefreshedAtMs
                } else {
                    Long.MAX_VALUE
                }
                if (lastHomeworksRefreshedAtMs > 0L && ageMs in 0L until HOMEWORK_INBOX_AUTO_REFRESH_INTERVAL_MS) {
                    DebugLogExporter.recordAppEvent(
                        "StudyV2",
                        "loaded cached homeworks: count=${homeworks.size}, age=${ageMs / 1000L}s (<600s), skip auto refresh",
                    )
                    return@launch
                }
                if (lastHomeworksRefreshedAtMs > 0L) {
                    DebugLogExporter.recordAppEvent(
                        "StudyV2",
                        "cached homeworks stale: count=${homeworks.size}, age=${ageMs / 1000L}s (>=600s), triggering auto refresh",
                    )
                }
            }

            homeworksLoading = true
            homeworksError = null
            try {
                val coursesSnapshot = courses
                val currentLoggedIn = loggedIn
                val coursesJson = withContext(Dispatchers.Default) {
                    if (coursesSnapshot.isNotEmpty()) {
                        JSONArray().apply { coursesSnapshot.forEach { put(it.toProgressRequestJson()) } }.toString()
                    } else {
                        ""
                    }
                }
                val raw = PythonBackendManager.fetchStudyHomeworksJson(coursesJson)
                if (accountSwitching || reqId != homeworksRequestSeq) return@launch

                val parsedResult = withContext(Dispatchers.IO) {
                    val obj = runCatching { JSONObject(raw) }.getOrNull() ?: return@withContext null
                    val ok = obj.optBoolean("ok", false)
                    val isLoggedIn = obj.optBoolean("loggedIn", currentLoggedIn)
                    val errorMsg = obj.optString("error", "获取作业失败")
                    val list = if (ok) {
                        obj.optJSONArray("homeworks").toList { StudyHomework.fromJson(it) }
                    } else {
                        emptyList()
                    }
                    Triple(ok, isLoggedIn to errorMsg, list)
                }
                if (accountSwitching || reqId != homeworksRequestSeq) return@launch

                if (parsedResult == null) {
                    homeworksError = "作业数据解析失败"
                    homeworksLoadedOnce = true
                    return@launch
                }
                val (ok, meta, parsedList) = parsedResult
                val (isLoggedIn, errorMsg) = meta
                loggedIn = isLoggedIn
                if (!ok) {
                    homeworksError = errorMsg
                    homeworksLoadedOnce = true
                    return@launch
                }

                val refreshedAt = System.currentTimeMillis()
                homeworks = parsedList
                homeworksError = null
                homeworksLoadedOnce = true
                lastHomeworksRefreshedAtMs = refreshedAt

                val uid = withContext(Dispatchers.IO) {
                    StudyCourseCacheStore.resolveCurrentChaoxingUid()
                }.ifBlank { cachedUid }
                if (accountSwitching || reqId != homeworksRequestSeq) return@launch
                if (uid.isNotBlank()) {
                    cachedUid = uid
                    homeworksCacheUid = uid
                    withContext(Dispatchers.IO) {
                        StudyHomeworkCacheStore.save(
                            context = appContext,
                            uid = uid,
                            homeworks = parsedList,
                            lastRefreshedAtMs = refreshedAt,
                        )
                    }
                }
                startHomeworksCooldown()
                DebugLogExporter.recordAppEvent(
                    "StudyV2",
                    "refreshHomeworks ok: count=${parsedList.size}, force=$force",
                )
            } finally {
                if (reqId == homeworksRequestSeq) {
                    homeworksLoading = false
                }
            }
        }
    }

    fun ensureInboxLoaded(force: Boolean = false, userInitiated: Boolean = false) {
        if (userInitiated && !isInboxPullRefreshEnabled) return
        if (!force && inboxLoading) return

        // Fast synchronous cache-hit path: avoids coroutine/IO/binder overhead on tab switches within 10 minutes
        if (!force && cachedUid.isNotBlank() && inboxCacheUid == cachedUid && lastInboxRefreshedAtMs > 0L) {
            val ageMs = System.currentTimeMillis() - lastInboxRefreshedAtMs
            if (ageMs in 0L until HOMEWORK_INBOX_AUTO_REFRESH_INTERVAL_MS) {
                DebugLogExporter.recordAppEvent(
                    "StudyV2",
                    "inbox cache fresh: count=${inboxMessages.size}, age=${ageMs / 1000L}s (<600s), skip auto refresh",
                )
                return
            }
        }

        val reqId = ++inboxRequestSeq
        inboxJob?.cancel()
        inboxJob = scope.launch {
            if (!force) {
                val uid = cachedUid.ifBlank {
                    withContext(Dispatchers.IO) { StudyCourseCacheStore.resolveCurrentChaoxingUid() }
                }
                if (accountSwitching || reqId != inboxRequestSeq) return@launch
                if (uid.isNotBlank() && inboxCacheUid != uid) {
                    val snapshot = withContext(Dispatchers.IO) {
                        StudyInboxCacheStore.load(appContext, uid)
                    }
                    if (accountSwitching || reqId != inboxRequestSeq) return@launch
                    if (cachedUid.isBlank()) cachedUid = uid
                    inboxCacheUid = uid
                    if (snapshot != null) {
                        inboxMessages = snapshot.messages
                        if (snapshot.webUrl.isNotBlank()) inboxWebUrl = snapshot.webUrl
                        lastInboxRefreshedAtMs = snapshot.lastRefreshedAtMs
                        inboxLoadedOnce = true
                        inboxError = null
                    }
                }
                val ageMs = if (lastInboxRefreshedAtMs > 0L) {
                    System.currentTimeMillis() - lastInboxRefreshedAtMs
                } else {
                    Long.MAX_VALUE
                }
                if (lastInboxRefreshedAtMs > 0L && ageMs in 0L until HOMEWORK_INBOX_AUTO_REFRESH_INTERVAL_MS) {
                    DebugLogExporter.recordAppEvent(
                        "StudyV2",
                        "loaded cached inbox: count=${inboxMessages.size}, age=${ageMs / 1000L}s (<600s), skip auto refresh",
                    )
                    return@launch
                }
                if (lastInboxRefreshedAtMs > 0L) {
                    DebugLogExporter.recordAppEvent(
                        "StudyV2",
                        "cached inbox stale: count=${inboxMessages.size}, age=${ageMs / 1000L}s (>=600s), triggering auto refresh",
                    )
                }
            }

            inboxLoading = true
            inboxError = null
            try {
                val currentLoggedIn = loggedIn
                val raw = PythonBackendManager.fetchStudyInboxJson()
                if (accountSwitching || reqId != inboxRequestSeq) return@launch

                val parsedResult = withContext(Dispatchers.IO) {
                    val obj = runCatching { JSONObject(raw) }.getOrNull() ?: return@withContext null
                    val ok = obj.optBoolean("ok", false)
                    val isLoggedIn = obj.optBoolean("loggedIn", currentLoggedIn)
                    val errorMsg = obj.optString("error", "获取收件箱失败")
                    val webUrl = obj.optString("webUrl", "")
                    val list = if (ok) {
                        obj.optJSONArray("messages").toList { StudyInboxMessage.fromJson(it) }
                    } else {
                        emptyList()
                    }
                    Triple(ok, Triple(isLoggedIn, errorMsg, webUrl), list)
                }
                if (accountSwitching || reqId != inboxRequestSeq) return@launch

                if (parsedResult == null) {
                    inboxError = "收件箱解析失败"
                    inboxLoadedOnce = true
                    return@launch
                }
                val (ok, meta, parsedList) = parsedResult
                val (isLoggedIn, errorMsg, wu) = meta
                loggedIn = isLoggedIn
                if (!ok) {
                    inboxError = errorMsg
                    inboxLoadedOnce = true
                    return@launch
                }

                val refreshedAt = System.currentTimeMillis()
                inboxMessages = parsedList
                inboxError = null
                if (wu.isNotBlank()) inboxWebUrl = wu
                inboxLoadedOnce = true
                lastInboxRefreshedAtMs = refreshedAt

                val savedWebUrl = inboxWebUrl
                val uid = withContext(Dispatchers.IO) {
                    StudyCourseCacheStore.resolveCurrentChaoxingUid()
                }.ifBlank { cachedUid }
                if (accountSwitching || reqId != inboxRequestSeq) return@launch
                if (uid.isNotBlank()) {
                    cachedUid = uid
                    inboxCacheUid = uid
                    withContext(Dispatchers.IO) {
                        StudyInboxCacheStore.save(
                            context = appContext,
                            uid = uid,
                            messages = parsedList,
                            webUrl = savedWebUrl,
                            lastRefreshedAtMs = refreshedAt,
                        )
                    }
                }
                startInboxCooldown()
                DebugLogExporter.recordAppEvent(
                    "StudyV2",
                    "refreshInbox ok: count=${parsedList.size}, force=$force",
                )
            } finally {
                if (reqId == inboxRequestSeq) {
                    inboxLoading = false
                }
            }
        }
    }

    fun clearCourseHighlight(requestId: Long) {
        if (pendingCourseHighlight?.requestId == requestId) {
            pendingCourseHighlight = null
        }
    }

    fun resolveInboxJumpTarget(msg: StudyInboxMessage): InboxJumpTarget? {
        if (courses.isEmpty()) return null
        val title = msg.title.trim()
        val body = msg.content.ifBlank { msg.summary }.trim()
        val lowUrl = msg.url.lowercase()

        val targetTab: CourseDetailTab = when {
            lowUrl.contains("/exam") || lowUrl.contains("examid=") || lowUrl.contains("examrelationid=") ->
                CourseDetailTab.EXAMS
            lowUrl.contains("/work/") || lowUrl.contains("workid=") || lowUrl.contains("stu-work") ->
                CourseDetailTab.HOMEWORK
            else -> {
                val titleHasHw = title.contains("作业")
                val titleHasExam = title.contains("考试") ||
                    (title.contains("测验") && !title.contains("章节测验")) ||
                    title.contains("补考") ||
                    title.contains("期中") ||
                    title.contains("期末")
                when {
                    titleHasHw && !title.contains("考试") -> CourseDetailTab.HOMEWORK
                    titleHasExam -> CourseDetailTab.EXAMS
                    titleHasHw -> CourseDetailTab.HOMEWORK
                    else -> {
                        val bodyHasExam = EXAM_BODY_KEYWORDS.any { body.contains(it) }
                        val bodyHasHw = HOMEWORK_BODY_KEYWORDS.any { body.contains(it) }
                        when {
                            bodyHasExam && !bodyHasHw -> CourseDetailTab.EXAMS
                            bodyHasHw -> CourseDetailTab.HOMEWORK
                            bodyHasExam -> CourseDetailTab.EXAMS
                            else -> return null
                        }
                    }
                }
            }
        }

        val targetIdHint = msg.targetId.ifBlank {
            INBOX_TARGET_ID_REGEX.find(msg.url)?.groupValues?.getOrNull(1).orEmpty()
        }
        val prelimTargetTitleHint = extractInboxTargetTitleHint(
            msg = msg,
            title = title,
            body = body,
            matchedCourseName = msg.courseName,
        )
        val course = matchInboxCourse(
            msg = msg,
            title = title,
            body = body,
            targetTab = targetTab,
            targetIdHint = targetIdHint,
            targetTitleHint = prelimTargetTitleHint,
        ) ?: return null
        val targetTitleHint = extractInboxTargetTitleHint(
            msg = msg,
            title = title,
            body = body,
            matchedCourseName = course.name,
        )
        return InboxJumpTarget(
            course = course,
            tab = targetTab,
            targetTitleHint = targetTitleHint,
            targetIdHint = targetIdHint,
            noticeTitle = title,
            noticeContent = body,
        )
    }

    private fun matchInboxCourse(
        msg: StudyInboxMessage,
        title: String,
        body: String,
        targetTab: CourseDetailTab,
        targetIdHint: String,
        targetTitleHint: String,
    ): StudyCourse? {
        val cid = msg.courseId.ifBlank {
            INBOX_COURSE_ID_REGEX.find(msg.url)?.groupValues?.getOrNull(1).orEmpty()
        }
        val clid = msg.classId.ifBlank {
            INBOX_CLASS_ID_REGEX.find(msg.url)?.groupValues?.getOrNull(1).orEmpty()
        }
        if (cid.isNotBlank()) {
            val byCid = courses.filter { it.courseId == cid }
            if (byCid.isNotEmpty()) {
                return byCid.firstOrNull { clid.isNotBlank() && it.classId == clid } ?: byCid.first()
            }
        }

        val normCourseName = normalizeHighlightMatchText(msg.courseName)
        if (normCourseName.isNotBlank()) {
            courses.firstOrNull { normalizeHighlightMatchText(it.name) == normCourseName }?.let { return it }
            courses
                .map { it to normalizeHighlightMatchText(it.name) }
                .filter { (_, norm) -> norm.length >= 2 && (norm.contains(normCourseName) || normCourseName.contains(norm)) }
                .maxByOrNull { (_, norm) -> minOf(norm.length, normCourseName.length) }
                ?.first
                ?.let { return it }
        }

        val combined = "$title\n$body"
        val bracketedCandidates = buildList {
            INBOX_COURSE_LABEL_REGEX.findAll(combined).forEach { m ->
                val raw = trimTrailingNoticeFieldLabels(m.groupValues.getOrNull(1).orEmpty())
                val v = normalizeHighlightMatchText(raw)
                if (v.length >= 2) add(v)
            }
            INBOX_QUOTED_REGEX.findAll(combined).forEach { m ->
                val v = normalizeHighlightMatchText(m.groupValues.getOrNull(1).orEmpty())
                if (v.length >= 2) add(v)
            }
        }
        for (cand in bracketedCandidates) {
            courses.firstOrNull { normalizeHighlightMatchText(it.name) == cand }?.let { return it }
        }
        for (cand in bracketedCandidates) {
            courses
                .map { it to normalizeHighlightMatchText(it.name) }
                .filter { (_, norm) -> norm.length >= 2 && (norm.contains(cand) || cand.contains(norm)) }
                .maxByOrNull { (_, norm) -> minOf(norm.length, cand.length) }
                ?.first
                ?.let { return it }
        }

        val normCombined = normalizeHighlightMatchText(combined)
        if (normCombined.isNotBlank()) {
            courses
                .map { it to normalizeHighlightMatchText(it.name) }
                .filter { (_, norm) -> norm.length >= 2 && normCombined.contains(norm) }
                .maxByOrNull { (_, norm) -> norm.length }
                ?.first
                ?.let { return it }
        }

        // Fallback 1: reverse-lookup belonging course from cached course details / global homeworks by targetId or targetTitle
        val normTargetTitle = normalizeHighlightMatchText(targetTitleHint)
        if (targetIdHint.isNotBlank() || normTargetTitle.length >= 2) {
            if (targetTab == CourseDetailTab.EXAMS) {
                for ((courseKey, detail) in detailCache) {
                    val hit = detail.exams.any { exam ->
                        (targetIdHint.isNotBlank() && (exam.id == targetIdHint || exam.url.contains(targetIdHint))) ||
                            (normTargetTitle.length >= 2 && normalizeHighlightMatchText(exam.title).let { nt ->
                                nt.isNotBlank() && (nt == normTargetTitle || nt.contains(normTargetTitle) || normTargetTitle.contains(nt))
                            })
                    }
                    if (hit) {
                        courses.firstOrNull { it.key == courseKey }?.let { return it }
                    }
                }
            } else if (targetTab == CourseDetailTab.HOMEWORK) {
                homeworks.firstOrNull { hw ->
                    (targetIdHint.isNotBlank() && (hw.id == targetIdHint || hw.url.contains(targetIdHint))) ||
                        (normTargetTitle.length >= 2 && normalizeHighlightMatchText(hw.title).let { nt ->
                            nt.isNotBlank() && (nt == normTargetTitle || nt.contains(normTargetTitle) || normTargetTitle.contains(nt))
                        })
                }?.let { hw ->
                    courses.firstOrNull { c ->
                        (hw.courseId.isNotBlank() && c.courseId == hw.courseId) ||
                            (hw.courseName.isNotBlank() && normalizeHighlightMatchText(c.name) == normalizeHighlightMatchText(hw.courseName))
                    }?.let { return it }
                }
                for ((courseKey, detail) in detailCache) {
                    val hit = detail.homeworks.any { hw ->
                        (targetIdHint.isNotBlank() && (hw.id == targetIdHint || hw.url.contains(targetIdHint))) ||
                            (normTargetTitle.length >= 2 && normalizeHighlightMatchText(hw.title).let { nt ->
                                nt.isNotBlank() && (nt == normTargetTitle || nt.contains(normTargetTitle) || normTargetTitle.contains(nt))
                            })
                    }
                    if (hit) {
                        courses.firstOrNull { it.key == courseKey }?.let { return it }
                    }
                }
            }
        }

        // Fallback 2: if the account only has 1 enrolled course, unambiguously route exam/homework notices there
        if (courses.size == 1) {
            return courses.first()
        }

        return null
    }

    private fun trimTrailingNoticeFieldLabels(raw: String): String {
        return INBOX_TRAILING_FIELD_REGEX.replace(raw.trim(), "").trim()
    }

    private fun extractInboxTargetTitleHint(
        msg: StudyInboxMessage,
        title: String,
        body: String,
        matchedCourseName: String,
    ): String {
        if (msg.targetTitle.isNotBlank()) return trimTrailingNoticeFieldLabels(msg.targetTitle)

        val normCourse = normalizeHighlightMatchText(matchedCourseName)
        fun isValidTargetCandidate(raw: String): Boolean {
            val cleaned = trimTrailingNoticeFieldLabels(raw)
                .trim('《', '》', '“', '”', '"', '【', '】', '[', ']', '：', ':', '，', ',', '。', '.')
            val norm = normalizeHighlightMatchText(cleaned)
            if (norm.length < 2) return false
            if (normCourse.isNotBlank() && norm == normCourse) return false
            if (GENERIC_NOTICE_TITLES.any { normalizeHighlightMatchText(it) == norm }) return false
            return true
        }

        val combined = "$body\n$title"
        INBOX_TARGET_LABEL_REGEX.findAll(combined).forEach { m ->
            val cand = trimTrailingNoticeFieldLabels(m.groupValues.getOrNull(1).orEmpty())
            if (isValidTargetCandidate(cand)) return cand
        }
        INBOX_TARGET_PUBLISH_REGEX.findAll(combined).forEach { m ->
            val cand = trimTrailingNoticeFieldLabels(m.groupValues.getOrNull(1).orEmpty())
            if (isValidTargetCandidate(cand)) return cand
        }
        INBOX_QUOTED_REGEX.findAll(combined).forEach { m ->
            val cand = trimTrailingNoticeFieldLabels(m.groupValues.getOrNull(1).orEmpty())
            if (isValidTargetCandidate(cand)) return cand
        }
        if (isValidTargetCandidate(title)) {
            return title
        }
        return ""
    }

    fun openCourseFromInbox(target: InboxJumpTarget) {
        val ts = CourseOpenHistoryStore.recordOpened(appContext, target.course.key)
        openHistory = openHistory + (target.course.key to ts)
        val req = CourseItemHighlightRequest(
            requestId = ++highlightRequestSeq,
            courseKey = target.course.key,
            tab = target.tab,
            targetTitleHint = target.targetTitleHint,
            targetIdHint = target.targetIdHint,
            noticeTitle = target.noticeTitle,
            noticeContent = target.noticeContent,
        )
        pendingCourseHighlight = req
        activeCourseTab = target.tab
        route = StudyV2Route.CourseDetail(target.course)
        val existing = detailCache[target.course.key]
        if (existing == null) {
            loadCourseDetail(target.course, force = true)
        } else {
            val alreadyFound = when (target.tab) {
                CourseDetailTab.HOMEWORK -> findMatchingHomeworkIndex(existing.homeworks, req) >= 0
                CourseDetailTab.EXAMS -> findMatchingExamIndex(existing.exams, req) >= 0
                else -> true
            }
            if (!alreadyFound) {
                refreshCurrentCourseTab(target.course, target.tab, bypassCooldown = true)
            }
        }
    }

    fun openCourse(course: StudyCourse, initialTab: CourseDetailTab = CourseDetailTab.TASKS) {
        val ts = CourseOpenHistoryStore.recordOpened(appContext, course.key)
        openHistory = openHistory + (course.key to ts)
        pendingCourseHighlight = null
        activeCourseTab = initialTab
        route = StudyV2Route.CourseDetail(course)
        loadCourseDetail(course, force = detailCache[course.key] == null)
    }

    fun loadCourseDetail(course: StudyCourse, force: Boolean = false) {
        if (!force && (detailCache.containsKey(course.key) || courseDetailLoading)) return
        detailJob?.cancel()
        courseDetailLoading = true
        courseDetailError = null
        detailJob = scope.launch {
            val raw = PythonBackendManager.fetchStudyCourseDetailJson(
                courseId = course.courseId,
                classId = course.classId,
                cpi = course.cpi,
                courseName = course.name,
                courseUrl = course.courseUrl,
            )
            val obj = runCatching { JSONObject(raw) }.getOrNull()
            if (obj == null || !obj.optBoolean("ok", false)) {
                courseDetailError = obj?.optString("error", "课程详情加载失败") ?: "课程详情加载失败"
                courseDetailLoading = false
                courseTabRefreshing = false
                return@launch
            }
            val detail = CourseDetailData.fromJson(obj)
            if (obj.optBoolean("rateLimited", false)) {
                rateLimited = true
            }
            detailCache[course.key] = detail
            DebugLogExporter.recordAppEvent(
                "StudyV2",
                "courseDetail(${course.name}): tasks=${detail.tasks.size}, chapters=${detail.chapters.size}, " +
                    "progress=${detail.completedTasks}/${detail.totalTasks} (unfin=${detail.unfinishedTasks}), " +
                    "hw=${detail.homeworks.size}, exams=${detail.exams.size}, rateLimited=$rateLimited",
            )
            // Keep course list card progress synced too
            courses = courses.map { c ->
                if (c.key == course.key) {
                    c.copy(
                        completedTasks = detail.completedTasks,
                        unfinishedTasks = detail.unfinishedTasks,
                        totalTasks = detail.totalTasks,
                        progressLoaded = true,
                        firstUnfinishedChapterUrl = detail.firstUnfinishedChapterUrl,
                        firstUnfinishedChapterTitle = detail.firstUnfinishedChapterTitle,
                        firstChapterUrl = detail.firstChapterUrl,
                    )
                } else {
                    c
                }
            }
            persistCoursesSnapshot()
            startAllCourseTabsCooldown(course.key)
            courseDetailLoading = false
            courseTabRefreshing = false
        }
    }

    /** Pull-to-refresh ONLY the active tab inside CourseDetail without re-fetching other tabs. */
    fun refreshCurrentCourseTab(
        course: StudyCourse,
        tab: CourseDetailTab,
        bypassCooldown: Boolean = false,
    ) {
        if (!bypassCooldown && !isCourseTabPullRefreshEnabled(course.key, tab)) return
        if (bypassCooldown && (courseDetailLoading || courseTabRefreshing)) return
        val existing = detailCache[course.key]
        if (existing == null) {
            courseTabRefreshing = true
            loadCourseDetail(course, force = true)
            return
        }
        tabRefreshJob?.cancel()
        courseTabRefreshing = true
        courseDetailError = null
        val tabKey = when (tab) {
            CourseDetailTab.TASKS -> "tasks"
            CourseDetailTab.CHAPTERS -> "chapters"
            CourseDetailTab.HOMEWORK -> "homeworks"
            CourseDetailTab.EXAMS -> "exams"
        }
        tabRefreshJob = scope.launch {
            val raw = PythonBackendManager.fetchStudyCourseTabJson(
                courseId = course.courseId,
                classId = course.classId,
                cpi = course.cpi,
                tabKey = tabKey,
                courseName = course.name,
                courseUrl = course.courseUrl,
            )
            val obj = runCatching { JSONObject(raw) }.getOrNull()
            if (obj != null && obj.optBoolean("ok", false)) {
                if (obj.optBoolean("rateLimited", false)) {
                    rateLimited = true
                }
                val latest = detailCache[course.key] ?: existing
                val updated = when (tab) {
                    CourseDetailTab.TASKS -> {
                        val tasks = obj.optJSONArray("tasks").toList { CourseTaskActivity.fromJson(it) }
                        latest.copy(tasks = tasks)
                    }
                    CourseDetailTab.CHAPTERS -> {
                        val chapters = obj.optJSONArray("chapters").toList { CourseChapterNode.fromJson(it) }
                        val completed = obj.optInt("completedTasks", latest.completedTasks)
                        val unfinished = obj.optInt("unfinishedTasks", latest.unfinishedTasks)
                        val total = obj.optInt("totalTasks", latest.totalTasks)
                        val firstUnfinUrl = obj.optString("firstUnfinishedChapterUrl", latest.firstUnfinishedChapterUrl)
                        val firstUnfinTitle = obj.optString("firstUnfinishedChapterTitle", latest.firstUnfinishedChapterTitle)
                        val firstChapUrl = obj.optString("firstChapterUrl", latest.firstChapterUrl)
                        courses = courses.map { c ->
                            if (c.key == course.key) {
                                c.copy(
                                    completedTasks = completed,
                                    unfinishedTasks = unfinished,
                                    totalTasks = total,
                                    progressLoaded = true,
                                    firstUnfinishedChapterUrl = firstUnfinUrl,
                                    firstUnfinishedChapterTitle = firstUnfinTitle,
                                    firstChapterUrl = firstChapUrl,
                                )
                            } else {
                                c
                            }
                        }
                        persistCoursesSnapshot()
                        latest.copy(
                            completedTasks = completed,
                            unfinishedTasks = unfinished,
                            totalTasks = total,
                            firstUnfinishedChapterUrl = firstUnfinUrl,
                            firstUnfinishedChapterTitle = firstUnfinTitle,
                            firstChapterUrl = firstChapUrl,
                            chapters = chapters,
                        )
                    }
                    CourseDetailTab.HOMEWORK -> {
                        val works = obj.optJSONArray("homeworks").toList { StudyHomework.fromJson(it) }
                        val workListUrl = obj.optString("workListUrl", "").ifBlank { latest.workListUrl }
                        latest.copy(homeworks = works, workListUrl = workListUrl)
                    }
                    CourseDetailTab.EXAMS -> {
                        val exams = obj.optJSONArray("exams").toList { CourseExamItem.fromJson(it) }
                        val examListUrl = obj.optString("examListUrl", "").ifBlank { latest.examListUrl }
                        latest.copy(exams = exams, examListUrl = examListUrl)
                    }
                }
                detailCache[course.key] = updated
                startCourseTabCooldown(course.key, tab)
                DebugLogExporter.recordAppEvent(
                    "StudyV2",
                    "refreshCurrentCourseTab(${course.name}, tab=$tabKey) ok",
                )
            } else {
                DebugLogExporter.recordAppEvent(
                    "StudyV2",
                    "refreshCurrentCourseTab(${course.name}, tab=$tabKey) fail: ${obj?.optString("error", "parse_error")}",
                )
            }
            courseTabRefreshing = false
        }
    }

    fun cancelPendingNavigation() {
        pendingNavigationSeq++
        pendingNavigationTitle = null
        PythonBackendManager.chaoxingController?.cancelPendingNavigation()
    }

    fun openWebPage(
        title: String,
        url: String,
        subtitle: String = "",
        browserMode: ChaoxingBrowserMode = ChaoxingBrowserMode.DESKTOP,
        fromCourse: StudyCourse? = (route as? StudyV2Route.CourseDetail)?.course,
        isExam: Boolean = false,
        isHomework: Boolean = false,
        isChapter: Boolean = false,
    ) {
        if (url.isBlank()) return
        if (fromCourse != null) {
            val ts = CourseOpenHistoryStore.recordOpened(appContext, fromCourse.key)
            openHistory = openHistory + (fromCourse.key to ts)
        }
        // Exams and homeworks always default to MOBILE_PHONE mode
        val effectiveMode = if (isExam || isHomework) {
            ChaoxingBrowserMode.MOBILE_PHONE
        } else {
            browserMode
        }
        val target = StudyV2Route.WebPage(
            title = title,
            subtitle = subtitle,
            url = url,
            browserMode = effectiveMode,
            fromCourse = fromCourse,
            isExam = isExam,
            isHomework = isHomework,
            isChapter = isChapter,
        )
        DebugLogExporter.recordAppEvent(
            "StudyV2",
            "openWebPage title=$title mode=$effectiveMode isChapter=$isChapter isExam=$isExam isHomework=$isHomework url=$url",
        )
        val controller = PythonBackendManager.chaoxingController
        if (controller == null || route is StudyV2Route.WebPage) {
            pendingNavigationSeq++
            pendingNavigationTitle = null
            lastWebPage = target
            route = target
            controller?.navigateWithMode(url = url, mode = effectiveMode)
            return
        }
        // Stay on the native screen with a loading indicator until the target page finishes loading,
        // so the browser never flashes the previous homepage before rendering the target page.
        val reqSeq = ++pendingNavigationSeq
        pendingNavigationTitle = title.ifBlank { "页面" }
        controller.navigateWithMode(
            url = url,
            mode = effectiveMode,
            onPageReady = {
                if (reqSeq == pendingNavigationSeq) {
                    pendingNavigationTitle = null
                    lastWebPage = target
                    route = target
                }
            },
        )
    }

    /** Jumps directly to the top-most unfinished chapter node (resolving signed tokens first if missing). */
    fun openFirstUnfinishedChapter(course: StudyCourse) {
        val detail = detailCache[course.key]
        val candidateUrl = detail?.firstUnfinishedChapterUrl?.ifBlank { null }
            ?: course.firstUnfinishedChapterUrl.ifBlank { null }
            ?: detail?.firstChapterUrl?.ifBlank { null }
            ?: course.firstChapterUrl.ifBlank { null }
            ?: detail?.chapterListUrl?.ifBlank { null }
            ?: course.courseUrl
        val chapTitle = detail?.firstUnfinishedChapterTitle?.ifBlank { null }
            ?: course.firstUnfinishedChapterTitle.ifBlank { null }
            ?: "章节学习"

        // If we haven't resolved a signed studentstudy URL yet (either chapter progress hasn't loaded
        // or the lightweight progress scan omitted enc=), fetch the chapters tab first so Chaoxing
        // jumps directly to the top-most unfinished node without "enc校验失败".
        val needsResolve = !candidateUrl.contains("studentstudy") || !candidateUrl.contains("enc=")
        if (needsResolve) {
            val resolveSeq = ++pendingNavigationSeq
            pendingNavigationTitle = course.name.ifBlank { "章节学习" }
            scope.launch {
                val raw = PythonBackendManager.fetchStudyCourseTabJson(
                    courseId = course.courseId,
                    classId = course.classId,
                    cpi = course.cpi,
                    tabKey = "chapters",
                    courseName = course.name,
                    courseUrl = course.courseUrl,
                )
                if (resolveSeq != pendingNavigationSeq) return@launch
                val obj = runCatching { JSONObject(raw) }.getOrNull()
                val finalUrl = obj?.optString("firstUnfinishedChapterUrl", "")?.ifBlank { null }
                    ?: obj?.optString("firstChapterUrl", "")?.ifBlank { null }
                    ?: candidateUrl
                val finalTitle = obj?.optString("firstUnfinishedChapterTitle", "")?.ifBlank { null }
                    ?: chapTitle
                if (obj != null && obj.optBoolean("ok", false)) {
                    val prev = detailCache[course.key]
                    val chapters = obj.optJSONArray("chapters").toList { CourseChapterNode.fromJson(it) }
                    if (prev != null && chapters.isNotEmpty()) {
                        detailCache[course.key] = prev.copy(
                            completedTasks = obj.optInt("completedTasks", prev.completedTasks),
                            unfinishedTasks = obj.optInt("unfinishedTasks", prev.unfinishedTasks),
                            totalTasks = obj.optInt("totalTasks", prev.totalTasks),
                            firstUnfinishedChapterUrl = obj.optString("firstUnfinishedChapterUrl", prev.firstUnfinishedChapterUrl),
                            firstUnfinishedChapterTitle = obj.optString("firstUnfinishedChapterTitle", prev.firstUnfinishedChapterTitle),
                            firstChapterUrl = obj.optString("firstChapterUrl", prev.firstChapterUrl),
                            chapters = chapters,
                        )
                    }
                }
                openWebPage(
                    title = course.name,
                    subtitle = finalTitle,
                    url = finalUrl,
                    browserMode = ChaoxingBrowserMode.DESKTOP,
                    fromCourse = course,
                    isChapter = true,
                )
            }
            return
        }

        openWebPage(
            title = course.name,
            subtitle = chapTitle,
            url = candidateUrl,
            browserMode = ChaoxingBrowserMode.DESKTOP,
            fromCourse = course,
            isChapter = true,
        )
    }

    fun openLoginPage() {
        openWebPage(
            title = "登录学习通",
            subtitle = "登录成功后点击左上角返回即可自动抓取课程",
            url = "https://passport2.chaoxing.com/login?fid=&newversion=true&refer=https%3A%2F%2Fi.chaoxing.com",
            browserMode = ChaoxingBrowserMode.DESKTOP,
            fromCourse = null,
        )
    }

    fun resumeLastWebPage() {
        val prev = lastWebPage
        if (prev != null) {
            route = prev
        } else {
            openWebPage(
                title = "学习通网页",
                url = PythonBackendManager.currentUrl.value.ifBlank { "https://i.chaoxing.com" },
                fromCourse = null,
            )
        }
    }

    /**
     * Handles back navigation within Study V2.
     * Returns true if consumed internally, false if the host Activity should handle it.
     */
    fun navigateBack(): Boolean {
        if (pendingNavigationTitle != null) {
            cancelPendingNavigation()
            return true
        }
        return when (val r = route) {
            is StudyV2Route.WebPage -> {
                val parentCourse = r.fromCourse
                route = if (parentCourse != null) {
                    StudyV2Route.CourseDetail(parentCourse)
                } else {
                    StudyV2Route.Home
                }
                // Refresh course data if returning from login/account-switch or courses list is empty
                val returnedFromLogin = r.url.contains("passport2.chaoxing.com")
                if (returnedFromLogin) {
                    val liveUid = StudyCourseCacheStore.resolveCurrentChaoxingUid()
                    if (liveUid != cachedUid || !loggedIn || courses.isEmpty()) {
                        detailCache.clear()
                        courses = emptyList()
                        coursesLoadedOnce = false
                        cachedUid = ""
                        lastCoursesRefreshedAtMs = 0L
                        resetHomeworksAndInboxState()
                        ensureCoursesLoadedOnStartup()
                        when (homeSubTab) {
                            StudyHomeSubTab.HOMEWORK -> ensureHomeworksLoaded()
                            StudyHomeSubTab.INBOX -> ensureInboxLoaded()
                            StudyHomeSubTab.COURSES -> Unit
                        }
                    }
                } else if (!loggedIn || courses.isEmpty()) {
                    ensureCoursesLoadedOnStartup()
                }
                true
            }
            is StudyV2Route.CourseDetail -> {
                pendingCourseHighlight = null
                route = StudyV2Route.Home
                true
            }
            StudyV2Route.Home -> false
        }
    }

    fun returnHome() {
        cancelPendingNavigation()
        pendingCourseHighlight = null
        route = StudyV2Route.Home
    }

    private fun resetHomeworksAndInboxState() {
        auxiliaryCacheJob?.cancel()
        auxiliaryCacheJob = null
        auxiliaryHydratingUid = ""
        homeworksJob?.cancel()
        homeworksJob = null
        inboxJob?.cancel()
        inboxJob = null
        homeworksRequestSeq++
        inboxRequestSeq++
        homeworksLoading = false
        inboxLoading = false
        homeworks = emptyList()
        homeworksError = null
        homeworksLoadedOnce = false
        lastHomeworksRefreshedAtMs = 0L
        homeworksCacheUid = ""
        inboxMessages = emptyList()
        inboxError = null
        inboxLoadedOnce = false
        inboxWebUrl = DEFAULT_INBOX_WEB_URL
        lastInboxRefreshedAtMs = 0L
        inboxCacheUid = ""
    }

    fun prepareForAccountSwitch() {
        coursesJob?.cancel()
        progressJob?.cancel()
        detailJob?.cancel()
        tabRefreshJob?.cancel()
        coursesLoading = false
        progressLoading = false
        courseDetailLoading = false
        courseTabRefreshing = false
        pendingCourseHighlight = null
        clearAllRefreshCooldowns()
        detailCache.clear()
        courses = emptyList()
        coursesLoadedOnce = false
        cachedUid = ""
        lastCoursesRefreshedAtMs = 0L
        resetHomeworksAndInboxState()
        rateLimited = false
        lastWebPage = null
        accountSwitching = true
        // Stay on native Home route so switching/auto-login never flashes the raw browser UI
        route = StudyV2Route.Home
    }

    fun onAccountSwitchFailed() {
        accountSwitching = false
        loggedIn = false
        route = StudyV2Route.Home
    }

    fun onAccountSwitchCompleted() {
        prepareForAccountSwitch()
        accountSwitching = false
        homeSubTab = StudyHomeSubTab.COURSES
        route = StudyV2Route.Home
        DebugLogExporter.recordAppEvent("StudyV2", "accountSwitchCompleted -> loading courses on Home")
        ensureCoursesLoadedOnStartup()
    }

    companion object {
        private const val REFRESH_COOLDOWN_MS = 5_000L
        private const val AUTO_REFRESH_INTERVAL_MS = 30L * 60L * 1000L
        private const val HOMEWORK_INBOX_AUTO_REFRESH_INTERVAL_MS = 10L * 60L * 1000L
        private const val DEFAULT_INBOX_WEB_URL = "https://notice.chaoxing.com/pc/notice/myNotice"

        private val INBOX_COURSE_ID_REGEX = Regex("""courseId=(\d+)""", RegexOption.IGNORE_CASE)
        private val INBOX_CLASS_ID_REGEX = Regex("""(?:classId|clazzId)=(\d+)""", RegexOption.IGNORE_CASE)
        private val INBOX_TARGET_ID_REGEX = Regex("""(?:workId|examId|examRelationId|taskrefId|workAnswerId)=(\d+)""", RegexOption.IGNORE_CASE)
        private val INBOX_COURSE_LABEL_REGEX = Regex("""课程(?:名称)?[：:]\s*[《“"【\[]?([^》”"】\]\n，。,;；]{2,60})""")
        private val INBOX_TARGET_LABEL_REGEX = Regex("""(?:新)?(?:作业|考试|试卷)(?:名称|题目)?[：:]\s*[《“"【\[]?([^》”"】\]\n，。,;；]{2,60})""")
        private val INBOX_TARGET_PUBLISH_REGEX = Regex("""(?:发布了|布置了)(?:新)?(?:作业|考试|试卷)[：:\s]*[《“"【\[]?([^》”"】\]\n，。,;；]{2,60})""")
        private val INBOX_TRAILING_FIELD_REGEX = Regex("""\s+(?:课程(?:名称)?|考试(?:名称|时间|说明)?|试卷(?:名称|题目)?|作业(?:名称|题目)?|开始时间|结束时间|截止时间|答题时长|时间)[：:].*$""")
        private val INBOX_QUOTED_REGEX = Regex("""[《“"【]([^》”"】]{2,60})[》”"】]""")

        private val EXAM_BODY_KEYWORDS = listOf(
            "发布了考试", "发布考试", "新考试", "考试通知", "考试时间", "考试名称", "试卷名称",
            "参加考试", "补考", "重考", "考试即将", "考试已", "考试打回", "考试批阅",
            "请按时参加考试", "在线考试",
        )
        private val HOMEWORK_BODY_KEYWORDS = listOf(
            "发布了作业", "发布作业", "布置了作业", "新作业", "作业通知", "作业名称",
            "提交作业", "完成作业", "作业即将", "作业已", "作业被退回", "作业被打回",
            "作业打回", "批阅了你的作业", "作业批阅", "作业催交", "催交作业",
            "重做作业", "互评作业",
        )
        private val GENERIC_NOTICE_TITLES = setOf(
            "作业通知", "新作业通知", "作业提醒", "作业催交通知", "作业批阅通知", "作业打回通知",
            "考试通知", "新考试通知", "考试重考通知", "考试提醒", "考试发布通知", "考试批阅通知", "考试打回通知",
            "课程通知", "系统通知", "学习通通知", "作业", "考试",
        )
    }
}

private val HIGHLIGHT_NORM_STRIP_REGEX = Regex("""[\s《》【】\[\]()（）"'“”‘’「」『』·\-_：:,，。.;；!！?？/\\]+""")

internal fun normalizeHighlightMatchText(raw: String): String {
    if (raw.isBlank()) return ""
    return HIGHLIGHT_NORM_STRIP_REGEX.replace(raw.trim().lowercase(), "")
}

private fun bigramDiceSimilarity(a: String, b: String): Float {
    if (a.length < 2 || b.length < 2) return 0f
    val aCounts = HashMap<String, Int>(a.length)
    for (i in 0 until a.length - 1) {
        val bg = a.substring(i, i + 2)
        aCounts[bg] = (aCounts[bg] ?: 0) + 1
    }
    var intersection = 0
    for (i in 0 until b.length - 1) {
        val bg = b.substring(i, i + 2)
        val c = aCounts[bg] ?: 0
        if (c > 0) {
            intersection++
            aCounts[bg] = c - 1
        }
    }
    val total = (a.length - 1) + (b.length - 1)
    return if (total > 0) (2f * intersection) / total else 0f
}

private fun <T> findBestHighlightIndex(
    items: List<T>,
    idOf: (T) -> String,
    urlOf: (T) -> String,
    titleOf: (T) -> String,
    req: CourseItemHighlightRequest,
): Int {
    if (items.isEmpty()) return -1
    val targetId = req.targetIdHint.trim()
    val normHint = normalizeHighlightMatchText(req.targetTitleHint)
    val normNoticeTitle = normalizeHighlightMatchText(req.noticeTitle)
    val normNoticeContent = normalizeHighlightMatchText(req.noticeContent)

    var bestIdx = -1
    var bestScore = 0
    for (i in items.indices) {
        val item = items[i]
        val itemId = idOf(item).trim()
        val itemUrl = urlOf(item).trim()
        val normTitle = normalizeHighlightMatchText(titleOf(item))

        var score = 0
        if (targetId.isNotBlank()) {
            val urlMatchesId = itemUrl.contains("workId=$targetId", ignoreCase = true) ||
                itemUrl.contains("examId=$targetId", ignoreCase = true) ||
                itemUrl.contains("examRelationId=$targetId", ignoreCase = true) ||
                (targetId.length >= 5 && itemUrl.contains(targetId))
            if (itemId == targetId || urlMatchesId) {
                score = 1000
            }
        }
        if (score == 0 && normTitle.isNotBlank()) {
            if (normHint.isNotBlank() && normTitle == normHint) {
                score = 900
            } else if (normTitle.length >= 2 && (normNoticeContent.contains(normTitle) || normNoticeTitle.contains(normTitle))) {
                score = 500 + normTitle.length.coerceAtMost(200)
                if (normHint.isNotBlank() && (normHint.contains(normTitle) || normTitle.contains(normHint))) {
                    score += 150
                }
            } else if (normHint.length >= 2 && (normTitle.contains(normHint) || normHint.contains(normTitle))) {
                score = 400 + minOf(normTitle.length, normHint.length).coerceAtMost(150)
            } else if (normHint.length >= 3 && normTitle.length >= 3) {
                val sim = bigramDiceSimilarity(normTitle, normHint)
                if (sim >= 0.5f) {
                    score = (sim * 300f).toInt()
                }
            }
        }
        if (score > bestScore) {
            bestScore = score
            bestIdx = i
        }
    }
    return bestIdx
}

internal fun findMatchingHomeworkIndex(
    homeworks: List<StudyHomework>,
    req: CourseItemHighlightRequest,
): Int = findBestHighlightIndex(
    items = homeworks,
    idOf = { it.id },
    urlOf = { it.url },
    titleOf = { it.title },
    req = req,
)

internal fun findMatchingExamIndex(
    exams: List<CourseExamItem>,
    req: CourseItemHighlightRequest,
): Int = findBestHighlightIndex(
    items = exams,
    idOf = { it.id },
    urlOf = { it.url },
    titleOf = { it.title },
    req = req,
)

@Composable
fun rememberStudyV2StateHolder(): StudyV2StateHolder {
    val context = LocalContext.current.applicationContext
    val scope = rememberCoroutineScope()
    return remember(context) { StudyV2StateHolder(context, scope) }
}
