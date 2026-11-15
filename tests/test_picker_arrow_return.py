# 测试阅读说明：本文件覆盖“设置选择弹层的箭头原点与收回”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline regressions for the compact arrow origin and continuous return."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))

import flet as ft
import jimi_ui_picker as picker_module
from test_ui_versions import FakePage


def out_back(progress):
    """Flutter's easeOutBack Cubic(.175, .885, .32, 1.275)."""
    if progress <= 0 or progress >= 1:
        return max(0.0, min(1.0, progress))

    def cubic(parameter, first, second):
        other = 1 - parameter
        return (3 * other * other * parameter * first
                + 3 * other * parameter * parameter * second + parameter ** 3)

    low, high = 0.0, 1.0
    for _ in range(40):
        middle = (low + high) / 2
        if cubic(middle, .175, .32) < progress:
            low = middle
        else:
            high = middle
    return cubic((low + high) / 2, .885, 1.275)


class PickerArrowReturnTests(unittest.IsolatedAsyncioTestCase):
    def make_picker(self):
        page = FakePage(390)
        changes = []
        ui = SimpleNamespace(
            page=page, palette=SimpleNamespace(card="#FFFFFF", pressed="#EFEFEF",
                                             text="#111111", subtext="#888888"),
            ui_version="new", _ui_switch_pending=False, _stopped=False,
            _secondary_stack=[object()], change_ui_version=changes.append,
        )
        picker = picker_module.StylePicker(ui)
        ui._scene_host = ft.Stack(expand=True, controls=[picker.control])
        page.add(ui._scene_host)
        picker._resized(SimpleNamespace(width=350, height=56))
        page.update()
        return ui, picker, changes

    @staticmethod
    def tap_event(x, y):
        return SimpleNamespace(local_position=ft.Offset(x, y),
                               global_position=ft.Offset(20 + x, 430 + y))

    @staticmethod
    def drawn_endpoint_center(picker):
        right = (picker.page.width - picker.x_carrier.right
                 + picker.x_carrier.offset.x * picker.x_carrier.width)
        top = (picker.x_carrier.top
               + picker.y_carrier.offset.y * picker.y_carrier.height)
        return (right - picker.panel.width * picker.panel.scale.scale / 2,
                top + picker.panel.height * picker.panel.scale.scale / 2)

    async def test_every_row_tap_uses_the_same_right_arrow_center(self):
        for x, y in ((2, 2), (170, 20), (349, 55), (323.5, 28)):
            with self.subTest(x=x, y=y):
                ui, picker, _ = self.make_picker()
                picker.open(self.tap_event(x, y))
                self.assertEqual(picker.arrow_center, (343.5, 458.0))
                self.assertEqual((picker.arrow.width, picker.arrow.height), (17, 17))
                self.assertEqual(picker.arrow.content.icon, ft.Icons.UNFOLD_MORE_ROUNDED)
                center = self.drawn_endpoint_center(picker)
                self.assertAlmostEqual(center[0], picker.arrow_center[0])
                self.assertAlmostEqual(center[1], picker.arrow_center[1])
                picker.dispose(update=False)

    async def test_initial_reveal_is_a_24px_square_not_a_white_strip(self):
        _, picker, _ = self.make_picker()
        picker.open(self.tap_event(170, 20))
        self.assertEqual(picker.collapsed_size, 25)
        self.assertEqual(picker.collapsed_scale, .96)
        self.assertEqual(picker.panel.width, picker.panel.height)
        self.assertEqual(picker.panel.width * picker.panel.scale.scale, 24)
        self.assertEqual(picker.panel.opacity, 0)
        self.assertFalse(picker.panel.ignore_interactions)
        self.assertEqual((picker.content_plane.width, picker.content_plane.height), (196, 256))
        await picker._animate_open(picker.generation)
        self.assertEqual((picker.panel.width, picker.panel.height), (196, 256))
        self.assertEqual(picker.panel.opacity, 1)
        self.assertFalse(picker.panel.ignore_interactions,
                         "Changing IgnorePointer wrappers resets the native size tween")

    async def test_open_lifts_from_positive_y_then_has_small_upward_recoil(self):
        _, picker, _ = self.make_picker()
        picker.open(self.tap_event(170, 20))
        self.assertEqual((picker.path_dx, picker.path_dy), (10, 14))
        self.assertGreater(picker.y_carrier.offset.y, 0)
        animation = picker.y_carrier.animate_offset
        self.assertEqual(animation.curve, ft.AnimationCurve.EASE_OUT_BACK)
        self.assertEqual(animation.duration, 360)
        displacement = [picker.path_dy * (1 - out_back(ms / animation.duration))
                        for ms in (0, 60, 120, 180, 240, 300, 360)]
        self.assertEqual(displacement[0], 14)
        self.assertGreater(displacement[1], displacement[2])
        self.assertLess(min(displacement), 0)
        self.assertGreater(min(displacement), -2)
        self.assertEqual(displacement[-1], 0)
        await picker._animate_open(picker.generation)
        self.assertEqual(picker.y_carrier.offset.y, 0)

    async def test_return_square_hits_arrow_and_restores_row_before_teardown(self):
        ui, picker, changes = self.make_picker()
        picker.open(self.tap_event(170, 20))
        await picker._animate_open(picker.generation)
        self.assertEqual(picker.row.bgcolor, ui.palette.pressed)
        original_content = picker.row.content
        gate = asyncio.Event()
        real_sleep = asyncio.sleep

        async def wait_for_close(_):
            await gate.wait()

        with patch("jimi_ui_picker.asyncio.sleep", wait_for_close):
            closing = asyncio.create_task(picker.close_menu("millennium"))
            await real_sleep(0)
            self.assertIn(picker.overlay, ui._scene_host.controls)
            self.assertEqual(picker.row.bgcolor, ui.palette.card)
            self.assertIs(picker.row.content, original_content)
            self.assertEqual((picker.panel.width, picker.panel.height), (25, 25))
            self.assertEqual(picker.panel.width * picker.panel.scale.scale, 24)
            center = self.drawn_endpoint_center(picker)
            self.assertAlmostEqual(center[0], picker.arrow_center[0])
            self.assertAlmostEqual(center[1], picker.arrow_center[1])
            self.assertEqual(picker.panel.animate.duration, 320)
            self.assertEqual(picker.panel.animate_opacity.duration, 320)
            self.assertEqual(picker.panel.opacity, 0)
            self.assertFalse(picker.panel.ignore_interactions)
            self.assertEqual([item.opacity for item in picker.items], [0, 0, 0, 0])
            self.assertEqual(changes, [])
            gate.set()
            await closing
        self.assertNotIn(picker.overlay, ui._scene_host.controls)
        self.assertEqual(changes, ["millennium"])

    async def test_a_context_change_during_return_never_commits_the_selection(self):
        ui, picker, changes = self.make_picker()
        picker.open(self.tap_event(170, 20))
        await picker._animate_open(picker.generation)
        gate = asyncio.Event()
        real_sleep = asyncio.sleep

        async def wait_for_close(_):
            await gate.wait()

        with patch("jimi_ui_picker.asyncio.sleep", wait_for_close):
            closing = asyncio.create_task(picker.close_menu("legacy"))
            await real_sleep(0)
            ui._secondary_stack.append(object())
            gate.set()
            await closing
        self.assertEqual(changes, [])
        self.assertIsNone(ui._active_ui_picker)
        self.assertNotIn(picker.overlay, ui._scene_host.controls)

    async def test_stopped_picker_cannot_start_a_new_arrow_morph(self):
        ui, picker, changes = self.make_picker()
        ui._stopped = True
        before = ui.page.update_count
        picker._pointer_down(self.tap_event(170, 20))
        picker.open(self.tap_event(170, 20))
        self.assertFalse(picker.is_open)
        self.assertFalse(picker._row_pressed)
        self.assertEqual(ui.page.update_count, before)
        self.assertEqual(ui.page.scheduled, [])
        self.assertEqual(changes, [])


if __name__ == "__main__":
    unittest.main()
