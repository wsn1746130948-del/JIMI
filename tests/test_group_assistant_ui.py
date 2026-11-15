# 测试阅读说明：本文件覆盖“群助手设置及Plus权限提示”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Group assistant dialog contracts with fake transport and real style picker."""

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import flet as ft
import jimi_group_assistant_ui as assistant
from jimi_ui_picker import StylePicker
import test_liquid_contacts as fixtures
from test_ui_versions import app, labels, walk


class GroupAssistantUITests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def opened(self, theme="legacy", *, owner=True, plus=True, advanced=False):
        ui = self.make_ui(theme)
        if advanced:
            ui.performance_mode, ui._advanced_material_ready = True, True
        group = {"id": "test-group", "owner": ui.phone if owner else "13911111111",
                 "name": "测试群", "ai_name": "小基米", "ai_mode": "single", "ai_managed": True}
        ui.active_group_info = dict(group)
        ui._plus_quota_state = Mock(return_value={"is_plus": plus})
        ui._apply_group_assistant_settings = Mock()
        ui.call_api = AsyncMock(return_value={"group": dict(group, ai_name="群助手", ai_mode="chat")})
        ui.show_secondary(ft.Container(), kind="group_settings", animate=False)
        assistant.open_settings(ui, group)
        return ui, group, ui._group_assistant_settings_dialog

    @staticmethod
    def tap_picker(state):
        detector = state.picker.detector
        detector.on_size_change(SimpleNamespace(width=state.host.width, height=56))
        event = SimpleNamespace(local_position=ft.Offset(100, 20), global_position=ft.Offset(230, 360))
        detector.on_tap_down(event)
        detector.on_tap(event)

    def test_default_name_and_black_settings_link(self):
        for group in ({}, {"ai_name": ""}, {"ai_name": None}, {"ai_name": 1}):
            self.assertEqual(assistant.group_name(group), "小基米")
        self.assertEqual(assistant.group_name({"ai_name": "  基米猫  "}), "基米猫")
        ui = self.make_ui()
        group = {"id": "test-group"}
        with patch.object(ui, "open_group_assistant_settings", create=True) as opened:
            link = assistant.settings_link(ui, group)
            link.on_click(None)
        self.assertEqual(labels(link), ["设置"])
        self.assertEqual(link.content.color, "#000000")
        opened.assert_called_once_with(group)

    def test_all_themes_reuse_real_picker_above_modal_content_with_unchanged_motion(self):
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui, _, state = self.opened(theme)
                self.assertIsInstance(state.picker, StylePicker)
                self.assertEqual(state.picker.choices, assistant.MODE_CHOICES)
                self.assertEqual([button.content for button in state.dialog.actions], ["取消", "保存"])
                self.assertIn(assistant.COST_TEXT, labels(state.dialog))
                self.assertIn(assistant.WAKE_TEXT, labels(state.dialog))
                self.tap_picker(state)
                picker = state.picker
                self.assertIs(picker.host, state.host)
                self.assertIn(picker.overlay, state.dialog.content.controls)
                self.assertNotIn(picker.overlay, ui._scene_host.controls)
                self.assertNotIn(picker.overlay, ui.page.overlay)
                self.assertIs(ui._active_ui_picker, picker)
                self.assertEqual(picker.arrow_center[1], state.mode_top + 28)
                self.assertEqual(picker.panel.animate.duration, 360)
                self.assertEqual(picker.panel.animate_scale.curve, ft.AnimationCurve.EASE_OUT_BACK)
                self.assertEqual([item.data for item in picker.items], ["single", "chat"])
                ui.call_api.assert_not_awaited()
                state.close()
                self.assertNotIn(picker.overlay, state.host.controls)

    def test_advanced_material_uses_the_same_native_picker_inside_the_modal_host(self):
        ui, _, state = self.opened("liquid", advanced=True)
        self.assertTrue(ui.advanced_material_active)
        self.tap_picker(state)
        picker = state.picker
        frame = picker._native_panel
        self.assertIsNotNone(frame)
        self.assertIn(picker.overlay, state.dialog.content.controls)
        self.assertIs(picker.host, state.host)
        picker.close("chat")
        self.assertEqual(state.mode, "single")
        picker._native_settled(frame, SimpleNamespace(opened=False, motion_epoch=frame.motion_epoch))
        self.assertEqual(state.mode, "chat")
        self.assertFalse(picker.is_open)
        ui.call_api.assert_not_awaited()

    def test_picker_selection_is_a_local_draft_until_explicit_save(self):
        ui, group, state = self.opened()
        self.tap_picker(state)
        with patch("jimi_ui_picker.asyncio.sleep", new=AsyncMock()):
            asyncio.run(state.picker.close_menu("chat"))
        self.assertEqual(state.mode, "chat")
        self.assertEqual(state.picker.value_text.value, "聊天模式")
        self.assertEqual(group["ai_mode"], "single")
        self.assertEqual(ui.active_group_info["ai_mode"], "single")
        ui.call_api.assert_not_awaited()
        state.name.value = "新的名字"
        state.close()
        asyncio.run(state.save())
        ui.call_api.assert_not_awaited()
        self.assertEqual(group["ai_name"], "小基米")

    def test_chat_mode_requires_valid_plus_on_selection_and_again_on_save(self):
        ui, _, state = self.opened(plus=False)
        with patch.object(ui, "show_snack") as snack:
            state.select_mode("chat")
        snack.assert_called_once_with("该功能仅限plus用户", True)
        self.assertEqual(state.mode, "single")
        ui._plus_quota_state.return_value = {"is_plus": True}
        state.select_mode("chat")
        ui._plus_quota_state.return_value = {"is_plus": False}
        with patch.object(ui, "show_snack") as snack:
            asyncio.run(state.save())
        snack.assert_called_once_with("该功能仅限plus用户", True)
        ui.call_api.assert_not_awaited()

    def test_non_owner_can_view_but_cannot_edit_select_or_save(self):
        ui, _, state = self.opened(owner=False)
        self.assertEqual(state.name.value, "小基米")
        self.assertTrue(state.name.disabled)
        self.assertTrue(state.picker.detector.disabled)
        self.assertTrue(state.save_button.disabled)
        self.assertIn("仅群主可修改群助手设置", labels(state.dialog))
        with patch.object(ui, "show_snack") as snack:
            state.select_mode("chat")
            asyncio.run(state.save())
        self.assertEqual(state.mode, "single")
        self.assertEqual(snack.call_count, 2)
        ui.call_api.assert_not_awaited()
        ui._plus_quota_state.assert_not_called()

    def test_save_uses_validated_name_payload_and_one_root_apply_helper(self):
        ui, group, state = self.opened()
        state.name.value = "  群助手  "
        state.select_mode("chat")
        updated = dict(group, ai_name="群助手", ai_mode="chat", ai_chat_active=True)
        ui.call_api.return_value = {"group": updated}
        asyncio.run(state.save())
        ui.call_api.assert_awaited_once_with(ui.api.post, "/api/set_group_ai_settings", {
            "phone": ui.phone, "group_id": "test-group", "ai_name": "群助手", "ai_mode": "chat"})
        ui._apply_group_assistant_settings.assert_called_once_with(group, updated)
        self.assertFalse(state.dialog.open)
        self.assertIsNone(ui._group_assistant_settings_dialog)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_name_validation_rejects_empty_long_mentions_newlines_and_controls(self):
        ui, _, state = self.opened()
        for name in (" ", "名" * 21, "@小基米", "群\n助手", "\n群助手", "群\t助手", "群\x00助手"):
            with self.subTest(name=name):
                state.name.value = name
                with patch.object(ui, "show_snack") as snack:
                    asyncio.run(state.save())
                self.assertIn("1至20", snack.call_args.args[0])
        ui.call_api.assert_not_awaited()

    def test_rapid_save_shares_one_request_and_cancel_does_not_close_an_unrelated_dialog(self):
        ui, _, state = self.opened()

        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()

            async def response(*_):
                entered.set()
                await release.wait()
                return {"group": {"id": "test-group", "ai_name": "群助手", "ai_mode": "single"}}

            ui.call_api.side_effect = response
            worker = asyncio.create_task(state.save())
            await entered.wait()
            await asyncio.gather(*(state.save() for _ in range(8)))
            self.assertEqual(ui.call_api.await_count, 1)
            self.assertTrue(state.save_button.disabled)
            other = ui.show_dialog("另一个提示", ft.Text("请阅读"))
            state.close()
            release.set()
            await worker
            self.assertTrue(other.open)
            ui._apply_group_assistant_settings.assert_not_called()

        asyncio.run(scenario())

    def test_inflight_results_do_not_apply_after_context_or_owner_changes(self):
        for reason in ("account", "server", "closing", "popped", "ban", "policy", "owner", "dismissed"):
            with self.subTest(reason=reason):
                ui, _, state = self.opened()

                async def scenario():
                    entered, release = asyncio.Event(), asyncio.Event()

                    async def response(*_):
                        entered.set()
                        await release.wait()
                        return {"group": {"id": "test-group", "ai_name": "群助手", "ai_mode": "single"}}

                    ui.call_api.side_effect = response
                    worker = asyncio.create_task(state.save())
                    await entered.wait()
                    if reason == "account":
                        ui.session["phone"] = "13911111111"
                    elif reason == "server":
                        ui.api.base_url = "http://changed.invalid"
                    elif reason == "closing":
                        ui._secondary_closing = True
                    elif reason == "popped":
                        ui._secondary_stack.pop()
                    elif reason == "ban":
                        ui._full_account_ban = True
                    elif reason == "policy":
                        ui._policy_pending = Mock(return_value=True)
                    elif reason == "owner":
                        ui.active_group_info["owner"] = "13911111111"
                    elif reason == "dismissed":
                        await state.dialog.on_dismiss(SimpleNamespace(control=state.dialog))
                    release.set()
                    await worker

                asyncio.run(scenario())
                ui._apply_group_assistant_settings.assert_not_called()

    def test_server_plus_revocation_and_invalid_response_do_not_apply_a_draft(self):
        for response in (app.ApiError("Plus expired", code="PLUS_REQUIRED"),
                         app.ApiError("Forbidden", code="403"),
                         {"group": {"id": "another-group", "ai_name": "错群", "ai_mode": "chat"}}):
            with self.subTest(response=response):
                ui, _, state = self.opened()
                state.select_mode("chat")
                ui.call_api.side_effect = response if isinstance(response, Exception) else None
                ui.call_api.return_value = response
                with patch.object(ui, "show_snack") as snack:
                    asyncio.run(state.save())
                self.assertTrue(state.dialog.open)
                self.assertFalse(state.save_button.disabled)
                self.assertEqual(state.mode, "chat")
                ui._apply_group_assistant_settings.assert_not_called()
                if isinstance(response, Exception):
                    snack.assert_called_once_with("该功能仅限plus用户", True)

    def test_stale_picker_cannot_change_mode_after_cancel_and_same_group_open_is_singleton(self):
        ui, group, state = self.opened()
        assistant.open_settings(ui, group)
        self.assertIs(ui._group_assistant_settings_dialog, state)
        self.tap_picker(state)
        state.close()
        state.select_mode("chat")
        self.assertEqual(state.mode, "single")
        self.assertFalse(state.picker.is_open)
        self.assertIsNone(ui._active_ui_picker)
        ui.call_api.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
