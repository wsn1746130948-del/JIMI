# 账号隔离的签名 HTML 功能库，负责目录验证、下载、安装回滚和离线打开校验。
# 功能包是静态网页资源；下载与解包在工作线程完成，调用者负责把进度切回 UI 线程。

"""Account-scoped, signed HTML functions. No downloaded Python/native code."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import urllib.request
import zipfile

from jimi_functions_protocol import inspect_package, validate_catalog
from jimi_update_client import _SameOriginRedirect, atomic_json, read_json
from jimi_update_protocol import verify_envelope


class FunctionLibrary:
    def __init__(self, storage, scope, server, public_key, *, opener=None):
        # 根目录绑定 scope；重入锁允许 installed、remove 等接口在同一事务中调用内部查询。
        if not re.fullmatch(r"[a-f0-9]{64}", scope):
            raise ValueError("功能库账号标识无效")
        self.root = Path(storage).resolve() / "function_library" / scope
        self.server, self.public_key = server.rstrip("/"), public_key
        self.opener = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _SameOriginRedirect())
        self.lock = threading.RLock()
        self.state = read_json(self.root / "state.json", {}) or {}
        if not isinstance(self.state, dict):
            self.state = {}
        self.state = {"installed": self.state.get("installed", {}), "order": self.state.get("order", []),
                      "hidden": self.state.get("hidden", [])}
        if not isinstance(self.state["installed"], dict) or not isinstance(self.state["order"], list):
            self.state = {"installed": {}, "order": [], "hidden": []}
        if not isinstance(self.state["hidden"], list):
            self.state["hidden"] = []
        self._validated_installed = None
        self.catalog = []
        self.envelope = read_json(self.root / "catalog.json")
        if self.envelope is not None:
            try:
                self.catalog = self.verify_catalog(self.envelope)
            except (ValueError, TypeError, KeyError):
                self.envelope = None

    def verify_catalog(self, envelope):
        # 目录必须通过发布公钥验签和协议校验；本地缓存或安装收据也走同一条信任链。
        if self.public_key is None:
            raise ValueError("本机缺少功能签名公钥，请更新 JIMI")
        return validate_catalog(verify_envelope(envelope, self.public_key))["items"]

    def apply_catalog(self, envelope):
        rows = self.verify_catalog(envelope)
        with self.lock:
            atomic_json(self.root / "catalog.json", envelope)
            self.envelope, self.catalog = envelope, rows

    def _installed(self):
        # 用每个包的签名收据重建可见安装索引；缓存仅在安装映射改变后失效，排序不触发重复验签。
        if self._validated_installed is not None:
            return self._validated_installed
        result = {}
        for identifier, digest in self.state["installed"].items():
            try:
                receipt = read_json(self._package(digest) / ".jimi-receipt")
                rows = self.verify_catalog(receipt)
                row = next(r for r in rows if r["id"] == identifier and r["sha256"] == digest)
                result[identifier] = row
            except (ValueError, TypeError, KeyError, StopIteration):
                continue
        self._validated_installed = result
        return result

    def installed(self, *, include_hidden=False):
        with self.lock:
            rows = self._installed()
            order = list(dict.fromkeys(x for x in self.state["order"] if isinstance(x, str) and x in rows))
            order.extend(x for x in rows if x not in order)
            return [dict(rows[x], icon=str(self._package(rows[x]["sha256"]) / rows[x]["icon"])
                         if rows[x].get("icon") else "") for x in order
                    if include_hidden or x not in self.state["hidden"]]

    def _package(self, digest):
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("功能包标识无效")
        path = self.root / "packages" / digest
        if not path.resolve().is_relative_to(self.root.resolve()):
            raise ValueError("功能目录无效")
        return path

    def cover_source(self, row):
        """Prefer the signed, installed image; catalog-only covers use the publisher."""
        if not row.get("icon"):
            return ""
        directory = self._package(row["sha256"])
        with self.lock:
            installed = self._installed().get(row["id"])
            if installed and installed["sha256"] == row["sha256"] and installed.get("icon"):
                image = directory / installed["icon"]
                if (image.is_file() and not image.is_symlink()
                        and image.resolve().is_relative_to(directory.resolve())):
                    return str(image)
        return f'{self.server}/api/functions/cover/{row["sha256"]}'

    def _save(self, state):
        # 此处的对象身份同时服务两层缓存。替换整个 state 使 Functions.rows 刷新，
        # 替换 installed 字典才要求重新验收据。安装或卸载时必须构造新映射，
        # 只调整排列时可以复用旧映射，避免拖动一次就重新核验全部功能。
        atomic_json(self.root / "state.json", state)
        if state["installed"] is not self.state["installed"]:
            self._validated_installed = None
        self.state = state

    def reorder(self, order):
        # 只接受当前可见功能集合的完整排列，避免旧拖动事件丢失新下载项目。
        with self.lock:
            current = {row["id"] for row in self.installed()}
            if (not isinstance(order, list) or any(not isinstance(x, str) for x in order)
                    or len(order) != len(current) or set(order) != current):
                raise ValueError("功能顺序已变化，请重新整理")
            self._save({**self.state, "order": order})

    def add(self, identifier):
        with self.lock:
            if identifier not in self._installed():
                raise ValueError("请先下载功能")
            self._save({**self.state, "order": [x for x in self.state["order"] if x != identifier] + [identifier],
                        "hidden": [x for x in self.state["hidden"] if x != identifier]})

    def remove(self, identifier, *, uninstall=False):
        # 隐藏与卸载分别更新持久化状态；只有显式卸载才删除包目录。
        with self.lock:
            records = dict(self.state["installed"])
            saved = records.get(identifier)
            if uninstall:
                records.pop(identifier, None)
            hidden = [x for x in self.state["hidden"] if x != identifier]
            if not uninstall and saved:
                hidden.append(identifier)
            self._save({"installed": records, "order": [x for x in self.state["order"] if x != identifier],
                        "hidden": hidden})
            if uninstall and saved:
                self._delete_package(saved)

    def _delete_package(self, digest):
        path = self._package(digest)
        if path.exists():
            shutil.rmtree(path)

    def install(self, identifier, progress=lambda done, total: None):
        # Keep one complete catalog proof for offline verification and opening.
        # 下载冻结目录快照，严格核对字节数、摘要与清单；发布变化时放弃安装，替换失败时恢复旧目录。
        with self.lock:
            envelope = self.envelope
            if envelope is None:
                raise ValueError("请先联网刷新功能列表")
            row = next((r for r in self.catalog if r["id"] == identifier), None)
            if row is None:
                raise ValueError("该功能已下架，请刷新列表")
            row = dict(row)
        parent = self.root / "packages"
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".install-", dir=parent) as scratch:
            temporary = Path(scratch)
            archive = temporary / "package.zip"
            request = urllib.request.Request(self.server + row["url"], headers={"Cache-Control": "no-cache"})
            digest, size = hashlib.sha256(), 0
            with self.opener.open(request, timeout=20) as response, archive.open("wb") as output:
                while chunk := response.read(64 * 1024):
                    size += len(chunk)
                    if size > row["size"]:
                        raise ValueError("功能包大小不匹配")
                    digest.update(chunk)
                    output.write(chunk)
                    progress(size, row["size"])
            if size != row["size"] or digest.hexdigest() != row["sha256"]:
                raise ValueError("功能包校验失败，请重试")
            manifest = inspect_package(archive)
            if any(manifest.get(k) != row.get(k) for k in (
                    "id", "name", "version", "entry", "icon", "description", "sdk_version", "permissions")):
                raise ValueError("功能包与发布信息不一致")
            content = temporary / "content"
            content.mkdir()
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(content)
            # 保留原包和签名目录有各自的用途。前者供 opening 逐文件核对解包结果，
            # 后者把摘要关联到发布时获签的条目。离线启动依赖两者，清理缓存时要保留。
            shutil.move(str(archive), str(content / ".verified-package.zip"))
            atomic_json(content / ".jimi-receipt", envelope)
            with self.lock:
                if not any(r["id"] == identifier and r["sha256"] == row["sha256"] for r in self.catalog):
                    raise ValueError("发布版本已变化，请重新下载")
                destination = self._package(row["sha256"])
                previous = self.state["installed"].get(identifier)
                records = {**self.state["installed"], identifier: row["sha256"]}
                order = list(self.state["order"])
                if identifier not in order:
                    order.append(identifier)
                old = temporary / "previous"
                if destination.exists():
                    os.replace(destination, old)
                try:
                    os.replace(content, destination)
                    self._save({"installed": records, "order": order,
                                "hidden": [x for x in self.state["hidden"] if x != identifier]})
                except OSError:
                    if destination.exists():
                        os.replace(destination, content)
                    if old.exists():
                        os.replace(old, destination)
                    raise
                if previous and previous != row["sha256"]:
                    self._delete_package(previous)
        progress(row["size"], row["size"])

    def opening(self, identifier):
        # 离线运行前重新验证归档摘要、解包文件内容和路径边界；未知文件或符号链接会阻止原生 WebView 打开。
        with self.lock:
            row = self._installed().get(identifier)
            if row is None:
                raise ValueError("该功能尚未安装")
            directory = self._package(row["sha256"])
            archive = directory / ".verified-package.zip"
            if (not archive.is_file() or archive.stat().st_size != row["size"]
                    or hashlib.sha256(archive.read_bytes()).hexdigest() != row["sha256"]):
                raise ValueError("功能文件不完整，请重新下载安装")
            manifest = inspect_package(archive)
            if any(manifest.get(key) != row.get(key) for key in manifest):
                raise ValueError("功能包权限或说明与签名发布信息不一致，请重新下载")
            # The zip is the signed source. Check extracted resources before a
            # native WebView is allowed to run HTML and JavaScript offline.
            with zipfile.ZipFile(archive) as bundle:
                allowed = {".verified-package.zip", ".jimi-receipt"}
                for member in bundle.infolist():
                    if member.is_dir():
                        continue
                    allowed.add(member.filename)
                    path = directory / member.filename
                    if not path.resolve().is_relative_to(directory.resolve()) or not path.is_file() or path.is_symlink():
                        raise ValueError("功能文件不完整，请重新下载安装")
                    if path.stat().st_size != member.file_size or path.read_bytes() != bundle.read(member):
                        raise ValueError("功能文件已改变，请重新下载安装")
                for path in directory.rglob("*"):
                    if path.is_symlink() or (path.is_file() and path.relative_to(directory).as_posix() not in allowed):
                        raise ValueError("功能目录内有未知文件，请重新下载安装")
            return {"root": str(directory), "entry": row["entry"], "name": row["name"],
                    "id": row["id"], "version": row["version"], "sha256": row["sha256"],
                    "sdk_version": row["sdk_version"], "permissions": list(row["permissions"])}
