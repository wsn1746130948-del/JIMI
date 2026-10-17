package com.jimi.liquidglass

import android.app.Activity
import android.app.Application
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import android.net.Uri
import android.net.http.SslError
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.webkit.ClientCertRequest
import android.webkit.GeolocationPermissions
import android.webkit.HttpAuthHandler
import android.webkit.PermissionRequest
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.StandardMessageCodec
import io.flutter.plugin.platform.PlatformView
import io.flutter.plugin.platform.PlatformViewFactory
import java.io.ByteArrayInputStream
import org.json.JSONObject

class EmbeddedBrowserFactory(
    private val messenger: BinaryMessenger,
    private val activity: () -> Activity?,
) : PlatformViewFactory(StandardMessageCodec.INSTANCE) {
    override fun create(context: Context, viewId: Int, args: Any?): PlatformView =
        EmbeddedBrowserView(context, messenger, viewId, args as? Map<*, *>, activity())
}

/** One lazy system WebView, not a downloaded browser or a JavaScript/native bridge. */
private class EmbeddedBrowserView(
    private val context: Context,
    messenger: BinaryMessenger,
    viewId: Int,
    args: Map<*, *>?,
    private val owner: Activity?,
) : PlatformView, MethodChannel.MethodCallHandler, Application.ActivityLifecycleCallbacks {
    private val root = FrameLayout(context)
    private val channel = MethodChannel(messenger, "jimi/embedded_browser/$viewId")
    private var web: WebView? = null
    private var disposed = false
    private var active = true
    private var foreground = true
    private var dark = false
    private var color = Color.WHITE
    private var requestedUrl = ""
    private var currentUrl = ""
    private var title = ""
    private var error = ""
    private var progress = 0
    private var lastState = ""
    private var lastProgressAt = 0L
    private val pendingProgress = Runnable { emit() }

    init {
        applyColor(args?.get("bgcolor") as? String)
        channel.setMethodCallHandler(this)
        owner?.application?.registerActivityLifecycleCallbacks(this)
        // Start only after Dart installs its state listener and sends configure.
    }

    override fun getView(): View = root

    private fun applyColor(value: String?) {
        color = try { Color.parseColor(value ?: "#FFFFFF") } catch (_: IllegalArgumentException) {
            if (dark) Color.rgb(20, 22, 26) else Color.WHITE
        }
        root.setBackgroundColor(color)
        web?.setBackgroundColor(color)
    }

    @Suppress("DEPRECATION", "SetJavaScriptEnabled")
    private fun createWeb(): WebView? {
        if (disposed) return null
        web?.let { return it }
        return try {
            WebView(context).also { view ->
                web = view
                view.setBackgroundColor(color)
                view.settings.apply {
                    javaScriptEnabled = true
                    domStorageEnabled = true
                    databaseEnabled = false
                    allowFileAccess = false
                    allowContentAccess = false
                    allowFileAccessFromFileURLs = false
                    allowUniversalAccessFromFileURLs = false
                    mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
                    cacheMode = WebSettings.LOAD_NO_CACHE
                    javaScriptCanOpenWindowsAutomatically = false
                    setSupportMultipleWindows(false)
                    setGeolocationEnabled(false)
                    mediaPlaybackRequiresUserGesture = true
                    builtInZoomControls = true
                    displayZoomControls = false
                    useWideViewPort = true
                    loadWithOverviewMode = true
                    if (Build.VERSION.SDK_INT >= 26) safeBrowsingEnabled = true
                    if (Build.VERSION.SDK_INT >= 33) isAlgorithmicDarkeningAllowed = dark
                }
                view.webViewClient = BrowserClient()
                view.webChromeClient = ChromeClient()
                view.setDownloadListener { _, _, _, _, _ ->
                    fail("暂不支持网页文件下载，请在系统浏览器中下载")
                }
                root.addView(view, FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
                applyLifecycle()
            }
        } catch (_: RuntimeException) {
            destroyWeb()
            fail("系统网页组件不可用，请更新系统 WebView 后重试")
            null
        } catch (_: LinkageError) {
            // A missing/broken vendor WebView must not bring down the app.
            destroyWeb()
            fail("系统网页组件不可用，请更新系统 WebView 后重试")
            null
        }
    }

    private fun emit(throttleProgress: Boolean = false) {
        if (disposed) return
        val now = SystemClock.uptimeMillis()
        if (throttleProgress && now - lastProgressAt < 100) {
            root.removeCallbacks(pendingProgress)
            root.postDelayed(pendingProgress, 100 - (now - lastProgressAt))
            return
        }
        root.removeCallbacks(pendingProgress)
        lastProgressAt = now
        val state = JSONObject()
            .put("url", currentUrl)
            .put("title", title.take(256))
            .put("progress", progress.coerceIn(0, 100) / 100.0)
            .put("can_go_back", web?.canGoBack() == true)
            .put("error", error)
            .toString()
        if (state != lastState) {
            lastState = state
            channel.invokeMethod("state", state)
        }
    }

    private fun fail(message: String) {
        error = message
        progress = 100
        emit()
    }

    private fun navigate(url: String) {
        if (!BrowserUrlPolicy.allowed(url)) {
            fail("仅支持不含账号密码的 HTTP 或 HTTPS 网页链接")
            return
        }
        val view = createWeb() ?: return
        error = ""
        title = ""
        progress = 0
        currentUrl = url
        emit()
        view.loadUrl(url)
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        if (disposed) {
            result.error("browser_disposed", "Browser is closed", null)
            return
        }
        try {
            when (call.method) {
                "configure" -> {
                    val data = call.arguments as? Map<*, *> ?: emptyMap<Any, Any>()
                    dark = data["dark"] == true
                    active = data["active"] != false
                    applyColor(data["bgcolor"] as? String)
                    if (Build.VERSION.SDK_INT >= 33) web?.settings?.isAlgorithmicDarkeningAllowed = dark
                    applyLifecycle()
                    val next = data["url"] as? String ?: ""
                    if (next != requestedUrl) {
                        requestedUrl = next
                        navigate(next)
                    } else emit()
                    result.success(null)
                }
                "go_back" -> {
                    val canGoBack = web?.canGoBack() == true
                    if (canGoBack) { error = ""; web?.goBack() }
                    result.success(canGoBack)
                }
                "navigate" -> {
                    navigate(call.argument<String>("url").orEmpty())
                    result.success(null)
                }
                "reload" -> {
                    val target = currentUrl.ifEmpty { requestedUrl }
                    if (web == null) navigate(target) else {
                        error = ""
                        progress = 0
                        emit()
                        web?.reload()
                    }
                    result.success(null)
                }
                "stop" -> {
                    web?.stopLoading()
                    progress = 100
                    emit()
                    result.success(null)
                }
                else -> result.notImplemented()
            }
        } catch (_: RuntimeException) {
            fail("网页暂时无法加载，请重试")
            result.error("browser_operation", "WebView operation failed", null)
        } catch (_: LinkageError) {
            destroyWeb()
            fail("系统网页组件不可用，请更新系统 WebView 后重试")
            result.error("browser_unavailable", "WebView provider failed", null)
        }
    }

    private inner class BrowserClient : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            if (!isCurrent(view)) return true
            if (BrowserUrlPolicy.allowed(request.url.toString())) return false
            if (request.isForMainFrame) fail("已阻止外部应用跳转或不安全的网页链接")
            return true
        }

        @Deprecated("Legacy WebView compatibility")
        override fun shouldOverrideUrlLoading(view: WebView, url: String): Boolean {
            if (!isCurrent(view)) return true
            if (BrowserUrlPolicy.allowed(url)) return false
            fail("已阻止外部应用跳转或不安全的网页链接")
            return true
        }

        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
            if (BrowserUrlPolicy.allowed(request.url.toString())) return null
            return WebResourceResponse("text/plain", "UTF-8", 403, "Blocked", emptyMap(),
                ByteArrayInputStream(ByteArray(0)))
        }

        override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {
            if (!isCurrent(view)) return
            if (!BrowserUrlPolicy.allowed(url)) { view.stopLoading(); return }
            currentUrl = url
            title = ""
            error = ""
            progress = 0
            emit()
        }

        override fun onPageFinished(view: WebView, url: String) {
            if (!isCurrent(view)) return
            if (BrowserUrlPolicy.allowed(url)) currentUrl = url
            progress = 100
            emit()
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String, isReload: Boolean) {
            if (!isCurrent(view)) return
            if (BrowserUrlPolicy.allowed(url)) currentUrl = url
            emit()
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (!isCurrent(view)) return
            if (request.isForMainFrame) fail("网页加载失败，请检查网络后重试")
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            if (!isCurrent(view)) return
            if (request.isForMainFrame) fail("网页暂时无法访问（${response.statusCode}），请稍后重试")
        }

        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, ssl: SslError) {
            handler.cancel()
            if (isCurrent(view) && ssl.url == currentUrl) fail("网页安全证书验证失败，已停止访问")
        }

        override fun onReceivedHttpAuthRequest(view: WebView, handler: HttpAuthHandler, host: String, realm: String) {
            handler.cancel()
        }

        override fun onReceivedClientCertRequest(view: WebView, request: ClientCertRequest) {
            request.cancel()
        }

        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            if (!isCurrent(view)) return true
            destroyWeb()
            fail("网页进程已关闭，点击刷新重新加载")
            return true
        }
    }

    private inner class ChromeClient : WebChromeClient() {
        override fun onProgressChanged(view: WebView, newProgress: Int) {
            if (!isCurrent(view)) return
            // Bound bridge traffic; the native browser still renders every frame.
            if (newProgress == 100 || kotlin.math.abs(newProgress - progress) >= 3) {
                progress = newProgress
                emit(throttleProgress = newProgress != 100)
            }
        }
        override fun onReceivedTitle(view: WebView, value: String?) {
            if (isCurrent(view)) { title = value.orEmpty(); emit() }
        }
        override fun onPermissionRequest(request: PermissionRequest) { request.deny() }
        override fun onGeolocationPermissionsShowPrompt(origin: String, callback: GeolocationPermissions.Callback) {
            callback.invoke(origin, false, false)
        }
        override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
            callback.onReceiveValue(null)
            return true
        }
    }

    private fun isCurrent(view: WebView): Boolean = !disposed && web === view

    private fun applyLifecycle() {
        if (active && foreground) web?.onResume() else web?.onPause()
        // pauseTimers() affects every WebView in the process; deliberately avoid it.
    }

    private fun destroyWeb() {
        val view = web ?: return
        web = null
        root.removeView(view)
        try {
            view.stopLoading()
            view.webChromeClient = null
            view.webViewClient = WebViewClient()
            view.onPause()
            view.removeAllViews()
            view.destroy()
        } catch (_: RuntimeException) { /* Renderer can already have died. */
        } catch (_: LinkageError) { /* Broken vendor WebView during cleanup. */ }
        // Do not clear global cookies, DOM storage or another component's cache.
    }

    override fun dispose() {
        if (disposed) return
        disposed = true
        root.removeCallbacks(pendingProgress)
        channel.setMethodCallHandler(null)
        owner?.application?.unregisterActivityLifecycleCallbacks(this)
        destroyWeb()
    }
    override fun onActivityPaused(activity: Activity) { if (activity === owner) { foreground = false; applyLifecycle() } }
    override fun onActivityResumed(activity: Activity) { if (activity === owner) { foreground = true; applyLifecycle() } }
    override fun onActivityDestroyed(activity: Activity) { if (activity === owner) dispose() }
    override fun onActivityCreated(activity: Activity, state: Bundle?) = Unit
    override fun onActivityStarted(activity: Activity) = Unit
    override fun onActivityStopped(activity: Activity) = Unit
    override fun onActivitySaveInstanceState(activity: Activity, state: Bundle) = Unit
}
