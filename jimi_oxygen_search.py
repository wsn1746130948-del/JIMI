"""Oxygen search, Xiao Jimi conversations and recent threads, scoped to one login."""
import asyncio
from contextlib import nullcontext
from dataclasses import dataclass
import http.client
from itertools import islice
from pathlib import Path
import re
import secrets
import tempfile
from typing import TYPE_CHECKING, TypedDict
import urllib.error
import urllib.request

import flet as ft

from jimi_ai_attachments import MAX_ATTACHMENTS, Attachment, describe_attachment
from jimi_assistant_speech import AssistantSpeech
from jimi_chat_composer import ChatComposer, SearchAIComposer

if TYPE_CHECKING:
    from jimi_local_questions import QuestionHistoryEntry
    from jimi_feed_timeline import FeedPost
    from jimitalk_phone import MobileUI


_PHOTO_ID = r"[1-9][0-9]{0,18}"


@dataclass
class PageChange(ft.Event["OxygenSearchPager"]):
    index: int = 2


@ft.control("JimiOxygenSearch")
class OxygenSearchPager(ft.LayoutControl):
    # target 是目标页，request 每次请求都递增，让原生端区分重复导航和控件重绘。
    search: ft.Control
    assistant: ft.Control
    recent: ft.Control
    assistant_actions: ft.Control | None = None
    allow_history: bool = True
    float_assistant_header: bool = False
    request: int = 0
    target: int = 2
    ink: str = "#222222"
    muted: str = "#808080"
    on_change: ft.EventHandler[PageChange] | None = None


@ft.control("JimiOxygenSuggestion")
class OxygenSuggestionAnchor(ft.LayoutControl):
    # 同一个 token 只在本次点击的推荐条和发送气泡之间共享，不作为会话编号。
    token: str
    text: str = ""
    destination: bool = False
    content: ft.Control | None = None
    tile: str = "#ffffff"
    outline: str = "#808080"
    ink: str = "#222222"
    message: str = "#367ae1"
    message_ink: str = "#ffffff"
    on_select: ft.EventHandler[ft.Event["OxygenSuggestionAnchor"]] | None = None


def _post_context(post: "FeedPost") -> tuple[str, str]:
    kind = post.get("kind")
    if kind == "anime":
        return str(post.get("title") or "").strip()[:200], ""
    text = "\n".join(dict.fromkeys(str(post.get(key) or "").strip() for key in ("title", "text")
                                    if str(post.get(key) or "").strip()))[:2400]
    if kind == "image":
        image = str(post.get("media_url") or "")
        if not re.fullmatch(rf"/api/oxygen/media/{_PHOTO_ID}", image):
            raise ValueError("这张照片暂时无法读取")
        return text or "这张图片", image
    if kind == "video":
        # The installed model accepts photos and documents. Only the supplied
        # description is an input, so never imply that its footage was watched.
        return "视频简介：" + (text or "发布者未填写简介"), ""
    if kind != "text" or not text:
        raise ValueError("没有可转发的内容")
    return text, ""


def _shared_photo(url: str, directory: str | Path) -> Attachment:
    # Feed pictures are transient inputs to AI; no post image or local path is
    # written into the conversation history. Restrict to the server media route.
    request = urllib.request.Request(url, headers={"Accept": "image/*"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
                   "image/gif": ".gif"}.get(response.headers.get_content_type())
            if not ext:
                raise ValueError("帖子图片格式不受支持")
            destination = Path(directory) / ("帖子照片" + ext)
            count = 0
            with destination.open("wb") as file:
                while block := response.read(65536):
                    count += len(block)
                    if count > 8 * 1024 * 1024:
                        raise ValueError("帖子图片超过 8 MB")
                    file.write(block)
    except urllib.error.HTTPError as error:
        error.close()
        if error.code in (404, 410):
            raise ValueError("原帖图片已移除，无法继续读取。") from None
        raise ValueError("暂时无法读取原帖图片，请稍后重试。") from None
    except (OSError, http.client.HTTPException):
        raise ValueError("暂时无法读取原帖图片，请稍后重试。") from None
    return describe_attachment(destination)


class _Answer(TypedDict, total=False):
    answer: str
    search_status: str
    sources: list


@dataclass(frozen=True, slots=True, repr=False)
class _Turn:
    """一次提问的快照。账号决定能否保存，对话序号决定能否更新当前界面。"""

    ticket: int
    record: str
    session: dict
    scope: str
    history: list[dict[str, str]]
    question: str
    row: dict[str, str]
    shared: tuple[str, str] | None
    web: bool
    auto_read: bool
    suggested: bool
    intent: str | None
    profile_context: tuple[object, int] | None
    can_learn: bool

    @property
    def photo(self) -> str:
        return self.shared[1] if self.shared else ""

    def context(self, limit: int) -> list[dict[str, str]]:
        # 转发帖保留首轮引用，截断仅针对模型上下文，不能影响本机历史。
        if self.shared and len(self.history) > limit:
            return self.history[:2] + self.history[-(limit - 2):]
        return self.history


class OxygenSearch:
    def __init__(self, ui: "MobileUI") -> None:
        # 一个控制器可跨多次页面重建。identity 绑定登录，record 标识历史，ticket 区分前台提问。
        self.ui = ui
        self.composer = SearchAIComposer(ui, "oxygen", owner=self)
        self.pager = self.field = self.body = self.history = self.reference = None
        self.quota_notice = None
        self.fallback = self.fallback_title = None
        self.pane, self.busy = 2, False
        self.identity = None
        self.record, self.messages = None, []
        self.shared, self.draft, self.status = None, "", ""
        self.ticket = 0
        self.web_mode = False
        self.message_limit = 40
        self.pending_question = None
        self.message_rows = {}
        self._history_tiles = {}
        self._history_order = None
        self._suggestion_choices = {}
        self._suggestion_destination = None
        self._welcome_active = False
        self._displayed_questions = ()
        self._pending_records = set()
        self._auto_button = self._fallback_actions = None
        self._fallback_assistant_link = self._fallback_search_link = None
        self._read_buttons = {}
        self.speech = AssistantSpeech(ui, on_change=self._speech_changed)

    def _enabled(self) -> bool:
        ui = self.ui
        return ui.oxygen_active and all(ui.feature_enabled(k) for k in ("search", "oxygen_assistant", "ai_search"))

    def _forward_enabled(self) -> bool:
        # 已恢复的转发会话也要检查这两个开关，防止只隐藏入口却仍能追问原帖。
        return self.ui.feature_enabled("oxygen_ai_forward") and self.ui.feature_enabled("oxygen_share")

    def can_type(self) -> bool:
        return self._assistant_visible() and not self.busy

    def _assistant_visible(self) -> bool:
        # 搜索、历史和助手会同时挂载。依赖控件存在与否无法判断当前可见页面。
        ui = self.ui
        return (self.pane == 1 and self.field is not None and self._enabled()
                and not ui._stopped and ui.active_tab == "search" and not ui._secondary_stack
                and ui._background_messages.visible and ui._functions._active is None
                and self.identity == (ui._cache_scope(), id(ui.session)))

    def detach(self) -> None:
        # 同一次登录重建时保留文字草稿；朗读、卡片与原生输入器都绑定旧控件，需要释放。
        if self.field is not None:
            self.draft = str(self.field.value or "")
        self.composer.detach()
        self._auto_button = self._fallback_actions = None
        self._fallback_assistant_link = self._fallback_search_link = None
        self._read_buttons.clear()
        self.speech.reset()
        self.pager = self.field = self.body = self.history = self.reference = None
        self.message_rows.clear()
        self._history_tiles.clear()
        self._history_order = None
        self._suggestion_choices.clear()
        self._suggestion_destination = None
        self.quota_notice = None
        self.fallback = self.fallback_title = None
        self.pane = 2

    # 横滑层从左到右为最近、小基米、搜索。pane 代表当前逻辑页，pager.target/request
    # 向原生端发出一次切换请求。收到原生回报时不能再发同一个请求，否则形成回调循环。
    def _select(self, page: int, *, animate: bool = True) -> None:
        if page not in (0, 1, 2) or (page == 0 and not self._history_enabled()):
            return
        if not animate and page == self.pane:
            # Programmatic navigation already updated the Python controls.
            return
        if self.pane == 1 and page != 1:
            self.speech.reset()
        fresh_thread = (self.pane == 2 and page == 1 and self.record and not self.busy and self.field
                        and not str(self.field.value or "").strip() and not self.composer.attachments)
        if fresh_thread:
            # Re-entering from Search starts a fresh question; earlier threads
            # remain one swipe away under Recent. Switching to history is inert.
            self.record, self.messages, self.shared, self.status, self.web_mode = None, [], None, "", False
            self.message_limit = 40
        # 相邻页面会同时保留在控件树上。切页要同步浮球位置和两套输入器的激活状态，
        # 否则不可见输入器仍可能处理焦点或语音事件。
        self.pane = page
        self.ui._floating_shortcuts.reposition(update=True)
        self.composer.set_active(self.can_type())
        search = getattr(self.ui, "_search_composer", None)
        if search:
            search.set_active(page == 2)
        if self.pager is not None and animate:
            self.pager.target = page
            self.pager.request += 1
            ChatComposer._update(self.pager)
        elif self.fallback is not None:
            for i, control in enumerate(self.fallback.controls):
                control.visible = i == page
            self.fallback_title.value = ("最近", "小基米", "搜索")[page]
            self._fallback_assistant_link.visible = page != 1
            self._fallback_search_link.visible = page != 2
            self._fallback_actions.visible = page == 1
            ChatComposer._update(self._fallback_assistant_link)
            ChatComposer._update(self._fallback_search_link)
            ChatComposer._update(self._fallback_actions)
            ChatComposer._update(self.fallback_title)
            ChatComposer._update(self.fallback)
        if page == 0:
            # Start the navigation with the existing preview before sending
            # the remainder of a long history across the Flet bridge.
            self._paint_history()

    def _history_enabled(self) -> bool:
        return self.ui.feature_enabled("oxygen_ai_history") and self.ui.feature_enabled("history")

    def build(self, search_body: ft.Control) -> ft.Control:
        self.detach()
        if not self._enabled():
            return search_body
        ui = self.ui
        # 同账号重新登录仍是新会话，不能复用之前待回答的问题、草稿或转发引用。
        identity = (ui._cache_scope(), id(ui.session))
        if self.identity != identity:
            self.identity = identity
            self.record, self.messages, self.shared, self.draft, self.status = None, [], None, "", ""
            self.pending_question = None
            self.message_limit = 40
            self.ticket += 1
            self.busy = False
            self.web_mode = False
            self._pending_records.clear()
        self.field = ft.TextField(value=self.draft, hint_text="输入消息", multiline=True, min_lines=1, max_lines=5,
            expand=True, border=ft.InputBorder.NONE, text_size=15, color=ui.palette.text,
            disabled=self.busy)
        composer = self.composer.build(self.field)
        self.body = ft.Container(expand=True)
        self.reference = ft.Container()
        self.quota_notice = ui._build_ai_quota_notice(register=False)
        self.history = ft.ListView(expand=True, spacing=3, padding=ft.Padding(16, 6, 16, ui._primary_navigation_clearance()+10))
        # Keep quota updates in one retained control, above the independently
        # scrolling threads and below the native/fallback Recent title.
        recent = ft.Column(expand=True, spacing=0, controls=[self.quota_notice, self.history])
        self._paint()
        assistant = self._assistant_view(composer)
        actions = self._header_actions()
        if ui._chat_composer.supports_oxygen:
            self.pager = OxygenSearchPager(expand=True, search=search_body, assistant=assistant, recent=recent,
                assistant_actions=actions,
                float_assistant_header=ui._floating_chat_ready,
                ink=ui.palette.text, muted=ui.palette.subtext, allow_history=self._history_enabled(),
                on_change=lambda e: self._select(e.index, animate=False) if e.control is self.pager else None)
            return self.pager
        # A Python-only update on an older APK must never instantiate an unknown
        # native type. Its Flet navigation also works with a mouse in preview.
        self.fallback_title = ft.Text("搜索", size=24, weight=ft.FontWeight.W_700)
        self.fallback = ft.Stack(expand=True, controls=[ft.Container(expand=True, visible=i == 2, content=c)
            for i, c in enumerate((recent, assistant, search_body))])
        def swipe(event) -> None:
            speed = event.primary_velocity or 0
            if abs(speed) >= 80:
                self._select(self.pane - (1 if speed > 0 else -1))
        header = [ft.IconButton(icon=ft.Icons.DRAG_HANDLE_ROUNDED, tooltip="最近对话", on_click=lambda _: self._select(0))] if self._history_enabled() else []
        self._fallback_actions = ft.Container(content=actions, visible=False)
        self._fallback_assistant_link = ft.TextButton("小基米", on_click=lambda _: self._select(1))
        self._fallback_search_link = ft.IconButton(icon=ft.Icons.SEARCH_ROUNDED, tooltip="搜索",
            visible=False, on_click=lambda _: self._select(2))
        header.extend([self.fallback_title, ft.Container(expand=True),
                       self._fallback_assistant_link, self._fallback_search_link,
                       self._fallback_actions])
        return ft.Column(expand=True, spacing=2, controls=[ft.Row(spacing=4, controls=header),
            ft.GestureDetector(expand=True, content=self.fallback, on_horizontal_drag_end=swipe)])

    def _header_actions(self) -> ft.Row:
        # 自动朗读和新对话都只作用于前台助手，横滑时到达的旧点击需要再次确认。
        palette = self.ui.palette
        style = ft.ButtonStyle(bgcolor=palette.card, shape=ft.CircleBorder())
        async def toggle(_) -> None:
            if self._assistant_visible():
                self.speech.toggle_auto()
        async def new(_) -> None:
            if self._assistant_visible():
                self._new_thread()
        self._auto_button = ft.IconButton(style=style, width=42, height=42, padding=0,
            icon_size=22, on_click=toggle)
        self._speech_changed()
        return ft.Row(tight=True, spacing=4, controls=[self._auto_button,
            ft.IconButton(icon=ft.Icons.ADD_ROUNDED, icon_color=palette.text, tooltip="新对话",
                width=42, height=42, padding=0, style=style, on_click=new)])

    def _speech_changed(self) -> None:
        # 顶栏表示自动朗读偏好，各条回答的按钮显示播放进度，两种状态独立更新。
        if self._auto_button is not None:
            active = self.speech.auto_enabled
            button = self._auto_button
            icon = ft.Icons.VOLUME_UP_ROUNDED if active else ft.Icons.VOLUME_OFF_ROUNDED
            if button.icon != icon:
                button.icon = icon
                button.icon_color = "#367AE1" if active else self.ui.palette.subtext
                button.tooltip = "关闭自动朗读" if active else "开启云端自动朗读"
                ChatComposer._update(button)
        for key, button in self._read_buttons.items():
            self._sync_read_button(key, button)

    def _sync_read_button(self, key: str, button: ft.IconButton) -> None:
        state = self.speech.state_for(key)
        icon, hint = {
            "loading": (ft.Icons.HOURGLASS_TOP_ROUNDED, "云端正在生成语音，点按可暂停"),
            "playing": (ft.Icons.PAUSE_ROUNDED, "暂停朗读"),
            "paused": (ft.Icons.PLAY_ARROW_ROUNDED, "继续朗读"),
            "idle": (ft.Icons.VOLUME_UP_OUTLINED, "使用云端语音朗读这条回答"),
        }[state]
        if button.icon != icon or button.tooltip != hint:
            button.icon = icon
            button.icon_color = self.ui.palette.subtext if state == "idle" else "#367AE1"
            button.tooltip = hint
            ChatComposer._update(button)

    def _new_thread(self) -> None:
        # A new foreground conversation owns its own field and playback. A
        # previously submitted turn can still finish in its original history.
        self.ticket += 1
        self.composer.set_active(False)
        self.busy = False
        self.pending_question = self._suggestion_destination = None
        self.record, self.messages, self.shared, self.status, self.draft = None, [], None, "", ""
        self.web_mode = False
        self.message_limit = 40
        self.message_rows.clear()
        self._read_buttons.clear()
        self.speech.reset()
        self.field.disabled = False
        self.field.value = ""
        self.composer.clear_attachments()
        self.body.content = None
        ChatComposer._update(self.field)
        self.composer.set_active(self.can_type())

    def _read_button(self, key: str, text: str) -> ft.IconButton:
        # 重建消息后键值可能相同，还要确认点击来自当前这颗按钮。
        async def toggle(event) -> None:
            if self._assistant_visible() and self._read_buttons.get(key) is event.control:
                self.speech.toggle(key, text)
        button = ft.IconButton(width=40, height=36, padding=0, icon_size=19, on_click=toggle)
        self._sync_read_button(key, button)
        return button

    def _assistant_view(self, composer: ft.Control) -> ft.Control:
        # 无悬浮能力时输入区占用布局高度。原生路径通过首尾留白给标题和输入区让位。
        ui = self.ui
        capsule = ft.Container(padding=ft.Padding(8, 2, 5, 2), border_radius=24,
            bgcolor=ui.palette.card, content=composer)
        bottom = ui._primary_navigation_clearance() + 6
        if not ui._floating_chat_ready:
            return ft.Container(expand=True, padding=ft.Padding(14, 0, 14, bottom),
                content=ft.Column(expand=True, spacing=6, controls=[self.body, self.reference, capsule]))

        from jimi_liquid_ui import floating_chat_type, liquid_surface
        # The inset belongs to the end of the scrollable content. The viewport
        # itself spans the entire page, behind the title, composer and dock.
        tint = ft.Colors.with_opacity(.89, ui.palette.card)
        capsule.bgcolor = tint
        if ui.liquid_ui:
            capsule = liquid_surface(ui, composer, role="chat_chrome", bgcolor=tint,
                padding=capsule.padding, border_radius=24, blur_radius=8, lens_height=7, lens_amount=9)
        self.reference.bgcolor = tint
        self.reference.border_radius = 12
        self.reference.padding = ft.Padding(10, 5, 10, 5)
        # OxygenSearch supplies the title/status-bar inset through MediaQuery.
        # Measure it as scroll padding without placing quota over the messages.
        header = ft.SafeArea(avoid_intrusions_bottom=False,
            content=ft.Container(height=0))
        footer = ft.SafeArea(avoid_intrusions_top=False,
            content=ft.Container(padding=ft.Padding(14, 4, 14, bottom),
                content=ft.Column(tight=True, spacing=4, controls=[self.reference, capsule])))
        return floating_chat_type()(expand=True, content=self.body, header=header, composer=footer,
            horizontal_padding=14, content_top_padding=6, content_bottom_padding=6,
            header_fade_extent=28 if ui._chat_composer.supports_oxygen else 0,
            header_fade_inset=16 if ui._chat_composer.supports_oxygen else 0)

    def _paint(self, *, refresh_history: bool = True,
               welcome_questions: tuple[str, ...] | None = None) -> None:
        if self.body is None:
            return
        ui = self.ui
        visible = self.messages[-self.message_limit:]
        if self.pending_question is not None:
            visible.append(self.pending_question)
        # Newest first keeps offset zero at the composer. Preserve both the
        # viewport and existing rows through the pending/answered transition.
        rows = {}
        buttons = {}
        items = []
        if self.status:
            items.append(ft.Text(self.status, size=13, color=ui.palette.subtext))
        self._suggestion_choices.clear()
        # 界面为了贴底按倒序绘制，播读按钮却需要稳定的会话 ID 与原消息下标。
        # 若直接用可见列表的序号，加载更早消息或新增回复时，正在播放的标记就可能移到别的消息上。
        last_index = max(0, len(self.messages) - self.message_limit) + len(visible) - 1
        for offset, message in enumerate(reversed(visible)):
            entry = self.message_rows.get(id(message))
            key = f"{self.record}:{last_index - offset}"
            if entry is not None and entry[0] is message:
                row = entry[1]
                if key in self._read_buttons:
                    buttons[key] = self._read_buttons[key]
            else:
                row = ui.build_ai_message(message)
                if message.get("role") == "assistant" and message.get("content"):
                    buttons[key] = self._read_button(key, message["content"])
                    row.controls.append(buttons[key])
                # 推荐条和新问题气泡依靠同一个 token 匹配动画起终点。只给实际提交的那条消息
                # 挂上终点，避免连续两次提交相同文本时飞向先前的气泡。
                destination = self._suggestion_destination
                if (destination and destination[0] is message and isinstance(row, ft.Column)
                        and isinstance(row.controls[-1], ft.Container)):
                    row.controls[-1] = OxygenSuggestionAnchor(
                        token=destination[1], destination=True, content=row.controls[-1])
            rows[id(message)] = (message, row)
            items.append(row)
        self.message_rows = rows
        self._read_buttons = buttons
        if len(self.messages) > self.message_limit:
            def older(_) -> None:
                self.message_limit += 40
                self._paint(refresh_history=False)
            items.append(ft.TextButton("查看更早的对话", on_click=older))
        if items:
            if not isinstance(self.body.content, ft.ListView):
                self.body.content = ft.ListView(expand=True, reverse=True, padding=None, spacing=12)
            self.body.content.controls = items
        else:
            self.body.content = self._welcome(welcome_questions)
        self.reference.visible = bool(self.shared and not self.record)
        self.reference.content = (ft.Text("联网 · " + self.shared[0], max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS, color=ui.palette.subtext) if self.shared else None)
        for control in (self.body, self.reference):
            ChatComposer._update(control)
        if refresh_history:
            self._paint_history()

    def _paint_history(self) -> None:
        # 预览只准备前十条，真正切到最近页时再补全。旧列表项复用时 _restore 会重新查记录。
        if self.history is None or not self._history_enabled():
            return
        records = (row for row in self.ui.store.history if row.get("type") == "ai" and row.get("messages"))
        # Keep the first screen ready for the swipe into Recent. Build the rest
        # only when Recent is opened, and reuse tiles when answers arrive.
        rows = list(records if self.pane == 0 else islice(records, 10))
        order = tuple((id(row), str(row.get("query") or "对话")) for row in rows)
        if order == self._history_order:
            return
        tiles = {}
        for key, row in zip(order, rows):
            tile = self._history_tiles.get(key)
            if tile is None:
                tile = ft.ListTile(leading=ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED),
                    title=ft.Text(key[1], max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    on_click=lambda _, r=row: self._restore(r))
            tiles[key] = tile
        self._history_tiles, self._history_order = tiles, order
        self.history.controls = list(tiles.values()) or [ft.Text("暂无对话", color=self.ui.palette.subtext)]
        ChatComposer._update(self.history)

    def set_welcome_active(self, active: bool) -> None:
        # 输入器激活的边沿才开始新一轮推荐，同一轮的局部刷新不能反复推进访问次数。
        if self._welcome_active == active:
            return
        self._welcome_active = active
        self._displayed_questions = ()
        if active and not self.messages and self.pending_question is None and not self.shared:
            from jimi_personalization import begin_suggestion_visit
            begin_suggestion_visit(self.ui, "assistant")
            self.refresh_welcome()

    def refresh_welcome(self) -> None:
        # 推荐可能晚于输入、选取附件或切页返回。先核对当前状态，避免干扰已开始的对话。
        if (not self._welcome_active or not self.can_type() or self.body is None or self.messages or self.pending_question
                or self.status or self.shared or self.field is None or str(self.field.value or "").strip()
                or self.composer.attachments):
            return
        from jimi_personalization import remember_suggestions, suggestions
        questions = suggestions(self.ui, "assistant")[:3]
        if (self.body.content is None or isinstance(self.body.content, ft.ListView)
                or tuple(self._suggestion_choices.values()) != tuple(questions)):
            self._paint(refresh_history=False, welcome_questions=questions)
        # Only the three actual buttons count, and only once for this visible slate.
        visible = tuple(self._suggestion_choices.values())
        if visible != self._displayed_questions and self.body.parent is not None:
            self._displayed_questions = visible
            if visible:
                remember_suggestions(self.ui, "assistant", visible)

    def _welcome(self, questions: tuple[str, ...] | None = None) -> ft.Container:
        # None 才按需取候选，调用方显式传空元组时应当只展示欢迎语。
        from jimi_personalization import suggestions

        ui = self.ui
        title = ft.Text("有什么我能帮你的吗？", size=24, weight=ft.FontWeight.W_600,
            color=ui.palette.text)
        controls = []
        native = getattr(ui._chat_composer, "supports_suggestion_flight", False)
        if not self.shared and self.pane == 1:
            for question in (suggestions(ui, "assistant")[:3] if questions is None else questions):
                token = secrets.token_hex(8)
                self._suggestion_choices[token] = question

                def select(_, token: str = token) -> None:
                    ui.page.run_task(self._send_suggestion, token, native)

                if native:
                    row = OxygenSuggestionAnchor(token=token, text=question, tile=ui.palette.card,
                        outline=ui.palette.border, ink=ui.palette.text, message=ui.palette.accent,
                        message_ink=ui.palette.on_accent, on_select=select)
                else:
                    row = ft.Container(content=ft.Text(question, size=14, max_lines=2,
                        overflow=ft.TextOverflow.ELLIPSIS, color=ui.palette.text),
                        padding=13, border_radius=10, bgcolor=ui.palette.card,
                        border=ft.Border.all(1, ui.palette.border), on_click=select)
                controls.append(row)
        return ft.Container(expand=True, alignment=ft.Alignment.CENTER,
            content=ft.Column(tight=True, spacing=8, horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                controls=[ft.Container(alignment=ft.Alignment.CENTER, padding=ft.Padding(0, 0, 0, 8),
                    content=title), *controls]) if controls else title)

    async def _send_suggestion(self, token: str, native: bool) -> None:
        # 控件重绘会清空 token 表；晚到的点击不能顶替手写草稿或触发第二次提交。
        from jimi_personalization import basic_enabled, consent

        if not self.can_type() or self.messages or self.status or self.shared:
            return
        question = self._suggestion_choices.get(token)
        if (question is None or str(self.field.value or "").strip() or self.composer.attachments
                or not (basic_enabled(self.ui) or consent(self.ui) is True)):
            return
        from jimi_reco_mobile import selected
        selected(self.ui, "assistant", question)
        self.field.value = question
        await self.send(suggestion_token=token if native else None, from_suggestion=True)

    def refresh_quota(self, state: dict[str, object] | None) -> None:
        # 心跳返回时只更新额度控件，保留历史列表的滚动位置。
        if self.quota_notice is None or self.identity != (self.ui._cache_scope(), id(self.ui.session)):
            return
        fresh = self.ui._build_ai_quota_notice(register=False, state=state)
        notice = self.quota_notice
        if (fresh.visible, fresh.content.value) != (notice.visible, notice.content.value):
            notice.visible, notice.content = fresh.visible, fresh.content
            ChatComposer._update(notice)

    def _restore(self, row: "QuestionHistoryEntry") -> None:
        if self.busy or not self._enabled() or not self._history_enabled():
            return
        # A stale Recent tile must never supply another account's media ID.
        record_id = row.get("id")
        if not record_id or self.identity != (self.ui._cache_scope(), id(self.ui.session)):
            return
        # 最近列表中的控件可能跨刷新复用。点击时以 ID 从当前存储重新取会话，
        # 优先使用最新回复和附件标识，已经删除的记录不能靠旧卡片恢复。
        row = next((item for item in self.ui.store.history if item.get("id") == record_id), None)
        if row is None:
            return
        if record_id in self._pending_records:
            self.ui.show_snack("这段对话的回答还在生成，请稍后查看", neutral=True)
            return
        if self.record != row.get("id"):
            self.speech.reset()
            self.body.content = None
            self.message_rows.clear()
        self.record = row.get("id")
        self.message_limit = 40
        self.web_mode = row.get("oxygen_web") is True
        self.messages = list(row.get("messages") or [])
        self.shared = None
        if self.web_mode:
            photo_id = row.get("oxygen_photo_id", "")
            photo = f"/api/oxygen/media/{photo_id}" if isinstance(photo_id, str) and re.fullmatch(_PHOTO_ID, photo_id) else ""
            self.shared = (str(row.get("query") or "")[:2400], photo)
        self.status, self.field.value = "", ""
        self.composer.clear_attachments()
        ChatComposer._update(self.field)
        self._paint()
        self.pane = 0
        self._select(1)

    def begin_share(self, post: "FeedPost") -> bool:
        # 先确认原帖类型、分享开关和附件权限，校验失败时保留正在编辑的会话。
        if not self._enabled() or not self._forward_enabled():
            return False
        if self.busy:
            self.ui.show_snack("请等待当前回答完成", neutral=True)
            return False
        try:
            text, image = _post_context(post)
            if not text:
                raise ValueError("此帖子没有可转发的内容")
            if image and not self.ui._plus_quota_state().get("is_plus"):
                raise ValueError("这个功能涉及到图片，仅限 Plus 用户使用")
            return not image or self.composer.attachment_allowed()
        except ValueError as error:
            self.ui.show_snack(str(error), neutral=True)
            return False

    def open_shared(self, post: "FeedPost") -> None:
        # 首问会附带帖子上下文；先保存引用，等用户真正发送时再下载图片。
        if self.field is None or not self.begin_share(post):
            return
        self.speech.reset()
        self.shared = _post_context(post)
        self.message_limit = 40
        self.web_mode = True
        self.messages, self.record, self.status, self.field.value = [], None, "", ""
        self.composer.clear_attachments()
        ChatComposer._update(self.field)
        self._paint()
        self._select(1)

    async def _reveal_question(self, viewport: ft.ListView, ticket: int) -> None:
        # 消息列表倒序显示，偏移为零就是最新一条。异步滚动只能发给原来的列表。
        if (ticket != self.ticket or self.pane != 1 or self.ui._stopped
                or self.body is None or self.body.content is not viewport
                or self.identity != (self.ui._cache_scope(), id(self.ui.session))):
            return
        try:
            await viewport.scroll_to(offset=0, duration=0)
        except (RuntimeError, TimeoutError, ValueError):
            pass  # The native list can detach between the check and the command.

    def _prepare_turn(self, attachments: list[Attachment], suggested: bool) -> _Turn | None:
        # 以提交时的会话、授权和问题为准。跨越网络等待后不能再从输入框拼回请求。
        from jimi_personalization import assistant_context, assistant_intent, source_consent

        ui = self.ui
        question = str(self.field.value or "").strip()
        if not question and not attachments:
            return None
        question = question or "请分析这些附件。"
        shared = self.shared
        if shared and not self._forward_enabled():
            ui.show_snack("帖子转发给小基米的功能已关闭", neutral=True)
            return None
        photo = shared[1] if shared else ""
        if (attachments or photo) and not self.composer.attachment_allowed():
            return None
        if photo and len(attachments) >= MAX_ATTACHMENTS:
            ui.show_snack(f"原帖图片占用 1 个附件位置，还可添加 {MAX_ATTACHMENTS - 1} 个附件", neutral=True)
            return None
        prompt = f"{shared[0]}\n\n{question}" if shared and not self.messages else question
        return _Turn(
            ticket=self.ticket + 1, record=self.record or secrets.token_hex(8),
            scope=ui._cache_scope(), session=ui.session, history=list(self.messages),
            question=question, row={"role": "user", "content": prompt}, shared=shared,
            web=self.web_mode, auto_read=self.speech.auto_enabled, suggested=suggested,
            profile_context=assistant_context(ui), can_learn=source_consent(ui, "chat"),
            intent=assistant_intent(ui, question) if suggested else None,
        )

    def _same_session(self, turn: _Turn) -> bool:
        # 缓存空间相同也可能已重新登录，必须同时比对会话对象。
        ui = self.ui
        return not ui._stopped and turn.session is ui.session and turn.scope == ui._cache_scope()

    def _show_question(self, turn: _Turn, suggestion_token: str | None) -> None:
        # 先展示待回答气泡，完整的问答对等回答成功后再由 _save_answer 写入历史。
        self.ticket = turn.ticket
        self._pending_records.add(turn.record)
        self.pending_question = turn.row
        self._suggestion_destination = (turn.row, suggestion_token) if suggestion_token else None
        self.busy, self.status = True, "小基米正在思考…"
        self.field.disabled = True
        ChatComposer._update(self.field)
        self.composer.set_active(False)
        self._paint(refresh_history=False)
        viewport = self.body.content
        if turn.history and viewport.parent is not None:
            self.ui.page.run_task(self._reveal_question, viewport, turn.ticket)

    async def _request_answer(self, turn: _Turn, attachments: list[Attachment]) -> _Answer | None:
        from jimitalk_phone import AI_HISTORY_MESSAGE_LIMIT, JIMI_SYSTEM_PROMPT
        from jimi_personalization import ai_preference_context

        ui = self.ui
        # 原图按需重新读取，临时路径只在本次请求期间存在。
        with (tempfile.TemporaryDirectory() if turn.photo else nullcontext()) as directory:
            if turn.photo:
                url = ui.api.absolute_media_url(turn.photo)
                attachments.append(await asyncio.to_thread(_shared_photo, url, directory))
            if not self._same_session(turn) or not self._enabled():
                return None
            if turn.shared and not self._forward_enabled():
                raise ValueError("帖子转发给小基米的功能已关闭")
            # 等待附件时用户可能撤回授权，必须在实际请求前读取偏好。
            preferences = ai_preference_context(ui)
            system_prompt = JIMI_SYSTEM_PROMPT + "\n\n" + preferences if preferences else JIMI_SYSTEM_PROMPT
            return await ui.call_api(ui._run_ai, turn.row["content"], turn.context(AI_HISTORY_MESSAGE_LIMIT),
                                     system_prompt, attachments or None, None, turn.web)

    def _save_answer(self, turn: _Turn, answer: str) -> list[dict[str, str]]:
        # 首问的来源标识随历史保存，让本机推荐在重扫时排除系统推荐和转发的内容。
        from jimi_personalization import record_ai

        store = self.ui.store
        completed = turn.history + [turn.row, {"role": "assistant", "content": answer}]
        prior = next((row for row in store.history if row.get("id") == turn.record), None)
        if prior:
            prior["messages"] = completed
            store.history.remove(prior)
            store.history.insert(0, prior)
            store.save_history()
            record_ai(self.ui, prior)
        else:
            saved: QuestionHistoryEntry = {
                "id": turn.record, "type": "ai", "query": turn.shared[0] if turn.shared else turn.question,
                "messages": completed, "oxygen_web": turn.web,
            }
            if turn.suggested:
                saved["profile_suggested_first"] = True
            if turn.shared and not turn.history:
                saved["profile_shared_first"] = True
            if turn.photo:
                saved["oxygen_photo_id"] = turn.photo.rsplit("/", 1)[-1]
            store.add_history(saved)
            record_ai(self.ui, saved)
        return completed

    def _record_feedback(self, turn: _Turn) -> None:
        # 画像重置、撤权或账号变化时放弃旧反馈，推荐点击与手输问题分开记录。
        from jimi_personalization import assistant_context, record_assistant_question, remember_assistant_choice

        if turn.profile_context is None or turn.profile_context != assistant_context(self.ui):
            return
        if turn.suggested:
            remember_assistant_choice(self.ui, turn.question, turn.intent)
        elif turn.can_learn:
            record_assistant_question(self.ui, turn.question)

    def _accept_answer(self, turn: _Turn, result: _Answer) -> None:
        # 同一登录下允许先前会话补齐历史。只有仍在前台的那一轮能修改输入框和触发朗读。
        answer = str(result.get("answer") or "").strip()
        if not answer:
            raise ValueError("小基米没有返回有效回答")
        completed = self._save_answer(turn, answer)
        self._record_feedback(turn)
        if turn.ticket != self.ticket:
            self._paint_history()
            return
        self.record, self.messages = turn.record, completed
        self.draft = ""
        self.status = {"empty": "联网检索未找到可用资料", "unavailable": "本次联网检索未成功"}.get(
            result.get("search_status", ""), "")
        if self.web_mode and not self.status and not result.get("sources"):
            self.status = "本次回答未附可核实的联网来源"
        if self.field:
            self.field.value = ""
            self.composer.clear_attachments()
        if turn.auto_read and self.speech.auto_enabled and self._assistant_visible():
            self.speech.finished(f"{turn.record}:{len(completed) - 1}", answer)

    def _finish_turn(self, turn: _Turn) -> None:
        # 旧对话完成时可以释放对应的待处理标记，但不得解除新一轮的输入锁。
        self._pending_records.discard(turn.record)
        if not self._same_session(turn) or turn.ticket != self.ticket:
            return
        self.pending_question = None
        self._suggestion_destination = None
        self.busy = False
        if self.field is not None:
            self.field.disabled = False
            ChatComposer._update(self.field)
            self.composer.set_active(self.can_type())
        self._paint()

    async def send(self, *, suggestion_token: str | None = None, from_suggestion: bool = False) -> None:
        # 同一条发送链路处理手输和推荐。开始时复制附件列表，避免临时原帖图片污染输入器。
        if not self.can_type():
            return
        attachments = list(self.composer.attachments)
        turn = self._prepare_turn(attachments, from_suggestion)
        if turn is None:
            return
        try:
            self._show_question(turn, suggestion_token)
            result = await self._request_answer(turn, attachments)
            if result is not None and self._same_session(turn):
                self._accept_answer(turn, result)
        except Exception as error:
            if self._same_session(turn) and turn.ticket == self.ticket:
                self.status = str(error)
                if self.field is not None and self.pane == 1 and getattr(error, "code", "") in {
                        "PLUS_LIMIT_REACHED", "PLUS_STATUS_UNAVAILABLE", "PLUS_COUNTER_UNAVAILABLE"}:
                    self.ui._show_plus_quota_hint()
        finally:
            self._finish_turn(turn)
