# 测试阅读说明：本文件覆盖“服务端功能开关配置和访问”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Use isolated Flask routes and D: scratch state; no production services."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask, jsonify

from jimi_feature_flags import FEATURE_SPECS, DEFAULT_FLAGS, effective_enabled, normalize_flags
from jimi_feature_flags_server import FeatureFlagStore, install_feature_flag_routes


class FeatureFlagTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / "build"
        root.mkdir(exist_ok=True)
        scratch = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / "mobile_features.json"
        self.store = FeatureFlagStore(self.path)
        self.app = Flask(__name__)
        install_feature_flag_routes(self.app, self.store)
        for endpoint, path in (("heartbeat", "/api/heartbeat"), ("login", "/api/login"),
                ("get_policies", "/api/policies"), ("check_update", "/api/check_update"),
                ("send_msg", "/api/send_msg"), ("upload_chat_image", "/api/upload_chat_image"),
                ("group_info", "/api/group_info"),
                ("background_messages", "/api/background/messages"),
                ("background_revoke", "/api/background/revoke")):
            self.app.add_url_rule(path, endpoint, lambda: jsonify(status="success"), methods=["POST"])
        self.app.add_url_rule("/api/private_chat/<op>", "private_chat_relay",
                              lambda op: jsonify(status="success"), methods=["POST"])
        self.client = self.app.test_client()

    def test_music_switch_is_persistent_and_independent_of_weather_and_chat_audio(self):
        flags = self.store.update({"oxygen_music": False})["flags"]
        self.assertTrue(effective_enabled(flags, "oxygen_life"))
        self.assertTrue(effective_enabled(flags, "chat_audio"))
        self.assertFalse(FeatureFlagStore(self.path).enabled("oxygen_music"))
        self.store.update({"oxygen_music": True, "oxygen_life": False})
        self.assertTrue(self.store.snapshot()["flags"]["oxygen_music"])
        self.assertFalse(self.store.enabled("oxygen_music"))
        self.store.update({"oxygen_life": True, "oxygen": False})
        self.assertFalse(self.store.enabled("oxygen_music"))
        self.store.update({"oxygen": True, "chat_audio": False})
        self.assertTrue(self.store.enabled("oxygen_music"))

    def test_defaults_parent_restore_and_restart_keep_children_and_old_installations(self):
        old = self.store.snapshot()
        self.assertEqual(old["flags"], DEFAULT_FLAGS)
        self.assertTrue(all(old["flags"].values()))
        self.assertFalse(self.path.exists())
        for item in FEATURE_SPECS:
            self.assertTrue(effective_enabled(old["flags"], item["key"]))
        changed = self.store.update({"chat": False, "groups": False}, old["revision"])
        self.assertFalse(effective_enabled(changed["flags"], "private_chat"))
        restarted = FeatureFlagStore(self.path)
        self.assertEqual(restarted.snapshot(), changed)
        restored = restarted.update({"chat": True})
        self.assertTrue(effective_enabled(restored["flags"], "friends"))
        self.assertFalse(effective_enabled(restored["flags"], "groups"))
        self.assertFalse(effective_enabled(restored["flags"], "group_assistant"))
        self.assertEqual(normalize_flags({"future": False, "chat": "false"}), DEFAULT_FLAGS)

    def test_atomic_write_failure_does_not_lose_previous_and_cleans_temporary(self):
        self.store.update({"chat": False})
        before = self.path.read_bytes()
        with patch("jimi_feature_flags_server.os.replace", side_effect=OSError("fixture full disk")):
            with self.assertRaises(OSError):
                self.store.update({"search": False})
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        for invalid in ({"chat": "false"}, {"chat": 0}, {"unknown": False}, None, []):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.store.update(invalid)
        self.assertEqual(self.path.read_bytes(), before)

    def test_simultaneous_admins_conflict_without_lost_changes_or_history_growth(self):
        revision = self.store.snapshot()["revision"]
        def save(key):
            try:
                return self.store.update({key: False}, revision)
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, ("chat", "search")))
        self.assertEqual(sum(value is not None for value in results), 1)
        for index in range(100):
            self.store.update({"search": bool(index % 2)})
        self.assertEqual(len(list(self.path.parent.iterdir())), 1)
        self.assertLess(self.path.stat().st_size, 4096)
        self.assertEqual(set(self.store.snapshot()["flags"]), set(DEFAULT_FLAGS))

    def test_explicit_fetch_returns_revision_and_heartbeat_never_distributes_switches(self):
        snapshot = self.store.update({"favorites": False})
        response = self.client.get("/api/mobile/features")
        self.assertEqual(response.json, snapshot)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        with patch.object(self.store, "snapshot", side_effect=AssertionError("heartbeat must not read switches")):
            self.assertEqual(self.client.post("/api/heartbeat").json, {"status": "success"})
        self.assertEqual(self.client.post("/api/mobile/features", json={"chat": False}).status_code, 405)
        self.path.write_text("malformed", encoding="utf-8")
        self.assertEqual(self.client.get("/api/mobile/features").status_code, 503)
        self.assertEqual(self.client.post("/api/send_msg").status_code, 503)
        self.assertEqual(self.client.post("/api/heartbeat").status_code, 200)

    def test_fixed_navigation_disable_stops_calls_but_allows_recovery_and_close(self):
        self.store.update({"chat": False, "mine": False})
        for path in ("/api/send_msg", "/api/background/messages", "/api/group_info", "/api/private_chat/send"):
            with self.subTest(path=path):
                response = self.client.post(path, json={})
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json["code"], "FEATURE_DISABLED")
                self.assertNotIn("features", response.json)
        for path in ("/api/heartbeat", "/api/login", "/api/policies", "/api/check_update",
                     "/api/private_chat/leave", "/api/background/revoke"):
            self.assertEqual(self.client.post(path).status_code, 200)
        self.store.update({"chat": True, "friends": False})
        self.assertEqual(self.client.post("/api/send_msg", json={}).status_code, 403)
        self.assertEqual(self.client.post("/api/send_msg", json={"target_type": "group"}).status_code, 200)
        self.store.update({"chat_images": False})
        self.assertEqual(self.client.post("/api/upload_chat_image").json["feature"], "chat_images")
        self.assertEqual(self.client.post("/api/send_msg", json={"target_type": "group", "content_type": "image"}).status_code, 403)

    def test_disabled_group_assistant_never_queues_or_spends_inference(self):
        from test_ai_provider_server import isolated_server
        env, _, _, _ = isolated_server()
        env["feature_flags"] = self.store
        self.store.update({"group_assistant": False})
        self.assertFalse(env["queue_group_assistant"]("group", "message"))
        self.assertEqual(env["run_group_assistant"]("group", ("message",))[1], 403)
        env["_GROUP_ASSISTANT_ENGINE"].submit.assert_not_called()


class FeatureFlagConsoleTests(unittest.TestCase):
    def test_repeated_refresh_uses_same_widgets_and_publishes_with_conflict_protection(self):
        import customtkinter as ctk
        import tkinter
        from jimi_feature_flags_server import build_feature_flags_tab
        try:
            window = ctk.CTk()
        except tkinter.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(window.destroy)
        window.attributes("-alpha", 0)
        root = Path(__file__).resolve().parents[1] / "build"
        root.mkdir(exist_ok=True)
        scratch = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(scratch.cleanup)
        store = FeatureFlagStore(Path(scratch.name) / "mobile_features.json")
        parent = ctk.CTkFrame(window)
        parent.pack(fill="both", expand=True)
        build_feature_flags_tab(parent, store)
        window.update()
        def widgets(node):
            yield node
            for child in node.winfo_children():
                yield from widgets(child)
        initial = list(widgets(parent))
        switches = [view for view in initial if isinstance(view, ctk.CTkSwitch)]
        switches_by_label = {view.cget("text"): view for view in switches}
        buttons = {view.cget("text"): view for view in initial if isinstance(view, ctk.CTkButton)}
        self.assertEqual(len(switches), len(FEATURE_SPECS))
        for _ in range(25):
            buttons["刷新"].invoke()
        self.assertEqual(list(widgets(parent)), initial)
        switches_by_label["显示 Oxygen／Hydrogen 切换按钮"].deselect()
        switches_by_label["发送聊天图片"].deselect()
        buttons["保存并发布"].invoke()
        published = FeatureFlagStore(store.path).snapshot()["flags"]
        self.assertFalse(published["edition_switch"])
        self.assertFalse(published["chat_images"])
        for key in ("oxygen", "send_messages", "chat_audio", "chat_video", "chat_files"):
            self.assertTrue(published[key], key)
        switches[0].deselect()
        buttons["保存并发布"].invoke()
        self.assertFalse(store.enabled("chat"))
        store.update({"search": False})
        with patch("tkinter.messagebox.showerror") as notice:
            buttons["保存并发布"].invoke()
            notice.assert_called_once()
        self.assertFalse(store.enabled("search"))


if __name__ == "__main__":
    unittest.main()
