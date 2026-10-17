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
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.view.MotionEvent
import android.view.ViewConfiguration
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
import kotlin.math.abs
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
    private val navigationHandler = Handler(Looper.getMainLooper())
    private var navigationDeadline = 0L
    private var navigationUrl = ""
    private var navigationInFlight = false
    private var callbacksBlocked = false
    private var toolbarHidden = false
    private var touchDownX = 0f
    private var touchDownY = 0f
    private var touching = false
    private var touchScrolling = false
    private var pinchGesture = false
    private var flingUntil = 0L
    private var scrollIgnoreUntil = 0L
    private var scrollDirection = 0
    private var scrollDistance = 0f
    private val scrollThreshold = 15f * context.resources.displayMetrics.density
    private val touchSlop = ViewConfiguration.get(context).scaledTouchSlop
    private val navigationWatchdog = Runnable {
        if (!disposed && navigationInFlight) {
            // A redirect shares the original deadline, rather than buying
            // another twenty seconds for every onPageStarted callback.
            callbacksBlocked = true
            finishNavigation()
            try { web?.stopLoading() } catch (_: RuntimeException) {
            } catch (_: LinkageError) { }
            fail("网页加载超时，请检查网络后点击重试")
        }
    }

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
                view.setOnTouchListener { _, event ->
                    when (event.actionMasked) {
                        MotionEvent.ACTION_DOWN -> {
                            touchDownX = event.x; touchDownY = event.y
                            touching = true; touchScrolling = false; pinchGesture = false
                            flingUntil = 0L
                            resetScrollDirection()
                        }
                        MotionEvent.ACTION_POINTER_DOWN -> {
                            pinchGesture = true; touchScrolling = false; flingUntil = 0L
                            resetScrollDirection()
                        }
                        MotionEvent.ACTION_MOVE -> if (!pinchGesture && event.pointerCount == 1) {
                            val dy = abs(event.y - touchDownY)
                            if (dy > touchSlop && dy > abs(event.x - touchDownX)) touchScrolling = true
                        }
                        MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                            touching = false
                            flingUntil = if (touchScrolling && !pinchGesture &&
                                event.actionMasked == MotionEvent.ACTION_UP) SystemClock.uptimeMillis() + 1500L else 0L
                            touchScrolling = false
                        }
                    }
                    false // WebView still owns all page gestures and pinch zoom.
                }
                view.setOnScrollChangeListener { _, _, y, _, oldY ->
                    userScrolled(view, y, oldY)
                }
                view.addOnLayoutChangeListener { _, l, t, r, b, oldL, oldT, oldR, oldB ->
                    if (r - l != oldR - oldL || b - t != oldB - oldT) {
                        // Toolbar/IME resize can clamp scrollY programmatically.
                        // It must not immediately reverse the hide/show gesture.
                        scrollIgnoreUntil = SystemClock.uptimeMillis() + 48L
                        resetScrollDirection()
                    }
                }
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
            .put("toolbar_hidden", toolbarHidden)
            .toString()
        if (state != lastState) {
            lastState = state
            channel.invokeMethod("state", state)
        }
    }

    private fun fail(message: String) {
        callbacksBlocked = true
        finishNavigation()
        error = message
        progress = 100
        emit()
    }

    private fun beginNavigation(url: String) {
        finishNavigation()
        callbacksBlocked = false
        navigationInFlight = true
        navigationDeadline = SystemClock.uptimeMillis() + 20_000L
        navigationHandler.postAtTime(navigationWatchdog, navigationDeadline)
        error = ""
        title = ""
        progress = 0
        toolbarHidden = false
        touching = false; touchScrolling = false; flingUntil = 0L
        resetScrollDirection()
        if (BrowserUrlPolicy.allowed(url)) { currentUrl = url; navigationUrl = url }
        emit()
    }

    private fun resetScrollDirection() {
        scrollDirection = 0
        scrollDistance = 0f
    }

    private fun setToolbarHidden(hidden: Boolean) {
        if (toolbarHidden == hidden) return
        toolbarHidden = hidden
        resetScrollDirection()
        emit() // One bridge event per threshold crossing, never per scroll frame.
    }

    private fun userScrolled(view: WebView, y: Int, oldY: Int) {
        val now = SystemClock.uptimeMillis()
        if (!isCurrent(view) || navigationInFlight || callbacksBlocked || pinchGesture ||
            now < scrollIgnoreUntil || !(touching && touchScrolling || now < flingUntil)) return
        val delta = y - oldY
        if (delta == 0) return
        if (y <= 0) { setToolbarHidden(false); return }
        val direction = if (delta > 0) 1 else -1
        if (scrollDirection != direction) {
            scrollDirection = direction
            scrollDistance = 0f
        }
        scrollDistance += abs(delta).toFloat()
        if (scrollDistance >= scrollThreshold) setToolbarHidden(direction > 0)
    }

    private fun finishNavigation() {
        navigationHandler.removeCallbacks(navigationWatchdog)
        navigationInFlight = false
        navigationDeadline = 0L
    }

    private fun navigate(url: String) {
        if (!BrowserUrlPolicy.allowed(url)) {
            fail("仅支持不含账号密码的 HTTP 或 HTTPS 网页链接")
            return
        }
        val view = createWeb() ?: return
        beginNavigation(url)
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
                    if (canGoBack) { beginNavigation(currentUrl); web?.goBack() }
                    result.success(canGoBack)
                }
                "navigate" -> {
                    navigate(call.argument<String>("url").orEmpty())
                    result.success(null)
                }
                "reload" -> {
                    val target = currentUrl.ifEmpty { requestedUrl }
                    if (web == null) navigate(target) else {
                        beginNavigation(target)
                        web?.reload()
                    }
                    result.success(null)
                }
                "stop" -> {
                    callbacksBlocked = true
                    finishNavigation()
                    web?.stopLoading()
                    progress = 100
                    emit()
                    result.success(null)
                }
                "show_toolbar" -> {
                    setToolbarHidden(false)
                    resetScrollDirection()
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
            if (BrowserUrlPolicy.allowed(request.url.toString())) {
                if (request.isForMainFrame && request.hasGesture() && !request.isRedirect) {
                    beginNavigation(request.url.toString())
                }
                // Late renderer redirects must not restart a failed request.
                return request.isForMainFrame && callbacksBlocked
            }
            // Search sites often try their own app scheme automatically. Block
            // the handoff, but never turn a healthy web page into a full-screen
            // failure or restart the original search to handle that attempt.
            return true
        }

        @Deprecated("Legacy WebView compatibility")
        override fun shouldOverrideUrlLoading(view: WebView, url: String): Boolean {
            if (!isCurrent(view)) return true
            if (BrowserUrlPolicy.allowed(url)) return callbacksBlocked
            return true
        }

        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
            if (BrowserUrlPolicy.allowed(request.url.toString())) return null
            return WebResourceResponse("text/plain", "UTF-8", 403, "Blocked", emptyMap(),
                ByteArrayInputStream(ByteArray(0)))
        }

        override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {
            if (!isCurrent(view)) return
            if (callbacksBlocked) return
            if (!BrowserUrlPolicy.allowed(url)) { view.stopLoading(); return }
            if (!navigationInFlight) beginNavigation(url)
            navigationUrl = url
            currentUrl = url
            title = ""
            error = ""
            progress = 0
            emit()
        }

        override fun onPageFinished(view: WebView, url: String) {
            // SPA history.replaceState may change the address before this
            // callback. Compare the actual main document, not its display URL.
            if (!acceptCallbacks(view) || !BrowserUrlPolicy.allowed(url) || url != navigationUrl) return
            finishNavigation()
            progress = 100
            emit()
        }

        override fun onPageCommitVisible(view: WebView, url: String) {
            if (!acceptCallbacks(view) || !BrowserUrlPolicy.allowed(url)) return
            // A committed, visible main document is a usable page even when
            // trackers never finish or SPA history rewrites its display URL.
            if (url == navigationUrl || url == view.url || url == currentUrl) {
                finishNavigation()
                progress = 100
                emit()
            }
        }

        override fun onScaleChanged(view: WebView, oldScale: Float, newScale: Float) {
            if (!isCurrent(view)) return
            pinchGesture = true; touchScrolling = false; flingUntil = 0L
            resetScrollDirection()
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String, isReload: Boolean) {
            if (!acceptCallbacks(view)) return
            if (BrowserUrlPolicy.allowed(url)) currentUrl = url
            emit()
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (!acceptCallbacks(view)) return
            if (request.isForMainFrame && BrowserUrlPolicy.allowed(request.url.toString()))
                fail("网页加载失败，请检查网络后重试")
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            if (!acceptCallbacks(view)) return
            if (request.isForMainFrame) fail("网页暂时无法访问（${response.statusCode}），请稍后重试")
        }

        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, ssl: SslError) {
            handler.cancel()
            if (acceptCallbacks(view) && ssl.url == currentUrl) fail("网页安全证书验证失败，已停止访问")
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
            if (!acceptCallbacks(view)) return
            if (!navigationInFlight && newProgress < 100) return
            // Bound bridge traffic; the native browser still renders every frame.
            if (newProgress == 100 || kotlin.math.abs(newProgress - progress) >= 3) {
                progress = newProgress
                if (newProgress == 100) finishNavigation()
                emit(throttleProgress = newProgress != 100)
            }
        }
        override fun onReceivedTitle(view: WebView, value: String?) {
            if (acceptCallbacks(view)) { title = value.orEmpty(); emit() }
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
    private fun acceptCallbacks(view: WebView): Boolean = isCurrent(view) && !callbacksBlocked

    private fun applyLifecycle() {
        if (active && foreground) web?.onResume() else web?.onPause()
        // pauseTimers() affects every WebView in the process; deliberately avoid it.
    }

    private fun destroyWeb() {
        callbacksBlocked = true
        finishNavigation()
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
        finishNavigation()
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
