"""Isolated Oxygen search results and Animeko routing."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import flet as ft

from jimi_animeko import SourceError
from jimi_oxygen_feed import _feed
import test_ui_versions as fixtures


class OxygenAnimeSearchTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.UIVersionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.ui = fixture.make_ui(seeded=True)
        self.ui.store.settings["edition"] = "oxygen"
        self.ui.active_tab = "home"
        self.feed = _feed(self.ui)

    def open_search(self):
        self.feed.search()
        view = self.ui._secondary_stack[-1]["body"]
        field = next(control for control in fixtures.walk(view) if isinstance(control, ft.TextField))
        field.value = "排球"
        return view, field

    def load_catalog(self):
        task, args, kwargs = next(entry for entry in self.ui.page.scheduled if entry[0].__name__ == "fetch_catalog")
        asyncio.run(task(*args, **kwargs))

    def result_rows(self, view):
        return [control for control in fixtures.walk(view) if isinstance(control, ft.Row)
                and isinstance(control.data, dict) and "subject_id" in control.data]

    def test_catalog_cover_deduplicates_and_opens_provider_subject(self):
        from flet.controls.object_patch import ObjectPatch
        cover = "https://lain.bgm.tv/pic/cover/l/example.jpg"
        catalog = [dict(subject_id=84171, title="排球少年！！", cover_url=cover),
                   dict(subject_id=84172, title="第二季", cover_url=cover)]
        site_post = dict(id="1", kind="anime", subject_id=84171, title="站内番剧推荐")
        from types import SimpleNamespace
        native = SimpleNamespace(search_full_animeko=AsyncMock(return_value=catalog), open_full_animeko=AsyncMock(return_value=True))
        with patch("jimi_animeko.search_subjects") as fallback, \
                patch.object(self.ui, "_motion_service", return_value=native), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": [site_post]})):
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            native.search_full_animeko.assert_not_awaited()
            # The local catalogue can mask this same item under the account's display preference.
            self.assertNotIn("站内番剧推荐", [c.title.value for c in fixtures.walk(view) if isinstance(c, ft.ListTile)])
            listing = next(c for c in fixtures.walk(view) if isinstance(c, ft.ListView))
            ObjectPatch.from_diff(None, listing, ft.BaseControl)
            self.load_catalog()
            ObjectPatch.from_diff(listing, listing, ft.BaseControl)
            native.search_full_animeko.assert_awaited_once_with("排球")
            fallback.assert_not_called()
            tiles = [c for c in fixtures.walk(view) if isinstance(c, ft.ListTile)]
            self.assertEqual([c.title.value for c in tiles], ["站内番剧推荐", "第二季"])
            for row in self.result_rows(view):
                image_slot = row.controls[0]
                self.assertEqual(image_slot.data, cover)
                self.assertAlmostEqual(image_slot.width / image_slot.height, 16 / 9, delta=.03)
            requests = [args[0] for fn, args, _ in self.ui.page.scheduled if fn.__name__ == "load_image"]
            self.assertCountEqual(requests, [84171, 84172])
            tiles[1].on_click(None)
            task, args, kwargs = self.ui.page.scheduled[-1]
            asyncio.run(task(*args, **kwargs))
            native.open_full_animeko.assert_awaited_once_with(84172)

    def test_masked_catalogue_result_requires_per_query_reveal_before_images_or_launch(self):
        from types import SimpleNamespace
        sid = 1928374
        cover = "https://lain.bgm.tv/pic/cover/l/ab/12/sample.jpg"
        marked = dict(subject_id=sid, title="受提示的条目", text="条目简介", cover_url=cover, nsfw=True)
        public_copy = dict(subject_id=sid, title="同一部", cover_url=cover)
        native = SimpleNamespace(search_full_animeko=AsyncMock(return_value=[marked, public_copy]),
                                 open_full_animeko=AsyncMock(return_value=True))
        posts = [dict(id="1", kind="anime", **public_copy), dict(id="2", text="普通帖子")]
        with patch.object(self.ui, "_motion_service", return_value=native), \
                patch("jimi_animeko.search_subjects") as fallback, \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": posts})):
            view, field = self.open_search()
            titles = lambda: [c.title.value for c in fixtures.walk(view) if isinstance(c, ft.ListTile)]
            asyncio.run(field.on_submit(None))
            self.assertEqual(titles(), ["普通帖子"])
            self.load_catalog()
            fallback.assert_not_called()
            self.assertCountEqual(titles(), ["普通帖子", "此内容不适合展示"])
            self.assertFalse(self.result_rows(view))
            self.assertFalse(any(fn.__name__ == "load_image" for fn, _, _ in self.ui.page.scheduled))
            mask = next(c for c in fixtures.walk(view) if isinstance(c, ft.ListTile) and c.on_click
                        and c.title.value == "此内容不适合展示")
            mask.on_click(None)
            row = self.result_rows(view)[0]
            self.assertEqual(row.controls[0].data, cover)
            self.assertTrue(row.data["nsfw"])
            native.open_full_animeko.assert_not_awaited()
            row.controls[1].on_click(None)
            task, args, kwargs = self.ui.page.scheduled[-1]
            asyncio.run(task(*args, **kwargs))
            native.open_full_animeko.assert_awaited_once_with(sid)
            field.value = "新的搜索"
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            mask.on_click(None)
            self.assertIn("此内容不适合展示", titles())
            self.assertFalse(self.result_rows(view))

    def test_host_explicit_show_displays_title_but_does_not_save_show_permission(self):
        from types import SimpleNamespace
        from jimi_oxygen_anime import show_library
        sid = 12067
        native = SimpleNamespace(search_full_animeko=AsyncMock(return_value=[
            dict(subject_id=sid, title="测试条目", nsfw=True, requires_reveal=False)]))
        with patch.object(self.ui, "_motion_service", return_value=native), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": []})):
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            row, = self.result_rows(view)
            self.assertEqual(row.controls[1].title.value, "测试条目")
            row.controls[1].trailing.on_click(None)
            saved = self.ui.store.favorite_records(self.ui._cache_scope())[0]["payload"]
            self.assertTrue(saved["nsfw"])
            self.assertNotIn("requires_reveal", saved)
            self.ui._secondary_stack.pop()
            show_library(self.feed)
            library = self.ui._secondary_stack[-1]["body"]
            tile = next(c for c in fixtures.walk(library) if isinstance(c, ft.ListTile))
            self.assertEqual(tile.title.value, "此内容不适合展示")

    def test_hidden_or_unavailable_catalogue_does_not_use_other_sources(self):
        from types import SimpleNamespace
        from jimi_oxygen_anime import watch
        native = SimpleNamespace(search_full_animeko=AsyncMock(return_value=[]),
                                 open_full_animeko=AsyncMock(return_value=False))
        marked_post = {"id": "1", "kind": "anime", "subject_id": 123, "title": "受提示的条目", "nsfw": True}
        with patch.object(self.ui, "_motion_service", return_value=native), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": [marked_post]})), \
                patch("jimi_animeko.search_subjects") as fallback, \
                patch("jimi_oxygen_anime.AnimePage") as local_picker, patch.object(self.ui, "show_snack") as tip:
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            self.assertFalse(self.result_rows(view))
            self.assertFalse(any(isinstance(c, ft.ListTile) for c in fixtures.walk(view)))
            self.assertTrue(any(isinstance(c, ft.Text) and c.value == "没有找到匹配的番剧" for c in fixtures.walk(view)))
            fallback.assert_not_called()
            asyncio.run(watch(self.feed, {"subject_id": 123, "nsfw": True}, self.feed.destination()))
            native.open_full_animeko.assert_awaited_once_with(123)
            local_picker.assert_not_called()
            tip.assert_called_once()

    def test_catalog_failure_preserves_posts_and_library_shortcut(self):
        with patch("jimi_animeko.search_subjects", side_effect=SourceError("fixture unavailable")), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": [{"id": "1", "text": "站内帖子"}]})):
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
        self.assertTrue(any(isinstance(c, ft.ListTile) and c.title.value == "站内帖子" for c in fixtures.walk(view)))
        self.assertTrue(any(isinstance(c, ft.TextButton) and c.content == "浏览番剧" for c in fixtures.walk(view)))

    def test_library_search_uses_jimi_ui_and_returns_catalogue_without_post_server(self):
        from jimi_oxygen_anime import show_library
        with patch("jimi_animeko.search_subjects", return_value=[
                dict(subject_id=84171, title="排球少年！！")]), \
                patch.object(self.feed, "api", AsyncMock()) as posts:
            show_library(self.feed)
            view = self.ui._secondary_stack[-1]["body"]
            field = next(c for c in fixtures.walk(view) if isinstance(c, ft.TextField))
            self.assertEqual(field.hint_text, "搜索番剧")
            field.value = "排球"
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            posts.assert_not_awaited()
        self.assertTrue(any(isinstance(c, ft.ListTile) and c.title.value == "排球少年！！"
                            for c in fixtures.walk(view)))
        for control in fixtures.walk(view):
            for attribute in ("value", "content", "tooltip", "helper"):
                text = getattr(control, attribute, None)
                if isinstance(text, str):
                    self.assertNotIn("animeko", text.lower())
                    self.assertNotIn("下载", text)

    def test_catalogue_star_saves_locally_and_appears_in_the_jimi_library(self):
        from jimi_oxygen_anime import show_library
        with patch("jimi_animeko.search_subjects", return_value=[
                dict(subject_id=84171, title="排球少年！！")]), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": []})) as posts:
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            tile = next(c for c in fixtures.walk(view) if isinstance(c, ft.ListTile))
            tile.trailing.on_click(None)
            records = self.ui.store.favorite_records(self.ui._cache_scope())
            self.assertEqual(records[0]["kind"], "anime")
            self.assertEqual(records[0]["payload"]["subject_id"], 84171)
            self.assertEqual(posts.await_count, 1)
            self.ui._secondary_stack.pop()
            show_library(self.feed)
            library = self.ui._secondary_stack[-1]["body"]
            saved = next(c for c in fixtures.walk(library) if isinstance(c, ft.ListTile))
            self.assertEqual(saved.title.value, "排球少年！！")
            saved.trailing.on_click(None)
            self.assertFalse(any(record.get("kind") == "anime"
                                 for record in self.ui.store.favorite_records(self.ui._cache_scope())))
            self.assertFalse(any(isinstance(c, ft.ListTile) for c in fixtures.walk(library)))

    def test_typing_searches_latest_keyword_once_and_manual_submit_does_not_repeat(self):
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": []})) as posts, \
                patch("jimi_animeko.search_subjects", return_value=[]) as search:
            view, field = self.open_search()
            field.value = "葬送"
            field.on_change(None)
            field.value = "葬送的芙莉莲"
            field.on_change(None)
            pending = [task for task in self.ui.page.scheduled if task[0].__name__ == "auto_search"]
            self.assertEqual(len(pending), 1)
            with patch("jimi_oxygen_feed.asyncio.sleep", new=AsyncMock()):
                asyncio.run(pending[0][0]())
            submit, args, kwargs = self.ui.page.scheduled[-1]
            asyncio.run(submit(*args, **kwargs))
            asyncio.run(field.on_submit(None))
            self.load_catalog()
        self.assertEqual(posts.await_count, 1)
        search.assert_called_once_with("葬送的芙莉莲")
        self.assertTrue(any(isinstance(c, ft.Text) and c.value == "没有找到匹配的番剧"
                            for c in fixtures.walk(view)))

    def test_leaving_during_typing_discards_the_pending_search(self):
        _, field = self.open_search()
        field.on_change(None)
        self.ui._secondary_stack[-1]["closing"] = True
        task, args, kwargs = self.ui.page.scheduled[-1]
        before = len(self.ui.page.scheduled)
        asyncio.run(task(*args, **kwargs))
        self.assertEqual(len(self.ui.page.scheduled), before)

    def test_catalogue_retry_works_while_post_server_is_unavailable(self):
        with patch("jimi_animeko.search_subjects",
                   side_effect=[SourceError("offline"), [dict(subject_id=84171, title="排球少年！！")]]) as search, \
                patch.object(self.feed, "api", AsyncMock(side_effect=OSError("本站暂不可用"))):
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            retry = next(c for c in fixtures.walk(view)
                         if isinstance(c, ft.TextButton) and c.content == "重试搜索番剧")
            retry.on_click(None)
            task, args, kwargs = self.ui.page.scheduled[-1]
            asyncio.run(task(*args, **kwargs))
        self.assertEqual(search.call_args_list[0].args, ("排球",))
        self.assertEqual(search.call_args_list[1].args, ("排球",))
        self.assertTrue(any(isinstance(c, ft.ListTile) and c.title.value == "排球少年！！"
                            for c in fixtures.walk(view)))

    def test_thumbnail_failure_can_retry_and_display_verified_bytes(self):
        cover = "https://lain.bgm.tv/pic/cover/l/ab/12/84171_retry.jpg"
        with patch("jimi_animeko.search_subjects", return_value=[
                dict(subject_id=84171, title="排球少年！！", cover_url=cover)]), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": []})), \
                patch("jimi_animeko.load_thumbnail", side_effect=[SourceError("timeout"), b"verified-cover"]) as read, \
                patch("jimi_animeko.invalidate_thumbnail") as invalidate:
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            slot = self.result_rows(view)[0].controls[0]
            task, args, kwargs = self.ui.page.scheduled[-1]
            asyncio.run(task(*args, **kwargs))
            self.assertIsInstance(slot.content, ft.IconButton)
            slot.content.on_click(None)
            task, args, kwargs = self.ui.page.scheduled[-1]
            asyncio.run(task(*args, **kwargs))
            self.assertEqual(slot.content.src, b"verified-cover")
            self.assertEqual(read.call_count, 2)
            invalidate.assert_called_once_with(84171)

    def test_thumbnail_finishing_after_return_keeps_detached_view_untouched(self):
        cover = "https://lain.bgm.tv/pic/cover/l/ab/12/84171_return.jpg"
        def finish_after_return(sid, url):
            self.ui._secondary_stack[-1]["closing"] = True
            return b"verified-cover"
        with patch("jimi_animeko.search_subjects", return_value=[
                dict(subject_id=84171, title="排球少年！！", cover_url=cover)]), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": []})), \
                patch("jimi_animeko.load_thumbnail", side_effect=finish_after_return):
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            slot = self.result_rows(view)[0].controls[0]
            placeholder = slot.content
            task, args, kwargs = self.ui.page.scheduled[-1]
            asyncio.run(task(*args, **kwargs))
            self.assertIs(slot.content, placeholder)

    def test_missing_url_uses_local_subject_image_and_keeps_real_catalogue_stats(self):
        from types import SimpleNamespace
        from jimi_animeko import invalidate_thumbnail, cached_cover
        sid = 4157108
        self.addCleanup(invalidate_thumbnail, sid)
        jpeg = b"\xff\xd8\xff-native-thumbnail\xff\xd9"
        native = SimpleNamespace(search_full_animeko=AsyncMock(return_value=[dict(subject_id=sid, title="测试番剧",
            cover_url="https://provider.example/opaque-art", air_date="2026-7-1", score="8.1")]),
            full_animeko_cover=AsyncMock(return_value=jpeg))
        with patch.object(self.ui, "_motion_service", return_value=native), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": []})), \
                patch("jimi_animeko.load_thumbnail") as fallback:
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            fn, args, kwargs = self.ui.page.scheduled[-1]
            asyncio.run(fn(*args, **kwargs))
            slot, detail = self.result_rows(view)[0].controls
            self.assertEqual(slot.content.src, jpeg)
            self.assertIn("2026 年 7 月", detail.subtitle.value)
            self.assertIn("8.1 分", detail.subtitle.value)
            self.assertEqual(asyncio.run(self.feed._read_thumbnail(sid, "")), jpeg)
            native.full_animeko_cover.assert_awaited_once_with(sid, cover_url="", thumbnail=True)
            fallback.assert_not_called()
            self.assertIsNone(cached_cover(sid))

    def test_search_reuses_a_sharper_home_poster_without_another_download(self):
        from jimi_animeko import invalidate_cover, invalidate_thumbnail, remember_animeko_cover, remember_thumbnail
        sid = 4157122
        self.addCleanup(invalidate_cover, sid)
        self.addCleanup(invalidate_thumbnail, sid)
        preview = b"\xff\xd8\xff-preview\xff\xd9"
        original = b"\xff\xd8\xff-original\xff\xd9"
        remember_thumbnail(sid, preview)
        remember_animeko_cover(sid, original)
        with patch("jimi_animeko.search_subjects", return_value=[dict(subject_id=sid, title="测试番剧")]), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": []})), \
                patch.object(self.feed, "_read_thumbnail", AsyncMock()) as fetch:
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            image = self.result_rows(view)[0].controls[0].content
            self.assertIs(image.src, original)
            self.assertEqual(image.cache_width, 480)
            fetch.assert_not_awaited()

    def test_covered_search_defers_both_responses_until_return(self):
        async def posts(*args, **kwargs):
            self.ui._secondary_stack.append({"kind": "details"})
            return {"items": [{"id": "92", "title": "迟到的帖子"}]}

        with patch.object(self.feed, "api", side_effect=posts), \
                patch("jimi_animeko.search_subjects", return_value=[dict(subject_id=7, title="迟到的番剧")]):
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            with patch.object(self.feed, "update") as redraw:
                self.load_catalog()
                redraw.assert_not_called()
            self.assertFalse(self.result_rows(view))
            self.assertTrue(any(isinstance(c, ft.ProgressRing) for c in fixtures.walk(view)))
            self.ui._secondary_stack.pop()
            self.feed.resume_inline()
            titles = [c.title.value for c in fixtures.walk(view) if isinstance(c, ft.ListTile)]
            self.assertEqual(titles, ["迟到的帖子", "迟到的番剧"])
            self.assertFalse(any(isinstance(c, ft.ProgressRing) for c in fixtures.walk(view)))

    def test_cancelled_cover_does_not_restart_itself(self):
        with patch.object(self.feed, "api", AsyncMock(return_value={"items": []})), \
                patch("jimi_animeko.search_subjects", return_value=[dict(subject_id=7900, title="test")]), \
                patch.object(self.feed, "_read_thumbnail", side_effect=asyncio.CancelledError):
            _, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            task, args, kwargs = self.ui.page.scheduled.pop()
            self.assertEqual(task.__name__, "load_image")
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(task(*args, **kwargs))
            self.assertFalse(any(job[0].__name__ == "load_image" for job in self.ui.page.scheduled))

    def test_completing_one_cover_does_not_rescan_unchanged_window(self):
        items = [dict(subject_id=9000 + i, title=str(i)) for i in range(10)]
        with patch("jimi_animeko.search_subjects", return_value=items), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": []})), \
                patch("jimi_animeko.cached_cover", return_value=None) as lookup, \
                patch("jimi_animeko.cached_thumbnail", return_value=None), \
                patch.object(self.feed, "_read_thumbnail", AsyncMock(return_value=b"cover")):
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            jobs = [job for job in self.ui.page.scheduled if job[0].__name__ == "load_image"]
            self.assertEqual(len(jobs), 3)
            lookup.reset_mock()
            for task, args, kwargs in jobs:
                asyncio.run(task(*args, **kwargs))
            lookup.assert_not_called()
            self.assertEqual(sum(j[0].__name__ == "load_image" for j in self.ui.page.scheduled), 6)
            self.assertEqual(self.result_rows(view)[2].controls[0].content.src, b"cover")

    def test_new_query_can_reuse_subject_while_old_image_is_pending(self):
        with patch("jimi_animeko.search_subjects", return_value=[dict(subject_id=7707, title="same")]), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": []})), \
                patch.object(self.feed, "_read_thumbnail", AsyncMock(return_value=b"new")) as read:
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            old, args, kwargs = self.ui.page.scheduled[-1]
            self.ui.page.scheduled.clear()
            field.value = "different"
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            asyncio.run(old(*args, **kwargs))
            read.assert_not_awaited()
            current, args, kwargs = self.ui.page.scheduled[-1]
            self.assertEqual(current.__name__, "load_image")
            asyncio.run(current(*args, **kwargs))
            self.assertEqual(self.result_rows(view)[0].controls[0].content.src, b"new")

    def test_search_prioritises_scrolled_window_and_drops_old_query(self):
        from types import SimpleNamespace
        items = [dict(subject_id=1000 + i, title=str(i)) for i in range(20)]
        with patch("jimi_animeko.search_subjects", return_value=items), \
                patch.object(self.feed, "api", AsyncMock(return_value={"items": []})), \
                patch.object(self.feed, "_read_thumbnail", AsyncMock(return_value=b"list-image")) as read:
            view, field = self.open_search()
            asyncio.run(field.on_submit(None))
            self.load_catalog()
            jobs = [job for job in self.ui.page.scheduled if job[0].__name__ == "load_image"]
            self.assertEqual([args[0] for _, args, _ in jobs], [1000, 1001, 1002])
            listing = next(c for c in fixtures.walk(view) if isinstance(c, ft.ListView))
            listing.on_scroll(SimpleNamespace(pixels=1200, max_scroll_extent=1200, viewport_dimension=280))
            first, args, kwargs = jobs[0]
            asyncio.run(first(*args, **kwargs))
            next_id = self.ui.page.scheduled[-1][1][0]
            self.assertGreater(next_id, 1010)
            field.value = "另一部"
            asyncio.run(field.on_submit(None))
            read.reset_mock()
            stale, args, kwargs = jobs[1]
            asyncio.run(stale(*args, **kwargs))
            read.assert_not_awaited()
