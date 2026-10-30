"""Opt-in, read-only remote administration with server-enforced small pages.

The desktop server supplies its existing globals as a backend. Importing this
module never imports the GUI entry point, opens its databases or starts HTTP.
"""
from __future__ import annotations

from contextlib import nullcontext
from functools import wraps
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time
from urllib.parse import urlsplit

from flask import Blueprint, jsonify, request


PAGE_SIZE = 10
PREFIX = "/api/admin/v1"
_BLUEPRINT = "jimi_remote_admin"
_KEY_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
_MISSING = object()
_SECTION_TITLES = {"announcements": "公告", "policies": "用户协议与隐私政策",
                   "updates": "更新发布", "ai": "AI 服务", "plus": "Plus 状态",
                   "moderation": "违禁词与封禁记录", "videos": "视频与信息库"}


class _InvalidQuery(ValueError):
    pass


class _NotFound(LookupError):
    pass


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
    def __init__(self, backend):
        self.backend = backend
        self.started_at = time.monotonic()
        self._lock = threading.RLock()
        self._status_lock = threading.Lock()
        self._status_cache = None
        self._status_until = 0
        self.config_path = Path(backend["BASE_DIR"]) / "remote_admin_settings.json"
        self._enabled, self._key, self.config_error = False, "", False
        try:
            if self.config_path.exists():
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                if (not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != 1
                        or type(data.get("enabled")) is not bool
                        or not isinstance(data.get("key"), str)
                        or not _KEY_PATTERN.fullmatch(data["key"])):
                    raise ValueError("Invalid remote configuration")
                self._enabled, self._key = data["enabled"], data["key"]
            else:
                self._key = secrets.token_hex(32)
                self._save_locked(False, self._key)
        except (OSError, ValueError, TypeError):
            # Never silently replace an unreadable key or enable a broken config.
            self._enabled, self._key, self.config_error = False, "", True

    @property
    def enabled(self):
        with self._lock:
            return self._enabled

    def local_key(self):
        """For the local server console only; never included in an API response."""
        with self._lock:
            return self._key

    def _save_locked(self, enabled, key):
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix=".remote-admin-", suffix=".tmp",
                                             dir=self.config_path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump({"schema": 1, "enabled": enabled, "key": key}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.config_path)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)

    def set_enabled(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        with self._lock:
            if not self._key:
                raise ValueError("Remote configuration unavailable")
            self._save_locked(enabled, self._key)
            self._enabled = enabled
            self.config_error = False

    def rotate_key(self):
        with self._lock:
            key = secrets.token_hex(32)
            self._save_locked(self._enabled, key)
            self._key, self.config_error = key, False
            return key

    @staticmethod
    def is_admin_endpoint(endpoint):
        return isinstance(endpoint, str) and endpoint.startswith(_BLUEPRINT + ".")

    def authorize(self):
        with self._lock:
            enabled, key = self._enabled, self._key
        if not enabled:
            return _error("NOT_FOUND", "未找到该接口", 404)
        header = request.headers.get("Authorization", "")
        pieces = header.split()
        supplied = pieces[1] if len(pieces) == 2 and pieces[0].casefold() == "bearer" else ""
        # Only an explicit header is accepted; account headers and query keys do nothing.
        if (not _KEY_PATTERN.fullmatch(supplied)
                or not hmac.compare_digest(supplied.encode("ascii"), key.encode("ascii"))):
            response, code = _error("ADMIN_UNAUTHORIZED", "管理凭据无效", 401)
            response.headers["WWW-Authenticate"] = "Bearer"
            return response, code
        return None

    def _db_lock(self):
        return self.backend.get("DB_LOCK") or nullcontext()

    def _read(self, name, default=None):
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
        return _mapping(value) if isinstance(default, dict) else value

    def _online(self, identifier, now):
        stamp = _number(self.backend.get("online_users_map", {}).get(identifier))
        timeout = _number(self.backend.get("ONLINE_TIMEOUT"), 45)
        return stamp, stamp is not None and 0 <= now - stamp < timeout

    def _user_index(self, identifier, profiles, uids, now):
        _, online = self._online(identifier, now)
        return {"id": identifier, "nickname": _text(profiles.get(identifier)) or identifier,
                "uid": _text(uids.get(identifier), 80), "online": online}

    def server_status(self):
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

    def user(self, identifier):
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
        with self._db_lock():
            page = _page(self._section_records(name), cursor)
        return {"title": _SECTION_TITLES[name], **page}

    def _section_records(self, name):
        if name == "videos":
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
            return {"document": {"id": kind, "title": "用户协议" if kind == "agreement" else "隐私政策",
                                 "content": _text(published.get(kind), 200000),
                                 "version": _text(published.get("version")),
                                 "published_at": _text(published.get("published_at"))}}


def _error(code, message, status):
    return jsonify(status="error", code=code, msg=message), status


def install_remote_admin(app, backend):
    existing = app.extensions.get(_BLUEPRINT)
    if existing is not None:
        return existing
    service = RemoteAdminService(backend)
    blueprint = Blueprint(_BLUEPRINT, __name__, url_prefix=PREFIX)

    @blueprint.before_request
    def authenticate():
        return service.authorize()

    def endpoint(callback):
        @wraps(callback)
        def wrapped(*args, **kwargs):
            try:
                return jsonify(status="success", **callback(*args, **kwargs))
            except _InvalidQuery:
                return _error("INVALID_QUERY", "分页或搜索参数无效", 400)
            except _NotFound:
                return _error("NOT_FOUND", "未找到对应内容", 404)
            except Exception:
                # Exception text can contain filesystem paths, credentials or content.
                return _error("ADMIN_UNAVAILABLE", "管理数据暂时不可用，请稍后重试", 503)
        return wrapped

    routes = [("/status", service.server_status), ("/users", service.users),
              ("/users/<identifier>", service.user), ("/rooms", service.rooms),
              ("/rooms/<path:identifier>/messages", service.messages), ("/groups", service.groups),
              ("/groups/<identifier>", service.group), ("/sections/<name>", service.sections),
              ("/sections/policies/<kind>", service.policy)]
    for index, (path, callback) in enumerate(routes):
        blueprint.add_url_rule(path, f"read_{index}", endpoint(callback), methods=["GET"])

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

    app.register_blueprint(blueprint)
    app.extensions[_BLUEPRINT] = service
    return service


def build_remote_admin_tab(parent, service):
    """The only place that can enable administration or reveal/copy its key."""
    import customtkinter as ctk
    from tkinter import messagebox

    panel = ctk.CTkFrame(parent, fg_color="transparent")
    panel.pack(fill="both", expand=True, padx=22, pady=18)
    ctk.CTkLabel(panel, text="远程管理", font=("Microsoft YaHei", 22, "bold")).pack(anchor="w", pady=(0, 10))
    ctk.CTkLabel(panel, text="只读查看服务器状态。聊天记录每次加载10条，用户详情仅在点开后读取。",
                wraplength=700, justify="left").pack(anchor="w", pady=(0, 16))
    state = ctk.CTkLabel(panel, text="")
    state.pack(anchor="w", pady=8)
    key = ctk.CTkEntry(panel, show="●", height=38)
    key.pack(fill="x", pady=10)
    key.insert(0, service.local_key())
    key.configure(state="readonly")

    def refresh():
        if service.config_error:
            state.configure(text="配置无法读取，远程管理已关闭。请在本机轮换管理密钥后重新开启。", text_color="#FF9500")
        else:
            state.configure(text="远程管理已开启" if service.enabled else "远程管理已关闭",
                            text_color="#34C759" if service.enabled else "gray")

    def toggle():
        try:
            service.set_enabled(bool(switch.get()))
        except (OSError, ValueError):
            switch.select() if service.enabled else switch.deselect()
            messagebox.showerror("保存失败", "无法保存远程管理配置，请检查服务端目录是否可写。", parent=panel.winfo_toplevel())
        refresh()

    switch = ctk.CTkSwitch(panel, text="允许远程只读管理", command=toggle)
    switch.pack(anchor="w", pady=12)
    if service.enabled:
        switch.select()
    actions = ctk.CTkFrame(panel, fg_color="transparent")
    actions.pack(fill="x", pady=12)

    def copy_key():
        if not service.local_key():
            return
        panel.clipboard_clear()
        panel.clipboard_append(service.local_key())
        state.configure(text="管理密钥已复制")

    def rotate():
        if not messagebox.askyesno("轮换管理密钥", "旧密钥将立即失效，需要在远程管理程序中重新填写。确定继续？", parent=panel.winfo_toplevel()):
            return
        try:
            value = service.rotate_key()
            key.configure(state="normal")
            key.delete(0, "end")
            key.insert(0, value)
            key.configure(state="readonly")
        except (OSError, ValueError):
            messagebox.showerror("轮换失败", "无法保存管理密钥，请检查服务端目录是否可写。", parent=panel.winfo_toplevel())
        refresh()

    ctk.CTkButton(actions, text="复制管理密钥", command=copy_key, width=150).pack(side="left", padx=(0, 12))
    ctk.CTkButton(actions, text="轮换管理密钥", command=rotate, width=150).pack(side="left")
    ctk.CTkLabel(panel, text="远程程序填写服务器公网地址与此管理密钥。移动服务器时请一并复制 remote_admin_settings.json。\n管理密钥不会通过接口下发；公网连接请使用 HTTPS。",
                wraplength=700, justify="left", text_color="gray").pack(anchor="w", pady=18)
    refresh()
    return panel
