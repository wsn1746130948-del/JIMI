# 封禁申诉表单、收据状态与申诉结果提示。
# 凭据只留在当前账号内存，持久化只记账号范围的申诉标识；表单有独立页面生命周期。

"""Account-scoped appeal form, available even above the full-ban gate."""

from __future__ import annotations

import secrets
from typing import Any

import flet as ft


class BanAppeals:
    route_prefix = "/ban-appeal/"

    def __init__(self, ui: Any):
        self.ui = ui
        self.view: ft.View | None = None
        self._serial = 0
        self._token = ""
        self._token_scope = ""
        self.chat_scope = ""
        self._refresh_pending = None
        self._sending_receipt = ""

    def remember_login(self, token: Any) -> None:
        self._token = token if isinstance(token, str) else ""
        self._token_scope = self.ui._cache_scope()

    def has_record(self) -> bool:
        return bool(self._record())

    def _record(self):
        scopes = self.ui.store.settings.get("ban_appeal_records", {})
        return scopes.get(self.ui._cache_scope()) if isinstance(scopes, dict) else None

    def _mark_record(self, value=True) -> None:
        if self._record() == value:
            return
        scopes = self.ui.store.settings.get("ban_appeal_records", {})
        scopes = dict(scopes) if isinstance(scopes, dict) else {}
        scopes[self.ui._cache_scope()] = value
        self.ui.store.settings["ban_appeal_records"] = scopes
        try:
            self.ui.store.save_settings()
        except OSError:
            pass  # The server retains the authoritative appeal.

    async def check_result(self) -> None:
        # 心跳后的轻量结果检查；只为当前账号已记录申诉更新状态，决定已提示后保存标记。
        ui = self.ui
        if not ui._background_messages.visible:
            return
        scope = ui._cache_scope()
        record = self._record()
        if isinstance(record, dict) and self._sending_receipt == record.get("receipt"):
            # 提交与前台心跳可以重叠。当前这张凭据仍由提交流程负责更新，
            # 并发查询可能把旧裁决再次弹出，等下一次检查再读最终状态。
            return
        if not isinstance(record, dict) or not record.get("receipt"):
            if self._refresh_pending is not None:
                await self._refresh_pending()
            return
        try:
            result = await ui.call_api(ui.api.ban_appeal_status, ui.phone, {"decision_receipt": record["receipt"]})
        except (RuntimeError, ValueError, OSError) as exc:
            if (scope == ui._cache_scope() and self._record() == record
                    and getattr(exc, "code", "") == "APPEAL_RECEIPT_INVALID"):
                self._mark_record()
            return
        if ui._stopped or scope != ui._cache_scope() or self._record() != record:
            return
        decision = result.get("decision") or {}
        outcome = decision.get("status")
        labels = {"approved": "申诉已通过，封禁已解除。", "rejected": "申诉未通过。",
                  "expired": "原封禁已结束或发生变化，这次申诉已失效。"}
        if outcome not in labels:
            return
        text = labels[outcome]
        if decision.get("decision_reason"):
            text += "\n\n处理理由：" + decision["decision_reason"]
        if self._refresh_pending is not None:
            await self._refresh_pending()
        if (ui._stopped or not ui._background_messages.visible or scope != ui._cache_scope()
                or self._record() != record):
            return
        ui.show_dialog("申诉处理结果", ft.Text(text, color=ui.palette.text),
                       [ft.TextButton("我知道了", on_click=lambda _: ui.close_dialog())], scrollable=True)
        self._mark_record()

    def button(self, *, from_dialog: bool = False) -> ft.FilledButton:
        def open_form(_):
            if from_dialog:
                self.ui.close_dialog()
            self.open()

        return ft.FilledButton("申诉", on_click=open_form,
                               style=ft.ButtonStyle(bgcolor="#B42332", color="#FFFFFF"))

    def close(self, *, update: bool = True) -> None:
        view, self.view = self.view, None
        self._refresh_pending = None
        if view is not None and any(item is view for item in self.ui.page.views):
            self.ui.page.views[:] = [item for item in self.ui.page.views if item is not view]
            if update:
                self.ui.page.update()

    def reset(self) -> None:
        # 退出账号时关闭申诉页面并清理内存凭据，避免后续账户复用。
        self.close(update=False)
        self._token = self._token_scope = self.chat_scope = ""

    def handle_pop(self, route: str) -> bool:
        if not route.startswith(self.route_prefix):
            return False
        if self.view is not None and self.view.route == route:
            self.close()
        return True  # Ignore a delayed pop from an already-closed appeal.

    def open(self, _: Any = None) -> None:
        # 创建带 scope 保护的表单；状态刷新与提交共享忙碌锁，返回结果必须仍属于当前表单。
        ui = self.ui
        if self.view is not None or not ui.phone:
            return
        scope, phone = ui._cache_scope(), ui.phone
        if self._token_scope != scope:
            self.remember_login(None)
        self._serial += 1
        view = ft.View(route=self.route_prefix + str(self._serial), bgcolor=ui.palette.bg,
                       padding=0, spacing=0)
        self.view = view
        password = ui.input_field("当前账号密码", password=True)
        password.visible = not self._token
        reason = ui.input_field("请说明申诉理由", multiline=True)
        reason.max_length = 1000
        reason.min_lines = 3
        summary = ft.Text("", color=ui.palette.text, visible=False)
        feedback = ft.Text("", color=ui.palette.subtext)
        submit = ft.FilledButton("提交申诉", disabled=True)
        refresh = ft.TextButton("刷新状态" if self._token else "验证账号")
        ban_id = ""
        after_appeal_id = ""
        busy = False

        def current() -> bool:
            return self.view is view and scope == ui._cache_scope() and not ui._stopped

        def apply_state(result: dict) -> None:
            nonlocal ban_id, after_appeal_id
            if "account_ban" not in result or "appeal" not in result:
                raise ValueError("服务器未返回申诉状态")
            ban, appeal = result["account_ban"], result["appeal"]
            if ban is not None and (not isinstance(ban, dict) or not ban.get("ban_id")):
                raise ValueError("封禁状态无效，请刷新")
            if appeal is not None and not isinstance(appeal, dict):
                raise ValueError("申诉状态无效，请刷新")
            new_id = str(ban["ban_id"]) if ban else ""
            if ban_id and ban_id != new_id:
                reason.value = ""
            ban_id = new_id
            summary.value = (f"封禁原因：{ban.get('reason') or '未提供'}" if ban else "当前账号没有生效中的封禁")
            if ban and "attempts_used" in result:
                summary.value += f"\n已申诉 {result['attempts_used']} / {result['attempt_limit']} 次"
            summary.visible = True
            reason.visible = bool(ban) and result.get("can_submit", appeal is None)
            after_appeal_id = ""
            feedback.color = ui.palette.text
            if appeal:
                states = {"pending": "已提交，等待管理员审核。", "approved": "申诉已通过，封禁已解除。",
                          "rejected": "申诉未通过。", "expired": "原封禁已结束或已变更，本次申诉已失效。"}
                feedback.value = states.get(appeal.get("status"), "请刷新查看处理状态。")
                if appeal.get("reason"):
                    feedback.value += "\n\n申诉理由：" + str(appeal["reason"])
                if appeal.get("decision_reason"):
                    feedback.value += "\n\n处理理由：" + str(appeal["decision_reason"])
                if appeal.get("status") == "rejected":
                    if reason.visible:
                        after_appeal_id = appeal["id"]
                        feedback.value += "\n可补充理由后再次申诉。"
                    elif ban and "attempts_used" in result:
                        feedback.value += "\n本次封禁的申诉次数已用完。"
                if not self.has_record():
                    self._mark_record()
            else:
                feedback.value = "" if ban else "暂无申诉记录。"
            if result.get("appeal_token"):
                self.remember_login(result["appeal_token"])
            password.visible = not self._token
            refresh.content = "验证账号" if password.visible else "刷新状态"
            self._refresh_pending = reload if appeal and appeal.get("status") == "pending" and self._token else None

        async def request_state(send: bool):
            nonlocal busy, ban_id
            if busy or not current() or (send and submit.disabled):
                return
            explanation = str(reason.value or "").strip()
            if send and (not ban_id or not 1 <= len(explanation) <= 1000):
                feedback.value = "请输入 1 至 1000 字的申诉理由。"
                ui.page.update()
                return
            secret = {"appeal_token": self._token} if self._token else {"password": password.value or ""}
            if not any(secret.values()):
                feedback.value = "请验证当前账号密码后查看或提交申诉。"
                ui.page.update()
                return
            busy = True
            submit.disabled = refresh.disabled = True
            password.value = ""
            feedback.color = ui.palette.subtext
            feedback.value = "正在提交申诉…" if send else "正在读取申诉状态…"
            ui.page.update()
            previous_ban = ui._full_account_ban
            try:
                if send:
                    # Persist the read-only receipt before sending. A lost reply
                    # can be retried without losing the eventual review result.
                    watch = self._record()
                    if not isinstance(watch, dict) or watch.get("ban") != ban_id or watch.get("after") != after_appeal_id:
                        watch = {"receipt": secrets.token_hex(32), "ban": ban_id, "after": after_appeal_id}
                    self._mark_record(watch)
                    self._sending_receipt = watch["receipt"]
                    try:
                        result = await ui.call_api(ui.api.submit_ban_appeal, phone, secret, ban_id, explanation,
                                                   after_appeal_id, watch["receipt"])
                    finally:
                        if self._sending_receipt == watch["receipt"]:
                            self._sending_receipt = ""
                else:
                    result = await ui.call_api(ui.api.ban_appeal_status, phone, secret)
                if not current():
                    return
                apply_state(result)
                if send and (result.get("appeal") or {}).get("status") == "pending":
                    reason.value = ""
                if previous_ban == ui._full_account_ban:
                    ui._apply_account_ban(result["account_ban"])
            except (RuntimeError, ValueError, OSError) as exc:
                if not current():
                    return
                code = getattr(exc, "code", "")
                if code == "APPEAL_AUTH_REQUIRED":
                    self.remember_login(None)
                    password.visible = True
                    refresh.content = "验证账号"
                    ban_id = ""
                elif code == "APPEAL_STALE_BAN":
                    ban_id = ""
                feedback.color = ui.palette.danger
                feedback.value = str(exc)
            finally:
                busy = False
                if current():
                    refresh.disabled = False
                    submit.disabled = not (ban_id and reason.visible and not password.visible)
                    ui.page.update()

        async def reload(_: Any = None):
            await request_state(False)

        async def send(_: Any = None):
            await request_state(True)

        refresh.on_click = reload
        submit.on_click = send
        view.controls = [ft.SafeArea(expand=True, content=ft.Column(expand=True, spacing=0, controls=[
            ui.page_header("封禁申诉", back=lambda _: self.close()),
            ft.Container(expand=True, padding=16, content=ft.Column(
                scroll=ft.ScrollMode.HIDDEN, expand=True, spacing=12,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                controls=[summary, feedback, password, reason, submit, refresh])),
        ]))]
        ui.page.views.append(view)
        ui.page.update()
        if self._token:
            ui.page.run_task(reload)
        else:
            feedback.value = "请先验证当前账号密码。"
            ui.page.update()
