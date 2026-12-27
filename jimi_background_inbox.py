"""Read-only device inbox for the optional Android background receiver.

Chat JSON remains authoritative. A bounded durable event journal is updated
after commits, so waiting requests neither reload history nor hold DB_LOCK.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import secrets
import sqlite3
import threading
import time
from typing import Any, Callable

from flask import jsonify, request


class InboxError(Exception):
    # 将稳定业务错误代码与 HTTP 状态绑定，路由无需暴露内部异常详情。
    def __init__(self, code: str, message: str, status: int = 403):
        super().__init__(message)
        self.code, self.status = code, status


class BackgroundInbox:
    MAX_EVENTS = 20000
    RETENTION_SECONDS = 7 * 86400
    TOKEN_LIFETIME = 180 * 86400

    # 事件日志与主聊天 JSON 分离；SQLite 连接由同一条件锁串行访问，长轮询另有并发上限。
    def __init__(self, path: str, snapshot: Callable[[], dict], *, max_waiters: int = 6):
        self._snapshot = snapshot
        self._changed = threading.Condition(threading.RLock())
        self._waiters = threading.BoundedSemaphore(max_waiters)
        self._closed = False
        self._dirty = False
        self._revision = 0
        self._state: dict[str, Any] = {}
        self._current: dict[tuple[str, str], int] = {}
        self._attempts: dict[str, tuple[float, int]] = {}
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=5)
        self._db.executescript("""
            PRAGMA journal_mode=DELETE;
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tokens (
                digest TEXT PRIMARY KEY, phone TEXT NOT NULL, password_tag TEXT NOT NULL,
                created REAL NOT NULL, expires REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS tokens_phone ON tokens(phone, created);
            CREATE TABLE IF NOT EXISTS seen (room TEXT NOT NULL, message TEXT NOT NULL,
                PRIMARY KEY(room, message));
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT NOT NULL, message TEXT NOT NULL,
                sender TEXT NOT NULL, sender_name TEXT NOT NULL, text TEXT NOT NULL, created REAL NOT NULL,
                removed INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS events_message ON events(room, message);
            CREATE TABLE IF NOT EXISTS recipients (
                seq INTEGER NOT NULL, phone TEXT NOT NULL, PRIMARY KEY(seq, phone));
            CREATE INDEX IF NOT EXISTS recipients_phone ON recipients(phone, seq);
        """)
        if "removed" not in {row[1] for row in self._db.execute("PRAGMA table_info(events)")}:
            self._db.execute("ALTER TABLE events ADD COLUMN removed INTEGER NOT NULL DEFAULT 0")
        self._db.execute("INSERT OR IGNORE INTO meta VALUES ('generation', ?)", (secrets.token_hex(12),))
        self._db.execute("INSERT OR IGNORE INTO meta VALUES ('secret', ?)", (secrets.token_hex(32),))
        self._db.commit()
        self._generation = self._db.execute("SELECT value FROM meta WHERE key='generation'").fetchone()[0]
        self._secret = bytes.fromhex(self._db.execute("SELECT value FROM meta WHERE key='secret'").fetchone()[0])
        self._seen = set(self._db.execute("SELECT room,message FROM seen"))
        self._current = dict.fromkeys(self._db.execute("SELECT room,message FROM events"), 0)
        try:
            self.refresh()
        except Exception:
            self._db.close()
            raise

    # 先标记关闭并唤醒等待者，再关闭数据库；重复关闭不重复释放资源。
    def close(self) -> None:
        with self._changed:
            if self._closed:
                return
            self._closed = True
            self._changed.notify_all()
            self._db.close()

    # 先获取应用快照再进入通知锁，保持 DB_LOCK → 通知锁的固定顺序。
    def refresh(self) -> None:
        # The callback acquires the app's DB_LOCK before our journal lock.
        # No waiter ever takes those locks in the reverse order.
        # A JSON commit can finish between releasing DB_LOCK in _snapshot()
        # and acquiring the journal lock. Never apply its older ACL/chat view.
        for _ in range(3):
            with self._changed:
                if self._closed:
                    return
                revision = self._revision
            state = self._snapshot()
            with self._changed:
                if revision == self._revision:
                    self.reconcile(state)
                    return
        raise InboxError("BACKGROUND_UNAVAILABLE", "后台收信正在同步，请稍后再试", 503)

    # 全量重建索引视图；首次初始化仅登记历史，不把历史消息当作新通知推送。
    def reconcile(self, state: dict) -> None:
        with self._changed:
            if self._closed:
                return
            # 这里长期保留的是收件资格和已读状态。聊天正文只在重建过程中用来提取索引，
            # 不要直接把整个 state 保存为成员，否则会让已经读完的完整聊天库常驻内存。
            self._state = {key: value for key, value in state.items() if key != "chats"}
            if self._dirty:
                self._seen = set(self._db.execute("SELECT room,message FROM seen"))
                self._current = dict.fromkeys(self._db.execute("SELECT room,message FROM events"), 0)
            # 索引更新可能在改完内存后、提交 SQL 前失败。因此先置脏，退出事务成功才清除。
            # 重试时用 SQLite 还原内存视图，不能仅仅重跑一次失败的 INSERT。
            self._dirty = True
            with self._db:
                initialized = self._db.execute("SELECT 1 FROM meta WHERE key='initialized'").fetchone() is not None
                self._index(state.get("chats", {}), emit=initialized)
                self._db.execute("INSERT OR IGNORE INTO meta VALUES ('initialized', '1')")
            self._dirty = False
            self._changed.notify_all()

    # 在主 JSON 提交后增量维护通知日志；失败回滚 SQL 并设置脏标记供下次重建。
    def database_saved(self, kind: str, data: Any) -> None:
        with self._changed:
            if self._closed:
                return
            self._revision += 1
            if self._dirty:
                # A full snapshot is already required. Do not emit or redact
                # notifications using in-memory indexes from a rolled-back write.
                return
            try:
                if kind == "chats":
                    self._index(data, emit=True)
                else:
                    # The JSON caller can continue mutating its object after
                    # save_db returns. Freeze just the relatively small ACLs.
                    self._state[kind] = json.loads(json.dumps(data, ensure_ascii=False))
                self._db.commit()
                self._changed.notify_all()
            except Exception:
                self._db.rollback()
                self._dirty = True
                self._changed.notify_all()
                raise

    # 保存密码的带密钥摘要而非密码本身，密码改变会使旧后台令牌失效。
    def _password_tag(self, password: str) -> str:
        return hmac.new(self._secret, password.encode("utf-8"), hashlib.sha256).hexdigest()

    # 账号删除或完全封禁时拒绝后台收信；普通聊天封禁仍可收取消息。
    def _allowed(self, phone: str) -> None:
        if self._dirty:
            raise InboxError("BACKGROUND_UNAVAILABLE", "后台收信正在同步，请稍后再试", 503)
        if phone not in self._state.get("users", {}):
            raise InboxError("BACKGROUND_AUTH_REQUIRED", "账号凭据已失效，请重新登录")
        ban = self._state.get("bans", {}).get(phone) or {}
        if ban.get("mode") == "full" and not ban.get("revoked_at"):
            try:
                active = float(ban.get("until", 0)) > time.time()
            except (ValueError, TypeError):
                active = True
            if active:
                raise InboxError("ACCOUNT_FULL_BANNED", "账号已被完全封禁，后台收信已暂停")

    # 通知发送前要求接受当前协议，避免后台绕过前台协议确认。
    def _policy_allowed(self, phone: str) -> None:
        policies = self._state.get("policies", {})
        published = policies.get("published") or {}
        accepted = policies.get("acceptances", {}).get(phone) or {}
        if published.get("version") and accepted.get("version") != published["version"]:
            raise InboxError("POLICY_REQUIRED", "请打开 JIMI 阅读并同意新版协议")

    def _latest(self) -> int:
        row = self._db.execute("SELECT seq FROM sqlite_sequence WHERE name='events'").fetchone()
        return int(row[0]) if row else 0

    def _cursor(self, number: int) -> str:
        return f"{self._generation}:{number}"

    # 只向密码匹配的账号发放随机令牌；库中保存摘要，并限制每账号有效令牌数量。
    def _register(self, phone: str, password: str) -> dict:
        current = self._state.get("users", {}).get(phone)
        if not isinstance(current, str) or not hmac.compare_digest(current.encode("utf-8"), password.encode("utf-8")):
            raise InboxError("BACKGROUND_AUTH_REQUIRED", "账号或密码错误")
        self._allowed(phone)
        token = secrets.token_urlsafe(32)
        now = time.time()
        self._db.execute("DELETE FROM tokens WHERE expires <= ?", (now,))
        self._db.execute("INSERT INTO tokens VALUES (?,?,?,?,?)", (
            hashlib.sha256(token.encode()).hexdigest(), phone, self._password_tag(current), now, now + self.TOKEN_LIFETIME))
        self._db.execute("DELETE FROM tokens WHERE phone=? AND digest NOT IN "
                         "(SELECT digest FROM tokens WHERE phone=? ORDER BY created DESC LIMIT 8)", (phone, phone))
        self._db.commit()
        return {"status": "success", "token": token, "phone": phone, "cursor": self._cursor(self._latest())}

    # 把来源与账号组成有限速率记录；失败请求累积次数，成功后释放该键。
    def register(self, phone: Any, password: Any, *, source: str = "") -> dict:
        if not isinstance(phone, str) or not phone or len(phone) > 80 or not isinstance(password, str) or not password or len(password) > 4096:
            raise InboxError("BACKGROUND_AUTH_REQUIRED", "请填写账号和密码", 400)
        if self._dirty:
            self.refresh()
        with self._changed:
            if self._closed:
                raise InboxError("BACKGROUND_UNAVAILABLE", "后台收信服务暂时不可用", 503)
            key = hashlib.sha256((source + "\n" + phone).encode()).hexdigest()
            now = time.time()
            start, attempts = self._attempts.get(key, (now, 0))
            if now - start >= 600:
                start, attempts = now, 0
            if attempts >= 10:
                raise InboxError("BACKGROUND_RATE_LIMIT", "尝试过于频繁，请稍后再试", 429)
            if len(self._attempts) >= 1024:
                self._attempts = {k: v for k, v in self._attempts.items() if now - v[0] < 600}
                if len(self._attempts) >= 1024:
                    self._attempts.pop(next(iter(self._attempts)))
            self._attempts[key] = (start, attempts + 1)
            result = self._register(phone, password)
            self._attempts.pop(key, None)
            return result

    # 每次读取都校验到期时间、账号状态及当前密码标签，不依赖发放时的权限快照。
    def _authenticate(self, token: str) -> str:
        if self._closed:
            raise InboxError("BACKGROUND_UNAVAILABLE", "后台收信服务暂时不可用", 503)
        if not isinstance(token, str) or not 32 <= len(token) <= 128:
            raise InboxError("BACKGROUND_AUTH_REQUIRED", "后台收信凭据已失效，请重新登录")
        row = self._db.execute("SELECT phone,password_tag,expires FROM tokens WHERE digest=?",
                               (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        if not row or row[2] <= time.time():
            raise InboxError("BACKGROUND_AUTH_REQUIRED", "后台收信凭据已失效，请重新登录")
        phone, tag, _ = row
        self._allowed(phone)
        password = self._state["users"][phone]
        if not isinstance(password, str) or not hmac.compare_digest(tag, self._password_tag(password)):
            raise InboxError("BACKGROUND_AUTH_REQUIRED", "密码已修改，请重新登录")
        return phone

    # 持有令牌即可撤销它，包括已经因改密或封禁而不能读取消息的令牌。
    def revoke(self, token: str) -> None:
        with self._changed:
            if self._closed:
                raise InboxError("BACKGROUND_UNAVAILABLE", "后台收信服务暂时不可用", 503)
            if not isinstance(token, str) or not 32 <= len(token) <= 128:
                raise InboxError("BACKGROUND_AUTH_REQUIRED", "缺少后台收信凭据")
            # Possession is sufficient to discard a credential, including
            # after a ban or password change made it unusable for reads.
            self._db.execute("DELETE FROM tokens WHERE digest=?", (hashlib.sha256(token.encode()).hexdigest(),))
            self._db.commit()
            self._changed.notify_all()

    # 按发送者推导唯一另一方；账号中存在分隔符歧义时不猜测收件人。
    def _private_peer(self, room: str, sender: str) -> str | None:
        candidates = set()
        if room.startswith(sender + "_"):
            candidates.add(room[len(sender) + 1:])
        if room.endswith("_" + sender):
            candidates.add(room[:-(len(sender) + 1)])
        candidates = {p for p in candidates if p != sender and p in self._state.get("users", {})
                      and room == f"{min(p, sender)}_{max(p, sender)}"}
        return next(iter(candidates)) if len(candidates) == 1 else None

    # 群成员与双向好友关系以当前权限快照决定，取消息时还会再次检查。
    def _recipients(self, room: str, sender: str) -> set[str]:
        users, friends = self._state.get("users", {}), self._state.get("friends", {})
        if room.startswith("group:"):
            group = self._state.get("groups", {}).get(room[6:]) or {}
            return {p for p in group.get("members", []) if p in users and p != sender}
        peer = self._private_peer(room, sender)
        if peer and sender in users and sender in friends.get(peer, []) and peer in friends.get(sender, []):
            return {peer}
        return set()

    @staticmethod
    # 通知只保留短摘要；附件使用类型和文件名，不在通知数据库保存附件正文。
    def _summary(message: dict) -> str:
        kind = message.get("type", "text")
        if kind == "image":
            return "[图片]"
        if kind == "share":
            return "[分享]"
        if kind in {"file", "audio", "video"}:
            metadata = message.get("attachment")
            metadata = metadata if isinstance(metadata, dict) else {}
            label = "语音" if kind == "audio" and metadata.get("voice") else {"file": "文件", "audio": "音频", "video": "视频"}[kind]
            name = str(metadata.get("name") or "").replace("\x00", "")
            return f"[{label}] {name}"[:240]
        return str(message.get("msg") or "新消息").replace("\x00", "")[:240]

    # 逐房间发现新 ID 并登记收件人；撤回或删除清空事件正文，保留游标连续性。
    def _index(self, chats: dict, *, emit: bool) -> None:
        current: dict[tuple[str, str], int] = {}
        # current 已经包含可通知的 ID。只额外记录撤回、输入中等仍存在的
        # 例外项，避免每次发消息都为全部历史再建一份 set。
        inactive: set[tuple[str, str]] = set()
        fresh = []
        for room, messages in chats.items():
            if not isinstance(room, str) or not isinstance(messages, list):
                continue
            for position, message in enumerate(messages, start=1):
                if not isinstance(message, dict):
                    continue
                identifier = message.get("id")
                if not isinstance(identifier, str) or not identifier:
                    continue
                key = (room, identifier)
                if message.get("type", "text") not in {"text", "image", "share", "system", "file", "audio", "video"}:
                    inactive.add(key)
                    continue
                if emit and key not in self._seen and key not in current:
                    fresh.append((key, message))
                current[key] = position
        now = time.time()
        if not emit:
            # 首次建库不推送历史记录，直接流式写入 ID，避免保留逐条消息引用。
            self._db.executemany("INSERT OR IGNORE INTO seen VALUES (?,?)",
                                 (key for key in current if key not in self._seen))
        for (room, identifier), message in fresh:
            self._db.execute("INSERT OR IGNORE INTO seen VALUES (?,?)", (room, identifier))
            sender = str(message.get("sender") or "")
            recipients = self._recipients(room, sender)
            if not recipients:
                continue
            row = self._db.execute("INSERT INTO events(room,message,sender,sender_name,text,created) VALUES (?,?,?,?,?,?)",
                                  (room, identifier, sender, str(message.get("sender_name") or sender)[:100],
                                   self._summary(message), now))
            self._db.executemany("INSERT INTO recipients VALUES (?,?)", ((row.lastrowid, p) for p in recipients))
        # _seen 用于防止旧消息被当成新消息投递，_current 用于定位仍有效的消息及其在房间里的位置。
        # 通知事件有保留期限，不能只凭事件表查重，否则下次重建会把过期通知再发一次。
        # Keep the set aligned with the transaction only after SQL succeeds.
        self._seen.update((key for key, _ in fresh) if emit else current.keys())
        self._db.executemany("UPDATE events SET removed=1,text='',sender_name='' WHERE room=? AND message=?",
                             (key for key in self._current if key not in current))
        self._current = current
        latest = self._latest()
        self._db.execute("DELETE FROM events WHERE seq <= ? OR created < ?", (latest - self.MAX_EVENTS, now - self.RETENTION_SECONDS))
        self._db.execute("DELETE FROM recipients WHERE NOT EXISTS (SELECT 1 FROM events WHERE events.seq=recipients.seq)")
        absent = {key for key in self._seen if key not in current and key not in inactive}
        if absent:
            retained = set(self._db.execute("SELECT room,message FROM events"))
            obsolete = absent - retained
            self._db.executemany("DELETE FROM seen WHERE room=? AND message=?", obsolete)
            self._seen.difference_update(obsolete)

    # 数据库先按收件人筛选，再过滤已读、撤回和权限变化；游标可前进但不返回无权事件。
    def _read(self, phone: str, after: int, limit: int) -> tuple[int, list[dict]]:
        latest = self._latest()
        rows = self._db.execute("SELECT e.seq,e.room,e.message,e.sender,e.sender_name,e.text,e.removed FROM events e "
                                "JOIN recipients r ON r.seq=e.seq WHERE r.phone=? AND e.seq>? ORDER BY e.seq LIMIT ?",
                                (phone, after, limit)).fetchall()
        events = []
        cursor = after
        for seq, room, message, sender, name, text, removed in rows:
            cursor = seq
            position = self._current.get((room, message), 0)
            read_to = self._state.get("reads", {}).get(phone, {}).get(room, 0)
            try:
                read_to = int(read_to or 0)
            except (ValueError, TypeError):
                read_to = 0
            if removed or position <= read_to or not position or phone not in self._recipients(room, sender):
                continue
            group = room.startswith("group:")
            target = room[6:] if group else sender
            group_info = self._state.get("groups", {}).get(target) or {}
            events.append({"id": f"{self._generation}:{seq}", "conversation_id": target,
                           "conversation_name": str(group_info.get("name") or name)[:100],
                           "group": group, "sender_name": name, "text": text})
        if len(rows) < limit:
            cursor = latest
        return cursor, events

    # 条件等待释放通知锁；每次唤醒重新鉴权，最多六个长等待者，超额请求改为立即返回。
    def poll(self, token: str, *, cursor: Any = "", wait: Any = 25, limit: Any = 50) -> dict:
        if (not isinstance(cursor, str) or len(cursor) > 100 or isinstance(wait, bool)
                or not isinstance(wait, (float, int)) or not math.isfinite(wait) or not 0 <= wait <= 25
                or type(limit) is not int or not 1 <= limit <= 50):
            raise InboxError("BACKGROUND_INVALID_REQUEST", "收信参数无效", 400)
        if self._dirty:
            self.refresh()
        with self._changed:
            phone = self._authenticate(token)
            self._policy_allowed(phone)
            latest = self._latest()
            # 通知游标由索引代次和全局事件序号组成，与聊天页的 after_index 不能混用。
            # 收到 reset 时客户端应保存新游标，从最新位置继续，不能把这次空列表当作请求失败。
            prefix, _, digits = cursor.partition(":")
            if prefix != self._generation or not digits.isascii() or not digits.isdigit() or int(digits) > latest:
                return {"status": "success", "cursor": self._cursor(latest), "events": [], "reset": True}
            after = int(digits)
        acquired = self._waiters.acquire(blocking=False)
        if not acquired:
            wait = 0  # Keep HTTP workers available for sends and interactive UI.
        deadline = time.monotonic() + wait
        try:
            with self._changed:
                # 条件等待会释放锁。等待期间可能退出账号、修改密码或发布新协议，
                # 收到唤醒信号后要重新验证，再决定能否读取事件。
                while True:
                    phone = self._authenticate(token)
                    self._policy_allowed(phone)
                    after, events = self._read(phone, after, limit)
                    if not events and after < self._latest():
                        continue  # Skip filtered/deleted rows without delaying a later valid message.
                    remaining = deadline - time.monotonic()
                    if events or remaining <= 0:
                        return {"status": "success", "cursor": self._cursor(after), "events": events,
                                "retry_after": 0 if acquired else 3}
                    self._changed.wait(remaining)
        finally:
            if acquired:
                self._waiters.release()


# 只注册后台读信相关路由和登录附加令牌，不修改普通聊天的写入接口。
def install_background_inbox(app, path: str, snapshot: Callable[[], dict]) -> BackgroundInbox:
    inbox = BackgroundInbox(path, snapshot)

    def bearer() -> str:
        auth = request.headers.get("Authorization", "")
        return auth[7:] if auth.startswith("Bearer ") else ""

    def result(action):
        try:
            return jsonify(action())
        except InboxError as exc:
            return jsonify(status="error", code=exc.code, msg=str(exc)), exc.status
        except (OSError, sqlite3.Error):
            app.logger.exception("background_inbox_unavailable")
            return jsonify(status="error", code="BACKGROUND_UNAVAILABLE", msg="后台收信服务暂时不可用"), 503

    def register():
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            data = {}
        return result(lambda: inbox.register(data.get("phone"), data.get("password"), source=request.remote_addr or ""))

    def messages():
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            data = {}
        return result(lambda: inbox.poll(bearer(), cursor=data.get("cursor", ""), wait=data.get("wait", 25), limit=data.get("limit", 50)))

    def revoke():
        def action():
            inbox.revoke(bearer())
            return {"status": "success"}
        return result(action)

    app.add_url_rule("/api/background/register", "background_register", register, methods=["POST"])
    app.add_url_rule("/api/background/messages", "background_messages", messages, methods=["POST"])
    app.add_url_rule("/api/background/revoke", "background_revoke", revoke, methods=["POST"])

    @app.after_request
    def attach_login_grant(response):
        if request.endpoint != "login" or response.status_code != 200 or not response.is_json:
            return response
        payload, credentials = response.get_json(), request.get_json(silent=True)
        if not isinstance(payload, dict) or payload.get("status") != "success" or not isinstance(credentials, dict):
            return response
        try:
            payload["background_messages"] = inbox.register(credentials.get("phone"), credentials.get("password"))
            response.set_data(app.json.dumps(payload))
            response.headers["Cache-Control"] = "no-store"
        except InboxError:
            pass  # Account login remains available even when fully banned.
        except (OSError, sqlite3.Error):
            app.logger.exception("background_login_grant_unavailable")
        return response

    return inbox
