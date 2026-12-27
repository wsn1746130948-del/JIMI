# 意见反馈列表、详情和带截图的新建表单。
# 每页绑定账号与二级路由；提交用稳定请求 ID 保留失败重试，诊断日志只在确认成功后按游标清除。

"""Mobile feedback history, composition and owner-only detail views."""
from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
from pathlib import Path
import sqlite3
import time
from typing import Any
import uuid

import flet as ft


CATEGORIES = {"ui": "软件UI相关", "performance": "软件流畅度相关", "bug": "软件bug相关"}
STATES = {"new": "已提交", "pending": "待处理", "resolved": "已解决"}
IMAGE_LIMIT = 2 * 1024 * 1024


def _time_label(value: Any) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(value)))
    except (OSError, TypeError, ValueError, OverflowError):
        return ""


def _read_image(selected) -> bytes:
    # 读取上限外多一个字节识别超限，并按魔数检查截图；选择器提供的数据也须遵守大小限制。
    if (selected.size or 0) > IMAGE_LIMIT:
        raise ValueError("每张图片不能超过 2 MB。")
    data = selected.bytes
    if data is None and selected.path:
        with Path(selected.path).open("rb") as stream:
            data = stream.read(IMAGE_LIMIT + 1)
    if not data or len(data) > IMAGE_LIMIT:
        raise ValueError("图片为空或超过 2 MB。")
    if not (data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n"))
            or data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        raise ValueError("请选择 PNG、JPEG 或 WebP 图片。")
    return bytes(data)


@dataclass
class _Attempt:
    payload: dict
    journal: Any = None
    cursor: int = 0
    sending: bool = False
    log_unavailable: bool = False


class _Screen:
    """Track the real mounted secondary entry through async requests and navigation."""
    def __init__(self, owner: Feedback):
        self.owner, self.ui = owner, owner.ui
        self.scope, self.generation = self.ui._cache_scope(), owner.generation
        self.entry = None
        self.notice = ft.Text("", size=13, color=self.ui.palette.subtext)
        self.password = self.ui.input_field("当前账号密码", password=True)
        self.password.visible = not owner.token

    def mount(self, kind, title, controls, *, actions=None):
        ui = self.ui
        if (ui._stopped or not ui.phone or ui._full_account_ban or ui._policy_pending()
                or ui._secondary_closing):
            return False
        tree = ft.Container(expand=True, bgcolor=ui.palette.bg,
            content=ft.Column(expand=True, spacing=0, controls=[
                ui.page_header(title, back=ui.go_back, actions=actions),
                ft.ListView(expand=True, padding=16, spacing=12, controls=list(controls)),
            ]))
        ui.show_secondary(tree, kind=kind)
        if ui._secondary_stack and ui._secondary_stack[-1]["kind"] == kind:
            self.entry = ui._secondary_stack[-1]
        return self.current()

    def current(self, *, covered=False):
        # 同时检查账号、协议和页面栈归属，作为异步回填前的统一有效性判断。
        stack = self.ui._secondary_stack
        return (self.generation == self.owner.generation and self.scope == self.ui._cache_scope()
                and not self.ui._stopped and not self.ui._full_account_ban and not self.ui._policy_pending()
                and self.entry is not None and not self.entry.get("closing") and bool(stack)
                and (any(item is self.entry for item in stack) if covered else stack[-1] is self.entry))

    def proof(self):
        # 优先使用当前账号短期凭据；没有凭据时由表单提供密码，不能从其他账号借用。
        if self.owner.token:
            return {"feedback_token": self.owner.token}
        self.password.visible = True
        password, self.password.value = self.password.value or "", ""
        if not password:
            raise ValueError("请先输入当前账号密码。")
        return {"password": password}

    def success(self, result):
        token = result.get("feedback_token")
        if isinstance(token, str) and token:
            self.owner.remember_login(token)
        self.password.visible = not self.owner.token

    def error(self, exc):
        if getattr(exc, "code", "") == "FEEDBACK_AUTH_REQUIRED":
            self.owner.remember_login("")
            self.password.visible = True
        self.notice.color, self.notice.value = self.ui.palette.danger, str(exc)


class Feedback:
    def __init__(self, ui):
        self.ui = ui
        self.generation = 0
        self.token_scope = ""
        self._token = ""
        self.attempt: _Attempt | None = None
        self.history: _History | None = None

    @property
    def token(self):
        return self._token if self.token_scope == self.ui._cache_scope() else ""

    def remember_login(self, token):
        scope = self.ui._cache_scope()
        if scope != self.token_scope:
            self.reset()
        self.token_scope, self._token = scope, token if isinstance(token, str) else ""

    def reset(self):
        # 释放列表/详情上下文及未提交草稿的账号关联，防止账号切换泄漏截图或诊断内容。
        self.generation += 1
        self.token_scope = self._token = ""
        self.attempt = self.history = None

    def open(self):
        if self.token_scope != self.ui._cache_scope():
            self.remember_login("")
        if self.history and self.history.current():
            return
        self.history = _History(self)
        self.history.open()


class _History(_Screen):
    def open(self):
        self.rows = ft.Column(tight=True, spacing=8)
        self.more = ft.TextButton("加载更多", visible=False, on_click=self.load_more)
        self.reload = ft.TextButton("刷新", on_click=self.refresh)
        self.count, self.serial = 0, 0
        add = self.ui.round_icon_button(ft.Icons.ADD_ROUNDED, self.compose, tooltip="新建反馈")
        self.ui._ui_components.surface(add).border_radius = add.width / 2
        if self.mount("feedback_history", "我的反馈",
                      [self.password, self.reload, self.notice, self.rows, self.more], actions=[add]):
            if self.owner.token:
                self.ui.page.run_task(self.refresh)
            else:
                self.reload.content = "验证账号并查看反馈"
                self.ui.page.update()

    def compose(self, _=None):
        if self.current():
            if self.owner.attempt is not None and self.owner.attempt.sending:
                self.ui.show_snack("反馈正在提交，请稍候。")
                return
            _Compose(self.owner).open()

    def open_detail(self, identifier):
        if self.current():
            _Detail(self.owner, identifier).open()

    async def refresh(self, _=None):
        await self._load(0)

    async def load_more(self, _=None):
        await self._load(self.count)

    async def _load(self, offset):
        # 分页请求在同一表单忙碌状态下执行；离开页面的结果不再追加到控件树。
        if not self.current(covered=True):
            return
        self.serial += 1
        serial = self.serial
        self.more.disabled = self.reload.disabled = True
        self.notice.color, self.notice.value = self.ui.palette.subtext, "正在读取反馈…"
        self.ui.page.update()
        try:
            result = await self.ui.call_api(self.ui.api.list_feedback, self.ui.phone, self.proof(), offset)
            if not self.current(covered=True) or serial != self.serial:
                return
            self.success(result)
            items = result.get("items")
            if not isinstance(items, list):
                raise ValueError("服务器未返回反馈列表。")
            controls = [] if offset == 0 else list(self.rows.controls)
            for item in items:
                identifier = item["id"]
                controls.append(self.ui.card(ft.Column(tight=True, spacing=5, controls=[
                    ft.Text(CATEGORIES.get(item["category"], "反馈"), weight=ft.FontWeight.W_600),
                    ft.Text(str(item.get("preview") or ""), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(" · ".join(filter(None, [STATES.get(item["status"], ""),
                                _time_label(item.get("created_at"))])), size=12, color=self.ui.palette.subtext),
                ]), on_click=lambda _, key=identifier: self.open_detail(key)))
            self.rows.controls = controls
            self.count = offset + len(items)
            self.more.visible = result.get("has_more") is True and bool(items)
            self.notice.value = "" if controls else "还没有提交过反馈。"
            self.reload.content = "刷新"
        except (RuntimeError, OSError, ValueError, KeyError, TypeError) as exc:
            if self.current(covered=True) and serial == self.serial:
                self.error(exc)
        finally:
            if self.current(covered=True) and serial == self.serial:
                self.more.disabled = self.reload.disabled = False
                self.ui.page.update()


class _Detail(_Screen):
    def __init__(self, owner, identifier):
        super().__init__(owner)
        self.identifier = identifier

    def open(self):
        self.body = ft.Column(tight=True, spacing=12)
        self.refresh = ft.TextButton("刷新状态", on_click=self.load)
        if self.mount("feedback_detail", "反馈详情", [self.password, self.notice, self.body, self.refresh]):
            self.ui.page.run_task(self.load)

    async def load(self, _=None):
        if not self.current() or self.refresh.disabled:
            return
        self.refresh.disabled = True
        self.notice.value = "正在读取反馈…"
        self.ui.page.update()
        try:
            result = await self.ui.call_api(self.ui.api.feedback_detail, self.ui.phone, self.proof(), self.identifier)
            if not self.current():
                return
            self.success(result)
            item = result["feedback"]
            if item["id"] != self.identifier:
                raise ValueError("反馈编号与请求不一致。")
            controls = [ft.Text(CATEGORIES[item["category"]], size=19, weight=ft.FontWeight.W_700),
                        ft.Text(STATES[item["status"]] + " · " + _time_label(item["created_at"]),
                                size=12, color=self.ui.palette.subtext),
                        ft.Text(str(item["content"]), selectable=True)]
            for encoded in item.get("images", []):
                image = base64.b64decode(encoded, validate=True)
                controls.append(ft.Image(src=image, fit=ft.BoxFit.CONTAIN, cache_width=1080))
            if item.get("resolution"):
                controls += [ft.Text("管理团队回复", weight=ft.FontWeight.W_700),
                             ft.Text(str(item["resolution"]), selectable=True)]
            self.body.controls = controls
            self.notice.value = ""
        except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:
            if self.current():
                self.error(exc)
        finally:
            if self.current():
                self.refresh.disabled = False
                self.ui.page.update()


class _Compose(_Screen):
    def open(self):
        self.working = self.sent = False
        previous = self.owner.attempt
        data = previous.payload if previous else {}
        self.category = ft.Dropdown(label="问题类型", value=data.get("category"), expand=True,
                                    options=[ft.DropdownOption(key=k, text=v) for k, v in CATEGORIES.items()],
                                    on_select=self.type_changed)
        self.explanation = self.ui.input_field("请描述遇到的问题", multiline=True)
        self.explanation.min_lines, self.explanation.max_lines, self.explanation.max_length = 6, 12, 5000
        self.explanation.value = data.get("content", "")
        self.images = [base64.b64decode(encoded, validate=True) for encoded in data.get("images", [])]
        self.thumbnails = ft.Column(tight=True)
        self.picker = ft.TextButton("添加照片", icon=ft.Icons.ADD_PHOTO_ALTERNATE_OUTLINED, on_click=self.pick)
        self.log_hint = ft.Text("提交时会附上近期的 JIMI 运行诊断日志。", size=12, color=self.ui.palette.subtext,
                                visible=self.category.value == "bug")
        self.submit = self.ui.primary_button("提交反馈", self.send)
        self.controls_state()
        if previous:
            self.notice.value = "上次提交尚未确认，可重试同一份反馈。"
        self.mount("feedback_compose", "新建反馈", [ft.Row(controls=[self.category]), self.explanation,
                   self.log_hint, self.thumbnails, self.picker, self.password, self.notice, self.submit])

    def controls_state(self):
        locked = self.sent or self.working or self.owner.attempt is not None
        self.category.disabled = self.explanation.disabled = locked
        self.picker.disabled = locked or len(self.images) >= 3
        self.submit.disabled = self.sent or self.working
        self.thumbnails.controls = [
            ft.Row(controls=[ft.Image(src=image, width=90, height=74, cache_width=180, fit=ft.BoxFit.CONTAIN),
                             ft.TextButton("移除", disabled=locked,
                                           on_click=lambda _, index=i: self.remove(index))])
            for i, image in enumerate(self.images)]

    def type_changed(self, _):
        if self.current():
            self.log_hint.visible = self.category.value == "bug"
            self.ui.page.update()

    def remove(self, index):
        if self.current() and not self.working and self.owner.attempt is None and index < len(self.images):
            self.images.pop(index)
            self.controls_state()
            self.ui.page.update()

    async def pick(self, _=None):
        # 截图读取放到工作线程，完成后重新核对页面，避免在新草稿中混入旧选择结果。
        if not self.current() or self.picker.disabled:
            return
        self.working = True
        self.controls_state()
        self.ui.page.update()
        try:
            selected = await ft.FilePicker().pick_files(dialog_title="选择反馈截图", allow_multiple=False,
                file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=["png", "jpg", "jpeg", "webp"],
                with_data=True)
            if selected and self.current():
                image = await asyncio.to_thread(_read_image, selected[0])
                if self.current():
                    self.images.append(image)
                    self.notice.value = ""
        except (RuntimeError, OSError, ValueError) as exc:
            if self.current():
                self.error(exc)
        finally:
            self.working = False
            if self.current():
                self.controls_state()
                self.ui.page.update()

    async def send(self, _=None):
        # 冻结本次文本、图片与诊断快照；失败保留同一提交 ID，成功才确认清理对应日志游标。
        if not self.current() or self.sent or self.working:
            return
        attempt = self.owner.attempt
        if attempt is not None and attempt.sending:
            return
        self.working = True
        try:
            proof = self.proof()
            if attempt is None:
                category, content = self.category.value, (self.explanation.value or "").strip()
                if category not in CATEGORIES or not 1 <= len(content) <= 5000:
                    raise ValueError("请选择问题类型，并填写 1 至 5000 字的反馈。")
                journal, cursor, diagnostics, log_unavailable = None, 0, "", False
                if category == "bug":
                    # 只有缺陷反馈读取诊断摘要。读不到日志仍允许提交用户自己的说明和图，
                    # 避免“记录异常的模块出错”反过来阻断反馈入口。
                    journal = self.ui._feedback_log
                    try:
                        cursor, diagnostics = await asyncio.to_thread(journal.snapshot)
                    except (OSError, sqlite3.Error):
                        journal, log_unavailable = None, True
                if not self.current():
                    return
                attempt = _Attempt(dict(request_id=uuid.uuid4().hex, category=category, content=content,
                    images=[base64.b64encode(raw).decode("ascii") for raw in self.images],
                    diagnostics=diagnostics), journal, cursor, log_unavailable=log_unavailable)
                self.owner.attempt = attempt
            attempt.sending = True
            self.controls_state()
            self.notice.color, self.notice.value = self.ui.palette.subtext, "正在提交…"
            self.ui.page.update()
            result = await self.ui.call_api(self.ui.api.submit_feedback, self.ui.phone, proof, attempt.payload)
            if result.get("feedback", {}).get("request_id") != attempt.payload["request_id"]:
                raise ValueError("尚未收到这份反馈的确认，请重试。")
            self.sent = True
            if self.owner.attempt is attempt:
                self.owner.attempt = None
            clean_warning = "，本机诊断日志暂未能读取" if attempt.log_unavailable else ""
            if attempt.journal is not None:
                try:
                    await asyncio.to_thread(attempt.journal.acknowledge, attempt.cursor)
                except (OSError, RuntimeError, sqlite3.Error):
                    clean_warning = "，本机诊断日志暂未清理"
            if self.generation != self.owner.generation or self.scope != self.ui._cache_scope():
                return
            self.success(result)
            if self.current():
                self.ui.show_snack("反馈已提交" + clean_warning)
                self.ui.go_back()
            if self.owner.history and self.owner.history.current(covered=True):
                self.ui.page.run_task(self.owner.history.refresh)
        except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:
            code = getattr(exc, "code", "")
            if attempt is not None and self.owner.attempt is attempt and code in {
                    "INVALID_FEEDBACK", "FEEDBACK_INVALID", "FEEDBACK_RETRY_CONFLICT", "HTTP_400", "HTTP_413"}:
                self.owner.attempt = None
            if self.current():
                self.error(exc)
        finally:
            if attempt:
                attempt.sending = False
            self.working = False
            if self.current():
                self.controls_state()
                self.ui.page.update()
