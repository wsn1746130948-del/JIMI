# 测试阅读说明：本文件覆盖“手机直连AI的请求和错误处理”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Direct AI transport regressions; fake key and responses, no network or billing."""

import http.client
import io
import json
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jimitalk_phone as app


class _InterruptedBody:
    def __init__(self, error):
        self.error = error

    def read(self):
        raise self.error

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class DirectAITransportTests(unittest.TestCase):
    def setUp(self):
        fake_key = patch.object(app, "_desktop_api_key", return_value="offline-test.fake-secret")
        self.fake_key = fake_key.start()
        self.addCleanup(fake_key.stop)
        no_sockets = patch.object(socket, "create_connection",
                                  side_effect=AssertionError("AI test attempted network IO"))
        no_sockets.start()
        self.addCleanup(no_sockets.stop)

    def assert_ai_error(self, *, error=None, response=None, code, contains):
        with patch.object(app.urllib.request, "urlopen", side_effect=error,
                          return_value=response) as open_request:
            with self.assertRaises(app.ApiError) as caught:
                app._direct_zhipu_request({"model": app.AI_MODEL, "stream": False})
        self.assertEqual(caught.exception.code, code)
        self.assertIn(contains, str(caught.exception))
        # Direct inference is a POST: a failed or partly consumed response must
        # not silently issue a second inference or switch to the chat server.
        open_request.assert_called_once()
        request = open_request.call_args.args[0]
        self.assertEqual(request.full_url, app.AI_API_URL)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(open_request.call_args.kwargs["timeout"], 90)

    def test_resets_and_http_protocol_errors_are_normal_ai_errors(self):
        for error in (ConnectionResetError("reset"), OSError("connection aborted"),
                      http.client.RemoteDisconnected("closed"),
                      http.client.IncompleteRead(b"partial", 10),
                      http.client.BadStatusLine("bad status")):
            for stage in ("connect", "read"):
                with self.subTest(error=type(error).__name__, stage=stage):
                    self.assert_ai_error(
                        error=error if stage == "connect" else None,
                        response=_InterruptedBody(error) if stage == "read" else None,
                        code="AI_CONNECTION_ERROR", contains="AI 接口连接中断")

    def test_direct_and_wrapped_timeouts_remain_ai_timeouts(self):
        for error in (TimeoutError("slow"), urllib.error.URLError(TimeoutError("slow"))):
            with self.subTest(error=type(error).__name__):
                self.assert_ai_error(error=error, code="AI_TIMEOUT", contains="AI 接口连接超时")
        self.assert_ai_error(response=_InterruptedBody(TimeoutError("read timed out")),
                             code="AI_TIMEOUT", contains="AI 接口连接超时")

    def test_dns_or_network_failure_does_not_become_chat_server_offline(self):
        self.assert_ai_error(error=urllib.error.URLError("DNS failed"),
                             code="AI_CONNECTION_ERROR", contains="无法直接连接 AI 接口")

    def test_provider_http_status_and_detail_are_preserved_without_retry(self):
        for status, message in ((401, "凭据无效"), (429, "调用频率限制"), (503, "稍后再试")):
            for body in ({"error": {"message": message}}, {"message": message}):
                with self.subTest(status=status, body=body):
                    error = urllib.error.HTTPError(app.AI_API_URL, status, "upstream", None,
                                                    io.BytesIO(json.dumps(body).encode()))
                    self.assert_ai_error(error=error, code="AI_HTTP_ERROR",
                                         contains=f"AI 接口请求失败（{status}）：{message}")
                    self.assertTrue(error.closed)

    def test_malformed_http_error_body_still_reports_provider_status(self):
        for body in (io.BytesIO(b"not json"), io.BytesIO(b"\xff"),
                     _InterruptedBody(ConnectionResetError("reset")),
                     _InterruptedBody(http.client.IncompleteRead(b"partial", 4))):
            with self.subTest(body=type(body).__name__):
                error = urllib.error.HTTPError(app.AI_API_URL, 502, "upstream", None, body)
                self.assert_ai_error(error=error, code="AI_HTTP_ERROR",
                                     contains="AI 接口请求失败（502）")

    def test_invalid_success_bodies_are_not_reported_as_server_disconnection(self):
        for raw in (b"", b"<html>proxy error</html>", b"\xff", b"null", b"[]", b'"text"'):
            with self.subTest(raw=raw):
                self.assert_ai_error(response=io.BytesIO(raw), code="AI_INVALID_RESPONSE",
                                     contains="AI 接口")

    def test_valid_response_payload_and_provider_are_unchanged(self):
        body = {"choices": [{"message": {"content": "离线测试喵"}}], "model": app.AI_MODEL}
        with patch.object(app.urllib.request, "urlopen", return_value=io.BytesIO(
                json.dumps(body).encode())) as open_request:
            result = app.run_desktop_ai("测试", [])
        self.assertEqual(result["answer"], "离线测试喵")
        self.assertEqual(result["model"], app.AI_MODEL)
        request = open_request.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(payload["messages"][0], {"role": "system", "content": app.JIMI_SYSTEM_PROMPT})
        self.assertEqual(payload["tools"], app._desktop_web_search_tools("测试"))
        self.assertFalse(payload["stream"])
        self.assertEqual(request.full_url, app.AI_API_URL)
        open_request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
