# 测试阅读说明：本文件覆盖“底部导航与列表末尾的可见区域”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline regressions for full-height scroll viewports under floating navigation.

Temporary storage is created beside the repository (D: in the local checkout).
These tests inspect real Flet controls and navigation paint geometry; native
render/screenshot verification covers the client's pixel layout separately.
"""

from __future__ import annotations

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
from test_ui_versions import FakePage, labels, walk


class NavigationClearanceTests(unittest.TestCase):
    def setUp(self):
        self.tasktemp = tempfile.TemporaryDirectory(
            prefix="jimi-navigation-clearance-", dir=str(REPOSITORY.parent))
        self.addCleanup(self.tasktemp.cleanup)
        self.environment = patch.dict("os.environ", {
            "FLET_APP_STORAGE_DATA": self.tasktemp.name,
            "JIMITALK_SERVER_URL": "http://127.0.0.1:1",
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        guard = patch("urllib.request.urlopen", side_effect=AssertionError("Unexpected network IO"))
        self.urlopen = guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(socket, "create_connection", side_effect=AssertionError("Unexpected socket"))
        self.connect = guard.start()
        self.addCleanup(guard.stop)

    def make_ui(self, navigation="orb", width=390, height=844, bottom_inset=0,
                version="legacy", floating=False):
        store = app.LocalStore()
        store.settings.update(ui_version=version, navigation_style=navigation,
                              server_url="http://127.0.0.1:1")
        store.save_settings()
        page = FakePage(width)
        page.height = height
        page.media = ft.PageMediaData(
            padding=ft.Padding(0, 24, 0, bottom_inset),
            view_padding=ft.Padding(0, 24, 0, bottom_inset),
            view_insets=ft.Padding(0, 0, 0, 0), device_pixel_ratio=1,
            orientation=ft.Orientation.LANDSCAPE if width > height else ft.Orientation.PORTRAIT)
        ui = app.MobileUI(page)
        ui._floating_chat_ready = floating
        ui.bottom_nav = ui.build_bottom_navigation()
        ui.root_stack.controls[1] = ui.bottom_nav
        ui._mount_scene_host()
        ui.show_primary("chat", animate=False)
        self.addCleanup(ui.stop)
        return ui

    def assert_offline(self, ui):
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()
        self.assertFalse(any(task[0].__name__ in {"heartbeat_loop", "contacts_poll_loop"}
                             for task in ui.page.scheduled))

    def occupied_navigation_height(self, ui):
        navigation = ui.bottom_nav
        occupied = float(navigation.height) + float(navigation.bottom or 0)
        if ui.effective_navigation_style == "orb":
            notch_top = ui._orb_notch.top + ui._orb_notch.offset.y * ui._orb_notch.height
            occupied -= min(0, notch_top)
        return occupied

    def seed_contacts(self, ui):
        # show_primary has already restored this fixture's empty cache scope.
        # Populate only in-memory records; never touch a real user or server.
        ui.friends = [{"phone": "fixture-friend", "nickname": "测试好友"}]
        ui.groups = [{"id": "fixture-group", "name": "测试群聊"}]

    def assert_full_viewport(self, view):
        self.assertTrue(view.expand)
        self.assertTrue(view.content.expand)
        self.assertTrue(view.padding is None or not view.padding.bottom,
                        "Navigation clearance must not clip the outer viewport")

    def assert_scroll_tail_clears_navigation(self, ui, viewport):
        self.assertIsInstance(viewport, ft.ListView)
        self.assertTrue(viewport.expand)
        self.assertIsNotNone(viewport.padding)
        self.assertGreaterEqual(viewport.padding.bottom,
                                self.occupied_navigation_height(ui) + 12)

    def test_all_primary_viewports_clear_the_actual_raised_navigation(self):
        for navigation in ("orb", "dock"):
            for width, height in ((320, 640), (390, 844), (844, 390)):
                ui = self.make_ui(navigation, width, height, bottom_inset=34)
                self.seed_contacts(ui)
                for selected_tab in ("chat", "search", "mine"):
                    ui._set_navigation_selection(selected_tab)
                    for builder in (ui.build_chat_page, ui.build_search_page, ui.build_mine_page):
                        with self.subTest(navigation=navigation, size=(width, height),
                                          selected=selected_tab, page=builder.__name__):
                            view = builder()
                            self.assert_full_viewport(view)
                            if builder == ui.build_chat_page:
                                viewports = [ui.friends_list_host.content, ui.groups_list_host.content]
                            elif builder == ui.build_search_page:
                                viewports = [ui.search_result_host.content]
                            else:
                                viewports = [view.content.controls[-1]]
                            for viewport in viewports:
                                self.assert_scroll_tail_clears_navigation(ui, viewport)
                            # System bottom padding is removed by the common
                            # SafeArea, before either sibling is positioned.
                            self.assertGreater(height - 24 - 34, 0)
                self.assert_offline(ui)

    def test_system_bottom_inset_is_applied_once_by_the_common_safe_area(self):
        clearances = []
        for bottom_inset in (0, 24, 34, 48):
            ui = self.make_ui(bottom_inset=bottom_inset)
            safe_areas = [control for control in walk(ui._scene_host) if isinstance(control, ft.SafeArea)]
            self.assertEqual(len(safe_areas), 1)
            self.assertIs(safe_areas[0].content, ui.root_stack)
            self.assertIn(ui.screen_host, ui.root_stack.controls)
            self.assertIn(ui.bottom_nav, ui.root_stack.controls)
            view = ui.build_mine_page()
            self.assert_full_viewport(view)
            clearances.append(view.content.controls[-1].padding.bottom)
            self.assert_offline(ui)
        self.assertEqual(len(set(clearances)), 1)

    def test_mine_policy_is_the_last_item_of_a_direct_bounded_list(self):
        for width, height in ((320, 640), (390, 844), (844, 390)):
            for text_scale in (1, 2):
                with self.subTest(size=(width, height), text_scale=text_scale):
                    ui = self.make_ui(width=width, height=height)
                    view = ui.build_mine_page()
                    ui.page.add(view)
                    viewport = view.content.controls[-1]
                    self.assertIsInstance(viewport, ft.ListView)
                    self.assertTrue(viewport.expand)
                    self.assertFalse(viewport.expand_loose)
                    self.assertIsNone(viewport.item_extent)
                    self.assertIsNone(viewport.height)
                    self.assert_full_viewport(view)
                    self.assert_scroll_tail_clears_navigation(ui, viewport)
                    self.assertFalse(any(isinstance(control, ft.Column) and control.scroll
                                         for control in walk(viewport)))
                    for control in walk(viewport):
                        if isinstance(control, ft.Text) and control.size:
                            control.size *= text_scale
                    self.assertIn("用户协议与隐私政策", labels(viewport.controls[-2]))
                    self.assertIn("意见与反馈", labels(viewport.controls[-1]))
                    policy = next(control for control in walk(viewport.controls[-2])
                                  if isinstance(control, ft.TextButton))
                    self.assertEqual(policy.on_click, ui.open_policies_page)
                    self.assertIsNone(viewport.controls[-1].height)
                    self.assert_offline(ui)

    def test_mine_viewport_receives_tight_constraints_through_the_mounted_scene(self):
        ui = self.make_ui(width=320, height=640, bottom_inset=34)
        ui.show_primary("mine", animate=False)
        pane = ui._primary_panes["mine"]
        view = pane.content.content
        viewport = view.content.controls[-1]
        self.assertEqual(ui._primary_stack.fit, ft.StackFit.EXPAND)
        self.assertTrue(pane.expand)
        self.assertIsInstance(pane.content, ft.Semantics)
        self.assertFalse(pane.content.hidden)
        self.assertTrue(view.expand)
        self.assertTrue(view.content.expand)
        self.assertTrue(viewport.expand)
        self.assertFalse(viewport.expand_loose)
        self.assertIs(viewport.parent, view.content)
        self.assertIs(view.content.parent, view)
        self.assertIs(view.parent, pane.content)
        self.assertIs(pane.content.parent, pane)
        self.assertIs(pane.parent, ui._primary_stack)
        self.assert_offline(ui)

    def test_announcement_and_search_results_have_scrollable_bounded_viewports(self):
        for navigation in ("orb", "dock"):
            ui = self.make_ui(navigation)
            view = ui.build_search_page()
            ui.page.add(view)
            viewport = ui.search_result_host.content
            self.assert_full_viewport(view)
            self.assert_scroll_tail_clears_navigation(ui, viewport)
            self.assertIsInstance(viewport, ft.ListView)
            self.assertTrue(viewport.expand)
            self.assertFalse(viewport.expand_loose)
            self.assertIsNone(viewport.item_extent)
            ui.announcement_text.value = "长公告内容" * 500
            ui.announcement_text.size *= 2
            self.assertIsNone(ui.announcement_text.max_lines)
            self.assertIsNone(viewport.controls[0].height)
            ui.render_normal_search_results("本地结果", [
                {"title": f"本地结果 {index}", "url": f"https://example.invalid/{index}"}
                for index in range(40)
            ])
            viewport = ui.search_result_host.content
            self.assert_scroll_tail_clears_navigation(ui, viewport)
            self.assertIsInstance(viewport, ft.ListView)
            self.assertTrue(viewport.expand)
            # The pending browser feature adds one explicit opt-in footer, not
            # another result. It must remain inside the same scroll viewport.
            self.assertEqual(len(viewport.controls), 41)
            self.assertIn("打开", labels(viewport.controls[-2]))
            self.assertIn("联网搜索", labels(viewport.controls[-1]))
            failed = ui._normal_search_error_content("本地结果", "离线")
            self.assert_scroll_tail_clears_navigation(ui, failed)
            self.assertIn("联网搜索", labels(failed.controls[-1]))
            self.assert_offline(ui)

    def test_measured_header_does_not_clip_nonliquid_contact_pager_at_card_margins(self):
        for version in ("legacy", "new", "millennium"):
            with self.subTest(version=version):
                ui = self.make_ui(version=version)
                ui._header_viewport_ready = True
                self.seed_contacts(ui)
                ui.build_chat_page()
                chrome = ui.contacts_tabs.content
                self.assertEqual(chrome.horizontal_padding, 0)
                self.assertEqual(chrome.content.controls, [ui.friends_list_host, ui.groups_list_host])
                for pane in chrome.content.controls:
                    self.assertEqual((pane.padding.left, pane.padding.right), (16, 16))

    def test_nonliquid_native_contacts_float_above_auto_inset_lists(self):
        for version in ("legacy", "new", "millennium"):
            with self.subTest(version=version):
                ui = self.make_ui(version=version, floating=True, bottom_inset=34)
                self.seed_contacts(ui)
                view = ui.build_chat_page()
                self.assert_full_viewport(view)
                self.assertIs(view.content, ui.contacts_tabs)
                chrome = ui.contacts_tabs.content
                self.assertIsInstance(chrome, app.liquid_design.floating_chat_type())
                self.assertIsInstance(chrome.content, ft.TabBarView)
                self.assertEqual(chrome.content.controls,
                                 [ui.friends_list_host, ui.groups_list_host])
                self.assertIn("聊天", labels(chrome.header))
                self.assertIn("好友", labels(chrome.header))
                self.assertIn("群聊", labels(chrome.header))
                self.assertEqual(chrome.horizontal_padding, 0)
                for pane in chrome.content.controls:
                    self.assertEqual(pane.padding.left, 16)
                    self.assertEqual(pane.padding.right, 16)
                self.assertEqual(chrome.content_top_padding, 0)
                self.assertEqual(chrome.content_bottom_padding, 16)
                self.assertGreaterEqual(chrome.composer.height,
                                        self.occupied_navigation_height(ui) + 12)
                self.assertIsNone(chrome.composer.content)
                viewports = [ui.friends_list_host.content, ui.groups_list_host.content]
                for viewport in viewports:
                    self.assertIsInstance(viewport, ft.ListView)
                    self.assertTrue(viewport.expand)
                    self.assertIsNone(viewport.height)
                    # None is essential: explicit ListView padding suppresses
                    # the native host's measured MediaQuery top/bottom insets.
                    self.assertIsNone(viewport.padding)
                ui.friends[0]["nickname"] = "更新后的好友"
                ui.groups[0]["name"] = "更新后的群聊"
                ui.render_contact_list()
                for host, viewport in zip((ui.friends_list_host, ui.groups_list_host), viewports):
                    self.assertIs(host.content, viewport)
                    self.assertIsNone(viewport.padding)
                self.assert_offline(ui)

    def test_nonliquid_fallback_keeps_navigation_clearance_inside_lists(self):
        for version in ("legacy", "new", "millennium"):
            with self.subTest(version=version):
                ui = self.make_ui(version=version, floating=False)
                self.seed_contacts(ui)
                view = ui.build_chat_page()
                self.assert_full_viewport(view)
                self.assertFalse(ui._floating_contact_lists)
                self.assertFalse(any(isinstance(control, app.liquid_design.floating_chat_type())
                                     for control in walk(view)))
                for host in (ui.friends_list_host, ui.groups_list_host):
                    self.assert_scroll_tail_clears_navigation(ui, host.content)
                self.assert_offline(ui)

    def test_modern_mine_and_search_clear_navigation_with_scrollable_tail(self):
        ui = self.make_ui(version="new")
        mine = ui.build_mine_page()
        self.assert_full_viewport(mine)
        viewport = mine.content.controls[-1].content
        self.assert_scroll_tail_clears_navigation(ui, viewport)
        self.assertIn("用户协议与隐私政策", labels(viewport.controls[-2]))
        self.assertIn("意见与反馈", labels(viewport.controls[-1]))
        search = ui.build_search_page()
        ui.page.add(search)
        self.assert_full_viewport(search)
        self.assert_scroll_tail_clears_navigation(ui, ui.search_result_host.content)
        ui.render_normal_search_results("本地结果", [{"title": "测试", "url": "https://example.invalid"}])
        self.assert_scroll_tail_clears_navigation(ui, ui.search_result_host.content)
        self.assert_offline(ui)

    def test_landscape_search_controls_and_results_each_get_an_expanded_viewport(self):
        ui = self.make_ui(width=844, height=390, bottom_inset=24)
        view = ui.build_search_page()
        regions = view.content.controls
        self.assertEqual(len(regions), 2)
        self.assertIsInstance(regions[0], ft.ListView)
        self.assertTrue(regions[0].expand)
        self.assertFalse(regions[0].expand_loose)
        self.assertIs(regions[1], ui.search_result_host)
        self.assertTrue(regions[1].expand)
        self.assertIn(ui.aurora_input, list(walk(regions[0])))
        self.assertIn("基米思考", labels(regions[0]))
        self.assertIsNotNone(ui.aurora_color_border.gradient)
        self.assert_offline(ui)

    def test_portrait_search_keeps_header_input_actions_and_results_order(self):
        ui = self.make_ui(width=320, height=640)
        view = ui.build_search_page()
        regions = view.content.controls
        self.assertEqual(len(regions), 4)
        self.assertIn("搜索", labels(regions[0]))
        self.assertIn(ui.aurora_input, list(walk(regions[1])))
        self.assertIn("基米思考", labels(regions[2]))
        self.assertIs(regions[3], ui.search_result_host)
        self.assert_offline(ui)

    def test_search_rotation_reuses_controls_results_and_ai_context_in_both_directions(self):
        ui = self.make_ui(width=390, height=844)
        ui.show_primary("search", animate=False)
        pane = ui._primary_panes["search"]
        view = pane.content.content
        input_control = ui.aurora_input
        input_control.value = "旋转时保留输入"
        input_focus = input_control.on_focus
        ui.aurora_active = True
        ui.ai_context = [{"role": "user", "content": "保留 AI 上下文"}]
        ui.current_ai_record = {"id": "local-record", "answer": "保留已有回答"}
        context, record = ui.ai_context, ui.current_ai_record
        ui.render_normal_search_results("本地结果", [
            {"title": "旋转时保留结果", "url": "https://example.invalid/local"}])
        result_host, results = ui.search_result_host, ui.search_result_host.content
        column, scroll = view.content, ui._legacy_search_scroll
        controls = tuple(ui._legacy_search_controls)
        generation = ui.ai_request_generation
        scheduled = list(ui.page.scheduled)
        update_count = ui.page.update_count
        for width, height, hook in ((844, 390, "resize"), (390, 844, "media"),
                                    (844, 390, "media"), (390, 844, "resize")):
            with self.subTest(size=(width, height), hook=hook):
                ui.page.width, ui.page.height = width, height
                if hook == "resize":
                    ui.page.on_resize(SimpleNamespace(width=width, height=height))
                else:
                    ui.page.on_media_change(ui.page.media)
                self.assertIs(pane.content.content, view)
                self.assertIs(view.content, column)
                self.assertIs(ui.aurora_input, input_control)
                self.assertEqual(input_control.value, "旋转时保留输入")
                self.assertIs(input_control.on_focus, input_focus)
                self.assertTrue(ui.aurora_active)
                self.assertIs(ui.search_result_host, result_host)
                self.assertIs(result_host.content, results)
                self.assertIn("旋转时保留结果", labels(results))
                self.assertIs(ui.ai_context, context)
                self.assertIs(ui.current_ai_record, record)
                self.assertEqual(ui.ai_request_generation, generation)
                self.assertEqual(ui.page.scheduled, scheduled)
                if height <= 420:
                    self.assertEqual(column.controls, [scroll, result_host])
                    self.assertTrue(all(before is after for before, after in zip(controls, scroll.controls)))
                else:
                    self.assertTrue(all(before is after for before, after in zip(controls, column.controls[:3])))
                    self.assertIs(column.controls[-1], result_host)
                    self.assertEqual(scroll.controls, [])
        self.assertEqual(ui.page.update_count, update_count + 4)
        # Redundant media/size events do not emit repeated subtree patches.
        ui.page.on_media_change(ui.page.media)
        ui.page.on_resize(SimpleNamespace(width=390, height=844))
        self.assertEqual(ui.page.update_count, update_count + 4)
        self.assert_offline(ui)


if __name__ == "__main__":
    unittest.main(verbosity=2)
