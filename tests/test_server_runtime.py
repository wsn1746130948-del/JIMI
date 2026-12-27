# 测试阅读说明：本文件覆盖“服务器日志、路径迁移和线程生命周期”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import ast
import http.client
import json
import logging
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from flask import jsonify
from werkzeug.serving import ThreadedWSGIServer

from jimi_server_runtime import (BoundedThreadedWSGIServer, configure_runtime_logging,
                                 install_exception_hooks, record_resource_snapshot)


def _app(environ, start_response):
    start_response("200 OK", [("Content-Type", "text/plain"), ("Content-Length", "2")])
    return [b"OK"]


class _Socket:
    def __init__(self):
        self.timeout = None
        self.sent = b""
        self.closed = False

    def settimeout(self, value):
        self.timeout = value

    def sendall(self, value):
        self.sent += value

    def shutdown(self, how):
        pass

    def recv(self, size):
        return b""

    def close(self):
        self.closed = True


class ServerRuntimeTests(unittest.TestCase):
    def test_send_preserves_unreadable_chat_database_and_recovers_after_repair(self):
        from test_ai_provider_server import isolated_server

        server, _, _, client = isolated_server()
        root = Path(__file__).resolve().parents[1]
        source = ast.parse((root / "123.py").read_text(encoding="utf-8"))
        names = {"ChatHistoryUnavailable", "chat_history_unavailable", "load_db", "save_db"}
        nodes = [node for node in source.body if getattr(node, "name", None) in names]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chats.json"
            storage = {"CHAT_DB": path, "DB_LOCK": server["DB_LOCK"], "json": json,
                       "os": os, "tempfile": tempfile, "app": client.application, "jsonify": jsonify}
            exec(compile(ast.Module(body=nodes, type_ignores=[]), "isolated-chat-storage", "exec"), storage)
            read_other = server["load_db"]
            server["CHAT_DB"] = path
            server["load_db"] = lambda name: storage["load_db"](name) if name == path else read_other(name)
            server["save_db"] = storage["save_db"]
            body = {"sender": "friend", "receiver": "fixture", "msg": "fixture message"}
            for contents in (b'{"previous":', b"[]", b"\xff"):
                with self.subTest(contents=contents):
                    path.write_bytes(contents)
                    reply = client.post("/api/send_msg", json=body)
                    self.assertEqual((reply.status_code, reply.json["code"]), (503, "CHAT_HISTORY_UNAVAILABLE"))
                    self.assertEqual(path.read_bytes(), contents)
            path.write_text('{"existing":[]}', encoding="utf-8")
            self.assertEqual(client.post("/api/send_msg", json=body).status_code, 200)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("existing", saved)
            self.assertEqual(saved["fixture_friend"][0]["msg"], "fixture message")

    def server(self, **kwargs):
        server = BoundedThreadedWSGIServer("127.0.0.1", 0, _app, **kwargs)
        self.addCleanup(server.server_close)
        return server

    def test_slot_limit_rejects_without_starting_another_thread(self):
        server = self.server(max_workers=1, socket_timeout=5)
        first, second = _Socket(), _Socket()
        with patch.object(ThreadedWSGIServer, "process_request") as start:
            server.process_request(first, ("127.0.0.1", 1))
            server.process_request(second, ("127.0.0.1", 2))
        self.assertEqual(start.call_count, 1)
        self.assertEqual(first.timeout, 5)
        self.assertIn(b"503 Service Unavailable", second.sent)
        self.assertIn(b"Retry-After: 1", second.sent)
        self.assertTrue(second.closed)
        self.assertEqual(server.worker_counts(), {"active": 1, "peak": 1, "limit": 1, "rejected": 1})
        server._release_worker()

    def test_worker_thread_start_failure_returns_slot_and_closes_socket(self):
        server = self.server(max_workers=1)
        client = _Socket()
        with patch.object(ThreadedWSGIServer, "process_request", side_effect=RuntimeError("cannot start")):
            with self.assertRaises(RuntimeError):
                server.process_request(client, ("127.0.0.1", 1))
        self.assertTrue(client.closed)
        self.assertEqual(server.worker_counts()["active"], 0)
        self.assertTrue(server._worker_slots.acquire(blocking=False))
        server._worker_slots.release()

    def test_overload_drain_is_bounded_for_a_client_still_transmitting(self):
        server = self.server(max_workers=1)
        self.assertTrue(server._worker_slots.acquire(blocking=False))
        self.addCleanup(server._worker_slots.release)
        client = _Socket()
        read_sizes = []
        def receive(size):
            self.assertIn(b"503 Service Unavailable", client.sent)
            read_sizes.append(size)
            return bytes(size)
        with patch.object(client, "recv", side_effect=receive), patch.object(client, "shutdown") as shutdown:
            server.process_request(client, ("127.0.0.1", 1))
        shutdown.assert_called_once_with(socket.SHUT_WR)
        self.assertGreater(sum(read_sizes), 0)
        self.assertLessEqual(sum(read_sizes), 65536)
        self.assertTrue(client.closed)

    def test_normal_and_failed_worker_both_return_slot(self):
        for failure in (None, RuntimeError("secret")):
            with self.subTest(failure=failure):
                server = self.server(max_workers=1)
                with patch.object(ThreadedWSGIServer, "process_request"):
                    server.process_request(_Socket(), ("127.0.0.1", 1))
                with patch.object(ThreadedWSGIServer, "process_request_thread", side_effect=failure):
                    if failure is None:
                        server.process_request_thread(_Socket(), ("127.0.0.1", 1))
                    else:
                        with self.assertRaises(RuntimeError):
                            server.process_request_thread(_Socket(), ("127.0.0.1", 1))
                self.assertEqual(server.worker_counts()["active"], 0)
                self.assertTrue(server._worker_slots.acquire(blocking=False))
                server._worker_slots.release()

    def test_real_local_http_and_overload_recover(self):
        entered, release = threading.Event(), threading.Event()

        def held_app(environ, start_response):
            if environ["PATH_INFO"] == "/hold":
                entered.set()
                release.wait(5)
            return _app(environ, start_response)

        server = BoundedThreadedWSGIServer("127.0.0.1", 0, held_app, max_workers=1)
        runner = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        runner.start()
        client = socket.create_connection(("127.0.0.1", server.server_port), timeout=2)
        try:
            client.sendall(b"GET /hold HTTP/1.0\r\nHost: localhost\r\n\r\n")
            self.assertTrue(entered.wait(2))
            rejected = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            try:
                rejected.request("GET", "/")
                response = rejected.getresponse()
                self.assertEqual(response.status, 503)
                self.assertEqual(response.getheader("Retry-After"), "1")
                response.read()
            finally:
                rejected.close()
            release.set()
            while client.recv(65536):
                pass
            deadline = time.monotonic() + 2
            while server.worker_counts()["active"] and time.monotonic() < deadline:
                time.sleep(0.01)
            recovered = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            try:
                recovered.request("GET", "/")
                response = recovered.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.read(), b"OK")
            finally:
                recovered.close()
            self.assertEqual(server.worker_counts()["peak"], 1)
        finally:
            release.set()
            client.close()
            server.shutdown()
            runner.join(2)
            server.server_close()

    def test_slow_header_timeout_releases_worker(self):
        server = self.server(max_workers=1, socket_timeout=0.1)
        runner = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        runner.start()
        client = socket.create_connection(("127.0.0.1", server.server_port), timeout=2)
        try:
            client.sendall(b"GET / HTTP/1.1\r\n")
            deadline = time.monotonic() + 2
            while not server.worker_counts()["peak"] and time.monotonic() < deadline:
                time.sleep(0.005)
            while server.worker_counts()["active"] and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(server.worker_counts()["active"], 0)
            self.assertEqual(server.worker_counts()["peak"], 1)
        finally:
            client.close()
            server.shutdown()
            runner.join(2)

    def test_logging_rotates_and_never_writes_sensitive_messages(self):
        with tempfile.TemporaryDirectory() as directory:
            old_werkzeug = tuple(logging.getLogger("werkzeug").handlers)
            old_propagate = logging.getLogger("werkzeug").propagate
            old_level = logging.getLogger("werkzeug").level
            logger = configure_runtime_logging(directory)
            handler = logger.handlers[0]
            try:
                self.assertEqual(handler.maxBytes, 2 * 1024 * 1024)
                self.assertEqual(handler.backupCount, 3)
                handler.maxBytes = 512
                try:
                    raise ValueError("sk-secret-user-message")
                except ValueError:
                    logger.exception("api key sk-secret-user-message and request body %s", "private query")
                handler.flush()
                first = (Path(directory) / "logs/server.log").read_text(encoding="utf-8")
                self.assertIn("ValueError", first)
                self.assertIn("test_logging_rotates", first)
                self.assertNotIn("sk-secret", first)
                self.assertNotIn("private query", first)
                for _ in range(120):
                    logger.error("untrusted user message")
                handler.flush()
                files = list((Path(directory) / "logs").iterdir())
                self.assertLessEqual(len(files), 4)
                self.assertGreater(len(files), 1)
                self.assertNotIn("untrusted user", "".join(f.read_text(encoding="utf-8") for f in files))
            finally:
                logger.removeHandler(handler)
                handler.close()
                werkzeug = logging.getLogger("werkzeug")
                werkzeug.handlers[:] = old_werkzeug
                werkzeug.propagate = old_propagate
                werkzeug.setLevel(old_level)

    def test_exception_hooks_capture_process_thread_and_tk_errors(self):
        logger = logging.getLogger("jimi.runtime.test.hooks")
        root = types.SimpleNamespace()
        original_process, original_thread = sys.excepthook, threading.excepthook
        try:
            install_exception_hooks(logger, root=root)
            error = ValueError("must never be copied as log text")
            with patch.object(logger, "error") as report:
                sys.excepthook(ValueError, error, None)
                threading.excepthook(types.SimpleNamespace(exc_type=ValueError, exc_value=error, exc_traceback=None))
                root.report_callback_exception(ValueError, error, None)
            self.assertEqual(report.call_count, 3)
            self.assertEqual([c.kwargs["extra"]["jimi_event"] for c in report.call_args_list],
                             ["process_exception", "thread_exception", "tk_callback_exception"])
            for call in report.call_args_list:
                self.assertNotIn("must never", call.args[0] % call.args[1:])
                self.assertNotIn("exc_info", call.kwargs)
        finally:
            sys.excepthook, threading.excepthook = original_process, original_thread

    def test_snapshot_logs_only_numeric_approved_counters(self):
        logger = logging.getLogger("jimi.runtime.test.snapshot")
        with patch("jimi_server_runtime._process_memory", return_value={"rss_bytes": 1234, "private_bytes": 5678}), \
                patch.object(logger, "info") as report:
            record_resource_snapshot(logger, {"monitor_images": 3, "online_entries": 7,
                                             "command_entries": -1, "location_entries": True,
                                             "chat_db_bytes": "secret key", "token": "sk-secret"})
        values = report.call_args.kwargs["extra"]["jimi_counts"]
        self.assertEqual(values["rss_bytes"], 1234)
        self.assertEqual(values["private_bytes"], 5678)
        self.assertEqual(values["monitor_images"], 3)
        self.assertIs(type(values["threads"]), int)
        for key in ("token", "command_entries", "location_entries", "chat_db_bytes"):
            self.assertNotIn(key, values)
        self.assertNotIn("secret", report.call_args.args[0] % report.call_args.args[1:])

    def test_invalid_resource_limits_rejected(self):
        for arguments in ({"max_workers": 0}, {"max_workers": True}, {"max_workers": 257},
                          {"socket_timeout": 0}, {"socket_timeout": float("nan")},
                          {"socket_timeout": True}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.server(**arguments)


if __name__ == "__main__":
    unittest.main()
