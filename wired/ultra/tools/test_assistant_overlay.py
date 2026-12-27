"""Offline tests for Oxygen draft delivery and AAR isolation."""

import asyncio
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch
from zipfile import ZipFile

if __package__:
    from . import assistant_overlay as rig
else:
    import assistant_overlay as rig


class Draft(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.nonce = self.root / "rig-session"
        self.prompt = self.root / "rig-prompt.json"
        env = patch.dict(os.environ, FLET_PLATFORM="android",
                         FLET_APP_STORAGE_DATA=str(self.root / "data"))
        env.start()
        self.addCleanup(env.stop)
        self.ui = NS(phone=True, _startup_access_ready=True, _full_account_ban=False,
                     _policy_pending=lambda: False, oxygen_active=True,
                     feature_enabled=lambda key: True, _cache_scope=lambda: "scope",
                     _selected_ai_model_id=lambda: "model", _run_ai=Mock(), call_api=AsyncMock(),
                     session={}, _stopped=False, _background_messages=NS(visible=True),
                     _secondary_stack=[], _functions=NS(_active=None),
                     _navigation_transitioning=False, page=NS(run_task=Mock()),
                     show_primary=Mock(), show_snack=Mock())
        self.assistant = self.ui._oxygen_search = NS(
            identity=rig._identity(self.ui), draft="", field=NS(value="", update=Mock()),
            busy=False, shared=None, pending_question=None, _select=Mock(), send=Mock(),
            composer=NS(attachments=[], _picking=False, _sending=False,
                        _current=lambda: True, changed=Mock()))
        rig.activate(self.ui)

    def enqueue(self, **kwargs):
        row = dict(text="为什么天空是蓝的？", session=self.nonce.read_text(),
                   timestamp=int(time.time()))
        row.update(kwargs)
        self.prompt.write_text(json.dumps(row), encoding="utf-8")

    def route(self, name, age=0):
        path = self.root / "rig-route.json"
        path.write_text(json.dumps(dict(route=name, timestamp=int(time.time()) - age)),
                        encoding="utf-8")
        return path

    def test_cold_start_and_hydrogen_chat(self):
        self.ui.oxygen_active = False
        self.ui.phone = ""
        path = self.route("chat")
        rig.revoke(self.ui)
        rig.activate(self.ui)
        self.assertTrue(path.exists())
        self.ui.phone = True
        self.ui._startup_access_ready = False
        rig.activate(self.ui)
        self.assertTrue(path.exists())
        self.ui._startup_access_ready = True
        self.ui._policy_pending = lambda: True
        rig.activate(self.ui)
        self.assertTrue(path.exists())
        self.ui._policy_pending = lambda: False
        rig.activate(self.ui)
        rig.activate(self.ui)
        self.assertFalse(path.exists())
        self.ui.show_primary.assert_called_once_with("chat", animate=False)
        self.assertFalse(self.nonce.exists())

    def hydrogen(self):
        ui = self.ui
        ui.oxygen_active = False
        ui.active_tab = "chat"
        ui.store = NS(settings={"edition": "hydrogen"}, save_settings=Mock())
        ui._oxygen_feed = object()
        ui.page_header, ui.go_back = Mock(), Mock()
        ui.show_secondary = Mock(side_effect=lambda view, kind: ui._secondary_stack.append(
            {"kind": kind, "view": view}))

        def pop():
            entry = ui._secondary_stack.pop()
            entry["closing"] = True
            rig.popped(ui, entry)
            return True

        ui._pop_secondary_now = Mock(side_effect=pop)

        class Feed:
            def __init__(self, host):
                self.ui, self.scope = host, host._cache_scope()
                self.items, self.cursor = [], None
                self.stop_inline = Mock()

            def destination(self):
                return self.ui.active_tab, id(self.ui._secondary_stack[-1])

        class Weather:
            def __init__(self, owner):
                self.scope = owner._cache_scope()
                self.start, self.paint, self.leave = Mock(), Mock(), Mock()

        def library(feed):
            if feed.current("oxygen_anime"):
                feed.ui.show_secondary("番剧", kind="oxygen_anime")

        ft = NS(ListView=NS, Container=NS, Column=NS, TextButton=lambda label, **kw: NS(**kw),
                Text=lambda value: NS(value=value))
        return patch.dict(sys.modules, flet=ft, jimi_weather=NS(Weather=Weather),
                          jimi_oxygen_feed=NS(Feed=Feed, _ID=re.compile(r"[1-9]\d*"), _LIMIT=12),
                          jimi_oxygen_anime=NS(show_library=library))

    def test_hydrogen_overlays_and_regular_icon_restore_only_owned_pages(self):
        ui = self.ui
        with self.hydrogen():
            original, saved = ui._oxygen_feed, ui.session
            draft = {"kind": "chat", "draft": "不要覆盖"}
            ui._secondary_stack.append(draft)
            self.route("jimi")
            rig.activate(ui)
            ui._pop_secondary_now.assert_not_called()
            for name, kind in (("life", "oxygen_life"), ("video", "oxygen_feed"),
                               ("anime", "oxygen_anime")):
                self.route(name)
                rig.activate(ui)
                self.assertFalse(ui.oxygen_active)
                self.assertEqual(ui.active_tab, "chat")
                self.assertEqual(ui._secondary_stack[-1]["kind"], kind)
                self.assertEqual(len(ui._secondary_stack), 2)
                self.assertIs(ui._secondary_stack[0], draft)
                if name == "life":
                    weather = ui._rig_shortcut.weather
                    self.assertTrue(weather.current())
                    weather.start.assert_called_once()
                if name == "video":
                    self.assertFalse(weather.current())
                    weather.leave.assert_called_once()
                    self.assertTrue(ui._rig_shortcut.feed.current())
            host = ui._rig_shortcut
            host.show_secondary("详情", kind="oxygen_anime")
            rig.activate(ui)  # Returning from playback with no normal-launch marker.
            self.assertEqual(len(ui._secondary_stack), 3)
            self.route("jimi")
            rig.activate(ui)
            self.assertFalse(host.feed.current())
            self.assertIsNone(ui._rig_shortcut)
            self.assertEqual(ui._secondary_stack, [draft])
            self.assertEqual(draft["draft"], "不要覆盖")
            self.assertIs(ui._oxygen_feed, original)
            self.assertIs(ui.session, saved)
            self.assertEqual(ui.store.settings, {"edition": "hydrogen"})
            ui.store.save_settings.assert_not_called()
            ui.show_primary.assert_not_called()

    def test_hydrogen_cold_login_and_back(self):
        ui = self.ui
        with self.hydrogen():
            ui.phone = ""
            path = self.route("anime")
            rig.activate(ui)
            self.assertTrue(path.exists())
            ui.phone = "mock"
            ui._startup_access_ready = False
            rig.activate(ui)
            self.assertTrue(path.exists())
            ui._startup_access_ready = True
            rig.activate(ui)
            self.assertFalse(path.exists())
            host = ui._rig_shortcut
            self.assertTrue(host.current())
            ui._pop_secondary_now()
            self.assertFalse(host.current())
            self.assertIsNone(ui._rig_shortcut)
            self.assertFalse(ui.oxygen_active)
            ui.show_primary.assert_not_called()
            ui.store.save_settings.assert_not_called()

    def test_hydrogen_access_checks_and_session_revocation(self):
        ui = self.ui
        with self.hydrogen():
            for flag in ("oxygen", "oxygen_feed", "oxygen_anime"):
                ui.feature_enabled = lambda key: key != flag
                self.route("anime")
                rig.activate(ui)
                ui.show_secondary.assert_not_called()
            ui.feature_enabled = lambda key: True
            self.route("anime")
            rig.activate(ui)
            host = ui._rig_shortcut
            self.assertTrue(host.feed.current("oxygen_anime"))
            ui.feature_enabled = lambda key: key != "oxygen"
            self.assertFalse(host.feed.current("oxygen_anime"))
            ui.feature_enabled = lambda key: True
            ui.session = {}
            self.assertFalse(host.feed.current())
            rig.logout(ui)
            self.assertIsNone(ui._rig_shortcut)

    def test_reject_stale_bad_disabled_and_guard_drafts(self):
        for name, age in (("chat", 121), ("chat", -15), ("logout", 0), ([], 0)):
            path = self.route(name, age)
            rig.activate(self.ui)
            self.assertFalse(path.exists())
        self.ui.feature_enabled = lambda key: key != "oxygen_feed"
        self.route("anime")
        rig.activate(self.ui)
        self.ui.active_tab = "search"
        self.assistant.field.value = "留在这里"
        self.route("life")
        rig.activate(self.ui)
        self.assertEqual(self.assistant.field.value, "留在这里")
        path = self.route("chat")
        rig.logout(self.ui)
        self.assertFalse(path.exists())
        self.ui.show_primary.assert_not_called()

    def test_life_and_anime_on_foreground(self):
        self.ui._background_messages.visible = False
        path = self.route("life")
        rig.activate(self.ui)
        self.assertTrue(path.exists())
        self.ui._background_messages.visible = True
        rig.activate(self.ui)
        self.ui.show_primary.assert_called_once_with("life", animate=False)
        self.ui.active_tab = "home"
        self.ui._oxygen_feed = NS(current=lambda: True)
        show = Mock()
        with patch.dict(sys.modules, jimi_oxygen_anime=NS(show_library=show)):
            self.route("anime")
            rig.activate(self.ui)
            self.ui.show_primary.assert_called_with("home", animate=False)
            show.assert_called_once_with(self.ui._oxygen_feed)

    def test_video_channel_filters_paginates_and_waits_for_tap(self):
        ui = self.ui
        ui.active_tab = "home"
        ui.go_back = Mock()
        ui.page_header = Mock()
        ui.show_secondary = Mock(side_effect=lambda view, kind: ui._secondary_stack.append({}))
        post = {"kind": "video", "id": "5", "media_url": "clip"}
        feed = ui._oxygen_feed = NS(
            current=lambda: True, stop_inline=Mock(), update=Mock(), destination=lambda: "home",
            card=Mock(), player=Mock(), items=[{"kind": "text", "id": "2"}, post],
            media=lambda p: p.get("media_url", ""), cursor="next",
            api=AsyncMock(return_value={"items": [post, {**post, "id": "6"},
                                                   {**post, "id": "7", "media_url": ""}]}))
        ft = NS(ListView=NS, Container=NS, Column=NS, TextButton=lambda label, **kw: NS(**kw),
                ProgressRing=NS, Alignment=NS(CENTER=0))
        with patch.dict(sys.modules, flet=ft,
                        jimi_oxygen_feed=NS(_ID=re.compile(r"[1-9][0-9]{0,18}"), _LIMIT=12)):
            self.route("video")
            rig.activate(ui)
            feed.card.assert_called_once_with(post, inline=False)
            view = ui.show_secondary.call_args.args[0]
            listing = view.controls[-1]
            asyncio.run(listing.controls[-1].on_click())
            feed.api.assert_awaited_once()
            self.assertEqual(feed.api.call_args.kwargs["query"]["cursor"], "next")
            self.assertEqual(feed.card.call_count, 2)
            feed.card.assert_called_with({**post, "id": "6"}, inline=False)
            feed.player.assert_not_called()

    def test_resume_prefills_once_and_never_sends(self):
        self.ui._background_messages.visible = False
        self.enqueue()
        rig.activate(self.ui)
        self.assertTrue(self.prompt.exists())
        self.ui._background_messages.visible = True
        rig.activate(self.ui)
        rig.activate(self.ui)
        self.ui.show_primary.assert_called_once_with("search", animate=False)
        self.assistant._select.assert_called_once_with(1)
        self.assertEqual(self.assistant.field.value, "为什么天空是蓝的？")
        self.assistant.field.update.assert_called_once()
        self.assistant.composer.changed.assert_called_once()
        self.assistant.send.assert_not_called()
        self.assertFalse(self.prompt.exists())
        self.assertFalse((self.root / "rig-claim.json").exists())

    def test_protect_drafts_and_pending_attachments(self):
        self.assistant.field.value = "不要覆盖"
        self.enqueue()
        rig.activate(self.ui)
        self.assertEqual(self.assistant.field.value, "不要覆盖")
        self.assistant.field.value = ""
        self.assistant.composer.attachments = ["local"]
        self.enqueue()
        rig.activate(self.ui)
        self.assertEqual(self.ui.show_snack.call_count, 2)
        self.assertFalse(self.prompt.exists())
        self.ui.show_primary.assert_not_called()

    def test_stale_malformed_or_ineligible(self):
        for row in (dict(timestamp=0), dict(timestamp=time.time()+20),
                    dict(session="stale"), dict(text=""), dict(text="a"*4097),
                    dict(text=123), dict(timestamp=None)):
            self.enqueue(**row)
            rig.activate(self.ui)
            self.assertFalse(self.prompt.exists())
        self.prompt.write_bytes(b"{")
        rig.activate(self.ui)
        self.enqueue()
        self.ui.feature_enabled = lambda key: key != "ai_search"
        rig.activate(self.ui)
        self.assertFalse(self.nonce.exists())
        self.assertFalse(self.prompt.exists())
        self.ui.show_primary.assert_not_called()

    def test_same_scope_new_login_and_logout(self):
        old = self.nonce.read_text()
        self.enqueue()
        self.ui.session = {}
        rig.activate(self.ui)
        self.assertNotEqual(self.nonce.read_text(), old)
        self.assertFalse(self.prompt.exists())
        self.ui.show_primary.assert_not_called()
        self.enqueue()
        rig.logout(self.ui)
        self.assertEqual({p.name for p in self.root.iterdir()}, {"rig-ai-status.json", "rig-panel-status.json"})
        self.assertEqual(self.state(), "login")

    def state(self):
        status = json.loads((self.root / "rig-ai-status.json").read_text(encoding="utf-8"))
        self.assertEqual(set(status), {"state", "timestamp"})
        return status["state"]

    def panel_fixture(self):
        ui = self.ui
        ui.phone = "local-owner"
        ui._contacts_scope = "scope"
        ui.friends = [{"phone": "local-peer", "nickname": "测试好友", "unread_count": 2},
                      {"phone": "locked", "nickname": "隐藏", "locked": True}]
        ui.groups = [{"id": "secret", "name": "加密群", "secure_group": True}]
        ui._background_messages.visible = False
        ui._chat_display_name = lambda row: row["nickname"]
        ui._chat_cache_key = lambda chat: f"chat:{chat['type']}:{chat['id']}"
        ui.store = NS(read_cache=Mock(return_value={}), read_chat_preview=Mock(return_value={"messages": [
            {"id": "a", "sender": "local-owner", "type": "text", "msg": "已发送"},
            {"id": "b", "sender": "local-peer", "type": "text", "msg": "不可见", "encrypted": True},
            {"id": "c", "sender": "local-peer", "type": "recalled", "msg": "已撤回"},
            {"id": "d", "sender": "local-peer", "type": "text", "msg": "未读", "time": "13:50:00"},
        ]}), favorite_records=Mock(return_value=[
            {"id": "a", "kind": "result", "payload": {"title": "已收藏的标题", "url": "sensitive"}},
            {"id": "b", "kind": "history", "payload": {"query": "历史"}},
            {"id": "c", "kind": "message", "payload": {"msg": "私密"}},
            {"id": "d", "kind": "anime", "payload": {"title": "番剧名", "subject_id": 1}},
        ]))
        ui._new_outgoing = Mock(return_value={"sender": ui.phone})
        ui._confirm_outgoing = Mock()
        ui.api = NS(send_message=Mock(), get_messages=Mock(), mark_read=Mock(),
                    base_url="https://fake.invalid", absolute_media_url=lambda path: "https://fake.invalid" + path)
        ui.call_api.return_value = ([], 0)
        rig.activate(ui)
        return ui._rig_ai.panels

    def panel_call(self, action, thread="", text="", **extra):
        obj = self.ui._rig_ai.panels
        row = dict(id=os.urandom(16).hex(), action=action, session=obj.token, text=text,
                   thread=thread, timestamp=time.time())
        row.update(extra)
        obj.path("reply.json").unlink(missing_ok=True)
        obj.path("active").write_text(row["id"], encoding="ascii")
        obj.path("request.json").write_text(json.dumps(row), encoding="utf-8")
        request = obj.take()
        self.assertFalse(obj.path("claim.json").exists())
        if request:
            asyncio.run(obj.respond(*request))
        if obj.path("reply.json").exists():
            reply = json.loads(obj.path("reply.json").read_text(encoding="utf-8"))
            self.assertEqual(reply["id"], row["id"])
            self.assertEqual(reply["session"], obj.token)
            return reply

    def test_local_panels_no_network_no_private_data(self):
        panel = self.panel_fixture()
        self.assertEqual(panel.state, "ready")
        result = self.panel_call("chats")
        self.assertEqual(len(result["items"]), 1)
        room = result["items"][0]
        self.assertRegex(room["id"], "^[0-9a-f]{32}$")
        self.assertEqual((room["title"], room["unread"], room["text"]), ("测试好友", 2, "未读"))
        self.assertEqual(self.ui.friends[0]["unread_count"], 2)
        saved = self.panel_call("favorites")
        self.assertEqual([r["title"] for r in saved["items"]], ["已收藏的标题", "番剧名"])
        self.assertNotIn("sensitive", str(saved))
        self.ui.call_api.assert_not_awaited()
        self.ui.show_primary.assert_not_called()
        offline = RuntimeError("not returned")
        offline.code = "CONNECTION_ERROR"
        self.ui.call_api.side_effect = offline
        history = self.panel_call("messages", room["id"])
        self.assertTrue(history["offline"])
        self.assertEqual([(r["text"], r["mine"]) for r in history["items"]],
                         [("已发送", True), ("未读", False)])
        self.assertNotIn("local-peer", json.dumps([history, room]))
        self.assertEqual(self.ui.friends[0]["unread_count"], 2)
        self.ui.call_api.assert_awaited_once_with(self.ui.api.get_messages, self.ui.phone,
                                                   "local-peer", "friend", None, 24, True)

    def test_panel_fresh_history_and_real_paging_without_read_receipt(self):
        self.panel_fixture()
        ui = self.ui
        ui.store.read_chat_preview.return_value = {}
        ui.friends[0]["avatar"] = "/api/media/peer.png"
        ui.session["avatar"] = "/api/media/me.jpg"
        room = self.panel_call("chats")["items"][0]
        key = room["id"]
        self.assertRegex(room["avatar"], "^[0-9a-f]{32}$")
        ui.call_api.assert_not_awaited()
        for invalid in (-1, True, 1.1, "2", 2**31):
            self.assertIsNone(self.panel_call("messages", key, before=invalid))
        self.assertTrue(self.panel_call("messages", key, before=3)["error"])
        ui.call_api.assert_not_awaited()
        records = [dict(id="m"+str(i), sender="local-peer", msg=str(i)) for i in range(51)]
        records[-1].update(sender=ui.phone)
        records[3].update(type="video", msg="do not expose media URL")
        records[4].update(type="audio", attachment={"voice": True})
        records[5].update(type="recalled", msg="secret original")
        records[6].update(encrypted=True, msg="secret original")
        sync = dict(records[5], _sync_recall=True)
        ui.call_api.return_value = (records[27:] + [sync], 51)
        tail = self.panel_call("messages", key)
        self.assertEqual([item["text"] for item in tail["items"]], [str(i) for i in range(27, 51)])
        self.assertEqual((tail["before"], tail["hasMore"], tail["offline"]), (27, True, False))
        self.assertEqual(tail["items"][0]["avatar"], room["avatar"])
        self.assertNotEqual(tail["items"][-1]["avatar"], room["avatar"])
        self.assertRegex(tail["items"][-1]["avatar"], "^[0-9a-f]{32}$")
        self.assertNotIn("media/", str(tail))
        self.assertNotIn("secret", str(tail))
        ui.call_api.assert_awaited_once_with(ui.api.get_messages, ui.phone, "local-peer", "friend", None, 24, True)
        ui.call_api.return_value = (records[3:27] + [dict(records[-1], type="recalled", _sync_recall=True)], 27)
        middle = self.panel_call("messages", key, before=27)
        ui.call_api.assert_awaited_with(ui.api.get_messages, ui.phone, "local-peer", "friend", 3, 24, False)
        self.assertEqual(middle["before"], 3)
        self.assertIn(tail["items"][-1]["id"], middle["recalled"])
        self.assertEqual([item["text"] for item in middle["items"]][:3], ["[视频]", "[语音]", "7"])
        self.assertNotIn("secret", str(middle))
        self.assertNotIn("URL", str(middle))
        ui.call_api.return_value = (records[:3] + [sync], 3)
        oldest = self.panel_call("messages", key, before=3)
        ui.call_api.assert_awaited_with(ui.api.get_messages, ui.phone, "local-peer", "friend", 0, 3, False)
        self.assertEqual((oldest["before"], oldest["hasMore"]), (0, False))
        self.assertEqual([item["text"] for item in oldest["items"]], ["0", "1", "2"])
        self.assertEqual(ui.call_api.await_count, 3)
        ui.api.mark_read.assert_not_called()
        ui.api.send_message.assert_not_called()
        ui._confirm_outgoing.assert_not_called()
        ui.store.read_cache.assert_not_called()
        ui.call_api.return_value = (records, 51)  # Legacy server ignores "tail".
        again = self.panel_call("messages", key)
        self.assertEqual(again["items"], tail["items"][:-1])
        self.assertEqual(again["before"], 27)

    def test_panel_offline_full_history_and_authorization_fail_closed(self):
        panel = self.panel_fixture()
        ui = self.ui
        ui.groups.append(dict(id="local-group", name="普通群", avatar="/api/media/group.webp",
                              member_details=[dict(phone="local-peer", avatar="/api/media/member.jpg")]))
        group = self.panel_call("chats")["items"][1]
        rows = [dict(id=str(i), sender="local-peer", type="text", msg=str(i)) for i in range(30)]
        ui.store.read_cache.return_value = {"next_index": 58, "messages": rows}
        ui.call_api.side_effect = TimeoutError()
        page = self.panel_call("messages", group["id"])
        ui.call_api.assert_awaited_once_with(ui.api.get_messages, ui.phone, "local-group", "group", None, 24, True)
        self.assertEqual((page["before"], page["offline"], page["hasMore"]), (34, True, True))
        self.assertNotEqual(page["items"][0]["avatar"], group["avatar"])
        self.assertRegex(page["items"][0]["avatar"], "^[0-9a-f]{32}$")
        older = self.panel_call("messages", group["id"], before=34)
        self.assertFalse(older["hasMore"])
        self.assertEqual([r["text"] for r in older["items"]], [str(i) for i in range(6)])
        ui.store.read_cache.reset_mock()
        ui.call_api.side_effect = RuntimeError("rejected")
        rejected = self.panel_call("messages", group["id"])
        self.assertFalse(rejected["items"])
        self.assertTrue(rejected["error"])
        ui.store.read_cache.assert_not_called()
        async def lock(*args):
            ui.groups[-1]["private"] = True
            return rows, 30
        ui.call_api.side_effect = lock
        self.assertFalse(self.panel_call("messages", group["id"])["items"])
        async def switch(*args):
            ui.session = {}
            return rows, 30
        ui.groups[-1].pop("private")
        ui.call_api.side_effect = switch
        self.assertIsNone(self.panel_call("messages", group["id"]))
        panel.sync()
        self.assertFalse(panel.opened)

    def test_panel_send_explicit_confirmed_and_no_replay(self):
        panel = self.panel_fixture()
        key = self.panel_call("chats")["items"][0]["id"]
        self.assertTrue(self.panel_call("send", key, "未点开")["error"])
        self.panel_call("messages", key)
        self.ui.call_api.assert_awaited_once_with(self.ui.api.get_messages, self.ui.phone,
                                                   "local-peer", "friend", None, 24, True)
        self.ui.call_api.reset_mock()
        self.assertIsNone(self.panel_call("send", key, "", timestamp=0))
        self.assertIsNone(self.panel_call("send", key, "1"*2001))
        self.ui.call_api.assert_not_awaited()
        self.ui.call_api.return_value = {"message": {"id": "test", "type": "text",
                "msg": "模拟", "sender": self.ui.phone, "time": "18:21:55"}}
        answer = self.panel_call("send", key, "模拟")
        self.assertEqual(answer["items"][0]["text"], "模拟")
        self.assertTrue(answer["items"][0]["mine"])
        self.assertIsNone(self.panel_call("send", key, "模拟", id=answer["id"]))
        self.ui.call_api.assert_awaited_once_with(self.ui.api.send_message, self.ui.phone,
                    "local-peer", "friend", "模拟", "text", "", None, [], answer["id"])
        self.ui._confirm_outgoing.assert_called_once()
        self.ui.call_api.side_effect = TimeoutError("sensitive")
        answer = self.panel_call("send", key, "模拟")
        self.assertIn("避免重复发送", answer["error"])
        self.assertNotIn("sensitive", answer["error"])
        self.assertEqual(self.ui.call_api.await_count, 2)
        panel.path("active").unlink()
        asyncio.run(panel.respond("f"*32, panel.token, "send", key, "取消"))
        self.assertEqual(self.ui.call_api.await_count, 2)

    def test_panel_account_and_feature_changes(self):
        panel = self.panel_fixture()
        self.ui.feature_enabled = lambda feature: feature not in ("ai_search", "send_messages")
        rig.activate(self.ui)
        self.assertEqual(self.state(), "disabled")
        self.assertEqual(panel.state, "ready")
        thread = self.panel_call("chats")["items"][0]["id"]
        self.panel_call("messages", thread)
        self.ui.call_api.assert_awaited_once_with(self.ui.api.get_messages, self.ui.phone,
                                                   "local-peer", "friend", None, 24, True)
        self.ui.call_api.reset_mock()
        self.assertTrue(self.panel_call("send", thread, "禁止")["error"])
        previous = panel.token
        self.ui.session = {}
        panel.sync()
        self.assertNotEqual(previous, panel.token)
        self.assertIsNone(self.panel_call("messages", thread, session=previous))
        self.assertTrue(self.panel_call("messages", thread)["error"])
        self.ui._privacy_locked = True
        panel.sync()
        self.assertEqual(panel.state, "unavailable")
        self.assertFalse(panel.token)
        self.assertFalse(panel.path("reply.json").exists())
        self.ui.call_api.assert_not_awaited()

    def ai_enqueue(self, **updates):
        service = self.ui._rig_ai
        row = dict(id=os.urandom(16).hex(), thread="c"*32, text="续问",
                   session=service.token, timestamp=time.time())
        row.update(updates)
        service.path("active").write_text(row["id"], encoding="ascii")
        service.path("request.json").write_text(json.dumps(row), encoding="utf-8")
        return row

    def ai_answer(self, **updates):
        svc = self.ui._rig_ai
        request = self.ai_enqueue(**updates)
        args = svc.take()
        self.assertIsNone(svc.take())
        asyncio.run(svc.answer(*args))
        result = json.loads(svc.path("reply.json").read_text(encoding="utf-8"))
        self.assertEqual(result["id"], request["id"])
        self.assertEqual(result["session"], request["session"])
        self.assertEqual(result.get("thread"), request.get("thread"))
        self.assertIsInstance(result["answer"], str)
        self.assertIsInstance(result["error"], str)
        return result

    def test_desktop_real_loop_background_and_explicit_send_only(self):
        svc = self.ui._rig_ai
        self.ui._background_messages.visible = False
        self.assertEqual(self.state(), "ready")
        self.assertRegex(svc.path("session").read_text(), "^[0-9a-f]{32}$")
        svc.sync()
        self.ui.call_api.assert_not_awaited()
        self.ui.call_api.return_value = {"answer": "真实调用的模拟回复"}
        self.ai_enqueue()

        async def exercise():
            loop = asyncio.create_task(svc.run())
            await asyncio.sleep(0.05)
            self.assertTrue(svc.path("reply.json").exists())
            self.ui.call_api.assert_awaited_once_with(self.ui._run_ai, "续问", [])
            self.assertFalse(svc.path("request.json").exists())
            rig.logout(self.ui)
            loop.cancel()
            await asyncio.gather(loop, return_exceptions=True)
        asyncio.run(exercise())
        self.assertEqual(self.state(), "login")
        self.assertFalse(svc.path("reply.json").exists())
        self.assertFalse(svc.path("session").exists())
        self.assertFalse(svc.history)

    def test_ai_scope_quota_and_mode(self):
        self.ui.oxygen_active = False
        self.ui.feature_enabled = lambda key: key != "oxygen_assistant"
        rig.activate(self.ui)
        self.assertEqual(self.state(), "ready")
        self.assertFalse(self.nonce.exists())
        exc = RuntimeError("sensitive detail")
        exc.code = "PLUS_LIMIT_REACHED"
        self.ui.call_api.side_effect = exc
        result = self.ai_answer()
        self.assertIn("已用完", result["error"])
        self.assertNotIn("sensitive", result["error"])
        self.assertFalse(result["answer"])
        self.ui.oxygen_active = True
        rig.activate(self.ui)
        self.assertEqual(self.state(), "disabled")
        self.assertFalse((self.root / "rig-ai-session").exists())
        self.ui.feature_enabled = lambda key: True
        self.ui._selected_ai_model_id = lambda: ""
        rig.activate(self.ui)
        self.assertEqual(self.state(), "model")
        self.ui._full_account_ban = {"mode": "full"}
        rig.activate(self.ui)
        self.assertEqual(self.state(), "policy")
        self.ui._full_account_ban = None
        self.ui._stopped = True
        rig.activate(self.ui)
        self.assertEqual(self.state(), "unavailable")

    def test_ai_reject_expiry_replay_cancel_and_account_change(self):
        svc = self.ui._rig_ai
        for row in (dict(text="  "), dict(text="a"*2049), dict(timestamp=time.time()-40),
                    dict(session="f"*32), dict(thread="not-a-thread"), dict(id="bad")):
            self.ai_enqueue(**row)
            self.assertIsNone(svc.take())
        self.ai_enqueue()
        svc.path("active").unlink()
        self.assertIsNone(svc.take())
        first = self.ai_enqueue()
        args = svc.take()
        self.ai_enqueue(id=first["id"])
        self.assertIsNone(svc.take())
        svc.path("active").unlink()
        asyncio.run(svc.answer(*args))
        self.ui.call_api.assert_not_awaited()

        async def replace_account(*args):
            self.ui.session = {}
            return {"answer": "account changed"}

        self.ui.call_api.side_effect = replace_account
        self.ai_enqueue()
        asyncio.run(svc.answer(*svc.take()))
        self.assertFalse(svc.path("reply.json").exists())
        self.assertFalse(svc.history)
        svc.sync()
        self.assertNotEqual(first["session"], svc.token)

    def test_ai_plan_is_stateless_silent_and_preserves_chat(self):
        self.ui.call_api.return_value = {"answer": "答复"}
        self.ai_answer(text="普通问题")
        service = self.ui._rig_ai
        history = list(service.history)
        self.ui._speech_config = {"voices": ["example"]}
        service.speech = NS(auto_enabled=True, finished=Mock(), reset=Mock())
        self.ui.call_api.return_value = {"answer": "torch on"}
        with patch.dict(sys.modules, jimi_assistant_speech=NS(AssistantSpeech=Mock())):
            for suffix in ("a", "b"):
                result = self.ai_answer(thread="706c616e" + suffix * 24, text="操作建议")
                self.assertEqual(result["answer"], "torch on")
                self.ui.call_api.assert_awaited_with(self.ui._run_ai, "操作建议", [])
                self.assertEqual(service.thread, "c" * 32)
                self.assertEqual(service.history, history)
                service.speech.finished.assert_not_called()
                service.speech.reset.assert_not_called()
            self.ui.call_api.return_value = {"answer": "继续答复"}
            result = self.ai_answer()
            self.ui.call_api.assert_awaited_with(self.ui._run_ai, "续问", history)
            service.speech.finished.assert_called_once_with(result["id"], "继续答复")

    def test_ai_thread_context_auto_tts_and_errors(self):
        self.ui.call_api.return_value = {"answer": "答复"}
        for i in range(6):
            self.ai_answer(text=str(i))
        history = self.ui.call_api.await_args.args[2]
        self.assertEqual(len(history), 8)
        self.assertEqual(history[0]["content"], "1")
        self.ai_answer(thread="b"*32)
        self.assertEqual(self.ui.call_api.await_args.args[2], [])
        self.ai_answer(thread=None)
        self.assertFalse(self.ui._rig_ai.history)
        self.ui._speech_config = {"voices": ["example"]}
        speech = NS(auto_enabled=False, finished=Mock(), reset=Mock())
        with patch.dict(sys.modules, jimi_assistant_speech=NS(AssistantSpeech=Mock(return_value=speech))):
            self.ai_answer()
            speech.finished.assert_not_called()
            speech.auto_enabled = True
            result = self.ai_answer()
            speech.finished.assert_called_once_with(result["id"], "答复")
            self.ui.call_api.side_effect = TimeoutError()
            self.assertIn("超时", self.ai_answer()["error"])
            self.assertEqual(speech.finished.call_count, 1)

    def test_aar_isolated_rewrite(self):
        phone = (b"import jimi_assistant_voice_prefs as voice_prefs\n"
                 b"def main():\n    page.data = ui\nclass MobileUI:\n"
                 b"    def mount(self):\n"
                 b'        self.show_primary("home" if self.oxygen_active else "chat", animate=False)\n'
                 b"        self.show_primary(current, animate=False)\n"
                 b"        self._performance.resume()\n"
                 b"    def _clear_secondary_views(self, *, update: bool = True) -> None:\n        pass\n"
                 b"    def _after_secondary_pop(self, entry: dict[str, Any] | None) -> None:\n        pass\n"
                 b"    def _finish_logout(self) -> None:\n        pass\n")
        inner = io.BytesIO()
        with ZipFile(inner, "w") as payload:
            payload.writestr("jimitalk_phone.py", phone)
            payload.writestr("jimi_oxygen_search.py", b"# unchanged")
        aar = self.root / "serious_python_android.aar"
        with ZipFile(aar, "w") as out:
            out.writestr("assets/app.zip", inner.getvalue())
            out.writestr("classes.jar", b"fixture")
        with patch.dict(os.environ, RIG_JIMI=str(self.root)):
            with self.assertRaises(ValueError):
                rig.patch_payload(aar)
        rig.patch_payload(aar)
        first = aar.read_bytes()
        rig.patch_payload(aar)
        self.assertEqual(aar.read_bytes(), first)
        with ZipFile(aar) as outer:
            self.assertEqual(outer.read("classes.jar"), b"fixture")
            with ZipFile(io.BytesIO(outer.read("assets/app.zip"))) as inner:
                self.assertEqual(inner.read("jimi_oxygen_search.py"), b"# unchanged")
                self.assertEqual(inner.read("jimitalk_phone.py").count(b"rig_assistant.activate"), 3)
                compile(inner.read("rig_assistant.py"), "rig_assistant.py", "exec")


if __name__ == "__main__":
    unittest.main()
