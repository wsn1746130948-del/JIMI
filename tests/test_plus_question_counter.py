# 测试阅读说明：本文件覆盖“Plus与普通额度独立计数”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Durable Plus trials and packaging checks; all storage is temporary."""

from concurrent.futures import ThreadPoolExecutor
import fnmatch
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import tomllib
import unittest
from unittest.mock import Mock
import zipfile

import build_apk
import jimi_ai as ai
from jimi_storage_cleanup import StorageCleaner


def atomic_write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def status(**changes):
    return {"schema": 1, "phone": "fixture-user", "enabled": False, "free_question_limit": 10,
            "policy_id": "fixture-policy", "reset_seconds": 60, "reset_anchor": 1000,
            "server_time": 990, "used": 0, "device_used": 0, **changes}


class PlusStatusTests(unittest.TestCase):
    def test_paid_allowance_preserves_valid_fields_and_requires_complete_nonnegative_baselines(self):
        original = status(plus_question_limit=30, plus_used=8, plus_device_used=3)
        self.assertEqual(ai.validate_plus_status(original), original)
        self.assertIsNone(ai.validate_plus_status(dict(original, plus_question_limit=None))["plus_question_limit"])
        for field in ("plus_question_limit", "plus_used", "plus_device_used"):
            incomplete = dict(original)
            incomplete.pop(field)
            with self.subTest(missing=field), self.assertRaises(ValueError):
                ai.validate_plus_status(incomplete)
        for changes in ({"plus_question_limit": True}, {"plus_question_limit": -1},
                        {"plus_question_limit": 1_000_000_001}, {"plus_used": -1},
                        {"plus_used": False}, {"plus_device_used": 9}, {"plus_device_used": "3"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                ai.validate_plus_status(dict(original, **changes))

    def test_paid_windows_share_reset_schedule_but_never_share_trial_counter_keys(self):
        for now in (999, 1000, 1060, 1181):
            free_id, free_reset = ai.quota_window(status(), now)
            paid_id, paid_reset = ai.quota_window(status(), now, plus=True)
            self.assertEqual(paid_id, free_id + ":plus")
            self.assertEqual(paid_reset, free_reset)
        lifetime = status(reset_seconds=0, reset_anchor=None)
        self.assertEqual(ai.quota_window(lifetime, 1000, plus=True), ("fixture-policy:0:plus", None))
        for flag in (1, None, "yes"):
            with self.assertRaises(ValueError):
                ai.quota_window(status(), 1000, plus=flag)

    def test_plus_model_flag_keeps_old_profile_structure_when_disabled(self):
        original = {"id": "fixture", "provider": "deepseek", "api_key": "offline-fixture-key",
                    **ai.PROVIDER_PRESETS["deepseek"]}
        self.assertEqual(ai.validate_profile(original), original)
        self.assertEqual(ai.validate_profile(dict(original, plus_only=False)), original)
        self.assertIs(ai.validate_profile(dict(original, plus_only=True))["plus_only"], True)
        for invalid in (None, "true", 1, [], {}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ai.validate_profile(dict(original, plus_only=invalid))

    def test_status_requires_the_complete_account_and_baseline(self):
        self.assertEqual(ai.validate_plus_status(status()), status())
        unconfigured = status(policy_id="unconfigured", free_question_limit=None,
                              reset_seconds=0, reset_anchor=None)
        self.assertEqual(ai.validate_plus_status(unconfigured), unconfigured)
        for field in status():
            incomplete = status()
            incomplete.pop(field)
            with self.subTest(missing=field), self.assertRaises(ValueError):
                ai.validate_plus_status(incomplete)
        for changes in ({"enabled": 1}, {"free_question_limit": -1}, {"free_question_limit": True},
                        {"used": 2, "device_used": 3}, {"used": True}, {"device_used": -1},
                        {"reset_seconds": -1}, {"reset_seconds": True}, {"server_time": float("nan")},
                        {"reset_anchor": 0}, {"reset_seconds": 0, "reset_anchor": 1000},
                        {"phone": ""}, {"policy_id": "../escape"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                ai.validate_plus_status(status(**changes))

    def test_window_starts_before_first_anchor_and_advances_at_exact_boundaries(self):
        self.assertEqual(ai.quota_window(status(), 999.9), ("fixture-policy:0", 1000))
        self.assertEqual(ai.quota_window(status(), 1000), ("fixture-policy:1", 1060))
        self.assertEqual(ai.quota_window(status(), 1059.9), ("fixture-policy:1", 1060))
        self.assertEqual(ai.quota_window(status(), 1060), ("fixture-policy:2", 1120))
        self.assertEqual(ai.quota_window(status(), 1181), ("fixture-policy:4", 1240))
        lifetime = status(reset_seconds=0, reset_anchor=None)
        self.assertEqual(ai.quota_window(lifetime, 1_000_000), ("fixture-policy:0", None))
        for now in (-1, True, float("inf"), "1000"):
            with self.subTest(now=now), self.assertRaises(ValueError):
                ai.quota_window(status(), now)

    def test_membership_expiry_is_optional_but_only_positive_finite_values_are_preserved(self):
        original = status()
        self.assertEqual(ai.validate_plus_status(original), original)
        self.assertEqual(ai.validate_plus_status(status(expires_at=None)), original)
        for expires_at in (1000, 1000.25):
            with self.subTest(expires_at=expires_at):
                self.assertEqual(ai.validate_plus_status(status(expires_at=expires_at))["expires_at"], expires_at)
        for expires_at in (0, -1, True, False, "1000", [], {}, float("inf"), float("nan"), 10 ** 1000):
            with self.subTest(expires_at=repr(expires_at)[:80]), self.assertRaises(ValueError):
                ai.validate_plus_status(status(expires_at=expires_at))

    def test_membership_expires_at_the_exact_deadline_and_revocation_takes_effect(self):
        opened = status(enabled=True, expires_at=1000)
        self.assertTrue(ai.is_plus_active(opened, 999.999))
        self.assertFalse(ai.is_plus_active(opened, 1000))
        self.assertFalse(ai.is_plus_active(opened, 1000.001))
        self.assertFalse(ai.is_plus_active(status(enabled=False, expires_at=1000), 999))
        self.assertTrue(opened["enabled"])
        self.assertEqual(opened["expires_at"], 1000)

    def test_legacy_enabled_memberships_without_a_deadline_are_not_permanent_plus(self):
        for document in (status(enabled=True), status(enabled=True, expires_at=None)):
            with self.subTest(document=document):
                self.assertFalse(ai.is_plus_active(document, 999))
        for now in (-1, True, "999", None, float("inf"), float("nan"), 10 ** 1000):
            with self.subTest(now=repr(now)[:80]), self.assertRaises(ValueError):
                ai.is_plus_active(status(enabled=True, expires_at=1000), now)


class QuestionCounterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="jimi-plus-counter-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.scope = hashlib.sha256(b"server\nfixture-user").hexdigest()
        self.key = b"offline-fixture-sealing-key-32bytes"
        self.counter = ai.QuestionCounter(self.root / "ai_question_counts", self.key, atomic_write)

    def path(self):
        return self.counter.directory / (self.scope + ".json")

    def assert_failure(self, code, callback):
        with self.assertRaises(ai.AIError) as caught:
            callback()
        self.assertEqual(caught.exception.code, code)

    def test_consumption_is_sealed_and_persists_across_instances(self):
        self.assertEqual(self.counter.used(self.scope), 0)
        self.assertEqual(self.counter.consume(self.scope, 2),
                         {"used": 1, "local_used": 1, "remaining": 1, "total": 2})
        raw = self.path().read_bytes()
        self.assertNotIn(self.scope.encode(), raw)
        self.assertNotIn(b'"windows"', raw)
        restored = ai.QuestionCounter(self.counter.directory, self.key, atomic_write)
        self.assertEqual(restored.used(self.scope), 1)
        self.assertEqual(restored.consume(self.scope, 2)["remaining"], 0)
        self.assert_failure("PLUS_LIMIT_REACHED", lambda: restored.consume(self.scope, 2))
        self.assertEqual(restored.used(self.scope), 2)

    def test_zero_limit_blocks_without_creating_a_new_record(self):
        self.assert_failure("PLUS_LIMIT_REACHED", lambda: self.counter.consume(self.scope, 0))
        self.assertFalse(self.path().exists())

    def test_paid_and_trial_counts_stay_separate_through_membership_changes_and_restart(self):
        free, _ = ai.quota_window(status(), 990)
        paid, _ = ai.quota_window(status(), 990, plus=True)
        self.counter.consume(self.scope, 2, free)
        for _ in range(4):
            self.counter.consume(self.scope, 4, paid)
        restored = ai.QuestionCounter(self.counter.directory, self.key, atomic_write)
        self.assertEqual(restored.snapshot(self.scope, 2, free)["remaining"], 1)
        self.assertEqual(restored.snapshot(self.scope, 4, paid)["remaining"], 0)
        self.assert_failure("PLUS_LIMIT_REACHED", lambda: restored.consume(self.scope, 4, paid))
        self.assertEqual(restored.snapshot(self.scope, 6, paid)["remaining"], 2)
        next_paid, _ = ai.quota_window(status(), 1000, plus=True)
        self.assertEqual(restored.snapshot(self.scope, 4, next_paid)["used"], 0)

    def test_concurrent_last_questions_cannot_overdraw_even_across_instances(self):
        counters = [ai.QuestionCounter(self.counter.directory, self.key, atomic_write) for _ in range(4)]

        def attempt(index):
            try:
                return counters[index % len(counters)].consume(self.scope, 7)["used"]
            except ai.AIError as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=12) as executor:
            results = list(executor.map(attempt, range(40)))
        self.assertEqual(sorted(result for result in results if type(result) is int), list(range(1, 8)))
        self.assertEqual(results.count("PLUS_LIMIT_REACHED"), 33)
        self.assertEqual(self.counter.used(self.scope), 7)

    def test_server_acknowledgements_do_not_double_count_and_others_consumption_is_merged(self):
        for _ in range(5):
            self.counter.consume(self.scope, 20, "policy:0")
        merged = self.counter.snapshot(self.scope, 20, "policy:0", server_used=8, server_device_used=3)
        self.assertEqual(merged, {"used": 10, "local_used": 5, "remaining": 10, "total": 20})
        consumed = self.counter.consume(self.scope, 20, "policy:0", server_used=8, server_device_used=3)
        self.assertEqual(consumed["used"], 11)
        acknowledged = self.counter.snapshot(self.scope, 20, "policy:0", server_used=11, server_device_used=6)
        self.assertEqual(acknowledged["used"], 11)
        self.assertEqual(acknowledged["local_used"], 6)

    def test_server_device_high_water_mark_restores_a_missing_local_record(self):
        self.assertEqual(self.counter.snapshot(self.scope, 10, server_used=5, server_device_used=3)["used"], 5)
        result = self.counter.consume(self.scope, 10, server_used=5, server_device_used=3)
        self.assertEqual(result, {"used": 6, "local_used": 4, "remaining": 4, "total": 10})
        self.assertEqual(self.counter.used(self.scope), 4)
        self.assert_failure("PLUS_LIMIT_REACHED", lambda: self.counter.consume(
            self.scope, 6, server_used=6, server_device_used=4))

    def test_new_reset_window_starts_at_zero_but_key_rotation_cannot_reset_same_window(self):
        self.counter.consume(self.scope, 2, "policy:0")
        self.counter.consume(self.scope, 2, "policy:0")
        self.assert_failure("PLUS_LIMIT_REACHED", lambda: self.counter.consume(self.scope, 2, "policy:0"))
        self.assertEqual(self.counter.snapshot(self.scope, 2, "policy:1")["remaining"], 2)
        self.assertEqual(self.counter.consume(self.scope, 2, "policy:1")["remaining"], 1)
        reopened = ai.QuestionCounter(self.counter.directory, self.key, atomic_write)
        self.assertEqual(reopened.used(self.scope, "policy:0"), 2)
        self.assertEqual(reopened.used(self.scope, "policy:1"), 1)

    def test_retention_keeps_eight_recent_consumed_windows_and_accounts_are_separate(self):
        for index in range(11):
            self.counter.consume(self.scope, 2, f"policy:{index}")
        record = ai.unseal_document(json.loads(self.path().read_text(encoding="utf-8")), self.key)
        self.assertEqual(list(record["windows"]), [f"policy:{index}" for index in range(3, 11)])
        other = hashlib.sha256(b"server\nanother-user").hexdigest()
        self.assertEqual(self.counter.used(other, "policy:10"), 0)
        self.assertEqual(self.counter.used(self.scope, "policy:10"), 1)

    def test_corrupt_records_fail_closed_instead_of_replenishing_the_allowance(self):
        self.counter.consume(self.scope, 5)
        for raw in (b"not json", b'{"version":1,"sealed":"broken"}'):
            self.path().write_bytes(raw)
            self.assert_failure("PLUS_COUNTER_UNAVAILABLE", lambda: self.counter.used(self.scope))
            self.assert_failure("PLUS_COUNTER_UNAVAILABLE", lambda: self.counter.consume(self.scope, 5))
            self.assertEqual(self.path().read_bytes(), raw)
        for record in ({"schema": 1, "scope": self.scope, "windows": {"lifetime": -1}},
                       {"schema": 1, "scope": "wrong-account", "windows": {}},
                       {"schema": 1, "scope": self.scope, "windows": {"lifetime": True}}):
            atomic_write(self.path(), ai.seal_document(record, self.key))
            self.assert_failure("PLUS_COUNTER_UNAVAILABLE", lambda: self.counter.used(self.scope))

    def test_write_failure_does_not_spend_or_forget_previously_saved_questions(self):
        self.counter.consume(self.scope, 5)
        before = self.path().read_bytes()
        self.counter.write_json = Mock(side_effect=OSError("disk unavailable"))
        self.assert_failure("PLUS_COUNTER_UNAVAILABLE", lambda: self.counter.consume(self.scope, 5))
        self.assertEqual(self.path().read_bytes(), before)
        self.assertEqual(self.counter.used(self.scope), 1)

    def test_pending_request_is_never_reported_and_failure_does_not_decrease_highwater(self):
        self.counter.consume(self.scope, 3)
        token = self.counter.reserve(self.scope, 3)
        self.assertEqual(self.counter.used(self.scope), 1)
        self.assertEqual(self.counter.snapshot(self.scope, 3)["used"], 1)
        self.counter.release(token)
        self.counter.release(token)
        self.assertIsNone(self.counter.commit(token))
        self.assertEqual(self.counter.used(self.scope), 1)
        token = self.counter.reserve(self.scope, 3, server_used=1, server_device_used=1)
        self.counter.commit(token)
        self.assertIsNone(self.counter.commit(token))
        self.counter.release(token)
        self.assertEqual(self.counter.used(self.scope), 2)

    def test_concurrent_reservations_hold_last_slots_across_instances_without_charging(self):
        other = ai.QuestionCounter(self.counter.directory, self.key, atomic_write)
        first = self.counter.reserve(self.scope, 2)
        second = other.reserve(self.scope, 2)
        try:
            self.assert_failure("PLUS_LIMIT_REACHED", lambda: other.reserve(self.scope, 2))
            self.assert_failure("PLUS_LIMIT_REACHED", lambda: self.counter.consume(self.scope, 2))
            self.assertEqual(self.counter.used(self.scope), 0)
            self.counter.release(first)
            self.counter.consume(self.scope, 2)
            self.assert_failure("PLUS_LIMIT_REACHED", lambda: self.counter.reserve(self.scope, 2))
            other.commit(second)
            self.assertEqual(self.counter.used(self.scope), 2)
        finally:
            self.counter.release(first)
            other.release(second)

    def test_completion_stays_in_original_paid_bucket_after_membership_or_window_changes(self):
        paid = self.counter.reserve(self.scope, 2, "policy:0:plus")
        free = self.counter.reserve(self.scope, 2, "policy:0")
        self.counter.consume(self.scope, 2, "policy:1")
        self.counter.commit(paid)
        self.counter.release(free)
        self.assertEqual(self.counter.used(self.scope, "policy:0:plus"), 1)
        self.assertEqual(self.counter.used(self.scope, "policy:0"), 0)
        self.assertEqual(self.counter.used(self.scope, "policy:1"), 1)

    def test_preflight_storage_failure_cannot_leave_a_pending_slot(self):
        self.counter.write_json = Mock(side_effect=OSError("disk full"))
        self.assert_failure("PLUS_COUNTER_UNAVAILABLE", lambda: self.counter.reserve(self.scope, 1))
        self.counter.write_json = atomic_write
        token = self.counter.reserve(self.scope, 1)
        self.counter.release(token)
        self.assertEqual(self.counter.used(self.scope), 0)

    def test_failed_commit_can_be_retried_or_released_without_double_debit(self):
        token = self.counter.reserve(self.scope, 2)
        self.counter.write_json = Mock(side_effect=OSError("disk full"))
        self.assert_failure("PLUS_COUNTER_UNAVAILABLE", lambda: self.counter.commit(token))
        self.assertEqual(self.counter.used(self.scope), 0)
        self.counter.write_json = atomic_write
        self.counter.commit(token)
        self.counter.commit(token)
        self.assertEqual(self.counter.used(self.scope), 1)

    def test_bad_scope_window_and_baselines_are_rejected_without_writes(self):
        for scope in ("../escape", "", "A" * 64, None):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                self.counter.consume(scope, 5)
        for identifier in ("../escape", "", "policy/0", None):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                self.counter.consume(self.scope, 5, identifier)
        for values in ({"limit": -1}, {"limit": True}, {"limit": None},
                       {"limit": 5, "server_used": 1, "server_device_used": 2},
                       {"limit": 5, "server_used": True}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.counter.consume(self.scope, **values)
        self.assertFalse(self.path().exists())


class PlusPackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="jimi-plus-packaging-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_private_state_directories_are_ignored_and_excluded_from_both_flet_paths(self):
        repository = Path(__file__).resolve().parents[1]
        config = tomllib.loads((repository / "pyproject.toml").read_text(encoding="utf-8"))
        defaults = config["tool"]["flet"]["app"]["exclude"]
        cleanup = config["tool"]["flet"]["cleanup"]["app_files"]
        for directory in ("ai_question_counts", "plus_state"):
            self.assertIn(directory, defaults)
            self.assertTrue(any(fnmatch.fnmatchcase(directory, pattern) for pattern in cleanup))
            ignored = subprocess.run(["git", "check-ignore", "--no-index", directory + "/fixture.json"],
                                     env=os.environ.copy(), cwd=repository, capture_output=True, check=False)
            self.assertEqual(ignored.returncode, 0)

    def test_apk_inventory_rejects_state_even_when_a_manual_build_leaks_it(self):
        for directory in ("ai_question_counts", "plus_state"):
            with self.subTest(directory=directory):
                inner = io.BytesIO()
                with zipfile.ZipFile(inner, "w") as archive:
                    archive.writestr(directory + "/fixture.json", b"sealed fixture")
                output = self.root / "fixture.zip"
                with zipfile.ZipFile(output, "w") as archive:
                    archive.writestr("assets/app.zip", inner.getvalue())
                with self.assertRaisesRegex(ValueError, "Private AI configuration leaked"):
                    build_apk.verify_apk(output)

    def test_automatic_and_manual_storage_cleanup_keep_counters_and_membership(self):
        for manual in (False, True):
            with self.subTest(manual=manual):
                root = self.root / str(manual)
                root.mkdir()
                (root / "settings.json").write_text("{}", encoding="utf-8")
                saved = []
                for directory in ("ai_question_counts", "plus_state"):
                    folder = root / directory
                    folder.mkdir()
                    path = folder / ("a" * 64 + ".json")
                    path.write_bytes(b"sealed persistent fixture")
                    saved.append(path)
                # Android cacheDir is separate from durable app data.
                cache = self.root / f"private_cache-{manual}"
                cache.mkdir()
                disposable = cache / "jimi-update-fixture.apk"
                disposable.write_bytes(b"old update")
                old = time.time() - 3 * 86400
                os.utime(disposable, (old, old))
                result = StorageCleaner(root, cache_roots=[cache], manual=manual).clean()
                self.assertGreater(result.deleted_files, 0)
                self.assertFalse(disposable.exists())
                self.assertTrue(all(path.read_bytes() == b"sealed persistent fixture" for path in saved))


if __name__ == "__main__":
    unittest.main()
