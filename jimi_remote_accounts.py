"""Local-created administrator identities and a bounded, private audit trail.

Passwords are salted scrypt hashes. Session credentials exist only in RAM.
This store is independent of all ordinary JIMI account/chat databases.
"""
from __future__ import annotations

import hashlib
import hmac
from contextlib import contextmanager
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time


SESSION_SECONDS = 8 * 3600
MAX_SESSIONS = 128
MAX_ACCOUNTS = 100
MAX_AUDIT = 10000
_TOKEN = re.compile(r"[0-9a-f]{64}\Z")
_REQUEST = re.compile(r"[0-9a-f]{32}\Z")
ACTION_NAMES = {
    "user.rename": "修改用户昵称", "user.password": "重置用户密码",
    "user.ban": "封禁用户", "user.unban": "解除封禁", "user.plus": "调整 Plus 权限",
    "user.delete": "删除用户", "message.delete": "删除消息", "room.clear": "清空聊天记录",
    "group.rename": "修改群名称", "group.disband": "解散群聊", "group.kick": "移除群成员",
    "group.assistant": "修改群助手", "announcement.save": "修改公告",
    "policy.draft": "保存协议草稿", "policy.publish": "发布协议",
    "ai.save": "保存 AI 服务", "ai.delete": "删除 AI 服务", "ai.publish": "发布 AI 服务",
    "plus.policy": "修改 Plus 额度", "plus.price": "修改 Plus 价格",
    "plus.code": "更新收款码", "plus.code_delete": "删除收款码",
    "moderation.words": "编辑违禁词", "moderation.save": "修改违禁规则", "moderation.history_delete": "删除违规记录",
    "moderation.history_clear": "清空违规记录", "video.save": "保存视频条目",
    "video.delete": "删除视频条目", "update.publish": "发布更新",
    "update.publish_url": "发布更新链接", "update.edit": "修改更新信息",
    "update.withdraw": "撤回更新",
}


class AccountError(ValueError):
    def __init__(self, message, status=400, code="ADMIN_ACCOUNT_ERROR"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def _username(value):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 64
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise AccountError("管理员账号需为 1 至 64 个字，不能包含控制字符。")
    return value.strip()


def _password(value):
    if not isinstance(value, str) or not 10 <= len(value) <= 256:
        raise AccountError("管理密码需为 10 至 256 个字符。")
    return value


def _derive(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=32768, r=8, p=1,
                          maxmem=64 * 1024 * 1024, dklen=32)


class AdminAccounts:
    def __init__(self, base_dir):
        self.path = Path(base_dir) / "remote_admin_accounts.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._sessions = {}
        self._rates = {}
        self._kdf_slots = threading.BoundedSemaphore(2)
        self._dummy_salt = secrets.token_bytes(16)
        with self._db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise AccountError("管理账号数据库版本无法读取。", 503)
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY, username TEXT NOT NULL, lookup TEXT UNIQUE NOT NULL,
                    salt BLOB NOT NULL, verifier BLOB NOT NULL, enabled INTEGER NOT NULL,
                    generation INTEGER NOT NULL, created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL,
                    actor TEXT NOT NULL, account_id TEXT NOT NULL, kind TEXT NOT NULL,
                    action TEXT NOT NULL, target TEXT NOT NULL, success INTEGER NOT NULL,
                    message TEXT NOT NULL, event_key TEXT UNIQUE NOT NULL);
                PRAGMA user_version=1;
            """)

    @contextmanager
    def _db(self):
        # DELETE journaling leaves no required WAL sidecar when the server stops.
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def list_accounts(self):
        with self._lock, self._db() as db:
            return [dict(row) for row in db.execute(
                "SELECT id, username, enabled, created_at FROM accounts ORDER BY created_at")]

    def create(self, username, password):
        username, password = _username(username), _password(password)
        salt = secrets.token_bytes(16)
        verifier = _derive(password, salt)
        identifier = secrets.token_hex(16)
        with self._lock, self._db() as db:
            if db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] >= MAX_ACCOUNTS:
                raise AccountError("管理账号数量已达上限。")
            try:
                db.execute("INSERT INTO accounts VALUES (?,?,?,?,?,1,1,?)",
                           (identifier, username, username.casefold(), salt, verifier, time.time()))
            except sqlite3.IntegrityError as exc:
                raise AccountError("这个管理账号已经存在。") from exc
        return {"id": identifier, "username": username, "enabled": True}

    def _change(self, username, query, values=()):
        lookup = _username(username).casefold()
        with self._lock, self._db() as db:
            row = db.execute("SELECT id FROM accounts WHERE lookup=?", (lookup,)).fetchone()
            if row is None:
                raise AccountError("未找到管理账号。", 404)
            db.execute(query, (*values, lookup))
            self._sessions = {k: v for k, v in self._sessions.items() if v["id"] != row["id"]}

    def reset_password(self, username, password):
        salt = secrets.token_bytes(16)
        verifier = _derive(_password(password), salt)
        self._change(username, "UPDATE accounts SET salt=?,verifier=?,generation=generation+1 WHERE lookup=?",
                     (salt, verifier))

    def set_enabled(self, username, enabled):
        if type(enabled) is not bool:
            raise AccountError("账号状态无效。")
        self._change(username, "UPDATE accounts SET enabled=?,generation=generation+1 WHERE lookup=?", (int(enabled),))

    def delete(self, username):
        self._change(username, "DELETE FROM accounts WHERE lookup=?")

    def _rate(self, lookup, now):
        # Bound both total password work and per-account guesses; do not store arbitrary IPs.
        self._rates = {k: v for k, v in self._rates.items() if now - v[0] < 60}
        for key, limit in ((("global",), 30), (("user", lookup), 5)):
            start, count = self._rates.get(key, (now, 0))
            if count >= limit or (key not in self._rates and len(self._rates) >= 256):
                raise AccountError("登录尝试过于频繁，请一分钟后重试。", 429, "ADMIN_RATE_LIMIT")
            self._rates[key] = (start, count + 1)

    def login(self, username, password, peer=""):
        # Invalid input and unknown usernames have the same public error.
        if not isinstance(username, str) or not isinstance(password, str) or len(username) > 64 or len(password) > 256:
            raise AccountError("管理账号或密码不正确。", 401, "ADMIN_UNAUTHORIZED")
        lookup = username.strip().casefold()
        now = time.time()
        with self._lock, self._db() as db:
            self._rate(lookup, now)
            row = db.execute("SELECT * FROM accounts WHERE lookup=?", (lookup,)).fetchone()
        salt = row["salt"] if row else self._dummy_salt
        if not self._kdf_slots.acquire(blocking=False):
            raise AccountError("登录繁忙，请稍后重试。", 429, "ADMIN_RATE_LIMIT")
        try:
            actual = _derive(password, salt)
        finally:
            self._kdf_slots.release()
        expected = row["verifier"] if row else bytes(32)
        if not hmac.compare_digest(actual, expected) or not row or not row["enabled"]:
            raise AccountError("管理账号或密码不正确。", 401, "ADMIN_UNAUTHORIZED")
        with self._lock, self._db() as db:
            fresh = db.execute("SELECT * FROM accounts WHERE id=?", (row["id"],)).fetchone()
            if not fresh or not fresh["enabled"] or fresh["generation"] != row["generation"]:
                raise AccountError("管理账号状态已改变，请重新登录。", 401, "ADMIN_UNAUTHORIZED")
            self._sessions = {k: v for k, v in self._sessions.items() if v["expires_at"] > now}
            if len(self._sessions) >= MAX_SESSIONS:
                raise AccountError("管理会话数量已达上限，请稍后再试。", 429)
            token, session_id = secrets.token_hex(32), secrets.token_hex(16)
            principal = {"id": row["id"], "username": row["username"], "generation": row["generation"],
                         "session_id": session_id, "expires_at": now + SESSION_SECONDS}
            self._insert_audit(db, principal, "view", "view", "", True,
                               row["username"] + " 查看了服务器", "view:" + session_id)
            db.commit()
            self._sessions[hashlib.sha256(token.encode()).hexdigest()] = principal
            self._rates.pop(("user", lookup), None)
            return {"token": token, "principal": {"id": row["id"], "username": row["username"]},
                    "expires_at": principal["expires_at"]}

    def authenticate(self, token):
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self._lock, self._db() as db:
            principal = self._sessions.get(digest)
            if not principal:
                return None
            row = db.execute("SELECT enabled,generation FROM accounts WHERE id=?", (principal["id"],)).fetchone()
            if (principal["expires_at"] <= time.time() or not row or not row["enabled"]
                    or row["generation"] != principal["generation"]):
                self._sessions.pop(digest, None)
                return None
            return dict(principal)

    def logout(self, token):
        self.revoke_session_digest(hashlib.sha256(str(token).encode()).hexdigest())

    def revoke_session_digest(self, digest):
        with self._lock:
            self._sessions.pop(digest, None)

    def revoke_all(self):
        with self._lock:
            self._sessions.clear()

    @staticmethod
    def _insert_audit(db, actor, kind, action, target, success, message, event_key):
        db.execute("INSERT OR IGNORE INTO audit (at,actor,account_id,kind,action,target,success,message,event_key)"
                   " VALUES (?,?,?,?,?,?,?,?,?)",
                   (time.time(), actor["username"], actor["id"], kind, action, target, int(success), message, event_key))
        db.execute("DELETE FROM audit WHERE id <= COALESCE((SELECT id FROM audit ORDER BY id DESC LIMIT 1 OFFSET ?),0)",
                   (MAX_AUDIT,))

    def audit_operation(self, actor, action, target, success, request_id):
        # Only known operation names, identifiers and outcome are persisted.
        # Passwords, key values, request bodies and exception text are never accepted.
        if not actor or action not in ACTION_NAMES:
            return
        target = str(target)[:160]
        target = "".join(c for c in target if ord(c) >= 32 and ord(c) != 127)
        request_id = request_id if isinstance(request_id, str) and _REQUEST.fullmatch(request_id) else secrets.token_hex(16)
        event_key = actor["session_id"] + ":" + action + ":" + request_id
        message = actor["username"] + " " + ACTION_NAMES[action] + (" 成功" if success else " 失败")
        with self._lock, self._db() as db:
            self._insert_audit(db, actor, "operation", action, target, success, message, event_key)

    def audit_page(self, cursor=0):
        if type(cursor) is not int or not 0 <= cursor <= 10**12:
            raise AccountError("日志分页参数无效。")
        with self._lock, self._db() as db:
            rows = db.execute("SELECT id,at,actor,kind,action,target,success,message FROM audit "
                              "WHERE (?=0 OR id<?) ORDER BY id DESC LIMIT 11", (cursor, cursor)).fetchall()
            more = len(rows) > 10
            items = [dict(row) for row in rows[:10]]
            return {"items": items, "has_more": more, "next_cursor": items[-1]["id"] if more else None}
