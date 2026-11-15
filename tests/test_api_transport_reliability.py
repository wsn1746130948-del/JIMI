# 测试阅读说明：本文件覆盖“网络重试、超时与连接恢复”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline transport checks: no real server, accounts, AI, or GUI are started."""

from __future__ import annotations

import http.client
import io
import json
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch
import urllib.error

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))

import jimitalk_phone as app


def response(value=None, *, raw=None):
    return io.BytesIO(raw if raw is not None else json.dumps(
        value if value is not None else {"status": "success"}).encode("utf-8"))


def http_error(status, value=None, *, raw=None):
    return urllib.error.HTTPError("https://offline.invalid/api/test", status,
                                  "offline fixture", {}, response(value, raw=raw))


class ApiTransportReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.api = app.ApiClient("https://offline.invalid")
        self.api.account_phone = "13900000000"
        self.opener = patch.object(app.urllib.request, "urlopen").start()
        self.sleeper = patch.object(app.time, "sleep").start()
        self.addCleanup(patch.stopall)
        # Even a missing urlopen mock must never accidentally reach a network.
        self.socket_connect = patch.object(socket.socket, "connect", side_effect=
                                          AssertionError("Network forbidden")).start()

    def assert_failure(self, code, operation):
        with self.assertRaises(app.ApiError) as caught:
            operation()
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_get_retries_one_short_connection_reset(self):
        self.opener.side_effect = [urllib.error.URLError(ConnectionResetError("reset")),
                                   response({"status": "success", "items": [1]})]
        self.assertEqual(self.api.get("/api/video_db")["items"], [1])
        self.assertEqual(self.opener.call_count, 2)
        self.sleeper.assert_called_once_with(0.15)
        self.assertLessEqual(self.opener.call_args_list[1].kwargs["timeout"], self.api.timeout)

    def test_get_retry_stops_after_second_failure(self):
        self.opener.side_effect = urllib.error.URLError(ConnectionRefusedError("refused"))
        self.assert_failure("CONNECTION_ERROR", lambda: self.api.get("/api/video_db"))
        self.assertEqual(self.opener.call_count, 2)

    def test_retry_stays_within_original_timeout_budget(self):
        clock = [100.0]
        self.sleeper.side_effect = lambda seconds: clock.__setitem__(0, clock[0] + seconds)

        def open_response(*args, **kwargs):
            if self.opener.call_count == 1:
                clock[0] += 7
                raise urllib.error.URLError(ConnectionResetError("reset"))
            return response()

        self.opener.side_effect = open_response
        with patch.object(app.time, "monotonic", side_effect=lambda: clock[0]):
            self.api.request("GET", "/api/video_db", timeout=8)
        self.assertEqual(self.opener.call_args_list[0].kwargs["timeout"], 8)
        self.assertAlmostEqual(self.opener.call_args_list[1].kwargs["timeout"], 0.85)

    def test_timeout_with_no_remaining_budget_is_not_retried(self):
        clock = [100.0]

        def timed_out(*args, **kwargs):
            clock[0] += 8
            raise TimeoutError("timed out")

        self.opener.side_effect = timed_out
        with patch.object(app.time, "monotonic", side_effect=lambda: clock[0]):
            self.assert_failure("TIMEOUT", lambda: self.api.request("GET", "/api/ping", timeout=8))
        self.assertEqual(self.opener.call_count, 1)
        self.sleeper.assert_not_called()

    def test_expired_budget_before_first_attempt_is_controlled_timeout(self):
        with patch.object(app.time, "monotonic", side_effect=[100, 120]):
            self.assert_failure("TIMEOUT", lambda: self.api.get("/api/ping"))
        self.opener.assert_not_called()

    def test_transient_gateway_read_retries_but_http_error_closes(self):
        for status in (502, 503, 504):
            with self.subTest(status=status):
                first = http_error(status, raw=b"<html>temporary gateway error</html>")
                self.opener.reset_mock(side_effect=True)
                self.opener.side_effect = [first, response()]
                self.assertEqual(self.api.get("/api/video_db")["status"], "success")
                self.assertTrue(first.fp.closed)
                self.assertEqual(self.opener.call_count, 2)

    def test_business_http_error_is_not_connection_failure_or_retried(self):
        for status, code in ((403, "ACCOUNT_BANNED"), (451, "POLICY_REQUIRED"),
                             (503, "MAINTENANCE")):
            with self.subTest(status=status):
                self.opener.reset_mock(side_effect=True)
                self.opener.side_effect = http_error(status, {
                    "status": "error", "msg": "服务端业务提示", "code": code})
                failure = self.assert_failure(code, lambda: self.api.get("/api/test"))
                self.assertEqual(str(failure), "服务端业务提示")
                self.assertEqual(self.opener.call_count, 1)

    def test_http_500_has_distinct_server_error_code(self):
        self.opener.side_effect = http_error(500, raw=b"gateway/server issue")
        self.assert_failure("HTTP_500", lambda: self.api.get("/api/test"))
        self.assertEqual(self.opener.call_count, 1)

    def test_post_mutations_are_never_automatically_replayed(self):
        for operation in (
            lambda: self.api.send_message("13900000000", "13800000000", "friend", "离线测试"),
            lambda: self.api.create_group("13900000000", "离线测试", []),
            lambda: self.api.register("13900000000", "not-a-real-password", "离线测试"),
        ):
            with self.subTest(operation=operation):
                self.opener.reset_mock(side_effect=True)
                self.opener.side_effect = urllib.error.URLError(ConnectionResetError("reset"))
                self.assert_failure("CONNECTION_ERROR", operation)
                self.assertEqual(self.opener.call_count, 1)

    def test_http_503_post_is_not_replayed(self):
        self.opener.side_effect = http_error(503, raw=b"temporary")
        self.assert_failure("HTTP_503", lambda: self.api.post("/api/send_msg", {}))
        self.assertEqual(self.opener.call_count, 1)

    def test_timeout_reason_wrapped_by_urllib_keeps_timeout_code(self):
        self.opener.side_effect = urllib.error.URLError(socket.timeout("timed out"))
        self.assert_failure("TIMEOUT", lambda: self.api.heartbeat("13900000000"))
        self.assertEqual(self.opener.call_count, 1)

    def test_truncated_http_response_is_controlled_transport_error(self):
        class BrokenResponse(io.BytesIO):
            def read(self):
                raise http.client.IncompleteRead(b'{"status":', 8)

        self.opener.side_effect = [BrokenResponse(), response()]
        self.assertEqual(self.api.get("/api/video_db")["status"], "success")
        self.assertEqual(self.opener.call_count, 2)

    def test_invalid_and_empty_json_are_not_connection_failures_or_retried(self):
        for raw in (b"", b"bad json", b"[]", b"null", b"\xff"):
            with self.subTest(raw=raw):
                self.opener.reset_mock(side_effect=True)
                self.opener.return_value = response(raw=raw)
                self.assert_failure("INVALID_RESPONSE", lambda: self.api.get("/api/video_db"))
                self.assertEqual(self.opener.call_count, 1)

    def test_business_json_error_preserves_code_and_is_not_retried(self):
        self.opener.return_value = response({"status": "error", "code": "POLICY_REQUIRED", "msg": "请同意协议"})
        self.assert_failure("POLICY_REQUIRED", lambda: self.api.get("/api/test"))
        self.assertEqual(self.opener.call_count, 1)

    def test_request_account_header_payload_and_query_remain_intact(self):
        self.opener.return_value = response()
        self.api.request("POST", "/api/test", {"msg": "你好"}, {"query": "中文"})
        request = self.opener.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("X-jimi-account"), "13900000000")
        self.assertEqual(json.loads(request.data), {"msg": "你好"})
        self.assertIn("query=%E4%B8%AD%E6%96%87", request.full_url)

    def test_upload_classifies_failures_without_replaying_photo(self):
        for error, code in ((TimeoutError("timeout"), "TIMEOUT"),
                            (ConnectionResetError("reset"), "CONNECTION_ERROR"),
                            (http_error(503, raw=b"temporary"), "HTTP_503")):
            with self.subTest(code=code):
                self.opener.reset_mock(side_effect=True)
                self.opener.side_effect = error
                self.assert_failure(code, lambda: self.api.upload_bytes(
                    "/api/upload_media", {"phone": "13900000000"}, "offline.jpg", b"fixture"))
                self.assertEqual(self.opener.call_count, 1)

    def test_upload_business_code_and_message_are_preserved(self):
        self.opener.side_effect = http_error(403, {"msg": "不能发送", "code": "CHAT_BANNED"})
        error = self.assert_failure("CHAT_BANNED", lambda: self.api.upload_bytes(
            "/api/upload_media", {}, "offline.jpg", b"fixture"))
        self.assertEqual(str(error), "不能发送")


if __name__ == "__main__":
    unittest.main()
