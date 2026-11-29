package com.xxtcracked.neo.runtime

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Handler
import android.os.Looper
import android.webkit.PermissionRequest
import androidx.core.content.ContextCompat

/**
 * Coordinates Android runtime CAMERA permission with WebView [PermissionRequest]
 * so the ControlPanel QR scanner can directly open the rear camera via getUserMedia.
 */
object AndroidCameraPermissionHelper {
    private val mainHandler = Handler(Looper.getMainLooper())
    private var pendingRequest: PermissionRequest? = null

    @Volatile
    private var permissionRequester: (() -> Unit)? = null

    fun setPermissionRequester(handler: (() -> Unit)?) {
        permissionRequester = handler
    }

    fun handleWebPermissionRequest(context: Context, request: PermissionRequest) {
        mainHandler.post {
            val wantsVideo = PermissionRequest.RESOURCE_VIDEO_CAPTURE in request.resources
            if (!wantsVideo) {
                runCatching { request.deny() }
                return@post
            }

            val granted = ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.CAMERA,
            ) == PackageManager.PERMISSION_GRANTED
            if (granted) {
                runCatching {
                    request.grant(arrayOf(PermissionRequest.RESOURCE_VIDEO_CAPTURE))
                }
                return@post
            }

            pendingRequest?.let { old -> runCatching { old.deny() } }
            pendingRequest = request
            val requester = permissionRequester
            if (requester != null) {
                requester.invoke()
            } else {
                pendingRequest = null
                runCatching { request.deny() }
            }
        }
    }

    fun onPermissionResult(granted: Boolean) {
        mainHandler.post {
            val req = pendingRequest ?: return@post
            pendingRequest = null
            runCatching {
                if (granted) {
                    req.grant(arrayOf(PermissionRequest.RESOURCE_VIDEO_CAPTURE))
                } else {
                    req.deny()
                }
            }
        }
    }
}
