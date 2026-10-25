"""Real mobile quota, offline reset, and reconnect upload flows without sockets."""

import asyncio
import io
import json
import time
from types import MethodType
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_ui_versions as support
from test_ai_catalog_mobile import catalog
import jimitalk_phone as app


def status(phone, *, limit=3, enabled=False, **extra):
    now = time.time()
    return {"schema": 1, "phone": phone, "enabled": enabled, "free_question_limit": limit,
            "policy_id": "offline-policy", "reset_seconds": 3600, "reset_anchor": now + 3600,
            "server_time": now, "used": 0, "device_used": 0,
            **({"expires_at": now + 3600} if enabled else {}), **extra}


class PlusMobileTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    def configured(self, limit=3, enabled=False):
        ui = self.make_ui("legacy", seeded=True)
        document = catalog()
        document["profiles"][1]["plus_only"] = True
        ui._ai_release = ui.store.save_ai_config(ui.api.base_url, document)
        self.assertTrue(ui._select_ai_model("deepseek-pro"))
        state = status(ui.phone, limit=limit, enabled=enabled)
        ui._apply_plus_status(state)
        return ui, state

    async def ask(self, ui, question="提问", prompt=app.JIMI_SYSTEM_PROMPT):
        with patch.object(app, "run_desktop_ai", return_value={"answer": "测试回答喵", "messages": []}) as infer:
            result = await ui.call_api(ui._run_ai, question, [], prompt)
        return result, infer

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

    async def test_free_models_and_plus_users_are_unlimited_and_revocation_keeps_prior_usage(self):
        ui, state = self.configured(limit=2)
        await self.ask(ui)
        ui._select_ai_model("fixture-deepseek")
        for _ in range(3):
            await self.ask(ui)
        ui._select_ai_model("deepseek-pro")
        self.assertEqual(ui._plus_quota_state()["remaining"], 1)
        ui._apply_plus_status(dict(state, enabled=True, expires_at=time.time() + 3600))
        for _ in range(4):
            await self.ask(ui)
        self.assertFalse(ui._plus_quota_state()["limited"])
        ui._apply_plus_status(dict(state, enabled=False))
        self.assertEqual(ui._plus_quota_state()["remaining"], 1)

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


if __name__ == "__main__":
    unittest.main()
