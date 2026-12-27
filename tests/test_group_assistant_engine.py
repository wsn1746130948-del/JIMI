# 测试阅读说明：本文件覆盖“群助手介入、静默退出和名称注入”的回归场景。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Bounded background scheduling with fake callbacks, no network or storage."""
from __future__ import annotations

import json
from collections.abc import Sequence
import threading
import time
import unittest

from jimi_group_assistant import (
    AUTO_QUESTION_COST, EXPLICIT_QUESTION_COST, MAX_REPLY_CHARS,
    GroupAssistantEngine, conversation_system_prompt, parse_conversation_decision,
    parse_conversation_reply, parse_conversation_response,
    prepare_group_context,
)


class Calls:
    def __init__(self):
        self.values = []
        self.condition = threading.Condition()

    def __call__(self, group, ids, explicit):
        with self.condition:
            self.values.append((group, ids, explicit))
            self.condition.notify_all()

    def wait(self, count, timeout=2):
        with self.condition:
            return self.condition.wait_for(lambda: len(self.values) >= count, timeout)


class GroupAssistantEngineTests(unittest.TestCase):
    def engine(self, callback, **options):
        engine = GroupAssistantEngine(callback, **options)
        self.addCleanup(engine.close)
        return engine

    def test_auto_messages_merge_after_debounce_and_are_not_processed_early(self):
        calls = Calls()
        engine = self.engine(calls, debounce_seconds=.08, cooldown_seconds=0)
        for message in ("one", "two", "three"):
            self.assertTrue(engine.submit("group", message))
        self.assertFalse(calls.wait(1, .02))
        self.assertTrue(calls.wait(1))
        self.assertEqual(calls.values, [("group", ("one", "two", "three"), False)])

    def test_explicit_mentions_bypass_debounce_and_auto_cooldown(self):
        calls = Calls()
        engine = self.engine(calls, debounce_seconds=.02, cooldown_seconds=1)
        engine.submit("group", "auto-one")
        self.assertTrue(calls.wait(1))
        engine.submit("group", "auto-two")
        engine.submit("group", "mention", explicit=True)
        self.assertTrue(calls.wait(2, .5))
        self.assertEqual(calls.values[1], ("group", ("mention",), True))
        self.assertFalse(calls.wait(3, .03))
        engine.close()
        self.assertEqual(len(calls.values), 2)

    def test_explicit_events_run_individually_before_separate_32_message_auto_batches(self):
        calls, entered, release = Calls(), threading.Event(), threading.Event()

        def callback(group, ids, explicit):
            calls(group, ids, explicit)
            if ids == ("blocker",):
                entered.set()
                release.wait(3)

        engine = self.engine(callback, worker_count=1, debounce_seconds=.01,
                             cooldown_seconds=0)
        self.addCleanup(release.set)
        engine.submit("group", "blocker", True)
        self.assertTrue(entered.wait(1))
        automatic = tuple(f"auto-{index}" for index in range(40))
        for message in automatic:
            self.assertTrue(engine.submit("group", message))
        for message in ("explicit-1", "explicit-2", "explicit-3"):
            self.assertTrue(engine.submit("group", message, True))
        release.set()
        self.assertTrue(calls.wait(6))
        self.assertEqual(calls.values[1:4], [
            ("group", ("explicit-1",), True), ("group", ("explicit-2",), True),
            ("group", ("explicit-3",), True)])
        self.assertEqual(calls.values[4:], [
            ("group", automatic[:32], False), ("group", automatic[32:], False)])

    def test_different_groups_can_progress_while_each_group_has_only_one_request(self):
        calls, entered, release = Calls(), threading.Event(), threading.Event()

        def callback(group, ids, explicit):
            calls(group, ids, explicit)
            if group == "first" and ids == ("blocking",):
                entered.set()
                release.wait(3)

        engine = self.engine(callback, worker_count=2, debounce_seconds=0,
                             cooldown_seconds=0)
        self.addCleanup(release.set)
        engine.submit("first", "blocking", True)
        self.assertTrue(entered.wait(1))
        engine.submit("first", "next", True)
        engine.submit("second", "independent", True)
        self.assertTrue(calls.wait(2))
        self.assertEqual(calls.values[1], ("second", ("independent",), True))
        self.assertFalse(calls.wait(3, .02))
        release.set()
        self.assertTrue(calls.wait(3))
        self.assertEqual(calls.values[2], ("first", ("next",), True))

    def test_same_message_is_deduplicated_while_pending_inflight_and_complete(self):
        calls, entered, release = Calls(), threading.Event(), threading.Event()

        def callback(group, ids, explicit):
            calls(group, ids, explicit)
            entered.set()
            release.wait(3)

        engine = self.engine(callback, worker_count=1, debounce_seconds=.04,
                             cooldown_seconds=0)
        self.addCleanup(release.set)
        self.assertTrue(engine.submit("group", "same"))
        self.assertFalse(engine.submit("group", "same", True))
        self.assertTrue(entered.wait(1))
        self.assertFalse(engine.submit("group", "same", True))
        release.set()
        self.assertTrue(calls.wait(1))
        # The worker may still be finishing its callback, both states dedupe.
        self.assertFalse(engine.submit("group", "same"))
        engine.close()
        self.assertEqual(len(calls.values), 1)

    def test_auto_batches_respect_completion_cooldown(self):
        calls = Calls()
        engine = self.engine(calls, worker_count=1, debounce_seconds=0,
                             cooldown_seconds=.1)
        engine.submit("group", "first")
        self.assertTrue(calls.wait(1))
        engine.submit("group", "second")
        self.assertFalse(calls.wait(2, .025))
        self.assertTrue(calls.wait(2))
        self.assertEqual(calls.values[-1], ("group", ("second",), False))

    def test_callback_failures_and_error_hook_failures_do_not_kill_workers_or_retry(self):
        calls = Calls()

        def callback(group, ids, explicit):
            calls(group, ids, explicit)
            if ids == ("failure",):
                raise RuntimeError("fake provider failed")

        def on_error(group, error):
            raise ValueError("fake observer failed")

        engine = self.engine(callback, worker_count=1, debounce_seconds=0,
                             cooldown_seconds=0, on_error=on_error)
        engine.submit("group", "failure", True)
        self.assertTrue(calls.wait(1))
        self.assertFalse(engine.submit("group", "failure", True))
        self.assertTrue(engine.submit("group", "next", True))
        self.assertTrue(calls.wait(2))
        self.assertEqual([call[1] for call in calls.values], [("failure",), ("next",)])

    def test_pending_group_and_total_capacity_limits_reject_without_unbounded_work(self):
        calls, entered, release = Calls(), threading.Event(), threading.Event()

        def callback(group, ids, explicit):
            calls(group, ids, explicit)
            entered.set()
            release.wait(3)

        engine = self.engine(callback, worker_count=1, max_groups=2,
                             max_pending_per_group=2, max_pending_total=3,
                             debounce_seconds=0, cooldown_seconds=0)
        self.addCleanup(release.set)
        engine.submit("first", "blocking", True)
        self.assertTrue(entered.wait(1))
        self.assertTrue(engine.submit("first", "queued-1"))
        self.assertTrue(engine.submit("first", "queued-2"))
        self.assertFalse(engine.submit("first", "too-many"))
        self.assertTrue(engine.submit("second", "queued"))
        self.assertFalse(engine.submit("second", "total-overflow"))
        for index in range(1000):
            self.assertFalse(engine.submit("third", f"overflow-{index}"))
        engine.close(wait=False)
        release.set()
        engine.close()
        self.assertEqual(calls.values, [("first", ("blocking",), True)])

    def test_group_capacity_and_idle_reclamation_preserve_recent_dedup(self):
        calls = Calls()
        engine = self.engine(calls, worker_count=1, max_groups=1,
                             debounce_seconds=0, cooldown_seconds=0, idle_group_seconds=0)
        engine.submit("first", "same", True)
        self.assertTrue(calls.wait(1))
        # Synchronize completion before requesting idle-group reclamation.
        with engine._condition:
            self.assertTrue(engine._condition.wait_for(
                lambda: not engine._groups["first"].inflight, timeout=1))
        self.assertTrue(engine.submit("second", "same", True))
        self.assertTrue(calls.wait(2))
        self.assertFalse(engine.submit("first", "same", True))

    def test_group_capacity_rejects_a_new_group_while_the_only_slot_is_inflight(self):
        calls, entered, release = Calls(), threading.Event(), threading.Event()

        def callback(group, ids, explicit):
            calls(group, ids, explicit)
            entered.set()
            release.wait(3)

        engine = self.engine(callback, max_groups=1, worker_count=1)
        self.addCleanup(release.set)
        self.assertTrue(engine.submit("first", "blocking", True))
        self.assertTrue(entered.wait(1))
        self.assertFalse(engine.submit("second", "overflow", True))
        engine.close(wait=False)
        release.set()

    def test_recent_completed_dedup_is_bounded_and_durable_dedup_remains_the_callers_job(self):
        calls = Calls()
        engine = self.engine(calls, max_seen_messages=2, worker_count=1,
                             cooldown_seconds=0)
        for count, message in enumerate(("one", "two", "three"), 1):
            self.assertTrue(engine.submit("group", message, True))
            self.assertTrue(calls.wait(count))
            with engine._condition:
                self.assertTrue(engine._condition.wait_for(
                    lambda: not engine._groups["group"].inflight, timeout=1))
        self.assertFalse(engine.submit("group", "two", True))
        self.assertTrue(engine.submit("group", "one", True))
        self.assertTrue(calls.wait(4))

    def test_concurrent_submissions_of_the_same_message_schedule_exactly_one_callback(self):
        calls, gate, accepted = Calls(), threading.Event(), []
        engine = self.engine(calls, debounce_seconds=.04)

        def submit():
            gate.wait(2)
            accepted.append(engine.submit("group", "same"))

        threads = [threading.Thread(target=submit) for _ in range(20)]
        for thread in threads:
            thread.start()
        gate.set()
        for thread in threads:
            thread.join(2)
            self.assertFalse(thread.is_alive())
        self.assertEqual(sum(accepted), 1)
        self.assertTrue(calls.wait(1))
        engine.close()
        self.assertEqual(calls.values, [("group", ("same",), False)])

    def test_close_waits_for_inflight_and_never_starts_queued_work_after_return(self):
        calls, entered, release, closed = Calls(), threading.Event(), threading.Event(), threading.Event()

        def callback(group, ids, explicit):
            calls(group, ids, explicit)
            entered.set()
            release.wait(3)

        engine = self.engine(callback, worker_count=1)
        self.addCleanup(release.set)
        engine.submit("group", "inflight", True)
        self.assertTrue(entered.wait(1))
        engine.submit("group", "queued", True)
        closer = threading.Thread(target=lambda: (engine.close(), closed.set()))
        closer.start()
        self.assertFalse(closed.wait(.02))
        release.set()
        self.assertTrue(closed.wait(1))
        closer.join(1)
        self.assertFalse(engine.submit("other", "after-close", True))
        self.assertEqual(calls.values, [("group", ("inflight",), True)])
        engine.close()

    def test_explicit_cost_constants_and_invalid_inputs(self):
        self.assertEqual((AUTO_QUESTION_COST, EXPLICIT_QUESTION_COST), (3, 1))
        for options in ({"worker_count": 0}, {"worker_count": 33}, {"max_groups": True},
                        {"max_batch_size": 33}, {"max_pending_total": -1},
                        {"debounce_seconds": float("nan")}, {"cooldown_seconds": -1}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                GroupAssistantEngine(lambda *_: None, **options)
        engine = self.engine(lambda *_: None)
        for group, message, explicit in (("", "one", False), ("g", "", False),
                                         (" g", "one", False), ("g", "\x00", False),
                                         ("g", "one", 1), ("g", "a" * 129, False)):
            with self.subTest(group=group, message=message), self.assertRaises(ValueError):
                engine.submit(group, message, explicit)


class ConversationFormattingTests(unittest.TestCase):
    def test_context_is_recent_chronological_text_only_and_never_mutates_records(self):
        records = [
            {"sender": "member", "type": "text", "msg": "older"},
            {"sender": "__jimi_ai__", "msg": " assistant text "},
            {"type": "ai_typing", "msg": "typing"},
            {"type": "recalled", "msg": "recalled"},
            {"type": "image", "msg": "media"},
            {"type": "text", "msg": "failed", "_send_state": "failed"},
            {"type": "text", "msg": "pending", "send_state": "sending"},
            {"type": "text", "msg": " ", "status": {}},
            None, {"content": "newest"},
        ]
        before = json.dumps(records)
        self.assertEqual(prepare_group_context(records, max_messages=2), [
            {"role": "assistant", "content": "assistant text"},
            {"role": "user", "content": "newest"}])
        self.assertEqual(json.dumps(records), before)

    def test_context_character_budget_preserves_latest_available_messages(self):
        records = [{"msg": "older"}, {"msg": "abcdef"}, {"msg": "new"}]
        self.assertEqual(prepare_group_context(records, max_chars=7), [
            {"role": "user", "content": "abcd"}, {"role": "user", "content": "new"}])
        self.assertEqual(prepare_group_context(iter(records), max_messages=1), [
            {"role": "user", "content": "new"}])
        self.assertEqual(prepare_group_context([{"sender": "custom", "msg": "reply"}],
                                              assistant_id="custom")[0]["role"], "assistant")
        for value in (None, "text", {}, b"bytes"):
            with self.assertRaises(ValueError):
                prepare_group_context(value)
        for options in ({"max_messages": 0}, {"max_chars": True}, {"assistant_id": ""}):
            with self.assertRaises(ValueError):
                prepare_group_context([], **options)

    def test_failed_assistant_placeholders_are_not_answer_examples(self):
        records = [{"sender": "__jimi_ai__", "type": "text", "msg": "请求失败", "ai_failed": True},
                   {"sender": "__jimi_ai__", "type": "text", "msg": "回答取消", "ai_cancelled": True},
                   {"sender": "__jimi_ai__", "type": "text", "msg": "有效回答"},
                   {"sender": "member", "type": "text", "msg": "下一个问题"}]
        self.assertEqual(prepare_group_context(records), [
            {"role": "assistant", "content": "有效回答"}, {"role": "user", "content": "下一个问题"}])

    def test_explicit_mentions_accept_prose_without_relaxing_automatic_decisions(self):
        for reply in ("有效回答喵", "这是代码：\n```python\nprint('hello')\n```", "**解释**\n- 第一项"):
            self.assertEqual(parse_conversation_response(reply, explicit=True), (reply, False))
            with self.assertRaises(ValueError):
                parse_conversation_response(reply, explicit=False)
        for explicit in (False, True):
            self.assertEqual(parse_conversation_response('{"reply":null,"end_session":true}', explicit=explicit),
                             (None, True))
        for malformed in ('{"reply":""}', '{"reply":"hi","end_session":123}',
                          '{"reply":"truncated', '```json\n{"reply":"bad"',
                          'Here is the result: {"reply":"hi"}', '[]', 'null', '',
                          '\ud800', '\x00hidden', 'x' * (MAX_REPLY_CHARS + 1)):
            with self.subTest(reply=repr(malformed)[:60]), self.assertRaises(ValueError):
                parse_conversation_response(malformed, explicit=True)

    def test_large_sequence_reads_only_latest_twelve_valid_records_before_cutoff(self):
        class History(Sequence):
            def __init__(self):
                self.accesses = []

            def __len__(self):
                return 50000

            def __getitem__(self, index):
                if isinstance(index, slice):
                    raise AssertionError("Do not copy the full conversation")
                self.accesses.append(index)
                return {"sender": "fixture", "type": "text", "msg": f"message-{index}"}

        history = History()
        result = prepare_group_context(history, end_index=49950)
        self.assertEqual(history.accesses, list(range(49949, 49937, -1)))
        self.assertEqual([item["content"] for item in result],
                         [f"message-{index}" for index in range(49938, 49950)])
        history.accesses.clear()
        self.assertEqual(len(prepare_group_context(history)), 12)
        self.assertEqual(history.accesses, list(range(49999, 49987, -1)))

    def test_exclusive_cutoff_preserves_filtering_order_and_generic_iterable_boundary(self):
        records = [{"msg": "old"}, {"type": "image", "msg": "ignore"},
                   {"msg": "last valid"}, {"type": "recalled", "msg": "ignore"},
                   {"msg": "future message"}]
        expected = [{"role": "user", "content": "old"},
                    {"role": "user", "content": "last valid"}]
        for source in (records, tuple(records), iter(records)):
            self.assertEqual(prepare_group_context(source, end_index=4), expected)
        self.assertEqual(prepare_group_context(records, end_index=0), [])
        self.assertEqual(prepare_group_context(iter(records), end_index=0), [])
        self.assertEqual(prepare_group_context(records, end_index=500),
                         prepare_group_context(iter(records), end_index=500))
        reads = []

        def source():
            for index in range(10):
                reads.append(index)
                yield {"msg": str(index)}

        self.assertEqual([item["content"] for item in prepare_group_context(source(), end_index=3)],
                         ["0", "1", "2"])
        self.assertEqual(reads, [0, 1, 2])
        for end_index in (-1, True, 1.5, "3"):
            with self.assertRaises(ValueError):
                prepare_group_context(records, end_index=end_index)

    def test_prompt_requires_one_json_reply_and_distinguishes_automatic_from_mentions(self):
        auto = conversation_system_prompt("小基米")
        explicit = conversation_system_prompt("小基米", automatic=False)
        self.assertIn("自动接话", auto)
        self.assertIn("明确@", explicit)
        for prompt in (auto, explicit):
            self.assertIn('"reply":null', prompt)
            self.assertIn("JSON", prompt)
            self.assertIn("小基米", prompt)
            self.assertIn('"end_session":true', prompt)
            self.assertIn('"end_session":false', prompt)
            self.assertIn("普通无需插话不代表对话结束", prompt)
        for args in (("", True), ("a" * 129, True), ("助手", "yes")):
            with self.assertRaises(ValueError):
                conversation_system_prompt(*args)

    def test_only_complete_single_reply_json_or_fenced_json_is_accepted(self):
        for answer in ('{"reply":"你好"}', '  {"reply":"  你好  "}  ',
                       '```json\n{"reply":"你好"}\n```', '```\n{"reply":"你好"}\n```'):
            with self.subTest(answer=answer):
                self.assertEqual(parse_conversation_reply(answer), "你好")
        for answer in (None, 42, {}, "你好", "", "   ", "null", '[]',
                       '{"reply":null}', '{"reply":true}', '{"reply":1}',
                       '{"reply":""}', '{"reply":"  \\n"}', '{"reply":"x","other":1}',
                       '{"reply":"x","reply":"y"}', '{"reply":"x"} extra',
                       'before {"reply":"x"}', '```json {"reply":"x"}```',
                       '{"reply":"\\u0000"}', '{"reply":"\\ud800"}',
                       json.dumps({"reply": "x" * (MAX_REPLY_CHARS + 1)}),
                       "x" * (MAX_REPLY_CHARS * 12 + 257)):
            with self.subTest(answer=str(answer)[:50]):
                self.assertIsNone(parse_conversation_reply(answer))

    def test_decision_keeps_legacy_replies_and_distinguishes_silence_from_session_end(self):
        cases = [
            ('{"reply":"你好"}', ("你好", False)),
            ('{"reply":null}', (None, False)),
            ('{"reply":"你好","end_session":false}', ("你好", False)),
            ('{"reply":null,"end_session":false}', (None, False)),
            ('{"reply":"  再见  ","end_session":true}', ("再见", True)),
            ('{"reply":null,"end_session":true}', (None, True)),
            ('```json\n{"reply":null,"end_session":true}\n```', (None, True)),
        ]
        for answer, expected in cases:
            with self.subTest(answer=answer):
                self.assertEqual(parse_conversation_decision(answer), expected)
                self.assertEqual(parse_conversation_reply(answer), expected[0])

    def test_invalid_decisions_never_publish_text_or_end_the_session(self):
        cases = [None, "", "not JSON", '[{"reply":null,"end_session":true}]',
                 '{"end_session":true}', '{"reply":"x","end_session":1}',
                 '{"reply":"x","end_session":"true"}',
                 '{"reply":"x","end_session":null}',
                 '{"reply":"x","end_session":true,"other":0}',
                 '{"reply":"x","end_session":true,"end_session":false}',
                 '{"reply":null,"reply":"x","end_session":true}',
                 '{"reply":false,"end_session":true}',
                 '{"reply":" ","end_session":true}',
                 '{"reply":"\\u0000","end_session":true}',
                 '{"reply":"\\ud800","end_session":true}',
                 json.dumps({"reply": "x" * (MAX_REPLY_CHARS + 1), "end_session": True})]
        for answer in cases:
            with self.subTest(answer=str(answer)[:80]):
                self.assertEqual(parse_conversation_decision(answer), (None, False))
                self.assertIsNone(parse_conversation_reply(answer))


if __name__ == "__main__":
    unittest.main()
