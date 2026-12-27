# 测试阅读说明：本文件覆盖“远程只读数据分页与管理入口”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Read-only admin API tests; all records and config live in a D: temp folder."""
from __future__ import annotations

import ast
import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote

from flask import Flask, jsonify, request

from jimi_remote_admin import PAGE_SIZE, PREFIX, build_remote_admin_tab, install_remote_admin


ROOT = Path(__file__).resolve().parents[1]
TEST_OUTPUT = Path("D:/JIMI测试输出")
SECRET = "fixture-password-api-key-private-signing-material"


class RemoteAdminTests(unittest.TestCase):
    def setUp(self):
        TEST_OUTPUT.mkdir(parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix="remote-admin-", dir=TEST_OUTPUT)
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.calls = []
        self.backend = {"BASE_DIR": str(self.directory), "DB_LOCK": threading.RLock(),
                        "ONLINE_TIMEOUT": 45, "server_http_state": "running",
                        "online_users_map": {"p00": time.time(), "p01": time.time() - 60},
                        "mark_active": Mock(side_effect=AssertionError("admin must not mark users online")),
                        "save_db": Mock(side_effect=AssertionError("admin must not write source data"))}
        self.files = {}
        users = {f"p{i:02}": SECRET for i in range(23)}
        profiles = {p: f"昵称-{p}" for p in users}
        groups = {f"g{i:02}": {"name": f"群聊-{i}", "owner": "p00", "members": list(users),
                              "ai_name": "群助手", "ai_mode": "chat", "api_key": SECRET}
                  for i in range(13)}
        self.fixtures = {
            "USER_DB": users,
            "PROFILE_DB": profiles,
            "UID_DB": {"accounts": {p: f"{i + 1:05}" for i, p in enumerate(users)}, "password": SECRET},
            "AVATAR_DB": {p: "/api/media/fixture.png" for p in users},
            "FRIEND_DB": {p: ["p21", "p22"] for p in users},
            "GROUP_DB": groups,
            "GROUP_NUMBER_DB": {"groups": {p: f"{1000000 + i}" for i, p in enumerate(groups)}},
            "CHAT_DB": {"p00_p01": [self.message(i) for i in range(25)],
                        "group:g00": [self.message(i) for i in range(14)],
                        **{f"p00_p{i:02}": [] for i in range(2, 15)}},
            "BAN_DB": {"p00": {"until": time.time() + 3600, "mode": "full", "reason": "违规原因",
                               "private_key": SECRET,
                               "history": [{"at": i, "action": "封禁", "reason": f"原因-{i}",
                                            "token": SECRET} for i in range(24)]}},
            "PLUS_DB": {"schema": 1, "free_question_limit": 20, "plus_question_limit": 300,
                        "reset_seconds": 86400, "reset_anchor": 10000, "policy_id": "quota-fixture",
                        "offer": {"price": "9.90", "private_key": SECRET},
                        "users": {p: {"enabled": True, "expires_at": time.time() + 10000,
                                      "api_key": SECRET} for p in users}},
            "POLICY_DB": {"published": {"version": "policy-fixture", "agreement": "协议正文-only-on-click",
                                        "privacy": "隐私正文-only-on-click", "published_at": "2026-10-30",
                                        "private_key": SECRET},
                          "draft": {"agreement": "草稿不下发", "privacy": "草稿不下发"},
                          "acceptances": {p: {"password": SECRET} for p in users}},
            "VERSION_FILE": {"schema_version": 2, "mobile": {"display_version": "1.1.0", "enabled": True,
                             "notes": "离线测试版本", "filename": "D:/secret/file.apk", "private_key": SECRET}},
            "VIDEO_DB": {"测试关键词": [f"https://example.test/video/{i}" for i in range(24)],
                         "另一个词": [{"id": "catalog-record", "title": "记录标题", "content": "记录内容",
                                      "description": "记录描述", "url": "https://example.test/record",
                                      "api_key": SECRET, "arbitrary_list": [SECRET] * 100}]},
            "AI_SERVICES_DB": {"profiles": [self.profile(i) for i in range(23)],
                               "published": {"profiles": [self.profile(0), self.profile(1)],
                                             "default_id": "model-0", "private_key": SECRET}},
            "MODERATION_CONFIG": {"light": {"words": [f"词-{i}" for i in range(24)],
                                            "message": "轻度警告", "api_key": SECRET},
                                  "severe": {"words": [], "message": "严重警告", "amount": 1, "unit": "天"}},
        }
        for name, data in self.fixtures.items():
            self.write(name, data)
        self.backend["ANNOUNCE_FILE"] = str(self.directory / "announcement.txt")
        Path(self.backend["ANNOUNCE_FILE"]).write_text("测试公告", encoding="utf-8")
        self.backend["PLUS_PAYMENT_CODE"] = str(self.directory / "payment.bin")
        Path(self.backend["PLUS_PAYMENT_CODE"]).write_bytes(b"fixture-payment-image")

        def load_db(path, default=None):
            name = next((key for key, value in self.files.items() if str(value) == str(path)), "unknown")
            self.calls.append(name)
            try:
                return json.loads(Path(path).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {} if default is None else default

        self.backend["load_db"] = load_db
        self.backend["plus_status_from_store"] = Mock(return_value={"enabled": True, "used": 3,
            "plus_used": 7, "free_question_limit": 20, "plus_question_limit": 300, "api_key": SECRET,
            "reset_seconds": 86400, "reset_anchor": 10000, "expires_at": time.time() + 10000})
        self.app = Flask("remote-admin-test")
        self.app.config.update(TESTING=True)
        self.app.add_url_rule("/api/ping", view_func=lambda: jsonify(status="ok"))
        self.service = install_remote_admin(self.app, self.backend)
        self.client = self.app.test_client()
        self.client.environ_base["jimi.secure_channel"] = True
        self.service.accounts.create("test-admin", "fixture-admin-password")
        self.session_token = self.service.accounts.login("test-admin", "fixture-admin-password")["token"]

    @staticmethod
    def message(index):
        return {"id": f"m{index}", "sender": "p00", "sender_name": "昵称-p00", "msg": f"正文-{index}",
                "type": "recalled" if index % 4 == 0 else "text", "time": "12:00:00", "created_at": index,
                "media_url": "/api/media/fixture.png", "password": SECRET,
                "share_data": {"title": "分享", "content": "分享正文", "url": "https://example.test/",
                               "api_key": SECRET}}

    @staticmethod
    def profile(index):
        return {"id": f"model-{index}", "name": f"模型-{index}", "model": "fixture-model",
                "provider": "deepseek", "base_url": "https://api.example.test/v1?private=" + SECRET,
                "api_key": SECRET, "plus_only": index % 2 == 0}

    def write(self, name, value):
        path = self.directory / (name.lower() + ".json")
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        self.files[name], self.backend[name] = path, str(path)

    def enable(self):
        self.service.set_enabled(True)
        return {"Authorization": "Bearer " + self.session_token}

    def get(self, path, **kwargs):
        return self.client.get(PREFIX + path, headers=self.enable(), **kwargs)

    def source_snapshot(self):
        return {p.name: p.read_bytes() for p in self.files.values()}

    def assert_safe(self, response):
        body = response.get_data(as_text=True)
        self.assertNotIn(SECRET, body)
        self.assertNotIn(str(self.directory), body)
        self.assertNotIn(self.service.local_key(), body)
        self.assertEqual(response.headers["Cache-Control"], "no-store, private")

    def test_default_disabled_and_key_persisted_with_portable_directory(self):
        self.assertFalse(self.service.enabled)
        self.assertRegex(self.service.local_key(), r"\A[0-9a-f]{64}\Z")
        response = self.client.get(PREFIX + "/status", headers={"Authorization": "Bearer " + self.service.local_key()})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.calls, [])
        self.assert_safe(response)
        key = self.service.local_key()
        self.service.set_enabled(True)
        another = install_remote_admin(Flask("another-app"), self.backend)
        self.assertTrue(another.enabled)
        self.assertEqual(another.local_key(), key)
        self.assertIs(install_remote_admin(self.app, self.backend), self.service)

    def test_authentication_requires_only_independent_header_key(self):
        self.enable()
        for header in ({}, {"Authorization": "Bearer wrong"}, {"X-Jimi-Account": "p00"},
                       {"Authorization": "Basic " + self.service.local_key()},
                       {"Authorization": "Bearer " + "a" * 64}, {"Authorization": "Bearer " + "中" * 64}):
            response = self.client.get(PREFIX + "/users?key=" + self.service.local_key(), headers=header)
            self.assertEqual(response.status_code, 401)
            self.assert_safe(response)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.get("/users").status_code, 200)

    def test_disable_and_rotation_immediately_invalidate_old_access(self):
        old = self.enable()
        self.service.accounts.reset_password("test-admin", "changed-password-123")
        new_key = self.service.accounts.login("test-admin", "changed-password-123")["token"]
        self.assertEqual(self.client.get(PREFIX + "/users", headers=old).status_code, 401)
        self.assertEqual(self.client.get(PREFIX + "/users", headers={"Authorization": "Bearer " + new_key}).status_code, 200)
        self.service.set_enabled(False)
        self.assertEqual(self.client.get(PREFIX + "/users", headers={"Authorization": "Bearer " + new_key}).status_code, 404)

    def test_failed_atomic_save_keeps_old_configuration_and_cleans_temp_file(self):
        original = self.service.config_path.read_bytes()
        key = self.service.local_key()
        with patch("jimi_remote_admin.os.replace", side_effect=OSError("fixture")):
            with self.assertRaises(OSError):
                self.service.set_enabled(True)
            with self.assertRaises(OSError):
                self.service.rotate_key()
        self.assertFalse(self.service.enabled)
        self.assertEqual(self.service.local_key(), key)
        self.assertEqual(self.service.config_path.read_bytes(), original)
        self.assertEqual(list(self.directory.glob(".remote-admin-*.tmp")), [])

    def test_concurrent_local_config_edits_remain_coherent_and_restartable(self):
        errors = []
        def edit(index):
            try:
                for step in range(5):
                    self.service.set_enabled(bool((index + step) % 2))
                    self.service.rotate_key()
            except Exception as error:
                errors.append(type(error).__name__)
        workers = [threading.Thread(target=edit, args=(index,)) for index in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=10)
            self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        another = install_remote_admin(Flask("config-restart"), self.backend)
        self.assertEqual(another.local_key(), self.service.local_key())
        self.assertEqual(another.enabled, self.service.enabled)
        self.assertEqual(list(self.directory.glob(".remote-admin-*.tmp")), [])

    def test_corrupted_or_unreadable_config_fails_closed_without_overwriting(self):
        path = self.service.config_path
        for payload in (b"not json", b'{"schema":1,"enabled":true,"key":"bad"}'):
            path.write_bytes(payload)
            application = Flask("broken-config")
            application.add_url_rule("/api/ping", view_func=lambda: jsonify(status="ok"))
            service = install_remote_admin(application, self.backend)
            self.assertTrue(service.config_error)
            self.assertFalse(service.enabled)
            self.assertEqual(path.read_bytes(), payload)
            self.assertEqual(application.test_client().get(PREFIX + "/status", environ_overrides={"jimi.secure_channel": True}).status_code, 404)
            self.assertEqual(application.test_client().get("/api/ping").status_code, 200)
        path.unlink()
        with patch("jimi_remote_admin.os.replace", side_effect=OSError("denied")):
            service = install_remote_admin(Flask("denied-config"), self.backend)
        self.assertTrue(service.config_error)
        self.assertFalse(service.enabled)
        self.assertFalse(path.exists())

    def test_status_is_numeric_summary_and_never_reads_chat_archive(self):
        self.backend["server_runtime"] = Mock()
        self.backend["server_runtime"]._process_memory.return_value = {"rss_bytes": 500, "private_bytes": 200, "password": SECRET}
        response = self.get("/status")
        server = response.json["server"]
        self.assertEqual(server["registered_users"], 23)
        self.assertEqual(server["online_users"], 1)
        self.assertEqual(server["groups"], 13)
        self.assertEqual(server["http_state"], "running")
        self.assertEqual(server["chat_db_bytes"], self.files["CHAT_DB"].stat().st_size)
        self.assertEqual(server["rss_bytes"], 500)
        self.assertNotIn("CHAT_DB", self.calls)
        self.assertNotIn("messages", server)
        self.assertNotIn("p00", response.get_data(as_text=True))
        self.assert_safe(response)

    def test_user_index_is_fixed_page_without_loading_details(self):
        self.calls.clear()
        response = self.get("/users?limit=999999")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json["items"]), PAGE_SIZE)
        self.assertTrue(response.json["has_more"])
        self.assertEqual(response.json["next_cursor"], 10)
        self.assertEqual(set(self.calls), {"USER_DB", "PROFILE_DB", "UID_DB"})
        self.assertEqual(set(response.json["items"][0]), {"id", "nickname", "uid", "online"})
        self.backend["plus_status_from_store"].assert_not_called()
        more = self.get("/users?cursor=10").json
        final = self.get("/users?cursor=20").json
        self.assertEqual([len(more["items"]), len(final["items"])], [10, 3])
        self.assertFalse(final["has_more"])
        self.assertIsNone(final["next_cursor"])
        ids = [i["id"] for page in (response.json, more, final) for i in page["items"]]
        self.assertEqual(len(set(ids)), 23)
        self.assert_safe(response)

    def test_user_filter_and_selected_details_only(self):
        response = self.get("/users?q=00023")
        self.assertEqual([r["id"] for r in response.json["items"]], ["p22"])
        self.calls.clear()
        response = self.get("/users/p00")
        self.assertEqual(response.status_code, 200)
        user = response.json["user"]
        self.assertEqual(user["id"], "p00")
        self.assertTrue(user["ban"]["active"])
        self.assertEqual(user["ban"]["reason"], "违规原因")
        self.assertEqual(user["plus"]["plus_used"], 7)
        self.assertEqual(user["friend_count"], 2)
        self.assertEqual(user["group_count"], 13)
        self.backend["plus_status_from_store"].assert_called_once()
        self.assertEqual(self.backend["plus_status_from_store"].call_args.args[0], "p00")
        self.assertNotIn("CHAT_DB", self.calls)
        self.assertNotIn("history", user["ban"])
        self.assert_safe(response)
        self.assertEqual(self.get("/users/unknown").status_code, 404)

    def test_chat_pages_are_ten_including_recalled_records_and_stable_with_append(self):
        path = "/rooms/" + quote("p00_p01", safe="") + "/messages"
        first = self.get(path + "?limit=999999")
        self.assertEqual([r["id"] for r in first.json["items"]], [f"m{i}" for i in range(15, 25)])
        self.assertNotIn("recalled_messages", first.json)
        self.assertEqual(first.json["next_before"], 15)
        # New messages arriving between clicks must not shift the older page.
        chats = copy.deepcopy(self.fixtures["CHAT_DB"])
        chats["p00_p01"].append(self.message(25))
        self.write("CHAT_DB", chats)
        second = self.get(path + "?before=15")
        third = self.get(path + "?before=5")
        self.assertEqual([r["id"] for r in second.json["items"]], [f"m{i}" for i in range(5, 15)])
        self.assertEqual([r["id"] for r in third.json["items"]], [f"m{i}" for i in range(5)])
        self.assertFalse(third.json["has_more"])
        self.assertIsNone(third.json["next_before"])
        self.assertEqual(third.json["total_count"], 26)
        self.assert_safe(first)

    def test_room_index_contains_no_message_bodies_and_group_path_decodes(self):
        response = self.get("/rooms")
        self.assertEqual(len(response.json["items"]), 10)
        self.assertNotIn("正文", response.get_data(as_text=True))
        self.assertEqual(set(response.json["items"][0]), {"id", "title", "kind", "message_count"})
        path = "/rooms/" + quote("group:g00", safe="") + "/messages"
        page = self.get(path)
        self.assertEqual(len(page.json["items"]), 10)
        self.assertEqual(page.json["total_count"], 14)
        self.assertEqual(self.get("/rooms/unknown/messages").status_code, 404)

    def test_groups_are_summary_only_and_selected_members_paginated(self):
        first = self.get("/groups")
        self.assertEqual(len(first.json["items"]), 10)
        self.assertNotIn("members", first.json["items"][0])
        self.assertEqual(self.get("/groups?q=1000012").json["items"][0]["id"], "g12")
        detail = self.get("/groups/g00")
        self.assertEqual(detail.json["group"]["member_count"], 23)
        self.assertEqual(len(detail.json["members"]), 10)
        self.assertEqual(detail.json["next_cursor"], 10)
        self.assertEqual(len(self.get("/groups/g00?cursor=20").json["members"]), 3)
        self.assertNotIn("members", detail.json["group"])
        self.assert_safe(first)
        self.assert_safe(detail)
        self.assertEqual(self.get("/groups/unknown").status_code, 404)

    def test_sections_page_data_is_whitelisted_and_policies_only_read_on_click(self):
        for name in ("announcements", "policies", "updates", "ai", "plus", "moderation", "videos"):
            with self.subTest(name=name):
                response = self.get("/sections/" + name)
                self.assertEqual(response.status_code, 200)
                self.assertLessEqual(len(response.json["items"]), 10)
                self.assert_safe(response)
        metadata = self.get("/sections/policies").get_data(as_text=True)
        self.assertNotIn("正文-only-on-click", metadata)
        self.assertNotIn("草稿不下发", metadata)
        policy = self.get("/sections/policies/agreement")
        self.assertEqual(policy.json["document"]["content"], "协议正文-only-on-click")
        self.assert_safe(policy)
        self.assertEqual(self.get("/sections/policies/private_key").status_code, 404)
        self.assertEqual(self.get("/sections/unknown").status_code, 404)
        self.assertEqual(len(self.get("/sections/ai?cursor=20").json["items"]), 3)
        seen = []
        cursor = 0
        while True:
            response = self.get(f"/sections/moderation?cursor={cursor}")
            self.assertLessEqual(len(response.json["items"]), 10)
            seen.extend(response.json["items"])
            if not response.json["has_more"]:
                break
            cursor = response.json["next_cursor"]
        self.assertEqual(sum(r["kind"] == "record" for r in seen), 24)
        self.assertEqual(sum(r["kind"] == "word" for r in seen), 24)

    def test_search_catalog_flattens_lists_into_ten_item_pages(self):
        first = self.get("/sections/videos")
        second = self.get("/sections/videos?cursor=10")
        final = self.get("/sections/videos?cursor=20")
        self.assertEqual([len(page.json["items"]) for page in (first, second, final)], [10, 10, 5])
        self.assertEqual(first.json["next_cursor"], 10)
        self.assertFalse(final.json["has_more"])
        self.assertEqual(first.json["items"][0]["url"], "https://example.test/video/0")
        self.assertEqual(final.json["items"][-1]["content"], "记录内容")
        self.assert_safe(final)
        for item in final.json["items"]:
            self.assertFalse(any(isinstance(v, (dict, list)) for v in item.values()))
        self.write("VIDEO_DB", [{"id": str(i), "title": str(i), "url": "https://example.test/"} for i in range(13)])
        self.assertEqual(len(self.get("/sections/videos?cursor=10").json["items"]), 3)

    def test_requests_are_read_only_and_cannot_make_offline_users_online(self):
        original = self.source_snapshot()
        online = copy.deepcopy(self.backend["online_users_map"])
        for path in ("/status", "/users", "/users/p00", "/users/p01", "/rooms",
                     "/rooms/group%3Ag00/messages", "/groups/g00", "/sections/plus",
                     "/sections/moderation", "/sections/updates"):
            self.assertEqual(self.get(path).status_code, 200)
        self.assertEqual(original, self.source_snapshot())
        self.assertEqual(online, self.backend["online_users_map"])
        self.backend["mark_active"].assert_not_called()
        self.backend["save_db"].assert_not_called()

    def test_bad_queries_empty_pages_and_unsupported_methods_are_safe(self):
        for value in ("-1", "1.2", "", "a", "9999999999999", "%2B2"):
            for path, field in (("/users", "cursor"), ("/groups/g00", "cursor"),
                                ("/rooms/p00_p01/messages", "before")):
                response = self.get(f"{path}?{field}={value}")
                self.assertEqual(response.status_code, 400)
                self.assert_safe(response)
        self.assertEqual(self.get("/users?q=" + "a" * 201).status_code, 400)
        self.assertEqual(self.get("/users?cursor=999999999999").json["items"], [])
        self.assertEqual(self.get("/rooms/p00_p01/messages?before=0").json["items"], [])
        for method, path in (("get", "/unknown"), ("post", "/users"), ("delete", "/status"), ("trace", "/status")):
            response = getattr(self.client, method)(PREFIX + path, headers=self.enable())
            self.assertIn(response.status_code, (404, 405))
            self.assert_safe(response)
        self.assertEqual(self.client.get("/api/ping").json, {"status": "ok"})

    def test_damaged_source_returns_safe_error_and_missing_source_is_empty(self):
        self.files["USER_DB"].write_text("invalid JSON " + SECRET, encoding="utf-8")
        response = self.get("/users")
        self.assertEqual(response.status_code, 503)
        self.assert_safe(response)
        self.files["USER_DB"].unlink()
        self.assertEqual(self.get("/users").json["items"], [])
        self.write("GROUP_DB", [SECRET])
        response = self.get("/groups")
        self.assertEqual(response.status_code, 503)
        self.assert_safe(response)
        with patch.object(self.service, "_read", side_effect=RuntimeError(SECRET + str(self.directory))):
            response = self.get("/users")
        self.assertEqual(response.status_code, 503)
        self.assert_safe(response)

    def test_empty_sources_work_and_no_selected_object_becomes_bulk_dump(self):
        for name in self.fixtures:
            self.write(name, {})
        self.backend.pop("plus_status_from_store")
        self.assertEqual(self.get("/status").json["server"]["registered_users"], 0)
        for path in ("/users", "/rooms", "/groups", "/sections/ai", "/sections/moderation", "/sections/videos"):
            response = self.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["items"], [])
        for path in ("/users/p00", "/groups/g00", "/rooms/group%3Ag00/messages", "/sections/policies/privacy"):
            self.assertEqual(self.get(path).status_code, 404)

    def test_real_server_business_gates_do_not_replace_admin_authentication(self):
        # Compile only the two gates, never importing the GUI entry point or data.
        source = ast.parse((ROOT / "123.py").read_text(encoding="utf-8-sig"))
        gates = {"enforce_account_ban", "enforce_policy_acceptance"}
        nodes = [node for node in source.body if isinstance(node, ast.FunctionDef) and node.name in gates]
        for node in nodes:
            node.decorator_list = []
        namespace = {"request": request, "jsonify": jsonify, "PUBLIC_BOOTSTRAP_ENDPOINTS": frozenset(),
                     "BAN_ACTOR_FIELDS": {}, "app": self.app,
                     "account_ban_status": Mock(return_value={"mode": "full", "message": "完全封禁", "until": 12345}),
                     "policy_status": Mock(return_value={"policy_required": True})}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "isolated-business-gates", "exec"), namespace)
        for name in gates:
            self.app.before_request(namespace[name])
        self.enable()
        response = self.client.get(PREFIX + "/users", headers={"X-Jimi-Account": "p00"})
        self.assertEqual(response.status_code, 401)
        response = self.client.get(PREFIX + "/users", headers={**self.enable(), "X-Jimi-Account": "p00"})
        self.assertEqual(response.status_code, 200)
        namespace["account_ban_status"].assert_not_called()
        namespace["policy_status"].assert_not_called()
        protected = self.client.get("/api/ping", headers={"X-Jimi-Account": "p00"})
        self.assertEqual(protected.status_code, 403)

    def test_local_console_account_binding_approval_and_unbinding(self):
        import base64
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        try:
            import customtkinter as ctk
            import tkinter
        except ImportError:
            self.skipTest("local console dependencies unavailable")
        try:
            root = ctk.CTk()
            root.withdraw()
        except tkinter.TclError:
            self.skipTest("Tk display unavailable")
        try:
            build_remote_admin_tab(root, self.service)
            root.update_idletasks()
            def descendants(widget, kind):
                for child in widget.winfo_children():
                    if isinstance(child, kind):
                        yield child
                    yield from descendants(child, kind)
            def button(parent, name):
                return next(b for b in descendants(parent, ctk.CTkButton) if b.cget("text") == name)
            entries = list(descendants(root, ctk.CTkEntry))
            self.assertEqual([e.cget("placeholder_text") for e in entries], ["管理员昵称"])
            next(descendants(root, ctk.CTkSwitch)).toggle()
            store = self.service.accounts
            create = button(root, "创建管理员账号")
            with patch.object(store, "issue_device_code", wraps=store.issue_device_code) as issue:
                entries[0].insert(0, "值班管理员")
                create.invoke()
                button(root, "值班管理员   ·   未绑定").invoke()
                issue.assert_not_called()
                bind = button(root, "绑定手机")
                console = bind.cget("command").__self__
                bind.invoke()
                issue.assert_called_once()
            first_code = console.code.cget("text")
            self.assertRegex(first_code, r"^[0-9]{6}$")
            key = ec.generate_private_key(ec.SECP256R1()).public_key()
            pub = base64.b64encode(key.public_bytes(serialization.Encoding.DER,
                                                    serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
            request = store.claim_device(first_code, pub, "测试手机")
            root.after(1700, root.quit)
            root.mainloop()
            labels = [l.cget("text") for l in descendants(console.approval, ctk.CTkLabel)]
            self.assertIn("测试手机", labels)
            self.assertIn(request["comparison_code"], labels)
            self.assertTrue(any("值班管理员" in l for l in labels))
            self.assertEqual(console.code.cget("text"), "")
            console.close_approval()
            console.refresh()
            self.assertIsNone(console.approval)
            button(root, "审核绑定申请   测试手机").invoke()
            button(console.approval, "核对一致，允许绑定").invoke()
            self.assertIsNone(console.approval)
            self.assertEqual(store.device_pair_status(request["request_id"], request["poll_token"])["state"], "approved")
            self.assertIn("测试手机", console.device_status.cget("text"))
            with patch("tkinter.messagebox.askyesno", return_value=False) as confirm:
                button(console.detail, "解除手机绑定").invoke()
                self.assertEqual(confirm.call_args.args[1], "是否要解除绑定？")
                self.assertTrue(console.rows[console.selected]["paired"])
            with patch("tkinter.messagebox.askyesno", return_value=True):
                button(console.detail, "解除手机绑定").invoke()
            self.assertEqual(bind.cget("text"), "重新绑定手机")
            bind.invoke()
            again = store.claim_device(console.code.cget("text"), pub, "再绑定的手机")
            store.approve_device(again["request_id"])
            console.refresh()
            self.assertEqual(bind.cget("text"), "解除手机绑定")
            store.revoke_device(console.selected)
            with patch.object(store, "issue_device_code") as issue:
                bind.invoke()  # Device unbound externally since the previous refresh.
                issue.assert_not_called()
            self.assertEqual(bind.cget("text"), "重新绑定手机")
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
