"""Offline shortcut checks with the real mobile controller and inert transport."""
import unittest
from types import SimpleNamespace

from flet.controls.control_event import get_event_field_type

from jimi_floating_ball import RETURN_HOME, shortcut_ids
from test_ui_versions import UIVersionTests, walk


class FloatingShortcutTests(unittest.TestCase):
    setUp = UIVersionTests.setUp

    def make_ui(self, style="new", *, oxygen=True):
        ui = UIVersionTests.make_ui(self, style)
        ui._floating_ball_ready = ui._startup_access_ready = True
        ui.session["phone"] = "local-shortcut-test"
        if oxygen:
            ui.switch_edition()
        return ui

    def test_empty_choices_and_unknown_persisted_ids(self):
        self.assertEqual(shortcut_ids({}), ["life", "search", "home", "chat", "mine"])
        self.assertEqual(shortcut_ids({"floating_ball_targets": []}), [])
        self.assertEqual(shortcut_ids({"floating_ball_targets": ["chat", "unknown", "chat", None, "home"]}),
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

    def test_return_home_works_even_without_saved_shortcuts(self):
        ui = self.make_ui()
        ui.store.settings.update(floating_ball_enabled=True, floating_ball_targets=[])
        ui.show_primary("mine", animate=False)
        shortcuts = ui._floating_shortcuts
        shortcuts.open()
        self.assertTrue(ui._secondary_stack)
        shortcuts.handle(SimpleNamespace(action=RETURN_HOME))
        self.assertFalse(ui._secondary_stack)
        self.assertEqual(ui.active_tab, "home")

    def test_hydrogen_disables_native_overlay_and_preserves_oxygen_preferences(self):
        ui = self.make_ui(oxygen=False)
        ui.store.settings.update(floating_ball_enabled=True, floating_ball_targets=["search"])
        shortcuts = ui._floating_shortcuts
        shortcuts.sync()
        self.assertFalse(shortcuts.settings_card().visible)
        self.assertIn(shortcuts.control, ui.page.overlay)
        self.assertFalse(shortcuts.control.enabled)
        shortcuts.open()
        shortcuts.handle(SimpleNamespace(action="manage"))
        self.assertFalse(ui._secondary_stack)
        ui.switch_edition()
        self.assertTrue(shortcuts.settings_card().visible)
        self.assertTrue(shortcuts.control.enabled)
        self.assertEqual([target["id"] for target in shortcuts.control.targets], ["search"])
        ui.switch_edition()
        self.assertFalse(shortcuts.settings_card().visible)
        self.assertFalse(shortcuts.control.enabled)
        self.assertEqual(shortcuts.control.targets, [])
        shortcuts.handle(SimpleNamespace(action=RETURN_HOME))
        self.assertEqual(ui.active_tab, "mine")
        self.assertTrue(ui.store.settings["floating_ball_enabled"])
        self.assertEqual(ui.store.settings["floating_ball_targets"], ["search"])
        ui.switch_edition()
        self.assertTrue(shortcuts.control.enabled)
        self.assertEqual([target["id"] for target in shortcuts.control.targets], ["search"])

    def test_position_tracks_detail_stack(self):
        import flet as ft
        ui = self.make_ui()
        ui.store.settings["floating_ball_enabled"] = True
        shortcuts = ui._floating_shortcuts
        shortcuts.sync()
        primary = shortcuts.control.bottom_offset
        shortcuts.open()
        self.assertLess(shortcuts.control.bottom_offset, primary)
        ui.show_secondary(ft.Container(), kind="ai", animate=False)
        self.assertGreater(shortcuts.control.bottom_offset, 16)
        ui._pop_secondary_now()
        self.assertEqual(shortcuts.control.bottom_offset, 16)
        ui._pop_secondary_now()
        self.assertEqual(shortcuts.control.bottom_offset, primary)

    def test_oxygen_feed_actions_stay_above_the_enabled_ball(self):
        from jimi_oxygen_feed import _feed
        ui = self.make_ui()
        ui.store.settings["edition"] = "oxygen"
        ui.active_tab = "home"
        feed = _feed(ui)
        post = {"id": "1", "kind": "text", "text": "本地测试"}
        normal = feed.card(post, inline=True).content.controls[-1]
        ui.store.settings["floating_ball_enabled"] = True
        ui._floating_shortcuts.sync()
        reserved = feed.card(post, inline=True).content.controls[-1]
        self.assertGreater(reserved.bottom, normal.bottom)
        self.assertGreaterEqual(reserved.bottom, ui._floating_shortcuts.control.bottom_offset + 48)

    def test_oxygen_assistant_moves_above_its_composer_and_restores_position(self):
        ui = self.make_ui()
        ui.store.settings["floating_ball_enabled"] = True
        shortcuts = ui._floating_shortcuts
        shortcuts.sync()
        ui.show_primary("search", animate=False)
        normal = shortcuts.control.bottom_offset
        assistant = ui._oxygen_search
        assistant._select(1)
        raised = shortcuts.control.bottom_offset
        self.assertGreaterEqual(raised, ui._primary_navigation_clearance() + 68)
        ui.show_primary("mine", animate=False)
        self.assertEqual(shortcuts.control.bottom_offset, normal)
        ui.show_primary("search", animate=False)
        self.assertEqual(shortcuts.control.bottom_offset, raised)
        assistant._select(2)
        self.assertEqual(shortcuts.control.bottom_offset, normal)
