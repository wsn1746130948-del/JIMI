package com.jimi.liquidglass

import android.app.Activity
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Canvas
import android.os.Looper
import android.text.Editable
import android.text.TextWatcher
import android.view.View
import android.view.inputmethod.EditorInfo
import android.webkit.WebView
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.TextView
import java.time.Duration
import kotlin.math.cos
import kotlin.math.sin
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

/** Native UI tests only: Robolectric's WebView never contacts a search site. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33])
@LooperMode(LooperMode.Mode.PAUSED)
class NativeBrowserActivityTest {
    private lateinit var owner: ActivityController<Activity>
    private lateinit var controller: ActivityController<NativeBrowserActivity>
    private lateinit var page: NativeBrowserActivity
    private var session = ""
    private val initial = "https://www.baidu.com/s?wd=test"
    private val stage: FrameLayout get() {
        val root = (page.findViewById<View>(android.R.id.content) as FrameLayout).getChildAt(0) as FrameLayout
        return root.getChildAt(0) as FrameLayout
    }
    private val documentHost: FrameLayout get() = stage.getChildAt(0) as FrameLayout
    private val web: WebView get() = documentHost.getChildAt(0) as WebView
    private val query: EditText get() = stage.findViewWithTag("browser_query")

    @Before fun setUp() {
        owner = Robolectric.buildActivity(Activity::class.java).setup().visible()
        session = NativeBrowserSessions.open(owner.get(), mapOf("url" to initial, "query" to "测试"))["session_id"] as String
        val intent = shadowOf(owner.get()).nextStartedActivity
        controller = Robolectric.buildActivity(NativeBrowserActivity::class.java, intent).setup().visible()
        page = controller.get()
        layout()
    }

    @After fun tearDown() {
        controller.pause().stop().destroy()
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

    @Test fun refreshArrowMeetsTheClockwiseArcAndPointsAlongItsTangentAfterResize() {
        val refresh = stage.findViewWithTag<View>("browser_refresh")
        for (size in listOf(48, 64)) {
            val pixels = (size * page.resources.displayMetrics.density).toInt()
            refresh.layout(0, 0, pixels, pixels)
            val canvas = Canvas()
            refresh.draw(canvas)
            val drawing = shadowOf(canvas)
            assertEquals(1, drawing.arcPaintHistoryCount)
            assertEquals(1, drawing.pathPaintHistoryCount)
            val arc = drawing.getDrawnArc(0)
            val arrow = shadowOf(drawing.getDrawnPath(0)).points
            assertEquals(3, arrow.size)
            assertTrue(arc.sweepAngle > 0f)
            val endAngle = Math.toRadians((arc.startAngle + arc.sweepAngle).toDouble())
            val radius = arc.oval.width() / 2f
            val tip = arrow[1]
            assertEquals(arc.oval.centerX() + radius * cos(endAngle).toFloat(), tip.x, 0.001f)
            assertEquals(arc.oval.centerY() + radius * sin(endAngle).toFloat(), tip.y, 0.001f)
            val headX = tip.x - (arrow.first().x + arrow.last().x) / 2f
            val headY = tip.y - (arrow.first().y + arrow.last().y) / 2f
            val tangentX = -sin(endAngle).toFloat(); val tangentY = cos(endAngle).toFloat()
            assertEquals(0f, headX * tangentY - headY * tangentX, 0.001f)
            assertTrue(headX * tangentX + headY * tangentY > 0f)
        }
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
    private fun complete(url: String) {
        shadowOf(web).webViewClient.onPageStarted(web, url, null)
        shadowOf(web).webViewClient.onPageCommitVisible(web, url)
    }
    private fun layout() {
        val root = page.findViewById<View>(android.R.id.content)
        root.measure(View.MeasureSpec.makeMeasureSpec(480, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(800, View.MeasureSpec.EXACTLY))
        root.layout(0, 0, 480, 800)
    }
}
