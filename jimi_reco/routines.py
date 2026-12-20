"""Bounded on-device evidence of repeated goals and next actions.

Keep one rolling bitmap per approved combination. One noisy afternoon is one
day, regardless of taps, app refreshes or messages. No user text is an ID.
"""
from __future__ import annotations

from collections import OrderedDict

from .learning import fingerprint
from .policy import DAY, decay
from .topics import LABELS

WINDOW = 21
MAX_PATTERNS = 240
_MASK = (1 << WINDOW) - 1


class Routines:
    def __init__(self, policy):
        self.policy = policy
        self.entries: OrderedDict[str, tuple[int, int]] = OrderedDict()
        self.transient = set()

    def _add(self, group, day, ephemeral=False):
        key = fingerprint(group)
        recent, mask = self.entries.get(key, (day, 0))
        if day <= recent - WINDOW:
            return
        if day > recent:
            mask = 0 if day - recent >= WINDOW else (mask << (day - recent)) & _MASK
            recent = day
        self.entries[key] = recent, mask | 1 << (recent - day)
        self.entries.move_to_end(key)
        if ephemeral:
            self.transient.add(key)
        if len(self.entries) > MAX_PATTERNS:
            expired, _ = self.entries.popitem(last=False)
            self.transient.discard(expired)

    def observe(self, clue, day, previous, slot, action):
        # 目标偏好与时段习惯分别计数。“我常问战术”并不能推出“我刚打完一局”。
        # 这里在记录意图后提前结束消息路径，避免把聊天内容当成刚发生的应用切换。
        if action not in ("ask", "search", "message", "feature", "publish", "share", "watch"):
            return
        for category, task in clue.intents:
            if category in clue.topics:
                self._add(f"goal/{category}/{task}", day)
        if action == "message":
            return
        # Separate having a habit from what someone does next in JIMI. A
        # foreground app alone can never generate a transition.
        topic = next((t for t in clue.topics if t in LABELS), "")
        if topic:
            self._add(f"time/{slot}/{topic}", day)
            if previous and topic != previous:
                self._add(f"next/{previous}/{topic}", day, ephemeral=True)

    def _weight(self, group, today):
        last, mask = self.entries.get(fingerprint(group), (0, 0))
        age = today - last
        if not 0 <= age < WINDOW:
            return 0.
        n = ((mask << age) & _MASK).bit_count()
        if n < 2:
            return 0.
        return min(1., .47 + n * .13) * decay(1., age * DAY, self.policy.routine_half)

    def boosts(self, day, slot, previous, interests):
        values = {}
        for topic in interests:
            period = self._weight(f"time/{slot}/{topic}", day)
            follow = self._weight(f"next/{previous}/{topic}", day) if previous else 0.
            if period or follow:
                values[topic] = (period, follow)
        return values

    def goal(self, category, task, day):
        return self._weight(f"goal/{category}/{task}", day)
