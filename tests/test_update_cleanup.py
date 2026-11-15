# 测试阅读说明：本文件覆盖“下载更新包的保留与回收”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Updater-only cleanup safety, lifecycle retention and byte progress (offline)."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
from cryptography.hazmat.primitives.asymmetric import rsa
import jimi_update_boot as boot
from jimi_update_client import HybridUpdateClient, UpdateError
from test_update_client import Fixture


class UpdateCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="jimi-clean-update-", dir=REPOSITORY.anchor)
        self.addCleanup(self.temp.cleanup)
        self.f = Fixture(self.temp.name, self.key)
        self.engine = self.f.engine
        self.engine._save({})

    def put(self, name, data=b"cache", *, old=False):
        path = self.engine.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if old:
            timestamp = time.time() - 8 * 86400
            os.utime(path, (timestamp, timestamp))
        return path

    def slot(self, digit):
        path = self.put("releases/" + digit * 32 + "/assets/data.txt")
        return path, {"slot": digit * 32}

    def test_manual_progress_is_real_bytes_and_user_records_are_untouched(self):
        files = [self.put("downloads/" + "a" * 64 + ".wire", b"one"),
                 self.put("downloads/" + "b" * 64 + ".part", b"two!!"),
                 self.put("apk/" + "c" * 64 + ".apk", b"old installer")]
        user = self.engine.root.parent / "chats.json"
        user.write_text("offline messages", encoding="utf-8")
        unknown = self.put("apk/my-photo.jpg")
        state = self.put("state.json", b"{}")
        samples = []
        result = self.engine.cleanup_cache(lambda done, total: samples.append((done, total)), manual=True)
        expected = sum(len(data) for data in (b"one", b"two!!", b"old installer"))
        self.assertEqual(result["freed_bytes"], expected)
        self.assertEqual(result["deleted_files"], 3)
        self.assertEqual(samples[0], (0, expected))
        self.assertEqual(samples[-1], (expected, expected))
        self.assertEqual(sorted(samples), samples)
        self.assertTrue(all(not path.exists() for path in files))
        self.assertEqual(user.read_text(), "offline messages")
        self.assertTrue(unknown.exists())
        self.assertTrue(state.exists())

    def test_auto_keeps_recent_resume_but_manual_clears_it(self):
        recent = self.put("downloads/" + "a" * 64 + ".part")
        stale = self.put("apk/" + "b" * 64 + ".part", old=True)
        self.engine.prune_cache()
        self.assertTrue(recent.exists())
        self.assertFalse(stale.exists())
        self.engine.cleanup_cache(manual=True)
        self.assertFalse(recent.exists())

    def test_active_pending_previous_launched_and_process_slots_are_protected(self):
        paths, records = zip(*(self.slot(digit) for digit in "1234567"))
        self.engine._save({"active": records[0], "pending": records[1], "previous": records[2],
                           "launched": {"record": records[3], "previous": records[4]}})
        self.engine.protect_runtime_slot(records[5])
        self.engine.cleanup_cache(manual=True)
        self.assertTrue(all(path.exists() for path in paths[:6]))
        self.assertFalse(paths[6].exists())

    def test_custom_protected_file_preserves_its_slot_but_not_other_slots(self):
        retained, _ = self.slot("1")
        obsolete, _ = self.slot("2")
        self.engine.cleanup_cache(manual=True, protected_paths=[retained])
        self.assertTrue(retained.exists())
        self.assertFalse(obsolete.exists())

    def test_prepared_and_requested_installer_are_preserved_until_installed(self):
        old, new, envelope = self.f.setup(native=b"new native")
        package = self.engine.prepare_apk(envelope)
        digest = envelope["payload"]["apk"]["sha256"]
        self.assertEqual(self.engine.state()["prepared_apk_sha"], digest)
        self.engine.record_install_request(digest)
        obsolete = self.put("apk/" + "f" * 64 + ".apk")
        self.engine.cleanup_cache(manual=True)
        self.assertTrue(package.exists())
        self.assertFalse(obsolete.exists())
        self.engine.set_runtime(new)
        self.assertFalse(package.exists())
        self.assertTrue(old.exists())
        self.assertTrue(new.exists())
        self.assertNotIn("prepared_apk_sha", self.engine.state())
        self.assertNotIn("requested_apk_sha", self.engine.state())

    def test_new_preparation_retires_old_one_but_not_installer_in_use(self):
        _, _, envelope = self.f.setup(native=b"first new native")
        first = self.engine.prepare_apk(envelope)
        self.engine.record_install_request(first.stem)
        newest = self.f.make_apk("third.apk", native=b"another native")
        third = self.f.publisher.publish(newest, "third")
        second = self.engine.prepare_apk(third)
        self.engine.cleanup_cache(manual=True)
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())
        self.assertEqual(self.engine.state()["prepared_apk_sha"], second.stem)
        self.engine.record_install_request(second.stem)
        self.engine.cleanup_cache(manual=True)
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())

    def test_other_instance_cleanup_skips_entire_inflight_download(self):
        _, _, envelope = self.f.setup(native=b"new native")
        second = HybridUpdateClient(self.engine.root.parent, "http://localhost", self.f.public)
        protected = self.put("downloads/" + "a" * 64 + ".wire")
        entered, release = threading.Event(), threading.Event()
        original = self.engine._prepare_apk
        errors = []

        def delayed(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise AssertionError("test download did not release")
            return original(*args, **kwargs)

        def worker():
            try:
                self.engine.prepare_apk(envelope)
            except Exception as exc:
                errors.append(exc)

        with patch.object(self.engine, "_prepare_apk", side_effect=delayed):
            thread = threading.Thread(target=worker)
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                result = second.cleanup_cache(manual=True)
                self.assertTrue(result["busy"])
                self.assertEqual(result["freed_bytes"], 0)
                self.assertGreater(result["skipped_files"], 0)
                self.assertTrue(protected.exists())
            finally:
                release.set()
                thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertFalse(second.cleanup_cache(manual=True)["busy"])

    def test_failed_operation_releases_lease(self):
        with patch.object(self.engine, "_stage_hot", side_effect=UpdateError("fixture")):
            with self.assertRaises(UpdateError):
                self.engine.stage_hot({})
        obsolete = self.put("downloads/" + "e" * 64 + ".wire")
        self.assertFalse(self.engine.cleanup_cache(manual=True)["busy"])
        self.assertFalse(obsolete.exists())

    def test_abandoned_staging_and_delta_temp_are_removed(self):
        staged = self.put("releases/.stage-abandoned/assets/image.png")
        delta = self.put("apk/.jimi-update-abandoned.tmp")
        self.engine.prune_cache()
        self.assertTrue(staged.exists())
        self.assertTrue(delta.exists())
        self.engine.cleanup_cache(manual=True)
        self.assertFalse(staged.parent.parent.exists())
        self.assertFalse(delta.exists())

    def test_symlinked_cache_cannot_remove_external_data(self):
        outside = Path(self.temp.name) / "external"
        outside.mkdir()
        target = outside / ("a" * 64 + ".wire")
        target.write_bytes(b"never remove")
        link = self.engine.root / "downloads"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        self.addCleanup(lambda: link.unlink(missing_ok=True))
        self.engine.cleanup_cache(manual=True)
        self.assertEqual(target.read_bytes(), b"never remove")

    def test_permission_failure_is_reported_and_other_files_continue(self):
        blocked = self.put("downloads/" + "a" * 64 + ".wire", b"denied")
        removed = self.put("downloads/" + "b" * 64 + ".wire", b"removed")
        original = Path.unlink

        def unlink(path, *args, **kwargs):
            if path == blocked:
                raise PermissionError("test")
            return original(path, *args, **kwargs)

        with patch.object(Path, "unlink", unlink):
            result = self.engine.cleanup_cache(manual=True)
        self.assertEqual(result["failed_files"], 1)
        self.assertEqual(result["freed_bytes"], len(b"removed"))
        self.assertEqual(result["processed_bytes"], result["total_bytes"])
        self.assertTrue(blocked.exists())
        self.assertFalse(removed.exists())

    def test_file_changed_after_scan_is_not_removed(self):
        changed = self.put("downloads/" + "a" * 64 + ".wire", b"old")

        def progress(done, total):
            if done == 0 and total:
                changed.write_bytes(b"new data from another writer")

        result = self.engine.cleanup_cache(progress, manual=True)
        self.assertEqual(result["freed_bytes"], 0)
        self.assertEqual(result["skipped_files"], 1)
        self.assertEqual(changed.read_bytes(), b"new data from another writer")

    def test_successful_boot_prunes_stale_packages_without_new_publication(self):
        self.f.setup()
        orphan = self.put("apk/" + "a" * 64 + ".apk")
        with patch.object(boot, "_ENGINE", self.engine):
            boot.confirm_started(self.engine.root.parent)
        self.assertFalse(orphan.exists())

    def test_invalid_or_missing_state_never_deletes_updater_files(self):
        package = self.put("apk/" + "a" * 64 + ".apk")
        pending, _ = self.slot("1")
        wire = self.put("downloads/" + "b" * 64 + ".wire")
        for raw in (b"corrupt json", b"[]", b"null", b'{"pending":"broken"}',
                    b'{"requested_apk_sha":"broken"}', None):
            with self.subTest(state=raw):
                if raw is None:
                    self.engine.state_path.unlink(missing_ok=True)
                else:
                    self.engine.state_path.write_bytes(raw)
                result = self.engine.cleanup_cache(manual=True)
                self.assertTrue(result["state_unavailable"])
                self.assertGreater(result["skipped_files"], 0)
                self.assertEqual(result["freed_bytes"], 0)
                self.assertTrue(all(path.exists() for path in (package, pending, wire)))

    def test_unreadable_state_never_deletes_updater_files(self):
        package = self.put("apk/" + "a" * 64 + ".apk")
        original = Path.open

        def guarded(path, *args, **kwargs):
            if path == self.engine.state_path:
                raise PermissionError("state temporarily unavailable")
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", guarded):
            result = self.engine.cleanup_cache(manual=True)
        self.assertTrue(result["state_unavailable"])
        self.assertTrue(package.exists())

    def test_hardlink_delete_does_not_claim_space_still_retained_elsewhere(self):
        cached = self.put("downloads/" + "a" * 64 + ".wire", b"shared data")
        kept = Path(self.temp.name) / "protected-data"
        os.link(cached, kept)
        result = self.engine.cleanup_cache(manual=True)
        self.assertEqual(result["deleted_files"], 1)
        self.assertEqual(result["freed_bytes"], 0)
        self.assertFalse(cached.exists())
        self.assertEqual(kept.read_bytes(), b"shared data")


if __name__ == "__main__":
    unittest.main()
