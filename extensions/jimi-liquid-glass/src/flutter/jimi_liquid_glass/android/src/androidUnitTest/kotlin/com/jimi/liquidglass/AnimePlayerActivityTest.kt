package com.jimi.liquidglass

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ActivityInfo
import android.content.pm.ApplicationInfo
import android.content.res.Configuration
import android.view.View
import android.view.ViewGroup
import androidx.media3.ui.PlayerView
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33])
class AnimePlayerActivityTest {
    class HostWithRemovedAlias : Activity() {
        override fun startActivity(intent: Intent) {
            if (intent.component?.className == FullAnimeko.ENTRY) {
                throw ActivityNotFoundException()
            }
            super.startActivity(intent)
        }
    }

    private fun registerAnimeApp(host: Activity, pkg: String) {
        val pm = shadowOf(host.packageManager)
        val entry = ActivityInfo().apply {
            packageName = pkg
            name = "$pkg.ReaderActivity"
            applicationInfo = ApplicationInfo().apply { packageName = pkg }
            exported = true
        }
        pm.addOrUpdateActivity(entry)
        val component = ComponentName(pkg, entry.name)
        pm.addIntentFilterForActivity(component, IntentFilter(Intent.ACTION_MAIN).apply {
            addCategory(Intent.CATEGORY_LAUNCHER)
        })
        pm.addIntentFilterForActivity(component, IntentFilter(Intent.ACTION_VIEW).apply {
            addCategory(Intent.CATEGORY_DEFAULT)
            addCategory(Intent.CATEGORY_BROWSABLE)
            addDataScheme("ani")
            addDataAuthority("subjects", null)
            addDataAuthority("episodes", null)
        })
    }

    private fun embeddedAlias(host: Activity) = ActivityInfo().apply {
        packageName = host.packageName
        applicationInfo = host.applicationInfo
        name = FullAnimeko.ENTRY
        targetActivity = "me.him188.ani.android.activity.MainActivity"
        exported = false
    }

    @Test fun fullHostAcceptsOnlyAnInstalledPrivateAliasInTheJimiPackage() {
        val host = Robolectric.buildActivity(Activity::class.java).create().get()
        assertFalse(FullAnimeko.available(host))
        assertFalse(FullAnimeko.open(host, 7, null, null))
        val alias = embeddedAlias(host).apply { exported = true }
        val pm = shadowOf(host.packageManager)
        pm.addOrUpdateActivity(alias)
        assertFalse(FullAnimeko.available(host))
        alias.exported = false
        pm.addOrUpdateActivity(alias)
        assertTrue(FullAnimeko.available(host))
        assertFalse(FullAnimeko.open(host, -1, null, null))
        assertFalse(FullAnimeko.open(host, "7/extra", null, null))
        assertFalse(FullAnimeko.open(host, Int.MAX_VALUE.toLong() + 1, null, null))
        assertFalse(FullAnimeko.open(host, 7.0, null, null))
        assertFalse(FullAnimeko.open(host, 0, 200, null))
        assertFalse(FullAnimeko.open(host, 7, -1, null))
        assertTrue(FullAnimeko.open(host, 7, null, null))
        val request = shadowOf(host).nextStartedActivity
        assertEquals(host.packageName, request.component?.packageName)
        assertEquals(FullAnimeko.ENTRY, request.component?.className)
        assertEquals("ani://subjects/7?ep=1", request.data.toString())
        assertNull(request.extras)
    }

    @Test fun embeddedPlayerReceivesShareContextAndExactEpisodeAheadOfOtherApps() {
        val host = Robolectric.buildActivity(Activity::class.java).create().get()
        val scope = "a".repeat(64)
        registerAnimeApp(host, "example.other")
        assertFalse(FullAnimeko.available(host))
        assertFalse(FullAnimeko.open(host, 7, null, null))
        registerAnimeApp(host, FullAnimeko.OFFICIAL_PACKAGE)
        assertTrue(FullAnimeko.available(host))
        assertTrue(FullAnimeko.open(host, 0L, null, scope))
        val official = shadowOf(host).nextStartedActivity
        assertEquals(FullAnimeko.OFFICIAL_PACKAGE, official.component?.packageName)
        assertTrue(official.hasCategory(Intent.CATEGORY_LAUNCHER))
        assertNull(official.extras)
        shadowOf(host.packageManager).addOrUpdateActivity(embeddedAlias(host))
        assertTrue(FullAnimeko.open(host, 400602L, 123, scope))
        val episode = shadowOf(host).nextStartedActivity
        assertEquals(ComponentName(host, FullAnimeko.ENTRY), episode.component)
        assertEquals("ani://episodes/123", episode.dataString)
        assertEquals(400602, episode.getIntExtra("jimi.anime.subject", 0))
        assertEquals(scope, episode.getStringExtra("jimi.share.scope"))
    }

    @Test fun privateAliasFailingAtLaunchFallsBackWithoutDisclosingAccountScope() {
        val host = Robolectric.buildActivity(HostWithRemovedAlias::class.java).create().get()
        shadowOf(host.packageManager).addOrUpdateActivity(embeddedAlias(host))
        val scope = "b".repeat(64)
        assertFalse(FullAnimeko.open(host, 7, 29, scope))
        registerAnimeApp(host, FullAnimeko.OFFICIAL_PACKAGE)
        assertTrue(FullAnimeko.open(host, 7, 29, scope))
        val intent = shadowOf(host).nextStartedActivity
        assertEquals(FullAnimeko.OFFICIAL_PACKAGE, intent.component?.packageName)
        assertEquals("ani://episodes/29", intent.dataString)
        assertNull(intent.extras)
    }

    @Test fun opensOnlyAnInternalActivityWithAnHttpsStream() {
        val host = Robolectric.buildActivity(Activity::class.java).create().get()
        val stream = "https://127.0.0.1:1/episode.m3u8"
        val referer = "https://example.org/episode/2"
        assertFalse(AnimePlayerActivity.open(host, "file:///data/private", "第 2 集", null))
        assertFalse(AnimePlayerActivity.open(host, stream, "第 2 集", "$referer\r\nInjected: x"))
        assertFalse(AnimePlayerActivity.open(host, "https://name:password@example.org/show", "", null))
        assertTrue(AnimePlayerActivity.open(host, stream, "第 2 集", referer))
        val intent = shadowOf(host).nextStartedActivity
        assertEquals(AnimePlayerActivity::class.java.name, intent.component?.className)
        assertEquals(referer, intent.getStringExtra("referer"))
    }

    @Test fun playerIsAttachedOnlyWhileVisible() {
        val intent = Intent().putExtra("stream", "https://127.0.0.1:1/episode.mp4")
        val activity = Robolectric.buildActivity(AnimePlayerActivity::class.java, intent)
            .create().start().resume()
        fun playerView(view: View): PlayerView? {
            if (view is PlayerView) return view
            if (view is ViewGroup) for (i in 0 until view.childCount) {
                playerView(view.getChildAt(i))?.let { return it }
            }
            return null
        }
        val view = requireNotNull(playerView(activity.get().window.decorView))
        val first = view.player
        assertNotNull(first)
        activity.pause().stop()
        assertNull(view.player)
        activity.restart().start().resume()
        assertNotNull(view.player)
        assertNotSame(first, view.player)
        activity.pause().stop().destroy()
        assertNull(view.player)
    }

    @Test
    @Config(qualifiers = "port")
    fun floatingBallHidesOnlyWhileViewingAnAnimeEpisodeInLandscape() {
        val host = Robolectric.buildActivity(Activity::class.java).create().get()
        val windows = FloatingBallWindows.install(host.application)
        windows.configure(mapOf("enabled" to true))
        windows.onActivityResumed(host)
        val decor = host.window.decorView as ViewGroup
        val ball = decor.getChildAt(decor.childCount - 1)
        assertTrue(ball.contentDescription.toString().startsWith("悬浮球"))

        val portrait = Configuration(host.resources.configuration)
        val landscape = Configuration(portrait).apply { orientation = Configuration.ORIENTATION_LANDSCAPE }
        fun rotate(configuration: Configuration) {
            @Suppress("DEPRECATION")
            host.resources.updateConfiguration(configuration, host.resources.displayMetrics)
            decor.dispatchConfigurationChanged(configuration)
        }

        windows.setAnimeEpisodeVisible(host, true)
        assertEquals(View.VISIBLE, ball.visibility)
        rotate(landscape)
        assertEquals(View.INVISIBLE, ball.visibility)
        rotate(portrait)
        assertEquals(View.VISIBLE, ball.visibility)
        rotate(landscape)
        windows.setAnimeEpisodeVisible(host, false)
        assertEquals(View.VISIBLE, ball.visibility)
        windows.onActivityPaused(host)
        assertNull(ball.parent)
    }
}
