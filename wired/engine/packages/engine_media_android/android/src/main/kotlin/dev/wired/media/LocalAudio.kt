package dev.wired.media

import android.app.Application
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.net.Uri
import android.os.Build
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import java.util.concurrent.Executor

/** One instance per load, never reused after a seek to another track. */
internal class LocalAudio(
    private val app: Application,
    val token: Long,
    private var visible: Boolean,
    private val send: (Map<String, Any>) -> Unit,
) {
    private val main = Handler(Looper.getMainLooper())
    private val opening = CancellationSignal()
    private val audio = app.getSystemService(AudioManager::class.java)!!
    private val attributes = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build()
    private val unplugged = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action == AudioManager.ACTION_AUDIO_BECOMING_NOISY) pause()
        }
    }
    private var player: MediaPlayer? = null
    private var focus: AudioFocusRequest? = null
    private var registered = false
    private var ready = false
    private var running = false
    private var closed = false
    private val tick = Runnable { progress() }
    private var seeking: Int? = null
    private var nextSeek: Int? = null
    private val seekTimeout = Runnable { if (seeking != null) fail() }

    fun load(uri: Uri, files: Executor) {
        // Content providers can block. Only a still-live load can adopt the
        // descriptor, and only the main thread owns the decoder and callbacks.
        files.execute {
            val file = runCatching {
                app.contentResolver.openAssetFileDescriptor(uri, "r", opening)
            }.getOrNull()
            main.post {
                if (closed) {
                    runCatching { file?.close() }
                    return@post
                }
                try {
                    requireNotNull(file).use { descriptor ->
                        val decoder = MediaPlayer()
                        player = decoder
                        decoder.setAudioAttributes(attributes)
                        decoder.setDataSource(descriptor)
                        decoder.setOnPreparedListener {
                            if (!closed) {
                                ready = true
                                report("ready")
                            }
                        }
                        decoder.setOnSeekCompleteListener { if (!closed) seekFinished() }
                        decoder.setOnCompletionListener {
                            if (!closed) {
                                running = false
                                clearSeek()
                                dropFocus()
                                report("completed")
                            }
                        }
                        decoder.setOnErrorListener { _, _, _ -> fail(); true }
                        decoder.prepareAsync()
                    }
                } catch (_: Exception) {
                    fail()
                }
            }
        }
    }

    private fun report(kind: String) {
        val decoder = player ?: return
        try {
            val values = mutableMapOf<String, Any>(
                "kind" to kind,
                "position" to (nextSeek ?: seeking ?: decoder.currentPosition.coerceAtLeast(0)),
            )
            if (kind == "ready") values["duration"] = decoder.duration.coerceAtLeast(0)
            if (kind == "completed" && decoder.duration > 0) values["position"] = decoder.duration
            send(values)
        } catch (_: Exception) {
            fail()
        }
    }

    private fun progress() {
        main.removeCallbacks(tick)
        if (!ready || !visible || seeking != null) return
        report("progress")
        if (running) main.postDelayed(tick, 250L)
    }

    fun visibility(value: Boolean) {
        visible = value
        progress()
    }

    fun play(foreground: Boolean) {
        val decoder = player ?: return
        if (!ready || running) return
        if (!foreground) {
            report("paused")
            return
        }
        try {
            // Discard a delayed focus callback from a previous play attempt.
            lateinit var request: AudioFocusRequest
            request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                .setAudioAttributes(attributes)
                .setWillPauseWhenDucked(true)
                .setOnAudioFocusChangeListener({ change ->
                    if (focus === request && change < 0) pause()
                }, main).build()
            if (audio.requestAudioFocus(request) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
                report("paused")
                return
            }
            focus = request
            val filter = IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY)
            if (Build.VERSION.SDK_INT >= 33) {
                app.registerReceiver(unplugged, filter, Context.RECEIVER_NOT_EXPORTED)
            } else {
                app.registerReceiver(unplugged, filter)
            }
            registered = true
            decoder.start()
            running = true
            report("playing")
            if (running && visible && seeking == null) main.postDelayed(tick, 250L)
        } catch (_: Exception) {
            fail()
        }
    }

    fun pause() {
        if (!running) return
        try {
            player?.pause()
            running = false
            dropFocus()
            report("paused")
        } catch (_: Exception) {
            fail()
        }
    }

    fun seek(ms: Long) {
        if (!ready) return
        val requested = ms.coerceIn(0L, Int.MAX_VALUE.toLong()).toInt()
        // A decoder position read while a seek is pending may still refer to
        // the previous lyric. Keep only the final destination in a burst.
        if (seeking != null) {
            nextSeek = requested
            return
        }
        seeking = requested
        main.removeCallbacks(tick)
        main.postDelayed(seekTimeout, 20_000L)
        try {
            player?.seekTo(requested.toLong(), MediaPlayer.SEEK_CLOSEST)
        } catch (_: Exception) {
            fail()
        }
    }

    private fun clearSeek() {
        main.removeCallbacks(seekTimeout)
        nextSeek = null
        seeking = null
    }

    private fun seekFinished() {
        val completed = seeking ?: return
        val target = nextSeek
        clearSeek()
        if (target != null && target != completed) seek(target.toLong()) else progress()
    }

    private fun dropFocus() {
        main.removeCallbacks(tick)
        focus?.let {
            focus = null
            runCatching { audio.abandonAudioFocusRequest(it) }
        }
        if (registered) {
            registered = false
            runCatching { app.unregisterReceiver(unplugged) }
        }
    }

    fun fail() {
        if (closed) return
        release()
        send(mapOf("kind" to "failed"))
    }

    fun release() {
        if (closed) return
        closed = true
        running = false
        ready = false
        clearSeek()
        runCatching { opening.cancel() }
        dropFocus()
        runCatching { player?.release() }
        player = null
    }
}
