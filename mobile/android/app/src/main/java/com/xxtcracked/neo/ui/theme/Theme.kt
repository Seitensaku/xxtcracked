package com.xxtcracked.neo.ui.theme

import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.ExperimentalMaterial3ExpressiveApi
import androidx.compose.material3.MaterialExpressiveTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.expressiveLightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.SideEffect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.xxtcracked.neo.runtime.PythonBackendManager
import org.json.JSONObject

private val ExpressiveShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp),
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(16.dp),
    large = RoundedCornerShape(24.dp),
    extraLarge = RoundedCornerShape(28.dp),
)

@OptIn(ExperimentalMaterial3ExpressiveApi::class)
@Composable
fun XxtCrackedExpressiveTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    dynamicColor: Boolean = true,
    content: @Composable () -> Unit,
) {
    val context = LocalContext.current
    val colorScheme = when {
        dynamicColor && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S -> {
            runCatching {
                if (darkTheme) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
            }.getOrElse {
                if (darkTheme) darkColorScheme() else expressiveLightColorScheme()
            }
        }
        darkTheme -> darkColorScheme()
        else -> expressiveLightColorScheme()
    }

    // Export live Material You palette to shared web/ frontend via /api/bootstrap theme_info
    SideEffect {
        val json = colorScheme.toNeoThemeInfoJson(isDark = darkTheme)
        PythonBackendManager.setThemeInfoSupplier { json }
    }

    MaterialExpressiveTheme(
        colorScheme = colorScheme,
        shapes = ExpressiveShapes,
        content = content,
    )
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

private fun ColorScheme.toNeoThemeInfoJson(isDark: Boolean): String {
    return JSONObject().apply {
        put("theme", if (isDark) "dark" else "light")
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
