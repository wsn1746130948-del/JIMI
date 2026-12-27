# 测试阅读说明：本文件覆盖“性能模式状态和预热边界”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline opt-in warmup, state retention and background cancellation tests."""
import asyncio
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import jimi_performance as performance
import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, walk


class PerformanceModeTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def make_advanced_ui(self):
        ui = self.make_ui("liquid")
        ui._advanced_material_ready = True
        return ui

    @staticmethod
    async def immediate_sleep(_):
        pass

    def prepare(self, ui):
        token = ui._performance.pending
        self.assertIsNotNone(token)
        with patch.object(performance.asyncio, "sleep", new=self.immediate_sleep):
            asyncio.run(ui._performance._prepare(token))

    def test_switch_hidden_in_all_themes_without_disabling_saved_mode(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui._advanced_material_ready = True
                ui.open_appearance_page()
                view = ui._secondary_stack[-1]["body"].content
                rows = [node for node in walk(view) if isinstance(node, ft.Row)
                        and any(isinstance(c, ft.Text) and c.value == "性能模式"
                                for c in node.controls)]
                self.assertEqual(rows, [])
                if style != "liquid":
                    ui.change_performance_mode(True)
                    self.assertFalse(ui.advanced_material_active)
                    self.assertFalse(ui._performance.allowed())
                    continue
                entry, tab = ui._secondary_stack[-1], ui.active_tab
                ui.change_performance_mode(True)
                self.assertTrue(ui.performance_mode)
                self.assertTrue(app.LocalStore().settings["performance_mode"])
                self.assertIs(ui._secondary_stack[-1], entry)
                self.assertEqual(ui.active_tab, tab)
                ui.open_appearance_page()
                self.assertTrue(ui.performance_mode)
                self.assertTrue(ui.advanced_material_active)
                ui.change_performance_mode(False)
                self.assertFalse(app.LocalStore().settings["performance_mode"])
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_prepares_only_missing_panes_and_retains_search_without_changing_selection(self):
        ui = self.make_advanced_ui()
        context, record = [{"role": "user", "content": "保留上下文"}], {"id": "record"}
        ui.ai_context, ui.current_ai_record = context, record
        ui.change_performance_mode(True)
        with patch.object(ui, "_primary_view", wraps=ui._primary_view) as build:
            self.prepare(ui)
            self.assertEqual([call.args[0] for call in build.call_args_list], ["mine", "search"])
            self.assertEqual(ui.active_tab, "chat")
            self.assertIs(ui.ai_context, context)
            self.assertIs(ui.current_ai_record, record)
            ui._performance.schedule()
            self.assertIsNone(ui._performance.pending)
            ui.show_primary("search", animate=False)
            field, host = ui.aurora_input, ui.search_result_host
            field.value = "本地输入"
            ui.show_primary("mine", animate=False)
            ui.show_primary("search", animate=False)
            self.assertIs(ui.aurora_input, field)
            self.assertIs(ui.search_result_host, host)
            self.assertEqual(field.value, "本地输入")
            self.assertEqual(build.call_count, 2)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_off_does_not_schedule_and_switching_off_cancels_queued_preparation(self):
        ui = self.make_advanced_ui()
        self.assertIsNone(ui._performance.pending)
        ui.change_performance_mode(True)
        token = ui._performance.pending
        ui.change_performance_mode(False)
        with patch.object(ui, "_primary_view") as build:
            with patch.object(performance.asyncio, "sleep", new=self.immediate_sleep):
                asyncio.run(ui._performance._prepare(token))
            build.assert_not_called()
        self.assertIsNone(ui._performance.pending)

    def test_backgrounding_prevents_hidden_builds(self):
        for style in ("liquid",):
            with self.subTest(style=style):
                ui = self.make_advanced_ui()
                ui.change_performance_mode(False)
                ui.change_performance_mode(True)
                token = ui._performance.pending
                ui._performance.suspend()
                with patch.object(ui, "_primary_view") as build:
                    with patch.object(performance.asyncio, "sleep", new=self.immediate_sleep):
                        asyncio.run(ui._performance._prepare(token))
                    build.assert_not_called()
                ui._performance.resume()
                self.prepare(ui)
                self.assertTrue(all(p.content.content is not None for p in ui._primary_panes.values()))
                self.assertEqual(ui.active_tab, "chat")
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_native_timeout_releases_uncertain_enable(self):
        ui = self.make_advanced_ui()
        async def setter(enabled, **_):
            if enabled:
                raise asyncio.TimeoutError()
        service = SimpleNamespace(
            motion_capabilities=AsyncMock(return_value={"performance_mode": True}),
            set_performance_mode=AsyncMock(side_effect=setter),
        )
        ui._liquid_capability_service = service
        ui.change_performance_mode(True)
        asyncio.run(ui._performance._apply_native())
        self.assertEqual([c.args[0] for c in service.set_performance_mode.await_args_list], [True, False])
        self.assertFalse(ui._performance.native_supported)

    def test_preparation_yields_to_secondary_route_and_reschedules_on_return(self):
        ui = self.make_advanced_ui()
        ui.change_performance_mode(True)
        ui.open_appearance_page()
        with patch.object(ui, "_primary_view") as build:
            self.prepare(ui)
            build.assert_not_called()
        self.assertIsNone(ui._performance.pending)
        ui._pop_secondary_now()
        self.prepare(ui)
        self.assertTrue(all(p.content.content is not None for p in ui._primary_panes.values()))

    def test_modal_opening_defers_preparation_until_it_closes(self):
        ui = self.make_advanced_ui()
        ui.change_performance_mode(True)
        ui.show_dialog("添加好友", ft.Text("好友申请"))
        with patch.object(ui, "_primary_view") as build:
            self.prepare(ui)
            build.assert_not_called()
        ui.close_dialog()
        self.prepare(ui)
        self.assertTrue(all(p.content.content is not None for p in ui._primary_panes.values()))

    def test_native_method_rejection_is_not_recorded_as_applied(self):
        ui = self.make_advanced_ui()
        ui._liquid_capability_service = SimpleNamespace(
            motion_capabilities=AsyncMock(return_value={"performance_mode": True}),
            set_performance_mode=AsyncMock(return_value={"supported": False}),
        )
        ui.change_performance_mode(True)
        asyncio.run(ui._performance._apply_native())
        self.assertFalse(ui._performance.native_supported)
        self.assertIsNone(ui._performance.native_applied)

    def test_scene_replacement_invalidates_old_preparation(self):
        ui = self.make_advanced_ui()
        ui.change_performance_mode(True)
        old = ui._performance.pending
        ui.dark = True
        ui.palette = ui._make_palette()
        ui.show_primary("chat", animate=False)
        new = ui._performance.pending
        self.assertNotEqual(old, new)
        with patch.object(ui, "_primary_view") as build:
            with patch.object(performance.asyncio, "sleep", new=self.immediate_sleep):
                asyncio.run(ui._performance._prepare(old))
            build.assert_not_called()
        self.assertEqual(ui._performance.pending, new)
        self.prepare(ui)

    def test_native_lifecycle_releases_budget_and_mode_persists(self):
        ui = self.make_advanced_ui()
        service = SimpleNamespace(
            motion_capabilities=AsyncMock(return_value={"performance_mode": True}),
            set_performance_mode=AsyncMock(return_value={"enabled": True}),
        )
        ui._liquid_capability_service = service
        ui.change_performance_mode(True)
        asyncio.run(ui._performance._apply_native())
        service.set_performance_mode.assert_awaited_with(True, warm_glass=True, timeout=4.0)
        ui._performance.suspend()
        self.assertIsNone(ui._performance.pending)
        asyncio.run(ui._performance._apply_native())
        service.set_performance_mode.assert_awaited_with(False, warm_glass=False, timeout=4.0)
        self.assertTrue(ui.store.settings["performance_mode"])
        ui._performance.resume()
        asyncio.run(ui._performance._apply_native())
        self.assertEqual(service.set_performance_mode.await_count, 3)

    def test_switch_off_during_native_call_cannot_leave_performance_enabled(self):
        ui = self.make_advanced_ui()
        async def setter(enabled, **_):
            if enabled:
                ui.change_performance_mode(False)
        service = SimpleNamespace(
            motion_capabilities=AsyncMock(return_value={"performance_mode": True}),
            set_performance_mode=AsyncMock(side_effect=setter),
        )
        ui._liquid_capability_service = service
        ui.change_performance_mode(True)
        asyncio.run(ui._performance._apply_native())
        self.assertEqual([c.args[0] for c in service.set_performance_mode.await_args_list], [True, False])

    def test_old_native_client_cannot_enable_unknown_controls(self):
        ui = self.make_ui("liquid")
        service = SimpleNamespace(
            motion_capabilities=AsyncMock(return_value={"scene_snapshot_motion": True}),
            set_performance_mode=AsyncMock(),
        )
        ui._liquid_capability_service = service
        ui.change_performance_mode(True)
        ui._performance.schedule()
        service.motion_capabilities.assert_not_awaited()
        service.set_performance_mode.assert_not_awaited()
        self.assertFalse(ui.advanced_material_active)
        self.assertIsNone(ui._performance.pending)

    def test_saved_on_is_inert_outside_liquid(self):
        ui = self.make_advanced_ui()
        ui.change_performance_mode(True)
        self.assertTrue(ui.advanced_material_active)
        for style in ("legacy", "new", "millennium"):
            ui.ui_version = style
            ui._performance.schedule()
            self.assertFalse(ui.advanced_material_active)
            self.assertFalse(ui._performance.allowed())
            self.assertEqual(ui._performance.native_desired, (False, False))
            self.assertIsNone(ui._performance.pending)
        ui.ui_version = "liquid"
        self.assertTrue(ui.advanced_material_active)


class ChatPreviewTests(unittest.TestCase):
    def test_preview_copies_only_newest_messages_and_keeps_full_cursor(self):
        value = {"messages": [{"id": str(i), "meta": {"text": "原文"}} for i in range(1000)],
                 "next_index": 2000, "_revision": 123}
        preview = performance.make_chat_preview(value)
        self.assertEqual([row["id"] for row in preview["messages"]], [str(i) for i in range(970, 1000)])
        self.assertEqual(preview["next_index"], 2000)
        self.assertEqual(preview["_revision"], 123)
        self.assertEqual(preview["_history_count"], 1000)
        self.assertTrue(preview["_partial"])
        preview["messages"][-1]["meta"]["text"] = "改变"
        self.assertEqual(value["messages"][-1]["meta"]["text"], "原文")

    def test_preview_keeps_partial_flag_and_bounds_bytes(self):
        preview = performance.make_chat_preview({
            "messages": [{"id": str(i), "msg": "消息" * 4000} for i in range(30)],
            "next_index": 50, "_history_count": 50, "_partial": True})
        self.assertLessEqual(len(json.dumps(preview, ensure_ascii=False).encode("utf-8")),
                             performance.CHAT_PREVIEW_BYTES)
        self.assertEqual(preview["messages"][-1]["id"], "29")
        self.assertTrue(preview["_partial"])
        self.assertEqual(performance.make_chat_preview(preview), preview)

    def test_oversized_newest_record_never_substitutes_older_message(self):
        preview = performance.make_chat_preview({"messages": [
            {"id": "old", "msg": "old"}, {"id": "new", "msg": "x" * 150000}], "next_index": 2})
        self.assertEqual(preview["messages"], [])
        self.assertTrue(preview["_partial"])
        self.assertEqual(preview["_history_count"], 2)

    def test_empty_history_is_a_valid_complete_preview(self):
        self.assertEqual(performance.make_chat_preview({"messages": [], "next_index": 0}),
                         {"messages": [], "next_index": 0, "_partial": False, "_history_count": 0})


class RecentChatPreparationTests(unittest.IsolatedAsyncioTestCase):
    def make_mode(self):
        ui = SimpleNamespace(
            advanced_material_active=False, liquid_ui=False, _stopped=False, phone="fixture",
            _full_account_ban=False, _policy_pending=lambda: False, scope="account-a",
            _primary_stack=None, _navigation_transitioning=False, _ui_switch_pending=False,
            _secondary_stack=[], _secondary_closing=False, active_chat=None,
            friends=[{"phone": "one"}, {"phone": "two"}], groups=[{"id": "group"}],
            page=SimpleNamespace(run_task=Mock()), store=SimpleNamespace(read_chat_preview=Mock()),
        )
        ui._cache_scope = lambda: ui.scope
        return performance.PerformanceMode(ui)

    @staticmethod
    async def immediate_sleep(_):
        pass

    async def prepare(self, mode):
        mode.schedule()
        with patch.object(performance.asyncio, "sleep", new=self.immediate_sleep):
            await mode._prepare_chats(mode.chat_pending)

    def test_repeated_reads_work_with_performance_off_and_are_independent(self):
        mode = self.make_mode()
        name = "chat:friend:one"
        mode.remember_chat("account-a", name, {"messages": [{"id": "1", "msg": "hello"}], "next_index": 1})
        first = mode.take_chat("account-a", name)
        first["messages"][0]["msg"] = "changed"
        second = mode.take_chat("account-a", name)
        self.assertEqual(second["messages"][0]["msg"], "hello")
        self.assertFalse(mode.allowed())
        self.assertIsNotNone(mode.take_chat("account-a", name))

    def test_account_scope_and_memory_budget(self):
        mode = self.make_mode()
        for i in range(20):
            mode.remember_chat("account-a", f"chat:friend:{i}", {
                "messages": [{"msg": "x" * 10000} for _ in range(30)], "next_index": 30})
        self.assertLessEqual(len(mode.chat_cache), mode.CHAT_SLOTS)
        self.assertLessEqual(sum(row[1] for row in mode.chat_cache.values()), mode.CHAT_TOTAL_BYTES)
        self.assertIsNone(mode.take_chat("other", "chat:friend:19"))
        mode.ui.scope = "account-b"
        self.assertIsNone(mode.take_chat("account-a", "chat:friend:19"))
        mode.remember_chat("account-a", "chat:friend:old", {"messages": []})
        mode.note_chat("account-b", "chat:friend:new")
        self.assertEqual(mode.chat_cache, {})

    async def test_idle_prefetch_runs_off_ui_with_mode_off_and_recent_first(self):
        mode, threads = self.make_mode(), []
        main_thread = threading.get_ident()
        mode.note_chat("account-a", "chat:friend:recent")
        def read(*_):
            threads.append(threading.get_ident())
            return {"messages": [], "next_index": 0, "_partial": False}
        mode.ui.store.read_chat_preview.side_effect = read
        await self.prepare(mode)
        self.assertEqual(mode.ui.store.read_chat_preview.call_args_list[0].args,
                         ("account-a", "chat:friend:recent"))
        self.assertTrue(all(thread != main_thread for thread in threads))
        self.assertIsNotNone(mode.take_chat("account-a", "chat:friend:recent"))
        self.assertIsNone(mode.pending)
        self.assertIsNone(mode.native_applied)

    async def test_idle_result_cannot_overwrite_newer_remembered_message(self):
        mode = self.make_mode()
        name = "chat:friend:one"
        async def slow_read(_, scope, requested):
            if requested == name:
                mode.remember_chat(scope, name, {"messages": [{"id": "fresh"}], "next_index": 2})
            return {"messages": [{"id": "old"}], "next_index": 1}
        with patch.object(performance.asyncio, "to_thread", new=slow_read):
            await self.prepare(mode)
        self.assertEqual(mode.take_chat("account-a", name)["messages"][0]["id"], "fresh")

    def test_writes_keep_newer_optimistic_snapshot_and_finish_in_any_order(self):
        mode = self.make_mode()
        name = "chat:friend:one"
        older = mode.begin_cache_write("account-a", name)
        mode.remember_chat("account-a", name, {"messages": [{"id": "old"}]})
        newer = mode.begin_cache_write("account-a", name)
        mode.remember_chat("account-a", name, {"messages": [{"id": "fresh"}]})
        mode.finish_cache_write(older, {"messages": [{"id": "old"}]})
        self.assertEqual(mode.take_chat("account-a", name)["messages"][0]["id"], "fresh")
        mode.finish_cache_write(newer, {"messages": [{"id": "fresh"}]})
        self.assertEqual(mode.take_chat("account-a", name)["messages"][0]["id"], "fresh")

    def test_nonactive_write_completion_populates_memory_without_cross_account_effects(self):
        mode = self.make_mode()
        name = "chat:friend:one"
        current = mode.begin_cache_write("account-a", name)
        mode.finish_cache_write(current, {"messages": [{"id": "confirmed"}]})
        other = mode.begin_cache_write("account-b", name)
        mode.finish_cache_write(other, {"messages": [{"id": "other-user"}]})
        self.assertEqual(mode.take_chat("account-a", name)["messages"][0]["id"], "confirmed")

    async def test_prefetch_yields_to_interaction_and_background(self):
        for change in ({"_nav_dragging": True}, {"active_chat": {"id": "one"}}, {"_stopped": True}):
            mode = self.make_mode()
            for key, value in change.items():
                setattr(mode.ui, key, value)
            await self.prepare(mode)
            mode.ui.store.read_chat_preview.assert_not_called()
        mode = self.make_mode()
        mode.schedule()
        queued = mode.chat_pending
        mode.suspend()
        with patch.object(performance.asyncio, "sleep", new=self.immediate_sleep):
            await mode._prepare_chats(queued)
        mode.ui.store.read_chat_preview.assert_not_called()


if __name__ == "__main__":
    unittest.main()
