"""Friend-only entry to the Android private window. Message content never crosses this bridge."""
from __future__ import annotations

import asyncio
from urllib.parse import urlsplit

import flet as ft


class PrivateChat:
    def __init__(self, ui):
        self.ui = ui
        self.account_scope = None
        self.contacts_scope = None
        self.members = {}
        self._target = self._applied = None
        self._clear_required = False
        self._grant = None
        self._lock = asyncio.Lock()
        self._inviting = False

    @property
    def supported(self):
        return self.ui.page.platform == ft.PagePlatform.ANDROID

    def remember_login(self, token):
        self._grant = (self.ui._cache_scope(), token) if isinstance(token, str) and 0 < len(token) <= 2048 else None
        self._applied = None

    def contacts_checked(self, friends):
        if not self.supported:
            return
        self.contacts_scope = self.ui._cache_scope()
        self.members = {str(f["phone"]): str(f.get("nickname") or f["phone"]) for f in friends
                        if f.get("phone") and str(f["phone"]) not in (self.ui.phone, "__jimi_ai__")}
        self.schedule()

    def drop_friend(self, peer):
        if peer in self.members:
            self.members = {key: name for key, name in self.members.items() if key != peer}
            self.schedule()

    def _snapshot(self):
        ui = self.ui
        scope = ui._cache_scope()
        if (not ui.phone or not ui._startup_access_ready or ui._stopped or ui._full_account_ban
                or ui._ban_appeals.chat_scope == scope or ui._policy_pending()
                or ui._policy_gate_visible or self.account_scope != scope or self.contacts_scope != scope):
            return None
        return (ui.api.base_url, ui.phone, str(ui.session.get("nickname") or ui.phone), self.members)

    def schedule(self):
        if not self.supported:
            return
        if self._grant and self._grant[0] != self.ui._cache_scope():
            self._grant = None
        target = self._snapshot()
        if self._target is not None and (target is None or target[:2] != self._target[:2]):
            self._clear_required = True
        self._target = target
        if self._clear_required or (target is not None and (self._applied != target or self._grant)):
            self.ui.page.run_task(self.sync)

    def reset(self):
        self._grant = self.account_scope = self.contacts_scope = None
        self.members = {}
        self._clear_required = True
        self.schedule()

    def resume(self, *, reattached):
        # The bridge may have been recreated while the Python session survived.
        if reattached:
            self._applied = None
        self.schedule()

    async def sync(self):
        async with self._lock:
            while self._clear_required or self._target != self._applied or (self._target and self._grant):
                clearing = self._clear_required
                target = None if clearing else self._target
                grant = self._grant
                url, account, nickname, friends = target or ("", "", "", {})
                token = grant[1] if target and grant and grant[0] == self.ui._cache_scope() else ""
                try:
                    result = await self.ui._app_icon_service().private_chat_configure(
                        server_url=url, account=account, nickname=nickname, friends=friends, credential=token)
                except (AttributeError, RuntimeError, OSError, ValueError):
                    return "private_chat_unavailable"
                if not result.get("available"):
                    return result.get("reason") or "private_chat_unavailable"
                if token and self._grant is grant:
                    self._grant = None
                self._applied = target
                if clearing:
                    self._clear_required = False
            return ""

    async def invite(self, peer, current):
        if self._inviting or not current():
            return
        if not self._snapshot() or peer not in self.members:
            self.ui.show_snack("请先联网确认账号状态和好友关系，再发起密聊。", True)
            return
        self._inviting = True
        try:
            self.schedule()
            reason = await self.sync()
            if not current() or not self._snapshot() or peer not in self.members:
                return
            if not reason:
                result = await self.ui._app_icon_service().private_chat_invite(peer)
                if result.get("available"):
                    return
                reason = result.get("reason")
            if not current():
                return
            if reason == "credential_required":
                self._verify_dialog(peer, current)
                return
            messages = {"not_friend": "只有当前好友可以申请密聊。",
                        "busy": "已有密聊或邀请正在进行。",
                        "relay_unavailable": "暂时无法连接密聊转发服务，请稍后重试。",
                        "activity_unavailable": "请返回 JIMI 后再试。"}
            self.ui.show_snack(messages.get(reason, "密聊暂不可用，请确认手机和服务端都已更新。"), True)
        except (AttributeError, RuntimeError, OSError, ValueError):
            if current():
                self.ui.show_snack("密聊暂不可用，请稍后重试。", True)
        finally:
            self._inviting = False

    def _verify_dialog(self, peer, current):
        ui = self.ui
        password = ui.input_field("账号密码", password=True)
        error = ft.Text("", color=ui.palette.danger)
        busy = False

        async def verify(_):
            nonlocal busy
            if busy or not current():
                return
            secret, password.value = password.value, ""
            if not secret:
                error.value = "请输入账号密码。"
                ui.page.update()
                return
            busy = True
            try:
                result = await ui.call_api(ui.api.post, "/api/private_chat/grant",
                                           {"phone": ui.phone, "password": secret})
                if not current() or not dialog.open:
                    return
                if not isinstance(result.get("private_chat_token"), str) or not 0 < len(result["private_chat_token"]) <= 2048:
                    raise ValueError("服务端未提供密聊凭据，请先更新服务端。")
                self.remember_login(result["private_chat_token"])
                ui.close_dialog()
                await self.invite(peer, current)
            except (RuntimeError, ValueError, OSError) as exc:
                if current() and dialog.open:
                    error.value = str(exc)
                    ui.page.update()
            finally:
                busy = False

        hint = "密聊的登录凭据已失效，请验证当前账号。"
        if urlsplit(ui.api.base_url).scheme == "http":
            hint += " 当前账号验证使用 HTTP，密码会经网络明文发送。请只在可信网络上验证；聊天正文会另行加密。"
        dialog = ui.show_dialog("验证账号", ft.Column(tight=True, controls=[
            ft.Text(hint), password, error]),
            [ft.TextButton("取消", on_click=lambda _: ui.close_dialog()), ft.FilledButton("验证", on_click=verify)])
