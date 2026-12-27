"""Load a first chat window without committing an incomplete preview as full history."""
from __future__ import annotations

import marshal
import sqlite3
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from jimitalk_phone import MobileUI


def _initial_cache(ui: MobileUI, scope: str, cache_key: str,
                   pending: dict | None) -> tuple[dict, bool, bool]:
    """Return the snapshot, whether it was prepared and whether hydration is needed."""
    cached = ui._performance.take_chat(scope, cache_key)
    prepared = cached is not None
    deferred = cached is None and (
        ui._native_scene_motion or (ui.liquid_ui and ui._liquid_native_page_motion)
    )
    if cached is None:
        if deferred:
            cached = {}
        elif pending:
            try:
                cached = ui.store.read_cache(scope, cache_key, raise_errors=True)
            except (OSError, sqlite3.Error, ValueError, TypeError):
                cached, deferred = {}, True  # Keep unread history protected on recovery too.
        else:
            cached = ui.store.read_cache(scope, cache_key)
    deferred = deferred or bool(cached.get("_partial"))
    return cached, prepared, deferred


def _merge_pending(ui: MobileUI, cached: dict, pending: dict) -> dict:
    retained = marshal.loads(pending["value"])
    cached = dict(cached)
    offset = max(0, int(cached.get("_history_count") or 0)
                 - len(ui._cached_records(cached.get("messages")))) if cached.get("_partial") else 0
    recent = ui._cached_records(cached.get("messages"))
    retained_records = ui._cached_records(retained.get("messages"))
    recent_keys = {ui._message_cache_id(message): index for index, message in enumerate(recent)}
    overlap = next(((index, recent_keys[ui._message_cache_id(message)])
                    for index, message in enumerate(retained_records)
                    if ui._message_cache_id(message) in recent_keys), None)
    if cached.get("_partial") and overlap and overlap[0] > 0 and overlap[1] == 0:
        # The immutable pending snapshot can contain an older prefix
        # trimmed from the 30-message memory copy. Keep chronology.
        cached["messages"] = ui._merge_outgoing_records(retained_records, recent)
        offset = max(0, offset - overlap[0])
    else:
        cached["messages"] = ui._merge_outgoing_records(recent, retained_records)
    deleted = pending.get("deleted", set())
    cached["messages"] = [message for message in cached["messages"]
                          if ui._message_cache_id(message) not in deleted]
    cached["_history_count"] = offset + len(cached["messages"])
    try:
        cached["next_index"] = max(int(cached.get("next_index") or 0), int(retained.get("next_index") or 0))
    except (TypeError, ValueError):
        pass
    return cached


def _restore_messages(ui: MobileUI, cached: dict, deferred: bool) -> None:
    ui.chat_messages = ui._cached_records(cached.get("messages"))
    room = ui._outgoing_room(ui.active_chat, ui._cache_scope())
    live = ui._outgoing_records.get(room, {})
    for message in ui.chat_messages:
        if (message.get("_send_state") == "sending" and message.get("client_message_id") not in live
                and (*room, message.get("client_message_id")) not in ui._sending_ids):
            message.update(_send_state="failed", _send_error="发送未确认，点击重试")
    if live:
        ui.chat_messages = ui._merge_outgoing_records(ui.chat_messages, live.values())
    try:
        ui.chat_next_index = max(0, int(cached.get("next_index") or 0))
    except (TypeError, ValueError):
        ui.chat_next_index = 0
    ui._last_chat_anchor_key = ""
    ui._chat_bubble_cache = {}
    # 预览中第 0 条很可能是完整历史的第几百条。保留前面省略的条数，恢复完整历史后
    # render_chat_messages 仍能为同一条尾部消息构造相同的滚动锚点。
    ui._chat_record_offset = max(0, int(cached.get("_history_count") or len(ui.chat_messages))
                                   - len(ui.chat_messages)) if deferred else 0
    ui._chat_window_start = max(0, len(ui.chat_messages) - 80)
    ui._chat_older_control = None
    ui.pending_mentions.clear()
    ui.chat_epoch += 1


def open_history(ui: MobileUI) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Return the original pending record and the live loader. They may be the same object."""
    # 打开会话时会遇到三份不同时间的数据：磁盘历史、预热的尾部预览、尚未写完的本机消息。
    # 先用已有数据出首屏，再由 _load_chat_cache 合并。不能拿首屏的长度推断历史总量。
    scope, cache_key = ui._cache_scope(), ui._chat_cache_key(ui.active_chat)
    ui._performance.note_chat(scope, cache_key)
    pending = ui._chat_cache_pending.get((scope, cache_key))
    previous_loading = ui._chat_cache_loading
    if previous_loading is not None:
        previous_loading["host"] = None  # Unsaved bytes do not retain a closed control tree.
    cached, prepared, deferred = _initial_cache(ui, scope, cache_key, pending)
    if pending and isinstance(pending.get("value"), bytes):
        cached = _merge_pending(ui, cached, pending)
    _restore_messages(ui, cached, deferred)
    loading = (pending or dict(scope=scope, name=cache_key, dirty=False)) if deferred else None
    if loading is not None:
        loading.update(epoch=ui.chat_epoch, host=None,
                       history_count=int(cached.get("_history_count") or len(ui.chat_messages)))
    elif not prepared:
        ui._performance.remember_chat(scope, cache_key, cached)
    ui._chat_cache_loading = loading
    return pending, loading
