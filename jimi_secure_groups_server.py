"""HTTPS account gate and durable, device-scoped MLS delivery service.

The delivery service sees membership and traffic metadata. Only the mobile MLS
implementation can authenticate an MLS commit or decrypt an application frame.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
from contextlib import closing
from typing import Callable, ContextManager, NamedTuple, Protocol, TypedDict

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from flask import Blueprint, Flask, Response, jsonify, request
from itsdangerous import BadData, URLSafeTimedSerializer

from jimi_ban_appeals_server import AccountProof


class VaultRequest(TypedDict, total=False):
    """各操作共用的线上字段。入口收到的是未校验的 JSON，仍须在各分支验证类型与范围。"""
    seq: int
    previous_key: str
    group: str
    kid: str
    mls: str
    id: int
    after: int
    add: str
    remove: str
    welcome: str
    welcome_signature: str
    blob: str
    part: int
    parts: int
    cipher: str


class VaultFrame(TypedDict, total=False):
    id: int
    mls: str
    actor: str
    add: str
    remove: str
    owner_before: str
    retired: bool
    owner_after: str


class _Membership(NamedTuple):
    owner: str
    epoch: int
    since: int


class _Directory(Protocol):
    def users(self) -> dict: ...
    def uids(self) -> dict: ...
    def allowed(self, phone: str) -> bool: ...


Reply = dict[str, object]


class VaultError(ValueError):
    def __init__(self, message: str = "加密群请求无效", code: str = "VAULT_INVALID", status: int = 400) -> None:
        super().__init__(message)
        self.code, self.status = code, status
        self.details = {}


def denied() -> VaultError:
    return VaultError("此设备未获授权", "VAULT_DEVICE_DENIED", 403)


def identifier(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{32}", value):
        raise VaultError()
    return value


def room_tag(key: str, gid: str) -> str:
    return hashlib.sha256(("JIMI vault purge v1\0" + key + "\0" + gid).encode("ascii")).hexdigest()


def binary(value: object, maximum: int) -> bytes:
    if not isinstance(value, str) or not 1 <= len(value) <= ((maximum + 2) // 3) * 4:
        raise VaultError()
    try:
        result = base64.b64decode(value, validate=True)
    except ValueError as exc:
        raise VaultError() from exc
    if not 1 <= len(result) <= maximum or base64.b64encode(result).decode("ascii") != value:
        raise VaultError()
    return result


def public_key(value: object) -> ec.EllipticCurvePublicKey:
    raw = binary(value, 65)
    if len(raw) != 65 or raw[0] != 4:
        raise VaultError()
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    except ValueError as exc:
        raise VaultError() from exc


def vector(raw: bytes, offset: int) -> tuple[bytes, int]:
    """Read a canonical MLS variable-length vector (RFC 9420 section 2.1.2)."""
    if offset >= len(raw):
        raise VaultError()
    width = 1 << (raw[offset] >> 6)
    if width > 4 or offset + width > len(raw):
        raise VaultError()
    size = int.from_bytes(raw[offset:offset + width], "big") & ((1 << (8 * width - 2)) - 1)
    if (width == 2 and size < 64) or (width == 4 and size < 16384):
        raise VaultError()
    offset += width
    if size > len(raw) - offset:
        raise VaultError()
    return raw[offset:offset + size], offset + size


# 服务端只解析投递需要的 MLS 外层字段，检查群标识、密钥代次及帧类型。
# 帧通过这里并不代表消息已被客户端接受，具体 MLS 验证与解密仍由成员设备完成。
def private_frame(encoded: object, group: str, epoch: int, kind: int) -> bytes:
    raw = binary(encoded, 128 * 1024)
    public_commit = kind == 3 and raw[:4] == bytes.fromhex("00010001")
    if raw[:4] != bytes.fromhex("00010002") and not public_commit:
        raise VaultError("需要 MLS 1.0 PrivateMessage")
    group_id, pos = vector(raw, 4)
    if group_id.hex() != group or len(raw) < pos + 9:
        raise VaultError()
    if int.from_bytes(raw[pos:pos + 8], "big") != epoch:
        raise VaultError("群密钥已更新，请重新同步", "VAULT_CONFLICT", 409)
    if public_commit:
        # Member Sender is a one-byte tag plus a four-byte leaf index.
        # The MLS endpoint must validate transcript, signature and membership MAC.
        if raw[pos + 8] != 1 or len(raw) < pos + 14:
            raise VaultError()
        aad, tail = vector(raw, pos + 13)
        if aad or len(raw) <= tail + 32 or raw[tail] != 3:
            raise VaultError()
        return raw
    if raw[pos + 8] != kind:
        raise VaultError()
    aad, pos = vector(raw, pos + 9)
    sender, pos = vector(raw, pos)
    body, pos = vector(raw, pos)
    if aad or len(sender) < 16 or len(body) < 16 or pos != len(raw):
        raise VaultError()
    return raw


# 加密群和云端朗读都使用这一入口检查传输来源。若手机能访问普通接口却在这里失败，
# 核对 HTTPS 终止位置和本机反向代理配置，不要把普通隧道的回环地址视为传输证明。
def transport_peer() -> str:
    if request.is_secure:
        return request.remote_addr or "unknown"
    # Ordinary JIMI can also receive loopback traffic through FRP; trusting only
    # the source address or X-Forwarded-Proto would expose passwords over HTTP.
    token = os.getenv("JIMI_VAULT_TLS_PROXY_TOKEN", "")
    supplied = request.headers.get("X-Jimi-Tls-Proxy", "")
    if (request.remote_addr in ("127.0.0.1", "::1") and len(token) >= 32
            and hmac.compare_digest(token.encode(), supplied.encode())
            and request.headers.get("X-Forwarded-Proto") == "https"):
        try:
            return str(ipaddress.ip_address(request.headers.get("X-Real-IP", "")))
        except ValueError:
            return "local-tls-proxy"
    raise VaultError("加密群需要受信任的 HTTPS 连接", "VAULT_HTTPS_REQUIRED", 403)


class SecureGroups:
    def __init__(self, path: str | os.PathLike, directory: _Directory, lock: ContextManager,
                 enabled: Callable[[str], bool]) -> None:
        self.path, self.directory, self.lock, self.enabled = path, directory, lock, enabled
        self.proof = AccountProof(lock, directory.users, directory.uids, scope="vault",
                                  max_age=900, error_code="VAULT_PASSWORD_INVALID", error_type=VaultError)
        self.signer = URLSafeTimedSerializer(secrets.token_bytes(32), salt="jimi-vault-device-v1")
        self.attempts = {}
        self.schema_lock = threading.Lock()
        self.ready = False

    def database(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        try:
            with self.schema_lock:
                if not self.ready:
                    db.executescript("""
                    CREATE TABLE IF NOT EXISTS devices (
                        key TEXT PRIMARY KEY, uid TEXT NOT NULL, active INTEGER NOT NULL, seq INTEGER NOT NULL);
                    CREATE UNIQUE INDEX IF NOT EXISTS active_device ON devices(uid) WHERE active=1;
                    CREATE TABLE IF NOT EXISTS rooms (gid TEXT PRIMARY KEY, owner TEXT NOT NULL, epoch INTEGER NOT NULL);
                    CREATE TABLE IF NOT EXISTS members (
                        gid TEXT NOT NULL, key TEXT NOT NULL, since INTEGER NOT NULL, welcome BLOB, kid TEXT, inviter TEXT,
                        welcome_signature BLOB, owner_at_join TEXT NOT NULL,
                        PRIMARY KEY (gid,key));
                    CREATE INDEX IF NOT EXISTS device_groups ON members(key);
                    CREATE TABLE IF NOT EXISTS frames (
                        id INTEGER PRIMARY KEY, gid TEXT NOT NULL, epoch INTEGER NOT NULL, digest BLOB NOT NULL,
                        mls BLOB NOT NULL, actor TEXT, added TEXT, removed TEXT, owner_before TEXT,
                        retired INTEGER, owner_after TEXT, UNIQUE(gid,digest));
                    CREATE INDEX IF NOT EXISTS group_log ON frames(gid,id);
                    CREATE TABLE IF NOT EXISTS offers (
                        kid TEXT PRIMARY KEY, key TEXT NOT NULL, digest BLOB UNIQUE NOT NULL,
                        expires INTEGER NOT NULL, package BLOB);
                    CREATE INDEX IF NOT EXISTS offer_owner ON offers(key,expires);
                    CREATE TABLE IF NOT EXISTS requests (
                        id INTEGER PRIMARY KEY, gid TEXT NOT NULL, key TEXT NOT NULL, kid TEXT NOT NULL UNIQUE,
                        UNIQUE(gid,key));
                    CREATE TABLE IF NOT EXISTS rejoin (
                        uid TEXT NOT NULL, gid TEXT NOT NULL, old_key TEXT NOT NULL, PRIMARY KEY(uid,gid));
                    CREATE TABLE IF NOT EXISTS blobs (
                        gid TEXT NOT NULL, blob TEXT NOT NULL, key TEXT NOT NULL, epoch INTEGER NOT NULL,
                        parts INTEGER NOT NULL, created INTEGER NOT NULL, sealed INTEGER NOT NULL,
                        PRIMARY KEY(gid,blob));
                    CREATE INDEX IF NOT EXISTS blob_cleanup ON blobs(sealed,created);
                    CREATE TABLE IF NOT EXISTS chunks (
                        gid TEXT NOT NULL, blob TEXT NOT NULL, part INTEGER NOT NULL, cipher BLOB NOT NULL,
                        PRIMARY KEY(gid,blob,part),
                        FOREIGN KEY(gid,blob) REFERENCES blobs(gid,blob) ON DELETE CASCADE);
                    CREATE TABLE IF NOT EXISTS notices (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, device BLOB NOT NULL, tag TEXT NOT NULL,
                        UNIQUE(device,tag));
                    CREATE TABLE IF NOT EXISTS retired_room_ids (digest BLOB PRIMARY KEY);
                    CREATE TABLE IF NOT EXISTS sweeps (device BLOB PRIMARY KEY, last INTEGER NOT NULL);
                    """)
                    self.ready = True
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            return db
        except BaseException:
            db.close()
            raise

    def check_password(self, data: dict, peer: str) -> dict[str, str]:
        phone = data.get("phone")
        if not isinstance(phone, str) or not 1 <= len(phone) <= 160 or not isinstance(data.get("password"), str):
            raise VaultError()
        now = time.monotonic()
        keys = (("peer", peer), ("phone", phone))
        # Hold the same lock through verification so concurrent attempts cannot
        # all pass the check before the first failure is booked.
        with self.lock:
            if len(self.attempts) > 2048:
                self.attempts = {k: v for k, v in self.attempts.items() if v[1] > now}
            if len(self.attempts) > 4096 or any(
                self.attempts.get(k, (0, 0))[0] >= limit and self.attempts[k][1] > now
                for k, limit in zip(keys, (60, 8))
            ):
                raise VaultError("尝试次数过多，请稍后再试", "VAULT_RATE_LIMIT", 429)
            try:
                phone, uid, grant = self.proof.authenticate({"phone": phone, "password": data["password"]})
            except VaultError:
                for k in keys:
                    count, expiry = self.attempts.get(k, (0, 0))
                    self.attempts[k] = (count + 1, expiry) if expiry > now else (1, now + 60)
                raise
            if not self.directory.allowed(phone) or not self.enabled("groups"):
                raise denied()
        answer = {"phone": phone, "uid": uid}
        if "public_key" in data:
            public_key(data["public_key"])
            answer["grant"] = self.signer.dumps([phone, uid, grant, data["public_key"]])
        return answer

    # 这里验证短期授权、当前设备对本次原始请求的签名，以及账号是否仍然有效。
    # 客户端签的是发送的字节，重新序列化 JSON 可能导致签名不匹配。群成员资格在 dispatch 中另查。
    def authorize(self, op: str, raw: bytes) -> tuple[str, str]:
        grant = request.headers.get("X-Jimi-Vault-Grant", "")
        try:
            if not 1 <= len(grant) <= 4096:
                raise denied()
            phone, uid, account_token, key = self.signer.loads(grant, max_age=900)
            signature = binary(request.headers.get("X-Jimi-Device-Signature"), 80)
            message = b"JIMI vault v1\0" + op.encode("ascii") + b"\0" + hashlib.sha256(grant.encode("ascii")).digest()
            public_key(key).verify(signature, message + hashlib.sha256(raw).digest(), ec.ECDSA(hashes.SHA256()))
        except (BadData, InvalidSignature, UnicodeError, ValueError) as exc:
            raise denied() from exc
        with self.lock:
            _, current_uid, _ = self.proof.authenticate({"phone": phone, "vault_token": account_token})
            if current_uid != uid or (op != "retire" and
                    (not self.directory.allowed(phone) or not self.enabled("groups"))):
                raise denied()
        return uid, key

    @staticmethod
    def retire(db: sqlite3.Connection, uid: str, key: str) -> None:
        db.execute("UPDATE devices SET active=0 WHERE key=?", (key,))
        db.execute("INSERT OR REPLACE INTO rejoin SELECT ?,gid,? FROM members WHERE key=?", (uid, key, key))
        db.execute("DELETE FROM requests WHERE key=?", (key,))
        db.execute("UPDATE offers SET package=NULL WHERE key=? AND package IS NOT NULL", (key,))

    @staticmethod
    def deletion_notice(db: sqlite3.Connection, key: str, gid: str) -> None:
        device = hashlib.sha256(key.encode("ascii")).digest()
        tag = room_tag(key, gid)
        # Re-add then kick again must get a new ID: an old in-flight ACK
        # must never discard a newer revocation for the same group.
        db.execute("INSERT OR REPLACE INTO notices(device,tag) VALUES(?,?)", (device, tag))

    # 解散时先从成员与申请记录生成设备清理通知，再删除分块、帧及群关系。离线设备
    # 要等到下次取回通知才执行本地清理，服务端删除成功不等于每台手机都已完成。
    def dissolve(self, db: sqlite3.Connection, gid: str) -> None:
        keys = db.execute("""SELECT key FROM members WHERE gid=? UNION SELECT key FROM requests WHERE gid=?""", (gid, gid))
        for (key,) in keys:
            self.deletion_notice(db, key, gid)
        db.execute("DELETE FROM offers WHERE kid IN (SELECT kid FROM requests WHERE gid=?)", (gid,))
        db.execute("DELETE FROM offers WHERE kid IN (SELECT kid FROM members WHERE gid=?)", (gid,))
        db.execute("DELETE FROM blobs WHERE gid=?", (gid,))  # cascades to every chunk
        for table in ("frames", "members", "requests", "rejoin", "rooms"):
            db.execute(f"DELETE FROM {table} WHERE gid=?", (gid,))
        # Prevent deliberate recreation of a dissolved group's identifier on
        # a device that has not reconnected yet. No names, keys or posts remain.
        db.execute("INSERT INTO retired_room_ids VALUES(?)", (hashlib.sha256(bytes.fromhex(gid)).digest(),))

    def sweep(self, data: dict, raw: bytes) -> Reply:
        """Restricted command available while the protected view is closed."""
        key, timestamp = data.get("key"), data.get("time")
        nonce = identifier(data.get("nonce"))
        ack = data.get("ack", [])
        if (type(timestamp) is not int or abs(int(time.time()) - timestamp) > 90 or
            not isinstance(ack, list) or len(ack) > 32 or any(type(i) is not int or not 1 <= i < 2**63 for i in ack)):
            raise VaultError()
        try:
            public_key(key).verify(binary(request.headers.get("X-Jimi-Device-Signature"), 80),
                                   b"JIMI vault sweep v1\0" + hashlib.sha256(raw).digest(), ec.ECDSA(hashes.SHA256()))
        except InvalidSignature as exc:
            raise denied() from exc
        device = hashlib.sha256(key.encode()).digest()
        with closing(self.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT active FROM devices WHERE key=?", (key,)).fetchone()
            if not row:
                raise denied()
            previous = db.execute("SELECT last FROM sweeps WHERE device=?", (device,)).fetchone()
            if previous and timestamp <= previous[0]:
                raise VaultError("请稍后再同步", "VAULT_SWEEP_STALE", 409)
            db.execute("INSERT OR REPLACE INTO sweeps VALUES(?,?)", (device, timestamp))
            db.executemany("DELETE FROM notices WHERE device=? AND id=?", ((device, i) for i in ack))
            if not row[0]:
                return {"nonce": nonce, "retired": True, "rooms": [], "removed": [], "complete": True, "notices_complete": True}
            rooms = db.execute("SELECT gid,since FROM members WHERE key=? ORDER BY gid LIMIT 257", (key,)).fetchall()
            if len(rooms) > 256:
                raise VaultError("成员列表不完整", "VAULT_UNAVAILABLE", 503)
            notices = db.execute("SELECT id,tag FROM notices WHERE device=? ORDER BY id LIMIT 33", (device,)).fetchall()
            return {"nonce": nonce, "retired": False, "rooms": [{"hash": room_tag(key, gid), "since": since} for gid, since in rooms],
                    "removed": [{"id": i, "hash": tag} for i, tag in notices[:32]], "complete": True,
                    "notices_complete": len(notices) <= 32}

    def put_chunk(self, db: sqlite3.Connection, gid: str, key: str, epoch: int, data: VaultRequest) -> Reply:
        blob = identifier(data.get("blob"))
        part, parts = data.get("part"), data.get("parts")
        if type(part) is not int or type(parts) is not int or not 0 <= part < parts <= 256:
            raise VaultError()
        chunk = binary(data.get("cipher"), 128 * 1024)
        if len(chunk) < 16:
            raise VaultError()
        row = db.execute("SELECT key,epoch,parts,sealed FROM blobs WHERE gid=? AND blob=?", (gid, blob)).fetchone()
        if not row:
            now = int(time.time())
            # Limit both abandoned space and work on the request path. Complete
            # attachments are immutable and are never picked by this cleanup.
            # If this device is at its limit, removing another device's older
            # upload would leave it blocked and the transaction would roll back
            # that cleanup on every retry. Prefer its own expired slot.
            db.execute("""DELETE FROM blobs WHERE rowid IN (SELECT rowid FROM blobs
                           WHERE sealed=0 AND created<? ORDER BY (key=?) DESC, created LIMIT 1)""",
                       (now - 86400, key))
            if (db.execute("SELECT count(*) FROM blobs WHERE sealed=0 AND key=?", (key,)).fetchone()[0] >= 4
                    or db.execute("SELECT count(*) FROM blobs WHERE sealed=0").fetchone()[0] >= 128):
                raise VaultError("待上传附件过多，请稍后再试", "VAULT_UPLOAD_BUSY", 429)
            db.execute("INSERT INTO blobs VALUES (?,?,?,?,?,?,0)", (gid, blob, key, epoch, parts, now))
        elif row != (key, epoch, parts, 0):
            raise denied()
        # 同一分块允许重传完全相同的密文。发送方超时后应保留原来的块号和字节，
        # 不能以同一标识覆盖已写入的密文。最终可读状态由 send 事务中的 sealed 决定。
        known = db.execute("SELECT cipher FROM chunks WHERE gid=? AND blob=? AND part=?", (gid, blob, part)).fetchone()
        if known:
            if not hmac.compare_digest(known[0], chunk):
                raise VaultError("附件分块冲突", "VAULT_CONFLICT", 409)
        else:
            if shutil.disk_usage(os.path.dirname(os.path.abspath(self.path))).free < 128 * 1024 * 1024:
                raise VaultError("服务端存储空间不足", "VAULT_STORAGE_FULL", 507)
            db.execute("INSERT INTO chunks VALUES(?,?,?,?)", (gid, blob, part, chunk))
        return {"part": part}

    @staticmethod
    def get_chunk(db: sqlite3.Connection, gid: str, since: int, data: VaultRequest) -> Reply:
        part, blob = data.get("part"), identifier(data.get("blob"))
        if type(part) is not int or not 0 <= part <= 255:
            raise VaultError()
        row = db.execute("""SELECT b.parts,c.cipher FROM blobs b JOIN chunks c USING(gid,blob)
                   WHERE b.gid=? AND b.blob=? AND b.sealed=1 AND b.epoch>=? AND c.part=?""",
                         (gid, blob, since, part)).fetchone()
        if not row:
            raise denied()
        return {"part": part, "parts": row[0], "cipher": base64.b64encode(row[1]).decode()}

    def dispatch(self, op: str, data: VaultRequest, uid: str, key: str) -> Reply:
        seq = data.get("seq")
        if type(seq) is not int or not 1 <= seq < 2**63:
            raise VaultError()
        # 设备序号的推进与本次操作同属一个事务，失败一起回滚。账号相同不代表设备相同，
        # 切换设备时旧密钥退役，新设备从空成员关系开始，重新加入要走群内授权。
        with closing(self.database()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            device = db.execute("SELECT uid,active,seq FROM devices WHERE key=?", (key,)).fetchone()
            if op in ("enroll", "replace") and device is None:
                return self._register_device(db, op, data, uid, key, seq)
            if not device or device[:2] != (uid, 1) or seq <= device[2]:
                raise denied()
            db.execute("UPDATE devices SET seq=? WHERE key=?", (seq, key))
            return self._device_operation(db, op, data, uid, key)

    def _register_device(self, db: sqlite3.Connection, op: str, data: VaultRequest,
                         uid: str, key: str, seq: int) -> Reply:
        prior = db.execute("SELECT key FROM devices WHERE uid=? AND active=1", (uid,)).fetchone()
        if prior and op == "enroll":
            error = VaultError("此账号已绑定其他设备，请确认是否更换", "VAULT_ALREADY_BOUND", 409)
            error.details["previous_key"] = prior[0]
            raise error
        if op == "replace":
            if not prior or data.get("previous_key") != prior[0]:
                raise VaultError("设备绑定已变化，请重新核验", "VAULT_CONFLICT", 409)
            self.retire(db, uid, prior[0])
        # The fresh key starts with zero delivery memberships. Keeping
        # old rows inactive also blocks sends until the group rekeys.
        db.execute("INSERT INTO devices VALUES (?,?,1,?)", (key, uid, seq))
        return {}

    def _device_operation(self, db: sqlite3.Connection, op: str, data: VaultRequest,
                          uid: str, key: str) -> Reply:
        if op in ("enroll", "status"):
            return {}
        if op == "retire":
            self.retire(db, uid, key)
            return {}
        if op in ("notices", "ack"):
            return self._notices(db, op, data, key)
        if op == "rejoin-list":
            rows = db.execute("SELECT gid,old_key FROM rejoin WHERE uid=? ORDER BY gid LIMIT 256", (uid,))
            return {"rooms": [{"group": g, "old_key": k} for g, k in rows]}
        if op in ("offer", "lookup"):
            kid = identifier(data.get("kid"))
            now = int(time.time())
            if op == "offer":
                return self._offer(db, data, key, kid, now)
            row = db.execute("""SELECT key,package FROM offers JOIN devices USING(key) WHERE kid=?
                    AND active=1 AND expires>? AND package IS NOT NULL""", (kid, now)).fetchone()
            if not row:
                raise denied()
            return {"kid": kid, "key": row[0], "mls": base64.b64encode(row[1]).decode()}
        if op == "list":
            result = db.execute("SELECT gid,since,owner FROM members JOIN rooms USING(gid) WHERE key=? ORDER BY gid LIMIT 256", (key,))
            return {"rooms": [{"group": g, "since": e, "owner": o} for g, e, o in result], "complete": True}
        gid = identifier(data.get("group"))
        if op == "create":
            return self._create_room(db, gid, key)
        return self._room_operation(db, op, data, gid, key)

    @staticmethod
    def _notices(db: sqlite3.Connection, op: str, data: VaultRequest, key: str) -> Reply:
        device = hashlib.sha256(key.encode("ascii")).digest()
        position = data.get("after", 0) if op == "notices" else data.get("id")
        if type(position) is not int or not 0 <= position < 2**63:
            raise VaultError()
        if op == "ack":
            db.execute("DELETE FROM notices WHERE device=? AND id=?", (device, position))
            return {}
        rows = db.execute("SELECT id,tag FROM notices WHERE device=? AND id>? ORDER BY id LIMIT 65",
                          (device, position)).fetchall()
        return {"notices": [{"id": i, "hash": t} for i, t in rows[:64]], "complete": len(rows) <= 64}

    @staticmethod
    def _offer(db: sqlite3.Connection, data: VaultRequest, key: str, kid: str, now: int) -> Reply:
        package = binary(data.get("mls"), 64 * 1024)
        if package[:4] != bytes.fromhex("00010005") or len(package) <= 20:
            raise VaultError()
        gid = identifier(data["group"]) if "group" in data else None
        existing = db.execute("""SELECT o.key,o.digest,o.expires,o.package IS NOT NULL,q.gid
                FROM offers o LEFT JOIN requests q USING(kid) WHERE o.kid=?""", (kid,)).fetchone()
        digest = hashlib.sha256(package).digest()
        if existing:
            if (existing[0] == key and existing[1] == digest and existing[2] > now
                    and existing[3] and existing[4] == gid):
                return {"kid": kid}
            raise VaultError("申请已使用或已变化", "VAULT_CONFLICT", 409)
        if gid:
            if (not db.execute("SELECT 1 FROM rooms WHERE gid=?", (gid,)).fetchone()
                or db.execute("SELECT 1 FROM members WHERE gid=? AND key=?", (gid, key)).fetchone()):
                raise denied()
            previous = db.execute("SELECT kid FROM requests WHERE gid=? AND key=?", (gid, key)).fetchone()
            if previous:
                db.execute("UPDATE offers SET package=NULL WHERE kid=?", previous)
        db.execute("UPDATE offers SET package=NULL WHERE key=? AND expires<=? AND package IS NOT NULL", (key, now))
        if db.execute("SELECT count(*) FROM offers WHERE key=? AND package IS NOT NULL", (key,)).fetchone()[0] >= 8:
            raise VaultError("有效邀请码已达上限")
        db.execute("INSERT INTO offers VALUES (?,?,?,?,?)",
                   (kid, key, digest, 2**62 if gid else now + 86400, package))
        if gid:
            db.execute("INSERT OR REPLACE INTO requests(gid,key,kid) VALUES(?,?,?)", (gid, key, kid))
        return {"kid": kid}

    def _create_room(self, db: sqlite3.Connection, gid: str, key: str) -> Reply:
        if not self.enabled("send_messages"):
            raise denied()
        if db.execute("SELECT 1 FROM retired_room_ids WHERE digest=?", (hashlib.sha256(bytes.fromhex(gid)).digest(),)).fetchone():
            raise VaultError("群标识已失效", "VAULT_CONFLICT", 409)
        if db.execute("SELECT 1 FROM rooms WHERE gid=? AND owner=?", (gid, key)).fetchone():
            return {}
        if db.execute("SELECT count(*) FROM members WHERE key=?", (key,)).fetchone()[0] >= 256:
            raise VaultError("加密群数量已达上限")
        db.execute("INSERT INTO rooms VALUES (?,?,0)", (gid, key))
        db.execute("INSERT INTO members VALUES (?,?,0,NULL,NULL,NULL,NULL,?)", (gid, key, key))
        return {}

    def _room_operation(self, db: sqlite3.Connection, op: str, data: VaultRequest,
                        gid: str, key: str) -> Reply:
        room = db.execute("""SELECT r.owner,r.epoch,m.since FROM rooms r JOIN members m USING(gid)
                            WHERE r.gid=? AND m.key=?""", (gid, key)).fetchone()
        if not room:
            if op == "dissolve":
                tag = room_tag(key, gid)
                if db.execute("SELECT 1 FROM retired_room_ids WHERE digest=?", (hashlib.sha256(bytes.fromhex(gid)).digest(),)).fetchone() and db.execute(
                        "SELECT 1 FROM notices WHERE device=? AND tag=?", (hashlib.sha256(key.encode()).digest(), tag)).fetchone():
                    return {}
            raise denied()
        membership = _Membership(*room)
        if op == "dissolve":
            if membership.owner != key:
                raise denied()
            self.dissolve(db, gid)
            return {}
        if op == "roster":
            return self._roster(db, gid, membership.owner)
        if op == "requests":
            return self._requests(db, gid, data)
        if op == "decide-no":
            return self._decline(db, gid, data)
        if op == "welcome":
            return self._welcome(db, gid, key, membership.owner)
        # since 是本设备被纳入群时的代次下限，after 是客户端已处理的帧序号。
        # 修改分页时两项过滤都应保留，附件 get_chunk 也使用相同的代次下限。
        if op == "read":
            return self._read_frames(db, gid, membership.since, data)
        if op == "get-chunk":
            return self.get_chunk(db, gid, membership.since, data)
        return self._write(db, op, data, gid, key, membership)

    @staticmethod
    def _roster(db: sqlite3.Connection, gid: str, owner: str) -> Reply:
        rows = db.execute("SELECT key,uid,active FROM members JOIN devices USING(key) WHERE gid=? ORDER BY key LIMIT 128", (gid,))
        return {"owner": owner, "members": [{"key": k, "uid": u, "active": bool(a)} for k, u, a in rows]}

    @staticmethod
    def _requests(db: sqlite3.Connection, gid: str, data: VaultRequest) -> Reply:
        after = data.get("after", 0)
        if type(after) is not int or not 0 <= after < 2**63:
            raise VaultError()
        rows = db.execute("""SELECT q.id,q.kid,q.key,d.uid,o.package,COALESCE(r.old_key,'')
                 FROM requests q JOIN devices d ON d.key=q.key JOIN offers o ON q.kid=o.kid
                 LEFT JOIN rejoin r ON r.uid=d.uid AND r.gid=q.gid
                 WHERE q.gid=? AND q.id>? AND d.active=1 AND o.package IS NOT NULL ORDER BY q.id LIMIT 8""",
                          (gid, after))
        return {"requests": [{"id": i, "kid": kid, "key": k, "uid": u, "mls": base64.b64encode(p).decode(),
                              "old_key": old} for i, kid, k, u, p, old in rows]}

    @staticmethod
    def _decline(db: sqlite3.Connection, gid: str, data: VaultRequest) -> Reply:
        kid = identifier(data.get("kid"))
        if not db.execute("DELETE FROM requests WHERE gid=? AND kid=?", (gid, kid)).rowcount:
            raise VaultError()
        db.execute("UPDATE offers SET package=NULL WHERE kid=?", (kid,))
        return {}

    @staticmethod
    def _welcome(db: sqlite3.Connection, gid: str, key: str, owner: str) -> Reply:
        welcome, kid, inviter, signature, join_owner = db.execute("SELECT welcome,kid,inviter,welcome_signature,owner_at_join FROM members WHERE gid=? AND key=?", (gid, key)).fetchone()
        return {"kid": kid, "owner": owner, "inviter": inviter, "welcome": base64.b64encode(welcome).decode() if welcome else None,
                "owner_at_join": join_owner, "welcome_signature": base64.b64encode(signature).decode() if signature else None}

    @staticmethod
    def _read_frames(db: sqlite3.Connection, gid: str, since: int, data: VaultRequest) -> Reply:
        after = data.get("after", 0)
        if type(after) is not int or not 0 <= after < 2**63:
            raise VaultError()
        rows = db.execute("SELECT id,mls,actor,added,removed,owner_before,retired,owner_after FROM frames WHERE gid=? AND epoch>=? AND id>? ORDER BY id LIMIT 8",
                          (gid, since, after))
        frames: list[VaultFrame] = []
        for i, w, actor, add, remove, before, retired, after_owner in rows:
            frame: VaultFrame = {"id": i, "mls": base64.b64encode(w).decode()}
            if actor:
                frame.update(actor=actor, add=add or "", remove=remove or "", owner_before=before,
                             retired=bool(retired), owner_after=after_owner)
            frames.append(frame)
        return {"frames": frames}

    def _write(self, db: sqlite3.Connection, op: str, data: VaultRequest,
               gid: str, key: str, membership: _Membership) -> Reply:
        owner, epoch, since = membership
        # 先核对写入开关，再检查已投递的帧。重试已成功的操作无需重新执行成员变更。
        if op not in ("commit", "send", "put-chunk") or not self.enabled("send_messages"):
            raise denied()
        if op in ("send", "commit"):
            digest = hashlib.sha256(binary(data.get("mls"), 128 * 1024)).digest()
            done = db.execute("SELECT id FROM frames WHERE gid=? AND digest=? AND epoch>=?",
                              (gid, digest, since)).fetchone()
            if done:
                return {"id": done[0]}
        if op in ("send", "put-chunk") and db.execute("""SELECT 1 FROM members m JOIN devices d USING(key)
                WHERE m.gid=? AND d.active=0 LIMIT 1""", (gid,)).fetchone():
            raise VaultError("需先移除已注销设备并更新群密钥", "VAULT_REKEY_REQUIRED", 409)
        if op == "put-chunk":
            return self.put_chunk(db, gid, key, epoch, data)
        wire = private_frame(data.get("mls"), gid, epoch, 3 if op == "commit" else 1)
        if op == "send" and epoch == 0:
            raise VaultError("请先更新初始群密钥", "VAULT_REKEY_REQUIRED", 409)
        if op == "send" and "blob" in data:
            self._seal_attachment(db, gid, key, epoch, data)
        metadata = (None,) * 6
        if op == "commit":
            metadata = self._commit_membership(db, gid, key, owner, epoch, data)
        digest = hashlib.sha256(wire).digest()
        db.execute("""INSERT OR IGNORE INTO frames(gid,epoch,digest,mls,actor,added,removed,owner_before,retired,owner_after)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""", (gid, epoch, digest, wire, *metadata))
        return {"id": db.execute("SELECT id FROM frames WHERE gid=? AND digest=?", (gid, digest)).fetchone()[0]}

    @staticmethod
    def _seal_attachment(db: sqlite3.Connection, gid: str, key: str, epoch: int, data: VaultRequest) -> None:
        blob = identifier(data["blob"])
        if not db.execute("""UPDATE blobs SET sealed=1 WHERE gid=? AND blob=? AND key=? AND epoch=?
                AND parts=(SELECT count(*) FROM chunks WHERE gid=? AND blob=?)""",
                          (gid, blob, key, epoch, gid, blob)).rowcount:
            raise VaultError("附件尚未完整上传或群密钥已更新", "VAULT_INCOMPLETE", 409)

    def _commit_membership(self, db: sqlite3.Connection, gid: str, key: str, owner: str,
                           epoch: int, data: VaultRequest) -> tuple[str, str | None, str | None, str, bool, str]:
        add, remove = data.get("add"), data.get("remove")
        stale = isinstance(remove, str) and db.execute(
            "SELECT 1 FROM devices WHERE key=? AND active=0", (remove,)).fetchone()
        handover = stale and remove == owner and not add and owner != key
        if owner != key and not add and not stale:
            raise denied()
        if add and remove:
            raise VaultError()
        if add:
            self._admit(db, gid, key, owner, epoch, data, add)
        if remove:
            self._remove_member(db, gid, key, owner, remove, bool(stale), bool(handover))
        # 成员关系改变后，房间进入下一代，但本次 commit 帧仍属于变更前那一代。
        # 新增成员从 epoch + 1 开始，通过 welcome 加入。不要把下面写帧用的局部 epoch 同时自增。
        db.execute("UPDATE rooms SET epoch=epoch+1 WHERE gid=?", (gid,))
        return key, add, remove, owner, bool(stale), key if handover else owner

    @staticmethod
    def _admit(db: sqlite3.Connection, gid: str, key: str, owner: str,
               epoch: int, data: VaultRequest, add: str) -> None:
        public_key(add)
        kid = identifier(data.get("kid"))
        welcome = binary(data.get("welcome"), 64 * 1024)
        if welcome[:4] != bytes.fromhex("00010003") or len(welcome) <= 20:
            raise VaultError()
        signature = binary(data.get("welcome_signature"), 80)
        try:
            public_key(key).verify(signature, b"JIMI MLS welcome v1\0" + hashlib.sha256(welcome + binary(owner,65)).digest(),
                                   ec.ECDSA(hashes.SHA256()))
        except InvalidSignature as exc:
            raise denied() from exc
        if not db.execute("SELECT 1 FROM devices WHERE key=? AND active=1", (add,)).fetchone():
            raise denied()
        if db.execute("SELECT count(*) FROM members WHERE key=?", (add,)).fetchone()[0] >= 256:
            raise VaultError()
        if db.execute("SELECT count(*) FROM members WHERE gid=?", (gid,)).fetchone()[0] >= 128:
            raise VaultError("加密群人数已达上限")
        queued = db.execute("SELECT gid FROM requests WHERE kid=?", (kid,)).fetchone()
        if queued and queued[0] != gid:
            raise denied()
        if not db.execute("""UPDATE offers SET package=NULL WHERE kid=? AND key=? AND expires>?
                      AND package IS NOT NULL""", (kid, add, int(time.time()))).rowcount:
            raise denied()
        db.execute("INSERT INTO members VALUES (?,?,?,?,?,?,?,?)", (gid, add, epoch + 1, welcome, kid, key, signature, owner))
        db.execute("DELETE FROM requests WHERE kid=?", (kid,))
        db.execute("DELETE FROM rejoin WHERE gid=? AND uid=(SELECT uid FROM devices WHERE key=?)", (gid, add))

    def _remove_member(self, db: sqlite3.Connection, gid: str, key: str, owner: str,
                       remove: str, stale: bool, handover: bool) -> None:
        public_key(remove)
        if (remove == owner and not handover) or not db.execute(
                "DELETE FROM members WHERE gid=? AND key=?", (gid, remove)).rowcount:
            raise VaultError()
        self.deletion_notice(db, remove, gid)
        if not stale:
            db.execute("DELETE FROM rejoin WHERE gid=? AND uid=(SELECT uid FROM devices WHERE key=?)", (gid, remove))
        if handover:
            db.execute("UPDATE rooms SET owner=? WHERE gid=?", (key, gid))

    def install(self, app: Flask) -> None:
        blueprint = Blueprint("jimi_secure_groups", __name__)

        @blueprint.post("/api/secure-groups/<op>")
        def vault_request(op: str) -> Response | tuple[Response, int]:
            try:
                peer = transport_peer()
                request.max_content_length = 4096 if op in ("verify-password", "sweep") else 275 * 1024
                if not request.is_json or request.args or op not in {
                    "verify-password", "enroll", "replace", "retire", "status", "create", "list", "read", "commit",
                    "send", "welcome", "offer", "lookup", "rejoin-list", "requests", "roster", "decide-no",
                    "put-chunk", "get-chunk", "notices", "ack", "dissolve", "sweep"
                }:
                    raise VaultError()
                raw = request.get_data()
                data = request.get_json(silent=True)
                if not isinstance(data, dict):
                    raise VaultError()
                if op == "verify-password":
                    result = self.check_password(data, peer)
                elif op == "sweep":
                    result = self.sweep(data, raw)
                else:
                    uid, key = self.authorize(op, raw)
                    result = self.dispatch(op, data, uid, key)
                return jsonify(status="success", **result)
            except VaultError as exc:
                return jsonify(status="error", code=exc.code, msg=str(exc), **exc.details), exc.status
            except sqlite3.IntegrityError:
                return jsonify(status="error", code="VAULT_CONFLICT"), 409
            except (OSError, sqlite3.Error, ValueError):
                return jsonify(status="error", code="VAULT_UNAVAILABLE"), 503

        @blueprint.after_request
        def no_store(response: Response) -> Response:
            response.headers["Cache-Control"] = "no-store"
            return response

        app.register_blueprint(blueprint)
