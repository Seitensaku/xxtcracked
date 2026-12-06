package com.xxtcracked.neo.ui.components

import android.graphics.BlurMaskFilter
import android.graphics.Matrix
import android.graphics.Paint as AndroidPaint
import android.graphics.RectF
import android.graphics.SweepGradient
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.PlayCircleOutline
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.xxtcracked.neo.service.LiveUpdateState

/** Concise pill label without verbose mode prefixes like "[章节模式]". */
fun LiveUpdateState.compactPillLabel(): String {
    return when {
        stage == "sign_success" -> "签到成功"
        stage == "pending_submit" -> "待提交"
        stage == "submitted" -> "已提交"
        paused -> "已暂停"
        shortCriticalText.isNotBlank() && shortCriticalText != "待命中" -> shortCriticalText
        running -> "运行中"
        else -> ""
    }
}

// Refined Google Gemini liquid aura palette (smoothly interpolated, no harsh bands)
private val GeminiLiquidColors = intArrayOf(
    Color(0xFF4C8DF6).toArgb(), // Soft Gemini Blue
    Color(0xFF6E8BFF).toArgb(), // Luminous Periwinkle
    Color(0xFFA07CF8).toArgb(), // Dreamy Violet
    Color(0xFFD97EC2).toArgb(), // Soft Orchid Rose
    Color(0xFF8E9BFF).toArgb(), // Cool Iris Bridge
    Color(0xFF56CCF2).toArgb(), // Ethereal Sky Cyan
    Color(0xFF4C8DF6).toArgb(), // Seamless Loop
)

private val GeminiLiquidStops = floatArrayOf(
    0.00f,
    0.16f,
    0.34f,
    0.50f,
    0.66f,
    0.82f,
    1.00f,
)

/**
 * Top floating AI / Course status pill overlay:
 * - ``showGlow = true``  (AI solving / thinking / filling / pop-up quiz): wrapped in a refined
 *   Gaussian-blurred liquid Gemini aura glow.
 * - ``showGlow = false`` (video playback / document reading / navigating): clean Material 3 pill
 *   with NO rainbow glow.
 * - ``ghosted = true`` (away from the task page): stays visible at 50% alpha and lets single taps
 *   pass through. When the task can be reopened, reports its bounds for double-tap to return.
 */
@Composable
fun GeminiAuraBorderOverlay(
    active: Boolean,
    showGlow: Boolean,
    ghosted: Boolean,
    statusLabel: String,
    onReturnToTask: (() -> Unit)? = null,
    onGhostPillBoundsChanged: (Rect?) -> Unit = {},
    modifier: Modifier = Modifier,
) {
    val visible = active && statusLabel.isNotBlank()
    val returnToTask = onReturnToTask?.takeIf { visible && ghosted }
    var pillBounds by remember { mutableStateOf<Rect?>(null) }
    val touchBounds = pillBounds.takeIf { returnToTask != null || (visible && ghosted) }

    DisposableEffect(touchBounds) {
        onGhostPillBoundsChanged(touchBounds)
        onDispose {
            onGhostPillBoundsChanged(null)
        }
    }

    Box(modifier = modifier.fillMaxSize()) {
        AnimatedVisibility(
            visible = visible,
            enter = fadeIn(tween(240, easing = FastOutSlowInEasing)) +
                slideInVertically(
                    animationSpec = spring(dampingRatio = 0.78f, stiffness = 360f),
                    initialOffsetY = { -it / 2 },
                ) +
                scaleIn(
                    initialScale = 0.90f,
                    animationSpec = spring(dampingRatio = 0.78f, stiffness = 360f),
                ),
            exit = fadeOut(tween(180)) +
                slideOutVertically(
                    animationSpec = tween(180),
                    targetOffsetY = { -it / 3 },
                ) +
                scaleOut(targetScale = 0.93f, animationSpec = tween(180)),
            modifier = Modifier
                .align(Alignment.TopCenter)
                .padding(top = 10.dp, start = 20.dp, end = 20.dp)
                .onGloballyPositioned { pillBounds = it.boundsInWindow() },
        ) {
            val actionModifier = if (returnToTask != null) {
                Modifier.semantics(mergeDescendants = true) {
                    onClick(label = "返回任务") {
                        returnToTask()
                        true
                    }
                }
            } else {
                Modifier
            }
            GeminiStatusPill(
                statusLabel = statusLabel,
                showGlow = showGlow,
                showReturnHint = false,
                compact = false,
                modifier = actionModifier,
            )
        }
    }
}

@Composable
fun GeminiStatusPill(
    statusLabel: String,
    showGlow: Boolean,
    showReturnHint: Boolean = false,
    compact: Boolean = false,
    modifier: Modifier = Modifier,
) {
    val glowAlpha by animateFloatAsState(
        targetValue = if (showGlow) 1f else 0f,
        animationSpec = tween(durationMillis = 320, easing = FastOutSlowInEasing),
        label = "geminiPillGlowFade",
    )

    val infiniteTransition = rememberInfiniteTransition(label = "geminiPillAura")

    val angle by infiniteTransition.animateFloat(
        initialValue = 0f,
        targetValue = 360f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 3600, easing = LinearEasing),
            repeatMode = RepeatMode.Restart,
        ),
        label = "geminiLiquidAngle",
    )

    val breathe by infiniteTransition.animateFloat(
        initialValue = 0.80f,
        targetValue = 1.0f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 1800, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Reverse,
        ),
        label = "geminiHaloBreathe",
    )

    val sparkleScale by infiniteTransition.animateFloat(
        initialValue = 0.92f,
        targetValue = 1.10f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 1200, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Reverse,
        ),
        label = "geminiSparkleScale",
    )

    val density = LocalDensity.current
    val shaderMatrix = remember { Matrix() }
    val rectF = remember { RectF() }

    val ambientGlowPaint = remember(density) {
        with(density) {
            AndroidPaint(AndroidPaint.ANTI_ALIAS_FLAG).apply {
                style = AndroidPaint.Style.STROKE
                strokeWidth = 5.5.dp.toPx()
                maskFilter = BlurMaskFilter(14.dp.toPx(), BlurMaskFilter.Blur.NORMAL)
            }
        }
    }
    val softRimPaint = remember(density) {
        with(density) {
            AndroidPaint(AndroidPaint.ANTI_ALIAS_FLAG).apply {
                style = AndroidPaint.Style.STROKE
                strokeWidth = 2.8.dp.toPx()
                maskFilter = BlurMaskFilter(4.5.dp.toPx(), BlurMaskFilter.Blur.NORMAL)
            }
        }
    }
    val crispRimPaint = remember(density) {
        with(density) {
            AndroidPaint(AndroidPaint.ANTI_ALIAS_FLAG).apply {
                style = AndroidPaint.Style.STROKE
                strokeWidth = 1.4.dp.toPx()
            }
        }
    }

    Box(
        modifier = modifier
            .padding(if (compact) 4.dp else 6.dp)
            .drawBehind {
                if (glowAlpha <= 0.01f) return@drawBehind
                val w = size.width
                val h = size.height
                if (w <= 2f || h <= 2f) return@drawBehind

                val cx = w / 2f
                val cy = h / 2f
                val radius = h / 2f

                val shader = SweepGradient(cx, cy, GeminiLiquidColors, GeminiLiquidStops)
                shaderMatrix.reset()
                shaderMatrix.setRotate(angle, cx, cy)
                shader.setLocalMatrix(shaderMatrix)

                drawIntoCanvas { canvas ->
                    val native = canvas.nativeCanvas

                    ambientGlowPaint.shader = shader
                    ambientGlowPaint.alpha = (135 * breathe * glowAlpha).toInt().coerceIn(0, 255)
                    rectF.set(0f, 0f, w, h)
                    native.drawRoundRect(rectF, radius, radius, ambientGlowPaint)

                    softRimPaint.shader = shader
                    softRimPaint.alpha = (195 * breathe * glowAlpha).toInt().coerceIn(0, 255)
                    rectF.set(0f, 0f, w, h)
                    native.drawRoundRect(rectF, radius, radius, softRimPaint)

                    val inset = 0.7.dp.toPx()
                    crispRimPaint.shader = shader
                    crispRimPaint.alpha = (240 * glowAlpha).toInt().coerceIn(0, 255)
                    rectF.set(inset, inset, w - inset, h - inset)
                    native.drawRoundRect(rectF, radius, radius, crispRimPaint)
                }
            },
    ) {
        Surface(
            color = MaterialTheme.colorScheme.surfaceContainerHigh,
            contentColor = MaterialTheme.colorScheme.onSurface,
            shape = RoundedCornerShape(999.dp),
            border = if (!showGlow) BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant) else null,
            shadowElevation = if (showGlow) 2.dp else 3.dp,
            modifier = Modifier.padding(1.dp),
        ) {
            Row(
                modifier = Modifier.padding(
                    horizontal = if (compact) 10.dp else 13.dp,
                    vertical = if (compact) 5.dp else 7.dp,
                ),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(
                    imageVector = if (showGlow) Icons.Rounded.AutoAwesome else Icons.Rounded.PlayCircleOutline,
                    contentDescription = null,
                    tint = if (showGlow) Color(0xFF7B88FF) else MaterialTheme.colorScheme.primary,
                    modifier = Modifier
                        .size(if (compact) 14.dp else 15.dp)
                        .graphicsLayer {
                            if (showGlow) {
                                scaleX = sparkleScale
                                scaleY = sparkleScale
                            }
                        },
                )
                Spacer(Modifier.width(if (compact) 5.dp else 6.dp))
                Text(
                    text = statusLabel,
                    style = if (compact) MaterialTheme.typography.labelMedium else MaterialTheme.typography.labelLarge,
                    fontWeight = FontWeight.Medium,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f, fill = false),
                )
                if (showReturnHint) {
                    Spacer(Modifier.width(6.dp))
                    Text(
                        text = "双击返回",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                    )
                }
            }
        }
    }
}
