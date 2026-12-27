# 测试阅读说明：本文件覆盖“玻璃聊天页面挂载和背景复用”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Initial chat material work is done once; incremental messages stay styled."""

import copy
import unittest
from unittest.mock import patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, walk


class LiquidChatMountTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def messages(self, ui):
        base = dict(sender=ui.friends[0]["phone"], msg="保留原消息", time="12:00:00")
        return [
            dict(base, id="text", type="text"),
            dict(base, id="image", type="image", media_url="/offline-photo.jpg"),
            dict(base, id="share", type="share", share_data={"title": "离线分享"}),
            dict(base, id="typing", type="ai_typing", sender=app.AI_ID),
            dict(base, id="recalled", type="recalled"),
            dict(base, id="sending", sender=ui.phone, _send_state="sending"),
            dict(base, id="failed", sender=ui.phone, _send_state="failed"),
        ]

    def test_first_mount_normalizes_one_tree_and_retains_all_message_kinds(self):
        for advanced in (False, True):
            with self.subTest(advanced=advanced):
                ui = self.make_ui()
                ui._advanced_material_ready = True
                ui.performance_mode = advanced
                messages = self.messages(ui)
                with patch.object(ui.store, "read_cache", return_value={
                    "messages": copy.deepcopy(messages), "next_index": 7,
                }), patch.object(app.liquid_design, "normalize_tree",
                                 wraps=app.liquid_design.normalize_tree) as normalize:
                    ui.open_chat(ui.friends[0], False)
                self.assertEqual(normalize.call_count, 1)
                self.assertEqual(len(ui.chat_list.controls), len(messages))
                self.assertEqual(ui.chat_next_index, 7)
                self.assertEqual([m["id"] for m in ui.chat_messages], [m["id"] for m in messages])
                anchors = list(reversed(ui.chat_list.controls))
                for index, message in enumerate(messages):
                    self.assertEqual(anchors[index].key, f"chat-message-{message['id']}-{index}")
                self.assertTrue(any(isinstance(c, ft.Image) for c in walk(anchors[1])))
                self.assertTrue(any(getattr(c, "on_click", None) for c in walk(anchors[1])))
                self.assertTrue(any(getattr(c, "on_long_press", None) for c in walk(anchors[-1])))
                # Scrolling history keeps its translucent message fills without
                # multiplying live backdrop samples in either material mode.
                self.assertFalse(any(getattr(c, "_c", "") == "JimiLiquidGlass"
                                     for anchor in anchors for c in walk(anchor)))
                bubbles = [c for c in walk(ui.chat_list)
                           if getattr(c, "data", None) == "chat-message-bubble"]
                self.assertEqual(len(bubbles), 6)
                self.assertTrue(all(c.bgcolor for c in bubbles))
                self.urlopen.assert_not_called()
                self.connect.assert_not_called()

    def test_incremental_message_keeps_existing_controls_and_normalizes_new_row(self):
        ui = self.make_ui()
        with patch.object(ui.store, "read_cache", return_value={"messages": self.messages(ui)}):
            ui.open_chat(ui.friends[0], False)
        retained = tuple(ui.chat_list.controls)
        ui.chat_messages.append(dict(id="new", sender=ui.phone, type="text", msg="新消息", time="12:00:01"))
        with patch.object(app.liquid_design, "normalize_tree",
                          wraps=app.liquid_design.normalize_tree) as normalize:
            ui.render_chat_messages()
            self.assertEqual(normalize.call_count, 1)
        self.assertEqual(tuple(ui.chat_list.controls[1:]), retained)
        self.assertFalse(any(getattr(c, "_c", "") == "JimiLiquidGlass"
                             for c in walk(ui.chat_list.controls[0])))

    def test_large_loaded_history_never_allocates_row_glass_filters(self):
        ui = self.make_ui()
        messages = [dict(id=str(index), sender=ui.friends[0]["phone"],
                         msg="历史消息", time="12:00:00") for index in range(320)]
        with patch.object(ui.store, "read_cache", return_value={"messages": messages}):
            ui.open_chat(ui.friends[0], False)
        while ui._chat_window_start:
            ui._chat_older_control.on_click(None)
        self.assertEqual(len(ui.chat_list.controls), len(messages))
        self.assertFalse(any(getattr(c, "_c", "") == "JimiLiquidGlass"
                             for c in walk(ui.chat_list)))
        self.assertTrue(ui.chat_list.build_controls_on_demand)
        self.assertIsNone(ui.chat_list.on_scroll)

    def test_other_styles_keep_existing_render_path(self):
        for version in ("legacy", "new", "millennium"):
            with self.subTest(version=version):
                ui = self.make_ui(version)
                with patch.object(ui.store, "read_cache", return_value={"messages": self.messages(ui)}), \
                        patch.object(ui, "render_chat_messages", wraps=ui.render_chat_messages) as render:
                    ui.open_chat(ui.friends[0], False)
                render.assert_called_once_with(normalize=True)
                self.assertEqual(len(ui.chat_list.controls), 7)

    def test_photo_preview_decode_does_not_resize_original_or_fullscreen(self):
        for version in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(version=version):
                ui = self.make_ui(version)
                message = dict(id="photo", sender=ui.phone, type="image",
                               _local_image="D:/offline-photo-original.jpg", time="12:00:00")
                original = copy.deepcopy(message)
                row = ui.build_message_bubble(message)
                preview = next(c for c in walk(row) if isinstance(c, ft.Image))
                self.assertEqual(preview.cache_width, 768)
                self.assertIsNone(preview.cache_height)
                self.assertTrue(preview.gapless_playback)
                self.assertEqual(preview.fit, ft.BoxFit.COVER)
                self.assertEqual(message, original)
                with patch.object(ui, "show_secondary") as show:
                    ui.open_image_viewer(message["_local_image"])
                full = next(c for c in walk(show.call_args.args[0]) if isinstance(c, ft.Image))
                self.assertEqual(full.src, preview.src)
                self.assertIsNone(full.cache_width)
                self.assertIsNone(full.cache_height)
                self.assertEqual(full.fit, ft.BoxFit.CONTAIN)


if __name__ == "__main__":
    unittest.main()
