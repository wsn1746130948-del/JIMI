# 测试阅读说明：本文件覆盖“服务端普通账号入口及访问边界”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Account gates exercised with real Flask routes and memory-only fixtures.

Never import the server GUI, read account files, open a socket or sign a release.
"""

import ast
import copy
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from flask import Flask, Response, jsonify, redirect, request

from jimi_update_server import install_update_routes


REPOSITORY = Path(__file__).resolve().parents[1]
NOW = 1_800_000_000.0
PUBLIC_PATHS = (
    "/api/ping",
    "/api/mobile/capabilities",
    "/api/check_update?channel=mobile&current_version=old",
    "/api/download_update?channel=mobile",
    "/api/mobile_update/manifest",
    "/api/mobile_update/artifact/fixture-release/JIMI.apk",
)


def isolated_server():
    app = Flask("isolated-account-access")
    app.testing = True
    databases = {
        "users": {"accepted": "fixture-password", "pending": "fixture-password"},
        "profiles": {"accepted": "已同意用户", "pending": "待同意用户"},
        "avatars": {},
        "uids": {"accounts": {"accepted": "00001", "pending": "00002"}},
        "bans": {},
        "policies": {
            "draft": {"agreement": "fixture agreement", "privacy": "fixture privacy"},
            "published": {"version": "policy-v2", "agreement": "fixture agreement",
                          "privacy": "fixture privacy"},
            "acceptances": {"accepted": {"version": "policy-v2"}},
        },
    }
    release = {"enabled": True, "release_id": "fixture-release", "version": "new",
               "display_version": "new", "filename": "JIMI.apk",
               "hybrid_release_id": "fixture-release"}
    payload = b"memory-only APK fixture"

    def send_fixture(path, **_options):
        if path != "fixture://JIMI.apk":
            raise AssertionError("Unexpected attempt to read an update file")
        return Response(payload, mimetype="application/vnd.android.package-archive")

    publisher = SimpleNamespace(
        latest_manifest=Mock(return_value={"fixture_manifest": True}),
        artifact_path=Mock(return_value="fixture://JIMI.apk"),
    )
    # install_update_routes captures this function in its actual route closures.
    # The fixture has no APK, private key, disk access or network transport.
    with patch("flask.send_file", side_effect=send_fixture):
        install_update_routes(app, publisher)

    names = {
        "active_account_ban", "account_ban_reason", "account_ban_details",
        "account_ban_status", "policy_status", "enforce_account_ban",
        "enforce_policy_acceptance", "user_summary", "login", "heartbeat", "ping",
        "mobile_capabilities", "get_policies", "accept_policies",
        "normalize_update_channel", "check_update", "download_update",
    }
    constants = {"BAN_ACTOR_FIELDS", "PUBLIC_BOOTSTRAP_ENDPOINTS"}
    tree = ast.parse((REPOSITORY / "123.py").read_text(encoding="utf-8-sig"))
    selected = [node for node in tree.body if
                isinstance(node, ast.FunctionDef) and node.name in names or
                isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id in constants
                    for target in node.targets)]
    assert {node.name for node in selected if isinstance(node, ast.FunctionDef)} == names

    def save(name, value):
        databases[name] = copy.deepcopy(value)

    env = {
        "app": app, "request": request, "jsonify": jsonify, "redirect": redirect,
        "os": os, "send_file": send_fixture,
        "send_from_directory": Mock(side_effect=AssertionError("Unexpected disk access")),
        "DB_LOCK": threading.RLock(), "USER_DB": "users", "PROFILE_DB": "profiles",
        "AVATAR_DB": "avatars", "UID_DB": "uids", "POLICY_DB": "policies",
        "load_db": lambda name: copy.deepcopy(databases[name]), "save_db": save,
        "load_account_bans": lambda: copy.deepcopy(databases["bans"]),
        "load_policy_store": lambda: copy.deepcopy(databases["policies"]),
        "time": SimpleNamespace(time=lambda: NOW, localtime=time.localtime, strftime=time.strftime),
        "mark_active": Mock(), "ONLINE_TIMEOUT": 45, "AI_MODEL": "fixture-model",
        "UPDATE_CHANNELS": ("desktop", "mobile", "server"),
        "UPDATE_CHANNEL_ALIASES": {"mobile": "mobile", "android": "mobile"},
        "get_update_entry": lambda _channel: copy.deepcopy(release),
        "mobile_update_publisher": publisher, "UPDATE_DIR": "fixture://updates",
        "PUBLIC_BOOTSTRAP_ENDPOINTS": frozenset(),
    }
    exec(compile(ast.Module(body=selected, type_ignores=[]), "isolated-account-server", "exec"), env)

    @app.post("/api/get_friends", endpoint="get_friends")
    def get_friends_fixture():
        return jsonify(status="success", friends=[])

    @app.post("/api/send_msg", endpoint="send_msg")
    def send_fixture_message():
        return jsonify(status="success")

    return env, databases, app.test_client(), payload


class AccountAccessServerTests(unittest.TestCase):
    def setUp(self):
        self.server, self.databases, self.client, self.payload = isolated_server()

    def headers(self, account="pending"):
        return {"X-Jimi-Account": account}

    def ban(self, account="pending", mode="full"):
        self.databases["bans"][account] = {
            "mode": mode, "until": NOW + 3600, "reason": "fixture restriction",
        }

    def assert_public_access(self, account):
        for path in PUBLIC_PATHS:
            with self.subTest(account=account, path=path):
                response = self.client.get(path, headers=self.headers(account))
                try:
                    self.assertEqual(response.status_code, 200)
                    if "/artifact/" in path or path.startswith("/api/download_update"):
                        self.assertEqual(response.get_data(), self.payload)
                finally:
                    response.close()

    def test_pending_agreement_cannot_block_health_or_update_routes(self):
        before = copy.deepcopy(self.databases["policies"])
        self.assert_public_access("pending")
        self.assertEqual(self.databases["policies"], before)

    def test_chat_ban_does_not_block_bootstrap_or_updates(self):
        self.ban(mode="chat")
        self.assert_public_access("pending")

    def test_full_ban_does_not_block_bootstrap_or_updates(self):
        self.ban()
        self.assert_public_access("pending")

    def test_prelogin_and_unknown_account_can_read_public_updates(self):
        for account in ("", "not-a-registered-account"):
            with self.subTest(account=account):
                self.assert_public_access(account)

    def test_accepted_account_preserves_existing_public_and_business_access(self):
        self.assert_public_access("accepted")
        response = self.client.post("/api/get_friends", json={"phone": "accepted"},
                                    headers=self.headers("accepted"))
        self.assertEqual(response.status_code, 200)

    def test_successful_login_reports_gate_instead_of_rejecting_credentials(self):
        for mode in (None, "chat", "full"):
            for account in ("accepted", "pending"):
                with self.subTest(mode=mode, account=account):
                    self.databases["bans"].clear()
                    if mode:
                        self.ban(account, mode)
                    response = self.client.post("/api/login", headers=self.headers(account),
                                                json={"phone": account, "password": "fixture-password"})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json["status"], "success")
                    self.assertEqual(response.json["policy_required"], account == "pending")
                    self.assertEqual((response.json["account_ban"] or {}).get("mode"), mode)

    def test_banned_and_pending_accounts_can_still_receive_status_and_read_policies(self):
        self.ban()
        pulse = self.client.post("/api/heartbeat", json={"phone": "pending"},
                                 headers=self.headers())
        policy = self.client.get("/api/policies", headers=self.headers())
        self.assertEqual(pulse.status_code, 200)
        self.assertTrue(pulse.json["policy_required"])
        self.assertEqual(pulse.json["account_ban"]["mode"], "full")
        self.assertEqual(policy.status_code, 200)
        self.assertEqual(policy.json["published"]["version"], "policy-v2")

    def test_public_update_access_never_accepts_policy_or_unlocks_business(self):
        self.assert_public_access("pending")
        denied = self.client.post("/api/get_friends", json={"phone": "pending"},
                                  headers=self.headers())
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json["code"], "POLICY_REQUIRED")
        self.assertNotIn("pending", self.databases["policies"]["acceptances"])
        accepted = self.client.post("/api/policies/accept", headers=self.headers(),
                                    json={"phone": "pending", "version": "policy-v2", "agreed": True})
        self.assertEqual(accepted.status_code, 200)
        opened = self.client.post("/api/get_friends", json={"phone": "pending"},
                                  headers=self.headers())
        self.assertEqual(opened.status_code, 200)

    def test_public_access_does_not_remove_full_or_chat_restrictions(self):
        for mode in ("chat", "full"):
            with self.subTest(mode=mode):
                self.ban("accepted", mode)
                self.assert_public_access("accepted")
                send = self.client.post("/api/send_msg", json={"sender": "accepted"},
                                        headers=self.headers("accepted"))
                self.assertEqual(send.status_code, 403)
                self.assertEqual(send.json["code"],
                                 "ACCOUNT_FULL_BANNED" if mode == "full" else "ACCOUNT_BANNED")
                read = self.client.post("/api/get_friends", json={"phone": "accepted"},
                                        headers=self.headers("accepted"))
                self.assertEqual(read.status_code, 403 if mode == "full" else 200)

    def test_public_updates_do_not_depend_on_account_database_availability(self):
        self.server["account_ban_status"] = Mock(side_effect=ValueError("fixture unavailable"))
        self.server["policy_status"] = Mock(side_effect=ValueError("fixture unavailable"))
        self.assert_public_access("pending")
        self.server["account_ban_status"].assert_not_called()
        self.server["policy_status"].assert_not_called()

    def test_remote_admin_session_does_not_unlock_banned_app_accounts(self):
        from jimi_remote_admin import install_remote_admin

        with tempfile.TemporaryDirectory(prefix=".remote-gates-", dir=REPOSITORY) as directory:
            backend = dict(self.server, BASE_DIR=directory)
            # The production reader accepts a default for optional data stores.
            backend["load_db"] = lambda name, default=None: copy.deepcopy(
                self.databases.get(name, {} if default is None else default))
            service = install_remote_admin(self.client.application, backend)
            service.set_enabled(True)
            self.ban(mode="full")
            original = copy.deepcopy(self.databases)
            service.accounts.create("fixture-admin", "fixture-admin-password")
            token = service.accounts.login("fixture-admin", "fixture-admin-password")["token"]
            headers = {**self.headers(), "Authorization": "Bearer " + token}
            secure = {"jimi.secure_channel": True}
            self.assertEqual(self.client.get("/api/admin/v1/status", headers=headers, environ_overrides=secure).status_code, 200)
            # The account header is neither admin authorization nor an admin restriction.
            denied = self.client.get("/api/admin/v1/status", headers=self.headers(), environ_overrides=secure)
            self.assertEqual(denied.status_code, 401)
            self.assertIn("no-store", denied.headers["Cache-Control"])
            regular = self.client.post("/api/get_friends", json={"phone": "pending"},
                                       headers=self.headers())
            self.assertEqual(regular.status_code, 403)
            self.assertEqual(regular.json["code"], "ACCOUNT_FULL_BANNED")
            self.assertEqual(self.databases, original)
            self.server["mark_active"].assert_not_called()


if __name__ == "__main__":
    unittest.main()
