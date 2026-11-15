# 测试阅读说明：本文件覆盖“服务端实时聊天监控窗口”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Bounded server monitor with real Tk controls and isolated in-memory data.

Only selected functions are compiled from 123.py: importing that entry point
would open its real database, GUI and HTTP listener. No server is started here.
"""

from __future__ import annotations

import ast
import copy
import gc
import logging
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

try:
    import customtkinter
    import tkinter
    from PIL import Image, ImageOps, ImageTk
except ImportError:
    customtkinter = None


REPOSITORY = Path(__file__).resolve().parents[1]
FUNCTIONS = {
    "insert_monitor_image", "insert_monitor_message", "render_monitor_window",
    "select_room_to_monitor", "clear_monitor_view", "restore_monitor_view",
    "fetch_live_chat", "refresh_room_list", "refresh_compliance_list",
    "schedule_server_refresh",
}


class ScheduledRoot:
    def __init__(self, root):
        self.widget = root
        self.scheduled = []

    def after(self, delay, callback, *args):
        self.scheduled.append((delay, callback, args))
        return f"fixture-after-{len(self.scheduled)}"

    def __getattr__(self, name):
        return getattr(self.widget, name)


@unittest.skipIf(customtkinter is None, "server GUI dependencies are unavailable")
class ServerMonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.window = customtkinter.CTk()
            cls.window.withdraw()
        except tkinter.TclError as error:
            raise unittest.SkipTest(f"Tk display unavailable: {error}")

    @classmethod
    def tearDownClass(cls):
        cls.window.destroy()

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix=".server-monitor-test-", dir=REPOSITORY)
        self.addCleanup(self.folder.cleanup)
        self.picture = Path(self.folder.name) / "fixture.png"
        Image.new("RGB", (16, 16), "#2299BB").save(self.picture)
        self.frame = customtkinter.CTkFrame(self.window)
        self.box = customtkinter.CTkTextbox(self.frame)
        self.rooms = customtkinter.CTkFrame(self.frame)
        customtkinter.CTkLabel(self.rooms, text="Rooms").pack()
        self.addCleanup(self.frame.destroy)
        self.root = ScheduledRoot(self.window)
        self.data = {"chats": {"fixture-room": []}, "profiles": {"fixture": "Fixture"},
                     "groups": {}, "users": {}}
        self.env = {
            "Image": Image, "ImageOps": ImageOps, "ImageTk": ImageTk,
            "customtkinter": customtkinter, "root": self.root,
            "monitor_textbox": self.box, "room_list_frame": self.rooms,
            "compliance_list_frame": self.frame, "compliance_row_widgets": {},
            "online_users_map": {}, "ONLINE_TIMEOUT": 45,
            "trigger_location_cmd": Mock(), "trigger_audit_cmd": Mock(),
            "monitor_image_refs": [], "room_widgets": {}, "room_empty_label": None,
            "dashboard_chat_count": 0,
            "active_monitor_room": "fixture-room", "last_monitor_count": 0,
            "monitor_rendered_count": 0, "monitor_hidden_before": 0,
            "MONITOR_MESSAGE_LIMIT": 200, "MONITOR_IMAGE_LIMIT": 24,
            "MONITOR_IMAGE_MAX_PIXELS": 16_000_000,
            "CHAT_DB": "chats", "PROFILE_DB": "profiles", "GROUP_DB": "groups",
            "USER_DB": "users", "time": time,
            "JIMI_AI_ID": "__jimi_ai__",
            "load_db": lambda name: copy.deepcopy(self.data[name]),
            "local_chat_image_path": lambda url: str(self.picture),
            "monitor_sender_name": lambda message, profiles=None: "Fixture",
            "monitor_room_title": lambda room, *args, **kwargs: f"Room {room}",
            "runtime_logger": logging.getLogger("isolated-server-monitor"),
            "logging": logging,
        }
        tree = ast.parse((REPOSITORY / "123.py").read_text(encoding="utf-8-sig"))
        nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in FUNCTIONS]
        self.assertEqual({node.name for node in nodes}, FUNCTIONS)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "isolated-monitor", "exec"), self.env)
        gc.collect()
        self.baseline_images = set(self.window.tk.call("image", "names"))

    def messages(self, count, *, images=False, start=0):
        return [{"id": f"fixture-{index}", "sender": "fixture", "time": "12:00",
                 "type": "image" if images else "text", "media_url": "/api/media/fixture.png",
                 "msg": f"message-{index:05d}"} for index in range(start, start + count)]

    def image_count(self):
        gc.collect()
        return len(set(self.window.tk.call("image", "names")) - self.baseline_images)

    def render(self, records, start=0):
        self.env["render_monitor_window"](records, start=start)

    def test_thousand_messages_show_only_recent_window_and_keep_database_complete(self):
        records = self.messages(1000)
        self.data["chats"]["fixture-room"] = copy.deepcopy(records)
        self.render(records)
        text = self.box.get("1.0", "end")
        self.assertNotIn("message-00799", text)
        self.assertIn("message-00800", text)
        self.assertIn("message-00999", text)
        self.assertEqual(self.env["monitor_rendered_count"], 200)
        self.assertEqual(records, self.data["chats"]["fixture-room"])
        self.assertEqual(len(records), 1000)

    def test_picture_history_keeps_at_most_twenty_four_real_tk_images(self):
        self.render(self.messages(1000, images=True))
        self.assertEqual(self.env["monitor_rendered_count"], 200)
        self.assertEqual(len(self.env["monitor_image_refs"]), 24)
        self.assertEqual(self.image_count(), 24)
        self.assertEqual(len(self.box._textbox.image_names()), 24)

    def test_long_text_and_shares_are_previewed_without_truncating_stored_records(self):
        records = [
            {"sender": "fixture", "type": "text", "msg": "甲" * 80000 + "TEXT_END"},
            {"sender": "fixture", "type": "share", "share_data": {
                "title": "题" * 800 + "TITLE_END", "content": "乙" * 70000 + "SHARE_END"}},
        ]
        self.data["chats"]["fixture-room"] = copy.deepcopy(records)
        self.render(records)
        text = self.box.get("1.0", "end")
        self.assertEqual(text.count("甲"), 12000)
        self.assertEqual(text.count("乙"), 12000)
        self.assertEqual(text.count("题"), 200)
        self.assertEqual(text.count("[预览已截断，完整内容可导出]"), 2)
        self.assertLess(len(text), 25000)
        for hidden_tail in ("TEXT_END", "TITLE_END", "SHARE_END"):
            self.assertNotIn(hidden_tail, text)
        self.assertEqual(records, self.data["chats"]["fixture-room"])
        self.assertTrue(records[0]["msg"].endswith("TEXT_END"))
        self.assertTrue(records[1]["share_data"]["content"].endswith("SHARE_END"))

    def test_repeated_picture_windows_release_old_native_images(self):
        for batch in range(8):
            self.render(self.messages(1000, images=True, start=batch * 1000))
            self.assertLessEqual(len(self.env["monitor_image_refs"]), 24)
            self.assertLessEqual(self.image_count(), 24)
        self.render(self.messages(3))
        self.assertEqual(self.env["monitor_image_refs"], [])
        self.assertEqual(self.image_count(), 0)

    def test_hidden_history_is_not_redisplayed_when_only_new_messages_arrive(self):
        records = self.messages(500)
        self.data["chats"]["fixture-room"] = records
        self.env["clear_monitor_view"]()
        self.assertEqual(self.env["last_monitor_count"], 500)
        self.data["chats"]["fixture-room"] += self.messages(1, start=500)
        self.env["fetch_live_chat"]()
        text = self.box.get("1.0", "end")
        self.assertNotIn("message-00499", text)
        self.assertIn("message-00500", text)
        self.assertEqual(len(self.data["chats"]["fixture-room"]), 501)

    def test_incoming_history_is_bounded_after_every_refresh(self):
        for batch in range(8):
            self.data["chats"]["fixture-room"] += self.messages(180, images=True, start=batch * 180)
            self.env["fetch_live_chat"]()
            self.assertLessEqual(self.env["monitor_rendered_count"], 200)
            self.assertGreater(self.env["monitor_rendered_count"], 0)
            self.assertEqual(self.env["last_monitor_count"], len(self.data["chats"]["fixture-room"]))
            self.assertLessEqual(len(self.env["monitor_image_refs"]), 24)
            self.assertLessEqual(self.image_count(), 24)
        self.assertEqual(len(self.data["chats"]["fixture-room"]), 1440)

    def test_picture_budget_redraw_does_not_restore_cleared_history(self):
        self.data["chats"]["fixture-room"] = self.messages(500)
        self.env["clear_monitor_view"]()
        self.data["chats"]["fixture-room"] += self.messages(25, images=True, start=500)
        self.env["fetch_live_chat"]()
        self.assertEqual(self.env["last_monitor_count"], 525)
        self.assertEqual(self.env["monitor_rendered_count"], 25)
        self.assertEqual(len(self.env["monitor_image_refs"]), 24)
        self.assertNotIn("message-", self.box.get("1.0", "end"))
        self.assertEqual(len(self.data["chats"]["fixture-room"]), 525)

    def test_large_pixel_image_is_rejected_before_decoding(self):
        oversized = Mock()
        oversized.size = (10000, 10000)
        oversized.width, oversized.height = oversized.size
        oversized.__enter__ = Mock(return_value=oversized)
        oversized.__exit__ = Mock(return_value=False)
        with patch.object(Image, "open", return_value=oversized), patch.object(ImageTk, "PhotoImage") as photo:
            self.env["insert_monitor_image"]({"media_url": "/api/media/large.png"})
        oversized.load.assert_not_called()
        oversized.thumbnail.assert_not_called()
        oversized.convert.assert_not_called()
        photo.assert_not_called()
        self.assertEqual(self.env["monitor_image_refs"], [])
        self.assertGreater(len(self.box.get("1.0", "end").strip()), 0)

    def test_room_refresh_reuses_unchanged_widgets_and_removes_closed_rooms(self):
        self.data["chats"] = {"one": [], "two": []}
        self.env["refresh_room_list"]()
        first = dict(self.env["room_widgets"])
        for _ in range(15):
            self.env["refresh_room_list"]()
        self.assertEqual(set(self.env["room_widgets"]), {"one", "two"})
        for name in first:
            self.assertIs(self.env["room_widgets"][name], first[name])
        self.data["chats"] = {"two": [], "three": []}
        self.env["refresh_room_list"]()
        self.assertEqual(set(self.env["room_widgets"]), {"two", "three"})
        self.assertIs(self.env["room_widgets"]["two"], first["two"])
        self.assertFalse(first["one"].winfo_exists())

    def test_deleted_users_release_their_whole_compliance_row(self):
        self.data["users"] = {"one": "fixture-password", "two": "fixture-password"}
        self.env["refresh_compliance_list"]()
        original = dict(self.env["compliance_row_widgets"])
        for _ in range(10):
            self.env["refresh_compliance_list"]()
        self.assertIs(self.env["compliance_row_widgets"]["two"], original["two"])
        self.data["users"] = {"two": "fixture-password"}
        self.env["refresh_compliance_list"]()
        self.assertEqual(set(self.env["compliance_row_widgets"]), {"two"})
        self.assertFalse(original["one"]["row_frame"].winfo_exists())

    def test_refresh_failure_schedules_exactly_one_retry_then_recovers(self):
        refresh = Mock(side_effect=[OSError("fixture read failure"), None])
        with self.assertLogs("isolated-server-monitor", level="ERROR"):
            self.env["schedule_server_refresh"](refresh, 2000)
        self.assertEqual(refresh.call_count, 1)
        self.assertEqual(len(self.root.scheduled), 1)
        delay, tick, arguments = self.root.scheduled.pop()
        self.assertEqual(delay, 2000)
        tick(*arguments)
        self.assertEqual(refresh.call_count, 2)
        self.assertEqual(len(self.root.scheduled), 1)
        self.assertEqual(self.root.scheduled[0][0], 2000)

    def test_monitor_read_failure_returns_textbox_to_disabled_state(self):
        self.box.configure(state="normal")
        self.env["load_db"] = Mock(side_effect=OSError("fixture read failure"))
        with self.assertLogs("isolated-server-monitor", level="ERROR"):
            self.env["fetch_live_chat"]()
        self.assertEqual(self.box._textbox.cget("state"), "disabled")


if __name__ == "__main__":
    unittest.main()
