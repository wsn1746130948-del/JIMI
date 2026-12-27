# 测试阅读说明：本文件覆盖“AI配置进入安装包前的筛选”的回归场景。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline guards for shipping AI code while retaining private configuration."""

from __future__ import annotations

import fnmatch
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
import zipfile

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))

import build_apk
from jimi_storage_cleanup import StorageCleaner
from jimi_update_protocol import is_hot_path


class AIConfigPackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent,
                                                prefix="ai-config-packaging-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def synthetic_project(self):
        (self.root / "assets").mkdir()
        for name in build_apk.REQUIRED_APP_FILES:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text("offline fixture", encoding="utf-8")
        (self.root / "pyproject.toml").write_text(
            '[tool.flet.app]\nexclude = [".git", "tests"]\n', encoding="utf-8")
        return self.root

    def test_new_ai_module_is_required_but_configuration_is_excluded(self):
        root = self.synthetic_project()
        (root / "ai_services_db.json").write_text('{"test":"fake key"}', encoding="utf-8")
        (root / "speech_services_db.json").write_text('{"test":"fake key"}', encoding="utf-8")
        (root / "ai_services").mkdir()
        (root / "ai_services" / ("a" * 64 + ".json")).write_text("sealed fixture", encoding="utf-8")
        self.assertIn("jimi_ai.py", build_apk.REQUIRED_APP_FILES)
        excluded = build_apk.packaging_exclusions(root)
        self.assertNotIn("jimi_ai.py", excluded)
        self.assertIn("ai_services_db.json", excluded)
        self.assertIn("speech_services_db.json", excluded)
        self.assertIn("ai_services", excluded)
        self.assertFalse(set(build_apk.REQUIRED_APP_FILES) & set(excluded))

    def test_missing_runtime_module_stops_packaging(self):
        root = self.synthetic_project()
        (root / "jimi_ai.py").unlink()
        with self.assertRaisesRegex(ValueError, "jimi_ai.py"):
            build_apk.packaging_exclusions(root)

    def test_flet_defaults_and_cleanup_protect_direct_cli_builds(self):
        config = tomllib.loads((REPOSITORY / "pyproject.toml").read_text(encoding="utf-8"))
        excluded = config["tool"]["flet"]["app"]["exclude"]
        cleaned = config["tool"]["flet"]["cleanup"]["app_files"]
        for name in ("ai_services_db.json", "speech_services_db.json", "ai_services"):
            self.assertIn(name, excluded)
            self.assertTrue(any(fnmatch.fnmatchcase(name, pattern) for pattern in cleaned), name)
        self.assertNotIn("jimi_ai.py", excluded)
        self.assertFalse(any(fnmatch.fnmatchcase("jimi_ai.py", pattern) for pattern in cleaned))

    def test_post_build_check_rejects_private_ai_files(self):
        for name in ("ai_services_db.json", "speech_services_db.json", "ai_services/" + "a" * 64 + ".json"):
            with self.subTest(name=name):
                inner = io.BytesIO()
                with zipfile.ZipFile(inner, "w") as app:
                    app.writestr(name, b"not a real key")
                archive = self.root / "synthetic-package.zip"
                with zipfile.ZipFile(archive, "w") as package:
                    package.writestr("assets/app.zip", inner.getvalue())
                with self.assertRaisesRegex(ValueError, "Private AI configuration leaked"):
                    build_apk.verify_apk(archive)

    def test_private_ai_files_are_ignored_by_git(self):
        paths = ["ai_services_db.json", "ai_services/" + "a" * 64 + ".json", "jimi_ai.py"]
        result = subprocess.run(["git", "check-ignore", "--no-index", "--stdin", "-z"],
                                input=("\0".join(paths) + "\0").encode("utf-8"),
                                env=os.environ.copy(), cwd=REPOSITORY, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(result.stdout.decode("utf-8").rstrip("\0").split("\0")), set(paths[:2]))

    def test_hot_updates_accept_ai_code_but_not_runtime_keys(self):
        self.assertTrue(is_hot_path("jimi_ai.py"))
        self.assertTrue(is_hot_path("jimi_ai.pyc"))
        self.assertFalse(is_hot_path("ai_services_db.json"))
        self.assertFalse(is_hot_path("speech_services_db.json"))
        self.assertFalse(is_hot_path("ai_services/" + "a" * 64 + ".json"))

    def test_manual_and_automatic_cleanup_keep_ai_configuration(self):
        for manual in (False, True):
            with self.subTest(manual=manual):
                root = self.root / ("manual" if manual else "automatic")
                root.mkdir()
                (root / "settings.json").write_text(json.dumps({}), encoding="utf-8")
                # Android keeps the app cache separate from durable app data.
                cache = self.root / ("manual-cache" if manual else "automatic-cache")
                cache.mkdir()
                directory = root / "ai_services"
                directory.mkdir()
                saved = directory / ("a" * 64 + ".json")
                saved.write_bytes(b"sealed configuration; fake credentials only")
                # A broken config must survive too: cleanup must not interpret
                # or discard the only offline copy of provider settings.
                broken = directory / ("b" * 64 + ".json")
                broken.write_bytes(b"partial config")
                disposable = cache / "jimi-update-fixture.apk"
                disposable.write_bytes(b"old update copy")
                old = time.time() - 3 * 86400
                for path in (saved, broken, disposable):
                    os.utime(path, (old, old))
                before = {path: path.read_bytes() for path in (saved, broken)}
                result = StorageCleaner(root, cache_roots=[cache], manual=manual,
                                        clear_downloaded_chat_media=manual).clean()
                self.assertFalse(disposable.exists())
                self.assertGreater(result.deleted_files, 0)
                self.assertEqual({path: path.read_bytes() for path in before}, before)


if __name__ == "__main__":
    unittest.main()
