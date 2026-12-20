"""Account-scoped JIMI anime bookmarks with no native or server account access."""
import unittest
from unittest.mock import patch

import flet as ft

import jimitalk_phone as app
import test_ui_versions as fixtures


class AnimeFavoritesTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.UIVersionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.ui = fixture.make_ui(seeded=True)
        self.ui.store.settings["edition"] = "oxygen"
        self.post = {
            "subject_id": 400602, "title": "葬送的芙莉莲",
            "cover_url": "https://lain.bgm.tv/pic/cover/l/13/c5/400602_ZI8Y9.jpg",
            "text": "番剧简介", "oxygen_token": "must-not-be-saved",
            "media_url": "https://unrelated.invalid/stream", "id": "post-7",
        }

    def test_bookmark_keeps_only_public_fields_and_uses_stable_subject_identity(self):
        ui = self.ui
        button = ui.favorite_button("anime", self.post)
        button.on_click(None)
        records = ui.store.favorite_records(ui._cache_scope())
        saved = next(record for record in records if record["kind"] == "anime")
        self.assertEqual(saved["payload"], {key: self.post[key] for key in
                         ("subject_id", "title", "cover_url", "text")})
        self.assertEqual(button.icon, ft.Icons.STAR_ROUNDED)
        self.assertTrue(app.LocalStore().has_favorite(ui._cache_scope(), saved["id"]))
        changed = {**self.post, "title": "新译名", "cover_url": ""}
        self.assertTrue(ui.is_favorite("anime", changed))
        ui.toggle_favorite("anime", changed)
        self.assertFalse(ui.is_favorite("anime", self.post))
        self.assertEqual(button.icon, ft.Icons.STAR_BORDER_ROUNDED)

    def test_switching_collection_tabs_updates_only_the_list_and_buttons(self):
        from jimi_oxygen import favorites
        view = favorites(self.ui, [], [ft.Text("已收藏的搜索")], replace=False)
        buttons = view.controls[0].content.controls
        with patch.object(self.ui.page, "update") as update:
            buttons[1].on_click(None)
            update.assert_called_once_with(view.controls[1], *buttons)
            buttons[1].on_click(None)
            self.assertEqual(update.call_count, 1)

    def test_anime_appears_in_my_favorites_and_survives_hydrogen_switch(self):
        ui = self.ui
        ui.toggle_favorite("anime", self.post)
        ui.open_favorites_page()
        body = ui._secondary_stack[-1]["body"]
        self.assertEqual(ui._oxygen_favorites_tab, 0)
        self.assertTrue(any(isinstance(c, ft.Text) and c.value == self.post["title"]
                            for c in fixtures.walk(body)))
        ui.store.settings["edition"] = "hydrogen"
        ui.open_favorites_page(replace=True)
        self.assertFalse(any(isinstance(c, ft.Text) and c.value == self.post["title"]
                             for c in fixtures.walk(ui._secondary_stack[-1]["body"])))
        self.assertTrue(ui.is_favorite("anime", self.post))
        ui.store.settings["edition"] = "oxygen"
        ui.open_favorites_page(replace=True)
        self.assertTrue(any(isinstance(c, ft.Text) and c.value == self.post["title"]
                            for c in fixtures.walk(ui._secondary_stack[-1]["body"])))

    def test_bookmark_opens_its_catalogue_title_with_sanitized_payload(self):
        ui = self.ui
        with patch("jimi_oxygen_feed.Feed.subject") as open_title, patch.object(ui, "call_api") as api:
            ui.open_favorite_detail({"kind": "anime", "payload": self.post})
        api.assert_not_called()
        expected = {key: self.post[key] for key in ("subject_id", "title", "cover_url", "text")}
        open_title.assert_called_once_with({**expected, "kind": "anime"})

    def test_bookmarked_chat_card_reopens_shared_episode(self):
        card = {"kind": "anime_subject", "subject_id": 400602, "episode_id": 59, "title": self.post["title"]}
        with patch("jimi_oxygen_feed.Feed.subject") as open_title:
            self.ui.open_favorite_detail({"kind": "message", "payload": {"message": {"type": "share", "share_data": card}}})
        self.assertEqual(open_title.call_args.args[0]["episode_id"], 59)

    def test_anime_bookmarks_respect_each_remote_switch(self):
        ui = self.ui
        before = ui.store.favorite_records(ui._cache_scope())
        for flag in ("favorites", "oxygen_favorites", "oxygen_anime"):
            with (self.subTest(flag=flag),
                  patch.object(ui, "feature_enabled", side_effect=lambda key: key != flag),
                  patch("jimi_oxygen_feed.Feed.subject") as page):
                # Decorators consult the same current feature snapshot.
                with patch.object(ui._feature_flags, "enabled", side_effect=lambda key: key != flag):
                    button = ui.favorite_button("anime", self.post)
                    self.assertFalse(button.visible)
                    ui.toggle_favorite("anime", self.post)
                    ui.open_favorite_detail({"kind": "anime", "payload": self.post})
                page.assert_not_called()
                self.assertEqual(ui.store.favorite_records(ui._cache_scope()), before)

    def test_invalid_subject_records_are_ignored_and_old_account_button_is_inert(self):
        ui = self.ui
        for subject in (True, 0, -1, "400602", 2147483648):
            with self.subTest(subject=subject):
                invalid = {**self.post, "subject_id": subject}
                self.assertFalse(ui.favorite_button("anime", invalid).visible)
                ui.toggle_favorite("anime", invalid)
                self.assertFalse(ui.is_favorite("anime", invalid))
        scope = ui._cache_scope()
        ui.store.set_favorite(scope, "malformed-anime", {
            "id": "malformed-anime", "kind": "anime",
            "payload": {"subject_id": True, "title": "损坏的旧收藏"},
        })
        ui.open_favorites_page()
        self.assertFalse(any(isinstance(c, ft.Text) and c.value == "损坏的旧收藏"
                             for c in fixtures.walk(ui._secondary_stack[-1]["body"])))
        button = ui.favorite_button("anime", self.post)
        ui.session["phone"] = "13911111111"
        button.on_click(None)
        self.assertFalse(ui.store.has_favorite(scope, ui._favorite_key("anime", self.post)))
        self.assertFalse(ui.store.favorite_records(ui._cache_scope()))


if __name__ == "__main__":
    unittest.main()
