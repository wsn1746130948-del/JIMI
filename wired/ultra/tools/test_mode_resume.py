"""Exercise the real profile selection gate without binding the guard service."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ModeResume(unittest.TestCase):
    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "JDK unavailable")
    def test_only_an_already_running_lease_is_reused(self):
        src = (ROOT / "android_src/dev/wired/ultra/RigModes.java").read_text(encoding="utf-8")
        gate = re.search(r"(?ms)^    static boolean select\(.*?^    }", src).group()
        levels = re.search(r"(?m)^    .*String\[\] LEVELS = .*;", src).group()
        scratch = ROOT / "build"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            code = PROBE.replace("// LEVELS", levels).replace("// SELECT", gate)
            (Path(folder) / "RigModes.java").write_text(code, encoding="utf-8")
            subprocess.run(["javac", "-proc:none", "-encoding", "UTF-8", "RigModes.java"],
                           cwd=folder, check=True, timeout=30)
            subprocess.run(["java", "-ea", "-cp", ".", "RigModes"],
                           cwd=folder, check=True, timeout=15)


PROBE = """
class Activity {}
class RigModes {
    // LEVELS
    static Activity owner = new Activity();
    static RigModes link;
    static String mode, status;
    static int sent;
    int requested;
    RigModes(Activity a) {}
    void request(int i) { assert sent == -1; sent = i; }
    static void display(Activity a, String level, String state) { mode = level; status = state; }
    // SELECT

    static void check(Activity caller, int active, String state, String choice, boolean ok, int expected) {
        mode = "save"; status = state; sent = -1;
        link = active < 0 ? null : new RigModes(owner);
        if (link != null) link.requested = active;
        assert select(caller, choice) == ok;
        assert sent == expected : state + " / " + choice + " sent=" + sent;
    }
    public static void main(String[] args) {
        check(owner, 2, "running", "save", true, -1);
        check(owner, 2, "running", "performance", true, 3);
        check(owner, 3, "running", "save", true, 2);
        check(owner, 3, "running", "performance", true, 3);
        check(owner, 2, "pending", "save", true, 2);
        check(owner, -1, "local", "save", true, 2);
        check(owner, -1, "restore", "normal", true, 0);
        check(owner, 2, "running", "normal", true, 0);
        check(new Activity(), 2, "running", "save", false, -1);
        check(owner, 2, "running", "unknown", false, -1);
    }
}
"""
