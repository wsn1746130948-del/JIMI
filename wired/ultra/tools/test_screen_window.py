"""Test screen-picker window restore, interruption, and delayed keyboard checks."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "android_src/dev/wired/ultra/RigScreenService.java"


class WindowTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "JDK unavailable")
    def test_assistant_window_lifetime(self):
        # The real service runs with fake windows. No Android settings, real
        # clipboard, UI hierarchy, microphone, credentials or network involved.
        source = re.sub(r"(?m)^import (?:android|io.flutter)\..*;$", "", SRC.read_text(encoding="utf-8"))
        folder = ROOT / "build"
        folder.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            path = Path(tmp) / SRC.name
            path.write_text(source + ANDROID, encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-d", tmp, str(path)], check=True)
            subprocess.run(["java", "-ea", "-cp", tmp, "dev.wired.ultra.WindowProbe"], check=True)


ANDROID = r"""
class WindowProbe {
    static final RigAssistActivity host = new RigAssistActivity();
    static final RigScreenService svc = new RigScreenService();
    static final Map<String,String> ticket = Map.of("token","local","id","1");
    static Reply request(String name) {
        Reply reply = new Reply();
        RigScreenService.handle(host, name, ticket, reply);
        return reply;
    }
    static void begin() {
        Reply scan = request("screenScan");
        assert scan.calls == 0;
        Handler.run();
        assert scan.calls == 1 && Boolean.TRUE.equals(((Map<?,?>)scan.value).get("ok"));
        WindowManager.LayoutParams panel = host.window.attrs;
        assert panel.width == 1020 && panel.height == 805;
        assert panel.types == WindowInsets.Type.ime() && panel.sides == WindowInsets.Side.BOTTOM;
        assert panel.softInputMode == WindowManager.LayoutParams.SOFT_INPUT_ADJUST_NOTHING;
    }
    public static void main(String[] args) {
        svc.onServiceConnected();
        assert RigScreenService.isConnected();
        assert host.window.attrs.width == -1;
        begin();
        host.window.insets.visible = true;
        Reply pending = request("screenCheck");
        assert pending.calls == 0 && host.window.insets.hideRequested;
        Handler.run();
        assert pending.calls == 0 && RigScreenTargets.checks == 0;
        host.window.insets.visible = false;
        Handler.run();
        assert Boolean.TRUE.equals(pending.value) && RigScreenTargets.checks == 1;
        assert RigScreenTargets.clicks == 0;
        host.window.insets.visible = true;
        Reply stale = request("screenCheck");
        request("screenClear");
        assert host.window.attrs.width == -1 && svc.info.flags == 0;
        Handler.run();
        assert Boolean.FALSE.equals(stale.value) && RigScreenTargets.checks == 1;

        begin();
        Reply stuck = request("screenCheck");
        for (int i=0; i<15 && stuck.calls==0; ++i) Handler.run();
        assert Boolean.FALSE.equals(stuck.value) && host.window.attrs.width == -1;
        assert RigScreenTargets.checks == 1 && RigScreenTargets.clicks == 0;

        begin();
        Reply interrupted = request("screenCheck");
        host.focus = false;
        Handler.run();
        assert Boolean.FALSE.equals(interrupted.value) && RigScreenTargets.checks == 1;
        RigScreenService.leave(host);
        assert host.window.attrs.width == -1;
        host.focus = true;
        host.window.insets.visible = false;
        begin();
        // On a fitted Android window the keyboard no longer intersects
        // the app window. Don't check the obscured settings behind it yet.
        host.window.top = 417;
        Reply shifted = request("screenCheck");
        Handler.run();
        assert shifted.calls == 0 && RigScreenTargets.checks == 1;
        host.window.top = 1320;
        Handler.run();
        assert Boolean.TRUE.equals(shifted.value) && RigScreenTargets.checks == 2;
        request("screenClear");
        begin();
        assert Boolean.TRUE.equals(request("screenClick").value) && host.finished;
        assert RigScreenTargets.clicks == 0;
        Handler.run();
        assert RigScreenTargets.clicks == 1 && svc.info.flags == 0;
        assert Boolean.FALSE.equals(request("screenClick").value);
        svc.onUnbind(new Intent());
        assert !RigScreenService.isConnected();
    }
}
class Build { static class VERSION { static int SDK_INT=33; } }
class Intent {}
class AccessibilityEvent {}
class AccessibilityServiceInfo {
    static final int FLAG_RETRIEVE_INTERACTIVE_WINDOWS=1, FLAG_REPORT_VIEW_IDS=2;
    int flags;
}
class AccessibilityService {
    final AccessibilityServiceInfo info = new AccessibilityServiceInfo();
    protected void onServiceConnected() {}
    public void onAccessibilityEvent(AccessibilityEvent event) {}
    public void onInterrupt() {}
    public boolean onUnbind(Intent intent) { return false; }
    AccessibilityServiceInfo getServiceInfo() { return info; }
    void setServiceInfo(AccessibilityServiceInfo next) { assert next==info; }
}
class MethodChannel { interface Result { void success(Object value); } }
class Reply implements MethodChannel.Result {
    Object value;
    int calls;
    public void success(Object data) { ++calls; assert calls==1; value=data; }
}
class WindowInsets {
    static class Type { static int ime() { return 8; } }
    static class Side { static final int BOTTOM=8; }
    boolean visible, hideRequested;
    boolean isVisible(int type) { assert type==8; return visible; }
}
class WindowInsetsController {
    WindowInsets insets;
    WindowInsetsController(WindowInsets value) { insets=value; }
    void hide(int type) { assert type==8; insets.hideRequested=true; }
}
class WindowManager {
    static class LayoutParams {
        static final int FLAG_NOT_TOUCH_MODAL=32, FLAG_DIM_BEHIND=2,
              SOFT_INPUT_ADJUST_NOTHING=48, SOFT_INPUT_ADJUST_PAN=32;
        int width=-1, height=-1, flags, y, gravity, softInputMode, types, sides;
        float dimAmount;
        void copyFrom(LayoutParams a) { width=a.width; height=a.height; flags=a.flags; }
        void setFitInsetsTypes(int v) { types=v; }
        void setFitInsetsSides(int v) { sides=v; }
    }
}
class Window {
    int top=1320;
    void getLocationOnScreen(int[] result) { result[1]=top; }
    final WindowInsets insets = new WindowInsets();
    WindowManager.LayoutParams attrs = new WindowManager.LayoutParams();
    Window getDecorView(){ return this; }
    WindowInsets getRootWindowInsets(){ return insets; }
    WindowInsetsController getInsetsController(){ return new WindowInsetsController(insets); }
    WindowManager.LayoutParams getAttributes(){ return attrs; }
    void setAttributes(WindowManager.LayoutParams next){ attrs=next; }
    int getWidth(){ return 1080; }
    int getHeight(){ return 2160; }
}
class Activity {
    boolean finished, focus=true;
    final Window window=new Window();
    boolean isFinishing(){ return finished; }
    boolean isDestroyed(){ return false; }
    void finish(){ finished=true; }
    boolean hasWindowFocus(){ return focus; }
    Window getWindow(){ return window; }
    float density=2.5f, fontScale=1f;
    Activity getResources(){ return this; }
    Activity getConfiguration(){ return this; }
    Activity getDisplayMetrics(){ return this; }
}
class RigAssistActivity extends Activity {}
class RigModes { static String current(Activity a) { return "normal"; } }
class Looper { static Looper getMainLooper(){ return null; } }
class Handler {
    static Runnable next;
    Handler(Looper ignored) {}
    void postDelayed(Runnable action, long ms) {
        if (ms==90000) return;
        assert next==null;
        next=action;
    }
    void removeCallbacks(Runnable action) { if (action==next) next=null; }
    static void run(){ Runnable action=next; next=null; action.run(); }
}
class Gravity { static final int BOTTOM=80, CENTER_HORIZONTAL=1; }
class Toast {
    static final int LENGTH_SHORT=0;
    static Toast makeText(Object context, String text, int duration){ return new Toast(); }
    void show(){ throw new AssertionError(); }
}
class RigScreenTargets {
    static int checks, clicks;
    void clear() {}
    Map<String,Object> scan(AccessibilityService service) { return Map.of("ok",true); }
    boolean stillValid(AccessibilityService service, String token) {
        ++checks;
        return "local".equals(token);
    }
    boolean click(AccessibilityService service, String token, String id) {
        ++clicks;
        return "local".equals(token) && "1".equals(id);
    }
}
"""
