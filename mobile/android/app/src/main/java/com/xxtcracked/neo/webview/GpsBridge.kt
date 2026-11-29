package com.xxtcracked.neo.webview

import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.webkit.JavascriptInterface
import android.webkit.WebView
import androidx.annotation.RequiresApi
import java.lang.ref.WeakReference
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Exposes native Android GPS & sheet dismissal to ``assets/bing-map-picker.html`` (AMap picker).
 *
 * Uses Android 11+ ``LocationManager.getCurrentLocation`` (preferring FUSED / NETWORK for fast
 * indoor fixes) and automatically resumes locating right after runtime location permission is granted.
 */
class GpsBridge(
    private val context: Context,
    private val webViewProvider: () -> WebView?,
    private val onClose: () -> Unit,
    private val onRequestLocationPermission: () -> Unit,
) {
    private val mainHandler = Handler(Looper.getMainLooper())
    private var activeCancelSignal: CancellationSignal? = null

    init {
        activeBridgeRef = WeakReference(this)
    }

    @JavascriptInterface
    fun closePicker() {
        mainHandler.post {
            cancelPendingLocate()
            onClose()
        }
    }

    @JavascriptInterface
    fun requestCurrentLocation() {
        mainHandler.post { fetchLocationInternal() }
    }

    private fun cancelPendingLocate() {
        runCatching { activeCancelSignal?.cancel() }
        activeCancelSignal = null
    }

    @SuppressLint("MissingPermission")
    fun fetchLocationInternal() {
        activeBridgeRef = WeakReference(this)
        val lm = context.getSystemService(LocationManager::class.java)
        if (lm == null) {
            emitError("设备不支持定位服务")
            return
        }
        val hasFine = context.checkSelfPermission(android.Manifest.permission.ACCESS_FINE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED
        val hasCoarse = context.checkSelfPermission(android.Manifest.permission.ACCESS_COARSE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED
        if (!hasFine && !hasCoarse) {
            pendingPermissionLocate = true
            emitPendingPermission("请在系统弹窗中授予定位权限，授权后将自动定位...")
            onRequestLocationPermission()
            return
        }
        pendingPermissionLocate = false

        val candidateProviders = buildList {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                add(LocationManager.FUSED_PROVIDER)
            }
            add(LocationManager.NETWORK_PROVIDER)
            add(LocationManager.GPS_PROVIDER)
        }.distinct().filter { provider ->
            runCatching { lm.isProviderEnabled(provider) }.getOrDefault(false)
        }

        val lastKnownAll = candidateProviders.mapNotNull { provider ->
            runCatching { lm.getLastKnownLocation(provider) }.getOrNull()
        }
        val freshestCached = lastKnownAll.maxByOrNull { it.time }

        // If we have a recent (< 2 min) and reasonably accurate cached fix, return immediately.
        val nowMs = System.currentTimeMillis()
        if (freshestCached != null &&
            (nowMs - freshestCached.time) in 0L..120_000L &&
            (!freshestCached.hasAccuracy() || freshestCached.accuracy <= 200f)
        ) {
            emitLocation(freshestCached)
            return
        }

        if (candidateProviders.isEmpty()) {
            if (freshestCached != null) {
                emitLocation(freshestCached)
            } else {
                emitError("请先在手机设置中开启位置信息 (GPS)")
            }
            return
        }

        cancelPendingLocate()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            requestCurrentLocationSequentially(lm, candidateProviders, 0, freshestCached)
        } else {
            requestLegacySingleUpdate(lm, candidateProviders.first(), freshestCached)
        }
    }

    @RequiresApi(Build.VERSION_CODES.R)
    @SuppressLint("MissingPermission")
    private fun requestCurrentLocationSequentially(
        lm: LocationManager,
        providers: List<String>,
        index: Int,
        fallbackCached: Location?,
    ) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return
        if (index >= providers.size) {
            if (fallbackCached != null) {
                emitLocation(fallbackCached)
            } else {
                emitError("暂时无法获取实时定位，请确认位置信息已开启")
            }
            return
        }

        val provider = providers[index]
        val signal = CancellationSignal()
        activeCancelSignal = signal
        val settled = AtomicBoolean(false)

        val timeoutRunnable = Runnable {
            if (settled.compareAndSet(false, true)) {
                runCatching { signal.cancel() }
                requestCurrentLocationSequentially(lm, providers, index + 1, fallbackCached)
            }
        }
        mainHandler.postDelayed(timeoutRunnable, 6_000L)

        runCatching {
            lm.getCurrentLocation(provider, signal, context.mainExecutor) { loc ->
                if (!settled.compareAndSet(false, true)) return@getCurrentLocation
                mainHandler.removeCallbacks(timeoutRunnable)
                if (loc != null) {
                    emitLocation(loc)
                } else {
                    requestCurrentLocationSequentially(lm, providers, index + 1, fallbackCached)
                }
            }
        }.onFailure {
            if (settled.compareAndSet(false, true)) {
                mainHandler.removeCallbacks(timeoutRunnable)
                requestCurrentLocationSequentially(lm, providers, index + 1, fallbackCached)
            }
        }
    }

    @SuppressLint("MissingPermission")
    @Suppress("DEPRECATION")
    private fun requestLegacySingleUpdate(
        lm: LocationManager,
        provider: String,
        fallbackCached: Location?,
    ) {
        val settled = AtomicBoolean(false)
        val listener = object : LocationListener {
            override fun onLocationChanged(location: Location) {
                if (settled.compareAndSet(false, true)) {
                    emitLocation(location)
                }
            }
        }
        val timeoutRunnable = Runnable {
            if (settled.compareAndSet(false, true)) {
                runCatching { lm.removeUpdates(listener) }
                if (fallbackCached != null) {
                    emitLocation(fallbackCached)
                } else {
                    emitError("定位超时，请检查手机位置服务")
                }
            }
        }
        mainHandler.postDelayed(timeoutRunnable, 6_500L)
        runCatching {
            lm.requestSingleUpdate(provider, listener, Looper.getMainLooper())
        }.onFailure { err ->
            if (settled.compareAndSet(false, true)) {
                mainHandler.removeCallbacks(timeoutRunnable)
                if (fallbackCached != null) {
                    emitLocation(fallbackCached)
                } else {
                    emitError(err.message ?: "定位调用失败")
                }
            }
        }
    }

    private fun emitLocation(loc: Location) {
        val acc = if (loc.hasAccuracy()) loc.accuracy else 0f
        val js = "window.onAndroidGpsResult && window.onAndroidGpsResult(${loc.latitude}, ${loc.longitude}, '手机实时定位', $acc);"
        mainHandler.post {
            webViewProvider()?.evaluateJavascript(js, null)
        }
    }

    private fun emitPendingPermission(msg: String) {
        val escaped = msg.replace("\\", "\\\\").replace("'", "\\'")
        val js = "window.onAndroidGpsPendingPermission && window.onAndroidGpsPendingPermission('$escaped');"
        mainHandler.post {
            webViewProvider()?.evaluateJavascript(js, null)
        }
    }

    private fun emitError(msg: String) {
        val escaped = msg.replace("\\", "\\\\").replace("'", "\\'")
        val js = "window.onAndroidGpsError && window.onAndroidGpsError('$escaped');"
        mainHandler.post {
            webViewProvider()?.evaluateJavascript(js, null)
        }
    }

    companion object {
        @Volatile
        private var activeBridgeRef: WeakReference<GpsBridge>? = null

        @Volatile
        private var pendingPermissionLocate: Boolean = false

        fun onLocationPermissionResult(granted: Boolean) {
            if (!pendingPermissionLocate) return
            pendingPermissionLocate = false
            val bridge = activeBridgeRef?.get() ?: return
            if (granted) {
                bridge.mainHandler.post { bridge.fetchLocationInternal() }
            } else {
                bridge.emitError("未授予定位权限")
            }
        }
    }
}
