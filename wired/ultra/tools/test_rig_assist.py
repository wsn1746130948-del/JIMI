"""Verify the real ASSIST activity's one-shot voice gate with offline Android stubs."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
NAME = "{http://schemas.android.com/apk/res/android}"


class RigAssistTests(unittest.TestCase):
    def test_only_protected_system_entry_handles_assist(self):
        xml = ET.parse(ROOT / "host/manifest.xml")
        matches = [(activity, filt) for activity in xml.find("application")
                   for filt in activity.findall("intent-filter")
                   if any(a.get(NAME + "name") == "android.intent.action.ASSIST"
                          for a in filt.findall("action"))]
        self.assertEqual(len(matches), 1)
        activity, filt = matches[0]
        self.assertEqual(activity.get(NAME + "name"), "dev.wired.ultra.RigAssistActivity")
        self.assertEqual(activity.get(NAME + "exported"), "true")
        self.assertEqual(activity.get(NAME + "permission"), "android.permission.STATUS_BAR_SERVICE")
        self.assertIn("android.intent.category.DEFAULT",
                      {c.get(NAME + "name") for c in filt.findall("category")})

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "Java toolchain unavailable")
    def test_power_invocations(self):
        source = (ROOT / "android_src/dev/wired/ultra/RigAssistActivity.java").read_text(encoding="utf-8")
        source = re.sub(r"^(?:package |import (?:android|io)\.).*$", "", source, flags=re.M)
        scratch = ROOT / "build"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as cwd:
            path = Path(cwd) / "RigAssistActivity.java"
            path.write_text(source + HARNESS, encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", path.name],
                           cwd=cwd, check=True, timeout=30)
            for case in ("fresh", "focus", "background", "stale", "locked", "access"):
                with self.subTest(case=case):
                    subprocess.run(["java", "-ea", "-cp", ".", "Check", case],
                                   cwd=cwd, check=True, timeout=15)


HARNESS = r"""
class Check {
    static RigAssistActivity activity = new RigAssistActivity();
    static Reply consume() {
        Reply r = new Reply();
        activity.consumeAssist(r);
        return r;
    }
    static void start(boolean restored, boolean focus) {
        activity.onCreate(restored ? new Bundle() : null);
        activity.onResume();
        activity.onWindowFocusChanged(focus);
    }
    static void reject(Intent intent) {
        activity.onNewIntent(intent);
        assert consume().value == false;
    }
    public static void main(String[] args) {
        RigAssistActivity a = activity;
        switch (args[0]) {
            case "fresh":
                start(false, true);
                assert consume().value;
                assert !consume().value;
                a.onPause();
                a.onResume();
                assert !consume().value;
                a.onNewIntent(new Intent());
                assert consume().value;
                assert !consume().value;
                break;
            case "focus":
                a.onCreate(null);
                Reply r = consume();
                assert r.value == null && !consume().value;
                a.onResume();
                assert r.value == null;
                a.onWindowFocusChanged(true);
                assert r.value && Handler.timer == null;
                a.onWindowFocusChanged(false);
                a.onNewIntent(new Intent());
                r = consume();
                assert r.value == null;
                a.onNewIntent(new Intent());
                assert !r.value;
                Reply next = consume();
                a.onWindowFocusChanged(true);
                assert next.value;
                a.onWindowFocusChanged(false);
                a.onNewIntent(new Intent());
                r = consume();
                Handler.timer.run();
                a.onWindowFocusChanged(true);
                assert !r.value && !consume().value;
                break;
            case "background":
                start(false, false);
                Reply pending = consume();
                a.onPause();
                assert !pending.value && Handler.timer == null;
                a.onWindowFocusChanged(true);
                a.onResume();
                assert !consume().value;
                a.onWindowFocusChanged(false);
                a.onNewIntent(new Intent());
                pending = consume();
                a.onDestroy();
                assert !pending.value;
                break;
            case "stale":
                start(true, true);
                assert !consume().value;
                Intent bad = new Intent();
                bad.action = "android.intent.action.MAIN"; reject(bad);
                bad = new Intent(); bad.type = 5; reject(bad);
                bad = new Intent(); bad.flags = Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY; reject(bad);
                bad = new Intent(); bad.when -= 4001; reject(bad);
                bad.when = SystemClock.now + 1; reject(bad);
                a.onWindowFocusChanged(false);
                a.onNewIntent(new Intent());
                Reply late = consume();
                SystemClock.now += 4001;
                a.onWindowFocusChanged(true);
                assert !late.value;
                break;
            case "locked":
                start(false, false);
                Reply waiting = consume();
                a.lock.device = true;
                a.onWindowFocusChanged(true);
                assert !waiting.value;
                a.onPause();
                a.lock.device = false;
                a.lock.screen = true;
                a.onNewIntent(new Intent());
                a.onResume();
                assert a.isFinishing() && !consume().value;
                break;
            case "access":
                start(false, true);
                a.granted = false;
                assert !consume().value;
                a.granted = true;
                assert !consume().value;
                a.roles.held = false; reject(new Intent());
                a.roles.held = true;
                a.roles.available = false; reject(new Intent());
                a.roles.available = true;
                Build.VERSION.SDK_INT = 28;
                reject(new Intent());
                break;
            default: throw new AssertionError(args[0]);
        }
        assert Handler.timer == null;
    }
}

class WindowManager { static class LayoutParams { static final int FLAG_DIM_BEHIND = 2; } }
class Window {
    void addFlags(int flags) { assert flags == WindowManager.LayoutParams.FLAG_DIM_BEHIND; }
    void setDimAmount(float amount) { assert amount > 0f && amount < 1f; }
}
class RigHomeActivity {
    final Window window = new Window();
    Window getWindow() { return window; }
    boolean granted = true, focus, finishing, destroyed;
    Intent intent = new Intent();
    KeyguardManager lock = new KeyguardManager();
    RoleManager roles = new RoleManager();
    <T> T getSystemService(Class<T> type) { return type.cast(type == RoleManager.class ? roles : lock); }
    int checkSelfPermission(String name) { return granted && "record".equals(name) ? 0 : -1; }
    Intent getIntent() { return intent; }
    void onCreate(Bundle state) { intent = null; } // Parent strips external extras.
    void onNewIntent(Intent next) {}
    void onWindowFocusChanged(boolean value) { focus = value; }
    boolean hasWindowFocus() { return focus; }
    void onPause() {}
    void onResume() {}
    void onDestroy() { destroyed = true; }
    boolean isDestroyed() { return destroyed; }
    boolean isFinishing() { return finishing; }
    void finish() { finishing = true; }
    boolean popSystemNavigator() { return false; }
    BackgroundMode getBackgroundMode() { return null; }
    List<String> getDartEntrypointArgs() { return List.of(); }
}
class Intent {
    static final String ACTION_ASSIST = "android.intent.action.ASSIST";
    static final int FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY = 0x100000;
    int flags, type = 6;
    String action = ACTION_ASSIST;
    long when = ++SystemClock.now;
    String getAction() { return action; }
    int getFlags() { return flags; }
    int getIntExtra(String k, int d) { return "invocation_type".equals(k) ? type : d; }
    long getLongExtra(String k, long d) { return "invocation_time_ms".equals(k) ? when : d; }
}
class MethodChannel { interface Result { void success(Object value); } }
class Reply implements MethodChannel.Result {
    Boolean value;
    public void success(Object v) {
        assert value == null && v instanceof Boolean;
        value = (Boolean)v;
    }
}
class Handler {
    static Runnable timer;
    Handler(Looper l) {}
    void postDelayed(Runnable r, long delay) { assert timer == null && delay > 0; timer = r; }
    void removeCallbacks(Runnable r) { if (timer == r) timer = null; }
}
class KeyguardManager {
    boolean device, screen;
    boolean isDeviceLocked() { return device; }
    boolean isKeyguardLocked() { return screen; }
}
class RoleManager {
    static final String ROLE_ASSISTANT = "assistant";
    boolean held = true, available = true;
    boolean isRoleAvailable(String role) { return available && ROLE_ASSISTANT.equals(role); }
    boolean isRoleHeld(String role) { return held && ROLE_ASSISTANT.equals(role); }
}
enum BackgroundMode { transparent }
class Build { static class VERSION { static int SDK_INT = 33; } }
class Bundle {}
class Looper { static Looper getMainLooper() { return null; } }
class SystemClock { static long now = 10000; static long elapsedRealtime() { return now; } }
class Manifest { static class permission { static final String RECORD_AUDIO = "record"; } }
class PackageManager { static final int PERMISSION_GRANTED = 0; }
"""
