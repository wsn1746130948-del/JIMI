"""Contract checks for the optional upstream Android host; no media or network access."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET

from tools.animeko_full.runtime_overlay import A, HOST, PACKAGE, UP, prepare_host


class RuntimeOverlayTest(unittest.TestCase):
    def test_refuses_in_place_edits(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, "separate disposable"):
                prepare_host(root, root, root)

    @unittest.skipUnless(os.environ.get("JIMI_ANIMEKO_SOURCE"), "requires pinned Animeko source tree")
    def test_pinned_android_host(self):
        up = Path(os.environ["JIMI_ANIMEKO_SOURCE"])
        repo = Path(__file__).resolve().parents[1]
        shell = Path(os.environ.get("JIMI_ANDROID_MAIN", repo / "build/flutter/android/app/src/main"))
        with TemporaryDirectory() as tmp:
            stage = Path(tmp)
            prepare_host(up, stage, shell)
            src = stage / "app/android/src"
            shell_app = ET.parse(src / "main/AndroidManifest.xml").getroot().find("application")
            ani_app = ET.parse(src / "default/AndroidManifest.xml").getroot().find("application")
            self.assertEqual(shell_app.get(A + "name"), UP + ".AniApplication")
            self.assertTrue(any(x.get(A + "name") == PACKAGE + ".MainActivity" for x in shell_app.findall("activity")))
            bridge = (src / "default/kotlin/com/jimi/oxygen/animeko/JimiAnimeBridge.kt").read_text("utf-8")
            self.assertIn("uiSettings.flow.first().searchSettings.nsfwMode", bridge)
            self.assertIn("if (mode == NsfwMode.HIDE) false else null", bridge)
            self.assertIn("SubjectSearchField.NSFW", bridge)
            self.assertIn('.put("nsfw", info.nsfw)', bridge)
            self.assertIn('.put("requires_reveal", info.nsfw && mode == NsfwMode.BLUR)', bridge)
            self.assertIn('401, 403, 451 -> Bundle().apply { putString("items", "[]") }', bridge)
            self.assertIn("if (item.nsfw ||", bridge)  # recommendations remain public
            self.assertEqual({x.get(A + "name") for x in shell_app.findall("activity-alias")},
                             {"${applicationId}.JimiClassicIcon", "${applicationId}.JimiCatIcon"})
            entry = ani_app.find("activity-alias")
            self.assertEqual(entry.get(A + "name"), HOST + ".FullAnimekoActivity")
            self.assertEqual(entry.get(A + "exported"), "false")
            self.assertEqual(entry.get(A + "targetActivity"), ani_app.find("activity").get(A + "name"))
            self.assertEqual(ani_app.find("activity").get(A + "process"), ":jimi_animeko")
            resources = shell_app.find("provider[@%s='%s']" % (
                A + "name", "org.jetbrains.compose.resources.AndroidContextProvider"))
            self.assertIsNotNone(resources)
            self.assertEqual(resources.get(A + "process"), ani_app.find("activity").get(A + "process"))
            self.assertEqual(resources.get(A + "exported"), "false")
            for name, process in (("JimiAnimeCatalog", ":jimi_animeko"), ("JimiAnimeShares", None)):
                endpoint = next(x for x in shell_app.findall("provider") if x.get(A + "name") == HOST + "." + name)
                self.assertEqual(endpoint.get(A + "process"), process)
                self.assertEqual(endpoint.get(A + "exported"), "false")
            self.assertFalse(ani_app.findall(".//intent-filter"))
            self.assertCountEqual([svc.get(A + "process") for svc in ani_app.findall("service")],
                                  [":animeko_torrent_service", ":animeko_torrent_service", ":jimi_animeko"])
            app = (src / "default/kotlin/AniApplication.kt").read_text("utf-8")
            self.assertIn("AnimekoHost.ownsProcess", app)
            self.assertIn("connectionManager.launchCheckLoop()", app)
            self.assertNotIn("launchTelemetryInitialization(", app)
            screen = (src / "default/kotlin/activity/MainActivity.kt").read_text("utf-8")
            self.assertIn("navigatorState.popBackOrNavigateToMain", screen)
            self.assertIn("navigateEpisodeDetails(sharedSubject, link.episodeId)", screen)
            self.assertIn("snapshotFlow { aniNavigator.backStack.lastOrNull() is NavRoutes.EpisodeDetail }", screen)
            self.assertIn("floatingBall.setAnimeEpisodeVisible(this@MainActivity, it)", screen)
            routes = (stage / "app/shared/src/commonMain/kotlin/ui/main/AniAppContent.kt").read_text("utf-8")
            self.assertIn("aniNavigator.navigateSettings(me.him188.ani.app.navigation.SettingsTab.MEDIA_SOURCE)", routes)
            self.assertIn('jimiShare(route.subjectId, null, title)', routes)
            self.assertIn('page.episodePresentation.episodeId to page.subjectPresentation.title', routes)
            episode_ui = stage / "app/shared/src/commonMain/kotlin/ui/subject/episode"
            for item in ("EpisodeVideo.kt", "details/components/ShareEpisodeDropdown.kt"):
                menu = (episode_ui / item).read_text("utf-8")
                self.assertIn("LocalJimiEpisodeShare.current", menu)
                self.assertIn("转发到 JIMI", menu)
            foundation = stage / "app/shared/ui-foundation/src/commonMain/kotlin/ui"
            image_stack = (foundation / "foundation/ScopedHttpClientHttpStack.kt").read_text("utf-8")
            self.assertIn("requestTimeoutMillis = if (trySmaller) 4_000 else 15_000", image_stack)
            self.assertIn("connectTimeoutMillis = if (trySmaller) 2_500 else 8_000", image_stack)
            self.assertIn("socketTimeoutMillis = if (trySmaller) 3_500 else 8_000", image_stack)
            self.assertIn("retry { maxRetries = 0 }", image_stack)
            self.assertIn("https://lain.bgm.tv/r/400/", image_stack)
            self.assertNotIn("https://lain.bgm.tv/r/800/", image_stack)
            self.assertNotIn("https://lain.bgm.tv/r/200/", image_stack)
            self.assertIn("https://lain.bgm.tv/pic/cover/m/", image_stack)
            self.assertIn("if (delivered) throw error", image_stack)
            self.assertIn('contentType in setOf("text/html", "application/xhtml+xml")', image_stack)
            self.assertIn('throw IOException("Image endpoint returned HTML")', image_stack)
            self.assertLess(image_stack.index('throw IOException("Image endpoint returned HTML")'),
                            image_stack.index("block(KtorResponse(response))"))
            cover = (foundation / "subject/SubjectCoverCard.kt").read_text("utf-8")
            self.assertIn("onError = { failed = true }", cover)
            self.assertIn("key(image, retry)", cover)
            self.assertIn("withContext(Dispatchers.IO)", cover)
            self.assertIn("sketch.downloadCache.withLock(image) { remove(image) }", cover)
            self.assertIn("Lang.settings_mediasource_retry", cover)
            self.assertFalse((stage / "utils/ktor-client/src/commonMain/kotlin/DefaultClient.kt").exists())
            self.assertTrue((src / "main/java/io/flutter/plugins/GeneratedPluginRegistrant.java").is_file())
            provider = next(x for x in shell_app.findall("provider") if x.get(A + "name") == HOST + ".AnimekoFilesProvider")
            self.assertEqual(provider.get(A + "process"), ":jimi_animeko")
            self.assertEqual(provider.get(A + "exported"), "false")
            logs = ET.parse(src / "main/res/xml/jimi_animeko_paths.xml").getroot().find("files-path")
            self.assertEqual(logs.get("path"), "logs/")
