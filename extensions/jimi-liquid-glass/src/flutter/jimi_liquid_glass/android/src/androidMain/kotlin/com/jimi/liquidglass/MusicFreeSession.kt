package com.jimi.liquidglass

import android.content.ComponentName
import android.content.Context
import android.graphics.Bitmap
import android.media.MediaMetadata
import android.media.browse.MediaBrowser
import android.media.session.MediaController
import android.media.session.PlaybackState
import android.os.Handler
import android.os.Looper
import android.os.SystemClock

/** The official MusicFree library service exposes transport controls to ordinary
 * MediaBrowser clients. Do not enumerate notifications, query its private DB,
 * request its restricted library root, or evaluate third-party scripts in JIMI.
 */
internal class MusicFreeSession(
    private val context: Context,
    private val update: () -> Unit,
    private val failed: () -> Unit,
) {
    companion object {
        const val PACKAGE = "fun.upup.musicfree"
        val service = ComponentName(PACKAGE, PACKAGE + ".audio.MusicFreeAudioService")
        fun positionAt(state: PlaybackState?, now: Long): Long {
            if (state == null) return 0L
            val position = state.position.coerceAtLeast(0L)
            if (state.state != PlaybackState.STATE_PLAYING || state.lastPositionUpdateTime <= 0) return position
            // The system timestamp uses elapsedRealtime(), not wall time. A
            // controller can report the same snapshot for an entire verse.
            return position + ((now - state.lastPositionUpdateTime).coerceAtLeast(0) *
                state.playbackSpeed.coerceIn(0f, 4f)).toLong()
        }
    }

    private val main = Handler(Looper.getMainLooper())
    private var browser: MediaBrowser? = null
    private var controller: MediaController? = null
    val connected get() = controller != null
    private var state: PlaybackState? = null
    var metadata: MediaMetadata? = null
        private set
    private val timeout = Runnable { if (!connected && browser != null) fail() }
    private val events = object : MediaController.Callback() {
        override fun onPlaybackStateChanged(value: PlaybackState?) {
            if (controller == null) return
            state = value
            update()
        }
        override fun onMetadataChanged(value: MediaMetadata?) {
            if (controller == null) return
            metadata = value
            update()
        }
        override fun onSessionDestroyed() = fail()
    }

    fun connect() {
        val listener = object : MediaBrowser.ConnectionCallback() {
            override fun onConnected() {
                val active = browser ?: return
                main.removeCallbacks(timeout)
                runCatching {
                    val session = MediaController(context, active.sessionToken)
                    check(session.packageName == PACKAGE)
                    controller = session
                    session.registerCallback(events, main)
                    state = session.playbackState
                    metadata = session.metadata
                }.onFailure { fail(); return }
                update()
            }
            override fun onConnectionSuspended() = fail()
            override fun onConnectionFailed() = fail()
        }
        main.postDelayed(timeout, 5500L)
        runCatching {
            browser = MediaBrowser(context, service, listener, null)
            browser!!.connect()
        }.onFailure { fail() }
    }

    private fun fail() {
        close()
        failed()
    }

    fun close() {
        main.removeCallbacks(timeout)
        runCatching { controller?.unregisterCallback(events) }
        controller = null
        runCatching { browser?.disconnect() }
        browser = null
        state = null
        metadata = null
    }

    fun transport(command: String, target: Long): Boolean {
        val transport = controller?.transportControls ?: return false
        val allowed = state?.actions ?: return false
        val action = when (command) {
            "play" -> PlaybackState.ACTION_PLAY or PlaybackState.ACTION_PLAY_PAUSE
            "pause" -> PlaybackState.ACTION_PAUSE or PlaybackState.ACTION_PLAY_PAUSE
            "next" -> PlaybackState.ACTION_SKIP_TO_NEXT
            "previous" -> PlaybackState.ACTION_SKIP_TO_PREVIOUS
            "seek" -> PlaybackState.ACTION_SEEK_TO
            else -> return false
        }
        if ((allowed and action) == 0L) return false
        return runCatching {
            when (command) {
                "play" -> transport.play()
                "pause" -> transport.pause()
                "next" -> transport.skipToNext()
                "previous" -> transport.skipToPrevious()
                "seek" -> transport.seekTo(target.coerceAtLeast(0))
            }
            true
        }.getOrDefault(false)
    }

    val playing get() = state?.state == PlaybackState.STATE_PLAYING
    val buffering get() = state?.state == PlaybackState.STATE_BUFFERING
    val error get() = state?.state == PlaybackState.STATE_ERROR
    val position get() = positionAt(state, SystemClock.elapsedRealtime())
    val duration get() = metadata?.getLong(MediaMetadata.METADATA_KEY_DURATION) ?: 0L
    val speed get() = state?.playbackSpeed ?: 1f
    val seekable get() = ((state?.actions ?: 0L) and PlaybackState.ACTION_SEEK_TO) != 0L
    val title get() = label(MediaMetadata.METADATA_KEY_TITLE).ifEmpty { label(MediaMetadata.METADATA_KEY_DISPLAY_TITLE) }
    val artist get() = label(MediaMetadata.METADATA_KEY_ARTIST).ifEmpty { label(MediaMetadata.METADATA_KEY_ALBUM_ARTIST) }
    val album get() = label(MediaMetadata.METADATA_KEY_ALBUM)
    val id get() = label(MediaMetadata.METADATA_KEY_MEDIA_ID)
    val cover: Bitmap? get() = metadata?.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART)
        ?: metadata?.getBitmap(MediaMetadata.METADATA_KEY_ART)
        ?: metadata?.getBitmap(MediaMetadata.METADATA_KEY_DISPLAY_ICON)
    private fun label(field: String) = metadata?.getText(field)?.toString()?.trim()?.take(180).orEmpty()
}
