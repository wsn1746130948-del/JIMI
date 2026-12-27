"""Exercise paging, stale responses and redaction without an Android or Flet host."""
import unittest

from jimi_animeko import favorite_payload
from jimi_feed_search import SearchState, native_matches


class SearchStateTests(unittest.TestCase):
    def test_duplicate_submit_and_stale_page_do_not_finish_the_new_request(self):
        state = SearchState()
        old = state.begin(" first ")
        self.assertTrue(state.start_page(old))
        state.catalog_running = True
        self.assertIsNone(state.begin("first"))
        current = state.begin("second")
        self.assertTrue(state.catalog_running)
        self.assertTrue(state.start_page(current))
        self.assertFalse(state.start_page(current))
        state.accept_page(old, {"items": [{"id": "1"}], "next_cursor": "old"})
        state.accept_catalog(old, [{"subject_id": 42}])
        state.finish_page(old, "late failure")
        self.assertEqual((state.busy, state.cursor, state.post_error), (True, None, ""))
        self.assertFalse(state.catalog or state.posts)
        state.finish_page(current)
        state.catalog_running = False
        self.assertIsNone(state.begin(" second ", automatic=True))
        self.assertNotEqual(state.begin("second"), current)

    def test_post_and_catalog_order_independent_and_retry_preserves_page(self):
        for catalog_first in (False, True):
            state = SearchState()
            key = state.begin("series")
            state.start_page(key)
            item = {"subject_id": 71, "text": "catalog", "score": 8.5}
            if catalog_first:
                state.accept_catalog(key, [item])
            anime = {"id": 2, "kind": "anime", "subject_id": 71, "title": "post"}
            state.accept_page(key, {"items": [None, {"id": 1}, anime], "next_cursor": "more"})
            state.finish_page(key)
            if not catalog_first:
                state.accept_catalog(key, [item])
            state.start_page(key)
            with self.assertRaises(ValueError):
                state.accept_page(key, {"items": None})
            state.finish_page(key, "offline")
            self.assertEqual(state.cursor, "more")
            state.start_page(key)
            self.assertEqual(state.post_error, "")
            state.accept_page(key, {"items": [dict(anime, id=3), {"id": 1}, {"id": 4}]})
            self.assertEqual(list(state.posts), ["1", "2", "4"])
            merged = state.merged_anime(state.posts["2"].anime)
            self.assertEqual((merged["title"], merged["text"], merged["score"]), ("post", "catalog", 8.5))
            self.assertEqual(state.anime_posts, {71})

    def test_only_current_native_catalog_can_grant_automatic_display(self):
        state = SearchState()
        key = state.begin("a")
        row = {"subject_id": 8, "nsfw": True, "requires_reveal": False, "title": "test"}
        post = favorite_payload(row)
        self.assertNotIn("requires_reveal", post)
        self.assertIsNone(state.merged_anime(post))
        state.accept_catalog(key, native_matches([row]))
        self.assertFalse(state.masked(post))
        state.accept_catalog(key, native_matches([dict(row, requires_reveal=True), row]))
        self.assertTrue(state.masked(post))
        state.revealed.add(8)
        self.assertFalse(state.masked(post))
        state.begin("b")
        self.assertTrue(state.masked(post))
        self.assertIsNone(state.merged_anime(post))

    def test_bad_subject_cannot_fall_through_to_unmasked_post(self):
        state = SearchState()
        key = state.begin("invalid")
        state.accept_page(key, {"items": [
            {"id": 1, "kind": "anime", "subject_id": [], "nsfw": True},
            {"id": 2, "kind": "anime", "subject_id": True},
            {"id": "3", "title": "ordinary"},
        ]})
        self.assertEqual(list(state.posts), ["3"])
