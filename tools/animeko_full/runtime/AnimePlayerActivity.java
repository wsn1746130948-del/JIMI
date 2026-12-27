package com.jimi.liquidglass;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import androidx.media3.common.AudioAttributes;
import androidx.media3.common.C;
import androidx.media3.common.MediaItem;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.datasource.DefaultHttpDataSource;
import androidx.media3.datasource.HttpDataSource;
import androidx.media3.datasource.ResolvingDataSource;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory;
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy;
import androidx.media3.ui.PlayerView;
import java.io.IOException;
import java.net.URI;
import java.util.Collections;

/** Plays a selected HTTPS stream directly on the phone with the host's Media3. */
@androidx.annotation.OptIn(markerClass = UnstableApi.class)
public final class AnimePlayerActivity extends Activity implements Player.Listener {
    private static final long BUFFER_TIMEOUT_MS = 25000;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable timeout = () -> fail("连接线路超时，请重试或换一条线路");
    private PlayerView view;
    private LinearLayout errorPanel;
    private TextView errorMessage;
    private ExoPlayer player;
    private String url;
    private String referer;
    private long position;
    private boolean playWhenReady = true;

    private static boolean httpsUrl(String value) {
        if (value == null || value.length() > 8192) return false;
        try {
            URI uri = URI.create(value);
            return "https".equalsIgnoreCase(uri.getScheme()) && uri.getHost() != null
                    && uri.getRawUserInfo() == null;
        } catch (IllegalArgumentException invalid) {
            return false;
        }
    }

    public static boolean open(Activity activity, String url, String title, String referer) {
        if (activity == null || activity.isFinishing() || activity.isDestroyed() || !httpsUrl(url)
                || (referer != null && !referer.isEmpty() && !httpsUrl(referer))) return false;
        activity.startActivity(new Intent(activity, AnimePlayerActivity.class)
                .putExtra("stream", url).putExtra("referer", referer)
                .putExtra("title", title == null ? "" : title.substring(0, Math.min(title.length(), 190))));
        return true;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    @Override protected void onCreate(Bundle savedState) {
        super.onCreate(savedState);
        url = getIntent().getStringExtra("stream");
        referer = getIntent().getStringExtra("referer");
        if (!httpsUrl(url) || (referer != null && !referer.isEmpty() && !httpsUrl(referer))) {
            finish();
            return;
        }
        // Media3 can follow an HTTPS redirect to a different host. Only send
        // the public source page without any query, fragment or credentials.
        if (referer != null && !referer.isEmpty()) {
            referer = Uri.parse(referer).buildUpon().clearQuery().fragment(null).build().toString();
        }
        if (savedState != null) {
            position = savedState.getLong("position");
            playWhenReady = savedState.getBoolean("play", true);
        }
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN);
        FrameLayout frame = new FrameLayout(this);
        frame.setBackgroundColor(Color.BLACK);
        view = new PlayerView(this);
        view.setShowBuffering(PlayerView.SHOW_BUFFERING_ALWAYS);
        view.setShowPreviousButton(false);
        view.setShowNextButton(false);
        frame.addView(view, new FrameLayout.LayoutParams(-1, -1));

        LinearLayout header = new LinearLayout(this);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setBackgroundColor(0x99000000);
        Button back = new Button(this);
        back.setText("返回");
        back.setOnClickListener(ignored -> finish());
        header.addView(back);
        TextView title = new TextView(this);
        title.setTextColor(Color.WHITE);
        title.setSingleLine(true);
        title.setEllipsize(android.text.TextUtils.TruncateAt.END);
        title.setText(getIntent().getStringExtra("title"));
        header.addView(title, new LinearLayout.LayoutParams(0, -2, 1));
        frame.addView(header, new FrameLayout.LayoutParams(-1, -2, Gravity.TOP));

        errorPanel = new LinearLayout(this);
        errorPanel.setOrientation(LinearLayout.VERTICAL);
        errorPanel.setGravity(Gravity.CENTER);
        errorPanel.setPadding(dp(16), dp(12), dp(16), dp(12));
        errorPanel.setBackgroundColor(0xee202020);
        errorMessage = new TextView(this);
        errorMessage.setTextColor(Color.WHITE);
        errorPanel.addView(errorMessage);
        Button retry = new Button(this);
        retry.setText("重试");
        retry.setOnClickListener(ignored -> start());
        errorPanel.addView(retry);
        errorPanel.setVisibility(View.GONE);
        frame.addView(errorPanel, new FrameLayout.LayoutParams(-2, -2, Gravity.CENTER));
        setContentView(frame);
    }

    @Override protected void onStart() {
        super.onStart();
        if (!isFinishing() && errorPanel != null && errorPanel.getVisibility() == View.GONE) start();
    }

    private void start() {
        if (isFinishing() || player != null) return;
        errorPanel.setVisibility(View.GONE);
        try {
            Uri origin = Uri.parse(url);
            DefaultHttpDataSource.Factory http = new DefaultHttpDataSource.Factory()
                    .setConnectTimeoutMs(7000).setReadTimeoutMs(12000).setAllowCrossProtocolRedirects(false);
            ResolvingDataSource.Factory network = new ResolvingDataSource.Factory(http, request -> {
                if (!httpsUrl(request.uri.toString())) throw new IOException("HTTPS media required");
                if (referer != null && !referer.isEmpty() && origin.getHost().equalsIgnoreCase(request.uri.getHost())
                        && origin.getPort() == request.uri.getPort()) {
                    return request.withAdditionalHeaders(Collections.singletonMap("Referer", referer));
                }
                return request;
            });
            DefaultMediaSourceFactory sources = new DefaultMediaSourceFactory(network)
                    .setLoadErrorHandlingPolicy(new DefaultLoadErrorHandlingPolicy(1));
            player = new ExoPlayer.Builder(this).setMediaSourceFactory(sources).build();
            player.setAudioAttributes(new AudioAttributes.Builder().setUsage(C.USAGE_MEDIA)
                    .setContentType(C.AUDIO_CONTENT_TYPE_MOVIE).build(), true);
            player.setHandleAudioBecomingNoisy(true);
            player.addListener(this);
            view.setPlayer(player);
            player.setMediaItem(MediaItem.fromUri(origin), position);
            player.setPlayWhenReady(playWhenReady);
            player.prepare();
        } catch (RuntimeException | LinkageError unavailable) {
            fail("此设备暂时无法打开播放器");
        }
    }

    @Override public void onPlaybackStateChanged(int state) {
        handler.removeCallbacks(timeout);
        if (state == Player.STATE_BUFFERING) handler.postDelayed(timeout, BUFFER_TIMEOUT_MS);
    }

    @Override public void onIsPlayingChanged(boolean playing) {
        view.setKeepScreenOn(playing);
    }

    @Override public void onPlayerError(PlaybackException error) {
        for (Throwable cause = error.getCause(); cause != null; cause = cause.getCause()) {
            if (cause instanceof HttpDataSource.InvalidResponseCodeException) {
                int status = ((HttpDataSource.InvalidResponseCodeException) cause).responseCode;
                fail("片源返回 HTTP " + status + "，请重试或换一条线路");
                return;
            }
        }
        if (error.errorCode == PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_FAILED
                || error.errorCode == PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_TIMEOUT) {
            fail("手机无法连接这条线路，请检查网络或更换线路");
        } else {
            fail("这条线路无法播放，请重试或更换线路");
        }
    }

    private void fail(String message) {
        releasePlayer();
        errorMessage.setText(message);
        errorPanel.setVisibility(View.VISIBLE);
    }

    private void releasePlayer() {
        handler.removeCallbacks(timeout);
        ExoPlayer old = player;
        player = null;
        if (old == null) return;
        position = old.getCurrentPosition();
        playWhenReady = old.getPlayWhenReady();
        old.removeListener(this);
        view.setPlayer(null);
        view.setKeepScreenOn(false);
        old.release();
    }

    @Override protected void onSaveInstanceState(Bundle outState) {
        outState.putLong("position", player == null ? position : player.getCurrentPosition());
        outState.putBoolean("play", player == null ? playWhenReady : player.getPlayWhenReady());
        super.onSaveInstanceState(outState);
    }

    @Override protected void onStop() {
        releasePlayer();
        super.onStop();
    }
}
