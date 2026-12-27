"""JIMI Remote Control: on-demand Android administration.

Run with ``python jimi_remote_control.py``. Importing this file never creates
a window, connects to a server, or loads account/chat data. Only Android's
Keystore holds the device's signing key. Session credentials stay in memory.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import base64
import hashlib
import json
from pathlib import Path
import re
import time
import uuid
from typing import Any, Callable
from urllib.parse import quote, urlsplit

from jimi_interest_catalog import BASE_LABELS, DETAIL_LABELS, DETAIL_PARENTS
from jimi_server_connection import (DEFAULT_SERVER_URL, DIRECT_ROUTE_LOST, GATEWAY_ERRORS,
                                    ServerRoute, publication_time_label)


# 独立 Android 管理端：设备私钥留在 Keystore，会话和表单仅驻内存，服务器地址来自包内配置。
# 网络/磁盘任务放到工作线程；所有迟到结果由会话、页面、选择三重代次判断是否仍可显示。
PAGE_SIZE = 10
MAX_BUFFERED_ITEMS = 50
REVIEW_FILTERS = {"feedback": {"new": "新反馈", "pending": "待处理反馈", "resolved": "已解决"},
                  "appeals": {"pending": "待处理", "history": "处理记录"}}
FEEDBACK_TYPES = {"ui": "软件UI相关", "performance": "软件流畅度相关", "bug": "软件bug相关"}
APPEAL_STATES = {"pending": "待处理", "approved": "已同意", "rejected": "未同意", "expired": "已失效"}

PORTRAIT_LABELS = {**BASE_LABELS, **DETAIL_LABELS}
PORTRAIT_STATES = {"active": "有效", "zero": "已归零", "learning": "学习中"}

# 只有服务端返回对应字段时才显示说明，保存时仍只提交服务端支持的开关。
FEATURE_SWITCH_COVERAGE = {
    "send_messages": "关闭后停用普通聊天的文字和所有附件发送，仍可查看消息。",
    "chat_images": "单独控制普通聊天的图片发送。",
    "chat_audio": "控制录制的语音消息和音频附件。本地语音转文字仍可使用。",
    "chat_video": "控制视频附件，也适用于从文件入口选择的视频。",
    "chat_files": "控制通过文件入口发送的附件。媒体附件也受相应的图片、音频或视频开关控制。",
    "edition_switch": "关闭后隐藏「我的」里的 Oxygen／Hydrogen 切换按钮，用户继续使用当前模式。",
    "search": "包含搜索框的语音输入；关闭后搜索页内容隐藏，底部入口保留。",
    "ai_search": "同时控制：AI 语音输入、照片分析和文档分析。附件分析仍须满足 Plus 会员和模型支持条件。",
    "functions": "同时控制：下载的小功能、功能管理、运行与分享入口。",
    "private_chat": "同时控制：临时加密聊天中的文字和照片发送。",
    "oxygen_music": "控制生活页的播放、搜歌、同步歌词和普通搜索中的音乐结果。关闭音乐不影响天气，生活关闭时音乐也会隐藏。",
}

# 服务端把这些字段归在同一个 Oxygen 组，远控按页面和操作再细分。
OXYGEN_SWITCH_GROUPS = {
    "oxygen": "模式与导航",
    "edition_switch": "模式与导航",
    "oxygen_feed": "首页与帖子",
    "oxygen_feed_search": "首页与帖子",
    "oxygen_publish": "首页与帖子",
    "oxygen_publish_video": "首页与帖子",
    "oxygen_likes": "首页与帖子",
    "oxygen_favorites": "首页与帖子",
    "oxygen_share": "首页与帖子",
    "oxygen_assistant": "小基米",
    "oxygen_voice": "小基米",
    "oxygen_ai_forward": "小基米",
    "oxygen_ai_history": "小基米",
    "oxygen_anime": "番剧与生活",
    "oxygen_life": "番剧与生活",
    "oxygen_music": "番剧与生活",
}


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
        raise RemoteError("安装包的服务端入口配置无效。")
    try:
        parsed.port
    except ValueError as exc:
        raise RemoteError("安装包的服务端端口配置无效。") from exc
    return value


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
            raise RemoteError("管理登录已失效，请重新登录。")

    def get(self, path: str, **params: Any) -> dict:
        return self._request("GET", path, params=params)

    def post(self, path: str, values: dict) -> dict:
        return self._request("POST", path, values=values)

    def upload_file(self, filename: str, *, progress=None, cancelled=None, purpose="update", document_name=None) -> str:
        # 先申请账号所有的临时上传，再逐块顺序提交；取消/错误尽力清理，完整上传并不表示已发布。
        path = Path(filename)
        size = path.stat().st_size
        if not 0 < size <= 1024 * 1024 * 1024:
            raise RemoteError("更新文件不能为空，且不能超过 1 GB。")
        if not isinstance(purpose, str) or purpose not in {"update", "function", "function_cover", "policy_word"}:
            raise RemoteError("上传用途无效。")
        if purpose == "function" and (path.suffix.lower() != ".zip" or size > 16 * 1024 * 1024):
            raise RemoteError("功能请选择不超过 16 MB 的 ZIP 文件。")
        if purpose == "function_cover" and (path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}
                                             or size > 8 * 1024 * 1024):
            raise RemoteError("封面请选择不超过 8 MB 的 PNG、JPG、WebP 或 GIF 图片。")
        name = (document_name or path.name) if purpose == "policy_word" else path.name
        if purpose == "policy_word" and (Path(name).suffix.lower() not in {".doc", ".docx"} or size > 16 * 1024 * 1024):
            raise RemoteError("请选择不超过 16 MB 的 DOCX 或 DOC 文档。")
        begin = {"filename": name, "size": size}
        if purpose != "update":
            begin["purpose"] = purpose
        upload = self.post("uploads/begin", begin)["upload"]
        identifier = str(upload["id"])
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier):
            raise RemoteError("上传编号无效。")
        offset = 0
        try:
            try:
                chunk_size = min(4 * 1024 * 1024, int(upload.get("chunk_size", 4 * 1024 * 1024)))
            except (TypeError, ValueError, OverflowError) as exc:
                raise RemoteError("服务器的分块大小无效。") from exc
            if chunk_size < 1:
                raise RemoteError("服务器的分块大小无效。")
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
                    # Release the acknowledged block before allocating the next (up to 4 MiB).
                    # 循环头部的赋值会先求右值再释放旧引用。此处主动释放已确认的块，
                    # 避免读下一块时仍同时持有上一块，进度通知仅传递字节计数。
                    del block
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

    def _request(self, method: str, path: str, *, params=None, values=None, binary=None) -> dict:
        from jimi_remote_transport import TransportError
        if path.startswith("/") or "://" in path or ".." in path:
            raise RemoteError("管理接口路径无效。")
        if self.transport is None:
            raise RemoteError("尚未建立加密管理连接，请重新登录。")
        try:
            return self.transport.request(method, path, params=params, values=values, binary=binary)
        except TransportError as exc:
            raise RemoteError(str(exc), status_code=exc.status_code, code=exc.code) from exc


@dataclass
class RequestContext:
    """Reject late results after disconnect, view change, or item selection."""
    session: int = 0
    view: int = 0
    selection: int = 0

    def capture(self) -> tuple[int, int, int]:
        return self.session, self.view, self.selection

    def accepts(self, stamp: tuple[int | None, int | None, int | None]) -> bool:
        # None 表示该层不影响结果，例如同一目录的翻页不因详情选择改变而失效。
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
    """Retain a bounded window while the server cursor continues through all pages."""
    items: list = field(default_factory=list)
    cursor: Any = 0
    has_more: bool = True
    trimmed: bool = False

    def apply(self, payload: dict, *, key: str = "items",
              cursor_key: str = "next_cursor", prepend: bool = False):
        # 在游标检查全部通过后再修改缓冲，避免错误页破坏已展示内容；聊天早期页使用前插。
        records = payload.get(key, [])
        if not isinstance(records, list) or len(records) > PAGE_SIZE:
            raise RemoteError("服务器未按每次 10 条返回数据，已停止加载。")
        cursor = payload.get(cursor_key)
        more = bool(payload.get("has_more"))
        if more and (cursor is None or cursor == self.cursor):
            raise RemoteError("服务器的分页游标没有前进，请刷新后重试。")
        # Keep the edge being read. Older windows can be requested again from
        # the start; they must not remain referenced by this page indefinitely.
        self.trimmed = self.trimmed or len(self.items) + len(records) > MAX_BUFFERED_ITEMS
        if prepend:
            self.items = (records + self.items)[:MAX_BUFFERED_ITEMS]
        else:
            self.items.extend(records)
            del self.items[:-MAX_BUFFERED_ITEMS]
        self.cursor, self.has_more = cursor, more


LABELS = {
    "id": "编号", "nickname": "昵称", "uid": "UID", "online": "在线",
    "last_active": "最后活跃", "ban": "封禁状态", "plus": "Plus 状态",
    "friend_count": "好友数", "group_count": "加入群数", "name": "名称",
    "title": "标题", "content": "内容", "enabled": "已启用", "active": "有效",
    "size": "下载大小（字节）",
    "reason": "原因", "until": "截止时间", "expires_at": "到期时间",
    "starts_at": "开始时间", "ends_at": "结束时间", "banned": "已封禁",
    "mode": "模式", "owner": "群主", "member_count": "成员数",
    "number": "群号", "group_number": "群号", "ai_enabled": "群助手已启用",
    "ai_name": "群助手名称", "ai_mode": "群助手模式", "version": "版本",
    "published_at": "发布时间", "updated_at": "更新时间", "created_at": "创建时间",
    "provider": "服务商", "model": "模型", "plus_only": "Plus 专享",
    "free_question_limit": "普通额度", "plus_question_limit": "Plus 额度",
    "reset_seconds": "重置周期", "price": "价格", "used": "已使用",
    "remaining": "剩余", "type": "类型", "channel": "渠道", "kind": "类别",
    "published": "已发布", "configured": "已配置", "message_count": "消息数",
    "http_state": "HTTP 服务", "uptime_seconds": "运行时长",
    "registered_users": "注册用户", "online_users": "在线用户", "groups": "群聊数",
    "rooms": "会话数", "messages": "消息总数", "rss_bytes": "进程内存",
    "private_bytes": "专用内存", "threads": "线程数", "phone": "账号",
    "status": "状态", "code": "编号", "msg": "信息", "scope": "范围",
    "full": "完全封禁", "chat": "聊天", "agreement": "用户协议", "privacy": "隐私政策",
    "actor": "管理员", "action": "操作", "target": "对象", "success": "成功",
    "at": "时间", "request_id": "操作编号", "event": "记录", "username": "管理账号",
    "submitted_at": "提交时间", "reviewed_at": "审核时间", "reset_anchor": "首次重置时间",
    "server_time": "服务器时间", "reset_at": "额度重置时间", "chat_db_bytes": "聊天记录占用",
    "started_at": "开始时间", "revoked_at": "解除时间", "last_bound_at": "最近绑定时间",
}

TIME_FIELDS = {"at", "last_active", "until", "expires_at", "starts_at", "ends_at", "published_at",
               "updated_at", "created_at", "submitted_at", "reviewed_at", "reset_anchor", "reset_at", "server_time",
               "started_at", "revoked_at", "last_bound_at"}


def time_label(value):
    if isinstance(value, (int, float)) or isinstance(value, str) and value.replace(".", "", 1).isdigit():
        try:
            seconds = float(value)
            if seconds <= 0:
                return "未设置"
            instant = datetime.fromtimestamp(seconds / 1000 if seconds > 1e11 else seconds, timezone.utc)
            return publication_time_label(instant.isoformat())
        except (ValueError, OSError, OverflowError):
            return "时间未知"
    return publication_time_label(value) or "未设置"


def portrait_view(payload, identifier):
    """Take only the read-only projection for the requested account."""
    user = payload.get("user")
    if not isinstance(user, dict) or user.get("phone") != identifier:
        raise RemoteError("服务端返回的画像与所选账号不一致。")
    profile = payload.get("portrait")
    invalid = RemoteError("画像数据格式异常，请刷新后重试。")
    if not isinstance(profile, dict):
        raise invalid
    version, synced_at, rows = profile.get("version"), profile.get("synced_at"), profile.get("labels")
    if (type(version) is not int or version < 0
            or synced_at is not None and (type(synced_at) is not int or synced_at <= 0)
            or not isinstance(rows, list) or len(rows) > len(PORTRAIT_LABELS)):
        raise invalid
    labels = {}
    for row in rows:
        if not isinstance(row, dict):
            raise invalid
        label, score, state, stamp = (row.get(key) for key in ("label", "score", "state", "updated_at"))
        if (row.get("category") != "interest" or not isinstance(label, str)
                or label not in PORTRAIT_LABELS or label in labels
                or type(score) is not int or not 0 <= score <= 100
                or not isinstance(state, str) or state not in PORTRAIT_STATES
                or (state == "zero") != (score == 0)
                or type(stamp) is not int or stamp <= 0):
            raise invalid
        labels[label] = (score, state, stamp)
    nickname = user.get("nickname")
    summary = payload.get("interest_summary")
    return {"nickname": nickname[:100] if isinstance(nickname, str) and nickname else identifier,
            "version": version, "synced_at": synced_at, "labels": labels,
            "summary": summary if isinstance(summary, str) and len(summary) <= 300 else ""}


def readable(value: Any, indent: int = 0, *, field: str = "") -> str:
    if isinstance(value, bool):
        return "是" if value else "否"
    if value is None or value == "":
        return "未设置"
    if isinstance(value, dict):
        return "\n".join(" " * indent + LABELS.get(str(k), str(k)) + "："
                         + ("\n" + readable(v, indent + 2) if isinstance(v, (dict, list)) else readable(v, field=k))
                         for k, v in value.items()) or "无记录"
    if isinstance(value, list):
        return "\n\n".join(readable(v, indent) for v in value) or "无记录"
    if field in TIME_FIELDS:
        return time_label(value)
    if field in ("uptime_seconds", "reset_seconds") and isinstance(value, (int, float)):
        if field == "reset_seconds" and value <= 0:
            return "不自动重置"
        minutes, seconds = divmod(max(0, int(value)), 60)
        hours, minutes = divmod(minutes, 60)
        days, hours = divmod(hours, 24)
        return " ".join(f"{n}{unit}" for n, unit in ((days, "天"), (hours, "小时"), (minutes, "分"),
                                                     (seconds, "秒")) if n) or "0秒"
    return str(value)


def format_messages(messages: list[dict]) -> str:
    blocks = []
    for message in messages:
        sender = message.get("sender_name") or message.get("sender") or "未知发送者"
        stamp = time_label(message.get("created_at") or message.get("time"))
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
    """Android administration UI with automatic server discovery and on-demand data."""
    # 维护入口按用户动作分三条路径。认证从 _authorize 追到 _end_session。
    # 读目录从 show_category 到 load_directory，点开一项再走 select_item 和 load_detail。
    # 写操作从 open_manage 取表单，choose_form 创建控件，submit_form 处理确认，
    # execute_form 负责提交和跟踪结果。新增分区还要对照服务端 sections 或专用路由。
    # current_view 表示业务分区，level 表示该分区内的层级。返回按钮由 back 解释两者。
    NAV = ("overview", "users", "rooms", "more")
    TITLES = {"overview": "服务器总览", "users": "用户", "rooms": "聊天记录",
              "more": "更多", "groups": "群聊", "announcements": "公告",
              "policies": "用户协议与隐私政策", "updates": "更新状态",
              "ai": "AI 服务", "plus": "Plus", "moderation": "封禁与违规",
              "feedback": "意见与反馈", "appeals": "封禁申述",
              "videos": "视频与信息库", "audit": "管理记录", "functions": "功能管理",
              "feature_flags": "功能开关", "oxygen_posts": "Oxygen 帖子"}
    MORE = ("groups", "announcements", "policies", "updates", "ai", "plus",
            "moderation", "appeals", "feedback", "videos", "oxygen_posts", "functions", "feature_flags", "audit")

    def __init__(self, page, ft=None):
        if ft is None:
            import flet as ft
        import asyncio
        self.ft, self.page = ft, page
        self._server_route = ServerRoute(DEFAULT_SERVER_URL)
        self.context = RequestContext()
        self.client = None
        self.connected = False
        self.closed = False
        self.current_view = "overview"
        self.level = "directory"
        self.selected = None
        self.directory, self.detail_page = PageBuffer(), PageBuffer()
        self.detail_data = {}
        self.portrait_data = None
        self.portrait_descending = True
        self.overview = {}
        self.list_busy = self.detail_busy = False
        self.pending = 0
        self._workers = asyncio.Semaphore(2)
        self.login_busy = False
        self.principal = None
        self.device_key = None
        self.lock_pref = None
        if hasattr(page, "services"):
            self.lock_pref = ft.SharedPreferences()
        self.device_name = ""
        self.login_stage = "checking"
        self.pairing = None
        self.manually_locked = False
        self._identity_task = None
        self._identity_until = 0.0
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
        self.message = "正在连接服务器…"
        self.error = False
        self.query = ""
        self.review_filters = {"feedback": "new", "appeals": "pending"}
        self.review_counts = {}
        self._badge_targets = []
        self._review_wake = self._review_task = None
        self._asset_ticket = None
        self._file_picker = self._clipboard = None
        self._picking_file = False
        self._upload_controls = None
        self.pairing_code = ft.TextField(label="六位配对码", max_length=6,
                                         keyboard_type=ft.KeyboardType.NUMBER,
                                         autocorrect=False, enable_suggestions=False,
                                         on_submit=self.submit_code)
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

    def _badge(self, key):
        count = self.review_counts.get(key, 0)
        return self.ft.Badge(label=str(count) if count < 100 else "99+", bgcolor="#CC2638",
                             text_color="#FFFFFF") if count else None

    def _counted(self, control, key):
        control.badge = self._badge(key)
        self._badge_targets.append((control, key))
        return control

    async def _watch_review_counts(self, client, session, wake):
        # 后台仅同步待办数量，不预取反馈正文；换账号/断连后旧任务不得继续改徽标。
        import asyncio
        while self.client is client and self.context.session == session and not self.closed:
            wake.clear()
            try:
                async with self._workers:
                    counts = await asyncio.to_thread(client.get, "review-counts")
                if self.client is not client or self.context.session != session or self.closed:
                    return
                totals = {f"{area}.{state}": value for area in REVIEW_FILTERS
                          for state, value in counts[area].items() if type(value) is int and value >= 0}
                for area in REVIEW_FILTERS:
                    totals[area] = sum(totals.get(f"{area}.{state}", 0) for state in ("new", "pending"))
                totals["all"] = totals["feedback"] + totals["appeals"]
                if totals != self.review_counts:
                    # 角标和列表分别刷新。只更新当前挂载的角标，避免在管理员编辑表单
                    # 时重建整页。_render 会在切换页面时重新登记这一批控件。
                    self.review_counts = totals
                    for control, key in self._badge_targets:
                        control.badge = self._badge(key)
                    if self._badge_targets:
                        self.page.update(*(control for control, _ in self._badge_targets))
            except RemoteError as exc:
                if exc.status_code == 401 and exc.code == "ADMIN_UNAUTHORIZED":
                    await self._expire_session(client)
                    return
                if exc.code == DIRECT_ROUTE_LOST:
                    await self._reconnect_on_fallback(client)
                    return
                if exc.status_code == 404:
                    return  # Server predates summary counts.
            except (OSError, KeyError, TypeError, AttributeError):
                pass
            try:
                await asyncio.wait_for(wake.wait(), 30)
            except asyncio.TimeoutError:
                pass

    def _render(self):
        # 重建可见控件树但保留业务状态；已关闭页不 update，避免异步回调访问离开的 Flutter 页面。
        self._pager_controls = self._request_status = None
        if self.closed:
            return
        ft = self.ft
        self._badge_targets = []
        self._upload_controls = None
        title = self.TITLES[self.current_view] if self.connected else "JIMI Remote Control"
        if self.connected and self.level == "portrait":
            title = "用户画像"
        back = self.connected and (self.level != "directory" or self.current_view in self.MORE)
        self.page.appbar = ft.AppBar(
            leading=ft.IconButton(ft.Icons.ARROW_BACK, tooltip="返回", on_click=self.back) if back else None,
            title=ft.Text(title, size=20, weight=ft.FontWeight.BOLD),
            automatically_imply_leading=False, bgcolor="#F3F6FB",
            actions=[ft.IconButton(ft.Icons.REFRESH, tooltip="刷新当前页", on_click=self.refresh),
                     ft.IconButton(ft.Icons.SETTINGS, tooltip="管理操作", on_click=self.open_manage,
                                   disabled=not self._can_manage() or self.write_busy),
                     ft.IconButton(ft.Icons.LOGOUT, tooltip="结束本次会话", on_click=self.disconnect)]
                    if self.connected else [])
        self.page.navigation_bar = ft.NavigationBar(
            selected_index=self.NAV.index(self.current_view) if self.current_view in self.NAV else 3,
            on_change=self.navigate,
            destinations=[ft.NavigationBarDestination(ft.Icons.DASHBOARD_OUTLINED, label="状态"),
                          ft.NavigationBarDestination(ft.Icons.PERSON_OUTLINE, label="用户"),
                          ft.NavigationBarDestination(ft.Icons.CHAT_BUBBLE_OUTLINE, label="聊天"),
                          ft.NavigationBarDestination(self._counted(ft.Icon(ft.Icons.MORE_HORIZ), "all"), label="更多")]
        ) if self.connected else None
        status = ft.Container(padding=ft.Padding(16, 4, 16, 8),
            content=ft.Row([ft.ProgressRing(width=16, height=16, stroke_width=2,
                                          visible=self.pending > 0 or getattr(self, "login_busy", False)
                                                  or getattr(self, "write_busy", False)),
                ft.Text(self.message, size=12, color="#B84040" if self.error else "#657285",
                        expand=True)], vertical_alignment=ft.CrossAxisAlignment.START))
        self._request_status = status
        controls = self._screen()
        self.page.controls[:] = [ft.SafeArea(
            avoid_intrusions_top=False, maintain_bottom_view_padding=True, expand=True,
            content=ft.Column([status, ft.ListView(controls=controls, expand=True,
                                        padding=ft.Padding(16, 6, 16, 20), spacing=12)],
                               expand=True, spacing=0))]
        self.page.update()

    def _pager(self, buffer, *args, restart=None, **kwargs):
        button = self.ft.OutlinedButton(*args, **kwargs)
        self._pager_controls = buffer, button, restart
        return button

    def _render_read_start(self, buffer):
        # Only patch existing controls for another page in the same list. A new
        # query, selection or tab owns a fresh PageBuffer and needs a full render.
        pager = getattr(self, "_pager_controls", None)
        if not pager or pager[0] is not buffer or not buffer.items or self.closed:
            self._render()
            return
        _, button, restart = pager
        # _render 创建状态行，此处只替换文字、进度圈和翻页按钮。若修改状态行的
        # 子控件顺序，需要同步调整此处的解包，避免加载时错改其他控件。
        status = self._request_status
        ring, label = status.content.controls
        ring.visible = True
        label.value, label.color = self.message, "#657285"
        button.content, button.disabled = "正在读取…", True
        if restart is not None:
            restart.disabled = True
            self.page.update(status, button, restart)
        else:
            self.page.update(status, button)

    def _screen(self):
        # 登录/等待审批/目录/详情/表单分层渲染；卡片数据来自已加载缓冲，渲染本身不触发 I/O。
        ft = self.ft
        if not self.connected:
            controls = [self._text(self.device_name, size=24, bold=True)] if self.device_name else []
            if self.login_stage == "pair":
                self.pairing_code.disabled = self.login_busy
                controls += [self.pairing_code, ft.FilledButton("申请配对", on_click=self.submit_code,
                                                               disabled=self.login_busy)]
            elif self.login_stage == "waiting" and self.pairing:
                if self.pairing.get("nickname"):
                    controls.append(ft.Text("管理员昵称 · " + self.pairing["nickname"]))
                controls += [ft.Text("请在服务端核对此设备名和核对码"),
                             self._text(self.pairing["comparison_code"], size=36, bold=True),
                             ft.OutlinedButton("取消配对", on_click=self.cancel_pairing)]
            else:
                controls.append(ft.FilledButton("继续使用此手机" if self.manually_locked else "连接服务器",
                                                icon=ft.Icons.LINK,
                                                disabled=self.login_busy, on_click=self.connect))
            return [self._card(controls)]
        if self.level == "manage":
            return [self._card([self._text("管理操作", size=21, bold=True),
                    self._text(self._target_description())])] + [
                    self._card([self._text(form.get("title") or form["id"], bold=True),
                    ft.FilledButton("打开", on_click=self._form_handler(form))]) for form in self.forms]
        if self.level == "form":
            return self._form_screen()
        if self.level == "policy":
            return self._policy_controls()
        if self.level == "portrait":
            return self._portrait_controls()
        if self.level == "detail":
            return self._detail_controls()
        if self.current_view == "overview":
            data = dict(self.overview)
            for key in ("rss_bytes", "private_bytes", "chat_db_bytes"):
                if isinstance(data.get(key), (int, float)):
                    data[key] = f"{data[key] / 1024 / 1024:.1f} MB"
            principal = self.principal or {}
            operator = principal.get("nickname") or principal.get("username")
            return ([self._card([self._text(operator, size=21, bold=True)])] if operator else []) + [
                    self._card([self._text(readable(data) if data else "正在读取服务状态…")]),
                    ft.Text("用户详情与聊天内容仅在你点开对应条目后读取。",
                            size=13, color="#657285")]
        if self.current_view == "more":
            return [self._card([ft.ListTile(title=ft.Text(self.TITLES[key]),
                            trailing=(self._counted(ft.Icon(ft.Icons.CHEVRON_RIGHT), key) if key in REVIEW_FILTERS
                                      else ft.Icon(ft.Icons.CHEVRON_RIGHT)),
                            on_click=self._category_handler(key))]) for key in self.MORE] + [
                self._card([ft.ListTile(title=ft.Text("退出并解除绑定"), leading=ft.Icon(ft.Icons.PHONELINK_ERASE),
                                        on_click=self.confirm_unbind)])]
        controls = []
        if self.current_view in REVIEW_FILTERS:
            controls.append(ft.Row([
                self._counted((ft.FilledButton if self.review_filters[self.current_view] == state else ft.OutlinedButton)(
                    label, on_click=self._review_filter_handler(state)), f"{self.current_view}.{state}")
                for state, label in REVIEW_FILTERS[self.current_view].items()], wrap=True))
        if self.current_view in {"users", "rooms", "groups", "oxygen_posts"}:
            controls.append(self.query_input)
        for item in self.directory.items:
            if self.current_view == "users":
                title = item.get("nickname") or item.get("id") or "未命名用户"
                sub = f"UID {item.get('uid') or '—'} · {'在线' if item.get('online') else '离线'}"
            elif self.current_view in {"rooms", "groups"}:
                title = item.get("title") or item.get("name") or item.get("id") or "未命名"
                sub = f"{item.get('message_count', 0)} 条消息" if self.current_view == "rooms" else str(item.get("id") or "")
            elif self.current_view in REVIEW_FILTERS:
                title = self._review_title(item)
                sub = f"账号 {item.get('phone') or '未知'} · " + time_label(item.get("submitted_at") or item.get("created_at"))
            elif self.current_view == "oxygen_posts":
                title = item.get("title") or item.get("text") or "媒体帖子"
                sub = ("已下架" if item.get("hidden") else "已发布") + " · " + str(item.get("author_name") or "JIMI")
            elif self.current_view == "audit":
                controls.append(self._card([self._text(item.get("message") or item.get("action_label") or "管理记录", bold=True),
                                            self._text("对象 · " + (item.get("target_label") or item.get("target") or "服务器")),
                                            self._text(time_label(item.get("at")), size=13)]))
                continue
            else:
                title, sub = item.get("title") or item.get("name") or "", ""
            if self.current_view in {"users", "rooms", "groups", "policies", "oxygen_posts", *REVIEW_FILTERS}:
                controls.append(self._card([ft.ListTile(
                    title=ft.Text(str(title), weight=ft.FontWeight.W_600),
                    subtitle=ft.Text(sub) if sub else None,
                    trailing=ft.Icon(ft.Icons.CHEVRON_RIGHT),
                    on_click=self._item_handler(item))]))
            else:
                body = [self._text(readable(item))]
                if self.current_view in {"ai", "videos", "moderation", "functions"}:
                    body.append(ft.TextButton("管理此项", on_click=self._manage_handler(
                        item.get("editor_target") or item.get("id") or "")))
                controls.append(self._card(body))
        if not self.directory.items and not self.list_busy:
            controls.append(ft.Text("暂无匹配的信息。", color="#657285"))
        restart = None
        if self.directory.trimmed:
            restart = ft.TextButton("从头查看", disabled=self.list_busy, on_click=self.search_directory)
            controls.append(restart)
        controls.append(self._pager(self.directory,
            "正在读取…" if self.list_busy else "加载更多（10 条）" if self.directory.has_more else "已到目录末尾",
            icon=ft.Icons.EXPAND_MORE, disabled=self.list_busy or not self.directory.has_more,
            on_click=self.load_directory, restart=restart))
        return controls

    def _detail_controls(self):
        ft = self.ft
        key = self.current_view
        if key in REVIEW_FILTERS:
            return self._review_controls()
        if key == "oxygen_posts":
            item = self.detail_data
            if not item:
                return [self._text("正在读取帖子…" if self.detail_busy else "请刷新帖子详情。")]
            controls = [self._text(item.get("title") or "帖子详情", size=21, bold=True),
                        self._text(f"{item['author_name']} · {time_label(item['created_at'])}"),
                        self._text(item.get("text") or "媒体帖子"),
                        self._text("已下架" if item["hidden"] else "已发布")]
            return controls
        title = (self.selected or {}).get("nickname") or (self.selected or {}).get("title") or (self.selected or {}).get("name") or ""
        controls = [self._text(title, size=21, bold=True)]
        if key == "users":
            controls.append(self._card([self._text(readable(self.detail_data) if self.detail_data else "正在读取选中用户…")]))
            stamp = self.context.capture()

            async def open_selected(event):
                if self.level == "detail" and self.context.accepts(stamp):
                    await self.open_portrait(event)

            controls.append(ft.OutlinedButton("用户画像", icon=ft.Icons.INSIGHTS_OUTLINED,
                                               disabled=self.detail_busy, on_click=open_selected))
        elif key == "rooms":
            restart = None
            if self.detail_page.trimmed:
                restart = ft.TextButton("回到最新消息", disabled=self.detail_busy, on_click=self.restart_detail)
                controls.append(restart)
            controls.append(self._pager(self.detail_page,
                "正在读取…" if self.detail_busy else "加载更早 10 条" if self.detail_page.has_more else "已到最早消息",
                icon=ft.Icons.EXPAND_LESS, disabled=self.detail_busy or not self.detail_page.has_more,
                on_click=self.load_detail, restart=restart))
            if not self.detail_page.items:
                controls.append(ft.Text("正在读取聊天记录…" if self.detail_busy else "暂无聊天记录。"))
            controls.extend(self._card([self._text(format_messages([message]))])
                            for message in self.detail_page.items)
        else:
            controls.append(self._card([self._text(readable(self.detail_data) if self.detail_data else "正在读取群聊…")]))
            controls.append(self._text("群成员（仅已加载部分）", bold=True))
            restart = None
            if self.detail_page.trimmed:
                restart = ft.TextButton("从头查看成员", disabled=self.detail_busy, on_click=self.restart_detail)
                controls.append(restart)
            controls.extend(self._card([self._text(readable(member))])
                            for member in self.detail_page.items)
            controls.append(self._pager(self.detail_page,
                "正在读取…" if self.detail_busy else "加载更多成员（10 人）" if self.detail_page.has_more else "已到成员末尾",
                disabled=self.detail_busy or not self.detail_page.has_more, on_click=self.load_detail, restart=restart))
        return controls

    def _portrait_controls(self):
        ft, snapshot = self.ft, self.portrait_data
        selected = self.selected or {}
        identifier = selected.get("id", "")
        nickname = snapshot["nickname"] if snapshot is not None else selected.get("nickname") or identifier
        header = [self._text(nickname, size=21, bold=True), self._text(f"账号 {identifier}", size=13)]
        if snapshot is not None:
            sync = snapshot["synced_at"]
            header.extend([self._text(f"最近同步：{time_label(sync) if sync else '尚未同步'}", size=13),
                           self._text(f"画像版本：{snapshot['version']}", size=13)])
        controls = [self._card(header)]
        if snapshot is None:
            if self.detail_busy:
                controls.append(self._text("正在读取用户画像…"))
            else:
                controls.extend([self._text("用户画像加载失败"),
                                 ft.OutlinedButton("重试", on_click=self.open_portrait)])
            return controls

        labels = snapshot["labels"]
        if not labels:
            controls.append(self._text("尚未生成画像"))
            return controls
        if snapshot["summary"]:
            controls.append(self._card([self._text("兴趣介绍", bold=True), self._text(snapshot["summary"])]))

        async def select_order(event):
            value = event.control.value
            if self.level == "portrait" and self.portrait_data is snapshot and value in {"high", "low"}:
                self.portrait_descending = value == "high"
                self._render()

        controls.extend([
            ft.Dropdown(label="排序", value="high" if self.portrait_descending else "low",
                        options=[ft.DropdownOption(key="high", text="分数从高到低"),
                                 ft.DropdownOption(key="low", text="分数从低到高")],
                        on_select=select_order),
            self._text("兴趣", bold=True),
        ])
        direction = -1 if self.portrait_descending else 1
        for label in sorted(labels, key=lambda key: (direction * labels[key][0], key)):
            score, state, stamp = labels[label]
            name = PORTRAIT_LABELS[label]
            if label in DETAIL_PARENTS:
                name = f"{BASE_LABELS[DETAIL_PARENTS[label]]} · {name}"
            controls.append(self._card([self._text(name, bold=True),
                                        self._text(f"{score} 分 · {PORTRAIT_STATES[state]}", size=14),
                                        self._text(f"更新于 {time_label(stamp)}", size=12)]))
        return controls

    def _review_filter_handler(self, state):
        category = self.current_view
        async def handler(_):
            key = self.current_view
            if key == category and key in REVIEW_FILTERS and state in REVIEW_FILTERS[key] and self.review_filters[key] != state:
                self.review_filters[key] = state
                await self.show_category(key)
        return handler

    def _review_title(self, item):
        if self.current_view == "feedback":
            return FEEDBACK_TYPES.get(item.get("category"), "意见与反馈")
        return "完全封禁申诉" if item.get("mode") == "full" else "聊天封禁申诉"

    def _review_controls(self):
        ft, key, item = self.ft, self.current_view, self.detail_data
        if not item:
            return [self._text("正在读取…" if self.detail_busy else "读取失败，请点击刷新。")]
        controls = [self._text(self._review_title(item), size=21, bold=True),
                    self._text(f"账号 {item.get('phone', '')}"),
                    self._text("提交时间 · " + time_label(item.get("submitted_at") or item.get("created_at")), size=13)]
        if key == "appeals":
            controls += [self._text(APPEAL_STATES.get(item.get("status"), "未知状态")),
                         self._card([self._text("封禁原因", bold=True), self._text(item.get("ban_reason") or "未填写"),
                                     self._text("申诉理由", bold=True), self._text(item.get("reason") or "未填写")])]
            if item.get("decision_reason"):
                controls.append(self._card([self._text("审核理由", bold=True), self._text(item["decision_reason"])]))
            if item.get("reviewed_at"):
                controls.append(self._text("审核时间 · " + time_label(item["reviewed_at"]), size=13))
            if item.get("status") == "pending":
                controls.extend(self._review_button(label, action)
                                for label, action in (("同意", "appeal.approve"), ("不同意", "appeal.reject")))
            return controls
        controls += [self._text(REVIEW_FILTERS["feedback"].get(item.get("status"), "未知状态")),
                     self._card([self._text("反馈内容", bold=True), self._text(item.get("content") or "")])]
        for index in range(min(3, max(0, int(item.get("image_count") or 0)))):
            controls.append(ft.OutlinedButton(f"查看图片 {index + 1}", on_click=self._asset_handler(index)))
        if item.get("_image") is not None:
            controls.append(ft.InteractiveViewer(content=ft.Image(src=item["_image"], fit=ft.BoxFit.CONTAIN,
                                                                 height=350), max_scale=5))
        if item.get("category") == "bug":
            controls.append(ft.OutlinedButton("复制日志", disabled=not item.get("has_diagnostics"),
                                              on_click=self._asset_handler(None)))
        if item.get("resolution"):
            controls.append(self._card([self._text("处理说明", bold=True), self._text(item["resolution"])]))
        if item.get("status") == "new":
            controls.append(self._review_button("受理", "feedback.accept"))
        elif item.get("status") == "pending":
            controls.append(self._review_button("已解决", "feedback.resolve"))
        return controls

    def _review_button(self, label, action):
        stamp = self.context.capture()
        async def handler(_):
            if self.context.accepts(stamp):
                await self.open_manage(action_id=action)
        return self.ft.FilledButton(label, on_click=handler)

    def _asset_handler(self, index):
        # 图片和诊断由用户点击单独读取，票据去重并绑定所选反馈，晚到附件不能挂到另一条反馈。
        stamp = self.context.capture()
        async def handler(_):
            if (not self.context.accepts(stamp) or self.level != "detail"
                    or self.current_view != "feedback" or not self.selected):
                return
            if self._asset_ticket == stamp:
                return
            self._asset_ticket = stamp
            prefix = "sections/feedback/" + quote(str(self.selected["id"]), safe="") + "/"
            client = self.client
            result = {}
            try:
                suffix = "diagnostics" if index is None else f"images/{index}"
                ok = await self._request(lambda: client.get(prefix + suffix), result.update, scope=stamp)
                if not ok or not self.context.accepts(stamp):
                    return
                if index is None:
                    log = result.get("diagnostics")
                    if not isinstance(log, str) or not log or len(log.encode("utf-8")) > 65536:
                        raise ValueError
                    if self._clipboard is None:
                        self._clipboard = self.ft.Clipboard()
                    await self._clipboard.set(log)
                    if self.context.accepts(stamp):
                        self._status("日志已复制。")
                else:
                    encoded = result.get("image")
                    if not isinstance(encoded, str) or not 0 < len(encoded) <= 2_796_204:
                        raise ValueError
                    self.detail_data["_image"] = base64.b64decode(encoded, validate=True)
                    self._status(f"已打开图片 {index + 1}。")
            except Exception:
                if self.context.accepts(stamp):
                    self._status("日志未能复制。" if index is None else "图片无法显示。", error=True)
            finally:
                if self._asset_ticket == stamp:
                    self._asset_ticket = None
                if self.context.accepts(stamp):
                    self._render()
        return handler

    def _category_handler(self, key):
        async def handler(event):
            await self.show_category(key)
        return handler

    def _item_handler(self, item):
        scope = (self.context.session, self.context.view, None)
        async def handler(event):
            if self.context.accepts(scope):
                await self.select_item(item)
        return handler

    def _can_manage(self):
        if not self.connected or self.level == "portrait" or self.current_view in {"overview", "more", "audit"}:
            return False
        if self.current_view == "oxygen_posts":
            return self.level in {"directory", "manage", "form"} or (
                self.level == "detail" and bool(self.detail_data) and not self.detail_data.get("hidden"))
        if self.current_view in REVIEW_FILTERS:
            return self.level in {"manage", "form"} or (
                self.level == "detail" and self.detail_data.get("status") in
                ({"pending"} if self.current_view == "appeals" else {"new", "pending"}))
        return self.current_view not in {"users", "rooms", "groups"} or self.level != "directory"

    def _target_description(self):
        target = self.manage_target
        item = (self.manage_origin or {}).get("selected") or {}
        if not target:
            return self.TITLES[self.current_view]
        if item.get("id") != target:
            item = next((row for row in self.directory.items if target in (row.get("id"), row.get("editor_target"))), {})
        if self.current_view in REVIEW_FILTERS:
            title = self._review_title(item) + (" · 账号 " + str(item["phone"]) if item.get("phone") else "")
        else:
            title = item.get("nickname") or item.get("title") or item.get("name") or self.TITLES[self.current_view]
            if self.current_view == "users":
                title += f"（账号 {target}）"
            elif self.current_view == "groups" and item.get("number"):
                title += f"（群号 {item['number']}）"
        return f"操作对象：{title}"

    def _manage_handler(self, target):
        async def handler(event):
            await self.open_manage(target_id=str(target))
        return handler

    def _form_handler(self, form):
        async def handler(event):
            self.choose_form(form)
        return handler

    async def open_manage(self, event=None, *, target_id=None, action_id=None):
        # 保存返回位置，再向服务端取可用表单与 revision；按钮可见性不能替代服务端权限判断。
        if not self.connected or getattr(self, "write_busy", False) or not self._can_manage():
            return
        if self.level not in {"manage", "form"}:
            # The return snapshot needs text and cursors, not a decoded screenshot.
            self.detail_data.pop("_image", None)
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
            if action_id:
                form = next((entry for entry in forms if entry.get("id") == action_id), None)
                if form is not None:
                    self.choose_form(form)
                else:
                    self._status("此项状态已变更，请刷新详情。", error=True)
        await self._request(lambda: client.get("manage/" + section, target_id=target), ready)

    def choose_form(self, form):
        # 控件仅呈现服务端字段协议；密码永不预填，新表单重新分配提交身份与临时上传映射。
        if self.write_busy:
            return
        ft = self.ft
        # Keep the single previewed draft page on the open form only. Closing it
        # releases the bytes; the reusable forms list contains metadata only.
        self.form, self.form_inputs, self.form_files = dict(form), {}, {}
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

    def _feature_switch_screen(self, form, submit):
        # 字段由服务端下发。OXYGEN_SWITCH_GROUPS 调整归类，FEATURE_SWITCH_COVERAGE
        # 解释联动范围。新增可独立保存的开关应从 jimi_feature_flags.FEATURE_SPECS
        # 开始，单改这里无法产生服务器字段。
        ft = self.ft
        groups = {}
        for field in form.get("fields", []):
            name = field["name"]
            group = OXYGEN_SWITCH_GROUPS.get(name) or field.get("group") or "其他功能"
            control = self.form_inputs[name]
            control.disabled = self.write_busy
            row = control
            if field.get("type") == "boolean" and (description := FEATURE_SWITCH_COVERAGE.get(name)):
                row = ft.Column([control, ft.Text(description, size=12, color="#657285")], spacing=0)
            groups.setdefault(group, []).append(row)
        return [
            self._card([
                self._text(form.get("title") or "手机功能开关", size=21, bold=True),
                self._text("提交后，用户下次进入 JIMI 并成功同步时生效。", size=13),
            ]),
            *(self._card([self._text(group, size=16, bold=True), *controls])
              for group, controls in groups.items()),
            self._card([submit]),
        ]

    def _form_screen(self):
        ft = self.ft
        form = self.form or {}
        submit = ft.FilledButton("正在执行…" if self.write_busy else "确认提交",
                                 disabled=self.write_busy, on_click=self.submit_form)
        if form.get("id") == "feature_flags.save":
            return self._feature_switch_screen(form, submit)
        fields = [self._text(form.get("title") or "管理操作", size=21, bold=True),
                  self._text(self._target_description())]
        group = None
        for field in form.get("fields", []):
            if field.get("group") and field["group"] != group:
                group = field["group"]
                fields.append(self._text(group, bold=True))
            name = field["name"]
            if field.get("type") == "file":
                async def pick(event, selected=field):
                    await self.pick_form_file(selected)
                fields.extend([self._text(field.get("label") or name), self.form_inputs[name],
                               ft.OutlinedButton("选择封面" if field.get("purpose") == "function_cover" else "选择文件",
                                                 on_click=pick, disabled=self.write_busy)])
                selected = self.form_files.get(name)
                if field.get("purpose") == "function_cover" and selected and selected.get("local_path"):
                    fields.append(ft.Image(src=selected["local_path"], width=96, height=96,
                                           fit=ft.BoxFit.COVER, border_radius=12))
            else:
                control = self.form_inputs[name]
                control.disabled = self.write_busy
                fields.append(control)
                identifier = field.get("preview_id")
                if (form.get("id") in {"policy.draft", "policy.publish"} and name in {"agreement", "privacy"}
                        and isinstance(identifier, str) and re.fullmatch(r"[0-9a-f]{64}", identifier)):
                    fields.extend(self._draft_preview_controls(form, name, identifier))
        if self.upload_progress is not None:
            sent, total = self.upload_progress
            self._upload_controls = (
                ft.ProgressBar(value=sent / total if total else None),
                ft.Text(f"{sent / 1048576:.1f} MB / {total / 1048576:.1f} MB"),
            )
            fields.extend(self._upload_controls)
        if self.job:
            fields.append(self._text(self.job.get("msg") or "服务端正在处理，请等待结果…"))
        fields.append(submit)
        return [self._card(fields)]

    def _draft_preview_controls(self, form, kind, identifier):
        ft = self.ft
        disabled = self.write_busy or bool(form.get("_preview_busy"))

        def open_page(page):
            async def select(_):
                if self.form is not form or self.level != "form" or self.write_busy or form.get("_preview_busy"):
                    return
                if page == 0:
                    form.pop("_preview", None)
                    self._render()
                    return
                client = self.client
                form["_preview_busy"] = True
                def read():
                    reply = client.get(f"manage/policies/draft/{kind}/{identifier}/{page}")
                    total, encoded = reply.get("pages"), reply.get("image")
                    if (type(total) is not int or not page <= total <= 60 or not isinstance(encoded, str)
                            or not 0 < len(encoded) <= 2_796_204):
                        raise RemoteError("无法读取草稿预览。")
                    return kind, page, total, base64.b64decode(encoded, validate=True)
                def ready(preview):
                    if self.form is form:
                        form["_preview"] = preview
                try:
                    await self._request(read, ready)
                finally:
                    form.pop("_preview_busy", None)
                    if not self.closed and self.form is form:
                        self._render()
            return select

        preview = form.get("_preview")
        if not preview or preview[0] != kind:
            return [ft.OutlinedButton("预览草稿排版", on_click=open_page(1), disabled=disabled)]
        _, page, total, image = preview
        return [ft.Row(wrap=True, controls=[
            ft.TextButton("上一页", on_click=open_page(page - 1), disabled=disabled or page <= 1),
            self._text(f"{page} / {total}"),
            ft.TextButton("下一页", on_click=open_page(page + 1), disabled=disabled or page >= total),
            ft.TextButton("收起预览", on_click=open_page(0), disabled=disabled)]), self._policy_image(image)]

    async def pick_form_file(self, field):
        # 大文件只保存本地路径待分块上传，小图片才读入内存；选择器返回后需核对表单仍是同一份。
        import asyncio
        if self.write_busy or self._picking_file:
            return
        self._picking_file = True
        stamp, form = self.context.capture(), self.form
        try:
            if self._file_picker is None:
                self._file_picker = self.ft.FilePicker()
            picker_options = {}
            if field.get("purpose") == "policy_word":
                picker_options = {"file_type": self.ft.FilePickerFileType.CUSTOM,
                                  "allowed_extensions": ["docx", "doc"]}
            result = await self._file_picker.pick_files(allow_multiple=False, with_data=False, **picker_options)
            if not result or not self.context.accepts(stamp) or self.form is not form:
                return
            selected = result[0]
            maximum = int(field.get("max_bytes") or 2 * 1024 * 1024)
            if selected.size <= 0 or selected.size > maximum:
                raise RemoteError(f"文件不能为空，且不能超过 {maximum / 1048576:g} MB。")
            if field.get("purpose") == "function" and Path(selected.name).suffix.lower() != ".zip":
                raise RemoteError("请选择功能 ZIP 文件。")
            if field.get("purpose") == "policy_word" and Path(selected.name).suffix.lower() not in {".docx", ".doc"}:
                raise RemoteError("请选择 DOCX 或 DOC 格式的 Word 文档。")
            if field.get("purpose") == "function_cover" and Path(selected.name).suffix.lower() not in {
                    ".png", ".jpg", ".jpeg", ".webp", ".gif"}:
                raise RemoteError("请选择 PNG、JPG、WebP 或 GIF 封面图片。")
            if field.get("upload"):
                if not selected.path:
                    raise RemoteError("无法读取所选文件，请重新选择手机本地文件。")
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
            if not self.closed and self.context.accepts(stamp) and self.form is form:
                self._status(str(exc) if isinstance(exc, RemoteError) else "文件读取失败，请重新选择。", error=True)
                self._render()
        finally:
            self._picking_file = False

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
        # 破坏性动作显示对象确认；确认回调仍核对上下文，防止弹窗期间页面切换后误提交。
        if self.write_busy or self.form is None:
            return
        try:
            values = self.collect_form_values()
        except RemoteError as exc:
            self._status(str(exc), error=True)
            self._render()
            return
        if self.form.get("destructive"):
            ft, stamp, form = self.ft, self.context.capture(), self.form
            async def confirm(event):
                self.page.pop_dialog()
                if self.context.accepts(stamp) and self.form is form:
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
        # 相同输入保留 request_id 供服务端去重；上传进度由线程安全调度回 UI，后台发布只轮询任务。
        # 服务端任务可能在断连后继续，通信失败不能被解释成业务已经取消或安全重试。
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
        uploads = dict(self._submission_uploads)
        expired_uploads = set()
        self.write_busy, self.upload_progress, self.job = True, None, None
        self._status("正在提交管理操作…")
        loop, outcome = asyncio.get_running_loop(), {}
        last_progress = 0.0
        def progress(sent, total):
            nonlocal last_progress
            now = time.monotonic()
            if sent != total and now - last_progress < 0.2:
                return
            last_progress = now
            loop.call_soon_threadsafe(self._set_upload_progress, sent, total, stamp)
        def perform():
            # values 保留手机端的选取结果，用于判断是否还在重试同一次提交。
            # wire_values 才是动作请求，文件字段在上传后换成服务端分配的编号。
            # 例如小功能包、封面分开上传，后者失败时前者的编号还可复用。
            wire_values = dict(values)
            for definition in form.get("fields", []):
                name = definition["name"]
                file = wire_values.get(name)
                if definition.get("upload") and isinstance(file, dict):
                    identifier = uploads.get(name)
                    if not identifier:
                        purpose = definition.get("purpose")
                        options = {"purpose": purpose} if purpose else {}
                        if purpose == "policy_word":
                            options["document_name"] = file["name"]
                        identifier = client.upload_file(file["local_path"], progress=progress,
                            cancelled=lambda: self.closed or not self.context.accepts(stamp), **options)
                        uploads[name] = identifier
                        loop.call_soon_threadsafe(self._remember_upload, name, identifier, stamp)
                    wire_values[name] = identifier
            if self.closed or not self.context.accepts(stamp):
                raise RemoteError("操作已取消。")
            try:
                return client.post("actions/" + str(form["id"]),
                    {"request_id": request_id, "confirmed": confirmed, "target_id": target,
                     "revision": revision, "values": wire_values})
            except RemoteError as failure:
                if failure.code == "UPLOAD_NOT_FOUND":
                    if len(uploads) == 1:
                        expired_uploads.update(uploads)
                    else:
                        # A multi-file form may still have valid uploads. Only replace confirmed expirations.
                        for name, identifier in uploads.items():
                            if self.closed or not self.context.accepts(stamp):
                                break
                            try:
                                client.get("uploads/" + identifier)
                            except RemoteError as status:
                                if status.code == "UPLOAD_NOT_FOUND":
                                    expired_uploads.add(name)
                raise
        try:
            ok = await self._request(perform, lambda reply: outcome.update(reply))
            if not ok:
                if expired_uploads and self.context.accepts(stamp) and self.form is form:
                    for name in expired_uploads:
                        self._submission_uploads.pop(name, None)
                    # The server remembers definitive errors by request ID. A changed ticket requires a fresh ID.
                    self._submission_id = uuid.uuid4().hex
                return
            if outcome.get("job"):
                self.job = outcome["job"]
                job_id = self.job["id"]
                # The write indicator stays visible for the entire job. Polling
                # must not rebuild the same form twice a second.
                self._status("服务端正在处理，请等待结果…")
                self._render()
                deadline = time.monotonic() + 30 * 60
                while self.context.accepts(stamp) and not self.closed:
                    if time.monotonic() >= deadline:
                        raise RemoteError("发布仍在服务端处理。请刷新更新状态确认结果。")
                    await asyncio.sleep(1)
                    if not self.context.accepts(stamp) or self.closed:
                        return
                    reply = {}
                    success = await self._request(lambda: client.get("manage/jobs/" + str(job_id)),
                                                  reply.update, scope=stamp, background=True)
                    if not success:
                        return
                    state = (reply.get("job") or {}).get("state")
                    if state == "error":
                        # A terminal job consumed its uploads and its request ID.
                        # Keep these only when delivery or job status is uncertain.
                        self._submission_id = self._submission_fingerprint = None
                        self._submission_uploads = {}
                        raise RemoteError(str(reply["job"].get("msg") or "发布失败，请检查服务端。"))
                    if state == "done":
                        outcome["msg"] = str(reply["job"].get("msg") or "发布完成。")
                        break
                else:
                    return
            message = str(outcome.get("msg") or "操作已完成。")
            if self.context.accepts(stamp):
                self.form_inputs, self.form_files, self.form = {}, {}, None
                if section in REVIEW_FILTERS and getattr(self, "_review_wake", None):
                    self._review_wake.set()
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
            self._status({"function.publish": "正在上传功能与封面…", "policy.import_word": "正在上传 Word 文档…"}
                         .get((self.form or {}).get("id"), "正在上传更新文件…"))
            if self._upload_controls is None:
                self._render()
            else:
                bar, label = self._upload_controls
                bar.value = sent / total if total else None
                label.value = f"{sent / 1048576:.1f} MB / {total / 1048576:.1f} MB"
                self.page.update(bar, label)

    def _remember_upload(self, name, identifier, stamp):
        if not self.closed and self.context.accepts(stamp):
            self._submission_uploads[name] = identifier

    async def _request(self, action, success, *, scope=None, done=None, paging=None, background=False):
        # 队列和工作并发均有上限；线程结束不代表页面仍有效，先验代次再回写数据/错误/忙碌状态。
        import asyncio
        if self.pending >= 3:
            self._status("正在完成前面的读取，请稍后再试。", error=True)
            if done:
                done()
            self._render()
            return False
        stamp = self.context.capture() if scope is None else scope
        client = self.client
        self.pending += 1
        result, error = None, None
        try:
            if not background:
                self._render_read_start(paging)
            async with self._workers:
                if self.context.accepts(stamp) and not self.closed:
                    result = await asyncio.to_thread(action)
        except Exception as exc:
            error = exc
        finally:
            self.pending -= 1
        # 旧页面的失败也可能说明整个会话已经失效。先交给针对原 client 的处理函数，
        # 再按页面代次过滤普通结果。反过来会让切页时收到的会话失效信号被丢弃。
        if isinstance(error, RemoteError) and error.status_code == 401 and error.code == "ADMIN_UNAUTHORIZED":
            await self._expire_session(client)
            return False
        if isinstance(error, RemoteError) and error.code == DIRECT_ROUTE_LOST:
            await self._reconnect_on_fallback(client, str(error))
            return False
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
        if not background:
            self._render()
        return True

    async def _fetch_server_identity(self):
        import asyncio
        from jimi_remote_transport import SecureAdminTransport, TransportError
        await self._server_route.prepare()
        url = self._server_route.url
        try:
            return await asyncio.to_thread(SecureAdminTransport.fetch_identity, url)
        except TransportError as exc:
            if (exc.code == "CONNECTION_ERROR" or exc.status_code in GATEWAY_ERRORS) and self._server_route.fallback(url):
                return await asyncio.to_thread(SecureAdminTransport.fetch_identity, self._server_route.url)
            raise

    def _secure_transport(self, certificate):
        from jimi_remote_transport import SecureAdminTransport
        return SecureAdminTransport(self._server_route.url, certificate, route=self._server_route)

    async def _reconnect_on_fallback(self, client, message=""):
        if client is None or self.client is not client or self.closed or self.manually_locked:
            return
        session = self.context.session + 1
        await self._end_session()
        if self.context.session != session or self.closed or self.manually_locked or self.connected:
            return
        await self.connect()
        if self.connected:
            self._status("已切换到樱花线路。" + message, error=bool(message))
            self._render()

    async def _verified_certificate(self):
        # 只缓存已验证的公开证书和共享中的查询任务；证书缓存不是设备令牌，也不能跳过 TLS 握手。
        """Share an in-flight lookup with the login button. Cache only its verified public certificate."""
        import asyncio
        task = self._identity_task
        if task is None or (task.done() and time.monotonic() >= self._identity_until):
            task = asyncio.create_task(self._fetch_server_identity())
            self._identity_task = task
            self._identity_until = time.monotonic() + 60
        try:
            identity = await asyncio.shield(task)
            certificate = identity.get("certificate")
            if not isinstance(certificate, str) or not certificate:
                raise RemoteError("无法验证服务器身份。")
            return certificate
        except Exception:
            if self._identity_task is task:
                self._identity_task = None
            raise

    async def prepare_server(self):
        import asyncio
        if self.closed or self.login_busy or self.connected:
            return
        stamp = self.context.capture()
        if self.lock_pref is not None:
            try:
                locked = await asyncio.wait_for(self.lock_pref.get("remote.device.locked"), 5)
                if self.context.accepts(stamp):
                    self.manually_locked = self.manually_locked or locked is True
            except Exception:
                self.manually_locked = True
        if not self.context.accepts(stamp) or self.closed:
            return
        if self.manually_locked:
            self._status("上次管理会话已结束。")
            self._render()
            return
        await self.connect()

    async def _device_identity(self):
        try:
            if self.device_key is None:
                from jimi_device_key import JimiDeviceKey
                # Flet mounts Service instances in the current page's registry.
                self.device_key = JimiDeviceKey()
            identity = await self.device_key.identity()
            if not all(isinstance(identity.get(k), str) and identity[k].strip() for k in ("name", "public_key")):
                raise ValueError
            return identity
        except Exception:
            raise RemoteError("无法访问设备安全密钥。请使用安装在安卓手机上的 JIMI Remote Control。") from None

    async def connect(self, event=None):
        await self._authorize()

    async def submit_code(self, event=None):
        if self.login_stage != "pair" or self.login_busy:
            return
        code = (self.pairing_code.value or "").strip()
        if not re.fullmatch(r"[0-9]{6}", code):
            self._status("请输入服务端生成的六位数字配对码。", error=True)
            self._render()
            return
        self.pairing_code.value = ""
        await self._authorize(code)

    async def _cancel_claim(self, certificate, claim):
        import asyncio
        transport = self._secure_transport(certificate)
        try:
            result = await asyncio.to_thread(transport.request, "POST", "auth/device/cancel",
                                             values={k: claim[k] for k in ("request_id", "poll_token")})
            return result.get("state")
        except Exception:
            return None  # A pending request also expires on the server.
        finally:
            transport.close()

    async def cancel_pairing(self, event=None):
        claim = self.pairing
        self.context.change_session()
        stamp = self.context.capture()
        self.pairing, self.login_busy, self.login_stage = None, False, "pair"
        self._status("已停止等待配对。")
        self._render()
        if claim:
            state = await self._cancel_claim(claim["certificate"], claim)
            if self.context.accepts(stamp) and not self.closed:
                if state == "approved":
                    self.login_stage = "checking"
                    self._status("管理员已批准配对。可点击连接服务器，或在服务端解绑。")
                elif state in ("rejected", "expired"):
                    self._status("配对申请已取消或失效。")
                else:
                    self._status("本机已停止等待，请在服务端核实配对申请。")
                self._render()

    async def _await_approval(self, stamp, transport, certificate, code, identity):
        # 申请只提交一次；等待期间可重建轮询通道，凭请求 ID+轮询票据查询，不再次消费一次性码。
        import asyncio
        from jimi_remote_transport import TransportError
        result = await asyncio.to_thread(transport.request, "POST", "auth/device/claim",
                                         values={"code": code, "device_name": identity["name"],
                                                 "public_key": identity["public_key"]})
        claim = {key: result[key] for key in ("request_id", "poll_token", "expires_at", "comparison_code")}
        if not re.fullmatch(r"[0-9]{6}", str(claim["comparison_code"])):
            raise RemoteError("服务端未返回有效核对码。")
        claim["certificate"] = certificate
        claim["nickname"] = str(result.get("nickname") or "")
        if not self.context.accepts(stamp) or self.closed:
            await self._cancel_claim(certificate, claim)
            return False
        self.pairing, self.login_stage = claim, "waiting"
        self._status("等待服务端管理员批准…")
        self._render()
        poll = transport
        try:
            while self.context.accepts(stamp) and not self.closed:
                if time.time() >= claim["expires_at"]:
                    raise RemoteError("配对申请已过期，请重新获取配对码。")
                await asyncio.sleep(2)
                if not self.context.accepts(stamp) or self.closed:
                    return False
                try:
                    status = await asyncio.to_thread(poll.request, "POST", "auth/device/status",
                                                     values={k: claim[k] for k in ("request_id", "poll_token")})
                except TransportError as exc:
                    if exc.status_code is not None:
                        raise
                    poll.close()
                    poll = self._secure_transport(certificate)
                    continue
                if not self.context.accepts(stamp) or self.closed:
                    return False
                if status.get("state") == "approved":
                    return True
                if status.get("state") != "pending":
                    raise RemoteError("管理员拒绝了本次申请。" if status.get("state") == "rejected" else
                                      "配对申请已失效，请重新获取配对码。")
            return False
        finally:
            if poll is not transport:
                poll.close()
            if self.pairing is claim:
                self.pairing = None
                self.login_stage = "pair"

    async def _authorize(self, code=None):
        # Android 公钥 -> 验证服务器 -> 可选审批 -> 同通道挑战签名 -> 会话；每次 await 后检查取消。
        import asyncio
        from jimi_remote_transport import TransportError
        if self.login_busy or self.closed or self.connected:
            return
        self.context.change_session()
        stamp = self.context.capture()
        self.login_busy = True
        self._status("正在验证设备…")
        self._render()
        # 登录期间由本协程负责关闭通道。adopted 置真后由会话接管，
        # 退出时在 _end_session 清理。中途取消、校验失败等路径统一经过 finally。
        transport, adopted = None, False
        retry_on_fallback = False
        try:
            identity = await self._device_identity()
            if not self.context.accepts(stamp) or self.closed:
                return
            self.device_name = identity["name"]
            certificate = await self._verified_certificate()
            if not self.context.accepts(stamp) or self.closed:
                return
            transport = self._secure_transport(certificate)
            if code:
                if not await self._await_approval(stamp, transport, certificate, code, identity):
                    return
                # 电脑同意仅完成了公钥登记。另建通道验证持钥人，随后无论首次绑定
                # 还是下次启动都走同一段登录逻辑，避免各自维护一套签名格式。
                transport.close()
                transport = self._secure_transport(certificate)
            key = identity["public_key"]
            reply = await asyncio.to_thread(transport.request, "POST", "auth/device/challenge", values={"public_key": key})
            challenge = reply.get("challenge")
            if not isinstance(challenge, str) or not re.fullmatch(r"[a-f0-9]{64}", challenge):
                raise RemoteError("服务端设备验证请求无效。")
            if not self.context.accepts(stamp) or self.closed:
                return
            signature = await self.device_key.sign("JIMI-REMOTE-DEVICE-LOGIN-V1\n" + challenge)
            if not self.context.accepts(stamp) or self.closed:
                return
            result = await asyncio.to_thread(transport.request, "POST", "auth/device/login",
                                             values={"public_key": key, "challenge": challenge, "signature": signature})
            token, principal = result.get("token"), result.get("principal")
            if not isinstance(token, str) or not token or not isinstance(principal, dict):
                raise RemoteError("登录返回信息无效。")
            transport.token = token
            if not self.context.accepts(stamp) or self.closed:
                return
            if self.manually_locked and self.lock_pref is not None:
                await asyncio.wait_for(self.lock_pref.set("remote.device.locked", False), 5)
                if not self.context.accepts(stamp) or self.closed:
                    return
            self.manually_locked = False
            client = AdminClient(self._server_route.url, token, transport=transport)
            self.client, self.connected, self.principal = client, True, principal
            self.review_counts = {}
            self._review_wake = asyncio.Event()
            self._review_task = asyncio.create_task(
                self._watch_review_counts(client, self.context.session, self._review_wake))
            self.current_view, self.level = "overview", "directory"
            self.overview = {}
            adopted = True
            self._status("已登录。")
            self._render()
            def ready(payload):
                self.overview = payload.get("server") or {}
            await self._request(lambda: client.get("status"), ready)
        except Exception as exc:
            if self.context.accepts(stamp) and not self.closed:
                retry_on_fallback = isinstance(exc, TransportError) and exc.code == DIRECT_ROUTE_LOST and not code
                if isinstance(exc, TransportError) and exc.code == "DEVICE_NOT_ENROLLED":
                    self.login_stage = "pair"
                    self._status("请在服务端生成配对码。")
                else:
                    self._identity_task = None
                    self._status(str(exc) if isinstance(exc, (RemoteError, TransportError)) else
                                 "设备验证未完成，请重试。", error=True)
        finally:
            if transport is not None and not adopted:
                await asyncio.to_thread(self._retire_transport, transport)
            if self.context.session == stamp[0] and not self.closed:
                self.login_busy = False
                self._render()
        if retry_on_fallback and self.context.accepts(stamp) and not self.closed:
            await self.connect()

    @staticmethod
    def _retire_transport(transport):
        try:
            if getattr(transport, "token", None):
                transport.request("POST", "auth/logout", values={})
        except Exception:
            pass
        finally:
            transport.close()

    async def confirm_unbind(self, event=None):
        if not self.connected or self.write_busy:
            return
        ft, stamp = self.ft, self.context.capture()
        async def cancel(event):
            self.page.pop_dialog()
        async def next_step(event):
            self.page.pop_dialog()
            if not self.context.accepts(stamp):
                return
            confirm = ft.TextField(label="请输入「解除绑定」", autocorrect=False, enable_suggestions=False)
            async def submit(event):
                if (confirm.value or "").strip() != "解除绑定":
                    confirm.error_text = "请输入完整的「解除绑定」。"
                    self.page.update()
                    return
                self.page.pop_dialog()
                if self.context.accepts(stamp):
                    await self._unbind()
            self.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text("最后确认"), content=confirm,
                actions=[ft.TextButton("取消", on_click=cancel), ft.FilledButton("解除绑定", on_click=submit)]))
        self.page.show_dialog(ft.AlertDialog(modal=True, title=ft.Text("解除本机绑定？"),
            content=ft.Text("本机将失去管理权限。下次使用需由服务端重新配对。"),
            actions=[ft.TextButton("取消", on_click=cancel), ft.FilledButton("继续", on_click=next_step)]))

    async def _unbind(self):
        # 先确认服务端撤销，再清本地私钥；断线时探测绑定状态，不凭“请求失败”猜测已经解绑。
        import asyncio
        from jimi_remote_transport import TransportError
        if self.write_busy or not self.connected:
            return
        client, session = self.client, self.context.session
        def current_session():
            return not self.closed and self.context.session == session

        self.write_busy = True
        self._status("正在解除本机绑定…")
        self._render()
        try:
            try:
                await asyncio.to_thread(client.post, "auth/device/unbind", {})
            except RemoteError as exc:
                if not current_session():
                    return
                if exc.status_code not in (None, 401, 403):
                    raise
                # An administrator might already have revoked this phone. Check
                # its key on a new verified channel before deleting anything.
                identity = await self._device_identity()
                certificate = await self._verified_certificate()
                if not current_session():
                    return
                probe = self._secure_transport(certificate)
                try:
                    try:
                        await asyncio.to_thread(probe.request, "POST", "auth/device/challenge",
                                                values={"public_key": identity["public_key"]})
                    except TransportError as check:
                        if check.code != "DEVICE_NOT_ENROLLED":
                            raise
                    else:
                        raise exc
                finally:
                    probe.close()
            if not current_session():
                return
            # The server has revoked this session. Never attempt logout with a revoked token.
            client.transport.close()
            self.client = None
            session = await self._end_session()
            if not current_session():
                return
            self.manually_locked = False
            self.login_busy = True
            self.login_stage = "pair"
            self._render()
            try:
                await self.device_key.forget()
                if not current_session():
                    return
                if self.lock_pref is not None:
                    await asyncio.wait_for(self.lock_pref.set("remote.device.locked", False), 5)
                if current_session():
                    self._status("本机已解绑。可输入新的六位配对码。")
            except Exception:
                if current_session():
                    self._status("服务端已解除绑定，但本地密钥清理未完成。", error=True)
        except Exception as exc:
            if current_session():
                if isinstance(exc, RemoteError) and exc.code == DIRECT_ROUTE_LOST:
                    await self._reconnect_on_fallback(client, str(exc))
                else:
                    self._status(str(exc) if isinstance(exc, (TransportError, RemoteError)) else
                                 "解绑结果未能确认。请重新连接后核对。", error=True)
        finally:
            if current_session():
                if not self.connected:
                    self.login_busy = False
                self.write_busy = False
                self._render()

    async def disconnect(self, event=None):
        self.manually_locked = True
        await self._end_session(lock=True)

    async def _expire_session(self, client):
        if client is not None and self.client is client and not self.closed:
            await self._end_session(expired=True)

    async def _end_session(self, *, lock=False, expired=False):
        # 先提高会话代次并清除敏感 UI，再尽力退出通道；手动结束标记持久化以阻止下次自动登录。
        import asyncio
        transport = getattr(self.client, "transport", None)
        claim = self.pairing
        self.context.change_session()
        session = self.context.session
        review_task = getattr(self, "_review_task", None)
        if review_task is not None and review_task is not asyncio.current_task():
            review_task.cancel()
        self._review_task = self._review_wake = None
        self._badge_targets = []
        self.review_counts = {}
        self.login_busy, self.principal = False, None
        self.login_stage, self.pairing = "checking", None
        self._identity_task = None
        self.write_busy, self.job, self.upload_progress = False, None, None
        self.forms, self.form_inputs, self.form_files, self.form = [], {}, {}, None
        self._upload_controls = None
        self.manage_origin, self.manage_revision, self.manage_target = None, None, ""
        self._submission_id, self._submission_fingerprint = None, None
        self._submission_uploads = {}
        self.client, self.connected = None, False
        self.selected, self.detail_data, self.overview = None, {}, {}
        self.portrait_data = None
        self.directory, self.detail_page = PageBuffer(), PageBuffer()
        self.list_busy = self.detail_busy = False
        self.query, self.query_input.value = "", ""
        self.pairing_code.value = ""
        self.current_view, self.level = "overview", "directory"
        if expired:
            self._status("管理授权已失效，请重新连接。", error=True)
        else:
            self._status("本次管理会话已结束。" if lock else "已断开连接。")
        self._render()
        if lock and self.lock_pref is not None:
            try:
                await asyncio.wait_for(self.lock_pref.set("remote.device.locked", True), 5)
            except Exception:
                self._status("本次会话已结束，未能保存下次启动时需手动连接的设置。", error=True)
                self._render()
        if transport is not None:
            if expired:
                await asyncio.to_thread(transport.close)
            else:
                await asyncio.to_thread(self._retire_transport, transport)
        if claim:
            await self._cancel_claim(claim["certificate"], claim)
        return session

    async def on_disconnect(self, event=None):
        self.closed = True
        await self._end_session()

    async def on_reconnect(self, event=None):
        if self.closed:
            self.closed = False
            self._render()
            await self.prepare_server()

    async def system_back(self, event):
        if self.connected and (self.level != "directory" or self.current_view in self.MORE):
            await event.control.confirm_pop(False)
            await self.back()
        else:
            await event.control.confirm_pop(True)

    async def navigate(self, event):
        await self.show_category(self.NAV[int(event.control.selected_index)])

    async def show_category(self, key):
        # 导航丢弃失活表单/附件快照并推进页面代次；正在写操作时阻止切页，避免丢失结果确认。
        if not self.connected:
            return
        if getattr(self, "write_busy", False):
            self._status("正在执行管理操作，请等待结果后再切换。")
            self._render()
            return
        self.context.change_view()
        self.current_view, self.level = key, "directory"
        self.selected, self.detail_data = None, {}
        self.portrait_data = None
        self.directory, self.detail_page = PageBuffer(), PageBuffer()
        self.list_busy = self.detail_busy = False
        self.query, self.query_input.value = "", ""
        # Navigation must release inactive form controls, file bytes and detail snapshots.
        self.forms, self.form_inputs, self.form_files, self.form = [], {}, {}, None
        self.manage_origin, self.manage_revision, self.manage_target = None, None, ""
        self._submission_id, self._submission_fingerprint = None, None
        self._submission_uploads = {}
        if key == "more":
            if getattr(self, "_review_wake", None):
                self._review_wake.set()
            self._status("选择一个信息类别后读取。")
            self._render()
        elif key == "overview":
            client = self.client
            self._status("正在更新服务状态…")
            def ready(payload):
                self.overview = payload.get("server") or {}
                self._status("服务状态已更新。")
            await self._request(lambda: client.get("status"), ready)
        elif key == "feature_flags":
            await self.open_manage(action_id="feature_flags.save")
        else:
            await self.load_directory()

    async def refresh(self, event=None):
        if getattr(self, "write_busy", False):
            return
        if self.level in {"manage", "form"}:
            await self.open_manage()
        elif self.level == "portrait":
            await self.open_portrait()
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
        elif self.level == "portrait":
            self.context.change_selection()
            self.level, self.portrait_data, self.detail_busy = "detail", None, False
            self._status("已返回用户详情。")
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
        # 只在显式加载时推进目录游标；目录请求作用域忽略选择代次，详情请求则检查全部三层。
        if not self.connected or self.client is None or self.list_busy or not self.directory.has_more:
            return
        self.list_busy = True
        self._status("正在读取本页目录…")
        client, key, cursor, query = self.client, self.current_view, self.directory.cursor, self.query
        def done():
            self.list_busy = False
        def ready(payload):
            self.directory.apply(payload)
            self._status(f"当前显示 {len(self.directory.items)} 条；详情按点击读取。")
        path = key if key in {"users", "rooms", "groups", "audit"} else "sections/" + key
        params = {"status": self.review_filters[key]} if key in REVIEW_FILTERS else {"q": query}
        await self._request(lambda: client.get(path, cursor=cursor, **params), ready,
                            scope=(self.context.session, self.context.view, None), done=done, paging=self.directory)

    async def restart_detail(self, event=None):
        if self.selected is not None and not self.detail_busy:
            await self.select_item(self.selected)

    async def select_item(self, item):
        if self.current_view == "policies":
            await self.open_policy(item)
            return
        self.context.change_selection()
        self.selected, self.level = item, "detail"
        self.detail_data = {}
        self.portrait_data = None
        self.detail_page = PageBuffer(cursor=None if self.current_view == "rooms" else 0)
        self.detail_busy = False
        await self.load_detail()

    async def load_detail(self, event=None):
        # 用户详情一次读取，聊天用 before 向前翻页，群成员用 cursor 向后翻页，各自维护独立缓冲。
        if not self.connected or self.client is None or self.selected is None or self.detail_busy or not self.detail_page.has_more:
            return
        self.detail_busy = True
        self._status("正在读取选中条目…")
        client, key, cursor = self.client, self.current_view, self.detail_page.cursor
        item_id = quote(str(self.selected["id"]), safe="")
        if key == "users":
            action = lambda: client.get("users/" + item_id)
        elif key in REVIEW_FILTERS or key == "oxygen_posts":
            action = lambda: client.get("sections/" + key + "/" + item_id)
        elif key == "rooms":
            action = lambda: client.get("rooms/" + item_id + "/messages", before=cursor)
        else:
            action = lambda: client.get("groups/" + item_id, cursor=cursor)
        def done():
            self.detail_busy = False
        def ready(payload):
            if key in REVIEW_FILTERS or key == "oxygen_posts":
                item = payload.get("item")
                if not isinstance(item, dict) or str(item.get("id")) != str(self.selected["id"]):
                    raise RemoteError("服务端没有返回所选记录。")
                self.detail_data = item
                self.detail_page.has_more = False
            elif key == "users":
                self.detail_data = payload.get("user") or {}
                self.detail_page.has_more = False
            elif key == "rooms":
                self.detail_page.apply(payload, cursor_key="next_before", prepend=True)
            else:
                self.detail_data = payload.get("group") or {}
                self.detail_page.apply(payload, key="members")
            self._status("读取完成。下一批内容需手动点击加载。")
        await self._request(action, ready, done=done, paging=self.detail_page)

    async def open_portrait(self, event=None):
        # 从详情页选中的 ID 构造请求，portrait_view 会再核对响应的归属。
        # detail_version 与服务端 read_portrait 对应。标签范围扩展时要兼容旧控制端。
        if (not self.connected or self.client is None or self.detail_busy
                or self.current_view != "users" or self.level not in {"detail", "portrait"}):
            return
        identifier = str((self.selected or {}).get("id") or "")
        if not identifier:
            return
        if self.level == "detail":
            self.context.change_selection()
            self.portrait_descending = True
        self.level, self.portrait_data, self.detail_busy = "portrait", None, True
        self._status("正在读取选中用户的画像…")
        client = self.client
        path = "users/" + quote(identifier, safe="") + "/portrait"

        def ready(payload):
            self.portrait_data = portrait_view(payload, identifier)
            self._status("已读取选中用户的画像。")

        def done():
            self.detail_busy = False

        await self._request(lambda: client.get(path, detail_version=1), ready, done=done)

    def _policy_image(self, source):
        ft = self.ft
        return ft.InteractiveViewer(content=ft.Image(src=source, fit=ft.BoxFit.CONTAIN,
            height=max(240, min(720, (getattr(self.page, "height", None) or 720) * .65)),
            error_content=self._text("此页暂时无法显示，请重新打开。")), max_scale=5)

    def _policy_controls(self):
        document = self.detail_data
        metadata = document.get("word_document")
        if (not isinstance(metadata, dict) or not isinstance(metadata.get("id"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", metadata["id"])
                or type(metadata.get("pages")) is not int or not 1 <= metadata["pages"] <= 60):
            return [self._card([self._text(readable({k: v for k, v in document.items() if k != "word_document"}))])]
        ft = self.ft
        total = metadata["pages"]

        def go(page):
            def select(_):
                if self.level == "policy" and self.detail_data is document:
                    self._policy_page = page
                    self._render()
            return select

        page = self._policy_page
        controls = [self._text(document["title"], size=21, bold=True),
                    self._text(str(metadata.get("name") or "Word 文档") + f" · 共 {total} 页")]
        if page:
            controls.append(ft.Row(wrap=True, controls=[
                ft.TextButton("上一页", on_click=go(page - 1), disabled=page <= 1),
                self._text(f"{page} / {total}"), ft.TextButton("下一页", on_click=go(page + 1), disabled=page >= total),
                ft.TextButton("查看文字", on_click=go(0))]))
            url = f"{self.client.server_url}/api/policies/assets/{metadata['id']}/{page}.png"
            controls.append(self._policy_image(url))
        else:
            controls.extend([ft.OutlinedButton("查看 Word 原排版", on_click=go(1)), self._text(document.get("content") or "")])
        return [self._card(controls)]

    async def open_policy(self, item):
        kind = item.get("id") or item.get("kind") if isinstance(item, dict) else item
        if kind not in {"agreement", "privacy"}:
            self._status("这个条目没有可读取的协议正文。", error=True)
            self._render()
            return
        self.context.change_selection()
        self.selected, self.level = item, "policy"
        self._policy_page = 0
        self.detail_data = {"title": "正在读取协议正文…"}
        client = self.client
        def ready(payload):
            self.detail_data = payload.get("document") or {}
            self._status("选中的协议正文已读取。")
        await self._request(lambda: client.get("sections/policies/" + kind), ready)


async def main(page):
    app = RemoteControlApp(page)
    page.run_task(app.prepare_server)


if __name__ == "__main__":
    import flet as ft
    ft.run(main)
