# 测试阅读说明：本文件覆盖“服务端AI配置与分发”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""AI admin/configuration routes isolated from real files, GUI, and inference."""

import ast
import base64
import copy
import hashlib
import io
import json
import math
from datetime import datetime
from pathlib import Path
import re
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
import unicodedata
from unittest.mock import Mock, patch
import uuid
from urllib.parse import urlparse

from flask import Flask, jsonify, request
from PIL import Image
import jimi_ai
import jimi_group_assistant


SOURCE = Path(__file__).resolve().parents[1] / "123.py"


def isolated_server():
    app = Flask(__name__)
    app.testing = True
    files, databases = {}, {"uids": {}, "avatars": {}, "groups": {"group": {"owner": "fixture", "members": ["fixture", "friend"],
                                               "ai_enabled": True}}, "chats": {}, "reads": {},
                            "users": {"fixture": "fixture-password", "friend": "friend-password"},
                            "profiles": {"fixture": "测试用户", "friend": "另一用户"}}
    names = {"load_ai_service_store", "save_ai_service_profile", "publish_ai_service", "publish_ai_services", "delete_ai_service",
             "get_published_ai_profile", "run_configured_ai_chat", "get_ai_config", "mobile_ai_search",
             "mobile_group_ai_ask", "normalize_ai_history", "jimi_system_prompt", "group_jimi_system_prompt",
             "web_search_tools", "enforce_account_ban", "enforce_policy_acceptance", "build_ai_services_tab",
             "open_speech_services_dialog",
             "load_plus_store", "save_plus_policy", "set_user_plus", "plus_status_from_store", "plus_status_for", "merge_plus_usage",
             "plus_sync", "attach_plus_status", "build_plus_status_tab", "password_bytes", "account_password_matches", "login", "heartbeat",
             "normalize_plus_offer_price", "current_plus_offer", "save_plus_offer_price", "validate_plus_payment_code",
             "save_plus_payment_code", "delete_plus_payment_code", "plus_payment_response_headers",
             "get_plus_offer", "get_plus_payment_code", "group_assistant_name", "group_summary",
             "group_ai_mentioned", "group_ai_actor_allowed", "group_ai_chat_live", "end_group_assistant_session",
             "notify_group_ai_failure",
             "reserve_group_ai_usage", "finish_group_ai_usage",
             "group_ai_existing_result", "run_group_assistant", "process_group_assistant", "group_assistant_engine",
             "queue_group_assistant", "send_msg", "recall_message", "get_msg", "get_room_id",
             "incremental_message_payload", "set_group_ai_settings", "set_group_ai_enabled", "group_ai_begin",
             "group_ai_complete", "group_info"}
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    nodes = [node for node in tree.body if
             isinstance(node, ast.FunctionDef) and node.name in names or
             isinstance(node, ast.ClassDef) and node.name in {"AIServiceUnavailable", "GroupAIQuotaUnavailable"} or
             isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and
                 target.id == "PUBLIC_BOOTSTRAP_ENDPOINTS" for target in node.targets)]
    assert {node.name for node in nodes if isinstance(node, ast.FunctionDef)} == names

    def save(path, value):
        if path in {"config", "plus"}:
            files[path] = json.dumps(value)
        else:
            databases[path] = copy.deepcopy(value)

    env = {"app": app, "jsonify": jsonify, "request": request, "json": json, "uuid": uuid,
           "feature_flags": SimpleNamespace(enabled=Mock(return_value=True)),
           "DB_LOCK": threading.RLock(), "AI_SERVICES_DB": "config", "ai_runtime": jimi_ai,
           "speech_services": SimpleNamespace(public_config=lambda: None),
           "group_ai_runtime": jimi_group_assistant, "hashlib": hashlib, "threading": threading,
           "unicodedata": unicodedata, "atexit": Mock(), "_GROUP_ASSISTANT_LOCKS": {},
           "_GROUP_AI_RESERVATION_SESSION": uuid.uuid4().hex,
           "_GROUP_ASSISTANT_ENGINE": SimpleNamespace(submit=Mock(return_value=True)),
           "PLUS_DB": "plus", "USER_DB": "users", "PROFILE_DB": "profiles", "math": math, "datetime": datetime,
           "UID_DB": "uids", "AVATAR_DB": "avatars",
           "PLUS_PAYMENT_CODE": "payment-code", "PLUS_PAYMENT_MAX_BYTES": 2 * 1024 * 1024,
           "PLUS_PAYMENT_MAX_PIXELS": 16_000_000, "Image": Image, "io": io, "base64": base64,
           "filedialog": SimpleNamespace(askopenfilename=Mock(return_value="")),
           "os": SimpleNamespace(path=SimpleNamespace(exists=lambda path: path in files, isfile=lambda path: path in files)),
           "open": lambda path, *args, **kwargs: io.StringIO(files[path]), "save_db": save,
           "load_db": lambda path, default=None: copy.deepcopy(databases.get(path, default)), "re": re, "time": time, "urlparse": urlparse,
           "BAN_ACTOR_FIELDS": {"mobile_group_ai_ask": "requester", "send_msg": "sender",
                                "set_group_ai_settings": "phone", "set_group_ai_enabled": "phone",
                                "group_ai_begin": "requester", "group_ai_complete": "requester"},
           "account_ban_status": Mock(return_value=None), "policy_status": Mock(return_value={"policy_required": False}),
           "AI_MODEL": "glm-4-flash", "JIMI_AI_ID": "__jimi_ai__", "JIMI_AI_NAME": "小基米",
           "create_zhipu_client": Mock(return_value=object()), "run_zhipu_chat": Mock(return_value="旧模型回答喵"),
           "GROUP_DB": "groups", "CHAT_DB": "chats", "READ_DB": "reads",
           "moderate_chat_message": Mock(return_value=None), "public_account_ban": Mock(return_value=None),
           "ensure_group_numbers": lambda: {"groups": {key: "1234567" for key in databases["groups"]}},
           "finalize_stale_ai_typing": Mock()}
    env.update(mark_active=Mock(), ONLINE_TIMEOUT=45,
               user_summary=lambda phone, *args: {"phone": phone, "nickname": databases["profiles"].get(phone, phone)})
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "isolated-ai-server", "exec"), env)
    return env, files, databases, app.test_client()


def profile(identifier="deepseek", key="offline-test-key", provider="deepseek"):
    return {"id": identifier, "api_key": key, "provider": provider, **jimi_ai.PROVIDER_PRESETS[provider]}


class AIProviderServerTests(unittest.TestCase):
    def setUp(self):
        self.server, self.files, self.databases, self.client = isolated_server()
        no_network = patch("urllib.request.urlopen", side_effect=AssertionError("No live provider requests"))
        no_network.start()
        self.addCleanup(no_network.stop)

    def save(self, value=None):
        return self.server["save_ai_service_profile"](value or profile())

    def publish(self, identifier="deepseek"):
        return self.server["publish_ai_service"](identifier)

    def test_unconfigured_and_saved_drafts_do_not_replace_client_config(self):
        before = self.client.get("/api/ai_config")
        self.assertEqual(before.json, {"status": "success", "configured": False, "updated": False})
        self.assertIn("no-store", before.headers["Cache-Control"])
        self.save()
        after = self.client.get("/api/ai_config")
        self.assertFalse(after.json["configured"])
        self.assertNotIn("offline-test-key", after.get_data(as_text=True))

    def test_display_name_is_canonicalized_before_saving_and_unknown_id_does_not_write(self):
        value = dict(profile(), model="deepseek-v4.1 flash 1017", name="DeepSeek V4.1 Flash 1017")
        saved = self.save(value)
        self.assertEqual(saved["model"], "deepseek-flash")
        self.assertEqual(saved["name"], value["name"])
        release = self.publish()
        self.assertEqual(release["profile"]["model"], "deepseek-flash")
        original = copy.deepcopy(self.files)
        with self.assertRaisesRegex(ValueError, "API 模型 ID"):
            self.save(dict(value, model="deepseek-v4.1 flash 9999"))
        self.assertEqual(self.files, original)

    def test_existing_bad_draft_is_readable_but_cannot_be_published(self):
        self.save()
        first = self.publish()
        stored = json.loads(self.files["config"])
        stored["profiles"][0]["model"] = "deepseek-misspelled-model"
        self.files["config"] = json.dumps(stored)
        original = copy.deepcopy(self.files)
        self.assertEqual(self.server["load_ai_service_store"]()["published"], first)
        for publish in (lambda: self.publish(), lambda: self.server["publish_ai_services"](["deepseek"])):
            with self.assertRaisesRegex(ValueError, "API 模型 ID"):
                publish()
            self.assertEqual(self.files, original)

    def test_publishing_an_existing_display_label_draft_fixes_the_released_id(self):
        self.save()
        stored = json.loads(self.files["config"])
        stored["profiles"][0]["model"] = "deepseek-v4.1 flash 1017"
        self.files["config"] = json.dumps(stored)
        for publish in (lambda: self.publish(), lambda: self.server["publish_ai_services"](["deepseek"])):
            release = publish()
            published = jimi_ai.release_profiles(release)
            self.assertEqual(published[0]["model"], "deepseek-flash")
            self.assertEqual(published[0]["name"], profile()["name"])

    def test_publication_only_returns_active_key_and_unchanged_revision_has_no_key(self):
        self.save()
        self.save(profile("backup", "never-distribute-this-key", "zhipu"))
        release = self.publish()
        response = self.client.get("/api/ai_config")
        self.assertEqual(response.json["config"], release)
        self.assertTrue(response.json["updated"])
        self.assertNotIn("never-distribute-this-key", response.get_data(as_text=True))
        self.assertIn("no-store", response.headers["Cache-Control"])
        unchanged = self.client.get("/api/ai_config", query_string={"revision": release["revision"]})
        self.assertEqual(unchanged.json, {"status": "success", "configured": True, "updated": False,
                                         "revision": release["revision"]})
        self.assertNotIn("api_key", unchanged.get_data(as_text=True))
        self.assertEqual(self.publish()["revision"], release["revision"])

    def test_edit_and_provider_switch_require_publication_then_change_revision(self):
        self.save()
        initial = self.publish()
        self.save(profile(key="rotated-key"))
        self.assertEqual(self.client.get("/api/ai_config").json["config"], initial)
        rotated = self.publish()
        self.assertNotEqual(rotated["revision"], initial["revision"])
        self.assertEqual(rotated["profile"]["api_key"], "rotated-key")
        self.save(profile("zhipu-backup", "offline-id.secret", "zhipu"))
        switched = self.publish("zhipu-backup")
        self.assertEqual(switched["profile"]["provider"], "zhipu")
        self.assertNotEqual(switched["revision"], rotated["revision"])

    def test_delete_active_profile_removes_it_from_publication_and_unused_profiles_can_be_deleted(self):
        self.save()
        self.publish()
        self.save(profile("unused"))
        self.server["delete_ai_service"]("unused")
        self.server["delete_ai_service"]("deepseek")
        store = self.server["load_ai_service_store"]()
        self.assertEqual(store["profiles"], [])
        self.assertEqual(store["published"]["profiles"], [])

    def test_corrupt_config_is_not_silently_replaced_and_error_contains_no_key(self):
        self.files["config"] = '{"api_key":"secret-broken-file"'
        self.assertRaises(ValueError, self.save)
        response = self.client.get("/api/ai_config")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("secret-broken-file", response.get_data(as_text=True))
        self.assertEqual(self.files["config"], '{"api_key":"secret-broken-file"')

    def test_config_sync_is_available_before_policy_and_ban_but_business_is_still_blocked(self):
        self.save()
        self.publish()
        self.server["account_ban_status"].return_value = {"mode": "full", "until": 2000000000,
                                                       "message": "已完全封禁"}
        self.server["policy_status"].return_value = {"policy_required": True}
        headers = {"X-Jimi-Account": "fixture"}
        self.assertEqual(self.client.get("/api/ai_config", headers=headers).status_code, 200)
        denied = self.client.post("/api/ai/search", headers=headers, json={"phone": "fixture", "query": "问题"})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json["code"], "ACCOUNT_FULL_BANNED")

    def test_inference_endpoints_use_published_provider_for_search_and_group_ai(self):
        self.save()
        self.publish()
        result = {"choices": [{"message": {"content": "新的服务商回答喵"}}], "model": "deepseek-flash"}
        with patch.object(jimi_ai, "request_completion", return_value=result) as complete:
            search = self.client.post("/api/ai/search", json={"query": "搜索问题", "messages": []})
            group = self.client.post("/api/group_ai_ask", json={"requester": "fixture", "group_id": "group",
                                                              "prompt": "@小基米 群聊问题"})
        self.assertEqual(search.status_code, 200)
        self.assertEqual(search.json["model"], "deepseek-flash")
        self.assertEqual(group.status_code, 200)
        self.assertEqual(group.json["answer"], "新的服务商回答喵")
        self.assertEqual(complete.call_count, 2)
        for call in complete.call_args_list:
            self.assertEqual(call.args[0]["provider"], "deepseek")
            self.assertIn("喵", call.args[1]["messages"][0]["content"])
        self.server["create_zhipu_client"].assert_not_called()
        self.assertEqual(self.databases["chats"]["group:group"][-1]["type"], "text")

    def test_missing_configuration_keeps_existing_zhipu_behavior(self):
        response = self.client.post("/api/ai/search", json={"query": "旧配置问题"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["answer"], "旧模型回答喵")
        self.server["create_zhipu_client"].assert_called_once()
        self.server["run_zhipu_chat"].assert_called_once()

    def test_http_configuration_management_is_read_only(self):
        self.assertEqual(self.client.post("/api/ai_config", json=profile()).status_code, 405)
        self.assertFalse(self.files)

    def admin_widgets(self):
        widgets = []

        class Widget:
            def __init__(self, kind, *args, **options):
                self.kind, self.options = kind, dict(options)
                self.value = options.get("value", (options.get("values") or [""])[0])
                self.children, self.destroyed = [], False
                if args and hasattr(args[0], "children"):
                    args[0].children.append(self)
                widgets.append(self)

            def pack(self, **kwargs): pass
            def title(self, value): pass
            def geometry(self, value): pass
            def minsize(self, *args): pass
            def transient(self, parent): pass
            def grab_set(self): pass
            def grid(self, **kwargs): pass
            def grid_columnconfigure(self, *args, **kwargs): pass
            def configure(self, **options): self.options.update(options)
            def set(self, value): self.value = value
            def get(self): return self.value
            def delete(self, *args): self.value = ""
            def insert(self, index, value): self.value = str(value)
            def winfo_children(self): return [child for child in self.children if not child.destroyed]
            def destroy(self): self.destroyed = True

        kinds = ("CTkToplevel", "CTkScrollableFrame", "CTkLabel", "CTkFrame", "CTkOptionMenu", "CTkEntry",
                 "CTkSwitch", "CTkButton", "CTkCheckBox", "BooleanVar")
        self.server["customtkinter"] = SimpleNamespace(**{
            kind: (lambda *args, kind=kind, **kwargs: Widget(kind, *args, **kwargs)) for kind in kinds})
        self.server["messagebox"] = Mock()
        self.server["messagebox"].askyesno.return_value = True
        self.server["build_ai_services_tab"](Mock())
        return widgets

    def test_cloud_speech_picker_switches_without_chat_publication_or_key_exposure(self):
        from jimi_assistant_speech_server import SpeechServices

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        speech = self.server["speech_services"] = SpeechServices(
            Path(folder.name) / "speech.json", self.server["DB_LOCK"],
            lambda path, value: path.write_text(json.dumps(value), encoding="utf-8"))
        widgets = self.admin_widgets()
        open_dialog = next(w for w in widgets if w.options.get("text") == "语音模型")
        widgets.clear()
        open_dialog.options["command"]()
        picker = next(w for w in widgets if w.kind == "CTkOptionMenu")
        entries = [w for w in widgets if w.kind == "CTkEntry"]
        name, address, model, voices, api_key = entries
        buttons = {w.options["text"]: w.options["command"] for w in widgets if w.kind == "CTkButton"}
        self.assertEqual(api_key.options["show"], "•")
        self.assertIsNone(self.client.get("/api/ai_config?plus=1").json["speech"])
        for number in (1, 2):
            picker.set("新增语音模型")
            picker.options["command"](picker.get())
            name.set(f"朗读 {number}")
            address.set("https://speech.example.test/v1")
            model.set(f"voice-model-{number}")
            voices.set("one, two")
            api_key.set(f"offline-key-{number}")
            buttons["保存模型"]()
            self.assertEqual(api_key.get(), "")
            if number == 1:
                self.assertIsNone(speech.active())
                self.assertNotIn("speech", self.client.get("/api/ai_config").json)
            else:
                self.assertEqual(speech.active()["name"], "朗读 1")
            buttons["启用所选"]()
            self.assertEqual(speech.active()["name"], f"朗读 {number}")
            self.assertIsNone(self.server["load_ai_service_store"]()["published"])
        self.save()
        revision = self.publish()["revision"]
        name.set("修改后的名称")
        buttons["保存模型"]()
        self.assertEqual(speech.active()["api_key"], "offline-key-2")
        self.assertEqual(api_key.get(), "")
        for query in ({"plus": 1}, {"plus": 1, "revision": revision}):
            response = self.client.get("/api/ai_config", query_string=query)
            self.assertEqual(response.json["speech"], {"name": "修改后的名称", "voices": ["one", "two"]})
            for secret in ("offline-key-", "voice-model-", "speech.example.test"):
                self.assertNotIn(secret, response.get_data(as_text=True))
        buttons["停用朗读"]()
        self.assertIsNone(speech.active())
        buttons["启用所选"]()
        self.server["messagebox"].showerror.assert_not_called()
        speech.select("")  # Another administrator disabled it while this dialog was open.
        buttons["删除模型"]()
        self.server["messagebox"].showerror.assert_called_once()
        self.assertEqual(len(speech.load()["profiles"]), 2)
        buttons["启用所选"]()
        buttons["删除模型"]()
        self.assertIsNone(speech.active())
        self.assertEqual(len(speech.load()["profiles"]), 1)
        self.assertEqual(self.server["load_ai_service_store"]()["published"]["revision"], revision)

    def test_admin_form_buttons_save_then_publish_and_switch_without_live_requests(self):
        widgets = self.admin_widgets()
        entries = [widget for widget in widgets if widget.kind == "CTkEntry"]
        name, address, model, api_key = entries
        provider_picker = next(widget for widget in widgets if widget.kind == "CTkOptionMenu"
                               and "智谱" in widget.options.get("values", []))
        buttons = {widget.options["text"]: widget.options["command"] for widget in widgets
                   if widget.kind == "CTkButton"}
        self.assertEqual(api_key.options["show"], "•")
        self.assertIn("语音模型", buttons)
        self.assertEqual(address.get(), "https://api.deepseek.com")
        self.assertEqual(model.get(), "deepseek-flash")
        name.set("手机专用AI")
        api_key.set("offline-deepseek-key")
        buttons["保存服务"]()
        self.assertIsNone(self.server["load_ai_service_store"]()["published"])
        next(widget for widget in reversed(widgets) if widget.kind == "CTkCheckBox"
             and not widget.destroyed).options["variable"].set(True)
        buttons["发布勾选服务"]()
        original = self.server["load_ai_service_store"]()["published"]
        self.assertEqual(original["profiles"][0]["api_key"], "offline-deepseek-key")
        buttons["新增服务"]()
        provider_picker.set("智谱")
        provider_picker.options["command"]("智谱")
        self.assertEqual(api_key.get(), "")
        api_key.set("offline-zhipu.secret")
        buttons["保存服务"]()
        self.assertEqual(self.server["load_ai_service_store"]()["published"], original)
        checkboxes = [widget for widget in widgets if widget.kind == "CTkCheckBox" and not widget.destroyed
                      and any(widget in parent.children and not parent.destroyed for parent in widgets)]
        checkboxes[-1].options["variable"].set(True)
        buttons["发布勾选服务"]()
        switched = self.server["load_ai_service_store"]()["published"]
        self.assertEqual([item["provider"] for item in switched["profiles"]], ["deepseek", "zhipu"])
        self.assertNotEqual(switched["revision"], original["revision"])
        for widget in widgets:
            if widget.kind == "CTkLabel":
                self.assertNotIn("offline-deepseek-key", widget.options.get("text", ""))
                self.assertNotIn("offline-zhipu.secret", widget.options.get("text", ""))
        self.server["messagebox"].showerror.assert_not_called()


if __name__ == "__main__":
    unittest.main()
