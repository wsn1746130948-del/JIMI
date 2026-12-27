# 存储清理的前台进度、后台指示器与原生缓存桥。
# 耗时枚举/删除在工作线程运行；回调仅存最新进度，由 UI 协程节流刷新。
# 清理启动时冻结账号和活动附件引用，页面退出只解除显示，不擅自中断已开始的磁盘事务。

"""Small, retained cleanup UI; file work never runs on the Flet event loop."""

from __future__ import annotations

import asyncio
import inspect
import marshal
import math
import os
import threading
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import flet as ft


def format_bytes(size: int) -> str:
    value = max(0, int(size))
    if value >= 1024 ** 3:
        return f"{value / 1024 ** 3:.2f} GB"
    if value >= 1024 ** 2:
        return f"{value / 1024 ** 2:.1f} MB"
    if value >= 1024:
        return f"{value / 1024:.1f} KB"
    return f"{value} B"


def _pending_media_tokens(ui: Any) -> tuple[tuple[str, Any], ...]:
    pending = getattr(ui, "_chat_cache_pending", None)
    if not isinstance(pending, dict):
        return ()
    return tuple((key[0], token) for key, token in tuple(pending.items())
                 if isinstance(key, tuple) and len(key) == 2
                 and isinstance(key[0], str) and len(key[0]) == 64
                 and all(char in "0123456789abcdef" for char in key[0]))


def protected_media_scopes(ui: Any) -> tuple[str, ...]:
    """Keep unsaved accounts' media even when their old server is unknown."""
    return tuple(sorted({scope for scope, _ in _pending_media_tokens(ui)}))


def protected_media_paths(ui: Any) -> tuple[Path, ...]:
    # 遍历活动聊天、待发与延迟落盘快照，收集本地路径及 URL 对应缓存；先去重并限制递归。
    """Snapshot in-memory references without downloading or probing the disk.

    The cleaner also reads persisted records, including other accounts. These
    references cover newly received messages not yet flushed to that database.
    """
    scope = ui._cache_scope()
    paths: set[Path] = set()
    seen: set[tuple[str, int]] = set()

    def visit(value: Any, media_scope: str = scope) -> None:
        if isinstance(value, dict):
            identity = (media_scope, id(value))
            if identity in seen:
                return
            seen.add(identity)
            for child in value.values():
                visit(child, media_scope)
        elif isinstance(value, (list, tuple, set)):
            identity = (media_scope, id(value))
            if identity in seen:
                return
            seen.add(identity)
            for child in value:
                visit(child, media_scope)
        elif isinstance(value, (str, Path)):
            text = str(value)
            if not text or len(text) > 4096:
                return
            try:
                parsed = urlparse(text)
            except ValueError:
                return
            if parsed.scheme in {"http", "https"}:
                paths.add(ui.store.media_path(media_scope, text))
            elif parsed.scheme == "file":
                paths.add(Path(unquote(parsed.path)))
            elif text.startswith(("/", "\\")) or (len(text) > 2 and text[1] == ":"):
                paths.add(Path(text))
                if text.startswith("/") and media_scope == scope:
                    # Relative server avatar/upload URLs have a different cache
                    # key from their raw JSON form. This helper is pure string work.
                    absolute = ui.api.absolute_media_url(text)
                    if absolute.startswith(("http://", "https://")):
                        paths.add(ui.store.media_path(media_scope, absolute))
            elif media_scope == scope and text.startswith(("api/", "media/", "uploads/", "avatars/")):
                paths.add(ui.store.media_path(media_scope, ui.api.absolute_media_url(text)))

    for name in ("chat_messages", "friends", "groups", "active_chat",
                 "active_group_info", "session", "_outgoing_records"):
        visit(getattr(ui, name, None))
    for name in ("settings", "favorites", "history"):
        visit(getattr(ui.store, name, None))
    snapshots = []
    for media_scope, token in _pending_media_tokens(ui):
        payload = token.get("value") if isinstance(token, dict) else None
        if not isinstance(payload, bytes):
            continue
        try:
            # Only our own immutable in-memory snapshots use marshal. Nothing
            # is unmarshalled from disk, a message body or a network response.
            snapshots.append((media_scope, marshal.loads(payload)))
        except (ValueError, TypeError, EOFError):
            continue  # protected_media_scopes still retains the entire account.
    # Keep decoded objects alive until traversal finishes, preventing id reuse
    # in the cycle guard between independently decoded pending histories.
    for media_scope, value in snapshots:
        visit(value, media_scope)
    return tuple(paths)


class StorageCleanupUI:
    """One worker, one progress mailbox and at most eight paints per second."""

    refresh_seconds = 0.125
    minimum_feedback_seconds = 0.9

    def __init__(self, ui: Any) -> None:
        self.ui = ui
        self.running = False
        self.background = False
        self.detached = False
        self.fraction = 0.0
        self.reclaimed_bytes = 0
        self.deleted_files = 0
        self.failed_files = 0
        self.skipped_files = 0
        self.phase = "idle"
        self.error: str | None = None
        self.browser_cache_status = "idle"
        self.app_cache_status = "idle"
        self.remaining_cache_bytes: int | None = None
        self.cache_scan_failed_files = 0
        self._remove_downloaded_media = False
        self._downloaded_media_scope = ""
        self._downloaded_media_option: Any = None
        self._completion_pending = False
        self.dialog: Any = None
        self._ring: Any = None
        self._percent: Any = None
        self._status: Any = None
        self._mailbox: Any = None
        self._mailbox_lock = threading.Lock()
        self._start_lock = threading.Lock()
        self._maintenance_worker: asyncio.Task | None = None
        self._indicator_ring = ft.ProgressRing(
            value=None, width=24, height=24, stroke_width=2.8,
            color=ui.palette.accent, bgcolor="#A8ADB5", track_gap=0,
            stroke_cap=ft.StrokeCap.ROUND, semantics_label="后台清理进度",
        )
        self.indicator = ft.SafeArea(
            visible=False,
            content=ft.Container(
                alignment=ft.Alignment.TOP_RIGHT,
                content=ft.Container(
                    width=44, height=44, margin=ft.Margin(0, 6, 8, 0),
                    border_radius=22, alignment=ft.Alignment.CENTER,
                    on_click=lambda _: self.open(), tooltip="查看清理进度",
                    content=self._indicator_ring,
                ),
            ),
        )
        self._indicator_attached = False

    def _paint(self, control: Any) -> None:
        if self.detached or getattr(self.ui, "_stopped", False):
            return
        try:
            control.update()
        except (AssertionError, RuntimeError, AttributeError):
            # Disconnect/unmount must not abort an already running disk cleanup.
            pass

    def _mount_indicator(self) -> None:
        if not self._indicator_attached:
            self.ui.page.overlay.append(self.indicator)
            self._indicator_attached = True
            # Only mount the lightweight overlay; never rebuild primary pages.
            self.ui.page._overlay.update()

    def open(self) -> None:
        if getattr(self.ui, "_stopped", False):
            return
        self.detached = False
        self.background = False
        if not self.running and not (self.dialog is not None and self.dialog.open):
            self.phase, self.fraction = "idle", 0.0
            self.reclaimed_bytes = self.deleted_files = self.failed_files = self.skipped_files = 0
            self.error = None
            self.browser_cache_status = "idle"
            self.app_cache_status = "idle"
            self.remaining_cache_bytes = None
            self.cache_scan_failed_files = 0
            self._remove_downloaded_media = False
            self._completion_pending = False
        self._show_dialog()
        self.indicator.visible = False
        self._paint(self.indicator)

    def start(self) -> None:
        # Claim before scheduling, including concurrent Flet callback threads.
        # Opening, cancelling or revisiting the dialog never starts disk work.
        # 单次清理只允许一个作业；把用户是否清理聊天图片及发起账号固定在本轮状态中。
        with self._start_lock:
            if (self.running or self.detached or getattr(self.ui, "_stopped", False)
                    or self.dialog is None or not self.dialog.open
                    or self.phase not in {"idle", "failed"}):
                return
            self.running = True
            self.background = False
            self.phase, self.fraction = "scanning", 0.0
            self.reclaimed_bytes = self.deleted_files = self.failed_files = self.skipped_files = 0
            self.error = None
            self.browser_cache_status = "idle"
            self.app_cache_status = "idle"
            self.remaining_cache_bytes = None
            self.cache_scan_failed_files = 0
            self._remove_downloaded_media = bool(self._downloaded_media_option.value)
            self._downloaded_media_scope = self.ui._cache_scope()
            self._completion_pending = False
        self._downloaded_media_option.disabled = True
        self.dialog.actions = self._actions()
        self._refresh_progress()
        try:
            self.ui.page.run_task(self._run)
        except Exception:
            self.running = False
            self.phase = "failed"
            self.error = "清理未能开始，请稍后重试"
            self._finish_dialog()

    def _actions(self) -> list[Any]:
        if self.running:
            return [ft.TextButton("后台清理", on_click=lambda _: self.to_background())]
        if self.phase == "complete":
            return [ft.TextButton("完成", on_click=lambda _: self._hide_dialog())]
        cancel = ft.TextButton("取消")
        start = ft.FilledButton("开始清理")

        def current(button: Any) -> bool:
            return (self.dialog is not None and self.dialog.open and
                    any(action is button for action in self.dialog.actions))

        # Ignore queued events from buttons replaced after start or dismissal.
        cancel.on_click = lambda _: self._hide_dialog() if current(cancel) and not self.running else None
        start.on_click = lambda _: self.start() if current(start) else None
        return [cancel, start]

    def _progress_value(self) -> float | None:
        return None if self.phase in {"scanning", "finishing", "browser_cache"} else self.fraction

    def _center_text(self) -> str:
        return {"idle": "就绪", "scanning": "检测中", "finishing": "汇总中",
                "browser_cache": "网页缓存",
                "failed": "未完成"}.get(self.phase, f"{int(self.fraction * 100)}%")

    def _status_text(self) -> str:
        if self.error:
            return self.error
        if self.phase == "idle":
            return "点击“开始清理”，检查并清理可安全移除的文件。"
        if self.phase == "complete":
            title = "清理结束" if self.failed_files else "清理完成"
            text = f"{title} · 已释放 {format_bytes(self.reclaimed_bytes)} 存储空间"
            if self.deleted_files:
                text += f"，已清理 {self.deleted_files} 个文件"
            elif not self.failed_files and not self.skipped_files:
                text += "；未发现可安全删除的闲置文件"
            if self.failed_files:
                text += f"，{self.failed_files} 个文件暂未能清理"
            if self.skipped_files:
                text += "；正在使用或受保护的文件已保留"
            if self.browser_cache_status == "requested":
                text += "；已请求清理网页资源缓存，其释放空间未计入"
            elif self.browser_cache_status == "unavailable":
                text += "；网页资源缓存暂未能清理（需客户端支持）"
            if self.app_cache_status == "available":
                if self.cache_scan_failed_files:
                    text += "；部分应用缓存暂时无法统计"
                elif self.remaining_cache_bytes:
                    text += f"；剩余应用缓存约 {format_bytes(self.remaining_cache_bytes)}（包括正在使用或由系统管理的缓存）"
            elif self.app_cache_status == "unavailable":
                text += "；应用缓存统计暂不可用，已完成支持范围内的清理"
            return text
        if self.phase == "scanning":
            return "正在查找可清理文件…"
        if self.phase == "finishing":
            return f"正在汇总清理结果 · 已释放 {format_bytes(self.reclaimed_bytes)}"
        if self.phase == "browser_cache":
            return "正在请求清理网页资源缓存，保留网页登录及网页数据…"
        return f"正在清理 · 已释放 {format_bytes(self.reclaimed_bytes)}"

    def _show_dialog(self) -> None:
        if self.dialog is not None and self.dialog.open:
            return
        palette = self.ui.palette
        self._ring = ft.ProgressRing(
            value=self._progress_value(),
            width=126, height=126, stroke_width=7,
            color=palette.accent, bgcolor="#A8ADB5", track_gap=0,
            stroke_cap=ft.StrokeCap.ROUND, semantics_label="清理进度",
        )
        self._percent = ft.Text(
            self._center_text(), size=24,
            weight=ft.FontWeight.W_600, color=palette.text,
        )
        self._status = ft.Text(self._status_text(), size=13,
                               color=palette.subtext, text_align=ft.TextAlign.CENTER)
        self._downloaded_media_option = ft.Checkbox(
            label=ft.Text("清理当前账号闲置的已下载聊天图片",
                          size=13, color=palette.text, expand=True),
            value=self._remove_downloaded_media,
            disabled=self.phase not in {"idle", "failed"},
        )
        content = ft.Column(tight=True, spacing=18,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[
                ft.Container(width=138, height=138, content=ft.Stack(
                    alignment=ft.Alignment.CENTER, controls=[self._ring, self._percent])),
                self._status,
                ft.Text("清理旧更新文件、闲置的图片导入副本、日志和网页资源缓存，保留聊天记录、账号、收藏、网页数据及已设置的背景。",
                        size=12, color=palette.subtext, text_align=ft.TextAlign.CENTER),
                self._downloaded_media_option,
                ft.Text("聊天图片默认保留。勾选后，再次查看需联网；服务器已失效的图片可能无法恢复。收藏、本地附件及当前聊天图片仍保留。",
                        size=12, color=palette.subtext, text_align=ft.TextAlign.CENTER),
            ])
        self.dialog = self.ui.show_dialog("存储清理", content, self._actions(), scrollable=True)
        dialog = self.dialog
        managed_dismiss = dialog.on_dismiss

        async def dismissed(event: Any) -> None:
            dialog.open = False
            if managed_dismiss is not None:
                result = managed_dismiss(event)
                if inspect.isawaitable(result):
                    await result
            if (self.dialog is dialog and self.running and not self.background
                    and not self.detached and not getattr(self.ui, "_stopped", False)):
                # System back dismissal must not make ongoing progress vanish.
                self.to_background()

        dialog.on_dismiss = dismissed
        self.dialog.actions_alignment = ft.MainAxisAlignment.END
        self._paint(self.dialog)

    def _hide_dialog(self) -> None:
        if self.dialog is not None:
            # Never pop the global dialog stack: a policy prompt or another
            # operation may now be above our own dialog.
            self.dialog.open = False
            self._paint(self.dialog)

    def to_background(self) -> None:
        # “转到后台”仅把进度从弹窗移交给指示器。复用同一份运行状态和进度，
        # 避免重新打开页面时又发起一次扫描，与仍在工作的清理任务竞争文件。
        if not self.running:
            self._hide_dialog()
            return
        self.background = True
        self._hide_dialog()
        self._indicator_ring.color = self.ui.palette.accent
        self._indicator_ring.value = self._progress_value()
        self.indicator.visible = True
        self._mount_indicator()
        self._paint(self.indicator)

    def _receive(self, progress: Any) -> None:
        # Called on the worker thread. No Flet controls, event-loop callbacks or
        # unbounded per-file queue: only replace a single progress snapshot.
        # 工作线程只写共享进度槽，不能直接调用 Flet 控件更新。
        with self._mailbox_lock:
            self._mailbox = progress

    def _flush(self) -> None:
        with self._mailbox_lock:
            progress, self._mailbox = self._mailbox, None
        if progress is None:
            return
        fraction = float(progress.fraction)
        if math.isfinite(fraction):
            self.fraction = max(self.fraction, min(1.0, max(0.0, fraction)))
        # A fast empty pass still gets visible, honest result summarization.
        # Only _run marks completion after the feedback interval has elapsed.
        self.phase = "finishing" if progress.phase == "complete" else str(progress.phase)
        self.reclaimed_bytes = max(0, int(progress.reclaimed_bytes))
        self.failed_files = max(0, int(progress.failed_files))
        self._refresh_progress()

    def _refresh_progress(self) -> None:
        if self.detached or getattr(self.ui, "_stopped", False):
            return
        if self.background:
            self._indicator_ring.value = self._progress_value()
            self._indicator_ring.color = self.ui.palette.accent
            self._paint(self._indicator_ring)
        elif self.dialog is not None and self.dialog.open:
            self._ring.value = self._progress_value()
            self._percent.value = self._center_text()
            self._status.value = self._status_text()
            # Paint just the dialog subtree, not the retained application scene.
            self._paint(self.dialog)

    async def _run(self) -> None:
        # 把清理 worker 与进度刷新分离；shield 保持磁盘工作收尾，页面取消不能假装它已停止。
        started = asyncio.get_running_loop().time()
        try:
            from jimi_storage_cleanup import StorageCleaner

            if self._maintenance_worker is not None:
                try:
                    await asyncio.shield(self._maintenance_worker)
                except Exception:
                    pass  # A failed quiet pass must not block manual retry.
            root = self.ui.store.root
            native_cache_roots = await self._read_app_cache_info()
            options = dict(protected_paths=protected_media_paths(self.ui),
                protected_media_scopes=protected_media_scopes(self.ui),
                update_client=getattr(self.ui, "_hybrid_updater", None),
                server_url=self.ui.api.base_url,
                native_installing=bool(getattr(self.ui, "_installing_mobile_update", False)),
                clear_downloaded_chat_media=self._remove_downloaded_media,
                downloaded_media_scope=self._downloaded_media_scope,
                picker_busy=bool(getattr(self.ui, "_chat_image_picker_busy", False)
                    or getattr(getattr(self.ui, "_chat_media", None), "_picking", False)),
            )
            if native_cache_roots:
                options["cache_roots"] = tuple(dict.fromkeys((
                    *(value for value in (os.environ.get("FLET_APP_STORAGE_CACHE"),
                                         os.environ.get("FLET_APP_STORAGE_TEMP")) if value),
                    *native_cache_roots,
                )))

            def clean() -> Any:
                # Construction also resolves filesystem boundaries, so it too
                # belongs on the worker rather than on the UI event loop.
                return StorageCleaner(root, **options).clean(self._receive)

            worker = asyncio.create_task(asyncio.to_thread(clean))
            while not worker.done():
                await asyncio.wait({worker}, timeout=self.refresh_seconds)
                self._flush()
            result = await worker
            self._flush()
            self.reclaimed_bytes = int(result.reclaimed_bytes)
            self.deleted_files = int(result.deleted_files)
            self.failed_files = int(result.failed_files)
            self.skipped_files = int(result.skipped_files)
            self.phase = "browser_cache"
            self._refresh_progress()
            await self._clear_browser_cache()
            self.phase = "finishing"
            self._refresh_progress()
            await self._read_app_cache_info()
            remaining = self.minimum_feedback_seconds - (asyncio.get_running_loop().time() - started)
            if remaining > 0:
                self.phase = "finishing"
                self._refresh_progress()
                # Give the result time to be perceived without blocking taps,
                # navigation or background progress; never fabricate bytes.
                await asyncio.sleep(remaining)
            self.fraction, self.phase = 1.0, "complete"
        except Exception:
            self.phase = "failed"
            self.error = "清理未完成，已保留未处理的文件，请稍后重试"
        finally:
            self.running = False
            self._finish_dialog()

    async def _read_app_cache_info(self) -> tuple[str, ...]:
        # 原生返回的缓存根也视为外部输入；只接受绝对路径，且不得包含应用持久数据目录。
        """Native Android roots only; metadata totals never inflate freed bytes."""
        self.remaining_cache_bytes = None
        self.cache_scan_failed_files = 0
        if "android" not in str(self.ui.page.platform or "").lower():
            self.app_cache_status = "not_applicable"
            return ()
        self.app_cache_status = "unavailable"
        try:
            service = self.ui._app_icon_service()
            result = await asyncio.wait_for(service.cache_storage_info(), timeout=8)
            if (not isinstance(result, dict) or result.get("available") is not True
                    or type(result.get("total_bytes")) is not int or result["total_bytes"] < 0
                    or type(result.get("failed_files")) is not int or result["failed_files"] < 0
                    or not isinstance(result.get("cache_roots"), list)
                    or not 1 <= len(result["cache_roots"]) <= 32):
                return ()
            roots = []
            data_root = Path(os.path.abspath(self.ui.store.root))
            for value in result["cache_roots"]:
                if not isinstance(value, str) or not value or "\x00" in value:
                    return ()
                path = Path(value)
                if (not path.is_absolute() or path == Path(path.anchor)
                        or path.is_relative_to(data_root) or data_root.is_relative_to(path)):
                    return ()
                roots.append(value)
            self.remaining_cache_bytes = result["total_bytes"]
            self.cache_scan_failed_files = result["failed_files"]
            self.app_cache_status = "available"
            return tuple(dict.fromkeys(roots))
        except Exception:
            # A Python hot update can run on an APK without the new native method.
            return ()

    async def _clear_browser_cache(self) -> None:
        # Android owns the cache. Never remove provider/profile directories or
        # invoke this optional native operation from automatic maintenance.
        # 浏览器缓存由原生层管理；只请求其公开清理能力，不由 Python 猜测 WebView 私有路径。
        if "android" not in str(self.ui.page.platform or "").lower():
            self.browser_cache_status = "not_applicable"
            return
        self.browser_cache_status = "unavailable"
        try:
            service = self.ui._app_icon_service()
            result = await asyncio.wait_for(service.clear_browser_cache(), timeout=8)
            if (isinstance(result, dict) and result.get("available") is True
                    and result.get("cache_cleared") is True
                    and result.get("bytes_measured") is False
                    and type(result.get("reclaimed_bytes")) is int
                    and result["reclaimed_bytes"] == 0):
                self.browser_cache_status = "requested"
        except Exception:
            # Hot-updated Python can run against an older installed native APK.
            # Keep the exact file-cleanup result and explain unavailable coverage.
            pass

    async def automatic_once(self) -> None:
        # 静默维护先延迟到启动稳定，并使用与手动清理一致的活动媒体保护集合。
        """Allow the first screen to render; daily maintenance stays silent."""
        await asyncio.sleep(2)
        if (self.running or self.detached or getattr(self.ui, "_stopped", False)
                or (self.dialog is not None and self.dialog.open)):
            return
        from jimi_storage_cleanup import maintain_storage

        self._maintenance_worker = asyncio.create_task(asyncio.to_thread(
            maintain_storage, self.ui.store.root,
            protected_paths=protected_media_paths(self.ui),
            protected_media_scopes=protected_media_scopes(self.ui),
            update_client=getattr(self.ui, "_hybrid_updater", None),
            server_url=self.ui.api.base_url,
            native_installing=bool(getattr(self.ui, "_installing_mobile_update", False)),
            picker_busy=bool(getattr(self.ui, "_chat_image_picker_busy", False)
                or getattr(getattr(self.ui, "_chat_media", None), "_picking", False)),
        ))
        try:
            await self._maintenance_worker
        except Exception:
            # Daily housekeeping must not interrupt login or the first screen.
            pass
        finally:
            self._maintenance_worker = None

    def _finish_dialog(self) -> None:
        if self.detached or getattr(self.ui, "_stopped", False):
            self._completion_pending = True
            return
        self._completion_pending = False
        self.indicator.visible = False
        self._paint(self.indicator)
        if self.background:
            self.ui.show_snack(self._status_text(), error=bool(self.error or self.failed_files))
        elif self.dialog is not None and self.dialog.open:
            self._downloaded_media_option.disabled = self.phase == "complete"
            self._ring.value = self.fraction
            self._percent.value = self._center_text()
            self._status.value = self._status_text()
            self.dialog.actions = self._actions()
            self._paint(self.dialog)

    def detach(self) -> None:
        # 只停止当前页面的进度展示；正在执行的清理继续持有其作业状态，恢复时可重新挂载。
        """Stop painting a disconnected client, not an in-flight safe disk pass."""
        self.detached = True
        self.indicator.visible = False
        if self.dialog is not None:
            self.dialog.open = False

    def resume(self) -> None:
        """Reconnect to the existing job rather than starting a second pass."""
        if not self.detached:
            return
        self.detached = False
        if self.running:
            self.to_background()
        elif self._completion_pending:
            self.background = True
            self._finish_dialog()
