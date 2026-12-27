package com.jimi.liquidglass

import android.app.Notification
import android.app.Service
import android.content.ComponentName
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Looper
import org.junit.After
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode
import java.util.concurrent.Executor
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33])
@LooperMode(LooperMode.Mode.PAUSED)
class MusicPlaybackServiceTest {
    private val app get() = RuntimeEnvironment.getApplication()
    private val commands = mutableListOf<String>()
    private fun lease() = MusicPlaybackLease(app, { op, ms -> commands.add("$op:$ms") },
        { commands.add("blocked") })
    private fun MusicPlaybackLease.state(requested: Boolean, playing: Boolean = requested) =
        update("本地示例", "测试", 8000, 123, true, requested, playing)

    @After fun clean() { MusicPlaybackLease.current?.close() }

    @Test fun homeAndScreenOffKeepTheSamePlayerUntilPauseOrAccountClose() {
        val documents = MusicDocuments(app, MusicDocuments.key("test-background"))
        val catalogue = OpenMusic.load(app)
        val player = LifeMusicPlayer(app, documents, Executor { it.run() }) {}
        try {
            player.open(MusicShelf(), true, catalogue)
            assertNull(MusicPlaybackLease.current)
            player.transport("play")
            val owner = checkNotNull(MusicPlaybackLease.current)
            assertTrue(owner.foreground)
            player.background()
            player.visibility(false)
            assertSame(owner, MusicPlaybackLease.current)
            assertTrue(owner.foreground)
            owner.dispatch("next")
            assertEquals(catalogue.installed[1].key, player.trackId)
            owner.dispatch("pause")
            assertFalse(owner.foreground)
            player.visibility(true)
            owner.dispatch("play")
            assertTrue(owner.foreground)
        } finally {
            player.close()
        }
        assertNull(MusicPlaybackLease.current)
    }

    @Test fun manifestDeclaresPrivateSameProcessMediaService() {
        val info = app.packageManager.getServiceInfo(ComponentName(app, MusicPlaybackService::class.java), 0)
        assertFalse(info.exported)
        assertEquals(app.applicationInfo.processName, info.processName)
        assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK, info.foregroundServiceType)
        assertTrue(info.flags and ServiceInfo.FLAG_STOP_WITH_TASK != 0)
    }

    @Test fun noServiceForIdleAndOnlyOneStartThroughBuffering() {
        val current = lease()
        current.state(false)
        assertNull(shadowOf(app).nextStartedService)
        current.state(true, false)
        current.state(true)
        assertTrue(commands.toString(), current.foreground)
        assertEquals(MusicPlaybackLease.START, shadowOf(app).nextStartedService.action)
        assertNull(shadowOf(app).nextStartedService)
        current.state(false)
        assertFalse(current.foreground)
        assertNotNull(shadowOf(app).nextStoppedService)
        current.dispatch("play")
        assertEquals(listOf("play:0"), commands)
        shadowOf(Looper.getMainLooper()).idleFor(31, TimeUnit.SECONDS)
        assertNull(MusicPlaybackLease.current)
        current.dispatch("next")
        assertEquals(1, commands.size)
    }

    @Test fun notificationControlsAndStaleAccountActions() {
        val service = Robolectric.buildService(MusicPlaybackService::class.java).create()
        val host = service.get()
        val current = lease()
        current.state(true)
        assertEquals(Service.START_NOT_STICKY, host.onStartCommand(shadowOf(app).nextStartedService, 0, 1))
        val notification = current.notification()
        assertTrue(notification.extras.containsKey(Notification.EXTRA_MEDIA_SESSION))
        assertEquals("本地示例", notification.extras.getString(Notification.EXTRA_TITLE))
        assertEquals(4, notification.actions.size)
        fun click(command: String) = Intent(app, MusicPlaybackService::class.java)
            .setAction(command).putExtra(MusicPlaybackLease.OWNER, current.generation)
        host.onStartCommand(click("next"), 0, 2)
        current.dispatch("seek", 4000)
        assertEquals(listOf("next:0", "seek:4000"), commands)
        current.close()
        val other = lease()
        other.state(true)
        host.onStartCommand(shadowOf(app).nextStartedService, 0, 3)
        host.onStartCommand(click("pause"), 0, 4)
        current.dispatch("play")
        assertEquals(2, commands.size)
        service.destroy()
        assertEquals("stop:0", commands.last())
        assertNull(MusicPlaybackLease.current)
    }

    @Test fun deniedStartDoesNotLoopAndAStoppedSessionCannotResume() {
        val owner = lease()
        owner.state(true)
        owner.rejected()
        owner.state(true)
        assertFalse(owner.foreground)
        assertEquals(listOf("blocked"), commands)
        owner.state(false)
        owner.state(true)
        assertTrue(owner.foreground)
        owner.dispatch("stop")
        owner.dispatch("play")
        assertEquals(listOf("blocked", "stop:0"), commands)
        assertFalse(owner.foreground)
    }
}
