# 用户主动联网搜索的 Android 浏览器入口，流量独立于聊天和 AI 接口。
# 原生 Activity 持有网页、Cookie 与历史；Python 只接收导航生命周期，关闭页面时按请求 ID 或会话 ID 释放。

"""Opt-in web search; browser traffic never goes through the chat or AI API.

Only native navigation state crosses the bridge, never cookies or page content.
Opening/closing retains the search page. Older APKs/previews fail closed.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import logging
import math
import time
from typing import Any
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import flet as ft
from jimi_feature_flags_ui import allowed as feature_allowed

MAX_QUERY = 4096
SEARCH_ENGINES = (("baidu", "百度"), ("bing", "Edge（必应）"))
_logger = logging.getLogger(__name__)


class NativeBrowserLaunchError(RuntimeError):
    """Bounded diagnostic code; search text and native exception data stay local."""

    def __init__(self, code: str) -> None:
        self.code = code if code in {
            "native_browser_activity_missing", "native_browser_unavailable",
            "native_browser_launch_failed",
        } else "native_browser_launch_failed"
        super().__init__(self.code)


def preferred_engine(ui: Any) -> str:
    value = ui.store.settings.get("web_search_engine")
    return "bing" if value == "bing" else "baidu"


def search_url(query: str, engine: str = "baidu") -> str:
    # 查询始终按搜索文本编码到固定搜索引擎地址，不能作为调用者提供的 URL 或脚本执行。
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY:
        raise ValueError("请输入搜索内容（最多 4096 个字符）")
    # Treat all input as text, not a caller-supplied URL or script.
    if engine == "bing":
        return "https://cn.bing.com/search?" + urlencode({"q": query.strip()})
    return "https://www.baidu.com/s?" + urlencode({"wd": query.strip()})


def safe_web_url(value: Any) -> str:
    # 仅允许完整 HTTP(S) 地址，拒绝凭据、反斜线、控制字符与非法端口。
    if not isinstance(value, str) or len(value) > 16384 or any(ord(c) < 32 for c in value):
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in {"https", "http"} or not parsed.hostname:
            return ""
        if parsed.username is not None or parsed.password is not None or "\\" in value:
            return ""
        parsed.port
        return value
    except ValueError:
        return ""


def allowed(ui: Any) -> bool:
    return feature_allowed(ui, "web_search") and not (ui._stopped or ui._full_account_ban or ui._policy_pending()
                or ui._ui_switch_pending or ui._secondary_closing)


def footer(ui: Any, query: str) -> ft.Control:
    if not feature_allowed(ui, "web_search"):
        return ft.Container(visible=False)
    return ft.Container(padding=ft.Padding(0, 6, 0, 8), content=ft.Column(
        tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        controls=[ui.primary_button("联网搜索",
            lambda _: ui.page.run_task(open_search, ui, query),
            icon=ft.Icons.SEARCH_ROUNDED)]))


async def open_search(ui: Any, query: str) -> None:
    # 先探测原生能力再创建唯一控制器；每次 await 后检查原账号与宿主，取消时也要撤销已排队的原生启动。
    if not allowed(ui) or ui._secondary_stack or getattr(ui, "_browser_opening", False):
        return
    previous = getattr(ui, "_embedded_browser", None)
    if previous is not None:
        if previous.current():
            return  # A rapid second press must not create/reload another browser.
        detach(ui)
    try:
        url = search_url(query, preferred_engine(ui))
    except ValueError as exc:
        ui.show_snack(str(exc), True)
        return
    scope, host = ui._cache_scope(), ui.screen_host
    source = getattr(ui, "_last_press_source", None)
    source = dict(source) if isinstance(source, dict) else None
    ui._browser_opening = True
    try:
        if ui.page.platform != ft.PagePlatform.ANDROID:
            ui.show_snack("内嵌浏览器需要在 Android 安装版中使用", True)
            return
        service = None
        try:
            service = ui._motion_service()
            if not getattr(ui, "_native_browser_ready", False):
                caps = await service.motion_capabilities(timeout=1.5)
                ui._native_browser_ready = caps.get("native_browser") is True
                if "embedded_browser" in caps:
                    ui._embedded_browser_ready = caps.get("embedded_browser") is True
        except Exception:
            ui._native_browser_ready = False
        if (not allowed(ui) or scope != ui._cache_scope() or host is not ui.screen_host
                or ui._secondary_stack):
            return
        if getattr(ui, "_native_browser_ready", False):
            await ui.dismiss_search_input(wait_for_focus=False)
            if (not allowed(ui) or scope != ui._cache_scope() or host is not ui.screen_host
                    or ui._secondary_stack):
                return
            controller = NativeBrowserPage(ui, service)
            ui._embedded_browser = controller
            try:
                await controller.open(query.strip(), url)
            except asyncio.CancelledError:
                # Flet timing out/cancelling the invoke does not cancel an
                # already queued Android launch. Release the Python owner now,
                # then tombstone its request even if cancellation arrives twice.
                controller.release()
                cleanup = asyncio.create_task(controller.stop())
                try:
                    await asyncio.wait_for(asyncio.shield(cleanup), 2.5)
                except (Exception, asyncio.CancelledError):
                    pass  # stop() itself has a bounded native invoke timeout.
                raise
            except Exception as exc:
                reason = exc.code if isinstance(exc, NativeBrowserLaunchError) else type(exc).__name__
                _logger.warning("Native browser launch failed: %s", reason)
                await controller.stop()
                if controller.current():
                    message = {
                        "native_browser_activity_missing": "安装包中的浏览器组件不完整，请安装修复版 APK",
                        "native_browser_unavailable": "浏览器尚未就绪，请回到搜索页后重试",
                    }.get(reason, "浏览器暂时无法打开，请重试")
                    ui.show_snack(message, True)
                controller.release()
            return
        if not getattr(ui, "_embedded_browser_ready", False):
            ui.show_snack("当前客户端尚未包含内嵌浏览器，请安装新增此功能后的 APK", True)
            return
        try:
            native = importlib.import_module("jimi_liquid_glass").EmbeddedBrowser
        except (ImportError, AttributeError):
            ui.show_snack("当前客户端尚未包含内嵌浏览器，请安装新版 APK", True)
            return
        await ui.dismiss_search_input(wait_for_focus=False)
        if (not allowed(ui) or scope != ui._cache_scope() or host is not ui.screen_host
                or ui._secondary_stack):
            return
        controller = BrowserPage(ui, native, query.strip(), url)
        ui._embedded_browser = controller
        if source is not None:
            source["timestamp"] = time.monotonic()
            ui._last_press_source = source
        ui.show_secondary(controller.root, kind="web_search")
        if ui._secondary_stack and ui._secondary_stack[-1].get("kind") == "web_search":
            controller.entry = ui._secondary_stack[-1]
        else:
            detach(ui)
    finally:
        ui._browser_opening = False


def intercept_back(ui: Any) -> bool:
    # True 表示返回事件已被浏览器接管，包括上一条返回命令仍在路上的情况。
    # 若在等待 WebView 历史回退时向外层返回 False，一次连按就可能退出整个搜索页。
    controller = getattr(ui, "_embedded_browser", None)
    if controller is None or not controller.current() or controller.closing:
        return False
    if not controller.navigating_back:
        controller.navigating_back = True
        ui.page.run_task(controller.back)
    return True


def detach(ui: Any) -> None:
    # 解除 Python 所有权并安排原生收尾；旧实例的停止不得关闭后来创建的新浏览器。
    controller = getattr(ui, "_embedded_browser", None)
    if controller is not None:
        controller.detached = True
        if isinstance(controller, NativeBrowserPage):
            controller.cancel_watch()
        ui._embedded_browser = None
        try:
            ui.page.run_task(controller.stop)
        except (RuntimeError, AssertionError):
            pass  # Native disposal still releases the unmounted WebView.


class NativeBrowserPage:
    """One independent Android Activity; only its lifecycle crosses Python.

    WebView progress, redirects, scrolling, toolbar and history are owned by the
    Activity, never by a retained Flet page/platform-view rebuilding cycle.
    """

    POLL_INTERVAL = 0.75

    def __init__(self, ui: Any, service: Any) -> None:
        self.ui, self.service = ui, service
        self.scope, self.host = ui._cache_scope(), ui.screen_host
        self.client_request_id = uuid4().hex
        self.session_id: str | None = None
        self.detached = self.closing = self.navigating_back = False
        self._watch_task: Any = None

    def current(self) -> bool:
        # 当前性同时依赖账号、宿主及控制器对象身份；相同搜索词并不能证明属于同一窗口。
        ui = self.ui
        return bool(not self.detached and allowed(ui) and self.scope == ui._cache_scope()
                    and self.host is ui.screen_host and not ui._secondary_stack
                    and getattr(ui, "_embedded_browser", None) is self)

    async def open(self, query: str, url: str) -> None:
        reply = await self.service.open_native_browser(
            url, query=query, dark=self.ui.dark, bgcolor=self.ui.palette.bg,
            accent=self.ui.palette.accent, text_color=self.ui.palette.text,
            client_request_id=self.client_request_id, timeout=3.5)
        session = reply.get("session_id") if isinstance(reply, dict) else None
        if isinstance(reply, dict) and reply.get("opened") is False:
            raise NativeBrowserLaunchError(reply.get("error_code"))
        if (not isinstance(reply, dict) or reply.get("opened") is not True
                or not isinstance(session, str) or not session or len(session) > 200):
            raise RuntimeError("Native browser returned an invalid session")
        self.session_id = session
        if not self.current():
            await self.stop()  # Logout/restriction may have arrived during launch.
            self.release()
            return
        self._watch_task = self.ui.page.run_task(self.watch)

    def cancel_watch(self) -> None:
        task, self._watch_task = self._watch_task, None
        if task is not None:
            task.cancel()

    def release(self) -> None:
        self.detached = True
        if getattr(self.ui, "_embedded_browser", None) is self:
            self.ui._embedded_browser = None

    async def watch(self) -> None:
        # 只轮询窗口是否关闭，避免把进度或网页内容跨桥传回；短暂通信错误不重载网页。
        try:
            while self.current() and not self.closing:
                await asyncio.sleep(self.POLL_INTERVAL)
                if not self.current() or self.closing:
                    break
                # Do not poll URL/progress/content or update the underlying UI.
                # A finite timeout also permits detach while a client is paused.
                try:
                    state = await self.service.native_browser_state(self.session_id, timeout=2)
                except Exception:
                    continue  # Transient transport loss must not reload a webpage.
                if not self.current():
                    break
                if isinstance(state, dict) and state.get("open") is False:
                    self.release()
                    return
            await self.stop()
        except asyncio.CancelledError:
            raise
        finally:
            self._watch_task = None
            # Guarded identity: an old Activity response cannot detach a newer one.
            if not self.current():
                self.release()

    async def back(self) -> None:
        # Android's Activity handles web history itself. This is the outer app's
        # explicit close path (for example when a session is revoked).
        try:
            self.closing = True
            self.cancel_watch()
            await self.stop()
            self.release()
        finally:
            self.navigating_back = False

    async def stop(self) -> None:
        # 尚未取得会话 ID 时按 client_request_id 撤销排队请求，已打开时只关闭对应原生会话。
        session = self.session_id
        try:
            if session is None:
                await self.service.cancel_native_browser_request(self.client_request_id, timeout=2)
            else:
                await self.service.close_native_browser(session, timeout=2)
        except Exception:
            pass  # Native Activity/engine disposal also destroys its WebView.


class BrowserPage:
    def __init__(self, ui: Any, native: Any, query: str, url: str) -> None:
        self.ui, self.scope = ui, ui._cache_scope()
        # Keep the launch choice while browsing results, just like the native
        # Activity. A result's domain must not switch the next search provider.
        self.search_engine = "bing" if urlsplit(url).hostname == "cn.bing.com" else "baidu"
        self.entry = None
        self.detached = self.closing = self.navigating_back = False
        self.browser = native(expand=True, url=url, dark=ui.dark,
                              bgcolor=ui.palette.bg, on_state=self.state)
        self.input = ui.input_field("搜索网页", value=query, on_submit=self.submit)
        self.input.expand = True
        self.input.height = 50
        self.input.content_padding = ft.Padding(14, 10, 4, 10)
        self.input.on_focus = lambda _: ui.page.run_task(self.show_toolbar)
        clear_button = ft.ButtonStyle(bgcolor="#00000000", padding=0)
        self.input.suffix_icon = ft.IconButton(icon=ft.Icons.REFRESH_ROUNDED,
            icon_color=ui.palette.text, icon_size=21, width=40, height=40,
            style=clear_button, tooltip="刷新网页", on_click=self.reload)
        self.toolbar_hidden = False
        self.toolbar = ft.Container(height=64, opacity=1,
            animate=ft.Animation(320, ft.AnimationCurve.EASE_OUT_CUBIC),
            animate_opacity=ft.Animation(220, ft.AnimationCurve.EASE_OUT_CUBIC),
            clip_behavior=ft.ClipBehavior.HARD_EDGE, padding=ft.Padding(10, 6, 14, 8),
            content=ft.Row(spacing=8, controls=[
                ft.IconButton(icon=ft.Icons.ARROW_BACK_IOS_NEW_ROUNDED,
                    icon_color=ui.palette.text, icon_size=20, width=38, height=40,
                    style=clear_button, tooltip="返回", on_click=lambda _: ui.go_back()),
                self.input]))
        self.progress = ft.ProgressBar(value=0, height=3, color=ui.palette.accent)
        self.error_text = ft.Text("", color=ui.palette.subtext, text_align=ft.TextAlign.CENTER)
        self.error = ft.Container(visible=False, expand=True, bgcolor=ui.palette.bg,
            alignment=ft.Alignment.CENTER, padding=24, content=ft.Column(tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=16, controls=[
                    ft.Icon(ft.Icons.CLOUD_OFF_ROUNDED, size=38, color=ui.palette.subtext),
                    self.error_text, ui.primary_button("重试", self.reload, height=44)]))
        self.root = ft.Container(expand=True, bgcolor=ui.palette.bg, content=ft.Column(
            expand=True, spacing=0, controls=[
                self.toolbar,
                self.progress,
                ft.Stack(expand=True, fit=ft.StackFit.EXPAND, controls=[self.browser, self.error]),
            ]))

    def current(self) -> bool:
        ui = self.ui
        return bool(not self.detached and allowed(ui) and self.scope == ui._cache_scope()
                    and getattr(ui, "_embedded_browser", None) is self
                    and ui._secondary_stack and ui._secondary_stack[-1] is self.entry)

    def update(self) -> None:
        if self.current():
            self.root.update()

    def show_error(self, message: str) -> None:
        if not self.current():
            return
        self.progress.visible = False
        self.error_text.value = message
        self.error.visible = True
        self.update()

    def state(self, event: Any) -> None:
        # 旧版嵌入浏览器的事件按白名单解析，进度要求有限数；状态只回填当前路由。
        if not self.current():
            return
        try:
            data = json.loads(event.payload)
        except (ValueError, TypeError, AttributeError):
            return
        if not isinstance(data, dict):
            return
        hidden = data.get("toolbar_hidden")
        if type(hidden) is bool:
            self._set_toolbar_hidden(hidden)
        progress = data.get("progress")
        if type(progress) in (int, float) and math.isfinite(progress):
            self.progress.value = max(0.0, min(1.0, progress))
            self.progress.visible = progress < 1
        error = data.get("error")
        if isinstance(error, str):
            self.error.visible = bool(error)
            self.error_text.value = error[:300]
            if error:
                self.progress.visible = False
        self.update()

    def _set_toolbar_hidden(self, hidden: bool) -> None:
        if self.toolbar_hidden == hidden:
            return
        self.toolbar_hidden = hidden
        self.toolbar.height, self.toolbar.opacity = (0, 0) if hidden else (64, 1)

    async def show_toolbar(self) -> None:
        if not self.current():
            return
        self._set_toolbar_hidden(False)
        self.update()
        try:
            await asyncio.wait_for(self.browser.show_toolbar(), 2)
        except Exception:
            pass  # Older APKs have no scroll-driven toolbar and stay visible.

    async def submit(self, _: Any = None) -> None:
        if not self.current():
            return
        try:
            url = search_url(self.input.value, self.search_engine)
        except ValueError as exc:
            self.ui.show_snack(str(exc), True)
            return
        self._set_toolbar_hidden(False)
        self.error.visible = False
        self.progress.value, self.progress.visible = 0, True
        self.update()
        try:
            # An explicit command also handles resubmitting the original query
            # after following a result, without resetting state on UI updates.
            await asyncio.wait_for(self.browser.navigate(url), 6)
        except Exception:
            self.show_error("网页暂时无法加载，请检查网络后重试")

    async def reload(self, _: Any = None) -> None:
        if not self.current():
            return
        self._set_toolbar_hidden(False)
        self.error.visible = False
        self.progress.value, self.progress.visible = 0, True
        self.update()
        try:
            await asyncio.wait_for(self.browser.reload(), 5)
        except Exception:
            self.show_error("网页暂时无法加载，请检查网络后重试")

    async def back(self) -> None:
        try:
            if not self.current() or self.closing:
                return
            try:
                went_back = await asyncio.wait_for(self.browser.go_back(), 2)
            except Exception:
                went_back = False
            if self.current() and not went_back:
                self.close()
        finally:
            self.navigating_back = False

    def close(self, _: Any = None) -> None:
        if self.current() and not self.closing:
            self.closing = True
            self.ui.page.run_task(self.stop)
            self.ui.go_back()

    async def stop(self) -> None:
        try:
            await asyncio.wait_for(self.browser.stop(), 2)
        except Exception:
            pass
