# 测试阅读说明：本文件覆盖“不同账号／服务器聊天缓存隔离”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Account/server history regressions use disposable fixtures and no network."""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import test_ui_versions as support

app = support.app
SERVER_A = "https://history-a.invalid"
SERVER_B = "https://history-b.invalid"
PHONE_A = "13800000001"
PHONE_B = "13800000002"


class HistoryFixture:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent,
                                                prefix="history-scopes-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        environment = patch.dict("os.environ", {
            "FLET_APP_STORAGE_DATA": str(self.root),
            "JIMITALK_SERVER_URL": "http://127.0.0.1:1",
        })
        environment.start()
        self.addCleanup(environment.stop)
        for target in ("urllib.request.urlopen", "socket.create_connection"):
            guard = patch(target, side_effect=AssertionError("History test attempted network IO"))
            guard.start()
            self.addCleanup(guard.stop)

    def settings(self, phone=PHONE_A, server=SERVER_A):
        value = {"phone": phone, "server_url": server}
        app._atomic_json_write(self.root / "settings.json", value)
        return value

    @staticmethod
    def scope(phone=PHONE_A, server=SERVER_A):
        return hashlib.sha256(f"{server.rstrip('/')}\n{phone}".encode()).hexdigest()

    def switch(self, store, phone=PHONE_A, server=SERVER_A):
        store.settings.update(phone=phone, server_url=server)
        store.save_settings()


class HistoryScopeTests(HistoryFixture, unittest.TestCase):
    def test_search_and_ai_are_isolated_by_account_and_server_and_survive_restart(self):
        self.settings()
        store = app.LocalStore()
        ai = {"id": "a-ai", "type": "ai", "query": "A question",
              "messages": [{"role": "user", "content": "A question"},
                           {"role": "assistant", "content": "A answer"}]}
        store.add_history(ai)
        store.set_favorite(self.scope(), "saved-a", {"id": "saved-a", "payload": ai})
        original_a = copy.deepcopy(store.history)
        original_favorites = copy.deepcopy(store.favorites)

        self.switch(store, PHONE_B)
        self.assertEqual(store.history, [])
        store.add_history({"id": "b-search", "type": "search", "query": "B query", "results": []})
        original_b = copy.deepcopy(store.history)
        self.switch(store, PHONE_A, SERVER_B)
        self.assertEqual(store.history, [])
        store.add_history({"id": "other-server", "type": "search", "query": "server B"})
        self.switch(store)
        self.assertEqual(store.history, original_a)
        self.assertEqual(store.favorites, original_favorites)
        self.assertEqual(app.LocalStore().history, original_a)
        self.switch(store, PHONE_B)
        self.assertEqual(app.LocalStore().history, original_b)

    def test_direct_settings_switch_cannot_keep_old_in_memory_history(self):
        self.settings()
        store = app.LocalStore()
        store.add_history({"id": "a", "query": "private A"})
        store.settings["phone"] = PHONE_B
        self.assertEqual(store.history, [])
        store.save_history()
        store.settings["phone"] = PHONE_A
        self.assertEqual(store.history[0]["query"], "private A")
        store.settings["server_url"] = SERVER_B
        self.assertEqual(store.history, [])

    def test_logout_clears_view_without_deleting_history_or_favorites(self):
        self.settings()
        store = app.LocalStore()
        store.add_history({"id": "private", "query": "private A"})
        store.set_favorite(self.scope(), "favorite", {"id": "favorite"})
        original = copy.deepcopy(store.history)
        favorites = copy.deepcopy(store.favorites)
        store.clear_session()
        self.assertEqual(store.history, [])
        store.add_history({"query": "anonymous must not persist"})
        self.assertEqual(store.history, [])
        self.assertEqual(app.LocalStore().history, [])
        self.switch(store)
        self.assertEqual(store.history, original)
        self.assertEqual(store.favorites, favorites)

    def test_legacy_history_remains_unclaimed_even_with_a_saved_session(self):
        self.settings()
        legacy = [{"id": "old-ai", "type": "ai", "query": "original",
                   "messages": [{"role": "assistant", "content": "preserved answer"}]}]
        legacy_path = self.root / "search_history.json"
        app._atomic_json_write(legacy_path, legacy)
        original_bytes = legacy_path.read_bytes()
        store = app.LocalStore()
        self.assertEqual(store.history, [])
        self.switch(store, PHONE_B)
        self.assertEqual(app.LocalStore().history, [])
        self.switch(store, PHONE_A, SERVER_B)
        self.assertEqual(app.LocalStore().history, [])
        self.switch(store)
        self.assertEqual(app.LocalStore().history, [])
        self.assertEqual(legacy_path.read_bytes(), original_bytes)
        marker = json.loads((self.root / "search_history/legacy_migration.json").read_text())
        self.assertIsNone(marker["scope"])

    def test_mixed_account_legacy_is_not_exposed_to_saved_last_account_or_other_login(self):
        self.settings(PHONE_B)
        legacy_path = self.root / "search_history.json"
        legacy = [{"id": "a-private", "type": "search", "query": "A private search"},
                  {"id": "b-private", "type": "ai", "query": "B private question",
                   "messages": [{"role": "assistant", "content": "B private answer"}]}]
        app._atomic_json_write(legacy_path, legacy)
        source = legacy_path.read_bytes()
        store = app.LocalStore()
        self.assertEqual(store.history, [])
        for phone, server in ((PHONE_A, SERVER_A), (PHONE_B, SERVER_A), (PHONE_B, SERVER_B)):
            self.switch(store, phone, server)
            self.assertEqual(app.LocalStore().history, [])
        self.assertEqual(legacy_path.read_bytes(), source)

    def test_ambiguous_legacy_is_never_claimed_by_a_later_login(self):
        for original_settings in ({}, {"phone": PHONE_A}, {"server_url": SERVER_A}):
            with self.subTest(settings=original_settings):
                with tempfile.TemporaryDirectory(dir=self.root, prefix="ambiguous-") as directory:
                    root = Path(directory)
                    with patch.dict("os.environ", {"FLET_APP_STORAGE_DATA": directory}):
                        app._atomic_json_write(root / "settings.json", original_settings)
                        legacy_path = root / "search_history.json"
                        app._atomic_json_write(legacy_path, [{"query": "unowned legacy"}])
                        source = legacy_path.read_bytes()
                        store = app.LocalStore()
                        self.assertEqual(store.history, [])
                        for phone, server in ((PHONE_A, SERVER_A), (PHONE_B, SERVER_A), (PHONE_A, SERVER_B)):
                            self.switch(store, phone, server)
                            self.assertEqual(app.LocalStore().history, [])
                        self.assertEqual(legacy_path.read_bytes(), source)
                        marker = json.loads((root / "search_history/legacy_migration.json").read_text())
                        self.assertIsNone(marker["scope"])

    def test_preserving_legacy_never_overwrites_existing_scoped_data(self):
        self.settings()
        app._atomic_json_write(self.root / "search_history.json", [{"query": "old"}])
        app._atomic_json_write(self.root / "search_history" / f"{self.scope()}.json",
                               [{"query": "newer saved conversation"}])
        store = app.LocalStore()
        self.assertEqual(store.history, [{"query": "newer saved conversation"}])

    def test_invalid_migration_marker_does_not_reassign_the_legacy_file(self):
        self.settings()
        app._atomic_json_write(self.root / "search_history.json", [{"query": "unowned"}])
        app._atomic_json_write(self.root / "search_history/legacy_migration.json", {"scope": "invalid"})
        self.assertEqual(app.LocalStore().history, [])

    def test_prior_incomplete_migration_marker_is_not_proof_of_legacy_ownership(self):
        self.settings()
        app._atomic_json_write(self.root / "search_history.json", [{"query": "mixed unowned legacy"}])
        app._atomic_json_write(self.root / "search_history/legacy_migration.json",
                               {"version": 1, "scope": self.scope(), "complete": False})
        self.assertEqual(app.LocalStore().history, [])
        self.assertFalse((self.root / "search_history" / f"{self.scope()}.json").exists())

    def test_legacy_file_appearing_after_upgrade_is_not_claimed_by_a_later_login(self):
        store = app.LocalStore()
        self.switch(store)
        app._atomic_json_write(self.root / "search_history.json", [{"query": "restored unowned file"}])
        self.assertEqual(app.LocalStore().history, [])


class HistoryUIIsolationTests(HistoryFixture, unittest.IsolatedAsyncioTestCase):
    make_ui = support.UIVersionTests.make_ui

    def switch_ui(self, ui, phone=PHONE_B, server="http://127.0.0.1:1"):
        self.switch(ui.store, phone, server)
        ui.session["phone"] = phone
        ui.api.set_base_url(server)

    async def test_inflight_ai_answer_cannot_enter_another_account_or_server_history(self):
        for phone, server in ((PHONE_B, "http://127.0.0.1:1"),
                              ("13800000000", SERVER_B), ("", "http://127.0.0.1:1")):
            with self.subTest(phone=phone, server=server):
                ui = self.make_ui("legacy", seeded=True)
                ui.show_primary("search", animate=False)
                ui.aurora_input.value = "private question"
                entered, release = asyncio.Event(), asyncio.Event()

                async def answer(*args):
                    entered.set()
                    await release.wait()
                    return {"answer": "private answer", "messages": [
                        {"role": "assistant", "content": "private answer"}]}

                ui.call_api = AsyncMock(side_effect=answer)
                ui.show_ai_conversation = Mock()
                pending = asyncio.create_task(ui.perform_ai_search())
                await entered.wait()
                self.switch_ui(ui, phone, server)
                release.set()
                await pending
                self.assertEqual(ui.store.history, [])
                ui.show_ai_conversation.assert_not_called()

    async def test_retained_ai_context_cannot_be_sent_from_another_login(self):
        ui = self.make_ui("legacy", seeded=True)
        ui._ai_history_scope = ui._cache_scope()
        ui.ai_context = [{"role": "assistant", "content": "private context"}]
        ui.followup_input = support.ft.TextField(value="followup")
        ui.call_api = AsyncMock()
        self.switch_ui(ui)
        await ui.perform_ai_followup()
        ui.call_api.assert_not_awaited()

    async def test_ai_answer_and_followup_still_persist_the_complete_conversation(self):
        ui = self.make_ui("legacy", seeded=True)
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "private question"
        messages = [{"role": "user", "content": "private question"},
                    {"role": "assistant", "content": "private answer"}]
        ui.call_api = AsyncMock(return_value={"answer": "private answer", "messages": messages})
        await ui.perform_ai_search()
        ui.followup_input.value = "followup question"
        complete = messages + [{"role": "user", "content": "followup question"},
                               {"role": "assistant", "content": "followup answer"}]
        ui.call_api.return_value = {"answer": "followup answer", "messages": complete}
        await ui.perform_ai_followup()
        self.assertEqual(ui.store.history[0]["messages"], complete)
        self.assertEqual(app.LocalStore().history[0]["messages"], complete)

    async def test_inflight_ai_followup_cannot_overwrite_new_account_history(self):
        ui = self.make_ui("legacy", seeded=True)
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "private question"
        messages = [{"role": "user", "content": "private question"},
                    {"role": "assistant", "content": "private answer"}]
        ui.call_api = AsyncMock(return_value={"answer": "private answer", "messages": messages})
        await ui.perform_ai_search()
        original = copy.deepcopy(ui.store.history)
        ui.followup_input.value = "followup question"
        entered, release = asyncio.Event(), asyncio.Event()

        async def answer(*args):
            entered.set()
            await release.wait()
            return {"answer": "private followup answer"}

        ui.call_api = AsyncMock(side_effect=answer)
        pending = asyncio.create_task(ui.perform_ai_followup())
        await entered.wait()
        self.switch_ui(ui)
        ui.store.add_history({"id": "new-account", "query": "keep new account"})
        release.set()
        await pending
        self.assertEqual(ui.store.history[0]["query"], "keep new account")
        self.assertEqual(len(ui.store.history), 1)
        self.switch_ui(ui, "13800000000")
        self.assertEqual(ui.store.history, original)

    async def test_old_clear_confirmation_cannot_erase_new_account_history(self):
        ui = self.make_ui("legacy", seeded=True)
        ui.show_dialog = Mock()
        ui.close_dialog = Mock()
        ui.confirm_clear_history()
        clear_button = ui.show_dialog.call_args.args[2][1]
        self.switch_ui(ui)
        ui.store.add_history({"id": "b", "query": "keep B"})
        clear_button.on_click(None)
        self.assertEqual(ui.store.history[0]["query"], "keep B")


if __name__ == "__main__":
    unittest.main()
