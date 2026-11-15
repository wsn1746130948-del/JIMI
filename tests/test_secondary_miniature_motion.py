# 测试阅读说明：本文件覆盖“二级页面缩小预览和过渡收尾”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline checks for complete, uniformly scaled secondary-page entry.

The real page builders and controller run against an inert Flet transport.
Geometry is sampled from the native animation endpoints; this is not a claim
about device frame rates. No account, server or AI request is executed.
"""

from __future__ import annotations

import asyncio
import copy
import json
import math
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import flet as ft
import jimitalk_phone as app
from test_ui_versions import FakePage, labels, walk
from test_ui_picker_motion import flutter_curve

REAL_SLEEP = asyncio.sleep
STYLES = ("legacy", "new", "millennium")


def entry_curve(curve, progress):
    """Include Flutter's monotone quartic ease without approximating a spring."""
    if curve != ft.AnimationCurve.EASE_OUT_QUART:
        return flutter_curve(curve, progress)
    if progress <= 0 or progress >= 1:
        return max(0.0, min(1.0, progress))
    low, high = 0.0, 1.0
    for _ in range(40):
        parameter = (low + high) / 2
        other = 1 - parameter
        x = 3 * other * other * parameter * .165 + 3 * other * parameter * parameter * .44 + parameter ** 3
        if x < progress:
            low = parameter
        else:
            high = parameter
    parameter = (low + high) / 2
    other = 1 - parameter
    return 3 * other * other * parameter * .84 + 3 * other * parameter * parameter + parameter ** 3


class SecondaryMiniatureMotionTests(unittest.TestCase):
    def setUp(self):
        tasktemp = tempfile.TemporaryDirectory(prefix="jimi-miniature-motion-", dir=REPOSITORY / "tests")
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

    def tearDown(self):
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def make_ui(self, style="new", *, width=390, height=844):
        store = app.LocalStore()
        store.settings.update(
            ui_version=style, dark=False, navigation_style="dock",
            server_url="http://127.0.0.1:1", phone="13800000000",
            nickname="隔离用户", avatar="", uid="local-uid",
        )
        store.save_settings()
        page = FakePage(width)
        page.height = height
        ui = app.MobileUI(page)
        self.addCleanup(ui.stop)
        ui.friends = [{"phone": "13900000000", "nickname": "本地朋友", "avatar": ""}]
        ui.groups = [{"id": "local-group", "name": "本地群", "members": []}]
        ui.store.write_cache(ui._cache_scope(), "contacts", json.dumps({
            "friends": ui.friends, "groups": ui.groups,
        }, ensure_ascii=False), 1)
        target = {"type": "friend", "id": ui.friends[0]["phone"]}
        ui.store.write_cache(ui._cache_scope(), ui._chat_cache_key(target), json.dumps({
            "messages": [{"id": "offline-message", "type": "text", "msg": "完整消息",
                          "sender": target["id"], "time": "12:34:56"}],
            "next_index": 1,
        }, ensure_ascii=False), 1)
        ui._mount_scene_host()
        ui.show_primary("chat", animate=False)
        return ui

    def seed_source(self, ui, *, left=24.0, top=140.0, width=None, height=64.0):
        width = float(ui.page.width) - 48 if width is None else width
        source = ui.friends_list_host.content.controls[0]
        ui._last_press_source = dict(
            left=left, top=top, width=width, height=height, radius=22,
            control=source, timestamp=time.monotonic(),
        )
        return source

    def open_page(self, ui, kind):
        if kind == "appearance":
            ui.open_appearance_page()
        elif kind == "account":
            ui.open_account_page()
        elif kind == "profile":
            ui.open_user_profile(ui.friends[0])
        elif kind == "chat":
            ui.open_chat(ui.friends[0], False)
        else:
            ui.show_secondary(ft.Container(expand=True, content=ft.Text("完整二级页面")), kind=kind)
        return ui._secondary_stack[-1]

    async def instant_sleep(self, _duration):
        await REAL_SLEEP(0)

    def enter(self, ui, entry):
        with patch.object(app.asyncio, "sleep", new=self.instant_sleep):
            asyncio.run(ui._animate_secondary_in(entry))

    def assert_initial_canvas(self, ui, entry):
        width, height = float(ui.page.width), float(ui.page.height)
        left, top, right, bottom = entry["bounds"]
        source_width, source_height = width - left - right, height - top - bottom
        body, surface = entry["body"], entry["surface"]
        self.assertTrue(entry["miniature_entry"])
        self.assertEqual((body.width, body.height), (width, height))
        self.assertEqual((body.left, body.top), ((source_width - width) / 2, (source_height - height) / 2))
        self.assertIsNone(body.right)
        self.assertIsNone(body.bottom)
        self.assertEqual(body.scale.alignment, ft.Alignment.CENTER)
        self.assertAlmostEqual(body.scale.scale, min(source_width / width, source_height / height))
        self.assertIsNone(body.scale.scale_x)
        self.assertIsNone(body.scale.scale_y)
        self.assertEqual(body.animate_position.duration, surface.animate_position.duration)
        self.assertEqual(body.animate_position.curve, surface.animate_position.curve)
        self.assertEqual(body.animate_scale.duration, surface.animate_position.duration)
        self.assertEqual(body.animate_scale.curve, surface.animate_position.curve)
        self.assertNotIn(surface.animate_position.curve, (ft.AnimationCurve.EASE_OUT_BACK, ft.AnimationCurve.ELASTIC_OUT))

    def test_real_secondary_builders_start_with_complete_centered_miniature_in_all_styles(self):
        for style in STYLES:
            for kind in ("appearance", "account", "profile", "secondary", "chat"):
                with self.subTest(style=style, kind=kind):
                    ui = self.make_ui(style)
                    self.seed_source(ui)
                    entry = self.open_page(ui, kind)
                    self.assert_initial_canvas(ui, entry)
                    self.assertTrue(labels(entry["body"].content))
                    self.assertFalse(entry["ready"].is_set())

    def test_every_sample_keeps_the_entire_page_inside_the_growing_source_clip(self):
        for style in STYLES:
            for width, height, source_height in ((320, 844, 56), (390, 844, 72), (844, 390, 92)):
                with self.subTest(style=style, width=width, height=height):
                    ui = self.make_ui(style, width=width, height=height)
                    self.seed_source(ui, left=24, top=height - source_height - 35, height=source_height)
                    entry = self.open_page(ui, "secondary")
                    self.assert_initial_canvas(ui, entry)
                    body = entry["body"]
                    left, top, right, bottom = entry["bounds"]
                    source_width = width - left - right
                    source_height = height - top - bottom
                    initial_scale = body.scale.scale
                    previous = 0.0
                    for index in range(121):
                        progress = entry_curve(entry["surface"].animate_position.curve, index / 120)
                        self.assertGreaterEqual(progress + 1e-9, previous)
                        self.assertLessEqual(progress, 1.0)
                        previous = progress
                        clip_left, clip_top = left * (1 - progress), top * (1 - progress)
                        clip_width = source_width + (width - source_width) * progress
                        clip_height = source_height + (height - source_height) * progress
                        canvas_left = body.left * (1 - progress)
                        canvas_top = body.top * (1 - progress)
                        scale = initial_scale + (1 - initial_scale) * progress
                        center_x = clip_left + canvas_left + width / 2
                        center_y = clip_top + canvas_top + height / 2
                        self.assertAlmostEqual(center_x, clip_left + clip_width / 2)
                        self.assertAlmostEqual(center_y, clip_top + clip_height / 2)
                        self.assertGreaterEqual(center_x - width * scale / 2 + 1e-8, clip_left)
                        self.assertLessEqual(center_x + width * scale / 2, clip_left + clip_width + 1e-8)
                        self.assertGreaterEqual(center_y - height * scale / 2 + 1e-8, clip_top)
                        self.assertLessEqual(center_y + height * scale / 2, clip_top + clip_height + 1e-8)

    def test_chat_preview_retires_at_the_first_target_commit_not_after_expansion(self):
        for style in STYLES:
            with self.subTest(style=style):
                ui = self.make_ui(style)
                source = self.seed_source(ui)
                source_identity = tuple(id(control) for control in walk(source))
                entry = self.open_page(ui, "chat")
                landing = entry["chat_landing"]
                self.assertIsNotNone(landing)
                self.assertEqual(landing.content.opacity, 1)
                self.assertEqual(entry["body"].opacity, 0)
                waits = []

                async def checkpoint(duration):
                    waits.append((duration, entry["body"].opacity, landing.content.opacity,
                                  landing.offset.x, entry["chat_content"], entry["ready"].is_set()))
                    await REAL_SLEEP(0)

                with patch.object(app.asyncio, "sleep", new=checkpoint):
                    asyncio.run(ui._animate_secondary_in(entry))
                self.assertEqual(waits[0][0], .018)
                self.assertEqual(waits[0][1:5], (0, 1, 0, "source"))
                self.assertEqual(waits[1][1:5], (1, 0, 2, "body"))
                self.assertFalse(waits[1][-1])
                self.assertTrue(entry["ready"].is_set())
                self.assertEqual(tuple(id(control) for control in walk(source)), source_identity)

    def test_settled_canvas_restores_responsive_layout_without_rebuilding_contents(self):
        for style in STYLES:
            for kind in ("appearance", "chat"):
                with self.subTest(style=style, kind=kind):
                    ui = self.make_ui(style)
                    self.seed_source(ui)
                    entry = self.open_page(ui, kind)
                    body = entry["body"]
                    content = body.content
                    identities = tuple((id(control), control._i) for control in walk(content))
                    business = copy.deepcopy((ui.store.settings, ui.session, ui.friends, ui.groups))
                    self.enter(ui, entry)
                    self.assertTrue(entry["ready"].is_set())
                    self.assertEqual((body.left, body.top, body.right, body.bottom), (0, 0, 0, 0))
                    self.assertEqual((body.width, body.height), (math.inf, math.inf))
                    self.assertEqual(body.scale.scale, 1)
                    self.assertEqual(body.scale.alignment, ft.Alignment.CENTER)
                    self.assertEqual(body.opacity, 1)
                    self.assertIs(body.content, content)
                    self.assertEqual(tuple((id(control), control._i) for control in walk(content)), identities)
                    self.assertEqual((ui.store.settings, ui.session, ui.friends, ui.groups), business)

    def test_replace_updates_the_same_miniature_instead_of_restarting_entry(self):
        ui = self.make_ui("millennium")
        self.seed_source(ui)
        entry = self.open_page(ui, "appearance")
        body, surface, wrapper = entry["body"], entry["surface"], entry["wrapper"]
        initial = (body.width, body.height, body.left, body.top, body.scale.scale,
                   surface.left, surface.top, surface.right, surface.bottom)
        scheduled = len(ui.page.scheduled)
        ui.open_appearance_page(replace=True)
        self.assertIs(ui._secondary_stack[-1], entry)
        self.assertIs(entry["body"], body)
        self.assertIs(entry["surface"], surface)
        self.assertIs(entry["wrapper"], wrapper)
        self.assertEqual((body.width, body.height, body.left, body.top, body.scale.scale,
                          surface.left, surface.top, surface.right, surface.bottom), initial)
        self.assertEqual(len(ui.page.scheduled), scheduled)
        self.enter(ui, entry)
        self.assertTrue(entry["ready"].is_set())

    def test_stale_open_task_cannot_reveal_a_removed_or_closing_page(self):
        for action in ("back", "clear", "stop"):
            for checkpoint_index in (1, 2):
                with self.subTest(action=action, checkpoint=checkpoint_index):
                    ui = self.make_ui()
                    self.seed_source(ui)
                    entry = self.open_page(ui, "account")
                    waits = 0
                    interrupted = False

                    async def checkpoint(duration):
                        nonlocal waits, interrupted
                        waits += 1
                        if not interrupted and waits == checkpoint_index:
                            interrupted = True
                            if action == "back":
                                ui.go_back()
                                await ui._animate_secondary_out()
                            elif action == "clear":
                                ui._clear_secondary_views()
                            else:
                                ui.stop()
                        await REAL_SLEEP(0)

                    with patch.object(app.asyncio, "sleep", new=checkpoint):
                        asyncio.run(ui._animate_secondary_in(entry))
                    self.assertTrue(interrupted)
                    if action != "stop":
                        self.assertFalse(ui._secondary_stack)
                        self.assertEqual(ui._scene_host.controls, [ui._root_scene])
                    else:
                        self.assertTrue(ui._stopped)
                        self.assertFalse(entry["ready"].is_set())

    def test_nested_back_finishes_the_parent_miniature_at_full_size(self):
        for style in STYLES:
            with self.subTest(style=style):
                ui = self.make_ui(style)
                self.seed_source(ui)
                parent = self.open_page(ui, "account")
                parent_content = parent["body"].content
                self.assertLess(parent["body"].scale.scale, 1)
                self.seed_source(ui, left=250, top=20, width=46, height=46)
                child = self.open_page(ui, "profile")
                self.assertIsNot(parent, child)
                ui._pop_secondary_now()
                self.assertIs(ui._secondary_stack[-1], parent)
                self.assertTrue(parent["ready"].is_set())
                self.assertEqual(parent["body"].scale.scale, 1)
                self.assertEqual(parent["body"].scale.alignment, ft.Alignment.CENTER)
                self.assertEqual((parent["body"].left, parent["body"].top,
                                  parent["body"].right, parent["body"].bottom), (0, 0, 0, 0))
                self.assertEqual((parent["body"].width, parent["body"].height), (math.inf, math.inf))
                self.assertEqual(parent["surface"].scale.scale, 1)
                self.assertIs(parent["body"].content, parent_content)

    def test_back_between_responsive_commit_and_ready_never_animates_infinite_geometry(self):
        for style in STYLES:
            with self.subTest(style=style):
                ui = self.make_ui(style)
                self.seed_source(ui)
                entry = self.open_page(ui, "account")
                # Emulate a back event during the final commit, before ready.
                ui._settle_secondary_canvas(entry)
                self.assertFalse(entry["ready"].is_set())
                self.assertEqual(entry["body"].width, math.inf)
                ui.page.width, ui.page.height = 844, 390
                content = entry["body"].content
                snapshots = []

                async def checkpoint(_duration):
                    body, surface = entry["body"], entry["surface"]
                    snapshots.append((body.width, body.height, body.left, body.top,
                                      body.scale.scale, surface.left, surface.top,
                                      surface.right, surface.bottom))
                    await REAL_SLEEP(0)

                ui.go_back()
                with patch.object(app.asyncio, "sleep", new=checkpoint):
                    asyncio.run(ui._animate_secondary_out())
                self.assertTrue(snapshots)
                for geometry in snapshots:
                    self.assertTrue(all(math.isfinite(value) for value in geometry))
                    self.assertEqual(geometry[:2], (844, 390))
                self.assertIs(entry["body"].content, content)
                self.assertFalse(ui._secondary_stack)

    def test_photo_and_unanimated_pages_keep_their_existing_entry_contract(self):
        for style in STYLES:
            with self.subTest(style=style):
                ui = self.make_ui(style)
                self.seed_source(ui, width=210, height=160)
                photo = ft.Container(expand=True, content=ft.Text("离线图片占位"))
                ui.show_secondary(photo, kind="image", fullscreen=True)
                entry = ui._secondary_stack[-1]
                self.assertFalse(entry.get("miniature_entry", False))
                self.assertIsNone(entry["body"].scale)
                self.assertIsNone(entry["body"].animate_scale)
                self.assertEqual(entry["body"].opacity, 1)
                self.assertEqual(entry["surface"].bgcolor, "#000000")
                ui._clear_secondary_views(update=False)
                self.seed_source(ui)
                ui.show_secondary(ft.Container(expand=True, content=ft.Text("完整静态页面")), animate=False)
                entry = ui._secondary_stack[-1]
                self.assertFalse(entry.get("miniature_entry", False))
                self.assertTrue(entry["ready"].is_set())
                self.assertEqual(entry["body"].opacity, 1)
                self.assertEqual(entry["body"].scale.scale, 1)
                self.assertEqual((entry["surface"].left, entry["surface"].top,
                                  entry["surface"].right, entry["surface"].bottom), (0, 0, 0, 0))

    def test_cancel_pending_miniature_preserves_center_geometry_and_exclusive_source_handoff(self):
        async def scenario(ui, kind, has_source, rotate, interruption):
            source = self.seed_source(ui) if has_source else None
            source_ids = tuple((id(control), control._i) for control in walk(source)) if source else None
            entry = self.open_page(ui, kind)
            body, surface = entry["body"], entry["surface"]
            fixed_canvas = body.width, body.height
            original_content = body.content
            opening_paused, release_opening = asyncio.Event(), asyncio.Event()
            opening_task = None
            opening_waits = 0
            cancellation_frames = []

            async def checkpoint(duration):
                nonlocal opening_waits
                if asyncio.current_task() is opening_task:
                    opening_waits += 1
                    if opening_waits == 2:
                        # Freeze after the first target commit, while the native
                        # expansion is still in flight and ready is unset.
                        opening_paused.set()
                        await release_opening.wait()
                    await REAL_SLEEP(0)
                    return

                landing = entry.get("chat_landing")
                if landing is None and len(surface.content.controls) > 2:
                    landing = surface.content.controls[-1]
                preview = landing.content if landing is not None else None
                cancellation_frames.append({
                    "wait": duration,
                    "canvas": (body.width, body.height),
                    "position": (body.left, body.top, body.right, body.bottom),
                    "scale": (body.scale.scale, body.scale.alignment),
                    "bounds": (surface.left, surface.top, surface.right, surface.bottom),
                    "surface_scale": surface.scale.scale,
                    "body_opacity": body.opacity,
                    "body_fade_ms": body.animate_opacity.duration,
                    "preview_size": (preview.width, preview.height) if preview else None,
                    "preview_opacity": preview.opacity if preview else None,
                    "preview_parked": landing.offset.x == 2 if landing and landing.offset else False,
                    "animations": ((body.animate_position.duration, body.animate_position.curve),
                                   (body.animate_scale.duration, body.animate_scale.curve),
                                   (surface.animate_position.duration, surface.animate_position.curve)),
                })
                if len(cancellation_frames) == 1:
                    if interruption == "clear":
                        ui._clear_secondary_views()
                    elif interruption == "stop":
                        ui.stop()
                await REAL_SLEEP(0)

            with patch.object(app.asyncio, "sleep", new=checkpoint):
                opening_task = asyncio.create_task(ui._animate_secondary_in(entry))
                await opening_paused.wait()
                self.assertEqual(body.opacity, 1)
                self.assertFalse(entry["ready"].is_set())
                if rotate:
                    ui.page.width, ui.page.height = 844, 390
                bounds = ui._chat_return_bounds(entry)
                left, top, right, bottom = bounds
                source_width = float(ui.page.width) - left - right
                source_height = float(ui.page.height) - top - bottom
                self.assertGreaterEqual(min(bounds), 0)
                self.assertGreater(source_width, 0)
                self.assertGreater(source_height, 0)
                ui.go_back()
                await ui._animate_secondary_out()
                state_after_cancel = tuple(ui._scene_host.controls)
                release_opening.set()
                await opening_task

            self.assertTrue(cancellation_frames)
            canvas_width, canvas_height = fixed_canvas
            for frame in cancellation_frames:
                self.assertEqual(frame["canvas"], fixed_canvas, frame)
                self.assertEqual(frame["position"], ((source_width - canvas_width) / 2,
                                                     (source_height - canvas_height) / 2, None, None), frame)
                self.assertEqual(frame["scale"][1], ft.Alignment.CENTER, frame)
                self.assertAlmostEqual(frame["scale"][0],
                                       min(source_width / canvas_width, source_height / canvas_height))
                self.assertEqual(frame["bounds"], bounds, frame)
                self.assertEqual(frame["surface_scale"], 1, frame)
                self.assertEqual(frame["animations"],
                                 ((240, ft.AnimationCurve.EASE_OUT_CUBIC),) * 3, frame)
                self.assertAlmostEqual(left + frame["position"][0] + canvas_width / 2,
                                       left + source_width / 2)
                self.assertAlmostEqual(top + frame["position"][1] + canvas_height / 2,
                                       top + source_height / 2)
                if has_source:
                    self.assertEqual(frame["preview_size"], (source_width, source_height), frame)
                    self.assertFalse(frame["body_opacity"] > 0 and frame["preview_opacity"] > 0, frame)
                    if frame["preview_opacity"] > 0:
                        # The source may reappear only after the retiring body
                        # is forced invisible in the same client commit.
                        self.assertEqual(frame["body_opacity"], 0, frame)
                        self.assertEqual(frame["body_fade_ms"], 0, frame)
                        self.assertFalse(frame["preview_parked"], frame)
                else:
                    self.assertIsNone(frame["preview_size"], frame)
                    self.assertEqual(frame["body_opacity"], 1, frame)
            if has_source:
                self.assertEqual(cancellation_frames[0]["preview_opacity"], 0)
                if interruption == "none":
                    self.assertEqual(cancellation_frames[-1]["preview_opacity"], 1)
                self.assertEqual(tuple((id(control), control._i) for control in walk(source)), source_ids)
            self.assertIs(body.content, original_content)
            self.assertEqual(tuple(ui._scene_host.controls), state_after_cancel,
                             "A delayed opening task must not remount a canceled page")
            self.assertFalse(ui._secondary_closing)
            if interruption == "stop":
                self.assertTrue(ui._stopped)
                self.assertFalse(entry["ready"].is_set())
            else:
                self.assertFalse(ui._secondary_stack)
                self.assertEqual(ui._scene_host.controls, [ui._root_scene])

        for style in STYLES:
            for kind in ("appearance", "account", "chat"):
                for has_source in (False, True):
                    for rotate in (False, True):
                        for interruption in ("none", "clear", "stop"):
                            with self.subTest(style=style, kind=kind, source=has_source,
                                              rotate=rotate, interruption=interruption):
                                asyncio.run(scenario(self.make_ui(style), kind, has_source, rotate, interruption))


if __name__ == "__main__":
    unittest.main(verbosity=2)
