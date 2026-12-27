# 测试阅读说明：本文件覆盖“文件、音频、视频传输与缓存”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Attachment routes and client retry paths, all local fixtures and mocked I/O."""

import ast
import asyncio
import copy
import io
from pathlib import Path
import re
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
import uuid
import wave

from flask import Flask, jsonify, request, send_file
from werkzeug.datastructures import FileStorage

import jimi_chat_media_server as media
from jimi_chat_media import ChatMedia

ROOT = Path(__file__).resolve().parents[1]


def wav(seconds=1):
    data = io.BytesIO()
    with wave.open(data, "wb") as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(8000)
        output.writeframes(b"\0\0" * int(8000 * seconds))
    return data.getvalue()


class ServerMediaTests(unittest.TestCase):
    def setUp(self):
        directory = ROOT / "build" / "test-temp"
        directory.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=directory)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = {"users": {"a": {}, "b": {}, "c": {}}, "groups": {"g": {"members": ["a", "b"]}}, "chats": {}}
        self.ban = {}; self.policy = set()
        app = Flask(__name__); app.testing = True
        app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
        names = {"bound_chat_attachment_request", "upload_chat_attachment", "get_chat_attachment", "send_msg",
                 "enforce_account_ban", "enforce_policy_acceptance", "get_room_id", "recall_message"}
        tree = ast.parse((ROOT / "123.py").read_text(encoding="utf-8"))
        selected = [node for node in tree.body if (isinstance(node, ast.FunctionDef) and node.name in names)
                    or (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in {
                        "BAN_ACTOR_FIELDS", "PUBLIC_BOOTSTRAP_ENDPOINTS"} for t in node.targets))]
        self.env = {"app": app, "jsonify": jsonify, "request": request, "send_file": send_file,
            "chat_media": media, "CHAT_ATTACHMENT_DIR": str(self.root), "DB_LOCK": threading.RLock(),
            "USER_DB": "users", "GROUP_DB": "groups", "CHAT_DB": "chats", "JIMI_AI_ID": "ai",
            "time": time, "uuid": uuid, "re": re, "mark_active": Mock(),
            "load_db": lambda name: copy.deepcopy(self.db[name]), "save_db": lambda name, data: self.db.update({name: copy.deepcopy(data)}),
            "user_summary": lambda sender: {"nickname": sender}, "moderate_chat_message": Mock(return_value=None),
            "public_account_ban": lambda phone: None, "queue_group_assistant": Mock(),
            "account_ban_status": lambda phone: self.ban.get(phone),
            "policy_status": lambda phone: {"policy_required": phone in self.policy}}
        exec(compile(ast.Module(body=selected, type_ignores=[]), "isolated-media-server", "exec"), self.env)
        self.client = app.test_client()

    def upload(self, content=b"document", name="notes.txt", kind="file", **extra):
        response = self.client.post("/api/upload_chat_attachment", data={"sender": "a", "receiver": "b",
            "target_type": "friend", "kind": kind, "file": (io.BytesIO(content), name), **extra})
        response.request.environ["wsgi.input"].close()
        return response

    def send(self, uploaded, **extra):
        return self.client.post("/api/send_msg", json={"sender": "a", "receiver": "b", "target_type": "friend",
            "content_type": "file", "media_url": uploaded["media_url"], "client_message_id": "fixture-1", **extra})

    def test_files_are_bounded_and_failure_cleans_partial_output(self):
        for payload in (b"", b"x" * 17):
            with patch.object(media, "MAX_ATTACHMENT_BYTES", 16):
                self.assertEqual(self.upload(payload).status_code, 400)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_remote_switches_block_upload_and_reuse_independently(self):
        from PIL import Image
        from jimi_feature_flags_server import FeatureFlagStore, install_feature_flag_routes
        store = FeatureFlagStore(self.root / "flags.json")
        install_feature_flag_routes(self.client.application, store)
        photo = io.BytesIO()
        Image.new("RGB", (2, 2)).save(photo, format="PNG")
        picture = self.upload(photo.getvalue(), "photo").json
        self.assertEqual(picture["attachment"]["source_mime"], "image/*")
        store.update({"chat_images": False})
        self.assertEqual(self.upload(photo.getvalue(), "photo.png").json["feature"], "chat_images")
        self.assertEqual(self.send(picture).json["feature"], "chat_images")
        mp4 = b"\0\0\0\x18ftyp" + bytes(64)
        generic = self.upload(mp4, "movie.mp4").json
        disguised = self.upload(wav(), "record.bin").json
        audio = self.upload(wav(), "sound.wav", "audio", voice="1").json
        store.update({"chat_video": False, "chat_audio": False})
        for response, flag in (
            (self.upload(mp4, "movie.mp4", "video"), "chat_video"),
            (self.upload(mp4, "movie.mp4"), "chat_video"),
            (self.send(generic), "chat_video"),
            (self.upload(wav(), "record.bin"), "chat_audio"),
            (self.send(disguised), "chat_audio"),
            (self.upload(wav(), "sound.wav", "audio", voice="1"), "chat_audio"),
            (self.send(audio, content_type="audio"), "chat_audio"),
        ):
            self.assertEqual((response.status_code, response.json["feature"]), (403, flag))
        doc = self.upload().json
        self.assertEqual(self.send(doc).json["status"], "success")
        store.update({"chat_files": False, "chat_video": True})
        self.assertEqual(self.upload().json["feature"], "chat_files")
        self.assertEqual(self.send(doc).json["feature"], "chat_files")
        self.assertEqual(self.upload(mp4, "movie.mp4", "video").json["status"], "success")
        response = self.client.get(doc["media_url"], headers={"X-Jimi-Account": "b"})
        self.assertEqual(response.status_code, 200)
        response.close()
        store.update({"send_messages": False})
        self.assertEqual(self.upload(mp4, "movie.mp4", "video").json["feature"], "send_messages")
        store.update({"send_messages": True})
        self.assertTrue(store.enabled("chat_video"))
        self.assertFalse(store.enabled("chat_images"))

    def test_filename_mime_and_untrusted_metadata_are_safe_and_canonical(self):
        uploaded = self.upload(b"<script>alert(1)</script>", "../../hello.html").json
        self.assertEqual(uploaded["attachment"]["name"], "hello.html")
        sent = self.send(uploaded, attachment={"name": "faked", "size": 0}).json["message"]
        self.assertEqual(sent["attachment"], uploaded["attachment"])
        response = self.client.get(uploaded["media_url"], headers={"X-Jimi-Account": "b"})
        self.assertTrue(response.headers["Content-Disposition"].startswith("attachment;"))
        self.assertEqual(response.mimetype, "application/octet-stream")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        response.close()

    def test_oxygen_share_validates_owner_live_post_and_only_stores_canonical_card(self):
        from jimi_feature_flags_server import FeatureFlagStore
        from jimi_oxygen_server import OxygenFeed, OxygenError
        from PIL import Image
        plus = set()
        store = FeatureFlagStore(self.root / "flags.json")
        feed = OxygenFeed(self.root, lock=self.env["DB_LOCK"], flags=store, users=lambda: {"a":"password"},
                          uids=lambda: {"a":"uid-a"}, nickname=lambda _: "测试用户",
                          policy=lambda _: {}, ban=lambda _: None, plus=plus.__contains__,
                          moderate=lambda *args: None)
        feed.install(self.client.application)
        self.db["friends"] = {"a":["b"]}
        self.env.update(oxygen_feed=feed, OxygenError=OxygenError, FRIEND_DB="friends")
        grant = self.client.post("/api/oxygen/auth", json={"phone":"a","password":"password"}).json["oxygen_token"]
        def share(pid, **extra):
            forged = {"kind":"oxygen_post", "post_id":pid, "title":"伪造", "url":"https://wrong.invalid",
                      "oxygen_token":"不应存储"}
            return self.client.post("/api/send_msg", json={"sender":"a", "receiver":"b",
                "target_type":"friend", "content_type":"share", "share_data":forged, "oxygen_token":grant, **extra})
        photo = io.BytesIO()
        Image.new("RGB", (6,6)).save(photo, format="PNG")
        photo.seek(0)
        pid = self.client.post("/api/oxygen/posts", headers={"X-JIMI-Account":"a","X-JIMI-Oxygen-Token":grant},
            data={"sender":"a", "text":"原帖", "kind":"image", "file":(photo,"photo.png")}).json["post"]["id"]
        self.assertEqual(share(pid).json["code"],"PLUS_REQUIRED")
        plus.add("a")
        self.assertEqual(share(pid, oxygen_token="invalid").status_code,401)
        self.assertEqual(share(pid, receiver="c").status_code,403)
        sent = share(pid).json["message"]["share_data"]
        self.assertEqual(sent["title"],"原帖")
        self.assertEqual(sent["url"],"")
        self.assertNotIn("oxygen_token",sent)
        self.assertNotIn(grant,str(self.db["chats"]))
        # A catalogue title need not have a JIMI feed post. Only public
        # identifiers survive the server, even when sharing the current episode.
        plus.clear()
        episode = {"kind": "anime_subject", "subject_id": 84171, "episode_id": 89001,
                   "title": "排球少年！！", "url": "https://wrong.invalid", "session": "private"}
        canonical = {"kind": "anime_subject", "subject_id": 84171, "episode_id": 89001,
                     "title": "排球少年！！", "query": "番剧", "content": "点击观看", "url": ""}
        for target in ({}, {"target_type": "group", "receiver": "g"}):
            self.assertEqual(share(None, share_data=episode, **target).json["message"]["share_data"], canonical)
        series = {k: v for k, v in episode.items() if k != "episode_id"}
        self.assertNotIn("episode_id", share(None, share_data=series).json["message"]["share_data"])
        self.assertEqual(share(None, share_data=episode, oxygen_token="invalid").status_code, 401)
        self.assertEqual(share(None, share_data=episode, receiver="c").status_code, 403)
        for invalid in ({"subject_id": True}, {"episode_id": 0}, {"title": ""}):
            self.assertEqual(share(None, share_data={**episode, **invalid}).status_code, 400)
        store.update({"oxygen_anime": False})
        self.assertEqual(share(None, share_data=episode).status_code, 403)
        store.update({"oxygen_anime": True})
        store.update({"oxygen_share":False})
        self.assertEqual(share(pid).json["code"], "FEATURE_DISABLED")
        self.assertEqual(share(None, share_data=episode).json["code"], "FEATURE_DISABLED")
        store.update({"oxygen_share":True})
        feed.unpublish(pid)
        self.assertEqual(share(pid).status_code,404)

    def test_sender_room_type_and_download_membership_are_checked(self):
        uploaded = self.upload().json
        for args in ({"sender": "c"}, {"receiver": "c"}, {"content_type": "audio"},
                     {"media_url": "https://untrusted.invalid/a"}, {"target_type": "other"}):
            self.assertEqual(self.send(uploaded, **args).status_code, 400)
        for account in (None, "missing", "c"):
            headers = {"X-Jimi-Account": account} if account else {}
            self.assertEqual(self.client.get(uploaded["media_url"], headers=headers).status_code, 403)
        group = self.upload(receiver="g", target_type="group").json
        response = self.client.get(group["media_url"], headers={"X-Jimi-Account": "b"})
        self.assertEqual(response.status_code, 200); response.close()
        self.db["groups"]["g"]["members"].remove("b")
        self.assertEqual(self.client.get(group["media_url"], headers={"X-Jimi-Account": "b"}).status_code, 403)

    def test_bans_policies_and_group_access_guard_upload_before_storage(self):
        self.ban["a"] = {"mode": "chat", "message": "blocked", "until": 999}
        self.assertEqual(self.upload().status_code, 403)
        self.ban.clear(); self.policy.add("a")
        self.assertEqual(self.upload().status_code, 403)
        self.policy.clear()
        self.assertEqual(self.upload(receiver="missing", target_type="group").status_code, 403)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_voice_real_duration_and_media_signature(self):
        result = self.upload(wav(), "voice.wav", "audio", voice="1", duration="59").json
        self.assertEqual(result["attachment"]["duration"], 1)
        self.assertTrue(result["attachment"]["voice"])
        self.assertEqual(self.upload(b"html", "movie.mp4", "video").status_code, 400)
        self.assertEqual(self.upload(wav(61), "voice.wav", "audio", voice="1").status_code, 400)
        self.assertEqual(self.upload(wav(), "voice.wav", "audio", duration="nan").status_code, 400)

    def test_voice_validation_bounds_sample_reads_and_rejects_truncated_recordings(self):
        recording = wav(40)
        reads = []
        readframes = wave.Wave_read.readframes
        def measured(stream, frames):
            reads.append(frames * stream.getnchannels() * stream.getsampwidth())
            return readframes(stream, frames)
        with patch.object(wave.Wave_read, "readframes", measured):
            self.assertEqual(self.upload(recording, "ok.wav", "audio", voice="1").status_code, 200)
            self.assertEqual(self.upload(recording[:-1], "cut.wav", "audio", voice="1").status_code, 400)
        self.assertLessEqual(max(reads), 64 * 1024)

    def test_retries_are_idempotent_and_moderation_sees_metadata(self):
        uploaded = self.upload().json
        first = self.send(uploaded).json
        second = self.send(uploaded).json
        self.assertEqual(first["message"]["id"], second["message"]["id"])
        self.assertEqual(len(self.db["chats"]["a_b"]), 1)
        checked = self.env["moderate_chat_message"].call_args.args[-1]
        self.assertEqual(checked["attachment"]["name"], "notes.txt")
        result = self.client.post("/api/recall_message", json={"phone": "a", "target_id": "b",
            "target_type": "friend", "message_id": first["message"]["id"]})
        self.assertIsNone(result.json["message"]["attachment"])

    def test_request_limit_is_only_raised_for_attachment_route(self):
        # Exercise the route hook with a content length header without allocating 34 MB.
        with self.env["app"].test_request_context("/api/upload_chat_attachment", method="POST"):
            self.env["bound_chat_attachment_request"]()
            self.assertEqual(request.max_content_length, 33 * 1024 * 1024)
        with self.env["app"].test_request_context("/api/send_msg", method="POST"):
            self.env["bound_chat_attachment_request"]()
            self.assertEqual(request.max_content_length, 16 * 1024 * 1024)


class ClientMediaTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_queue_open_and_retry_check_account_filename_and_message(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            scope, client = "a" * 64, "c" * 32
            owner = root / "outgoing_media" / scope / (client + ".wav")
            other = root / "outgoing_media" / ("b" * 64) / owner.name
            unrelated = root / owner.name
            wrong_message = owner.with_name("d" * 32 + ".wav")
            wrong_name = owner.with_name("notes.wav")
            for path in (owner, other, unrelated, wrong_message, wrong_name):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"offline fixture")
            room = {"id": "b", "type": "friend"}
            message = {"client_message_id": client, "sender": "a", "type": "audio", "_send_state": "failed",
                       "attachment": {"name": "voice.wav"}, "_upload_filename": "voice.wav"}
            ui = SimpleNamespace(store=SimpleNamespace(root=root), _cache_scope=lambda: scope, chat_epoch=1,
                api=SimpleNamespace(upload_bytes=Mock(), send_message=Mock()), _sending_ids=set(), active_chat=room,
                feature_enabled=lambda _: True, _outgoing_room=lambda *args: ("a", "b"),
                _outgoing_retry_allowed=lambda *args: True, _publish_outgoing=lambda *args: args[-1],
                page=SimpleNamespace(run_task=Mock()), _scroll_outgoing_latest=AsyncMock(), call_api=AsyncMock(),
                show_chat_error=Mock())
            ui._finish_outgoing = ui._sending_ids.discard
            media_client = ChatMedia(ui)
            self.assertEqual(media_client._download(dict(message, _local_attachment=str(owner)), scope, "a"), owner)
            # Cached confirmed messages from older clients can omit the client ID.
            self.assertEqual(media_client._download({"_local_attachment": str(owner)}, scope, "a"), owner)
            for path in (other, unrelated, wrong_message, wrong_name):
                with self.subTest(path=path):
                    invalid = dict(message, _local_attachment=str(path))
                    with self.assertRaises(ValueError):
                        media_client._download(invalid, scope, "a")
                    await media_client.retry(invalid)
                    self.assertIn("待发附件已失效", str(ui.show_chat_error.call_args.args[0]))
            ui.call_api.assert_not_awaited()

    async def test_simultaneous_open_and_transcription_do_not_share_partial_files(self):
        gate = threading.Barrier(2, timeout=4)
        class SimultaneousResponse(io.BytesIO):
            def read(self, size):
                if self.tell() == 0:
                    gate.wait()
                return super().read(size)
        with tempfile.TemporaryDirectory() as folder:
            ui = SimpleNamespace(store=SimpleNamespace(root=Path(folder)),
                api=SimpleNamespace(absolute_media_url=lambda path: "https://fixture.invalid" + path))
            message = {"media_url": "/api/chat_attachment/" + "a" * 48,
                       "attachment": {"name": "voice.wav", "size": 7}}
            controller = ChatMedia(ui)
            opener = Mock()
            opener.open.side_effect = lambda *args, **kwargs: SimultaneousResponse(b"fixture")
            with patch("jimi_chat_media.urllib.request.build_opener", return_value=opener):
                first, second = await asyncio.gather(*[
                    asyncio.to_thread(controller._download, message, "scope", "account") for _ in range(2)])
            self.assertEqual(first, second)
            self.assertEqual(first.read_bytes(), b"fixture")
            self.assertEqual(list(first.parent.glob("*.partial")), [])

    async def test_malformed_cached_attachment_still_renders(self):
        ui = SimpleNamespace(palette=SimpleNamespace(text="#111111", on_accent="#ffffff"))
        controller = ChatMedia(ui)
        for metadata in ("bad", {"duration": "nan", "size": "bad", "voice": True},
                         {"duration": [], "size": float("inf"), "voice": True}):
            self.assertIsNotNone(controller.render({"type": "audio", "attachment": metadata}, True))

    async def test_cancelled_recording_removes_only_recorder_temp_file(self):
        directory = ROOT / "build" / "test-temp"
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory) as folder:
            path = Path(folder) / "jimi_voice" / "voice_123456.wav"
            path.parent.mkdir(); path.write_bytes(wav())
            ui = SimpleNamespace(active_chat=None, chat_epoch=1, _cache_scope=lambda: "scope")
            await ChatMedia(ui).send_recording(str(path), 1)
            self.assertFalse(path.exists())
            selected = Path(folder) / "recording.wav"
            selected.write_bytes(wav())
            await ChatMedia(ui).send_recording(str(selected), 1)
            self.assertTrue(selected.exists())

    async def test_download_uses_account_header_and_rejects_external_urls_and_partial_bytes(self):
        directory = ROOT / "build" / "test-temp"
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory) as folder:
            ui = SimpleNamespace(store=SimpleNamespace(root=Path(folder)),
                api=SimpleNamespace(absolute_media_url=lambda path: "https://fixture.invalid" + path))
            controller = ChatMedia(ui)
            message = {"media_url": "/api/chat_attachment/" + "b" * 48,
                       "attachment": {"name": "notes.txt", "size": 5}}
            opener = Mock(); opener.open.return_value = io.BytesIO(b"short")
            with patch("jimi_chat_media.urllib.request.build_opener", return_value=opener):
                local = controller._download(message, "scope", "account")
                self.assertEqual(local.read_bytes(), b"short")
                self.assertEqual(opener.open.call_args.args[0].get_header("X-jimi-account"), "account")
                local.unlink()
                opener.open.return_value = io.BytesIO(b"bad")
                with self.assertRaisesRegex(ValueError, "不完整"):
                    controller._download(message, "scope", "account")
                self.assertEqual(list(local.parent.iterdir()), [])
                with self.assertRaisesRegex(ValueError, "地址无效"):
                    controller._download({**message, "media_url": "https://other.invalid/file"}, "scope", "account")

    async def test_failed_send_reuses_upload_and_identifier_on_retry(self):
        chat = {"id": "b", "type": "friend"}
        posted = []
        response = {"status": "success", "message": {"id": "confirmed"}}
        api = SimpleNamespace(upload_bytes=Mock(), send_message=Mock())
        ui = SimpleNamespace(active_chat=chat, chat_epoch=3, _cache_scope=lambda: "scope", _sending_ids=set(),
            feature_enabled=lambda key: True,
            _outgoing_room=lambda chat, scope: (scope, chat["type"], chat["id"]),
            _outgoing_retry_allowed=lambda *args: True, _publish_outgoing=lambda chat, scope, message: posted.append(dict(message)) or message,
            page=SimpleNamespace(run_task=Mock()), _scroll_outgoing_latest=AsyncMock(),
            _scroll_chat_to_latest=AsyncMock(), load_chat_messages=AsyncMock(), api=api,
            _confirm_outgoing=Mock(), show_chat_error=Mock(), call_api=AsyncMock(side_effect=[OSError("offline"), response]))
        ui._finish_outgoing = ui._sending_ids.discard
        outgoing = {"sender": "a", "type": "file", "client_message_id": "same-id", "_send_state": "sending",
                    "media_url": "/api/chat_attachment/" + "a" * 48, "attachment": {"name": "notes.txt", "size": 1}}
        client = ChatMedia(ui)
        await client._send(outgoing, chat, "scope", 3)
        self.assertEqual(posted[-1]["_send_state"], "failed")
        await client.retry(posted[-1])
        self.assertEqual(ui.call_api.await_count, 2)
        for call in ui.call_api.await_args_list:
            self.assertIs(call.args[0], api.send_message)
            self.assertEqual(call.args[-2], "same-id")
        self.assertFalse(ui._sending_ids)

    async def test_scope_change_during_picker_does_not_send(self):
        ui = SimpleNamespace(active_chat={"id": "b", "type": "friend"}, chat_epoch=3,
                             _cache_scope=lambda: "scope", show_chat_error=Mock(), feature_enabled=lambda key: True)
        controller = ChatMedia(ui)
        async def picked(**kwargs):
            ui.chat_epoch += 1
            return [SimpleNamespace(name="file.txt", path=None, bytes=b"data", size=4)]
        with patch("jimi_chat_media.ft.FilePicker") as picker, patch.object(controller, "_queue", new_callable=AsyncMock) as queue:
            picker.return_value.pick_files = picked
            await controller.pick("file")
            queue.assert_not_awaited()

    async def test_generic_picker_rechecks_media_kind_after_selecting_file(self):
        flags = {"chat_files": True, "chat_video": False}
        ui = SimpleNamespace(active_chat={"id": "b"}, chat_epoch=1, _cache_scope=lambda: "scope",
                             feature_enabled=flags.__getitem__, show_chat_error=Mock())
        client = ChatMedia(ui)
        with patch("jimi_chat_media.ft.FilePicker") as picker, patch.object(client, "_queue", new_callable=AsyncMock) as queue:
            picker.return_value.pick_files = AsyncMock(return_value=[SimpleNamespace(name="film.mp4")])
            await client.pick("file")
            queue.assert_not_awaited()
            self.assertIn("视频", str(ui.show_chat_error.call_args.args[0]))

    async def test_voice_bubble_hides_size_and_offers_play_pause_and_seek(self):
        import flet as ft
        from test_ui_versions import walk
        ui = SimpleNamespace(palette=SimpleNamespace(text="#111111", on_accent="#ffffff"))
        controller = ChatMedia(ui)
        message = {"type": "audio", "id": "voice-1",
                   "attachment": {"voice": True, "duration": 3, "size": 48213}}
        body = controller.render(message, True)
        texts = [str(c.value) for c in walk(body) if isinstance(c, ft.Text)]
        self.assertEqual(texts, [])
        self.assertLessEqual(body.width, 172)
        self.assertEqual(body.content.height, 32)
        self.assertFalse([t for t in texts if "KB" in t or "MB" in t])
        self.assertTrue(any(isinstance(c, ft.Slider) for c in walk(body)))
        # 条形动画在气泡内部，播放/暂停由同一个 IconButton 切换。
        self.assertTrue(any(isinstance(c, ft.IconButton) and c.icon == ft.Icons.PLAY_ARROW_ROUNDED
                            for c in walk(body)))

    async def test_voice_playback_scales_waveform_without_changing_layout_height(self):
        import flet as ft
        ui = SimpleNamespace(palette=SimpleNamespace(text="#111111", on_accent="#ffffff"))
        controller = ChatMedia(ui)
        message = {"type": "audio", "id": "fixed-height",
                   "attachment": {"voice": True, "duration": 60}}
        body = controller.render(message, False)
        refs = None
        def capture(value):
            nonlocal refs
            refs = value
        with patch.object(controller, "toggle_voice", side_effect=capture):
            from test_ui_versions import walk
            button = next(c for c in walk(body) if isinstance(c, ft.IconButton))
            await button.on_click(None)
        original = (body.width, body.content.height, [bar.height for bar in refs["bars"]])
        controller._voice = refs
        refs["playing"] = True
        states = [{"available": True, "ready": True, "duration": 60000,
                   "position": index * 1000, "playing": index < 5} for index in range(6)]
        ui._app_icon_service = lambda: SimpleNamespace(chat_audio_state=AsyncMock(side_effect=states))
        with patch.object(controller, "_voice_paint"), patch("jimi_chat_media.asyncio.sleep", new=AsyncMock()):
            await controller._voice_poll(refs)
        self.assertEqual((body.width, body.content.height, [bar.height for bar in refs["bars"]]), original)
        self.assertTrue(all(isinstance(bar.scale, (int, float)) for bar in refs["bars"]))

    async def test_transcribe_writes_text_back_to_the_voice_message(self):
        message = {"type": "audio", "id": "voice-1", "attachment": {"voice": True, "duration": 2}}
        service = SimpleNamespace(voice_transcribe=AsyncMock(
            return_value={"available": True, "text": "你好世界"}))
        ui = SimpleNamespace(palette=SimpleNamespace(text="#111111", on_accent="#ffffff"),
            chat_epoch=1, phone="a", _cache_scope=lambda: "scope", chat_messages=[message],
            _app_icon_service=lambda: service, _save_current_chat=Mock(),
            render_chat_messages=Mock(), show_snack=Mock(), show_chat_error=Mock(),
            _message_cache_id=lambda item: str(item.get("id")))
        controller = ChatMedia(ui)
        controller._download = Mock(return_value=ROOT / "build" / "test-temp" / "voice.wav")
        await controller.transcribe(message)
        self.assertEqual(message["_transcript"], "你好世界")
        ui.render_chat_messages.assert_called_once()
        ui.show_chat_error.assert_not_called()

    async def test_pending_voice_open_cannot_survive_room_account_or_stop_change(self):
        for change in ("room", "account", "stop"):
            with self.subTest(change=change):
                ui = SimpleNamespace(chat_epoch=1, phone="a", scope="first", show_chat_error=Mock())
                ui._cache_scope = lambda: ui.scope
                controller = ChatMedia(ui)
                async def opened(path):
                    if change == "room":
                        ui.chat_epoch += 1
                    elif change == "account":
                        ui.scope = "second"
                        ui.phone = "b"
                    await controller.stop()
                    return {"available": True, "ready": False}
                service = SimpleNamespace(chat_audio_open=AsyncMock(side_effect=opened),
                                          chat_audio_command=AsyncMock())
                ui._app_icon_service = lambda: service
                controller._download = Mock(return_value=Path("fixture.wav"))
                controller._voice_icon = Mock()
                controller._voice_task_start = Mock()
                refs = {"message": {"id": "voice"}, "path": "", "playing": False}
                await controller.toggle_voice(refs)
                self.assertIsNone(controller._voice)
                controller._voice_task_start.assert_not_called()
                self.assertTrue(service.chat_audio_command.await_count >= 1)
                self.assertTrue(all(call.args[0] == "stop" for call in service.chat_audio_command.await_args_list))

    async def test_late_resume_reply_does_not_stop_or_repaint_new_room_voice(self):
        ui = SimpleNamespace(chat_epoch=1, phone="a", _cache_scope=lambda: "scope", show_chat_error=Mock())
        controller = ChatMedia(ui)
        old = {"message": {"id": "old"}, "path": "old.wav", "playing": False, "task": None}
        new = {"message": {"id": "new"}, "path": "", "playing": False, "task": None}
        controller._voice = old
        controller._download = Mock(return_value=Path("new.wav"))
        controller._voice_icon = Mock()
        controller._voice_task_start = Mock()
        async def command(action):
            if action == "play":
                ui.chat_epoch += 1
                await controller.stop()
                await controller.toggle_voice(new)
            return {"available": True, "ready": True}
        service = SimpleNamespace(chat_audio_command=AsyncMock(side_effect=command),
                                  chat_audio_open=AsyncMock(return_value={"available": True, "ready": True}))
        ui._app_icon_service = lambda: service
        await controller.toggle_voice(old)
        self.assertIs(controller._voice, new)
        controller._voice_task_start.assert_called_once_with(new)
        self.assertEqual([call.args[0] for call in service.chat_audio_command.await_args_list], ["play", "stop"])

    async def test_stop_during_previous_voice_cleanup_cancels_next_open(self):
        ui = SimpleNamespace(chat_epoch=1, phone="a", _cache_scope=lambda: "scope", show_chat_error=Mock())
        controller = ChatMedia(ui)
        controller._voice = {"playing": True, "task": None}
        controller._voice_icon = Mock()
        controller._download = Mock(return_value=Path("new.wav"))
        async def command(action):
            if service.chat_audio_command.await_count == 1:
                await controller.stop()
            return {"available": True}
        service = SimpleNamespace(chat_audio_command=AsyncMock(side_effect=command), chat_audio_open=AsyncMock())
        ui._app_icon_service = lambda: service
        await controller.toggle_voice({"message": {"id": "new"}, "path": "", "playing": False})
        self.assertIsNone(controller._voice)
        controller._download.assert_not_called()
        service.chat_audio_open.assert_not_awaited()

    async def test_transcribe_reports_missing_model_without_writing_text(self):
        message = {"type": "audio", "id": "voice-2", "attachment": {"voice": True, "duration": 2}}
        service = SimpleNamespace(voice_transcribe=AsyncMock(
            return_value={"available": False, "reason": "model_required"}))
        ui = SimpleNamespace(palette=SimpleNamespace(text="#111111", on_accent="#ffffff"),
            chat_epoch=1, phone="a", _cache_scope=lambda: "scope", chat_messages=[message],
            _app_icon_service=lambda: service, _save_current_chat=Mock(),
            render_chat_messages=Mock(), show_snack=Mock(), show_chat_error=Mock(),
            _message_cache_id=lambda item: str(item.get("id")))
        controller = ChatMedia(ui)
        controller._download = Mock(return_value=ROOT / "build" / "test-temp" / "voice.wav")
        await controller.transcribe(message)
        self.assertNotIn("_transcript", message)
        self.assertIn("语音模型", str(ui.show_chat_error.call_args.args[0]))


if __name__ == "__main__":
    unittest.main()
