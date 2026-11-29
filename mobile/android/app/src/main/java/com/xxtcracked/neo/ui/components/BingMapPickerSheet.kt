package com.xxtcracked.neo.ui.components

import android.annotation.SuppressLint
import android.view.MotionEvent
import android.view.ViewGroup
import android.webkit.GeolocationPermissions
import android.webkit.WebChromeClient
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.xxtcracked.neo.webview.GpsBridge
import kotlin.math.roundToInt

/**
 * Full-screen Material 3 Expressive Bing Maps location picker sheet.
 *
 * Loads ``assets/bing-map-picker.html`` via ``loadDataWithBaseURL(apiBaseUrl, ...)`` so it runs
 * same-origin with the local Python server (no file:// CORS blocks) and loads /vendor/leaflet.*
 * and /api/sign/map-* directly.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun BingMapPickerSheet(
    apiBaseUrl: String,
    onDismiss: () -> Unit,
    onRequestLocationPermission: () -> Unit,
) {
    val context = LocalContext.current
    val fontScale = LocalDensity.current.fontScale
    val mapTextZoom = (fontScale * 100f).roundToInt().coerceIn(85, 160)
    val baseUrl = remember(apiBaseUrl) { apiBaseUrl.trimEnd('/') + "/" }
    val htmlContent = remember(context) {
        context.assets.open("bing-map-picker.html").bufferedReader(Charsets.UTF_8).use { it.readText() }
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false),
    ) {
        Surface(
            color = MaterialTheme.colorScheme.surface,
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding(),
        ) {
            Column(modifier = Modifier.fillMaxSize()) {
                TopAppBar(
                    title = { Text("高德地图选点（免登录）") },
                    navigationIcon = {
                        IconButton(onClick = onDismiss) {
                            Icon(Icons.Rounded.Close, contentDescription = "关闭")
                        }
                    },
                )

                AndroidView(
                    modifier = Modifier.fillMaxSize(),
                    factory = { ctx ->
                        var holder: WebView? = null
                        val gpsBridge = GpsBridge(
                            context = context,
                            webViewProvider = { holder },
                            onClose = onDismiss,
                            onRequestLocationPermission = onRequestLocationPermission,
                        )
                        WebView(ctx).apply {
                            holder = this
                            isFocusable = true
                            isFocusableInTouchMode = true
                            layoutParams = ViewGroup.LayoutParams(
                                ViewGroup.LayoutParams.MATCH_PARENT,
                                ViewGroup.LayoutParams.MATCH_PARENT,
                            )
                            @SuppressLint("ClickableViewAccessibility")
                            setOnTouchListener { v, ev ->
                                if (ev.actionMasked == MotionEvent.ACTION_DOWN && !v.hasFocus()) {
                                    v.requestFocus()
                                    v.requestFocusFromTouch()
                                }
                                false
                            }
                            @SuppressLint("SetJavaScriptEnabled")
                            settings.javaScriptEnabled = true
                            settings.domStorageEnabled = true
                            settings.setGeolocationEnabled(true)
                            settings.useWideViewPort = true
                            settings.loadWithOverviewMode = true
                            settings.textZoom = mapTextZoom
                            settings.mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
                            webViewClient = WebViewClient()
                            webChromeClient = object : WebChromeClient() {
                                override fun onGeolocationPermissionsShowPrompt(
                                    origin: String?,
                                    callback: GeolocationPermissions.Callback?,
                                ) {
                                    val allow = origin != null && (
                                        origin.startsWith("http://127.0.0.1") ||
                                            origin.startsWith("http://localhost")
                                        )
                                    callback?.invoke(origin, allow, false)
                                }
                            }
                            addJavascriptInterface(gpsBridge, "AndroidMapBridge")
                            loadDataWithBaseURL(baseUrl, htmlContent, "text/html", "UTF-8", null)
                        }
                    },
                    update = { wv ->
                        if (wv.settings.textZoom != mapTextZoom) {
                            wv.settings.textZoom = mapTextZoom
                        }
                    },
                    onRelease = { wv ->
                        wv.clearFocus()
                        wv.stopLoading()
                        wv.destroy()
                    },
                )
            }
        }
    }
}
