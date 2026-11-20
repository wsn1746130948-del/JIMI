"""Oxygen search, Xiao Jimi conversations and recent threads, scoped to one login."""
import asyncio
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
import re
import secrets
import tempfile
import urllib.request

import flet as ft

from jimi_ai_attachments import describe_attachment
from jimi_chat_composer import ChatComposer, SearchAIComposer


@dataclass
class PageChange(ft.Event["OxygenSearchPager"]):
    index: int = 2


@ft.control("JimiOxygenSearch")
class OxygenSearchPager(ft.LayoutControl):
    search: ft.Control
    assistant: ft.Control
    recent: ft.Control
    allow_history: bool = True
    request: int = 0
    target: int = 2
    ink: str = "#222222"
    muted: str = "#808080"
    on_change: ft.EventHandler[PageChange] | None = None


def _post_context(post):
    kind = post.get("kind")
    if kind == "anime":
        return str(post.get("title") or "").strip()[:200], ""
    text = "\n".join(dict.fromkeys(str(post.get(key) or "").strip() for key in ("title", "text")
                                    if str(post.get(key) or "").strip()))[:2400]
    if kind == "image":
        image = str(post.get("media_url") or "")
        if not re.fullmatch(r"/api/oxygen/media/[0-9]+", image):
            raise ValueError("这张照片暂时无法读取")
        return text or "这张图片", image
    if kind == "video":
        # The installed model accepts photos and documents. Only the supplied
        # description is an input, so never imply that its footage was watched.
        return "视频简介：" + (text or "发布者未填写简介"), ""
    if kind != "text" or not text:
        raise ValueError("没有可转发的内容")
    return text, ""


def _shared_photo(url, directory):
    # Feed pictures are transient inputs to AI; no post image or local path is
    # written into the conversation history. Restrict to the server media route.
    request = urllib.request.Request(url, headers={"Accept": "image/*"})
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
    return describe_attachment(destination)


class OxygenSearch:
    def __init__(self, ui):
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

    def _enabled(self):
        ui = self.ui
        return ui.oxygen_active and all(ui.feature_enabled(k) for k in ("search", "oxygen_assistant", "ai_search"))

    def can_type(self):
        ui = self.ui
        return (self.pane == 1 and self.field is not None and not self.busy and self._enabled()
                and not ui._stopped and ui.active_tab == "search" and not ui._secondary_stack
                and self.identity == (ui._cache_scope(), id(ui.session)))

    def detach(self):
        if self.field is not None:
            self.draft = str(self.field.value or "")
        self.composer.detach()
        self.pager = self.field = self.body = self.history = self.reference = None
        self.quota_notice = None
        self.fallback = self.fallback_title = None
        self.pane = 2

    def _select(self, page, *, animate=True):
        if page not in (0, 1, 2) or (page == 0 and not self._history_enabled()):
            return
        if (self.pane == 2 and page == 1 and self.record and not self.busy and self.field
                and not str(self.field.value or "").strip() and not self.composer.attachments):
            # Re-entering from Search starts a fresh question; earlier threads
            # remain one swipe away under Recent. Switching to history is inert.
            self.record, self.messages, self.status, self.web_mode = None, [], "", False
            self.message_limit = 40
            self._paint()
        self.pane = page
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
            ChatComposer._update(self.fallback_title)
            ChatComposer._update(self.fallback)

    def _history_enabled(self):
        return self.ui.feature_enabled("oxygen_ai_history") and self.ui.feature_enabled("history")

    def build(self, search_body):
        self.detach()
        if not self._enabled():
            return search_body
        ui = self.ui
        identity = (ui._cache_scope(), id(ui.session))
        if self.identity != identity:
            self.identity = identity
            self.record, self.messages, self.shared, self.draft, self.status = None, [], None, "", ""
            self.ticket += 1
            self.busy = False
            self.web_mode = False
        self.field = ft.TextField(value=self.draft, hint_text="输入消息", multiline=True, min_lines=1, max_lines=5,
            expand=True, border=ft.InputBorder.NONE, text_size=15, color=ui.palette.text,
            disabled=self.busy)
        composer = self.composer.build(self.field)
        self.body = ft.Container(expand=True)
        self.reference = ft.Container()
        self.quota_notice = ui._build_ai_quota_notice(register=False)
        self.history = ft.ListView(expand=True, spacing=3, padding=ft.Padding(16, 6, 16, ui._primary_navigation_clearance()+10))
        self._paint()
        assistant = ft.Container(expand=True,
            padding=ft.Padding(14, 0, 14, ui._primary_navigation_clearance()+6),
            content=ft.Column(expand=True, spacing=6, controls=[self.quota_notice, self.body, self.reference,
                ft.Container(padding=ft.Padding(8, 2, 5, 2), border_radius=24, bgcolor=ui.palette.card, content=composer)]))
        if ui._chat_composer.supports_oxygen:
            self.pager = OxygenSearchPager(expand=True, search=search_body, assistant=assistant, recent=self.history,
                ink=ui.palette.text, muted=ui.palette.subtext, allow_history=self._history_enabled(),
                on_change=lambda e: self._select(e.index, animate=False) if e.control is self.pager else None)
            return self.pager
        # A Python-only update on an older APK must never instantiate an unknown
        # native type. Its Flet navigation also works with a mouse in preview.
        self.fallback_title = ft.Text("搜索", size=24, weight=ft.FontWeight.W_700)
        self.fallback = ft.Stack(expand=True, controls=[ft.Container(expand=True, visible=i == 2, content=c)
            for i, c in enumerate((self.history, assistant, search_body))])
        def swipe(event):
            speed = event.primary_velocity or 0
            if abs(speed) >= 80:
                self._select(self.pane - (1 if speed > 0 else -1))
        header = [ft.IconButton(icon=ft.Icons.DRAG_HANDLE_ROUNDED, tooltip="最近对话", on_click=lambda _: self._select(0))] if self._history_enabled() else []
        header.extend([self.fallback_title, ft.Container(expand=True),
                       ft.TextButton("小基米", on_click=lambda _: self._select(1)),
                       ft.IconButton(icon=ft.Icons.SEARCH_ROUNDED, tooltip="搜索", on_click=lambda _: self._select(2))])
        return ft.Column(expand=True, spacing=2, controls=[ft.Row(controls=header),
            ft.GestureDetector(expand=True, content=self.fallback, on_horizontal_drag_end=swipe)])

    def _paint(self):
        if self.body is None:
            return
        ui = self.ui
        items = [ui.build_ai_message(item) for item in self.messages[-self.message_limit:]]
        if len(self.messages) > self.message_limit:
            def older(_):
                self.message_limit += 40
                self._paint()
            items.insert(0, ft.TextButton("查看更早的对话", on_click=older))
        if self.status:
            items.append(ft.Text(self.status, size=13, color=ui.palette.subtext))
        self.body.content = (ft.ListView(expand=True, auto_scroll=self.message_limit == 40, spacing=12, controls=items)
            if items else ft.Container(expand=True, alignment=ft.Alignment.CENTER,
                content=ft.Text("有什么我能帮你的吗？", size=24, weight=ft.FontWeight.W_600, color=ui.palette.text)))
        self.reference.content = (ft.Text("联网 · " + self.shared[0], max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS, color=ui.palette.subtext) if self.shared else None)
        if self._history_enabled():
            self.history.controls = [ft.ListTile(leading=ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED),
                title=ft.Text(str(row.get("query") or "对话"), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                on_click=lambda _, r=row: self._restore(r)) for row in ui.store.history
                if row.get("type") == "ai" and row.get("messages")]
            if not self.history.controls:
                self.history.controls = [ft.Text("暂无对话", color=ui.palette.subtext)]
        for control in (self.body, self.reference, self.history):
            ChatComposer._update(control)

    def refresh_quota(self, state):
        if self.quota_notice is None or self.identity != (self.ui._cache_scope(), id(self.ui.session)):
            return
        fresh = self.ui._build_ai_quota_notice(register=False, state=state)
        notice = self.quota_notice
        if (fresh.visible, fresh.content.value) != (notice.visible, notice.content.value):
            notice.visible, notice.content = fresh.visible, fresh.content
            ChatComposer._update(notice)

    def _restore(self, row):
        if self.busy or not self._enabled() or not self._history_enabled():
            return
        self.record = row.get("id")
        self.message_limit = 40
        self.web_mode = row.get("oxygen_web") is True
        self.messages = list(row.get("messages") or [])
        self.shared, self.status, self.field.value = None, "", ""
        self.composer.clear_attachments()
        ChatComposer._update(self.field)
        self._paint()
        self.pane = 0
        self._select(1)

    def begin_share(self, post):
        if not self._enabled() or not self.ui.feature_enabled("oxygen_ai_forward"):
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

    def open_shared(self, post):
        if self.field is None or not self.begin_share(post):
            return
        self.shared = _post_context(post)
        self.message_limit = 40
        self.web_mode = True
        self.messages, self.record, self.status, self.field.value = [], None, "", ""
        self.composer.clear_attachments()
        ChatComposer._update(self.field)
        self._paint()
        self._select(1)

    async def send(self):
        if not self.can_type():
            return
        ui = self.ui
        question = str(self.field.value or "").strip()
        attachments = list(self.composer.attachments)
        if not question and not attachments:
            return
        question = question or "请分析这些附件。"
        shared = self.shared
        if shared and not ui.feature_enabled("oxygen_ai_forward"):
            return
        if (attachments or (shared and shared[1])) and not self.composer.attachment_allowed():
            return
        if shared and shared[1] and len(attachments) >= 4:
            ui.show_snack("每次最多添加 4 个附件", neutral=True)
            return
        prompt = f"{shared[0]}\n\n{question}" if shared else question
        scope, session = ui._cache_scope(), ui.session
        def current():
            return not ui._stopped and session is ui.session and scope == ui._cache_scope()
        self.ticket += 1
        ticket = self.ticket
        history = list(self.messages)
        record = self.record or secrets.token_hex(8)
        self.busy, self.status = True, "小基米正在思考…"
        self.field.disabled = True
        ChatComposer._update(self.field)
        self.composer.set_active(False)
        self._paint()
        try:
            from jimitalk_phone import JIMI_SYSTEM_PROMPT
            with (tempfile.TemporaryDirectory() if shared and shared[1] else nullcontext()) as directory:
                if shared and shared[1]:
                    url = ui.api.absolute_media_url(shared[1])
                    attachments.append(await asyncio.to_thread(_shared_photo, url, directory))
                if not current() or not self._enabled():
                    return
                result = await ui.call_api(ui._run_ai, prompt, history, JIMI_SYSTEM_PROMPT, attachments or None,
                                           None, self.web_mode)
            if not current() or ticket != self.ticket:
                return
            self.record = record
            answer = str(result.get("answer") or "").strip()
            if not answer:
                raise ValueError("小基米没有返回有效回答")
            # The provider receives a bounded context. Keep older exchanges
            # locally so a new turn does not truncate the history drawer.
            self.messages = history + [{"role": "user", "content": prompt}, {"role": "assistant", "content": answer}]
            prior = next((r for r in ui.store.history if r.get("id") == record), None)
            if prior:
                prior["messages"] = self.messages
                ui.store.history.remove(prior)
                ui.store.history.insert(0, prior)
                ui.store.save_history()
            else:
                ui.store.add_history({"id": record, "type": "ai", "query": shared[0] if shared else question,
                                      "messages": self.messages, "oxygen_web": self.web_mode})
            self.shared, self.draft = None, ""
            self.status = {"empty": "联网检索未找到可用资料", "unavailable": "本次联网检索未成功"}.get(result.get("search_status"), "")
            if self.web_mode and not self.status and not result.get("sources"):
                self.status = "本次回答未附可核实的联网来源"
            if self.field:
                self.field.value = ""
                self.composer.clear_attachments()
        except Exception as error:
            if current() and ticket == self.ticket:
                self.status = str(error)
                if self.field is not None and self.pane == 1 and getattr(error, "code", "") in {
                        "PLUS_LIMIT_REACHED", "PLUS_STATUS_UNAVAILABLE", "PLUS_COUNTER_UNAVAILABLE"}:
                    ui._show_plus_quota_hint()
        finally:
            if current() and ticket == self.ticket:
                self.busy = False
                if self.field is not None:
                    self.field.disabled = False
                    ChatComposer._update(self.field)
                    self.composer.set_active(self.can_type())
                self._paint()
