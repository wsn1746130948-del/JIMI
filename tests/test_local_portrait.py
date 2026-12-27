"""Check the complete offline analysis against synthetic, already aggregated evidence."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from jimi_interest_catalog import LOCAL_APP_NAMES
from jimi_local_portrait import Evidence, analyze


class LocalPortraitTests(unittest.TestCase):
    reader = Evidence("app_weread", "微信读书", "study", installed=1/3)
    reader_genre = Evidence("app_ebook_reading", "电子书阅读", "study", installed=1/3)
    game = Evidence("game_genshin", "原神", "games", installed=1/3)
    game_genre = Evidence("game_open_world", "开放世界游戏", "games", installed=1/3)

    def test_same_installs_different_foreground_use_produces_different_profiles_offline(self):
        with TemporaryDirectory() as temp, patch("socket.socket.connect", side_effect=AssertionError("network I/O")):
            root = Path(temp)
            for primary, unused in [(self.reader, self.game), (self.game, self.reader)]:
                result = analyze(root, (replace(primary, usage=.75), unused))
                self.assertEqual(result.status, "ready")
                self.assertIn(primary.name, result.summary)
                self.assertNotIn(unused.name, result.summary)
                self.assertEqual([name for parent, name, score in result.themes], [primary.name])
                self.assertNotRegex(result.summary, "上午|下午|晚间|凌晨")
            self.assertEqual(list(root.iterdir()), [])

    def test_two_routines_change_recommendations_and_prefer_specific_names(self):
        # Native classification emits the app and its genre for the same use.
        rows = tuple(replace(row, usage=.6, periods=((period, .6),)) for row, period in (
            (self.reader, "morning"), (self.reader_genre, "morning"),
            (self.game, "evening"), (self.game_genre, "evening")))
        morning = analyze(None, rows, current_period="morning")
        evening = analyze(None, rows, current_period="evening")
        self.assertEqual(morning.summary, evening.summary)
        self.assertIn("上午使用微信读书", morning.summary)
        self.assertIn("晚间玩《原神》", morning.summary)
        self.assertEqual(morning.themes[0][1], "微信读书")
        self.assertEqual(evening.themes[0][1], "原神")
        self.assertEqual(morning.interests[0].periods, (("morning", .6),))
        self.assertEqual(evening.interests[0].usual_period, "evening")
        self.assertEqual(evening.interests[0].sources, ("app_usage",))
        self.assertEqual(evening.interests[0].stage, "developing")
        self.assertEqual(morning.matching_strength({"app_weread"}), 0)
        for result in (morning, evening):
            self.assertTrue(all(0 < score <= 1 for _, _, score in result.themes))
        self.assertEqual(analyze(None, tuple(reversed(rows)), current_period="morning"), morning)

    def test_period_records_work_without_daily_totals_and_ties_do_not_claim_a_preferred_time(self):
        balanced = replace(self.reader, periods=(("morning", .6), ("evening", .6)))
        result = analyze(None, (balanced,))
        self.assertIn("使用微信读书", result.summary)
        self.assertNotRegex(result.summary, "上午|晚间")
        one_period = analyze(None, (replace(self.reader, periods=(("afternoon", .4),)),))
        self.assertIn("下午使用微信读书", one_period.summary)

    def test_install_only_short_only_or_unknown_inputs_cannot_generate_a_profile(self):
        cases = ((self.reader, self.game), (replace(self.game, installed=0, short=True),),
                 (Evidence("pkg.unrecognised", "合成的私密标签", "study", usage=1),),
                 (Evidence("app_weread", "微信读书", "games", usage=1),),
                 (replace(self.reader, periods=(("invented_slot", 1),)),))
        with patch("jimi_local_portrait.portrait_affinities", side_effect=AssertionError("insufficient evidence")):
            for evidence in cases:
                with self.subTest(evidence=evidence):
                    result = analyze(None, evidence)
                    self.assertEqual(result.status, "insufficient")
                    self.assertFalse(result.themes)
                    self.assertNotIn("合成的私密标签", result.summary)

    def test_single_local_action_and_shared_interests_keep_their_origins(self):
        anime = Evidence("subject:123456", "合成作品", "anime", local_score=2, days=1, observations=1)
        interacted = analyze(None, (anime,))
        self.assertIn("主动关注过《合成作品》", interacted.summary)
        self.assertNotIn("持续", interacted.summary)
        self.assertIn("持续关注", analyze(None, (replace(anime, local_score=9, days=3, observations=4),)).summary)
        synced = analyze(None, (Evidence("anime_scifi", "ignored", "anime", shared_score=9),))
        self.assertIn("已同步", synced.summary)
        self.assertIn("科幻番剧", synced.summary)
        self.assertNotIn("使用", synced.summary)

    def test_same_category_different_topics_require_repeated_evidence_for_feature_matching(self):
        broad = Evidence("anime", "动漫", "anime", local_score=20, observations=8, days=4)
        scifi = Evidence("anime_scifi", "科幻番剧", "anime", local_score=14, observations=5, days=3)
        sports = Evidence("anime_sports", "体育番剧", "anime", local_score=13, observations=1, days=1)
        for established, new in ((scifi, sports), (replace(sports, observations=5, days=3),
                                                    replace(scifi, observations=1, days=1))):
            with self.subTest(established=established.slug):
                profile = analyze(None, (broad, established, new))
                interests = {item.slug: item for item in profile.interests}
                self.assertEqual(set(interests), {"anime_scifi", "anime_sports"})
                self.assertEqual(interests[established.slug].stage, "stable")
                self.assertEqual(interests[new.slug].stage, "developing")
                self.assertGreater(profile.matching_strength({established.slug}), .4)
                self.assertEqual(profile.matching_strength({new.slug}), 0)
                self.assertGreater(profile.matching_strength({new.slug}, stable_only=False), 0)
                self.assertEqual(profile.matching_strength({established.slug, new.slug}),
                                 profile.matching_strength({established.slug}))

    def test_two_sources_and_multiple_periods_do_not_double_count_same_activity(self):
        local = replace(self.game, local_score=11, observations=4, days=2,
                        usage=.6, periods=(("evening", .6),))
        primary = analyze(None, (local,), current_period="evening").interests[0]
        overlap = replace(local, shared_score=11, installed=1., periods=(
            ("evening", .6), ("evening", .6), ("morning", .2), ("external_timestamp", 1.)))
        repeated = analyze(None, (overlap, overlap), current_period="evening").interests
        self.assertEqual(len(repeated), 1)
        self.assertEqual(repeated[0].strength, primary.strength)
        self.assertEqual(repeated[0].relevance, primary.relevance)
        self.assertEqual(repeated[0].periods, (("morning", .2), ("evening", .6)))
        self.assertEqual(repeated[0].sources, ("jimi", "synced", "app_usage"))

    def test_recent_and_synced_interests_keep_their_evidence_boundaries(self):
        local = analyze(None, (replace(self.game, short=True), self.reader))
        self.assertEqual(local.status, "insufficient")
        self.assertEqual(local.interests[0].stage, "recent")
        self.assertEqual(local.interests[0].sources, ("recent_visit",))
        self.assertEqual(local.matching_strength({self.game.slug}), 0)
        synced = replace(self.game, installed=0, shared_score=10)
        self.assertEqual(analyze(None, (synced,)).interests[0].stage, "developing")
        self.assertEqual(analyze(None, (replace(synced, shared_stable=True),)).interests[0].stage, "stable")
        self.assertEqual(analyze(None, (replace(synced, shared_score=2, shared_stable=True),)).interests[0].stage,
                         "developing")

    def test_missing_model_does_not_produce_an_invented_analysis(self):
        with patch("jimi_personalization_model._model_directory", return_value=None):
            result = analyze(None, (replace(self.reader, usage=.6),))
        self.assertEqual(result.status, "unavailable")
        self.assertFalse(result.themes)

    def test_named_app_prompts_recommend_an_activity_appropriate_to_the_app(self):
        from jimi_personalization import _detail_questions

        for parent, name in LOCAL_APP_NAMES.values():
            with self.subTest(app=name):
                first, second = _detail_questions(parent, name, False)
                self.assertIn(name, first[1])
                self.assertIn(name, first[2])
                self.assertEqual(second[2], f"{name} 使用技巧")
        self.assertIn("书单", _detail_questions("study", "微信读书", False)[0][2])
        self.assertIn("歌单", _detail_questions("music", "QQ音乐", False)[0][2])
        self.assertIn("剪辑", _detail_questions("video", "CapCut", False)[0][2])
        # A public anime title can coincide with an app title.
        self.assertIn("后续", _detail_questions("anime", "微信读书", False)[0][1])

    def test_local_activities_have_relevant_questions_and_never_become_wire_keys(self):
        from jimi_interest_catalog import DETAIL_LABELS, LOCAL_APP_TOPICS
        from jimi_personalization import _ACTIVITY_QUESTIONS, _detail_questions

        for key, term in (("app_photo_editing", "照片"), ("app_podcasts", "播客"),
                          ("app_stargazing", "星图"), ("app_instrument_practice", "节拍器"),
                          ("app_ebook_reading", "书"), ("app_music_creation", "和弦"),
                          ("app_video_editing", "剪"), ("app_digital_drawing", "板绘"),
                          ("app_office_documents", "文档")):
            with self.subTest(activity=key):
                prompts = _detail_questions(*LOCAL_APP_TOPICS[key], False)
                self.assertEqual(prompts, _ACTIVITY_QUESTIONS[LOCAL_APP_TOPICS[key]])
                self.assertIn(term, prompts[0][1])
                self.assertIn(term, prompts[0][2])
                self.assertNotIn(key, DETAIL_LABELS)


if __name__ == "__main__":
    unittest.main()
