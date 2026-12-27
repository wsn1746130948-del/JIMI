/*
 * Windows JIMI integration for Animeko, distributed under GNU AGPLv3.
 * Upstream: https://github.com/open-ani/animeko
 */
package me.him188.ani.app.desktop

import java.nio.channels.Channels
import java.nio.charset.StandardCharsets
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.Path
import java.nio.file.StandardCopyOption
import java.nio.file.StandardOpenOption
import java.time.Instant

/** Single-user inbox. JIMI publishes a complete request with an atomic rename. */
internal object JimiDesktopEpisodeBridge {
    private val inbox: Path by lazy {
        val localAppData = System.getenv("LOCALAPPDATA")?.takeIf { it.isNotBlank() }
            ?: Path.of(System.getProperty("user.home"), "AppData", "Local").toString()
        Path.of(localAppData, "JimiTalk", "AnimekoBridge", "open-v1.txt")
    }
    private val format = Regex("""([0-9]{1,12}) ([0-9]{1,10}) ([0-9]{1,10})\r?\n""")

    data class Selection(val subjectId: Int, val episodeId: Int?)

    fun take(): Selection? {
        if (!Files.isRegularFile(inbox, LinkOption.NOFOLLOW_LINKS)) return null
        val claimed = inbox.resolveSibling("read-v1.txt")
        try {
            Files.deleteIfExists(claimed)
            Files.move(inbox, claimed, StandardCopyOption.ATOMIC_MOVE)
        } catch (_: java.io.IOException) {
            // An overlapping filesystem operation can be retried on the next tick.
            return null
        }
        return try {
            val content = Files.newByteChannel(claimed, StandardOpenOption.READ, LinkOption.NOFOLLOW_LINKS).use {
                Channels.newInputStream(it).readNBytes(128)
            }
            if (content.size >= 128) return null
            val fields = format.matchEntire(String(content, StandardCharsets.US_ASCII)) ?: return null
            val createdAt = fields.groupValues[1].toLongOrNull() ?: return null
            if (Instant.now().epochSecond - createdAt !in -5L..180L) return null
            val subjectId = fields.groupValues[2].toIntOrNull()?.takeIf { it > 0 } ?: return null
            val episodeId = fields.groupValues[3].toIntOrNull()?.takeIf { it >= 0 } ?: return null
            Selection(subjectId, episodeId.takeIf { it > 0 })
        } catch (_: java.io.IOException) {
            null
        } finally {
            runCatching { Files.deleteIfExists(claimed) }
        }
    }
}
