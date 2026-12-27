package dev.wired.ultra;

import android.app.KeyguardManager;
import android.app.admin.DevicePolicyManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.Build;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyInfo;
import android.security.keystore.KeyProperties;

import java.io.IOException;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.SecretKeyFactory;

/** Same app and user as the old list. This class never opens an account or chat database. */
final class RigPrivateTasks {
    private static final String STORE = "AndroidKeyStore";
    private static final String ALIAS = "dev.wired.jimirig.tasks.v1";
    private static final String FIELD = "tasks";
    private final SharedPreferences prefs;
    private final KeyguardManager lock;

    RigPrivateTasks(Context app) {
        prefs = app.getSharedPreferences("wired.ultra.device.tasks", Context.MODE_PRIVATE);
        lock = app.getSystemService(KeyguardManager.class);
    }

    private void requireUnlocked() throws GeneralSecurityException {
        if (lock == null || lock.isKeyguardLocked() || lock.isDeviceLocked())
            throw new GeneralSecurityException("locked");
    }

    private static synchronized SecretKey key(boolean create) throws GeneralSecurityException, IOException {
        KeyStore store = KeyStore.getInstance(STORE);
        store.load(null);
        if (store.containsAlias(ALIAS)) {
            java.security.Key result = store.getKey(ALIAS, null);
            if (!(result instanceof SecretKey)) throw new GeneralSecurityException("key unavailable");
            return (SecretKey)result;
        }
        // Never substitute a new key for a list which already has ciphertext.
        if (!create) throw new GeneralSecurityException("missing key");
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, STORE);
        generator.init(new KeyGenParameterSpec.Builder(ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setKeySize(256).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true).build());
        return generator.generateKey();
    }

    private static boolean legacy(String value) {
        // The former writer used JSONArray.toString(). Unknown formats fail closed.
        return value.startsWith("[") && value.endsWith("]");
    }

    String read() throws GeneralSecurityException, IOException {
        requireUnlocked();
        String value = prefs.getString(FIELD, "[]");
        if (legacy(value)) return value;
        return RigTaskEnvelope.open(key(false), value);
    }

    boolean write(String json) throws GeneralSecurityException, IOException {
        requireUnlocked();
        SecretKey secret = key(legacy(prefs.getString(FIELD, "[]")));
        String envelope = RigTaskEnvelope.seal(secret, json);
        // Verify before replacing the existing list, including on the first
        // explicit edit after an upgrade. No cleartext fallback on failure.
        if (!json.equals(RigTaskEnvelope.open(secret, envelope))) return false;
        requireUnlocked();
        return prefs.edit().putString(FIELD, envelope).commit();
    }

    private static String protection(SecretKey secret) throws GeneralSecurityException {
        SecretKeyFactory factory = SecretKeyFactory.getInstance(secret.getAlgorithm(), STORE);
        KeyInfo info = (KeyInfo)factory.getKeySpec(secret, KeyInfo.class);
        if (Build.VERSION.SDK_INT >= 31) {
            switch (info.getSecurityLevel()) {
                case KeyProperties.SECURITY_LEVEL_STRONGBOX: return "strongbox";
                case KeyProperties.SECURITY_LEVEL_TRUSTED_ENVIRONMENT: return "tee";
                case KeyProperties.SECURITY_LEVEL_SOFTWARE: return "software";
                default: return "unknown";
            }
        }
        return info.isInsideSecureHardware() ? "hardware" : "software";
    }

    // Called on the inventory worker only while the local security page is open.
    // Test with a synthetic nonce. No user data or persistent test record is returned.
    Map<String,Object> inspect(Context app) {
        Map<String,Object> data = new HashMap<>();
        if (lock != null) data.put("credential", lock.isDeviceSecure());
        data.put("patch", Build.VERSION.SECURITY_PATCH);
        try {
            int status = app.getSystemService(DevicePolicyManager.class).getStorageEncryptionStatus();
            if (status == DevicePolicyManager.ENCRYPTION_STATUS_ACTIVE_PER_USER) data.put("disk", "perUser");
            else if (status == DevicePolicyManager.ENCRYPTION_STATUS_ACTIVE ||
                    status == DevicePolicyManager.ENCRYPTION_STATUS_ACTIVE_DEFAULT_KEY) data.put("disk", "active");
            else if (status == DevicePolicyManager.ENCRYPTION_STATUS_INACTIVE) data.put("disk", "off");
        } catch (RuntimeException ignored) { /* Unavailable on this build. */ }
        try {
            requireUnlocked();
            String value = prefs.getString(FIELD, "[]");
            boolean old = legacy(value);
            SecretKey secret = key(old);
            String sample = UUID.randomUUID().toString();
            String encrypted = RigTaskEnvelope.seal(secret, sample);
            if (!sample.equals(RigTaskEnvelope.open(secret, encrypted))) throw new GeneralSecurityException();
            if (!old) RigTaskEnvelope.open(secret, value);
            data.put("tasks", old ? ("[]".equals(value) ? "empty" : "legacy") : "sealed");
            data.put("key", protection(secret));
        } catch (RuntimeException | IOException | GeneralSecurityException unavailable) {
            data.put("key", "unavailable");
        }
        return data;
    }
}
