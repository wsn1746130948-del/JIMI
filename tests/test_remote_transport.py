"""Real OpenSSL TLS over a local Flask transport, with no production requests."""
import base64
import copy
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from flask import Flask
from jimi_remote_admin import install_remote_admin
import jimi_remote_transport as wire


class RemoteTransportTests(unittest.TestCase):
    def setUp(self):
        root = Path("D:/JIMI测试输出")
        root.mkdir(parents=True, exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="remote-tls-", dir=root)
        self.addCleanup(self.folder.cleanup)
        self.backend = {"BASE_DIR": self.folder.name, "DB_LOCK": threading.RLock(),
                        "USER_DB": "users", "PROFILE_DB": "profiles", "UID_DB": "uids",
                        "online_users_map": {}, "ONLINE_TIMEOUT": 45}
        fixtures = {"users": {"a": "ordinary-private-password"}, "profiles": {"a": "甲"},
                    "uids": {"accounts": {"a": "00001"}}}
        self.backend["load_db"] = lambda name, default=None: copy.deepcopy(fixtures.get(name, default or {}))
        self.app = Flask(__name__)
        self.service = install_remote_admin(self.app, self.backend)
        self.service.set_enabled(True)
        self.service.accounts.create("远程管理员", "private-admin-password")
        self.http = self.app.test_client()
        self.outer = []

        def route(url, endpoint, value=None, timeout=15):
            self.outer.append(json.dumps(value, ensure_ascii=False) if value else "")
            path = "/api/admin/v1/secure/" + endpoint
            response = self.http.get(path) if value is None else self.http.post(path, json=value)
            self.outer.append(response.get_data(as_text=True))
            if response.status_code != 200:
                raise wire.TransportError("test channel error", status_code=response.status_code)
            return response.json

        self.patch = patch.object(wire, "_http", side_effect=route)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.identity = wire.SecureAdminTransport.fetch_identity("http://fixture")
        self.client = wire.SecureAdminTransport("http://fixture", self.identity["certificate"])
        self.addCleanup(self.client.close)

    def login(self):
        result = self.client.request("POST", "auth/login", values={"username": "远程管理员",
                                                                  "password": "private-admin-password"})
        self.client.token = result["token"]
        return result

    def test_http_carries_neither_password_token_nor_chat_data(self):
        result = self.login()
        self.assertEqual(result["principal"]["username"], "远程管理员")
        response = self.client.request("GET", "users")
        self.assertEqual(response["items"][0]["nickname"], "甲")
        raw = "".join(self.outer)
        for private in ("private-admin-password", "远程管理员", result["token"], "ordinary-private-password"):
            self.assertNotIn(private, raw)
        self.assertNotIn("ordinary-private-password", json.dumps(response))
        self.assertGreaterEqual(len(self.outer), 8)

    def test_view_log_once_not_every_read_and_logout_revokes(self):
        result = self.login()
        for _ in range(3):
            self.client.request("GET", "users")
        entries = self.client.request("GET", "audit")["items"]
        views = [entry for entry in entries if "查看了服务器" in entry.get("message", "")]
        self.assertEqual(len(views), 1)
        self.client.request("POST", "auth/logout", values={})
        self.assertIsNone(self.service.accounts.authenticate(result["token"]))
        self.assertEqual(len(self.service.secure_transport._channels), 0)

    def test_plain_login_bearer_and_forged_marker_headers_are_denied(self):
        result = self.login()
        plain = self.http.post("/api/admin/v1/auth/login", json={"username": "远程管理员",
                              "password": "private-admin-password"})
        self.assertIn(plain.status_code, (401, 403, 426))
        denied = self.http.get("/api/admin/v1/users", headers={"Authorization": "Bearer " + result["token"],
                               "jimi.secure_channel": "True", "X-Jimi-Secure-Channel": "True"})
        self.assertIn(denied.status_code, (401, 403, 426))

    def test_wrong_pinned_certificate_fails_before_password_dispatch(self):
        with tempfile.TemporaryDirectory(prefix="wrong-cert-", dir="D:/JIMI测试输出") as other:
            certificate, _ = wire._server_certificate(other)
        bad = wire.SecureAdminTransport("http://fixture", certificate)
        with self.assertRaises(wire.TransportError):
            bad.request("POST", "auth/login", values={"username": "远程管理员", "password": "private-admin-password"})
        self.assertEqual(self.service.accounts.audit_page()["items"], [])

    def test_tampered_and_replayed_tls_records_never_execute_again(self):
        self.login()
        self.client.request("GET", "users")
        packet = next(json.loads(raw) for raw in reversed(self.outer) if raw and '"records"' in raw
                      and '"status"' not in raw)
        replay = self.http.post("/api/admin/v1/secure/exchange", json=packet)
        self.assertEqual(replay.status_code, 400)
        self.assertEqual(self.service.secure_transport._channels, {})
        broken = dict(packet, records=base64.b64encode(b"not TLS records").decode())
        self.assertIn(self.http.post("/api/admin/v1/secure/exchange", json=broken).status_code, (400, 410))

    def test_four_megabyte_upload_is_encrypted_and_bounded(self):
        self.login()
        size = 4 * 1024 * 1024
        result = self.client.request("POST", "uploads/begin", values={"filename": "fixture.apk", "size": size})
        identifier = result["upload"]["id"]
        response = self.client.request("PUT", f"uploads/{identifier}/chunks", params={"offset": 0}, binary=b"x" * size)
        self.assertEqual(response["upload"]["offset"], size)
        self.client.request("POST", f"uploads/{identifier}/cancel", values={})
        self.assertLess(max(map(len, self.outer)), wire.MAX_WIRE)

    def test_identity_survives_directory_copy_and_corruption_fails_closed(self):
        import shutil
        with tempfile.TemporaryDirectory(prefix="migrated-cert-", dir="D:/JIMI测试输出") as other:
            shutil.copy2(Path(self.folder.name) / "remote-admin-tls.pem", other)
            certificate, _ = wire._server_certificate(other)
            self.assertEqual(wire.certificate_fingerprint(certificate), self.identity["fingerprint"])
            target = Path(other) / "remote-admin-tls.pem"
            target.write_text("corrupted fixture", encoding="ascii")
            with self.assertRaises(ValueError):
                wire._server_certificate(other)
            self.assertEqual(target.read_text(), "corrupted fixture")

    def test_unauthenticated_tls_cannot_renew_or_reserve_all_channels(self):
        self.client._connect()
        identifier = self.client._channel
        channel = self.service.secure_transport._channels[identifier]
        self.assertTrue(channel["tls"].ready)
        self.assertFalse(channel["authenticated"])
        channel["created"] -= 31
        channel["at"] = wire.time.monotonic()
        with self.assertRaises(wire.TransportError):
            self.client._exchange()
        self.assertNotIn(identifier, self.service.secure_transport._channels)
        self.client.close()
        self.client = wire.SecureAdminTransport("http://fixture", self.identity["certificate"])
        with patch.object(wire, "CHANNEL_LIMIT", 1):
            self.client._connect()
            anonymous_id = self.client._channel
            another = wire.SecureAdminTransport("http://fixture", self.identity["certificate"])
            another._connect()
            self.assertNotIn(anonymous_id, self.service.secure_transport._channels)
            self.client = another
            self.login()
            self.assertTrue(next(iter(self.service.secure_transport._channels.values()))["authenticated"])
            denied = wire.SecureAdminTransport("http://fixture", self.identity["certificate"])
            with self.assertRaises(wire.TransportError):
                denied._connect()

    def test_encoded_paths_cannot_reenter_outer_channel_routes(self):
        for path in ("%73ecure/exchange", "secure%2fexchange", "%2fsecure/exchange", "status%0a"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.service.secure_transport._dispatch({"method": "POST", "path": path}, "fixture", "fixture")


if __name__ == "__main__":
    unittest.main()
