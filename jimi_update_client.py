"""Private, signed update staging. No UI, native crypto dependency or live reload.

Downloaded Python is activated only by the immutable bootstrap on a later launch.
The display version in a publication is never used as the installed app version.
"""
from __future__ import annotations

import contextlib
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from jimi_update_protocol import (CURRENT_CHALLENGE_HEADER, MAX_APK_SIZE, apk_inventory, apply_apk_delta,
                                  canonical_json, current_proof_payload, is_hot_path,
                                  sha256_file, verify_envelope)

# 更新端只准备文件和状态，不负责界面/安装授权；所有下载内容均由 APK 固定公钥认证。
# 单文件、清单、解压总量和 APK 分别设限，不能只以压缩包大小判断资源消耗。
MAX_MANIFEST = 2 * 1024 * 1024
MAX_FILE = 32 * 1024 * 1024
MAX_BUNDLE = 256 * 1024 * 1024
MAX_APK = MAX_APK_SIZE
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_RELEASE = re.compile(r"[0-9a-f]{32}\Z")
_ARTIFACT = re.compile(r"/api/mobile_update/artifact/[0-9a-f]{32}/[A-Za-z0-9][A-Za-z0-9._-]{0,159}\Z")
_LOCKS: dict[str, threading.RLock] = {}
_CHECK_LOCKS: dict[str, threading.Lock] = {}
_LOCK_GUARD = threading.Lock()
_CACHE_USERS: dict[str, int] = {}
_PINNED_SLOTS: dict[str, set[str]] = {}


def _is_link(path: Path) -> bool:
    """Windows junctions are links too; never follow them during cleanup."""
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


class UpdateError(ValueError):
    pass


class FullApkFallbackRequired(UpdateError):
    """A planned small patch failed; a full APK needs explicit user consent."""

    def __init__(self, apk_size: int):
        self.apk_size = apk_size
        super().__init__("差分更新未能完成，需要下载完整安装包，请确认后继续")


class _SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        before, after = urllib.parse.urlsplit(request.full_url), urllib.parse.urlsplit(new_url)
        if (before.scheme, before.netloc) != (after.scheme, after.netloc):
            raise UpdateError("更新下载禁止跳转到外部服务器")
        return super().redirect_request(request, fp, code, message, headers, new_url)


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".state-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name)


def read_json(path: Path, default=None, limit=MAX_MANIFEST):
    try:
        if path.stat().st_size > limit:
            return default
        with path.open(encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def safe_hot_path(value: str) -> str:
    if isinstance(value, str) and is_hot_path(value):
        return value
    raise UpdateError("更新包含不可替换的启动或原生组件")


def _number(value, maximum, *, minimum=0):
    if type(value) is not int or not minimum <= value <= maximum:
        raise UpdateError("更新文件大小无效")
    return value


def _hash(value):
    if not isinstance(value, str) or not _HASH.fullmatch(value):
        raise UpdateError("更新文件校验值无效")
    return value


def _file_descriptor(value: dict, maximum=MAX_APK, *, minimum=1) -> dict:
    if not isinstance(value, dict):
        raise UpdateError("更新文件描述无效")
    _hash(value.get("sha256"))
    _number(value.get("size"), maximum, minimum=minimum)
    if not isinstance(value.get("url"), str) or not _ARTIFACT.fullmatch(value["url"]):
        raise UpdateError("更新下载地址无效")
    return value


def validate_payload(payload: dict) -> dict:
    # 验签之后仍需校验结构、路径、大小和引用一致性；签名可信不代表格式可以无限制处理。
    if not isinstance(payload, dict) or payload.get("schema") != 1:
        raise UpdateError("更新协议不受支持")
    if type(payload.get("enabled")) is not bool:
        raise UpdateError("更新发布状态无效")
    if not payload["enabled"]:
        return payload
    if not _RELEASE.fullmatch(str(payload.get("release_id", ""))):
        raise UpdateError("更新批次无效")
    _hash(payload.get("native_id"))
    _file_descriptor(payload.get("apk"))
    _hash(payload["apk"].get("bundle_fingerprint"))
    compressed = payload.get("apk_gzip")
    if compressed is not None:
        _file_descriptor(compressed)
        _number(compressed.get("output_size"), MAX_APK, minimum=1)
        if (compressed.get("output_sha256") != payload["apk"]["sha256"]
                or compressed.get("output_size") != payload["apk"]["size"]
                or compressed["size"] >= payload["apk"]["size"]):
            raise UpdateError("压缩安装包与目标 APK 不匹配")
    hot = payload.get("hot")
    if hot is not None:
        if not isinstance(hot, dict):
            raise UpdateError("局部更新描述无效")
        _hash(hot.get("id"))
        entry = safe_hot_path(hot.get("entry"))
        if entry not in ("jimitalk_phone.py", "jimitalk_phone.pyc"):
            raise UpdateError("局部更新入口无效")
        files = hot.get("files")
        if not isinstance(files, list) or not 1 <= len(files) <= 2000:
            raise UpdateError("局部更新文件数量无效")
        paths, folded, total = set(), set(), 0
        for item in files:
            _file_descriptor(item, MAX_FILE, minimum=0)
            name = safe_hot_path(item.get("path"))
            if name in paths or name.casefold() in folded:
                raise UpdateError("局部更新存在重复路径")
            paths.add(name)
            folded.add(name.casefold())
            total += item["size"]
            _hash(item.get("wire_sha256"))
            _number(item.get("wire_size"), MAX_FILE)
            if item.get("encoding") not in ("identity", "gzip"):
                raise UpdateError("局部更新压缩格式无效")
        if total > MAX_BUNDLE or entry not in paths:
            raise UpdateError("局部更新内容不完整或过大")
        records = {item["path"]: {"sha256": item["sha256"], "size": item["size"]} for item in files}
        if hashlib.sha256(canonical_json(records)).hexdigest() != hot["id"]:
            raise UpdateError("局部更新指纹不一致")
    for field in ("deltas", "deltas_v2"):
        deltas = payload.get(field, [])
        if not isinstance(deltas, list) or len(deltas) > 8:
            raise UpdateError("APK差分描述无效")
        for delta in deltas:
            _file_descriptor(delta)
            _hash(delta.get("from_sha256"))
            if delta.get("to_sha256") != payload["apk"]["sha256"]:
                raise UpdateError("APK差分目标不一致")
            if delta.get("output_size") != payload["apk"]["size"]:
                raise UpdateError("APK差分目标大小不一致")
    return payload


def runtime_stamp(path: Path) -> list:
    info = path.stat()
    return [str(path.resolve()), info.st_size, info.st_mtime_ns, info.st_ino]


def hot_release_failed(state, release_id, hot_id):
    if release_id in state.get("failed_release_ids", []):
        return True
    # Before a fresh check, keep old offline crash protection for legacy slots.
    return "current_release_id" not in state and hot_id in state.get("failed_hot_ids", [])


class HybridUpdateClient:
    # 从 MobileUI._check_hybrid_mobile_update 跟一次更新。set_runtime 识别本机实际
    # 安装包，fetch_manifest 取当前发布，is_current 判断用户正在运行的内容。
    # 兼容时 stage_hot 准备下一次启动使用的快照。否则走 apk_download_plan 和
    # prepare_apk，交给系统安装还需原生桥配合。下载完成时当前进程仍运行旧代码。
    # 相同私有目录共享状态锁/检查锁/缓存租约；这些仅跨实例线程共享，不是跨进程文件锁。
    def __init__(self, storage_root, server_url, public_key, *, opener=None):
        self.root = Path(storage_root).resolve() / "jimi_updates"
        if _is_link(self.root):
            raise UpdateError("更新存储目录无效")
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_path = self.root / "state.json"
        self.server_url = str(server_url).rstrip("/")
        parsed = urllib.parse.urlsplit(self.server_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise UpdateError("更新服务器地址无效")
        self.public_key = public_key
        self.opener = opener or urllib.request.build_opener(_SameOriginRedirect()).open
        self.cancel = threading.Event()
        self._inventory = None
        self._cache_key = str(self.root.resolve())
        with _LOCK_GUARD:
            self.lock = _LOCKS.setdefault(self._cache_key, threading.RLock())
            self._check_lock = _CHECK_LOCKS.setdefault(self._cache_key, threading.Lock())

    @contextlib.contextmanager
    def _cache_use(self):
        # Downloads do not hold the state lock across network calls. A shared
        # lease also protects their caller's subsequent decompression/install
        # preparation, including calls from a second updater instance.
        with self.lock:
            _CACHE_USERS[self._cache_key] = _CACHE_USERS.get(self._cache_key, 0) + 1
        try:
            yield
        finally:
            with self.lock:
                _CACHE_USERS[self._cache_key] -= 1

    def protect_runtime_slot(self, record):
        """Keep code/assets already imported in this process even if state moves."""
        if isinstance(record, dict) and _RELEASE.fullmatch(str(record.get("slot", ""))):
            with self.lock:
                _PINNED_SLOTS.setdefault(self._cache_key, set()).add(record["slot"])

    def state(self) -> dict:
        value = read_json(self.state_path, {})
        return value if isinstance(value, dict) else {}

    def _save(self, value):
        atomic_json(self.state_path, value)

    def _check_cancel(self):
        if self.cancel.is_set():
            raise UpdateError("更新已暂停，下次可继续")

    def _own_path(self, path):
        # 清理或写缓存前同时检查字面归属、符号链接和解析后的归属，防止目录跳转越界。
        path = Path(path)
        try:
            path.relative_to(self.root)
        except ValueError:
            raise UpdateError("更新缓存不在私有更新目录内") from None
        if any(_is_link(part) for part in [path, *path.parents] if part.is_relative_to(self.root)):
            raise UpdateError("更新缓存不允许符号链接")
        if not path.resolve().is_relative_to(self.root.resolve()):
            raise UpdateError("更新缓存路径无效")

    def _url(self, relative):
        if not _ARTIFACT.fullmatch(relative):
            raise UpdateError("更新下载地址无效")
        return self.server_url + relative

    def _open(self, request):
        try:
            response = self.opener(request, timeout=12)
        except urllib.error.HTTPError as exc:
            # Both manifest and artifact callers only use the status code.
            exc.close()
            raise
        # An unsigned redirect must not send requests to another origin.
        final = getattr(response, "url", None) or getattr(response, "geturl", lambda: None)()
        if final:
            expected = urllib.parse.urlsplit(self.server_url)
            actual = urllib.parse.urlsplit(final)
            if (expected.scheme, expected.netloc) != (actual.scheme, actual.netloc):
                response.close()
                raise UpdateError("更新下载地址跳转到未信任的服务器")
        return response

    def fetch_manifest(self):
        # Two requests for the same install must not commit in reverse order.
        # Keep manifest I/O separate from the staging and installation lock.
        with self._check_lock:
            return self._fetch_manifest()

    def _fetch_manifest(self):
        # HTTP 的签名清单还需随机挑战证明“当前发布”，避免网络重放已撤回的旧签名内容。
        # HTTPS 路径依赖传输认证；观察到批次变化后撤销旧 pending，但不直接替换当前运行代码。
        self._check_cancel()
        headers = {"Accept": "application/json", "Cache-Control": "no-cache, no-store"}
        nonce = None
        if urllib.parse.urlsplit(self.server_url).scheme == "http":
            nonce = secrets.token_hex(16)
            headers[CURRENT_CHALLENGE_HEADER] = nonce
        request = urllib.request.Request(self.server_url + "/api/mobile_update/manifest", headers=headers)
        limit = MAX_MANIFEST + (8192 if nonce else 0)
        try:
            with self._open(request) as response:
                if getattr(response, "status", 200) == 204:
                    if nonce:
                        raise UpdateError("服务端未确认当前发布，请先升级服务端并重新检查")
                    self._observe_release("")
                    return None
                raw = response.read(limit + 1)
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 204):
                if nonce:
                    raise UpdateError("服务端未确认当前发布，请先升级服务端并重新检查") from exc
                return None
            raise UpdateError(f"更新服务器返回 {exc.code}") from exc
        if len(raw) > limit:
            raise UpdateError("更新描述过大")
        try:
            data = json.loads(raw)
            envelope = data
            if nonce:
                if not isinstance(data, dict) or "proof" not in data or "manifest" not in data:
                    raise UpdateError("服务端未确认当前发布，请先升级服务端并重新检查")
                envelope = data["manifest"]
                if verify_envelope(data["proof"], self.public_key) != current_proof_payload(nonce, envelope):
                    raise UpdateError("服务端返回的发布确认与本次检查不匹配，请重新检查")
            payload = validate_payload(verify_envelope(envelope, self.public_key)) if envelope is not None else None
            if payload is None and not nonce:
                raise ValueError("invalid empty manifest")
        except UpdateError:
            raise
        except (ValueError, KeyError, TypeError) as exc:
            raise UpdateError("更新签名或内容校验失败") from exc
        release = payload["release_id"] if payload and payload["enabled"] else ""
        self._observe_release(release, (payload.get("hot") or {}).get("id") if release else None)
        return envelope

    def _observe_release(self, release, hot_id=None):
        # release 是一次发布的标识，hot_id 表示快照内容。撤回再发布相同文件时
        # 可以有相同的 hot_id。旧发布的失败记录只阻止那一次启动，新的发布可重试。
        with self.lock:
            state = self.state()
            if (state.get("current_release_id") != release or "highest_sequence" in state or
                    "failed_hot_ids" in state):
                state.pop("highest_sequence", None)
                # Relate a legacy bad fingerprint to this batch only when its
                # slot was actually staged locally. A re-publication gets a new slot.
                old_failures = state.pop("failed_hot_ids", [])
                if (hot_id in old_failures and release and
                        (self.root / "releases" / release / "envelope.json").is_file()):
                    failures = state.get("failed_release_ids", [])
                    if release not in failures:
                        state["failed_release_ids"] = (failures + [release])[-32:]
                state["current_release_id"] = release
                if (state.get("pending") or {}).get("slot") != release:
                    state.pop("pending", None)
                if (state.get("pending_base") or {}).get("release_id") != release:
                    state.pop("pending_base", None)
                self._save(state)
        self.prune_cache()

    @staticmethod
    def _require_current_release(state, release):
        # Older stores have no observed batch until the first successful check.
        if "current_release_id" in state and state["current_release_id"] != release:
            raise UpdateError("此更新已被撤回或发布已改变，请重新检查")

    def set_runtime(self, apk_path):
        # 原生桥必须传 Android sourceDir；只有物理安装包能做差分基准，下载缓存不能冒充运行版。
        """Called with Android's sourceDir, not a downloaded or user-selected APK."""
        path = Path(apk_path)
        stamp = runtime_stamp(path)
        inventory_error = None
        try:
            inventory = apk_inventory(path)
        except ValueError as exc:
            # The installed, Android-verified package may contain legacy build
            # caches or an unsupported archive layout. It is not a hot-update
            # snapshot: keep all parser/download limits, but allow a signed APK
            # upgrade instead of blocking even the manifest request.
            size = path.stat().st_size
            if not 0 < size <= MAX_APK:
                raise UpdateError("当前安装包超过更新检查支持的大小") from exc
            digest, count = hashlib.sha256(), 0
            with path.open("rb") as stream:
                while chunk := stream.read(128 * 1024):
                    self._check_cancel()
                    count += len(chunk)
                    if count > MAX_APK:
                        raise UpdateError("当前安装包超过更新检查支持的大小") from exc
                    digest.update(chunk)
            if count != size:
                raise UpdateError("安装包在检查期间发生变化，请重新检查") from exc
            inventory = {"sha256": digest.hexdigest(), "size": count,
                         "native_id": "", "bundle_fingerprint": "", "files": {}}
            inventory_error = str(exc)[:240]
        if runtime_stamp(path) != stamp:
            raise UpdateError("安装包在检查期间发生变化，请重新检查")
        runtime = {key: inventory[key] for key in ("sha256", "size", "native_id", "bundle_fingerprint")}
        runtime["source_path"] = str(path.resolve())
        runtime["stamp"] = stamp
        if inventory_error is not None:
            runtime["inventory_mode"] = "apk_only"
            runtime["inventory_error"] = inventory_error
        self._inventory = inventory
        with self.lock:
            state = self.state()
            if inventory_error is not None or state.get("runtime", {}).get("sha256") != runtime["sha256"]:
                for key in ("active", "pending", "pending_base", "previous", "launched"):
                    state.pop(key, None)
            if state.get("requested_apk_sha") == runtime["sha256"]:
                state.pop("requested_apk_sha", None)
                state["notice"] = "updated"
            if state.get("prepared_apk_sha") == runtime["sha256"]:
                state.pop("prepared_apk_sha", None)
            state["runtime"] = runtime
            self._save(state)
        self.prune_cache()
        return runtime

    def is_current(self, payload):
        # 已装同一个 APK 的两部手机也可能显示不同界面，因为其中一部正在用热快照。
        # 若存在属于本机基准且能通过校验的活动槽，优先比较该槽实际运行的内容。
        state = self.state()
        runtime = state.get("runtime", {})
        active = state.get("active") or {}
        hot = payload.get("hot")
        same_apk = runtime.get("sha256") == payload["apk"]["sha256"]
        if (active and active.get("base_sha256") == runtime.get("sha256")
                and self.verify_slot(active)):
            if not hot and not same_apk:
                return False
            target = hot["id"] if hot else payload["apk"]["bundle_fingerprint"]
            return runtime.get("native_id") == payload["native_id"] and active["hot_id"] == target
        if same_apk:
            return True
        return bool(hot and runtime.get("native_id") == payload["native_id"] and
                    runtime.get("bundle_fingerprint") == hot["id"])

    def stage_bundled_if_needed(self, envelope):
        """A republished installed APK can supersede an active hot snapshot."""
        payload = validate_payload(verify_envelope(envelope, self.public_key))
        if not payload["enabled"] or payload.get("hot"):
            return False
        with self.lock:
            state = self.state()
            self._require_current_release(state, payload["release_id"])
            runtime = state.get("runtime", {})
            if (payload["apk"]["sha256"] != runtime.get("sha256")
                    or not state.get("active") or self.is_current(payload)):
                return False
            marker = {"release_id": payload["release_id"], "base_sha256": runtime["sha256"]}
            if state.get("pending_base") != marker or state.get("pending"):
                state["pending_base"] = marker
                state.pop("pending", None)
                self._save(state)
            return True

    def can_hot_update(self, payload):
        runtime = self.state().get("runtime", {})
        return bool(payload.get("hot") and runtime.get("native_id") == payload.get("native_id")
                    and self._inventory and self._inventory.get("files"))

    def verify_slot(self, record):
        # 启动验收要求文件集合精确匹配清单，额外 Python 文件也会使整槽失效，防止导入遮蔽。
        if not isinstance(record, dict) or not _RELEASE.fullmatch(str(record.get("slot", ""))):
            return None
        folder = self.root / "releases" / record["slot"]
        if folder.is_symlink():
            return None
        try:
            envelope = read_json(folder / "envelope.json")
            payload = validate_payload(verify_envelope(envelope, self.public_key))
            if not payload["enabled"] or not payload.get("hot"):
                return None
            if payload["release_id"] != record["slot"] or payload["hot"]["id"] != record.get("hot_id"):
                return None
            if payload["native_id"] != record.get("native_id"):
                return None
            allowed = {item["path"] for item in payload["hot"]["files"]}
            for item in payload["hot"]["files"]:
                target = folder / item["path"]
                if any(p.is_symlink() for p in [target, *target.parents] if p != self.root.parent):
                    return None
                if target.stat().st_size != item["size"] or sha256_file(target) != item["sha256"]:
                    return None
            actual = {str(path.relative_to(folder)).replace("\\", "/")
                      for path in folder.rglob("*") if path.is_file()}
            # Extra .py/.pyc files must not shadow bundled modules.
            if actual != allowed | {"envelope.json"}:
                return None
            return payload
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _download(self, descriptor, destination: Path, progress=None):
        with self._cache_use():
            return self._download_owned(descriptor, destination, progress)

    def _download_owned(self, descriptor, destination: Path, progress=None):
        # 断点文件以内容哈希命名；严格核对 206 区间，200 则重写，完整长度和哈希通过后原子改名。
        # 取消在网络分块间响应并保留可续传片段；不会把未校验的 .part 当作完成文件。
        """Resume only a SHA-keyed partial; a 200 response always replaces it."""
        _file_descriptor(descriptor, minimum=0)
        self._own_path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        expected_size, expected_hash = descriptor["size"], descriptor["sha256"]
        if destination.is_file() and destination.stat().st_size == expected_size:
            if sha256_file(destination) == expected_hash:
                return destination
        part = destination.parent / (expected_hash + ".part")
        if part.is_symlink() or destination.is_symlink():
            raise UpdateError("更新缓存路径无效")
        offset = part.stat().st_size if part.exists() else 0
        if offset > expected_size:
            part.unlink()
            offset = 0
        if offset == expected_size:
            if part.exists() and sha256_file(part) == expected_hash:
                os.replace(part, destination)
                return destination
            part.unlink(missing_ok=True)
            offset = 0
        if expected_size == 0:
            if expected_hash != hashlib.sha256(b"").hexdigest():
                raise UpdateError("空文件校验失败")
            # Open with truncation: touch() leaves stale nonempty cached bytes intact.
            destination.write_bytes(b"")
            return destination
        headers = {"Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        request = urllib.request.Request(self._url(descriptor["url"]), headers=headers)
        self._check_cancel()
        try:
            response = self._open(request)
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and offset:
                part.unlink(missing_ok=True)
                return self._download(descriptor, destination, progress)
            raise
        with response:
            status = getattr(response, "status", 200)
            if status == 206:
                wanted = f"bytes {offset}-{expected_size - 1}/{expected_size}"
                if response.headers.get("Content-Range") != wanted:
                    raise UpdateError("更新断点响应无效")
            elif status == 200:
                offset = 0
            else:
                raise UpdateError("更新下载响应无效")
            with part.open("ab" if offset else "wb") as stream:
                done = offset
                while True:
                    self._check_cancel()
                    chunk = response.read(128 * 1024)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > expected_size:
                        raise UpdateError("更新下载超过声明大小")
                    stream.write(chunk)
                    if progress:
                        progress(done, expected_size)
                stream.flush()
                os.fsync(stream.fileno())
        if part.stat().st_size != expected_size:
            raise UpdateError("更新尚未下载完整，下次可继续")
        if sha256_file(part) != expected_hash:
            part.unlink()
            raise UpdateError("更新下载校验失败")
        self._check_cancel()
        os.replace(part, destination)
        return destination

    def stage_hot(self, envelope):
        try:
            with self._cache_use():
                return self._stage_hot(envelope)
        finally:
            self.prune_cache()

    def _stage_hot(self, envelope):
        # 优先复用已验槽/APK 内相同内容，缺失部分才下载；所有文件完成后才提交 pending 指针。
        # 暂存和网络阶段释放状态锁，提交前重验当前发布与物理 APK，避免旧下载覆盖新状态。
        payload = validate_payload(verify_envelope(envelope, self.public_key))
        if not payload["enabled"]:
            raise UpdateError("更新已经撤下")
        if not self.can_hot_update(payload):
            raise UpdateError("此更新需要安装APK")
        if hot_release_failed(self.state(), payload["release_id"], payload["hot"]["id"]):
            raise UpdateError("此局部更新上次启动失败，等待修复版本")
        release = payload["release_id"]
        runtime = self.state()["runtime"]
        record = {"slot": release, "hot_id": payload["hot"]["id"],
                  "native_id": payload["native_id"], "base_sha256": runtime["sha256"]}
        with self.lock:
            state = self.state()
            self._require_current_release(state, release)
            checked_online = "current_release_id" in state
            if self.verify_slot(record):
                state["pending"] = record
                self._save(state)
                return record
        releases = self.root / "releases"
        self._own_path(releases)
        releases.mkdir(exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".stage-", dir=releases))
        try:
            # 清单描述完整目标。每个文件先尝试复用已验证的活动槽，再查 APK 内的副本，
            # 最后才走网络。按清单新建目录也让本次已删除的文件自然消失，避免旧模块残留。
            active = self.state().get("active") or {}
            source_folder = (releases / active["slot"] if self.verify_slot(active) else None)
            downloads = self.root / "downloads"
            for item in payload["hot"]["files"]:
                self._check_cancel()
                name = item["path"]
                target = temporary / name
                target.parent.mkdir(parents=True, exist_ok=True)
                previous = source_folder / name if source_folder else None
                bundled = self._inventory["files"].get(name)
                if previous and previous.is_file() and previous.stat().st_size == item["size"] and sha256_file(previous) == item["sha256"]:
                    shutil.copyfile(previous, target)
                elif bundled and bundled["sha256"] == item["sha256"] and bundled["size"] == item["size"]:
                    target.write_bytes(bundled["data"])
                else:
                    wire = {"size": item["wire_size"], "sha256": item["wire_sha256"], "url": item["url"]}
                    archive = self._download(wire, downloads / (wire["sha256"] + ".wire"))
                    with archive.open("rb") as raw:
                        reader = gzip.GzipFile(fileobj=raw) if item["encoding"] == "gzip" else raw
                        try:
                            with target.open("wb") as output:
                                count = 0
                                while chunk := reader.read(128 * 1024):
                                    self._check_cancel()
                                    count += len(chunk)
                                    if count > item["size"]:
                                        raise UpdateError("局部更新解压超过声明大小")
                                    output.write(chunk)
                        finally:
                            if reader is not raw:
                                reader.close()
                if target.stat().st_size != item["size"] or sha256_file(target) != item["sha256"]:
                    raise UpdateError("局部更新内容校验失败")
            atomic_json(temporary / "envelope.json", envelope)
            self._check_cancel()
            if checked_online:
                latest = self.fetch_manifest()
                if not latest or latest["signature"] != envelope["signature"]:
                    raise UpdateError("下载期间更新发布已改变，请重新检查")
            with self.lock:
                state = self.state()
                self._require_current_release(state, release)
                if state.get("runtime", {}).get("sha256") != runtime["sha256"]:
                    raise UpdateError("应用安装版本已改变，请重新检查")
                self._check_cancel()
                destination = releases / release
                if destination.exists():
                    # Only our validated update slot, never user data, is replaced.
                    if destination.is_symlink():
                        raise UpdateError("局部更新缓存无效")
                    shutil.rmtree(destination)
                os.replace(temporary, destination)
                state["pending"] = record
                self._save(state)
            return record
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)

    def _matching_apk_deltas(self, payload, runtime=None):
        # 比较的是用户实际需要下载的字节数，整包也可能已用 gzip 压缩。即使服务端
        # 提供了差分，只要基准不匹配或节省不了流量，下载计划仍会显示整包。
        runtime = self.state().get("runtime", {}) if runtime is None else runtime
        full_size = (payload.get("apk_gzip") or payload["apk"])["size"]
        # Match the physically installed APK, never the last hot snapshot.
        return sorted((delta for delta in payload.get("deltas", []) + payload.get("deltas_v2", [])
                       if delta["from_sha256"] == runtime.get("sha256")
                       and delta["size"] < full_size),
                      key=lambda descriptor: descriptor["size"])

    def apk_download_plan(self, payload):
        """Describe the authenticated caller's plan without downloading files."""
        payload = validate_payload(payload)
        if not payload["enabled"]:
            raise UpdateError("更新已经撤下")
        candidates = self._matching_apk_deltas(payload)
        full = payload.get("apk_gzip") or payload["apk"]
        return {"kind": "delta" if candidates else "full",
                "download_size": candidates[0]["size"] if candidates else full["size"],
                "apk_size": payload["apk"]["size"]}

    def prepare_apk(self, envelope, progress=None, *, allow_full_fallback=False):
        try:
            with self._cache_use():
                payload = validate_payload(verify_envelope(envelope, self.public_key))
                result = self._prepare_apk(payload, progress, allow_full_fallback=allow_full_fallback)
                with self.lock:
                    state = self.state()
                    self._require_current_release(state, payload["release_id"])
                    # Preserve the returned installer before control is yielded
                    # to the UI/native bridge; cleanup cannot race this handoff.
                    state["prepared_apk_sha"] = result.stem
                    self._save(state)
                return result
        finally:
            self.prune_cache()

    def _prepare_apk(self, payload, progress=None, *, allow_full_fallback=False):
        # 按体积尝试与物理 APK 匹配的已签名差分；失败切换完整包必须由调用方明确允许。
        if not payload["enabled"]:
            raise UpdateError("更新已经撤下")
        self._require_current_release(self.state(), payload["release_id"])
        runtime = self.state().get("runtime", {})
        output = self.root / "apk" / (payload["apk"]["sha256"] + ".apk")
        self._own_path(output)
        if output.is_file() and sha256_file(output) == payload["apk"]["sha256"]:
            return output
        # Plan and execution share exactly the same compatible, size-sorted set.
        candidates = self._matching_apk_deltas(payload, runtime)
        for delta in candidates:
            try:
                source_path = runtime.get("source_path")
                if not isinstance(source_path, str) or not source_path:
                    raise UpdateError("当前安装包基准不可用")
                source = Path(source_path)
                if sha256_file(source) != delta["from_sha256"]:
                    break
                patch = self._download(delta, self.root / "downloads" / (delta["sha256"] + ".delta"), progress)
                self._check_cancel()
                apply_apk_delta(source, patch, output, expected_sha256=payload["apk"]["sha256"])
                if output.stat().st_size != payload["apk"]["size"]:
                    raise UpdateError("差分还原大小不一致")
                return output
            except (OSError, ValueError, urllib.error.URLError):
                self._check_cancel()
                self._require_current_release(self.state(), payload["release_id"])
                # Try the other authenticated format before asking whether to
                # download a verified full APK. Never silently spend full size.
                continue
        self._check_cancel()
        self._require_current_release(self.state(), payload["release_id"])
        if candidates and allow_full_fallback is not True:
            raise FullApkFallbackRequired((payload.get("apk_gzip") or payload["apk"])["size"])
        compressed = payload.get("apk_gzip")
        if compressed:
            archive = self._download(compressed, self.root / "downloads" / (compressed["sha256"] + ".wire"), progress)
            output.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=".jimi-update-", suffix=".tmp", dir=output.parent)
            temporary = Path(name)
            try:
                with os.fdopen(fd, "wb") as destination, gzip.open(archive, "rb") as source:
                    count, digest = 0, hashlib.sha256()
                    while chunk := source.read(128 * 1024):
                        self._check_cancel()
                        count += len(chunk)
                        if count > payload["apk"]["size"]:
                            raise UpdateError("压缩安装包解压超过声明大小")
                        digest.update(chunk)
                        destination.write(chunk)
                if count != payload["apk"]["size"] or digest.hexdigest() != payload["apk"]["sha256"]:
                    raise UpdateError("压缩安装包还原校验失败")
                self._check_cancel()
                self._require_current_release(self.state(), payload["release_id"])
                os.replace(temporary, output)
                return output
            except (OSError, EOFError) as error:
                raise UpdateError("压缩安装包读取或解压失败，请重试") from error
            finally:
                temporary.unlink(missing_ok=True)
        return self._download(payload["apk"], output, progress)

    def record_install_request(self, expected_hash, release_id=None):
        # 此处只记录安装意图；下次检测物理 APK 哈希匹配后，才可向用户显示安装完成。
        with self.lock:
            state = self.state()
            if release_id is not None:
                self._require_current_release(state, release_id)
            state["requested_apk_sha"] = _hash(expected_hash)
            self._save(state)

    def consume_notice(self):
        with self.lock:
            state = self.state()
            notice = state.get("notice", "")
            if notice == "updated":
                state.pop("notice", None)
                self._save(state)
        return "更新已完成" if notice == "updated" else ""

    def prune_cache(self):
        """Best-effort maintenance, retaining recent resumable downloads."""
        with contextlib.suppress(OSError, ValueError):
            return self.cleanup_cache()
        return None

    def cleanup_cache(self, progress=None, *, manual=False, protected_paths=()):
        # 清理宁可少删：状态损坏/使用租约存在时跳过，并保护运行槽、回滚槽及交给安装器的 APK。
        """Remove only updater-owned expendable files; never installed code/data.

        Progress is processed candidate bytes (failed deletes still count as
        processed). ``freed_bytes`` counts only successful final-link deletions. The shared
        lease makes simultaneous staging/download/installation preparation a
        skipped phase, not a competing deletion pass.
        """
        result = {"total_bytes": 0, "processed_bytes": 0, "freed_bytes": 0,
                  "deleted_files": 0, "failed_files": 0, "skipped_files": 0, "busy": False}

        def report():
            if progress:
                # A disappearing UI must not interrupt storage maintenance.
                with contextlib.suppress(Exception):
                    progress(result["processed_bytes"], result["total_bytes"])

        with self.lock:
            if _CACHE_USERS.get(self._cache_key, 0):
                result.update(busy=True, skipped_files=1)
                report()
                return result
            self._own_path(self.root)
            # state() deliberately supplies {} for normal first-run callers,
            # but cleanup must not interpret lost/corrupt retention metadata as
            # permission to remove an installer or a pending/rollback release.
            unavailable = object()
            try:
                self._own_path(self.state_path)
                state = read_json(self.state_path, unavailable)
            except (OSError, ValueError):
                state = unavailable

            def valid_record(record):
                return (record is None or
                        (isinstance(record, dict) and
                         _RELEASE.fullmatch(str(record.get("slot", "")))))

            valid_state = isinstance(state, dict)
            if valid_state:
                valid_state = all(valid_record(state.get(key))
                                  for key in ("active", "pending", "previous"))
                launched = state.get("launched")
                if launched is not None:
                    valid_state = (valid_state and isinstance(launched, dict)
                                   and all(valid_record(launched.get(key))
                                           for key in ("record", "previous")))
                valid_state = valid_state and all(
                    state.get(key) is None or
                    (isinstance(state[key], str) and _HASH.fullmatch(state[key]))
                    for key in ("prepared_apk_sha", "requested_apk_sha"))
            if not valid_state:
                result.update(skipped_files=1, state_unavailable=True)
                report()
                return result
            keep = {item["slot"] for key in ("active", "pending", "previous")
                    if isinstance((item := state.get(key)), dict) and _RELEASE.fullmatch(str(item.get("slot", "")))}
            launched = state.get("launched")
            if isinstance(launched, dict):
                keep.update(item["slot"] for key in ("record", "previous")
                            if isinstance((item := launched.get(key)), dict)
                            and _RELEASE.fullmatch(str(item.get("slot", ""))))
            keep.update(_PINNED_SLOTS.get(self._cache_key, ()))
            # Retain the exact installer being offered/used, not two arbitrary
            # most-recent packages forever. set_runtime clears these after the
            # actual installed package hash matches.
            keep_apks = {state[key] for key in ("prepared_apk_sha", "requested_apk_sha")
                         if isinstance(state.get(key), str) and _HASH.fullmatch(state[key])}
            protected = []
            for path in protected_paths:
                with contextlib.suppress(OSError, ValueError, TypeError):
                    protected.append(Path(path).resolve())
            runtime = state.get("runtime")
            if isinstance(runtime, dict) and runtime.get("source_path"):
                with contextlib.suppress(OSError, ValueError, TypeError):
                    protected.append(Path(runtime["source_path"]).resolve())
            candidates, empty_dirs = [], []
            cutoff = time.time() - 7 * 86400

            def allowed(path, *, include_children=True):
                try:
                    self._own_path(path)
                    resolved = path.resolve()
                    return not any(resolved == item or resolved.is_relative_to(item)
                                   or (include_children and item.is_relative_to(resolved))
                                   for item in protected)
                except (OSError, ValueError):
                    return False

            def add_file(path):
                if not allowed(path):
                    result["skipped_files"] += 1
                    return
                try:
                    if path.is_file():
                        info = path.stat()
                        candidates.append((path, info.st_size, info.st_mtime_ns, info.st_ino))
                except OSError:
                    result["skipped_files"] += 1

            def add_tree(folder):
                if not allowed(folder):
                    result["skipped_files"] += 1
                    return
                # Do not use recursive deletion: inspect/revalidate every entry
                # and leave unknown links/reparse points completely untouched.
                for current, dirs, files in os.walk(folder, followlinks=False):
                    current = Path(current)
                    dirs[:] = [name for name in dirs if allowed(current / name)]
                    empty_dirs.append(current)
                    for name in files:
                        add_file(current / name)

            releases = self.root / "releases"
            if releases.is_dir() and allowed(releases, include_children=False):
                for folder in releases.iterdir():
                    if folder.name in keep:
                        continue
                    if _RELEASE.fullmatch(folder.name):
                        add_tree(folder)
                    elif (re.fullmatch(r"\.stage-[A-Za-z0-9_-]{6,}", folder.name)
                          and allowed(folder) and (manual or folder.stat().st_mtime < cutoff)):
                        add_tree(folder)
            for name in ("downloads", "apk"):
                folder = self.root / name
                if not folder.is_dir() or not allowed(folder, include_children=False):
                    continue
                for path in folder.iterdir():
                    if not allowed(path) or not path.is_file():
                        continue
                    if name == "downloads" and re.fullmatch(r"[0-9a-f]{64}\.(wire|delta)", path.name):
                        add_file(path)
                    elif name == "apk" and re.fullmatch(r"[0-9a-f]{64}\.apk", path.name):
                        if path.stem not in keep_apks:
                            add_file(path)
                    elif (re.fullmatch(r"[0-9a-f]{64}\.part", path.name)
                          or re.fullmatch(r"\.jimi-update-[A-Za-z0-9_-]{6,}\.tmp", path.name)):
                        if manual or path.stat().st_mtime < cutoff:
                            add_file(path)
            result["total_bytes"] = sum(size for _, size, _, _ in candidates)
            report()
            for path, size, modified, inode in candidates:
                try:
                    if not allowed(path):
                        result["skipped_files"] += 1
                        continue
                    info = path.stat()
                    if (info.st_size, info.st_mtime_ns, info.st_ino) != (size, modified, inode):
                        result["skipped_files"] += 1
                        continue
                    path.unlink()
                    # Unlinking a hard link has not reclaimed its data while
                    # another link remains (possibly in a protected slot).
                    if info.st_nlink <= 1:
                        result["freed_bytes"] += size
                    result["deleted_files"] += 1
                except FileNotFoundError:
                    result["skipped_files"] += 1
                except OSError:
                    result["failed_files"] += 1
                finally:
                    result["processed_bytes"] += size
                    report()
            for folder in reversed(empty_dirs):
                if allowed(folder):
                    with contextlib.suppress(OSError):
                        folder.rmdir()
            return result
