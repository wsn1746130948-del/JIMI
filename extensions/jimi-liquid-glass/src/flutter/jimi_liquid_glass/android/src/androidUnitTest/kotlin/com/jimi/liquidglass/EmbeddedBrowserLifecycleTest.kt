// 测试阅读说明：本文件覆盖“Embedded Browser Lifecycle”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import android.app.Activity
import android.net.Uri
import android.os.Looper
import android.os.SystemClock
import android.view.MotionEvent
import android.view.View
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.widget.FrameLayout
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.StandardMethodCodec
import io.flutter.plugin.platform.PlatformView
import java.nio.ByteBuffer
import java.time.Duration
import java.io.ByteArrayInputStream
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode
import org.robolectric.util.ReflectionHelpers

/** Real WebView factory/channel lifecycle in a shadow runtime: never contacts a website. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33], manifest = Config.NONE)
@LooperMode(LooperMode.Mode.PAUSED)
class EmbeddedBrowserLifecycleTest {
    private lateinit var activity: ActivityController<Activity>
    private lateinit var messenger: BrowserMessenger
    private lateinit var platform: PlatformView
    private val root: FrameLayout get() = platform.view as FrameLayout
    private val web: WebView get() = root.getChildAt(0) as WebView

    @Before fun setUp() {
        activity = Robolectric.buildActivity(Activity::class.java).setup().visible()
        messenger = BrowserMessenger()
        platform = EmbeddedBrowserFactory(messenger) { activity.get() }
            .create(activity.get(), 91, null)
    }

    @After fun tearDown() {
        platform.dispose()
        activity.pause().stop().destroy()
    }

    private fun configure(url: String = "https://www.baidu.com/s?wd=JIMI", active: Boolean = true) =
        messenger.call("configure", mapOf("url" to url, "active" to active, "bgcolor" to "#FFFFFF"))

    @Test fun onlyTheInlineFeedPlayerPermitsMutedAutoplay() {
        configure()
        assertTrue(web.settings.mediaPlaybackRequiresUserGesture)
        platform.dispose()
        platform = EmbeddedBrowserFactory(messenger) { activity.get() }
            .create(activity.get(), 91, mapOf("feedVideo" to true))
        configure("https://example.test/api/oxygen/watch/17")
        assertFalse(web.settings.mediaPlaybackRequiresUserGesture)
    }

    @Test fun factoryDoesNotCreateAWebViewBeforeTheListenerIsConfigured() {
        assertEquals(0, root.childCount)
        assertTrue(messenger.states.isEmpty())
        configure()
        assertEquals(1, root.childCount)
        assertEquals("https://www.baidu.com/s?wd=JIMI", shadowOf(web).lastLoadedUrl)
        assertEquals(0.0, messenger.states.first().getDouble("progress"), 0.0)
    }

    @Test fun browsingHistoryBackIsHandledBeforeExitingTheBrowserPage() {
        configure()
        val state = shadowOf(web)
        state.setCanGoBack(false)
        assertEquals(false, messenger.call("go_back"))
        state.setCanGoBack(true)
        assertEquals(true, messenger.call("go_back"))
        assertEquals(1, state.goBackInvocations)
        messenger.call("navigate", mapOf("url" to "https://example.com/next"))
        assertEquals("https://example.com/next", state.lastLoadedUrl)
        state.webViewClient.onPageStarted(web, "https://example.com/next", null)
        // An appearance/lifecycle configure must not return to the original search URL.
        configure(active = false)
        assertEquals("https://example.com/next", state.lastLoadedUrl)
        messenger.call("reload")
        assertEquals(1, state.reloadInvocations)
    }

    @Test fun localFilesAppIntentsAndCredentialUrlsCannotEscapeTheWebPage() {
        configure()
        val state = shadowOf(web)
        for (bad in listOf("file:///sdcard/private", "content://contacts", "javascript:alert(1)",
            "intent://search/#Intent;scheme=baidu;end", "https://u:p@example.com/")) {
            messenger.call("navigate", mapOf("url" to bad))
            assertEquals("https://www.baidu.com/s?wd=JIMI", state.lastLoadedUrl)
            assertFalse(messenger.states.last().getString("error").isEmpty())
            assertTrue(state.webViewClient.shouldOverrideUrlLoading(web, request(bad, true)))
            val denied = state.webViewClient.shouldInterceptRequest(web, request(bad, false))
            assertEquals(403, denied?.statusCode)
        }
        assertNull(state.webViewClient.shouldInterceptRequest(web, request("https://example.com/a.js", false)))
    }

    @Test fun webViewSettingsDoNotExposeFilesOrImplicitNativePermissions() {
        configure()
        val settings = web.settings
        assertTrue(settings.javaScriptEnabled)
        assertTrue(settings.domStorageEnabled)
        assertFalse(settings.allowFileAccess)
        assertFalse(settings.allowContentAccess)
        assertFalse(settings.javaScriptCanOpenWindowsAutomatically)
        assertEquals(WebSettings.MIXED_CONTENT_NEVER_ALLOW, settings.mixedContentMode)
        assertEquals(WebSettings.LOAD_NO_CACHE, settings.cacheMode)
        assertTrue(settings.mediaPlaybackRequiresUserGesture)
    }

    @Test fun rendererFailureCanBeReloadedAndOldCallbacksCannotCorruptTheReplacement() {
        configure()
        val old = web
        val oldState = shadowOf(old)
        val client = oldState.webViewClient
        val chrome = oldState.webChromeClient
        val gone = object : RenderProcessGoneDetail() {
            override fun didCrash() = true
            override fun rendererPriorityAtExit() = 0
        }
        assertTrue(client.onRenderProcessGone(old, gone))
        assertEquals(0, root.childCount)
        assertTrue(oldState.wasDestroyCalled())
        assertTrue(messenger.states.last().getString("error").contains("刷新"))
        messenger.call("reload")
        val replacement = web
        assertNotSame(old, replacement)
        val before = messenger.states.size
        client.onPageStarted(old, "https://example.com/stale", null)
        client.onPageFinished(old, "https://example.com/stale")
        client.doUpdateVisitedHistory(old, "https://example.com/stale", false)
        chrome.onReceivedTitle(old, "stale title")
        chrome.onProgressChanged(old, 100)
        client.onRenderProcessGone(old, gone)
        assertSame(replacement, web)
        assertEquals(before, messenger.states.size)
    }

    @Test fun activityPauseAndDisposalReleaseTheViewWithoutClearingGlobalBrowserData() {
        configure()
        val state = shadowOf(web)
        activity.pause()
        assertTrue(state.wasOnPauseCalled())
        activity.resume()
        assertTrue(state.wasOnResumeCalled())
        platform.dispose()
        platform.dispose()
        assertEquals(0, root.childCount)
        assertTrue(state.wasDestroyCalled())
        assertFalse(state.wasClearCacheCalled())
        assertFalse(messenger.handlers.containsKey("jimi/embedded_browser/91"))
    }

    @Test fun urlPolicyAcceptsWebSearchButRejectsMalformedPortsAndEncodedAuthorityConfusion() {
        for (valid in listOf("https://www.baidu.com/s?wd=%E4%B8%AD%E6%96%87", "http://example.com:8080/a#b", "HTTPS://example.com/")) {
            assertTrue(valid, BrowserUrlPolicy.allowed(valid))
        }
        for (bad in listOf("", "https://example.com:99999/", "https://example.com:0/", "https://example.com\\@evil.com/", "https://%65xample.com/", "https://example.com/\n", "//example.com/")) {
            assertFalse(bad, BrowserUrlPolicy.allowed(bad))
        }
    }

    @Test fun stalledMainNavigationTimesOutAndLateCallbacksCannotRestartItsSpinner() {
        configure()
        val state = shadowOf(web)
        val client = state.webViewClient
        val chrome = state.webChromeClient
        client.onPageStarted(web, "https://www.baidu.com/s?wd=JIMI", null)
        chrome.onProgressChanged(web, 25)
        advanceSeconds(19)
        assertEquals("", messenger.states.last().getString("error"))
        advanceSeconds(1)
        val timedOut = messenger.states.last().toString()
        assertTrue(messenger.states.last().getString("error").contains("超时"))
        assertEquals(1.0, messenger.states.last().getDouble("progress"), 0.0)
        client.onPageStarted(web, "https://example.com/late-redirect", null)
        client.onPageFinished(web, "https://example.com/late-redirect")
        client.doUpdateVisitedHistory(web, "https://example.com/late-redirect", false)
        chrome.onProgressChanged(web, 10)
        chrome.onReceivedTitle(web, "late title")
        assertEquals(timedOut, messenger.states.last().toString())
        assertTrue(client.shouldOverrideUrlLoading(web,
            request("https://example.com/late-redirect", true, gesture = false, redirect = true)))
    }

    @Test fun redirectLoopSharesOneDeadlineAndStalePageFinishesDoNotCancelIt() {
        configure()
        val client = shadowOf(web).webViewClient
        repeat(4) { step ->
            advanceSeconds(4)
            val next = "https://example.com/redirect-$step"
            assertFalse(client.shouldOverrideUrlLoading(web,
                request(next, true, gesture = false, redirect = true)))
            client.onPageStarted(web, next, null)
            client.onPageFinished(web, "https://example.com/previous-$step")
        }
        advanceSeconds(4)
        assertTrue(messenger.states.last().getString("error").contains("超时"))
    }

    @Test fun reloadAndExplicitNavigationStartFreshBudgetsAfterAStall() {
        configure()
        advanceSeconds(20)
        assertTrue(messenger.states.last().getString("error").contains("超时"))
        messenger.call("reload")
        assertEquals("", messenger.states.last().getString("error"))
        assertEquals(0.0, messenger.states.last().getDouble("progress"), 0.0)
        advanceSeconds(19)
        assertEquals("", messenger.states.last().getString("error"))
        messenger.call("navigate", mapOf("url" to "https://example.com/new"))
        advanceSeconds(19)
        assertEquals("", messenger.states.last().getString("error"))
        advanceSeconds(1)
        assertTrue(messenger.states.last().getString("error").contains("超时"))
    }

    @Test fun userLinkGestureAndBackStartANewNavigationBudget() {
        configure()
        val state = shadowOf(web)
        advanceSeconds(19)
        assertFalse(state.webViewClient.shouldOverrideUrlLoading(web,
            request("https://example.com/tapped", true)))
        state.webViewClient.onPageStarted(web, "https://example.com/tapped", null)
        advanceSeconds(19)
        assertEquals("", messenger.states.last().getString("error"))
        state.setCanGoBack(true)
        assertEquals(true, messenger.call("go_back"))
        advanceSeconds(19)
        assertEquals("", messenger.states.last().getString("error"))
        advanceSeconds(1)
        assertTrue(messenger.states.last().getString("error").contains("超时"))
    }

    @Test fun completionMainErrorAndStopCancelTheWatchdog() {
        configure()
        val state = shadowOf(web)
        val url = "https://www.baidu.com/s?wd=JIMI"
        state.webViewClient.onPageStarted(web, url, null)
        state.webViewClient.onPageFinished(web, url)
        advanceSeconds(25)
        assertEquals("", messenger.states.last().getString("error"))
        assertEquals(1.0, messenger.states.last().getDouble("progress"), 0.0)
        messenger.call("reload")
        state.webViewClient.onReceivedHttpError(web, request(url, true),
            WebResourceResponse("text/plain", "UTF-8", 503, "Service Unavailable",
                emptyMap(), ByteArrayInputStream(ByteArray(0))))
        val failed = messenger.states.last().getString("error")
        advanceSeconds(25)
        assertEquals(failed, messenger.states.last().getString("error"))
        messenger.call("reload")
        messenger.call("stop")
        val stopped = messenger.states.last().toString()
        state.webChromeClient.onProgressChanged(web, 10)
        advanceSeconds(25)
        assertEquals(stopped, messenger.states.last().toString())
    }

    @Test fun watchdogCannotEmitAfterTheBrowserIsDisposed() {
        configure()
        platform.dispose()
        val before = messenger.states.size
        advanceSeconds(25)
        assertEquals(before, messenger.states.size)
    }

    @Test fun sameDocumentHistoryChangesDoNotTurnACompletedPageIntoATimeout() {
        configure()
        val state = shadowOf(web)
        val document = "https://www.baidu.com/s?wd=JIMI"
        state.webViewClient.onPageStarted(web, document, null)
        state.webViewClient.doUpdateVisitedHistory(web, "https://www.baidu.com/s?wd=JIMI#results", false)
        state.webViewClient.onPageFinished(web, document)
        advanceSeconds(25)
        assertEquals("", messenger.states.last().getString("error"))
        assertEquals(1.0, messenger.states.last().getDouble("progress"), 0.0)
        assertEquals("https://www.baidu.com/s?wd=JIMI#results", messenger.states.last().getString("url"))
    }

    @Test fun automaticAppIntentsNeverCoverOrReloadAnAlreadyLoadedPage() {
        configure()
        val state = shadowOf(web)
        val document = "https://www.baidu.com/s?wd=JIMI"
        state.webViewClient.onPageStarted(web, document, null)
        state.webViewClient.onPageFinished(web, document)
        val before = messenger.states.size
        for (url in listOf("baiduboxapp://v1/search?query=JIMI",
            "intent://search/#Intent;scheme=baidu;end", "javascript:alert(1)")) {
            assertTrue(state.webViewClient.shouldOverrideUrlLoading(web,
                request(url, true, gesture = false)))
            @Suppress("DEPRECATION")
            val blocked = state.webViewClient.shouldOverrideUrlLoading(web, url)
            assertTrue(blocked)
        }
        advanceSeconds(25)
        assertEquals(before, messenger.states.size)
        assertEquals(document, state.lastLoadedUrl)
        assertEquals(0, state.reloadInvocations)
        assertEquals("", messenger.states.last().getString("error"))
    }

    @Test fun visibleCommittedDocumentAndFullProgressCancelTheWatchdogWithoutPageFinish() {
        configure()
        val state = shadowOf(web)
        val initial = "https://www.baidu.com/s?wd=JIMI"
        state.webViewClient.onPageStarted(web, initial, null)
        val rewritten = "https://www.baidu.com/s?wd=JIMI&spa=1"
        state.webViewClient.doUpdateVisitedHistory(web, rewritten, false)
        state.webViewClient.onPageCommitVisible(web, rewritten)
        advanceSeconds(25)
        assertEquals("", messenger.states.last().getString("error"))
        assertEquals(1.0, messenger.states.last().getDouble("progress"), 0.0)
        messenger.call("navigate", mapOf("url" to "https://example.com/other"))
        state.webViewClient.onPageStarted(web, "https://example.com/other", null)
        state.webChromeClient.onProgressChanged(web, 100)
        val before = messenger.states.last().toString()
        state.webChromeClient.onProgressChanged(web, 30)
        advanceSeconds(25)
        assertEquals(before, messenger.states.last().toString())
        assertEquals("", messenger.states.last().getString("error"))
    }

    @Test fun scrollChromeUsesAThresholdAndDoesNotBridgeEveryScrollFrame() {
        configure()
        completePage()
        val before = messenger.states.size
        // Programmatic scrolls, without a real vertical touch, do not count.
        scroll(100, 0)
        assertEquals(before, messenger.states.size)
        touch(MotionEvent.ACTION_DOWN, 200f)
        touch(MotionEvent.ACTION_MOVE, 160f)
        scroll(6, 0); scroll(12, 6)
        assertEquals(before, messenger.states.size)
        scroll(18, 12)
        assertTrue(messenger.states.last().getBoolean("toolbar_hidden"))
        for (y in 19..100) scroll(y, y - 1)
        assertEquals(before + 1, messenger.states.size)
        scroll(94, 100); scroll(88, 94)
        assertEquals(before + 1, messenger.states.size)
        scroll(82, 88)
        assertFalse(messenger.states.last().getBoolean("toolbar_hidden"))
        assertEquals(before + 2, messenger.states.size)
        touch(MotionEvent.ACTION_UP, 160f)
    }

    @Test fun zoomAndViewportResizeCannotToggleChromeAndExplicitFocusCanRevealIt() {
        configure()
        completePage()
        touch(MotionEvent.ACTION_DOWN, 200f)
        touch(MotionEvent.ACTION_MOVE, 140f)
        scroll(30, 0)
        assertTrue(messenger.states.last().getBoolean("toolbar_hidden"))
        messenger.call("show_toolbar")
        assertFalse(messenger.states.last().getBoolean("toolbar_hidden"))
        val before = messenger.states.size
        shadowOf(web).webViewClient.onScaleChanged(web, 1f, 1.5f)
        scroll(100, 30)
        assertEquals(before, messenger.states.size)
        touch(MotionEvent.ACTION_UP, 140f)
        touch(MotionEvent.ACTION_DOWN, 220f)
        touch(MotionEvent.ACTION_MOVE, 160f)
        shadowOf(web).onLayoutChangeListeners.forEach {
            it.onLayoutChange(web, 0, 0, 390, 600, 0, 0, 390, 700)
        }
        scroll(160, 100)
        assertEquals(before, messenger.states.size)
        // A short layout clamp filter, not another full animation's delay.
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(60))
        scroll(180, 160)
        assertTrue(messenger.states.last().getBoolean("toolbar_hidden"))
        messenger.call("navigate", mapOf("url" to "https://example.com/new-query"))
        assertFalse(messenger.states.last().getBoolean("toolbar_hidden"))
    }

    private fun completePage() {
        val document = "https://www.baidu.com/s?wd=JIMI"
        shadowOf(web).webViewClient.onPageStarted(web, document, null)
        shadowOf(web).webViewClient.onPageFinished(web, document)
    }

    private fun touch(action: Int, y: Float) {
        val now = SystemClock.uptimeMillis()
        val density = activity.get().resources.displayMetrics.density
        val event = MotionEvent.obtain(now, now, action, 30f * density, y * density, 0)
        try { assertFalse(shadowOf(web).onTouchListener.onTouch(web, event)) }
        finally { event.recycle() }
    }

    private fun scroll(y: Int, oldY: Int) {
        // Exercise the actual registered native listener without asking an
        // empty shadow WebView to lay out or download an HTML document.
        val info = ReflectionHelpers.callInstanceMethod<Any>(web, "getListenerInfo")
        val listener = ReflectionHelpers.getField<View.OnScrollChangeListener>(info, "mOnScrollChangeListener")
        val density = activity.get().resources.displayMetrics.density
        listener.onScrollChange(web, 0, (y * density).toInt(), 0, (oldY * density).toInt())
    }

    private fun advanceSeconds(seconds: Long) =
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(seconds))

    private fun request(url: String, main: Boolean, gesture: Boolean = true,
                        redirect: Boolean = false) = object : WebResourceRequest {
        override fun getUrl() = Uri.parse(url)
        override fun isForMainFrame() = main
        override fun isRedirect() = redirect
        override fun hasGesture() = gesture
        override fun getMethod() = "GET"
        override fun getRequestHeaders() = emptyMap<String, String>()
    }

    private class BrowserMessenger : BinaryMessenger {
        val handlers = mutableMapOf<String, BinaryMessenger.BinaryMessageHandler>()
        val states = mutableListOf<JSONObject>()
        override fun send(channel: String, message: ByteBuffer?) { record(message) }
        override fun send(channel: String, message: ByteBuffer?, callback: BinaryMessenger.BinaryReply?) {
            record(message)
            callback?.reply(null)
        }
        private fun record(message: ByteBuffer?) {
            if (message == null) return
            val call = StandardMethodCodec.INSTANCE.decodeMethodCall(message.duplicate().apply { flip() })
            if (call.method == "state") states.add(JSONObject(call.arguments as String))
        }
        override fun setMessageHandler(channel: String, handler: BinaryMessenger.BinaryMessageHandler?) {
            if (handler == null) handlers.remove(channel) else handlers[channel] = handler
        }
        fun call(method: String, args: Any? = null): Any? {
            val encoded = StandardMethodCodec.INSTANCE.encodeMethodCall(MethodCall(method, args)).apply { flip() }
            var value: Any? = null
            requireNotNull(handlers["jimi/embedded_browser/91"]).onMessage(encoded) { response ->
                value = StandardMethodCodec.INSTANCE.decodeEnvelope(requireNotNull(response).apply { flip() })
            }
            return value
        }
    }
}
