# 测试阅读说明：本文件覆盖“当前发布版本的校验依据”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline public HTTP update checks with a fresh signed assertion for each lookup."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cryptography.hazmat.primitives.asymmetric import rsa
from flask import Flask

from jimi_update_client import HybridUpdateClient, UpdateError
from jimi_update_protocol import (
    CURRENT_CHALLENGE_HEADER, canonical_json, current_proof_payload, verify_envelope,
)
from jimi_update_server import install_update_routes
from test_update_client import Fixture, Response


class CurrentPublicationProofTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="jimi-current-proof-", dir=ROOT.anchor)
        self.addCleanup(temp.cleanup)
        self.f = Fixture(temp.name, self.key)
        app = Flask("current-proof")
        app.testing = True
        install_update_routes(app, self.f.publisher)
        self.api = app.test_client()
        self.path = "/api/mobile_update/manifest"

    def request_proof(self, nonce="a" * 32):
        return self.api.get(self.path, headers={CURRENT_CHALLENGE_HEADER: nonce})

    def test_legacy_empty_and_enabled_responses_unchanged(self):
        self.assertEqual(self.api.get(self.path).status_code, 204)
        first = self.f.publisher.publish(self.f.make_apk("one.apk"), "first")
        response = self.api.get(self.path)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), first)
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_signed_answers_for_empty_active_and_withdrawn_channels(self):
        for index, expected in enumerate((
            lambda: None,
            lambda: self.f.publisher.publish(self.f.make_apk("one.apk"), "first"),
            self.f.publisher.withdraw,
        )):
            manifest = expected()
            nonce = f"{index:032x}"
            response = self.request_proof(nonce)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            answer = response.get_json()
            self.assertEqual(answer["manifest"], manifest)
            proof = verify_envelope(answer["proof"], self.f.public)
            self.assertEqual(proof, current_proof_payload(nonce, manifest))
            self.assertEqual(proof["purpose"], "jimi.mobile-update.current.v1")

    def test_invalid_nonce_rejected_before_private_key_loading(self):
        with patch.object(self.f.publisher, "_signing_key", side_effect=AssertionError):
            for bad in ("", "0" * 31, "g" * 32, "F" * 32, "1" * 33):
                self.assertEqual(self.request_proof(bad).status_code, 400)

    def test_signer_cache_reused_but_key_replacement_or_removal_fails_closed(self):
        with patch.object(self.f.publisher, "_load_signing_key", wraps=self.f.publisher._load_signing_key) as load:
            self.assertEqual(self.request_proof().status_code, 200)
            self.assertEqual(self.request_proof("b" * 32).status_code, 200)
            self.assertEqual(load.call_count, 1)
            bad = self.f.directory / "invalid.pem"
            bad.write_bytes(b"invalid")
            bad.replace(self.f.publisher.private_key_path)
            self.assertEqual(self.request_proof().status_code, 503)
            self.f.publisher.private_key_path.unlink()
            self.assertEqual(self.request_proof().status_code, 503)

    def test_invalid_published_manifest_cannot_be_attested(self):
        manifest = self.f.publisher.publish(self.f.make_apk("one.apk"), "one")
        manifest["payload"]["notes"] = "tampered"
        release = self.f.publisher.directory / manifest["payload"]["release_id"]
        (release / "manifest.json").write_bytes(canonical_json(manifest))
        self.assertEqual(self.request_proof().status_code, 503)

    def test_empty_store_only_authorizes_legacy_when_external_release_is_committed(self):
        callbacks = []
        publisher = self.f.publisher
        self.assertIsNone(publisher.withdraw())
        self.assertIsNone(publisher.withdraw(legacy_fallback=True))
        self.assertIsNone(publisher.latest_manifest())
        def commit(env, path):
            callbacks.append((env, path))

        self.assertIsNone(publisher.withdraw(commit_callback=commit))
        self.assertEqual(callbacks, [(None, None)])

        permitted = publisher.withdraw(commit_callback=commit, legacy_fallback=True)
        self.assertEqual(callbacks[-1], (permitted, None))
        payload = verify_envelope(permitted, self.f.public)
        self.assertFalse(payload["enabled"])
        self.assertTrue(payload["legacy_fallback"])
        self.assertEqual(publisher._state()["revoked"], [])
        self.assertEqual(self.request_proof().get_json()["manifest"], permitted)
        self.assertFalse(publisher.withdraw()["payload"]["legacy_fallback"])

    def test_failed_first_external_publication_leaves_no_legacy_permission(self):
        from jimi_update_server import _atomic_json
        publisher = self.f.publisher
        observed = []

        def fail_state(path, data):
            if path == publisher.state_path:
                raise OSError("fixture disk error")
            _atomic_json(path, data)

        def commit(env, path):
            observed.append("external")
            return observed.clear

        with patch("jimi_update_server._atomic_json", side_effect=fail_state):
            with self.assertRaisesRegex(OSError, "fixture disk error"):
                publisher.withdraw(commit_callback=commit, legacy_fallback=True)
        self.assertEqual(observed, [])
        self.assertIsNone(publisher.latest_manifest())
        self.assertIsNone(self.request_proof().get_json()["manifest"])

    def test_http_phone_requires_current_nonce_proof_and_valid_bound_manifest(self):
        captured = []
        tamper = None

        def open_local(req, timeout=None):
            path = urllib.parse.urlsplit(req.full_url).path
            response = self.api.get(path, headers=dict(req.header_items()))
            if response.status_code >= 400:
                raise urllib.error.HTTPError(req.full_url, response.status_code, "fixture", response.headers, None)
            answer = response.get_json()
            self.assertIn("proof", answer)
            captured.append(answer)
            if tamper:
                answer = tamper(copy.deepcopy(answer))
            return Response(canonical_json(answer), req.full_url)

        engine = HybridUpdateClient(self.f.directory / "phone", "http://fixture.invalid", self.f.public,
                                    opener=open_local)
        self.assertIsNone(engine.fetch_manifest())
        current = self.f.publisher.publish(self.f.make_apk("one.apk"), "new")
        self.assertEqual(engine.fetch_manifest(), current)
        saved = captured[-1]
        # Simulate replay of a genuine previous response, proxy stripping the
        # proof, signature substitution and changing the bound signed payload.
        def tampered_manifest(answer):
            answer["manifest"]["payload"]["notes"] += "!"
            return answer

        for corrupt in (lambda _: saved, lambda reply: reply["manifest"],
                        lambda reply: dict(reply, proof=None), lambda reply: dict(reply, manifest=None),
                        tampered_manifest):
            tamper = corrupt
            with self.assertRaises(UpdateError):
                engine.fetch_manifest()
            self.assertEqual(engine.state()["current_release_id"], current["payload"]["release_id"])


if __name__ == "__main__":
    unittest.main()
