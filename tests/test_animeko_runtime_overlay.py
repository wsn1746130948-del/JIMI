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
            self.assertEqual({x.get(A + "name") for x in shell_app.findall("activity-alias")},
                             {"${applicationId}.JimiClassicIcon", "${applicationId}.JimiCatIcon"})
            entry = ani_app.find("activity-alias")
            self.assertEqual(entry.get(A + "name"), HOST + ".FullAnimekoActivity")
            self.assertEqual(entry.get(A + "exported"), "false")
            self.assertEqual(entry.get(A + "targetActivity"), ani_app.find("activity").get(A + "name"))
            self.assertEqual(ani_app.find("activity").get(A + "process"), ":jimi_animeko")
            self.assertFalse(ani_app.findall(".//intent-filter"))
            self.assertCountEqual([svc.get(A + "process") for svc in ani_app.findall("service")],
                                  [":animeko_torrent_service", ":animeko_torrent_service", ":jimi_animeko"])
            app = (src / "default/kotlin/AniApplication.kt").read_text("utf-8")
            self.assertIn("AnimekoHost.ownsProcess", app)
            self.assertIn("connectionManager.launchCheckLoop()", app)
            self.assertNotIn("launchTelemetryInitialization(", app)
            screen = (src / "default/kotlin/activity/MainActivity.kt").read_text("utf-8")
            self.assertIn("navigatorState.popBackOrNavigateToMain", screen)
            routes = (stage / "app/shared/src/commonMain/kotlin/ui/main/AniAppContent.kt").read_text("utf-8")
            self.assertIn("aniNavigator.navigateSettings(me.him188.ani.app.navigation.SettingsTab.MEDIA_SOURCE)", routes)
            self.assertTrue((src / "main/java/io/flutter/plugins/GeneratedPluginRegistrant.java").is_file())
            provider = next(x for x in shell_app.findall("provider") if x.get(A + "name") == HOST + ".AnimekoFilesProvider")
            self.assertEqual(provider.get(A + "process"), ":jimi_animeko")
            self.assertEqual(provider.get(A + "exported"), "false")
            logs = ET.parse(src / "main/res/xml/jimi_animeko_paths.xml").getroot().find("files-path")
            self.assertEqual(logs.get("path"), "logs/")
