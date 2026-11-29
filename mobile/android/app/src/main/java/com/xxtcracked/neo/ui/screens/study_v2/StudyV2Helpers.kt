package com.xxtcracked.neo.ui.screens.study_v2

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.icu.text.Transliterator
import android.os.Build
import android.util.LruCache
import android.webkit.CookieManager
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import com.xxtcracked.neo.webview.ChaoxingWebViewController
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.text.Collator
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap

/**
 * Persists per-course last-opened timestamps for the "最近打开时间" sort mode.
 */
object CourseOpenHistoryStore {
    private const val PREFS_NAME = "study_v2_course_history"

    fun recordOpened(context: Context, courseKey: String): Long {
        val now = System.currentTimeMillis()
        context.applicationContext
            .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putLong(courseKey, now)
            .apply()
        return now
    }

    fun loadAll(context: Context): Map<String, Long> {
        val all = context.applicationContext
            .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .all
        val out = HashMap<String, Long>(all.size)
        for ((k, v) in all) {
            if (v is Long) out[k] = v
        }
        return out
    }
}

data class CachedCourseSnapshot(
    val uid: String,
    val lastRefreshedAtMs: Long,
    val courses: List<StudyCourse>,
)

/**
 * Persists per-account course list + task-point progress snapshots locally so cold starts
 * can display the last known progress immediately without re-scraping 30+ courses within 30 minutes.
 */
object StudyCourseCacheStore {
    private const val PREFS_NAME = "study_v2_course_cache"
    private const val KEY_PREFIX = "snapshot_v1_"

    fun resolveCurrentChaoxingUid(): String {
        val cm = runCatching { CookieManager.getInstance() }.getOrNull() ?: return ""
        val urls = listOf(
            "https://chaoxing.com/",
            "https://i.chaoxing.com/",
            "https://mooc2-ans.chaoxing.com/",
            "https://mooc1-api.chaoxing.com/",
        )
        var uid = ""
        var hasSession = false
        for (u in urls) {
            val raw = runCatching { cm.getCookie(u) }.getOrNull().orEmpty()
            if (raw.isBlank()) continue
            for (part in raw.split(';')) {
                val idx = part.indexOf('=')
                if (idx <= 0) continue
                val name = part.substring(0, idx).trim()
                val value = part.substring(idx + 1).trim()
                if (value.isEmpty()) continue
                if (uid.isEmpty() && (name == "_uid" || name == "UID")) {
                    uid = value
                }
                if (name == "vc3" || name == "uf" || name == "_d") {
                    hasSession = true
                }
            }
        }
        return if (uid.isNotEmpty() && hasSession) uid else ""
    }

    fun load(context: Context, uid: String): CachedCourseSnapshot? {
        if (uid.isBlank()) return null
        val raw = context.applicationContext
            .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getString("$KEY_PREFIX$uid", null)
            ?.trim()
            .orEmpty()
        if (raw.isBlank()) return null
        return runCatching {
            val root = JSONObject(raw)
            val ts = root.optLong("lastRefreshedAtMs", 0L)
            val list = root.optJSONArray("courses").toList { StudyCourse.fromJson(it) }
            if (list.isEmpty()) null else CachedCourseSnapshot(uid = uid, lastRefreshedAtMs = ts, courses = list)
        }.getOrNull()
    }

    fun save(
        context: Context,
        uid: String,
        courses: List<StudyCourse>,
        lastRefreshedAtMs: Long,
    ) {
        if (uid.isBlank() || courses.isEmpty()) return
        runCatching {
            val arr = JSONArray()
            courses.forEach { arr.put(it.toCacheJson()) }
            val root = JSONObject().apply {
                put("lastRefreshedAtMs", lastRefreshedAtMs)
                put("courses", arr)
            }
            context.applicationContext
                .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .edit()
                .putString("$KEY_PREFIX$uid", root.toString())
                .apply()
        }
    }
}

data class CachedHomeworkSnapshot(
    val uid: String,
    val lastRefreshedAtMs: Long,
    val homeworks: List<StudyHomework>,
)

/**
 * Persists per-account global homework snapshots locally so cold starts can immediately display
 * cached homeworks and the top red unread/todo badge, auto-refreshing only after 10 minutes.
 */
object StudyHomeworkCacheStore {
    private const val PREFS_NAME = "study_v2_homework_cache"
    private const val KEY_PREFIX = "snapshot_v1_"

    fun load(context: Context, uid: String): CachedHomeworkSnapshot? {
        if (uid.isBlank()) return null
        val raw = context.applicationContext
            .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getString("$KEY_PREFIX$uid", null)
            ?.trim()
            .orEmpty()
        if (raw.isBlank()) return null
        return runCatching {
            val root = JSONObject(raw)
            val ts = root.optLong("lastRefreshedAtMs", 0L)
            if (ts <= 0L) return@runCatching null
            val list = root.optJSONArray("homeworks").toList { StudyHomework.fromJson(it) }
            CachedHomeworkSnapshot(uid = uid, lastRefreshedAtMs = ts, homeworks = list)
        }.getOrNull()
    }

    fun save(
        context: Context,
        uid: String,
        homeworks: List<StudyHomework>,
        lastRefreshedAtMs: Long,
    ) {
        if (uid.isBlank() || lastRefreshedAtMs <= 0L) return
        runCatching {
            val arr = JSONArray()
            homeworks.forEach { arr.put(it.toCacheJson()) }
            val root = JSONObject().apply {
                put("lastRefreshedAtMs", lastRefreshedAtMs)
                put("homeworks", arr)
            }
            context.applicationContext
                .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .edit()
                .putString("$KEY_PREFIX$uid", root.toString())
                .apply()
        }
    }
}

data class CachedInboxSnapshot(
    val uid: String,
    val lastRefreshedAtMs: Long,
    val webUrl: String,
    val messages: List<StudyInboxMessage>,
)

/**
 * Persists per-account inbox snapshots locally so cold starts can immediately display
 * cached inbox notifications and unread badge, auto-refreshing only after 10 minutes.
 */
object StudyInboxCacheStore {
    private const val PREFS_NAME = "study_v2_inbox_cache"
    private const val KEY_PREFIX = "snapshot_v1_"

    fun load(context: Context, uid: String): CachedInboxSnapshot? {
        if (uid.isBlank()) return null
        val raw = context.applicationContext
            .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getString("$KEY_PREFIX$uid", null)
            ?.trim()
            .orEmpty()
        if (raw.isBlank()) return null
        return runCatching {
            val root = JSONObject(raw)
            val ts = root.optLong("lastRefreshedAtMs", 0L)
            if (ts <= 0L) return@runCatching null
            val webUrl = root.optString("webUrl", "")
            val list = root.optJSONArray("messages").toList { StudyInboxMessage.fromJson(it) }
            CachedInboxSnapshot(uid = uid, lastRefreshedAtMs = ts, webUrl = webUrl, messages = list)
        }.getOrNull()
    }

    fun save(
        context: Context,
        uid: String,
        messages: List<StudyInboxMessage>,
        webUrl: String,
        lastRefreshedAtMs: Long,
    ) {
        if (uid.isBlank() || lastRefreshedAtMs <= 0L) return
        runCatching {
            val arr = JSONArray()
            messages.forEach { arr.put(it.toCacheJson()) }
            val root = JSONObject().apply {
                put("lastRefreshedAtMs", lastRefreshedAtMs)
                put("webUrl", webUrl)
                put("messages", arr)
            }
            context.applicationContext
                .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .edit()
                .putString("$KEY_PREFIX$uid", root.toString())
                .apply()
        }
    }
}

/**
 * Accurate Chinese Pinyin + English A-Z sorting helper with zero third-party dependencies.
 * Uses Android ICU Transliterator("Han-Latin; Latin-ASCII") on API 29+ (target is API 36/37)
 * and falls back cleanly to Locale.CHINA Collator on API 26-28.
 */
object PinyinSortHelper {
    private val chinaCollator: Collator by lazy { Collator.getInstance(Locale.CHINA) }
    private val nonAlnumRegex = Regex("[^A-Za-z0-9]")
    private val sortKeyCache = ConcurrentHashMap<String, String>()

    private val transliterator: Transliterator? by lazy {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            runCatching { Transliterator.getInstance("Han-Latin; Latin-ASCII") }.getOrNull()
        } else {
            null
        }
    }

    fun sortKey(text: String): String {
        val trimmed = text.trim()
        if (trimmed.isEmpty()) return ""
        sortKeyCache[trimmed]?.let { return it }
        val tr = transliterator
        val computed = if (tr != null) {
            val latin = runCatching { tr.transliterate(trimmed) }.getOrDefault(trimmed)
            nonAlnumRegex.replace(latin, "").uppercase(Locale.US)
        } else {
            trimmed.uppercase(Locale.CHINA)
        }
        if (sortKeyCache.size < 512) {
            sortKeyCache[trimmed] = computed
        }
        return computed
    }

    fun warmUp(names: Collection<String>) {
        // Initialize ICU transliterator and populate sortKeyCache off the UI thread
        transliterator
        for (name in names) {
            if (name.isNotBlank()) {
                sortKey(name)
            }
        }
    }

    fun compareNames(a: String, b: String): Int {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q && transliterator != null) {
            val ka = sortKey(a)
            val kb = sortKey(b)
            val cmp = ka.compareTo(kb)
            if (cmp != 0) return cmp
        }
        return chinaCollator.compare(a, b)
    }

    fun matchesQuery(course: StudyCourse, query: String): Boolean {
        val q = query.trim().lowercase(Locale.getDefault())
        if (q.isEmpty()) return true
        if (course.name.lowercase(Locale.getDefault()).contains(q)) return true
        if (course.teacher.lowercase(Locale.getDefault()).contains(q)) return true
        if (course.school.lowercase(Locale.getDefault()).contains(q)) return true
        if (course.className.lowercase(Locale.getDefault()).contains(q)) return true
        val pinyin = sortKey(course.name).lowercase(Locale.US)
        return pinyin.contains(q.replace(" ", ""))
    }
}

/**
 * Lightweight Chaoxing course cover loader with memory + disk cache and Referer/Cookie headers.
 * Zero extra Gradle dependencies required.
 */
object ChaoxingImageCache {
    private val memCache = object : LruCache<String, ImageBitmap>(96) {}

    fun peekMemory(rawUrl: String): ImageBitmap? {
        val url = rawUrl.trim()
        if (url.isEmpty()) return null
        return memCache.get(url)
    }

    private fun md5Hex(input: String): String {
        val md = MessageDigest.getInstance("MD5")
        return md.digest(input.toByteArray()).joinToString("") { "%02x".format(it) }
    }

    suspend fun load(context: Context, rawUrl: String): ImageBitmap? {
        val url = rawUrl.trim()
        if (url.isBlank()) return null
        memCache.get(url)?.let { return it }

        return withContext(Dispatchers.IO) {
            memCache.get(url)?.let { return@withContext it }
            val cacheDir = File(context.cacheDir, "study_v2_covers").apply { mkdirs() }
            val diskFile = File(cacheDir, "${md5Hex(url)}.img")

            val bytes: ByteArray? = if (diskFile.isFile && diskFile.length() > 128) {
                runCatching { diskFile.readBytes() }.getOrNull()
            } else {
                downloadBytes(context, url)?.also { downloaded ->
                    runCatching { diskFile.writeBytes(downloaded) }
                }
            }

            if (bytes == null || bytes.isEmpty()) return@withContext null
            val bmp = runCatching {
                val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
                val maxDim = maxOf(opts.outWidth, opts.outHeight)
                var sample = 1
                while (maxDim > 0 && maxDim / (sample * 2) >= 240) {
                    sample *= 2
                }
                BitmapFactory.decodeByteArray(
                    bytes,
                    0,
                    bytes.size,
                    BitmapFactory.Options().apply {
                        inSampleSize = sample
                        inPreferredConfig = Bitmap.Config.RGB_565
                    },
                )?.asImageBitmap()
            }.getOrNull()

            if (bmp != null) {
                memCache.put(url, bmp)
            }
            bmp
        }
    }

    private fun downloadBytes(context: Context, urlStr: String): ByteArray? {
        return runCatching {
            val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
                connectTimeout = 8000
                readTimeout = 8000
                instanceFollowRedirects = true
                setRequestProperty("Referer", "https://mooc2-ans.chaoxing.com/")
                setRequestProperty(
                    "User-Agent",
                    ChaoxingWebViewController.buildRealAndroidWebViewUa(context),
                )
                val ck = runCatching { CookieManager.getInstance().getCookie(urlStr) }.getOrNull()
                if (!ck.isNullOrBlank()) {
                    setRequestProperty("Cookie", ck)
                }
            }
            try {
                if (conn.responseCode in 200..299) {
                    conn.inputStream.use { it.readBytes() }
                } else {
                    null
                }
            } finally {
                conn.disconnect()
            }
        }.getOrNull()
    }
}

@Composable
fun CourseCoverThumbnail(
    coverUrl: String,
    courseTitle: String,
    modifier: Modifier = Modifier,
) {
    val context = LocalContext.current
    val initialBitmap = remember(coverUrl) { ChaoxingImageCache.peekMemory(coverUrl) }
    var bitmap by remember(coverUrl) { mutableStateOf(initialBitmap) }

    LaunchedEffect(coverUrl) {
        if (bitmap == null && coverUrl.isNotBlank()) {
            bitmap = ChaoxingImageCache.load(context, coverUrl)
        }
    }

    val bmp = bitmap
    if (bmp != null) {
        Image(
            bitmap = bmp,
            contentDescription = courseTitle,
            contentScale = ContentScale.Crop,
            modifier = modifier,
        )
    } else {
        val fallbackBrush = remember(courseTitle) {
            val hash = courseTitle.hashCode().let { if (it < 0) -it else it }
            val palette = when (hash % 5) {
                0 -> listOf(Color(0xFF3F6CD8), Color(0xFF6B8FF7))
                1 -> listOf(Color(0xFF0E8A78), Color(0xFF42B5A4))
                2 -> listOf(Color(0xFF7B52C7), Color(0xFFA782EC))
                3 -> listOf(Color(0xFFC86432), Color(0xFFEB905D))
                else -> listOf(Color(0xFF2D6E9E), Color(0xFF5FA2D4))
            }
            Brush.linearGradient(palette)
        }
        Box(
            modifier = modifier.background(fallbackBrush),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                imageVector = Icons.AutoMirrored.Rounded.MenuBook,
                contentDescription = null,
                tint = Color.White.copy(alpha = 0.85f),
            )
        }
    }
}
