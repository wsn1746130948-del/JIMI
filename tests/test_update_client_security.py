# 测试阅读说明：本文件覆盖“手机更新信任锚、签名和文件边界”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline client/bootstrap regressions using D: fixtures and an injected opener.

No Flet app, real Android package, production server, or network is started.
"""
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import py_compile
import sys
import tempfile
import threading
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import jimi_update_boot as boot
import jimi_update_client as client
import jimi_update_protocol as protocol
from test_update_protocol import _PUBLIC, app_files, make_apk, signed


class Response(io.BytesIO):
    def __init__(self, data, url, status=200, headers=None, before_read=None):
        super().__init__(data)
        self.url, self.status, self.headers = url, status, headers or {}
        self.before_read = before_read

    def read(self, size=-1):
        if self.before_read:
            callback, self.before_read = self.before_read, None
            callback()
        return super().read(size)


class ClientSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="jimi-client-security-", dir="D:/" if os.name == "nt" else None)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.responses, self.requests, self.on_read = {}, [], None
        self.engine = client.HybridUpdateClient(self.root / "storage", "https://updates.example.invalid", _PUBLIC, opener=self.open)
        self.base = self.root / "base.apk"
        make_apk(self.base)
        self.runtime = self.engine.set_runtime(self.base)

    def open(self, request, timeout):
        self.requests.append(request)
        relative = request.full_url.removeprefix(self.engine.server_url)
        value = self.responses[relative]
        if isinstance(value, Response):
            return value
        return Response(value, request.full_url, before_read=self.on_read)

    def envelope(self, code=b"SECURITY_RESULT = 'verified source'\n", *, sequence=1, release="1" * 32, additions=None, entry="jimitalk_phone.py"):
        files = app_files()
        files.pop("jimitalk_phone.py")
        files[entry] = code
        if additions:
            files.update(additions)
        target = self.root / (release + ".apk")
        make_apk(target, files)
        inventory = protocol.apk_inventory(target)
        descriptors = []
        for index, (name, value) in enumerate(inventory["files"].items()):
            url = f"/api/mobile_update/artifact/{release}/{index}.bin"
            self.responses[url] = value["data"]
            descriptors.append({"path": name, "url": url, "sha256": value["sha256"], "size": value["size"],
                                "wire_sha256": value["sha256"], "wire_size": value["size"], "encoding": "identity"})
        payload = {"schema": 1, "sequence": sequence, "enabled": True, "release_id": release,
                   "native_id": inventory["native_id"],
                   "apk": {"sha256": inventory["sha256"], "size": inventory["size"],
                           "url": f"/api/mobile_update/artifact/{release}/full.apk",
                           "bundle_fingerprint": inventory["bundle_fingerprint"]},
                   "hot": {"id": inventory["bundle_fingerprint"], "entry": entry, "files": descriptors}, "deltas": []}
        return signed(payload)

    def dispatch(self):
        root = self.root / "storage"
        main = types.ModuleType("__main__")
        with (patch.object(boot, "storage_root", return_value=root),
              patch.object(boot, "public_key", return_value=_PUBLIC),
              patch.object(boot, "_current_runtime", return_value=self.runtime),
              patch.object(boot, "_ENGINE", None), patch.object(boot, "_DISPATCHING", False),
              patch.dict(sys.modules, {"__main__": main})):
            result = boot.dispatch_if_active(self.base)
        return result, main

    def test_old_install_path_cannot_be_inherited_when_old_apk_still_exists(self):
        old = "/data/app/~~old/com.flet.jimi-old/base.apk"
        stamp = [old, 100, 123456, 77]
        state = {"runtime": {"source_path": old, "stamp": stamp, "sha256": "a" * 64}}
        with (patch.object(boot.sys, "platform", "android"),
              patch.object(boot, "Path", PurePosixPath),
              patch.object(client, "runtime_stamp", return_value=stamp),
              patch.dict(os.environ, {"ANDROID_NATIVE_LIBRARY_DIR": "/data/app/~~new/com.flet.jimi-new/lib/arm64",
                                      "ANDROID_APK_NATIVE_PREFIX": ""})):
            self.assertIsNone(boot._current_runtime(state))

    def test_current_install_native_directory_allows_verified_stamp(self):
        folder = "/data/app/~~current/com.flet.jimi-current"
        source = folder + "/base.apk"
        stamp = [source, 100, 123456, 77]
        state = {"runtime": {"source_path": source, "stamp": stamp, "sha256": "a" * 64}}
        with (patch.object(boot.sys, "platform", "android"),
              patch.object(boot, "Path", PurePosixPath),
              patch.object(client, "runtime_stamp", return_value=stamp),
              patch.dict(os.environ, {"ANDROID_NATIVE_LIBRARY_DIR": folder + "/lib/arm64", "ANDROID_APK_NATIVE_PREFIX": ""})):
            self.assertEqual(boot._current_runtime(state), state["runtime"])
        with (patch.object(boot.sys, "platform", "android"),
              patch.object(boot, "Path", PurePosixPath),
              patch.object(client, "runtime_stamp", return_value=stamp),
              patch.dict(os.environ, {"ANDROID_NATIVE_LIBRARY_DIR": "", "ANDROID_APK_NATIVE_PREFIX": source + "!/lib/arm64-v8a/"})):
            self.assertEqual(boot._current_runtime(state), state["runtime"])

    def test_source_entry_and_helpers_remain_verified_without_generated_cache(self):
        envelope = self.envelope(b"import jimi_security_ui\nSECURITY_RESULT = jimi_security_ui.VALUE\n",
                                 additions={"jimi_security_ui.py": b"VALUE = 'new verified helper'\n"})
        record = self.engine.stage_hot(envelope)
        old_helper = types.ModuleType("jimi_security_ui")
        old_helper.VALUE = "stale cached helper"
        previous_bytecode = sys.dont_write_bytecode
        with patch.dict(sys.modules, {"jimi_security_ui": old_helper}):
            result, main = self.dispatch()
        self.assertTrue(result)
        self.assertEqual(main.SECURITY_RESULT, "new verified helper")
        self.assertEqual(sys.dont_write_bytecode, previous_bytecode)
        folder = self.engine.root / "releases" / record["slot"]
        self.assertFalse(list(folder.rglob("__pycache__")))
        self.assertIsNotNone(self.engine.verify_slot(record))
        self.assertIn("更新已完成", boot.confirm_started(self.root / "storage"))
        self.assertEqual(boot.select_slot(self.engine, self.runtime), folder / envelope["payload"]["hot"]["entry"])

    def test_sourceless_bytecode_entry_loads_in_main_module(self):
        source, bytecode = self.root / "entry.py", self.root / "entry.pyc"
        source.write_bytes(b"SECURITY_RESULT = 'verified bytecode'\n")
        py_compile.compile(str(source), cfile=str(bytecode), doraise=True)
        envelope = self.envelope(bytecode.read_bytes(), entry="jimitalk_phone.pyc")
        record = self.engine.stage_hot(envelope)
        result, main = self.dispatch()
        self.assertTrue(result)
        self.assertEqual(main.SECURITY_RESULT, "verified bytecode")
        self.assertIsNotNone(self.engine.verify_slot(record))

    def test_signed_bad_bytecode_rolls_back_without_crashing_base_start(self):
        envelope = self.envelope(b"BAD!" + b"\0" * 12 + b"not marshal data", entry="jimitalk_phone.pyc")
        record = self.engine.stage_hot(envelope)
        result, main = self.dispatch()
        self.assertFalse(result)
        state = self.engine.state()
        self.assertNotIn("pending", state)
        self.assertIn(record["slot"], state["failed_release_ids"])

    def test_failed_unconfirmed_launch_restores_previous_verified_slot(self):
        first = self.envelope()
        old = self.engine.stage_hot(first)
        self.assertIsNotNone(boot.select_slot(self.engine, self.runtime))
        boot.confirm_started(self.root / "storage")
        second = self.envelope(b"SECURITY_RESULT = 'new unconfirmed'\n", sequence=2, release="2" * 32)
        new = self.engine.stage_hot(second)
        self.assertIsNotNone(boot.select_slot(self.engine, self.runtime))
        selected = boot.select_slot(self.engine, self.runtime)
        self.assertEqual(selected.parent.name, old["slot"])
        self.assertIn(new["slot"], self.engine.state()["failed_release_ids"])
        self.assertNotIn("pending", self.engine.state())

    def test_failed_release_cannot_retry_until_server_publishes_new_batch(self):
        broken = b"if :\n"
        initial = self.envelope(broken)
        url = "/api/mobile_update/manifest"
        self.responses[url] = protocol.canonical_json(initial)
        self.engine.stage_hot(self.engine.fetch_manifest())
        self.assertFalse(self.dispatch()[0])
        with self.assertRaises(client.UpdateError):
            self.engine.stage_hot(self.engine.fetch_manifest())
        self.assertNotIn("pending", self.engine.state())

        retry = self.envelope(broken, release="2" * 32)
        self.assertEqual(retry["payload"]["hot"]["id"], initial["payload"]["hot"]["id"])
        self.responses[url] = protocol.canonical_json(retry)
        pending = self.engine.stage_hot(self.engine.fetch_manifest())
        self.assertEqual(pending["slot"], retry["payload"]["release_id"])
        self.assertTrue(self.engine.verify_slot(pending))
        self.assertIn(initial["payload"]["release_id"], self.engine.state()["failed_release_ids"])

    def test_legacy_failed_fingerprint_protects_offline_until_verified_batch(self):
        current = self.envelope()
        state = self.engine.state()
        state["failed_hot_ids"] = [current["payload"]["hot"]["id"]]
        self.engine._save(state)
        with self.assertRaises(client.UpdateError):
            self.engine.stage_hot(current)
        self.responses["/api/mobile_update/manifest"] = protocol.canonical_json(current)
        pending = self.engine.stage_hot(self.engine.fetch_manifest())
        self.assertEqual(pending["slot"], current["payload"]["release_id"])

    def test_withdrawal_or_newer_manifest_during_download_cannot_commit_stale_slot(self):
        envelope = self.envelope()
        def supersede():
            state = self.engine.state()
            state["current_release_id"] = "2" * 32
            state.pop("pending", None)
            self.engine._save(state)
        self.on_read = supersede
        with self.assertRaises(client.UpdateError):
            self.engine.stage_hot(envelope)
        self.assertNotIn("pending", self.engine.state())
        self.assertEqual(self.engine.state()["current_release_id"], "2" * 32)

    def test_boot_rejects_stale_pending_slot_but_preserves_active_availability(self):
        envelope = self.envelope()
        self.engine.stage_hot(envelope)
        state = self.engine.state()
        state["current_release_id"] = "2" * 32
        self.engine._save(state)
        self.assertIsNone(boot.select_slot(self.engine, self.runtime))
        self.assertNotIn("pending", self.engine.state())

    def test_extra_or_changed_slot_files_are_rejected_before_execution(self):
        envelope = self.envelope()
        record = self.engine.stage_hot(envelope)
        folder = self.engine.root / "releases" / record["slot"]
        self.assertIsNotNone(self.engine.verify_slot(record))
        extra = folder / "jimi_extra.py"
        extra.write_bytes(b"unexpected shadow module")
        self.assertIsNone(self.engine.verify_slot(record))
        extra.unlink()
        (folder / envelope["payload"]["hot"]["entry"]).write_bytes(b"untrusted changed code")
        self.assertIsNone(self.engine.verify_slot(record))
        self.assertIsNone(boot.select_slot(self.engine, self.runtime))

    def test_signed_bad_hot_paths_are_rejected(self):
        envelope = self.envelope()
        for path in ("../outside.py", "jimi_update_boot.py", "assets/evil.py", "assets/nested/CON.txt", "assets/a\\evil.png"):
            changed = copy.deepcopy(envelope["payload"])
            changed["hot"]["files"][0]["path"] = path
            with self.subTest(path=path), self.assertRaises(client.UpdateError):
                self.engine.stage_hot(signed(changed))

    def test_resume_validates_range_and_ignores_200_partial(self):
        data = b"test download bytes" * 20
        digest = hashlib.sha256(data).hexdigest()
        relative = "/api/mobile_update/artifact/" + "3" * 32 + "/download.bin"
        descriptor = {"sha256": digest, "size": len(data), "url": relative}
        destination = self.engine.root / "downloads" / "verified.bin"
        destination.parent.mkdir()
        partial = destination.parent / (digest + ".part")
        partial.write_bytes(data[:19])
        self.responses[relative] = Response(data[19:], self.engine.server_url + relative, 206,
                                            {"Content-Range": f"bytes 19-{len(data) - 1}/{len(data)}"})
        self.assertEqual(self.engine._download(descriptor, destination).read_bytes(), data)
        self.assertEqual(self.requests[-1].get_header("Range"), "bytes=19-")
        destination.unlink()
        partial.write_bytes(b"wrong old partial")
        self.responses[relative] = Response(data, self.engine.server_url + relative, 200)
        self.assertEqual(self.engine._download(descriptor, destination).read_bytes(), data)
        destination.unlink()
        partial.write_bytes(data[:19])
        self.responses[relative] = Response(data[19:], self.engine.server_url + relative, 206, {"Content-Range": "bytes 0-1/2"})
        with self.assertRaises(client.UpdateError):
            self.engine._download(descriptor, destination)
        self.assertFalse(destination.exists())

    def test_invalid_manifest_signature_does_not_replace_current_release(self):
        current = self.envelope()
        manifest_url = "/api/mobile_update/manifest"
        self.responses[manifest_url] = protocol.canonical_json(current)
        self.assertEqual(self.engine.fetch_manifest(), current)
        pending = self.engine.stage_hot(current)
        envelope = self.envelope(release="2" * 32)
        envelope["signature"] = "0" * len(envelope["signature"])
        self.responses[manifest_url] = json.dumps(envelope).encode()
        with self.assertRaises(client.UpdateError):
            self.engine.fetch_manifest()
        self.assertEqual(self.engine.state()["current_release_id"], current["payload"]["release_id"])
        self.assertEqual(self.engine.state()["pending"], pending)

    def test_latest_signed_batches_accept_lower_equal_and_missing_sequence(self):
        state = self.engine.state()
        state["highest_sequence"] = 2**62  # Left by an older installed client.
        self.engine._save(state)
        old = None
        for index, sequence in enumerate((70, 1, 1, None), start=1):
            with self.subTest(index=index, sequence=sequence):
                current = self.envelope(code=f"MARKER = {index}".encode(),
                                        release=str(index) * 32, sequence=sequence)
                if sequence is None:
                    payload = current["payload"].copy()
                    del payload["sequence"]
                    current = signed(payload)
                self.responses["/api/mobile_update/manifest"] = protocol.canonical_json(current)
                self.assertEqual(self.engine.fetch_manifest(), current)
                self.assertEqual(self.engine.state()["current_release_id"], current["payload"]["release_id"])
                if old:
                    self.assertNotIn("pending", self.engine.state())
                    with self.assertRaises(client.UpdateError):
                        self.engine.stage_hot(old)
                pending = self.engine.stage_hot(current)
                self.assertTrue(self.engine.verify_slot(pending))
                requests = len(self.requests)
                self.assertEqual(self.engine.fetch_manifest(), current)
                self.assertEqual(self.engine.state()["pending"], pending)
                self.assertEqual(self.engine.stage_hot(current), pending)
                self.assertEqual(len(self.requests), requests + 1)
                old = current

    def test_overlapping_checks_on_two_instances_leave_the_newer_batch_current(self):
        older = self.envelope(sequence=80)
        newer = self.envelope(release="2" * 32, sequence=1)
        older_opened, finish_older = threading.Event(), threading.Event()
        newer_started, newer_opened = threading.Event(), threading.Event()

        def delayed_response(request, timeout):
            older_opened.set()
            if not finish_older.wait(5):
                raise TimeoutError("old manifest test stalled")
            return Response(protocol.canonical_json(older), request.full_url)

        def current_response(request, timeout):
            newer_opened.set()
            return Response(protocol.canonical_json(newer), request.full_url)

        other = client.HybridUpdateClient(self.root / "storage", self.engine.server_url,
                                          _PUBLIC, opener=current_response)
        self.engine.opener = delayed_response

        def second_check():
            newer_started.set()
            return other.fetch_manifest()

        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(self.engine.fetch_manifest)
            try:
                self.assertTrue(older_opened.wait(5))
                second = workers.submit(second_check)
                self.assertTrue(newer_started.wait(5))
                self.assertFalse(newer_opened.wait(0.1))
            finally:
                finish_older.set()
            self.assertEqual(first.result(timeout=5), older)
            self.assertEqual(second.result(timeout=5), newer)
        self.assertEqual(self.engine.state()["current_release_id"], newer["payload"]["release_id"])


if __name__ == "__main__":
    unittest.main()
