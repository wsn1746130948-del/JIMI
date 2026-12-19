"""Offline checks for the four Android Quick Settings shortcuts."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
JAVA = ROOT / "android_src/dev/wired/ultra"
ANDROID = "{http://schemas.android.com/apk/res/android}"
TILES = ("RigAssistantTile", "RigPowerTile", "RigPrivacyTile", "RigDesktopTile")
WHITE = {"#FFF", "#FFFF", "#FFFFFF", "#FFFFFFFF", "@ANDROID:COLOR/WHITE"}


class QuickTiles(unittest.TestCase):
    def test_system_ui_bindings_and_distinct_visible_icons(self):
        app = ET.parse(ROOT / "host/manifest.xml").find("application")
        icons, labels = set(), set()
        for name in TILES:
            with self.subTest(tile=name):
                service, = [s for s in app.findall("service")
                            if s.get(ANDROID + "name") == "dev.wired.ultra." + name]
                self.assertEqual(service.get(ANDROID + "process"), ":rig_home")
                self.assertEqual(service.get(ANDROID + "exported"), "true")
                self.assertEqual(service.get(ANDROID + "permission"),
                                 "android.permission.BIND_QUICK_SETTINGS_TILE")
                self.assertIn("android.service.quicksettings.action.QS_TILE",
                              [a.get(ANDROID + "name") for a in service.findall("intent-filter/action")])
                label = service.get(ANDROID + "label", "").strip()
                self.assertTrue(label)
                labels.add(label)
                icon = service.get(ANDROID + "icon", "")
                self.assertRegex(icon, r"^@drawable/[a-z0-9_]+$")
                vector = ET.parse(ROOT / "android_res" / (icon[1:] + ".xml")).getroot()
                self.assertEqual(vector.tag, "vector")
                for axis in ("Width", "Height"):
                    self.assertGreater(float(vector.get(ANDROID + "viewport" + axis)), 0)
                paths = [path.get(ANDROID + "pathData", "").strip() for path in vector.iter("path")
                         if path.get(ANDROID + "fillColor", "").upper() in WHITE
                         or (path.get(ANDROID + "strokeColor", "").upper() in WHITE
                             and float(path.get(ANDROID + "strokeWidth", 0)) > 0)]
                self.assertTrue(paths)
                for path in paths:
                    self.assertRegex(path, r"^[Mm].*[LlCcQqAaHhVv]")
                icons.add(tuple(paths))
        self.assertEqual(len(icons), len(TILES))
        self.assertEqual(len(labels), len(TILES))

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "JDK unavailable")
    def test_listening_and_locked_clicks(self):
        # Compile the production classes against an in-memory shade. No Android
        # permissions, root shell, assistant, or guard process is started.
        scratch = ROOT / "build"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            files = []
            for name in ("RigShortcutTile", "RigHomeEntry", *TILES):
                path = Path(folder) / (name + ".java")
                source = (JAVA / path.name).read_text(encoding="utf-8")
                source = re.sub(r"(?m)^import android\..*;$", "", source)
                source = re.sub(r"\bandroid\.(?:os|content)\.(?=[A-Z])", "", source)
                path.write_text(source, encoding="utf-8")
                files.append(path.name)
            (Path(folder) / "Probe.java").write_text(PROBE, encoding="utf-8")
            subprocess.run(["javac", "-proc:none", "-encoding", "UTF-8", "-d", ".", *files, "Probe.java"],
                           cwd=folder, check=True, timeout=30)
            subprocess.run(["java", "-ea", "-cp", ".", "dev.wired.ultra.Probe"],
                           cwd=folder, check=True, timeout=15)


PROBE = r"""
package dev.wired.ultra;

class Probe {
    static void click(TileService service, String target) {
        service.onStartListening();
        service.onStartListening();
        assert service.tile.state == Tile.STATE_INACTIVE && service.opened == null;
        assert RigHomeEntry.takeEntry().equals("home");
        assert service.unlock == null;
        service.locked = true;
        service.onClick();
        assert service.opened == null && service.unlock != null;
        service.unlock.run(); // still locked
        assert service.opened == null;
        assert RigHomeEntry.takeEntry().equals("home");
        service.onClick();
        service.locked = false;
        service.unlock.run();
        Intent intent = service.opened;
        assert intent != null && target.equals(intent.target);
        assert (intent.flags & Intent.FLAG_ACTIVITY_NEW_TASK) != 0;
        assert !intent.extras; // never impersonate a power-button microphone request
    }

    public static void main(String[] args) {
        for (int api : new int[]{33, 34}) {
            Build.VERSION.SDK_INT = api;
            RigAssistantTile assistant = new RigAssistantTile();
            click(assistant, "RigAssistActivity");
            assert Intent.ACTION_ASSIST.equals(assistant.opened.action);
            click(new RigPowerTile(), "RigHomeActivity");
            assert RigHomeEntry.takeEntry().equals("power");
            assert RigHomeEntry.takeEntry().equals("home"); // consumed once
            click(new RigPrivacyTile(), "dev.wired.guard.GuardActivity");
            click(new RigDesktopTile(), "dev.wired.guard.DesktopActivity");
        }

        RigPrivacyTile privacy = new RigPrivacyTile();
        privacy.locked = true;
        privacy.onClick();
        RigModes.trusted = false;
        privacy.locked = false;
        privacy.unlock.run();
        privacy.onStartListening();
        assert privacy.opened == null && privacy.tile.state == Tile.STATE_UNAVAILABLE;
        RigModes.trusted = true;
        PackageManager.installed = false;
        RigDesktopTile desktop = new RigDesktopTile();
        desktop.onStartListening();
        desktop.onClick();
        assert desktop.opened == null && desktop.tile.state == Tile.STATE_UNAVAILABLE;
        PackageManager.installed = true;

        RigModes.mode = "ultra";
        RigAssistantTile assistant = new RigAssistantTile();
        assistant.onStartListening();
        assistant.onClick();
        assert assistant.tile.state == Tile.STATE_UNAVAILABLE && assistant.opened == null;
        RigPowerTile power = new RigPowerTile();
        power.onStartListening();
        assert "超级省电".equals(power.tile.subtitle);
        power.onClick();
        assert power.opened != null && "ultra".equals(RigModes.mode);
        SystemClock.time += 5000;
        assert RigHomeEntry.takeEntry().equals("home"); // expired
        RigPowerTile unavailable = new RigPowerTile();
        unavailable.rejectLaunch = true;
        unavailable.onClick();
        assert unavailable.opened == null;
        assert RigHomeEntry.takeEntry().equals("home"); // failed launch
    }
}
class TileService extends Context {
    boolean locked, rejectLaunch;
    Tile tile = new Tile();
    Runnable unlock;
    Intent opened;
    public void onClick() {}
    public void onStartListening() {}
    Tile getQsTile() { return tile; }
    boolean isLocked() { return locked; }
    void unlockAndRun(Runnable next) { unlock = next; }
    void startActivityAndCollapse(Intent intent) {
        if (rejectLaunch) throw new SecurityException();
        assert Build.VERSION.SDK_INT < 34 && opened == null;
        opened = intent;
    }
    void startActivityAndCollapse(PendingIntent intent) {
        if (rejectLaunch) throw new SecurityException();
        assert opened == null;
        opened = intent.value;
    }
}
class Tile {
    static final int STATE_UNAVAILABLE = 0, STATE_INACTIVE = 1;
    int state = -1;
    CharSequence subtitle;
    void setState(int value) { state = value; }
    void setSubtitle(CharSequence text) { subtitle = text; }
    void updateTile() {}
}
class Intent {
    static final String ACTION_MAIN = "main", ACTION_ASSIST = "assist", CATEGORY_HOME = "home";
    static final int FLAG_ACTIVITY_NEW_TASK = 1;
    String target, action;
    int flags;
    boolean extras;
    Intent(String s) { action = s; }
    Intent(Object context, Class<?> type) { target = type.getSimpleName(); }
    Intent setClass(Context c, Class<?> type) { target = type.getSimpleName(); return this; }
    Intent addCategory(String name) { return this; }
    Intent setAction(String s) { action = s; return this; }
    Intent setClassName(String pkg, String cls) {
        assert pkg.equals("dev.wired.guard"); target = cls; return this;
    }
    Intent addFlags(int bits) { flags |= bits; return this; }
    Intent putExtra(String key, Object value) { extras = true; return this; }
}
class PendingIntent {
    static final int FLAG_IMMUTABLE = 1, FLAG_UPDATE_CURRENT = 2;
    Intent value;
    static PendingIntent getActivity(Object ctx, int id, Intent value, int flags) {
        assert (flags & FLAG_IMMUTABLE) != 0;
        PendingIntent p = new PendingIntent(); p.value = value; return p;
    }
}
class RigModes {
    static String mode = "normal";
    static boolean trusted = true;
    static String current(Object context) { return mode; }
    static boolean trusted(Object context) { return trusted; }
}
class SystemClock {
    static long time;
    static long elapsedRealtime() { return time; }
}
class Context {
    PackageManager getPackageManager() { return new PackageManager(); }
    String getPackageName() { return "dev.wired.jimirig"; }
    void startActivity(Intent intent) { throw new AssertionError("unexpected background launch"); }
}
class PackageManager {
    static final int MATCH_DEFAULT_ONLY = 1;
    static boolean installed = true;
    ResolveInfo resolveActivity(Intent intent, int flags) { return installed ? new ResolveInfo() : null; }
}
class ResolveInfo { ResolveInfo activityInfo = this; String packageName = "dev.wired.jimirig"; }
class Activity extends Context { protected void onCreate(Bundle state) {} void finish() {} }
class Bundle {}
class RigHomeActivity {}
class RigAssistActivity {}
class Build { static class VERSION { static int SDK_INT; } }
class ActivityNotFoundException extends RuntimeException {}
// No OS command capabilities in this fixture.
class ProcessBuilder {}
class Runtime {}
"""
