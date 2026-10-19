"""First-use film is optional; no production account/server is involved."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from jimi_welcome import WELCOME_EDITION, show_startup_welcome


class WelcomeIntroTests(unittest.TestCase):
    def make_ui(self, platform="android"):
        native = SimpleNamespace(show_welcome=AsyncMock(return_value={"available": True, "shown": True}))
        return SimpleNamespace(page=SimpleNamespace(platform=platform), _stopped=False,
            _app_icon_service=lambda: native, native=native)

    def test_first_use_requests_only_local_movie_and_stable_edition(self):
        ui = self.make_ui()
        with patch("jimi_update_boot.asset_path", return_value="D:/private/intro/jimi-welcome.mp4"), \
                patch("jimi_welcome.Path.is_file", return_value=True):
            self.assertTrue(asyncio.run(show_startup_welcome(ui)))
            self.assertFalse(asyncio.run(show_startup_welcome(ui)))
            ui.native.show_welcome.assert_awaited_once()
            self.assertEqual(ui.native.show_welcome.call_args.args[1], WELCOME_EDITION)
            self.assertEqual(ui.native.show_welcome.call_args.kwargs, {"replay": False})
            self.assertTrue(asyncio.run(show_startup_welcome(ui, replay=True)))

    def test_missing_asset_and_desktop_leave_original_startup_usable(self):
        for platform, exists in (("android", False), ("windows", True), ("ios", True)):
            ui = self.make_ui(platform)
            with patch("jimi_welcome.Path.is_file", return_value=exists):
                self.assertFalse(asyncio.run(show_startup_welcome(ui)))
            ui.native.show_welcome.assert_not_awaited()

    def test_unavailable_or_failed_native_player_does_not_break_startup(self):
        for value in ({"available": False}, {"available": True, "shown": False}, None):
            ui = self.make_ui()
            ui.native.show_welcome.return_value = value
            with patch("jimi_welcome.Path.is_file", return_value=True):
                self.assertFalse(asyncio.run(show_startup_welcome(ui)))
        for error in (TimeoutError(), RuntimeError("old native APK")):
            ui = self.make_ui()
            ui.native.show_welcome.side_effect = error
            with patch("jimi_welcome.Path.is_file", return_value=True):
                self.assertFalse(asyncio.run(show_startup_welcome(ui)))
        ui = self.make_ui()
        del ui.native.show_welcome
        with patch("jimi_welcome.Path.is_file", return_value=True):
            self.assertFalse(asyncio.run(show_startup_welcome(ui)))

    def test_stopped_ui_never_mounts_a_late_window(self):
        ui = self.make_ui()
        ui._stopped = True
        self.assertFalse(asyncio.run(show_startup_welcome(ui)))
        ui.native.show_welcome.assert_not_awaited()
