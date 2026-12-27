package dev.wired.media

import java.io.ByteArrayInputStream
import java.nio.charset.CharacterCodingException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class TimedTextTest {
    @Test fun utf8AndBomMayBeSplitAcrossReads() {
        val raw = "\uFEFF[00:02.73]轨道测试".toByteArray()
        val input = object : ByteArrayInputStream(raw) {
            override fun read(bytes: ByteArray, off: Int, len: Int) = super.read(bytes, off, minOf(len, 2))
        }
        assertEquals("[00:02.73]轨道测试", readTimedText(input))
    }

    @Test fun exactSizeAcceptedOneByteMoreRejected() {
        val limit = 256 * 1024
        assertEquals(limit, readTimedText(ByteArray(limit) { 65 }.inputStream()).length)
        assertThrows(IllegalArgumentException::class.java) {
            readTimedText(ByteArray(limit + 1) { 65 }.inputStream())
        }
    }

    @Test fun malformedAndBinaryInputRejected() {
        assertThrows(CharacterCodingException::class.java) {
            readTimedText(byteArrayOf(0xE5.toByte(), 0x80.toByte()).inputStream())
        }
        assertThrows(IllegalArgumentException::class.java) {
            readTimedText(byteArrayOf(64, 0, 62).inputStream())
        }
    }
}
