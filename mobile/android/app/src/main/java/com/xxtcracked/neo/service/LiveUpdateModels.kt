package com.xxtcracked.neo.service

import org.json.JSONObject

/**
 * Structured real-time telemetry state streamed from ``mobile/android_bridge.py``
 * and rendered in both Android 16/17 Live Updates notifications and the in-app banner.
 */
data class LiveUpdateState(
    val running: Boolean = false,
    val paused: Boolean = false,
    val kind: String = "",
    val mode: String = "other",
    val stage: String = "",
    val title: String = "超星学习通【破解版】",
    val subtitle: String = "本地后端已就绪",
    val shortCriticalText: String = "待命中",
    val progress: Int = 0,
    val indeterminate: Boolean = false,
    val segmentIndex: Int = 0,
    val chapterTitle: String = "",
    val completedTasks: Int = 0,
    val elapsedSec: Int = 0,
    val needsAttention: Boolean = false,
    val lastLog: String = "",
) {
    companion object {
        fun fromJson(raw: String): LiveUpdateState {
            return runCatching {
                val obj = JSONObject(raw)
                LiveUpdateState(
                    running = obj.optBoolean("running", false),
                    paused = obj.optBoolean("paused", false),
                    kind = obj.optString("kind", ""),
                    mode = obj.optString("mode", "other"),
                    stage = obj.optString("stage", ""),
                    title = obj.optString("title", "超星学习通【破解版】").ifBlank { "超星学习通【破解版】" },
                    subtitle = obj.optString("subtitle", ""),
                    shortCriticalText = obj.optString("short_critical_text", "运行中").take(7),
                    progress = obj.optInt("progress", 0).coerceIn(0, 100),
                    indeterminate = obj.optBoolean("indeterminate", false),
                    segmentIndex = obj.optInt("segment_index", 0).coerceIn(0, 2),
                    chapterTitle = obj.optString("chapter_title", ""),
                    completedTasks = obj.optInt("completed_tasks", 0),
                    elapsedSec = obj.optInt("elapsed_sec", 0),
                    needsAttention = obj.optBoolean("needs_attention", false),
                    lastLog = obj.optString("last_log", ""),
                )
            }.getOrDefault(LiveUpdateState())
        }
    }
}
