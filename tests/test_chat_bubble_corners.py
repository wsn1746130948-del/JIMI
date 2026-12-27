# 测试阅读说明：本文件覆盖“消息气泡朝向头像的圆角”的回归场景。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline message geometry checks; no animation or server is started."""

import unittest

import flet as ft

import test_ui_versions as support


class ChatBubbleCornerTests(unittest.TestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui
    assert_offline = support.UIVersionTests.assert_offline

    def test_corner_faces_the_sender_avatar_in_every_theme(self):
        for version in ("legacy", "new", "millennium", "liquid"):
            ui = self.make_ui(version, seeded=True)
            for dark in (False, True):
                ui.dark = dark
                ui.palette = ui._make_palette()
                for chat_type in ("friend", "group"):
                    ui.active_chat = {"type": chat_type, "id": "local-chat", "name": "离线测试"}
                    for own in (False, True):
                        for message_type in ("text", "image", "share", "ai_typing"):
                            with self.subTest(version=version, dark=dark, chat=chat_type,
                                              own=own, message=message_type):
                                message = {
                                    "sender": ui.phone if own else "13900000000",
                                    "sender_name": "本地朋友", "type": message_type,
                                    "msg": "你好", "time": "12:34:56",
                                    "media_url": "/offline-image.jpg",
                                    "share_data": {"title": "离线分享", "url": ""},
                                }
                                row = ui.build_message_bubble(message)
                                bubble = next(node for node in support.walk(row)
                                              if getattr(node, "data", None) == "chat-message-bubble")
                                radius = bubble.border_radius
                                self.assertIsInstance(radius, ft.BorderRadius)
                                self.assertEqual(radius.top_left, 17 if own else 7)
                                self.assertEqual(radius.top_right, 7 if own else 17)
                                self.assertEqual((radius.bottom_left, radius.bottom_right), (17, 17))
                                self.assertEqual(row.alignment, ft.MainAxisAlignment.END
                                                 if own else ft.MainAxisAlignment.START)
            self.assert_offline(ui.page)
