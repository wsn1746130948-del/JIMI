# 测试阅读说明：本文件覆盖“手机Plus额度与到期状态”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Real mobile quota, offline reset, and reconnect upload flows without sockets."""

import asyncio
import io
import json
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from types import MethodType
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_ui_versions as support
from test_ai_catalog_mobile import catalog
import jimitalk_phone as app


def status(phone, *, limit=3, plus_limit=5, enabled=False, **extra):
    now = time.time()
    return {"schema": 1, "phone": phone, "enabled": enabled, "free_question_limit": limit,
            "policy_id": "offline-policy", "reset_seconds": 3600, "reset_anchor": now + 3600,
            "server_time": now, "used": 0, "device_used": 0,
            "plus_question_limit": plus_limit, "plus_used": 0, "plus_device_used": 0,
            **({"expires_at": now + 3600} if enabled else {}), **extra}


class PlusMobileTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    def configured(self, limit=3, enabled=False, plus_limit=5):
        ui = self.make_ui("legacy", seeded=True)
        document = catalog()
        document["profiles"][1]["plus_only"] = True
        ui._ai_release = ui.store.save_ai_config(ui.api.base_url, document)
        self.assertTrue(ui._select_ai_model("deepseek-pro"))
        state = status(ui.phone, limit=limit, plus_limit=plus_limit, enabled=enabled)
        ui._apply_plus_status(state)
        return ui, state

    async def ask(self, ui, question="提问", prompt=app.JIMI_SYSTEM_PROMPT):
        with patch.object(app, "run_desktop_ai", return_value={"answer": "测试回答喵", "messages": []}) as infer:
            result = await ui.call_api(ui._run_ai, question, [], prompt)
        return result, infer

    async def test_oxygen_forward_enables_search_for_one_request_and_uses_existing_quota(self):
        ui, _ = self.configured(limit=2)
        frozen = ui._ai_request_context()
        frozen["profile"] = {**frozen["profile"], "web_search": False}
        before = ui._plus_usage_report()["used"]
        search = {"results": [{"url": "https://fixture.invalid/source", "title": "离线资料"}]}
        completion = {"choices": [{"message": {"content": "测试回答"}}]}
        with patch.object(ui, "_ai_request_context", return_value=frozen), patch.object(
                app.jimi_ai, "_post_json", side_effect=[search, completion]) as transport:
            result = await ui.call_api(ui._run_ai, "测试片名，好看吗？", [], app.JIMI_SYSTEM_PROMPT, None, None, True)
        self.assertIn("/tools/search", transport.call_args_list[0].args[0])
        self.assertIn("/chat/completions", transport.call_args_list[1].args[0])
        self.assertEqual(result["sources"][0]["url"], "https://fixture.invalid/source")
        self.assertFalse(frozen["profile"]["web_search"])
        self.assertEqual(ui._plus_usage_report()["used"], before + 1)

    async def test_each_plus_question_consumes_one_and_exhaustion_blocks_the_provider(self):
        ui, _ = self.configured(limit=2)
        await self.ask(ui)
        self.assertEqual(ui._plus_quota_state()["remaining"], 1)
        await self.ask(ui, "追问", app.GROUP_AI_PROMPT)
        self.assertEqual(ui._plus_quota_state()["remaining"], 0)
        with patch.object(app, "run_desktop_ai") as infer:
            with self.assertRaises(app.ApiError) as caught:
                await ui.call_api(ui._run_ai, "不应发出的第三问")
        self.assertEqual(caught.exception.code, "PLUS_LIMIT_REACHED")
        infer.assert_not_called()

    async def test_failed_requests_never_change_either_usage_bucket_or_schedule_upload(self):
        for paid in (False, True):
            for code in ("AI_HTTP_ERROR", "AI_TIMEOUT", "AI_CONNECTION_ERROR", "AI_INVALID_RESPONSE"):
                with self.subTest(paid=paid, code=code):
                    ui, _ = self.configured(limit=100, enabled=paid, plus_limit=100)
                    before = ui._plus_usage_report()
                    with patch.object(app, "run_desktop_ai", side_effect=app.ApiError("请求失败", code=code)):
                        with self.assertRaises(app.ApiError):
                            await ui.call_api(ui._run_ai, "失败的问题")
                    self.assertEqual(ui._plus_usage_report(), before)
                    self.assertFalse(any(task[0].__name__ == "_plus_question_consumed"
                                         for task in ui.page.scheduled))
                    # A retry still has the reserved slot available and charges once.
                    await self.ask(ui)
                    after = ui._plus_usage_report()
                    bucket = "plus_used" if paid else "used"
                    self.assertEqual(after[bucket], before[bucket] + 1)

    async def test_empty_or_invalid_answers_do_not_count_as_success(self):
        ui, _ = self.configured(limit=1)
        before = ui._plus_usage_report()
        for response in ({}, {"answer": " "}, {"answer": None}, {"answer": ["not text"]}):
            with self.subTest(response=response), patch.object(app, "run_desktop_ai", return_value=response):
                with self.assertRaises(app.ApiError) as caught:
                    await ui.call_api(ui._run_ai, "测试问题")
                self.assertEqual(caught.exception.code, "AI_INVALID_RESPONSE")
                self.assertEqual(ui._plus_usage_report(), before)
        await self.ask(ui)
        self.assertEqual(ui._plus_usage_report()["used"], before["used"] + 1)

    async def test_pending_request_is_not_uploaded_and_releases_allowance_after_failure(self):
        ui, _ = self.configured(limit=1)
        entered, finish = threading.Event(), threading.Event()
        before = ui._plus_usage_report()

        def fail_later(*_):
            entered.set()
            if not finish.wait(5):
                raise AssertionError("test release timed out")
            raise app.ApiError("AI 接口请求失败（400）", code="AI_HTTP_ERROR")

        with patch.object(app, "run_desktop_ai", side_effect=fail_later) as infer:
            first = asyncio.create_task(ui.call_api(ui._run_ai, "等待回答"))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                self.assertEqual(ui._plus_usage_report(), before)
                with self.assertRaises(app.ApiError) as caught:
                    await ui.call_api(ui._run_ai, "不能重复占用最后一次")
                self.assertEqual(caught.exception.code, "PLUS_LIMIT_REACHED")
                infer.assert_called_once()
            finally:
                finish.set()
                with self.assertRaises(app.ApiError):
                    await first
        self.assertEqual(ui._plus_usage_report(), before)
        await self.ask(ui)
        self.assertEqual(ui._plus_quota_state()["remaining"], 0)

    async def test_free_models_are_unmetered_and_membership_selects_its_own_finite_bucket(self):
        ui, state = self.configured(limit=2, plus_limit=3)
        await self.ask(ui)
        ui._select_ai_model("fixture-deepseek")
        for _ in range(3):
            await self.ask(ui)
        ui._select_ai_model("deepseek-pro")
        self.assertEqual(ui._plus_quota_state()["remaining"], 1)
        ui._apply_plus_status(dict(state, enabled=True, expires_at=time.time() + 3600))
        for _ in range(3):
            await self.ask(ui)
        self.assertTrue(ui._plus_quota_state()["limited"])
        self.assertTrue(ui._plus_quota_state()["is_plus"])
        self.assertEqual(ui._plus_quota_state()["remaining"], 0)
        with self.assertRaises(app.ApiError):
            await self.ask(ui)
        ui._apply_plus_status(dict(state, enabled=False))
        self.assertEqual(ui._plus_quota_state()["remaining"], 1)
        ui._apply_plus_status(dict(state, enabled=True, expires_at=time.time() + 3600))
        self.assertEqual(ui._plus_quota_state()["remaining"], 0)
        self.assertEqual(ui._plus_usage_report()["used"], 1)
        self.assertEqual(ui._plus_usage_report()["plus_used"], 3)

    async def test_restart_offline_preserves_counts_and_cached_plus_rights(self):
        ui, state = self.configured()
        await self.ask(ui)
        restored = app.MobileUI(support.FakePage())
        self.addCleanup(restored.stop)
        self.assertEqual(restored._plus_quota_state()["remaining"], 2)
        await self.ask(restored)
        self.assertEqual(restored._plus_quota_state()["remaining"], 1)
        restored._apply_plus_status(dict(state, enabled=True, expires_at=time.time() + 3600))
        plus_restart = app.MobileUI(support.FakePage())
        self.addCleanup(plus_restart.stop)
        self.assertTrue(plus_restart._plus_quota_state()["is_plus"])

    async def test_offline_reset_drops_the_previous_server_baseline(self):
        ui, state = self.configured()
        state.update(used=3, device_used=1)
        ui._apply_plus_status(state)
        self.assertEqual(ui._plus_quota_state()["remaining"], 0)
        with patch.object(app.time, "time", return_value=time.time() + 3601):
            self.assertEqual(ui._plus_quota_state()["remaining"], 3)
            await self.ask(ui)
            self.assertEqual(ui._plus_quota_state()["remaining"], 2)
            self.assertEqual(ui._plus_usage_report()["used"], 1)

    async def test_reconnect_and_repeated_uploads_do_not_double_count_and_grants_arrive_by_heartbeat(self):
        from test_ai_provider_server import isolated_server

        ui, _ = self.configured()
        server, _, databases, client = isolated_server()
        databases["users"][ui.phone] = "offline-fixture"
        server["save_plus_policy"](3, 3600, time.time() + 3600)
        ui._apply_plus_status(server["plus_status_for"](ui.phone))
        await self.ask(ui)

        def route(request, **kwargs):
            path = app.urllib.parse.urlsplit(request.full_url).path
            self.assertIn(path, {"/api/plus_sync", "/api/heartbeat"})
            result = client.post(path, json=json.loads(request.data))
            self.assertEqual(result.status_code, 200)
            return io.BytesIO(result.data)

        with patch.object(app.urllib.request, "urlopen", side_effect=route):
            await ui._sync_plus_usage()
            self.assertEqual(server["plus_status_for"](ui.phone)["used"], 1)
            self.assertEqual(ui._plus_quota_state()["used"], 1)
            ui._queue_plus_sync()
            await ui._sync_plus_usage()
            self.assertEqual(server["plus_status_for"](ui.phone)["used"], 1)
            server["set_user_plus"](ui.phone, True, 3600)
            await ui.call_api(ui.api.heartbeat, ui.phone)
        self.assertTrue(ui._plus_quota_state()["is_plus"])

    async def test_membership_expires_at_the_boundary_without_resetting_trial_usage(self):
        ui, state = self.configured(limit=2)
        await self.ask(ui)
        now = time.time()
        deadline = now + 300
        with patch.object(app.time, "time", return_value=now):
            ui._apply_plus_status(dict(state, enabled=True, server_time=now, expires_at=deadline))
        with patch.object(app.time, "time", return_value=deadline - 0.001):
            self.assertTrue(ui._plus_quota_state()["is_plus"])
            await self.ask(ui)
        with patch.object(app.time, "time", return_value=deadline):
            quota = ui._plus_quota_state()
            self.assertFalse(quota["is_plus"])
            self.assertEqual(quota["remaining"], 1)
            await self.ask(ui)
            self.assertEqual(ui._plus_quota_state()["remaining"], 0)
            with self.assertRaises(app.ApiError) as caught:
                await self.ask(ui)
            self.assertEqual(caught.exception.code, "PLUS_LIMIT_REACHED")
            ui._select_ai_model("fixture-deepseek")
            await self.ask(ui)

    async def test_cached_expiry_uses_server_clock_and_survives_an_offline_restart(self):
        ui, state = self.configured(limit=1)
        device_now = time.time()
        server_now = device_now + 600
        deadline = server_now + 120
        with patch.object(app.time, "time", return_value=device_now):
            ui._apply_plus_status(dict(state, enabled=True, server_time=server_now, expires_at=deadline))
        restored = app.MobileUI(support.FakePage())
        self.addCleanup(restored.stop)
        with patch.object(app.time, "time", return_value=device_now + 119):
            self.assertTrue(restored._plus_quota_state()["is_plus"])
        with patch.object(app.time, "time", return_value=device_now + 120):
            self.assertFalse(restored._plus_quota_state()["is_plus"])
            await self.ask(restored)
            self.assertEqual(restored._plus_quota_state()["remaining"], 0)

    async def test_legacy_membership_without_expiry_does_not_grant_permanent_access(self):
        ui, state = self.configured(limit=0)
        ui._apply_plus_status(dict(state, enabled=True))
        self.assertFalse(ui._plus_quota_state()["is_plus"])
        with self.assertRaises(app.ApiError) as caught:
            await self.ask(ui)
        self.assertEqual(caught.exception.code, "PLUS_LIMIT_REACHED")

    async def test_offline_heartbeat_refreshes_an_expired_membership_notice(self):
        ui, _ = self.configured(enabled=True)
        ui._refresh_plus_quota_ui = Mock()
        ui.call_api = AsyncMock(side_effect=app.ApiError("离线", code="CONNECTION_ERROR"))
        ui._heartbeat_generation = 12

        class OneCycle:
            def clear(self):
                pass

            async def wait(self):
                ui._stopped = True

        await ui.heartbeat_loop(12, OneCycle())
        ui._refresh_plus_quota_ui.assert_called_once()

    async def test_simultaneous_questions_share_one_device_and_cannot_overspend(self):
        ui, _ = self.configured(limit=2)
        with patch.object(app, "run_desktop_ai", return_value={"answer": "喵"}) as infer:
            results = await asyncio.gather(*(ui.call_api(ui._run_ai, "并发问题") for _ in range(6)),
                                           return_exceptions=True)
        self.assertEqual(sum(isinstance(item, dict) for item in results), 2)
        self.assertEqual(infer.call_count, 2)
        self.assertEqual(ui._plus_quota_state()["used"], 2)
        self.assertEqual(len(ui._plus_device_id()), 32)

    def prepare_group(self, ui):
        ui.active_chat = {"type": "group", "id": "fixture-group", "name": "群聊"}
        ui.chat_input = app.ft.TextField(value="@小基米 群内问题")
        ui.page.attach(ui.chat_input)
        ui._group_member_details = Mock(return_value=[{"phone": app.AI_ID, "nickname": app.AI_NAME}])
        ui._publish_outgoing = Mock()
        ui._confirm_outgoing = Mock()
        ui.load_chat_messages = AsyncMock()
        ui._scroll_chat_to_latest = AsyncMock()
        ui.show_snack = Mock()

    async def test_group_mentions_count_once_and_failed_chat_connection_does_not_consume(self):
        ui, _ = self.configured()
        self.prepare_group(ui)
        ui.api.send_message = MethodType(lambda client, *args: {"status": "success"}, ui.api)
        ui.api.group_ai_begin = MethodType(lambda client, *args: {"message_id": "fixture-ai"}, ui.api)
        completes = []
        ui.api.group_ai_complete = MethodType(lambda client, *args: completes.append(args) or {"status": "success"}, ui.api)
        with patch.object(app, "run_desktop_ai", return_value={"answer": "群里回答喵"}) as infer:
            await ui.send_chat_message()
        self.assertEqual(infer.call_count, 1)
        self.assertEqual(len(completes), 1)
        self.assertEqual(ui._plus_quota_state()["used"], 1)
        ui.chat_input.value = "@小基米 离线问题"

        def offline(client, *args):
            raise app.ApiError("聊天服务端离线", code="CONNECTION_ERROR")

        ui.api.send_message = MethodType(offline, ui.api)
        with patch.object(app, "run_desktop_ai") as infer:
            await ui.send_chat_message()
        infer.assert_not_called()
        self.assertEqual(ui._plus_quota_state()["used"], 1)

    async def test_zero_personal_allowance_does_not_block_search_or_managed_group_with_old_cache(self):
        ui, _ = self.configured(limit=0)
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "本地资料"
        ui._search_catalogs[ui._cache_scope()] = {}
        ui.render_normal_search_results = Mock()
        await ui.perform_normal_search()
        ui.render_normal_search_results.assert_called_once()
        self.prepare_group(ui)
        ui._show_plus_quota_hint = Mock()
        sent = []
        ui.api.send_message = MethodType(lambda client, *args: sent.append(args) or
                                        {"group_ai_handled": True}, ui.api)
        await ui.send_chat_message()
        self.assertEqual(len(sent), 1)
        ui._show_plus_quota_hint.assert_not_called()
        self.assertEqual(ui._plus_quota_state()["used"], 0)

    async def test_missing_rules_and_corrupt_count_do_not_grant_free_questions(self):
        ui, state = self.configured()
        ui._apply_plus_status(dict(state, free_question_limit=None))
        with self.assertRaises(app.ApiError) as caught:
            await self.ask(ui)
        self.assertEqual(caught.exception.code, "PLUS_STATUS_UNAVAILABLE")
        ui._apply_plus_status(state)
        scope = ui._cache_scope()
        path = ui.store.root / "ai_question_counts" / f"{scope}.json"
        app._atomic_json_write(path, {"bad": "record"})
        with self.assertRaises(app.ApiError) as caught:
            await self.ask(ui)
        self.assertEqual(caught.exception.code, "PLUS_COUNTER_UNAVAILABLE")

    async def test_plus_requires_configured_finite_rules_and_membership_survives_exhaustion(self):
        ui, state = self.configured(enabled=True, plus_limit=1)
        await self.ask(ui)
        self.assertTrue(ui._plus_quota_state()["is_plus"])
        self.assertEqual(ui._plus_quota_state()["remaining"], 0)
        with self.assertRaises(app.ApiError) as caught:
            await self.ask(ui)
        self.assertEqual(caught.exception.code, "PLUS_LIMIT_REACHED")
        for key in ("plus_question_limit", "plus_used", "plus_device_used"):
            state.pop(key)
        ui._apply_plus_status(state)
        self.assertTrue(ui._plus_quota_state()["needs_sync"])
        with self.assertRaises(app.ApiError) as caught:
            await self.ask(ui)
        self.assertEqual(caught.exception.code, "PLUS_STATUS_UNAVAILABLE")
        ui._select_ai_model("fixture-deepseek")
        await self.ask(ui)

    async def test_plus_baselines_reset_offline_and_both_ledgers_upload_after_expiry(self):
        ui, state = self.configured(limit=3, plus_limit=5)
        await self.ask(ui)
        ui._apply_plus_status(dict(state, enabled=True, expires_at=time.time() + 300,
                                   plus_used=2, plus_device_used=0))
        self.assertEqual(ui._plus_quota_state()["remaining"], 3)
        await self.ask(ui)
        self.assertEqual(ui._plus_quota_state()["remaining"], 2)
        report = ui._plus_usage_report()
        self.assertEqual((report["used"], report["plus_used"]), (1, 1))
        # Repeated acknowledgements merge high-water marks, never re-consume.
        acknowledgement = dict(state, enabled=False, used=1, device_used=1,
                               plus_used=3, plus_device_used=1)
        ui._apply_plus_status(acknowledgement)
        ui._apply_plus_status(acknowledgement)
        self.assertEqual(ui._plus_quota_state()["remaining"], 2)
        self.assertEqual(ui._plus_usage_report()["plus_used"], 1)
        ui._apply_plus_status(dict(acknowledgement, enabled=True, expires_at=time.time() + 7200))
        with patch.object(app.time, "time", return_value=time.time() + 3601):
            quota = ui._plus_quota_state()
            self.assertEqual(quota["remaining"], 5)
            self.assertTrue(quota["window_id"].endswith(":plus"))
            await self.ask(ui)
            self.assertEqual(ui._plus_quota_state()["remaining"], 4)

    async def test_concurrent_plus_questions_share_the_finite_plus_bucket(self):
        ui, _ = self.configured(limit=0, enabled=True, plus_limit=2)
        with patch.object(app, "run_desktop_ai", return_value={"answer": "喵"}) as infer:
            results = await asyncio.gather(*(ui.call_api(ui._run_ai, "会员并发问题") for _ in range(6)),
                                           return_exceptions=True)
        self.assertEqual(sum(isinstance(item, dict) for item in results), 2)
        self.assertEqual(infer.call_count, 2)
        self.assertEqual(ui._plus_usage_report()["used"], 0)
        self.assertEqual(ui._plus_usage_report()["plus_used"], 2)

    def test_stale_heartbeat_cannot_undo_newer_membership_policy_or_admin_limit(self):
        ui, state = self.configured(enabled=True)
        base = state["server_time"]
        newer = dict(state, server_time=base + 10, enabled=False, free_question_limit=1,
                     plus_question_limit=2, policy_id="new-policy")
        ui._apply_plus_status(newer)
        ui._apply_plus_status(dict(state, server_time=base + 5, plus_question_limit=999))
        self.assertEqual(ui._current_plus_state()["status"]["policy_id"], "new-policy")
        self.assertFalse(ui._plus_quota_state()["is_plus"])
        self.assertEqual(ui._plus_quota_state()["total"], 1)
        ui._apply_plus_status(dict(newer, server_time=base + 20, free_question_limit=0))
        self.assertEqual(ui._plus_quota_state()["total"], 0)

    async def test_queued_ai_request_is_cancelled_before_it_can_charge_another_account(self):
        ui, _ = self.configured(enabled=True, plus_limit=2)
        initiating_scope = ui._cache_scope()
        captured = asyncio.Event()
        release = threading.Event()
        original_context = ui._ai_request_context

        def capture():
            context = original_context()
            captured.set()
            return context

        executor = ThreadPoolExecutor(max_workers=1)
        asyncio.get_running_loop().set_default_executor(executor)
        blocker = asyncio.get_running_loop().run_in_executor(None, release.wait)
        with patch.object(ui, "_ai_request_context", side_effect=capture), \
                patch.object(app, "run_desktop_ai") as infer:
            task = asyncio.create_task(ui.call_api(ui._run_ai, "来自A账号的问题"))
            try:
                await asyncio.wait_for(captured.wait(), 2)
                ui.session["phone"] = "13911111111"
                ui._apply_plus_status(status(ui.phone, enabled=True, plus_limit=20))
                release.set()
                await blocker
                with self.assertRaises(app.ApiError) as caught:
                    await task
                self.assertEqual(caught.exception.code, "AI_CONTEXT_CHANGED")
                infer.assert_not_called()
                self.assertEqual(ui._plus_usage_report()["plus_used"], 0)
                original = ui._current_plus_state(initiating_scope)
                window, _ = app.jimi_ai.quota_window(original["status"], time.time(), plus=True)
                self.assertEqual(ui.store.question_counter().used(initiating_scope, window), 0)
            finally:
                release.set()

    def test_model_and_counter_stay_bound_to_the_initiating_request_during_execution(self):
        ui, _ = self.configured(enabled=True, plus_limit=2)
        context = ui._ai_request_context()
        ui._select_ai_model("fixture-deepseek")
        with patch.object(app, "run_desktop_ai", return_value={"answer": "喵"}) as infer:
            ui._run_ai("已经提交的问题", _context=context)
        self.assertEqual(infer.call_args.args[3]["id"], "deepseek-pro")
        self.assertEqual(ui._plus_usage_report()["plus_used"], 1)
        self.assertFalse(ui._plus_quota_state()["limited"])

    def test_queued_context_reevaluates_expiry_and_admin_reduction_before_consuming(self):
        ui, state = self.configured(limit=1, enabled=True, plus_limit=2)
        now = state["server_time"]
        with patch.object(app.time, "time", return_value=now):
            ui._apply_plus_status(dict(state, expires_at=now + 1))
            context = ui._ai_request_context()
        with patch.object(app.time, "time", return_value=now + 2), \
                patch.object(app, "run_desktop_ai", return_value={"answer": "喵"}):
            ui._run_ai("排队期间到期", _context=context)
            self.assertFalse(ui._plus_quota_state()["is_plus"])
            self.assertEqual(ui._plus_usage_report()["used"], 1)
            self.assertEqual(ui._plus_usage_report()["plus_used"], 0)
        ui._apply_plus_status(dict(state, server_time=now + 3, expires_at=now + 3600))
        context = ui._ai_request_context()
        ui._apply_plus_status(dict(state, server_time=now + 4, expires_at=now + 3600,
                                   plus_question_limit=0))
        with patch.object(app, "run_desktop_ai") as infer, self.assertRaises(app.ApiError):
            ui._run_ai("排队期间被降额", _context=context)
        infer.assert_not_called()
        self.assertEqual(ui._plus_usage_report()["plus_used"], 0)

    async def test_default_no_reset_policy_syncs_free_and_paid_high_water_marks_without_double_counting(self):
        from test_ai_provider_server import isolated_server

        ui, _ = self.configured()
        server, _, databases, client = isolated_server()
        databases["users"][ui.phone] = "offline-fixture"
        initial_policy_id = server["load_plus_store"]()["policy_id"]
        server["save_plus_policy"](3, plus_question_limit=5)
        self.assertEqual(server["load_plus_store"]()["policy_id"], initial_policy_id)
        ui._apply_plus_status(server["plus_status_for"](ui.phone))
        await self.ask(ui)
        server["set_user_plus"](ui.phone, True, 3600)
        ui._apply_plus_status(server["plus_status_for"](ui.phone))
        await self.ask(ui)
        await self.ask(ui)
        server["set_user_plus"](ui.phone, False)
        ui._apply_plus_status(server["plus_status_for"](ui.phone))
        self.assertEqual((ui._plus_usage_report()["used"], ui._plus_usage_report()["plus_used"]), (1, 2))

        def route(request, **kwargs):
            path = app.urllib.parse.urlsplit(request.full_url).path
            self.assertEqual(path, "/api/plus_sync")
            response = client.post(path, json=json.loads(request.data))
            self.assertEqual(response.status_code, 200)
            return io.BytesIO(response.data)

        with patch.object(app.urllib.request, "urlopen", side_effect=route):
            await ui._sync_plus_usage()
            ui._queue_plus_sync()
            await ui._sync_plus_usage()
        merged = server["plus_status_for"](ui.phone)
        self.assertEqual((merged["used"], merged["plus_used"]), (1, 2))
        self.assertEqual(ui._plus_quota_state()["remaining"], 2)

    async def test_queued_heartbeats_keep_headers_device_and_both_usage_counts_with_their_account(self):
        ui, _ = self.configured(enabled=True, plus_limit=10)
        await self.ask(ui)
        first_phone = ui.phone
        captured = []
        release = threading.Event()
        first_ready, second_ready = asyncio.Event(), asyncio.Event()
        calls = 0
        executor = ThreadPoolExecutor(max_workers=1)
        blocker = asyncio.get_running_loop().run_in_executor(executor, release.wait)

        def lane(_):
            nonlocal calls
            calls += 1
            (first_ready if calls == 1 else second_ready).set()
            return executor

        def response(request, **_):
            captured.append((request.get_header("X-jimi-account"), json.loads(request.data)))
            return io.BytesIO(b'{"status":"success"}')

        with patch.object(ui, "_request_executor", side_effect=lane), \
                patch.object(ui, "_plus_device_id", side_effect=lambda **_: "a" * 32 if ui.phone == first_phone else "b" * 32), \
                patch.object(app.urllib.request, "urlopen", side_effect=response):
            first = asyncio.create_task(ui.call_api(ui.api.heartbeat, first_phone))
            try:
                await asyncio.wait_for(first_ready.wait(), 2)
                ui.session["phone"] = "13911111111"
                ui._apply_plus_status(status(ui.phone, enabled=True, plus_limit=10))
                quota = ui._quota_state_for_profile({"plus_only": True})
                for _ in range(7):
                    ui.store.question_counter().consume(ui._cache_scope(), 10, quota["window_id"])
                second = asyncio.create_task(ui.call_api(ui.api.heartbeat, ui.phone))
                await asyncio.wait_for(second_ready.wait(), 2)
                release.set()
                await blocker
                await asyncio.gather(first, second)
            finally:
                release.set()
                executor.shutdown(wait=False)
        self.assertEqual([item[0] for item in captured], [first_phone, ui.phone])
        self.assertEqual([item[1]["phone"] for item in captured], [first_phone, ui.phone])
        self.assertEqual([item[1]["plus_device_id"] for item in captured], ["a" * 32, "b" * 32])
        self.assertEqual([item[1]["plus_usage"]["plus_used"] for item in captured], [1, 7])


if __name__ == "__main__":
    unittest.main()
