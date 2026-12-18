"""Exercise the local contact policy against fake PackageManager and AppOps on a JVM."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "privacy/src/dev/wired/guard"


class ContactShieldTests(unittest.TestCase):
    def test_guard_permissions_and_signature_boundary(self):
        attr = '{http://schemas.android.com/apk/res/android}'
        guard = ET.parse(ROOT / 'privacy/AndroidManifest.xml')
        host = ET.parse(ROOT / 'host/manifest.xml')
        permission = 'dev.wired.guard.permission.PROFILE'
        self.assertEqual({p.get(attr + 'name') for p in guard.findall('uses-permission')},
                         {'android.permission.QUERY_ALL_PACKAGES', 'android.permission.HIDE_OVERLAY_WINDOWS'})
        self.assertEqual(guard.find('application').get(attr + 'allowBackup'), 'false')
        self.assertIsNone(guard.find('application/receiver'))
        self.assertEqual(guard.find('permission').get(attr + 'name'), permission)
        self.assertEqual(guard.find('permission').get(attr + 'protectionLevel'), 'signature')
        self.assertEqual(guard.find('application/service').get(attr + 'permission'), permission)
        self.assertIn(permission, {p.get(attr + 'name') for p in host.findall('uses-permission')})
        self.assertIn('dev.wired.guard', {p.get(attr + 'name') for p in host.findall('queries/package')})

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "Java toolchain unavailable")
    def test_policy_and_recovery(self):
        code = (SRC / "ContactShield.java").read_text(encoding="utf-8")
        code = re.sub(r"^(?:package |import android\.).*$", "", code, flags=re.MULTILINE)
        self.assertEqual(code.count("new ProcessBuilder("), 1)
        code = code.replace("new ProcessBuilder(", "new FakeBuilder(")
        scratch = ROOT / "build"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as cwd:
            (Path(cwd) / "Check.java").write_text(code + STUBS + CASES, encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-proc:none", "--release", "8", "Check.java"],
                           cwd=cwd, check=True, timeout=30)
            subprocess.run(["java", "-ea", "-cp", ".", "Check"], cwd=cwd, check=True, timeout=15)

    def test_only_local_confirmation_can_trigger_the_policy(self):
        ui = (SRC / "GuardActivity.java").read_text(encoding="utf-8")
        self.assertNotRegex(ui, r"getIntent\(|get(?:\w+)?Extra[s]?\(|ProcessBuilder|Runtime\.getRuntime")
        self.assertEqual(ui.count("shield.confirm("), 1)
        for check in ("pending != dialog", "hasWindowFocus()", "setHideOverlayWindows(true)",
                      "FLAG_WINDOW_IS_PARTIALLY_OBSCURED", "FLAG_WINDOW_IS_OBSCURED",
                      "resumed && generation == ticket", "FLAG_SECURE"):
            self.assertIn(check, ui)


STUBS = r"""
class Manifest { static class permission {
    static String READ_CONTACTS = "android.permission.READ_CONTACTS", QUERY_ALL_PACKAGES = "all";
} }
class Looper {
    static final Object main = new Object();
    static Object myLooper() { return null; }
    static Object getMainLooper() { return main; }
}
class ApplicationInfo {
    static final int FLAG_SYSTEM=1, FLAG_UPDATED_SYSTEM_APP=2, FLAG_PERSISTENT=4;
    int uid=10123, flags;
}
class Signature {
    int key = 1;
    byte[] toByteArray() { return new byte[] {(byte)key}; }
    Signature[] getApkContentsSigners() { return new Signature[] {this}; }
}
class PackageInfo {
    static final int REQUESTED_PERMISSION_GRANTED=2;
    ApplicationInfo applicationInfo = new ApplicationInfo();
    String packageName="example.app", sharedUserId;
    long firstInstallTime=11, lastUpdateTime=12;
    String[] requestedPermissions = { "other", Manifest.permission.READ_CONTACTS };
    int[] requestedPermissionsFlags = {0,2};
    Signature signingInfo = new Signature();
}
class Intent {
    static final String ACTION_MAIN="main", CATEGORY_HOME="home";
    Intent(String action) {}
    Intent addCategory(String category) { return this; }
}
class ResolveInfo { PackageInfo activityInfo; }
class ComponentName { String getPackageName(){ return "example.app"; } }
class DevicePolicyManager {
    List<ComponentName> admins;
    List<ComponentName> getActiveAdmins(){ return admins; }
}
class TelecomManager { String dialer; String getDefaultDialerPackage(){ return dialer; } }
class Telephony { static class Sms {
    static String getDefaultSmsPackage(Context context){ return context.sms; }
} }
class Settings { static class Secure {
    static final String DEFAULT_INPUT_METHOD="ime";
    static String getString(Context context, String key){ return context.ime; }
} }
class PackageManager {
    static final int PERMISSION_GRANTED=0, GET_PERMISSIONS=1, GET_SIGNING_CERTIFICATES=2,
            MATCH_DEFAULT_ONLY=4, SIGNATURE_MATCH=0;
    static class NameNotFoundException extends Exception {}
    PackageInfo info = new PackageInfo();
    String[] names = {info.packageName};
    int granted, signature=-1;
    ResolveInfo home;
    String[] getPackagesForUid(int uid) { return names; }
    ResolveInfo resolveActivity(Intent intent,int flags) { return home; }
    int checkSignatures(String p, String q) { return signature; }
    int checkPermission(String p, String pkg) { return granted; }
    PackageInfo getPackageInfo(String pkg,int flags) throws NameNotFoundException {
        assert flags == (GET_PERMISSIONS | GET_SIGNING_CERTIFICATES);
        if (!info.packageName.equals(pkg)) throw new NameNotFoundException();
        return info;
    }
}
class SharedPreferences {
    String value, pending;
    boolean fail;
    boolean contains(String key){ return value!=null; }
    String getString(String key,String fallback){ return value==null?fallback:value; }
    SharedPreferences edit(){ return this; }
    SharedPreferences putString(String key,String data){ pending=data; return this; }
    SharedPreferences remove(String key){ pending=null; return this; }
    boolean commit(){ if(fail) return false; value=pending; return true; }
}
class Context {
    static final int MODE_PRIVATE=0;
    int visible;
    String sms, ime;
    PackageManager pm = new PackageManager();
    DevicePolicyManager dpm = new DevicePolicyManager();
    TelecomManager calls = new TelecomManager();
    SharedPreferences prefs = new SharedPreferences();
    Context getApplicationContext(){ return this; }
    PackageManager getPackageManager(){ return pm; }
    SharedPreferences getSharedPreferences(String key,int mode){ return prefs; }
    Context getContentResolver(){ return this; }
    String getPackageName(){ return "dev.wired.guard"; }
    int checkSelfPermission(String name){ return visible; }
    <T> T getSystemService(Class<T> type) {
        return type.cast(type==DevicePolicyManager.class ? dpm : calls);
    }
}

class FakeBuilder {
    static final String INITIAL="No operations.\nDefault mode: allow\n";
    static final String IGNORED="Uid mode: READ_CONTACTS: ignore\nREAD_CONTACTS: allow; rejectTime=+5s ago";
    static String state=INITIAL;
    static int calls, writes, failAt;
    static Runnable afterRead;
    static boolean skipWrite;
    String command;
    FakeBuilder(String su, String flag, String command) {
        assert su.equals("su") && flag.equals("-c");
        this.command=command;
    }
    FakeBuilder redirectErrorStream(boolean yes) { assert yes; return this; }
    Process start() {
        boolean get=command.equals("/system/bin/cmd appops get --user 0 example.app READ_CONTACTS");
        String set="/system/bin/cmd appops set --user 0 --uid example.app READ_CONTACTS ";
        assert get || command.equals(set+"ignore") || command.equals(set+"allow") : command;
        if (++calls==failAt) return new Process("denied", 1);
        if (get) {
            if (afterRead!=null) { afterRead.run(); afterRead=null; }
            return new Process(state,0);
        }
        writes++;
        if (!skipWrite) state = command.endsWith("ignore") ? IGNORED : "READ_CONTACTS: allow; time=+1s ago";
        return new Process("",0);
    }
}
class Process {
    String output;
    int status;
    Process(String output,int status) { this.output=output; this.status=status; }
    InputStream getInputStream(){ return new java.io.ByteArrayInputStream(output.getBytes(StandardCharsets.UTF_8)); }
    java.io.OutputStream getOutputStream(){ return new ByteArrayOutputStream(); }
    boolean waitFor(long timeout, TimeUnit unit){ return timeout<=30; }
    int exitValue(){ return status; }
    boolean isAlive(){ return false; }
    void destroyForcibly(){ throw new AssertionError(); }
}
"""

CASES = r"""
class Check extends FakeBuilder {
    Check() { super("su","-c",""); }
    static final String PKG = "example.app";
    static Context ctx = new Context();
    static PackageInfo info=ctx.pm.info;
    static ContactShield shield = new ContactShield(ctx);
    static ContactShield.Target choice() { return shield.review(PKG); }
    static String confirm(){ return shield.confirm(choice(), () -> true); }

    public static void main(String[] args) {
        for (String bad : new String[] {null, "", "-u", "bad;id", "a.b c", "a.b\n", "a.b$HOME"}) {
            assert shield.review(bad)==null;
        }
        info.applicationInfo.uid=1000; assert choice()==null;
        info.applicationInfo.uid=110123; assert choice()==null;
        info.applicationInfo.uid=10123;
        for(int f : new int[]{1,2,4}) { info.applicationInfo.flags=f; assert choice()==null; }
        info.applicationInfo.flags=0;
        info.sharedUserId="shared"; assert choice()==null; info.sharedUserId=null;
        ctx.pm.names=new String[]{PKG, "example.second"}; assert choice()==null;
        ctx.pm.names=new String[]{PKG};
        info.requestedPermissionsFlags[1]=0; assert choice()==null; info.requestedPermissionsFlags[1]=2;
        ctx.pm.granted=-1; assert choice()==null; ctx.pm.granted=0;
        ctx.visible=-1; assert choice()==null; ctx.visible=0;
        ctx.pm.signature=0; assert choice()==null; ctx.pm.signature=-1;
        ctx.sms=PKG; assert choice()==null; ctx.sms=null;
        ctx.calls.dialer=PKG; assert choice()==null; ctx.calls.dialer=null;
        ctx.ime=PKG+"/Editor"; assert choice()==null; ctx.ime=null;
        ctx.pm.home=new ResolveInfo(); ctx.pm.home.activityInfo=info; assert choice()==null; ctx.pm.home=null;
        ctx.dpm.admins=Arrays.asList(new ComponentName()); assert choice()==null; ctx.dpm.admins=null;
        ContactShield.Target stale = choice();
        shield.confirm(stale, () -> false);
        info.lastUpdateTime++;
        shield.confirm(stale, () -> true);
        assert calls==0 && writes==0;

        for(String bad : new String[]{"", "garbage", "No operations.", "READ_CONTACTS: default",
                "READ_CONTACTS: ignore", "READ_CONTACTS: deny", "READ_CONTACTS: foreground", IGNORED,
                "READ_CONTACTS: allow\nREAD_CONTACTS: allow", "READ_CONTACTS: allow\nunexpected",
                "Uid mode: READ_CONTACTS: foreground\nREAD_CONTACTS: allow"}) {
            state=bad; confirm(); assert writes==0 && ctx.prefs.value==null : bad;
        }
        state=INITIAL;
        failAt=calls+1; confirm(); assert writes==0 && ctx.prefs.value==null;
        afterRead=() -> info.lastUpdateTime++; confirm(); assert writes==0;
        afterRead=() -> ctx.pm.granted=-1; confirm(); assert writes==0; ctx.pm.granted=0;
        shield.confirm(choice(), () -> calls==0); assert writes==0;
        ctx.prefs.fail=true; confirm(); assert writes==0; ctx.prefs.fail=false;
        failAt=calls+2; confirm(); assert writes==0 && choice().restore;
        confirm(); assert writes==0 && !choice().restore;
        skipWrite=true; confirm(); assert writes==1 && choice().restore;
        skipWrite=false; confirm(); assert writes==1 && !choice().restore;

        ContactShield.Target once=choice();
        assert confirm().contains("已限制") && writes==2 && choice().restore;
        shield.confirm(once, () -> true); assert writes==2;
        shield = new ContactShield(ctx);
        info.signingInfo.key++; assert choice()==null; info.signingInfo.key--;
        info.firstInstallTime++; assert choice()==null; info.firstInstallTime--;
        info.applicationInfo.uid++; assert choice()==null; info.applicationInfo.uid--;
        ctx.pm.granted=-1; assert choice()==null; ctx.pm.granted=0;
        info.lastUpdateTime++; assert choice().restore;
        state="Uid mode: READ_CONTACTS: ignore\nREAD_CONTACTS: deny";
        confirm(); assert writes==2 && choice().restore;
        state="Uid mode: READ_CONTACTS: ignore";
        assert confirm().contains("已恢复") && writes==3 && !choice().restore;

        failAt=calls+3;
        assert confirm().contains("保留恢复记录") && writes==4 && choice().restore;
        confirm(); assert writes==5 && !choice().restore;
        final int before=calls;
        shield.confirm(choice(), () -> calls==before);
        assert calls==before+1 && writes==5 && !choice().restore;
    }
}
"""

if __name__ == "__main__":
    unittest.main()
