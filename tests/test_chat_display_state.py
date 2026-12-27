"""离线验证气泡快照、分享路由，以及添加好友/入群弹窗的请求归属。"""

from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import test_ui_versions as support
from jimi_chat_bubbles import message_snapshot, share_preview
from jimi_contact_requests import AddContactDialog


class BubbleSnapshotTests(unittest.TestCase):
    def test_plain_text_needs_no_serialization_and_keeps_previous_values(self):
        message = dict(id="1", msg="你好", type="text", created_at=1, avatar=None)
        with patch("jimi_chat_bubbles.json.dumps", side_effect=AssertionError("unexpected serialization")):
            first = message_snapshot(message)
            self.assertEqual(first, message_snapshot(dict(reversed(list(message.items())))))
            message["msg"] = "改动"
            self.assertNotEqual(first, message_snapshot(message))
        # Python 会把 True、1 和 1.0 判等，接收的 JSON 却不同。
        self.assertNotEqual(message_snapshot({"v": 1}), message_snapshot({"v": True}))
        self.assertNotEqual(message_snapshot({"v": 1}), message_snapshot({"v": 1.0}))

    def test_nested_share_changed_in_place_invalidates_cache(self):
        message = dict(type="share", share_data={"title": "标题", "items": ["a"]})
        previous = message_snapshot(message)
        message["share_data"]["items"].append("b")
        self.assertNotEqual(previous, message_snapshot(message))

    def test_only_valid_identifiers_route_to_internal_pages(self):
        for payload, kind in [
            ({"kind": "function", "function_id": "focus-clock"}, "function"),
            ({"kind": "function", "function_id": "../x"}, "url"),
            ({"kind": "oxygen_post", "post_id": 99}, "oxygen_post"),
            ({"kind": "oxygen_post", "post_id": "01"}, "url"),
            ({"kind": "anime_subject"}, "anime_subject"),
            ({"url": "https://example.invalid/"}, "url"),
        ]:
            with self.subTest(payload=payload):
                self.assertEqual(share_preview(payload).kind, kind)


class ChatDisplayStateTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    def fixture(self):
        ui = self.make_ui("legacy", seeded=True)
        ui._friend_requests_scope = ui._cache_scope()
        ui._friend_requests = [
            dict(id=3, kind="friend", phone="offline", nickname="离线"),
            dict(id=3, kind="group", group_name="测试群", group_number="1000001"),
        ]
        dialog = AddContactDialog(ui, support.app.ApiError)
        dialog.show()
        return ui, dialog

    async def test_request_ids_scoped_by_kind_and_refresh_does_not_double_submit(self):
        ui, dialog = self.fixture()
        accept = dialog.pending_list.controls[0].controls[1].controls[0]

        async def refresh_during_request(*args):
            ui._refresh_friend_requests_dialog()
            waiting = dialog.pending_list.controls[0].controls[1].controls[0]
            self.assertTrue(waiting.disabled)
            self.assertFalse(dialog.pending_list.controls[1].controls[1].controls[0].disabled)
            await waiting.on_click(SimpleNamespace(control=waiting))
            return {"state": "accepted"}

        with patch.object(ui, "call_api", AsyncMock(side_effect=refresh_during_request)) as api:
            await accept.on_click(SimpleNamespace(control=accept))
        api.assert_awaited_once_with(ui.api.post, "/api/respond_friend_request", {
            "phone": ui.phone, "request_id": 3, "decision": "accept",
        })
        self.assertEqual([r["kind"] for r in ui.pending_friend_requests()], ["group"])
        self.assertEqual(ui.friends[-1]["phone"], "offline")
        self.assertFalse(dialog.row_busy)

    async def test_group_lookup_cannot_update_reopened_dialog(self):
        ui, old = self.fixture()
        old.mode = "group"
        old.field.value = "1000001"

        async def reopen(*args):
            ui.close_dialog()
            ui.open_add_friend_dialog()
            return {"group": {"group_number": old.field.value}}

        with patch.object(ui, "call_api", AsyncMock(side_effect=reopen)) as api:
            await old.confirm()
        api.assert_awaited_once()
        self.assertFalse(old.current_dialog())
        self.assertIsNone(old.group_preview.content)

    async def test_accepted_group_replaces_in_place_and_keeps_same_id_friend_request(self):
        ui, dialog = self.fixture()
        ui.groups = [{"id": "other"}, {"id": "22", "name": "旧群名"}]
        accept = dialog.pending_list.controls[1].controls[1].controls[0]
        updated = {"id": 22, "name": "新群名"}
        with patch.object(ui, "call_api", AsyncMock(return_value={"group": updated})) as api:
            await accept.on_click(SimpleNamespace(control=accept))
        api.assert_awaited_once_with(ui.api.post, "/api/respond_group_request", {
            "phone": ui.phone, "request_id": 3, "decision": "accept",
        })
        self.assertEqual(ui.groups, [{"id": "other"}, updated])
        self.assertEqual([r["kind"] for r in ui.pending_friend_requests()], ["friend"])

    async def test_account_switch_before_response_keeps_new_account_untouched(self):
        ui, dialog = self.fixture()
        accept = dialog.pending_list.controls[0].controls[1].controls[0]
        previous_friends = list(ui.friends)

        async def switch_account(*args):
            scope.return_value = "new-scope"
            return {"state": "accepted"}

        with patch.object(ui, "_cache_scope", return_value=dialog.scope) as scope, \
                patch.object(ui, "call_api", AsyncMock(side_effect=switch_account)) as api, \
                patch.object(ui, "_queue_cache") as queue:
            await accept.on_click(SimpleNamespace(control=accept))
            api.assert_awaited_once()
            queue.assert_not_called()
        self.assertEqual(ui.friends, previous_friends)

    async def test_retry_preserves_snapshot_even_after_changing_chats(self):
        ui = self.make_ui("legacy", seeded=True)
        ui.active_chat = {"type": "friend", "id": "original"}
        message = dict(id="x", sender=ui.phone, type="text", msg="旧消息", _send_state="failed")
        row = ui.build_message_bubble(message)
        button = next(c for c in support.walk(row) if getattr(c, "tooltip", None) == "发送失败，点击重试")
        ui.active_chat["id"] = "other"
        message["msg"] = "编辑"
        with patch.object(ui, "retry_outgoing", AsyncMock()) as retry:
            await button.on_click(None)
        submitted, chat = retry.await_args.args
        self.assertEqual(submitted["msg"], "旧消息")
        self.assertEqual(chat["id"], "original")
