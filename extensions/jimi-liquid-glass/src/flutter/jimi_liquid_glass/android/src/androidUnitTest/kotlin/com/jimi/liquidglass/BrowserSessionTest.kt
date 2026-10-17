package com.jimi.liquidglass

import android.app.Activity
import android.os.Bundle
import android.os.Looper
import android.webkit.RenderProcessGoneDetail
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
}
