# 测试阅读说明：本文件覆盖“远程管理加密通道与帧验证”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Real OpenSSL TLS over a local Flask transport, with no production requests."""
import base64
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import uuid
import zipfile
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import rsa, ec
from flask import Flask
from jimi_remote_admin import install_remote_admin
from jimi_update_server import HybridPublisher
import jimi_remote_transport as wire


class RemoteTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        root = Path("D:/JIMI测试输出")
        root.mkdir(parents=True, exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="remote-tls-", dir=root)
        self.addCleanup(self.folder.cleanup)
        folder = Path(self.folder.name)
        private_path = folder / "fixture-private.pem"
        private_path.write_bytes(self.signing_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        public = self.signing_key.public_key().public_numbers()
        self.public_key = {"n": format(public.n, "x"), "e": public.e}
        self.trust_path = folder / "jimi_update_trust.json"
        self.trust_path.write_text(json.dumps(self.public_key), encoding="utf-8")
        self.enterContext(patch.object(wire, "PUBLIC_TRUST_FILE", self.trust_path))
        self.publisher = HybridPublisher(folder / "updates", private_key_path=private_path, public_key=self.public_key)
        self.backend = {"BASE_DIR": self.folder.name, "DB_LOCK": threading.RLock(),
                        "USER_DB": "users", "PROFILE_DB": "profiles", "UID_DB": "uids",
                        "mobile_update_publisher": self.publisher, "online_users_map": {}, "ONLINE_TIMEOUT": 45}
        fixtures = {"users": {"a": "ordinary-private-password"}, "profiles": {"a": "甲"},
                    "uids": {"accounts": {"a": "00001"}}}
        self.backend["load_db"] = lambda name, default=None: copy.deepcopy(fixtures.get(name, default or {}))
        self.app = Flask(__name__)
        self.service = install_remote_admin(self.app, self.backend)
        self.service.set_enabled(True)
        self.service.accounts.create("远程管理员", "private-admin-password")
        self.device_key = ec.generate_private_key(ec.SECP256R1())
        self.device_public = base64.b64encode(self.device_key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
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

    def login(self, client=None):
        client = client or self.client
        if not self.service.accounts.list_accounts()[0]["paired"]:
            with self.assertRaises(wire.TransportError) as unbound:
                client.request("POST", "auth/device/challenge", values={"public_key": self.device_public})
            self.assertEqual(unbound.exception.status_code, 403)
            code = self.service.accounts.issue_device_code("远程管理员")["code"]
            claim = client.request("POST", "auth/device/claim", values={"code": code, "public_key": self.device_public, "device_name": "测试手机"})
            pending = self.service.accounts.pending_devices()[0]
            self.assertEqual(claim["comparison_code"], pending["comparison_code"])
            self.service.accounts.approve_device(claim["request_id"])
            state = client.request("POST", "auth/device/status", values={"request_id": claim["request_id"], "poll_token": claim["poll_token"]})
            self.assertEqual(state["state"], "approved")
        challenge = client.request("POST", "auth/device/challenge", values={"public_key": self.device_public})["challenge"]
        proof = self.device_key.sign(b"JIMI-REMOTE-DEVICE-LOGIN-V1\n" + challenge.encode("ascii"), ec.ECDSA(hashes.SHA256()))
        result = client.request("POST", "auth/device/login", values={"public_key": self.device_public, "challenge": challenge,
                                "signature": base64.b64encode(proof).decode()})
        client.token = result["token"]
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

    def test_encrypted_function_publish_uses_bounded_chunks_and_audited_jobs(self):
        from PIL import Image
        from jimi_functions_server import FunctionPublisher, create_example_package
        from jimi_remote_control import AdminClient, RemoteError
        from jimi_update_protocol import verify_envelope
        library = FunctionPublisher(Path(self.folder.name) / "functions", self.publisher)
        self.backend["function_publisher"] = library
        self.login()
        admin = AdminClient("http://fixture", self.client.token, transport=self.client)
        archive = Path(self.folder.name) / "function.zip"
        create_example_package(archive)
        with zipfile.ZipFile(archive, "a", zipfile.ZIP_STORED) as bundle:
            bundle.writestr("payload.png", os.urandom(4 * 1024 * 1024 + 100))
        progress = []
        upload = admin.upload_file(str(archive), purpose="function", progress=lambda n, total: progress.append((n, total)))
        self.assertEqual(len(progress), 2)
        self.assertEqual(progress[-1][0], archive.stat().st_size)
        cover = Path(self.folder.name) / "private-cover.png"
        Image.new("RGB", (96, 96), (30, 100, 200)).save(cover)
        cover_upload = admin.upload_file(str(cover), purpose="function_cover")
        forms = admin.get("manage/functions")
        form = forms["forms"][0]
        self.assertEqual(form["id"], "function.publish")
        self.assertEqual([field["name"] for field in form["fields"]], ["upload_id", "cover_upload_id"])
        self.assertTrue(all(field["required"] for field in form["fields"]))
        result = admin.post("actions/function.publish", {"request_id": uuid.uuid4().hex, "target_id": "",
            "revision": forms["revision"], "confirmed": True,
            "values": {"upload_id": upload, "cover_upload_id": cover_upload}})
        for _ in range(200):
            job = admin.get("manage/jobs/" + result["job"]["id"])["job"]
            if job["state"] != "running":
                break
            time.sleep(.005)
        self.assertEqual(job["state"], "done", job)
        payload = verify_envelope(library.catalog(), self.public_key)
        self.assertEqual(payload["items"][0]["id"], "counter")
        self.assertTrue(payload["items"][0]["icon"].endswith(".png"))
        with zipfile.ZipFile(library.artifact(payload["items"][0]["sha256"])) as bundle:
            self.assertTrue(bundle.read(payload["items"][0]["icon"]).startswith(b"\x89PNG"))
        self.assertFalse(list((Path(self.folder.name) / "updates/remote-upload").iterdir()))
        self.assertEqual(admin.get("sections/functions")["items"][0]["name"], "计数器")
        entries = admin.get("audit")["items"]
        self.assertTrue(any(entry.get("action") == "function.publish" and entry.get("success") for entry in entries))
        self.assertNotIn('"filename": "function.zip"', "".join(self.outer))
        self.assertNotIn("private-cover.png", "".join(self.outer))
        with self.assertRaises(RemoteError):
            admin.post("uploads/begin", {"filename": "too-big.zip", "size": 16 * 1024 * 1024 + 1, "purpose": "function"})
        forms = admin.get("manage/functions", target_id="counter")
        result = admin.post("actions/function.unpublish", {"request_id": uuid.uuid4().hex, "target_id": "counter",
            "revision": forms["revision"], "confirmed": True, "values": {}})
        for _ in range(200):
            job = admin.get("manage/jobs/" + result["job"]["id"])["job"]
            if job["state"] != "running":
                break
            time.sleep(.005)
        self.assertEqual(job["state"], "done", job)
        self.assertEqual(library.catalog()["payload"]["items"], [])

    def test_function_staging_belongs_to_one_admin_session_and_retransmits_exact_bytes(self):
        self.login()
        begun = self.client.request("POST", "uploads/begin", values={"filename": "fixture.zip", "size": 10,
                                                                    "purpose": "function"})["upload"]["id"]
        cover = self.client.request("POST", "uploads/begin", values={"filename": "fixture.png", "size": 10,
                                                                    "purpose": "function_cover"})["upload"]["id"]
        self.client.request("PUT", f"uploads/{begun}/chunks", params={"offset": 0}, binary=b"12345")
        repeated = self.client.request("PUT", f"uploads/{begun}/chunks", params={"offset": 0}, binary=b"12345")
        self.assertEqual(repeated["upload"]["offset"], 5)
        with self.assertRaises(wire.TransportError):
            self.client.request("PUT", f"uploads/{begun}/chunks", params={"offset": 0}, binary=b"xxxxx")
        other = wire.SecureAdminTransport("http://fixture", self.identity["certificate"])
        self.addCleanup(other.close)
        self.login(other)
        with self.assertRaises(wire.TransportError) as denied:
            other.request("GET", f"uploads/{begun}")
        self.assertEqual(denied.exception.status_code, 404)
        with self.assertRaises(wire.TransportError) as denied:
            other.request("GET", f"uploads/{cover}")
        self.assertEqual(denied.exception.status_code, 404)
        self.client.request("POST", f"uploads/{begun}/cancel", values={})
        self.client.request("POST", f"uploads/{cover}/cancel", values={})

    def test_function_cover_rejects_missing_invalid_incomplete_and_wrong_purpose(self):
        from jimi_functions_server import FunctionPublisher, create_example_package
        from jimi_remote_control import AdminClient, RemoteError
        library = FunctionPublisher(Path(self.folder.name) / "functions", self.publisher)
        self.backend["function_publisher"] = library
        self.login()
        admin = AdminClient("http://fixture", self.client.token, transport=self.client)
        archive = Path(self.folder.name) / "function.zip"
        create_example_package(archive)
        upload = admin.upload_file(str(archive), purpose="function")
        revision = admin.get("manage/functions")["revision"]
        for filename, size in [("bad.zip", 10), ("huge.png", 8 * 1024 * 1024 + 1)]:
            with self.assertRaises(RemoteError):
                admin.post("uploads/begin", {"filename": filename, "size": size, "purpose": "function_cover"})
        unfinished = admin.post("uploads/begin", {"filename": "test.png", "size": 10,
                                                "purpose": "function_cover"})["upload"]["id"]
        for extra in ({}, {"cover_upload_id": upload}, {"cover_upload_id": unfinished}):
            with self.assertRaises(RemoteError):
                admin.post("actions/function.publish", {"request_id": uuid.uuid4().hex, "target_id": "",
                    "revision": revision, "confirmed": True, "values": {"upload_id": upload, **extra}})
        self.assertEqual(library.catalog()["payload"]["items"], [])
        admin.post(f"uploads/{upload}/cancel", {})
        admin.post(f"uploads/{unfinished}/cancel", {})

    def test_failed_function_publication_locks_and_cleans_both_uploads(self):
        from jimi_functions_server import FunctionPublisher, create_example_package
        from jimi_remote_control import AdminClient, RemoteError
        library = FunctionPublisher(Path(self.folder.name) / "functions", self.publisher)
        self.backend["function_publisher"] = library
        self.login()
        admin = AdminClient("http://fixture", self.client.token, transport=self.client)
        archive = Path(self.folder.name) / "function.zip"
        create_example_package(archive)
        cover = Path(self.folder.name) / "broken.png"
        cover.write_bytes(b"not an image")
        upload = admin.upload_file(str(archive), purpose="function")
        cover_upload = admin.upload_file(str(cover), purpose="function_cover")
        revision = admin.get("manage/functions")["revision"]
        started, release = threading.Event(), threading.Event()
        original = library.publish
        def slow_publish(*args):
            started.set()
            release.wait(5)
            return original(*args)
        with patch.object(library, "publish", side_effect=slow_publish):
            result = admin.post("actions/function.publish", {"request_id": uuid.uuid4().hex, "target_id": "",
                "revision": revision, "confirmed": True,
                "values": {"upload_id": upload, "cover_upload_id": cover_upload}})
            try:
                self.assertTrue(started.wait(3))
                for identifier in (upload, cover_upload):
                    with self.assertRaises(RemoteError) as denied:
                        admin.post(f"uploads/{identifier}/cancel", {})
                    self.assertEqual(denied.exception.status_code, 409)
            finally:
                release.set()
            for _ in range(200):
                job = admin.get("manage/jobs/" + result["job"]["id"])["job"]
                if job["state"] != "running":
                    break
                time.sleep(.005)
        self.assertEqual(job["state"], "error")
        self.assertEqual(library.catalog()["payload"]["items"], [])
        self.assertFalse(list((Path(self.folder.name) / "updates/remote-upload").iterdir()))

    def test_one_login_event_and_no_read_events_on_browsing(self):
        result = self.login()
        for _ in range(3):
            self.client.request("GET", "users")
        entries = self.client.request("GET", "audit")["items"]
        self.assertEqual([(entry["kind"], entry["action"]) for entry in entries], [("login", "login")])
        self.client.request("POST", "auth/logout", values={})
        self.assertIsNone(self.service.accounts.authenticate(result["token"]))
        self.assertEqual(len(self.service.secure_transport._channels), 0)

    def test_encrypted_reviews_record_login_and_writes_only(self):
        from jimi_ban_appeals_server import BanAppeals
        from jimi_feedback_server import FeedbackService
        common = dict(lock=self.backend["DB_LOCK"], users=lambda: {"a": "fixture"},
                      uids=lambda: {"a": "00001"})
        feedback = FeedbackService(Path(self.folder.name) / "feedback.sqlite3", **common,
                                   account_ban=lambda _: None, policy=lambda _: {})
        proof = dict(phone="a", password="fixture")
        ticket = feedback._handle("submit", dict(proof, request_id=uuid.uuid4().hex,
            category="bug", content="private feedback", diagnostics="private logs"))["feedback"]["id"]
        record = dict(mode="full", until=9999999999, ban_id=uuid.uuid4().hex)
        appeals = BanAppeals(**common, bans=lambda: {"a": record}, save_bans=lambda _: None,
            details=lambda row: dict(mode=row["mode"], until=row["until"], reason="fixture"))
        ban_id = appeals.handle(proof, submit=False)["account_ban"]["ban_id"]
        appeal = appeals.handle(dict(proof, ban_id=ban_id, reason="private appeal"), submit=True)["appeal"]["id"]
        self.backend.update(feedback_service=feedback, list_ban_appeals=appeals.list_appeals,
                            review_ban_appeal=appeals.review)
        self.login()
        request = self.client.request
        for section, target, steps in [
            ("feedback", ticket, [("feedback.accept", {}), ("feedback.resolve", {"resolution": "reviewed"})]),
            ("appeals", appeal, [("appeal.approve", {"reason": "checked"})]),
        ]:
            self.assertIn(target, [row["id"] for row in request("GET", "sections/" + section)["items"]])
            detail = request("GET", f"sections/{section}/{target}")["item"]
            self.assertNotIn("diagnostics", detail)
            if section == "feedback":
                self.assertEqual(request("GET", f"sections/feedback/{target}/diagnostics")["diagnostics"], "private logs")
            for action, values in steps:
                management = request("GET", "manage/" + section, params={"target_id": target})
                request("POST", "actions/" + action, values=dict(revision=management["revision"],
                        request_id=uuid.uuid4().hex, target_id=target, values=values, confirmed=True))
        self.assertEqual(feedback.admin_detail(ticket)["status"], "resolved")
        self.assertTrue(record["revoked_at"])
        audit = request("GET", "audit")["items"]
        self.assertEqual([item["action"] for item in audit], ["appeal.approve", "feedback.resolve", "feedback.accept", "login"])
        for secret in ("private feedback", "private logs", "private appeal"):
            self.assertNotIn(secret, "".join(self.outer))
            self.assertNotIn(secret, json.dumps(audit))

    def test_plain_login_bearer_and_forged_marker_headers_are_denied(self):
        result = self.login()
        plain = self.http.post("/api/admin/v1/auth/login", json={"username": "远程管理员",
                              "password": "private-admin-password"})
        self.assertIn(plain.status_code, (401, 403, 426))
        denied = self.http.get("/api/admin/v1/users", headers={"Authorization": "Bearer " + result["token"],
                               "jimi.secure_channel": "True", "X-Jimi-Secure-Channel": "True"})
        self.assertIn(denied.status_code, (401, 403, 426))

    def test_mobile_unbind_closes_channel_and_remaining_phone_cannot_login(self):
        result = self.login()
        self.client.request("POST", "auth/device/unbind", values={})
        self.assertFalse(self.service.accounts.list_accounts()[0]["paired"])
        self.assertTrue(self.service.accounts.list_accounts()[0]["ever_bound"])
        self.assertIsNone(self.service.accounts.authenticate(result["token"]))
        self.assertFalse(self.service.secure_transport._channels)
        other = wire.SecureAdminTransport("http://fixture", self.identity["certificate"])
        self.addCleanup(other.close)
        with self.assertRaises(wire.TransportError) as unbound:
            other.request("POST", "auth/device/challenge", values={"public_key": self.device_public})
        self.assertEqual(unbound.exception.code, "DEVICE_NOT_ENROLLED")

    def test_old_password_or_remote_approval_never_authorize_a_channel(self):
        for path in ("auth/login", "auth/device/approve", "auth/device/issue", "auth/device/unbind"):
            with self.subTest(path=path), self.assertRaises(wire.TransportError) as denied:
                self.client.request("POST", path, values={"username": "远程管理员", "password": "private-admin-password"})
            self.assertEqual(denied.exception.status_code, 401)
        self.assertEqual(self.service.accounts.audit_page()["items"], [])

    def test_wrong_pinned_certificate_fails_before_password_dispatch(self):
        with tempfile.TemporaryDirectory(prefix="wrong-cert-", dir="D:/JIMI测试输出") as other:
            certificate, _ = wire._server_certificate(other)
        bad = wire.SecureAdminTransport("http://fixture", certificate)
        with self.assertRaises(wire.TransportError):
            bad.request("POST", "auth/login", values={"username": "远程管理员", "password": "private-admin-password"})
        self.assertEqual(self.service.accounts.audit_page()["items"], [])

    def assert_refused_before_login(self, identity):
        # Follow the client entry's trust -> TLS -> login ordering. Only the
        # public identity lookup may leave the phone for any rejected proof.
        with patch.object(wire, "_http", return_value=identity) as http:
            with self.assertRaisesRegex(wire.TransportError, "身份验证失败"):
                verified = wire.SecureAdminTransport.fetch_identity("http://fixture")
                client = wire.SecureAdminTransport("http://fixture", verified["certificate"])
                client.request("POST", "auth/login", values={"username": "远程管理员", "password": "private-admin-password"})
            http.assert_called_once_with("http://fixture", "identity")
        self.assertEqual(self.service.accounts.audit_page()["items"], [])

    def test_missing_changed_or_wrong_purpose_identity_is_refused(self):
        real = self.http.get("/api/admin/v1/secure/identity").json
        proof = real["attestation"]
        substituted, _ = wire._server_certificate(Path(self.folder.name) / "other-server")
        cases = {
            "unsigned": {key: value for key, value in real.items() if key != "attestation"},
            "changed_certificate": {**real, "certificate": substituted},
            "corrupt_signature": {**real, "attestation": {**proof, "signature": ""}},
            "another_signed_document": {**real, "attestation": self.publisher._sign(
                {**proof["payload"], "purpose": "jimi.update"}, self.signing_key)},
        }
        for name, payload in cases.items():
            with self.subTest(name=name):
                self.assert_refused_before_login(payload)

    def test_validly_signed_but_expired_identity_and_untrusted_root_are_refused(self):
        real = self.http.get("/api/admin/v1/secure/identity").json
        now = int(time.time())
        stale = {**real["attestation"]["payload"], "issued_at": now - 86400, "expires_at": now - 600}
        self.assert_refused_before_login({**real, "attestation": self.publisher._sign(stale, self.signing_key)})
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key().public_numbers()
        self.trust_path.write_text(json.dumps({"n": format(other.n, "x"), "e": other.e}), encoding="utf-8")
        # A network-supplied key must never override the key embedded in the APK.
        self.assert_refused_before_login({**real, "public_key": self.public_key})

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
        self.assertIsNone(channel["token_digest"])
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
            self.assertIsNotNone(next(iter(self.service.secure_transport._channels.values()))["token_digest"])
            denied = wire.SecureAdminTransport("http://fixture", self.identity["certificate"])
            with self.assertRaises(wire.TransportError):
                denied._connect()

    def test_encoded_paths_cannot_reenter_outer_channel_routes(self):
        for path in ("%73ecure/exchange", "secure%2fexchange", "%2fsecure/exchange", "status%0a"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.service.secure_transport._dispatch({"method": "POST", "path": path}, "fixture", "fixture")


    def test_admin_token_cannot_move_to_another_tls_channel(self):
        token = self.login()["token"]
        other = wire.SecureAdminTransport("http://fixture", self.identity["certificate"])
        self.addCleanup(other.close)
        other.token = token
        for method, path in (("GET", "users"), ("POST", "auth/logout")):
            with self.assertRaises(wire.TransportError) as exc:
                other.request(method, path)
            self.assertEqual(exc.exception.status_code, 401)
        self.assertIsNotNone(self.service.accounts.authenticate(token))
        self.assertEqual(self.client.request("GET", "users")["items"][0]["nickname"], "甲")

        other.token = ""
        own_session = self.login(other)
        other.token = token
        with self.assertRaises(wire.TransportError) as exc:
            other.request("GET", "users")
        self.assertEqual(exc.exception.status_code, 401)
        other.token = own_session["token"]
        self.assertEqual(other.request("GET", "users")["items"][0]["nickname"], "甲")
        original = self.service.secure_transport._channels[self.client._channel]
        original["at"] -= wire.IDLE_SECONDS + 1
        other.request("GET", "users")
        self.assertIsNone(self.service.accounts.authenticate(token))
        self.assertIsNotNone(self.service.accounts.authenticate(other.token))


if __name__ == "__main__":
    unittest.main()
