import io
import asyncio
from email.message import Message
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from urllib.error import HTTPError

import flet as ft
import test_liquid_contacts as fixtures
from jimi_oxygen_search import OxygenSearch, OxygenSearchPager, OxygenSuggestionAnchor, _post_context
from test_ui_versions import walk


def photo_response(image):
    stream = io.BytesIO(image)
    stream.headers = Message()
    stream.headers["Content-Type"] = "image/png"
    return stream


class OxygenSearchTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def open(self, native=True):
        ui = self.make_ui("legacy")
        ui.store.settings["edition"] = "oxygen"
        ui.active_tab = "search"
        ui._chat_composer.supports_oxygen = native
        owner = OxygenSearch(ui)
        ui._oxygen_search = owner
        control = owner.build(ft.Container())
        return ui, owner, control

    def test_recent_drawer_prepares_only_first_screen_and_reuses_tiles(self):
        ui, owner, _ = self.open()
        ui.store.history[:] = [
            {"id": str(n), "query": f"对话 {n}", "type": "ai", "messages": [{"content": "合成文本"}]}
            for n in range(200)]
        owner._paint_history()
        preview = tuple(owner.history.controls)
        self.assertEqual(len(preview), 10)
        with patch("jimi_oxygen_search.ft.ListTile", side_effect=AssertionError("unchanged tiles rebuilt")):
            owner._paint_history()
        owner._select(0)
        self.assertEqual(len(owner.history.controls), 200)
        self.assertTrue(all(a is b for a, b in zip(preview, owner.history.controls)))
        replacement = dict(ui.store.history[0], query="重命名的对话")
        ui.store.history[0] = replacement
        owner._paint_history()
        self.assertIs(owner.history.controls[1], preview[1])
        with patch.object(owner, "_restore") as restore:
            owner.history.controls[0].on_click(None)
        self.assertIs(restore.call_args.args[0], replacement)
        owner.detach()
        self.assertFalse(owner._history_tiles)

    async def test_read_buttons_work_with_auto_disabled_and_after_auto_play(self):
        ui, owner, pager = self.open()
        owner._select(1)
        speech = owner.speech = Mock(auto_enabled=False)
        speech.state_for.return_value = "idle"
        ui.call_api = AsyncMock(return_value={"answer": "可以从片尾曲开始听。"})
        owner.field.value = "这部作品的配乐呢？"
        await owner.send()
        speech.finished.assert_not_called()
        key, button = next(iter(owner._read_buttons.items()))
        self.assertEqual(key, f"{owner.record}:1")
        await button.on_click(SimpleNamespace(control=button))
        speech.toggle.assert_called_once_with(key, "可以从片尾曲开始听。")
        auto, new = pager.assistant_actions.controls
        self.assertEqual((auto.tooltip, new.tooltip), ("开启云端自动朗读", "新对话"))
        await auto.on_click(None)
        speech.toggle_auto.assert_called_once()
        speech.auto_enabled = True
        owner._speech_changed()
        self.assertEqual(auto.icon, ft.Icons.VOLUME_UP_ROUNDED)
        owner.field.value = "还有呢？"
        await owner.send()
        speech.finished.assert_called_once_with(f"{owner.record}:3", "可以从片尾曲开始听。")
        speech.state_for.return_value = "playing"
        owner._speech_changed()
        key, button = next(iter(owner._read_buttons.items()))
        self.assertEqual(button.tooltip, "暂停朗读")
        await button.on_click(SimpleNamespace(control=button))
        speech.toggle.assert_called_with(key, "可以从片尾曲开始听。")

    async def test_new_conversation_while_waiting_keeps_each_answer_in_its_own_history(self):
        ui, owner, pager = self.open()
        owner._select(1)
        speech = owner.speech = Mock(auto_enabled=True)
        speech.state_for.return_value = "idle"
        started, release = asyncio.Event(), asyncio.Event()
        async def answer(fn, question, *_):
            if question == "第一段对话":
                started.set()
                await release.wait()
            return {"answer": question + "的回复"}
        ui.call_api = answer
        async def send(question):
            await owner.composer.handle(SimpleNamespace(payload=json.dumps({
                "session_key": owner.composer.control.session_key, "action": "send", "text": question})))
        task = asyncio.create_task(send("第一段对话"))
        try:
            await asyncio.wait_for(started.wait(), 2)
            new = pager.assistant_actions.controls[-1]
            await new.on_click(None)
            self.assertEqual((owner.busy, owner.field.disabled, owner.field.value, owner.messages),
                             (False, False, "", []))
            await new.on_click(None)
            self.assertFalse(ui.store.history)
            await send("第二段对话")
            foreground = owner.record
        finally:
            release.set()
            await task
        self.assertEqual(owner.record, foreground)
        self.assertEqual([m["content"] for m in owner.messages], ["第二段对话", "第二段对话的回复"])
        self.assertEqual({h["query"] for h in ui.store.history}, {"第一段对话", "第二段对话"})
        self.assertEqual(len(owner.history.controls), 2)
        speech.finished.assert_called_once_with(f"{foreground}:1", "第二段对话的回复")
        old = next(h for h in ui.store.history if h["id"] != foreground)
        owner._restore(old)
        self.assertEqual(owner.messages[-1]["content"], "第一段对话的回复")
        speech.finished.assert_called_once()

    async def test_relogin_same_phone_drops_late_reply_and_playback(self):
        ui, owner, _ = self.open()
        owner._select(1)
        owner.field.value = "切换账号前的问题"
        owner.speech = Mock(auto_enabled=True)
        owner.speech.state_for.return_value = "idle"
        history = list(ui.store.history)

        async def relogin(*args):
            ui.session = dict(ui.session)
            return {"answer": "过期的回复"}

        ui.call_api = AsyncMock(side_effect=relogin)
        await owner.send()
        ui.call_api.assert_awaited_once()
        self.assertEqual(ui.store.history, history)
        self.assertFalse(owner.messages or owner._pending_records)
        owner.speech.finished.assert_not_called()

    async def test_preference_summary_only_attaches_to_current_system_prompt(self):
        import time
        import jimi_personalization as profile
        from jimitalk_phone import JIMI_SYSTEM_PROMPT
        ui, owner, _ = self.open()
        ui.session["uid"] = "101"
        owner._select(1)
        ui.call_api = AsyncMock(return_value={"answer": "示例回复"})
        profile.set_consent(ui, True)
        local = ui._personal_interest
        local.loaded = True
        now = time.time()
        local.entries.update({"music": [18, now, 3, 0, 4], "com.fixture.private": [99, now, 6, 0, 8]})
        local.questions.observations.append((now, "chat", "仅限本机的合成私聊内容"))
        self.assertTrue(profile.ai_context_enabled(ui))
        summary = profile.ai_preference_context(ui)
        self.assertIn("音乐", summary)
        owner.field.value = "推荐点什么？"
        await owner.send()
        profile.set_ai_context(ui, False)
        owner.field.value = "再推荐一些。"
        await owner.send()
        first, second = ui.call_api.await_args_list
        self.assertEqual(first.args[3], JIMI_SYSTEM_PROMPT + "\n\n" + summary)
        self.assertEqual(second.args[3], JIMI_SYSTEM_PROMPT)
        self.assertNotIn("com.fixture.private", str(first.args))
        self.assertNotIn("合成私聊内容", str(first.args))
        self.assertNotIn(summary, str(ui.store.history))
        self.assertNotIn(summary, str(second.args[2]))

    async def test_auto_read_checks_switch_and_foreground_when_reply_arrives(self):
        for move_to_history in (False, True):
            with self.subTest(move_to_history=move_to_history):
                ui, owner, _ = self.open()
                owner._select(1)
                speech = owner.speech = Mock(auto_enabled=True)
                speech.state_for.return_value = "idle"
                async def answer(*_):
                    if move_to_history:
                        owner._select(0)
                    else:
                        speech.auto_enabled = False
                    return {"answer": "成功收到"}
                ui.call_api = answer
                owner.field.value = "晚到的回复"
                await owner.send()
                self.assertEqual(ui.store.history[0]["messages"][-1]["content"], "成功收到")
                speech.finished.assert_not_called()

    async def test_anime_only_passes_title_and_waits_for_question(self):
        ui, owner, pager = self.open()
        self.assertIsInstance(pager, OxygenSearchPager)
        post = {"kind": "anime", "title": "离线测试作品", "text": "供应方注释", "media_url": "/cover"}
        ui.call_api = AsyncMock(return_value={"answer": "答复"})
        owner.open_shared(post)
        self.assertEqual(owner.pane, 1)
        self.assertEqual(owner.shared, ("离线测试作品", ""))
        ui.call_api.assert_not_awaited()
        owner.field.value = "好看吗？"
        await owner.send()
        args = ui.call_api.await_args.args
        self.assertEqual(args[1], "离线测试作品\n\n好看吗？")
        self.assertTrue(args[-1])
        self.assertIsNone(args[4])
        self.assertEqual(ui.store.history[0]["query"], "离线测试作品")
        self.assertIn("未附", owner.status)
        owner._select(0)
        owner._restore(ui.store.history[0])
        self.assertEqual(owner.messages[-1]["content"], "答复")

    async def test_revisiting_unchanged_welcome_reuses_visible_rows(self):
        with patch("jimi_personalization.suggestions", return_value=("推荐一", "推荐二")):
            ui, owner, _ = self.open()
            self.assertFalse(owner._suggestion_choices)  # The offstage welcome has no impressions.
            owner._select(1, animate=False)
            content = owner.body.content
            tokens = dict(owner._suggestion_choices)
            owner._select(2, animate=False)
            owner._select(1, animate=False)
            self.assertIs(owner.body.content, content)
            self.assertEqual(owner._suggestion_choices, tokens)
        with patch("jimi_personalization.suggestions", return_value=("新的推荐",)):
            owner._select(2, animate=False)
            owner._select(1, animate=False)
            self.assertIsNot(owner.body.content, content)
            self.assertEqual(list(owner._suggestion_choices.values()), ["新的推荐"])

    async def test_basic_welcome_sends_the_selected_question_without_enhanced_consent(self):
        import jimi_personalization as profile

        ui, owner, _ = self.open()
        ui.session["uid"] = "101"
        profile.set_consent(ui, False)
        owner._select(1)
        token, question = next(iter(owner._suggestion_choices.items()))
        ui.call_api = AsyncMock(return_value={"answer": "隔离回复"})
        await owner._send_suggestion(token, False)
        self.assertEqual(ui.call_api.await_args.args[1], question)
        self.assertIsNone(getattr(ui, "_personal_interest", None))

    async def test_basic_chip_cannot_send_after_both_preferences_are_off(self):
        import jimi_personalization as profile

        ui, owner, _ = self.open()
        ui.session["uid"] = "101"
        owner._select(1)
        token = next(iter(owner._suggestion_choices))
        profile.set_basic_enabled(ui, False)
        ui.call_api = AsyncMock()
        await owner._send_suggestion(token, False)
        ui.call_api.assert_not_awaited()
        owner.refresh_welcome()
        self.assertFalse(owner._suggestion_choices)

    async def test_welcome_suggestion_uses_the_real_pending_bubble_and_sends_once(self):
        ui, owner, _ = self.open()
        question = "这部番剧有哪些类似作品？"
        ui._chat_composer.supports_suggestion_flight = True
        gate = asyncio.Event()
        sent = []

        async def answer(_, text, *_args):
            sent.append(text)
            await gate.wait()
            return {"answer": "可以试试另一部番剧。"}

        with (patch("jimi_personalization.suggestions", return_value=(question,)),
              patch("jimi_personalization.consent", return_value=True),
              patch("jimi_personalization.record_ai") as record,
              patch("jimi_personalization.record_assistant_question") as manual,
              patch("jimi_personalization.remember_assistant_choice") as choice,
              patch.object(ui, "call_api", side_effect=answer)):
            owner._select(1)
            source = next(c for c in walk(owner.body) if isinstance(c, OxygenSuggestionAnchor))
            self.assertEqual(source.text, question)
            owner.field.value = "保持我正在输入的话"
            await owner._send_suggestion(source.token, True)
            self.assertFalse(sent)
            self.assertEqual(owner.field.value, "保持我正在输入的话")
            owner.field.value = ""
            send = asyncio.create_task(owner._send_suggestion(source.token, True))
            try:
                await asyncio.sleep(0)
                await owner._send_suggestion(source.token, True)
                self.assertEqual(sent, [question])
                choice.assert_not_called()  # An in-flight answer is not feedback yet.
                destination = next(c for c in walk(owner.body) if isinstance(c, OxygenSuggestionAnchor))
                self.assertTrue(destination.destination)
                self.assertEqual(destination.token, source.token)
                self.assertEqual(destination.content.data, "ai-message-bubble")
            finally:
                gate.set()
                await send
            record.assert_called_once()
            self.assertIs(record.call_args.args[0], ui)
            self.assertTrue(record.call_args.args[1]["profile_suggested_first"])
            self.assertEqual(record.call_args.args[1]["messages"][0], {"role": "user", "content": question})
            manual.assert_not_called()
            choice.assert_called_once()
            self.assertEqual(choice.call_args.args[:2], (ui, question))
        self.assertEqual(owner.messages[0], {"role": "user", "content": question})
        self.assertIs(next(c for c in walk(owner.body) if isinstance(c, OxygenSuggestionAnchor)), destination)

    async def test_failed_recommendation_and_manually_sent_question_have_distinct_feedback(self):
        from jimi_personalization import set_consent

        ui, owner, _ = self.open(native=False)
        set_consent(ui, True)
        suggestion = "原神圣遗物怎么配？"
        manual_text = "想了解原神的世界观。"
        with (patch("jimi_personalization.suggestions", return_value=(suggestion,)),
              patch("jimi_personalization.remember_assistant_choice") as choice,
              patch("jimi_personalization.record_assistant_question") as manual,
              patch("jimi_personalization.record_ai"),
              patch.object(ui, "call_api", new_callable=AsyncMock) as call):
            owner._select(1, animate=False)
            token = next(iter(owner._suggestion_choices))
            call.side_effect = ValueError("离线模拟失败")
            await owner._send_suggestion(token, False)
            choice.assert_not_called()
            manual.assert_not_called()

            call.side_effect = None
            call.return_value = {"answer": "这是测试回复"}
            owner.field.value = manual_text
            await owner.send()
            manual.assert_called_once_with(ui, manual_text)
            choice.assert_not_called()
            self.assertFalse(ui.store.history[0].get("profile_suggested_first"))

    async def test_history_scan_does_not_turn_a_suggested_first_question_into_an_organic_interest(self):
        import jimi_personalization as personalization

        ui, owner, _ = self.open(native=False)
        personalization.set_consent(ui, True)
        profile = ui._personal_interest
        profile.loaded = True
        suggestion = "有哪些值得看的科幻番剧？"
        with (patch("jimi_personalization.suggestions", return_value=(suggestion,)),
              patch.object(ui, "call_api", new_callable=AsyncMock, return_value={"answer": "离线回复"})):
            owner._select(1, animate=False)
            await owner._send_suggestion(next(iter(owner._suggestion_choices)), False)
            row = ui.store.history[0]
            await personalization._write_ai(ui, profile, profile.chat_revision, row, False)
            self.assertFalse(profile.journal.pending())

            owner.field.value = "原神圣遗物怎么配"
            await owner.send()
            row = ui.store.history[0]
            await personalization._write_ai(ui, profile, profile.chat_revision, row, False)
            events = profile.journal._change(lambda state: tuple(state.get("events", ())))
            self.assertEqual([event[2] for event in events], ["games"])
            self.assertNotIn("圣遗物", repr(events))
            self.assertNotIn("科幻番剧", repr(events))

    async def test_long_thread_keeps_viewport_and_rows_while_sending_and_loading_older(self):
        ui, owner, _ = self.open()
        owner._select(1)
        owner.messages = [{"role": "assistant", "content": str(i)} for i in range(80)]
        owner._paint()
        viewport = owner.body.content
        last_answer = viewport.controls[0]
        self.assertTrue(viewport.reverse)
        viewport.controls[-1].on_click(None)
        self.assertIs(owner.body.content, viewport)
        self.assertIs(viewport.controls[0], last_answer)
        owner.field.value = "追问"
        pending = []

        async def answer(*args):
            self.assertIs(owner.body.content, viewport)
            self.assertIs(viewport.controls[2], last_answer)
            pending.append(viewport.controls[1])
            return {"answer": "新回复"}

        with patch.object(ui, "call_api", side_effect=answer):
            await owner.send()
        self.assertIs(owner.body.content, viewport)
        self.assertIs(viewport.controls[1], pending[0])
        self.assertIs(viewport.controls[2], last_answer)
        self.assertEqual(len(ui.store.history[0]["messages"]), 82)

    async def test_shared_photo_reaches_model_on_followup_and_after_reopening(self):
        from jimitalk_phone import LocalStore, run_desktop_ai
        from test_ai_attachments import plus, profile

        ui, owner, _ = self.open()
        ui._plus_quota_state = Mock(return_value={"is_plus": True})
        photo = b"\x89PNG\r\n\x1a\nfixture-photo"
        def download(request, timeout):
            self.assertEqual(request.full_url, ui.api.absolute_media_url("/api/oxygen/media/52"))
            return photo_response(photo)
        self.urlopen.side_effect = download
        submitted, deleted, inputs, paths = [], [], [], []
        def files(request, **kwargs):
            if request.get_method() == "DELETE":
                deleted.append(request.full_url.rsplit("/", 1)[-1])
                return {"deleted": True}
            self.assertIn(photo, b"".join(request.data))
            submitted.append("file-test-" + str(len(submitted) + 1))
            return {"id": submitted[-1]}
        def provider(url, body, *args, **kwargs):
            if url.endswith("/tools/search"):
                return {}
            inputs.append(body["messages"])
            return {"choices": [{"message": {"content": "第一次只描述了背景。"}}]}
        def infer(fn, question, history, system_prompt, attachments, generation, web):
            self.assertTrue(web)
            paths.extend(Path(item["path"]) for item in attachments or [])
            return run_desktop_ai(question, history, system_prompt, profile(web_search=True),
                                  attachments=attachments, plus_status=plus(), now=1000)
        ui.call_api = AsyncMock(side_effect=infer)
        with (patch("jimi_ai_attachments._exchange", side_effect=files),
              patch("jimi_ai._post_json", side_effect=provider),
              patch.object(type(owner.composer), "attachment_allowed", return_value=True)):
            owner.open_shared({"kind": "image", "text": "旅行照片", "media_url": "/api/oxygen/media/52"})
            for question in ("整体是什么？", "右下角是什么颜色？"):
                owner.field.value = question
                await owner.send()
            # A fresh controller restores the actual on-disk thread.
            row = LocalStore().history[0]
            owner = OxygenSearch(ui)
            ui._oxygen_search = owner
            owner.build(ft.Container())
            owner._restore(row)
            owner.field.value = "那人在拿什么？"
            await owner.send()
        self.assertEqual(len(inputs), 3)
        self.assertEqual(len(submitted), 3)
        for i, messages in enumerate(inputs):
            self.assertEqual(messages[-1]["content"][-1], {"type": "file", "file_id": submitted[i]})
        self.assertIn({"role": "user", "content": "旅行照片\n\n整体是什么？"}, inputs[1])
        self.assertEqual(inputs[1][-1]["content"][0]["text"], "右下角是什么颜色？")
        self.assertEqual(deleted, submitted)
        self.assertTrue(all(not path.exists() for path in paths))
        saved = json.dumps(LocalStore().history, ensure_ascii=False)
        self.assertNotIn("file-test-", saved)
        self.assertNotIn("fixture-photo", saved)
        self.assertNotIn("帖子照片.png", saved)
        # 历史可以用服务端照片编号恢复同一条转发，但不能保存本机临时附件描述。
        history = next(row for row in LocalStore().history if row.get("id") == owner.record)
        self.assertEqual(history["oxygen_photo_id"], "52")
        self.assertTrue(history["profile_shared_first"])
        self.assertTrue(history["oxygen_web"])
        self.assertNotIn("attachments", history)

    async def test_followup_rechecks_permissions_and_removed_photo_then_new_thread_is_clean(self):
        ui, owner, _ = self.open()
        media = "/api/oxygen/media/19"
        ui._plus_quota_state = Mock(return_value={"is_plus": True})
        ui.call_api = AsyncMock(return_value={"answer": "第一轮回答"})
        self.urlopen.side_effect = [photo_response(b"\x89PNG\r\n\x1a\nfirst"),
                                    HTTPError(ui.api.absolute_media_url(media), 404, "removed", {}, io.BytesIO())]
        with patch.object(owner.composer, "attachment_allowed", return_value=True) as allowed:
            owner.open_shared({"kind": "image", "media_url": media})
            owner.field.value = "图片里是谁？"
            await owner.send()
            owner.field.value = "他穿的什么颜色？"
            allowed.return_value = False
            await owner.send()
            self.assertEqual(self.urlopen.call_count, 1)
            allowed.return_value = True
            await owner.send()
        self.assertIn("原帖图片已移除", owner.status)
        self.assertEqual(owner.field.value, "他穿的什么颜色？")
        self.assertEqual(len(owner.messages), 2)
        self.assertEqual(ui.call_api.await_count, 1)
        owner.field.value = ""
        owner._select(2)
        owner._select(1)
        owner.field.value = "新对话"
        await owner.send()
        args = ui.call_api.await_args.args
        self.assertEqual((args[1], args[2], args[4]), ("新对话", [], None))
        self.assertEqual(self.urlopen.call_count, 2)

    async def test_long_forwarded_thread_keeps_the_source_within_the_request_limit(self):
        from jimitalk_phone import AI_HISTORY_MESSAGE_LIMIT
        ui, owner, _ = self.open()
        owner.open_shared({"kind": "text", "text": "原帖说明"})
        ui.call_api = AsyncMock(return_value={"answer": "收到"})
        owner.field.value = "请概括"
        await owner.send()
        for i in range(AI_HISTORY_MESSAGE_LIMIT // 2):
            owner.messages.extend([{"role": "user", "content": str(i)}, {"role": "assistant", "content": "回答"}])
        owner.field.value = "回到原帖，这句话是什么意思？"
        await owner.send()
        context = ui.call_api.await_args.args[2]
        self.assertEqual(len(context), AI_HISTORY_MESSAGE_LIMIT)
        self.assertEqual(context[0]["content"], "原帖说明\n\n请概括")
        self.assertEqual(context[-2]["content"], str(AI_HISTORY_MESSAGE_LIMIT // 2 - 1))
        self.assertGreater(len(ui.store.history[0]["messages"]), len(context))

    def test_non_plus_image_does_not_download_or_switch(self):
        ui, owner, _ = self.open(native=False)
        ui.show_snack = Mock()
        with patch.object(ui, "_plus_quota_state", return_value={"is_plus": False}):
            self.assertFalse(owner.begin_share({"kind":"image","media_url":"/api/oxygen/media/99"}))
        self.assertIn("Plus", ui.show_snack.call_args.args[0])
        self.assertEqual(owner.pane, 2)
        self.urlopen.assert_not_called()
        with self.assertRaises(ValueError):
            _post_context({"kind":"image","media_url":"https://unrelated.invalid/1"})

    def test_history_switch_respects_admin_and_hydrogen_has_no_assistant(self):
        ui, owner, _ = self.open()
        enabled = ui.feature_enabled
        with patch.object(ui, "feature_enabled", side_effect=lambda k: k != "oxygen_ai_history" and enabled(k)):
            self.assertFalse(owner.build(ft.Container()).allow_history)
            owner._select(0)
            self.assertEqual(owner.pane, 2)
        ui.store.settings["edition"] = "hydrogen"
        original = ft.Container()
        self.assertIs(owner.build(original), original)

    def test_home_forward_enters_search_from_normal_mobile_entry(self):
        ui = self.make_ui("liquid")
        ui._chat_composer.supports_oxygen = True
        ui.switch_edition()
        ui.oxygen_share_ai({"kind": "anime", "title": "测试作品", "media_url": "/unused-cover"})
        self.assertEqual(ui.active_tab, "search")
        self.assertEqual(ui._oxygen_search.pane, 1)
        self.assertIsInstance(ui._oxygen_search.pager, OxygenSearchPager)
        self.assertEqual(ui._oxygen_search.shared, ("测试作品", ""))
        self.urlopen.assert_not_called()

    def test_open_assistant_tracks_heartbeat_quota_changes(self):
        ui, owner, pager = self.open()
        owner._select(1)
        self.assertIs(pager.recent.controls[0], owner.quota_notice)
        self.assertIs(pager.recent.controls[1], owner.history)
        self.assertFalse(any(c is owner.quota_notice for c in walk(pager.assistant)))
        state = {"limited": True, "remaining": 2, "total": 5}
        with patch.object(ui, "_plus_quota_state", return_value=state):
            ui._refresh_plus_quota_ui()
        self.assertTrue(owner.quota_notice.visible)
        self.assertIn("2 / 5", owner.quota_notice.content.value)

    def test_assistant_uses_measured_floating_chrome_with_end_insets(self):
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui = self.make_ui(theme)
                ui.store.settings["edition"] = "oxygen"
                ui._chat_composer.supports_oxygen = ui._floating_chat_ready = True
                owner = OxygenSearch(ui)
                owner.messages = [{"role": "assistant", "content": "离线对话"}]
                owner.identity = (ui._cache_scope(), id(ui.session))
                pager = owner.build(ft.Container())
                self.assertTrue(pager.float_assistant_header)
                self.assertEqual(pager.assistant._c, "JimiFloatingChat")
                self.assertIs(pager.assistant.content, owner.body)
                self.assertIsInstance(owner.body.content, ft.ListView)
                self.assertIsNone(owner.body.content.padding)
                self.assertGreaterEqual(pager.assistant.composer.content.padding.bottom,
                    ui._primary_navigation_clearance())
                self.assertEqual(pager.assistant.header.content.height, 0)
                self.assertEqual(pager.assistant.header_fade_extent, 28)
                self.assertEqual(pager.assistant.header_fade_inset, 16)
                self.assertIs(pager.recent.controls[0], owner.quota_notice)
                self.assertIs(pager.recent.controls[1], owner.history)
                self.assertFalse(any(c is owner.quota_notice for c in walk(pager.assistant)))
                self.assertFalse(owner.reference.visible)

    def test_fallback_keeps_quota_above_scrollable_threads_only(self):
        ui, owner, _ = self.open(native=False)
        state = {"limited": True, "remaining": 3, "total": 8}
        owner.refresh_quota(state)
        owner._select(0)
        recent = owner.fallback.controls[0].content
        self.assertIs(recent.controls[0], owner.quota_notice)
        self.assertIs(recent.controls[1], owner.history)
        self.assertTrue(owner.quota_notice.visible)
        self.assertIn("3 / 8", owner.quota_notice.content.value)
        self.assertFalse(any(c is owner.quota_notice for c in walk(owner.fallback.controls[1])))
        self.assertEqual(owner.fallback_title.value, "最近")
        self.assertTrue(owner.fallback.controls[0].visible)
