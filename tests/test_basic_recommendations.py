"""Basic Oxygen personalization uses explicit public favorites from one account only."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import jimi_personalization as p


class BasicRecommendationsTests(unittest.TestCase):
    def test_basic_welcome_changes_on_entry_and_stays_stable_during_paint(self):
        ui = self.ui
        rows = []
        for _ in range(4):
            p.begin_suggestion_visit(ui, "assistant")
            current = p.suggestions(ui, "assistant")
            self.assertEqual(current, p.suggestions(ui, "assistant"))
            rows.append(current)
        self.assertEqual(len(set(rows)), 4)
        self.assertFalse(hasattr(ui, "_personal_interest"))
        ui.page.run_task.assert_not_called()

    def setUp(self):
        self.ui = SimpleNamespace(phone="fixture", session={"uid": "16"}, oxygen_active=True,
                                  store=SimpleNamespace(settings={}, save_settings=Mock()),
                                  _cache_scope=lambda: "server+phone", feature_enabled=lambda key: True,
                                  page=SimpleNamespace(run_task=Mock()), _queue_cache=Mock())

    def bookmark(self, pid, saved=True):
        p.record_public_bookmark(self.ui, {"id": pid, "kind": "text",
            "text": "编程 Python 独一无二的测试原文"}, saved)

    def test_basic_default_is_local_and_excludes_private_inputs(self):
        ui = self.ui
        self.assertTrue(p.basic_enabled(ui))
        self.assertIsNone(p.consent(ui))
        for source in ("search", "assistant", "message"):
            p.record_text(ui, source, "编程 Python 独一无二的测试原文")
        self.assertFalse(p.recommendation_interests(ui))
        self.bookmark(1)
        self.assertFalse(p.basic_public_labels(ui))
        self.assertEqual(p.ai_preference_context(ui), "")
        self.assertTrue(any("编程" in text for text in p.suggestions(ui, "assistant")))
        self.bookmark(1)
        self.assertFalse(p.basic_public_labels(ui))
        self.bookmark(2)
        self.assertIn("tech_programming", p.basic_public_labels(ui))
        prompt = p.ai_preference_context(ui)
        self.assertIn("编程", prompt)
        self.assertNotIn("独一无二", prompt)
        p.set_ai_context(ui, False)
        self.assertEqual(p.ai_preference_context(ui), "")
        self.assertTrue(p.suggestions(ui, "assistant"))
        self.assertNotIn("独一无二", str(ui.store.settings))
        self.assertFalse(hasattr(ui, "_personal_interest"))
        ui.page.run_task.assert_not_called()
        self.bookmark(2, False)
        self.assertFalse(p.basic_public_labels(ui))
        ui.session = {"uid": "17"}
        self.assertFalse(p.recommendation_interests(ui))
        self.assertIsNone(p.consent(ui))

    def test_choices_survive_enhanced_transitions_and_failed_save(self):
        ui = self.ui
        self.bookmark(1)
        p.set_consent(ui, True)
        p.set_consent(ui, False)
        self.assertTrue(p.recommendation_interests(ui))
        p.set_basic_enabled(ui, False)
        self.bookmark(1, False)
        self.bookmark(2)
        p.set_account_preference(ui, "ai_context", False)
        p.set_consent(ui, True)
        self.assertTrue(p.consent(ui))
        self.assertFalse(p.basic_enabled(ui))
        p.set_consent(ui, False)
        self.assertFalse(p._choice(ui)["ai_context"])
        self.assertEqual(p.suggestions(ui, "search"), ())
        ui.store.save_settings.side_effect = OSError("test")
        with self.assertRaises(OSError):
            p.set_basic_enabled(ui, True)
        self.assertFalse(p.basic_enabled(ui))
        ui.store.save_settings.side_effect = None
        p.set_basic_enabled(ui, True)
        self.assertFalse(p.recommendation_interests(ui))

    def test_unknown_anime_name_is_not_a_label_or_saved_text(self):
        for sid in (999011, 999012):
            p.record_public_bookmark(self.ui, {"kind": "anime", "subject_id": sid,
                "title": "未收录的测试标题", "genres": ["科幻"]}, True)
        self.assertEqual(p.basic_public_labels(self.ui), ("anime_scifi", "anime"))
        self.assertNotIn("未收录", str(self.ui.store.settings))
        p.clear_profile(self.ui)
        self.assertFalse(p.recommendation_interests(self.ui))

    def test_public_labels_validation_bound_and_guest(self):
        for pid in range(1, 40):
            self.bookmark(pid)
        bookmarks = p._choice(self.ui)["basic_bookmarks"]
        self.assertEqual(len(bookmarks), 32)
        self.assertNotIn("post:1", bookmarks)
        self.ui.session = {}
        self.assertFalse(p.basic_enabled(self.ui))
        self.assertFalse(p.suggestions(self.ui, "search"))
        p.set_account_preference(self.ui, "ai_context", True)
        self.assertEqual(len(self.ui.store.settings[p._SETTING]), 1)
