"""Offline navigation and reading regressions on a real Flet control tree."""

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, labels, walk
from jimi_oxygen import DockChange, OxygenDock
from flet.controls.control_event import get_event_field_type


class OxygenShellTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def test_roundtrip_all_themes_preserves_identity_and_settings(self):
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui = self.make_ui(theme)
                session = ui.session
                ui.switch_edition()
                self.assertTrue(ui.oxygen_active)
                self.assertEqual(app.LocalStore().settings["edition"], "oxygen")
                self.assertEqual(ui.active_tab, "home")
                self.assertEqual(labels(ui.bottom_nav), ["生活", "搜索", "首页", "聊天", "我的"])
                ui.show_primary("life")
                self.assertIn("生活", labels(ui.screen_host))
                self.assertIn("开启定位后查看所在地区的天气", labels(ui.screen_host))
                ui.show_primary("search")
                self.assertIsNotNone(ui._oxygen_search)
                ui._oxygen_search._select(1)
                self.assertTrue(ui._oxygen_page_back())
                self.assertEqual(ui._oxygen_search.pane, 2)
                ui.show_primary("chat")
                ui.show_primary("mine")
                self.assertIn("切换至 JIMI Hydrogen", labels(ui.screen_host))
                ui.open_favorites_page()
                self.assertIn("我的收藏", labels(ui._secondary_stack[-1]["body"]))
                self.assertIn("搜索收藏", labels(ui._secondary_stack[-1]["body"]))
                ui.return_to_primary("mine")
                ui.switch_edition()
                self.assertFalse(ui.oxygen_active)
                self.assertEqual(app.LocalStore().settings["edition"], "hydrogen")
                self.assertEqual(ui.active_tab, "mine")
                self.assertIs(ui.session, session)
                self.assertEqual(ui.ui_version, theme)
                self.assertNotIn("生活", labels(ui.bottom_nav))

    def test_remote_gate_rebuilds_native_dock_and_restores_preference(self):
        ui = self.make_ui("new")
        ui._oxygen_dock_ready = ui._startup_access_ready = True
        ui.switch_edition()
        self.assertIsInstance(ui.bottom_nav.content, OxygenDock)
        dock = ui.bottom_nav.content
        self.assertIs(get_event_field_type(dock, "on_change"), DockChange)
        ui.page.offline_session.index = {dock._i: dock}
        ui.page.offline_session.after_event = AsyncMock()
        asyncio.run(dock._trigger_event("change", {"index": 0}))
        self.assertEqual(ui.active_tab, "life")
        ui._feature_flags.flags["oxygen_life"] = False
        ui.show_primary("life")
        self.assertEqual(labels(ui.screen_host), [])
        previous = dict(ui._feature_flags.flags)
        ui._feature_flags.flags["oxygen"] = False
        ui._apply_feature_switches(previous)
        self.assertFalse(ui.oxygen_active)
        self.assertNotIsInstance(ui.bottom_nav.content, OxygenDock)
        self.assertEqual(ui.store.settings["edition"], "oxygen")
        previous = dict(ui._feature_flags.flags)
        ui._feature_flags.flags["oxygen"] = True
        ui._apply_feature_switches(previous)
        self.assertEqual(ui.active_tab, "home")
        self.assertIsInstance(ui.bottom_nav.content, OxygenDock)

    def test_grant_is_account_scoped_and_is_never_written_in_settings(self):
        ui = self.make_ui("legacy")
        bridge = AsyncMock()
        with patch.object(ui, "_app_icon_service", return_value=bridge):
            asyncio.run(ui._remember_oxygen_token("test-grant"))
            scope = ui._oxygen_grant_scope()
            bridge.oxygen_grant.assert_awaited_once_with(scope, "save", "test-grant")
            self.assertNotIn("oxygen_token", app.LocalStore().settings)
            ui.session.pop("oxygen_token")
            bridge.oxygen_grant.return_value = "restored-grant"
            self.assertEqual(asyncio.run(ui._load_oxygen_token()), "restored-grant")
            ui.session["phone"] = "different"
            self.assertNotEqual(scope, ui._oxygen_grant_scope())
            ui.store.clear_session()
            self.assertEqual("", ui._oxygen_grant_scope())

    def test_read_long_gallery_image_to_full_width_then_restore(self):
        ui = self.make_ui("new")
        ui.open_image_viewer("first", gallery=[("first", False), ("second", True)])
        page = next(c for c in walk(ui._secondary_stack[-1]["body"]) if isinstance(c, ft.PageView))
        first, second = page.controls
        zoom = first.content
        self.assertIsInstance(zoom, ft.InteractiveViewer)
        self.assertIsNone(first.on_long_press)
        self.assertIsNotNone(second.on_long_press)
        first.on_double_tap(None)
        self.assertIsInstance(first.content, ft.ListView)
        self.assertEqual(first.content.padding, 0)
        self.assertEqual(first.content.controls[0].fit, ft.BoxFit.FIT_WIDTH)
        self.assertIsInstance(second.content, ft.InteractiveViewer)
        first.on_double_tap(None)
        self.assertIs(first.content, zoom)
