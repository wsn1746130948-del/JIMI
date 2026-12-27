# 测试阅读说明：本文件覆盖“后台收信设置与权限提示”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Android inbox setup never changes session identity or exposes its token."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import ft, walk


class BackgroundMessagesUITests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def prepared(self, style="legacy", *, enabled=False, credential=True):
        ui = self.make_ui(style)
        ui.feature_enabled = Mock(return_value=True)
        ui._startup_access_ready = True
        ui._mount_scene_host()
        state = {"available": True, "enabled": enabled, "running": enabled,
                 "notification_granted": True, "credential_ready": credential,
                 "phone": ui.phone, "base_url": ui.api.base_url}

        async def configure(enabled, **kwargs):
            if kwargs.get("clear"):
                state.update(enabled=False, running=False, credential_ready=False, phone="", base_url="")
            else:
                state.update(enabled=enabled, running=enabled)
                state.update({key: value for key, value in kwargs.items()
                              if key in {"phone", "base_url", "visible", "active_conversation"}})
                if kwargs.get("token"):
                    state["credential_ready"] = True
            return dict(state)

        native = SimpleNamespace(on_message_click=None,
            background_messages_state=AsyncMock(side_effect=lambda: dict(state)),
            background_messages_configure=AsyncMock(side_effect=configure),
            background_messages_request_permission=AsyncMock(return_value={"available": True}),
            background_messages_open_settings=AsyncMock(return_value={"available": True}),
            background_messages_pending_click=AsyncMock(return_value={"available": False}))
        ui._native_updater = native
        return ui, native, state

    async def test_account_settings_exposes_the_same_background_page_in_each_theme(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui, native, _ = self.prepared(style)
                ui.open_account_page()
                self.assertIn("后台收信", [c.value for c in walk(ui._secondary_stack[-1]["body"]) if isinstance(c, ft.Text)])
                await ui._background_messages.open_page()
                self.assertEqual(ui._secondary_stack[-1]["kind"], "background_messages")
                switch, = [c for c in walk(ui._secondary_stack[-1]["body"]) if isinstance(c, ft.Switch)]
                self.assertFalse(switch.value)
                self.assertFalse(switch.disabled)
        self.urlopen.assert_not_called()

    async def test_login_grant_is_only_handed_to_encrypted_native_storage(self):
        ui, native, state = self.prepared(credential=False)
        ui._background_messages.remember_login({"token": "background-secret", "cursor": "123", "phone": ui.phone})
        await ui._background_messages.sync()
        call = native.background_messages_configure.await_args
        self.assertIs(call.args[0], False, "Logging in is not permission to turn on a background service")
        self.assertEqual(call.kwargs["token"], "background-secret")
        self.assertEqual(call.kwargs["cursor"], "123")
        self.assertNotIn("background-secret", str(ui.store.settings))
        self.assertNotIn("background-secret", str(ui.session))
        self.assertIsNone(ui._background_messages._grant)
        self.assertTrue(state["credential_ready"])

    async def test_hidden_service_notice_keeps_receiver_enabled_and_message_settings_separate(self):
        ui, native, state = self.prepared(enabled=True)
        state.update(notification_channel_controls=True, service_notification_visible=False,
                     incoming_notification_enabled=True, incoming_heads_up_enabled=True)
        helper = ui._background_messages
        await helper.open_page()
        text = [c.value for c in walk(helper._view) if isinstance(c, ft.Text)]
        self.assertIn("隐藏后台服务通知", text)
        self.assertTrue(any("后台服务通知已隐藏" in value for value in text))
        switch, = [c for c in walk(helper._view) if isinstance(c, ft.Switch)]
        self.assertTrue(switch.value)
        await helper.open_system_setting("service")
        native.background_messages_open_settings.assert_awaited_with("service")
        await helper.open_system_setting("incoming")
        native.background_messages_open_settings.assert_awaited_with("incoming")
        self.assertFalse(any(call.args and call.args[0] is False
                             for call in native.background_messages_configure.await_args_list))

    async def test_channel_state_warns_about_missing_message_alerts_without_claiming_legacy_hiding(self):
        ui, native, state = self.prepared(enabled=True)
        state.update(notification_channel_controls=False, incoming_notification_enabled=False)
        helper = ui._background_messages
        await helper.open_page()
        text = [c.value for c in walk(helper._view) if isinstance(c, ft.Text)]
        self.assertTrue(any("不支持单独隐藏" in value for value in text))
        self.assertTrue(any("聊天消息通知已关闭" in value for value in text))
        native.background_messages_open_settings.assert_not_awaited()

    async def test_native_user_stop_is_not_undone_on_resume(self):
        ui, native, state = self.prepared(enabled=True)
        state.update(enabled=False, running=False)
        ui._background_messages.visible = True
        await ui._background_messages.sync()
        native.background_messages_configure.assert_not_awaited()
        self.assertFalse(ui._background_messages.state["enabled"])

    async def test_login_credential_waits_through_access_gate_until_native_save_succeeds(self):
        ui, native, _ = self.prepared(credential=False)
        ui._background_messages.remember_login({"token": "pending-secret", "phone": ui.phone})
        ui._policy_gate_visible = True
        await ui._background_messages.sync()
        self.assertIsNotNone(ui._background_messages._grant)
        native.background_messages_configure.assert_not_awaited()
        ui._policy_gate_visible = False
        await ui._background_messages.sync()
        self.assertEqual(native.background_messages_configure.await_args.kwargs["token"], "pending-secret")
        self.assertIsNone(ui._background_messages._grant)

    async def test_lifecycle_sync_passes_only_the_exposed_conversation(self):
        ui, native, _ = self.prepared(enabled=True)
        ui.active_chat = {"type": "friend", "id": "13900000000"}
        ui._background_messages._next_conversation = ui._background_messages.conversation("chat")
        ui._background_messages.visible = False
        await ui._background_messages.sync()
        call = native.background_messages_configure.await_args
        self.assertFalse(call.kwargs["visible"])
        self.assertEqual(call.kwargs["active_conversation"], "friend:13900000000")
        ui._background_messages._next_conversation = ui._background_messages.conversation("group_settings")
        await ui._background_messages.sync()
        self.assertEqual(native.background_messages_configure.await_args.kwargs["active_conversation"], "")

    async def test_unchanged_receiver_does_not_reconfigure_on_each_heartbeat(self):
        ui, native, state = self.prepared(enabled=True)
        helper = ui._background_messages
        for _ in range(20):
            await helper.sync()
        self.assertEqual(native.background_messages_state.await_count, 20)
        self.assertEqual(native.background_messages_configure.await_count, 1)
        # Native lifecycle can change visibility without a Python callback.
        state["visible"] = False
        await helper.sync()
        self.assertEqual(native.background_messages_configure.await_count, 2)
        state["running"] = False
        await helper.sync()
        self.assertEqual(native.background_messages_configure.await_count, 3)
        helper.remember_login({"token": "rotated", "phone": ui.phone})
        await helper.sync()
        self.assertEqual(native.background_messages_configure.await_args.kwargs["token"], "rotated")

    async def test_notification_click_resolves_private_and_group_and_checks_server(self):
        for group in (False, True):
            ui, native, _ = self.prepared()
            target = ui.groups[0] if group else ui.friends[0]
            identity = str(target.get("id" if group else "phone"))
            event = {"available": True, "account": ui.phone, "base_url": ui.api.base_url,
                     "conversation_id": identity, "group": group}
            native.background_messages_pending_click.return_value = event
            with patch.object(ui, "open_chat") as open_chat, patch.object(ui, "show_primary"):
                self.assertTrue(await ui._background_messages.consume_click())
                open_chat.assert_called_once_with(target, is_group=group)
                open_chat.reset_mock()
                native.background_messages_pending_click.return_value = dict(event, base_url="https://other.invalid")
                self.assertFalse(await ui._background_messages.consume_click())
                open_chat.assert_not_called()

    async def test_bans_and_policy_gates_hold_pending_click_and_suspend_receiver(self):
        ui, native, _ = self.prepared(enabled=True)
        ui._full_account_ban = {"mode": "full"}
        await ui._background_messages.sync()
        native.background_messages_configure.assert_awaited_once_with(False,
            base_url=ui.api.base_url, phone=ui.phone)
        self.assertFalse(await ui._background_messages.consume_click())
        native.background_messages_pending_click.assert_not_awaited()
        ui._full_account_ban = None
        await ui._background_messages.sync()
        self.assertIs(native.background_messages_configure.await_args.args[0], True)

    async def test_remote_disable_stops_receiver_even_during_startup_and_resumes_existing_opt_in(self):
        for disabled in ("chat", "background_messages"):
            ui, native, state = self.prepared(enabled=True)
            ui._startup_access_ready = False
            ui.feature_enabled.side_effect = lambda key: key != disabled
            await ui._background_messages.sync()
            self.assertFalse(state["enabled"])
            self.assertTrue(state["credential_ready"])
            self.assertFalse(await ui._background_messages.consume_click())
            native.background_messages_pending_click.assert_not_awaited()
            ui.feature_enabled.side_effect = None
            ui._startup_access_ready = True
            await ui._background_messages.sync()
            self.assertTrue(state["enabled"])

    async def test_leaving_settings_releases_its_control_tree_and_enabling_has_no_success_popup(self):
        ui, native, _ = self.prepared()
        helper = ui._background_messages
        await helper.open_page()
        self.assertIsNotNone(helper._view)
        with patch.object(ui, "show_snack") as snack, patch.object(ui, "show_dialog") as dialog:
            await helper.set_enabled(True)
            await helper.sync()
            snack.assert_not_called()
            dialog.assert_not_called()
        helper.schedule(next_kind="account")
        self.assertIsNone(helper._view)
        self.assertEqual("", helper._view_scope)

    async def test_enable_reuses_login_grant_without_password_or_registration(self):
        ui, native, _ = self.prepared(credential=False)
        with patch.object(ui, "call_api", new=AsyncMock()) as request, patch.object(ui, "show_dialog") as dialog:
            ui._background_messages.remember_login({"phone": ui.phone, "token": "read-only-token", "cursor": "72"})
            await ui._background_messages.set_enabled(True)
            request.assert_not_awaited()
            dialog.assert_not_called()
        self.assertEqual(native.background_messages_configure.await_args.kwargs["token"], "read-only-token")
        self.assertNotIn("read-only-token", str(ui.store.settings))

    async def test_missing_old_login_proof_cannot_subscribe_using_phone_number_alone(self):
        ui, native, _ = self.prepared(credential=False)
        with patch.object(ui, "show_snack") as snack, patch.object(ui, "show_dialog") as dialog:
            await ui._background_messages.set_enabled(True)
            self.assertIn("重新登录", snack.call_args.args[0])
            dialog.assert_not_called()
        native.background_messages_configure.assert_not_awaited()

    async def test_read_ack_updates_badge_cache_and_rejects_stale_list_response(self):
        ui, _, _ = self.prepared()
        friend = ui.friends[0]
        friend["unread_count"] = 3
        scope = ui._cache_scope()
        with (patch.object(ui, "call_api", new=AsyncMock(return_value={"unread_count": 1})) as ack,
              patch.object(ui, "_queue_cache") as persist, patch.object(ui, "render_contact_list")):
            await ui.mark_chat_read_safely(ui.phone, friend["phone"], "friend", 4, 18)
            self.assertEqual(ack.await_args.args[-1], 18)
            self.assertEqual(friend["unread_count"], 1)  # A newer message still needs reading.
            self.assertGreater(ui._contacts_local_revision[scope], 0)
            persist.assert_called_once()

    async def test_logout_clear_cannot_erase_another_accounts_new_native_grant(self):
        ui, native, state = self.prepared(enabled=True)
        previous = ui.phone
        state["phone"] = "other-account"
        await ui._background_messages.clear(previous, ui.api.base_url)
        native.background_messages_configure.assert_not_awaited()

    async def test_warm_notification_handler_is_published_once_and_drains_the_click(self):
        ui, native, _ = self.prepared()
        native.update = Mock()
        helper = ui._background_messages
        helper.native()
        helper.native()
        native.update.assert_called_once_with()
        with patch.object(helper, "consume_click", new=AsyncMock(return_value=True)) as consume:
            await native.on_message_click(None)
        consume.assert_awaited_once_with()

    async def test_guide_is_skippable_and_does_not_repeat_after_choice(self):
        ui, native, _ = self.prepared()
        helper = ui._background_messages
        await helper.sync()
        with patch.object(ui, "show_dialog") as dialog:
            helper.maybe_guide()
            actions = dialog.call_args.args[2]
            self.assertEqual(actions[0].content, "暂时跳过")
            actions[0].on_click(None)
            helper.maybe_guide()
            self.assertEqual(dialog.call_count, 1)
        native.background_messages_configure.assert_not_awaited()

    async def test_older_native_extension_does_not_block_chat_or_mount(self):
        ui, native, _ = self.prepared()
        native.background_messages_state.return_value = {"available": False}
        native.background_messages_state.side_effect = None
        await ui._background_messages.sync()
        self.assertFalse(ui._background_messages.state["available"])
        with patch.object(ui, "show_dialog") as dialog:
            self.assertFalse(await ui._background_messages.consume_click())
            ui.open_chat(ui.friends[0], False)
        self.assertEqual(ui.active_chat["type"], "friend")


if __name__ == "__main__":
    unittest.main()
