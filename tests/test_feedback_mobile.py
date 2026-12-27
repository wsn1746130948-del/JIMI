# 测试阅读说明：本文件覆盖“手机反馈表单与历史”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""User-facing feedback flows, isolated from production accounts and services."""
import asyncio
import base64
from io import BytesIO
import json
import threading
import urllib.error
from urllib.parse import urlsplit
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, PropertyMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, labels, walk


PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+yRrsAAAAASUVORK5CYII="


class FeedbackMobileTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def make_history(self, style="legacy", *, grant=True):
        ui = self.make_ui(style)
        ui._feedback.remember_login("fixture-grant" if grant else "")
        ui.open_feedback_page()
        return ui, ui._feedback.history

    def open_form(self, ui, history):
        header_button = next(node for node in walk(history.entry["surface"])
            if getattr(getattr(node, "on_click", None), "__name__", "") == "compose")
        self.assertEqual(ui._ui_components.surface(header_button).border_radius, header_button.width / 2)
        header_button.on_click(None)
        self.assertEqual(ui._secondary_stack[-1]["kind"], "feedback_compose")
        selector = next(node for node in walk(ui._secondary_stack[-1]["surface"])
                        if isinstance(node, ft.Dropdown))
        return selector.on_select.__self__

    def use_journal(self, ui, journal):
        guard = patch.object(type(ui), "_feedback_log", new_callable=PropertyMock, return_value=journal)
        guard.start()
        self.addCleanup(guard.stop)

    async def test_themed_plus_opens_category_field_and_large_message_input(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                footer = [control for control in walk(ui._primary_view("mine"))
                          if isinstance(control, ft.TextButton) and isinstance(control.content, ft.Text)
                          and control.content.value in {"用户协议与隐私政策", "意见与反馈"}]
                self.assertEqual([c.content.value for c in footer], ["用户协议与隐私政策", "意见与反馈"])
                self.assertEqual(footer[-1].on_click, ui.open_feedback_page)
                self.assertEqual(footer[-1].content.color, "#3478C8")
                with patch.object(ui, "round_icon_button", wraps=ui.round_icon_button) as factory:
                    ui.open_feedback_page()
                self.assertTrue(any(call.args[0] == ft.Icons.ADD_ROUNDED and
                                    call.kwargs.get("tooltip") == "新建反馈" for call in factory.call_args_list))
                form = self.open_form(ui, ui._feedback.history)
                self.assertEqual([o.text for o in form.category.options],
                                 ["软件UI相关", "软件流畅度相关", "软件bug相关"])
                self.assertTrue(form.explanation.multiline)
                self.assertGreaterEqual(form.explanation.min_lines, 5)
                self.assertTrue(form.password.visible)
                self.assertFalse(form.log_hint.visible)

    async def test_history_loads_full_body_and_resolution_only_after_tap(self):
        ui, history = self.make_history()
        item = dict(id="ticket", category="performance", status="resolved", created_at=100,
                    preview="简短摘要")
        full = dict(item, content="反馈完整内容", resolution="团队处理意见", images=[PNG])
        with patch.object(ui, "call_api", AsyncMock(side_effect=[
                {"items": [item], "has_more": False, "feedback_token": "updated"},
                {"feedback": full, "feedback_token": "updated"}])) as network:
            await history.refresh()
            self.assertIn("简短摘要", labels(history.rows))
            self.assertNotIn("反馈完整内容", labels(history.rows))
            self.assertEqual(network.await_count, 1)
            history.rows.controls[0].on_click(None)
            view = ui._secondary_stack[-1]["surface"]
            refresh = next(c for c in walk(view) if isinstance(c, ft.TextButton) and c.content == "刷新状态")
            await refresh.on_click(None)
            self.assertIn("团队处理意见", labels(view))
            self.assertIn("反馈完整内容", labels(view))
            self.assertTrue(any(isinstance(c, ft.Image) and c.src == base64.b64decode(PNG) for c in walk(view)))
            self.assertEqual(network.await_args.args, (ui.api.feedback_detail, ui.phone,
                             {"feedback_token": "updated"}, "ticket"))

    async def test_bug_only_journal_capture_and_ambiguous_retry_use_original_payload(self):
        ui, history = self.make_history()
        journal = Mock(snapshot=Mock(return_value=(7, "private diagnostic")))
        self.use_journal(ui, journal)
        form = self.open_form(ui, history)
        form.category.value = "bug"
        form.type_changed(None)
        form.explanation.value = "输入法卡顿"
        with patch.object(ft.FilePicker, "pick_files", AsyncMock(return_value=[
                SimpleNamespace(bytes=base64.b64decode(PNG), path=None, size=len(base64.b64decode(PNG)))])):
            await form.pick()
        self.assertEqual(len(form.images), 1)
        self.assertTrue(form.log_hint.visible)
        payloads = []
        async def upload(_method, _phone, _proof, payload):
            payloads.append(dict(payload))
            if len(payloads) == 1:
                raise app.ApiError("连接超时", code="TIMEOUT")
            return {"feedback": {"request_id": payload["request_id"]}, "feedback_token": "updated"}
        with patch.object(ui, "call_api", side_effect=upload):
            await form.send()
            journal.acknowledge.assert_not_called()
            journal.snapshot.return_value = (11, "later log")
            self.assertIn("连接超时", form.notice.value)
            self.assertTrue(form.explanation.disabled)
            self.assertNotIn("private diagnostic", " ".join(labels(form.entry["surface"])))
            await form.send()
        self.assertEqual(payloads[0], payloads[1])
        self.assertEqual(payloads[0]["diagnostics"], "private diagnostic")
        self.assertEqual(payloads[0]["images"], [PNG])
        journal.snapshot.assert_called_once()
        journal.acknowledge.assert_called_once_with(7)
        self.assertIsNone(ui._feedback.attempt)

    async def test_non_bug_has_no_diagnostics_and_legacy_password_not_persisted(self):
        ui, hist = self.make_history(grant=False)
        self.use_journal(ui, Mock())
        form = self.open_form(ui, hist)
        form.password.value = "fixture-private"
        form.explanation.value = "更清晰的按钮"
        form.category.value = "ui"
        async def submit(_method, phone, proof, payload):
            self.assertEqual(proof, {"password": "fixture-private"})
            self.assertEqual(phone, ui.phone)
            self.assertEqual(payload["diagnostics"], "")
            return {"feedback": {"request_id": payload["request_id"]}, "feedback_token": "secret-token"}
        with patch.object(ui, "call_api", side_effect=submit):
            await form.send()
        ui._feedback_log.snapshot.assert_not_called()
        ui._feedback_log.acknowledge.assert_not_called()
        self.assertEqual(form.password.value, "")
        self.assertNotIn("fixture-private", json.dumps(ui.store.settings))
        self.assertNotIn("secret-token", json.dumps(ui.store.settings))

    async def test_late_confirmed_reply_cleans_exact_snapshot_after_leaving(self):
        ui, hist = self.make_history()
        journal = Mock(snapshot=Mock(return_value=(12, "earlier log")))
        self.use_journal(ui, journal)
        form = self.open_form(ui, hist)
        form.explanation.value, form.category.value = "界面闪烁", "bug"
        started, resume = asyncio.Event(), asyncio.Event()
        async def submit(_method, _phone, _proof, payload):
            started.set()
            await resume.wait()
            return {"feedback": {"request_id": payload["request_id"]}, "feedback_token": "old-token"}
        with patch.object(ui, "call_api", side_effect=submit) as send:
            task = asyncio.create_task(form.send())
            await started.wait()
            await form.send()
            ui._feedback.reset()
            ui._feedback.remember_login("new-token")
            resume.set()
            await task
        self.assertEqual(send.call_count, 1)
        journal.acknowledge.assert_called_once_with(12)
        self.assertEqual(ui._feedback.token, "new-token")

    async def test_phone_form_to_console_resolution_and_private_diagnostics_receipt(self):
        # Bridge the real ApiClient handlers to Flask in-process. In particular
        # the server canonicalizes UUIDs; a mock echo would miss receipt bugs.
        from flask import Flask
        from PIL import Image
        from jimi_feedback_server import FeedbackService

        ui, history = self.make_history(grant=False)
        server = Flask("offline-feedback-flow")
        service = FeedbackService(ui.store.root / "fixture-feedback.sqlite3",
            lock=threading.RLock(), users=lambda: {ui.phone: "offline"},
            uids=lambda: {ui.phone: "00042"}, account_ban=lambda _: None, policy=lambda _: {})
        service.install(server)
        def bridge(req, **kwargs):
            data = server.test_client().open(urlsplit(req.full_url).path, method=req.method,
                data=req.data, headers=dict(req.header_items()))
            if data.status_code >= 400:
                raise urllib.error.HTTPError(req.full_url, data.status_code, "fixture", {}, BytesIO(data.data))
            return BytesIO(data.data)

        with patch("urllib.request.urlopen", side_effect=bridge):
            history.password.value = "offline"
            await history.refresh()
            form = self.open_form(ui, history)
            form.category.value, form.explanation.value = "bug", "截图中的按钮失灵"
            image = BytesIO()
            Image.new("RGB", (8, 8)).save(image, format="PNG")
            form.images.append(image.getvalue())
            ui._feedback_log.started(ui.ui_version)
            cursor, expected = ui._feedback_log.snapshot()
            self.assertGreater(cursor, 0)
            await form.send()
            self.assertTrue(form.sent)
            self.assertEqual(ui._feedback_log.snapshot(), (0, ""))
            ticket = service.admin_list("new")[0]["id"]
            detail = service.admin_detail(ticket)
            self.assertEqual(detail["diagnostics"], expected)
            self.assertEqual(base64.b64decode(detail["images"][0]), image.getvalue())
            service.accept(ticket)
            service.resolve(ticket, "已修复，感谢反馈。")
            await history.refresh()
            self.assertIn("已解决", " ".join(labels(history.rows)))
            result = await ui.call_api(ui.api.feedback_detail, ui.phone, {"feedback_token": ui._feedback.token}, ticket)
            self.assertEqual(result["feedback"]["resolution"], "已修复，感谢反馈。")
            self.assertNotIn("diagnostics", result["feedback"])
