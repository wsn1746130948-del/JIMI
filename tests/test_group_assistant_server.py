"""Group AI routes/worker use only memory DBs, fake queues, and fake inference."""
import copy
import json
import unittest
from unittest.mock import Mock, patch

import jimi_ai
from test_ai_provider_server import isolated_server, profile


class GroupAssistantServerTests(unittest.TestCase):
    def setUp(self):
        self.s, self.files, self.db, self.client = isolated_server()
        self.queue = self.s["_GROUP_ASSISTANT_ENGINE"].submit
        self.s["save_ai_service_profile"](profile())
        self.s["publish_ai_service"]("deepseek")
        self.inference = Mock(return_value=("回答喵", "fixture"))
        self.s["run_configured_ai_chat"] = self.inference
        forbidden = patch("urllib.request.urlopen", side_effect=AssertionError("no production network"))
        forbidden.start()
        self.addCleanup(forbidden.stop)

    def settings(self, **changes):
        return self.client.post("/api/set_group_ai_settings", json={"phone": "fixture", "group_id": "group", **changes})

    def plus(self):
        self.s["set_user_plus"]("fixture", True, 3600)

    def chat(self):
        self.plus()
        self.assertEqual(self.settings(ai_mode="chat").status_code, 200)

    def send(self, text="@小基米 问题", sender="friend", **extra):
        return self.client.post("/api/send_msg", json={"sender": sender, "receiver": "group", "target_type": "group",
            "msg": text, "client_message_id": extra.pop("client_message_id", ""), **extra})

    def process(self, response, explicit=True):
        return self.s["run_group_assistant"]("group", (response.json["message"]["id"],), explicit)

    def usage(self):
        account = self.s["load_plus_store"]()["users"].get("fixture", {})
        return next(reversed(account.get("group_usage", {}).values()), {"units": 0, "trial_units": 0, "events": {}})

    def test_defaults_dynamic_name_and_owner_only_validation(self):
        summary = self.client.post("/api/group_info", json={"phone": "friend", "group_id": "group"}).json["group"]
        self.assertEqual((summary["ai_name"], summary["ai_mode"], summary["ai_chat_active"], summary["ai_managed"]),
                         ("小基米", "single", False, True))
        denied = self.client.post("/api/set_group_ai_settings", json={"phone": "friend", "group_id": "group", "ai_name": "猫"})
        self.assertEqual(denied.status_code, 403)
        for name in ("", "@猫", "猫\n", "猫\x00", "猫" * 21, 12):
            self.assertEqual(self.settings(ai_name=name).status_code, 400)
        self.assertEqual(self.settings(ai_mode="invalid").status_code, 400)
        result = self.settings(ai_name="小粉猫").json["group"]
        self.assertEqual(result["ai_member"]["nickname"], "小粉猫")
        sent = self.send("@小粉猫 你好")
        self.process(sent)
        messages = self.client.post("/api/get_msg", json={"p1": "friend", "p2": "group", "target_type": "group"}).json["messages"]
        self.assertEqual(messages[-1]["sender_name"], "小粉猫")
        self.assertIn("小粉猫", self.inference.call_args.args[0])

    def test_chat_requires_live_plus_and_first_mention_wakes_it(self):
        denied = self.settings(ai_mode="chat")
        self.assertEqual((denied.status_code, denied.json["code"], denied.json["msg"]),
                         (403, "PLUS_REQUIRED", "该功能仅限plus用户"))
        self.chat()
        self.send("普通群聊")
        self.queue.assert_not_called()
        sent = self.send("唤醒", mentions=["__jimi_ai__"])
        self.assertEqual(sent.json["message"]["mentions"], ["__jimi_ai__"])
        self.assertTrue(self.db["groups"]["group"]["ai_chat_active"])
        self.queue.assert_called_once_with("group", sent.json["message"]["id"], True)
        ordinary = self.send("大家一起聊天")
        self.queue.assert_called_with("group", ordinary.json["message"]["id"], False)

    def test_single_only_explicit_and_success_duplicate_does_not_resubmit(self):
        self.send("普通群聊")
        self.queue.assert_not_called()
        sent = self.send(client_message_id="one-send")
        again = self.send(client_message_id="one-send")
        self.assertEqual(sent.json["message"]["id"], again.json["message"]["id"])
        self.assertTrue(again.json["group_ai_handled"])
        self.assertEqual(self.queue.call_count, 1)
        self.process(sent)
        self.process(sent)
        self.assertEqual(self.inference.call_count, 1)
        self.assertEqual(self.usage()["units"], 1)

    def test_moderation_rejection_and_queue_failure_preserve_chat_semantics(self):
        self.s["moderate_chat_message"].return_value = {"status": "error", "msg": "违禁"}
        self.assertEqual(self.send().status_code, 403)
        self.queue.assert_not_called()
        self.assertFalse(self.db["chats"].get("group:group"))
        self.s["moderate_chat_message"].return_value = None
        self.queue.side_effect = RuntimeError("queue stopped")
        self.assertEqual(self.send().json["status"], "success")
        self.assertEqual(len(self.db["chats"]["group:group"]), 1)

    def test_explicit_typing_feedback_and_no_db_lock_held_during_provider_call(self):
        sent = self.send()
        def infer(*args, **kwargs):
            self.assertFalse(self.s["DB_LOCK"]._is_owned())
            self.assertEqual(self.db["chats"]["group:group"][-1]["type"], "ai_typing")
            self.assertEqual(self.db["chats"]["group:group"][-1]["msg"], "正在哈气中…")
            return "完成喵", "fixture"
        self.inference.side_effect = infer
        result, code = self.process(sent)
        self.assertEqual((code, result["answer"]), (200, "完成喵"))
        self.assertEqual(self.db["chats"]["group:group"][-1]["type"], "text")

    def test_owner_trial_usage_shared_with_device_highwater(self):
        self.s["save_plus_policy"](3)
        self.s["save_ai_service_profile"]({**profile(), "plus_only": True})
        self.s["publish_ai_service"]("deepseek")
        initial = self.s["plus_status_for"]("fixture")
        window, _ = jimi_ai.quota_window(initial, initial["server_time"])
        report = {"device_id": "a" * 32, "window_id": window, "used": 1}
        self.s["merge_plus_usage"]("fixture", report)
        self.process(self.send())
        status = self.s["plus_status_for"]("fixture", "a" * 32)
        self.assertEqual((status["used"], status["device_used"]), (2, 1))
        self.assertEqual(self.usage()["trial_units"], 1)
        self.assertEqual(self.s["plus_status_for"]("friend")["used"], 0)
        self.assertEqual(self.s["merge_plus_usage"]("fixture", report)["used"], 2)
        self.process(self.send())
        result, status = self.process(self.send())
        self.assertEqual(status, 503)
        self.assertEqual(self.inference.call_count, 2)
        self.assertEqual(self.s["plus_status_for"]("fixture")["used"], 3)

    def test_plus_period_usage_not_later_trial_debt_and_free_model_unlimited(self):
        self.s["save_plus_policy"](0)
        self.s["save_ai_service_profile"]({**profile(), "plus_only": True})
        self.s["publish_ai_service"]("deepseek")
        self.plus()
        self.process(self.send())
        self.s["set_user_plus"]("fixture", False)
        self.assertEqual(self.s["plus_status_for"]("fixture")["used"], 0)
        self.assertEqual((self.usage()["units"], self.usage()["trial_units"]), (1, 0))
        self.s["save_ai_service_profile"](profile())
        self.s["publish_ai_service"]("deepseek")
        self.assertEqual(self.process(self.send())[1], 200)
        self.assertEqual(self.usage()["units"], 2)

    def test_explicit_preflight_error_posts_one_safe_system_notice_without_charge(self):
        self.s["save_plus_policy"](0)
        self.s["save_ai_service_profile"]({**profile(), "plus_only": True})
        self.s["publish_ai_service"]("deepseek")
        sent = self.send()
        self.assertEqual(self.process(sent)[1], 503)
        self.assertEqual(self.process(sent)[1], 503)
        notices = [item for item in self.db["chats"]["group:group"] if item["type"] == "system"]
        self.assertEqual(len(notices), 1)
        self.assertIn("体验次数不足", notices[0]["msg"])
        self.assertNotIn("offline-test-key", json.dumps(notices))
        self.assertEqual(self.usage()["units"], 0)
        self.inference.assert_not_called()

    def test_chat_prompt_and_departure_use_renamed_assistant_only(self):
        self.chat()
        self.assertEqual(self.settings(ai_name="米团").status_code, 200)
        self.inference.return_value = ('{"reply":null,"end_session":true}', "fixture")
        self.process(self.send("@米团 不用回复了"))
        system = self.inference.call_args.args[0]
        self.assertIn("米团", system)
        self.assertNotIn("小基米", system)
        self.assertIn("猫娘", system)
        self.assertIn("群主是你的主人", system)
        self.assertIn("喵", system)
        self.assertLess(system.index("猫娘"), system.index("本次只允许输出一个JSON对象"))
        notice = self.db["chats"]["group:group"][-1]
        self.assertEqual((notice["type"], notice["msg"]), ("system", "米团先走啦，再次 @米团 可以继续聊天"))

    def test_automatic_no_reply_costs_three_without_placeholder_and_uses_bounded_past_context(self):
        self.chat()
        trigger = self.send()
        self.inference.return_value = ('{"reply":"已唤醒喵"}', "fixture")
        self.process(trigger)
        for index in range(15):
            self.send(f"历史{index}")
        sent = self.send("本轮问题")
        self.send("未来内容不应该被读取")
        def infer(system, messages, query, **kwargs):
            self.assertLessEqual(len(messages), 12)
            self.assertNotIn("未来内容", json.dumps(messages, ensure_ascii=False))
            self.assertFalse(any(item.get("type") == "ai_typing" for item in self.db["chats"]["group:group"]))
            return '{"reply":null}', "fixture"
        self.inference.side_effect = infer
        self.process(sent, False)
        self.assertEqual(self.usage()["units"], 4)
        self.assertEqual(self.usage()["trial_units"], 0)
        self.assertEqual(self.db["groups"]["group"]["ai_chat_silent_rounds"], 1)

    def test_provider_failure_counted_once_and_secret_not_exposed(self):
        sent = self.send()
        self.inference.side_effect = RuntimeError("secret-key-at-provider-url")
        result, code = self.process(sent)
        self.assertEqual(code, 502)
        self.assertNotIn("secret-key", json.dumps(result))
        self.process(sent)
        self.assertEqual(self.inference.call_count, 1)
        self.assertEqual(self.usage()["units"], 1)
        self.assertNotIn("secret-key", json.dumps(self.db))

    def test_legacy_begin_complete_rejected_and_ask_shares_source_event(self):
        for endpoint in ("group_ai_begin", "group_ai_complete"):
            response = self.client.post("/api/" + endpoint, json={"requester": "friend", "group_id": "group", "answer": "冒充"})
            self.assertEqual((response.status_code, response.json["code"]), (409, "GROUP_AI_MANAGED"))
        sent = self.send()
        result = self.client.post("/api/group_ai_ask", json={"requester": "friend", "group_id": "group", "prompt": "@小基米 问题"})
        self.assertEqual(result.status_code, 200)
        self.process(sent)
        self.assertEqual(self.inference.call_count, 1)
        self.assertEqual(self.usage()["units"], 1)
        self.assertEqual(self.s["plus_status_for"]("friend")["used"], 0)

    def test_legacy_standalone_request_nonce_is_idempotent(self):
        data = {"requester": "friend", "group_id": "group", "prompt": "@小基米 老客户端提问", "request_id": "stable"}
        self.assertEqual(self.client.post("/api/group_ai_ask", json=data).status_code, 200)
        self.assertEqual(self.client.post("/api/group_ai_ask", json=data).status_code, 200)
        self.assertEqual(self.inference.call_count, 1)
        self.assertEqual(self.usage()["units"], 1)

    def test_legacy_standalone_cannot_bypass_moderation_after_rejected_send(self):
        self.s["moderate_chat_message"].return_value = {"status": "error", "msg": "违禁"}
        self.assertEqual(self.send().status_code, 403)
        result = self.client.post("/api/group_ai_ask", json={"requester": "friend", "group_id": "group",
                                 "prompt": "@小基米 问题", "request_id": "rejected"})
        self.assertEqual(result.status_code, 403)
        self.inference.assert_not_called()
        self.assertEqual(self.usage()["units"], 0)

    def test_recall_disable_mode_change_and_disband_prevent_late_commit(self):
        for mutation in ("recall", "disable", "settings", "disband", "kick", "ban", "policy"):
            with self.subTest(mutation=mutation):
                self.setUp()
                sent = self.send()
                def infer(*args, **kwargs):
                    if mutation == "recall":
                        self.db["chats"]["group:group"][0]["type"] = "recalled"
                    elif mutation == "disable":
                        self.client.post("/api/set_group_ai_enabled", json={"phone": "fixture", "group_id": "group", "enabled": False})
                    elif mutation == "settings":
                        self.settings(ai_name="新名字")
                    elif mutation == "disband":
                        self.db["groups"].clear()
                        self.db["chats"].clear()
                    elif mutation == "kick":
                        self.db["groups"]["group"]["members"].remove("friend")
                    elif mutation == "ban":
                        self.s["account_ban_status"].side_effect = lambda phone: {"mode": "chat"} if phone == "friend" else None
                    else:
                        self.s["policy_status"].return_value = {"policy_required": True}
                    return "不能迟到落库", "fixture"
                self.inference.side_effect = infer
                self.assertEqual(self.process(sent)[1], 409)
                self.assertNotIn("不能迟到落库", json.dumps(self.db, ensure_ascii=False))
                if mutation == "disband":
                    self.assertEqual(self.db["chats"], {})

    def test_expired_plus_stops_chat_queue_and_inflight_answer(self):
        self.chat()
        trigger = self.send()
        def infer(*args, **kwargs):
            self.s["set_user_plus"]("fixture", False)
            return '{"reply":"不应该发送"}', "fixture"
        self.inference.side_effect = infer
        self.assertEqual(self.process(trigger)[1], 409)
        self.queue.reset_mock()
        self.send("以后的人类群聊")
        self.queue.assert_not_called()
        self.assertFalse(self.db["groups"]["group"]["ai_chat_active"])

    def test_queued_old_revision_and_recalled_message_never_charge(self):
        sent = self.send()
        self.settings(ai_name="换名")
        self.assertEqual(self.process(sent)[1], 409)
        self.inference.assert_not_called()
        self.assertEqual(self.usage()["units"], 0)

    def test_idle_timeout_does_not_refresh_on_human_chat_and_mention_reawakens(self):
        self.chat()
        self.send()
        group = self.db["groups"]["group"]
        previous = group["ai_chat_last_interaction"]
        self.send("普通消息")
        self.assertEqual(self.db["groups"]["group"]["ai_chat_last_interaction"], previous)
        self.db["groups"]["group"]["ai_chat_last_interaction"] -= 181
        self.queue.reset_mock()
        self.send("超时后不再调用AI")
        self.queue.assert_not_called()
        self.assertFalse(self.db["groups"]["group"]["ai_chat_active"])
        notices = [item for item in self.db["chats"]["group:group"] if item["type"] == "system"]
        self.assertEqual(len(notices), 1)
        self.assertIn("再次 @小基米", notices[0]["msg"])
        self.send("仍然已超时")
        self.assertEqual(sum(item["type"] == "system" for item in self.db["chats"]["group:group"]), 1)
        self.send()
        self.assertTrue(self.db["groups"]["group"]["ai_chat_active"])

    def test_three_silent_rounds_exit_without_visible_message_or_further_charge(self):
        self.chat()
        self.send()
        self.inference.return_value = ('{"reply":null}', "fixture")
        for index in range(3):
            self.assertEqual(self.process(self.send(f"互聊{index}"), False)[1], 200)
        self.assertFalse(self.db["groups"]["group"]["ai_chat_active"])
        self.assertEqual(self.usage()["units"], 9)
        self.queue.reset_mock()
        inactive = self.send("停止监听后")
        self.queue.assert_not_called()
        self.assertEqual(self.process(inactive, False)[1], 409)
        self.assertEqual(self.usage()["units"], 9)
        self.assertFalse(any(item["sender"] == "__jimi_ai__" for item in self.db["chats"]["group:group"]))
        notices = [item for item in self.db["chats"]["group:group"] if item["type"] == "system"]
        self.assertEqual(len(notices), 1)
        self.inference.return_value = ('{"reply":"再次唤醒"}', "fixture")
        self.process(self.send())
        self.assertNotIn("先走啦", json.dumps(self.inference.call_args.args[1], ensure_ascii=False))

    def test_idle_poll_notifies_without_new_message_ai_or_duplicate_notice(self):
        self.chat()
        self.send()
        self.db["groups"]["group"]["ai_chat_last_interaction"] -= 181
        request = {"p1": "friend", "p2": "group", "target_type": "group"}
        first = self.client.post("/api/get_msg", json=request)
        second = self.client.post("/api/get_msg", json=request)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(sum(item["type"] == "system" for item in second.json["messages"]), 1)
        self.assertFalse(self.db["groups"]["group"]["ai_chat_active"])
        self.assertEqual(self.usage()["units"], 0)
        self.inference.assert_not_called()

    def test_corrupt_group_usage_is_not_overwritten(self):
        self.process(self.send())
        store = self.s["load_plus_store"]()
        next(iter(store["users"]["fixture"]["group_usage"].values()))["trial_units"] = -1
        self.files["plus"] = json.dumps(store)
        before = self.files["plus"]
        self.assertRaises(ValueError, self.s["plus_status_for"], "fixture")
        self.assertEqual(self.files["plus"], before)

    def test_explicit_end_session_can_be_silent_or_a_brief_goodbye(self):
        for reply in (None, "先聊到这里喵"):
            with self.subTest(reply=reply):
                self.setUp()
                self.chat()
                self.send()
                self.inference.return_value = (json.dumps({"reply": reply, "end_session": True}), "fixture")
                self.process(self.send("不用回复了，先聊到这"), False)
                self.assertFalse(self.db["groups"]["group"]["ai_chat_active"])
                ai_messages = [item for item in self.db["chats"]["group:group"] if item["sender"] == "__jimi_ai__"]
                self.assertEqual(len(ai_messages), 0)
                notices = [item for item in self.db["chats"]["group:group"] if item["type"] == "system"]
                self.assertEqual(len(notices), 1)
                self.queue.reset_mock()
                self.send("继续人类聊天")
                self.queue.assert_not_called()


if __name__ == "__main__":
    unittest.main()
