"""Read JIMI's authorized, local Android summaries. Never query a device here."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
from itertools import islice

from .app_catalog import ACTIVITIES, PACKAGES
from .policy import Access, DAY, HOUR, MINUTE, Policy, SLOTS, number, timestamp

APP_TOPICS = frozenset(ACTIVITIES).union(*(set(row) for row in PACKAGES.values()))
# A player identifies a medium, not a series/song. Collapse a brand and its
# companion activity before ranking, otherwise one launch may appear three times.
APP_PURPOSE = {k: labels[0] for labels in PACKAGES.values() for k in labels if k.startswith("app_")}
# Genres are useful to match related content, but a concrete game wins a tie.
GAME_GENRES = {row[1]: row[2:] for row in PACKAGES.values() if row[0] == "games"}


def topics_for_app(row: dict) -> tuple[str, ...]:
    """A generic label may select an allowed activity; it never becomes a feature."""
    if not isinstance(row, dict) or row.get("visible", True) is not True:
        return ()
    package = row.get("package")
    if not isinstance(package, str) or not 1 <= len(package) <= 200:
        return ()
    if package in PACKAGES:
        return PACKAGES[package]
    category = row.get("category")
    if category in ("social", "news", "maps", "health", "finance", "medical", "dating", "religion"):
        return ()
    if category == "game":
        return ("games",)
    name = row.get("label")
    if not row.get("system") and isinstance(name, str) and len(name) <= 128 and name != package:
        lower = name.casefold()
        for topic, terms in ACTIVITIES.items():
            if any(term in lower for term in terms):
                return (topic,)
    return {"audio": ("music",), "video": ("video",)}.get(category, ()) if isinstance(category, str) else ()


def local_parts(at: int, zone: tzinfo | None):
    dt = datetime.fromtimestamp(at / 1000, tz=zone)
    return dt.date().toordinal(), SLOTS[dt.hour // 6]


# 这里可用合成前台区间回放规则。正式手机端已有原生汇总，先查 AppUsagePreferences.java
# 和 jimi_personalization._read_app_usage，再看下方 AppSnapshot 如何接收结果。
def summarize_android(access: Access, apps, sessions, *, now: int, since: int, zone: tzinfo | None = None):
    """Optional on-device preprocessing for hosts with completed foreground intervals.

    Input iterators are never touched before the relevant grants. Matches the
    score and time-slot conventions of JIMI's native bridge. Its actual daily
    UsageStats and event streams can differ from this synthetic, single stream.
    """
    if not access.installed or not timestamp(now):
        return {}, {}
    visible = {}
    for row in islice(apps, 4096):
        labels = topics_for_app(row)
        if labels:
            visible[row["package"]] = labels
    counts = Counter(label for row in visible.values() for label in row)
    installed = {k: min(1., n / 3.) for k, n in counts.items()}
    if not access.usage or not timestamp(since) or now <= since:
        return installed, {}
    floor = max(since, access.usage_since, now - 7 * DAY)
    days = defaultdict(Counter)
    recent = {}
    valid = []
    for row in islice(sessions, 16000):
        if not isinstance(row, dict) or not isinstance(row.get("package"), str):
            continue
        labels = visible.get(row["package"])
        start, end = row.get("start_ms"), row.get("end_ms")
        if (not labels or not timestamp(start) or not timestamp(end)
                or row.get("foreground") is not True or row.get("screen_unlocked") is not True
                or start < floor or end > now or not MINUTE <= end - start <= 6 * HOUR):
            continue
        valid.append((start, end, labels))
    # Union overlapping windows per topic; duplicate session records must not
    # turn a 3-minute visit into a qualifying day.
    through = {}
    for start, end, labels in sorted(valid):
        minute = end // MINUTE * MINUTE
        for label in labels:
            if minute >= max(floor, now - 30 * MINUTE):
                recent[label] = max(minute, recent.get(label, 0))
            cursor = max(start, through.get(label, 0))
            through[label] = max(cursor, end)
            while cursor < end:
                dt = datetime.fromtimestamp(cursor / 1000, tz=zone)
                boundary = dt.replace(hour=(dt.hour // 6) * 6, minute=0, second=0, microsecond=0)
                edge = min(end, int((boundary + timedelta(hours=6)).timestamp() * 1000))
                if edge <= cursor:
                    break
                day = dt.date().toordinal()
                for name in (label, "slot:" + SLOTS[dt.hour // 6] + ":" + label):
                    days[name][day] += edge - cursor
                cursor = edge

    usage = {}
    for label, amounts in days.items():
        active = sum(v >= 5 * MINUTE for v in amounts.values())
        if active >= 2:
            sustained = sum(v >= 30 * MINUTE for v in amounts.values())
            usage[label] = min(1., active / 5 + sustained / 20)
    if recent:
        usage["recent"] = recent
    return installed, usage


def scores(data, *, usage=False):
    if not isinstance(data, dict):
        return {}
    out = {}
    for key, value in islice(data.items(), 1024):
        if not number(value) or not isinstance(key, str) or len(key) > 80:
            continue
        tail = key
        if key.startswith("slot:"):
            _, slot, tail = key.split(":", 2) if key.count(":") == 2 else ("", "", "")
            if not usage or slot not in SLOTS:
                continue
        if tail in APP_TOPICS:
            out[key] = float(value)
    return out


@dataclass(slots=True)
class AppSnapshot:
    installed: dict[str, float] = field(default_factory=dict)
    usage: dict[str, float] = field(default_factory=dict)
    recent: dict[str, int] = field(default_factory=dict)
    installed_at: int = 0
    usage_at: int = 0
    recent_at: int = 0

    def replace(self, access, policy, *, installed, usage, at, since, floor, recent_only):
        """A refresh is a replacement, never an additional positive example."""
        # at 是观测时间，since 是查询起点，floor 是重置边界。新的回调也可能覆盖
        # 已撤权的历史区间，故既要比较完成顺序也要比较读取范围，不能只检查 at。
        if (not access.installed or at < max(self.installed_at, self.recent_at) or at <= floor
                or (installed is not None and not isinstance(installed, dict))):
            return False
        # A slow callback must not replace the inventory before discovering
        # that the usage result belongs to an old permission window.
        use = access.usage and usage is not None
        if use and (not isinstance(usage, dict) or (installed is None and not self.installed_at)
                    or usage.get("available") is False or not timestamp(since)
                    or since < max(access.usage_since, floor) or since >= at
                    or not isinstance(usage.get("recent", {}), dict)):
            return False
        if installed is not None:
            self.installed = scores(installed)
            self.installed_at = at
            # Uninstallation invalidates historic and recent uses immediately.
            self.usage = {k: v for k, v in self.usage.items() if k.split(":")[-1] in self.installed}
            self.recent = {k: v for k, v in self.recent.items() if k in self.installed}
        if not use:
            return installed is not None
        if not recent_only:
            self.usage = {k: v for k, v in scores(usage, usage=True).items()
                          if k.split(":")[-1] in self.installed}
            self.usage_at = at
        latest = usage.get("recent", {})
        self.recent = {
            k: t for k, t in islice(latest.items(), 512)
            if k in self.installed and timestamp(t) and max(since, at - policy.recent_app_ttl) < t <= at
        }
        self.recent_at = at
        return True

    def evidence(self, now: int, slot: str, policy: Policy):
        """Merge co-reported app/activity labels using max, not sum."""
        if not 0 <= now - self.installed_at < policy.snapshot_ttl:
            return {}
        usage = self.usage if 0 <= now - self.usage_at < policy.snapshot_ttl else {}
        result = {}
        for key, installed in self.installed.items():
            label = APP_PURPOSE.get(key, key)
            ended = self.recent.get(key, 0)
            age = now - ended
            vector = (
                installed, usage.get(key, 0), usage.get(f"slot:{slot}:{key}", 0),
                1.0 - age / policy.recent_app_ttl if ended and 0 <= age < policy.recent_app_ttl else 0.0,
            )
            previous = result.get(label)
            result[label] = tuple(map(max, previous, vector)) if previous else vector
        return result
