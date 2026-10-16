"""Small, retained cleanup UI; file work never runs on the Flet event loop."""

from __future__ import annotations

import asyncio
import inspect
import math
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


def protected_media_paths(ui: Any) -> tuple[Path, ...]:
    """Snapshot in-memory references without downloading or probing the disk.

    The cleaner also reads persisted records, including other accounts. These
    references cover newly received messages not yet flushed to that database.
    """
    scope = ui._cache_scope()
    paths: set[Path] = set()
    seen: set[int] = set()

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            if id(value) in seen:
                return
            seen.add(id(value))
            for child in value.values():
                visit(child)
        elif isinstance(value, (list, tuple, set)):
            if id(value) in seen:
                return
            seen.add(id(value))
            for child in value:
                visit(child)
        elif isinstance(value, (str, Path)):
            text = str(value)
            if not text or len(text) > 4096:
                return
            try:
                parsed = urlparse(text)
            except ValueError:
                return
            if parsed.scheme in {"http", "https"}:
                paths.add(ui.store.media_path(scope, text))
            elif parsed.scheme == "file":
                paths.add(Path(unquote(parsed.path)))
            elif text.startswith(("/", "\\")) or (len(text) > 2 and text[1] == ":"):
                paths.add(Path(text))
                if text.startswith("/"):
                    # Relative server avatar/upload URLs have a different cache
                    # key from their raw JSON form. This helper is pure string work.
                    absolute = ui.api.absolute_media_url(text)
                    if absolute.startswith(("http://", "https://")):
                        paths.add(ui.store.media_path(scope, absolute))
            elif text.startswith(("api/", "media/", "uploads/", "avatars/")):
                paths.add(ui.store.media_path(scope, ui.api.absolute_media_url(text)))

    for name in ("chat_messages", "friends", "groups", "active_chat",
                 "active_group_info", "session", "_outgoing_records"):
        visit(getattr(ui, name, None))
    for name in ("settings", "favorites", "history"):
        visit(getattr(ui.store, name, None))
    return tuple(paths)


class StorageCleanupUI:
    """One worker, one progress mailbox and at most eight paints per second."""

    refresh_seconds = 0.125

    def __init__(self, ui: Any) -> None:
        self.ui = ui
        self.running = False
        self.background = False
        self.detached = False
        self.fraction = 0.0
        self.reclaimed_bytes = 0
        self.failed_files = 0
        self.skipped_files = 0
        self.phase = "scanning"
        self.error: str | None = None
        self._completion_pending = False
        self.dialog: Any = None
        self._ring: Any = None
        self._percent: Any = None
        self._status: Any = None
        self._mailbox: Any = None
        self._mailbox_lock = threading.Lock()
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
        if not self.running:
            # Claim synchronously: two taps before run_task starts cannot spawn
            # duplicate directory scans or delete the same file twice.
            self.running = True
            self.phase, self.fraction = "scanning", 0.0
            self.reclaimed_bytes = self.failed_files = self.skipped_files = 0
            self.error = None
            self._completion_pending = False
            self._show_dialog()
            try:
                self.ui.page.run_task(self._run)
            except Exception:
                self.running = False
                self.error = "清理未能开始，请稍后重试"
                self._finish_dialog()
        else:
            self._show_dialog()
        self.indicator.visible = False
        self._paint(self.indicator)

    def _status_text(self) -> str:
        if self.error:
            return self.error
        if self.phase == "complete":
            text = f"已释放 {format_bytes(self.reclaimed_bytes)} 存储空间"
            if self.failed_files:
                text += f"，{self.failed_files} 个文件暂未能清理"
            if self.skipped_files:
                text += "；正在使用或受保护的文件已保留"
            return text
        if self.phase == "scanning":
            return "正在查找可清理文件…"
        return f"正在清理 · 已释放 {format_bytes(self.reclaimed_bytes)}"

    def _show_dialog(self) -> None:
        if self.dialog is not None and self.dialog.open:
            return
        palette = self.ui.palette
        self._ring = ft.ProgressRing(
            value=None if self.phase == "scanning" else self.fraction,
            width=126, height=126, stroke_width=7,
            color=palette.accent, bgcolor="#A8ADB5", track_gap=0,
            stroke_cap=ft.StrokeCap.ROUND, semantics_label="清理进度",
        )
        self._percent = ft.Text(
            f"{int(self.fraction * 100)}%", size=28,
            weight=ft.FontWeight.W_600, color=palette.text,
        )
        self._status = ft.Text(self._status_text(), size=13,
                               color=palette.subtext, text_align=ft.TextAlign.CENTER)
        content = ft.Column(tight=True, spacing=18,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[
                ft.Container(width=138, height=138, content=ft.Stack(
                    alignment=ft.Alignment.CENTER, controls=[self._ring, self._percent])),
                self._status,
                ft.Text("清理旧更新文件和无用缓存，保留聊天记录、账号、收藏及已设置的背景。",
                        size=12, color=palette.subtext, text_align=ft.TextAlign.CENTER),
            ])
        self.dialog = self.ui.show_dialog("内存清理", content, [
            ft.TextButton("后台清理", on_click=lambda _: self.to_background()),
        ])
        dialog = self.dialog
        managed_dismiss = dialog.on_dismiss

        async def dismissed(event: Any) -> None:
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
        if not self.running:
            self._hide_dialog()
            return
        self.background = True
        self._hide_dialog()
        self._indicator_ring.color = self.ui.palette.accent
        self._indicator_ring.value = None if self.phase == "scanning" else self.fraction
        self.indicator.visible = True
        self._mount_indicator()
        self._paint(self.indicator)

    def _receive(self, progress: Any) -> None:
        # Called on the worker thread. No Flet controls, event-loop callbacks or
        # unbounded per-file queue: only replace a single progress snapshot.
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
        self.phase = str(progress.phase)
        self.reclaimed_bytes = max(0, int(progress.reclaimed_bytes))
        self.failed_files = max(0, int(progress.failed_files))
        if self.detached or getattr(self.ui, "_stopped", False):
            return
        if self.background:
            self._indicator_ring.value = None if self.phase == "scanning" else self.fraction
            self._indicator_ring.color = self.ui.palette.accent
            self._paint(self._indicator_ring)
        elif self.dialog is not None and self.dialog.open:
            self._ring.value = None if self.phase == "scanning" else self.fraction
            self._percent.value = f"{int(self.fraction * 100)}%"
            self._status.value = self._status_text()
            # Paint just the dialog subtree, not the retained application scene.
            self._paint(self.dialog)

    async def _run(self) -> None:
        try:
            from jimi_storage_cleanup import StorageCleaner

            if self._maintenance_worker is not None:
                try:
                    await asyncio.shield(self._maintenance_worker)
                except Exception:
                    pass  # A failed quiet pass must not block manual retry.
            root = self.ui.store.root
            options = dict(protected_paths=protected_media_paths(self.ui),
                update_client=getattr(self.ui, "_hybrid_updater", None),
                server_url=self.ui.api.base_url,
                native_installing=bool(getattr(self.ui, "_installing_mobile_update", False)),
            )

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
            self.failed_files = int(result.failed_files)
            self.skipped_files = int(result.skipped_files)
            self.fraction, self.phase = 1.0, "complete"
        except Exception:
            self.error = "清理未完成，已保留未处理的文件，请稍后重试"
        finally:
            self.running = False
            self._finish_dialog()

    async def automatic_once(self) -> None:
        """Allow the first screen to render; daily maintenance stays silent."""
        await asyncio.sleep(2)
        if self.running or self.detached or getattr(self.ui, "_stopped", False):
            return
        from jimi_storage_cleanup import maintain_storage

        self._maintenance_worker = asyncio.create_task(asyncio.to_thread(
            maintain_storage, self.ui.store.root,
            protected_paths=protected_media_paths(self.ui),
            update_client=getattr(self.ui, "_hybrid_updater", None),
            server_url=self.ui.api.base_url,
            native_installing=bool(getattr(self.ui, "_installing_mobile_update", False)),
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
            self._ring.value = self.fraction
            self._percent.value = f"{int(self.fraction * 100)}%"
            self._status.value = self._status_text()
            self.dialog.actions = [ft.TextButton("完成", on_click=lambda _: self._hide_dialog())]
            self._paint(self.dialog)

    def detach(self) -> None:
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
