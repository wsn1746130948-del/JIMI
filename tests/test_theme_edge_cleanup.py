"""Offline checks for full-size theme backgrounds and one safe-inset owner."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, labels, walk


REAL_SLEEP = asyncio.sleep


async def fast_sleep(_):
    await REAL_SLEEP(0)


class ThemeEdgeCleanupTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def media(self, ui, *, top=24, left=0, right=0, bottom=34, keyboard=0):
        ui.page.media = ft.PageMediaData(
            padding=ft.Padding(left, top, right, bottom),
            view_padding=ft.Padding(left, top, right, 34),
            view_insets=ft.Padding(0, 0, 0, keyboard), device_pixel_ratio=3,
            orientation=ft.Orientation.PORTRAIT)
        return ui.page.media

    def native_ui(self):
        ui = self.make_ui()
        self.media(ui)
        ui._compose_primary_ready = True
        ui._compose_edge_to_edge_ready = True
        ui.show_primary("chat", animate=False)
        return ui

    def switch(self, ui, version):
        ui.change_ui_version(version)
        index = next(index for index, task in enumerate(ui.page.scheduled)
                     if task[0].__name__ == "_switch_ui_version")
        handler, args, kwargs = ui.page.scheduled.pop(index)
        with patch.object(app.asyncio, "sleep", new=fast_sleep):
            asyncio.run(handler(*args, **kwargs))
        self.assertEqual(ui.ui_version, version)
        self.assertFalse(ui._ui_switch_pending)

    def assert_safe_owner(self, ui, *, compose):
        self.assertIs(ui._root_safe_area.content, ui.root_stack)
        for side in ("top", "left", "right", "bottom"):
            self.assertIs(getattr(ui._root_safe_area, "avoid_intrusions_" + side), not compose)
            # LayoutControl's same-named coordinates must stay numeric/None.
            # bool passes Python's number handling but crashes Dart's getDouble.
            self.assertIsNone(getattr(ui._root_safe_area, side))

    def test_cold_start_and_login_mount_all_styles_with_valid_safe_area_fields(self):
        for style, native in (("legacy", False), ("new", False), ("millennium", False),
                              ("liquid", False), ("liquid", True)):
            with self.subTest(style=style, native=native):
                store = app.LocalStore()
                store.settings.update(ui_version=style, phone="13800000000", nickname="Offline user",
                                      server_url="http://127.0.0.1:1")
                store.save_settings()
                ui = app.MobileUI(fixtures.FakePage())
                self.addCleanup(ui.stop)
                if style == "liquid":
                    ui.ui_version, ui._liquid_ready = style, True
                    ui.palette = ui._make_palette()
                ui._compose_primary_ready = ui._compose_edge_to_edge_ready = native
                ui._startup_access_ready = True
                ui.mount()
                self.assert_safe_owner(ui, compose=native)
                # Login uses this same path after obtaining the account details.
                ui.mount_shell()
                self.assert_safe_owner(ui, compose=native)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_style_round_trips_replace_edge_wallpaper_without_replacing_shell(self):
        ui = self.make_ui("legacy")
        self.media(ui)
        ui._liquid_ready = ui._compose_primary_ready = True
        ui._compose_edge_to_edge_ready = True
        ui.open_appearance_page()
        shell = (ui._scene_host, ui._root_scene, ui._root_safe_area, ui.root_stack)
        secondary = ui._secondary_stack[-1]["wrapper"]
        session = dict(ui.session)
        observed = []
        original_update = ui.page.update

        def observe_update(*controls):
            # Every painted native frame already has the new shell and no
            # outer safe padding; the transition cover may then fade away.
            if ui.ui_version == "liquid":
                observed.append(ui._global_wallpaper_layer.data)
                self.assert_safe_owner(ui, compose=True)
                self.assertEqual(ui._root_scene.bgcolor, ui.palette.bg)
            return original_update(*controls)

        with patch.object(ui.page, "update", side_effect=observe_update):
            for version in ("millennium", "liquid", "new", "legacy", "liquid", "millennium"):
                with self.subTest(version=version):
                    self.switch(ui, version)
                    for before, after in zip(shell, (ui._scene_host, ui._root_scene,
                                                    ui._root_safe_area, ui.root_stack)):
                        self.assertIs(before, after)
                    self.assertIs(ui._secondary_stack[-1]["wrapper"], secondary)
                    self.assertEqual(ui.session, session)
                    self.assertEqual(ui._global_wallpaper_layer.data,
                                     (ui._wallpaper_path(), ui.dark, version))
                    self.assertEqual(ui._global_wallpaper_layer.bgcolor, ui.palette.bg)
                    self.assertEqual(ui._root_scene.bgcolor, ui.palette.bg)
                    self.assert_safe_owner(ui, compose=version == "liquid")
                    if version in {"new", "legacy"}:
                        self.assertIsNone(ui._global_wallpaper_layer.content)
        self.assertTrue(observed)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_native_primary_is_full_size_but_secondary_keeps_its_safe_area(self):
        ui = self.native_ui()
        self.assert_safe_owner(ui, compose=True)
        model = json.loads(ui.screen_host.content.model)
        self.assertEqual(model["safe_insets"], {"top": 24, "left": 0, "right": 0, "bottom": 34})
        ui.open_appearance_page()
        secondary = ui._secondary_stack[-1]["body"].content
        self.assertIsInstance(secondary, ft.Stack)
        self.assertTrue(secondary.controls[0].ignore_interactions)
        secondary = secondary.controls[1]
        self.assertIsInstance(secondary, ft.SafeArea)
        self.assertIsNot(secondary, ui._root_safe_area)
        self.assertIsNone(secondary.top)
        self.assertIsNone(secondary.bottom)
        self.assert_safe_owner(ui, compose=True)
        ui._pop_secondary_now()
        self.assertEqual(sum(isinstance(control, ft.SafeArea)
                             for control in walk(ui._root_scene)), 1)

    def test_palette_changes_refresh_edges_and_retain_native_surface(self):
        ui = self.native_ui()
        view, safe_area, scene = ui.screen_host.content, ui._root_safe_area, ui._root_scene
        ui.open_appearance_page()
        ui.change_dark_mode(True)
        self.assertIs(ui.screen_host.content, view)
        self.assertIs(ui._root_scene, scene)
        self.assertIs(ui._root_safe_area, safe_area)
        self.assertEqual(ui._global_wallpaper_layer.data, (ui._wallpaper_path(), True, "liquid"))
        self.assertEqual(ui._root_scene.bgcolor, ui.palette.bg)
        self.assertEqual(ui._global_wallpaper_layer.bgcolor, ui.palette.bg)
        self.assertTrue(json.loads(view.model)["dark"])
        self.assert_safe_owner(ui, compose=True)
        self.urlopen.assert_not_called()

    def test_appearance_keeps_real_card_origin_through_slow_picker_construction(self):
        ui = self.native_ui()
        ui._native_scene_motion = True
        now = [100.0]
        ui._last_press_source = {"left": 18., "top": 220., "width": 354., "height": 64.,
            "radius": 22., "timestamp": now[0], "control": None}
        original = ui._ui_version_selector
        def slow_picker():
            now[0] += 2.0
            return original()
        with patch.object(time, "monotonic", side_effect=lambda: now[0]), \
             patch.object(ui, "_ui_version_selector", side_effect=slow_picker):
            ui.open_appearance_page()
        frame = ui._secondary_stack[-1]["surface"]
        self.assertTrue(frame.animate_entry)
        self.assertAlmostEqual(frame.source_left, 18 / ui.page.width)
        self.assertAlmostEqual(frame.source_top, 220 / ui.page.height)
        self.assertAlmostEqual(frame.source_bottom, (ui.page.height - 284) / ui.page.height)
        self.assertIsNone(ui._last_press_source)

    def test_secondary_background_covers_safe_edges_but_controls_remain_inset(self):
        for dark in (False, True):
            ui = self.make_ui(dark=dark)
            ui._native_scene_motion = True
            ui.open_account_page()
            canvas = ui._secondary_stack[-1]["body"].content
            self.assertIsInstance(canvas, ft.Stack)
            background, foreground = canvas.controls
            self.assertTrue(background.ignore_interactions)
            self.assertIsInstance(foreground, ft.SafeArea)
            self.assertIsNotNone(background.content)
            self.assertNotIsInstance(background.content, ft.SafeArea)
            self.assertEqual(foreground.content.bgcolor, "#00000000")
            frame = ui._secondary_stack[-1]["surface"]
            self.assertEqual(frame.background_colors,
                             app.liquid_design.wallpaper_colors(ui))

    def test_rotation_and_keyboard_send_logical_safe_insets_once(self):
        ui = self.native_ui()
        view = ui.screen_host.content
        original = json.loads(view.model)
        media = self.media(ui, top=0, left=30, right=12, bottom=20)
        ui._handle_page_media_change(media)
        rotated = json.loads(view.model)
        self.assertIs(ui.screen_host.content, view)
        self.assertEqual(rotated["safe_insets"], {"top": 0, "left": 30, "right": 12, "bottom": 20})
        self.assertGreater(rotated["revision"], original["revision"])
        # Insets update geometry outside retained page content; a rotation/IME
        # must not rebuild every contact and result just to move the safe edge.
        self.assertEqual(rotated["content_revision"], original["content_revision"])
        media = self.media(ui, top=24, bottom=0, keyboard=300)
        ui._handle_page_media_change(media)
        self.assertEqual(json.loads(view.model)["safe_insets"],
                         {"top": 24, "left": 0, "right": 0, "bottom": 0})
        self.assert_safe_owner(ui, compose=True)

    def test_missing_and_invalid_safe_insets_never_break_native_json(self):
        ui = self.native_ui()
        for padding in (None, SimpleNamespace(top=float("nan"), left=-5,
                                             right=float("inf"), bottom="invalid")):
            ui.page.media = SimpleNamespace(padding=padding)
            ui._compose_primary.sync()
            self.assertEqual(json.loads(ui.screen_host.content.model)["safe_insets"],
                             {"top": 0, "left": 0, "right": 0, "bottom": 0})

    def test_native_renderer_fallback_restores_shared_safe_area(self):
        ui = self.native_ui()
        view = ui.screen_host.content
        asyncio.run(ui._compose_primary.action(SimpleNamespace(payload=json.dumps({
            "generation": ui._compose_primary.generation, "name": "renderer_error",
            "payload": {"message": "invalid_model"}}))))
        self.assertIsNot(ui.screen_host.content, view)
        self.assertFalse(ui._compose_edge_to_edge_ready)
        self.assert_safe_owner(ui, compose=False)
        self.assertEqual(ui._root_scene.bgcolor, ui.palette.bg)

    def test_protocol_one_without_explicit_insets_keeps_the_shared_safe_area(self):
        ui = self.make_ui()
        self.media(ui)
        self.assertFalse(ui._compose_edge_to_edge_ready)
        ui._liquid_ready = False
        ui._liquid_capability_service = SimpleNamespace(capabilities=AsyncMock(return_value={
            "available": True, "shader_ready": True, "compose_primary": True,
            "compose_protocol": 1}))
        self.assertTrue(asyncio.run(ui._ensure_liquid_renderer()))
        self.assertTrue(ui._compose_primary_ready)
        self.assertFalse(ui._compose_edge_to_edge_ready)
        ui.show_primary("chat", animate=False)
        self.assertEqual(ui.screen_host.content._c, "JimiComposePrimary")
        self.assert_safe_owner(ui, compose=False)
        self.assertEqual(json.loads(ui.screen_host.content.model)["safe_insets"],
                         {"top": 0, "left": 0, "right": 0, "bottom": 0})
        self.urlopen.assert_not_called()

    def test_explicit_inset_capability_requires_strict_true_and_clears_on_failure(self):
        ui = self.make_ui()
        for supported in (None, False, 1, "true", True):
            ui._liquid_ready = False
            ui._liquid_capability_service = SimpleNamespace(capabilities=AsyncMock(return_value={
                "available": True, "shader_ready": True, "compose_primary": True,
                "compose_protocol": 1, "compose_edge_to_edge": supported}))
            self.assertTrue(asyncio.run(ui._ensure_liquid_renderer()))
            self.assertEqual(ui._compose_edge_to_edge_ready, supported is True)
        ui._liquid_ready = False
        ui._liquid_capability_service.capabilities = AsyncMock(side_effect=RuntimeError("no client"))
        self.assertFalse(asyncio.run(ui._ensure_liquid_renderer()))
        self.assertFalse(ui._compose_primary_ready)
        self.assertFalse(ui._compose_edge_to_edge_ready)

    def test_uid_is_absent_from_native_mine_but_remains_on_account_page(self):
        ui = self.native_ui()
        ui.session["uid"] = "12345678"
        ui.show_primary("mine", animate=False)
        self.assertNotIn("uid", json.loads(ui.screen_host.content.model))
        ui.open_account_page()
        self.assertIn("UID：12345678", labels(ui._secondary_stack[-1]["body"].content))
        self.assertEqual(ui.session["uid"], "12345678")
        self.urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
