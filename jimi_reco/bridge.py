"""Input adapters for JIMI's existing authorized data. No calls back into a UI."""
from __future__ import annotations

from datetime import datetime
import re

from .android import local_parts, summarize_android
from .learning import fingerprint
from .policy import DAY, HOUR, timestamp, number
from .semantics import bundled_semantic, hint
from .topics import PUBLIC, Clue, analyze, post_clue, city_name


_ID = re.compile(r"[0-9a-f]{32}\Z")
_DIALOG_ID = re.compile(r"[0-9a-f]{12,64}\Z")
_NOT_OWN = ("forwarded", "quoted_message", "reply_to", "share_data", "is_forward",
            "encrypted", "secure", "private_relay", "is_system", "deleted", "recalled")


def _valid_ref(value):
    if type(value) is int:
        return 0 <= value < 10**124
    return type(value) is str and 0 < len(value) <= 124


def _date(value, zone):
    if timestamp(value):
        return value
    if not isinstance(value, str) or len(value) > 64:
        return 0
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=zone)
        result = int(dt.timestamp() * 1000)
        return result if timestamp(result) else 0
    except (OSError, ValueError, OverflowError):
        return 0


# 新增行为的第一站。先在这里确认来源、归属和产生时间，再把提取出的主题交给引擎。
# 对一次异步读取，开始时拿到的 port 必须一直用到返回；重新取得 port 会拿到新授权，
# 让本应作废的旧结果看起来像刚刚发起的读取。
class JimiPort:
    """A lease invalidated by sign-out, account reset or a grant change."""
    def __init__(self, engine, lease):
        self._engine = engine
        self._lease = lease

    @property
    def valid(self):
        return not self._engine._closed and self._lease is self._engine._lease

    def _ok(self, source, at):
        return self.valid and self._engine._admit(self._lease, source, at)

    def apps(self, *, at, installed=None, usage=None, since_ms=0, recent_only=False):
        """Consume installed_app_preferences and app_usage_preferences outputs.

        since_ms must be the actual lower bound supplied to the native query.
        A recent-only refresh does not erase a previous seven-day summary.
        """
        if not self._ok("installed", at):
            return False
        e = self._engine
        if at <= e._now() - e._policy.snapshot_ttl:
            return False
        if usage is not None and not self._ok("usage", at):
            usage = None
        ok = e._profile.apps.replace(
            e._access, e._policy, installed=installed, usage=usage, at=at, since=since_ms,
            floor=max(e._boundary("installed"), e._boundary("usage")) if usage is not None
            else e._boundary("installed"), recent_only=recent_only is True)
        if ok:
            e._revision += 1
        return ok

    def android_rows(self, apps, sessions, *, at, since_ms):
        """Optional simulator/alternate port. The existing app already aggregates on Android."""
        if not self._ok("installed", at):
            return False
        e = self._engine
        since = max(e._boundary("usage"), e._boundary("installed"), e._access.usage_since,
                    since_ms if timestamp(since_ms) else 0)
        installed, usage = summarize_android(e._access, apps, sessions, now=at, since=since, zone=e._zone)
        return self.apps(at=at, installed=installed, usage=usage, since_ms=since)

    def _text(self, origin, action, text, identifier, at):
        if not self._ok(origin, at) or not _valid_ref(identifier) or not isinstance(text, str):
            return False
        e = self._engine
        context = e._profile.recent_app(at) if origin in ("chat", "search") else ""
        clue = analyze(text, context, own=origin != "tools")
        # An optional last-resort, local-only match. Old archives must never
        # trigger a model invocation per line. No plugins receive user text.
        if (clue == Clue() and origin in ("chat", "search") and e._access.semantic
                and e._scorer is bundled_semantic and e._now() - at < e._policy.hint_ttl):
            clue = Clue(weak=hint(text))
        return e._record(self._lease, origin, at, f"{action}:{identifier}", action, clue)

    def search(self, text, *, event_id, at, submitted=True, suggested=False):
        # Suggestions train the choice model via react(), not by treating the
        # engine's own wording as a fresh first-person statement.
        return (submitted is True and suggested is False
                and self._text("search", "search", text, event_id, at))

    def feature(self, public_name, *, event_id, at, opened=True):
        return opened is True and self._text("tools", "feature", public_name, event_id, at)

    def history(self, rows):
        """Process a bounded view of the signed-in user's scoped JIMI history.

        No fetching or unscoped fallback. Reuse the history ID for live search
        submissions so a later rescan cannot count them again.
        """
        e = self._engine
        if not self.valid or not e._access.semantic or not isinstance(rows, (list, tuple)):
            return 0
        if len(rows) > 200:
            raise ValueError("Supply at most 200 JIMI history entries")
        accepted = 0
        for row in reversed(rows):
            if not isinstance(row, dict):
                continue
            if row.get("type") == "ai":
                accepted += self.ai(row)
                continue
            owner, identifier = row.get("profile_owner"), row.get("id")
            if (row.get("type") != "search" or not e._access.search or not _valid_ref(owner)
                    or fingerprint(str(owner)) != e._owner or not isinstance(identifier, str)
                    or not _DIALOG_ID.fullmatch(identifier) or any(row.get(k) for k in _NOT_OWN)
                    or row.get("profile_suggested_first") or row.get("profile_shared_first")):
                continue
            accepted += int(self.search(row.get("query"), event_id=identifier,
                                        at=_date(row.get("created_at"), e._zone)))
        return accepted

    def post(self, row, action, *, at, event_id=None, confirmed=True, foreground=False,
             active_ms=0, user_initiated=False, native_watched=False):
        """Forward confirmed interactions, never an automatic appearance.

        'native_watched' may only be set by FeedVideoPlayer's verified 'watched'
        callback for the still-current item. External anime has no such callback.
        """
        if not self.valid or confirmed is not True or not isinstance(row, dict):
            return False
        if action not in ("open", "dwell", "like", "unlike", "favorite", "unfavorite",
                          "watch", "share", "publish"):
            return False
        enhanced = self._ok("public", at)
        if not enhanced and not (action in ("favorite", "unfavorite") and self._ok("basic", at)):
            return False
        if any(row.get(key) for key in ("encrypted", "secure", "private_relay", "deleted")):
            return False
        if row.get("recommendation_source") == "shared_card":
            return False
        e = self._engine
        anime = row.get("kind") == "anime" or row.get("subject_id") is not None
        video = row.get("kind") == "video"
        ref = row.get("subject_id") if anime else row.get("id")
        if not _valid_ref(ref):
            return False
        reference = ("series:" if anime else "post:") + str(ref)
        if action == "open" and (video or anime or user_initiated is not True):
            return False
        if action == "dwell" and (anime or video or foreground is not True
                                  or type(active_ms) is not int or active_ms < e._policy.dwell_ms):
            return False
        if action == "watch" and (not (video or anime) or foreground is not True
                                  or user_initiated is not True
                                  or not ((video and not anime and native_watched is True)
                                          or (type(active_ms) is int and active_ms >= e._policy.min_watch_ms))):
            return False
        if action in ("favorite", "like", "unfavorite", "unlike"):
            # 收藏和点赞是可撤销状态。围绕同一条目更新标记，避免反复开关累积出高分。
            # 停留、主动观看等行为则需要独立的事件身份，走下方的记录路径。
            label = action.removeprefix("un")
            changed = e._profile.mark(label, fingerprint(reference), post_clue(row), at,
                                      enhanced, add=action == label)
            e._revision += int(changed)
            return changed
        if event_id is not None and not _valid_ref(event_id):
            return False
        # Default one positive per post/action/window, unless a confirmed,
        # distinct business-event ID is available (e.g. another share).
        suffix = str(event_id) if event_id is not None else str(at // (6 * HOUR))
        return e._record(self._lease, "public", at, f"{action}/{reference}/{suffix}",
                         action, post_clue(row))

    def chat(self, kind, conversation_id, messages):
        """Analyze only own confirmed ordinary text. Call in oldest-first batches."""
        e = self._engine
        if (not self.valid or not e._access.chat or not e._actor or kind not in ("friend", "group")
                or not _valid_ref(conversation_id) or not isinstance(messages, (tuple, list))):
            return 0
        if len(messages) > 128:
            raise ValueError("Supply up to 128 ordinary messages per batch")
        stream = fingerprint(f"room/{kind}/{conversation_id}")
        # 私聊和群聊的 ID 可能相同，因此分开维护进度。同毫秒可以有多条消息，
        # high 之前不再回放，恰好等于 high 的一批还要按消息 ID 区分。
        # 若改成分页倒序拉取，须先恢复批次先后顺序，否则新页会推进游标、跳过旧页。
        high, ids = e._cursors.get(stream, (0, set()))
        changed = 0
        own = []
        for row in messages:
            if (not isinstance(row, dict) or row.get("type") != "text"
                    or not _valid_ref(row.get("sender"))
                    or fingerprint(str(row["sender"])) != e._actor
                    or any(row.get(key) for key in _NOT_OWN)
                    or row.get("status") in ("pending", "sending", "failed")
                    or not isinstance(row.get("id"), str) or not _ID.fullmatch(row["id"])
                    or not self._ok("chat", row.get("created_at"))):
                continue
            own.append((row["created_at"], row["id"], row))
        for stamp, mid, row in sorted(own, key=lambda v: (v[0], v[1])):
            key = fingerprint(f"{stream}/{mid}")
            if stamp < high or (stamp == high and (key in ids or not ids or len(ids) == 128)):
                continue
            changed += int(self._text("chat", "message", row.get("msg"), key, stamp))
            if stamp > high:
                high, ids = stamp, set()
            if len(ids) < 128:
                ids.add(key)
        if own and self.valid:
            e._restorable = False
            e._cursors[stream] = high, ids
            e._cursors.move_to_end(stream)
            if len(e._cursors) > 256:
                e._cursors.popitem(last=False)
        return changed

    def ai(self, record, *, latest_at=None):
        """Use JIMI's owner-stamped, ordinary AI records, not assistant answers."""
        # 对话记录是不断增长的整段列表。先核实归属，再由对话进度找出新增部分。
        # 不能把“历史里能看见”当作归属证明，也不能把助手写的答案再喂回兴趣分析。
        e = self._engine
        if not self.valid or not e._access.chat or not isinstance(record, dict):
            return 0
        owner = record.get("profile_owner")
        dialog = record.get("id")
        messages = record.get("messages")
        if (not _valid_ref(owner) or fingerprint(str(owner)) != e._owner or
                not isinstance(dialog, str) or not _DIALOG_ID.fullmatch(dialog)
                or not isinstance(messages, list) or len(messages) > 4096
                or any(record.get(key) for key in _NOT_OWN)):
            return 0
        turns = [m for m in messages if isinstance(m, dict) and m.get("role") == "user"
                 and isinstance(m.get("content"), str)]
        marked = any(record.get(key) is True for key in
                     ("profile_search_recorded", "profile_suggested_first", "profile_shared_first"))
        created = _date(record.get("created_at"), e._zone)
        if not timestamp(created):
            return 0
        changed = 0
        # Full scans need trustworthy times. To add a new turn to an old thread
        # across a reset, the host must supply the live confirmed turn timestamp.
        stream = fingerprint("ai/" + dialog)
        first = max(e._dialog_offsets.get(stream, 0), int(marked),
                    len(turns) - 1 if latest_at is not None else 0)
        for i in range(first, len(turns)):
            msg = turns[i]
            if any(msg.get(k) for k in _NOT_OWN):
                continue
            # A UI completion time must never turn an old timestamped message
            # into a new one after the user has cleared their history.
            stamp = (_date(msg["created_at"], e._zone) if "created_at" in msg
                     else latest_at if latest_at is not None else created)
            if not timestamp(stamp) or stamp < created:
                continue
            if not self._ok("chat", stamp):
                continue
            changed += int(self._text("chat", "ask", msg["content"], f"{dialog}/{i}", stamp))
            e._restorable = False
            e._dialog_offsets[stream] = i + 1
            e._dialog_offsets.move_to_end(stream)
            if len(e._dialog_offsets) > 256:
                e._dialog_offsets.popitem(last=False)
        return changed

    def weather(self, city, *, at, from_device=False):
        if from_device is not True or not self._ok("weather", at):
            return False
        name = city_name(city)
        if not name:
            return False
        e = self._engine
        changed = e._profile.city.observe(name, at, local_parts(at, e._zone)[0])
        e._revision += int(changed)
        return changed

    def usual_city(self, state, *, owner):
        """Seed just the stable city from JIMI's existing local weather projection.

        Never start a location query, use a manually selected city, or revive
        a projection that predates a reset. No location goes in a checkpoint.
        """
        e = self._engine
        if (not self.valid or not e._access.weather or not _valid_ref(owner)
                or fingerprint(str(owner)) != e._owner or not isinstance(state, (list, tuple))
                or len(state) != 4 or type(state[3]) is not int):
            return False
        home = city_name(state[0])
        if (not home or not self._ok("weather", state[3] * DAY)
                or e._profile.city.usual or e._profile.city.at):
            return False
        e._profile.city.usual = home
        e._revision += 1
        return True

    def shared(self, rows, *, owner, generation, version, history_floor):
        """Replace verified server labels. Never upload, recompute or add them twice."""
        # 这条路径接收同步后的结论，跨设备记账发生在 jimi_personalization_sync。
        # 同一账号同一代内只接收更高版本，不能将共享标签再模拟成一次新行为上传。
        e = self._engine
        a = e._access
        if (not self.valid or not (a.shared and a.public and a.chat and a.search and a.tools)
                or not _valid_ref(owner) or fingerprint(str(owner)) != e._owner
                or type(generation) is not int or generation != e._generation
                or type(history_floor) is not int or history_floor != e._floor
                or type(version) is not int or version <= e._shared_version
                or not isinstance(rows, (list, tuple)) or len(rows) > 512):
            return False
        snapshot = {}
        used = set()
        for row in rows:
            if type(row) in (list, tuple) and len(row) == 4:
                row = dict(zip(("label", "score", "updated_at", "state"), row))
            if not isinstance(row, dict):
                return False
            key, score, at = row.get("label"), row.get("score"), row.get("updated_at")
            state = row.get("state")
            if (not isinstance(key, str) or key not in PUBLIC or key in used
                    or state not in ("active", "learning", "zero")
                    or not timestamp(at) or at > e._now()):
                return False
            used.add(key)
            if state == "zero":
                if type(score) not in (int, float) or score != 0:
                    return False
                continue
            if not number(score, 100):
                return False
            if at > max(e._boundary("shared"), e._floor):
                snapshot[key] = score, at, state == "active"
        e._profile.shared = snapshot
        e._shared_version = version
        e._revision += 1
        return True
