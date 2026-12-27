package com.jimi.liquidglass

import java.io.ByteArrayOutputStream
import java.io.DataOutputStream
import org.junit.Assert.*
import org.junit.Test

class MusicEmbeddedLyricsTest {
    private fun frame(vararg rows: Pair<Int, String>): ByteArray {
        val bytes = ByteArrayOutputStream()
        DataOutputStream(bytes).use { out ->
            out.write(byteArrayOf(3, 122, 104, 111, 2, 1, 0))
            for ((ms, text) in rows) {
                out.write(text.toByteArray())
                out.writeByte(0)
                out.writeInt(ms)
            }
        }
        return bytes.toByteArray()
    }

    @Test fun syltKeepsExplicitLineStartsAndSyllableSpacings() {
        val lyrics = frame(947 to "测试", 1060 to " A", 1429 to "\n试", 1575 to "验",
            1622 to "\r\n", 61001 to "B")
        assertEquals("[00:00.947]测试 A\n[00:01.429]试验\n[01:01.001]B\n",
            EmbeddedLyrics.id3("SYLT", lyrics))
        assertEquals("[00:00.000]a\n[00:01.005]b\n",
            EmbeddedLyrics.id3("SYLT", frame(0 to "a", 1005 to "b")))
    }

    @Test fun corruptUntimedOrRestrictedMetadataCannotBecomeATimeline() {
        val tag = frame(1 to "test")
        for (length in 0 until tag.size)
            assertNull(EmbeddedLyrics.id3("SYLT", tag.copyOf(length)))
        for (i in listOf(0, 4, 5))
            assertNull(EmbeddedLyrics.id3("SYLT", tag.clone().also { it[i] = 9 }))
        assertNull(EmbeddedLyrics.id3("SYLT", tag.clone().also { it[4] = 1 }))
        assertNull(EmbeddedLyrics.id3("SYLT", frame(-1000 to "a")))
        assertNull(EmbeddedLyrics.id3("SYLT", frame(5 to "a", 1 to "b")))
        assertNull(EmbeddedLyrics.id3("SYLT", frame(5 to "[00:01]injection")))
        assertNull(EmbeddedLyrics.id3("SYLT", frame(5 to "x".repeat(2100))))
        assertNull(EmbeddedLyrics.id3("SYLT", ByteArray(256 * 1024 + 1)))
        assertNull(EmbeddedLyrics.id3("APIC", tag))
    }

    @Test fun utf16DescriptorDeterminesByteOrderAndUsesTwoByteTerminator() {
        val head = byteArrayOf(1, 122, 104, 111, 2, 1, -1, -2, 65, 0, 0, 0)
        val text = "测试".toByteArray(Charsets.UTF_16LE)
        val body = text + byteArrayOf(0, 0, 0, 0, 0, 10)
        assertEquals("[00:00.010]测试\n", EmbeddedLyrics.id3("SYLT", head + body))
        assertEquals("测试", EmbeddedLyrics.id3("USLT", head.copyOfRange(0, 4) +
            head.copyOfRange(6, head.size) + text))
    }

    @Test fun vorbisKeepsPlainTextAndTimedCommentsDistinct() {
        for (key in listOf("LYRICS", "syncedlyrics", "SYNCED_LYRICS", "unsyncedlyrics", "UNSYNCED_LYRICS")) {
            assertEquals("示例", EmbeddedLyrics.comment(key, "示例"))
        }
        assertNull(EmbeddedLyrics.comment("TITLE", "sample"))
        assertNull(EmbeddedLyrics.comment("LYRICS", "a\u0000b"))
        assertFalse(EmbeddedLyrics.timed("未同步"))
        assertTrue(EmbeddedLyrics.timed("[00:01.200]测试"))
    }
}
