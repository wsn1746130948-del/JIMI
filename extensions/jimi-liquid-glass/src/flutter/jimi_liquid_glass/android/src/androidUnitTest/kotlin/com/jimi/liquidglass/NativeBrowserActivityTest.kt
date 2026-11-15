// 测试阅读说明：本文件覆盖“Native Browser Activity”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import android.app.Activity
import android.animation.ObjectAnimator
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Insets
import android.os.Bundle
import android.os.Looper
import android.text.Editable
import android.text.TextWatcher
import android.view.View
import android.view.WindowInsets
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.webkit.WebView
import android.webkit.WebChromeClient
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.TextView
import java.io.File
import java.io.FileOutputStream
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
import org.robolectric.annotation.GraphicsMode
import org.robolectric.annotation.LooperMode
import org.robolectric.shadows.ShadowChoreographer
import org.robolectric.util.ReflectionHelpers

/** Native UI tests only: Robolectric's WebView never contacts a search site. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33])
@LooperMode(LooperMode.Mode.PAUSED)
class NativeBrowserActivityTest {
    private lateinit var owner: ActivityController<Activity>
    private lateinit var controller: ActivityController<NativeBrowserActivity>
    private lateinit var page: NativeBrowserActivity
    private var pageDestroyed = false
    private var session = ""
    private val initial = "https://www.baidu.com/s?wd=test"
    private val stage: FrameLayout get() {
        val root = (page.findViewById<View>(android.R.id.content) as FrameLayout).getChildAt(0) as FrameLayout
        return root.getChildAt(0) as FrameLayout
    }
    private val documentHost: FrameLayout get() = stage.getChildAt(0) as FrameLayout
    private val web: WebView get() = documentHost.getChildAt(0) as WebView
    private val query: EditText get() = stage.findViewWithTag("browser_query")
    private val refresh: View get() = stage.findViewWithTag("browser_refresh")

    @Before fun setUp() {
        // Give animation frames real test-clock spacing. Robolectric's
        // unpaused Choreographer otherwise fast-forwards a turn during idle().
        ShadowChoreographer.setPaused(true)
        ShadowChoreographer.setFrameDelay(Duration.ofMillis(16))
        owner = Robolectric.buildActivity(Activity::class.java).setup().visible()
        session = NativeBrowserSessions.open(owner.get(), mapOf("url" to initial, "query" to "测试"))["session_id"] as String
        val intent = shadowOf(owner.get()).nextStartedActivity
        controller = Robolectric.buildActivity(NativeBrowserActivity::class.java, intent).setup().visible()
        page = controller.get()
        layout()
    }

    @After fun tearDown() {
        if (!pageDestroyed) controller.pause().stop().destroy()
        NativeBrowserSessions.close(session)
        owner.pause().stop().destroy()
    }

    @Test fun progressAndRotationKeepTheSameNativeDocumentAndNeverReopenTheQuery() {
        val original = web
        complete(initial)
        val article = "https://example.com/article"
        shadowOf(web).webViewClient.onPageStarted(web, article, null)
        complete(article)
        for (value in listOf(0.2, 0.6, 1.0)) show(JSONObject().put("progress", value).put("has_document", true))
        page.onConfigurationChanged(Configuration(page.resources.configuration).apply { orientation = Configuration.ORIENTATION_LANDSCAPE })
        layout()
        assertSame(original, web)
        assertEquals(initial, shadowOf(web).lastLoadedUrl)
        assertEquals(0, shadowOf(web).reloadInvocations)
        assertEquals("测试", query.text.toString()) // Never exposes a domain/address as the search input.
        assertNotNull(stage.findViewWithTag<View>("browser_back"))
        assertNotNull(stage.findViewWithTag<View>("browser_refresh"))
    }

    @Test fun onlyExplicitSubmitAndRefreshPerformANewNavigation() {
        query.setText("中国 & 科技")
        query.onEditorAction(EditorInfo.IME_ACTION_SEARCH)
        assertEquals("中国 & 科技", android.net.Uri.parse(shadowOf(web).lastLoadedUrl).getQueryParameter("wd"))
        assertEquals(0, shadowOf(web).reloadInvocations)
        stage.findViewWithTag<View>("browser_refresh").performClick()
        assertEquals(1, shadowOf(web).reloadInvocations)
        show(JSONObject().put("progress", 1.0).put("has_document", true))
        assertEquals(1, shadowOf(web).reloadInvocations)
    }

    @Test fun bingPreferenceIsSelectedOnlyFromExactLaunchHosts() {
        for (url in listOf("https://bing.com/search?q=a", "https://www.bing.com/search?q=a",
            "https://cn.bing.com/search?q=a", "https://CN.BING.COM/search?q=a")) {
            assertTrue(url, nativeBrowserUsesBing(url))
        }
        for (url in listOf(initial, "https://example.com/article", "https://bing.com.evil.invalid/search?q=a",
            "https://www.baidu.com/s?wd=https%3A%2F%2Fcn.bing.com")) {
            assertFalse(url, nativeBrowserUsesBing(url))
        }
    }

    @Test fun bingLaunchAndLaterQueriesKeepTheChosenEngineWithoutReloadingResults() {
        val launch = "https://cn.bing.com/search?q=first"
        reopen(launch)
        val original = web
        assertEquals(launch, shadowOf(web).lastLoadedUrl)
        complete(launch)
        val article = "https://example.com/article"
        shadowOf(web).webViewClient.onPageStarted(web, article, null)
        complete(article)
        shadowOf(web).webViewClient.doUpdateVisitedHistory(web, "https://www.baidu.com/s?wd=linked", false)
        for (value in listOf(.2, .8, 1.0)) show(JSONObject().put("progress", value).put("has_document", true))
        assertEquals(launch, shadowOf(web).lastLoadedUrl)
        assertSame(original, web)

        query.setText("中国 & 科技")
        query.onEditorAction(EditorInfo.IME_ACTION_SEARCH)
        val target = android.net.Uri.parse(shadowOf(web).lastLoadedUrl)
        assertEquals("cn.bing.com", target.host)
        assertEquals("/search", target.path)
        assertEquals("中国 & 科技", target.getQueryParameter("q"))
        assertNull(target.getQueryParameter("wd"))
        assertEquals(0, shadowOf(web).reloadInvocations)
        assertSame(original, web)
    }

    @Test fun browsingBingDoesNotChangeTheDefaultBaiduEngine() {
        complete(initial)
        val linked = "https://cn.bing.com/search?q=linked"
        shadowOf(web).webViewClient.onPageStarted(web, linked, null)
        complete(linked)
        query.setText("新问题")
        query.onEditorAction(EditorInfo.IME_ACTION_SEARCH)
        val target = android.net.Uri.parse(shadowOf(web).lastLoadedUrl)
        assertEquals("www.baidu.com", target.host)
        assertEquals("/s", target.path)
        assertEquals("新问题", target.getQueryParameter("wd"))
        assertNull(target.getQueryParameter("q"))
        assertEquals(0, shadowOf(web).reloadInvocations)
    }

    @Test fun recreatingBingBrowserRestoresItsEngineFromTheOriginalLaunchNotTheCurrentArticle() {
        val launch = "https://cn.bing.com/search?q=first"
        reopen(launch)
        complete(launch)
        val article = "https://example.com/article"
        shadowOf(web).webViewClient.onPageStarted(web, article, null)
        complete(article)
        query.setText("保留的查询")

        // Explicit configuration recreation avoids Robolectric's automatic
        // window-focus replay, which assumes a ViewRoot even for a mocked WebView.
        // Exercise the actual save/destroy/create path and retained native session.
        val intent = page.intent
        val saved = Bundle()
        controller.pause().saveInstanceState(saved).stop()
        ReflectionHelpers.setField(page, "mChangingConfigurations", true)
        controller.destroy()
        assertEquals(mapOf("open" to true), NativeBrowserSessions.state(session))
        controller = Robolectric.buildActivity(NativeBrowserActivity::class.java, intent)
            .setup(saved).visible()
        page = controller.get()
        layout()
        assertFalse(page.isFinishing)
        assertEquals(mapOf("open" to true), NativeBrowserSessions.state(session))
        assertEquals("保留的查询", query.text.toString())
        assertNotEquals(launch, shadowOf(web).lastLoadedUrl)
        query.setText("恢复后搜索")
        query.onEditorAction(EditorInfo.IME_ACTION_SEARCH)
        val target = android.net.Uri.parse(shadowOf(web).lastLoadedUrl)
        assertEquals("cn.bing.com", target.host)
        assertEquals("恢复后搜索", target.getQueryParameter("q"))
        assertEquals(0, shadowOf(web).reloadInvocations)
    }

    @Test
    @GraphicsMode(GraphicsMode.Mode.NATIVE)
    fun standardRefreshGlyphKeepsItsSizeAndCenterWhenTheTapTargetChanges() {
        complete(initial)
        advanceMillis(900)
        val density = page.resources.displayMetrics.density
        for (size in listOf(48, 64)) {
            val pixels = (size * density).toInt()
            refresh.layout(0, 0, pixels, pixels)
            val bitmap = Bitmap.createBitmap(pixels, pixels, Bitmap.Config.ARGB_8888)
            refresh.draw(Canvas(bitmap))
            try {
                val painted = ArrayList<Pair<Int, Int>>()
                for (y in 0 until pixels) for (x in 0 until pixels)
                    if (Color.alpha(bitmap.getPixel(x, y)) > 32) painted.add(x to y)
                assertFalse("The vector resource must actually draw", painted.isEmpty())
                val left = painted.minOf { it.first }; val right = painted.maxOf { it.first } + 1
                val top = painted.minOf { it.second }; val bottom = painted.maxOf { it.second } + 1
                assertEquals(pixels / 2f, (left + right) / 2f, 1f)
                assertEquals(pixels / 2f, (top + bottom) / 2f, 1f)
                assertEquals(16f * density, (right - left).toFloat(), 2f)
                assertEquals(16f * density, (bottom - top).toFloat(), 2f)
                fun alphaAt(x: Float, y: Float) = Color.alpha(bitmap.getPixel(
                    (pixels / 2f + x * density).toInt(), (pixels / 2f + y * density).toInt()))
                // Official refresh has a hollow ring and a solid arrow at the
                // upper right; a disconnected hand-drawn chevron fails this.
                assertEquals(0, alphaAt(0f, 0f))
                assertTrue(alphaAt(7f, -5f) > 128)
                assertEquals(0, alphaAt(-7f, -7f))
                System.getenv("JIMI_BROWSER_PREVIEW_DIR")?.takeIf { it.isNotBlank() }?.let { directory ->
                    val output = File(directory).apply { mkdirs() }
                    FileOutputStream(File(output, "native-refresh-${size}dp.png")).use {
                        bitmap.compress(Bitmap.CompressFormat.PNG, 100, it)
                    }
                }
            } finally { bitmap.recycle() }
        }
    }

    @Test
    @GraphicsMode(GraphicsMode.Mode.NATIVE)
    fun refreshOnlyRotatesTheClickedGlyphWithoutRestartingForEachProgressEvent() {
        complete(initial)
        advanceMillis(900)
        val originalDocument = web
        refresh.performClick()
        assertEquals(1, shadowOf(web).reloadInvocations)
        val animator = refreshAnimator()
        assertNotNull(animator)
        advanceMillis(160)
        val firstAngle = refresh.rotation
        assertTrue("The reload glyph should visibly turn: running=${animator?.isRunning}, fraction=${animator?.animatedFraction}, playTime=${animator?.currentPlayTime}", firstAngle > 0f)
        for (value in listOf(0.1, 0.4, 0.8)) {
            show(JSONObject().put("progress", value).put("has_document", true))
            assertSame("Progress must not restart the turn", animator, refreshAnimator())
            advanceMillis(32)
        }
        assertTrue(refresh.rotation > firstAngle)
        assertEquals(0f, stage.findViewWithTag<View>("browser_toolbar").rotation)
        assertEquals(0f, query.rotation)
        assertEquals(0f, stage.findViewWithTag<View>("browser_back").rotation)
        assertSame(originalDocument, web)
        assertEquals(1, shadowOf(web).reloadInvocations)
    }

    @Test
    @GraphicsMode(GraphicsMode.Mode.NATIVE)
    fun completionAndFailureFinishTheCurrentTurnAndRestoreTheRestingGlyph() {
        complete(initial)
        advanceMillis(900)
        for ((index, terminal) in listOf(
            JSONObject().put("progress", 1.0).put("has_document", true),
            JSONObject().put("progress", 0.5).put("error", "请重试")
        ).withIndex()) {
            // Keep the actual BrowserSession settled too. show() below
            // injects Activity state, not WebView callbacks into the session.
            complete(initial)
            advanceMillis(900)
            refresh.performClick()
            advanceMillis(160)
            val angle = refresh.rotation
            assertTrue(angle > 0f)
            show(terminal)
            assertEquals("Stopping must not snap backwards", angle, refresh.rotation, 0.01f)
            assertNotNull(refreshAnimator())
            advanceMillis(800)
            assertNull(refreshAnimator())
            assertEquals(0f, refresh.rotation)
            advanceMillis(900)
            assertNull(refreshAnimator())
            assertEquals(index + 1, shadowOf(web).reloadInvocations)
        }
    }

    @Test
    @GraphicsMode(GraphicsMode.Mode.NATIVE)
    fun pauseIgnoresLateProgressAndResumeContinuesOnlyWhileLoadingThenDestroyReleasesIt() {
        complete(initial)
        advanceMillis(900)
        val button = refresh
        val originalWeb = web
        button.performClick()
        advanceMillis(160)
        assertTrue(button.rotation > 0f)
        controller.pause()
        assertNull(refreshAnimator(button))
        assertEquals(0f, button.rotation)
        show(JSONObject().put("progress", 0.6).put("has_document", true))
        advanceMillis(160)
        assertNull(refreshAnimator(button))
        assertEquals(0f, button.rotation)
        controller.resume()
        assertNotNull(refreshAnimator(button))
        advanceMillis(160)
        assertTrue(button.rotation > 0f)
        assertEquals(1, shadowOf(originalWeb).reloadInvocations)
        controller.pause().stop().destroy()
        pageDestroyed = true
        assertNull(refreshAnimator(button))
        assertEquals(0f, button.rotation)
        show(JSONObject().put("progress", 0.8))
        advanceMillis(160)
        assertNull(refreshAnimator(button))
    }

    @Test fun toolbarUsesTransformsUntilTheEndpointAndThenReleasesTheWholeViewport() {
        val before = documentHost.measuredHeight
        val initialMargin = (documentHost.layoutParams as FrameLayout.LayoutParams).topMargin
        assertTrue(initialMargin > 0)
        show(JSONObject().put("progress", 1.0).put("has_document", true).put("toolbar_hidden", true))
        // No per-progress/scroll-event WebView remeasure; the single endpoint
        // commit also ensures the final controls of a short page stay usable.
        assertEquals(initialMargin, (documentHost.layoutParams as FrameLayout.LayoutParams).topMargin)
        page.javaClass.getDeclaredMethod("commitViewport", Boolean::class.javaPrimitiveType).apply { isAccessible = true }.invoke(page, true)
        layout()
        assertEquals(0, (documentHost.layoutParams as FrameLayout.LayoutParams).topMargin)
        assertEquals(before + initialMargin, documentHost.measuredHeight)
        assertEquals(0f, documentHost.translationY)
        assertEquals(0, shadowOf(web).reloadInvocations)
    }

    @Test fun hiddenToolbarReleasesCameraSpaceAndRestoresItOnlyForVisibleControls() {
        complete(initial)
        val original = web
        val scene = sceneRoot()
        applySafeInsets(top = 36, bottom = 24)
        assertEquals(36, scene.paddingTop)
        assertEquals(24, scene.paddingBottom)
        val visibleHeight = documentHost.measuredHeight
        val chrome = (documentHost.layoutParams as FrameLayout.LayoutParams).topMargin
        show(JSONObject().put("progress", 1.0).put("has_document", true).put("toolbar_hidden", true))
        // No WebView relayout per animation frame, including the camera inset.
        assertEquals(36, scene.paddingTop)
        settleViewport(true)
        layout()
        assertEquals(0, scene.paddingTop)
        assertEquals(24, scene.paddingBottom)
        assertEquals(0, stage.top)
        assertEquals(0, documentHost.top)
        assertEquals(visibleHeight + chrome + 36, documentHost.measuredHeight)
        assertEquals(Color.TRANSPARENT, page.window.statusBarColor)
        assertEquals(0f, stage.translationY)
        show(JSONObject().put("progress", 1.0).put("has_document", true).put("toolbar_hidden", false))
        settleViewport(false)
        layout()
        assertEquals(36, scene.paddingTop)
        assertEquals(visibleHeight, documentHost.measuredHeight)
        assertSame(original, web)
        assertEquals(0, shadowOf(web).reloadInvocations)
        assertEquals(initial, shadowOf(web).lastLoadedUrl)
    }

    @Test fun inlineVideoKeepsChromeOutOfTheWayUntilPlaybackOrVisibilityEnds() {
        complete(initial)
        applySafeInsets(top = 36, bottom = 24)
        val playing = JSONObject().put("progress", 1.0).put("has_document", true)
            .put("toolbar_hidden", false).put("video_playing", true)
        show(playing)
        settleViewport(true)
        layout()
        assertEquals(0f, stage.findViewWithTag<View>("browser_toolbar").alpha)
        assertEquals(0, sceneRoot().paddingTop)
        // Progress/scroll callbacks must not bring JIMI's bar over the video.
        show(playing.put("progress", .8))
        assertEquals(0, (documentHost.layoutParams as FrameLayout.LayoutParams).topMargin)
        show(playing.put("video_playing", false))
        settleViewport(false)
        layout()
        assertEquals(36, sceneRoot().paddingTop)
        assertTrue((documentHost.layoutParams as FrameLayout.LayoutParams).topMargin > 0)
        assertEquals(0, shadowOf(web).reloadInvocations)
    }

    @Test fun dedicatedPortraitVideoPageHidesChromeEvenWithoutPlaybackEventsAndRestoresItOnExit() {
        complete(initial)
        applySafeInsets(top = 36, bottom = 24)
        query.requestFocus()
        val player = JSONObject().put("progress", 1.0).put("has_document", true)
            .put("toolbar_hidden", false).put("video_playing", false).put("video_page", true)
        show(player)
        settleViewport(true)
        layout()
        assertFalse(query.hasFocus())
        assertEquals(0f, stage.findViewWithTag<View>("browser_toolbar").alpha)
        assertEquals(0, sceneRoot().paddingTop)
        show(player.put("progress", .2)) // Buffering/paused frame must not reveal JIMI's search box.
        page.onConfigurationChanged(Configuration(page.resources.configuration).apply {
            orientation = Configuration.ORIENTATION_PORTRAIT
        })
        layout()
        assertEquals(0f, stage.findViewWithTag<View>("browser_toolbar").alpha)
        assertEquals(0, (documentHost.layoutParams as FrameLayout.LayoutParams).topMargin)
        show(player.put("video_page", false))
        settleViewport(false)
        layout()
        assertEquals(1f, stage.findViewWithTag<View>("browser_toolbar").alpha)
        assertEquals(36, sceneRoot().paddingTop)
        assertTrue((documentHost.layoutParams as FrameLayout.LayoutParams).topMargin > 0)
        assertEquals(0, shadowOf(web).reloadInvocations)
        assertEquals(initial, shadowOf(web).lastLoadedUrl)
    }

    @Test fun baiduPortraitRouteHidesChromeThroughRealDocumentCallbacksAndFullscreenReturn() {
        complete(initial)
        applySafeInsets(top = 36, bottom = 24)
        val original = web
        val video = "https://m.baidu.com/sf/vsearch?pd=videoPage&nid=1275833191712771535"
        complete(video) // BrowserSession -> real Activity listener, no injected UI state.
        settleViewport(true)
        layout()
        assertEquals(0f, stage.findViewWithTag<View>("browser_toolbar").alpha)
        assertEquals(0, sceneRoot().paddingTop)
        val chrome = shadowOf(web).webChromeClient
        val player = FrameLayout(page)
        var hiddenCallbacks = 0
        chrome.onShowCustomView(player, WebChromeClient.CustomViewCallback { hiddenCallbacks++ })
        page.onBackPressed()
        layout()
        assertFalse(page.isFinishing)
        assertEquals(1, hiddenCallbacks)
        assertNull(player.parent)
        assertEquals(0f, stage.findViewWithTag<View>("browser_toolbar").alpha)
        shadowOf(web).webViewClient.doUpdateVisitedHistory(web, initial, false)
        settleViewport(false)
        layout()
        assertEquals(1f, stage.findViewWithTag<View>("browser_toolbar").alpha)
        assertEquals(36, sceneRoot().paddingTop)
        assertSame(original, web)
        assertEquals(0, shadowOf(web).reloadInvocations)
        assertEquals(initial, shadowOf(web).lastLoadedUrl)
    }

    @Test fun fullscreenVideoCoversCutoutsAndBackRestoresTheSameDocumentBeforeHistory() {
        complete(initial)
        applySafeInsets(top = 36, bottom = 24)
        val original = web
        val chrome = shadowOf(web).webChromeClient
        val player = FrameLayout(page)
        var callbacks = 0
        chrome.onShowCustomView(player, WebChromeClient.CustomViewCallback { callbacks++ })
        layout()
        val overlay = sceneRoot().findViewWithTag<FrameLayout>("browser_video_fullscreen")
        assertNotNull(overlay)
        assertSame(overlay, player.parent)
        assertEquals(0, sceneRoot().paddingTop)
        assertEquals(0, sceneRoot().paddingBottom)
        assertEquals(View.INVISIBLE, stage.findViewWithTag<View>("browser_toolbar").visibility)
        assertEquals(800, overlay.measuredHeight)
        assertTrue(page.window.attributes.flags and WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON != 0)
        assertTrue(page.window.decorView.systemUiVisibility and View.SYSTEM_UI_FLAG_FULLSCREEN != 0)
        page.onConfigurationChanged(Configuration(page.resources.configuration).apply {
            orientation = Configuration.ORIENTATION_LANDSCAPE
        })
        layout()
        assertSame(overlay, sceneRoot().findViewWithTag("browser_video_fullscreen"))
        assertEquals(0, sceneRoot().paddingTop)
        page.onBackPressed()
        layout()
        assertFalse(page.isFinishing)
        assertNull(sceneRoot().findViewWithTag<View>("browser_video_fullscreen"))
        assertNull(player.parent)
        assertEquals(1, callbacks)
        assertEquals(View.VISIBLE, stage.findViewWithTag<View>("browser_toolbar").visibility)
        assertEquals(36, sceneRoot().paddingTop)
        assertEquals(24, sceneRoot().paddingBottom)
        assertEquals(0, page.window.attributes.flags and WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        assertSame(original, web)
        assertEquals(0, shadowOf(web).reloadInvocations)
        chrome.onHideCustomView()
        assertEquals(1, callbacks)
    }

    @Test fun destroyingFullscreenReleasesThePlayerOnceAndKeepsExistingScreenOnPreference() {
        complete(initial)
        page.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val player = FrameLayout(page)
        var callbacks = 0
        shadowOf(web).webChromeClient.onShowCustomView(player, WebChromeClient.CustomViewCallback { callbacks++ })
        controller.pause().stop().destroy()
        pageDestroyed = true
        assertNull(player.parent)
        assertEquals(1, callbacks)
        assertTrue(page.window.attributes.flags and WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON != 0)
    }

    @Test fun aLateWarningKeepsResultsVisibleAndNeverStartsAnAutomaticRetry() {
        complete(initial)
        val original = web
        show(JSONObject().put("progress", 1.0).put("has_document", true)
            .put("error", "").put("warning", "网页加载超时，请检查网络后点击重试").put("warning_sequence", 1))
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(1))
        assertSame(original, web)
        assertEquals(View.GONE, stage.findViewWithTag<View>("browser_error").visibility)
        assertEquals(0, shadowOf(web).reloadInvocations)
        assertEquals(initial, shadowOf(web).lastLoadedUrl)
    }

    @Test fun loadingProgressDoesNotRepeatedlyReassignTheUnchangedErrorText() {
        val field = page.javaClass.getDeclaredField("errorText").apply { isAccessible = true }
        val errorText = field.get(page) as TextView
        var changes = 0
        errorText.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) { changes++ }
            override fun afterTextChanged(s: Editable?) = Unit
        })
        for (value in listOf(0.1, 0.3, 0.6, 0.9, 1.0)) {
            show(JSONObject().put("progress", value).put("has_document", true))
        }
        assertEquals(0, changes)
        val failed = JSONObject().put("progress", 1.0).put("error", "请重试")
        show(failed); show(failed)
        assertEquals(1, changes)
        assertEquals(0, shadowOf(web).reloadInvocations)
    }

    @Test fun nativeBackReturnsThroughWebHistoryBeforeClosingTheSearchSession() {
        shadowOf(web).pushEntryToHistory(initial)
        shadowOf(web).pushEntryToHistory("https://example.com/article")
        stage.findViewWithTag<View>("browser_back").performClick()
        assertFalse(page.isFinishing)
        assertEquals(mapOf("open" to true), NativeBrowserSessions.state(session))
        stage.findViewWithTag<View>("browser_back").performClick()
        assertTrue(page.isFinishing)
    }

    private fun show(state: JSONObject) {
        page.javaClass.getDeclaredMethod("onBrowserState", JSONObject::class.java).apply { isAccessible = true }.invoke(page, state)
    }
    private fun sceneRoot(): FrameLayout =
        (page.findViewById<View>(android.R.id.content) as FrameLayout).getChildAt(0) as FrameLayout
    private fun applySafeInsets(top: Int, bottom: Int) {
        val scene = sceneRoot()
        val insets = WindowInsets.Builder()
            .setInsets(WindowInsets.Type.statusBars(), Insets.of(0, 24, 0, 0))
            .setInsets(WindowInsets.Type.displayCutout(), Insets.of(0, top, 0, 0))
            .setInsets(WindowInsets.Type.navigationBars(), Insets.of(0, 0, 0, bottom))
            .build()
        // Preserve the real handler, but make this simulated device's safe
        // bounds consistent across later Robolectric window/layout dispatches.
        val listeners = ReflectionHelpers.getField<Any>(scene, "mListenerInfo")
        val original = ReflectionHelpers.getField<View.OnApplyWindowInsetsListener>(listeners, "mOnApplyWindowInsetsListener")
        scene.setOnApplyWindowInsetsListener { view, _ -> original.onApplyWindowInsets(view, insets) }
        scene.dispatchApplyWindowInsets(insets)
        layout()
    }
    private fun settleViewport(hidden: Boolean) {
        advanceMillis(400)
        page.javaClass.getDeclaredMethod("commitViewport", Boolean::class.javaPrimitiveType)
            .apply { isAccessible = true }.invoke(page, hidden)
    }
    private fun refreshAnimator(button: View = refresh): ObjectAnimator? =
        button.javaClass.getDeclaredField("rotationAnimator").apply { isAccessible = true }
            .get(button) as? ObjectAnimator
    private fun advanceMillis(millis: Long) {
        // Paused vsync is delivered when the test clock advances. One large
        // jump emits only its first frame, so advance through actual frames.
        val main = shadowOf(Looper.getMainLooper())
        repeat((millis / 16L).toInt()) { main.idleFor(Duration.ofMillis(16)) }
        if (millis % 16L != 0L) main.idleFor(Duration.ofMillis(millis % 16L))
    }
    private fun complete(url: String) {
        shadowOf(web).webViewClient.onPageStarted(web, url, null)
        shadowOf(web).webViewClient.onPageCommitVisible(web, url)
    }
    private fun reopen(url: String) {
        controller.pause().stop().destroy()
        NativeBrowserSessions.close(session)
        session = NativeBrowserSessions.open(owner.get(), mapOf("url" to url, "query" to "测试"))["session_id"] as String
        controller = Robolectric.buildActivity(NativeBrowserActivity::class.java,
            shadowOf(owner.get()).nextStartedActivity).setup().visible()
        page = controller.get()
        layout()
    }
    private fun layout() {
        val root = page.findViewById<View>(android.R.id.content)
        root.measure(View.MeasureSpec.makeMeasureSpec(480, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(800, View.MeasureSpec.EXACTLY))
        root.layout(0, 0, 480, 800)
    }
}
