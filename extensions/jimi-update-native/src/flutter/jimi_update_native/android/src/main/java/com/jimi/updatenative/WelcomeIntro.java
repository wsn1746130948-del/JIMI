// 维护说明（职责与约束）
// 首次进入／指定版本升级的欢迎视频与开始使用流程，管理播放器、跳过和收尾动画。
// 播放器监听、定时回调和窗口引用随欢迎页关闭释放；跳过应进入结尾阶段而不是重复初始化播放器。

package com.jimi.updatenative;

import android.app.Activity;
import android.app.Application;
import android.app.Dialog;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.LinearGradient;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.Shader;
import android.graphics.SurfaceTexture;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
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
import java.util.Arrays;

/** Local first-use film. The untouched Flet login/policy UI stays below this window. */
final class WelcomeIntro implements Application.ActivityLifecycleCallbacks {
    private static final int BACKGROUND = Color.rgb(250, 250, 255);
    private static final int SKIP_AFTER_MS = 10_000;
    private static final int HELLO_START_MS = 69_800;
    private final Context app;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final AudioManager audio;
    private final Runnable prepareTimeout = () -> close(false);
    private Activity host;
    private Dialog dialog;
    private FrameLayout root;
    private TextureView texture;
    private TextView start;
    private TextView skip;
    private MediaPlayer player;
    private Surface surface;
    private AudioFocusRequest focusRequest;
    private File source;
    private WelcomePalette palette;
    private SurroundDrawable surround;
    private final int[] edgeColors = new int[4 * WelcomePalette.PROFILE_SAMPLES];
    private int lastPalettePosition = -1;
    private String edition;
    private int position;
    private boolean skipRequested;
    private boolean active, prepared, ended, foreground = true, leaving, registered, hasFocus;

    boolean isActive() { return active; }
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
            palette = WelcomePalette.load(source);
            edition = key;
            position = 0;
            skipRequested = false;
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
        surround = new SurroundDrawable();
        root.setBackground(surround);
        lastPalettePosition = -1;
        applySurround(position);
        root.setContentDescription("JIMI 欢迎影片");
        texture = new TextureView(activity);
        // The transformed video occupies only its fitted rectangle. Let the
        // sampled surround show through the remaining tall/wide screen area.
        texture.setOpaque(false);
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
        skip = new TextView(activity);
        skip.setText("×");
        skip.setTextSize(25);
        skip.setTypeface(Typeface.create("sans-serif", Typeface.NORMAL));
        skip.setTextColor(Color.WHITE);
        skip.setGravity(Gravity.CENTER);
        skip.setIncludeFontPadding(false);
        skip.setContentDescription("跳到你好");
        skip.setFocusable(true);
        skip.setClickable(true);
        skip.setVisibility(View.INVISIBLE);
        GradientDrawable skipCircle = new GradientDrawable();
        skipCircle.setShape(GradientDrawable.OVAL);
        skipCircle.setColor(Color.argb(165, 44, 48, 58));
        skip.setBackground(skipCircle);
        FrameLayout.LayoutParams skipLayout = new FrameLayout.LayoutParams(dp(44), dp(44), Gravity.TOP | Gravity.END);
        skipLayout.setMargins(0, dp(20), dp(18), 0);
        root.addView(skip, skipLayout);
        skip.setOnClickListener(view -> skipToHello());
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (view != root || start == null) return insets;
            int safeBottom = insets.getStableInsetBottom();
            buttonLayout.bottomMargin = dp(48) + safeBottom;
            start.setLayoutParams(buttonLayout);
            int safeTop = insets.getStableInsetTop();
            int safeRight = insets.getStableInsetRight();
            if (Build.VERSION.SDK_INT >= 28 && insets.getDisplayCutout() != null) {
                safeTop = Math.max(safeTop, insets.getDisplayCutout().getSafeInsetTop());
                safeRight = Math.max(safeRight, insets.getDisplayCutout().getSafeInsetRight());
            }
            skipLayout.topMargin = dp(20) + safeTop;
            skipLayout.rightMargin = dp(18) + safeRight;
            if (skip != null) skip.setLayoutParams(skipLayout);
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
                if (palette != null && !palette.matchesDuration(media.getDuration())) {
                    palette = null;
                    Arrays.fill(edgeColors, BACKGROUND);
                    surround.setColors(edgeColors);
                }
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
                hideSkip();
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
        updateSurroundFromPlayer();
        try { updateSkipFromPosition(player.getCurrentPosition()); }
        catch (RuntimeException ignored) { }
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

    private int helloStartPosition() {
        int duration = player == null ? 0 : player.getDuration();
        // Keep older locally cached movies usable during a staged asset update.
        return duration >= HELLO_START_MS + 1000 ? HELLO_START_MS : Math.max(0, duration - 4000);
    }

    private void hideSkip() {
        if (skip == null) return;
        skip.animate().cancel();
        skip.setVisibility(View.INVISIBLE);
    }

    private void updateSkipFromPosition(int playedPosition) {
        if (skip == null || !active || !prepared || player == null) return;
        boolean show = foreground && !ended && !leaving && !seeking && !skipRequested
                && playedPosition >= SKIP_AFTER_MS && playedPosition < helloStartPosition();
        if (!show) { hideSkip(); return; }
        if (skip.getVisibility() != View.VISIBLE) {
            skip.setAlpha(0f);
            skip.setVisibility(View.VISIBLE);
            skip.animate().alpha(1f).setDuration(180).start();
        }
    }

    private void skipToHello() {
        if (!active || !foreground || !prepared || player == null || ended || leaving
                || seeking || skipRequested || skip == null || skip.getVisibility() != View.VISIBLE) return;
        try {
            MediaPlayer current = player;
            int playedPosition = current.getCurrentPosition();
            int target = helloStartPosition();
            if (playedPosition < SKIP_AFTER_MS || playedPosition >= target) return;
            skipRequested = true;
            hideSkip();
            pause();
            position = target;
            frameRendered = false;
            seeking = true;
            current.setOnSeekCompleteListener(seeked -> {
                if (player != seeked || !active) return;
                seeking = false;
                applySurround(position);
                waitForFirstFrame();
                resume();
            });
            waitForFirstFrame();
            if (Build.VERSION.SDK_INT >= 26) current.seekTo((long) target, MediaPlayer.SEEK_CLOSEST);
            else current.seekTo(target);
        } catch (RuntimeException ignored) { close(false); }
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
        if (surround != null) surround.fit(width, height, videoWidth * scale, videoHeight * scale);
    }

    private void updateSurroundFromPlayer() {
        if (!foreground || focusInterrupted || leaving || palette == null || player == null) return;
        try { applySurround(player.getCurrentPosition()); }
        catch (RuntimeException ignored) { }
    }

    private void applySurround(int moviePosition) {
        if (palette == null || surround == null) return;
        // Driven exclusively by presented video frames and playback position:
        // pause/seek/background never advances an independent color animation.
        // At most about 30 updates/second, and no repaint for unchanged colors.
        if (lastPalettePosition >= 0 && moviePosition >= lastPalettePosition
                && moviePosition - lastPalettePosition < 33) return;
        palette.edgeColorsAt(moviePosition, edgeColors);
        lastPalettePosition = moviePosition;
        surround.setColors(edgeColors);
    }

    /** Extend each sampled edge outwards, retaining its horizontal/vertical color detail. */
    static final class SurroundDrawable extends Drawable {
        private final Paint[] paints = {new Paint(), new Paint(), new Paint(), new Paint()};
        private final int[][] colors = new int[4][WelcomePalette.PROFILE_SAMPLES];
        private float width = 1f, height = 1f, fittedWidth = 9f, fittedHeight = 16f;
        private boolean vertical = true;

        SurroundDrawable() {
            for (int[] edge : colors) Arrays.fill(edge, BACKGROUND);
            rebuild();
        }

        void fit(float width, float height, float fittedWidth, float fittedHeight) {
            this.width = width;
            this.height = height;
            this.fittedWidth = fittedWidth;
            this.fittedHeight = fittedHeight;
            vertical = height - fittedHeight >= width - fittedWidth;
            rebuild();
        }

        @Override protected void onBoundsChange(Rect bounds) {
            if (bounds.width() <= 0 || bounds.height() <= 0) return;
            float aspect = fittedWidth / fittedHeight;
            float containedWidth = Math.min(bounds.width(), bounds.height() * aspect);
            fit(bounds.width(), bounds.height(), containedWidth, containedWidth / aspect);
        }

        void setColors(int[] value) {
            boolean changed = false;
            for (int edge = 0; edge < 4; edge++) {
                for (int anchor = 0; anchor < WelcomePalette.PROFILE_SAMPLES; anchor++) {
                    int color = value[edge * WelcomePalette.PROFILE_SAMPLES + anchor];
                    if (colors[edge][anchor] != color) {
                        colors[edge][anchor] = color;
                        changed = true;
                    }
                }
            }
            if (changed) rebuild();
        }

        private void rebuild() {
            float left = (width - fittedWidth) / 2f, top = (height - fittedHeight) / 2f;
            for (int edge = 0; edge < 4; edge++) {
                if ((edge < 2) != vertical) continue;
                paints[edge].setShader(edge < 2
                        ? new LinearGradient(left, 0f, left + Math.max(1f, fittedWidth), 0f, colors[edge], null, Shader.TileMode.CLAMP)
                        : new LinearGradient(0f, top, 0f, top + Math.max(1f, fittedHeight), colors[edge], null, Shader.TileMode.CLAMP));
            }
            invalidateSelf();
        }

        @Override public void draw(Canvas canvas) {
            canvas.drawColor(colors[0][0]);
            float left = (width - fittedWidth) / 2f, top = (height - fittedHeight) / 2f;
            // A one-pixel overlap lies beneath the opaque movie, avoiding a
            // fractional layout seam without tinting any visible video pixels.
            if (vertical) {
                canvas.drawRect(0f, 0f, width, top + 1f, paints[0]);
                canvas.drawRect(0f, top + fittedHeight - 1f, width, height, paints[1]);
            } else {
                canvas.drawRect(0f, 0f, left + 1f, height, paints[2]);
                canvas.drawRect(left + fittedWidth - 1f, 0f, width, height, paints[3]);
            }
        }
        @Override public void setAlpha(int alpha) { for (Paint paint : paints) paint.setAlpha(alpha); invalidateSelf(); }
        @Override public void setColorFilter(ColorFilter filter) { for (Paint paint : paints) paint.setColorFilter(filter); invalidateSelf(); }
        @Override public int getOpacity() { return PixelFormat.OPAQUE; }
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
        try { if (player.isPlaying()) player.pause(); if (!seeking) position = player.getCurrentPosition(); }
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

    // 审阅说明：按准备计时器、播放器、Surface、音频焦点的顺序释放，窗口重建前不保留旧渲染资源。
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

    // 审阅说明：配置重建保留业务进度但释放旧窗口；普通离开则关闭整个欢迎流程。
    void detach(boolean retain) {
        if (!retain) { close(false); return; }
        releaseWindow();
    }

    // 审阅说明：先释放媒体，再解除对话框监听及动画，最后清空 Activity 和控件引用，防止回调重入。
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
        surround = null;
        texture = null;
        start = null;
        if (skip != null) skip.animate().cancel();
        skip = null;
        leaving = false;
    }

    // 审阅说明：只有正常到达结尾并主动进入应用才记已看完；取消、超时或生命周期中断不冒充完成。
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
