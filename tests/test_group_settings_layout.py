"""Offline layout checks for the two adjacent group-owner actions."""
import inspect
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import flet as ft
import jimitalk_phone as app
from test_ui_versions import FakePage, walk


class GroupSettingsLayoutTests(unittest.TestCase):
    def test_owner_actions_are_compact_without_changing_permissions_or_callbacks(self):
        with tempfile.TemporaryDirectory(prefix="jimi-group-layout-", dir=REPOSITORY / "tests") as storage:
            with patch.dict("os.environ", {
                "FLET_APP_STORAGE_DATA": storage,
                "JIMITALK_SERVER_URL": "http://127.0.0.1:1",
            }), patch("urllib.request.urlopen", side_effect=AssertionError("No network in layout test")) as request, \
                    patch.object(socket, "create_connection", side_effect=AssertionError("No sockets")) as connect:
                for style in ("legacy", "new", "millennium"):
                    for owner in (True, False):
                        with self.subTest(style=style, owner=owner):
                            store = app.LocalStore()
                            store.settings.update(ui_version=style, phone="offline-owner")
                            store.save_settings()
                            ui = app.MobileUI(FakePage())
                            try:
                                group = {"id": "offline-group", "group_number": "1234567", "name": "本地群",
                                         "owner": ui.phone if owner else "other-owner", "member_details": []}
                                view = ui.build_group_settings_page(group)
                                if ui.modern_ui:
                                    app.modern_design.normalize_tree(ui, view)
                                elif ui.millennium_ui:
                                    app.millennium_design.normalize_tree(ui, view)
                                buttons = [control for control in walk(view) if isinstance(control, ft.TextButton)
                                           and control.content in ("更换群头像", "修改群名称")]
                                if not owner:
                                    self.assertEqual(buttons, [])
                                    continue
                                self.assertEqual([button.content for button in buttons], ["更换群头像", "修改群名称"])
                                pair = next(control for control in walk(view) if isinstance(control, ft.Column)
                                            and control.controls == buttons)
                                self.assertTrue(pair.tight)
                                self.assertEqual(pair.spacing, 2)
                                self.assertEqual(pair.horizontal_alignment, ft.CrossAxisAlignment.CENTER)
                                outer = next(control for control in walk(view) if isinstance(control, ft.Column)
                                             and pair in control.controls)
                                self.assertEqual(outer.spacing, 10)
                                self.assertEqual(len(outer.controls), 4)
                                self.assertTrue(inspect.iscoroutinefunction(buttons[0].on_click))
                                with patch.object(ui, "open_rename_group_dialog") as rename:
                                    buttons[1].on_click(None)
                                    rename.assert_called_once_with(group)
                            finally:
                                ui.stop()
                request.assert_not_called()
                connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
