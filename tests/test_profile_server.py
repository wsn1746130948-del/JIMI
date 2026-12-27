"""Check portrait transactions and admin boundaries with synthetic accounts only."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from flask import Flask, jsonify

from jimi_ban_appeals_server import AccountProof
from jimi_oxygen_server import OxygenError
from jimi_profile_server import PortraitStore, install_portraits
from jimi_personalization_sync import Journal, chat_candidates
from jimi_remote_admin import PREFIX, install_remote_admin


NOW = 1_800_000_000_123
STREAM = "a" * 64
PHONE, OTHER = "fixture-only-a", "fixture-only-b"
PRIVATE_TEXT = "fixture-original-chat-private"


def batch(number, *, phone=PHONE, score=15, label="anime", version=0, epoch=0, cursors=None):
    return {"phone": phone, "epoch": epoch, "version": version, "request_id": f"{number:032x}",
            "labels": [{"category": "interest", "label": label, "score": score, "state": "learning",
                        "updated_at": NOW - 10, "observations": 2, "days": 1, "last_day": NOW // 86_400_000}],
            "cursors": cursors or []}


def window(after, through):
    return [{"stream": STREAM, "after": after, "through": through}]


class ServerPortraitTests(unittest.TestCase):
    def setUp(self):
        output = Path("D:/JIMI测试输出")
        output.mkdir(parents=True, exist_ok=True)
        temporary = TemporaryDirectory(prefix="portraits-", dir=output)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = PortraitStore(self.root / "portrait.sqlite3", now=lambda: NOW / 1000)
        self.users = {PHONE: "fixture-only-password-a", OTHER: "fixture-only-password-b"}
        self.uids = {PHONE: "00001", OTHER: "00002"}
        self.bans, self.policies = {}, {}
        self.lock = threading.RLock()
        proof = AccountProof(self.lock, lambda: self.users, lambda: self.uids, scope="oxygen",
                             error_code="OXYGEN_AUTH_REQUIRED", error_type=OxygenError)
        oxygen = SimpleNamespace(proof=proof, ban=self.bans.get, policy=lambda phone: self.policies.get(phone, {}))
        self.app = Flask("isolated-portrait-tests")
        self.app.testing = True
        install_portraits(self.app, self.store, oxygen)

        @self.app.post("/api/login")
        def login():
            return jsonify(status="success")

        proof.install(self.app)
        stores = {"users": self.users, "uids": {"accounts": self.uids},
                  "profiles": {PHONE: "测试甲", OTHER: "测试乙"}}
        self.admin = install_remote_admin(self.app, {
            "BASE_DIR": self.root, "DB_LOCK": self.lock, "portrait_store": self.store,
            "USER_DB": "users", "UID_DB": "uids", "PROFILE_DB": "profiles",
            "load_db": lambda path, default: stores.get(path, default),
        })
        self.admin.set_enabled(True)
        self.admin.accounts.create("portrait-admin", "demo-strong-test-only")
        token = self.admin.accounts.login("portrait-admin", "demo-strong-test-only")["token"]
        self.admin_headers = {"Authorization": "Bearer " + token}
        self.client = self.app.test_client()
        self.headers = {phone: {"X-JIMI-Oxygen-Token": self.client.post("/api/login", json={
            "phone": phone, "password": password}).json["oxygen_token"]}
            for phone, password in self.users.items()}

    def post(self, data, *, endpoint="/api/portrait", owner=PHONE):
        return self.client.post(endpoint, json=data, headers=self.headers[owner])

    def test_detailed_public_labels_work_in_both_admin_clients_and_old_readers(self):
        base = self.post(batch(1)).json["portrait"]
        self.assertEqual(base["detail_version"], 1)
        for number, label in enumerate(("game_genshin", "game_open_world"), start=2):
            self.assertEqual(self.post(batch(number, label=label, version=number-1)).status_code, 200)
        self.assertEqual(self.post(batch(4, label=PRIVATE_TEXT, version=3)).status_code, 400)
        endpoint = PREFIX + f"/users/{PHONE}/portrait"
        args = dict(headers=self.admin_headers, environ_overrides={"jimi.secure_channel": True})
        legacy = self.client.get(endpoint, **args).json["portrait"]
        current = self.client.get(endpoint, query_string={"detail_version": 1}, **args).json["portrait"]
        self.assertEqual([row["label"] for row in legacy["labels"]], ["anime"])
        self.assertEqual(current, self.store.admin_view(self.uids[PHONE]))
        self.assertEqual({row["label"] for row in current["labels"]}, {"anime", "game_genshin", "game_open_world"})
        self.assertEqual(self.store.get(self.uids[OTHER])["labels"], [])
        def owner_labels(headers):
            profile = self.client.get("/api/portrait", query_string={"phone": PHONE}, headers=headers).json["portrait"]
            return {row["label"] for row in profile["labels"]}
        self.assertEqual(owner_labels(self.headers[PHONE]), {"anime"})
        self.assertEqual(owner_labels(self.headers[PHONE] | {"X-JIMI-Portrait-Version": "1"}),
                         {"anime", "game_genshin", "game_open_world"})

    def test_lost_response_retries_and_concurrent_other_device_updates(self):
        one, two = [NOW - 500, "1" * 32], [NOW - 300, "2" * 32]
        earlier, overlapping = batch(1, cursors=window(None, one)), batch(2, cursors=window(None, two))
        self.assertEqual(self.post(earlier).status_code, 200)
        conflict = self.post(overlapping)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json["portrait"]["cursors"], {STREAM: one})
        overlapping.update(version=1, cursors=window(one, two))
        self.assertEqual(self.post(overlapping).status_code, 200)
        duplicate = self.post(earlier)
        self.assertTrue(duplicate.json["duplicate"])
        self.assertEqual(duplicate.json["portrait"]["version"], 2)
        self.assertEqual(self.post(earlier | {"version": 2}).json["code"], "PORTRAIT_REQUEST_REUSED")
        stale_cursor = batch(3, version=2, cursors=window(one, [NOW - 100, "3" * 32]))
        self.assertEqual(self.post(stale_cursor).json["code"], "PORTRAIT_CONFLICT")
        self.assertEqual(self.store.get(self.uids[PHONE])["version"], 2)

    def test_same_version_competition_can_merge_labels(self):
        ready = threading.Barrier(2)

        def send(data):
            client = self.app.test_client()
            ready.wait(timeout=3)
            return data, client.post("/api/portrait", json=data, headers=self.headers[PHONE])

        with ThreadPoolExecutor(max_workers=2) as workers:
            responses = list(workers.map(send, (batch(1), batch(2, label="music"))))
        self.assertEqual(sorted(response.status_code for _, response in responses), [200, 409])
        retry = next(data for data, response in responses if response.status_code == 409)
        view = self.post(retry | {"version": 1}).json["portrait"]
        self.assertEqual({entry["label"] for entry in view["labels"]}, {"anime", "music"})

    def test_pending_chat_reports_actual_inserts_independently_of_queue_capacity(self):
        journal = Journal(self.root / "device.sqlite3", PHONE)
        first, second, third = [(STREAM, NOW, f"{index:032x}", "sports") for index in range(1, 4)]
        confirmed = ("b" * 64, NOW, "c" * 32, "music")
        journal._change(lambda state: state.update(snapshot={"cursors": {confirmed[0]: list(confirmed[1:3])}}))
        with patch("jimi_personalization_sync._MAX_PENDING", 2), patch("jimi_personalization_sync._now", return_value=NOW):
            self.assertEqual(journal.add_chat([first], report_change=True), (True, True))
            self.assertEqual(journal.add_chat([first, confirmed], report_change=True), (True, False))
            self.assertIs(journal.add_chat([confirmed]), True)
            self.assertEqual(journal.add_chat([second, third], report_change=True), (False, True))
            self.assertEqual(journal.add_chat([third], report_change=True), (False, False))
            self.assertIs(journal.add_chat([third]), False)
            self.assertEqual(journal.add_chat([], report_change=True), (True, False))
            self.assertEqual(journal.pending_conversation_scores(), {"sports": (4, NOW / 1000)})

    def test_two_clients_share_one_message_score_and_clear_history_barrier(self):
        android = Journal(self.root / "android.sqlite3", PHONE)
        desktop = Journal(self.root / "desktop.sqlite3", PHONE)
        envelopes = []
        clock = [NOW]
        self.store.now = lambda: clock[0] / 1000
        lost = False

        def request(_address, phone, _token, path="", payload=None):
            nonlocal lost
            endpoint = "/api/portrait" + path
            if payload is None:
                response = self.client.get(endpoint, query_string={"phone": phone}, headers=self.headers[phone])
            else:
                envelopes.append(payload)
                response = self.post({**payload, "phone": phone}, endpoint=endpoint)
                if lost and response.status_code == 200:
                    lost = False
                    raise OSError("synthetic lost reply")
            return response.status_code, response.json["portrait"]

        def sync(journal):
            journal.sync("https://fixture.invalid", PHONE, "synthetic", request=request)

        def own(identifier, when, sender=PHONE):
            return {"id": identifier, "created_at": when, "sender": sender,
                    "type": "text", "msg": "本周的动漫 " + PRIVATE_TEXT}

        def observe(journal, *items):
            journal.add_chat(chat_candidates(self.uids[PHONE], "group", "group-fixture", PHONE, items,
                                             after=journal.analysis_floor()))

        def both_admin_scores(expected):
            packet = self.client.get(PREFIX + f"/users/{PHONE}/portrait", headers=self.admin_headers,
                                     environ_overrides={"jimi.secure_channel": True}).json["portrait"]
            local = self.admin.portrait(PHONE, actor={
                "id": "local", "username": "local", "session_id": "local"
            })["portrait"]
            self.assertEqual(packet, local)
            self.assertEqual([item["score"] for item in packet["labels"]], expected)
            self.assertNotIn(PRIVATE_TEXT, repr(packet))

        first = own("f" * 32, NOW - 20)
        second = own("e" * 32, NOW - 10)
        group_peer = own("a" * 32, NOW - 30, sender=OTHER)
        with patch("jimi_personalization_sync._now", side_effect=lambda: clock[0]):
            sync(android)
            sync(desktop)
            observe(android, first, group_peer)
            observe(desktop, first)
            lost = True
            with self.assertRaisesRegex(OSError, "lost reply"):
                sync(android)
            sync(desktop)
            sync(android)
            self.assertGreaterEqual(len({batch["request_id"] for batch in envelopes}), 2)
            both_admin_scores([2])

            observe(desktop, second)
            sync(desktop)
            sync(android)
            both_admin_scores([4])

            clock[0] += 1000
            android.queue_reset()
            sync(android)
            # The stale client has both old messages and unsubmitted old events.
            desktop.add_category("music", 2, NOW)
            observe(desktop, first, second)
            sync(desktop)
            with patch("jimi_personalization.text_category") as classify_old:
                observe(desktop, first, second)
                classify_old.assert_not_called()
            sync(desktop)
            both_admin_scores([])
            clock[0] += 2
            observe(desktop, own("c" * 32, clock[0] - 1))
            sync(desktop)
            both_admin_scores([2])

            android.queue_reset(rebuild=True)
            sync(android)
            observe(android, first, second)
            sync(android)
            both_admin_scores([4])
        self.assertNotIn(PRIVATE_TEXT, repr(envelopes))
        self.assertNotIn(first["id"], repr(envelopes))
        self.assertNotIn(PRIVATE_TEXT.encode(), self.store.path.read_bytes())

    def test_reset_rejects_old_device_and_history_until_explicit_rebuild(self):
        one = [NOW - 500, "1" * 32]
        old = batch(1, cursors=window(None, one))
        self.assertEqual(self.post(old).status_code, 200)
        clear = {"phone": PHONE, "epoch": 0, "request_id": "a" * 32}
        first = self.post(clear, endpoint="/api/portrait/reset")
        self.assertEqual(first.json["portrait"]["history_floor"], NOW)
        self.assertEqual(first.json["portrait"]["labels"], [])
        self.assertTrue(self.post(clear, endpoint="/api/portrait/reset").json["duplicate"])
        self.assertEqual(self.post(old).status_code, 409)
        still_old = batch(2, epoch=1, version=2, cursors=window(None, one))
        self.assertEqual(self.post(still_old).status_code, 409)
        rebuild = self.post(clear | {"epoch": 1, "request_id": "b" * 32, "rebuild": True}, endpoint="/api/portrait/reset")
        self.assertEqual(rebuild.json["portrait"]["history_floor"], 0)
        self.assertEqual(self.post(still_old | {"epoch": 2, "version": 3}).status_code, 200)
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM portraits").fetchone(), (1,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM portrait_receipts").fetchone(), (1,))

    def test_reset_and_receipt_are_atomic(self):
        old_write = self.store._write

        def fail_after_write(*args):
            old_write(*args)
            raise sqlite3.OperationalError("fixture test write interruption")

        with patch.object(self.store, "_write", side_effect=fail_after_write):
            failed = self.post(batch(1))
        self.assertEqual(failed.status_code, 503)
        self.assertNotIn("fixture test write interruption", failed.get_data(as_text=True))
        self.assertEqual(self.store.get(self.uids[PHONE])["version"], 0)
        self.assertFalse(self.post(batch(1)).json["duplicate"])

    def test_repeated_active_observations_and_zero_decay_do_not_mutate_on_open(self):
        clock = [NOW]
        self.store.now = lambda: clock[0] / 1000
        journal = Journal(self.root / "device.sqlite3", PHONE)

        def request(_address, phone, _token, path="", payload=None):
            if payload is None:
                return 200, self.store.get(self.uids[phone])
            view, _ = self.store.update(self.uids[phone], {**payload, "phone": phone})
            return 200, view

        with patch("jimi_personalization_sync._now", side_effect=lambda: clock[0]):
            for day in range(3):
                clock[0] = NOW + day * 86_400_000
                journal.add_category("anime", 4)
                journal.sync("https://fixture.invalid", PHONE, "synthetic", request=request)
        current = self.store.admin_view(self.uids[PHONE])
        self.assertEqual(current["labels"][0]["state"], "active")
        clock[0] += 365 * 86_400_000
        cold = self.store.admin_view(self.uids[PHONE])
        self.assertEqual(cold["version"], current["version"])
        self.assertEqual((cold["labels"][0]["score"], cold["labels"][0]["state"]), (0, "zero"))
        self.assertEqual(self.store.admin_view(self.uids[PHONE]), cold)

    def test_strict_whitelist_rejects_raw_text_and_invalid_fields(self):
        for invalid in (batch(1) | {"text": PRIVATE_TEXT}, batch(1, label=PRIVATE_TEXT),
                        batch(1, score=True), batch(1) | {"cursors": window(None, [NOW, PRIVATE_TEXT])}):
            with self.subTest(fields=list(invalid)):
                response = self.post(invalid)
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(PRIVATE_TEXT, response.get_data(as_text=True))
        self.assertEqual(self.store.get(self.uids[PHONE])["labels"], [])
        self.assertNotIn(PRIVATE_TEXT.encode(), self.store.path.read_bytes())

    def test_selected_portrait_admin_grant_and_minimal_audit(self):
        self.assertEqual(self.post(batch(1, cursors=window(None, [NOW - 1, "1" * 32]))).status_code, 200)
        self.assertEqual(self.post(batch(2, phone=OTHER, label="music"), owner=OTHER).status_code, 200)
        chosen = PREFIX + f"/users/{PHONE}/portrait"
        env = {"jimi.secure_channel": True}
        self.assertEqual(self.client.get(chosen, headers=self.admin_headers).status_code, 403)
        self.assertEqual(self.client.get(chosen, headers=self.headers[PHONE], environ_overrides=env).status_code, 401)
        reply = self.client.get(chosen, headers=self.admin_headers, environ_overrides=env)
        self.assertEqual(reply.json["user"], {"phone": PHONE, "nickname": "测试甲"})
        self.assertEqual(set(reply.json["portrait"]), {"labels", "synced_at", "version"})
        self.assertEqual(set(reply.json["portrait"]["labels"][0]), {"category", "label", "score", "state", "updated_at"})
        self.assertEqual(reply.json["portrait"]["labels"][0]["label"], "anime")
        local = {"username": "local", "id": "local", "session_id": "local"}
        self.assertEqual(self.admin.portrait(PHONE, actor=local)["portrait"], reply.json["portrait"])
        other = self.client.get(PREFIX + f"/users/{OTHER}/portrait", headers=self.admin_headers, environ_overrides=env)
        self.assertEqual(other.json["portrait"]["labels"][0]["label"], "music")
        audits = [row for row in self.admin.accounts.audit_page()["items"] if row["action"] == "user.portrait"]
        self.assertEqual([row["target"] for row in audits], [OTHER, PHONE, PHONE])
        self.assertNotIn(STREAM, repr(audits))
        self.assertNotIn("anime", repr(audits))
        self.assertNotIn("music", repr(audits))

    def test_interest_summary_is_selected_admin_only_and_excludes_local_device_data(self):
        for uid, label in enumerate(("games", "game_genshin", "music_rock"), start=1):
            data = batch(uid, label=label, version=uid - 1)
            if uid <= 2:
                data["labels"][0].update(score=24 + uid, state="active", days=3, observations=4)
            self.assertEqual(self.post(data).status_code, 200)
        self.assertEqual(self.post(batch(4, phone=OTHER, label="tech_hardware"), owner=OTHER).status_code, 200)
        path = PREFIX + f"/users/{PHONE}/portrait"
        env = {"jimi.secure_channel": True}
        expected = "较稳定的兴趣包括《原神》。正在积累的兴趣线索有摇滚乐。"
        args = dict(headers=self.admin_headers, environ_overrides=env, query_string={"detail_version": 1})
        self.assertEqual(self.client.get(path, **args).json["interest_summary"], expected)
        local = {"username": "local", "id": "local", "session_id": "local"}
        self.assertEqual(self.admin.portrait(PHONE, actor=local)["interest_summary"], expected)
        other = self.client.get(PREFIX + f"/users/{OTHER}/portrait", **args).json
        self.assertEqual(other["interest_summary"], "正在积累的兴趣线索有电脑硬件。")
        self.assertNotIn("interest_summary", self.client.get(path, headers=self.admin_headers,
                         environ_overrides=env).json)
        for phone in (PHONE, OTHER):
            ordinary = self.client.get("/api/portrait", query_string={"phone": phone},
                                       headers=self.headers[phone] | {"X-JIMI-Portrait-Version": "1"}).json
            self.assertNotIn("interest_summary", ordinary)
            self.assertNotIn("summary", ordinary["portrait"])
        self.assertEqual(self.client.get(path, headers=self.headers[PHONE], environ_overrides=env).status_code, 401)
        self.assertEqual(self.post(batch(5, version=3, label="app_weread")).status_code, 400)
        self.assertEqual(self.post(batch(6, version=3, label="slot:morning:app_weread")).status_code, 400)
        self.assertNotIn(expected, repr(self.admin.accounts.audit_page()["items"]))

    def test_token_owner_or_banned_can_only_erase_their_own_portrait(self):
        stolen = self.client.get("/api/portrait", query_string={"phone": OTHER}, headers=self.headers[PHONE])
        self.assertEqual(stolen.status_code, 401)
        self.assertEqual(self.post(batch(1, phone=OTHER)).status_code, 401)
        self.assertEqual(self.post(batch(2)).status_code, 200)
        self.bans[PHONE] = {"mode": "full"}
        self.assertEqual(self.post(batch(3, version=1)).status_code, 403)
        reset = {"phone": PHONE, "epoch": 0, "request_id": "c" * 32}
        self.assertEqual(self.post(reset | {"phone": OTHER}, endpoint="/api/portrait/reset").status_code, 401)
        self.assertEqual(self.post(reset | {"rebuild": True}, endpoint="/api/portrait/reset").status_code, 403)
        self.assertEqual(self.post(reset, endpoint="/api/portrait/reset").status_code, 200)
        self.assertEqual(self.store.get(self.uids[PHONE])["labels"], [])


if __name__ == "__main__":
    unittest.main()
