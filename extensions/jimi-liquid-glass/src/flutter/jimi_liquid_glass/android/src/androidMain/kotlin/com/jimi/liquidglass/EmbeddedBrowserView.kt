// 维护说明（职责与约束）
// 持有 Android WebView 的平台视图实现，统一导航、滚动、输入法、视频以及工具栏状态。
// 网页加载进度和原生动画优先留在本层；往返 Python 的事件只用于页面操作和业务状态。
// 离开页面时应解除监听并销毁 WebView，避免旧页面回调重新触发加载或留下 Activity 引用。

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
import android.webkit.ConsoleMessage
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
import java.util.UUID
import java.util.Locale
import java.lang.ref.WeakReference

/** Dedicated players may hide their <video> in a frame or use CSS fullscreen
 * without WebChromeClient's custom-view callback. Never classify result lists
 * or arbitrary sites merely because their query contains a video URL.
 */
internal fun isBaiduVideoDocument(url: String): Boolean {
    if (!BrowserUrlPolicy.allowed(url)) return false
    return try {
        val uri = Uri.parse(url)
        val host = uri.host.orEmpty().lowercase(Locale.ROOT)
        if (host != "baidu.com" && !host.endsWith(".baidu.com")) return false
        val path = uri.path.orEmpty().trimEnd('/')
        val hasVideo = listOf("vid", "nid").any { key ->
            val value = uri.getQueryParameter(key).orEmpty().removePrefix("sv_")
            value.length in 4..24 && value.all { it in '0'..'9' }
        }
        when {
            host == "haokan.baidu.com" && path == "/v" -> hasVideo
            host == "sv.baidu.com" && path == "/videoui/page/videoland" -> true
            path == "/video/page" -> hasVideo
            path == "/sf/vsearch" -> hasVideo && uri.getQueryParameter("pd")
                ?.lowercase(Locale.ROOT) in listOf("videopage", "video_page")
            else -> false
        }
    } catch (_: RuntimeException) { false }
}

class EmbeddedBrowserFactory(
    private val messenger: BinaryMessenger,
    private val activity: () -> Activity?,
) : PlatformViewFactory(StandardMessageCodec.INSTANCE) {
    override fun create(context: Context, viewId: Int, args: Any?): PlatformView =
        EmbeddedBrowserView(context, messenger, viewId, args as? Map<*, *>, activity())
}

/** One lazy system WebView, not a downloaded browser or a JavaScript/native bridge. */
private class EmbeddedBrowserView(
    context: Context,
    messenger: BinaryMessenger,
    viewId: Int,
    args: Map<*, *>?,
    owner: Activity?,
) : PlatformView, MethodChannel.MethodCallHandler {
    private val channel = MethodChannel(messenger, "jimi/embedded_browser/$viewId")
    private val session = BrowserSession(context, owner,
        initialBackground = args?.get("bgcolor") as? String,
        feedVideo = args?.get("feedVideo") == true,
        simplifySearchChrome = true) { state ->
        channel.invokeMethod("state", state.toString())
    }
    init { channel.setMethodCallHandler(this) }
    override fun getView(): View = session.view
    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) = session.onMethodCall(call, result)
    override fun dispose() { channel.setMethodCallHandler(null); session.dispose() }
}

/** Shared safe navigation core. The standalone Activity does not use a Flutter
 * platform view, channel callbacks, or Python for rendering/scrolling/loading.
 */
internal class BrowserSession(
    private val context: Context,
    private val owner: Activity?,
    private val keepVisibleOnFailure: Boolean = false,
    initialBackground: String? = null,
    private val observeMedia: Boolean = false,
    private val simplifySearchChrome: Boolean = false,
    private val feedVideo: Boolean = false,
    private val onShowFullscreen: ((View, WebChromeClient.CustomViewCallback) -> Unit)? = null,
    private val onHideFullscreen: (() -> Unit)? = null,
    private val listener: (JSONObject) -> Unit,
) : Application.ActivityLifecycleCallbacks {
    private val root = FrameLayout(context)
    val view: FrameLayout get() = root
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
    private var hasDocument = false
    private var warning = ""
    private var warningSequence = 0
    private val instance = UUID.randomUUID().toString().take(8)
    private val diagnostics = java.util.ArrayDeque<String>()
    private var lastState = ""
    private var lastProgressAt = 0L
    private val pendingProgress = Runnable { emit() }
    private val navigationHandler = Handler(Looper.getMainLooper())
    private var navigationDeadline = 0L
    private var navigationUrl = ""
    private var navigationInFlight = false
    private var callbacksBlocked = false
    private var toolbarHidden = false
    private var inlineVideoPlaying = false
    private var mediaNonce = UUID.randomUUID().toString()
    private var installedMediaNonce = ""
    private var installedSearchChromeKey = ""
    private var fullscreenCallback: WebChromeClient.CustomViewCallback? = null
    private var fullscreenSource: WebView? = null
    private val releasedFullscreenCallbacks = ArrayList<WeakReference<WebChromeClient.CustomViewCallback>>()
    private val videoPlaying get() = inlineVideoPlaying || fullscreenCallback != null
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
        applyColor(initialBackground)
        owner?.application?.registerActivityLifecycleCallbacks(this)
        // Start only after Dart installs its state listener and sends configure.
    }

    fun diagnosticEvents(): List<String> = diagnostics.toList()

    private fun trace(reason: String, url: String = currentUrl) {
        val host = try { Uri.parse(url).host.orEmpty().take(128) } catch (_: RuntimeException) { "" }
        if (diagnostics.size >= 32) diagnostics.removeFirst()
        diagnostics.addLast("$instance:$reason:$host") // Never query strings, paths, cookies or page content.
    }

    private inline fun <T> operation(fallback: T, action: () -> T): T = try {
        action()
    } catch (_: RuntimeException) {
        fail("网页暂时无法操作，请重试")
        fallback
    } catch (_: LinkageError) {
        // A provider error is not permission to destroy an existing document
        // or silently create another WebView. Explicit retry is the recovery.
        fail("系统网页组件不可用，请更新系统 WebView 后重试")
        fallback
    }

    private fun applyColor(value: String?) {
        color = try { Color.parseColor(value ?: "#FFFFFF") } catch (_: IllegalArgumentException) {
            if (dark) Color.rgb(20, 22, 26) else Color.WHITE
        }
        root.setBackgroundColor(color)
        web?.setBackgroundColor(color)
    }

    @Suppress("DEPRECATION", "SetJavaScriptEnabled")
    private fun createWeb(): WebView? {
        // 延迟创建并保持单实例；禁本地文件/内容、混合内容、新窗口及自动播放，权限回调另行拒绝。
        if (disposed) return null
        web?.let { return it }
        return try {
            WebView(context).also { view ->
                web = view
                trace("create")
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
                    cacheMode = if (keepVisibleOnFailure) WebSettings.LOAD_DEFAULT else WebSettings.LOAD_NO_CACHE
                    javaScriptCanOpenWindowsAutomatically = false
                    setSupportMultipleWindows(false)
                    setGeolocationEnabled(false)
                    mediaPlaybackRequiresUserGesture = !feedVideo
                    builtInZoomControls = true
                    displayZoomControls = false
                    useWideViewPort = true
                    loadWithOverviewMode = true
                    if (Build.VERSION.SDK_INT >= 26) safeBrowsingEnabled = true
                    if (Build.VERSION.SDK_INT >= 33) isAlgorithmicDarkeningAllowed = dark
                }
                view.webViewClient = BrowserClient()
                view.webChromeClient = ChromeClient(view)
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
        // 百毫秒节流只限制桥接进度事件，不限制 WebView 绘制；去重后发送，日志只留有界主机名。
        if (disposed) return
        val now = SystemClock.uptimeMillis()
        if (throttleProgress && now - lastProgressAt < 100) {
            root.removeCallbacks(pendingProgress)
            root.postDelayed(pendingProgress, 100 - (now - lastProgressAt))
            return
        }
        root.removeCallbacks(pendingProgress)
        lastProgressAt = now
        // Reporting a provider failure must not call that same broken API
        // again through fail()->emit() and escape the public safety boundary.
        val canGoBack = try { web?.canGoBack() == true }
            catch (_: RuntimeException) { false }
            catch (_: LinkageError) { false }
        val state = JSONObject()
            .put("url", currentUrl)
            .put("title", title.take(256))
            .put("progress", progress.coerceIn(0, 100) / 100.0)
            .put("can_go_back", canGoBack)
            .put("error", error)
            .put("toolbar_hidden", toolbarHidden)
            .put("video_playing", videoPlaying)
            .put("video_page", observeMedia && error.isEmpty() && warning.isEmpty() &&
                isBaiduVideoDocument(currentUrl))
            .put("has_document", hasDocument)
            .put("warning", warning)
            .put("warning_sequence", warningSequence)
        if (state.toString() != lastState) {
            lastState = state.toString()
            listener(state)
        }
    }

    private fun fail(message: String) {
        callbacksBlocked = true
        finishNavigation()
        trace("error")
        if (keepVisibleOnFailure && hasDocument) {
            warning = message
            warningSequence++
            error = ""
        } else error = message
        progress = 100
        emit()
    }

    private fun beginNavigation(url: String) {
        // 显式新导航重置文档 nonce 和截止时间，重定向沿用此预算，不允许无限延长看门狗。
        finishNavigation()
        resetMediaDocument()
        callbacksBlocked = false
        navigationInFlight = true
        navigationDeadline = SystemClock.uptimeMillis() + 20_000L
        navigationHandler.postAtTime(navigationWatchdog, navigationDeadline)
        error = ""
        warning = ""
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

    fun navigate(url: String) {
        operation(Unit) {
            if (!BrowserUrlPolicy.allowed(url)) {
                fail("仅支持不含账号密码的 HTTP 或 HTTPS 网页链接")
                return@operation
            }
            val view = createWeb() ?: return@operation
            trace("navigate", url)
            beginNavigation(url)
            view.loadUrl(url)
        }
    }

    fun configure(url: String, dark: Boolean, bgcolor: String, active: Boolean = true) {
        // 主题/可见性更新不等于重新搜索；只有入口 URL 变化才 navigate，保留当前网页和历史。
        operation(Unit) {
            this.dark = dark
            this.active = active
            applyColor(bgcolor)
            if (Build.VERSION.SDK_INT >= 33) web?.settings?.isAlgorithmicDarkeningAllowed = dark
            applyLifecycle()
            if (url != requestedUrl) { requestedUrl = url; navigate(url) } else emit()
        }
    }

    fun goBackPage(): Boolean {
        return operation(false) {
            val available = web?.canGoBack() == true
            if (available) { trace("back"); beginNavigation(currentUrl); web?.goBack() }
            available
        }
    }

    fun reloadPage() {
        operation(Unit) {
            val target = currentUrl.ifEmpty { requestedUrl }
            trace("explicit_reload", target)
            if (web == null || !BrowserUrlPolicy.allowed(web?.url.orEmpty())) navigate(target)
            else { beginNavigation(target); web?.reload() }
        }
    }

    fun showToolbar() { setToolbarHidden(false); resetScrollDirection() }
    fun setPageActive(enabled: Boolean) { active = enabled; operation(Unit) { applyLifecycle() } }

    /** Browser back exits the video first, rather than navigating its document. */
    fun exitFullscreen(): Boolean {
        // 先清全屏所有权再回调宿主/提供方，支持回调重入且每个 CustomViewCallback 只释放一次。
        val callback = fullscreenCallback ?: return false
        fullscreenCallback = null
        fullscreenSource = null
        // Let the host observe the new playback state before removing its video
        // overlay and restoring chrome. Never retain a callback during reentry.
        emit()
        try { onHideFullscreen?.invoke() }
        catch (_: RuntimeException) { }
        catch (_: LinkageError) { }
        releaseFullscreen(callback)
        return true
    }

    private fun releaseFullscreen(callback: WebChromeClient.CustomViewCallback) {
        if (wasFullscreenReleased(callback)) return
        releasedFullscreenCallbacks.add(WeakReference(callback))
        try { callback.onCustomViewHidden() }
        catch (_: RuntimeException) { }
        catch (_: LinkageError) { }
    }

    private fun wasFullscreenReleased(callback: WebChromeClient.CustomViewCallback): Boolean {
        var released = false
        val entries = releasedFullscreenCallbacks.iterator()
        while (entries.hasNext()) {
            val value = entries.next().get()
            if (value == null) entries.remove()
            else if (value === callback) released = true
        }
        return released
    }

    private fun showFullscreen(source: WebView, view: View, callback: WebChromeClient.CustomViewCallback) {
        if (fullscreenCallback === callback) return
        if (!isCurrent(source) || callbacksBlocked || !active || !foreground ||
            onShowFullscreen == null || onHideFullscreen == null || fullscreenCallback != null ||
            wasFullscreenReleased(callback)) {
            releaseFullscreen(callback)
            return
        }
        fullscreenCallback = callback
        fullscreenSource = source
        emit()
        try { onShowFullscreen.invoke(view, callback) }
        catch (_: RuntimeException) { exitFullscreen() }
        catch (_: LinkageError) { exitFullscreen() }
    }

    private fun resetMediaDocument() {
        inlineVideoPlaying = false
        installedMediaNonce = ""
        installedSearchChromeKey = ""
        mediaNonce = UUID.randomUUID().toString()
        exitFullscreen()
    }

    private fun installSearchChrome(view: WebView, refresh: Boolean = false) {
        if (!simplifySearchChrome || !acceptCallbacks(view) || !hasDocument ||
            navigationInFlight || !active || !foreground) return
        val enabled = BaiduSearchChrome.appliesTo(currentUrl)
        // Never inject into an unrelated document. On an in-document route
        // change, run once more to remove our own stylesheet and root marker.
        if (!enabled && installedSearchChromeKey.isEmpty()) return
        val key = "$mediaNonce:$enabled"
        if (!refresh && key == installedSearchChromeKey) return
        try {
            view.evaluateJavascript(BaiduSearchChrome.script, null)
            installedSearchChromeKey = key
        } catch (_: RuntimeException) {
        } catch (_: LinkageError) { }
        // Cosmetic failures leave the original page usable, never fail/reload it.
    }

    private fun installMediaObserver(view: WebView, refresh: Boolean = false) {
        // 观察脚本只报告本次文档 nonce 下的播放布尔值，没有注入可被网页调用的 Android 特权对象。
        if (!observeMedia || !acceptCallbacks(view) || !hasDocument || !active || !foreground ||
            !refresh && installedMediaNonce == mediaNonce) return
        // This observer exposes no Android object or privileged methods to the
        // untrusted site. Only one exact, document-specific boolean console
        // marker is accepted. Nothing from the page is logged or forwarded.
        val marker = JSONObject.quote("__JIMI_MEDIA_$mediaNonce:")
        val token = JSONObject.quote(mediaNonce)
        val script = """
            (() => {
              const key = '__jimiVisibleVideoObserver';
              const token = $token;
              const old = window[key];
              if (old && old.token === token) { old.refresh(); return; }
              if (old && typeof old.dispose === 'function') old.dispose();
              let frame = 0, last = null;
              const visible = video => {
                if (video.paused || video.ended || video.readyState < 2) return false;
                const r = video.getBoundingClientRect();
                if (r.width < 120 || r.height < 68) return false;
                const style = getComputedStyle(video);
                if (style.visibility === 'hidden' || style.display === 'none' || Number(style.opacity) < 0.05) return false;
                const w = Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0));
                const h = Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0));
                return w >= 80 && h >= 45 && w * h >= Math.min(r.width * r.height * 0.25, 20000);
              };
              const check = () => {
                frame = 0;
                const playing = !document.hidden && Array.from(document.querySelectorAll('video')).some(visible);
                if (playing !== last) { last = playing; console.info($marker + (playing ? '1' : '0')); }
              };
              const schedule = () => { if (!frame) frame = requestAnimationFrame(check); };
              const events = ['play', 'playing', 'pause', 'ended', 'emptied', 'abort', 'error', 'loadedmetadata', 'loadeddata', 'resize'];
              events.forEach(name => document.addEventListener(name, schedule, true));
              document.addEventListener('visibilitychange', schedule, true);
              window.addEventListener('scroll', schedule, {capture: true, passive: true});
              window.addEventListener('resize', schedule, {passive: true});
              const mutations = new MutationObserver(schedule);
              mutations.observe(document.documentElement, {childList: true, subtree: true,
                attributes: true, attributeFilter: ['class', 'style', 'hidden']});
              window[key] = {token, refresh: () => { last = null; schedule(); }, dispose: () => {
                if (frame) cancelAnimationFrame(frame);
                events.forEach(name => document.removeEventListener(name, schedule, true));
                document.removeEventListener('visibilitychange', schedule, true);
                window.removeEventListener('scroll', schedule, true);
                window.removeEventListener('resize', schedule);
                mutations.disconnect();
              }};
              schedule();
            })();
        """.trimIndent()
        installedMediaNonce = mediaNonce
        try { view.evaluateJavascript(script, null) }
        catch (_: RuntimeException) { installedMediaNonce = "" }
        catch (_: LinkageError) { installedMediaNonce = "" }
        // Optional media detection must never fail or reload a healthy page.
    }

    fun saveState(output: Bundle) {
        operation(Unit) {
            val browser = Bundle()
            web?.saveState(browser)
            output.putBundle("browser_document", browser)
            output.putString("browser_current_url", currentUrl)
            output.putString("browser_requested_url", requestedUrl)
            output.putBoolean("browser_has_document", hasDocument)
        }
    }

    fun restoreState(saved: Bundle): Boolean {
        // 优先保留恢复文档的地址；厂商历史恢复失败时提示显式重试，不重放最初的搜索查询。
        return operation(false) {
            val state = saved.getBundle("browser_document") ?: return@operation false
            val savedUrl = saved.getString("browser_current_url").orEmpty()
            if (!BrowserUrlPolicy.allowed(savedUrl)) return@operation false
            // Preserve the current page even when the vendor cannot restore
            // its history. configure(initialQuery) must not replay that old
            // query; show a retry for this current document instead.
            currentUrl = savedUrl
            navigationUrl = savedUrl
            requestedUrl = saved.getString("browser_requested_url").orEmpty()
            val view = createWeb() ?: return@operation false
            if (view.restoreState(state) == null) {
                fail("网页记录暂时无法恢复，请点击刷新")
                return@operation false
            }
            hasDocument = saved.getBoolean("browser_has_document")
            progress = 100
            trace("restore", savedUrl)
            installSearchChrome(view)
            installMediaObserver(view)
            emit()
            true
        }
    }

    fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        if (disposed) {
            result.error("browser_disposed", "Browser is closed", null)
            return
        }
        try {
            when (call.method) {
                "configure" -> {
                    val data = call.arguments as? Map<*, *> ?: emptyMap<Any, Any>()
                    configure(data["url"] as? String ?: "", data["dark"] == true,
                        data["bgcolor"] as? String ?: "#FFFFFF", data["active"] != false)
                    result.success(null)
                }
                "go_back" -> {
                    result.success(goBackPage())
                }
                "navigate" -> {
                    navigate(call.argument<String>("url").orEmpty())
                    result.success(null)
                }
                "reload" -> {
                    reloadPage()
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
                    showToolbar()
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
        // 所有回调核对当前 WebView/取消标记；已停止或失败的导航不能被晚到的重定向回调复活。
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
            resetMediaDocument()
            trace("page_started", url)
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
            hasDocument = true
            progress = 100
            installSearchChrome(view)
            installMediaObserver(view)
            emit()
        }

        override fun onPageCommitVisible(view: WebView, url: String) {
            if (!acceptCallbacks(view) || !BrowserUrlPolicy.allowed(url)) return
            // A committed, visible main document is a usable page even when
            // trackers never finish or SPA history rewrites its display URL.
            if (url == navigationUrl || url == view.url || url == currentUrl) {
                finishNavigation()
                hasDocument = true
                progress = 100
                installSearchChrome(view)
                installMediaObserver(view)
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
            installSearchChrome(view)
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

    private inner class ChromeClient(private val source: WebView) : WebChromeClient() {
        override fun onShowCustomView(view: View, callback: CustomViewCallback) =
            showFullscreen(source, view, callback)

        override fun onHideCustomView() {
            if (isCurrent(source) && fullscreenSource === source) exitFullscreen()
        }

        override fun onConsoleMessage(message: ConsoleMessage): Boolean {
            if (!observeMedia || !acceptCallbacks(source) || installedMediaNonce != mediaNonce ||
                message.messageLevel() !in listOf(ConsoleMessage.MessageLevel.DEBUG,
                    ConsoleMessage.MessageLevel.LOG)) return false
            val prefix = "__JIMI_MEDIA_$mediaNonce:"
            val value = when (message.message()) {
                prefix + "1" -> true
                prefix + "0" -> false
                else -> return false
            }
            // Background pages cannot reenable immersive mode through a late
            // event. Resume rechecks visible playing media without a timer.
            if (!active || !foreground) return true
            if (inlineVideoPlaying != value) { inlineVideoPlaying = value; emit() }
            return true
        }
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
        // 暂停本实例即可，不能调用进程级 pauseTimers 误暂停其他 WebView；恢复后按需刷新观察脚本。
        if (active && foreground) web?.onResume() else web?.onPause()
        if (active && foreground) web?.let {
            installSearchChrome(it, refresh = true)
            installMediaObserver(it, refresh = true)
        }
        else if (inlineVideoPlaying) { inlineVideoPlaying = false; emit() }
        // pauseTimers() affects every WebView in the process; deliberately avoid it.
    }

    private fun destroyWeb() {
        // 先断开当前引用和计时器，再撤监听并销毁；不清全局 cookie/DOM 存储，避免影响别的浏览组件。
        resetMediaDocument()
        trace("destroy")
        hasDocument = false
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

    fun dispose() {
        // 幂等永久关闭：停止看门狗/延迟进度、注销 Activity 监听，再释放提供方资源。
        if (disposed) return
        disposed = true
        finishNavigation()
        root.removeCallbacks(pendingProgress)
        owner?.application?.unregisterActivityLifecycleCallbacks(this)
        destroyWeb()
    }
    override fun onActivityPaused(activity: Activity) { if (activity === owner) { foreground = false; operation(Unit) { applyLifecycle() } } }
    override fun onActivityResumed(activity: Activity) { if (activity === owner) { foreground = true; operation(Unit) { applyLifecycle() } } }
    override fun onActivityDestroyed(activity: Activity) { if (activity === owner) dispose() }
    override fun onActivityCreated(activity: Activity, state: Bundle?) = Unit
    override fun onActivityStarted(activity: Activity) = Unit
    override fun onActivityStopped(activity: Activity) = Unit
    override fun onActivitySaveInstanceState(activity: Activity, state: Bundle) = Unit
}
