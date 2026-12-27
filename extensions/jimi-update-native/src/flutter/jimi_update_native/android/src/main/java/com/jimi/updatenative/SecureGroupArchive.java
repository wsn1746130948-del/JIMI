package com.jimi.updatenative;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.DatabaseErrorHandler;
import android.database.sqlite.SQLiteDatabase;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyInfo;
import android.security.keystore.KeyProperties;
import java.io.Closeable;
import java.io.File;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Arrays;
import java.util.Collections;
import java.util.Enumeration;
import java.util.HashSet;
import java.util.Set;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.Mac;
import javax.crypto.SecretKey;
import javax.crypto.SecretKeyFactory;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

/**
 * Encrypted local records for one account's current secure-group device identity. The caller
 * opens the archive only after the vault gate has authorized this session. Store attachment
 * keys/references and bounded message records here; large encrypted attachments live on the relay.
 */
final class SecureGroupArchive implements Closeable {
    private static final String PROVIDER = "AndroidKeyStore";
    private static final String HEADER = "header-v1";
    private static final String KEY_UNAVAILABLE = "暂时无法读取原有历史密钥，请解锁手机后重试";
    private static final int MAX_RECORD = 512 * 1024;
    private static final int IV_BYTES = 12;
    // All consumers run in the primary app process. Coordinate reads, writes and destruction
    // across Activity recreation and async background callbacks. No database is held open.
    static final Object LOCK = new Object();
    // SQLite's default corruption handler can delete the DB. In particular, a damaged face
    // enrollment must remain an error on the next open, not become a brand new registration.
    private static final DatabaseErrorHandler KEEP_DAMAGED_ARCHIVE = database -> { };

    interface Keys {
        SecretKey find(String alias) throws GeneralSecurityException, IOException;
        SecretKey create(String alias) throws GeneralSecurityException, IOException;
        void delete(String alias) throws GeneralSecurityException, IOException;
        default Enumeration<String> aliases() throws GeneralSecurityException, IOException {
            return Collections.emptyEnumeration();
        }
        default boolean permanentlyInvalid(SecretKey key) throws GeneralSecurityException { return false; }
    }

    static final Keys KEYSTORE = new Keys() {
        private KeyStore load() throws GeneralSecurityException, IOException {
            KeyStore store = KeyStore.getInstance(PROVIDER);
            store.load(null);
            return store;
        }

        public SecretKey find(String alias) throws GeneralSecurityException, IOException {
            return (SecretKey) load().getKey(alias, null);
        }

        public SecretKey create(String alias) throws GeneralSecurityException {
            KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER);
            generator.init(new KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT
                    | KeyProperties.PURPOSE_DECRYPT).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build());
            SecretKey key = generator.generateKey();
            KeyInfo info = (KeyInfo) SecretKeyFactory.getInstance(key.getAlgorithm(), PROVIDER)
                    .getKeySpec(key, KeyInfo.class);
            if (!info.isInsideSecureHardware())
                throw new GeneralSecurityException("设备无法提供硬件保护的加密群密钥");
            return key;
        }

        public void delete(String alias) throws GeneralSecurityException, IOException {
            KeyStore store = load();
            if (store.containsAlias(alias)) store.deleteEntry(alias);
        }
        public Enumeration<String> aliases() throws GeneralSecurityException, IOException {
            return load().aliases();
        }
        public boolean permanentlyInvalid(SecretKey key) throws GeneralSecurityException {
            try {
                Cipher.getInstance("AES/GCM/NoPadding").init(Cipher.ENCRYPT_MODE, key);
                return false;
            } catch (android.security.keystore.KeyPermanentlyInvalidatedException permanent) {
                return true;
            }
        }
    };

    private final File file;
    private final String alias;
    private final Keys keys;
    private final String account;
    private byte[] indexKey;

    private SecureGroupArchive(File root, String account, Keys keys, boolean enrollment)
            throws GeneralSecurityException {
        this(root, account, keys, enrollment, "");
    }

    private SecureGroupArchive(File root, String account, Keys keys, boolean enrollment, String suffix)
            throws GeneralSecurityException {
        if (account == null || account.trim().isEmpty() || account.length() > 256)
            throw new IllegalArgumentException("缺少加密群账号标识");
        if (root == null || !root.isDirectory())
            throw new IllegalStateException("无法访问应用的独立存储");
        // 文件名和 Keystore 别名按相同的作用域派生。更新 APK 时要保持命名规则与调用方传入的
        // 标识稳定，否则原文件和密钥仍在，却会被当作全新的归档。改格式前先准备兼容读取路径。
        String id = hex(MessageDigest.getInstance("SHA-256").digest(bytes(account)));
        this.account = account;
        file = new File(root, (enrollment ? "sg-face-" : "sg-") + id + suffix + ".db");
        alias = (enrollment ? "jimi.secure-group.enrollment.v1." : "jimi.secure-group.archive.v1.") + id + suffix;
        this.keys = keys;
    }

    static SecureGroupArchive open(Context context, String account)
            throws IOException, GeneralSecurityException {
        return open(context.getNoBackupFilesDir(), account, KEYSTORE);
    }

    /** The local face template survives ordinary logout and cannot unlock any chat record. */
    static SecureGroupArchive openEnrollment(Context context, String account)
            throws IOException, GeneralSecurityException {
        return open(context.getNoBackupFilesDir(), account, KEYSTORE, true);
    }

    static SecureGroupArchive open(File root, String account, Keys keys)
            throws IOException, GeneralSecurityException {
        return open(root, account, keys, false);
    }

    static SecureGroupArchive open(File root, String account, Keys keys, boolean enrollment)
            throws IOException, GeneralSecurityException {
        return initialize(new SecureGroupArchive(root, account, keys, enrollment));
    }

    // 待处理邀请和已加入的群使用不同后缀，即使群标识相同也各有独立的文件和密钥。
    // 查询已有数据用 existingChild，避免一次只读检查在本机新建空归档。
    private static String suffix(String gid, boolean pending) {
        if (gid == null || !gid.matches("[0-9a-f]{32}")) throw new IllegalArgumentException("群号无效");
        return (pending ? "-offer-" : "-room-") + gid;
    }

    SecureGroupArchive child(String gid, boolean pending) throws IOException, GeneralSecurityException {
        return child(gid,pending,true);
    }

    SecureGroupArchive existingChild(String gid, boolean pending) throws IOException, GeneralSecurityException {
        return child(gid,pending,false);
    }

    private SecureGroupArchive child(String gid, boolean pending,boolean create) throws IOException, GeneralSecurityException {
        synchronized (LOCK) {
            index("child");
            try (SQLiteDatabase db = database()) { currentKey(db); }
            SecureGroupArchive child=new SecureGroupArchive(file.getParentFile(), account, keys, false, suffix(gid,pending));
            return !create && !child.file.exists()?null:initialize(child);
        }
    }

    private static SecureGroupArchive initialize(SecureGroupArchive archive)
            throws IOException, GeneralSecurityException {
        synchronized (LOCK) {
            Keys keys = archive.keys;
            // 首次创建只应发生在文件和密钥都不存在时。文件还在却暂时拿不到密钥时必须报错，
            // 不能创建新密钥覆盖旧绑定。反向缺失也要交给上层处理，避免把损坏误认成首次使用。
            if (archive.file.exists()) {
                SecretKey key = keys.find(archive.alias);
                if (key == null) throw new GeneralSecurityException(KEY_UNAVAILABLE);
                try (SQLiteDatabase db = archive.database()) {
                    archive.indexKey = archive.readIndexKey(db, key);
                }
            } else {
                // An enrolled device whose file disappeared must not silently replace its binding.
                if (keys.find(archive.alias) != null)
                    throw new GeneralSecurityException("本机加密数据缺失，无法重新创建绑定");
                try {
                    SecretKey key = keys.create(archive.alias);
                    try (SQLiteDatabase db = SQLiteDatabase.openDatabase(archive.file.getAbsolutePath(), null,
                            SQLiteDatabase.CREATE_IF_NECESSARY, KEEP_DAMAGED_ARCHIVE)) {
                        db.beginTransaction();
                        try {
                            db.execSQL("CREATE TABLE records (id TEXT PRIMARY KEY, data BLOB NOT NULL)");
                            archive.indexKey = new byte[32];
                            new SecureRandom().nextBytes(archive.indexKey);
                            write(db, HEADER, archive.seal(key, HEADER, archive.indexKey));
                            db.setTransactionSuccessful();
                        } finally {
                            db.endTransaction();
                        }
                    }
                } catch (GeneralSecurityException | IOException | RuntimeException failure) {
                    archive.close();
                    archive.destroy();
                    throw failure;
                }
            }
            return archive;
        }
    }

    static void erase(Context context, String account) throws IOException, GeneralSecurityException {
        erase(context.getNoBackupFilesDir(), account, KEYSTORE);
    }

    static void erase(File root, String account, Keys keys) throws IOException, GeneralSecurityException {
        synchronized (LOCK) {
            SecureGroupArchive login = new SecureGroupArchive(root, account, keys, false);
            Set<String> children = login.scopes(true);
            children.add("");
            // Account logout must not be blocked by an unlink failure, and an
            // inaccessible file must never prevent deletion of the other keys.
            IOException failure = null;
            for (String child : children) {
                try { keys.delete(login.alias + child); }
                catch (GeneralSecurityException | IOException error) { failure = new IOException("无法销毁加密群密钥", error); }
            }
            if (failure != null) throw failure;
            for (String child : children) {
                if (keys.find(login.alias + child) != null)
                    throw new GeneralSecurityException("密钥清除尚未完成");
            }
            String filename = login.file.getName();
            SecureGroupResidue.unlinkErased(root, filename.substring("sg-".length(), filename.length()-".db".length()), keys);
        }
    }

    // 这里将传入的成员关系列表视为完整结果，缺席的已加入群会被清理。调用方遇到网络错误
    // 或只收到部分列表时不能用空集合替代。待处理邀请由独立流程维护。
    static boolean reconcile(Context context, String account, Set<String> membership)
            throws IOException, GeneralSecurityException {
        synchronized (LOCK) {
            return new SecureGroupArchive(context.getNoBackupFilesDir(),account,KEYSTORE,false)
                    .purgeMissing(membership,false);
        }
    }

    private boolean purgeMissing(Set<String> active, boolean includeOffers) throws IOException, GeneralSecurityException {
        boolean removed = false;
        for (String scope : scopes(includeOffers)) {
            if (active.contains(scope.substring(scope.length()-32))) continue;
            new SecureGroupArchive(file.getParentFile(),account,keys,false,scope).destroy();
            removed = true;
        }
        return removed;
    }

    static Set<String> groupIds(Context context,String account,boolean includeOffers)
            throws IOException, GeneralSecurityException {
        synchronized (LOCK) {
            SecureGroupArchive login = new SecureGroupArchive(context.getNoBackupFilesDir(),account,KEYSTORE,false);
            Set<String> ids = new HashSet<>();
            for (String scope:login.scopes(includeOffers)) ids.add(scope.substring(scope.length()-32));
            return ids;
        }
    }

    // 清理时合并磁盘文件和 Keystore 别名。上一次删除可能只完成了一半，单查一侧会遗漏
    // 残余数据。最后按完整后缀格式过滤，避免误处理其他作用域。
    private Set<String> scopes(boolean includeOffers) throws IOException, GeneralSecurityException {
        Set<String> scopes = new HashSet<>();
        String prefix = file.getName().replaceFirst("\\.db$", "");
        String[] files = file.getParentFile().list();
        if (files == null) throw new IOException("无法读取加密群存储");
        for (String name : files)
            if (name.startsWith(prefix) && name.endsWith(".db"))
                scopes.add(name.substring(prefix.length(),name.length()-3));
        Enumeration<String> aliases = keys.aliases();
        while (aliases.hasMoreElements()) {
            String name = aliases.nextElement();
            if (name.startsWith(alias)) scopes.add(name.substring(alias.length()));
        }
        scopes.removeIf(s -> !s.matches(includeOffers ? "-(room|offer)-[0-9a-f]{32}" : "-room-[0-9a-f]{32}"));
        return scopes;
    }

    static void purge(Context context,String account,String gid) throws IOException, GeneralSecurityException {
        synchronized (LOCK) {
            for (boolean pending : new boolean[]{false,true})
                new SecureGroupArchive(context.getNoBackupFilesDir(),account,KEYSTORE,false,suffix(gid,pending)).destroy();
        }
    }

    private void destroy() throws IOException, GeneralSecurityException {
        // Delete the only decryption key first. A crash during file removal leaves ciphertext.
        keys.delete(alias);
        if (file.exists() && !SQLiteDatabase.deleteDatabase(file))
            throw new IOException("本机密钥已销毁，剩余密文清理失败");
    }

    private SQLiteDatabase database() {
        return SQLiteDatabase.openDatabase(file.getAbsolutePath(), null, SQLiteDatabase.OPEN_READWRITE,
                KEEP_DAMAGED_ARCHIVE);
    }

    void put(String recordId, byte[] plaintext) throws GeneralSecurityException, IOException {
        save(recordId, plaintext, false);
    }

    /** Enrollment and other immutable records use this operation to prevent accidental replacement. */
    boolean putIfAbsent(String recordId, byte[] plaintext) throws GeneralSecurityException, IOException {
        return save(recordId, plaintext, true);
    }

    private boolean save(String recordId, byte[] plaintext, boolean onlyIfNew)
            throws GeneralSecurityException, IOException {
        if (plaintext == null || plaintext.length > MAX_RECORD)
            throw new IllegalArgumentException("加密群本地记录超过大小限制");
        synchronized (LOCK) {
            String id = index(recordId);
            try (SQLiteDatabase db = database()) {
                SecretKey key = currentKey(db);
                if (onlyIfNew && read(db, id) != null) return false;
                write(db, id, seal(key, id, plaintext));
                return true;
            }
        }
    }

    byte[] get(String recordId) throws GeneralSecurityException, IOException {
        synchronized (LOCK) {
            String id = index(recordId);
            try (SQLiteDatabase db = database()) {
                SecretKey key = currentKey(db);
                byte[] record = read(db, id);
                return record == null ? null : unseal(key, id, record);
            }
        }
    }

    void remove(String recordId) throws GeneralSecurityException, IOException {
        synchronized (LOCK) {
            String id = index(recordId);
            try (SQLiteDatabase db = database()) {
                currentKey(db);
                db.delete("records", "id=?", new String[]{id});
            }
        }
    }

    private String index(String recordId) throws GeneralSecurityException {
        if (indexKey == null || !file.isFile()) throw new GeneralSecurityException("加密群已锁定");
        if (recordId == null || recordId.isEmpty() || recordId.length() > 1024)
            throw new IllegalArgumentException("无效的加密群记录标识");
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(indexKey, "HmacSHA256"));
        return hex(mac.doFinal(bytes(recordId)));
    }

    private SecretKey currentKey(SQLiteDatabase db) throws GeneralSecurityException, IOException {
        SecretKey key = keys.find(alias);
        if (key == null) throw new GeneralSecurityException(KEY_UNAVAILABLE);
        // An old callback must not write after logout and re-enrolment of the same account.
        byte[] current = readIndexKey(db, key);
        try {
            if (!MessageDigest.isEqual(indexKey, current)) throw new GeneralSecurityException("旧会话已失效");
        } finally {
            Arrays.fill(current, (byte) 0);
        }
        return key;
    }

    private byte[] readIndexKey(SQLiteDatabase db, SecretKey key) throws GeneralSecurityException {
        byte[] index = unseal(key, HEADER, read(db, HEADER));
        if (index.length != 32) throw new GeneralSecurityException("加密群归档格式错误");
        return index;
    }

    private static byte[] read(SQLiteDatabase db, String id) {
        try (Cursor row = db.rawQuery("SELECT data FROM records WHERE id=?", new String[]{id})) {
            return row.moveToFirst() ? row.getBlob(0) : null;
        }
    }

    private static void write(SQLiteDatabase db, String id, byte[] ciphertext) {
        ContentValues values = new ContentValues();
        values.put("id", id);
        values.put("data", ciphertext);
        if (db.replaceOrThrow("records", null, values) < 0) throw new IllegalStateException("无法保存加密群记录");
    }

    private byte[] seal(SecretKey key, String id, byte[] data) throws GeneralSecurityException {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, key);
        cipher.updateAAD(bytes(alias + "/" + id));
        byte[] iv = cipher.getIV();
        if (iv.length != IV_BYTES) throw new GeneralSecurityException("不支持的密钥参数");
        byte[] output = Arrays.copyOf(iv, IV_BYTES + cipher.getOutputSize(data.length));
        cipher.doFinal(data, 0, data.length, output, IV_BYTES);
        return output;
    }

    private byte[] unseal(SecretKey key, String id, byte[] record) throws GeneralSecurityException {
        if (record == null || record.length < IV_BYTES + 16 || record.length > MAX_RECORD + IV_BYTES + 16)
            throw new GeneralSecurityException("加密群记录损坏");
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, key, new GCMParameterSpec(128, record, 0, IV_BYTES));
        cipher.updateAAD(bytes(alias + "/" + id));
        return cipher.doFinal(record, IV_BYTES, record.length - IV_BYTES);
    }

    private static String hex(byte[] data) {
        char[] out = new char[data.length * 2];
        String digits = "0123456789abcdef";
        for (int i = 0; i < data.length; i++) {
            out[i * 2] = digits.charAt((data[i] & 255) >>> 4);
            out[i * 2 + 1] = digits.charAt(data[i] & 15);
        }
        return new String(out);
    }

    private static byte[] bytes(String value) {
        return value.getBytes(StandardCharsets.UTF_8);
    }

    // 关闭归档只清空当前实例在内存中的索引密钥，下一次可以重新打开。
    // 注销整个登录范围用 erase，移除特定群用 purge，不能在页面销毁时直接调用这两者。
    @Override public void close() {
        synchronized (LOCK) {
            if (indexKey != null) Arrays.fill(indexKey, (byte) 0);
            indexKey = null;
        }
    }
}
