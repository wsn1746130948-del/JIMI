"""Attachment transport tests use fake provider keys/files and never open sockets."""
from __future__ import annotations

import copy
import io
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jimi_ai as ai
import jimi_ai_attachments as attachments


def profile(**changes):
    return {"id": "fake-attachment", "provider": "deepseek", "name": "Fake DeepSeek",
            "base_url": "https://api.deepseek.com", "model": "deepseek-flash",
            "api_key": "sk-offline-never-send", "web_search": False, **changes}


def plus(**changes):
    return {"schema": 1, "phone": "fake-user", "policy_id": "test", "enabled": True,
            "free_question_limit": 5, "reset_seconds": 0, "reset_anchor": None,
            "server_time": 1000, "used": 0, "device_used": 0, "expires_at": 5000,
            "plus_question_limit": 50, "plus_used": 0, "plus_device_used": 0, **changes}


def response(value):
    return io.BytesIO(json.dumps(value).encode())


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.document = self.root / "report.pdf"
        self.document.write_bytes(b"%PDF-1.7\n" + b"x" * 150000)
        self.image = self.root / "photo.png"
        self.image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"test-image")
        self.body = {"messages": [{"role": "user", "content": "分析附件"}]}
        self.calls = []
        self.upload_number = 0
        self.delete_failure = False
        blocker = patch.object(socket, "create_connection", side_effect=AssertionError("network forbidden"))
        blocker.start()
        self.addCleanup(blocker.stop)

    def exchange(self, request, timeout):
        if request.get_method() == "POST":
            self.upload_number += 1
            chunks = list(request.data)
            content = b"".join(chunks)
            self.assertEqual(len(content), int(request.get_header("Content-length")))
            self.assertLessEqual(max(map(len, chunks)), 64 * 1024)
            self.assertIn(b'name="expires_after[seconds]"\r\n\r\n3600', content)
            self.assertLess(content.index(b'name="purpose"'), content.index(b'name="file"'))
            self.calls.append((request.get_method(), request.full_url, content))
            return response({"id": "file-api-test-" + str(self.upload_number)})
        self.calls.append((request.get_method(), request.full_url, None))
        if self.delete_failure:
            raise TimeoutError
        return response({"deleted": True})

    def complete(self, **kwargs):
        with patch.object(attachments, "_open", side_effect=self.exchange), patch.object(
                ai, "_post_json", return_value={"choices": [{"message": {"content": "有效回答"}}]}) as inference:
            value = ai.request_completion(profile(), self.body, user_agent="offline-test",
                    attachments=[attachments.describe_attachment(self.document)],
                    plus_status=plus(), now=1000, **kwargs)
        return value, inference

    def test_only_official_flash_capability(self):
        self.assertTrue(ai.supports_attachments(profile()))
        self.assertTrue(ai.supports_attachments(profile(model="deepseek-v4.1 flash 1017")))
        for changes in ({"model": "deepseek-v4-pro"}, {"base_url": "https://gateway.invalid/v1"},
                        {"base_url": "https://api.deepseek.com.other.invalid"}, {"base_url": "https://api.deepseek.com:8443"}):
            self.assertFalse(ai.supports_attachments(profile(**changes)))

    def test_descriptions_reject_bad_formats_and_unbounded_files(self):
        self.assertEqual(attachments.describe_attachment(self.image)["kind"], "image")
        bad = self.root / "bad.png"
        bad.write_bytes(b"not an image")
        for path, name in ((bad, ""), (self.document, "../report.pdf"), (self.document, "injected\r\n.pdf")):
            with self.subTest(path=path, name=name), self.assertRaises(ai.AIError):
                attachments.describe_attachment(path, name)
        empty = self.root / "empty.txt"
        empty.touch()
        with self.assertRaises(ai.AIError):
            attachments.describe_attachment(empty)
        large = self.root / "large.txt"
        with large.open("wb") as file:
            file.truncate(attachments.MAX_ATTACHMENT_BYTES + 1)
        with self.assertRaises(ai.AIError):
            attachments.describe_attachment(large)

    def test_count_and_cached_metadata_are_validated(self):
        descriptor = attachments.describe_attachment(self.document)
        with self.assertRaises(ai.AIError):
            attachments.validate_attachments([descriptor] * 5)
        descriptor.update(size=1, kind="image", mime="image/png")
        checked = attachments.validate_attachments([descriptor])[0]
        self.assertEqual(checked["size"], self.document.stat().st_size)
        self.assertEqual(checked["kind"], "document")

    def test_non_plus_and_unsupported_provider_fail_before_upload(self):
        cases = [(profile(), None, "AI_ATTACHMENT_PLUS_REQUIRED"),
                 (profile(), plus(enabled=False), "AI_ATTACHMENT_PLUS_REQUIRED"),
                 (profile(), plus(expires_at=900), "AI_ATTACHMENT_PLUS_REQUIRED"),
                 (profile(model="deepseek-v4-pro"), plus(), "AI_ATTACHMENT_UNSUPPORTED")]
        with patch.object(attachments, "_open") as upload, patch.object(ai, "_post_json") as infer:
            for selected, status, code in cases:
                with self.subTest(code=code), self.assertRaises(ai.AIError) as caught:
                    ai.request_completion(selected, self.body, user_agent="test", attachments=[{"path": str(self.document)}],
                                          plus_status=status, now=1000)
                self.assertEqual(caught.exception.code, code)
            upload.assert_not_called()
            infer.assert_not_called()

    def test_upload_has_document_purpose_and_cleanup_after_success(self):
        original = copy.deepcopy(self.body)
        result, infer = self.complete()
        self.assertEqual([call[0] for call in self.calls], ["POST", "DELETE"])
        self.assertIn(b"rich_layout_recognition", self.calls[0][2])
        self.assertNotIn(str(self.root).encode(), self.calls[0][2])
        sent = infer.call_args.args[1]
        self.assertEqual(sent["messages"][-1]["content"], [
            {"type": "text", "text": "分析附件"}, {"type": "file", "file_id": "file-api-test-1"}])
        self.assertEqual(self.body, original)
        self.assertNotIn("file-api", json.dumps(result))

    def test_image_and_plain_text_use_user_data(self):
        text = self.root / "notes.txt"
        text.write_text("测试文本", encoding="utf8")
        for path in (self.image, text):
            with self.subTest(path=path), patch.object(attachments, "_open", side_effect=self.exchange), patch.object(
                    ai, "_post_json", return_value={"choices": [{"message": {"content": "已阅读"}}]}):
                ai.request_completion(profile(), self.body, user_agent="test",
                                      attachments=[{"path": str(path)}], plus_status={"status": plus()}, now=1000)
                self.assertIn(b'name="purpose"\r\n\r\nuser_data', self.calls[-2][2])

    def test_failed_completion_deletes_file_and_never_changes_quota_document(self):
        status = plus()
        original = copy.deepcopy(status)
        with patch.object(attachments, "_open", side_effect=self.exchange), patch.object(
                ai, "_post_json", side_effect=ai.AIError("失败", "AI_HTTP_ERROR")):
            with self.assertRaises(ai.AIError):
                ai.request_completion(profile(), self.body, user_agent="test", attachments=[{"path": str(self.document)}],
                                      plus_status=status, now=1000)
        self.assertEqual([call[0] for call in self.calls], ["POST", "DELETE"])
        self.assertEqual(status, original)

    def test_partial_upload_failure_deletes_previously_uploaded_file(self):
        def interrupted(request, timeout):
            if request.get_method() == "POST" and self.upload_number == 1:
                raise TimeoutError
            return self.exchange(request, timeout)
        with patch.object(attachments, "_open", side_effect=interrupted), patch.object(ai, "_post_json") as infer:
            with self.assertRaises(ai.AIError):
                ai.request_completion(profile(), self.body, user_agent="test",
                                      attachments=[{"path": str(self.document)}, {"path": str(self.image)}],
                                      plus_status=plus(), now=1000)
            infer.assert_not_called()
        self.assertEqual([call[0] for call in self.calls], ["POST", "DELETE"])

    def test_cancel_after_upload_still_deletes_and_never_sends_inference(self):
        with patch.object(attachments, "_open", side_effect=self.exchange), patch.object(ai, "_post_json") as infer:
            with self.assertRaises(ai.AIError) as caught:
                ai.request_completion(profile(), self.body, user_agent="test", attachments=[{"path": str(self.document)}],
                                      plus_status=plus(), now=1000,
                                      cancelled=lambda: any(call[0] == "POST" for call in self.calls))
            self.assertEqual(caught.exception.code, "AI_CANCELLED")
            infer.assert_not_called()
        self.assertEqual([call[0] for call in self.calls], ["POST", "DELETE"])

    def test_cleanup_failure_does_not_drop_delivered_answer(self):
        self.delete_failure = True
        result, _ = self.complete()
        self.assertEqual(result["choices"][0]["message"]["content"], "有效回答")
        self.assertEqual(result["jimi_attachment_cleanup_pending"], 1)
        self.assertNotIn("file-api", json.dumps(result))

    def test_raw_file_id_cannot_bypass_membership_check(self):
        self.body["messages"][0]["content"] = [{"type": "file", "file_id": "file-api-secret"}]
        with patch.object(ai, "_post_json") as infer, self.assertRaises(ai.AIError):
            ai.request_completion(profile(), self.body, user_agent="test")
        infer.assert_not_called()

    def test_search_query_contains_only_text_never_file_id(self):
        queries = []
        def post(url, body, *args, **kwargs):
            if url.endswith("/search"):
                queries.append(body["query"])
                return {"results": []}
            return {"choices": [{"message": {"content": "已阅读"}}]}
        with patch.object(attachments, "_open", side_effect=self.exchange), patch.object(ai, "_post_json", side_effect=post):
            ai.request_completion(profile(web_search=True), self.body, user_agent="test",
                                  attachments=[{"path": str(self.document)}], plus_status=plus(), now=1000)
        self.assertEqual(queries, ["分析附件"])

    def test_http_failure_redacts_key_and_never_retries(self):
        failure = urllib.error.HTTPError("https://api.deepseek.com/files", 400, "bad", {},
                response({"error": {"message": "bad sk-offline-never-send"}}))
        with patch.object(attachments, "_open", side_effect=failure) as upload:
            with self.assertRaises(ai.AIError) as caught:
                ai.request_completion(profile(), self.body, user_agent="test", attachments=[{"path": str(self.document)}],
                                      plus_status=plus(), now=1000)
            upload.assert_called_once()
        self.assertNotIn("sk-offline-never-send", str(caught.exception))
        self.assertTrue(failure.closed)

    def test_redirect_handler_never_replays_upload(self):
        with self.assertRaises(ai.AIError):
            attachments._NoRedirect().redirect_request(None, None, 307, "redirect", {}, "https://other.invalid")


class AttachmentStreamingIntegrationTests(unittest.TestCase):
    def test_real_urllib_sends_stream_with_length_to_loopback_only(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                content = self.rfile.read(int(self.headers["Content-Length"]))
                received.append((self.command, content, self.headers.get("Transfer-Encoding")))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"id":"file-api-local-only"}')

            def do_DELETE(self):
                received.append((self.command, b"", None))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"deleted":true}')

        server = HTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                document = Path(directory) / "notes.txt"
                content = "仅本地假服务，不调用付费模型。".encode() * 5000
                document.write_bytes(content)
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), attachments._NoRedirect())
                url = "http://127.0.0.1:" + str(server.server_port) + "/files"
                with patch.object(attachments, "_FILES_URL", url), patch.object(
                        attachments.urllib.request, "build_opener", return_value=opener), patch.object(
                        ai, "_post_json", return_value={"choices": [{"message": {"content": "测试完成"}}]}):
                    result = ai.request_completion(profile(), {"messages": [{"role": "user", "content": "测试"}]},
                        user_agent="offline-fixture", attachments=[{"path": str(document)}], plus_status=plus(), now=1000)
                self.assertEqual([item[0] for item in received], ["POST", "DELETE"])
                self.assertIn(content, received[0][1])
                self.assertIsNone(received[0][2])  # Fixed Content-Length, not unexpected chunked encoding.
                self.assertNotIn("jimi_attachment_cleanup_pending", result)
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
