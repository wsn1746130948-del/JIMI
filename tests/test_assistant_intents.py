import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from jimi_assistant_intents import anime_signal, intent_candidates, public_interest_signal, text_signal


class AssistantIntentTests(unittest.TestCase):
    def test_same_work_recalls_different_followups_for_different_tasks(self):
        artifact = text_signal("原神圣遗物怎么配？")
        team = text_signal("原神怎么按已有角色配队？")
        lore = text_signal("原神的世界观是什么？")
        self.assertEqual({row.subject for row in (artifact, team, lore)}, {"game_genshin"})
        self.assertEqual([row.intent for row in (artifact, team, lore)], ["artifact", "team", "lore"])
        for signal, expected in ((artifact, "圣遗物"), (team, "配队"), (lore, "世界观")):
            candidates = intent_candidates(signal)
            self.assertEqual({row[1] for row in candidates}, {"原神"})
            self.assertTrue(all("原神" in question for question, *_ in candidates))
            self.assertIn(expected, candidates[0][0])

    def test_compare_links_two_recognised_works(self):
        signal = text_signal("帮我比较原神和星穹铁道哪个适合我")
        self.assertEqual(signal.intent, "compare")
        question, _, purpose, category = intent_candidates(signal)[0]
        self.assertEqual((purpose, category), ("compare", "games"))
        self.assertIn("原神", question)
        self.assertIn("星穹铁道", question)

    def test_recognised_failure_does_not_preserve_code_paths_or_module_names(self):
        sensitive = "我在Python运行时，D:\\私有资料\\内部模块.py 报错 ModuleNotFoundError: financial_secret"
        signal = text_signal(sensitive)
        self.assertEqual((signal.intent, signal.subject, signal.facet), ("debug", "tool_python", "module"))
        result = str((signal, intent_candidates(signal)))
        self.assertIn("Python", result)
        self.assertIn("依赖缺失", result)
        for private in ("私有资料", "内部模块", "financial_secret", "D:\\"):
            self.assertNotIn(private, result)

    def test_direct_quotation_rejection_and_unsupported_raw_title_are_ignored(self):
        for text in (
            "> 原神圣遗物怎么配", "不想再玩原神", "别推荐原神", "私有作品名怎么看", "我想散步",
        ):
            with self.subTest(text=text):
                self.assertIsNone(text_signal(text))

    def test_catalogue_title_tracks_positive_actions_without_reading_post_body(self):
        post = {"subject_id": 78912, "title": "测试番剧", "text": "隐藏账号 test-only"}
        primary = {}
        for action in ("open", "favorite", "watch", "share"):
            signal = anime_signal(post, action)
            self.assertEqual(signal.subject, "subject:78912")
            question, topic, purpose, category = intent_candidates(signal)[0]
            self.assertEqual((topic, category), ("测试番剧", "anime"))
            self.assertIn("测试番剧", question)
            self.assertNotIn("test-only", str((signal, question)))
            primary[action] = purpose
        self.assertEqual(primary, {"open": "overview", "favorite": "similar", "watch": "viewing", "share": "introduce"})

    def test_public_post_topic_does_not_ascribe_authors_task_to_reader(self):
        post = "这是我的编程笔记。我的账号 demo-only 运行 Python 报错 ModuleNotFoundError。"
        signal = public_interest_signal(post)
        self.assertEqual((signal.intent, signal.subject, signal.facet), ("public_interest", "tech_programming", ""))
        question = intent_candidates(signal)[0][0]
        self.assertIn("编程开发", question)
        for private in ("demo-only", "报错", "Python"):
            self.assertNotIn(private, question)
        self.assertIsNone(public_interest_signal("我运行 Python 报错 ModuleNotFoundError"))

    def test_passive_and_invalid_catalogue_signals_are_not_retained(self):
        self.assertIsNone(anime_signal({"subject_id": 78912, "title": "测试番剧"}, "dwell"))
        for post in (
            {"subject_id": True, "title": "测试番剧"},
            {"subject_id": 1, "title": "一行\n两行"},
            {"title": "没有目录编号"},
        ):
            self.assertIsNone(anime_signal(post, "favorite"))
        self.assertEqual(intent_candidates(None), ())

    def test_received_card_keeps_title_out_of_recommendations_without_blocking_playback(self):
        from jimi_oxygen_anime import favorite_payload
        from jimi_oxygen_feed import Feed, open_shared_anime

        ui = Mock(oxygen_active=True, feature_enabled=Mock(return_value=True))
        feed = SimpleNamespace(ui=ui, current=Mock(return_value=True), stop_inline=Mock(),
                               destination=Mock(), _anime_archive=None)
        feed.subject = lambda post: Feed.subject(feed, post)
        card = {"subject_id": 78912, "title": "联系人提供的原文本"}
        with patch("jimi_oxygen_feed._feed", return_value=feed), patch("jimi_personalization.record_anime") as record:
            open_shared_anime(ui, card)
            record.assert_not_called()
            opened = ui.page.run_task.call_args.args[2]
            self.assertEqual(opened["title"], card["title"])
            self.assertIsNone(anime_signal(favorite_payload(opened), "favorite"))

            feed._anime_archive = {78912: {"subject_id": 78912, "title": "公开目录标题"}}
            open_shared_anime(ui, card)
            record.assert_called_once_with(ui, feed._anime_archive[78912])
