# 测试阅读说明：本文件覆盖“会员期限、额度重置及管理员配置”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Plus administration, window resets, and duplicate-safe usage synchronization."""

import copy
import json
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

import jimi_ai
from test_ai_provider_server import isolated_server, profile


def admin_widgets(server):
    widgets = []

    class Widget:
        def __init__(self, kind, *args, **options):
            self.kind, self.options = kind, options
            self.value = options.get("value", (options.get("values") or [""])[0])
            self.children, self.destroyed = [], False
            if args and hasattr(args[0], "children"):
                args[0].children.append(self)
            widgets.append(self)

        def pack(self, **kwargs): pass
        def grid(self, **kwargs): pass
        def grid_columnconfigure(self, *args, **kwargs): pass
        def title(self, *args): pass
        def geometry(self, *args): pass
        def transient(self, *args): pass
        def grab_set(self): pass
        def configure(self, **options): self.options.update(options)
        def set(self, value): self.value = value
        def get(self): return self.value
        def delete(self, *args): self.value = ""
        def insert(self, index, value): self.value = str(value)
        def winfo_children(self): return [child for child in self.children if not child.destroyed]
        def destroy(self):
            self.destroyed = True
            for child in self.children:
                child.destroy()

    kinds = ("CTkScrollableFrame", "CTkLabel", "CTkFrame", "CTkEntry", "CTkOptionMenu",
             "CTkButton", "CTkSwitch", "CTkCheckBox", "CTkToplevel", "BooleanVar")
    server["customtkinter"] = SimpleNamespace(**{
        kind: (lambda *args, kind=kind, **kwargs: Widget(kind, *args, **kwargs)) for kind in kinds})
    server["messagebox"] = Mock()
    return widgets


class PlusServerTests(unittest.TestCase):
    def setUp(self):
        self.server, self.files, self.databases, self.client = isolated_server()
        self.now = 1800000000.0
        self.server["time"] = SimpleNamespace(time=lambda: self.now, localtime=time.localtime, strftime=time.strftime)
        self.device = "a" * 32

    def policy(self, limit=3, seconds=3600, anchor=None):
        return self.server["save_plus_policy"](limit, seconds, self.now + seconds if anchor is None and seconds else anchor)

    def status(self, device=None):
        return self.server["plus_status_for"]("fixture", self.device if device is None else device)

    def report(self, used, device=None, window=None):
        state = self.status(device)
        return {"device_id": self.device if device is None else device,
                "window_id": window or jimi_ai.quota_window(state, self.now)[0], "used": used}

    def test_grant_revoke_persists_without_erasing_consumption(self):
        self.policy()
        self.server["merge_plus_usage"]("fixture", self.report(2))
        self.server["set_user_plus"]("fixture", True, 3600)
        self.assertTrue(self.status()["enabled"])
        self.assertEqual(self.status()["expires_at"], self.now + 3600)
        saved = json.loads(self.files["plus"])
        self.assertTrue(saved["users"]["fixture"]["enabled"])
        self.server["set_user_plus"]("fixture", False)
        self.assertFalse(self.status()["enabled"])
        self.assertEqual(self.status()["used"], 2)
        with self.assertRaises(ValueError):
            self.server["set_user_plus"]("unknown-account", True, 3600)

    def test_duration_is_required_and_renewal_extends_active_membership(self):
        self.policy(seconds=0)
        self.server["merge_plus_usage"]("fixture", self.report(2))
        original = copy.deepcopy(self.files)
        for value in (None, 0, -1, True, 3.5, "3600", 10 ** 1000):
            with self.subTest(duration=value), self.assertRaises(ValueError):
                self.server["set_user_plus"]("fixture", True, value)
        self.assertEqual(self.files, original)
        self.server["set_user_plus"]("fixture", True, 3600)
        first_expiry = self.status()["expires_at"]
        self.now += 600
        self.server["set_user_plus"]("fixture", True, 7200)
        self.assertEqual(self.status()["expires_at"], first_expiry + 7200)
        self.now = first_expiry + 7200
        expired = self.status()
        self.assertFalse(expired["enabled"])
        self.assertEqual(expired["used"], 2)
        self.assertTrue(json.loads(self.files["plus"])["users"]["fixture"]["enabled"])
        self.server["set_user_plus"]("fixture", True, 86400)
        self.assertEqual(self.status()["expires_at"], self.now + 86400)
        self.assertEqual(self.status()["used"], 2)

    def test_revocation_and_legacy_no_expiry_never_grant_permanent_membership(self):
        self.policy(seconds=0)
        self.server["set_user_plus"]("fixture", True, 86400)
        self.server["set_user_plus"]("fixture", False)
        self.now += 100
        self.server["set_user_plus"]("fixture", True, 3600)
        self.assertEqual(self.status()["expires_at"], self.now + 3600)
        store = json.loads(self.files["plus"])
        store["users"]["fixture"].pop("expires_at")
        self.files["plus"] = json.dumps(store)
        self.assertFalse(self.status()["enabled"])
        self.assertNotIn("expires_at", self.status())
        for value in (0, -1, True, None, "tomorrow", float("nan"), float("inf")):
            damaged = copy.deepcopy(store)
            damaged["users"]["fixture"]["expires_at"] = value
            self.files["plus"] = json.dumps(damaged)
            with self.subTest(expiry=value), self.assertRaises(ValueError):
                self.server["load_plus_store"]()

    def test_reports_merge_device_high_watermarks_without_double_counting(self):
        self.policy(10)
        merge = self.server["merge_plus_usage"]
        merge("fixture", self.report(3))
        original = copy.deepcopy(self.files)
        merge("fixture", self.report(3))
        merge("fixture", self.report(1))
        self.assertEqual(self.files, original)
        merge("fixture", self.report(2, "b" * 32))
        self.assertEqual(self.status()["used"], 5)
        self.assertEqual(self.status()["device_used"], 3)
        merge("fixture", self.report(4))
        self.assertEqual(self.status()["used"], 6)
        self.assertEqual(self.server["plus_status_for"]("friend")["used"], 0)

    def test_reset_window_and_stale_report_do_not_restore_old_usage(self):
        self.policy()
        stale = self.report(3)
        self.server["merge_plus_usage"]("fixture", stale)
        self.now += 3600
        self.assertEqual(self.status()["used"], 0)
        self.server["merge_plus_usage"]("fixture", stale)
        self.assertEqual(self.status()["used"], 0)
        self.server["merge_plus_usage"]("fixture", self.report(1))
        self.assertEqual(self.status()["used"], 1)
        self.assertEqual(len(self.server["load_plus_store"]()["users"]["fixture"]["usage"]), 1)

    def test_limit_change_keeps_usage_but_reset_rule_change_starts_a_new_window(self):
        first = self.policy()
        self.server["merge_plus_usage"]("fixture", self.report(2))
        same_window = self.server["save_plus_policy"](10, 3600, first["reset_anchor"])
        self.assertEqual(same_window["policy_id"], first["policy_id"])
        self.assertEqual(self.status()["used"], 2)
        replacement = self.server["save_plus_policy"](10, 7200, self.now + 7200)
        self.assertNotEqual(replacement["policy_id"], first["policy_id"])
        self.assertEqual(self.status()["used"], 0)

    def test_plus_limit_defaults_to_unconfigured_and_old_usage_is_not_retroactively_billed(self):
        self.policy()
        self.server["set_user_plus"]("fixture", True, 3600)
        legacy = self.server["load_plus_store"]()
        legacy.pop("plus_question_limit", None)
        self.files["plus"] = json.dumps(legacy)
        status = self.status()
        self.assertIsNone(status["plus_question_limit"])
        self.assertEqual((status["plus_used"], status["plus_device_used"]), (0, 0))
        self.assertTrue(status["enabled"])
        self.assertEqual(json.loads(self.files["plus"]), legacy)

    def test_initial_quota_configuration_alone_does_not_move_existing_base_window(self):
        before = self.status()
        self.server["merge_plus_usage"]("fixture", dict(self.report(1), plus_used=2))
        self.server["save_plus_policy"](3, plus_question_limit=10)
        after = self.status()
        self.assertEqual(after["policy_id"], before["policy_id"])
        self.assertEqual((after["used"], after["plus_used"]), (1, 2))

    def test_paid_device_highwater_is_independent_and_legacy_reports_cannot_erase_it(self):
        self.server["save_plus_policy"](8, plus_question_limit=20)
        self.server["set_user_plus"]("fixture", True, 3600)
        report = dict(self.report(2), plus_used=4)
        merge = self.server["merge_plus_usage"]
        for _ in range(2):
            state = merge("fixture", report)
        self.assertEqual((state["used"], state["device_used"], state["plus_used"], state["plus_device_used"]),
                         (2, 2, 4, 4))
        merge("fixture", dict(self.report(1, "b" * 32), plus_used=3))
        merge("fixture", self.report(2))
        self.assertEqual((self.status()["used"], self.status()["plus_used"]), (3, 7))
        before = copy.deepcopy(self.files)
        for value in (-1, True, "3", None, 1_000_000_001):
            with self.subTest(value=value), self.assertRaises(ValueError):
                merge("fixture", dict(self.report(2), plus_used=value))
        self.assertEqual(self.files, before)

    def test_plus_policy_edits_and_renewal_keep_usage_while_window_change_resets_both(self):
        first = self.server["save_plus_policy"](3, 3600, self.now + 3600, plus_question_limit=10)
        report = dict(self.report(2), plus_used=5)
        self.server["merge_plus_usage"]("fixture", report)
        self.server["set_user_plus"]("fixture", True, 3600)
        self.server["set_user_plus"]("fixture", True, 3600)
        changed = self.server["save_plus_policy"](5, 3600, first["reset_anchor"], plus_question_limit=4)
        self.assertEqual(changed["policy_id"], first["policy_id"])
        self.assertEqual((self.status()["used"], self.status()["plus_used"]), (2, 5))
        self.server["set_user_plus"]("fixture", False)
        self.assertEqual((self.status()["used"], self.status()["plus_used"]), (2, 5))
        self.server["save_plus_policy"](5, 3600, first["reset_anchor"], plus_question_limit=None)
        self.assertIsNone(self.status()["plus_question_limit"])
        self.assertEqual(self.status()["plus_used"], 5)
        self.server["save_plus_policy"](5, 7200, self.now + 7200, plus_question_limit=12)
        self.assertEqual((self.status()["used"], self.status()["plus_used"]), (0, 0))
        self.server["merge_plus_usage"]("fixture", report)
        self.assertEqual(self.status()["plus_used"], 0)

    def test_invalid_paid_limit_and_corrupt_paid_store_do_not_overwrite_good_data(self):
        self.server["save_plus_policy"](3, plus_question_limit=8)
        original = copy.deepcopy(self.files)
        for value in (True, -1, 1.2, "10", 1_000_000_001):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.server["save_plus_policy"](3, plus_question_limit=value)
        self.assertEqual(self.files, original)
        damaged = json.loads(self.files["plus"])
        damaged["users"]["fixture"] = {"enabled": False, "plus_usage": {"window": {"bad-device": 4}}}
        self.files["plus"] = json.dumps(damaged)
        before = self.files["plus"]
        self.assertRaises(ValueError, self.server["load_plus_store"])
        self.assertEqual(self.files["plus"], before)

    def test_paid_sync_roundtrip_login_heartbeat_and_config_all_return_both_buckets(self):
        self.server["save_plus_policy"](3, plus_question_limit=10)
        payload = {"phone": "fixture", "device_id": self.device, "plus_usage": dict(self.report(1), plus_used=3)}
        result = self.client.post("/api/plus_sync", json=payload)
        self.assertEqual(result.json["plus_status"]["plus_used"], 3)
        heartbeat = self.client.post("/api/heartbeat", json={"phone": "fixture", "plus_capable": True,
            "plus_device_id": self.device, "plus_usage": dict(self.report(1), plus_used=4)})
        self.assertEqual(heartbeat.json["plus_status"]["plus_device_used"], 4)
        login = self.client.post("/api/login", json={"phone": "fixture", "password": "fixture-password",
            "plus_capable": True, "plus_device_id": self.device})
        self.assertEqual(login.json["plus_status"]["plus_question_limit"], 10)
        config = self.client.get("/api/ai_config", query_string={"plus": "1", "device_id": self.device},
            headers={"X-Jimi-Account": "fixture"})
        self.assertEqual(config.json["plus_status"]["plus_used"], 4)

    def test_admin_refresh_projects_single_validated_store_snapshot_for_all_users(self):
        self.server["save_plus_policy"](3, plus_question_limit=12)
        widgets = admin_widgets(self.server)
        original = self.server["load_plus_store"]
        store_loader = Mock(side_effect=original)
        self.server["load_plus_store"] = store_loader
        self.server["build_plus_status_tab"](object())
        refresh = next(widget.options["command"] for widget in widgets
                       if widget.kind == "CTkButton" and widget.options["text"] == "刷新用户列表")
        store_loader.reset_mock()
        refresh()
        self.assertEqual(store_loader.call_count, 1)

    def test_invalid_or_corrupt_data_is_not_silently_reset(self):
        self.policy()
        original = copy.deepcopy(self.files)
        for report in ({}, self.report(-1), self.report(True), self.report(1, "bad")):
            with self.subTest(report=report), self.assertRaises(ValueError):
                self.server["merge_plus_usage"]("fixture", report)
        self.assertEqual(self.files, original)
        self.files["plus"] = "corrupt-json"
        with self.assertRaises(ValueError):
            self.server["load_plus_store"]()
        self.assertEqual(self.files["plus"], "corrupt-json")
        self.files["plus"] = json.dumps({"schema": 1, "users": {}})
        with self.assertRaises(ValueError):
            self.server["load_plus_store"]()

    def test_failed_atomic_save_preserves_old_permissions_and_usage(self):
        self.policy()
        original = copy.deepcopy(self.files)
        with patch.dict(self.server, {"save_db": Mock(side_effect=OSError("disk full"))}):
            with self.assertRaises(OSError):
                self.server["set_user_plus"]("fixture", True, 3600)
            with self.assertRaises(OSError):
                self.server["merge_plus_usage"]("fixture", self.report(1))
        self.assertEqual(self.files, original)

    def test_plus_models_require_policy_and_are_hidden_from_old_clients(self):
        basic = profile("basic", "basic-test-key")
        premium = dict(profile("premium", "premium-test-key"), plus_only=True)
        self.server["save_ai_service_profile"](basic)
        self.server["save_ai_service_profile"](premium)
        with self.assertRaises(ValueError):
            self.server["publish_ai_services"](["basic", "premium"])
        self.policy()
        published = self.server["publish_ai_services"](["basic", "premium"], "premium")
        old = self.client.get("/api/ai_config", query_string={"schema": "2"}).json
        self.assertEqual([item["id"] for item in old["config"]["profiles"]], ["basic"])
        self.assertNotIn("premium-test-key", json.dumps(old))
        self.assertTrue(old["config"]["revision"].endswith(":basic"))
        new = self.client.get("/api/ai_config", query_string={"schema": "2", "plus": "1",
                  "device_id": self.device, "revision": old["config"]["revision"]},
                  headers={"X-Jimi-Account": "fixture"}).json
        self.assertEqual(new["config"], published)
        self.assertEqual(new["plus_status"]["free_question_limit"], 3)
        unchanged = self.client.get("/api/ai_config", query_string={"schema": "2", "plus": "1",
                  "revision": published["revision"]}, headers={"X-Jimi-Account": "fixture"}).json
        self.assertFalse(unchanged["updated"])
        self.assertIn("plus_status", unchanged)
        self.assertNotIn("api_key", json.dumps(unchanged))

    def test_explicit_sync_and_heartbeat_uploads_are_idempotent(self):
        self.policy()
        payload = {"phone": "fixture", "device_id": self.device, "plus_usage": self.report(2)}
        for _ in range(2):
            result = self.client.post("/api/plus_sync", json=payload)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json["plus_status"]["used"], 2)
        result = self.client.post("/api/heartbeat", json={"phone": "fixture", "plus_capable": True,
                     "plus_device_id": self.device, "plus_usage": self.report(3)})
        self.assertEqual(result.json["plus_status"]["used"], 3)
        self.server["set_user_plus"]("fixture", True, 3600)
        login = self.client.post("/api/login", json={"phone": "fixture", "password": "fixture-password",
                       "plus_capable": True, "plus_device_id": self.device})
        self.assertTrue(login.json["plus_status"]["enabled"])
        self.assertEqual(login.json["plus_status"]["expires_at"], self.now + 3600)
        self.now += 3600
        expired = self.client.post("/api/plus_sync", json={"phone": "fixture", "device_id": self.device})
        self.assertFalse(expired.json["plus_status"]["enabled"])
        self.assertEqual(expired.json["plus_status"]["expires_at"], self.now)
        failed = self.client.post("/api/login", json={"phone": "fixture", "password": "wrong", "plus_capable": True})
        self.assertNotIn("plus_status", failed.json)

    def test_sync_remains_available_without_unlocking_banned_business(self):
        self.policy()
        self.server["account_ban_status"].return_value = {"mode": "full", "message": "封禁", "until": self.now + 3600}
        self.server["policy_status"].return_value = {"policy_required": True}
        sync = self.client.post("/api/plus_sync", json={"phone": "fixture", "device_id": self.device})
        self.assertEqual(sync.status_code, 200)
        self.assertIn("plus_status", sync.json)
        blocked = self.client.post("/api/group_ai_ask", json={"requester": "fixture"})
        self.assertEqual(blocked.status_code, 403)

    def test_admin_policy_and_membership_callbacks_show_usage_and_preserve_limit_only_edits(self):
        self.now += 0.75
        widgets = admin_widgets(self.server)
        self.server["build_plus_status_tab"](object())
        limit, plus_limit, interval, anchor = [item for item in widgets if item.kind == "CTkEntry"]
        unit = next(item for item in widgets if item.kind == "CTkOptionMenu")
        save = next(item.options["command"] for item in widgets
                    if item.kind == "CTkButton" and item.options["text"] == "保存次数与重置规则")
        limit.set("3")
        plus_limit.set("20")
        interval.set("1")
        unit.set("小时")
        save()
        first = self.server["load_plus_store"]()
        self.assertEqual(first["reset_anchor"], int(self.now) + 3600)
        self.server["merge_plus_usage"]("fixture", self.report(2))
        limit.set("10")
        save()
        self.assertEqual(self.status()["used"], 2)
        self.assertEqual(self.status()["policy_id"], first["policy_id"])
        self.assertTrue(any("本期已用 2 次" in item.options.get("text", "")
                            for item in widgets if not item.destroyed))
        grant = next(item for item in widgets if not item.destroyed and item.kind == "CTkButton"
                     and item.options["text"] == "开通Plus")
        grant.options["command"]()
        self.assertFalse(self.status()["enabled"])
        amount = [item for item in widgets if not item.destroyed and item.kind == "CTkEntry"][-1]
        duration_unit = [item for item in widgets if not item.destroyed and item.kind == "CTkOptionMenu"][-1]
        confirm = [item for item in widgets if not item.destroyed and item.kind == "CTkButton"
                   and item.options["text"] == "确认开通／续期"][-1]
        confirm.options["command"]()
        self.assertFalse(self.status()["enabled"])
        self.server["messagebox"].showerror.assert_called_once()
        self.server["messagebox"].showerror.reset_mock()
        amount.set("2")
        duration_unit.set("天")
        confirm.options["command"]()
        self.assertTrue(self.status()["enabled"])
        self.assertEqual(self.status()["expires_at"], self.now + 2 * 86400)
        self.assertTrue(any("Plus已开通 · 剩余 20/20 次" in item.options.get("text", "")
                            for item in widgets if not item.destroyed))
        self.assertTrue(any("到期时间：" in item.options.get("text", "")
                            for item in widgets if not item.destroyed))
        renewal = next(item for item in widgets if not item.destroyed and item.kind == "CTkButton"
                       and item.options["text"] == "续期Plus")
        renewal.options["command"]()
        amount = [item for item in widgets if not item.destroyed and item.kind == "CTkEntry"][-1]
        duration_unit = [item for item in widgets if not item.destroyed and item.kind == "CTkOptionMenu"][-1]
        amount.set("1")
        duration_unit.set("月")
        next(item for item in widgets if not item.destroyed and item.kind == "CTkButton"
             and item.options["text"] == "确认开通／续期").options["command"]()
        self.assertEqual(self.status()["expires_at"], self.now + 32 * 86400)
        revoke = next(item for item in widgets if not item.destroyed and item.kind == "CTkButton"
                      and item.options["text"] == "取消Plus")
        revoke.options["command"]()
        self.assertFalse(self.status()["enabled"])
        self.assertEqual(self.status()["used"], 2)
        self.server["messagebox"].showerror.assert_not_called()

    def test_admin_expired_and_legacy_memberships_offer_duration_setup(self):
        self.policy(seconds=0)
        self.server["set_user_plus"]("fixture", True, 1)
        self.now += 2
        store = self.server["load_plus_store"]()
        store["users"]["friend"] = {"enabled": True}
        self.files["plus"] = json.dumps(store)
        widgets = admin_widgets(self.server)
        self.server["build_plus_status_tab"](object())
        self.assertTrue(any("Plus已到期" in item.options.get("text", "") for item in widgets))
        self.assertTrue(any("待设置Plus时长" in item.options.get("text", "") for item in widgets))
        reopen = next(item for item in widgets if item.kind == "CTkButton"
                      and item.options["text"] == "重新开通Plus")
        reopen.options["command"]()
        self.assertFalse(self.status()["enabled"])
        next(item for item in widgets if item.kind == "CTkButton" and item.options["text"] == "取消").options["command"]()
        self.assertFalse(self.status()["enabled"])
        self.server["messagebox"].showerror.assert_not_called()

    def test_admin_plus_model_switch_persists_and_publication_requires_allowance(self):
        widgets = admin_widgets(self.server)
        self.server["build_ai_services_tab"](object())
        name, address, model, key = [item for item in widgets if item.kind == "CTkEntry"]
        name.set("Plus 模型")
        key.set("private-plus-fixture")
        next(item for item in widgets if item.kind == "CTkSwitch" and
             item.options["text"] == "Plus专享").options["variable"].set(True)
        buttons = {item.options["text"]: item.options["command"] for item in widgets
                   if item.kind == "CTkButton"}
        buttons["保存服务"]()
        draft = self.server["load_ai_service_store"]()["profiles"][0]
        self.assertTrue(draft["plus_only"])
        next(item for item in widgets if not item.destroyed and item.kind == "CTkCheckBox").options["variable"].set(True)
        buttons["发布勾选服务"]()
        self.assertIsNone(self.server["load_ai_service_store"]()["published"])
        self.server["messagebox"].showerror.assert_called_once()
        self.policy()
        buttons["发布勾选服务"]()
        self.assertTrue(self.server["load_ai_service_store"]()["published"]["profiles"][0]["plus_only"])
        self.assertTrue(any("Plus 模型" in item.options.get("text", "") and "Plus" in item.options["text"]
                            for item in widgets if item.kind == "CTkCheckBox" and not item.destroyed))
        self.assertFalse(any("private-plus-fixture" in item.options.get("text", "") for item in widgets))


if __name__ == "__main__":
    unittest.main()
