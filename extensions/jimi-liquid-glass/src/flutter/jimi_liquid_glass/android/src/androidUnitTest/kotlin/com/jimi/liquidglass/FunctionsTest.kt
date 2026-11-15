// 测试阅读说明：本文件覆盖“Functions”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.webkit.WebView
import android.widget.LinearLayout
import java.io.File
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33], manifest = Config.NONE)
class FunctionsTest {
    private fun pack(activity: Activity): File =
        File(activity.filesDir, "data/function_library/" + "a".repeat(64) + "/packages/" + "b".repeat(64)).apply {
            mkdirs()
            File(this, "index.html").writeText("<script>document.body.textContent='test'</script>")
            File(this, "style.css").writeText("body{color:black}")
        }

    @Test fun filesAreRestrictedToTheSelectedPackAndVirtualHttpsOrigin() {
        val owner = Robolectric.buildActivity(Activity::class.java).setup()
        val root = pack(owner.get())
        try {
            val files = FunctionFiles(owner.get(), root.path, "one.invalid")
            assertEquals(File(root, "index.html"), files.resolve("index.html"))
            assertNull(files.resolve("../../../../secrets.json"))
            assertNull(files.resolve("/index.html"))
            assertNull(files.resolve("..\\secret"))
            File(root, ".metadata.json").writeText("{}")
            assertNull(files.resolve(".metadata.json"))
            val local = files.response(Uri.parse("https://one.invalid/index.html"))
            assertEquals(200, local.statusCode)
            assertEquals("text/html", local.mimeType)
            assertTrue(local.responseHeaders["Content-Security-Policy"]!!.contains("frame-src 'none'"))
            assertTrue(local.responseHeaders["Content-Security-Policy"]!!.contains("sandbox allow-scripts"))
            local.data.close()
            for (url in listOf("file://" + root.path + "/index.html", "https://other.invalid/index.html",
                "https://one.invalid:443/index.html", "http://one.invalid/index.html",
                "https://one.invalid/../../../../secret")) {
                assertEquals(url, 404, files.response(Uri.parse(url)).statusCode)
            }
            assertThrows(IllegalArgumentException::class.java) {
                FunctionFiles(owner.get(), owner.get().filesDir.path, "one.invalid")
            }
        } finally { root.parentFile!!.parentFile!!.deleteRecursively(); owner.pause().stop().destroy() }
    }

    @Test fun featureWebviewHasNoFileAccessNetworkOrDurableBrowserStorage() {
        val owner = Robolectric.buildActivity(Activity::class.java).setup()
        val root = pack(owner.get())
        val viewer = Robolectric.buildActivity(NativeFunctionActivity::class.java,
            Intent(owner.get(), NativeFunctionActivity::class.java)
                .putExtra("root", root.path).putExtra("entry", "index.html").putExtra("name", "测试"))
        try {
            viewer.setup()
            val content = viewer.get().findViewById<android.view.ViewGroup>(android.R.id.content)
            val web = (content.getChildAt(0) as LinearLayout).getChildAt(1) as WebView
            assertTrue(web.settings.javaScriptEnabled)
            assertFalse(web.settings.allowFileAccess)
            assertFalse(web.settings.allowContentAccess)
            assertFalse(web.settings.domStorageEnabled)
            assertFalse(web.settings.databaseEnabled)
            assertTrue(web.settings.blockNetworkLoads)
            viewer.pause().stop()
            assertTrue(viewer.get().isFinishing)
        } finally { viewer.destroy(); root.parentFile!!.parentFile!!.deleteRecursively(); owner.pause().stop().destroy() }
    }

    @Test fun draggedFunctionsShiftIntoTheInsertionGapWithNoDuplicateIds() {
        val ids = listOf("a", "b", "c", "d")
        assertEquals(listOf("b", "c", "d", "a"), reorderedFunctions(ids, "a", 3))
        assertEquals(ids, reorderedFunctions(listOf("b", "c", "d", "a"), "a", 0))
        assertSame(ids, reorderedFunctions(ids, "missing", 0))
        assertSame(ids, reorderedFunctions(ids, "a", 9))
        assertSame(ids, reorderedFunctions(ids, "b", 1))
    }
}
