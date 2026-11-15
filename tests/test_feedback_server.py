# 测试阅读说明：本文件覆盖“反馈存储、受理及已解决状态”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Isolated HTTP, persistence and remote-console checks for feedback."""
import base64
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

from flask import Flask, jsonify, request
from PIL import Image

from jimi_ban_appeals_server import BanAppeals
from jimi_feedback_server import FeedbackError, FeedbackService
from jimi_remote_admin import PREFIX
import test_remote_actions as remote_fixtures


def photo():
    raw = io.BytesIO()
    Image.new("RGB", (16, 16), (1, 2, 3)).save(raw, format="PNG")
    return base64.b64encode(raw.getvalue()).decode()


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        target = Path(__file__).resolve().parents[1] / "build"
        target.mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=target)
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "feedback.sqlite3"
        self.users = {"a": "pw", "b": "bp"}
        self.uids = {"a": "00001", "b": "00002"}
        self.bans, self.blocked_policy = {}, set()
        self.lock = threading.RLock()
        self.service = self.make_service()
        self.app = Flask("feedback-fixture")
        self.service.install(self.app)
        self.client = self.app.test_client()

        @self.app.post("/api/login", endpoint="login")
        def login():
            body = request.json
            success = body.get("phone") in self.users and self.users[body["phone"]] == body.get("password")
            return jsonify(status="success" if success else "error")

    def make_service(self):
        return FeedbackService(self.path, lock=self.lock, users=lambda: self.users,
                               uids=lambda: self.uids, account_ban=self.bans.get,
                               policy=lambda phone: {"policy_required": phone in self.blocked_policy})

    def submit(self, **values):
        body = dict(phone="a", password="pw", request_id=uuid.uuid4().hex, category="bug", content="fixture report",
                    images=[], diagnostics="fixture-log")
        return self.client.post("/api/feedback/submit", json={**body, **values})

    def test_own_history_and_admin_transitions_after_restart(self):
        image = photo()
        created = self.submit(images=[image]).json
        item = created["feedback"]
        self.assertNotIn("diagnostics", item)
        self.assertEqual(item["images"], [image])
        restarted = self.make_service()
        self.assertEqual(restarted.admin_list("new")[0]["id"], item["id"])
        self.assertNotIn("content", restarted.admin_list("new")[0])
        self.assertEqual(restarted.admin_detail(item["id"])["diagnostics"], "fixture-log")
        restarted.accept(item["id"])
        with self.assertRaises(FeedbackError):
            restarted.accept(item["id"])
        with self.assertRaises(FeedbackError):
            restarted.resolve(item["id"], "   ")
        restarted.resolve(item["id"], "处理结果")
        self.assertEqual(restarted.admin_list("pending"), [])
        body = {"id": item["id"], "phone": "a", "feedback_token": created["feedback_token"]}
        result = self.client.post("/api/feedback/detail", json=body).json["feedback"]
        self.assertEqual((result["status"], result["resolution"]), ("resolved", "处理结果"))
        self.assertNotIn("fixture-log", json.dumps(result))
        body.update(phone="b", password="bp")
        self.uids["b"] = self.uids["a"]  # An inconsistent restored UID map must not leak content.
        self.assertEqual(self.client.post("/api/feedback/detail", json=body).status_code, 404)
        self.uids["a"] = "00003"
        self.assertEqual(self.client.post("/api/feedback/detail", json=dict(body,phone="a",password="pw")).status_code, 404)

    def test_registered_owner_proof_and_gate_ignore_forged_headers(self):
        token = self.client.post("/api/login", json={"phone":"a","password":"pw"}).json["feedback_token"]
        auth = {"phone":"a", "feedback_token":token}
        self.assertEqual(self.client.post("/api/feedback/list", json=auth).status_code, 200)
        self.assertEqual(self.client.post("/api/feedback/list", json={"phone":"a","appeal_token":token}).status_code, 401)
        self.assertEqual(self.client.post("/api/feedback/list", json={"phone":"b","feedback_token":token}).status_code, 401)
        self.bans["a"] = {"mode":"full"}
        self.assertEqual(self.client.post("/api/feedback/list", json=auth, headers={"X-Jimi-Account":"b"}).status_code, 403)
        self.bans.clear(); self.blocked_policy.add("a")
        self.assertEqual(self.client.post("/api/feedback/list", json=auth).json["code"], "POLICY_REQUIRED")
        self.blocked_policy.clear(); self.users["a"] = "otherpw"
        self.assertEqual(self.client.post("/api/feedback/list", json=auth).status_code, 401)

    def test_duplicate_requests_and_pagination(self):
        data = {"phone":"a", "password":"pw", "request_id":uuid.uuid4().hex, "category":"bug",
                "content":"fixture", "diagnostics":"diagnostics"}
        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(lambda _: self.service._handle("submit", data)["feedback"]["id"], range(8)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(self.submit(**dict(data, diagnostics="different")).status_code, 409)
        for n in range(12):
            self.assertEqual(self.submit(content=f"report {n}").status_code, 200)
        first = self.client.post("/api/feedback/list", json={"phone":"a","password":"pw"}).json
        last = self.client.post("/api/feedback/list", json={"phone":"a","password":"pw","offset":10}).json
        self.assertEqual((len(first["items"]), first["has_more"], len(last["items"]), last["has_more"]), (10,True,3,False))
        self.assertNotIn("images", first["items"][0])
        self.assertNotIn("content", first["items"][0])
        self.assertFalse({r["id"] for r in first["items"]} & {r["id"] for r in last["items"]})

    def test_invalid_attachments_content_and_nonbug_logs_never_create_a_ticket(self):
        for options in ({"category":"ui"}, {"category":"wrong"}, {"request_id":"broken"},
                        {"images":["###"]}, {"images":["eA=="]}, {"content":" "},
                        {"images":[photo()]*4}, {"diagnostics":"中"*22000}, {"content":"x"*5001}):
            with self.subTest(options=list(options)):
                self.assertEqual(self.submit(**options).status_code, 400)
        self.assertEqual(self.service.admin_list("new"), [])
        self.assertEqual(self.submit(category="performance",diagnostics="").status_code, 200)


class RemoteFeedbackTests(unittest.TestCase):
    setUp = remote_fixtures.RemoteActionTests.setUp
    forms = remote_fixtures.RemoteActionTests.forms
    body = remote_fixtures.RemoteActionTests.body
    read = remote_fixtures.RemoteActionTests.read
    write = remote_fixtures.RemoteActionTests.write

    def test_review_badges_are_counts_only_and_audit_targets_have_names(self):
        users = lambda: self.read("USER_DB")
        uids = lambda: self.read("UID_DB")["accounts"]
        bans = {"a": {"ban_id": "original", "mode": "chat", "reason": "test", "until": 9999999999}}
        appeals = BanAppeals(lock=self.backend["DB_LOCK"], users=users, uids=uids,
                             bans=lambda: bans, save_bans=lambda _: None, details=lambda b: dict(b))
        store = FeedbackService(self.folder / "feedback.sqlite3", lock=self.backend["DB_LOCK"],
                                users=users, uids=uids, account_ban=lambda _: None, policy=lambda _: {})
        self.backend.update(ban_appeals=appeals, feedback_service=store, list_ban_appeals=appeals.list_appeals)
        auth = {"phone": "a", "password": "original-password"}
        feedback = store._handle("submit", dict(auth, request_id=uuid.uuid4().hex, category="bug",
            content="private feedback", diagnostics="private log", images=[]))["feedback"]
        sanction = appeals.handle(auth, submit=False)["account_ban"]["ban_id"]
        appeal = appeals.handle(dict(auth, reason="private appeal", ban_id=sanction), submit=True)["appeal"]
        counts = lambda: self.client.get(PREFIX + "/review-counts", headers=self.headers).json
        self.assertEqual(counts(), {"status": "success", "feedback": {"new": 1, "pending": 0}, "appeals": {"pending": 1}})
        self.assertEqual(self.client.get(PREFIX + "/review-counts").status_code, 401)
        store.accept(feedback["id"])
        self.assertEqual(counts()["feedback"], {"new": 0, "pending": 1})
        store.resolve(feedback["id"], "handled")
        appeals.review(appeal["id"], "rejected", "reviewed")
        self.assertEqual(counts(), {"status": "success", "feedback": {"new": 0, "pending": 0}, "appeals": {"pending": 0}})

        expected = f"{self.read('PROFILE_DB')['a']}（账号 a）的反馈"
        with patch.object(self.service.accounts, "audit_page", return_value={
                "items": [{"action": "feedback.resolve", "target": feedback["id"], "kind": "operation"}]}):
            record = self.client.get(PREFIX + "/audit", headers=self.headers).json["items"][0]
        self.assertEqual((record["action_label"], record["target_label"]), ("解决反馈", expected))
        self.assertNotIn("private", str(record))

    def test_encrypted_detail_only_media_and_audited_state_changes(self):
        store = FeedbackService(self.folder/"feedback.sqlite3", lock=self.backend["DB_LOCK"],
                                users=lambda: self.read("USER_DB"), uids=lambda: self.read("UID_DB")["accounts"],
                                account_ban=lambda _: None, policy=lambda _: {})
        self.backend["feedback_service"] = store
        for _ in range(11):
            item = store._handle("submit", {"phone":"a","password":"original-password","request_id":uuid.uuid4().hex,
                                 "category":"bug", "content":"private-body", "diagnostics":"private-log",
                                 "images":[photo()]})["feedback"]
        listing = self.client.get(PREFIX+"/sections/feedback", headers=self.headers).json
        self.assertEqual((len(listing["items"]),listing["next_cursor"]), (10,10))
        self.assertNotIn("private-", json.dumps(listing))
        route = PREFIX+"/sections/feedback/"+item["id"]
        record = self.client.get(route, headers=self.headers).json["item"]
        self.assertEqual((record["content"],record["image_count"],record["has_diagnostics"]), ("private-body",1,True))
        self.assertNotIn("diagnostics",record); self.assertNotIn("images",record)
        self.assertEqual(self.client.get(route+"/images/0",headers=self.headers).json["image"],photo())
        self.assertEqual(self.client.get(route+"/diagnostics",headers=self.headers).json["diagnostics"],"private-log")
        self.assertEqual(self.client.get(route+"/diagnostics").status_code,401)
        self.assertEqual(self.app.test_client().get(route+"/diagnostics",headers=self.headers).status_code,403)
        for action, values in (("feedback.accept",{}), ("feedback.resolve",{"resolution":"reviewed"})):
            body = self.body("feedback",action,values,item["id"])
            url=PREFIX+"/actions/"+action
            self.assertEqual(self.client.post(url,json=body,headers=self.headers).status_code,200)
            self.assertEqual(self.client.post(url,json=body,headers=self.headers).status_code,200)
        self.assertEqual(self.audit.call_count,2)
        self.assertNotIn("private-body",str(self.audit.call_args_list))
        self.assertEqual(store.admin_detail(item["id"])["status"],"resolved")

    def test_appeal_decision_uses_same_domain_and_needs_reason(self):
        ban = {"ban_id":"original","mode":"chat","until":9999999999,"appeals":[]}
        bans = {"a":ban}
        service = BanAppeals(lock=self.backend["DB_LOCK"], users=lambda:self.read("USER_DB"),
                             uids=lambda:self.read("UID_DB")["accounts"], bans=lambda:bans,
                             save_bans=lambda value:None, details=lambda b:dict(mode=b["mode"],reason="ban",until=b["until"]))
        auth = {"phone":"a","password":"original-password"}
        episode = service.handle(auth,submit=False)["account_ban"]["ban_id"]
        item = service.handle(dict(auth,reason="private-appeal",ban_id=episode),submit=True)["appeal"]
        self.backend.update(list_ban_appeals=service.list_appeals,review_ban_appeal=service.review)
        listing=self.client.get(PREFIX+"/sections/appeals",headers=self.headers).json
        self.assertEqual(listing["items"][0]["id"],item["id"])
        self.assertNotIn("private-appeal",json.dumps(listing))
        detail=self.client.get(PREFIX+"/sections/appeals/"+item["id"],headers=self.headers).json["item"]
        self.assertEqual(detail["reason"],"private-appeal")
        url=PREFIX+"/actions/appeal.approve"
        blank=self.body("appeals","appeal.approve",{"reason":" "},item["id"])
        self.assertNotEqual(self.client.post(url,json=blank,headers=self.headers).status_code,200)
        body=self.body("appeals","appeal.approve",{"reason":"review reason"},item["id"])
        self.assertEqual(self.client.post(url,json=body,headers=self.headers).status_code,200)
        self.assertTrue(ban["revoked_at"])
        self.assertNotIn("private-appeal",str(self.audit.call_args_list))
