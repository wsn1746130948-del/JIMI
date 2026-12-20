"""Exercise the desktop controller with an isolated Qt event loop and fake sync."""
import tempfile
import time
import unittest
from unittest.mock import patch

try:
    from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QWidget
except ImportError:
    QApplication = None


@unittest.skipUnless(QApplication is not None, "Desktop PySide6 is not installed")
class DesktopPersonalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["portrait-test", "-platform", "offscreen"])

    def setUp(self):
        from jimi_desktop_personalization import DesktopPersonalization, show_desktop_personalization

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.owner = QWidget()
        self.addCleanup(self.owner.close)
        self.active = True
        self.controller = DesktopPersonalization(
            self.owner, self.directory.name, "http://offline.invalid", "alice", "u1", "",
            is_current=lambda: self.active, chat_history=lambda: [])
        self.addCleanup(self.controller.stop)
        self.open_preferences = show_desktop_personalization

    def wait_for_worker(self):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            self.app.processEvents()
            with self.controller._lock:
                if self.controller._waiting == 0:
                    self.app.processEvents()
                    return
            time.sleep(0.005)
        self.fail("Desktop worker did not become idle")

    def test_no_scoring_before_opt_in_and_separate_chat_consent(self):
        profile = self.controller
        with patch.object(profile, "_database") as database:
            profile.record("search", "开源工具")
            profile.record("assistant", "动漫")
            self.wait_for_worker()
            database.assert_not_called()
            profile.set_enabled(True)
            profile.record("assistant", "动漫")
            profile.feed("dwell", {"kind": "video", "text": "动漫"})
            self.wait_for_worker()
            database.assert_not_called()
            profile.feed("dwell", {"kind": "text", "text": "美食"})
            profile.record("search", "开源工具")
            self.wait_for_worker()
            database.return_value.add_categories.assert_called_once()
            self.assertEqual(database.return_value.add_categories.call_args.args[0], ("tech",))
            self.assertIn("food", profile._short)

    def test_function_summary_requires_live_consent_and_uses_only_public_labels(self):
        profile = self.controller
        profile.set_enabled(True)
        now = int(time.time() * 1000)
        profile._sync_complete(profile._epoch, False, 0, interests=(
            ("games", 15, now), ("anime", 32, now), ("app_weread", 100, now),
            ("arbitrary-private-input", 100, now), ("music", 2, 1)))
        with patch.object(profile, "_database", side_effect=AssertionError("UI thread read disk")):
            self.assertEqual(profile.function_summary(), {"interests": [
                {"category": "anime", "label": "动漫"}, {"category": "games", "label": "游戏"}]})
            self.active = False
            self.assertEqual(profile.function_summary(), {"interests": []})
            self.active = True
        profile.set_enabled(False)
        self.assertEqual(profile.function_summary(), {"interests": []})

    def test_function_bridge_asks_each_window_and_honors_revocation(self):
        import json
        from pathlib import Path
        from unittest.mock import Mock
        from PySide6.QtWidgets import QDialog
        from jimi_desktop_functions import _Bridge

        read = Mock(return_value={"interests": [{"category": "music", "label": "音乐"}]})
        spec = {"name": "测试", "permissions": ["personalization.read"]}
        def window():
            dialog = QDialog(self.owner)
            return _Bridge(dialog, spec.copy(), Path(self.directory.name) / "store.json",
                           {}, lambda: {}, lambda: self.active, read)
        def request(bridge):
            return json.loads(bridge.invoke('{"method":"personalization.get"}'))

        first, second = window(), window()
        first.spec["permissions"] = []
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.No) as prompt:
            self.assertEqual(request(first)["code"], "permission_undeclared")
            prompt.assert_not_called()
            self.assertEqual(request(second)["code"], "permission_denied")
            prompt.assert_called_once()
            read.assert_not_called()
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Yes) as prompt:
            opened = window()
            self.assertEqual(request(opened)["value"], read.return_value)
            self.assertEqual(request(second)["code"], "permission_denied")
            opened.revoke_recommendation()
            self.assertEqual(request(opened)["code"], "permission_denied")
            self.active = False
            self.assertEqual(request(opened)["code"], "closed")
            prompt.assert_called_once()
            read.assert_called_once()

    def test_function_summary_reads_only_active_labels_from_the_cached_snapshot(self):
        profile = self.controller
        profile.set_enabled(True)
        now = int(time.time() * 1000)
        rows = [{"label": key, "score": score, "updated_at": now, "state": state}
                for key, score, state in (("music", 22, "active"), ("games", 28, "learning"), ("anime", 0, "zero"))]
        profile._database()._change(lambda state: state.update(snapshot={
            "epoch": 1, "version": 2, "history_floor": now - 20, "labels": rows}))
        profile._check_for_pending_clear = True
        profile._sync_tick()
        self.wait_for_worker()
        self.assertEqual(profile.function_summary(), {"interests": [{"category": "music", "label": "音乐"}]})

    def test_chat_checks_authorship_and_never_stores_raw_lines_in_sync(self):
        profile = self.controller
        profile.set_enabled(True)
        profile.set_chat(True)
        now = int(time.time() * 1000) - 10
        friend = {"id": "1" * 32, "sender": "bob", "type": "text", "msg": "学习", "created_at": now}
        own = {"id": "2" * 32, "sender": "alice", "type": "text", "msg": "动漫", "created_at": now + 1}
        with patch.object(profile, "_database") as database:
            database.return_value.analysis_floor.return_value = 0
            database.return_value.observe_risk.return_value = False
            profile.observe_chat("group", "room", [friend, own])
            self.wait_for_worker()
            candidates, = database.return_value.add_chat.call_args.args
            self.assertEqual(len(candidates), 1)
            _, stamp, checkpoint, category = candidates[0]
            self.assertEqual((stamp, category), (now + 1, "anime"))
            self.assertRegex(checkpoint, r"^[0-9a-f]{32}$")
            self.assertNotEqual(checkpoint, own["id"])
            self.assertNotIn("room", repr(candidates))
            profile.observe_chat("group", "room", [friend, own])
            self.wait_for_worker()
            database.return_value.add_chat.assert_called_once()
            profile.set_chat(False)
            self.wait_for_worker()
            database.return_value.stop_chat.assert_called_once()
            profile.observe_chat("group", "room", [friend, own], confirmed=True)
            self.wait_for_worker()
            database.return_value.add_chat.assert_called_once()

    def test_preferences_buttons_and_existing_policy_callback(self):
        opened = []
        self.open_preferences(self.owner, self.controller, opened.append)
        from jimi_desktop_personalization import _Preferences

        dialog = self.owner.findChild(_Preferences)
        self.addCleanup(dialog.close)
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        self.assertTrue(buttons["同意"].isEnabled())
        self.assertTrue(buttons["不同意"].isEnabled())
        self.assertTrue(buttons["重建推荐画像"].isHidden())
        link = next(label for label in dialog.findChildren(QLabel) if "用户协议与隐私政策" in label.text())
        link.linkActivated.emit("policy")
        self.assertEqual(opened, [dialog])
        buttons["同意"].click()
        self.assertTrue(self.controller.consent)
        self.assertFalse(self.controller.chat_allowed)
        self.controller.set_chat(True)
        self.assertFalse(buttons["重建推荐画像"].isHidden())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as confirmation:
            buttons["重建推荐画像"].click()
            confirmation.assert_called_once()
        self.assertFalse(self.controller.pending_rebuild)
        buttons["不同意"].click()
        self.assertFalse(self.controller.consent)
        self.assertTrue(self.controller.pending_clear)
        self.wait_for_worker()

    def test_offline_clear_resumes_after_restart_for_the_same_account_only(self):
        from jimi_desktop_personalization import DesktopPersonalization

        self.controller.set_enabled(True)
        self.controller.set_enabled(False)
        self.assertTrue(self.controller._database().pending_reset())
        original = self.controller
        try:
            for phone, uid, pending in (("bob", "u2", False), ("alice", "u1", True)):
                with self.subTest(phone=phone):
                    profile = self.controller = DesktopPersonalization(
                        self.owner, self.directory.name, "http://offline.invalid", phone, uid, "",
                        is_current=lambda: True, chat_history=lambda: [])
                    self.wait_for_worker()
                    self.assertEqual(profile.pending_clear, pending)
                    profile.stop()
        finally:
            self.controller = original

    def test_another_devices_reset_invalidates_local_derived_state(self):
        profile = self.controller
        profile.set_enabled(True)
        profile.feed("dwell", {"kind": "text", "text": "美食"})
        self.wait_for_worker()
        epoch = profile._epoch
        self.assertIn("food", profile._short)
        profile._sync_complete(epoch, False, int(time.time() * 1000))
        self.assertEqual(profile._short, {})
        self.assertFalse(profile._allowed(epoch))

    def test_rebuild_requires_chat_consent_and_scans_after_ack_only(self):
        profile = self.controller
        profile.set_enabled(True)
        profile.rebuild()
        self.assertFalse(profile.pending_clear)
        profile.set_chat(True)
        with patch.object(profile, "scan_cached_chat") as scan:
            profile.rebuild()
            self.assertTrue(profile.pending_rebuild)
            self.assertTrue(profile._database().pending_rebuild())
            scan.assert_not_called()
            with patch.object(profile._database(), "sync") as sync:
                profile._endpoint = "https://fake.invalid"
                profile._token = "fixture"
                profile._sync_tick()
                self.wait_for_worker()
                scan.assert_not_called()
                self.assertTrue(profile.pending_rebuild)

                def acknowledge(*_):
                    profile._database()._change(lambda state: state.pop("reset", None))

                sync.side_effect = acknowledge
                profile._sync_tick()
                self.wait_for_worker()
                scan.assert_called_once_with()
                self.assertFalse(profile.pending_rebuild)
                profile.clear()
                self.wait_for_worker()
                scan.assert_called_once_with()
