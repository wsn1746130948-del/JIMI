"""Android control actions exercised without production accounts or a device."""
from __future__ import annotations

import asyncio
import inspect
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.error import HTTPError, URLError

import jimi_remote_control as remote


TOKEN = "a" * 64
ROOT = Path(__file__).resolve().parents[1]


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class AdminWritesTransportTests(unittest.TestCase):
    def test_post_uses_bearer_and_json_but_pairing_only_uses_short_ticket(self):
        requests = []
        def open_request(request, **kwargs):
            requests.append(request)
            return Response(b'{"status":"success"}')
        opener = SimpleNamespace(open=open_request)
        with patch.object(remote, "build_opener", return_value=opener):
            remote.AdminClient("http://example.invalid:5000", TOKEN).post("actions/user.ban",
                                                                          {"values": {"reason": "测试"}})
            remote.AdminClient.pairing("http://example.invalid:5000", "pairing/request",
                                      {"code": "12345678", "device_name": "fixture phone"})
        self.assertEqual(requests[0].get_header("Authorization"), "Bearer " + TOKEN)
        self.assertEqual(json.loads(requests[0].data)["values"], {"reason": "测试"})
        self.assertIsNone(requests[1].get_header("Authorization"))
        self.assertEqual(requests[1].get_method(), "POST")
        with self.assertRaises(remote.RemoteError):
            remote.AdminClient.pairing("http://example.invalid", "actions/user.ban", {})

    def test_unknown_write_result_is_not_retried_or_reported_as_unexecuted(self):
        opener = Mock()
        opener.open.side_effect = URLError("fixture disconnect")
        with patch.object(remote, "build_opener", return_value=opener):
            with self.assertRaisesRegex(remote.RemoteError, "结果暂时无法确认"):
                remote.AdminClient("http://example.invalid", TOKEN).post("actions/user.plus", {})
        self.assertEqual(opener.open.call_count, 1)

    def test_conflict_can_be_handled_without_resubmitting(self):
        opener = Mock()
        stream = io.BytesIO(json.dumps({"status": "error", "code": "CONFLICT", "msg": "内容已更新"}).encode())
        opener.open.side_effect = HTTPError("http://example.invalid", 409, "fixture", {}, stream)
        with patch.object(remote, "build_opener", return_value=opener):
            with self.assertRaisesRegex(remote.RemoteError, "刷新管理表单") as raised:
                remote.AdminClient("http://example.invalid", TOKEN).post("actions/announcement.save", {})
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.code, "CONFLICT")
        self.assertTrue(stream.closed)

    def test_large_update_file_is_sent_in_bounded_chunks_and_can_cancel(self):
        with tempfile.TemporaryDirectory(prefix=".remote-chunks-", dir=ROOT) as folder:
            filename = Path(folder) / "fixture.apk"
            filename.write_bytes(b"x" * (5 * 1024 * 1024 + 31))
            client = remote.AdminClient("http://example.invalid", TOKEN)
            client.post = Mock(return_value={"upload": {"id": "fixture-upload", "chunk_size": 4194304}})
            blocks, progress = [], []
            def put(method, path, **kwargs):
                blocks.append(kwargs["binary"])
                return {"upload": {"offset": kwargs["params"]["offset"] + len(blocks[-1])}}
            client._request = Mock(side_effect=put)
            self.assertEqual(client.upload_file(str(filename), progress=lambda a, b: progress.append((a, b))),
                             "fixture-upload")
            self.assertEqual([len(block) for block in blocks], [4194304, 1048607])
            self.assertEqual(progress[-1], (filename.stat().st_size, filename.stat().st_size))
            with self.assertRaisesRegex(remote.RemoteError, "已取消"):
                client.upload_file(str(filename), cancelled=lambda: True)
            self.assertEqual(client.post.call_args.args[0], "uploads/fixture-upload/cancel")


class RemoteControlsUITests(unittest.IsolatedAsyncioTestCase):
    def app(self, section="users"):
        import flet as ft
        page = SimpleNamespace(controls=[], update=Mock(), show_dialog=Mock(), pop_dialog=Mock())
        app = remote.RemoteControlApp(page, ft=ft)
        app._render = Mock()
        app.connected, app.current_view = True, section
        app.client = Mock(spec=remote.AdminClient)
        app.selected, app.level = {"id": "fixture-user", "nickname": "测试用户"}, "detail"
        return app

    @staticmethod
    async def deferred(action, *args, **kwargs):
        value = action(*args, **kwargs)
        return await value if inspect.isawaitable(value) else value

    def schema(self, destructive=False):
        return {"id": "user.ban", "title": "封禁用户", "destructive": destructive,
                "fields": [{"name": "reason", "label": "理由", "type": "textarea", "required": True},
                           {"name": "amount", "label": "时长", "type": "integer", "value": 2},
                           {"name": "enabled", "label": "开关", "type": "boolean", "value": True},
                           {"name": "mode", "label": "模式", "type": "choice", "value": "chat",
                            "options": [{"value": "chat", "label": "聊天封禁"}]},
                           {"name": "config", "label": "配置", "type": "json", "value": {"x": 1}},
                           {"name": "password", "label": "密码", "type": "password", "value": "must-not-display"}]}

    async def test_forms_only_load_when_management_is_explicitly_opened(self):
        app = self.app()
        origin = app.detail_page
        app.client.get.return_value = {"forms": [self.schema()], "revision": "fixture-rev"}
        app.client.get.assert_not_called()
        await app.open_manage()
        app.client.get.assert_called_once_with("manage/users", target_id="fixture-user")
        self.assertEqual(app.level, "manage")
        app.choose_form(app.forms[0])
        self.assertEqual(app.form_inputs["password"].value, "")
        app.form_inputs["reason"].value = "测试"
        self.assertEqual(app.collect_form_values(), {"reason": "测试", "amount": 2, "enabled": True,
                                                    "mode": "chat", "config": {"x": 1}, "password": ""})
        self.assertTrue(app._form_screen())
        await app.back()
        await app.back()
        self.assertEqual(app.level, "detail")
        self.assertIs(app.detail_page, origin)
        self.assertEqual(app.client.get.call_count, 1)

    async def test_required_and_json_validation_stop_before_any_post(self):
        app = self.app()
        app.choose_form(self.schema())
        await app.submit_form()
        app.client.post.assert_not_called()
        app.form_inputs["reason"].value = "测试"
        app.form_inputs["config"].value = "not JSON"
        await app.submit_form()
        app.client.post.assert_not_called()
        self.assertTrue(app.error)

    async def test_uncertain_retry_reuses_request_id_and_changed_values_get_a_new_id(self):
        app = self.app()
        app.manage_target, app.manage_revision = "fixture-user", "fixture-rev"
        app.choose_form(self.schema())
        app.client.post.side_effect = remote.RemoteError("结果不确定，请刷新")
        values = {"reason": "same", "amount": 2}
        await app.execute_form(values, confirmed=True)
        await app.execute_form(dict(values), confirmed=True)
        first, second = [call.args[1] for call in app.client.post.call_args_list]
        self.assertEqual(first["request_id"], second["request_id"])
        self.assertEqual(first["target_id"], "fixture-user")
        self.assertEqual(first["revision"], "fixture-rev")
        await app.execute_form({**values, "reason": "changed"}, confirmed=True)
        self.assertNotEqual(first["request_id"], app.client.post.call_args.args[1]["request_id"])
        self.assertFalse(app.write_busy)

    async def test_destructive_action_needs_explicit_confirmation_and_busy_blocks_navigation(self):
        app = self.app()
        app.choose_form(self.schema(destructive=True))
        app.form_inputs["reason"].value = "测试"
        app.client.post.side_effect = remote.RemoteError("fixture failed")
        await app.submit_form()
        app.client.post.assert_not_called()
        dialog = app.page.show_dialog.call_args.args[0]
        await dialog.actions[1].on_click(None)
        self.assertTrue(app.client.post.call_args.args[1]["confirmed"])
        app.write_busy = True
        await app.show_category("overview")
        await app.back()
        self.assertEqual(app.current_view, "users")
        self.assertEqual(app.level, "form")
        await app.disconnect()
        self.assertFalse(app.write_busy)
        self.assertEqual(app.form_inputs, {})
        self.assertIsNone(app.client)

    def login_app(self):
        app = self.app()
        app.connected, app.client = False, None
        app.username_input.value = "admin-fixture"
        app.password_input.value = "fixture-secret"
        app._preferences = SimpleNamespace(get=AsyncMock(return_value=None),
                                           set=AsyncMock(return_value=True))
        return app

    @staticmethod
    def public_certificate():
        import ssl
        return ssl.DER_cert_to_PEM_cert(b"fixture-public-certificate")

    def transport(self):
        transport = Mock()
        transport.token = ""
        def request(method, path, **kwargs):
            if path == "auth/login":
                return {"status": "success", "token": TOKEN,
                        "principal": {"id": "fixture", "username": "admin-fixture"}, "expires_at": 999}
            if path == "status":
                return {"status": "success", "server": {"registered_users": 2}}
            return {"status": "success"}
        transport.request.side_effect = request
        return transport

    async def test_first_login_never_sends_password_before_identity_confirmation(self):
        app, certificate, transport = self.login_app(), self.public_certificate(), self.transport()
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type:
            transport_type.fetch_identity.return_value = {"certificate": certificate}
            transport_type.return_value = transport
            await app.connect()
            self.assertFalse(app.connected)
            transport_type.assert_not_called()
            transport.request.assert_not_called()
            dialog = app.page.show_dialog.call_args.args[0]
            self.assertEqual(dialog.title.value, "核对服务器身份")
            await dialog.actions[1].on_click(None)
        self.assertTrue(app.connected)
        self.assertEqual(app.principal["username"], "admin-fixture")
        self.assertEqual(app.password_input.value, "")
        self.assertIs(app.client.transport, transport)
        self.assertEqual(transport.token, TOKEN)
        transport.request.assert_any_call("POST", "auth/login",
            values={"username": "admin-fixture", "password": "fixture-secret"})
        app._preferences.set.assert_awaited_once_with(app._pin_key(app.url_input.value), certificate)
        self.assertNotIn("fixture-secret", str(app._preferences.set.call_args))
        self.assertNotIn("admin-fixture", str(app._preferences.set.call_args))

    async def test_saved_public_pin_skips_prompt_but_changed_pin_never_silently_replaces(self):
        certificate, transport = self.public_certificate(), self.transport()
        app = self.login_app()
        app._preferences.get.return_value = certificate
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type:
            transport_type.fetch_identity.return_value = {"certificate": certificate}
            transport_type.return_value = transport
            await app.connect()
        self.assertTrue(app.connected)
        app.page.show_dialog.assert_not_called()
        changed = self.login_app()
        changed._preferences.get.return_value = "old-server-certificate"
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type:
            transport_type.fetch_identity.return_value = {"certificate": certificate}
            await changed.connect()
            dialog = changed.page.show_dialog.call_args.args[0]
            self.assertEqual(dialog.title.value, "服务器身份已改变")
            transport_type.assert_not_called()
            changed._preferences.set.assert_not_called()
            await dialog.actions[0].on_click(None)
        self.assertFalse(changed.connected)
        self.assertFalse(changed.login_busy)
        self.assertEqual(changed.password_input.value, "")

    async def test_cancelled_identity_check_cannot_reopen_trust_or_send_credentials(self):
        app = self.login_app()
        future = asyncio.get_running_loop().create_future()
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type, \
             patch("asyncio.to_thread", new=self.deferred):
            transport_type.fetch_identity.return_value = future
            task = asyncio.create_task(app.connect())
            await asyncio.sleep(0)
            await app.cancel_login()
            future.set_result({"certificate": self.public_certificate()})
            await task
        app.page.show_dialog.assert_not_called()
        self.assertFalse(app.connected)
        self.assertIsNone(app.client)

    async def test_password_cleared_while_login_is_running_and_late_session_is_revoked(self):
        app, certificate, transport = self.login_app(), self.public_certificate(), self.transport()
        app._preferences.get.return_value = certificate
        future = asyncio.get_running_loop().create_future()
        transport.request.side_effect = lambda method, path, **kwargs: future if path == "auth/login" else {}
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type, \
             patch("asyncio.to_thread", new=self.deferred):
            transport_type.fetch_identity.return_value = {"certificate": certificate}
            transport_type.return_value = transport
            task = asyncio.create_task(app.connect())
            await asyncio.sleep(0)
            self.assertEqual(app.password_input.value, "")
            await app.cancel_login()
            future.set_result({"token": TOKEN, "principal": {"id": "fixture", "username": "admin"}})
            await task
        self.assertFalse(app.connected)
        self.assertIsNone(app.client)
        transport.request.assert_any_call("POST", "auth/logout", values={})
        transport.close.assert_called_once()

    async def test_status_failure_does_not_repeat_successful_login(self):
        from jimi_remote_transport import TransportError
        app, certificate, transport = self.login_app(), self.public_certificate(), self.transport()
        app._preferences.get.return_value = certificate
        original = transport.request.side_effect
        transport.request.side_effect = lambda method, path, **kwargs: (
            original(method, path, **kwargs) if path != "status" else
            (_ for _ in ()).throw(TransportError("fixture status timeout")))
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type:
            transport_type.fetch_identity.return_value = {"certificate": certificate}
            transport_type.return_value = transport
            await app.connect()
            self.assertTrue(app.connected)
            await app.refresh()
        self.assertEqual(sum(call.args[1] == "auth/login" for call in transport.request.call_args_list), 1)
        self.assertEqual(app.password_input.value, "")

    async def test_double_confirmation_cannot_create_two_login_sessions(self):
        app, certificate, transport = self.login_app(), self.public_certificate(), self.transport()
        future = asyncio.get_running_loop().create_future()
        transport.request.side_effect = lambda method, path, **kwargs: (
            future if path == "auth/login" else {"status": "success", "server": {}})
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type, \
             patch("asyncio.to_thread", new=self.deferred):
            transport_type.fetch_identity.return_value = {"certificate": certificate}
            transport_type.return_value = transport
            await app.connect()
            approve = app.page.show_dialog.call_args.args[0].actions[1].on_click
            first = asyncio.create_task(approve(None))
            await asyncio.sleep(0)
            await approve(None)
            self.assertEqual(transport.request.call_count, 1)
            future.set_result({"token": TOKEN, "principal": {"id": "fixture", "username": "admin"}})
            await first
        self.assertTrue(app.connected)
        self.assertEqual(sum(call.args[1] == "auth/login" for call in transport.request.call_args_list), 1)

    async def test_audit_pages_require_manual_click_and_have_no_management_form(self):
        app = self.app("audit")
        app.level, app.selected = "directory", None
        app.client.get.return_value = {"items": [{"actor": "fixture", "event": "查看了服务器"}],
                                       "next_cursor": 11, "has_more": True}
        await app.load_directory()
        app.client.get.assert_called_once_with("audit", cursor=0, q="")
        self.assertFalse(app._can_manage())
        self.assertTrue(app.directory.has_more)
        self.assertEqual(len(app.directory.items), 1)

    async def test_publish_job_is_polled_before_list_refresh(self):
        app = self.app("updates")
        app.selected, app.level = None, "directory"
        app.choose_form({"id": "update.publish_url", "title": "发布更新", "fields": []})
        app.client.post.return_value = {"job": {"id": "fixture-job", "state": "running"}}
        app.client.get.side_effect = [{"job": {"id": "fixture-job", "state": "running"}},
                                      {"job": {"id": "fixture-job", "state": "done", "msg": "发布完成"}},
                                      {"items": [], "next_cursor": None, "has_more": False}]
        with patch("asyncio.sleep", new=AsyncMock()):
            await app.execute_form({}, confirmed=True)
        self.assertEqual(app.client.get.call_args_list[0].args[0], "manage/jobs/fixture-job")
        self.assertEqual(app.client.get.call_args_list[1].args[0], "manage/jobs/fixture-job")
        self.assertEqual(app.client.get.call_args_list[2].args[0], "sections/updates")
        self.assertFalse(app.write_busy)
        self.assertEqual(app.message, "发布完成")


if __name__ == "__main__":
    unittest.main()
