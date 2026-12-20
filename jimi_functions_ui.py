# 功能库在手机端的网格、管理页和下载进度协调。
# 签名/解包由 FunctionLibrary 完成；UI 保持账号范围的库实例，工作线程进度通过事件循环回填。

"""Download manager and native launch actions for the user's selected functions."""
from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
import weakref
from collections import deque

import flet as ft
from jimi_feature_flags_ui import allowed

from jimi_functions_client import FunctionLibrary
from jimi_function_access import FunctionAccess, FunctionAccessError, DATA_METHODS
from jimi_function_effects import FunctionEffects
from jimi_functions_protocol import FUNCTION_CATALOG_PATH, FUNCTION_PERMISSIONS
from jimi_ui_tokens import dialog_tokens
import jimi_compose_ui as compose


class Functions:
    def __init__(self, ui):
        self.ui = ui
        self._scope = None
        self._library = None
        self._libraries = weakref.WeakValueDictionary()
        self._panels = weakref.WeakValueDictionary()
        self._busy = set()
        self._management = None
        self._downloading = False
        self._row_state = None
        self._rows = []
        self.grid_revision = 0
        self.access = FunctionAccess(ui)
        self.effects = FunctionEffects(ui)
        self._active = None
        self._closing = False
        self._overlay = None
        self._overlay_key = None
        self._pet_position = None
        self._launching = False
        self._launch_epoch = 0
        self._pending_theme_refresh = False

    def library(self):
        # 按当前 scope 缓存库对象；账号与服务器变化后使用新的私有安装目录。
        scope = self.ui._cache_scope()
        if scope != self._scope:
            if self._scope is not None:
                self.shutdown()
            import jimi_update_boot
            try:
                public_key = jimi_update_boot.public_key()
            except (OSError, ValueError):
                public_key = None
            library = self._libraries.get(scope)
            if library is None:
                library = FunctionLibrary(self.ui.store.root, scope, self.ui.api.base_url, public_key)
                self._libraries[scope] = library
            self._scope, self._library = scope, library
        return self._library

    def rows(self):
        library = self.library()
        if self._row_state is not library.state:
            self._rows = [{"id": row["id"], "name": row["name"], "icon": row["icon"]}
                          for row in library.installed()]
            self._row_state = library.state
        return self._rows

    def panel(self, *, padding=16, radius=18):
        ui = self.ui
        if not allowed(ui, "functions") or compose.enabled(ui):
            return ft.Container(visible=False)
        body = ft.Container()
        body.content = self._grid()
        panel = ui.card(ft.Column(tight=True, spacing=12, controls=[
            ft.Text("功能", size=15, weight=ft.FontWeight.W_600, color=ui.palette.text),
            body]), padding=padding, radius=radius)
        self._panels[id(body)] = body
        return panel

    def _grid(self):
        ui, rows = self.ui, self.rows()
        if getattr(ui, "_functions_grid_ready", False):
            from jimi_modern_ui import FunctionsGrid
            scope = ui._cache_scope()
            async def action(event):
                if scope != ui._cache_scope():
                    return
                try:
                    value = json.loads(event.payload)
                    name = value.get("action")
                    if name == "open":
                        await self.open_function(value.get("id"))
                    elif name == "remove":
                        self.remove(value.get("id"))
                    elif name == "reorder":
                        self.reorder(value.get("order"))
                except (ValueError, TypeError, OSError) as exc:
                    ui.show_snack(str(exc), True)
                    self.refresh()
            return FunctionsGrid(items=rows, dark=ui.dark, accent=ui.palette.accent, on_action=action)
        if not rows:
            return ft.Text("在“我的”页面的功能管理中添加功能", size=13, color=ui.palette.subtext)
        tiles = []
        for row in rows:
            fallback = ft.Icon(ft.Icons.EXTENSION_ROUNDED, size=28, color=ui.palette.accent)
            tiles.append(ft.Container(width=68, on_click=lambda _, identifier=row["id"]:
                ui.page.run_task(self.open_function, identifier),
                content=ft.Column(tight=True, spacing=7, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[ft.Container(width=50, height=50, border_radius=15,
                        bgcolor=ui.palette.active, alignment=ft.Alignment.CENTER,
                        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                        content=ft.Image(src=row["icon"], width=50, height=50, fit=ft.BoxFit.COVER,
                            cache_width=144, cache_height=144, error_content=fallback) if row["icon"] else fallback),
                        ft.Text(row["name"], size=12, color=ui.palette.text, max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS, text_align=ft.TextAlign.CENTER)])))
        return ft.Row(wrap=True, spacing=12, run_spacing=14, controls=tiles)

    def refresh(self, *, reset_grid=False):
        ui = self.ui
        if ui._stopped:
            return
        for panel in list(self._panels.values()):
            if not reset_grid and getattr(panel.content, "_c", None) == "JimiFunctionsGrid":
                panel.content.items = self.rows()
            else:
                panel.content = self._grid()
            try:
                panel.update()
            except (RuntimeError, AssertionError):
                pass
        compose.sync(ui)
        render = self._management
        if render:
            render()

    def reorder(self, order):
        try:
            self.library().reorder(order)
        except (ValueError, OSError):
            self.grid_revision += 1
            self.refresh(reset_grid=True)
            raise
        self.refresh()

    def remove(self, identifier, *, uninstall=False):
        if not isinstance(identifier, str):
            return
        try:
            if uninstall:
                self.revoke(identifier)
            self.library().remove(identifier, uninstall=uninstall)
            self.refresh()
            self.ui.show_snack("已卸载功能" if uninstall else "已从首页移除")
        except (OSError, ValueError) as exc:
            self.ui.show_snack(str(exc), True)

    async def open_function(self, identifier):
        # 在工作线程完成离线包校验；返回后核对页面、账号、协议与封禁状态，再交给原生打开。
        if not allowed(self.ui, "functions"):
            return
        ui = self.ui
        if (not isinstance(identifier, str) or self._launching or identifier in self._busy or ui._policy_pending()
                or ui._full_account_ban or not ui.phone):
            return
        if not getattr(ui, "_function_viewer_ready", False):
            ui.show_snack("请安装支持功能库的新版 JIMI", True)
            return
        scope, library = ui._cache_scope(), self.library()
        original_page = ui._secondary_stack[-1] if ui._secondary_stack else None
        original_tab = ui.active_tab
        self._launching = True
        self._launch_epoch += 1
        epoch = self._launch_epoch
        self._busy.add(identifier)
        try:
            arguments = await asyncio.to_thread(library.opening, identifier)
            if ((arguments["permissions"] and getattr(ui, "_function_sdk", 0) < 1)
                    or ("personalization.read" in arguments["permissions"]
                        and not getattr(ui, "_function_personalization_ready", False))):
                raise ValueError("此功能需要新版权限接口，请安装新版 JIMI")
            page = ui._secondary_stack[-1] if ui._secondary_stack else None
            if (epoch == self._launch_epoch and scope == ui._cache_scope() and not ui._stopped and not ui._full_account_ban
                    and allowed(ui, "functions") and not ui._policy_pending()
                    and page is original_page and ui.active_tab == original_tab):
                self._end_session()
                service = ui._motion_service()
                session = self.access.begin(arguments)
                # 功能 ID 用于识别产品，摘要锁定这份包，token 只对应这一次打开。
                # 即使连续打开同一版本，也要让上一窗口的关闭和结果回传只命中旧 token。
                token = uuid.uuid4().hex
                active = {"id": token, "session": session, "opening": arguments,
                          "service": service, "task": None}
                self._active = active
                result = await service.open_function(root=arguments["root"], entry=arguments["entry"],
                    name=arguments["name"], session_id=token, function_id=arguments["id"],
                    version=arguments["version"],
                    digest=arguments["sha256"], permissions=arguments["permissions"],
                    sdk_version=arguments["sdk_version"], appearance=dialog_tokens(ui.palette))
                if not isinstance(result, dict) or result.get("opened") is not True:
                    self._end_session()
                    raise ValueError("功能暂时无法打开，请重试")
                if scope == ui._cache_scope() and not ui._stopped:
                    from jimi_personalization import record_text
                    record_text(ui, "feature", arguments["name"])
                if result.get("session_id") != token:
                    # 旧原生客户端仍能运行零权限 HTML，但不得假装拥有授权桥。
                    self._end_session()
                    if arguments["permissions"]:
                        raise ValueError("此功能需要新版权限接口，请安装新版 JIMI")
                elif self._active is active:
                    active["task"] = ui.page.run_task(self._pump, active)
        except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
            if self._active and self._active["session"].function_id == identifier:
                self._end_session()
            if scope == ui._cache_scope():
                ui.show_snack(str(exc), True)
        finally:
            self._busy.discard(identifier)
            self._launching = False

    def _end_session(self):
        """撤销读取凭证并关闭原生端口；界面效果由独立的显式恢复流程管理。"""
        active, self._active = self._active, None
        self.access.close_all()
        if active:
            task = active.get("task")
            if task:
                task.cancel()
            async def close():
                try:
                    await active["service"].close_function(active["id"])
                except (OSError, ValueError, RuntimeError, TimeoutError):
                    pass
            self.ui.page.run_task(close)

    def shutdown(self):
        # 真实断开、账号切换或管理员关闭功能库时收回全部能力；普通 Activity 暂停不走这里。
        self._closing = True
        self._launch_epoch += 1
        try:
            self._end_session()
            self.effects.close()
        finally:
            self._closing = False

    def revoke(self, identifier=None):
        active = self._active
        if active and (identifier is None or active["session"].function_id == identifier):
            self._end_session()
        self.effects.restore(function_id=identifier)

    def refresh_effects(self):
        """把受控视觉数据映射到共享组件和两个悬浮槽，不遮挡整屏触摸。"""
        ui = self.ui
        previous_accent = ui.palette.accent
        ui.palette = ui._make_palette()
        if previous_accent != ui.palette.accent:
            self._pending_theme_refresh = True
            ui._primary_scene_key = None
            ui._primary_mine_key = None
        ui._ui_components.refresh_function_surfaces()
        overlay = self._overlay
        decoration = getattr(ui, "_function_decoration", None)
        pet = getattr(ui, "_function_pet", None)
        key = json.dumps([decoration, pet, getattr(ui, "_function_motion_override", {})], sort_keys=True)
        if key != self._overlay_key:
            self._overlay_key = key
            if overlay is not None and overlay in ui.page.overlay:
                ui.page.overlay.remove(overlay)
            self._overlay = None
            controls = []
            if decoration:
                slot = decoration["slot"]
                position = {"left" if slot.endswith("left") else "right": 12,
                            "top" if slot.startswith("top") else "bottom": 48 if slot.startswith("top") else 112}
                controls.append(ft.TransparentPointer(content=ft.Container(
                    width=decoration["width"], height=decoration["height"], opacity=decoration["opacity"],
                    content=ft.Image(src=decoration["src"], fit=ft.BoxFit.CONTAIN,
                        cache_width=384, cache_height=384, exclude_from_semantics=True)), **position))
            if pet:
                width, height = pet["width"], pet["height"]
                viewport_w, viewport_h = float(ui.page.width or 390), float(ui.page.height or 844)
                x, y = self._pet_position or (viewport_w - width - 20, viewport_h - height - 140)
                tile = ft.Container(width=width, height=height + 26,
                    left=max(4, min(x, viewport_w - width - 4)), top=max(36, min(y, viewport_h - height - 100)),
                    scale=1.0, animate_scale=ui._function_animation(160, ft.AnimationCurve.EASE_OUT_CUBIC))
                anchor = {}
                def drag_start(e):
                    anchor.update(x=tile.left, y=tile.top, gx=e.global_position.x, gy=e.global_position.y)
                    tile.scale = .96
                    try:
                        tile.update()
                    except (AssertionError, RuntimeError):
                        pass
                def drag(e):
                    if not anchor or self._overlay is None:
                        return
                    tile.left = max(4, min(anchor["x"] + e.global_position.x - anchor["gx"],
                                           float(ui.page.width or 390) - width - 4))
                    tile.top = max(36, min(anchor["y"] + e.global_position.y - anchor["gy"],
                                           float(ui.page.height or 844) - height - 40))
                    self._pet_position = (tile.left, tile.top)
                    try:
                        tile.update()
                    except (AssertionError, RuntimeError):
                        pass
                def release(_):
                    tile.scale = 1.0
                    try:
                        tile.update()
                    except (AssertionError, RuntimeError):
                        pass
                picture = ft.GestureDetector(on_pan_start=drag_start, on_pan_update=drag,
                    on_pan_end=release, on_pan_cancel=release, drag_interval=16,
                    content=ft.Image(src=pet["src"], width=width, height=height, fit=ft.BoxFit.CONTAIN,
                                     cache_width=384, cache_height=384, semantics_label="功能桌宠，可拖动"))
                tile.content = ft.Column(spacing=0, controls=[
                    ft.Container(height=26, alignment=ft.Alignment.CENTER_RIGHT,
                        content=ft.IconButton(icon=ft.Icons.CLOSE_ROUNDED, icon_size=16, width=26, height=26,
                            tooltip="关闭桌宠", on_click=lambda _: self.effects.restore(permission="pet.show"))), picture])
                controls.append(tile)
            if controls:
                self._overlay = ft.Stack(expand=True, controls=controls, clip_behavior=ft.ClipBehavior.NONE)
                ui.page.overlay.append(self._overlay)
        if self._closing or ui._stopped:
            try:
                ui.page._overlay.update()
            except (AttributeError, AssertionError, RuntimeError):
                pass
            return
        if self._pending_theme_refresh:
            self._pending_theme_refresh = False
            ui.configure_page()
            # 颜色改变一次才重建根页面；不调用会跳进外观页的 refresh_appearance_in_place。
            ui._primary_scene_key = None
            ui._primary_mine_key = None
            ui.show_primary(ui.active_tab, animate=False)
        try:
            ui.page.update()
        except (AssertionError, RuntimeError):
            pass

    async def _pump(self, active):
        """仅功能窗口存在时轮询有界队列；网页从来不能提交自己的授权快照。"""
        session, service, token = active["session"], active["service"], active["id"]
        pending = deque()
        failures = 0
        try:
            while self._active is active and not session.closed:
                try:
                    state = await service.function_events(token)
                except (OSError, RuntimeError, TimeoutError):
                    # 熄屏或系统挂起时原生桥可能短暂无响应；一次超时不等于用户关闭了功能页。
                    failures += 1
                    if failures >= 20:
                        break
                    await asyncio.sleep(.5)
                    continue
                failures = 0
                if self._active is not active or not state.get("active"):
                    break
                if (not allowed(self.ui, "functions") or session.scope != self.ui._cache_scope()
                        or self.ui._stopped or self.ui._full_account_ban or self.ui._policy_pending()):
                    self.effects.restore()
                    break
                events = state.get("events", [])
                if not isinstance(events, list) or len(events) + len(pending) > 24:
                    break
                pending.extend(events)
                granted = state.get("granted", [])
                # 撤销优先于待处理读取/写入。全部事件均来自原生端，不接受网页伪造内部方法。
                ordinary = deque()
                while pending:
                    event = pending.popleft()
                    if event.get("method") == "__share__":
                        session.close()
                        await service.close_function(token)
                        if self._active is active:
                            self._active = None
                            self.share(active["opening"])
                        return
                    elif event.get("method") == "__permission_revoked__":
                        self.effects.restore(permission=event.get("params", {}).get("permission"),
                                             function_id=session.function_id)
                    else:
                        ordinary.append(event)
                pending = ordinary
                if not pending:
                    await asyncio.sleep(.25)
                    continue
                event = pending.popleft()
                method, params, request_id = event.get("method"), event.get("params", {}), event.get("id")
                # 每轮处理一个常规请求，其余留到下一轮。等待本地数据期间可能又收到
                # 新事件，下面二次查询时必须把它们放回 pending，否则网页会等不到应答。
                if not isinstance(request_id, str) or not request_id:
                    break
                try:
                    session.check(method, granted)
                    if method in DATA_METHODS:
                        if method != "personalization.get":
                            result = await asyncio.to_thread(session.dispatch, method, params, granted=granted)
                        # 读取可能跨越一次撤销/退出；在回传前重新询问原生授权，禁止迟到信息泄露。
                        fresh = await service.function_events(token)
                        if not fresh.get("active") or self._active is not active:
                            break
                        incoming = fresh.get("events", [])
                        if not isinstance(incoming, list) or len(incoming) + len(pending) > 24:
                            break
                        pending.extend(incoming)
                        session.check(method, fresh.get("granted", []))
                        if method == "personalization.get":
                            # Live preferences and profile dictionaries belong to the UI loop.
                            result = session.dispatch(method, params, granted=fresh.get("granted", []))
                    else:
                        # 主线程执行经过验证的短小 UI 操作，不允许网页运行任意宿主代码。
                        result = self.effects.dispatch(session, active["opening"], method, params, granted=granted)
                    await service.function_result(token, request_id, result=result)
                except FunctionAccessError as exc:
                    await service.function_result(token, request_id, error={"code": exc.code, "message": str(exc)})
                except (OSError, ValueError, RuntimeError, TypeError):
                    await service.function_result(token, request_id,
                        error={"code": "OPERATION_FAILED", "message": "功能操作暂时无法完成"})
        except (OSError, ValueError, RuntimeError, TimeoutError):
            pass
        finally:
            session.close()
            pending.clear()
            if self._active is active:
                self._active = None
                self.ui._sync_search_ai_focus()
            try:
                await service.close_function(token)
            except (OSError, ValueError, RuntimeError, TimeoutError):
                pass

    def permission_details(self, identifier):
        ui = self.ui
        row = next((r for r in self.library().installed(include_hidden=True) if r["id"] == identifier), None)
        if not row:
            return
        def revoke(_):
            self.revoke(identifier)
            ui.show_snack("已撤销权限并恢复界面效果")
        body = ft.Column(expand=True, spacing=0, controls=[
            ui.page_header("功能权限", back=ui.go_back),
            ft.ListView(expand=True, padding=20, spacing=16, controls=[
                ft.Text(row["name"], size=22, weight=ft.FontWeight.BOLD, color=ui.palette.text),
                ft.Text("以下是功能声明的权限，实际使用时会逐项询问。关闭功能窗口后读取授权失效。",
                        color=ui.palette.subtext),
                *[ft.Text(FUNCTION_PERMISSIONS[p], color=ui.palette.text) for p in row.get("permissions", [])],
                ft.Text("已同意的外观、动效和桌宠可保留到本次 JIMI 关闭，也可以在这里立即恢复。",
                        color=ui.palette.subtext),
                ui.primary_button("撤销权限并恢复效果", revoke)])])
        ui.show_secondary(ft.Container(expand=True, bgcolor=ui.palette.bg, content=body), kind="function_permissions")

    def share(self, verified):
        """只有宿主的分享按钮能进入选人流程；网页拿不到联系人列表，也不能自行发送。"""
        ui, scope = self.ui, self.ui._cache_scope()
        if not allowed(ui, "functions") or not allowed(ui, "send_messages") or ui._stopped or ui._full_account_ban:
            return
        identifier = verified.get("id", "")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", identifier):
            return
        payload = {"kind": "function", "function_id": identifier,
                   "title": str(verified.get("name") or "JIMI 小功能")[:40],
                   "url": "", "content": "点击查看 JIMI 小功能", "query": "功能分享"}
        choices, sending = [], False
        async def send(target):
            nonlocal sending
            if (sending or scope != ui._cache_scope() or ui._stopped or ui._full_account_ban
                    or not allowed(ui, "functions") or not allowed(ui, "send_messages")):
                return
            sending = True
            ui.close_dialog()
            outgoing = ui._new_outgoing("", "share", share_data=dict(payload))
            if await ui._send_outgoing_share(outgoing, target, scope):
                if scope == ui._cache_scope():
                    ui.show_snack("已分享")
        for kind, records, key, title in (("friend", ui.friends, "phone", "nickname"),
                                          ("group", ui.groups, "id", "name")):
            if not allowed(ui, "friends" if kind == "friend" else "groups"):
                continue
            for record in records:
                target_id = str(record.get(key) or "")
                if not target_id:
                    continue
                target = {"id": target_id, "type": kind, "name": str(record.get(title) or target_id)}
                choices.append(ft.ListTile(
                    leading=ui.avatar(target["name"], str(record.get("avatar") or ""), radius=18, is_group=kind == "group"),
                    title=ft.Text(target["name"], max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    subtitle=ft.Text("群聊" if kind == "group" else "好友", size=12),
                    on_click=lambda _, item=target: ui.page.run_task(send, item)))
        if not choices:
            ui.show_snack("暂时没有可分享的好友或群聊")
            return
        ui.show_dialog("分享小功能", ft.Container(height=min(360, len(choices) * 68),
            content=ft.ListView(controls=choices, spacing=2)),
            [ft.TextButton("取消", on_click=lambda _: ui.close_dialog())])

    def open_shared(self, identifier):
        # 卡片只指向功能 ID，接收者打开自己安装的版本。因此隐藏的快捷方式仍可打开，
        # 卸载后则回到管理页。发送者的本地文件路径、授权和存储不会随卡片迁移。
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", identifier):
            return
        if not allowed(self.ui, "functions"):
            return
        if any(r["id"] == identifier for r in self.library().installed(include_hidden=True)):
            self.ui.page.run_task(self.open_function, identifier)
        else:
            # 分享的卡片不是可信安装来源；仍须从当前服务端签名目录下载并确认权限。
            self.open_management()
            self.ui.show_snack("请在功能管理中下载此功能")

    def open_management(self):
        # 管理页冻结库与 scope；下载期间保持项目忙碌标记，进度节流后切回 UI 线程。
        if not allowed(self.ui, "functions"):
            return
        ui, library = self.ui, self.library()
        if ui._full_account_ban or ui._policy_pending():
            return
        scope = ui._cache_scope()
        listing = ft.Column(spacing=10)
        status = ft.Text("", color=ui.palette.subtext, size=13)
        progress = ft.ProgressBar(value=0, color=ui.palette.accent, visible=False)
        entry = None
        fetching = False

        def current():
            return (not ui._stopped and scope == ui._cache_scope() and ui._secondary_stack
                    and ui._secondary_stack[-1] is entry and entry is not None and not entry.get("closing"))

        def paint():
            if current():
                try:
                    ui.page.update()
                except (AssertionError, RuntimeError):
                    pass

        def render():
            if not current():
                return
            installed = {r["id"]: r for r in library.installed(include_hidden=True)}
            active = {r["id"] for r in library.installed()}
            available = {r["id"]: r for r in library.catalog}
            rows = list(available.values()) + [r for k, r in installed.items() if k not in available]
            controls = []
            for row in rows:
                identifier = row["id"]
                saved = installed.get(identifier)
                latest = available.get(identifier)
                update = bool(saved and latest and saved["sha256"] != latest["sha256"])
                async def install(_, identifier=identifier):
                    await download(identifier)
                buttons = []
                if saved and identifier not in active:
                    def add(_, identifier=identifier):
                        if current():
                            library.add(identifier)
                            self.refresh()
                    buttons.append(ft.TextButton("添加", on_click=add))
                if not saved or update:
                    buttons.append(ft.TextButton("更新" if update else "下载", on_click=install,
                                                 disabled=self._downloading))
                if saved:
                    buttons.append(ft.TextButton("权限", on_click=lambda _, identifier=identifier:
                                                  self.permission_details(identifier) if current() else None))
                    buttons.append(ft.TextButton("打开", on_click=lambda _, identifier=identifier:
                                                  ui.page.run_task(self.open_function, identifier)))
                    buttons.append(ft.TextButton("卸载", on_click=lambda _, identifier=identifier:
                                                  self.remove(identifier, uninstall=True) if current() else None,
                                                 disabled=self._downloading))
                tag = "可更新" if update else ("已安装" if saved else "可下载")
                cover = library.cover_source(row)
                placeholder = ft.Icon(ft.Icons.EXTENSION_ROUNDED, size=28, color=ui.palette.accent)
                # 与搜索页网格同一组图标框尺寸/圆角，封面统一铺满并居中裁切。
                thumbnail = ft.Container(width=50, height=50, border_radius=15,
                    bgcolor=ui.palette.active, alignment=ft.Alignment.CENTER,
                    clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                    content=ft.Image(src=cover, width=50, height=50, fit=ft.BoxFit.COVER,
                        cache_width=144, cache_height=144, error_content=placeholder,
                        semantics_label=f'{row["name"]}封面') if cover else placeholder)
                controls.append(ui.card(ft.Column(tight=True, spacing=6, controls=[
                    ft.Row(spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=[
                        thumbnail, ft.Column(expand=True, tight=True, spacing=5, controls=[
                            ft.Text(row["name"], weight=ft.FontWeight.W_600, color=ui.palette.text),
                            ft.Text(row.get("description") or "", size=12, color=ui.palette.subtext),
                        ]),
                    ]),
                    ft.Row(wrap=True, controls=[ft.Text(f'{row["version"]} · {row["size"] / 1024:.1f} KB · {tag}',
                        size=12, color=ui.palette.subtext), *buttons])]), padding=14))
            listing.controls = controls or [ft.Text("暂无可下载的功能", color=ui.palette.subtext)]
            paint()

        async def refresh(_=None):
            nonlocal fetching
            if fetching or not current():
                return
            fetching = True
            status.value = "正在获取功能列表…"
            paint()
            try:
                path = FUNCTION_CATALOG_PATH if getattr(ui, "_function_personalization_ready", False) else "/api/functions/catalog"
                result = await ui.call_api(ui.api.get, path)
                if not current():
                    return
                await asyncio.to_thread(library.apply_catalog, result.get("catalog"))
                if current():
                    status.value = ""
                    render()
            except (OSError, ValueError, RuntimeError) as exc:
                if current():
                    status.value = f"获取功能列表失败：{exc}"
                    paint()
            finally:
                fetching = False

        async def download(identifier):
            if self._downloading or not current():
                return
            self._downloading = True
            self._busy.add(identifier)
            loop, last = asyncio.get_running_loop(), [0.0]
            def display(done, total):
                if current():
                    progress.value = done / total if total else 0
                    status.value = f"{done / 1024 / 1024:.2f} MB / {total / 1024 / 1024:.2f} MB"
                    paint()
            def update(done, total):
                if done == total or time.monotonic() - last[0] >= .1:
                    last[0] = time.monotonic()
                    loop.call_soon_threadsafe(display, done, total)
            progress.visible = True
            render()
            try:
                self.revoke(identifier)
                await asyncio.to_thread(library.install, identifier, update)
                if current():
                    status.value = "已添加到搜索页"
            except (OSError, ValueError, RuntimeError) as exc:
                if current():
                    status.value = str(exc)
            finally:
                self._busy.discard(identifier)
                self._downloading = False
                if current():
                    progress.visible = False
                if not ui._stopped:
                    self.refresh()

        self._management = render
        body = ft.Column(expand=True, spacing=0, controls=[
            ui.page_header("功能管理", back=ui.go_back,
                actions=[ui.round_icon_button(ft.Icons.REFRESH_ROUNDED,
                                             lambda _: ui.page.run_task(refresh), tooltip="刷新")]),
            ft.ListView(expand=True, padding=16, spacing=12, controls=[
                ft.TextButton("恢复功能界面效果", on_click=lambda _: self.revoke() if current() else None),
                status, progress, listing])])
        ui.show_secondary(ft.Container(expand=True, bgcolor=ui.palette.bg, content=body), kind="functions")
        entry = ui._secondary_stack[-1]
        render()
        ui.page.run_task(refresh)

    def closed(self):
        # 解除管理页回调引用，页面关闭后后台下载可收尾，但不得再刷新旧控件。
        self._management = None
