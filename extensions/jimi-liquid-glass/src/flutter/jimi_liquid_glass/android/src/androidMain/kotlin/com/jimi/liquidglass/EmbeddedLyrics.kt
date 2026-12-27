package com.jimi.liquidglass

import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.Charset

/**
 * Decode the current recording's own tags, entirely on the device. A SYLT
 * fragment may be just one syllable. Newlines are explicit line breaks and
 * the first syllable gives each line its original timestamp.
 */
internal object EmbeddedLyrics {
    private const val LIMIT = MusicDocuments.MAX_LRC
    private val timestamp = Regex("""\[\d{1,4}:[0-5]?\d(?:[.:]\d{1,3})?]""")

    fun timed(text: String) = timestamp.containsMatchIn(text)

    fun comment(name: String, text: String): String? {
        if (text.length !in 1..LIMIT || name.length !in 6..24 || '\u0000' in text) return null
        return when (name.uppercase()) {
            "LYRICS", "SYNCEDLYRICS", "SYNCED_LYRICS", "UNSYNCEDLYRICS", "UNSYNCED_LYRICS" ->
                text.takeIf { it.isNotBlank() }
            else -> null
        }
    }

    fun id3(id: String, data: ByteArray): String? {
        if (data.size !in 5..LIMIT || id !in listOf("USLT", "SYLT")) return null
        val encoding = data[0].toInt()
        val charset = when (encoding) {
            0 -> Charsets.ISO_8859_1
            1 -> Charsets.UTF_16
            2 -> Charsets.UTF_16BE
            3 -> Charsets.UTF_8
            else -> return null
        }
        return try {
            val reader = Reader(data, charset)
            if (id == "USLT") {
                reader.pos = 4
                reader.text() ?: return null // skip the description
                reader.rest()?.trimEnd('\u0000')?.takeIf { it.isNotBlank() && '\u0000' !in it }
            } else {
                // 01 denotes MPEG frames, not milliseconds. Do not guess the
                // frame rate. Skip event descriptions, chords and trivia.
                if (data.size < 12 || data[4].toInt() != 2 || data[5].toInt() != 1) return null
                reader.pos = 6
                reader.text() ?: return null
                parseTimeline(reader)
            }
        } catch (_: CharacterCodingException) {
            null
        }
    }

    private class Reader(val bytes: ByteArray, var charset: Charset) {
        var pos = 0
        val remaining get() = bytes.size - pos
        private val width = if (charset == Charsets.UTF_16 || charset == Charsets.UTF_16BE) 2 else 1
        private val bom = charset == Charsets.UTF_16
        private var decoder = charset.newDecoder()

        fun rest(): String? = if (remaining % width == 0) decode(remaining) else null

        private fun decode(length: Int): String {
            // A number of taggers put a UTF-16 byte order mark on the
            // descriptor only, while others repeat it for every string.
            if (bom && length >= 2) {
                val order = (bytes[pos].toInt() and 255) * 256 + (bytes[pos + 1].toInt() and 255)
                val detected = when (order) {
                    0xfffe -> Charsets.UTF_16LE
                    0xfeff -> Charsets.UTF_16BE
                    else -> charset
                }
                if (detected != charset) {
                    charset = detected
                    decoder = charset.newDecoder()
                }
            }
            return decoder.decode(ByteBuffer.wrap(bytes, pos, length)).toString().removePrefix("\uFEFF")
        }

        fun text(): String? {
            var end = pos
            while (end + width <= bytes.size) {
                if (bytes[end].toInt() == 0 && (width == 1 || bytes[end + 1].toInt() == 0)) {
                    val value = decode(end - pos)
                    pos = end + width
                    return value
                }
                end += width
            }
            return null
        }
    }

    private fun parseTimeline(reader: Reader): String? {
        val parts = mutableListOf<Pair<Int, String>>()
        var breaks = false
        var previous = -1
        while (reader.remaining > 0) {
            if (parts.size >= 5000) return null
            val part = reader.text() ?: return null
            if (part.length > 2000 || reader.remaining < 4) return null
            var ms = 0
            repeat(4) { ms = (ms shl 8) or (reader.bytes[reader.pos++].toInt() and 255) }
            if (ms !in 0..86_400_000 || ms < previous) return null
            previous = ms
            parts.add(ms to part)
            if ('\r' in part || '\n' in part) breaks = true
        }
        val out = StringBuilder()
        val line = StringBuilder()
        var start = 0
        fun flush(): Boolean {
            if (line.isNotBlank()) {
                if (out.length + line.length + 15 > LIMIT || timestamp.containsMatchIn(line) ||
                    line.contains("[offset:", ignoreCase = true)) return false
                out.append('[').append((start / 60000).toString().padStart(2, '0'))
                    .append(':').append(((start / 1000) % 60).toString().padStart(2, '0'))
                    .append('.').append((start % 1000).toString().padStart(3, '0'))
                    .append(']').append(line).append('\n')
            }
            line.clear()
            return true
        }
        for ((ms, part) in parts) {
            for (ch in part) {
                if (ch == '\n' || ch == '\r') {
                    if (!flush()) return null
                } else {
                    if (line.isEmpty()) start = ms
                    if (line.length >= 2000) return null
                    line.append(ch)
                }
            }
            if (!breaks && !flush()) return null
        }
        if (!flush() || out.isEmpty()) return null
        return out.toString()
    }
}
