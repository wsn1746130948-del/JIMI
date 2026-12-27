"""Exercise the Android feed controls and their public HTTP contract with local fixtures."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock, Thread
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, DEFAULT, patch

import flet as ft
from flask import Flask
from werkzeug.serving import make_server

import jimi_oxygen_feed as feed
from jimi_oxygen_search import _post_context
from jimi_oxygen_server import OxygenFeed
import test_ui_versions as fixtures


class FeedControls(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.UIVersionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        catalog_patch = patch("jimi_animeko.browse_recommended_anime", return_value=([], None))
        self.catalog = catalog_patch.start()
        self.addCleanup(catalog_patch.stop)
        seed_patch = patch.object(feed, "_bundled_anime", wraps=feed._bundled_anime, return_value={})
        self.seed = seed_patch.start()
        self.addCleanup(seed_patch.stop)
        self.ui = fixture.make_ui(seeded=True)
        self.ui.store.settings["edition"] = "oxygen"
        self.ui.active_tab = "home"
        self.ui.session["oxygen_token"] = "fixture-token"
        self.ui._plus_quota_state = lambda: {"is_plus": True}
        self.item = {"id":"5", "kind":"image", "text":"周末", "media_url":"/api/oxygen/media/5",
                     "liked":False, "like_count":0, "favorited":False, "favorite_count":0}
        self.feed = feed._feed(self.ui)

    def test_search_and_favorite_signals_rank_new_feed_pages_without_sending_profile(self):
        import jimi_personalization as profile
        from jimi_animeko import _catalog_item
        from jimi_oxygen_anime import favorite_payload

        ui = self.ui
        raw = {"id": 900000, "type": 2, "name_cn": "测试星际番",
               "tags": [{"name": "科幻"}, {"name": "私人自定义标签"}]}
        anime = favorite_payload(_catalog_item(raw))
        self.assertEqual(anime["genres"], ["anime_scifi"])
        rows = [{"id": "1", "kind": "image", "text": "周末照片"},
                {"id": "2", "kind": "text", "text": "原神新手攻略"},
                {"id": "3", "kind": "anime", **anime},
                {"id": "4", "kind": "text", "text": "冰淇淋"},
                {"id": "5", "kind": "text", "text": "原神游戏"}]
        self.assertEqual(feed._interest_order(ui, rows), rows)
        profile.set_consent(ui, True)
        ui._personal_interest.loaded = True
        profile.record_text(ui, "search", "原神")
        profile.record_anime(ui, anime, "favorite")
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": rows})) as endpoint:
            result = asyncio.run(self.feed._read_posts(True))
        self.assertEqual([row["id"] for row in result], ["3", "2", "1", "4", "5"])
        self.assertEqual(set(endpoint.await_args.kwargs["query"]), {"phone", "limit", "ranked", "anime_mode"})

    def test_local_app_names_and_purposes_rank_public_posts_without_leaving_device(self):
        rows = [{"id": "1", "kind": "text", "text": "周末散步"},
                {"id": "2", "kind": "text", "text": "我用阅读器整理的周末书单"},
                {"id": "3", "kind": "text", "title": "微信读书：新书上架"},
                {"id": "4", "kind": "text", "text": "分享一段卡点剪辑"},
                {"id": "5", "kind": "text", "text": "微信读书精选"}]
        with patch("jimi_personalization.recommendation_interests", return_value=(("study", "微信读书", 8),)), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": rows})) as endpoint:
            result = asyncio.run(self.feed._read_posts(True))
        self.assertEqual([row["id"] for row in result], ["3", "2", "1", "4", "5"])
        self.assertEqual(set(endpoint.await_args.kwargs["query"]), {"phone", "limit", "ranked", "anime_mode"})
        with patch("jimi_personalization.recommendation_interests", return_value=(("video", "视频剪辑", 5),)):
            self.assertEqual(feed._interest_order(self.ui, rows)[0]["id"], "4")

    def test_app_matching_is_case_insensitive_and_does_not_match_unrelated_product_names(self):
        rows = [{"kind": "text", "text": title} for title in (
            "步道随记", "CapCutters 工具介绍", "在 capCUT 里编辑素材", "分享一个剪辑转场")]
        with patch("jimi_personalization.recommendation_interests", return_value=(("video", "CapCut", 7),)):
            self.assertEqual(feed._interest_order(self.ui, rows), [rows[i] for i in (2, 3, 0, 1)])

    def test_empty_server_pages_keep_loading_local_anime_with_a_bounded_feed(self):
        def page(source, offset):
            first = (10000 if source == "recent" else 20000) + offset
            return ([{"subject_id": first + i, "title": f"番剧 {first + i}"} for i in range(20)], offset + 20)

        self.catalog.side_effect = page
        self.feed.build()
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": []})) as server:
            asyncio.run(self.feed.load())
            pager = self.feed.panel.content
            self.assertEqual(len(self.feed.items), 12)
            first_ids = {row["subject_id"] for row in self.feed.items}
            self.assertTrue(any(sid < 20000 for sid in first_ids))
            self.assertTrue(any(sid >= 20000 for sid in first_ids))
            for _ in range(8):
                pager.selected_index = len(self.feed.items) - 4
                active_id = self.feed.items[pager.selected_index]["id"]
                asyncio.run(self.feed.changed(SimpleNamespace(control=pager)))
                self.assertEqual(self.feed.items[self.feed.index]["id"], active_id)
                self.assertIs(self.feed.panel.content, pager)
                self.assertLessEqual(len(self.feed.items), 60)
            self.assertTrue(all(row["kind"] == "anime" and feed._local_anime(row) for row in self.feed.items))
            self.assertEqual(len({r["subject_id"] for r in self.feed.items}), len(self.feed.items))
            self.assertTrue(any(call.args[1] > 0 for call in self.catalog.call_args_list))
        server.assert_awaited_once()
        self.assertEqual(server.await_args.kwargs["query"]["anime_mode"], "local")

    def test_sparse_feed_skips_duplicate_anime_and_preserves_real_posts(self):
        curated = {"id": "10", "kind": "anime", "title": "推荐", "subject_id": 90}
        self.catalog.side_effect = lambda source, offset: (
            [{"subject_id": 90, "title": "重复"}, {"subject_id": 91, "title": "补位"}], None)
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": [curated, self.item]})):
            asyncio.run(self.feed.load())
        self.assertEqual([item["id"] for item in self.feed.items[:2]], ["10", "5"])
        self.assertEqual([item.get("subject_id") for item in self.feed.items], [90, None, 91])

    def test_local_anime_works_when_server_posts_fail_and_can_be_saved_and_shared(self):
        self.catalog.return_value = ([{"subject_id": 84171, "title": "排球少年"}], None)
        with patch.object(self.feed, "api", AsyncMock(side_effect=ConnectionError("offline"))) as server:
            asyncio.run(self.feed.load())
            local, = self.feed.items
            card = self.feed.card(local, inline=True)
            star = next(c for c in fixtures.walk(card) if isinstance(c, ft.IconButton) and c.tooltip == "收藏")
            star.on_click(None)
            self.assertTrue(self.ui.is_favorite("anime", local))
            target = {"id": "friend", "type": "friend", "name": "好友"}
            with patch.object(self.ui, "_send_outgoing_share", AsyncMock(return_value=True)) as send:
                asyncio.run(self.feed.send_share(local, target))
                outgoing = send.await_args.args[0]
                self.assertEqual(outgoing["share_data"]["kind"], "anime_subject")
                self.assertEqual(outgoing["share_data"]["subject_id"], 84171)
            asyncio.run(self.feed.react(local, "like", lambda _: None))
            self.feed.subject(local)
            scheduled, args, _ = self.ui.page.scheduled[-1]
            self.assertEqual(scheduled.__name__, "watch")
            self.assertNotIn("id", args[1])
        server.assert_awaited_once()

    def test_full_post_batch_still_shows_android_recommendations_when_bangumi_fails(self):
        from jimi_animeko import SourceError

        self.ui.page.platform = ft.PagePlatform.ANDROID
        self.catalog.side_effect = SourceError("catalog unavailable")
        rows = [{"id": str(i), "kind": "text"} for i in range(1, 13)]
        cover = "https://lain.bgm.tv/pic/cover/l/01/02/123_example.jpg"
        native = AsyncMock(side_effect=lambda source, offset: {"items": [
            {"subject_id": 400 if source == "recent" else 500, "title": "番剧", "cover_url": cover},
        ], "next_offset": 20})
        self.feed.build()
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": rows})), \
                patch.object(self.ui, "_motion_service", return_value=SimpleNamespace(recommended_full_animeko=native)):
            asyncio.run(self.feed.load())
        self.assertEqual([row for row in self.feed.items if not feed._local_anime(row)], rows)
        self.assertEqual(self.feed.items[:3], rows[:3])
        self.assertEqual({row["subject_id"] for row in self.feed.items[3:5]}, {400, 500})
        self.assertCountEqual([call.args for call in native.await_args_list], [("recent", 0), ("ranked", 0)])

    def test_refresh_preserves_existing_recommendation_when_catalogue_is_unavailable(self):
        from jimi_animeko import SourceError

        self.catalog.side_effect = SourceError("catalog unavailable")
        previous = {"id": "anime:14", "kind": "anime", "subject_id": 400, "title": "缓存番剧"}
        self.feed._append_items([previous])
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": [self.item]})):
            asyncio.run(self.feed.load(refresh=True))
        self.assertEqual(self.feed.items, [self.item, previous])

    def test_first_open_can_keep_swiping_local_anime_when_all_sources_are_offline(self):
        from jimi_animeko import SourceError

        self.seed.return_value = DEFAULT
        self.catalog.side_effect = SourceError("offline")
        self.feed.build()
        with patch.object(self.feed, "api", AsyncMock(side_effect=ConnectionError("offline"))):
            asyncio.run(self.feed.load())
            self.assertEqual(len(self.feed.items), 12)
            pager = self.feed.panel.content
            for _ in range(7):
                previous_last = self.feed.items[-1]["id"]
                pager.selected_index = len(self.feed.items) - 4
                asyncio.run(self.feed.changed(SimpleNamespace(control=pager)))
                self.assertNotEqual(self.feed.items[-1]["id"], previous_last)
                latest = self.feed.items[-24:]
                self.assertEqual(len({post["subject_id"] for post in latest}), len(latest))
            self.assertTrue(all(feed._local_anime(post) for post in self.feed.items))
            self.assertEqual(self.ui.store.read_cache(self.feed.scope, feed._ANIME_CACHE_NAME), {})

    def test_slow_cold_open_shows_local_titles_before_server_replies(self):
        self.seed.return_value = DEFAULT
        self.feed.build()

        async def exercise():
            gate, painted = asyncio.Event(), asyncio.Event()
            async def delayed_posts(*args, **kwargs):
                await gate.wait()
                return {"items": [self.item]}
            original = self.ui._update_transition_layer
            def mounted(panel):
                original(panel)
                if any(feed._local_anime(row) for row in self.feed.items):
                    painted.set()
            with patch.object(self.feed, "api", delayed_posts), patch.object(feed, "_LOCAL_PREVIEW_DELAY", 0), \
                    patch.object(self.ui, "_update_transition_layer", mounted):
                loading = asyncio.create_task(self.feed._restore_or_load())
                try:
                    await asyncio.wait_for(painted.wait(), 2)
                    first = self.feed.items[0]
                    self.assertTrue(first["cover_url"])
                    self.assertFalse(loading.done())
                finally:
                    gate.set()
                    await loading
                self.assertEqual(self.feed.items[self.feed.index]["id"], first["id"])
                self.assertIn(self.item["id"], [row["id"] for row in self.feed.items])
        asyncio.run(exercise())

    def test_successful_anime_discovery_is_retained_independently_of_the_home_snapshot(self):
        cover = "https://lain.bgm.tv/pic/cover/l/01/02/123_example.jpg"
        row = {"subject_id": 132, "title": "缓存番剧", "cover_url": cover, "text": "在线简介"}
        self.catalog.return_value = ([row], None)
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": [self.item]})):
            asyncio.run(self.feed.load())
        task, args, kwargs = next(job for job in self.ui.page.scheduled
                                  if feed._ANIME_CACHE_NAME in job[1])
        asyncio.run(task(*args, **kwargs))
        scope = self.feed.scope
        self.assertEqual(self.ui.store.read_cache(scope, feed._ANIME_CACHE_NAME),
                         {"rows": [{key: row[key] for key in ("subject_id", "title", "cover_url")}]})
        self.assertEqual(self.ui.store.read_cache(scope, feed._FEED_CACHE_NAME), {})
        feed.dispose(self.ui)
        self.feed = feed._feed(self.ui)
        self.catalog.return_value = ([], None)
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": [self.item]})):
            asyncio.run(self.feed.load())
        self.assertEqual(self.feed.items[1]["subject_id"], row["subject_id"])

    def test_disabling_anime_keeps_post_feed_and_prevents_catalogue_lookup(self):
        enabled = self.ui.feature_enabled
        with patch.object(self.ui, "feature_enabled", side_effect=lambda flag: flag != "oxygen_anime" and enabled(flag)), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": [self.item]})):
            asyncio.run(self.feed.load())
        self.catalog.assert_not_called()
        self.seed.assert_not_called()
        self.assertEqual(self.feed.items, [self.item])

    def test_vertical_page_and_forward_photo_to_ai(self):
        root = feed.build(self.ui)
        with patch.object(self.feed, "api", AsyncMock(return_value={"items":[self.item],"next_cursor":None})) as api:
            asyncio.run(self.feed.load())
        self.assertEqual(api.await_args.kwargs["query"]["ranked"], 1)
        pager = self.feed.panel.content
        self.assertIsInstance(pager, ft.PageView)
        self.assertFalse(pager.horizontal)
        task, args, kwargs = next(job for job in self.ui.page.scheduled
                                  if job[0].__name__ == "_prefetch_feed_picture")
        def deliver(path, _):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture preview")
        with patch("jimi_oxygen_feed._download_feed_picture", side_effect=deliver):
            asyncio.run(task(*args, **kwargs))
        image = next(c for c in fixtures.walk(root) if isinstance(c, ft.Image))
        self.assertEqual(Path(image.src).read_bytes(), b"fixture preview")
        self.feed.share(self.item)
        tiles = [c for c in fixtures.walk(self.ui.page._dialogs) if isinstance(c, ft.ListTile)]
        choice = next(c for c in tiles if c.title.value == "发给小基米")
        # Exercise the actual data exchanged between the two mobile modules.
        with patch.object(self.feed, "api", AsyncMock(return_value={"post":self.item})) as check, \
             patch.object(self.ui, "oxygen_share_ai", side_effect=_post_context) as dest:
            asyncio.run(choice.on_click(True))
            check.assert_awaited_once_with("posts/5/forward",query={"phone":self.ui.phone})
        self.assertEqual(_post_context(dest.call_args.args[0]), ("周末", "/api/oxygen/media/5"))

    def test_warm_start_displays_cached_posts_and_refills_missing_recommendations(self):
        rows = [{"id": str(i), "kind": "text", "text": str(i)} for i in range(1, 13)]
        self.ui.store.write_cache("other-account", feed._FEED_CACHE_NAME,
                                  json.dumps({"rows": [{"id": "99", "kind": "text"}]}), 1)
        self.ui.store.write_cache(self.feed.scope, feed._FEED_CACHE_NAME,
                                  json.dumps({"timestamp": time.time(), "current": "3", "rows": rows}), 1)
        self.feed.build()
        with patch.object(self.feed, "api", AsyncMock()) as api:
            asyncio.run(self.feed._restore_or_load())
        api.assert_not_awaited()
        self.assertEqual(self.feed.items, rows)
        self.assertEqual(self.feed.panel.content.selected_index, 2)
        # The snapshot contains ordinary posts only. Schedule a refill even
        # with several unseen posts and keep the current card in place.
        refill, args, kwargs = self.ui.page.scheduled[-1]
        self.assertEqual(refill, self.feed.load)
        self.catalog.return_value = ([{"subject_id": 800, "title": "番剧"}], None)
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": []})):
            asyncio.run(refill(*args, **kwargs))
        self.assertEqual(self.feed.items[self.feed.index], rows[2])
        self.assertEqual(self.feed.items[5]["subject_id"], 800)

    def test_warm_feed_continues_without_anime_even_if_saved_cursor_expired(self):
        rows = [{"id": str(i), "kind": "text"} for i in range(1, 11)]
        self.feed.items = rows
        self.feed.cursor = "previous-ranking"
        self.feed._snapshot_time = time.time()
        with patch.object(self.ui, "_queue_cache") as save:
            self.feed.remember_feed(force=True)
        name, snapshot = save.call_args.args
        self.ui.store.write_cache(self.feed.scope, name, json.dumps(snapshot), 1)
        feed.dispose(self.ui)
        self.feed = feed._feed(self.ui)
        newer = {"id": "11", "kind": "text"}
        requests = []

        async def page(_route, query):
            requests.append(query.copy())
            if "cursor" in query:
                raise feed._FeedRefreshRequired()
            return {"items": [rows[-1], newer]}

        with patch.object(self.ui, "feature_enabled", side_effect=lambda flag: flag != "oxygen_anime"), \
                patch.object(self.feed, "api", side_effect=page):
            self.feed.build()
            asyncio.run(self.feed._restore_or_load())
            self.assertFalse(requests)
            pager = self.feed.panel.content
            pager.selected_index = 8
            asyncio.run(self.feed.changed(SimpleNamespace(control=pager)))
        self.assertEqual([query.get("cursor") for query in requests], ["previous-ranking", None])
        self.assertEqual(self.feed.items, [*rows, newer])
        self.assertEqual(self.feed.index, 8)
        self.catalog.assert_not_called()

    def test_empty_refresh_replaces_cache_but_failed_refresh_preserves_posts(self):
        self.feed.items = [self.item]
        self.feed._snapshot_time = time.time()
        self.catalog.return_value = ([{"subject_id": 12, "title": "补位"}], None)
        with patch.object(self.feed, "api", side_effect=ConnectionError("offline")):
            asyncio.run(self.feed.load(refresh=True))
        self.assertEqual(self.feed.items[0], self.item)
        self.assertEqual(self.feed.items[1]["subject_id"], 12)
        with patch.object(self.ui, "feature_enabled", side_effect=lambda flag: flag != "oxygen_anime"), \
                patch.object(self.feed, "api", return_value={"items": []}), \
                patch.object(self.ui, "_queue_cache") as save:
            asyncio.run(self.feed.load(refresh=True))
        self.assertEqual(self.feed.items, [])
        self.assertEqual(save.call_args.args[1]["rows"], [])

    def test_home_preloads_next_two_videos_and_keeps_preview_keys_on_line_switch(self):
        self.ui._feed_video_ready = True
        self.feed.items = [{"id": str(i), "kind": "video", "media_url": f"/api/oxygen/media/{i}",
                            "playback_url": f"/api/oxygen/media/{i}?stream=1"} for i in range(1, 6)]
        self.feed.loaded = True
        service = SimpleNamespace(prefetch_feed_videos=AsyncMock(return_value=True))
        with patch.object(self.ui, "_motion_service", return_value=service):
            self.feed.build()
            task, args, kwargs = next(job for job in self.ui.page.scheduled if job[0].__name__ == "_apply_video_prefetch")
            asyncio.run(task(*args, **kwargs))
        urls = service.prefetch_feed_videos.await_args.args[0]
        self.assertEqual([url.rsplit("/", 1)[1] for url in urls], ["2?stream=1", "3?stream=1"])
        self.assertEqual(service.prefetch_feed_videos.await_args.kwargs["cache_scope"], self.feed.scope)
        primary = self.feed._picture_path("https://jimi.test/api/oxygen/media/2?preview=1")
        backup = self.feed._picture_path("http://jimi-backup.test/api/oxygen/media/2?preview=1")
        self.assertEqual(primary, backup)

    def test_photo_forward_checks_plus_before_listing_destinations(self):
        self.ui._plus_quota_state = lambda: {"is_plus": False}
        with patch.object(self.ui, "show_dialog") as dialog, patch.object(self.ui, "show_snack") as tip:
            self.feed.share(self.item)
            dialog.assert_not_called()
            self.assertIn("Plus", tip.call_args.args[0])

    def test_oxygen_grant_stays_outside_forwarded_message(self):
        outgoing = self.ui._new_outgoing("", "share", share_data={"kind":"oxygen_post", "post_id":"5"})
        target = {"id":"friend", "type":"friend", "name":"好友"}
        with patch.object(self.ui, "_publish_outgoing"), patch.object(self.ui, "_confirm_outgoing"), \
             patch.object(self.ui, "call_api", AsyncMock(return_value={})) as call:
            result = asyncio.run(self.ui._send_outgoing_share(outgoing, target, self.ui._cache_scope()))
        self.assertTrue(result)
        self.assertNotIn("fixture-token", str(outgoing))
        transport, *args = call.await_args.args
        with patch.object(self.ui.api, "post") as post:
            transport(*args)
        self.assertEqual(post.call_args.args[1]["oxygen_token"], "fixture-token")
        self.assertNotIn("oxygen_token", post.call_args.args[1]["share_data"])

    def test_expired_grant_recovers_in_place_and_retries_same_episode_message_once(self):
        ui = self.ui
        outgoing = ui._new_outgoing("", "share", share_data={"kind": "anime_subject",
            "subject_id": 84171, "episode_id": 89001, "title": "排球少年！！"})
        target = {"id": "friend", "type": "friend", "name": "好友甲"}
        attempts = []

        async def exchange(method, *args):
            if method == ui.api.post:
                self.assertEqual(args[0], "/api/oxygen/auth")
                if args[1]["password"] != "fixture":
                    raise fixtures.app.ApiError("密码错误。", code="OXYGEN_AUTH_REQUIRED")
                return {"oxygen_token": "renewed"}
            attempts.append(args)
            if args[-1] != "renewed":
                raise fixtures.app.ApiError("请验证当前账号密码。", code="OXYGEN_AUTH_REQUIRED")
            return {"message": {"id": "remote-id"}}

        async def scenario():
            sending = asyncio.create_task(ui._send_outgoing_share(outgoing, target, ui._cache_scope()))
            await asyncio.sleep(0)
            dialog = ui.page._dialogs.controls[-1]
            field = next(c for c in fixtures.walk(dialog) if isinstance(c, ft.TextField))
            field.value = "wrong"
            await dialog.actions[-1].on_click(None)
            self.assertTrue(dialog.open)
            self.assertEqual(len(attempts), 1)
            field.value = "fixture"
            await dialog.actions[-1].on_click(None)
            self.assertTrue(await sending)
            self.assertFalse(dialog.open)
            self.assertEqual(field.value, "")
            self.assertIsNone(ui._oxygen_grant_prompt)

        with (patch.object(ui, "_oxygen_grant", AsyncMock(return_value="")),
              patch.object(ui, "call_api", side_effect=exchange)):
            asyncio.run(scenario())
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0][:-1], attempts[1][:-1])
        self.assertEqual(attempts[1][-1], "renewed")
        self.assertEqual(ui.session["oxygen_token"], "renewed")
        self.assertNotIn("renewed", str(ui._outgoing_records))

    def test_missing_grant_cancel_does_not_send_or_add_a_chat_bubble(self):
        ui = self.ui
        ui.session.pop("oxygen_token")
        target = {"id": "g", "type": "group"}
        outgoing = ui._new_outgoing("", "share", share_data={"kind": "anime_subject", "subject_id": 75})

        async def scenario():
            sending = asyncio.create_task(ui._send_outgoing_share(outgoing, target, ui._cache_scope()))
            await asyncio.sleep(0)
            ui.page._dialogs.controls[-1].actions[0].on_click(None)
            self.assertFalse(await sending)

        with (patch.object(ui, "_load_oxygen_token", AsyncMock(return_value="")),
              patch.object(ui, "call_api", AsyncMock()) as send,
              patch.object(ui, "_publish_outgoing") as publish):
            asyncio.run(scenario())
        send.assert_not_awaited()
        publish.assert_not_called()
        self.assertFalse(ui._sending_ids)

    def test_server_anime_title_to_ai_does_not_require_another_login(self):
        with patch.object(self.feed, "api", AsyncMock()) as http, patch.object(self.ui, "oxygen_share_ai") as open_ai:
            self.feed.share({"id": "91", "subject_id": 75, "kind": "anime", "title": "测试作品"})
            tile = next(c for c in fixtures.walk(self.ui.page._dialogs) if isinstance(c, ft.ListTile))
            asyncio.run(tile.on_click(None))
            open_ai.assert_called_once_with({"kind": "anime", "title": "测试作品"})
            http.assert_not_awaited()

    def test_direct_feed_read_retries_on_backup_but_publish_never_replays(self):
        from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL, ServerRoute
        for payload in (None, {"kind": "text", "text": "fixture"}):
            self.ui.api.route = ServerRoute(DIRECT_SERVER_URL)
            self.feed.scope = self.ui._cache_scope()
            with patch.object(self.ui, "call_api", AsyncMock(side_effect=[TimeoutError(), {"items": []}])) as send:
                if payload is None:
                    self.assertEqual(asyncio.run(self.feed.api("feed")), {"items": []})
                    self.assertEqual([c.args[1] for c in send.await_args_list], [DIRECT_SERVER_URL, LEGACY_SERVER_URL])
                else:
                    with self.assertRaises(TimeoutError):
                        asyncio.run(self.feed.api("posts", payload=payload))
                    send.assert_awaited_once()

    def test_existing_media_and_posters_follow_selected_line_but_foreign_media_is_rejected(self):
        from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL
        path = "/api/oxygen/media/35"
        self.ui.api.base_url = DIRECT_SERVER_URL
        post = {"media_url": LEGACY_SERVER_URL + path, "preview_url": LEGACY_SERVER_URL + path + "?preview=1"}
        self.assertEqual(self.feed.media(post), DIRECT_SERVER_URL + path)
        self.assertEqual(self.feed.media_variant(post, "preview_url", "preview=1"), DIRECT_SERVER_URL + path + "?preview=1")
        self.assertEqual(self.feed.media({"media_url": "https://unrelated.invalid" + path}), "")
        self.ui.api.base_url = "https://custom.invalid"
        self.assertEqual(self.feed.media(post), "")

    def test_publish_keeps_draft_and_never_opens_a_password_dialog(self):
        ui = self.ui
        self.feed.compose()
        dialog = ui.page._dialogs.controls[-1]
        draft = next(control for control in fixtures.walk(dialog) if isinstance(control, ft.TextField))
        draft.value = "尚未发送的内容"
        with patch.object(self.feed, "api", AsyncMock(side_effect=feed._AuthRequired(feed.LOGIN_REQUIRED))), \
             patch.object(ui, "show_dialog") as new_dialog, patch.object(ui, "show_snack") as tip:
            asyncio.run(dialog.actions[-1].on_click())
        new_dialog.assert_not_called()
        self.assertEqual(draft.value, "尚未发送的内容")
        self.assertTrue(dialog.open)
        tip.assert_called_once_with(feed.LOGIN_REQUIRED, True)

    def _run_latest(self):
        action, args, kwargs = self.ui.page.scheduled[-1]
        asyncio.run(action(*args, **kwargs))

    def _tiles(self):
        return [c for c in fixtures.walk(self.ui._secondary_stack[-1]["body"]) if isinstance(c, ft.ListTile)]

    def test_anime_card_fetches_episodes_then_opens_the_native_player(self):
        from jimi_oxygen_anime import animeko
        post = {"id": "4", "kind": "anime", "title": "测试剧", "subject_id": 75}
        ep = {"id": 201, "sort": 1, "name": "初遇", "type": 0}
        stream = {"name": "测试线路", "url": "https://media.example.org/ep1.m3u8",
                  "referer": "https://media.example.org/"}
        self.feed.subject(post)
        with patch.object(self.feed, "api", AsyncMock(return_value={"post": post})) as http, \
             patch.object(animeko, "episodes", return_value=([ep], None)) as lookup:
            self._run_latest()
        http.assert_awaited_once_with("posts/4", query={"phone": self.ui.phone})
        lookup.assert_called_once_with(75, 0)
        self.assertIn("初遇", self._tiles()[0].title.value)
        self._tiles()[0].on_click(None)
        with patch.object(animeko, "subject_names", return_value=("原名",)), \
             patch.object(animeko, "discover", return_value=[stream]) as discover:
            self._run_latest()
        discover.assert_called_once_with("测试剧", ep, animeko.DEFAULT_SUBSCRIPTION, aliases=("原名",))
        self.assertEqual(self._tiles()[0].title.value, "测试线路")
        self._tiles()[0].on_click(None)
        service = SimpleNamespace(motion_capabilities=AsyncMock(return_value={"anime_player": True}),
                                  open_anime_player=AsyncMock(return_value=True))
        with patch.object(self.ui, "_motion_service", return_value=service):
            self._run_latest()
        service.open_anime_player.assert_awaited_once_with(stream["url"], "测试剧 · 第 1 集 · 初遇", stream["referer"])
        self.assertEqual(self.ui._secondary_stack[-1]["kind"], "oxygen_anime")

    def test_anime_direct_source_works_without_online_episode_metadata(self):
        from jimi_oxygen_anime import animeko
        post = {"id": "6", "kind": "anime", "title": "短片", "subject_id": 75,
                "anime_sources": [{"name": "制片方", "episode_id": 701, "url": "https://media.example.org/film.mp4"}]}
        self.feed.subject(post)
        with patch.object(self.feed, "api", AsyncMock(return_value={"post":post})), \
             patch.object(animeko, "episodes", side_effect=OSError("offline")):
            self._run_latest()
        self._tiles()[0].on_click(None)
        self.assertEqual(self._tiles()[0].title.value, "制片方")
        self._tiles()[0].on_click(None)
        service = SimpleNamespace(motion_capabilities=AsyncMock(return_value={}), open_anime_player=AsyncMock())
        with patch.object(self.ui, "_motion_service", return_value=service), patch.object(self.ui, "show_snack") as tip:
            self._run_latest()
        service.open_anime_player.assert_not_awaited()
        self.assertIn("新版", tip.call_args.args[0])

    def test_full_host_routes_loaded_subject_to_original_online_and_bt_picker(self):
        from jimi_oxygen_anime import animeko
        post = {"id": "9", "kind": "anime", "title": "原版选源", "subject_id": 73}
        service = SimpleNamespace(full_animeko_supported=AsyncMock(return_value=True),
                                  open_full_animeko=AsyncMock(return_value=True))
        self.feed.subject(post)
        with patch.object(self.feed, "api", AsyncMock()) as request, \
             patch.object(self.ui, "_motion_service", return_value=service), \
             patch.object(animeko, "episodes") as compatibility:
            self._run_latest()
        service.open_full_animeko.assert_awaited_once_with(73)
        request.assert_not_awaited()
        self.assertFalse(self.ui._secondary_stack)
        compatibility.assert_not_called()

    def test_leaving_before_scheduled_watch_does_not_open_animeko(self):
        post = {"id": "10", "kind": "anime", "title": "测试", "subject_id": 73}
        self.feed.subject(post)
        self.ui.active_tab = "chat"
        service = SimpleNamespace(open_full_animeko=AsyncMock())
        with patch.object(self.feed, "api", AsyncMock(return_value={"post":post})), \
             patch.object(self.ui, "_motion_service", return_value=service):
            self._run_latest()
        service.open_full_animeko.assert_not_awaited()

    def test_full_host_failure_offers_retry_and_never_exposes_legacy_player(self):
        from jimi_oxygen_anime import animeko
        post = {"id": "10", "kind": "anime", "subject_id": 73,
                "anime_sources": [{"name": "旧线路", "episode_id": 12, "url": "https://example.org/a.mp4"}]}
        service = SimpleNamespace(full_animeko_supported=AsyncMock(return_value=True),
                                  open_full_animeko=AsyncMock(return_value=False))
        self.feed.subject(post)
        with patch.object(self.feed, "api", AsyncMock(return_value={"post": post})), \
             patch.object(self.ui, "_motion_service", return_value=service), \
             patch.object(self.ui, "primary_button", wraps=self.ui.primary_button) as button, \
             patch.object(animeko, "episodes") as legacy:
            self._run_latest()
        self.assertEqual(button.call_args.args[0], "开始观看")
        self.assertFalse(self._tiles())
        legacy.assert_not_called()

    def test_missing_direct_source_offers_embedded_episode_and_retains_later_published_episode(self):
        from jimi_oxygen_anime import animeko
        import jimi_animeko_web
        post = {"id": "6", "kind": "anime", "title": "测试剧", "subject_id": 75,
                "anime_sources": [{"name": "直连", "episode_id": 301, "url": "https://media.example.org/later.mp4"}]}
        ep = {"id":201, "sort":1, "type":0, "name":"第一集"}
        page = {"name":"片源甲", "url":"https://provider.example.org/episode/201", "web":True}
        self.feed.subject(post)
        with patch.object(self.feed, "api", AsyncMock(return_value={"post":post})), \
             patch.object(animeko, "episodes", return_value=([ep], 40)):
            self._run_latest()
        self.assertEqual(len(self._tiles()), 2)
        self._tiles()[0].on_click(None)
        with patch.object(animeko, "subject_names", return_value=()), \
             patch.object(animeko, "discover", return_value=[]), \
             patch.object(jimi_animeko_web, "discover_pages", return_value=[page]) as web:
            self._run_latest()
        web.assert_called_once_with("测试剧", ep, animeko.DEFAULT_SUBSCRIPTION, aliases=())
        tile = self._tiles()[0]
        self.assertEqual(tile.subtitle.value, "片源网页播放器")
        tile.on_click(None)
        with patch.object(self.feed, "player") as browser:
            self._run_latest()
        browser.assert_called_once_with(page["name"], page["url"], feature="oxygen_anime")
        tile.on_click(None)
        self.ui._secondary_stack[-1]["closing"] = True
        with patch.object(self.feed, "player") as browser:
            self._run_latest()
        browser.assert_not_called()

    def test_anime_detail_return_discards_late_catalog_and_legacy_ids(self):
        from jimi_oxygen_anime import animeko
        legacy = {"id": "8", "kind": "anime", "season_id": 197, "title": "旧卡"}
        self.feed.subject(legacy)
        with patch.object(self.feed, "api", AsyncMock(return_value={"post":legacy})), \
             patch.object(animeko, "episodes") as catalogue:
            self._run_latest()
        catalogue.assert_not_called()
        self.assertFalse(self._tiles())
        self.ui._secondary_stack.pop()
        self.feed.subject(dict(legacy, id="12"))
        self.ui._secondary_stack.pop()
        with patch.object(self.feed, "api", AsyncMock()) as request:
            self._run_latest()
        request.assert_not_awaited()

    def test_home_search_queries_feed_and_opens_matching_post(self):
        home = self.feed.build()
        search = next(c for c in fixtures.walk(home) if isinstance(c, ft.IconButton) and c.tooltip == "搜索首页")
        search.on_click(None)
        self.assertEqual(self.ui._secondary_stack[-1]["kind"], "oxygen_feed_search")
        view = self.ui._secondary_stack[-1]["body"]
        field = next(c for c in fixtures.walk(view) if isinstance(c, ft.TextField))
        field.value = "周末"
        with patch.object(self.feed, "api", AsyncMock(return_value={"items":[self.item]})) as query:
            asyncio.run(field.on_submit(None))
        self.assertEqual(query.await_args.kwargs["query"]["q"], "周末")
        match = next(c for c in fixtures.walk(view) if isinstance(c, ft.ListTile) and c.title.value == "周末")
        match.on_click(None)
        callback, args, _ = self.ui.page.scheduled[-1]
        self.assertEqual((callback, args), (self.feed.shared, ("5",)))

    def test_saved_tab_preserves_chat_items_and_detached_requests(self):
        self.ui.ui_version = "liquid"
        self.ui.palette = self.ui._make_palette()
        existing = self.ui.card(ft.Text("聊天收藏"), padding=14, radius=18)
        listing = feed.saved_view(self.ui, prefix=[existing])
        run, args, kwargs = self.ui.page.scheduled[-1]
        later = dict(self.item, id="6", text="第二个帖子")
        with patch.object(self.feed, "api", AsyncMock(side_effect=[
                {"items": [self.item], "next_cursor": "next"}, {"items": [later]}])) as api:
            asyncio.run(run(*args, **kwargs))
            asyncio.run(listing.controls[-1].on_click(None))
        self.assertEqual(api.await_args.kwargs["query"]["cursor"], "next")
        self.assertEqual(listing.spacing, 12)
        self.assertIs(listing.controls[0], existing)
        first, second = listing.controls[1:]
        self.assertEqual((first.data, second.data), ("5", "6"))
        for card, title in ((first, "周末"), (second, "第二个帖子")):
            surface = self.ui._ui_components.surface(card)
            self.assertEqual(surface._liquid_role, "card")
            self.assertEqual(surface.border_radius, 18)
            self.assertIn(title, fixtures.labels(card))
        second.on_click(None)
        self.assertEqual(self.ui.page.scheduled[-1][:2], (self.feed.shared, ("6",)))
        self.feed.remove_saved("5")
        self.assertEqual(listing.controls, [existing, second])
        feed.dispose(self.ui)
        self.assertFalse(self.feed.current())

    def test_video_pager_mounts_only_the_visible_player_and_remembers_position(self):
        import jimi_liquid_ui
        jimi_liquid_ui.native_controls()
        from jimi_liquid_glass import EmbeddedBrowser
        self.ui._embedded_browser_ready = True
        self.feed.items = [dict(self.item, kind="video", id=str(i), media_url=f"/api/oxygen/media/{i}")
                           for i in (1,2,3)]
        self.feed.loaded = True
        def players():
            return [c.url for c in fixtures.walk(self.feed.panel) if isinstance(c, EmbeddedBrowser)]
        self.feed.build()
        self.assertEqual(players(), [])
        initial = self.ui.page.scheduled[-1]
        pager = self.feed.panel.content
        pager.selected_index = 2
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": []})):
            asyncio.run(self.feed.changed(SimpleNamespace(control=pager)))
        self.assertIs(self.feed.panel.content, pager)
        self.assertEqual(players(), [])
        self.run_video_start(initial)
        self.assertEqual(players(), [])
        self.run_video_start()
        self.assertEqual(players(), ["http://127.0.0.1:1/api/oxygen/watch/3"])
        asyncio.run(self.ui._handle_online_lifecycle(SimpleNamespace(state=ft.AppLifecycleState.PAUSE)))
        self.feed.resume_inline()
        self.assertEqual(players(), [])
        asyncio.run(self.ui._handle_online_lifecycle(SimpleNamespace(state=ft.AppLifecycleState.RESUME)))
        self.run_video_start()
        self.assertEqual(players(), ["http://127.0.0.1:1/api/oxygen/watch/3"])
        feed.leave_home(self.ui)
        self.assertIsNone(self.feed.panel)
        self.feed.build()
        self.assertEqual(self.feed.panel.content.selected_index, 2)
        self.run_video_start()
        self.assertEqual(players(), ["http://127.0.0.1:1/api/oxygen/watch/3"])

    def run_video_start(self, scheduled=None):
        run, args, kwargs = scheduled or next(entry for entry in reversed(self.ui.page.scheduled)
            if getattr(entry[0], "__name__", "") == "_start_inline")
        with patch.object(feed.asyncio, "sleep", new=AsyncMock()):
            asyncio.run(run(*args, **kwargs))

    def test_native_video_switch_reuses_pager_and_starts_only_current_file(self):
        import jimi_liquid_ui
        jimi_liquid_ui.native_controls()
        from jimi_liquid_glass import FeedVideo
        self.ui._feed_video_ready = True
        self.feed.items = [dict(self.item, kind="video", id=str(i), media_url=f"/api/oxygen/media/{i}")
                           for i in (1, 2)]
        self.feed.loaded = True
        self.feed.build()
        pager = self.feed.panel.content
        original_cards = list(pager.controls)

        def players():
            return [c.url for c in fixtures.walk(pager) if isinstance(c, FeedVideo)]

        self.assertEqual(players(), [])
        self.ui._navigation_transitioning = True
        self.run_video_start()
        self.assertEqual(players(), [])
        self.ui._navigation_transitioning = False
        self.feed.select_video()
        self.run_video_start()
        self.assertEqual(players(), ["http://127.0.0.1:1/api/oxygen/media/1"])
        pager.selected_index = 1
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": []})):
            asyncio.run(self.feed.changed(SimpleNamespace(control=pager)))
        self.assertIs(self.feed.panel.content, pager)
        self.assertTrue(all(a is b for a, b in zip(pager.controls, original_cards)))
        self.assertEqual(players(), [])
        self.run_video_start()
        self.assertEqual(players(), ["http://127.0.0.1:1/api/oxygen/media/2"])
        self.feed.stop_inline()
        self.assertEqual(players(), [])

    def test_returning_to_large_feed_builds_only_neighboring_cards(self):
        self.feed.items = [dict(self.item, id=str(i)) for i in range(1, 61)]
        self.feed.loaded = True
        self.feed.index = 30
        with patch.object(self.feed, "card", wraps=self.feed.card) as build_card:
            self.feed.build()
            pager = self.feed.panel.content
            slots = list(pager.controls)
            self.assertEqual(len(slots), 60)
            self.assertEqual(build_card.call_count, 5)
            self.assertEqual([i for i, slot in enumerate(slots) if slot.content], list(range(28, 33)))
            build_card.reset_mock()
            pager.selected_index = 31
            asyncio.run(self.feed.changed(SimpleNamespace(control=pager)))
            self.assertEqual(build_card.call_count, 1)
            self.assertTrue(all(a is b for a, b in zip(slots, pager.controls)))
            self.assertEqual([i for i, slot in enumerate(slots) if slot.content], list(range(29, 34)))
            self.assertNotIn("29", self.feed.reaction_views)
            feed.leave_home(self.ui)
            self.assertFalse(self.feed.cards)
            self.feed.build()
            self.assertEqual(self.feed.panel.content.selected_index, 31)
            self.assertEqual(build_card.call_count, 6)

    def test_anime_cover_updates_only_its_existing_card(self):
        art = "https://lain.bgm.tv/pic/cover/l/ab/12/259_fixture.jpg"
        post = dict(self.item, kind="anime", subject_id=259)
        self.feed.items = [post]
        self.feed.loaded = True
        self.feed.build()
        pager = self.feed.panel.content
        with patch("jimi_animeko.load_subject_cover", return_value=(b"downloaded-cover", art)) as download:
            asyncio.run(self.feed._load_cover(259))
        image = next(c for c in fixtures.walk(pager) if isinstance(c, ft.Image))
        self.assertIs(self.feed.panel.content, pager)
        self.assertEqual(image.src, b"downloaded-cover")
        self.assertEqual(image.fit, ft.BoxFit.COVER)
        download.assert_called_once_with(259)
        self.assertEqual(post["cover_url"], art)

    def test_cover_failure_has_retry_and_resuming_a_static_card_restarts_the_request(self):
        art = "https://lain.bgm.tv/pic/cover/l/ab/259_fixture.jpg"
        self.feed.items = [dict(self.item, kind="anime", subject_id=259, cover_url=art)]
        self.feed.loaded = True
        self.feed.build()
        with patch("jimi_animeko.load_cover", side_effect=ValueError("offline")):
            asyncio.run(self.feed._load_cover(259))
        self.assertIn(259, self.feed.cover_errors)
        retry = next(c for c in fixtures.walk(self.feed.panel)
                     if isinstance(c, ft.TextButton) and "点击重试" in c.content)
        with patch("jimi_animeko.invalidate_cover") as invalid:
            retry.on_click(None)
        self.assertEqual(invalid.call_count, 2)
        invalid.assert_any_call(259)
        invalid.assert_any_call(art)
        self.assertIn(259, self.feed.cover_pending)
        self.feed.cover_pending.clear()
        self.feed.resume_inline()
        task, args, _ = self.ui.page.scheduled[-1]
        self.assertEqual(task.__name__, "_load_cover")
        self.assertEqual(args[0], 259)

    def test_cover_download_for_a_replaced_scene_cannot_update_the_new_page(self):
        art = "https://lain.bgm.tv/pic/cover/l/ab/259_fixture.jpg"
        self.feed.items = [dict(self.item, kind="anime", subject_id=259, cover_url=art)]
        self.feed.loaded = True
        self.feed.build()
        old_panel = self.feed.panel
        def replace_page(_):
            self.feed.panel = ft.Container()
            return b"late-cover"
        with patch("jimi_animeko.load_cover", side_effect=replace_page), \
                patch.object(self.ui, "_update_transition_layer") as update:
            asyncio.run(self.feed._load_cover(259, old_panel))
        update.assert_not_called()
        self.assertFalse(any(isinstance(c, ft.Image) for c in fixtures.walk(old_panel)))

    def test_cover_decoder_retry_discards_the_bad_cached_bytes(self):
        import jimi_animeko as animeko
        art = "https://lain.bgm.tv/pic/cover/l/ab/259_fixture.jpg"
        animeko._cover_cache[animeko._cover_address(art)] = b"bad-decoder-data"
        self.addCleanup(animeko.invalidate_cover, art)
        self.feed.items = [dict(self.item, kind="anime", subject_id=259, cover_url=art)]
        self.feed.loaded = True
        self.feed.build()
        image = next(c for c in fixtures.walk(self.feed.panel) if isinstance(c, ft.Image))
        image.error_content.content.on_click(None)
        self.assertIsNone(animeko.cached_cover(art))
        self.assertIn(259, self.feed.cover_pending)

    def test_legacy_shared_anime_post_opens_player_on_the_first_tap(self):
        post = dict(self.item, kind="anime", subject_id=259)
        service = SimpleNamespace(open_full_animeko=AsyncMock(return_value=True))
        with patch.object(self.feed, "api", AsyncMock(return_value={"post": post})), \
                patch.object(self.ui, "_motion_service", return_value=service):
            asyncio.run(self.feed.shared("5"))
            self._run_latest()
        service.open_full_animeko.assert_awaited_once_with(259)
        self.assertFalse(self.ui._secondary_stack)

    def test_refresh_then_swipe_with_real_flet_patch_keeps_media_slots_mutable(self):
        import msgpack
        from flet.controls.object_patch import ObjectPatch
        from flet.messaging.protocol import configure_encode_object_for_msgpack

        def publish(old, new):
            diff, _, _ = ObjectPatch.from_diff(old, new, ft.BaseControl)
            msgpack.packb(diff.to_message(), default=configure_encode_object_for_msgpack(ft.BaseControl))

        self.feed.items = [dict(self.item, id=str(i), media_url=f"/api/oxygen/media/{i}") for i in range(1, 9)]
        self.feed.loaded = True
        self.feed.build()
        pager = self.feed.panel.content
        publish(None, pager)
        self.feed.release_cards()
        self.feed.paint()
        publish(pager, pager)
        pager.selected_index = 4
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": []})):
            asyncio.run(self.feed.changed(SimpleNamespace(control=pager)))
        publish(pager, pager)
        preview = next(item for item in fixtures.walk(self.feed.image_slots["5"]) if isinstance(item, ft.Image))
        self.assertIn("?preview=1", preview.src)
        self.assertFalse(any(isinstance(item, ft.Image) for item in fixtures.walk(self.feed.image_slots["7"])))

    def test_feed_uses_embedded_animeko_image_for_the_same_subject(self):
        from jimi_animeko import invalidate_cover
        fixture = b"\xff\xd8" + b"native-cover" + b"\xff\xd9"
        subject = 7654321
        self.addCleanup(invalidate_cover, subject)
        native = SimpleNamespace(full_animeko_cover=AsyncMock(return_value=fixture))
        self.ui._motion_service = lambda: native
        self.feed.items = [dict(self.item, kind="anime", subject_id=subject)]
        self.feed.loaded = True
        self.feed.build()
        with patch("jimi_animeko.subject_metadata") as fallback:
            asyncio.run(self.feed._load_cover(subject))
        native.full_animeko_cover.assert_awaited_once_with(subject)
        fallback.assert_not_called()
        self.assertEqual(self.feed.cover_slots[self.item["id"]].content.src, fixture)

    def test_return_to_home_shows_search_thumbnail_until_larger_poster_is_ready(self):
        from jimi_animeko import invalidate_thumbnail, remember_thumbnail
        sid = 734856
        self.addCleanup(invalidate_thumbnail, sid)
        self.feed.items = [dict(self.item, kind="anime", subject_id=sid)]
        self.feed.loaded = True
        self.feed.build()
        slot = self.feed.cover_slots[self.item["id"]]
        remember_thumbnail(sid, b"list-preview")
        self.feed.resume_inline()
        self.assertEqual(slot.content.src, b"list-preview")
        with patch.object(self.feed, "_read_cover", AsyncMock(return_value=(b"larger", ""))):
            asyncio.run(self.feed._load_cover(sid))
        self.assertEqual(slot.content.src, b"larger")

    def test_cached_cover_finishing_in_background_appears_on_return(self):
        import jimi_animeko as anime
        art = "https://lain.bgm.tv/pic/cover/l/ab/259_fixture.jpg"
        self.addCleanup(anime.invalidate_cover, art)
        self.feed.items = [dict(self.item, kind="anime", subject_id=259)]
        self.feed.loaded = True
        self.feed.build()
        def finish(sid):
            self.ui._background_messages.visible = False
            anime._cover_cache[sid] = b"cover-after-resume"
            return b"cover-after-resume", art
        self.addCleanup(anime.invalidate_cover, 259)
        with patch.object(anime, "load_subject_cover", side_effect=finish):
            asyncio.run(self.feed._load_cover(259))
        self.ui._background_messages.visible = True
        self.feed.resume_inline()
        self.assertEqual(self.feed.cover_slots["5"].content.src, b"cover-after-resume")

    def test_native_share_picker_ai_chat_card_and_episode_reopen(self):
        ui = self.ui
        ui.friends = [{"phone": "friend", "nickname": "好友甲"}]
        ui.groups = [{"id": "g", "name": "动画群"}]
        ui._plus_quota_state = lambda: {"is_plus": False}
        row = {"subject_id": 84171, "episode_id": 89001, "title": "排球少年！！", "url": "discard"}
        native = SimpleNamespace(take_anime_share=AsyncMock(return_value=row), open_full_animeko=AsyncMock(return_value=True))
        with patch.object(ui, "_motion_service", return_value=native), patch.object(self.feed, "api", AsyncMock()) as posts:
            asyncio.run(feed.consume_anime_share(ui))
            dialog = ui.page._dialogs.controls[-1]
            tiles = {c.title.value: c for c in fixtures.walk(dialog) if isinstance(c, ft.ListTile)}
            self.assertEqual(set(tiles), {"发给小基米", "好友甲", "动画群"})
            with patch.object(ui, "oxygen_share_ai") as handoff:
                asyncio.run(tiles["发给小基米"].on_click(True))
            handoff.assert_called_once_with({"kind": "anime", "title": "排球少年！！"})
            for label, kind in (("好友甲", "friend"), ("动画群", "group")):
                asyncio.run(feed.consume_anime_share(ui))
                tile = next(c for c in fixtures.walk(ui.page._dialogs.controls[-1]) if isinstance(c, ft.ListTile) and c.title.value == label)
                with patch.object(ui, "_send_outgoing_share", AsyncMock(return_value=True)) as send:
                    tile.on_click(None)
                    self._run_latest()
                outgoing, target, scope = send.await_args.args
                self.assertEqual((target["type"], scope), (kind, ui._cache_scope()))
                card = outgoing["share_data"]
                self.assertEqual((card["kind"], card["episode_id"], card["url"]), ("anime_subject", 89001, ""))
            bubble = ui.build_message_bubble({"type": "share", "sender": "friend", "share_data": card})
            action = next(c for c in fixtures.walk(bubble) if isinstance(c, ft.Container) and c.on_click
                          and any(isinstance(t, ft.Text) and t.value == "点击观看" for t in fixtures.walk(c)))
            action.on_click(None)
            self._run_latest()
            native.open_full_animeko.assert_awaited_once_with(84171, episode_id=89001, share_scope=ui._cache_scope())
            posts.assert_not_awaited()

    def test_upload_dialog_reports_bytes_before_publish_confirmation(self):
        ui = self.ui
        with TemporaryDirectory() as folder:
            file = Path(folder) / "upload.mp4"
            file.write_bytes(b"x" * (256 << 10))
            self.feed.compose()
            dialog = ui.page._dialogs.controls[-1]
            video = next(c for c in fixtures.walk(dialog) if isinstance(c, ft.TextButton) and c.content == "视频")
            bar = next(c for c in fixtures.walk(dialog) if isinstance(c, ft.ProgressBar))
            with patch.object(ft.FilePicker, "pick_files", new=AsyncMock(return_value=[SimpleNamespace(path=str(file))])):
                video.on_click(None)
                self._run_latest()

            async def api(_route, *, progress, **_):
                progress(128 << 10, 256 << 10)
                await asyncio.sleep(.12)
                self.assertTrue(dialog.open)
                self.assertEqual(bar.value, .5)
                progress(256 << 10, 256 << 10)
                await asyncio.sleep(.12)
                self.assertTrue(dialog.open)
                self.assertEqual(bar.value, 1)
                self.assertTrue(any("已上传，正在发布" in c.value
                    for c in fixtures.walk(dialog) if isinstance(c, ft.Text)))
                return {"post": self.item}

            with patch.object(self.feed, "api", side_effect=api):
                asyncio.run(dialog.actions[-1].on_click())
            self.assertFalse(dialog.open)


class FeedWire(unittest.TestCase):
    def test_scoped_login_post_reaction_and_streaming_upload_shape(self):
        from PIL import Image
        phone = "offline-fixture"
        with TemporaryDirectory() as root:
            flags = SimpleNamespace(snapshot=lambda:{"flags":{}}, enabled=lambda _: True)
            backend = OxygenFeed(root, lock=RLock(), users=lambda:{phone:"fixture"},
                uids=lambda:{phone:"uid"}, nickname=lambda _: "测试", ban=lambda _:None,
                policy=lambda _: {}, flags=flags, plus=lambda _:True, moderate=lambda *args:None)
            app = Flask(__name__)
            backend.install(app)
            listener = make_server("127.0.0.1", 0, app)
            thread = Thread(target=listener.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{listener.server_port}"
                def api(route, *, token="", query=None, payload=None, file=None, progress=None):
                    return feed._http(base, phone, token, route, query, payload, file, progress)
                self.assertIn("items", api("feed", query={"phone":phone}))
                with self.assertRaisesRegex(feed._AuthRequired, "重新登录 JIMI"):
                    api("feed", query={"phone":phone, "saved":1})
                token = api("auth", payload={"phone":phone, "password":"fixture"})["oxygen_token"]
                file = Path(root) / "fixture.png"
                Image.new("RGB",(2,2)).save(file)
                transmitted = []
                post = api("posts", token=token, payload={"sender":phone,"kind":"image","text":"测试",
                           "request_id":"abcd"*8}, file=file,
                           progress=lambda sent, total: transmitted.append((sent, total)))["post"]
                self.assertEqual(transmitted, [(file.stat().st_size, file.stat().st_size)])
                self.assertEqual(post["media_url"], "/api/oxygen/media/"+str(post["id"]))
                matches = api("feed", token=token, query={"phone":phone, "q":"测试"})["items"]
                self.assertEqual([p["id"] for p in matches], [post["id"]])
                missing = api("feed", token=token, query={"phone":phone, "q":"完全无关"})["items"]
                self.assertEqual(missing, [])
                updated = api(f"posts/{post['id']}/reaction", token=token, payload={
                    "phone":phone, "action":"favorite","enabled":True})["post"]
                self.assertTrue(updated["favorited"])
                saved = api("feed", token=token, query={"phone":phone,"saved":1})["items"]
                self.assertEqual([p["id"] for p in saved], [post["id"]])
            finally:
                listener.shutdown()
                listener.server_close()
                thread.join(5)
