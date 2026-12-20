"""Exercise the real mobile hooks with a synthetic local store, no HTTP or Flet session."""
import asyncio
import json
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import jimi_personalization as profile
import jimi_reco_mobile as mobile


class MobileRankerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache, self.tasks = {}, []
        self.now = time.time_ns() // 1_000_000
        self.stamp = datetime.fromtimestamp((self.now - 2000) / 1000).astimezone().isoformat()
        self.choice = {"enabled": True, "chat": True, "weather": True, "detail_sync": True}
        store = SimpleNamespace(
            settings={profile._SETTING: {"scope:11": self.choice}}, save_settings=Mock(),
            root=Path(directory.name), history=[], _history_scope="scope",
            read_cache=lambda scope, name, **kw: self.cache.get(name, {}))
        self.ui = SimpleNamespace(
            mobile_recommendations=True, oxygen_active=True, session={"uid": "11"},
            phone="fixture", _cache_scope=lambda: "scope", store=store, feature_enabled=lambda flag: True,
            page=SimpleNamespace(run_task=self.run_task), show_snack=Mock(),
            _queue_cache=lambda name, obj: self.cache.update({name: json.loads(json.dumps(obj))}))

    def run_task(self, function, *args):
        task = asyncio.create_task(function(*args))
        self.tasks.append(task)
        return task

    async def drain(self):
        async with asyncio.timeout(15):
            while self.tasks:
                tasks, self.tasks = self.tasks, []
                await asyncio.gather(*tasks)

    async def start(self):
        self.local = profile._profile(self.ui)
        await self.drain()
        self.worker = self.local.recommender
        self.assertIsNotNone(self.worker)
        self.assertEqual(self.worker.errors, 0)
        self.assertTrue(self.worker.ready)
        self.assertEqual(set(self.worker.slates), {"search", "assistant"})
        return self.worker.engine

    async def test_actual_ui_show_choice_and_new_visit(self):
        engine = await self.start()
        first = self.worker.slates["assistant"]
        self.assertFalse(engine._ranker.shown)
        profile.begin_suggestion_visit(self.ui, "assistant")
        questions = profile.suggestions(self.ui, "assistant")
        self.assertEqual(questions, first.texts)
        profile.remember_suggestions(self.ui, "assistant", questions)
        await self.drain()
        self.assertIs(self.worker.slates["assistant"], first)
        self.assertEqual(len(engine._ranker.shown), 3)
        profile.begin_suggestion_visit(self.ui, "assistant")
        await self.drain()
        self.assertNotEqual(questions, profile.suggestions(self.ui, "assistant"))
        mobile.selected(self.ui, "assistant", questions[0])
        mobile.search(self.ui, questions[0], "b" * 16, self.stamp, suggested=True)
        await self.drain()
        self.assertTrue(engine._ranker.model.weights)
        self.assertFalse(engine._profile.evidence)
        self.assertNotIn(questions[0], json.dumps(self.cache, ensure_ascii=False))
        self.assertEqual(self.worker.errors, 0)

    async def test_visible_assistant_batch_keeps_order_and_repaint_is_free(self):
        engine = await self.start()
        slate = self.worker.slates["assistant"]
        keys = tuple(item.key for item in slate.items)
        self.assertEqual(len(keys), 3)
        with patch.object(engine, "shown", wraps=engine.shown) as shown:
            self.worker.visible("assistant", slate.texts)
            self.worker.visible("assistant", slate.texts)
            await self.drain()
            shown.assert_called_once_with(slate, keys)
        self.assertEqual(tuple(engine._ranker.shown), tuple(("assistant", key) for key in keys))

    async def test_partial_exposure_does_not_count_prefetch_or_duplicate_an_earlier_row(self):
        engine = await self.start()
        slate = self.worker.slates["assistant"]
        keys = tuple(item.key for item in slate.items)
        self.worker.visible("assistant", (slate.texts[-1],))
        await self.drain()
        self.assertEqual(tuple(engine._ranker.shown), (("assistant", keys[-1]),))
        with patch.object(engine, "shown", wraps=engine.shown) as shown:
            self.worker.visible("assistant", slate.texts)
            await self.drain()
            shown.assert_called_once_with(slate, keys[:-1])
        self.assertEqual(len(engine._ranker.shown), len(keys))
        mobile.selected(self.ui, "assistant", slate.texts[0])
        await self.drain()
        self.assertTrue(engine._ranker.model.weights)

    async def test_detach_in_first_view_cannot_publish_second_view(self):
        await self.start()
        self.worker.want.update(("assistant", "search"))
        with patch.object(profile, "_refresh_suggestion_views", side_effect=lambda ui, _: mobile.detach(ui)) as refresh:
            self.worker._start()
            await self.drain()
        refresh.assert_called_once_with(self.ui, "assistant")
        self.assertFalse(self.worker.slates)
        self.assertFalse(self.worker.interests)

    async def test_batch_reuses_one_view_without_changing_rank_or_anime_exclusion(self):
        from jimi_reco import Engine

        for anime in (False, True):
            def example():
                model = Engine("scope", "11", clock=lambda: self.now, seed="test",
                               access=mobile.Access(basic=True, enhanced=True, public=True,
                                                    search=True, feedback=True, semantic=True))
                model.port().post(dict(kind="anime", subject_id=10380, title="命运石之门"),
                                  "favorite", at=self.now - 1)
                model.port().search("烘焙面包", at=self.now, event_id="query")
                return model

            reference, batched = example(), example()
            for _ in range(2):
                expected = {area: reference.recommend(area, excluded_categories=() if anime else ("anime",))
                            for area in ("assistant", "search")}
                with patch.object(batched._profile, "view", wraps=batched._profile.view) as build_view:
                    actual, interests = batched.prompt_batch(tuple(expected), anime=anime)
                    self.assertEqual(build_view.call_count, 1)
                self.assertEqual(actual, expected)
                self.assertEqual(interests, reference.recommendation_interests())
                for area in actual:
                    reference.shown(expected[area])
                    batched.shown(actual[area])

    async def test_prefetched_feed_exposure_keeps_feedback_without_checkpoint_per_swipe(self):
        await self.start()
        rows = tuple(dict(kind="text", id=str(i), text="旅行摄影") for i in range(10))
        ticket = await mobile.rank_feed(self.ui, rows)
        await self.drain()
        self.ui._queue_cache = Mock()
        for row in ticket.rows:
            mobile.feed_shown(self.ui, ticket, row)
            await self.drain()
        self.ui._queue_cache.assert_not_called()
        mobile.feed_feedback(self.ui, ticket, ticket.rows[-1], "helpful")
        await self.drain()
        self.ui._queue_cache.assert_called_once()
        self.assertTrue(self.worker.engine._ranker.model.weights)
        self.assertEqual(self.worker.errors, 0)

    async def test_archive_only_own_chat_and_first_ai_turn_metadata(self):
        self.ui.store.history = [
            dict(type="search", id="1" * 16, query="王者荣耀打野", profile_owner="11", created_at=self.stamp),
            dict(type="search", id="2" * 16, query="足球", profile_owner="12", created_at=self.stamp),
            dict(type="search", id="3" * 16, query="烘焙", profile_owner="11", created_at=self.stamp,
                 profile_suggested_first=True)]
        engine = await self.start()
        self.assertIn(("search", "games"), engine._profile.evidence)
        self.assertNotIn(("search", "sports"), engine._profile.evidence)
        self.assertNotIn(("search", "food"), engine._profile.evidence)
        row = dict(type="text", sender="fixture", msg="想学旅行摄影，私密测试文本", id="b" * 32,
                   created_at=self.now)
        profile.record_chat(self.ui, {"type": "group", "id": "100"}, [
            row, dict(row, id="d" * 32, sender="someone", msg="足球"),
            dict(row, id="e" * 32, msg="烘焙", encrypted=True)])
        saved = dict(type="ai", id="c" * 16, messages=[{"role": "user", "content": "古典音乐交响乐"},
                                                    {"role": "assistant", "content": "足球"}])
        self.ui.store.history.insert(0, dict(saved, profile_owner="11", created_at=self.stamp))
        profile.record_ai(self.ui, saved)
        await self.drain()
        self.assertIn(("chat", "music"), engine._profile.evidence)
        self.assertIn(("chat", "travel"), engine._profile.evidence)
        self.assertNotIn(("chat", "sports"), engine._profile.evidence)
        self.assertNotIn(("chat", "food"), engine._profile.evidence)
        self.assertNotIn("私密测试文本", json.dumps(self.cache, ensure_ascii=False))
        profile.set_source_consent(self.ui, "chat", False)
        await self.drain()
        self.assertFalse(any(k[0] == "chat" for k in engine._profile.evidence))
        self.assertEqual(self.worker.errors, 0)

    async def test_grant_revoke_regrant_and_cold_start(self):
        self.choice.update(installed_apps=True, usage_since=self.now - 60_000)
        bridge = SimpleNamespace(installed_app_access_status=AsyncMock(return_value="not_required"),
                                 installed_app_preferences=AsyncMock(return_value={"games": .6, "music": .9}),
                                 app_usage_status=AsyncMock(return_value="granted"),
                                 app_usage_preferences=AsyncMock(return_value={
                                     "music": .9, "slot:evening:music": .8, "recent": {"music": self.now}}))
        self.ui._app_icon_service = lambda: bridge
        engine = await self.start()
        await profile.read_installed_apps(self.ui, self.ui.session)
        await self.drain()
        self.assertEqual(engine._profile.apps.recent, {"music": self.now})
        self.assertEqual(engine._profile.apps.usage["slot:evening:music"], .8)
        first = self.worker.slates["assistant"]
        self.worker.visible("assistant", first.texts)
        mobile.selected(self.ui, "assistant", first.texts[0])
        await self.drain()
        self.assertTrue(engine._ranker.model.weights)
        mobile.detach(self.ui)
        self.ui._personal_interest = None
        engine = await self.start()
        self.assertTrue(engine._ranker.shown)
        self.assertTrue(engine._ranker.model.weights)
        self.assertFalse(engine._profile.apps.installed)
        await profile.read_installed_apps(self.ui, self.ui.session)
        await self.drain()
        self.assertTrue(engine._profile.apps.usage)
        profile.set_usage_decision(self.ui, False)
        await self.drain()
        self.assertFalse(engine._profile.apps.usage)
        self.assertTrue(engine._profile.apps.installed)
        profile.set_usage_decision(self.ui, True)
        await asyncio.sleep(.005)
        profile._schedule_usage_read(self.ui, self.local, force=True)
        await self.drain()
        self.assertTrue(engine._profile.apps.usage)
        self.assertFalse(engine._profile.apps.recent)
        self.assertEqual(self.worker.errors, 0)

    async def test_clear_and_logout_are_hard_barriers(self):
        self.ui.store.history = [dict(type="search", id="1" * 16, query="王者荣耀打野",
                                      profile_owner="11", created_at=self.stamp)]
        engine = await self.start()
        self.assertTrue(engine.profile())
        old = self.worker
        profile.clear_profile(self.ui)
        await self.drain()
        self.assertFalse(old.alive())
        worker = self.ui._personal_interest.recommender
        self.assertFalse(worker.engine.profile())
        mobile.search(self.ui, "王者荣耀", "2" * 16, self.stamp)
        await self.drain()
        self.assertFalse(worker.engine.profile())
        mobile.search(self.ui, "古典音乐", "a" * 16, mobile._now())
        await self.drain()
        self.assertTrue(worker.engine.profile())
        mobile.detach(self.ui)
        self.ui._personal_interest = None
        self.ui.session = {"uid": "22"}
        self.ui.store.settings[profile._SETTING]["scope:22"] = {"enabled": True}
        self.assertFalse((await self.start()).profile())
        self.assertNotEqual(old.token, self.worker.token)

    async def test_feed_feature_weather_consent_and_reset_from_sync(self):
        engine = await self.start()
        rows = (dict(kind="anime", subject_id=10380, title="命运石之门"),
                dict(kind="video", id="a", text="足球比赛"))
        ticket = await mobile.rank_feed(self.ui, rows)
        self.assertTrue(mobile.current(self.ui, ticket))
        self.assertFalse(engine.profile())
        mobile.feed_shown(self.ui, ticket, rows[0])
        mobile.feed_feedback(self.ui, ticket, rows[0], "helpful")
        mobile.post(self.ui, rows[0], "favorite")
        profile.record_text(self.ui, "feature", "烘焙食谱")
        profile.record_weather(self.ui, "杭州")
        await self.drain()
        self.assertTrue(engine._profile.marks)
        self.assertIn(("tools", "food"), engine._profile.evidence)
        self.assertTrue(engine._profile.city.at)
        self.local.journal._change(lambda state: state.update(snapshot={
            "epoch": 1, "version": 3, "history_floor": mobile._now(), "labels": []}))
        await profile._restore_cached_ranking(self.ui, self.local)
        await self.drain()
        self.assertFalse(mobile.current(self.ui, ticket))
        self.assertFalse(self.worker.engine.profile())
        self.assertEqual(self.worker.errors, 0)
        profile.set_consent(self.ui, False)
        await self.drain()
        self.assertIsNone(mobile._active(self.ui))
        self.assertFalse(self.cache["recommendations_v1:11"])
