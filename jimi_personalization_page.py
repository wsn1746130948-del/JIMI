"""Enhanced recommendation settings, bound to one opening of the preferences page."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import TYPE_CHECKING

import flet as ft

import jimi_personalization as prefs

if TYPE_CHECKING:
    from typing import Literal

    from jimitalk_phone import MobileUI

    _AppPermission = Literal["installed", "usage"]


class PersonalizationPage:
    def __init__(self, ui: MobileUI) -> None:
        self.ui = ui
        self.session, self.scope = ui.session, ui._cache_scope()
        # 同一账号也可能重新登录。会话对象、缓存范围和本次打开的栈项需要分别核对。
        self.entry: dict[str, object] | None = None
        self.android = ui.page.platform == ft.PagePlatform.ANDROID

    def current(self) -> bool:
        # Same kind and same account are insufficient after a close/reopen or re-login.
        ui, entry = self.ui, self.entry
        return (bool(entry) and ui.session is self.session and ui._cache_scope() == self.scope
                and not ui._stopped and not ui._secondary_closing and not entry.get("closing")
                and not ui._policy_pending() and not ui._full_account_ban
                and ui.feature_enabled("search_preferences")
                and bool(ui._secondary_stack) and ui._secondary_stack[-1] is entry)

    def show(self) -> None:
        ui = self.ui
        self.listing = ft.ListView(expand=True, padding=16, spacing=10, controls=self.contents())
        ui.show_secondary(ft.Container(expand=True, bgcolor=ui.palette.bg, content=ft.Column(
            expand=True, spacing=0, controls=[ui.page_header("增强个性化推荐", back=ui.go_back),
                                             self.listing])), kind="personalization")
        if ui._secondary_stack and ui._secondary_stack[-1].get("kind") == "personalization":
            # 主界面用这两个回调刷新设置，或在列表读取成功后继续询问使用情况授权。
            # 只挂到实际入栈的页面，避免返回后又在其他页面弹窗。
            self.entry = ui._secondary_stack[-1]
            self.entry["refresh_personalization"] = self.refresh
            self.entry["request_app_permission"] = self.request_app_permission
            if self.android:
                prefs.refresh_app_permissions(ui)

    def request_app_permission(self, source: _AppPermission, allow: bool) -> None:
        # 新增使用情况授权需要先读到应用列表。撤回授权不受这一步限制。
        if not self.current() or (source == "usage" and allow and not prefs.installed_ready(self.ui)):
            return
        title, notice = self.ui._app_permission_text(source)
        if not allow:
            title = "撤回" + ("应用列表授权" if source == "installed" else "应用使用情况授权")
            notice = ("撤回后，JIMI 会停止读取应用列表，清除本机的应用分类结果。"
                      if source == "installed" else
                      "撤回后，JIMI 会停止读取应用使用情况，清除对应的分类结果。"
                      "如需同时关闭安卓系统授权，可在系统设置中关闭 JIMI 的使用情况访问权限。")

        def decide(value: bool) -> None:
            # “不同意”要记住选择，“取消”和查看协议不写入选择。关闭弹窗后忽略迟到的点击。
            if dialog.open and self.current():
                self.ui.close_dialog()
                self.ui._save_recommendation_choice(source, value)

        def cancel(_) -> None:
            if dialog.open and self.current():
                self.ui.close_dialog()

        def policy(event) -> None:
            if dialog.open and self.current():
                self.ui.close_dialog()
                self.ui.open_policies_page(event)

        dialog = self.ui.show_dialog(title, ft.Column(tight=True, controls=[
            ft.Text(notice), ft.TextButton("用户协议与隐私政策", on_click=policy)]),
            [ft.TextButton("不同意", on_click=lambda _: decide(False)),
             ft.FilledButton("同意", on_click=lambda _: decide(True))] if allow else
            [ft.TextButton("取消", on_click=cancel), ft.FilledButton("撤回", on_click=lambda _: decide(False))])

    def confirm_change(self, *, rebuild: bool = False) -> Callable[[object], None]:
        # 构造按钮时返回打开确认框的回调，只有点击框内的确认按钮才执行清除或重建。
        def clicked(_) -> None:
            if not self.current():
                return
            self.ui.show_dialog("重建推荐画像" if rebuild else "清除推荐画像",
                ft.Text("将重新分析这台设备已经保存的普通聊天。继续？" if rebuild else
                        "清除本机及已同步的推荐画像？清除后只会用新行为积累。"),
                [ft.TextButton("取消", on_click=lambda _: self.ui.close_dialog()),
                 ft.TextButton("重建" if rebuild else "清除", on_click=change)])

        def change(_) -> None:
            self.ui.close_dialog()
            if not self.current():
                return
            try:
                # 两种操作共用重置流程。只有显式重建才允许再分析清空前的本机聊天。
                prefs.clear_profile(self.ui, rebuild=rebuild)
            except (OSError, ValueError, TypeError, sqlite3.Error):
                self.ui.show_snack("无法更新推荐画像，请重试", True)
                return
            self.ui._search_suggestions.refresh()
            self.refresh()
            self.ui.show_snack("已请求重建推荐画像" if rebuild else "已清除本机画像，联网后同步清除", neutral=True)

        return clicked

    def rebuild_button(self, _) -> None:
        if not self.current():
            return
        if prefs.source_consent(self.ui, "chat"):
            self.confirm_change(rebuild=True)(_)
        else:
            self.ui.show_snack("请先开启聊天内容用于个性化推荐", neutral=True)

    def source_switch(self, source: Literal["chat", "weather"], label: str) -> ft.Switch:
        def change(event) -> None:
            if not self.current() or prefs.consent(self.ui) is not True:
                return
            try:
                prefs.set_source_consent(self.ui, source, bool(event.control.value))
            except (OSError, ValueError, TypeError):
                self.ui.show_snack("推荐偏好保存失败，请重试", True)
            # 保存失败时设置层会回滚。无论成功或失败，都用当前生效的值校正开关。
            event.control.value = prefs.source_consent(self.ui, source)
            event.control.update()

        return ft.Switch(label=label, value=prefs.source_consent(self.ui, source), on_change=change,
                         active_color=self.ui.palette.accent)

    def toggle_master(self, event) -> None:
        if not self.current():
            return
        # Flet 会先改变开关外观。记住用户意图后先恢复已保存值，等对话框确认再写入。
        allow = bool(event.control.value)
        self.refresh()
        if allow:
            def decline(_) -> None:
                if self.current() and dialog.open:
                    self.ui.close_dialog()
                    self.ui._save_recommendation_choice("master", False)

            def agree(_) -> None:
                if self.current() and dialog.open:
                    self.ui.close_dialog()
                    self.ui._save_recommendation_choice("master", True)
                    # 已经表过态的账号不重复询问。是否继续申请使用情况由读取结果决定。
                    if self.android and self.ui._recommendation_step() == "installed":
                        self.request_app_permission("installed", True)
            dialog = self.ui.show_dialog("开启增强个性化推荐", ft.Text(self.ui._RECOMMENDATION_NOTICE),
                [ft.TextButton("不同意", on_click=decline),
                 ft.FilledButton("同意", on_click=agree)])
        else:
            def stop(_) -> None:
                if self.current() and dialog.open:
                    self.ui.close_dialog()
                    self.ui._save_recommendation_choice("master", False)
            dialog = self.ui.show_dialog("关闭增强个性化推荐",
                ft.Text("关闭后会停止增强分析并清除推荐画像。基础推荐可单独关闭。"),
                [ft.TextButton("取消", on_click=lambda _: self.ui.close_dialog()),
                 ft.FilledButton("关闭", on_click=stop)])

    def app_switch(self, source: _AppPermission, label: str, value: bool, disabled: bool = False) -> ft.Switch:
        def change(event) -> None:
            if self.current():
                # The switch reflects the saved choice until the dialog is confirmed.
                allow = bool(event.control.value)
                self.refresh()
                self.request_app_permission(source, allow)
        return ft.Switch(label=label, value=value, disabled=disabled, on_change=change,
                         active_color=self.ui.palette.accent)

    def toggle_model(self, event) -> None:
        if self.current() and prefs.consent(self.ui) is True:
            try:
                prefs.set_model_enabled(self.ui, bool(event.control.value))
            except (OSError, ValueError, TypeError):
                self.ui.show_snack("推荐偏好保存失败，请重试", True)
            self.refresh()
            self.ui._search_suggestions.refresh()

    def toggle_ai_context(self, event) -> None:
        if self.current():
            try:
                prefs.set_ai_context(self.ui, bool(event.control.value))
            except OSError:
                self.ui.show_snack("推荐偏好保存失败，请重试", True)
            self.refresh()

    def toggle_basic(self, event) -> None:
        if self.current():
            try:
                prefs.set_basic_enabled(self.ui, bool(event.control.value))
            except OSError:
                self.ui.show_snack("推荐偏好保存失败，请重试", True)
            self.refresh()
            self.ui._search_suggestions.refresh()

    def system_settings(self, _) -> None:
        # 跳出应用后用户可能切换账号，原生权限任务要带上发起时的会话。
        if self.current() and prefs.installed_ready(self.ui) and prefs.usage_decision(self.ui) is True:
            self.ui.page.run_task(prefs.open_app_usage, self.ui, self.session, force_settings=True)

    def retry_list(self, _) -> None:
        if self.current() and prefs.installed_decision(self.ui) is True:
            self.ui.page.run_task(self.ui._read_recommendation_apps, self.session)

    def list_settings(self, _) -> None:
        if self.current() and prefs.installed_decision(self.ui) is True:
            self.ui.page.run_task(prefs.open_installed_settings, self.ui, self.session)

    def enable_details(self, _) -> None:
        if self.current() and prefs.consent(self.ui) is True:
            try:
                prefs.set_detail_sync(self.ui, True)
            except OSError:
                self.ui.show_snack("推荐偏好保存失败，请重试", True)
            self.refresh()

    def android_controls(self, items: list[ft.Control]) -> None:
        # listed 和 usage 记录应用内的选择，ready 还要求读到列表。系统授权状态另行显示。
        listed = prefs.installed_decision(self.ui) is True
        ready = prefs.installed_ready(self.ui)
        usage = prefs.usage_decision(self.ui) is True
        items.append(self.app_switch("installed", "应用列表", listed))
        if listed:
            list_status = prefs.app_access_status(self.ui, "installed")
            list_detail = {"denied": "系统尚未授权", "blocked": "需要在系统应用权限中开启",
                           "unavailable": "暂时无法确认系统权限"}.get(list_status)
            items.append(ft.Text(list_detail or ("已读取本机可见的应用" if ready else "等待读取应用列表"),
                                 size=13, color=self.ui.palette.subtext))
            items.append(ft.TextButton("打开系统应用列表权限设置", on_click=self.list_settings))
        if listed and not ready:
            items.append(ft.Text(self.ui._APP_LIST_SETTINGS_HELP, size=13, color=self.ui.palette.subtext))
            items.append(ft.TextButton("重新读取应用列表", on_click=self.retry_list))
        # 列表暂时不可读时，已开启的用户仍须能撤回使用情况授权。
        items.append(self.app_switch("usage", "应用使用情况", usage, disabled=not ready and not usage))
        if ready and usage:
            usage_detail = {"granted": "系统已授权", "denied": "系统尚未授权",
                            "unavailable": "暂时无法确认系统权限"}.get(prefs.app_access_status(self.ui, "usage"),
                                                                  "正在核对系统授权")
            items.append(ft.Text(usage_detail, size=13, color=self.ui.palette.subtext))
            items.append(ft.TextButton("打开系统使用情况访问设置", on_click=self.system_settings))

    def contents(self) -> list[ft.Control]:
        active = prefs.consent(self.ui) is True
        items: list[ft.Control] = [
            ft.Text(self.ui._RECOMMENDATION_NOTICE, size=13, color=self.ui.palette.subtext),
            ft.Switch(label="增强个性化推荐", value=active, active_color=self.ui.palette.accent,
                      on_change=self.toggle_master)]
        if self.android:
            self.android_controls(items)
        items.append(ft.TextButton("用户协议与隐私政策", on_click=self.ui.open_policies_page))
        if active and not prefs.detail_sync_enabled(self.ui):
            items.append(ft.TextButton("同意同步作品与类型标签", on_click=self.enable_details))
        # 基础推荐和回答参考兴趣可独立设置，关闭增强推荐后仍要保留两个入口。
        basic_controls: list[ft.Control] = [
            ft.Switch(label="基础个性化推荐", value=prefs.basic_enabled(self.ui), on_change=self.toggle_basic,
                      active_color=self.ui.palette.accent),
            ft.Text("根据你收藏的公开帖子和番剧推荐相关主题。关闭会清除基础推荐记录，保留收藏。",
                    size=13, color=self.ui.palette.subtext),
            ft.Switch(label="小基米回答参考我的兴趣", value=prefs.ai_context_enabled(self.ui),
                      on_change=self.toggle_ai_context, active_color=self.ui.palette.accent),
            ft.Text("有明确兴趣时，提问会向所选 AI 提供最多三个公开标签，例如科幻番剧。",
                    size=13, color=self.ui.palette.subtext),
        ]
        cards: list[ft.Control] = [
            self.ui.card(ft.Column(tight=True, spacing=4, controls=basic_controls), padding=14),
            self.ui.card(ft.Column(tight=True, spacing=4, controls=items), padding=14)]
        if active:
            cards.append(self.ui.card(ft.Column(tight=True, spacing=4, controls=[
                ft.Switch(label="本地推荐模型", value=prefs.model_enabled(self.ui), on_change=self.toggle_model,
                          active_color=self.ui.palette.accent),
                self.source_switch("chat", "聊天内容用于个性化推荐"),
                self.source_switch("weather", "天气定位用于本机推荐"),
                ft.TextButton("清除推荐画像", on_click=self.confirm_change()),
                ft.TextButton("重建推荐画像", on_click=self.rebuild_button),
            ]), padding=14))
        return cards

    def refresh(self) -> None:
        if self.current():
            self.listing.controls = self.contents()
            self.listing.update()
