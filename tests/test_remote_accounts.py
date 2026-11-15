# 测试阅读说明：本文件覆盖“独立管理员账号与权限”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Isolated admin accounts, sessions and privacy-preserving audit behavior."""
from pathlib import Path
from contextlib import closing
import json
import shutil
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from flask import Flask
from jimi_remote_accounts import AdminAccounts, AccountError, MAX_SESSIONS
from jimi_remote_admin import install_remote_admin, PREFIX


class AdminAccountTests(unittest.TestCase):
    def setUp(self):
        root = Path("D:/JIMI测试输出")
        root.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=root, prefix="remote-accounts-")
        self.addCleanup(self.temp.cleanup)
        self.store = AdminAccounts(self.temp.name)
        self.store.create("管理员甲", "fixture-secret-password")

    def login(self):
        return self.store.login("管理员甲", "fixture-secret-password")

    def test_passwords_and_sessions_are_not_stored_as_plaintext(self):
        result = self.login()
        content = self.store.path.read_bytes()
        self.assertNotIn(b"fixture-secret-password", content)
        self.assertNotIn(result["token"].encode(), content)
        self.assertNotIn("verifier", str(self.store.list_accounts()))
        self.assertNotIn("salt", str(self.store.list_accounts()))

    def test_salts_are_unique_and_account_names_are_case_insensitive(self):
        self.store.create("Alpha", "fixture-secret-password")
        with self.assertRaises(AccountError):
            self.store.create("alpha", "fixture-secret-password")
        self.assertEqual(self.store.login("ALPHA", "fixture-secret-password")["principal"]["username"], "Alpha")
        with closing(sqlite3.connect(self.store.path)) as db:
            rows = db.execute("SELECT salt,verifier FROM accounts").fetchall()
        self.assertNotEqual(rows[0], rows[1])

    def test_wrong_unknown_disabled_logins_are_generic_and_not_view_events(self):
        for name, password in (("管理员甲", "bad"), ("unknown", "fixture-secret-password")):
            with self.assertRaises(AccountError) as result:
                self.store.login(name, password)
            self.assertEqual(result.exception.status, 401)
        self.store.set_enabled("管理员甲", False)
        with self.assertRaises(AccountError) as result:
            self.login()
        self.assertEqual(result.exception.status, 401)
        self.assertEqual(self.store.audit_page()["items"], [])

    def test_reset_disable_delete_logout_and_restart_revoke_sessions(self):
        token = self.login()["token"]
        self.assertIsNotNone(self.store.authenticate(token))
        self.store.logout(token)
        self.assertIsNone(self.store.authenticate(token))
        token = self.login()["token"]
        self.store.set_enabled("管理员甲", False)
        self.assertIsNone(self.store.authenticate(token))
        self.store.set_enabled("管理员甲", True)
        token = self.login()["token"]
        self.store.reset_password("管理员甲", "updated-secret-password")
        self.assertIsNone(self.store.authenticate(token))
        token = self.store.login("管理员甲", "updated-secret-password")["token"]
        restarted = AdminAccounts(self.temp.name)
        self.assertIsNone(restarted.authenticate(token))
        self.store.delete("管理员甲")
        self.assertIsNone(self.store.authenticate(token))

    def test_expired_sessions_and_repeated_guesses_are_rejected(self):
        token = self.login()["token"]
        with patch("jimi_remote_accounts.time.time", return_value=time.time() + 9 * 3600):
            self.assertIsNone(self.store.authenticate(token))
        for _ in range(5):
            with self.assertRaises(AccountError):
                self.store.login("nobody", "wrong-password")
        with self.assertRaises(AccountError) as result:
            self.store.login("nobody", "wrong-password")
        self.assertEqual(result.exception.status, 429)

    def test_star_username_cannot_reset_global_login_throttle(self):
        self.store.create("*", "fixture-star-password")
        self.store._rates[("global",)] = (time.time(), 29)
        self.store.login("*", "fixture-star-password")
        self.assertEqual(self.store._rates[("global",)][1], 30)
        self.assertNotIn(("user", "*"), self.store._rates)
        with self.assertRaises(AccountError) as result:
            self.store.login("*", "fixture-star-password")
        self.assertEqual(result.exception.status, 429)

    def test_each_session_has_one_login_and_operations_are_deduplicated(self):
        result = self.login()
        principal = self.store.authenticate(result["token"])
        for _ in range(10):
            self.store.authenticate(result["token"])
            self.store.audit_page()
        self.assertEqual(len(self.store.audit_page()["items"]), 1)
        self.assertEqual(self.store.audit_page()["items"][0]["message"], "管理员甲 登录了远程管理")
        for _ in range(2):
            self.store.audit_operation(principal, "user.password", "user-123", True, "a" * 32)
        events = self.store.audit_page()["items"]
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["action"], "user.password")
        self.assertEqual(events[0]["target"], "user-123")
        self.assertNotIn("fixture-secret-password", json.dumps(events))
        self.login()
        self.assertEqual([item["kind"] for item in self.store.audit_page()["items"]],
                         ["login", "operation", "login"])

    def test_audit_keyset_pages_remain_stable_when_new_events_arrive(self):
        principal = self.store.authenticate(self.login()["token"])
        for i in range(25):
            self.store.audit_operation(principal, "user.rename", str(i), True, f"{i:032x}")
        first = self.store.audit_page()
        self.store.audit_operation(principal, "user.rename", "new", True, "f" * 32)
        second = self.store.audit_page(first["next_cursor"])
        third = self.store.audit_page(second["next_cursor"])
        self.assertEqual([len(p["items"]) for p in (first, second, third)], [10, 10, 6])
        ids = [item["id"] for p in (first, second, third) for item in p["items"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_audit_retention_is_bounded_and_survives_portable_copy(self):
        principal = self.store.authenticate(self.login()["token"])
        with patch("jimi_remote_accounts.MAX_AUDIT", 12):
            for i in range(20):
                self.store.audit_operation(principal, "user.rename", str(i), False, f"{i:032x}")
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit").fetchone()[0], 12)
        destination = Path(self.temp.name) / "copied"
        destination.mkdir()
        shutil.copy2(self.store.path, destination / self.store.path.name)
        copied = AdminAccounts(destination)
        self.assertEqual(copied.login("管理员甲", "fixture-secret-password")["principal"]["username"], "管理员甲")

    def test_api_requires_secure_channel_and_no_remote_registration(self):
        app = Flask("account-api")
        service = install_remote_admin(app, {"BASE_DIR": self.temp.name})
        service.set_enabled(True)
        client = app.test_client()
        payload = {"username": "管理员甲", "password": "fixture-secret-password"}
        raw = client.post(PREFIX + "/auth/login", json=payload)
        self.assertEqual(raw.status_code, 403)
        client.environ_base["jimi.secure_channel"] = True
        self.assertEqual(client.post(PREFIX + "/auth/login", json=payload).status_code, 401)
        headers = {"Authorization": "Bearer " + service.accounts.login(payload["username"], payload["password"])["token"]}
        for path in ("auth/register", "auth/create", "accounts", "accounts/create"):
            self.assertEqual(client.post(PREFIX + "/" + path, json=payload, headers=headers).status_code, 404)
        for _ in range(4):
            self.assertEqual(client.get(PREFIX + "/audit", headers=headers).status_code, 200)
        self.assertEqual(len(service.accounts.audit_page()["items"]), 1)
        self.assertEqual(client.post(PREFIX + "/auth/logout", json={}, headers=headers).status_code, 200)
        self.assertEqual(client.get(PREFIX + "/audit", headers=headers).status_code, 401)

    def test_corrupt_admin_data_fails_closed_without_affecting_server_start(self):
        self.store.path.write_bytes(b"not a database")
        app = Flask("corrupt-admin")
        service = install_remote_admin(app, {"BASE_DIR": self.temp.name})
        self.assertFalse(service.enabled)
        self.assertIsNone(service.accounts)
        self.assertEqual(self.store.path.read_bytes(), b"not a database")


if __name__ == "__main__":
    unittest.main()
