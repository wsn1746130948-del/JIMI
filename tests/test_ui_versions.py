# 测试阅读说明：本文件覆盖“多主题选择持久化及真实页面构造”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline regression tests for both Android presentation versions.

Run with Python 3.12 and the existing Flet dependency::

    python -m unittest discover -s tests -p test_ui_versions.py -v

The real controller, storage, page builders and event handlers are exercised.
Only the Flet client transport is replaced: no PageAPI, heartbeat thread,
server, account or AI request is started. All persisted data is temporary.
"""

from __future__ import annotations

import asyncio
import copy
import gc
import hashlib
import inspect
import json
import socket
import sys
import tempfile
import unittest
import weakref
from concurrent.futures import Future
from dataclasses import fields, is_dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))

import flet as ft
import jimitalk_phone as app


def children(control):
    """Follow presentation fields, excluding event handlers and business data."""
    if not is_dataclass(control):
        return
    for item in fields(control):
        if not item.init or item.name.startswith(("_", "on_")) or item.name in {"data", "key", "ref"}:
            continue
        value = getattr(control, item.name, None)
        if isinstance(value, ft.BaseControl):
            yield value
        elif isinstance(value, (list, tuple)):
            yield from (child for child in value if isinstance(child, ft.BaseControl))


def walk(root):
    seen = set()
    pending = [root]
    while pending:
        control = pending.pop()
        if id(control) in seen:
            continue
        seen.add(id(control))
        yield control
        pending.extend(reversed(list(children(control))))


def labels(root):
    return [control.value for control in walk(root) if isinstance(control, ft.Text)]


def contrast(first, second):
    def luminance(color):
        channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
                  for value in channels]
        return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


class OfflineSession:
    """Transport recorder, deliberately without a connection/event-loop service."""

    def __init__(self):
        self.invocations = []

    async def invoke_method(self, control_id, method, arguments=None, timeout=None):
        self.invocations.append((control_id, method, arguments))
        return None


class FakePage(ft.Page):
    """A local control tree with the native Flet parent/focus contract.

    Constructing Page with this inert session does not create PageAPI or a client.
    run_task records the real callable instead of executing producer/network loops.
    """

    def __init__(self, width=390):
        self.offline_session = OfflineSession()
        super().__init__(self.offline_session, platform=ft.PagePlatform.ANDROID,
                         width=width, height=844)
        self.scheduled = []
        self.update_count = 0
        self._test_control_serial = 100

    def attach(self, root, parent=None):
        seen = set()

        def bind(control, owner):
            if id(control) in seen:
                return
            seen.add(id(control))
            if control is not self:
                control._parent = weakref.ref(owner)
                if not getattr(control, "_test_attached", False):
                    self._test_control_serial += 1
                    control._i = self._test_control_serial
                    control._test_attached = True
            for child in children(control):
                bind(child, control)

        bind(root, parent or self)

    def update(self, *controls):
        self.update_count += 1
        self.attach(self)
        # Flet keeps dialog/overlay registries in private fields; the local
        # transport must mount them too so real show_dialog/pop_dialog work.
        self.attach(self._dialogs)
        self.attach(self._overlay)

    def run_task(self, handler, *args, **kwargs):
        if not inspect.iscoroutinefunction(handler):
            raise TypeError("Flet run_task requires a coroutine function")
        self.scheduled.append((handler, args, kwargs))
        future = Future()
        future.set_result(None)
        return future


class UIVersionTests(unittest.TestCase):
    @staticmethod
    def switch_style(ui, version):
        ui.change_ui_version(version)
        if ui._ui_switch_pending:
            index = next(index for index, task in enumerate(ui.page.scheduled)
                         if task[0].__name__ == "_switch_ui_version")
            handler, args, kwargs = ui.page.scheduled.pop(index)
            asyncio.run(handler(*args, **kwargs))
    def setUp(self):
        self.tasktemp = tempfile.TemporaryDirectory(prefix="jimi-ui-versions-")
        self.addCleanup(self.tasktemp.cleanup)
        self.environment = patch.dict("os.environ", {
            "FLET_APP_STORAGE_DATA": self.tasktemp.name,
            "JIMITALK_SERVER_URL": "http://127.0.0.1:1",
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        urlopen_guard = patch("urllib.request.urlopen", side_effect=AssertionError("UI test attempted network IO"))
        self.urlopen = urlopen_guard.start()
        self.addCleanup(urlopen_guard.stop)
        connect_guard = patch.object(socket, "create_connection", side_effect=AssertionError("UI test attempted a socket"))
        self.connect = connect_guard.start()
        self.addCleanup(connect_guard.stop)

    def make_ui(self, version="new", *, navigation="dock", width=390, seeded=False):
        store = app.LocalStore()
        store.settings.update(ui_version=version, navigation_style=navigation,
                              server_url="http://127.0.0.1:1", accent=app.ACCENT_CHOICES["紫罗兰"])
        if seeded:
            store.settings.update(phone="13800000000", nickname="隔离用户", avatar="", uid="local-uid")
            scope = hashlib.sha256(b"http://127.0.0.1:1\n13800000000").hexdigest()
            wallpaper = store.save_wallpaper(scope, b"\xff\xd8\xffoffline-test-image")
            store.settings["wallpapers"] = {
                scope: {"app": {"path": wallpaper, "enabled": True},
                        "friends": {"13900000000": {"path": wallpaper, "enabled": True}}}}
            store.write_cache(scope, "contacts", json.dumps({
                "friends": [{"phone": "13900000000", "nickname": "本地朋友", "avatar": ""}],
                "groups": [{"id": "local-group", "name": "本地群", "members": []}],
            }, ensure_ascii=False), 1)
            store.set_favorite(scope, "local-favorite", {
                "id": "local-favorite", "kind": "history", "payload": {"query": "保留收藏"}})
            store.history = [{"id": "local-history", "query": "保留搜索记录"}]
            store.save_history()
        store.save_settings()
        page = FakePage(width)
        ui = app.MobileUI(page)
        ui._mount_scene_host()
        ui.show_primary("chat", animate=False)
        self.addCleanup(ui.stop)
        return ui

    def assert_offline(self, page):
        self.assertFalse(any(task[0].__name__ in {"heartbeat_loop", "contacts_poll_loop"}
                             for task in page.scheduled))
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_legacy_palette_keeps_original_colors(self):
        expected = {
            False: {"bg": "#F1F4F8", "card": "#FCFDFE", "input": "#F7F9FC",
                    "text": "#111827", "subtext": "#667085", "border": "#C5D0DF",
                    "pressed": "#EDF1F7", "active": "#E7EEFD"},
            True: {"bg": "#0E1116", "card": "#181C23", "input": "#20252E",
                   "text": "#F5F7FA", "subtext": "#AAB2C0", "border": "#2A303A",
                   "pressed": "#242A34", "active": "#152B54"},
        }
        for dark in (False, True):
            with self.subTest(dark=dark):
                palette = app.ThemePalette(dark, "#2563EB", modern=False)
                self.assertEqual({key: getattr(palette, key) for key in expected[dark]}, expected[dark])
                self.assertEqual(palette.accent, "#2563EB")
                self.assertEqual(palette.danger, "#EF4444")
                self.assertEqual(palette.success, "#22C55E")
        for accent in app.ACCENT_CHOICES.values():
            self.assertEqual(app.ThemePalette(False, accent, modern=False).accent, accent)

    def test_modern_palette_is_neutral_and_accent_text_has_contrast(self):
        for dark in (False, True):
            with self.subTest(dark=dark):
                palette = app.ThemePalette(dark, "#7C3AED", modern=True)
                for name in ("bg", "card", "input", "text", "subtext", "border", "pressed",
                             "active", "accent", "danger", "success", "on_accent"):
                    color = getattr(palette, name)
                    channels = [int(color[index:index + 2], 16) for index in (1, 3, 5)]
                    self.assertLessEqual(max(channels) - min(channels), 12, (name, color))
                    self.assertGreaterEqual(channels[0], channels[1], (name, color))
                    self.assertGreaterEqual(channels[1], channels[2], (name, color))
                self.assertGreaterEqual(contrast(palette.accent, palette.on_accent), 4.5)

    def test_modern_material_scheme_is_neutral_and_legacy_theme_stays_independent(self):
        ui = self.make_ui("legacy", seeded=True)
        original_seed = ui.page.theme.color_scheme_seed
        original_font = ui.page.theme.font_family
        self.assertIsNone(ui.page.theme.color_scheme)
        self.assertEqual(original_seed, app.ACCENT_CHOICES["紫罗兰"])
        ui.open_appearance_page()
        self.switch_style(ui, "new")
        for dark in (False, True):
            ui.change_dark_mode(dark)
            scheme = ui.page.theme.color_scheme
            self.assertIsNotNone(scheme)
            self.assertIs(ui.page.dark_theme, ui.page.theme)
            self.assertEqual(ui.page.theme.font_family, "Geist")
            self.assertEqual(scheme.primary, ui.palette.accent)
            self.assertEqual(scheme.on_primary, ui.palette.on_accent)
            self.assertEqual(scheme.surface, ui.palette.card)
            self.assertEqual(scheme.on_surface, ui.palette.text)
            self.assertEqual(scheme.surface_tint, "#00000000")
            for item in fields(scheme):
                color = getattr(scheme, item.name)
                self.assertIsNotNone(color, item.name)
                raw = color.lstrip("#")[-6:]
                channels = [int(raw[index:index + 2], 16) for index in (0, 2, 4)]
                self.assertLessEqual(max(channels) - min(channels), 12, (item.name, color))
            self.assertGreaterEqual(contrast(scheme.primary, scheme.on_primary), 4.5)
        self.switch_style(ui, "legacy")
        self.assertIsNone(ui.page.theme.color_scheme)
        self.assertEqual(ui.page.theme.color_scheme_seed, original_seed)
        self.assertEqual(ui.page.theme.font_family, original_font)
        self.assertEqual(ui.palette.accent, original_seed)
        self.assertEqual(ui.store.settings["accent"], original_seed)
        self.assert_offline(ui.page)

    def test_version_switch_persists_without_clearing_user_data_or_orb_preference(self):
        ui = self.make_ui("legacy", navigation="orb", seeded=True)
        ui.open_appearance_page()
        before_settings = copy.deepcopy(ui.store.settings)
        before_session = copy.deepcopy(ui.session)
        before_contacts = (copy.deepcopy(ui.friends), copy.deepcopy(ui.groups))
        before_favorites = copy.deepcopy(ui.store.favorites)
        before_history = copy.deepcopy(ui.store.history)
        before_cache = ui.store.read_cache(ui._cache_scope(), "contacts")
        wallpaper = Path(ui._wallpaper_path())
        before_wallpaper_bytes = wallpaper.read_bytes()
        self.assertEqual(ui.effective_navigation_style, "orb")
        appearance_entry = ui._secondary_stack[-1]

        for version, effective in (("new", "dock"), ("legacy", "orb"), ("new", "dock")):
            with self.subTest(version=version):
                self.switch_style(ui, version)
                self.assertEqual(ui.ui_version, version)
                self.assertEqual(app.LocalStore().settings["ui_version"], version)
                self.assertEqual(ui.navigation_style, "orb")
                self.assertEqual(ui.effective_navigation_style, effective)
                self.assertEqual(ui.session, before_session)
                self.assertEqual((ui.friends, ui.groups), before_contacts)
                self.assertEqual(ui.store.favorites, before_favorites)
                self.assertEqual(ui.store.history, before_history)
                self.assertEqual(ui.store.read_cache(ui._cache_scope(), "contacts"), before_cache)
                self.assertEqual(ui.store.settings, {**before_settings, "ui_version": version})
                self.assertEqual(wallpaper.read_bytes(), before_wallpaper_bytes)
                self.assertIs(ui._secondary_stack[-1], appearance_entry)
                reloaded = app.MobileUI(FakePage())
                self.addCleanup(reloaded.stop)
                self.assertEqual(reloaded.ui_version, version)
                self.assertEqual(reloaded.effective_navigation_style, effective)
                self.assertEqual(reloaded.session, before_session)
        self.assert_offline(ui.page)

    def test_version_selector_has_ordered_popup_and_works_in_both_versions(self):
        for version in ("new", "legacy"):
            with self.subTest(version=version):
                ui = self.make_ui(version)
                selector = ui._ui_version_selector()
                ui.page.add(selector)
                detector = next(control for control in walk(selector) if isinstance(control, ft.GestureDetector))
                self.assertFalse(any(isinstance(control, ft.Image) for control in walk(selector)))
                for target in ("legacy", "new", "millennium"):
                    selector = ui._ui_version_selector()
                    ui.page.add(selector)
                    detector = next(control for control in walk(selector) if isinstance(control, ft.GestureDetector))
                    detector.on_tap(None)
                    menu = ui._active_ui_picker
                    self.assertEqual([labels(item)[0] for item in menu.items], ["经典", "简约", "千禧年", "液态玻璃"])
                    self.assertEqual(len(menu.items), 4)
                    index = next(index for index, task in enumerate(ui.page.scheduled)
                                 if task[0].__name__ == "_animate_open")
                    handler, args, kwargs = ui.page.scheduled.pop(index)
                    asyncio.run(handler(*args, **kwargs))
                    control = next(item for item in menu.items if item.data == target)
                    self.assertTrue(callable(control.on_click))
                    result = control.on_click(SimpleNamespace(control=control))
                    if inspect.isawaitable(result):
                        asyncio.run(result)
                    index = next(index for index, task in enumerate(ui.page.scheduled)
                                 if task[0].__name__ == "_finish_close")
                    handler, args, kwargs = ui.page.scheduled.pop(index)
                    asyncio.run(handler(*args, **kwargs))
                    if ui._ui_switch_pending:
                        index = next(index for index, task in enumerate(ui.page.scheduled)
                                     if task[0].__name__ == "_switch_ui_version")
                        handler, args, kwargs = ui.page.scheduled.pop(index)
                        asyncio.run(handler(*args, **kwargs))
                    self.assertEqual(ui.ui_version, target)
                    self.assertEqual(app.LocalStore().settings["ui_version"], target)
                self.assert_offline(ui.page)

    def test_modern_search_has_no_gradients_or_shadows(self):
        for dark in (False, True):
            with self.subTest(dark=dark):
                ui = self.make_ui("new")
                ui.dark = dark
                ui.palette = ui._make_palette()
                root = ui._primary_view("search")
                for control in walk(root):
                    if isinstance(control, ft.Container):
                        self.assertIsNone(control.gradient)
                        self.assertFalse(control.shadow)
                self.assertIsNotNone(ui.search_focus_sink)
                self.assertIn(ui.search_focus_sink, list(walk(root)))
                self.assert_offline(ui.page)

    def test_search_callbacks_submit_focus_and_dismiss_are_real(self):
        for version in ("new", "legacy"):
            with self.subTest(version=version):
                ui = self.make_ui(version)
                root = ui._primary_view("search")
                ui.page.add(root)
                field = ui.aurora_input
                self.assertTrue(field.always_call_on_tap)
                self.assertIs(field.on_click.__self__, ui)
                self.assertEqual(field.on_click.__func__, app.MobileUI.activate_search_input)
                self.assertEqual(field.on_focus.__func__, app.MobileUI.activate_search_input)
                self.assertEqual(field.on_tap_outside.__func__, app.MobileUI.dismiss_search_input)
                field.value = "真实输入草稿"
                asyncio.run(field.on_tap_outside(SimpleNamespace(control=field)))
                self.assertFalse(field.show_cursor)
                self.assertEqual(ui.search_draft, "真实输入草稿")
                self.assertIn((ui.search_focus_sink._i, "focus", None), ui.page.offline_session.invocations)
                field.on_focus(SimpleNamespace(control=field))
                self.assertTrue(field.show_cursor)
                self.assertTrue(ui.aurora_active)
                field.on_blur(SimpleNamespace(control=field))
                self.assertFalse(ui.aurora_active)
                field.on_submit(SimpleNamespace(control=field))
                self.assertEqual(ui.page.scheduled[-1][0], ui.perform_normal_search)

                for text, expected_handler in (("搜索", ui.perform_normal_search), ("基米思考", ui.perform_ai_search)):
                    buttons = [control for control in walk(root) if isinstance(control, ft.Container)
                               and callable(control.on_click) and labels(control) == [text]]
                    self.assertEqual(len(buttons), 1, (version, text))
                    before = len(ui.page.scheduled)
                    gesture = buttons[0].content
                    self.assertIsInstance(gesture, ft.GestureDetector)
                    result = gesture.on_tap(SimpleNamespace(control=gesture))
                    if inspect.isawaitable(result):
                        asyncio.run(result)
                    self.assertEqual(len(ui.page.scheduled), before + 1)
                    self.assertEqual(ui.page.scheduled[-1][0], expected_handler)
                self.assert_offline(ui.page)

    def test_appearance_dark_switch_refreshes_and_persists_both_versions(self):
        for version in ("new", "legacy"):
            with self.subTest(version=version):
                ui = self.make_ui(version, seeded=True)
                ui.open_appearance_page()
                entry = ui._secondary_stack[-1]
                before_session = copy.deepcopy(ui.session)
                before_contacts = (copy.deepcopy(ui.friends), copy.deepcopy(ui.groups))
                before_favorites = copy.deepcopy(ui.store.favorites)
                before_wallpapers = copy.deepcopy(ui.store.settings["wallpapers"])
                saved_accent = ui.store.settings["accent"]
                for dark in (True, False):
                    view = entry["body"].content
                    dark_switch = next(control for control in walk(view) if isinstance(control, ft.Switch))
                    dark_switch.value = dark
                    dark_switch.on_change(SimpleNamespace(control=dark_switch))
                    self.assertEqual(ui.dark, dark)
                    self.assertEqual(ui.palette.dark, dark)
                    self.assertEqual(app.LocalStore().settings["dark"], dark)
                    self.assertEqual(ui.page.theme_mode, ft.ThemeMode.DARK if dark else ft.ThemeMode.LIGHT)
                    self.assertIs(ui._secondary_stack[-1], entry)
                    self.assertEqual(ui.session, before_session)
                    self.assertEqual((ui.friends, ui.groups), before_contacts)
                    self.assertEqual(ui.store.favorites, before_favorites)
                    self.assertEqual(ui.store.settings["wallpapers"], before_wallpapers)
                    self.assertEqual(ui.store.settings["accent"], saved_accent)
                    current_switch = next(control for control in walk(entry["body"].content)
                                          if isinstance(control, ft.Switch))
                    self.assertEqual(current_switch.value, dark)
                    if version == "new":
                        self.assertGreaterEqual(contrast(ui.palette.accent, ui.palette.on_accent), 4.5)
                self.assert_offline(ui.page)

    def test_modern_appearance_wallpaper_card_is_neutral(self):
        ui = self.make_ui("new")
        card = ui.wallpaper_settings_card()
        app.modern_design.normalize_tree(ui, card)
        for control in walk(card):
            if isinstance(control, ft.Container):
                self.assertIsNone(control.gradient)
                self.assertFalse(control.shadow)
            if isinstance(control, ft.Switch):
                self.assertTrue(control.adaptive)
                self.assertEqual(control.active_color, ui.palette.on_accent)
                self.assertEqual(control.active_track_color, ui.palette.accent)
                self.assertEqual(control.inactive_thumb_color, ui.palette.card)
                self.assertEqual(control.inactive_track_color, ui.palette.border)
            for property_name in ("color", "bgcolor", "active_color", "active_track_color",
                                  "inactive_thumb_color", "inactive_track_color"):
                color = getattr(control, property_name, None)
                if not isinstance(color, str) or not color.startswith("#"):
                    continue
                raw = color.split(",", 1)[0].lstrip("#")[-6:]
                channels = [int(raw[index:index + 2], 16) for index in (0, 2, 4)]
                self.assertLessEqual(max(channels) - min(channels), 12, (property_name, color))
        self.assert_offline(ui.page)

    def test_modern_navigation_selector_is_below_icons_and_labels(self):
        ui = self.make_ui("new")
        row = next(control for control in ui._nav_track.controls if isinstance(control, ft.Row))
        self.assertLess(ui._nav_track.controls.index(ui._nav_selector),
                        ui._nav_track.controls.index(row),
                        "An opaque modern selector painted last covers the active icon and label")
        self.assertEqual(labels(row), ["聊天", "聊天", "搜索", "搜索", "我的", "我的"])
        self.assert_offline(ui.page)

    def test_normalization_uses_parent_contrast_for_low_alpha_avatars_and_final_surface_color(self):
        ui = self.make_ui("new")
        ui.dark = True
        ui.palette = ui._make_palette()
        for alpha in ("00", "24", "7F"):
            with self.subTest(alpha=alpha):
                avatar = ui.avatar("朋", radius=18)
                # The client can encode the 14% avatar fill as ARGB. Keep the
                # real avatar control and exercise that serialized color form.
                avatar.bgcolor = "#" + alpha + "FFFFFF"
                avatar.content.color = "#FFFFFF"
                root = ft.Container(bgcolor=ui.palette.card, content=avatar)
                app.modern_design.normalize_tree(ui, root)
                self.assertEqual(avatar.content.color, ui.palette.text)
                self.assertGreaterEqual(contrast(ui.palette.card, avatar.content.color), 4.5)
        opaque_half = ft.CircleAvatar(bgcolor="#80FFFFFF", content=ft.Text("朋", color="#FFFFFF"))
        app.modern_design.normalize_tree(ui, ft.Container(bgcolor=ui.palette.card, content=opaque_half))
        self.assertEqual(opaque_half.content.color, "#242422")
        # Before normalization this bright yellow would request dark text; its
        # final dark neutral input fill must determine contrast instead.
        surface = ft.Container(bgcolor="#FFE500", content=ft.Text("对比度", color="#FFFFFF"))
        app.modern_design.normalize_tree(ui, ft.Container(bgcolor=ui.palette.bg, content=surface))
        self.assertEqual(surface.bgcolor, ui.palette.input)
        self.assertEqual(surface.content.color, ui.palette.text)
        self.assertGreaterEqual(contrast(surface.bgcolor, surface.content.color), 4.5)
        self.assert_offline(ui.page)

    def test_render_chat_messages_rebuilds_bubbles_for_dark_ui_version_and_accent(self):
        ui = self.make_ui("new", seeded=True)
        ui.dark = False
        ui.palette = ui._make_palette()
        ui.active_chat = {"type": "friend", "id": "13900000000", "name": "本地朋友",
                          "raw": dict(ui.friends[0])}
        ui.chat_messages = [
            {"id": "incoming", "sender": "13900000000", "sender_name": "本地朋友",
             "type": "text", "msg": "收到的消息", "time": "12:34:56"},
            {"id": "outgoing", "sender": ui.phone, "sender_name": "隔离用户",
             "type": "text", "msg": "发送的消息", "time": "12:35:01"},
        ]
        snapshot = copy.deepcopy(ui.chat_messages)
        detail = ui.build_chat_detail()
        ui.page.add(detail)
        ui.render_chat_messages()
        light_controls = list(ui.chat_list.controls)
        ui.render_chat_messages()
        self.assertTrue(all(before is after for before, after in zip(light_controls, ui.chat_list.controls)))

        ui.dark = True
        ui.palette = ui._make_palette()
        ui.render_chat_messages()
        dark_controls = list(ui.chat_list.controls)
        self.assertTrue(all(before is not after for before, after in zip(light_controls, dark_controls)))
        for text, fill, foreground in (("收到的消息", ui.palette.card, ui.palette.text),
                                       ("发送的消息", ui.palette.accent, ui.palette.on_accent)):
            bubble = next(control for control in walk(ui.chat_list) if isinstance(control, ft.Container)
                          and isinstance(control.content, ft.Column)
                          and any(isinstance(child, ft.Text) and child.value == text
                                  for child in control.content.controls))
            body = next(child for child in bubble.content.controls if isinstance(child, ft.Text) and child.value == text)
            self.assertEqual(bubble.bgcolor, fill)
            self.assertEqual(body.color, foreground)
            self.assertGreaterEqual(contrast(fill, foreground), 4.5)

        # Hold dark/accent fixed, so a rebuild here proves UI version itself is
        # an input to the real message cache, not only its different palette.
        ui.ui_version = "legacy"
        ui.render_chat_messages()
        legacy_controls = list(ui.chat_list.controls)
        self.assertTrue(all(before is not after for before, after in zip(dark_controls, legacy_controls)))
        ui.store.settings["accent"] = app.ACCENT_CHOICES["海蓝"]
        ui.palette = ui._make_palette()
        ui.render_chat_messages()
        self.assertTrue(all(before is not after for before, after in zip(legacy_controls, ui.chat_list.controls)))
        current = list(ui.chat_list.controls)
        ui.render_chat_messages()
        self.assertTrue(all(before is after for before, after in zip(current, ui.chat_list.controls)))
        self.assertEqual(ui.chat_messages, snapshot)
        self.assertEqual([str(control.key) for control in ui.chat_list.controls],
                         ["chat-message-outgoing-1", "chat-message-incoming-0"])
        self.assert_offline(ui.page)

    def test_message_timestamps_stay_single_line_in_both_versions(self):
        for version in ("new", "legacy"):
            for width in (320, 430):
                ui = self.make_ui(version, width=width, seeded=True)
                ui.active_chat = {"type": "friend", "id": "13900000000", "name": "本地朋友"}
                for dark in (False, True):
                    ui.dark = dark
                    ui.palette = ui._make_palette()
                    for own in (False, True):
                        for body in ("好", "这是一条需要按手机可用宽度换行的中文长消息。" * 3):
                            with self.subTest(version=version, width=width, dark=dark, own=own, short=len(body) == 1):
                                message = {"id": "timestamp", "type": "text", "msg": body,
                                           "sender": ui.phone if own else "13900000000", "time": "23:59:59"}
                                root = ft.Container(bgcolor=ui.palette.bg, content=ui.build_message_bubble(message))
                                if version == "new":
                                    app.modern_design.normalize_tree(ui, root)
                                timestamp = next(control for control in walk(root)
                                                 if isinstance(control, ft.Text) and control.value == "23:59:59")
                                self.assertTrue(timestamp.no_wrap)
                                self.assertIn(timestamp.max_lines, (None, 1))
                                column = next(control for control in walk(root) if isinstance(control, ft.Column)
                                              and any(child is timestamp for child in control.controls))
                                self.assertTrue(column.intrinsic_width)
                                container = next(control for control in walk(root) if isinstance(control, ft.Container)
                                                 and control.content is column)
                                self.assertIsNone(container.width)
                                text = next(control for control in column.controls if isinstance(control, ft.Text)
                                            and control.value == body)
                                self.assertFalse(text.no_wrap)
                self.assert_offline(ui.page)

    def test_modern_unread_and_mention_badges_have_fixed_height_and_contrast(self):
        ui = self.make_ui("new")
        for dark in (False, True):
            ui.dark = dark
            ui.palette = ui._make_palette()
            for unread, mention, expected in ((1, 0, "1"), (999, 0, "99"), (5, 2, "@ 2")):
                for group in (False, True):
                    with self.subTest(dark=dark, unread=unread, mention=mention, group=group):
                        item = {"phone": "13900000000", "id": "local-group", "nickname": "本地朋友",
                                "name": "本地群", "unread_count": unread, "mention_count": mention}
                        card = ui.build_contact_card(item, group)
                        badge = next(control for control in walk(card) if isinstance(control, ft.Container)
                                     and isinstance(control.content, ft.Text) and control.content.value == expected)
                        self.assertEqual(badge.height, 20)
                        self.assertEqual(badge.bgcolor, ui.palette.accent)
                        self.assertEqual(badge.content.color, ui.palette.on_accent)
                        self.assertGreaterEqual(contrast(badge.bgcolor, badge.content.color), 4.5)
        self.assert_offline(ui.page)

    def test_favorite_index_is_scoped_and_released_buttons_leave_no_registry_keys(self):
        ui = self.make_ui("new")
        scope = ui._cache_scope()
        item = {"url": "local-test"}
        key = ui._favorite_key("result", item)
        class Records(list):
            scans = 0
            def __iter__(self):
                self.scans += 1
                return super().__iter__()

        records = Records([{"id": key}, {"id": []}, None])
        ui.store.favorites[scope] = records
        buttons = [ui.favorite_button("result", item) for _ in range(5)]
        self.assertEqual(records.scans, 1)
        self.assertFalse(ui.store.has_favorite("different-account", key))
        with patch.object(app, "_atomic_json_write", side_effect=OSError), self.assertRaises(OSError):
            ui.store.set_favorite(scope, key, None)
        self.assertTrue(ui.store.has_favorite(scope, key))
        ui.store.set_favorite(scope, key, None)
        self.assertFalse(ui.store.has_favorite(scope, key))
        first = weakref.ref(buttons[0])
        del buttons
        gc.collect()
        self.assertIsNone(first())
        self.assertFalse(ui._favorite_stars)

    def test_favorite_toggle_keeps_storage_semantics_and_version_specific_star_color(self):
        for version in ("new", "legacy"):
            ui = self.make_ui(version, seeded=True)
            for dark in (False, True):
                with self.subTest(version=version, dark=dark):
                    ui.dark = dark
                    ui.palette = ui._make_palette()
                    payload = {"id": "favorite-toggle", "query": "保留收藏内容", "answer": "本地结果"}
                    before_payload = copy.deepcopy(payload)
                    before_favorites = copy.deepcopy(ui.store.favorites)
                    before_settings = copy.deepcopy(ui.store.settings)
                    button = ui.favorite_button("history", payload)
                    ui.page.add(button)
                    self.assertEqual(button.icon, ft.Icons.STAR_BORDER_ROUNDED)
                    self.assertEqual(button.icon_color, ui.palette.subtext)
                    button.on_click(SimpleNamespace(control=button))
                    self.assertTrue(ui.is_favorite("history", payload))
                    self.assertEqual(button.icon, ft.Icons.STAR_ROUNDED)
                    self.assertEqual(button.icon_color, ui.palette.text if version == "new" else "#F2B544")
                    reloaded = app.LocalStore()
                    self.assertEqual(reloaded.favorites, ui.store.favorites)
                    records = reloaded.favorite_records(ui._cache_scope())
                    self.assertEqual(records[0]["id"], ui._favorite_key("history", payload))
                    self.assertEqual(records[0]["kind"], "history")
                    self.assertEqual(records[0]["payload"], before_payload)
                    self.assertTrue(records[0]["created_at"])
                    self.assertEqual(records[1:], before_favorites[ui._cache_scope()])
                    saved_button = ui.favorite_button("history", payload)
                    self.assertEqual(saved_button.icon_color, button.icon_color)
                    button.on_click(SimpleNamespace(control=button))
                    self.assertFalse(ui.is_favorite("history", payload))
                    self.assertEqual(button.icon, ft.Icons.STAR_BORDER_ROUNDED)
                    self.assertEqual(button.icon_color, ui.palette.subtext)
                    self.assertEqual(saved_button.icon_color, ui.palette.subtext)
                    self.assertEqual(app.LocalStore().favorites, before_favorites)
                    self.assertEqual(ui.store.settings, before_settings)
                    self.assertEqual(payload, before_payload)
                    self.assert_offline(ui.page)

    def test_modern_card_and_dialog_normalize_without_replacing_callbacks_or_text(self):
        ui = self.make_ui("new")
        ui.dark = True
        ui.palette = ui._make_palette()
        callbacks = []

        def action(_):
            callbacks.append("tap")

        def business_content():
            return ft.Container(
                bgcolor="#FFE500", gradient=ft.LinearGradient(colors=["#FF0000", "#0000FF"]),
                shadow=ft.BoxShadow(color="#0000FF", blur_radius=12), on_click=action,
                content=ft.Text("业务内容保持原样", color="#FFFFFF"))

        content = business_content()
        card = ui.card(content)
        self.assertIs(card.content, content)
        self.assertIsNone(content.gradient)
        self.assertFalse(content.shadow)
        self.assertEqual(content.bgcolor, ui.palette.input)
        self.assertEqual(content.content.value, "业务内容保持原样")
        self.assertEqual(content.content.color, ui.palette.text)
        self.assertIs(content.on_click, action)
        ui.page.add(card)
        content.on_click(SimpleNamespace(control=content))
        self.assertEqual(callbacks, ["tap"])
        dialog_content = business_content()
        dialog = ui.show_dialog("对话框标题", dialog_content)
        self.assertIs(dialog.content, dialog_content)
        self.assertTrue(dialog.open)
        self.assertIsNone(dialog_content.gradient)
        self.assertFalse(dialog_content.shadow)
        self.assertEqual(dialog_content.bgcolor, ui.palette.input)
        self.assertEqual(dialog_content.content.color, ui.palette.text)
        self.assertEqual(dialog_content.content.value, "业务内容保持原样")
        self.assertIs(dialog_content.on_click, action)
        self.assertIs(ui.page.pop_dialog(), dialog)
        self.assertFalse(dialog.open)
        self.assert_offline(ui.page)

    def test_legacy_search_retains_color_glow_and_focus_animation(self):
        ui = self.make_ui("legacy")
        root = ui._primary_view("search")
        ui.page.add(root)
        glow = ui.aurora_color_border
        self.assertIsNotNone(glow.gradient)
        self.assertTrue(glow.shadow)
        self.assertGreater(len(set(glow.gradient.colors)), 3)
        ui.aurora_input.on_focus(SimpleNamespace(control=ui.aurora_input))
        self.assertEqual(glow.opacity, 1.0)
        self.assertEqual(ui.page.scheduled[-1][0], ui.rotate_aurora)
        ui.aurora_input.on_blur(SimpleNamespace(control=ui.aurora_input))
        self.assertEqual(glow.opacity, 0.0)
        self.assert_offline(ui.page)

    def assert_selector_bounds(self, ui):
        self.assertGreaterEqual(ui._nav_position, 0)
        self.assertLessEqual(ui._nav_position, 2)
        slot = ui._nav_track_width / 3
        width = ui._nav_selector.width
        left = width * (ui._nav_selector.offset.x + ui._nav_recoil.offset.x)
        scale = ui._nav_selector.scale.scale_x
        scale_extra = width * (scale - 1) / 2
        self.assertGreaterEqual(left - scale_extra, -0.001)
        self.assertLessEqual(left + width + scale_extra, ui._nav_track_width + 0.001)

    def test_dock_tap_and_drag_select_all_tabs_without_leaving_bounds(self):
        for version in ("new", "legacy"):
            for width in (320, 390, 430, 840):
                with self.subTest(version=version, width=width):
                    ui = self.make_ui(version, width=width)
                    detector = ui._nav_gestures
                    slot = ui._nav_track_width / 3

                    def event_at(x):
                        return SimpleNamespace(control=detector, local_position=ft.Offset(x, 20))

                    for index, tab in enumerate(("chat", "search", "mine")):
                        event = event_at((index + 0.5) * slot)
                        detector.on_tap_down(event)
                        self.assert_selector_bounds(ui)
                        asyncio.run(detector.on_tap(event))
                        self.assertEqual(ui.active_tab, tab)
                        self.assertEqual(ui._nav_position, float(index))
                        self.assert_selector_bounds(ui)
                    for x, index in ((-1000, 0), (slot * 1.5, 1), (10000, 2)):
                        detector.on_tap_down(event_at(slot * 1.5))
                        detector.on_horizontal_drag_start(event_at(slot * 1.5))
                        detector.on_horizontal_drag_update(event_at(x))
                        self.assert_selector_bounds(ui)
                        asyncio.run(detector.on_horizontal_drag_end(SimpleNamespace(control=detector)))
                        self.assertEqual(ui.active_tab, ("chat", "search", "mine")[index])
                        self.assertEqual(ui._nav_position, float(index))
                        self.assert_selector_bounds(ui)
                    detector.on_tap_down(event_at(0.5 * slot))
                    detector.on_horizontal_drag_start(event_at(0.5 * slot))
                    detector.on_horizontal_drag_update(event_at(-1000))
                    detector.on_horizontal_drag_cancel(SimpleNamespace(control=detector))
                    self.assertFalse(ui._nav_dragging)
                    self.assertEqual(ui._nav_position, 2.0)
                    self.assert_offline(ui.page)

    def test_primary_scene_cache_key_contains_ui_version(self):
        ui = self.make_ui("new")
        key = ui._primary_scene_key
        stack = ui._primary_stack
        self.assertIn("new", key)
        self.assertFalse(ui._ensure_primary_scenes())
        # Hold the other cache inputs fixed: the version alone must invalidate it.
        ui.ui_version = "legacy"
        self.assertTrue(ui._ensure_primary_scenes())
        self.assertEqual(ui._primary_scene_key[:-1], key[:-1])
        self.assertEqual(ui._primary_scene_key[-1], "legacy")
        self.assertIsNot(ui._primary_stack, stack)
        self.assertFalse(ui._ensure_primary_scenes())
        self.assert_offline(ui.page)


if __name__ == "__main__":
    unittest.main(verbosity=2)
