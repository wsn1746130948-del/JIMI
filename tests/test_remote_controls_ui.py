"""Android control actions exercised without production accounts or a device."""
from __future__ import annotations

import asyncio
import inspect
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import jimi_remote_control as remote
from jimi_remote_transport import TransportError


TOKEN = "a" * 64
ROOT = Path(__file__).resolve().parents[1]


class AdminWritesTransportTests(unittest.TestCase):
    def test_writes_require_an_encrypted_connection(self):
        with patch("jimi_remote_transport.build_opener") as opener:
            with self.assertRaisesRegex(remote.RemoteError, "加密管理连接"):
                remote.AdminClient("http://example.invalid", TOKEN).post("actions/user.ban", {"reason": "测试"})
        opener.assert_not_called()

    def test_unknown_write_result_is_not_retried(self):
        channel = Mock()
        channel.request.side_effect = TransportError("操作结果暂时无法确认")
        with self.assertRaisesRegex(remote.RemoteError, "结果暂时无法确认"):
            remote.AdminClient("http://example.invalid", TOKEN, transport=channel).post("actions/user.plus", {})
        self.assertEqual(channel.request.call_count, 1)

    def test_conflict_can_be_handled_without_resubmitting(self):
        channel = Mock()
        channel.request.side_effect = TransportError("请刷新管理表单", status_code=409, code="CONFLICT")
        with self.assertRaisesRegex(remote.RemoteError, "刷新管理表单") as raised:
            remote.AdminClient("http://example.invalid", TOKEN, transport=channel).post("actions/announcement.save", {})
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.code, "CONFLICT")
        self.assertEqual(channel.request.call_count, 1)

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

    async def test_launch_schedules_automatic_lookup_and_displays_only_login_fields(self):
        import flet as ft
        page = SimpleNamespace(controls=[], update=Mock(), run_task=Mock())
        await remote.main(page)
        prepare = page.run_task.call_args.args[0]
        app = prepare.__self__
        controls = app._screen()[0].content.controls
        self.assertEqual([type(c) for c in controls], [ft.TextField, ft.TextField, ft.FilledButton])
        self.assertEqual([c.label for c in controls[:2]], ["管理账号", "管理密码"])
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type:
            transport_type.fetch_identity.return_value = {"certificate": self.public_certificate()}
            await prepare()
            transport_type.fetch_identity.assert_called_once_with(remote.DEFAULT_SERVER_URL)
            transport_type.assert_not_called()
        self.assertFalse(app.connected)
        self.assertFalse(app.error)

    async def test_login_waits_for_shared_verification_and_cannot_double_submit(self):
        app, certificate, transport = self.login_app(), self.public_certificate(), self.transport()
        verified = asyncio.get_running_loop().create_future()
        started = asyncio.Event()
        def fetch(server):
            started.set()
            return verified
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type, \
             patch("asyncio.to_thread", new=self.deferred):
            transport_type.fetch_identity.side_effect = fetch
            transport_type.return_value = transport
            warmup = asyncio.create_task(app.prepare_server())
            await started.wait()
            login = asyncio.create_task(app.connect())
            await asyncio.sleep(0)
            await app.connect()
            transport.request.assert_not_called()
            self.assertEqual(app.password_input.value, "")
            verified.set_result({"certificate": certificate})
            await asyncio.gather(warmup, login)
        app.page.show_dialog.assert_not_called()
        transport_type.fetch_identity.assert_called_once_with(remote.DEFAULT_SERVER_URL)
        transport_type.assert_called_once_with(remote.DEFAULT_SERVER_URL, certificate)
        self.assertTrue(app.connected)
        self.assertEqual(app.principal["username"], "admin-fixture")
        self.assertIs(app.client.transport, transport)
        self.assertEqual(transport.token, TOKEN)
        transport.request.assert_any_call("POST", "auth/login",
            values={"username": "admin-fixture", "password": "fixture-secret"})
        self.assertEqual(sum(call.args[1] == "auth/login" for call in transport.request.call_args_list), 1)

    async def test_unverifiable_server_never_receives_credentials_retry_can_recover(self):
        from jimi_remote_transport import TransportError
        app, transport = self.login_app(), self.transport()
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type:
            transport_type.fetch_identity.side_effect = [TransportError("无法验证服务器身份。"),
                                                        {"certificate": self.public_certificate()}]
            transport_type.return_value = transport
            await app.connect()
            self.assertFalse(app.connected)
            self.assertFalse(app.login_busy)
            self.assertEqual(app.password_input.value, "")
            transport_type.assert_not_called()
            transport.request.assert_not_called()
            app.password_input.value = "fixture-secret"
            await app.connect()
        self.assertTrue(app.connected)
        app.page.show_dialog.assert_not_called()

    async def test_disconnect_during_identity_verification_cannot_send_credentials(self):
        app = self.login_app()
        verified = asyncio.get_running_loop().create_future()
        started = asyncio.Event()
        def fetch(server):
            started.set()
            return verified
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type, \
             patch("asyncio.to_thread", new=self.deferred):
            transport_type.fetch_identity.side_effect = fetch
            login = asyncio.create_task(app.connect())
            await started.wait()
            await app.on_disconnect()
            verified.set_result({"certificate": self.public_certificate()})
            await login
            transport_type.assert_not_called()
        self.assertFalse(app.connected)
        self.assertIsNone(app.client)

    async def test_password_cleared_while_login_is_running_and_late_session_is_revoked(self):
        app, certificate, transport = self.login_app(), self.public_certificate(), self.transport()
        reply = asyncio.get_running_loop().create_future()
        sent = asyncio.Event()
        def request(method, path, **kwargs):
            if path == "auth/login":
                sent.set()
                return reply
            return {}
        transport.request.side_effect = request
        with patch("jimi_remote_transport.SecureAdminTransport") as transport_type, \
             patch("asyncio.to_thread", new=self.deferred):
            transport_type.fetch_identity.return_value = {"certificate": certificate}
            transport_type.return_value = transport
            login = asyncio.create_task(app.connect())
            await sent.wait()
            self.assertEqual(app.password_input.value, "")
            await app.on_disconnect()
            reply.set_result({"token": TOKEN, "principal": {"id": "fixture", "username": "admin"}})
            await login
        self.assertFalse(app.connected)
        self.assertIsNone(app.client)
        transport.request.assert_any_call("POST", "auth/logout", values={})
        transport.close.assert_called_once()

    async def test_status_failure_does_not_repeat_successful_login(self):
        from jimi_remote_transport import TransportError
        app, certificate, transport = self.login_app(), self.public_certificate(), self.transport()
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
