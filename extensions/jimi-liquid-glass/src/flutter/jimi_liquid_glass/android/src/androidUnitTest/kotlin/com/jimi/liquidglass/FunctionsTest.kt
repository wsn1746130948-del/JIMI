// 测试阅读说明：本文件覆盖“Functions”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.Looper
import android.webkit.WebView
import android.widget.FrameLayout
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

    private fun withFeature(permissions: List<String>, test: (NativeFunctionActivity, String) -> Unit) {
        val owner = Robolectric.buildActivity(Activity::class.java).setup()
        val root = pack(owner.get())
        val call = args(root, permissions)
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
            assertTrue(viewer.get().isFinishing)
        } finally { viewer.destroy(); root.parentFile!!.parentFile!!.deleteRecursively(); owner.pause().stop().destroy() }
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
