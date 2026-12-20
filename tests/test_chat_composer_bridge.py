# 测试阅读说明：本文件覆盖“原生语音输入栏与Python业务事件”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline chat input event, route isolation and theme integration contracts."""
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import flet as ft
from flet.messaging.connection import Connection
from flet.messaging.session import Session
from flet.pubsub.pubsub_hub import PubSubHub

import test_liquid_contacts as fixtures
from test_ui_versions import walk
from jimi_chat_composer import ComposerAction, NativeChatComposer
from jimi_modern_ui import FunctionActionEvent, FunctionsGrid


class NativeEventDispatchTests(unittest.IsolatedAsyncioTestCase):
    """Use Flet's real event resolver, which direct handler calls bypass."""

    async def asyncSetUp(self):
        connection = Connection()
        connection.loop = asyncio.get_running_loop()
        connection.pubsubhub = PubSubHub(connection.loop)
        connection.send_message = Mock()
        self.session = Session(connection)
        self.session.error = Mock()

    async def asyncTearDown(self):
        self.session.close()
        await asyncio.sleep(0)

    async def dispatch(self, control, payload):
        self.session.page.add(control)
        await self.session.dispatch_event(control._i, "action", {"payload": json.dumps(payload)})
        self.session.error.assert_not_called()

    async def test_chat_search_and_ai_voice_actions_resolve_through_real_flet_session(self):
        for mode in ("chat", "search", "ai"):
            with self.subTest(mode=mode):
                received = []
                control = NativeChatComposer(input=ft.TextField(), mode=mode, on_action=received.append)
                payload = {"action": "voice_intro_ack", "session_key": "offline-test"}
                await self.dispatch(control, payload)
                self.assertEqual(len(received), 1)
                self.assertIsInstance(received[0], ComposerAction)
                self.assertIs(received[0].control, control)
                self.assertEqual(json.loads(received[0].payload), payload)

    async def test_function_grid_action_resolves_forward_event_type(self):
        received = []
        control = FunctionsGrid(on_action=received.append)
        payload = {"action": "open", "id": "offline.example"}
        await self.dispatch(control, payload)
        self.assertEqual(len(received), 1)
        self.assertIsInstance(received[0], FunctionActionEvent)
        self.assertEqual(json.loads(received[0].payload), payload)


class ChatComposerBridgeTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def open(self, style="legacy", group=False):
        ui = self.make_ui(style)
        ui._chat_composer.ready = True
        with patch.object(ui.store, "read_cache", return_value={"messages": []}):
            ui.open_chat(ui.groups[0] if group else ui.friends[0], group)
        return ui, ui._chat_composer

    async def event(self, bridge, action, **extra):
        await bridge.handle(SimpleNamespace(payload=json.dumps({
            "session_key": bridge.control.session_key, "action": action, **extra})))

    def test_all_themes_retain_multiline_field_and_group_mentions(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            for group in (False, True):
                ui, bridge = self.open(style, group)
                self.assertIsInstance(bridge.control, NativeChatComposer)
                self.assertIs(bridge.control.input, ui.chat_input)
                self.assertTrue(ui.chat_input.multiline)
                self.assertEqual(bridge.control.dark, ui.dark)
                self.assertEqual(bridge.control.mention is not None, group)
                self.assertIn(bridge.control, list(walk(ui._secondary_stack[-1]["body"].content)))
        self.urlopen.assert_not_called()

    async def test_dictation_inserts_only_then_send_uses_current_native_text(self):
        ui, bridge = self.open()
        ui.send_chat_message = AsyncMock()
        await self.event(bridge, "text", text="你好🙂")
        self.assertEqual(ui.chat_input.value, "你好🙂")
        self.assertEqual(ui.chat_input.selection.extent_offset, 4)
        ui.send_chat_message.assert_not_awaited()
        await self.event(bridge, "send", text="编辑后的内容")
        self.assertEqual(ui.chat_input.value, "编辑后的内容")
        ui.send_chat_message.assert_awaited_once()

    async def test_native_ack_does_not_replace_newer_typing_or_caret(self):
        ui, bridge = self.open()
        field = ui.chat_input
        field.value = "识别之后我继续修改🙂"
        field.selection = ft.TextSelection(base_offset=2, extent_offset=4)
        with patch.object(field, "update") as update:
            await self.event(bridge, "text", text="过期的识别文本", client_applied=True)
        self.assertEqual(field.value, "识别之后我继续修改🙂")
        self.assertEqual(field.selection, ft.TextSelection(base_offset=2, extent_offset=4))
        update.assert_not_called()

    async def test_unchanged_send_preserves_selection_and_selection_tracking_does_not_echo(self):
        ui, bridge = self.open()
        field = ui.chat_input
        field.value = "保留选择范围"
        current = ft.TextSelection(base_offset=1, extent_offset=3)
        self.assertTrue(callable(field.on_selection_change))
        with patch.object(field, "update") as update:
            field.on_selection_change(SimpleNamespace(control=field, selection=current))
            ui.send_chat_message = AsyncMock()
            await self.event(bridge, "send", text=field.value)
        self.assertEqual(field.selection, current)
        update.assert_not_called()
        ui.send_chat_message.assert_awaited_once()

    async def test_real_session_dispatch_reaches_voice_confirmation_dictation_and_send(self):
        ui, bridge = self.open()
        ui.send_chat_message = AsyncMock()
        ui._chat_media.send_recording = AsyncMock()
        connection = Connection()
        connection.loop = asyncio.get_running_loop()
        connection.pubsubhub = PubSubHub(connection.loop)
        connection.send_message = Mock()
        session = Session(connection)
        session.error = Mock()
        control = bridge.control
        session.page.add(control)
        try:
            for action, extra in (("voice_intro_ack", {}), ("text", {"text": "语音输入🙂"})):
                await session.dispatch_event(control._i, "action", {"payload": json.dumps({
                    "action": action, "session_key": control.session_key, **extra})})
            self.assertIs(ui.store.settings.get("voice_input_intro_seen"), True)
            self.assertEqual(ui.chat_input.value, "语音输入🙂")
            await session.dispatch_event(ui.chat_input._i, "selection_change", {
                "selected_text": "音输", "selection": {"base_offset": 1, "extent_offset": 3}})
            self.assertEqual(ui.chat_input.selection, ft.TextSelection(base_offset=1, extent_offset=3))
            ui.send_chat_message.assert_not_awaited()
            ui._chat_media.send_recording.assert_not_awaited()
            await session.dispatch_event(control._i, "action", {"payload": json.dumps({
                "action": "send", "session_key": control.session_key, "text": "确认发送"})})
            self.assertEqual(ui.chat_input.value, "确认发送")
            ui.send_chat_message.assert_awaited_once()
            session.error.assert_not_called()
        finally:
            session.close()
            await asyncio.sleep(0)

    async def test_results_cannot_cross_room_or_covered_chat(self):
        ui, bridge = self.open()
        ui._chat_media.send_recording = AsyncMock()
        old = bridge.control.session_key
        bridge.build(ui.chat_input)
        await bridge.handle(SimpleNamespace(payload=json.dumps({
            "session_key": old, "action": "text", "text": "错误房间"})))
        self.assertFalse(ui.chat_input.value)
        ui._sync_chat_input_focus("group_settings")
        await self.event(bridge, "voice", path="ignored.wav", duration_ms=1000)
        ui._chat_media.send_recording.assert_not_awaited()
        ui._sync_chat_input_focus("chat")
        await self.event(bridge, "voice", path="recording.wav", duration_ms=1250)
        ui._chat_media.send_recording.assert_awaited_once_with("recording.wav", 1.25)

    async def test_attachments_reuse_images_and_route_other_kinds(self):
        ui, bridge = self.open()
        ui.open_chat_image_options = Mock()
        ui._chat_media.pick = AsyncMock()
        await self.event(bridge, "image")
        ui.open_chat_image_options.assert_called_once()
        for kind in ("file", "audio", "video"):
            await self.event(bridge, kind)
            ui._chat_media.pick.assert_awaited_with(kind)

    async def test_old_renderer_is_not_sent_unknown_control(self):
        ui = self.make_ui("legacy")
        ui._native_updater = SimpleNamespace(chat_composer_capabilities=AsyncMock(return_value={"available": False}))
        await ui._chat_composer.prepare()
        ui.open_chat(ui.friends[0], False)
        self.assertIsNone(ui._chat_composer.control)

    async def test_liquid_startup_also_probes_native_composer(self):
        ui = self.make_ui("liquid")
        probe = AsyncMock(return_value={"available": True, "revision": 1})
        # FakePage has no mounted native service registry. Isolate the capability response.
        with patch.object(ui, "_app_icon_service", return_value=SimpleNamespace(chat_composer_capabilities=probe)), \
                patch.object(ui, "_ensure_liquid_renderer", AsyncMock(return_value=True)):
            await ui.prepare_saved_ui()
        self.assertTrue(ui._chat_composer.ready)
        probe.assert_awaited_once()

    async def test_late_recording_is_discarded_without_sending(self):
        ui, bridge = self.open()
        ui._chat_media.discard_recording = AsyncMock()
        ui._chat_media.send_recording = AsyncMock()
        session = bridge.control.session_key
        bridge.detach()
        await bridge.handle(SimpleNamespace(payload=json.dumps({
            "action": "voice", "session_key": session, "path": "late.wav", "duration_ms": 1200})))
        ui._chat_media.discard_recording.assert_awaited_once_with("late.wav")
        ui._chat_media.send_recording.assert_not_awaited()

    async def test_typing_and_clearing_updates_button_state(self):
        ui, bridge = self.open()
        ui.chat_input.value = "草稿"
        bridge.changed()
        self.assertEqual(bridge.control.text_value, "草稿")
        ui.chat_input.value = ""
        bridge.changed()
        self.assertEqual(bridge.control.text_value, "")

    async def test_voice_explanation_confirmation_persists_without_starting_or_sending(self):
        ui, bridge = self.open()
        self.assertFalse(bridge.control.voice_intro_seen)
        ui.send_chat_message = AsyncMock()
        ui._chat_media.send_recording = AsyncMock()
        await self.event(bridge, "voice_intro_ack")
        self.assertTrue(bridge.control.voice_intro_seen)
        ui.send_chat_message.assert_not_awaited()
        ui._chat_media.send_recording.assert_not_awaited()
        self.assertIs(fixtures.app.LocalStore().settings.get("voice_input_intro_seen"), True)
        ui.store.clear_session()
        self.assertIs(fixtures.app.LocalStore().settings.get("voice_input_intro_seen"), True)
        bridge.build(ui.chat_input)
        self.assertTrue(bridge.control.voice_intro_seen)
        self.urlopen.assert_not_called()

    async def test_acknowledgement_survives_immediate_chat_close(self):
        ui, bridge = self.open()
        session = bridge.control.session_key
        bridge.detach()
        await bridge.handle(SimpleNamespace(payload=json.dumps({
            "action": "voice_intro_ack", "session_key": session})))
        self.assertIs(fixtures.app.LocalStore().settings.get("voice_input_intro_seen"), True)

    def test_opening_new_chat_does_not_mark_explanation_read(self):
        ui, bridge = self.open()
        bridge.detach()
        bridge.build(ui.chat_input)
        self.assertFalse(bridge.control.voice_intro_seen)
        self.assertIsNot(ui.store.settings.get("voice_input_intro_seen"), True)


if __name__ == "__main__":
    unittest.main()
