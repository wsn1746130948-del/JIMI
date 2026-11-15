# 测试阅读说明：本文件覆盖“未登录或退出后的连接状态”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Signed-out reconnect requests use local responses, never a real server."""

from __future__ import annotations

import io
import json
from pathlib import Path
import socket
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_ui_versions as support

app = support.app
ft = support.ft


class SignedOutReconnectTests(unittest.IsolatedAsyncioTestCase):
    make_ui = support.UIVersionTests.make_ui

    def setUp(self):
        temporary_root = Path("D:/JIMI备份")
        temporary_root.mkdir(parents=True, exist_ok=True)
        self.tasktemp = tempfile.TemporaryDirectory(
            prefix="jimi-signed-out-reconnect-", dir=temporary_root)
        self.addCleanup(self.tasktemp.cleanup)
        environment = patch.dict("os.environ", {
            "FLET_APP_STORAGE_DATA": self.tasktemp.name,
            "JIMITALK_SERVER_URL": "http://127.0.0.1:1",
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.requests = []
        request_guard = patch.object(app.urllib.request, "urlopen", side_effect=self.respond)
        request_guard.start()
        self.addCleanup(request_guard.stop)
        socket_guard = patch.object(socket.socket, "connect", side_effect=
                                    AssertionError("Reconnect test attempted network IO"))
        socket_guard.start()
        self.addCleanup(socket_guard.stop)

    def respond(self, request, **kwargs):
        self.requests.append(request)
        path = app.urllib.parse.urlsplit(request.full_url).path
        responses = {
            "/api/login": {"status": "success", "phone": "13900000000",
                           "nickname": "隔离重连用户"},
            "/api/policies": {"status": "success", "version": "fixture-policy"},
            "/api/check_update": {"status": "success", "channel": "mobile",
                                  "update_available": False},
        }
        if path not in responses:
            raise AssertionError(f"Unexpected request: {path}")
        return io.BytesIO(json.dumps(responses[path]).encode("utf-8"))

    async def assert_signed_out_requests_resume(self, event):
        ui = self.make_ui("legacy", seeded=False)
        self.assertEqual(ui.phone, "")
        ui.stop()
        ui.page.scheduled.clear()
        self.assertTrue(ui._stopped)

        if event == "connect":
            await ui.page.on_connect(None)
        else:
            await ui.page.on_app_lifecycle_state_change(SimpleNamespace(state=event))

        # Exercise the real worker/client path instead of mocking call_api:
        # signed-out recovery must permit public requests before a login exists.
        login = await ui.call_api(ui.api.login, "13900000000", "offline-fixture")
        policies = await ui.call_api(ui.api.get_policies)
        update = await ui.call_api(ui.api.check_mobile_update)
        self.assertEqual(login["phone"], "13900000000")
        self.assertEqual(policies["version"], "fixture-policy")
        self.assertIs(update["update_available"], False)
        self.assertFalse(ui._stopped)
        self.assertEqual(ui.phone, "")  # Requesting login alone does not create a session.
        self.assertEqual(len(self.requests), 3)
        self.assertTrue(all(not request.get_header("X-jimi-account")
                            for request in self.requests))
        self.assertFalse(ui._heartbeat_started)
        self.assertFalse(ui._contacts_poll_started)
        self.assertFalse(any(handler.__name__ in {"heartbeat_loop", "contacts_poll_loop"}
                             for handler, _args, _kwargs in ui.page.scheduled))

    async def test_signed_out_transport_reconnect_restores_login_policy_and_update(self):
        await self.assert_signed_out_requests_resume("connect")

    async def test_signed_out_app_resume_restores_login_policy_and_update(self):
        await self.assert_signed_out_requests_resume(ft.AppLifecycleState.RESUME)

    async def test_signed_out_app_show_restores_login_policy_and_update(self):
        await self.assert_signed_out_requests_resume(ft.AppLifecycleState.SHOW)

    async def test_signed_in_reconnect_still_restarts_account_polling(self):
        ui = self.make_ui("legacy", seeded=True)
        ui.stop()
        ui.page.scheduled.clear()
        await ui.page.on_connect(None)
        self.assertFalse(ui._stopped)
        self.assertTrue(ui._heartbeat_started)
        self.assertTrue(ui._contacts_poll_started)
        handlers = [handler.__name__ for handler, _args, _kwargs in ui.page.scheduled]
        self.assertEqual(handlers.count("heartbeat_loop"), 1)
        self.assertEqual(handlers.count("contacts_poll_loop"), 1)
        self.assertEqual(self.requests, [])

    async def test_update_check_remains_available_while_agreement_is_pending(self):
        ui = self.make_ui("legacy", seeded=True)
        ui._policy_target_version = "fixture-new-policy"
        ui._policy_accepted_version = "fixture-previous-policy"
        self.assertTrue(ui._policy_pending())

        update = await ui.call_api(ui.api.check_mobile_update)
        self.assertIs(update["update_available"], False)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(ui._policy_target_version, "fixture-new-policy")
        self.assertEqual(ui._policy_accepted_version, "fixture-previous-policy")
        self.assertTrue(ui._policy_pending())
        with self.assertRaises(app.ApiError) as caught:
            await ui.call_api(ui.api.get, "/api/video_db")
        self.assertEqual(caught.exception.code, "POLICY_REQUIRED")
        self.assertEqual(len(self.requests), 1)

    async def test_update_check_remains_available_while_account_is_fully_banned(self):
        ui = self.make_ui("legacy", seeded=True)
        status = {"mode": "full", "message": "隔离测试封禁原因"}
        ui._full_account_ban = dict(status)

        update = await ui.call_api(ui.api.check_mobile_update)
        self.assertIs(update["update_available"], False)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(ui._full_account_ban, status)
        with self.assertRaises(app.ApiError) as caught:
            await ui.call_api(ui.api.get, "/api/video_db")
        self.assertEqual(caught.exception.code, "ACCOUNT_FULL_BANNED")
        self.assertEqual(ui._full_account_ban, status)
        self.assertEqual(len(self.requests), 1)


if __name__ == "__main__":
    unittest.main()
