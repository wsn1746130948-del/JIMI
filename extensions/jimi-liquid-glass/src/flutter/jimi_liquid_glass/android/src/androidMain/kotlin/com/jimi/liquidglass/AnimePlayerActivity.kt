package com.jimi.liquidglass

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import androidx.media3.common.AudioAttributes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.ui.PlayerView
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import org.openani.mediamp.exoplayer.ExoPlayerMediampPlayer
import org.openani.mediamp.source.UriMediaData
import java.net.URI
import kotlin.math.roundToInt

/** Full-screen, app-owned playback. Only the selected stream and its source page
 * cross the bridge; the Android player has no JIMI account or server credentials. */
@androidx.annotation.OptIn(UnstableApi::class)
class AnimePlayerActivity : Activity(), Player.Listener {
    companion object {
        internal fun httpsUrl(value: String?): Boolean {
            if (value.isNullOrBlank() || value.length > 8192) return false
            val uri = runCatching { URI(value) }.getOrNull() ?: return false
            return uri.scheme.equals("https", ignoreCase = true) && !uri.host.isNullOrBlank() &&
                uri.rawUserInfo == null
        }

        @JvmStatic fun open(activity: Activity?, url: String?, title: String?, referer: String?): Boolean {
            if (activity == null || activity.isFinishing || activity.isDestroyed ||
                !httpsUrl(url) || (!referer.isNullOrEmpty() && !httpsUrl(referer))) return false
            activity.startActivity(Intent(activity, AnimePlayerActivity::class.java).apply {
                putExtra("stream", url)
                putExtra("title", title.orEmpty().take(190))
                putExtra("referer", referer.orEmpty())
            })
            return true
        }
    }

    private lateinit var surface: PlayerView
    private lateinit var errorText: TextView
    private var player: ExoPlayerMediampPlayer? = null
    private var scope: CoroutineScope? = null
    private var position = 0L
    private var playWhenReady = true

    private fun dp(value: Int) = (resources.displayMetrics.density * value).roundToInt()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (!httpsUrl(intent.getStringExtra("stream"))) { finish(); return }
        val referer = intent.getStringExtra("referer")
        if (!referer.isNullOrEmpty() && !httpsUrl(referer)) { finish(); return }
        position = savedInstanceState?.getLong("position") ?: 0L
        playWhenReady = savedInstanceState?.getBoolean("play", true) ?: true
        window.addFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN)

        val frame = FrameLayout(this).apply { setBackgroundColor(Color.BLACK) }
        surface = PlayerView(this).apply {
            setShowBuffering(PlayerView.SHOW_BUFFERING_WHEN_PLAYING)
            setShowPreviousButton(false)
            setShowNextButton(false)
        }
        frame.addView(surface, FrameLayout.LayoutParams(-1, -1))
        errorText = TextView(this).apply {
            text = "片源暂时无法播放，请返回选择其他来源"
            setTextColor(Color.WHITE)
            setBackgroundColor(0xb0202020.toInt())
            setPadding(dp(16), dp(10), dp(16), dp(10))
            visibility = View.GONE
        }
        frame.addView(errorText, FrameLayout.LayoutParams(-2, -2, Gravity.CENTER))
        val header = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(0x99000000.toInt())
        }
        val back = ImageButton(this).apply {
            contentDescription = "返回选集"
            setImageResource(android.R.drawable.ic_menu_revert)
            setColorFilter(Color.WHITE)
            setBackgroundColor(Color.TRANSPARENT)
            setOnClickListener { finish() }
        }
        header.addView(back, LinearLayout.LayoutParams(dp(48), dp(48)))
        header.addView(TextView(this).apply {
            text = intent.getStringExtra("title")
            setTextColor(Color.WHITE)
            textSize = 16f
            isSingleLine = true
            ellipsize = android.text.TextUtils.TruncateAt.END
        }, LinearLayout.LayoutParams(0, -2, 1f))
        frame.addView(header, FrameLayout.LayoutParams(-1, -2, Gravity.TOP))
        surface.setControllerVisibilityListener(PlayerView.ControllerVisibilityListener {
            header.visibility = if (errorText.visibility == View.VISIBLE) View.VISIBLE else it
        })
        setContentView(frame)
    }

    override fun onStart() {
        super.onStart()
        if (isFinishing || !::surface.isInitialized) return
        val activeScope = CoroutineScope(Dispatchers.Main.immediate + SupervisorJob())
        scope = activeScope
        val engine = try {
            ExoPlayerMediampPlayer(this, activeScope.coroutineContext)
        } catch (_: RuntimeException) {
            activeScope.cancel()
            showPlaybackError()
            return
        }
        player = engine
        engine.impl.setAudioAttributes(AudioAttributes.DEFAULT, true)
        engine.impl.setHandleAudioBecomingNoisy(true)
        engine.impl.addListener(this)
        surface.player = engine.impl
        errorText.visibility = View.GONE
        activeScope.launch {
            val ref = intent.getStringExtra("referer").orEmpty()
            val headers = if (ref.isEmpty()) emptyMap() else mapOf("Referer" to ref)
            try {
                engine.setMediaData(UriMediaData(intent.getStringExtra("stream")!!, headers))
                if (player !== engine) return@launch
                engine.resume()
                if (position > 0) engine.seekTo(position)
                if (!playWhenReady) engine.impl.pause()
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                if (player === engine) showPlaybackError()
            }
        }
    }

    override fun onIsPlayingChanged(isPlaying: Boolean) { surface.keepScreenOn = isPlaying }
    override fun onPlayerError(error: PlaybackException) = showPlaybackError()

    private fun showPlaybackError() {
        errorText.visibility = View.VISIBLE
        surface.showController()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putLong("position", player?.impl?.currentPosition ?: position)
        outState.putBoolean("play", player?.impl?.playWhenReady ?: playWhenReady)
        super.onSaveInstanceState(outState)
    }

    override fun onStop() {
        val engine = player
        player = null
        if (engine != null) {
            position = engine.impl.currentPosition
            playWhenReady = engine.impl.playWhenReady
            engine.impl.removeListener(this)
            surface.player = null
            surface.keepScreenOn = false
            engine.close()
        }
        scope?.cancel()
        scope = null
        super.onStop()
    }
}
