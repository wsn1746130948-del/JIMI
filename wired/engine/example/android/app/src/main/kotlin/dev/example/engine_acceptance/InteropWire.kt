package dev.example.engine_acceptance

/**
 * v1. The service UUID selects the wire version. Values are unsigned, big endian.
 * These short-lived, public tokens are routing hints, never authenticated identities.
 * No arbitrary payload, stable identifier, address or account data goes on this wire.
 */
internal object InteropWire {
    private val tokenPattern = Regex("[0-9a-f]{16}")
    fun valid(token: String?) = token != null && token.matches(tokenPattern)

    // 16-byte UUID + 2-byte AD header + 9 bytes of data + 3 bytes of BLE flags = 30.
    fun advertise(token: String, capabilities: Int) =
        token.hexToByteArray() + capabilities.toByte()

    data class Beacon(val peer: String, val capabilities: Int)

    fun readBeacon(bytes: ByteArray, token: String, capabilities: Int): Beacon? {
        if (bytes.size != 9) return null
        val offered = bytes[8].toInt() and 255
        if (offered and capabilities == 0) return null
        val peer = bytes.toHexString(0, 8)
        return if (peer == token) null else Beacon(peer, offered)
    }

    fun supported(capability: Int, local: Int, remote: Int): Boolean =
        capability in 1..255 && capability.countOneBits() == 1 &&
            capability and local and remote != 0

    // Fits a default ATT write without MTU negotiation (23 - 3 bytes).
    fun write(source: String, target: String, capability: Int, opcode: Int, sequence: Int) =
        source.hexToByteArray() + target.hexToByteArray() + byteArrayOf(
            capability.toByte(), opcode.toByte(), (sequence shr 8).toByte(), sequence.toByte()
        )

    data class Signal(val peer: String, val capability: Int, val opcode: Int, val sequence: Int)

    fun readSignal(bytes: ByteArray, token: String): Signal? {
        if (bytes.size != 20 || bytes.toHexString(8, 16) != token) return null
        val peer = bytes.toHexString(0, 8)
        val capability = bytes[16].toInt() and 255
        val opcode = bytes[17].toInt() and 255
        val sequence = ((bytes[18].toInt() and 255) shl 8) or (bytes[19].toInt() and 255)
        if (peer == token || capability.countOneBits() != 1 || opcode == 0 || sequence == 0) {
            return null
        }
        return Signal(peer, capability, opcode, sequence)
    }
}

/** One bounded session only. Keep sequence watermarks even if a peer briefly disappears. */
internal class PeerTable<T : Any>(private val token: String, private val capabilities: Int) {
    private class Entry<T>(
        var device: T, val offered: Int, var lastSeen: Long,
        var lastReported: Long = -1000L, var lastAccepted: Long = -500L,
        var highWater: Int = 0
    )
    private val peers = mutableMapOf<String, Entry<T>>()

    fun observe(bytes: ByteArray, device: T, now: Long): InteropWire.Beacon? {
        val beacon = InteropWire.readBeacon(bytes, token, capabilities) ?: return null
        val known = peers[beacon.peer]
        if (known == null && peers.size >= 128) return null
        val entry = known ?: Entry(device, beacon.capabilities, now).also { peers[beacon.peer] = it }
        if (entry.offered != beacon.capabilities || now < entry.lastSeen) return null
        entry.device = device
        entry.lastSeen = now
        if (now - entry.lastReported < 1000) return null
        entry.lastReported = now
        return beacon
    }

    fun lookup(peer: String, capability: Int, now: Long): T? {
        val entry = peers[peer] ?: return null
        if (now - entry.lastSeen !in 0L..15000L ||
            !InteropWire.supported(capability, capabilities, entry.offered)) return null
        return entry.device
    }

    fun receive(bytes: ByteArray, now: Long): InteropWire.Signal? {
        val signal = InteropWire.readSignal(bytes, token) ?: return null
        lookup(signal.peer, signal.capability, now) ?: return null
        val entry = peers.getValue(signal.peer)
        if (signal.sequence <= entry.highWater || now - entry.lastAccepted < 500) return null
        entry.highWater = signal.sequence
        entry.lastAccepted = now
        return signal
    }

    fun clear() = peers.clear()
}
