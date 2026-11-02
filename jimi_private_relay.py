"""Short-lived, memory-only forwarding for the native one-to-one TLS channel."""
from __future__ import annotations

import base64
from collections import deque
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import re
import threading
import time

from flask import jsonify, request

from jimi_ban_appeals_server import AccountProof


class RelayError(ValueError):
    def __init__(self, message, code="PRIVATE_CHAT_INVALID", status=400):
        super().__init__(message)
        self.code, self.status = code, status


class RelayDirectory:
    """Read-only ACL projections under the server's DB_LOCK. Never cache chat data."""
    def __init__(self, *, users, uids, friends, bans, policies, clock=time.time):
        self.paths = {key: Path(value) for key, value in (
            ("users", users), ("uids", uids), ("friends", friends), ("bans", bans), ("policies", policies))}
        self.cache = {}
        self.clock = clock

    @staticmethod
    def _stamp(st):
        # os.replace can preserve both the apparent timestamp and file size.
        return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

    @staticmethod
    def _error():
        return RelayError("账号或权限数据暂时无法读取，请稍后重试", "PRIVATE_CHAT_ACL_UNAVAILABLE", 503)

    def _get(self, key):
        path = self.paths[key]
        try:
            stamp = self._stamp(path.stat())
        except FileNotFoundError:
            # A fresh installation may never have published policies or banned
            # anyone. A previously observed restrictions file disappearing
            # must not turn its prior denials into allows.
            if key not in self.cache and key in {"bans", "policies"}:
                return {} if key == "bans" else ("", frozenset())
            raise self._error() from None
        except OSError:
            raise self._error() from None
        if key not in self.cache or self.cache[key][0] != stamp:
            try:
                with path.open(encoding="utf-8") as stream:
                    # Windows handle/path stat can disagree on ctime after
                    # os.replace; compare identity/size/mtime on the handle.
                    if self._stamp(os.fstat(stream.fileno()))[:4] != stamp[:4]:
                        raise self._error()
                    data = json.load(stream)
                value = self._project(key, data)
                if self._stamp(path.stat()) != stamp:
                    raise self._error()
            except (OSError, TypeError, ValueError, KeyError, OverflowError, RecursionError):
                # Memoize failure for this exact filesystem revision, never
                # continue authorizing with a stale valid projection.
                value = None
            self.cache[key] = (stamp, value)
        value = self.cache[key][1]
        if value is None:
            raise self._error()
        return value

    @staticmethod
    def _project(key, data):
        if not isinstance(data, dict):
            raise ValueError()
        if key in ("users", "uids"):
            values = data if key == "users" else data["accounts"]
            if not isinstance(values, dict) or not all(isinstance(s, str) for s in values.values()):
                raise ValueError()
            return values
        if key == "friends":
            if not all(isinstance(members, list) and all(isinstance(m, str) for m in members)
                       for members in data.values()):
                raise ValueError()
            return {phone: frozenset(members) for phone, members in data.items()}
        if key == "bans":
            expiries = {}
            for phone, record in data.items():
                if not isinstance(record, dict) or isinstance(record.get("until"), bool):
                    raise ValueError()
                until = float(record["until"])
                revoked = record.get("revoked_at")
                if isinstance(revoked, bool):
                    raise ValueError()
                revoked = 0 if revoked is None else float(revoked)
                if not math.isfinite(until) or not math.isfinite(revoked) or min(until, revoked) < 0:
                    raise ValueError()
                if not revoked:
                    expiries[phone] = until
            return expiries
        accepted, published = data["acceptances"], data["published"]
        if not isinstance(accepted, dict):
            raise ValueError()
        if published is None:
            return "", frozenset()
        if not isinstance(published, dict) or not all(isinstance(published.get(k), str) and published[k].strip()
                                                      for k in ("version", "agreement", "privacy")):
            raise ValueError()
        version = published["version"]
        # Missing or malformed individual acknowledgements grant no access.
        return version, frozenset(p for p, ack in accepted.items() if isinstance(ack, dict)
                                  and ack.get("version") == version)

    def users(self):
        return self._get("users")

    def uids(self):
        return self._get("uids")

    def friends(self):
        return self._get("friends")

    def allowed(self, phone):
        until = self._get("bans").get(phone, 0)
        version, accepted = self._get("policies")
        return until <= self.clock() and (not version or phone in accepted)


_HEX = re.compile(r"[0-9a-f]{32}\Z")
_CHUNK = 16 * 1024
_TTL = 75
_MAX_ROOMS = 128


def _id(value):
    if not isinstance(value, str) or not _HEX.fullmatch(value):
        raise RelayError("请求标识无效")
    return value


@dataclass
class _Pipe:
    chunks: deque = field(default_factory=deque)
    first: int = 0

    def write(self, index, chunk):
        offset = index - self.first
        if offset == len(self.chunks):
            if len(self.chunks) >= 8:
                raise RelayError("对方尚未取走待转发数据", "PRIVATE_CHAT_BUSY", 429)
            self.chunks.append(chunk)
        elif offset > len(self.chunks) or (offset >= 0 and self.chunks[offset] != chunk):
            raise RelayError("转发顺序已变化", "PRIVATE_CHAT_ORDER", 409)
        return {"next": index + 1}

    def read(self, index):
        offset = index - self.first
        if offset not in (0, 1) or offset > len(self.chunks):
            raise RelayError("转发顺序已变化", "PRIVATE_CHAT_ORDER", 409)
        if offset:
            self.chunks.popleft()
            self.first += 1
        return {"index": index, "data": base64.b64encode(self.chunks[0]).decode("ascii") if self.chunks else ""}


@dataclass
class _Room:
    id: str
    people: tuple
    uids: tuple
    devices: list
    seen: list
    pipes: tuple = field(default_factory=lambda: (_Pipe(), _Pipe()))

    def view(self, side):
        state = "accepted" if self.devices[1] else ("incoming" if side else "outgoing")
        return {"session": self.id, "peer": self.people[1-side], "initiator": side == 0, "state": state}


class PrivateRelay:
    def __init__(self, *, db_lock, users, uids, friends, allowed, now=time.monotonic):
        self.db_lock, self.uids, self.friends, self.allowed, self.now = db_lock, uids, friends, allowed, now
        self.proof = AccountProof(db_lock, users, uids, scope="private_chat",
                                  error_code="PRIVATE_CHAT_AUTH", error_type=RelayError)
        self.condition = threading.Condition()
        self.rooms = {}
        self.by_user = {}
        self.sweeping = False
        self.attempts = {}

    def _drop(self, room):
        self.rooms.pop(room.id, None)
        for person, pipe in zip(room.people, room.pipes):
            self.by_user.pop(person, None)
            pipe.chunks.clear()

    def _expire(self):
        now = self.now()
        for room in tuple(self.rooms.values()):
            if now >= min(room.seen) + _TTL:
                self._drop(room)

    def _sweep(self):
        with self.condition:
            try:
                while self.rooms:
                    self._expire()
                    if self.rooms:
                        deadline = min(min(r.seen) for r in self.rooms.values()) + _TTL
                        self.condition.wait(max(0, deadline - self.now()))
            finally:
                self.sweeping = False

    def close(self):
        with self.condition:
            for room in tuple(self.rooms.values()):
                self._drop(room)
            self.attempts.clear()
            self.condition.notify_all()

    def _check_pair(self, a, b):
        directory = self.uids()
        friends = self.friends()
        if (a == b or not directory.get(a) or not directory.get(b) or b not in friends.get(a, ())
                or a not in friends.get(b, ()) or not self.allowed(a) or not self.allowed(b)):
            raise RelayError("当前不能与该好友开启临时加密聊天", "PRIVATE_CHAT_DENIED", 403)
        return directory[a], directory[b]

    def _grant(self, phone, password, source):
        # Only issue a scoped grant after password verification, with a bounded retry window.
        with self.condition:
            now = self.now()
            start, count = self.attempts.get(source, (now, 0))
            if now - start >= 300:
                start, count = now, 0
            if count >= 8:
                raise RelayError("请稍后再试", "PRIVATE_CHAT_BUSY", 429)
            if len(self.attempts) >= 2048 and source not in self.attempts:
                self.attempts = {k: v for k, v in self.attempts.items() if now - v[0] < 300}
                if len(self.attempts) >= 2048:
                    raise RelayError("请稍后再试", "PRIVATE_CHAT_BUSY", 429)
            self.attempts[source] = start, count + 1
        with self.db_lock:
            _, _, token = self.proof.authenticate({"phone": phone, "password": password})
            if not self.allowed(phone):
                raise RelayError("当前账号不能使用密聊", "PRIVATE_CHAT_DENIED", 403)
        with self.condition:
            self.attempts.pop(source, None)
        return {"private_chat_token": token}

    def _invite(self, phone, device, room, data):
        peer, identifier = data.get("peer"), _id(data.get("session"))
        if not isinstance(peer, str) or not 1 <= len(peer) <= 128:
            raise RelayError("好友账号无效")
        ids = self._check_pair(phone, peer)
        if room and (room.id, room.people, room.devices[0], room.uids) == (identifier, (phone, peer), device, ids):
            return room.view(0)
        if room or peer in self.by_user or identifier in self.rooms or len(self.rooms) >= _MAX_ROOMS:
            raise RelayError("对方或本机暂时不可用", "PRIVATE_CHAT_BUSY", 409)
        now = self.now()
        room = _Room(identifier, (phone, peer), ids, [device, None], [now, now])
        self.rooms[identifier] = room
        self.by_user[phone] = self.by_user[peer] = identifier
        if not self.sweeping:
            self.sweeping = True
            threading.Thread(target=self._sweep, name="jimi-transient-relay", daemon=True).start()
        self.condition.notify_all()
        return room.view(0)

    def _transfer(self, op, room, side, data):
        index = data.get("index")
        if type(index) is not int or not 0 <= index < 2**53:
            raise RelayError("转发序号无效")
        if op == "read":
            result = room.pipes[1 - side].read(index)
        else:
            encoded = data.get("data")
            if not isinstance(encoded, str) or not 1 <= len(encoded) <= 4 * ((_CHUNK + 2) // 3):
                raise RelayError("转发数据大小无效")
            try:
                chunk = base64.b64decode(encoded, validate=True)
            except ValueError:
                raise RelayError("转发数据格式无效") from None
            if not 0 < len(chunk) <= _CHUNK:
                raise RelayError("转发数据大小无效")
            result = room.pipes[side].write(index, chunk)
        room.seen[side] = self.now()
        return result

    def dispatch(self, op, data, bearer, source=""):
        if not isinstance(data, dict):
            raise RelayError("请求格式无效")
        phone = data.get("phone")
        if op == "grant":
            return self._grant(phone, data.get("password"), source)

        device = _id(data.get("device"))
        if op not in {"poll", "invite", "accept", "read", "write", "leave"}:
            raise RelayError("未知请求")
        with self.db_lock:
            self.proof.authenticate({"phone": phone, "private_chat_token": bearer})
            with self.condition:
                self._expire()
                room = self.rooms.get(self.by_user.get(phone))
                if op == "leave":
                    if room and room.id == _id(data.get("session")):
                        side = room.people.index(phone)
                        if room.devices[side] in (None, device):
                            self._drop(room)
                            self.condition.notify_all()
                    return {"state": "idle"}
                if not self.allowed(phone):
                    if room:
                        self._drop(room)
                    raise RelayError("当前账号不能使用密聊", "PRIVATE_CHAT_DENIED", 403)
                if op == "invite":
                    return self._invite(phone, device, room, data)
                if room:
                    try:
                        if self._check_pair(*room.people) != room.uids:
                            raise RelayError("会话已结束", "PRIVATE_CHAT_ENDED", 410)
                    except RelayError:
                        self._drop(room)
                        raise
                side = room.people.index(phone) if room else None
                if op == "poll":
                    return room.view(side) if room and room.devices[side] in (None, device) else {"state": "idle"}
                if not room or room.id != _id(data.get("session")) or room.devices[side] not in (None, device):
                    raise RelayError("会话已结束", "PRIVATE_CHAT_ENDED", 410)
                if op == "accept" and side == 1:
                    if not room.devices[1]:
                        room.devices[1] = device
                        room.seen[:] = [self.now()] * 2
                    return room.view(side)
                if not room.devices[1] or op not in ("read", "write"):
                    raise RelayError("好友尚未同意密聊", "PRIVATE_CHAT_PENDING", 409)
                return self._transfer(op, room, side, data)

    def install(self, app):
        self.proof.install(app)

        @app.post("/api/private_chat/<op>")
        def private_chat_relay(op):
            try:
                if request.content_length is None or request.content_length > 32*1024:
                    raise RelayError("请求大小无效", status=413)
                auth = request.headers.get("Authorization", "")
                token = auth[7:] if auth.startswith("Bearer ") else ""
                value = self.dispatch(op, request.get_json(silent=True), token, request.remote_addr or "")
                response = jsonify(status="success", **value)
            except RelayError as exc:
                response = jsonify(status="error", code=exc.code, msg=str(exc))
                response.status_code = exc.status
            except (OSError, ValueError, TypeError, KeyError):
                response = jsonify(status="error", msg="临时转发暂时不可用")
                response.status_code = 503
            response.headers["Cache-Control"] = "no-store, private"
            return response
