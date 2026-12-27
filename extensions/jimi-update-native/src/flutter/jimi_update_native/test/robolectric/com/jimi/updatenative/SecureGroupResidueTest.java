package com.jimi.updatenative;

import static org.junit.Assert.*;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.*;
import javax.crypto.SecretKey;
import javax.crypto.spec.SecretKeySpec;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

public class SecureGroupResidueTest {
    @Rule public final TemporaryFolder tmp = new TemporaryFolder();
    private final Map<String,SecretKey> keys = new HashMap<>();
    private final SecureGroupArchive.Keys provider = new SecureGroupArchive.Keys() {
        public SecretKey find(String alias) { return keys.get(alias); }
        public SecretKey create(String alias) { throw new AssertionError(); }
        public void delete(String alias) { throw new AssertionError("residue cleanup deleted a key"); }
        public Enumeration<String> aliases() { return Collections.enumeration(keys.keySet()); }
    };
    private static String hash(String s) throws Exception {
        return java.util.HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8)));
    }
    private File bytes(String file, int count) throws IOException {
        File f = new File(tmp.getRoot(), file);
        Files.write(f.toPath(), new byte[count]);
        return f;
    }
    @Test public void existingDeviceAliasOrLoginEvidencePreventsKeyReplacement() throws Exception {
        String scope = hash("same login"), owner = hash("owner"), fresh = hash("new login");
        java.security.KeyStore store = java.security.KeyStore.getInstance("JCEKS");
        store.load(null, null);
        assertTrue(SecureGroupWire.needsDeviceKey(store, tmp.getRoot(), scope, true));
        File history = bytes("sg-" + hash(scope) + "-room-" + "b".repeat(32) + ".db", 32);
        assertEquals("device_key_unavailable", assertThrows(SecureGroupWire.Failure.class,
                () -> SecureGroupWire.needsDeviceKey(store, tmp.getRoot(), scope, true)).reason);
        assertTrue(history.exists());
        assertTrue(SecureGroupWire.needsDeviceKey(store, tmp.getRoot(), fresh, true));
        Files.delete(history.toPath());
        SecureGroupResidue.remember(tmp.getRoot(), owner, scope);
        assertThrows(SecureGroupWire.Failure.class, () -> SecureGroupWire.needsDeviceKey(store, tmp.getRoot(), scope, true));
        // Simulate the system making the original alias accessible again.
        store.setKeyEntry("jimi.securegroups.device." + scope,
                new SecretKeySpec(new byte[32], "AES"), "fixture".toCharArray(), null);
        assertFalse(SecureGroupWire.needsDeviceKey(store, tmp.getRoot(), scope, true));
    }

    @Test public void previouslyMissingUidKeepsOnlyThisLoginsOriginalOwner() throws Exception {
        String owner = hash("account:uid"), oldOwner = hash("account:"), scope = hash("original scope");
        String otherScope = hash("different old login"), fresh = hash("fresh scope"), unrelated = hash("other:");
        SecureGroupResidue.remember(tmp.getRoot(), oldOwner, scope);
        SecureGroupResidue.remember(tmp.getRoot(), oldOwner, otherScope);
        assertEquals(oldOwner, SecureGroupResidue.remember(tmp.getRoot(), owner, scope, oldOwner));
        assertEquals(owner, SecureGroupResidue.remember(tmp.getRoot(), owner, fresh, oldOwner));
        assertThrows(IOException.class, () -> SecureGroupResidue.remember(tmp.getRoot(), owner, scope, unrelated));
        File residual = bytes("sg-" + hash(scope) + ".db", 19);
        File other = bytes("sg-" + hash(otherScope) + ".db", 33);
        assertEquals(0L, SecureGroupResidue.inspect(tmp.getRoot(), owner, null, provider, scope, unrelated).get("bytes"));
        Map<String,Object> measured = SecureGroupResidue.inspect(tmp.getRoot(), owner, null, provider, scope, oldOwner);
        assertEquals(19L, measured.get("bytes"));
        SecureGroupResidue.inspect(tmp.getRoot(), owner, (String) measured.get("ticket"), provider, scope, oldOwner);
        assertFalse(residual.exists());
        assertTrue(other.exists());
    }
    @Test public void onlyOwnerAndOnlyMissingKeyAndExactMeasurement() throws Exception {
        String owner = hash("account1"), oldScope = hash("old-login"), other = hash("account2"), otherScope = hash("other-login");
        SecureGroupResidue.remember(tmp.getRoot(), owner, oldScope);
        SecureGroupResidue.remember(tmp.getRoot(), other, otherScope);
        assertThrows(IOException.class, () -> SecureGroupResidue.remember(tmp.getRoot(), other, oldScope));
        String id = hash(oldScope), prefix = "sg-" + id;
        File orphan = bytes(prefix+".db", 13), side = bytes(prefix+".db-wal", 7);
        String room = "-room-" + "a".repeat(32);
        File current = bytes(prefix+room+".db", 9), face = bytes("sg-face-"+id+".db", 17);
        File stranger = bytes("sg-"+hash(otherScope)+".db", 99), ordinary = bytes("other.db",100);
        keys.put("jimi.secure-group.archive.v1." + id + room, new SecretKeySpec(new byte[32], "AES"));
        Map<String,Object> seen = SecureGroupResidue.inspect(tmp.getRoot(), owner, null, provider);
        assertEquals(20L, seen.get("bytes"));
        Files.write(side.toPath(), new byte[8]);
        Map<String,Object> changed = SecureGroupResidue.inspect(tmp.getRoot(), owner,(String)seen.get("ticket"), provider);
        assertEquals(Boolean.TRUE, changed.get("changed"));
        assertTrue(orphan.exists());
        Map<String,Object> done = SecureGroupResidue.inspect(tmp.getRoot(), owner,(String)changed.get("ticket"), provider);
        assertEquals(21L, done.get("removed"));
        assertEquals(0L, done.get("bytes"));
        assertFalse(orphan.exists());
        assertFalse(side.exists());
        for (File safe : List.of(current, face, stranger, ordinary)) assertTrue(safe.exists());
    }
    @Test public void temporarilyUnavailableKeyStoreCannotCountOrDelete() throws Exception {
        String owner = hash("owner"), scope = hash("session");
        SecureGroupResidue.remember(tmp.getRoot(), owner, scope);
        File f = bytes("sg-"+hash(scope)+".db-shm", 17);
        SecureGroupArchive.Keys unavailable = new SecureGroupArchive.Keys() {
            public SecretKey find(String alias) throws IOException { throw new IOException("locked"); }
            public SecretKey create(String alias) { throw new AssertionError(); }
            public void delete(String alias) { throw new AssertionError(); }
        };
        assertThrows(IOException.class, () -> SecureGroupResidue.inspect(tmp.getRoot(), owner, null, unavailable));
        assertTrue(f.exists());
    }
}
