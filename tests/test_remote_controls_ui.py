# 测试阅读说明：本文件覆盖“远控各功能页面布局与入口”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Android control actions exercised without production accounts or a device."""
from __future__ import annotations

import asyncio
import copy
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

    def test_cover_upload_checks_size_and_format_before_transmitting(self):
        with tempfile.TemporaryDirectory(prefix=".cover-upload-", dir=ROOT) as folder:
            path = Path(folder) / "cover.png"
            path.write_bytes(b"fixture")
            client = remote.AdminClient("http://example.invalid", TOKEN)
            client.post = Mock(return_value={"upload": {"id": "cover", "chunk_size": 4194304}})
            client._request = Mock(return_value={"upload": {"offset": 7}})
            self.assertEqual(client.upload_file(str(path), purpose="function_cover"), "cover")
            self.assertEqual(client.post.call_args.args[1]["purpose"], "function_cover")
            client.post.reset_mock()
            with path.open("wb") as stream:
                stream.truncate(8 * 1024 * 1024 + 1)
            with self.assertRaisesRegex(remote.RemoteError, "封面"):
                client.upload_file(str(path), purpose="function_cover")
            bad = Path(folder) / "not-an-image.zip"
            bad.write_bytes(b"fixture")
            with self.assertRaisesRegex(remote.RemoteError, "封面"):
                client.upload_file(str(bad), purpose="function_cover")
            client.post.assert_not_called()


class RemoteControlsUITests(unittest.IsolatedAsyncioTestCase):
    async def test_foreground_review_badges_update_without_rebuilding_page(self):
        app = self.app("more")
        app.level = "directory"
        app._screen()
        wake = asyncio.Event()
        painted = asyncio.Event()
        app.page.update.side_effect = lambda *args: painted.set()
        app.client.get.return_value = {"feedback": {"new": 1, "pending": 2}, "appeals": {"pending": 1}}
        task = asyncio.create_task(app._watch_review_counts(app.client, app.context.session, wake))
        try:
            await asyncio.wait_for(painted.wait(), 3)
            badges = {key: control.badge.label for control, key in app._badge_targets}
            self.assertEqual(badges, {"feedback": "3", "appeals": "1"})
            self.assertEqual(app.review_counts["all"], 4)
            painted.clear()
            app.client.get.return_value = {"feedback": {"new": 0, "pending": 0}, "appeals": {"pending": 0}}
            wake.set()
            await asyncio.wait_for(painted.wait(), 3)
            self.assertTrue(all(control.badge is None for control, _ in app._badge_targets))
            app._render.assert_not_called()
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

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

    async def test_oxygen_directory_and_selected_post_management(self):
        app = self.app("oxygen_posts")
        app.selected, app.level = None, "directory"
        item = {"id": "7", "title": "", "text": "正文", "author_name": "测试用户",
                "created_at": 1700000000, "hidden": False}
        app.client.get.return_value = {"items": [item], "has_more": False, "next_cursor": None}
        await app.load_directory()
        app.client.get.assert_called_once_with("sections/oxygen_posts", cursor=0, q="")
        self.assertTrue(app._can_manage())
        self.assertTrue(app._screen())
        app.client.get.return_value = {"item": item}
        await app.select_item(item)
        app.client.get.assert_called_with("sections/oxygen_posts/7")
        self.assertTrue(app._can_manage())
        self.assertTrue(app._detail_controls())
        app.detail_data["hidden"] = True
        self.assertFalse(app._can_manage())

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

    async def test_feature_switch_category_opens_boolean_controls_and_releases_old_form_data(self):
        app = self.app("feedback")
        app.manage_origin = {"detail_data": {"_image": b"previous image"}}
        app.form_files = {"image": b"previous upload"}
        app._submission_uploads = {"image": b"previous upload"}
        schema = {"id": "feature_flags.save", "title": "手机功能开关", "destructive": False,
                  "fields": [{"name": "chat", "label": "聊天", "type": "boolean", "value": True,
                              "group": "主界面"}]}
        app.client.get.return_value = {"forms": [schema], "revision": "fixture-revision"}
        await app.show_category("feature_flags")
        app.client.get.assert_called_once_with("manage/feature_flags", target_id="")
        self.assertEqual(app.level, "form")
        self.assertEqual(app.form_files, {})
        self.assertEqual(app.manage_origin["detail_data"], {})
        app.form_inputs["chat"].value = False
        self.assertEqual(app.collect_form_values(), {"chat": False})
        self.assertTrue(app._form_screen())
        await app.show_category("more")
        self.assertEqual(app.forms, [])
        self.assertEqual(app.form_inputs, {})
        self.assertIsNone(app.manage_origin)

    async def test_feature_coverage_keeps_old_server_schema_and_submission_unchanged(self):
        import flet as ft
        # Model old server versions with different sets of supported fields.
        # New UI descriptions must never invent unsupported wire keys/switches.
        for names in (("send_messages", "ai_search", "functions", "private_chat", "search"),
                      ("send_messages",), ("chat", "future_feature")):
            with self.subTest(server_fields=names):
                app = self.app("feature_flags")
                schema = {"id": "feature_flags.save", "title": "手机功能开关", "destructive": False,
                    "fields": [{"name": name, "label": name, "type": "boolean", "value": True,
                                "group": "功能"} for name in names]}
                original = copy.deepcopy(schema)
                app.client.get.return_value = {"forms": [schema], "revision": "old-server-revision"}
                await app.show_category("feature_flags")
                controls = app._form_screen()[0].content.controls
                self.assertEqual(sum(isinstance(c, ft.Switch) for c in controls), len(names))
                descriptions = [c.value for c in controls if isinstance(c, ft.Text)]
                for key, description in remote.FEATURE_SWITCH_COVERAGE.items():
                    self.assertEqual(description in descriptions, key in names)
                self.assertEqual(schema, original)
                for control in app.form_inputs.values():
                    control.value = False
                app.client.post.return_value = {"status": "success", "msg": "已发布"}
                app.load_directory = AsyncMock()
                await app.submit_form()
                app.client.post.assert_called_once()
                path, body = app.client.post.call_args.args
                self.assertEqual(path, "actions/feature_flags.save")
                self.assertEqual(body["revision"], "old-server-revision")
                self.assertEqual(body["values"], {name: False for name in names})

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

    async def test_function_publication_uploads_zip_and_cover_once_with_their_own_purpose(self):
        app = self.app("functions")
        self.assertIn("functions", app.MORE)
        app.manage_target, app.manage_revision = "", "function-revision"
        app.choose_form({"id": "function.publish", "title": "发布功能", "destructive": True,
            "fields": [{"name": "upload_id", "label": "功能 ZIP", "type": "file", "required": True,
                        "upload": True, "purpose": "function", "max_bytes": 16 * 1024 * 1024},
                       {"name": "cover_upload_id", "label": "功能封面图", "type": "file", "required": True,
                        "upload": True, "purpose": "function_cover", "max_bytes": 8 * 1024 * 1024}]})
        app.client.upload_file.side_effect = ["f" * 32, "c" * 32]
        app.client.post.side_effect = remote.RemoteError("结果尚未确认")
        values = {"upload_id": {"local_path": "D:/fixture/counter.zip", "name": "counter.zip", "size": 1024},
                  "cover_upload_id": {"local_path": "D:/fixture/cover.png", "name": "cover.png", "size": 200}}
        app.form_files = values
        self.assertTrue(app._form_screen())
        self.assertEqual(app.collect_form_values(), values)
        await app.execute_form(values, confirmed=True)
        await app.execute_form(values, confirmed=True)
        self.assertEqual(app.client.upload_file.call_count, 2)
        self.assertEqual([call.kwargs["purpose"] for call in app.client.upload_file.call_args_list],
                         ["function", "function_cover"])
        self.assertEqual(app.client.post.call_args.args[1]["values"],
                         {"upload_id": "f" * 32, "cover_upload_id": "c" * 32})
        app.form_files.pop("cover_upload_id")
        with self.assertRaisesRegex(remote.RemoteError, "功能封面图"):
            app.collect_form_values()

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

    async def test_failed_function_job_reuploads_both_files_on_retry(self):
        app = self.app("functions")
        app.manage_target, app.manage_revision = "", "fixture-revision"
        app.choose_form({"id": "function.publish", "fields": [
            {"name": "upload_id", "type": "file", "upload": True, "purpose": "function"},
            {"name": "cover_upload_id", "type": "file", "upload": True, "purpose": "function_cover"}]})
        app.client.upload_file.side_effect = ["a" * 32, "b" * 32, "c" * 32, "d" * 32]
        app.client.post.return_value = {"job": {"id": "fixture-job"}}
        app.client.get.return_value = {"job": {"state": "error", "msg": "封面图片无效"}}
        values = {"upload_id": {"local_path": "D:/fixture/counter.zip"},
                  "cover_upload_id": {"local_path": "D:/fixture/cover.png"}}
        with patch("asyncio.sleep", new=AsyncMock()):
            await app.execute_form(values, confirmed=True)
            self.assertEqual(app._submission_uploads, {})
            await app.execute_form(values, confirmed=True)
        self.assertEqual(app.client.upload_file.call_count, 4)
        first, second = [call.args[1] for call in app.client.post.call_args_list]
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual(second["values"], {"upload_id": "c" * 32, "cover_upload_id": "d" * 32})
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
        app.device_key = AsyncMock()
        app.device_key.identity.return_value = {"name": "测试手机", "public_key": "fixture-public-key"}
        app.device_key.sign.return_value = "fixture-signature"
        return app

    def transport(self):
        transport = Mock()
        transport.token = ""
        def request(method, path, **kwargs):
            if path == "auth/device/challenge":
                return {"challenge": "a" * 64}
            if path == "auth/device/login":
                return {"token": TOKEN, "principal": {"id": "fixture", "nickname": "值班管理员"}}
            if path == "auth/device/claim":
                return {"request_id": "req", "poll_token": "poll", "expires_at": remote.time.time() + 90,
                        "comparison_code": "042568", "nickname": "值班管理员"}
            if path == "auth/device/status":
                return {"state": "approved", "nickname": "值班管理员"}
            if path == "status":
                return {"server": {"registered_users": 2}}
            return {}
        transport.request.side_effect = request
        return transport

    def verified(self, transport):
        wire = self.enterContext(patch("jimi_remote_transport.SecureAdminTransport"))
        wire.fetch_identity.return_value = {"certificate": "fixture"}
        wire.return_value = transport
        return wire

    async def test_unregistered_device_enters_only_code_and_waits_for_matching_comparison(self):
        import flet as ft
        app, transport = self.login_app(), self.transport()
        self.verified(transport)
        request = transport.request.side_effect
        enrolled = False
        def reply(method, path, **kwargs):
            nonlocal enrolled
            if path == "auth/device/challenge" and not enrolled:
                raise TransportError("未登记", status_code=403, code="DEVICE_NOT_ENROLLED")
            if path == "auth/device/status":
                controls = app._screen()[0].content.controls
                self.assertEqual(controls[0].content.value, "测试手机")
                self.assertEqual(controls[1].value, "管理员昵称 · 值班管理员")
                self.assertEqual(controls[3].content.value, "042568")
                self.assertEqual(app.pairing_code.value, "")
                self.assertFalse(app.connected)
                app.device_key.sign.assert_not_awaited()
                enrolled = True
            return request(method, path, **kwargs)
        transport.request.side_effect = reply
        await app.prepare_server()
        controls = app._screen()[0].content.controls
        self.assertEqual([c.label for c in controls if isinstance(c, ft.TextField)], ["六位配对码"])
        app.pairing_code.value = "123abc"
        await app.submit_code()
        self.assertEqual(transport.request.call_count, 1)
        app.pairing_code.value = "032175"
        with patch("asyncio.sleep", new=AsyncMock()):
            await app.submit_code()
        transport.request.assert_any_call("POST", "auth/device/claim", values={
            "code": "032175", "device_name": "测试手机", "public_key": "fixture-public-key"})
        app.device_key.sign.assert_awaited_once_with("JIMI-REMOTE-DEVICE-LOGIN-V1\n" + "a" * 64)
        self.assertTrue(app.connected)
        self.assertEqual(app.principal["nickname"], "值班管理员")

    async def test_registered_device_signs_in_once_and_manual_lock_survives_reconnect(self):
        app, transport = self.login_app(), self.transport()
        self.verified(transport)
        app.lock_pref = AsyncMock()
        app.lock_pref.get.return_value = False
        await asyncio.gather(app.prepare_server(), app.prepare_server())
        await app.disconnect()
        app.lock_pref.set.assert_awaited_with("remote.device.locked", True)
        await app.on_disconnect()
        await app.on_reconnect()
        self.assertFalse(app.connected)
        self.assertEqual(app._screen()[0].content.controls[-1].content, "继续使用此手机")
        app.device_key.sign.assert_awaited_once()
        app.device_key.forget.assert_not_awaited()
        await app.connect()
        self.assertTrue(app.connected)
        app.lock_pref.set.assert_awaited_with("remote.device.locked", False)

    async def test_bad_attestation_or_missing_android_keystore_never_signs_or_pairs(self):
        app, transport = self.login_app(), self.transport()
        wire = self.verified(transport)
        wire.fetch_identity.side_effect = TransportError("未能验证服务器")
        await app.prepare_server()
        self.assertTrue(app.error)
        self.assertNotEqual(app.login_stage, "pair")
        app.device_key.sign.assert_not_awaited()
        wire.assert_not_called()
        wire.fetch_identity.side_effect = None
        app.device_key.identity.side_effect = RuntimeError("unsupported")
        await app.connect()
        self.assertIn("安卓", app.message)
        transport.request.assert_not_called()

    async def test_decline_and_expiry_do_not_attempt_login(self):
        for reply in ("rejected", "expired"):
            with self.subTest(reply=reply):
                app, transport = self.login_app(), self.transport()
                self.verified(transport)
                original = transport.request.side_effect
                transport.request.side_effect = lambda method, path, **kwargs: (
                    {"state": reply} if path == "auth/device/status" else original(method, path, **kwargs))
                app.login_stage = "pair"
                app.pairing_code.value = "123456"
                with patch("asyncio.sleep", new=AsyncMock()):
                    await app.submit_code()
                self.assertTrue(app.error)
                self.assertEqual(app.login_stage, "pair")
                app.device_key.sign.assert_not_awaited()
                self.assertIsNone(app.pairing)

    async def test_cancel_in_flight_poll_ignores_late_approval(self):
        app, transport = self.login_app(), self.transport()
        self.verified(transport)
        original = transport.request.side_effect
        polled, late = asyncio.Event(), asyncio.get_running_loop().create_future()
        def reply(method, path, **kwargs):
            if path == "auth/device/status":
                polled.set()
                return late
            return original(method, path, **kwargs)
        transport.request.side_effect = reply
        app.login_stage, app.pairing_code.value = "pair", "123456"
        with patch("asyncio.to_thread", new=self.deferred), patch("asyncio.sleep", new=AsyncMock()):
            task = asyncio.create_task(app.submit_code())
            await polled.wait()
            await app.cancel_pairing()
            late.set_result({"state": "approved"})
            await task
        self.assertFalse(app.connected)
        app.device_key.sign.assert_not_awaited()
        transport.request.assert_any_call("POST", "auth/device/cancel", values={"request_id": "req", "poll_token": "poll"})

    async def test_late_login_reply_revoked_after_disconnect(self):
        app, transport = self.login_app(), self.transport()
        self.verified(transport)
        original = transport.request.side_effect
        signed, late = asyncio.Event(), asyncio.get_running_loop().create_future()
        def reply(method, path, **kwargs):
            if path == "auth/device/login":
                signed.set()
                return late
            return original(method, path, **kwargs)
        transport.request.side_effect = reply
        with patch("asyncio.to_thread", new=self.deferred):
            task = asyncio.create_task(app.prepare_server())
            await signed.wait()
            await app.on_disconnect()
            late.set_result({"token": TOKEN, "principal": {"nickname": "fixture"}})
            await task
        self.assertFalse(app.connected)
        transport.request.assert_any_call("POST", "auth/logout", values={})
        transport.close.assert_called_once()

    async def test_unbind_requires_two_steps_and_acknowledgement_before_key_deletion(self):
        app = self.app()
        app.device_key = AsyncMock()
        app.device_key.identity.return_value = {"name": "fixture", "public_key": "fixture-key"}
        app._verified_certificate = AsyncMock(side_effect=TransportError("无法验证"))
        app.client.post.side_effect = remote.RemoteError("无法确认解绑")
        await app.confirm_unbind()
        app.client.post.assert_not_called()
        await app.page.show_dialog.call_args.args[0].actions[1].on_click(None)
        confirmation = app.page.show_dialog.call_args.args[0]
        await confirmation.actions[1].on_click(None)
        app.client.post.assert_not_called()
        confirmation.content.value = "解除绑定"
        await confirmation.actions[1].on_click(None)
        app.device_key.forget.assert_not_awaited()
        self.assertTrue(app.connected)
        app.client.post.side_effect = None
        app.client.transport = Mock()
        await app._unbind()
        app.device_key.forget.assert_awaited_once()
        self.assertFalse(app.connected)
        self.assertEqual(app.login_stage, "pair")

    async def test_unbind_of_server_revoked_device_returns_to_pairing(self):
        app = self.app()
        app.device_key = AsyncMock()
        app.device_key.identity.return_value = {"name": "fixture", "public_key": "fixture-key"}
        app.client.transport = Mock()
        app.client.post.side_effect = remote.RemoteError("会话失效", status_code=401)
        probe = self.transport()
        self.verified(probe)
        probe.request.side_effect = TransportError("未绑定", status_code=403, code="DEVICE_NOT_ENROLLED")
        await app._unbind()
        app.device_key.forget.assert_awaited_once()
        self.assertFalse(app.connected)
        self.assertEqual(app.login_stage, "pair")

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
