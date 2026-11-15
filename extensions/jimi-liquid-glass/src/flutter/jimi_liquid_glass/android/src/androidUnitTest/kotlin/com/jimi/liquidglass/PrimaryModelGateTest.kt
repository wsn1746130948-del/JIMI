// 测试阅读说明：本文件覆盖“Primary Model Gate”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import org.json.JSONObject
import org.json.JSONArray
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33], manifest = Config.NONE)
class PrimaryModelGateTest {
    private fun model(revision: Long, content: Long, label: String = "old", generation: String = "one") =
        JSONObject().put("generation", generation).put("revision", revision).put("content_revision", content)
            .put("friends", label).put("tab", 0).put("nav_ack", 0).put("dismiss_focus", 0)
            .put("safe_insets", JSONObject().put("top", 24)).put("dark", false)
            .put("accent", "#0088ff").put("advanced", false).put("wallpaper", "")

    @Test fun shellDuringMotionMergesIntoPendingContentAndRejectsStaleGeneration() {
        val gate = PrimaryModelGate(model(1, 1))
        gate.motionChanged(true)
        gate.accept(model(2, 2, "pending"))
        val shell = JSONObject().put("generation", "one").put("revision", 3)
            .put("content_revision", 2).put("nav_ack", 8).put("tab", 2)
        val projected = requireNotNull(gate.acceptShell(shell))
        assertEquals("old", projected.getString("friends"))
        assertEquals(2, projected.getInt("tab"))
        assertNull(gate.acceptShell(JSONObject(shell.toString()).put("generation", "old")))
        assertNull(gate.acceptShell(JSONObject(shell.toString()).put("content_revision", 1)))
        val settled = requireNotNull(gate.motionChanged(false))
        assertEquals("pending", settled.getString("friends"))
        assertEquals(8, settled.getInt("nav_ack"))
    }

    @Test fun shellKeepsRowsIdentityWhileNewContentReplacesIt() {
        val a = JSONArray().put(JSONObject().put("id", "a"))
        val b = JSONArray().put(JSONObject().put("id", "b"))
        val gate = PrimaryModelGate(model(1, 1).put("friends", a))
        val shell = JSONObject().put("generation", "one").put("revision", 2)
            .put("content_revision", 1).put("tab", 2)
        assertSame(a, requireNotNull(gate.acceptShell(shell)).getJSONArray("friends"))
        assertSame(b, requireNotNull(gate.accept(model(3, 2).put("friends", b))).getJSONArray("friends"))
    }

    @Test fun movingCoalescesContentButNavigationFocusAndInsetsApplyImmediately() {
        val gate = PrimaryModelGate(model(1, 1))
        gate.motionChanged(true)
        val next = model(2, 2, "new").put("tab", 2).put("nav_ack", 4).put("dismiss_focus", 9)
            .put("safe_insets", JSONObject().put("top", 32))
        val projected = requireNotNull(gate.accept(next))
        assertEquals("old", projected.getString("friends"))
        assertEquals(1, projected.getInt("content_revision"))
        assertEquals(2, projected.getInt("revision"))
        assertEquals(2, projected.getInt("tab"))
        assertEquals(4, projected.getInt("nav_ack"))
        assertEquals(9, projected.getInt("dismiss_focus"))
        assertEquals(32, projected.getJSONObject("safe_insets").getInt("top"))
        assertEquals("new", requireNotNull(gate.motionChanged(false)).getString("friends"))
        assertNull(gate.motionChanged(false))
    }

    @Test fun onlyTheLatestBusinessSnapshotIsCommittedAtRest() {
        val gate = PrimaryModelGate(model(1, 1))
        gate.motionChanged(true)
        for (revision in 2L..8L) {
            assertNull(gate.accept(model(revision, revision, "data-$revision")))
            assertEquals("old", gate.current.getString("friends"))
        }
        assertEquals("data-8", requireNotNull(gate.motionChanged(false)).getString("friends"))
        assertEquals(8, gate.current.getInt("content_revision"))
    }

    @Test fun heartbeatAndQueuedContentDoNotRecomposeTheVisibleShellDuringMotion() {
        val initial = model(1, 1)
        val gate = PrimaryModelGate(initial)
        gate.motionChanged(true)
        assertNull(gate.accept(model(2, 1)))
        assertSame(initial, gate.current)
        assertNull(gate.accept(model(3, 2, "queued")))
        assertSame(initial, gate.current)
        // Only the actual focus command wakes the native composition, while
        // retaining the older list graph until the transition settles.
        val focus = requireNotNull(gate.accept(model(4, 2, "queued").put("dismiss_focus", 1)))
        assertEquals("old", focus.getString("friends"))
        assertEquals(1, focus.getInt("dismiss_focus"))
        assertEquals("queued", requireNotNull(gate.motionChanged(false)).getString("friends"))
    }

    @Test fun olderRevisionCannotReplaceEitherTheQueuedOrProjectedModel() {
        val gate = PrimaryModelGate(model(1, 1))
        gate.motionChanged(true)
        gate.accept(model(7, 7, "latest").put("tab", 2))
        assertNull(gate.accept(model(6, 6, "stale").put("tab", 1)))
        assertEquals(2, gate.current.getInt("tab"))
        assertEquals("latest", requireNotNull(gate.motionChanged(false)).getString("friends"))
    }

    @Test fun navigationAcknowledgementsKeepTheLatestQueuedContentAndUrgentGeometry() {
        val gate = PrimaryModelGate(model(1, 1))
        gate.motionChanged(true)
        gate.accept(model(2, 2, "new"))
        gate.accept(model(3, 2, "new").put("nav_ack", 5).put("tab", 2))
        val finished = requireNotNull(gate.motionChanged(false))
        assertEquals("new", finished.getString("friends"))
        assertEquals(5, finished.getInt("nav_ack"))
        assertEquals(2, finished.getInt("tab"))
    }

    @Test fun paletteWallpaperAndAdvancedChangesNeverWaitForTheNavigationGate() {
        for ((field, value) in listOf("dark" to true, "accent" to "#ff0000",
                "advanced" to true, "wallpaper" to "/private/new.jpg")) {
            val gate = PrimaryModelGate(model(1, 1))
            gate.motionChanged(true)
            gate.accept(model(2, 2, "queued"))
            val theme = model(3, 3, "theme").put(field, value)
            assertSame(theme, gate.accept(theme))
            assertEquals("theme", gate.current.getString("friends"))
            assertNull(gate.motionChanged(false))
        }
    }

    @Test fun aNewGenerationDiscardsPendingDataAndOldCompositionCallbacks() {
        val gate = PrimaryModelGate(model(1, 1))
        gate.motionChanged(true)
        gate.accept(model(2, 2, "queued"))
        val replacement = model(1, 1, "fresh", generation = "two")
        assertSame(replacement, gate.accept(replacement))
        assertFalse(gate.moving)
        gate.motionChanged(true, "two")
        gate.accept(model(2, 2, "fresh update", generation = "two"))
        assertNull(gate.motionChanged(false, "one"))
        assertTrue(gate.moving)
        assertEquals("fresh", gate.current.getString("friends"))
        assertEquals("fresh update", requireNotNull(gate.motionChanged(false, "two")).getString("friends"))
    }

    @Test fun idleUpdatesAndGeometryOnlyChangesKeepTheirNormalBehavior() {
        val gate = PrimaryModelGate(model(1, 1))
        val idle = model(2, 2, "idle")
        assertSame(idle, gate.accept(idle))
        gate.motionChanged(true)
        val geometry = model(3, 2, "idle").put("safe_insets", JSONObject().put("bottom", 21))
        assertSame(geometry, gate.accept(geometry))
        assertNull(gate.motionChanged(false))
    }

    @Test fun navigationProjectionAndPendingCommitNeverSerializeTheCompleteModel() {
        fun guarded(value: JSONObject) = object : JSONObject(value.toString()) {
            override fun toString(): String = throw AssertionError("Full model serialization in native navigation")
        }
        val gate = PrimaryModelGate(guarded(model(1, 1)))
        val incoming = guarded(model(2, 2, "new").put("tab", 2))
        gate.motionChanged(true)
        val projected = requireNotNull(gate.accept(incoming))
        assertEquals("old", projected.getString("friends"))
        assertEquals(2, projected.getInt("tab"))
        assertSame(incoming, gate.motionChanged(false))
    }
}
