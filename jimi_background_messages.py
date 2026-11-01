"""Opt-in Android inbox setup and account-scoped native handover."""
from __future__ import annotations

import asyncio
from functools import partial
from typing import Any

import flet as ft


GUIDE_EDITION = "background_messages_v1"


class BackgroundMessages:
    def __init__(self, ui: Any) -> None:
        self.ui = ui
        self.visible = True
        self.state: dict[str, Any] = {}
        self._lock = asyncio.Lock()
        self._scheduled = False
        self._revision = 0
        self._next_conversation: str | None = None
        self._grant: tuple[str, dict[str, Any]] | None = None
        self._guide_open = False
        self._startup_scope = ""
        self._suspended_scope = ""
        self._view: ft.Container | None = None
        self._view_scope = ""
        self._busy = False

    def native(self) -> Any:
        native = self.ui._app_icon_service()
        if (hasattr(native, "on_message_click")
                and native.on_message_click != self._notification_clicked):
            native.on_message_click = self._notification_clicked
            try:
                native.update()
            except (AttributeError, RuntimeError):
                # An unattached service sends this handler with its first mount.
                pass
        return native

    async def _notification_clicked(self, event: Any = None) -> None:
        await self.consume_click()

    def supported(self) -> bool:
        return "android" in str(self.ui.page.platform).lower()

    def allowed(self) -> bool:
        ui = self.ui
        return bool(ui.phone and ui._startup_access_ready and not ui._full_account_ban
                    and not ui._policy_pending() and not ui._policy_gate_visible)

    def conversation(self, next_kind: str | None = None) -> str:
        ui = self.ui
        top = ui._secondary_stack[-1] if ui._secondary_stack else None
        kind = next_kind if next_kind is not None else (top or {}).get("kind")
        if kind != "chat" or not ui.active_chat:
            return ""
        chat = ui.active_chat
        return f"{chat['type']}:{chat['id']}"

    def remember_login(self, grant: Any) -> None:
        self._grant = None
        if (isinstance(grant, dict) and isinstance(grant.get("token"), str)
                and grant["token"] and str(grant.get("phone") or "") == self.ui.phone):
            self._grant = (self.ui._cache_scope(), dict(grant))

    def schedule(self, *, next_kind: str | None = None) -> None:
        if not self.supported():
            return
        self._revision += 1
        self._next_conversation = self.conversation(next_kind)
        if not self._scheduled:
            self._scheduled = True
            self.ui.page.run_task(self._sync_scheduled)

    async def _sync_scheduled(self) -> None:
        try:
            while True:
                revision = self._revision
                await self.sync()
                if revision == self._revision:
                    return
        finally:
            self._scheduled = False

    def _matches(self, state: dict[str, Any], phone: str, server: str) -> bool:
        return str(state.get("phone") or "") == phone and str(state.get("base_url") or "").rstrip("/") == server.rstrip("/")

    async def sync(self) -> None:
        if not self.supported():
            return
        async with self._lock:
            ui = self.ui
            scope, phone, server = ui._cache_scope(), ui.phone, ui.api.base_url
            try:
                native = self.native()
                state = await native.background_messages_state()
                if state.get("available") is not True or scope != ui._cache_scope():
                    self.state = state
                    return
                matching = self._matches(state, phone, server)
                enabled = bool(state.get("enabled") and matching)
                grant = self._grant
                if state.get("phone") and not matching:
                    state = await native.background_messages_configure(False, clear=True)
                if not self.allowed():
                    if enabled:
                        self._suspended_scope = scope
                    if state.get("enabled"):
                        state = await native.background_messages_configure(False,
                            base_url=str(state.get("base_url") or ""), phone=str(state.get("phone") or ""))
                    self.state = state
                    return
                arguments: dict[str, Any] = {}
                if grant is not None and grant[0] == scope:
                    arguments["token"] = grant[1]["token"]
                    if isinstance(grant[1].get("cursor"), str):
                        arguments["cursor"] = grant[1]["cursor"]
                if matching and self._suspended_scope == scope:
                    enabled = True
                    self._suspended_scope = ""
                if arguments or enabled:
                    state = await native.background_messages_configure(enabled,
                        base_url=server, phone=phone, visible=self.visible,
                        active_conversation=self._next_conversation or "", **arguments)
                    if (arguments and state.get("available") is True and state.get("credential_ready")
                            and self._matches(state, phone, server) and self._grant is grant):
                        self._grant = None
                if scope == ui._cache_scope():
                    self.state = state
            except (AttributeError, RuntimeError, OSError, ValueError):
                self.state = {"available": False}

    async def clear(self, phone: str, server: str) -> None:
        self._grant = None
        self._suspended_scope = ""
        self._startup_scope = ""
        if not self.supported():
            return
        async with self._lock:
            try:
                native = self.native()
                state = await native.background_messages_state()
                if self._matches(state, phone, server):
                    await native.background_messages_configure(False, clear=True)
                self.state = {}
            except (AttributeError, RuntimeError, OSError, ValueError):
                pass

    async def startup(self) -> None:
        if not self.supported():
            return
        scope = self.ui._cache_scope()
        if scope == self._startup_scope:
            return
        self._startup_scope = scope
        # Main-screen and native welcome mounting finish independently of setup.
        await asyncio.sleep(0.6)
        await self.sync()
        if self.state.get("available") is not True:
            return
        while (self.state.get("welcome_active") and self.allowed()
               and self.visible and not self.ui._stopped):
            await asyncio.sleep(1)
            try:
                self.state = await self.native().background_messages_state()
            except (AttributeError, RuntimeError, OSError, ValueError):
                self._startup_scope = ""
                return
        if (scope != self.ui._cache_scope() or self.ui._stopped
                or not self.visible or not self.allowed()):
            self._startup_scope = ""
            return
        if await self.consume_click():
            return
        self.maybe_guide()

    def _remember_guide(self) -> None:
        ui = self.ui
        records = ui.store.settings.get("background_messages_guides", {})
        records = dict(records) if isinstance(records, dict) else {}
        records[ui._cache_scope()] = GUIDE_EDITION
        ui.store.settings["background_messages_guides"] = records
        try:
            ui.store.save_settings()
        except OSError:
            pass

    def maybe_guide(self) -> None:
        ui = self.ui
        records = ui.store.settings.get("background_messages_guides", {})
        if (not self.allowed() or self._guide_open or ui._secondary_stack
                or self.state.get("enabled") or (isinstance(records, dict)
                    and records.get(ui._cache_scope()) == GUIDE_EDITION)):
            return
        self._guide_open = True
        scope = ui._cache_scope()

        async def choose(event: Any = None) -> None:
            self._guide_open = False
            ui.close_dialog()
            if scope == ui._cache_scope():
                self._remember_guide()
                await self.open_page()

        def later(event: Any = None) -> None:
            self._guide_open = False
            ui.close_dialog()
            if scope == ui._cache_scope():
                self._remember_guide()

        ui.show_dialog("开启后台收信", ft.Text(
            "切到其他应用或锁屏后，JIMI 可继续接收消息并显示通知。请允许通知，并按手机提示设置自启动和后台运行；运行时会保留收信通知。"),
            [ft.TextButton("暂时跳过", on_click=later), ft.FilledButton("去设置", on_click=choose)])

    async def open_page(self) -> None:
        ui = self.ui
        scope = ui._cache_scope()
        self._view_scope = scope
        self._view = ft.Container()
        view = ft.Container(expand=True, bgcolor=ui.palette.bg, content=ft.Column(expand=True,
            spacing=0, controls=[ui.page_header("后台收信", back=ui.go_back),
                ft.ListView(expand=True, padding=16, spacing=12, controls=[self._view])]))
        ui.show_secondary(view, kind="background_messages")
        self.render()
        await self.sync()
        if scope == ui._cache_scope():
            self.render()

    def render(self) -> None:
        ui = self.ui
        if self._view is None or self._view_scope != ui._cache_scope() or ui._stopped:
            return
        state = self.state
        available = state.get("available") is True
        enabled = bool(state.get("enabled") and self._matches(state, ui.phone, ui.api.base_url))
        status = ("正在后台收信" if state.get("running") else "已开启，等待连接") if enabled else "后台收信已关闭"
        if enabled and state.get("reason") == "connection_retry":
            status = "连接暂时中断，正在自动重试"
        elif enabled and state.get("reason") in {"background_start_restricted", "foreground_service_unavailable"}:
            status = "系统限制了后台运行，请检查下方设置"
        if not available:
            status = "当前客户端暂不支持，请安装包含此功能的新版安装包"
        elif state.get("requires_auth"):
            status = "账号验证已过期，请重新开启后台收信"
        async def toggle(event: Any) -> None:
            await self.set_enabled(bool(event.control.value))

        switch = ft.Switch(value=enabled, disabled=self._busy or not available, on_change=toggle)
        controls = [ui.card(ft.Column(tight=True, spacing=12, controls=[
            ft.Row(controls=[ft.Text("后台收信", size=16, weight=ft.FontWeight.W_700, expand=True), switch]),
            ft.Text(status, color=ui.palette.subtext),
            ft.Text("保持消息接收通知，可提高锁屏和切换应用后的收信可靠性。系统清理或强制停止仍可能中断收信。",
                    size=12, color=ui.palette.subtext)]))]
        if available:
            for kind, title, description in (("notifications", "消息通知", "允许通知和悬浮提醒"),
                    ("autostart", "应用自启动", "按手机设置允许 JIMI 自启动"),
                    ("battery", "后台运行", "按需允许后台活动或调整电池限制")):
                controls.append(ui.card(ft.Column(tight=True, spacing=6, controls=[
                    ft.Text(title, size=15, weight=ft.FontWeight.W_700),
                    ft.Text(description, size=12, color=ui.palette.subtext),
                    ui.primary_button("前往设置", partial(self.open_system_setting, kind), height=42)])))
        self._view.content = ft.Column(tight=True, spacing=12, controls=controls)
        ui.page.update()

    async def open_system_setting(self, kind: str, event: Any = None) -> None:
        try:
            result = await self.native().background_messages_open_settings(kind)
            if result.get("available") is not True:
                self.ui.show_snack("暂时无法打开系统设置，请在手机设置中找到 JIMI", True)
        except (AttributeError, RuntimeError, OSError, ValueError):
            self.ui.show_snack("暂时无法打开系统设置，请在手机设置中找到 JIMI", True)

    def password_dialog(self) -> None:
        ui = self.ui
        scope = ui._cache_scope()
        field = ui.input_field("当前账号密码", password=True)

        async def confirm(event: Any = None) -> None:
            password = field.value or ""
            field.value = ""
            ui.close_dialog()
            if scope == ui._cache_scope() and password:
                await self.set_enabled(True, password=password)

        ui.show_dialog("确认后台收信", ft.Column(tight=True, spacing=12, controls=[
            ft.Text("验证当前账号后，即可在后台接收消息。"), field]),
            [ft.TextButton("取消", on_click=lambda event: ui.close_dialog()),
             ft.FilledButton("确认开启", on_click=confirm)])

    async def set_enabled(self, enabled: bool, *, password: str = "") -> None:
        if self._busy or not self.allowed():
            return
        self._busy = True
        self.render()
        ui = self.ui
        scope, phone, server = ui._cache_scope(), ui.phone, ui.api.base_url
        try:
            async with self._lock:
                native = self.native()
                state = await native.background_messages_state()
                if state.get("available") is not True:
                    raise RuntimeError("当前客户端暂不支持后台收信，请安装新版安装包")
                if not enabled:
                    self.state = await native.background_messages_configure(False,
                        base_url=str(state.get("base_url") or ""), phone=str(state.get("phone") or ""))
                    return
                if not state.get("notification_granted"):
                    await native.background_messages_request_permission()
                    state = await native.background_messages_state()
                    if scope != ui._cache_scope():
                        return
                    if not state.get("notification_granted"):
                        raise RuntimeError("请先允许 JIMI 发送消息通知")
                arguments = {}
                if not (self._matches(state, phone, server) and state.get("credential_ready")
                        and not state.get("requires_auth")):
                    if not password:
                        self.password_dialog()
                        return
                    result = await ui.call_api(ui.api.post, "/api/background/register", {"phone": phone, "password": password})
                    password = ""
                    if scope != ui._cache_scope() or not self.allowed():
                        return
                    if (not isinstance(result.get("token"), str) or not result["token"]
                            or str(result.get("phone") or "") != phone):
                        raise RuntimeError("服务端暂不支持后台收信，请更新服务端后重试")
                    arguments = {"token": result["token"]}
                    if isinstance(result.get("cursor"), str):
                        arguments["cursor"] = result["cursor"]
                self.state = await native.background_messages_configure(True,
                    base_url=server, phone=phone, visible=self.visible,
                    active_conversation=self.conversation(), **arguments)
                if self.state.get("enabled") is not True:
                    raise RuntimeError("后台收信暂未启动，请检查通知和后台运行设置")
                self._remember_guide()
        except (AttributeError, RuntimeError, OSError, ValueError) as exc:
            if scope == ui._cache_scope():
                ui.show_snack(str(exc), True)
        finally:
            password = ""
            self._busy = False
            if scope == ui._cache_scope():
                self.render()

    async def consume_click(self) -> bool:
        ui = self.ui
        if not self.allowed() or not self.visible:
            return False
        scope = ui._cache_scope()
        try:
            click = await self.native().background_messages_pending_click()
            if (click.get("available") is not True or click.get("account") != ui.phone
                    or str(click.get("base_url") or "").rstrip("/") != ui.api.base_url.rstrip("/")
                    or type(click.get("group")) is not bool or scope != ui._cache_scope()):
                return False
            identity = str(click.get("conversation_id") or "")
            group = click["group"]
            if not identity:
                return False
            def find() -> dict[str, Any] | None:
                return next((item for item in (ui.groups if group else ui.friends)
                    if str(item.get("id" if group else "phone") or "") == identity), None)
            target = find()
            if target is None:
                await ui.refresh_contacts(True)
                target = find()
            if scope != ui._cache_scope() or not self.allowed():
                return False
            if target is None:
                ui.show_snack("该会话暂不可用，请刷新聊天列表后重试", True)
                return True
            self._guide_open = False
            ui._clear_secondary_views(update=False)
            ui.show_primary("chat", animate=False)
            ui.open_chat(target, is_group=group)
            return True
        except (AttributeError, RuntimeError, OSError, ValueError):
            return False
