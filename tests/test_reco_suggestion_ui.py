"""Offline consent-aware feedback from actual Oxygen search and assistant controls."""

import time
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

import test_ui_versions as fixtures
import jimi_personalization as profile
from jimi_reco.bridge import _date


class RecommendationFeedbackTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.UIVersionTests.setUp
    make_ui = fixtures.UIVersionTests.make_ui

    def open_search(self):
        ui = self.make_ui("new", seeded=True)
        ui.store.settings["edition"] = "oxygen"
        ui.store.settings["uid"] = ui.session["uid"] = "101"
        ui._startup_access_ready = True
        ui.mount_shell()
        profile.set_consent(ui, True)
        ui.show_primary("search", animate=False)
        ui.render_normal_search_results = Mock()
        return ui

    @staticmethod
    async def run_scheduled(ui, task):
        handler, args, kwargs = next(entry for entry in reversed(ui.page.scheduled) if entry[0] == task)
        await handler(*args, **kwargs)

    async def test_transition_tap_keeps_visible_question_and_counts_only_one_search(self):
        items = ("先前的推荐", "尼古喵喵 第二季", "未展示")
        with (patch.object(profile, "suggestions", return_value=items),
              patch.object(profile, "remember_suggestions") as shown,
              patch.object(profile, "record_text") as authored,
              patch("jimi_reco_mobile.selected") as selected,
              patch("jimi_reco_mobile.search") as search):
            ui = self.open_search()
            hints = ui._search_suggestions
            await self.run_scheduled(ui, hints._after_mount)
            shown.assert_called_once_with(ui, "search", (items[0],))
            hints.transition = items[1], time.monotonic() - .1
            hints.refresh_ranked()
            self.assertEqual(hints.query(), items[1])
            selected.assert_not_called()
            ui._search_catalogs[ui._cache_scope()] = {}
            before_tap = time.time_ns() // 1_000_000
            ui.queue_search(ui.perform_normal_search)
            after_tap = time.time_ns() // 1_000_000
            self.assertEqual(shown.call_args_list, [call(ui, "search", (q,)) for q in items[:2]])
            selected.assert_called_once_with(ui, "search", items[1])
            await self.run_scheduled(ui, ui.perform_normal_search)
            row = ui.store.history[0]
            self.assertTrue(row["profile_suggested_first"])
            self.assertEqual(row["profile_owner"], "101")
            self.assertTrue(before_tap <= _date(row["created_at"], None) <= after_tap)
            self.assertEqual(row["query"], items[1])
            ui.call_api = AsyncMock(return_value={"video_db": {items[1]: "https://example.invalid"}})
            await self.run_scheduled(ui, ui._refresh_normal_search)
            search.assert_called_once_with(ui, items[1], row["id"], row["created_at"], suggested=True)
            authored.assert_not_called()

    async def test_uncached_typed_text_is_not_a_choice_even_when_it_matches(self):
        text = "午间放松歌单"
        with (patch.object(profile, "suggestions", return_value=(text,)),
              patch("jimi_reco_mobile.selected") as selected,
              patch("jimi_reco_mobile.search") as search):
            ui = self.open_search()
            ui.call_api = AsyncMock(return_value={"video_db": {}})
            ui.aurora_input.value = text
            await ui.perform_normal_search()
            row = ui.store.history[0]
            self.assertNotIn("profile_suggested_first", row)
            self.assertEqual(row["profile_owner"], "101")
            search.assert_called_once_with(ui, text, row["id"], row["created_at"], suggested=False)
            selected.assert_not_called()

    async def test_ai_search_returns_to_same_account_session_only(self):
        text = "通勤时适合听什么？"
        with (patch.object(profile, "suggestions", return_value=(text,)),
              patch("jimi_reco_mobile.selected") as selected,
              patch("jimi_reco_mobile.search") as search):
            ui = self.open_search()
            ui.show_ai_loading = Mock()
            ui.show_ai_conversation = Mock()
            ui._assert_plus_quota = Mock()
            ui.call_api = AsyncMock(return_value={"answer": "测试"})
            await ui.perform_ai_search()
            row = ui.store.history[0]
            self.assertTrue(row["profile_suggested_first"])
            self.assertEqual(row["profile_owner"], "101")
            selected.assert_called_once_with(ui, "search", text)
            search.assert_called_once_with(ui, text, row["id"], row["created_at"], suggested=True)

            async def relogin(*_):
                ui.session = dict(ui.session)
                return {"answer": "迟到的回答"}

            ui.call_api = relogin
            await ui.perform_ai_search(query="旧登录会话的问题")
            self.assertEqual(search.call_count, 1)
            self.assertEqual(ui.store.history[0]["id"], row["id"])

    async def test_assistant_counts_only_live_buttons_and_valid_clicks(self):
        questions = ("提问甲？", "提问乙？", "提问丙？", "候选但未展示？")
        with (patch.object(profile, "suggestions", return_value=questions),
              patch.object(profile, "remember_suggestions") as shown,
              patch("jimi_reco_mobile.selected") as selected):
            ui = self.open_search()
            owner = ui._oxygen_search
            owner.refresh_welcome()
            owner._select(1, animate=False)
            await self.run_scheduled(ui, ui._search_suggestions._after_mount)
            owner.refresh_welcome()
            shown.assert_called_once_with(ui, "assistant", questions[:3])
            token = next(iter(owner._suggestion_choices))
            owner.field.value = "正在输入"
            await owner._send_suggestion(token, False)
            owner.field.value = ""
            await owner._send_suggestion("stale", False)
            selected.assert_not_called()
            ui.call_api = AsyncMock(return_value={"answer": "测试"})
            await owner._send_suggestion(token, False)
            await owner._send_suggestion(token, False)
            selected.assert_called_once_with(ui, "assistant", questions[0])
            self.assertEqual(ui.call_api.await_args.args[1], questions[0])

