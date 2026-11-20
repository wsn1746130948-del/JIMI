package com.jimi.liquidglass

import android.app.Activity
import android.content.Intent
import android.content.pm.ActivityInfo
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
    @Test fun fullHostAcceptsOnlyAnInstalledPrivateAliasInTheJimiPackage() {
        val host = Robolectric.buildActivity(Activity::class.java).create().get()
        assertFalse(FullAnimeko.available(host))
        assertFalse(FullAnimeko.open(host, 7))
        val alias = ActivityInfo().apply {
            packageName = host.packageName
            applicationInfo = host.applicationInfo
            name = FullAnimeko.ENTRY
            targetActivity = "me.him188.ani.android.activity.MainActivity"
            exported = true
        }
        val pm = shadowOf(host.packageManager)
        pm.addOrUpdateActivity(alias)
        assertFalse(FullAnimeko.available(host))
        alias.exported = false
        pm.addOrUpdateActivity(alias)
        assertTrue(FullAnimeko.available(host))
        assertFalse(FullAnimeko.open(host, -1))
        assertFalse(FullAnimeko.open(host, "7/extra"))
        assertTrue(FullAnimeko.open(host, 7))
        val request = shadowOf(host).nextStartedActivity
        assertEquals(host.packageName, request.component?.packageName)
        assertEquals(FullAnimeko.ENTRY, request.component?.className)
        assertEquals("ani://subjects/7", request.data.toString())
        assertNull(request.extras)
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
}
