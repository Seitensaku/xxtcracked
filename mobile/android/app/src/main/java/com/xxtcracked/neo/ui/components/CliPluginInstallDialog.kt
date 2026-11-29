package com.xxtcracked.neo.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.xxtcracked.neo.runtime.CliPluginManager

/**
 * Fallback & configuration dialog when downloading a CLI plugin APK without a pre-configured URL:
 * lets the user either pick a local plugin APK directly from phone storage OR enter a direct/release URL.
 */
@Composable
fun CliPluginInstallDialog(
    target: String,
    onPickLocalApk: (target: String) -> Unit,
    onDismiss: () -> Unit,
) {
    val context = LocalContext.current
    val spec = CliPluginManager.specs[target.trim().lowercase()] ?: return
    var urlInput by remember(target) {
        mutableStateOf(CliPluginManager.getSavedUrlForTarget(context, target))
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Text(
                text = "安装 ${spec.displayName} 插件",
                style = MaterialTheme.typography.titleMedium,
            )
        },
        text = {
            Column(
                modifier = Modifier.fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(
                    text = "主软件已瘦身，CLI 组件以独立插件 APK（${spec.apkFileName}）形式按需安装。可从本机直接选择插件 APK，或填写下载地址在线下载安装。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )

                OutlinedButton(
                    onClick = { onPickLocalApk(spec.target) },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text("从手机本地选择插件 APK 安装")
                }

                OutlinedTextField(
                    value = urlInput,
                    onValueChange = { urlInput = it },
                    label = { Text("插件下载地址（直链或发布目录基址）") },
                    placeholder = { Text("https://.../releases/latest/download") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        },
        confirmButton = {
            val trimmed = urlInput.trim()
            val valid = trimmed.startsWith("http://", ignoreCase = true) ||
                trimmed.startsWith("https://", ignoreCase = true)
            Button(
                enabled = valid,
                onClick = {
                    CliPluginManager.saveCustomUrl(context, spec.target, trimmed)
                    val resolved = CliPluginManager.getSavedUrlForTarget(context, spec.target)
                    onDismiss()
                    CliPluginManager.startRemoteDownload(context, spec.target, resolved)
                },
            ) {
                Text("保存并下载")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text("取消")
            }
        },
    )
}
