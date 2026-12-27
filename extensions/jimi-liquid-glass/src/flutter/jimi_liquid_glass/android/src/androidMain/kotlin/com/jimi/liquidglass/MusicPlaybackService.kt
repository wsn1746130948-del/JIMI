package com.jimi.liquidglass

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.MediaMetadata
import android.media.session.MediaSession
import android.media.session.PlaybackState
import android.os.Build
import android.os.Handler
import android.os.Looper
import java.util.concurrent.atomic.AtomicInteger

/**
 * All entry points run on the main looper. The service leases the existing
 * decoder while playing, never starts a second player or reopens a file from
 * an Intent. Session callbacks capture only this account's transport.
 */
internal class MusicPlaybackLease(
    context: Context,
    private val transport: (String, Long) -> Unit,
    private val unavailable: () -> Unit,
) {
    private val app = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private var media: MediaSession? = null
    private val expire = Runnable { close() }
    private var failed = false
    private var last: Status? = null
    internal val generation = ids.incrementAndGet()
    private var launch: PendingIntent? = null

    private data class Status(val title: String, val artist: String, val duration: Long,
                              val state: Int, val seekable: Boolean)

    private fun createSession(): MediaSession {
        val session = MediaSession(app, "JIMI Music")
        media = session
        launch = app.packageManager.getLaunchIntentForPackage(app.packageName)?.let {
            PendingIntent.getActivity(app, 0, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        }
        session.setSessionActivity(launch)
        session.setCallback(object : MediaSession.Callback() {
            override fun onPlay() = dispatch("play")
            override fun onPause() = dispatch("pause")
            override fun onSkipToNext() = dispatch("next")
            override fun onSkipToPrevious() = dispatch("previous")
            override fun onSeekTo(pos: Long) = dispatch("seek", pos)
            override fun onStop() = dispatch("stop")
        }, main)
        session.isActive = true
        return session
    }

    fun dispatch(command: String, position: Long = 0L) {
        if (media == null || current !== this) return
        when (command) {
            "play", "pause", "previous", "next" -> transport(command, 0)
            "seek" -> if (last?.seekable == true) transport(command, position.coerceAtLeast(0))
            "stop" -> { close(); transport("stop", 0) }
        }
    }

    /** Called on player events, not on the Flutter progress polling timer. */
    fun update(title: String, artist: String, duration: Long, position: Long, seekable: Boolean,
               requested: Boolean, playing: Boolean) {
        if (!requested) {
            failed = false
            if (media == null || last?.state == PlaybackState.STATE_PAUSED) return
        } else if (failed) return // A restricted start must not loop on every position event.
        try {
            val session = media ?: createSession()
            val state = when {
                !requested -> PlaybackState.STATE_PAUSED
                playing -> PlaybackState.STATE_PLAYING
                else -> PlaybackState.STATE_BUFFERING
            }
            val next = Status(title, artist, duration, state, seekable)
            if (next != last) {
                session.setMetadata(MediaMetadata.Builder()
                    .putString(MediaMetadata.METADATA_KEY_TITLE, title)
                    .putString(MediaMetadata.METADATA_KEY_ARTIST, artist)
                    .putLong(MediaMetadata.METADATA_KEY_DURATION, duration)
                    .build())
            }
            val actions = PlaybackState.ACTION_PLAY or PlaybackState.ACTION_PAUSE or
                PlaybackState.ACTION_PLAY_PAUSE or PlaybackState.ACTION_SKIP_TO_NEXT or
                PlaybackState.ACTION_SKIP_TO_PREVIOUS or PlaybackState.ACTION_STOP or
                (if (seekable) PlaybackState.ACTION_SEEK_TO else 0L)
            session.setPlaybackState(PlaybackState.Builder().setActions(actions)
                .setState(state, position.coerceAtLeast(0), if (playing) 1f else 0f).build())
            val changed = next != last
            last = next
            main.removeCallbacks(expire)
            if (!requested) {
                // Release foreground resources immediately. Keep headset play
                // available briefly, without a foreground service or polling.
                stopForegroundOwner()
                main.postDelayed(expire, 30_000L)
            } else if (current !== this || !foreground) {
                current?.takeIf { it !== this }?.dispatch("stop")
                current = this
                foreground = true
                val intent = Intent(app, MusicPlaybackService::class.java).setAction(START)
                val started = if (Build.VERSION.SDK_INT >= 26) app.startForegroundService(intent)
                              else app.startService(intent)
                checkNotNull(started)
            } else if (changed) service?.refresh(this)
        } catch (_: RuntimeException) {
            rejected()
        }
    }

    private fun stopForegroundOwner() {
        if (current !== this || !foreground) return
        foreground = false
        service?.finishPlayback()
        runCatching { app.stopService(Intent(app, MusicPlaybackService::class.java)) }
    }

    fun close() {
        main.removeCallbacks(expire)
        stopForegroundOwner()
        if (current === this) current = null
        val session = media
        media = null
        last = null
        launch = null
        runCatching { session?.release() }
    }

    fun rejected() {
        close()
        failed = true
        unavailable()
    }

    @Suppress("DEPRECATION")
    fun notification(): Notification {
        val status = checkNotNull(last)
        val session = checkNotNull(media)
        val builder = if (Build.VERSION.SDK_INT >= 26) {
            val manager = app.getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(NotificationChannel(CHANNEL, "音乐播放",
                NotificationManager.IMPORTANCE_LOW).apply { setShowBadge(false); setSound(null, null) })
            Notification.Builder(app, CHANNEL)
        } else Notification.Builder(app)
        fun action(command: String, label: String, image: Int): Notification.Action {
            val intent = Intent(app, MusicPlaybackService::class.java)
                .setAction(command).putExtra(OWNER, generation)
            val click = PendingIntent.getService(app, generation, intent, PendingIntent.FLAG_IMMUTABLE)
            return Notification.Action.Builder(image, label, click).build()
        }
        return builder.setSmallIcon(android.R.drawable.ic_media_play)
            .setContentTitle(status.title).setContentText(status.artist).setContentIntent(launch)
            .setCategory(Notification.CATEGORY_TRANSPORT).setShowWhen(false)
            .setOngoing(true).setOnlyAlertOnce(true)
            .addAction(action("previous", "上一首", android.R.drawable.ic_media_previous))
            .addAction(action("pause", "暂停", android.R.drawable.ic_media_pause))
            .addAction(action("next", "下一首", android.R.drawable.ic_media_next))
            .addAction(action("stop", "停止", android.R.drawable.ic_menu_close_clear_cancel))
            .setStyle(Notification.MediaStyle().setMediaSession(session.sessionToken)
                .setShowActionsInCompactView(0, 1, 2)).build()
    }

    internal var foreground = false
        private set

    companion object {
        private const val CHANNEL = "jimi_music_playback"
        const val OWNER = "music.owner"
        const val START = "com.jimi.liquidglass.MUSIC_START"
        private val ids = AtomicInteger()
        internal var current: MusicPlaybackLease? = null
            private set
        internal var service: MusicPlaybackService? = null
    }
}

/** Private and non-sticky. Process death cannot start audio in another account. */
class MusicPlaybackService : Service() {
    private var owner: MusicPlaybackLease? = null

    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val active = MusicPlaybackLease.current?.takeIf { it.foreground }
        if (active == null) {
            stopSelfResult(startId)
            return START_NOT_STICKY
        }
        if (intent?.action == MusicPlaybackLease.START) {
            owner = active
            MusicPlaybackLease.service = this
            refresh(active)
        } else if (owner === active && intent?.getIntExtra(MusicPlaybackLease.OWNER, -1) == active.generation) {
            active.dispatch(intent.action.orEmpty())
        }
        return START_NOT_STICKY
    }

    internal fun refresh(active: MusicPlaybackLease) {
        if (owner !== active || !active.foreground) return
        try {
            val notification = active.notification()
            if (Build.VERSION.SDK_INT >= 29) {
                startForeground(FOREGROUND_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
            } else startForeground(FOREGROUND_ID, notification)
        } catch (_: RuntimeException) {
            active.rejected()
            stopSelf()
        }
    }

    internal fun finishPlayback() {
        owner = null
        if (MusicPlaybackLease.service === this) MusicPlaybackLease.service = null
        stopForeground(STOP_FOREGROUND_REMOVE)
    }

    override fun onDestroy() {
        val interrupted = owner
        finishPlayback()
        interrupted?.dispatch("stop")
        super.onDestroy()
    }

    companion object {
        internal const val FOREGROUND_ID = 0x4a4d49
    }
}
