// 测试阅读说明：本文件覆盖“Chat Avatar Handoff”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import android.os.Looper
import android.view.View
import androidx.compose.ui.geometry.Rect
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.StandardMethodCodec
import java.nio.ByteBuffer
import java.time.Duration
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33], manifest = Config.NONE, qualifiers = "xhdpi")
@LooperMode(LooperMode.Mode.PAUSED)
class ChatAvatarHandoffTest {
    private val view = View(RuntimeEnvironment.getApplication())
    private val calls = mutableListOf<MethodCall>()
    private val messenger = object : BinaryMessenger {
        override fun send(channel: String, message: ByteBuffer?) {
            calls.add(StandardMethodCodec.INSTANCE.decodeMethodCall(requireNotNull(message).duplicate().apply { flip() }))
        }

        override fun send(channel: String, message: ByteBuffer?, callback: BinaryMessenger.BinaryReply?) {
            send(channel, message)
            callback?.reply(null)
        }

        override fun setMessageHandler(channel: String, handler: BinaryMessenger.BinaryMessageHandler?) = Unit
    }
    private val owner = ChatAvatarHandoff(view, null, MethodChannel(messenger, "avatar-test"))
    private val bounds = Rect(8f, 60f, 58f, 110f)
    private val peer = "dm:15"
    private val group = "group:15"

    private class Reply : MethodChannel.Result {
        val successes = mutableListOf<Any?>()
        override fun success(result: Any?) { successes.add(result) }
        override fun notImplemented() = error("Unexpected missing method")
        override fun error(code: String, message: String?, details: Any?) =
            throw AssertionError("Unexpected error: " + code)
    }

    @Test
    fun unavailableWindowImmediatelyForwardsOnlyTheOrdinaryChatAction() {
        owner.attach(peer) { bounds }
        val event = JSONObject().put("name", "chat").put("payload", JSONObject().put("flight_id", peer))
        owner.action(event)
        assertEquals(1, calls.size)
        assertEquals("action", calls.single().method)
        assertEquals(event.toString(), calls.single().arguments)
        assertEquals("", owner.hidden)
        owner.dispose()
        owner.action(event)
        assertEquals(1, calls.size)
    }

    @Test
    fun onlyTheMaskedConversationSendsLogicalAvatarGeometry() {
        val reply = Reply()
        var current = Rect.Zero
        var reads = 0
        val lookup = { ++reads; current }
        owner.attach(peer, lookup)
        owner.attach(group) { error("unselected avatar geometry requested") }
        repeat(120) {
            current = bounds.translate(0f, it.toFloat())
            owner.positionChanged(peer)
            owner.positionChanged(group)
        }
        current = bounds
        assertEquals(0, reads)
        assertTrue(calls.isEmpty())
        owner.mask(peer, reply)
        val density = view.resources.displayMetrics.density.toDouble()
        val initial = listOf(8 / density, 60 / density, 50 / density, 50 / density)
        assertEquals(listOf(initial), reply.successes)
        assertEquals(peer, owner.hidden)

        assertEquals(1, reads)
        owner.positionChanged(group)
        owner.positionChanged(peer)
        assertTrue(calls.isEmpty())
        current = bounds.copy(bottom = 120f)
        owner.positionChanged(peer)
        assertEquals("avatarPosition", calls.single().method)
        assertEquals(mapOf("id" to peer, "bounds" to listOf(8 / density, 60 / density, 50 / density, 60 / density)),
            calls.single().arguments)
        // A recycled row's late disposal cannot detach its replacement.
        owner.detach(peer) { bounds }
        assertEquals(1, calls.size)
        owner.detach(peer, lookup)
        assertEquals(mapOf("id" to peer, "bounds" to null), calls.last().arguments)
    }

    @Test
    fun unmaskingAnUnavailableViewAlwaysFinishesTheHandover() {
        val lookup = { bounds }
        owner.attach(peer, lookup)
        owner.mask(peer, Reply())
        val release = Reply()
        owner.mask("", release)
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(500))
        assertEquals("", owner.hidden)
        assertEquals(1, release.successes.size)
        assertNull(release.successes.single())
        owner.detach(peer, lookup)
        assertTrue(calls.isEmpty())
    }
}
