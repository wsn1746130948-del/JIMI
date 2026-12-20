"""添加好友与群聊弹窗。每次打开创建独立实例，异步结果只回填原账号的表单。"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import flet as ft

if TYPE_CHECKING:
    from jimitalk_phone import MobileUI


def request_key(record: dict[str, Any]) -> tuple[str, str]:
    # 好友申请和入群申请的 ID 可相同。锁与移除操作必须同时比较两项。
    return str(record.get("kind") or "friend"), str(record.get("id") or "")


class AddContactDialog:
    def __init__(self, ui: MobileUI, api_error: type[Exception]) -> None:
        self.ui = ui
        # 入口可能是 __main__，由调用方提供其异常类型，避免再次导入手机主程序。
        self.api_error = api_error
        self.scope = ui._cache_scope()
        self.field = ui.input_field(
            "好友手机号", prefix_icon=ft.Icons.PERSON_SEARCH_ROUNDED
        )
        self.status = ft.Text("", size=12, color=ui.palette.danger)
        self.sending_indicator = ft.ProgressRing(
            width=18, height=18, stroke_width=2, visible=False, color=ui.palette.accent,
        )
        self.group_preview = ft.Container(visible=False, padding=12, border_radius=16, bgcolor=ui.palette.input)
        self.mode = "friend"
        self.submitting = False
        self.group_requesting = False
        self.sent_targets: set[str] = set()
        self.sent_groups: set[str] = set()
        self.pending_list = ui._dialog_member_list([])
        self.pending_list.spacing = 8
        self.row_busy: set[tuple[str, str]] = set()
        self.field.on_change = self.search_changed
        self.mode_row = ft.Row(spacing=8, controls=[
            ft.TextButton("添加好友", data="friend", on_click=self.switch_mode, style=ft.ButtonStyle(color=ui.palette.accent)),
            ft.TextButton("搜索群聊", data="group", on_click=self.switch_mode, style=ft.ButtonStyle(color=ui.palette.subtext)),
        ])
        self.add_button = ft.TextButton("添加", on_click=self.confirm)

    def show(self) -> None:
        ui = self.ui
        ui._refresh_friend_requests_dialog = self.render_requests
        self.render_requests()
        ui.show_dialog(
            "添加好友与群聊",
            ft.Column(tight=True, spacing=10, controls=[
                self.mode_row, self.field, self.status, self.group_preview,
                ft.Text("好友申请 / 入群申请", weight=ft.FontWeight.W_700),
                self.pending_list, self.sending_indicator,
            ]),
            [
                ft.TextButton("取消", on_click=lambda _: ui.close_dialog()),
                self.add_button,
            ],
            scrollable=True,
            floating_actions=True,
        )
        ui.page.run_task(ui.refresh_contacts, True)

    def current_dialog(self) -> bool:
        refresh = getattr(self.ui, "_refresh_friend_requests_dialog", None)
        # 两次访问绑定方法得到的对象未必相同，比较方法与所属实例即可。
        return self.scope == self.ui._cache_scope() and refresh == self.render_requests

    def render_requests(self) -> None:
        ui = self.ui
        if self.scope != ui._cache_scope():
            return
        # 保留同一 ListView 和固定高度。联系人刷新期间，进行中的请求仍保持禁用。
        rows = [self._request_row(dict(record)) for record in ui.pending_friend_requests()]
        self.pending_list.height = 192 if rows else 28
        self.pending_list.controls = rows or [
            ft.Text("暂无待处理的好友或入群申请", size=13, color=ui.palette.subtext)
        ]

    def _request_row(self, item: dict[str, Any]) -> ft.Column:
        ui = self.ui
        key = request_key(item)
        waiting = key in self.row_busy
        spinner = ft.ProgressRing(width=18, height=18, stroke_width=2, color=ui.palette.accent, visible=waiting)

        async def respond(event: Any) -> None:
            if (key in self.row_busy or self.scope != ui._cache_scope()
                    or not any(request_key(r) == key for r in ui.pending_friend_requests())):
                return
            self.row_busy.add(key)
            for button in buttons:
                button.disabled = True
            spinner.visible = True
            try:
                await self._respond(item, event.control.data)
            except self.api_error as exc:
                self.status.value = str(exc)
                self.status.color = ui.palette.danger
            finally:
                self.row_busy.discard(key)
                if self.scope == ui._cache_scope():
                    if self.current_dialog():
                        self.render_requests()
                    ui.page.update()

        buttons = [
            ft.TextButton("同意", data="accept", on_click=respond, disabled=waiting),
            ft.TextButton("拒绝", data="reject", on_click=respond, disabled=waiting),
        ]
        description = (
            f"{ui._chat_display_name(item)} 申请加入 {item.get('group_name') or '群聊'}（{item.get('group_number') or ''}）"
            if item.get("kind") == "group" else
            f"{item.get('nickname') or item.get('phone')} · {item.get('phone')}"
        )
        return ft.Column(tight=True, spacing=2, controls=[
            ft.Text(description, size=13, color=ui.palette.text),
            ft.Row(controls=[*buttons, spinner]),
        ])

    async def _respond(self, record: dict[str, Any], decision: str) -> None:
        ui = self.ui
        is_group_request = record.get("kind") == "group"
        self.status.value = ("正在同意入群…" if is_group_request else "正在添加好友…") if decision == "accept" else "正在处理申请…"
        self.status.color = ui.palette.subtext
        ui.page.update()
        endpoint = "/api/respond_group_request" if is_group_request else "/api/respond_friend_request"
        result = await ui.call_api(
            ui.api.post, endpoint, {"phone": ui.phone, "request_id": record["id"], "decision": decision},
        )
        # 即使用户关闭了本弹窗，服务器已受理的结果仍要更新原账号缓存。
        if self.scope != ui._cache_scope():
            return
        state = result.get("state") or ("accepted" if decision == "accept" else "rejected")
        if state == "accepted":
            self._accept_contact(record, result)
            if ui.active_tab == "chat" and ui.active_chat is None:
                ui.render_contact_list(update=False)
        key = request_key(record)
        ui._friend_requests = [r for r in ui.pending_friend_requests() if request_key(r) != key]
        ui._contacts_local_revision[self.scope] = ui._contacts_local_revision.get(self.scope, 0) + 1
        ui._queue_cache("friend_requests", {"items": ui._friend_requests})
        ui._update_friend_request_badge()
        self.status.value = str(result.get("msg") or "已处理")
        self.status.color = ui.palette.accent
        ui.page.update()
        ui.page.run_task(ui.refresh_contacts, True)

    def _accept_contact(self, record: dict[str, Any], result: dict[str, Any]) -> None:
        ui = self.ui
        if record.get("kind") == "group":
            group = result.get("group")
            if not isinstance(group, dict) or not group.get("id"):
                return
            identifier = str(group["id"])
            # 原位置更新现有群，不改变列表顺序。只扫描一次，避免替换后再次查找。
            groups = []
            matched = False
            for previous in ui.groups:
                if str(previous.get("id")) == identifier:
                    groups.append(dict(group))
                    matched = True
                else:
                    groups.append(previous)
            if not matched:
                groups.append(dict(group))
            ui.groups = groups
        else:
            profile = result.get("friend")
            profile = dict(profile) if isinstance(profile, dict) else {
                field: record.get(field) for field in ("phone", "nickname", "avatar", "uid")
            }
            if not profile.get("phone") or any(str(f.get("phone")) == str(profile["phone"]) for f in ui.friends):
                return
            ui.friends.append(profile)
        ui._queue_cache("contacts", {"friends": ui.friends, "groups": ui.groups})

    def search_changed(self, _: Any = None) -> None:
        if (self.current_dialog() and self.mode == "group"
                and (self.group_preview.visible or self.group_preview.content is not None)):
            self.group_preview.visible = False
            self.group_preview.content = None
            self.group_preview.update()

    def show_group_preview(self, group: dict[str, Any]) -> None:
        ui = self.ui
        number = str(group.get("group_number") or "")
        member = bool(group.get("is_member"))
        already_sent = number in self.sent_groups

        async def apply(event: Any) -> None:
            if (self.submitting or self.group_requesting or not self.current_dialog() or self.mode != "group"
                    or not self.group_preview.visible or self.group_preview.content is not preview_content):
                return
            button = event.control
            if button.disabled or member or number in self.sent_groups:
                return
            self.group_requesting = True
            button.disabled = True
            button.content = "发送中…"
            self.sending_indicator.visible = True
            self.status.value = "正在发送入群申请…"
            self.status.color = ui.palette.subtext
            ui.page.update()
            try:
                result = await ui.call_api(ui.api.request_group_join, ui.phone, number)
                if not self.current_dialog():
                    return
                self.sent_groups.add(number)
                button.content = "已在群内" if result.get("state") == "member" else "已申请"
                self.status.value = str(result.get("msg") or "入群申请已发送，等待群主处理")
                self.status.color = ui.palette.accent
                ui.page.update()
                ui.page.run_task(ui.refresh_contacts, True)
            except self.api_error as exc:
                if self.current_dialog():
                    self.status.value = str(exc)
                    self.status.color = ui.palette.danger
                    button.disabled = False
                    button.content = "申请入群"
            finally:
                self.group_requesting = False
                self.sending_indicator.visible = False
                if self.current_dialog():
                    ui.page.update()

        join_button = ft.TextButton("已在群内" if member else "已申请" if already_sent else "申请入群",
                                    disabled=member or already_sent, on_click=apply)
        preview_content = ft.Row(spacing=10, controls=[
            ui.avatar(str(group.get("name") or "群聊"), str(group.get("avatar") or ""), radius=23, is_group=True),
            ft.Container(expand=True, content=ft.Column(tight=True, spacing=4, controls=[
                ft.Text(str(group.get("name") or "群聊"), size=14, color=ui.palette.text,
                        weight=ft.FontWeight.W_600, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                ft.Text(f"群号 {number} · {group.get('member_count', 0)}人", size=11, color=ui.palette.subtext),
            ])), join_button,
        ])
        self.group_preview.content = preview_content
        self.group_preview.visible = True

    def switch_mode(self, event: Any) -> None:
        ui = self.ui
        if self.submitting or self.group_requesting or not self.current_dialog():
            return
        self.mode = str(event.control.data)
        self.field.hint_text = "群号" if self.mode == "group" else "好友手机号"
        self.field.value = ""
        self.status.value = ""
        self.group_preview.visible = False
        self.group_preview.content = None
        self.add_button.content = "搜索" if self.mode == "group" else "添加"
        for button in self.mode_row.controls:
            button.style = ft.ButtonStyle(
                color=ui.palette.accent if button.data == self.mode else ui.palette.subtext,
                overlay_color="#00000000" if ui.liquid_ui else None)
        ui.page.update()

    async def confirm(self, _: Any = None) -> None:
        ui = self.ui
        if self.submitting or self.group_requesting or not self.current_dialog():
            return
        target = str(self.field.value or "").strip()
        if not target:
            self.status.value = "请输入群号" if self.mode == "group" else "请输入手机号"
            ui.page.update()
            return
        if self.mode == "group" and not re.fullmatch(r"[1-9][0-9]{6}", target):
            self.status.value = "请输入7位数字群号"
            self.status.color = ui.palette.danger
            ui.page.update()
            return
        if self.mode == "friend" and target in self.sent_targets:
            self.status.value = "好友申请已发送，等待对方同意"
            self.status.color = ui.palette.accent
            ui.page.update()
            return
        try:
            self.submitting = True
            self.add_button.disabled = True
            self.add_button.content = "搜索中…" if self.mode == "group" else "发送中…"
            self.sending_indicator.visible = True
            self.status.value = "正在搜索群聊…" if self.mode == "group" else "正在发送好友申请…"
            self.status.color = ui.palette.subtext
            self.group_preview.visible = False
            ui.page.update()
            if self.mode == "group":
                await self._search_group(target)
                return
            result = await ui.call_api(ui.api.add_friend, ui.phone, target)
            if self.scope != ui._cache_scope():
                return
            self.sent_targets.add(target)
            self.status.value = str(result.get("msg") or "好友申请已发送，等待对方同意")
            self.status.color = ui.palette.accent
            ui.page.update()
            ui.page.run_task(ui.refresh_contacts, True)
        except self.api_error as exc:
            if self.current_dialog() and (self.mode != "group" or str(self.field.value or "").strip() == target):
                self.status.value = str(exc)
                self.status.color = ui.palette.danger
        finally:
            self.submitting = False
            self.add_button.disabled = False
            self.add_button.content = "搜索" if self.mode == "group" else "添加"
            self.sending_indicator.visible = False
            if self.scope == ui._cache_scope():
                ui.page.update()

    async def _search_group(self, target: str) -> None:
        ui = self.ui
        result = await ui.call_api(ui.api.search_group, ui.phone, target)
        if not self.current_dialog() or str(self.field.value or "").strip() != target:
            return
        group = result.get("group")
        if not isinstance(group, dict) or not group.get("group_number"):
            raise self.api_error("未找到该群聊")
        self.show_group_preview(group)
        self.status.value = "你已在该群聊中" if group.get("is_member") else "找到群聊，点击申请入群"
        self.status.color = ui.palette.accent
        ui.page.update()
