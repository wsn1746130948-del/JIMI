"""Exercise the production one-shot screen selector, without a phone or an account."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "android_src/dev/wired/ultra/RigScreenTargets.java"


class ScreenTargetsTests(unittest.TestCase):
    def test_only_semantic_clicks_no_raw_input_or_capture(self):
        src = SOURCE.read_text(encoding="utf-8")
        self.assertEqual(1, src.count("performAction(AccessibilityNodeInfo.ACTION_CLICK)"))
        for forbidden in ("dispatchGesture(", "takeScreenshot(", "ACTION_SET_TEXT",
                          "getContentDescription(", "getSharedPreferences(", "Log.", "Runtime.getRuntime"):
            self.assertNotIn(forbidden, src)

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "JDK unavailable")
    def test_actual_selector_with_synthetic_android_windows(self):
        # Compile the real class with local fakes for Android's final framework
        # types. Only the import headers change. Unexpected text access throws.
        src = re.sub(r"(?m)^import android\..*;\s*$", "", SOURCE.read_text(encoding="utf-8"))
        folder = ROOT / "build"
        folder.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            path = Path(tmp) / "RigScreenTargets.java"
            path.write_text(src + FAKES, encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-d", tmp, str(path)], check=True)
            subprocess.run(["java", "-ea", "-cp", tmp, "dev.wired.ultra.Probe"], check=True)


FAKES = r"""
class Build {
    static class VERSION { static final int SDK_INT = 33; }
}
class PowerManager {
    boolean on = true;
    boolean isInteractive() { return on; }
}
class KeyguardManager {
    boolean locked;
    boolean isKeyguardLocked() { return locked; }
    boolean isDeviceLocked() { return locked; }
}
class SystemClock {
    static long now;
    static long elapsedRealtime() { return now; }
}
class Looper {
    static Looper getMainLooper() { return new Looper(); }
}
class Handler {
    Handler(Looper ignored) {}
    void removeCallbacks(Runnable task) {}
    void postDelayed(Runnable task, long ms) { assert ms <= 90000; }
}
class ApplicationInfo {
    static final int FLAG_SYSTEM = 1;
    int flags = FLAG_SYSTEM;
}
class PackageManager {
    static class NameNotFoundException extends Exception {}
    final ApplicationInfo app = new ApplicationInfo();
    ApplicationInfo getApplicationInfo(String pkg, int flags) throws NameNotFoundException { return app; }
}
class Rect {
    int y;
    boolean contains(Rect row) { return row.y >= y && row.y < 1000; }
    boolean isEmpty() { return y < 0; }
    public boolean equals(Object obj) { return obj instanceof Rect && ((Rect)obj).y == y; }
    public String toString() { return "[" + y + "]"; }
}
class AccessibilityService {
    final PackageManager pm = new PackageManager();
    final KeyguardManager guard = new KeyguardManager();
    final PowerManager power = new PowerManager();
    final List<AccessibilityWindowInfo> windows = new ArrayList<>();
    <T> T getSystemService(Class<T> kind) { return kind.cast(kind == PowerManager.class ? power : guard); }
    PackageManager getPackageManager() { return pm; }
    List<AccessibilityWindowInfo> getWindows() { return windows; }
    String getPackageName() { return "dev.wired.jimirig"; }
    AccessibilityNodeInfo getRootInActiveWindow() { throw new AssertionError("unexpected prefetch"); }
    AccessibilityNodeInfo getRootInActiveWindow(int mode) { assert mode == 0; return windows.get(0).root; }
}
class AccessibilityWindowInfo {
    static final int TYPE_APPLICATION = 1;
    static final int TYPE_INPUT_METHOD = 2;
    int type = TYPE_APPLICATION;
    boolean focus = true;
    String title;
    AccessibilityNodeInfo root;
    AccessibilityWindowInfo(String pkg, String title) {
        this.title = title;
        root = new AccessibilityNodeInfo(pkg, "root", null);
    }
    int getType() { return type; }
    AccessibilityNodeInfo getRoot() { throw new AssertionError("unexpected prefetch"); }
    AccessibilityNodeInfo getRoot(int mode) { assert mode == 0; return root; }
    boolean isInPictureInPictureMode() { return false; }
    void getBoundsInScreen(Rect bounds) { bounds.y = 0; }
    boolean isFocused() { return focus; }
    boolean isActive() { return focus; }
    String getTitle() { return title; }
    int getId() { return root.window; }
}
class AccessibilityNodeInfo {
    static final int ACTION_CLICK = 16;
    final List<AccessibilityNodeInfo> children = new ArrayList<>();
    String pkg, id, label;
    int window = 4, y = 128;
    boolean clicked, clickable, hidden, editable, password, toggle, stale, selected;
    AccessibilityNodeInfo parent;
    AccessibilityNodeInfo(String pkg, String id, String label) {
        this.pkg = pkg; this.id = id; this.label = label;
    }
    AccessibilityNodeInfo add(String id, String label) {
        AccessibilityNodeInfo child = new AccessibilityNodeInfo(pkg, id, label);
        child.parent = this;
        children.add(child);
        return child;
    }
    List<AccessibilityNodeInfo> findAccessibilityNodeInfosByViewId(String key) {
        List<AccessibilityNodeInfo> matches = new ArrayList<>();
        if (key.equals(id)) matches.add(this);
        for (AccessibilityNodeInfo child : children) matches.addAll(child.findAccessibilityNodeInfosByViewId(key));
        return matches;
    }
    boolean isVisibleToUser() { return !hidden; }
    boolean isEnabled() { return true; }
    boolean isEditable() { return editable; }
    boolean isPassword() { return password; }
    boolean isClickable() { return clickable; }
    boolean isCheckable() { return toggle; }
    boolean isChecked() { return selected; }
    boolean isSelected() { return selected; }
    boolean isScrollable() { return false; }
    boolean refresh() { return !stale; }
    String getPackageName() { return pkg; }
    String getViewIdResourceName() { return id; }
    String getClassName() { return "android.widget.TextView"; }
    String getText() {
        if (label == null || editable || password || hidden) throw new AssertionError("Unexpected read: " + id);
        return label;
    }
    int getWindowId() { return window; }
    int getChildCount() { return children.size(); }
    AccessibilityNodeInfo getChild(int i) { return children.get(i); }
    AccessibilityNodeInfo getParent() { return parent; }
    void getBoundsInScreen(Rect rect) { rect.y = y; }
    boolean performAction(int action) {
        assert action == ACTION_CLICK && !clicked;
        clicked = true;
        return true;
    }
}
class Probe {
    static String pkg = "com.android.settings";
    static String ticket(RigScreenTargets t, AccessibilityService svc) {
        Map<String,Object> scan = t.scan(svc);
        assert Boolean.TRUE.equals(scan.get("ok")) : scan;
        return (String)scan.get("token");
    }
    static void closed(RigScreenTargets t, AccessibilityService svc) {
        assert Boolean.FALSE.equals(t.scan(svc).get("ok"));
    }

    public static void main(String[] args) {
        RigScreenTargets t = new RigScreenTargets();
        AccessibilityService svc = new AccessibilityService();
        AccessibilityWindowInfo assistant = new AccessibilityWindowInfo(svc.getPackageName(), "JIMI OS");
        AccessibilityWindowInfo target = new AccessibilityWindowInfo(pkg, null);
        svc.windows.add(assistant);
        svc.windows.add(target);
        target.focus = false;
        AccessibilityNodeInfo root = target.root;
        root.add(pkg + ":id/homepage_title", "设置");
        AccessibilityNodeInfo row = root.add("preference", null);
        row.clickable = true;
        AccessibilityNodeInfo label = row.add("android:id/title", "显示");
        row.add("android:id/summary", null);
        root.add("android:id/title", null).editable = true;
        root.add("android:id/title", null).password = true;
        root.add("android:id/title", null).hidden = true;
        root.add("android:id/title", "隐私").clickable = true;
        Map<String,Object> result = t.scan(svc);
        assert result.size() == 4 && "设置".equals(result.get("app"));
        List<?> items = (List<?>)result.get("items");
        assert items.size() == 1 && items.get(0).equals(Map.of("label", "显示", "id", "1"));
        String id = (String)result.get("token");
        assert t.stillValid(svc, id);
        assert !t.click(svc, id, "1"); // Foreground assistant has not closed.
        svc.windows.remove(0);
        target.focus = true;
        assert !t.click(svc, id, "1");
        assert !t.click(svc, ticket(t, svc), "01");
        assert !t.click(svc, ticket(t, svc), "2");
        assert !t.click(svc, ticket(t, svc), "1; 2");
        id = ticket(t, svc);
        row.y++;
        assert !t.stillValid(svc, id);
        row.y--;
        assert !t.click(svc, id, "1");
        id = ticket(t, svc);
        label.label = "电池";
        assert !t.click(svc, id, "1");
        id = ticket(t, svc);
        row.stale = true;
        assert !t.click(svc, id, "1");
        row.stale = false;
        id = ticket(t, svc);
        SystemClock.now += 90000;
        assert !t.click(svc, id, "1");
        id = ticket(t, svc);
        svc.guard.locked = true;
        assert !t.click(svc, id, "1");
        closed(t, svc);
        svc.guard.locked = false;
        svc.power.on = false;
        closed(t, svc);
        svc.power.on = true;
        id = ticket(t, svc);
        svc.windows.add(0, new AccessibilityWindowInfo("other.app", "设置"));
        assert !t.click(svc, id, "1");
        closed(t, svc);
        svc.windows.remove(0);
        svc.pm.app.flags = 0;
        closed(t, svc);
        svc.pm.app.flags = ApplicationInfo.FLAG_SYSTEM;
        row.toggle = true;
        closed(t, svc);
        row.toggle = false;
        AccessibilityNodeInfo toggle = row.add("android:id/switch_widget", null);
        toggle.toggle = true;
        closed(t, svc);
        row.children.remove(toggle);
        row.y = 1200;
        closed(t, svc);
        row.y = 150;
        id = ticket(t, svc);
        root.window++;
        assert !t.click(svc, id, "1");
        root.window--;
        assert !row.clicked;
        id = ticket(t, svc);
        // Dismissing the assistant can expose a new row in front of the old ID.
        AccessibilityNodeInfo revealed = root.add("android:id/title", "显示");
        revealed.y = 112;
        revealed.clickable = true;
        root.children.remove(revealed);
        root.children.add(0, revealed);
        assert t.click(svc, id, "1") && row.clicked && !label.clicked;
        assert !revealed.clicked;
        assert !t.click(svc, id, "1");

        svc.windows.clear();
        AccessibilityWindowInfo security = new AccessibilityWindowInfo(pkg, "安全");
        security.root.add("android:id/title", null);
        svc.windows.add(security);
        closed(t, svc); // Even reading text on this page would fail.
        svc.windows.clear();
        AccessibilityWindowInfo display = new AccessibilityWindowInfo(pkg, "显示");
        display.root.add("android:id/title", "屏幕超时").clickable = true;
        svc.windows.add(display);
        assert t.click(svc, ticket(t, svc), "1");
        svc.windows.clear();
        String clock = "com.android.deskclock";
        AccessibilityWindowInfo timer = new AccessibilityWindowInfo(clock, "时钟");
        svc.windows.add(timer);
        timer.root.add(clock + ":id/fab", null).clickable = true;
        AccessibilityNodeInfo tab = timer.root.add(clock + ":id/page_stopwatch", null);
        tab.clickable = true;
        tab.toggle = true;
        assert t.click(svc, ticket(t, svc), "1") && tab.clicked;
        tab.selected = true;
        closed(t, svc);
    }
}
"""
