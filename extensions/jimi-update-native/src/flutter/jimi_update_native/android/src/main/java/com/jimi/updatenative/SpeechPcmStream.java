package com.jimi.updatenative;

import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioTrack;
import android.os.Build;
import android.os.SystemClock;
import androidx.annotation.Keep;
import java.util.ArrayList;
import java.util.function.IntUnaryOperator;
import java.util.function.ToIntFunction;

interface SpeechPcmOutput {
    @Keep boolean writePcm(short[] samples);
}

/** One AudioTrack per answer. A slow producer prepares whole phrases ahead of its independent audio feeder. */
final class SpeechPcmStream implements SpeechPcmOutput {
    interface Sink {
        int write(short[] samples, int offset, int length);
        void play();
        void pause();
        long head();
        int threshold();
        void close();
    }

    interface Factory { Sink open(); }
    interface PhraseGenerator {
        int generate(SpeechPcmOutput output, boolean retry);
    }

    private static final class DeviceSink implements Sink {
        private static final int RATE = 24000;
        private final AudioTrack track;
        private int threshold, observedUnderruns;
        private boolean monitorUnderruns = Build.VERSION.SDK_INT >= 31;

        DeviceSink() {
            int min = AudioTrack.getMinBufferSize(RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT);
            int capacity = Math.max(min, Build.VERSION.SDK_INT >= 31 ? RATE * 4 : RATE / 2);
            track = new AudioTrack.Builder()
                .setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                .setAudioFormat(new AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(RATE).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
                .setTransferMode(AudioTrack.MODE_STREAM).setBufferSizeInBytes(capacity).build();
            try {
                threshold = track.getBufferSizeInFrames();
                if (Build.VERSION.SDK_INT >= 31) {
                    threshold = configuredThreshold(track::setStartThresholdInFrames,
                        recoveryFrames(0, threshold), threshold);
                }
            } catch (RuntimeException error) {
                track.release();
                throw error;
            }
        }
        public int write(short[] samples, int offset, int length) {
            if (monitorUnderruns && Build.VERSION.SDK_INT >= 31 && threshold < RATE) {
                try {
                    int count = track.getUnderrunCount();
                    if (count > observedUnderruns) {
                        observedUnderruns = count;
                        int target = recoveryFrames(count, track.getBufferSizeInFrames());
                        if (target > threshold) {
                            threshold = configuredThreshold(track::setStartThresholdInFrames, target, threshold);
                        }
                    }
                } catch (RuntimeException unsupportedCounter) {
                    monitorUnderruns = false;
                }
            }
            return track.write(samples, offset, length, AudioTrack.WRITE_NON_BLOCKING);
        }
        public void play() { track.play(); }
        public void pause() { track.pause(); }
        public long head() { return Integer.toUnsignedLong(track.getPlaybackHeadPosition()); }
        public int threshold() { return threshold; }
        public void close() {
            try { track.pause(); track.flush(); } finally { track.release(); }
        }
    }

    // Buffer tuning is optional. Some output routes reject changing their start
    // threshold while still accepting PCM with their existing buffer size.
    static int configuredThreshold(IntUnaryOperator configure, int requested, int current) {
        try {
            int applied = configure.applyAsInt(requested);
            return applied > 0 ? applied : current;
        } catch (RuntimeException unsupportedThreshold) {
            return current;
        }
    }

    // Only a real device underrun increases the next restart's playable buffer.
    static int recoveryFrames(int underruns, int capacity) {
        // Qwen's first decoder callback is one 80 ms codec frame (1920 samples).
        // Asking the track for more would force it to wait for another inference block.
        int ms = underruns <= 0 ? 80 : underruns == 1 ? 300 : underruns == 2 ? 600 : 1000;
        return Math.min(ms * 24, capacity);
    }

    private final Factory factory;
    private Sink sink;
    private boolean closed, paused, started, finished;
    private long written, accepted, waitMillis;
    private Probe nextPhrase;
    private boolean feeding, outputFailed;
    private short[] padding;
    private int padded;

    SpeechPcmStream() { this(DeviceSink::new); }
    SpeechPcmStream(Factory factory) { this.factory = factory; }

    // A new Vulkan engine may emit a PCM block before a later decoder step fails.
    // JNI reuses its short[], so retain a copy of each block until the whole probe succeeds.
    private static final class Probe implements SpeechPcmOutput {
        private static final int MAX_FRAMES = 45 * 24000; // nativeSpeak's per-segment limit
        private static final int START_CHECK = 4 * 24000;
        final ArrayList<short[]> blocks = new ArrayList<>();
        int frames;
        boolean overflow, silentStart;

        @Keep public boolean writePcm(short[] samples) {
            if (samples.length > MAX_FRAMES - frames) { overflow = true; return false; }
            if (samples.length > 0) {
                blocks.add(samples.clone());
                frames += samples.length;
                // Some GPU decoders produce tens of seconds of near-zero noise.
                // Check once when the first four *generated* seconds are available.
                if (frames >= START_CHECK && frames - samples.length < START_CHECK
                        && !SpeechTextCoverage.covers(blocks, frames, 0)) {
                    silentStart = true;
                    return false;
                }
            }
            return true;
        }
    }

    int verifyBeforePlayback(ToIntFunction<SpeechPcmOutput> generate) {
        return verifyBeforePlayback(0, true, (out, retry) -> generate.applyAsInt(out));
    }

    int verifyBeforePlayback(int minimumActiveFrames, boolean retryHere, PhraseGenerator generate) {
        Probe probe;
        for (int attempt = 0; ; attempt++) {
            synchronized (this) {
                if (closed || finished || outputFailed) return -7;
            }
            probe = new Probe();
            int status = generate.generate(probe, attempt > 0);
            if (probe.overflow) return -11;
            // JNI maps a deliberately declined block to -7 (sink IO). No
            // AudioTrack was opened, so this is a decoder failure, not lost IO.
            if (status != 0 && !(probe.silentStart && status == -7)) return status;
            if (probe.frames == 0) return -10;
            if (!probe.silentStart && SpeechTextCoverage.covers(probe.blocks, probe.frames, minimumActiveFrames)) break;
            // The model signalled normal EOS but only made a syllable for a long
            // sentence. No samples are published yet; retry once with a fresh draw.
            if (!retryHere || attempt == 1) return SpeechTextCoverage.TOO_SHORT;
        }
        synchronized (this) {
            // One phrase may be handed to the track and one may wait here. Backpressure
            // on subsequent phrases prevents long answers or a pause from filling memory.
            while (nextPhrase != null && !closed && !outputFailed) if (!waitForOutput()) return -7;
            if (closed || finished || outputFailed) return -7;
            nextPhrase = probe;
            accepted += probe.frames;
            if (!feeding) {
                feeding = true;
                Thread feeder = new Thread(this::feedPhrases, "jimi-speech-playback");
                feeder.setDaemon(true);
                feeder.start();
            }
            // Report a broken first output route to the existing same-voice WAV fallback.
            // The next model segment can start as soon as the first block reaches the track.
            while (!started && !closed && !outputFailed) if (!waitForOutput()) return -7;
            return closed || outputFailed ? -7 : 0;
        }
    }

    private void feedPhrases() {
        boolean failed = false;
        try {
            while (true) {
                Probe current;
                synchronized (this) {
                    current = nextPhrase;
                    if (closed || current == null) {
                        feeding = false;
                        notifyAll();
                        return;
                    }
                    nextPhrase = null;
                    notifyAll();
                }
                for (short[] block : current.blocks) {
                    if (!writeDevice(block, false)) { failed = true; return; }
                }
            }
        } catch (RuntimeException | OutOfMemoryError unavailable) {
            failed = true;
        } finally {
            if (failed) synchronized (this) {
                outputFailed = !closed;
                nextPhrase = null;
                feeding = false;
                notifyAll();
            }
        }
    }

    // Only producer waits are subtracted from measured inference time. The audio
    // feeder's waits run concurrently with inference and must never be subtracted.
    private boolean waitForOutput() {
        long before = SystemClock.elapsedRealtime();
        try { wait(); return true; }
        catch (InterruptedException e) { Thread.currentThread().interrupt(); return false; }
        finally { waitMillis += SystemClock.elapsedRealtime() - before; }
    }

    @Keep // JNI receives the current worker's short array synchronously.
    public boolean writePcm(short[] samples) {
        synchronized (this) {
            while (feeding && !closed && !outputFailed) if (!waitForOutput()) return false;
            if (closed || finished || outputFailed) return false;
        }
        return writeDevice(samples, true);
    }

    private boolean writeDevice(short[] samples, boolean direct) {
        if (samples.length == 0) return true;
        boolean mustOpen;
        synchronized (this) {
            if (closed) return false;
            mustOpen = sink == null;
        }
        if (mustOpen) {
            Sink opened = factory.open();
            synchronized (this) {
                if (closed) { opened.close(); return false; }
                sink = opened;
            }
        }
        synchronized (this) {
            if (closed) return false;
            int offset = 0;
            long stalledSince = -1;
            while (offset < samples.length && !closed) {
                int n = paused ? 0 : sink.write(samples, offset, samples.length - offset);
                if (n < 0) return false;
                if (n > 0) {
                    offset += n;
                    written += n;
                    if (direct) accepted += n;
                    if (!started) { sink.play(); started = true; notifyAll(); }
                    stalledSince = -1;
                } else {
                    long before = SystemClock.elapsedRealtime();
                    if (paused) stalledSince = -1;
                    else if (stalledSince < 0) stalledSince = before;
                    else if (before - stalledSince >= 5000) return false;
                    try { wait(paused ? 250 : 12); }
                    catch (InterruptedException e) { Thread.currentThread().interrupt(); return false; }
                    if (direct) waitMillis += SystemClock.elapsedRealtime() - before;
                }
            }
            return !closed;
        }
    }

    synchronized void pause(boolean value) {
        if (closed || value == paused) return;
        paused = value;
        if (started) {
            if (value) sink.pause(); else sink.play();
        }
        notifyAll();
    }
    synchronized void finish() { finished = true; }
    synchronized boolean completed() {
        if (!finished || closed || feeding) return false;
        if (!started) return true;
        if (sink.head() >= written) return true;
        // After an underrun Android may wait for more data than the last spoken
        // syllable. Pad only the drain, and test completion against real PCM.
        if (!paused) {
            int threshold = Math.max(0, sink.threshold());
            if (padding == null || padding.length < threshold) padding = new short[threshold];
            if (padded < padding.length) {
                int n = sink.write(padding, padded, padding.length - padded);
                if (n < 0) throw new IllegalStateException("audio device unavailable");
                padded += n;
            }
        }
        return false;
    }
    synchronized boolean started() { return started; }
    synchronized boolean paused() { return paused; }
    synchronized boolean finished() { return finished; }
    synchronized long written() { return written; }
    synchronized long accepted() { return accepted; }
    synchronized boolean outputFailed() { return outputFailed; }
    synchronized long remainingMillis() {
        if (closed) return 0;
        long played = started ? sink.head() : 0;
        return (Math.max(0L, accepted - played) + 23) / 24;
    }
    synchronized long waitMillis() { return waitMillis; }
    synchronized void close() {
        if (closed) return;
        closed = true;
        nextPhrase = null;
        notifyAll();
        if (sink != null) {
            try { sink.close(); } catch (RuntimeException ignored) { /* Audio device already gone. */ }
            sink = null;
        }
        padding = null;
    }
}
