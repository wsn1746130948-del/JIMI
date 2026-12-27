"""启动设置读取异常时保全登录期，使用临时目录和离线 Flet 页面。"""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_ui_versions import FakePage, app, ft, labels, walk


class MobileSettingsRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent))
        self.enterContext(patch.dict(os.environ, {"FLET_APP_STORAGE_DATA": self.directory}))
        self.settings = Path(self.directory) / "settings.json"
        self.page = FakePage()
        self.probe = self.enterContext(patch.object(app.ServerRoute, "start_probe"))
        self.mount = self.enterContext(patch.object(app.MobileUI, "mount"))
        self.enterContext(patch.object(app.MobileUI, "prepare_page_motion"))
        self.enterContext(patch.object(app.FeedbackLog, "started"))
        self.enterContext(patch.object(app, "capture_flet_errors"))

    def test_first_install_uses_empty_settings_and_can_persist(self):
        store = app.LocalStore()
        self.assertEqual(store.settings, {})
        self.assertFalse(self.settings.exists())
        store.settings["secure_group_scope"] = "first-login-scope"
        store.save_settings()
        self.assertEqual(app.LocalStore().settings, store.settings)

    def test_invalid_settings_are_preserved_and_startup_stops(self):
        for contents in (b"{unfinished", b"[]", b"null", b"", bytes([255])):
            with self.subTest(contents=contents):
                self.settings.write_bytes(contents)
                page = FakePage()
                with patch.object(app, "_atomic_json_write") as write:
                    asyncio.run(app.main(page))
                write.assert_not_called()
                self.assertEqual(self.settings.read_bytes(), contents)
                self.assertIsNone(page.data)
                self.assertIn("本机设置文件无法解析，已保留原文件。", labels(page.controls[0]))
                self.assertEqual(list(Path(self.directory).iterdir()), [self.settings])
        self.probe.assert_not_called()
        self.mount.assert_not_called()

    def test_transient_open_failure_retries_into_the_original_login(self):
        original = b'{"phone":"offline-test","secure_group_scope":"original-login","ui_version":"legacy"}'
        self.settings.write_bytes(original)
        open_file = Path.open

        def unavailable(path, *args, **kwargs):
            if path == self.settings:
                raise PermissionError("test private storage unavailable")
            return open_file(path, *args, **kwargs)

        with patch.object(Path, "open", unavailable), patch.object(app, "_atomic_json_write") as write:
            asyncio.run(app.main(self.page))
        write.assert_not_called()
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertIsNone(self.page.data)
        self.probe.assert_not_called()
        self.mount.assert_not_called()
        button = next(c for c in walk(self.page.controls[0]) if isinstance(c, ft.TextButton))
        asyncio.run(button.on_click(None))
        self.assertEqual(self.page.data.phone, "offline-test")
        self.assertEqual(self.page.data.store.settings["secure_group_scope"], "original-login")
        asyncio.run(button.on_click(None))
        self.probe.assert_called_once()
        self.mount.assert_called_once()

    def test_missing_open_result_with_existing_directory_entry_is_an_error(self):
        self.settings.write_bytes(b"{}")
        with patch.object(Path, "open", side_effect=FileNotFoundError), self.assertRaises(app.LocalSettingsError):
            app.LocalStore()
        self.assertEqual(self.settings.read_bytes(), b"{}")
