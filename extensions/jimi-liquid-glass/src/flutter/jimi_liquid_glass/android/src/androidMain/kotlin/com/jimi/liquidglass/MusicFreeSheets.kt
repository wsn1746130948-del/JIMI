package com.jimi.liquidglass

import android.util.JsonReader
import android.util.JsonToken
import org.json.JSONObject

/** Only reads playable song entries from a user-selected MusicFree export.
 * A backup may carry settings, plugin URLs, installation IDs and headers.
 * None of those fields become music, code, a grant or part of the UI. */
internal object MusicFreeSheets {
    class MissingAudio : IllegalArgumentException()

    fun read(text: String, add: (JSONObject) -> Unit): Int {
        var total = 0
        JsonReader(text.reader()).use { input ->
            fun song() {
                if (input.peek() != JsonToken.BEGIN_OBJECT) return input.skipValue()
                val row = JSONObject()
                var restricted = false
                input.beginObject()
                while (input.hasNext()) {
                    val key = input.nextName()
                    if (key == "freeTrialInfo" && input.peek() != JsonToken.NULL) {
                        restricted = true
                        input.skipValue()
                    } else if (key in restrictedFields && input.peek() == JsonToken.BOOLEAN) {
                        val value = input.nextBoolean()
                        if (value != (key == "is_streamable")) restricted = true
                    } else if (key == "duration" && input.peek() == JsonToken.NUMBER) {
                        input.nextString().toDoubleOrNull()?.takeIf { it in 1.0..86400.0 }?.let { row.put(key,it.toInt()) }
                    } else if (key in fields && input.peek() == JsonToken.STRING) {
                        val value = input.nextString()
                        if (value.length <= 4096) row.put(key,value)
                    } else input.skipValue()
                }
                input.endObject()
                if (row.has("title") || row.has("name")) {
                    total++
                    if (!restricted && row.has("url")) add(row)
                }
            }
            fun playlist() {
                if (input.peek() != JsonToken.BEGIN_OBJECT) return input.skipValue()
                input.beginObject()
                while (input.hasNext()) {
                    if (input.nextName() == "musicList" && input.peek() == JsonToken.BEGIN_ARRAY) {
                        input.beginArray()
                        while (input.hasNext()) song()
                        input.endArray()
                    } else input.skipValue()
                }
                input.endObject()
            }
            fun sections(root: Boolean) {
                input.beginObject()
                while (input.hasNext()) {
                    val key = input.nextName()
                    when {
                        root && key == "sections" && input.peek() == JsonToken.BEGIN_OBJECT -> sections(false)
                        key in groups && input.peek() == JsonToken.BEGIN_ARRAY -> {
                            input.beginArray()
                            while (input.hasNext()) playlist()
                            input.endArray()
                        }
                        else -> input.skipValue()
                    }
                }
                input.endObject()
            }
            sections(true)
            require(input.peek() == JsonToken.END_DOCUMENT)
        }
        return total
    }

    private val groups = setOf("musicSheets","starredPlaylists")
    private val restrictedFields = setOf("isTrial","isPreview","previewOnly","is_stream_gated","is_streamable")
    private val fields = setOf("title","name","artist","url","artwork","album","isrc","duration")
    fun looksLikeBackup(text: String): Boolean =
        text.startsWith("{") && groups.any { text.contains("\"$it\"") }
}
