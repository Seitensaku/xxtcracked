package com.xxtcracked.neo.ui.components

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.MenuBook
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.KeyboardArrowUp
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.StopCircle
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.AssistChip
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.xxtcracked.neo.service.LiveUpdateState

enum class AppTab(
    val key: String,
    val label: String,
    val webTab: String,
    val icon: ImageVector,
) {
    STUDY("study", "学习", "console", Icons.AutoMirrored.Filled.MenuBook),
    SIGN("sign", "签到", "sign", Icons.Filled.CheckCircle),
    SETTINGS("settings", "设置", "settings", Icons.Filled.Settings);

    companion object {
        fun fromKey(key: String?): AppTab = entries.firstOrNull { it.key == key } ?: STUDY
    }
}

/**
 * Collapsible console card header shown on the Study task page.
 * Fuses in-app Live Updates progress & stop controls with drag/tap expand-collapse.
 */
@Composable
fun FusedLiveConsoleHeader(
    expanded: Boolean,
    liveState: LiveUpdateState,
    showLiveUpdatePromoPrompt: Boolean,
    onToggleExpand: () -> Unit,
    onExpand: () -> Unit = onToggleExpand,
    onCollapse: () -> Unit = onToggleExpand,
    onTogglePauseTask: () -> Unit,
    onStopTask: () -> Unit,
    onRequestLiveUpdatePermission: () -> Unit,
) {
    val chevronRotation by animateFloatAsState(
        targetValue = if (expanded) 180f else 0f,
        animationSpec = spring(dampingRatio = 0.72f, stiffness = 420f),
        label = "consoleChevronRotation",
    )

    val animatedProgress by animateFloatAsState(
        targetValue = (liveState.progress.coerceIn(0, 100) / 100f),
        animationSpec = spring(
            dampingRatio = Spring.DampingRatioNoBouncy,
            stiffness = Spring.StiffnessLow,
        ),
        label = "fusedLiveProgress",
    )

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .pointerInput(expanded) {
                var totalDrag = 0f
                detectVerticalDragGestures(
                    onDragStart = { totalDrag = 0f },
                    onVerticalDrag = { _, dragAmount -> totalDrag += dragAmount },
                    onDragEnd = {
                        if (totalDrag < -36f && !expanded) {
                            onExpand()
                        } else if (totalDrag > 36f && expanded) {
                            onCollapse()
                        }
                    },
                )
            }
            .clickable { onToggleExpand() }
            .padding(top = 8.dp, bottom = 10.dp, start = 16.dp, end = 16.dp),
    ) {
        // Material 3 Expressive drag pill
        Box(
            modifier = Modifier
                .align(Alignment.CenterHorizontally)
                .width(38.dp)
                .height(4.dp)
                .clip(CircleShape)
                .background(MaterialTheme.colorScheme.outlineVariant),
        )

        Spacer(Modifier.height(8.dp))

        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            val badgeContainer = when {
                liveState.needsAttention -> MaterialTheme.colorScheme.errorContainer
                liveState.running -> MaterialTheme.colorScheme.primaryContainer
                else -> MaterialTheme.colorScheme.secondaryContainer
            }
            val badgeContent = when {
                liveState.needsAttention -> MaterialTheme.colorScheme.onErrorContainer
                liveState.running -> MaterialTheme.colorScheme.onPrimaryContainer
                else -> MaterialTheme.colorScheme.onSecondaryContainer
            }
            Box(
                modifier = Modifier
                    .size(38.dp)
                    .clip(CircleShape)
                    .background(badgeContainer),
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    imageVector = when {
                        liveState.needsAttention -> Icons.Rounded.WarningAmber
                        liveState.running -> Icons.Rounded.AutoAwesome
                        else -> Icons.Rounded.Tune
                    },
                    contentDescription = null,
                    tint = badgeContent,
                    modifier = Modifier.size(19.dp),
                )
            }

            val hasPostSolveStatus = liveState.stage == "pending_submit" || liveState.stage == "submitted"
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = if (liveState.running || liveState.needsAttention || hasPostSolveStatus) liveState.title else "控制台",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    text = when {
                        liveState.running || liveState.needsAttention || hasPostSolveStatus -> liveState.subtitle
                        expanded -> "点击收起"
                        else -> "点击展开"
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }

            if (liveState.running || liveState.needsAttention || hasPostSolveStatus) {
                AssistChip(
                    onClick = onToggleExpand,
                    label = { Text(liveState.shortCriticalText) },
                )
            }

            if (liveState.running) {
                FilledTonalIconButton(onClick = onTogglePauseTask) {
                    Icon(
                        imageVector = if (liveState.paused) Icons.Rounded.PlayArrow else Icons.Rounded.Pause,
                        contentDescription = if (liveState.paused) "继续任务" else "暂停任务",
                    )
                }
            }

            Icon(
                imageVector = Icons.Rounded.KeyboardArrowUp,
                contentDescription = if (expanded) "折叠控制台" else "展开控制台",
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.graphicsLayer { rotationZ = chevronRotation },
            )
        }

        AnimatedVisibility(
            visible = liveState.running || liveState.needsAttention,
            enter = expandVertically(spring(dampingRatio = 0.8f, stiffness = 380f)) + fadeIn(),
            exit = shrinkVertically(spring(dampingRatio = 0.85f, stiffness = 420f)) + fadeOut(),
        ) {
            Column(modifier = Modifier.fillMaxWidth()) {
                Spacer(Modifier.height(8.dp))
                if (liveState.indeterminate) {
                    LinearProgressIndicator(
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(5.dp)
                            .clip(RoundedCornerShape(999.dp)),
                    )
                } else {
                    LinearProgressIndicator(
                        progress = { animatedProgress },
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(5.dp)
                            .clip(RoundedCornerShape(999.dp)),
                    )
                }
            }
        }

        // Notification/Live-Update prompt is shown only once via the first-launch dialog (not in the console header)
        AnimatedVisibility(
            visible = false,
            enter = expandVertically(spring(dampingRatio = 0.8f, stiffness = 380f)) + fadeIn(),
            exit = shrinkVertically(spring(dampingRatio = 0.85f, stiffness = 420f)) + fadeOut(),
        ) {
            Surface(
                color = MaterialTheme.colorScheme.tertiaryContainer,
                contentColor = MaterialTheme.colorScheme.onTertiaryContainer,
                shape = RoundedCornerShape(16.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = 8.dp),
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = 2.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(
                        imageVector = Icons.Rounded.NotificationsActive,
                        contentDescription = null,
                        modifier = Modifier.size(16.dp),
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = "开启系统「实时更新通知」以在状态栏显示进度",
                        style = MaterialTheme.typography.labelMedium,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = onRequestLiveUpdatePermission) {
                        Text("去开启", fontWeight = FontWeight.SemiBold)
                    }
                }
            }
        }
    }
}
