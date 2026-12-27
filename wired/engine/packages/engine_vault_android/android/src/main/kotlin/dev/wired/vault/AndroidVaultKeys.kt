package dev.wired.vault

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyStore
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

/** App-scoped, non-exportable keys. Never fall back to a file or Dart key. */
internal class AndroidVaultKeys : VaultKeys {
    private val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun existing(name: String, create: Boolean): SecretKey? {
        // Resolve each key afresh in one lookup on a hit. Only a genuinely
        // absent alias, with creation explicitly authorized, may be generated.
        val key = store.getKey(name, null)
        if (key is SecretKey) return key
        if (key != null || !create || store.containsAlias(name)) throw VaultFailure("key_lost")
        return null
    }

    override fun index(create: Boolean): SecretKey {
        val name = "wired.vault.v1.names"
        existing(name, create)?.let { return it }
        val spec = KeyGenParameterSpec.Builder(
            name, KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY
        ).setKeySize(256).setDigests(KeyProperties.DIGEST_SHA256).build()
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_HMAC_SHA256, "AndroidKeyStore")
            .apply { init(spec) }.generateKey()
    }

    override fun aes(alias: String, create: Boolean, passwordPartition: Boolean): SecretKey {
        val name = "wired.vault.v1.key.$alias"
        existing(name, create)?.let { return it }
        val spec = KeyGenParameterSpec.Builder(
            name, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        ).setKeySize(256)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setRandomizedEncryptionRequired(true)
        // Independent per-account password alias. No per-operation prompt:
        // the foreground host may automatically sign in on an unlocked device.
        // API 31-34 had key-loss bugs in this option. All versions also check
        // device and foreground state at the bridge boundary.
        if (Build.VERSION.SDK_INT >= 35) spec.setUnlockedDeviceRequired(true)
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
            .apply { init(spec.build()) }.generateKey()
    }

    override fun destroy(alias: String) {
        val name = "wired.vault.v1.key.$alias"
        if (store.containsAlias(name)) store.deleteEntry(name)
    }
}
