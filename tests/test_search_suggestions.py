"""Verify the recommendation UI keeps the displayed text and search action aligned."""

import asyncio
import inspect
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import flet as ft

from jimi_personalization import (consent, installed_decision, installed_ready, model_enabled, record_anime,
                                  set_basic_enabled, set_consent, source_consent, usage_decision)
import test_ui_versions as ui_fixtures


def visible_controls(control):
    if getattr(control, "visible", True):
        yield control
        for child in ui_fixtures.children(control):
            yield from visible_controls(child)


class SearchSuggestionTests(unittest.TestCase):
    def setUp(self):
        factory = ui_fixtures.UIVersionTests()
        factory.setUp()
        self.addCleanup(factory.doCleanups)
        self.ui = factory.make_ui(seeded=True)
        self.ui.store.settings["edition"] = "oxygen"

    def mount_signed_in(self, edition):
        ui = self.ui
        ui.session["uid"] = "101"
        ui.store.settings["edition"] = edition
        ui._startup_access_ready = True
        ui.mount_shell()

    def banner_button(self, label):
        for control in visible_controls(self.ui._recommendation_banner):
            content = getattr(control, "content", None)
            if isinstance(content, ft.Text):
                content = content.value
            if getattr(control, "on_click", None) and (
                    content == label or ui_fixtures.labels(control) == [label]):
                return control
        return None

    def tasks(self, name):
        return [(handler, args, kwargs) for handler, args, kwargs in self.ui.page.scheduled
                if handler.__name__ == name]

    def banner_title(self, title):
        return title in [c.value for c in visible_controls(self.ui._recommendation_banner)
                         if isinstance(c, ft.Text)]

    def assert_startup_prompt(self):
        self.assertTrue(self.banner_title("增强个性化推荐"))
        self.assertTrue(self.banner_title("读取应用列表"))
        self.assertIsNotNone(self.banner_button("同意"))
        self.assertIsNotNone(self.banner_button("不同意"))
        self.assertIsNotNone(self.banner_button("用户协议与隐私政策"))
        self.assertFalse(self.tasks("_read_recommendation_apps"))

    def finish_list_read(self, response):
        reads = self.tasks("_read_recommendation_apps")
        self.assertEqual(len(reads), 1)
        reader, args, kwargs = reads[0]
        native = Mock(installed_app_access_status=AsyncMock(return_value="not_required"),
                      request_installed_app_access=AsyncMock(return_value="not_required"),
                      installed_app_preferences=AsyncMock(return_value=response))
        with patch.object(self.ui, "_app_icon_service", return_value=native):
            asyncio.run(reader(*args, **kwargs))
        native.installed_app_preferences.assert_awaited_once_with(consent=True)
        native.app_usage_status.assert_not_called()

    def open_more(self):
        ui = self.ui
        ui.open_search_preferences_page()
        section = ui._secondary_stack[-1]["body"]
        more = next(c for c in visible_controls(section) if callable(getattr(c, "on_click", None))
                    and (getattr(c, "content", None) == "更多" or "更多" in ui_fixtures.labels(c)))
        more.on_click(SimpleNamespace(control=more))
        self.assertEqual(ui._secondary_stack[-1]["kind"], "personalization")

    def toggle(self, label, value):
        current = self.ui._secondary_stack[-1]["body"]
        control = next(c for c in visible_controls(current) if isinstance(c, ft.Switch) and c.label == label)
        self.assertFalse(control.disabled)
        control.value = value
        control.on_change(SimpleNamespace(control=control))

    def dialog_action(self, label):
        dialog = next(c for c in reversed(self.ui.page._dialogs.controls) if c.open)
        button = next(c for c in dialog.actions if c.content == label)
        button.on_click(SimpleNamespace(control=button))

    def test_legacy_grant_keeps_interest_private_and_can_enable_future_detail_sync(self):
        import jimi_personalization as profile

        self.mount_signed_in("hydrogen")
        ui = self.ui
        ui.store.settings[profile._SETTING] = {profile._settings_scope(ui): {"enabled": True}}
        profile.record_text(ui, "favorite", "原神")
        asyncio.run(profile._load(ui, ui._personal_interest))
        self.open_more()
        page = ui._secondary_stack[-1]["body"]
        labels = ui_fixtures.labels(page)
        self.assertFalse(any("游戏 · 原神" in text for text in labels))
        self.assertFalse(any("本机主动互动 1 次" in text for text in labels))
        self.assertFalse(profile.detail_sync_enabled(ui))
        accept = next(c for c in visible_controls(page) if getattr(c, "content", None) == "同意同步作品与类型标签")
        accept.on_click(None)
        self.assertTrue(profile.detail_sync_enabled(ui))
        self.assertFalse(any(getattr(c, "content", None) == "同意同步作品与类型标签" for c in visible_controls(page)))

    def test_hydrogen_first_login_offers_agreement_and_preserves_denial(self):
        self.mount_signed_in("hydrogen")
        ui = self.ui
        self.assert_startup_prompt()
        self.assertTrue(self.banner_title("读取应用列表"))
        self.assertIsNotNone(self.banner_button("同意"))
        self.assertFalse(self.tasks("_read_recommendation_apps"))
        self.banner_button("用户协议与隐私政策").on_click(None)
        self.assertEqual(ui._secondary_stack[-1]["kind"], "policies")
        self.assertIsNone(consent(ui))
        ui.go_back()
        self.assertTrue(ui._pop_secondary_now())  # FakePage records the animation rather than running it.
        self.banner_button("不同意").on_click(None)
        self.assertIsNot(installed_decision(ui), True)
        ui.mount_shell()
        self.assertIsNone(self.banner_button("同意"))
        self.assertIsNone(self.banner_button("更多"))
        self.assertFalse(self.tasks("_read_recommendation_apps"))
        self.assertFalse(self.tasks("open_app_usage"))

    def test_background_cold_start_shows_one_actionable_prompt_on_resume(self):
        ui = self.ui
        ui._background_messages.visible = False
        self.mount_signed_in("oxygen")
        self.assertIsNone(self.banner_button("同意"))
        asyncio.run(ui._handle_online_lifecycle(SimpleNamespace(state=ft.AppLifecycleState.RESUME)))
        self.assert_startup_prompt()
        button = self.banner_button("不同意")
        asyncio.run(ui._handle_online_lifecycle(SimpleNamespace(state=ft.AppLifecycleState.SHOW)))
        self.assertIs(self.banner_button("不同意"), button)
        button.on_click(None)
        asyncio.run(ui._resume_online_tasks())
        self.assertIs(consent(ui), False)
        self.assertIsNone(self.banner_button("同意"))

    def test_startup_prompt_waits_behind_other_dialogs(self):
        self.mount_signed_in("hydrogen")
        ui = self.ui
        button = self.banner_button("同意")
        ui.show_dialog("软件更新", ft.Text("有新版本"))
        button.on_click(None)
        self.assertIsNone(consent(ui))
        self.assertFalse(self.tasks("_read_recommendation_apps"))
        ui.close_dialog()
        button.on_click(None)
        self.assertIs(consent(ui), True)
        self.assertEqual(len(self.tasks("_read_recommendation_apps")), 1)

    def test_usage_can_rank_recommendations_without_exposing_portrait_in_user_settings(self):
        import jimi_personalization as profile

        ui = self.ui
        self.mount_signed_in("oxygen")
        self.assert_startup_prompt()
        self.banner_button("同意").on_click(None)
        self.finish_list_read({"game_genshin": .5, "app_weread": .5})
        self.banner_button("同意").on_click(None)
        native = SimpleNamespace(
            app_usage_status=AsyncMock(return_value="granted"),
            app_usage_preferences=AsyncMock(return_value={"app_weread": .9, "slot:morning:app_weread": .8}),
        )
        with patch.object(ui, "_app_icon_service", return_value=native):
            for task_name in ("open_app_usage", "_read_app_usage"):
                handler, args, kwargs = self.tasks(task_name)[-1]
                asyncio.run(handler(*args, **kwargs))
        asyncio.run(profile._load(ui, ui._personal_interest))
        self.open_more()
        body = ui._secondary_stack[-1]["body"]
        self.assertNotIn("我的兴趣画像", ui_fixtures.labels(body))
        self.assertNotIn("当前用于推荐的兴趣", ui_fixtures.labels(body))
        self.assertTrue(any(getattr(c, "content", None) == "清除推荐画像" for c in visible_controls(body)))
        handler, args, kwargs = self.tasks("_analyze_portrait")[-1]
        asyncio.run(handler(*args, **kwargs))
        result = profile.local_portrait(ui)
        self.assertEqual(result.status, "ready")
        self.assertNotIn(result.summary, ui_fixtures.labels(body))
        self.assertFalse(any("微信读书" in text for text in ui_fixtures.labels(body)))
        self.assertIn("微信读书", result.summary)
        self.assertIn("上午", result.summary)
        self.toggle("应用使用情况", False)
        self.dialog_action("撤回")
        self.assertNotIn(result.summary, ui_fixtures.labels(body))
        handler, args, kwargs = self.tasks("_analyze_portrait")[-1]
        asyncio.run(handler(*args, **kwargs))
        after = profile.local_portrait(ui)
        self.assertEqual(after.status, "insufficient")
        self.assertNotIn(after.summary, ui_fixtures.labels(body))

    def test_system_access_only_after_separate_second_agreement(self):
        self.mount_signed_in("oxygen")
        ui = self.ui
        self.assert_startup_prompt()
        accept = self.banner_button("同意")
        self.assertIsNotNone(accept)
        self.assertTrue(self.banner_title("读取应用列表"))
        accept.on_click(None)
        accept.on_click(None)
        self.assertIs(consent(ui), True)
        self.assertIs(installed_decision(ui), True)
        self.assertIsNone(usage_decision(ui))
        self.assertFalse(self.tasks("open_app_usage"))
        self.assertFalse(self.banner_title("读取应用使用情况"))
        self.finish_list_read({})  # An empty but successfully queried launcher list is valid.
        self.assertTrue(installed_ready(ui))
        self.assertTrue(self.banner_title("读取应用使用情况"))
        self.assertFalse(self.tasks("open_app_usage"))
        accept_usage = self.banner_button("同意")
        accept_usage.on_click(None)
        accept_usage.on_click(None)
        self.assertIs(usage_decision(ui), True)
        self.assertTrue(source_consent(ui, "chat"))
        self.assertTrue(source_consent(ui, "weather"))
        self.assertEqual([args for _, args, _ in self.tasks("open_app_usage")], [(ui, ui.session)])
        ui.mount_shell()
        self.assertIsNone(self.banner_button("同意"))
        self.assertIsNone(self.banner_button("更多"))
        self.assertEqual(len(self.tasks("open_app_usage")), 1)

    def test_failed_list_read_does_not_request_usage_access(self):
        self.mount_signed_in("oxygen")
        self.assert_startup_prompt()
        self.banner_button("同意").on_click(None)
        self.finish_list_read(None)
        self.assertFalse(installed_ready(self.ui))
        self.assertFalse(self.banner_title("读取应用使用情况"))
        self.assertFalse(self.tasks("open_app_usage"))

    def test_oem_list_permission_is_requested_only_after_tapping_agree(self):
        self.mount_signed_in("oxygen")
        self.assert_startup_prompt()
        self.banner_button("同意").on_click(None)
        [(read, args, kwargs)] = self.tasks("_read_recommendation_apps")
        native = Mock(installed_app_access_status=AsyncMock(return_value="denied"),
                      request_installed_app_access=AsyncMock(return_value="granted"),
                      installed_app_preferences=AsyncMock(return_value={}))
        with patch.object(self.ui, "_app_icon_service", return_value=native):
            asyncio.run(read(*args, **kwargs))
        native.request_installed_app_access.assert_awaited_once_with(consent=True)
        native.installed_app_preferences.assert_awaited_once_with(consent=True)
        self.assertTrue(self.banner_title("读取应用使用情况"))
        native.open_app_usage_settings.assert_not_called()

    def test_permissions_attach_existing_update_probe_to_the_current_page_once(self):
        from jimi_update_native import UpdateNative

        ui = self.ui
        registry = ui.page._services
        probe = UpdateNative()
        ui._native_updater = probe
        self.assertFalse(any(item is probe for item in registry._services))
        # The fixture has no Flutter transport. Retain the actual Flet registry and its bookkeeping.
        with patch.object(type(registry), "update") as update:
            self.assertIs(ui._app_icon_service(), probe)
            self.assertIs(ui._app_icon_service(), probe)
        self.assertEqual(sum(item is probe for item in registry._services), 1)
        update.assert_called_once()

    def test_upgrade_can_decline_app_access_without_disabling_recommendations(self):
        ui = self.ui
        ui.session["uid"] = "101"
        set_consent(ui, True)  # Existing install with only the old master choice.
        self.mount_signed_in("oxygen")
        self.assert_startup_prompt()
        self.assertTrue(self.banner_title("读取应用列表"))
        self.banner_button("不同意").on_click(None)
        self.assertIs(consent(ui), True)
        self.assertIs(installed_decision(ui), False)
        self.assertFalse(self.tasks("open_app_usage"))
        self.assertFalse(self.tasks("_read_recommendation_apps"))
        ui.mount_shell()
        self.assertIsNone(self.banner_button("同意"))
        self.assertIsNone(self.banner_button("更多"))

    def test_stale_banner_cannot_approve_for_next_account_or_disabled_feature(self):
        self.mount_signed_in("oxygen")
        ui = self.ui
        self.assert_startup_prompt()
        old_button = self.banner_button("同意")
        ui.session = dict(ui.session, phone="13900000001", uid="102")
        old_button.on_click(None)
        self.assertIsNone(consent(ui))
        self.assertFalse(self.tasks("open_app_usage"))
        self.assertFalse(self.tasks("_read_recommendation_apps"))
        ui.mount_shell()
        self.assert_startup_prompt()
        second_button = self.banner_button("同意")
        ui._feature_flags.flags["search_preferences"] = False
        second_button.on_click(None)
        self.assertIsNone(consent(ui))
        ui.mount_shell()
        self.assertIsNone(self.banner_button("同意"))
        self.assertFalse(self.tasks("open_app_usage"))
        self.assertFalse(self.tasks("_read_recommendation_apps"))

    def test_unavailable_system_usage_access_preserves_installed_apps_and_can_be_revoked(self):
        self.mount_signed_in("oxygen")
        ui = self.ui
        self.assert_startup_prompt()
        self.banner_button("同意").on_click(None)
        self.finish_list_read({"music": 0.5})
        self.banner_button("同意").on_click(None)
        [(request, args, kwargs)] = self.tasks("open_app_usage")
        native = Mock(app_usage_status=AsyncMock(return_value="unavailable"),
                      open_app_usage_settings=AsyncMock(return_value=False))
        with patch.object(ui, "_app_icon_service", return_value=native):
            asyncio.run(request(*args, **kwargs))
        native.open_app_usage_settings.assert_awaited_once()
        self.assertTrue(installed_ready(ui))
        self.open_more()
        detail = ui._secondary_stack[-1]["body"]
        self.assertIn("暂时无法确认系统权限", ui_fixtures.labels(detail))
        manage = next(c for c in visible_controls(detail) if isinstance(c, ft.TextButton)
                      and c.content == "打开系统使用情况访问设置")
        manage.on_click(SimpleNamespace(control=manage))
        self.assertEqual(len(self.tasks("open_app_usage")), 2)
        request, args, kwargs = self.tasks("open_app_usage")[-1]
        native.app_usage_status.return_value = "granted"
        native.open_app_usage_settings.return_value = True
        native.open_app_usage_settings.reset_mock()
        with patch.object(ui, "_app_icon_service", return_value=native):
            asyncio.run(request(*args, **kwargs))
        native.open_app_usage_settings.assert_awaited_once()
        self.assertIn("系统已授权", ui_fixtures.labels(detail))
        self.toggle("应用使用情况", False)
        self.dialog_action("撤回")
        self.assertIs(usage_decision(ui), False)
        self.assertIs(installed_decision(ui), True)
        self.assertTrue(installed_ready(ui))

    def test_basic_search_rotates_without_starting_enhanced_collection(self):
        ui = self.ui
        ui.session["uid"] = "101"
        ui.show_primary("search", animate=False)
        state = ui._search_suggestions
        self.assertTrue(state.query())
        self.assertIsNotNone(state.task)
        self.assertIsNone(consent(ui))
        self.assertIsNone(getattr(ui, "_personal_interest", None))

        set_consent(ui, False)
        state.refresh()
        self.assertTrue(state.query())
        set_basic_enabled(ui, False)
        state.refresh()
        self.assertEqual(state.query(), "")
        self.assertIsNone(state.task)
        self.assertFalse(self.tasks("_read_recommendation_apps"))

    def test_search_visits_new_topics_in_one_stay_and_welcome_uses_the_same_interests(self):
        import jimi_personalization as p

        ui = self.ui
        self.mount_signed_in("oxygen")
        set_consent(ui, True)
        active = ui._personal_interest
        active.loaded = True
        p._choice(ui).update(installed_apps=True, installed_read=True, app_usage=True)
        active.installed_access = active.usage_access = "granted"
        active.installed = {key: .8 for key in ("app_weread", "app_bandlab", "app_bilibili",
            "game_honor_of_kings", "app_pydroid", "app_duolingo", "app_xiachufang", "travel_hiking")}
        active.usage = {"game_honor_of_kings": 1, "app_bilibili": .9}
        ui.show_primary("search", animate=False)
        search = ui._search_suggestions
        queries = [search.query()]

        async def tick(seconds):
            if seconds == search.interval:
                if len(queries) > 1 or search.query() != queries[0]:
                    queries.append(search.query())
                if len(queries) == 12:
                    search.set_active(False)

        with patch("jimi_search_suggestions.asyncio.sleep", side_effect=tick):
            asyncio.run(search._rotate(search.rotation))
        self.assertEqual(len(set(queries)), 12, queries)
        self.assertEqual(active.questions.visits["search"], 1)
        labels = ("微信读书", "BandLab", "哔哩哔哩", "王者荣耀", "Pydroid", "多邻国", "下厨房", "徒步")
        self.assertGreaterEqual(sum(any(label in text for text in queries) for label in labels), 6)

        assistant = ui._oxygen_search
        questions = []
        for _ in range(4):
            assistant._select(1, animate=False)
            questions.extend(assistant._suggestion_choices.values())
            assistant._select(2, animate=False)
        self.assertEqual(len(set(questions)), 12, questions)
        self.assertGreaterEqual(sum(any(label in item for item in questions) for label in labels), 6)

    @patch("jimi_personalization.suggestions", return_value=("千与千寻", "机器人技术"))
    def test_focus_and_draft_pause_rotation(self, candidates):
        ui = self.ui
        set_consent(ui, True)
        ui.show_primary("search", animate=False)
        state = ui._search_suggestions
        self.assertEqual(state.query(), "千与千寻")
        self.assertEqual(state.field.value, "")
        self.assertEqual(state.field.hint_text, "")
        self.assertIsNotNone(state.task)
        ui.set_aurora_focus(True)
        self.assertEqual(state.query(), "")
        self.assertIsNone(state.task)
        self.assertIn("搜索内容", state.field.hint_text)

        ui.aurora_input.value = "自行输入"
        ui._search_composer.changed()
        ui.set_aurora_focus(False)
        self.assertEqual(ui.search_query(), "自行输入")
        self.assertEqual(state.query(), "")
        self.assertEqual([call for call in candidates.call_args_list if call.args[1] == "search"],
                         [((ui, "search"), {})])

    @patch("jimi_personalization.suggestions", return_value=("千与千寻", "机器人技术"))
    def test_each_visible_line_controls_its_own_search_during_the_slide(self, _candidates):
        ui = self.ui
        set_consent(ui, True)
        ui.show_primary("search", animate=False)
        state = ui._search_suggestions
        clock = SimpleNamespace(now=20.0)
        active_step = []

        async def sleep(duration):
            if duration == state.transition_ms / 1000:
                self.assertEqual(state.cards[0].offset, ft.Offset(0, -1))
                self.assertEqual(state.cards[1].offset, ft.Offset(0, 0))
                self.assertEqual(state.query(), "千与千寻")
                clock.now += duration
                self.assertEqual(state.query(), "机器人技术")
                active_step.append(True)
            if duration == state.interval and active_step:
                state.set_active(False)

        with patch("jimi_search_suggestions.asyncio.sleep", side_effect=sleep), \
                patch("jimi_search_suggestions.time", SimpleNamespace(monotonic=lambda: clock.now)):
            asyncio.run(state._rotate(state.rotation))
        self.assertEqual(active_step, [True])
        self.assertEqual(state.query(), "")
        self.assertIsNone(state.task)

    def tap_search_button(self, label):
        """Tap the rendered Oxygen button; let the test decide when its queued task executes."""
        ui = self.ui
        pane = ui._primary_panes["search"]
        gesture, = (c for c in ui_fixtures.walk(pane) if isinstance(c, ft.GestureDetector)
                    and callable(c.on_tap) and ui_fixtures.labels(c) == [label])
        start = len(ui.page.scheduled)
        result = gesture.on_tap(SimpleNamespace(control=gesture))
        if inspect.isawaitable(result):
            asyncio.run(result)
        (task, args, kwargs), = ui.page.scheduled[start:]
        return task(*args, **kwargs)

    def test_recent_season_search_keeps_exact_displayed_text_in_jimi(self):
        ui = self.ui
        expected = "尼古喵喵 第二季"
        set_consent(ui, True)
        record_anime(ui, {"subject_id": 123, "title": "尼古喵喵"})
        ui.show_primary("search", animate=False)
        self.assertEqual(ui._search_suggestions.query(), expected)
        ui._search_catalogs[ui._cache_scope()] = {
            "尼古喵喵": "https://example.test/original",
            "尼古喵喵第二季": "https://example.test/season-2",
        }
        with patch("jimi_oxygen_feed._feed") as feeder:
            asyncio.run(self.tap_search_button("搜索"))
        feeder.assert_not_called()
        self.assertEqual(ui.search_query(), expected)
        self.assertEqual(ui.search_draft, expected)
        self.assertEqual(ui.store.history[0]["query"], expected)
        results = ui.store.history[0]["results"]
        self.assertEqual(results[0], {"title": "尼古喵喵第二季", "url": "https://example.test/season-2"})
        self.assertIn(results[0]["title"], ui_fixtures.labels(ui.search_result_host))

    def test_generic_recommendation_uses_the_same_normal_search_button(self):
        ui = self.ui
        set_consent(ui, True)
        ui.show_primary("search", animate=False)
        expected = "高评分番剧推荐"
        self.assertEqual(ui._search_suggestions.query(), expected)
        ui._search_catalogs[ui._cache_scope()] = {expected: "https://example.test/recommendations"}
        submitted = self.tap_search_button("搜索")
        ui._search_suggestions._display("下一条推荐")
        asyncio.run(submitted)
        self.assertEqual(ui.store.history[0]["query"], expected)
        self.assertIn(expected, ui_fixtures.labels(ui.search_result_host))

    def test_cold_start_restores_seen_hints_and_new_visits_use_different_questions(self):
        import jimi_personalization as profile

        ui = self.ui
        set_consent(ui, True)
        local = ui._personal_interest
        previous = profile.suggestions(ui, "search")[0]
        key = profile._projection_key(local.scope)
        ui.store.write_cache(ui._cache_scope(), key, json.dumps({
            "shown": {"search": [profile._fingerprint(previous)]}
        }), time.time_ns())
        ui.show_primary("search", animate=False)
        asyncio.run(profile._load(ui, local))
        first = ui._search_suggestions.query()
        self.assertNotEqual(first, previous)
        ui.show_primary("mine", animate=False)
        ui.show_primary("search", animate=False)
        self.assertNotEqual(ui._search_suggestions.query(), first)

        assistant = ui._oxygen_search
        assistant._select(1)
        original = tuple(assistant._suggestion_choices.values())
        self.assertEqual(len(original), 3)
        ui.show_primary("mine", animate=False)
        ui.show_primary("search", animate=False)
        renewed = tuple(assistant._suggestion_choices.values())
        self.assertEqual(len(renewed), 3)
        self.assertFalse(set(original).intersection(renewed))
        self.assertTrue(all(len(digest) == 24 for rows in local.shown.values() for digest in rows))

    def test_recent_search_changes_welcome_intent_for_the_same_game(self):
        import jimi_personalization as profile

        ui = self.ui
        self.mount_signed_in("oxygen")
        set_consent(ui, True)
        ui._personal_interest.loaded = True
        ui.show_primary("search", animate=False)
        assistant = ui._oxygen_search

        profile.record_text(ui, "search", "原神圣遗物怎么配")
        assistant._select(1, animate=False)
        first = tuple(assistant._suggestion_choices.values())
        self.assertTrue(any("原神" in question and "圣遗物" in question for question in first), first)
        tokens = dict(assistant._suggestion_choices)
        for _ in range(3):
            assistant.refresh_welcome()
            self.assertEqual(assistant._suggestion_choices, tokens)

        assistant._select(2, animate=False)
        profile.record_text(ui, "search", "原神的世界观是什么")
        assistant._select(1, animate=False)
        second = tuple(assistant._suggestion_choices.values())
        self.assertNotEqual(second, first)
        self.assertTrue(any("原神" in question and "世界观" in question for question in second), second)

    def test_accepted_suggestion_changes_style_weight_without_recording_an_interest_event(self):
        import jimi_personalization as profile

        ui = self.ui
        self.mount_signed_in("oxygen")
        set_consent(ui, True)
        local = ui._personal_interest
        local.loaded = True
        with patch("jimi_personalization.time.monotonic", return_value=100_000):
            profile.record_text(ui, "search", "原神圣遗物怎么配")
            profile.begin_suggestion_visit(ui, "assistant")
            questions = profile.suggestions(ui, "assistant")
            chosen = next(question for question in questions if "圣遗物" in question)
            intent = profile.assistant_intent(ui, chosen)
            profile.remember_suggestions(ui, "assistant", questions)
            self.assertFalse(local.assistant_feedback)
            before = profile._candidates(ui, local, "assistant")[1]
            interests = dict(local.entries)
            profile.remember_assistant_choice(ui, chosen, intent)
            after = profile._candidates(ui, local, "assistant")[1]
            self.assertGreater(after[chosen][0], before[chosen][0])
            self.assertEqual(local.entries, interests)

    def test_empty_profile_does_not_cycle_questions_after_the_candidates_are_exhausted(self):
        import jimi_personalization as profile

        ui = self.ui
        self.mount_signed_in("oxygen")
        set_consent(ui, True)
        ui._personal_interest.loaded = True
        with patch("jimi_personalization.time.monotonic", return_value=100_000) as clock:
            ui.show_primary("search", animate=False)
            assistant = ui._oxygen_search

            def visit():
                assistant._select(2, animate=False)
                assistant._select(1, animate=False)
                return set(assistant._suggestion_choices.values())

            shown = set()
            for _ in range(4):
                slate = visit()
                self.assertEqual(len(slate), 3)
                self.assertTrue(shown.isdisjoint(slate))
                shown.update(slate)
            # With no personal signals, public starters can fill several visits.
            # Once all are cooling down, never recycle the first three to fill a row.
            for _ in range(10):
                slate = visit()
                self.assertTrue(shown.isdisjoint(slate))
                if not slate:
                    break
                shown.update(slate)
            else:
                self.fail("Public fallback should be bounded")

            profile.record_text(ui, "search", "原神圣遗物怎么配")
            revised = visit()
            self.assertTrue(any("圣遗物" in question for question in revised), revised)
            self.assertTrue(revised.isdisjoint(shown))

            clock.return_value += 31 * 60
            self.assertTrue(visit())

    def test_recent_anime_interaction_surfaces_the_work_then_expires(self):
        import jimi_personalization as profile

        ui = self.ui
        self.mount_signed_in("oxygen")
        set_consent(ui, True)
        local = ui._personal_interest
        local.loaded = True
        post = {"subject_id": 10380, "title": "命运石之门"}
        with patch("jimi_personalization.time.monotonic", return_value=100_000) as clock:
            profile.record_anime(ui, post, "impression")
            self.assertFalse(local.assistant_recent)
            profile.record_anime(ui, post, "favorite")
            ui.show_primary("search", animate=False)
            assistant = ui._oxygen_search
            assistant._select(1, animate=False)
            self.assertTrue(any("命运石之门" in question for question in assistant._suggestion_choices.values()))
            self.assertTrue(local.assistant_recent)
            clock.return_value += 5 * 3600
            assistant._select(2, animate=False)
            assistant._select(1, animate=False)
            self.assertFalse(local.assistant_recent)
            # The work can still surface through the existing long-term profile.
            self.assertIn("命运石之门", {name for _, name, _ in profile.interest_details(ui)})

    def test_recent_assistant_intents_respect_revocation_clear_and_account_switch(self):
        import jimi_personalization as profile

        ui = self.ui
        self.mount_signed_in("oxygen")
        set_consent(ui, True)
        local = ui._personal_interest
        local.loaded = True
        profile.record_text(ui, "search", "原神圣遗物怎么配")
        profile.record_assistant_question(ui, "崩坏：星穹铁道怎么配队")
        self.assertEqual(len(local.assistant_recent), 2)

        profile.set_source_consent(ui, "chat", False)
        self.assertEqual(len(local.assistant_recent), 1)
        profile.record_assistant_question(ui, "原神的世界观是什么")
        self.assertEqual(len(local.assistant_recent), 1)
        profile.set_source_consent(ui, "chat", True)
        self.assertEqual(len(local.assistant_recent), 1)

        profile.clear_profile(ui)
        cleared = ui._personal_interest
        self.assertIsNot(cleared, local)
        self.assertFalse(cleared.assistant_recent)
        profile.record_text(ui, "search", "原神圣遗物怎么配")
        self.assertTrue(cleared.assistant_recent)
        ui.session = {**ui.session, "uid": "102"}
        self.assertIsNone(profile.consent(ui))
        set_consent(ui, True)
        self.assertIsNot(ui._personal_interest, cleared)
        self.assertFalse(ui._personal_interest.assistant_recent)

    def test_two_model_jobs_rerank_the_visible_welcome_using_titles_and_genres(self):
        import jimi_personalization as profile

        ui = self.ui
        set_consent(ui, True)
        local = ui._personal_interest
        local.loaded = True
        record_anime(ui, {"subject_id": 10380, "title": "命运石之门"}, "favorite")
        profile.record_text(ui, "search", "原神新手玩法")
        ui.show_primary("search", animate=False)
        assistant = ui._oxygen_search
        assistant._select(1)
        original = tuple(assistant._suggestion_choices.values())
        self.assertEqual(set(local.model_workers), {"search", "assistant"})

        def choose(_root, context, prompts):
            self.assertIn("命运石之门", context)
            self.assertIn("原神", context)
            self.assertNotIn("新手玩法", context)
            return {text: 1 if "配乐" in text or "原声" in text else -1 for text in prompts}

        jobs = [handler for handler, _, _ in ui.page.scheduled
                if handler.__qualname__ == "_schedule_model.<locals>.run"]
        self.assertEqual(len(jobs), 2)
        with patch("jimi_personalization_model.score_texts", side_effect=choose):
            for run in jobs:
                asyncio.run(run())
        self.assertEqual(set(local.model_scores), {"search", "assistant"})
        self.assertFalse(local.model_workers)
        updated = tuple(assistant._suggestion_choices.values())
        self.assertNotEqual(updated, original)
        self.assertIn("配乐", updated[0])
        self.assertTrue(any("命运石之门" not in text for text in updated))

    def test_bundled_model_changes_the_actual_slate_with_no_network(self):
        import jimi_personalization as profile

        ui = self.ui
        set_consent(ui, True)
        ui._personal_interest.loaded = True
        # Exercise long-term ranking after short-lived task intent expires.
        with patch("jimi_personalization.time.monotonic", return_value=time.monotonic() - 13 * 3600):
            record_anime(ui, {"subject_id": 10380, "title": "命运石之门"}, "favorite")
            profile.record_text(ui, "search", "原神新手玩法")
        ui.show_primary("search", animate=False)
        assistant = ui._oxygen_search
        assistant._select(1)
        first_search = profile.suggestions(ui, "search")
        first_questions = tuple(assistant._suggestion_choices.values())
        for handler, args, kwargs in list(ui.page.scheduled):
            if handler.__qualname__ == "_schedule_model.<locals>.run":
                asyncio.run(handler(*args, **kwargs))
        self.assertNotEqual(profile.suggestions(ui, "search"), first_search)
        self.assertNotEqual(tuple(assistant._suggestion_choices.values()), first_questions)
        self.assertEqual(len(set(assistant._suggestion_choices.values())), 3)

    def test_detailed_interests_outside_entertainment_get_relevant_questions(self):
        import jimi_personalization as profile

        ui = self.ui
        set_consent(ui, True)
        ui._personal_interest.loaded = True
        for topic, expected in (("烘焙", "烘焙 入门食谱"), ("电脑硬件", "电脑硬件 入门"),
                                ("古典音乐", "古典音乐 入门歌单")):
            profile.record_text(ui, "search", topic)
            _, pool = profile._candidates(ui, ui._personal_interest, "search")
            self.assertIn(expected, pool)
            self.assertNotIn(topic + " 第二季", pool)

    def test_ai_button_sends_the_displayed_recommendation_even_if_it_rotates(self):
        ui = self.ui
        set_consent(ui, True)
        record_anime(ui, {"subject_id": 123, "title": "尼古喵喵"})
        ui.show_primary("search", animate=False)
        expected = ui._search_suggestions.query()
        self.assertEqual(expected, "尼古喵喵 第二季")
        with patch.object(ui, "call_api", new=AsyncMock(return_value={"answer": "隔离回答"})) as api, \
                patch.object(ui, "_assert_plus_quota"):
            submitted = self.tap_search_button("基米思考")
            ui._search_suggestions._display("下一条推荐")
            asyncio.run(submitted)
        api.assert_awaited_once_with(ui._run_ai, expected, [])
        self.assertEqual(ui.store.history[0]["query"], expected)

    def test_typed_text_takes_priority_and_empty_actions_prompt_for_input(self):
        ui = self.ui
        set_consent(ui, True)
        ui.show_primary("search", animate=False)
        self.assertTrue(ui._search_suggestions.query())
        ui._search_catalogs[ui._cache_scope()] = {}
        ui.aurora_input.value = "我自己输入的问题"
        ui._search_composer.changed()
        asyncio.run(self.tap_search_button("搜索"))
        self.assertEqual(ui.store.history[0]["query"], "我自己输入的问题")
        with patch.object(ui, "call_api", new=AsyncMock(return_value={"answer": "隔离回答"})) as api, \
                patch.object(ui, "_assert_plus_quota"), patch.object(ui, "show_ai_loading"), \
                patch.object(ui, "show_ai_conversation"):
            asyncio.run(self.tap_search_button("基米思考"))
        api.assert_awaited_once_with(ui._run_ai, "我自己输入的问题", [])
        set_consent(ui, False)
        set_basic_enabled(ui, False)
        ui.aurora_input.value = ""
        ui._search_composer.changed()
        with patch.object(ui, "show_snack") as prompt, patch.object(ui, "call_api") as api:
            asyncio.run(self.tap_search_button("搜索"))
            prompt.assert_called_once_with("请输入搜索内容", True)
            prompt.reset_mock()
            asyncio.run(self.tap_search_button("基米思考"))
            prompt.assert_called_once_with("请输入想让小基米思考的问题", True)
            api.assert_not_called()

    async def android_back(self):
        root = SimpleNamespace(confirm_pop=AsyncMock())
        await self.ui.page.views[0].on_confirm_pop(SimpleNamespace(control=root))
        root.confirm_pop.assert_awaited_once_with(False)

    def assert_search_home(self):
        ui = self.ui
        self.assertEqual(ui.active_tab, "search")
        self.assertTrue(ui.search_result_host.content is ui._search_home_list, "search still shows results")
        labels = ui_fixtures.labels(ui.search_result_host)
        self.assertIn("公告", labels)
        self.assertIn("功能", labels)
        self.assertIsNone(ui._normal_search_pending)
        self.assertIsNone(ui._retained_search_result)
        self.assertIsNone(ui._last_exit_back_at)

    def test_android_back_restores_announcement_and_functions_after_results_or_no_matches(self):
        ui = self.ui
        ui.show_primary("search", animate=False)
        ui._search_catalogs[ui._cache_scope()] = {"本地条目": "https://example.test/item"}
        for query, label in (("本地条目", "本地条目"), ("查不到的内容", "暂无内容")):
            with self.subTest(query=query):
                ui.aurora_input.value = query
                asyncio.run(self.tap_search_button("搜索"))
                self.assertIn(label, ui_fixtures.labels(ui.search_result_host))
                with patch.object(ui, "show_snack") as snack:
                    asyncio.run(self.android_back())
                snack.assert_not_called()
                self.assert_search_home()

    def test_android_back_during_catalog_request_drops_its_late_response(self):
        ui = self.ui
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "尚在请求"
        submitted = self.tap_search_button("搜索")

        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()

            async def late_catalog(_):
                entered.set()
                await release.wait()
                return {"尚在请求": "https://example.test/late"}

            with patch.object(ui, "_get_search_catalog", side_effect=late_catalog):
                request = asyncio.create_task(submitted)
                try:
                    await asyncio.wait_for(entered.wait(), 2)
                    self.assertIn("正在搜索…", ui_fixtures.labels(ui.search_result_host))
                    await self.android_back()
                    self.assert_search_home()
                finally:
                    release.set()
                    await asyncio.wait_for(request, 2)
            self.assert_search_home()
            self.assertFalse(any(item.get("query") == "尚在请求" for item in ui.store.history))

        asyncio.run(scenario())

    def test_android_back_during_initial_disk_read_does_not_open_results_later(self):
        ui = self.ui
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "等待本地目录"
        submitted = self.tap_search_button("搜索")

        async def scenario():
            loop = asyncio.get_running_loop()
            reading = asyncio.Event()
            cached = loop.create_future()
            original = loop.run_in_executor

            def delay_catalog(executor, function, *args):
                if function == ui.store.read_cache and args[-1] == "search_catalog":
                    reading.set()
                    return cached
                return original(executor, function, *args)

            with patch.object(loop, "run_in_executor", side_effect=delay_catalog), \
                    patch.object(ui, "show_snack") as snack, patch.object(ui, "call_api") as api:
                request = asyncio.create_task(submitted)
                try:
                    await asyncio.wait_for(reading.wait(), 2)
                    await self.android_back()
                    snack.assert_not_called()
                finally:
                    cached.set_result({"video_db": {"等待本地目录": "https://example.test/cached"}})
                    await asyncio.wait_for(request, 2)
                self.assert_search_home()
                api.assert_not_called()

        asyncio.run(scenario())

    def test_web_search_returns_to_results_before_android_back_restores_home(self):
        ui = self.ui
        ui.show_primary("search", animate=False)
        ui._search_catalogs[ui._cache_scope()] = {}
        ui.aurora_input.value = "测试网页"
        asyncio.run(self.tap_search_button("搜索"))
        result_view = ui.search_result_host.content
        ui._embedded_browser_ready = True
        service = SimpleNamespace(motion_capabilities=AsyncMock(return_value={"embedded_browser": True}))
        with patch.object(ui, "_motion_service", return_value=service):
            asyncio.run(self.tap_search_button("联网搜索"))
        self.assertEqual(ui._secondary_stack[-1]["kind"], "web_search")
        controller = ui._embedded_browser
        asyncio.run(self.android_back())
        [(handler, args, kwargs)] = [t for t in ui.page.scheduled if t[0] == controller.back]
        with patch.object(type(controller.browser), "go_back", new=AsyncMock(return_value=False)):
            asyncio.run(handler(*args, **kwargs))
        self.assertTrue(ui._secondary_stack[-1]["closing"])
        self.assertTrue(ui._pop_secondary_now())  # FakePage records the close animation.
        self.assertIs(ui.search_result_host.content, result_view)
        self.assertIn("暂无内容", ui_fixtures.labels(ui.search_result_host))
        asyncio.run(self.android_back())
        self.assert_search_home()

    def test_oxygen_dock_leave_and_return_restores_search_home(self):
        ui = self.ui
        ui.show_primary("search", animate=False)
        ui._search_catalogs[ui._cache_scope()] = {}
        ui.aurora_input.value = "普通搜索"
        asyncio.run(self.tap_search_button("搜索"))
        self.assertIn("暂无内容", ui_fixtures.labels(ui.search_result_host))
        for tab, title in (("mine", "我的"), ("search", "搜索")):
            item, = (c for c in ui_fixtures.walk(ui._oxygen_bottom_nav)
                     if callable(getattr(c, "on_click", None)) and ui_fixtures.labels(c) == [title])
            item.on_click(SimpleNamespace(control=item))
            self.assertEqual(ui.active_tab, tab)
            [(slide, args, kwargs)] = [t for t in ui.page.scheduled if t[0] == ui._oxygen_scenes.slide
                                      and t[1][-1] == ui._oxygen_scenes.generation]
            asyncio.run(slide(*args, **kwargs))
        self.assert_search_home()

    @patch("jimi_personalization.suggestions", return_value=("如何学习编程", "机器人技术"))
    def test_normal_submission_makes_the_visible_suggestion_the_search_draft(self, _candidates):
        ui = self.ui
        set_consent(ui, True)
        ui.show_primary("search", animate=False)
        scope = ui._cache_scope()
        ui._search_catalogs[scope] = {"编程": "https://example.com/tutorial"}
        with patch.object(ui, "render_normal_search_results") as render:
            asyncio.run(ui.perform_normal_search())
            self.assertEqual(ui.search_draft, "如何学习编程")
            self.assertEqual(ui.aurora_input.value, ui.search_draft)
            self.assertEqual(ui._search_suggestions.query(), "")
            self.assertEqual(render.call_args.args[0], ui.search_draft)

    def test_more_can_grant_after_refusal_and_revoke_with_confirmation(self):
        ui = self.ui
        self.mount_signed_in("hydrogen")
        self.assert_startup_prompt()
        self.banner_button("不同意").on_click(None)
        ui.show_primary("mine", animate=False)
        self.open_more()
        self.toggle("应用列表", True)
        self.assertFalse(self.tasks("_read_recommendation_apps"))
        self.dialog_action("同意")
        self.assertIs(installed_decision(ui), True)
        self.finish_list_read({"games": .5})
        self.assertTrue(installed_ready(ui))
        self.dialog_action("不同意")  # Decline the separate usage request.
        self.assertIs(installed_decision(ui), True)
        self.assertIs(usage_decision(ui), False)
        self.assertFalse(self.tasks("open_app_usage"))
        body = ui._secondary_stack[-1]["body"]
        self.assertTrue(any(getattr(c, "content", None) == "打开系统应用列表权限设置" for c in visible_controls(body)))
        self.toggle("应用列表", False)
        self.dialog_action("取消")
        self.assertIs(installed_decision(ui), True)
        self.toggle("应用列表", False)
        self.dialog_action("撤回")
        self.assertIs(installed_decision(ui), False)
        self.assertFalse(installed_ready(ui))

    def test_denied_list_prompt_and_preferences_offer_direct_system_route(self):
        self.mount_signed_in("oxygen")
        ui = self.ui
        self.open_more()
        self.toggle("应用列表", True)
        self.dialog_action("同意")
        [(reader, args, kwargs)] = self.tasks("_read_recommendation_apps")
        native = Mock(installed_app_access_status=AsyncMock(return_value="denied"),
                      request_installed_app_access=AsyncMock(return_value="blocked"),
                      open_installed_app_settings=AsyncMock(return_value=True))
        with patch.object(ui, "_app_icon_service", return_value=native):
            asyncio.run(reader(*args, **kwargs))
            native.open_installed_app_settings.assert_not_awaited()
            self.dialog_action("打开系统设置")
            [(go, args, kwargs)] = self.tasks("open_installed_settings")
            asyncio.run(go(*args, **kwargs))
            native.open_installed_app_settings.assert_awaited_once()
        self.assertFalse(installed_ready(ui))
        self.assertIsNone(usage_decision(ui))
        detail = ui._secondary_stack[-1]["body"]
        button = next(c for c in visible_controls(detail) if getattr(c, "content", None) == "打开系统应用列表权限设置")
        button.on_click(None)
        self.assertEqual(len(self.tasks("open_installed_settings")), 2)
        native.open_app_usage_settings.assert_not_called()

    def test_account_has_no_duplicate_entry_and_details_can_turn_model_off(self):
        ui = self.ui
        self.mount_signed_in("oxygen")
        set_consent(ui, True)
        ui.open_account_page()
        self.assertNotIn("增强个性化推荐", ui_fixtures.labels(ui._secondary_stack[-1]["body"]))
        ui.go_back()
        self.assertTrue(ui._pop_secondary_now())
        self.open_more()
        detail = ui._secondary_stack[-1]["body"]
        controls = [c.content for c in visible_controls(detail) if isinstance(c, ft.TextButton)
                    and isinstance(c.content, str)]
        self.assertIn("清除推荐画像", controls)
        self.assertIn("重建推荐画像", controls)
        self.assertFalse(any("下载" in title for title in controls))
        self.toggle("本地推荐模型", False)
        self.assertFalse(model_enabled(ui))
        self.assertTrue(consent(ui))
        self.assertFalse(self.tasks("_read_recommendation_apps"))
        self.assertFalse(self.tasks("open_app_usage"))

    def test_default_switches_are_available_before_enhanced_consent(self):
        from jimi_personalization import ai_context_enabled, basic_enabled

        ui = self.ui
        self.mount_signed_in("oxygen")
        self.open_more()
        body = ui._secondary_stack[-1]["body"]
        switches = {control.label: control.value for control in visible_controls(body)
                    if isinstance(control, ft.Switch)}
        self.assertTrue(switches["基础个性化推荐"])
        self.assertTrue(switches["小基米回答参考我的兴趣"])
        self.assertFalse(switches["增强个性化推荐"])
        self.toggle("小基米回答参考我的兴趣", False)
        self.assertFalse(ai_context_enabled(ui))
        self.assertTrue(basic_enabled(ui))
        self.toggle("基础个性化推荐", False)
        self.assertFalse(basic_enabled(ui))
        self.assertIsNone(consent(ui))
        self.assertIsNone(installed_decision(ui))
        self.assertIsNone(usage_decision(ui))

    def test_master_requires_explaining_defaults_and_remembers_an_explicit_opt_out(self):
        ui = self.ui
        self.mount_signed_in("oxygen")
        self.open_more()
        self.toggle("增强个性化推荐", True)
        self.assertIsNone(consent(ui))
        dialog = next(c for c in reversed(ui.page._dialogs.controls) if c.open)
        notice = "".join(ui_fixtures.labels(dialog.content))
        self.assertIn("聊天", notice)
        self.assertIn("天气", notice)
        self.dialog_action("同意")
        self.assertTrue(source_consent(ui, "chat"))
        self.assertTrue(source_consent(ui, "weather"))
        self.assertIsNone(installed_decision(ui))
        self.assertIsNone(usage_decision(ui))
        list_prompt = next(c for c in reversed(ui.page._dialogs.controls) if c.open)
        self.assertEqual(list_prompt.title.value, "读取应用列表")
        self.dialog_action("不同意")
        self.assertTrue(consent(ui))
        self.assertIs(installed_decision(ui), False)
        self.toggle("天气定位用于本机推荐", False)
        self.toggle("增强个性化推荐", False)
        self.dialog_action("关闭")
        self.toggle("增强个性化推荐", True)
        self.dialog_action("同意")
        self.assertTrue(source_consent(ui, "chat"))
        self.assertFalse(source_consent(ui, "weather"))
        self.assertFalse(self.tasks("_read_recommendation_apps"))
        self.assertFalse(self.tasks("open_app_usage"))


if __name__ == "__main__":
    unittest.main()
