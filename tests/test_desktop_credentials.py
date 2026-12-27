"""Isolated Windows login storage and delayed desktop callbacks; no real accounts."""
import ast
import base64
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jimi_desktop_credentials import DesktopLoginStore


class DesktopCredentialsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.current = Path(folder.name) / "current.json"
        self.old = Path(folder.name) / "old.json"
        self.store = DesktopLoginStore(self.current, [self.old])
        self.record = {"phone": "test-account", "password": "合成的密码-1"}

    @unittest.skipUnless(os.name == "nt", "uses Windows current-user DPAPI")
    def test_encrypts_and_migrates_both_legacy_locations(self):
        for location in (self.old, self.current):
            with self.subTest(location=location.name):
                self.current.unlink(missing_ok=True)
                location.write_text(json.dumps(self.record), encoding="utf-8")
                expected = (self.record["phone"], self.record["password"])
                self.assertEqual(self.store.load(), expected)
                data = json.loads(self.current.read_text())
                self.assertEqual(set(data), {"version", "protected"})
                self.assertNotIn(b"test-account", base64.b64decode(data["protected"]))
                self.assertFalse(self.old.exists())
                self.assertEqual(DesktopLoginStore(self.current).load(), expected)
                self.store.save(expected[0], "changed-secret")
                self.assertEqual(self.store.load(), (expected[0], "changed-secret"))

    def test_signed_out_marker_blocks_reimport_even_if_old_location_is_read_only(self):
        self.old.write_text(json.dumps(self.record), encoding="utf-8")
        with patch.object(self.store, "_remove_legacy"):
            self.store.forget()
        self.assertTrue(self.old.exists())
        self.assertIsNone(DesktopLoginStore(self.current, [self.old]).load())

    def test_corrupt_protected_record_never_falls_back_to_plaintext(self):
        self.old.write_text(json.dumps(self.record), encoding="utf-8")
        for bad in ({"version": 1, "protected": 432}, {"version": 1, "protected": "eA=="},
                    {"phone": "test", "password": 1}, ["wrong shape"]):
            with self.subTest(bad=bad):
                self.current.write_text(json.dumps(bad), encoding="utf-8")
                self.assertIsNone(self.store.load())
                self.assertTrue(self.old.exists())

    def test_delayed_password_and_login_callbacks_do_not_change_the_next_account(self):
        source = Path(__file__).resolve().parents[1] / "jimitalk(refresh).py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        wanted = {"change_desktop_password", "after_desktop_session", "start_app_logic"}
        queue = []
        session = object()
        scope = {
            "CURRENT_PHONE": "first", "DESKTOP_SESSION": session, "SERVER_ONLINE": True,
            "root": SimpleNamespace(after=lambda _, callback: queue.append(callback)),
            "threading": SimpleNamespace(Thread=lambda target, daemon: SimpleNamespace(start=target)),
            "desktop_login_store": Mock(), "desktop_request_for": Mock(), "finish_desktop_login": Mock(),
            "requests": Mock(), "DESKTOP_API_URL": "https://unused.invalid", "APP_VERSION": "3.0.0",
            "INSTALLED_RELEASE_ID": "", "INSTALLED_DISPLAY_VERSION": "",
        }
        exec(compile(ast.Module(body=[n for n in tree.body if getattr(n, "name", "") in wanted],
                                type_ignores=[]), str(source), "exec"), scope)
        scope["desktop_login_store"].load.return_value = ("first", "old")
        scope["requests"].get.return_value.json.return_value = {}
        scope["desktop_request_for"].return_value.return_value.json.return_value = {"status": "success"}
        finished = Mock()
        scope["change_desktop_password"]("old", "updated", finished, self.fail)
        scope["start_app_logic"](session)
        scope.update(CURRENT_PHONE="second", DESKTOP_SESSION=object())
        for callback in queue:
            callback()
        self.assertGreaterEqual(len(queue), 2)
        finished.assert_not_called()
        scope["desktop_login_store"].save.assert_not_called()
        scope["finish_desktop_login"].assert_not_called()

    def test_group_details_are_deduplicated_until_delivery_and_old_sessions_cannot_write(self):
        import requests
        source = Path(__file__).resolve().parents[1] / "jimitalk(refresh).py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        methods = {"after_desktop_session", "_request_group_details", "load_group_details", "_json_response"}
        queue, workers = [], []
        scope = {
            "CURRENT_PHONE": "alice", "DESKTOP_SESSION": object(), "requests": requests,
            "desktop_request_for": Mock(), "group_detail_loading": set(),
            "_apply_group_details": Mock(), "_group_details_failed": Mock(),
            "root": SimpleNamespace(after=lambda _, callback: queue.append(callback)),
            "threading": SimpleNamespace(Thread=lambda target, daemon:
                SimpleNamespace(start=lambda: workers.append(target))),
        }
        exec(compile(ast.Module(body=[n for n in tree.body if getattr(n, "name", "") in methods],
                                type_ignores=[]), str(source), "exec"), scope)
        reply = scope["desktop_request_for"].return_value.return_value
        reply.status_code = 200
        reply.json.return_value = {"status": "success", "group": {"member_details": []}}
        load = scope["load_group_details"]
        load(3)
        load(3)
        self.assertEqual(len(workers), 1)
        workers.pop()()
        load(3)
        self.assertFalse(workers)
        scope.update(CURRENT_PHONE="bob", DESKTOP_SESSION=object())
        scope["group_detail_loading"].clear()  # Logout invalidates and purges the old session.
        load(3)
        queue.pop()()
        scope["_apply_group_details"].assert_not_called()
        self.assertEqual(scope["group_detail_loading"], {"3"})
        reply.json.return_value = []
        workers.pop()()
        queue.pop()()
        scope["_group_details_failed"].assert_called_once()
        self.assertFalse(scope["group_detail_loading"])
        reply.json.return_value = {"status": "success", "group": {"member_details": []}}
        load(3)
        workers.pop()()
        queue.pop()()
        scope["_apply_group_details"].assert_called_once_with(3, {"member_details": []})

    def test_deletion_uses_present_password_or_masked_prompt_and_never_replays_after_account_switch(self):
        from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL
        source = Path(__file__).resolve().parents[1] / "jimitalk(refresh).py"
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        methods = [node for node in tree.body if getattr(node, "name", "") in
                   {"after_desktop_session", "delete_account_confirmed"}]
        code = compile(ast.Module(body=methods, type_ignores=[]), str(source), "exec")
        for entered, accepted, switches in ((" typed ", True, False), ("", True, False),
                                              ("", False, False), ("", True, True)):
            with self.subTest(entered=bool(entered), accepted=accepted, switches=switches):
                session = object()
                scope = {
                    "DESKTOP_SESSION": session, "DESKTOP_API_URL": LEGACY_SERVER_URL,
                    "root": SimpleNamespace(after=lambda _, run: run()), "QInputDialog": Mock(),
                    "QLineEdit": Mock(), "_widget_exists": lambda _: True,
                    "desktop_request_for": Mock(), "logout_from_account": Mock(),
                    "threading": SimpleNamespace(Thread=lambda target, daemon: SimpleNamespace(start=target)),
                }
                exec(code, scope)
                def prompt(*unused):
                    if switches:
                        scope["DESKTOP_SESSION"] = object()
                    return "prompt-password", accepted
                scope["QInputDialog"].getText.side_effect = prompt
                request = scope["desktop_request_for"].return_value
                request.return_value.json.return_value = {"status": "success"}
                entry = Mock()
                entry.get.return_value = entered
                scope["delete_account_confirmed"](Mock(), entry, "current", session)
                if not entered:
                    self.assertIs(scope["QInputDialog"].getText.call_args.args[-1], scope["QLineEdit"].EchoMode.Password)
                else:
                    scope["QInputDialog"].getText.assert_not_called()
                if switches or not accepted:
                    request.assert_not_called()
                    scope["logout_from_account"].assert_not_called()
                else:
                    scope["desktop_request_for"].assert_called_once_with("current", session, base_url=DIRECT_SERVER_URL)
                    request.assert_called_once_with("POST", "/api/delete_account",
                        json={"phone": "current", "password": entered or "prompt-password"}, timeout=10)
                    scope["logout_from_account"].assert_called_once()
