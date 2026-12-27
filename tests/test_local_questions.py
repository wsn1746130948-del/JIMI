"""The private generation context, permissions and visible-slate lifecycle use synthetic accounts."""
import asyncio
from datetime import datetime
from pathlib import Path
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import jimi_local_questions as q
import jimi_personalization as p


def account():
    ui = SimpleNamespace(phone="fixture", session={"uid": "1"}, _cache_scope=lambda: "fixture",
                         store=SimpleNamespace(settings={}, save_settings=Mock()),
                         page=SimpleNamespace(run_task=Mock()), _queue_cache=Mock(), oxygen_active=True,
                         active_tab="search", feature_enabled=lambda _: True, _secondary_stack=[])
    p.set_consent(ui, True)
    ui._personal_interest.loaded = True
    ui.store.root = Path("unused-test-fixture")
    ui._oxygen_search = SimpleNamespace(_welcome_active=True, refresh_welcome=Mock(), messages=[], pending_question=None, shared=None,
                                        field=SimpleNamespace(value=""), composer=SimpleNamespace(attachments=[]))
    ui._search_suggestions = SimpleNamespace(_eligible=lambda: True, refresh_ranked=Mock())
    return ui, ui._personal_interest


class LocalQuestionTests(unittest.TestCase):
    def test_native_reply_normalizes_choice_and_text_before_ranking(self):
        from jimi_update_native import UpdateNative

        async def check():
            service = UpdateNative()
            samples = (
                ({"choice": 0, "text": "  新问题  "}, {"choice": 0, "text": "新问题"}),
                ({"choice": False, "text": "甲"}, {"choice": -1, "text": "甲"}),
                ({"choice": 1, "text": None}, {"choice": -1, "text": ""}),
                (None, {"choice": -1, "text": ""}),
            )
            for raw, expected in samples:
                with self.subTest(raw=raw), patch.object(UpdateNative, "_invoke_method", AsyncMock(return_value=raw)):
                    self.assertEqual(await service.rank_local_question(q.WEIGHTS, "话题", ["甲"], 42), expected)
        asyncio.run(check())

    def test_turn_respects_recent_break_and_uses_other_topics_for_secondary_cards(self):
        source = ("assistant", 5, (("本人发言", "我想换换脑子"),), ("王者荣耀", "吉他"))
        self.assertEqual(q._turn_snapshot(source, 1, 1), source)
        active = ("assistant", 5, (("本人发言", "游戏怎么玩"),), ("王者荣耀", "吉他"))
        self.assertEqual(q._turn_snapshot(active, 0, 1), active)
        self.assertEqual(q._turn_snapshot(active, 1, 1), ("assistant", 5, (), ("吉他",)))

    def test_empty_decodes_stop_after_two_calls_and_do_not_restart_on_repaint(self):
        async def run():
            ui, profile = account()
            bridge = SimpleNamespace(generate_local_question=AsyncMock(return_value=""))
            ui._app_icon_service = lambda: bridge
            redraw = Mock()
            ui.page.run_task.reset_mock()
            self.assertEqual(q.recommendation(ui, profile, "assistant", (), redraw, count=3), "")
            await ui.page.run_task.call_args.args[0]()
            self.assertEqual(bridge.generate_local_question.await_count, 2)
            self.assertFalse(profile.questions.working)
            self.assertEqual(q.recommendation(ui, profile, "assistant", (), redraw, count=3), "")
            self.assertEqual(ui.page.run_task.call_count, 1)
            redraw.assert_called_once_with(ui, "assistant")
        asyncio.run(run())

    def test_acknowledged_chat_refreshes_only_visible_suggestions_once_after_history_scan(self):
        from jimi_personalization_sync import Journal, chat_candidates

        async def run():
            ui, profile = account()
            ui._oxygen_search.pane = 1  # assistant welcome is on screen
            renders = []
            ui._oxygen_search.refresh_welcome.side_effect = lambda: renders.append(p.suggestions(ui, "assistant"))
            ui.store.history = []
            stamp = int((time.time() - 5 * 3600) * 1000)
            profile.journal = Journal("unused", "synthetic")
            state = {"snapshot": {"cursors": {}}}
            profile.journal._change = lambda action: action(state)
            rooms = {}
            for i, (target, words) in enumerate((("room-a", "篮球运球怎么练"), ("room-b", "练篮球基本功"))):
                row = dict(type="text", sender="fixture", id=f"{i+1:032x}", created_at=stamp+i, msg=words)
                identity = ("1", "friend", target, "fixture")
                room, t, identifier, _ = chat_candidates(*identity, [row])[0]
                state["snapshot"]["cursors"][room] = [t, identifier]
                rooms["chat:friend:" + target] = {"messages": [row]}
            ui.store.portrait_chat_keys = lambda _, after: sorted(rooms) if not after else []
            ui.store.read_cache = lambda _, name: rooms[name]
            self.assertNotIn("篮球", str(p.suggestions(ui, "assistant")))
            await p._scan_chat(ui, profile)
            self.assertFalse(profile.conversation_hints)
            self.assertEqual(len(renders), 1)
            self.assertIn("篮球", str(renders[0]))
            ui._search_suggestions.refresh_ranked.assert_not_called()
            await p._scan_chat(ui, profile)
            self.assertEqual(len(renders), 1)
            # Even a direct cache delivery, outside a scan, should repopulate
            # an empty in-memory context when all message cursors are acknowledged.
            q.forget(profile)
            await p._write_chat(ui, profile, profile.chat_revision, identity, [row])
            self.assertEqual(len(renders), 2)
            q.forget(profile)
            ui.active_tab = "mine"
            await p._scan_chat(ui, profile)
            self.assertEqual(len(renders), 2)
            ui._search_suggestions.refresh_ranked.assert_not_called()
        asyncio.run(run())

    def test_offline_yesterdays_own_chat_reaches_both_surfaces_as_specific_topic(self):
        from jimi_personalization_sync import Journal

        async def run():
            ui, profile = account()
            journal_state = {}
            profile.journal = Journal("unused", "synthetic")
            profile.journal._change = lambda action: action(journal_state)
            stamp = int((time.time() - 5 * 3600) * 1000)
            message = {"type": "text", "id": "f" * 32, "created_at": stamp,
                       "sender": "fixture", "msg": "篮球运球和投篮怎么练"}
            identity = ("1", "group", "testroom", "fixture")
            def hints():
                return [p.suggestions(ui, area) for area in ("search", "assistant")]
            def recent_details():
                return q.recent_conversation_details(ui, profile, time.time())
            for excluded in [dict(message, sender="another"), dict(message, reply_to="id"),
                             dict(message, quoted_message=True), dict(message, forwarded=True),
                             dict(message, id="pending"), dict(message, share_data=True),
                             dict(message, msg="验证码 123456，之后去打篮球")]:
                q.note_messages(profile, identity, [excluded], 0)
            q.note_messages(profile, ("2", *identity[1:]), [message], 0)
            self.assertFalse(recent_details())
            for _ in range(2):  # Simulate delivery followed by a history rescan, offline.
                await p._write_chat(ui, profile, profile.chat_revision, identity, [message])
                self.assertEqual(recent_details(), [("sports_basketball", stamp / 1000)])
                for choices in hints():
                    self.assertTrue(any("篮球" in text for text in choices), choices)
                    self.assertFalse(any("跑步" in text for text in choices), choices)
                    self.assertNotIn(message["msg"], str(choices))
            self.assertFalse(profile.questions.observations)
            self.assertNotIn("sports_basketball", str(journal_state))
            p._save_projection(ui, profile)
            self.assertNotIn("sports_basketball", str(ui._queue_cache.call_args))
            p._choice(ui)["use_model"] = False
            self.assertFalse(recent_details())
            self.assertNotIn("篮球", str(hints()))
            p._choice(ui)["use_model"] = True
            p._choice(ui)["chat"] = False
            self.assertFalse(recent_details())
            self.assertNotIn("篮球", str(hints()))
            p._choice(ui)["chat"] = True
            self.assertFalse(q.recent_conversation_details(ui, profile, stamp / 1000 + 86401))
            self.assertFalse(profile.questions.conversation_details)
            profile.cleared_through = stamp
            q.note_messages(profile, identity, [message], 0)
            self.assertFalse(recent_details())
        asyncio.run(run())

    def test_restore_only_own_recent_explicit_ai_topic_without_restoring_old_private_text(self):
        ui, profile = account()
        stamp = int(time.time()) - 6 * 3600
        def row(query, **overrides):
            return {"type": "ai", "query": query, "profile_owner": "1",
                    "created_at": datetime.fromtimestamp(stamp).isoformat(), **overrides}
        history = [row("篮球运球"), row("徒步旅行", profile_suggested_first=True),
                   row("游戏策略", profile_shared_first=True), row("古典音乐", profile_owner="2"),
                   row("烘焙面包", created_at=datetime.fromtimestamp(stamp - 86400).isoformat())]
        q.restore_questions(profile, history, "1", 0, allow_chat=False)
        self.assertFalse(profile.questions.conversation_details)
        q.restore_questions(profile, history, "1", 0, allow_chat=True)
        self.assertEqual(profile.questions.conversation_details, {"sports_basketball": stamp})
        self.assertFalse(profile.questions.observations)
        q.forget(profile, {"chat", "assistant"})
        self.assertFalse(profile.questions.conversation_details)
        q.restore_questions(profile, history, "1", stamp * 1000, allow_chat=True)
        self.assertFalse(profile.questions.conversation_details)

    def test_late_usage_events_support_the_current_question_on_both_surfaces(self):
        ui, profile = account()
        p._choice(ui).update(installed_apps=True, installed_read=True, app_usage=True)
        profile.installed_access = profile.usage_access = "granted"
        stamp = time.time() - 10
        utterance = "外语学习时总听不清英语连读"
        older, newer = int((stamp + 2) * 1000), int((stamp + 4) * 1000)
        activity = {"app_duolingo": older, "study_languages": older,
                    "game_honor_of_kings": newer, "game_moba": newer}
        for source, attribution in (("search", "主动搜索"), ("chat", "本人发言"), ("assistant", "本人提问")):
            q.forget(profile)
            q.note(profile, source, utterance, stamp)
            q.note_recent_apps(profile, activity)
            for area in ("search", "assistant"):
                snapshot = q._snapshot(ui, profile, area, ("王者荣耀", "外语学习"))
                self.assertEqual(snapshot[2], (("使用过", "多邻国"), (attribution, utterance)))
                prompt = q.prompt_for(snapshot, ())
                self.assertIn("连读", prompt)
                self.assertIn("多邻国", prompt)
                self.assertNotIn("王者荣耀", prompt)
                self.assertNotIn(utterance, q.prefix_for(snapshot, 2))
                self.assertFalse(q._acceptable(utterance + "？", snapshot))
                self.assertFalse(q._acceptable("王者荣耀适合练什么英雄？", snapshot))
                self.assertTrue(q._acceptable("英语连读的发音有什么练习方法？", snapshot))
        profile.usage_access = "denied"
        snapshot = q._snapshot(ui, profile, "assistant", ())
        self.assertEqual(snapshot[2], (("本人提问", utterance),))
        self.assertNotIn("多邻国", q.prompt_for(snapshot, ()))
        q.forget(profile, {"apps"})
        self.assertFalse(profile.questions.app_topics)

    def test_newer_unrelated_activity_takes_precedence_after_focus_window(self):
        ui, profile = account()
        p._choice(ui).update(installed_apps=True, installed_read=True, app_usage=True)
        profile.installed_access = profile.usage_access = "granted"
        now = time.time()
        q.note(profile, "chat", "这把总被对面打野抓", now - 1900)
        q.note_recent_apps(profile, {"app_weread": int((now - 5) * 1000)})
        snapshot = q._snapshot(ui, profile, "assistant", ("微信读书",))
        self.assertEqual(snapshot[2][-1], ("使用过", "微信读书"))
        self.assertFalse(q._direction(snapshot))
        self.assertNotIn("打野", q.prompt_for(snapshot, ()))

    def test_three_tags_from_one_app_visit_leave_room_for_other_recent_activities(self):
        ui, profile = account()
        p._choice(ui).update(installed_apps=True, installed_read=True, app_usage=True)
        profile.installed_access = profile.usage_access = "granted"
        stamp = int(time.time() * 1000) - 500
        q.note_recent_apps(profile, {"games": stamp, "game_moba": stamp, "game_honor_of_kings": stamp,
            "study": stamp - 500, "app_ebook_reading": stamp - 500, "app_weread": stamp - 500,
            "music": stamp - 1000, "app_bandlab": stamp - 1000, "private.package": stamp})
        clues = q._snapshot(ui, profile, "assistant", ())[2]
        self.assertEqual(clues, (("使用过", "BandLab"), ("使用过", "微信读书"), ("使用过", "王者荣耀")))
        # New single-session activity has no stable score yet. Both interfaces
        # must still be relevant before the first model decode finishes.
        for area in ("assistant", "search"):
            hints = p.suggestions(ui, area)
            self.assertTrue(any("微信读书" in text for text in hints), hints)
            self.assertTrue(any("BandLab" in text for text in hints), hints)
        profile.usage_access = "denied"
        self.assertFalse(q._snapshot(ui, profile, "assistant", ())[2])
        self.assertFalse(any("BandLab" in text for text in p.suggestions(ui, "search")))

    def test_empty_profile_can_fill_all_welcome_rows_without_a_second_worker(self):
        async def run():
            ui, profile = account()
            tasks = []
            ui.page.run_task = lambda fn, *args: tasks.append((fn, args))
            outputs = []
            async def complete(_path, _prompt, _seed, prefix):
                text = prefix + "探索的细节呢？"
                outputs.append(text)
                return text
            ui._app_icon_service = lambda: SimpleNamespace(generate_local_question=complete)
            p.begin_suggestion_visit(ui, "assistant")
            provisional = p.suggestions(ui, "assistant")
            self.assertEqual(p.suggestions(ui, "assistant"), provisional)
            workers = [fn for fn, _ in tasks if fn.__name__ == "generate"]
            self.assertEqual(len(workers), 1)
            tasks.clear()
            await workers[0]()
            self.assertEqual(len(outputs), 3)
            self.assertEqual(len(set(outputs)), 3)
            self.assertEqual(p.suggestions(ui, "assistant"), tuple(outputs))
            p.remember_suggestions(ui, "assistant", outputs)
            self.assertFalse(tasks)
            self.assertFalse(profile.questions.observations)
        asyncio.run(run())

    def test_native_question_may_end_at_a_line_or_chinese_full_stop(self):
        turn = ("assistant", 1, (("本人发言", "这把总被对面打野抓"),), ("游戏",))
        self.assertEqual(q._acceptable("怎么避免被对面打野抓。", turn), "怎么避免被对面打野抓？")
        self.assertEqual(q._acceptable("怎么避免被对面打野抓", turn), "怎么避免被对面打野抓？")
        self.assertFalse(q._acceptable("对面打野经常抓。", turn))

    def test_cold_start_history_uses_uid_timestamp_and_first_authored_turn(self):
        ui, profile = account()
        ui.store.settings["uid"] = "1"
        self.assertEqual(p.history_owner(ui.store.settings, "fixture", "search"), "1")
        self.assertEqual(p.history_owner(ui.store.settings, "unrelated", "search"), "")
        p._choice(ui)["chat"] = False
        self.assertEqual(p.history_owner(ui.store.settings, "fixture", "ai"), "")
        stamp = int(time.time()) - 300
        def row(kind, query, **kwargs):
            return {"type": kind, "query": query, "created_at": datetime.fromtimestamp(stamp).isoformat(),
                    "profile_owner": "1", **kwargs}
        history = [row("search", "找通勤歌单"), row("ai", "想看电影"), row("ai", "分享的帖子", profile_shared_first=True),
                   row("ai", "由推荐生成", profile_suggested_first=True), row("search", "其他账号", profile_owner="2")]
        q.restore_questions(profile, history, "1", 0, allow_chat=False)
        self.assertEqual([t for _, _, t in profile.questions.observations], ["找通勤歌单"])
        q.restore_questions(profile, history, "1", 0, allow_chat=True)
        self.assertEqual({t for _, _, t in profile.questions.observations}, {"找通勤歌单", "想看电影"})
        q.forget(profile)
        q.restore_questions(profile, history, "1", stamp * 1000, allow_chat=True)
        self.assertFalse(profile.questions.observations)

    def test_same_game_different_latest_intent_and_no_inferred_mood(self):
        ui, profile = account()
        p._choice(ui).update(installed_apps=True, installed_read=True, app_usage=True)
        profile.installed_access = profile.usage_access = "granted"
        stamp = time.time() - 2
        q.note_recent_apps(profile, {"game_honor_of_kings": int(stamp * 1000), "com.private": 99})
        alone = q._snapshot(ui, profile, "assistant", ())
        self.assertEqual(alone[2], (("使用过", "王者荣耀"),))
        self.assertEqual(q._acceptable("王者荣耀连败后心情不好怎么办？", alone), "")
        q.note(profile, "chat", "这把总被对面打野抓", stamp + .5)
        attack = q._snapshot(ui, profile, "assistant", ())
        self.assertEqual(q._direction(attack), "gank")
        self.assertTrue(q._acceptable("对线时怎么看小地图提前防抓？", attack))
        q.note(profile, "chat", "今天不想打了，想换换脑子", stamp + 1)
        rest = q._snapshot(ui, profile, "assistant", ())
        self.assertEqual(q._direction(rest), "break")
        self.assertEqual(q._acceptable("想放松的话能玩哪些游戏？", rest), "")
        self.assertTrue(q._acceptable("我可以怎么安排十分钟的休息？", rest))
        self.assertIn("games", q.excluded_categories(profile))
        q.note(profile, "search", "通勤歌单", stamp + 1.5)
        self.assertEqual(q._direction(q._snapshot(ui, profile, "search", ())), "music")
        self.assertFalse(q.excluded_categories(profile))
        profile.usage_access = "denied"
        self.assertNotIn("使用过", str(q._snapshot(ui, profile, "assistant", ())))

    def test_generated_cards_remain_about_latest_task_and_validate_new_words(self):
        listening = ("assistant", 1, (("主动搜索", "英文听力总听不清连读"),), ("游戏", "团队竞技"))
        self.assertNotIn("游戏", q.prompt_for(listening, ("王者荣耀怎么玩？",)))
        self.assertFalse(q._acceptable("有哪些新游戏值得玩？", listening))
        self.assertEqual(q._acceptable("听不清英语连读时，应该怎么练习才能提高听力水平呢？", listening),
                         "听不清英语连读时，应该怎么练习才能提高听力水平呢？")
        stars = ("search", 2, (("使用过", "天文观测"),), ("游戏",))
        self.assertFalse(q._acceptable("在城市里观星，有哪些适合初学者的船只？", stars))
        self.assertEqual(q._acceptable("在城市里观星，有哪些适合初学者的望远镜？", stars),
                         "在城市里观星，有哪些适合初学者的望远镜？")
        self.assertFalse(q._acceptable("在城市里观星，有哪些适合初学者的望远镜？".replace("望远镜", "验证码1234567"), stars))

    def test_only_recent_confirmed_own_plain_messages_are_local_context(self):
        ui, profile = account()
        stamp = int(time.time() * 1000) - 3000
        m = {"type": "text", "sender": "fixture", "msg": "排练摇滚吉他", "created_at": stamp, "id": "a" * 32}
        rows = [m, dict(m, sender="other", msg="他人的原话"), dict(m, quoted_message="x", msg="引用"),
                dict(m, id="local", msg="草稿"), dict(m, msg="验证码 123456"), dict(m, created_at=stamp - 99)]
        identity = ("1", "friend", "peer", "fixture")
        q.note_messages(profile, identity, rows, stamp - 2)
        q.note_messages(profile, identity, rows, stamp - 2)
        q.note_messages(profile, ("1", "encrypted", "room", "fixture"), [dict(m, msg="密聊")], 0)
        self.assertEqual([t for _, _, t in profile.questions.observations], ["排练摇滚吉他"])
        p._save_projection(ui, profile)
        self.assertNotIn("排练", str(ui._queue_cache.call_args))
        q.forget(profile, {"chat", "assistant"})
        self.assertFalse(profile.questions.observations)
        q.note_messages(profile, identity, [m], stamp)
        self.assertFalse(profile.questions.observations)

    def test_ai_answer_defaults_to_stable_public_labels_and_honors_opt_out(self):
        ui, profile = account()
        stamp = time.time()
        profile.entries = {"anime_scifi": [17, stamp, 3, 0, 5], "games": [10, stamp, 1, 0, 1]}
        profile.shared = {"music": (12, stamp), "app_qq_music": (20, stamp)}
        profile.shared_active.update(profile.shared)
        q.note(profile, "chat", "无关的私人文字")
        self.assertTrue(p.ai_context_enabled(ui))
        context = p.ai_preference_context(ui)
        self.assertIn("科幻番剧", context)
        self.assertIn("音乐", context)
        for hidden in ("游戏", "QQ", "私人", "app_"):
            self.assertNotIn(hidden, context)
        p.set_ai_context(ui, False)
        self.assertEqual(p.ai_preference_context(ui), "")
        ui.store.root = None
        p.set_consent(ui, False)
        p.set_consent(ui, True)
        self.assertFalse(p.ai_context_enabled(ui))

    def test_ai_switch_is_scoped_even_before_enhanced_consent(self):
        ui, _ = account()
        ui.store.settings.clear()
        self.assertIsNone(p.consent(ui))
        self.assertTrue(p.ai_context_enabled(ui))
        p.set_ai_context(ui, False)
        self.assertFalse(p.ai_context_enabled(ui))
        self.assertIsNone(p.consent(ui))
        ui.session = {"uid": "2"}
        self.assertTrue(p.ai_context_enabled(ui))
        ui.session = {"uid": "1"}
        self.assertFalse(p.ai_context_enabled(ui))
        p.set_ai_context(ui, True)
        self.assertTrue(p.ai_context_enabled(ui))
        self.assertIsNone(p.consent(ui))
        ui.session = {}
        self.assertFalse(p.ai_context_enabled(ui))

    def test_ranked_fallback_uses_selected_index_and_drops_revoked_inflight_data(self):
        async def run():
            ui, profile = account()
            q.note(profile, "search", "咖啡")
            choices = ("浅烘咖啡豆怎么选？", "咖啡烘焙的温度怎么选？", "咖啡豆的香气从哪里来？")
            queue = []
            ui.page.run_task = lambda f, *args: queue.append((f, args))
            bridge = SimpleNamespace(rank_local_question=AsyncMock(return_value={"choice": 2, "text": "当然可以。"}))
            ui._app_icon_service = lambda: bridge
            redraw = Mock()
            def get():
                return q.recommendation(ui, profile, "search", ("咖啡",), redraw, ranked=choices)
            self.assertEqual(get(), "")
            f, args = queue.pop()
            await f(*args)
            self.assertEqual(get(), choices[2])
            self.assertEqual(bridge.rank_local_question.await_args.args[2], list(choices))
            with patch.object(q, "_fresh_choices", side_effect=AssertionError("重复筛选已生成的候选")):
                self.assertEqual(q.recommendation(ui, profile, "search", ("咖啡",), redraw,
                                                  ranked=choices[::-1]), choices[2])
            self.assertFalse(queue)
            p.begin_suggestion_visit(ui, "search")
            self.assertEqual(get(), "")

            async def revoke(*_args):
                q.forget(profile)
                return {"choice": 1, "text": "哪种咖啡豆烘焙后更香？"}
            bridge.rank_local_question.side_effect = revoke
            f, args = queue.pop()
            await f(*args)
            self.assertFalse(profile.questions.results)
            self.assertFalse(profile.questions.observations)
        asyncio.run(run())

    def test_real_semantic_encoder_prioritizes_the_detail_independent_of_position(self):
        chosen = "咖啡烘焙的温度怎么选？"
        pool = ["浅烘咖啡豆怎么选？", chosen, "咖啡豆的香气从哪里来？"]
        snapshot = ("assistant", 1, (("本人发言", "我想知道咖啡烘焙温度怎么选"),), ("咖啡",))
        self.assertEqual(q._focus_choices(None, snapshot, pool), (chosen,))
        self.assertEqual(q._focus_choices(None, snapshot, pool[::-1]), (chosen,))
        self.assertFalse(q._keeps_detail(None, snapshot, "咖啡里有哪些值得发现的秘密？", chosen))

    def test_short_city_can_rank_a_local_post_without_replacing_home(self):
        from jimi_oxygen_feed import _interest_order
        ui, profile = account()
        profile.city = ("成都", "", 0, 1)
        p.record_weather(ui, "杭州")
        self.assertEqual(p.local_city(ui), "成都")
        self.assertEqual(p.local_discovery_city(ui), "杭州")
        rows = [{"title": "其他帖子"}, {"title": "周末漫步", "city": "杭州"}]
        self.assertIs(_interest_order(ui, rows)[0], rows[1])
        p.set_source_consent(ui, "weather", False)
        self.assertEqual(p.local_discovery_city(ui), "")

    def test_generated_question_is_visible_and_stale_reply_is_discarded(self):
        async def run():
            ui, profile = account()
            q.note(profile, "search", "观鸟时怎样辨认候鸟迁徙路线")
            bridge = SimpleNamespace(generate_local_question=AsyncMock(return_value="哪些候鸟会沿同一条路线迁徙？"))
            ui._app_icon_service = lambda: bridge
            queue = []
            ui.page.run_task = lambda func, *args: queue.append((func, args))
            redraw = Mock()
            self.assertFalse(q.recommendation(ui, profile, "assistant", ("观鸟",), redraw))
            func, args = queue.pop()
            await func(*args)
            self.assertIn("迁徙", q.recommendation(ui, profile, "assistant", ("观鸟",), redraw))
            self.assertFalse(queue)
            self.assertEqual(bridge.generate_local_question.await_args.args[0], q.WEIGHTS)
            self.assertIn("观鸟", bridge.generate_local_question.await_args.args[1])
            p.begin_suggestion_visit(ui, "assistant")
            q.recommendation(ui, profile, "assistant", ("观鸟",), redraw)
            func, args = queue.pop()
            ui.session = {"uid": "other"}
            await func(*args)
            self.assertEqual(bridge.generate_local_question.await_count, 1)
            self.assertEqual(redraw.call_count, 1)
        asyncio.run(run())
