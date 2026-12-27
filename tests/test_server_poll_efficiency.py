"""Exercise server projections with fake accounts only. Never initialize the server UI."""
import ast
from collections import Counter
from pathlib import Path
import threading
import time
from types import SimpleNamespace
import unittest


class ServerPollTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = {"get_friends", "user_summary", "group_summary", "conversation_unread_count",
                 "group_assistant_name", "get_room_id", "get_msg", "incremental_message_payload",
                 "finalize_stale_ai_typing", "mark_read"}
        source = Path(__file__).resolve().parents[1] / "123.py"
        nodes = [n for n in ast.parse(source.read_text("utf-8-sig")).body
                 if isinstance(n, ast.FunctionDef) and n.name in names]
        for node in nodes:
            node.decorator_list = []
        cls.code = compile(ast.Module(nodes, []), str(source), "exec")

    def setUp(self):
        self.reads = Counter()
        self.requests = {}
        self.messages = [{"sender": "b"}, {"sender": "a", "mentions": ["a"]},
                         {"sender": "b", "mentions": ["a"]}, {"sender": "ai"}]
        self.db = {
            "UID_DB": {"accounts": {"b": "42"}}, "PROFILE_DB": {"b": "Bob"}, "AVATAR_DB": {},
            "FRIEND_DB": {"a": ["b"]}, "FRIEND_REQUEST_DB": {}, "USER_DB": {"a": {}, "c": {}},
            "CHAT_DB": {"group:g": self.messages}, "READ_DB": {},
            "GROUP_DB": {"g": {"owner": "a", "members": ["a", "b", "b"], "ai_name": "Bot"},
                         "h": {"owner": "b", "members": ["a", "b"]},
                         "z": {"owner": "b", "members": ["b"]}},
        }

        def read(key):
            self.reads[key] += 1
            return self.db[key]

        def numbers(groups=None):
            self.reads["numbers"] += 1
            if groups is None:
                groups = read("GROUP_DB")
            return {"groups": {k: str(i) for i, k in enumerate(groups, 1)}}

        self.body = {"phone": "a", "p1": "a", "target_type": "group", "target_id": "g"}
        self.api = dict(request=SimpleNamespace(json=self.body), DB_LOCK=threading.RLock(),
                        load_db=read, save_db=self.db.__setitem__, ensure_group_numbers=numbers,
                        load_group_requests=lambda: self.requests, time=time,
                        jsonify=lambda x: x, mark_active=lambda _: None,
                        JIMI_AI_ID="ai", JIMI_AI_NAME="Jimi", **{k: k for k in self.db})
        exec(self.code, self.api)

    def test_one_directory_load_per_poll_and_no_cache_across_requests(self):
        result = self.api["get_friends"]()
        self.assertEqual([g["id"] for g in result["groups"]], ["g", "h"])
        self.assertEqual(result["groups"][0]["member_count"], 3)
        self.assertEqual(result["groups"][0]["member_details"][1]["uid"], "42")
        self.assertEqual(result["groups"][0]["mention_count"], 1)
        for key in ("UID_DB", "AVATAR_DB", "PROFILE_DB", "GROUP_DB", "numbers"):
            self.assertEqual(self.reads[key], 1, key)
        self.assertEqual(self.reads["USER_DB"], 0)
        self.db["UID_DB"]["accounts"]["b"] = "43"
        for gid, sender in (("g", "c"), ("h", "c"), ("g", "removed")):
            self.requests[gid + sender] = {"group_id": gid, "sender": sender, "state": "pending"}
        result = self.api["get_friends"]()
        self.assertEqual(result["friends"][0]["uid"], "43")
        self.assertEqual([r["id"] for r in result["group_requests"]], ["gc"])
        self.assertEqual(self.reads["USER_DB"], 1)

    def test_incremental_names_and_out_of_page_tombstones(self):
        self.body["after_index"] = 4
        self.assertEqual(self.api["get_msg"]()["messages"], [])
        self.assertEqual(self.reads["PROFILE_DB"], 0)
        self.messages[0]["type"] = "recalled"
        self.body["after_index"] = 2
        page = self.api["get_msg"]()
        self.assertEqual([m["sender_name"] for m in page["messages"]], ["Bob", "Bot"])
        self.assertEqual(page["recalled_messages"][0]["sender_name"], "Bob")
        self.assertNotIn("sender_name", self.messages[1])
        self.assertEqual(self.reads["PROFILE_DB"], 1)
        self.body["target_id"] = "z"
        self.assertEqual(self.api["get_msg"]()["status"], "error")

    def test_read_cursor_cannot_rewind_or_count_self_mentions(self):
        self.body["through_index"] = 1
        result = self.api["mark_read"]()
        self.assertEqual(result, dict(status="success", read_count=1, unread_count=2, mention_count=1))
        self.body["through_index"] = 0
        self.assertEqual(self.api["mark_read"](), result)
