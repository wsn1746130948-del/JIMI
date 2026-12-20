# 有界主页面预构建、聊天尾部预读与原生材质性能模式协调。
# 控件树只在 UI 循环创建；磁盘预读走工作线程，不发隐藏网络请求。
# 聊天预览是可丢弃的尾部副本，完整历史仍由 LocalStore 持有，部分预览不得直接覆盖历史。

"""Bounded UI preparation and opt-in optics. No hidden animation busy loops."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import json
import marshal
from typing import Any

import flet as ft

from jimi_ui_picker import appearance_section


CHAT_PREVIEW_MESSAGES = 30
CHAT_PREVIEW_BYTES = 128 * 1024


def make_chat_preview(value: dict) -> dict:
    # 从最新记录向前截取，并同时限制条数与编码字节；遇超大最新记录即停止，不能伪装成更新的旧尾部。
    """Copy a bounded newest-message suffix, preserving its partial-history flag."""
    messages = value.get("messages", [])
    if not isinstance(messages, list):
        messages = []
    try:
        count = max(len(messages), int(value.get("_history_count") or 0))
        next_index = max(0, int(value.get("next_index") or 0))
    except (ValueError, TypeError):
        count, next_index = len(messages), 0
    result = {"messages": [], "next_index": next_index,
              "_partial": bool(value.get("_partial")), "_history_count": count}
    if "_revision" in value:
        result["_revision"] = value["_revision"]
    # Reserve the envelope before adding records; dropping an oversized newest
    # record must not present older records as if they were the newest suffix.
    # 只截取连续的最新一段，不能跳过放不下的记录再拼更早消息。即使一条也放不下，
    # 仍保留总条数和游标，open_chat 会根据 _partial 安排读取完整历史。
    budget = CHAT_PREVIEW_BYTES - len(json.dumps(result, ensure_ascii=False).encode("utf-8")) - 8
    records = []
    for message in reversed(messages[-CHAT_PREVIEW_MESSAGES:]):
        if not isinstance(message, dict):
            break
        encoded = json.dumps(message, ensure_ascii=False)
        size = len(encoded.encode("utf-8")) + 2
        if size > budget:
            break
        budget -= size
        records.append(encoded)
    result["messages"] = json.loads("[" + ",".join(reversed(records)) + "]")
    result["_partial"] = result["_partial"] or count > len(records)
    return result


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

    CHAT_SLOTS = 8
    CHAT_MAX_BYTES = CHAT_PREVIEW_BYTES
    CHAT_TOTAL_BYTES = 1024 * 1024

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
        self.chat_cache: OrderedDict[str, tuple[bytes, int]] = OrderedDict()
        self.chat_recent: OrderedDict[str, None] = OrderedDict()
        self.chat_write_serial = 0
        self.chat_writes: set[tuple] = set()
        self.chat_latest_write: dict[tuple[str, str], int] = {}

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

    def chat_allowed(self) -> bool:
        ui = self.ui
        return bool(not self.background and not ui._stopped and ui.phone
                    and not ui._full_account_ban and not ui._policy_pending())

    def cancel(self) -> None:
        # 增加两类代次令牌，使主页面预构建和聊天预读同时失效；取消准备不改持久聊天数据。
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
        # 按能力探测串行追赶最新启用意图；调用超时可能已在原生成功，因此尝试显式释放不确定租约。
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
            # 原生设置跨 await 生效，用户可能在等待中切换模式。每轮只确认实际发出去的值，
            # 若目标又变了就继续同步最新值，避免接口返回时错误覆盖用户刚做的选择。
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

    def _preparation_target(self):
        ui = self.ui
        scenes = getattr(ui, "_oxygen_scenes", None)
        if scenes is not None and scenes.native and ui.liquid_ui and scenes.live(ui):
            return (id(scenes.host), scenes.key), ("chat", "mine")
        if ui._primary_stack is not None:
            return (id(ui._primary_stack), ui._primary_scene_key), ("mine", "search", "chat")
        return None, ()

    def schedule(self) -> None:
        self.sync_native()
        ui = self.ui
        # Reading recent messages is basic navigation preparation in every
        # theme; the opt-in native material mode only controls pane/GPU work.
        self._schedule_chats()
        key, tabs = self._preparation_target()
        if not self.preparation_allowed() or key is None:
            self.generation += 1
            self.pending = None
            return
        if self.pending is not None and self.pending[1] == key:
            return
        if all(ui._primary_panes[tab].content.content is not None for tab in tabs):
            return
        self.generation += 1
        token = (self.generation, key)
        self.pending = token
        ui.page.run_task(self._prepare, token)

    def idle(self, token: tuple) -> bool:
        ui = self.ui
        return (self.pending == token and self.preparation_allowed()
                and token[1] == self._preparation_target()[0]
                and self._quiet())

    def _quiet(self) -> bool:
        # 预构建只能发生在无导航、无弹层、无聊天和无手势交互时，避免抢占关键帧或重置输入控制器。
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
        # 写入开始即使预览失效，并记录最新写序号，避免在途预读覆盖新消息。
        if not name.startswith("chat:"):
            return None
        self.chat_write_serial += 1
        token = (scope, name, self.chat_write_serial)
        self.chat_writes.add(token)
        self.chat_latest_write[(scope, name)] = token[2]
        if scope == self.chat_scope:
            self.chat_cache.pop(name, None)
        return token

    # 两个计数解决不同的竞争。chat_write_serial 使写入前开始的预读失效，
    # chat_latest_write 按房间筛掉晚于新写入才完成的旧写入。两者都不是服务端消息游标。
    def finish_cache_write(self, token: tuple | None, value: dict | None = None) -> None:
        if token is not None:
            self.chat_writes.discard(token)
            self.chat_write_serial += 1
            if self.chat_latest_write.get(token[:2]) == token[2]:
                self.chat_latest_write.pop(token[:2], None)
                # An optimistic in-memory snapshot can be newer than this
                # completed write. Populate only if nobody has replaced it.
                if isinstance(value, dict) and (self.chat_scope != token[0]
                                               or token[1] not in self.chat_cache):
                    self.remember_chat(token[0], token[1], value)

    def _ensure_chat_scope(self, scope: str) -> bool:
        if scope != self.ui._cache_scope():
            return False
        if self.chat_scope != scope:
            self.chat_generation += 1
            self.chat_pending = None
            self.chat_cache.clear()
            self.chat_recent.clear()
            self.chat_scope = scope
        return True

    def note_chat(self, scope: str, name: str) -> None:
        if not name.startswith("chat:") or not self._ensure_chat_scope(scope):
            return
        self.chat_recent[name] = None
        self.chat_recent.move_to_end(name)
        while len(self.chat_recent) > self.CHAT_SLOTS:
            self.chat_recent.popitem(last=False)

    def remember_chat(self, scope: str, name: str, value: dict) -> None:
        # 预览按账号分区、LRU 淘汰，并受总内存预算约束；marshal 仅用于本进程创建的快照。
        if (not name.startswith("chat:") or not self.chat_allowed()
                or not self._ensure_chat_scope(scope)):
            return
        preview = make_chat_preview(value)
        # This codec is only used for our own in-memory JSON data. A tap only
        # decodes a tiny prepared snapshot; it does no JSON encoding or disk I/O.
        encoded = marshal.dumps(preview)
        size = len(encoded)
        self.chat_write_serial += 1  # In-flight idle reads cannot replace this snapshot.
        self.chat_cache[name] = (encoded, size)
        self.chat_cache.move_to_end(name)
        while (len(self.chat_cache) > self.CHAT_SLOTS
               or sum(row[1] for row in self.chat_cache.values()) > self.CHAT_TOTAL_BYTES):
            self.chat_cache.popitem(last=False)

    def take_chat(self, scope: str, name: str) -> dict | None:
        """Reusable recent data, with an independent copy for each conversation."""
        cached = self.chat_cache.get(name)
        if (not self.chat_allowed() or scope != self.ui._cache_scope()
                or scope != self.chat_scope or cached is None):
            return None
        self.chat_cache.move_to_end(name)
        return marshal.loads(cached[0])

    def _schedule_chats(self) -> None:
        if not self.chat_allowed():
            self.chat_generation += 1
            self.chat_pending = None
            self.chat_cache.clear()
            return
        scope = self.ui._cache_scope()
        self._ensure_chat_scope(scope)
        if self.chat_pending is not None:
            return
        token = (self.chat_generation, scope)
        self.chat_pending = token
        self.ui.page.run_task(self._prepare_chats, token)

    def _chat_idle(self, token: tuple) -> bool:
        return (self.chat_pending == token and self.chat_allowed() and self._quiet()
                and token == (self.chat_generation, self.ui._cache_scope()))

    async def _prepare_chats(self, token: tuple) -> None:
        # 每轮只预读有限候选；读取后检查账号、空闲状态及写序号，旧磁盘结果不能替换更新的内存预览。
        """A bounded idle pass: disk/JSON off the UI loop, no network requests."""
        ui = self.ui
        try:
            await asyncio.sleep(0.20)
            # 优先预热用户最近打开的房间，再轮流补好友和群聊列表前几项。去重后共享 CHAT_SLOTS，
            # 这样即使账号有很多联系人，也不会为一轮预热遍历和加载整个聊天库。
            candidates = list(reversed(self.chat_recent))
            for index in range(self.CHAT_SLOTS):
                for kind, rows, key in (("friend", ui.friends, "phone"), ("group", ui.groups, "id")):
                    if index < len(rows) and rows[index].get(key):
                        candidates.append(f"chat:{kind}:{rows[index][key]}")
            for name in list(dict.fromkeys(candidates))[:self.CHAT_SLOTS]:
                if not self._chat_idle(token):
                    return
                if name in self.chat_cache:
                    continue
                if any(t[:2] == (token[1], name) for t in self.chat_writes):
                    continue
                revision = self.chat_write_serial

                value = await asyncio.to_thread(ui.store.read_chat_preview, token[1], name)
                if not self._chat_idle(token):
                    return
                if revision != self.chat_write_serial or not isinstance(value, dict):
                    continue
                self.remember_chat(token[1], name, value)
                await asyncio.sleep(0.08)
        except Exception:
            # Actual navigation still reads the authoritative local cache.
            pass
        finally:
            if self.chat_pending == token:
                self.chat_pending = None

    async def _prepare(self, token: tuple) -> None:
        # 在主页面动画稳定后逐页预构建；保留 AI 上下文，并只更新离屏面板。
        ui = self.ui
        try:
            # Let the visible page and its entry transition settle first.
            await asyncio.sleep(0.45)
            for tab in self._preparation_target()[1]:
                if not self.idle(token):
                    return
                pane = ui._primary_panes[tab]
                if pane.content.content is not None:
                    continue
                # 构造离屏搜索页也可能修改宿主上的 AI 会话引用。用 finally 保留用户当前上下文，
                # 同时通过 Oxygen 的 populate 维护页面自己的缓存标记。新增预热入口时也要检查副作用。
                context, record = ui.ai_context, ui.current_ai_record
                scenes = getattr(ui, "_oxygen_scenes", None)
                try:
                    if scenes is not None and scenes.live(ui):
                        scenes.populate(ui, tab)
                    else:
                        pane.content.content = ui._primary_view(tab)
                finally:
                    ui.ai_context, ui.current_ai_record = context, record
                if tab == "mine" and scenes is None:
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
