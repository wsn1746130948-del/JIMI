package dev.wired.media

import android.app.Application
import android.content.Intent
import android.media.AudioManager
import android.net.Uri
import android.os.Looper
import java.io.File
import java.time.Duration
import java.util.concurrent.Executor
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowMediaPlayer

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], manifest = Config.NONE)
class LocalAudioTest {
    private lateinit var audio: LocalAudio
    private lateinit var file: File
    private lateinit var app: Application
    private val events = mutableListOf<String>()
    private val direct = Executor { it.run() }
    private val main get() = shadowOf(Looper.getMainLooper())

    @Before fun setup() {
        app = RuntimeEnvironment.getApplication()
        audio = LocalAudio(app, 1L, true) { events.add(it["kind"] as String) }
        // The descriptor supplies no song. Robolectric controls duration and timing.
        file = File.createTempFile("empty", ".bin", app.cacheDir)
        ShadowMediaPlayer.setMediaInfoProvider { ShadowMediaPlayer.MediaInfo(5000, 1) }
    }

    @After fun tearDown() {
        ShadowMediaPlayer.setCreateListener(null)
        audio.release()
        file.delete()
    }

    private fun prepare() {
        audio.load(Uri.fromFile(file), direct)
        main.idleFor(Duration.ofMillis(10))
        assertEquals(listOf("ready"), events)
    }

    @Test fun stopBeforeDescriptorDeliveryNeverPublishesReady() {
        audio.load(Uri.fromFile(file), direct)
        audio.release()
        main.idleFor(Duration.ofSeconds(1))
        assertTrue(events.isEmpty())
    }

    @Test fun pageVisibilityControlsProgressAndReleaseStopsTheLoop() {
        prepare()
        audio.play(true)
        main.idleFor(Duration.ofMillis(520))
        assertTrue("playing" in events)
        assertTrue("progress" in events)
        audio.visibility(false)
        val hidden = events.size
        main.idleFor(Duration.ofMillis(520))
        assertEquals(hidden, events.size)
        audio.visibility(true)
        assertEquals("progress", events.last())
        audio.release()
        val end = events.size
        main.idleFor(Duration.ofSeconds(6))
        assertEquals(end, events.size)
    }

    @Test fun backgroundAndAudioFocusLossNeverAutoplay() {
        prepare()
        audio.play(false)
        assertFalse("playing" in events)
        audio.play(true)
        assertEquals("playing", events.last())
        val manager = shadowOf(app.getSystemService(AudioManager::class.java)!!)
        val listener = manager.lastAudioFocusRequest.listener
        listener.onAudioFocusChange(AudioManager.AUDIOFOCUS_LOSS_TRANSIENT)
        listener.onAudioFocusChange(AudioManager.AUDIOFOCUS_GAIN)
        assertEquals("paused", events.last())
        main.idleFor(Duration.ofSeconds(1))
        assertEquals("paused", events.last())
    }

    @Test fun unplugBroadcastPausesAndReplayDoesNotLeakAReceiver() {
        prepare()
        val unplugged = Intent(AudioManager.ACTION_AUDIO_BECOMING_NOISY)
        fun receiverCount() = shadowOf(app).registeredReceivers.count {
            it.intentFilter.hasAction(AudioManager.ACTION_AUDIO_BECOMING_NOISY)
        }
        val baseline = receiverCount()

        audio.play(true)
        assertEquals(baseline + 1, receiverCount())
        app.sendBroadcast(unplugged)
        main.idleFor(Duration.ofMillis(600))
        assertEquals(listOf("ready", "playing", "paused"), events)
        assertEquals(baseline, receiverCount())

        audio.play(true)
        assertEquals("playing", events.last())
        assertEquals(baseline + 1, receiverCount())
        audio.release()
        assertEquals(baseline, receiverCount())
        val before = events.toList()
        app.sendBroadcast(unplugged)
        main.idleFor(Duration.ofMillis(600))
        assertEquals(before, events)
    }

    @Test fun completionAndErrorsReleasePriorState() {
        prepare()
        audio.play(true)
        main.idleFor(Duration.ofSeconds(6))
        assertEquals("completed", events.last())
        audio.fail()
        audio.fail()
        assertEquals(1, events.count { it == "failed" })
    }

    @Test fun focusDeniedLeavesTransportPausedAndRetryable() {
        prepare()
        val manager = shadowOf(app.getSystemService(AudioManager::class.java)!!)
        manager.setNextFocusRequestResponse(AudioManager.AUDIOFOCUS_REQUEST_FAILED)
        audio.play(true)
        assertEquals("paused", events.last())
        manager.setNextFocusRequestResponse(AudioManager.AUDIOFOCUS_REQUEST_GRANTED)
        audio.play(true)
        assertEquals("playing", events.last())
        audio.pause()
        audio.seek(1900)
        main.idleFor(Duration.ofMillis(300))
        assertEquals("progress", events.last())
    }

    @Test fun slowSeeksNeverReportAnOlderPositionAndResumeOneSampler() {
        lateinit var decoder: ShadowMediaPlayer
        ShadowMediaPlayer.setCreateListener { _, shadow ->
            decoder = shadow
            shadow.seekDelay = 600
        }
        prepare()
        audio.play(true)
        audio.seek(900)
        audio.seek(1900)
        audio.seek(2800)
        main.idleFor(Duration.ofMillis(500))
        assertEquals(listOf("ready", "playing"), events)
        main.idleFor(Duration.ofMillis(150))
        assertEquals(2800, decoder.pendingSeek)
        assertEquals(listOf("ready", "playing"), events)
        main.idleFor(Duration.ofMillis(600))
        assertEquals(1, events.count { it == "progress" })
        main.idleFor(Duration.ofMillis(500))
        assertEquals(3, events.count { it == "progress" })
    }

    @Test fun missingSeekAcknowledgementFailsOnceAndReleasesSafely() {
        ShadowMediaPlayer.setCreateListener { _, shadow -> shadow.seekDelay = -1 }
        prepare()
        audio.seek(700)
        main.idleFor(Duration.ofSeconds(21))
        assertEquals(listOf("ready", "failed"), events)
        audio.release()
        main.idleFor(Duration.ofSeconds(21))
        assertEquals(listOf("ready", "failed"), events)
    }

    @Test fun revokedDocumentReportsOneFailureWithoutStarting() {
        file.delete()
        audio.load(Uri.fromFile(file), direct)
        main.idleFor(Duration.ofSeconds(1))
        assertEquals(listOf("failed"), events)
    }
}
