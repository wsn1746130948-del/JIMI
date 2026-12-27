// 测试阅读说明：本文件覆盖“Browser Session”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import android.app.Activity
import android.os.Bundle
import android.os.Looper
import android.view.View
import android.webkit.ConsoleMessage
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebView
import android.webkit.WebSettings
import java.time.Duration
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

/** Shared core exercised directly, without a Flutter platform view or socket. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33], manifest = Config.NONE)
@LooperMode(LooperMode.Mode.PAUSED)
class BrowserSessionTest {
    private lateinit var owner: ActivityController<Activity>
    private lateinit var session: BrowserSession
    private val states = mutableListOf<JSONObject>()
    private val initial = "https://www.baidu.com/s?wd=private-query"
    private val web: WebView get() = session.view.getChildAt(0) as WebView

    @Before fun setUp() {
        owner = Robolectric.buildActivity(Activity::class.java).setup().visible()
        session = BrowserSession(owner.get(), owner.get(), keepVisibleOnFailure = true) { states.add(it) }
    }
    @After fun tearDown() {
        session.dispose()
        owner.pause().stop().destroy()
    }
    private fun complete(url: String) {
        shadowOf(web).webViewClient.onPageStarted(web, url, null)
        shadowOf(web).webViewClient.onPageCommitVisible(web, url)
    }

    @Test fun lifecycleAndConfigurationNeverReplayTheOriginalQueryOrRecreateTheWebView() {
        session.configure(initial, false, "#FFFFFF")
        val original = web
        complete(initial)
        val result = "https://example.com/article?secret=second"
        session.navigate(result)
        complete(result)
        session.setPageActive(false)
        session.setPageActive(true)
        session.configure(initial, true, "#121212")
        session.showToolbar()
        assertSame(original, web)
        assertEquals(result, shadowOf(web).lastLoadedUrl)
        assertEquals(0, shadowOf(web).reloadInvocations)
        assertEquals(WebSettings.LOAD_DEFAULT, web.settings.cacheMode)
        assertEquals(WebSettings.MIXED_CONTENT_NEVER_ALLOW, web.settings.mixedContentMode)
        assertFalse(web.settings.allowFileAccess)
        assertTrue(session.diagnosticEvents().all { !it.contains("private-query") && !it.contains("secret=") && !it.contains("/article") })
    }

    @Test fun anUncommittedNavigationTimeoutKeepsTheAlreadyVisibleDocumentAndOnlyWarns() {
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        val original = web
        session.navigate("https://example.com/stalled")
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(20))
        assertSame(original, web)
        val last = states.last()
        assertTrue(last.getBoolean("has_document"))
        assertEquals("", last.getString("error"))
        assertTrue(last.getString("warning").contains("超时"))
        assertEquals(0, shadowOf(web).reloadInvocations)
        assertEquals("https://example.com/stalled", shadowOf(web).lastLoadedUrl)
    }

    @Test fun processGoneOnlyRecreatesWebViewAfterAnExplicitUserRetry() {
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        val original = web
        val client = shadowOf(original).webViewClient
        val gone = object : RenderProcessGoneDetail() {
            override fun didCrash() = true
            override fun rendererPriorityAtExit() = 0
        }
        assertTrue(client.onRenderProcessGone(original, gone))
        assertEquals(0, session.view.childCount)
        assertFalse(states.last().getBoolean("has_document"))
        assertTrue(states.last().getString("error").contains("刷新"))
        session.setPageActive(false)
        session.setPageActive(true)
        session.configure(initial, false, "#FFFFFF")
        assertEquals(0, session.view.childCount)
        session.reloadPage()
        assertNotSame(original, web)
        assertEquals(initial, shadowOf(web).lastLoadedUrl)
        assertEquals(2, session.diagnosticEvents().count { it.contains(":create:") })
    }

    @Test fun savedHistoryRestoresWithoutExplicitlyLoadingTheOriginalSearchAgain() {
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        shadowOf(web).pushEntryToHistory(initial)
        val result = "https://example.com/current"
        session.navigate(result)
        complete(result)
        shadowOf(web).pushEntryToHistory(result)
        val saved = Bundle()
        session.saveState(saved)
        session.dispose()
        session = BrowserSession(owner.get(), owner.get(), keepVisibleOnFailure = true) { states.add(it) }
        assertTrue(session.restoreState(saved))
        session.configure(initial, false, "#FFFFFF")
        // ShadowWebView.restoreState restores its lastUrl from saved history;
        // that is not another app-issued loadUrl(). It must remain the current
        // document, never the original search when configure() follows.
        assertEquals(result, shadowOf(web).lastLoadedUrl)
        assertFalse(session.diagnosticEvents().any { it.contains(":navigate:") })
        assertEquals(result, states.last().getString("url"))
        assertTrue(states.last().getBoolean("has_document"))
    }

    @Test fun failedHistoryRestoreDoesNotSilentlyReplayTheInitialQuery() {
        val current = "https://example.com/current-document"
        val saved = Bundle().apply {
            putBundle("browser_document", Bundle())
            putString("browser_current_url", current)
            putString("browser_requested_url", initial)
        }
        assertFalse(session.restoreState(saved))
        session.configure(initial, false, "#FFFFFF")
        assertNull(shadowOf(web).lastLoadedUrl)
        assertTrue(states.last().getString("error").contains("恢复"))
        session.reloadPage()
        assertEquals(current, states.last().getString("url"))
        assertEquals(current, shadowOf(web).lastLoadedUrl)
    }

    @Test fun directActivityApisContainVendorRuntimeAndLinkageErrorsWithoutDestroyingTheDocument() {
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        val original = web
        val broken = object : WebView(owner.get()) {
            var armed = false
            override fun loadUrl(url: String) { if (armed) throw IllegalStateException("vendor"); super.loadUrl(url) }
            override fun reload() { if (armed) throw UnsatisfiedLinkError("vendor"); super.reload() }
            override fun canGoBack(): Boolean { if (armed) throw IllegalStateException("vendor"); return super.canGoBack() }
            override fun saveState(out: Bundle): android.webkit.WebBackForwardList? {
                if (armed) throw IllegalStateException("vendor")
                return super.saveState(out)
            }
            override fun onResume() { if (armed) throw UnsatisfiedLinkError("vendor"); super.onResume() }
        }
        session.view.removeView(original)
        session.view.addView(broken)
        ReflectionHelpers.setField(session, "web", broken)
        broken.armed = true
        session.setPageActive(true)
        session.configure(initial, false, "#FFFFFF")
        session.navigate("https://example.com/next")
        session.reloadPage()
        assertFalse(session.goBackPage())
        session.saveState(Bundle())
        assertSame(broken, web)
        assertEquals("", states.last().getString("error"))
        assertTrue(states.last().getString("warning").isNotEmpty())
        assertFalse(shadowOf(broken).wasDestroyCalled())
        broken.armed = false
        original.destroy()
    }

    @Test fun fullscreenExitUpdatesPlaybackBeforeHostRemovalAndReleasesTheCallbackOnlyOnce() {
        session.dispose()
        val hosted = mutableListOf<View>()
        var hides = 0
        var callbacks = 0
        session = BrowserSession(owner.get(), owner.get(), onShowFullscreen = { view, _ -> hosted.add(view) },
            onHideFullscreen = {
                hides++
                assertFalse("Playback is updated before host chrome restores", states.last().getBoolean("video_playing"))
            }) { states.add(it) }
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        val client = shadowOf(web).webChromeClient
        val view = View(owner.get())
        val callback = WebChromeClient.CustomViewCallback { callbacks++ }
        client.onShowCustomView(view, callback)
        assertEquals(listOf(view), hosted)
        assertTrue(states.last().getBoolean("video_playing"))
        client.onShowCustomView(view, callback) // Same provider callback is not released prematurely.
        assertEquals(0, callbacks)
        var duplicateReleases = 0
        val duplicate = WebChromeClient.CustomViewCallback { duplicateReleases++ }
        client.onShowCustomView(View(owner.get()), duplicate)
        client.onShowCustomView(View(owner.get()), duplicate)
        assertEquals(1, duplicateReleases)
        assertTrue(session.exitFullscreen())
        assertFalse(session.exitFullscreen())
        client.onHideCustomView()
        assertEquals(1, callbacks)
        assertEquals(1, hides)
        assertEquals(1, hosted.size)
        assertEquals(initial, shadowOf(web).lastLoadedUrl)
        assertEquals(0, shadowOf(web).goBackInvocations)
    }

    @Test fun unsupportedInactiveAndFailingFullscreenHostsNeverCrashOrRetainCallbacks() {
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        var callbacks = 0
        shadowOf(web).webChromeClient.onShowCustomView(View(owner.get()), WebChromeClient.CustomViewCallback { callbacks++ })
        assertEquals(1, callbacks)
        assertFalse(session.exitFullscreen())
        session.dispose()
        session = BrowserSession(owner.get(), owner.get(), onShowFullscreen = { _, _ -> throw IllegalStateException("host") },
            onHideFullscreen = { throw UnsatisfiedLinkError("vendor") }) { states.add(it) }
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        val throwingCallback = WebChromeClient.CustomViewCallback { callbacks++; throw IllegalStateException("provider") }
        shadowOf(web).webChromeClient.onShowCustomView(View(owner.get()), throwingCallback)
        assertEquals(2, callbacks)
        assertFalse(session.exitFullscreen())
        assertFalse(states.last().getBoolean("video_playing"))
        session.setPageActive(false)
        shadowOf(web).webChromeClient.onShowCustomView(View(owner.get()), WebChromeClient.CustomViewCallback { callbacks++ })
        assertEquals(3, callbacks)
        assertFalse(states.last().getBoolean("video_playing"))
    }

    @Test fun navigationRendererLossAndDisposalRemoveFullscreenExactlyOnceAndRejectStaleClients() {
        session.dispose()
        var callbacks = 0
        var hides = 0
        session = BrowserSession(owner.get(), owner.get(), onShowFullscreen = { _, _ -> }, onHideFullscreen = { hides++ }) { states.add(it) }
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        val firstWeb = web
        val firstClient = shadowOf(firstWeb).webChromeClient
        firstClient.onShowCustomView(View(owner.get()), WebChromeClient.CustomViewCallback { callbacks++ })
        session.navigate("https://example.com/new")
        assertEquals(1, hides)
        assertEquals(1, callbacks)
        complete("https://example.com/new")
        firstClient.onShowCustomView(View(owner.get()), WebChromeClient.CustomViewCallback { callbacks++ })
        val gone = object : RenderProcessGoneDetail() {
            override fun didCrash() = true
            override fun rendererPriorityAtExit() = 0
        }
        assertTrue(shadowOf(firstWeb).webViewClient.onRenderProcessGone(firstWeb, gone))
        assertEquals(2, hides)
        assertEquals(2, callbacks)
        session.reloadPage()
        complete("https://example.com/new")
        val currentClient = shadowOf(web).webChromeClient
        currentClient.onShowCustomView(View(owner.get()), WebChromeClient.CustomViewCallback { callbacks++ })
        firstClient.onHideCustomView() // Dead renderer must not remove the replacement's video.
        assertTrue(states.last().getBoolean("video_playing"))
        firstClient.onShowCustomView(View(owner.get()), WebChromeClient.CustomViewCallback { callbacks++ })
        assertEquals(3, callbacks)
        assertTrue(states.last().getBoolean("video_playing"))
        session.dispose()
        session.dispose()
        currentClient.onHideCustomView()
        assertEquals(3, hides)
        assertEquals(4, callbacks)
    }

    @Test fun mediaObserverAcceptsOnlyCurrentDocumentBooleanMarkersAndNeverNavigates() {
        session.dispose()
        session = BrowserSession(owner.get(), owner.get(), observeMedia = true) { states.add(it) }
        session.configure(initial, false, "#FFFFFF")
        assertNull(shadowOf(web).lastEvaluatedJavascript)
        complete(initial)
        val source = web
        val client = shadowOf(source).webChromeClient
        val script = shadowOf(source).lastEvaluatedJavascript
        assertNotNull(script)
        assertTrue(script.contains("querySelectorAll('video')"))
        assertTrue(script.contains("requestAnimationFrame(check)"))
        assertTrue(script.contains("video.paused || video.ended"))
        assertTrue(script.contains("getBoundingClientRect()"))
        assertFalse(script.contains("setInterval"))
        assertFalse(script.contains("setTimeout"))
        assertFalse(script.contains("addJavascriptInterface"))
        val marker = mediaMarker()
        val before = states.size
        assertFalse(client.onConsoleMessage(console("__JIMI_MEDIA_wrong:1")))
        assertFalse(client.onConsoleMessage(console(marker + "true")))
        assertFalse(client.onConsoleMessage(ConsoleMessage(marker + "1", "", 0, ConsoleMessage.MessageLevel.ERROR)))
        assertEquals(before, states.size)
        assertTrue(client.onConsoleMessage(console(marker + "1")))
        assertTrue(states.last().getBoolean("video_playing"))
        assertTrue(client.onConsoleMessage(console(marker + "1")))
        assertEquals(before + 1, states.size)
        assertTrue(client.onConsoleMessage(console(marker + "0")))
        assertFalse(states.last().getBoolean("video_playing"))
        assertTrue(client.onConsoleMessage(ConsoleMessage(marker + "1", "", 0, ConsoleMessage.MessageLevel.LOG)))
        assertTrue(states.last().getBoolean("video_playing"))
        session.navigate("https://example.com/video")
        complete("https://example.com/video")
        assertNotEquals(marker, mediaMarker())
        assertFalse(client.onConsoleMessage(console(marker + "1")))
        assertFalse(states.last().getBoolean("video_playing"))
        assertEquals("https://example.com/video", shadowOf(source).lastLoadedUrl)
        assertEquals(0, shadowOf(source).reloadInvocations)
        assertSame(source, web)
        assertTrue(session.diagnosticEvents().none { it.contains(marker) || it.contains("private-query") })
    }

    @Test fun inlineMediaIgnoresBackgroundAndDisposedCallbacksWhileFullscreenTakesPrecedence() {
        session.dispose()
        session = BrowserSession(owner.get(), owner.get(), observeMedia = true,
            onShowFullscreen = { _, _ -> }, onHideFullscreen = { }) { states.add(it) }
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        val client = shadowOf(web).webChromeClient
        val marker = mediaMarker()
        client.onConsoleMessage(console(marker + "1"))
        session.setPageActive(false)
        assertFalse(states.last().getBoolean("video_playing"))
        client.onConsoleMessage(console(marker + "1"))
        assertFalse(states.last().getBoolean("video_playing"))
        session.setPageActive(true)
        client.onConsoleMessage(console(marker + "1"))
        assertTrue(states.last().getBoolean("video_playing"))
        client.onShowCustomView(View(owner.get()), WebChromeClient.CustomViewCallback { })
        client.onConsoleMessage(console(marker + "0"))
        assertTrue(states.last().getBoolean("video_playing"))
        client.onHideCustomView()
        assertFalse(states.last().getBoolean("video_playing"))
        session.dispose()
        val before = states.size
        assertFalse(client.onConsoleMessage(console(marker + "1")))
        assertEquals(before, states.size)
    }

    @Test fun regularEmbeddedSessionsDoNotInjectOptionalMediaScripts() {
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        assertNull(shadowOf(web).lastEvaluatedJavascript)
        assertFalse(shadowOf(web).webChromeClient.onConsoleMessage(console(mediaMarker() + "1")))
        assertFalse(states.last().getBoolean("video_playing"))
    }

    @Test fun cosmeticSearchRulesAreLimitedToKnownBaiduSearchDocuments() {
        for (url in listOf(initial, "https://baidu.com/", "http://m.baidu.com/s?word=hello",
            "https://m.baidu.com/index.php?word=hello",
            "https://m.baidu.com/sf/vsearch?pd=video&word=hello"))
            assertTrue(url, BaiduSearchChrome.appliesTo(url))
        for (url in listOf("https://baidu.com.evil.invalid/s?wd=hello",
            "https://www.baidu.com@evil.invalid/s?wd=hello", "https://user@www.baidu.com/s",
            "https://example.com/s?wd=https://www.baidu.com/s", "https://tieba.baidu.com/s",
            "https://m.baidu.com/video/page?pd=video_page&nid=12345678",
            "https://m.baidu.com/sf/vsearch?pd=videoPage&nid=12345678",
            "https://www.baidu.com/link?url=search", "https://haokan.baidu.com/v?vid=12345678",
            "https://www.baidu.com/S/../s",
            "file:///s", "javascript:alert(1)")) assertFalse(url, BaiduSearchChrome.appliesTo(url))
    }

    @Test fun searchStylesInstallOnlyAfterCommitAndRouteChangesNeverReloadTheDocument() {
        session.dispose()
        session = BrowserSession(owner.get(), owner.get(), keepVisibleOnFailure = true,
            simplifySearchChrome = true) { states.add(it) }
        session.configure(initial, false, "#FFFFFF")
        val source = web
        assertNull(shadowOf(source).lastEvaluatedJavascript)
        complete(initial)
        assertEquals(BaiduSearchChrome.script, shadowOf(source).lastEvaluatedJavascript)
        val firstKey = ReflectionHelpers.getField<String>(session, "installedSearchChromeKey")
        assertTrue(firstKey.endsWith(":true"))
        shadowOf(source).webViewClient.onPageFinished(source, initial)
        assertEquals(firstKey, ReflectionHelpers.getField<String>(session, "installedSearchChromeKey"))
        val player = "https://m.baidu.com/video/page?pd=video_page&nid=12345678"
        shadowOf(source).webViewClient.doUpdateVisitedHistory(source, player, false)
        assertTrue(ReflectionHelpers.getField<String>(session, "installedSearchChromeKey").endsWith(":false"))
        shadowOf(source).webViewClient.doUpdateVisitedHistory(source, initial, false)
        session.setPageActive(false)
        session.setPageActive(true)
        assertTrue(ReflectionHelpers.getField<String>(session, "installedSearchChromeKey").endsWith(":true"))
        assertSame(source, web)
        assertEquals(initial, shadowOf(source).lastLoadedUrl)
        assertEquals(0, shadowOf(source).reloadInvocations)
        assertEquals(1, session.diagnosticEvents().count { it.contains(":navigate:") })
        // No unknown/article document receives a fresh header-hiding injection.
        session.navigate("https://example.com/article")
        complete("https://example.com/article")
        assertEquals("", ReflectionHelpers.getField<String>(session, "installedSearchChromeKey"))
    }

    @Test fun failedNavigationRetainsThePreviousSearchStylingWithoutPatchingTheOldDomAsANewPage() {
        session.dispose()
        session = BrowserSession(owner.get(), owner.get(), keepVisibleOnFailure = true,
            simplifySearchChrome = true) { states.add(it) }
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        val source = web
        val previousScript = shadowOf(source).lastEvaluatedJavascript
        session.navigate("https://example.com/stalled")
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(20))
        session.setPageActive(false)
        session.setPageActive(true)
        assertEquals(previousScript, shadowOf(source).lastEvaluatedJavascript)
        assertEquals("", ReflectionHelpers.getField<String>(session, "installedSearchChromeKey"))
        assertTrue(states.last().getBoolean("has_document"))
        assertEquals("", states.last().getString("error"))
        assertTrue(states.last().getString("warning").isNotEmpty())
        assertSame(source, web)
        assertEquals(0, shadowOf(source).reloadInvocations)
    }

    @Test fun dedicatedBaiduPlayersAreRecognizedButSearchResultsAndLookalikeSitesAreNot() {
        for (url in listOf(
            "https://m.baidu.com/video/page?pd=video_page&nid=1275833191712771535",
            "https://m.baidu.com/sf/vsearch?pd=videoPage&nid=1275833191712771535",
            "https://m.baidu.com/sf/vsearch?pd=videoPage&nid=sv_1275833191712771535",
            "https://www.baidu.com/sf/vsearch?pd=video_page&vid=5450484894608804171",
            "https://haokan.baidu.com/v?pd=wisenatural&vid=5450484894608804171",
            "https://sv.baidu.com/videoui/page/videoland?pd=bjh"
        )) assertTrue(url, isBaiduVideoDocument(url))
        for (url in listOf(
            initial,
            "https://m.baidu.com/sf/vsearch?pd=video&word=test&nid=1275833191712771535",
            "https://m.baidu.com/s?wd=https%3A%2F%2Fhaokan.baidu.com%2Fv%3Fvid%3D12345678",
            "https://example.com/video/page?nid=12345678",
            "https://baidu.com.evil.invalid/video/page?nid=12345678",
            "https://baidu.com@evil.invalid/video/page?nid=12345678",
            "https://m.baidu.com/video/page?pd=video_page",
            "https://haokan.baidu.com/v?vid=not-a-video",
            "javascript:alert(1)"
        )) assertFalse(url, isBaiduVideoDocument(url))
    }

    @Test fun baiduPlayerKeepsImmersiveChromeWhenItsVideoIsEmbeddedPausedOrLoading() {
        session.dispose()
        session = BrowserSession(owner.get(), owner.get(), observeMedia = true) { states.add(it) }
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        val source = web
        val player = "https://m.baidu.com/video/page?pd=video_page&nid=1275833191712771535"
        session.navigate(player)
        assertTrue(states.last().getBoolean("video_page"))
        complete(player)
        val client = shadowOf(source).webChromeClient
        client.onConsoleMessage(console(mediaMarker() + "0"))
        assertFalse(states.last().getBoolean("video_playing"))
        assertTrue(states.last().getBoolean("video_page"))
        session.showToolbar()
        assertTrue(states.last().getBoolean("video_page"))
        shadowOf(source).webViewClient.doUpdateVisitedHistory(source, initial, false)
        assertFalse(states.last().getBoolean("video_page"))
        assertSame(source, web)
        assertEquals(player, shadowOf(web).lastLoadedUrl)
        assertEquals(0, shadowOf(web).reloadInvocations)
        // A dead/missing optional observer must not decide player-page chrome.
        ReflectionHelpers.setField(session, "installedMediaNonce", "")
        shadowOf(source).webViewClient.doUpdateVisitedHistory(source, player, false)
        assertTrue(states.last().getBoolean("video_page"))
        session.dispose()
        session = BrowserSession(owner.get(), owner.get()) { states.add(it) }
        session.configure(player, false, "#FFFFFF")
        complete(player)
        assertFalse(states.last().getBoolean("video_page"))
    }

    @Test fun failedBaiduVideoNavigationDoesNotHideControlsOverTheOldSearchResults() {
        session.dispose()
        session = BrowserSession(owner.get(), owner.get(), keepVisibleOnFailure = true,
            observeMedia = true) { states.add(it) }
        session.configure(initial, false, "#FFFFFF")
        complete(initial)
        val original = web
        session.navigate("https://m.baidu.com/video/page?pd=video_page&nid=1275833191712771535")
        assertTrue(states.last().getBoolean("video_page"))
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(20))
        assertEquals("", states.last().getString("error"))
        assertTrue(states.last().getBoolean("has_document"))
        assertTrue(states.last().getString("warning").isNotEmpty())
        assertFalse(states.last().getBoolean("video_page"))
        assertSame(original, web)
        assertEquals(0, shadowOf(web).reloadInvocations)
    }

    @Test fun optionalMediaScriptProviderFailureNeverFailsReloadsOrDestroysTheVisiblePage() {
        session.dispose()
        session = BrowserSession(owner.get(), owner.get(), observeMedia = true,
            simplifySearchChrome = true) { states.add(it) }
        session.configure(initial, false, "#FFFFFF")
        val original = web
        val broken = object : WebView(owner.get()) {
            override fun evaluateJavascript(script: String, callback: android.webkit.ValueCallback<String>?) {
                throw UnsatisfiedLinkError("optional vendor API")
            }
        }
        session.view.removeView(original)
        session.view.addView(broken)
        ReflectionHelpers.setField(session, "web", broken)
        val client = shadowOf(original).webViewClient
        client.onPageStarted(broken, initial, null)
        client.onPageCommitVisible(broken, initial)
        client.onPageFinished(broken, initial)
        session.setPageActive(false)
        session.setPageActive(true)
        assertSame(broken, web)
        assertEquals("", states.last().getString("error"))
        assertEquals("", states.last().getString("warning"))
        assertTrue(states.last().getBoolean("has_document"))
        assertEquals(0, shadowOf(broken).reloadInvocations)
        assertFalse(shadowOf(broken).wasDestroyCalled())
        assertEquals("", ReflectionHelpers.getField<String>(session, "installedMediaNonce"))
        assertEquals("", ReflectionHelpers.getField<String>(session, "installedSearchChromeKey"))
        original.destroy()
    }

    private fun mediaMarker(): String = "__JIMI_MEDIA_${ReflectionHelpers.getField<String>(session, "mediaNonce")}:"
    private fun console(value: String) = ConsoleMessage(value, "", 0, ConsoleMessage.MessageLevel.DEBUG)
}
