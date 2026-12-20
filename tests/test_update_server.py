# 测试阅读说明：本文件覆盖“服务端更新分析、签名发布与分块”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline signed publication tests. No admin GUI, real DB or listener is imported."""

import ast
import copy
import gzip
import hashlib
import io
import json
from pathlib import Path
import random
import shutil
import ssl
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import weakref
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import zipfile

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from flask import Flask, jsonify, redirect, request, send_file, send_from_directory
from flask.testing import FlaskClient

import jimi_update_server as server
from jimi_update_protocol import apk_inventory, apply_apk_delta, canonical_json, sha256_file, verify_envelope


class ClosingFlaskClient(FlaskClient):
    """Consume and close file wrappers so Windows can clean temporary fixtures."""
    def open(self, *args, **kwargs):
        response = super().open(*args, **kwargs)
        response.get_data()
        response.close()
        return response


def load_legacy_functions(app, publisher, update_dir, entries):
    """Compile only named update functions; never execute 123.py top-level code."""
    import os
    import shutil
    import time
    import uuid
    names = {"empty_update_entry", "normalize_update_channel", "normalize_update_entry",
             "mobile_bundle_fingerprint", "check_update", "download_update", "perform_update_publication"}
    tree = ast.parse((REPOSITORY / "123.py").read_text(encoding="utf-8"))
    selected = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    assert {node.name for node in selected} == names
    env = {"os": os, "shutil": shutil, "time": time, "uuid": uuid, "tempfile": tempfile,
           "hashlib": hashlib, "zipfile": zipfile, "app": app, "request": request,
           "jsonify": jsonify, "redirect": redirect, "send_file": send_file,
           "send_from_directory": send_from_directory, "UPDATE_DIR": str(update_dir),
           "VERSION_FILE": "fake-version-db", "mobile_update_publisher": publisher,
           "UPDATE_CHANNELS": ("desktop", "mobile", "server"),
           "UPDATE_CHANNEL_LABELS": {"desktop": "电脑端", "mobile": "手机端", "server": "服务端"},
           "UPDATE_CHANNEL_ALIASES": {"desktop": "desktop", "pc": "desktop", "mobile": "mobile",
                                      "phone": "mobile", "android": "mobile", "server": "server"},
           "get_update_entry": lambda channel: copy.deepcopy(entries.get(channel, {})),
           "load_update_manifest": lambda: copy.deepcopy(entries),
           "save_db": lambda _name, value: (entries.clear(), entries.update(copy.deepcopy(value)))}
    exec(compile(ast.Module(body=selected, type_ignores=[]), "isolated-123-update-functions", "exec"), env)
    return env


class HybridServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Every fixture, including its RSA private key, stays on the repository's D: drive.
        cls.shared = tempfile.TemporaryDirectory(prefix="jimi-update-server-tests-", dir=REPOSITORY.anchor)
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        numbers = cls.key.public_key().public_numbers()
        cls.public_key = {"n": format(numbers.n, "x"), "e": numbers.e}
        cls.private_bytes = cls.key.private_bytes(serialization.Encoding.PEM,
                                                  serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption())
        cls.native_bytes = random.Random(17).randbytes(192 * 1024)

    @classmethod
    def tearDownClass(cls):
        cls.shared.cleanup()

    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="case-", dir=self.shared.name)
        self.addCleanup(self.scratch.cleanup)
        self.directory = Path(self.scratch.name)
        self.private = self.directory / "private.pem"
        self.private.write_bytes(self.private_bytes)
        self.update_dir = self.directory / "updates"
        self.publisher = server.HybridPublisher(self.update_dir, self.private, self.public_key)
        self.app = Flask(__name__)
        self.app.testing = True
        self.app.test_client_class = ClosingFlaskClient
        server.install_update_routes(self.app, self.publisher)
        self.client = self.app.test_client()

    def make_apk(self, filename, code=b"print('one')\n", native=b"native-v1", core=b"# fixed core\n", assets=None,
                 with_core=True):
        bundle = io.BytesIO()
        with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("jimitalk_phone.py", code)
            archive.writestr("jimi_phone_ui.py", b"# common UI\n" * 100)
            archive.writestr("pyproject.toml", b"[project]\nname='fixture'\nversion='1.0'\ndependencies=['flet==0.85.3']\n")
            if with_core:
                for name in ("jimi_update_boot.py", "jimi_update_protocol.py", "jimi_update_client.py"):
                    archive.writestr(name, core)
                archive.writestr("jimi_update_trust.json", canonical_json(self.public_key))
            for name, data in (assets if assets is not None else {"assets/theme.json": b'{"color":"blue"}'}).items():
                archive.writestr(name, data)
        path = self.directory / filename
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("assets/app.zip", bundle.getvalue())
            archive.writestr("lib/arm64-v8a/libpython.so", self.native_bytes)
            archive.writestr("classes.dex", native)
            archive.writestr("AndroidManifest.xml", b"fixture-package-manifest")
        return path

    def publish(self, filename="one.apk", **kwargs):
        return self.publisher.publish(self.make_apk(filename, **kwargs), "秋季版", "fixture notes")

    def phone_engine(self, installed, storage="phone"):
        """Real client over the in-process Flask transport, with no sockets."""
        from jimi_update_client import HybridUpdateClient
        calls = []

        def open_local(request, timeout=None):
            address = urllib.parse.urlsplit(request.full_url)
            self.assertEqual(address.netloc, "fixture.invalid")
            calls.append(address.path)
            response = self.client.get(address.path, headers=dict(request.header_items()))
            if response.status_code >= 400:
                raise urllib.error.HTTPError(request.full_url, response.status_code,
                                             "fixture", response.headers, None)
            stream = io.BytesIO(response.data)
            stream.status = response.status_code
            stream.headers = response.headers
            stream.url = request.full_url
            return stream

        engine = HybridUpdateClient(self.directory / storage, "https://fixture.invalid",
                                    self.public_key, opener=open_local)
        engine.set_runtime(installed)
        return engine, calls

    def test_signed_publication_and_fixed_trust_file(self):
        (self.directory / "jimi_update_trust.json").write_bytes(canonical_json(self.public_key))
        publisher = server.HybridPublisher(self.update_dir, self.private)
        now_ms = 1793600000000
        with patch.object(server.time, "time_ns", return_value=now_ms * 1_000_000):
            envelope = publisher.publish(self.make_apk("one.apk"), "秋季版")
        payload = verify_envelope(envelope, self.public_key)
        self.assertEqual(payload["sequence"], now_ms)
        self.assertEqual(payload["hot"]["entry"], "jimitalk_phone.py")
        self.assertEqual(payload["hot"]["id"], payload["apk"]["bundle_fingerprint"])
        self.assertEqual(self.client.get("/api/mobile_update/manifest").json, envelope)
        self.assertEqual(self.client.get(payload["apk"]["url"]).data, (self.directory / "one.apk").read_bytes())
        self.assertEqual(list(self.update_dir.iterdir()), [self.update_dir / "hybrid"])

    def portable_publisher(self, private=None, directory=None):
        directory = directory or self.directory
        (directory / "jimi_update_trust.json").write_bytes(canonical_json(self.public_key))
        return server.HybridPublisher(directory / "updates", private or self.private, portable=True)

    def test_portable_setup_retains_matching_original_key_beside_server(self):
        publisher = self.portable_publisher()
        public_before = (self.directory / "jimi_update_trust.json").read_bytes()
        status = publisher.prepare_portable_signing_identity()
        local = self.directory / "update-signing-private.pem"
        self.assertEqual(publisher.private_key_path, local)
        self.assertEqual(status["private_key_path"], str(local))
        retained = serialization.load_pem_private_key(local.read_bytes(), password=None)
        self.assertEqual(retained.public_key().public_numbers(), self.key.public_key().public_numbers())
        self.assertEqual((self.directory / "jimi_update_trust.json").read_bytes(), public_before)
        self.assertEqual(self.private.read_bytes(), self.private_bytes)
        self.assertFalse(list(self.directory.glob(".jimi-signing-*.tmp")))

    def test_remote_identity_attests_only_server_certificate_and_caches_verified_envelope(self):
        from jimi_remote_admin import install_remote_admin
        backend = {"BASE_DIR": str(self.directory), "mobile_update_publisher": self.publisher}
        service = install_remote_admin(self.app, backend)
        service.set_enabled(True)
        endpoint = "/api/admin/v1/secure/identity"
        with patch.object(self.publisher, "attest_remote_tls_identity", wraps=self.publisher.attest_remote_tls_identity) as sign:
            identity = self.client.get(endpoint, query_string={"certificate": "untrusted", "purpose": "update"}).json
            self.assertEqual(self.client.get(endpoint).json, identity)
            sign.assert_called_once()
        digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(identity["certificate"])).hexdigest()
        payload = verify_envelope(identity["attestation"], self.public_key)
        self.assertEqual(payload, {"schema": 1, "purpose": "jimi.remote-control.tls-identity.v1",
                                   "certificate_sha256": digest, "issued_at": payload["issued_at"],
                                   "expires_at": payload["issued_at"] + 86400})
        with patch("time.time", return_value=payload["expires_at"] - 3600):
            refreshed = verify_envelope(self.client.get(endpoint).json["attestation"], self.public_key)
            self.assertEqual(refreshed["issued_at"], payload["expires_at"] - 3600)
        self.assertFalse(self.publisher.state_path.exists())

    def test_remote_identity_missing_local_key_never_installs_external_key_from_public_request(self):
        from jimi_remote_admin import install_remote_admin
        publisher = self.portable_publisher()
        service = install_remote_admin(self.app, {"BASE_DIR": str(self.directory), "mobile_update_publisher": publisher})
        service.set_enabled(True)
        url = "/api/admin/v1/secure/identity"
        with patch("time.monotonic", return_value=1000):
            self.assertEqual(self.client.get(url).status_code, 503)
            self.assertFalse(publisher.private_key_path.exists())
            publisher.prepare_portable_signing_identity()  # local operator restores original identity
            self.assertEqual(self.client.get(url).status_code, 503)
        with patch("time.monotonic", return_value=1011):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(verify_envelope(response.json["attestation"], self.public_key)["purpose"],
                             "jimi.remote-control.tls-identity.v1")
        self.assertFalse(publisher.state_path.exists())

    def test_copied_server_folder_keeps_signing_identity_history_and_next_sequence(self):
        publisher = self.portable_publisher()
        original = publisher.publish(self.make_apk("before-move.apk"), "before move")
        moved = self.directory / "other-computer"
        moved.mkdir()
        for name in ("update-signing-private.pem", "jimi_update_trust.json"):
            shutil.copy2(self.directory / name, moved / name)
        shutil.copytree(self.update_dir, moved / "updates")
        # The original configured drive/path is unavailable on the new machine.
        with patch.dict("os.environ", {"JIMI_UPDATE_SIGNING_KEY": str(moved / "old-drive" / "gone.pem")}):
            restarted = server.HybridPublisher(moved / "updates", portable=True)
        restarted.prepare_portable_signing_identity()
        self.assertEqual(restarted.latest_manifest(), original)
        changed = restarted.publish(self.make_apk("after-move.apk", code=b"print('moved')\n"), "after move")
        payload = verify_envelope(changed, self.public_key)
        self.assertGreater(payload["sequence"], original["payload"]["sequence"])
        self.assertEqual(publisher.latest_manifest(), original)
        artifact = payload["apk"]["url"].rsplit("/", 1)[-1]
        self.assertTrue(restarted.artifact_path(payload["release_id"], artifact).is_file())

    def test_existing_portable_key_ignores_unrelated_external_key(self):
        publisher = self.portable_publisher()
        publisher.prepare_portable_signing_identity()
        local_before = publisher.private_key_path.read_bytes()
        unrelated = self.directory / "unrelated.pem"
        unrelated.write_bytes(b"not a valid signing key")
        restarted = server.HybridPublisher(self.update_dir, unrelated, portable=True)
        restarted.prepare_portable_signing_identity()
        self.assertEqual(restarted.private_key_path.read_bytes(), local_before)

    def test_existing_wrong_local_key_is_not_overwritten_with_configured_key(self):
        publisher = self.portable_publisher()
        another = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        wrong = another.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption())
        publisher.private_key_path.write_bytes(wrong)
        with self.assertRaisesRegex(server.UpdatePublicationError, "不匹配"):
            publisher.prepare_portable_signing_identity()
        self.assertEqual(publisher.private_key_path.read_bytes(), wrong)

    def test_missing_public_trust_never_creates_private_copy_or_replaces_release(self):
        original = self.publish()
        publisher = server.HybridPublisher(self.update_dir, self.private, portable=True)
        with self.assertRaisesRegex(server.UpdatePublicationError, "缺少固定更新公钥"):
            publisher.prepare_portable_signing_identity()
        self.assertFalse(publisher.private_key_path.exists())
        self.assertEqual(self.publisher.latest_manifest(), original)

    def test_portable_relative_configured_key_is_relative_to_server_not_working_directory(self):
        publisher = self.portable_publisher(private="private.pem")
        self.assertEqual(publisher._configured_private_key_path, self.private)
        publisher.prepare_portable_signing_identity()
        self.assertTrue(publisher.private_key_path.is_file())

    def test_portable_setup_refuses_key_from_download_directory(self):
        publisher = self.portable_publisher(private=self.update_dir / "private.pem")
        self.update_dir.mkdir()
        (self.update_dir / "private.pem").write_bytes(self.private_bytes)
        with self.assertRaisesRegex(server.UpdatePublicationError, "下载目录之外"):
            publisher.prepare_portable_signing_identity()
        self.assertFalse(publisher.private_key_path.exists())

    def test_unsupported_private_key_format_fails_safely_without_changing_identity(self):
        from cryptography.exceptions import UnsupportedAlgorithm
        original = self.publish()
        publisher = self.portable_publisher()
        with patch.object(serialization, "load_pem_private_key",
                          side_effect=UnsupportedAlgorithm("fixture-private-key-must-not-leak")):
            with self.assertRaises(server.UpdatePublicationError) as error:
                publisher.prepare_portable_signing_identity()
        self.assertIn("未找到可用的更新签名私钥", str(error.exception))
        self.assertNotIn("fixture-private-key", str(error.exception))
        self.assertFalse(publisher.private_key_path.exists())
        self.assertEqual(self.publisher.latest_manifest(), original)

    def test_portable_copy_failure_cleans_temporary_key_without_altering_source(self):
        publisher = self.portable_publisher()
        operation = "rename" if server.os.name == "nt" else "link"
        with patch.object(server.os, operation, side_effect=PermissionError("fixture denied")):
            with self.assertRaisesRegex(server.UpdatePublicationError, "目录写入权限"):
                publisher.prepare_portable_signing_identity()
        self.assertEqual(self.private.read_bytes(), self.private_bytes)
        self.assertFalse(publisher.private_key_path.exists())
        self.assertFalse(list(self.directory.glob(".jimi-signing-*.tmp")))

    def test_two_portable_initializations_do_not_overwrite_or_read_partial_keys(self):
        from concurrent.futures import ThreadPoolExecutor
        publishers = [self.portable_publisher() for _ in range(4)]
        with ThreadPoolExecutor(max_workers=4) as executor:
            statuses = list(executor.map(lambda p: p.prepare_portable_signing_identity(), publishers))
        self.assertEqual(len({status["key_id"] for status in statuses}), 1)
        self.assertFalse(list(self.directory.glob(".jimi-signing-*.tmp")))

    def test_many_release_manifests_are_not_retained_in_memory_during_base_selection(self):
        class TrackedPayload(dict):
            pass

        live = weakref.WeakValueDictionary()
        peak = 0
        releases = [f"{number:032x}" for number in range(200)]

        def read_release(release_id):
            nonlocal peak
            number = int(release_id, 16)
            payload = TrackedPayload(
                enabled=True, apk={"sha256": f"{number:064x}"},
                native_id=f"native-{number % 4}", hot={"fixture": "x" * 65536},
            )
            live[release_id] = payload
            peak = max(peak, len(live))
            return {"payload": payload}

        with patch.object(self.publisher, "_read_release", side_effect=read_release):
            selected = self.publisher._base_releases({"releases": releases})
        # Old code retained all 200 large descriptors until it returned.
        self.assertLessEqual(peak, 16)
        self.assertEqual(len(selected), 8)
        self.assertEqual(selected[0][0], releases[-1])
        self.assertTrue(set(releases[:4]).issubset({item[0] for item in selected}))

    def test_first_publication_can_hot_update_an_already_compatible_installed_phone(self):
        installed = self.make_apk("already-installed.apk", code=b"print('installed')\n")
        engine, calls = self.phone_engine(installed)
        target = self.publish("first-release.apk", code=b"print('first published fix')\n")
        checked = engine.fetch_manifest()
        self.assertEqual(checked, target)
        self.assertTrue(engine.can_hot_update(checked["payload"]))
        calls.clear()
        pending = engine.stage_hot(checked)
        self.assertTrue(engine.verify_slot(pending))
        entry = next(item for item in checked["payload"]["hot"]["files"]
                     if item["path"] == "jimitalk_phone.py")
        self.assertEqual(calls, [entry["url"], "/api/mobile_update/manifest"])
        self.assertEqual(engine.state()["runtime"]["sha256"], sha256_file(installed))
        self.assertEqual(engine.state()["pending"], pending)

    def test_phone_with_old_history_updates_from_first_signed_vps_release(self):
        from jimi_update_client import UpdateError

        installed = self.make_apk("installed.apk")
        engine, _ = self.phone_engine(installed)
        # A phone that has already seen sequence 80 on the old server.
        with patch.object(server.time, "time_ns", return_value=80_000_000):
            original = self.publisher.publish(installed, "old")
        self.assertEqual(engine.fetch_manifest()["payload"]["sequence"], 80)

        # The VPS has the same key but no historical update database. Its
        # old publisher assigned 1 to an otherwise valid new APK.
        migrated = server.HybridPublisher(self.directory / "vps" / "updates", self.private, self.public_key)
        vps_app = Flask("migrated-updates")
        vps_app.test_client_class = ClosingFlaskClient
        server.install_update_routes(vps_app, migrated)
        self.client = vps_app.test_client()
        target_apk = self.make_apk("vps-release.apk", code=b"print('migrated')\n")
        with patch.object(server.time, "time_ns", return_value=1_000_000):
            current = migrated.publish(target_apk, "new")
        self.assertEqual(current["payload"]["sequence"], 1)
        self.assertEqual(engine.fetch_manifest(), current)
        with self.assertRaises(UpdateError):
            engine.stage_hot(original)
        self.assertTrue(engine.verify_slot(engine.stage_hot(current)))
        self.assertEqual(engine.state()["current_release_id"], current["payload"]["release_id"])

    def test_returning_native_lineage_can_hot_update_its_compatible_phones(self):
        original = self.publish("native-one.apk")
        engine, calls = self.phone_engine(self.directory / "native-one.apk")
        intermediate = self.publish("native-two.apk", native=b"native-v2")
        self.assertFalse(engine.can_hot_update(intermediate["payload"]))
        returned = self.publish("native-one-fix.apk", code=b"print('fix on native one')\n")
        checked = engine.fetch_manifest()
        self.assertEqual(checked, returned)
        self.assertEqual(returned["payload"]["native_id"], original["payload"]["native_id"])
        self.assertNotEqual(returned["payload"]["native_id"], intermediate["payload"]["native_id"])
        self.assertTrue(engine.can_hot_update(checked["payload"]))
        calls.clear()
        pending = engine.stage_hot(checked)
        self.assertTrue(engine.verify_slot(pending))
        entry = next(item for item in checked["payload"]["hot"]["files"]
                     if item["path"] == "jimitalk_phone.py")
        self.assertEqual(calls, [entry["url"], "/api/mobile_update/manifest"])

        incompatible, _ = self.phone_engine(self.directory / "native-two.apk", "other-phone")
        self.assertFalse(incompatible.can_hot_update(checked["payload"]))
        from jimi_update_client import UpdateError
        with self.assertRaisesRegex(UpdateError, "需要安装APK"):
            incompatible.stage_hot(checked)

    def test_only_python_and_assets_change_produces_complete_hot_snapshot(self):
        old = self.publish()
        newer = self.publish("two.apk", code=b"print('second')\n" * 400)
        payload = newer["payload"]
        self.assertEqual(old["payload"]["native_id"], payload["native_id"])
        hot = payload["hot"]
        self.assertEqual(hot["entry"], "jimitalk_phone.py")
        inventory = apk_inventory(self.directory / "two.apk")
        self.assertEqual(hot["id"], inventory["bundle_fingerprint"])
        self.assertEqual({file["path"] for file in hot["files"]}, set(inventory["files"]))
        self.assertTrue(any(file["encoding"] == "gzip" for file in hot["files"]))
        for file in hot["files"]:
            wire = self.client.get(file["url"]).data
            self.assertEqual(hashlib.sha256(wire).hexdigest(), file["wire_sha256"])
            data = gzip.decompress(wire) if file["encoding"] == "gzip" else wire
            self.assertEqual(data, inventory["files"][file["path"]]["data"])
            self.assertEqual(hashlib.sha256(data).hexdigest(), file["sha256"])

    def test_removed_asset_is_absent_from_new_full_snapshot(self):
        self.publish(assets={"assets/old.json": b"old", "assets/kept.json": b"same"})
        payload = self.publish("two.apk", assets={"assets/kept.json": b"same"})["payload"]
        self.assertNotIn("assets/old.json", {file["path"] for file in payload["hot"]["files"]})

    def test_native_or_immutable_core_change_requires_apk_and_exact_delta(self):
        old = self.publish()
        engine, calls = self.phone_engine(self.directory / "one.apk")
        newer = self.publish("two.apk", native=b"native-v2")
        payload = newer["payload"]
        self.assertNotEqual(payload["native_id"], old["payload"]["native_id"])
        self.assertIsNotNone(payload["hot"])
        self.assertFalse(engine.can_hot_update(payload))
        from jimi_update_client import UpdateError
        with self.assertRaisesRegex(UpdateError, "需要安装APK"):
            engine.stage_hot(newer)
        self.assertEqual(calls, [])
        self.assertEqual(len(payload["deltas"]), 1)
        delta = payload["deltas"][0]
        patch_path = self.directory / "download.jdp"
        patch_path.write_bytes(self.client.get(delta["url"]).data)
        result = self.directory / "reconstructed.apk"
        apply_apk_delta(self.directory / "one.apk", patch_path, result, payload["apk"]["sha256"])
        self.assertEqual(result.read_bytes(), (self.directory / "two.apk").read_bytes())
        third = self.publish("three.apk", core=b"# changed fixed updater\n")
        self.assertIsNotNone(third["payload"]["hot"])
        self.assertFalse(engine.can_hot_update(third["payload"]))
        self.assertNotEqual(third["payload"]["native_id"], old["payload"]["native_id"])

    def test_missing_bootstrap_core_and_explicit_full_apk_disable_hot(self):
        self.publish(with_core=False)
        self.assertIsNone(self.publish("two.apk", code=b"changed", with_core=False)["payload"]["hot"])
        full = self.publisher.publish(self.make_apk("three.apk"), "完整版", allow_hot=False)["payload"]
        self.assertIsNone(full["hot"])
        self.assertEqual(full["deltas"], [])
        self.assertEqual(full.get("deltas_v2", []), [])

    def test_old_artifact_is_immutable_and_range_download_works(self):
        old = self.publish()["payload"]
        data = self.client.get(old["apk"]["url"]).data
        self.publish("two.apk", native=b"changed")
        response = self.client.get(old["apk"]["url"], headers={"Range": "bytes=13-48"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.data, data[13:49])
        self.assertEqual(self.client.get(old["apk"]["url"]).data, data)
        self.assertEqual(self.client.get(old["apk"]["url"], headers={"Range": "bytes=99999999-"}).status_code, 416)

    def test_only_manifest_listed_files_can_be_downloaded(self):
        payload = self.publish()["payload"]
        release_id = payload["release_id"]
        prefix = f"/api/mobile_update/artifact/{release_id}/"
        (self.update_dir / "hybrid" / release_id / "private.pem").write_bytes(b"fake secret")
        for name in ("manifest.json", "state.json", "private.pem", "..%2fstate.json",
                     "%2e%2e%5cstate.json", "unlisted.apk", ".publish.lock"):
            self.assertEqual(self.client.get(prefix + name).status_code, 404, name)
        self.assertEqual(self.client.get("/api/mobile_update/artifact/" + "0" * 32 + "/mobile.apk").status_code, 404)
        self.assertEqual(self.client.get("/api/mobile_update/artifact/not-a-release/mobile.apk").status_code, 404)

    def test_failed_analysis_and_state_commit_preserve_latest(self):
        original = self.publish()
        invalid = self.directory / "bad.apk"
        invalid.write_bytes(b"not an APK")
        with self.assertRaises(server.UpdatePublicationError):
            self.publisher.publish(invalid, "invalid")
        self.assertEqual(self.publisher.latest_manifest(), original)
        original_atomic = server._atomic_json

        def fail_state(path, value):
            if Path(path) == self.publisher.state_path:
                raise OSError("simulated disk error")
            return original_atomic(path, value)

        with patch.object(server, "_atomic_json", side_effect=fail_state):
            with self.assertRaises(server.UpdatePublicationError):
                self.publish("two.apk", native=b"changed")
        self.assertEqual(self.publisher.latest_manifest(), original)
        directories = [path.name for path in self.publisher.directory.iterdir() if path.is_dir()]
        self.assertEqual(directories, [original["payload"]["release_id"]])

    def test_legacy_callback_failure_and_state_failure_preserve_both_publications(self):
        original = self.publish()
        entries = {"desktop": {}, "server": {}, "mobile": {"display_version": "old", "enabled": True}}
        legacy_app = Flask("legacy-transaction-test")
        env = load_legacy_functions(legacy_app, self.publisher, self.update_dir, entries)
        saved_entries = copy.deepcopy(entries)
        next_apk = self.make_apk("two.apk", native=b"changed")
        with patch.dict(env, {"save_db": lambda *_args: (_ for _ in ()).throw(OSError("legacy write failed"))}):
            with self.assertRaises(server.UpdatePublicationError):
                env["perform_update_publication"]("mobile", "new", "", "", str(next_apk), True)
        self.assertEqual(self.publisher.latest_manifest(), original)
        self.assertEqual(entries, saved_entries)
        original_atomic = server._atomic_json

        def fail_state(path, value):
            if Path(path) == self.publisher.state_path:
                raise OSError("state write failed")
            return original_atomic(path, value)

        with patch.object(server, "_atomic_json", side_effect=fail_state):
            with self.assertRaises(server.UpdatePublicationError):
                env["perform_update_publication"]("mobile", "new", "", "", str(next_apk), True)
            with self.assertRaises(OSError):
                env["perform_update_publication"]("mobile", "external", "", "https://example.invalid/phone.apk", "", False)
        self.assertEqual(self.publisher.latest_manifest(), original)
        self.assertEqual(entries, saved_entries)

    def test_missing_or_nonmatching_private_key_never_changes_latest(self):
        original = self.publish()
        missing = server.HybridPublisher(self.update_dir, self.directory / "missing.pem", self.public_key)
        with self.assertRaisesRegex(server.UpdatePublicationError, "JIMI_UPDATE_SIGNING_KEY"):
            missing.publish(self.directory / "one.apk", "new")
        another = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        other_path = self.directory / "other.pem"
        other_path.write_bytes(another.private_bytes(serialization.Encoding.PEM,
                                                      serialization.PrivateFormat.PKCS8,
                                                      serialization.NoEncryption()))
        mismatch = server.HybridPublisher(self.update_dir, other_path, self.public_key)
        with self.assertRaisesRegex(server.UpdatePublicationError, "不匹配"):
            mismatch.publish(self.directory / "one.apk", "new")
        bad_location = server.HybridPublisher(self.update_dir, self.update_dir / "private.pem", self.public_key)
        with self.assertRaisesRegex(server.UpdatePublicationError, "下载目录之外"):
            bad_location.publish(self.directory / "one.apk", "new")
        self.assertEqual(self.publisher.latest_manifest(), original)

    def test_manifest_tampering_fails_closed(self):
        envelope = self.publish()
        path = self.publisher.directory / envelope["payload"]["release_id"] / "manifest.json"
        changed = copy.deepcopy(envelope)
        changed["payload"]["notes"] = "attacker"
        path.write_bytes(canonical_json(changed))
        failed = self.client.get("/api/mobile_update/manifest")
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(failed.headers["Cache-Control"], "no-store")
        from jimi_update_client import UpdateError
        engine, calls = self.phone_engine(self.directory / "one.apk")
        with self.assertRaisesRegex(UpdateError, "503"):
            engine.fetch_manifest()
        self.assertEqual(calls, ["/api/mobile_update/manifest"])
        self.assertEqual(self.client.get(envelope["payload"]["apk"]["url"]).status_code, 404)

    def test_withdrawal_has_signed_new_sequence_and_revoked_files_404(self):
        from jimi_update_client import validate_payload
        self.assertEqual(self.client.get("/api/mobile_update/manifest").status_code, 204)
        old = self.publish()["payload"]
        cancellation = self.publisher.withdraw()
        payload = verify_envelope(cancellation, self.public_key)
        self.assertEqual(validate_payload(payload), payload)
        self.assertFalse(payload["enabled"])
        self.assertGreater(payload["sequence"], old["sequence"])
        self.assertIsNone(payload["apk"])
        self.assertEqual(self.client.get("/api/mobile_update/manifest").json, cancellation)
        self.assertEqual(self.client.get(old["apk"]["url"]).status_code, 404)
        self.assertEqual(self.publisher.withdraw(), cancellation)
        next_release = self.publish("two.apk", native=b"changed")
        self.assertGreater(next_release["payload"]["sequence"], payload["sequence"])
        self.assertEqual(validate_payload(next_release["payload"]), next_release["payload"])

    def test_external_fallback_and_real_withdrawal_use_distinct_signed_sequences(self):
        from jimi_update_client import validate_payload
        self.publish()
        external = self.publisher.withdraw(legacy_fallback=True)
        payload = verify_envelope(external, self.public_key)
        self.assertIs(payload["legacy_fallback"], True)
        self.assertEqual(validate_payload(payload), payload)
        self.assertEqual(self.publisher.withdraw(legacy_fallback=True), external)
        cancellation = self.publisher.withdraw()
        self.assertIs(cancellation["payload"]["legacy_fallback"], False)
        self.assertGreater(cancellation["payload"]["sequence"], payload["sequence"])
        self.assertEqual(self.publisher.withdraw(), cancellation)

    def test_clock_rollback_preserves_publish_and_withdraw_order(self):
        with patch.object(server.time, "time_ns", return_value=1793600000000000000):
            first = self.publish()["payload"]["sequence"]
        with patch.object(server.time, "time_ns", return_value=1793500000000000000):
            restarted = server.HybridPublisher(self.update_dir, self.private, self.public_key)
            withdrawn = restarted.withdraw()["payload"]["sequence"]
            next_release = restarted.publish(self.directory / "one.apk", "new")["payload"]["sequence"]
        self.assertEqual((withdrawn, next_release), (first + 1, first + 2))

    def test_enabled_hot_descriptor_passes_phone_validation(self):
        from jimi_update_client import validate_payload
        self.publish()
        envelope = self.publish("two.apk", code=b"print('new')\n")
        self.assertEqual(validate_payload(envelope["payload"]), envelope["payload"])

    def test_concurrent_publishers_share_persisted_sequence_and_retained_bases(self):
        paths = [self.make_apk(f"{index}.apk", native=f"native-{index}".encode()) for index in range(4)]
        publishers = [server.HybridPublisher(self.update_dir, self.private, self.public_key) for _ in paths]
        first = 1793600000000
        with patch.object(server.time, "time_ns", return_value=first * 1_000_000):
            with ThreadPoolExecutor(max_workers=4) as executor:
                envelopes = list(executor.map(lambda pair: pair[0].publish(pair[1], "concurrent"), zip(publishers, paths)))
        self.assertEqual(sorted(value["payload"]["sequence"] for value in envelopes), list(range(first, first + 4)))
        state = json.loads(self.publisher.state_path.read_text())
        self.assertEqual(len(state["bases"]), 4)
        restored = server.HybridPublisher(self.update_dir, self.private, self.public_key)
        self.assertEqual(restored.latest_manifest()["payload"]["sequence"], first + 3)

    def test_republishing_identical_apk_has_new_legacy_release_but_one_delta_base(self):
        original = self.publish()
        repeated = self.publisher.publish(self.directory / "one.apk", "再次发布同一个文件")
        self.assertNotEqual(original["payload"]["release_id"], repeated["payload"]["release_id"])
        self.assertEqual(original["payload"]["apk"]["sha256"], repeated["payload"]["apk"]["sha256"])
        self.assertEqual(original["payload"]["apk"]["bundle_fingerprint"], repeated["payload"]["hot"]["id"])
        self.assertEqual(repeated["payload"]["deltas"], [])
        state = json.loads(self.publisher.state_path.read_text())
        self.assertEqual(state["bases"], [repeated["payload"]["release_id"]])

    def test_installed_apk_base_survives_many_hot_releases_before_native_update(self):
        first = self.publish()
        installed_hash = first["payload"]["apk"]["sha256"]
        for index in range(10):
            release = self.publish(f"hot-{index}.apk", code=f"print('hot {index}')\n".encode())
            self.assertIsNotNone(release["payload"]["hot"])
        native = self.publish("native-change.apk", native=b"changed native runtime")
        deltas = native["payload"]["deltas"]
        self.assertLessEqual(len(deltas), 8)
        selected = next((item for item in deltas if item["from_sha256"] == installed_hash), None)
        self.assertIsNotNone(selected, "Hot updates do not change the installed APK; its base must remain usable.")
        patch_path = self.directory / "original-install.delta"
        patch_path.write_bytes(self.client.get(selected["url"]).data)
        restored = self.directory / "original-install-restored.apk"
        apply_apk_delta(self.directory / "one.apk", patch_path, restored, native["payload"]["apk"]["sha256"])
        self.assertEqual(restored.read_bytes(), (self.directory / "native-change.apk").read_bytes())

    def test_legacy_three_base_state_recovers_earlier_installed_native_lineage(self):
        first = self.publish()
        recent = []
        for index in range(5):
            recent.append(self.publish(f"legacy-hot-{index}.apk", code=f"print('legacy hot {index}')\n".encode()))
        # Existing servers retained only three recent releases in `bases`, but
        # still have immutable APKs in releases. Upgrading must recover them.
        state = json.loads(self.publisher.state_path.read_text())
        state["bases"] = [item["payload"]["release_id"] for item in reversed(recent[-3:])]
        self.publisher.state_path.write_bytes(canonical_json(state))
        restarted = server.HybridPublisher(self.update_dir, self.private, self.public_key)
        target = restarted.publish(self.make_apk("after-server-upgrade.apk", native=b"new native"), "new")
        self.assertIn(first["payload"]["apk"]["sha256"],
                      {item["from_sha256"] for item in target["payload"]["deltas"]})

    def test_legacy_three_channels_external_urls_and_new_mobile_artifact(self):
        entries = {"desktop": {"display_version": "PC", "release_id": "desktop-old", "enabled": True,
                               "download_url": "https://example.invalid/desktop.exe"},
                   "mobile": {}, "server": {"display_version": "服务器", "release_id": "server-old",
                                            "enabled": True, "download_url": "https://example.invalid/server.exe"}}
        legacy_app = Flask("legacy-tests")
        legacy_app.testing = True
        legacy_app.test_client_class = ClosingFlaskClient
        env = load_legacy_functions(legacy_app, self.publisher, self.update_dir, entries)
        client = legacy_app.test_client()
        self.assertEqual(client.get("/api/download_update?channel=server").headers["Location"],
                         "https://example.invalid/server.exe")
        self.assertTrue(client.get("/api/check_update?channel=pc&current_version=older").json["update_available"])
        self.assertFalse(client.get("/api/check_update?channel=pc&release_tracking=1&installed_release=desktop-old").json["update_available"])
        old_desktop = copy.deepcopy(entries["desktop"])
        old_server = copy.deepcopy(entries["server"])
        apk = self.make_apk("one.apk")
        message = env["perform_update_publication"]("mobile", "手机版", "notes", "", str(apk), True)
        self.assertIn("不代表手机已安装", message)
        self.assertEqual(entries["desktop"], old_desktop)
        self.assertEqual(entries["server"], old_server)
        self.assertTrue(entries["mobile"]["bundle_fingerprint"])
        self.assertTrue(client.get("/api/check_update?channel=mobile").json["hybrid_available"])
        self.assertEqual(client.get("/api/download_update?channel=mobile").data, apk.read_bytes())
        self.assertEqual(client.get("/api/download_update?channel=mobile&release_id=stale").status_code, 409)
        env["perform_update_publication"]("mobile", "外链版", "", "https://example.invalid/phone.apk", "", False)
        self.assertFalse(self.publisher.latest_manifest()["payload"]["enabled"])
        self.assertIs(self.publisher.latest_manifest()["payload"]["legacy_fallback"], True)
        self.assertEqual(client.get("/api/download_update?channel=mobile").status_code, 302)

    def test_automatic_url_publication_uses_uploaded_apk_pipeline_and_cleans_source(self):
        self.publish()
        entries = {"mobile": {}, "desktop": {}, "server": {}}
        app = Flask("automatic-url-publication")
        env = load_legacy_functions(app, self.publisher, self.update_dir, entries)
        target = self.make_apk("download-target.apk", native=b"new native")
        source = io.BytesIO(target.read_bytes())
        source.status, source.headers = 200, {"Content-Length": str(target.stat().st_size)}
        source.geturl = lambda: "https://example.invalid/release.apk"
        with patch.object(server.urllib.request, "urlopen", return_value=source):
            env["perform_update_publication"]("mobile", "2.0", "", source.geturl(), "", True)
        payload = self.publisher.latest_manifest()["payload"]
        self.assertTrue(payload["enabled"])
        self.assertTrue(payload["deltas"])
        self.assertTrue(entries["mobile"]["hybrid_release_id"])
        self.assertEqual(list(self.publisher.directory.glob(".remote-apk-*")), [])

    def test_incomplete_url_download_preserves_the_current_release(self):
        original = self.publish()
        source = io.BytesIO(b"partial")
        source.status, source.headers = 200, {"Content-Length": "1000"}
        source.geturl = lambda: "https://example.invalid/release.apk"
        with patch.object(server.urllib.request, "urlopen", return_value=source):
            with self.assertRaises(server.UpdatePublicationError):
                with self.publisher.download_apk(source.geturl()):
                    self.fail("Incomplete URL must not enter publication")
        self.assertEqual(self.publisher.latest_manifest(), original)
        self.assertEqual(list(self.publisher.directory.glob(".remote-apk-*")), [])


if __name__ == "__main__":
    unittest.main()
