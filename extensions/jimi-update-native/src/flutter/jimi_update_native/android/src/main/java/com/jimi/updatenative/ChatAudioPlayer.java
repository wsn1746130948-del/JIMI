// 维护说明（职责与约束）
// 聊天语音消息的无声对话框播放器：只由 Python 明确调用，播放状态由查询接口返回。
// 播放器属于插件实例，切 Activity、停止或插件销毁时必须释放；迟到的 prepare 回调不得操作新音频。

package com.jimi.updatenative;

import android.content.Context;
import android.media.AudioAttributes;
import android.media.MediaPlayer;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.util.HashMap;
import java.util.Map;

/** Headless voice-note player shared by the chat bubbles; one note at a time. */
final class ChatAudioPlayer {
    private MediaPlayer player;
    private String current;
    private boolean prepared;
    private boolean completed;
    private boolean playWhenReady;

    boolean owns(String path) {
        if (path == null || current == null) return false;
        if (path.equals(current)) return true;
        // Android may expose the same sandbox as /data/user/0 or /data/data.
        try { return current.equals(new File(path).getCanonicalPath()); }
        catch (IOException | SecurityException invalidPath) { return false; }
    }

    /** Accept only bounded files inside the app's private chat-media directories. */
    static File accept(Context context, String path) {
        try {
            return ChatAttachments.privateMedia(context, path);
        } catch (IOException | RuntimeException error) {
            return null;
        }
    }

    Map<String, Object> open(Context context, String path) {
        File file = accept(context, path);
        if (file == null) return unavailable("invalid_path");
        // 同一位置重复打开只恢复播放，不重建 MediaPlayer，避免位置回零。
        if (current != null && current.equals(file.getPath()) && player != null) {
            playWhenReady = true;
            completed = false;
            if (prepared && !player.isPlaying()) player.start();
            return state();
        }
        stop();
        final MediaPlayer media = new MediaPlayer();
        player = media;
        current = file.getPath();
        prepared = false;
        playWhenReady = true;
        try {
            media.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
            // Give the media service an already-open descriptor for our private WAV.
            try (FileInputStream source = new FileInputStream(file)) {
                media.setDataSource(source.getFD());
            }
            media.setOnPreparedListener(ready -> {
                if (player != ready) return;
                prepared = true;
                if (playWhenReady) ready.start();
            });
            media.setOnCompletionListener(finished -> {
                if (player == finished) completed = true;
            });
            media.setOnErrorListener((failed, what, extra) -> {
                if (player == failed) { player = null; current = null; prepared = false; }
                failed.release();
                return true;
            });
            media.prepareAsync();
            return state();
        } catch (IOException | RuntimeException error) {
            stop();
            return unavailable("audio_unavailable");
        }
    }

    Map<String, Object> command(String action, int position) {
        // Cancellation also owns the asynchronous prepare stage. Releasing
        // here prevents its delayed onPrepared callback from starting playback.
        if ("stop".equals(action)) {
            stop();
            return state();
        }
        MediaPlayer media = player;
        if (media == null) return unavailable("not_ready");
        if ("play".equals(action) || "pause".equals(action)) {
            playWhenReady = "play".equals(action);
            if (!prepared) return state();
        } else if (!prepared) return unavailable("not_ready");
        try {
            if ("play".equals(action)) {
                completed = false;
                if (!media.isPlaying()) media.start();
            } else if ("pause".equals(action)) {
                if (media.isPlaying()) media.pause();
            } else if ("seek".equals(action)) {
                completed = false;
                media.seekTo(Math.max(0, Math.min(position, media.getDuration())));
            } else {
                return unavailable("invalid_action");
            }
        } catch (IllegalStateException error) {
            return unavailable("audio_unavailable");
        }
        return state();
    }

    Map<String, Object> state() {
        Map<String, Object> reply = new HashMap<>();
        MediaPlayer media = player;
        boolean ready = media != null && prepared;
        reply.put("available", true);
        reply.put("ready", ready);
        reply.put("completed", ready && completed);
        reply.put("playing", ready && media.isPlaying());
        reply.put("position", ready ? media.getCurrentPosition() : 0);
        reply.put("duration", ready ? media.getDuration() : 0);
        return reply;
    }

    void stop() {
        MediaPlayer old = player;
        player = null;
        current = null;
        prepared = false;
        completed = false;
        if (old != null) {
            try { old.stop(); } catch (RuntimeException ignored) { }
            old.release();
        }
    }

    private static Map<String, Object> unavailable(String reason) {
        Map<String, Object> reply = new HashMap<>();
        reply.put("available", false);
        reply.put("reason", reason);
        return reply;
    }
}
