# 测试阅读说明：本文件覆盖“手机远控请求状态和本地凭据”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Android remote control transport and asynchronous request ordering.

Only a loopback HTTP fixture is used for redirect verification. No deployed
server, account database, real management key or GUI display is accessed.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import tempfile
import threading
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import jimi_remote_control as remote
import jimi_remote_transport as wire
import build_remote_control as remote_build


FIXTURE_KEY = "1" * 64


def response(value):
    return io.BytesIO(json.dumps(value, ensure_ascii=False).encode("utf-8"))


class RemoteTransportTests(unittest.TestCase):
    def test_identity_request_sends_no_credentials_and_has_no_environment_proxy(self):
        opener = Mock()
        opener.open.return_value = response({"status": "success"})
        with patch.object(wire, "build_opener", return_value=opener) as builder:
            wire._http("https://jimi.invalid", "identity", timeout=3)
        request = opener.open.call_args.args[0]
        self.assertIsNone(request.get_header("Authorization"))
        self.assertIsNone(request.data)
        self.assertEqual(request.full_url, "https://jimi.invalid/api/admin/v1/secure/identity")
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 3)
        self.assertEqual(builder.call_args.args[0].proxies, {})
        self.assertIsInstance(builder.call_args.args[1], wire._NoRedirect)

    def test_decrypted_ten_message_page_reaches_the_ui_without_truncation(self):
        payload = {"status": "success", "items": [{"msg": "测" * 120000} for _ in range(10)],
                   "next_before": None, "has_more": False}
        channel = Mock()
        channel.request.return_value = payload
        client = remote.AdminClient("https://jimi.invalid", FIXTURE_KEY, transport=channel)
        self.assertEqual(len(client.get("rooms/a/messages")["items"]), 10)
        self.assertNotIn(FIXTURE_KEY, repr(client))

    def test_malformed_or_excessive_response_is_rejected(self):
        for body in (b"<html>not the API</html>", b"[]", b"null", b"\xff",
                     json.dumps({"status": "error", "msg": "fixture error"}).encode()):
            with self.subTest(body=body[:50]):
                opener = Mock()
                opener.open.return_value = io.BytesIO(body)
                with patch.object(wire, "build_opener", return_value=opener), self.assertRaises(wire.TransportError):
                    wire._http("https://jimi.invalid", "identity")
        stream = Mock()
        stream.__enter__ = Mock(return_value=stream)
        stream.__exit__ = Mock(return_value=False)
        stream.read.side_effect = lambda count: b" " * count
        opener = Mock()
        opener.open.return_value = stream
        with patch.object(wire, "build_opener", return_value=opener), self.assertRaisesRegex(wire.TransportError, "数据过大"):
            wire._http("https://jimi.invalid", "identity")
        self.assertEqual(stream.read.call_args.args[0], 32768 + 1)

    def test_invalid_addresses_and_paths_never_open_a_connection(self):
        with patch.object(wire, "build_opener") as builder:
            for address in ("file:///secret", "https://user:pass@jimi.invalid", "https://jimi.invalid?key=secret",
                            "https://jimi.invalid/#fragment", "http://jimi.invalid:bad"):
                with self.subTest(address=address), self.assertRaises(remote.RemoteError):
                    remote.AdminClient(address, FIXTURE_KEY)
            client = remote.AdminClient("https://jimi.invalid", FIXTURE_KEY)
            for path in ("/status", "https://other.invalid/status", "../users"):
                with self.subTest(path=path), self.assertRaises(remote.RemoteError):
                    client.get(path)
            builder.assert_not_called()

    def test_error_responses_close_without_showing_remote_body_or_url(self):
        for code in (302, 401, 403, 404, 500):
            with self.subTest(code=code):
                stream = io.BytesIO(b"secret server diagnostic")
                error = HTTPError("https://secret.invalid/?key=" + FIXTURE_KEY, code, "unsafe", {}, stream)
                opener = Mock()
                opener.open.side_effect = error
                with patch.object(wire, "build_opener", return_value=opener), self.assertRaises(wire.TransportError) as raised:
                    wire._http("https://jimi.invalid", "identity")
                self.assertTrue(stream.closed)
                self.assertNotIn(FIXTURE_KEY, str(raised.exception))
                self.assertNotIn("secret", str(raised.exception))

    def test_redirect_does_not_forward_management_key_to_second_server(self):
        destination_requests = []

        class Destination(BaseHTTPRequestHandler):
            def do_GET(self):
                destination_requests.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"status":"success"}')

            def log_message(self, *_):
                pass

        destination = HTTPServer(("127.0.0.1", 0), Destination)

        class Redirect(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{destination.server_port}/steal")
                self.end_headers()

            def log_message(self, *_):
                pass

        origin = HTTPServer(("127.0.0.1", 0), Redirect)
        workers = []
        for server in (destination, origin):
            worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
            worker.start()
            workers.append(worker)
        try:
            with self.assertRaises(wire.TransportError) as raised:
                wire._http(f"http://127.0.0.1:{origin.server_port}", "identity", timeout=2)
            self.assertEqual(raised.exception.status_code, 302)
            self.assertEqual(destination_requests, [])
        finally:
            for server, worker in zip((destination, origin), workers):
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)


class RemotePagingTests(unittest.TestCase):
    def test_audit_and_account_times_render_in_beijing_time_without_converting_ids(self):
        data = {"at": 1767225600, "last_active": 1767225600000, "until": 0, "uid": "1767225600"}
        result = remote.readable(data)
        self.assertEqual(result.count("2026-01-01 08:00:00"), 2)
        self.assertIn("截止时间：未设置", result)
        self.assertIn("UID：1767225600", result)
        self.assertEqual(remote.readable({"uptime_seconds": 3665}), "运行时长：1小时 1分 5秒")

    def test_publication_time_is_shown_in_beijing_time_without_touching_notes(self):
        for raw in ("2026-11-01T20:30:00+00:00", "2026-11-01T20:30:00Z",
                    "2026-11-02T04:30:00+08:00", "2026-11-01T15:30:00-05:00",
                    "2026-11-02 04:30:00"):
            with self.subTest(raw=raw):
                entry = {"published_at": raw, "notes": raw}
                summary = remote.readable({"mobile": entry})
                self.assertIn("发布时间：2026-11-02 04:30:00", summary)
                self.assertIn("notes：" + raw, summary)
                self.assertEqual(entry["published_at"], raw)
        self.assertEqual(remote.readable({"published_at": None}), "发布时间：未设置")
        self.assertEqual(remote.readable({"published_at": "2026-10-30"}), "发布时间：2026-10-30")

    def test_page_buffer_only_applies_explicit_pages_in_history_order(self):
        page = remote.PageBuffer(cursor=None)
        page.apply({"items": [{"id": i} for i in range(15, 25)], "next_before": 15,
                    "has_more": True}, cursor_key="next_before", prepend=True)
        page.apply({"items": [{"id": i} for i in range(5, 15)], "next_before": 5,
                    "has_more": True}, cursor_key="next_before", prepend=True)
        self.assertEqual([item["id"] for item in page.items], list(range(5, 25)))
        self.assertEqual(page.cursor, 5)
        before = list(page.items)
        for payload in ({"items": [{}] * 11, "next_before": 0, "has_more": False},
                        {"items": [], "next_before": 5, "has_more": True}):
            with self.assertRaises(remote.RemoteError):
                page.apply(payload, cursor_key="next_before", prepend=True)
            self.assertEqual(page.items, before)

    def test_request_context_keeps_directory_and_selection_scopes_separate(self):
        context = remote.RequestContext()
        directory = (context.session, context.view, None)
        detail = context.capture()
        context.change_selection()
        self.assertTrue(context.accepts(directory))
        self.assertFalse(context.accepts(detail))
        context.change_view()
        self.assertFalse(context.accepts(directory))
        fresh = context.capture()
        context.change_session()
        self.assertFalse(context.accepts(fresh))


class RemoteAndroidControllerTests(unittest.IsolatedAsyncioTestCase):
    def app(self, view="users"):
        # Use real controller methods with memory-only controls. The Flet tree
        # constructor is exercised separately; these tests need no UI session.
        app = remote.RemoteControlApp.__new__(remote.RemoteControlApp)
        app.context = remote.RequestContext()
        app.pending = 0
        app.closed = False
        app.connected = True
        app._workers = asyncio.Semaphore(2)
        app.client = Mock(transport=None)
        app.current_view, app.level = view, "directory"
        app.selected, app.detail_data, app.overview = None, {}, {}
        app.directory, app.detail_page = remote.PageBuffer(), remote.PageBuffer()
        app.list_busy = app.detail_busy = False
        app.query = ""
        app.query_input = SimpleNamespace(value="")
        app.pairing_code = SimpleNamespace(value="012345")
        app.pairing = None
        app.lock_pref = None
        app._render = Mock()
        return app

    @staticmethod
    async def deferred(action):
        return await action()

    async def test_directory_does_not_prefetch_and_finishes_after_selecting_a_user(self):
        app = self.app()
        loop = asyncio.get_running_loop()
        directory, user = loop.create_future(), loop.create_future()
        app.client.get.side_effect = [directory, user]
        with patch("asyncio.to_thread", new=self.deferred):
            listing = asyncio.create_task(app.load_directory())
            await asyncio.sleep(0)
            app.client.get.assert_called_once_with("users", cursor=0, q="")
            self.assertTrue(app.list_busy)
            detail = asyncio.create_task(app.select_item({"id": "picked"}))
            await asyncio.sleep(0)
            directory.set_result({"items": [{"id": str(i)} for i in range(10)], "next_cursor": 10, "has_more": True})
            await listing
            self.assertFalse(app.list_busy)
            self.assertEqual(len(app.directory.items), 10)
            self.assertEqual(app.selected, {"id": "picked"})
            self.assertEqual(app.client.get.call_count, 2)
            user.set_result({"user": {"id": "picked", "nickname": "当前用户"}})
            await detail
        self.assertFalse(app.detail_busy)
        self.assertEqual(app.detail_data["id"], "picked")
        self.assertEqual(app.client.get.call_count, 2)
        self.assertEqual(app.pending, 0)

    async def test_late_room_reply_cannot_mix_with_new_room_and_failure_can_retry(self):
        app = self.app("rooms")
        loop = asyncio.get_running_loop()
        old, current, retry = [loop.create_future() for _ in range(3)]
        app.client.get.side_effect = [old, current, retry]
        with patch("asyncio.to_thread", new=self.deferred):
            first = asyncio.create_task(app.select_item({"id": "room_a"}))
            await asyncio.sleep(0)
            app.client.get.assert_called_with("rooms/room_a/messages", before=None)
            second = asyncio.create_task(app.select_item({"id": "group:second/room"}))
            await asyncio.sleep(0)
            app.client.get.assert_called_with("rooms/group%3Asecond%2Froom/messages", before=None)
            old.set_result({"items": [{"msg": "old room"}], "next_before": None, "has_more": False})
            await first
            self.assertEqual(app.detail_page.items, [])
            self.assertTrue(app.detail_busy)
            current.set_exception(remote.RemoteError("fixture retry"))
            await second
            self.assertFalse(app.detail_busy)
            third = asyncio.create_task(app.load_detail())
            await asyncio.sleep(0)
            retry.set_result({"items": [{"msg": "current room"}], "next_before": None, "has_more": False})
            await third
        self.assertEqual(app.detail_page.items, [{"msg": "current room"}])
        self.assertEqual(app.client.get.call_count, 3)
        self.assertEqual(app.pending, 0)

    async def test_rapid_navigation_bounds_reads_and_drops_disconnected_replies(self):
        app = self.app()
        loop = asyncio.get_running_loop()
        futures = []

        def action():
            future = loop.create_future()
            futures.append(future)
            return future

        applied = Mock()
        with patch("asyncio.to_thread", new=self.deferred):
            tasks = [asyncio.create_task(app._request(action, applied)) for _ in range(20)]
            await asyncio.sleep(0)
            self.assertLessEqual(app.pending, 3)
            self.assertEqual(len(futures), 2)
            await app.disconnect()
            for future in futures:
                future.set_result({"status": "success"})
            await asyncio.gather(*tasks)
        applied.assert_not_called()
        self.assertEqual(app.pending, 0)
        self.assertEqual(app.pairing_code.value, "")
        self.assertIsNone(app.client)

    async def test_back_preserves_already_loaded_directory_without_network(self):
        app = self.app("rooms")
        app.level, app.selected = "detail", {"id": "current"}
        app.directory.items = [{"id": "current"}]
        await app.back()
        self.assertEqual(app.level, "directory")
        self.assertEqual(app.directory.items, [{"id": "current"}])
        self.assertEqual(app.detail_page.items, [])
        app.client.get.assert_not_called()

    async def test_discarding_old_reply_clears_busy_ring_on_current_screen(self):
        app = self.app()
        future = asyncio.get_running_loop().create_future()
        rendered = []
        app._render = lambda: rendered.append((app.current_view, app.pending))
        applied = Mock()
        with patch("asyncio.to_thread", new=self.deferred):
            loading = asyncio.create_task(app._request(lambda: future, applied))
            await asyncio.sleep(0)
            await app.show_category("more")
            self.assertEqual(rendered[-1], ("more", 1))
            future.set_result({"status": "success", "items": []})
            await loading
        applied.assert_not_called()
        self.assertEqual(rendered[-1], ("more", 0))

    async def test_android_control_tree_can_build_without_tk_or_server(self):
        import flet as ft
        page = SimpleNamespace(controls=[], update=Mock())
        app = remote.RemoteControlApp(page, ft=ft)
        self.assertFalse(app.connected)
        self.assertEqual(page.title, "JIMI Remote Control")
        self.assertEqual(len(page.controls), 1)
        self.assertIsNone(page.navigation_bar)
        page.update.assert_called_once()


class RemoteAndroidPackagingTests(unittest.TestCase):
    def test_staging_only_packages_the_controller_and_its_device_key_extension(self):
        with tempfile.TemporaryDirectory(prefix="remote-source-", dir="D:/JIMI测试输出") as temporary:
            source = Path(temporary) / "source"
            destination = Path(temporary) / "standalone"
            source.mkdir()
            native = source / "extensions" / "jimi-device-key"
            native.mkdir(parents=True)
            (native / "pyproject.toml").touch()
            (source / "jimi_remote_control.py").write_text("fixture source", encoding="utf-8")
            (source / "jimi_remote_transport.py").write_text("fixture TLS transport", encoding="utf-8")
            for name in ("jimi_server_connection.py", "jimi_update_protocol.py", "jimi_interest_catalog.py"):
                (source / name).write_text("public fixture", encoding="utf-8")
            trust = source / "jimi_update_trust.json"
            # A new installation has no production trust file. The packaging
            # test only needs the public half of a disposable fixture key.
            from cryptography.hazmat.primitives.asymmetric import rsa
            public = rsa.generate_private_key(public_exponent=65537, key_size=3072).public_key().public_numbers()
            trust.write_text(json.dumps({"n": format(public.n, "x"), "e": public.e}), encoding="utf-8")
            for name in ("users_db.json", "chat_db.json", "remote_admin_settings.json", "update-signing-private.pem", "remote-admin-tls.pem"):
                (source / name).write_text("fixture secret", encoding="utf-8")
            prepared = remote_build.prepare_project(source, destination)
            self.assertEqual({p.name for p in prepared.iterdir()}, {"jimi_remote_control.py", "jimi_remote_transport.py", "jimi_server_connection.py",
                              "jimi_update_trust.json", "jimi_update_protocol.py", "jimi_interest_catalog.py", "pyproject.toml"})
            config = tomllib.loads((prepared / "pyproject.toml").read_text(encoding="utf-8"))
            self.assertEqual(config["project"]["dependencies"], ["flet==0.86.5", "jimi-device-key==0.1.0"])
            self.assertEqual(Path(config["tool"]["flet"]["dev_packages"]["jimi-device-key"]), native)
            self.assertEqual(config["tool"]["flet"]["flutter"]["pubspec"]["dependency_overrides"]["jni"], "1.1.0")
            self.assertEqual(config["tool"]["flet"]["android"]["gradle_properties"]["kotlin.incremental"], "false")
            self.assertEqual((prepared / "jimi_remote_control.py").read_text(encoding="utf-8"), "fixture source")
            trust.write_text('{"private": "fixture secret"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                remote_build.prepare_project(source, destination)
            self.assertNotIn("private", (prepared / trust.name).read_text(encoding="utf-8"))

    def test_prepare_only_does_not_build_and_build_has_independent_app_identity(self):
        for arguments, should_build in ((["--prepare-only"], False),
                                        (["--version", "0.1.0", "--build-number", "1"], True)):
            with self.subTest(arguments=arguments), \
                 patch.object(remote_build, "prepare_project", return_value=Path("D:/fixture-remote")), \
                 patch.object(remote_build.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run, \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(remote_build.main(arguments), 0)
                if should_build:
                    command = run.call_args.args[0]
                    self.assertEqual(command[command.index("--bundle-id") + 1], "com.jimi.remotecontrol")
                    self.assertEqual(command[command.index("--module-name") + 1], "jimi_remote_control.py")
                else:
                    run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
