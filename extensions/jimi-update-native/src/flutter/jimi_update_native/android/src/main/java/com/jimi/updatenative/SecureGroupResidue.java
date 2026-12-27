package com.jimi.updatenative;

import android.content.Context;
import android.os.UserManager;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.BasicFileAttributes;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Local-only cleanup for ciphertext whose exact archive key is confirmed absent.
 * The owner index contains only salted login-scope hashes and account hashes. */
final class SecureGroupResidue {
    private static final Pattern ARCHIVE = Pattern.compile("sg-([0-9a-f]{64})((?:-(?:room|offer)-[0-9a-f]{32})?)\\.db(?:-wal|-shm|-journal)?");
    private static final String ALIAS = "jimi.secure-group.archive.v1.";
    private static final String INDEX = "secure-group-owners";
    private static final String WITNESS = "jimi.secure-group.keystore-witness.v1";

    static String remember(Context context, String owner, String scope, String legacyOwner) throws Exception {
        synchronized (SecureGroupArchive.LOCK) {
            if (SecureGroupArchive.KEYSTORE.find(WITNESS) == null) SecureGroupArchive.KEYSTORE.create(WITNESS);
            return remember(context.getNoBackupFilesDir(), owner, scope, legacyOwner);
        }
    }

    private static String hex(byte[] bytes) {
        StringBuilder value = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) value.append(String.format(Locale.ROOT, "%02x", b & 255));
        return value.toString();
    }

    private static String scopeHash(String scope) throws Exception {
        if (scope == null || !scope.matches("[0-9a-f]{64}")) throw new IOException();
        return hex(MessageDigest.getInstance("SHA-256").digest(scope.getBytes(StandardCharsets.UTF_8)));
    }

    /** An existing login must retain its device identity across process restarts and APK updates. */
    static boolean hasLoginState(File root, String scope) throws Exception {
        String id = scopeHash(scope);
        synchronized (SecureGroupArchive.LOCK) {
            if (!Files.notExists(new File(new File(root, INDEX), id).toPath(), LinkOption.NOFOLLOW_LINKS))
                return true;
            String[] files = root.list();
            if (files == null) throw new IOException();
            for (String file : files) {
                Matcher match = ARCHIVE.matcher(file);
                if (match.matches() && id.equals(match.group(1))) return true;
            }
            return false;
        }
    }

    static void remember(File root, String owner, String scope) throws Exception {
        remember(root, owner, scope, null);
    }

    static String remember(File root, String owner, String scope, String legacyOwner) throws Exception {
        if (owner == null || !owner.matches("[0-9a-f]{64}")) throw new IOException();
        String id = scopeHash(scope);
        synchronized (SecureGroupArchive.LOCK) {
            File index = new File(root, INDEX);
            if ((!index.isDirectory() && !index.mkdir()) || Files.isSymbolicLink(index.toPath())) throw new IOException();
            File marker = new File(index, id);
            try {
                Files.write(marker.toPath(), owner.getBytes(StandardCharsets.US_ASCII), StandardOpenOption.CREATE_NEW);
            } catch (FileAlreadyExistsException exists) {
                if (owns(marker, owner)) return owner;
                // Older installs could enroll before the server populated the account UID.
                // Reuse that exact face-template owner only for the original random login scope.
                if (legacyOwner != null && legacyOwner.matches("[0-9a-f]{64}") && owns(marker, legacyOwner))
                    return legacyOwner;
                throw new IOException();
            }
            return owner;
        }
    }

    private static boolean owns(File marker, String owner) throws IOException {
        return Files.isRegularFile(marker.toPath(), LinkOption.NOFOLLOW_LINKS) && marker.length() == 64
                && Arrays.equals(Files.readAllBytes(marker.toPath()), owner.getBytes(StandardCharsets.US_ASCII));
    }

    private static final class Scan {
        final List<File> files = new ArrayList<>();
        long bytes;
        String token;
    }

    private static Scan scan(File root, Set<String> scopes, SecureGroupArchive.Keys keys) throws IOException, GeneralSecurityException {
        if (scopes.isEmpty()) {
            Scan empty = new Scan();
            empty.token = hex(MessageDigest.getInstance("SHA-256").digest());
            return empty;
        }
        Set<String> aliases = new HashSet<>(Collections.list(keys.aliases()));
        Map<String,Boolean> lost = new HashMap<>();
        Scan out = new Scan();
        MessageDigest fingerprint = MessageDigest.getInstance("SHA-256");
        File[] entries = root.listFiles();
        if (entries == null) throw new IOException();
        Arrays.sort(entries);
        for (File f : entries) {
            Matcher m = ARCHIVE.matcher(f.getName());
            if (!m.matches() || !scopes.contains(m.group(1))) continue;
            String alias = ALIAS + m.group(1) + m.group(2);
            if (!lost.containsKey(alias)) {
                javax.crypto.SecretKey key = keys.find(alias);
                lost.put(alias, key == null ? !aliases.contains(alias) : keys.permanentlyInvalid(key));
            }
            if (!lost.get(alias)) continue;
            BasicFileAttributes attrs = Files.readAttributes(f.toPath(), BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS);
            if (!attrs.isRegularFile()) continue;
            out.files.add(f);
            out.bytes += attrs.size();
            String detail = f.getName() + ":" + attrs.size() + ":" + attrs.lastModifiedTime() + ":" + attrs.fileKey() + "\n";
            fingerprint.update(detail.getBytes(StandardCharsets.US_ASCII));
        }
        out.token = hex(fingerprint.digest());
        return out;
    }

    /** Logout already destroyed every archive key; residual ciphertext is removed best effort. */
    static void unlinkErased(File root, String scopeHash, SecureGroupArchive.Keys keys) {
        try {
            Scan matching = scan(root, Collections.singleton(scopeHash), keys);
            for (File f : matching.files) {
                try { Files.deleteIfExists(f.toPath()); } catch (IOException ignored) { }
            }
            if (scan(root, Collections.singleton(scopeHash), keys).files.isEmpty())
                Files.deleteIfExists(new File(new File(root, INDEX), scopeHash).toPath());
        } catch (IOException | GeneralSecurityException ignored) {
            // Marker stays for an owner-scoped rescan at next successful login.
        }
    }

    static Map<String,Object> inspect(Context context, String owner, String confirmed,
                                      String loginScope, String legacyOwner) throws Exception {
        UserManager users = context.getSystemService(UserManager.class);
        if (users == null || !users.isUserUnlocked()) throw new IOException();
        if (new File(context.getNoBackupFilesDir(), INDEX).isDirectory() && (
                !Collections.list(SecureGroupArchive.KEYSTORE.aliases()).contains(WITNESS)
                || SecureGroupArchive.KEYSTORE.find(WITNESS) == null)) throw new IOException();
        return inspect(context.getNoBackupFilesDir(), owner, confirmed, SecureGroupArchive.KEYSTORE,
                loginScope, legacyOwner);
    }

    static Map<String,Object> inspect(File root, String owner, String confirmed, SecureGroupArchive.Keys keys) throws Exception {
        return inspect(root, owner, confirmed, keys, null, null);
    }

    static Map<String,Object> inspect(File root, String owner, String confirmed, SecureGroupArchive.Keys keys,
                                      String loginScope, String legacyOwner) throws Exception {
        if (owner == null || !owner.matches("[0-9a-f]{64}")) throw new IOException();
        String legacyScope = loginScope != null && legacyOwner != null && legacyOwner.matches("[0-9a-f]{64}")
                ? scopeHash(loginScope) : null;
        synchronized (SecureGroupArchive.LOCK) {
            Set<String> scopes = new HashSet<>();
            File index = new File(root, INDEX);
            if (index.exists()) {
                if (Files.isSymbolicLink(index.toPath())) throw new IOException();
                File[] markers = index.listFiles();
                if (markers == null) throw new IOException();
                for (File f : markers)
                    if (f.getName().matches("[0-9a-f]{64}") && (owns(f, owner)
                            || (f.getName().equals(legacyScope) && owns(f, legacyOwner)))) scopes.add(f.getName());
            }
            Scan initial = scan(root, scopes, keys);
            boolean changed = confirmed != null && !initial.token.equals(confirmed);
            if (confirmed != null && !changed) {
                for (File f : initial.files) {
                    try { Files.deleteIfExists(f.toPath()); } catch (IOException ignored) { }
                }
            }
            Scan after = confirmed == null || changed ? initial : scan(root, scopes, keys);
            Map<String,Object> result = new HashMap<>();
            result.put("available", true);
            result.put("bytes", after.bytes);
            result.put("ticket", after.token);
            result.put("removed", initial.bytes - after.bytes);
            result.put("changed", changed);
            return result;
        }
    }
}
