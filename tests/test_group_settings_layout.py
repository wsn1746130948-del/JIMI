# 测试阅读说明：本文件覆盖“群详情表单、群成员和滚动布局”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline group-details layout, lazy scrolling and owner-action checks."""
import inspect
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import flet as ft
import jimitalk_phone as app
from test_ui_versions import FakePage, walk
import test_liquid_contacts as fixtures


class GroupSettingsLayoutTests(unittest.TestCase):
    def test_owner_actions_are_compact_without_changing_permissions_or_callbacks(self):
        with tempfile.TemporaryDirectory(prefix="jimi-group-layout-", dir=REPOSITORY / "tests") as storage:
            with patch.dict("os.environ", {
                "FLET_APP_STORAGE_DATA": storage,
                "JIMITALK_SERVER_URL": "http://127.0.0.1:1",
            }), patch("urllib.request.urlopen", side_effect=AssertionError("No network in layout test")) as request, \
                    patch.object(socket, "create_connection", side_effect=AssertionError("No sockets")) as connect:
                for style in ("legacy", "new", "millennium"):
                    for owner in (True, False):
                        with self.subTest(style=style, owner=owner):
                            store = app.LocalStore()
                            store.settings.update(ui_version=style, phone="offline-owner")
                            store.save_settings()
                            ui = app.MobileUI(FakePage())
                            try:
                                group = {"id": "offline-group", "group_number": "1234567", "name": "本地群",
                                         "owner": ui.phone if owner else "other-owner", "member_details": []}
                                view = ui.build_group_settings_page(group)
                                if ui.modern_ui:
                                    app.modern_design.normalize_tree(ui, view)
                                elif ui.millennium_ui:
                                    app.millennium_design.normalize_tree(ui, view)
                                buttons = [control for control in walk(view) if isinstance(control, ft.TextButton)
                                           and control.content in ("更换群头像", "修改群名称")]
                                if not owner:
                                    self.assertEqual(buttons, [])
                                    continue
                                self.assertEqual([button.content for button in buttons], ["更换群头像", "修改群名称"])
                                pair = next(control for control in walk(view) if isinstance(control, ft.Column)
                                            and control.controls == buttons)
                                self.assertTrue(pair.tight)
                                self.assertEqual(pair.spacing, 2)
                                self.assertEqual(pair.horizontal_alignment, ft.CrossAxisAlignment.CENTER)
                                outer = next(control for control in walk(view) if isinstance(control, ft.Column)
                                             and pair in control.controls)
                                self.assertEqual(outer.spacing, 10)
                                self.assertEqual(len(outer.controls), 4)
                                self.assertTrue(inspect.iscoroutinefunction(buttons[0].on_click))
                                with patch.object(ui, "open_rename_group_dialog") as rename:
                                    buttons[1].on_click(None)
                                    rename.assert_called_once_with(group)
                            finally:
                                ui.stop()
                request.assert_not_called()
                connect.assert_not_called()


class GroupSettingsScrollTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    @staticmethod
    def group(ui, count=80, *, owner=True):
        return {
            "id": "offline-group", "group_number": "1234567", "name": "本地群",
            "owner": ui.phone if owner else "other-owner", "ai_name": "群助手",
            "member_details": [
                {"phone": f"offline-member-{index}", "nickname": f"成员 {index}", "avatar": ""}
                for index in range(count)
            ] + [{"phone": app.AI_ID, "nickname": "旧名称", "avatar": ""}],
        }

    @staticmethod
    def normalize(ui, view):
        if ui.liquid_ui:
            app.liquid_design.normalize_tree(ui, view)
        elif ui.modern_ui:
            app.modern_design.normalize_tree(ui, view)
        elif ui.millennium_ui:
            app.millennium_design.normalize_tree(ui, view)

    def test_members_are_independent_lazy_rows_with_stable_keys_in_every_theme(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                group = self.group(ui)
                view = ui.build_group_settings_page(group)
                self.normalize(ui, view)
                scroller = view._group_settings_list
                self.assertIs(view._group_settings_data, group)
                self.assertIsInstance(scroller, ft.ListView)
                self.assertTrue(scroller.build_controls_on_demand)
                self.assertIsNone(scroller.item_extent)
                self.assertEqual(scroller.scroll, ft.ScrollMode.HIDDEN)
                scrollables = [node for node in walk(view)
                               if isinstance(node, (ft.ListView, ft.Column)) and node.scroll is not None]
                self.assertEqual(scrollables, [scroller])
                rows = [node for node in scroller.controls
                        if str(node.data).startswith("group-member:")]
                self.assertEqual(len(rows), len(group["member_details"]))
                self.assertEqual([row.key for row in rows],
                                 [f"group-member:{member['phone']}" for member in group["member_details"]])
                for row in rows:
                    self.assertIsNone(row.height)
                    self.assertIsNone(row.content.height)
                    self.assertIsNone(row.gradient)
                    self.assertIsNone(row.blur)
                header = next(node for node in scroller.controls if node.key == "group-members-header")
                footer = next(node for node in scroller.controls if node.key == "group-members-footer")
                self.assertEqual(header.content.value, "群成员（80人）")
                self.assertEqual(header.bgcolor, footer.bgcolor)
                self.assertEqual(header.border_radius.top_left, 18)
                self.assertEqual(footer.border_radius.bottom_left, 18)
                self.assertEqual(header.border.bottom.style, ft.BorderStyle.NONE)
                self.assertEqual(footer.border.top.style, ft.BorderStyle.NONE)
                self.assertGreaterEqual(footer.padding.bottom, footer.border_radius.bottom_left)
                self.assertEqual(ui._group_assistant_labels[0], group["id"])
                title, subtitle, _ = ui._group_assistant_member_labels[1][0]
                self.assertEqual((title.value, subtitle.value), ("群助手", "群助手"))

    def test_liquid_members_do_not_add_backdrop_filters_and_keep_owner_permissions(self):
        glass, _, _ = app.liquid_design.native_controls()
        for owner in (True, False):
            with self.subTest(owner=owner):
                ui = self.make_ui("liquid")
                counts = []
                for count in (1, 80):
                    group = self.group(ui, count, owner=owner)
                    view = ui.build_group_settings_page(group)
                    self.normalize(ui, view)
                    counts.append(sum(isinstance(node, glass) for node in walk(view)))
                    removals = [node for node in walk(view) if isinstance(node, ft.IconButton)
                                and node.icon == ft.Icons.PERSON_REMOVE_OUTLINED]
                    self.assertEqual(len(removals), count if owner else 0)
                    switch = next(node for node in walk(view) if isinstance(node, ft.Switch))
                    self.assertEqual(switch.disabled, not owner)
                    if owner:
                        self.assertEqual((removals[0].width, removals[0].height), (38, 38))
                        self.assertEqual(removals[0].tooltip, "移出群聊")
                        with patch.object(ui, "confirm_kick_member") as kicked:
                            removals[-1].on_click(None)
                        kicked.assert_called_once_with(group, group["member_details"][count - 1])
                self.assertGreater(counts[0], 0)
                self.assertEqual(counts[0], counts[1])
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
