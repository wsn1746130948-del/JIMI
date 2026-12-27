"""Cross-device interest sync. Durable requests contain conclusions and cursors."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from jimi_interest_catalog import BASE_LABELS, DETAIL_LABELS


_ID = re.compile(r"[a-f0-9]{32}\Z")
_STREAM = re.compile(r"[a-f0-9]{64}\Z")
_MS_DAY = 86_400_000
_MAX_PENDING = 512
_MAX_RESPONSE = 512 * 1024
_DIRECT_RISK = ("我想自杀", "我准备自杀", "我打算自杀", "我想结束自己的生命")
_RISK_CONTEXT = ("新闻", "电影", "小说", "台词", "转发", "引用", "游戏", "我不想", "怎么办")


def _now():
    return int(time.time() * 1000)


def chat_candidates(uid, kind, target, phone, messages, *, after=0):
    """Use server UUIDs, never the phone's local optimistic-send identifier."""
    from jimi_personalization import text_category

    if not uid or not target or not phone or kind not in {"friend", "group"}:
        return []
    room = hashlib.sha256(json.dumps([str(uid), kind, str(target)], separators=(",", ":")).encode()).hexdigest()
    result = []
    for item in messages:
        if not isinstance(item, dict) or str(item.get("sender")) != str(phone) or item.get("type") != "text":
            continue
        stamp, identifier = item.get("created_at"), item.get("id")
        if type(stamp) is not int or stamp <= after or not isinstance(identifier, str) or not _ID.fullmatch(identifier):
            continue
        if any(item.get(key) for key in ("share_data", "forwarded", "quoted_message", "reply_to")):
            continue
        category = text_category(item.get("msg"))
        if category:
            message_key = hashlib.sha256(f"{room}:{identifier}".encode("ascii")).hexdigest()[:32]
            result.append((room, stamp, message_key, category))
    return result


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def transport(base_url, phone, token, path="", payload=None):
    if not token:
        raise ValueError("Profile login grant unavailable")
    if urlsplit(base_url).scheme != "https":
        raise ValueError("Profile sync requires HTTPS")
    address = base_url.rstrip("/") + "/api/portrait" + path
    data = None if payload is None else json.dumps({**payload, "phone": phone}).encode()
    if data is None:
        address += "?" + urlencode({"phone": phone})
    request = Request(address, data=data, headers={
        "Accept": "application/json", "Content-Type": "application/json", "X-JIMI-Portrait-Version": "1",
        "X-JIMI-Oxygen-Token": token, "User-Agent": "JimiTalk/3.2.0",
    })
    try:
        response = build_opener(_NoRedirect()).open(request, timeout=7)
    except HTTPError as exc:
        if exc.code != 409:
            exc.close()
            raise
        response = exc
    with response:
        data = response.read(_MAX_RESPONSE + 1)
        status = getattr(response, "status", getattr(response, "code", 200))
    if len(data) > _MAX_RESPONSE:
        raise ValueError("Profile response too large")
    body = json.loads(data)
    if not isinstance(body, dict) or not isinstance(body.get("portrait"), dict):
        raise ValueError("Invalid profile response")
    return status, body["portrait"]


# 本机待同步状态与服务端 PortraitStore 成对维护。定位重复计分先分清两种重复：
# 同一批网络重试看 flight 和 request_id，不同设备各自处理同一条消息看会话游标。
# 这个日志不等于消息历史库；扩展记录字段时不要将原文、逐次应用记录或坐标写入请求。
class Journal:
    """One persistent snapshot and one in-flight operation per local account."""
    _lock = threading.RLock()

    def __init__(self, path, scope):
        self.path = Path(path)
        self.scope = str(scope)

    def _change(self, action):
        with self._lock, closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("CREATE TABLE IF NOT EXISTS portraits (scope TEXT PRIMARY KEY, value TEXT NOT NULL)")
            found = db.execute("SELECT value FROM portraits WHERE scope=?", (self.scope,)).fetchone()
            state = json.loads(found[0]) if found else {}
            before = json.dumps(state, separators=(",", ":"))
            result = action(state)
            after = json.dumps(state, separators=(",", ":"))
            if before != after:
                db.execute("INSERT OR REPLACE INTO portraits VALUES (?, ?)", (self.scope, after))
            return result

    def add_category(self, category, points, at=None):
        self.add_categories((category,), points, at)

    def add_categories(self, categories, points, at=None):
        labels = tuple(dict.fromkeys(key for key in categories if key in BASE_LABELS or key in DETAIL_LABELS))
        if not labels or type(points) is not int or not 1 <= points <= 8:
            return
        def apply(state):
            stamp = int(at or _now())
            if stamp <= max(state.get("pending_floor", 0), state.get("snapshot", {}).get("history_floor", 0)):
                return
            events = state.setdefault("events", [])
            for key in labels[:max(0, _MAX_PENDING - len(events))]:
                events.append([uuid4().hex, stamp, key, points])
        self._change(apply)

    def add_chat(self, rows, *, report_change=False):
        """Existing callers get queue acceptance; ranking can also ask whether data changed."""
        from jimi_personalization import _WORDS

        def apply(state):
            existing = state.get("chat", [])
            known = {(room, stamp, identifier): category for room, stamp, identifier, category in existing}
            before = len(known)
            snapshot = state.get("snapshot", {})
            cursors = snapshot.get("cursors", {})
            floor = max(snapshot.get("history_floor", 0), state.get("pending_floor", 0))
            all_queued = True
            now = _now()
            for room, stamp, identifier, category in sorted(rows):
                if (category in _WORDS and _STREAM.fullmatch(room) and _ID.fullmatch(identifier)
                        and floor < stamp <= now
                        and [stamp, identifier] > cursors.get(room, [-1, ""])):
                    key = room, stamp, identifier
                    if key in known:
                        continue
                    if len(known) >= _MAX_PENDING:
                        all_queued = False
                    else:
                        known[key] = category
            changed = len(known) > before
            if changed:
                state["chat"] = [[*key, known[key]] for key in sorted(known)]
            return all_queued, changed
        accepted, changed = self._change(apply) if rows else (True, False)
        return (accepted, changed) if report_change else accepted

    def labels(self, *, include_state=False):
        def read(state):
            rows = state.get("snapshot", {}).get("labels", [])
            if include_state:
                return tuple((item["label"], item["score"], item["updated_at"], item.get("state", "learning"))
                             for item in rows)
            return tuple((item["label"], item["score"], item["updated_at"]) for item in rows)
        return self._change(read)

    def pending_conversation_scores(self):
        """Local ranking input. Read the existing queue without consuming or extending it."""
        from jimi_personalization import _HALF_LIFE

        def read(state):
            snapshot = state.get("snapshot", {})
            floor = max(snapshot.get("history_floor", 0), state.get("pending_floor", 0))
            cursors = snapshot.get("cursors", {})
            additions = [(stamp, label, 2) for room, stamp, key, label in state.get("chat", ())
                         if [stamp, key] > cursors.get(room, [-1, ""])]
            additions.extend((stamp, label, points) for key, stamp, label, points in state.get("events", ())
                             if key.startswith("ai-"))
            # Keep each sum at its last observation time. Re-reading the same
            # queue gives identical scores, and the ranker ages them as usual.
            scores = {}
            for stamp, label, points in sorted(additions):
                if stamp <= floor or label not in BASE_LABELS:
                    continue
                old, previous = scores.get(label, (0, stamp / 1000))
                at = stamp / 1000
                value = old * .5 ** ((at - previous) / _HALF_LIFE)
                scores[label] = (min(100, value + points), at)
            return scores
        return self._change(read)

    def history_floor(self):
        return self._change(lambda state: state.get("snapshot", {}).get("history_floor", 0))

    def cached_ranking(self):
        """Read the reset barrier and synced labels from the same committed snapshot."""
        _, _, floor, labels, _ = self.recommendation_snapshot(include_pending=False)
        return floor, labels

    def recommendation_snapshot(self, *, include_pending=True):
        """Atomic read for the phone ranker. A pending local clear wins offline."""
        # 返回顺序由 jimi_reco_mobile 的 _restore 和 Session.snapshot_changed 解包。
        # 这五项必须来自同一次读取，避免把清空前的标签与清空后的代次拼在一起。
        def read(state):
            snapshot = state.get("snapshot", {})
            labels = () if state.get("reset") else snapshot.get("labels", ())
            floor = max(state.get("pending_floor", 0) if include_pending else 0, snapshot.get("history_floor", 0))
            return snapshot.get("epoch", 0), snapshot.get("version", 0), floor, [
                (row["label"], row["score"], row["updated_at"], row.get("state", "learning")) for row in labels
            ], bool(state.get("reset"))
        return self._change(read)

    def analysis_floor(self):
        return self._change(lambda state: max(state.get("pending_floor", 0),
                                              state.get("snapshot", {}).get("history_floor", 0)))

    def pending_rebuild(self):
        return self._change(lambda state: bool(state.get("reset", {}).get("rebuild")))

    def pending(self):
        return self._change(lambda state: bool(state.get("reset") or state.get("flight")
                                               or state.get("events") or state.get("chat")))

    def pending_reset(self):
        return self._change(lambda state: bool(state.get("reset")))

    def stop_chat(self):
        def discard(state):
            state.pop("chat", None)
            state.pop("risk", None)
            state["events"] = [row for row in state.get("events", ()) if not row[0].startswith("ai-")]
            flight = state.get("flight", {})
            if (flight.get("body", {}).get("cursors")
                    or any(key.startswith("ai-") for key in flight.get("events", ()))):
                state.pop("flight", None)
        self._change(discard)

    def add_ai(self, record_id, created_at, messages, *, only_latest=False, skip_first=False):
        from jimi_personalization import text_category

        if not isinstance(record_id, str) or not re.fullmatch(r"[0-9a-f]{12,64}", record_id):
            return []
        turns = [item.get("content") for item in messages
                 if isinstance(item, dict) and item.get("role") == "user" and isinstance(item.get("content"), str)]
        key = hashlib.sha256(record_id.encode("ascii")).hexdigest()[:32]
        now = _now()

        def apply(state):
            handles = state.setdefault("ai_offsets", {})
            start = max(handles.get(key, 0), int(skip_first))
            if only_latest:
                start = max(start, len(turns) - 1)
            stamp = now if only_latest else created_at
            floor = max(state.get("pending_floor", 0), state.get("snapshot", {}).get("history_floor", 0))
            queue = state.setdefault("events", [])
            observed = []
            for index in range(start, len(turns)):
                if floor < stamp <= now:
                    phrase = turns[index]
                    category = text_category(phrase)
                    if category and len(queue) >= _MAX_PENDING:
                        break
                    if category:
                        queue.append(["ai-" + uuid4().hex, stamp, category, 2])
                    observed.append({"type": "text", "msg": phrase, "created_at": stamp})
                handles[key] = index + 1
            while len(handles) > 256:
                handles.pop(next(iter(handles)))
            return observed

        return self._change(apply)

    def observe_risk(self, messages):
        """Keep only recent corroborating days and a reminder cooldown locally."""
        now = _now()
        cutoff = now - 14 * _MS_DAY
        history_floor = self.analysis_floor()
        days = set()
        for message in messages:
            stamp = message.get("created_at")
            if (type(stamp) is not int or not cutoff <= stamp <= now or stamp <= history_floor
                    or message.get("type") != "text"
                    or message.get("share_data") or message.get("forwarded") or message.get("quoted_message")):
                continue
            phrase = message.get("msg")
            if not isinstance(phrase, str):
                continue
            sentence = phrase.lstrip()[:360]
            normalized = re.sub(r"[\s，。！、,.!?]", "", sentence)
            if (normalized.startswith(_DIRECT_RISK)
                    and not any(context in normalized for context in _RISK_CONTEXT)):
                days.add(stamp // _MS_DAY)
        if not days:
            return False
        def apply(state):
            floor = max(state.get("pending_floor", 0), state.get("snapshot", {}).get("history_floor", 0))
            risk = state.setdefault("risk", {})
            recent = {day for day in (*risk.get("days", ()), *days)
                      if day >= cutoff // _MS_DAY and (not floor or day > floor // _MS_DAY)}
            risk["days"] = sorted(recent)
            if len(recent) >= 2 and now - risk.get("last_notice", 0) >= 14 * _MS_DAY:
                risk["last_notice"] = now
                return True
            return False
        return self._change(apply)

    @staticmethod
    def _receive(state, snapshot, *, resetting=False):
        previous = state.get("snapshot")
        if previous and (previous["epoch"], previous["version"]) > (snapshot["epoch"], snapshot["version"]):
            return
        if previous and previous["epoch"] != snapshot["epoch"] and not resetting:
            # Another device reset the profile. Drop the old derived deltas.
            floor = snapshot.get("history_floor", 0)
            state["events"] = [row for row in state.get("events", ()) if floor and row[1] > floor]
            state["chat"] = [row for row in state.get("chat", ()) if floor and row[1] > floor]
            state.pop("flight", None)
            state.pop("risk", None)
            state.pop("ai_offsets", None)
        state["snapshot"] = snapshot

    @staticmethod
    def _operation(state):
        # 优先处理清空，其次原样重试已写入本机的请求，最后才组装新批次。
        # 若服务端已提交但响应丢失，重算分数或生成新请求 ID 会破坏回执去重。
        from jimi_personalization import _decayed

        if reset := state.get("reset"):
            if reset["epoch"] is None:
                reset["epoch"] = state["snapshot"]["epoch"]
            return "/reset", reset
        if flight := state.get("flight"):
            return "", flight["body"]
        snap = state["snapshot"]
        floor = snap.get("history_floor", 0)
        events = [row for row in state.get("events", ()) if row[1] > floor]
        if snap.get("detail_version") != 1:
            # A pre-upgrade server rejects a whole batch containing even one
            # unrecognised label. Keep the independently recorded parent signal.
            events = [row for row in events if row[2] in BASE_LABELS]
        prior = snap.get("cursors", {})
        chat = [row for row in state.get("chat", ())
                if row[1] > floor and row[1:3] > prior.get(row[0], [-1, ""])]
        state["events"], state["chat"] = events, chat
        if not events and not chat:
            return "", None
        # Richer labels can make batches wider. Leave room for cursor JSON under
        # the server's existing 16 KiB request ceiling.
        events, chat = events[:32], chat[:32]
        first = dict.fromkeys(row[0] for row in chat)
        streams = set(list(first)[:16])
        chat = [row for row in chat if row[0] in streams]
        limits = {}
        for stream, stamp, identifier, _ in chat:
            limits[stream] = [stamp, identifier]
        existing = {item["label"]: item for item in snap.get("labels", ())}
        updates = {}
        additions = [(stamp, label, points) for _, stamp, label, points in events]
        additions.extend((stamp, label, 2) for _, stamp, _, label in chat)
        now = _now()
        for stamp, label, points in sorted(additions):
            item = updates.get(label, existing.get(label, {}))
            updated = item.get("updated_at", stamp)
            # Offline observations may precede the previous committed update.
            # Age all additions to the same instant before combining them.
            value = _decayed(item.get("score", 0), updated / 1000, now / 1000)
            if not value:
                item = {}
            incoming = points * (0.5 ** (max(0, now - stamp) / (30 * _MS_DAY)))
            score = min(100, round(value + incoming))
            day = stamp // _MS_DAY
            last = item.get("last_day", -1)
            days = item.get("days", 0) + (day > last)
            observations = item.get("observations", 0) + 1
            status = "active" if score >= 7 and days >= 2 and observations >= 3 else "learning"
            updates[label] = {"category": "interest", "label": label, "score": score,
                              "state": status if score else "zero", "updated_at": now,
                              "days": days, "last_day": max(day, last), "observations": observations}
        body = {"epoch": snap["epoch"], "version": snap["version"], "request_id": uuid4().hex,
                "labels": list(updates.values()),
                "cursors": [{"stream": stream, "after": prior.get(stream), "through": end}
                            for stream, end in limits.items()]}
        state["flight"] = {"body": body, "events": [row[0] for row in events]}
        return "", body

    def sync(self, base_url, phone, token, *, request=transport):
        """Use the persisted body first. An accepted request may have lost its reply."""
        checked_capabilities = False
        for _ in range(4):
            def needs_snapshot(state):
                snapshot = state.get("snapshot")
                if not snapshot:
                    return True
                # A cached pre-upgrade snapshot cannot tell us what the server accepts
                # today. Check once before downgrading newly authorised observations.
                return (not checked_capabilities and snapshot.get("detail_version") != 1
                        and not state.get("flight") and not state.get("reset")
                        and any(row[2] in DETAIL_LABELS for row in state.get("events", ())))
            if self._change(needs_snapshot):
                _, snap = request(base_url, phone, token)
                self._change(lambda state: self._receive(state, snap))
                checked_capabilities = True
            path, body = self._change(self._operation)
            if body is None:
                _, snap = request(base_url, phone, token)
                self._change(lambda state: self._receive(state, snap))
                return
            status, snap = request(base_url, phone, token, path, body)
            def commit(state):
                # 网络请求期间本机可以清空、撤权或接收更多行为。先确认回应仍属于
                # 当前请求，成功后也只消费该次包含的事件，保留等待期间新增的部分。
                current = state.get("reset") if path else state.get("flight", {}).get("body")
                if current != body:
                    return
                self._receive(state, snap, resetting=bool(path) and status == 200)
                if path:
                    # A newer epoch already replaced this portrait. Replaying an
                    # older reset into it would erase newly accumulated signals.
                    state.pop("reset", None)
                    state.pop("pending_floor", None)
                else:
                    flight = state.pop("flight", None)
                    if status == 200 and flight:
                        done = set(flight["events"])
                        state["events"] = [row for row in state.get("events", ()) if row[0] not in done]
            self._change(commit)

    def queue_reset(self, rebuild=False):
        def clear(state):
            if state.get("reset") and state["reset"]["rebuild"] == bool(rebuild):
                return
            epoch = state.get("snapshot", {}).get("epoch")
            state.pop("flight", None)
            state.pop("chat", None)
            state.pop("events", None)
            state.pop("risk", None)
            state.pop("ai_offsets", None)
            if epoch is not None:
                state["snapshot"]["labels"] = []
            state["reset"] = {"epoch": epoch, "request_id": uuid4().hex, "rebuild": bool(rebuild)}
            state["pending_floor"] = 0 if rebuild else _now()
        self._change(clear)

    def reset(self, base_url, phone, token, rebuild=False, *, request=transport):
        self.queue_reset(rebuild)
        self.sync(base_url, phone, token, request=request)
