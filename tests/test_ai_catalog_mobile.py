# 测试阅读说明：本文件覆盖“手机端多模型目录与选择持久化”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline selection and synchronization checks for user-selectable AI models."""

import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_ui_versions as support
from test_ai_provider_mobile import release
import jimitalk_phone as app


def catalog(revision="catalog-one"):
    first = release()["profile"]
    second = dict(first, id="deepseek-pro", name="深度思考", model="deepseek-v4-pro",
                  api_key="sk-offline-second-model")
    first = dict(first, name="日常助手")
    return {"schema": 2, "revision": revision, "profiles": [first, second], "default_id": first["id"]}


def completion(profile, payload, **kwargs):
    return {"choices": [{"message": {"content": "隔离测试回答喵"}}], "model": profile["model"]}


class AICatalogMobileTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    def configured_ui(self):
        ui = self.make_ui("legacy", seeded=True)
        ui._ai_release = ui.store.save_ai_config(ui.api.base_url, catalog())
        return ui

    async def test_choices_show_administrator_names_without_credentials(self):
        ui = self.configured_ui()
        options = ui._ai_model_options()
        self.assertEqual([option["name"] for option in options], ["日常助手", "深度思考"])
        self.assertEqual({option["id"] for option in options}, {"fixture-deepseek", "deepseek-pro"})
        self.assertTrue(all(set(option) == {"id", "name", "provider", "model"} for option in options))
        self.assertNotIn("sk-offline", json.dumps(options))
        self.assertEqual(ui._selected_ai_model_id(), "fixture-deepseek")

    async def test_selection_persists_and_all_ai_prompts_use_that_profiles_key_and_model(self):
        ui = self.configured_ui()
        self.assertTrue(ui._select_ai_model("deepseek-pro"))
        restored = app.MobileUI(support.FakePage())
        self.addCleanup(restored.stop)
        self.assertEqual(restored._selected_ai_model_id(), "deepseek-pro")
        for prompt in (app.JIMI_SYSTEM_PROMPT, app.GROUP_AI_PROMPT):
            with self.subTest(prompt=prompt):
                with patch.object(app.jimi_ai, "request_completion", side_effect=completion) as infer:
                    answer = await restored.call_api(restored._run_ai, "测试", [], prompt)
                sent = infer.call_args.args[0]
                self.assertEqual(sent["id"], "deepseek-pro")
                self.assertEqual(sent["api_key"], "sk-offline-second-model")
                self.assertEqual(sent["model"], "deepseek-v4-pro")
                self.assertEqual(answer["model"], sent["model"])
                self.assertEqual(infer.call_args.args[1]["messages"][0]["content"], prompt)

    async def test_rotation_and_order_changes_keep_an_available_user_selection(self):
        ui = self.configured_ui()
        self.assertTrue(ui._select_ai_model("deepseek-pro"))
        document = catalog("rotated")
        document["profiles"].reverse()
        document["profiles"][0]["api_key"] = "sk-offline-rotated-pro"
        ui._ai_release = ui.store.save_ai_config(ui.api.base_url, document)
        self.assertEqual(ui._selected_ai_model_id(), "deepseek-pro")
        with patch.object(app.jimi_ai, "request_completion", side_effect=completion) as infer:
            ui._run_ai("新 Key 测试")
        self.assertEqual(infer.call_args.args[0]["api_key"], "sk-offline-rotated-pro")

    async def test_removed_selection_falls_back_and_explicit_empty_release_disables_ai(self):
        ui = self.configured_ui()
        self.assertTrue(ui._select_ai_model("deepseek-pro"))
        remaining = catalog("removed")
        remaining["profiles"] = remaining["profiles"][:1]
        ui._ai_release = ui.store.save_ai_config(ui.api.base_url, remaining)
        self.assertEqual(ui._selected_ai_model_id(), "fixture-deepseek")
        self.assertFalse(ui._select_ai_model("deepseek-pro"))
        with patch.object(app.jimi_ai, "request_completion", side_effect=completion) as infer:
            ui._run_ai("回退测试")
        self.assertEqual(infer.call_args.args[0]["id"], "fixture-deepseek")

        ui._ai_release = ui.store.save_ai_config(ui.api.base_url, {
            "schema": 2, "revision": "disabled", "profiles": [], "default_id": ""})
        self.assertEqual(ui._ai_model_options(), [])
        self.assertEqual(ui._selected_ai_model_id(), "")
        with patch.object(app, "_direct_zhipu_request") as builtin:
            with self.assertRaises(app.ApiError) as caught:
                ui._run_ai("停用后不能用旧 Key")
        self.assertEqual(caught.exception.code, "AI_CONFIG_UNAVAILABLE")
        builtin.assert_not_called()

    async def test_legacy_single_release_and_bundled_default_remain_selectable(self):
        ui = self.make_ui("legacy", seeded=True)
        self.assertEqual(ui._selected_ai_model_id(), "__builtin_zhipu__")
        self.assertTrue(ui._select_ai_model("__builtin_zhipu__"))
        old = release()
        ui._ai_release = ui.store.save_ai_config(ui.api.base_url, old)
        self.assertEqual(ui._selected_ai_model_id(), old["profile"]["id"])
        self.assertEqual(len(ui._ai_model_options()), 1)

    async def test_invalid_selection_and_failed_save_do_not_change_the_preference(self):
        ui = self.configured_ui()
        self.assertFalse(ui._select_ai_model("unknown-profile"))
        with patch.object(ui.store, "save_settings", side_effect=OSError("disk full")):
            self.assertFalse(ui._select_ai_model("deepseek-pro"))
        self.assertEqual(ui._selected_ai_model_id(), "fixture-deepseek")
        ui._full_account_ban = {"mode": "full", "message": "封禁"}
        self.assertFalse(ui._select_ai_model("deepseek-pro"))

    async def test_selection_is_scoped_to_server_and_account(self):
        ui = self.configured_ui()
        phone = ui.phone
        self.assertTrue(ui._select_ai_model("deepseek-pro"))
        ui.session["phone"] = "another-offline-account"
        self.assertEqual(ui._selected_ai_model_id(), "fixture-deepseek")
        ui.session["phone"] = phone
        self.assertEqual(ui._selected_ai_model_id(), "deepseek-pro")
        ui.api.set_base_url("https://another-server.invalid")
        self.assertEqual(ui._selected_ai_model_id(), "__builtin_zhipu__")
        ui.store.save_ai_config(ui.api.base_url, catalog())
        self.assertEqual(ui._selected_ai_model_id(), "fixture-deepseek")

    async def test_sync_replaces_catalog_atomically_and_refreshes_an_open_preferences_page(self):
        ui = self.configured_ui()
        ui._search_preferences_ai_refresh = Mock()
        updated = catalog("new-list")
        updated["profiles"] = updated["profiles"][1:]
        updated["default_id"] = "deepseek-pro"
        with patch.object(app.ApiClient, "check_ai_config", return_value={
                "configured": True, "updated": True, "config": updated}):
            await ui._refresh_ai_config(ui.api.base_url)
        self.assertEqual(ui._ai_release, updated)
        ui._search_preferences_ai_refresh.assert_called_once()
        self.assertEqual(ui._selected_ai_model_id(), "deepseek-pro")

    async def test_startup_config_request_advertises_catalog_support(self):
        api = app.ApiClient("https://offline.invalid")
        with patch.object(api, "request", return_value={}) as request:
            api.check_ai_config("old-version")
        request.assert_called_once_with("GET", "/api/ai_config",
                                        query={"revision": "old-version", "schema": "2",
                                               "plus": "1", "device_id": ""}, timeout=6)

    async def test_multiselect_publication_preference_and_deletion_reach_the_actual_phone_flow(self):
        from test_ai_provider_server import isolated_server

        ui = self.make_ui("legacy", seeded=True)
        server, _, _, client = isolated_server()
        document = catalog()
        for profile in document["profiles"]:
            server["save_ai_service_profile"](profile)
        server["publish_ai_services"]([profile["id"] for profile in document["profiles"]])

        def config_request(request, **kwargs):
            parts = app.urllib.parse.urlsplit(request.full_url)
            self.assertEqual(parts.path, "/api/ai_config")
            self.assertEqual(app.urllib.parse.parse_qs(parts.query)["schema"], ["2"])
            result = client.get(parts.path, query_string=parts.query)
            self.assertEqual(result.status_code, 200)
            return io.BytesIO(result.data)

        with patch.object(app.urllib.request, "urlopen", side_effect=config_request):
            await ui._refresh_ai_config(ui.api.base_url)
        ui.open_search_preferences_page()
        models = next(control for control in support.walk(ui.page)
                      if isinstance(control, app.ft.RadioGroup) and control.value == "fixture-deepseek")
        models.value = "deepseek-pro"
        models.on_change(SimpleNamespace(control=models))
        self.assertEqual(ui._selected_ai_model_id(), "deepseek-pro")
        with patch.object(app.jimi_ai, "request_completion", side_effect=completion) as infer:
            await ui.call_api(ui._run_ai, "选择服务商后的问题")
        self.assertEqual(infer.call_args.args[0]["api_key"], "sk-offline-second-model")
        server["delete_ai_service"]("deepseek-pro")
        with patch.object(app.urllib.request, "urlopen", side_effect=config_request):
            await ui._refresh_ai_config(ui.api.base_url)
        self.assertEqual(ui._selected_ai_model_id(), "fixture-deepseek")
        self.assertEqual(models.value, "fixture-deepseek")
        self.assertEqual([control.label for control in support.walk(models) if isinstance(control, app.ft.Radio)],
                         ["日常助手"])


if __name__ == "__main__":
    unittest.main()
