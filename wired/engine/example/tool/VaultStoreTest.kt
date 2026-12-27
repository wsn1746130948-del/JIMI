package dev.wired.vault

import java.io.File
import java.nio.file.Files
import java.security.Key
import java.security.Provider
import java.security.Security
import java.security.spec.AlgorithmParameterSpec
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.MacSpi
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

/** Only disposable sandbox files and in-memory JCE keys. No device or user data. */
private class MemoryKeys : VaultKeys {
    var indexKey: SecretKey? = null
    val partitions = mutableMapOf<String, SecretKey>()
    val passwordKeys = mutableSetOf<String>()
    var created = 0
    var indexLookups = 0
    var aesLookups = 0
    var failDelete: String? = null

    fun newKey(algorithm: String) =
        KeyGenerator.getInstance(algorithm).apply { init(256) }.generateKey()

    override fun index(create: Boolean): SecretKey {
        indexLookups++
        indexKey?.let { return it }
        if (!create) throw VaultFailure("key_lost")
        created++
        return newKey("HmacSHA256").also { indexKey = it }
    }

    override fun aes(alias: String, create: Boolean, passwordPartition: Boolean): SecretKey {
        aesLookups++
        check(Regex("[0-9a-f]{32}").matches(alias))
        partitions[alias]?.let {
            check((alias in passwordKeys) == passwordPartition)
            return it
        }
        if (!create) throw VaultFailure("key_lost")
        created++
        if (passwordPartition) passwordKeys.add(alias)
        return newKey("AES").also { partitions[alias] = it }
    }

    override fun destroy(alias: String) {
        if (failDelete == alias) throw VaultFailure("storage_error")
        partitions.remove(alias)
        passwordKeys.remove(alias)
    }
}

private fun reject(code: String, action: () -> Unit) {
    try {
        action()
        error("Expected failure")
    } catch (e: VaultFailure) {
        check(e.code == code) { "Expected $code, got ${e.code}" }
    }
}

private fun File.rows() = walkTopDown().filter { it.isFile && it.name != ".v1" }.toSet()

private const val a = "test_account@local:1"
private const val b = "other_account@local:2"
private const val c = "unrelated_account@local:3"
private const val kind = "privateMessage"
private const val record = "private_row_0001"
private val payload = "example-payload-for-local-tests".toByteArray()

private fun emptyAndInvalid(root: File) {
    val keys = MemoryKeys()
    val store = VaultStore(root, keys)
    check(store.read(a, kind, record) == null)
    store.remove(a, kind, record)
    store.erase(a)
    store.clearCredentials(a)
    for (bad in listOf("", "bad/id", "\u0000", "漢字", "a b", "a\n", "x".repeat(129))) {
        reject("invalid") { store.write(bad, kind, record, payload) }
        reject("invalid") { store.write(a, kind, bad, payload) }
        reject("invalid") { store.erase(bad) }
    }
    for (bad in listOf("", "unknown", "privateSessionV2", "PASSWORD", "key/../password")) {
        reject("invalid") { store.read(a, bad, record) }
        reject("invalid") { store.write(a, bad, record, payload) }
    }
    reject("invalid") { store.read(a, "password", "other") }
    reject("invalid") { store.write(a, "password", "other", payload) }
    reject("invalid") { store.write(a, kind, record, byteArrayOf()) }
    reject("invalid") { store.write(a, "password", "login", byteArrayOf()) }
    reject("too_large") { store.write(a, "password", "login", ByteArray(1025)) }
    reject("too_large") { store.write(a, kind, record, ByteArray(1048577)) }
    check(!root.exists() && keys.created == 0)
    root.mkdirs()
    check(store.read(a, kind, record) == null)
    store.erase(a)
    check(root.listFiles()!!.isEmpty() && keys.created == 0)
    println("PASS empty store, no key creation, invalid IDs/kinds and lengths")
}

private fun roundTrip(root: File) {
    val keys = MemoryKeys()
    val store = VaultStore(root, keys)
    val kinds = listOf("credential", "identityKey", "privateSession", kind, "groupKey",
        "groupSession", "groupMessage", "attachmentKey", "secret")
    for (k in kinds) store.write(a, k, record, payload)
    check(keys.partitions.size == 2 && keys.passwordKeys.isEmpty())
    val password = ByteArray(1024) { it.toByte() }
    store.write(a, "password", "login", password)
    check(keys.partitions.size == 3 && keys.passwordKeys.size == 1)
    val reopened = VaultStore(root, keys)
    for (k in kinds) check(reopened.read(a, k, record)!!.contentEquals(payload))
    check(reopened.read(a, "password", "login")!!.contentEquals(password))
    reopened.write(a, "password", "login", payload)
    check(store.read(a, "password", "login")!!.contentEquals(payload))
    check(keys.created == 4 && keys.passwordKeys.size == 1)
    check(reopened.read(a, "credential", record)!!.contentEquals(payload))
    check(root.rows().size == kinds.size + 1)
    for (file in root.walkTopDown().filter { it.isFile }) {
        val path = file.relativeTo(root).path
        check(!path.endsWith(".tmp"))
        val bytes = file.readBytes().toString(Charsets.ISO_8859_1)
        for (plain in kinds + listOf(a, "password", "login", record, payload.decodeToString())) {
            check(plain !in path && plain !in bytes)
        }
    }
    val big = ByteArray(1048576) { (it * 17).toByte() }
    val id = "x".repeat(128)
    store.write(id, kind, id, big)
    check(reopened.read(id, kind, id)!!.contentEquals(big))
    store.write(a, kind, "..", byteArrayOf(1))
    check(store.read(a, kind, "..")!!.contentEquals(byteArrayOf(1)))
    store.remove(a, kind, "..")
    store.remove(a, kind, "..")
    check(store.read(a, kind, "..") == null)
    check(store.read(a, kind, record)!!.contentEquals(payload))
    println("PASS allowed kinds, separate password key, opaque paths, reopen, max size and removal")
}

private fun corruption(root: File) {
    val keys = MemoryKeys()
    val store = VaultStore(root, keys)
    store.write(a, kind, record, payload)
    val file = root.rows().single()
    val first = file.readBytes()
    store.write(a, kind, record, payload)
    val second = file.readBytes()
    check(second.size == payload.size + 29 && second[0] == 1.toByte())
    check(!first.copyOfRange(1, 13).contentEquals(second.copyOfRange(1, 13)))
    store.write(a, kind, record, byteArrayOf(42))
    check(store.read(a, kind, record)!!.contentEquals(byteArrayOf(42)))

    fun failsClosed(bad: ByteArray) {
        file.writeBytes(bad)
        reject("corrupt") { store.read(a, kind, record) }
        reject("corrupt") { store.write(a, kind, record, payload) }
        check(file.readBytes().contentEquals(bad))
        file.writeBytes(second)
    }
    for (at in listOf(0, 1, 13, second.lastIndex)) {
        failsClosed(second.copyOf().also { it[at] = (it[at].toInt() xor 1).toByte() })
    }
    failsClosed(second.copyOf(10))
    failsClosed(second.copyOf(second.size - 1))
    failsClosed(ByteArray(1048576 + 30))
    for ((owner, k, id) in listOf(
        Triple(a, kind, "other"), Triple(a, "groupMessage", record), Triple(b, kind, record)
    )) {
        val old = root.rows()
        store.write(owner, k, id, payload)
        val other = (root.rows() - old).single()
        val data = other.readBytes()
        other.writeBytes(second)
        reject("corrupt") { store.read(owner, k, id) }
        reject("corrupt") { store.write(owner, k, id, payload) }
        check(other.readBytes().contentEquals(second))
        failsClosed(data)
        other.writeBytes(data)
    }
    check(store.read(a, kind, record)!!.contentEquals(payload))
    check(root.walkTopDown().none { it.name.endsWith(".tmp") })
    println("PASS fresh IV, rewrite, malformed size, tamper and owner/kind/record swaps fail closed")
}

private fun lostKeys(root: File) {
    val keys = MemoryKeys()
    val store = VaultStore(root, keys)
    store.write(a, kind, record, payload)
    val file = root.rows().single()
    val before = file.readBytes()
    val originalIndex = keys.indexKey
    val alias = keys.partitions.keys.single()
    val originalAes = keys.partitions.getValue(alias)
    val guard = file.parentFile.parentFile.resolve(".v1")
    val proof = guard.readBytes()

    fun blocked(code: String) {
        for (instance in listOf(store, VaultStore(root, keys))) {
            reject(code) { instance.read(a, kind, record) }
            reject(code) { instance.write(a, kind, record, payload) }
            reject(code) { instance.write(a, kind, "new", payload) }
        }
        check(keys.created == 2 && file.readBytes().contentEquals(before))
        check(root.rows().single() == file)
    }
    keys.indexKey = null
    blocked("key_lost")
    reject("key_lost") { store.erase(a) }
    keys.indexKey = keys.newKey("HmacSHA256")
    blocked("key_lost")
    keys.indexKey = originalIndex
    keys.partitions.remove(alias)
    blocked("key_lost")
    keys.partitions[alias] = keys.newKey("AES")
    blocked("corrupt")
    keys.partitions[alias] = originalAes
    guard.delete()
    reject("corrupt") { store.write(a, kind, record, payload) }
    guard.writeBytes(proof)
    check(store.read(a, kind, record)!!.contentEquals(payload))
    root.resolve(".v1").delete()
    blocked("corrupt")
    println("PASS lost or replaced keys and missing metadata cannot recreate or overwrite records")
}

private fun scopedCleanup(root: File) {
    val keys = MemoryKeys()
    val store = VaultStore(root, keys)
    fun seed(account: String) {
        store.write(account, "credential", "token", payload)
        store.write(account, "password", "login", payload)
        store.write(account, kind, record, payload)
    }
    fun intact(account: String) {
        check(store.read(account, "credential", "token")!!.contentEquals(payload))
        check(store.read(account, "password", "login")!!.contentEquals(payload))
        check(store.read(account, kind, record)!!.contentEquals(payload))
    }
    seed(a)
    val passwordAlias = keys.passwordKeys.single()
    seed(b)
    seed(c)
    check(keys.partitions.size == 9)
    val oldKey = keys.partitions[passwordAlias]
    store.clearCredentials(a)
    store.clearCredentials(a)
    check(keys.partitions.size == 7 && passwordAlias !in keys.partitions)
    check(store.read(a, "password", "login") == null && store.read(a, "credential", "token") == null)
    check(store.read(a, kind, record)!!.contentEquals(payload))
    intact(b)
    intact(c)
    seed(a)
    check(keys.partitions[passwordAlias] != oldKey)
    keys.failDelete = passwordAlias
    reject("storage_error") { store.clearCredentials(a) }
    check(store.read(a, "credential", "token") == null)
    keys.failDelete = null
    store.erase(a)
    store.erase(a)
    store.erase(b)
    check(keys.partitions.size == 3 && root.rows().size == 3)
    check(store.read(a, kind, record) == null && store.read(b, kind, record) == null)
    intact(c)
    println("PASS logout, fresh credential keys, retry after destroy failure and two-account erase isolation")
}

/** Independent construction of the v0.11.0 layout, including its two verifiers. */
private fun v1Compatibility(root: File) {
    val keys = MemoryKeys()
    val index = Mac.getInstance("HmacSHA256").apply { init(keys.index(true)) }
    fun fields(vararg parts: String) =
        (listOf("vault-v1") + parts).joinToString("\u0000").toByteArray(Charsets.US_ASCII)
    fun name(vararg parts: String) = index.doFinal(fields(*parts)).take(16)
        .joinToString("") { "%02x".format(it) }
    val alias = name("partition", a, "CHAT")
    val key = keys.aes(alias, true, false)
    fun seal(aad: ByteArray, plain: ByteArray): ByteArray {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key)
        cipher.updateAAD(aad)
        return byteArrayOf(1) + cipher.iv + cipher.doFinal(plain)
    }
    val partition = root.resolve(name("account", a)).resolve(alias)
    val dir = partition.resolve(name("kind", a, kind))
    check(dir.mkdirs())
    root.resolve(".v1").writeBytes(index.doFinal(fields("index")))
    partition.resolve(".v1").writeBytes(seal(fields("guard", a, "CHAT"), byteArrayOf(1)))
    val file = dir.resolve(name("record", a, kind, record))
    val envelope = seal(fields("row", a, kind, record), payload)
    file.writeBytes(envelope)
    val store = VaultStore(root, keys)
    check(store.read(a, kind, record)!!.contentEquals(payload))
    check(file.readBytes().contentEquals(envelope))
    store.write(a, kind, record, byteArrayOf(21))
    check(root.rows().single() == file && keys.created == 2)
    check(VaultStore(root, keys).read(a, kind, record)!!.contentEquals(byteArrayOf(21)))
    println("PASS independent v0.11.0 ciphertext and old names readable and updatable without migration")
}

// Count real HMAC finalizations by delegating to the stock JDK implementation.
// Registered only in this short-lived test JVM and removed in finally.
class CountingVaultMac : MacSpi() {
    private val mac = Mac.getInstance("HmacSHA256", "SunJCE")
    override fun engineGetMacLength() = mac.macLength
    override fun engineInit(key: Key, params: AlgorithmParameterSpec?) = mac.init(key, params)
    override fun engineUpdate(input: Byte) = mac.update(input)
    override fun engineUpdate(input: ByteArray, offset: Int, len: Int) = mac.update(input, offset, len)
    override fun engineDoFinal(): ByteArray {
        count++
        return mac.doFinal()
    }
    override fun engineReset() = mac.reset()
    companion object { var count = 0 }
}

private fun pathReuse(root: File) {
    val keys = MemoryKeys()
    val store = VaultStore(root, keys)
    repeat(32) { store.write(a, kind, "r$it", byteArrayOf(it.toByte())) }
    val meter = object : Provider("VaultJVMTest", "1.0", "Test JVM only") {
        init { put("Mac.HmacSHA256", CountingVaultMac::class.java.name) }
    }
    check(Security.insertProviderAt(meter, 1) == 1)
    try {
        fun countReads(reuse: Boolean): Int {
            val beforeIndex = keys.indexLookups
            val beforeAes = keys.aesLookups
            CountingVaultMac.count = 0
            repeat(32) { i ->
                val active = if (reuse) store else VaultStore(root, keys)
                check(active.read(a, kind, "r$i")!!.contentEquals(byteArrayOf(i.toByte())))
            }
            check(keys.indexLookups - beforeIndex == 32 && keys.aesLookups - beforeAes == 32)
            return CountingVaultMac.count
        }
        val cold = countReads(false)
        val warm = countReads(true)
        check(cold == 160 && warm == 96)
        store.clearCredentials(a)
        CountingVaultMac.count = 0
        check(store.read(a, kind, "r0") != null && CountingVaultMac.count == 5)
        repeat(16) { store.write("other$it", kind, "r0", payload) }
        CountingVaultMac.count = 0
        check(store.read(a, kind, "r0") != null && CountingVaultMac.count == 5)
        println("PASS 32 distinct reads: HMAC finals cold=$cold warm=$warm, both reacquire 32 index + 32 AES keys, eviction and logout flush")
    } finally {
        Security.removeProvider(meter.name)
    }
}

fun main() {
    val root = Files.createTempDirectory("vault-jvm-").toFile()
    try {
        emptyAndInvalid(root.resolve("empty"))
        roundTrip(root.resolve("roundtrip"))
        corruption(root.resolve("tamper"))
        lostKeys(root.resolve("lost"))
        scopedCleanup(root.resolve("cleanup"))
        v1Compatibility(root.resolve("legacy"))
        pathReuse(root.resolve("reuse"))
        println("PASS VaultStore JVM tests")
    } finally {
        check(root.deleteRecursively())
    }
}
