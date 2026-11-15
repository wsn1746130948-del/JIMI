# 测试阅读说明：本文件覆盖“聊天壁纸和页面背景交接”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline chat canvas ownership and wallpaper handoff regressions."""

import asyncio
import copy
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, walk


REAL_SLEEP = asyncio.sleep


async def next_frame(_):
    await REAL_SLEEP(0)


class ChatWallpaperHandoffTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    @contextmanager
    def scene(self, style, native, *, dark=False, home=True):
        ui = self.make_ui(style, dark=dark)
        ui._native_scene_motion = ui._liquid_native_page_motion = native
        first = ui.friends[0]
        second = dict(first, phone="13900000001", nickname="No photo")
        paths = {None: "home.jpg" if home else "", first["phone"]: "friend.jpg"}
        if style == "millennium":
            paths = {None: "millennium-fixed.jpg", first["phone"]: "millennium-fixed.jpg"}

        def artwork(path, *, chat=False):
            return (ft.Container(expand=True, bgcolor="#182838", data=("photo", path, chat))
                    if path else None)

        for target in (first, second):
            room = {"type": "friend", "id": target["phone"]}
            ui._performance.remember_chat(ui._cache_scope(), ui._chat_cache_key(room), {
                "messages": [{"id": target["phone"], "type": "text", "msg": target["nickname"],
                              "sender": target["phone"], "time": "12:00:00"}], "next_index": 1})
        with patch.object(ui, "_wallpaper_path", side_effect=lambda key=None: paths.get(key, "")), \
                patch.object(ui, "_wallpaper_art", side_effect=artwork), \
                patch.object(app.asyncio, "sleep", new=next_frame):
            ui._sync_global_wallpaper()
            yield ui, first, second, paths
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    @staticmethod
    def background(entry):
        return (entry["surface"].background if entry.get("native_frame")
                else entry["frame_backdrop"].content)

    def assert_canvas(self, ui, entry, canvas, path):
        self.assertIs(self.background(entry), canvas)
        self.assertIs(canvas, entry["chat_wallpaper"])
        self.assertEqual(canvas.bgcolor, ui.palette.bg)
        self.assertEqual(sum(control is canvas for control in walk(entry["wrapper"])), 1)
        self.assertFalse(any(control is canvas for control in walk(entry["body"])))
        photos = [control.data[1] for control in walk(entry["wrapper"])
                  if isinstance(control.data, tuple) and control.data[:1] == ("photo",)]
        self.assertEqual(photos, [path] if path else [])
        self.assertEqual(entry["body"].content.bgcolor, "#00000000")
        if entry.get("native_frame"):
            self.assertEqual(entry["surface"].background_image, path)

    async def open(self, ui, target):
        ui.open_chat(target, False)
        entry = ui._secondary_stack[-1]
        if entry.get("native_frame"):
            await entry["surface"].on_settled(SimpleNamespace(opened=True, motion_epoch=entry["motion_epoch"]))
        else:
            await ui._animate_secondary_in(entry)
        return entry

    async def close(self, ui, entry):
        ui.go_back()
        if entry.get("native_frame"):
            await entry["surface"].on_settled(SimpleNamespace(opened=False, motion_epoch=entry["motion_epoch"]))
        else:
            await ui._animate_secondary_out(entry)
        self.assertFalse(ui._secondary_stack)

    async def test_photo_plain_photo_round_trip_keeps_home_and_room_content_separate(self):
        for style in ("legacy", "new", "liquid"):
            for native in (False, True):
                for dark in (False, True):
                    for home in (False, True):
                        with self.subTest(style=style, native=native, dark=dark, home=home), \
                                self.scene(style, native, dark=dark, home=home) as (ui, first, second, paths):
                            home_layer = ui._global_wallpaper_layer
                            home_art = home_layer.content
                            before = copy.deepcopy(ui.store.settings)
                            retired = []
                            for target, path in ((first, paths[first["phone"]]), (second, ""),
                                                 (first, paths[first["phone"]])):
                                ui.open_chat(target, False)
                                entry, canvas = ui._secondary_stack[-1], ui._chat_wallpaper_layer
                                self.assert_canvas(ui, entry, canvas, path)
                                for old in retired:
                                    self.assertFalse(any(control is old for control in walk(ui._scene_host)))
                                if native:
                                    await entry["surface"].on_settled(SimpleNamespace(
                                        opened=True, motion_epoch=entry["motion_epoch"]))
                                else:
                                    await ui._animate_secondary_in(entry)
                                self.assert_canvas(ui, entry, canvas, path)
                                self.assertEqual(ui.chat_messages[0]["id"], target["phone"])
                                await self.close(ui, entry)
                                self.assertIs(ui._global_wallpaper_layer, home_layer)
                                self.assertIs(home_layer.content, home_art)
                                retired.append(canvas)
                            self.assertEqual(ui.store.settings, before)

    async def test_live_replacement_reuses_canvas_and_retired_entry_cannot_reappear(self):
        for style in ("legacy", "new", "liquid"):
            for native in (False, True):
                with self.subTest(style=style, native=native), self.scene(style, native) as (ui, first, second, paths):
                    old = await self.open(ui, first)
                    canvas = ui._chat_wallpaper_layer
                    for path in ("replacement.jpg", "", "friend.jpg"):
                        paths[first["phone"]] = path
                        ui._refresh_wallpaper_ui(first["phone"])
                        self.assert_canvas(ui, old, canvas, path)
                    await self.close(ui, old)
                    current = await self.open(ui, second)
                    plain_canvas = ui._chat_wallpaper_layer
                    await ui._animate_secondary_in(old)
                    if native:
                        await old["surface"].on_settled(SimpleNamespace(opened=True, motion_epoch=0))
                    self.assertIs(ui._secondary_stack[-1], current)
                    self.assert_canvas(ui, current, plain_canvas, "")
                    self.assertIsNot(canvas, plain_canvas)

    async def test_group_uses_opaque_default_canvas_instead_of_friend_or_home_photo(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            for native in (False, True):
                with self.subTest(style=style, native=native), self.scene(style, native) as (ui, first, _, paths):
                    friend = await self.open(ui, first)
                    await self.close(ui, friend)
                    ui.open_chat(ui.groups[0], True)
                    entry = ui._secondary_stack[-1]
                    self.assert_canvas(ui, entry, ui._chat_wallpaper_layer,
                                       paths[None] if style == "millennium" else "")

    async def test_late_wallpaper_refresh_does_not_change_a_closing_canvas(self):
        for style in ("legacy", "new", "liquid"):
            for native in (False, True):
                with self.subTest(style=style, native=native), self.scene(style, native) as (ui, first, _, paths):
                    entry = await self.open(ui, first)
                    canvas, image = ui._chat_wallpaper_layer, ui._chat_wallpaper_layer.content
                    messages, composer = ui.chat_list, ui.chat_input
                    composer.value = "Unsent draft"
                    ui.go_back()
                    self.assertTrue(entry["closing"])
                    paths[first["phone"]] = "late-picker-result.jpg"
                    ui._refresh_wallpaper_ui(first["phone"])
                    self.assertIs(canvas.content, image)
                    self.assert_canvas(ui, entry, canvas, "friend.jpg")
                    self.assertIs(ui.chat_list, messages)
                    self.assertIs(ui.chat_input, composer)
                    self.assertEqual(composer.value, "Unsent draft")
                    await self.close(ui, entry)

    async def test_fallback_wallpaper_stays_in_viewport_coordinates_through_real_motion(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style), self.scene(style, False) as (ui, first, _, paths):
                ui.open_chat(first, False)
                entry = ui._secondary_stack[-1]
                canvas, artwork = ui._chat_wallpaper_layer, ui._chat_wallpaper_layer.content
                messages, composer = ui.chat_list, ui.chat_input
                message_id, composer_id = messages._i, composer._i
                composer.value = "Keep this draft"
                home = ui._global_wallpaper_layer.content
                frames = []
                update = ui._update_transition_layer

                def observe(control):
                    update(control)
                    if not any(current is entry for current in ui._secondary_stack):
                        return
                    surface, backdrop = entry["surface"], entry["frame_backdrop"]
                    self.assertEqual((surface.left or 0) + (backdrop.left or 0), 0)
                    self.assertEqual((surface.top or 0) + (backdrop.top or 0), 0)
                    self.assertIn(backdrop.width, (ui.page.width, float("inf")))
                    self.assertIn(backdrop.height, (ui.page.height, float("inf")))
                    if backdrop.width == float("inf"):
                        self.assertEqual((backdrop.right, backdrop.bottom), (0, 0))
                    else:
                        self.assertEqual((backdrop.right, backdrop.bottom), (None, None))
                        self.assertEqual(backdrop.animate_position.duration, surface.animate_position.duration)
                        self.assertEqual(backdrop.animate_position.curve, surface.animate_position.curve)
                    self.assertIs(canvas.content, artwork)
                    self.assertIs(ui._global_wallpaper_layer.content, home)
                    self.assertIs(ui.chat_list, messages)
                    self.assertIs(ui.chat_input, composer)
                    self.assertEqual((messages._i, composer._i), (message_id, composer_id))
                    self.assertEqual(composer.value, "Keep this draft")
                    self.assert_canvas(ui, entry, canvas, paths[first["phone"]])
                    frames.append(entry["closing"])

                observe(entry["wrapper"])
                with patch.object(ui, "_update_transition_layer", side_effect=observe):
                    await ui._animate_secondary_in(entry)
                    await self.close(ui, entry)
                self.assertIn(False, frames)
                self.assertIn(True, frames)


if __name__ == "__main__":
    unittest.main()
