# 应用私有存储的保守清理器；只枚举已知可再生成文件，不删除聊天库、设置、历史、收藏和账号数据。
# 扫描先建立引用快照，删除前再核对路径、文件指纹和元数据；异常时宁可保留文件。
# CACHE_GUARD 与短期租约连接写入者和清理者，避免刚选中但尚未落入引用数据的文件被删。

"""Conservative app-storage maintenance, independent of Flet and the network.

Only known disposable files are candidates. Chat databases, saved preferences,
history, favorites, policies, installed code and user exports are never deleted.
Reference errors fail closed; paths are revalidated immediately before unlink.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import threading
import time
from urllib.parse import urlsplit


CACHE_GUARD = threading.RLock()
_leases: dict[str, float] = {}
_next_lease_sweep = 0.0
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_IMAGE = re.compile(r"[0-9a-f]{64}\.img\Z")
_OUTGOING = re.compile(r"[0-9a-f]{32}\.img\Z")
_ATTACHMENT = re.compile(r"[0-9a-f]{64}\.[a-z0-9]{1,10}\Z")
_OUTGOING_ATTACHMENT = re.compile(r"[0-9a-f]{32}\.[a-z0-9]{1,10}\Z")
_DOWNLOAD_PARTIAL = re.compile(r"[0-9a-f]{64}(?:-[0-9a-f]{32})?\.partial\Z")
_WALLPAPER = re.compile(r"[0-9a-f]{64}\.(?:jpg|png|webp)\Z")
_PICKER_IMAGE = re.compile(r"IMAGE_\d{8}_\d{6}_[\w-]+\.(?:jpeg|jpg|png|webp)\Z")
_SNAPSHOT = re.compile(r"jimi-update-[\w-]+\.apk\Z")
_DAY = 86400


@dataclass(frozen=True)
class CleanupProgress:
    phase: str
    fraction: float
    reclaimed_bytes: int = 0
    failed_files: int = 0


@dataclass(frozen=True)
class CleanupResult:
    reclaimed_bytes: int = 0
    deleted_files: int = 0
    failed_files: int = 0
    skipped_files: int = 0


@dataclass(frozen=True)
class _Candidate:
    path: Path
    boundary: Path
    stamp: tuple
    size: int
    referenced: bool = True
    console_log: bool = False


def protect_cache_path(path, seconds=300):
    # 登记单调时钟到期的短期租约；读取或选择文件时续租，不为每帧读取额外写盘。
    """Lease an already displayed/selected file without disk writes per frame."""
    global _next_lease_sweep
    if not path:
        return
    with CACHE_GUARD:
        now = time.monotonic()
        # Cleanup checks each candidate's exact expiry. Sweeping this dictionary
        # only reclaims memory; doing it on each avatar lookup stalls large lists.
        if len(_leases) > 4096 and now >= _next_lease_sweep:
            _next_lease_sweep = now + 60
            for key, expiry in list(_leases.items()):
                if expiry <= now:
                    _leases.pop(key, None)
        _leases[os.path.abspath(path)] = now + seconds


def _is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _safe_stat(path: Path, boundary: Path):
    # 逐级 lstat 拒绝符号链接和 Windows 重解析点；最终规范路径必须仍在允许边界内。
    """No traversal through symlinks/junctions, including the allowed root."""
    try:
        relative = path.relative_to(boundary)
        cursor = boundary
        info = cursor.lstat()
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            return None
        for part in relative.parts:
            cursor = cursor / part
            info = cursor.lstat()
            if _is_link(info):
                return None
        if path.resolve() != path or not path.is_relative_to(boundary):
            return None
        return info
    except (OSError, ValueError):
        return None


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def local_outgoing_attachment(root, scope, recorded, client_id=None):
    """Resolve a persisted attachment only inside its originating account's queue."""
    if not isinstance(recorded, (str, Path)) or not isinstance(scope, str) or not _HASH.fullmatch(scope):
        return None
    try:
        path = Path(recorded)
        if (not path.is_absolute() or ".." in path.parts or path.parts[-3:-1] != ("outgoing_media", scope)
                or not _OUTGOING_ATTACHMENT.fullmatch(path.name) or (client_id and path.stem != client_id)):
            return None
        # Older Android records can spell the same application root /data/user/0 or /data/data.
        boundary = Path(root).resolve()
        if path.parents[2].resolve() != boundary:
            return None
        candidate = boundary / "outgoing_media" / scope / path.name
        info = _safe_stat(candidate, boundary)
        return candidate if info and stat.S_ISREG(info.st_mode) else None
    except (OSError, RuntimeError, ValueError):
        return None


def _path_keys(value):
    path = Path(os.path.abspath(value))
    keys = {str(path)}
    try:
        keys.add(str(path.resolve()))
    except OSError:
        pass
    return keys


def _strings(value):
    pending = [(value, "", 0)]
    while pending:
        item, field, depth = pending.pop()
        if depth > 64:
            raise ValueError("Reference data nesting exceeds limit")
        if isinstance(item, str):
            yield item, field
        elif isinstance(item, dict):
            pending.extend((child, key, depth + 1) for key, child in item.items())
        elif isinstance(item, (list, tuple)):
            pending.extend((child, field, depth + 1) for child in item)


class StorageCleaner:
    def __init__(self, storage_root, protected_paths=(), update_client=None, *,
                 server_url="", cache_roots=None, manual=True, native_installing=False,
                 clear_downloaded_chat_media=False, downloaded_media_scope="",
                 protected_media_scopes=(), picker_busy=False):
        # 冻结这次清理的根目录、账号范围与活动文件；缓存根必须与持久化根互不包含。
        self.root = Path(storage_root).resolve()
        self.protected = set()
        for path in protected_paths:
            if path:
                self.protected.update(_path_keys(path))
        self.protected_media_scopes = {scope for scope in protected_media_scopes
                                       if isinstance(scope, str) and _HASH.fullmatch(scope)}
        self.update_client = update_client
        self.server_url = server_url.rstrip("/")
        self.manual = manual
        self.native_installing = native_installing
        self.picker_busy = bool(picker_busy)
        # Only the explicit manual option may remove URL-backed image copies.
        # Pin the initiating account so an account switch cannot broaden it.
        self.clear_downloaded_chat_media = bool(clear_downloaded_chat_media and manual)
        self.downloaded_media_scope = downloaded_media_scope
        raw_roots = tuple(cache_roots) if cache_roots is not None else (
            os.environ.get("FLET_APP_STORAGE_CACHE"), os.environ.get("FLET_APP_STORAGE_TEMP"))
        log_roots = raw_roots if cache_roots is not None else (
            os.environ.get("FLET_APP_STORAGE_CACHE"),)
        log_roots = {os.path.abspath(value) for value in log_roots if value}
        # Never traverse the OS-wide temp directory in desktop preview. Only
        # explicit Flet private cache roots, and only known plugin-owned names.
        self.cache_roots = []
        self.log_roots = set()
        for value in raw_roots:
            if not value:
                continue
            path = Path(os.path.abspath(value))
            owns_console_log = str(path) in log_roots
            if path == Path(path.anchor) or path == self.root:
                continue
            try:
                if _is_link(path.lstat()):
                    continue
                # Android's OS-owned /data/user/0 ancestor can alias /data/data.
                # Canonicalize that root once; reject links *within* it below.
                path = path.resolve()
            except OSError:
                continue
            # App cache roots supplied by Android are siblings of durable
            # storage, never parents/children of it. An alias or mistaken
            # root must not turn saved app data into plugin-owned cache.
            if path == self.root or path.is_relative_to(self.root) or self.root.is_relative_to(path):
                continue
            if _safe_stat(path, path) and path not in self.cache_roots:
                self.cache_roots.append(path)
            if owns_console_log and path in self.cache_roots:
                self.log_roots.add(path)
        self._metadata = [self.root / name for name in (
            "settings.json", "favorites.json", "search_history.json", "chat_cache.sqlite3",
            "chat_cache.sqlite3-wal", "chat_cache.sqlite3-journal")]

    def _metadata_stamp(self):
        result = []
        for path in (*self._metadata, self.root / "search_history", *self._scoped_histories()):
            try:
                result.append((str(path.relative_to(self.root)), _stamp(path.stat())))
            except FileNotFoundError:
                result.append((str(path.relative_to(self.root)), None))
        return result

    def _scoped_histories(self):
        directory = self.root / "search_history"
        if not directory.exists():
            return ()
        info = _safe_stat(directory, self.root)
        if not info or not stat.S_ISDIR(info.st_mode):
            raise ValueError("Unsafe scoped history references")
        return tuple(sorted(path for path in directory.iterdir()
                            if path.suffix == ".json" and _HASH.fullmatch(path.stem)))

    def _read_json(self, name, default):
        path = self.root / name
        if not path.exists():
            return default
        info = _safe_stat(path, self.root)
        if not info or not stat.S_ISREG(info.st_mode) or info.st_size > 32 * 1024 * 1024:
            raise ValueError("Cannot safely read references")
        return json.loads(path.read_text(encoding="utf-8"))

    def _references(self):
        # 从所有账号的设置、历史、收藏及缓存建立引用集合；未知服务器的相对媒体地址保守保护整个账号目录。
        paths = set(self.protected)
        hashes, keep_scopes = set(), set(self.protected_media_scopes)
        settings = self._read_json("settings.json", {})
        if not isinstance(settings, dict):
            raise ValueError("Invalid settings references")
        base = self.server_url or str(settings.get("server_url") or "").rstrip("/")
        current_scope = hashlib.sha256(
            f"{base}\n{settings.get('phone', '')}".encode("utf-8")).hexdigest()

        def collect(value, scope=None, removable_urls=()):
            for text, field in _strings(value):
                raw = text
                text = text.strip()
                try:
                    scheme = urlsplit(text).scheme
                except ValueError:
                    continue  # A chat message is not necessarily a valid URL.
                local = os.path.isabs(text) and any(
                    os.path.abspath(text).startswith(str(root) + os.sep)
                    for root in (self.root, *self.cache_roots))
                if scheme in ("http", "https"):
                    if field != "media_url" or text not in removable_urls:
                        hashes.add(hashlib.sha256(text.encode("utf-8")).hexdigest())
                        hashes.add(hashlib.sha256(raw.encode("utf-8")).hexdigest())
                elif not local and text and not scheme and (
                        field in {"avatar", "ai_avatar", "media_url", "url", "src"} or
                        text.startswith(("/api/media/", "api/media/", "/uploads/", "uploads/"))):
                    if base:
                        absolute = base + "/" + text.lstrip("/")
                        if field != "media_url" or text not in removable_urls:
                            hashes.add(hashlib.sha256(absolute.encode("utf-8")).hexdigest())
                    if scope and (not base or scope != current_scope):
                        keep_scopes.add(scope)  # An older account/server's base URL is unknown.
                elif os.path.isabs(text):
                    paths.update(_path_keys(text))
                    if os.path.isabs(raw):
                        paths.update(_path_keys(raw))

        collect(settings)  # Includes disabled wallpapers and all accounts.
        history = self._read_json("search_history.json", [])
        if not isinstance(history, list):
            raise ValueError("Invalid history references")
        collect(history)
        for history_path in self._scoped_histories():
            history = self._read_json(str(history_path.relative_to(self.root)), [])
            if not isinstance(history, list):
                raise ValueError("Invalid scoped history references")
            collect(history, history_path.stem)
        favorites = self._read_json("favorites.json", {})
        if not isinstance(favorites, dict):
            raise ValueError("Invalid favorite references")
        for scope, records in favorites.items():
            collect(records, scope)
        db_path = self.root / "chat_cache.sqlite3"
        if db_path.exists():
            info = _safe_stat(db_path, self.root)
            if not info or not stat.S_ISREG(info.st_mode):
                raise ValueError("Unsafe database reference")
            db = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=1)
            try:
                for scope, name, payload in db.execute("SELECT scope, name, payload FROM cache"):
                    value = json.loads(payload)
                    removable = set()
                    if (self.manual and scope == current_scope
                            and isinstance(name, str) and name.startswith("chat:")
                            and isinstance(value, dict)):
                        messages = value.get("messages")
                        for message in messages if isinstance(messages, list) else ():
                            if not isinstance(message, dict):
                                continue
                            kind = message.get("type")
                            clear_image = (kind == "image" and self.clear_downloaded_chat_media
                                and scope == self.downloaded_media_scope)
                            clear_attachment = kind in {"file", "audio", "video"}
                            if (not (clear_image or clear_attachment)
                                    or message.get("_local_image") or message.get("_local_attachment")):
                                continue
                            url = message.get("media_url")
                            if not isinstance(url, str) or not url.strip():
                                continue
                            text = url.strip()
                            try:
                                scheme = urlsplit(text).scheme
                            except ValueError:
                                continue
                            # Preserve local-only attachments and unknown URL schemes.
                            if scheme in {"http", "https"} or (not scheme and base
                                    and text.startswith(("/api/media/", "api/media/",
                                                         "/uploads/", "uploads/",
                                                         "/api/chat_attachment/", "api/chat_attachment/"))):
                                removable.add(text)
                    collect(value, scope, removable)
            finally:
                db.close()
        return paths, hashes, keep_scopes

    @staticmethod
    def _console_log_in_use(path, info):
        # The pinned Flet launcher produces exactly CACHE/console.log, exposes
        # its active path in FLET_APP_CONSOLE, and tees stdout/stderr to it.
        # Never unlink a live tee: POSIX would retain the space until exit and
        # hide the diagnostic file, while Windows can reject the operation.
        configured = os.environ.get("FLET_APP_CONSOLE")
        if configured and str(path) in _path_keys(configured):
            return True
        for stream in (sys.stdout, sys.stderr, sys.__stdout__, sys.__stderr__):
            if stream is None:
                continue
            try:
                active = os.fstat(stream.fileno())
            except (AttributeError, OSError, ValueError):
                return True  # Unknown output wrappers: keep the log.
            if (active.st_dev, active.st_ino) == (info.st_dev, info.st_ino):
                return True
        return False

    def _files(self, directory, boundary, depth=0):
        if depth > 4:
            return
        info = _safe_stat(directory, boundary)
        if not info or not stat.S_ISDIR(info.st_mode):
            return
        try:
            entries = list(directory.iterdir())
        except OSError:
            return
        for path in entries:
            info = _safe_stat(path, boundary)
            if info and stat.S_ISREG(info.st_mode):
                yield path, info
            elif info and stat.S_ISDIR(info.st_mode):
                yield from self._files(path, boundary, depth + 1)

    def _plan(self):
        # 引用元数据在扫描前后必须一致才生成候选；手动与静默清理使用不同宽限期。
        before = None
        try:
            with CACHE_GUARD:
                before = self._metadata_stamp()
            paths, hashes, scopes = self._references()
            with CACHE_GUARD:
                valid = self._metadata_stamp() == before
        except (OSError, ValueError, TypeError, sqlite3.Error):
            paths, hashes, scopes, valid = set(self.protected), set(), set(), False
        now = time.time()
        grace = 300 if self.manual else _DAY
        result = []
        if valid:
            for folder, pattern in (("chat_media", _ATTACHMENT), ("oxygen_media", _IMAGE),
                                    ("outgoing_images", _OUTGOING),
                                    ("outgoing_media", _OUTGOING_ATTACHMENT),
                                    ("wallpapers", _WALLPAPER)):
                directory = self.root / folder
                for path, info in self._files(directory, self.root):
                    relative = path.relative_to(directory)
                    if len(relative.parts) != 2 or not _HASH.fullmatch(relative.parts[0]):
                        continue
                    temporary = path.suffix in {".tmp", ".partial"} and now - info.st_mtime > _DAY
                    if not temporary and not pattern.fullmatch(path.name):
                        continue
                    if str(path) in paths or now - info.st_mtime < grace:
                        continue
                    expired_download = temporary and _DOWNLOAD_PARTIAL.fullmatch(path.name)
                    if folder == "chat_media" and not expired_download and (path.stem in hashes or relative.parts[0] in scopes):
                        continue
                    result.append(_Candidate(path, self.root, _stamp(info), info.st_size))
        # If reference metadata is unreadable, keep picker/outgoing sources too.
        if valid:
            for root in self.cache_roots:
                # Do not walk the entire Flutter/Python cache. Only enumerate
                # root-level plugin files and the known file_picker subtree.
                try:
                    entries = list(root.iterdir())
                except OSError:
                    continue
                files = []
                for entry in entries:
                    info = _safe_stat(entry, root)
                    if info and stat.S_ISREG(info.st_mode):
                        files.append((entry, info))
                    elif info and entry.name == "file_picker" and stat.S_ISDIR(info.st_mode):
                        files.extend(self._files(entry, root))
                for path, info in files:
                    relative = path.relative_to(root)
                    picker = (len(relative.parts) >= 3 and relative.parts[0] == "file_picker"
                              and relative.parts[1].isdigit())
                    image = len(relative.parts) == 1 and _PICKER_IMAGE.fullmatch(path.name)
                    apk = len(relative.parts) == 1 and _SNAPSHOT.fullmatch(path.name)
                    # No *.log glob, recursive log-directory cleanup, or
                    # desktop temp fallback. Only this proven launcher output.
                    log = (root in self.log_roots and len(relative.parts) == 1
                           and path.name == "console.log")
                    if not (picker or image or (apk and not self.native_installing) or log):
                        continue
                    if (picker or image) and self.picker_busy:
                        continue
                    # Explicit cleanup can remove old import/compression
                    # copies after five minutes; quiet maintenance keeps a
                    # full day for pending selections. Logs retain the older
                    # threshold and their independent live-writer protection.
                    if str(path) in paths or now - info.st_mtime < (_DAY if log else grace):
                        continue
                    if log and self._console_log_in_use(path, info):
                        continue
                    result.append(_Candidate(path, root, _stamp(info), info.st_size,
                                             console_log=log))
        # Android cache/temp aliases and confirmed external cache roots may
        # overlap. Count and process each physical pathname once; separate
        # hard links remain separate entries and retain the st_nlink rule.
        result = list({str(candidate.path): candidate for candidate in result}.values())
        return result, before, valid

    def _updater(self):
        if self.update_client is not None:
            return self.update_client
        # No key generation, network access or guessed trust. Older clients
        # without this API keep their update files until a full APK upgrade.
        if not (self.root / "jimi_updates" / "state.json").is_file():
            return None
        try:
            from jimi_update_boot import public_key
            from jimi_update_client import HybridUpdateClient
            return HybridUpdateClient(self.root, "http://localhost", public_key())
        except (OSError, ValueError):
            return None

    def clean(self, progress=None):
        # 逐个候选重新核对文件指纹、引用快照和租约；只删仍符合计划的文件，结果区分失败与跳过。
        emit = progress or (lambda value: None)
        emit(CleanupProgress("scanning", 0))
        plan, metadata, valid = self._plan()
        # 计划只说明扫描时哪些文件可能可删。此后用户仍可能开始发送附件或下载更新，
        # 所以删除前要在 CACHE_GUARD 内复核。更新包交给更新器自己的清理入口处理。
        freed = deleted = failed = skipped = 0
        if not valid:
            skipped += 1
        total = sum(max(item.size, 1) for item in plan)
        processed = 0
        updater = self._updater()
        update_clean = getattr(updater, "cleanup_cache", None)
        share = 0.5 if callable(update_clean) else 1.0
        for candidate in plan:
            try:
                with CACHE_GUARD:
                    info = _safe_stat(candidate.path, candidate.boundary)
                    leased = _leases.get(str(candidate.path), 0) > time.monotonic()
                    if (not info or not stat.S_ISREG(info.st_mode) or leased or
                            _stamp(info) != candidate.stamp or self._metadata_stamp() != metadata
                            or (candidate.console_log and self._console_log_in_use(candidate.path, info))):
                        skipped += 1
                    else:
                        candidate.path.unlink()
                        # Hard-linked files can share blocks; do not overstate reclaimed space.
                        freed += candidate.size if info.st_nlink <= 1 else 0
                        deleted += 1
            except FileNotFoundError:
                skipped += 1
            except OSError:
                failed += 1
            processed += max(candidate.size, 1)
            emit(CleanupProgress("cleaning", share * processed / max(total, 1), freed, failed))
        if callable(update_clean):
            def update_progress(done, size):
                emit(CleanupProgress("cleaning", share + (1 - share) * min(1, done / max(size, 1)), freed, failed))
            result = update_clean(update_progress, manual=self.manual, protected_paths=self.protected)
            freed += int(result.get("freed_bytes", 0))
            deleted += int(result.get("deleted_files", 0))
            failed += int(result.get("failed_files", 0))
            skipped += max(int(result.get("skipped_files", 0)), int(bool(result.get("busy"))))
        elif (self.root / "jimi_updates").exists():
            skipped += 1
        result = CleanupResult(freed, deleted, failed, skipped)
        emit(CleanupProgress("complete", 1.0, freed, failed))
        return result


def maintain_storage(storage_root, **kwargs):
    # 静默维护每天最多成功一次；存在失败或跳过时不写完成标记，留待下次重试。
    """Quiet daily maintenance; never remove referenced offline media."""
    root = Path(storage_root).resolve()
    marker = root / "storage_maintenance.json"
    try:
        if marker.is_file() and time.time() - marker.stat().st_mtime < _DAY:
            return None
        result = StorageCleaner(root, manual=False, **kwargs).clean()
        # No durable user data goes in this stamp. A failed pass may retry at
        # next launch; do not pretend it completed and suppress future cleanup.
        if not result.failed_files and not result.skipped_files:
            from jimi_update_client import atomic_json
            atomic_json(marker, {"schema": 1, "completed_at": time.time()})
        return result
    except (OSError, ValueError, sqlite3.Error):
        return None
