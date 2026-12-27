# 测试阅读说明：本文件覆盖“好友群聊选择器的原生投影”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline regressions for the native friends/groups glass pager.

The real controller and local control tree are used with an inert transport.
Storage stays temporary on D:, and both HTTP and socket calls are blocked.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_ui_versions import FakePage, app, ft, walk


REPOSITORY = Path(__file__).resolve().parents[1]


def emit_change(control, value):
    result = control.on_change(SimpleNamespace(control=control, data=value))
    if inspect.isawaitable(result):
        asyncio.run(result)


def invoked_method(mock):
    call = mock.await_args
    name = call.args[0] if call.args else call.kwargs["method_name"]
    arguments = call.args[1] if len(call.args) > 1 else call.kwargs["arguments"]
    return name, arguments


class LiquidContactsTests(unittest.TestCase):
    def setUp(self):
        tasktemp = tempfile.TemporaryDirectory(prefix="jimi-liquid-contacts-",
                                                dir=REPOSITORY / "tests")
        self.addCleanup(tasktemp.cleanup)
        environment = patch.dict("os.environ", {
            "FLET_APP_STORAGE_DATA": tasktemp.name,
            "JIMITALK_SERVER_URL": "http://127.0.0.1:1",
        })
        environment.start()
        self.addCleanup(environment.stop)
        network = patch("urllib.request.urlopen", side_effect=AssertionError("network IO"))
        self.urlopen = network.start()
        self.addCleanup(network.stop)
        connection = patch.object(socket, "create_connection", side_effect=AssertionError("socket IO"))
        self.connect = connection.start()
        self.addCleanup(connection.stop)

    def make_ui(self, version="liquid", *, width=390, dark=False, prepared=True):
        store = app.LocalStore()
        store.settings.update(ui_version=version, dark=dark, navigation_style="dock",
                              nickname="Offline user", phone="13800000000",
                              server_url="http://127.0.0.1:1")
        store.save_settings()
        ui = app.MobileUI(FakePage(width))
        self.addCleanup(ui.stop)
        if version == "liquid" and prepared:
            ui.ui_version, ui._liquid_ready = "liquid", True
            ui.palette = ui._make_palette()
        ui.friends = [{"phone": "13900000000", "nickname": "Offline friend",
                       "avatar": "", "unread_count": 2, "last_msg": "Retained preview"}]
        ui.groups = [{"id": "offline-group", "name": "Offline group", "avatar": "",
                      "members": [ui.phone, "13900000000"]}]
        ui.store.write_cache(ui._cache_scope(), "contacts",
                             json.dumps({"friends": ui.friends, "groups": ui.groups}), 1)
        ui._mount_scene_host()
        ui.show_primary("chat", animate=False)
        return ui

    def test_saved_style_does_not_mount_native_pager_before_capability_gate(self):
        with patch.object(app.liquid_design, "contact_pages_type",
                          side_effect=AssertionError("native pager before capability gate")):
            ui = self.make_ui(prepared=False)
        self.assertEqual(ui.ui_version, "new")
        self.assertEqual(ui._requested_ui_version, "liquid")
        self.assertFalse(ui._liquid_ready)
        self.assertIsInstance(ui.contacts_tabs, ft.Tabs)
        self.assertFalse(any(getattr(control, "_c", "") == "JimiLiquidContacts"
                             for control in walk(ui.page)))

    def test_liquid_pager_keeps_existing_list_hosts_and_native_motion_boundary(self):
        contacts_type = app.liquid_design.contact_pages_type()
        self.assertEqual(len(app.liquid_design.native_controls()), 3)
        for width, dark in ((320, False), (430, True)):
            with self.subTest(width=width, dark=dark):
                ui = self.make_ui(width=width, dark=dark)
                pager = ui.contacts_tabs
                self.assertIsInstance(pager, contacts_type)
                self.assertIs(pager.friend_content, ui.friends_list_host)
                self.assertIs(pager.group_content, ui.groups_list_host)
                self.assertEqual(pager.dark, dark)
                self.assertEqual(pager.accent, ui.palette.accent)
                self.assertEqual(pager.animation_duration, ft.Duration(milliseconds=330))
                self.assertEqual(sum(isinstance(control, contacts_type)
                                     for control in walk(ui._primary_panes["chat"])), 1)
                self.assertFalse(any(isinstance(control, (ft.TabBar, ft.TabBarView))
                                     for control in walk(pager)))
                # Per-frame pointer updates stay within the native pager.
                for detector in (control for control in walk(pager)
                                 if isinstance(control, ft.GestureDetector)):
                    self.assertIsNone(detector.on_horizontal_drag_start)
                    self.assertIsNone(detector.on_horizontal_drag_update)
                    self.assertIsNone(detector.on_horizontal_drag_end)
                self.urlopen.assert_not_called()
                self.connect.assert_not_called()

    def test_other_three_styles_keep_existing_tabs_and_page_view(self):
        for version in ("new", "legacy", "millennium"):
            with self.subTest(version=version):
                with patch.object(app.liquid_design, "contact_pages_type",
                                  side_effect=AssertionError("native pager in another style")):
                    ui = self.make_ui(version)
                self.assertIsInstance(ui.contacts_tabs, ft.Tabs)
                self.assertEqual(ui.contacts_tabs.length, 2)
                nodes = list(walk(ui.contacts_tabs))
                self.assertEqual(sum(isinstance(control, ft.TabBar) for control in nodes), 1)
                view = next(control for control in nodes if isinstance(control, ft.TabBarView))
                self.assertEqual(view.controls, [ui.friends_list_host, ui.groups_list_host])

    def test_final_selection_filters_invalid_and_detached_events(self):
        ui = self.make_ui()
        pager = ui.contacts_tabs
        for invalid in (-1, 2, True, False, "1", None, 1.5):
            with self.subTest(invalid=invalid):
                emit_change(pager, invalid)
                self.assertEqual(ui.contact_mode, "friends")
                self.assertEqual(pager.selected_index, 0)
        emit_change(pager, 1)
        self.assertEqual(ui.contact_mode, "groups")
        self.assertEqual(pager.selected_index, 1)
        emit_change(pager, 0)
        self.assertEqual(ui.contact_mode, "friends")
        self.assertEqual(pager.selected_index, 0)
        for blocked in ("_stopped", "_ui_switch_pending"):
            setattr(ui, blocked, True)
            emit_change(pager, 1)
            self.assertEqual(ui.contact_mode, "friends")
            setattr(ui, blocked, False)
        ui.build_chat_page()
        replacement = ui.contacts_tabs
        self.assertIsNot(replacement, pager)
        emit_change(pager, 1)
        self.assertEqual(ui.contact_mode, "friends")
        self.assertEqual(replacement.selected_index, 0)
        ui.ui_version = "new"
        emit_change(replacement, 1)
        self.assertEqual(ui.contact_mode, "friends")

    def test_selection_and_primary_navigation_retain_list_identity_and_scroll_callback(self):
        ui = self.make_ui()
        pager = ui.contacts_tabs
        hosts = (ui.friends_list_host, ui.groups_list_host)
        lists = tuple(host.content for host in hosts)
        scroll = {"pixels": 137.25}
        callback = lambda event: scroll.update(pixels=event.pixels)
        lists[0].on_scroll = callback
        identities = tuple((id(node), node._i) for host in hosts for node in walk(host))
        before = copy.deepcopy((ui.session, ui.store.settings, ui.friends, ui.groups))
        emit_change(pager, 1)
        ui.render_contact_list(update=True)
        ui.show_primary("mine", animate=False)
        ui.show_primary("chat", animate=False)
        self.assertIs(ui.contacts_tabs, pager)
        self.assertEqual(pager.selected_index, 1)
        self.assertEqual(ui.contact_mode, "groups")
        self.assertEqual((ui.friends_list_host, ui.groups_list_host), hosts)
        self.assertEqual(tuple(host.content for host in hosts), lists)
        self.assertEqual(tuple((id(node), node._i) for host in hosts for node in walk(host)), identities)
        self.assertIs(lists[0].on_scroll, callback)
        self.assertEqual(scroll["pixels"], 137.25)
        self.assertEqual((ui.session, ui.store.settings, ui.friends, ui.groups), before)

    def test_existing_set_contact_mode_uses_compatible_move_to_and_current_fallback(self):
        ui = self.make_ui()
        pager = ui.contacts_tabs
        with patch.object(pager, "move_to", new_callable=AsyncMock) as move:
            ui.set_contact_mode("groups")
            handler, args, kwargs = next(task for task in ui.page.scheduled
                                         if task[0].__name__ == "_animate_contact_page")
            asyncio.run(handler(*args, **kwargs))
            move.assert_awaited_once_with(1, animation_duration=ft.Duration(milliseconds=330),
                                         animation_curve=ft.AnimationCurve.EASE_OUT_CUBIC)
        with patch.object(pager, "move_to", new_callable=AsyncMock,
                          side_effect=RuntimeError("offline invoke failure")):
            asyncio.run(ui._animate_contact_page("groups"))
        self.assertEqual(pager.selected_index, 1)
        self.assertEqual(ui.contact_mode, "groups")
        ui.contact_mode = "friends"

        async def stale_failure(*args, **kwargs):
            ui.build_chat_page()
            raise RuntimeError("detached client invoke")

        with patch.object(pager, "move_to", new=stale_failure):
            asyncio.run(ui._animate_contact_page("groups"))
        self.assertEqual(ui.contact_mode, "friends")
        self.assertEqual(ui.contacts_tabs.selected_index, 0)

    def test_pager_move_to_accepts_tabs_arguments_and_rejects_invalid_index(self):
        contacts_type = app.liquid_design.contact_pages_type()
        pager = contacts_type(friend_content=ft.Container(), group_content=ft.Container())
        duration = ft.Duration(milliseconds=180)
        with patch.object(pager, "_invoke_method", new_callable=AsyncMock) as invoke:
            asyncio.run(pager.move_to(0))
            invoke.assert_not_awaited()
            asyncio.run(pager.move_to(1, animation_curve=ft.AnimationCurve.EASE_OUT_CUBIC,
                                      animation_duration=duration))
            method, arguments = invoked_method(invoke)
            self.assertEqual(method, "move_to")
            self.assertEqual(arguments["index"], 1)
            self.assertEqual(arguments["duration"], duration)
            self.assertEqual(arguments["curve"], ft.AnimationCurve.EASE_OUT_CUBIC)
            invoke.reset_mock()
            asyncio.run(pager.move_to(-1))
            self.assertEqual(invoke.await_count, 1)
            _, arguments = invoked_method(invoke)
            self.assertIn(arguments["index"], (-1, 1))
            self.assertEqual(arguments["duration"], ft.Duration(milliseconds=330))
            invoke.reset_mock()
            for invalid in (-3, 2, True, False, "1", 1.0, None):
                with self.subTest(invalid=invalid):
                    with self.assertRaises((TypeError, ValueError, IndexError)):
                        asyncio.run(pager.move_to(invalid))
            invoke.assert_not_awaited()

    def test_transition_copy_and_motion_tracking_include_the_native_pager(self):
        ui = self.make_ui()
        pager = ui.contacts_tabs
        app.liquid_design.track_motion(pager, True)
        self.assertTrue(pager.track_transform)
        app.liquid_design.track_motion(pager, False)
        self.assertFalse(pager.track_transform)
        visual = app.MobileUI._copy_transition_visual(pager)
        self.assertIsInstance(visual, type(pager))
        self.assertIsNot(visual, pager)
        self.assertTrue(visual.transition_copy)
        self.assertTrue(visual.track_transform)
        self.assertIsNone(visual.on_change)
        self.assertIsNot(visual.friend_content, pager.friend_content)
        self.assertIsNot(visual.group_content, pager.group_content)


if __name__ == "__main__":
    unittest.main()
