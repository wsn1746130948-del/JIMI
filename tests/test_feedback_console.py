# 测试阅读说明：本文件覆盖“服务端反馈受理界面”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Feedback console interactions with an inert window tree and no network."""
import asyncio
import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch

import flet as ft

import jimi_feedback_admin as desktop
import jimi_remote_control as remote


class DesktopFeedbackTests(unittest.TestCase):
    def test_close_accept_copy_and_resolve_apply_only_to_opened_feedback(self):
        root, widgets = MagicMock(), []
        def widget(kind):
            def create(parent, **options):
                control = MagicMock()
                control.kind, control.options, control.args = kind, options, {}
                widgets.append(control)
                control.configure.side_effect = lambda **kw: options.update(kw)
                return control
            return create
        def find(kind, text):
            return next(w for w in reversed(widgets) if w.kind == kind and w.options.get("text") == text)
        def click(text):
            find("CTkButton", text).options["command"]()
        item = dict(id="1", phone="000", status="new", category="bug", created_at=0,
                    content="private report", images=[], diagnostics="fixture log", resolution="")
        service = SimpleNamespace(
            admin_list=Mock(side_effect=lambda s, **_: [dict(item)] if s == item["status"] else []),
            admin_detail=Mock(return_value=dict(item)),
            accept=Mock(side_effect=lambda _: item.update(status="pending")),
            resolve=Mock(side_effect=lambda _, text: item.update(status="resolved", resolution=text)),
        )
        kinds = ("CTkToplevel", "CTkFrame", "CTkScrollableFrame", "CTkLabel", "CTkButton", "CTkTextbox")
        with patch.multiple(desktop.ctk, **{k: widget(k) for k in kinds}), patch.object(desktop, "messagebox") as msg:
            desktop.open_window(root, service)
            self.assertTrue(find("CTkLabel", "新反馈"))
            self.assertTrue(find("CTkLabel", "待处理反馈"))
            service.admin_detail.assert_not_called()
            click("软件bug相关\n000  ·  ")
            service.admin_detail.assert_called_once_with("1")
            click("复制日志")
            detail = next(w for w in reversed(widgets) if w.kind == "CTkToplevel")
            detail.clipboard_append.assert_called_once_with("fixture log")
            click("关闭")
            detail.destroy.assert_called_once()
            self.assertEqual(item["status"], "new")
            click("软件bug相关\n000  ·  ")
            click("受理")
            self.assertEqual(item["status"], "pending")
            service.admin_detail.return_value = dict(item)
            click("软件bug相关\n000  ·  ")
            editor = next(w for w in reversed(widgets) if w.kind == "CTkTextbox")
            editor.get.return_value = "  "
            click("已解决")
            msg.showwarning.assert_called_once()
            service.resolve.assert_not_called()
            editor.get.return_value = "已修复"
            click("已解决")
            service.resolve.assert_called_once_with("1", "已修复")


class RemoteFeedbackTests(unittest.IsolatedAsyncioTestCase):
    def app(self):
        page = SimpleNamespace(controls=[], update=Mock(), pop_dialog=Mock(), show_dialog=Mock())
        app = remote.RemoteControlApp(page, ft=ft)
        app.client = Mock(spec=remote.AdminClient)
        app.connected = True
        return app

    async def test_remote_directory_and_attachments_fetch_only_on_selected_taps(self):
        app = self.app()
        summary = {"id":"feedback1", "phone":"000", "category":"bug", "status":"pending"}
        item = {**summary, "content":"report", "image_count":1, "has_diagnostics":True}
        app.client.get.side_effect = [
            {"items":[], "has_more":False}, {"items":[summary], "has_more":False},
            {"item":item}, {"diagnostics":"fixture log"}, {"image":"YWJj"},
            {"forms":[{"id":"feedback.resolve", "title":"已解决", "fields":[
                {"name":"resolution","label":"处理说明","type":"textarea","required":True}]}], "revision":"revision-1"},
            {"items":[], "has_more":False},
        ]
        await app.show_category("feedback")
        await app._review_filter_handler("pending")(None)
        self.assertEqual(app.client.get.call_count, 2)
        await app.select_item(summary)
        app.client.get.assert_called_with("sections/feedback/feedback1")
        self.assertNotIn("diagnostics", app.detail_data)
        self.assertNotIn("_image", app.detail_data)
        with patch.object(ft.Clipboard, "set", new_callable=AsyncMock) as copied:
            await app._asset_handler(None)(None)
            copied.assert_awaited_once_with("fixture log")
        await app._asset_handler(0)(None)
        self.assertEqual(app.detail_data["_image"], b"abc")
        await app.open_manage(action_id="feedback.resolve")
        self.assertEqual(app.level, "form")
        app.form_inputs["resolution"].value = "已更新说明"
        app.client.post.return_value = {"msg":"完成"}
        await app.submit_form()
        endpoint, payload = app.client.post.call_args.args
        self.assertEqual(endpoint, "actions/feedback.resolve")
        self.assertEqual(payload["target_id"], "feedback1")
        self.assertEqual(payload["values"], {"resolution":"已更新说明"})
        self.assertEqual(app.level, "directory")
        self.assertEqual(app.client.get.call_args_list[-1],
                         call("sections/feedback", cursor=0, status="pending"))

    async def test_stale_log_reply_does_not_touch_clipboard_after_switching_category(self):
        app = self.app()
        item = {"id":"f","category":"bug","status":"pending","has_diagnostics": True}
        app.current_view, app.level, app.selected, app.detail_data = "feedback", "detail", item, item
        pending = asyncio.get_running_loop().create_future()
        async def no_thread(func):
            value = func()
            return await value if inspect.isawaitable(value) else value
        app.client.get.side_effect = [pending, {"items":[], "has_more":False}]
        with patch("asyncio.to_thread", new=no_thread), patch.object(ft.Clipboard, "set", new_callable=AsyncMock) as copied:
            reading = asyncio.create_task(app._asset_handler(None)(None))
            await asyncio.sleep(0)
            await app.show_category("appeals")
            pending.set_result({"diagnostics":"sensitive"})
            await reading
            copied.assert_not_called()
        self.assertEqual(app.current_view, "appeals")

    async def test_appeal_decisions_require_server_form_and_are_only_shown_for_pending(self):
        app = self.app()
        summary = {"id":"a", "phone":"000", "mode":"full", "status":"pending"}
        app.client.get.side_effect = [
            {"items":[summary], "has_more":False},
            {"item":{**summary,"reason":"申请复核","ban_reason":"记录"}},
            {"forms":[{"id":"appeal.reject","title":"不同意","fields":[
                {"name":"reason","label":"处理理由","type":"textarea","required":True}]}],"revision":"v"},
            {"items":[], "has_more":False},
        ]
        await app.show_category("appeals")
        await app.select_item(summary)
        await app.open_manage(action_id="appeal.reject")
        await app.submit_form()
        app.client.post.assert_not_called()
        app.form_inputs["reason"].value = "原处理有效"
        app.client.post.return_value = {"msg":"完成"}
        await app.submit_form()
        action, payload = app.client.post.call_args.args
        self.assertEqual(action, "actions/appeal.reject")
        self.assertEqual(payload["values"], {"reason":"原处理有效"})
        app.current_view, app.level, app.detail_data = "appeals", "detail", {**summary, "status":"rejected"}
        self.assertFalse(app._can_manage())


if __name__ == "__main__":
    unittest.main()
