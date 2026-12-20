"""Signed, immutable mobile update publication; importing this module starts no server."""

import base64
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
import uuid
import urllib.request
from urllib.parse import urlsplit
from datetime import datetime, timezone

from jimi_update_protocol import (
    CURRENT_CHALLENGE_HEADER, MAX_APK_SIZE, apk_inventory, canonical_json, create_apk_delta,
    current_proof_payload, key_id, sha256_file, verify_envelope,
)


class UpdatePublicationError(ValueError):
    """A safe, administrator-facing publication/configuration error."""


# 发布目录只暴露 state 登记且清单签名授权的文件；服务端私钥位于下载根目录之外。
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()
_RELEASE_ID = re.compile(r"[0-9a-f]{32}\Z")
_FILENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,159}\Z")
_MAX_BASES = 8  # Also understood by the original schema-1 phone validator.


def _next_sequence(previous):
    # 序号为旧客户端及发布历史保留；当前客户端主要以带挑战的当前批次确认撤回/替换。
    # Phones remember the highest signed sequence even after moving to a new
    # server. Epoch milliseconds also advance on a fresh/restored data folder.
    # The persisted floor covers simultaneous publications and clock rollback.
    sequence = max(previous + 1, time.time_ns() // 1_000_000)
    if sequence > 2**63 - 1:
        raise UpdatePublicationError("更新发布序号超出手机支持范围，请检查 hybrid/state.json 和服务器时钟。")
    return sequence


def _atomic_json(path, value):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(canonical_json(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def _public_numbers(value):
    if not isinstance(value, dict):
        raise UpdatePublicationError("更新公钥配置无效，请恢复 jimi_update_trust.json。")
    # Accept the minimal public-key file and its explicitly named wrapper.
    value = value.get("public_key", value)
    try:
        modulus = int(str(value["n"]), 16)
        exponent = int(value["e"])
        if modulus.bit_length() < 2048 or exponent != 65537:
            raise ValueError("unsupported RSA key")
        return {"n": format(modulus, "x"), "e": exponent}
    except (KeyError, TypeError, ValueError):
        raise UpdatePublicationError("更新公钥配置无效，请恢复 jimi_update_trust.json。") from None


class HybridPublisher:
    """Keep full APKs, signed snapshots and worthwhile patches in release directories.

    ``root`` is the existing UPDATE_DIR. Only state-registered releases and signed
    artifact names can be served. The private key must remain outside this root.
    """

    def __init__(self, root, private_key_path=None, public_key=None, *, portable=False):
        self.root = Path(root).resolve()
        self.directory = self.root / "hybrid"
        self.state_path = self.directory / "state.json"
        self.portable = bool(portable)
        configured_path = Path(
            private_key_path or os.environ.get("JIMI_UPDATE_SIGNING_KEY")
            or (self.root.parent / "update-signing-private.pem")
        )
        if self.portable and not configured_path.is_absolute():
            configured_path = self.root.parent / configured_path
        self._configured_private_key_path = configured_path.resolve()
        self.private_key_path = (
            self.root.parent / "update-signing-private.pem"
            if self.portable else self._configured_private_key_path
        )
        self._public_key = _public_numbers(public_key) if public_key is not None else None
        self._proof_key = None
        with _LOCKS_GUARD:
            self._lock = _LOCKS.setdefault(str(self.directory), threading.RLock())

    def _trust(self):
        if self._public_key is not None:
            return self._public_key
        try:
            with (self.root.parent / "jimi_update_trust.json").open("r", encoding="utf-8") as stream:
                return _public_numbers(json.load(stream))
        except (OSError, json.JSONDecodeError):
            raise UpdatePublicationError(
                "缺少固定更新公钥 jimi_update_trust.json，请使用与手机安装包相同的公钥配置。"
            ) from None

    # 换电脑或替换服务端 EXE 都要沿用手机已经信任的发布身份。入口在服务启动时校验它，
    # 若已有本地私钥，以本地为准。排查发布失败先核对原数据目录、签名文件和客户端信任配置。
    def prepare_portable_signing_identity(self):
        """Validate the original identity and retain it beside the server EXE.

        Startup callers may report a configuration error without stopping chat.
        No key is generated, no public trust is changed, and an existing local
        private key is never replaced by a configured path from another PC.
        """
        self._signing_key()
        return {"private_key_path": str(self.private_key_path), "key_id": key_id(self._trust())}

    def _signing_key(self, *, retain_portable=True):
        if self.portable:
            if self.private_key_path.is_symlink():
                raise UpdatePublicationError(
                    "服务端目录中的签名私钥不能使用外部文件链接，请放入原私钥文件以便整目录迁移。"
                )
            if retain_portable and not self.private_key_path.exists():
                private_key = self._load_signing_key(self._configured_private_key_path)
                self._retain_portable_private_key(private_key)
        return self._load_signing_key(self.private_key_path)

    def _retain_portable_private_key(self, private_key):
        """Atomic, exclusive creation; never overwrite even during two starts."""
        from cryptography.hazmat.primitives import serialization
        encoded = private_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        temporary = None
        try:
            fd, temporary = tempfile.mkstemp(
                prefix=".jimi-signing-", suffix=".tmp", dir=self.root.parent,
            )
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            if os.name == "nt":
                # Windows rename is exclusive; replace would silently rotate a
                # concurrently restored administrator key and is forbidden.
                try:
                    os.rename(temporary, self.private_key_path)
                except FileExistsError:
                    pass
            else:
                try:
                    os.link(temporary, self.private_key_path)
                except FileExistsError:
                    pass
        except OSError:
            raise UpdatePublicationError(
                "无法将原更新私钥保存到服务端目录，请检查目录写入权限；没有更换签名密钥。"
            ) from None
        finally:
            if temporary is not None and os.path.exists(temporary):
                os.remove(temporary)

    def _load_signing_key(self, path):
        # 每次加载都确认私钥位置及公私钥匹配；配置缺失时失败关闭，绝不自动轮换手机信任根。
        path = path.resolve()
        try:
            path.relative_to(self.root)
        except ValueError:
            pass
        else:
            raise UpdatePublicationError("签名私钥必须放在 updates 下载目录之外。")
        try:
            from cryptography.exceptions import UnsupportedAlgorithm
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import rsa
        except ImportError:
            raise UpdatePublicationError(
                "服务端缺少签名依赖，请安装 requirements-server.txt 中的 cryptography。"
            ) from None
        try:
            private_key = serialization.load_pem_private_key(
                path.read_bytes(), password=None
            )
        except (OSError, ValueError, TypeError, UnsupportedAlgorithm):
            raise UpdatePublicationError(
                "未找到可用的更新签名私钥。请将与 jimi_update_trust.json 匹配的私钥复制到 "
                "update-signing-private.pem，或配置 JIMI_UPDATE_SIGNING_KEY 指向私钥；"
                "不要生成另一把密钥替换手机已固定的公钥。"
            ) from None
        if not isinstance(private_key, rsa.RSAPrivateKey) or private_key.key_size < 2048:
            raise UpdatePublicationError("更新签名私钥必须是至少 2048 位的 RSA 私钥。")
        numbers = private_key.public_key().public_numbers()
        if {"n": format(numbers.n, "x"), "e": numbers.e} != self._trust():
            raise UpdatePublicationError("更新私钥与手机固定公钥不匹配，请配置原来的 matching 签名私钥。")
        return private_key

    @contextlib.contextmanager
    def _publication_lock(self):
        # 同目录先用线程锁，再用系统文件锁串行化发布/撤回，防止两进程同时推进 current 指针。
        self.directory.mkdir(parents=True, exist_ok=True)
        with self._lock, (self.directory / ".publish.lock").open("a+b") as lock_file:
            if os.name == "nt":
                import msvcrt
                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()
                deadline = time.monotonic() + 60
                while True:
                    try:
                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise UpdatePublicationError("另一个更新发布仍在处理中，请稍后重试。") from None
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_file, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file, fcntl.LOCK_UN)

    def _state(self):
        if not self.state_path.exists():
            return {"sequence": 0, "current": "", "releases": [], "bases": [], "revoked": []}
        try:
            with self.state_path.open("r", encoding="utf-8") as stream:
                state = json.load(stream)
            if (not isinstance(state, dict) or type(state.get("sequence")) is not int
                    or state["sequence"] < 0
                    or not all(isinstance(state.get(name), list)
                               and all(isinstance(item, str) and _RELEASE_ID.fullmatch(item)
                                       for item in state[name])
                               for name in ("releases", "bases", "revoked"))
                    or (state.get("current") and state["current"] not in state["releases"])):
                raise ValueError("invalid state")
            return state
        except (OSError, ValueError, TypeError):
            raise UpdatePublicationError("更新发布状态损坏，请恢复 hybrid/state.json 后再发布。") from None

    def _read_release(self, release_id):
        if not isinstance(release_id, str) or not _RELEASE_ID.fullmatch(release_id):
            raise ValueError("invalid release ID")
        release_dir = self.directory / release_id
        if release_dir.is_symlink() or release_dir.resolve().parent != self.directory.resolve():
            raise ValueError("invalid release directory")
        with (release_dir / "manifest.json").open("r", encoding="utf-8") as stream:
            envelope = json.load(stream)
        payload = verify_envelope(envelope, self._trust())
        if payload["release_id"] != release_id:
            raise ValueError("release ID does not match directory")
        return envelope

    def _base_releases(self, state, newest=None):
        # 热更新不改变 Android 中的 APK：除近期版本，还保留原生谱系的早期基包以提高差分命中。
        """Recent APKs plus the installed anchor of each recent native lineage.

        A hot update changes Python files, not Android's installed APK. Keeping
        only the last few publications silently loses the user's real baseline.
        Existing releases are immutable; walk their signed metadata to migrate
        old three-base states without copying or downloading any APK.
        """
        records, seen, native_order, anchors = [], set(), [], {}

        def retain(record):
            payload = record[1]
            digest = payload["apk"]["sha256"]
            if digest in seen:
                return
            seen.add(digest)
            # A release can describe thousands of files. Keep only enough
            # recent candidates and lineage anchors, not every full manifest.
            if len(records) < _MAX_BASES:
                records.append(record)
            native = payload["native_id"]
            if native not in native_order and len(native_order) < 4:
                native_order.append(native)
            if native in native_order:
                # Traversal is newest first, so the last match is the oldest
                # unique APK of each recent native lineage, as before.
                anchors[native] = record

        if newest is not None:
            retain(newest)
        for release_id in reversed(state["releases"]):
            payload = self._read_release(release_id)["payload"]
            if not payload.get("enabled") or not payload.get("apk"):
                continue
            retain((release_id, payload))
        if not records:
            return []
        # Reserve at most half the slots for native-lineage anchors; remaining
        # slots cover the latest APKs installed directly by users.
        chosen = [records[0]]
        chosen_ids = {records[0][0]}
        for item in [anchors[native] for native in native_order] + records[1:]:
            if item[0] not in chosen_ids:
                chosen.append(item)
                chosen_ids.add(item[0])
            if len(chosen) == _MAX_BASES:
                break
        return chosen

    @staticmethod
    def _url(release_id, filename):
        return f"/api/mobile_update/artifact/{release_id}/{filename}"

    def latest_manifest(self):
        """Return an anchored, verified descriptor, or None after withdrawal."""
        with self._lock:
            state = self._state()
            if not state["current"] or state["current"] in state["revoked"]:
                return None
            return self._read_release(state["current"])

    def current_manifest_with_proof(self, nonce):
        # 挑战签名把此次请求与当前清单绑定；只按私钥文件身份缓存密钥，文件改变后重新验证。
        with self._lock:
            envelope = self.latest_manifest()
            payload = current_proof_payload(nonce, envelope)
            if self.portable and self.private_key_path.is_symlink():
                raise UpdatePublicationError("服务端目录中的签名私钥不能使用外部文件链接。")
            stat = self.private_key_path.stat()
            identity = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size,
                        key_id(self._trust()))
            if self._proof_key is None or self._proof_key[0] != identity:
                self._proof_key = (identity, self._signing_key(retain_portable=False))
            return {"manifest": envelope, "proof": self._sign(payload, self._proof_key[1])}

    def artifact_path(self, release_id, filename):
        # 用户传入的路径只作索引，必须同时通过格式、发布状态、签名清单和实际文件归属检查。
        """Resolve only an immutable file explicitly listed by a signed manifest."""
        if (not isinstance(filename, str) or not _FILENAME.fullmatch(filename)
                or ".." in filename or not _RELEASE_ID.fullmatch(str(release_id))):
            return None
        try:
            state = self._state()
            if release_id not in state["releases"] or release_id in state["revoked"]:
                return None
            payload = self._read_release(release_id)["payload"]
            if not payload.get("enabled"):
                return None
            # 清单同时列出可下载文件的白名单。新增一种分发格式需同步修改这里、发布时生成的字段
            # 以及 jimi_update_protocol 校验，否则可能出现清单下载成功、其中一个资源却返回 404。
            candidates = ([payload["apk"]] + list(payload.get("deltas", []))
                          + list(payload.get("deltas_v2", [])))
            if payload.get("apk_gzip"):
                candidates.append(payload["apk_gzip"])
            if payload.get("hot"):
                candidates += payload["hot"]["files"]
            expected_url = self._url(release_id, filename)
            if not any(item.get("url") == expected_url for item in candidates):
                return None
            candidate = self.directory / release_id / filename
            if (candidate.is_symlink() or not candidate.is_file()
                    or candidate.resolve().parent != (self.directory / release_id).resolve()):
                return None
            return candidate
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _sign(self, payload, private_key):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
        envelope = {"key_id": key_id(self._trust()), "payload": payload,
                    "signature": base64.b64encode(private_key.sign(
                        canonical_json(payload), padding.PKCS1v15(), hashes.SHA256()
                    )).decode("ascii")}
        verify_envelope(envelope, self._trust())
        return envelope

    def attest_remote_tls_identity(self, certificate_der):
        """Attest the running admin TLS certificate, without creating or replacing any key."""
        issued_at = int(time.time())
        payload = {"schema": 1, "purpose": "jimi.remote-control.tls-identity.v1",
                   "certificate_sha256": hashlib.sha256(certificate_der).hexdigest(),
                   "issued_at": issued_at, "expires_at": issued_at + 86400}
        return self._sign(payload, self._signing_key(retain_portable=False))

    def withdraw(self, commit_callback=None, *, legacy_fallback=False):
        # 撤回也是一条签名发布；先准备目录，再同步旧渠道记录，最后原子切换状态，异常尝试回滚。
        """Publish a signed cancellation or authorize an explicit external update."""
        with self._publication_lock():
            state = self._state()
            if state["current"] or (legacy_fallback and commit_callback is not None):
                current = self._read_release(state["current"]) if state["current"] else None
                previous = current["payload"] if current else {}
                if (current and not previous.get("enabled")
                        and bool(previous.get("legacy_fallback")) == bool(legacy_fallback)):
                    if commit_callback is not None:
                        commit_callback(current, None)
                    return current
                private_key = self._signing_key()
                release_id = uuid.uuid4().hex
                payload = {
                    "schema": 1, "release_id": release_id, "sequence": _next_sequence(state["sequence"]),
                    "published_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "display_version": previous.get("display_version", ""), "notes": "当前手机更新已撤回",
                    "native_id": previous.get("native_id", ""), "apk": None,
                    "hot": None, "deltas": [], "enabled": False,
                    "legacy_fallback": bool(legacy_fallback),
                }
                envelope = self._sign(payload, private_key)
                stage = Path(tempfile.mkdtemp(prefix=".staging-", dir=self.directory))
                final_directory = self.directory / release_id
                committed = False
                rollback = None
                try:
                    _atomic_json(stage / "manifest.json", envelope)
                    os.replace(stage, final_directory)
                    if commit_callback is not None:
                        rollback = commit_callback(envelope, None)
                    revoked = state["revoked"]
                    if state["current"] and state["current"] not in revoked:
                        revoked = revoked + [state["current"]]
                    next_state = dict(state, sequence=payload["sequence"], current=release_id,
                                      releases=state["releases"] + [release_id], revoked=revoked)
                    _atomic_json(self.state_path, next_state)
                    committed = True
                    return envelope
                except Exception:
                    if callable(rollback):
                        rollback()
                    raise
                finally:
                    if stage.exists():
                        shutil.rmtree(stage)
                    if not committed and final_directory.exists():
                        shutil.rmtree(final_directory)
            elif commit_callback is not None:
                commit_callback(None, None)

    @contextlib.contextmanager
    def download_apk(self, url):
        """Stage an administrator's URL for the same signed publication as an upload."""
        def valid_url(value):
            parsed = urlsplit(value)
            return (parsed.scheme in ("http", "https") and parsed.hostname
                    and not parsed.username and not parsed.password and not any(c.isspace() for c in value))
        if not isinstance(url, str) or not valid_url(url):
            raise UpdatePublicationError("请填写有效的 HTTP 或 HTTPS APK 地址。")
        self.directory.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".remote-apk-", suffix=".apk", dir=self.directory)
        path = Path(name)
        try:
            with os.fdopen(fd, "wb") as output:
                request = urllib.request.Request(url, headers={"Accept-Encoding": "identity"})
                with urllib.request.urlopen(request, timeout=20) as response:
                    if not valid_url(response.geturl()) or response.status != 200:
                        raise UpdatePublicationError("更新地址未返回完整 APK 文件。")
                    length = response.headers.get("Content-Length")
                    expected = int(length) if length is not None else None
                    if expected is not None and not 0 < expected <= MAX_APK_SIZE:
                        raise UpdatePublicationError("更新文件大小超出限制。")
                    total, deadline = 0, time.monotonic() + 600
                    while chunk := response.read(256 * 1024):
                        total += len(chunk)
                        if total > MAX_APK_SIZE or time.monotonic() > deadline:
                            raise UpdatePublicationError("更新下载超出大小或时间限制。")
                        output.write(chunk)
                    if not total or expected is not None and total != expected:
                        raise UpdatePublicationError("更新文件未完整下载，请稍后重试。")
            yield path
        except UpdatePublicationError:
            raise
        except (OSError, ValueError) as error:
            raise UpdatePublicationError("无法下载或分析更新地址，请检查文件链接后重试。") from error
        finally:
            path.unlink(missing_ok=True)

    def publish(self, apk_path, display_version, notes="", allow_hot=True, commit_callback=None):
        # 在隔离暂存目录分析 APK、生成完整快照/差分并签名；只有最终 state 提交后才可对外下载。
        # display_version 仅供展示，兼容性由 native_id 和物理 APK 哈希决定，不按版本文字猜测。
        if not str(display_version).strip():
            raise UpdatePublicationError("展示版本不能为空。")
        private_key = self._signing_key()
        source = Path(apk_path)
        if not source.is_file() or source.suffix.lower() != ".apk":
            raise UpdatePublicationError("手机自动发布需要选择新版 .apk 文件。")
        with self._publication_lock():
            state = self._state()
            release_id = uuid.uuid4().hex
            stage = Path(tempfile.mkdtemp(prefix=".staging-", dir=self.directory))
            final_directory = self.directory / release_id
            committed = False
            rollback = None
            try:
                filename = f"mobile-{release_id}.apk"
                apk_path = stage / filename
                shutil.copyfile(source, apk_path)
                # 一次发布可能包含完整 APK、传输压缩包、热更新文件和基于旧 APK 的差分。它们共享
                # 同一份 APK 快照。display_version 供人阅读，release_id 区分两次发布，不能只按版本名判重。
                inventory = apk_inventory(apk_path)
                apk_item = {name: inventory[name] for name in ("sha256", "size", "bundle_fingerprint")}
                apk_item["url"] = self._url(release_id, filename)
                # Compress transport bytes, preserving the exact signed APK after extraction.
                compressed_path = stage / "install.apk.gz"
                with apk_path.open("rb") as original, compressed_path.open("wb") as wire:
                    with gzip.GzipFile(filename="", mode="wb", fileobj=wire, compresslevel=9, mtime=0) as compressed:
                        shutil.copyfileobj(original, compressed, 256 * 1024)
                apk_gzip = None
                if compressed_path.stat().st_size < inventory["size"] * 0.95:
                    apk_gzip = {"url": self._url(release_id, compressed_path.name),
                                "sha256": sha256_file(compressed_path), "size": compressed_path.stat().st_size,
                                "output_sha256": inventory["sha256"], "output_size": inventory["size"]}
                else:
                    compressed_path.unlink()
                hot = None
                files = inventory.get("files", {})
                entry = next((name for name in ("jimitalk_phone.py", "jimitalk_phone.pyc")
                              if name in files), None)
                # A complete snapshot belongs to the target runtime, not the
                # last server publication. First publications and returning
                # native lineages can serve compatible phones too. The phone
                # must still match its physically installed native_id before
                # staging any of these authenticated files.
                if allow_hot and files and entry:
                    hot_files = []
                    for index, name in enumerate(sorted(files)):
                        item = files[name]
                        data = item["data"]
                        compressed = gzip.compress(data, compresslevel=9, mtime=0)
                        encoding = "gzip" if len(compressed) < len(data) else "identity"
                        wire = compressed if encoding == "gzip" else data
                        wire_name = f"hot-{index:04d}.{'gz' if encoding == 'gzip' else 'bin'}"
                        (stage / wire_name).write_bytes(wire)
                        hot_files.append({"path": name, "sha256": item["sha256"], "size": item["size"],
                                          "url": self._url(release_id, wire_name), "encoding": encoding,
                                          "wire_sha256": sha256_file(stage / wire_name), "wire_size": len(wire)})
                    hot = {"id": inventory["bundle_fingerprint"], "entry": entry, "files": hot_files}
                # allow_hot 同时控制热更新快照和 APK 差分。排查“远控选了差分却总下整包”时，
                # 从发布表单追到此开关，再看 _base_releases 是否包含用户已安装 APK 的摘要。
                deltas, deltas_v2 = [], []
                # The full-APK choice intentionally publishes no automatic hot/patch alternative.
                if allow_hot:
                    seen_hashes = set()
                    for base_id, base_payload in self._base_releases(state):
                        old = base_payload["apk"]
                        if old["sha256"] in seen_hashes or old["sha256"] == inventory["sha256"]:
                            continue
                        seen_hashes.add(old["sha256"])
                        old_filename = old["url"].rsplit("/", 1)[-1]
                        delta_name = f"delta-{old['sha256'][:24]}.jdp"
                        delta_path = stage / delta_name
                        metadata = create_apk_delta(self.directory / base_id / old_filename, apk_path, delta_path)
                        if (metadata["from_sha256"] != old["sha256"]
                                or metadata["to_sha256"] != inventory["sha256"]
                                or metadata["output_size"] != inventory["size"]):
                            raise UpdatePublicationError("差分验证失败，当前发布未替换。")
                        # 生成差分不一定节省流量。普通差分小于完整包的九成才保留，后面的增强差分
                        # 还要比普通差分与完整包中的较小者再省一成。手机最终选择仍取决于本机基包。
                        if metadata["size"] < inventory["size"] * 0.90:
                            deltas.append({name: metadata[name] for name in (
                                "from_sha256", "to_sha256", "sha256", "size", "output_size"
                            )})
                            deltas[-1]["url"] = self._url(release_id, delta_name)
                        else:
                            delta_path.unlink()
                        # Publish advanced residuals separately: old phones
                        # ignore this optional field and keep using schema 1.
                        residual_name = f"residual-{old['sha256'][:24]}.jdp"
                        residual_path = stage / residual_name
                        advanced = create_apk_delta(self.directory / base_id / old_filename,
                                                    apk_path, residual_path, residual=True)
                        if (advanced["from_sha256"] != old["sha256"]
                                or advanced["to_sha256"] != inventory["sha256"]
                                or advanced["output_size"] != inventory["size"]):
                            raise UpdatePublicationError("二进制差分验证失败，当前发布未替换。")
                        if advanced["size"] < min(metadata["size"], inventory["size"]) * 0.90:
                            deltas_v2.append({name: advanced[name] for name in (
                                "from_sha256", "to_sha256", "sha256", "size", "output_size")})
                            deltas_v2[-1]["url"] = self._url(release_id, residual_name)
                        else:
                            residual_path.unlink()
                payload = {
                    "schema": 1, "release_id": release_id, "sequence": _next_sequence(state["sequence"]),
                    "published_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "display_version": str(display_version).strip(), "notes": str(notes),
                    "native_id": inventory["native_id"], "apk": apk_item,
                    "hot": hot, "deltas": deltas, "deltas_v2": deltas_v2, "enabled": True,
                }
                if apk_gzip:
                    payload["apk_gzip"] = apk_gzip
                envelope = self._sign(payload, private_key)
                _atomic_json(stage / "manifest.json", envelope)
                # 目录就绪后先交由兼容回调更新旧版清单，再由 _atomic_json 切换当前签名版本。
                # 若后一步抛出异常，调用前一步返回的撤销函数。排错时需分别检查目录、旧清单和当前指针。
                os.replace(stage, final_directory)
                if commit_callback is not None:
                    rollback = commit_callback(envelope, final_directory / filename)
                    if rollback is not None and not callable(rollback):
                        raise UpdatePublicationError("更新事务回滚回调无效，当前签名更新未替换。")
                next_bases = [item[0] for item in self._base_releases(state, (release_id, payload))]
                next_state = dict(state, sequence=payload["sequence"], current=release_id,
                                  releases=state["releases"] + [release_id],
                                  bases=next_bases)
                _atomic_json(self.state_path, next_state)
                committed = True
                return envelope
            except Exception as error:
                if callable(rollback):
                    try:
                        rollback()
                    except Exception as rollback_error:
                        raise UpdatePublicationError(
                            f"签名更新未替换，但旧式发布记录恢复失败，请检查 version.json：{rollback_error}"
                        ) from error
                if isinstance(error, UpdatePublicationError):
                    raise
                raise UpdatePublicationError(f"APK 分析或签名发布失败，当前更新保持原样：{error}") from error
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
                # A state commit failure must not leave publicly registered or partially usable files.
                if not committed and final_directory.exists():
                    shutil.rmtree(final_directory)


def install_update_routes(app, publisher):
    # GET 清单禁止缓存；文件下载使用条件请求支持断点，签名故障返回 503 而非伪装成无更新。
    """Register isolated Flask routes without importing the admin GUI or databases."""
    from flask import Response, abort, jsonify, request, send_file

    @app.get("/api/mobile_update/manifest")
    def mobile_update_manifest():
        # 旧请求直接取清单，新请求通过 nonce 获取当前版本证明。后者即使当前无发布也会返回
        # 包含空清单的签名结果。不要把该结果和配置损坏导致的临时不可用混为一谈。
        nonce = request.headers.get(CURRENT_CHALLENGE_HEADER)
        if nonce is not None:
            try:
                current_proof_payload(nonce, None)
            except ValueError:
                return Response(status=400, headers={"Cache-Control": "no-store"})
        try:
            body = publisher.latest_manifest() if nonce is None else publisher.current_manifest_with_proof(nonce)
        except (OSError, ValueError, KeyError, TypeError):
            app.logger.warning("Mobile update descriptor unavailable or failed verification")
            # This channel exists but is temporarily broken, not an old server
            # without hybrid updates. A 204 would invite unsigned legacy/full
            # fallback on phones instead of preserving the signed retry path.
            return Response(status=503, headers={"Cache-Control": "no-store", "Retry-After": "30"})
        if body is None:
            return Response(status=204, headers={"Cache-Control": "no-store"})
        response = jsonify(body)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/mobile_update/artifact/<release_id>/<filename>")
    def mobile_update_artifact(release_id, filename):
        path = publisher.artifact_path(release_id, filename)
        if path is None:
            abort(404)
        response = send_file(path, as_attachment=True, conditional=True)
        response.headers["Cache-Control"] = "private, max-age=0, must-revalidate"
        return response
