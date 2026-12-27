# 接手导航：Functions 协调运行器，FunctionSession 管每次打开的账号/授权/分页句柄。
# 此处只投影允许的数据；改变方法契约时同步 jimi_functions_protocol 与原生 SDK 桥。
# 密聊、凭据和任意数据库路径永远不属于“聊天记录读取”权限；不能用原始存储对象替代投影。
"""Account-scoped projections for the permissioned, signed function SDK.

Only the trusted native host supplies ``granted``. A web request never gets to
choose it. The Android permission prompt and this second check are both needed.
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import math
import re
import sqlite3
import weakref

from jimi_functions_protocol import FUNCTION_PERMISSIONS, SDK_METHOD_PERMISSIONS

MAX_RESPONSE_BYTES = 192 * 1024
MAX_ROOM_HANDLES = 512
DATA_METHODS = frozenset({"account.get", "personalization.get", "search.history.list", "chat.conversations.list",
                          "chat.messages.list", "ai.history.list", "ai.usage.get"})


class FunctionAccessError(ValueError):
    """Stable SDK error with a user-safe message, never a file path or secret."""
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _text(value, maximum=256):
    return value[:maximum] if isinstance(value, str) else ""


def _identifier(value):
    if isinstance(value, str):
        return value[:160]
    return str(value) if type(value) is int else ""


def _page(params, *, extra=()):
    if not isinstance(params, dict) or set(params) - {"offset", "limit", *extra}:
        raise FunctionAccessError("INVALID_ARGUMENTS", "分页参数无效")
    offset, limit = params.get("offset", 0), params.get("limit", 10)
    if type(offset) is not int or not 0 <= offset <= 1_000_000 or type(limit) is not int or not 1 <= limit <= 50:
        raise FunctionAccessError("INVALID_ARGUMENTS", "每次只能读取 1 到 50 条，偏移必须为非负整数")
    return offset, limit


def _no_args(params):
    if params:
        raise FunctionAccessError("INVALID_ARGUMENTS", "此接口不接受额外参数")


def _paged(rows, offset, limit, project):
    # 输出预算按 UTF-8 字节计算，避免几十条长中文消息超过原生桥响应上限。
    items, size = [], 128
    selected = rows[:limit + 1]
    for raw in selected[:limit]:
        item = project(raw)
        item_size = len(json.dumps(item, ensure_ascii=False, allow_nan=False).encode("utf8"))
        if items and size + item_size > MAX_RESPONSE_BYTES - 1024:
            break
        if item_size > MAX_RESPONSE_BYTES - 1024:
            raise FunctionAccessError("RESPONSE_TOO_LARGE", "单条记录过大，无法通过功能接口读取")
        items.append(item)
        size += item_size
    more = len(selected) > len(items)
    return {"items": items, "next_offset": offset + len(items) if more else None}


class FunctionSession:
    """One launch, one account, one exact package digest; never a global grant."""

    def __init__(self, ui, *, function_id, package_digest, permissions):
        if (not isinstance(function_id, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", function_id)
                or not isinstance(package_digest, str) or not re.fullmatch(r"[a-f0-9]{64}", package_digest)
                or not isinstance(permissions, (list, tuple))
                or len(permissions) > len(FUNCTION_PERMISSIONS)
                or any(not isinstance(p, str) or p not in FUNCTION_PERMISSIONS for p in permissions)
                or len(set(permissions)) != len(permissions)):
            raise FunctionAccessError("INVALID_MANIFEST", "功能权限或包标识无效")
        self.ui = ui
        # 用户退出再用相同的账号登录时，手机号和存储范围可能完全一样。
        # 同时保存这次登录的对象引用以及当时的 UID，供 check 识别旧窗口的异步请求。
        self.scope = ui._cache_scope()
        self.phone = ui.phone
        self.server = ui.api.base_url
        self._login_session = getattr(ui, "session", None)
        self._login_uid = self._login_session.get("uid") if isinstance(self._login_session, dict) else None
        self.function_id = function_id
        self.package_digest = package_digest
        self.permissions = frozenset(permissions)
        self.closed = False
        self._rooms = OrderedDict()

    def close(self):
        self.closed = True
        self._rooms.clear()

    def check(self, method, granted):
        # 只接受原生会话返回的授权快照；在 await 后再调用一次可阻止迟到数据回填新账号。
        ui = self.ui
        if (self.closed or not self.phone or self.scope != ui._cache_scope() or self.phone != ui.phone
                or self.server != ui.api.base_url or self._login_session is not getattr(ui, "session", None)
                or (isinstance(self._login_session, dict) and self._login_session.get("uid") != self._login_uid)):
            self.close()
            raise FunctionAccessError("SESSION_REVOKED", "账号已切换或功能已关闭，请重新打开")
        if (getattr(ui, "_stopped", False) or getattr(ui, "_full_account_ban", False)
                or (callable(getattr(ui, "_policy_pending", None)) and ui._policy_pending())
                or (callable(getattr(ui, "feature_enabled", None)) and not ui.feature_enabled("functions"))):
            raise FunctionAccessError("ACCESS_UNAVAILABLE", "当前无法使用功能接口")
        permission = SDK_METHOD_PERMISSIONS.get(method) if isinstance(method, str) else None
        if permission is None:
            raise FunctionAccessError("METHOD_NOT_SUPPORTED", "当前 JIMI 不支持此功能接口")
        if (not isinstance(granted, (list, tuple, set, frozenset))
                or len(granted) > len(FUNCTION_PERMISSIONS)
                or any(not isinstance(p, str) or p not in self.permissions for p in granted)
                or permission not in self.permissions or permission not in granted):
            raise FunctionAccessError("PERMISSION_DENIED", "请先同意此功能所需的对应权限")
        return permission

    def dispatch(self, method, params=None, *, granted=()):
        self.check(method, granted)
        if method not in DATA_METHODS:
            raise FunctionAccessError("METHOD_NOT_SUPPORTED", "此操作需要通过界面或独立存储接口执行")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise FunctionAccessError("INVALID_ARGUMENTS", "接口参数必须为对象")
        handlers = {"account.get": self._account, "personalization.get": self._recommendations,
                    "search.history.list": self._search_history,
                    "chat.conversations.list": self._conversations, "chat.messages.list": self._messages,
                    "ai.history.list": self._ai_history, "ai.usage.get": self._ai_usage}
        try:
            result = handlers[method](params)
        except (OSError, sqlite3.Error, TypeError, KeyError, json.JSONDecodeError) as exc:
            raise FunctionAccessError("DATA_UNAVAILABLE", "本地记录暂时无法读取") from exc
        self.check(method, granted)
        if len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf8")) > MAX_RESPONSE_BYTES:
            raise FunctionAccessError("RESPONSE_TOO_LARGE", "记录过大，请减少每页数量")
        return result

    def _recommendations(self, params):
        # 权限允许小功能向宿主请求摘要，实际可见字段仍由个性化模块按当前设置裁剪。
        # 扩展返回值先看 function_recommendation_summary，不要直接返回用户画像缓存。
        _no_args(params)
        from jimi_personalization import function_recommendation_summary
        return function_recommendation_summary(self.ui)

    def _account(self, params):
        _no_args(params)
        # 绝不能复制整个 session/settings：它们可能含登录凭据及后台收信授权。
        session = self.ui.session
        return {"account": _text(self.phone, 160), "nickname": _text(session.get("nickname"), 160),
                "uid": _identifier(session.get("uid"))}

    def _history(self, kind):
        # LocalStore.history 自身也按 server+phone 分区；拒绝读已脱离当前登录的旧缓存。
        store = self.ui.store
        source = store.history
        if getattr(store, "_history_scope", self.scope) != self.scope:
            raise FunctionAccessError("SESSION_REVOKED", "记录不属于当前账号")
        return [dict(row) for row in source[:200] if isinstance(row, dict) and row.get("type") == kind]

    def _search_history(self, params):
        offset, limit = _page(params)
        def project(row):
            return {"id": _identifier(row.get("id")), "query": _text(row.get("query"), 4096),
                    "created_at": _text(row.get("created_at"), 64), "type": "search"}
        return _paged(self._history("search")[offset:offset + limit + 1], offset, limit, project)

    def _ai_history(self, params):
        offset, limit = _page(params)
        def project(row):
            messages = row.get("messages")
            return {"id": _identifier(row.get("id")), "query": _text(row.get("query"), 4096),
                    "created_at": _text(row.get("created_at"), 64), "type": "ai",
                    "message_count": len(messages) if isinstance(messages, list) else 0}
        # 这是本机成功 AI 会话记录摘要，不伪造完整供应商调用日志或 token 用量。
        return _paged(self._history("ai")[offset:offset + limit + 1], offset, limit, project)

    def _db(self):
        # 连接由 LocalStore 建立，不接受来自网页的路径；调用方 finally 必须关闭。
        return self.ui.store._cache_db()

    def _room_title(self, kind, target):
        directory = getattr(self.ui, "groups" if kind == "group" else "friends", [])
        for item in directory[:1000] if isinstance(directory, list) else []:
            if isinstance(item, dict) and str(item.get("id" if kind == "group" else "phone") or "") == target:
                return _text(item.get("name") or item.get("nickname") or target, 160)
        return target[:160]

    def _conversations(self, params):
        # 只列当前账号已有的普通聊天缓存。每次返回一页时记下本次运行认可的句柄，
        # _messages 据此找回缓存键。小功能不能指定任意缓存名称或触发服务器补拉。
        # 达到 MAX_ROOM_HANDLES 后，较早的句柄需要重新通过会话列表获取。
        offset, limit = _page(params)
        db = self._db()
        try:
            rows = db.execute("SELECT name FROM cache WHERE scope=? AND "
                              "(name LIKE 'chat:friend:%' OR name LIKE 'chat:group:%') "
                              "ORDER BY name LIMIT ? OFFSET ?", (self.scope, limit + 1, offset)).fetchall()
        finally:
            db.close()
        def project(row):
            key = row[0]
            _, kind, target = key.split(":", 2)
            handle = hashlib.sha256((self.scope + "\n" + key).encode("utf8")).hexdigest()
            self._rooms[handle] = key
            self._rooms.move_to_end(handle)
            while len(self._rooms) > MAX_ROOM_HANDLES:
                self._rooms.popitem(last=False)
            return {"id": handle, "kind": kind, "title": self._room_title(kind, target)}
        return _paged(rows, offset, limit, project)

    def _messages(self, params):
        offset, limit = _page(params, extra=("conversation_id",))
        handle = params.get("conversation_id")
        if not isinstance(handle, str) or handle not in self._rooms:
            raise FunctionAccessError("CONVERSATION_NOT_FOUND", "请先从当前账号的会话列表选择聊天")
        key = self._rooms[handle]
        db = self._db()
        try:
            # SQLite 在数据侧分页，Python 不解析整段聊天历史。SQL 文本是固定的，参数只作为值绑定。
            rows = db.execute("SELECT j.value FROM cache c, json_each(c.payload, '$.messages') j "
                              "WHERE c.scope=? AND c.name=? AND j.type='object' "
                              "ORDER BY CAST(j.key AS INTEGER) LIMIT ? OFFSET ?",
                              (self.scope, key, limit + 1, offset)).fetchall()
        finally:
            db.close()
        def project(row):
            value = json.loads(row[0])
            kind = _text(value.get("type") or "text", 32)
            # 不暴露媒体 URL/本机路径/签名/索引/客户端重试元数据；已撤回消息也不返回旧正文。
            text = _text(value.get("msg"), 8192) if kind in {"text", "system"} else ""
            return {"id": _identifier(value.get("id")), "sender": _text(value.get("sender"), 160),
                    "sender_name": _text(value.get("sender_name"), 160), "type": kind,
                    "text": text, "time": _text(value.get("time"), 64),
                    "truncated": kind in {"text", "system"} and isinstance(value.get("msg"), str)
                                 and len(value["msg"]) > 8192}
        return _paged(rows, offset, limit, project)

    def _ai_usage(self, params):
        _no_args(params)
        value = self.ui._plus_quota_state()
        result = {}
        for key in ("limited", "is_plus", "needs_sync"):
            result[key] = value.get(key) is True
        for key in ("used", "remaining", "total", "reset_at", "expires_at"):
            number = value.get(key)
            result[key] = number if type(number) in (int, float) and math.isfinite(number) and number >= 0 else None
        return result


class FunctionAccess:
    """Own launch revocation; the host still owns user-visible permission prompts."""
    def __init__(self, ui):
        self.ui = ui
        self._sessions = weakref.WeakSet()

    def begin(self, verified):
        self.close_all()
        session = FunctionSession(self.ui, function_id=verified["id"],
                                  package_digest=verified["sha256"], permissions=verified.get("permissions", []))
        self._sessions.add(session)
        return session

    def close_all(self):
        for session in list(self._sessions):
            session.close()
        self._sessions.clear()
