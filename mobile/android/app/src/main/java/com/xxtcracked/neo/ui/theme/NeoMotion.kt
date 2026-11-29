package com.xxtcracked.neo.ui.theme

import androidx.compose.animation.ContentTransform
import androidx.compose.animation.EnterTransition
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.core.CubicBezierEasing
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.SpringSpec
import androidx.compose.animation.core.TweenSpec
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize

/**
 * Official Google Material 3 Expressive Motion Tokens (Android 16/17 Guidelines).
 *
 * Reference: https://m3.material.io/styles/motion/easing-and-duration/tokens-specs
 * - Spatial springs: position, size, scale, sheet movement (physics-driven, interruptible).
 * - Effects curves: opacity, color, fade-through (no overshoot, Emphasized Decelerate/Accelerate).
 */
object NeoMotion {

    // Official M3 Easing Curves
    val EmphasizedDecelerate = CubicBezierEasing(0.05f, 0.7f, 0.1f, 1.0f)
    val EmphasizedAccelerate = CubicBezierEasing(0.3f, 0.0f, 0.8f, 0.15f)
    val StandardEasing = CubicBezierEasing(0.2f, 0.0f, 0.0f, 1.0f)

    // Official M3 Duration Tokens (ms)
    const val DURATION_SHORT_3 = 150
    const val DURATION_SHORT_4 = 200
    const val DURATION_MEDIUM_1 = 250
    const val DURATION_MEDIUM_2 = 300
    const val DURATION_MEDIUM_3 = 350
    const val DURATION_MEDIUM_4 = 400

    // M3 Expressive Spatial Springs (fast / default / slow)
    fun <T> fastSpatialSpring(): SpringSpec<T> = spring(
        dampingRatio = 0.85f,
        stiffness = 700f,
    )

    fun <T> defaultSpatialSpring(): SpringSpec<T> = spring(
        dampingRatio = 0.86f,
        stiffness = 420f,
    )

    fun <T> expressiveSpatialSpring(): SpringSpec<T> = spring(
        dampingRatio = 0.78f,
        stiffness = 380f,
    )

    fun <T> effectsSpring(): SpringSpec<T> = spring(
        dampingRatio = Spring.DampingRatioNoBouncy,
        stiffness = 500f,
    )

    fun <T> emphasizedEnterTween(durationMillis: Int = DURATION_MEDIUM_2): TweenSpec<T> =
        tween(durationMillis = durationMillis, easing = EmphasizedDecelerate)

    fun <T> emphasizedExitTween(durationMillis: Int = DURATION_SHORT_3): TweenSpec<T> =
        tween(durationMillis = durationMillis, easing = EmphasizedAccelerate)

    fun sizeSpring(): SpringSpec<IntSize> = defaultSpatialSpring()

    fun placementSpring(): SpringSpec<IntOffset> = spring(
        dampingRatio = 0.84f,
        stiffness = 460f,
    )

    /**
     * M3 Shared Axis X (Forward / Backward hierarchical navigation, e.g. Home <-> CourseDetail).
     * Follows Material 3 spec: subtle horizontal displacement + emphasized fade-through.
     */
    fun sharedAxisX(forward: Boolean): ContentTransform {
        val enterOffset: (Int) -> Int = { fullWidth ->
            val shift = (fullWidth * 0.18f).toInt().coerceAtLeast(36)
            if (forward) shift else -shift / 2
        }
        val exitOffset: (Int) -> Int = { fullWidth ->
            val shift = (fullWidth * 0.14f).toInt().coerceAtLeast(28)
            if (forward) -shift / 2 else shift
        }
        val enter = slideInHorizontally(
            animationSpec = tween(DURATION_MEDIUM_3, easing = EmphasizedDecelerate),
            initialOffsetX = enterOffset,
        ) + fadeIn(
            animationSpec = tween(240, delayMillis = 55, easing = EmphasizedDecelerate),
        )
        val exit = slideOutHorizontally(
            animationSpec = tween(DURATION_SHORT_4, easing = EmphasizedAccelerate),
            targetOffsetX = exitOffset,
        ) + fadeOut(
            animationSpec = tween(120, easing = EmphasizedAccelerate),
        )
        return enter togetherWith exit
    }

    /**
     * M3 Lateral Tab Switch (Peer tabs such as 课程/作业/收件箱 or 任务/章节/作业/考试).
     * Lighter displacement than full drill-in for crisp, responsive lateral switching.
     */
    fun lateralTabSwitch(movingRight: Boolean): ContentTransform {
        val enter = slideInHorizontally(
            animationSpec = tween(DURATION_MEDIUM_1, easing = EmphasizedDecelerate),
            initialOffsetX = { w ->
                val dx = (w * 0.08f).toInt().coerceAtLeast(20)
                if (movingRight) dx else -dx
            },
        ) + fadeIn(
            animationSpec = tween(200, delayMillis = 35, easing = EmphasizedDecelerate),
        )
        val exit = slideOutHorizontally(
            animationSpec = tween(140, easing = EmphasizedAccelerate),
            targetOffsetX = { w ->
                val dx = (w * 0.06f).toInt().coerceAtLeast(16)
                if (movingRight) -dx else dx
            },
        ) + fadeOut(
            animationSpec = tween(100, easing = EmphasizedAccelerate),
        )
        return enter togetherWith exit
    }

    /**
     * M3 Fade-Through (Top-level NavigationBar / Rail / Drawer destinations & TopAppBar title swap).
     */
    fun fadeThrough(scaleInitial: Float = 0.94f): ContentTransform {
        val enter = fadeIn(
            animationSpec = tween(210, delayMillis = 70, easing = EmphasizedDecelerate),
        ) + scaleIn(
            initialScale = scaleInitial,
            animationSpec = tween(260, delayMillis = 50, easing = EmphasizedDecelerate),
        )
        val exit = fadeOut(
            animationSpec = tween(90, easing = EmphasizedAccelerate),
        )
        return enter togetherWith exit
    }

    /**
     * M3 Shared Axis Z overlay enter/exit (used when revealing/hiding underlying WebView smoothly).
     */
    val overlayRevealEnter: EnterTransition = fadeIn(
        animationSpec = tween(240, easing = EmphasizedDecelerate),
    ) + scaleIn(
        initialScale = 0.965f,
        animationSpec = tween(280, easing = EmphasizedDecelerate),
    )

    val overlayRevealExit: ExitTransition = fadeOut(
        animationSpec = tween(160, easing = EmphasizedAccelerate),
    ) + scaleOut(
        targetScale = 1.025f,
        animationSpec = tween(180, easing = EmphasizedAccelerate),
    )
}
