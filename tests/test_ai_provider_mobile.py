# 测试阅读说明：本文件覆盖“手机端服务商切换”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Provider sync and actual mobile AI flows with temporary storage and no network."""

import asyncio
import io
import json
import unittest
from unittest.mock import patch

import test_ui_versions as support
import jimitalk_phone as app


def release(revision="release-one", provider="deepseek", api_key="sk-offline-fixture-one"):
    return {"schema": 1, "revision": revision, "profile": {
        "id": "fixture-" + provider, "name": provider, "provider": provider,
        "base_url": "https://api.deepseek.com" if provider == "deepseek" else "https://offline.invalid/v1",
        "model": "deepseek-flash" if provider == "deepseek" else "fixture-model",
        "api_key": api_key, "web_search": provider == "deepseek",
    }}


def ai_response():
    return {"choices": [{"message": {"content": "测试回答喵"}}], "model": "deepseek-flash",
            "jimi_search_status": "success", "jimi_sources": []}


class AIProviderMobileTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    async def sync(self, ui, payload=None, error=None):
        with patch.object(app.ApiClient, "check_ai_config", return_value=payload, side_effect=error) as check:
            await ui._refresh_ai_config(ui.api.base_url)
        return check

    async def test_startup_schedules_one_nonblocking_check_across_mounts(self):
        ui = self.make_ui("legacy", seeded=True)
        ui._start_ai_config_sync()
        ui.mount()
        ui.mount_shell()
        tasks = [task for task in ui.page.scheduled if task[0].__name__ == "_refresh_ai_config"]
        self.assertEqual(len(tasks), 1)
        self.assertIsNone(ui._ai_release)
        self.urlopen.assert_not_called()

    async def test_speech_catalog_is_independent_of_chat_updates(self):
        ui = self.make_ui("new", seeded=True)
        ui._ai_release = release()
        data = {"name": "test", "voices": ["alpha", "beta"]}
        with patch.object(ui.store, "save_ai_config") as save:
            await self.sync(ui, {"configured": True, "updated": False,
                                 "speech": dict(data, api_key="discard", base_url="discard")})
            self.assertEqual(ui._speech_config, data)
            await self.sync(ui, {"configured": False, "speech": {"name": "test", "voices": [""]}})
            self.assertIsNone(ui._speech_config)
            save.assert_not_called()

    async def test_fresh_release_replaces_cached_key_and_survives_offline_restart(self):
        ui = self.make_ui("legacy", seeded=True)
        old, new = release(), release("release-two", api_key="sk-offline-fixture-two")
        ui._ai_release = ui.store.save_ai_config(ui.api.base_url, old)
        check = await self.sync(ui, {"status": "success", "configured": True, "updated": True, "config": new})
        check.assert_called_once_with(old["revision"])
        self.assertEqual(ui._ai_release, new)
        path = ui.store.ai_config_path(ui.api.base_url)
        self.assertEqual(len(list(path.parent.glob("*.json"))), 1)
        self.assertNotIn(old["profile"]["api_key"], path.read_text(encoding="utf-8"))
        self.assertNotIn(new["profile"]["api_key"], path.read_text(encoding="utf-8"))

        restored = app.MobileUI(support.FakePage())
        self.addCleanup(restored.stop)
        self.assertEqual(restored._ai_release, new)
        await self.sync(restored, error=app.ApiError("离线", code="CONNECTION_ERROR"))
        self.assertEqual(restored._ai_release, new)
        with patch.object(app.jimi_ai, "request_completion", return_value=ai_response()) as infer:
            result = await restored.call_api(restored._run_ai, "客户端直连测试", [])
        self.assertEqual(result["answer"], "测试回答喵")
        self.assertEqual(infer.call_args.args[0]["api_key"], new["profile"]["api_key"])

    async def test_unchanged_missing_old_server_or_invalid_release_keeps_working_config(self):
        ui = self.make_ui("legacy", seeded=True)
        good = release()
        ui._ai_release = ui.store.save_ai_config(ui.api.base_url, good)
        path = ui.store.ai_config_path(ui.api.base_url)
        original = path.read_bytes()
        bad = release("invalid")
        bad["profile"]["api_key"] = ""
        cases = [
            ({"configured": True, "updated": False, "revision": good["revision"]}, None),
            ({"configured": False, "updated": False}, None),
            ({"configured": True, "updated": True, "config": bad}, None),
            ({"configured": True, "updated": True, "config": None}, None),
            (None, app.ApiError("旧服务端没有此接口", code="HTTP_404")),
        ]
        for payload, error in cases:
            with self.subTest(payload=payload, error=error):
                await self.sync(ui, payload, error)
                self.assertEqual(ui._ai_release, good)
                self.assertEqual(path.read_bytes(), original)

    async def test_failed_disk_write_does_not_replace_active_key(self):
        ui = self.make_ui("legacy", seeded=True)
        old = release()
        ui._ai_release = ui.store.save_ai_config(ui.api.base_url, old)
        path = ui.store.ai_config_path(ui.api.base_url)
        original = path.read_bytes()
        with patch.object(ui.store, "save_ai_config", side_effect=OSError("full disk")):
            await self.sync(ui, {"configured": True, "updated": True, "config": release("new")})
        self.assertEqual(ui._ai_release, old)
        self.assertEqual(path.read_bytes(), original)

    async def test_empty_or_corrupt_cache_uses_bundled_provider_without_contacting_server(self):
        ui = self.make_ui("legacy", seeded=True)
        path = ui.store.ai_config_path(ui.api.base_url)
        app._atomic_json_write(path, {"version": 1, "sealed": "bad-envelope"})
        self.assertIsNone(ui.store.read_ai_config(ui.api.base_url))
        with patch.object(app, "_direct_zhipu_request", return_value=ai_response()) as builtin:
            self.assertEqual(ui._run_ai("内置回退测试")["answer"], "测试回答喵")
        builtin.assert_called_once()
        self.urlopen.assert_not_called()

    async def test_server_scopes_are_separate_and_stale_sync_cannot_change_new_server(self):
        ui = self.make_ui("legacy", seeded=True)
        previous = ui.api.base_url
        ui._ai_release = ui.store.save_ai_config(previous, release())
        # The URL changes while a response is in flight, before validation/save.
        future = asyncio.get_running_loop().create_future()
        with patch.object(asyncio.get_running_loop(), "run_in_executor", return_value=future):
            task = asyncio.create_task(ui._refresh_ai_config(previous))
            await asyncio.sleep(0)
            ui.api.set_base_url("https://other-server.invalid")
            ui._start_ai_config_sync()
            self.assertIsNone(ui._ai_release)
            future.set_result({"configured": True, "updated": True, "config": release("stale")})
            await task
        self.assertIsNone(ui._ai_release)
        self.assertEqual(ui.store.read_ai_config(previous)["revision"], "release-one")
        self.assertNotEqual(ui.store.ai_config_path(previous), ui.store.ai_config_path(ui.api.base_url))

    async def test_search_and_followup_use_same_provider_and_keep_jimi_context(self):
        ui = self.make_ui("legacy", seeded=True)
        ui._ai_release = release()
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "第一个问题"
        with patch.object(app.jimi_ai, "request_completion", return_value=ai_response()) as infer:
            await ui.perform_ai_search()
            self.assertEqual(ui.ai_context[-1]["content"], "测试回答喵")
            ui.followup_input.value = "继续解释一下"
            await ui.perform_ai_followup()
        self.assertEqual(infer.call_count, 2)
        for call in infer.call_args_list:
            self.assertEqual(call.args[0]["provider"], "deepseek")
            self.assertEqual(call.args[1]["messages"][0], {"role": "system", "content": app.JIMI_SYSTEM_PROMPT})
        self.assertIn({"role": "user", "content": "第一个问题"}, infer.call_args.args[1]["messages"])
        self.assertIn({"role": "user", "content": "继续解释一下"}, infer.call_args.args[1]["messages"])

    async def test_published_provider_reaches_phone_and_direct_inference_end_to_end(self):
        from test_ai_provider_server import isolated_server

        ui = self.make_ui("legacy", seeded=True)
        server, _, _, client = isolated_server()
        deepseek = release()["profile"]
        server["save_ai_service_profile"](deepseek)
        published = server["publish_ai_service"](deepseek["id"])
        requests = []

        def route(request, **kwargs):
            requests.append(request)
            parsed = app.urllib.parse.urlsplit(request.full_url)
            if parsed.path == "/api/ai_config":
                self.assertIsNone(request.get_header("Authorization"))
                result = client.get(parsed.path, query_string=parsed.query)
                self.assertEqual(result.status_code, 200)
                return io.BytesIO(result.data)
            if request.full_url == "https://api.deepseek.com/v1/tools/search":
                self.assertEqual(request.get_header("Authorization"), "Bearer " + deepseek["api_key"])
                return io.BytesIO(json.dumps({"results": [{"title": "测试资料", "url": "https://example.invalid/source",
                                                          "summary": "仅用于隔离测试的检索资料"}]}).encode())
            if request.full_url == "https://api.deepseek.com/chat/completions":
                payload = json.loads(request.data)
                self.assertEqual(payload["model"], "deepseek-flash")
                self.assertNotIn("tools", payload)
                self.assertIn("https://example.invalid/source", json.dumps(payload["messages"]))
                return io.BytesIO(json.dumps(ai_response()).encode())
            raise AssertionError("Unexpected network route in isolated test")

        with patch.object(app.urllib.request, "urlopen", side_effect=route):
            await ui._refresh_ai_config(ui.api.base_url)
            self.assertEqual(ui._ai_release, published)
            result = await ui.call_api(ui._run_ai, "联网回答测试", [])
        self.assertEqual(result["answer"], "测试回答喵")
        self.assertEqual(len(requests), 3)
        self.assertEqual(result["sources"][0]["url"], "https://example.invalid/source")

        # A new startup sees a published rotation rather than the old snapshot.
        rotated = dict(deepseek, api_key="sk-offline-fixture-rotated")
        server["save_ai_service_profile"](rotated)
        newer = server["publish_ai_service"](deepseek["id"])
        restored = app.MobileUI(support.FakePage())
        self.addCleanup(restored.stop)
        self.assertEqual(restored._ai_release, published)
        with patch.object(app.urllib.request, "urlopen", side_effect=route):
            await restored._refresh_ai_config(restored.api.base_url)
        self.assertEqual(restored._ai_release, newer)

    async def test_group_persona_and_full_ban_gate_remain_effective(self):
        ui = self.make_ui("legacy", seeded=True)
        ui._ai_release = release()
        with patch.object(app.jimi_ai, "request_completion", return_value=ai_response()) as infer:
            await ui.call_api(ui._run_ai, "群内问题", [], app.GROUP_AI_PROMPT)
            self.assertEqual(infer.call_args.args[1]["messages"][0]["content"], app.GROUP_AI_PROMPT)
            ui._full_account_ban = {"mode": "full", "message": "账号受限"}
            with self.assertRaises(app.ApiError) as caught:
                await ui.call_api(ui._run_ai, "不应发送的请求")
            self.assertEqual(caught.exception.code, "ACCOUNT_FULL_BANNED")
            self.assertEqual(infer.call_count, 1)


if __name__ == "__main__":
    unittest.main()
