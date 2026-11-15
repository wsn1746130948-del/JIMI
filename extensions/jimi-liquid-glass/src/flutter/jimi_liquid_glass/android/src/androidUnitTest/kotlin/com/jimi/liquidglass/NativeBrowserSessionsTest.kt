// 测试阅读说明：本文件覆盖“Native Browser Sessions”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import android.app.Activity
import android.content.ComponentName
import android.content.Intent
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

/** Registry only: starting an Intent in a shadow does not load a real website. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33])
@LooperMode(LooperMode.Mode.PAUSED)
class NativeBrowserSessionsTest {
    private lateinit var owner: ActivityController<Activity>
    private val ids = mutableListOf<String>()
    private val closed = mutableListOf<String>()
    private val args = mapOf("url" to "https://www.baidu.com/s?wd=test", "query" to "test")
    @Before fun setUp() {
        owner = Robolectric.buildActivity(Activity::class.java).setup().visible()
        NativeBrowserSessions.setClosedListener { closed.add(it) }
    }
    @After fun tearDown() {
        ids.forEach { NativeBrowserSessions.close(it) }
        NativeBrowserSessions.setClosedListener(null)
        owner.pause().stop().destroy()
    }
    private fun open(): String = (NativeBrowserSessions.open(owner.get(), args)["session_id"] as String)
        .also { ids.add(it) }

    @Test fun installedManifestDeclaresThePrivateBrowserAndItsNativeTheme() {
        val activity = owner.get()
        @Suppress("DEPRECATION")
        val info = activity.packageManager.getActivityInfo(
            ComponentName(activity, NativeBrowserActivity::class.java), 0)
        assertTrue(info.enabled)
        assertFalse(info.exported)
        assertNotEquals(0, info.theme)
        assertEquals("JimiNativeBrowserTheme", activity.resources.getResourceEntryName(info.theme))
        assertTrue(NativeBrowserSessions.supported(activity))
    }

    @Test fun doubleOpenCoalescesAndWrongSessionCannotCloseTheCurrentBrowser() {
        val id = open()
        val intent = shadowOf(owner.get()).nextStartedActivity
        assertEquals(NativeBrowserActivity::class.java.name, intent.component?.className)
        assertEquals(id, intent.getStringExtra(NativeBrowserSessions.EXTRA_SESSION))
        assertEquals(id, open())
        assertNull(shadowOf(owner.get()).nextStartedActivity)
        assertEquals(mapOf("open" to true), NativeBrowserSessions.state(id))
        assertEquals(mapOf("closed" to false), NativeBrowserSessions.close("other"))
        assertEquals(mapOf("open" to true), NativeBrowserSessions.state(id))
        assertEquals(mapOf("closed" to true), NativeBrowserSessions.close(id))
        assertEquals(mapOf("open" to false), NativeBrowserSessions.state(id))
        assertEquals(listOf(id), closed)
        assertEquals(mapOf("closed" to false), NativeBrowserSessions.close(id))
        assertEquals(listOf(id), closed)
    }

    @Test fun firstOpenRejectsUnsafeLinksBeforeCreatingAnActivity() {
        for (url in listOf("file:///sdcard/private", "javascript:alert(1)", "intent://search")) {
            assertThrows(IllegalArgumentException::class.java) {
                NativeBrowserSessions.open(owner.get(), mapOf("url" to url))
            }
        }
        assertNull(shadowOf(owner.get()).nextStartedActivity)
        assertFalse(NativeBrowserSessions.supported(null))
        assertTrue(NativeBrowserSessions.supported(owner.get()))
        owner.get().finish()
        assertFalse(NativeBrowserSessions.supported(owner.get()))
    }

    @Test fun aNewControllerNeverAdoptsAnOldSessionAndLateCloseCannotCloseItsReplacement() {
        fun request(token: String): String = (NativeBrowserSessions.open(owner.get(), args +
            ("client_request_id" to token))["session_id"] as String).also { ids.add(it) }
        val old = request("1".repeat(32))
        assertEquals(old, request("1".repeat(32)))
        val newer = request("2".repeat(32))
        assertNotEquals(old, newer)
        assertEquals(mapOf("open" to false), NativeBrowserSessions.state(old))
        assertEquals(mapOf("open" to true), NativeBrowserSessions.state(newer))
        assertEquals(mapOf("closed" to false), NativeBrowserSessions.close(old))
        assertEquals(mapOf("open" to true), NativeBrowserSessions.state(newer))
    }

    @Test fun anOrphanActivityCannotRestoreABrowserBeforeTheAppReestablishesItsGates() {
        val id = "a".repeat(32)
        val intent = Intent(owner.get(), NativeBrowserActivity::class.java)
            .putExtra(NativeBrowserSessions.EXTRA_SESSION, id)
            .putExtra(NativeBrowserSessions.EXTRA_ARGS,
                """{"url":"https://www.baidu.com/s?wd=orphan","query":"orphan"}""")
        val orphan = Robolectric.buildActivity(NativeBrowserActivity::class.java, intent).create()
        try {
            assertTrue(orphan.get().isFinishing)
            assertNull(orphan.get().findViewById<android.view.View>(android.R.id.content)
                ?.findViewWithTag<android.view.View>("browser_query"))
            assertEquals(mapOf("open" to false), NativeBrowserSessions.state(id))
            assertNull(shadowOf(owner.get()).nextStartedActivity)
        } finally { orphan.destroy() }
    }

    @Test fun cancellationBeforeDispatchPreventsALateActivityLaunch() {
        val token = "3".repeat(32)
        assertEquals(mapOf("cancelled" to true), NativeBrowserSessions.cancelRequest(token))
        assertThrows(IllegalArgumentException::class.java) {
            NativeBrowserSessions.open(owner.get(), args + ("client_request_id" to token))
        }
        assertNull(shadowOf(owner.get()).nextStartedActivity)
        assertTrue(closed.isEmpty())
    }

    @Test fun cancellationAfterOpenClosesOnlyTheMatchingRequestAndCannotCloseItsReplacement() {
        fun request(token: String): String = (NativeBrowserSessions.open(owner.get(), args +
            ("client_request_id" to token))["session_id"] as String).also { ids.add(it) }
        val oldToken = "4".repeat(32)
        val old = request(oldToken)
        NativeBrowserSessions.cancelRequest(oldToken)
        assertEquals(mapOf("open" to false), NativeBrowserSessions.state(old))
        val newer = request("5".repeat(32))
        NativeBrowserSessions.cancelRequest(oldToken)
        assertEquals(mapOf("open" to true), NativeBrowserSessions.state(newer))
        assertEquals(listOf(old), closed)
        assertThrows(IllegalArgumentException::class.java) {
            NativeBrowserSessions.open(owner.get(), args + ("client_request_id" to oldToken))
        }
        assertEquals(mapOf("open" to true), NativeBrowserSessions.state(newer))
    }
}
