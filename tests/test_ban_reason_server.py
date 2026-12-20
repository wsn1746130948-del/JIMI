# 测试阅读说明：本文件覆盖“服务端封禁状态与原因保存”的回归场景。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Ban notices over in-process Flask requests; no GUI, real DB, or socket startup."""

import ast
import calendar
import copy
from datetime import datetime, timedelta
import hashlib
from pathlib import Path
import threading
import time
from types import SimpleNamespace
import unicodedata
import uuid
import unittest

from flask import Flask, jsonify, request


REPOSITORY = Path(__file__).resolve().parents[1]
NOW = 1_800_000_000.0


def isolated_server():
    app = Flask(__name__)
    app.testing = True
    databases = {
        "users": {"fixture": "fixture-password", "friend": "friend-password"},
        "uids": {"accounts": {"fixture": "00001"}},
        "bans": {},
    }
    names = {
        "active_account_ban", "account_ban_deadline", "set_account_ban",
        "release_account_ban", "account_ban_reason", "account_ban_details",
        "account_ban_status", "public_account_ban", "default_moderation_rules",
        "normalize_moderation_text", "moderate_chat_message", "enforce_account_ban",
        "password_bytes", "account_password_matches", "login", "heartbeat",
    }
    tree = ast.parse((REPOSITORY / "123.py").read_text(encoding="utf-8"))
    selected = [node for node in tree.body if
                (isinstance(node, ast.FunctionDef) and node.name in names) or
                (isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id in {"BAN_ACTOR_FIELDS", "PUBLIC_BOOTSTRAP_ENDPOINTS"}
                    for target in node.targets))]
    assert {node.name for node in selected if isinstance(node, ast.FunctionDef)} == names

    def load(name, default=None):
        return copy.deepcopy(databases.get(name, default))

    def save(name, value):
        databases[name] = copy.deepcopy(value)

    env = {
        "app": app, "request": request, "jsonify": jsonify,
        "DB_LOCK": threading.RLock(), "USER_DB": "users", "UID_DB": "uids", "BAN_DB": "bans",
        "time": SimpleNamespace(time=lambda: NOW, localtime=time.localtime, strftime=time.strftime),
        "calendar": calendar, "datetime": datetime, "timedelta": timedelta,
        "hashlib": hashlib, "unicodedata": unicodedata, "uuid": uuid, "online_users_map": {},
        "load_db": load, "save_db": save, "load_account_bans": lambda: load("bans"),
        "mark_active": lambda phone: None, "ONLINE_TIMEOUT": 45,
        "user_summary": lambda phone: {"phone": phone, "nickname": "测试用户"},
        "policy_status": lambda phone: {},
    }
    exec(compile(ast.Module(body=selected, type_ignores=[]), "isolated-ban-server", "exec"), env)
    rules = env["default_moderation_rules"]()
    env["load_moderation_rules"] = lambda: copy.deepcopy(rules)

    @app.post("/api/send_msg", endpoint="send_msg")
    def fixture_send():
        return jsonify(status="success")

    return env, databases, rules, app.test_client()


class BanReasonServerTests(unittest.TestCase):
    def setUp(self):
        self.server, self.databases, self.rules, self.client = isolated_server()

    def ban(self, mode="chat", reason="冒充其他用户", **options):
        return self.server["set_account_ban"]("fixture", 2, "天", mode=mode, reason=reason, **options)

    def status(self):
        return self.server["account_ban_status"]("fixture")

    def test_manual_chat_and_full_notices_reach_login_heartbeat_and_blocked_requests(self):
        for mode in ("chat", "full"):
            with self.subTest(mode=mode):
                self.ban(mode=mode, reason="管理员核实：冒充其他用户\n请先联系管理员申诉")
                expected = self.status()
                self.assertEqual(expected["reason"], "管理员核实：冒充其他用户\n请先联系管理员申诉")
                self.assertIn("封禁原因：" + expected["reason"], expected["message"])
                self.assertIn("解封时间：" + expected["until_text"], expected["message"])
                self.assertEqual(expected["until"], NOW + 2 * 86400)
                self.assertEqual(set(expected), {"mode", "until", "until_text", "reason", "message"})
                login = self.client.post("/api/login", json={"phone": "fixture", "password": "fixture-password"})
                heartbeat = self.client.post("/api/heartbeat", json={"phone": "fixture"})
                denied = self.client.post("/api/send_msg", json={"sender": "fixture"})
                self.assertEqual(login.status_code, 200)
                self.assertEqual(heartbeat.status_code, 200)
                self.assertEqual(denied.status_code, 403)
                for response in (login, heartbeat, denied):
                    self.assertEqual(response.json["account_ban"], expected)
                self.assertEqual(denied.json["msg"], expected["message"])
                self.assertEqual(denied.json["code"], "ACCOUNT_FULL_BANNED" if mode == "full" else "ACCOUNT_BANNED")

    def test_legacy_record_without_reason_or_duration_still_gives_a_complete_notice(self):
        for mode in ("chat", "full"):
            with self.subTest(mode=mode):
                self.databases["bans"]["fixture"] = {"mode": mode, "until": str(NOW + 3600)}
                status = self.status()
                self.assertIn("管理员未填写具体原因", status["reason"])
                self.assertIn("封禁原因：", status["message"])
                self.assertIn("解封时间：", status["message"])
                self.assertNotIn("封禁时长：None", status["message"])

    def test_blank_default_reason_has_an_explicit_explanation(self):
        for reason in ("", "   ", "管理员手动封禁"):
            with self.subTest(reason=reason):
                self.ban(reason=reason)
                self.assertIn("管理员未填写具体原因", self.status()["reason"])

    def test_reban_replaces_an_earlier_automatic_public_reason(self):
        self.ban(reason="严重违规；命中：管理员审计词", source="违禁词自动检测", public_reason="严重违规")
        self.ban(reason="恶意冒用群主身份")
        self.assertEqual(self.status()["reason"], "恶意冒用群主身份")
        self.assertNotIn("严重违规", self.status()["message"])

    def test_legacy_automatic_audit_details_are_not_sent_to_the_client(self):
        self.databases["bans"]["fixture"] = {
            "mode": "full", "until": NOW + 3600, "amount": 1, "unit": "小时",
            "source": "违禁词自动检测", "reason": "严重违规；命中：内部审计词；消息片段：内部审计片段",
            "history": [{"administrator": "内部管理员信息"}],
        }
        status = self.status()
        self.assertEqual(status["reason"], "严重违规")
        for internal in ("内部审计词", "内部审计片段", "内部管理员信息", "history", "source"):
            self.assertNotIn(internal, str(status))

    def test_automatic_ban_first_rejection_and_later_status_are_identical(self):
        for level, mode in (("medium", "chat"), ("severe", "full"), ("repeated", "full")):
            with self.subTest(level=level, mode=mode):
                self.databases["bans"] = {}
                for name in ("light", "medium", "severe"):
                    self.rules[name]["words"] = []
                self.rules["light" if level == "repeated" else level]["words"] = ["测试命中词"]
                self.rules[level]["mode"] = mode
                self.rules[level]["message"] = "管理员填写的处罚提示"
                self.rules["repeated"]["threshold"] = 2
                message = {"msg": "测试命中词和仅限审计的消息片段"}
                if level == "repeated":
                    warning = self.server["moderate_chat_message"]("fixture", "room", "first", message)
                    self.assertEqual(warning["code"], "CONTENT_WARNING")
                response = self.server["moderate_chat_message"]("fixture", "room", "ban-message", message)
                status = self.status()
                self.assertEqual(response["account_ban"], status)
                self.assertEqual(response["msg"], status["message"])
                self.assertIn("管理员填写的处罚提示", response["msg"])
                self.assertIn("封禁原因：", response["msg"])
                self.assertNotIn("仅限审计的消息片段", str(response))
                self.assertNotIn("测试命中词", str(response))
                self.assertIn("仅限审计的消息片段", self.databases["bans"]["fixture"]["reason"])
                retry = self.server["moderate_chat_message"]("fixture", "room", "ban-message", message)
                self.assertEqual(retry, response)
                heartbeat = self.client.post("/api/heartbeat", json={"phone": "fixture"})
                self.assertEqual(heartbeat.json["account_ban"], status)

    def test_third_party_gets_status_and_time_without_private_reason(self):
        self.ban(mode="full", reason="仅向本人告知的原因", notice="仅向本人告知的处罚提示")
        public = self.server["public_account_ban"]("fixture")
        self.assertEqual(public["mode"], "full")
        self.assertEqual(public["until"], self.status()["until"])
        self.assertIn(public["until_text"], public["message"])
        self.assertNotIn("reason", public)
        self.assertNotIn("仅向本人告知", str(public))

    def test_retry_of_legacy_automatic_rejection_gets_current_reason(self):
        token = hashlib.sha256(b"room\nold-message").hexdigest()
        for mode in ("chat", "full"):
            with self.subTest(mode=mode):
                self.ban(mode=mode, reason="严重违规；命中：仅限审计", source="违禁词自动检测")
                self.databases["bans"]["fixture"]["moderation"] = {"rejections": {
                    token: {"status": "error", "code": "CONTENT_BANNED", "severity": "severe",
                            "rejected": True, "msg": "旧的无原因提示"}}}
                response = self.server["moderate_chat_message"]("fixture", "room", "old-message", {"msg": "old"})
                self.assertEqual(response["account_ban"], self.status())
                self.assertEqual(response["msg"], self.status()["message"])
                self.assertNotIn("仅限审计", str(response))

    def test_unbanned_expired_and_revoked_accounts_have_no_notice(self):
        self.assertIsNone(self.status())
        self.ban()
        self.server["release_account_ban"]("fixture")
        self.assertIsNone(self.status())
        self.ban()
        self.databases["bans"]["fixture"]["until"] = NOW
        self.assertIsNone(self.status())
        self.assertIsNone(self.server["public_account_ban"]("fixture"))


if __name__ == "__main__":
    unittest.main()
