"""JIMI Remote Control: read-only, on-demand Android administration.

Run with ``python jimi_remote_control.py``. Importing this file never creates
a window, connects to a server, or loads account/chat data. Administrator keys
are held only in memory and never written to disk.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


PAGE_SIZE = 10
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
API_PREFIX = "/api/admin/v1/"


class RemoteError(Exception):
    """An error that is safe to display without a credential-bearing URL."""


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

    def __post_init__(self):
        self.server_url = normalize_server_url(self.server_url)
        self.token = self.token.strip()
        if not self.token or "\r" in self.token or "\n" in self.token:
            raise RemoteError("请填写服务端“远程管理”页面提供的管理密钥。")

    def get(self, path: str, **params: Any) -> dict:
        if path.startswith("/") or "://" in path or ".." in path:
            raise RemoteError("管理接口路径无效。")
        query = urlencode({k: v for k, v in params.items() if v is not None})
        url = self.server_url + API_PREFIX + path + ("?" + query if query else "")
        request = Request(url, headers={"Authorization": "Bearer " + self.token,
                                       "Accept": "application/json",
                                       "User-Agent": "JIMI-Remote-Control/1.0"})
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
            exc.close()
            messages = {401: "管理密钥不正确或已被轮换，请重新连接。",
                        403: "服务器拒绝此管理连接，请检查远程管理设置。",
                        404: "远程管理未开启，或服务器尚未更新到支持此功能的版本。",
                        429: "请求过于频繁，请稍后重试。"}
            if 300 <= exc.code < 400:
                raise RemoteError("服务器要求跳转地址。请直接填写最终的 HTTPS 地址，再重新连接。") from exc
            raise RemoteError(messages.get(exc.code, f"服务器暂时无法处理请求（HTTP {exc.code}）。")) from exc
        except (URLError, TimeoutError, OSError) as exc:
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
        blocks.append(f"{sender}    {stamp}\n{body}")
    return "\n\n".join(blocks) or "暂无聊天记录。"


class RemoteControlApp:
    """Independent Android UI; every read is initiated by a user action."""
    NAV = ("overview", "users", "rooms", "more")
    TITLES = {"overview": "服务器总览", "users": "用户", "rooms": "聊天记录",
              "more": "更多", "groups": "群聊", "announcements": "公告",
              "policies": "用户协议与隐私政策", "updates": "更新状态",
              "ai": "AI 服务", "plus": "Plus", "moderation": "封禁与违规",
              "videos": "视频与信息库"}
    MORE = ("groups", "announcements", "policies", "updates", "ai", "plus",
            "moderation", "videos")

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
        self.message = "先在服务端开启“远程管理”，再填写地址和管理密钥。"
        self.error = False
        self.query = ""
        self.url_input = ft.TextField(label="服务器地址", hint_text="http://服务器地址:端口",
                                      value="",
                                      keyboard_type=ft.KeyboardType.URL,
                                      autocorrect=False)
        self.key_input = ft.TextField(label="管理密钥", password=True,
                                      can_reveal_password=True,
                                      hint_text="仅本次使用，不会保存",
                                      autocorrect=False)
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
                                          visible=self.pending > 0),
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
            return [self._card([self._text("JIMI 远程管理", size=25, bold=True),
                    self._text("查看服务状态，按需读取用户资料与聊天记录。"),
                    self.url_input, self.key_input,
                    ft.FilledButton("连接", icon=ft.Icons.LINK,
                                    disabled=self.pending > 0, on_click=self.connect),
                    ft.Text("支持 HTTP / HTTPS，请填写与 JIMI 客户端相同的服务端地址。管理密钥从服务端“远程管理”页面复制。",
                            size=12, color="#657285")])]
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
                controls.append(self._card([self._text(readable(item))]))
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

    async def connect(self, event=None):
        if self.pending:
            return
        try:
            client = AdminClient(self.url_input.value, self.key_input.value)
        except RemoteError as exc:
            self._status(str(exc), error=True)
            self._render()
            return
        self.context.change_session()
        self.client = client
        self._status("正在连接远程管理接口…")
        def ready(payload):
            self.connected = True
            self.overview = payload.get("server") or {}
            self.current_view, self.level = "overview", "directory"
            self._status("已连接。其他资料按点击读取。")
            if urlsplit(client.server_url).scheme == "http" and urlsplit(client.server_url).hostname not in {"localhost", "127.0.0.1", "::1"}:
                self._status("已连接（HTTP）。其他资料按点击读取。")
        await self._request(lambda: client.get("status"), ready)

    async def disconnect(self, event=None):
        self.context.change_session()
        self.client, self.connected = None, False
        self.selected, self.detail_data, self.overview = None, {}, {}
        self.directory, self.detail_page = PageBuffer(), PageBuffer()
        self.list_busy = self.detail_busy = False
        self.key_input.value = ""
        self.current_view, self.level = "overview", "directory"
        self._status("已断开连接。管理密钥和已读取的数据不会保存到本地。")
        self._render()

    async def on_disconnect(self, event=None):
        self.closed = True
        self.context.change_session()
        self.client, self.connected = None, False
        self.key_input.value = ""
        self.directory, self.detail_page = PageBuffer(), PageBuffer()
        self.selected, self.detail_data, self.overview = None, {}, {}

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
        if self.level == "detail":
            await self.select_item(self.selected)
        elif self.level == "policy":
            await self.open_policy(self.selected)
        else:
            await self.show_category(self.current_view)

    async def back(self, event=None):
        if self.level != "directory":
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
        path = key if key in {"users", "rooms", "groups"} else "sections/" + key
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
