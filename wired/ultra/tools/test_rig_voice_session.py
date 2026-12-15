"""Exercise RigVoice's real capture worker and gate with synthetic PCM and queued UI callbacks."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "Java toolchain unavailable")
class VoiceSessionTests(unittest.TestCase):
    def test_recording_lifecycle(self):
        root = Path(__file__).resolve().parents[1]
        src = root / "android_src/dev/wired/ultra"
        source = (src / "RigVoice.java").read_text(encoding="utf-8")
        source = re.sub(r"^import (?:android|io\.flutter)\..*$", "", source, flags=re.M)
        scratch = root / "build"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as cwd:
            path = Path(cwd) / "RigVoice.java"
            path.write_text(source + HARNESS, encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", "-d", ".",
                            path.name, str(src / "RigSpeechGate.java")],
                           cwd=cwd, check=True, timeout=30)
            for case in ("silence", "speech", "late", "manual", "cancel"):
                with self.subTest(case=case):
                    subprocess.run(["java", "-ea", "-cp", ".", "dev.wired.ultra.Check", case],
                                   cwd=cwd, check=True, timeout=10)


HARNESS = r"""
class Check {
    static final RigVoice voice = new RigVoice(new Activity(), new FlutterEngine());
    static class Reply implements MethodChannel.Result {
        boolean called;
        Object value;
        public void success(Object value) {
            assert !called : "duplicate callback";
            called = true;
            this.value = value;
        }
        public void error(String code, String message, Object details) { success(code); }
        public void notImplemented() { throw new AssertionError(); }
        void expect(Object expected) {
            assert called && java.util.Objects.equals(value, expected) : "unexpected reply " + value;
        }
    }
    static void start(int speechMs) {
        AudioRecord.toneMs = speechMs;
        Reply started = new Reply();
        voice.start(started);
        Handler.next().run();
        started.expect(true);
    }
    static Reply subscribe() {
        Reply endpoint = new Reply();
        voice.awaitEndpoint(endpoint);
        return endpoint;
    }
    static void silence(int releases) {
        Reply endpoint = subscribe();
        subscribe().expect(null); // one pending waiter per recording
        assert !endpoint.called;
        Handler.next().run();
        endpoint.expect(false);
        assert AudioRecord.released == releases && AudioRecord.msRead == 4500;
        assert Activity.modelRequests == 0;
        subscribe().expect(null);
    }
    public static void main(String[] args) {
        try {
            switch (args[0]) {
                case "silence":
                    start(0);
                    silence(1);
                    break;
                case "speech":
                    start(400);
                    Reply spoken = subscribe();
                    assert !spoken.called;
                    Handler.next().run();
                    spoken.expect(true);
                    assert AudioRecord.released == 1 && AudioRecord.msRead == 1300;
                    subscribe().expect(null);
                    break;
                case "late":
                    start(400);
                    Handler.next().run(); // capture completes before Flutter subscribes
                    assert AudioRecord.released == 1 && AudioRecord.msRead == 1300;
                    subscribe().expect(true);
                    subscribe().expect(null);
                    break;
                case "manual":
                    start(400);
                    Reply endpoint = subscribe(), stop = new Reply();
                    Runnable late = Handler.next(); // manual stop wins the queued endpoint
                    voice.stop(stop);
                    endpoint.expect(null);
                    late.run();
                    Handler.next().run();
                    stop.expect("voice_model");
                    assert Activity.modelRequests == 1 && AudioRecord.released == 1;
                    break;
                case "cancel":
                    start(-1); // keep the input open until cancelled
                    Reply pending = subscribe();
                    voice.cancel();
                    pending.expect("voice_cancelled");
                    Runnable stale = Handler.next();
                    start(0);
                    stale.run(); // must not complete the replacement recording
                    silence(2);
                    break;
                default: throw new AssertionError(args[0]);
            }
        } finally { voice.close(); }
    }
}

// Run each posted main-thread callback explicitly, without simulating wall-clock deadlines.
class Handler {
    static final java.util.concurrent.BlockingQueue<Runnable> queue =
            new java.util.concurrent.LinkedBlockingQueue<>();
    Handler(Looper unused) {}
    void post(Runnable task) { queue.add(task); }
    void postDelayed(Runnable task, long delay) {}
    void removeCallbacksAndMessages(Object token) {}
    static Runnable next() {
        try { return java.util.Objects.requireNonNull(queue.poll(3, java.util.concurrent.TimeUnit.SECONDS)); }
        catch (InterruptedException e) { throw new AssertionError(e); }
    }
}
class AudioRecord {
    static final int RECORDSTATE_RECORDING = 3, READ_NON_BLOCKING = 1;
    static int toneMs, released, msRead;
    boolean stopped;
    AudioRecord(int source, int rate, int channels, int format, int size) { assert rate == 16000; }
    static int getMinBufferSize(int rate, int channels, int format) { return 3200; }
    void startRecording() {}
    int getRecordingState() { return RECORDSTATE_RECORDING; }
    synchronized int read(byte[] bytes, int offset, int count, int mode) {
        if (toneMs < 0) {
            try { while (!stopped) wait(); } catch (InterruptedException e) { throw new AssertionError(e); }
            return -1;
        }
        for (int i = offset; i < offset + count && i < toneMs * 32; i += 2) {
            int x = (int) (1800 * Math.sin(Math.PI * 200 * i / 16000));
            bytes[i] = (byte) x;
            bytes[i + 1] = (byte) (x >> 8);
        }
        msRead = (offset + count) / 32;
        return count;
    }
    synchronized void stop() { assert !stopped; stopped = true; notifyAll(); }
    void release() { assert stopped; released++; }
}
class Activity {
    static int modelRequests;
    boolean isFinishing() { return false; }
    boolean isDestroyed() { return false; }
    boolean hasWindowFocus() { return true; }
    KeyguardManager getSystemService(Class<?> type) { return new KeyguardManager(); }
    int checkSelfPermission(String permission) { return 0; }
    void requestPermissions(String[] permissions, int id) { throw new AssertionError(); }
    File getCacheDir() { modelRequests++; throw new IllegalStateException("no offline model"); }
    Activity getAssets() { throw new AssertionError(); }
    InputStream open(String name) { throw new AssertionError(); }
}
class KeyguardManager {
    boolean isDeviceLocked() { return false; }
    boolean isKeyguardLocked() { return false; }
}
class MethodChannel {
    interface Result {
        void success(Object value);
        void error(String code, String message, Object details);
        void notImplemented();
    }
    MethodChannel(Object engine, String name) {}
    void invokeMethod(String name, Object args, Result result) { throw new AssertionError(); }
}
class FlutterEngine {
    FlutterEngine getDartExecutor() { return this; }
    Object getBinaryMessenger() { return this; }
}
class SystemClock { static long elapsedRealtime() { return 0; } static void sleep(int ms) {} }
class Looper { static Looper getMainLooper() { return null; } }
class Manifest { static class permission { static final String RECORD_AUDIO = "audio"; } }
class PackageManager { static final int PERMISSION_GRANTED = 0; }
class AudioFormat { static final int CHANNEL_IN_MONO = 16, ENCODING_PCM_16BIT = 2; }
class MediaRecorder { static class AudioSource { static final int VOICE_RECOGNITION = 6; } }
"""
