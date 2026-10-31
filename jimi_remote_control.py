"""JIMI Remote Control: on-demand Android administration.

Run with ``python jimi_remote_control.py``. Importing this file never creates
a window, connects to a server, or loads account/chat data. Passwords and session
keys are held only in memory. Only verified public server certificates are saved.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import base64
import hashlib
import json
from pathlib import Path
import re
import ssl
import time
import uuid
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


PAGE_SIZE = 10
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
API_PREFIX = "/api/admin/v1/"


class RemoteError(Exception):
    """An error that is safe to display without a credential-bearing URL."""

    def __init__(self, message, *, status_code=None, code=None):
        super().__init__(message)
        self.status_code, self.code = status_code, code


def normalize_server_url(value: str) -> str:
    value = value.strip().rstrip("/")
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise RemoteError("请输入完整的服务器地址，例如 http://域名:端口，也支持 https:// 地址；地址中不要填写账号、密钥或查询参数。")
    try:
        parsed.port
    except ValueError as exc:
        raise RemoteError("服务器端口填写有误。") from exc
    return value


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward a management key to an unexpected host or HTTP page.
        return None


@dataclass
class AdminClient:
    server_url: str
    token: str = field(repr=False)
    timeout: float = 15.0
    transport: Any = field(default=None, repr=False)

    def __post_init__(self):
        self.server_url = normalize_server_url(self.server_url)
        self.token = self.token.strip()
        if not self.token or "\r" in self.token or "\n" in self.token:
            raise RemoteError("请填写服务端“远程管理”页面提供的管理密钥。")

    def get(self, path: str, **params: Any) -> dict:
        return self._request("GET", path, params=params)

    def post(self, path: str, values: dict) -> dict:
        return self._request("POST", path, values=values)

    def upload_file(self, filename: str, *, progress=None, cancelled=None) -> str:
        path = Path(filename)
        size = path.stat().st_size
        if not 0 < size <= 1024 * 1024 * 1024:
            raise RemoteError("更新文件不能为空，且不能超过 1 GB。")
        upload = self.post("uploads/begin", {"filename": path.name, "size": size})["upload"]
        identifier = str(upload["id"])
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier):
            raise RemoteError("上传编号无效。")
        chunk_size = min(4 * 1024 * 1024, int(upload.get("chunk_size") or 4 * 1024 * 1024))
        if chunk_size < 1:
            raise RemoteError("服务器的分块大小无效。")
        offset = 0
        try:
            with path.open("rb") as stream:
                while offset < size:
                    if cancelled and cancelled():
                        raise RemoteError("上传已取消。")
                    block = stream.read(min(chunk_size, size - offset))
                    if not block:
                        raise RemoteError("更新文件已被移动或修改，请重新选择。")
                    reply = self._request("PUT", "uploads/" + identifier + "/chunks",
                                          params={"offset": offset}, binary=block)
                    next_offset = (reply.get("upload") or {}).get("offset")
                    if next_offset != offset + len(block):
                        raise RemoteError("服务器返回的上传进度无效。")
                    offset = next_offset
                    if progress:
                        progress(offset, size)
            return identifier
        except Exception:
            try:
                self.post("uploads/" + identifier + "/cancel", {})
            except Exception:
                pass
            raise

    @classmethod
    def pairing(cls, server_url: str, path: str, values: dict) -> dict:
        if path not in {"pairing/request", "pairing/status"}:
            raise RemoteError("配对接口无效。")
        client = object.__new__(cls)
        client.server_url = normalize_server_url(server_url)
        client.token, client.timeout = "", 15.0
        return client._request("POST", path, values=values, public=True)

    def _request(self, method: str, path: str, *, params=None, values=None,
                 public=False, binary=None) -> dict:
        if path.startswith("/") or "://" in path or ".." in path:
            raise RemoteError("管理接口路径无效。")
        if public and path not in {"pairing/request", "pairing/status"}:
            raise RemoteError("配对接口无效。")
        if self.transport is not None:
            from jimi_remote_transport import TransportError
            try:
                return self.transport.request(method, path, params=params,
                                              values=values, binary=binary)
            except TransportError as exc:
                raise RemoteError(str(exc), status_code=getattr(exc, "status_code", None),
                                  code=getattr(exc, "code", None)) from exc
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None})
        url = self.server_url + API_PREFIX + path + ("?" + query if query else "")
        headers = {"Accept": "application/json", "User-Agent": "JIMI-Remote-Control/1.0"}
        if not public:
            headers["Authorization"] = "Bearer " + self.token
        data = binary
        if values is not None:
            data = json.dumps(values, ensure_ascii=False, allow_nan=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif binary is not None:
            headers["Content-Type"] = "application/octet-stream"
        if data is not None and len(data) > MAX_RESPONSE_BYTES:
            raise RemoteError("提交的数据过大，请分批上传。")
        request = Request(url, data=data, headers=headers, method=method)
        # An unrelated desktop proxy must not receive administrator credentials.
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(request, timeout=self.timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise RemoteError("服务器返回的数据过大，已停止读取。")
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except (UnicodeError, ValueError) as exc:
                    raise RemoteError("该地址没有返回管理接口数据，请确认服务端已更新并开启远程管理。") from exc
        except HTTPError as exc:
            detail = {}
            try:
                detail = json.loads(exc.read(16384).decode("utf-8"))
            except (ValueError, UnicodeError, OSError):
                pass
            exc.close()
            messages = {401: "管理密钥不正确或已被轮换，请重新连接。",
                        403: "服务器拒绝此管理连接，请检查远程管理设置。",
                        404: "远程管理未开启，或服务器尚未更新到支持此功能的版本。",
                        429: "请求过于频繁，请稍后重试。"}
            if 300 <= exc.code < 400:
                raise RemoteError("服务器要求跳转地址。请直接填写最终的服务器地址，再重新连接。") from exc
            message = messages.get(exc.code, f"服务器暂时无法处理请求（HTTP {exc.code}）。")
            if public and exc.code in {401, 403, 404}:
                message = "配对未完成。请检查服务端已开启远程管理，并重新生成配对码。"
            if exc.code in {400, 409, 413, 422} and isinstance(detail, dict):
                message = str(detail.get("msg") or message)[:250]
            if exc.code == 409:
                message += " 请刷新管理表单，确认当前内容后再提交。"
            raise RemoteError(message, status_code=exc.code,
                              code=detail.get("code") if isinstance(detail, dict) else None) from exc
        except (URLError, TimeoutError, OSError) as exc:
            if method != "GET" and not public:
                raise RemoteError("连接中断，操作结果暂时无法确认。请先刷新查看结果，不要连续重复提交。") from exc
            raise RemoteError("无法连接服务器或请求超时。请检查地址、端口、防火墙和网络后重试。") from exc
        if not isinstance(payload, dict):
            raise RemoteError("管理接口的数据格式不正确。")
        if payload.get("status") != "success":
            raise RemoteError(str(payload.get("msg") or "服务器未能完成读取。")[:250])
        return payload


@dataclass
class RequestContext:
    """Reject late results after disconnect, view change, or item selection."""
    session: int = 0
    view: int = 0
    selection: int = 0

    def capture(self) -> tuple[int, int, int]:
        return self.session, self.view, self.selection

    def accepts(self, stamp: tuple[int | None, int | None, int | None]) -> bool:
        return all(expected is None or expected == actual
                   for expected, actual in zip(stamp, self.capture()))

    def change_session(self):
        self.session += 1
        self.view += 1
        self.selection += 1

    def change_view(self):
        self.view += 1
        self.selection += 1

    def change_selection(self):
        self.selection += 1


@dataclass
class PageBuffer:
    """A page is added only after an explicit user action and success reply."""
    items: list = field(default_factory=list)
    cursor: Any = 0
    has_more: bool = True

    def apply(self, payload: dict, *, key: str = "items",
              cursor_key: str = "next_cursor", prepend: bool = False):
        records = payload.get(key, [])
        if not isinstance(records, list) or len(records) > PAGE_SIZE:
            raise RemoteError("服务器未按每次 10 条返回数据，已停止加载。")
        cursor = payload.get(cursor_key)
        more = bool(payload.get("has_more"))
        if more and (cursor is None or cursor == self.cursor):
            raise RemoteError("服务器的分页游标没有前进，请刷新后重试。")
        self.items = records + self.items if prepend else self.items + records
        self.cursor, self.has_more = cursor, more


LABELS = {
    "id": "编号", "nickname": "昵称", "uid": "UID", "online": "在线",
    "last_active": "最后活跃", "ban": "封禁状态", "plus": "Plus 状态",
    "friend_count": "好友数", "group_count": "加入群数", "name": "名称",
    "title": "标题", "content": "内容", "enabled": "已启用", "active": "有效",
    "reason": "原因", "until": "截止时间", "expires_at": "到期时间",
    "starts_at": "开始时间", "ends_at": "结束时间", "banned": "已封禁",
    "mode": "模式", "owner": "群主", "member_count": "成员数",
    "number": "群号", "group_number": "群号", "ai_enabled": "群助手已启用",
    "ai_name": "群助手名称", "ai_mode": "群助手模式", "version": "版本",
    "published_at": "发布时间", "updated_at": "更新时间", "created_at": "创建时间",
    "provider": "服务商", "model": "模型", "plus_only": "Plus 专享",
    "free_question_limit": "普通额度", "plus_question_limit": "Plus 额度",
    "reset_seconds": "重置周期（秒）", "price": "价格", "used": "已使用",
    "remaining": "剩余", "type": "类型", "channel": "渠道", "kind": "类别",
    "published": "已发布", "configured": "已配置", "message_count": "消息数",
    "http_state": "HTTP 服务", "uptime_seconds": "运行时长（秒）",
    "registered_users": "注册用户", "online_users": "在线用户", "groups": "群聊数",
    "rooms": "会话数", "messages": "消息总数", "rss_bytes": "进程内存",
    "private_bytes": "专用内存", "threads": "线程数", "phone": "账号",
    "status": "状态", "code": "编号", "msg": "信息", "scope": "范围",
    "full": "完全封禁", "chat": "聊天", "agreement": "用户协议", "privacy": "隐私政策",
    "actor": "管理员", "action": "操作", "target": "对象", "success": "成功",
    "at": "时间", "request_id": "操作编号", "event": "记录", "username": "管理账号",
}


def readable(value: Any, indent: int = 0) -> str:
    if isinstance(value, bool):
        return "是" if value else "否"
    if value is None or value == "":
        return "未设置"
    if isinstance(value, dict):
        return "\n".join(" " * indent + LABELS.get(str(k), str(k)) + "："
                         + ("\n" + readable(v, indent + 2) if isinstance(v, (dict, list)) else readable(v))
                         for k, v in value.items()) or "无记录"
    if isinstance(value, list):
        return "\n\n".join(readable(v, indent) for v in value) or "无记录"
    return str(value)


def format_messages(messages: list[dict]) -> str:
    blocks = []
    for message in messages:
        sender = message.get("sender_name") or message.get("sender") or "未知发送者"
        stamp = message.get("time") or message.get("created_at") or ""
        if isinstance(stamp, (int, float)) and stamp > 1_000_000_000:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stamp / 1000 if stamp > 1e11 else stamp))
        body = str(message.get("msg") or "")
        kind = message.get("type")
        if kind in {"image", "photo"}:
            body = "[图片，未自动下载]\n" + str(message.get("media_url") or "")
        elif kind == "recalled":
            body = "[该消息已撤回]"
        elif message.get("share_data"):
            body = readable(message["share_data"])
        identifier = str(message.get("id") or "")
        suffix = f"\n消息编号：{identifier}" if identifier else ""
        blocks.append(f"{sender}    {stamp}\n{body}{suffix}")
    return "\n\n".join(blocks) or "暂无聊天记录。"


class RemoteControlApp:
    """Independent Android UI; every read is initiated by a user action."""
    NAV = ("overview", "users", "rooms", "more")
    TITLES = {"overview": "服务器总览", "users": "用户", "rooms": "聊天记录",
              "more": "更多", "groups": "群聊", "announcements": "公告",
              "policies": "用户协议与隐私政策", "updates": "更新状态",
              "ai": "AI 服务", "plus": "Plus", "moderation": "封禁与违规",
              "videos": "视频与信息库", "audit": "管理记录"}
    MORE = ("groups", "announcements", "policies", "updates", "ai", "plus",
            "moderation", "videos", "audit")

    def __init__(self, page, ft=None):
        if ft is None:
            import flet as ft
        import asyncio
        self.ft, self.page = ft, page
        self.context = RequestContext()
        self.client = None
        self.connected = False
        self.closed = False
        self.current_view = "overview"
        self.level = "directory"
        self.selected = None
        self.directory, self.detail_page = PageBuffer(), PageBuffer()
        self.detail_data = {}
        self.overview = {}
        self.list_busy = self.detail_busy = False
        self.pending = 0
        self._workers = asyncio.Semaphore(2)
        self.login_busy = False
        self._login_submitting = False
        self.principal = None
        self._trusted_pins = {}
        self._preferences = ft.SharedPreferences()
        self.forms, self.form_inputs, self.form_files = [], {}, {}
        self.form = None
        self.manage_revision = None
        self.manage_target = ""
        self.manage_origin = None
        self.write_busy = False
        self.upload_progress = None
        self.job = None
        self._submission_id, self._submission_fingerprint = None, None
        self._submission_uploads = {}
        self.message = "管理账号只能由管理员在服务端创建。"
        self.error = False
        self.query = ""
        self.url_input = ft.TextField(label="服务器地址", hint_text="http://服务器地址:端口",
                                      value="http://192.0.2.10:5000",
                                      keyboard_type=ft.KeyboardType.URL,
                                      autocorrect=False)
        self.username_input = ft.TextField(label="管理账号", max_length=64,
                                          autocorrect=False, enable_suggestions=False)
        self.password_input = ft.TextField(label="管理密码", password=True,
                                          can_reveal_password=True,
                                          hint_text="仅用于本次登录，不保存密码",
                                          autocorrect=False, enable_suggestions=False,
                                          on_submit=self.connect)
        self.query_input = ft.TextField(label="搜索目录", on_submit=self.search_directory,
                                        suffix=ft.IconButton(ft.Icons.SEARCH, on_click=self.search_directory))
        self.page.title = "JIMI Remote Control"
        self.page.padding = 0
        self.page.bgcolor = "#F3F6FB"
        self.page.theme_mode = ft.ThemeMode.LIGHT
        self.page.theme = ft.Theme(color_scheme_seed="#3C6FA8")
        self.page.on_disconnect = self.on_disconnect
        self.page.on_connect = self.on_reconnect
        if getattr(self.page, "views", None):
            self.page.views[0].can_pop = False
            self.page.views[0].on_confirm_pop = self.system_back
        self._render()

    def _status(self, message, *, error=False):
        self.message, self.error = message, error

    def _text(self, value, *, size=15, bold=False):
        ft = self.ft
        return ft.SelectionArea(content=ft.Text(str(value), size=size,
                weight=ft.FontWeight.BOLD if bold else ft.FontWeight.NORMAL,
                selectable=False, color="#172638"))

    def _card(self, controls):
        ft = self.ft
        return ft.Container(content=ft.Column(controls, spacing=10), padding=16,
                            bgcolor="#FFFFFF", border_radius=18)

    def _render(self):
        if self.closed:
            return
        ft = self.ft
        title = self.TITLES[self.current_view] if self.connected else "JIMI Remote Control"
        back = self.connected and (self.level != "directory" or self.current_view in self.MORE)
        self.page.appbar = ft.AppBar(
            leading=ft.IconButton(ft.Icons.ARROW_BACK, tooltip="返回", on_click=self.back) if back else None,
            title=ft.Text(title, size=20, weight=ft.FontWeight.BOLD),
            automatically_imply_leading=False, bgcolor="#F3F6FB",
            actions=[ft.IconButton(ft.Icons.REFRESH, tooltip="刷新当前页", on_click=self.refresh),
                     ft.IconButton(ft.Icons.SETTINGS, tooltip="管理操作", on_click=self.open_manage,
                                   disabled=not self._can_manage() or self.write_busy),
                     ft.IconButton(ft.Icons.LOGOUT, tooltip="断开连接", on_click=self.disconnect)]
                    if self.connected else [])
        self.page.navigation_bar = ft.NavigationBar(
            selected_index=self.NAV.index(self.current_view) if self.current_view in self.NAV else 3,
            on_change=self.navigate,
            destinations=[ft.NavigationBarDestination(ft.Icons.DASHBOARD_OUTLINED, label="状态"),
                          ft.NavigationBarDestination(ft.Icons.PERSON_OUTLINE, label="用户"),
                          ft.NavigationBarDestination(ft.Icons.CHAT_BUBBLE_OUTLINE, label="聊天"),
                          ft.NavigationBarDestination(ft.Icons.MORE_HORIZ, label="更多")]
        ) if self.connected else None
        status = ft.Container(padding=ft.Padding(16, 4, 16, 8),
            content=ft.Row([ft.ProgressRing(width=16, height=16, stroke_width=2,
                                          visible=self.pending > 0 or getattr(self, "login_busy", False)
                                                  or getattr(self, "write_busy", False)),
                ft.Text(self.message, size=12, color="#B84040" if self.error else "#657285",
                        expand=True)], vertical_alignment=ft.CrossAxisAlignment.START))
        controls = self._screen()
        self.page.controls[:] = [ft.SafeArea(
            avoid_intrusions_top=False, maintain_bottom_view_padding=True, expand=True,
            content=ft.Column([status, ft.ListView(controls=controls, expand=True,
                                        padding=ft.Padding(16, 6, 16, 20), spacing=12)],
                               expand=True, spacing=0))]
        self.page.update()

    def _screen(self):
        ft = self.ft
        if not self.connected:
            for control in (self.url_input, self.username_input, self.password_input):
                control.disabled = self.login_busy
            return [self._card([self._text("JIMI 远程管理", size=25, bold=True),
                    self._text("管理用户、群聊、公告、AI 服务和更新。聊天记录每次加载 10 条。"),
                    self.url_input,
                    self.username_input, self.password_input,
                    ft.FilledButton("正在登录…" if self.login_busy else "登录",
                                    icon=ft.Icons.LINK,
                                    disabled=self.pending > 0 or self.login_busy, on_click=self.connect),
                    ft.TextButton("取消连接", on_click=self.cancel_login, visible=self.login_busy),
                    ft.Text("预填地址是待确认的 VPS 入口，可修改。支持原有 HTTP 地址；管理登录和操作通过独立加密通道传输。首次连接请核对服务端指纹。",
                            size=12, color="#657285")])]
        if self.level == "manage":
            return [self._card([self._text("管理操作", size=21, bold=True),
                    self._text(self._target_description())])] + [
                    self._card([self._text(form.get("title") or form["id"], bold=True),
                    ft.FilledButton("打开", on_click=self._form_handler(form))]) for form in self.forms]
        if self.level == "form":
            return self._form_screen()
        if self.level == "policy":
            return [self._card([self._text(readable(self.detail_data))])]
        if self.level == "detail":
            return self._detail_controls()
        if self.current_view == "overview":
            data = dict(self.overview)
            for key in ("rss_bytes", "private_bytes", "chat_db_bytes"):
                if isinstance(data.get(key), (int, float)):
                    data[key] = f"{data[key] / 1024 / 1024:.1f} MB"
            return [self._card([self._text(readable(data) if data else "正在读取服务状态…")]),
                    ft.Text("用户详情与聊天内容仅在你点开对应条目后读取。",
                            size=13, color="#657285")]
        if self.current_view == "more":
            return [self._card([ft.ListTile(title=ft.Text(self.TITLES[key]),
                            trailing=ft.Icon(ft.Icons.CHEVRON_RIGHT),
                            on_click=self._category_handler(key))]) for key in self.MORE]
        controls = []
        if self.current_view in {"users", "rooms", "groups"}:
            controls.append(self.query_input)
        for item in self.directory.items:
            if self.current_view == "users":
                title = item.get("nickname") or item.get("id") or "未命名用户"
                sub = f"UID {item.get('uid') or '—'} · {'在线' if item.get('online') else '离线'}"
            elif self.current_view in {"rooms", "groups"}:
                title = item.get("title") or item.get("name") or item.get("id") or "未命名"
                sub = f"{item.get('message_count', 0)} 条消息" if self.current_view == "rooms" else str(item.get("id") or "")
            else:
                title, sub = item.get("title") or item.get("name") or "", ""
            if self.current_view in {"users", "rooms", "groups", "policies"}:
                controls.append(self._card([ft.ListTile(
                    title=ft.Text(str(title), weight=ft.FontWeight.W_600),
                    subtitle=ft.Text(sub) if sub else None,
                    trailing=ft.Icon(ft.Icons.CHEVRON_RIGHT),
                    on_click=self._item_handler(item))]))
            else:
                body = [self._text(readable(item))]
                if self.current_view in {"ai", "videos", "moderation"}:
                    body.append(ft.TextButton("管理此项", on_click=self._manage_handler(
                        item.get("editor_target") or item.get("id") or "")))
                controls.append(self._card(body))
        if not self.directory.items and not self.list_busy:
            controls.append(ft.Text("暂无匹配的信息。", color="#657285"))
        controls.append(ft.OutlinedButton(
            "正在读取…" if self.list_busy else "加载更多（10 条）" if self.directory.has_more else "已加载全部",
            icon=ft.Icons.EXPAND_MORE, disabled=self.list_busy or not self.directory.has_more,
            on_click=self.load_directory))
        return controls

    def _detail_controls(self):
        ft = self.ft
        key = self.current_view
        title = (self.selected or {}).get("nickname") or (self.selected or {}).get("title") or (self.selected or {}).get("name") or ""
        controls = [self._text(title, size=21, bold=True)]
        if key == "users":
            controls.append(self._card([self._text(readable(self.detail_data) if self.detail_data else "正在读取选中用户…")]))
        elif key == "rooms":
            controls.append(ft.OutlinedButton(
                "正在读取…" if self.detail_busy else "加载更早 10 条" if self.detail_page.has_more else "已到最早消息",
                icon=ft.Icons.EXPAND_LESS, disabled=self.detail_busy or not self.detail_page.has_more,
                on_click=self.load_detail))
            if not self.detail_page.items:
                controls.append(ft.Text("正在读取聊天记录…" if self.detail_busy else "暂无聊天记录。"))
            controls.extend(self._card([self._text(format_messages([message]))])
                            for message in self.detail_page.items)
        else:
            controls.append(self._card([self._text(readable(self.detail_data) if self.detail_data else "正在读取群聊…")]))
            controls.append(self._text("群成员（仅已加载部分）", bold=True))
            controls.extend(self._card([self._text(readable(member))])
                            for member in self.detail_page.items)
            controls.append(ft.OutlinedButton(
                "正在读取…" if self.detail_busy else "加载更多成员（10 人）" if self.detail_page.has_more else "已加载全部成员",
                disabled=self.detail_busy or not self.detail_page.has_more, on_click=self.load_detail))
        return controls

    def _category_handler(self, key):
        async def handler(event):
            await self.show_category(key)
        return handler

    def _item_handler(self, item):
        async def handler(event):
            await self.select_item(item)
        return handler

    def _can_manage(self):
        if not self.connected or self.current_view in {"overview", "more", "audit"}:
            return False
        return self.current_view not in {"users", "rooms", "groups"} or self.level != "directory"

    def _target_description(self):
        target = self.manage_target
        item = (self.manage_origin or {}).get("selected") or {}
        title = item.get("nickname") or item.get("title") or item.get("name") or target
        return f"操作对象：{title}（{target}）" if target else self.TITLES[self.current_view]

    def _manage_handler(self, target):
        async def handler(event):
            await self.open_manage(target_id=str(target))
        return handler

    def _form_handler(self, form):
        async def handler(event):
            self.choose_form(form)
        return handler

    async def open_manage(self, event=None, *, target_id=None):
        if not self.connected or getattr(self, "write_busy", False) or not self._can_manage():
            return
        if self.level not in {"manage", "form"}:
            self.manage_origin = {"level": self.level, "selected": self.selected,
                                  "detail_data": self.detail_data, "detail_page": self.detail_page}
            self.manage_target = str(target_id if target_id is not None else
                                     (self.selected or {}).get("id") or "")
        elif target_id is not None:
            self.manage_target = str(target_id)
        self.context.change_selection()
        self.level, self.forms, self.form = "manage", [], None
        self.form_inputs, self.form_files = {}, {}
        self._status("正在读取可用管理操作…")
        client, section, target = self.client, self.current_view, self.manage_target
        def ready(payload):
            forms = payload.get("forms")
            if not isinstance(forms, list) or len(forms) > 50:
                raise RemoteError("服务端的管理表单格式不正确。")
            self.forms, self.manage_revision = forms, payload.get("revision")
            self._status("选择需要执行的管理操作。" if forms else "当前没有可用操作。")
        await self._request(lambda: client.get("manage/" + section, target_id=target), ready)

    def choose_form(self, form):
        if self.write_busy:
            return
        ft = self.ft
        self.form, self.form_inputs, self.form_files = form, {}, {}
        self._submission_id, self._submission_fingerprint = None, None
        self._submission_uploads = {}
        for field in form.get("fields", []):
            name, kind, value = field["name"], field.get("type", "text"), field.get("value")
            label = str(field.get("label") or name)
            if kind == "boolean":
                control = ft.Switch(label=label, value=value is True)
            elif kind == "choice":
                options = field.get("options") or []
                control = ft.Dropdown(label=label,
                    value=str(value) if value is not None else None,
                    options=[ft.DropdownOption(key=str(item["value"]),
                              text=str(item.get("label") or item["value"])) for item in options])
            elif kind == "file":
                control = ft.Text("尚未选择文件", size=13, color="#657285")
            else:
                if kind == "json" and value is not None and not isinstance(value, str):
                    value = json.dumps(value, ensure_ascii=False, indent=2)
                control = ft.TextField(label=label, value="" if kind == "password" else
                                      str(value) if value is not None else "",
                    password=kind == "password", can_reveal_password=kind == "password",
                    multiline=kind in {"textarea", "json"},
                    min_lines=4 if kind in {"textarea", "json"} else None,
                    max_lines=None if kind in {"textarea", "json"} else 1,
                    keyboard_type=ft.KeyboardType.NUMBER if kind == "integer" else ft.KeyboardType.TEXT,
                    autocorrect=False, hint_text=str(field.get("placeholder") or ""))
            self.form_inputs[name] = control
        self.level = "form"
        self._status("填写内容后提交。")
        self._render()

    def _form_screen(self):
        ft = self.ft
        form = self.form or {}
        fields = [self._text(form.get("title") or "管理操作", size=21, bold=True),
                  self._text(self._target_description())]
        for field in form.get("fields", []):
            name = field["name"]
            if field.get("type") == "file":
                async def pick(event, selected=field):
                    await self.pick_form_file(selected)
                fields.extend([self._text(field.get("label") or name), self.form_inputs[name],
                               ft.OutlinedButton("选择文件", on_click=pick, disabled=self.write_busy)])
            else:
                control = self.form_inputs[name]
                control.disabled = self.write_busy
                fields.append(control)
        if self.upload_progress is not None:
            sent, total = self.upload_progress
            fields.extend([ft.ProgressBar(value=sent / total if total else None),
                           ft.Text(f"{sent / 1048576:.1f} MB / {total / 1048576:.1f} MB")])
        if self.job:
            fields.append(self._text("服务端正在分析并发布，请等待结果…"))
        fields.append(ft.FilledButton("正在执行…" if self.write_busy else "确认提交",
                                      disabled=self.write_busy, on_click=self.submit_form))
        return [self._card(fields)]

    async def pick_form_file(self, field):
        import asyncio
        if self.write_busy:
            return
        stamp, form = self.context.capture(), self.form
        try:
            result = await self.ft.FilePicker().pick_files(allow_multiple=False, with_data=False)
            if not result or not self.context.accepts(stamp) or self.form is not form:
                return
            selected = result[0]
            maximum = int(field.get("max_bytes") or 2 * 1024 * 1024)
            if selected.size <= 0 or selected.size > maximum:
                raise RemoteError(f"文件不能为空，且不能超过 {maximum / 1048576:g} MB。")
            if field.get("upload"):
                if not selected.path:
                    raise RemoteError("无法读取所选更新文件，请重新选择手机本地的安装包。")
                value = {"local_path": selected.path, "name": selected.name, "size": selected.size}
            else:
                def read_small():
                    if selected.path:
                        with Path(selected.path).open("rb") as stream:
                            raw = stream.read(maximum + 1)
                    else:
                        raw = selected.bytes
                    if not isinstance(raw, bytes) or not 0 < len(raw) <= maximum:
                        raise RemoteError("无法读取图片，或图片超过大小限制。")
                    return {"name": selected.name, "base64": base64.b64encode(raw).decode("ascii")}
                value = await asyncio.to_thread(read_small)
            if self.context.accepts(stamp) and self.form is form:
                self.form_files[field["name"]] = value
                self.form_inputs[field["name"]].value = f"{selected.name} · {selected.size / 1048576:.1f} MB"
                self._render()
        except Exception as exc:
            self._status(str(exc) if isinstance(exc, RemoteError) else "文件读取失败，请重新选择。", error=True)
            self._render()

    def collect_form_values(self):
        values = {}
        for field in (self.form or {}).get("fields", []):
            name, kind = field["name"], field.get("type", "text")
            if kind == "file":
                value = self.form_files.get(name)
            else:
                value = self.form_inputs[name].value
            if field.get("required") and (value is None or isinstance(value, str) and not value.strip()):
                raise RemoteError(f"请填写{field.get('label') or name}。")
            if kind == "integer":
                if value is None or value == "":
                    value = None
                elif not re.fullmatch(r"-?[0-9]+", str(value).strip()):
                    raise RemoteError(f"{field.get('label') or name}请填写整数。")
                else:
                    value = int(str(value).strip())
            elif kind == "json" and value not in (None, ""):
                try:
                    value = json.loads(value)
                except (TypeError, ValueError) as exc:
                    raise RemoteError(f"{field.get('label') or name}不是有效的 JSON。") from exc
            if value is not None:
                values[name] = value
        return values

    async def submit_form(self, event=None):
        if self.write_busy or self.form is None:
            return
        try:
            values = self.collect_form_values()
        except RemoteError as exc:
            self._status(str(exc), error=True)
            self._render()
            return
        if self.form.get("destructive"):
            ft, stamp = self.ft, self.context.capture()
            async def confirm(event):
                self.page.pop_dialog()
                if self.context.accepts(stamp):
                    await self.execute_form(values, confirmed=True)
            async def cancel(event):
                self.page.pop_dialog()
            self.page.show_dialog(ft.AlertDialog(modal=True,
                title=ft.Text("确认执行" + str(self.form.get("title") or "此操作") + "？"),
                content=ft.Text(self._target_description() + "\n请确认操作对象，执行后可能无法恢复。"),
                actions=[ft.TextButton("取消", on_click=cancel), ft.FilledButton("确认执行", on_click=confirm)]))
        else:
            await self.execute_form(values, confirmed=False)

    async def execute_form(self, values, *, confirmed):
        import asyncio
        if self.write_busy or self.form is None or self.client is None:
            return
        stamp, client, form = self.context.capture(), self.client, self.form
        section, target, revision = self.current_view, self.manage_target, self.manage_revision
        fingerprint = hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if self._submission_fingerprint != fingerprint:
            self._submission_id, self._submission_fingerprint = uuid.uuid4().hex, fingerprint
            self._submission_uploads = {}
        request_id = self._submission_id
        self.write_busy, self.upload_progress, self.job = True, None, None
        self._status("正在提交管理操作…")
        loop, outcome = asyncio.get_running_loop(), {}
        def progress(sent, total):
            loop.call_soon_threadsafe(self._set_upload_progress, sent, total, stamp)
        def perform():
            wire_values = dict(values)
            for definition in form.get("fields", []):
                name = definition["name"]
                file = wire_values.get(name)
                if definition.get("upload") and isinstance(file, dict):
                    identifier = self._submission_uploads.get(name)
                    if not identifier:
                        identifier = client.upload_file(file["local_path"], progress=progress,
                            cancelled=lambda: self.closed or not self.context.accepts(stamp))
                        loop.call_soon_threadsafe(self._remember_upload, name, identifier, stamp)
                    wire_values[name] = identifier
            if self.closed or not self.context.accepts(stamp):
                raise RemoteError("操作已取消。")
            return client.post("actions/" + str(form["id"]),
                {"request_id": request_id, "confirmed": confirmed, "target_id": target,
                 "revision": revision, "values": wire_values})
        try:
            ok = await self._request(perform, lambda reply: outcome.update(reply))
            if not ok:
                return
            if outcome.get("job"):
                self.job = outcome["job"]
                deadline = time.monotonic() + 30 * 60
                while self.context.accepts(stamp) and not self.closed:
                    if time.monotonic() >= deadline:
                        raise RemoteError("发布仍在服务端处理。请刷新更新状态确认结果。")
                    await asyncio.sleep(1)
                    reply = {}
                    success = await self._request(lambda: client.get("manage/jobs/" + str(self.job["id"])),
                                                  lambda payload: reply.update(payload))
                    if not success:
                        return
                    state = (reply.get("job") or {}).get("state")
                    if state == "error":
                        raise RemoteError(str(reply["job"].get("msg") or "发布失败，请检查服务端。"))
                    if state == "done":
                        outcome["msg"] = str(reply["job"].get("msg") or "发布完成。")
                        break
                else:
                    return
            message = str(outcome.get("msg") or "操作已完成。")
            if self.context.accepts(stamp):
                self.form_inputs, self.form_files, self.form = {}, {}, None
                self.write_busy, self.job, self.upload_progress = False, None, None
                self.level = "directory"
                self.manage_origin = None
                self.directory = PageBuffer()
                self.selected, self.detail_data = None, {}
                self.context.change_selection()
                if section != "overview":
                    await self.load_directory()
                else:
                    await self.show_category(section)
                self._status(message)
                self._render()
        except Exception as exc:
            if self.context.accepts(stamp):
                self._status(str(exc) if isinstance(exc, RemoteError) else
                             "操作结果暂时无法确认，请刷新查看结果。", error=True)
        finally:
            if self.context.accepts(stamp):
                self.write_busy, self.job = False, None
                self._render()

    def _set_upload_progress(self, sent, total, stamp):
        if not self.closed and self.context.accepts(stamp):
            self.upload_progress = sent, total
            self._status("正在上传更新文件…")
            self._render()

    def _remember_upload(self, name, identifier, stamp):
        if not self.closed and self.context.accepts(stamp):
            self._submission_uploads[name] = identifier

    async def _request(self, action, success, *, scope=None, done=None):
        import asyncio
        if self.pending >= 3:
            self._status("正在完成前面的读取，请稍后再试。", error=True)
            if done:
                done()
            self._render()
            return False
        stamp = self.context.capture() if scope is None else scope
        self.pending += 1
        self._render()
        result, error = None, None
        try:
            async with self._workers:
                if self.context.accepts(stamp) and not self.closed:
                    result = await asyncio.to_thread(action)
        except Exception as exc:
            error = exc
        finally:
            self.pending -= 1
        if not self.context.accepts(stamp) or self.closed:
            if not self.closed:
                self._render()
            return False
        if done:
            done()
        try:
            if error:
                raise error
            success(result)
        except Exception as exc:
            self._status(str(exc) if isinstance(exc, RemoteError) else "读取未完成，请重试。", error=True)
            self._render()
            return False
        self._render()
        return True

    @staticmethod
    def _pin_key(server):
        return "jimi.remote.public_pin." + hashlib.sha256(server.encode("utf-8")).hexdigest()

    async def _read_pin(self, server):
        if server in self._trusted_pins:
            return self._trusted_pins[server]
        try:
            value = await self._preferences.get(self._pin_key(server))
            if isinstance(value, str) and 0 < len(value) < 20000:
                return value
        except Exception:
            # Failure to read a pin never falls back to silently trusting a server.
            pass
        return None

    async def _save_pin(self, server, certificate):
        self._trusted_pins[server] = certificate
        try:
            await self._preferences.set(self._pin_key(server), certificate)
        except Exception:
            # The verified public pin is still usable for this process only.
            pass

    async def connect(self, event=None):
        if self.pending or self.login_busy:
            return
        try:
            server = normalize_server_url(self.url_input.value or "")
            username = (self.username_input.value or "").strip()
            if not username or not self.password_input.value:
                raise RemoteError("请填写管理账号和管理密码。")
        except RemoteError as exc:
            self._status(str(exc), error=True)
            self._render()
            return
        self.context.change_session()
        stamp = self.context.capture()
        self.login_busy = True
        self._status("正在核对服务器身份…")
        self._render()
        try:
            from jimi_remote_transport import SecureAdminTransport, TransportError
            import asyncio
            identity = await asyncio.to_thread(SecureAdminTransport.fetch_identity, server)
            if not self.context.accepts(stamp) or self.closed:
                return
            certificate = identity.get("certificate")
            if not isinstance(certificate, str) or len(certificate) > 20000:
                raise RemoteError("服务器身份信息无效。")
            try:
                fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(certificate)).hexdigest().upper()
            except (ValueError, TypeError) as exc:
                raise RemoteError("服务器证书无效。") from exc
            pinned = await self._read_pin(server)
            if not self.context.accepts(stamp) or self.closed:
                return
            if pinned == certificate:
                await self._account_login(server, username, certificate, stamp)
                return
            self._show_server_trust(server, username, certificate, fingerprint, stamp,
                                    changed=pinned is not None)
        except Exception as exc:
            if self.context.accepts(stamp) and not self.closed:
                from jimi_remote_transport import TransportError
                self.login_busy = False
                self.password_input.value = ""
                self._status(str(exc) if isinstance(exc, (RemoteError, TransportError)) else
                             "无法验证服务器身份，请检查地址和远程管理服务。", error=True)
                self._render()

    def _show_server_trust(self, server, username, certificate, fingerprint, stamp, *, changed):
        ft = self.ft
        displayed = " ".join(fingerprint[index:index + 8] for index in range(0, len(fingerprint), 8))
        async def approve(event):
            if self.context.accepts(stamp) and not self.closed:
                self.page.pop_dialog()
                await self._account_login(server, username, certificate, stamp)
        async def cancel(event):
            if self.context.accepts(stamp):
                self.page.pop_dialog()
                await self.cancel_login()
        self._status("服务器身份发生变化，请重新核对。" if changed else "首次连接，请核对服务器指纹。")
        self._render()
        self.page.show_dialog(ft.AlertDialog(modal=True,
            title=ft.Text("服务器身份已改变" if changed else "核对服务器身份"),
            content=ft.Column([
                ft.Text(server),
                ft.Text("请打开 VPS 服务端的“远程管理”，核对其服务器指纹与下面完全一致。核对前不会发送账号或密码。"),
                ft.Text(displayed, selectable=True, size=14),
                ft.Text("若你未更换服务端身份文件，请取消并检查连接。" if changed else
                        "确认后只保存公开证书；不保存账号密码或管理会话密钥。", size=12),
            ], tight=True, spacing=12, scroll=ft.ScrollMode.AUTO),
            actions=[ft.TextButton("取消", on_click=cancel),
                     ft.FilledButton("已核对，一致", on_click=approve)]))

    async def _account_login(self, server, username, certificate, stamp):
        import asyncio
        from jimi_remote_transport import SecureAdminTransport, TransportError
        if not self.context.accepts(stamp) or self.closed or self._login_submitting:
            return
        self._login_submitting = True
        password = self.password_input.value or ""
        self.password_input.value = ""
        self._status("正在登录…")
        self._render()
        transport, adopted = None, False
        try:
            transport = SecureAdminTransport(server, certificate)
            result = await asyncio.to_thread(transport.request, "POST", "auth/login",
                                             values={"username": username, "password": password})
            password = ""
            token = result.get("token")
            principal = result.get("principal")
            if not isinstance(token, str) or not token or not isinstance(principal, dict):
                raise RemoteError("登录返回信息无效。")
            transport.token = token
            if not self.context.accepts(stamp) or self.closed:
                return
            client = AdminClient(server, token, transport=transport)
            await self._save_pin(server, certificate)
            if not self.context.accepts(stamp) or self.closed:
                return
            self.client, self.connected, self.principal = client, True, principal
            self.current_view, self.level = "overview", "directory"
            self.overview = {}
            adopted = True
            self._status("已登录。资料按点击读取；管理操作会留下记录。")
            self._render()
            # The successful login is retained if this separate status read fails,
            # avoiding duplicate logins/view records on an ordinary status retry.
            def ready(payload):
                self.overview = payload.get("server") or {}
                self._status("已登录。资料按点击读取；管理操作会留下记录。")
            await self._request(lambda: client.get("status"), ready)
        except Exception as exc:
            if self.context.accepts(stamp) and not self.closed:
                self._status(str(exc) if isinstance(exc, (RemoteError, TransportError)) else
                             "登录未完成，请重试。", error=True)
        finally:
            password = ""
            if transport is not None and not adopted:
                await asyncio.to_thread(self._retire_transport, transport)
            if self.context.accepts(stamp) and not self.closed:
                self.login_busy = False
                self._login_submitting = False
                self._render()

    @staticmethod
    def _retire_transport(transport):
        try:
            if getattr(transport, "token", None):
                transport.request("POST", "auth/logout", values={})
        except Exception:
            pass
        finally:
            transport.close()

    async def cancel_login(self, event=None):
        self.context.change_session()
        self.login_busy = False
        self._login_submitting = False
        self.password_input.value = ""
        self._status("已取消连接。")
        self._render()

    async def disconnect(self, event=None):
        import asyncio
        transport = getattr(self.client, "transport", None)
        self.context.change_session()
        self.login_busy, self.principal = False, None
        self._login_submitting = False
        self.write_busy, self.job, self.upload_progress = False, None, None
        self.forms, self.form_inputs, self.form_files, self.form = [], {}, {}, None
        self.manage_origin, self.manage_revision, self.manage_target = None, None, ""
        self._submission_id, self._submission_fingerprint = None, None
        self._submission_uploads = {}
        self.client, self.connected = None, False
        self.selected, self.detail_data, self.overview = None, {}, {}
        self.directory, self.detail_page = PageBuffer(), PageBuffer()
        self.list_busy = self.detail_busy = False
        for name in ("username_input", "password_input", "key_input"):
            if hasattr(self, name):
                getattr(self, name).value = ""
        self.current_view, self.level = "overview", "directory"
        self._status("已退出登录。账号密码、会话密钥和已读取的数据不会保存到本地。")
        self._render()
        if transport is not None:
            try:
                await asyncio.to_thread(self._retire_transport, transport)
            except Exception:
                pass

    async def on_disconnect(self, event=None):
        import asyncio
        transport = getattr(self.client, "transport", None)
        self.closed = True
        self.context.change_session()
        self.login_busy, self.principal = False, None
        self._login_submitting = False
        self.write_busy, self.job, self.upload_progress = False, None, None
        self.forms, self.form_inputs, self.form_files, self.form = [], {}, {}, None
        self.manage_origin, self.manage_revision, self.manage_target = None, None, ""
        self._submission_id, self._submission_fingerprint = None, None
        self._submission_uploads = {}
        self.client, self.connected = None, False
        for name in ("username_input", "password_input", "key_input"):
            if hasattr(self, name):
                getattr(self, name).value = ""
        self.directory, self.detail_page = PageBuffer(), PageBuffer()
        self.selected, self.detail_data, self.overview = None, {}, {}
        if transport is not None:
            try:
                await asyncio.to_thread(self._retire_transport, transport)
            except Exception:
                pass

    async def on_reconnect(self, event=None):
        if self.closed:
            self.closed = False
            await self.disconnect()

    async def system_back(self, event):
        if self.connected and (self.level != "directory" or self.current_view in self.MORE):
            await event.control.confirm_pop(False)
            await self.back()
        else:
            await event.control.confirm_pop(True)

    async def navigate(self, event):
        await self.show_category(self.NAV[int(event.control.selected_index)])

    async def show_category(self, key):
        if not self.connected:
            return
        if getattr(self, "write_busy", False):
            self._status("正在执行管理操作，请等待结果后再切换。")
            self._render()
            return
        self.context.change_view()
        self.current_view, self.level = key, "directory"
        self.selected, self.detail_data = None, {}
        self.directory, self.detail_page = PageBuffer(), PageBuffer()
        self.list_busy = self.detail_busy = False
        self.query, self.query_input.value = "", ""
        self._render()
        if key == "more":
            self._status("选择一个信息类别后读取。")
            self._render()
        elif key == "overview":
            client = self.client
            self._status("正在更新服务状态…")
            def ready(payload):
                self.overview = payload.get("server") or {}
                self._status("服务状态已更新。")
            await self._request(lambda: client.get("status"), ready)
        else:
            await self.load_directory()

    async def refresh(self, event=None):
        if getattr(self, "write_busy", False):
            return
        if self.level in {"manage", "form"}:
            await self.open_manage()
        elif self.level == "detail":
            await self.select_item(self.selected)
        elif self.level == "policy":
            await self.open_policy(self.selected)
        else:
            await self.show_category(self.current_view)

    async def back(self, event=None):
        if getattr(self, "write_busy", False):
            self._status("正在执行管理操作，请等待结果后再返回。")
            self._render()
            return
        if self.level == "form":
            self.level, self.form, self.form_inputs, self.form_files = "manage", None, {}, {}
            self._submission_id, self._submission_fingerprint = None, None
            self._status("选择需要执行的管理操作。")
            self._render()
        elif self.level == "manage":
            origin = self.manage_origin or {}
            self.context.change_selection()
            self.level, self.selected = origin.get("level", "directory"), origin.get("selected")
            self.detail_data = origin.get("detail_data") or {}
            self.detail_page = origin.get("detail_page") or PageBuffer()
            self.forms, self.form_inputs, self.form_files, self.form = [], {}, {}, None
            self.manage_origin = None
            self._status("已返回。")
            self._render()
        elif self.level != "directory":
            self.context.change_selection()
            self.level = "directory"
            self.selected, self.detail_data = None, {}
            self.detail_page, self.detail_busy = PageBuffer(), False
            self._status("已返回目录。已有目录无需重新下载。")
            self._render()
        elif self.current_view in self.MORE:
            await self.show_category("more")

    async def search_directory(self, event=None):
        if self.list_busy:
            return
        self.context.change_view()
        self.query = (self.query_input.value or "").strip()
        self.directory = PageBuffer()
        await self.load_directory()

    async def load_directory(self, event=None):
        if not self.connected or self.client is None or self.list_busy or not self.directory.has_more:
            return
        self.list_busy = True
        self._status("正在读取本页目录…")
        client, key, cursor, query = self.client, self.current_view, self.directory.cursor, self.query
        def done():
            self.list_busy = False
        def ready(payload):
            self.directory.apply(payload)
            self._status(f"已加载 {len(self.directory.items)} 条；详情按点击读取。")
        path = key if key in {"users", "rooms", "groups", "audit"} else "sections/" + key
        await self._request(lambda: client.get(path, cursor=cursor, q=query), ready,
                            scope=(self.context.session, self.context.view, None), done=done)

    async def select_item(self, item):
        if self.current_view == "policies":
            await self.open_policy(item)
            return
        self.context.change_selection()
        self.selected, self.level = item, "detail"
        self.detail_data = {}
        self.detail_page = PageBuffer(cursor=None if self.current_view == "rooms" else 0)
        self.detail_busy = False
        await self.load_detail()

    async def load_detail(self, event=None):
        if not self.connected or self.client is None or self.selected is None or self.detail_busy or not self.detail_page.has_more:
            return
        self.detail_busy = True
        self._status("正在读取选中条目…")
        client, key, cursor = self.client, self.current_view, self.detail_page.cursor
        item_id = quote(str(self.selected["id"]), safe="")
        if key == "users":
            action = lambda: client.get("users/" + item_id)
        elif key == "rooms":
            action = lambda: client.get("rooms/" + item_id + "/messages", before=cursor)
        else:
            action = lambda: client.get("groups/" + item_id, cursor=cursor)
        def done():
            self.detail_busy = False
        def ready(payload):
            if key == "users":
                self.detail_data = payload.get("user") or {}
                self.detail_page.has_more = False
            elif key == "rooms":
                self.detail_page.apply(payload, cursor_key="next_before", prepend=True)
            else:
                self.detail_data = payload.get("group") or {}
                self.detail_page.apply(payload, key="members")
            self._status("读取完成。下一批内容需手动点击加载。")
        await self._request(action, ready, done=done)

    async def open_policy(self, item):
        kind = item.get("id") or item.get("kind") if isinstance(item, dict) else item
        if kind not in {"agreement", "privacy"}:
            self._status("这个条目没有可读取的协议正文。", error=True)
            self._render()
            return
        self.context.change_selection()
        self.selected, self.level = item, "policy"
        self.detail_data = {"title": "正在读取协议正文…"}
        client = self.client
        def ready(payload):
            self.detail_data = payload.get("document") or {}
            self._status("选中的协议正文已读取。")
        await self._request(lambda: client.get("sections/policies/" + kind), ready)


async def main(page):
    RemoteControlApp(page)


if __name__ == "__main__":
    import flet as ft
    ft.run(main)
