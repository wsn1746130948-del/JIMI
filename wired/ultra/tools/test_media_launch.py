"""Run the production RigMedia class offline against recording JVM collaborators."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "Java toolchain unavailable")
class MediaLaunch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1]
        source = (root / "android_src/dev/wired/ultra/RigMedia.java").read_text(encoding="utf-8")
        # Replace only the platform imports. Keep java.net.URI and the entire
        # implementation, including the real component and URL checks.
        source = re.sub(r"^(?:package |import (?:android|com\.jimi|org\.json)\.).*$", "", source, flags=re.M)
        build = root / "build"
        build.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=build)
        cls.addClassCleanup(temp.cleanup)
        cls.cwd = Path(temp.name)
        path = cls.cwd / "RigMedia.java"
        path.write_text(source + HARNESS, encoding="utf-8")
        subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", path.name],
                       cwd=cls.cwd, check=True, timeout=30)

    def run_case(self, name):
        subprocess.run(["java", "-ea", "-cp", ".", "MediaCheck", name],
                       cwd=self.cwd, check=True, timeout=15)

    def test_explicit_same_task_library_and_scope(self):
        self.run_case("library")

    def test_invalid_or_unavailable_alias_and_target(self):
        self.run_case("components")

    def test_video_parameters_and_ineligible_urls(self):
        self.run_case("video")

    def test_both_launches_require_live_focused_home(self):
        self.run_case("focus")


HARNESS = r"""
class MediaCheck {
    static final String PACKAGE = "dev.wired.jimirig";
    static final String ENTRY = "com.jimi.oxygen.animeko.FullAnimekoActivity";
    static final String TARGET = "me.him188.ani.android.activity.MainActivity";
    static final String SCOPE = "abc01234".repeat(8);
    static final String MEDIA = "https://fixture.invalid/api/oxygen/media/123";

    public static void main(String[] args) throws Exception {
        switch (args[0]) {
            case "library": library(); break;
            case "components": components(); break;
            case "video": video(); break;
            case "focus": focus(); break;
            default: throw new AssertionError(args[0]);
        }
    }

    static void library() throws Exception {
        Build.VERSION.SDK_INT = 27;
        for (String scope : new String[]{SCOPE, null, "", SCOPE.toUpperCase(), SCOPE+"0", SCOPE.substring(1)}) {
            Activity home = new Activity();
            JSONObject data = new JSONObject();
            if (scope != null) data.put("shareScope", scope);
            data.put("mediaUrl", MEDIA);
            data.put("session", "private");
            data.put("component", "untrusted.external.Activity");
            assert RigMedia.from("anime", data).open(home);
            assert home.starts == 1 && home.playerCalls == 0;
            Intent intent = home.launched;
            assert Intent.ACTION_MAIN.equals(intent.action);
            assert PACKAGE.equals(intent.component.pkg) && ENTRY.equals(intent.component.name);
            // No NEW_TASK, CLEAR_TASK or intermediate JIMI launcher on this path.
            assert intent.flags == 0;
            if (SCOPE.equals(scope)) {
                assert intent.extras.size() == 1;
                assert SCOPE.equals(intent.extras.get("jimi.share.scope"));
            } else {
                assert intent.extras.isEmpty();
            }
        }
    }

    static void components() throws Exception {
        RigMedia library = RigMedia.from("anime", new JSONObject());
        for (boolean alias : new boolean[]{true, false}) {
            for (int i = 0; i < 6; i++) {
                Activity home = new Activity();
                PackageManager manager = home.manager;
                ActivityInfo info = alias ? manager.alias : manager.target;
                switch (i) {
                    case 0: info.exported = true; break;
                    case 1: info.enabled = false; break;
                    case 2: info.applicationInfo.enabled = false; break;
                    case 3: info.applicationInfo.uid++; break;
                    case 4: info.packageName = "untrusted.other"; break;
                    case 5: if (alias) manager.alias = null; else manager.target = null; break;
                }
                assert !library.open(home) : "alias=" + alias + ", check=" + i;
                assert home.starts == 0 && home.playerCalls == 0;
            }
        }
        for (String target : new String[]{null, "", "untrusted.other.Host"}) {
            Activity home = new Activity();
            home.manager.alias.targetActivity = target;
            assert !library.open(home) && home.starts == 0;
        }
        Activity blocked = new Activity();
        blocked.blocked = true;
        assert !library.open(blocked) && blocked.starts == 0;
        Build.VERSION.SDK_INT = 26;
        Activity old = new Activity();
        assert !library.open(old) && old.starts == 0;
    }

    static void video() throws Exception {
        JSONObject data = new JSONObject();
        data.put("mediaUrl", MEDIA);
        data.put("mediaTitle", "条目标题");
        data.put("shareScope", SCOPE);
        data.put("referer", "untrusted");
        Activity home = new Activity();
        RigMedia player = RigMedia.from("playVideo", data);
        assert player.open(home);
        assert home.starts == 0 && home.playerCalls == 1;
        assert MEDIA.equals(home.url) && "条目标题".equals(home.title) && "".equals(home.referer);
        home.blocked = true;
        assert !player.open(home);
        assert RigMedia.from("videos", data) == null && RigMedia.from("chats", data) == null;
        for (String url : new String[]{
                null, "", "https:/api/oxygen/media/1", "not a URI", "http://fixture.invalid/api/oxygen/media/1",
                "https://user@fixture.invalid/api/oxygen/media/1", "file:///api/oxygen/media/1",
                MEDIA+"?token=secret", MEDIA+"#fragment", MEDIA+"/../2", MEDIA+"%2F2",
                MEDIA.replace("123", "0"), MEDIA.replace("123", "01"), MEDIA.replace("123", "-7"),
                MEDIA.replace("123", "12345678901234567890"), MEDIA.replace("media", "watch"),
                "https://" + "x".repeat(2048) + ".invalid/api/oxygen/media/1"}) {
            JSONObject bad = new JSONObject();
            if (url != null) bad.put("mediaUrl", url);
            try {
                RigMedia.from("playVideo", bad);
                throw new AssertionError("Invalid or missing URL accepted");
            } catch (JSONException | IllegalArgumentException expected) {
                // RigPanels handles both JSON failures and malformed URI syntax.
            }
        }
    }

    static void focus() throws Exception {
        JSONObject data = new JSONObject();
        data.put("mediaUrl", MEDIA);
        for (String action : new String[]{"anime", "playVideo"}) {
            RigMedia launch = RigMedia.from(action, data);
            for (int i = 0; i < 3; i++) {
                Activity home = new Activity();
                home.focus = i != 0;
                home.finishing = i == 1;
                home.destroyed = i == 2;
                assert !launch.open(home);
                assert home.starts == 0 && home.playerCalls == 0;
            }
        }
    }
}
class Build { static class VERSION { static int SDK_INT = 33; } }
class ComponentName {
    final String pkg, name;
    ComponentName(String pkg, String name) { this.pkg = pkg; this.name = name; }
}
class Intent {
    static final String ACTION_MAIN = "android.intent.action.MAIN";
    static final int FLAG_ACTIVITY_NEW_TASK = 0x10000000;
    final String action;
    final java.util.Map<String, String> extras = new java.util.HashMap<>();
    int flags;
    ComponentName component;
    Intent(String action) { this.action = action; }
    Intent setComponent(ComponentName value) { component = value; return this; }
    Intent putExtra(String name, String value) { extras.put(name, value); return this; }
    Intent setFlags(int value) { flags = value; return this; }
    Intent addFlags(int value) { flags |= value; return this; }
}
class ApplicationInfo { int uid = 42; boolean enabled = true; }
class ActivityInfo {
    boolean enabled = true, exported;
    String packageName = MediaCheck.PACKAGE, targetActivity;
    ApplicationInfo applicationInfo = new ApplicationInfo();
}
class PackageManager {
    static class NameNotFoundException extends Exception {}
    ActivityInfo alias = new ActivityInfo(), target = new ActivityInfo();
    PackageManager() { alias.targetActivity = MediaCheck.TARGET; }
    ActivityInfo getActivityInfo(ComponentName name, int flags) throws NameNotFoundException {
        if (MediaCheck.PACKAGE.equals(name.pkg)) {
            if (alias != null && MediaCheck.ENTRY.equals(name.name)) return alias;
            if (target != null && MediaCheck.TARGET.equals(name.name)) return target;
        }
        throw new NameNotFoundException();
    }
}
class Activity {
    boolean focus = true, finishing, destroyed, blocked;
    int starts, playerCalls;
    String url, title, referer;
    Intent launched;
    final PackageManager manager = new PackageManager();
    PackageManager getPackageManager() { return manager; }
    ApplicationInfo getApplicationInfo() { return new ApplicationInfo(); }
    String getPackageName() { return MediaCheck.PACKAGE; }
    boolean hasWindowFocus() { return focus; }
    boolean isFinishing() { return finishing; }
    boolean isDestroyed() { return destroyed; }
    void startActivity(Intent intent) {
        if (blocked) throw new SecurityException();
        starts++;
        launched = intent;
    }
}
class AnimePlayerActivity {
    static boolean open(Activity host, String url, String title, String referer) {
        if (host.blocked) throw new SecurityException();
        host.playerCalls++;
        host.url = url;
        host.title = title;
        host.referer = referer;
        return true;
    }
}
class JSONException extends Exception { JSONException(String message) { super(message); } }
class JSONObject extends java.util.HashMap<String, String> {
    String optString(String key, String fallback) { return getOrDefault(key, fallback); }
    String getString(String key) throws JSONException {
        if (!containsKey(key)) throw new JSONException("missing field");
        return get(key);
    }
}
"""


if __name__ == "__main__":
    unittest.main()
