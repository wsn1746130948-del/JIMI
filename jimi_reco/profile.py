"""Local interest evidence, independent from JIMI's server-side portrait."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .android import AppSnapshot, local_parts
from .learning import Context
from .policy import DAY, HOUR, WEIGHTS, decay
from .topics import BASE_LABELS, GOALS, LABELS, PUBLIC, WORKS, parent
from .routines import Routines
from .android import APP_PURPOSE

SOURCES = ("chat", "public", "search", "tools")
MAX_TITLE_COUNT = 40
MAX_MARKS = 256


@dataclass(slots=True)
class Evidence:
    """Exponential accumulators normalized to their last observation.

    The date set is bounded. Multiple devices replaying a day cannot multiply
    'days interested'. Reads never rewrite the reference time or scores.
    """
    at: int = 0
    fast: float = 0.
    slow: float = 0.
    actions: int = 0
    days: tuple[int, ...] = ()

    def add(self, action, at, day, scale, policy):
        # fast 回答“现在可能感兴趣吗”，slow 支持跨天积累。延迟到达的旧行为
        # 和已有分数都先折算到较新的时刻再相加，不能把旧行为当成刚刚发生。
        fast, slow = WEIGHTS[action]
        ref = max(self.at, at)
        self.fast = min(9., decay(self.fast, ref - self.at, policy.fast_half)
                        + decay(fast * scale, ref - at, policy.fast_half))
        old = decay(self.slow, ref - self.at, policy.slow_half)
        if old < policy.expiry:
            old, self.actions, self.days = 0., 0, ()
        incoming = decay(slow * scale, ref - at, policy.slow_half)
        self.slow = min(45., old + incoming)
        if incoming >= policy.expiry:
            self.days = tuple(sorted({*self.days, day})[-12:])
            self.actions = min(1000, self.actions + 1)
        self.at = ref


@dataclass(frozen=True, slots=True)
class Interest:
    topic: str
    name: str
    category: str
    stage: str
    strength: float
    score: float
    sources: tuple[str, ...]
    components: tuple[tuple[str, float], ...]
    public_score: float = 0.


@dataclass(slots=True)
class View:
    interests: dict[str, Interest]
    tasks: dict[tuple[str, str], float]
    muted: set[str]
    context: Context
    app_tools: dict[str, tuple[str, ...]]
    nearby: str = ""
    goals: dict = field(default_factory=dict)
    forecasts: dict = field(default_factory=dict)

    def ordered(self):
        return sorted(self.interests.values(), key=lambda i: (-i.score, i.topic))


@dataclass(slots=True)
class City:
    usual: str = ""
    pending: str = ""
    days: int = 0
    last_day: int = 0
    visit: str = ""
    at: int = 0

    def observe(self, name, at, day):
        # visit 可以立刻影响附近内容。切换常用城市要在不同日期重复观察，
        # 因此旅行时反复刷新天气不会把同一天误当成多次跨天证据。
        if at < self.at:
            return False
        self.visit, self.at = name, at
        if name == self.usual:
            self.pending, self.days = "", 0
        elif self.pending != name or day - self.last_day > 14:
            self.pending, self.days = name, 1
        elif day > self.last_day:
            self.days += 1
        if self.days >= 3:
            self.usual, self.pending, self.days = name, "", 0
        self.last_day = day
        return True

    def local(self, now):
        return self.visit if 0 <= now - self.at <= 6 * HOUR else self.usual


def _scale(key, keys):
    # A series, its genre and the category usually describe one interaction.
    if key in BASE_LABELS and any(k != key and parent(k) == key for k in keys):
        return .52
    if key not in WORKS and any(k in WORKS and parent(k) == parent(key) for k in keys):
        return .73
    return 1.


class Profile:
    def __init__(self, policy, zone):
        self.policy, self.zone = policy, zone
        self.evidence: dict[tuple[str, str], Evidence] = {}
        self.marks: dict[tuple[str, str], tuple[int, tuple, bool]] = {}
        self.titles: dict[str, str] = {}
        self.shared = {}
        self.apps = AppSnapshot()
        self.routines = Routines(policy)
        self.city = City()
        self.tasks = {}
        self.mutes = {}
        self.context_tasks = {}
        self.context_mutes = {}
        self.hints = {}
        self.latest = {}

    def change_access(self, old, new):
        self.routines = Routines(self.policy)
        self.context_tasks.clear()
        self.context_mutes.clear()
        self.hints.clear()
        for name in SOURCES:
            if not getattr(new, name):
                self.evidence = {k: v for k, v in self.evidence.items() if k[0] != name}
                self.latest.pop(name, None)
                self.tasks = {k: v for k, v in self.tasks.items() if k[0] != name}
                self.mutes = {k: v for k, v in self.mutes.items() if k[0] != name}
        if not new.public:
            self.marks = {k: (v[0], v[1], False) for k, v in self.marks.items()
                          if k[0] == "favorite" and new.basic and old.basic}
            self.titles = {k: name for k, name in self.titles.items()
                           if any(k in keys for _, keys, _ in self.marks.values())}
        elif not new.basic:
            self.marks = {k: v for k, v in self.marks.items() if v[2]}
        if not new.shared:
            self.shared.clear()
        if not new.weather:
            self.city = City()
        if not new.installed:
            self.apps = AppSnapshot()
        elif not new.usage or old.usage_since != new.usage_since:
            self.apps = AppSnapshot(installed=self.apps.installed, installed_at=self.apps.installed_at)

    def _title(self, clue):
        if not clue.title:
            return
        for key in clue.topics:
            if key.startswith("subject:"):
                self.titles.pop(key, None)
                self.titles[key] = clue.title
        if len(self.titles) > MAX_TITLE_COUNT:
            expired = next(iter(self.titles))
            del self.titles[expired]
            self.evidence.pop(("public", expired), None)

    def mark(self, action, reference, clue, at, enhanced, *, add=True):
        key = action, reference
        if not add:
            return self.marks.pop(key, None) is not None
        if not clue.topics or key in self.marks:
            return False
        self._title(clue)
        self.marks[key] = at, clue.topics, enhanced
        if len(self.marks) > MAX_MARKS:
            del self.marks[next(iter(self.marks))]
        return True

    def record(self, origin, clue, action, at):
        if clue.weak:
            self.hints[origin, clue.weak] = max(at, self.hints.get((origin, clue.weak), 0))
            return True
        if not (clue.topics or clue.intents or clue.mute or clue.contextual or clue.contextual_mute):
            return False
        self._title(clue)
        day, slot = local_parts(at, self.zone)
        self.routines.observe(clue, day, self.recent_app(at), slot, action)
        for key in clue.topics:
            self.evidence.setdefault((origin, key), Evidence()).add(
                action, at, day, _scale(key, clue.topics), self.policy)
        for family, intent in clue.intents:
            which = origin, family, intent
            self.tasks[which] = max(self.tasks.get(which, 0), at)
        for key in clue.mute:
            which = origin, key
            self.mutes[which] = max(self.mutes.get(which, 0), at)
        for pair in clue.contextual:
            self.context_tasks[pair] = max(self.context_tasks.get(pair, 0), at)
        for key in clue.contextual_mute:
            self.context_mutes[key] = max(self.context_mutes.get(key, 0), at)
        if clue.topics and self.latest.get(origin, (0,))[0] <= at:
            self.latest[origin] = at, clue.topics[0]
        return True

    def recent_app(self, at):
        # A message can precede the native query that reported the app, but it
        # must follow that app's *end* time. Never condition on a future use.
        if abs(self.apps.installed_at - at) >= self.policy.snapshot_ttl:
            return ""
        hits = [(ended, APP_PURPOSE.get(k, k)) for k, ended in self.apps.recent.items()
                if 0 <= at - ended < self.policy.recent_app_ttl]
        return max(hits, key=lambda row: (row[0], row[1] in WORKS, row[1] not in BASE_LABELS, row[1]),
                   default=(0, ""))[1]

    def view(self, now, *, public_only=False) -> View:
        # 读取时按 now 求当前有效分。别把这里算出的衰减值反复写回原始证据，
        # 否则重新进入页面会额外扣分。若新增来源，还要核对 public_only 的过滤
        # 以及下面 public_actions / public_days 的统计，避免本机私有线索越界。
        policy = self.policy
        today, slot = local_parts(now, self.zone)
        muted = {key for (_, key), stamp in self.mutes.items()
                 if not public_only and 0 <= now - stamp < 4 * HOUR}
        aims = {}
        if not public_only:
            muted.update(k for k, t in self.context_mutes.items() if 0 <= now-t < policy.recent_app_ttl)
            for pair, stamp in self.context_tasks.items():
                if (0 <= now-stamp < policy.recent_app_ttl and pair[0] not in muted
                        and parent(self.recent_app(now)) == pair[0]):
                    aims[pair] = decay(.6, now - stamp, policy.fast_half)
        for (_, family, task), stamp in self.tasks.items():
            if 0 <= now - stamp < 6 * HOUR and family not in muted:
                k = family, task
                aims[k] = max(aims.get(k, 0), decay(1., now - stamp, policy.fast_half * 2))
        apps = {} if public_only else self.apps.evidence(now, slot, policy)
        rows = defaultdict(list)
        for (source, key), evidence in self.evidence.items():
            if public_only and source not in ("public", "search"):
                continue
            rows[key].append((source, evidence))
        marked = {}
        basic = set()
        for (action, _), (at, keys, enhanced) in self.marks.items():
            if not enhanced:
                basic.update(keys)
            else:
                day = local_parts(at, self.zone)[0]
                for key in keys:
                    marked.setdefault(key, Evidence()).add(action, at, day, _scale(key, keys), policy)
        for key, evidence in marked.items():
            rows[key].append(("public", evidence))
        interests = {}
        shared = {} if public_only else self.shared
        hints = defaultdict(dict)
        if not public_only:
            for (source, key), at in self.hints.items():
                if 0 <= now - at < policy.hint_ttl:
                    hints[key][source] = decay(policy.hint_bonus, now - at, policy.fast_half)
        for key in rows.keys() | apps.keys() | basic | shared.keys() | hints.keys():
            name = LABELS.get(key) or self.titles.get(key)
            if not name or key in muted or parent(key) in muted:
                continue
            fast = slow = publishable = 0.
            actions = 0
            days, public_days, sources = set(), set(), set()
            public_actions = 0
            for source, row in rows.get(key, ()):
                age = now - row.at
                f = decay(row.fast, age, policy.fast_half)
                s = decay(row.slow, age, policy.slow_half)
                if age <= 8 * HOUR and f >= policy.expiry:
                    fast += f
                    sources.add(source)
                if s >= policy.expiry:
                    slow += s
                    actions += row.actions
                    days.update(row.days)
                    sources.add(source)
                    if source in ("public", "search"):
                        publishable += s
                        public_actions += row.actions
                        public_days.update(row.days)
            remote, updated, promoted = shared.get(key, (0., 0, False))
            remote = decay(remote, now - updated, policy.slow_half)
            if remote >= policy.expiry:
                sources.add("shared")
            else:
                remote = 0.
            # Existing synced data may include these local observations. Don't
            # replay it as a new behavior or feed it into the online labels.
            strength = max(slow, remote)
            stable = ((len(days) >= policy.stable_days and actions >= policy.stable_actions
                       and slow >= policy.stable_strength) or (promoted and remote >= policy.expiry))
            if not (len(public_days) >= policy.stable_days and public_actions >= policy.stable_actions
                    and publishable >= policy.stable_strength):
                publishable = 0.
            installed, usage, period, recent = apps.get(key, (0.,) * 4)
            if installed:
                sources.add("installed")
            if usage or period or recent:
                sources.add("usage")
            if key in basic:
                sources.add("basic")
            implied = hints.get(key, {})
            sources.update(implied)
            pieces = {
                "近期行为": min(fast, 7.),
                "本机语义线索": max(implied.values(), default=0.),
                "长期积累" if stable else "持续关注": min(4.2, strength ** .5 * (.95 if stable else .42)),
                "已收藏": 1.85 if key in basic else 0.,
                "已安装": installed ** .5 * policy.installation,
                "使用频度": usage * policy.habitual,
                "当前时段": period * policy.slot_boost,
                "刚用过": recent * policy.recent,
            }
            components = tuple((k, v) for k, v in pieces.items() if v > 0)
            score = sum(v for _, v in components)
            if score <= 0:
                continue
            if stable:
                stage = "稳定兴趣"
            elif usage or period:
                stage = "使用习惯"
            elif strength:
                stage = "积累中"
            elif fast or recent or key in basic or implied:
                stage = "短期线索"
            else:
                stage = "仅安装"
            interests[key] = Interest(key, name, parent(key), stage, strength, score,
                                      tuple(sorted(sources)), components,
                                      publishable if key in PUBLIC else 0.)
        if public_only:
            return View(interests, {}, set(), Context(slot), {})
        newest = max(((t, k) for t, k in self.latest.values()
                      if k in interests and 0 <= now - t <= HOUR), default=(0, ""))[1]
        recent = self.recent_app(now)
        tools = defaultdict(list)
        for app, purpose in APP_PURPOSE.items():
            if app == purpose or purpose not in interests or purpose not in apps or app not in self.apps.installed:
                continue
            regular = self.apps.usage.get(app, 0) if now - self.apps.usage_at < policy.snapshot_ttl else 0
            live = self.apps.recent.get(app, 0)
            if regular or 0 < live <= now < live + policy.recent_app_ttl:
                tools[purpose].append(app)
        context = Context(slot, recent if recent in interests else "", newest)
        goals = {k: score for k in GOALS if k[0] not in muted
                 and (score := self.routines.goal(*k, today))}
        forecasts = self.routines.boosts(today, slot, context.last_app, interests)
        return View(interests, aims, muted, context, {k: tuple(v) for k, v in tools.items()},
                    self.city.local(now), goals, forecasts)
