package com.jimi.updatenative;

import android.app.Activity;
import android.app.Application;
import android.app.Dialog;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Matrix;
import android.graphics.SurfaceTexture;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.Surface;
import android.view.TextureView;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.view.animation.PathInterpolator;
import android.widget.FrameLayout;
import android.widget.TextView;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.util.HashMap;
import java.util.Map;

/** Local first-use film. The untouched Flet login/policy UI stays below this window. */
final class WelcomeIntro implements Application.ActivityLifecycleCallbacks {
    private static final int BACKGROUND = Color.rgb(250, 250, 255);
    private final Context app;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final AudioManager audio;
    private final Runnable prepareTimeout = () -> close(false);
    private Activity host;
    private Dialog dialog;
    private FrameLayout root;
    private TextureView texture;
    private TextView start;
    private MediaPlayer player;
    private Surface surface;
    private AudioFocusRequest focusRequest;
    private File source;
    private String edition;
    private int position;
    private boolean active, prepared, ended, foreground = true, leaving, registered, hasFocus;
    private boolean frameRendered, endFrameReady, renderingEnding, seeking, focusInterrupted, focusRequested;
    private int focusEpoch;
    private AudioManager.OnAudioFocusChangeListener focusListener;

    WelcomeIntro(Context context) {
        app = context.getApplicationContext();
        audio = (AudioManager) app.getSystemService(Context.AUDIO_SERVICE);
    }

    Map<String, Object> show(Activity activity, String path, String key, boolean replay) {
        if (key == null || !key.matches("[a-zA-Z0-9_-]{1,64}")) return result(false, false, "invalid_edition");
        if (active) {
            // Concurrent account/startup checks must not claim that a different
            // edition played or silently move its completion flag to this film.
            Map<String, Object> state = result(true, key.equals(edition),
                    key.equals(edition) ? "already_open" : "welcome_in_progress");
            state.put("active_edition", edition);
            return state;
        }
        if (!replay && app.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).getBoolean(key, false)) {
            return result(true, false, "already_seen");
        }
        if (activity == null || activity.isFinishing() || activity.isDestroyed()) {
            return result(false, false, "activity_unavailable");
        }
        try {
            source = localMovie(new File(app.getApplicationInfo().dataDir), path);
            edition = key;
            position = 0;
            ended = false;
            leaving = false;
            active = true;
            if (!registered) {
                ((Application) app).registerActivityLifecycleCallbacks(this);
                registered = true;
            }
            attach(activity);
            return result(true, true, "shown");
        } catch (Exception ignored) {
            close(false);
            return result(false, false, "movie_unavailable");
        }
    }

    static File localMovie(File dataDirectory, String path) throws IOException {
        if (path == null || !path.endsWith(".mp4")) throw new IOException("local_movie_required");
        File file = new File(path).getCanonicalFile();
        String root = dataDirectory.getCanonicalPath() + File.separator;
        if (!file.getPath().startsWith(root) || !file.isFile() || file.length() <= 0
                || file.length() > 128L * 1024 * 1024) throw new IOException("local_movie_required");
        return file;
    }

    void attach(Activity activity) {
        if (!active || dialog != null || activity == null || activity.isFinishing()) return;
        host = activity;
        foreground = true;
        frameRendered = false;
        endFrameReady = false;
        renderingEnding = false;
        root = new FrameLayout(activity);
        root.setBackgroundColor(BACKGROUND);
        root.setContentDescription("JIMI 欢迎影片");
        texture = new TextureView(activity);
        root.addView(texture, new FrameLayout.LayoutParams(-1, -1));
        start = new TextView(activity);
        start.setText("开始使用");
        start.setTextSize(17);
        start.setTextColor(Color.WHITE);
        start.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        start.setGravity(Gravity.CENTER);
        start.setVisibility(View.INVISIBLE);
        start.setFocusable(true);
        start.setClickable(true);
        GradientDrawable button = new GradientDrawable();
        button.setColor(Color.rgb(20, 21, 26));
        button.setCornerRadius(dp(28));
        start.setBackground(button);
        FrameLayout.LayoutParams buttonLayout = new FrameLayout.LayoutParams(-1, dp(56), Gravity.BOTTOM);
        buttonLayout.setMargins(dp(38), 0, dp(38), dp(48));
        root.addView(start, buttonLayout);
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (view != root || start == null) return insets;
            int safeBottom = insets.getStableInsetBottom();
            buttonLayout.bottomMargin = dp(48) + safeBottom;
            start.setLayoutParams(buttonLayout);
            return insets;
        });
        start.setOnClickListener(view -> enterApp());
        dialog = new Dialog(activity, android.R.style.Theme_DeviceDefault_Light_NoActionBar_Fullscreen);
        dialog.setContentView(root);
        dialog.setCanceledOnTouchOutside(false);
        dialog.setOnCancelListener(value -> { if (dialog == value) close(false); });
        dialog.setOnDismissListener(value -> { if (dialog == value) close(false); });
        Window window = dialog.getWindow();
        if (window == null) { close(false); return; }
        window.setBackgroundDrawableResource(android.R.color.transparent);
        window.clearFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND);
        window.addFlags(WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS);
        window.setStatusBarColor(Color.TRANSPARENT);
        window.setNavigationBarColor(Color.TRANSPARENT);
        if (Build.VERSION.SDK_INT >= 28) {
            WindowManager.LayoutParams attrs = window.getAttributes();
            attrs.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
            window.setAttributes(attrs);
        }
        window.getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        dialog.show();
        window.setLayout(-1, -1);
        // Also cover a renderer which never supplies its first texture surface.
        waitForFirstFrame();
        TextureView attachedTexture = texture;
        texture.setSurfaceTextureListener(new TextureView.SurfaceTextureListener() {
            @Override public void onSurfaceTextureAvailable(SurfaceTexture value, int width, int height) {
                if (texture == attachedTexture) prepare(value);
            }
            @Override public void onSurfaceTextureSizeChanged(SurfaceTexture value, int width, int height) {
                if (texture == attachedTexture) fitVideo();
            }
            @Override public boolean onSurfaceTextureDestroyed(SurfaceTexture value) {
                if (texture == attachedTexture) releasePlayer();
                return true;
            }
            @Override public void onSurfaceTextureUpdated(SurfaceTexture value) {
                if (texture == attachedTexture) videoFrameRendered();
            }
        });
        if (texture.isAvailable()) prepare(texture.getSurfaceTexture());
    }

    private void prepare(SurfaceTexture value) {
        if (!active || player != null || value == null) return;
        try {
            surface = new Surface(value);
            player = new MediaPlayer();
            MediaPlayer current = player;
            current.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_MOVIE).build());
            current.setSurface(surface);
            try (FileInputStream input = new FileInputStream(source)) { current.setDataSource(input.getFD()); }
            current.setOnErrorListener((media, what, extra) -> { if (player == media) close(false); return true; });
            current.setOnPreparedListener(media -> {
                if (player != media || !active) return;
                prepared = true;
                fitVideo();
                if (position > 0 || ended) {
                    seeking = true;
                    media.setOnSeekCompleteListener(seeked -> {
                        if (player != seeked || !active) return;
                        seeking = false;
                        if (ended) renderEndingFrame();
                        else resume();
                    });
                    media.seekTo(ended ? Math.max(0, media.getDuration() - 80) : position);
                } else resume();
            });
            current.setOnCompletionListener(media -> {
                if (player != media || !active) return;
                ended = true;
                root.setKeepScreenOn(false);
                abandonFocus();
                endFrameReady = frameRendered;
                scheduleStart();
            });
            current.prepareAsync();
            waitForFirstFrame();
        } catch (Exception ignored) { close(false); }
    }

    private void waitForFirstFrame() {
        main.removeCallbacks(prepareTimeout);
        if (active && foreground && !focusInterrupted && (!frameRendered || (ended && !endFrameReady))) {
            main.postDelayed(prepareTimeout, 12000);
        }
    }

    private void videoFrameRendered() {
        if (!active || !prepared || seeking) return;
        frameRendered = true;
        main.removeCallbacks(prepareTimeout);
        if (ended) {
            // A restored decoder must actually paint the final frame before
            // exposing the button; onPrepared/onSeekComplete are not evidence.
            if (renderingEnding) { pause(); renderingEnding = false; }
            endFrameReady = true;
            scheduleStart();
        }
    }

    private void renderEndingFrame() {
        if (!active || !foreground || !ended || seeking || !prepared || player == null || endFrameReady) return;
        try {
            renderingEnding = true;
            player.setVolume(0f, 0f);
            player.start();
            waitForFirstFrame();
        } catch (RuntimeException ignored) { close(false); }
    }

    private void scheduleStart() {
        if (!active || !foreground || !ended || !endFrameReady || root == null) return;
        FrameLayout shownRoot = root;
        // Give the texture its presentation frame before revealing native UI.
        shownRoot.postOnAnimation(() -> {
            if (root == shownRoot && active) shownRoot.postOnAnimation(() -> {
                if (root == shownRoot && active) showStart();
            });
        });
    }

    private void fitVideo() {
        if (!prepared || player == null || texture == null) return;
        int width = texture.getWidth(), height = texture.getHeight();
        int videoWidth = player.getVideoWidth(), videoHeight = player.getVideoHeight();
        if (width == 0 || height == 0 || videoWidth == 0 || videoHeight == 0) return;
        // Keep every UI label visible, including on landscape/foldable screens.
        float scale = Math.min((float) width / videoWidth, (float) height / videoHeight);
        Matrix matrix = new Matrix();
        matrix.setScale(videoWidth * scale / width, videoHeight * scale / height, width / 2f, height / 2f);
        texture.setTransform(matrix);
    }

    private void showStart() {
        if (!active || !foreground || !ended || !endFrameReady
                || start == null || leaving || start.getVisibility() == View.VISIBLE) return;
        start.setAlpha(0f);
        start.setTranslationY(dp(12));
        start.setVisibility(View.VISIBLE);
        start.animate().alpha(1f).translationY(0f).setDuration(300).start();
    }

    private void enterApp() {
        if (!active || !ended || !endFrameReady || leaving || root == null
                || start == null || start.getVisibility() != View.VISIBLE) return;
        leaving = true;
        start.setEnabled(false);
        FrameLayout leavingRoot = root;
        root.animate().translationY(-Math.max(root.getHeight(), dp(800)))
                .setDuration(500).setInterpolator(new PathInterpolator(0.2f, 0.8f, 0.2f, 1f))
                .withEndAction(() -> { if (root == leavingRoot && leaving) close(true); }).start();
    }

    private void pause() {
        if (!prepared || player == null) return;
        try { if (player.isPlaying()) player.pause(); position = player.getCurrentPosition(); }
        catch (RuntimeException ignored) { }
        if (root != null) root.setKeepScreenOn(false);
    }

    @SuppressWarnings("deprecation") private void resume() {
        if (!active || !foreground || focusInterrupted || ended || seeking || !prepared || player == null) return;
        try {
            if (!hasFocus && audio != null) {
                int requestedEpoch = ++focusEpoch;
                focusListener = change -> {
                    if (!active || !foreground || !focusRequested || requestedEpoch != focusEpoch) return;
                    hasFocus = change == AudioManager.AUDIOFOCUS_GAIN;
                    focusInterrupted = !hasFocus;
                    if (hasFocus) { waitForFirstFrame(); resume(); }
                    else {
                        main.removeCallbacks(prepareTimeout);
                        pause();
                        // A permanent takeover has no guaranteed gain callback.
                        // Return safely to the app instead of trapping a paused film.
                        if (change == AudioManager.AUDIOFOCUS_LOSS) close(false);
                    }
                };
                focusRequested = true;
                int granted;
                if (Build.VERSION.SDK_INT >= 26) {
                    focusRequest = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                            .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                                    .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE).build())
                            .setOnAudioFocusChangeListener(focusListener, main).build();
                    granted = audio.requestAudioFocus(focusRequest);
                } else granted = audio.requestAudioFocus(focusListener, AudioManager.STREAM_MUSIC, AudioManager.AUDIOFOCUS_GAIN_TRANSIENT);
                hasFocus = granted == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
                if (!hasFocus) { close(false); return; }
            }
            player.setVolume(hasFocus ? 1f : 0f, hasFocus ? 1f : 0f);
            player.start();
            root.setKeepScreenOn(true);
        } catch (RuntimeException ignored) { close(false); }
    }

    @SuppressWarnings("deprecation") private void abandonFocus() {
        ++focusEpoch;
        if (audio != null && focusRequested) {
            if (Build.VERSION.SDK_INT >= 26 && focusRequest != null) audio.abandonAudioFocusRequest(focusRequest);
            else audio.abandonAudioFocus(focusListener);
        }
        hasFocus = false;
        focusRequested = false;
        focusInterrupted = false;
        focusRequest = null;
        focusListener = null;
    }

    private void releasePlayer() {
        main.removeCallbacks(prepareTimeout);
        pause();
        MediaPlayer old = player;
        player = null;
        prepared = false;
        seeking = false;
        if (old != null) old.release();
        if (surface != null) surface.release();
        surface = null;
        abandonFocus();
    }

    void detach(boolean retain) {
        if (!retain) { close(false); return; }
        releaseWindow();
    }

    private void releaseWindow() {
        releasePlayer();
        Dialog previous = dialog;
        dialog = null;
        if (root != null) root.animate().cancel();
        if (previous != null) {
            previous.setOnCancelListener(null);
            previous.setOnDismissListener(null);
            previous.dismiss();
        }
        host = null;
        root = null;
        texture = null;
        start = null;
        leaving = false;
    }

    void close(boolean completed) {
        if (completed && active && ended && endFrameReady && leaving && edition != null) {
            app.getSharedPreferences("jimi_welcome", Context.MODE_PRIVATE).edit().putBoolean(edition, true).apply();
        }
        active = false;
        releaseWindow();
        if (registered) {
            ((Application) app).unregisterActivityLifecycleCallbacks(this);
            registered = false;
        }
    }

    private int dp(int value) { return Math.round(value * app.getResources().getDisplayMetrics().density); }
    private static Map<String, Object> result(boolean available, boolean shown, String reason) {
        Map<String, Object> result = new HashMap<>();
        result.put("available", available); result.put("shown", shown); result.put("reason", reason);
        return result;
    }

    @Override public void onActivityPaused(Activity activity) {
        if (host == activity) {
            foreground = false;
            main.removeCallbacks(prepareTimeout);
            pause();
            abandonFocus();
        }
    }
    @Override public void onActivityResumed(Activity activity) {
        if (host == activity) {
            foreground = true;
            waitForFirstFrame();
            if (ended) { renderEndingFrame(); scheduleStart(); } else resume();
        }
    }
    @Override public void onActivityDestroyed(Activity activity) { if (host == activity) detach(activity.isChangingConfigurations()); }
    @Override public void onActivityCreated(Activity activity, Bundle state) { }
    @Override public void onActivityStarted(Activity activity) { }
    @Override public void onActivityStopped(Activity activity) { }
    @Override public void onActivitySaveInstanceState(Activity activity, Bundle state) { }
}
