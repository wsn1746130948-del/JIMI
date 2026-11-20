# 测试阅读说明：本文件覆盖“远控操作校验、去重及审计”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Remote writes against isolated data files; never import the desktop entry."""
from __future__ import annotations

import ast
import base64
import calendar
import copy
from datetime import datetime, timedelta
import hashlib
import io
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import unicodedata
from unittest.mock import Mock
import uuid

from flask import Flask

import jimi_ai as ai_runtime
from jimi_remote_admin import install_remote_admin, PREFIX


ROOT = Path(__file__).resolve().parents[1]
SECRET = "only-fixture-never-a-production-key"


class RemoteActionTests(unittest.TestCase):
    def setUp(self):
        target = Path("D:/JIMI测试输出")
        target.mkdir(exist_ok=True, parents=True)
        folder = tempfile.TemporaryDirectory(prefix="remote-write-", dir=target)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.backend = {"BASE_DIR": str(self.folder), "DB_LOCK": threading.RLock(),
                        "online_users_map": {"a": time.time()}, "ONLINE_TIMEOUT": 45,
                        "server_http_state": "running", "JIMI_AI_ID": "__jimi_ai__"}
        self.data = {
            "USER_DB": {"a": "original-password", "b": "other-password", "c": "third-password"},
            "PROFILE_DB": {"a": "甲", "b": "乙", "c": "丙"},
            "UID_DB": {"accounts": {"a": "00001", "b": "00002", "c": "00003"}, "next": 4},
            "AVATAR_DB": {"a": "/api/media/a.png"}, "FRIEND_DB": {"a": ["b"], "b": ["a"]},
            "GROUP_DB": {"g": {"owner": "a", "members": ["a", "b"], "name": "群名"},
                         "h": {"owner": "c", "members": ["a", "b", "c"], "name": "其他群"}},
            "CHAT_DB": {"a_b": [{"id": f"m{i}", "sender": "a", "msg": f"正文{i}", "type": "text"} for i in range(25)],
                        "group:g": [{"id": "g1", "sender": "a", "msg": "group text", "type": "text"}]},
            "READ_DB": {"a": {"a_b": 10}, "b": {"a_b": 20, "group:g": 1}},
            "BAN_DB": {},
            "PLUS_DB": {"schema": 1, "free_question_limit": 20, "plus_question_limit": 300,
                        "policy_id": "fixture", "reset_seconds": 0, "reset_anchor": None, "users": {}},
            "POLICY_DB": {"draft": {"agreement": "旧协议", "privacy": "旧隐私"}, "published": None, "acceptances": {}},
            "AI_SERVICES_DB": {"schema": 1, "profiles": [{"id": "model-1", "name": "原名称", "provider": "deepseek",
                                  "base_url": "https://api.example.test", "model": "deepseek-chat",
                                  "api_key": SECRET, "web_search": False}], "published": None},
            "MODERATION_CONFIG": {}, "VIDEO_DB": {"猫": ["https://example.test/cat"]},
            "VERSION_FILE": {"schema_version": 2, "mobile": {"enabled": True, "notes": "old"},
                             "desktop": {"enabled": True, "notes": "desktop-old"}, "server": {"enabled": False}},
        }
        for name, value in self.data.items():
            self.backend[name] = str(self.folder / (name.lower() + ".json"))
            Path(self.backend[name]).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        self.backend["ANNOUNCE_FILE"] = str(self.folder / "announcement.txt")
        Path(self.backend["ANNOUNCE_FILE"]).write_text("旧公告", encoding="utf-8")
        self.backend["PLUS_PAYMENT_CODE"] = str(self.folder / "payment.bin")
        self.writes = []

        def load(path, default=None):
            try:
                return json.loads(Path(path).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {} if default is None else default

        def save(path, value):
            self.writes.append(Path(path).name)
            Path(path).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

        self.backend.update(load_db=load, save_db=save, time=time, json=json, uuid=uuid, os=os,
                            calendar=calendar, math=math, datetime=datetime, timedelta=timedelta,
                            ai_runtime=ai_runtime, tempfile=tempfile, unicodedata=unicodedata)
        self.backend["load_account_bans"] = lambda: self.read("BAN_DB")
        self.backend["load_plus_store"] = lambda: self.read("PLUS_DB")
        self.backend["load_ai_service_store"] = lambda: self.read("AI_SERVICES_DB")
        self.backend["load_policy_store"] = lambda: self.read("POLICY_DB")
        self.backend["plus_status_for"] = lambda phone: {"enabled": self.read("PLUS_DB").get("users", {}).get(phone, {}).get("enabled", False)}
        self.backend["load_update_manifest"] = lambda migrate=False: self.read("VERSION_FILE")
        self.backend["perform_update_publication"] = Mock()
        self.backend["mobile_update_publisher"] = Mock()
        self.backend["mark_active"] = Mock(side_effect=AssertionError("admin never impersonates online activity"))
        functions = {"account_ban_deadline", "set_account_ban", "release_account_ban", "save_plus_policy", "set_user_plus",
                     "save_policy_draft", "publish_policies", "save_ai_service_profile", "publish_ai_services", "delete_ai_service",
                     "default_moderation_rules", "load_moderation_rules", "validate_moderation_rules", "normalize_moderation_text"}
        tree = ast.parse((ROOT / "123.py").read_text(encoding="utf-8-sig"))
        nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in functions]
        self.assertEqual({n.name for n in nodes}, functions)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "isolated-admin-helpers", "exec"), self.backend)
        self.write("MODERATION_CONFIG", self.backend["default_moderation_rules"]())
        self.app = Flask("isolated-remote-writes")
        self.app.config.update(TESTING=True)
        self.service = install_remote_admin(self.app, self.backend)
        self.service.set_enabled(True)
        self.service.accounts.create("fixtureadmin", "strong-fixture-password123")
        self.session = self.service.accounts.login("fixtureadmin", "strong-fixture-password123")
        self.headers = {"Authorization": "Bearer " + self.session["token"]}
        self.client = self.app.test_client()
        self.client.environ_base["jimi.secure_channel"] = True
        self.original_audit = self.service.audit_operation
        self.audit = Mock()
        self.service.audit_operation = self.audit

    def read(self, name):
        return self.backend["load_db"](self.backend[name])

    def write(self, name, value):
        Path(self.backend[name]).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def forms(self, section, target=""):
        response = self.client.get(PREFIX + "/manage/" + section, query_string={"target_id": target}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def body(self, section, action, values=None, target=""):
        response = self.forms(section, target)
        form = next(f for f in response["forms"] if f["id"] == action)
        defaults = {f["name"]: f.get("value", "") for f in form["fields"]}
        defaults.update(values or {})
        return {"request_id": uuid.uuid4().hex, "target_id": target, "values": defaults,
                "revision": response["revision"], "confirmed": True}

    def act(self, section, action, values=None, target="", expected=200):
        body = self.body(section, action, values, target)
        response = self.client.post(PREFIX + "/actions/" + action, json=body, headers=self.headers)
        self.assertEqual(response.status_code, expected, response.json)
        return response

    def wait_job(self, identifier):
        for _ in range(200):
            response = self.client.get(PREFIX + "/manage/jobs/" + identifier, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.json)
            if response.json["job"]["state"] != "running":
                return response.json["job"]
            time.sleep(.005)
        self.fail("Fixture job did not finish")

    def upload(self, raw=b"apk fixture"):
        response = self.client.post(PREFIX + "/uploads/begin", json={"filename": "test.apk", "size": len(raw)}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        identifier = response.json["upload"]["id"]
        response = self.client.put(PREFIX + f"/uploads/{identifier}/chunks?offset=0", data=raw, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        return identifier

    def test_actions_require_authorization_and_remote_enable_before_any_write(self):
        body = self.body("users", "user.rename", {"nickname": "new"}, "a")
        for headers in ({}, {"Authorization": "Bearer " + "a" * 64}):
            response = self.client.post(PREFIX + "/actions/user.rename", json=body, headers=headers)
            self.assertEqual(response.status_code, 401)
        self.service.set_enabled(False)
        self.assertEqual(self.client.post(PREFIX + "/actions/user.rename", json=body, headers=self.headers).status_code, 404)
        self.assertEqual(self.writes, [])

    def test_feature_switches_use_authorization_atomic_revision_and_existing_audit(self):
        from jimi_feature_flags_server import FeatureFlagStore
        from jimi_feature_flags import FEATURE_SPECS
        store = FeatureFlagStore(self.folder / "mobile_features.json")
        self.backend["feature_flags"] = store
        initial = store.snapshot()
        form = self.forms("feature_flags")
        fields = form["forms"][0]["fields"]
        self.assertEqual({row["name"] for row in fields}, {row["key"] for row in FEATURE_SPECS})
        self.assertTrue(all(row["type"] == "boolean" and row["value"] is True for row in fields))
        body = self.body("feature_flags", "feature_flags.save", {"chat": False, "ai_search": False})
        path = PREFIX + "/actions/feature_flags.save"
        self.assertEqual(self.client.post(path, json=body).status_code, 401)
        self.assertEqual(store.snapshot(), initial)
        store.update({"web_search": False})
        self.assertEqual(self.client.post(path, json=body, headers=self.headers).status_code, 409)
        self.assertTrue(store.snapshot()["flags"]["chat"])
        self.act("feature_flags", "feature_flags.save", {"chat": False, "ai_search": False})
        flags = store.snapshot()["flags"]
        self.assertFalse(flags["chat"])
        self.assertFalse(flags["web_search"])
        self.assertTrue(flags["friends"])
        self.assertEqual(self.audit.call_args.args[:3], ("feature_flags.save", "手机功能开关", True))
        page = self.client.get(PREFIX + "/sections/feature_flags", headers=self.headers)
        self.assertEqual(page.status_code, 200, page.json)
        self.assertEqual(len(page.json["items"]), 10)
        friend = next(row for row in page.json["items"] if row["id"] == "friends")
        self.assertTrue(friend["enabled"])
        self.assertFalse(friend["effective_enabled"])

    def test_feature_switches_recheck_revision_inside_the_store(self):
        from jimi_feature_flags_server import FeatureFlagStore
        store = FeatureFlagStore(self.folder / "mobile_features.json")
        self.backend["feature_flags"] = store
        body = self.body("feature_flags", "feature_flags.save", {"chat": False})
        update = store.update
        def raced_update(patch, expected_revision=None):
            update({"mine": False})
            return update(patch, expected_revision)
        store.update = raced_update
        response = self.client.post(PREFIX + "/actions/feature_flags.save", json=body, headers=self.headers)
        self.assertEqual(response.status_code, 409, response.json)
        self.assertTrue(store.snapshot()["flags"]["chat"])
        self.assertFalse(store.snapshot()["flags"]["mine"])

    def test_explicit_user_rename_password_and_invalid_input(self):
        self.act("users", "user.rename", {"nickname": "新昵称"}, "a")
        self.act("users", "user.password", {"password": "new-password"}, "a")
        self.assertEqual(self.read("PROFILE_DB")["a"], "新昵称")
        self.assertEqual(self.read("USER_DB")["a"], "new-password")
        self.act("users", "user.password", {"password": "short"}, "a", 400)
        self.assertEqual(self.read("USER_DB")["b"], "other-password")
        self.backend["mark_active"].assert_not_called()

    def test_confirmation_revision_and_unknown_fields_reject_without_writes(self):
        body = self.body("users", "user.ban", {"reason": "reason"}, "a")
        body["confirmed"] = False
        response = self.client.post(PREFIX + "/actions/user.ban", json=body, headers=self.headers)
        self.assertEqual(response.json["code"], "CONFIRMATION_REQUIRED")
        body["confirmed"] = True
        self.write("PROFILE_DB", {"a": "changed", "b": "乙"})
        self.assertEqual(self.client.post(PREFIX + "/actions/user.ban", json=body, headers=self.headers).status_code, 409)
        body = self.body("users", "user.rename", {"nickname": "new", "arbitrary_path": "file"}, "a")
        self.assertEqual(self.client.post(PREFIX + "/actions/user.rename", json=body, headers=self.headers).status_code, 400)
        self.assertEqual(self.writes, [])

    def test_ban_reasons_and_unban_use_existing_business_helpers(self):
        self.act("users", "user.ban", {"mode": "full", "amount": 2, "unit": "小时", "reason": "管理员说明"}, "b")
        record = self.read("BAN_DB")["b"]
        self.assertEqual(record["mode"], "full")
        self.assertEqual(record["public_reason"], "管理员说明")
        self.assertEqual(record["history"][0]["source"], "远程管理员")
        self.assertAlmostEqual(record["until"] - record["started_at"], 7200, places=3)
        self.act("users", "user.unban", target="b")
        self.assertIn("revoked_at", self.read("BAN_DB")["b"])

    def test_idempotent_plus_renewal_and_conflicting_reuse(self):
        body = self.body("users", "user.plus", {"enabled": True, "amount": 2, "unit": "天"}, "a")
        first = self.client.post(PREFIX + "/actions/user.plus", json=body, headers=self.headers)
        self.assertEqual(first.status_code, 200, first.json)
        expiry = self.read("PLUS_DB")["users"]["a"]["expires_at"]
        self.assertEqual(self.client.post(PREFIX + "/actions/user.plus", json=body, headers=self.headers).status_code, 200)
        self.assertEqual(self.read("PLUS_DB")["users"]["a"]["expires_at"], expiry)
        body["values"]["amount"] = 3
        self.assertEqual(self.client.post(PREFIX + "/actions/user.plus", json=body, headers=self.headers).status_code, 409)

    def test_delete_user_removes_owned_groups_but_preserves_uid_registry(self):
        uid = self.read("UID_DB")
        self.act("users", "user.delete", target="a")
        self.assertNotIn("a", self.read("USER_DB"))
        self.assertNotIn("g", self.read("GROUP_DB"))
        self.assertNotIn("a", self.read("GROUP_DB")["h"]["members"])
        self.assertEqual(self.read("FRIEND_DB")["b"], [])
        self.assertNotIn("group:g", self.read("CHAT_DB"))
        self.assertNotIn("group:g", self.read("READ_DB")["b"])
        self.assertEqual(self.read("UID_DB"), uid)

    def test_delete_message_is_tombstone_without_shifting_paged_history(self):
        self.act("rooms", "message.delete", {"message_id": "m22"}, "a_b")
        messages = self.read("CHAT_DB")["a_b"]
        self.assertEqual(len(messages), 25)
        self.assertEqual(messages[22]["type"], "recalled")
        response = self.client.get(PREFIX + "/rooms/a_b/messages", headers=self.headers)
        self.assertEqual(len(response.json["items"]), 10)
        self.assertEqual(response.json["next_before"], 15)
        self.assertEqual(response.json["items"][7]["id"], "m22")
        self.act("rooms", "room.clear", target="a_b")
        self.assertEqual(self.read("CHAT_DB")["a_b"], [])
        self.assertNotIn("a_b", self.read("READ_DB")["b"])

    def test_group_operations_preserve_owner_and_cancel_assistant(self):
        self.service.audit_operation = self.original_audit
        self.act("groups", "group.rename", {"name": "新群名"}, "g")
        self.act("groups", "group.kick", {"member": "a"}, "g", 400)
        self.act("groups", "group.kick", {"member": "b"}, "g")
        self.act("groups", "group.assistant", {"enabled": True, "name": "新助手", "mode": "chat"}, "g", 400)
        self.act("groups", "group.assistant", {"enabled": False, "name": "新助手", "mode": "single"}, "g")
        self.assertFalse(self.read("GROUP_DB")["g"]["ai_enabled"])
        self.act("groups", "group.disband", target="g")
        self.assertNotIn("group:g", self.read("CHAT_DB"))
        item = self.client.get(PREFIX + "/audit", headers=self.headers).json["items"][0]
        self.assertEqual((item["action_label"], item["target_label"]), ("解散群聊", "新群名"))

    def test_announcement_and_policies_publish_separately(self):
        self.act("announcements", "announcement.save", {"content": "新公告"})
        self.assertEqual(Path(self.backend["ANNOUNCE_FILE"]).read_text(encoding="utf-8"), "新公告")
        values = {"agreement": "新版协议", "privacy": "新版隐私"}
        self.act("policies", "policy.draft", values)
        self.assertIsNone(self.read("POLICY_DB")["published"])
        self.act("policies", "policy.publish", values)
        self.assertEqual(self.read("POLICY_DB")["published"]["agreement"], "新版协议")

    def test_ai_forms_do_not_expose_key_and_empty_edit_retains_it(self):
        forms = self.forms("ai", "model-1")
        self.assertNotIn(SECRET, json.dumps(forms))
        self.act("ai", "ai.save", {"name": "新服务名", "api_key": ""}, "model-1")
        self.assertEqual(self.read("AI_SERVICES_DB")["profiles"][0]["api_key"], SECRET)
        self.act("ai", "ai.publish", {"profile_ids": "model-1", "default_id": "model-1"})
        self.assertEqual(self.read("AI_SERVICES_DB")["published"]["profiles"][0]["name"], "新服务名")
        self.act("ai", "ai.delete", target="model-1")
        self.assertEqual(self.read("AI_SERVICES_DB")["profiles"], [])

    def test_quota_and_video_edits_are_persisted(self):
        self.act("plus", "plus.policy", {"free_question_limit": 8, "plus_question_limit": 88, "reset_seconds": 0})
        self.assertEqual(self.read("PLUS_DB")["plus_question_limit"], 88)
        self.act("videos", "video.save", {"entry_id": "狗", "value": ["https://example.test/dog"]})
        self.assertEqual(self.read("VIDEO_DB")["狗"], ["https://example.test/dog"])
        self.act("videos", "video.delete", {"entry_id": "狗"})
        self.assertEqual(self.audit.call_args.kwargs["target_label"], "视频条目 · 狗")
        self.assertNotIn("狗", self.read("VIDEO_DB"))

    def test_remote_ai_rotation_requires_publication_and_keeps_both_keys_private(self):
        self.service.audit_operation = self.original_audit
        publish = {"profile_ids": "model-1", "default_id": "model-1"}
        self.act("ai", "ai.publish", publish)
        replacement = "another-fake-key-for-isolated-test"
        change = self.act("ai", "ai.save", {"api_key": replacement}, "model-1")
        self.assertEqual(self.read("AI_SERVICES_DB")["published"]["profiles"][0]["api_key"], SECRET)
        self.act("ai", "ai.publish", publish)
        self.assertEqual(self.read("AI_SERVICES_DB")["published"]["profiles"][0]["api_key"], replacement)
        for response in [change.json, self.forms("ai", "model-1"),
                         self.client.get(PREFIX + "/sections/ai", headers=self.headers).json,
                         self.service.accounts.audit_page()]:
            for sensitive in [SECRET, replacement]:
                self.assertNotIn(sensitive, json.dumps(response))

    def test_simple_word_edits_preserve_penalties_and_use_server_validation(self):
        self.service.audit_operation = self.original_audit
        rules = self.backend["default_moderation_rules"]()
        rules["repeated"].update(threshold=41, amount=6, mode="full")
        rules["light"]["words"] = ["保留词"]
        rules["medium"]["words"] = ["已有词"]
        self.write("MODERATION_CONFIG", rules)
        change = {"level": "medium", "operation": "add", "words": "新词\n已有词\n\n另一词\n 新词 "}
        self.act("moderation", "moderation.words", change)
        rules["medium"]["words"] = ["已有词", "新词", "另一词"]
        self.assertEqual(self.read("MODERATION_CONFIG"), rules)
        self.act("moderation", "moderation.words", dict(change, operation="remove", words="已有词\n不存在"))
        rules["medium"]["words"] = ["新词", "另一词"]
        self.assertEqual(self.read("MODERATION_CONFIG"), rules)
        self.act("moderation", "moderation.words", dict(change, words="\u200b"), expected=400)
        self.assertEqual(self.read("MODERATION_CONFIG"), rules)
        audit = self.service.accounts.audit_page()["items"]
        self.assertIn("添加中度违禁词", [row["target"] for row in audit])
        self.assertNotIn("新词", json.dumps(audit, ensure_ascii=False))

    def test_history_delete_and_clear_leave_active_ban_in_place(self):
        self.act("users", "user.ban", {"reason": "one"}, "a")
        self.act("users", "user.unban", target="a")
        self.act("moderation", "moderation.history_delete", {"user_id": "a", "index": 1})
        self.assertEqual(len(self.read("BAN_DB")["a"]["history"]), 1)
        self.act("moderation", "moderation.history_clear", {"user_id": "a"})
        self.assertEqual(self.read("BAN_DB")["a"]["history"], [])
        self.assertIn("revoked_at", self.read("BAN_DB")["a"])

    def test_upload_retransmits_are_checked_and_cancel_removes_only_own_temp(self):
        identifier = self.upload(b"abcdef")
        same = self.client.put(PREFIX + f"/uploads/{identifier}/chunks?offset=0", data=b"abcdef", headers=self.headers)
        self.assertEqual(same.status_code, 200)
        different = self.client.put(PREFIX + f"/uploads/{identifier}/chunks?offset=0", data=b"abcdefg", headers=self.headers)
        self.assertEqual(different.status_code, 409)
        bad = self.client.post(PREFIX + "/uploads/begin", json={"filename": "../file.apk", "size": 1}, headers=self.headers)
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.client.post(PREFIX + f"/uploads/{identifier}/cancel", headers=self.headers).status_code, 200)
        self.assertEqual(list((self.folder / "updates" / "remote-upload").iterdir()), [])

    def test_function_cover_upload_cannot_be_seen_or_cancelled_by_another_admin(self):
        response = self.client.post(PREFIX + "/uploads/begin", json={"filename": "cover.png", "size": 4,
            "purpose": "function_cover"}, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        identifier = response.json["upload"]["id"]
        self.service.accounts.create("otheradmin", "other-fixture-password123")
        other = self.service.accounts.login("otheradmin", "other-fixture-password123")
        headers = {"Authorization": "Bearer " + other["token"]}
        self.assertEqual(self.client.get(PREFIX + f"/uploads/{identifier}", headers=headers).status_code, 404)
        self.assertEqual(self.client.post(PREFIX + f"/uploads/{identifier}/cancel", headers=headers).status_code, 404)
        self.assertEqual(self.client.put(PREFIX + f"/uploads/{identifier}/chunks?offset=0", data=b"test",
                                         headers=self.headers).status_code, 200)
        self.assertEqual(self.client.post(PREFIX + f"/uploads/{identifier}/cancel", headers=self.headers).status_code, 200)
        self.assertEqual(list((self.folder / "updates" / "remote-upload").iterdir()), [])

    def test_publish_runs_without_holding_database_and_duplicate_request_does_not_repeat(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def publish(*args):
            entered.set()
            self.assertTrue(release.wait(3))
        self.backend["perform_update_publication"] = Mock(side_effect=publish)
        identifier = self.upload()
        body = self.body("updates", "update.publish", {"upload_id": identifier, "version": "2.0.0"})
        response = self.client.post(PREFIX + "/actions/update.publish", json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(entered.wait(1))
        repeated = self.client.post(PREFIX + "/actions/update.publish", json=body, headers=self.headers)
        self.assertEqual(repeated.json["job"]["id"], response.json["job"]["id"])
        self.act("users", "user.rename", {"nickname": "still responsive"}, "b")
        release.set()
        self.assertEqual(self.wait_job(response.json["job"]["id"])["state"], "done")
        self.assertEqual(self.backend["perform_update_publication"].call_count, 1)
        self.assertEqual(list((self.folder / "updates" / "remote-upload").iterdir()), [])

    def test_uploaded_update_preserves_auto_mode_and_reports_generated_artifacts(self):
        summary = "已生成 2 个基包差分，压缩下载 12.0 MB。"
        self.backend["perform_update_publication"] = Mock(return_value=summary)
        identifier = self.upload()
        response = self.act("updates", "update.publish", {"upload_id": identifier, "version": "3.0.0"})
        job = self.wait_job(response.json["job"]["id"])
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["msg"], summary)
        args = self.backend["perform_update_publication"].call_args.args
        self.assertIs(args[-1], True)
        self.assertTrue(args[-2].endswith(".apk"))

    def test_withdraw_waits_for_publisher_outside_db_and_preserves_new_other_channel(self):
        publication_lock = threading.Lock()
        publication_lock.acquire()
        entered = threading.Event()
        self.addCleanup(lambda: publication_lock.release() if publication_lock.locked() else None)
        def withdraw(*, commit_callback):
            entered.set()
            with publication_lock:
                commit_callback(None, None)
        self.backend["mobile_update_publisher"].withdraw.side_effect = withdraw
        response = self.act("updates", "update.withdraw", {"channel": "mobile"})
        self.assertTrue(entered.wait(1))
        self.act("users", "user.rename", {"nickname": "can still manage"}, "b")
        manifest = self.read("VERSION_FILE")
        manifest["desktop"]["notes"] = "newly published"
        self.write("VERSION_FILE", manifest)
        publication_lock.release()
        self.assertEqual(self.wait_job(response.json["job"]["id"])["state"], "done")
        self.assertFalse(self.read("VERSION_FILE")["mobile"]["enabled"])
        self.assertEqual(self.read("VERSION_FILE")["desktop"]["notes"], "newly published")

    def test_publication_failure_does_not_expose_path_or_secret(self):
        self.backend["perform_update_publication"].side_effect = ValueError("D:/private/" + SECRET)
        response = self.act("updates", "update.publish_url", {"download_url": "https://example.test/app.apk", "version": "3.0"})
        job = self.wait_job(response.json["job"]["id"])
        self.assertEqual(job["state"], "error")
        self.assertNotIn(SECRET, json.dumps(job))
        self.assertNotIn("D:/", json.dumps(job))

    def test_operation_audit_is_once_and_never_contains_entered_secrets(self):
        body = self.body("users", "user.password", {"password": SECRET}, "a")
        self.assertEqual(self.audit.call_count, 0)  # Merely reading forms is silent.
        response = self.client.post(PREFIX + "/actions/user.password", json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(self.audit.call_count, 1)
        self.assertEqual(self.audit.call_args.args, ("user.password", "a", True, body["request_id"]))
        self.assertNotIn(SECRET, repr(self.audit.call_args))
        self.client.post(PREFIX + "/actions/user.password", json=body, headers=self.headers)
        self.forms("users", "a")
        self.assertEqual(self.audit.call_count, 1)

    def test_failed_mutation_and_retry_are_recorded_once_without_exception_details(self):
        self.backend["save_db"] = Mock(side_effect=OSError("private file " + SECRET))
        body = self.body("users", "user.rename", {"nickname": "valid"}, "a")
        for _ in range(2):
            response = self.client.post(PREFIX + "/actions/user.rename", json=body, headers=self.headers)
            self.assertEqual(response.status_code, 503)
            self.assertNotIn(SECRET, response.text)
        self.assertEqual(self.backend["save_db"].call_count, 1)
        self.assertEqual(self.audit.call_count, 1)
        self.assertEqual(self.audit.call_args.args, ("user.rename", "a", False, body["request_id"]))
        self.assertNotIn(SECRET, repr(self.audit.call_args))

    def test_publication_records_completion_not_polling_and_captures_actor(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def publish(*args):
            entered.set()
            self.assertTrue(release.wait(3))
        self.backend["perform_update_publication"] = Mock(side_effect=publish)
        body = self.body("updates", "update.publish_url", {"download_url": "https://example.test/app.apk", "version": "3.0"})
        response = self.client.post(PREFIX + "/actions/update.publish_url", json=body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(entered.wait(1))
        self.assertEqual(self.audit.call_count, 0)
        self.client.get(PREFIX + "/manage/jobs/" + response.json["job"]["id"], headers=self.headers)
        self.assertEqual(self.audit.call_count, 0)
        release.set()
        self.assertEqual(self.wait_job(response.json["job"]["id"])["state"], "done")
        self.assertEqual(self.audit.call_count, 1)
        self.assertEqual(self.audit.call_args.kwargs["actor"]["username"], "fixtureadmin")
        self.assertEqual(self.audit.call_args.args, ("update.publish_url", "mobile", True, body["request_id"]))
        self.client.post(PREFIX + "/actions/update.publish_url", json=body, headers=self.headers)
        self.assertEqual(self.audit.call_count, 1)

    def test_audit_storage_failure_does_not_repeat_successful_mutation(self):
        self.audit.side_effect = OSError("disk full")
        body = self.body("users", "user.plus", {"enabled": True, "amount": 2, "unit": "天"}, "a")
        first = self.client.post(PREFIX + "/actions/user.plus", json=body, headers=self.headers)
        self.assertEqual(first.status_code, 200, first.json)
        self.assertIn("管理记录写入失败", first.json["msg"])
        expiry = self.read("PLUS_DB")["users"]["a"]["expires_at"]
        self.client.post(PREFIX + "/actions/user.plus", json=body, headers=self.headers)
        self.assertEqual(self.read("PLUS_DB")["users"]["a"]["expires_at"], expiry)
        self.assertEqual(self.audit.call_count, 1)

    def test_receipts_uploads_and_jobs_are_isolated_by_account(self):
        self.service.accounts.create("anotheradmin", "another-strong-password123")
        other = self.service.accounts.login("anotheradmin", "another-strong-password123")
        identifier = uuid.uuid4().hex
        one = self.headers
        two = {"Authorization": "Bearer " + other["token"]}
        body = self.body("users", "user.rename", {"nickname": "first"}, "a")
        body["request_id"] = identifier
        self.assertEqual(self.client.post(PREFIX + "/actions/user.rename", json=body, headers=one).status_code, 200)
        second = self.body("users", "user.rename", {"nickname": "second"}, "b")
        second["request_id"] = identifier
        self.assertEqual(self.client.post(PREFIX + "/actions/user.rename", json=second, headers=two).status_code, 200)
        self.assertEqual(self.read("PROFILE_DB")["b"], "second")
        upload_id = self.upload(b"fake apk")
        self.assertEqual(self.client.get(PREFIX + "/uploads/" + upload_id, headers=two).status_code, 404)
        self.assertEqual(self.client.post(PREFIX + "/uploads/" + upload_id + "/cancel", headers=two).status_code, 404)
        publication = self.act("updates", "update.publish", {"upload_id": upload_id, "version": "2"})
        self.assertEqual(self.client.get(PREFIX + "/manage/jobs/" + publication.json["job"]["id"], headers=two).status_code, 404)
        self.assertEqual(self.wait_job(publication.json["job"]["id"])["state"], "done")

    def test_same_account_relogin_recovers_receipt_and_upload_without_repeating_write(self):
        body = self.body("users", "user.plus", {"enabled": True, "amount": 2, "unit": "天"}, "a")
        self.assertEqual(self.client.post(PREFIX + "/actions/user.plus", json=body, headers=self.headers).status_code, 200)
        expiry = self.read("PLUS_DB")["users"]["a"]["expires_at"]
        identifier = self.upload()
        self.service.accounts.logout(self.session["token"])
        self.assertEqual(self.client.get(PREFIX + "/uploads/" + identifier, headers=self.headers).status_code, 401)
        new_session = self.service.accounts.login("fixtureadmin", "strong-fixture-password123")
        self.headers = {"Authorization": "Bearer " + new_session["token"]}
        self.assertEqual(self.client.get(PREFIX + "/uploads/" + identifier, headers=self.headers).status_code, 200)
        self.assertEqual(self.client.post(PREFIX + "/actions/user.plus", json=body, headers=self.headers).status_code, 200)
        self.assertEqual(self.read("PLUS_DB")["users"]["a"]["expires_at"], expiry)
        self.assertEqual(self.audit.call_count, 1)

    def test_real_audit_has_one_login_and_one_operation_without_secret_or_read_noise(self):
        self.service.audit_operation = self.original_audit
        body = self.body("users", "user.password", {"password": SECRET}, "a")
        for _ in range(2):
            self.client.post(PREFIX + "/actions/user.password", json=body, headers=self.headers)
            self.forms("users", "a")
            self.client.get(PREFIX + "/rooms/a_b/messages", headers=self.headers)
        records = self.service.accounts.audit_page()["items"]
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0]["actor"], "fixtureadmin")
        self.assertEqual(records[0]["action"], "user.password")
        self.assertEqual(records[0]["target"], "a")
        self.assertEqual(records[1]["message"], "fixtureadmin 登录了远程管理")
        self.assertNotIn(SECRET, json.dumps(records))


if __name__ == "__main__":
    unittest.main()
