# 测试阅读说明：本文件覆盖“详情页焦点、输入法及刷新生命周期”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline focus and retained group-details refresh regressions."""

import asyncio
import copy
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, labels


class DetailFocusRefreshTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def group(self, ui, group_id="offline-group"):
        return {
            "id": group_id, "group_number": "1234567", "name": "本地群",
            "owner": ui.phone, "ai_enabled": True, "ai_name": "小基米",
            "members": [ui.phone, "13900000000"],
            "member_details": [
                {"phone": ui.phone, "nickname": "本人", "avatar": ""},
                {"phone": "13900000000", "nickname": "朋友", "avatar": ""},
            ],
        }

    def opened(self, style="legacy"):
        ui = self.make_ui(style)
        group = self.group(ui)
        ui.open_chat(group, True)
        ui._secondary_stack[-1]["ready"].set()
        ui.open_group_settings(group)
        return ui, group, ui._secondary_stack[-1]

    async def test_covered_composer_keeps_draft_without_focus_or_late_mentions(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                group = self.group(ui)
                ui.open_chat(group, True)
                ui._secondary_stack[-1]["ready"].set()
                field = ui.chat_input
                field.value = "还没发送的草稿"
                field.selection = ft.TextSelection(base_offset=2, extent_offset=4)
                selection = field.selection
                with patch.object(field, "focus", new=AsyncMock()) as focus:
                    ui.open_group_settings(group)
                    self.assertFalse(field.can_request_focus)
                    await ui._insert_group_mention(group["member_details"][1])
                    self.assertEqual(field.value, "还没发送的草稿")
                    self.assertEqual(field.selection, selection)
                    self.assertEqual(ui.pending_mentions, set())
                    self.assertIs(ui.chat_input, field)
                    focus.assert_not_awaited()
                    ui._pop_secondary_now()
                    self.assertTrue(field.can_request_focus)
                    focus.assert_not_awaited()
                    ui.open_user_profile(ui.friends[0])
                    self.assertFalse(field.can_request_focus)
                    ui._pop_secondary_now()
                    self.assertTrue(field.can_request_focus)
                    self.assertIs(ui.chat_input, field)
                    self.assertEqual(field.value, "还没发送的草稿")
                    focus.assert_not_awaited()
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    async def test_closing_chat_rejects_a_delayed_mention(self):
        ui = self.make_ui("legacy")
        group = self.group(ui)
        ui.open_chat(group, True)
        ui.chat_input.value = "保留"
        ui._secondary_stack[-1]["closing"] = True
        with patch.object(ui.chat_input, "focus", new=AsyncMock()) as focus:
            await ui._insert_group_mention(group["member_details"][1])
        self.assertEqual(ui.chat_input.value, "保留")
        self.assertFalse(ui.pending_mentions)
        focus.assert_not_awaited()

    async def test_identical_group_response_does_not_rebuild_or_replace_opening_page(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui, group, entry = self.opened(style)
                body, view = entry["body"].content, entry["group_settings_view"]
                self.assertFalse(entry["ready"].is_set())
                ui.call_api = AsyncMock(return_value={"group": copy.deepcopy(group)})
                with patch.object(ui, "build_group_settings_page") as build, \
                        patch.object(ui, "show_secondary") as replace:
                    await asyncio.wait_for(ui.fetch_group_settings(group, entry,
                        ui._group_settings_revision), 1)
                build.assert_not_called()
                replace.assert_not_called()
                self.assertIs(entry["body"].content, body)
                self.assertIs(entry["group_settings_view"], view)

    async def test_changed_response_waits_for_entry_then_preserves_root_and_scroll_identity(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui, group, entry = self.opened(style)
                body, view = entry["body"].content, entry["group_settings_view"]
                scroll = view._group_settings_list
                old_controls = scroll.controls
                changed = copy.deepcopy(group)
                changed["name"] = "更新后的群名"
                changed["member_details"].append({"phone": "13700000000", "nickname": "新成员"})
                ui.call_api = AsyncMock(return_value={"group": changed})
                with patch.object(ui, "show_secondary") as replace, \
                        patch.object(ui, "build_group_settings_page", wraps=ui.build_group_settings_page) as build:
                    pending = asyncio.create_task(ui.fetch_group_settings(group, entry,
                        ui._group_settings_revision))
                    await asyncio.sleep(0)
                    self.assertFalse(pending.done())
                    build.assert_not_called()
                    self.assertIs(scroll.controls, old_controls)
                    entry["ready"].set()
                    await asyncio.wait_for(pending, 2)
                replace.assert_not_called()
                self.assertIs(entry["body"].content, body)
                self.assertIs(entry["group_settings_view"], view)
                self.assertIs(view._group_settings_list, scroll)
                self.assertIsNot(scroll.controls, old_controls)
                self.assertIn("更新后的群名", labels(scroll))
                self.assertIn("新成员", labels(scroll))
                self.assertFalse(ui.chat_input.can_request_focus)

    async def test_late_response_or_error_cannot_replace_another_group_or_show_stale_error(self):
        for failure in (False, True):
            with self.subTest(failure=failure):
                ui, group, entry = self.opened()
                entry["ready"].set()
                started, release = asyncio.Event(), asyncio.Event()

                async def response(*_, **__):
                    started.set()
                    await release.wait()
                    if failure:
                        raise app.ApiError("旧群请求失败")
                    return {"group": dict(group, name="迟到的群名")}

                ui.call_api = AsyncMock(side_effect=response)
                pending = asyncio.create_task(ui.fetch_group_settings(group, entry,
                    ui._group_settings_revision))
                await asyncio.wait_for(started.wait(), 1)
                ui._pop_secondary_now()
                another = self.group(ui, "another-group")
                ui.open_group_settings(another)
                current = ui._secondary_stack[-1]
                ui.show_snack = Mock()
                with patch.object(ui, "show_secondary") as replace, \
                        patch.object(ui, "build_group_settings_page") as build:
                    release.set()
                    await asyncio.wait_for(pending, 1)
                replace.assert_not_called()
                build.assert_not_called()
                ui.show_snack.assert_not_called()
                self.assertIs(ui._secondary_stack[-1], current)
                self.assertEqual(current["group_settings_data"]["id"], "another-group")


if __name__ == "__main__":
    unittest.main()
