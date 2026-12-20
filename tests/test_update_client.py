# 测试阅读说明：本文件覆盖“手机更新下载、应用及回退”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline client/publisher interoperability; all fixture data lives on D:."""
import base64
import copy
import gzip
import hashlib
import io
import json
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import zipfile

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives import hashes
from jimi_update_client import (FullApkFallbackRequired, HybridUpdateClient,
                                UpdateError, atomic_json, validate_payload)
from jimi_update_protocol import canonical_json, key_id, sha256_file
from jimi_update_server import HybridPublisher
from jimi_update_boot import confirm_started, select_slot


class Response(io.BytesIO):
    def __init__(self, data, url, status=200, headers=None):
        super().__init__(data)
        self.url, self.status, self.headers = url, status, headers or {}


class Fixture:
    def __init__(self, directory, key):
        self.directory, self.key = Path(directory), key
        self.public = {"n": format(key.public_key().public_numbers().n, "x"), "e": 65537}
        private = self.directory / "private.pem"
        private.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                            serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.publisher = HybridPublisher(self.directory / "updates", private, self.public)
        self.calls = []
        self.bad_urls = set()
        self.ignore_range = False
        self.force_range = None
        self.engine = HybridUpdateClient(self.directory / "data", "https://fixture.invalid", self.public, opener=self.open)

    def make_apk(self, name, code=b"MARKER='one'\n", native=b"native one", core=b"# immutable\n", assets=None):
        bundle = io.BytesIO()
        with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("jimitalk_phone.py", code)
            archive.writestr("jimi_fixture.py", b"VALUE='helper'\n")
            archive.writestr("pyproject.toml", b"[project]\nname='fixture'\nversion='1.0'\ndependencies=['flet==0.86.5']\n")
            for module in ("jimi_update_boot.py", "jimi_update_client.py", "jimi_update_protocol.py"):
                archive.writestr(module, core)
            archive.writestr("jimi_update_trust.json", canonical_json(self.public))
            for path, value in (assets or {"assets/data.txt": b"same asset"}).items():
                archive.writestr(path, value)
        path = self.directory / name
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("assets/app.zip", bundle.getvalue())
            archive.writestr("lib/arm64-v8a/libpython.so", random.Random(71).randbytes(128 * 1024))
            archive.writestr("classes.dex", native)
            archive.writestr("AndroidManifest.xml", b"manifest fixture")
        return path

    def setup(self, **kwargs):
        old = self.make_apk("old.apk")
        self.publisher.publish(old, "旧发布")
        self.engine.set_runtime(old)
        new = self.make_apk("new.apk", code=b"MARKER='new'\n" * 50, **kwargs)
        envelope = self.publisher.publish(new, "任意显示名字，不是APP_VERSION")
        return old, new, envelope

    def sign(self, payload):
        return {"payload": payload, "key_id": key_id(self.public), "signature": base64.b64encode(
            self.key.sign(canonical_json(payload), padding.PKCS1v15(), hashes.SHA256())).decode("ascii")}

    def open(self, request, timeout=None):
        self.calls.append((request.full_url, dict(request.headers)))
        path = request.full_url.removeprefix("https://fixture.invalid")
        if path == "/api/mobile_update/manifest":
            envelope = self.publisher.latest_manifest()
            if envelope is None:
                raise urllib.error.HTTPError(request.full_url, 404, "none", {}, None)
            return Response(canonical_json(envelope), request.full_url)
        parts = path.rsplit("/", 2)
        target = self.publisher.artifact_path(parts[-2], parts[-1])
        if target is None:
            raise urllib.error.HTTPError(request.full_url, 404, "none", {}, None)
        data = target.read_bytes()
        if path in self.bad_urls:
            data = b"X" * len(data)
        ranged = request.get_header("Range")
        if ranged and not self.ignore_range:
            offset = int(ranged[6:-1])
            header = self.force_range or f"bytes {offset}-{len(data)-1}/{len(data)}"
            return Response(data[offset:], request.full_url, 206, {"Content-Range": header})
        return Response(data, request.full_url)


class UpdateClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="jimi-client-", dir=REPOSITORY.anchor)
        self.addCleanup(self.temp.cleanup)
        self.f = Fixture(self.temp.name, self.key)

    def test_only_changed_hot_files_are_downloaded_and_not_yet_active(self):
        old, new, envelope = self.f.setup()
        self.f.engine.fetch_manifest()
        record = self.f.engine.stage_hot(envelope)
        requests = [url for url, _ in self.f.calls if "/artifact/" in url]
        self.assertEqual(len(requests), 1)
        self.assertLess(sum(item["wire_size"] for item in envelope["payload"]["hot"]["files"]), new.stat().st_size)
        self.assertNotIn("active", self.f.engine.state())
        self.assertEqual(self.f.engine.state()["pending"], record)
        self.assertTrue(self.f.engine.verify_slot(record))
        self.assertFalse(self.f.engine.is_current(envelope["payload"]))
        entry = select_slot(self.f.engine, self.f.engine.state()["runtime"])
        self.assertEqual(entry.read_bytes(), b"MARKER='new'\n" * 50)
        self.assertTrue(self.f.engine.is_current(envelope["payload"]))

    def test_first_apk_download_uses_compressed_transport_and_restores_original_bytes(self):
        old = self.f.make_apk("installed.apk")
        self.f.engine.set_runtime(old)
        target = self.f.make_apk("target.apk", native=b"compressible native payload" * 20000)
        envelope = self.f.publisher.publish(target, "compressed")
        self.f.engine.fetch_manifest()
        self.f.calls.clear()
        payload = envelope["payload"]
        wire = payload["apk_gzip"]
        plan = self.f.engine.apk_download_plan(payload)
        self.assertEqual(plan, {"kind": "full", "download_size": wire["size"], "apk_size": target.stat().st_size})
        result = self.f.engine.prepare_apk(envelope)
        self.assertEqual(result.read_bytes(), target.read_bytes())
        self.assertEqual([url for url, _ in self.f.calls], ["https://fixture.invalid" + wire["url"]])

    def test_compressed_apk_rejects_wrong_output_and_removes_partial_file(self):
        self.f.engine.set_runtime(self.f.make_apk("installed.apk"))
        target = self.f.make_apk("target.apk", native=b"compressible data" * 30000)
        envelope = self.f.publisher.publish(target, "compressed")
        self.f.engine.fetch_manifest()
        for raw in (b"too short", b"x" * (target.stat().st_size + 1)):
            with self.subTest(size=len(raw)):
                payload = copy.deepcopy(envelope["payload"])
                wire = payload["apk_gzip"]
                artifact = self.f.publisher.artifact_path(payload["release_id"], "install.apk.gz")
                artifact.write_bytes(gzip.compress(raw))
                wire["sha256"], wire["size"] = sha256_file(artifact), artifact.stat().st_size
                signed = self.f.sign(payload)
                # Only the signed descriptor changes; the APK hash is still the original target.
                with self.assertRaises(UpdateError):
                    self.f.engine.prepare_apk(signed)
                self.assertEqual(list((self.f.engine.root / "apk").glob("*.apk")), [])
                self.assertEqual(list((self.f.engine.root / "apk").glob(".jimi-update-*.tmp")), [])

    def test_identical_installed_apk_is_current_even_after_app_data_clear(self):
        _, new, envelope = self.f.setup()
        fresh = HybridUpdateClient(Path(self.temp.name) / "fresh", "https://fixture.invalid", self.f.public)
        fresh.set_runtime(new)
        self.assertTrue(fresh.is_current(envelope["payload"]))

    def test_republished_installed_base_replaces_different_active_hot_code(self):
        base, _, changed = self.f.setup()
        engine = self.f.engine
        engine.stage_hot(engine.fetch_manifest())
        runtime = engine.state()["runtime"]
        activated = select_slot(engine, runtime)
        confirm_started(engine.root.parent)
        self.assertTrue(engine.is_current(changed["payload"]))
        self.assertEqual(activated.read_bytes(), b"MARKER='new'\n" * 50)

        republished = self.f.publisher.publish(base, "恢复原内容")
        checked = engine.fetch_manifest()
        self.assertEqual(checked, republished)
        self.assertFalse(engine.is_current(checked["payload"]))
        self.f.calls.clear()
        engine.stage_hot(checked)
        restored = select_slot(engine, runtime)
        self.assertEqual(restored.read_bytes(), b"MARKER='one'\n")
        self.assertTrue(engine.is_current(checked["payload"]))
        self.assertFalse(any("/artifact/" in url for url, _ in self.f.calls))

    def test_full_only_republication_can_return_to_installed_base_without_download(self):
        base, updated_apk, _ = self.f.setup()
        engine = self.f.engine
        engine.stage_hot(engine.fetch_manifest())
        runtime = engine.state()["runtime"]
        self.assertIsNotNone(select_slot(engine, runtime))
        confirm_started(engine.root.parent)

        full_only = self.f.publisher.publish(updated_apk, "安装完整 APK", allow_hot=False)
        self.assertFalse(engine.is_current(full_only["payload"]))
        release = self.f.publisher.publish(base, "恢复初始安装包", allow_hot=False)
        self.assertEqual(engine.fetch_manifest(), release)
        self.assertFalse(engine.is_current(release["payload"]))
        self.f.calls.clear()
        engine.stage_bundled_if_needed(release)
        self.assertTrue(engine.state().get("pending_base"))
        self.assertIsNone(select_slot(engine, runtime))
        self.assertTrue(engine.is_current(release["payload"]))
        self.assertFalse(any("/artifact/" in url for url, _ in self.f.calls))

    def test_oversized_legacy_app_member_can_upgrade_without_hot_execution(self):
        old = self.f.make_apk("legacy-cache.apk", assets={
            "extensions/glass/build/test-cache.dill": b"cache" * 1024})
        new = self.f.make_apk("clean.apk", code=b"MARKER='clean'\n")
        self.f.publisher.publish(self.f.make_apk("clean-base.apk"), "baseline")
        envelope = self.f.publisher.publish(new, "clean")
        # Small fixture limit exercises the actual nested-archive rejection.
        # The production 32-MiB limit is intentionally unchanged.
        with patch("jimi_update_protocol.MAX_FILE_SIZE", 2048):
            runtime = self.f.engine.set_runtime(old)
        self.assertEqual(runtime["inventory_mode"], "apk_only")
        self.assertIn("Archive member exceeds size limit", runtime["inventory_error"])
        self.assertEqual(runtime["sha256"], sha256_file(old))
        self.assertFalse(self.f.engine.can_hot_update(envelope["payload"]))
        self.assertFalse(self.f.engine.is_current(envelope["payload"]))
        with self.assertRaises(UpdateError):
            self.f.engine.stage_hot(envelope)
        checked = self.f.engine.fetch_manifest()
        downloaded = self.f.engine.prepare_apk(checked)
        self.assertEqual(downloaded.read_bytes(), new.read_bytes())
        self.f.engine.set_runtime(new)
        self.assertTrue(self.f.engine.can_hot_update(envelope["payload"]))
        self.assertTrue(self.f.engine.is_current(envelope["payload"]))
        self.assertNotIn("inventory_mode", self.f.engine.state()["runtime"])

    def test_unknown_inventory_still_recognizes_identical_apk_and_retires_slots(self):
        _, new, envelope = self.f.setup()
        self.f.engine.set_runtime(new)
        state = self.f.engine.state()
        state.update(active={"slot": "old"}, pending={"slot": "pending"},
                     previous={"slot": "previous"}, launched={"slot": "launched"})
        self.f.engine._save(state)
        with patch("jimi_update_client.apk_inventory", side_effect=ValueError("Unsupported APK layout")):
            self.f.engine.set_runtime(new)
        self.assertTrue(self.f.engine.is_current(envelope["payload"]))
        self.assertFalse(self.f.engine.can_hot_update(envelope["payload"]))
        self.assertTrue(all(name not in self.f.engine.state()
                            for name in ("active", "pending", "previous", "launched")))
        invalid = copy.deepcopy(envelope)
        invalid["payload"]["apk"]["sha256"] = "f" * 64
        with self.assertRaises(ValueError):
            self.f.engine.prepare_apk(invalid)

    def test_runtime_fallback_keeps_file_size_and_io_errors_enforced(self):
        old = self.f.make_apk("installed.apk")
        with patch("jimi_update_client.apk_inventory", side_effect=ValueError("Unsupported layout")), \
                patch("jimi_update_client.MAX_APK", 1024):
            with self.assertRaises(UpdateError):
                self.f.engine.set_runtime(old)
        with self.assertRaises(OSError):
            self.f.engine.set_runtime(self.f.directory / "missing.apk")
        self.assertNotIn("runtime", self.f.engine.state())

    def test_changed_core_requires_apk_and_delta_is_exact(self):
        old, new, envelope = self.f.setup(core=b"# core v2\n")
        self.assertFalse(self.f.engine.can_hot_update(envelope["payload"]))
        self.assertTrue(envelope["payload"]["deltas"])
        result = self.f.engine.prepare_apk(envelope)
        self.assertEqual(result.read_bytes(), new.read_bytes())
        urls = [url for url, _ in self.f.calls]
        self.assertIn(envelope["payload"]["deltas"][0]["url"], urls[0])
        self.assertFalse(any(url.endswith(".apk") for url in urls))
        self.assertEqual(old.read_bytes(), (self.f.directory / "old.apk").read_bytes())

    def test_bad_delta_download_falls_back_to_full_only_with_explicit_consent(self):
        _, new, envelope = self.f.setup(native=b"native changed")
        self.f.bad_urls.add(envelope["payload"]["deltas"][0]["url"])
        result = self.f.engine.prepare_apk(envelope, allow_full_fallback=True)
        self.assertEqual(sha256_file(result), sha256_file(new))
        self.assertEqual(len(self.f.calls), 2)

    def test_corrupt_patch_does_not_silently_download_a_full_apk(self):
        _, _, envelope = self.f.setup(native=b"native changed")
        payload = envelope["payload"]
        self.f.bad_urls.add(payload["deltas"][0]["url"])
        with self.assertRaises(FullApkFallbackRequired) as caught:
            self.f.engine.prepare_apk(envelope)
        self.assertEqual(caught.exception.apk_size, payload["apk"]["size"])
        self.assertIn("确认", str(caught.exception))
        self.assertFalse(any(url.endswith(".apk") for url, _ in self.f.calls))
        self.assertFalse((self.f.engine.root / "apk" / (payload["apk"]["sha256"] + ".apk")).exists())
        self.assertNotIn("prepared_apk_sha", self.f.engine.state())

    def test_temporary_patch_network_error_requires_confirmation_instead_of_full_download(self):
        _, _, envelope = self.f.setup(native=b"native changed")
        original = self.f.engine.opener
        patch_url = "https://fixture.invalid" + envelope["payload"]["deltas"][0]["url"]
        attempted = []
        def intermittent(request, timeout=None):
            attempted.append(request.full_url)
            if request.full_url == patch_url:
                raise urllib.error.URLError("temporary connection loss")
            return original(request, timeout=timeout)
        self.f.engine.opener = intermittent
        with self.assertRaises(FullApkFallbackRequired):
            self.f.engine.prepare_apk(envelope)
        self.assertEqual(attempted, [patch_url])
        self.assertFalse(any(url.endswith(".apk") for url, _ in self.f.calls))

    def test_confirmation_can_resume_with_the_same_authenticated_release(self):
        _, new, envelope = self.f.setup(native=b"native changed")
        self.f.bad_urls.add(envelope["payload"]["deltas"][0]["url"])
        with self.assertRaises(FullApkFallbackRequired):
            self.f.engine.prepare_apk(envelope)
        self.assertFalse(any(url.endswith(".apk") for url, _ in self.f.calls))
        output = self.f.engine.prepare_apk(envelope, allow_full_fallback=True)
        self.assertEqual(output.read_bytes(), new.read_bytes())
        self.assertEqual(self.f.engine.state()["prepared_apk_sha"], envelope["payload"]["apk"]["sha256"])
        self.assertEqual(sum(url.endswith(".apk") for url, _ in self.f.calls), 1)

    def test_missing_matching_baseline_file_requires_confirmation(self):
        _, _, envelope = self.f.setup(native=b"native changed")
        state = self.f.engine.state()
        state["runtime"].pop("source_path")
        self.f.engine._save(state)
        self.assertEqual(self.f.engine.apk_download_plan(envelope["payload"])["kind"], "delta")
        with self.assertRaises(FullApkFallbackRequired):
            self.f.engine.prepare_apk(envelope)
        self.assertEqual(self.f.calls, [])

    def test_no_compatible_delta_is_an_explicit_full_download_plan(self):
        _, new, envelope = self.f.setup(native=b"native changed")
        payload = copy.deepcopy(envelope["payload"])
        for item in payload.get("deltas", []) + payload.get("deltas_v2", []):
            item["from_sha256"] = "f" * 64
        envelope = self.f.sign(payload)
        self.assertEqual(self.f.engine.apk_download_plan(payload), {
            "kind": "full", "download_size": payload["apk"]["size"], "apk_size": payload["apk"]["size"]})
        output = self.f.engine.prepare_apk(envelope)
        self.assertEqual(output.read_bytes(), new.read_bytes())
        self.assertEqual([url for url, _ in self.f.calls], ["https://fixture.invalid" + payload["apk"]["url"]])

    def test_missing_runtime_has_a_full_plan_not_an_unusable_patch_plan(self):
        _, new, envelope = self.f.setup(native=b"native changed")
        state = self.f.engine.state()
        state.pop("runtime")
        self.f.engine._save(state)
        plan = self.f.engine.apk_download_plan(envelope["payload"])
        self.assertEqual(plan["kind"], "full")
        self.assertEqual(plan["download_size"], new.stat().st_size)
        output = self.f.engine.prepare_apk(envelope)
        self.assertEqual(output.read_bytes(), new.read_bytes())

    def test_cancellation_during_a_bad_patch_never_prompts_or_downloads_full(self):
        _, _, envelope = self.f.setup(native=b"native changed")
        def cancelled(*args, **kwargs):
            self.f.engine.cancel.set()
            raise urllib.error.URLError("cancelled")
        with patch.object(self.f.engine, "_download", side_effect=cancelled) as download:
            with self.assertRaises(UpdateError) as caught:
                self.f.engine.prepare_apk(envelope, allow_full_fallback=True)
        self.assertNotIsInstance(caught.exception, FullApkFallbackRequired)
        self.assertIn("暂停", str(caught.exception))
        self.assertEqual(download.call_count, 1)

    def test_superseded_patch_never_prompts_or_downloads_full(self):
        _, _, envelope = self.f.setup(native=b"native changed")
        def superseded(*args, **kwargs):
            state = self.f.engine.state()
            state["current_release_id"] = "1" * 32
            self.f.engine._save(state)
            raise urllib.error.URLError("connection loss")
        with patch.object(self.f.engine, "_download", side_effect=superseded) as download:
            with self.assertRaises(UpdateError) as caught:
                self.f.engine.prepare_apk(envelope, allow_full_fallback=True)
        self.assertNotIsInstance(caught.exception, FullApkFallbackRequired)
        self.assertEqual(download.call_count, 1)

    def residual_release(self):
        native = random.Random(171).randbytes(1024 * 1024)
        changed = bytearray(native)
        for index in range(31, len(changed), 64):
            changed[index] ^= 0x11
        assets = {"assets/unchanged.dat": random.Random(172).randbytes(2 * 1024 * 1024)}
        old = self.f.make_apk("residual-old.apk", native=native, assets=assets)
        self.f.publisher.publish(old, "installed")
        self.f.engine.set_runtime(old)
        new = self.f.make_apk("residual-new.apk", native=bytes(changed), assets=assets)
        envelope = self.f.publisher.publish(new, "changed native")
        self.assertEqual(len(envelope["payload"]["deltas"]), 1)
        self.assertEqual(len(envelope["payload"]["deltas_v2"]), 1)
        return new, envelope

    def test_native_residual_is_preferred_by_size_and_served_as_signed_artifact(self):
        new, envelope = self.residual_release()
        residual = envelope["payload"]["deltas_v2"][0]
        legacy = envelope["payload"]["deltas"][0]
        self.assertLess(residual["size"], legacy["size"] * 0.15)
        self.assertEqual(self.f.engine.apk_download_plan(envelope["payload"]), {
            "kind": "delta", "download_size": residual["size"],
            "apk_size": envelope["payload"]["apk"]["size"]})
        restored = self.f.engine.prepare_apk(envelope)
        self.assertEqual(restored.read_bytes(), new.read_bytes())
        self.assertEqual([url for url, _ in self.f.calls], ["https://fixture.invalid" + residual["url"]])

    def test_corrupt_residual_tries_compatible_patch_before_full_apk(self):
        new, envelope = self.residual_release()
        residual = envelope["payload"]["deltas_v2"][0]
        legacy = envelope["payload"]["deltas"][0]
        self.f.bad_urls.add(residual["url"])
        restored = self.f.engine.prepare_apk(envelope)
        self.assertEqual(restored.read_bytes(), new.read_bytes())
        self.assertEqual([url for url, _ in self.f.calls],
                         ["https://fixture.invalid" + residual["url"], "https://fixture.invalid" + legacy["url"]])

    def test_invalid_residual_descriptor_is_rejected_before_network(self):
        _, envelope = self.residual_release()
        payload = envelope["payload"]
        for field, value in (("from_sha256", "invalid"), ("to_sha256", "0" * 64),
                             ("output_size", payload["apk"]["size"] + 1), ("size", 0),
                             ("url", "https://external.invalid/untrusted.delta")):
            changed = copy.deepcopy(payload)
            changed["deltas_v2"][0][field] = value
            with self.subTest(field=field), self.assertRaises(UpdateError):
                self.f.engine.prepare_apk(self.f.sign(changed))
        for value in ({}, [payload["deltas_v2"][0]] * 9):
            changed = copy.deepcopy(payload)
            changed["deltas_v2"] = value
            with self.assertRaises(UpdateError):
                self.f.engine.prepare_apk(self.f.sign(changed))
        self.assertEqual(self.f.calls, [])

    def test_resume_range_and_200_reset_never_append_wrong_content(self):
        for ignore in (False, True):
            with self.subTest(ignore=ignore):
                _, new, envelope = self.f.setup(native=b"changed native")
                descriptor = envelope["payload"]["apk"]
                folder = self.f.engine.root / "apk"
                folder.mkdir(exist_ok=True)
                part = folder / (descriptor["sha256"] + ".part")
                part.write_bytes(new.read_bytes()[:87])
                self.f.ignore_range = ignore
                output = self.f.engine._download(descriptor, folder / "result.apk")
                self.assertEqual(output.read_bytes(), new.read_bytes())
                output.unlink()

    def test_invalid_range_rejected_without_committing_output(self):
        _, new, envelope = self.f.setup(native=b"changed")
        folder = self.f.engine.root / "apk"
        folder.mkdir()
        descriptor = envelope["payload"]["apk"]
        (folder / (descriptor["sha256"] + ".part")).write_bytes(new.read_bytes()[:5])
        self.f.force_range = "bytes 0-3/4"
        with self.assertRaises(UpdateError):
            self.f.engine._download(descriptor, folder / "result.apk")
        self.assertFalse((folder / "result.apk").exists())

    def test_bad_signature_never_falls_back_to_unsigned_download(self):
        self.f.setup()
        envelope = self.f.publisher.latest_manifest()
        envelope["payload"]["notes"] = "tampered"
        with patch.object(self.f.publisher, "latest_manifest", return_value=envelope):
            with self.assertRaises(UpdateError):
                self.f.engine.fetch_manifest()
        self.assertNotIn("pending", self.f.engine.state())

    def test_withdraw_clears_pending_and_download_race_cannot_restore_it(self):
        _, _, envelope = self.f.setup()
        original = self.f.engine._download
        def withdraw(*args, **kwargs):
            result = original(*args, **kwargs)
            self.f.publisher.withdraw()
            self.f.engine.fetch_manifest()
            return result
        with patch.object(self.f.engine, "_download", side_effect=withdraw):
            with self.assertRaises(UpdateError):
                self.f.engine.stage_hot(envelope)
        self.assertNotIn("pending", self.f.engine.state())

    def test_server_withdrawal_during_transfer_needs_no_second_phone_checker(self):
        _, _, published = self.f.setup()
        engine = self.f.engine
        self.assertEqual(engine.fetch_manifest(), published)
        download = engine._download

        def withdraw_at_server(*args, **kwargs):
            path = download(*args, **kwargs)
            self.f.publisher.withdraw()
            return path

        with patch.object(engine, "_download", side_effect=withdraw_at_server):
            with self.assertRaisesRegex(UpdateError, "发布已改变"):
                engine.stage_hot(published)
        self.assertNotIn("pending", engine.state())
        self.assertEqual(engine.state()["current_release_id"], "")

    def test_corrupt_hot_download_never_commits_and_chat_data_untouched(self):
        _, _, envelope = self.f.setup()
        user_file = self.f.engine.root.parent / "chats.json"
        user_file.write_text("saved messages", encoding="utf-8")
        changed = next(i for i in envelope["payload"]["hot"]["files"] if i["path"] == "jimitalk_phone.py")
        self.f.bad_urls.add(changed["url"])
        with self.assertRaises(UpdateError):
            self.f.engine.stage_hot(envelope)
        self.assertNotIn("pending", self.f.engine.state())
        self.assertEqual(user_file.read_text(), "saved messages")
        self.assertFalse(list((self.f.engine.root / "releases").glob(".stage-*")))

    def test_zero_byte_hot_asset_supported(self):
        self.f.setup(assets={"assets/empty.txt": b""})
        envelope = self.f.engine.fetch_manifest()
        record = self.f.engine.stage_hot(envelope)
        self.assertTrue(self.f.engine.verify_slot(record))

    def test_empty_download_repairs_stale_cache_without_network(self):
        target = self.f.engine.root / "cached-empty"
        target.write_bytes(b"stale")
        descriptor = {"size": 0, "sha256": hashlib.sha256(b"").hexdigest(),
                      "url": "/api/mobile_update/artifact/" + "a" * 32 + "/empty"}
        self.assertEqual(self.f.engine._download(descriptor, target).read_bytes(), b"")
        self.assertEqual(self.f.calls, [])

    def test_manifest_and_range_retry_close_http_error_bodies(self):
        body = io.BytesIO(b"not published")
        url = "https://fixture.invalid/api/mobile_update/manifest"
        with patch.object(self.f.engine, "opener", side_effect=urllib.error.HTTPError(url, 404, "", {}, body)):
            self.assertIsNone(self.f.engine.fetch_manifest())
        self.assertTrue(body.closed)

        _, apk, envelope = self.f.setup(native=b"new native")
        descriptor = envelope["payload"]["apk"]
        part = self.f.engine.root / (descriptor["sha256"] + ".part")
        part.write_bytes(apk.read_bytes()[:4])
        body = io.BytesIO(b"range unavailable")
        def open_artifact(request, timeout):
            if request.has_header("Range"):
                raise urllib.error.HTTPError(request.full_url, 416, "", {}, body)
            self.assertTrue(body.closed)
            return self.f.open(request, timeout)
        with patch.object(self.f.engine, "opener", side_effect=open_artifact):
            target = self.f.engine._download(descriptor, self.f.engine.root / "repaired.apk")
        self.assertEqual(target.read_bytes(), apk.read_bytes())

    def test_extra_importable_file_and_tampered_file_invalidate_slot(self):
        _, _, envelope = self.f.setup()
        record = self.f.engine.stage_hot(envelope)
        folder = self.f.engine.root / "releases" / record["slot"]
        extra = folder / "evil.py"
        extra.write_text("evil=1")
        self.assertIsNone(self.f.engine.verify_slot(record))
        extra.unlink()
        (folder / "jimitalk_phone.py").write_text("changed")
        self.assertIsNone(self.f.engine.verify_slot(record))

    def test_cancel_and_signed_withdrawal_block_an_old_download(self):
        _, _, old = self.f.setup()
        self.f.engine.cancel.set()
        with self.assertRaises(UpdateError):
            self.f.engine.stage_hot(old)
        self.f.engine.cancel.clear()
        self.f.engine.fetch_manifest()
        self.f.engine.stage_hot(old)
        self.assertIn("pending", self.f.engine.state())
        cancellation = self.f.publisher.withdraw()
        self.assertEqual(self.f.engine.fetch_manifest(), cancellation)
        self.assertNotIn("pending", self.f.engine.state())
        self.assertEqual(self.f.engine.state()["current_release_id"], "")
        with self.assertRaises(UpdateError):
            self.f.engine.stage_hot(old)

    def test_install_notice_requires_actual_hash_and_is_once(self):
        old, new, envelope = self.f.setup()
        self.f.engine.record_install_request(envelope["payload"]["apk"]["sha256"])
        self.f.engine.set_runtime(old)
        self.assertEqual(self.f.engine.consume_notice(), "")
        self.f.engine.set_runtime(new)
        self.assertEqual(self.f.engine.consume_notice(), "更新已完成")
        self.assertEqual(self.f.engine.consume_notice(), "")
        state = self.f.engine.state()
        state["notice"] = "rollback"
        self.f.engine._save(state)
        self.assertEqual(self.f.engine.consume_notice(), "")
        self.assertEqual(self.f.engine.state()["notice"], "rollback")

    def test_unsafe_hot_paths_and_metadata_are_rejected(self):
        _, _, envelope = self.f.setup()
        for name in ("../x.py", "jimi_update_boot.py", "assets/run.js", "assets/.hidden.py", "C:/x.py"):
            payload = copy.deepcopy(envelope["payload"])
            payload["hot"]["files"][0]["path"] = name
            with self.subTest(name=name), self.assertRaises(UpdateError):
                validate_payload(payload)
        payload = copy.deepcopy(envelope["payload"])
        payload["hot"]["id"] = "0" * 64
        with self.assertRaises(UpdateError):
            validate_payload(payload)

    def test_cache_cleanup_is_bounded_and_never_removes_user_files(self):
        _, _, envelope = self.f.setup()
        user = self.f.engine.root.parent / "chats.json"
        user.write_text("mine")
        folder = self.f.engine.root / "apk"
        folder.mkdir()
        for value in ("1", "2", "3"):
            (folder / (value * 64 + ".apk")).write_bytes(value.encode())
        unrelated = folder / "notes.txt"
        unrelated.write_text("keep")
        self.f.engine.stage_hot(envelope)
        # Untracked old installers are disposable; the exact prepared/requested
        # package is retained instead of two arbitrary APKs indefinitely.
        self.assertEqual(len(list(folder.glob("*.apk"))), 0)
        self.assertEqual(user.read_text(), "mine")
        self.assertTrue(unrelated.exists())

    def test_download_never_follows_cache_parent_symlink(self):
        _, _, envelope = self.f.setup(native=b"changed")
        outside = self.f.directory / "outside"
        outside.mkdir()
        alias = self.f.engine.root / "apk"
        try:
            alias.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        self.addCleanup(lambda: alias.unlink(missing_ok=True))
        with self.assertRaises(UpdateError):
            self.f.engine._download(envelope["payload"]["apk"], alias / "update.apk")
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
