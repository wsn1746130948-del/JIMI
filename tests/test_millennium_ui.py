# 测试阅读说明：本文件覆盖“千禧年主题的独立布局与配色”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline regression coverage for the third, fixed-background presentation.

The native Flet transport is replaced by the existing FakePage recorder. All
runtime files live in a temporary D: directory; producer tasks are never run.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import inspect
import json
import os
import socket
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_ui_versions import FakePage, app, ft, labels, walk


REPOSITORY = Path(app.__file__).resolve().parent
VERSIONS = ("legacy", "new", "millennium")
REAL_SLEEP = asyncio.sleep


async def fast_sleep(_: float) -> None:
    await REAL_SLEEP(0)


class MillenniumUITests(unittest.TestCase):
    def setUp(self):
        self.storage = tempfile.TemporaryDirectory(
            prefix="jimi-millennium-test-", dir=REPOSITORY / "tests")
        self.addCleanup(self.storage.cleanup)
        environment = patch.dict("os.environ", {
            "FLET_APP_STORAGE_DATA": self.storage.name,
            "JIMITALK_SERVER_URL": "http://127.0.0.1:1",
        })
        environment.start()
        self.addCleanup(environment.stop)
        network = patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network IO"))
        self.urlopen = network.start()
        self.addCleanup(network.stop)
        connection = patch.object(socket, "create_connection", side_effect=AssertionError("unexpected socket"))
        self.connect = connection.start()
        self.addCleanup(connection.stop)
        self.assertEqual(Path(self.storage.name).drive.upper(), "D:")

    def make_ui(self, version="millennium", *, width=390):
        store = app.LocalStore()
        store.settings.update(
            ui_version=version, navigation_style="orb", dark=False,
            server_url="http://127.0.0.1:1", accent=app.ACCENT_CHOICES["紫罗兰"],
            phone="13800000000", nickname="本地用户", avatar="", uid="local-uid")
        scope = hashlib.sha256(b"http://127.0.0.1:1\n13800000000").hexdigest()
        global_photo = store.save_wallpaper(scope, b"\xff\xd8\xffglobal-test-photo")
        friend_photo = store.save_wallpaper(scope, b"\xff\xd8\xfffriend-test-photo")
        store.settings["wallpapers"] = {
            scope: {"app": {"path": global_photo, "enabled": True},
                    "friends": {"13900000000": {"path": friend_photo, "enabled": True}}}}
        contacts = {
            "friends": [{"phone": "13900000000", "nickname": "本地朋友", "avatar": ""}],
            "groups": [{"id": "local-group", "name": "本地群", "members": []}],
        }
        store.write_cache(scope, "contacts", json.dumps(contacts, ensure_ascii=False), 1)
        store.set_favorite(scope, "local-favorite", {
            "id": "local-favorite", "kind": "history", "payload": {"query": "保留收藏"}})
        store.history = [{"id": "local-history", "query": "保留记录"}]
        store.save_history()
        store.save_settings()
        ui = app.MobileUI(FakePage(width))
        ui._mount_scene_host()
        ui.show_primary("chat", animate=False)
        self.addCleanup(ui.stop)
        return ui

    async def request_switch(self, ui, version):
        result = ui.change_ui_version(version)
        if inspect.isawaitable(result):
            await result

    async def run_switch(self, ui):
        await self.run_recorded_task(ui, "_switch_ui_version")

    async def run_recorded_task(self, ui, name):
        index = next((index for index, task in enumerate(ui.page.scheduled)
                      if task[0].__name__ == name), None)
        self.assertIsNotNone(index, f"expected staged UI task: {name}")
        handler, args, kwargs = ui.page.scheduled.pop(index)
        with patch.object(app.asyncio, "sleep", new=fast_sleep):
            await handler(*args, **kwargs)

    def switch(self, ui, version):
        async def execute():
            await self.request_switch(ui, version)
            await self.run_switch(ui)
        asyncio.run(execute())

    def assert_offline(self, ui):
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()
        forbidden = {"heartbeat_loop", "contacts_poll_loop"}
        self.assertFalse(any(task[0].__name__ in forbidden for task in ui.page.scheduled))

    def asset_path(self, src):
        candidate = Path(str(src))
        if candidate.is_file():
            return candidate.resolve()
        return (REPOSITORY / "assets" / candidate).resolve()

    def test_palette_and_fixed_wallpaper_are_local_and_distinct(self):
        original_app_version = app.APP_VERSION
        palettes = []
        for version in VERSIONS:
            ui = self.make_ui(version)
            palettes.append((ui.palette.bg, ui.palette.card, ui.palette.accent))
            self.assertEqual(ui.millennium_ui, version == "millennium")
            self.assertEqual(ui.modern_ui, version == "new")
            self.assert_offline(ui)
        self.assertEqual(len(set(palettes)), 3)
        ui = self.make_ui()
        fixed = self.asset_path(ui._wallpaper_path())
        self.assertTrue(fixed.is_file())
        self.assertTrue(fixed.is_relative_to(REPOSITORY / "assets"))
        self.assertGreater(fixed.stat().st_size, 0)
        self.assertEqual(ui._wallpaper_path(), ui._wallpaper_path("13900000000"))
        self.assertEqual(app.APP_VERSION, original_app_version)

    def test_replacement_background_is_cwd_independent_cover_with_bounded_decode(self):
        uri = "backgrounds/millennium-aero-ref-soft.png"
        expected = (REPOSITORY / "assets" / uri).resolve()
        self.assertTrue(expected.is_file())
        with expected.open("rb") as stream:
            header = stream.read(24)
        self.assertEqual(header[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", header[16:24])
        self.assertGreaterEqual(width, 1024)
        self.assertGreater(height, width)

        for viewport in ((320, 700), (430, 900), (844, 390)):
            with self.subTest(viewport=viewport):
                ui = self.make_ui(width=viewport[0])
                ui.page.height = viewport[1]
                previous_cwd = Path.cwd()
                try:
                    os.chdir(self.storage.name)
                    self.assertEqual(Path(ui._wallpaper_path()), expected)
                    self.assertEqual(ui._wallpaper_path(), ui._wallpaper_path("13900000000"))
                    for chat in (False, True):
                        art = ui._wallpaper_art(ui._wallpaper_path(), chat=chat)
                        image = next(control for control in walk(art) if isinstance(control, ft.Image))
                        self.assertEqual(image.src, uri)
                        self.assertEqual(self.asset_path(image.src), expected)
                        self.assertEqual(image.fit, ft.BoxFit.COVER)
                        self.assertEqual(image.cache_width, 1024)
                        self.assertLessEqual(image.cache_width, width)
                        self.assertTrue(image.gapless_playback)
                        self.assertTrue(image.exclude_from_semantics)
                finally:
                    os.chdir(previous_cwd)
                self.assert_offline(ui)

    def test_fixed_background_has_no_runtime_filter_or_motion_and_retains_photo_identity(self):
        ui = self.make_ui()
        veil_alphas = []
        for chat in (False, True):
            art = ui._wallpaper_art(ui._wallpaper_path(), chat=chat)
            controls = list(walk(art))
            image = next(control for control in controls if isinstance(control, ft.Image))
            metadata = {"photo_identity": "application-owned"}
            image.data = metadata
            src = image.src
            normalized = app.millennium_design.normalize_tree(ui, art)
            self.assertIs(normalized, art)
            self.assertEqual([id(control) for control in walk(normalized)], [id(control) for control in controls])
            self.assertEqual(image.src, src)
            self.assertIs(image.data, metadata)
            for control in controls:
                self.assertIsNone(getattr(control, "blur", None))
                self.assertIsNone(getattr(control, "gradient", None))
                for field in ("animate", "animate_opacity", "animate_offset", "animate_scale",
                              "animate_rotation", "animate_position", "animate_size"):
                    self.assertIsNone(getattr(control, field, None), field)
            veil = next(control for control in controls if isinstance(control, ft.Container)
                        and control.bgcolor and control.ignore_interactions)
            self.assertTrue(str(veil.bgcolor).startswith("#"))
            self.assertEqual(len(veil.bgcolor), 9)
            alpha = int(veil.bgcolor[1:3], 16)
            self.assertGreater(alpha, 0)
            self.assertLessEqual(alpha, 80, "the veil should retain the fixed photograph's scenery")
            self.assertTrue(all(int(veil.bgcolor[index:index + 2], 16) >= 220 for index in (3, 5, 7)))
            veil_alphas.append(alpha)
        self.assertGreaterEqual(veil_alphas[1], veil_alphas[0])
        self.assert_offline(ui)

    def test_refreshing_static_wallpaper_keeps_input_history_and_cached_content(self):
        ui = self.make_ui()
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "尚未提交的搜索"
        ui.search_draft = "原有搜索草稿"
        result = ft.Container(content=ft.Text("现有搜索结果"))
        ui.search_result_host.content = result
        ui.ai_context = [{"role": "user", "content": "现有上下文"}]
        ui.current_ai_record = {"id": "existing-ai", "query": "现有记录"}
        ui.active_chat = {"type": "friend", "id": "13900000000", "name": "本地朋友", "raw": {}}
        ui.build_chat_detail()
        ui.chat_input.value = "尚未发送的聊天"
        ui.pending_mentions = {"13900000000"}
        search_input, chat_input = ui.aurora_input, ui.chat_input
        before = copy.deepcopy((ui.store.settings, ui.store.history, ui.store.favorites,
                                ui.session, ui.search_draft, ui.ai_context, ui.current_ai_record,
                                ui.pending_mentions))
        cached_art = ui._global_wallpaper_layer.content
        cached_image = next(control for control in walk(cached_art) if isinstance(control, ft.Image))
        scheduled_count = len(ui.page.scheduled)
        for _ in range(3):
            ui._sync_global_wallpaper()
            self.assertIs(ui._global_wallpaper_layer.content, cached_art)
            self.assertIs(next(control for control in walk(cached_art) if isinstance(control, ft.Image)), cached_image)
        self.assertIs(ui.aurora_input, search_input)
        self.assertIs(ui.chat_input, chat_input)
        self.assertEqual(search_input.value, "尚未提交的搜索")
        self.assertEqual(chat_input.value, "尚未发送的聊天")
        self.assertIs(ui.search_result_host.content, result)
        self.assertEqual((ui.store.settings, ui.store.history, ui.store.favorites,
                          ui.session, ui.search_draft, ui.ai_context, ui.current_ai_record,
                          ui.pending_mentions), before)
        self.assertEqual(len(ui.page.scheduled), scheduled_count)
        self.assert_offline(ui)

    def test_mine_footer_is_inline_on_wallpaper_and_keeps_the_policy_action(self):
        ui = self.make_ui()
        before = copy.deepcopy((ui.store.settings, ui.session))
        view = ui.build_mine_page()
        listing = view.content.controls[1]
        version, policies, feedback = listing.controls[-3:]
        callback = policies.content.on_click
        app.millennium_design.decorate_primary_view(ui, view, "mine")
        app.millennium_design.normalize_tree(ui, view)
        self.assertIs(listing.controls[-3], version)
        self.assertIs(listing.controls[-2], policies)
        self.assertEqual(feedback.content.content.value, "意见与反馈")
        self.assertEqual(feedback.content.content.color, "#3478C8")
        self.assertEqual(feedback.content.on_click, ui.open_feedback_page)
        self.assertEqual(feedback.bgcolor, "#00000000")
        self.assertEqual(version.value, f"JIMI · {app.APP_VERSION}")
        self.assertEqual(version.size, 11)
        self.assertEqual(policies.content.content.value, "用户协议与隐私政策")
        self.assertEqual(policies.content.content.color, "#3478C8")
        self.assertEqual(policies.bgcolor, "#00000000")
        self.assertIsNone(policies.gradient)
        self.assertIsNone(policies.border)
        self.assertFalse(policies.shadow)
        self.assertEqual(policies.content.style.bgcolor, "#00000000")
        self.assertIs(policies.content.on_click, callback)
        self.assertEqual(callback, ui.open_policies_page)
        self.assertEqual((ui.store.settings, ui.session), before)
        self.assert_offline(ui)

    @staticmethod
    def card_surface(card):
        if isinstance(card.content, ft.GestureDetector):
            return card.content.content
        return card

    def assert_selector_surface(self, surface, selector):
        self.assertEqual(surface.bgcolor, selector.bgcolor)
        self.assertEqual(surface.border_radius, selector.border_radius)
        self.assertIsNone(surface.border)
        self.assertIsNone(surface.gradient)
        self.assertFalse(surface.shadow)

    def test_only_mine_list_cards_share_the_borderless_selector_surface(self):
        ui = self.make_ui()
        selector = ui._ui_version_selector().content.content
        view = ui.build_mine_page()
        listing = view.content.controls[1]
        cards = [card for card in listing.controls if isinstance(card, ft.Container)
                 and getattr(self.card_surface(card), "_millennium_role", None) == "card"]
        self.assertEqual(len(cards), 11)  # Profile, eight functions, edition switch, then Plus.
        self.assertIn("切换至 JIMI Oxygen", labels(self.card_surface(cards[-2])))
        self.assertIn(["JIMI", "Plus"], [labels(self.card_surface(card)) for card in cards])
        contents = [self.card_surface(card).content for card in cards]
        callbacks = [card.on_click for card in cards]
        heights = [self.card_surface(card).height for card in cards]
        header = view.content.controls[0]
        header_border = header.border
        unrelated = ui.card(ft.Text("其他内容框"))
        unrelated_border, unrelated_gradient = unrelated.border, unrelated.gradient
        app.millennium_design.decorate_primary_view(ui, view, "mine")
        app.millennium_design.normalize_tree(ui, view)
        for index, card in enumerate(cards):
            surface = self.card_surface(card)
            self.assert_selector_surface(surface, selector)
            self.assertIs(surface.content, contents[index])
            self.assertIs(card.on_click, callbacks[index])
            self.assertEqual(surface.height, heights[index])
        self.assertIs(header.border, header_border)
        self.assertIs(unrelated.border, unrelated_border)
        self.assertIs(unrelated.gradient, unrelated_gradient)
        self.assertIsNotNone(unrelated.border)
        self.assertIsNotNone(unrelated.gradient)
        self.assertEqual(unrelated.border_radius, 10)
        self.assert_offline(ui)

    def test_friend_and_group_list_cards_are_borderless_and_keep_chat_actions(self):
        ui = self.make_ui()
        selector = ui._ui_version_selector().content.content
        friend = {"phone": "13900000000", "nickname": "本地朋友", "last_msg": "上一条消息", "unread_count": 2}
        group = {"id": "local-group", "name": "本地群", "members": [ui.phone], "mention_count": 1}
        with patch.object(ui, "open_chat") as open_chat:
            for item, is_group in ((friend, False), (group, True)):
                with self.subTest(group=is_group):
                    card = ui.build_contact_card(item, is_group)
                    surface = self.card_surface(card)
                    self.assert_selector_surface(surface, selector)
                    app.millennium_design.normalize_tree(ui, card)
                    self.assert_selector_surface(surface, selector)
                    self.assertEqual(surface.height, 82)
                    self.assertIsInstance(card.content, ft.GestureDetector)
                    self.assertTrue(callable(card.content.on_tap))
                    self.assertIn("本地群" if is_group else "本地朋友", labels(card))
                    self.assertIn("@ 1" if is_group else "2", labels(card))
                    card.on_click(None)
                    open_chat.assert_called_with(item, is_group)
        self.assert_offline(ui)

    def test_selector_has_ordered_four_styles_and_real_handlers(self):
        for version in VERSIONS:
            with self.subTest(version=version):
                ui = self.make_ui(version)
                selector = ui._ui_version_selector()
                ui.page.add(selector)
                detector = next(control for control in walk(selector) if isinstance(control, ft.GestureDetector))
                self.assertEqual(labels(detector.content),
                                 ["界面风格", dict(zip(VERSIONS, ("经典", "简约", "千禧年")))[version]])
                detector.on_tap_down(SimpleNamespace(
                    control=detector, local_position=ft.Offset(12, 28), global_position=ft.Offset(32, 230)))
                detector.on_tap(SimpleNamespace(control=detector))
                picker = ui._active_ui_picker
                self.assertIsNotNone(picker)
                self.assertIn(picker.overlay, ui._scene_host.controls)
                choices = [next(label for label in labels(item)
                                if label in ("经典", "简约", "千禧年", "液态玻璃")) for item in picker.items]
                self.assertEqual(choices, ["经典", "简约", "千禧年", "液态玻璃"])
                self.assertEqual([item.data for item in picker.items], [*VERSIONS, "liquid"])
                self.assertFalse(any(isinstance(control, ft.Image) for control in walk(selector)))
                self.assertTrue(all(callable(getattr(item, "on_click", None)) for item in picker.items))
                self.assertTrue(picker.blur_layer.ignore_interactions)
                self.assertIsNotNone(picker.blur_layer.blur)
                target = VERSIONS[(VERSIONS.index(version) + 1) % len(VERSIONS)]
                item = picker.items[VERSIONS.index(target)]

                async def activate():
                    await self.run_recorded_task(ui, "_animate_open")
                    result = item.on_click(SimpleNamespace(control=item))
                    if inspect.isawaitable(result):
                        await result
                    await self.run_recorded_task(ui, "_finish_close")
                    await self.run_switch(ui)

                asyncio.run(activate())
                self.assertEqual(ui.ui_version, target)
                self.assertNotIn(picker.overlay, ui._scene_host.controls)
                self.assert_offline(ui)

    def test_repeated_switch_preserves_data_settings_and_appearance_depth(self):
        ui = self.make_ui("legacy")
        ui.open_appearance_page()
        ui.change_dark_mode(True)
        entry = ui._secondary_stack[-1]
        depth = len(ui._secondary_stack)
        initial_settings = copy.deepcopy(ui.store.settings)
        session = copy.deepcopy(ui.session)
        contacts = copy.deepcopy((ui.friends, ui.groups))
        history = copy.deepcopy(ui.store.history)
        favorites = copy.deepcopy(ui.store.favorites)
        cache = ui.store.read_cache(ui._cache_scope(), "contacts")
        paths = (ui._wallpaper_path(), ui._wallpaper_path("13900000000"))
        image_bytes = [Path(path).read_bytes() for path in paths]
        for version in ("millennium", "new", "legacy", "millennium", "legacy"):
            with self.subTest(version=version):
                self.switch(ui, version)
                self.assertEqual(ui.ui_version, version)
                self.assertTrue(ui.dark, "the saved dark preference must survive fixed millennium presentation")
                self.assertEqual(ui.store.settings, {**initial_settings, "ui_version": version})
                self.assertEqual(app.LocalStore().settings, ui.store.settings)
                self.assertEqual(ui.session, session)
                self.assertEqual((ui.friends, ui.groups), contacts)
                self.assertEqual(ui.store.history, history)
                self.assertEqual(ui.store.favorites, favorites)
                self.assertEqual(ui.store.read_cache(ui._cache_scope(), "contacts"), cache)
                self.assertEqual([Path(path).read_bytes() for path in paths], image_bytes)
                self.assertEqual(len(ui._secondary_stack), depth)
                self.assertIs(ui._secondary_stack[-1], entry)
                self.assertEqual(entry["kind"], "appearance")
                self.assertFalse(ui._ui_switch_pending)
                reloaded = app.MobileUI(FakePage())
                self.addCleanup(reloaded.stop)
                self.assertEqual(reloaded.ui_version, version)
                self.assertEqual(reloaded.session, session)
        self.assertEqual(ui._wallpaper_path(), paths[0])
        self.assertEqual(ui._wallpaper_path("13900000000"), paths[1])
        self.assert_offline(ui)

    def test_loading_is_visible_before_rebuild_and_removed_afterwards(self):
        ui = self.make_ui("legacy")
        ui.open_appearance_page()
        before = {id(control) for control in ui._scene_host.controls}
        observations = []
        original_update = ui.page.update
        original_refresh = ui.refresh_appearance_in_place

        def stage_roots():
            return [control for control in ui._scene_host.controls if id(control) not in before]

        def observe_update(*controls):
            observations.append((ui.ui_version, bool(stage_roots())))
            return original_update(*controls)

        def observe_refresh():
            roots = stage_roots()
            self.assertTrue(roots, "the loading stage must cover the old tree before rebuilding")
            self.assertTrue(ui._ui_switch_pending)
            for root in roots:
                self.assertNotEqual(root.visible, False)
                self.assertFalse(labels(root), "loading animation must contain no loading text")
            original_refresh()

        with patch.object(ui.page, "update", side_effect=observe_update), \
                patch.object(ui, "refresh_appearance_in_place", side_effect=observe_refresh):
            self.switch(ui, "millennium")
        self.assertIn(("legacy", True), observations)
        self.assertFalse(stage_roots())
        self.assertFalse(ui._ui_switch_pending)
        self.assert_offline(ui)

    def test_concurrent_selection_only_schedules_one_switch(self):
        ui = self.make_ui("legacy")
        ui.open_appearance_page()

        async def execute():
            await asyncio.gather(self.request_switch(ui, "millennium"), self.request_switch(ui, "new"))
            jobs = [task for task in ui.page.scheduled if task[0].__name__ == "_switch_ui_version"]
            self.assertEqual(len(jobs), 1)
            self.assertTrue(ui._ui_switch_pending)
            await self.run_switch(ui)
        asyncio.run(execute())
        self.assertEqual(ui.ui_version, "millennium")
        self.assertFalse(ui._ui_switch_pending)
        self.assert_offline(ui)

    def test_nonappearance_secondary_rejects_style_switch(self):
        ui = self.make_ui("legacy")
        ui.show_secondary(ft.Container(content=ft.Text("保留当前页面")), kind="account", animate=False)
        entry = ui._secondary_stack[-1]
        body = entry["body"].content
        initial = copy.deepcopy(ui.store.settings)
        asyncio.run(self.request_switch(ui, "millennium"))
        self.assertFalse(any(task[0].__name__ == "_switch_ui_version" for task in ui.page.scheduled))
        self.assertEqual(ui.ui_version, "legacy")
        self.assertEqual(ui.store.settings, initial)
        self.assertIs(ui._secondary_stack[-1], entry)
        self.assertIs(entry["body"].content, body)
        self.assert_offline(ui)

    def test_switch_without_secondary_preserves_primary_and_does_not_open_appearance(self):
        ui = self.make_ui("legacy")
        ui.show_primary("mine", animate=False)
        self.switch(ui, "millennium")
        self.assertEqual(ui.active_tab, "mine")
        self.assertFalse(ui._secondary_stack)
        self.assertEqual(ui.ui_version, "millennium")
        self.assertFalse(ui._ui_switch_pending)
        self.assert_offline(ui)

    def test_persistence_failure_restores_selection_and_releases_loading(self):
        ui = self.make_ui("legacy")
        ui.open_appearance_page()
        initial = copy.deepcopy(ui.store.settings)
        entry = ui._secondary_stack[-1]
        before_roots = list(ui._scene_host.controls)
        with patch.object(ui.store, "save_settings", side_effect=OSError("isolated storage failure")):
            self.switch(ui, "millennium")
        self.assertEqual(ui.ui_version, "legacy")
        self.assertEqual(ui.store.settings, initial)
        self.assertEqual(app.LocalStore().settings, initial)
        self.assertIs(ui._secondary_stack[-1], entry)
        self.assertEqual(ui._scene_host.controls, before_roots)
        self.assertFalse(ui._ui_switch_pending)
        self.assertIsNone(ui._ui_switch_stage)
        self.assert_offline(ui)

    def test_stop_during_loading_cancels_commit_and_cleans_stage(self):
        ui = self.make_ui("legacy")
        ui.open_appearance_page()
        initial = copy.deepcopy(ui.store.settings)
        entry = ui._secondary_stack[-1]
        before_roots = list(ui._scene_host.controls)
        sleeps = []

        async def stop_on_first_sleep(delay):
            sleeps.append(delay)
            if len(sleeps) == 1:
                self.assertIsNotNone(ui._ui_switch_stage)
                self.assertIn(ui._ui_switch_stage, ui._scene_host.controls)
                self.assertEqual(ui.ui_version, "legacy")
                ui.stop()
            await REAL_SLEEP(0)

        async def execute():
            await self.request_switch(ui, "millennium")
            index = next(index for index, task in enumerate(ui.page.scheduled)
                         if task[0].__name__ == "_switch_ui_version")
            handler, args, kwargs = ui.page.scheduled.pop(index)
            with patch.object(app.asyncio, "sleep", new=stop_on_first_sleep):
                await handler(*args, **kwargs)

        asyncio.run(execute())
        self.assertTrue(sleeps)
        self.assertEqual(ui.ui_version, "legacy")
        self.assertEqual(ui.store.settings, initial)
        self.assertEqual(app.LocalStore().settings, initial)
        self.assertIs(ui._secondary_stack[-1], entry)
        self.assertEqual(ui._scene_host.controls, before_roots)
        self.assertFalse(ui._ui_switch_pending)
        self.assertIsNone(ui._ui_switch_stage)
        self.assert_offline(ui)

    def test_fixed_background_locks_global_friend_and_group_without_mutation(self):
        ui = self.make_ui()
        wallpapers = copy.deepcopy(ui.store.settings["wallpapers"])
        with patch.object(ui.store, "save_settings", wraps=ui.store.save_settings) as save:
            for friend in (None, "13900000000"):
                ui._set_wallpaper(friend, {"path": "should-not-be-written", "enabled": False})
            save.assert_not_called()
        self.assertEqual(ui.store.settings["wallpapers"], wallpapers)
        for friend in (None, "13900000000"):
            card = ui.wallpaper_settings_card(friend)
            self.assertFalse(any(isinstance(control, (ft.Switch, ft.FilePicker)) for control in walk(card)))
            self.assertFalse(any(callable(getattr(control, "on_click", None)) for control in walk(card)))
        for kind, identity in (("friend", "13900000000"), ("group", "local-group")):
            ui.active_chat = {"type": kind, "id": identity, "name": "本地会话", "raw": {}}
            ui.build_chat_detail()
            images = [control.src for control in walk(ui._chat_wallpaper_layer) if isinstance(control, ft.Image)]
            self.assertIn(self.asset_path(ui._wallpaper_path()), [self.asset_path(src) for src in images])
        self.assert_offline(ui)

    def test_picker_opened_in_old_style_cannot_save_after_switch(self):
        ui = self.make_ui("legacy")
        ui.open_appearance_page()
        card = ui.wallpaper_settings_card()
        ui.page.add(card)
        choose = next(control for control in walk(card)
                      if isinstance(control, ft.TextButton) and callable(control.on_click))
        initial = copy.deepcopy(ui.store.settings["wallpapers"])

        async def execute():
            opened, release = asyncio.Event(), asyncio.Event()

            async def picker(*args, **kwargs):
                opened.set()
                await release.wait()
                return [SimpleNamespace(bytes=b"\xff\xd8\xfflate-picker", path=None, name="late.jpg")]

            with patch.object(ft.FilePicker, "pick_files", new=picker), \
                    patch.object(ui.store, "save_wallpaper", wraps=ui.store.save_wallpaper) as save:
                pick_task = asyncio.create_task(choose.on_click(SimpleNamespace(control=choose)))
                await asyncio.wait_for(opened.wait(), timeout=2)
                await self.request_switch(ui, "millennium")
                await self.run_switch(ui)
                release.set()
                await pick_task
                save.assert_not_called()
        asyncio.run(execute())
        self.assertEqual(ui.store.settings["wallpapers"], initial)
        self.assert_offline(ui)

    def test_picker_style_change_at_read_or_save_boundary_cannot_commit_background(self):
        for phase in ("read", "save"):
            with self.subTest(phase=phase):
                ui = self.make_ui("legacy")
                ui.open_appearance_page()
                card = ui.wallpaper_settings_card("13900000000")
                ui.page.add(card)
                choose = next(control for control in walk(card)
                              if isinstance(control, ft.TextButton) and callable(control.on_click))
                initial = copy.deepcopy(ui.store.settings["wallpapers"])
                source = ui._wallpaper_spec("13900000000")["path"]

                async def execute():
                    boundary, release = asyncio.Event(), asyncio.Event()

                    async def picker(*args, **kwargs):
                        return [SimpleNamespace(bytes=None, path=source, name="boundary.jpg")]

                    async def to_thread(func, *args, **kwargs):
                        targeted = ((phase == "read" and getattr(func, "__name__", "") == "read_bytes")
                                    or (phase == "save" and func == ui.store.save_wallpaper))
                        if targeted:
                            boundary.set()
                            await release.wait()
                            return Path(source).read_bytes() if phase == "read" else source
                        return func(*args, **kwargs)

                    with patch.object(ft.FilePicker, "pick_files", new=picker), \
                            patch.object(app.asyncio, "to_thread", new=to_thread), \
                            patch.object(ui, "_set_wallpaper", wraps=ui._set_wallpaper) as commit:
                        pick_task = asyncio.create_task(choose.on_click(SimpleNamespace(control=choose)))
                        await asyncio.wait_for(boundary.wait(), timeout=2)
                        await self.request_switch(ui, "millennium")
                        await self.run_switch(ui)
                        release.set()
                        await pick_task
                        commit.assert_not_called()
                asyncio.run(execute())
                self.assertEqual(ui.store.settings["wallpapers"], initial)
                self.assert_offline(ui)

    def test_search_draft_context_and_result_survive_style_rebuild(self):
        ui = self.make_ui("legacy")
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "尚未提交的草稿"
        ui.ai_context = [{"role": "user", "content": "保留上下文"}]
        ui.current_ai_record = {"id": "local-ai", "query": "保留当前记录"}
        context, record = copy.deepcopy(ui.ai_context), copy.deepcopy(ui.current_ai_record)
        result = ft.Container(content=ft.Text("保留当前搜索结果"))
        ui.search_result_host.content = result
        ui.open_appearance_page()
        self.switch(ui, "millennium")
        self.assertEqual(ui.active_tab, "search")
        self.assertEqual(ui.search_draft, "尚未提交的草稿")
        self.assertEqual(ui.aurora_input.value, "尚未提交的草稿")
        self.assertEqual(ui.ai_context, context)
        self.assertEqual(ui.current_ai_record, record)
        self.assertIs(ui.search_result_host.content, result)
        self.assert_offline(ui)

    def test_real_back_and_resize_close_menu_without_popping_appearance(self):
        ui = self.make_ui()
        ui.open_appearance_page()
        entry = ui._secondary_stack[-1]

        def open_picker():
            selector = next(control for control in walk(entry["body"])
                            if getattr(control, "data", None) == "ui-version-selector")
            selector.content.on_tap(None)
            return ui._active_ui_picker

        picker = open_picker()
        ui.go_back()
        self.assertTrue(picker.closing)
        self.assertFalse(ui._secondary_closing)
        self.assertIs(ui._secondary_stack[-1], entry)
        asyncio.run(self.run_recorded_task(ui, "_finish_close"))
        self.assertIsNone(ui._active_ui_picker)

        picker = open_picker()
        ui._handle_page_resize(SimpleNamespace(height=700))
        self.assertTrue(picker.closing)
        asyncio.run(self.run_recorded_task(ui, "_finish_close"))
        self.assertIs(ui._secondary_stack[-1], entry)
        self.assert_offline(ui)

    def test_real_stop_clears_picker_without_updating_disconnected_page(self):
        ui = self.make_ui()
        ui.open_appearance_page()
        selector = next(control for control in walk(ui._secondary_stack[-1]["body"])
                        if getattr(control, "data", None) == "ui-version-selector")
        selector.content.on_tap(None)
        picker = ui._active_ui_picker
        with patch.object(ui.page, "update", side_effect=AssertionError("disconnected transport")):
            ui.stop()
        self.assertTrue(ui._stopped)
        self.assertFalse(picker.is_open)
        self.assertNotIn(picker.overlay, ui._scene_host.controls)
        self.assertIsNone(ui._active_ui_picker)
        self.assert_offline(ui)

    def test_pages_dialogs_messages_and_buttons_keep_functional_content(self):
        for width in (320, 430):
            ui = self.make_ui(width=width)
            for tab in ("chat", "search", "mine"):
                view = ui._primary_view(tab)
                self.assertTrue(labels(view))
            invoked = []

            def action(event):
                invoked.append(event)

            header = ui.page_header("本地详情", back=action)
            arrows = [control for control in walk(header)
                      if isinstance(control, ft.Icon) and control.icon == ft.Icons.ARROW_BACK_ROUNDED]
            self.assertEqual(len(arrows), 1)
            app.millennium_design.normalize_tree(ui, header)
            self.assertTrue(any(control is arrows[0] for control in walk(header)))

            enabled = ui.primary_button("有效操作", action)
            disabled = ui.primary_button("停用操作", action, disabled=True)
            ui.page.add(enabled, disabled)
            trigger = next(control.on_tap for control in walk(enabled)
                           if callable(getattr(control, "on_tap", None)))
            asyncio.run(trigger(SimpleNamespace(control=enabled)))
            self.assertEqual(len(invoked), 1)
            self.assertFalse(any(callable(getattr(control, "on_click", None)) or
                                 callable(getattr(control, "on_tap", None)) for control in walk(disabled)))
            native_disabled = ft.TextButton("原生停用操作", on_click=action, disabled=True)
            dialog = ui.show_dialog("本地确认", ft.Text("保留正文"), [native_disabled])
            self.assertTrue(native_disabled.disabled)
            self.assertIs(native_disabled.on_click, action)
            self.assertIn("保留正文", labels(dialog))
            ui.active_chat = {"type": "friend", "id": "13900000000", "name": "本地朋友", "raw": {}}
            ui.build_chat_detail()
            ui.chat_messages = [
                {"id": "incoming", "sender": "13900000000", "type": "text", "msg": "保留收到消息"},
                {"id": "outgoing", "sender": ui.phone, "type": "text", "msg": "保留发送消息"},
            ]
            snapshot = copy.deepcopy(ui.chat_messages)
            ui.page.add(ui.chat_list)
            ui.render_chat_messages()
            first = list(ui.chat_list.controls)
            self.assertIn("保留收到消息", labels(ui.chat_list))
            self.assertIn("保留发送消息", labels(ui.chat_list))
            ui.render_chat_messages()
            self.assertTrue(all(before is after for before, after in zip(first, ui.chat_list.controls)))
            ui.ui_version = "legacy"
            ui.palette = ui._make_palette()
            ui.render_chat_messages()
            self.assertTrue(all(before is not after for before, after in zip(first, ui.chat_list.controls)))
            self.assertEqual(ui.chat_messages, snapshot)
            self.assert_offline(ui)


if __name__ == "__main__":
    unittest.main(verbosity=2)
