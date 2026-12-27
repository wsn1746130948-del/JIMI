package dev.wired.vault

import java.io.DataInputStream
import java.io.EOFException
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.nio.file.FileVisitResult
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.NoSuchFileException
import java.nio.file.Path
import java.nio.file.SimpleFileVisitor
import java.nio.file.StandardCopyOption
import java.nio.file.attribute.BasicFileAttributes
import java.security.MessageDigest
import javax.crypto.BadPaddingException
import javax.crypto.Cipher
import javax.crypto.IllegalBlockSizeException
import javax.crypto.Mac
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

internal interface VaultKeys {
    /** With create=false a missing key must raise VaultFailure("key_lost"). */
    fun index(create: Boolean): SecretKey
    fun aes(alias: String, create: Boolean, passwordPartition: Boolean): SecretKey
    fun destroy(alias: String)
}

internal class VaultFailure(val code: String) : Exception(code)

/**
 * Private, non-backed-up root, accessed on one serialized host worker. Passwords
 * have their own AES key. Neither the index key nor AES keys are exported.
 * Callers own the input and returned plaintext buffers and should wipe them.
 */
internal class VaultStore(private val root: File, private val keys: VaultKeys) {
    private enum class Partition { PASSWORD, CREDENTIAL, CHAT }
    // Only opaque HMAC outputs, scoped to this serialized store. The lookup
    // key is a freshly computed, full 256-bit kind-domain MAC after verifying
    // the index on every call. Never retain IDs, keys, AAD or filesystem state.
    private class DirectoryNames(val home: String, val alias: String)
    private val directories = LinkedHashMap<String, DirectoryNames>(16, 0.75f, true)

    private class Row(
        val folder: Path, val alias: String, val passwordPartition: Boolean,
        val record: Path, val aad: ByteArray, val guardAad: ByteArray, val limit: Int
    )

    fun write(account: String, kind: String, record: String, value: ByteArray) = io {
        if (value.isEmpty()) fail("invalid")
        if (value.size > limit(kind)) fail("too_large")
        val row = locate(account, kind, record, create = true) ?: fail("storage_error")
        val existing = directory(row.folder)
        val key = keys.aes(row.alias, create = !existing, passwordPartition = row.passwordPartition)
        val guard = row.folder.resolve(".v1")
        if (existing) {
            // Also refuse a replaced key when creating a *different* record.
            val guardBytes = load(guard, overhead + 1, overhead + 1) ?: fail("corrupt")
            val proof = decrypt(key, row.guardAad, guardBytes)
            if (proof[0] != version) fail("corrupt")
            if (directory(row.record.parent)) {
                // An ordinary update may not hide a corrupted or transplanted row.
                loadRecord(row)?.let { decrypt(key, row.aad, it).fill(0) }
            }
        }
        val sealed = encrypt(key, row.aad, value)
        if (!existing) {
            val proof = encrypt(key, row.guardAad, byteArrayOf(version))
            Files.createDirectory(row.folder)
            replace(guard, proof)
        }
        if (!directory(row.record.parent)) Files.createDirectory(row.record.parent)
        replace(row.record, sealed)
    }

    fun read(account: String, kind: String, record: String): ByteArray? = io {
        val row = locate(account, kind, record, create = false) ?: return@io null
        if (!directory(row.folder) || !directory(row.record.parent)) return@io null
        val sealed = loadRecord(row) ?: return@io null
        val key = keys.aes(row.alias, create = false, passwordPartition = row.passwordPartition)
        decrypt(key, row.aad, sealed)
    }

    fun remove(account: String, kind: String, record: String) = io {
        val row = locate(account, kind, record, create = false) ?: return@io
        if (!directory(row.folder) || !directory(row.record.parent)) return@io
        val file = attributes(row.record) ?: return@io
        if (!file.isRegularFile) fail("corrupt")
        Files.delete(row.record)
    }

    fun clearCredentials(account: String) = purge(account, all = false)
    fun erase(account: String) = purge(account, all = true)

    private fun purge(account: String, all: Boolean) = io {
        checkId(account)
        directories.clear()
        val index = index(create = false) ?: return@io
        val home = root.toPath().resolve(index.name("account", account))
        if (!directory(home)) return@io
        // A lost or invalidated password key must not prevent logout. Removing
        // keys needs no decryption. Try each partition even if another fails.
        var error: Exception? = null
        for (partition in Partition.values()) {
            if (!all && partition == Partition.CHAT) continue
            val alias = index.name("partition", account, partition.name)
            try {
                keys.destroy(alias)
                if (!all) deleteTree(home.resolve(alias))
            } catch (e: Exception) {
                if (error == null) error = e
            }
        }
        error?.let { throw it }
        if (all) deleteTree(home)
    }

    private fun locate(account: String, kind: String, record: String, create: Boolean): Row? {
        checkId(account)
        checkId(record)
        val partition = when (kind) {
            "password" -> {
                if (record != "login") fail("invalid")
                Partition.PASSWORD
            }
            "credential" -> Partition.CREDENTIAL
            "identityKey", "privateSession", "privateMessage", "groupKey", "groupSession",
            "groupMessage", "attachmentKey", "secret" -> Partition.CHAT
            else -> fail("invalid")
        }
        val index = index(create) ?: return null
        val kindMac = index.doFinal(fields("kind", account, kind)).toHexString()
        val cached = directories[kindMac]
        val homeName = cached?.home ?: index.name("account", account)
        val home = root.toPath().resolve(homeName)
        if (!directory(home)) {
            if (!create) return null
            Files.createDirectory(home)
        }
        val alias = cached?.alias ?: index.name("partition", account, partition.name)
        if (cached == null) {
            if (directories.size >= 16) directories.remove(directories.keys.first())
            directories[kindMac] = DirectoryNames(homeName, alias)
        }
        val folder = home.resolve(alias)
        val path = folder.resolve(kindMac.substring(0, 32))
            .resolve(index.name("record", account, kind, record))
        return Row(
            folder, alias, partition == Partition.PASSWORD, path,
            fields("row", account, kind, record), fields("guard", account, partition.name),
            limit(kind)
        )
    }

    /** A fixed verifier distinguishes an empty vault from a missing/replaced index. */
    private fun index(create: Boolean): Mac? {
        val base = root.toPath()
        if (!directory(base)) {
            if (!create) return null
            Files.createDirectories(base)
        }
        val marker = base.resolve(".v1")
        val expected = load(marker, 32, 32)
        if (expected == null) {
            directories.clear()
            if (Files.newDirectoryStream(base).use { it.iterator().hasNext() }) fail("corrupt")
            if (!create) return null
        }
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(keys.index(create = expected == null))
        val tag = mac.doFinal(fields("index"))
        if (expected != null) {
            if (!MessageDigest.isEqual(tag, expected)) fail("key_lost")
        } else {
            replace(marker, tag)
        }
        return mac
    }

    // IDs and kind names exclude NUL. Each domain has a fixed number of fields.
    private fun fields(vararg parts: String) =
        parts.joinToString("\u0000", prefix = "vault-v1\u0000").toByteArray(Charsets.US_ASCII)

    private fun Mac.name(vararg parts: String) = doFinal(fields(*parts)).toHexString(0, 16)

    // v1 = version byte | 96-bit provider-generated IV | ciphertext | 128-bit tag.
    private fun encrypt(key: SecretKey, aad: ByteArray, value: ByteArray): ByteArray {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key)
        val iv = cipher.iv ?: fail("storage_error")
        if (iv.size != ivSize) fail("storage_error")
        cipher.updateAAD(aad)
        val body = cipher.doFinal(value)
        if (body.size != value.size + tagSize) fail("storage_error")
        return byteArrayOf(version) + iv + body
    }

    private fun loadRecord(row: Row) = load(row.record, overhead + 1, overhead + row.limit)

    private fun decrypt(key: SecretKey, aad: ByteArray, sealed: ByteArray): ByteArray {
        if (sealed[0] != version) fail("corrupt")
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(8 * tagSize, sealed, 1, ivSize))
        cipher.updateAAD(aad)
        val start = 1 + ivSize
        return try {
            cipher.doFinal(sealed, start, sealed.size - start)
        } catch (_: BadPaddingException) {
            fail("corrupt")
        } catch (_: IllegalBlockSizeException) {
            fail("corrupt")
        }
    }

    private fun attributes(path: Path): BasicFileAttributes? = try {
        Files.readAttributes(path, BasicFileAttributes::class.java, LinkOption.NOFOLLOW_LINKS)
    } catch (_: NoSuchFileException) {
        null
    }

    private fun directory(path: Path): Boolean {
        val info = attributes(path) ?: return false
        if (!info.isDirectory) fail("corrupt")
        return true
    }

    // Missing at the first stat is distinct from disappearing during the read.
    private fun load(path: Path, min: Int, max: Int): ByteArray? {
        val info = attributes(path) ?: return null
        if (!info.isRegularFile || info.size() !in min.toLong()..max.toLong()) fail("corrupt")
        val bytes = ByteArray(info.size().toInt())
        DataInputStream(Files.newInputStream(path)).use {
            it.readFully(bytes)
            if (it.read() != -1) fail("corrupt")
        }
        return bytes
    }

    private fun replace(path: Path, sealed: ByteArray) {
        val tmp = Files.createTempFile(path.parent, ".v1-", ".tmp")
        try {
            FileOutputStream(tmp.toFile()).use {
                it.write(sealed)
                it.fd.sync()
            }
            Files.move(tmp, path, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
        } finally {
            Files.deleteIfExists(tmp)
        }
    }

    private fun deleteTree(path: Path) {
        if (attributes(path) == null) return
        // walkFileTree does not follow symbolic links by default.
        Files.walkFileTree(path, object : SimpleFileVisitor<Path>() {
            override fun visitFile(file: Path, attrs: BasicFileAttributes): FileVisitResult {
                Files.delete(file)
                return FileVisitResult.CONTINUE
            }
            override fun postVisitDirectory(dir: Path, exc: IOException?): FileVisitResult {
                if (exc != null) throw exc
                Files.delete(dir)
                return FileVisitResult.CONTINUE
            }
        })
    }

    private inline fun <T> io(block: () -> T): T = try {
        block()
    } catch (_: EOFException) {
        fail("corrupt")
    } catch (_: IOException) {
        fail("storage_error")
    }

    private fun checkId(id: String) {
        if (id.length !in 1..128 || !validId.matches(id)) fail("invalid")
    }
    private fun limit(kind: String) = if (kind == "password") 1024 else 1048576
    private fun fail(code: String): Nothing = throw VaultFailure(code)

    private companion object {
        const val version: Byte = 1
        const val ivSize = 12
        const val tagSize = 16
        const val overhead = 1 + ivSize + tagSize
        val validId = Regex("[a-zA-Z0-9._@:-]+")
    }
}
