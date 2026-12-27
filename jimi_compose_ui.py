# Android Compose 主界面的 Python 数据与动作桥。
# 原生层拥有布局和主导航表现；Python 发布有限 JSON 模型并继续调用现有业务入口。
# 控制器绑定账号 scope 与页面宿主，异步动作返回后只更新仍属于自己的主界面。

"""Android Compose presentation bridge; business operations stay in MobileUI.

There are no frame callbacks here. The native view owns gestures, springs and
page motion. This module transports durable state and validates user actions.
"""
from __future__ import annotations

import importlib
import asyncio
import json
import math
import secrets
import time
from typing import Any
from urllib.parse import urlparse

import flet as ft
from jimi_feature_flags_ui import allowed

TABS = ("chat", "search", "mine")


def _safe_insets(ui: Any) -> dict[str, float]:
    # Flet media padding is already in logical pixels and reflects the current
    # safe region. Keyboard view_insets must not become navigation padding.
    # 把平台安全区和键盘遮挡转换为有限非负数，避免异常媒体指标进入原生布局。
    padding = (getattr(getattr(ui.page, "media", None), "padding", None)
               if getattr(ui, "_compose_edge_to_edge_ready", False) else None)
    result = {}
    for side in ("top", "left", "right", "bottom"):
        try:
            source = padding
            if (side == "bottom" and padding is not None
                    and getattr(ui, "_keyboard_fixed_viewport_ready", False)):
                source = getattr(getattr(ui.page, "media", None), "view_padding", None) or padding
            value = float(getattr(source, side, 0) or 0)
        except (TypeError, ValueError, OverflowError):
            value = 0.0
        result[side] = value if math.isfinite(value) and value >= 0 else 0.0
    return result


def enabled(ui: Any) -> bool:
    return bool(getattr(ui, "liquid_ui", False) and getattr(ui, "_compose_primary_ready", False)
                and not getattr(ui, "oxygen_active", False))


def current(ui: Any) -> Any:
    controller = getattr(ui, "_compose_primary", None)
    return controller if controller is not None and controller.current() else None


def sync(ui: Any) -> None:
    controller = current(ui)
    if controller is not None:
        controller.sync()


def sync_geometry(ui: Any) -> None:
    controller = current(ui)
    if controller is not None:
        controller.sync_geometry()


def search_results(ui: Any, query: str, results: list[dict]) -> bool:
    snapshot = [dict(item) for item in results]
    ui._compose_last_search = (ui._cache_scope(), query, snapshot, "")
    controller = current(ui)
    if controller is None:
        return False
    controller.results = snapshot
    controller.result_query = query
    controller.result_generation += 1
    controller.searched = True
    controller.error = ""
    controller.sync()
    return True


def has_search_results(ui: Any) -> bool:
    controller = current(ui)
    if controller is not None:
        return controller.searched
    previous = getattr(ui, "_compose_last_search", None)
    return bool(previous is not None and previous[0] == ui._cache_scope())


def search_home(ui: Any) -> None:
    """回到公告与小功能首页：清掉本次搜索的覆盖层状态，但保留输入框里的文字。"""
    ui._compose_last_search = None
    controller = current(ui)
    if controller is None:
        return
    controller.results = []
    controller.result_query = ""
    controller.result_generation += 1
    controller.searched = False
    controller.error = ""
    controller.sync()


def search_error(ui: Any, message: str) -> None:
    ui._compose_last_search = (ui._cache_scope(), ui.search_draft, [], message)
    controller = current(ui)
    if controller is not None:
        controller.results = []
        controller.result_query = ui.search_draft
        controller.result_generation += 1
        controller.searched = True
        controller.error = message
        controller.sync()


def dismiss_focus(ui: Any) -> bool:
    controller = current(ui)
    if controller is None:
        return False
    ui.aurora_active = False
    controller.dismiss_focus += 1
    controller.sync()
    return True


def show_primary(ui: Any, tab: str, version: str, *, native_event: bool = False) -> bool:
    # 能力就绪时建立或复用 Compose 控制器，同时让现有主页面状态与导航选择保持一致。
    if not enabled(ui):
        return False
    controller = current(ui)
    if controller is None:
        controller = Controller(ui, version)
        ui._compose_primary = controller
        controller.mount()
    ui.active_tab = tab
    ui._primary_current = ui._primary_panes[tab]
    ui._navigation_transitioning = native_event
    ui.bottom_nav.visible = False
    if native_event:
        # Native selection/physics has already started. Acknowledge without
        # walking offstage Flutter trees or rebuilding the complete data model.
        controller.sync_navigation()
        ui.page.run_task(controller.after_navigation, controller.nav_ack)
        return True
    ui._flush_primary_content()
    controller.sync(update=False)
    ui.page.update()
    ui._performance.sync_native()
    if tab == "chat":
        ui.page.run_task(ui.refresh_contacts, False)
    return True


class Controller:
    def __init__(self, ui: Any, version: str) -> None:
        # generation 标识本次原生宿主挂载，nav_ack 排序同一宿主内的导航；两者都不是账号认证凭据。
        self.ui, self.version = ui, version
        self.scope = ui._cache_scope()
        self.host = ui.screen_host
        self.generation = secrets.token_hex(12)
        self.nav_ack = self.revision = self.dismiss_focus = self.result_generation = 0
        self._native_motion_serial = -1
        self._finished_navigation = -1
        self._sync_pending = False
        self._media_timer: asyncio.TimerHandle | None = None
        self._missing_avatars: set[str] = set()
        self.results: list[dict] = []
        self.result_query = ""
        self.searched = False
        self.error = ""
        previous = getattr(ui, "_compose_last_search", None)
        if previous is not None and previous[0] == self.scope:
            self.result_query = previous[1]
            self.results, self.error = previous[2:]
            self.searched = True
        self.busy: set[str] = set()
        self.control = None
        self._model: dict = {}
        self._content_previous: dict = {}
        self._content_revision = 0

    def current(self) -> bool:
        # 控件归属、账号和主页面宿主一起决定有效期；旧控制器不能只凭同一 tab 继续更新。
        ui = self.ui
        return (enabled(ui) and not ui._stopped and self.scope == ui._cache_scope()
                and self.host is ui.screen_host and self.control is not None
                and ui.screen_host.content is self.control)

    def mount(self) -> None:
        ui = self.ui
        # These offstage controls retain existing search/account callback targets.
        # They never paint or tick; the visible primary pages are all Compose.
        ui._primary_panes = {tab: ft.Container(expand=True,
            content=ft.Semantics(hidden=True, content=ui._primary_view(tab))) for tab in TABS}
        ui._primary_stack = ft.Stack(expand=True, controls=list(ui._primary_panes.values()))
        ui._primary_scene_key = (self.scope, "compose", self.generation)
        ui._primary_parked = set()
        native = importlib.import_module("jimi_liquid_glass")
        self.control = native.ComposePrimary(expand=True, legacy_content=ui._primary_stack,
                                            on_action=self.action)
        ui.screen_host.content = self.control
        scene = getattr(ui, "_scene_host", None)
        if getattr(scene, "_c", "") == "JimiSceneStack":
            # Platform views cannot be copied into a Flutter image texture.
            scene.platform_primary = True

    def media(self, value: Any) -> str:
        url = self.ui.api.absolute_media_url(str(value or ""))
        # Same account-scoped cache as Flutter: offline avatars remain visible.
        if url:
            source = str(self.ui._media_source(url) or "")
            # Let the existing Python downloader own HTTP, credentials, retries
            # and disk cleanup. Compose receives only the finished local image.
            if urlparse(source).scheme in {"http", "https"}:
                self._missing_avatars.add(url)
                return ""
            return source
        return ""

    def rows(self, group: bool) -> list[dict]:
        ui = self.ui
        result = []
        anchors = set()
        for row in (ui.groups if group else ui.friends):
            unread, mention = int(row.get("unread_count") or 0), int(row.get("mention_count") or 0)
            flight_id = ui._chat_avatar_flight_id(row, group)
            result.append({"id": str(row.get("id") if group else row.get("phone") or ""),
                "flight_id": "" if flight_id in anchors else flight_id,
                "name": str(row.get("name") or "群聊") if group else ui._chat_display_name(row),
                "avatar": self.media(row.get("avatar")),
                "subtitle": f"{int(row.get('member_count') or len(row.get('members', [])))} 位成员" if group else "",
                "badge": f"@ {mention}" if mention else str(min(unread, 99)) if unread else ""})
            anchors.add(flight_id)
        return result

    def model(self) -> dict:
        # 从当前联系人、功能开关、搜索结果和调色板投影展示模型；不把完整业务对象交给原生。
        ui = self.ui
        self._missing_avatars.clear()
        status = getattr(ui, "_contacts_status", None)
        # 新增原生菜单至少检查三处：此处是否传入可见状态，Android 是否绘制并返回动作，
        # action 是否在当前页和当前权限下分派。只改普通 Flet 菜单不会自动改变原生主页面。
        return {"generation": self.generation, "nav_ack": self.nav_ack,
            "features": ui._feature_flags.effective() if hasattr(ui, "_feature_flags") else {},
            "edition_switch": ui.feature_enabled("edition_switch"),
            "secure_group_entry": ui._secure_groups.visible,
            "tab": TABS.index(ui.active_tab) if ui.active_tab in TABS else 0,
            "safe_insets": _safe_insets(ui),
            "dark": ui.dark, "accent": ui.palette.accent, "advanced": ui.advanced_material_active,
            "wallpaper": ui._wallpaper_path() or "", "version": self.version,
            "nickname": ui.session.get("nickname") or "用户",
            # The profile badge only needs membership. Looking up the selected
            # model here can open the on-disk quota counter on every UI refresh.
            "plus_active": bool(ui._quota_state_for_profile(None, self.scope)["is_plus"]),
            "phone": ui.phone,
            "avatar": self.media(ui.session.get("avatar")),
            "friends": self.rows(False) if allowed(ui, "friends") else [],
            "groups": self.rows(True) if allowed(ui, "groups") else [],
            "contact_tab": int(ui.contact_mode == "groups"), "requests": len(ui.pending_friend_requests()),
            "contacts_loading": bool(status and status.controls[0].visible),
            "contacts_error": str(status.controls[1].value or "") if status else "",
            "query": ui.search_draft, "dismiss_focus": self.dismiss_focus,
            "announcement": ui._announcement_display_text() if allowed(ui, "announcement") else "",
            "functions": ui._functions.rows() if allowed(ui, "functions") else [],
            "functions_revision": ui._functions.grid_revision,
            "searched": self.searched, "search_error": self.error,
            "search_loading": "search" in self.busy or bool(ui._normal_search_pending),
            "result_generation": self.result_generation,
            "result_query": self.result_query,
            "web_available": bool(getattr(ui, "_embedded_browser_ready", False)),
            "results": [{"title": str(row.get("title") or ui.search_draft),
                         "domain": urlparse(str(row.get("url") or "")).netloc,
                         "favorite": ui.is_favorite("result", row)} for row in self.results] if allowed(ui, "local_search") else []}

    def media_ready(self, url: str) -> None:
        # Neighboring avatars often finish together. Publish their paths in
        # one model rather than walking both directories for every download.
        if url in self._missing_avatars and self._media_timer is None:
            self._media_timer = asyncio.get_running_loop().call_later(0.075, self.sync)

    def sync(self, update: bool = True) -> None:
        if self._media_timer is not None:
            self._media_timer.cancel()
            self._media_timer = None
        if not self.current():
            return
        if update and self.ui._navigation_transitioning:
            self._sync_pending = True
            return  # Coalesce data/model work until native page motion settles.
        self._sync_pending = False
        self._publish(self.model(), update=update)

    def sync_geometry(self) -> None:
        insets = _safe_insets(self.ui)
        if not self.current() or not self._model or insets == self._model.get("safe_insets"):
            return
        self._publish({**self._model, "safe_insets": insets})

    def sync_navigation(self) -> None:
        if not self.current():
            return
        if not self._model:
            self.sync()
            return
        self._publish({**self._model, "tab": TABS.index(self.ui.active_tab),
                       "nav_ack": self.nav_ack, "dismiss_focus": self.dismiss_focus})

    async def after_navigation(self, serial: int) -> None:
        # Read-only refreshes and offstage Flutter mutations need not compete
        # with the navigation spring. A newer tap/session owns its own refresh.
        await asyncio.sleep(0.4)
        if not self.current() or serial != self.nav_ack:
            return
        if self._native_motion_serial == serial and self.ui._navigation_transitioning:
            return  # A new client reports the real spring endpoint.
        await self._finish_navigation(serial)

    # 动画完成有两条来源：新版客户端回报运动结束，兼容路径由 after_navigation 延迟处理。
    # 先核对 serial 再解锁，用 _finished_navigation 防止同一次切换触发两次联系人刷新。
    async def _finish_navigation(self, serial: int) -> None:
        if not self.current() or serial != self.nav_ack:
            return
        self.ui._navigation_transitioning = False
        if self._finished_navigation == serial:
            return
        self._finished_navigation = serial
        if (self.ui._secondary_stack or self.ui._full_account_ban
                or self.ui._policy_pending()):
            return
        if self._sync_pending:
            self.sync()
        self.ui._flush_primary_content()
        self.ui._performance.schedule()
        if self.ui.active_tab == "chat":
            await self.ui.refresh_contacts(False)

    def _publish(self, model: dict, *, update: bool = True) -> None:
        # 完整 model 用于原生 View 重建，shell_model 只走协商过的增量协议；不要拿增量替换完整快照。
        # 序列化模型并抑制重复下发；布局/导航等增量更新保留其他字段。
        if model == self._model:
            return
        self._model = model
        self.revision += 1
        # Geometry is consumed outside the retained page content in Compose.
        # In particular keyboard/safe-area changes must not restart its lists.
        # 若将新字段归为纯布局元数据，下面 shell 的字段列表和原生端解析器也要同步修改。
        # 只在这里排除它会让小更新漏发，直到账户或内容下一次发生变化才会生效。
        content = {k: v for k, v in model.items() if k not in {
            "tab", "nav_ack", "dismiss_focus", "generation", "safe_insets"}}
        content_changed = content != self._content_previous
        if content_changed:
            self._content_previous = content
            self._content_revision += 1
        meta = {"content_revision": self._content_revision, "revision": self.revision}
        if not content_changed and getattr(self.ui, "_compose_shell_model_ready", False):
            # Keep the complete snapshot on the control for Android-view recreation.
            # An IME inset or a tab acknowledgement transports only a few scalars.
            shell = {key: model[key] for key in ("generation", "tab", "nav_ack", "dismiss_focus", "safe_insets")}
            self.control.shell_model = json.dumps({**shell, **meta}, separators=(",", ":"))
        else:
            self.control.model = json.dumps({**model, **meta}, ensure_ascii=False, separators=(",", ":"))
            if getattr(self.ui, "_compose_shell_model_ready", False):
                self.control.shell_model = ""
        if update:
            try:
                self.control.update()
            except (AssertionError, RuntimeError):
                pass  # Initial mount; the enclosing page update sends the model.

    def origin(self, payload: dict) -> None:
        # 原生点击矩形只接受四个有限数；用于转场起点，不能当作可信业务标识。
        self.ui._last_press_source = None
        bounds = payload.get("bounds")
        if (isinstance(bounds, list) and len(bounds) == 4
                and all(type(v) in (float, int) and math.isfinite(v) for v in bounds)
                and bounds[2] > 0 and bounds[3] > 0):
            self.ui._last_press_source = dict(zip(("left", "top", "width", "height"), bounds),
                timestamp=time.monotonic(), radius=22, control=None)

    async def action(self, event: Any) -> None:
        # 解析动作后重新检查账号、页面和功能开关；原生传入标识必须在当前 Python 数据中解析。
        ui = self.ui
        if not self.current():
            return
        try:
            data = json.loads(event.payload)
        except (TypeError, ValueError, AttributeError):
            return
        if not isinstance(data, dict) or data.get("generation") != self.generation:
            return
        name, payload = data.get("name"), data.get("payload", {})
        if not isinstance(name, str) or not isinstance(payload, dict):
            return
        if name == "navigation_motion":
            serial, active = payload.get("serial"), payload.get("active")
            if type(serial) is not int or type(active) is not bool or serial != self.nav_ack:
                return
            if active:
                self._native_motion_serial = serial
                self._finished_navigation = -1
                ui._navigation_transitioning = True
            elif ui._navigation_transitioning:
                self._native_motion_serial = serial
                await self._finish_navigation(serial)
            return
        if (ui._ui_switch_pending or ui._secondary_stack or ui._secondary_closing
                or ui._full_account_ban or ui._policy_pending()):
            return
        if name == "tab":
            index, serial = payload.get("index"), payload.get("serial")
            if type(index) is int and 0 <= index < 3 and type(serial) is int and serial > self.nav_ack:
                self.nav_ack = serial
                ui.aurora_active = False
                show_primary(ui, TABS[index], self.version, native_event=True)
                if index != 1 and self.searched:
                    ui.restore_search_home()
            return
        if name == "search_home":
            if ui.active_tab == "search" and allowed(ui, "search"):
                ui.restore_search_home()
            return
        feature = {"ai": "ai_search", "search": "local_search", "cleanup": "storage_cleanup",
                   "update": "updates", "function_open": "functions", "function_remove": "functions",
                   "functions_reorder": "functions", "result_favorite": "favorites",
                   "result_share": "send_messages", "result_open": "local_search"}.get(name, name)
        if not allowed(ui, feature) or not allowed(ui, ui.active_tab):
            return
        if name == "secure_groups" and ui.active_tab == "chat":
            ui._secure_groups.open()
            return
        if name == "contact_tab":
            if type(payload.get("index")) is int and payload["index"] in (0, 1):
                ui.contact_mode = "groups" if payload["index"] else "friends"
            return
        if name == "focus":
            ui.aurora_active = payload.get("active") is True
            return
        if name in {"query", "search", "ai"}:
            query = payload.get("query")
            if not isinstance(query, str):
                return
            ui.search_draft = query
            ui.aurora_input.value = query
            if name == "query":
                return
            ui.aurora_active = False
        if name == "renderer_error":
            ui._compose_primary_ready = False
            ui._compose_edge_to_edge_ready = False
            ui.show_primary(ui.active_tab, animate=False)
            ui.show_snack("原生界面通信异常，已恢复兼容界面", True)
            return
        if name == "function_open":
            await ui._functions.open_function(payload.get("id"))
            return
        if name == "function_remove":
            ui._functions.remove(payload.get("id"))
            return
        if name == "functions_reorder":
            try:
                ui._functions.reorder(payload.get("order"))
            except (OSError, ValueError) as exc:
                ui.show_snack(str(exc), True)
                ui._functions.refresh()
            return
        if name in self.busy:
            return
        self.origin(payload)
        if name == "web_search":
            if (not self.searched or "search" in self.busy or ui._normal_search_pending
                    or payload.get("result_generation") != self.result_generation
                    or payload.get("query") != self.result_query or not self.result_query):
                return
            await ui.open_network_search(self.result_query)
            return
        if name in {"chat", "profile"}:
            group = payload.get("group") is True
            rows = ui.groups if group else ui.friends
            row = next((r for r in rows if str(r.get("id") if group else r.get("phone") or "") == payload.get("id")), None)
            if row is not None:
                if name == "profile" and not group:
                    ui.open_user_profile(row)
                else:
                    flight_id = ui._chat_avatar_flight_id(row, group)
                    if name == "chat" and flight_id and payload.get("flight_id") == flight_id:
                        ui.open_chat(row, is_group=group, flight_id=flight_id)
                    else:
                        ui.open_chat(row, is_group=group)
            return
        if name == "oxygen":
            ui.switch_edition()
            return
        actions = {"account": ui.open_account_page, "appearance": ui.open_appearance_page,
            "functions": ui.open_functions_page,
            "search_preferences": ui.open_search_preferences_page,
            "history": ui.open_history_page, "favorites": ui.open_favorites_page,
            "cleanup": ui.open_storage_cleanup, "policies": ui.open_policies_page,
            "feedback": ui.open_feedback_page,
            "plus": ui.open_plus_page,
            "add_friend": ui.open_add_friend_dialog, "create_group": ui.open_create_group_dialog}
        if name in actions:
            actions[name]()
            return
        if name in {"search", "ai", "update"}:
            self.busy.add(name)
            if name == "search" and ui.search_query():
                self.result_query = str(payload.get("query") or "").strip()
                self.searched, self.error = True, ""
                self.results = []
                self.result_generation += 1
            self.sync()
            try:
                if name == "search":
                    await ui.perform_normal_search()
                elif name == "ai":
                    await ui.perform_ai_search()
                else:
                    await ui.check_mobile_update()
            finally:
                self.busy.discard(name)
                self.sync()
            return
        # 结果行的下标只在对应的一批结果内有效。相同关键词也可能刷新出不同结果，
        # 因此要检查 result_generation 再根据行号执行打开、收藏、分享。
        if name in {"result_open", "result_share", "result_favorite"}:
            index = payload.get("index")
            if (payload.get("result_generation") != self.result_generation
                    or type(index) is not int or not 0 <= index < len(self.results)):
                return
            row = dict(self.results[index])
            if name == "result_share":
                ui.open_share_result_dialog(row)
            elif name == "result_favorite":
                ui.toggle_favorite("result", row)
                self.sync()
            else:
                url = str(row.get("url") or "")
                if urlparse(url).scheme in {"http", "https"}:
                    await ft.UrlLauncher().launch_url(url)
