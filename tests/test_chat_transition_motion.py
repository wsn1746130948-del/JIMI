# 测试阅读说明：本文件覆盖“聊天页面进入退出过渡”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline frame-by-frame regression checks for chat enter/return motion.

Only the Flet transport and animation clock are replaced. Real contact-card
handlers, chat builders, transition methods and back handling run unchanged.
Mount identities stand in for retained native scroll state; this is not a
Flutter screenshot or an assertion about actual device frame timing.
"""

from __future__ import annotations

import asyncio
import copy
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import flet as ft
import jimitalk_phone as app
from test_ui_versions import FakePage, walk

REAL_SLEEP = asyncio.sleep


def mounted_state(root):
    """Record native IDs and parent wrappers whose replacement loses scroll."""
    return tuple(
        (id(control), control._i, id(control._parent()) if control._parent else None,
         getattr(control, "opacity", None), getattr(control, "visible", None),
         getattr(control, "ignore_interactions", None))
        for control in walk(root)
    )


class MotionPage(FakePage):
    def __init__(self, width=390):
        super().__init__(width)
        self.observe = None
        self.frames = []
        self.elapsed = 0.0

    def update(self, *controls):
        super().update(*controls)
        if self.observe is not None:
            self.frames.append(self.observe())


class ChatTransitionMotionTests(unittest.TestCase):
    def setUp(self):
        # All test storage is temporary and stays on the repository's D: drive.
        tasktemp = tempfile.TemporaryDirectory(prefix="jimi-chat-motion-", dir=REPOSITORY / "tests")
        self.addCleanup(tasktemp.cleanup)
        environment = patch.dict("os.environ", {
            "FLET_APP_STORAGE_DATA": tasktemp.name,
            "JIMITALK_SERVER_URL": "http://127.0.0.1:1",
        })
        environment.start()
        self.addCleanup(environment.stop)
        urlopen_guard = patch("urllib.request.urlopen", side_effect=AssertionError("UI test attempted network IO"))
        self.urlopen = urlopen_guard.start()
        self.addCleanup(urlopen_guard.stop)
        connect_guard = patch.object(socket, "create_connection", side_effect=AssertionError("UI test attempted a socket"))
        self.connect = connect_guard.start()
        self.addCleanup(connect_guard.stop)

    def make_ui(self, version, dark, width=390):
        store = app.LocalStore()
        store.settings.update(
            ui_version=version, dark=dark, navigation_style="dock",
            server_url="http://127.0.0.1:1", phone="13800000000",
            nickname="隔离用户", avatar="", uid="local-uid",
        )
        store.save_settings()
        page = MotionPage(width)
        ui = app.MobileUI(page)
        self.addCleanup(ui.stop)
        ui.friends = [
            {"phone": f"139000000{index:02d}", "nickname": f"本地朋友 {index}", "avatar": ""}
            for index in range(12)
        ]
        ui.groups = [{"id": "local-group", "name": "本地群", "members": []}]
        ui.store.write_cache(ui._cache_scope(), "contacts", json.dumps({
            "friends": ui.friends, "groups": ui.groups,
        }, ensure_ascii=False), 1)
        target = {"type": "friend", "id": ui.friends[0]["phone"]}
        ui.store.write_cache(ui._cache_scope(), ui._chat_cache_key(target), json.dumps({
            "messages": [{"id": "offline-message", "type": "text", "msg": "保留消息正文",
                          "sender": target["id"], "time": "12:34:56"}],
            "next_index": 1,
        }, ensure_ascii=False), 1)
        ui._mount_scene_host()
        ui.show_primary("chat", animate=False)
        self.assertEqual(ui.dark, dark)
        return ui

    def watch(self, ui):
        contacts = ui.friends_list_host.content
        retained = (ui._root_scene, ui.screen_host, ui._primary_panes["chat"],
                    ui.friends_list_host, ui.groups_list_host)
        baseline = mounted_state(contacts)
        retained_baseline = tuple((id(control), control._i, control.ignore_interactions)
                                  for control in retained)
        # A scroll event reports the user's existing position. Preserving this
        # control's native ID/parent and issuing no scroll_to command preserves it.
        scroll = {"pixels": 137.25}
        contacts.on_scroll = lambda event: scroll.update(pixels=event.pixels)
        contacts.on_scroll(SimpleNamespace(pixels=137.25))
        scroll_handler = contacts.on_scroll

        def snapshot():
            frame = {
                "time": ui.page.elapsed,
                "contacts": mounted_state(contacts),
                "retained": tuple((id(control), control._i, control.ignore_interactions)
                                  for control in retained),
                "list_identity": id(ui.friends_list_host.content),
            }
            if ui._secondary_stack:
                entry = ui._secondary_stack[-1]
                body, surface, landing = entry["body"], entry["surface"], entry.get("chat_landing")
                frame.update(
                    entry=id(entry), body_id=id(body), chat_list=id(ui.chat_list),
                    chat_native_id=ui.chat_list._i, chat_parent=id(ui.chat_list._parent()),
                    surface_bg=surface.bgcolor, surface_opacity=surface.opacity,
                    surface_bounds=(surface.left, surface.top, surface.right, surface.bottom),
                    motion_duration=surface.animate_position.duration,
                    body_opacity=body.opacity, content=entry.get("chat_content"),
                    body_duration=body.animate_opacity.duration if body.animate_opacity else 0,
                    closing=entry["closing"],
                )
                if landing is not None:
                    preview = landing.content
                    frame.update(
                        cover_bg=landing.bgcolor, preview_size=(preview.width, preview.height),
                        preview_opacity=preview.opacity if landing.offset.x == 0 else 0.0,
                        preview_duration=preview.animate_opacity.duration if preview.animate_opacity else 0,
                    )
            return frame

        ui.page.observe = snapshot
        return contacts, baseline, retained_baseline, scroll, scroll_handler

    async def advance(self, page, duration):
        page.elapsed += duration
        await REAL_SLEEP(0)

    def tap_contact(self, ui):
        frame = ui.friends_list_host.content.controls[0]
        detector = frame.content
        event = SimpleNamespace(
            control=detector, local_position=ft.Offset(24, 12),
            global_position=ft.Offset(40, 112),
        )
        detector.on_tap_down(event)
        asyncio.run(detector.on_tap(event))
        return ui._secondary_stack[-1]

    def assert_frames(self, ui, watched, entry, chat_list):
        contacts, baseline, retained_baseline, scroll, scroll_handler = watched
        active_frames = [frame for frame in ui.page.frames if frame.get("entry") == id(entry)]
        self.assertGreaterEqual(len(active_frames), 2)
        for frame in ui.page.frames:
            context = {key: value for key, value in frame.items() if key not in {"contacts", "retained"}}
            self.assertEqual(frame["contacts"], baseline, context)
            self.assertEqual(frame["retained"], retained_baseline, context)
            self.assertEqual(frame["list_identity"], id(contacts), context)
        previous = None
        body_fade_start = preview_fade_start = None
        for frame in active_frames:
            context = {key: value for key, value in frame.items() if key not in {"contacts", "retained"}}
            self.assertEqual(frame["surface_bg"], ui.palette.bg, context)
            self.assertEqual(frame["surface_opacity"], 1.0, context)
            self.assertEqual(frame["chat_list"], id(chat_list), context)
            self.assertEqual(frame["chat_native_id"], chat_list._i, context)
            self.assertEqual(frame["chat_parent"], id(chat_list._parent()), context)
            if "cover_bg" in frame:
                self.assertIn(frame["cover_bg"], (None, "#00000000", "transparent"), context)
                left, top, right, bottom = entry["bounds"]
                width, height = entry["photo_viewport"]
                self.assertEqual(frame["preview_size"], (width - left - right, height - top - bottom), context)
                self.assertFalse(frame["preview_opacity"] > 0 and frame["body_opacity"] > 0, context)
                if previous is not None:
                    if previous["preview_opacity"] > 0 and frame["preview_opacity"] == 0:
                        preview_fade_start = (frame["time"], frame["preview_duration"])
                    if previous["body_opacity"] > 0 and frame["body_opacity"] == 0:
                        body_fade_start = (frame["time"], frame["body_duration"])
                    if previous["body_opacity"] == 0 and frame["body_opacity"] > 0 and preview_fade_start:
                        started, duration = preview_fade_start
                        self.assertGreaterEqual(frame["time"] - started + 1e-9, duration / 1000)
                        self.assertEqual(frame["preview_duration"], 0, context)
                    if previous["preview_opacity"] == 0 and frame["preview_opacity"] > 0 and body_fade_start:
                        started, duration = body_fade_start
                        self.assertGreaterEqual(frame["time"] - started + 1e-9, duration / 1000)
                        self.assertEqual(frame["body_duration"], 0, context)
                previous = frame
        self.assertEqual(scroll["pixels"], 137.25)
        self.assertIs(contacts.on_scroll, scroll_handler)
        self.assertFalse(any(method == "scroll_to" for _, method, _ in ui.page.offline_session.invocations))
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def assert_content_timeline(self, ui, entry, entered_at):
        """The complete miniature replaces the source at the first expansion commit."""
        frames = [frame for frame in ui.page.frames if frame.get("entry") == id(entry)]
        opening = [frame for frame in frames if not frame["closing"]]
        expansion = next(frame for frame in opening if frame["surface_bounds"] == (0, 0, 0, 0))
        started = expansion["time"]
        duration = entry["reveal_ms"] / 1000
        fade = next(frame for frame in opening if frame["preview_opacity"] == 0)
        body = next(frame for frame in opening if frame["body_opacity"] > 0)
        self.assertEqual(fade["time"], started,
                         "The old card must retire when the complete miniature starts expanding")
        self.assertEqual(body["time"], fade["time"],
                         "Swap the two text trees in the same client commit")
        self.assertEqual(fade["preview_duration"], 0,
                         "Do not leave the source card fading over the miniature")
        self.assertGreaterEqual(entered_at - started + 1e-9, duration,
                                "Do not mark the chat ready while the outer frame is still moving")

        closing = [frame for frame in frames if frame["closing"]]
        started = closing[0]["time"]
        duration = closing[0]["motion_duration"] / 1000
        preview = next(frame for frame in closing if frame["preview_opacity"] > 0)
        handoff_delay = preview["time"] - started
        self.assertLessEqual(
            handoff_delay, duration / 3 + 1e-9,
            "Return the source before shrinking the clip removes the chat header and message edges",
        )
        self.assertLessEqual(
            handoff_delay + preview["preview_duration"] / 1000, duration * 0.6 + 1e-9,
            "The returning card must be readable around the middle of the closing motion",
        )

    def test_enter_and_return_keep_background_and_retained_contacts_in_both_versions(self):
        for version in ("new", "legacy"):
            for dark in (False, True):
                for width in (320, 390, 430):
                    with self.subTest(version=version, dark=dark, width=width):
                        ui = self.make_ui(version, dark, width)
                        watched = self.watch(ui)
                        business = (copy.deepcopy(ui.store.settings), copy.deepcopy(ui.session),
                                    copy.deepcopy(ui.friends), copy.deepcopy(ui.groups))
                        entry = self.tap_contact(ui)
                        source = entry["source_control"]
                        source_mount = mounted_state(source)
                        source_children = tuple(id(control) for control in walk(source))
                        chat_list = ui.chat_list
                        with patch.object(app.asyncio, "sleep", new=lambda duration: self.advance(ui.page, duration)):
                            asyncio.run(ui._animate_secondary_in(entry))
                            entered_at = ui.page.elapsed
                            self.assertTrue(entry["ready"].is_set())
                            self.assertEqual(entry["chat_content"], "body")
                            ui.go_back()
                            asyncio.run(ui._animate_secondary_out())
                        self.assertFalse(ui._secondary_stack)
                        self.assertEqual(ui._scene_host.controls, [ui._root_scene])
                        self.assertEqual(mounted_state(source), source_mount)
                        self.assertEqual(tuple(id(control) for control in walk(source)), source_children)
                        ui.render_contact_list(update=True)
                        self.assertEqual((ui.store.settings, ui.session, ui.friends, ui.groups), business)
                        self.assert_frames(ui, watched, entry, chat_list)
                        self.assert_content_timeline(ui, entry, entered_at)

    def test_fast_back_at_each_enter_handoff_cannot_resume_the_closed_chat(self):
        for version in ("new", "legacy"):
            for dark in (False, True):
                for interrupt_at in (1, 2):
                    with self.subTest(version=version, dark=dark, interrupt_at=interrupt_at):
                        ui = self.make_ui(version, dark)
                        watched = self.watch(ui)
                        entry = self.tap_contact(ui)
                        chat_list = ui.chat_list
                        waits = 0
                        interrupted = False

                        async def checkpoint(duration):
                            nonlocal waits, interrupted
                            waits += 1
                            if not interrupted and waits == interrupt_at:
                                interrupted = True
                                ui.go_back()
                                await ui._animate_secondary_out()
                            await self.advance(ui.page, duration)

                        with patch.object(app.asyncio, "sleep", new=checkpoint):
                            asyncio.run(ui._animate_secondary_in(entry))
                        self.assertTrue(interrupted)
                        self.assertFalse(ui._secondary_stack)
                        self.assertFalse(ui._secondary_closing)
                        self.assertIsNone(ui.active_chat)
                        self.assertIsNone(ui.chat_list)
                        self.assert_frames(ui, watched, entry, chat_list)

    def test_source_free_chat_entry_uses_the_same_stable_canvas(self):
        for version in ("new", "legacy"):
            for dark in (False, True):
                with self.subTest(version=version, dark=dark):
                    ui = self.make_ui(version, dark)
                    watched = self.watch(ui)
                    ui.open_chat(ui.friends[0], False)
                    entry, chat_list = ui._secondary_stack[-1], ui.chat_list
                    self.assertIsNone(entry["chat_landing"])
                    with patch.object(app.asyncio, "sleep", new=lambda duration: self.advance(ui.page, duration)):
                        asyncio.run(ui._animate_secondary_in(entry))
                        ui.go_back()
                        asyncio.run(ui._animate_secondary_out())
                    self.assertFalse(ui._secondary_stack)
                    self.assert_frames(ui, watched, entry, chat_list)


if __name__ == "__main__":
    unittest.main(verbosity=2)
