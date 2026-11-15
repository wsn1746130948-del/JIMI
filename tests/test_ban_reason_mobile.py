# 测试阅读说明：本文件覆盖“手机封禁原因显示”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline checks for ban reasons through transport, cached gates and dialogs."""

import io
import json
import types
import unittest
import urllib.error
from unittest.mock import Mock, patch

import test_ui_versions as support
import flet as ft
import jimitalk_phone as app


def ban_status(mode="full", reason="管理员填写的具体原因"):
    return {"mode": mode, "reason": reason, "until": 2000000000,
            "until_text": "2033-05-18 11:33:20", "message": "账号已被封禁。"}


def response(payload):
    return io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


class BanReasonTransportTests(unittest.TestCase):
    def test_json_and_http_errors_keep_ban_details_for_text_and_image_sends(self):
        for upload in (False, True):
            for http_status in (200, 403):
                for mode in ("chat", "full"):
                    with self.subTest(upload=upload, http_status=http_status, mode=mode):
                        ban = ban_status(mode)
                        payload = {"status": "error", "msg": "操作受限",
                                   "code": "ACCOUNT_FULL_BANNED" if mode == "full" else "ACCOUNT_BANNED",
                                   "account_ban": ban}
                        result = response(payload)
                        error = urllib.error.HTTPError("https://offline.invalid/api/test", 403,
                                                       "forbidden", {}, result)
                        with patch.object(app.urllib.request, "urlopen") as opener:
                            if http_status == 403:
                                opener.side_effect = error
                            else:
                                opener.return_value = result
                            api = app.ApiClient("https://offline.invalid")
                            with self.assertRaises(app.ApiError) as caught:
                                if upload:
                                    api.upload_bytes("/api/upload_chat_image", {}, "test.png", b"image")
                                else:
                                    api.post("/api/send_msg", {})
                        self.assertEqual(caught.exception.details["account_ban"], ban)
                        self.assertIn("封禁原因：" + ban["reason"], str(caught.exception))
                        self.assertIn(ban["until_text"], str(caught.exception))
                        self.assertEqual(opener.call_count, 1)
                        if http_status == 403:
                            self.assertTrue(result.closed)

    def test_existing_complete_message_is_not_duplicated(self):
        status = ban_status()
        status["message"] = "封禁原因：管理员填写的具体原因\n解封时间：2033-05-18 11:33:20"
        self.assertEqual(app._account_ban_message(status), status["message"])

    def test_missing_reason_is_explicit_and_short_reasons_are_not_lost(self):
        self.assertIn("管理员未提供具体原因", app._account_ban_message({"mode": "full"}))
        self.assertIn("封禁原因：封禁", app._account_ban_message(ban_status(reason="封禁")))

    def test_unrelated_errors_keep_the_original_message(self):
        error = app.ApiError("请同意协议", code="POLICY_REQUIRED", details={"account_ban": ban_status()})
        self.assertEqual(str(error), "请同意协议")


class BanReasonMobileTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    async def test_server_403_reason_reaches_the_full_ban_screen(self):
        from test_ban_reason_server import isolated_server

        ui = self.make_ui("legacy", seeded=True)
        server, databases, _, client = isolated_server()
        databases["users"][ui.phone] = "offline-fixture"
        server["set_account_ban"](ui.phone, 3, "小时", mode="full", reason="管理员核实：冒充用户")

        def in_process(request, **kwargs):
            result = client.post("/api/send_msg", json=json.loads(request.data))
            raise urllib.error.HTTPError(request.full_url, result.status_code, "forbidden", {},
                                         io.BytesIO(result.data))

        with patch.object(app.urllib.request, "urlopen", side_effect=in_process):
            with self.assertRaises(app.ApiError):
                await ui.call_api(ui.api.send_message, ui.phone, "friend", "friend", "测试消息")
        self.assertTrue(ui._full_ban_screen)
        self.assertIn("封禁原因：管理员核实：冒充用户", ui._full_ban_label.value)
        self.assertIn("封禁时长：3小时", ui._full_ban_label.value)
        self.assertIn("解封时间：", ui._full_ban_label.value)

    async def test_full_ban_error_mounts_reason_and_preserves_it_offline(self):
        ui = self.make_ui("legacy", seeded=True)
        status = ban_status()

        def fail(client, *args):
            raise app.ApiError("操作受限", code="ACCOUNT_FULL_BANNED",
                               details={"account_ban": status})

        ui.api.send_message = types.MethodType(fail, ui.api)
        with self.assertRaises(app.ApiError):
            await ui.call_api(ui.api.send_message)
        self.assertTrue(ui._full_ban_screen)
        self.assertIn("封禁原因：" + status["reason"], ui._full_ban_label.value)
        self.assertIn(status["until_text"], ui._full_ban_label.value)
        self.assertEqual(ui.store.settings["full_account_bans"][ui._cache_scope()]["reason"], status["reason"])

        restored = app.MobileUI(support.FakePage())
        self.addCleanup(restored.stop)
        restored._show_full_ban_page()
        self.assertIn(status["reason"], restored._full_ban_label.value)
        self.assertIn(status["until_text"], restored._full_ban_label.value)
        with self.assertRaises(app.ApiError) as caught:
            await restored.call_api(lambda: self.fail("A fully banned account used a business function"))
        self.assertIn(status["reason"], str(caught.exception))

    async def test_full_ban_long_reason_is_scrollable_in_every_theme(self):
        for version in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(version=version):
                ui = self.make_ui(version, seeded=True)
                status = ban_status(reason="较长的封禁说明。" * 150)
                ui._apply_account_ban(status)
                self.assertIn(status["reason"], "\n".join(support.labels(ui.page)))
                self.assertTrue(any(isinstance(control, ft.Column) and control.scroll == ft.ScrollMode.AUTO
                                    for control in support.walk(ui.page)))
                self.assertTrue(any(isinstance(control, ft.SafeArea) for control in support.walk(ui.page)))
                status["reason"] = "管理员补充后的新理由"
                ui._apply_account_ban(status)
                self.assertIn(status["reason"], ui._full_ban_label.value)

    async def test_chat_ban_dialog_shows_reason_without_disabling_search(self):
        ui = self.make_ui("legacy", seeded=True)
        status = ban_status("chat")
        ui._apply_account_ban(status)
        ui.show_dialog = Mock()
        ui.show_chat_error(app.ApiError("操作受限", code="ACCOUNT_BANNED", details={"account_ban": status}))
        args, kwargs = ui.show_dialog.call_args
        self.assertEqual(args[0], "聊天功能已被封禁")
        self.assertIn(status["reason"], args[1].value)
        self.assertIn(status["until_text"], args[1].value)
        self.assertTrue(kwargs["scrollable"])
        self.assertIsNone(ui._full_account_ban)
        self.assertFalse(ui._full_ban_screen)
        self.assertEqual(await ui.call_api(lambda: {"results": ["搜索可用"]}), {"results": ["搜索可用"]})

    async def test_full_ban_dialog_is_not_hidden_by_a_second_chat_error(self):
        ui = self.make_ui("legacy", seeded=True)
        ui._apply_account_ban(ban_status())
        ui.show_snack = Mock()
        ui.show_chat_error(app.ApiError("已完全封禁", code="ACCOUNT_FULL_BANNED"))
        self.assertTrue(ui._full_ban_screen)
        self.assertIn("封禁原因：", ui._full_ban_label.value)
        ui.show_snack.assert_not_called()


if __name__ == "__main__":
    unittest.main()
