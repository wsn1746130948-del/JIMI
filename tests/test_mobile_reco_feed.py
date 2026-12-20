"""Local feed contract: never confuse ranking or warm cards with user activity."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import flet as ft

import jimi_oxygen_feed as feed
from jimi_reco import Access, Engine, Policy
import test_ui_versions as fixtures


class OverlappingPresentationsTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_800_000_000_000
        self.grants = Access(enhanced=True, public=True, feedback=True)
        self.engine = Engine("scope", "test", access=self.grants, retain_presentations=True,
                             clock=lambda: self.now, seed=2)
        self.rows = [{"id": "4", "kind": "text", "text": "原神新手攻略"}]

    def test_same_content_and_prefetch_are_not_an_exposure(self):
        engine = self.engine
        first, later = [engine.recommend("feed", rows=self.rows) for _ in range(2)]
        key = first.items[0].key
        self.assertEqual(key, later.items[0].key)
        self.assertTrue(engine.current(first))
        self.assertEqual(engine.shown(first, key), 1)
        self.assertFalse(engine.react(later, key, "helpful"))
        self.assertTrue(engine.react(first, key, "helpful"))
        self.assertFalse(engine.react(first, key, "choose"))
        default = Engine("scope", "other")
        old = default.recommend("feed", rows=self.rows)
        default.recommend("feed", rows=self.rows)
        self.assertFalse(default.current(old))

    def test_bounded_separate_surfaces_and_expiration(self):
        engine = self.engine
        for surface, limit in (("feed", 64), ("search", 3), ("assistant", 3)):
            slates = [engine.recommend(surface, rows=self.rows) for _ in range(limit + 1)]
            self.assertFalse(engine.current(slates[0]))
            self.assertTrue(all(engine.current(slate) for slate in slates[1:]))
        self.now += Policy().feedback_ttl
        self.assertFalse(engine.current(slates[-1]))
        self.assertEqual(engine.shown(slates[-1]), 0)

    def test_all_previous_tickets_are_invalid_after_revocation_reset_or_close(self):
        engine = self.engine
        for invalidate in (lambda: engine.set_access(Access()), engine.reset, engine.close):
            engine.set_access(self.grants)
            slates = [engine.recommend("feed", rows=self.rows) for _ in range(3)]
            invalidate()
            self.assertFalse(any(engine.current(slate) for slate in slates))


class MobileRecommendationFeedTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.UIVersionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        ui = self.ui = fixture.make_ui(seeded=True)
        ui.store.settings["edition"] = "oxygen"
        ui.active_tab = "home"
        self.feed = feed._feed(ui)
        self.bridge = SimpleNamespace(
            rank_feed=AsyncMock(side_effect=lambda _, rows: SimpleNamespace(rows=rows[::-1])),
            current=Mock(return_value=True), post=Mock(), feed_shown=Mock(), feed_feedback=Mock(),
        )
        self.enterContext(patch.dict("sys.modules", {"jimi_reco_mobile": self.bridge}))
        self.rows = [{"kind": "text", "id": str(n), "text": "内容" + str(n)} for n in range(1, 5)]

    def test_pages_preserve_selected_card_and_anime_spacing_and_snapshot(self):
        home = self.feed
        home.items = self.rows[:2]
        home.index = 1
        anime = home._anime_cards([{"subject_id": i} for i in range(10, 20)])
        with patch.object(home, "_read_posts", AsyncMock(return_value=self.rows[2:])), \
                patch.object(home, "_recommended_anime", AsyncMock(return_value=anime)), \
                patch.object(self.ui, "_queue_cache") as save:
            asyncio.run(home.load())
        self.assertIs(home.items[home.index], self.rows[1])
        self.assertEqual([p["id"] for p in home.items[:8]],
                         ["1", "2", "4", "anime:10", "anime:9", "3", "anime:8", "anime:7"])
        self.assertEqual(self.bridge.rank_feed.await_count, 2)
        self.bridge.post.assert_not_called()
        self.bridge.feed_shown.assert_not_called()
        snapshot = save.call_args.args[1]
        self.assertEqual(snapshot["current"], "2")
        self.assertEqual(snapshot["rows"][2], {"id": "4", "kind": "text", "text": "内容4"})
        self.assertNotIn(id(home.items[1]), home._feed_tickets)
        home.items = home.items[-2:]
        home._prune_tickets()
        self.assertEqual(set(home._feed_tickets), {id(post) for post in home.items})

    def test_off_invalid_stale_or_failed_rank_cannot_drop_cards(self):
        for result in (None, SimpleNamespace(rows=self.rows[:-1]),
                       SimpleNamespace(rows=[dict(row) for row in self.rows]), OSError("disabled")):
            self.bridge.rank_feed.side_effect = [result]
            self.assertIs(asyncio.run(self.feed._rank_unread(self.rows)), self.rows)
        self.bridge.current.return_value = False
        self.bridge.rank_feed.side_effect = [SimpleNamespace(rows=self.rows[::-1])]
        self.assertIs(asyncio.run(self.feed._rank_unread(self.rows)), self.rows)
        self.assertEqual(self.feed._feed_tickets, {})

    def test_account_switch_during_ranking_drops_old_page(self):
        async def switched(ui, rows):
            ui._oxygen_feed = None
            return SimpleNamespace(rows=rows[::-1])

        self.bridge.rank_feed.side_effect = switched
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": self.rows})), \
                patch.object(self.ui, "_queue_cache") as save:
            asyncio.run(self.feed.load())
        self.assertEqual(self.feed.items, [])
        self.assertEqual(self.feed._feed_tickets, {})
        save.assert_not_called()

    def test_refresh_fallback_does_not_rank_already_read_anime_again(self):
        home = self.feed
        original = home._anime_cards([{"subject_id": sid} for sid in (10, 20)])
        home.items = list(original)
        more = home._anime_cards([{"subject_id": sid} for sid in (30, 40)])
        with patch.object(home, "_read_posts", AsyncMock(return_value=[])), \
                patch.object(home, "_recommended_anime", AsyncMock(return_value=[])), \
                patch.object(home, "_offline_anime", AsyncMock(return_value=more)):
            asyncio.run(home.load(refresh=True))
        self.bridge.rank_feed.assert_awaited_once_with(self.ui, more)
        self.assertEqual(home.items, [*original, *reversed(more)])

    def test_only_selected_foreground_card_is_shown_once_after_transition(self):
        home = self.feed
        home.panel = ft.Container()
        home.items = asyncio.run(home._rank_unread(self.rows))
        self.ui._navigation_transitioning = True
        home.paint()
        self.ui._navigation_transitioning = False
        self.ui.active_tab = "chat"
        home.paint()
        self.bridge.feed_shown.assert_not_called()
        self.ui.active_tab = "home"
        home.resume_inline()
        home.paint()
        ticket = home._feed_tickets[id(home.items[0])]
        self.bridge.feed_shown.assert_called_once_with(self.ui, ticket, home.items[0])
        self.bridge.post.assert_not_called()
        self.bridge.feed_feedback.assert_not_called()

    def test_like_unlike_and_failed_write_use_confirmed_state(self):
        home = self.feed
        row = asyncio.run(home._rank_unread(self.rows))[0]
        home.items = [row]
        ticket = home._feed_tickets[id(row)]
        answers = [{"post": {"liked": flag, "like_count": int(flag)}} for flag in (True, False)]
        with patch.object(home, "api", AsyncMock(side_effect=[*answers, OSError("offline")])), \
                patch.object(home, "failed") as failed:
            for _ in range(3):
                asyncio.run(home.react(row, "like", Mock()))
        self.assertEqual([args.args[2] for args in self.bridge.post.call_args_list], ["like", "unlike"])
        self.bridge.feed_feedback.assert_called_once_with(self.ui, ticket, row, "helpful")
        failed.assert_called_once()

    def test_local_anime_share_is_positive_only_after_confirmed_delivery(self):
        anime = self.feed._anime_cards([{"subject_id": 40, "title": "隔离样本"}])
        row, = asyncio.run(self.feed._rank_unread(anime))
        recipient = {"type": "friend", "id": "test", "name": "好友"}
        with patch.object(self.ui, "_send_outgoing_share", AsyncMock(side_effect=[False, True])):
            asyncio.run(self.feed.send_share(row, recipient))
            self.bridge.post.assert_not_called()
            asyncio.run(self.feed.send_share(row, recipient))
        self.bridge.post.assert_called_once_with(self.ui, row, "share")

    def test_dwell_cancelled_by_swipe_and_native_watch_has_to_match_player(self):
        home = self.feed
        home.panel = ft.Container()
        home.items = self.rows
        first = self.rows[0]
        home._dwell_post = first
        with patch("jimi_personalization.consent", return_value=True), \
                patch("jimi_personalization.record_text"), patch("jimi_personalization.record"), \
                patch("asyncio.sleep", new=AsyncMock()):
            home.index = 1
            asyncio.run(home._finish_dwell(first))
            self.bridge.post.assert_not_called()
            home.index = 0
            home._dwell_post = first
            asyncio.run(home._finish_dwell(first))
            self.bridge.post.assert_called_once_with(self.ui, first, "dwell", foreground=True, active_ms=1800)
            self.bridge.post.reset_mock()
            first["kind"] = "video"
            self.assertIsNone(home._dwell_candidate())
            home.inline_id = first["id"]
            player = object()
            home.video_slots[home.inline_id] = (SimpleNamespace(content=player),)
            with patch.object(home, "_video_candidate", return_value=home.inline_id):
                home._inline_watched(home.inline_id, SimpleNamespace(control=object()))
                self.bridge.post.assert_not_called()
                home._inline_watched(home.inline_id, SimpleNamespace(control=player))
            self.bridge.post.assert_called_once_with(self.ui, first, "watch", foreground=True,
                                                    user_initiated=True, native_watched=True)
