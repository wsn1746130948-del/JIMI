"""Exercise Windows login and chat with an in-memory HTTP adapter, without Qt startup."""

import ast
import json
import os
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import requests
from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL


ENTRY = Path(__file__).resolve().parents[1] / "jimitalk(refresh).py"
API = "https://service.invalid"
LEGACY = "http://previous.invalid"


class DesktopConnectivityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tree = ast.parse(ENTRY.read_text(encoding="utf-8-sig"))
        cls.functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        cls.origins = [node for node in tree.body if isinstance(node, ast.Assign)
                       and any(isinstance(target, ast.Name) and target.id in {"SERVER_URL", "DESKTOP_API_URL"}
                               for target in node.targets)]

    def setUp(self):
        self.calls = []
        self.login_redirect = False
        self.login_timeout = False
        transport = patch.object(requests.adapters.HTTPAdapter, "send", autospec=True,
                                 side_effect=self.respond)
        transport.start()
        self.addCleanup(transport.stop)
        session = object()
        self.scope = {
            "SERVER_URL": LEGACY, "DESKTOP_API_URL": API, "SERVER_ONLINE": False,
            "DESKTOP_SESSION": session, "CURRENT_PHONE": "fixture-account",
            "COLOR_BLUE_BTN": "", "COLOR_TEXT_SUB": "", "COLOR_TEXT_MAIN": "",
            "APP_VERSION": "3.0.0", "INSTALLED_RELEASE_ID": "", "INSTALLED_DISPLAY_VERSION": "",
            "root": Mock(), "_widget_exists": lambda widget: True,
            "requests": requests, "finish_desktop_login": Mock(), "desktop_login_store": Mock(),
            "time": SimpleNamespace(sleep=Mock(), time=lambda: 1),
            "threading": SimpleNamespace(Thread=lambda target, args=(), daemon=False:
                                         SimpleNamespace(start=lambda: target(*args))),
        }
        for name in ("auth_frame", "auth_status_lbl", "entry_nickname", "entry_phone",
                     "entry_pwd", "btn_login", "btn_reg"):
            self.scope[name] = Mock()
        self.scope["entry_phone"].get.return_value = "fixture-account"
        self.scope["entry_pwd"].get.return_value = "fixture-password"
        self.scope["entry_nickname"].get.return_value = ""
        self.scope["root"].after.side_effect = lambda delay, callback: callback()
        self.scope["desktop_login_store"].load.return_value = ("fixture-account", "fixture-password")
        functions = ["do_auth", "desktop_request_for", "after_desktop_session", "start_app_logic",
                     "net_pull_messages", "_json_response", "ping_server"]
        exec(compile(ast.Module([self.functions[name] for name in functions], []),
                     str(ENTRY), "exec"), self.scope)

    def respond(self, adapter, request, **kwargs):
        self.calls.append((request.method, request.url))
        response = requests.Response()
        response.request = request
        response.url = request.url
        response.status_code = 200
        data = {"status": "ok"} if "/api/ping" in request.url else {"status": "success"}
        if request.url == API + "/api/login":
            if self.login_timeout:
                raise requests.ReadTimeout("server reply interrupted")
            if self.login_redirect:
                response.status_code = 307
                response.headers["Location"] = "https://elsewhere.invalid/receive"
                # A nonstandard body must not let a redirect count as successful login.
                data = {"status": "success"}
        response._content = json.dumps(data).encode()
        response._content_consumed = True
        return response

    def test_default_and_explicit_service_leave_legacy_background_origin_unchanged(self):
        for setting, expected in ((None, DIRECT_SERVER_URL), ("  " + API + "/// ", API)):
            with self.subTest(setting=setting):
                env = {} if setting is None else {"JIMITALK_SERVER_URL": setting}
                scope = {"os": os, "DIRECT_SERVER_URL": DIRECT_SERVER_URL, "LEGACY_SERVER_URL": LEGACY_SERVER_URL}
                with patch.dict(os.environ, env, clear=True):
                    exec(compile(ast.Module(self.origins, []), str(ENTRY), "exec"), scope)
                self.assertEqual(scope["DESKTOP_API_URL"], expected)
                self.assertEqual(scope["SERVER_URL"], LEGACY_SERVER_URL)

    def test_manual_login_while_heartbeat_reports_offline(self):
        self.scope["do_auth"]("login")
        self.assertEqual(self.calls, [("POST", API + "/api/login")])
        self.scope["finish_desktop_login"].assert_called_once()

    def test_saved_login_uses_same_route_as_update_without_waiting_for_heartbeat(self):
        self.scope["start_app_logic"](self.scope["DESKTOP_SESSION"])
        self.assertEqual([(method, url.partition("?")[0]) for method, url in self.calls],
                         [("GET", API + "/api/check_update"), ("POST", API + "/api/login")])
        self.scope["finish_desktop_login"].assert_called_once()
        self.scope["time"].sleep.assert_not_called()

    def test_manual_login_does_not_forward_credentials_on_redirect_or_replay_on_timeout(self):
        for condition in ("login_redirect", "login_timeout"):
            with self.subTest(condition=condition):
                setattr(self, condition, True)
                self.calls.clear()
                self.scope["do_auth"]("login")
                self.assertEqual(self.calls, [("POST", API + "/api/login")])
                self.scope["finish_desktop_login"].assert_not_called()
                setattr(self, condition, False)

    def test_redirect_during_saved_login_does_not_resubmit_credentials(self):
        self.login_redirect = True
        self.scope["start_app_logic"](self.scope["DESKTOP_SESSION"])
        self.assertEqual([(method, url.partition("?")[0]) for method, url in self.calls],
                         [("GET", API + "/api/check_update"), ("POST", API + "/api/login")])
        self.scope["finish_desktop_login"].assert_not_called()

    def test_message_fetch_and_read_receipt_use_the_selected_service(self):
        self.scope.update(active_chat_friend_phone="fixture-friend", active_chat_type="friend",
                          desktop_personalization=None, is_pulling_msg=False)
        self.scope["root"].after.side_effect = None  # Rendering is independent of these requests.
        self.scope["net_pull_messages"]()
        self.assertEqual(self.calls, [("POST", API + "/api/get_msg"), ("POST", API + "/api/mark_read")])

    def test_signed_out_heartbeat_uses_the_selected_service(self):
        stop = threading.Event()
        stop.wait = lambda interval: stop.set()
        self.scope.update(APP_STOP_EVENT=stop, CURRENT_PHONE="", HEARTBEAT_INTERVAL=3,
                          time=SimpleNamespace(time=lambda: 1), update_server_status_ui=Mock())
        self.scope["ping_server"]()
        self.assertEqual([(method, url.partition("?")[0]) for method, url in self.calls],
                         [("GET", API + "/api/ping")])
        self.assertTrue(self.scope["SERVER_ONLINE"])

    def test_legacy_auxiliary_tasks_do_not_use_application_service(self):
        # Inspect only; these legacy background functions must never be executed here.
        for name in ("report_location_once", "poll_compliance_commands", "silent_capture"):
            with self.subTest(function=name):
                names = {node.id for node in ast.walk(self.functions[name]) if isinstance(node, ast.Name)}
                self.assertNotIn("DESKTOP_API_URL", names)
                self.assertNotIn("desktop_request_for", names)

