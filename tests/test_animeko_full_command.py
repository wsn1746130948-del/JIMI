"""Run the full-host command boundary without Gradle, credentials or an APK."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.animeko_full import run as command


class FullCommandTests(unittest.TestCase):
    def test_retry_builds_the_prepared_release_without_packaging(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            host = work / "host"
            host.mkdir()
            (host / ("gradlew.bat" if command.os.name == "nt" else "gradlew")).touch()
            (work / "jimi-prepared.json").write_text(json.dumps({
                "version": "2.0.1", "build_number": 5, "upstream": "v6.4.1", "recipe": command.host_recipe_digest()
            }), "utf-8")
            with patch.object(command, "run") as invoke:
                command.main(["--work", str(work), "--resume", "--version", "2.0.1", "--build-number", "5"])
            invoke.assert_called_once()
            args, cwd, _ = invoke.call_args.args
            self.assertEqual(cwd, host)
            self.assertIn(":app:android:compileDefaultReleaseJavaWithJavac", args)
            self.assertFalse(any("assemble" in str(task) or "packageDefaultRelease" in str(task) for task in args))

    def test_refuses_reusing_the_wrong_release(self):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "jimi-prepared.json").write_text("{}", "utf-8")
            with patch.object(command, "run") as invoke, self.assertRaises(SystemExit), patch("sys.stderr"):
                command.main(["--work", tmp, "--resume", "--version", "2.0.1", "--build-number", "6"])
            invoke.assert_not_called()
