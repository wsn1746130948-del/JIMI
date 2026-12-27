"""离线验证时间线混排、控件回调与发布重试，所有输入均为合成数据。"""
import asyncio
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

import flet as ft

from jimi_feed_timeline import PublishDraft, TimelinePage, UploadProgress
from jimi_oxygen_feed import _feed
import test_ui_versions as fixtures


class TimelinePageTests(unittest.TestCase):
    def test_unread_insertion_preserves_post_identity_and_swipe_targets(self):
        original = [{"id": str(i), "kind": "text"} for i in range(10)]
        posts = [{"id": "10", "kind": "text"}, {"id": "11", "kind": "text"}]
        anime = [{"id": f"anime:{i}", "kind": "anime", "subject_id": i} for i in range(7)]
        page = TimelinePage.begin(original, refresh=False)
        page.accept_posts(posts, original)
        writes = list(page.insertions(original, 1, anime, prefetch=6, before_recommendations=3))
        self.assertEqual(writes[0], (anime[:2], 4))
        self.assertEqual(writes[1], ([posts[0], *anime[2:4], posts[1], *anime[4:]], None))
        self.assertIs(writes[1][0][0], posts[0])
        self.assertIs(writes[1][0][-1], anime[-1])

    def test_failed_refresh_never_clears_and_empty_success_replaces_once(self):
        old = [{"id": "anime:1", "kind": "anime", "subject_id": 7}]
        page = TimelinePage.begin(old, refresh=True)
        page.error = OSError("offline")
        self.assertFalse(page.replace_window)
        self.assertEqual(page.reusable_anime(12), [])
        self.assertFalse(list(page.insertions(old, 0, [], prefetch=6, before_recommendations=3)))
        page = TimelinePage.begin(old, refresh=True)
        self.assertTrue(page.replace_window)
        self.assertEqual(list(page.insertions(old, 0, [], prefetch=6, before_recommendations=3)), [([], None)])
        page.did_refresh = True
        self.assertFalse(page.replace_window)

    def test_reuse_excludes_topics_of_real_posts(self):
        old = [{"id": f"anime:{i}", "kind": "anime", "subject_id": i} for i in range(1, 4)]
        page = TimelinePage.begin(old, refresh=True)
        page.accept_posts([{"kind": "anime", "id": "5", "subject_id": 1}], old)
        self.assertEqual(page.reusable_anime(1), [old[1]])
        self.assertIs(page.reusable_anime(1)[0], old[1])


class TimelineUITests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.UIVersionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.ui = fixture.make_ui(seeded=True)
        self.ui.store.settings["edition"] = "oxygen"
        self.ui.active_tab = "home"
        self.feed = _feed(self.ui)

    def test_account_switch_during_anime_loading_releases_preview_without_inserting(self):
        current = self.feed
        current.panel = ft.Container()
        current.items = [{"kind": "text", "id": "1"}]

        async def switch_account(*args):
            self.ui._oxygen_feed = None
            return [{"kind": "anime", "id": "anime:1", "subject_id": 8}]

        with patch.object(current, "_read_posts", AsyncMock(return_value=[])), \
                patch.object(current, "_recommended_anime", side_effect=switch_account), \
                patch.object(current, "paint") as paint:
            asyncio.run(current.load())
        self.assertEqual([post["id"] for post in current.items], ["1"])
        self.assertFalse(current.loading)
        self.assertTrue(current.loaded)
        paint.assert_not_called()

    def test_reaction_controls_stay_bound_to_their_post_and_action(self):
        post = {"id": "5", "kind": "text", "text": "内容", "like_count": 1, "favorite_count": 3}
        card = self.feed.card(post, inline=True)
        buttons = {c.tooltip: c for c in fixtures.walk(card) if isinstance(c, ft.IconButton)}
        redraw = self.feed.reaction_views["5"]
        for label, action in (("点赞", "like"), ("收藏", "favorite")):
            buttons[label].on_click(None)
            task, args, _ = self.ui.page.scheduled[-1]
            self.assertEqual(task, self.feed.react)
            self.assertIs(args[0], post)
            self.assertEqual(args[1], action)
            self.assertIs(args[2], redraw[action])
        redraw["like"]({"liked": True, "like_count": 2})
        self.assertEqual(buttons["点赞"].icon, ft.Icons.FAVORITE)
        self.assertEqual(buttons["收藏"].icon, ft.Icons.STAR_BORDER)
        self.assertEqual([c.value for c in fixtures.walk(card) if isinstance(c, ft.Text)][-2:], ["2", "3"])

    def test_detail_image_does_not_replace_inline_slot(self):
        post = {"id": "6", "kind": "image", "media_url": "/api/oxygen/media/6"}
        self.feed.card(post, inline=True)
        slot = self.feed.image_slots["6"]
        with patch.object(self.feed, "_show_photo") as show:
            self.feed.card(post)
        show.assert_called_once()
        self.assertIsNot(show.call_args.args[0], slot)
        self.assertIs(self.feed.image_slots["6"], slot)

    def test_retry_reuses_id_until_text_changes_and_ignores_duplicate_submit(self):
        self.feed.compose()
        dialog = self.ui.page._dialogs.controls[-1]
        field = next(c for c in fixtures.walk(dialog) if isinstance(c, ft.TextField))
        calls = []
        async def fail(_route, *, payload, file, progress):
            calls.append(payload)
            self.assertTrue(field.disabled)
            self.assertIsNone(file)
            self.assertIsNone(progress)
            await dialog.actions[-1].on_click()
            raise OSError("offline")

        with patch.object(self.feed, "api", side_effect=fail), patch.object(self.feed, "failed") as failed:
            for text in (" 测试 ", "测试", "新正文"):
                field.value = text
                asyncio.run(dialog.actions[-1].on_click())
                self.assertTrue(dialog.open)
                self.assertFalse(field.disabled)
        self.assertEqual(failed.call_count, 3)
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(calls[0]["text"], "测试")
        self.assertEqual(calls[0]["kind"], "text")
        self.assertNotEqual(calls[0]["request_id"], calls[2]["request_id"])

    def test_draft_attachment_change_resets_id_and_progress_is_per_submit(self):
        draft = PublishDraft()
        draft.begin("内容")
        before = draft.payload("local", "内容")
        draft.set_attachment(Path("synthetic.png"), "image")
        draft.begin("内容")
        photo = draft.payload("local", "内容")
        draft.set_attachment(None, "text")
        after = draft.payload("local", "内容")
        self.assertEqual(len({p["request_id"] for p in (before, photo, after)}), 3)
        self.assertEqual(photo["kind"], "image")
        self.assertEqual(after["kind"], "text")
        previous, current = UploadProgress(), UploadProgress()
        previous.report(20, 100)
        self.assertEqual(previous.latest, (20, 100))
        self.assertIsNone(current.latest)
