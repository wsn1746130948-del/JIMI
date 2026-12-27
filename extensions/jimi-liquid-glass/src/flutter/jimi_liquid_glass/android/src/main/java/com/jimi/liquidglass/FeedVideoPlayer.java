package com.jimi.liquidglass;

import android.content.Context;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.SystemClock;
import android.view.Surface;
import androidx.media3.common.AudioAttributes;
import androidx.media3.common.C;
import androidx.media3.common.Format;
import androidx.media3.common.MediaItem;
import androidx.media3.common.PlaybackException;
import androidx.media3.common.Player;
import androidx.media3.common.VideoSize;
import androidx.media3.datasource.HttpDataSource;
import androidx.media3.exoplayer.DefaultLoadControl;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory;
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy;
import io.flutter.plugin.common.BinaryMessenger;
import io.flutter.plugin.common.MethodCall;
import io.flutter.plugin.common.MethodChannel;
import io.flutter.view.TextureRegistry;
import java.net.URI;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

/** Streams the selected post into a Flutter texture; there is at most one decoder per engine. */
final class FeedVideoPlayer implements MethodChannel.MethodCallHandler {
    private static final long LOAD_TIMEOUT = 25000;
    private static final long WATCH_SAMPLE_MS = 500;
    private static final long WATCH_PROGRESS_MS = 8000;
    private static final long MIN_SHORT_WATCH_MS = 3000;
    private final Context context;
    private final TextureRegistry textures;
    private final MethodChannel channel;
    private final FeedVideoCache mediaCache;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Set<Playback> closing = new HashSet<>();
    private HandlerThread decoderThread;
    private Handler decoder;
    private Playback active;

    FeedVideoPlayer(Context context, BinaryMessenger messenger, TextureRegistry textures) {
        this.context = context.getApplicationContext();
        this.textures = textures;
        mediaCache = new FeedVideoCache(this.context);
        channel = new MethodChannel(messenger, "jimi/feed_video");
        channel.setMethodCallHandler(this);
    }

    static boolean mediaUrl(String url) {
        if (url == null || url.length() > 2048) return false;
        try {
            URI value = URI.create(url);
            String scheme = value.getScheme();
            return ("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme))
                    && value.getHost() != null && value.getRawUserInfo() == null
                    && (value.getRawQuery() == null || "stream=1".equals(value.getRawQuery()))
                    && value.getRawFragment() == null
                    && value.normalize().equals(value)
                    && value.getRawPath().matches("/(?:[^/]+/)*api/oxygen/media/[1-9][0-9]{0,18}");
        } catch (IllegalArgumentException invalid) {
            return false;
        }
    }

    @Override public void onMethodCall(MethodCall call, MethodChannel.Result result) {
        if ("prefetch".equals(call.method)) {
            result.success(mediaCache.prefetch(call.argument("cache_scope"), call.argument("urls")));
            return;
        }
        Number id = call.argument("id");
        if (id == null || id.longValue() <= 0) {
            result.error("invalid_video", "视频参数无效", null);
            return;
        }
        long number = id.longValue();
        if ("open".equals(call.method)) {
            String url = call.argument("url");
            if (!mediaUrl(url)) {
                result.error("invalid_video", "视频地址无效", null);
                return;
            }
            Object suppliedScope = call.argument("cache_scope");
            String cacheScope = FeedVideoCache.validScope(suppliedScope) ? (String) suppliedScope : "";
            // 一个播放器只服务当前打开的帖子。新视频先撤掉旧会话，再复用解码线程。
            // 返回 texture 标识后仍可能没有画面，界面要等首帧回调才能撤掉封面。
            release();
            try {
                if (decoder == null) {
                    decoderThread = new HandlerThread("JIMI-feed-video");
                    decoderThread.start();
                    decoder = new Handler(decoderThread.getLooper());
                }
                active = new Playback(number, decoder, Boolean.TRUE.equals(call.argument("watch_enabled")),
                        Boolean.TRUE.equals(call.argument("user_initiated")));
                long texture = active.texture.id();
                mediaCache.playing(cacheScope, url);
                active.start(url, cacheScope);
                result.success(texture);
            } catch (RuntimeException | LinkageError failure) {
                release();
                result.error("video_unavailable", "暂时无法播放这条视频", null);
            }
            return;
        }
        // 快速划走后旧卡片可能比新视频更晚收到销毁事件。由会话编号判断操作归属，
        // 丢弃过期的暂停、静音或释放请求，避免影响当前帖子。
        Playback session = active;
        if (session == null || session.id != number) { result.success(null); return; }
        switch (call.method) {
            case "release": release(); break;
            case "playing": session.setPlaying(Boolean.TRUE.equals(call.argument("value"))); break;
            case "muted": session.setMuted(Boolean.TRUE.equals(call.argument("value"))); break;
            default: result.notImplemented(); return;
        }
        result.success(null);
    }

    private void release() {
        Playback old = active;
        active = null;
        mediaCache.playing("", "");
        if (old != null) old.close();
    }

    void detach() {
        channel.setMethodCallHandler(null);
        release();
        mediaCache.detach();
        // Engine teardown cannot wait for the decoder or leave Flutter
        // texture unregistration queued until after the JNI detaches.
        for (Playback session : new ArrayList<>(closing)) session.releaseTexture();
        if (decoderThread != null) decoderThread.quitSafely();
        decoderThread = null;
        decoder = null;
    }

    private final class Playback implements TextureRegistry.SurfaceProducer.Callback, Player.Listener {
        private final long id;
        private final Handler worker;
        private final TextureRegistry.SurfaceProducer texture;
        // The renderer owns the texture on main. Only the decoder looper
        // touches ExoPlayer, including its construction and disposal. Its HTTP
        // loader runs separately, so a slow source cannot block this queue.
        private volatile boolean started, closed;
        private ExoPlayer player;
        private volatile boolean rendered;
        private boolean desiredPlaying = true;
        private final boolean watchEnabled;
        private boolean watchRequested, watchReported;
        private long watchPosition, watchProgress;
        private boolean textureReleased;
        private double width;
        private int height, rotation;
        private final boolean surfaceHandlesRotation;
        private String state = "loading", statusMessage = "";
        private final Runnable timeout = () -> fail("视频加载超时，请重试");
        private final Runnable watchSample = this::sampleWatchProgress;

        Playback(long id, Handler worker, boolean watchEnabled, boolean userInitiated) {
            this.id = id;
            this.worker = worker;
            this.watchEnabled = watchEnabled;
            watchRequested = watchEnabled && userInitiated;
            texture = textures.createSurfaceProducer();
            surfaceHandlesRotation = texture.handlesCropAndRotation();
            texture.setCallback(this);
        }

        void start(String url, String cacheScope) {
            Surface surface = texture.getSurface();
            // A source can connect without delivering a decodable frame.
            armTimeout();
            submit(() -> {
                started = true;
                if (closed) return;
                try { prepare(url, cacheScope, surface); }
                catch (RuntimeException | LinkageError failure) {
                    main.post(() -> fail("暂时无法播放这条视频"));
                }
            });
        }

        private void submit(Runnable task) {
            worker.postAtTime(task, this, SystemClock.uptimeMillis());
        }

        private void prepare(String url, String cacheScope, Surface surface) {
            DefaultMediaSourceFactory sources = new DefaultMediaSourceFactory(mediaCache.playbackSource(cacheScope))
                    .setLoadErrorHandlingPolicy(new DefaultLoadErrorHandlingPolicy(2));
            // A short first-frame buffer makes progressive posts start promptly;
            // a larger rebuffer cushion absorbs the next brief network dip.
            // Only the current post owns these bytes, without a retained back buffer.
            DefaultLoadControl load = new DefaultLoadControl.Builder()
                    .setBufferDurationsMs(2500, 12000, 500, 1500)
                    .setTargetBufferBytes(12 * 1024 * 1024)
                    .setBackBuffer(0, false).build();
            player = new ExoPlayer.Builder(context).setLooper(worker.getLooper())
                    .setMediaSourceFactory(sources).setLoadControl(load).build();
            player.addListener(this);
            player.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MOVIE).build(), false);
            player.setVolume(0);
            player.setRepeatMode(Player.REPEAT_MODE_ONE);
            player.setVideoSurface(surface);
            // The media endpoint is public. Neither account headers nor passwords
            // enter the HTTP loader. It handles ranges and cancels on release.
            player.setMediaItem(MediaItem.fromUri(url));
            player.setPlayWhenReady(desiredPlaying);
            player.prepare();
        }

        private void armTimeout() {
            main.removeCallbacks(timeout);
            main.postDelayed(timeout, LOAD_TIMEOUT);
        }

        @Override public void onPlaybackStateChanged(int state) {
            if (closed) return;
            if (state == Player.STATE_BUFFERING) {
                main.post(() -> {
                    if (closed) return;
                    report("loading", rendered ? "视频缓冲中…" : "正在加载视频…");
                    armTimeout();
                });
            } else if (state == Player.STATE_READY && (rendered || !desiredPlaying)) {
                signalReady();
            }
        }

        // 正在播放时，解码器就绪并不保证纹理已经收到画面。真正出首帧才设 rendered。
        // 若用户已暂停，允许上面的 STATE_READY 结束加载提示，避免一直等不会出现的首帧。
        @Override public void onRenderedFirstFrame() {
            if (closed) return;
            rendered = true;
            updateWatchSample();
            signalReady();
        }

        @Override public void onIsPlayingChanged(boolean playing) {
            updateWatchSample();
        }

        private boolean watching() {
            return !closed && watchRequested && rendered && player != null && player.isPlaying();
        }

        private void updateWatchSample() {
            if (!watchEnabled) return;
            worker.removeCallbacks(watchSample);
            if (watching()) {
                watchPosition = player.getCurrentPosition();
                scheduleWatchSample();
            }
        }

        private void scheduleWatchSample() {
            worker.postAtTime(watchSample, this, SystemClock.uptimeMillis() + WATCH_SAMPLE_MS);
        }

        private void sampleWatchProgress() {
            if (!watching()) return;
            long position = player.getCurrentPosition();
            long duration = player.getDuration();
            // 有效观看以播放头实际前进量为准。循环回到开头时用片长补齐跨界的一段，
            // 并为单次增量设置上限。达到阈值后只向仍处于活动状态的会话报告一次。
            long advance = position - watchPosition;
            if (advance < 0 && duration > 0) advance += duration; // The current post loops.
            // Only movement of the playhead counts. Buffering and waiting at a
            // decoded poster do not generate evidence, nor does silent autoplay.
            watchProgress += Math.min(WATCH_SAMPLE_MS * 2, Math.max(0, advance));
            watchPosition = position;
            long required = duration > 0
                    ? Math.min(WATCH_PROGRESS_MS, Math.max(MIN_SHORT_WATCH_MS, Math.round(duration * 0.7)))
                    : WATCH_PROGRESS_MS;
            if (watchProgress < required) {
                scheduleWatchSample();
                return;
            }
            watchRequested = false;
            watchReported = true;
            main.post(() -> {
                if (active == this && !closed) {
                    Map<String, Object> event = new HashMap<>();
                    event.put("id", id);
                    event.put("state", "watched");
                    channel.invokeMethod("state", event);
                }
            });
        }

        @Override public void onVideoSizeChanged(VideoSize size) {
            if (!closed && size.width > 0 && size.height > 0) {
                // The SurfaceTexture backend applies this metadata itself. ImageReader
                // needs the Flutter texture rotated, while Media3 reports display size.
                Format format = player == null ? null : player.getVideoFormat();
                int degrees = surfaceHandlesRotation || format == null ? 0 : format.rotationDegrees;
                main.post(() -> {
                    if (closed) return;
                    double aspect = size.pixelWidthHeightRatio;
                    width = size.width * (aspect > 0 && Double.isFinite(aspect) ? aspect : 1);
                    height = size.height;
                    rotation = degrees == 90 || degrees == 180 || degrees == 270 ? degrees / 90 : 0;
                    report(state, statusMessage);
                });
            }
        }

        @Override public void onPlayerError(PlaybackException error) {
            String message;
            Throwable cause = error.getCause();
            if (cause instanceof HttpDataSource.InvalidResponseCodeException response) {
                message = "视频服务返回 HTTP " + response.responseCode + "，请重试";
            } else if (error.errorCode == PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_TIMEOUT) {
                message = "视频网络读取超时，请重试";
            } else if (error.errorCode == PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_FAILED) {
                message = "无法连接视频服务，请重试";
            } else if (error.errorCode == PlaybackException.ERROR_CODE_DECODING_FORMAT_UNSUPPORTED
                    || error.errorCode == PlaybackException.ERROR_CODE_DECODING_FAILED
                    || error.errorCode == PlaybackException.ERROR_CODE_DECODER_INIT_FAILED) {
                message = "此设备暂时无法解码视频";
            } else {
                message = "视频加载失败，请重试";
            }
            main.post(() -> fail(message));
        }

        private void signalReady() {
            main.post(() -> {
                if (closed) return;
                main.removeCallbacks(timeout);
                report("ready", "");
            });
        }

        @Override public void onSurfaceAvailable() {
            main.post(() -> {
                if (closed) return;
                try { bindSurface(texture.getSurface()); }
                catch (RuntimeException unavailable) { fail("视频画面暂不可用，请重试"); }
            });
        }

        @Override public void onSurfaceCleanup() {
            main.post(() -> { if (!closed) bindSurface(null); });
        }

        private void bindSurface(Surface surface) {
            submit(() -> {
                if (player == null || closed) return;
                try { player.setVideoSurface(surface); }
                catch (RuntimeException unavailable) { main.post(() -> fail("视频画面暂不可用，请重试")); }
            });
        }

        void setPlaying(boolean playing) {
            submit(() -> {
                if (closed) return;
                desiredPlaying = playing;
                if (watchEnabled) {
                    watchRequested = playing && !watchReported;
                    watchProgress = 0;
                    if (!playing) worker.removeCallbacks(watchSample);
                }
                if (player == null) return;
                try {
                    player.setPlayWhenReady(playing);
                } catch (RuntimeException unavailable) {
                    main.post(() -> fail("暂时无法播放这条视频"));
                }
            });
        }

        void setMuted(boolean muted) {
            submit(() -> {
                if (closed || player == null) return;
                try { player.setVolume(muted ? 0 : 1); }
                catch (RuntimeException unavailable) { main.post(() -> fail("暂时无法播放这条视频")); }
            });
        }

        private void report(String state, String message) {
            if (active != this || closed) return;
            this.state = state;
            statusMessage = message;
            Map<String, Object> event = new HashMap<>();
            event.put("id", id);
            event.put("state", state);
            event.put("message", message);
            event.put("width", width);
            event.put("height", height);
            event.put("quarterTurns", rotation);
            event.put("rendered", rendered);
            channel.invokeMethod("state", event);
        }

        private void fail(String message) {
            if (closed) return;
            report("error", message);
            close();
            if (active == this) {
                active = null;
                mediaCache.playing("", "");
            }
        }

        // 先让后续回调失效，再移除属于本次播放的排队任务。已启动的播放器在解码线程释放，
        // 完成后通知主线程注销纹理。这里若同步等待解码器，会让连续滑动卡在上一张卡片。
        void close() {
            if (closed) return;
            closed = true;
            main.removeCallbacks(timeout);
            texture.setCallback(null);
            // Abort tasks for pages skipped before they reached the single
            // decoder queue. A blocked OS call can hold only its own texture.
            worker.removeCallbacksAndMessages(this);
            if (started) {
                closing.add(this);
                worker.post(() -> {
                    try {
                        if (player != null) player.release();
                    } catch (RuntimeException | LinkageError unavailable) {
                        // The decoder may already have been lost with the media service.
                    } finally {
                        player = null;
                        main.post(this::releaseTexture);
                    }
                });
            } else {
                releaseTexture();
            }
        }

        private void releaseTexture() {
            if (textureReleased) return;
            textureReleased = true;
            closing.remove(this);
            texture.release();
        }
    }
}
