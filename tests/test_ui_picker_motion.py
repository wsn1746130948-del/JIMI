# 测试阅读说明：本文件覆盖“设置选择弹层的展开和关闭”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline checks for menu geometry, motion endpoints and transient ownership."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))

import flet as ft
import jimi_ui_picker as picker_module
from test_ui_versions import FakePage, labels


def flutter_curve(curve, progress):
    """Sample the installed Flutter Cubic definitions for geometric bounds QA."""
    if progress <= 0 or progress >= 1:
        return max(0.0, min(1.0, progress))
    coefficients = {
        ft.AnimationCurve.EASE_OUT_CUBIC: (.215, .61, .355, 1.0),
        ft.AnimationCurve.EASE_OUT_BACK: (.175, .885, .32, 1.275),
        ft.AnimationCurve.EASE_IN_CUBIC: (.55, .055, .675, .19),
        ft.AnimationCurve.EASE_IN_QUAD: (.55, .085, .68, .53),
        ft.AnimationCurve.EASE_IN_OUT_CUBIC: (.645, .045, .355, 1.0),
        ft.AnimationCurve.EASE_IN_OUT_QUAD: (.455, .03, .515, .955),
    }
    x1, y1, x2, y2 = coefficients[curve]

    def bezier(parameter, first, second):
        other = 1 - parameter
        return 3 * other * other * parameter * first + 3 * other * parameter * parameter * second + parameter ** 3

    low, high = 0.0, 1.0
    for _ in range(40):
        parameter = (low + high) / 2
        if bezier(parameter, x1, x2) < progress:
            low = parameter
        else:
            high = parameter
    return bezier((low + high) / 2, y1, y2)


class PickerMotionTests(unittest.IsolatedAsyncioTestCase):
    def make_ui(self, width=390, height=844, *, scene=True):
        page = FakePage(width)
        page.height = height
        palette = SimpleNamespace(card="#FFFFFF", pressed="#EFEFEF",
                                  text="#111111", subtext="#888888")
        changes = []
        ui = SimpleNamespace(page=page, palette=palette, ui_version="new",
                             _ui_switch_pending=False, _stopped=False,
                             _secondary_stack=[object()], change_ui_version=changes.append)
        selector = picker_module.ui_version_selector(ui)
        if scene:
            ui._scene_host = ft.Stack(expand=True, controls=[selector])
            page.add(ui._scene_host)
        else:
            page.add(selector)
        page.update()
        return ui, selector, changes

    def tap(self, selector, *, left=20, top=430, width=350):
        detector = selector.content
        detector.on_size_change(SimpleNamespace(width=width, height=56))
        event = SimpleNamespace(local_position=ft.Offset(170, 20),
                                global_position=ft.Offset(left + 170, top + 20))
        detector.on_tap_down(event)
        detector.on_tap(event)

    async def finish_open(self, ui):
        active = ui._active_ui_picker
        await active._animate_open(active.generation)
        return active

    async def test_anchor_and_initial_native_motion_state(self):
        ui, selector, _ = self.make_ui()
        self.tap(selector)
        active = ui._active_ui_picker
        self.assertIsInstance(selector.content, ft.GestureDetector)
        self.assertEqual(selector.data, "ui-version-selector")
        self.assertEqual(labels(selector), ["界面风格", "简约"])
        self.assertEqual((active.panel.width, active.panel.height), (25, 25))
        self.assertEqual((active.content_plane.width, active.content_plane.height), (196, 256))
        self.assertEqual((active.panel.right, active.panel.top), (0, 0))
        self.assertEqual((active.x_carrier.right, active.x_carrier.top), (44.5, 432))
        self.assertEqual(active.arrow_center, (343.5, 458))
        self.assertEqual(active.panel.scale.scale, .96)
        self.assertIsNone(active.panel.scale.scale_x)
        self.assertIsNone(active.panel.scale.scale_y)
        self.assertEqual(active.panel.scale.alignment, ft.Alignment.TOP_RIGHT)
        self.assertEqual(active.panel.opacity, 0)
        self.assertEqual(active.blur_layer.opacity, 0)
        self.assertEqual([item.data for item in active.items], ["legacy", "new", "millennium", "liquid"])
        self.assertEqual([labels(item)[0] for item in active.items], ["经典", "简约", "千禧年", "液态玻璃"])
        self.assertEqual(labels(active.items[1]), ["简约", "✓"])
        self.assertIs(active.content_plane.content.controls[-1], active.blur_layer)
        self.assertTrue(active.blur_layer.ignore_interactions)
        self.assertEqual((active.blur_layer.blur.sigma_x, active.blur_layer.blur.sigma_y), (6, 6))

    async def test_physical_press_and_release_are_native_scalar_and_translation_tweens(self):
        ui, selector, changes = self.make_ui()
        detector = selector.content
        detector.on_size_change(SimpleNamespace(width=350, height=56))
        event = SimpleNamespace(local_position=ft.Offset(170, 20), global_position=ft.Offset(190, 450))
        detector.on_tap_down(event)
        active = detector.on_tap.__self__
        self.assertEqual(active.row.scale.scale, .976)
        self.assertIsNone(active.row.scale.scale_x)
        self.assertIsNone(active.row.scale.scale_y)
        self.assertAlmostEqual(active.row.offset.y * active.height, 2.0)
        self.assertEqual(active.row.animate_scale.duration, 100)
        self.assertEqual(active.row.bgcolor, ui.palette.pressed)
        self.assertIsNone(getattr(ui, "_active_ui_picker", None))
        detector.on_tap_up(event)
        self.assertEqual(active.row.scale.scale, 1)
        self.assertEqual((active.row.offset.x, active.row.offset.y), (0, 0))
        self.assertEqual(active.row.animate_scale.curve, ft.AnimationCurve.EASE_OUT_BACK)
        self.assertEqual(active.row.animate_scale.duration, 360)
        self.assertEqual(active.row.animate_offset.duration, 320)
        self.assertEqual(active.row.bgcolor, ui.palette.card)
        self.assertEqual(changes, [])

    async def test_popup_height_fits_the_number_of_choices(self):
        for count in (1, 2, 4, 6):
            with self.subTest(choices=count):
                ui, _, _ = self.make_ui()
                choices = tuple((str(index), f"选项{index}") for index in range(count))
                picker = picker_module.StylePicker(ui, choices=choices)
                ui._scene_host.controls = [picker.control]
                ui.page.update()
                self.tap(picker.control, top=80)
                await picker._animate_open(picker.generation)
                expected = 16 + 60 * count
                self.assertEqual((picker.panel.width, picker.panel.height), (196, expected))
                self.assertEqual((picker.content_plane.width, picker.content_plane.height), (196, expected))
                self.assertEqual(len(picker.items), count)
                self.assertEqual(sum(item.height for item in picker.items) + 16, picker.menu_height)
                # The same endpoints/timings still drive every rectangular menu.
                self.assertEqual(picker.panel.animate.duration, 360)
                self.assertEqual(picker.panel.animate_scale.curve, ft.AnimationCurve.EASE_OUT_BACK)
                self.assertEqual((picker.path_dx, picker.path_dy), (10, 14))
                picker.dispose(update=False)

    async def test_short_viewport_clamps_height_but_keeps_all_rows_scrollable(self):
        ui, selector, _ = self.make_ui(width=390, height=200)
        self.tap(selector, top=80)
        picker = await self.finish_open(ui)
        column = picker.content_plane.content.controls[0]
        self.assertLess(picker.menu_height, 256)
        self.assertEqual(picker.menu_width, 196)
        self.assertEqual(column.scroll, ft.ScrollMode.AUTO)
        self.assertEqual(len(column.controls), 4)
        self.assertTrue(all(item.height == 60 for item in column.controls))

    async def test_cancel_or_dispose_releases_press_without_disconnected_transport(self):
        ui, selector, _ = self.make_ui()
        event = SimpleNamespace(local_position=ft.Offset(170, 20), global_position=ft.Offset(190, 450))
        detector = selector.content
        detector.on_tap_down(event)
        active = detector.on_tap.__self__
        ui._stopped = True
        with patch.object(ui.page, "update", side_effect=AssertionError("disconnected transport")):
            detector.on_tap_cancel(event)
            active.dispose(update=False)
        self.assertEqual(active.row.scale.scale, 1)
        self.assertEqual(active.row.offset.y, 0)
        self.assertFalse(active._row_pressed)

    async def test_separate_fixed_axis_carriers_trace_a_curve_and_cross_the_settled_baseline(self):
        ui, selector, _ = self.make_ui()
        self.tap(selector)
        active = ui._active_ui_picker
        self.assertIs(active.x_carrier.content, active.y_carrier)
        self.assertIs(active.y_carrier.content.controls[0], active.panel)
        for carrier in (active.x_carrier, active.y_carrier):
            self.assertEqual((carrier.width, carrier.height), (196, 256))
        self.assertEqual(active.x_carrier.offset.y, 0)
        self.assertEqual(active.y_carrier.offset.x, 0)
        x_animation, y_animation = active.x_carrier.animate_offset, active.y_carrier.animate_offset
        self.assertNotEqual(x_animation.curve, y_animation.curve)
        self.assertNotEqual(x_animation.duration, y_animation.duration)

        def displacement(milliseconds):
            x = active.path_dx * (1 - flutter_curve(x_animation.curve, milliseconds / x_animation.duration))
            y = active.path_dy * (1 - flutter_curve(y_animation.curve, milliseconds / y_animation.duration))
            return x, y

        first, second = displacement(70), displacement(210)
        # Nonzero signed area proves this is a geometric curve, rather than
        # time easing along a single diagonal segment with a fixed X:Y ratio.
        self.assertGreater(abs(first[0] * second[1] - first[1] * second[0]), 5)
        self.assertGreater(displacement(70)[1], 0)
        self.assertLess(displacement(240)[1], 0)
        self.assertEqual(displacement(360), (0, 0))

    async def test_drawn_rebound_stays_in_viewport_throughout_the_native_path(self):
        for width, height in ((390, 844), (280, 240), (180, 320), (844, 390), (100, 100)):
            for left, top in ((-10, -10), (width - 20, height - 20)):
                with self.subTest(viewport=(width, height), anchor=(left, top)):
                    ui, selector, _ = self.make_ui(width, height)
                    self.tap(selector, left=left, top=top, width=width - 40)
                    active = ui._active_ui_picker
                    settled_right = width - active.x_carrier.right
                    for elapsed in range(0, 441, 10):
                        ax = active.x_carrier.animate_offset
                        ay = active.y_carrier.animate_offset
                        reveal = flutter_curve(active.panel.animate.curve, elapsed / active.panel.animate.duration)
                        spring = flutter_curve(active.panel.animate_scale.curve, elapsed / active.panel.animate_scale.duration)
                        scale = active.collapsed_scale + (1 - active.collapsed_scale) * spring
                        dx = active.path_dx * (1 - flutter_curve(ax.curve, elapsed / ax.duration))
                        dy = active.path_dy * (1 - flutter_curve(ay.curve, elapsed / ay.duration))
                        right = settled_right + dx
                        panel_width = active.collapsed_size + (active.menu_width - active.collapsed_size) * reveal
                        panel_height = active.collapsed_size + (active.menu_height - active.collapsed_size) * reveal
                        drawn_left = right - panel_width * scale
                        drawn_top = active.x_carrier.top + dy
                        bottom = drawn_top + panel_height * scale
                        self.assertGreaterEqual(drawn_left, 16 - 1e-6)
                        self.assertGreaterEqual(drawn_top, 16 - 1e-6)
                        self.assertLessEqual(right, width - 16 + 1e-6)
                        self.assertLessEqual(bottom, height - 16 + 1e-6)

    async def test_open_has_geometry_and_content_endpoints_with_native_tweens(self):
        ui, selector, _ = self.make_ui()
        self.tap(selector)
        active = ui._active_ui_picker
        before = ui.page.update_count
        await active._animate_open(active.generation)
        self.assertEqual(ui.page.update_count, before + 2)
        self.assertEqual(active.panel.scale.scale, 1)
        self.assertEqual((active.panel.width, active.panel.height), (196, 256))
        self.assertEqual(active.panel.animate.duration, 360)
        self.assertEqual(active.panel.opacity, 1)
        self.assertFalse(active.panel.ignore_interactions)
        self.assertEqual(active.panel.animate_scale.duration, 360)
        self.assertEqual(active.panel.animate_scale.curve, ft.AnimationCurve.EASE_OUT_BACK)
        self.assertEqual((active.x_carrier.offset.x, active.y_carrier.offset.y), (0, 0))
        self.assertEqual([item.animate_opacity.duration for item in active.items], [100, 125, 150, 175])
        self.assertEqual([item.opacity for item in active.items], [1, 1, 1, 1])
        await active._animate_open(active.generation)
        self.assertEqual(ui.page.update_count, before + 2)

    async def test_back_during_content_reveal_cannot_resurrect_text(self):
        ui, selector, changes = self.make_ui()
        self.tap(selector)
        active = ui._active_ui_picker
        gate = asyncio.Event()
        real_sleep = asyncio.sleep

        async def wait_for_content(duration):
            if duration == .16:
                await gate.wait()

        with patch("jimi_ui_picker.asyncio.sleep", wait_for_content):
            opening = asyncio.create_task(active._animate_open(active.generation))
            await real_sleep(0)
            self.assertEqual(active.panel.opacity, 1)
            self.assertEqual([item.opacity for item in active.items], [0, 0, 0, 0])
            self.assertTrue(picker_module.dismiss_active_picker(ui))
            gate.set()
            await opening
        self.assertEqual([item.opacity for item in active.items], [0, 0, 0, 0])
        self.assertTrue(active.closing)
        self.assertEqual(changes, [])

    async def test_return_path_does_not_sweep_outside_screen_edges(self):
        real_sleep = asyncio.sleep
        for width, height in ((390, 844), (280, 240), (180, 320), (844, 390), (100, 100)):
            for left, top in ((-10, -10), (width - 20, height - 20), (20, 80)):
                with self.subTest(viewport=(width, height), anchor=(left, top)):
                    ui, selector, _ = self.make_ui(width, height)
                    self.tap(selector, left=left, top=top, width=width - 40)
                    active = await self.finish_open(ui)
                    settled_right = width - active.x_carrier.right
                    gate = asyncio.Event()

                    async def wait_for_close(_):
                        await gate.wait()

                    with patch("jimi_ui_picker.asyncio.sleep", wait_for_close):
                        task = asyncio.create_task(active.close_menu())
                        await real_sleep(0)
                        for elapsed in range(0, 341, 5):
                            ax, ay = active.x_carrier.animate_offset, active.y_carrier.animate_offset
                            morph = flutter_curve(active.panel.animate.curve, elapsed / active.panel.animate.duration)
                            panel_width = active.menu_width + (active.collapsed_size - active.menu_width) * morph
                            panel_height = active.menu_height + (active.collapsed_size - active.menu_height) * morph
                            scale = 1 + (active.collapsed_scale - 1) * morph
                            right = settled_right + active.path_dx * flutter_curve(ax.curve, elapsed / ax.duration)
                            drawn_top = active.x_carrier.top + active.path_dy * flutter_curve(ay.curve, elapsed / ay.duration)
                            self.assertGreaterEqual(right - panel_width * scale, 16 - 1e-6)
                            self.assertGreaterEqual(drawn_top, 16 - 1e-6)
                            self.assertLessEqual(right, width - 16 + 1e-6)
                            self.assertLessEqual(drawn_top + panel_height * scale, height - 16 + 1e-6)
                        gate.set()
                        await task

    async def test_close_blurs_then_removes_before_committing_one_choice(self):
        ui, selector, changes = self.make_ui()
        self.tap(selector)
        active = await self.finish_open(ui)
        gate = asyncio.Event()
        real_sleep = asyncio.sleep

        async def wait_for_close(_):
            await gate.wait()

        with patch("jimi_ui_picker.asyncio.sleep", wait_for_close):
            task = asyncio.create_task(active.close_menu("millennium"))
            await real_sleep(0)
            self.assertEqual((active.panel.width, active.panel.height), (25, 25))
            self.assertEqual(active.panel.scale.scale, .96)
            self.assertIsNone(active.panel.scale.scale_x)
            self.assertIsNone(active.panel.scale.scale_y)
            self.assertEqual(active.panel.animate.duration, 320)
            self.assertAlmostEqual(active.x_carrier.offset.x * active.x_carrier.width, active.path_dx)
            self.assertAlmostEqual(active.y_carrier.offset.y * active.y_carrier.height, active.path_dy)
            self.assertNotEqual(active.x_carrier.animate_offset.curve, active.y_carrier.animate_offset.curve)
            self.assertEqual((active.x_carrier.width, active.y_carrier.height), (196, 256))
            self.assertEqual((active.content_plane.width, active.content_plane.height), (196, 256))
            self.assertEqual(active.panel.opacity, 0)
            self.assertEqual(active.blur_layer.opacity, 1)
            self.assertEqual(active.panel.animate_scale.duration, 320)
            self.assertEqual(active.blur_layer.animate_opacity.duration, 110)
            self.assertFalse(active.panel.ignore_interactions)
            self.assertEqual(changes, [])
            before = len(ui.page.scheduled)
            active.items[0].on_click(None)
            self.assertEqual(len(ui.page.scheduled), before)
            gate.set()
            await task
        self.assertNotIn(active.overlay, ui._scene_host.controls)
        self.assertIsNone(ui._active_ui_picker)
        self.assertEqual(changes, ["millennium"])

    async def test_dispose_invalidates_close_and_cannot_remove_a_reopened_menu(self):
        ui, selector, changes = self.make_ui()
        self.tap(selector)
        active = await self.finish_open(ui)
        gate = asyncio.Event()
        real_sleep = asyncio.sleep

        async def wait_for_close(_):
            await gate.wait()

        with patch("jimi_ui_picker.asyncio.sleep", wait_for_close):
            old_close = asyncio.create_task(active.close_menu("legacy"))
            await real_sleep(0)
            before = ui.page.update_count
            with patch.object(ui.page, "update", side_effect=AssertionError("disconnected transport")):
                self.assertTrue(picker_module.dispose_active_picker(ui, update=False))
            self.assertEqual(ui.page.update_count, before)
            active.open(None)
            new_overlay = active.overlay
            gate.set()
            await old_close
        self.assertIs(ui._active_ui_picker, active)
        self.assertIn(new_overlay, ui._scene_host.controls)
        self.assertEqual(changes, [])

    async def test_no_update_disposal_invalidates_open_without_transport(self):
        ui, selector, changes = self.make_ui()
        self.tap(selector)
        active = ui._active_ui_picker
        generation = active.generation
        before = ui.page.update_count
        with patch.object(ui.page, "update", side_effect=AssertionError("disconnected transport")):
            self.assertTrue(picker_module.dispose_active_picker(ui, update=False))
            await active._animate_open(generation)
            active.dispose(update=False)
            self.assertFalse(picker_module.dispose_active_picker(ui, update=False))
        self.assertEqual(ui.page.update_count, before)
        self.assertIsNone(ui._active_ui_picker)
        self.assertNotIn(active.overlay, ui._scene_host.controls)
        self.assertEqual(active.row.bgcolor, ui.palette.card)
        self.assertEqual(changes, [])

    async def test_back_during_open_does_not_resurrect_or_select(self):
        ui, selector, changes = self.make_ui()
        self.tap(selector)
        active = ui._active_ui_picker
        open_generation = active.generation
        self.assertTrue(picker_module.dismiss_active_picker(ui))
        self.assertTrue(picker_module.dismiss_active_picker(ui))
        closes = [task for task in ui.page.scheduled if task[0].__name__ == "_finish_close"]
        self.assertEqual(len(closes), 1)
        await active._animate_open(open_generation)
        self.assertEqual(active.panel.opacity, 0)
        await active._finish_close(None)
        self.assertEqual(changes, [])
        self.assertFalse(picker_module.dismiss_active_picker(ui))
        self.assertEqual(active.row.bgcolor, ui.palette.card)

    async def test_clamping_and_resize_close(self):
        ui, selector, _ = self.make_ui(width=280, height=240)
        self.tap(selector, left=200, top=200, width=250)
        active = ui._active_ui_picker
        self.assertEqual(active.x_carrier.right, 26)
        self.assertGreaterEqual(active.x_carrier.top, 16)
        self.assertGreaterEqual(ui.page.width - active.x_carrier.right - active.menu_width, 16)
        selector.content.on_size_change(SimpleNamespace(width=240, height=56))
        self.assertTrue(active.closing)
        ui2, selector2, _ = self.make_ui(width=180)
        self.tap(selector2, width=140)
        self.assertLess(ui2._active_ui_picker.content_plane.width, 148)

    async def test_page_overlay_fallback_rejects_choice_after_context_changes(self):
        ui, selector, changes = self.make_ui(scene=False)
        self.tap(selector)
        active = await self.finish_open(ui)
        self.assertIn(active.overlay, ui.page.overlay)
        ui._secondary_stack[-1] = object()
        await active.close_menu("legacy")
        self.assertNotIn(active.overlay, ui.page.overlay)
        self.assertEqual(changes, [])

    async def test_pending_and_stopped_guards(self):
        ui, selector, changes = self.make_ui()
        ui._ui_switch_pending = True
        self.tap(selector)
        self.assertIsNone(getattr(ui, "_active_ui_picker", None))
        ui._ui_switch_pending = False
        self.tap(selector)
        active = ui._active_ui_picker
        ui._stopped = True
        await active._animate_open(active.generation)
        self.assertIsNone(ui._active_ui_picker)
        self.assertNotIn(active.overlay, ui._scene_host.controls)
        self.assertEqual(changes, [])


if __name__ == "__main__":
    unittest.main()
