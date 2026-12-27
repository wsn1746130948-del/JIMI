package dev.wired.media

import java.io.InputStream
import java.nio.ByteBuffer

/** Some document providers cannot report length. Enforce the limit on bytes read. */
internal fun readTimedText(input: InputStream): String {
    val bytes = ByteArray(256 * 1024 + 1)
    var size = 0
    while (size < bytes.size) {
        val count = input.read(bytes, size, bytes.size - size)
        if (count == -1) break
        require(count > 0)
        size += count
    }
    require(size < bytes.size)
    val text = Charsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes, 0, size)).toString()
    require('\u0000' !in text)
    return text.removePrefix("\uFEFF")
}
