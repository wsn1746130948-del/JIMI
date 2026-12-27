"""Run the two Android edge callbacks with plain local test events."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
JAVA = ROOT / "android_src/dev/wired/ultra"


def method(file, signature):
    source = (JAVA / file).read_text(encoding="utf-8")
    start = source.index("    " + signature)
    end = source.index("\n    }", start) + 6
    return source[start:end]


class HomeEdgeTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "JDK unavailable")
    def test_early_hint_only_on_focused_home_and_pointer_still_delivered(self):
        edge = method("RigNavigation.java", "boolean startsAtHomeEdge(")
        dispatch = method("RigHomeActivity.java", "@Override public boolean dispatchTouchEvent(")
        folder = ROOT / "build"
        folder.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            path = Path(tmp) / "EdgeProbe.java"
            path.write_text(HARNESS.replace("/* edge */", edge).replace("/* dispatch */", dispatch),
                            encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", path.name],
                           cwd=tmp, check=True, timeout=30)
            subprocess.run(["java", "-ea", "-cp", tmp, "EdgeProbe"],
                           cwd=tmp, check=True, timeout=30)


HARNESS = r"""
class MotionEvent {
    static final int ACTION_DOWN = 0;
    final int action;
    final float y;
    MotionEvent(int action, float y) { this.action = action; this.y = y; }
    int getActionMasked() { return action; }
    float getY() { return y; }
}
class Parent {
    int forwards;
    MotionEvent last;
    public boolean dispatchTouchEvent(MotionEvent e) {
        forwards++;
        last = e;
        return e.action == 0;
    }
}
class EdgeProbe extends Parent {
    final EdgeProbe content = this, window = this;
    EdgeProbe navigation = this, channel = this;
    int homeEdge = 60, height = 2160, count, before;
    boolean anchorHome = true, focused = true, keyboard;
    EdgeProbe getDecorView() { return this; }
    int getHeight() { return height; }
    boolean hasWindowFocus() { return focused; }
    void invokeMethod(String name, Object payload) {
        assert name.equals("homeEdge") && payload == null && forwards == before;
        count++;
    }
    /* edge */
    /* dispatch */
    void check(int action, float y, int wanted) {
        before = forwards;
        int prior = count;
        MotionEvent event = new MotionEvent(action, y);
        boolean handled = dispatchTouchEvent(event);
        assert count - prior == wanted && last == event;
        assert handled == (action == 0) && forwards == before + 1;
    }
    public static void main(String[] args) {
        EdgeProbe p = new EdgeProbe();
        p.check(0, 2100, 1);
        p.check(0, 2159, 1);
        p.check(1, 2159, 0);
        p.check(2, 2159, 0);
        p.check(0, 2099, 0);
        p.check(0, 2160, 0);
        p.keyboard = true; p.check(0, 2159, 0);
        p.keyboard = false; p.focused = false; p.check(0, 2159, 0);
        p.focused = true; p.anchorHome = false; p.check(0, 2159, 0);
        p.anchorHome = true; p.homeEdge = 0; p.check(0, 2159, 0);
        p.homeEdge = 60; p.height = 0; p.check(0, 0, 0);
        p.height = 2160; p.channel = null; p.check(0, 2159, 0);
        p.channel = p; p.navigation = null; p.check(0, 2159, 0);
    }
}
"""
