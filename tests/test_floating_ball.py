"""Offline shortcut checks with the real mobile controller and inert transport."""
import unittest
from types import SimpleNamespace

from flet.controls.control_event import get_event_field_type

from jimi_floating_ball import shortcut_ids
from test_ui_versions import UIVersionTests, walk


class FloatingShortcutTests(unittest.TestCase):
    setUp = UIVersionTests.setUp

    def make_ui(self, style="new"):
        ui = UIVersionTests.make_ui(self, style)
        ui._floating_ball_ready = ui._startup_access_ready = True
        ui.session["phone"] = "local-shortcut-test"
        return ui

    def test_empty_choices_and_unknown_persisted_ids(self):
        self.assertEqual(shortcut_ids({}, False), ["chat", "search", "mine"])
        self.assertEqual(shortcut_ids({"floating_ball_targets": []}, True), [])
        self.assertEqual(shortcut_ids({"floating_ball_targets": ["chat", "unknown", "chat", None, "home"]}, False),
                         ["chat", "home"])

    def test_one_overlay_with_resolved_event_and_parent_flag(self):
        ui = self.make_ui()
        from jimi_liquid_glass import FloatingBallActionEvent
        shortcuts = ui._floating_shortcuts
        ui.store.settings["floating_ball_enabled"] = True
        shortcuts.sync()
        control = shortcuts.control
        self.assertTrue(control.enabled)
        self.assertIs(get_event_field_type(control, "on_action"), FloatingBallActionEvent)
        shortcuts.sync()
        self.assertEqual(ui.page.overlay.count(control), 1)
        ui._feature_flags.flags["appearance"] = False
        shortcuts.sync()
        self.assertFalse(control.enabled)
        shortcuts.detach()
        self.assertNotIn(control, ui.page.overlay)
        self.assertIsNone(shortcuts.control)

    def test_management_switch_persists_and_route_cleans_secondary_pages(self):
        import flet as ft
        ui = self.make_ui("legacy")
        shortcuts = ui._floating_shortcuts
        shortcuts.open()
        body = ui._secondary_stack[-1]["body"]
        toggles = [control for control in walk(body) if isinstance(control, ft.Switch)]
        toggles[0].value = True
        toggles[0].on_change(SimpleNamespace(control=toggles[0]))
        self.assertTrue(ui.store.settings["floating_ball_enabled"])
        shortcuts.handle(SimpleNamespace(action="search"))
        self.assertEqual(ui.active_tab, "search")
        self.assertFalse(ui._secondary_stack)
        ui.store.settings["floating_ball_enabled"] = False
        shortcuts.handle(SimpleNamespace(action="mine"))
        self.assertEqual(ui.active_tab, "search")
