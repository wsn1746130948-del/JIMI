"""Bounded UI preparation and opt-in optics. No hidden animation busy loops."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import json
import time
from typing import Any

import flet as ft

from jimi_ui_picker import appearance_section


def settings_card(ui: Any) -> ft.Control:
    p = ui.palette
    switch = ft.Switch(
        value=bool(getattr(ui, "advanced_material_active", False)), adaptive=True,
        active_color=p.accent,
        on_change=lambda event: _change_mode(ui, event),
    )
    return appearance_section(ui, ft.Row(spacing=12, controls=[
        ft.Icon(ft.Icons.SPEED_ROUNDED, color=p.accent),
        ft.Text("性能模式", size=15, color=p.text, expand=True), switch,
    ]), padding=16)


def _change_mode(ui: Any, event: Any) -> None:
    ui.change_performance_mode(bool(event.control.value))
    event.control.value = bool(getattr(ui, "advanced_material_active", False))
    try:
        event.control.update()
    except (AssertionError, RuntimeError):
        pass  # The appearance refresh may already have replaced this switch.


class PerformanceMode:
    """Retain at most the three primary panes; prepare only between interactions.

    Keep Flet mutations on its UI loop. Building chat during a conversation
    would reset its controller, so secondary routes are never preconstructed.
    Native preparation is capability-gated and runs independently of navigation.
    """

    CHAT_SLOTS = 4
    CHAT_MAX_BYTES = 1024 * 1024
    CHAT_TOTAL_BYTES = 2 * 1024 * 1024
    CHAT_TTL = 30.0

    def __init__(self, ui: Any) -> None:
        self.ui = ui
        self.background = False
        self.generation = 0
        self.pending: tuple | None = None
        self.native_desired = (False, False)
        self.native_applied: tuple[bool, bool] | None = None
        self.native_running = False
        self.native_supported: bool | None = None
        self.chat_scope = ""
        self.chat_generation = 0
        self.chat_pending: tuple | None = None
        self.chat_cache: OrderedDict[str, tuple[dict, float, int]] = OrderedDict()
        self.chat_write_serial = 0
        self.chat_writes: set[tuple] = set()

    def allowed(self) -> bool:
        ui = self.ui
        return bool(getattr(ui, "advanced_material_active", False)
                    and not self.background and not ui._stopped
                    and ui.phone and not ui._full_account_ban and not ui._policy_pending())

    def preparation_allowed(self) -> bool:
        ui = self.ui
        return bool(self.allowed() or (
            ui.liquid_ui and getattr(ui, "_native_direct_primary_motion", False)
            and not self.background and not ui._stopped and ui.phone
            and not ui._full_account_ban and not ui._policy_pending()))

    def cancel(self) -> None:
        self.generation += 1
        self.pending = None
        self.chat_generation += 1
        self.chat_pending = None
        self.chat_cache.clear()

    def suspend(self) -> None:
        self.background = True
        self.cancel()
        self.sync_native()

    def resume(self) -> None:
        self.background = False
        self.schedule()

    def sync_native(self) -> None:
        enabled = self.allowed()
        self.native_desired = (enabled, enabled and self.ui.liquid_ui)
        if (self.native_supported is False or self.native_running
                or self.native_applied == self.native_desired
                or (self.native_applied is None and not enabled)):
            return
        self.native_running = True
        self.ui.page.run_task(self._apply_native)

    async def _apply_native(self) -> None:
        setter = None
        try:
            service = self.ui._motion_service()
            setter = getattr(service, "set_performance_mode", None)
            if setter is None:
                self.native_supported = False
                return
            # Older APKs do not know the method: one probe, no repeated timeout
            # on every navigation. Python preloading remains available.
            if self.native_supported is None:
                capabilities = await service.motion_capabilities(timeout=1.0)
                self.native_supported = capabilities.get("performance_mode") is True
            if not self.native_supported:
                return
            while self.native_applied != self.native_desired:
                desired = self.native_desired
                result = await setter(desired[0], warm_glass=desired[1], timeout=4.0)
                if isinstance(result, dict) and result.get("supported") is False:
                    self.native_supported = False
                    return
                self.native_applied = desired
        except Exception:
            if setter is not None and self.native_supported is True:
                # A transport timeout can follow a successful native enable.
                # Release that uncertain lease before falling back to Python.
                try:
                    await setter(False, warm_glass=False, timeout=1.0)
                    self.native_applied = (False, False)
                except Exception:
                    pass  # Native lifecycle also releases on background/dispose.
            self.native_supported = False
        finally:
            self.native_running = False

    def schedule(self) -> None:
        self.sync_native()
        ui = self.ui
        if not self.preparation_allowed() or ui._primary_stack is None:
            self.cancel()
            return
        key = (id(ui._primary_stack), ui._primary_scene_key)
        if self.pending is not None and self.pending[1] == key:
            self._schedule_chats()
            return
        if all(pane.content.content is not None for pane in ui._primary_panes.values()):
            self._schedule_chats()
            return
        self.generation += 1
        token = (self.generation, key)
        self.pending = token
        ui.page.run_task(self._prepare, token)
        self._schedule_chats()

    def idle(self, token: tuple) -> bool:
        ui = self.ui
        return (self.pending == token and self.preparation_allowed()
                and token[1] == (id(ui._primary_stack), ui._primary_scene_key)
                and self._quiet())

    def _quiet(self) -> bool:
        ui = self.ui
        return (not ui._navigation_transitioning and not ui._ui_switch_pending
                and not ui._secondary_stack and not ui._secondary_closing
                and ui.active_chat is None
                and not getattr(ui, "_nav_dragging", False)
                and not getattr(ui, "_nav_pressed", False)
                and not getattr(ui, "_active_ui_picker", None)
                and not any(getattr(dialog, "open", False)
                            and not isinstance(dialog, ft.SnackBar)
                            for dialog in getattr(getattr(ui.page, "_dialogs", None), "controls", ())))

    def begin_cache_write(self, scope: str, name: str) -> tuple | None:
        if not name.startswith("chat:"):
            return None
        self.chat_write_serial += 1
        token = (scope, name, self.chat_write_serial)
        self.chat_writes.add(token)
        self.chat_cache.pop(name, None)
        return token

    def finish_cache_write(self, token: tuple | None) -> None:
        if token is not None:
            self.chat_writes.discard(token)
            self.chat_write_serial += 1
            self.chat_cache.pop(token[1], None)

    def take_chat(self, scope: str, name: str) -> dict | None:
        """One-use raw snapshot, never a retained conversation controller."""
        cached = self.chat_cache.pop(name, None)
        if (not self.allowed() or scope != self.chat_scope or cached is None
                or time.monotonic() - cached[1] > self.CHAT_TTL
                or any(t[:2] == (scope, name) for t in self.chat_writes)):
            return None
        return cached[0]

    def _schedule_chats(self) -> None:
        if not self.allowed():
            self.chat_cache.clear()
            return
        scope = self.ui._cache_scope()
        if self.chat_scope != scope:
            self.chat_generation += 1
            self.chat_pending = None
            self.chat_cache.clear()
            self.chat_scope = scope
        if self.chat_pending is not None:
            return
        token = (self.chat_generation, scope)
        self.chat_pending = token
        self.ui.page.run_task(self._prepare_chats, token)

    def _chat_idle(self, token: tuple) -> bool:
        return (self.chat_pending == token and self.allowed() and self._quiet()
                and token == (self.chat_generation, self.ui._cache_scope()))

    async def _prepare_chats(self, token: tuple) -> None:
        """A bounded idle pass: disk/JSON off the UI loop, no network requests."""
        ui = self.ui
        try:
            await asyncio.sleep(0.65)
            candidates = []
            for index in range(self.CHAT_SLOTS):
                for kind, rows, key in (("friend", ui.friends, "phone"), ("group", ui.groups, "id")):
                    if index < len(rows) and rows[index].get(key):
                        candidates.append(f"chat:{kind}:{rows[index][key]}")
            for name in dict.fromkeys(candidates[:self.CHAT_SLOTS]):
                if not self._chat_idle(token):
                    return
                existing = self.chat_cache.get(name)
                if existing is not None and time.monotonic() - existing[1] <= self.CHAT_TTL:
                    continue
                if any(t[:2] == (token[1], name) for t in self.chat_writes):
                    continue
                revision = self.chat_write_serial

                def read():
                    value = ui.store.read_cache(token[1], name, max_bytes=self.CHAT_MAX_BYTES)
                    size = len(json.dumps(value, ensure_ascii=False).encode("utf-8"))
                    return value, size

                value, size = await asyncio.to_thread(read)
                if not self._chat_idle(token):
                    return
                if (revision != self.chat_write_serial or not value
                        or size > self.CHAT_MAX_BYTES):
                    continue
                self.chat_cache[name] = (value, time.monotonic(), size)
                self.chat_cache.move_to_end(name)
                while (len(self.chat_cache) > self.CHAT_SLOTS
                       or sum(row[2] for row in self.chat_cache.values()) > self.CHAT_TOTAL_BYTES):
                    self.chat_cache.popitem(last=False)
                await asyncio.sleep(0.08)
        except Exception:
            # Actual navigation still reads the authoritative local cache.
            pass
        finally:
            if self.chat_pending == token:
                self.chat_pending = None

    async def _prepare(self, token: tuple) -> None:
        ui = self.ui
        try:
            # Let the visible page and its entry transition settle first.
            await asyncio.sleep(0.45)
            for tab in ("mine", "search", "chat"):
                if not self.idle(token):
                    return
                pane = ui._primary_panes[tab]
                if pane.content.content is not None:
                    continue
                context, record = ui.ai_context, ui.current_ai_record
                try:
                    pane.content.content = ui._primary_view(tab)
                finally:
                    ui.ai_context, ui.current_ai_record = context, record
                if tab == "mine":
                    ui._primary_mine_key = (
                        ui.phone, ui.session.get("nickname"), ui.session.get("avatar"))
                # Layout offscreen, without painting or starting animations.
                # Update only this pane, not the whole live navigation tree.
                pane.update()
                await asyncio.sleep(0.08)
        except Exception:
            # Speculative preparation must not interrupt the visible screen;
            # a later actual navigation still uses the regular build path.
            return
        finally:
            if self.pending == token:
                self.pending = None
