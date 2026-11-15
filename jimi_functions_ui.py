# 功能库在手机端的网格、管理页和下载进度协调。
# 签名/解包由 FunctionLibrary 完成；UI 保持账号范围的库实例，工作线程进度通过事件循环回填。

"""Download manager and native launch actions for the user's selected functions."""
from __future__ import annotations

import asyncio
import json
import time
import weakref

import flet as ft
from jimi_feature_flags_ui import allowed

from jimi_functions_client import FunctionLibrary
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

    def library(self):
        # 按当前 scope 缓存库对象；账号与服务器变化后使用新的私有安装目录。
        scope = self.ui._cache_scope()
        if scope != self._scope:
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
        if (not isinstance(identifier, str) or identifier in self._busy or ui._policy_pending()
                or ui._full_account_ban or not ui.phone):
            return
        if not getattr(ui, "_function_viewer_ready", False):
            ui.show_snack("请安装支持功能库的新版 JIMI", True)
            return
        scope, library = ui._cache_scope(), self.library()
        original_page = ui._secondary_stack[-1] if ui._secondary_stack else None
        original_tab = ui.active_tab
        self._busy.add(identifier)
        try:
            arguments = await asyncio.to_thread(library.opening, identifier)
            page = ui._secondary_stack[-1] if ui._secondary_stack else None
            if (scope == ui._cache_scope() and not ui._stopped and not ui._full_account_ban
                    and not ui._policy_pending() and page is original_page and ui.active_tab == original_tab):
                result = await ui._motion_service().open_function(**arguments)
                if not isinstance(result, dict) or result.get("opened") is not True:
                    raise ValueError("功能暂时无法打开，请重试")
        except (OSError, ValueError, RuntimeError) as exc:
            if scope == ui._cache_scope():
                ui.show_snack(str(exc), True)
        finally:
            self._busy.discard(identifier)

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
                    buttons.append(ft.TextButton("打开", on_click=lambda _, identifier=identifier:
                                                  ui.page.run_task(self.open_function, identifier)))
                    buttons.append(ft.TextButton("卸载", on_click=lambda _, identifier=identifier:
                                                  self.remove(identifier, uninstall=True) if current() else None,
                                                 disabled=self._downloading))
                tag = "可更新" if update else ("已安装" if saved else "可下载")
                cover = library.cover_source(row)
                placeholder = ft.Icon(ft.Icons.EXTENSION_ROUNDED, size=28, color=ui.palette.accent)
                thumbnail = ft.Container(width=56, height=56, border_radius=14,
                    bgcolor=ui.palette.active, alignment=ft.Alignment.CENTER,
                    clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                    content=ft.Image(src=cover, width=56, height=56, fit=ft.BoxFit.COVER,
                        cache_width=168, cache_height=168, error_content=placeholder,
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
                result = await ui.call_api(ui.api.get, "/api/functions/catalog")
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
            ft.ListView(expand=True, padding=16, spacing=12, controls=[status, progress, listing])])
        ui.show_secondary(ft.Container(expand=True, bgcolor=ui.palette.bg, content=body), kind="functions")
        entry = ui._secondary_stack[-1]
        render()
        ui.page.run_task(refresh)

    def closed(self):
        # 解除管理页回调引用，页面关闭后后台下载可收尾，但不得再刷新旧控件。
        self._management = None
