# 群助手名称与模式设置弹窗，复用主应用业务入口。
# 弹窗保存时复核当前群、群主身份和额度；选择器由弹窗代理宿主管理，关闭时需一并释放。

"""Owner-managed group assistant settings with the existing style-picker motion."""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any
import unicodedata

import flet as ft
from jimi_ui_picker import StylePicker


MODE_CHOICES = (("single", "单次询问"), ("chat", "聊天模式"))
PLUS_ONLY_TIP = "该功能仅限plus用户"
COST_TEXT = "聊天模式每轮自动判断计3次标准问询，不接话也计；@提问计1次，记入群主提问额度。"
WAKE_TEXT = "先@唤醒；话题结束或3分钟无互动后停止监听，再次@可唤醒。使用群主的提问额度。"


def group_name(group: dict[str, Any]) -> str:
    name = group.get("ai_name")
    return name.strip() if isinstance(name, str) and name.strip() else "小基米"


def settings_link(ui: Any, group: dict[str, Any]) -> ft.TextButton:
    return ft.TextButton(content=ft.Text("设置", size=13, color="#000000"),
                         on_click=lambda _: ui.open_group_assistant_settings(group))


def _paint(control: ft.Control | None) -> None:
    if control is not None:
        try:
            control.update()
        except (RuntimeError, AssertionError):
            pass  # A dialog can unmount while its request is completing.


class _DialogPage:
    """Give the unchanged picker its modal-local drawing viewport."""
    def __init__(self, page: Any, width: float, height: float) -> None:
        self._page, self.width, self.height = page, width, height

    def __getattr__(self, name: str) -> Any:
        return getattr(self._page, name)


class _DialogUI:
    def __init__(self, ui: Any, host: ft.Stack, width: float, height: float) -> None:
        object.__setattr__(self, "_ui", ui)
        object.__setattr__(self, "_scene_host", host)
        object.__setattr__(self, "page", _DialogPage(ui.page, width, height))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ui, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._ui, name, value)


class _Settings:
    mode_top = 88.0

    def __init__(self, ui: Any, group: dict[str, Any]) -> None:
        self.ui, self.group = ui, group
        self.group_id = str(group.get("id") or "")
        self.scope, self.phone, self.server = ui._cache_scope(), ui.phone, ui.api.base_url
        self.entry = ui._secondary_stack[-1] if ui._secondary_stack else None
        self.mode = group.get("ai_mode") if group.get("ai_mode") in {"single", "chat"} else "single"
        self.busy, self.closed = False, False
        self.dialog: Any = None
        self.name = ui.input_field("群助手名称", value=group_name(group))
        self.name.max_length = 20
        self.status = ft.Text("", size=12, color=ui.palette.subtext, visible=False)
        width, height = min(340.0, max(180.0, float(ui.page.width or 390) - 80)), 320.0
        self.host = ft.Stack(width=width, height=height, clip_behavior=ft.ClipBehavior.NONE)
        self.local_ui = _DialogUI(ui, self.host, width, height)
        self.picker = StylePicker(self.local_ui, title="模式", choices=MODE_CHOICES,
            get_value=lambda: self.mode, on_select=self.select_mode,
            is_busy=lambda: self.busy or not self.current() or not self.is_owner())
        # The original picker appends to the application scene, below modal
        # routes. Host that same overlay inside this dialog instead. Only pointer
        # coordinates/viewport change; its open/close springs remain untouched.
        self.picker.anchor = {"left": 0.0, "top": self.mode_top, "width": width, "height": 56.0}
        pointer_down, opened = self.picker.detector.on_tap_down, self.picker.detector.on_tap
        self.picker.detector.on_tap_down = lambda event: pointer_down(self.local_event(event))
        self.picker.detector.on_tap = lambda event: opened(self.local_event(event))
        self.picker.control.left, self.picker.control.right = 0, 0
        self.picker.control.top = self.mode_top
        self.host.controls = [
            ft.Container(left=0, right=0, top=0, height=80, content=self.name),
            self.picker.control,
            ft.Container(left=0, right=0, top=158, height=68,
                         content=ft.Text(COST_TEXT, size=11.5, color=ui.palette.subtext)),
            ft.Container(left=0, right=0, top=230, height=60,
                         content=ft.Text(WAKE_TEXT, size=11.5, color=ui.palette.subtext)),
            ft.Container(left=0, right=0, top=296, height=24, content=self.status),
        ]
        self.host.on_size_change = self.resized
        self.save_button = ft.TextButton("保存", on_click=self.save)

    def current(self) -> bool:
        # 把弹窗、路由、账号及群标识作为一次设置会话，异步结果不能越过其生命周期。
        ui = self.ui
        return bool(not self.closed and self.dialog is not None and self.dialog.open
                    and not ui._stopped and not ui._secondary_closing
                    and not ui._full_account_ban and not ui._policy_pending()
                    and self.scope == ui._cache_scope() and self.phone == ui.phone
                    and self.server == ui.api.base_url
                    and (ui._secondary_stack[-1] if ui._secondary_stack else None) is self.entry
                    and (self.entry is None or not self.entry.get("closing"))
                    and getattr(ui, "_group_assistant_settings_dialog", None) is self)

    def is_owner(self) -> bool:
        info = getattr(self.ui, "active_group_info", None)
        group = (info if isinstance(info, dict) and str(info.get("id") or "") == self.group_id
                 and "owner" in info else self.group)
        return str(group.get("owner") or "") == self.phone

    def local_event(self, event: Any) -> Any:
        point = getattr(event, "local_position", None)
        return SimpleNamespace(local_position=point, global_position=(
            ft.Offset(float(point.x), self.mode_top + float(point.y)) if point is not None else None))

    def resized(self, event: Any) -> None:
        width, height = getattr(event, "width", None), getattr(event, "height", None)
        if width and height:
            self.local_ui.page.width, self.local_ui.page.height = float(width), float(height)
            self.picker.anchor.update(width=float(width))

    def refresh(self) -> None:
        if not self.current():
            return
        owner = self.is_owner()
        self.name.disabled = self.busy or not owner
        self.save_button.disabled = self.busy or not owner
        if not owner:
            self.status.value, self.status.visible = "仅群主可修改群助手设置", True
        self.picker.refresh_value()
        _paint(self.dialog)

    def select_mode(self, mode: str) -> None:
        # 本地选择只是草稿；受限模式先检查可用权益，最终仍由保存接口确认。
        if not self.current() or self.busy or mode not in dict(MODE_CHOICES):
            return
        if not self.is_owner():
            self.ui.show_snack("仅群主可修改群助手设置", True)
            self.refresh()
            return
        if mode == "chat" and not self.ui._plus_quota_state().get("is_plus"):
            self.ui.show_snack(PLUS_ONLY_TIP, True)
            return
        self.mode = mode
        self.refresh()

    def close(self, _: Any = None) -> None:
        self.closed = True
        self.picker.dispose(update=False)
        if self.dialog is not None:
            self.dialog.open = False
            _paint(self.dialog)
        if getattr(self.ui, "_group_assistant_settings_dialog", None) is self:
            self.ui._group_assistant_settings_dialog = None

    async def save(self, _: Any = None) -> None:
        # 这里保存的是群级配置。谁能开启聊天模式、何时开始监听和如何扣群主额度
        # 还要核对服务端与 jimi_group_assistant；仅改变选项的可见性不能改变执行权限。
        # 去除无效名称并复核权限，再提交服务端；只有仍在同一设置上下文才更新群摘要和关闭弹窗。
        if not self.current() or self.busy:
            return
        if not self.is_owner():
            self.ui.show_snack("仅群主可修改群助手设置", True)
            self.refresh()
            return
        raw_name = str(self.name.value or "")
        name = raw_name.strip()
        if (not 1 <= len(name) <= 20 or "@" in name
                or any(unicodedata.category(char).startswith("C") for char in raw_name)):
            self.ui.show_snack("名称需为1至20个字符，不能包含@、换行或控制字符", True)
            return
        if self.mode == "chat" and not self.ui._plus_quota_state().get("is_plus"):
            self.ui.show_snack(PLUS_ONLY_TIP, True)
            return
        self.busy = True
        self.picker.dispose(update=False)
        self.refresh()
        try:
            result = await self.ui.call_api(self.ui.api.post, "/api/set_group_ai_settings", {
                "phone": self.phone, "group_id": self.group_id,
                "ai_name": name, "ai_mode": self.mode})
            if not self.current():
                return
            if not self.is_owner():
                self.ui.show_snack("仅群主可修改群助手设置", True)
                return
            updated = result.get("group") if isinstance(result, dict) else None
            if (not isinstance(updated, dict) or str(updated.get("id") or "") != self.group_id
                    or not isinstance(updated.get("ai_name"), str) or not updated["ai_name"].strip()
                    or updated.get("ai_mode") not in {"single", "chat"}):
                raise ValueError("Invalid group response")
            self.ui._apply_group_assistant_settings(self.group, updated)
            self.close()
            self.ui.show_snack("群助手设置已保存")
        except Exception as exc:
            if self.current():
                code = str(getattr(exc, "code", ""))
                if code == "PLUS_REQUIRED" or (code in {"403", "HTTP_403"} and self.mode == "chat"):
                    self.ui.show_snack(PLUS_ONLY_TIP, True)
                else:
                    self.ui.show_snack("保存失败，请稍后重试", True)
        finally:
            self.busy = False
            self.refresh()


def open_settings(ui: Any, group: dict[str, Any]) -> None:
    # 先关闭旧设置与选择器，再创建新的弹窗实例；把外部 dismiss 与内部资源释放串起来。
    if (ui._stopped or ui._secondary_closing or ui._full_account_ban or ui._policy_pending()
            or not ui.phone or not str(group.get("id") or "")):
        return
    previous = getattr(ui, "_group_assistant_settings_dialog", None)
    if previous is not None:
        if previous.current() and previous.group_id == str(group["id"]):
            return
        previous.close()
    state = _Settings(ui, group)
    ui._group_assistant_settings_dialog = state
    state.dialog = ui.show_dialog("群助手设置", state.host,
        [ft.TextButton("取消", on_click=state.close), state.save_button], scrollable=True)
    managed_dismiss = state.dialog.on_dismiss

    async def dismissed(event: Any) -> None:
        state.close()
        if managed_dismiss is not None:
            result = managed_dismiss(event)
            if inspect.isawaitable(result):
                await result

    state.dialog.on_dismiss = dismissed
    state.refresh()


__all__ = ["group_name", "settings_link", "open_settings"]
