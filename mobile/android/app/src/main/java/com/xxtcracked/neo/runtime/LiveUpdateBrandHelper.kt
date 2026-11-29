package com.xxtcracked.neo.runtime

import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.app.NotificationManagerCompat
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONObject

data class BrandLiveUpdateInfo(
    val brandKey: String,
    val brandLabel: String,
    val featureName: String,
    val guideMessage: String,
)

/**
 * Brand-aware detection and settings deep-link helper for Android 16 Live Updates
 * and OEM status-bar live islands (Xiaomi HyperOS / vivo OriginOS / OPPO ColorOS / Samsung One UI).
 */
object LiveUpdateBrandHelper {

    private const val PREFS_NAME = "live_update_guide_prefs"
    private const val KEY_AUTO_PROMPT_DISMISSED = "auto_prompt_dismissed_v1"

    private val _manualGuideDialogVisible = MutableStateFlow(false)
    val manualGuideDialogVisible: StateFlow<Boolean> = _manualGuideDialogVisible.asStateFlow()

    fun requestManualGuideDialog() {
        _manualGuideDialogVisible.value = true
    }

    fun dismissManualGuideDialog() {
        _manualGuideDialogVisible.value = false
    }

    fun isSupportedBrand(brandKey: String): Boolean {
        return brandKey == "samsung" || brandKey == "oppo"
    }

    fun isDeveloperOptionsEnabled(context: Context): Boolean {
        return runCatching {
            Settings.Global.getInt(
                context.contentResolver,
                Settings.Global.DEVELOPMENT_SETTINGS_ENABLED,
                0,
            ) == 1
        }.getOrDefault(false)
    }

    fun detectBrandInfo(context: Context? = null): BrandLiveUpdateInfo {
        val m = "${Build.MANUFACTURER} ${Build.BRAND}".lowercase()
        return when {
            "xiaomi" in m || "redmi" in m || "poco" in m -> BrandLiveUpdateInfo(
                brandKey = "xiaomi",
                brandLabel = "小米 / 红米",
                featureName = "小米超级岛 / 焦点通知",
                guideMessage = "请在跳转后的设置页中开启「允许通知」以及「实时更新 / 焦点通知 / 实况通知」开关，刷课和答题进度即可在状态栏与锁屏实时显示。",
            )
            "vivo" in m || "iqoo" in m -> BrandLiveUpdateInfo(
                brandKey = "vivo",
                brandLabel = "vivo / iQOO",
                featureName = "原子岛 / 实时更新",
                guideMessage = "请在跳转后的设置页中开启「允许通知」以及「实时更新 / 原子通知」开关，刷课和答题进度即可在状态栏与锁屏实时显示。",
            )
            "oppo" in m || "oneplus" in m || "realme" in m -> BrandLiveUpdateInfo(
                brandKey = "oppo",
                brandLabel = "OPPO / 一加 / 真我",
                featureName = "流体云",
                guideMessage = "点击「去开启」将跳转到本应用的通知管理页，请开启「流体云」开关，刷课与答题进度即可在状态栏与锁屏实时显示。",
            )
            "samsung" in m -> {
                val devStep = if (context?.let { isDeveloperOptionsEnabled(it) } == true) {
                    "1. 开发者选项已开启（可跳过）"
                } else {
                    "1. 开启开发者选项：设置 → 关于手机 → 软件信息 → 连续点击「编译编号」7 次"
                }
                val msg = "三星 One UI 8 请按以下步骤手动开启实时窗：\n\n" +
                    "$devStep\n" +
                    "2. 开发者选项 → 滑到最底下「更多设置」→ 开启「所有应用的实时通知」"
                BrandLiveUpdateInfo(
                    brandKey = "samsung",
                    brandLabel = "三星",
                    featureName = "实时窗 (Now Bar)",
                    guideMessage = msg,
                )
            }
            else -> BrandLiveUpdateInfo(
                brandKey = "other",
                brandLabel = Build.MANUFACTURER.ifBlank { "Android" },
                featureName = "灵动岛 / 实时通知",
                guideMessage = "请在跳转后的设置页中开启「允许通知」以及「实时更新 (Live Updates)」开关，刷课与答题进度即可实时显示在状态栏与锁屏。",
            )
        }
    }

    fun areBasicNotificationsEnabled(context: Context): Boolean {
        return runCatching {
            NotificationManagerCompat.from(context).areNotificationsEnabled()
        }.getOrDefault(false)
    }

    fun isLiveUpdateEnabled(context: Context): Boolean {
        if (!areBasicNotificationsEnabled(context)) return false

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.BAKLAVA) {
            return runCatching {
                val nm = context.getSystemService(NotificationManager::class.java)
                nm != null && nm.canPostPromotedNotifications()
            }.getOrDefault(false)
        }
        return true
    }

    fun shouldAutoPromptOnce(context: Context): Boolean {
        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        if (prefs.getBoolean(KEY_AUTO_PROMPT_DISMISSED, false)) return false
        // Always recommend enabling notifications on first run if basic notifications are disabled on ANY brand
        if (!areBasicNotificationsEnabled(context)) return true
        val info = detectBrandInfo(context)
        if (!isSupportedBrand(info.brandKey)) return false
        return !isLiveUpdateEnabled(context)
    }

    fun markAutoPromptDismissed(context: Context) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putBoolean(KEY_AUTO_PROMPT_DISMISSED, true)
            .apply()
    }

    fun buildStatusJson(context: Context): String {
        val info = detectBrandInfo(context)
        val enabled = isLiveUpdateEnabled(context)
        return JSONObject().apply {
            put("enabled", enabled)
            put("supported", isSupportedBrand(info.brandKey))
            put("brandKey", info.brandKey)
            put("brandLabel", info.brandLabel)
            put("featureName", info.featureName)
            put("isAndroid16Plus", Build.VERSION.SDK_INT >= Build.VERSION_CODES.BAKLAVA)
            put("devOptionsEnabled", isDeveloperOptionsEnabled(context))
        }.toString()
    }

    fun openBrandLiveUpdateSettings(context: Context) {
        val pkg = context.packageName
        val uid = context.applicationInfo.uid
        val info = detectBrandInfo(context)

        // 0. Samsung One UI 8: show manual text guide dialog directly (unless basic notifications are off)
        if (info.brandKey == "samsung") {
            if (!areBasicNotificationsEnabled(context)) {
                val notifIntent = Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).apply {
                    putExtra(Settings.EXTRA_APP_PACKAGE, pkg)
                    putExtra("app_package", pkg)
                    putExtra("app_uid", uid)
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                if (runCatching { context.startActivity(notifIntent) }.isSuccess) return
            } else {
                requestManualGuideDialog()
                return
            }
        }

        // 1. OPPO / vivo / Xiaomi / other brands: jump directly to App Notification Settings
        val notifIntent = Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).apply {
            putExtra(Settings.EXTRA_APP_PACKAGE, pkg)
            putExtra("app_package", pkg)
            putExtra("app_uid", uid)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        if (runCatching { context.startActivity(notifIntent) }.isSuccess) return

        // 2. Final fallback: App Details page
        val appDetails = Intent(
            Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            Uri.parse("package:$pkg"),
        ).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        runCatching { context.startActivity(appDetails) }
    }
}
