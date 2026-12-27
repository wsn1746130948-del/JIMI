# 测试阅读说明：本文件覆盖“手机封禁申诉与处理结果”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Appeal controls and navigation using real mobile handlers and offline transport."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, labels, walk


def button(tree, label):
    return next(item for item in walk(tree)
                if isinstance(item, (ft.FilledButton, ft.TextButton)) and item.content == label)


def field(tree, hint):
    return next(item for item in walk(tree) if isinstance(item, ft.TextField) and item.hint_text == hint)


def full_ban():
    return {"mode": "full", "reason": "封禁测试", "until": 2000000000, "ban_id": "ban-1"}


def state(ban, appeal=None):
    return {"status": "success", "account_ban": ban, "appeal": appeal, "appeal_token": "fixture-token"}


def decision(status):
    return {"id": "a1", "ban_id": "ban-1", "status": status, "reason": "申诉的详细理由",
            "decision_reason": "管理员核实后的原因" if status != "pending" else ""}


class MobileBanAppealTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    async def test_own_ban_buttons_remain_red_and_white_in_all_four_themes(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui.show_chat_error(app.ApiError("已封禁", code="ACCOUNT_BANNED"))
                chat_button = button(ui.page._dialogs.controls[-1], "申诉")
                self.assertEqual((chat_button.style.bgcolor, chat_button.style.color), ("#B42332", "#FFFFFF"))
                chat_button.on_click(None)
                self.assertIs(ui.page.views[-1], ui._ban_appeals.view)
                self.assertEqual(field(ui._ban_appeals.view, "请说明申诉理由").max_length, 1000)
                ui._handle_system_view_pop(SimpleNamespace(route=ui._ban_appeals.view.route))
                self.assertIsNone(ui._ban_appeals.view)
                ui.show_chat_error(app.ApiError("已警告", code="CONTENT_WARNING"))
                self.assertEqual(len(ui.page._dialogs.controls[-1].actions), 1)
                ui.close_dialog()
                ui._apply_account_ban(full_ban())
                gate = button(ui.page.controls[0], "申诉")
                self.assertEqual((gate.style.bgcolor, gate.style.color), ("#B42332", "#FFFFFF"))

    async def test_full_ban_appeal_survives_heartbeat_and_reveals_approval(self):
        ui = self.make_ui("legacy")
        ui._apply_account_ban(full_ban())
        ui._ban_appeals.remember_login("login-grant")
        button(ui.page.controls[0], "申诉").on_click(None)
        view = ui._ban_appeals.view
        draft = field(view, "请说明申诉理由")
        draft.value = "申诉的详细理由"
        ui._apply_account_ban(full_ban())
        self.assertIs(ui.page.views[-1], view)
        self.assertEqual(draft.value, "申诉的详细理由")
        with self.assertRaises(app.ApiError):
            await ui.call_api(ui.api.get_contacts, ui.phone)
        with patch.object(app.ApiClient, "post", side_effect=[
                state(full_ban()), state(full_ban(), decision("pending")),
                state(None, decision("approved"))]) as post:
            await button(view, "刷新状态").on_click(None)
            submit = button(view, "提交申诉")
            self.assertFalse(submit.disabled)
            await submit.on_click(None)
            self.assertIn("等待管理员审核", " ".join(labels(view)))
            self.assertTrue(submit.disabled)
            self.assertTrue(ui._full_ban_screen)
            await button(view, "刷新状态").on_click(None)
            self.assertFalse(ui._full_ban_screen)
            self.assertIs(ui.page.views[-1], view)
            self.assertIn("申诉已通过", " ".join(labels(view)))
            self.assertIn("管理员核实后的原因", " ".join(labels(view)))
            path, payload = post.call_args_list[1].args
            self.assertEqual(path, "/api/ban_appeals/submit")
            payload = dict(payload)
            self.assertEqual(len(payload.pop("receipt")), 64)
            self.assertEqual(payload, {"phone": ui.phone, "appeal_token": "fixture-token",
                                       "ban_id": "ban-1", "reason": "申诉的详细理由"})
        saved = json.dumps(ui.store.settings, ensure_ascii=False)
        for secret in ("fixture-token", "login-grant", "申诉的详细理由", "管理员核实后的原因"):
            self.assertNotIn(secret, saved)
        ui._ban_appeals.close()
        ui.open_account_page()
        self.assertIn("封禁申诉", labels(ui._secondary_stack[-1]["surface"]))

    async def test_legacy_password_retry_preserves_draft_and_shows_refusal(self):
        ui = self.make_ui("legacy")
        ui._apply_account_ban(full_ban())
        ui._ban_appeals.remember_login("expired")
        ui._ban_appeals.open()
        view = ui._ban_appeals.view
        pwd, draft = field(view, "当前账号密码"), field(view, "请说明申诉理由")
        draft.value = "申诉的详细理由"
        with patch.object(app.ApiClient, "post", side_effect=[
                app.ApiError("验证密码", code="APPEAL_AUTH_REQUIRED"), state(full_ban()),
                app.ApiError("连接失败", code="CONNECTION_ERROR"),
                state(full_ban(), decision("rejected"))]) as post:
            await button(view, "刷新状态").on_click(None)
            self.assertTrue(pwd.visible)
            pwd.value = "test-only-password"
            await button(view, "验证账号").on_click(None)
            self.assertEqual(pwd.value, "")
            self.assertFalse(pwd.visible)
            submit = button(view, "提交申诉")
            await submit.on_click(None)
            self.assertEqual(draft.value, "申诉的详细理由")
            self.assertFalse(submit.disabled)
            await submit.on_click(None)
            self.assertEqual(post.call_args_list[1].args[1],
                             {"phone": ui.phone, "password": "test-only-password"})
        self.assertIn("申诉未通过", " ".join(labels(view)))
        self.assertTrue(ui._full_account_ban)
        root_pop = SimpleNamespace(confirm_pop=AsyncMock())
        await ui._handle_root_confirm_pop(SimpleNamespace(control=root_pop))
        root_pop.confirm_pop.assert_awaited_once_with(False)
        self.assertIsNone(ui._ban_appeals.view)
        self.assertIsNotNone(button(ui.page.controls[0], "申诉"))
        self.assertNotIn("test-only-password", json.dumps(ui.store.settings))

    async def test_queued_reply_cannot_write_into_reopened_form_or_another_login(self):
        ui = self.make_ui("legacy")
        ui._ban_appeals.remember_login("account-A")
        ui._ban_appeals.open()
        old = ui._ban_appeals.view
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(*_):
            entered.set()
            await release.wait()
            return state(full_ban(), decision("approved"))

        with patch.object(ui, "call_api", side_effect=delayed):
            pending = asyncio.create_task(button(old, "刷新状态").on_click(None))
            await entered.wait()
            ui._ban_appeals.reset()
            ui.session["phone"] = "another-account"
            ui._ban_appeals.open()
            current = ui._ban_appeals.view
            ui._handle_system_view_pop(SimpleNamespace(route=old.route))
            release.set()
            await pending
        self.assertIs(ui.page.views[-1], current)
        self.assertIsNone(ui._full_account_ban)
        self.assertFalse(ui._ban_appeals.has_record())
        self.assertNotIn("管理员核实后的原因", " ".join(labels(current)))
        self.assertTrue(field(current, "当前账号密码").visible)

    async def test_rejection_notice_read_without_account_grant_and_auth_required_for_followup(self):
        ui = self.make_ui("legacy")
        appeals = ui._ban_appeals
        ui._apply_account_ban(full_ban())
        appeals._mark_record({"receipt": "a" * 64, "ban": "ban-1", "after": ""})
        # Simulate a later app process, with the receipt but without a login token.
        appeals.reset()
        with patch.object(app.ApiClient, "post", return_value={"status": "success",
                          "decision": {"id": "a1", "status": "rejected", "decision_reason": "管理员复核意见"}}) as post:
            await appeals.check_result()
            post.assert_called_once_with("/api/ban_appeals/status", {"phone": ui.phone, "decision_receipt": "a"*64})
            self.assertIn("管理员复核意见", " ".join(labels(ui.page._dialogs.controls[-1])))
            await appeals.check_result()
            self.assertEqual(post.call_count, 1)
        ui.close_dialog()
        appeals.open()
        verified = state(full_ban(), decision("rejected")) | {"attempt_limit": 3, "attempts_used": 1, "can_submit": True}
        pwd = field(appeals.view, "当前账号密码")
        with patch.object(app.ApiClient, "post", side_effect=[app.ApiError("密码错误。", code="APPEAL_AUTH_REQUIRED"),
                                                              verified, verified]) as post:
            pwd.value = "wrong"
            await button(appeals.view, "验证账号").on_click(None)
            self.assertIn("密码错误。", labels(appeals.view))
            pwd.value = "correct"
            await button(appeals.view, "验证账号").on_click(None)
            self.assertIn("已申诉 1 / 3 次", " ".join(labels(appeals.view)))
            draft = field(appeals.view, "请说明申诉理由")
            self.assertTrue(draft.visible)
            draft.value = "请核实新证据"
            await button(appeals.view, "提交申诉").on_click(None)
            self.assertEqual(post.call_args.args[1]["after_appeal_id"], "a1")


if __name__ == "__main__":
    unittest.main()
