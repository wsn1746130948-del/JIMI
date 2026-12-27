"""Optional, local-only checkpoint. No automatic file writes and no wire format.

A host stores the string in its per-account private store plus its own authoritative
reset marker. Reject stale, cross-account, corrupt or wider-permission snapshots.
This module provides validation and isolation, not encryption or authentication.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict
import json
import re

from .learning import Cell, fingerprint
from .policy import DAY, SURFACES, number, timestamp
from .profile import Evidence, Profile, SOURCES
from .ranking import Ranker
from .routines import MAX_PATTERNS, WINDOW
from .android import local_parts
from .topics import BASE_LABELS, LABELS

_LIMIT = 512 * 1024
_DIGEST = re.compile(r"^[a-f0-9]{24}$")
_INTENT = re.compile(r"^[a-z_]{1,30}$")


def _header(e):
    return {
        "version": 1, "owner": e._scope, "generation": e._generation, "floor": e._floor,
        "access": fingerprint(json.dumps(asdict(e._access), sort_keys=True)),
    }


def write_state(e):
    # 这是账号隔离的本地恢复格式，和服务端画像接口各自有字段白名单。
    # 加字段时同步改 _header、load_state 的类型/容量校验和撤权清理；先判断它
    # 是否真的需要跨进程留存，不能直接序列化 Engine 或完整 View。
    now = e._now()
    data = _header(e)
    if not e._access.enhanced:
        return ""
    # No private phrases, app observations, local titles, raw events, location,
    # recent tasks, transient model features, or active presentation tickets.
    data.update(
        at=now, boundaries=e._floors,
        interests=[[source, topic, row.at, row.slow, row.actions, list(row.days)]
                   for (source, topic), row in sorted(e._profile.evidence.items())
                   if topic in LABELS and row.slow > 0 and row.at > e._boundary(source)],
        # Server message streams need one high watermark and a bounded tie set
        # at that instant. Do not serialize one record per message.
        # Pathological ties can exceed the storage budget across 256 rooms.
        # A sealed instant (empty set) treats the ms as already processed on
        # restore. Losing an extremely late tie is preferable to double credit.
        streams=[[stream, at, sorted(keys) if len(keys) <= 16 else []]
                 for stream, (at, keys) in e._cursors.items()],
        dialogs=list(e._dialog_offsets.items()),
        routines=[[key, day, mask] for key, (day, mask) in e._profile.routines.entries.items()
                  if key not in e._profile.routines.transient],
        nonchat=[[key, source] for key, source in e._seen.items() if source != "chat"][-512:],
        marks=[[action, ref, at, [k for k in labels if k in LABELS], enhanced]
               for (action, ref), (at, labels, enhanced) in e._profile.marks.items()
               if enhanced and any(k in LABELS for k in labels)],
        feedback=[[k, row.z, row.n, row.updated] for k, row in e._ranker.model.weights.items()
                  if k not in e._ranker.model.ephemeral],
        # Exposure IDs mean the same task can cool down across app launches.
        # Do not persist feed browsing, app pairings or per-impression timestamps.
        shown=[[area, key, family, intent, at // 3_600_000] for (area, key), (at, family, intent)
               in e._ranker.shown.items() if area != "feed" and 0 <= now - at <= 3 * DAY],
        rejected=list(e._ranker.negative.items()),
    )
    result = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    if len(result) > _LIMIT:
        raise ValueError("Checkpoint exceeds local budget")
    return result


def _require(condition):
    if not condition:
        raise ValueError("Invalid local state")


def _rows(data, key, limit):
    value = data[key]
    _require(type(value) is list and len(value) <= limit)
    return value


def load_state(e, payload):
    # 只能往尚未接收行为的新引擎中恢复。逐项验证完成后才在函数末尾统一替换，
    # 任一字段损坏均让调用者按未恢复处理，避免混合半份旧状态和本次新行为。
    if (not e._access.enhanced or not e._restorable or e._revision or e._pending
            or type(payload) is not str or not 0 < len(payload) <= _LIMIT):
        return False
    now = e._now()
    try:
        raw = json.loads(payload)
        _require(isinstance(raw, dict))
        for key, value in _header(e).items():
            _require(type(value) is type(raw[key]) and value == raw[key])
        saved = raw["at"]
        _require(timestamp(saved) and e._floor <= saved <= now)
        bounds = raw["boundaries"]
        _require(type(bounds) is dict)
        for source, at in bounds.items():
            _require(source in (*SOURCES, "shared", "weather", "installed", "usage", "basic")
                     and timestamp(at) and at <= saved)
        _require(all(bounds.get(k, 0) >= t for k, t in e.boundaries.items()))
        state = Profile(e._policy, e._zone)
        ranker = Ranker(e._policy, e._scorer, e._seed)
        seen, cursors, dialogs = OrderedDict(), OrderedDict(), OrderedDict()
        for source, topic, at, slow, count, days in _rows(raw, "interests", 512):
            _require(source in SOURCES and getattr(e._access, source) and topic in LABELS
                     and timestamp(at) and max(e._floor, bounds.get(source, 0)) < at <= saved
                     and number(slow, 45.) and type(count) is int and 0 <= count <= 1000
                     and type(days) is list and len(days) <= 12
                     and all(type(d) is int and 719160 <= d <= 766650 for d in days))
            state.evidence[source, topic] = Evidence(at, 0., slow, count, tuple(sorted(set(days))))
        for stream, at, ties in _rows(raw, "streams", 256):
            _require(e._access.chat and _DIGEST.fullmatch(stream) and timestamp(at)
                     and max(e._floor, bounds.get("chat", 0)) < at <= saved
                     and type(ties) is list and len(ties) <= 16
                     and all(_DIGEST.fullmatch(x) for x in ties))
            cursors[stream] = at, set(ties)
        for stream, n in _rows(raw, "dialogs", 256):
            _require(e._access.chat and _DIGEST.fullmatch(stream) and type(n) is int and 0 < n <= 4096)
            dialogs[stream] = n
        today = local_parts(saved, e._zone)[0]
        for key, day, mask in _rows(raw, "routines", MAX_PATTERNS):
            _require(_DIGEST.fullmatch(key) and type(day) is int and 719160 <= day <= today + 1
                     and type(mask) is int and 0 < mask < 1 << WINDOW and mask & 1)
            state.routines.entries[key] = day, mask
        for key, source in _rows(raw, "nonchat", 512):
            _require(_DIGEST.fullmatch(key) and source in ("public", "search", "tools")
                     and getattr(e._access, source))
            seen[key] = source
        for action, key, at, topics, enhanced in _rows(raw, "marks", 256):
            _require(e._access.public and enhanced is True and action in ("favorite", "like")
                     and _DIGEST.fullmatch(key) and timestamp(at)
                     and max(e._floor, bounds.get("public", 0)) < at <= saved
                     and type(topics) is list and 1 <= len(topics) <= 12
                     and all(k in LABELS for k in topics))
            state.marks[action, key] = at, tuple(topics), True
        for key, z, n, at in _rows(raw, "feedback", e._policy.model_limit):
            _require(e._access.feedback and _DIGEST.fullmatch(key) and timestamp(at)
                     and e._floor <= at <= saved and number(n, 1e10)
                     and type(z) in (int, float) and -1e10 <= z <= 1e10)
            ranker.model.weights[key] = Cell(z, n, at)
        for area, key, family, aim, hour in _rows(raw, "shown", e._policy.max_exposures):
            _require(area in SURFACES[:2] and _DIGEST.fullmatch(key) and family in BASE_LABELS
                     and _INTENT.fullmatch(aim) and type(hour) is int and 0 <= hour * 3_600_000 <= saved)
            ranker.shown[area, key] = hour * 3_600_000, family, aim
        ranker.round = len(ranker.shown)
        for key, at in _rows(raw, "rejected", 128):
            _require(e._access.feedback and _DIGEST.fullmatch(key) and timestamp(at) and e._floor <= at <= saved)
            ranker.negative[key] = at
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return False
    # Only replace state after the whole snapshot passes validation.
    e._profile, e._ranker = state, ranker
    e._seen, e._cursors, e._dialog_offsets = seen, cursors, dialogs
    e._floors = bounds
    e._restorable = False
    e._lease = object()
    return True
