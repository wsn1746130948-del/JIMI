# 测试阅读说明：本文件覆盖“手机临时密聊邀请与退出”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Private chat entry and native registry tests; no server or platform I/O."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import flet as ft
import test_liquid_contacts as fixtures
from test_ui_versions import walk


class PrivateChatUITests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def ready(self, style="legacy"):
        ui = self.make_ui(style)
        ui._startup_access_ready = True
        native = SimpleNamespace(private_chat_configure=AsyncMock(return_value={"available": True}),
                                 private_chat_invite=AsyncMock(return_value={"available": True}))
        ui._native_updater = native
        ui._apply_account_ban(None)
        ui._private_chat.contacts_checked(ui.friends)
        return ui, native

    async def test_friend_entry_is_available_across_all_styles_without_sending_a_normal_message(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui, native = self.ready(style)
                friend = ui.friends[0]
                with patch.object(ui, "call_api", AsyncMock()) as api:
                    ui.open_user_profile(friend)
                    body = ui._secondary_stack[-1]["body"]
                    self.assertIn("临时加密聊天", [c.value for c in walk(body) if isinstance(c, ft.Text)])
                    button = next(node for node in walk(body)
                                  if isinstance(node, ft.Container) and callable(node.on_click)
                                  and any(isinstance(c, ft.Text) and c.value == "临时加密聊天" for c in walk(node)))
                    await button.on_click(None)
                    native.private_chat_invite.assert_awaited_once_with(friend["phone"])
                    api.assert_not_awaited()
        self.urlopen.assert_not_called()

    async def test_nonfriend_and_desktop_cannot_open_private_chat(self):
        ui, native = self.ready()
        ui.open_user_profile({"phone": "stranger", "nickname": "stranger"})
        body = ui._secondary_stack[-1]["body"]
        self.assertNotIn("临时加密聊天", [c.value for c in walk(body) if isinstance(c, ft.Text)])
        ui.show_snack = Mock()
        await ui._private_chat.invite("stranger", lambda: True)
        native.private_chat_invite.assert_not_awaited()
        ui.page.platform = ft.PagePlatform.WINDOWS
        self.assertFalse(ui._private_chat.supported)

    async def test_preparation_is_visible_and_cancellable_without_revoking_login(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui, native = self.ready(style)
                manager = ui._private_chat
                entered, release = asyncio.Event(), asyncio.Event()
                async def apply(**_):
                    entered.set()
                    await release.wait()
                    return {"available": True}
                native.private_chat_configure.side_effect = apply
                ui.page.scheduled.clear()
                peer = ui.friends[0]["phone"]
                task = asyncio.create_task(manager.invite(peer, lambda: True))
                try:
                    await asyncio.wait_for(entered.wait(), 1)
                    dialog = ui.page._dialogs.controls[-1]
                    self.assertTrue(dialog.open)
                    self.assertIn("正在准备密聊", [c.value for c in walk(dialog) if isinstance(c, ft.Text)])
                    self.assertFalse(any(task[0].__name__ == "sync" for task in ui.page.scheduled))
                    dialog.actions[-1].on_click(None)
                    self.assertFalse(dialog.open)
                finally:
                    release.set()
                    await task
                native.private_chat_invite.assert_not_awaited()
                self.assertIsNotNone(manager._snapshot())
                self.assertFalse(manager._inviting)
                # Cancellation abandons only this invitation. The same valid
                # configuration is reused without clearing login authorization.
                await manager.invite(peer, lambda: True)
                native.private_chat_invite.assert_awaited_once_with(peer)
                self.assertEqual(native.private_chat_configure.await_count, 1)

    async def test_account_change_during_preparation_never_hands_off_old_invitation(self):
        ui, native = self.ready()
        manager = ui._private_chat
        async def apply(**values):
            if values["account"]:
                ui.session["phone"] = "13900000002"
                manager.reset()
            return {"available": True}
        native.private_chat_configure.side_effect = apply
        await manager.invite(ui.friends[0]["phone"], lambda: True)
        native.private_chat_invite.assert_not_awaited()
        self.assertEqual(native.private_chat_configure.await_args.kwargs["account"], "")
        self.assertFalse(ui.page._dialogs.controls[-1].open)

    async def test_native_handoff_removes_only_its_loader_before_opening(self):
        ui, native = self.ready()
        def handoff(_):
            self.assertFalse(ui.page._dialogs.controls[-1].open)
            ui.show_dialog("其他提示", ft.Text("保留此提示"))
            return {"available": True}
        native.private_chat_invite.side_effect = handoff
        await ui._private_chat.invite(ui.friends[0]["phone"], lambda: True)
        self.assertTrue(ui.page._dialogs.controls[-1].open)
        self.assertEqual(ui.page._dialogs.controls[-1].title.value, "其他提示")

    async def test_native_grant_handoff_does_not_mutate_settings_and_restore_uses_encrypted_grant(self):
        ui, native = self.ready()
        settings = repr(ui.store.settings)
        manager = ui._private_chat
        manager.remember_login("private-test-token")
        await manager.sync()
        values = native.private_chat_configure.await_args.kwargs
        self.assertEqual(values["account"], ui.phone)
        self.assertEqual(values["credential"], "private-test-token")
        self.assertFalse(manager._grant)
        self.assertEqual(repr(ui.store.settings), settings)
        manager.resume(reattached=True)
        await manager.sync()
        self.assertEqual(native.private_chat_configure.await_args.kwargs["credential"], "")
        self.urlopen.assert_not_called()

    async def test_bans_policy_removal_and_logout_clear_eligibility(self):
        ui, native = self.ready()
        manager = ui._private_chat
        await manager.sync()
        peer = ui.friends[0]["phone"]
        manager.drop_friend(peer)
        await manager.sync()
        self.assertNotIn(peer, native.private_chat_configure.await_args.kwargs["friends"])
        manager.contacts_checked(ui.friends)
        ui._apply_account_ban({"mode": "chat"}, render=False)
        await manager.sync()
        self.assertEqual(native.private_chat_configure.await_args.kwargs["account"], "")
        ui._apply_account_ban(None, render=False)
        await manager.sync()
        self.assertEqual(native.private_chat_configure.await_args.kwargs["account"], ui.phone)
        ui._apply_policy_status({"policy_version": "test", "policy_required": True}, render=False)
        await manager.sync()
        self.assertEqual(native.private_chat_configure.await_args.kwargs["account"], "")
        manager.reset()
        await manager.sync()
        self.assertIsNone(manager.account_scope)

    async def test_inflight_config_cannot_restore_previous_account_after_logout(self):
        ui, native = self.ready()
        entered, release = asyncio.Event(), asyncio.Event()

        async def apply(**values):
            if values["account"]:
                entered.set()
                await release.wait()
            return {"available": True}

        native.private_chat_configure.side_effect = apply
        task = asyncio.create_task(ui._private_chat.sync())
        await asyncio.wait_for(entered.wait(), 1)
        ui._private_chat.reset()
        release.set()
        await task
        self.assertEqual(native.private_chat_configure.await_args.kwargs["account"], "")

    async def test_expired_grant_requires_explicit_transient_password_and_retries(self):
        ui, native = self.ready()
        ui.call_api = AsyncMock(return_value={"private_chat_token": "new-private-grant"})
        native.private_chat_invite.side_effect = [{"available": False, "reason": "credential_required"},
                                                  {"available": True}]
        peer = ui.friends[0]["phone"]
        await ui._private_chat.invite(peer, lambda: True)
        ui.call_api.assert_not_awaited()
        dialog = ui.page._dialogs.controls[-1]
        self.assertEqual(dialog.title.value, "验证账号")
        field = next(c for c in walk(dialog.content) if isinstance(c, ft.TextField))
        field.value = "transient-test-password"
        await dialog.actions[-1].on_click(None)
        self.assertEqual(ui.call_api.await_args.args[1:], (
            "/api/private_chat/grant", {"phone": ui.phone, "password": "transient-test-password"}))
        self.assertEqual(field.value, "")
        self.assertEqual(native.private_chat_invite.await_count, 2)
        self.assertEqual(native.private_chat_configure.await_args.kwargs["credential"], "new-private-grant")
        self.assertNotIn("new-private-grant", str(ui.store.settings))


if __name__ == "__main__":
    unittest.main()
