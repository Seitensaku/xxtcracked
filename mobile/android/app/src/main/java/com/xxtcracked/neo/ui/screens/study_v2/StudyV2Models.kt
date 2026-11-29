package com.xxtcracked.neo.ui.screens.study_v2

import androidx.compose.runtime.Immutable
import com.xxtcracked.neo.webview.ChaoxingBrowserMode
import org.json.JSONArray
import org.json.JSONObject

enum class StudyHomeSubTab(val label: String) {
    COURSES("课程"),
    HOMEWORK("作业"),
    INBOX("收件箱"),
}

enum class CourseSortMode(val label: String) {
    RECENT_OPEN("最近打开"),
    LEAST_PROGRESS("进度最少"),
    NAME_AZ("名称 A-Z"),
}

enum class HomeworkFilter(val label: String, val statusGroup: Int?) {
    ALL("全部", null),
    UNFINISHED("未完成", 0),
    PENDING_REVIEW("待批阅", 2),
    COMPLETED("已完成", 3),
}

enum class CourseDetailTab(val label: String) {
    TASKS("任务"),
    CHAPTERS("章节"),
    HOMEWORK("作业"),
    EXAMS("考试"),
}

@Immutable
data class StudyCourse(
    val courseId: String,
    val classId: String,
    val cpi: String,
    val name: String,
    val teacher: String,
    val school: String,
    val className: String,
    val coverUrl: String,
    val courseUrl: String,
    val completedTasks: Int = 0,
    val unfinishedTasks: Int = 0,
    val totalTasks: Int = 0,
    val progressLoaded: Boolean = false,
    val firstUnfinishedChapterUrl: String = "",
    val firstUnfinishedChapterTitle: String = "",
    val firstChapterUrl: String = "",
) {
    val key: String = "${courseId}_${classId}"

    val metaText: String = when {
        school.isNotBlank() && className.isNotBlank() -> "$school · $className"
        school.isNotBlank() -> school
        else -> className
    }

    val progressFraction: Float
        get() = when {
            totalTasks <= 0 -> 1f
            else -> (completedTasks.toFloat() / totalTasks.toFloat()).coerceIn(0f, 1f)
        }

    fun toProgressRequestJson(): JSONObject = JSONObject().apply {
        put("courseId", courseId)
        put("classId", classId)
        put("cpi", cpi)
        put("courseUrl", courseUrl)
        put("name", name)
    }

    fun toCacheJson(): JSONObject = JSONObject().apply {
        put("courseId", courseId)
        put("classId", classId)
        put("cpi", cpi)
        put("name", name)
        put("teacher", teacher)
        put("school", school)
        put("className", className)
        put("coverUrl", coverUrl)
        put("courseUrl", courseUrl)
        put("completedTasks", completedTasks)
        put("unfinishedTasks", unfinishedTasks)
        put("totalTasks", totalTasks)
        put("progressLoaded", progressLoaded)
        put("firstUnfinishedChapterUrl", firstUnfinishedChapterUrl)
        put("firstUnfinishedChapterTitle", firstUnfinishedChapterTitle)
        put("firstChapterUrl", firstChapterUrl)
    }

    companion object {
        fun fromJson(obj: JSONObject): StudyCourse = StudyCourse(
            courseId = obj.optString("courseId", ""),
            classId = obj.optString("classId", ""),
            cpi = obj.optString("cpi", ""),
            name = obj.optString("name", "未命名课程").ifBlank { "未命名课程" },
            teacher = obj.optString("teacher", ""),
            school = obj.optString("school", ""),
            className = obj.optString("className", ""),
            coverUrl = obj.optString("coverUrl", ""),
            courseUrl = obj.optString("courseUrl", ""),
            completedTasks = obj.optInt("completedTasks", 0),
            unfinishedTasks = obj.optInt("unfinishedTasks", 0),
            totalTasks = obj.optInt("totalTasks", 0),
            progressLoaded = obj.optBoolean("progressLoaded", false),
            firstUnfinishedChapterUrl = obj.optString("firstUnfinishedChapterUrl", ""),
            firstUnfinishedChapterTitle = obj.optString("firstUnfinishedChapterTitle", ""),
            firstChapterUrl = obj.optString("firstChapterUrl", ""),
        )
    }
}

@Immutable
data class StudyHomework(
    val id: String,
    val title: String,
    val courseName: String,
    val courseId: String,
    val classId: String,
    /** 0=未完成, 1=打回, 2=待批阅, 3=已完成 */
    val statusGroup: Int,
    val statusLabel: String,
    val remainingText: String,
    val remainingSeconds: Long,
    val score: String,
    val url: String,
) {
    val isUrgent: Boolean = statusGroup in 0..1 && remainingSeconds < 86400L * 2

    fun toCacheJson(): JSONObject = JSONObject().apply {
        put("id", id)
        put("title", title)
        put("courseName", courseName)
        put("courseId", courseId)
        put("classId", classId)
        put("statusGroup", statusGroup)
        put("statusLabel", statusLabel)
        put("remainingText", remainingText)
        put("remainingSeconds", remainingSeconds)
        put("score", score)
        put("url", url)
    }

    companion object {
        fun fromJson(obj: JSONObject): StudyHomework = StudyHomework(
            id = obj.optString("id", obj.optString("url", "")),
            title = obj.optString("title", "未命名作业"),
            courseName = obj.optString("courseName", ""),
            courseId = obj.optString("courseId", ""),
            classId = obj.optString("classId", ""),
            statusGroup = obj.optInt("statusGroup", 0),
            statusLabel = obj.optString("statusLabel", "未完成"),
            remainingText = obj.optString("remainingText", ""),
            remainingSeconds = obj.optLong("remainingSeconds", 1_000_000_000_000L),
            score = obj.optString("score", ""),
            url = obj.optString("url", ""),
        )
    }
}

@Immutable
data class StudyInboxMessage(
    val id: String,
    val title: String,
    val sender: String,
    val courseName: String,
    val summary: String,
    val content: String,
    val timeText: String,
    val timestamp: Long,
    val unread: Boolean,
    val url: String,
    val courseId: String = "",
    val classId: String = "",
    val targetId: String = "",
    val targetTitle: String = "",
) {
    val senderMeta: String = if (courseName.isNotBlank()) "$sender · $courseName" else sender

    val detailMeta: String = buildString {
        append(sender)
        if (courseName.isNotBlank()) append(" · $courseName")
        if (timeText.isNotBlank()) append(" · $timeText")
    }

    fun toCacheJson(): JSONObject = JSONObject().apply {
        put("id", id)
        put("title", title)
        put("sender", sender)
        put("courseName", courseName)
        put("summary", summary)
        put("content", content)
        put("timeText", timeText)
        put("timestamp", timestamp)
        put("unread", unread)
        put("url", url)
        put("courseId", courseId)
        put("classId", classId)
        put("targetId", targetId)
        put("targetTitle", targetTitle)
    }

    companion object {
        fun fromJson(obj: JSONObject): StudyInboxMessage = StudyInboxMessage(
            id = obj.optString("id", ""),
            title = obj.optString("title", "系统通知"),
            sender = obj.optString("sender", "学习通"),
            courseName = obj.optString("courseName", ""),
            summary = obj.optString("summary", ""),
            content = obj.optString("content", ""),
            timeText = obj.optString("timeText", ""),
            timestamp = obj.optLong("timestamp", 0L),
            unread = obj.optBoolean("unread", false),
            url = obj.optString("url", ""),
            courseId = obj.optString("courseId", ""),
            classId = obj.optString("classId", ""),
            targetId = obj.optString("targetId", ""),
            targetTitle = obj.optString("targetTitle", ""),
        )
    }
}

@Immutable
data class InboxJumpTarget(
    val course: StudyCourse,
    val tab: CourseDetailTab,
    val targetTitleHint: String,
    val targetIdHint: String = "",
    val noticeTitle: String = "",
    val noticeContent: String = "",
)

@Immutable
data class CourseItemHighlightRequest(
    val requestId: Long,
    val courseKey: String,
    val tab: CourseDetailTab,
    val targetTitleHint: String,
    val targetIdHint: String = "",
    val noticeTitle: String = "",
    val noticeContent: String = "",
)

@Immutable
data class CourseTaskActivity(
    val id: String,
    val title: String,
    val typeLabel: String,
    val activeType: Int,
    val ongoing: Boolean,
    val statusLabel: String,
    val subtitle: String,
    val timeText: String,
    val startTime: Long,
    val url: String,
) {
    val isSignActivity: Boolean
        get() = activeType == 2 || typeLabel.contains("签到")

    companion object {
        fun fromJson(obj: JSONObject): CourseTaskActivity = CourseTaskActivity(
            id = obj.optString("id", ""),
            title = obj.optString("title", "课堂任务"),
            typeLabel = obj.optString("typeLabel", "活动"),
            activeType = obj.optInt("activeType", 0),
            ongoing = obj.optBoolean("ongoing", false),
            statusLabel = obj.optString("statusLabel", ""),
            subtitle = obj.optString("subtitle", ""),
            timeText = obj.optString("timeText", ""),
            startTime = obj.optLong("startTime", 0L),
            url = obj.optString("url", ""),
        )
    }
}

@Immutable
data class CourseChapterNode(
    val chapterId: String,
    val label: String,
    val title: String,
    val layer: Int,
    val unfinishedCount: Int,
    val completed: Boolean,
    val studyUrl: String,
) {
    val displayTitle: String = when {
        label.isNotBlank() && title.isNotBlank() -> "$label $title"
        label.isNotBlank() -> label
        else -> title
    }
    companion object {
        fun fromJson(obj: JSONObject): CourseChapterNode = CourseChapterNode(
            chapterId = obj.optString("chapterId", ""),
            label = obj.optString("label", ""),
            title = obj.optString("title", ""),
            layer = obj.optInt("layer", 1),
            unfinishedCount = obj.optInt("unfinishedCount", 0),
            completed = obj.optBoolean("completed", false),
            studyUrl = obj.optString("studyUrl", ""),
        )
    }
}

@Immutable
data class CourseExamItem(
    val id: String,
    val title: String,
    val statusLabel: String,
    val timeText: String,
    val score: String,
    val mobileHint: Boolean,
    val url: String,
) {
    companion object {
        fun fromJson(obj: JSONObject): CourseExamItem = CourseExamItem(
            id = obj.optString("id", ""),
            title = obj.optString("title", "课程考试"),
            statusLabel = obj.optString("statusLabel", "可参加"),
            timeText = obj.optString("timeText", ""),
            score = obj.optString("score", ""),
            mobileHint = obj.optBoolean("mobileHint", false),
            url = obj.optString("url", ""),
        )
    }
}

@Immutable
data class CourseExtraLink(
    val key: String,
    val label: String,
    val url: String,
)

@Immutable
data class CourseDetailData(
    val courseId: String,
    val classId: String,
    val cpi: String,
    val completedTasks: Int,
    val unfinishedTasks: Int,
    val totalTasks: Int,
    val firstUnfinishedChapterUrl: String,
    val firstUnfinishedChapterTitle: String,
    val firstChapterUrl: String,
    val chapters: List<CourseChapterNode>,
    val tasks: List<CourseTaskActivity>,
    val homeworks: List<StudyHomework>,
    val exams: List<CourseExamItem>,
    val examListUrl: String,
    val workListUrl: String,
    val chapterListUrl: String,
    val extraLinks: List<CourseExtraLink>,
) {
    companion object {
        fun fromJson(obj: JSONObject): CourseDetailData {
            val chapters = obj.optJSONArray("chapters").toList { CourseChapterNode.fromJson(it) }
            val tasks = obj.optJSONArray("tasks").toList { CourseTaskActivity.fromJson(it) }
            val homeworks = obj.optJSONArray("homeworks").toList { StudyHomework.fromJson(it) }
            val exams = obj.optJSONArray("exams").toList { CourseExamItem.fromJson(it) }
            val extraLinks = obj.optJSONArray("extraLinks").toList {
                CourseExtraLink(
                    key = it.optString("key", ""),
                    label = it.optString("label", ""),
                    url = it.optString("url", ""),
                )
            }
            return CourseDetailData(
                courseId = obj.optString("courseId", ""),
                classId = obj.optString("classId", ""),
                cpi = obj.optString("cpi", ""),
                completedTasks = obj.optInt("completedTasks", 0),
                unfinishedTasks = obj.optInt("unfinishedTasks", 0),
                totalTasks = obj.optInt("totalTasks", 0),
                firstUnfinishedChapterUrl = obj.optString("firstUnfinishedChapterUrl", ""),
                firstUnfinishedChapterTitle = obj.optString("firstUnfinishedChapterTitle", ""),
                firstChapterUrl = obj.optString("firstChapterUrl", ""),
                chapters = chapters,
                tasks = tasks,
                homeworks = homeworks,
                exams = exams,
                examListUrl = obj.optString("examListUrl", ""),
                workListUrl = obj.optString("workListUrl", ""),
                chapterListUrl = obj.optString("chapterListUrl", ""),
                extraLinks = extraLinks,
            )
        }
    }
}

@Immutable
sealed class StudyV2Route {
    @Immutable
    data object Home : StudyV2Route()
    @Immutable
    data class CourseDetail(val course: StudyCourse) : StudyV2Route()
    @Immutable
    data class WebPage(
        val title: String,
        val subtitle: String = "",
        val url: String,
        val browserMode: ChaoxingBrowserMode = ChaoxingBrowserMode.DESKTOP,
        val fromCourse: StudyCourse? = null,
        val isExam: Boolean = false,
        val isHomework: Boolean = false,
        val isChapter: Boolean = false,
    ) : StudyV2Route()
}

internal fun <T> JSONArray?.toList(mapper: (JSONObject) -> T): List<T> {
    if (this == null) return emptyList()
    val out = ArrayList<T>(length())
    for (i in 0 until length()) {
        val item = optJSONObject(i) ?: continue
        out.add(mapper(item))
    }
    return out
}
