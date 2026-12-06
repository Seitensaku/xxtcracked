package com.xxtcracked.neo.ui.theme

import android.content.Context
import android.os.Build
import android.provider.Settings
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.ExperimentalMaterial3ExpressiveApi
import androidx.compose.material3.MaterialExpressiveTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.xxtcracked.neo.runtime.PythonBackendManager
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONObject

enum class AndroidUiStyle(val key: String, val label: String) {
    MATERIAL("material", "Material Design"),
    MIUIX("miuix", "Miuix"),
    OLED("oled", "OLED"),
    ;

    companion object {
        fun fromKey(raw: String?): AndroidUiStyle {
            return when (raw?.trim()?.lowercase()) {
                "miuix" -> MIUIX
                "oled" -> OLED
                else -> MATERIAL
            }
        }
    }
}

object AndroidThemePreferences {
    private const val PREFS_NAME = "android_theme_prefs"
    private const val KEY_UI_STYLE = "ui_style"

    private val _style = MutableStateFlow(AndroidUiStyle.MATERIAL)
    val style: StateFlow<AndroidUiStyle> = _style.asStateFlow()

    @Volatile
    private var loaded = false

    fun ensureLoaded(context: Context) {
        if (loaded) return
        synchronized(this) {
            if (loaded) return
            val saved = runCatching {
                context.applicationContext
                    .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                    .getString(KEY_UI_STYLE, AndroidUiStyle.MATERIAL.key)
            }.getOrNull()
            _style.value = AndroidUiStyle.fromKey(saved)
            loaded = true
        }
    }

    fun setStyle(context: Context, rawKey: String) {
        val next = AndroidUiStyle.fromKey(rawKey)
        _style.value = next
        loaded = true
        runCatching {
            context.applicationContext
                .getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .edit()
                .putString(KEY_UI_STYLE, next.key)
                .apply()
        }
    }
}

val LocalAndroidUiStyle = compositionLocalOf { AndroidUiStyle.MATERIAL }

private val ExpressiveShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp),
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(16.dp),
    large = RoundedCornerShape(24.dp),
    extraLarge = RoundedCornerShape(28.dp),
)

// Miuix / HyperOS open-source design spec shapes
private val MiuixShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp),
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(16.dp),
    large = RoundedCornerShape(20.dp),
    extraLarge = RoundedCornerShape(24.dp),
)

// Miuix (compose-miuix-ui) Light & Dark color schemes
private val MiuixLightColorScheme = lightColorScheme(
    primary = Color(0xFF3482FF),
    onPrimary = Color(0xFFFFFFFF),
    primaryContainer = Color(0xFFE5F0FF),
    onPrimaryContainer = Color(0xFF0E4AB8),
    secondary = Color(0xFF5A6B82),
    onSecondary = Color(0xFFFFFFFF),
    secondaryContainer = Color(0xFFEDF1F7),
    onSecondaryContainer = Color(0xFF1E293B),
    tertiary = Color(0xFF1F9D68),
    onTertiary = Color(0xFFFFFFFF),
    tertiaryContainer = Color(0xFFE2F6EC),
    onTertiaryContainer = Color(0xFF0D5C3B),
    background = Color(0xFFF7F7F7),
    onBackground = Color(0xFF1A1A1A),
    surface = Color(0xFFF7F7F7),
    onSurface = Color(0xFF1A1A1A),
    surfaceVariant = Color(0xFFEEEFF2),
    onSurfaceVariant = Color(0xFF666666),
    surfaceContainerLowest = Color(0xFFFFFFFF),
    surfaceContainerLow = Color(0xFFFFFFFF),
    surfaceContainer = Color(0xFFFFFFFF),
    surfaceContainerHigh = Color(0xFFF2F3F5),
    surfaceContainerHighest = Color(0xFFEAECEF),
    outline = Color(0xFFD5D8DF),
    outlineVariant = Color(0xFFE6E8EC),
    error = Color(0xFFE53935),
    onError = Color(0xFFFFFFFF),
    errorContainer = Color(0xFFFFEBEE),
    onErrorContainer = Color(0xFFB71C1C),
)

private val MiuixDarkColorScheme = darkColorScheme(
    primary = Color(0xFF3482FF),
    onPrimary = Color(0xFFFFFFFF),
    primaryContainer = Color(0xFF15315B),
    onPrimaryContainer = Color(0xFFC8E0FF),
    secondary = Color(0xFF9FB0C7),
    onSecondary = Color(0xFF152030),
    secondaryContainer = Color(0xFF232830),
    onSecondaryContainer = Color(0xFFE2E8F0),
    tertiary = Color(0xFF34C789),
    onTertiary = Color(0xFF062E1D),
    tertiaryContainer = Color(0xFF123B2B),
    onTertiaryContainer = Color(0xFFB7F2D7),
    background = Color(0xFF000000),
    onBackground = Color(0xFFF2F2F7),
    surface = Color(0xFF0A0A0C),
    onSurface = Color(0xFFF2F2F7),
    surfaceVariant = Color(0xFF242428),
    onSurfaceVariant = Color(0xFF8E8E93),
    surfaceContainerLowest = Color(0xFF121214),
    surfaceContainerLow = Color(0xFF1C1C1E),
    surfaceContainer = Color(0xFF1C1C1E),
    surfaceContainerHigh = Color(0xFF262629),
    surfaceContainerHighest = Color(0xFF303034),
    outline = Color(0xFF3A3A3F),
    outlineVariant = Color(0xFF2C2C2E),
    error = Color(0xFFFF5C5C),
    onError = Color(0xFF3B0808),
    errorContainer = Color(0xFF4D1414),
    onErrorContainer = Color(0xFFFFD6D6),
)

// Open-source AMOLED / OLED Pure Black color scheme
private fun buildOledColorScheme(accent: Color = Color(0xFF6EA8FE)): ColorScheme = darkColorScheme(
    primary = accent,
    onPrimary = Color(0xFF001C3B),
    primaryContainer = Color(0xFF0E2342),
    onPrimaryContainer = Color(0xFFD6E6FF),
    secondary = Color(0xFF9CA3AF),
    onSecondary = Color(0xFF111318),
    secondaryContainer = Color(0xFF16161B),
    onSecondaryContainer = Color(0xFFE5E7EB),
    tertiary = Color(0xFF4ADE80),
    onTertiary = Color(0xFF052E16),
    tertiaryContainer = Color(0xFF0C2E1B),
    onTertiaryContainer = Color(0xFFBBF7D0),
    background = Color(0xFF000000),
    onBackground = Color(0xFFF4F4F6),
    surface = Color(0xFF000000),
    onSurface = Color(0xFFF4F4F6),
    surfaceVariant = Color(0xFF141418),
    onSurfaceVariant = Color(0xFF9A9AA6),
    surfaceContainerLowest = Color(0xFF000000),
    surfaceContainerLow = Color(0xFF08080A),
    surfaceContainer = Color(0xFF0E0E11),
    surfaceContainerHigh = Color(0xFF15151A),
    surfaceContainerHighest = Color(0xFF1E1E24),
    outline = Color(0xFF2E2E36),
    outlineVariant = Color(0xFF1E1E24),
    error = Color(0xFFFF6B6B),
    onError = Color(0xFF3B0909),
    errorContainer = Color(0xFF3E1010),
    onErrorContainer = Color(0xFFFFD6D6),
)

/**
 * Detect whether the device genuinely has Android 12+ Material You wallpaper dynamic color active.
 * On Android < 12 or OEM ROMs without active Monet palette (where overlay packages are empty/unset),
 * return false so we fall back to Android's official Material 3 default colors instead of OEM warm/orange tints.
 */
private fun hasSystemDynamicColorEnabled(context: Context): Boolean {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return false
    val overlay = runCatching {
        Settings.Secure.getString(context.contentResolver, "theme_customization_overlay_packages")
    }.getOrNull()?.trim().orEmpty()
    if (overlay.isBlank() || overlay == "{}") {
        return false
    }
    return overlay.contains("system_palette", ignoreCase = true) ||
        overlay.contains("accent_color", ignoreCase = true) ||
        overlay.contains("color_source", ignoreCase = true) ||
        overlay.contains("monet", ignoreCase = true)
}

@OptIn(ExperimentalMaterial3ExpressiveApi::class)
@Composable
fun XxtCrackedExpressiveTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    dynamicColor: Boolean = true,
    content: @Composable () -> Unit,
) {
    val context = LocalContext.current
    AndroidThemePreferences.ensureLoaded(context)
    val uiStyle by AndroidThemePreferences.style.collectAsState()
    val effectiveDark = if (uiStyle == AndroidUiStyle.OLED) true else darkTheme
    val systemDynamicActive = dynamicColor && hasSystemDynamicColorEnabled(context)

    val colorScheme = when (uiStyle) {
        AndroidUiStyle.MIUIX -> {
            if (effectiveDark) MiuixDarkColorScheme else MiuixLightColorScheme
        }
        AndroidUiStyle.OLED -> {
            val accent = if (systemDynamicActive) {
                runCatching { dynamicDarkColorScheme(context).primary }.getOrDefault(Color(0xFF6EA8FE))
            } else {
                Color(0xFF6EA8FE)
            }
            buildOledColorScheme(accent)
        }
        AndroidUiStyle.MATERIAL -> {
            if (systemDynamicActive) {
                runCatching {
                    if (effectiveDark) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
                }.getOrElse {
                    // Android official Material 3 default Baseline colors (never orange)
                    if (effectiveDark) darkColorScheme() else lightColorScheme()
                }
            } else {
                // System has no dynamic color -> Android official Material 3 default Baseline colors
                if (effectiveDark) darkColorScheme() else lightColorScheme()
            }
        }
    }

    val shapes = if (uiStyle == AndroidUiStyle.MIUIX) MiuixShapes else ExpressiveShapes

    // Export live palette to shared web/ frontend via /api/bootstrap theme_info
    SideEffect {
        val json = colorScheme.toNeoThemeInfoJson(isDark = effectiveDark, uiStyle = uiStyle)
        PythonBackendManager.setThemeInfoSupplier { json }
    }

    CompositionLocalProvider(LocalAndroidUiStyle provides uiStyle) {
        MaterialExpressiveTheme(
            colorScheme = colorScheme,
            shapes = shapes,
            content = content,
        )
    }
}

private fun Color.toHexRgb(): String {
    val argb = this.toArgb()
    val r = (argb shr 16) and 0xFF
    val g = (argb shr 8) and 0xFF
    val b = argb and 0xFF
    return "#%02x%02x%02x".format(r, g, b)
}

private fun Color.toCsvRgb(): String {
    val argb = this.toArgb()
    val r = (argb shr 16) and 0xFF
    val g = (argb shr 8) and 0xFF
    val b = argb and 0xFF
    return "$r, $g, $b"
}

private fun ColorScheme.toNeoThemeInfoJson(isDark: Boolean, uiStyle: AndroidUiStyle): String {
    return JSONObject().apply {
        put("theme", if (isDark) "dark" else "light")
        put("android_ui_style", uiStyle.key)
        put("transparent", false)
        put("animations", true)
        put("accent", primary.toHexRgb())
        put("primary", primary.toHexRgb())
        put("primary_hover", secondary.toHexRgb())
        put("text_accent", primary.toHexRgb())
        put("on_primary", onPrimary.toHexRgb())
        put("primary_rgb", primary.toCsvRgb())
    }.toString()
}
