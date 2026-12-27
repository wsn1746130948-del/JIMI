package com.jimi.updatenative;

import android.app.ActivityManager;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.PowerManager;
import android.os.Process;
import android.os.StatFs;
import android.os.SystemClock;
import android.os.Trace;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.RandomAccessFile;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Map;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.ScheduledThreadPoolExecutor;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;

/** One serial offline synthesizer. Oxygen motion may defer generation; playback has a separate owner. */
final class LocalAssistantSpeech {
    private static final String SOURCE = "models/qwen3-tts/voice-q4.gguf.";
    private static final String SHA = "67cbe04239d079d3e3649a054258b8cf1553a99a03cc5b38d57350c6905e4cbd";
    private static final long MODEL_BYTES = 760680704L;
    private static final long CHUNK = 192L * 1024 * 1024;
    private static final Object MODEL_LOCK = new Object();
    private static final Semaphore ENGINE_LEASE = new Semaphore(1);
    private static final String[] VOICES = {"Vivian", "Ono_Anna", "Serena"};
    private final Context app;
    private final ScheduledThreadPoolExecutor worker;
    private Job pending;
    private String owner;
    private SpeechPcmStream stream;
    private String streamError = "";
    private boolean streamRetryWav;
    private boolean closed;
    private boolean motionActive;
    private ScheduledFuture<?> idle;
    private long engine; // Read and freed only on the serial worker.
    private boolean gpuUnavailable;
    private volatile boolean engineUsesGpu; // Also read by the UI when selecting the next phrase length.
    private boolean gpuValidated;
    private volatile boolean preferShortIntro = true; // Also read by the UI when opening a stream.
    private final SpeechBackendSpeed backendSpeed = new SpeechBackendSpeed();
    private final SpeechCpuThreads cpuThreads = new SpeechCpuThreads(Runtime.getRuntime().availableProcessors());
    private int engineCpuThreads;
    private String backendAnswer;
    private boolean tryGpuForAnswer;
    private File gpuGuard; // Exists only during driver initialization and the first unverified synthesis.

    static final class Job {
        final String id;
        volatile boolean stopped;
        boolean retryWav; // Set by the worker only for an unpublished AudioTrack write failure.
        long handle; // Accessed only under the owning LocalAssistantSpeech monitor.
        long motionSince = -1;
        long motionTime;
        boolean hadMotion;
        Job(String id) { this.id = id; }

        void motion(boolean active, long now) {
            if (active && motionSince < 0) {
                motionSince = now;
                hadMotion = true;
            }
            if (!active && motionSince >= 0) {
                motionTime += now - motionSince;
                motionSince = -1;
            }
        }

        long motionTimeAt(long now) { return motionTime + (motionSince < 0 ? 0 : now - motionSince); }
    }

    LocalAssistantSpeech(Context app) {
        this.app = app;
        worker = new ScheduledThreadPoolExecutor(1, task -> new Thread(task, "jimi-offline-read-aloud"));
        worker.setRemoveOnCancelPolicy(true);
        worker.setExecuteExistingDelayedTasksAfterShutdownPolicy(false);
        worker.setKeepAliveTime(30, TimeUnit.SECONDS);
        worker.allowCoreThreadTimeOut(true);
    }

    static Map<String, Object> result(boolean ok, String message) {
        Map<String, Object> value = new HashMap<>();
        value.put("ok", ok);
        if (!message.isEmpty()) value.put("message", message);
        return value;
    }

    synchronized void setMotionActive(boolean active) {
        if (closed || motionActive == active) return;
        motionActive = active;
        if (pending != null && !pending.stopped) {
            pending.motion(active, SystemClock.elapsedRealtime());
            if (pending.handle != 0) nativeSetMotion(pending.handle, active);
        }
    }

    synchronized Map<String, Object> motionWait(String id) {
        boolean active = pending != null && pending.id.equals(id) && !pending.stopped;
        Map<String, Object> result = new HashMap<>();
        result.put("active", active);
        result.put("wait_ms", active ? pending.motionTimeAt(SystemClock.elapsedRealtime()) : 0L);
        return result;
    }

    synchronized Map<String, Object> openStream(String id) {
        if (closed || id == null || !id.matches("[a-f0-9]{32}")) return result(false, "朗读参数无效");
        if (id.equals(owner) && stream != null) return streamState();
        if (idle != null) idle.cancel(false);
        closeStream();
        if (pending != null) cancelJob(pending);
        owner = id;
        stream = new SpeechPcmStream();
        streamError = "";
        streamRetryWav = false;
        return streamState();
    }

    synchronized Map<String, Object> streamSegment(String id, String text, String voice) {
        int index = Arrays.asList(VOICES).indexOf(voice);
        if (closed || stream == null || !owner.equals(id) || stream.finished()
                || !streamError.isEmpty() || pending != null && !pending.stopped
                || text == null || text.trim().isEmpty() || text.indexOf(0) >= 0
                || text.codePointCount(0, text.length()) > 96 || index < 0)
            return result(false, "当前朗读段不可用");
        if (idle != null) idle.cancel(false);
        Job job = new Job(id);
        job.motion(motionActive, SystemClock.elapsedRealtime());
        SpeechPcmStream sink = stream;
        pending = job;
        worker.execute(() -> {
            String error = synthesizeSegment(job, text, index, null, sink);
            synchronized (this) {
                if (pending != job) return;
                pending = null;
                if (stream != sink || closed) return;
                if (streamError.isEmpty()) {
                    streamError = error;
                    streamRetryWav = job.retryWav && !job.stopped;
                }
                if (!error.isEmpty()) sink.close();
                idle = worker.schedule(() -> releaseIfIdle(id), 25, TimeUnit.SECONDS);
            }
        });
        return streamState();
    }

    synchronized Map<String, Object> streamControl(String id, String action) {
        if (stream == null || !owner.equals(id)) return result(false, "朗读已结束");
        try {
            switch (action) {
                case "pause": stream.pause(true); break;
                case "play": stream.pause(false); break;
                case "finish":
                    if (pending != null) return result(false, "本段语音仍在生成");
                    stream.finish();
                    break;
                case "state": break;
                default: return result(false, "不支持的朗读操作");
            }
            return streamState();
        } catch (RuntimeException error) {
            stop(id);
            return result(false, "音频设备不可用，请重新朗读");
        }
    }

    private Map<String,Object> streamState() {
        if (stream.outputFailed() && streamError.isEmpty()) {
            streamError = generationError(-7, true);
            streamRetryWav = stream.written() == 0;
            stream.close();
            if (pending != null && !pending.stopped) cancelJob(pending);
        }
        Map<String,Object> state = result(streamError.isEmpty(), streamError);
        boolean shortSegments = backendSpeed.needsPreparedPhrases(engineUsesGpu);
        state.put("prefer_short_segments", shortSegments);
        if (!stream.started() && pending == null) state.put("prefer_short_intro", preferShortIntro || shortSegments);
        if (!streamError.isEmpty() && streamRetryWav) state.put("retry_wav", true);
        boolean completed = streamError.isEmpty() && stream.completed();
        long remaining = stream.remainingMillis();
        state.put("started", stream.started());
        state.put("playing", stream.started() && !stream.paused() && remaining > 0 && !completed);
        state.put("paused", stream.paused());
        state.put("completed", completed);
        state.put("remaining_ms", remaining);
        state.put("segment_done", pending == null || pending.stopped);
        state.put("wait_ms", pending == null ? 0L : pending.motionTimeAt(SystemClock.elapsedRealtime()));
        return state;
    }

    private void closeStream() {
        if (stream != null) { stream.close(); stream = null; }
    }

    synchronized void synthesize(String id, String text, String voice, String output, Consumer<Map<String, Object>> done) {
        int index = Arrays.asList(VOICES).indexOf(voice);
        if (closed || id == null || !id.matches("[a-f0-9]{32}") || text == null || text.trim().isEmpty()
                || text.indexOf(0) >= 0 || text.codePointCount(0, text.length()) > 96 || index < 0 || output == null) {
            done.accept(result(false, "朗读参数无效"));
            return;
        }
        if (pending != null && !pending.stopped) {
            if (pending.id.equals(id)) {
                done.accept(result(false, "上一段语音仍在生成"));
                return;
            }
            cancelJob(pending);
        }
        if (idle != null) idle.cancel(false);
        closeStream();
        owner = id;
        Job job = new Job(id);
        job.motion(motionActive, SystemClock.elapsedRealtime());
        pending = job;
        worker.execute(() -> {
            String error = synthesizeSegment(job, text, index, output, null);
            synchronized (this) {
                if (pending == job) pending = null;
                if (id.equals(owner) && pending == null && !closed) {
                    idle = worker.schedule(() -> releaseIfIdle(id), 25, TimeUnit.SECONDS);
                }
            }
            done.accept(result(error.isEmpty(), error));
        });
    }

    private void cancelJob(Job job) {
        job.stopped = true;
        if (job.handle != 0) nativeCancel(job.handle);
    }

    synchronized void stop(String id) {
        if (id == null || !id.equals(owner)) return;
        closeStream();
        if (pending != null) cancelJob(pending);
        owner = null;
        if (idle != null) idle.cancel(false);
        worker.execute(() -> releaseIfIdle(null));
    }

    synchronized void release(String id) {
        if (id == null || !id.equals(owner)) return;
        if (pending != null && !pending.stopped) { stop(id); return; }
        closeStream();
        owner = null;
        if (idle != null) idle.cancel(false);
        idle = worker.schedule(() -> releaseIfIdle(null), 25, TimeUnit.SECONDS);
    }

    synchronized void stopCurrent() {
        if (owner != null) { stop(owner); return; }
        if (!closed) {
            if (idle != null) idle.cancel(false);
            worker.execute(() -> releaseIfIdle(null));
        }
    }

    synchronized void close() {
        if (closed) return;
        closed = true;
        closeStream();
        if (pending != null) cancelJob(pending);
        owner = null;
        if (idle != null) idle.cancel(false);
        worker.execute(this::unload);
        worker.shutdown();
    }

    private void releaseIfIdle(String id) {
        synchronized (this) {
            if (pending != null || (id == null ? owner != null : !id.equals(owner))) return;
        }
        unload();
    }

    private void unload() {
        if (engine != 0) {
            try {
                nativeUnload(engine);
            } finally {
                engine = 0;
                preferShortIntro = true;
                engineUsesGpu = false;
                engineCpuThreads = 0;
                finishGpuAttempt();
                ENGINE_LEASE.release();
            }
        }
    }

    private boolean claimGpuAttempt() {
        if (gpuUnavailable) return false;
        gpuUnavailable = true;
        PackageManager pm = app.getPackageManager();
        if (!pm.hasSystemFeature(PackageManager.FEATURE_VULKAN_HARDWARE_VERSION, 0x00402000)) return false;
        try {
            // Some native graphics drivers terminate the process on failure. A
            // leftover guard selects CPU on the next run of this app/OS build.
            long update = pm.getPackageInfo(app.getPackageName(), 0).lastUpdateTime;
            String driverBuild = Integer.toHexString(Build.FINGERPRINT.hashCode());
            File guard = new File(app.getNoBackupFilesDir(), "tts-vulkan-" + driverBuild + "-" + update);
            if (!guard.createNewFile()) return false;
            gpuGuard = guard;
            gpuUnavailable = false;
            return true;
        } catch (IOException | PackageManager.NameNotFoundException | SecurityException e) {
            return false;
        }
    }

    private void finishGpuAttempt() {
        if (gpuGuard != null) {
            gpuGuard.delete();
            gpuGuard = null;
        }
    }

    private void tryLoadGpu(byte[] model, int threads) {
        if (!claimGpuAttempt()) return;
        engine = loadModel(model, threads, true);
        engineUsesGpu = engine != 0;
        if (!engineUsesGpu) {
            gpuUnavailable = true;
            finishGpuAttempt();
        }
    }

    private boolean revertCpuChoice() {
        if (tryGpuForAnswer || !gpuValidated || gpuUnavailable) return false;
        backendSpeed.cpuTrialFailed();
        tryGpuForAnswer = true;
        return true;
    }

    private String loadEngine(Job job) throws IOException {
        if (!nativeAwaitIdle(job.handle)) return "已停止朗读";
        ActivityManager manager = (ActivityManager) app.getSystemService(Context.ACTIVITY_SERVICE);
        ActivityManager.MemoryInfo memory = new ActivityManager.MemoryInfo();
        manager.getMemoryInfo(memory);
        if (memory.lowMemory || memory.availMem - memory.threshold < MODEL_BYTES + 192L * 1024 * 1024) {
            return "可用运行内存不足，请关闭其他应用后再朗读";
        }
        byte[] model = utf8(materialize(job).getPath());
        if (!nativeAwaitIdle(job.handle)) return "已停止朗读";
        if (!ENGINE_LEASE.tryAcquire()) return "朗读引擎正在切换，请稍后重试";
        try {
            int gpuThreads = Math.min(4, Math.max(1, Runtime.getRuntime().availableProcessors() - 1));
            if (tryGpuForAnswer) tryLoadGpu(model, gpuThreads);
            if (engine == 0) {
                if (!nativeAwaitIdle(job.handle)) return "已停止朗读";
                engine = loadModel(model, cpuThreads.threads(), false);
                if (engine == 0 && cpuThreads.threads() == 6 && nativeAwaitIdle(job.handle)) {
                    cpuThreads.widerFailed();
                    engine = loadModel(model, cpuThreads.threads(), false);
                }
                if (engine != 0) {
                    engineCpuThreads = cpuThreads.threads();
                    preferShortIntro = false;
                }
                else if (revertCpuChoice() && nativeAwaitIdle(job.handle)) tryLoadGpu(model, gpuThreads);
            }
        } finally {
            if (engine == 0) {
                finishGpuAttempt();
                ENGINE_LEASE.release();
            }
        }
        if (engine == 0) return "离线朗读模型加载失败，请检查设备可用内存";
        backendSpeed.modelLoaded();
        cpuThreads.modelLoaded();
        return "";
    }

    private boolean allowWiderCpu() {
        try {
            PowerManager power = app.getSystemService(PowerManager.class);
            if (power == null || power.isPowerSaveMode()) return false;
            return Build.VERSION.SDK_INT < 29 || power.getCurrentThermalStatus() < PowerManager.THERMAL_STATUS_MODERATE;
        } catch (RuntimeException ignored) { return false; }
    }

    private static long loadModel(byte[] model, int threads, boolean gpu) {
        Trace.beginSection(gpu ? "JIMI.TTS.Load.GPU" : "JIMI.TTS.Load.CPU");
        try { return nativeLoad(model, threads, gpu); }
        finally { Trace.endSection(); }
    }

    private int generateSegment(Job job, String text, int voice, File output, SpeechPcmStream sink, boolean fallback) {
        byte[] words = utf8(text);
        byte[] path = output == null ? null : utf8(output.getPath());
        long initialFrames = sink == null ? 0 : sink.accepted();
        long initialWait = sink == null ? 0 : sink.waitMillis();
        long start = SystemClock.elapsedRealtime();
        Trace.beginSection(engineUsesGpu ? "JIMI.TTS.Speak.GPU" : "JIMI.TTS.Speak.CPU");
        try {
            int status = sink != null && (fallback || backendSpeed.needsPreparedPhrases(engineUsesGpu))
                ? sink.verifyBeforePlayback(SpeechTextCoverage.minimumActiveFrames(text),
                    !engineUsesGpu && !fallback,
                    (probe, retry) -> {
                        if (retry) nativeRetryCpuSpeech(job.handle);
                        return nativeSpeak(engine, job.handle, words, voice, path, probe);
                    })
                : nativeSpeak(engine, job.handle, words, voice, path, sink);
            if (status == 0) {
                if (engineUsesGpu) {
                    gpuValidated = true;
                    preferShortIntro = false;
                    finishGpuAttempt();
                }
                // WAV from JNI has a fixed 44-byte header and 24 kHz mono PCM16.
                long audioMs = sink == null ? (output.length() - 44) / 48 : (sink.accepted() - initialFrames) / 24;
                long computeMs = SystemClock.elapsedRealtime() - start;
                if (sink != null) computeMs -= sink.waitMillis() - initialWait;
                synchronized (this) {
                    backendSpeed.completed(engineUsesGpu, computeMs, audioMs, job.hadMotion || job.stopped);
                    cpuThreads.sample(engineUsesGpu, computeMs, audioMs, job.hadMotion || job.stopped);
                }
            }
            return status;
        } finally { Trace.endSection(); }
    }

    private File privateOutput(String path) throws IOException {
        File f = new File(path).getCanonicalFile();
        File dir = f.getParentFile();
        if (dir == null || dir.getParentFile() == null || !dir.getName().equals("assistant_speech")
                || !new File(dir.getParentFile(), "..").getCanonicalFile().getName().equals("chat_media")
                || !f.getName().matches("speech-[a-zA-Z0-9_-]+\\.wav") || !f.isFile() || f.length() != 0) {
            throw new IOException("朗读临时文件无效");
        }
        for (File root : new File[]{app.getFilesDir(), app.getCacheDir(), new File(app.getDataDir(), "app_flutter")}) {
            if (f.getPath().startsWith(root.getCanonicalPath() + File.separator)) return f;
        }
        throw new IOException("朗读临时目录不可用");
    }

    // -9/-10 come from the JNI adapter (nonfinite or empty audio). A real
    // input-range failure, -3, cannot be fixed by switching compute devices.
    static boolean canRetryEngine(int status, boolean stopped, boolean published) {
        if (stopped || published) return false;
        return status == -2 || status == -5 || status == -6 || status == -8 || status == -9 || status == -10;
    }

    static boolean canRetryWav(int status, boolean stopped, boolean streaming, long answerFrames) {
        return status == -7 && !stopped && streaming && answerFrames == 0;
    }

    static String generationError(int status, boolean streaming) {
        switch (status) {
            case -1: return "朗读引擎未接受本段文字或音色参数（-1）";
            case -2: return "朗读引擎不支持本段合成（-2）";
            case -3: return "本段文字超出离线朗读引擎的输入范围（-3）";
            case -4: return "无法读取离线朗读模型（-4）";
            case -5: return "本机朗读计算设备出错（-5）";
            case -6: return "可用运行内存不足，请稍后重试";
            case -7: return streaming ? "音频输出中断，请重新朗读" : "语音文件写入失败，请检查存储空间";
            case -8: return "本机朗读引擎内部出错（-8）";
            case -9: return "本机生成的音频采样异常（-9）";
            case -10: return "朗读引擎未生成可播放的音频（-10）";
            case -11: return "本段朗读达到合成长度上限（-11）";
            case SpeechTextCoverage.TOO_SHORT: return "本段文字未能生成足够清晰、完整的语音，请重新朗读";
            default: return "本段语音生成失败（" + status + "）";
        }
    }

    private String synthesizeSegment(Job job, String text, int voice, String output, SpeechPcmStream sink) {
        File part = null;
        try {
            // The user is awaiting these samples. Keep normal priority for live
            // inference; the motion gate still yields between codec blocks.
            try { Process.setThreadPriority(sink == null ? Process.THREAD_PRIORITY_BACKGROUND : Process.THREAD_PRIORITY_DEFAULT); }
            catch (SecurityException ignored) { /* Some devices restrict raising nice again. */ }
            if (job.stopped) return "已停止朗读";
            File target = sink == null ? privateOutput(output) : null;
            System.loadLibrary("jimi_qwen_tts");
            synchronized (this) {
                if (job.stopped) return "已停止朗读";
                job.handle = nativeNewJob(motionActive);
                if (job.handle == 0) return "可用运行内存不足";
            }
            if (!job.id.equals(backendAnswer)) {
                backendAnswer = job.id;
                tryGpuForAnswer = backendSpeed.gpuForNextAnswer();
                cpuThreads.beginAnswer(voice, !backendSpeed.comparingCpu() && allowWiderCpu());
                if (engine != 0 && ((!gpuUnavailable && engineUsesGpu != tryGpuForAnswer)
                        || (!engineUsesGpu && engineCpuThreads != cpuThreads.threads()))) unload();
            }
            if (engine == 0) {
                String error = loadEngine(job);
                if (!error.isEmpty()) return error;
            }
            if (target != null) part = File.createTempFile("speech-", ".part", target.getParentFile());
            long previousFrames = sink == null ? 0 : sink.accepted();
            int status = generateSegment(job, text, voice, part, sink, false);
            boolean published = sink != null && sink.accepted() != previousFrames;
            boolean failedGpuSpeech = status == SpeechTextCoverage.TOO_SHORT && engineUsesGpu && !job.stopped && !published;
            if ((failedGpuSpeech || canRetryEngine(status, job.stopped, published))
                    && (engineUsesGpu || engineCpuThreads == 6 || revertCpuChoice())) {
                // Retry unpublished output once on the fallback backend.
                // nativeSpeak truncates the incomplete scratch file.
                if (engineUsesGpu) gpuUnavailable = true;
                else if (engineCpuThreads == 6) cpuThreads.widerFailed();
                unload();
                String error = loadEngine(job);
                if (!error.isEmpty()) return error;
                status = generateSegment(job, text, voice, part, sink, true);
            }
            synchronized (this) {
                if (job.stopped || status == 1) return "已停止朗读";
                if (status != 0) {
                    job.retryWav = canRetryWav(status, job.stopped, sink != null, sink == null ? 0 : sink.written());
                    return generationError(status, sink != null);
                }
                if (sink != null) return "";
                if (part.length() <= 44) return "本段语音为空，请重新朗读";
                // Android's rename(2) replaces the pre-created empty destination atomically on the same filesystem.
                if (!part.renameTo(target)) return "无法保存朗读音频";
                part = null;
            }
            return "";
        } catch (IOException e) {
            return job.stopped ? "已停止朗读" : e.getMessage() == null ? "离线朗读文件不可用" : e.getMessage();
        } catch (UnsatisfiedLinkError e) {
            return "此设备未提供 ARM64 离线朗读引擎";
        } catch (RuntimeException | OutOfMemoryError e) {
            return "离线朗读启动失败，请检查设备可用内存和存储空间";
        } finally {
            synchronized (this) {
                if (job.handle != 0) nativeFreeJob(job.handle);
                job.handle = 0;
            }
            if (part != null) part.delete();
        }
    }

    private File materialize(Job job) throws IOException {
        File dir = new File(app.getNoBackupFilesDir(), "qwen3-tts");
        if (!dir.isDirectory() && !dir.mkdirs() && !dir.isDirectory()) throw new IOException("无法创建离线模型目录");
        // JVM lock also serializes two Flutter engines; the file lock protects against another Android process.
        synchronized (MODEL_LOCK) {
            try (RandomAccessFile guard = new RandomAccessFile(new File(dir, "extract.lock"), "rw");
                 FileLock ignored = guard.getChannel().lock()) {
                File target = new File(dir, SHA + ".gguf");
                File temporary = new File(dir, "weights.partial");
                if (temporary.exists() && !temporary.delete()) throw new IOException("无法清理未完成的模型文件");
                if (target.isFile() && target.length() == MODEL_BYTES) return target;
                if (target.exists() && !target.delete()) throw new IOException("无法替换损坏的模型文件");
                if (new StatFs(dir.getPath()).getAvailableBytes() < MODEL_BYTES + 16L * 1024 * 1024)
                    throw new IOException("首次准备离线朗读需要约 742 MiB 可用存储空间");
                MessageDigest hash;
                try { hash = MessageDigest.getInstance("SHA-256"); }
                catch (java.security.NoSuchAlgorithmException e) { throw new IllegalStateException(e); }
                try {
                    try (FileOutputStream out = new FileOutputStream(temporary)) {
                        byte[] buf = new byte[256 * 1024];
                        for (int i = 0; i < 4; i++) {
                            long remaining = Math.min(CHUNK, MODEL_BYTES - i * CHUNK);
                            try (InputStream in = app.getAssets().open(SOURCE + i)) {
                                int n;
                                while ((n = in.read(buf)) != -1) {
                                    if (!nativeAwaitIdle(job.handle)) throw new IOException("已停止朗读");
                                    if (remaining < n) throw new IOException("朗读模型分片不完整");
                                    remaining -= n;
                                    out.write(buf, 0, n);
                                    hash.update(buf, 0, n);
                                }
                            }
                            if (remaining != 0) throw new IOException("朗读模型分片不完整");
                        }
                        if (!hex(hash.digest()).equals(SHA)) throw new IOException("内置朗读模型校验失败");
                        out.getFD().sync();
                    }
                    if (!temporary.renameTo(target)) throw new IOException("无法保存离线朗读模型");
                    return target;
                } finally {
                    if (temporary.exists()) temporary.delete();
                }
            }
        }
    }

    private static String hex(byte[] data) {
        StringBuilder result = new StringBuilder(data.length * 2);
        for (byte b : data) result.append("0123456789abcdef".charAt((b >> 4) & 15))
                                 .append("0123456789abcdef".charAt(b & 15));
        return result.toString();
    }

    private static byte[] utf8(String value) { return value.getBytes(StandardCharsets.UTF_8); }

    private static native long nativeLoad(byte[] path, int threads, boolean gpu);
    private static native void nativeUnload(long engine);
    private static native long nativeNewJob(boolean motion);
    private static native void nativeFreeJob(long job);
    private static native void nativeCancel(long job);
    private static native void nativeSetMotion(long job, boolean active);
    private static native void nativeRetryCpuSpeech(long job);
    private static native boolean nativeAwaitIdle(long job);
    private static native int nativeSpeak(long engine, long job, byte[] text, int voice, byte[] output, SpeechPcmOutput sink);
}
