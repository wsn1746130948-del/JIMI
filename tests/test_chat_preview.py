# 测试阅读说明：本文件覆盖“本地首屏聊天缓存和异步补齐”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline first-screen history, persistence and hydration race regressions."""

import asyncio
import json
import sqlite3
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_ui_versions as support
import test_chat_history_budget as history_support


class ChatPreviewStoreTests(unittest.TestCase):
    setUp = support.UIVersionTests.setUp

    @staticmethod
    def history(count=150, text="saved"):
        return {"messages": [dict(id=f"saved-{i}", sender="peer", type="text", msg=text)
                             for i in range(count)], "next_index": count + 17}

    def test_large_history_has_small_durable_preview_without_truncating_history(self):
        store = support.app.LocalStore()
        value = self.history(600, "x" * 2000)
        self.assertGreater(len(json.dumps(value)), 1024 * 1024)
        store.write_cache("scope", "chat:group:room", json.dumps(value), 41)
        # A fresh store models reopening the app, not merely a memory cache hit.
        reopened = support.app.LocalStore()
        preview = reopened.read_chat_preview("scope", "chat:group:room")
        self.assertEqual(preview["messages"], value["messages"][-30:])
        self.assertTrue(preview["_partial"])
        self.assertEqual(preview["_history_count"], 600)
        self.assertEqual(preview["next_index"], 617)
        self.assertEqual(preview["_revision"], 41)
        self.assertEqual(reopened.read_cache("scope", "chat:group:room"), value)

    def test_older_write_cannot_replace_current_history_or_preview(self):
        store = support.app.LocalStore()
        current, stale = self.history(80, "current"), self.history(60, "stale")
        store.write_cache("scope", "chat:friend:peer", json.dumps(current), 20)
        store.write_cache("scope", "chat:friend:peer", json.dumps(stale), 10)
        self.assertEqual(store.read_cache("scope", "chat:friend:peer"), current)
        preview = store.read_chat_preview("scope", "chat:friend:peer")
        self.assertEqual(preview["messages"], current["messages"][-30:])
        self.assertEqual(preview["_revision"], 20)

    def test_partial_preview_is_never_accepted_as_authoritative_history(self):
        store, value = support.app.LocalStore(), self.history()
        name = "chat:friend:peer"
        store.write_cache("scope", name, json.dumps(value), 1)
        preview = store.read_chat_preview("scope", name)
        with self.assertRaises(ValueError):
            store.write_cache("scope", name, json.dumps(preview), 2)
        self.assertEqual(store.read_cache("scope", name), value)
        self.assertEqual(store.read_chat_preview("scope", name)["_revision"], 1)

    def test_legacy_backfill_preserves_existing_payload_and_revision(self):
        store, value = support.app.LocalStore(), self.history()
        name, payload = "chat:friend:legacy", json.dumps(value)
        db = store._cache_db()
        try:
            with db:
                db.execute("INSERT INTO cache VALUES (?, ?, ?, ?)", ("scope", name, payload, 97))
        finally:
            db.close()
        preview = store.read_chat_preview("scope", name)
        self.assertEqual(preview["messages"], value["messages"][-30:])
        self.assertEqual(preview["_revision"], 97)
        db = store._cache_db()
        try:
            self.assertEqual(db.execute("SELECT payload, revision FROM cache WHERE scope=? AND name=?",
                                        ("scope", name)).fetchone(), (payload, 97))
        finally:
            db.close()

    def test_account_scopes_and_empty_history_remain_distinct(self):
        store = support.app.LocalStore()
        name = "chat:group:same-room"
        store.write_cache("account-a", name, json.dumps(self.history(1, "a")), 1)
        store.write_cache("account-b", name, json.dumps(self.history(0)), 2)
        self.assertEqual(store.read_chat_preview("account-a", name)["messages"][0]["msg"], "a")
        empty = store.read_chat_preview("account-b", name)
        self.assertEqual(empty["messages"], [])
        self.assertFalse(empty["_partial"])
        self.assertEqual(empty["next_index"], 17)


class ChatPreviewHydrationTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui
    flush_writes = history_support.ChatHistoryBudgetTests.flush_writes
    blocked_cache_read = history_support.ChatHistoryBudgetTests.blocked_cache_read
    confirmed = history_support.ChatHistoryBudgetTests.confirmed

    def prepared(self, *, style="legacy", group=False, failed=False):
        ui = self.make_ui(style, seeded=True)
        ui.performance_mode = False
        if style == "liquid":
            ui.ui_version, ui._liquid_ready = "liquid", True
            ui.palette = ui._make_palette()
        item = ui.groups[0] if group else ui.friends[0]
        chat = {"type": "group" if group else "friend",
                "id": str(item["id"] if group else item["phone"])}
        records = [dict(id=f"saved-{i}", sender=chat["id"], type="text", msg=f"消息 {i}")
                   for i in range(120)]
        if failed:
            records[-1].update(sender=ui.phone, client_message_id="failed-id", _send_state="failed")
        scope, name = ui._cache_scope(), ui._chat_cache_key(chat)
        ui.store.write_cache(scope, name, json.dumps({"messages": records, "next_index": 120}), 1)
        ui._performance.remember_chat(scope, name, ui.store.read_chat_preview(scope, name))
        ui._native_scene_motion = True
        ui._mount_scene_host()
        return ui, item, records, scope, name

    async def test_warm_friend_and_group_open_immediately_in_all_themes_with_mode_off(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            for group in (False, True):
                with self.subTest(style=style, group=group):
                    ui, item, records, scope, name = self.prepared(style=style, group=group)
                    with patch.object(ui.store, "read_cache") as full, \
                            patch.object(ui.store, "read_chat_preview") as preview:
                        ui.open_chat(item, group)
                    full.assert_not_called()
                    preview.assert_not_called()
                    self.assertEqual(ui.chat_messages, records[-30:])
                    self.assertNotIn("正在读取本地聊天记录", support.labels(ui.chat_list))
                    self.assertIsNotNone(ui._chat_cache_loading)
                    before = tuple(control for control in ui.chat_list.controls if control.key)
                    ui._secondary_stack[-1]["ready"].set()
                    self.assertTrue(await ui._load_chat_cache(ui.chat_epoch, ui._chat_cache_loading))
                    self.assertEqual(ui.chat_messages, records)
                    self.assertEqual(tuple(control for control in ui.chat_list.controls if control.key), before)
                    self.assertEqual(len(ui.store.read_cache(scope, name)["messages"]), 120)

    async def test_send_while_preview_is_visible_keeps_older_history(self):
        ui, item, records, scope, name = self.prepared(group=True)
        ui.open_chat(item, True)
        ui._secondary_stack[-1]["ready"].set()
        loading, epoch = ui._chat_cache_loading, ui.chat_epoch
        read, started, release = self.blocked_cache_read(ui)
        with patch.object(ui.store, "read_cache", side_effect=read):
            pending = asyncio.create_task(ui._load_chat_cache(epoch, loading))
            await asyncio.wait_for(started.wait(), 2)
            outgoing, chat = ui._new_outgoing("发送新消息"), dict(ui.active_chat)
            ui._publish_outgoing(chat, scope, outgoing)
            ui._confirm_outgoing(self.confirmed(outgoing), outgoing, chat, scope)
            self.assertTrue(loading["dirty"])
            self.assertFalse(any(task[0].__name__ == "_write_local_cache" for task in ui.page.scheduled))
            release.set()
            self.assertTrue(await asyncio.wait_for(pending, 2))
        await self.flush_writes(ui)
        saved = ui.store.read_cache(scope, name)["messages"]
        self.assertEqual(saved[:-1], records)
        self.assertEqual(saved[-1]["id"], "confirmed")
        self.assertEqual(ui.store.read_chat_preview(scope, name)["messages"][-1]["id"], "confirmed")

    async def test_send_then_reopen_before_hydration_keeps_visible_keys_and_all_history(self):
        for group in (False, True):
            with self.subTest(group=group):
                ui, item, records, scope, name = self.prepared(group=group)
                ui.open_chat(item, group)
                ui._secondary_stack[-1]["ready"].set()
                chat = dict(ui.active_chat)
                outgoing = ui._new_outgoing("立即发送后返回")
                ui._publish_outgoing(chat, scope, outgoing)
                ui._confirm_outgoing(self.confirmed(outgoing), outgoing, chat, scope)
                self.assertEqual(ui.chat_messages[-1]["id"], "confirmed")
                ui._pop_secondary_now()
                with patch.object(ui.store, "read_cache") as disk:
                    ui.open_chat(item, group)
                disk.assert_not_called()
                self.assertEqual(ui.chat_messages[-1]["id"], "confirmed")
                visible = tuple(control for control in ui.chat_list.controls if control.key)
                keys = [control.key for control in visible]
                self.assertIn("chat-message-confirmed-120", keys)
                self.assertIn("chat-message-saved-119-119", keys)
                ui._secondary_stack[-1]["ready"].set()
                self.assertTrue(await ui._load_chat_cache(ui.chat_epoch, ui._chat_cache_loading))
                hydrated = tuple(control for control in ui.chat_list.controls if control.key)
                self.assertEqual([control.key for control in hydrated], keys)
                self.assertTrue(all(new is old for new, old in zip(hydrated, visible)))
                await self.flush_writes(ui)
                saved = ui.store.read_cache(scope, name)["messages"]
                self.assertEqual(saved[:-1], records)
                self.assertEqual(saved[-1]["id"], "confirmed")

    async def test_complete_memory_hit_does_not_read_disk_or_reencode_the_preview(self):
        ui, item, records, scope, name = self.prepared()
        value = {"messages": records[:3], "next_index": 3}
        ui.store.write_cache(scope, name, json.dumps(value), 2)
        ui._performance.remember_chat(scope, name, value)
        with patch.object(ui.store, "read_cache") as history, \
                patch.object(ui.store, "read_chat_preview") as preview, \
                patch.object(ui._performance, "remember_chat") as remember:
            ui.open_chat(item, False)
        history.assert_not_called()
        preview.assert_not_called()
        remember.assert_not_called()
        self.assertEqual(ui.chat_messages, value["messages"])
        self.assertIsNone(ui._chat_cache_loading)

    async def test_deleted_failed_preview_message_is_not_restored_by_full_history(self):
        ui, item, records, scope, name = self.prepared(failed=True)
        ui.open_chat(item, False)
        ui._secondary_stack[-1]["ready"].set()
        loading, epoch = ui._chat_cache_loading, ui.chat_epoch
        with patch.object(support.ft.HapticFeedback, "medium_impact", new=AsyncMock()):
            await ui.open_message_actions(dict(ui.chat_messages[-1]), dict(ui.active_chat))
        action = next(node for node in support.walk(ui.page._dialogs)
                      if isinstance(node, support.ft.ListTile) and node.title.value == "删除")
        action.on_click(None)
        self.assertNotIn("saved-119", [record["id"] for record in ui.chat_messages])
        self.assertTrue(await ui._load_chat_cache(epoch, loading))
        await self.flush_writes(ui)
        self.assertEqual(ui.chat_messages, records[:-1])
        self.assertEqual(ui.store.read_cache(scope, name)["messages"], records[:-1])
        self.assertEqual(ui.store.read_chat_preview(scope, name)["messages"], records[-31:-1])

    async def test_recall_before_hydration_survives_background_merge(self):
        ui, item, records, scope, name = self.prepared()
        records[-1]["sender"] = ui.phone
        ui.store.write_cache(scope, name, json.dumps({"messages": records, "next_index": 120}), 2)
        ui._performance.remember_chat(scope, name, ui.store.read_chat_preview(scope, name))
        ui.open_chat(item, False)
        ui._secondary_stack[-1]["ready"].set()
        loading, epoch = ui._chat_cache_loading, ui.chat_epoch
        recalled = dict(records[-1], type="recalled", msg="")
        ui.call_api = AsyncMock(return_value={"message": recalled})
        await ui.recall_chat_message(dict(ui.chat_messages[-1]), dict(ui.active_chat))
        self.assertTrue(await ui._load_chat_cache(epoch, loading))
        await self.flush_writes(ui)
        saved = ui.store.read_cache(scope, name)["messages"]
        self.assertEqual(saved[:-1], records[:-1])
        self.assertEqual(saved[-1], recalled)

    async def test_recall_after_closing_cannot_replace_unread_history_with_preview(self):
        ui, item, records, scope, name = self.prepared()
        records[-1]["sender"] = ui.phone
        ui.store.write_cache(scope, name, json.dumps({"messages": records, "next_index": 120}), 2)
        ui._performance.remember_chat(scope, name, ui.store.read_chat_preview(scope, name))
        ui.open_chat(item, False)
        ui._secondary_stack[-1]["ready"].set()
        self.assertEqual(len(ui.chat_messages), 30)
        message, chat = dict(ui.chat_messages[-1]), dict(ui.active_chat)
        recalled = dict(message, type="recalled", msg="")

        async def server_reply(*_args, **_kwargs):
            ui._pop_secondary_now()
            return {"message": recalled}

        ui.call_api = AsyncMock(side_effect=server_reply)
        with patch.object(ui.store, "read_cache", side_effect=sqlite3.OperationalError("read fixture")), \
                patch.object(ui.store, "write_cache") as write, \
                patch.object(ui, "show_snack") as notice:
            await ui.recall_chat_message(message, chat)
        write.assert_not_called()
        self.assertTrue(any("已撤回" in call.args[0] for call in notice.call_args_list))
        self.assertFalse(any(task[0].__name__ == "_write_local_cache" for task in ui.page.scheduled))
        self.assertEqual(ui.store.read_cache(scope, name)["messages"], records)

    async def test_preview_hydration_cannot_cross_room_or_account_boundaries(self):
        for action in ("room", "logout"):
            with self.subTest(action=action):
                ui, item, records, scope, name = self.prepared()
                ui.open_chat(item, False)
                ui._secondary_stack[-1]["ready"].set()
                loading, epoch = ui._chat_cache_loading, ui.chat_epoch
                read, started, release = self.blocked_cache_read(ui)
                with patch.object(ui.store, "read_cache", side_effect=read):
                    pending = asyncio.create_task(ui._load_chat_cache(epoch, loading))
                    await asyncio.wait_for(started.wait(), 2)
                    if action == "logout":
                        ui.mount = Mock()
                        ui.logout()
                    else:
                        ui.open_chat({"phone": "another-offline-room", "nickname": "其他会话"}, False)
                    release.set()
                    self.assertFalse(await asyncio.wait_for(pending, 2))
                self.assertEqual(ui.chat_messages, [])
                self.assertEqual(ui.store.read_cache(scope, name)["messages"], records)


if __name__ == "__main__":
    unittest.main()
