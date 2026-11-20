package com.jimi.oxygen.animeko

import android.app.Application
import android.content.Context
import android.content.ContextWrapper
import android.content.SharedPreferences
import android.os.Build
import android.webkit.WebView
import androidx.core.content.FileProvider
import androidx.startup.InitializationProvider
import java.io.File

// Different component classes let the Android manifest merger keep both hosts'
// file-sharing roots and AndroidX lifecycle providers.
class AnimekoFilesProvider : FileProvider()
class AnimekoLifecycleProvider : InitializationProvider()

object AnimekoHost {
    private val process: String by lazy {
        if (Build.VERSION.SDK_INT >= 28) {
            Application.getProcessName()
        } else {
            runCatching {
                File("/proc/self/cmdline").inputStream().use { stream ->
                    val bytes = ByteArray(256)
                    val count = stream.read(bytes).coerceAtLeast(0)
                    String(bytes, 0, count, Charsets.UTF_8).substringBefore('\u0000')
                }
            }.getOrDefault("")
        }
    }

    fun ownsProcess(base: Context): Boolean =
        process == base.packageName + ":jimi_animeko" || process == base.packageName + ":animeko_torrent_service"

    fun applicationContext(base: Context): Context {
        if (!ownsProcess(base)) return base
        if (Build.VERSION.SDK_INT >= 28 && process == base.packageName + ":jimi_animeko") {
            // Android requires a different Chromium profile for each process.
            WebView.setDataDirectorySuffix("jimi_animeko")
        }
        return scopedContext(base)
    }

    fun scopedContext(base: Context): Context = AnimekoContext(base)
}

// Storage namespacing keeps ordinary app files, Room, DataStore and WebView
// settings independent. Both runtimes still share one Android package/UID.
private class AnimekoContext(base: Context) : ContextWrapper(base) {
    private fun scoped(dir: File) = File(dir, "oxygen-animeko").apply { if (!isDirectory) mkdirs() }
    private val files by lazy { scoped(baseContext.filesDir) }
    private val cache by lazy { scoped(baseContext.cacheDir) }
    private val noBackup by lazy { scoped(baseContext.noBackupFilesDir) }

    override fun getFilesDir(): File = files
    override fun getCacheDir(): File = cache
    override fun getNoBackupFilesDir(): File = noBackup
    override fun getExternalFilesDir(type: String?): File? = baseContext.getExternalFilesDir(type)?.let(::scoped)
    override fun getExternalCacheDir(): File? = baseContext.externalCacheDir?.let(::scoped)
    override fun getDir(name: String, mode: Int): File = baseContext.getDir("jimi-animeko-" + name, mode)

    override fun getSharedPreferences(name: String, mode: Int): SharedPreferences =
        baseContext.getSharedPreferences("jimi-animeko-" + name, mode)

    override fun getDatabasePath(name: String): File {
        if (File(name).isAbsolute) return baseContext.getDatabasePath(name)
        val path = baseContext.getDatabasePath(name)
        return File(scoped(requireNotNull(path.parentFile)), path.name)
    }
}
