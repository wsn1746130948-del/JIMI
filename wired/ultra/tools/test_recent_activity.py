"""Local-only tests. Synthetic task records, no phone or privilege required."""

import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "privacy"
JAVA = GUARD / "src/dev/wired/guard"
SOURCE = (JAVA / "RecentActivity.java").read_text(encoding="utf-8")
CATALOG = (JAVA / "TaskCatalog.java").read_text(encoding="utf-8")
ANDROID = "{http://schemas.android.com/apk/res/android}"


def program(name):
    return shutil.which(name) or shutil.which(name, path="C:/Program Files/Git/usr/bin")


class RecentTest(unittest.TestCase):
    def test_offline_signature_foreground_and_no_process_control(self):
        app = ET.parse(GUARD / "AndroidManifest.xml")
        permissions = {item.get(ANDROID + "name") for item in app.findall("uses-permission")}
        self.assertIn("android.permission.REORDER_TASKS", permissions)
        self.assertNotIn("android.permission.INTERNET", permissions)
        signature = next(p for p in app.findall("permission")
                         if p.get(ANDROID + "name") == "dev.wired.guard.permission.PROFILE")
        self.assertEqual(signature.get(ANDROID + "protectionLevel"), "signature")
        entry = next(a for a in app.findall("application/activity")
                     if a.get(ANDROID + "name") == ".RecentActivity")
        for key, value in {"permission": "dev.wired.guard.permission.PROFILE",
                           "taskAffinity": "", "launchMode": "singleTask",
                           "excludeFromRecents": "true", "exported": "true"}.items():
            self.assertEqual(entry.get(ANDROID + key), value)
        self.assertFalse(entry.findall("intent-filter"))
        self.assertNotRegex(SOURCE + CATALOG,
                            r"getIntent\(|get\w*Extra\w*\(|startActivity\(|sendBroadcast\(|"
                            r"android\.util\.Log|System\.(out|err)|getSharedPreferences|"
                            r"FileOutput|takeScreenshot|TaskSnapshot|removeTask\(|"
                            r"killBackground|killProcess|forceStop|am start|Runtime\.getRuntime")
        self.assertEqual((SOURCE + CATALOG).count("new ProcessBuilder("), 1)
        self.assertIn('new ProcessBuilder("su", "-c", COMMAND)', CATALOG)
        self.assertEqual(SOURCE.count(".moveTaskToFront(task.taskId, 0)"), 1)
        for requirement in ("FLAG_SECURE", "setHideOverlayWindows(true)", "FLAG_WINDOW_IS_OBSCURED",
                            "FLAG_WINDOW_IS_PARTIALLY_OBSCURED", "isKeyguardLocked()", "isDeviceLocked()",
                            "ticket == generation && resumed && focused", "isInteractive()",
                            "selected.sameTask(task)", "task.uid == app.uid", "task.pkg.equals(app.packageName)",
                            "FLAG_SUSPENDED", "android.os.Process.myUid() >= 100000", "pending.cancel(true)"):
            self.assertIn(requirement, SOURCE)

    @unittest.skipUnless(program("grep") and program("sed"), "grep and sed unavailable")
    def test_shell_filter_drops_sensitive_fields(self):
        # Extract only the fixed filter expressions. No shell, su, adb or dumpsys.
        section = CATALOG.split("private static final String COMMAND =", 1)[1]
        section = section.split("private static final Pattern", 1)[0]
        command = "".join(json.loads(x) for x in re.findall(r'("(?:[^"\\]|\\.)*")', section))
        pattern = re.fullmatch(r"/system/bin/dumpsys activity recents"
                               r" \| /system/bin/grep -E '([^']+)'"
                               r" \| /system/bin/sed -nE '([^']+)'", command)
        self.assertIsNotNone(pattern)
        fixture = """ACTIVITY MANAGER RECENT TASKS
  Recent tasks:
  * Recent #0: Task{abc #57 type=standard A=10042:example.alpha}
    userId=0 effectiveUid=u0a42 mCallingUid=abc mCallingPackage=private.name mUserSetupComplete=true
    intent={act=private.action dat=private.uri flg=0x10000000 cmp=example.alpha/.PrivateActivity}
    mActivityComponent=example.alpha/.PrivateActivity
    Activities=[private contents]
    taskId=57 rootTaskId=57
  * Recent #1: Task{abc #58 type=standard}
    userId=10 effectiveUid=u10a33 mCallingUid=abc mUserSetupComplete=true
    intent={act=excluded flg=0x10800000 cmp=example.beta/.Sensitive}
    mActivityComponent=example.beta/.Sensitive
    taskId=58 rootTaskId=58
"""
        filtered = subprocess.run([program("grep"), "-E", pattern[1]], input=fixture.encode(),
                                  capture_output=True, check=True, timeout=10)
        output = subprocess.run([program("sed"), "-nE", pattern[2]], input=filtered.stdout,
                                capture_output=True, check=True, timeout=10)
        self.assertEqual(output.stdout.decode().splitlines(), [
            "READY", "T 57 standard", "U u0a42", "F 10000000 example.alpha", "P example.alpha", "E 57",
            "T 58 standard", "F 10800000 example.beta", "P example.beta", "E 58",
        ])

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "Java unavailable")
    def test_real_parser_revalidation_and_errors(self):
        code = CATALOG.replace("package dev.wired.guard;", "")
        code = code.replace("new ProcessBuilder(", "new FakeBuilder(")
        build = ROOT / "build"
        build.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build) as cwd:
            (Path(cwd) / "Check.java").write_text(code + CASES, encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", "--release", "8", "Check.java"],
                           cwd=cwd, check=True, timeout=30)
            subprocess.run(["java", "-ea", "-cp", ".", "Check"], cwd=cwd, check=True, timeout=15)


CASES = r"""
class FakeBuilder {
    static int started, code;
    static String output;
    FakeBuilder(String su, String flag, String command) {
        assert su.equals("su") && flag.equals("-c") && command.startsWith("/system/bin/dumpsys activity recents");
    }
    Process start() {
        started++;
        return new Process() {
            public java.io.OutputStream getOutputStream() { return new java.io.ByteArrayOutputStream(); }
            public InputStream getInputStream() { return new java.io.ByteArrayInputStream(output.getBytes(StandardCharsets.US_ASCII)); }
            public InputStream getErrorStream() { return new java.io.ByteArrayInputStream(new byte[0]); }
            public int waitFor() { return code; }
            public int exitValue() { return code; }
            public void destroy() {}
        };
    }
}

class Check {
    static final String A = "T 57 standard\nU u0a42\nF 10000000 example.alpha\nP example.alpha\nE 57\n";
    static final String B = "T 58 standard\nU 1000\nF 0 example.beta\nP example.beta\nE 58\n";
    static List<TaskCatalog> parse(String lines) throws Exception {
        return TaskCatalog.parse("READY\n" + lines);
    }
    static void denied(String lines) throws Exception {
        FakeBuilder.output = lines;
        try {
            TaskCatalog.read(() -> true);
            throw new AssertionError("expected denial");
        } catch (IOException expected) {}
    }
    public static void main(String[] args) throws Exception {
        try {
            TaskCatalog.read(() -> false);
            throw new AssertionError("expected cancellation");
        } catch (InterruptedException expected) {}
        assert FakeBuilder.started == 0;
        FakeBuilder.output = "READY\n" + A + B;
        List<TaskCatalog> pair = TaskCatalog.read(() -> true);
        assert pair.size() == 2;
        TaskCatalog selected = pair.get(0);
        assert selected.taskId == 57 && selected.uid == 10042 && selected.pkg.equals("example.alpha");
        assert pair.get(1).uid == 1000;
        assert selected.sameTask(parse(A).get(0));
        assert !selected.sameTask(parse(A.replace("57", "74")).get(0));
        assert !selected.sameTask(parse(A.replace("alpha", "other")).get(0));
        assert !selected.sameTask(parse(A.replace("u0a42", "u0a43")).get(0));
        assert parse("").isEmpty();
        for (String type : new String[]{"home", "recents", "assistant", "undefined", "dream"})
            assert parse(A.replace("standard", type)).isEmpty();
        for (String malformed : new String[]{
            A.replace("U u0a42\n", ""), A.replace("u0a42", "u10a42"),
            A.replace("u0a42", "u0a99999"), A.replace("u0a42", "0"),
            A.replace("10000000", "10800000"), A.replace("10000000", "800000"),
            A.replace("E 57", "E 75"), A.replace("P example.alpha", "P example.other"),
            A.replace("example.alpha", "dev.wired.guard"), A.replace("alpha", "bad$pkg"),
            A.replace("57", "100000"), A.replace("57", "-5"), A.replace("57", "0"),
            A.replace("U u0a42", "U u0a42\nU 1000")
        }) {
            List<TaskCatalog> mixed = parse(malformed + B);
            assert mixed.size() == 1 && mixed.get(0).taskId == 58;
        }
        denied("");
        denied("not authorized\n");
        denied("READY\n" + A + A);
        denied("READY\n" + A + "READY\n" + B);
        denied("READY\n" + new String(new char[33000]) + "\n");
        FakeBuilder.code = 1;
        denied("READY\n" + A);
    }
}
"""


if __name__ == "__main__":
    unittest.main()
