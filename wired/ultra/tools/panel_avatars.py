# Embedded in rig_assistant.py. Only the Android side decodes the bounded image.
import asyncio
import hashlib
import http.client as _avatar_http
from pathlib import Path
import re
import threading as _avatar_threads
import time
from urllib.parse import urlsplit as _avatar_split

try:
    from jimi_server_connection import (DIRECT_SERVER_URL as _avatar_direct,
                                        LEGACY_SERVER_URL as _avatar_legacy)
except ImportError:
    _AVATAR_ROUTES = ()
else:
    _AVATAR_ROUTES = (_avatar_direct, _avatar_legacy)

_AVATAR_SIZE = 5 * 1024 * 1024
_AVATAR_BUDGET = 16 * 1024 * 1024
_AVATAR_SLOTS = _avatar_threads.BoundedSemaphore(2)
_AVATAR_KEY = re.compile(r"[0-9a-f]{32}")
_AVATAR_FILE = re.compile(r"[0-9a-f]{32}\.(?:img|want|tmp)")
_AVATAR_PATH = re.compile(r"/api/media/[A-Za-z0-9_-]{1,128}\.(?:png|jpe?g|webp|gif)", re.I)
_AVATAR_STAMP = re.compile(r"-([0-9a-f]{16})\.[a-z]+$", re.I)


def _avatar_url(ui, ref):
    """Resolve exactly the ordinary client's media route. Never forward it to Dart."""
    if not isinstance(ref, str) or not ref or len(ref) > 512 or ref != ref.strip():
        return ""
    if any(c in ref for c in ("\r", "\n", "\t", "\\", "?", "#", "\0")) or ref.startswith("//"):
        return ""
    try:
        url = ui.api.absolute_media_url(ref)
        origin, parts = _avatar_split(ui.api.base_url), _avatar_split(url)
        if (parts.scheme not in ("https", "http") or not parts.hostname or parts.username is not None
                or (parts.scheme, parts.hostname, parts.port) != (origin.scheme, origin.hostname, origin.port)
                or parts.query or parts.fragment or not _AVATAR_PATH.fullmatch(parts.path)):
            return ""
        return url
    except (AttributeError, TypeError, ValueError):
        return ""


def _avatar_sources(ui, offered):
    """The first URL is the only network destination. Aliases are local cache keys."""
    current = _avatar_url(ui, offered)
    if not current:
        return ()
    path = _avatar_split(current).path
    if _AVATAR_STAMP.search(path) and ui.api.base_url in _AVATAR_ROUTES:
        keys = tuple(base + path for base in _AVATAR_ROUTES)
        if current in keys and offered in keys:
            return (current,) + tuple(key for key in keys if key != current)
    return (current,) if current == offered else ()


def _avatar_image(data, url):
    if not 12 <= len(data) <= _AVATAR_SIZE:
        return False
    if not (data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a"))
            or data.startswith(b"RIFF") and data[8:12] == b"WEBP"):
        return False
    # JIMI's current media names include a truncated content hash. Older names don't.
    stamp = _AVATAR_STAMP.search(url)
    return not stamp or hashlib.sha256(data).hexdigest().startswith(stamp[1].lower())


def _avatar_fetch(url, cancelled, deadline):
    parts = _avatar_split(url)
    connection = (_avatar_http.HTTPSConnection if parts.scheme == "https"
                  else _avatar_http.HTTPConnection)(parts.hostname, parts.port, timeout=2.5)
    try:
        # Media is already a public GET. No authentication, cookies, redirects or proxy.
        connection.request("GET", parts.path, headers={"Accept": "image/*"})
        response = connection.getresponse()
        if response.status != 200 or not response.getheader("Content-Type", "").lower().startswith("image/"):
            return b""
        declared = response.getheader("Content-Length")
        if declared is not None and not 12 <= int(declared) <= _AVATAR_SIZE:
            return b""
        data = bytearray()
        while not cancelled.is_set() and time.monotonic() < deadline and len(data) <= _AVATAR_SIZE:
            part = response.read1(min(65536, _AVATAR_SIZE + 1 - len(data)))
            if not part:
                return data if declared is None or int(declared) == len(data) else b""
            data.extend(part)
        return b""
    finally:
        connection.close()


def _avatar_stage(caches, url, tmp, cancelled, deadline):
    """Worker threads may only stage bytes. Publication always rechecks the account."""
    if not _AVATAR_SLOTS.acquire(blocking=False):
        return False
    try:
        if cancelled.is_set() or time.monotonic() >= deadline:
            return False
        for cache in caches:
            try:
                if cache.is_symlink() or not cache.is_file() or cache.stat().st_size > _AVATAR_SIZE:
                    continue
                with cache.open("rb") as stream:
                    data = stream.read(_AVATAR_SIZE + 1)
                if _avatar_image(data, url):
                    break
            except OSError:
                pass
        else:
            if cancelled.is_set() or time.monotonic() >= deadline:
                return False
            data = _avatar_fetch(url, cancelled, deadline)
            if not _avatar_image(data, url):
                return False
        if cancelled.is_set() or time.monotonic() >= deadline:
            return False
        with tmp.open("xb") as stream:
            stream.write(data)
        if cancelled.is_set():
            tmp.unlink(missing_ok=True)
            return False
        return True
    finally:
        _AVATAR_SLOTS.release()


class _PanelAvatars:
    """Session-scoped, on-demand transfer of ordinary contact images only."""
    def __init__(self, panels):
        self.panels = panels
        self.base = Path(panels.root) / "rig-panel-avatars"
        self.urls, self.jobs, self.failed = {}, {}, {}
        self.cancelled = _avatar_threads.Event()
        self.next_prune = 0.0

    def _current(self, token):
        panel = self.panels
        try:
            return (isinstance(token, str) and bool(_AVATAR_KEY.fullmatch(token))
                    and panel.token == token and panel.scope
                    and panel.scope[0][0] == panel.ui._cache_scope()
                    and panel.scope[0][1] == id(panel.ui.session)
                    and panel.ui.phone and not panel.ui._stopped
                    and not getattr(panel.ui, "_app_locked", False)
                    and not getattr(panel.ui, "_privacy_locked", False))
        except (IndexError, TypeError, AttributeError):
            return False

    def offer(self, avatar_ref):
        if not avatar_ref or not self._current(self.panels.token):
            return ""
        url = _avatar_url(self.panels.ui, avatar_ref)
        if not url:
            return ""
        key = self.panels.opaque("avatar:" + url)
        self.urls.pop(key, None)
        if len(self.urls) >= 256:
            oldest = next(candidate for candidate in self.urls if candidate not in self.jobs)
            self.urls.pop(oldest)
            self.failed.pop(oldest, None)
        self.urls[key] = url
        return key

    def reset(self):
        # Restart, sign-out and feature/scope changes revoke every old file.
        self.cancelled.set()
        for job in self.jobs.values():
            job.cancel()
        self.jobs.clear()
        self.urls.clear()
        self.failed.clear()
        self.cancelled = _avatar_threads.Event()
        self.next_prune = 0.0
        if self.base.is_symlink() or not self.base.is_dir():
            return
        try:
            for folder in self.base.iterdir():
                if not _AVATAR_KEY.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
                    continue
                for path in folder.iterdir():
                    if _AVATAR_FILE.fullmatch(path.name) and not path.is_dir():
                        path.unlink(missing_ok=True)
                try:
                    folder.rmdir()
                except OSError:
                    pass
        except OSError:
            pass

    @staticmethod
    def _prune(folder, incoming=0):
        now = time.time()
        existing = []
        for path in folder.glob("*.img"):
            if _AVATAR_FILE.fullmatch(path.name) and not path.is_symlink() and path.is_file():
                try:
                    stat = path.stat()
                except FileNotFoundError:
                    continue
                existing.append((stat.st_mtime, stat.st_size, path))
        for stamp, size, path in sorted(existing, reverse=True):
            if now - stamp > 90 or incoming + size > _AVATAR_BUDGET:
                path.unlink(missing_ok=True)
            else:
                incoming += size

    def tick(self):
        token = self.panels.token
        if not self.urls or not self._current(token) or len(self.jobs) >= 2:
            return
        folder = self.base / token
        try:
            if self.base.is_symlink() or folder.is_symlink() or not folder.is_dir():
                return
            if time.monotonic() >= self.next_prune:
                self.next_prune = time.monotonic() + 10
                self._prune(folder)
            for want in folder.glob("*.want"):
                key = want.stem
                if key in self.jobs or not _AVATAR_KEY.fullmatch(key):
                    continue
                if want.is_symlink() or not want.is_file():
                    continue
                stat = want.stat()
                age = time.time() - stat.st_mtime
                if (stat.st_size or key not in self.urls or not -2 <= age < 12
                        or self.failed.get(key, 0) > time.monotonic()):
                    want.unlink(missing_ok=True)
                    continue
                deadline = time.monotonic() + min(8, 12 - age)
                self.urls[key] = self.urls.pop(key)
                self.jobs[key] = asyncio.get_running_loop().create_task(
                    self._load(token, key, want, deadline, self.cancelled))
                if len(self.jobs) >= 2:
                    break
        except (OSError, RuntimeError):
            pass

    async def _load(self, token, key, want, deadline, cancelled):
        tmp = want.with_suffix(".tmp")
        img = want.with_suffix(".img")
        success = False
        try:
            if not self._current(token) or cancelled.is_set() or not want.is_file():
                return
            sources = _avatar_sources(self.panels.ui, self.urls[key])
            if not sources:
                return
            caches = tuple(self.panels.ui.store.media_path(self.panels.scope[0][0], url)
                           for url in sources)
            staged = await asyncio.to_thread(_avatar_stage, caches, sources[0], tmp, cancelled, deadline)
            if (not staged or cancelled.is_set() or not self._current(token)
                    or time.monotonic() >= deadline or not want.is_file() or want.is_symlink()):
                return
            self._prune(tmp.parent, tmp.stat().st_size)
            tmp.replace(img)
            success = True
        except Exception:
            # A broken or missing avatar must not stop panel requests or expose a URL.
            pass
        finally:
            if self.jobs.get(key) is asyncio.current_task():
                self.jobs.pop(key, None)
                if not success:
                    self.failed[key] = time.monotonic() + 60
                try:
                    tmp.unlink(missing_ok=True)
                    want.unlink(missing_ok=True)
                except OSError:
                    pass
                if not cancelled.is_set():
                    asyncio.get_running_loop().call_soon(self.tick)
