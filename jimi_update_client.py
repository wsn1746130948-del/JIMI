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
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from jimi_update_protocol import (apk_inventory, apply_apk_delta, canonical_json,
                                  is_hot_path, sha256_file, verify_envelope)

MAX_MANIFEST = 2 * 1024 * 1024
MAX_FILE = 32 * 1024 * 1024
MAX_BUNDLE = 256 * 1024 * 1024
MAX_APK = 512 * 1024 * 1024
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_RELEASE = re.compile(r"[0-9a-f]{32}\Z")
_ARTIFACT = re.compile(r"/api/mobile_update/artifact/[0-9a-f]{32}/[A-Za-z0-9][A-Za-z0-9._-]{0,159}\Z")
_LOCKS: dict[str, threading.RLock] = {}
_LOCK_GUARD = threading.Lock()


class UpdateError(ValueError):
    pass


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
        raise UpdateError("更新文件大小或序号无效")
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
    if not isinstance(payload, dict) or payload.get("schema") != 1:
        raise UpdateError("更新协议不受支持")
    _number(payload.get("sequence"), 2**63 - 1, minimum=1)
    if type(payload.get("enabled")) is not bool:
        raise UpdateError("更新发布状态无效")
    if not payload["enabled"]:
        return payload
    if not _RELEASE.fullmatch(str(payload.get("release_id", ""))):
        raise UpdateError("更新批次无效")
    _hash(payload.get("native_id"))
    _file_descriptor(payload.get("apk"))
    _hash(payload["apk"].get("bundle_fingerprint"))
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
    deltas = payload.get("deltas", [])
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


class HybridUpdateClient:
    def __init__(self, storage_root, server_url, public_key, *, opener=None):
        self.root = Path(storage_root).resolve() / "jimi_updates"
        if self.root.is_symlink():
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
        with _LOCK_GUARD:
            self.lock = _LOCKS.setdefault(str(self.root.resolve()), threading.RLock())

    def state(self) -> dict:
        value = read_json(self.state_path, {})
        return value if isinstance(value, dict) else {}

    def _save(self, value):
        atomic_json(self.state_path, value)

    def _check_cancel(self):
        if self.cancel.is_set():
            raise UpdateError("更新已暂停，下次可继续")

    def _own_path(self, path):
        path = Path(path)
        try:
            path.relative_to(self.root)
        except ValueError:
            raise UpdateError("更新缓存不在私有更新目录内") from None
        if any(part.is_symlink() for part in [path, *path.parents] if part.is_relative_to(self.root)):
            raise UpdateError("更新缓存不允许符号链接")
        if not path.resolve().is_relative_to(self.root.resolve()):
            raise UpdateError("更新缓存路径无效")

    def _url(self, relative):
        if not _ARTIFACT.fullmatch(relative):
            raise UpdateError("更新下载地址无效")
        return self.server_url + relative

    def _open(self, request):
        response = self.opener(request, timeout=12)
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
        self._check_cancel()
        request = urllib.request.Request(self.server_url + "/api/mobile_update/manifest",
                                         headers={"Accept": "application/json"})
        try:
            with self._open(request) as response:
                if getattr(response, "status", 200) == 204:
                    return None
                raw = response.read(MAX_MANIFEST + 1)
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 204):
                return None
            raise UpdateError(f"更新服务器返回 {exc.code}") from exc
        if len(raw) > MAX_MANIFEST:
            raise UpdateError("更新描述过大")
        try:
            envelope = json.loads(raw)
            payload = validate_payload(verify_envelope(envelope, self.public_key))
        except (ValueError, KeyError, TypeError) as exc:
            raise UpdateError("更新签名或内容校验失败") from exc
        with self.lock:
            state = self.state()
            if payload["sequence"] < state.get("highest_sequence", 0):
                raise UpdateError("拒绝过期的更新发布")
            state["highest_sequence"] = payload["sequence"]
            if not payload["enabled"]:
                state.pop("pending", None)
            self._save(state)
        return envelope

    def set_runtime(self, apk_path):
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
                for key in ("active", "pending", "previous", "launched"):
                    state.pop(key, None)
            if state.get("requested_apk_sha") == runtime["sha256"]:
                state.pop("requested_apk_sha", None)
                state["notice"] = "updated"
            state["runtime"] = runtime
            self._save(state)
        return runtime

    def is_current(self, payload):
        state = self.state()
        runtime = state.get("runtime", {})
        if runtime.get("sha256") == payload["apk"]["sha256"]:
            return True
        active = state.get("active") or {}
        hot = payload.get("hot")
        if (hot and runtime.get("native_id") == payload["native_id"] and
                runtime.get("bundle_fingerprint") == hot["id"]):
            return True
        return bool(hot and runtime.get("native_id") == payload["native_id"] and
                    active.get("hot_id") == hot["id"] and
                    active.get("base_sha256") == runtime.get("sha256") and
                    self.verify_slot(active))

    def can_hot_update(self, payload):
        runtime = self.state().get("runtime", {})
        return bool(payload.get("hot") and runtime.get("native_id") == payload.get("native_id")
                    and self._inventory and self._inventory.get("files"))

    def verify_slot(self, record):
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
            destination.touch()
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
        payload = validate_payload(verify_envelope(envelope, self.public_key))
        if not self.can_hot_update(payload):
            raise UpdateError("此更新需要安装APK")
        if payload["hot"]["id"] in self.state().get("failed_hot_ids", []):
            raise UpdateError("此局部更新上次启动失败，等待修复版本")
        release = payload["release_id"]
        runtime = self.state()["runtime"]
        record = {"slot": release, "hot_id": payload["hot"]["id"],
                  "native_id": payload["native_id"], "base_sha256": runtime["sha256"]}
        with self.lock:
            if payload["sequence"] < self.state().get("highest_sequence", 0):
                raise UpdateError("拒绝过期的更新发布")
            if self.verify_slot(record):
                state = self.state()
                state["pending"] = record
                self._save(state)
                return record
        releases = self.root / "releases"
        self._own_path(releases)
        releases.mkdir(exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix=".stage-", dir=releases))
        try:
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
            with self.lock:
                current = self.state()
                if payload["sequence"] < current.get("highest_sequence", 0):
                    raise UpdateError("此更新已被新的发布替代")
                self._check_cancel()
                destination = releases / release
                if destination.exists():
                    # Only our validated update slot, never user data, is replaced.
                    if destination.is_symlink():
                        raise UpdateError("局部更新缓存无效")
                    shutil.rmtree(destination)
                os.replace(temporary, destination)
                state = self.state()
                if state.get("runtime", {}).get("sha256") != runtime["sha256"]:
                    raise UpdateError("应用安装版本已改变，请重新检查")
                state["pending"] = record
                state["highest_sequence"] = max(payload["sequence"], state.get("highest_sequence", 0))
                self._save(state)
            self.prune_cache()
            return record
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)

    def prepare_apk(self, envelope, progress=None):
        payload = validate_payload(verify_envelope(envelope, self.public_key))
        if not payload["enabled"]:
            raise UpdateError("更新已经撤下")
        if payload["sequence"] < self.state().get("highest_sequence", 0):
            raise UpdateError("拒绝过期的更新发布")
        runtime = self.state().get("runtime", {})
        output = self.root / "apk" / (payload["apk"]["sha256"] + ".apk")
        self._own_path(output)
        if output.is_file() and sha256_file(output) == payload["apk"]["sha256"]:
            return output
        for delta in payload.get("deltas", []):
            if delta["from_sha256"] != runtime.get("sha256") or delta["size"] >= payload["apk"]["size"]:
                continue
            try:
                source = Path(runtime["source_path"])
                if sha256_file(source) != delta["from_sha256"]:
                    break
                patch = self._download(delta, self.root / "downloads" / (delta["sha256"] + ".delta"), progress)
                self._check_cancel()
                apply_apk_delta(source, patch, output, expected_sha256=payload["apk"]["sha256"])
                if output.stat().st_size != payload["apk"]["size"]:
                    raise UpdateError("差分还原大小不一致")
                if payload["sequence"] < self.state().get("highest_sequence", 0):
                    raise UpdateError("下载期间更新发布已改变")
                return output
            except (OSError, ValueError, urllib.error.URLError):
                self._check_cancel()
                break  # Corrupt/missing patch -> verified full APK, never a partial install.
        result = self._download(payload["apk"], output, progress)
        if payload["sequence"] < self.state().get("highest_sequence", 0):
            raise UpdateError("下载期间更新发布已改变")
        return result

    def record_install_request(self, expected_hash):
        with self.lock:
            state = self.state()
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
        """Delete only engine-owned complete caches; keep both rollback snapshots."""
        with self.lock:
            state = self.state()
            keep = {item["slot"] for key in ("active", "pending", "previous")
                    if isinstance((item := state.get(key)), dict) and _RELEASE.fullmatch(str(item.get("slot", "")))}
            releases = self.root / "releases"
            if releases.is_dir() and not releases.is_symlink():
                for folder in releases.iterdir():
                    if (folder.is_dir() and not folder.is_symlink() and
                            _RELEASE.fullmatch(folder.name) and folder.name not in keep):
                        with contextlib.suppress(OSError):
                            shutil.rmtree(folder)
            downloads = self.root / "downloads"
            if downloads.is_dir() and not downloads.is_symlink():
                for path in downloads.iterdir():
                    if (not path.is_symlink() and path.is_file() and
                            re.fullmatch(r"[0-9a-f]{64}\.(wire|delta)", path.name)):
                        with contextlib.suppress(OSError):
                            path.unlink()
            apk_dir = self.root / "apk"
            if apk_dir.is_dir() and not apk_dir.is_symlink():
                apks = [path for path in apk_dir.iterdir() if not path.is_symlink() and path.is_file()
                        and re.fullmatch(r"[0-9a-f]{64}\.apk", path.name)]
                apks.sort(key=lambda path: path.stat().st_mtime_ns, reverse=True)
                for path in apks[2:]:
                    with contextlib.suppress(OSError):
                        path.unlink()
                for path in apk_dir.iterdir():
                    if (path.is_file() and not path.is_symlink() and
                            re.fullmatch(r"[0-9a-f]{64}\.part", path.name) and
                            time.time() - path.stat().st_mtime > 7 * 86400):
                        with contextlib.suppress(OSError):
                            path.unlink()
