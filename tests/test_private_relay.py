# 测试阅读说明：本文件覆盖“密聊中继会话、密文队列及销毁”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Real Flask endpoints; in-memory accounts and no production network or data."""
import base64
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from flask import Flask, jsonify

from jimi_private_relay import PrivateRelay, RelayDirectory, RelayError


class RelayDirectoryTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / "build"
        root.mkdir(exist_ok=True)
        scratch = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(scratch.cleanup)
        self.files = {k: Path(scratch.name) / (k + ".json") for k in ("users", "uids", "friends", "bans", "policies")}
        self.now = 30
        self.acl = RelayDirectory(**self.files, clock=lambda: self.now)
        self.write("users", {"a": "pa", "b": "pb"})
        self.write("uids", {"accounts": {"a": "01", "b": "02"}})
        self.write("friends", {"a": ["b"], "b": ["a"]})
        self.write("bans", {})
        self.policy = {"published": {"version": "v1", "agreement": "a", "privacy": "p"},
                       "acceptances": {"a": {"version": "v1"}, "b": {"version": "v1"}}}
        self.write("policies", self.policy)

    def write(self, name, data):
        path = self.files[name]
        temp = path.with_suffix(".new")
        temp.write_text(json.dumps(data), encoding="utf-8")
        if path.exists():
            old = path.stat()
            os.utime(temp, ns=(old.st_atime_ns, old.st_mtime_ns))
        os.replace(temp, path)

    def test_no_repeat_parsing_and_same_size_same_mtime_replace_changes_auth_immediately(self):
        relay = PrivateRelay(db_lock=threading.RLock(), users=self.acl.users, uids=self.acl.uids,
                             friends=self.acl.friends, allowed=self.acl.allowed)
        self.addCleanup(relay.close)
        def poll(grant):
            return relay.dispatch("poll", {"phone": "a", "device": "a" * 32}, grant)
        with patch("jimi_private_relay.json.load", wraps=json.load) as parse:
            grant = relay.dispatch("grant", {"phone": "a", "password": "pa"}, "")["private_chat_token"]
            self.acl.friends()
            for _ in range(10):
                self.assertEqual(poll(grant)["state"], "idle")
            self.assertEqual(parse.call_count, 5)
            self.write("friends", {"a": ["c"], "c": ["a"]})
            self.assertEqual(self.acl.friends()["a"], {"c"})
            self.write("users", {"a": "qa", "b": "pb"})
            with self.assertRaises(RelayError) as error:
                poll(grant)
            self.assertEqual(error.exception.status, 401)
            self.write("uids", {"accounts": {"a": "03", "b": "02"}})
            self.assertEqual(self.acl.uids()["a"], "03")

    def test_ban_policy_natural_expiry_invalidation_and_fail_closed(self):
        self.assertTrue(self.acl.allowed("a"))
        self.write("bans", {"a": {"until": 31}})
        self.assertFalse(self.acl.allowed("a"))
        self.now = 32
        self.assertTrue(self.acl.allowed("a"))
        self.policy["published"]["version"] = "v2"
        self.write("policies", self.policy)
        self.assertFalse(self.acl.allowed("a"))
        self.policy["acceptances"]["a"] = {"version": "v2"}
        self.write("policies", self.policy)
        self.assertTrue(self.acl.allowed("a"))
        self.write("bans", {"a": {"until": "NaN", "revoked_at": True}})
        with self.assertRaises(RelayError):
            self.acl.allowed("a")
        self.files["bans"].unlink()
        with self.assertRaises(RelayError):
            self.acl.allowed("a")
        self.write("bans", {})
        self.write("policies", {"published": {}, "acceptances": {}})
        with self.assertRaises(RelayError):
            self.acl.allowed("a")
        self.files["policies"].write_text("{", encoding="utf-8")
        with self.assertRaises(RelayError):
            self.acl.allowed("a")
        self.write("policies", self.policy)
        self.assertTrue(self.acl.allowed("a"))


class PrivateRelayTests(unittest.TestCase):
    def setUp(self):
        self.users = {"a": "pa", "b": "pb", "c": "pc"}
        self.uids = {p: "uid-" + p for p in self.users}
        self.friends = {"a": ["b"], "b": ["a"], "c": []}
        self.blocked = set()
        self.clock = 10.0
        self.relay = PrivateRelay(db_lock=threading.RLock(), users=lambda: self.users, uids=lambda: self.uids,
                                  friends=lambda: self.friends, allowed=lambda p:p not in self.blocked,
                                  now=lambda: self.clock)
        self.addCleanup(self.relay.close)
        self.app = Flask(__name__)
        @self.app.post("/api/login", endpoint="login")
        def login():
            return jsonify(status="success")
        self.relay.install(self.app)
        self.api = self.app.test_client()
        self.tokens = {p: self.api.post("/api/login", json={"phone":p, "password":pw}).json["private_chat_token"]
                       for p,pw in self.users.items()}
        self.devices = {p:p*32 for p in self.users}
        self.sid = "f"*32

    def req(self, p, op, **data):
        return self.api.post("/api/private_chat/" + op, json={"phone":p, "device":self.devices[p], **data},
                             headers={"Authorization": "Bearer " + self.tokens[p]})

    def invite(self):
        return self.req("a","invite", peer="b",session=self.sid)

    def accept(self):
        self.assertEqual(self.invite().json["state"], "outgoing")
        self.assertEqual(self.req("b","poll").json["state"], "incoming")
        self.assertEqual(self.req("b","accept",session=self.sid).json["state"], "accepted")

    def test_forward_only_after_consent_retries_acknowledge_and_exit(self):
        wire = base64.b64encode(b"\x17\x03\x03opaque TLS bytes").decode()
        self.invite()
        self.assertEqual(self.req("a","write",session=self.sid,index=0,data=wire).status_code,409)
        self.accept()
        for _ in range(2):
            response = self.req("a","write",session=self.sid,index=0,data=wire)
            self.assertEqual(response.json["next"],1)
            self.assertEqual(response.headers["Cache-Control"],"no-store, private")
            self.assertNotIn(wire, response.get_data(as_text=True))
        self.assertEqual(self.req("c","read",session=self.sid,index=0).status_code,410)
        self.assertEqual(self.req("b","read",device="e"*32,session=self.sid,index=0).status_code,410)
        for _ in range(2):
            self.assertEqual(self.req("b","read",session=self.sid,index=0).json["data"],wire)
        self.assertEqual(self.req("b","read",session=self.sid,index=1).json["data"],"")
        self.assertFalse(self.relay.rooms[self.sid].pipes[0].chunks)
        self.assertEqual(self.req("b","leave",session=self.sid).json["state"],"idle")
        self.assertEqual(self.req("a","poll").json["state"],"idle")
        self.assertFalse(self.relay.by_user)
        self.assertFalse(self.relay.rooms)

    def test_refusal_busy_limits_and_timeout_even_when_one_peer_polls(self):
        self.invite()
        self.assertEqual(self.req("b","leave",session=self.sid).status_code,200)
        self.assertFalse(self.relay.rooms)
        self.sid = "e" * 32
        self.accept()
        for i in range(8):
            self.assertEqual(self.req("a","write",session=self.sid,index=i,data="Ag==").status_code,200)
        self.assertEqual(self.req("a","write",session=self.sid,index=8,data="Ag==").status_code,429)
        self.clock += 60
        self.assertEqual(self.req("a","read",session=self.sid,index=0).status_code,200)
        self.clock += 16
        self.assertEqual(self.req("a","poll").json["state"],"idle")
        self.assertFalse(self.relay.rooms)

    def test_unused_invite_is_purged_without_another_http_request(self):
        with patch("jimi_private_relay._TTL", .03):
            import time
            self.relay.now = time.monotonic
            self.invite()
            deadline = time.monotonic() + 2
            while self.relay.rooms and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertFalse(self.relay.rooms)
            self.assertFalse(self.relay.by_user)

    def test_signed_in_friends_only_and_account_state_rechecked(self):
        def restricted():
            return self.req("a","invite",peer="c",session=self.sid)
        self.assertEqual(restricted().status_code,403)
        self.tokens["c"] = self.tokens["a"]
        self.assertEqual(self.req("c","poll").status_code,401)
        self.accept()
        self.friends["b"].clear()
        self.assertEqual(self.req("a","read",session=self.sid,index=0).status_code,403)
        self.assertFalse(self.relay.rooms)
        self.friends["b"] = ["a"]
        self.sid = "e" * 32
        self.accept()
        self.blocked.add("b")
        self.assertEqual(self.req("a","poll").status_code,403)
        self.assertFalse(self.relay.rooms)

    def test_leave_before_invite_blocks_delayed_creation_but_allows_a_new_session(self):
        self.assertEqual(self.req("a", "leave", session=self.sid).status_code, 200)
        delayed = self.invite()
        self.assertEqual(delayed.status_code, 410)
        self.assertEqual(delayed.json["code"], "PRIVATE_CHAT_ENDED")
        self.assertEqual(self.req("b", "poll").json["state"], "idle")
        self.assertFalse(self.relay.rooms)
        self.sid = "e" * 32
        self.accept()

    def test_refusal_or_leave_prevents_delayed_invite_from_reopening_the_room(self):
        for accepted in (False, True):
            with self.subTest(accepted=accepted):
                self.sid = ("e" if accepted else "f") * 32
                if accepted:
                    self.accept()
                    self.assertEqual(self.req("a", "write", session=self.sid, index=0, data="Ag==").status_code, 200)
                else:
                    self.invite()
                room = self.relay.rooms[self.sid]
                self.assertEqual(self.req("b", "leave", session=self.sid).status_code, 200)
                self.assertEqual(self.invite().status_code, 410)
                self.assertEqual(self.req("a", "poll").json["state"], "idle")
                self.assertFalse(self.relay.by_user)
                self.assertTrue(all(not pipe.chunks for pipe in room.pipes))
                self.assertTrue(all(isinstance(expiry, (int, float)) for expiry in self.relay.ended.values()))

    def test_late_leave_does_not_close_a_new_active_room(self):
        self.accept()
        old_sid = self.sid
        self.req("a", "leave", session=old_sid)
        self.sid = "e" * 32
        self.accept()
        for person in ("a", "b"):
            self.assertEqual(self.req(person, "leave", session=old_sid).status_code, 200)
            self.assertEqual(self.req(person, "poll").json["session"], self.sid)
        self.assertEqual(self.req("a", "invite", peer="b", session="d" * 32).status_code, 409)

    def test_other_account_or_device_cannot_cancel_the_initiators_session(self):
        self.req("c", "leave", session=self.sid)
        self.req("a", "leave", device="d" * 32, session=self.sid)
        self.accept()
        self.req("a", "leave", device="d" * 32, session=self.sid)
        self.req("b", "leave", device="d" * 32, session=self.sid)
        self.req("c", "leave", session=self.sid)
        self.assertEqual(self.invite().json["state"], "accepted")
        self.assertEqual(self.req("b", "poll").json["state"], "accepted")

    def test_expired_room_cannot_be_recreated_by_a_delayed_invite(self):
        self.invite()
        self.clock += 76
        self.assertEqual(self.invite().status_code, 410)
        self.assertFalse(self.relay.rooms)
        self.assertFalse(self.relay.by_user)

    def test_ended_markers_are_bounded_and_expire_without_another_request(self):
        with patch("jimi_private_relay._MAX_ENDED", 3):
            for number in range(5):
                self.assertEqual(self.req("a", "leave", session=f"{number:032x}").status_code, 200)
            self.assertEqual(len(self.relay.ended), 3)
        self.relay.close()
        self.assertFalse(self.relay.ended)
        with patch("jimi_private_relay._ENDED_TTL", .03):
            import time
            self.relay.now = time.monotonic
            self.req("a", "leave", session=self.sid)
            deadline = time.monotonic() + 2
            while self.relay.ended and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertFalse(self.relay.ended)

    def test_invalid_leave_identifier_is_rejected_even_without_a_room(self):
        self.assertEqual(self.req("a", "leave", session="invalid").status_code, 400)

    def test_login_scope_does_not_accept_chat_token_for_other_accounts_or_password_as_bearer(self):
        self.tokens["a"] = "pa"
        self.assertEqual(self.req("a","poll").status_code,401)
        result = self.api.post("/api/private_chat/grant",json={"phone":"a","password":"bad"})
        self.assertEqual(result.status_code,401)
        result = self.api.post("/api/private_chat/grant",json={"phone":"a","password":"pa"})
        self.tokens["a"] = result.json["private_chat_token"]
        self.assertEqual(self.req("a","poll").status_code,200)
        self.users["a"] = "changed"
        self.assertEqual(self.req("a","poll").status_code,401)


if __name__ == "__main__":
    unittest.main()
