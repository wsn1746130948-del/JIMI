"""Use temporary directories and in-memory HTTP responses only."""
import asyncio
import hashlib
import io
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

if __package__:
    from . import panel_avatars as avatars
else:
    import panel_avatars as avatars


PNG = b"\x89PNG\r\n\x1a\n" + b"test-data" * 16
HOST = "https://avatars.invalid"
REF = "/api/media/avatar-demo-" + hashlib.sha256(PNG).hexdigest()[:16] + ".png"


class Avatars(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.account = "test-scope"
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.ui = NS(
            phone="fixture", session={}, _stopped=False,
            _cache_scope=lambda: self.account,
            api=NS(base_url=HOST, absolute_media_url=lambda s: HOST + s if s.startswith("/") else s),
            store=NS(media_path=lambda scope, url:
                     self.cache / (scope + "-" + hashlib.sha256(url.encode()).hexdigest())),
        )
        self.panel = NS(ui=self.ui, root=self.root, token="a" * 32,
                        scope=((self.account, id(self.ui.session)), (), False),
                        opaque=lambda value: hashlib.blake2s(value.encode(), digest_size=16,
                            key=self.panel.token.encode()).hexdigest())
        self.helper = avatars._PanelAvatars(self.panel)
        self.addCleanup(self.helper.reset)
        self.folder = self.helper.base / self.panel.token
        self.folder.mkdir(parents=True)
        self.fetch = self.enterContext(patch.object(avatars, "_avatar_fetch", return_value=b""))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("Network prohibited")))

    def want(self, key):
        path = self.folder / (key + ".want")
        path.touch()
        return path

    async def drain(self):
        self.helper.tick()
        for _ in range(40):
            if self.helper.jobs:
                await asyncio.gather(*tuple(self.helper.jobs.values()), return_exceptions=True)
            await asyncio.sleep(0)
            if not self.helper.jobs:
                return
        self.fail("worker did not terminate")

    async def test_cache_hit_only_after_valid_request(self):
        self.ui.store.media_path(self.account, HOST + REF).write_bytes(PNG)
        key = self.helper.offer(REF)
        self.assertRegex(key, "^[a-f0-9]{32}$")
        self.assertEqual(key, self.helper.offer(HOST + REF))
        await self.drain()
        self.assertEqual(list(self.folder.iterdir()), [])
        marker = self.want(key)
        await self.drain()
        self.assertFalse(marker.exists())
        self.assertEqual((self.folder / (key + ".img")).read_bytes(), PNG)
        self.assertEqual([f.name for f in self.folder.iterdir()], [key + ".img"])
        self.fetch.assert_not_called()

    async def test_cache_miss_success_then_expiry(self):
        self.fetch.return_value = PNG
        key = self.helper.offer(REF)
        self.want(key)
        await self.drain()
        image = self.folder / (key + ".img")
        self.assertEqual(image.read_bytes(), PNG)
        self.fetch.assert_called_once()
        stamp = time.time() - 110
        os.utime(image, (stamp, stamp))
        self.helper.next_prune = 0
        self.helper.tick()
        self.assertFalse(image.exists())

    async def test_lru_skips_running_and_recent_offers(self):
        keys = [self.helper.offer(f"/api/media/p{i}.png") for i in range(256)]
        self.helper.failed[keys[2]] = time.monotonic() + 60
        self.helper.jobs[keys[0]] = asyncio.create_task(asyncio.sleep(0))
        self.assertEqual(self.helper.offer("/api/media/p1.png"), keys[1])
        new = self.helper.offer(REF)
        self.assertTrue(new)
        self.assertEqual(len(self.helper.urls), 256)
        self.assertIn(keys[0], self.helper.urls)
        self.assertIn(keys[1], self.helper.urls)
        self.assertNotIn(keys[2], self.helper.urls)
        self.assertNotIn(keys[2], self.helper.failed)
        await self.helper.jobs.pop(keys[0])
        self.ui.store.media_path(self.account, HOST + REF).write_bytes(PNG)
        self.want(new)
        await self.drain()
        self.assertEqual((self.folder / (new + ".img")).read_bytes(), PNG)
        self.fetch.assert_not_called()

    async def test_digest_cache_survives_trusted_route_switch(self):
        other = "http://legacy.invalid:4000"
        self.enterContext(patch.object(avatars, "_AVATAR_ROUTES", (HOST, other)))
        key = self.helper.offer(REF)
        self.ui.store.media_path(self.account, HOST + REF).write_bytes(PNG)
        self.ui.store.media_path(self.account, other + REF).write_bytes(PNG + b"corrupt")
        self.ui.api.base_url = other
        self.ui.api.absolute_media_url = lambda ref: other + ref.removeprefix(HOST)
        self.want(key)
        await self.drain()
        self.assertEqual((self.folder / (key + ".img")).read_bytes(), PNG)
        self.fetch.assert_not_called()

    async def test_alias_requires_digest_same_account_and_trusted_origin(self):
        other = "http://legacy.invalid:4000"
        self.enterContext(patch.object(avatars, "_AVATAR_ROUTES", (HOST, other)))
        path = self.ui.store.media_path
        unsigned = "/api/media/old.png"
        path(self.account, other + unsigned).write_bytes(PNG)
        path("somebody-else", other + REF).write_bytes(PNG)
        path(self.account, other + REF).write_bytes(PNG + b"forged")
        path(self.account, "https://third.invalid" + REF).write_bytes(PNG)
        for ref in (unsigned, REF):
            self.want(self.helper.offer(ref))
            await self.drain()
            self.assertEqual(list(self.folder.iterdir()), [])
            self.assertEqual(self.fetch.call_args.args[0], HOST + ref)
        self.assertEqual(self.fetch.call_count, 2)
        self.ui.api.base_url = "https://third.invalid"
        self.ui.api.absolute_media_url = lambda ref: self.ui.api.base_url + REF
        self.assertEqual(avatars._avatar_sources(self.ui, HOST + REF), ())

    async def test_untrusted_references_stale_markers_and_failures(self):
        for bad in (None, 123, "", "/api/media/../notes.png", "/api/media/a%2fphoto.png",
                    "https://other.invalid/api/media/avatar.png", "//avatars.invalid/api/media/a.jpg",
                    "https://me@avatars.invalid/api/media/a.jpg", "/api/media/a.jpg?key=1",
                    "http://avatars.invalid/api/media/a.jpg", "/api/private/secret.png", "file:///foo.jpg"):
            self.assertEqual(self.helper.offer(bad), "")
        key = self.helper.offer(REF)
        extra = self.want("1" * 32)
        marker = self.want(key)
        marker.write_bytes(b"x")
        await self.drain()
        self.assertFalse(extra.exists())
        self.assertFalse(marker.exists())
        marker = self.want(key)
        os.utime(marker, (1, 1))
        await self.drain()
        self.fetch.assert_not_called()
        self.fetch.return_value = b"untrusted response"
        self.want(key)
        await self.drain()
        self.want(key)
        await self.drain()
        self.fetch.assert_called_once()
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_session_change_during_io_does_not_publish(self):
        key = self.helper.offer(REF)
        started, release = threading.Event(), threading.Event()

        def fetch(*args):
            started.set()
            release.wait(3)
            return PNG

        self.fetch.side_effect = fetch
        self.want(key)
        self.helper.tick()
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 1))
            self.ui.session = {}
            self.assertEqual(self.helper.offer(REF), "")
        finally:
            release.set()
        await self.drain()
        self.assertFalse((self.folder / (key + ".img")).exists())
        self.helper.reset()
        self.assertFalse(self.folder.exists())
        self.panel.token = "b" * 32
        self.panel.scope = ((self.account, id(self.ui.session)), (), False)
        self.assertNotEqual(self.helper.offer(REF), key)

    async def test_at_most_two_workers_and_no_duplicate_requests(self):
        lock = threading.Lock()
        concurrent = peak = 0

        def fetch(*args):
            nonlocal concurrent, peak
            with lock:
                concurrent += 1
                peak = max(peak, concurrent)
            time.sleep(.015)
            with lock:
                concurrent -= 1
            return PNG

        self.fetch.side_effect = fetch
        for i in range(6):
            self.want(self.helper.offer(f"/api/media/p{i}.png"))
        self.helper.tick()
        self.helper.tick()
        await self.drain()
        self.assertLessEqual(peak, 2)
        self.assertEqual(self.fetch.call_count, 6)
        self.assertEqual(len(list(self.folder.glob("*.img"))), 6)

    async def test_bound_corruption_and_private_storage_budget(self):
        for content in (b"", PNG + b"wrong digest", PNG + b"0" * avatars._AVATAR_SIZE):
            self.assertFalse(avatars._avatar_image(content, HOST + REF))
        with patch.object(avatars, "_AVATAR_BUDGET", 200):
            for i in range(3):
                (self.folder / (str(i) * 32 + ".img")).write_bytes(PNG)
            self.helper._prune(self.folder)
            self.assertEqual(len(list(self.folder.glob("*.img"))), 1)
        sibling = self.folder / "keep"
        sibling.touch()
        self.helper.reset()
        self.assertTrue(sibling.exists())


class Fetch(unittest.TestCase):
    def test_read_limits_and_redirect_refusal(self):
        cases = [(302, "image/png", len(PNG), b""),
                 (200, "text/html", len(PNG), b""),
                 (200, "image/png", avatars._AVATAR_SIZE + 1, b""),
                 (200, "image/png", len(PNG), PNG)]
        for status, mime, size, expected in cases:
            with patch.object(avatars._avatar_http, "HTTPSConnection") as fake:
                connection = fake.return_value
                headers = {"Content-Type": mime, "Content-Length": str(size)}
                connection.getresponse.return_value = NS(status=status, getheader=headers.get,
                                                        read1=io.BytesIO(PNG).read1)
                data = avatars._avatar_fetch(HOST + REF, threading.Event(), time.monotonic() + 1)
                self.assertEqual(data, expected)
                connection.request.assert_called_once_with("GET", REF, headers={"Accept": "image/*"})
                connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
