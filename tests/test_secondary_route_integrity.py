"""Offline checks for the secondary entry contract shared by all themes."""
import unittest
from unittest.mock import patch

import test_liquid_contacts as fixtures
from test_ui_versions import ft


class SecondaryIdentityTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def test_replace_preserves_native_and_fallback_route_identity(self):
        for native in (False, True):
            with self.subTest(native=native):
                ui = self.make_ui("legacy")
                ui._native_scene_motion = native
                ui._mount_scene_host()
                ui.show_secondary(ft.Container(), kind="group_settings", animate=False)
                entry = ui._secondary_stack[-1]
                self.assertEqual(bool(entry.get("native_frame")), native)
                frame, ready, body = entry["surface"], entry["ready"], entry["body"]
                prior = body.content
                serial, epoch = ui._secondary_serial, entry.get("motion_epoch")
                updated = ft.Container(content=ft.Text("更新后"))
                updated._group_settings_list = ft.ListView()
                updated._group_settings_data = {"id": "new"}
                with patch.object(ui, "_transition_source") as source:
                    ui.show_secondary(updated, kind="group_settings", replace=True)
                    source.assert_not_called()
                self.assertIs(entry, ui._secondary_stack[-1])
                self.assertIs(frame, entry["surface"])
                self.assertIs(body, entry["body"])
                self.assertIs(ready, entry["ready"])
                self.assertTrue(ready.is_set())
                self.assertNotEqual(id(body.content), id(prior))
                self.assertIs(entry["group_settings_view"], updated)
                self.assertIs(entry["group_settings_data"], updated._group_settings_data)
                self.assertEqual((ui._secondary_serial, entry.get("motion_epoch")), (serial, epoch))

    def test_fallback_consumes_source_before_preparing_content_and_never_on_denial(self):
        ui = self.make_ui("legacy")
        ui._native_scene_motion = False
        bounds = (15.0, 40.0, 20.0, 450.0)
        calls = []

        def source(origin, fullscreen):
            calls.append("geometry")
            return bounds, 17, None

        with patch.object(ui, "_transition_source", source), \
                patch.object(ui, "_hide_detail_scrollbars", side_effect=lambda _: calls.append("content")):
            with patch.object(ui, "feature_enabled", return_value=False):
                ui.show_secondary(ft.Container(), kind="account")
                self.assertEqual(calls, [])
            ui.show_secondary(ft.Container(), kind="account")
        self.assertEqual(calls, ["geometry", "content"])
        entry = ui._secondary_stack[-1]
        self.assertEqual(entry["bounds"], bounds)
        self.assertEqual(entry["radius"], 17)
        self.assertEqual(entry["reveal_ms"], 420)
        self.assertFalse(entry["ready"].is_set())
