"""Search/AI composer tests never contact a chat server or paid AI provider."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, walk
from jimi_chat_composer import NativeChatComposer


class AISearchComposerTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def conversation(self, style="legacy"):
        ui=self.make_ui(style)
        ui._chat_composer.ready=ui._chat_composer.supports_search=True
        ui.ai_context=[{"role":"user","content":"你好"},{"role":"assistant","content":"回答"}]
        ui._ai_history_scope=ui._cache_scope()
        ui.show_ai_conversation()
        return ui,ui._ai_composer

    async def event(self,bridge,action,**extra):
        await bridge.handle(SimpleNamespace(payload=json.dumps({"session_key":bridge.control.session_key,
            "action":action,**extra})))

    def test_all_four_themes_reuse_native_composer_and_search_field(self):
        for style in ("legacy","new","millennium","liquid"):
            with self.subTest(style=style):
                ui,bridge=self.conversation(style)
                self.assertIsInstance(bridge.control,NativeChatComposer)
                self.assertEqual(bridge.control.mode,"ai")
                self.assertIs(bridge.control.input,ui.followup_input)
                self.assertTrue(any(getattr(node,"data",None)=="ai-composer-capsule"
                    for node in walk(ui._secondary_stack[-1]["body"])))
                ui.build_aurora_search_box()
                self.assertIs(ui._search_composer.control.input,ui.aurora_input)
                self.assertEqual(ui._search_composer.control.mode,"search")
        self.urlopen.assert_not_called()

    async def test_search_dictation_edits_current_draft_without_searching(self):
        ui=self.make_ui("legacy")
        ui._chat_composer.ready=ui._chat_composer.supports_search=True
        ui.active_tab="search"
        ui.build_aurora_search_box()
        bridge=ui._search_composer
        ui.perform_normal_search=AsyncMock()
        await self.event(bridge,"text",text="搜索🙂")
        self.assertEqual(ui.aurora_input.value,"搜索🙂")
        self.assertEqual(ui.aurora_input.selection.extent_offset,4)
        self.assertEqual(ui.search_draft,"搜索🙂")
        ui.perform_normal_search.assert_not_awaited()
        ui.active_tab="mine"
        await self.event(bridge,"text",text="迟到结果")
        self.assertEqual(ui.search_draft,"搜索🙂")

    async def test_search_and_ai_native_ack_preserve_newer_edit_and_selection(self):
        for mode in ("search", "ai"):
            with self.subTest(mode=mode):
                if mode == "ai":
                    ui, bridge = self.conversation()
                else:
                    ui = self.make_ui("legacy")
                    ui._chat_composer.ready = ui._chat_composer.supports_search = True
                    ui.active_tab = "search"
                    ui.build_aurora_search_box()
                    bridge = ui._search_composer
                field = bridge.field
                field.value = "已经开始新的编辑🙂"
                current = ft.TextSelection(base_offset=1, extent_offset=3)
                self.assertTrue(callable(field.on_selection_change))
                with patch.object(field, "update") as update:
                    field.on_selection_change(SimpleNamespace(control=field, selection=current))
                    bridge.changed()
                    await self.event(bridge, "text", text="迟到的识别文本", client_applied=True)
                self.assertEqual(field.value, "已经开始新的编辑🙂")
                self.assertEqual(field.selection, current)
                update.assert_not_called()
    async def test_delayed_capability_upgrades_existing_draft_in_place(self):
        ui=self.make_ui("legacy")
        ui.active_tab="search"
        ui.build_aurora_search_box()
        bridge=ui._search_composer
        field,host=ui.aurora_input,bridge.body_host
        field.value="保留草稿"
        self.assertIsNone(bridge.control)
        service=SimpleNamespace(chat_composer_capabilities=AsyncMock(
            return_value={"available":True,"revision":1,"search_ai":True}))
        with patch.object(ui, "_app_icon_service", return_value=service):
            await ui._chat_composer.prepare()
        self.assertIs(bridge.body_host,host)
        self.assertIs(bridge.control.input,field)
        self.assertEqual(bridge.control.text_value,"保留草稿")
        self.assertTrue(bridge.control.active)

    async def test_cover_pause_resume_rejects_queued_voice_and_does_not_restart_mic(self):
        ui,bridge=self.conversation()
        old=bridge.control.session_key
        ui._background_messages.visible=False
        bridge.set_active(False)
        ui._background_messages.visible=True
        ui._sync_search_ai_focus()
        self.assertTrue(bridge.control.active)
        self.assertNotEqual(old,bridge.control.session_key)
        await bridge.handle(SimpleNamespace(payload=json.dumps({"session_key":old,
            "action":"text","text":"暂停前的迟到结果"})))
        self.assertFalse(ui.followup_input.value)
        ui.followup_input.disabled=True
        ui._sync_search_ai_focus()
        self.assertFalse(bridge.control.active)

    def test_background_or_function_cover_never_builds_active_mic(self):
        ui=self.make_ui("legacy")
        ui._chat_composer.ready=ui._chat_composer.supports_search=True
        ui.active_tab="search"
        ui._background_messages.visible=False
        ui.build_aurora_search_box()
        self.assertFalse(ui._search_composer.control.active)
        ui._background_messages.visible=True
        ui._functions._active={"fixture":True}
        try:
            ui.build_aurora_search_box()
            ui._sync_search_ai_focus()
            self.assertFalse(ui._search_composer.control.active)
        finally:
            ui._functions._active=None
        ui._sync_search_ai_focus()
        self.assertTrue(ui._search_composer.control.active)

    async def test_structured_initial_context_is_saved_as_text_without_file_metadata(self):
        ui = self.make_ui("legacy")
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "请说明"
        response = {"answer": "回答正文", "messages": [
            {"role": "user", "content": [{"type": "text", "text": "请说明"},
                                         {"type": "file", "file": {"file_id": "file-private"}}]},
            {"role": "assistant", "content": [{"type": "output_text", "text": "回答正文"}]}]}
        with patch.object(ui, "call_api", return_value=response), patch.object(ui, "_assert_plus_quota"):
            await ui.perform_ai_search()
        self.assertEqual(ui.store.history[0]["messages"], [
            {"role": "user", "content": "请说明"}, {"role": "assistant", "content": "回答正文"}])

    async def test_followup_preserves_full_local_history_when_provider_echo_is_partial(self):
        ui,bridge=self.conversation()
        record={"id":"fixture-ai","type":"ai","query":"你好","messages":list(ui.ai_context)}
        ui.current_ai_record=record
        ui.store.history=[record]
        ui.followup_input.value="继续"
        response={"answer":"回答正文","messages":[{"role":"user","content":[
            {"type":"text","text":"原有文字"},{"type":"file","file":{"file_id":"file-private"}}]},
            {"role":"assistant","content":[{"type":"output_text","text":"回答正文"}]}]}
        with patch.object(ui,"call_api",AsyncMock(return_value=response)),patch.object(ui,"_assert_plus_quota"), \
                patch.object(ui,"_scroll_ai_bottom",AsyncMock()):
            await ui.perform_ai_followup()
        # A provider can echo only a truncated context. Keep the actual local transcript.
        self.assertEqual(ui.ai_context,[
            {"role":"user","content":"你好"}, {"role":"assistant","content":"回答"},
            {"role":"user","content":"继续"}, {"role":"assistant","content":"回答正文"}])
        self.assertEqual(ui.store.history[0]["messages"], ui.ai_context)
        self.assertNotIn("file-private",json.dumps(ui.store.history))
        self.assertTrue(all(isinstance(item["content"],str) for item in ui.store.history[0]["messages"]))

    async def test_second_submit_while_attachment_answer_pending_runs_only_one_request(self):
        ui, bridge = self.conversation()
        bridge.attachments = [{"name": "fixture.txt"}]
        entered, finish = asyncio.Event(), asyncio.Event()

        async def answer(*_):
            entered.set()
            await finish.wait()
            return {"answer": "已阅读"}

        with patch.object(ui, "call_api", side_effect=answer) as run, \
                patch.object(ui, "_assert_plus_quota"), patch.object(bridge, "attachment_allowed", return_value=True):
            first = asyncio.create_task(ui.perform_ai_followup())
            try:
                await asyncio.wait_for(entered.wait(), timeout=2)
                await asyncio.wait_for(ui.perform_ai_followup(), timeout=2)
            finally:
                finish.set()
                await first
        run.assert_awaited_once()
        self.assertEqual(ui.ai_context[-1], {"role": "assistant", "content": "已阅读"})

    async def test_non_plus_and_unsupported_model_never_open_picker(self):
        ui,bridge=self.conversation()
        with patch.object(ui,"show_snack") as tip, patch.object(ft,"FilePicker") as picker:
            with patch.object(ui,"_plus_quota_state",return_value={"is_plus":False}):
                await self.event(bridge,"image")
                self.assertIn("Plus",tip.call_args.args[0])
            with patch.object(ui,"_plus_quota_state",return_value={"is_plus":True}), \
                    patch.object(app.jimi_ai,"supports_attachments",return_value=False):
                await self.event(bridge,"file")
                self.assertIn("Flash",tip.call_args.args[0])
            picker.assert_not_called()
        self.assertEqual(bridge.attachments,[])
        self.urlopen.assert_not_called()

    async def test_attachment_selection_stays_in_memory_and_followup_passes_frozen_descriptors(self):
        ui,bridge=self.conversation()
        document=ui.store.root / "fixture.txt"
        document.write_text("test document",encoding="utf8")
        selected=SimpleNamespace(path=str(document),name="fixture.txt")
        with patch.object(bridge,"attachment_allowed",return_value=True), \
                patch.object(ft,"FilePicker",return_value=SimpleNamespace(pick_files=AsyncMock(return_value=[selected]))):
            await bridge.pick("file")
        self.assertEqual(len(bridge.attachments),1)
        self.assertTrue(bridge.control.has_attachments)
        self.assertTrue(bridge.strip.visible)
        self.assertNotIn(str(document),json.dumps(ui.store.history))
        ui.followup_input.value="说明文档"
        async def run(_method,query,context,prompt,attachments,generation):
            self.assertIn("fixture.txt",query)
            self.assertEqual(attachments[0]["path"],str(document.resolve()))
            self.assertEqual(generation,ui.ai_request_generation)
            return {"answer":"文档的回答"}
        with patch.object(bridge,"attachment_allowed",return_value=True), \
                patch.object(ui,"_assert_plus_quota"),patch.object(ui,"_scroll_ai_bottom",AsyncMock()), \
                patch.object(ui,"call_api",AsyncMock(side_effect=run)):
            await ui.perform_ai_followup()
        self.assertEqual(bridge.attachments,[])
        self.assertFalse(bridge.control.has_attachments)
        self.assertNotIn(str(document),json.dumps(ui.ai_context))
        self.assertTrue(document.exists())  # Never delete the user's source document.

    async def test_picker_result_and_voice_event_cannot_cross_account(self):
        ui,bridge=self.conversation()
        async def picker(**_):
            ui.session={**ui.session,"phone":"different-account"}
            return [SimpleNamespace(path="must-not-read",name="private.txt")]
        with patch.object(bridge,"attachment_allowed",return_value=True), \
                patch.object(ft,"FilePicker",return_value=SimpleNamespace(pick_files=picker)):
            await bridge.pick("file")
        await self.event(bridge,"text",text="wrong account")
        self.assertEqual(bridge.attachments,[])
        self.assertFalse(ui.followup_input.value)

    def test_failed_attachment_inference_releases_quota_and_never_commits(self):
        ui,bridge=self.conversation()
        scope=ui._cache_scope()
        counter=Mock()
        context={"scope":scope,"phone":ui.phone,"server":ui.api.base_url,"profile":{"provider":"deepseek"},
                 "counter":counter}
        quota={"limited":True,"total":20,"window_id":"fixture","server_used":0,"server_device_used":0}
        with patch.object(ui,"_quota_state_for_profile",return_value=quota),patch.object(ui,"_assert_plus_quota"), \
                patch.object(ui,"_current_plus_state",return_value={"status":{},"clock_offset":0}), \
                patch.object(app.jimi_ai,"is_plus_active",return_value=True), \
                patch.object(app.jimi_ai,"supports_attachments",return_value=True), \
                patch.object(app,"run_desktop_ai",side_effect=app.ApiError("fixture failure")):
            # A non-empty status represents the already validated local record.
            with patch.object(ui,"_current_plus_state",return_value={"status":{"phone":ui.phone},"clock_offset":0}):
                with self.assertRaises(app.ApiError):
                    ui._run_ai("question",[],attachments=[{"name":"fixture.txt"}],_context=context)
        counter.reserve.assert_called_once()
        counter.commit.assert_not_called()
        counter.release.assert_called_once_with(counter.reserve.return_value)


if __name__ == "__main__":
    unittest.main()
