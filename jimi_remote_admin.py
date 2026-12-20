"""Opt-in remote administration with local pairing and bounded read pages.

The desktop server supplies its existing globals as a backend. Importing this
module never imports the GUI entry point, opens its databases or starts HTTP.
"""
from __future__ import annotations

from contextlib import nullcontext
from functools import cache, wraps
import hmac
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import tempfile
import threading
import time
from urllib.parse import urlsplit

from flask import Blueprint, g, jsonify, request

from jimi_interest_catalog import BASE_LABELS, DETAIL_LABELS, DETAIL_PARENTS, GENRE_LABELS
from jimi_remote_accounts import ACTION_NAMES, AdminAccounts, AccountError
from jimi_feedback_server import FeedbackError


# 本模块只适配显式传入的后端；不得为了读取状态导入桌面主程序，否则会启动真实服务/数据库。
# 列表统一每页 10 条，详情与敏感附件按需读取，API 投影不返回密码、私钥或完整原始配置。
PAGE_SIZE = 10
PREFIX = "/api/admin/v1"
_BLUEPRINT = "jimi_remote_admin"
_KEY_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
_ID_PATTERN = re.compile(r"[0-9a-f]{32}\Z")
PAIRING_TTL = 300
MAX_DEVICES = 32
MAX_PAIRING_REQUESTS = 8
_MISSING = object()
_SECTION_TITLES = {"announcements": "公告", "policies": "用户协议与隐私政策",
                   "updates": "更新发布", "ai": "AI 服务", "plus": "Plus 状态",
                   "moderation": "违禁词与封禁记录", "videos": "视频与信息库",
                   "feedback": "意见与反馈", "appeals": "封禁申述", "functions": "功能管理",
                   "feature_flags": "功能开关", "oxygen_posts": "Oxygen 帖子"}


def _interest_summary(labels):
    """Describe only the selected account's synchronized, nonzero public labels."""
    if not labels:
        return ""
    sentences = []
    for state, lead, limit in (("active", "较稳定的兴趣包括", 3), ("learning", "正在积累的兴趣线索有", 2)):
        rows = sorted((row for row in labels if row["state"] == state and row["score"] > 0),
                      key=lambda row: (-row["score"], row["label"]))
        detailed_parents = {DETAIL_PARENTS[row["label"]] for row in rows if row["label"] in DETAIL_PARENTS}
        names = []
        for row in rows:
            label = row["label"]
            if label in detailed_parents:
                continue
            name = DETAIL_LABELS.get(label) or BASE_LABELS.get(label)
            if not name:
                continue
            if DETAIL_PARENTS.get(label) in {"games", "anime"} and name not in GENRE_LABELS:
                name = f"《{name}》"
            names.append(name)
            if len(names) == limit:
                break
        if names:
            sentences.append(lead + "、".join(names) + "。")
    return "".join(sentences) or "已同步的兴趣均已归零。"


class _InvalidQuery(ValueError):
    pass


class _NotFound(LookupError):
    pass


class _PairingError(ValueError):
    def __init__(self, code, message, status=400):
        self.code, self.message, self.status = code, message, status


def _connection_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("Invalid public address")
    value = value.strip().rstrip("/")
    if not value:
        return ""
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or any(char.isspace() or ord(char) < 32 for char in value)):
        raise ValueError("Invalid public address")
    if parsed.port == 0:
        raise ValueError("Invalid public port")
    try:
        unspecified = ipaddress.ip_address(parsed.hostname).is_unspecified
    except ValueError:
        unspecified = False
    if unspecified:
        raise ValueError("A listening wildcard is not a phone connection address")
    return value


def local_connection_addresses(port=5000):
    """Local adapter candidates only; no public-IP service or tunnel is queried."""
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        return []
    parsed = []
    for value in addresses:
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            continue
        if address.is_loopback or address.is_unspecified or address.is_multicast:
            continue
        parsed.append(address)
    return [f"http://{address}:{port}" for address in sorted(parsed, key=lambda a: (not a.is_global, int(a)))]


def _text(value, maximum=200):
    return value[:maximum] if isinstance(value, str) else ""


def _number(value, default=None):
    return value if type(value) in (int, float) and math.isfinite(value) else default


def _mapping(value):
    if not isinstance(value, dict):
        raise ValueError("Invalid source data")
    return value


def _query_index(name="cursor", default=0):
    value = request.args.get(name)
    if value is None:
        return default
    if not re.fullmatch(r"[0-9]{1,12}", value):
        raise _InvalidQuery()
    return int(value)


def _query_text():
    value = request.args.get("q", "")
    if len(value) > 200:
        raise _InvalidQuery()
    return value.strip().casefold()


def _matches(query, *values):
    return not query or any(query in _text(value, 1000).casefold() for value in values)


def _page(records, cursor):
    # Consume only enough projected records for this page and one look-ahead.
    items = []
    for index, item in enumerate(records):
        if index < cursor:
            continue
        items.append(item)
        if len(items) > PAGE_SIZE:
            break
    more = len(items) > PAGE_SIZE
    return {"items": items[:PAGE_SIZE], "next_cursor": cursor + PAGE_SIZE if more else None,
            "has_more": more}


def _media(value):
    # Do not expose local disk paths, inline image blobs or credential-bearing URLs.
    value = _text(value, 2048)
    return value if value.startswith("/api/media/") and ".." not in value else ""


class RemoteAdminService:
    # 此类由 123.py 注入业务存储和回调。查询看下方 routes，写操作看 RemoteActions。
    # 追踪现用手机绑定请从 device_claim 和 AdminAccounts 开始。这里同时存在旧设备配置
    # 的维护方法，只读 create_pairing_code 等旧方法容易误判当前手机的登录流程。
    # 配置损坏时仅关闭管理能力，普通聊天仍可继续；内存设置在原子落盘成功后才更新。
    def __init__(self, backend):
        self.backend = backend
        self.started_at = time.monotonic()
        self._lock = threading.RLock()
        self._status_lock = threading.Lock()
        self._status_cache = None
        self._status_until = 0
        self.config_path = Path(backend["BASE_DIR"]) / "remote_admin_settings.json"
        self._enabled, self._key, self.config_error = False, "", False
        self._public_url, self._devices = "", {}
        self._pairing_code, self._pairing_expires, self._pairing_attempts = "", 0, 0
        self._pairings = {}
        self._pairing_rates = {}
        try:
            self.accounts = AdminAccounts(backend["BASE_DIR"])
        except (OSError, sqlite3.Error, AccountError):
            self.accounts = None  # Broken admin data must not stop ordinary chat.
        try:
            if self.config_path.exists():
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                if (not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != 1
                        or type(data.get("enabled")) is not bool
                        or not isinstance(data.get("key"), str)
                        or not _KEY_PATTERN.fullmatch(data["key"])):
                    raise ValueError("Invalid remote configuration")
                public_url = _connection_url(data.get("public_url", ""))
                devices = data.get("devices", {})
                if not isinstance(devices, dict) or len(devices) > MAX_DEVICES:
                    raise ValueError("Invalid paired devices")
                for identifier, device in devices.items():
                    if (not isinstance(identifier, str) or not _ID_PATTERN.fullmatch(identifier)
                            or not isinstance(device, dict) or not isinstance(device.get("name"), str)
                            or not 1 <= len(device["name"]) <= 60
                            or not isinstance(device.get("key_hash"), str)
                            or not _KEY_PATTERN.fullmatch(device["key_hash"])
                            or _number(device.get("created_at")) is None):
                        raise ValueError("Invalid paired device")
                self._enabled, self._key = data["enabled"], data["key"]
                self._public_url, self._devices = public_url, devices
            else:
                self._key = secrets.token_hex(32)
                self._save_locked(False, self._key)
        except (OSError, ValueError, TypeError, OverflowError):
            # Never silently replace an unreadable key or enable a broken config.
            self._enabled, self._key, self.config_error = False, "", True
        if self.accounts is None:
            self._enabled, self.config_error = False, True

    @property
    def public_url(self):
        with self._lock:
            return self._public_url

    @property
    def enabled(self):
        with self._lock:
            return self._enabled

    def local_key(self):
        """For the local server console only; never included in an API response."""
        with self._lock:
            return self._key

    def _save_locked(self, enabled, key, *, public_url=None, devices=None):
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix=".remote-admin-", suffix=".tmp",
                                             dir=self.config_path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump({"schema": 1, "enabled": enabled, "key": key,
                           "public_url": self._public_url if public_url is None else public_url,
                           "devices": self._devices if devices is None else devices}, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.config_path)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)

    def set_enabled(self, enabled):
        # 关闭远控同时撤销全部内存会话/挑战/申请；持久管理员账号与设备绑定仍保留。
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        with self._lock:
            if not self._key or self.accounts is None:
                raise ValueError("Remote configuration unavailable")
            self._save_locked(enabled, self._key)
            self._enabled = enabled
            self.config_error = False
            if not enabled:
                self._pairing_code, self._pairings = "", {}
                self.accounts.revoke_all()

    def set_public_url(self, value):
        value = _connection_url(value)
        with self._lock:
            if not self._key:
                raise ValueError("Remote configuration unavailable")
            self._save_locked(self._enabled, self._key, public_url=value)
            self._public_url = value

    def rotate_key(self):
        with self._lock:
            key = secrets.token_hex(32)
            self._save_locked(self._enabled, key, devices={})
            self._key, self.config_error = key, False
            self._devices, self._pairings, self._pairing_code = {}, {}, ""
            return key

    def _expire_pairings_locked(self, now):
        for identifier, entry in tuple(self._pairings.items()):
            if now >= entry["expires_at"]:
                del self._pairings[identifier]
        if now >= self._pairing_expires:
            self._pairing_code = ""

    def _pairing_enabled_locked(self):
        if not self._enabled:
            raise _PairingError("NOT_FOUND", "远程管理未开启", 404)

    def _rate_pairing_locked(self, kind, maximum, now):
        # Two fixed counters, never a growing map keyed by attacker IP or text.
        start, count = self._pairing_rates.get(kind, (now, 0))
        if now - start >= 60 or now < start:
            start, count = now, 0
        if count >= maximum:
            raise _PairingError("PAIRING_RATE_LIMIT", "配对请求过于频繁，请稍后重试", 429)
        self._pairing_rates[kind] = (start, count + 1)

    def create_pairing_code(self):
        # 保留旧八位码流程的本地兼容方法；当前注册路由/桌面账号面板使用 AdminAccounts 六位码。
        """Local-console operation, intentionally unavailable through HTTP."""
        with self._lock:
            self._pairing_enabled_locked()
            now = time.time()
            self._expire_pairings_locked(now)
            # Issuing a new code cancels unapproved requests for the previous one.
            self._pairings = {key: value for key, value in self._pairings.items()
                              if value["state"] == "approved"}
            self._pairing_code = f"{secrets.randbelow(100000000):08}"
            self._pairing_expires, self._pairing_attempts = now + PAIRING_TTL, 0
            return {"code": self._pairing_code, "expires_at": self._pairing_expires}

    def request_pairing(self, payload):
        with self._lock:
            self._pairing_enabled_locked()
            now = time.time()
            self._expire_pairings_locked(now)
            self._rate_pairing_locked("request", 60, now)
            code = payload.get("code") if isinstance(payload, dict) else None
            name = payload.get("device_name") if isinstance(payload, dict) else None
            valid_code = (isinstance(code, str) and re.fullmatch(r"[0-9]{8}", code)
                          and self._pairing_code and self._pairing_attempts < 5
                          and hmac.compare_digest(code, self._pairing_code))
            if not valid_code:
                if self._pairing_code:
                    self._pairing_attempts += 1
                    if self._pairing_attempts >= 5:
                        self._pairing_code = ""
                raise _PairingError("PAIRING_CODE_INVALID", "配对码无效或已过期，请在服务端重新生成", 401)
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or any(ord(c) < 32 for c in name):
                raise _PairingError("INVALID_PAIRING_DEVICE", "请填写不超过60字的设备名称")
            if len(self._pairings) >= MAX_PAIRING_REQUESTS or len(self._devices) >= MAX_DEVICES:
                raise _PairingError("PAIRING_FULL", "配对数量已达上限，请在服务端清理旧设备后重试", 409)
            identifier, poll_token = secrets.token_hex(16), secrets.token_hex(32)
            entry = {"id": identifier, "name": name.strip(), "poll_hash": hashlib.sha256(poll_token.encode()).hexdigest(),
                     "expires_at": now + PAIRING_TTL, "state": "pending"}
            self._pairings[identifier] = entry
            self._pairing_code = ""  # Each short code starts at most one request.
            return {"pairing": {"id": identifier, "poll_token": poll_token,
                                "expires_at": entry["expires_at"], "state": "pending"}}

    def pairing_status(self, payload):
        with self._lock:
            self._pairing_enabled_locked()
            now = time.time()
            self._expire_pairings_locked(now)
            self._rate_pairing_locked("status", 600, now)
            identifier = payload.get("id") if isinstance(payload, dict) else None
            poll_token = payload.get("poll_token") if isinstance(payload, dict) else None
            if (not isinstance(identifier, str) or not _ID_PATTERN.fullmatch(identifier)
                    or not isinstance(poll_token, str) or not _KEY_PATTERN.fullmatch(poll_token)):
                raise _PairingError("PAIRING_TICKET_INVALID", "配对凭据无效", 401)
            entry = self._pairings.get(identifier)
            if entry is None:
                # No key or device identity is revealed when the ticket has expired.
                return {"pairing": {"state": "expired"}}
            digest = hashlib.sha256(poll_token.encode()).hexdigest()
            if not hmac.compare_digest(digest, entry["poll_hash"]):
                raise _PairingError("PAIRING_TICKET_INVALID", "配对凭据无效", 401)
            result = {"state": entry["state"], "expires_at": entry["expires_at"], "server_url": self._public_url}
            if entry["state"] == "approved":
                result["token"] = entry["token"]
            return {"pairing": result}

    def pending_pairings(self):
        with self._lock:
            self._expire_pairings_locked(time.time())
            return [{"id": entry["id"], "name": entry["name"], "expires_at": entry["expires_at"]}
                    for entry in self._pairings.values() if entry["state"] == "pending"]

    def local_pairing_code(self):
        with self._lock:
            self._expire_pairings_locked(time.time())
            return {"code": self._pairing_code, "expires_at": self._pairing_expires}

    def approve_pairing(self, identifier):
        with self._lock:
            self._pairing_enabled_locked()
            now = time.time()
            self._expire_pairings_locked(now)
            entry = self._pairings.get(identifier)
            if entry is None or entry["state"] != "pending":
                raise ValueError("Pairing request unavailable")
            if len(self._devices) >= MAX_DEVICES:
                raise ValueError("Too many devices")
            token = secrets.token_hex(32)
            devices = dict(self._devices)
            devices[identifier] = {"name": entry["name"], "key_hash": hashlib.sha256(token.encode()).hexdigest(), "created_at": now}
            # Save before exposing the key, so an I/O failure grants no access.
            self._save_locked(self._enabled, self._key, devices=devices)
            self._devices = devices
            entry.update(state="approved", token=token)

    def reject_pairing(self, identifier):
        with self._lock:
            entry = self._pairings.get(identifier)
            if entry and entry["state"] == "pending":
                entry["state"] = "rejected"

    def devices_metadata(self):
        with self._lock:
            return [{"id": identifier, "name": entry["name"], "created_at": entry["created_at"]}
                    for identifier, entry in self._devices.items()]

    def revoke_device(self, identifier):
        with self._lock:
            if identifier not in self._devices:
                raise ValueError("Device unavailable")
            devices = dict(self._devices)
            del devices[identifier]
            self._save_locked(self._enabled, self._key, devices=devices)
            self._devices = devices
            entry = self._pairings.get(identifier)
            if entry:
                entry["state"] = "rejected"
                entry.pop("token", None)

    @staticmethod
    def is_admin_endpoint(endpoint):
        return isinstance(endpoint, str) and endpoint.startswith(_BLUEPRINT + ".")

    def authorize(self):
        # 这里只认可账号会话；旧配置中的全局 key/设备 token 不参与当前管理员授权。
        with self._lock:
            enabled = self._enabled
        if not enabled:
            return _error("NOT_FOUND", "未找到该接口", 404)
        header = request.headers.get("Authorization", "")
        pieces = header.split()
        supplied = pieces[1] if len(pieces) == 2 and pieces[0].casefold() == "bearer" else ""
        principal = self.accounts.authenticate(supplied)
        if principal is None:
            response, code = _error("ADMIN_UNAUTHORIZED", "管理凭据无效", 401)
            response.headers["WWW-Authenticate"] = "Bearer"
            return response, code
        g.remote_admin_principal = principal
        g.remote_admin_actor = principal["nickname"]
        g.remote_admin_account_id = principal["id"]
        return None

    def audit_operation(self, action, target, success, request_id, *, actor=None, account_id=None, target_label=""):
        if actor is None:
            actor = getattr(g, "remote_admin_principal", None)
        elif isinstance(actor, str) and account_id:
            actor = {"username": actor, "id": account_id, "session_id": account_id}
        self.accounts.audit_operation(actor, action, target, success, request_id, target_label=target_label)

    def _db_lock(self):
        return self.backend.get("DB_LOCK") or nullcontext()

    def _read(self, name, default=None):
        # 缺文件可视作首次运行，已存在却无法解析则必须报错，避免损坏数据被当空库覆盖。
        default = {} if default is None else default
        path = self.backend.get(name)
        if not path:
            return default
        # The existing loader returns its default on malformed JSON. A sentinel
        # distinguishes that error from a valid empty DB without parsing twice.
        value = self.backend["load_db"](path, _MISSING)
        if value is _MISSING:
            if Path(path).is_file():
                raise ValueError("Source unavailable")
            return default
        if isinstance(default, dict) and not isinstance(value, dict):
            # Write paths share this loader. Treating a valid JSON array/null as
            # an empty object would let the next edit replace the whole file.
            raise ValueError("Expected an object in the management data store")
        return value

    def _online(self, identifier, now):
        stamp = _number(self.backend.get("online_users_map", {}).get(identifier))
        timeout = _number(self.backend.get("ONLINE_TIMEOUT"), 45)
        return stamp, stamp is not None and 0 <= now - stamp < timeout

    def _user_index(self, identifier, profiles, uids, now):
        _, online = self._online(identifier, now)
        return {"id": identifier, "nickname": _text(profiles.get(identifier)) or identifier,
                "uid": _text(uids.get(identifier), 80), "online": online}

    def server_status(self):
        # 两秒状态快照避免刷新反复解析大库；聊天库仅读取磁盘大小，不为总览展开聊天正文。
        with self._status_lock:
            clock = time.monotonic()
            if self._status_cache is None or clock >= self._status_until:
                with self._db_lock():
                    users, groups = self._read("USER_DB"), self._read("GROUP_DB")
                    now = time.time()
                    result = {"http_state": _text(self.backend.get("server_http_state"), 24) or "unknown",
                              "registered_users": len(users), "online_users": sum(self._online(p, now)[1] for p in users),
                              "groups": len(groups)}
                    # Count records when a room is explicitly opened. The status
                    # screen must not parse the entire chat archive on refresh.
                    path = self.backend.get("CHAT_DB")
                    if path and Path(path).is_file():
                        result["chat_db_bytes"] = Path(path).stat().st_size
                self._status_cache, self._status_until = result, clock + 2
            result = dict(self._status_cache)
        # 数量可以短暂复用，运行时间、线程和内存则在读时采样。新加实时指标应写入
        # 这份请求副本。采样放在锁外，避免一次慢采样阻塞并发的总览刷新。
        result["uptime_seconds"] = max(0, int(time.monotonic() - self.started_at))
        result["threads"] = threading.active_count()
        runtime = self.backend.get("server_runtime")
        memory = getattr(runtime, "_process_memory", None)
        if callable(memory):
            for name, value in memory().items():
                if name in {"rss_bytes", "private_bytes"} and type(value) is int and value >= 0:
                    result[name] = value
        return {"server": result}

    def users(self):
        cursor, query = _query_index(), _query_text()
        with self._db_lock():
            users, profiles = self._read("USER_DB"), self._read("PROFILE_DB")
            uids = _mapping(self._read("UID_DB").get("accounts", {}))
            now = time.time()
            return _page((self._user_index(p, profiles, uids, now) for p in sorted(users)
                          if _matches(query, p, profiles.get(p), uids.get(p))), cursor)

    def review_counts(self):
        return {"feedback": self.backend["feedback_service"].admin_counts(),
                "appeals": {"pending": self.backend["ban_appeals"].pending_count()}}

    def audit_target_resolver(self):
        # 每次生成解析器只缓存本批次需要的名称；历史对象被删除时回退为可读标签，不隐藏审计。
        @cache
        def names(kind):
            if kind == "user":
                return self._read("PROFILE_DB")
            if kind == "group":
                return {k: _mapping(v).get("name") for k, v in self._read("GROUP_DB").items()}
            if kind == "appeal":
                return {r["id"]: r["phone"] for r in self.backend["list_ban_appeals"]()}
            return {r["id"]: r.get("name") or r.get("title") for r in self._section_records(kind)}

        def account(number):
            nick = names("user").get(number)
            return f"{nick}（账号 {number}）" if nick and nick != number else f"账号 {number}"

        def target_label(action, raw):
            kind = action.split(".", 1)[0]
            target, _, detail = raw.partition(" / ")
            if action == "oxygen.publish_anime":
                return target
            if kind == "oxygen" and target:
                rows = self.backend["oxygen_feed"].admin_rows(post=target, limit=1)
                label = (rows[0]["title"] or rows[0]["text"][:30]) if rows else ""
                return "Oxygen 帖子 " + (label or target)
            if kind == "user" or action.startswith("moderation.history_"):
                return account(target) + (f" · 第 {detail} 条违规记录" if detail else "")
            if kind == "group":
                group = names("group").get(target) or "已移除或未命名群聊"
                return group + (" · " + account(detail) if detail else "")
            if kind in ("room", "message"):
                title = ("群聊 · " + (names("group").get(target[6:]) or "已移除群聊")
                         if target.startswith("group:") else
                         " ↔ ".join(names("user").get(p) or p for p in target.split("_", 1)))
                return title + (" · 聊天消息" if detail else "")
            if kind == "feedback":
                item = self.backend["feedback_service"].admin_target(target)
                return (account(item["phone"]) + "的反馈") if item else "已移除的反馈"
            if action == "policy.import_word":
                return {"agreement": "用户协议草稿", "privacy": "隐私政策草稿"}.get(target, "协议草稿")
            if kind == "appeal":
                number = names("appeal").get(target)
                return (account(number) + "的封禁申诉") if number else "历史封禁申诉"
            if kind == "video":
                # The editor acts on the keyword bucket, not an individual result row.
                return "视频条目 · " + target if target else "视频条目"
            if kind == "ai":
                return names("ai").get(target) or "AI 服务"
            if kind == "speech":
                if not target:
                    return "停用云端朗读" if action == "speech.select" else "新增语音模型"
                return names("ai").get(target) or "语音模型"
            if kind == "update":
                return {"mobile": "手机端", "desktop": "电脑端", "server": "服务端"}.get(target, "更新渠道")
            if kind == "function":
                publisher = self.backend.get("function_publisher")
                rows = publisher.catalog()["payload"]["items"] if publisher is not None else []
                name = next((row["name"] for row in rows if row["id"] == target), "功能库")
                return name + ("（" + target + "）" if target and target != "功能库" else "")
            if kind == "moderation":
                return {"light": "轻度违禁", "repeated": "多次轻度违禁", "medium": "中度违禁",
                        "severe": "严重违禁"}.get(target, target or "违禁规则")
            return {"announcement": "公告", "policy": "用户协议与隐私政策", "plus": "JIMI Plus",
                    "device": "管理手机", "feature_flags": "手机功能开关"}.get(kind, "服务器")

        def resolve(action, raw):
            try:
                return str(target_label(action, raw))[:200]
            except (ValueError, TypeError, KeyError, OSError, sqlite3.Error):
                # A damaged/removed display source must not hide the audit trail
                # or prevent a repair operation on the original identifier.
                return "历史管理对象" + (f"（{raw[:32]}）" if raw else "")
        return resolve

    def audit_page(self, cursor):
        page = self.accounts.audit_page(cursor)
        target_label = self.audit_target_resolver()
        with self._db_lock():
            for item in page["items"]:
                action = item["action"]
                item["action_label"] = ACTION_NAMES.get(action, "登录" if item["kind"] == "login" else "管理操作")
                if not item.get("target_label"):
                    item["target_label"] = "远程管理" if item["kind"] == "login" else target_label(action, item["target"])
        return page

    def user(self, identifier):
        # 用户详情用显式字段投影，Plus 状态尽量复用后端算法；密码及 AI 凭据不出现在响应中。
        with self._db_lock():
            if identifier not in self._read("USER_DB"):
                raise _NotFound()
            profiles, uids = self._read("PROFILE_DB"), self._read("UID_DB").get("accounts", {})
            now = time.time()
            result = self._user_index(identifier, profiles, _mapping(uids), now)
            result["last_active"] = self._online(identifier, now)[0]
            result["avatar"] = _media(self._read("AVATAR_DB").get(identifier))
            record = _mapping(self._read("BAN_DB").get(identifier, {}))
            until = _number(record.get("until"))
            result["ban"] = {"active": bool(until and until > now and not record.get("revoked_at")),
                             "mode": "full" if record.get("mode") == "full" else "chat",
                             "until": until, "reason": _text(record.get("reason"), 4000),
                             "revoked_at": _number(record.get("revoked_at"))}
            store = self._read("PLUS_DB")
            plus_projector = self.backend.get("plus_status_from_store")
            if callable(plus_projector) and store:
                plus = _mapping(plus_projector(identifier, store))
            else:
                account = _mapping(_mapping(store.get("users", {})).get(identifier, {}))
                expiry = _number(account.get("expires_at"))
                plus = {"enabled": account.get("enabled") is True and (expiry is None or expiry > now),
                        "expires_at": expiry, "free_question_limit": store.get("free_question_limit"),
                        "plus_question_limit": store.get("plus_question_limit"),
                        "reset_seconds": store.get("reset_seconds"), "reset_anchor": store.get("reset_anchor")}
            result["plus"] = {"enabled": plus.get("enabled") is True}
            for name in ("expires_at", "free_question_limit", "plus_question_limit", "used", "plus_used",
                         "reset_seconds", "reset_anchor", "server_time"):
                result["plus"][name] = _number(plus.get(name))
            friends = self._read("FRIEND_DB").get(identifier, [])
            result["friend_count"] = len(friends) if isinstance(friends, list) else 0
            result["group_count"] = sum(isinstance(g, dict) and identifier in g.get("members", [])
                                        for g in self._read("GROUP_DB").values())
            return {"user": result}

    def portrait(self, identifier, *, actor=None):
        # identifier 来自所选普通用户，actor 标识查看人。前者先经 UID_DB 映射到
        # 画像库的主键，后者仅用于审计。即便账号显示名相同也不能按昵称关联。
        # 只取已同步的结论，管理端无需读取聊天记录来补齐缺失的标签。
        # Remote calls reach this detail through the authenticated secure channel.
        # The native console supplies its local operator instead of a remote session.
        store = self.backend.get("portrait_store")
        if store is None or self.accounts is None:
            raise AccountError("画像暂时无法读取，请稍后重试。", 503)
        with self._db_lock():
            if identifier not in self._read("USER_DB"):
                raise _NotFound()
            uid = self._read("UID_DB").get("accounts", {}).get(identifier)
            if not isinstance(uid, str) or not uid:
                raise AccountError("账号识别暂时不可用。", 503)
            nickname = _text(self._read("PROFILE_DB").get(identifier), 100) or identifier
            profile = store.admin_view(uid)
        self.audit_operation("user.portrait", identifier, True, secrets.token_hex(16), actor=actor,
                             target_label=f"{nickname}（{identifier}）")
        return {"user": {"phone": identifier, "nickname": nickname}, "portrait": profile,
                "interest_summary": _interest_summary(profile["labels"])}

    @staticmethod
    def _room_title(identifier, profiles, groups):
        if identifier.startswith("group:"):
            group = groups.get(identifier[6:], {})
            return _text(group.get("name")) or "群聊"
        return " ↔ ".join(_text(profiles.get(p)) or p for p in identifier.split("_", 1))

    def rooms(self):
        cursor, query = _query_index(), _query_text()
        with self._db_lock():
            chats, profiles, groups = self._read("CHAT_DB"), self._read("PROFILE_DB"), self._read("GROUP_DB")
            def records():
                for identifier in sorted(chats):
                    title = self._room_title(identifier, profiles, groups)
                    if _matches(query, identifier, title):
                        messages = chats[identifier]
                        yield {"id": identifier, "title": title,
                               "kind": "group" if identifier.startswith("group:") else "friend",
                               "message_count": len(messages) if isinstance(messages, list) else 0}
            return _page(records(), cursor)

    def messages(self, identifier):
        # before 是原数组中的排他末端索引，从尾部向前每次取 10 条，顺序仍按旧到新返回。
        before = _query_index("before", None)
        with self._db_lock():
            chats = self._read("CHAT_DB")
            if identifier not in chats:
                raise _NotFound()
            messages = chats[identifier]
            if not isinstance(messages, list):
                raise ValueError("Invalid messages")
            end = len(messages) if before is None else min(before, len(messages))
            start = max(0, end - PAGE_SIZE)
            items = [self._message(_mapping(message)) for message in messages[start:end]]
            return {"items": items, "next_before": start if start else None,
                    "has_more": start > 0, "total_count": len(messages)}

    @staticmethod
    def _message(message):
        result = {name: _text(message.get(name), limit) for name, limit in
                  (("id", 160), ("sender", 160), ("sender_name", 200), ("msg", 200000),
                   ("type", 40), ("time", 80))}
        result["created_at"] = _number(message.get("created_at"))
        result["media_url"] = _media(message.get("media_url"))
        share = message.get("share_data")
        if isinstance(share, dict):
            result["share_data"] = {name: _text(share.get(name), limit) for name, limit in
                                    (("title", 1000), ("content", 200000), ("url", 2048), ("query", 1000))}
        return result

    def _group_index(self, identifier, group, numbers):
        members = group.get("members", [])
        return {"id": identifier, "name": _text(group.get("name")) or "群聊",
                "group_number": _text(numbers.get(identifier), 80),
                "member_count": len(members) if isinstance(members, list) else 0}

    def groups(self):
        cursor, query = _query_index(), _query_text()
        with self._db_lock():
            groups = self._read("GROUP_DB")
            numbers = _mapping(self._read("GROUP_NUMBER_DB").get("groups", {}))
            return _page((self._group_index(p, _mapping(groups[p]), numbers) for p in sorted(groups)
                          if _matches(query, p, _mapping(groups[p]).get("name"), numbers.get(p))), cursor)

    def group(self, identifier):
        cursor = _query_index()
        with self._db_lock():
            groups = self._read("GROUP_DB")
            if identifier not in groups:
                raise _NotFound()
            group = _mapping(groups[identifier])
            numbers = _mapping(self._read("GROUP_NUMBER_DB").get("groups", {}))
            summary = self._group_index(identifier, group, numbers)
            summary.update({"owner": _text(group.get("owner"), 160), "avatar": _media(group.get("avatar")),
                            "ai_enabled": group.get("ai_enabled", True) is not False,
                            "ai_name": _text(group.get("ai_name")) or "小基米",
                            "ai_mode": "chat" if group.get("ai_mode") == "chat" else "single"})
            profiles = self._read("PROFILE_DB")
            uids = _mapping(self._read("UID_DB").get("accounts", {}))
            now = time.time()
            members = group.get("members", [])
            if not isinstance(members, list) or any(not isinstance(p, str) for p in members):
                raise ValueError("Invalid member data")
            page = _page((self._user_index(p, profiles, uids, now) for p in dict.fromkeys(members)), cursor)
            return {"group": summary, "members": page["items"],
                    "next_cursor": page["next_cursor"], "has_more": page["has_more"]}

    def sections(self, name):
        if name not in _SECTION_TITLES:
            raise _NotFound()
        cursor = _query_index()
        if name in ("feedback", "oxygen_posts"):
            if name == "oxygen_posts":
                rows = self.backend["oxygen_feed"].admin_rows(cursor, PAGE_SIZE + 1, query=_query_text())
            else:
                state = request.args.get("status", "new")
                if state not in ("new", "pending", "resolved"):
                    raise _InvalidQuery()
                rows = self.backend["feedback_service"].admin_list(state, cursor, PAGE_SIZE + 1, query=_query_text())
            more = len(rows) > PAGE_SIZE
            return {"title": _SECTION_TITLES[name], "items": rows[:PAGE_SIZE], "has_more": more,
                    "next_cursor": cursor + PAGE_SIZE if more else None}
        if name == "appeals":
            state, query = request.args.get("status", "pending"), _query_text()
            if state not in ("pending", "approved", "rejected", "expired", "all", "history"):
                raise _InvalidQuery()
            records = self.backend["list_ban_appeals"]()
            items = ({key: row[key] for key in ("id", "phone", "mode", "status", "submitted_at")}
                     for row in records if (row["status"] == state or state == "all"
                     or (state == "history" and row["status"] != "pending"))
                     and _matches(query, row["phone"], row["id"]))
            return {"title": _SECTION_TITLES[name], **_page(items, cursor)}
        with self._db_lock():
            page = _page(self._section_records(name), cursor)
        return {"title": _SECTION_TITLES[name], **page}

    def review_record(self, section, identifier):
        if section == "oxygen_posts":
            rows = self.backend["oxygen_feed"].admin_rows(post=identifier, limit=1)
            if rows:
                return rows[0]
            raise _NotFound()
        if section == "feedback":
            return self.backend["feedback_service"].admin_detail(identifier, photos=False)
        if section == "appeals":
            for item in self.backend["list_ban_appeals"]():
                if item["id"] == identifier:
                    return item
        raise _NotFound()

    def review_detail(self, section, identifier):
        return {"item": self.review_record(section, identifier)}

    def feedback_image(self, identifier, position):
        return {"image": self.backend["feedback_service"].admin_image(identifier, position)}

    def feedback_diagnostics(self, identifier):
        return {"diagnostics": self.backend["feedback_service"].admin_log(identifier)}

    def speech_catalog(self):
        # 使用服务端的校验读取，旧宿主只提供对话服务。
        load = self.backend.get("load_speech_service_store")
        return load() if callable(load) else {"profiles": [], "active_id": ""}

    def _section_records(self, name):
        # 各业务库结构各异，在此统一为只读卡片；不要直接透传整个记录，以免将隐藏配置外泄。
        if name == "feature_flags":
            from jimi_feature_flags import FEATURE_SPECS, effective_enabled
            store = self.backend.get("feature_flags")
            if store is not None:
                flags = store.snapshot()["flags"]
                for item in FEATURE_SPECS:
                    yield {"id": item["key"], "name": item["label"], "group": item["group"],
                           "enabled": flags.get(item["key"], True),
                           "effective_enabled": effective_enabled(flags, item["key"])}
        elif name == "functions":
            publisher = self.backend.get("function_publisher")
            if publisher is not None:
                for item in publisher.catalog()["payload"]["items"]:
                    yield {key: item[key] for key in ("id", "name", "version", "description", "size")}
        elif name == "videos":
            source = self._read("VIDEO_DB", [])
            if isinstance(source, dict):
                buckets = source.items()
            elif isinstance(source, list):
                buckets = (("", source),)
            else:
                raise ValueError("Invalid search catalog")
            for keyword, values in buckets:
                keyword = _text(keyword, 1000)
                for index, value in enumerate(values if isinstance(values, list) else [values]):
                    if isinstance(value, str):
                        yield {"id": f"{keyword}:{index}", "title": keyword,
                               "keyword": keyword, "url": _text(value, 2048)}
                    elif isinstance(value, dict):
                        yield {"id": _text(value.get("id"), 160) or f"{keyword}:{index}",
                               "keyword": keyword, "title": _text(value.get("title"), 1000) or keyword,
                               "content": _text(value.get("content"), 200000),
                               "description": _text(value.get("description"), 20000),
                               "url": _text(value.get("url"), 2048)}
        elif name == "announcements":
            path = self.backend.get("ANNOUNCE_FILE")
            if path and Path(path).is_file():
                with open(path, encoding="utf-8") as stream:
                    content = stream.read(200000)
                yield {"id": "current", "title": "当前公告", "content": content}
        elif name == "policies":
            published = _mapping(self._read("POLICY_DB").get("published") or {})
            for kind, title in (("agreement", "用户协议"), ("privacy", "隐私政策")):
                yield {"id": kind, "title": title, "available": bool(published.get(kind)),
                       "version": _text(published.get("version")),
                       "published_at": _text(published.get("published_at"))}
        elif name == "updates":
            raw = self._read("VERSION_FILE")
            channels = raw.get("channels") if isinstance(raw.get("channels"), dict) else raw
            if not any(name in channels for name in ("mobile", "desktop", "server")):
                channels = {"desktop": raw} if raw else {}
            for channel in ("mobile", "desktop", "server"):
                if channel not in channels:
                    continue
                item = _mapping(channels[channel])
                yield {"id": channel, "version": _text(item.get("display_version") or item.get("version")),
                       "enabled": item.get("enabled") is True,
                       "release_id": _text(item.get("release_id")),
                       "published_at": _text(item.get("published_at")), "notes": _text(item.get("notes"), 20000)}
        elif name == "ai":
            speech = self.speech_catalog()
            for entry in speech["profiles"]:
                # 两份配置允许使用相同 ID，通过独立的编辑目标避免串改。
                yield {"id": "speech:" + entry["id"], "kind": "语音模型",
                       "name": entry["name"], "model": entry["model"],
                       "enabled": entry["id"] == speech["active_id"]}
            store = self._read("AI_SERVICES_DB")
            published = _mapping(store.get("published") or {})
            released = published.get("profiles", [published.get("profile")])
            active = {_text(p.get("id")) for p in released if isinstance(p, dict)} if isinstance(released, list) else set()
            profiles = store.get("profiles", [])
            if not isinstance(profiles, list):
                raise ValueError("Invalid AI profiles")
            for raw in profiles:
                profile = _mapping(raw)
                yield {"id": _text(profile.get("id")), "name": _text(profile.get("name")),
                       "provider": _text(profile.get("provider")), "model": _text(profile.get("model")),
                       "host": urlsplit(_text(profile.get("base_url"), 2048)).hostname or "",
                       "plus_only": profile.get("plus_only") is True,
                       "published": profile.get("id") in active,
                       "default": profile.get("id") == published.get("default_id"),
                       "key_configured": bool(profile.get("api_key"))}
        elif name == "plus":
            store = self._read("PLUS_DB")
            yield {"id": "policy", **{key: _number(store.get(key)) for key in
                   ("free_question_limit", "plus_question_limit", "reset_seconds", "reset_anchor")}}
            offer = _mapping(store.get("offer") or {})
            yield {"id": "offer", "price": _text(offer.get("price"), 80),
                   "payment_configured": bool(self.backend.get("PLUS_PAYMENT_CODE")
                                              and Path(self.backend["PLUS_PAYMENT_CODE"]).is_file())}
        elif name == "moderation":
            rules = self._read("MODERATION_CONFIG")
            for level in ("light", "repeated", "medium", "severe"):
                if level not in rules:
                    continue
                rule = _mapping(rules[level])
                yield {"kind": "rule", "level": level, "message": _text(rule.get("message"), 4000),
                       "threshold": _number(rule.get("threshold")), "amount": _number(rule.get("amount")),
                       "unit": _text(rule.get("unit"), 40), "mode": _text(rule.get("mode"), 40)}
                words = rule.get("words", [])
                if not isinstance(words, list):
                    raise ValueError("Invalid moderation words")
                for word in words:
                    yield {"kind": "word", "level": level, "word": _text(word, 1000)}
            for identifier, raw in sorted(self._read("BAN_DB").items()):
                record = _mapping(raw)
                history = record.get("history", [])
                if not isinstance(history, list):
                    raise ValueError("Invalid moderation history")
                for raw_event in reversed(history):
                    event = _mapping(raw_event)
                    yield {"kind": "record", "id": identifier, "at": _number(event.get("at")),
                           "action": _text(event.get("action"), 80), "reason": _text(event.get("reason"), 4000),
                           "source": _text(event.get("source")), "mode": _text(event.get("mode"), 40),
                           "until": _number(event.get("until"))}

    def policy(self, kind):
        if kind not in {"agreement", "privacy"}:
            raise _NotFound()
        with self._db_lock():
            published = _mapping(self._read("POLICY_DB").get("published") or {})
            if not published.get(kind):
                raise _NotFound()
            result = {"id": kind, "title": "用户协议" if kind == "agreement" else "隐私政策",
                      "content": _text(published.get(kind), 200000), "version": _text(published.get("version")),
                      "published_at": _text(published.get("published_at"))}
            word = (published.get("word_documents") or {}).get(kind)
            if isinstance(word, dict):
                result["word_document"] = {field: word.get(field) for field in ("id", "name", "pages")}
            return {"document": result}


def _error(code, message, status):
    return jsonify(status="error", code=code, msg=message), status


def install_remote_admin(app, backend):
    # 注册可重复调用；所有业务路由要求内部 WSGI 安全标记，外部 HTTP 头不能伪造这一标记。
    existing = app.extensions.get(_BLUEPRINT)
    if existing is not None:
        return existing
    service = RemoteAdminService(backend)
    blueprint = Blueprint(_BLUEPRINT, __name__, url_prefix=PREFIX)

    @blueprint.before_request
    def authenticate():
        # 仅身份证明/密文交换以及通道内设备认证可匿名，其余读取和写入都需有效账号会话。
        if request.endpoint in {_BLUEPRINT + ".secure_identity", _BLUEPRINT + ".secure_exchange"}:
            if not service.enabled:
                return _error("NOT_FOUND", "远程管理未开启", 404)
            return None
        if not request.environ.get("jimi.secure_channel"):
            return _error("SECURE_CHANNEL_REQUIRED", "请通过加密管理连接登录。", 403)
        if request.endpoint in {_BLUEPRINT + ".device_" + name for name in ("claim", "status", "cancel", "challenge", "login")}:
            if not service.enabled:
                return _error("NOT_FOUND", "远程管理未开启", 404)
            return None
        return service.authorize()

    def endpoint(callback):
        @wraps(callback)
        def wrapped(*args, **kwargs):
            try:
                return jsonify(status="success", **callback(*args, **kwargs))
            except _PairingError as error:
                return _error(error.code, error.message, error.status)
            except AccountError as error:
                return _error(error.code, error.message, error.status)
            except FeedbackError as error:
                return _error(error.code, str(error), error.status)
            except _InvalidQuery:
                return _error("INVALID_QUERY", "分页或搜索参数无效", 400)
            except _NotFound:
                return _error("NOT_FOUND", "未找到对应内容", 404)
            except Exception:
                # Exception text can contain filesystem paths, credentials or content.
                return _error("ADMIN_UNAVAILABLE", "管理数据暂时不可用，请稍后重试", 503)
        return wrapped

    def read_portrait(identifier):
        reply = service.portrait(identifier)
        if request.args.get("detail_version") != "1":
            # Older controllers reject the entire page if a single label is unknown.
            portrait = reply["portrait"]
            portrait["labels"] = [row for row in portrait["labels"] if row["label"] in BASE_LABELS]
            reply.pop("interest_summary")
        return reply

    # 这些 GET 接口会由 ServerTransport._dispatch 在 Flask 内部派发。扩展详情时优先
    # 按选中对象另取一条，让目录保持小而有界。同步检查手机 load_detail 的分页参数，
    # 会话历史用 before / next_before，普通目录用 cursor / next_cursor。
    routes = [("/status", service.server_status), ("/users", service.users),
              ("/users/<identifier>", service.user), ("/rooms", service.rooms),
              ("/rooms/<path:identifier>/messages", service.messages), ("/groups", service.groups),
              ("/groups/<identifier>", service.group), ("/sections/<name>", service.sections),
              ("/sections/policies/<kind>", service.policy),
              ("/sections/<section>/<identifier>", service.review_detail),
              ("/sections/feedback/<identifier>/images/<int:position>", service.feedback_image),
              ("/sections/feedback/<identifier>/diagnostics", service.feedback_diagnostics),
              ("/review-counts", service.review_counts), ("/users/<identifier>/portrait", read_portrait)]
    for index, (path, callback) in enumerate(routes):
        blueprint.add_url_rule(path, f"read_{index}", endpoint(callback), methods=["GET"])

    def device_request():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise AccountError("手机验证请求无效。")
        return data

    @blueprint.post("/auth/device/claim", endpoint="device_claim")
    @endpoint
    def device_claim():
        data = device_request()
        return service.accounts.claim_device(data.get("code"), data.get("public_key"), data.get("device_name"), request.remote_addr)

    @blueprint.post("/auth/device/status", endpoint="device_status")
    @blueprint.post("/auth/device/cancel", endpoint="device_cancel")
    @endpoint
    def device_status():
        data = device_request()
        return service.accounts.device_pair_status(data.get("request_id"), data.get("poll_token"), cancel=request.endpoint.endswith(".device_cancel"))

    @blueprint.post("/auth/device/challenge", endpoint="device_challenge")
    @endpoint
    def device_challenge():
        data = device_request()
        return service.accounts.device_challenge(data.get("public_key"), request.environ.get("jimi.secure_channel_id"), request.remote_addr)

    @blueprint.post("/auth/device/login", endpoint="device_login")
    @endpoint
    def device_login():
        data = device_request()
        return service.accounts.device_login(data.get("public_key"), data.get("challenge"), data.get("signature"), request.environ.get("jimi.secure_channel_id"))

    @blueprint.post("/auth/device/unbind", endpoint="device_unbind")
    @endpoint
    def device_unbind():
        principal = g.remote_admin_principal
        service.accounts.revoke_device(principal["username"], actor=principal)
        return {"msg": "已解绑这台手机"}

    @blueprint.post("/auth/logout", endpoint="account_logout")
    @endpoint
    def account_logout():
        service.accounts.logout(request.headers.get("Authorization", "").split()[-1])
        return {"msg": "已退出管理连接"}

    @blueprint.get("/audit", endpoint="audit")
    @endpoint
    def audit():
        return service.audit_page(_query_index())

    from jimi_remote_actions import install_remote_actions
    install_remote_actions(blueprint, service)

    # Keep unknown paths and unsupported methods inside the authenticated namespace.
    @blueprint.route("", defaults={"unused": ""}, methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    @blueprint.route("/", defaults={"unused": ""}, methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    @blueprint.route("/<path:unused>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
    def not_found(unused):
        return _error("NOT_FOUND", "未找到该接口", 404)

    @app.after_request
    def private_response(response):
        if request.path == PREFIX or request.path.startswith(PREFIX + "/"):
            response.headers["Cache-Control"] = "no-store, private"
            response.headers["Pragma"] = "no-cache"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    from jimi_remote_transport import install_secure_transport
    service.secure_transport = install_secure_transport(blueprint, app, service)
    app.register_blueprint(blueprint)
    app.extensions[_BLUEPRINT] = service
    return service


class _RemoteDeviceConsole:
    # Tk 定时器只更新本地账号面板；窗口销毁必须取消 after，防止回调触碰已销毁控件。
    def __init__(self, panel, service, ctk, messagebox):
        import tkinter as tk
        self.panel, self.service, self.ctk, self.box = panel, service, ctk, messagebox
        self.store = service.accounts
        self.rows, self.requests = {}, {}
        self.detail = self.approval = None
        self.selected = self.approval_id = None
        self.shown = set()
        self.code_until = 0
        self.after_id = None

        ctk.CTkLabel(panel, text="管理员账号", font=("Microsoft YaHei", 16, "bold")).pack(anchor="w", pady=(16, 4))
        row = ctk.CTkFrame(panel, fg_color="transparent")
        row.pack(fill="x", pady=4)
        self.name = ctk.CTkEntry(row, placeholder_text="管理员昵称", height=36)
        self.name.pack(side="left", expand=True, fill="x", padx=(0, 8))
        ctk.CTkButton(row, text="创建管理员账号", command=self.create).pack(side="right")
        self.accounts_frame = ctk.CTkFrame(panel, fg_color="transparent")
        self.accounts_frame.pack(fill="x", pady=2)
        self.pending_frame = ctk.CTkFrame(panel, fg_color="transparent")
        self.pending_frame.pack(fill="x", pady=4)
        self.notice = ctk.CTkLabel(panel, text="", text_color="#A04434", wraplength=640)
        self.notice.pack(anchor="w")
        tk.Misc.bind(panel, "<Destroy>", self._destroyed, add="+")
        self.poll()

    def _destroyed(self, event):
        if event.widget is self.panel:
            if self.after_id is not None:
                self.panel.after_cancel(self.after_id)
                self.after_id = None
            for dialog in (self.detail, self.approval):
                if dialog and dialog.winfo_exists():
                    dialog.destroy()

    def poll(self):
        self.refresh()
        self.after_id = self.panel.after(1500, self.poll)

    def _error(self, error):
        return str(error) if isinstance(error, AccountError) else "无法读取或保存配对信息，请检查服务端数据目录。"

    def action(self, callback):
        try:
            callback()
        except (AccountError, ValueError, OSError, sqlite3.Error) as error:
            self.box.showerror("未能完成", self._error(error), parent=self.panel.winfo_toplevel())
        self.refresh()

    def create(self):
        def save():
            self.store.create_device_account(self.name.get())
            self.name.delete(0, "end")
        self.action(save)

    @staticmethod
    def _clear(frame):
        for widget in frame.winfo_children():
            widget.destroy()

    def refresh(self):
        try:
            rows = {a["username"]: a for a in self.store.list_accounts()}
            pending = {r["request_id"]: r for r in self.store.pending_devices()} if self.service.enabled else {}
        except (ValueError, OSError, sqlite3.Error) as error:
            self.notice.configure(text=self._error(error))
            return
        self.notice.configure(text="")
        if self.rows != rows:
            self.rows = rows
            self._clear(self.accounts_frame)
            for key, item in rows.items():
                status = "已停用" if not item["enabled"] else "已绑定" if item["paired"] else "未绑定"
                self.ctk.CTkButton(self.accounts_frame, text=f"{item['nickname']}   ·   {status}",
                    anchor="w", command=lambda k=key: self.open_detail(k)).pack(fill="x", pady=3)
        if self.requests != pending:
            self.requests = pending
            self.shown.intersection_update(pending)
            self._clear(self.pending_frame)
            for key, item in pending.items():
                self.ctk.CTkButton(self.pending_frame, text=f"审核绑定申请   {item['device_name']}",
                    command=lambda k=key: self.open_approval(k)).pack(fill="x", pady=2)
        if self.detail and self.detail.winfo_exists():
            if self.selected in rows:
                self.update_detail(rows[self.selected])
            else:
                self.close_detail()
        if self.approval and self.approval_id not in pending:
            self.close_approval()
        unseen = next((key for key in pending if key not in self.shown), None)
        if unseen is not None and not self.approval:
            self.open_approval(unseen)

    def close_detail(self):
        if self.detail is not None:
            self.detail.destroy()
        self.detail, self.selected, self.code_until = None, None, 0

    def open_detail(self, key):
        # 先打开所选管理员详情，再允许生成绑定码，避免创建账号时直接签发或误绑到其他账号。
        self.close_detail()
        item = self.rows.get(key)
        if item is None:
            return
        ctk = self.ctk
        self.detail = w = ctk.CTkToplevel(self.panel)
        self.selected = key
        w.title("管理员详情")
        w.transient(self.panel.winfo_toplevel())
        w.geometry("500x405")
        w.protocol("WM_DELETE_WINDOW", self.close_detail)
        row = ctk.CTkFrame(w, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(18, 6))
        self.nickname = ctk.CTkEntry(row, placeholder_text="管理员昵称")
        self.nickname.pack(side="left", expand=True, fill="x", padx=(0, 8))
        self.nickname.insert(0, item["nickname"])
        ctk.CTkButton(row, text="保存昵称", width=85,
            command=lambda: self.action(lambda: self.store.rename_nickname(key, self.nickname.get()))).pack(side="right")
        self.device_status = ctk.CTkLabel(w, text="", wraplength=450)
        self.device_status.pack(anchor="w", padx=18, pady=4)
        self.bind_button = ctk.CTkButton(w, text="绑定手机", command=self.binding)
        self.bind_button.pack(anchor="w", padx=18, pady=4)
        self.code = ctk.CTkLabel(w, text="", font=("Consolas", 35, "bold"))
        self.code.pack(anchor="w", padx=18)
        self.code_help = ctk.CTkLabel(w, text="", wraplength=455)
        self.code_help.pack(anchor="w", padx=18)
        row = ctk.CTkFrame(w, fg_color="transparent")
        row.pack(side="bottom", fill="x", padx=18, pady=16)
        self.enable_button = ctk.CTkButton(row, text="", width=96, command=lambda: self.action(
            lambda: self.store.set_enabled(key, not self.rows[key]["enabled"])))
        self.enable_button.pack(side="left")
        def delete():
            if self.box.askyesno("删除管理员", "删除这个管理员及其设备授权？", parent=w):
                self.action(lambda: self.store.delete(key))
        ctk.CTkButton(row, text="删除管理员", width=105, command=delete).pack(side="right")
        self.update_detail(item)
        w.lift()

    def update_detail(self, item):
        bound = bool(item["paired"])
        self.device_status.configure(text="已绑定手机 · " + item["device_name"] if bound else "尚未绑定手机")
        self.enable_button.configure(text="停用账号" if item["enabled"] else "启用账号")
        label = "解除手机绑定" if bound else "重新绑定手机" if item["ever_bound"] else "绑定手机"
        self.bind_button.configure(text=label, state="normal" if bound or (item["enabled"] and self.service.enabled) else "disabled")
        if self.code_until and (time.time() >= self.code_until or bound or not item["enabled"]
                                or not self.service.enabled or any(r["username"] == self.selected for r in self.requests.values())):
            self.code.configure(text="")
            self.code_help.configure(text="")
            self.code_until = 0

    def binding(self):
        # 点击后先刷新绑定代次；已绑定只能确认解绑，未绑定才发码，不把过时按钮解释成新授权。
        key = self.selected
        # A phone may have unbound itself since the last UI refresh. Do not
        # turn a stale unbind click into an unintended new pairing code.
        was_bound = self.rows[key]["paired"]
        self.refresh()
        if key not in self.rows or was_bound != self.rows[key]["paired"]:
            return
        if was_bound:
            generation = self.rows[key]["generation"]
            if self.box.askyesno("手机绑定", "是否要解除绑定？", parent=self.detail):
                self.action(lambda: self.store.revoke_device(key, expected_generation=generation))
        else:
            def issue():
                issued = self.store.issue_device_code(key)
                self.code_until = issued["expires_at"]
                self.code.configure(text=issued["code"])
                expiry = time.strftime("%H:%M:%S", time.localtime(self.code_until))
                self.code_help.configure(text=f"在手机管理端输入此码。有效至 {expiry}。")
            self.action(issue)

    def close_approval(self):
        if self.approval:
            self.approval.destroy()
        self.approval, self.approval_id = None, None

    def open_approval(self, key):
        # 设备名来自手机，不能单独信任；必须人工对照双方六位核对码后批准对应申请 ID。
        item = self.requests.get(key)
        if not item:
            return
        self.close_approval()
        ctk = self.ctk
        self.approval = w = ctk.CTkToplevel(self.panel)
        self.approval_id = key
        self.shown.add(key)
        w.title("审核手机绑定申请")
        w.transient(self.panel.winfo_toplevel())
        w.protocol("WM_DELETE_WINDOW", self.close_approval)
        ctk.CTkLabel(w, text=item["device_name"], wraplength=430,
            font=("Microsoft YaHei", 25, "bold")).pack(padx=20, pady=(22, 4))
        ctk.CTkLabel(w, text="申请绑定管理员 · " + item["nickname"]).pack(padx=20)
        ctk.CTkLabel(w, text=item["comparison_code"], font=("Consolas", 38, "bold")).pack(padx=20, pady=6)
        ctk.CTkLabel(w, text="核对这六位数字与手机上显示的核对码完全一致后，再允许绑定。",
                     wraplength=410).pack(padx=20)
        row = ctk.CTkFrame(w, fg_color="transparent")
        row.pack(padx=20, pady=18)
        ctk.CTkButton(row, text="拒绝", width=90,
                      command=lambda: self.action(lambda: self.store.reject_device(key))).pack(side="left", padx=4)
        ctk.CTkButton(row, text="核对一致，允许绑定",
                      command=lambda: self.action(lambda: self.store.approve_device(key))).pack(side="left", padx=4)
        w.lift()


def build_remote_admin_tab(parent, service):
    # 此处只建立本机管理 UI；创建管理员和批准设备没有网络注册入口，日志显示不回放业务动作。
    """Local-only account creation; no account registration exists on the network."""
    import customtkinter as ctk
    from tkinter import messagebox

    panel = ctk.CTkScrollableFrame(parent, fg_color="transparent")
    panel.pack(fill="both", expand=True, padx=22, pady=18)
    if service.accounts is None:
        ctk.CTkLabel(panel, text="管理账号数据库无法读取，远程管理已关闭。原文件已保留，普通聊天不受影响。",
                    wraplength=700, justify="left").pack(anchor="w", pady=10)
        return panel
    ctk.CTkLabel(panel, text="远程管理", font=("Microsoft YaHei", 22, "bold")).pack(anchor="w", pady=(0, 10))
    ctk.CTkLabel(panel, text="创建管理员后，点开账号并选择“绑定手机”。在本机核对并批准申请后，这台手机即可使用远程管理。",
                wraplength=700, justify="left").pack(anchor="w", pady=(0, 10))
    state = ctk.CTkLabel(panel, text="")
    state.pack(anchor="w")

    def notify_error(error):
        messagebox.showerror("未能完成", str(error) if isinstance(error, AccountError)
                             else "无法保存，请检查服务端目录是否可写。", parent=panel.winfo_toplevel())

    def refresh_state():
        if not service.enabled:
            state.configure(text="远程管理已关闭", text_color="gray")
            return
        try:
            service.secure_transport.identity()
        except ValueError as error:
            state.configure(text=str(error), text_color="#C44E38")
            return
        state.configure(text="远程管理已开启", text_color="#34C759")

    def toggle():
        try:
            service.set_enabled(bool(switch.get()))
        except (OSError, ValueError) as error:
            switch.select() if service.enabled else switch.deselect()
            notify_error(error)
        refresh_state()
        devices.refresh()

    switch = ctk.CTkSwitch(panel, text="允许远程管理", command=toggle)
    switch.pack(anchor="w", pady=10)
    if service.enabled:
        switch.select()
    devices = _RemoteDeviceConsole(panel, service, ctk, messagebox)

    ctk.CTkLabel(panel, text="管理记录", font=("Microsoft YaHei", 16, "bold")).pack(anchor="w", pady=(16, 5))
    ctk.CTkLabel(panel, text="每次成功登录记录一次；实际操作记录账号、操作、对象和结果。",
                wraplength=700, justify="left", text_color="gray").pack(anchor="w", pady=4)
    audit_text = ctk.CTkTextbox(panel, height=220)
    audit_text.pack(fill="x", pady=5)
    audit_text.configure(state="disabled")
    cursor = {"value": 0, "more": True}

    def load_audit(reset=False):
        if reset:
            cursor.update(value=0, more=True)
        if not cursor["more"]:
            return
        result = service.accounts.audit_page(cursor["value"])
        audit_text.configure(state="normal")
        if reset:
            audit_text.delete("1.0", "end")
        for item in result["items"]:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(item["at"]))
            suffix = " · 对象：" + item["target"] if item["target"] else ""
            audit_text.insert("end", stamp + "  " + item["message"] + suffix + "\n")
        audit_text.configure(state="disabled")
        cursor.update(value=result["next_cursor"], more=result["has_more"])
        more_button.configure(state="normal" if cursor["more"] else "disabled")

    buttons = ctk.CTkFrame(panel, fg_color="transparent")
    buttons.pack(fill="x", pady=5)
    ctk.CTkButton(buttons, text="查看最新记录", command=lambda: load_audit(True), width=150).pack(side="left", padx=(0, 8))
    more_button = ctk.CTkButton(buttons, text="再加载 10 条", command=load_audit, width=150)
    more_button.pack(side="left")
    ctk.CTkLabel(panel, text="迁移时复制整个服务端文件夹，保留管理账号数据库、更新签名密钥和管理通道证书。",
                wraplength=700, justify="left", text_color="gray").pack(anchor="w", pady=10)
    refresh_state()
    return panel
