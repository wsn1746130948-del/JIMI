# 测试阅读说明：本文件覆盖“服务端申诉次数和处理权限”的回归场景。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Exercise the real ban gate, login, moderation and appeal routes in memory."""
import ast
import concurrent.futures
import copy
import unittest

from jimi_ban_appeals_server import AppealError, BanAppeals
from test_ban_reason_server import NOW, REPOSITORY, isolated_server


class BanAppealTests(unittest.TestCase):
    def setUp(self):
        self.env, self.db, self.rules, self.client = isolated_server()
        self.db["uids"]["accounts"]["friend"] = "00002"
        self.now = NOW
        self.store = self.make_store()
        self.store.install(self.env["app"])
        tree = ast.parse((REPOSITORY / "123.py").read_text(encoding="utf-8"))
        policy_gate = next(node for node in tree.body
                           if isinstance(node, ast.FunctionDef) and node.name == "enforce_policy_acceptance")
        exec(compile(ast.Module([policy_gate], []), "isolated-policy-gate", "exec"), self.env)
        self.env["policy_status"] = lambda phone: {"policy_required": True}

    def make_store(self):
        return BanAppeals(lock=self.env["DB_LOCK"], users=lambda: self.db["users"],
                          uids=lambda: self.db["uids"]["accounts"], bans=self.env["load_account_bans"],
                          save_bans=lambda data: self.env["save_db"]("bans", data),
                          details=self.env["account_ban_details"], now=lambda: self.now)

    def ban(self, mode="full"):
        self.env["set_account_ban"]("fixture", 1, "天", now=self.now, mode=mode, reason="违规内容")

    def login(self, phone="fixture"):
        response = self.client.post("/api/login", json={"phone": phone, "password": phone + "-password"})
        self.assertEqual(response.json["status"], "success")
        return {"phone": phone, "appeal_token": response.json["appeal_token"]}

    def post(self, endpoint, data):
        return self.client.post("/api/ban_appeals/" + endpoint, json=data,
                                headers={"X-Jimi-Account": data.get("phone", "")})

    def submit(self):
        auth = self.login()
        state = self.post("status", auth).json
        data = {**auth, "ban_id": state["account_ban"]["ban_id"], "reason": "请核对聊天记录"}
        response = self.post("submit", data)
        self.assertEqual(response.status_code, 200, response.json)
        return data, response.json["appeal"]

    def test_approval_unbans_only_owner_and_reports_local_reason(self):
        self.ban()
        data, appeal = self.submit()
        self.assertEqual(appeal["status"], "pending")
        self.assertEqual(len(self.store.list_appeals()), 1)
        self.assertEqual(self.post("submit", data).json["appeal"]["id"], appeal["id"])
        self.assertEqual(self.client.post("/api/send_msg", json={"sender": "fixture"}).status_code, 403)
        with self.assertRaises(AppealError):
            self.store.review(appeal["id"], "approved", "  ")
        self.store.review(appeal["id"], "approved", "核实为误判")
        state = self.post("status", data).json
        self.assertIsNone(state["account_ban"])
        self.assertEqual(state["appeal"]["status"], "approved")
        self.assertEqual(state["appeal"]["decision_reason"], "核实为误判")
        self.assertIsNone(self.env["account_ban_status"]("fixture"))
        self.assertEqual(self.db["bans"]["fixture"]["history"][-1]["action"], "解除封禁")
        # Retrying after approval is idempotent.
        self.assertEqual(self.post("submit", data).json["appeal"], state["appeal"])
        heartbeat = self.client.post("/api/heartbeat", json={"phone": "fixture"}).json
        self.assertNotIn("appeal", heartbeat)
        self.assertNotIn("核实为误判", str(heartbeat))
        self.assertIsNone(self.post("status", self.login("friend")).json["appeal"])
        self.assertEqual(self.post("submit", {**data, "phone": "friend"}).status_code, 401)
        self.assertEqual(self.client.post("/api/ban_appeals/review", json=data).status_code, 404)

    def test_rejection_keeps_chat_ban_and_reason_available_after_restart(self):
        self.ban("chat")
        data, appeal = self.submit()
        for note in (None, " \n ", "字" * 1001):
            with self.assertRaises(AppealError):
                self.store.review(appeal["id"], "rejected", note)
        self.store.review(appeal["id"], "rejected", "经复核处罚成立")
        with self.assertRaises(AppealError):
            self.store.review(appeal["id"], "approved", "重复审核")
        self.assertEqual(self.client.post("/api/send_msg", json={"sender": "fixture"}).json["code"], "ACCOUNT_BANNED")
        # A fresh server process has a new signing key but retains the decision.
        restarted = self.make_store()
        with self.assertRaises(AppealError):
            restarted.handle(data, submit=False)
        state = restarted.handle({"phone": "fixture", "password": "fixture-password"}, submit=False)
        self.assertEqual(state["account_ban"]["mode"], "chat")
        self.assertEqual(state["appeal"]["decision_reason"], "经复核处罚成立")
        self.assertEqual(state["appeal"]["status"], "rejected")

    def test_three_attempts_per_ban_with_idempotent_rejections_and_concurrent_followups(self):
        self.ban()
        data, first = self.submit()
        last = first
        for expected in (1, 2, 3):
            self.store.review(last["id"], "rejected", "证据不足")
            reviewed = self.store.handle(data, submit=False)
            self.assertEqual(reviewed["attempts_used"], expected)
            self.assertEqual(reviewed["can_submit"], expected < 3)
            self.assertEqual(self.store.handle(data, submit=True)["appeal"], reviewed["appeal"])
            data = {**data, "after_appeal_id": last["id"]}
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                replies = list(pool.map(lambda _: self.store.handle(data, submit=True), range(5)))
            self.assertEqual(len({r["appeal"]["id"] for r in replies}), 1)
            last = replies[0]["appeal"]
        self.assertEqual(len(self.store.list_appeals()), 3)
        self.ban()
        fresh = self.store.handle(data, submit=False)
        self.assertEqual(fresh["attempts_used"], 0)
        self.assertTrue(fresh["can_submit"])

    def test_receipt_reveals_only_one_decision_and_survives_process_restart(self):
        self.ban()
        proof = self.login()
        active = self.post("status", proof).json["account_ban"]
        secret = "ab" * 32
        issued = self.post("submit", {**proof, "ban_id": active["ban_id"], "reason": "私密内容", "receipt": secret}).json
        item_id = issued["appeal"]["id"]
        receipt = {"phone": "fixture", "decision_receipt": secret}
        self.assertEqual(self.post("status", receipt).json["decision"]["status"], "pending")
        self.assertNotIn(secret, str(self.db["bans"]))
        self.assertNotIn("receipt_hash", str(self.store.list_appeals()))
        self.assertEqual(self.post("submit", receipt | {"ban_id": active["ban_id"], "reason": "x"}).status_code, 401)
        self.assertEqual(self.post("status", {**receipt, "phone": "friend"}).status_code, 403)
        self.store.review(item_id, "rejected", "维持处罚")
        result = self.make_store().handle(receipt, submit=False)
        self.assertEqual(result, {"status": "success", "decision": {"status": "rejected", "id": item_id,
                                                                   "decision_reason": "维持处罚"}})
        self.db["uids"]["accounts"]["fixture"] = "00003"
        self.assertEqual(self.post("status", receipt).status_code, 403)

    def test_false_login_or_spoofed_account_header_cannot_create_or_read(self):
        self.ban()
        for payload in ({}, {"phone": "nonexistent"}, {"phone": []}, {"phone": "fixture", "password": ""}):
            result = self.client.post("/api/login", json=payload)
            self.assertEqual(result.json["status"], "error")
            self.assertNotIn("appeal_token", result.json)
        for data in ({"phone": "fixture"}, self.login("friend") | {"phone": "fixture"},
                     {"phone": "fixture", "password": "wrong"}):
            self.assertEqual(self.post("status", data).status_code, 401)
            self.assertEqual(self.post("submit", data | {"reason": "x"}).status_code, 401)
        auth = self.login()
        self.assertEqual(self.post("status", {"phone": "fixture", "password": "错的"}).json["msg"], "密码错误。")
        self.assertIn("验证", self.post("status", {"phone": "fixture", "appeal_token": "expired"}).json["msg"])
        self.db["users"]["fixture"] = "new-password"
        self.assertEqual(self.post("status", auth).status_code, 401)
        self.assertEqual(self.post("status", {"phone": "fixture", "password": "new-password"}).status_code, 200)

    def test_same_phone_reregistration_cannot_reuse_appeal_or_previous_token(self):
        self.ban()
        data, appeal = self.submit()
        self.db["users"].pop("fixture")
        self.assertEqual(self.post("status", data).status_code, 401)
        self.db["users"]["fixture"] = "fixture-password"
        self.db["uids"]["accounts"]["fixture"] = "00003"
        self.assertEqual(self.post("status", data).status_code, 401)
        state = self.post("status", self.login()).json
        self.assertIsNone(state["appeal"])
        self.assertNotEqual(state["account_ban"]["ban_id"], data["ban_id"])
        self.assertEqual(self.store.list_appeals()[0]["status"], "expired")
        with self.assertRaises(AppealError):
            self.store.review(appeal["id"], "approved", "已经换人")
        self.assertIsNotNone(self.env["account_ban_status"]("fixture"))

    def test_same_time_reban_and_manual_release_cannot_be_undone_by_old_appeal(self):
        self.ban()
        data, first = self.submit()
        self.ban()
        self.assertEqual(self.post("submit", data).status_code, 409)
        with self.assertRaises(AppealError):
            self.store.review(first["id"], "approved", "旧处罚已失效")
        data, second = self.submit()
        self.assertNotEqual(first["ban_id"], second["ban_id"])
        self.env["release_account_ban"]("fixture")
        self.assertEqual(self.post("status", data).json["appeal"]["status"], "expired")
        with self.assertRaises(AppealError):
            self.store.review(second["id"], "approved", "已人工解封")

    def test_legacy_ban_and_expiration(self):
        self.db["bans"]["fixture"] = {"mode": "chat", "until": str(self.now + 80)}
        data, _ = self.submit()
        self.assertEqual(self.post("status", data).json["account_ban"]["ban_id"], data["ban_id"])
        self.now += 81
        state = self.post("status", data).json
        self.assertIsNone(state["account_ban"])
        self.assertEqual(state["appeal"]["status"], "expired")
        with self.assertRaises(AppealError):
            self.store.review(state["appeal"]["id"], "approved", "已到期")

    def test_retries_concurrent_review_and_failed_write(self):
        self.ban()
        data, appeal = self.submit()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.store.handle(data, submit=True), range(8)))
        self.assertEqual({r["appeal"]["id"] for r in results}, {appeal["id"]})
        self.assertEqual(len(self.store.list_appeals()), 1)
        before = copy.deepcopy(self.db["bans"])
        save = self.store.save_bans
        def fail(_):
            raise OSError("模拟写入失败")
        self.store.save_bans = fail
        with self.assertRaises(OSError):
            self.store.review(appeal["id"], "approved", "复核通过")
        self.assertEqual(self.db["bans"], before)
        self.store.save_bans = save
        def decide(outcome):
            try:
                self.store.review(appeal["id"], outcome, "管理员复核意见")
                return True
            except AppealError:
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(decide, ["approved", "rejected"])), [False, True])

    def test_reason_length_and_unbanned_accounts(self):
        auth = self.login()
        self.assertEqual(self.post("submit", {**auth, "reason": "测试", "ban_id": "old"}).status_code, 409)
        self.ban()
        current = self.post("status", auth).json["account_ban"]["ban_id"]
        for text in (None, "  ", "字"*1001):
            self.assertEqual(self.post("submit", {**auth, "ban_id": current, "reason": text}).status_code, 400)
        self.assertEqual(self.store.list_appeals(), [])


if __name__ == "__main__":
    unittest.main()
