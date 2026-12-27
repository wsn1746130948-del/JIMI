package com.jimi.updatenative;

import static org.junit.Assert.*;
import android.database.sqlite.SQLiteDatabase;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.Base64;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.Map;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.Mac;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.json.JSONObject;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.junit.runner.RunWith;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class)
@Config(sdk = 33)
public class SecureGroupArchiveTest {
    @Rule public final TemporaryFolder temp = new TemporaryFolder();
    private final Map<String, SecretKey> keys = new HashMap<>();
    // Android Keystore needs device validation. Exercise real AES-GCM, SQL and filesystem I/O.
    private final SecureGroupArchive.Keys provider = new SecureGroupArchive.Keys() {
        public SecretKey find(String alias) { return keys.get(alias); }
        public SecretKey create(String alias) throws GeneralSecurityException {
            KeyGenerator gen = KeyGenerator.getInstance("AES");
            gen.init(256);
            SecretKey key = gen.generateKey();
            keys.put(alias, key);
            return key;
        }
        public void delete(String alias) { keys.remove(alias); }
    };
    private final byte[] message = "fixture-secret-content".getBytes(StandardCharsets.UTF_8);

    private SecureGroupArchive open(String account) throws Exception {
        return SecureGroupArchive.open(temp.getRoot(), account, provider);
    }

    // Frozen v1 format from the 3.1.0 release. Use an independent writer so a
    // change to both today's archive writer and reader cannot make the test pass.
    private void writeV1(String hash, String suffix, Map<String, byte[]> records) throws Exception {
        String alias = "jimi.secure-group.archive.v1." + hash + suffix;
        SecretKey key = provider.create(alias);
        byte[] index = new byte[32];
        new SecureRandom().nextBytes(index);
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(index, "HmacSHA256"));
        Map<String, byte[]> stored = new HashMap<>();
        stored.put("header-v1", index);
        for (Map.Entry<String, byte[]> record : records.entrySet())
            stored.put(HexFormat.of().formatHex(mac.doFinal(record.getKey().getBytes(StandardCharsets.UTF_8))),
                    record.getValue());
        File path = new File(temp.getRoot(), "sg-" + hash + suffix + ".db");
        try (SQLiteDatabase db = SQLiteDatabase.openOrCreateDatabase(path, null)) {
            db.execSQL("CREATE TABLE records (id TEXT PRIMARY KEY, data BLOB NOT NULL)");
            for (Map.Entry<String, byte[]> record : stored.entrySet()) {
                byte[] iv = new byte[12];
                new SecureRandom().nextBytes(iv);
                Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
                cipher.init(Cipher.ENCRYPT_MODE, key, new GCMParameterSpec(128, iv));
                cipher.updateAAD((alias + "/" + record.getKey()).getBytes(StandardCharsets.UTF_8));
                byte[] encrypted = cipher.doFinal(record.getValue());
                byte[] data = Arrays.copyOf(iv, iv.length + encrypted.length);
                System.arraycopy(encrypted, 0, data, iv.length, encrypted.length);
                db.execSQL("INSERT INTO records VALUES (?,?)", new Object[]{record.getKey(), data});
            }
        }
    }

    @Test public void updatedAppRestoresV1GroupMessagesAndAttachmentWithTheOriginalKeys() throws Exception {
        String scope = "5".repeat(64), owner = "7".repeat(64), gid = "12".repeat(16), blob = "cd".repeat(16);
        String hash = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                .digest(scope.getBytes(StandardCharsets.US_ASCII)));
        SecureGroupMlsTest.Device device = new SecureGroupMlsTest.Device();
        byte[] state = SecureGroupMls.create(HexFormat.of().parseHex(gid), device.key, device::leaf)
                .saveState().encodeTls();
        byte[] fileKey = new byte[32];
        new SecureRandom().nextBytes(fileKey);
        byte[] attachment = SecureGroupFiles.crypt(Cipher.ENCRYPT_MODE, fileKey, gid, blob, 0, 1, message);
        JSONObject room = new JSONObject().put("engine", Base64.getEncoder().encodeToString(state))
                .put("count", 2).put("title", "旧群").put("owner", Base64.getEncoder().encodeToString(device.key));
        JSONObject text = new JSONObject().put("type", "text").put("text", "旧消息");
        JSONObject file = new JSONObject().put("type", "file").put("file", new JSONObject()
                .put("key", Base64.getEncoder().encodeToString(fileKey)).put("blob", blob));
        writeV1(hash, "", Map.of());
        writeV1(hash, "-room-" + gid, Map.of("room/" + gid, room.toString().getBytes(StandardCharsets.UTF_8),
                "msg/" + gid + "/1", text.toString().getBytes(StandardCharsets.UTF_8),
                "msg/" + gid + "/2", file.toString().getBytes(StandardCharsets.UTF_8)));
        SecureGroupResidue.remember(temp.getRoot(), owner, scope);
        Map<String, SecretKey> originalKeys = Map.copyOf(keys);

        try (SecureGroupArchive restored = open(scope)) {
            SecureGroupConversation chat = SecureGroupConversation.load(restored, null, gid);
            assertNotNull(chat);
            try (SecureGroupArchive ignored = chat.archive) {
                assertEquals("旧群", chat.saved.getString("title"));
                assertEquals("旧消息", chat.history(1).getString("text"));
                JSONObject descriptor = chat.history(2).getJSONObject("file");
                assertArrayEquals(message, SecureGroupFiles.crypt(Cipher.DECRYPT_MODE,
                        Base64.getDecoder().decode(descriptor.getString("key")), gid,
                        descriptor.getString("blob"), 0, 1, attachment));
            }
            assertEquals(originalKeys, keys);
            assertEquals(0L, SecureGroupResidue.inspect(temp.getRoot(), owner, null, provider).get("bytes"));
        }
        SecureGroupArchive.erase(temp.getRoot(), scope, provider);
        assertTrue(keys.isEmpty());
        assertFalse(SecureGroupResidue.hasLoginState(temp.getRoot(), scope));
    }

    @Test public void ordinaryLockRestartAndAccountIsolation() throws Exception {
        SecureGroupArchive old = open("alice");
        assertTrue(old.putIfAbsent("secret-label", message));
        assertFalse(old.putIfAbsent("secret-label", new byte[]{1}));
        old.close();
        assertThrows(GeneralSecurityException.class, () -> old.get("secret-label"));
        try (SecureGroupArchive again = open("alice"); SecureGroupArchive bob = open("bob")) {
            assertArrayEquals(message, again.get("secret-label"));
            assertNull(bob.get("secret-label"));
            for (File f : temp.getRoot().listFiles()) {
                String raw = new String(Files.readAllBytes(f.toPath()), StandardCharsets.ISO_8859_1);
                assertFalse(raw.contains("fixture-secret-content"));
                assertFalse(raw.contains("secret-label"));
            }
        }
    }

    @Test public void logoutCannotBeReversedByOldHandleOrSameAccountLogin() throws Exception {
        try (SecureGroupArchive alice = open("alice"); SecureGroupArchive bob = open("bob");
                SecureGroupArchive face = SecureGroupArchive.open(temp.getRoot(), "alice", provider, true)) {
            alice.put("event", message);
            bob.put("another", message);
            face.putIfAbsent("enrolled", new byte[]{3});
            SecureGroupArchive.erase(temp.getRoot(), "alice", provider);
            assertThrows(GeneralSecurityException.class, () -> alice.get("event"));
            try (SecureGroupArchive newAlice = open("alice")) {
                assertNull(newAlice.get("event"));
                assertThrows(GeneralSecurityException.class, () -> alice.put("event", message));
                assertArrayEquals(message, bob.get("another"));
                assertArrayEquals(new byte[]{3}, face.get("enrolled"));
                assertNull(newAlice.get("enrolled"));
            }
        }
    }

    @Test public void copiedDatabaseWithoutOriginalDeviceKeyFailsClosed() throws Exception {
        try (SecureGroupArchive alice = open("alice")) { alice.put("event", message); }
        keys.clear();
        assertThrows(GeneralSecurityException.class, () -> open("alice"));
        assertTrue(keys.isEmpty());
    }

    @Test public void temporarilyUnavailableKeyLeavesArchiveReadableAfterUnlock() throws Exception {
        try (SecureGroupArchive alice = open("alice")) {
            alice.put("event", message);
            File[] files = temp.getRoot().listFiles((dir, name) -> name.endsWith(".db"));
            assertEquals(1, files.length);
            byte[] originalDatabase = Files.readAllBytes(files[0].toPath());
            Map<String, SecretKey> originalKeys = new HashMap<>(keys);
            keys.clear();
            String hint = "暂时无法读取原有历史密钥，请解锁手机后重试";
            assertEquals(hint, assertThrows(GeneralSecurityException.class, () -> open("alice")).getMessage());
            assertEquals(hint, assertThrows(GeneralSecurityException.class, () -> alice.get("event")).getMessage());
            assertTrue(keys.isEmpty());
            assertArrayEquals(originalDatabase, Files.readAllBytes(files[0].toPath()));
            keys.putAll(originalKeys);
            try (SecureGroupArchive restored = open("alice")) {
                assertArrayEquals(message, restored.get("event"));
            }
        }
    }

    @Test public void modifiedCiphertextIsRejected() throws Exception {
        try (SecureGroupArchive alice = open("alice")) {
            alice.put("event", message);
            File[] files = temp.getRoot().listFiles((d, n) -> n.endsWith(".db"));
            assertEquals(1, files.length);
            try (SQLiteDatabase db = SQLiteDatabase.openDatabase(
                    files[0].getAbsolutePath(), null, SQLiteDatabase.OPEN_READWRITE)) {
                db.execSQL("UPDATE records SET data = zeroblob(length(data)) WHERE id != 'header-v1'");
            }
            assertThrows(GeneralSecurityException.class, () -> alice.get("event"));
        }
    }
}
