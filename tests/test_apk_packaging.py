import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

import build_apk


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in build_apk.REQUIRED_APP_FILES:
            (self.root / name).write_text("test", encoding="utf-8")
        (self.root / "pyproject.toml").write_text(
            '[tool.flet.app]\nexclude = [".git", "tests"]\n', encoding="utf-8"
        )
        (self.root / "assets").mkdir()

    def test_expands_patterns_and_keeps_plugin_sources_out_of_app_zip(self):
        for name in ("extensions", "previews"):
            (self.root / name).mkdir()
        for name in ("jimitalk(refresh).before-test.py", "signing.pem", "serve plus.spec", ".env.local"):
            (self.root / name).touch()
        excluded = build_apk.packaging_exclusions(self.root)
        for name in ("extensions", "previews", "signing.pem", ".env.local", "serve plus.spec",
                     "jimitalk(refresh).before-test.py", ".git", "tests"):
            self.assertIn(name, excluded)
        self.assertNotIn("jimi_update_trust.json", excluded)
        self.assertFalse(any("*" in name for name in excluded))
        self.assertFalse(set(build_apk.REQUIRED_APP_FILES) & set(excluded))

    def test_rejects_missing_hot_update_core_before_build(self):
        (self.root / "jimi_update_protocol.py").unlink()
        with self.assertRaisesRegex(ValueError, "jimi_update_protocol.py"):
            build_apk.packaging_exclusions(self.root)

    def test_check_only_does_not_start_a_build(self):
        with mock.patch.object(build_apk, "ROOT", self.root), \
             mock.patch.object(build_apk.subprocess, "run") as run, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build_apk.main(["--check-only"]), 0)
            run.assert_not_called()

    def test_command_preserves_saved_build_flags_and_exact_exclusions(self):
        command = build_apk.build_command("0.5.7", 23, ["extensions", "previews", "serve plus.spec"])
        self.assertIn("--no-rich-output", command)
        self.assertIn("--skip-flutter-doctor", command)
        self.assertIn("-v", command)
        self.assertEqual(command[command.index("--build-number") + 1], "23")
        self.assertEqual(command[command.index("--exclude") + 1:],
                         ["extensions", "previews", "serve plus.spec"])

    def test_post_build_validation_explains_leaked_cache(self):
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as app:
            app.writestr("extensions/plugin/build/test_cache/cache.dill", b"cache")
        # A tiny zip fixture, not an Android APK/build artifact.
        archive = self.root / "package-fixture.zip"
        with zipfile.ZipFile(archive, "w") as outer:
            outer.writestr("assets/app.zip", inner.getvalue())
        with self.assertRaisesRegex(ValueError, "Build/source directory leaked"):
            build_apk.verify_apk(archive)


if __name__ == "__main__":
    unittest.main()
