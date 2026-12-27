"""Verify the native first-use decision and the exact private HOME arguments."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
JAVA = ROOT / "android_src/dev/wired/ultra"
HOME = (JAVA / "RigHomeActivity.java").read_text(encoding="utf-8")


class FirstGuide(unittest.TestCase):
    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "JDK unavailable")
    def test_install_upgrade_progress_validation_and_entry_points(self):
        routes = (JAVA / "RigRoutes.java").read_text(encoding="utf-8")
        preferences = routes[routes.index("private static boolean left("):
                             routes.index("static boolean ordinary(")]
        args = HOME[HOME.index("private Map<String, String> appearance("):
                    HOME.index("@Override public void onFlutterSurfaceViewCreated(")]
        assist = (JAVA / "RigAssistActivity.java").read_text(encoding="utf-8")
        prefix = assist[assist.index("@Override public List<String> getDartEntrypointArgs("):
                        assist.index("@Override protected void onResume(")]
        code = (PROBE.replace("// ROUTES", preferences).replace("// HOME", args)
                .replace("// ASSIST", prefix))
        build = ROOT / "build"
        build.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build) as tmp:
            (Path(tmp) / "Check.java").write_text(code, encoding="utf-8")
            subprocess.run(["javac", "-proc:none", "-encoding", "UTF-8", "Check.java"],
                           cwd=tmp, check=True, timeout=30)
            subprocess.run(["java", "-ea", "-cp", ".", "Check"], cwd=tmp, check=True, timeout=15)

    def test_locale_and_enrollment_use_settings(self):
        self.assertIn('case "language": target = new Intent(Settings.ACTION_LOCALE_SETTINGS)', HOME)
        enroll = HOME.split('case "fingerprint":', 1)[1].split('case "', 1)[0]
        self.assertIn("Settings.ACTION_BIOMETRIC_ENROLL", enroll)
        self.assertIn('|| action("security")', enroll)


PROBE = """
import java.util.*;
class PackageInfo { long firstInstallTime = 1, lastUpdateTime = 1; }
class PackageManager {
    static class NameNotFoundException extends Exception {}
    PackageInfo app = new PackageInfo();
    PackageInfo getPackageInfo(String name, int flags) throws NameNotFoundException {
        if (app == null) throw new NameNotFoundException();
        return app;
    }
}
class SharedPreferences {
    final Map<String,Object> data = new HashMap<>();
    Map<String,?> getAll() { return new HashMap<>(data); }
    SharedPreferences edit() { return this; }
    SharedPreferences putString(String k, String v) { data.put(k, v); return this; }
    void apply() {}
}
class Context {
    final PackageManager pm = new PackageManager();
    PackageManager getPackageManager() { return pm; }
    String getPackageName() { return "dev.wired.jimirig"; }
    public List<String> getDartEntrypointArgs() { return null; }
}
class RigRoutes {
    // ROUTES
}
class RigHomeEntry {
    static String page = "home";
    static String takeEntry() { String p = page; page = "home"; return p; }
}
class RigModes { static String current(Context c) { return "normal"; } }
class RigLockController { static boolean enabled(Context c) { return false; } }
class RigWallpaper { static String sharedArt(Context c) { return ""; } }
class RigAssistActivity extends Check {
    // ASSIST
}
class Check extends Context {
    SharedPreferences home = new SharedPreferences();
    SharedPreferences pins() { return home; }
    // HOME
    String page() { return appearance().get("guide"); }
    boolean save(Object value) {
        return RigRoutes.save(home, Map.of("key", "guide", "value", value));
    }
    public static void main(String[] args) {
        Check c = new Check();
        RigHomeEntry.page = "power";
        RigAssistActivity assistant = new RigAssistActivity();
        assistant.home = c.home;
        assert assistant.getDartEntrypointArgs().equals(List.of("rig-assist-v1",
            "rig-appearance-v4", "life", "fox", "off", "", "normal", "home", "android", "0"));
        assert c.getDartEntrypointArgs().equals(List.of("rig-appearance-v4",
            "life", "fox", "off", "", "normal", "power", "android", "0"));
        assert c.getDartEntrypointArgs().get(6).equals("home") && c.page().equals("0");
        for (int i = 0; i <= 9; ++i) {
            String page = String.valueOf(i);
            assert c.save(page) && c.page().equals(page);
        }
        c.pm.app.lastUpdateTime++;
        assert c.page().equals("9");
        for (Object bad : new Object[]{"", "10", "-1", " 1", "OFF", "١", 0, true})
            assert !c.save(bad) && c.page().equals("9");
        assert c.save("off") && c.page().equals("off");
        c.home.data.put("guide", 7);
        assert c.page().equals("off");
        c.home = new SharedPreferences();
        assert c.page().equals("off"); // Upgraded without preferences.
        c = new Check();
        c.home.data.put("character", "anime");
        assert c.page().equals("off") && c.save("2") && c.page().equals("2");
        assert c.home.data.get("character").equals("anime");
        c = new Check();
        c.pm.app = null;
        assert c.page().equals("off");
        c.pm.app = new PackageInfo();
        assert c.page().equals("0");
    }
}
"""
