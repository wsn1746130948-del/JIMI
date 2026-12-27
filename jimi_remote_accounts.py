"""Local-created administrator identities and a bounded, private audit trail.

The phone proves possession of its approved P-256 key. Enrollment tickets,
one-time challenges and session credentials exist only in RAM.
This store is independent of all ordinary JIMI account/chat databases.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from contextlib import contextmanager
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
import unicodedata


# 持久层只保存管理员、设备公钥及审计；会话/配对码/挑战全部驻留内存，重启后需重新认证。
# 下列上限同时约束猜码成本和内存占用，不能把手机显示昵称当作身份凭据。
SESSION_SECONDS = 8 * 3600
MAX_SESSIONS = 128
MAX_ACCOUNTS = 100
MAX_AUDIT = 10000
PAIR_SECONDS = 300
PROOF_PREFIX = b"JIMI-REMOTE-DEVICE-LOGIN-V1\n"
_TOKEN = re.compile(r"[0-9a-f]{64}\Z")
_REQUEST = re.compile(r"[0-9a-f]{32}\Z")
ACTION_NAMES = {
    "function.publish": "发布功能", "function.unpublish": "下架功能",
    "feature_flags.save": "修改手机功能开关",
    "feedback.accept": "受理反馈", "feedback.resolve": "解决反馈",
    "oxygen.hide": "下架 Oxygen 帖子", "oxygen.publish_anime": "发布番剧卡",
    "appeal.approve": "同意申诉并解封", "appeal.reject": "拒绝申诉",
    "user.rename": "修改用户昵称", "user.password": "重置用户密码",
    "user.ban": "封禁用户", "user.unban": "解除封禁", "user.plus": "调整 Plus 权限",
    "user.delete": "删除用户", "user.portrait": "查看用户画像", "message.delete": "删除消息", "room.clear": "清空聊天记录",
    "group.rename": "修改群名称", "group.disband": "解散群聊", "group.kick": "移除群成员",
    "group.assistant": "修改群助手", "announcement.save": "修改公告",
    "policy.draft": "保存协议草稿", "policy.publish": "发布协议", "policy.import_word": "导入 Word 协议草稿",
    "ai.save": "保存 AI 服务", "ai.delete": "删除 AI 服务", "ai.publish": "发布 AI 服务",
    "speech.save": "保存语音模型", "speech.select": "切换朗读服务", "speech.delete": "删除语音模型",
    "plus.policy": "修改 Plus 额度", "plus.price": "修改 Plus 价格",
    "plus.code": "更新收款码", "plus.code_delete": "删除收款码",
    "moderation.words": "编辑违禁词", "moderation.save": "修改违禁规则", "moderation.history_delete": "删除违规记录",
    "moderation.history_clear": "清空违规记录", "video.save": "保存视频条目",
    "video.delete": "删除视频条目", "update.publish": "发布更新",
    "update.publish_url": "发布更新链接", "update.edit": "修改更新信息",
    "update.withdraw": "撤回更新",
    "device.unbind": "解绑自己的管理手机",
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


def _device_key(value):
    # 只接受规范 DER 编码的 P-256 公钥，避免同一把钥匙以多种编码绕过唯一绑定约束。
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    try:
        if not isinstance(value, str) or len(value) > 256:
            raise ValueError
        raw = base64.b64decode(value, validate=True)
        key = serialization.load_der_public_key(raw)
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError
        canonical = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        if base64.b64encode(canonical).decode() != value:
            raise ValueError
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise AccountError("手机管理密钥无效。") from None
    return key, hashlib.sha256(canonical).hexdigest()


class AdminAccounts:
    # 从服务器管理窗口追踪一次绑定时，按以下顺序阅读。
    # _RemoteDeviceConsole.binding 发码 → 手机 claim_device → 电脑 approve_device。
    # 绑定成功后，后续登录只需 challenge 和签名。重启丢失的是进行中的申请和会话，
    # 已批准的绑定可以从 device_bindings 找回。迁移服务器时需要保留这个库。
    # 一把可重入锁协调内存凭据与 SQLite 事务；数据库外键保证删除账号时同步移除绑定。
    def __init__(self, base_dir):
        self.path = Path(base_dir) / "remote_admin_accounts.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._sessions = {}
        self._rates = {}
        self._device_rates = {}
        self._codes = {}
        self._pair_requests = {}
        self._challenges = {}
        self._code_secret = secrets.token_bytes(32)
        self._kdf_slots = threading.BoundedSemaphore(2)
        self._dummy_salt = secrets.token_bytes(16)
        with self._db() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2):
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
                CREATE TABLE IF NOT EXISTS audit_target_labels (
                    audit_id INTEGER PRIMARY KEY REFERENCES audit(id) ON DELETE CASCADE, label TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS device_bindings (
                    account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
                    public_key TEXT NOT NULL UNIQUE, device_name TEXT NOT NULL);
            """)
            if version < 2:
                db.execute("BEGIN IMMEDIATE")
                columns = {row[1] for row in db.execute("PRAGMA table_info(accounts)")}
                if "nickname" not in columns:
                    db.execute("ALTER TABLE accounts ADD COLUMN nickname TEXT NOT NULL DEFAULT ''")
                    db.execute("UPDATE accounts SET nickname=username")
                if "last_bound_at" not in columns:
                    db.execute("ALTER TABLE accounts ADD COLUMN last_bound_at REAL")
                db.execute("PRAGMA user_version=2")

    @contextmanager
    def _db(self):
        # DELETE journaling leaves no required WAL sidecar when the server stops.
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def list_accounts(self):
        with self._lock, self._db() as db:
            return [dict(row) for row in db.execute(
                "SELECT a.id, username, nickname, enabled, generation, created_at, last_bound_at IS NOT NULL AS ever_bound, "
                "d.account_id IS NOT NULL AS paired, COALESCE(d.device_name,'') AS device_name "
                "FROM accounts a LEFT JOIN device_bindings d ON d.account_id=a.id ORDER BY created_at")]

    def create(self, username, password):
        username, password = _username(username), _password(password)
        salt = secrets.token_bytes(16)
        verifier = _derive(password, salt)
        return self._create(username, username, salt, verifier)

    def create_device_account(self, nickname):
        # 界面展示可修改的昵称，内部仍按随机账号名查找。绑定表关联稳定的账号 ID，
        # 因此改昵称不要求用户重新配对。这里的空字段不提供可登录的初始密码。
        return self._create("rc_" + secrets.token_hex(16), _username(nickname), b"", b"")

    @staticmethod
    def _require_distinct_nickname(db, nickname, except_lookup=None):
        # The account table has at most MAX_ACCOUNTS entries. SQLite NOCASE only
        # folds ASCII; enforce the same Unicode comparison used for account handles.
        for row in db.execute("SELECT lookup,nickname FROM accounts"):
            if row["lookup"] != except_lookup and row["nickname"].casefold() == nickname.casefold():
                raise AccountError("此管理员昵称已被使用。", 409)

    def _create(self, username, nickname, salt, verifier):
        identifier = secrets.token_hex(16)
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] >= MAX_ACCOUNTS:
                raise AccountError("管理账号数量已达上限。")
            self._require_distinct_nickname(db, nickname)
            try:
                db.execute("INSERT INTO accounts (id,username,lookup,salt,verifier,enabled,generation,created_at,nickname) "
                           "VALUES (?,?,?,?,?,1,1,?,?)",
                           (identifier, username, username.casefold(), salt, verifier, time.time(), nickname))
            except sqlite3.IntegrityError as exc:
                raise AccountError("这个管理账号已经存在。") from exc
        return {"id": identifier, "username": username, "nickname": nickname, "enabled": True}

    def rename_nickname(self, username, nickname):
        lookup, nickname = _username(username).casefold(), _username(nickname)
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_distinct_nickname(db, nickname, except_lookup=lookup)
            if not db.execute("UPDATE accounts SET nickname=? WHERE lookup=?", (nickname, lookup)).rowcount:
                raise AccountError("未找到管理账号。", 404)

    def _change(self, username, query, values=()):
        # 重置密码、停用、删除统一撤销旧挑战与会话，generation 则兜底拒绝并发旧认证。
        lookup = _username(username).casefold()
        with self._lock, self._db() as db:
            row = db.execute("SELECT id FROM accounts WHERE lookup=?", (lookup,)).fetchone()
            if row is None:
                raise AccountError("未找到管理账号。", 404)
            db.execute(query, (*values, lookup))
            self._invalidate_device_attempts(row["id"])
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

    def _prune_device_attempts(self, now):
        for attempts in (self._codes, self._pair_requests, self._challenges):
            for key in [k for k, item in attempts.items() if item["expires_at"] <= now]:
                del attempts[key]

    def _invalidate_device_attempts(self, account_id):
        for attempts in (self._codes, self._challenges):
            for key in [k for k, item in attempts.items() if item["id"] == account_id]:
                del attempts[key]
        for item in self._pair_requests.values():
            if item["id"] == account_id:
                item["state"] = "rejected"

    def _device_rate(self, action, peer, now, *, per_peer, total):
        self._device_rates = {key: value for key, value in self._device_rates.items() if now - value[0] < 60}
        budgets = ((action, total), ((action, str(peer)[:128]), per_peer))
        for key, limit in budgets:
            if self._device_rates.get(key, (now, 0))[1] >= limit:
                raise AccountError("尝试过于频繁，请一分钟后再试。", 429, "ADMIN_RATE_LIMIT")
        for key, _ in budgets:
            start, count = self._device_rates.get(key, (now, 0))
            self._device_rates[key] = (start, count + 1)

    def _code_digest(self, code):
        return hmac.digest(self._code_secret, code.encode("ascii"), "sha256")

    def issue_device_code(self, username):
        # 入口要求先选中已启用账号；已绑定时拒绝发码，由桌面先确认解绑，绝不覆盖现有手机。
        now = time.time()
        with self._lock, self._db() as db:
            self._prune_device_attempts(now)
            row = db.execute("SELECT id,enabled,generation FROM accounts WHERE lookup=?", (_username(username).casefold(),)).fetchone()
            if not row or not row["enabled"]:
                raise AccountError("请选择一个已启用的管理账号。")
            if db.execute("SELECT 1 FROM device_bindings WHERE account_id=?", (row["id"],)).fetchone():
                raise AccountError("此账号已绑定手机，请先解绑。", 409)
            self._invalidate_device_attempts(row["id"])
            while True:
                code = f"{secrets.randbelow(1000000):06d}"
                digest = self._code_digest(code)
                if digest not in self._codes:
                    break
            expires_at = now + PAIR_SECONDS
            self._codes[digest] = {"id": row["id"], "generation": row["generation"], "expires_at": expires_at}
            return {"code": code, "expires_at": expires_at}

    def claim_device(self, code, public_key, device_name, peer=""):
        # 六位码仅换取待审批申请并立即消费；比较码供电脑与手机核对，批准前不能登录。
        now = time.time()
        with self._lock, self._db() as db:
            self._device_rate("claim", peer, now, per_peer=6, total=24)
            self._prune_device_attempts(now)
            if not isinstance(code, str) or not re.fullmatch("[0-9]{6}", code):
                raise AccountError("配对码无效或已过期。", 403, "INVALID_PAIR_CODE")
            digest = self._code_digest(code)
            ticket = self._codes.get(digest)
            if not ticket:
                raise AccountError("配对码无效或已过期。", 403, "INVALID_PAIR_CODE")
            _, fingerprint = _device_key(public_key)
            # This is an untrusted label in a local approval dialog. Strip direction
            # controls and line breaks; the independent comparison code identifies the request.
            label = device_name[:256] if isinstance(device_name, str) else ""
            label = "".join(ch for ch in label if not unicodedata.category(ch).startswith("C"))
            device_name = " ".join(label.split())[:64] or "Android 手机"
            row = db.execute("SELECT username,nickname,generation,enabled FROM accounts WHERE id=?", (ticket["id"],)).fetchone()
            if not row or not row["enabled"] or row["generation"] != ticket["generation"]:
                raise AccountError("配对码无效或已过期。", 403, "INVALID_PAIR_CODE")
            if db.execute("SELECT 1 FROM device_bindings WHERE public_key=? OR account_id=?", (public_key, ticket["id"])).fetchone():
                raise AccountError("账号或手机已绑定，请先解绑。", 409)
            if len(self._pair_requests) >= 256:
                raise AccountError("配对请求繁忙，请稍后重试。", 429)
            del self._codes[digest]
            # 三者分工不同。request_id 选中待审记录，poll_token 允许申请手机查询或取消，
            # comparison_code 给双方肉眼核对。同为六位数的初始配对码到此已经失效。
            request_id, poll_token = secrets.token_hex(16), secrets.token_hex(32)
            comparison = f"{secrets.randbelow(1000000):06d}"
            self._pair_requests[request_id] = {**ticket, "username": row["username"], "device_name": device_name,
                "public_key": public_key, "fingerprint": fingerprint, "comparison_code": comparison,
                "poll_digest": hashlib.sha256(poll_token.encode()).digest(), "state": "pending", "expires_at": now + PAIR_SECONDS}
            return {"request_id": request_id, "poll_token": poll_token, "comparison_code": comparison,
                    "nickname": row["nickname"], "expires_at": now + PAIR_SECONDS}

    def pending_devices(self):
        with self._lock, self._db() as db:
            self._prune_device_attempts(time.time())
            names = dict(db.execute("SELECT id,nickname FROM accounts"))
            return [dict(request_id=key, nickname=names[item["id"]], **{field: item[field] for field in
                    ("username", "device_name", "fingerprint", "comparison_code", "expires_at")})
                    for key, item in self._pair_requests.items() if item["state"] == "pending" and item["id"] in names]

    def _pending_request(self, request_id):
        self._prune_device_attempts(time.time())
        item = self._pair_requests.get(request_id) if isinstance(request_id, str) else None
        if not item or item["state"] != "pending":
            raise AccountError("配对请求已过期或已处理。", 409)
        return item

    def approve_device(self, request_id):
        # 事务内复查账号代次并利用唯一约束保证一账号一手机；成功后禁用旧密码认证材料。
        with self._lock, self._db() as db:
            item = self._pending_request(request_id)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT enabled,generation FROM accounts WHERE id=?", (item["id"],)).fetchone()
            if not row or not row["enabled"] or row["generation"] != item["generation"]:
                raise AccountError("管理账号状态已改变，请重新配对。", 409)
            try:
                db.execute("INSERT INTO device_bindings VALUES (?,?,?)", (item["id"], item["public_key"], item["device_name"]))
            except sqlite3.IntegrityError:
                item["state"] = "rejected"
                raise AccountError("账号或手机已绑定，请先解绑。", 409) from None
            db.execute("UPDATE accounts SET last_bound_at=?,generation=generation+1,salt=X'',verifier=X'' WHERE id=?", (time.time(), item["id"]))
            db.commit()
            self._invalidate_device_attempts(item["id"])
            # 上一行一并拒绝了该账号所有在途申请。只恢复本次已提交成功的申请，
            # 让它的轮询返回 approved，同时保持其他旧申请失效。
            item["state"] = "approved"

    def reject_device(self, request_id):
        with self._lock:
            self._pending_request(request_id)["state"] = "rejected"

    def device_pair_status(self, request_id, poll_token, *, cancel=False):
        with self._lock, self._db() as db:
            self._prune_device_attempts(time.time())
            item = self._pair_requests.get(request_id) if isinstance(request_id, str) else None
            if (not item or not isinstance(poll_token, str) or not _TOKEN.fullmatch(poll_token)
                    or not hmac.compare_digest(item["poll_digest"], hashlib.sha256(poll_token.encode()).digest())):
                return {"state": "expired"}
            if cancel and item["state"] == "pending":
                item["state"] = "rejected"
            row = db.execute("SELECT nickname FROM accounts WHERE id=?", (item["id"],)).fetchone()
            return {"state": item["state"], "nickname": row[0] if row else ""}

    def revoke_device(self, username, *, actor=None, expected_generation=None):
        # 只删除设备关系并提高代次；账号、昵称、曾绑定标记和审计历史留存，支持重新绑定。
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id,generation FROM accounts WHERE lookup=?", (_username(username).casefold(),)).fetchone()
            if not row or (actor and (actor["id"] != row["id"] or actor["generation"] != row["generation"])):
                raise AccountError("管理账号状态已改变。", 409)
            if expected_generation is not None and expected_generation != row["generation"]:
                raise AccountError("手机绑定状态已改变，请重新核对设备。", 409)
            db.execute("DELETE FROM device_bindings WHERE account_id=?", (row["id"],))
            db.execute("UPDATE accounts SET generation=generation+1 WHERE id=?", (row["id"],))
            if actor:
                self._insert_audit(db, actor, "operation", "device.unbind", "", True,
                                   actor["nickname"] + " 解绑了自己的管理手机", "unbind:" + actor["session_id"])
            db.commit()
            self._invalidate_device_attempts(row["id"])
            self._sessions = {key: p for key, p in self._sessions.items() if p["id"] != row["id"]}

    def device_challenge(self, public_key, channel, peer=""):
        # 挑战绑定内层 TLS 通道和账号代次，另一连接截获签名也不能拿来创建会话。
        now = time.time()
        with self._lock, self._db() as db:
            self._device_rate("challenge", peer, now, per_peer=20, total=120)
            self._prune_device_attempts(now)
            if not isinstance(channel, str) or not _TOKEN.fullmatch(channel):
                raise AccountError("请通过加密管理连接登录。", 403)
            _device_key(public_key)
            row = db.execute("SELECT id,enabled,generation FROM accounts a JOIN device_bindings d ON d.account_id=a.id "
                             "WHERE public_key=?", (public_key,)).fetchone()
            if not row:
                raise AccountError("这台手机尚未绑定管理账号。", 403, "DEVICE_NOT_ENROLLED")
            if not row["enabled"]:
                raise AccountError("管理账号已停用。", 403, "ADMIN_DISABLED")
            challenge = secrets.token_hex(32)
            self._challenges[challenge] = {"id": row["id"], "generation": row["generation"], "public_key": public_key,
                                           "channel": channel, "expires_at": now + 60}
            return {"challenge": challenge}

    def device_login(self, public_key, challenge, signature, channel):
        # 先消费一次性挑战再验证签名；失败重试需新挑战，成功提交审计后才发出会话令牌。
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        denied = AccountError("手机验证失效，请重新连接。", 401, "ADMIN_UNAUTHORIZED")
        with self._lock, self._db() as db:
            self._prune_device_attempts(time.time())
            proof = self._challenges.get(challenge) if isinstance(challenge, str) else None
            if not proof or proof["channel"] != channel or proof["public_key"] != public_key:
                raise denied
            del self._challenges[challenge]
            key, _ = _device_key(public_key)
            try:
                if not isinstance(signature, str) or len(signature) > 128:
                    raise ValueError
                key.verify(base64.b64decode(signature, validate=True), PROOF_PREFIX + challenge.encode("ascii"), ec.ECDSA(hashes.SHA256()))
            except (ValueError, TypeError, InvalidSignature, binascii.Error):
                raise denied from None
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT a.* FROM accounts a JOIN device_bindings d ON d.account_id=a.id WHERE public_key=?", (public_key,)).fetchone()
            if not row or not row["enabled"] or row["id"] != proof["id"] or row["generation"] != proof["generation"]:
                raise denied
            return self._issue_session(db, row, time.time())

    def _rate(self, lookup, now):
        # Bound both total password work and per-account guesses; do not store arbitrary IPs.
        self._rates = {k: v for k, v in self._rates.items() if now - v[0] < 60}
        for key, limit in ((("global",), 30), (("user", lookup), 5)):
            start, count = self._rates.get(key, (now, 0))
            if count >= limit or (key not in self._rates and len(self._rates) >= 256):
                raise AccountError("登录尝试过于频繁，请一分钟后重试。", 429, "ADMIN_RATE_LIMIT")
            self._rates[key] = (start, count + 1)

    def login(self, username, password, peer=""):
        # KDF 在账号锁外执行并以信号量限并发；返回前重新检查代次，防止密码计算期间被停用。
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
            result = self._issue_session(db, fresh, now)
            self._rates.pop(("user", lookup), None)
            return result

    def _issue_session(self, db, row, now):
        # 登录事件以新 session_id 为单位。页面刷新或翻页只走 authenticate，
        # 单独需要追踪的操作在业务层调用 audit_operation，避免每个请求都产生登录记录。
        self._sessions = {k: v for k, v in self._sessions.items() if v["expires_at"] > now}
        if len(self._sessions) >= MAX_SESSIONS:
            raise AccountError("管理会话数量已达上限，请稍后再试。", 429)
        token, session_id = secrets.token_hex(32), secrets.token_hex(16)
        public = {"id": row["id"], "username": row["username"], "nickname": row["nickname"]}
        principal = {**public, "generation": row["generation"], "session_id": session_id, "expires_at": now + SESSION_SECONDS}
        self._insert_audit(db, principal, "login", "login", "", True, row["nickname"] + " 登录了远程管理", "login:" + session_id)
        db.commit()
        self._sessions[hashlib.sha256(token.encode()).hexdigest()] = principal
        return {"token": token, "principal": public, "expires_at": principal["expires_at"]}

    def authenticate(self, token):
        # 内存只索引令牌摘要；每次认证重读启用状态/代次/昵称，不把旧会话当永久授权。
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self._lock, self._db() as db:
            principal = self._sessions.get(digest)
            if not principal:
                return None
            row = db.execute("SELECT enabled,generation,nickname FROM accounts WHERE id=?", (principal["id"],)).fetchone()
            if (principal["expires_at"] <= time.time() or not row or not row["enabled"]
                    or row["generation"] != principal["generation"]):
                self._sessions.pop(digest, None)
                return None
            return {**principal, "nickname": row["nickname"]}

    def logout(self, token):
        self.revoke_session_digest(hashlib.sha256(str(token).encode()).hexdigest())

    def revoke_session_digest(self, digest):
        with self._lock:
            self._sessions.pop(digest, None)

    def revoke_all(self):
        with self._lock:
            self._sessions.clear()
            self._challenges.clear()
            self._codes.clear()
            self._pair_requests.clear()

    @staticmethod
    def _insert_audit(db, actor, kind, action, target, success, message, event_key):
        db.execute("INSERT OR IGNORE INTO audit (at,actor,account_id,kind,action,target,success,message,event_key)"
                   " VALUES (?,?,?,?,?,?,?,?,?)",
                   (time.time(), actor.get("nickname") or actor["username"], actor["id"], kind, action, target, int(success), message, event_key))
        db.execute("DELETE FROM audit WHERE id <= COALESCE((SELECT id FROM audit ORDER BY id DESC LIMIT 1 OFFSET ?),0)",
                   (MAX_AUDIT,))

    def audit_operation(self, actor, action, target, success, request_id, *, target_label=""):
        # Only known operation names, identifiers and outcome are persisted.
        # Passwords, key values, request bodies and exception text are never accepted.
        if not actor or action not in ACTION_NAMES:
            return
        target = str(target)[:160]
        target = "".join(c for c in target if ord(c) >= 32 and ord(c) != 127)
        request_id = request_id if isinstance(request_id, str) and _REQUEST.fullmatch(request_id) else secrets.token_hex(16)
        event_key = actor["session_id"] + ":" + action + ":" + request_id
        with self._lock, self._db() as db:
            row = db.execute("SELECT nickname FROM accounts WHERE id=?", (actor["id"],)).fetchone()
            actor = {**actor, "nickname": row[0] if row else actor.get("nickname") or actor["username"]}
            message = actor["nickname"] + " " + ACTION_NAMES[action] + (" 成功" if success else " 失败")
            self._insert_audit(db, actor, "operation", action, target, success, message, event_key)
            if target_label:
                db.execute("INSERT OR IGNORE INTO audit_target_labels SELECT id,? FROM audit WHERE event_key=?",
                           (target_label[:200], event_key))

    def audit_page(self, cursor=0):
        # 用递增审计 ID 向旧记录翻页，比偏移量分页更能容忍翻页期间新增日志或淘汰旧日志。
        if type(cursor) is not int or not 0 <= cursor <= 10**12:
            raise AccountError("日志分页参数无效。")
        with self._lock, self._db() as db:
            rows = db.execute("SELECT a.id,at,actor,kind,action,target,success,message,label AS target_label "
                              "FROM audit a LEFT JOIN audit_target_labels t ON t.audit_id=a.id "
                              "WHERE (?=0 OR a.id<?) ORDER BY a.id DESC LIMIT 11", (cursor, cursor)).fetchall()
            more = len(rows) > 10
            items = [dict(row) for row in rows[:10]]
            return {"items": items, "has_more": more, "next_cursor": items[-1]["id"] if more else None}
