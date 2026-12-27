package com.jimi.oxygen.animeko

import android.app.Activity
import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.database.Cursor
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Binder
import android.os.Bundle
import android.os.Process
import android.os.SystemClock
import android.util.LruCache
import android.widget.Toast
import com.github.panpf.sketch.Sketch
import com.github.panpf.sketch.asBitmapOrNull
import com.github.panpf.sketch.request.ImageRequest
import com.github.panpf.sketch.request.ImageResult
import com.github.panpf.sketch.resize.Precision
import io.ktor.client.plugins.ClientRequestException
import java.io.ByteArrayOutputStream
import java.io.File
import java.time.LocalDate
import java.time.format.DateTimeParseException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeoutOrNull
import me.him188.ani.app.data.models.preference.NsfwMode
import me.him188.ani.app.data.network.AniApiProvider
import me.him188.ani.app.data.network.AniSubjectSearchService
import me.him188.ani.app.data.network.SubjectSearchField
import me.him188.ani.app.data.network.SubjectSearchFilters
import me.him188.ani.app.data.repository.subject.SubjectCollectionRepository
import me.him188.ani.app.data.repository.user.SettingsRepository
import me.him188.ani.app.domain.foundation.HttpClientProvider
import me.him188.ani.app.domain.foundation.ScopedHttpClientUserAgent
import me.him188.ani.app.domain.foundation.get
import me.him188.ani.app.ui.foundation.createDefaultSketch
import okio.Path.Companion.toPath
import org.json.JSONArray
import org.json.JSONObject
import org.koin.mp.KoinPlatform

/** Both endpoints are private to this APK. Their manifests select the process that owns the data. */
abstract class JimiCallProvider : ContentProvider() {
    override fun onCreate() = true
    override fun getType(uri: Uri): String? = null
    override fun query(uri: Uri, projection: Array<out String>?, selection: String?,
                       selectionArgs: Array<out String>?, sortOrder: String?): Cursor? = null
    override fun insert(uri: Uri, values: ContentValues?): Uri? = throw UnsupportedOperationException()
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int = throw UnsupportedOperationException()
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Int = throw UnsupportedOperationException()
}

class JimiAnimeCatalog : JimiCallProvider() {
    // Keep the exact URL used by Animeko, including its own image hosts. A
    // search already identified the subject; fetching its detail again wastes a round trip.
    private val searchCovers = LruCache<Int, String>(128)
    private val bangumiCover = Regex("https://lain[.]bgm[.]tv/(?:r/[0-9]{1,4}/)?(pic/cover/[lcmsg]/[A-Za-z0-9_/.-]+[.](?:jpe?g|png|webp))")

    companion object {
        // Android can publish a provider before Application.onCreate finishes starting Koin.
        val ready = CompletableDeferred<Unit>()
        private var sketch: Sketch? = null

        @Synchronized
        fun coverSketch(context: Context): Sketch {
            val app = context.applicationContext
            return sketch ?: createDefaultSketch(
                app, KoinPlatform.getKoin().get<HttpClientProvider>().get(ScopedHttpClientUserAgent.ANI),
                File(app.cacheDir, "image-cache").absolutePath.toPath(),
            ).also { sketch = it }
        }
    }

    override fun call(method: String, arg: String?, extras: Bundle?): Bundle? {
        if (Binder.getCallingUid() != Process.myUid()) return null
        if (method == "cover") return arg?.toIntOrNull()?.takeIf { it > 0 }?.let {
            cover(it, extras?.getBoolean("thumbnail") == true, extras?.getString("cover_url"))
        }
        if (method == "recommend") {
            val offset = extras?.getInt("offset", -1) ?: -1
            if (arg !in listOf("recent", "ranked") || offset !in 0..<1000) return null
            return recommend(arg == "recent", offset)
        }
        if (method != "search") return null
        val keyword = arg?.trim()?.takeIf { it.length in 1..100 } ?: return null
        return try {
            runBlocking {
                withTimeoutOrNull(10_000) {
                    ready.await()
                    val koin = KoinPlatform.getKoin()
                    val service = koin.get<AniSubjectSearchService>()
                    val mode = koin.get<SettingsRepository>().uiSettings.flow.first().searchSettings.nsfwMode
                    // Animeko treats null as INCLUDE and false as EXCLUDE. In its default BLUR
                    // mode the caller needs the flag to offer a separate reveal for each match.
                    val filters = SubjectSearchFilters(nsfw = if (mode == NsfwMode.HIDE) false else null)
                    val matches = service.searchSubjects(AniSubjectSearchService.sanitizeKeyword(keyword),
                        offset = 0, limit = 20, filters = filters,
                        fields = listOf(SubjectSearchField.NAME, SubjectSearchField.NSFW, SubjectSearchField.IMAGE_LARGE, SubjectSearchField.SUMMARY,
                            SubjectSearchField.AIR_DATE, SubjectSearchField.SCORE))
                    val rows = JSONArray()
                    for (row in matches.take(20)) {
                        val info = row.subjectInfo
                        if (info.subjectId <= 0 || info.displayName.isBlank() || (info.nsfw && mode == NsfwMode.HIDE)) continue
                        if (info.imageLarge.startsWith("https://") && info.imageLarge.length <= 1024)
                            searchCovers.put(info.subjectId, info.imageLarge)
                        rows.put(JSONObject().put("subject_id", info.subjectId).put("title", info.displayName.take(200))
                            .put("nsfw", info.nsfw)
                            .put("requires_reveal", info.nsfw && mode == NsfwMode.BLUR)
                            .put("cover_url", info.imageLarge.take(1024)).put("text", info.summary.take(300))
                            .put("air_date", info.airDate.toString()).put("score", info.ratingInfo.score))
                    }
                    Bundle().apply { putString("items", rows.toString()) }
                }
            }
        } catch (e: ClientRequestException) {
            // An access decision is final for this search. Only an unavailable catalogue
            // should trigger a lookup through the separate public fallback.
            when (e.response.status.value) {
                401, 403, 451 -> Bundle().apply { putString("items", "[]") }
                else -> null
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun recommend(recent: Boolean, offset: Int): Bundle? = try {
        runBlocking {
            withTimeoutOrNull(6_000L) {
                ready.await()
                val api = KoinPlatform.getKoin().get<AniApiProvider>()
                val limit = minOf(20, 1000 - offset)
                val page = api.trendsApi { getTrendingSubjects(offset = offset, limit = limit).body() }
                val today = LocalDate.now()
                val firstRecentDate = today.minusDays(120)
                val rows = JSONArray()
                for (row in page.items.take(limit)) {
                    val item = row.subject
                    if (item.nsfw || item.id !in 1L..Int.MAX_VALUE.toLong() || bangumiPath(item.imageLarge) == null) continue
                    val title = item.nameCn.trim().ifEmpty { item.name.trim() }
                    if (title.isEmpty()) continue
                    val airDate = try {
                        LocalDate.parse(item.airDate)
                    } catch (_: DateTimeParseException) {
                        continue
                    }
                    val score = item.score?.toDoubleOrNull()?.takeIf { it.isFinite() && it in 0.0..10.0 }
                    if (airDate.isAfter(today) || (recent && airDate.isBefore(firstRecentDate))) continue
                    if (!recent && (score == null || score < 8 || item.ratingTotal < 100)) continue
                    searchCovers.put(item.id.toInt(), item.imageLarge)
                    rows.put(JSONObject().put("subject_id", item.id).put("title", title.take(200))
                        .put("cover_url", item.imageLarge).put("text", item.summary.take(300))
                        .put("air_date", airDate.toString()).put("score", score ?: JSONObject.NULL))
                }
                // The offset tracks all upstream rows, including any we filtered out.
                val end = offset + minOf(limit, page.items.size)
                val next = end.takeIf { it > offset && it < 1000 && it.toLong() < page.total }
                Bundle().apply {
                    putString("recommendations", JSONObject().put("items", rows)
                        .put("next_offset", next ?: JSONObject.NULL).toString())
                }
            }
        }
    } catch (_: Exception) {
        null // Missing provider data or authentication cannot block the feed.
    }

    private fun bangumiPath(url: String?): String? = url?.takeIf { it.length <= 1024 }
        ?.let { bangumiCover.matchEntire(it)?.groupValues?.get(1) }
        ?.takeUnless { path -> path.split('/').any { it == "." || it == ".." } }

    private fun imageFile(path: String): Bundle? {
        val file = File(path)
        if (!file.isFile || file.length() !in 1..(8L * 1024 * 1024)) return null
        val size = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(path, size)
        if (!supportedPoster(size)) return null
        return Bundle().apply { putString("image_path", path) }
    }

    private fun supportedPoster(size: BitmapFactory.Options): Boolean =
        size.outWidth in 1..8192 && size.outHeight in 1..8192 && size.outWidth.toLong() * size.outHeight <= 28_000_000 &&
            size.outMimeType in setOf("image/jpeg", "image/png", "image/webp")

    private suspend fun cachedCover(sketch: Sketch, address: String): Bundle? =
        sketch.downloadCache.withLock(address) {
            openSnapshot(address)?.use { imageFile(it.data.toString()) }
        }

    private suspend fun readCover(host: Context, sketch: Sketch, address: String, thumbnail: Boolean): Bundle? {
        val path = bangumiPath(address)
        // Reuse originals and posters fetched by earlier versions under alternate keys.
        val keys = if (path == null) listOf(address) else listOf(
            address, "https://lain.bgm.tv/r/800/$path", "https://lain.bgm.tv/$path",
            "https://lain.bgm.tv/r/400/$path", "https://lain.bgm.tv/r/200/$path",
        )
        for (key in keys.distinct()) {
            cachedCover(sketch, key)?.let { return it }
        }

        // Follow the same Sketch image loading path as Animeko's detail page.
        val edge = if (thumbnail) 320 else 720
        val request = ImageRequest(host, address) {
            size(edge, edge)
            precision(Precision.LESS_PIXELS)
        }
        val result = sketch.execute(request) as? ImageResult.Success ?: return null
        cachedCover(sketch, address)?.let { return it }

        // Some decoded results have no reusable disk file. Keep Binder traffic bounded.
        val source = result.image.asBitmapOrNull() ?: return null
        val bitmap = if (source.config == Bitmap.Config.HARDWARE) {
            source.copy(Bitmap.Config.ARGB_8888, false) ?: return null
        } else source
        try {
            val limit = (if (thumbnail) 64 else 180) * 1024
            val bytes = ByteArrayOutputStream()
            for (quality in if (thumbnail) intArrayOf(84, 70) else intArrayOf(90, 78, 65)) {
                if (!bitmap.compress(Bitmap.CompressFormat.JPEG, quality, bytes)) return null
                if (bytes.size() in 1..limit) {
                    return Bundle().apply { putByteArray("image", bytes.toByteArray()) }
                }
                bytes.reset()
            }
            return null
        } finally {
            if (bitmap !== source) bitmap.recycle()
        }
    }

    private fun cover(subject: Int, thumbnail: Boolean, hint: String?): Bundle? {
        val host = context ?: return null
        return try {
            runBlocking {
                withTimeoutOrNull(if (thumbnail) 12_000L else 18_000L) {
                    ready.await()
                    val sketch = coverSketch(host)
                    val repo = KoinPlatform.getKoin().get<SubjectCollectionRepository>()
                    val saved = repo.getSubjectDisplayInfoOffline(subject).first()
                    val attempted = mutableSetOf<String>()
                    suspend fun read(url: String?): Bundle? {
                        if (url == null || !url.startsWith("https://") || url.length > 1024) return null
                        val key = bangumiPath(url) ?: url
                        return if (attempted.add(key)) readCover(host, sketch, url, thumbnail) else null
                    }
                    val known = searchCovers.get(subject) ?: saved?.imageLarge?.takeIf { it.isNotBlank() }
                        ?: saved?.imageThumb
                    for (url in listOf(known, hint?.takeIf { bangumiPath(it) != null })) {
                        read(url)?.let { return@withTimeoutOrNull it }
                    }
                    val resolved = withTimeoutOrNull(2_500L) {
                        repo.subjectCollectionFlow(subject).first().subjectInfo.imageLarge
                    }
                    read(resolved)
                }
            }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            null
        }
    }
}

class JimiAnimeShares : JimiCallProvider() {
    private var pending: Bundle? = null
    private var offeredAt = 0L

    @Synchronized
    override fun call(method: String, arg: String?, extras: Bundle?): Bundle? {
        if (Binder.getCallingUid() != Process.myUid() || arg == null || !arg.matches(Regex("[0-9a-f]{64}"))) return null
        if (SystemClock.elapsedRealtime() - offeredAt > 120_000) pending = null
        if (method == "take") {
            val result = pending?.takeIf { it.getString("scope") == arg } ?: return null
            pending = null
            return result
        }
        if (method != "offer" || extras == null) return null
        val subject = extras.getInt("subject_id")
        val episode = extras.getInt("episode_id")
        val title = extras.getString("title")?.trim()?.takeIf { it.length in 1..200 } ?: return null
        if (subject <= 0 || episode < 0) return null
        pending = Bundle().apply {
            putString("scope", arg)
            putInt("subject_id", subject)
            putInt("episode_id", episode)
            putString("title", title)
        }
        offeredAt = SystemClock.elapsedRealtime()
        return Bundle.EMPTY
    }
}

fun shareToJimi(activity: Activity, scope: String, subject: Int, episode: Int?, title: String) {
    val inbox = Uri.Builder().scheme("content").authority(activity.packageName + ".animeko.share").build()
    val data = Bundle().apply {
        putInt("subject_id", subject)
        putInt("episode_id", episode ?: 0)
        putString("title", title.trim().take(200))
    }
    try {
        if (activity.contentResolver.call(inbox, "offer", scope, data) == null) {
            Toast.makeText(activity, "暂时无法打开转发，请重试", Toast.LENGTH_SHORT).show()
            return
        }
        activity.startActivity(Intent().setClassName(activity.packageName, activity.packageName + ".MainActivity")
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        activity.finish()
    } catch (_: RuntimeException) {
        runCatching { activity.contentResolver.call(inbox, "take", scope, null) }
        Toast.makeText(activity, "暂时无法打开转发，请重试", Toast.LENGTH_SHORT).show()
    }
}
