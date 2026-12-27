"""Local signals and scope boundaries, using synthetic content and a fake clock."""

import asyncio
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import jimi_personalization as profile
from jimi_personalization_sync import Journal


class LocalPersonalizationTests(unittest.TestCase):
    def setUp(self):
        store = SimpleNamespace(settings={}, save_settings=Mock())
        self.ui = SimpleNamespace(phone="fixture", store=store, session={}, oxygen_active=True,
                                  _cache_scope=lambda: "fixture-scope",
                                  page=SimpleNamespace(run_task=Mock()), _queue_cache=Mock(), show_snack=Mock(),
                                  feature_enabled=lambda _feature: True)

    def read_list(self, bridge=None):
        bridge = bridge or SimpleNamespace()
        bridge.installed_app_access_status = AsyncMock(return_value="not_required")
        bridge.installed_app_preferences = AsyncMock(return_value={})
        self.ui._app_icon_service = Mock(return_value=bridge)
        profile.set_installed_decision(self.ui, True)
        self.assertTrue(asyncio.run(profile.read_installed_apps(self.ui, self.ui.session)))

    def test_domain_reservation_survives_more_than_24_stronger_topics(self):
        games = tuple(("games", f"游戏 {i}", 99 - i) for i in range(30))
        other = (("anime", "昨日追番", 6), ("anime", "新番", 5), ("music", "吉他", 4))
        for anime in (False, True):
            details = profile._detail_topics((*games, *other), "昨日追番", anime)
            names = [row[1] for row in details]
            expected = ["游戏 0", *(["新番"] if anime else []), "吉他"]
            self.assertEqual(names, expected + [f"游戏 {i}" for i in range(1, 25 - len(expected))])

    def test_semantic_budget_prefers_one_per_topic_before_variants(self):
        for count in (0, 1, 24, 35, 48, 51):
            pool = {f"{topic}-{index}": (1., str(topic), "starter", "games")
                    for topic in range(count) for index in range(2)}
            expected = tuple(f"{topic}-{index}" for index in range(2) for topic in range(count))[:48]
            self.assertEqual(profile._semantic_candidates(pool), expected)

    def test_dwell_is_short_only_and_video_exposure_is_inert(self):
        profile.set_consent(self.ui, True)
        local = self.ui._personal_interest
        local.loaded = True
        profile.record_text(self.ui, "dwell", "周末聊聊附近的运动")
        profile.record(self.ui, "video", "impression")
        profile.record_anime(self.ui, {"subject_id": 123, "title": "测试番剧"}, "impression")
        self.assertEqual(set(local.short), {"sports"})
        self.assertEqual(local.entries, {})
        self.assertEqual(local.recent, ())
        self.ui._queue_cache.assert_not_called()
        profile.record(self.ui, "video", "watch")
        self.assertEqual(local.entries["video"][0], 4)

    def test_detailed_public_works_and_genres_promote_and_decay_together(self):
        from jimi_interest_catalog import DETAIL_PARENTS, anime_details, text_details
        ui = self.ui
        profile.set_consent(ui, True)
        active = ui._personal_interest
        active.loaded = True
        anime = {"subject_id": 10380, "title": "命运石之门", "tags": [{"name": "悬疑"}, "任意私有标签"]}
        self.assertEqual(anime_details(anime), ("anime_steins_gate", "anime_scifi", "anime_mystery"))
        self.assertEqual(text_details("对原神不感兴趣，不过喜欢王者荣耀"), ("game_honor_of_kings", "game_moba"))
        self.assertEqual(profile.text_category("不想看机甲番剧"), "")
        self.assertEqual(text_details("我的世界里天天下雨"), ())
        self.assertEqual({DETAIL_PARENTS[key] for key in text_details("一起聊聊交响乐、烘焙和旅行摄影")},
                         {"music", "food", "travel"})
        start = 1_800_000_000
        for n, action in enumerate(("favorite", "share", "like")):
            with patch.object(profile.time, "time", return_value=start + n * 86401):
                profile.record_anime(ui, anime, action)
                profile.record_anime(ui, anime, action)
                self.assertEqual(active.entries["anime_scifi"][4], n + 1)
                if not n:
                    self.assertFalse(profile.long_term_labels(ui))
        with patch.object(profile.time, "time", return_value=start + 2 * 86401):
            self.assertEqual({row[0] for row in profile.long_term_labels(ui)},
                             {"anime", "anime_steins_gate", "anime_scifi", "anime_mystery"})
            self.assertIn("命运石之门", {row[1] for row in profile.interest_details(ui)})
        with patch.object(profile.time, "time", return_value=start + 400 * 86400):
            self.assertFalse(profile.interest_details(ui))
            self.assertFalse(profile.long_term_labels(ui))

    def test_upgrade_consent_private_text_and_local_only_titles(self):
        ui = self.ui
        ui.store.settings[profile._SETTING] = {profile._settings_scope(ui): {"enabled": True, "chat": True}}
        active = profile._profile(ui)
        active.loaded = True
        active.journal = Mock()

        def labels_sent():
            callback, *args = ui.page.run_task.call_args.args
            self.assertIs(callback, profile._queue_categories)
            asyncio.run(callback(*args))
            return active.journal.add_categories.call_args.args[0]

        self.assertFalse(profile.detail_sync_enabled(ui))
        profile.record_text(ui, "favorite", "原神配队 #私有文字样本")
        self.assertEqual(labels_sent(), ("games",))
        profile.set_detail_sync(ui, True)
        profile.record_text(ui, "like", "原神配队 #私有文字样本")
        self.assertEqual(set(labels_sent()), {"game_genshin", "games", "game_open_world", "game_rpg"})
        profile.record_text(ui, "assistant", "私聊问题：原神是什么")
        self.assertEqual(labels_sent(), ("games",))
        private_title = "目录作品甲"
        profile.record_anime(ui, {"subject_id": 99995555, "title": private_title, "tags": ["科幻", "任意标签"]}, "share")
        self.assertEqual(labels_sent(), ("anime", "anime_scifi"))
        self.assertIn(private_title, {row[1] for row in profile.interest_details(ui)})
        stored = ui._queue_cache.call_args.args[1]
        ui.store.read_cache = Mock(return_value=stored)
        ui._personal_interest = None
        loaded = profile._profile(ui)
        asyncio.run(profile._load(ui, loaded))
        self.assertIn(private_title, {row[1] for row in profile.interest_details(ui)})
        self.assertNotIn("私有文字样本", repr(stored))
        self.assertNotIn("任意标签", repr(stored))
        profile.clear_profile(ui)
        self.assertFalse(profile.interest_details(ui))

    def test_journal_omits_unknown_and_detailed_labels_against_an_old_server(self):
        root = Path("D:/JIMI测试输出")
        root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="portrait-compat-", dir=root) as path:
            journal = Journal(Path(path) / "local.sqlite3", "fixture")
            journal.add_categories(("games", "game_genshin", "private-sample"), 2)
            self.assertNotIn(b"private-sample", journal.path.read_bytes())
            journal._change(lambda s: s.update(snapshot={"epoch": 0, "version": 0}))
            _, batch = journal._change(journal._operation)
            self.assertEqual([row["label"] for row in batch["labels"]], ["games"])
            self.assertNotIn("game_genshin", repr(batch))

    def test_existing_account_refreshes_server_capability_before_discarding_detail(self):
        root = Path("D:/JIMI测试输出")
        root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="portrait-upgrade-", dir=root) as path:
            journal = Journal(Path(path) / "local.sqlite3", "fixture")
            journal._change(lambda s: s.update(snapshot={"epoch": 0, "version": 3}))
            journal.add_categories(("games", "game_genshin"), 2)
            writes = []
            def request(_base, _phone, _token, _path="", payload=None):
                if payload is not None:
                    writes.append(payload)
                return 200, {"epoch": 0, "version": 3 + len(writes), "detail_version": 1, "labels": []}
            journal.sync("https://fixture.invalid", "fixture", "synthetic", request=request)
            self.assertEqual([{row["label"] for row in write["labels"]} for write in writes],
                             [{"games", "game_genshin"}])

    def test_local_catalogue_window_and_reasons_do_not_include_ignored_exposures(self):
        ui = self.ui
        profile.set_consent(ui, True)
        local = ui._personal_interest
        local.loaded = True
        for index in range(profile._MAX_LOCAL_TITLES + 2):
            profile.record_anime(ui, {"subject_id": 90000 + index, "title": f"测试作品{index}"}, "favorite")
        self.assertEqual(len(local.titles), profile._MAX_LOCAL_TITLES)
        self.assertNotIn("subject:90000", local.entries)
        self.assertNotIn(("anime", "测试作品0"), profile.detail_reasons(ui))
        self.assertIn("本机主动互动 1 次，涉及 1 天", profile.detail_reasons(ui)[("anime", "测试作品2")])
        self.assertEqual(profile.long_term_labels(ui), ())
        profile.record_text(ui, "dwell", "旅行摄影")
        self.assertEqual(profile.detail_reasons(ui)[("travel", "旅行摄影")], ("近期短暂浏览",))
        self.assertNotIn("travel_photography", local.entries)

    def test_city_uses_independent_authorization_and_repeated_actual_days(self):
        profile.set_consent(self.ui, True)
        self.ui._personal_interest.loaded = True
        self.assertTrue(profile.source_consent(self.ui, "weather"))
        profile.set_source_consent(self.ui, "weather", False)
        profile.record_weather(self.ui, "测试城市甲")
        self.assertEqual(profile.local_city(self.ui), "")
        self.assertFalse(self.ui._personal_interest.city)
        profile.set_source_consent(self.ui, "weather", True)
        for day in (20000, 20000, 20001, 20002):
            with patch("jimi_personalization.time.time", return_value=day * 86400):
                profile.record_weather(self.ui, "测试城市甲")
        self.assertEqual(profile.local_city(self.ui), "测试城市甲")
        with patch("jimi_personalization.time.time", return_value=20003 * 86400):
            profile.record_weather(self.ui, "测试城市乙")
        self.assertEqual(profile.local_city(self.ui), "测试城市甲")
        profile.set_source_consent(self.ui, "weather", False)
        self.assertEqual(profile.local_city(self.ui), "")

    def test_old_master_consent_does_not_silently_enable_new_defaults(self):
        ui = self.ui
        ui.store.settings[profile._SETTING] = {profile._settings_scope(ui): {"enabled": True}}
        for source in ("chat", "weather"):
            self.assertFalse(profile.source_consent(ui, source))
        profile.set_source_consent(ui, "chat", False)
        profile.set_consent(ui, False)
        profile.set_consent(ui, True)
        self.assertFalse(profile.source_consent(ui, "chat"))
        self.assertTrue(profile.source_consent(ui, "weather"))
        self.assertIsNone(profile.installed_decision(ui))
        self.assertIsNone(profile.usage_decision(ui))

    def test_reregistering_the_same_phone_does_not_inherit_profile_consent(self):
        self.ui.session = {"uid": "00010"}
        profile.set_consent(self.ui, True)
        old = self.ui._personal_interest
        self.ui.session = {"uid": "00011"}
        self.assertIsNone(profile.consent(self.ui))
        self.assertFalse(profile._attached(self.ui, old))
        profile.set_consent(self.ui, False)
        self.ui.session = {"uid": "00010"}
        self.assertIs(profile.consent(self.ui), True)

    def test_usage_decision_remembers_old_grants_decline_and_reset_boundary(self):
        ui = self.ui
        profile.set_consent(ui, True)
        self.assertIsNone(profile.usage_decision(ui))
        settings = profile._choice(ui)
        settings["usage_since"] = 1234
        self.assertIs(profile.usage_decision(ui), True)
        self.assertIsNone(profile.installed_decision(ui))
        ui.page.run_task.reset_mock()
        profile.resume(ui)
        ui.page.run_task.assert_not_called()
        self.read_list()
        self.assertIs(ui.page.run_task.call_args.args[0], profile._read_app_usage)
        with patch("jimi_personalization.time.time", return_value=2000):
            profile.clear_profile(ui)
        self.assertEqual(settings["usage_since"], 2_000_000)
        self.assertIs(profile.usage_decision(ui), True)
        profile.set_usage_decision(ui, False)
        self.assertNotIn("usage_since", settings)
        self.assertIs(profile.usage_decision(ui), False)
        ui.page.run_task.reset_mock()
        profile.resume(ui)
        self.assertEqual(ui.page.run_task.call_args.args[0], profile.read_installed_apps)
        with patch("jimi_personalization.time.time", return_value=3000):
            profile.set_usage_decision(ui, True)
        self.assertEqual(settings["usage_since"], 3_000_000)
        ui.store.save_settings.side_effect = OSError("synthetic disk error")
        with self.assertRaises(OSError):
            profile.set_usage_decision(ui, False)
        self.assertIs(profile.usage_decision(ui), True)
        self.assertEqual(settings["usage_since"], 3_000_000)

    def test_return_from_usage_settings_rereads_without_reopening(self):
        ui = self.ui
        bridge = SimpleNamespace(app_usage_status=AsyncMock(return_value="denied"),
                                 open_app_usage_settings=AsyncMock(return_value=True),
                                 app_usage_preferences=AsyncMock(return_value={"games": .4, "pkg.test": 1}))
        ui._app_icon_service = Mock(return_value=bridge)
        profile.set_consent(ui, True)
        asyncio.run(profile.open_app_usage(ui, ui.session))
        ui._app_icon_service.assert_not_called()
        self.read_list(bridge)
        profile.set_usage_decision(ui, True)
        asyncio.run(profile.open_app_usage(ui, ui.session))
        bridge.open_app_usage_settings.assert_awaited_once()
        bridge.app_usage_preferences.assert_not_awaited()
        profile.resume(ui)
        read, *args = ui.page.run_task.call_args.args
        self.assertIs(read, profile._read_app_usage)
        bridge.app_usage_status.return_value = "granted"  # The user enabled the switch in Android Settings.
        asyncio.run(read(*args))
        self.assertEqual(ui._personal_interest.usage, {"games": .4})
        ui.page.run_task.reset_mock()
        profile.resume(ui)
        ui.page.run_task.assert_not_called()
        bridge.open_app_usage_settings.assert_awaited_once()
        profile.set_usage_decision(ui, False)
        self.assertEqual(ui._personal_interest.usage, {})
        asyncio.run(read(*args))
        bridge.app_usage_preferences.assert_awaited_once()

    def test_leaving_usage_settings_without_grant_never_reads_activity(self):
        ui = self.ui
        bridge = SimpleNamespace(app_usage_status=AsyncMock(return_value="denied"),
                                 open_app_usage_settings=AsyncMock(return_value=True),
                                 app_usage_preferences=AsyncMock(return_value={"music": .8}))
        profile.set_consent(ui, True)
        self.read_list(bridge)
        profile.set_usage_decision(ui, True)
        asyncio.run(profile.open_app_usage(ui, ui.session))
        bridge.open_app_usage_settings.assert_awaited_once()
        profile.resume(ui)
        read, *args = ui.page.run_task.call_args.args
        self.assertIs(read, profile._read_app_usage)
        asyncio.run(read(*args))
        self.assertGreaterEqual(bridge.app_usage_status.await_count, 2)
        bridge.app_usage_preferences.assert_not_awaited()
        self.assertEqual(ui._personal_interest.usage, {})
        self.assertEqual(ui._personal_interest.usage_access, "denied")
        bridge.open_app_usage_settings.assert_awaited_once()

    def test_manual_manage_usage_opens_settings_even_when_already_granted(self):
        ui = self.ui
        bridge = SimpleNamespace(app_usage_status=AsyncMock(return_value="granted"),
                                 open_app_usage_settings=AsyncMock(return_value=True))
        profile.set_consent(ui, True)
        self.read_list(bridge)
        profile.set_usage_decision(ui, True)
        asyncio.run(profile.open_app_usage(ui, ui.session))
        bridge.open_app_usage_settings.assert_not_awaited()
        asyncio.run(profile.open_app_usage(ui, ui.session, force_settings=True))
        bridge.open_app_usage_settings.assert_awaited_once()

    def test_old_account_cannot_open_usage_settings_or_apply_inflight_scores(self):
        ui = self.ui
        ui.session = {"uid": "01"}
        first = ui.session
        second = {"uid": "02"}
        profile.set_consent(ui, True)
        self.read_list()
        profile.set_usage_decision(ui, True)
        old = ui._personal_interest

        async def switch_during_status():
            ui.session = second
            return "denied"

        bridge = SimpleNamespace(app_usage_status=AsyncMock(side_effect=switch_during_status),
                                 open_app_usage_settings=AsyncMock())
        ui._app_icon_service = Mock(return_value=bridge)
        asyncio.run(profile.open_app_usage(ui, first))
        self.assertIsNone(profile.usage_decision(ui))
        profile.set_consent(ui, True)
        profile.set_usage_decision(ui, True)
        asyncio.run(profile.open_app_usage(ui, first))
        bridge.app_usage_status.assert_awaited_once()
        bridge.open_app_usage_settings.assert_not_awaited()

        ui.session = first
        ui._personal_interest = old
        profile.resume(ui)
        read, *args = ui.page.run_task.call_args.args
        async def revoke(**_):
            profile.set_usage_decision(ui, False)
            return {"music": 1}
        bridge.app_usage_status.side_effect = None
        bridge.app_usage_status.return_value = "granted"
        bridge.app_usage_preferences = AsyncMock(side_effect=revoke)
        asyncio.run(read(*args))
        bridge.app_usage_preferences.assert_awaited_once()
        self.assertEqual(old.usage, {})

    def test_first_read_is_explicit_and_empty_success_differs_from_failure(self):
        ui = self.ui
        bridge = SimpleNamespace(installed_app_access_status=AsyncMock(return_value="not_required"),
                                 installed_app_preferences=AsyncMock(side_effect=[None, {}]),
                                 app_usage_status=AsyncMock(), app_usage_preferences=AsyncMock())
        ui._app_icon_service = Mock(return_value=bridge)
        ui._sync_recommendation_banner = Mock()
        profile.set_consent(ui, True)
        self.assertFalse(asyncio.run(profile.read_installed_apps(ui, ui.session)))
        ui._app_icon_service.assert_not_called()
        profile.set_installed_decision(ui, True)
        self.assertFalse(asyncio.run(profile.read_installed_apps(ui, ui.session)))
        self.assertFalse(profile.installed_ready(ui))
        ui._sync_recommendation_banner.assert_not_called()
        ui.page.run_task.reset_mock()
        profile.resume(ui)
        self.assertEqual(ui.page.run_task.call_args.args, (profile.read_installed_apps, ui, ui.session))
        self.assertTrue(asyncio.run(profile.read_installed_apps(ui, ui.session)))
        self.assertTrue(profile.installed_ready(ui))
        ui._sync_recommendation_banner.assert_called_once()
        self.assertIsNone(profile.usage_decision(ui))
        bridge.app_usage_status.assert_not_awaited()
        bridge.app_usage_preferences.assert_not_awaited()
        profile.set_usage_decision(ui, False)
        self.assertTrue(profile.installed_ready(ui))
        del ui._personal_interest  # A new process keeps the decisions, not a stale list of scores.
        ui.page.run_task.reset_mock()
        profile.resume(ui)
        self.assertTrue(profile.installed_ready(ui))
        self.assertEqual(ui.page.run_task.call_args.args, (profile.read_installed_apps, ui, ui.session))

    def test_denied_list_request_offers_settings_only_when_chosen_and_rereads_on_return(self):
        ui = self.ui
        bridge = SimpleNamespace(installed_app_access_status=AsyncMock(return_value="denied"),
                                 request_installed_app_access=AsyncMock(return_value="blocked"),
                                 open_installed_app_settings=AsyncMock(return_value=True),
                                 installed_app_preferences=AsyncMock(return_value={"games": .5}))
        ui._app_icon_service = Mock(return_value=bridge)
        profile.set_consent(ui, True)
        profile.set_installed_decision(ui, True)
        self.assertFalse(asyncio.run(profile.read_installed_apps(ui, ui.session)))
        bridge.installed_app_access_status.assert_awaited_once()
        bridge.request_installed_app_access.assert_not_awaited()
        bridge.open_installed_app_settings.assert_not_awaited()
        self.assertFalse(asyncio.run(profile.read_installed_apps(ui, ui.session, request_access=True)))
        bridge.request_installed_app_access.assert_awaited_once_with(consent=True)
        bridge.open_installed_app_settings.assert_not_awaited()
        bridge.installed_app_access_status.return_value = "blocked"
        self.assertFalse(asyncio.run(profile.read_installed_apps(ui, ui.session)))
        bridge.open_installed_app_settings.assert_not_awaited()
        self.assertFalse(asyncio.run(profile.read_installed_apps(ui, ui.session, request_access=True)))
        bridge.request_installed_app_access.assert_awaited_once_with(consent=True)
        bridge.open_installed_app_settings.assert_not_awaited()
        asyncio.run(profile.open_installed_settings(ui, ui.session))
        bridge.open_installed_app_settings.assert_awaited_once()
        bridge.installed_app_preferences.assert_not_awaited()
        self.assertFalse(profile.installed_ready(ui))
        self.assertIsNone(profile.usage_decision(ui))
        bridge.installed_app_access_status.return_value = "granted"
        profile.resume(ui)
        read, *args = ui.page.run_task.call_args.args
        self.assertIs(read, profile.read_installed_apps)
        self.assertTrue(asyncio.run(read(*args)))
        self.assertTrue(profile.installed_ready(ui))
        self.assertEqual(ui._personal_interest.installed, {"games": .5})
        bridge.installed_app_preferences.assert_awaited_once_with(consent=True)
        bridge.open_installed_app_settings.assert_awaited_once()

    def test_system_list_shortcut_never_opens_for_stale_session_or_revoked_consent(self):
        ui = self.ui
        bridge = SimpleNamespace(open_installed_app_settings=AsyncMock(return_value=False))
        ui._app_icon_service = Mock(return_value=bridge)
        ui.show_snack = Mock()
        profile.set_consent(ui, True)
        asyncio.run(profile.open_installed_settings(ui, ui.session))
        profile.set_installed_decision(ui, True)
        asyncio.run(profile.open_installed_settings(ui, object()))
        bridge.open_installed_app_settings.assert_not_awaited()
        asyncio.run(profile.open_installed_settings(ui, ui.session))
        bridge.open_installed_app_settings.assert_awaited_once()
        self.assertIn("长按桌面", ui.show_snack.call_args.args[0])
        self.assertFalse(profile.installed_ready(ui))
        profile.set_installed_decision(ui, False)
        asyncio.run(profile.open_installed_settings(ui, ui.session))
        bridge.open_installed_app_settings.assert_awaited_once()

    def test_explicit_list_grant_survives_early_activity_callback(self):
        ui = self.ui
        bridge = SimpleNamespace(installed_app_access_status=AsyncMock(return_value="denied"),
                                 request_installed_app_access=AsyncMock(return_value="granted"),
                                 installed_app_preferences=AsyncMock(side_effect=[None, {"music": .5}]))
        ui._app_icon_service = Mock(return_value=bridge)
        profile.set_consent(ui, True)
        profile.set_installed_decision(ui, True)
        with patch("jimi_personalization.asyncio.sleep", new_callable=AsyncMock):
            self.assertTrue(asyncio.run(profile.read_installed_apps(ui, ui.session, request_access=True)))
        bridge.request_installed_app_access.assert_awaited_once_with(consent=True)
        self.assertEqual(bridge.installed_app_preferences.await_count, 2)
        self.assertEqual(ui._personal_interest.installed, {"music": .5})
        self.assertTrue(profile.installed_ready(ui))

    def test_installed_prompt_cannot_finish_on_a_replaced_grant(self):
        ui = self.ui
        profile.set_consent(ui, True)
        profile.set_installed_decision(ui, True)

        async def replace_grant(*, consent):
            profile.set_installed_decision(ui, False)
            profile.set_installed_decision(ui, True)
            return "granted"

        bridge = SimpleNamespace(installed_app_access_status=AsyncMock(return_value="denied"),
                                 request_installed_app_access=AsyncMock(side_effect=replace_grant),
                                 installed_app_preferences=AsyncMock(return_value={"music": .9}))
        ui._app_icon_service = Mock(return_value=bridge)
        self.assertFalse(asyncio.run(profile.read_installed_apps(ui, ui.session, request_access=True)))
        bridge.request_installed_app_access.assert_awaited_once_with(consent=True)
        bridge.installed_app_preferences.assert_not_awaited()
        self.assertTrue(profile.installed_decision(ui))
        self.assertFalse(profile.installed_ready(ui))
        self.assertEqual(ui._personal_interest.installed, {})

    def test_installed_read_save_failure_rolls_back_and_allows_retry(self):
        ui = self.ui
        profile.set_consent(ui, True)
        profile.set_installed_decision(ui, True)
        bridge = SimpleNamespace(installed_app_access_status=AsyncMock(return_value="granted"),
                                 installed_app_preferences=AsyncMock(return_value={"music": .9}))
        ui._app_icon_service = Mock(return_value=bridge)
        ui.store.save_settings.side_effect = OSError("full")
        self.assertFalse(asyncio.run(profile.read_installed_apps(ui, ui.session)))
        self.assertFalse(profile.installed_ready(ui))
        self.assertIsNone(ui._personal_interest.installed_task)
        self.assertEqual(ui._personal_interest.installed, {})
        ui.store.save_settings.side_effect = None
        self.assertTrue(asyncio.run(profile.read_installed_apps(ui, ui.session)))
        self.assertTrue(profile.installed_ready(ui))
        self.assertEqual(ui._personal_interest.installed, {"music": .9})

    def test_installed_scores_stay_local_and_respond_to_revocation(self):
        ui = self.ui
        bridge = SimpleNamespace(installed_app_access_status=AsyncMock(return_value="granted"),
                                 installed_app_preferences=AsyncMock(return_value={
            "games": .8, "sensitive.package": 1, "video": float("nan"), "music": True}))
        ui._app_icon_service = Mock(return_value=bridge)
        profile.set_consent(ui, True)
        profile.set_installed_decision(ui, True)
        self.assertTrue(asyncio.run(profile.read_installed_apps(ui, ui.session)))
        active = ui._personal_interest
        self.assertEqual(active.installed, {"games": .8})
        self.assertEqual(profile.suggestions(ui, "search")[0], "多人联机游戏推荐")
        self.assertNotIn("sensitive.package", repr(ui.store.settings))
        self.assertEqual(profile.long_term_labels(ui), ())
        ui._queue_cache.assert_not_called()
        profile.set_installed_decision(ui, False)
        self.assertEqual(active.installed, {})
        self.assertFalse(profile.installed_ready(ui))
        self.assertNotIn("多人联机游戏推荐", profile.suggestions(ui, "search"))
        ui.page.run_task.reset_mock()
        profile.resume(ui)
        ui.page.run_task.assert_not_called()

    def test_app_topics_change_ranked_details_without_accumulating_or_syncing(self):
        ui = self.ui
        topics = {"game_genshin": .5, "game_open_world": .4, "foreign.package": 1}
        bridge = SimpleNamespace(installed_app_access_status=AsyncMock(return_value="granted"),
                                 installed_app_preferences=AsyncMock(return_value=topics),
                                 app_usage_status=AsyncMock(return_value="granted"),
                                 app_usage_preferences=AsyncMock(return_value=topics))
        ui._app_icon_service = Mock(return_value=bridge)
        profile.set_consent(ui, True)
        profile.set_installed_decision(ui, True)
        self.assertTrue(asyncio.run(profile.read_installed_apps(ui, ui.session)))
        self.assertIn(("games", "原神", 1), profile.interest_details(ui))
        profile.set_usage_decision(ui, True)
        for observed in (10000, 15000):
            with patch("jimi_personalization.time.monotonic", return_value=observed):
                profile.resume(ui)
                request, *args = ui.page.run_task.call_args.args
                self.assertIs(request, profile._read_app_usage)
                asyncio.run(request(*args))
            self.assertIn(("games", "原神", 3.5), profile.interest_details(ui))
        self.assertEqual(profile.long_term_labels(ui), ())
        self.assertEqual(ui._personal_interest.entries, {})
        self.assertNotIn("foreign.package", repr(ui._personal_interest))
        profile.set_usage_decision(ui, False)
        self.assertIn(("games", "原神", 1), profile.interest_details(ui))
        profile.set_installed_decision(ui, False)
        self.assertEqual(profile.interest_details(ui), ())

    def test_activity_labels_and_period_only_evidence_reach_both_recommendation_surfaces(self):
        from jimi_local_portrait import analyze
        from jimi_update_native.service import UpdateNative

        ui = self.ui
        profile.set_consent(ui, True)
        self.read_list()
        profile.set_usage_decision(ui, True)
        active = ui._personal_interest
        active.usage_access = "granted"
        topics = ("app_photo_editing", "app_instrument_practice", "app_podcasts", "app_stargazing",
                  "travel_hiking", "sports_football", "food_baking", "study_languages")
        raw = {f"slot:morning:{topic}": .4 for topic in (*topics, "a.private.package")}
        native = UpdateNative._app_category_scores(raw, usage=True)
        active.usage = profile._app_category_scores(native, usage=True)
        evidence = tuple(profile._portrait_evidence(ui, active))
        self.assertEqual({row.slug for row in evidence}, set(topics))
        result = analyze(None, evidence)
        self.assertEqual(len(result.themes), 5)
        with patch.object(profile, "local_portrait", return_value=result):
            ranked = profile.recommendation_interests(ui)
            self.assertEqual(len(ranked), len(topics))
            # Even a supported activity outside the five summary themes gets the model score.
            self.assertTrue(all(score > 2 for _, _, score in ranked))
            for surface in ("assistant", "search"):
                _, candidates = profile._candidates(ui, active, surface)
                self.assertGreaterEqual(len({meta[3] for meta in candidates.values()
                                             if meta[3] in {"tech", "study", "sports", "food", "travel", "music"}}), 4)
        self.assertFalse(profile.long_term_labels(ui))
        profile.set_usage_decision(ui, False)
        self.assertEqual(profile.interest_details(ui), ())

    def test_foreground_refresh_is_throttled_and_bound_to_authorized_session(self):
        ui = self.ui
        profile.set_consent(ui, True)
        self.read_list()
        with patch("jimi_personalization.time.monotonic", return_value=10000):
            profile.refresh_app_permissions(ui)
            ui.page.run_task.reset_mock()
            for _ in range(3):
                profile.refresh_active_apps(ui)
            ui.page.run_task.assert_not_called()
        with patch("jimi_personalization.time.monotonic", return_value=14000):
            ui._personal_interest.installed_checked = 10000
            profile.refresh_active_apps(ui)
            profile.refresh_active_apps(ui)
            ui.page.run_task.assert_called_once_with(profile.read_installed_apps, ui, ui.session)
        ui.session = {"uid": "0042"}
        ui.page.run_task.reset_mock()
        with patch("jimi_personalization.time.monotonic", return_value=20000):
            profile.refresh_active_apps(ui)
        ui.page.run_task.assert_not_called()

    def prepare_device_portrait(self, usage, uid):
        """Deliver synthetic Android replies through the same readers used after a real grant."""
        ui = self.ui
        ui.phone = "account-" + uid
        ui.session = {"uid": uid}
        native = SimpleNamespace(
            installed_app_access_status=AsyncMock(return_value="not_required"),
            installed_app_preferences=AsyncMock(return_value={"game_genshin": .5, "app_weread": .5}),
            app_usage_status=AsyncMock(return_value="granted"),
            app_usage_preferences=AsyncMock(return_value=usage),
        )
        ui._app_icon_service = Mock(return_value=native)
        profile.set_consent(ui, True)
        profile.set_installed_decision(ui, True)
        self.assertTrue(asyncio.run(profile.read_installed_apps(ui, ui.session)))
        profile.set_usage_decision(ui, True)
        profile.refresh_app_permissions(ui)
        request, *args = ui.page.run_task.call_args.args
        self.assertIs(request, profile._read_app_usage)
        asyncio.run(request(*args))
        native.app_usage_preferences.assert_awaited_once_with(consent=True, since_ms=profile._choice(ui)["usage_since"])
        local = ui._personal_interest
        asyncio.run(profile._load(ui, local))
        self.assertTrue(any(call.args == (profile._analyze_portrait, ui, local)
                            for call in ui.page.run_task.call_args_list))
        return local

    def test_two_accounts_same_installed_apps_get_different_local_portraits_without_export(self):
        ui = self.ui
        with TemporaryDirectory() as directory:
            ui.store.root = Path(directory)
            ui.store.read_cache = Mock(return_value={})
            results = []
            for uid, topic, slot, title, when in (("615", "game_genshin", "evening", "原神", "晚间"),
                                                   ("726", "app_weread", "morning", "微信读书", "上午")):
                with self.subTest(uid=uid):
                    local = self.prepare_device_portrait({
                        topic: .9, f"slot:{slot}:{topic}": .8, "private.package": 1,
                        f"slot:{slot}:private.package": 1, f"slot:08:17:{topic}": .7,
                    }, uid)
                    self.assertIsNone(profile.local_portrait(ui))
                    asyncio.run(profile._analyze_portrait(ui, local))
                    result = profile.local_portrait(ui)
                    self.assertEqual(result.status, "ready")
                    self.assertIn(title, result.summary)
                    self.assertIn(when, result.summary)
                    self.assertEqual(result.themes[0][1], title)
                    observed = {(parent, name): score for parent, name, score in profile.interest_details(ui)}
                    ranked = profile.recommendation_interests(ui)
                    self.assertEqual(ranked[0][1], title)
                    self.assertGreater(ranked[0][2], observed[ranked[0][:2]])
                    self.assertTrue(all("private.package" not in r.slug for r in profile._portrait_evidence(ui, local)))
                    results.append(result)
                    self.assertEqual(profile.long_term_labels(ui), ())
                    self.assertFalse(local.journal.pending())
                    transport = Mock(return_value=(200, {"epoch": 1, "version": 0, "labels": []}))
                    local.journal.sync("unit-test", ui.phone, "fixture", request=transport)
                    self.assertTrue(transport.call_args_list)
                    self.assertTrue(all(len(call.args) == 3 for call in transport.call_args_list))
                    profile._save_projection(ui, local)
                    with closing(sqlite3.connect(local.journal.path)) as db:
                        journal_state = db.execute("SELECT value FROM portraits WHERE scope=?", (local.scope,)).fetchone()
                    self.assertIsNotNone(journal_state)
                    stored = repr((ui._queue_cache.call_args_list, ui.store.settings, journal_state))
                    for value in ("slot:", "private.package", topic, result.summary, "08:17"):
                        self.assertNotIn(value, stored)
            self.assertNotIn("微信读书", results[0].summary)
            self.assertNotIn("原神", results[1].summary)

    def test_running_inference_cannot_reinstate_revoked_reset_or_other_account_usage(self):
        import jimi_local_portrait as model

        async def exercise(local, interrupt):
            started, release = Event(), Event()
            original = model.analyze

            def delayed(root, evidence, *, current_period):
                if any(row.usage for row in evidence):
                    started.set()
                    self.assertTrue(release.wait(5), "test did not release inference")
                return original(root, evidence, current_period=current_period)

            with patch.object(model, "analyze", side_effect=delayed):
                task = asyncio.create_task(profile._analyze_portrait(self.ui, local))
                try:
                    self.assertTrue(await asyncio.to_thread(started.wait, 5))
                    interrupt()
                    self.assertIsNone(profile.local_portrait(self.ui))
                finally:
                    release.set()
                    await task
            current = profile.local_portrait(self.ui)
            self.assertTrue(current is None or current.status == "insufficient")
            self.assertTrue(local.portrait_result is None or local.portrait_result.status == "insufficient")

        ui = self.ui
        with TemporaryDirectory() as directory:
            ui.store.root = Path(directory)
            ui.store.read_cache = Mock(return_value={})
            for index, action in enumerate(("revoke", "reset", "switch")):
                with self.subTest(action=action):
                    local = self.prepare_device_portrait({"game_genshin": .9, "slot:evening:game_genshin": .9},
                                                         str(608 + index))
                    def interrupt():
                        if action == "revoke":
                            profile.set_usage_decision(ui, False)
                        elif action == "reset":
                            profile.clear_profile(ui)
                        else:
                            ui.phone, ui.session = "account-999", {"uid": "999"}
                            profile.set_consent(ui, True)
                    asyncio.run(exercise(local, interrupt))

    def test_another_device_reset_invalidates_inflight_usage_and_advances_next_native_read(self):
        ui = self.ui
        with TemporaryDirectory() as directory:
            ui.store.root = Path(directory)
            ui.store.read_cache = Mock(return_value={})
            local = self.prepare_device_portrait({"game_genshin": .9, "slot:evening:game_genshin": .8}, "819")
            before = profile._choice(ui)["usage_since"]
            floor = before + 7
            native = ui._app_icon_service()
            ui.api = SimpleNamespace(base_url="unit-test")
            ui._load_oxygen_token = AsyncMock(return_value="fixture")

            async def exercise():
                started, release = asyncio.Event(), asyncio.Event()
                async def previous_window(**_):
                    started.set()
                    await release.wait()
                    return {"game_genshin": .99, "slot:evening:game_genshin": .99}

                native.app_usage_preferences.side_effect = previous_window
                local.usage_read_at = None
                profile.refresh_app_permissions(ui)
                request, *args = ui.page.run_task.call_args.args
                read = asyncio.create_task(request(*args))
                try:
                    await asyncio.wait_for(started.wait(), 2)
                    snap = {"epoch": 2, "version": 0, "history_floor": floor, "labels": []}
                    sync = local.journal.sync
                    def isolated_sync(*args):
                        sync(*args, request=lambda *_: (200, snap))
                    with patch.object(local.journal, "sync", side_effect=isolated_sync), \
                         patch("jimi_personalization.asyncio.sleep", side_effect=asyncio.CancelledError):
                        with self.assertRaises(asyncio.CancelledError):
                            await profile._sync_loop(ui, local)
                finally:
                    release.set()
                    await read
                self.assertEqual(local.cleared_through, floor)
                self.assertGreaterEqual(profile._choice(ui)["usage_since"], floor)
                self.assertFalse(local.usage)
                self.assertIsNone(profile.local_portrait(ui))
                native.app_usage_preferences.side_effect = None
                native.app_usage_preferences.return_value = {}
                profile.refresh_app_permissions(ui)
                request, *args = ui.page.run_task.call_args.args
                await request(*args)
                self.assertGreaterEqual(native.app_usage_preferences.await_args.kwargs["since_ms"], floor)
                self.assertFalse(local.usage)
            asyncio.run(exercise())

    def test_system_revocation_discards_scores_and_skips_time_without_permission(self):
        ui = self.ui
        bridge = SimpleNamespace(app_usage_status=AsyncMock(return_value="granted"),
                                 app_usage_preferences=AsyncMock(return_value={"game_genshin": .6}))
        profile.set_consent(ui, True)
        self.read_list(bridge)
        with patch("jimi_personalization.time.time", return_value=100):
            profile.set_usage_decision(ui, True)
        def refresh():
            profile.refresh_app_permissions(ui)
            request, *args = ui.page.run_task.call_args.args
            self.assertIs(request, profile._read_app_usage)
            asyncio.run(request(*args))
        refresh()
        self.assertIn(("games", "原神", 3), profile.interest_details(ui))
        bridge.app_usage_status.return_value = "denied"
        refresh()
        self.assertEqual(profile.interest_details(ui), ())
        self.assertTrue(profile._choice(ui)["usage_interrupted"])
        bridge.app_usage_status.return_value = "granted"
        with patch("jimi_personalization.time.time", return_value=777):
            refresh()
        bridge.app_usage_preferences.assert_awaited_with(consent=True, since_ms=777000)
        self.assertNotIn("usage_interrupted", profile._choice(ui))

        # A query that finishes after losing the foreground must not replace this account's scores.
        async def hide_ui(**kwargs):
            ui._background_messages.visible = False
            return {"game_minecraft": 1}
        ui._background_messages = SimpleNamespace(visible=True)
        ui._personal_interest.usage_read_at = None
        bridge.app_usage_preferences.side_effect = hide_ui
        refresh()
        self.assertNotIn("game_minecraft", ui._personal_interest.usage)

    def test_older_usage_request_cannot_overwrite_a_newer_check(self):
        ui = self.ui
        profile.set_consent(ui, True)
        active = ui._personal_interest

        async def replaced(**kwargs):
            active.usage_checked = 9
            return {"music": .8, "recent": {"music": int(profile.time.time() * 1000)}}

        bridge = SimpleNamespace(app_usage_status=AsyncMock(return_value="granted"),
                                 app_usage_preferences=AsyncMock(side_effect=replaced))
        self.read_list(bridge)
        profile.set_usage_decision(ui, True)
        active.usage_checked, active.usage = 8, {"games": .4}
        asyncio.run(profile._read_app_usage(ui, active, 8))
        bridge.app_usage_preferences.assert_awaited_once()
        self.assertEqual(active.usage_checked, 9)
        self.assertEqual(active.usage, {"games": .4})
        self.assertEqual(active.reco_recent, {})
        self.assertIsNone(active.usage_read_at)

    def test_usage_recent_window_and_projection_exclude_raw_timestamps(self):
        ui = self.ui
        profile.set_consent(ui, True)
        active = ui._personal_interest
        bridge = SimpleNamespace(app_usage_status=AsyncMock(return_value="granted"),
                                 app_usage_preferences=AsyncMock(return_value={
                                     "music": .8, "recent": {"music": 10_000_000, "games": 8_200_000,
                                                             "video": 8_199_999, "other": 9_000_000,
                                                             "food_home": 10_000_001, "food_baking": True}}))
        self.read_list(bridge)
        with patch.object(profile.time, "time", return_value=8000):
            profile.set_usage_decision(ui, True)
        active.usage_checked = 8
        with patch.object(profile.time, "time", return_value=10000):
            asyncio.run(profile._read_app_usage(ui, active, 8))
        bridge.app_usage_preferences.assert_awaited_once_with(consent=True, since_ms=8_000_000)
        self.assertEqual(active.reco_recent, {"music": 10_000_000, "games": 8_200_000})
        self.assertEqual(active.usage, {"music": .8})
        profile._save_projection(ui, active)
        self.assertEqual(ui._queue_cache.call_args.args[1], {"entries": {}, "titles": {}, "city": [], "shown": {}})

    def test_usage_timeout_retries_on_foreground_and_empty_result_clears_scores(self):
        ui = self.ui
        profile.set_consent(ui, True)
        bridge = SimpleNamespace(app_usage_status=AsyncMock(return_value="granted"),
                                 app_usage_preferences=AsyncMock(return_value=None))
        self.read_list(bridge)
        profile.set_usage_decision(ui, True)
        active = ui._personal_interest
        active.usage_read_at = 900
        active.usage = {"app_weread": .8}
        active.app_refresh_due = active.questions.next_refresh = 9000
        with patch.object(profile.time, "monotonic", return_value=4600) as clock:
            profile._schedule_usage_read(ui, active)
            action, *args = ui.page.run_task.call_args.args
            asyncio.run(action(*args))
            self.assertEqual(active.usage, {"app_weread": .8})
            self.assertEqual(active.usage_read_at, 900)
            self.assertEqual(active.usage_retry_at, 4630)
            self.assertGreaterEqual(bridge.installed_app_access_status.await_count, 2)
            clock.return_value = 4615
            profile.refresh_app_permissions(ui)
            action, *args = ui.page.run_task.call_args.args
            asyncio.run(action(*args))
            bridge.app_usage_preferences.assert_awaited_once()
            clock.return_value = 4630
            bridge.app_usage_preferences.return_value = {}
            profile.refresh_active_apps(ui)
            action, *args = ui.page.run_task.call_args.args
            self.assertIs(action, profile._read_app_usage)
            asyncio.run(action(*args))
            self.assertEqual(active.usage, {})
            self.assertEqual(active.usage_read_at, 4630)
            self.assertIsNone(active.usage_retry_at)

    def test_device_with_daily_totals_but_no_events_waits_for_next_full_read(self):
        ui = self.ui
        profile.set_consent(ui, True)
        bridge = SimpleNamespace(app_usage_status=AsyncMock(return_value="granted"),
                                 app_usage_preferences=AsyncMock(return_value=None))
        self.read_list(bridge)
        profile.set_usage_decision(ui, True)
        active = ui._personal_interest
        active.usage, active.usage_read_at = {"music": .4}, 100
        with patch.object(profile.time, "monotonic", return_value=101):
            profile._schedule_usage_read(ui, active, force=True)
            action, *args = ui.page.run_task.call_args.args
            asyncio.run(action(*args))
        self.assertTrue(bridge.app_usage_preferences.await_args.kwargs["recent_only"])
        self.assertEqual(active.usage_retry_at, 3700)
        self.assertEqual(active.usage, {"music": .4})

    def test_usage_snapshot_expires_and_unknown_or_revoked_permissions_fail_closed(self):
        ui = self.ui
        profile.set_consent(ui, True)
        bridge = SimpleNamespace(app_usage_status=AsyncMock(return_value="granted"),
                                 app_usage_preferences=AsyncMock(side_effect=TimeoutError))
        self.read_list(bridge)
        profile.set_usage_decision(ui, True)
        active = ui._personal_interest
        for age, confirmation in ((7200, "granted"), (3700, "unavailable"), (3700, "denied")):
            with self.subTest(age=age, confirmation=confirmation):
                active.usage, active.usage_read_at = {"music": .4}, 100
                active.usage_retry_at = None
                bridge.app_usage_status.side_effect = ("granted", confirmation)
                with patch.object(profile.time, "monotonic", return_value=100 + age):
                    profile._schedule_usage_read(ui, active, force=True)
                    action, *args = ui.page.run_task.call_args.args
                    asyncio.run(action(*args))
                self.assertFalse(active.usage)
                self.assertIsNone(active.usage_read_at)
                self.assertEqual(active.usage_access, confirmation)
                self.assertEqual(active.usage_retry_at is None, confirmation == "denied")

    def test_return_to_app_refreshes_recent_game_inside_hour_without_changing_durable_scores(self):
        ui = self.ui
        bridge = SimpleNamespace(app_usage_status=AsyncMock(return_value="granted"),
                                 app_usage_preferences=AsyncMock(return_value={"app_qq_music": .6}))
        with patch.object(profile.time, "time", return_value=10_000):
            profile.set_consent(ui, True)
            self.read_list(bridge)
            profile.set_usage_decision(ui, True)
            def foreground():
                profile.refresh_app_permissions(ui)
                function, *args = ui.page.run_task.call_args.args
                asyncio.run(function(*args))
            foreground()
        active = ui._personal_interest
        self.assertEqual(active.usage, {"app_qq_music": .6})
        bridge.app_usage_preferences.return_value = {"recent": {"game_honor_of_kings": 10_120_000,
                                                              "private.package": 10_120_000}}
        with patch.object(profile.time, "time", return_value=10_150):
            foreground()
            bridge.app_usage_preferences.assert_awaited_with(consent=True, since_ms=10_000_000, recent_only=True)
            self.assertEqual(active.questions.recent_apps, ((10_120, "王者荣耀"),))
            self.assertEqual(active.usage, {"app_qq_music": .6})
            bridge.app_usage_status.return_value = "denied"
            foreground()
            self.assertFalse(active.questions.recent_apps)

    def test_concurrent_reads_share_one_bridge_call_and_old_grants_cannot_complete(self):
        ui = self.ui
        profile.set_consent(ui, True)
        profile.set_installed_decision(ui, True)
        old_session = ui.session

        async def exercise():
            started, release = asyncio.Event(), asyncio.Event()
            async def read(**_):
                started.set()
                await release.wait()
                return {"music": .5}
            bridge = SimpleNamespace(installed_app_access_status=AsyncMock(return_value="granted"),
                                     installed_app_preferences=AsyncMock(side_effect=read))
            ui._app_icon_service = Mock(return_value=bridge)
            first = asyncio.create_task(profile.read_installed_apps(ui, old_session))
            await started.wait()
            second = asyncio.create_task(profile.read_installed_apps(ui, old_session))
            await asyncio.sleep(0)
            profile.set_installed_decision(ui, False)
            profile.set_installed_decision(ui, True)
            release.set()
            self.assertEqual(await asyncio.gather(first, second), [False, False])
            bridge.installed_app_preferences.assert_awaited_once_with(consent=True)
            self.assertFalse(profile.installed_ready(ui))
            self.assertEqual(ui._personal_interest.installed, {})
            ui.session = {"uid": "99"}
            self.assertFalse(await profile.read_installed_apps(ui, old_session))
            self.assertIsNone(profile.installed_decision(ui))

        asyncio.run(exercise())

    def test_disabling_model_ignores_pending_scores_and_retains_rules(self):
        ui = self.ui
        profile.set_consent(ui, True)
        active = ui._personal_interest
        native = SimpleNamespace(installed_app_access_status=AsyncMock(return_value="granted"),
                                 installed_app_preferences=AsyncMock(return_value={"games": .8}))
        ui._app_icon_service = Mock(return_value=native)
        profile.set_installed_decision(ui, True)
        self.assertTrue(asyncio.run(profile.read_installed_apps(ui, ui.session)))
        ui.store.root = Path("unused")
        with patch("jimi_personalization_model.model_ready", return_value=True), \
                patch("jimi_personalization_model.score_texts", return_value={"无关": 42}) as score:
            self.assertTrue(profile.model_enabled(ui))
            profile.suggestions(ui, "search")
            (queued,) = [call.args[0] for call in ui.page.run_task.call_args_list
                         if call.args[0].__qualname__ == "_schedule_model.<locals>.run"]
            profile.set_model_enabled(ui, False)
            asyncio.run(queued())
            score.assert_not_called()
            self.assertEqual(active.model_scores, {})
            ui.page.run_task.reset_mock()
            self.assertEqual(profile.suggestions(ui, "search")[0], "多人联机游戏推荐")
            ui.page.run_task.assert_not_called()

    def test_ai_repeated_history_and_risk_are_local_and_not_attributed_to_assistant(self):
        directory = Path("D:/JIMI测试输出")
        directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="local-profile-", dir=directory) as temporary:
            journal = Journal(Path(temporary) / "journal.sqlite3", "fixture-scope")
            now = 1_800_000_000_000
            previous = now - 2 * 86_400_000
            turns = [{"role": "assistant", "content": "这篇新闻谈到我想自杀"},
                     {"role": "user", "content": "我想自杀"}]
            with patch("jimi_personalization_sync._now", return_value=now):
                own = journal.add_ai("a" * 16, previous, turns)
                self.assertEqual(len(own), 1)
                self.assertFalse(journal.observe_risk(own))
                self.assertEqual(journal.add_ai("a" * 16, previous, turns), [])
                self.assertFalse(journal.observe_risk([
                    {"type": "text", "msg": "引用新闻：我想自杀", "created_at": now}
                ]))
                self.assertTrue(journal.observe_risk(journal.add_ai("b" * 16, now, turns)))
                self.assertFalse(journal.pending())
                self.assertNotIn("我想自杀".encode(), journal.path.read_bytes())

    def test_offline_chat_changes_both_surfaces_and_replay_reset_and_revocation_are_respected(self):
        ui = self.ui
        with TemporaryDirectory() as directory:
            ui.store.root = Path(directory)
            ui.store.read_cache = Mock(return_value={})
            ui.session = {"uid": "42"}
            profile.set_consent(ui, True)
            active = ui._personal_interest
            active.loaded = True
            identity = ("42", "group", "50", ui.phone)
            # Old enough that immediate conversation cues have expired.
            stamp = int(profile.time.time() * 1000) - 3 * 86400000
            rows = [{"id": f"{n:032x}", "created_at": stamp, "sender": ui.phone,
                     "type": "text", "msg": "我的跑步练习"} for n in range(6)]
            def slates():
                return tuple(profile.suggestions(ui, area) for area in ("search", "assistant"))

            before = slates()
            unrelated = [{**rows[0], "sender": "another"}, {**rows[0], "reply_to": "a-quote"}]
            asyncio.run(profile._write_chat(ui, active, active.chat_revision, identity, unrelated))
            self.assertEqual(before, slates())
            for _ in range(2):
                asyncio.run(profile._write_chat(ui, active, active.chat_revision, identity, rows))
                self.assertEqual(active.conversation_hints["sports"], (12, stamp / 1000))
            search, assistant = slates()
            self.assertIn("新手跑步计划", search)
            self.assertIn("新手怎么开始练跑步？", assistant)
            self.assertNotIn("我的跑步练习".encode(), active.journal.path.read_bytes())
            self.assertFalse(active.shared)
            self.assertFalse(profile.long_term_labels(ui))
            ui._personal_interest = None
            restarted = profile._profile(ui)
            asyncio.run(profile._load(ui, restarted))
            self.assertEqual(slates(), (search, assistant))
            profile.set_source_consent(ui, "chat", False)
            self.assertEqual(slates(), before)
            profile.set_source_consent(ui, "chat", True)
            profile.clear_profile(ui)
            cleared = ui._personal_interest
            asyncio.run(profile._write_chat(ui, cleared, cleared.chat_revision, identity, rows))
            self.assertFalse(cleared.conversation_hints)
            self.assertEqual(slates(), before)

    def test_pending_conclusions_exclude_acknowledged_chats_foreign_ai_and_nonchat_events(self):
        from datetime import datetime

        ui = self.ui
        with TemporaryDirectory() as directory:
            ui.store.root = Path(directory)
            ui.session = {"uid": "42"}
            profile.set_consent(ui, True)
            active = ui._personal_interest
            journal = active.journal
            now = int(profile.time.time() * 1000) - 1000
            chat = ("a" * 64, now, "b" * 32, "sports")
            journal.add_chat([chat])
            journal.add_category("video", 8, now)
            row = {"id": "c" * 16, "created_at": datetime.fromtimestamp(now / 1000).isoformat(),
                   "messages": [{"role": "user", "content": "有什么音乐值得听？"},
                                {"role": "assistant", "content": "周末适合跑步"}]}
            for owner in (None, "77", "42"):
                asyncio.run(profile._write_ai(ui, active, active.chat_revision, {**row, "profile_owner": owner}, False))
                self.assertEqual("music" in journal.pending_conversation_scores(), owner == "42")
            self.assertEqual(set(journal.pending_conversation_scores()), {"sports", "music"})
            journal._change(lambda s: s.update(snapshot={"epoch": 0, "version": 1, "detail_version": 1,
                                                         "cursors": {chat[0]: list(chat[1:3])}}))
            self.assertEqual(set(journal.pending_conversation_scores()), {"music"})
            journal.stop_chat()
            self.assertFalse(journal.pending_conversation_scores())

    def test_offline_start_restores_previously_synced_labels_before_network_access(self):
        ui = self.ui
        with TemporaryDirectory() as directory:
            ui.store.root = Path(directory)
            ui.session = {"uid": "42"}
            profile.set_consent(ui, True)
            active = ui._personal_interest
            now = int(profile.time.time() * 1000)
            active.journal._change(lambda state: state.update(snapshot={
                "epoch": 0, "version": 1, "labels": [
                    {"label": "sports", "score": 12, "state": "active", "updated_at": now}]}))
            async def offline():
                self.assertIn("sports", active.shared_active)
                self.assertEqual(active.shared["sports"], (12, now / 1000))
                raise OSError("offline fixture")
            ui._load_oxygen_token = offline
            with patch("jimi_personalization.asyncio.sleep", side_effect=asyncio.CancelledError):
                with self.assertRaises(asyncio.CancelledError):
                    asyncio.run(profile._sync_loop(ui, active))


if __name__ == "__main__":
    unittest.main()
