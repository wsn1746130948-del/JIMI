# 测试阅读说明：本文件覆盖“手机群助手配置及消息交接”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Managed group AI must never bill or invoke an ordinary member's local model."""

from types import MethodType
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_ui_versions as support
import test_plus_mobile as plus_support
import jimitalk_phone as app
import build_apk


class GroupAssistantMobileTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui
    configured = plus_support.PlusMobileTests.configured

    def room(self, ui, *, managed=True):
        group = {"id": "fixture-group", "name": "群聊", "owner": "another-owner",
                 "ai_name": "米团", "ai_mode": "chat", "ai_enabled": True,
                 "member_details": [{"phone": app.AI_ID, "nickname": "过时的名称"}]}
        if managed:
            group["ai_managed"] = True
        ui.active_group_info = group
        ui.active_chat = {"type": "group", "id": group["id"], "raw": group}
        return group

    def test_custom_mentions_reach_server_but_legacy_servers_keep_the_local_protocol(self):
        ui = self.make_ui("legacy", seeded=True)
        self.room(ui)
        mentions, prompt = ui.resolve_mentions("@米团 这道题怎么解？")
        self.assertEqual(mentions, [app.AI_ID])
        self.assertEqual(prompt, "这道题怎么解？")
        self.assertEqual(ui._group_member_details()[0]["nickname"], "米团")
        self.assertEqual(ui._chat_display_name(ui._group_member_details()[0]), "米团")
        self.room(ui, managed=False)
        mentions, prompt = ui.resolve_mentions("@米团 老服务端")
        self.assertEqual(mentions, [])
        self.assertEqual(prompt, "老服务端")

    def test_nickname_prefix_and_deleted_mention_never_wake_or_bill_the_assistant(self):
        ui = self.make_ui("legacy", seeded=True)
        group = self.room(ui)
        group["ai_name"] = "小"
        group["member_details"].append({"phone": "friend", "nickname": "小王"})
        mentions, prompt = ui.resolve_mentions("@小王 你好")
        self.assertEqual(mentions, ["friend"])
        self.assertIsNone(prompt)
        ui.pending_mentions.add(app.AI_ID)
        self.assertEqual(ui.resolve_mentions("已删除助手的@文字"), ([], None))

    async def test_late_member_fetch_cannot_overwrite_the_next_groups_assistant(self):
        ui = self.make_ui("legacy", seeded=True)
        group = self.room(ui)
        ui.open_mention_dialog = Mock()

        async def late(*args):
            ui.chat_epoch += 1
            ui.active_chat = {"type": "group", "id": "other-group"}
            ui.active_group_info = {"id": "other-group", "ai_name": "另一个助手"}
            return {"group": group}

        ui.call_api = late
        await ui.load_group_for_mentions()
        self.assertEqual(ui._group_assistant_name(), "另一个助手")
        ui.open_mention_dialog.assert_not_called()

    async def test_non_plus_member_with_zero_personal_quota_can_ask_owners_assistant(self):
        ui, _ = self.configured(limit=0)
        self.room(ui)
        ui.chat_input = app.ft.TextField(value="@米团 请帮忙")
        ui.page.attach(ui.chat_input)
        ui._publish_outgoing = Mock()
        ui._confirm_outgoing = Mock()
        ui.load_chat_messages = AsyncMock()
        ui._scroll_chat_to_latest = AsyncMock()
        ui.show_chat_error = Mock()
        ui._assert_plus_quota = Mock(side_effect=AssertionError("Member quota must not be checked"))
        sent = []

        def send(client, *args):
            sent.append(args)
            return {"status": "success", "group_ai_handled": True}

        ui.api.send_message = MethodType(send, ui.api)
        ui.api.group_ai_begin = Mock(side_effect=AssertionError("No client inference"))
        with patch.object(app, "run_desktop_ai") as infer:
            await ui.send_chat_message()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][7], [app.AI_ID])
        ui.show_chat_error.assert_not_called()
        ui._assert_plus_quota.assert_not_called()
        ui.api.group_ai_begin.assert_not_called()
        infer.assert_not_called()
        self.assertEqual(ui._plus_quota_state()["used"], 0)

    async def test_normal_chat_message_does_not_start_client_ai_in_listening_mode(self):
        ui = self.make_ui("legacy", seeded=True)
        self.room(ui)
        ui.chat_input = app.ft.TextField(value="大家晚安")
        ui.page.attach(ui.chat_input)
        ui._publish_outgoing = Mock()
        ui._confirm_outgoing = Mock()
        ui.load_chat_messages = AsyncMock()
        ui._scroll_chat_to_latest = AsyncMock()
        ui.api.send_message = MethodType(lambda client, *args: {"group_ai_handled": True}, ui.api)
        with patch.object(ui, "_run_ai") as infer:
            await ui.send_chat_message()
        infer.assert_not_called()

    def test_saved_name_updates_current_room_labels_and_contact_cache_without_reopening_page(self):
        ui = self.make_ui("legacy", seeded=True)
        group = self.room(ui)
        ui.groups = [dict(group)]
        title, description = app.ft.Text("米团"), app.ft.Text("旧说明")
        ui._group_assistant_labels = (group["id"], title, description)
        ui.render_chat_messages = Mock()
        ui.render_contact_list = Mock()
        ui._queue_cache = Mock()
        ui.show_secondary = Mock()
        revision = ui._group_settings_revision
        with patch.object(app.compose_design, "sync"):
            ui._apply_group_assistant_settings(group, dict(group, ai_name="米喵", ai_mode="single"))
        self.assertEqual(ui._group_assistant_name(), "米喵")
        self.assertEqual(ui.groups[0]["ai_name"], "米喵")
        self.assertEqual(ui.active_chat["raw"]["ai_name"], "米喵")
        self.assertEqual(title.value, "米喵")
        self.assertGreater(ui._group_settings_revision, revision)
        ui._queue_cache.assert_called_once()
        ui.show_secondary.assert_not_called()

    def test_rename_updates_all_assistant_labels_in_the_existing_group_settings_page(self):
        ui = self.make_ui("legacy", seeded=True)
        group = self.room(ui)
        view = ui.build_group_settings_page(group)
        self.assertIn("米团", support.labels(view))
        ui.render_chat_messages = Mock()
        ui.render_contact_list = Mock()
        ui._queue_cache = Mock()
        with patch.object(app.compose_design, "sync"):
            ui._apply_group_assistant_settings(group, dict(group, ai_name="米喵"))
        self.assertNotIn("米团", support.labels(view))
        self.assertNotIn("过时的名称", support.labels(view))
        self.assertGreaterEqual(support.labels(view).count("米喵"), 3)

    def test_departure_notice_is_a_centered_system_notice_without_an_ai_avatar_or_bubble(self):
        ui = self.make_ui("legacy", seeded=True)
        notice = "米团先走啦，再次 @米团 可以继续聊天"
        view = ui.build_message_bubble({"type": "system", "sender": "__system__", "msg": notice})
        self.assertEqual(support.labels(view), [notice])
        self.assertEqual(view.alignment, app.ft.Alignment.CENTER)
        self.assertFalse(any(isinstance(item, (app.ft.Image, app.ft.GestureDetector))
                             for item in support.walk(view)))

    def test_ui_payload_is_required_and_server_scheduler_is_excluded_from_mobile_package(self):
        self.assertIn("jimi_group_assistant_ui.py", build_apk.REQUIRED_APP_FILES)
        from pathlib import Path
        import tomllib
        config = tomllib.loads((Path(app.__file__).parent / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn("jimi_group_assistant.py", config["tool"]["flet"]["app"]["exclude"])
        self.assertIn("jimi_group_assistant.py", config["tool"]["flet"]["cleanup"]["app_files"])


if __name__ == "__main__":
    unittest.main()
