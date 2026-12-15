"""Private media, session isolation and inbox wakeup tests, with no network."""
import asyncio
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

if __package__:
    from . import assistant_overlay as rig
else:
    import assistant_overlay as rig


class Feed:
    def __init__(self, ui):
        self.ui = ui

    def media(self, row):
        return self.ui.api.base_url.rstrip("/") + row.get("media_url", "")

    async def api(self, route, *, query):
        if not self.current():
            raise AssertionError("Invalid request")
        return await self.ui.feed(route, query)


def video(number, **fields):
    return dict({"id": str(number), "kind": "video", "title": f"视频 {number}",
                 "author_name": "作者", "created_at": "2026-12-15 11:12:13",
                 "media_url": f"/api/oxygen/media/{number}"}, **fields)


class Media(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        feed = NS(Feed=Feed, _LIMIT=12, _ID=re.compile(r"[1-9][0-9]{0,18}"))
        modules = patch.dict(sys.modules, jimi_oxygen_feed=feed)
        modules.start()
        self.addCleanup(modules.stop)
        self.flags = {"oxygen", "oxygen_feed", "oxygen_anime", "oxygen_share"}
        self.ui = NS(phone="owner", _startup_access_ready=True, _full_account_ban=False,
                     _policy_pending=lambda: False, _stopped=False, oxygen_active=False,
                     feature_enabled=self.flags.__contains__, session={"oxygen_token": "secret"},
                     _cache_scope=lambda: "a" * 64, api=NS(base_url="https://fixture.invalid"),
                     feed=AsyncMock(return_value={"items": [video(1)]}))
        self.panel = rig._LocalPanels(self.ui, Path(temp.name))
        self.panel.sync()

    async def request(self, action, **extra):
        panel = self.panel
        row = dict(action=action, id=os.urandom(16).hex(), session=panel.token, timestamp=time.time())
        row.update(extra)
        reply = panel.path("reply.json")
        reply.unlink(missing_ok=True)
        panel.path("active").write_text(row["id"], encoding="ascii")
        panel.path("request.json").write_text(json.dumps(row), encoding="utf-8")
        if args := panel.take():
            await panel.respond(*args)
        if reply.exists():
            data = json.loads(reply.read_text(encoding="utf-8"))
            self.assertEqual((data["id"], data["session"]), (row["id"], panel.token))
            return data

    async def test_anime_checks_all_flags_without_switching_modes(self):
        status = json.loads(self.panel.path("status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["pid"], os.getpid())
        self.assertEqual(status["state"], "ready")
        result = await self.request("anime")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["shareScope"], "a" * 64)
        self.assertFalse(self.ui.oxygen_active)
        self.flags.add("favorites")
        for name in ("oxygen_share", "oxygen_anime", "oxygen_feed", "oxygen"):
            old = self.panel.token
            self.flags.remove(name)
            self.panel.sync()
            self.assertNotEqual(old, self.panel.token)
            self.assertIsNone(await self.request("anime", session=old))
            reply = await self.request("anime")
            self.assertNotIn("shareScope", reply)
            self.assertEqual(reply["error"], "" if name == "oxygen_share" else "denied")
            self.flags.add(name)
            self.panel.sync()
        self.ui._cache_scope = lambda: "invalid"
        self.panel.sync()
        self.assertNotIn("shareScope", await self.request("anime"))
        self.ui.feed.assert_not_awaited()

    async def test_pages_expose_only_safe_cards_and_a_local_cursor(self):
        self.ui.feed.side_effect = [
            {"items": [video(1), video(1), video(2, private=True), video(3, kind="image"),
                       video(4, nsfw=True), video(5, media_url="/api/oxygen/media/1"),
                       video(7, media_url="https://other.invalid/8"), video(8, hidden=True),
                       video("0"), video(10, media_url="/api/oxygen/media/10?secret=1")],
             "next_cursor": "server-only"},
            {"items": [video(1), video(11, title="https://example.invalid", text="简介")]},
        ]
        first = await self.request("videos")
        self.ui.feed.assert_awaited_once_with("feed", dict(phone="owner", ranked=1, limit=12, anime_mode="local"))
        self.assertEqual(len(first["items"]), 1)
        item = first["items"][0]
        self.assertEqual((item["title"], item["text"], item["time"]), ("视频 1", "作者", "2026-12-15 11:12"))
        self.assertRegex(item["id"], "^[0-9a-f]{32}$")
        self.assertTrue(first["hasMore"])
        self.assertTrue(0 < first["before"] <= 2147483647)
        for forbidden in ("server-only", "fixture.invalid", "/api/", "owner", "secret"):
            self.assertNotIn(forbidden, str(first))
        wrong = first["before"] % 2147483647 + 1
        self.assertEqual((await self.request("videos", before=wrong))["error"], "denied")
        second = await self.request("videos", before=first["before"])
        self.assertEqual(self.ui.feed.await_args.args[1]["cursor"], "server-only")
        self.assertEqual([row["title"] for row in second["items"]], ["简介"])
        self.assertNotIn("://", str(second))
        self.assertEqual((second["hasMore"], second["before"]), (False, 0))
        self.assertEqual((await self.request("videos", before=first["before"]))["error"], "denied")
        play = await self.request("playVideo", thread=item["id"])
        self.assertEqual(play["items"], [])
        self.assertEqual(play["mediaUrl"], "https://fixture.invalid/api/oxygen/media/1")
        self.assertEqual(play["mediaTitle"], "视频 1")
        self.assertEqual(self.ui.feed.await_count, 2)

    async def test_playback_is_bound_to_grant_origin_and_session(self):
        item = (await self.request("videos", before=0))["items"][0]
        for origin in ("http://fixture.invalid", "https://user@fixture.invalid", "https://other.invalid"):
            self.ui.api.base_url = origin
            reply = await self.request("playVideo", thread=item["id"])
            self.assertEqual(reply["error"], "denied")
            self.assertNotIn("mediaUrl", reply)
        self.ui.api.base_url = "https://fixture.invalid"
        self.ui.feed.return_value = {"items": [video(2)]}
        new = (await self.request("videos"))["items"][0]
        self.assertEqual((await self.request("playVideo", thread=item["id"]))["error"], "denied")
        self.ui.session = {}
        self.panel.sync()
        self.assertFalse(self.panel.videos)
        self.assertEqual((await self.request("playVideo", thread=new["id"]))["error"], "denied")
        self.ui._privacy_locked = True
        self.panel.sync()
        self.assertEqual(self.panel.state, "unavailable")
        self.assertFalse(self.panel.path("reply.json").exists())

    async def test_new_tab_replaces_an_abandoned_video_fetch(self):
        panel = self.panel
        ready = asyncio.Event()

        async def slow(*args):
            ready.set()
            await asyncio.Event().wait()

        self.ui.feed.side_effect = slow

        def send(action):
            key = os.urandom(16).hex()
            request = dict(action=action, id=key, session=panel.token, timestamp=time.time())
            panel.path("active").write_text(key, encoding="ascii")
            panel.path("request.json").write_text(json.dumps(request), encoding="utf-8")
            panel.tick()
            return key

        send("videos")
        first = panel.job
        await asyncio.wait_for(ready.wait(), 1)
        other = send("anime")
        await asyncio.wait_for(panel.job, 1)
        self.assertTrue(first.cancelled())
        reply = json.loads(panel.path("reply.json").read_text(encoding="utf-8"))
        self.assertEqual(reply["id"], other)
        self.assertEqual(reply["shareScope"], "a" * 64)

    async def test_inflight_switch_and_invalid_requests_do_not_publish(self):
        async def switched(*args):
            self.flags.remove("oxygen_feed")
            return {"items": [video(7)]}

        self.ui.feed.side_effect = switched
        for action, kwargs in [("playVideo", {}), ("playVideo", dict(thread="bad")),
                               ("anime", dict(thread="f" * 32)), ("videos", dict(before=True)),
                               ("videos", dict(text="url")), ("videos", dict(before=-1))]:
            self.assertIsNone(await self.request(action, **kwargs))
        self.ui.feed.assert_not_awaited()
        self.assertIsNone(await self.request("videos"))
        self.assertFalse(self.panel.videos)
        self.flags.add("oxygen_feed")
        self.ui.api.base_url = "http://fixture.invalid"
        self.assertTrue((await self.request("videos"))["error"])
        self.assertEqual(self.ui.feed.await_count, 1)


class Wake(unittest.IsolatedAsyncioTestCase):
    async def test_only_complete_requests_and_current_avatar_markers_wake(self):
        loop = Mock()
        lib = Mock()
        lib.inotify_init1.return_value = 18
        lib.inotify_add_watch.side_effect = [1, 2, 3, 4]
        with (patch.object(rig.os, "O_NONBLOCK", 1, create=True),
              patch.object(rig.os, "O_CLOEXEC", 2, create=True),
              patch("ctypes.CDLL", return_value=lib), patch.object(rig.asyncio, "get_running_loop", return_value=loop)):
            wake = rig._InboxWake(Path("private"))
        loop.add_reader.assert_called_once_with(18, wake._read)

        def notify(wd, name, mask=0x80):
            value = name.encode() + b"\0"
            raw = wake._EVENT.pack(wd, mask, 0, len(value)) + value
            with patch.object(rig.os, "read", return_value=raw):
                wake._read()

        notify(1, "rig-panel-request.json.tmp")
        notify(1, "rig-panel-request.json", 0x100)
        notify(1, "rig-panel-reply.json")
        self.assertFalse(wake.event.is_set())
        notify(1, "rig-panel-request.json")
        self.assertTrue(wake.event.is_set())
        await wake.wait(1, "a" * 32)
        self.assertFalse(wake.event.is_set())
        notify(1, "rig-ai-request.json", 8)
        self.assertTrue(wake.event.is_set())
        await wake.wait(1, "a" * 32)
        notify(3, "0" * 32 + ".img")
        self.assertFalse(wake.event.is_set())
        notify(3, "f" * 32 + ".want", 0x100)
        self.assertTrue(wake.event.is_set())
        await wake.wait(1, "b" * 32)
        lib.inotify_rm_watch.assert_called_once_with(18, 3)
        notify(3, "f" * 32 + ".want")
        self.assertFalse(wake.event.is_set())
        with patch.object(rig.os, "close") as close:
            wake.close()
            wake.close()
            close.assert_called_once_with(18)
        loop.remove_reader.assert_called_once_with(18)

    async def test_unavailable_watcher_keeps_original_sleep(self):
        with (patch.object(rig.os, "O_NONBLOCK", 1, create=True),
              patch.object(rig.os, "O_CLOEXEC", 2, create=True),
              patch("ctypes.CDLL", side_effect=OSError)):
            wake = rig._InboxWake(Path("private"))
        with patch.object(rig.asyncio, "sleep", new=AsyncMock()) as sleep:
            await wake.wait(6, "")
            sleep.assert_awaited_once_with(6)


if __name__ == "__main__":
    unittest.main()
