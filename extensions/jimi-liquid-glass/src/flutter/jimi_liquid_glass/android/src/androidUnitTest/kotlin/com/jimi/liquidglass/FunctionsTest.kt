// 测试阅读说明：本文件覆盖“Functions”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.graphics.Color
import android.graphics.RectF
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Looper
import android.webkit.WebView
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.TextView
import java.io.File
import java.time.Duration
import java.util.UUID
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowAlertDialog

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33], manifest = Config.NONE)
class FunctionsTest {
    private fun args(root: File, permissions: List<String> = emptyList()): Map<String, Any> = mapOf(
        "root" to root.path, "entry" to "index.html", "name" to "测试功能",
        "session_id" to UUID.randomUUID().toString().replace("-", ""),
        "function_id" to "test-tool", "version" to "1.0.0", "digest" to root.name,
        "permissions" to permissions, "sdk_version" to 1)

    private fun request(activity: NativeFunctionActivity, method: String, id: String = "1") {
        val receive = NativeFunctionActivity::class.java.getDeclaredMethod("receive", String::class.java)
        receive.isAccessible = true
        receive.invoke(activity, JSONObject().put("id", id).put("method", method).put("params", JSONObject()).toString())
    }

    private fun withFeature(permissions: List<String>, appearance: Map<String, Any> = emptyMap(),
                            test: (NativeFunctionActivity, String) -> Unit) {
        val owner = Robolectric.buildActivity(Activity::class.java).setup()
        val root = pack(owner.get())
        val call = args(root, permissions) + mapOf("appearance" to appearance)
        NativeFunctionActivity.open(owner.get(), call)
        val viewer = Robolectric.buildActivity(NativeFunctionActivity::class.java, shadowOf(owner.get()).nextStartedActivity)
        try { viewer.setup(); test(viewer.get(), call["session_id"] as String) }
        finally {
            NativeFunctionSessions.closeAll()
            viewer.pause().stop().destroy()
            root.parentFile!!.parentFile!!.deleteRecursively()
            owner.pause().stop().destroy()
        }
    }

    private fun pack(activity: Activity): File =
        File(activity.filesDir, "data/function_library/" + "a".repeat(64) + "/packages/" + "b".repeat(64)).apply {
            mkdirs()
            File(this, "index.html").writeText("<script>document.body.textContent='test'</script>")
            File(this, "style.css").writeText("body{color:black}")
        }

    @Test fun filesAreRestrictedToTheSelectedPackAndVirtualHttpsOrigin() {
        val owner = Robolectric.buildActivity(Activity::class.java).setup()
        val root = pack(owner.get())
        try {
            val files = FunctionFiles(owner.get(), root.path, "one.invalid")
            assertEquals(File(root, "index.html"), files.resolve("index.html"))
            assertNull(files.resolve("../../../../secrets.json"))
            assertNull(files.resolve("/index.html"))
            assertNull(files.resolve("..\\secret"))
            File(root, ".metadata.json").writeText("{}")
            assertNull(files.resolve(".metadata.json"))
            val local = files.response(Uri.parse("https://one.invalid/index.html"))
            assertEquals(200, local.statusCode)
            assertEquals("text/html", local.mimeType)
            assertTrue(local.responseHeaders["Content-Security-Policy"]!!.contains("frame-src 'none'"))
            assertTrue(local.responseHeaders["Content-Security-Policy"]!!.contains("sandbox allow-scripts"))
            assertFalse(local.responseHeaders["Content-Security-Policy"]!!.contains("allow-same-origin"))
            local.data.close()
            for (url in listOf("file://" + root.path + "/index.html", "https://other.invalid/index.html",
                "https://one.invalid:443/index.html", "http://one.invalid/index.html",
                "https://one.invalid/../../../../secret")) {
                assertEquals(url, 404, files.response(Uri.parse(url)).statusCode)
            }
            assertThrows(IllegalArgumentException::class.java) {
                FunctionFiles(owner.get(), owner.get().filesDir.path, "one.invalid")
            }
        } finally { root.parentFile!!.parentFile!!.deleteRecursively(); owner.pause().stop().destroy() }
    }

    @Test fun featureWebviewHasNoFileAccessNetworkOrDurableBrowserStorage() {
        val owner = Robolectric.buildActivity(Activity::class.java).setup()
        val root = pack(owner.get())
        NativeFunctionActivity.open(owner.get(), args(root))
        val viewer = Robolectric.buildActivity(NativeFunctionActivity::class.java, shadowOf(owner.get()).nextStartedActivity)
        try {
            viewer.setup()
            val content = viewer.get().findViewById<android.view.ViewGroup>(android.R.id.content)
            val web = (content.getChildAt(0) as FrameLayout).getChildAt(0) as WebView
            assertTrue(web.settings.javaScriptEnabled)
            assertFalse(web.settings.allowFileAccess)
            assertFalse(web.settings.allowContentAccess)
            assertFalse(web.settings.domStorageEnabled)
            assertFalse(web.settings.databaseEnabled)
            assertTrue(web.settings.blockNetworkLoads)
            viewer.pause().stop()
            assertFalse(viewer.get().isFinishing)
        } finally { viewer.destroy(); root.parentFile!!.parentFile!!.deleteRecursively(); owner.pause().stop().destroy() }
    }

    @Test fun screenLockOrBackgroundKeepsTheFunctionPageAndOnlyExitFinishesIt() {
        val owner = Robolectric.buildActivity(Activity::class.java).setup()
        val root = pack(owner.get())
        val call = args(root)
        val id = call["session_id"] as String
        NativeFunctionActivity.open(owner.get(), call)
        val viewer = Robolectric.buildActivity(NativeFunctionActivity::class.java, shadowOf(owner.get()).nextStartedActivity)
        try {
            viewer.setup()
            assertEquals(true, NativeFunctionSessions.events(id)["active"])
            viewer.pause().stop()
            // 熄屏或切到后台只暂停网页，用户回到 JIMI 应看到同一页面而不是被退回搜索页。
            assertEquals(false, viewer.get().isFinishing)
            assertEquals(true, NativeFunctionSessions.events(id)["active"])
            viewer.restart().start().resume()
            assertEquals(true, NativeFunctionSessions.events(id)["active"])
            NativeFunctionSessions.close(id)
            assertTrue(viewer.get().isFinishing)
            assertEquals(false, NativeFunctionSessions.events(id)["active"])
        } finally {
            NativeFunctionSessions.closeAll()
            viewer.pause().stop().destroy()
            root.parentFile!!.parentFile!!.deleteRecursively()
            owner.pause().stop().destroy()
        }
    }

    @Test fun dataRequestsWaitForConsentAndRefusalDoesNotPromptAgain() = withFeature(listOf("account.read")) { activity, id ->
        request(activity, "account.get")
        assertEquals(emptyList<Any>(), NativeFunctionSessions.events(id)["events"])
        val dialog = ShadowAlertDialog.getLatestAlertDialog()
        assertTrue(dialog.isShowing)
        dialog.getButton(AlertDialog.BUTTON_NEGATIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        request(activity, "account.get", "2")
        assertFalse(dialog.isShowing)
        assertEquals(emptyList<Any>(), NativeFunctionSessions.events(id)["events"])
        assertEquals(emptyList<String>(), activity.grantedPermissions())
        request(activity, "chat.messages.list", "3")
        assertFalse(dialog.isShowing)
        assertEquals(emptyList<Any>(), NativeFunctionSessions.events(id)["events"])
    }

    @Test fun recommendationRequiresSeparateConsentEvenAfterAccountAccess() =
        withFeature(listOf("account.read", "personalization.read")) { activity, id ->
            request(activity, "account.get")
            ShadowAlertDialog.getLatestAlertDialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick()
            shadowOf(Looper.getMainLooper()).idle()
            NativeFunctionSessions.events(id)
            request(activity, "personalization.get", "2")
            assertEquals(emptyList<Any>(), NativeFunctionSessions.events(id)["events"])
            val dialog = ShadowAlertDialog.getLatestAlertDialog()
            assertTrue(dialog.isShowing)
            dialog.getButton(AlertDialog.BUTTON_NEGATIVE).performClick()
            shadowOf(Looper.getMainLooper()).idle()
            assertEquals(listOf("account.read"), activity.grantedPermissions())
            request(activity, "personalization.get", "3")
            assertEquals(emptyList<Any>(), NativeFunctionSessions.events(id)["events"])
        }

    @Test fun consentQueuesOnlyDeclaredCapabilityAndCloseRejectsLateResponses() = withFeature(listOf("account.read")) { activity, id ->
        request(activity, "account.get")
        ShadowAlertDialog.getLatestAlertDialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        val event = (NativeFunctionSessions.events(id)["events"] as List<*>).single() as Map<*, *>
        assertEquals("account.get", event["method"])
        assertEquals(listOf("account.read"), event["granted"])
        val response = mapOf("session_id" to id, "id" to event["id"], "result" to mapOf("nickname" to "本地测试"))
        assertEquals(true, NativeFunctionSessions.result(response)["accepted"])
        assertEquals(false, NativeFunctionSessions.result(response)["accepted"])
        activity.onBackPressed()
        assertEquals(false, NativeFunctionSessions.events(id)["active"])
        assertEquals(false, NativeFunctionSessions.result(response)["accepted"])
    }

    @Test fun revocationIsTrustedAndSurvivesPageNavigation() = withFeature(listOf("ui.appearance.write")) { activity, id ->
        request(activity, "ui.appearance.set")
        ShadowAlertDialog.getLatestAlertDialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        val event = (NativeFunctionSessions.events(id)["events"] as List<*>).single() as Map<*, *>
        val show = NativeFunctionActivity::class.java.getDeclaredMethod("showPermissions").apply { isAccessible = true }
        show.invoke(activity)
        ShadowAlertDialog.getLatestAlertDialog().getButton(AlertDialog.BUTTON_NEUTRAL).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        val reset = NativeFunctionActivity::class.java.getDeclaredMethod("resetDocument").apply { isAccessible = true }
        reset.invoke(activity)
        val revoked = (NativeFunctionSessions.events(id)["events"] as List<*>).single() as Map<*, *>
        assertEquals("__permission_revoked__", revoked["method"])
        assertEquals("", revoked["id"])
        assertEquals(false, NativeFunctionSessions.result(mapOf("session_id" to id, "id" to event["id"], "result" to true))["accepted"])
        request(activity, "__permission_revoked__", "2")
        request(activity, "__share__", "3")
        assertEquals(emptyList<Any>(), NativeFunctionSessions.events(id)["events"])
    }

    @Test fun permissionWaitingTimesOutAndReleasesItsDialog() = withFeature(listOf("account.read")) { activity, id ->
        request(activity, "account.get")
        val dialog = ShadowAlertDialog.getLatestAlertDialog()
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(91))
        assertFalse(dialog.isShowing)
        assertEquals(emptyList<Any>(), NativeFunctionSessions.events(id)["events"])
        request(activity, "account.get", "2")
        assertTrue(ShadowAlertDialog.getLatestAlertDialog().isShowing)
    }

    @Test fun hostShareButtonProducesOneTrustedEventBeforeClosing() = withFeature(emptyList()) { activity, id ->
        val content = activity.findViewById<android.view.ViewGroup>(android.R.id.content).getChildAt(0) as FrameLayout
        val button = (0 until content.childCount).map { content.getChildAt(it) }.single { it.contentDescription == "分享功能" }
        button.performClick(); button.performClick()
        val state = NativeFunctionSessions.events(id)
        assertEquals(true, state["active"])
        val share = (state["events"] as List<*>).single() as Map<*, *>
        assertEquals("__share__", share["method"])
        assertEquals("", share["id"])
    }

    @Test fun allHostIconsAreCentredInsideTheirTouchTargets() = withFeature(emptyList()) { activity, _ ->
        val content = activity.findViewById<android.view.ViewGroup>(android.R.id.content).getChildAt(0) as FrameLayout
        val buttons = (0 until content.childCount).map { content.getChildAt(it) }.filterIsInstance<ImageButton>()
        assertEquals(setOf("退出功能", "功能权限", "分享功能"), buttons.map { it.contentDescription }.toSet())
        for (button in buttons) {
            val size = button.layoutParams.width
            val spec = android.view.View.MeasureSpec.makeMeasureSpec(size, android.view.View.MeasureSpec.EXACTLY)
            button.measure(spec, spec); button.layout(0, 0, size, size)
            assertEquals(ImageView.ScaleType.CENTER, button.scaleType)
            assertEquals(0, button.paddingLeft + button.paddingRight + button.paddingTop + button.paddingBottom)
            val image = RectF(button.drawable.bounds)
            button.imageMatrix.mapRect(image)
            assertEquals(button.contentDescription.toString(), size / 2f, image.centerX(), .01f)
            assertEquals(button.contentDescription.toString(), size / 2f, image.centerY(), .01f)
            assertEquals(image.width(), image.height(), .01f)
        }
    }

    @Test fun permissionDialogsUseHostAppearanceAndStillRequireConsent() = withFeature(listOf("account.read"),
        mapOf("bgcolor" to "#18222E", "text" to "#F1F5FB", "subtext" to "#A3B4C8", "accent" to "#009988")) { activity, id ->
        request(activity, "account.get")
        val dialog = ShadowAlertDialog.getLatestAlertDialog()
        val density = activity.resources.displayMetrics.density
        assertEquals(.45f, dialog.window!!.attributes.dimAmount, .001f)
        val background = dialog.window!!.decorView.background as GradientDrawable
        assertEquals(Color.parseColor("#18222E"), background.color!!.defaultColor)
        assertEquals(28 * density, background.cornerRadius, 1f)
        val all = mutableListOf<TextView>()
        fun collect(view: android.view.View) {
            if (view is TextView) all.add(view)
            if (view is android.view.ViewGroup) for (index in 0 until view.childCount) collect(view.getChildAt(index))
        }
        collect(dialog.window!!.decorView)
        val heading = all.single { it.text.toString().startsWith("允许“") }
        assertEquals(Color.parseColor("#F1F5FB"), heading.currentTextColor)
        assertEquals(20 * activity.resources.displayMetrics.scaledDensity, heading.textSize, .1f)
        assertFalse(dialog.getButton(AlertDialog.BUTTON_POSITIVE).isAllCaps)
        assertEquals(Color.parseColor("#009988"), dialog.getButton(AlertDialog.BUTTON_POSITIVE).currentTextColor)
        assertEquals(emptyList<Any>(), NativeFunctionSessions.events(id)["events"])
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(listOf("account.read"), activity.grantedPermissions())
    }

    @Test fun invalidPresentationValuesCannotBreakPermissionPrompt() {
        val defaults = FunctionChromeStyle()
        assertEquals(defaults, FunctionChromeStyle.from(mapOf("text" to "not-a-color", "bgcolor" to 3,
            "radius" to -10, "inset" to Double.NaN, "title_size" to 300)))
    }

    @Test fun callerCannotReviveClosedLeaseOrSupplyUnknownPermissions() {
        val owner = Robolectric.buildActivity(Activity::class.java).setup()
        val root = pack(owner.get())
        try {
            val call = args(root)
            NativeFunctionSessions.close(call["session_id"] as String)
            assertThrows(IllegalArgumentException::class.java) { NativeFunctionActivity.open(owner.get(), call) }
            assertThrows(IllegalArgumentException::class.java) { NativeFunctionActivity.open(owner.get(), args(root, listOf("credentials.read"))) }
            val files = FunctionFiles(owner.get(), root.path, "one.invalid", "host-owned-sdk")
            val sdk = files.response(Uri.parse("https://one.invalid/__jimi__/sdk.js"))
            assertEquals("host-owned-sdk", sdk.data.bufferedReader().use { it.readText() })
        } finally { NativeFunctionSessions.closeAll(); root.parentFile!!.parentFile!!.deleteRecursively(); owner.pause().stop().destroy() }
    }

    @Test fun pendingCallsAreBoundedBeforePermissionAndMenuIsDismissedOnExit() = withFeature(listOf("account.read")) { activity, id ->
        for (i in 1..10) request(activity, "account.get", i.toString())
        ShadowAlertDialog.getLatestAlertDialog().getButton(AlertDialog.BUTTON_POSITIVE).performClick()
        shadowOf(Looper.getMainLooper()).idle()
        assertEquals(8, (NativeFunctionSessions.events(id)["events"] as List<*>).size)
        assertEquals(emptyList<Any>(), NativeFunctionSessions.events(id)["events"])
        val show = NativeFunctionActivity::class.java.getDeclaredMethod("showPermissions").apply { isAccessible = true }
        show.invoke(activity)
        val old = ShadowAlertDialog.getLatestAlertDialog()
        show.invoke(activity)
        assertFalse(old.isShowing)
        val menu = ShadowAlertDialog.getLatestAlertDialog()
        assertTrue(menu.isShowing)
        NativeFunctionSessions.close(id)
        assertFalse(menu.isShowing)
    }

    @Test fun rendererFailureReleasesLeaseAndRemovesTheWebview() = withFeature(emptyList()) { activity, id ->
        val content = activity.findViewById<android.view.ViewGroup>(android.R.id.content).getChildAt(0) as FrameLayout
        val web = content.getChildAt(0) as WebView
        val crash = object : android.webkit.RenderProcessGoneDetail() {
            override fun didCrash() = true
            override fun rendererPriorityAtExit() = 0
        }
        assertTrue(web.webViewClient.onRenderProcessGone(web, crash))
        assertEquals(false, NativeFunctionSessions.events(id)["active"])
        assertNull(web.parent)
        assertTrue(activity.isFinishing)
    }

    @Test fun draggedFunctionsShiftIntoTheInsertionGapWithNoDuplicateIds() {
        val ids = listOf("a", "b", "c", "d")
        assertEquals(listOf("b", "c", "d", "a"), reorderedFunctions(ids, "a", 3))
        assertEquals(ids, reorderedFunctions(listOf("b", "c", "d", "a"), "a", 0))
        assertSame(ids, reorderedFunctions(ids, "missing", 0))
        assertSame(ids, reorderedFunctions(ids, "a", 9))
        assertSame(ids, reorderedFunctions(ids, "b", 1))
    }
}
