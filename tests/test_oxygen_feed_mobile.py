"""Exercise the Android feed controls and their public HTTP contract with local fixtures."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock, Thread
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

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
        self.ui = fixture.make_ui(seeded=True)
        self.ui.store.settings["edition"] = "oxygen"
        self.ui.active_tab = "home"
        self.ui.session["oxygen_token"] = "fixture-token"
        self.ui._plus_quota_state = lambda: {"is_plus": True}
        self.item = {"id":"5", "kind":"image", "text":"周末", "media_url":"/api/oxygen/media/5",
                     "liked":False, "like_count":0, "favorited":False, "favorite_count":0}
        self.feed = feed._feed(self.ui)

    def test_vertical_page_and_forward_photo_to_ai(self):
        root = feed.build(self.ui)
        with patch.object(self.feed, "api", AsyncMock(return_value={"items":[self.item],"next_cursor":None})):
            asyncio.run(self.feed.load())
        pager = self.feed.panel.content
        self.assertIsInstance(pager, ft.PageView)
        self.assertFalse(pager.horizontal)
        self.assertTrue(any(isinstance(c, ft.Image) for c in fixtures.walk(root)))
        self.feed.share(self.item)
        tiles = [c for c in fixtures.walk(self.ui.page._dialogs) if isinstance(c, ft.ListTile)]
        choice = next(c for c in tiles if c.title.value == "发给小基米")
        # Exercise the actual data exchanged between the two mobile modules.
        with patch.object(self.feed, "api", AsyncMock(return_value={"post":self.item})) as check, \
             patch.object(self.ui, "oxygen_share_ai", side_effect=_post_context) as dest:
            asyncio.run(choice.on_click(True))
            check.assert_awaited_once_with("posts/5/forward",query={"phone":self.ui.phone})
        self.assertEqual(_post_context(dest.call_args.args[0]), ("周末", "/api/oxygen/media/5"))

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

    def test_full_host_routes_canonical_subject_to_original_online_and_bt_picker(self):
        from jimi_oxygen_anime import animeko
        post = {"id": "9", "kind": "anime", "title": "原版选源", "subject_id": 73}
        service = SimpleNamespace(full_animeko_supported=AsyncMock(return_value=True),
                                  open_full_animeko=AsyncMock(return_value=True))
        self.feed.subject(dict(post, subject_id=654))
        with patch.object(self.feed, "api", AsyncMock(return_value={"post": post})), \
             patch.object(self.ui, "_motion_service", return_value=service), \
             patch.object(self.ui, "go_back") as back, patch.object(animeko,"episodes") as compatibility:
            self._run_latest()
        service.open_full_animeko.assert_awaited_once_with(73)
        back.assert_called_once()
        compatibility.assert_not_called()

    def test_leaving_during_full_host_probe_does_not_open_animeko(self):
        post = {"id": "10", "kind": "anime", "title": "测试", "subject_id": 73}
        self.feed.subject(post)
        async def leave():
            self.ui._secondary_stack[-1]["closing"] = True
            return True
        service = SimpleNamespace(full_animeko_supported=leave, open_full_animeko=AsyncMock())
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
        self.assertEqual(button.call_args.args[0], "进入 Animeko 选集和选源")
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
        existing = ft.Text("聊天收藏")
        listing = feed.saved_view(self.ui, prefix=[existing])
        run, args, kwargs = self.ui.page.scheduled[-1]
        with patch.object(self.feed, "api", AsyncMock(return_value={"items":[self.item]})):
            asyncio.run(run(*args, **kwargs))
        self.assertIs(listing.controls[0], existing)
        self.feed.remove_saved("5")
        self.assertEqual(listing.controls, [existing])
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
        self.assertEqual(players(), ["http://127.0.0.1:1/api/oxygen/watch/1"])
        pager = self.feed.panel.content
        pager.selected_index = 2
        asyncio.run(self.feed.changed(SimpleNamespace(control=pager)))
        self.assertEqual(players(), ["http://127.0.0.1:1/api/oxygen/watch/3"])
        asyncio.run(self.ui._handle_online_lifecycle(SimpleNamespace(state=ft.AppLifecycleState.PAUSE)))
        self.feed.resume_inline()
        self.assertEqual(players(), [])
        asyncio.run(self.ui._handle_online_lifecycle(SimpleNamespace(state=ft.AppLifecycleState.RESUME)))
        self.assertEqual(players(), ["http://127.0.0.1:1/api/oxygen/watch/3"])
        feed.leave_home(self.ui)
        self.assertIsNone(self.feed.panel)
        self.feed.build()
        self.assertEqual(self.feed.panel.content.selected_index, 2)
        self.assertEqual(players(), ["http://127.0.0.1:1/api/oxygen/watch/3"])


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
                def api(route, *, token="", query=None, payload=None, file=None):
                    return feed._http(base, phone, token, route, query, payload, file)
                self.assertIn("items", api("feed", query={"phone":phone}))
                with self.assertRaisesRegex(feed._AuthRequired, "重新登录 JIMI"):
                    api("feed", query={"phone":phone, "saved":1})
                token = api("auth", payload={"phone":phone, "password":"fixture"})["oxygen_token"]
                file = Path(root) / "fixture.png"
                Image.new("RGB",(2,2)).save(file)
                post = api("posts", token=token, payload={"sender":phone,"kind":"image","text":"测试",
                           "request_id":"abcd"*8}, file=file)["post"]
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
