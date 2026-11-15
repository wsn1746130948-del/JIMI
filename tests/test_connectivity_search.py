# 测试阅读说明：本文件覆盖“搜索请求与断线状态反馈”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline networking/UI regressions. No real socket, account or AI is used."""

import asyncio
import json
import threading
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, Mock

import test_ui_versions as support
from jimitalk_phone import ApiError


class ConnectivitySearchTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    def search_ui(self):
        ui = self.make_ui("legacy", seeded=True)
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "测试"
        ui.render_normal_search_results = Mock()
        return ui

    @staticmethod
    async def background_refresh(ui):
        handler, args, kwargs = next(task for task in reversed(ui.page.scheduled)
                                     if task[0].__name__ == "_refresh_normal_search")
        await handler(*args, **kwargs)

    async def test_heartbeat_clears_old_network_warning_without_claiming_cache_synced(self):
        ui = self.make_ui("legacy", seeded=True)
        scope = ui._cache_scope()
        ui._contacts_status = ui._sync_status()
        ui._show_sync_error(ui._contacts_status, scope, ApiError("offline", code="TIMEOUT"), "列表暂未同步")

        def heartbeat(client, phone):
            return {"status": "success"}

        ui.api.heartbeat = types.MethodType(heartbeat, ui.api)
        await ui.call_api(ui.api.heartbeat, ui.phone)
        self.assertEqual(ui._contacts_status.controls[1].value, "")
        self.assertFalse(ui._sync_connection[scope])

    async def test_business_error_is_not_labeled_as_a_disconnection(self):
        ui = self.make_ui("legacy", seeded=True)
        ui.call_api = AsyncMock(side_effect=ApiError("需要重新确认协议", code="POLICY_REQUIRED"))
        ui._contacts_status = ui._sync_status()
        await ui.refresh_contacts()
        self.assertEqual(ui._contacts_status.controls[1].value, "需要重新确认协议")
        self.assertIsNot(ui._sync_connection.get(ui._cache_scope()), False)

    async def test_network_error_only_says_this_list_needs_retry(self):
        ui = self.make_ui("legacy", seeded=True)
        ui.call_api = AsyncMock(side_effect=ApiError("offline", code="CONNECTION_ERROR"))
        ui._contacts_status = ui._sync_status()
        await ui.refresh_contacts()
        self.assertEqual(ui._contacts_status.controls[1].value, "列表暂未同步，正在重试…")
        self.assertFalse(ui._sync_connection[ui._cache_scope()])

    async def test_unchanged_contacts_poll_does_not_rebuild_the_page_during_navigation(self):
        ui = self.make_ui("legacy", seeded=True)
        ui.render_contact_list = Mock()
        ui._update_friend_request_badge = Mock(wraps=ui._update_friend_request_badge)
        ui.call_api = AsyncMock(return_value={"friends": ui.friends, "groups": ui.groups})
        await ui.refresh_contacts()
        ui.render_contact_list.assert_not_called()
        ui._update_friend_request_badge.assert_not_called()
        ui.call_api.return_value = {"friends": [{"phone": "13900000000", "nickname": "更新昵称"}],
                                    "groups": ui.groups}
        await ui.refresh_contacts()
        ui.render_contact_list.assert_called_once_with(update=True)

    async def test_cached_search_appears_before_background_request_and_survives_failure(self):
        ui = self.search_ui()
        catalog = {"测试,本地": ["https://example.invalid/local"]}
        ui.store.write_cache(ui._cache_scope(), "search_catalog", json.dumps({"video_db": catalog}), 1)
        ui.call_api = AsyncMock(side_effect=ApiError("offline", code="CONNECTION_ERROR"))
        await ui.perform_normal_search()
        ui.call_api.assert_not_awaited()
        ui.render_normal_search_results.assert_called_once_with("测试", [
            {"title": "测试 / 本地", "url": "https://example.invalid/local"}])
        await self.background_refresh(ui)
        self.assertEqual(ui.render_normal_search_results.call_count, 1)
        self.assertNotIn("搜索失败", support.labels(ui.search_result_host))
        self.assertEqual(sum(item.get("query") == "测试" for item in ui.store.history), 1)

    async def test_fresh_catalog_is_reused_without_a_second_download(self):
        ui = self.search_ui()
        ui.call_api = AsyncMock(return_value={"video_db": {"测试": "https://example.invalid/live"}})
        await ui.perform_normal_search()
        await ui.perform_normal_search()
        ui.call_api.assert_awaited_once()
        self.assertEqual(ui.render_normal_search_results.call_count, 2)

    async def test_empty_catalog_is_valid_and_cached(self):
        ui = self.search_ui()
        ui.call_api = AsyncMock(return_value={"video_db": {}})
        await ui.perform_normal_search()
        await ui.perform_normal_search()
        ui.call_api.assert_awaited_once()
        ui.render_normal_search_results.assert_called_with("测试", [])

    async def test_changed_background_results_update_one_history_item(self):
        ui = self.search_ui()
        ui._search_catalogs[ui._cache_scope()] = {"测试": "https://example.invalid/old"}
        ui.call_api = AsyncMock(return_value={"video_db": {"测试": "https://example.invalid/new"}})
        await ui.perform_normal_search()
        await self.background_refresh(ui)
        self.assertEqual(sum(item.get("query") == "测试" for item in ui.store.history), 1)
        self.assertEqual(ui.store.history[0]["results"][0]["url"], "https://example.invalid/new")

    async def test_identical_refresh_does_not_repaint_or_duplicate_history(self):
        ui = self.search_ui()
        catalog = {"测试": "https://example.invalid/same"}
        ui._search_catalogs[ui._cache_scope()] = catalog
        ui.call_api = AsyncMock(return_value={"video_db": catalog})
        await ui.perform_normal_search()
        await self.background_refresh(ui)
        self.assertEqual(ui.render_normal_search_results.call_count, 1)
        self.assertEqual(sum(item.get("query") == "测试" for item in ui.store.history), 1)

    async def test_concurrent_catalog_requests_share_one_fetch(self):
        ui = self.search_ui()
        entered, release = asyncio.Event(), asyncio.Event()

        async def fetch(*args):
            entered.set()
            await release.wait()
            return {"video_db": {"测试": "https://example.invalid/one"}}

        ui.call_api = AsyncMock(side_effect=fetch)
        first = asyncio.create_task(ui._get_search_catalog(ui._cache_scope()))
        await entered.wait()
        second = asyncio.create_task(ui._get_search_catalog(ui._cache_scope()))
        await asyncio.sleep(0)
        release.set()
        self.assertEqual(await first, await second)
        ui.call_api.assert_awaited_once()
        self.assertFalse(ui._search_catalog_requests)

    async def test_old_search_cannot_overwrite_newer_query(self):
        ui = self.search_ui()
        entered, release = asyncio.Event(), asyncio.Event()

        async def fetch(*args):
            entered.set()
            await release.wait()
            return {"video_db": {"测试": "https://example.invalid/old", "新词": "https://example.invalid/new"}}

        ui.call_api = AsyncMock(side_effect=fetch)
        old = asyncio.create_task(ui.perform_normal_search())
        await entered.wait()
        ui.aurora_input.value = "新词"
        new = asyncio.create_task(ui.perform_normal_search())
        await asyncio.sleep(.01)
        release.set()
        await asyncio.gather(old, new)
        ui.render_normal_search_results.assert_called_once_with("新词", [
            {"title": "新词", "url": "https://example.invalid/new"}])
        ui.call_api.assert_awaited_once()

    async def test_cancelling_one_search_keeps_the_shared_download_alive(self):
        ui = self.search_ui()
        entered, release = asyncio.Event(), asyncio.Event()

        async def fetch(*args):
            entered.set()
            await release.wait()
            return {"video_db": {}}

        ui.call_api = AsyncMock(side_effect=fetch)
        first = asyncio.create_task(ui._get_search_catalog(ui._cache_scope()))
        await entered.wait()
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        second = asyncio.create_task(ui._get_search_catalog(ui._cache_scope()))
        await asyncio.sleep(0)
        release.set()
        self.assertEqual(await second, {})
        self.assertFalse(ui._search_catalog_requests)
        ui.call_api.assert_awaited_once()

    async def test_leaving_page_or_account_blocks_old_search_result(self):
        for switch_account in (False, True):
            ui = self.search_ui()
            generation, scope, host = ui._normal_search_generation, ui._cache_scope(), ui.search_result_host
            ui.call_api = AsyncMock(return_value={"video_db": {"测试": "https://example.invalid/old"}})
            if switch_account:
                ui.session["phone"] = "13700000000"
            else:
                ui.active_tab = "mine"
            await ui._refresh_normal_search("测试", generation, scope, host)
            ui.render_normal_search_results.assert_not_called()

    async def test_known_full_ban_cannot_use_cached_search(self):
        ui = self.search_ui()
        ui._search_catalogs[ui._cache_scope()] = {"测试": "https://example.invalid/old"}
        ui._full_account_ban = {"mode": "full", "message": "封禁"}
        ui.show_snack = Mock()
        ui.call_api = AsyncMock()
        await ui.perform_normal_search()
        ui.render_normal_search_results.assert_not_called()
        ui.call_api.assert_not_awaited()

    async def test_completed_request_after_ban_does_not_touch_the_search_host(self):
        ui = self.search_ui()
        scope, host = ui._cache_scope(), ui.search_result_host

        async def fetch(*args):
            ui._full_account_ban = {"mode": "full", "message": "封禁"}
            raise ApiError("封禁", code="ACCOUNT_FULL_BANNED")

        ui.call_api = AsyncMock(side_effect=fetch)
        host.update = Mock()
        await ui._refresh_normal_search("测试", ui._normal_search_generation, scope, host)
        host.update.assert_not_called()
        ui.render_normal_search_results.assert_not_called()

    async def test_stop_closes_workers_and_blocks_new_requests(self):
        ui = self.make_ui("legacy", seeded=True)
        worker = ui._request_executor("requests")
        ui.stop()
        with self.assertRaises(ApiError) as caught:
            await ui.call_api(ui.api.get, "/synthetic")
        self.assertEqual(caught.exception.code, "CLIENT_STOPPED")
        self.assertFalse(ui._api_workers)
        self.assertTrue(worker._shutdown)

    async def test_disconnected_queued_search_resumes_without_a_stuck_spinner(self):
        ui = self.search_ui()
        loop = asyncio.get_running_loop()
        release = threading.Event()
        worker = ui._request_executor("requests")
        blockers = [loop.run_in_executor(worker, release.wait, 3) for _ in range(4)]

        def get(client, path):
            return {"video_db": {"测试": "https://example.invalid/resumed"}}

        ui.api.get = types.MethodType(get, ui.api)
        try:
            request = asyncio.create_task(ui.perform_normal_search())
            for _ in range(100):
                if ui._normal_search_pending is not None and ui._search_catalog_requests:
                    break
                await asyncio.sleep(.005)
            self.assertIsNotNone(ui._normal_search_pending)
            ui.stop()
            await asyncio.wait_for(request, .5)
            await ui._resume_online_tasks()
            handler, args, kwargs = next(task for task in reversed(ui.page.scheduled)
                                         if task[0].__name__ == "perform_normal_search")
            await handler(*args, **kwargs)
            ui.render_normal_search_results.assert_called_once_with("测试", [
                {"title": "测试", "url": "https://example.invalid/resumed"}])
            self.assertIsNone(ui._normal_search_pending)
        finally:
            release.set()
            await asyncio.gather(*blockers)

    async def test_api_and_heartbeat_do_not_wait_for_busy_default_executor(self):
        ui = self.make_ui("legacy", seeded=True)
        loop = asyncio.get_running_loop()
        default = ThreadPoolExecutor(max_workers=1)
        loop.set_default_executor(default)
        release = threading.Event()
        entered = asyncio.Event()

        def blocking_default():
            loop.call_soon_threadsafe(entered.set)
            release.wait(3)

        occupied = loop.run_in_executor(None, blocking_default)

        def heartbeat(client, phone):
            return threading.current_thread().name

        def get(client, path):
            return threading.current_thread().name

        ui.api.heartbeat = types.MethodType(heartbeat, ui.api)
        ui.api.get = types.MethodType(get, ui.api)
        try:
            await entered.wait()
            health = await asyncio.wait_for(ui.call_api(ui.api.heartbeat, ui.phone), .5)
            request = await asyncio.wait_for(ui.call_api(ui.api.get, "/synthetic"), .5)
            self.assertTrue(health.startswith("jimi-heartbeat"))
            self.assertTrue(request.startswith("jimi-requests"))
        finally:
            release.set()
            await occupied

    async def test_heartbeat_does_not_wait_for_four_slow_api_requests(self):
        ui = self.make_ui("legacy", seeded=True)
        release = threading.Event()
        workers = []

        def get(client, path):
            release.wait(3)
            return {}

        def heartbeat(client, phone):
            return {"status": "success"}

        ui.api.get = types.MethodType(get, ui.api)
        ui.api.heartbeat = types.MethodType(heartbeat, ui.api)
        try:
            workers = [asyncio.create_task(ui.call_api(ui.api.get, "/synthetic")) for _ in range(4)]
            await asyncio.sleep(.03)
            result = await asyncio.wait_for(ui.call_api(ui.api.heartbeat, ui.phone), .5)
            self.assertEqual(result["status"], "success")
        finally:
            release.set()
            await asyncio.gather(*workers)
