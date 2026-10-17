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
                glass = [c for c in walk(anchors[0]) if getattr(c, "_c", "") == "JimiLiquidGlass"]
                # Advanced material deliberately keeps message content plain;
                # ordinary material retains its existing live glass bubbles.
                self.assertEqual(bool(glass), not advanced)
                self.assertTrue(all(c.glass_enabled for c in glass))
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
        self.assertTrue(any(getattr(c, "_c", "") == "JimiLiquidGlass"
                            for c in walk(ui.chat_list.controls[0])))

    def test_other_styles_keep_existing_render_path(self):
        for version in ("legacy", "new", "millennium"):
            with self.subTest(version=version):
                ui = self.make_ui(version)
                with patch.object(ui.store, "read_cache", return_value={"messages": self.messages(ui)}), \
                        patch.object(ui, "render_chat_messages", wraps=ui.render_chat_messages) as render:
                    ui.open_chat(ui.friends[0], False)
                render.assert_called_once_with(normalize=True)
                self.assertEqual(len(ui.chat_list.controls), 7)


if __name__ == "__main__":
    unittest.main()
