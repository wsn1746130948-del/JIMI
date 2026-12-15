package dev.wired.ultra;

import android.Manifest;
import android.app.Activity;
import android.app.KeyguardManager;
import android.content.pm.PackageManager;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import io.flutter.embedding.engine.FlutterEngine;
import io.flutter.plugin.common.MethodChannel;

/** One foreground utterance. Only the two bundled, pinned model files go to disk. */
final class RigVoice {
    private static final int RATE = 16000, TIME_LIMIT = 10000;
    private static final int CAPACITY = RATE * 2 * TIME_LIMIT / 1000;
    private static final String ASSETS = "flutter_assets/packages/jimi_update_native/assets/voice_models/";
    private final Activity activity;
    private final MethodChannel channel;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Handler deadlines = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private Session current;
    private boolean closed;

    RigVoice(Activity activity, FlutterEngine engine) {
        this.activity = activity;
        channel = new MethodChannel(engine.getDartExecutor().getBinaryMessenger(), "dev.wired.ultra/offline");
    }

    private static final class Session {
        final byte[] audio = new byte[CAPACITY];
        final RigSpeechGate gate = new RigSpeechGate();
        MethodChannel.Result starting, stopping, endpoint;
        boolean ended, endpointDelivered;
        volatile boolean stop, cancelled;
        int used;
        AudioRecord recorder;
        Session(MethodChannel.Result start) { starting = start; }

        synchronized boolean begin(AudioRecord source) {
            if (cancelled || stop) return false;
            source.startRecording();
            if (source.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING)
                throw new IllegalStateException("microphone unavailable");
            recorder = source;
            return true;
        }

        synchronized void halt() {
            stop = true;
            if (recorder != null) {
                try { recorder.stop(); } catch (IllegalStateException ignored) {}
                recorder = null;
            }
        }
    }

    void start(MethodChannel.Result reply) {
        KeyguardManager guard = activity.getSystemService(KeyguardManager.class);
        if (closed || activity.isFinishing() || activity.isDestroyed() || !activity.hasWindowFocus()
                || guard == null || guard.isDeviceLocked() || guard.isKeyguardLocked()) {
            reply.error("voice_inactive", "请在解锁后打开助手", null);
            return;
        }
        if (current != null) {
            reply.error("voice_busy", "语音任务进行中", null);
            return;
        }
        if (activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            activity.requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 5044);
            reply.error("microphone_permission", "允许麦克风后请再试一次", null);
            return;
        }
        Session s = current = new Session(reply);
        deadlines.postDelayed(() -> {
            if (current == s && s.starting != null) fail(s, "voice_timeout", "录音启动超时");
        }, 4500);
        worker.execute(() -> capture(s));
    }

    private void capture(Session s) {
        AudioRecord source = null;
        try {
            int min = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT);
            if (min < 1) throw new IllegalStateException();
            source = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(6400, min * 2));
            if (!s.begin(source)) return;
            long deadline = SystemClock.elapsedRealtime() + TIME_LIMIT;
            main.post(() -> {
                if (current != s) return;
                MethodChannel.Result reply = s.starting;
                s.starting = null;
                reply.success(true);
                deadlines.postDelayed(() -> {
                    if (current == s && s.stopping == null) cancel();
                }, TIME_LIMIT + 5000);
            });
            while (!s.stop && s.used < CAPACITY && SystemClock.elapsedRealtime() < deadline) {
                int count = source.read(s.audio, s.used, Math.min(3200, CAPACITY - s.used),
                        AudioRecord.READ_NON_BLOCKING);
                if (count > 0) {
                    int offset = s.used;
                    s.used += count;
                    if (s.gate.accept(s.audio, offset, count)) break;
                } else if (count == 0) SystemClock.sleep(15);
                else if (!s.stop) throw new IllegalStateException();
            }
        } catch (RuntimeException error) {
            if (!s.stop) main.post(() -> fail(s, "voice_record", "无法使用麦克风"));
        } finally {
            s.halt();
            if (source != null) source.release();
            if (s.cancelled) Arrays.fill(s.audio, (byte) 0);
            // Release the recorder before Flutter requests recognition, even
            // if a slow first frame delayed the endpoint subscription.
            main.post(() -> {
                if (current != s || s.stopping != null) return;
                s.ended = true;
                resolveEndpoint(s);
            });
        }
    }

    void awaitEndpoint(MethodChannel.Result reply) {
        Session s = current;
        if (s == null || s.stopping != null || s.endpoint != null || s.endpointDelivered) {
            reply.success(null);
            return;
        }
        s.endpoint = reply;
        if (s.ended) resolveEndpoint(s);
    }

    private void resolveEndpoint(Session s) {
        MethodChannel.Result reply = s.endpoint;
        s.endpoint = null;
        if (reply == null) return;
        if (s.stopping != null) {
            reply.success(null);
        } else if (s.gate.heardSpeech()) {
            s.endpointDelivered = true;
            reply.success(true);
        } else {
            current = null;
            deadlines.removeCallbacksAndMessages(null);
            Arrays.fill(s.audio, (byte) 0);
            reply.success(false);
        }
    }

    void stop(MethodChannel.Result reply) {
        Session s = current;
        if (s == null || s.starting != null || s.stopping != null) {
            reply.error("voice_inactive", "当前没有可结束的录音", null);
            return;
        }
        s.stopping = reply;
        s.halt();
        resolveEndpoint(s);
        deadlines.postDelayed(() -> fail(s, "voice_timeout", "离线识别超时"), 32000);
        // Submission to the same executor waits for capture to release the microphone.
        worker.execute(() -> {
            try {
                if (s.cancelled) return;
                if (!s.gate.heardSpeech()) {
                    main.post(() -> fail(s, "voice_silent", "没有检测到说话声"));
                    return;
                }
                File dir = new File(activity.getCacheDir(), "rig_voice_ctc");
                if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException();
                install(dir, "model.int8.onnx", 26342340,
                        "68c9c943840f7d9cf3e8a4970ba50f404feb5277f611fa82b7e72267786fa84a");
                install(dir, "tokens.txt", 13366,
                        "6fed8c6c248516f38e7faa19404b57413e8ce259f1cbc1fa4aebc86eac32fdfd");
                if (s.cancelled) return;
                byte[] pcm = Arrays.copyOf(s.audio, s.used & ~1);
                main.post(() -> recognize(s, pcm, dir));
            } catch (Exception unavailable) {
                main.post(() -> fail(s, "voice_model", "离线模型不可用"));
            } finally {
                Arrays.fill(s.audio, (byte) 0);
            }
        });
    }

    private void recognize(Session s, byte[] pcm, File dir) {
        try {
            if (current != s) return;
            HashMap<String, Object> args = new HashMap<>();
            args.put("directory", dir.getAbsolutePath());
            args.put("pcm", pcm);
            channel.invokeMethod("recognize", args, new MethodChannel.Result() {
                @Override public void success(Object text) {
                    if (current != s) return;
                    if (!(text instanceof String)) {
                        fail(s, "voice_decode", "无法识别语音");
                        return;
                    }
                    current = null;
                    deadlines.removeCallbacksAndMessages(null);
                    s.stopping.success(text);
                }
                @Override public void error(String code, String message, Object details) {
                    fail(s, code, "离线识别失败");
                }
                @Override public void notImplemented() {
                    fail(s, "voice_unavailable", "离线识别组件不可用");
                }
            });
        } catch (RuntimeException unavailable) {
            fail(s, "voice_unavailable", "离线识别组件不可用");
        } finally {
            Arrays.fill(pcm, (byte) 0);
        }
    }

    private void fail(Session s, String code, String message) {
        if (current != s) return;
        current = null;
        deadlines.removeCallbacksAndMessages(null);
        s.cancelled = true;
        s.halt();
        worker.execute(() -> Arrays.fill(s.audio, (byte) 0));
        if (s.starting != null) s.starting.error(code, message, null);
        if (s.endpoint != null) s.endpoint.error(code, message, null);
        if (s.stopping != null) s.stopping.error(code, message, null);
    }

    void cancel() {
        if (current != null) fail(current, "voice_cancelled", "录音已取消");
    }

    void close() {
        closed = true;
        cancel();
        worker.shutdown();
    }

    private void install(File dir, String name, int size, String sha) throws Exception {
        File file = new File(dir, name);
        if (matches(file, size, sha)) return;
        File temporary = File.createTempFile("rig-", ".model", dir);
        try {
            try (InputStream in = activity.getAssets().open(ASSETS + name);
                 FileOutputStream out = new FileOutputStream(temporary)) {
                byte[] buffer = new byte[65536];
                int n;
                while ((n = in.read(buffer)) != -1) out.write(buffer, 0, n);
            }
            if (!matches(temporary, size, sha)) throw new IOException("model integrity");
            Files.move(temporary.toPath(), file.toPath(), StandardCopyOption.REPLACE_EXISTING);
        } finally {
            Files.deleteIfExists(temporary.toPath());
        }
    }

    private static boolean matches(File file, int size, String sha) throws Exception {
        if (file.length() != size) return false;
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (InputStream in = new FileInputStream(file)) {
            byte[] buffer = new byte[65536];
            int n;
            while ((n = in.read(buffer)) != -1) digest.update(buffer, 0, n);
        }
        StringBuilder result = new StringBuilder();
        for (byte b : digest.digest()) result.append(String.format(java.util.Locale.ROOT, "%02x", b & 255));
        return sha.equals(result.toString());
    }
}
