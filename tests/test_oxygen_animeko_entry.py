"""Offline coverage of the optional original Animeko Activity entry."""

import asyncio
import inspect
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import flet as ft

from jimi_oxygen_anime import AnimePage, favorite_payload, open_library, show_library
from jimi_oxygen_feed import _feed
import test_ui_versions as fixtures


class OxygenAnimekoEntryTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.UIVersionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.ui = fixture.make_ui(seeded=True)
        self.ui.store.settings["edition"] = "oxygen"
        self.ui.active_tab = "home"
        self.feed = _feed(self.ui)

    def test_library_launches_without_feed_items_or_server_call(self):
        service = SimpleNamespace(full_animeko_supported=AsyncMock(return_value=True),
                                  open_full_animeko=AsyncMock(return_value=True))
        with patch.object(self.ui, "_motion_service", return_value=service), \
             patch.object(self.feed, "api", AsyncMock()) as api:
            asyncio.run(open_library(self.feed))
        service.open_full_animeko.assert_awaited_once_with()
        api.assert_not_awaited()

    def test_catalogue_hit_keeps_jimi_details_and_opens_native_title_on_play(self):
        page = AnimePage(self.feed, {"kind": "anime", "subject_id": 321, "title": "搜索作品"}, catalog=True)
        page.open()
        service = SimpleNamespace(full_animeko_supported=AsyncMock(return_value=True),
                                  open_full_animeko=AsyncMock(return_value=True))
        with patch.object(self.ui, "_motion_service", return_value=service), \
             patch.object(self.feed, "api", AsyncMock()) as api:
            asyncio.run(page.load())
            service.open_full_animeko.assert_not_awaited()
            play = next(c for c in page.listing.controls if getattr(c, "on_click", None))
            asyncio.run(play.on_click(None))
            service.open_full_animeko.assert_awaited_once_with(321)
            api.assert_not_awaited()
        self.assertIs(self.ui._secondary_stack[-1], page.origin)
        self.assertFalse(any(getattr(c, "url", None) for c in page.listing.controls))

    def test_failed_title_start_keeps_jimi_play_button_for_retry(self):
        page = AnimePage(self.feed, {"id": "7", "kind": "anime", "subject_id": 321, "title": "番剧"})
        page.open()
        service = SimpleNamespace(full_animeko_supported=AsyncMock(return_value=True),
                                  open_full_animeko=AsyncMock(side_effect=[False, True]))
        with patch.object(self.ui, "_motion_service", return_value=service), \
                patch.object(self.feed, "api", AsyncMock()) as api:
            asyncio.run(page.load())
            service.open_full_animeko.assert_not_awaited()
            self.assertFalse(asyncio.run(page.open_full()))
            self.assertEqual(service.open_full_animeko.await_count, 1)
            self.assertTrue(asyncio.run(page.open_full()))
            api.assert_not_awaited()

    def test_catalog_without_native_player_keeps_compatible_episode_picker(self):
        page = AnimePage(self.feed, {"kind": "anime", "subject_id": 321, "title": "番剧"}, catalog=True)
        page.open()
        service = SimpleNamespace(full_animeko_supported=AsyncMock(return_value=False),
                                  open_full_animeko=AsyncMock(return_value=False))
        with patch.object(self.ui, "_motion_service", return_value=service), \
                patch("jimi_animeko.episodes", return_value=([{"id": 25, "sort": 1}], None)) as episodes, \
                patch.object(self.feed, "api", AsyncMock()) as api:
            asyncio.run(page.load())
            episodes.assert_called_once_with(321, 0)
            api.assert_not_awaited()
        self.assertIn(25, page.episodes)
        self.assertFalse(any(getattr(c, "url", None) for c in page.listing.controls))

    def test_known_feed_subject_opens_without_fetching_details(self):
        page = AnimePage(self.feed, {"id": "7", "kind": "anime", "subject_id": 321, "title": "推荐作品"})
        page.open()
        service = SimpleNamespace(full_animeko_supported=AsyncMock(return_value=True),
                                  open_full_animeko=AsyncMock(return_value=True))
        with patch.object(self.ui, "_motion_service", return_value=service), \
             patch.object(self.feed, "api", AsyncMock(side_effect=OSError("offline"))) as api:
            asyncio.run(page.load())
            api.assert_not_awaited()
            service.open_full_animeko.assert_not_awaited()
            self.assertTrue(asyncio.run(page.open_full()))
            service.open_full_animeko.assert_awaited_once_with(321)
            self.assertIs(self.ui._secondary_stack[-1], page.origin)
            extra = next(item for item in page.listing.controls
                         if getattr(item, "content", None) == "查看补充线路")
            asyncio.run(extra.on_click(None))
            api.assert_awaited_once_with("posts/7", query={"phone": self.ui.phone})
            self.assertTrue(any("仍可选择其他播放线路" in getattr(item, "value", "")
                                for item in page.listing.controls))

    def test_integrated_anime_page_keeps_curated_direct_playback_selectable(self):
        stream = "https://media.w3.org/2010/05/bunny/movie.mp4"
        post = {"id": "7", "kind": "anime", "subject_id": 49696, "title": "大雄兔",
                "anime_sources": [{"episode_id": 25, "name": "公开正片", "url": stream},
                                  {"episode_id": 25, "name": "不可信", "url": "https://127.0.0.1/a.mp4"}]}
        page = AnimePage(self.feed, post)
        page.open()
        service = SimpleNamespace(full_animeko_supported=AsyncMock(return_value=True),
                                  open_full_animeko=AsyncMock(return_value=True),
                                  motion_capabilities=AsyncMock(return_value={"anime_player": True}),
                                  open_anime_player=AsyncMock(return_value=True))
        with patch.object(self.ui, "_motion_service", return_value=service), \
             patch.object(self.feed, "api", AsyncMock(return_value={"post": post})):
            asyncio.run(page.load(supplemental=True))
            service.open_full_animeko.assert_not_awaited()
            self.assertFalse(any(getattr(item, "content", None) == "不可信" for item in page.listing.controls))
            direct = next(item for item in page.listing.controls if getattr(item, "content", None) == "公开正片")
            # Flet ignores the return value of sync click handlers, even if it is a coroutine.
            self.assertTrue(inspect.iscoroutinefunction(direct.on_click))
            asyncio.run(direct.on_click(None))
            service.open_anime_player.assert_awaited_once_with(stream, "大雄兔 · 公开正片", "")

    def test_library_opens_jimi_anime_search_without_native_or_server_calls(self):
        with patch.object(self.feed, "search") as search, \
                patch.object(self.feed, "api", AsyncMock()) as api:
            show_library(self.feed)
        search.assert_called_once_with(anime_only=True)
        api.assert_not_awaited()

    def test_favorite_payload_contains_only_public_title_information(self):
        cover = "https://lain.bgm.tv/pic/cover/l/ab/12/321.jpg"
        snapshot = favorite_payload({"subject_id": 321, "title": "名" * 201, "text": "介" * 701,
            "cover_url": cover, "id": "post-7", "session": "private", "anime_sources": ["url"]})
        self.assertEqual(set(snapshot), {"subject_id", "title", "text", "cover_url"})
        self.assertEqual((len(snapshot["title"]), len(snapshot["text"])), (200, 700))
        self.assertEqual(snapshot["cover_url"], cover)
        self.assertEqual(favorite_payload({"subject_id": True}), {})
        self.assertEqual(favorite_payload({"subject_id": 0}), {})
        self.assertEqual(favorite_payload({"subject_id": 1 << 32}), {})
        self.assertEqual(favorite_payload({"subject_id": "321"}), {})
        self.assertEqual(favorite_payload(None), {})
        self.assertEqual(favorite_payload({"subject_id": 321, "cover_url": "https://attacker.invalid/c.jpg"}),
                         {"subject_id": 321, "title": "番剧", "text": "", "cover_url": ""})

    def test_title_has_jimi_favorite_action_before_opening_player(self):
        post = {"subject_id": 321, "title": "番剧", "kind": "anime"}
        page = AnimePage(self.feed, post, catalog=True)
        with patch.object(self.ui, "favorite_button", wraps=self.ui.favorite_button) as button:
            page.open()
        button.assert_called_once_with("anime", favorite_payload(post))
        favorite = next(c for c in fixtures.walk(self.ui._secondary_stack[-1]["body"])
                        if isinstance(c, ft.IconButton) and c.tooltip == "收藏")
        favorite.on_click(None)
        self.assertTrue(self.ui.is_favorite("anime", favorite_payload(post)))

    def test_remote_favorite_switch_hides_title_favorite_action(self):
        post = {"subject_id": 321, "title": "番剧", "kind": "anime"}
        original = self.ui.feature_enabled
        with patch.object(self.ui, "feature_enabled", side_effect=lambda flag:
                False if flag == "oxygen_favorites" else original(flag)), \
                patch.object(self.ui, "favorite_button", wraps=self.ui.favorite_button) as button:
            AnimePage(self.feed, post, catalog=True).open()
        button.assert_not_called()
