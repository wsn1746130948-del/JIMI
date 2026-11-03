package com.jimi.liquidglass

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.webkit.CookieManager
import android.webkit.GeolocationPermissions
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import java.io.ByteArrayInputStream
import java.io.File
import java.util.UUID

/** Only the verified, installed HTML pack is visible to this WebView. */
internal class FunctionFiles(context: Context, rootPath: String, val origin: String) {
    val root = File(rootPath).canonicalFile

    init {
        val internal = context.filesDir.canonicalFile
        require(root.isDirectory && root.path.startsWith(internal.path + File.separator))
        val relative = root.relativeTo(internal).invariantSeparatorsPath
        require(Regex("(?:.*/)?function_library/[0-9a-f]{64}/packages/[0-9a-f]{64}").matches(relative))
    }

    fun resolve(path: String): File? {
        if (path.isEmpty() || path.startsWith("/") || path.contains('\\') || path.contains('\u0000') ||
            path.split('/').any { it.startsWith(".") }) return null
        return try {
            val file = File(root, path).canonicalFile
            file.takeIf { it.isFile && it.path.startsWith(root.path + File.separator) && it.length() <= 8 * 1024 * 1024 }
        } catch (_: java.io.IOException) { null }
    }

    fun allows(uri: Uri): Boolean = uri.scheme == "https" && uri.host == origin &&
        uri.port == -1 && uri.userInfo == null

    fun response(uri: Uri): WebResourceResponse {
        val headers = mapOf(
            "Cache-Control" to "no-store",
            "X-Content-Type-Options" to "nosniff",
            // CSP sandbox gives the document an opaque origin. Local ES
            // modules/fonts/JSON may still load without granting host storage.
            "Access-Control-Allow-Origin" to "*",
            "Content-Security-Policy" to "default-src 'self'; script-src 'self' 'unsafe-inline'; " +
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; " +
                "connect-src 'self'; media-src 'self' blob:; frame-src 'none'; worker-src 'none'; " +
                "form-action 'none'; base-uri 'none'; object-src 'none'; sandbox allow-scripts"
        )
        val file = if (allows(uri)) resolve(uri.path.orEmpty().removePrefix("/")) else null
        val mime = when (file?.extension?.lowercase()) {
            "html", "htm" -> "text/html"
            "js", "mjs" -> "text/javascript"
            "css" -> "text/css"
            "json" -> "application/json"
            "txt" -> "text/plain"
            "png" -> "image/png"
            "jpg", "jpeg" -> "image/jpeg"
            "webp" -> "image/webp"
            "gif" -> "image/gif"
            "svg" -> "image/svg+xml"
            "ico" -> "image/x-icon"
            "woff" -> "font/woff"
            "woff2" -> "font/woff2"
            "ttf" -> "font/ttf"
            "otf" -> "font/otf"
            else -> null
        }
        return if (file != null && mime != null) {
            try { WebResourceResponse(mime, "UTF-8", 200, "OK", headers, file.inputStream()) }
            catch (_: java.io.IOException) { denied(headers) }
        } else denied(headers)
    }

    private fun denied(headers: Map<String, String>) =
        WebResourceResponse("text/plain", "UTF-8", 404, "Not Found", headers, ByteArrayInputStream(byteArrayOf()))
}

class NativeFunctionActivity : Activity() {
    private var web: WebView? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = intent.getStringExtra("root") ?: return finish()
        val entry = intent.getStringExtra("entry") ?: return finish()
        val files = try {
            FunctionFiles(this, root, "f-" + UUID.randomUUID().toString() + ".jimi-function.invalid")
        } catch (_: Exception) { return finish() }
        if (files.resolve(entry)?.extension?.lowercase() !in setOf("html", "htm")) return finish()
        val layout = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Color.WHITE) }
        if (android.os.Build.VERSION.SDK_INT >= 30) {
            window.setDecorFitsSystemWindows(false)
            layout.setOnApplyWindowInsetsListener { view, insets ->
                val bounds = insets.getInsets(android.view.WindowInsets.Type.systemBars() or
                    android.view.WindowInsets.Type.displayCutout() or android.view.WindowInsets.Type.ime())
                view.setPadding(bounds.left, bounds.top, bounds.right, bounds.bottom)
                insets
            }
        } else layout.fitsSystemWindows = true
        val header = LinearLayout(this).apply {
            gravity = android.view.Gravity.CENTER_VERTICAL
            setPadding(8, 0, 12, 0)
        }
        header.addView(Button(this).apply { text = "返回"; setOnClickListener { finish() } })
        header.addView(TextView(this).apply {
            text = intent.getStringExtra("name").orEmpty().take(40)
            textSize = 18f
            setTextColor(Color.BLACK)
            setPadding(12, 0, 0, 0)
        }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        layout.addView(header)
        val viewer = WebView(this)
        web = viewer
        viewer.settings.apply {
            javaScriptEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            domStorageEnabled = false
            databaseEnabled = false
            javaScriptCanOpenWindowsAutomatically = false
            setSupportMultipleWindows(false)
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            cacheMode = WebSettings.LOAD_NO_CACHE
            blockNetworkLoads = true
            setGeolocationEnabled(false)
            mediaPlaybackRequiresUserGesture = true
            setSaveFormData(false)
        }
        val cookies = CookieManager.getInstance()
        cookies.setAcceptThirdPartyCookies(viewer, false)
        viewer.setDownloadListener { _, _, _, _, _ -> }
        viewer.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(request: PermissionRequest) { request.deny() }
            override fun onGeolocationPermissionsShowPrompt(origin: String?, callback: GeolocationPermissions.Callback?) {
                callback?.invoke(origin, false, false)
            }
        }
        viewer.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
                !files.allows(request.url)
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse =
                files.response(request.url)
        }
        layout.addView(viewer, LinearLayout.LayoutParams(-1, 0, 1f))
        setContentView(layout)
        viewer.loadUrl("https://" + files.origin + "/" + entry.split('/').joinToString("/") { Uri.encode(it) })
    }

    override fun onStop() {
        super.onStop()
        web?.apply { stopLoading(); loadUrl("about:blank") }
        if (!isChangingConfigurations) finish()
    }

    override fun onDestroy() {
        web?.apply {
            stopLoading()
            (parent as? android.view.ViewGroup)?.removeView(this)
            removeAllViews()
            destroy()
        }
        web = null
        super.onDestroy()
    }

    companion object {
        @JvmStatic fun open(activity: Activity?, args: Map<*, *>): Map<String, Any> {
            require(activity != null && !activity.isFinishing && !activity.isDestroyed)
            val root = args["root"] as? String ?: throw IllegalArgumentException()
            val entry = args["entry"] as? String ?: throw IllegalArgumentException()
            val files = FunctionFiles(activity, root, "validation.jimi-function.invalid")
            require(files.resolve(entry)?.extension?.lowercase() in setOf("html", "htm"))
            activity.startActivity(Intent(activity, NativeFunctionActivity::class.java)
                .putExtra("root", files.root.path).putExtra("entry", entry)
                .putExtra("name", (args["name"] as? String).orEmpty().take(40)))
            return mapOf("opened" to true)
        }
    }
}
