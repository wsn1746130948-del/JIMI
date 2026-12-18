"""Offline checks of the exported picker and its two fixed HOME choices."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
PRIVACY = ROOT / "privacy"
SOURCE = (PRIVACY / "src/dev/wired/guard/DesktopActivity.java").read_text(encoding="utf-8")
ANDROID = "{http://schemas.android.com/apk/res/android}"


class DesktopSwitchTests(unittest.TestCase):
    def test_launcher_has_no_external_selection_or_new_privileges(self):
        manifest = ET.parse(PRIVACY / "AndroidManifest.xml")
        picker = next(a for a in manifest.findall("application/activity")
                      if a.get(ANDROID + "name") == ".DesktopActivity")
        self.assertEqual(picker.get(ANDROID + "label"), "切换桌面")
        self.assertEqual(picker.get(ANDROID + "icon"), "@drawable/ic_desktop")
        icon = ET.parse(PRIVACY / "res/drawable/ic_desktop.xml")
        self.assertEqual(icon.getroot().tag, "vector")
        self.assertEqual(picker.get(ANDROID + "taskAffinity"), "")
        self.assertEqual(picker.get(ANDROID + "launchMode"), "singleTask")
        self.assertEqual(picker.get(ANDROID + "excludeFromRecents"), "true")
        self.assertEqual({entry.get(ANDROID + "name") for entry in picker.findall("intent-filter/*")},
                         {"android.intent.action.MAIN", "android.intent.category.LAUNCHER"})
        self.assertEqual({p.get(ANDROID + "name") for p in manifest.findall("uses-permission")},
                         {"android.permission.QUERY_ALL_PACKAGES", "android.permission.HIDE_OVERLAY_WINDOWS",
                          "android.permission.REORDER_TASKS"})
        self.assertNotRegex(SOURCE, r"getIntent\(|get(?:\w+)?Extra[s]?\(|Runtime\.getRuntime|sendBroadcast")
        self.assertEqual(SOURCE.count("DesktopHome.choose("), 1)
        self.assertEqual(SOURCE.count("new ProcessBuilder("), 1)
        self.assertEqual(set(re.findall(r'"(cmd [^"]+)"', SOURCE)), {
            "cmd package set-home-activity --user 0 dev.wired.jimirig",
            "cmd package set-home-activity --user 0 com.android.launcher3",
        })
        for check in ("FLAG_SECURE", "setHideOverlayWindows(true)", "FLAG_WINDOW_IS_OBSCURED",
                      "FLAG_WINDOW_IS_PARTIALLY_OBSCURED", "isKeyguardLocked()", "Settings.ACTION_HOME_SETTINGS",
                      "ticket == generation && resumed && focused", "target == current"):
            self.assertIn(check, SOURCE)

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "Java toolchain unavailable")
    def test_fixed_targets_eligibility_and_verification(self):
        code = SOURCE[SOURCE.index("enum DesktopHome {"):]
        code = code.replace("android.os.Process.myUid()", "FakeBuilder.uid")
        code = code.replace("new ProcessBuilder(", "new FakeBuilder(")
        scratch = ROOT / "build"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as cwd:
            (Path(cwd) / "Check.java").write_text(STUBS + code + CASES, encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", "--release", "8", "Check.java"],
                           cwd=cwd, check=True, timeout=30)
            subprocess.run(["java", "-ea", "-cp", ".", "Check"], cwd=cwd, check=True, timeout=15)


STUBS = r"""
import java.io.IOException;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;

class ApplicationInfo {
    static final int FLAG_SYSTEM=1, FLAG_UPDATED_SYSTEM_APP=2, FLAG_SUSPENDED=4;
    boolean enabled=true;
    int flags, uid=10123;
}
class ActivityInfo {
    String packageName, name;
    boolean enabled=true, exported=true;
    ApplicationInfo applicationInfo=new ApplicationInfo();
}
class ResolveInfo {
    final ActivityInfo activityInfo=new ActivityInfo();
    ResolveInfo(String pkg, String name, int flags) {
        activityInfo.packageName=pkg;
        activityInfo.name=name;
        activityInfo.applicationInfo.flags=flags;
    }
}
class Intent {
    static final String ACTION_MAIN="main", CATEGORY_HOME="home";
    Intent(String action) { assert ACTION_MAIN.equals(action); }
    Intent addCategory(String category) { assert CATEGORY_HOME.equals(category); return this; }
}
class PackageManager {
    static final int MATCH_DEFAULT_ONLY=1, SIGNATURE_MATCH=0;
    static final ResolveInfo character=new ResolveInfo("dev.wired.jimirig","dev.wired.ultra.RigHomeActivity",0);
    static final ResolveInfo classic=new ResolveInfo("com.android.launcher3",
            "com.android.launcher3.uioverrides.QuickstepLauncher",1);
    static ResolveInfo current=character;
    int signature;
    boolean both=true;
    int checkSignatures(String a, String b) {
        assert "dev.wired.guard".equals(a) && "dev.wired.jimirig".equals(b);
        return signature;
    }
    java.util.List<ResolveInfo> queryIntentActivities(Intent intent, int flags) {
        assert flags==MATCH_DEFAULT_ONLY;
        return both?java.util.Arrays.asList(character,classic):java.util.Arrays.asList(character);
    }
    ResolveInfo resolveActivity(Intent intent,int flags) { return current; }
}
class FakeBuilder {
    static int uid=10101, launches;
    static boolean denied, timeout, killed, stale;
    final boolean toClassic;
    FakeBuilder(String su, String option, String command) {
        assert su.equals("su") && option.equals("-c");
        toClassic=command.equals("cmd package set-home-activity --user 0 com.android.launcher3");
        assert toClassic || command.equals("cmd package set-home-activity --user 0 dev.wired.jimirig");
    }
    FakeBuilder redirectErrorStream(boolean merge) { assert merge; return this; }
    Process start() {
        launches++;
        if (!denied && !stale && !timeout) PackageManager.current=toClassic?PackageManager.classic:PackageManager.character;
        return new Process();
    }
}
class Process {
    java.io.OutputStream getOutputStream(){return new java.io.ByteArrayOutputStream();}
    boolean waitFor(long n,TimeUnit unit) throws InterruptedException {
        assert unit.toSeconds(n)<=30;
        return !FakeBuilder.timeout;
    }
    int exitValue() { return FakeBuilder.denied?1:0; }
    boolean isAlive() {return FakeBuilder.timeout;}
    void destroyForcibly(){FakeBuilder.killed=true;}
}
"""

CASES = r"""
class Check {
    static PackageManager pm=new PackageManager();
    static DesktopHome rig=DesktopHome.CHARACTER, stock=DesktopHome.CLASSIC;
    static boolean choose(DesktopHome from, DesktopHome to) {
        return DesktopHome.choose(pm,from,to,()->true);
    }
    public static void main(String[] args) {
        assert DesktopHome.read(pm)==rig;
        assert choose(rig,rig);
        assert !DesktopHome.choose(pm,rig,stock,()->false);
        assert !choose(null,stock) && !choose(rig,null);
        FakeBuilder.uid=110101; assert !choose(rig,stock); FakeBuilder.uid=10101;
        pm.signature=-1; assert !choose(rig,stock); pm.signature=0;
        pm.both=false; assert !choose(rig,stock); pm.both=true;
        ActivityInfo app=PackageManager.classic.activityInfo;
        app.applicationInfo.flags=0; assert !choose(rig,stock); app.applicationInfo.flags=1;
        app.exported=false; assert !choose(rig,stock); app.exported=true;
        app.enabled=false; assert !choose(rig,stock); app.enabled=true;
        app.applicationInfo.enabled=false; assert !choose(rig,stock); app.applicationInfo.enabled=true;
        app.applicationInfo.flags=5; assert !choose(rig,stock); app.applicationInfo.flags=1;
        String name=app.name; app.name="com.android.launcher3.Other"; assert !choose(rig,stock); app.name=name;
        PackageManager.current=null; assert !choose(rig,stock);
        PackageManager.current=new ResolveInfo("other.launcher","other.Home",1); assert !choose(rig,stock);
        PackageManager.current=PackageManager.classic; assert !choose(rig,stock);
        assert choose(stock,stock) && FakeBuilder.launches==0;
        FakeBuilder.denied=true; assert !choose(stock,rig); FakeBuilder.denied=false;
        FakeBuilder.timeout=true; assert !choose(stock,rig) && FakeBuilder.killed; FakeBuilder.timeout=false;
        FakeBuilder.stale=true; assert !choose(stock,rig); FakeBuilder.stale=false;
        assert choose(stock,rig) && DesktopHome.read(pm)==rig;
        assert choose(rig,stock) && DesktopHome.read(pm)==stock;
        assert FakeBuilder.launches==5;
    }
}
"""

if __name__ == "__main__":
    unittest.main()
