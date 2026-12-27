# 测试阅读说明：本文件覆盖“一次性六位码、电脑确认和单设备绑定”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Legacy pairing is no longer a network authentication bypass."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask
from jimi_remote_admin import install_remote_admin, PREFIX, RemoteAdminService, local_connection_addresses


class RemotePairingMigrationTests(unittest.TestCase):
    def setUp(self):
        root = Path("D:/JIMI测试输出")
        root.mkdir(parents=True, exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(dir=root, prefix="remote-pairing-migration-")
        self.addCleanup(self.folder.cleanup)
        self.backend = {"BASE_DIR": self.folder.name}
        self.app = Flask("pairing-migration")
        self.service = install_remote_admin(self.app, self.backend)
        self.service.set_enabled(True)
        self.client = self.app.test_client()

    def test_public_and_inner_pairing_no_longer_bypass_named_login(self):
        for route in ("request", "status", "approve", "generate", "devices"):
            for marker in (False, True):
                response = self.client.post(PREFIX + "/pairing/" + route, json={},
                                            environ_overrides={"jimi.secure_channel": marker})
                self.assertIn(response.status_code, (401, 403))

    def test_old_root_key_cannot_authorize_management(self):
        response = self.client.get(PREFIX + "/status", environ_overrides={"jimi.secure_channel": True},
                                   headers={"Authorization": "Bearer " + self.service.local_key()})
        self.assertEqual(response.status_code, 401)

    def test_old_paired_device_key_cannot_authorize_management(self):
        code = self.service.create_pairing_code()["code"]
        ticket = self.service.request_pairing({"code": code, "device_name": "旧手机"})["pairing"]
        self.service.approve_pairing(ticket["id"])
        token = self.service.pairing_status(ticket)["pairing"]["token"]
        response = self.client.get(PREFIX + "/status", environ_overrides={"jimi.secure_channel": True},
                                   headers={"Authorization": "Bearer " + token})
        self.assertEqual(response.status_code, 401)

    def test_existing_settings_are_preserved_and_address_stays_editable(self):
        key = self.service.local_key()
        self.service.set_public_url("http://server.example.invalid:5000")
        fresh = RemoteAdminService(self.backend)
        self.assertEqual(fresh.local_key(), key)
        self.assertEqual(fresh.public_url, "http://server.example.invalid:5000")
        self.assertTrue(fresh.enabled)

    def test_corrupt_settings_are_preserved_and_fail_closed(self):
        original = b"broken-config"
        self.service.config_path.write_bytes(original)
        fresh = RemoteAdminService(self.backend)
        self.assertFalse(fresh.enabled)
        self.assertEqual(self.service.config_path.read_bytes(), original)

    def test_invalid_public_address_rejected_and_private_candidates_not_claimed_public(self):
        for value in ("http://0.0.0.0:5000", "http://user:secret@example.test", "file:///abc", "https://x.test?key=bad"):
            with self.assertRaises(ValueError):
                self.service.set_public_url(value)
        with patch("jimi_remote_admin.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("192.168.1.2", 0))]):
            self.assertEqual(local_connection_addresses(), ["http://192.168.1.2:5000"])
