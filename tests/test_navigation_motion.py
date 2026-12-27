# 测试阅读说明：本文件覆盖“底栏点击、拖动和选页时序”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline dock gesture checks; no Flet client, account or server is started."""

from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import flet as ft
import test_ui_versions as fixtures


class NavigationMotionTests(unittest.TestCase):
    make_ui = fixtures.UIVersionTests.make_ui
    assert_offline = fixtures.UIVersionTests.assert_offline
    assert_selector_bounds = fixtures.UIVersionTests.assert_selector_bounds

    def setUp(self):
        # Keep all isolated persistence on the repository's D: drive.
        with patch.object(fixtures.tempfile, "tempdir", str(fixtures.REPOSITORY)):
            fixtures.UIVersionTests.setUp(self)

    def test_packaged_modern_dock_keeps_pointer_samples_in_flutter(self):
        ui = self.make_ui("new")
        ui._native_scene_motion = True
        # Older clients without the separator-free native track use the dock.
        self.assertIsNotNone(ui.build_bottom_navigation())
        self.assertIsNone(ui._modern_segment)
        ui._minimal_tabs_ready = True
        nav = ui.build_bottom_navigation()
        self.assertEqual(nav.content._c, "JimiMinimalTabs")
        self.assertEqual([control.label for control in nav.content.controls], ["聊天", "搜索", "我的"])
        ui._set_navigation_selection("mine")
        self.assertEqual(nav.content.selected_index, 2)
        self.assertEqual(nav.content.controls[2].content.controls[1].opacity, 1.0)
        self.assertIsNone(ui._nav_selector)

    @staticmethod
    def event_at(ui, position):
        return SimpleNamespace(
            control=ui._nav_gestures,
            local_position=ft.Offset((position + 0.5) * ui._nav_track_width / 3, 20),
        )

    def start_drag(self, ui, position=0.0):
        event = self.event_at(ui, position)
        ui._nav_gestures.on_tap_down(event)
        ui._nav_gestures.on_horizontal_drag_start(event)

    def assert_direct_preview(self, ui):
        self.assertIsNone(ui._nav_selector.animate_offset)
        self.assertIsNone(ui._nav_recoil.animate_offset)
        self.assertIsNone(ui._nav_selector.animate_scale)
        for index, tab in enumerate(ui._nav_tabs):
            surface, inactive, active = ui._nav_visuals[tab]
            strength = max(0.0, 1.0 - abs(ui._nav_position - index))
            self.assertIsNone(inactive.animate_opacity)
            self.assertIsNone(active.animate_opacity)
            self.assertIsNone(surface.animate_scale)
            self.assertAlmostEqual(inactive.opacity, 1.0 - strength)
            self.assertAlmostEqual(active.opacity, strength)
            self.assertAlmostEqual(surface.scale, 0.96 + 0.04 * strength)
            self.assertEqual(ui._nav_semantics[tab].selected, tab == ui.active_tab)
        self.assert_selector_bounds(ui)

    def assert_settling_preview(self, ui):
        self.assertEqual(ui._nav_selector.animate_offset.duration, 330)
        edge_recoil = not ui.modern_ui and ui._nav_position in (0.0, 2.0)
        self.assertEqual(ui._nav_recoil.animate_offset.duration, 450 if edge_recoil else 330)
        self.assertEqual(ui._nav_selector.animate_scale.duration, 330)
        for surface, inactive, active in ui._nav_visuals.values():
            self.assertEqual(inactive.animate_opacity.duration, 220)
            self.assertEqual(active.animate_opacity.duration, 220)
            self.assertEqual(surface.animate_scale.duration, 220)
        self.assert_selector_bounds(ui)

    def test_modern_drag_keeps_indicator_icons_and_scale_in_one_immediate_patch(self):
        for width in (320, 390, 840):
            with self.subTest(width=width):
                ui = self.make_ui("new", width=width)
                self.assertEqual(ui._nav_gestures.drag_interval, 16)
                self.start_drag(ui)
                self.assert_direct_preview(ui)
                for position in (0.25, 0.75, 1.1, 1.9, 2.4, -0.6):
                    with patch.object(ui.page, "update", wraps=ui.page.update) as updates:
                        ui._nav_gestures.on_horizontal_drag_update(self.event_at(ui, position))
                        updates.assert_called_once_with(ui._nav_track)
                    self.assertAlmostEqual(ui._nav_position, max(0.0, min(2.0, position)))
                    self.assertEqual(ui.active_tab, "chat")
                    self.assert_direct_preview(ui)
                self.assert_offline(ui.page)

    def test_modern_drag_does_not_repaint_unchanged_or_clamped_samples(self):
        ui = self.make_ui("new")
        self.start_drag(ui)
        for position, duplicate in ((0.75, 0.75), (3.0, 8.0), (-3.0, -8.0)):
            ui._nav_gestures.on_horizontal_drag_update(self.event_at(ui, position))
            serial = ui._nav_bounce_serial
            with patch.object(ui.page, "update", wraps=ui.page.update) as updates:
                ui._nav_gestures.on_horizontal_drag_update(self.event_at(ui, duplicate))
                updates.assert_not_called()
            self.assertEqual(ui._nav_bounce_serial, serial)
            self.assert_direct_preview(ui)
        self.assert_offline(ui.page)

    def test_modern_release_selects_real_tab_once_and_restores_settling_motion(self):
        for position, expected in ((0.3, "chat"), (0.5, "search"), (1.5, "mine"), (9.0, "mine")):
            with self.subTest(position=position):
                ui = self.make_ui("new")
                self.start_drag(ui)
                ui._nav_gestures.on_horizontal_drag_update(self.event_at(ui, position))
                with patch.object(ui, "navigate_primary", wraps=ui.navigate_primary) as navigate:
                    asyncio.run(ui._nav_gestures.on_horizontal_drag_end(SimpleNamespace(control=ui._nav_gestures)))
                    navigate.assert_awaited_once_with(expected)
                self.assertEqual(ui.active_tab, expected)
                self.assertFalse(ui._nav_dragging)
                self.assertFalse(ui._nav_pressed)
                self.assertFalse(ui._nav_following)
                self.assert_settling_preview(ui)
                self.assert_offline(ui.page)

    def test_cancel_returns_to_current_tab_and_tap_cancel_does_not_interrupt_drag(self):
        ui = self.make_ui("new")
        asyncio.run(ui._commit_navigation("search"))
        self.start_drag(ui, 1.0)
        ui._nav_gestures.on_horizontal_drag_update(self.event_at(ui, 1.75))
        asyncio.run(ui._nav_gestures.on_tap_cancel(SimpleNamespace(control=ui._nav_gestures)))
        self.assertTrue(ui._nav_dragging)
        self.assertAlmostEqual(ui._nav_position, 1.75)
        self.assert_direct_preview(ui)
        with patch.object(ui, "navigate_primary", wraps=ui.navigate_primary) as navigate:
            ui._nav_gestures.on_horizontal_drag_cancel(SimpleNamespace(control=ui._nav_gestures))
            navigate.assert_not_awaited()
        self.assertEqual(ui.active_tab, "search")
        self.assertEqual(ui._nav_position, 1.0)
        self.assertFalse(ui._nav_dragging)
        self.assertFalse(ui._nav_pressed)
        self.assert_settling_preview(ui)
        self.assert_offline(ui.page)

    def test_legacy_drag_retains_trailing_tweens_and_edge_recoil(self):
        ui = self.make_ui("legacy")
        self.start_drag(ui)
        ui._nav_gestures.on_horizontal_drag_update(self.event_at(ui, 1.8))
        self.assertEqual(ui._nav_selector.animate_offset.duration, 90)
        self.assertEqual(ui._nav_recoil.animate_offset.duration, 90)
        self.assertEqual(ui._nav_selector.animate_scale.duration, 110)
        for surface, inactive, active in ui._nav_visuals.values():
            self.assertEqual(inactive.animate_opacity.duration, 110)
            self.assertEqual(active.animate_opacity.duration, 110)
            self.assertEqual(surface.animate_scale.duration, 110)
        self.assert_selector_bounds(ui)
        asyncio.run(ui._nav_gestures.on_horizontal_drag_end(SimpleNamespace(control=ui._nav_gestures)))
        self.assertEqual(ui.active_tab, "mine")
        self.assertAlmostEqual(ui._nav_recoil.offset.x * ui._nav_recoil.width, -4.0)
        self.assertEqual(ui._nav_recoil.animate_offset.curve, ft.AnimationCurve.EASE_IN_OUT_CUBIC)
        self.assert_settling_preview(ui)
        self.assert_offline(ui.page)

    def test_legacy_press_tints_the_same_rounded_selector(self):
        ui = self.make_ui("legacy")
        pill = ui._nav_recoil
        idle = pill.bgcolor
        bounds = pill.width, pill.height, pill.border_radius
        ui._nav_gestures.on_tap_down(self.event_at(ui, 1.0))
        self.assertIs(ui._nav_selector.content, pill)
        self.assertEqual((pill.width, pill.height, pill.border_radius), bounds)
        self.assertIsNone(pill.shadow)
        self.assertNotEqual(pill.bgcolor, idle)
        ui._cancel_navigation_gesture()
        self.assertEqual(pill.bgcolor, idle)

    def test_resize_recalculates_bounds_without_reintroducing_drag_tweens(self):
        ui = self.make_ui("new")
        self.start_drag(ui)
        ui._nav_gestures.on_horizontal_drag_update(self.event_at(ui, 1.6))
        ui._nav_gestures.on_size_change(SimpleNamespace(width=242))
        self.assertEqual(ui._nav_track_width, 242)
        self.assert_selector_bounds(ui)
        ui._nav_gestures.on_horizontal_drag_update(self.event_at(ui, 1.7))
        self.assert_direct_preview(ui)
        ui._nav_gestures.on_horizontal_drag_cancel(SimpleNamespace(control=ui._nav_gestures))
        self.assert_settling_preview(ui)
        self.assert_offline(ui.page)


if __name__ == "__main__":
    unittest.main(verbosity=2)
