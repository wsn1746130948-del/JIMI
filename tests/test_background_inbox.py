# 测试阅读说明：本文件覆盖“后台收信游标、读取范围及消息去重”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline account-scoped background delivery and durable cursor regressions."""
import copy
import ast
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from flask import Flask, jsonify, request

from jimi_background_inbox import BackgroundInbox, InboxError, install_background_inbox


ROOT = Path(__file__).resolve().parents[1]


def message(identifier, sender="a", kind="text", text="hello"):
    return {"id": identifier, "sender": sender, "sender_name": sender.upper(),
            "type": kind, "msg": text, "created_at": 1000}


class BackgroundInboxTests(unittest.TestCase):
    def setUp(self):
        folder = ROOT / "build" / "test-temp"
        folder.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=folder)
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "background_messages.sqlite3")
        self.state = {"users": {"a": "apw", "b": "bpw", "c": "cpw"},
                      "friends": {"a": ["b"], "b": ["a"], "c": []},
                      "groups": {"g": {"name": "Group", "members": ["a", "b"]}},
                      "bans": {}, "policies": {}, "chats": {"a_b": [message("old")]}}
        self.inbox = BackgroundInbox(self.path, lambda: copy.deepcopy(self.state))
        self.addCleanup(lambda: self.inbox.close())
        self.grant = self.inbox.register("b", "bpw")

    def add(self, item, room="a_b"):
        self.state["chats"].setdefault(room, []).append(item)
        self.inbox.database_saved("chats", self.state["chats"])

    def poll(self, grant=None, **kwargs):
        grant = grant or self.grant
        return self.inbox.poll(grant["token"], cursor=grant["cursor"], wait=0, **kwargs)

    def test_registration_is_password_verified_read_only_and_does_not_replay_history(self):
        with self.assertRaises(InboxError):
            self.inbox.register("b", "wrong")
        with self.assertRaises(InboxError):
            self.inbox.register("missing", "bpw")
        self.assertEqual(self.poll()["events"], [])
        self.assertEqual(self.inbox.poll(self.grant["token"], cursor="")["events"], [])
        self.add(message("new"))
        events = self.poll()["events"]
        self.assertEqual([(e["conversation_id"], e["group"], e["text"]) for e in events], [("a", False, "hello")])
        outsider = self.inbox.register("c", "cpw")
        self.add(message("another"))
        self.assertEqual(self.poll(outsider)["events"], [])
        raw = Path(self.path).read_bytes()
        self.assertNotIn(self.grant["token"].encode(), raw)
        self.assertNotIn(b"bpw", raw)

    def test_cursor_pagination_own_messages_and_retries_do_not_duplicate(self):
        self.add(message("one"))
        self.add(message("mine", sender="b"))
        self.add(message("two"))
        self.inbox.database_saved("chats", self.state["chats"])
        self.add(message("two"))
        first = self.poll(limit=1)
        second = self.inbox.poll(self.grant["token"], cursor=first["cursor"], limit=1, wait=0)
        final = self.inbox.poll(self.grant["token"], cursor=second["cursor"], wait=0)
        self.assertEqual(len(first["events"]), 1)
        self.assertEqual(len(second["events"]), 1)
        self.assertNotEqual(first["events"][0]["id"], second["events"][0]["id"])
        self.assertEqual(final["events"], [])

    def test_attachment_messages_are_delivered_with_safe_short_previews(self):
        for kind in ("file", "audio", "video"):
            item = message("attachment-" + kind, kind=kind, text="")
            item["attachment"] = {"name": "fixture", "voice": kind == "audio"}
            self.add(item)
        self.assertEqual([event["text"] for event in self.poll()["events"]],
                         ["[文件] fixture", "[语音] fixture", "[视频] fixture"])

    def test_membership_and_message_removal_are_checked_again_at_delivery(self):
        self.add(message("private"))
        self.state["friends"]["b"] = []
        self.inbox.database_saved("friends", self.state["friends"])
        self.assertEqual(self.poll()["events"], [])

        self.add(message("group"), room="group:g")
        self.state["groups"]["g"]["members"].remove("b")
        self.inbox.database_saved("groups", self.state["groups"])
        self.assertEqual(self.poll()["events"], [])
        self.state["groups"]["g"]["members"].append("b")
        self.inbox.database_saved("groups", self.state["groups"])
        self.state["chats"]["group:g"][0]["type"] = "recalled"
        self.inbox.database_saved("chats", self.state["chats"])
        self.assertEqual(self.poll()["events"], [])

    def test_repair_cannot_restore_membership_revoked_after_the_snapshot(self):
        self.add(message("before-removal"), room="group:g")
        first = True
        def snapshot():
            nonlocal first
            saved = copy.deepcopy(self.state)
            if first:
                first = False
                self.state["groups"]["g"]["members"].remove("b")
                self.inbox.database_saved("groups", self.state["groups"])
            return saved
        with patch.object(self.inbox, "_snapshot", side_effect=snapshot) as snapshots:
            self.inbox.refresh()
        self.assertEqual(snapshots.call_count, 2)
        self.assertEqual(self.poll()["events"], [])

    def test_failed_repair_rolls_back_and_preserves_pending_notifications(self):
        self.state["chats"]["a_b"].append(message("new-after-failure"))
        index = self.inbox._index
        def fail_after_inserts(*args, **kwargs):
            index(*args, **kwargs)
            raise sqlite3.OperationalError("simulated journal failure")
        with patch.object(self.inbox, "_index", side_effect=fail_after_inserts):
            with self.assertRaises(sqlite3.OperationalError):
                self.inbox.refresh()
        self.assertFalse(self.inbox._db.in_transaction)
        self.assertEqual(self.inbox._db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)
        self.add(message("next"))
        self.assertEqual(len(self.poll()["events"]), 2)

    def test_new_group_member_does_not_receive_prejoin_events(self):
        new_member = self.inbox.register("c", "cpw")
        self.add(message("before-join"), room="group:g")
        self.state["groups"]["g"]["members"].append("c")
        self.inbox.database_saved("groups", self.state["groups"])
        self.assertEqual(self.poll(new_member)["events"], [])
        self.add(message("after-join"), room="group:g")
        event = self.poll(new_member)["events"][0]
        self.assertEqual((event["conversation_id"], event["conversation_name"], event["group"]), ("g", "Group", True))

    def test_late_poll_reports_only_messages_past_read_position(self):
        self.add(message("old-unread"))
        self.add(message("new-unread"))
        self.add(message("group-read"), "group:g")
        self.inbox.database_saved("reads", {"b": {"a_b": 2, "group:g": 1}})
        events = self.poll()["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["conversation_id"], "a")

    def test_mark_read_route_acks_only_displayed_batch_and_keeps_new_events(self):
        app = Flask("isolated-read-receipt")
        route = next(node for node in ast.parse((ROOT / "123.py").read_text(encoding="utf-8")).body
                     if getattr(node, "name", "") == "mark_read")
        self.state["reads"] = {}

        def save(kind, data):
            self.state[kind] = copy.deepcopy(data)
            self.inbox.database_saved(kind, data)

        env = dict(app=app, request=request, jsonify=jsonify, DB_LOCK=threading.RLock(),
                   USER_DB="users", GROUP_DB="groups", READ_DB="reads", CHAT_DB="chats",
                   load_db=lambda key: copy.deepcopy(self.state[key]), save_db=save,
                   get_room_id=lambda a, b: "_".join(sorted([a, b])))
        exec(compile(ast.Module(body=[route], type_ignores=[]), "isolated-read-receipt", "exec"), env)
        self.add(message("displayed"))
        self.add(message("just-arrived"))
        client = app.test_client()
        for index in (2, 1):  # A late acknowledgement must not restore the older badge.
            data = client.post("/api/mark_read", json=dict(phone="b", target_id="a", through_index=index)).get_json()
            self.assertEqual((data["read_count"], data["unread_count"]), (2, 1))
        self.assertEqual(len(self.poll()["events"]), 1)

    def test_ai_typing_same_id_is_emitted_only_when_the_final_answer_commits(self):
        self.add(message("ai", "__jimi_ai__", "ai_typing", ""), room="group:g")
        self.assertEqual(self.poll()["events"], [])
        self.state["chats"]["group:g"][0].update(type="text", msg="final answer")
        self.inbox.database_saved("chats", self.state["chats"])
        event = self.poll()["events"][0]
        self.assertEqual(event["text"], "final answer")
        self.inbox.database_saved("chats", self.state["chats"])
        self.assertEqual(len(self.poll()["events"]), 1)

    def test_tokens_survive_restart_and_missed_commit_is_reconciled(self):
        self.add(message("committed"))
        self.inbox.close()
        self.state["chats"]["a_b"].append(message("crash-window"))
        self.inbox = BackgroundInbox(self.path, lambda: copy.deepcopy(self.state))
        events = self.poll()["events"]
        self.assertEqual(len(events), 2)
        self.inbox.close()
        self.inbox = BackgroundInbox(self.path, lambda: copy.deepcopy(self.state))
        self.assertEqual([e["id"] for e in self.poll()["events"]], [e["id"] for e in events])
        reset = self.inbox.poll(self.grant["token"], cursor="old-server:500", wait=0)
        self.assertTrue(reset["reset"])
        self.assertEqual(reset["events"], [])

    def test_password_change_deletion_revoke_full_ban_and_policy_fail_closed(self):
        self.add(message("new"))
        self.state["bans"]["b"] = {"mode": "chat", "until": time.time() + 3600}
        self.inbox.database_saved("bans", self.state["bans"])
        self.assertEqual(len(self.poll()["events"]), 1)
        self.state["bans"]["b"]["mode"] = "full"
        self.inbox.database_saved("bans", self.state["bans"])
        with self.assertRaisesRegex(InboxError, "完全封禁"):
            self.poll()
        self.state["bans"] = {}
        self.inbox.database_saved("bans", {})
        self.state["policies"] = {"published": {"version": "v2"}, "acceptances": {}}
        self.inbox.database_saved("policies", self.state["policies"])
        with self.assertRaisesRegex(InboxError, "新版协议"):
            self.poll()
        self.state["policies"]["acceptances"]["b"] = {"version": "v2"}
        self.inbox.database_saved("policies", self.state["policies"])
        self.state["users"]["b"] = "new-password"
        self.inbox.database_saved("users", self.state["users"])
        with self.assertRaisesRegex(InboxError, "密码已修改"):
            self.poll()
        fresh = self.inbox.register("b", "new-password")
        self.inbox.revoke(fresh["token"])
        with self.assertRaises(InboxError):
            self.poll(fresh)
        self.state["users"].pop("b")
        self.inbox.database_saved("users", self.state["users"])
        with self.assertRaises(InboxError):
            self.poll()

    def test_long_poll_wakes_on_commit_without_reloading_history(self):
        ready, done = threading.Event(), threading.Event()
        results = []
        self.inbox._snapshot = Mock(side_effect=AssertionError("full scan while waiting"))
        def wait():
            ready.set()
            results.append(self.inbox.poll(self.grant["token"], cursor=self.grant["cursor"], wait=2))
            done.set()
        worker = threading.Thread(target=wait)
        worker.start()
        ready.wait(1)
        self.add(message("wakeup"))
        self.assertTrue(done.wait(1))
        worker.join(1)
        self.assertEqual(len(results[0]["events"]), 1)

    def test_revocation_wakes_a_waiter_before_any_later_message_can_be_returned(self):
        started, done = threading.Event(), threading.Event()
        errors = []
        def wait():
            started.set()
            try:
                self.inbox.poll(self.grant["token"], cursor=self.grant["cursor"], wait=2)
            except InboxError as error:
                errors.append(error.code)
            finally:
                done.set()
        worker = threading.Thread(target=wait)
        worker.start()
        started.wait(1)
        self.inbox.revoke(self.grant["token"])
        self.add(message("must-not-leak"))
        self.assertTrue(done.wait(1))
        worker.join(1)
        self.assertEqual(errors, ["BACKGROUND_AUTH_REQUIRED"])

    def test_waiter_budget_does_not_occupy_all_http_workers(self):
        self.inbox._waiters = threading.BoundedSemaphore(0)
        start = time.monotonic()
        result = self.inbox.poll(self.grant["token"], cursor=self.grant["cursor"], wait=25)
        self.assertLess(time.monotonic() - start, .25)
        self.assertEqual(result["retry_after"], 3)

    def test_removed_events_retention_does_not_reuse_ids_or_replay(self):
        self.inbox.MAX_EVENTS = 2
        for i in range(5):
            self.add(message(f"new-{i}"))
        result = self.poll()
        self.assertEqual(len(result["events"]), 2)
        self.assertEqual(self.inbox._db.execute("SELECT count(*) FROM events").fetchone()[0], 2)
        self.inbox.database_saved("chats", self.state["chats"])
        self.assertEqual([e["id"] for e in self.poll()["events"]], [e["id"] for e in result["events"]])

    def test_erasing_history_redacts_previews_and_preserves_bounded_restore_tombstones(self):
        self.add(message("erase-me"))
        cursor = self.poll()["cursor"]
        self.state["chats"] = {}
        self.inbox.database_saved("chats", {})
        self.assertEqual(self.inbox._db.execute("SELECT text,removed FROM events").fetchall(), [("", 1)])
        self.add(message("erase-me"))
        self.assertEqual(self.poll()["events"], [])
        self.assertEqual(self.poll()["cursor"], cursor)
        self.add(message("later"))
        self.assertNotEqual(self.poll()["cursor"], cursor)

    def test_repeated_history_clear_keeps_deleted_id_tracking_bounded(self):
        self.inbox.MAX_EVENTS = 3
        for index in range(20):
            self.add(message(f"new-{index}"))
            self.state["chats"] = {}
            self.inbox.database_saved("chats", {})
        self.assertLessEqual(len(self.inbox._seen), 3)
        self.assertEqual(len(self.inbox._current), 0)
        self.assertLessEqual(self.inbox._db.execute("SELECT count(*) FROM seen").fetchone()[0], 3)
        self.inbox.close()
        self.inbox = BackgroundInbox(self.path, lambda: copy.deepcopy(self.state))
        self.inbox.MAX_EVENTS = 3
        self.add(message("new-19"))
        self.assertEqual(self.poll()["events"], [])

    def test_native_routes_and_successful_login_grant_use_real_bearer_ownership(self):
        self.inbox.close()
        app = Flask(__name__)
        app.testing = True
        @app.post("/api/login", endpoint="login")
        def login():
            data = request.get_json()
            return jsonify(status="success" if self.state["users"].get(data.get("phone")) == data.get("password") else "error")
        self.inbox = install_background_inbox(app, self.path, lambda: copy.deepcopy(self.state))
        client = app.test_client()
        self.assertNotIn("background_messages", client.post("/api/login", json={"phone": "b", "password": "wrong"}).json)
        login_data = client.post("/api/login", json={"phone": "b", "password": "bpw"}).json
        grant = login_data["background_messages"]
        self.assertEqual(client.post("/api/background/register", json={"phone": "b"}).status_code, 400)
        self.assertEqual(client.post("/api/background/messages", json={"cursor": grant["cursor"], "wait": 0}).status_code, 403)
        self.add(message("one"))
        auth = {"Authorization": "Bearer " + grant["token"]}
        result = client.post("/api/background/messages", json={"cursor": grant["cursor"], "phone": "c", "wait": 0}, headers=auth)
        self.assertEqual(len(result.json["events"]), 1)
        self.assertEqual(client.post("/api/background/revoke", headers=auth).status_code, 200)
        self.assertEqual(client.post("/api/background/messages", json={"wait": 0}, headers=auth).status_code, 403)

    def test_existing_send_route_publishes_once_after_commit_and_ignores_duplicate_retries(self):
        from test_ai_provider_server import isolated_server
        server, _, databases, client = isolated_server()
        databases.update(friends={"fixture": ["friend"], "friend": ["fixture"]}, bans={}, policies={})
        self.inbox.close()
        self.inbox = BackgroundInbox(self.path, lambda: copy.deepcopy(databases))
        grant = self.inbox.register("fixture", "fixture-password")
        original_save = server["save_db"]
        def save(path, data):
            original_save(path, data)
            if path in {"chats", "groups"}:
                self.inbox.database_saved(path, data)
        server["save_db"] = save
        body = {"sender": "friend", "receiver": "fixture", "msg": "real route", "client_message_id": "one-retry"}
        first = client.post("/api/send_msg", json=body)
        second = client.post("/api/send_msg", json=body)
        self.assertEqual(first.json["status"], "success")
        self.assertEqual(first.json["message"]["id"], second.json["message"]["id"])
        events = self.poll(grant)["events"]
        self.assertEqual([(e["conversation_id"], e["text"]) for e in events], [("friend", "real route")])


if __name__ == "__main__":
    unittest.main()
