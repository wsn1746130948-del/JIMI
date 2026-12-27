"""Run the production control logic without touching any phone or accounts."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "Java toolchain unavailable")
class RigControlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        source = (root / "android_src/dev/wired/ultra/RigControls.java").read_text(encoding="utf-8")
        source = re.sub(r"^(?:package |import (?:android|io)\.).*$", "", source, flags=re.M)
        scratch = root / "build"
        scratch.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=scratch)
        cls.addClassCleanup(temp.cleanup)
        cls.cwd = Path(temp.name)
        path = cls.cwd / "RigControls.java"
        path.write_text(source + HARNESS, encoding="utf-8")
        subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", path.name],
                       cwd=cls.cwd, check=True, timeout=30)

    def run_case(self, name):
        subprocess.run(["java", "-ea", "-cp", ".", "Check", name],
                       cwd=self.cwd, check=True, timeout=15)

    def test_torch_external_state_and_idempotence(self):
        self.run_case("torch")

    def test_camera_permission_busy_timeout_focus_and_cleanup(self):
        self.run_case("blocked")

    def test_media_only_discrete_steps_and_actual_results(self):
        self.run_case("volume")

    def test_brightness_rotation_write_grant_and_failed_writes(self):
        self.run_case("display")


HARNESS = r"""
class Check {
    static final Activity home = new Activity();
    static final RigControls controls = new RigControls(home);
    static final CameraManager camera = home.camera;

    static class Reply implements MethodChannel.Result {
        Map<?, ?> data;
        public void success(Object value) {
            assert data == null : "duplicate completion";
            data = (Map<?, ?>)value;
            assert !data.get("message").toString().isBlank();
        }
    }

    static Map<?, ?> run(String target, String op, Integer value, boolean ok) {
        Reply reply = new Reply();
        controls.run(target, op, value, reply);
        Handler.drain();
        assert reply.data != null && reply.data.get("ok").equals(ok) : op + " " + reply.data;
        return reply.data;
    }

    public static void main(String[] args) {
        switch (args[0]) {
            case "torch":
                assert run("torch", "on", null, true).get("enabled").equals(true);
                run("torch", "on", null, true);
                assert camera.changes == 1;
                camera.on = false; // switched in Quick Settings
                assert run("torch", "query", null, true).get("enabled").equals(false);
                run("torch", "toggle", null, true);
                assert camera.on;
                run("torch", "off", null, true);
                assert !camera.on && camera.changes == 3;
                assert camera.callback == null && Handler.timeout == null;
                break;
            case "blocked":
                home.permitted = false;
                run("torch", "query", null, false);
                assert home.requests == 0 && camera.callback == null;
                run("torch", "on", null, false);
                assert home.requests == 1 && camera.callback == null;
                home.permitted = true;
                camera.busy = true;
                run("torch", "on", null, false);
                camera.busy = false;
                Reply inactive = new Reply();
                controls.run("torch", "on", null, inactive);
                home.focused = false;
                Handler.drain();
                assert inactive.data.get("ok").equals(false) && camera.changes == 0;
                home.focused = true;
                camera.confirm = false;
                Reply pending = new Reply();
                controls.run("torch", "on", null, pending);
                run("torch", "toggle", null, false);
                assert pending.data == null && camera.changes == 1;
                CameraManager.TorchCallback stale = camera.callback;
                Handler.timeout.run();
                Handler.drain();
                assert camera.callback == null && pending.data.get("ok").equals(false);
                Reply closing = new Reply();
                controls.run("torch", "off", null, closing);
                stale.onTorchModeChanged("back", true);
                controls.close();
                Handler.drain();
                assert closing.data.get("ok").equals(false) && camera.changes == 1;
                assert camera.callback == null && Handler.timeout == null;
                break;
            case "volume":
                run("volume", "set", 101, false);
                run("volume", "set", null, false);
                run("volume", "down", -1, false);
                run("volume", "mute", 0, false);
                assert home.audio.writes == 0;
                assert run("volume", "set", 50, true).get("value").equals(53); // 8 / 15
                run("volume", "up", 1, true);
                assert home.audio.level == 9;
                run("volume", "down", null, true);
                run("volume", "mute", null, true);
                assert home.audio.muted;
                run("volume", "unmute", null, true);
                assert !home.audio.muted && home.audio.level == 8;
                home.audio.maxAllowed = 12;
                assert run("volume", "set", 100, false).get("value").equals(80);
                run("volume", "down", 100, true);
                assert run("volume", "query", null, true).get("value").equals(0);
                break;
            case "display":
                ContentResolver r = home.resolver;
                run("brightness", "set", 50, false);
                run("rotation", "on", null, false);
                run("brightness", "query", null, true);
                run("rotation", "query", null, true);
                run("brightness", "set", -1, false);
                run("rotation", "set", 1, false);
                assert home.launches == 2 && r.writes == 0;
                r.allow = true;
                r.failBrightness = true;
                run("brightness", "set", 50, false);
                assert r.get("mode") == 1; // even a failed level change keeps automatic mode
                r.failBrightness = false;
                assert run("brightness", "set", 50, true).get("value").equals(50);
                assert r.get("mode") == 1 && r.get("level") == 22;
                run("brightness", "up", null, true);
                assert r.get("mode") == 1 && r.get("level") > 22;
                run("brightness", "manual", null, true);
                run("brightness", "down", null, true);
                assert r.get("mode") == 0 && r.get("level") == 22;
                run("brightness", "down", 90, true);
                assert r.get("level") == 1;
                run("brightness", "up", null, true);
                assert r.get("level") > 1;
                run("brightness", "auto", null, true);
                assert r.get("mode") == 1;
                int last = 0;
                for (int i = 0; i <= 100; i++) {
                    run("brightness", "set", i, true);
                    assert r.get("mode") == 1 && r.get("level") >= last;
                    last = r.get("level");
                }
                assert last == 255;
                r.put("level", 4);
                assert run("brightness", "query", null, true).get("value").equals(19);
                run("brightness", "up", null, true);
                assert r.get("level") > 4 && r.get("mode") == 1;
                assert run("rotation", "on", null, true).get("enabled").equals(true);
                assert run("rotation", "off", null, true).get("enabled").equals(false);
                home.focused = false;
                run("brightness", "manual", null, false);
                assert r.get("mode") == 1;
                break;
            default: throw new AssertionError(args[0]);
        }
    }
}

class MethodChannel { interface Result { void success(Object value); } }
class Activity {
    boolean focused = true, permitted = true;
    int requests, launches;
    CameraManager camera = new CameraManager();
    AudioManager audio = new AudioManager();
    ContentResolver resolver = new ContentResolver();
    boolean isFinishing() { return false; }
    boolean isDestroyed() { return false; }
    boolean hasWindowFocus() { return focused; }
    int checkSelfPermission(String key) { return permitted ? 0 : -1; }
    void requestPermissions(String[] permissions, int code) { requests++; }
    <T> T getSystemService(Class<T> type) { return type.cast(type == AudioManager.class ? audio : camera); }
    String getPackageName() { return "dev.wired.jimirig"; }
    ContentResolver getContentResolver() { return resolver; }
    void startActivity(Intent intent) { launches++; }
}
class Manifest { static class permission { static String CAMERA = "camera"; } }
class PackageManager { static int PERMISSION_GRANTED = 0; }
class Intent { Intent(String action, String uri) { assert action.equals("grant") && uri.equals("package:dev.wired.jimirig"); } }
class Uri { static String parse(String uri) { return uri; } }
class ContentResolver extends HashMap<String,Integer> {
    int writes;
    boolean allow, failBrightness;
    ContentResolver() { put("mode",1); put("level",200); put("rotation",0); }
}
class Settings {
    static String ACTION_MANAGE_WRITE_SETTINGS = "grant";
    static class System {
        static String SCREEN_BRIGHTNESS_MODE="mode", SCREEN_BRIGHTNESS="level", ACCELEROMETER_ROTATION="rotation";
        static boolean canWrite(Activity a) { return a.resolver.allow; }
        static int getInt(ContentResolver r, String key, int fallback) { return r.getOrDefault(key, fallback); }
        static boolean putInt(ContentResolver r, String key, int value) {
            r.writes++;
            if (r.failBrightness && key.equals("level")) return false;
            r.put(key,value);
            return true;
        }
    }
}
class AudioManager {
    static int STREAM_MUSIC = 3, ADJUST_MUTE = -100, ADJUST_UNMUTE = 100;
    int level = 5, maxAllowed = 15, writes;
    boolean muted;
    boolean isVolumeFixed() { return false; }
    int getStreamMaxVolume(int stream) { return 15; }
    int getStreamVolume(int stream) { return muted ? 0 : level; }
    boolean isStreamMute(int stream) { return muted; }
    void adjustStreamVolume(int stream, int direction, int flags) {
        assert stream == STREAM_MUSIC;
        writes++;
        muted = direction == ADJUST_MUTE;
    }
    void setStreamVolume(int stream, int value, int flags) {
        assert stream == STREAM_MUSIC && value >= 0 && value <= 15;
        writes++;
        level = Math.min(value, maxAllowed);
    }
}
class Looper { static Looper getMainLooper(){ return new Looper(); } }
class HandlerThread {
    static int alive;
    HandlerThread(String name) {}
    void start(){ alive++; }
    Looper getLooper(){ return new Looper(); }
    void quitSafely(){ alive--; }
}
class Handler {
    static Runnable timeout;
    static java.util.Queue<Runnable> queue = new java.util.ArrayDeque<>();
    Handler(Looper looper) {}
    void post(Runnable r) { queue.add(r); }
    void postDelayed(Runnable r, long ms) { timeout = r; }
    void removeCallbacks(Runnable r) { if (r == timeout) timeout = null; }
    static void drain(){
        while (!queue.isEmpty()) queue.remove().run();
        assert HandlerThread.alive == (timeout == null ? 0 : 1);
    }
}
class CameraAccessException extends Exception {}
class CameraCharacteristics {
    static int FLASH_INFO_AVAILABLE = 1, LENS_FACING = 2, LENS_FACING_BACK = 3;
    String id;
    CameraCharacteristics(String id) { this.id = id; }
    Object get(int key) {
        if(key == FLASH_INFO_AVAILABLE) return !id.equals("noFlash");
        return id.equals("front") ? 0 : LENS_FACING_BACK;
    }
}
class CameraManager {
    static abstract class TorchCallback {
        abstract void onTorchModeChanged(String id, boolean enabled);
        abstract void onTorchModeUnavailable(String id);
    }
    TorchCallback callback;
    boolean on, busy, confirm = true;
    int changes;
    String[] getCameraIdList() throws CameraAccessException { return new String[]{"front","noFlash","back"}; }
    CameraCharacteristics getCameraCharacteristics(String id) { return new CameraCharacteristics(id); }
    void registerTorchCallback(TorchCallback cb, Handler h) {
        callback = cb;
        h.post(() -> cb.onTorchModeChanged("front", !on));
        if (busy) h.post(() -> cb.onTorchModeUnavailable("back"));
        else h.post(() -> cb.onTorchModeChanged("back", on));
    }
    void unregisterTorchCallback(TorchCallback cb) { assert cb == callback; callback = null; }
    void setTorchMode(String id, boolean state) throws CameraAccessException {
        assert id.equals("back");
        changes++;
        on = state;
        if (confirm) callback.onTorchModeChanged("back", state);
    }
}
"""
