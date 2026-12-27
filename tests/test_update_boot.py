# 测试阅读说明：本文件覆盖“热更新启动选择和失败回退”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline transactions and real source/pyc dispatch in an isolated interpreter."""
import importlib.util
import json
import marshal
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
from cryptography.hazmat.primitives.asymmetric import rsa
import jimi_update_boot as boot
from jimi_update_client import UpdateError, atomic_json, runtime_stamp
from test_update_client import Fixture


class BootstrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="jimi-boot-", dir=REPOSITORY.anchor)
        self.addCleanup(self.temp.cleanup)
        self.f = Fixture(self.temp.name, self.key)
        self.old, self.new, self.envelope = self.f.setup()
        self.record = self.f.engine.stage_hot(self.envelope)

    def test_unconfirmed_launch_rolls_back_without_touching_user_data(self):
        runtime = self.f.engine.state()["runtime"]
        self.assertIsNotNone(boot.select_slot(self.f.engine, runtime))
        self.assertIsNone(boot.select_slot(self.f.engine, runtime))
        state = self.f.engine.state()
        self.assertEqual(state["notice"], "rollback")
        self.assertIn(self.record["slot"], state["failed_release_ids"])
        self.assertNotIn("pending", state)
        self.assertFalse(self.f.engine.is_current(self.envelope["payload"]))

    def test_republishing_identical_bytes_allows_one_new_launch_attempt(self):
        engine = self.f.engine
        runtime = engine.state()["runtime"]
        engine.fetch_manifest()
        self.assertIsNotNone(boot.select_slot(engine, runtime))
        self.assertIsNone(boot.select_slot(engine, runtime))
        with self.assertRaises(UpdateError):
            engine.stage_hot(engine.fetch_manifest())
        self.f.publisher.publish(self.new, "retry identical bytes")
        next_record = engine.stage_hot(engine.fetch_manifest())
        self.assertNotEqual(self.record["slot"], next_record["slot"])
        self.assertEqual(self.record["hot_id"], next_record["hot_id"])
        self.assertIsNotNone(boot.select_slot(engine, runtime))
        self.assertIsNone(boot.select_slot(engine, runtime))
        self.assertIn(next_record["slot"], engine.state()["failed_release_ids"])

    def test_legacy_offline_cache_keeps_previous_fingerprint_block(self):
        engine = self.f.engine
        state = engine.state()
        state.pop("current_release_id", None)
        state["failed_hot_ids"] = [self.record["hot_id"]]
        engine._save(state)
        self.assertIsNone(boot.select_slot(engine, state["runtime"]))
        self.assertNotIn("launched", engine.state())

    def test_success_confirmation_is_only_once(self):
        boot.select_slot(self.f.engine, self.f.engine.state()["runtime"])
        with patch.object(boot, "_ENGINE", self.f.engine):
            self.assertEqual(boot.confirm_started(self.f.engine.root.parent), "更新已完成")
            self.assertEqual(boot.confirm_started(self.f.engine.root.parent), "")
        self.assertNotIn("launched", self.f.engine.state())
        self.assertIsNotNone(boot.select_slot(self.f.engine, self.f.engine.state()["runtime"]))

    def test_native_or_base_changed_never_executes_old_slot(self):
        runtime = dict(self.f.engine.state()["runtime"])
        runtime["native_id"] = "f" * 64
        self.assertIsNone(boot.select_slot(self.f.engine, runtime))
        runtime = dict(self.f.engine.state()["runtime"])
        runtime["sha256"] = "a" * 64
        self.assertIsNone(boot.select_slot(self.f.engine, runtime))

    def test_superseded_or_withdrawn_batch_prevents_pending_launch(self):
        state = self.f.engine.state()
        for observed in ("f" * 32, ""):
            with self.subTest(observed=observed):
                self.f.engine._save(dict(state, current_release_id=observed))
                self.assertIsNone(boot.select_slot(self.f.engine, state["runtime"]))
                self.assertNotIn("pending", self.f.engine.state())

    def test_current_or_legacy_pending_launches_even_below_old_numeric_watermark(self):
        state = self.f.engine.state()
        state.pop("current_release_id", None)
        state["highest_sequence"] = self.envelope["payload"]["sequence"] + 1
        for saved in (state, dict(state, current_release_id=self.record["slot"])):
            with self.subTest(observed=saved.get("current_release_id")):
                self.f.engine._save(saved)
                self.assertIsNotNone(boot.select_slot(self.f.engine, state["runtime"]))
                self.assertEqual(self.f.engine.state()["active"], self.record)

    def test_cancelled_pending_does_not_disable_an_identical_active_slot(self):
        state = self.f.engine.state()
        state.update(active=self.record, current_release_id="")
        self.f.engine._save(state)
        self.assertIsNotNone(boot.select_slot(self.f.engine, state["runtime"]))
        after = self.f.engine.state()
        self.assertNotIn("launched", after)
        self.assertNotIn("pending", after)
        self.assertEqual(after["active"], self.record)

    def test_current_batch_can_return_to_the_bundled_apk_offline(self):
        state = self.f.engine.state()
        runtime = state["runtime"]
        current = "c" * 32
        state.update(current_release_id=current, active=self.record, previous=self.record,
                     launched={"record": self.record, "previous": self.record},
                     pending_base={"release_id": current, "base_sha256": runtime["sha256"]})
        self.f.engine._save(state)
        self.assertIsNone(boot.select_slot(self.f.engine, runtime))
        after = self.f.engine.state()
        self.assertFalse({"pending_base", "active", "pending", "previous", "launched"} & after.keys())
        self.assertEqual(after["notice"], "updated")
        self.assertIsNone(boot.select_slot(self.f.engine, runtime))

    def test_stale_bundled_request_leaves_confirmed_overlay_active(self):
        state = self.f.engine.state()
        runtime = state["runtime"]
        state.pop("pending")
        state.update(active=self.record, current_release_id="d" * 32)
        for batch, base in (("e" * 32, runtime["sha256"]), ("d" * 32, "0" * 64)):
            with self.subTest(batch=batch, base=base):
                self.f.engine._save(dict(state, pending_base={"release_id": batch, "base_sha256": base}))
                self.assertIsNotNone(boot.select_slot(self.f.engine, runtime))
                after = self.f.engine.state()
                self.assertNotIn("pending_base", after)
                self.assertEqual(after["active"], self.record)

    def test_previous_confirmed_snapshot_restored_after_second_failure(self):
        boot.select_slot(self.f.engine, self.f.engine.state()["runtime"])
        with patch.object(boot, "_ENGINE", self.f.engine):
            boot.confirm_started(self.f.engine.root.parent)
        third = self.f.make_apk("third.apk", code=b"MARKER='third'\n")
        envelope = self.f.publisher.publish(third, "三")
        self.f.engine.stage_hot(envelope)
        self.assertIn("third", boot.select_slot(self.f.engine, self.f.engine.state()["runtime"]).read_text())
        restored = boot.select_slot(self.f.engine, self.f.engine.state()["runtime"])
        self.assertIn("new", restored.read_text())
        self.assertEqual(self.f.engine.state()["active"], self.record)

    def _dispatch(self, compiled=False):
        code = ("import jimi_fixture\n"
                "from jimi_update_boot import dispatch_if_active, confirm_started\n"
                "assert not dispatch_if_active(__file__)\n"
                "MARKER = jimi_fixture.VALUE\n"
                f"NOTICE = confirm_started({str(self.f.engine.root.parent)!r})\n")
        if compiled:
            bytecode = importlib.util.MAGIC_NUMBER + b"\0" * 12 + marshal.dumps(compile(code, "source.py", "exec"))
            # Build another valid APK snapshot with a sourceless entry.
            import io, zipfile
            raw = io.BytesIO()
            with zipfile.ZipFile(self.new) as apk:
                original_app = apk.read("assets/app.zip")
            with zipfile.ZipFile(io.BytesIO(original_app)) as app, zipfile.ZipFile(raw, "w") as output:
                for name in app.namelist():
                    if name != "jimitalk_phone.py":
                        output.writestr(name, app.read(name))
                output.writestr("jimitalk_phone.pyc", bytecode)
            path = self.f.directory / "compiled.apk"
            with zipfile.ZipFile(self.new) as apk, zipfile.ZipFile(path, "w") as output:
                for name in apk.namelist():
                    output.writestr(name, raw.getvalue() if name == "assets/app.zip" else apk.read(name))
        else:
            path = self.f.make_apk("source.apk", code=code.encode())
        envelope = self.f.publisher.publish(path, "dispatch fixture")
        record = self.f.engine.stage_hot(envelope)
        script = (
            "import json,sys,types\n"
            f"sys.path.insert(0,{str(REPOSITORY)!r})\n"
            "import jimi_update_boot as boot\n"
            f"boot.public_key=lambda:{self.f.public!r}\n"
            "boot._current_runtime=lambda state:state['runtime']\n"
            "m=types.ModuleType('__main__');sys.modules['__main__']=m\n"
            "assert boot.dispatch_if_active('base.py')\n"
            "print(json.dumps({'marker':m.MARKER,'notice':m.NOTICE}))\n"
        )
        env = dict(os.environ, FLET_APP_STORAGE_DATA=str(self.f.engine.root.parent), PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run([sys.executable, "-c", script], cwd=REPOSITORY,
                                env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"marker": "helper", "notice": "更新已完成"})
        self.assertTrue(self.f.engine.verify_slot(record))
        self.assertFalse((self.f.engine.root / "releases" / record["slot"] / "__pycache__").exists())

    def test_real_source_entry_and_helper_import_without_bytecode_cache(self):
        self._dispatch()

    def test_real_sourceless_pyc_entry_dispatch(self):
        self._dispatch(compiled=True)

    def test_old_apk_directory_stamp_is_not_enough(self):
        runtime = {"source_path": "/data/app/old/base.apk", "stamp": ["old"], "native_id": "a" * 64}
        with patch.object(boot.sys, "platform", "android"), patch.object(boot, "Path", PurePosixPath), patch.object(boot.update_client, "runtime_stamp", return_value=["old"]):
            with patch.dict(os.environ, {"ANDROID_APK_NATIVE_PREFIX": "/data/app/new/base.apk!/lib/arm64/"}):
                self.assertIsNone(boot._current_runtime({"runtime": runtime}))
            with patch.dict(os.environ, {"ANDROID_APK_NATIVE_PREFIX": "/data/app/old/base.apk!/lib/arm64/"}):
                self.assertEqual(boot._current_runtime({"runtime": runtime}), runtime)


if __name__ == "__main__":
    unittest.main()
