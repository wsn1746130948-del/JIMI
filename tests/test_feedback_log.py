# 测试阅读说明：本文件覆盖“反馈日志截取、删除和敏感信息边界”的回归场景。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

from pathlib import Path
import tempfile
import unittest

from jimi_feedback_log import FeedbackLog


class FeedbackLogTests(unittest.TestCase):
    def test_delivery_acknowledges_only_this_account_and_the_submitted_prefix(self):
        with tempfile.TemporaryDirectory() as root:
            original = FeedbackLog(root, "one", "test")
            other = FeedbackLog(root, "two", "test")
            original.started("liquid")
            try:
                raise ValueError("secret chat message / password")
            except ValueError as exc:
                original.error("send_message", exc)
            cursor, text = original.snapshot()
            self.assertIn("send_message ValueError", text)
            self.assertNotIn("secret", text)
            original.page_error("FlutterError: private payload")
            other.started("legacy")
            reopened = FeedbackLog(root, "one", "test")
            reopened.acknowledge(cursor)
            self.assertEqual(reopened.snapshot()[1].split(" ", 1)[1], "page_error FlutterError")
            self.assertIn("theme=legacy", other.snapshot()[1])
            self.assertNotIn("private", reopened.snapshot()[1])

    def test_damaged_log_does_not_crash_app_error_handling(self):
        with tempfile.TemporaryDirectory() as root:
            log = FeedbackLog(root, "one", "test")
            Path(log.path).write_text("broken log", encoding="utf-8")
            log.page_error("RenderFlex")
            with self.assertRaises(OSError):
                log.snapshot()
