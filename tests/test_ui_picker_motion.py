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
        self.assertEqual((active.panel.width, active.panel.height), (196 * .45, 196 * .10))
        self.assertEqual((active.content_plane.width, active.content_plane.height), (196, 196))
        self.assertEqual((active.panel.right, active.panel.top), (20, 458))
        self.assertEqual(active.panel.scale.scale, .90)
        self.assertIsNone(active.panel.scale.scale_x)
        self.assertIsNone(active.panel.scale.scale_y)
        self.assertEqual(active.panel.scale.alignment, ft.Alignment.TOP_RIGHT)
        self.assertEqual(active.panel.opacity, 0)
        self.assertEqual(active.blur_layer.opacity, 0)
        self.assertEqual([item.data for item in active.items], ["legacy", "new", "millennium"])
        self.assertEqual([labels(item)[0] for item in active.items], ["经典", "简约", "千禧年"])
        self.assertEqual(labels(active.items[1]), ["简约", "✓"])
        self.assertIs(active.content_plane.content.controls[-1], active.blur_layer)
        self.assertTrue(active.blur_layer.ignore_interactions)
        self.assertEqual((active.blur_layer.blur.sigma_x, active.blur_layer.blur.sigma_y), (6, 6))

    async def test_open_has_one_endpoint_patch_and_staggered_native_tweens(self):
        ui, selector, _ = self.make_ui()
        self.tap(selector)
        active = ui._active_ui_picker
        before = ui.page.update_count
        await active._animate_open(active.generation)
        self.assertEqual(ui.page.update_count, before + 1)
        self.assertEqual(active.panel.scale.scale, 1)
        self.assertEqual((active.panel.width, active.panel.height), (196, 196))
        self.assertEqual(active.panel.animate.duration, 360)
        self.assertEqual(active.panel.opacity, 1)
        self.assertFalse(active.panel.ignore_interactions)
        self.assertEqual(active.panel.animate_scale.duration, 360)
        self.assertEqual(active.panel.animate_scale.curve, ft.AnimationCurve.EASE_OUT_BACK)
        self.assertEqual([item.animate_opacity.duration for item in active.items], [160, 230, 300])
        self.assertEqual([item.opacity for item in active.items], [1, 1, 1])
        await active._animate_open(active.generation)
        self.assertEqual(ui.page.update_count, before + 1)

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
            self.assertEqual((active.panel.width, active.panel.height), (196 * .72, 196 * .12))
            self.assertEqual(active.panel.scale.scale, .94)
            self.assertIsNone(active.panel.scale.scale_x)
            self.assertIsNone(active.panel.scale.scale_y)
            self.assertEqual(active.panel.animate.duration, 150)
            self.assertEqual((active.content_plane.width, active.content_plane.height), (196, 196))
            self.assertEqual(active.panel.opacity, 0)
            self.assertEqual(active.blur_layer.opacity, 1)
            self.assertEqual(active.panel.animate_scale.duration, 150)
            self.assertEqual(active.blur_layer.animate_opacity.duration, 100)
            self.assertTrue(active.panel.ignore_interactions)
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
        self.assertEqual((active.panel.right, active.panel.top), (16, 28))
        self.assertGreaterEqual(ui.page.width - active.panel.right - active.panel.width, 16)
        selector.content.on_size_change(SimpleNamespace(width=240, height=56))
        self.assertTrue(active.closing)
        ui2, selector2, _ = self.make_ui(width=180)
        self.tap(selector2, width=140)
        self.assertEqual(ui2._active_ui_picker.content_plane.width, 148)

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
