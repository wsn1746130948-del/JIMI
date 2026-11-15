# 测试阅读说明：本文件覆盖“加好友、加群和建群弹窗布局”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline contact-dialog layout, draft and submission regressions."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, walk


class ContactDialogLayoutTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def dialog(self, ui):
        return ui.page._dialogs.controls[-1]

    def test_empty_requests_do_not_reserve_a_fixed_friend_list_viewport(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui._floating_dialog_ready = True
                ui.open_add_friend_dialog()
                dialog = self.dialog(ui)
                self.assertTrue(dialog.floating_actions)
                self.assertEqual(dialog.glass_enabled, style == "liquid")
                self.assertTrue(dialog.scrollable)
                columns = [node for node in walk(dialog.content) if isinstance(node, ft.Column)]
                self.assertTrue(all(node.height is None and node.scroll is None for node in columns))
                self.assertIn("暂无待处理的好友或入群申请", [node.value for node in walk(dialog.content)
                              if isinstance(node, ft.Text)])
                ui._friend_requests = [dict(id="request-1", kind="friend", phone="13812345678",
                                           nickname="离线申请人")]
                ui._refresh_friend_requests_dialog()
                self.assertTrue(any("离线申请人" in str(node.value) for node in walk(dialog.content)
                                    if isinstance(node, ft.Text)))
                viewport = next(node for node in walk(dialog.content) if isinstance(node, ft.ListView))
                height = viewport.height
                ui._friend_requests *= 70
                ui._refresh_friend_requests_dialog()
                self.assertIs(viewport, next(node for node in walk(dialog.content) if isinstance(node, ft.ListView)))
                self.assertEqual(viewport.height, height)
                self.assertEqual(len(viewport.controls), 70)
                self.assertIs(self.dialog(ui), dialog)

    def test_create_group_retains_selection_and_draft_through_keyboard_metrics(self):
        async def scenario():
            ui = self.make_ui()
            ui._floating_dialog_ready = True
            ui.friends *= 12
            ui.open_create_group_dialog()
            dialog = self.dialog(ui)
            field = next(node for node in walk(dialog.content) if isinstance(node, ft.TextField))
            boxes = [node for node in walk(dialog.content) if isinstance(node, ft.Checkbox)]
            row = next(node for node in walk(dialog.content) if isinstance(node, ft.Container)
                       and node.on_click is not None)
            row.on_click(None)
            field.value = "保留的群聊草稿"
            for bottom in (20, 80, 160, 260, 180, 0):
                ui._handle_page_media_change(SimpleNamespace(view_insets=SimpleNamespace(bottom=bottom)))
            self.assertIs(self.dialog(ui), dialog)
            self.assertEqual(field.value, "保留的群聊草稿")
            self.assertTrue(boxes[0].value)
            chooser = next(node for node in walk(dialog.content) if isinstance(node, ft.ListView))
            self.assertEqual(chooser.height, 192)
            self.assertTrue(chooser.build_controls_on_demand)
            self.assertTrue(dialog.floating_actions)
            with patch.object(ui, "call_api", AsyncMock(return_value={})) as request, \
                    patch.object(ui, "refresh_contacts", AsyncMock()), \
                    patch.object(ui, "show_snack"), patch.object(ui, "show_primary"):
                await dialog.actions[-1].on_click(None)
                await dialog.actions[-1].on_click(None)
            request.assert_awaited_once_with(ui.api.create_group, ui.phone,
                                           "保留的群聊草稿", [ui.friends[0]["phone"]])
        asyncio.run(scenario())

    def test_rename_and_invite_opt_in_without_changing_other_dialogs(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui._floating_dialog_ready = True
                ui.groups[0]["owner"] = ui.phone
                ui.open_rename_group_dialog(ui.groups[0])
                rename = self.dialog(ui)
                self.assertTrue(rename.floating_actions)
                field = next(node for node in walk(rename.content) if isinstance(node, ft.TextField))
                self.assertEqual(field.value, ui.groups[0]["name"])
                ui.close_dialog()
                ui.open_group_invite_dialog(dict(ui.groups[0], members=[ui.phone]))
                invite = self.dialog(ui)
                self.assertTrue(invite.floating_actions)
                self.assertTrue(invite.scrollable)
                self.assertTrue(any(isinstance(node, ft.Checkbox) for node in walk(invite.content)))
                ui.close_dialog()
                other = ui.show_dialog("其他功能", ft.Text("保持原有弹窗"))
                if style == "liquid":
                    self.assertFalse(other.floating_actions)
                else:
                    self.assertIs(type(other), ft.AlertDialog)

    def test_older_native_preview_retains_compatible_plain_dialog(self):
        ui = self.make_ui("legacy")
        ui.open_add_friend_dialog()
        dialog = self.dialog(ui)
        self.assertIs(type(dialog), ft.AlertDialog)
        self.assertTrue(dialog.scrollable)
        chooser = next(node for node in walk(dialog.content) if isinstance(node, ft.ListView))
        self.assertEqual(chooser.height, 28)

    def test_motion_handshake_gates_new_layout_without_loading_glass_for_plain_ui(self):
        ui = self.make_ui("legacy")
        service = SimpleNamespace(motion_capabilities=AsyncMock(return_value={
            "scene_snapshot_motion": True, "floating_dialog_actions": True}))
        with patch.object(ui, "_motion_service", return_value=service):
            asyncio.run(ui.prepare_page_motion())
        self.assertTrue(ui._floating_dialog_ready)
        self.assertFalse(ui._liquid_ready)
        ui.open_create_group_dialog()
        self.assertTrue(self.dialog(ui).floating_actions)
        self.assertFalse(self.dialog(ui).glass_enabled)

    def test_typing_a_group_number_does_not_serialize_the_whole_page(self):
        ui = self.make_ui()
        ui._floating_dialog_ready = True
        ui.open_add_friend_dialog()
        dialog = self.dialog(ui)
        group_mode = next(node for node in walk(dialog.content)
                          if isinstance(node, ft.TextButton) and node.data == "group")
        group_mode.on_click(SimpleNamespace(control=group_mode))
        field = next(node for node in walk(dialog.content) if isinstance(node, ft.TextField))
        updates = ui.page.update_count
        for value in ("1", "12", "123", "1234", "12345", "123456", "1234567"):
            field.value = value
            field.on_change(SimpleNamespace(control=field))
        self.assertEqual(ui.page.update_count, updates)
        self.assertEqual(field.value, "1234567")


if __name__ == "__main__":
    unittest.main()
