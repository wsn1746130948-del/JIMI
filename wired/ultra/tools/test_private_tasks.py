"""Verify local task encryption with synthetic data, without reading phone files."""
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "android_src/dev/wired/ultra"


class PrivateTasksTest(unittest.TestCase):
    def test_exclusions_agree_for_cloud_and_transfer(self):
        xml = ROOT / "android_res/xml"
        legacy = ET.parse(xml / "rig_local_backup.xml").getroot()
        modern = ET.parse(xml / "rig_local_transfer.xml").getroot()
        self.assertEqual("full-backup-content", legacy.tag)
        self.assertEqual("data-extraction-rules", modern.tag)

        def rules(node):
            self.assertIsNotNone(node)
            self.assertFalse(node.findall("include"))
            return {(item.attrib["domain"], item.attrib["path"]) for item in node.findall("exclude")}

        paths = rules(legacy)
        self.assertEqual(paths, rules(modern.find("cloud-backup")))
        self.assertEqual(paths, rules(modern.find("device-transfer")))
        self.assertIn(("sharedpref", "wired.ultra.device.tasks.xml"), paths)
        for name in ("rig-panel-avatars", "rig-session", "rig-ai-session", "rig-prompt.tmp",
                     "rig-claim.json", "rig-route.json", "rig-prompt.json"):
            self.assertIn(("file", name), paths)
        for channel in ("ai", "panel"):
            for suffix in ("request.json", "request.json.tmp", "claim.json", "reply.json",
                           "reply.json.tmp", "active", "status.json"):
                self.assertIn(("file", "rig-" + channel + "-" + suffix), paths)
        self.assertFalse(any(path in {"", ".", "/"} or ".." in path for _, path in paths))

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "JDK unavailable")
    def test_android_store_with_jca_cipher_and_in_memory_preferences(self):
        # Only framework/provisioning classes are substituted. The JCE cipher,
        # authenticated framing and production read/verify/write path run as-is.
        folder = ROOT / "build"
        folder.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            src = (NATIVE / "RigPrivateTasks.java").read_text(encoding="utf-8")
            src = re.sub(r"(?m)^import (?:android\..*|java.security.KeyStore|"
                         r"javax.crypto.KeyGenerator|javax.crypto.SecretKeyFactory);$", "", src)
            path = Path(tmp) / "RigPrivateTasks.java"
            path.write_text(src + FRAMEWORK, encoding="utf-8")
            subprocess.run(["javac", "-encoding", "UTF-8", "-d", tmp, str(path),
                            str(NATIVE / "RigTaskEnvelope.java")], check=True)
            subprocess.run(["java", "-ea", "-cp", tmp, "dev.wired.ultra.Probe"], check=True)


FRAMEWORK = r"""
class Context {
    static final int MODE_PRIVATE = 0;
    final SharedPreferences prefs = new SharedPreferences();
    final KeyguardManager guard = new KeyguardManager();
    final DevicePolicyManager policy = new DevicePolicyManager();
    SharedPreferences getSharedPreferences(String name, int mode) {
        assert "wired.ultra.device.tasks".equals(name) && mode == MODE_PRIVATE;
        return prefs;
    }
    <T> T getSystemService(Class<T> type) {
        return type.cast(type == KeyguardManager.class ? guard : policy);
    }
}
class Build {
    static class VERSION { static int SDK_INT = 33; static String SECURITY_PATCH = "2024-01-05"; }
}
class SharedPreferences {
    String value, next;
    int writes;
    String getString(String field, String fallback) {
        assert "tasks".equals(field);
        return value == null ? fallback : value;
    }
    SharedPreferences edit() { return this; }
    SharedPreferences putString(String field, String v) {
        assert "tasks".equals(field) && v.startsWith(RigTaskEnvelope.PREFIX);
        next = v;
        return this;
    }
    boolean commit() { writes++; value = next; return true; }
}
class KeyguardManager {
    boolean locked;
    boolean isKeyguardLocked() { return locked; }
    boolean isDeviceLocked() { return locked; }
    boolean isDeviceSecure() { return true; }
}
class DevicePolicyManager {
    static final int ENCRYPTION_STATUS_ACTIVE_PER_USER = 5, ENCRYPTION_STATUS_ACTIVE = 3,
       ENCRYPTION_STATUS_ACTIVE_DEFAULT_KEY = 4, ENCRYPTION_STATUS_INACTIVE = 1;
    int getStorageEncryptionStatus() { return 5; }
}
class KeyProperties {
    static final String KEY_ALGORITHM_AES = "AES", BLOCK_MODE_GCM = "GCM",
       ENCRYPTION_PADDING_NONE = "NoPadding";
    static final int SECURITY_LEVEL_STRONGBOX = 2, SECURITY_LEVEL_TRUSTED_ENVIRONMENT = 1,
       SECURITY_LEVEL_SOFTWARE = 0, PURPOSE_ENCRYPT = 1, PURPOSE_DECRYPT = 2;
}
class KeyStore {
    static SecretKey secret;
    static KeyStore getInstance(String name) { assert "AndroidKeyStore".equals(name); return new KeyStore(); }
    void load(Object unused) {}
    boolean containsAlias(String name) { return secret != null; }
    SecretKey getKey(String name, Object password) { return secret; }
}
class KeyGenParameterSpec {
    static class Builder {
        Builder(String name, int usage) { assert name.equals("dev.wired.jimirig.tasks.v1") && usage == 3; }
        Builder setKeySize(int bits) { assert bits == 256; return this; }
        Builder setBlockModes(String mode) { assert mode.equals("GCM"); return this; }
        Builder setEncryptionPaddings(String padding) { assert padding.equals("NoPadding"); return this; }
        Builder setRandomizedEncryptionRequired(boolean fresh) { assert fresh; return this; }
        Builder build() { return this; }
    }
}
class KeyGenerator {
    static KeyGenerator getInstance(String algo, String store) {
        assert algo.equals("AES") && store.equals("AndroidKeyStore");
        return new KeyGenerator();
    }
    void init(KeyGenParameterSpec.Builder spec) {}
    SecretKey generateKey() throws GeneralSecurityException {
        javax.crypto.KeyGenerator gen = javax.crypto.KeyGenerator.getInstance("AES");
        gen.init(256);
        return KeyStore.secret = gen.generateKey();
    }
}
class SecretKeyFactory {
    static SecretKeyFactory getInstance(String algorithm, String store) { return new SecretKeyFactory(); }
    KeyInfo getKeySpec(SecretKey key, Class<?> type) { return new KeyInfo(); }
}
class KeyInfo {
    int getSecurityLevel() { return 0; }
    boolean isInsideSecureHardware() { return false; }
}
class Probe {
    interface Checked { void run() throws Exception; }
    static void reject(Checked action) throws Exception {
        try { action.run(); throw new AssertionError("invalid data accepted"); }
        catch (GeneralSecurityException expected) {}
    }
    public static void main(String[] args) throws Exception {
        String legacy = "[{\"text\":\"示例🌙\",\"done\":false}]";
        Context app = new Context();
        SharedPreferences prefs = app.prefs;
        RigPrivateTasks tasks = new RigPrivateTasks(app);
        assert tasks.read().equals("[]");
        assert KeyStore.secret == null;
        assert tasks.inspect(app).get("tasks").equals("empty");
        prefs.value = legacy;
        assert tasks.read().equals(legacy);
        Map<String,Object> state = tasks.inspect(app);
        assert state.get("tasks").equals("legacy") && state.get("disk").equals("perUser");
        assert state.get("key").equals("software") && !state.toString().contains("示例");
        assert prefs.writes == 0 && prefs.value.equals(legacy);
        assert tasks.write(legacy);
        String first = prefs.value;
        assert !first.contains("示例");
        assert tasks.read().equals(legacy);
        assert tasks.write(legacy) && !first.equals(prefs.value);
        assert tasks.inspect(app).get("tasks").equals("sealed");
        assert new RigPrivateTasks(app).read().equals(legacy);
        assert prefs.writes == 2;
        app.guard.locked = true;
        reject(() -> tasks.read());
        reject(() -> tasks.write("[]"));
        app.guard.locked = false;
        SecretKey original = KeyStore.secret;
        KeyStore.secret = null;
        reject(() -> tasks.read());
        reject(() -> tasks.write("[]"));
        assert tasks.inspect(app).get("key").equals("unavailable");
        assert KeyStore.secret == null && prefs.writes == 2;
        new KeyGenerator().generateKey();
        reject(() -> tasks.read());
        KeyStore.secret = original;
        String prefix = RigTaskEnvelope.PREFIX;
        byte[] frame = java.util.Base64.getDecoder().decode(first.substring(prefix.length()));
        for (int off : new int[]{0, 12, frame.length - 1}) {
            byte[] copy = frame.clone();
            copy[off] ^= 1;
            prefs.value = prefix + java.util.Base64.getEncoder().encodeToString(copy);
            reject(() -> tasks.read());
            assert tasks.inspect(app).get("key").equals("unavailable");
        }
        for (String bad : new String[]{"", "future", prefix + "$", first.substring(0,first.length()-4)}) {
            prefs.value = bad;
            reject(() -> tasks.read());
        }
        reject(() -> RigTaskEnvelope.seal(original, "x".repeat(262145)));
        assert prefs.writes == 2;
    }
}
"""
