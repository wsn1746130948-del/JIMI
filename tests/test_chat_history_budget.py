# 测试阅读说明：本文件覆盖“聊天历史分段加载和内存窗口”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline chat history budgets and outgoing persistence races."""

import asyncio
import copy
import json
import sqlite3
import threading
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_ui_versions as support
from jimitalk_phone import ApiError


class CacheSnapshotWorkerTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    async def test_snapshot_is_immutable_and_json_encoding_runs_on_worker(self):
        ui = self.make_ui("legacy", seeded=True)
        scope, name = ui._cache_scope(), "chat:friend:fixture"
        value = {"messages": [{"id": "one", "meta": {"tags": ["before"]}}], "next_index": 1}
        ui._queue_cache(name, value)
        handler, args, kwargs = next(task for task in ui.page.scheduled
                                    if task[0].__name__ == "_write_local_cache")
        value["messages"][0]["meta"]["tags"].append("after")
        main_thread, threads = threading.get_ident(), []
        encode = json.dumps

        def observe(*values, **options):
            threads.append(threading.get_ident())
            return encode(*values, **options)

        with patch.object(support.app.json, "dumps", side_effect=observe):
            await handler(*args, **kwargs)
        self.assertTrue(threads)
        self.assertTrue(all(thread != main_thread for thread in threads))
        cached = ui.store.read_cache(scope, name)
        self.assertEqual(cached["messages"][0]["meta"]["tags"], ["before"])

    async def test_strict_read_distinguishes_failure_from_empty_and_keeps_outgoing(self):
        ui = self.make_ui("legacy", seeded=True)
        scope, chat = ui._cache_scope(), {"type": "friend", "id": "fixture"}
        with patch.object(ui.store, "_cache_db", side_effect=sqlite3.OperationalError("fixture")):
            self.assertEqual(ui.store.read_cache(scope, "chat:friend:fixture"), {})
            with self.assertRaises(sqlite3.OperationalError):
                ui.store.read_cache(scope, "chat:friend:fixture", raise_errors=True)
            outgoing = ui._new_outgoing("pending")
            with patch.object(ui.page, "run_task") as scheduled, patch.object(ui, "show_snack"):
                ui._publish_outgoing(chat, scope, outgoing)
            scheduled.assert_not_called()
        self.assertIn(outgoing["client_message_id"], ui._outgoing_records[ui._outgoing_room(chat, scope)])


class ChatHistoryBudgetTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    def chat_ui(self, count=0):
        ui = self.make_ui("legacy", seeded=True)
        chat = {"type": "friend", "id": ui.friends[0]["phone"]}
        records = [dict(id=f"saved-{index}", sender=chat["id"], type="text", msg=f"消息 {index}")
                   for index in range(count)]
        ui.store.write_cache(ui._cache_scope(), ui._chat_cache_key(chat),
                             json.dumps({"messages": records, "next_index": count}), 1)
        ui.open_chat(ui.friends[0], False)
        return ui

    def native_chat_ui(self, count=120, style="legacy"):
        ui = self.make_ui(style, seeded=True)
        if style == "liquid":
            ui.ui_version, ui._liquid_ready = "liquid", True
            ui.palette = ui._make_palette()
        chat = {"type": "friend", "id": ui.friends[0]["phone"]}
        records = [dict(id=f"saved-{index}", sender=chat["id"], type="text", msg=f"消息 {index}")
                   for index in range(count)]
        ui.store.write_cache(ui._cache_scope(), ui._chat_cache_key(chat),
                             json.dumps({"messages": records, "next_index": count}), time.time_ns())
        ui._native_scene_motion = True
        ui._mount_scene_host()
        return ui, records

    def blocked_cache_read(self, ui):
        original = ui.store.read_cache
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()
        self.addCleanup(release.set)
        ui_thread = threading.get_ident()

        def read(*args, **kwargs):
            value = original(*args, **kwargs)
            if threading.get_ident() != ui_thread:
                loop.call_soon_threadsafe(started.set)
                if not release.wait(5):
                    raise AssertionError("Offline cache fixture was not released")
            return value

        return read, started, release

    async def flush_writes(self, ui):
        while True:
            index = next((index for index, task in enumerate(ui.page.scheduled)
                          if task[0].__name__ == "_write_local_cache"), None)
            if index is None:
                break
            handler, args, kwargs = ui.page.scheduled.pop(index)
            await handler(*args, **kwargs)

    def confirmed(self, outgoing, identity="confirmed"):
        result = dict(outgoing, id=identity)
        result.pop("_send_state", None)
        result.pop("_send_error", None)
        return {"message": result}

    async def test_initial_history_builds_only_tail_and_older_click_preserves_controls_and_disk(self):
        ui = self.chat_ui(1000)
        newest = tuple(ui.chat_list.controls[:-1])
        older = ui.chat_list.controls[-1]
        self.assertEqual(len(newest), 80)
        self.assertEqual(len(ui._chat_bubble_cache), 80)
        self.assertEqual(len(ui.chat_messages), 1000)
        self.assertEqual(newest[0].key, "chat-message-saved-999-999")
        self.assertEqual(ui._last_chat_anchor_key, newest[0].key)
        with patch.object(ui, "_scroll_chat_to_latest") as scroll:
            older.on_click(None)
            self.assertEqual(len(ui.chat_list.controls), 161)
            self.assertEqual(tuple(ui.chat_list.controls[:80]), newest)
            scroll.assert_not_called()
            for _ in range(12):
                if ui._chat_window_start:
                    older.on_click(None)
        self.assertEqual(len(ui.chat_list.controls), 1000)
        self.assertEqual(len(ui.store.read_cache(ui._cache_scope(), ui._chat_cache_key(ui.active_chat))["messages"]), 1000)

    async def test_group_sender_lookup_runs_once_and_profile_changes_refresh_only_its_bubbles(self):
        ui = self.chat_ui()
        ui.active_chat = {"type": "group", "id": "fixture-group", "raw": {}}
        members = [{"phone": f"member-{i}", "nickname": f"成员{i}"} for i in range(3000)]
        ui.active_group_info = {"member_details": members}
        ui.friends = [dict(members[-1], nickname="通讯录里的名字")]
        ui.chat_messages = [
            {"id": str(i), "sender": member["phone"], "type": "text", "msg": "你好"}
            for i, member in enumerate(members[-80:])
        ]
        with patch.object(ui, "_group_member_details", wraps=ui._group_member_details) as lookup:
            ui.render_chat_messages(normalize=False)
        lookup.assert_called_once_with()
        initial = list(ui.chat_list.controls)
        self.assertIn("成员2999", support.labels(initial[0]))
        self.assertNotIn("通讯录里的名字", support.labels(initial[0]))
        members[-1]["nickname"] = "新昵称"
        ui.render_chat_messages(normalize=False)
        self.assertIn("新昵称", support.labels(ui.chat_list.controls[0]))
        self.assertTrue(all(a is b for a, b in zip(initial[1:], ui.chat_list.controls[1:])))
        # Unknown senders still use each individual message's fallback profile.
        missing = {"sender": "departed", "sender_name": "离开前的昵称", "sender_avatar": "old.jpg"}
        self.assertEqual(ui._message_sender_profile(missing, {}), {
            "phone": "departed", "nickname": "离开前的昵称", "avatar": "old.jpg",
        })

    async def test_batch_reopen_merge_visits_history_once_and_preserves_confirmed_and_recalled(self):
        ui = self.chat_ui()
        records = [dict(id=str(index), sender=ui.phone, client_message_id=str(index), msg="saved")
                   for index in range(1000)]
        records[1]["type"] = "recalled"
        pending = [dict(record, _send_state="failed", msg="late failure") for record in records[:120]]
        with patch.object(ui, "_message_cache_id", wraps=ui._message_cache_id) as identity:
            merged = ui._merge_outgoing_records(records, pending)
        self.assertEqual(identity.call_count, 1120)
        self.assertEqual(merged, records)

    async def test_confirmed_registry_retires_after_disk_write_and_late_failure_cannot_resurrect(self):
        ui = self.chat_ui()
        chat, scope = dict(ui.active_chat), ui._cache_scope()
        outgoing = ui._new_outgoing("发送")
        token = (*ui._outgoing_room(chat, scope), outgoing["client_message_id"])
        ui._sending_ids.add(token)
        ui._publish_outgoing(chat, scope, outgoing)
        ui._confirm_outgoing(self.confirmed(outgoing), outgoing, chat, scope)
        self.assertEqual(len(ui._outgoing_records[token[:3]]), 1)
        await self.flush_writes(ui)
        self.assertFalse(ui._outgoing_records)
        self.assertIn(token, ui._confirmed_sending_ids)
        self.assertIsNone(ui._publish_outgoing(chat, scope, dict(outgoing, _send_state="failed")))
        self.assertNotIn("_send_state", ui.chat_messages[0])
        ui._finish_outgoing(token)
        self.assertFalse(ui._sending_ids)
        self.assertFalse(ui._confirmed_sending_ids)
        cached = ui.store.read_cache(scope, ui._chat_cache_key(chat))["messages"]
        self.assertEqual(cached[0]["id"], "confirmed")
        self.assertNotIn("_send_state", cached[0])

    async def test_failed_pending_and_write_failure_remain_recoverable(self):
        ui = self.chat_ui()
        chat, scope = dict(ui.active_chat), ui._cache_scope()
        sending, failed = ui._new_outgoing("发送中"), ui._new_outgoing("失败")
        failed["_send_state"] = "failed"
        ui._publish_outgoing(chat, scope, sending)
        ui._publish_outgoing(chat, scope, failed)
        await self.flush_writes(ui)
        self.assertEqual(len(ui._outgoing_records[ui._outgoing_room(chat, scope)]), 2)
        ui._confirm_outgoing(self.confirmed(sending), sending, chat, scope)
        ui.show_snack = Mock()
        with patch.object(ui.store, "write_cache", side_effect=sqlite3.OperationalError("offline disk fixture")):
            await self.flush_writes(ui)
        self.assertEqual(len(ui._outgoing_records[ui._outgoing_room(chat, scope)]), 2)
        ui._save_current_chat()
        await self.flush_writes(ui)
        registry = ui._outgoing_records[ui._outgoing_room(chat, scope)]
        self.assertEqual(list(registry), [failed["client_message_id"]])
        self.assertEqual(registry[failed["client_message_id"]]["_send_state"], "failed")

    async def test_two_offscreen_confirmations_survive_queued_writes_and_reopen(self):
        ui = self.chat_ui()
        chat, scope = dict(ui.active_chat), ui._cache_scope()
        first, second = ui._new_outgoing("第一条"), ui._new_outgoing("第二条")
        ui._publish_outgoing(chat, scope, first)
        ui._publish_outgoing(chat, scope, second)
        ui.active_chat = dict(chat, id="another-offline-room")
        ui.chat_messages = []
        ui._confirm_outgoing(self.confirmed(first, "first"), first, chat, scope)
        ui._confirm_outgoing(self.confirmed(second, "second"), second, chat, scope)
        await self.flush_writes(ui)
        self.assertFalse(ui._outgoing_records)
        ui.open_chat(ui.friends[0], False)
        self.assertEqual([record["id"] for record in ui.chat_messages], ["first", "second"])
        self.assertTrue(all(not record.get("_send_state") for record in ui.chat_messages))

    async def test_stale_retry_after_success_does_not_send_again(self):
        ui = self.chat_ui()
        chat, scope = dict(ui.active_chat), ui._cache_scope()
        outgoing = ui._new_outgoing("失败后已确认")
        outgoing["_send_state"] = "failed"
        ui._publish_outgoing(chat, scope, outgoing)
        stale = copy.deepcopy(outgoing)
        ui._confirm_outgoing(self.confirmed(outgoing), outgoing, chat, scope)
        await self.flush_writes(ui)
        ui.call_api = AsyncMock()
        await ui.retry_outgoing(stale, chat)
        await ui.send_chat_message(retry_message=stale)
        await ui._send_outgoing_share(dict(stale, type="share"), chat, scope)
        await ui._send_outgoing_image(dict(stale, type="image"), chat, scope, ui.chat_epoch)
        ui.call_api.assert_not_awaited()

    async def test_unchanged_empty_poll_skips_history_id_scan_render_and_write(self):
        ui = self.chat_ui(1000)
        ui.call_api = AsyncMock(return_value=([], 1000))
        ui._wait_chat_transition = AsyncMock(return_value=True)
        ui._finish_sync_notice = AsyncMock()
        with patch.object(ui, "_message_cache_id", wraps=ui._message_cache_id) as identity, \
                patch.object(ui, "render_chat_messages") as render, patch.object(ui, "_save_current_chat") as save:
            await ui.load_chat_messages(ui.chat_epoch, initial=False, force_bottom=False)
        identity.assert_not_called()
        render.assert_not_called()
        save.assert_not_called()

    async def test_initial_network_history_uses_tail_and_poll_confirmation_dominates_late_failure(self):
        ui = self.chat_ui()
        records = [dict(id=f"network-{index}", sender=ui.friends[0]["phone"], type="text", msg="消息")
                   for index in range(300)]
        ui.call_api = AsyncMock(return_value=(records, 300))
        ui._wait_chat_transition = AsyncMock(return_value=True)
        ui._finish_sync_notice = AsyncMock()
        await ui.load_chat_messages(ui.chat_epoch, initial=True, force_bottom=False)
        self.assertEqual(len(ui.chat_list.controls), 81)
        self.assertEqual(len(ui.chat_messages), 300)
        chat, scope = dict(ui.active_chat), ui._cache_scope()
        outgoing = ui._new_outgoing("轮询先到")
        token = (*ui._outgoing_room(chat, scope), outgoing["client_message_id"])
        ui._sending_ids.add(token)
        ui._publish_outgoing(chat, scope, outgoing)
        confirmed = self.confirmed(outgoing)["message"]
        ui.call_api.return_value = ([confirmed], 301)
        await ui.load_chat_messages(ui.chat_epoch, initial=False, force_bottom=False)
        await self.flush_writes(ui)
        self.assertIsNone(ui._publish_outgoing(chat, scope, dict(outgoing, _send_state="failed")))
        self.assertNotIn("_send_state", ui.chat_messages[-1])
        ui._finish_outgoing(token)

    async def test_image_gallery_keeps_full_history_and_selected_position_outside_initial_tail(self):
        ui = self.chat_ui(300)
        for index in (5, 150, 295):
            ui.chat_messages[index].update(type="image", media_url=f"/offline-{index}.jpg")
        ui.open_image_viewer = Mock()
        ui.open_chat_image_viewer(ui.chat_messages[150])
        args, kwargs = ui.open_image_viewer.call_args
        self.assertTrue(args[0].endswith("/offline-150.jpg"))
        self.assertEqual(kwargs["selected_index"], 1)
        self.assertEqual(len(kwargs["gallery"]), 3)

    async def test_error_after_confirmed_send_and_completed_cache_write_does_not_recreate_failed_record(self):
        for image in (False, True):
            with self.subTest(image=image):
                ui = self.chat_ui()
                chat, scope = dict(ui.active_chat), ui._cache_scope()
                ui._scroll_chat_to_latest = AsyncMock()
                ui.show_chat_error = Mock()

                async def send(*args):
                    return self.confirmed(ui.chat_messages[-1])

                async def post_send_poll(*args, **kwargs):
                    await self.flush_writes(ui)
                    raise ApiError("offline fixture after send")

                ui.call_api = AsyncMock(side_effect=send)
                ui.load_chat_messages = AsyncMock(side_effect=post_send_poll)
                if image:
                    outgoing = ui._new_outgoing("", kind="image", media_url="/offline.jpg")
                    await ui._send_outgoing_image(outgoing, chat, scope, ui.chat_epoch)
                else:
                    ui.chat_input.value = "发送"
                    await ui.send_chat_message()
                self.assertFalse(ui._outgoing_records)
                self.assertFalse(ui._sending_ids)
                self.assertFalse(ui._confirmed_sending_ids)
                self.assertNotIn("_send_state", ui.chat_messages[-1])
                ui.show_chat_error.assert_not_called()

    async def test_logout_releases_ai_search_state_without_deleting_owned_history_and_old_reply_stays_scoped(self):
        ui = self.chat_ui()
        chat, scope = dict(ui.active_chat), ui._cache_scope()
        owner_phone = ui.phone
        owned_history = copy.deepcopy(ui.store.history)
        ui.ai_context = [{"role": "user", "content": "私有对话"}]
        ui.current_ai_record = {"id": "private-record", "messages": ui.ai_context}
        ui._ai_history_scope = scope
        ui.search_draft = "旧账号查询"
        ui._retained_search_result = (ui.search_draft, ui.current_ai_record)
        outgoing = ui._new_outgoing("退出时仍在发送")
        ui._publish_outgoing(chat, scope, outgoing)
        ui.mount = Mock()
        generation = ui.ai_request_generation
        ui.logout()
        self.assertEqual(ui.ai_context, [])
        self.assertIsNone(ui.current_ai_record)
        self.assertIsNone(ui._ai_history_scope)
        self.assertEqual(ui.search_draft, "")
        self.assertIsNone(ui._retained_search_result)
        self.assertIsNone(ui.search_result_host)
        self.assertIsNone(ui.aurora_input)
        self.assertGreater(ui.ai_request_generation, generation)
        self.assertIn(ui._outgoing_room(chat, scope), ui._outgoing_records)
        self.assertEqual(ui.store.history, [])
        ui._confirm_outgoing(self.confirmed(outgoing), outgoing, chat, scope)
        await self.flush_writes(ui)
        self.assertFalse(ui._outgoing_records)
        self.assertEqual(ui.chat_messages, [])
        self.assertIsNone(ui.active_chat)
        self.assertEqual(ui.store.read_cache(scope, ui._chat_cache_key(chat))["messages"][-1]["id"], "confirmed")
        ui.store.settings["phone"] = owner_phone
        self.assertEqual(ui.store.history, owned_history)

    async def test_logout_between_two_confirmations_preserves_both_with_out_of_order_writes(self):
        await self._check_confirmation_writes()

    async def test_same_clock_tick_cannot_restore_pending_after_confirmation(self):
        # Several writes in one Windows clock tick used to receive the same
        # revision. Then whichever worker finished last could replace history.
        with patch.object(support.app.time, "time_ns", return_value=time.time_ns()):
            await self._check_confirmation_writes()

    async def _check_confirmation_writes(self):
        for reverse_writes in (False, True):
            with self.subTest(reverse_writes=reverse_writes):
                ui = self.chat_ui()
                chat, scope = dict(ui.active_chat), ui._cache_scope()
                first, second = ui._new_outgoing("第一条"), ui._new_outgoing("第二条")
                ui._publish_outgoing(chat, scope, first)
                ui._publish_outgoing(chat, scope, second)
                ui._confirm_outgoing(self.confirmed(first, "first-confirmed"), first, chat, scope)
                ui.mount = Mock()
                ui.logout()
                self.assertEqual(ui.chat_messages, [])
                self.assertIsNone(ui.active_chat)
                ui._confirm_outgoing(self.confirmed(second, "second-confirmed"), second, chat, scope)
                if reverse_writes:
                    writes = [task for task in ui.page.scheduled if task[0].__name__ == "_write_local_cache"]
                    ui.page.scheduled = [task for task in ui.page.scheduled if task not in writes]
                    for handler, args, kwargs in reversed(writes):
                        await handler(*args, **kwargs)
                else:
                    await self.flush_writes(ui)
                records = ui.store.read_cache(scope, ui._chat_cache_key(chat))["messages"]
                self.assertEqual([record["id"] for record in records], ["first-confirmed", "second-confirmed"])
                self.assertTrue(all(not record.get("_send_state") for record in records))
                self.assertFalse(ui._outgoing_records)
                self.assertEqual(ui.chat_messages, [])

    async def test_reopening_original_account_keeps_durable_message_sending_while_request_is_inflight(self):
        ui = self.chat_ui()
        chat, scope, session = dict(ui.active_chat), ui._cache_scope(), dict(ui.session)
        friend = dict(ui.friends[0])
        outgoing = ui._new_outgoing("尚未返回的请求")
        token = (*ui._outgoing_room(chat, scope), outgoing["client_message_id"])
        ui._sending_ids.add(token)
        ui._publish_outgoing(chat, scope, outgoing)
        ui.mount = Mock()
        ui.logout()
        await self.flush_writes(ui)
        self.assertFalse(ui._outgoing_records)
        ui.session = session
        ui.store.settings.update(session)
        ui.open_chat(friend, False)
        self.assertEqual(ui.chat_messages[0]["_send_state"], "sending")
        ui.call_api = AsyncMock()
        await ui.retry_outgoing(ui.chat_messages[0], chat)
        ui.call_api.assert_not_awaited()
        ui._finish_outgoing(token)

    async def test_native_cold_read_runs_off_ui_and_applies_only_after_route_ready(self):
        ui, records = self.native_chat_ui()
        ui_thread, worker_threads = threading.get_ident(), []
        original = ui.store.read_cache
        started = asyncio.Event()
        loop = asyncio.get_running_loop()

        def read(*args, **kwargs):
            worker_threads.append(threading.get_ident())
            result = original(*args, **kwargs)
            loop.call_soon_threadsafe(started.set)
            return result

        with patch.object(ui.store, "read_cache", side_effect=read) as reader:
            ui.open_chat(ui.friends[0], False)
            reader.assert_not_called()
            self.assertNotIn("正在读取本地聊天记录", support.labels(ui.chat_list))
            self.assertNotIn("从一句问候开始吧", support.labels(ui.chat_list))
            loading, epoch = ui._chat_cache_loading, ui.chat_epoch
            pending = asyncio.create_task(ui._load_chat_cache(epoch, loading))
            await asyncio.wait_for(started.wait(), 2)
            self.assertEqual(ui.chat_messages, [])
            self.assertFalse(pending.done())
            ui._secondary_stack[-1]["ready"].set()
            self.assertTrue(await asyncio.wait_for(pending, 2))
        self.assertTrue(all(thread != ui_thread for thread in worker_threads))
        self.assertEqual(ui.chat_messages, records)
        self.assertEqual(ui.chat_next_index, len(records))
        self.assertEqual(len(ui.chat_list.controls), 81)
        self.assertIsNone(ui._chat_cache_loading)

    async def test_native_prewarm_stays_immediate_in_every_theme(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui, records = self.native_chat_ui(3, style)
                with patch.object(ui._performance, "take_chat", return_value={"messages": records, "next_index": 3}), \
                        patch.object(ui.store, "read_cache") as reader:
                    ui.open_chat(ui.friends[0], False)
                reader.assert_not_called()
                self.assertEqual(ui.chat_messages, records)
                self.assertIsNone(ui._chat_cache_loading)

    async def test_native_disk_history_is_visible_before_first_offline_network_request(self):
        ui, records = self.native_chat_ui()
        ui.open_chat(ui.friends[0], False)
        ui._secondary_stack[-1]["ready"].set()
        ui._scroll_chat_to_latest = AsyncMock()
        ui._finish_sync_notice = AsyncMock()

        async def offline(*args):
            self.assertEqual(ui.chat_messages, records)
            self.assertIsNone(ui._chat_cache_loading)
            ui._stopped = True
            raise ApiError("Offline network fixture", code="CONNECTION_ERROR")

        ui.call_api = AsyncMock(side_effect=offline)
        await ui.chat_poll_loop(ui.chat_epoch, ui._chat_cache_loading)
        ui.call_api.assert_awaited_once()
        self.assertEqual(ui.chat_messages, records)

    async def test_native_stale_disk_completions_cannot_restore_closed_logout_or_replaced_chat(self):
        for action in ("close", "logout", "room"):
            with self.subTest(action=action):
                ui, records = self.native_chat_ui()
                ui.open_chat(ui.friends[0], False)
                loading, epoch = ui._chat_cache_loading, ui.chat_epoch
                read, started, release = self.blocked_cache_read(ui)
                with patch.object(ui.store, "read_cache", side_effect=read):
                    pending = asyncio.create_task(ui._load_chat_cache(epoch, loading))
                    await asyncio.wait_for(started.wait(), 2)
                    if action == "close":
                        ui._pop_secondary_now()
                    elif action == "logout":
                        ui.mount = Mock()
                        ui.logout()
                    else:
                        ui.open_chat({"phone": "another-offline-room", "nickname": "另一个会话"}, False)
                    replacement = ui._chat_cache_loading
                    release.set()
                    self.assertFalse(await asyncio.wait_for(pending, 2))
                self.assertEqual(ui.chat_messages, [])
                if action == "room":
                    self.assertIs(ui._chat_cache_loading, replacement)
                    self.assertIsNot(replacement, loading)
                else:
                    self.assertIsNone(ui.active_chat)

    async def test_native_sends_during_cold_read_merge_before_any_full_snapshot_write(self):
        ui, records = self.native_chat_ui()
        ui.open_chat(ui.friends[0], False)
        ui._secondary_stack[-1]["ready"].set()
        chat, scope = dict(ui.active_chat), ui._cache_scope()
        loading, epoch = ui._chat_cache_loading, ui.chat_epoch
        read, started, release = self.blocked_cache_read(ui)
        with patch.object(ui.store, "read_cache", side_effect=read):
            pending = asyncio.create_task(ui._load_chat_cache(epoch, loading))
            await asyncio.wait_for(started.wait(), 2)
            outgoing = ui._new_outgoing("读取期间发送")
            ui._publish_outgoing(chat, scope, outgoing)
            ui._confirm_outgoing(self.confirmed(outgoing), outgoing, chat, scope)
            self.assertTrue(loading["dirty"])
            self.assertFalse(any(task[0].__name__ == "_write_local_cache" for task in ui.page.scheduled))
            release.set()
            self.assertTrue(await asyncio.wait_for(pending, 2))
        self.assertEqual(ui.chat_messages[:-1], records)
        self.assertEqual(ui.chat_messages[-1]["id"], "confirmed")
        await self.flush_writes(ui)
        self.assertEqual(len(ui.store.read_cache(scope, ui._chat_cache_key(chat))["messages"]), len(records) + 1)
        self.assertFalse(ui._outgoing_records)

    async def test_native_read_failure_allows_network_but_preserves_disk_until_successful_retry(self):
        ui, records = self.native_chat_ui()
        ui.open_chat(ui.friends[0], False)
        ui._secondary_stack[-1]["ready"].set()
        ui._scroll_chat_to_latest = AsyncMock()
        loading, epoch = ui._chat_cache_loading, ui.chat_epoch
        chat, scope = dict(ui.active_chat), ui._cache_scope()

        async def online(*args, **kwargs):
            self.assertTrue(loading["failed"])
            ui.chat_messages.append(dict(id="new-network-message", sender=chat["id"], type="text", msg="新消息"))
            ui._save_current_chat()
            ui._stopped = True

        ui.load_chat_messages = AsyncMock(side_effect=online)
        with patch.object(ui.store, "read_cache", side_effect=sqlite3.OperationalError("Local read fixture")):
            await ui.chat_poll_loop(epoch, loading)
            outgoing = ui._new_outgoing("暂缓写入")
            ui._publish_outgoing(chat, scope, outgoing)
        ui.load_chat_messages.assert_awaited_once()
        self.assertEqual(ui.store.read_cache(scope, ui._chat_cache_key(chat))["messages"], records)
        self.assertIs(ui._chat_cache_loading, loading)
        ui._stopped = False
        self.assertTrue(await ui._load_chat_cache(epoch, loading))
        await self.flush_writes(ui)
        saved = ui.store.read_cache(scope, ui._chat_cache_key(chat))["messages"]
        self.assertEqual(saved[:len(records)], records)
        self.assertEqual(len(saved), len(records) + 2)

    async def test_native_canceled_cache_read_can_retry_without_stranding_the_lock(self):
        ui, records = self.native_chat_ui()
        ui.open_chat(ui.friends[0], False)
        ui._secondary_stack[-1]["ready"].set()
        loading, epoch = ui._chat_cache_loading, ui.chat_epoch
        read, started, release = self.blocked_cache_read(ui)
        with patch.object(ui.store, "read_cache", side_effect=read):
            pending = asyncio.create_task(ui._load_chat_cache(epoch, loading))
            await asyncio.wait_for(started.wait(), 2)
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending
            self.assertIs(ui._chat_cache_loading, loading)
            release.set()
            self.assertTrue(await asyncio.wait_for(ui._load_chat_cache(epoch, loading), 2))
        self.assertEqual(ui.chat_messages, records)
        self.assertIsNone(ui._chat_cache_loading)

    async def test_native_invalid_message_shapes_keep_writes_gated_and_warn_once(self):
        ui, records = self.native_chat_ui()
        ui.open_chat(ui.friends[0], False)
        ui._secondary_stack[-1]["ready"].set()
        loading, epoch = ui._chat_cache_loading, ui.chat_epoch
        ui.show_snack = Mock()
        for invalid in ("invalid string", {"not": "a list"}, [{"id": "valid"}, None]):
            with patch.object(ui.store, "read_cache", return_value={"messages": invalid, "next_index": 120}):
                self.assertTrue(await ui._load_chat_cache(epoch, loading))
            self.assertTrue(loading["failed"])
            self.assertIs(ui._chat_cache_loading, loading)
        ui.show_snack.assert_called_once()
        chat, scope = dict(ui.active_chat), ui._cache_scope()
        ui._publish_outgoing(chat, scope, ui._new_outgoing("保留旧历史"))
        self.assertFalse(any(task[0].__name__ == "_write_local_cache" for task in ui.page.scheduled))
        self.assertEqual(ui.store.read_cache(scope, ui._chat_cache_key(chat))["messages"], records)
        self.assertTrue(await ui._load_chat_cache(epoch, loading))
        await self.flush_writes(ui)
        self.assertEqual(len(ui.store.read_cache(scope, ui._chat_cache_key(chat))["messages"]), len(records) + 1)

    async def test_native_dirty_read_after_close_persists_original_room_and_blocks_premature_registry_retirement(self):
        ui, records = self.native_chat_ui()
        ui.open_chat(ui.friends[0], False)
        loading, epoch = ui._chat_cache_loading, ui.chat_epoch
        chat, scope = dict(ui.active_chat), ui._cache_scope()
        read, started, release = self.blocked_cache_read(ui)
        with patch.object(ui.store, "read_cache", side_effect=read):
            pending = asyncio.create_task(ui._load_chat_cache(epoch, loading))
            await asyncio.wait_for(started.wait(), 2)
            outgoing = ui._new_outgoing("关闭前确认")
            ui._publish_outgoing(chat, scope, outgoing)
            ui._confirm_outgoing(self.confirmed(outgoing), outgoing, chat, scope)
            ui._pop_secondary_now()
            # Even a previously queued writer must wait for the loader's
            # disk/overlay merge, rather than retire its successful reply early.
            writer = asyncio.create_task(ui._write_local_cache(
                scope, ui._chat_cache_key(chat),
                json.dumps({"messages": records + [self.confirmed(outgoing)["message"]], "next_index": len(records)}),
                time.time_ns(), None, ui._outgoing_cache_snapshot(scope, ui._chat_cache_key(chat))))
            await asyncio.sleep(0)
            self.assertFalse(writer.done())
            self.assertIn(outgoing["client_message_id"], ui._outgoing_records[ui._outgoing_room(chat, scope)])
            release.set()
            self.assertFalse(await asyncio.wait_for(pending, 2))
            await asyncio.wait_for(writer, 2)
        await self.flush_writes(ui)
        saved = ui.store.read_cache(scope, ui._chat_cache_key(chat))["messages"]
        self.assertEqual(saved[:-1], records)
        self.assertEqual(saved[-1]["id"], "confirmed")
        self.assertEqual(ui.chat_messages, [])
        self.assertIsNone(ui.active_chat)

    async def test_failed_read_received_message_survives_close_room_change_and_account_switch(self):
        for action in ("close", "room", "logout"):
            with self.subTest(action=action):
                ui, records = self.native_chat_ui()
                friend, session = dict(ui.friends[0]), dict(ui.session)
                ui.open_chat(friend, False)
                ui._secondary_stack[-1]["ready"].set()
                loading, epoch = ui._chat_cache_loading, ui.chat_epoch
                scope, name = loading["scope"], loading["name"]
                with patch.object(ui.store, "read_cache", side_effect=sqlite3.OperationalError("Retry fixture")):
                    self.assertTrue(await ui._load_chat_cache(epoch, loading))
                incoming = dict(id="received-before-close", sender=friend["phone"], type="text", msg="收到的新消息")
                ui.call_api = AsyncMock(return_value=([incoming], len(records) + 1))
                ui._finish_sync_notice = AsyncMock()
                await ui.load_chat_messages(epoch, initial=False, force_bottom=False)
                self.assertIn((scope, name), ui._chat_cache_pending)
                if action == "logout":
                    ui.mount = Mock()
                    ui.logout()
                    ui.session = dict(session, phone="another-offline-account")
                    ui.store.settings.update(ui.session)
                    ui.open_chat(friend, False)
                    self.assertEqual(ui.chat_messages, [])
                    ui._pop_secondary_now()
                    ui.session = session
                    ui.store.settings.update(session)
                else:
                    ui._pop_secondary_now()
                    if action == "room":
                        ui.open_chat({"phone": "another-offline-room", "nickname": "其他会话"}, False)
                        self.assertEqual(ui.chat_messages, [])
                        ui._pop_secondary_now()
                ui.open_chat(friend, False)
                ui._secondary_stack[-1]["ready"].set()
                self.assertIn(incoming, ui.chat_messages)
                self.assertTrue(await ui._load_chat_cache(ui.chat_epoch, ui._chat_cache_loading))
                await self.flush_writes(ui)
                self.assertEqual(ui.chat_messages, records + [incoming])
                self.assertEqual(ui.store.read_cache(scope, name)["messages"], records + [incoming])
                self.assertNotIn((scope, name), ui._chat_cache_pending)

    async def test_pending_received_snapshot_merges_before_prewarm_or_legacy_fastpath_can_save(self):
        for fastpath in ("prewarm", "legacy"):
            with self.subTest(fastpath=fastpath):
                ui, records = self.native_chat_ui()
                friend = dict(ui.friends[0])
                ui.open_chat(friend, False)
                ui._secondary_stack[-1]["ready"].set()
                loading, epoch = ui._chat_cache_loading, ui.chat_epoch
                with patch.object(ui.store, "read_cache", side_effect=sqlite3.OperationalError("Retry fixture")):
                    await ui._load_chat_cache(epoch, loading)
                incoming = dict(id="received-before-fastpath", sender=friend["phone"], type="text", msg="保留")
                ui.chat_messages = [incoming]
                ui.chat_next_index = len(records) + 1
                ui._save_current_chat()
                ui._pop_secondary_now()
                if fastpath == "prewarm":
                    with patch.object(ui._performance, "take_chat", return_value={"messages": records, "next_index": len(records)}):
                        ui.open_chat(friend, False)
                else:
                    ui._native_scene_motion = False
                    ui.open_chat(friend, False)
                    # Reusable recent data now wins over a synchronous full
                    # read, even in the legacy fallback. Hydrate it safely.
                    if ui._chat_cache_loading is not None:
                        self.assertEqual(ui.chat_messages, [incoming])
                        ui._secondary_stack[-1]["ready"].set()
                        self.assertTrue(await ui._load_chat_cache(ui.chat_epoch, ui._chat_cache_loading))
                self.assertIsNone(ui._chat_cache_loading)
                self.assertEqual(ui.chat_messages, records + [incoming])
                await self.flush_writes(ui)
                self.assertEqual(ui.store.read_cache(loading["scope"], loading["name"])["messages"], records + [incoming])
                self.assertNotIn((loading["scope"], loading["name"]), ui._chat_cache_pending)

    async def test_pending_room_snapshot_retires_only_after_its_latest_bytes_are_durable(self):
        ui, records = self.native_chat_ui()
        ui.open_chat(ui.friends[0], False)
        ui._secondary_stack[-1]["ready"].set()
        loading, epoch = ui._chat_cache_loading, ui.chat_epoch
        first = dict(id="first-received", sender=ui.friends[0]["phone"], type="text", msg="第一条")
        ui.chat_messages.append(first)
        ui._save_current_chat()
        self.assertTrue(await ui._load_chat_cache(epoch, loading))
        second = dict(first, id="second-received", msg="第二条")
        ui.chat_messages.append(second)
        ui._save_current_chat()
        index = next(index for index, task in enumerate(ui.page.scheduled) if task[0].__name__ == "_write_local_cache")
        handler, args, kwargs = ui.page.scheduled.pop(index)
        await handler(*args, **kwargs)
        self.assertIn((loading["scope"], loading["name"]), ui._chat_cache_pending)
        await self.flush_writes(ui)
        self.assertNotIn((loading["scope"], loading["name"]), ui._chat_cache_pending)
        self.assertEqual(ui.store.read_cache(loading["scope"], loading["name"])["messages"], records + [first, second])


if __name__ == "__main__":
    unittest.main()
