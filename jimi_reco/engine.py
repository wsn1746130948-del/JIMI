"""An account-bound on-device recommendation engine with no UI or IO.

Use one serialized worker per signed-in account. Stale asynchronous completions
must use the Port captured *before* the read, not ask the engine for a new one.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable
import asyncio
from dataclasses import dataclass, field
from datetime import tzinfo
import time

from jimi_interest_catalog import public_interest_summary

from .learning import Context, fingerprint
from .offers import Prompt
from .policy import Access, Policy, SURFACES, timestamp
from .profile import Interest, Profile, SOURCES
from .ranking import Ranker, Slate, bundled_semantic
from .topics import BASE_LABELS, PUBLIC

_INPUTS = (*SOURCES, "weather", "shared", "usage", "installed", "basic")
InterestScores = tuple[tuple[str, str, float], ...]  # category, public topic, score


def _clock():
    return time.time_ns() // 1_000_000


@dataclass(slots=True)
class _Presentation:
    slate: Slate
    at: int
    context: Context
    seen: set[str] = field(default_factory=set)
    reacted: set[str] = field(default_factory=set)


# 分工：bridge 判断行为能否进入，profile 归并证据，ranking 选出展示序列，
# learning 只消费展示后的明确反馈。这里协调四层的生命周期和有效期。
# scope 标识本地空间，uid 绑定资料所有者，actor 用来核对普通消息的发送人。
# 接到别的客户端时要分别传入，不能只看页面当前显示的昵称。
class Engine:
    """One instance = one signed-in account in one local cache scope."""
    def __init__(self, scope: str, uid: str, *, actor: str = "", access: Access | None = None,
                 clock=_clock, zone: tzinfo | None = None, policy: Policy | None = None,
                 generation=0, floor_ms=0, boundaries=None, semantic_scorer=bundled_semantic, seed=None,
                 retain_presentations=False):
        if not all(isinstance(x, str) and 0 < len(x) <= 256 for x in (scope, uid)):
            raise ValueError("Account scope and UID required")
        if type(generation) is not int or generation < 0 or type(floor_ms) is not int or floor_ms < 0:
            raise ValueError("Invalid reset marker")
        self._scope = fingerprint(f"{len(scope)}:{scope}{uid}")
        self._owner = fingerprint(uid)
        self._actor = fingerprint(actor) if actor else None
        self._clock = clock
        self._zone = zone
        self._policy = policy or Policy()
        self._scorer = semantic_scorer
        self._seed = seed
        self._retain_presentations = retain_presentations is True
        self._access = access if isinstance(access, Access) else Access()
        self._generation = generation
        self._floor = floor_ms
        self._closed = False
        self._warming = False
        self._initialize()
        if boundaries is not None:
            if type(boundaries) is not dict or any(k not in _INPUTS or not timestamp(t)
                                                   for k, t in boundaries.items()):
                raise ValueError("Invalid consent boundaries")
            self._floors = boundaries.copy()

    def _initialize(self):
        self._lease = object()
        self._native_read = None
        self._profile = Profile(self._policy, self._zone)
        self._ranker = Ranker(self._policy, self._scorer, self._seed)
        self._pending: dict[str, OrderedDict[int, _Presentation]] = {}
        self._seen = OrderedDict()
        self._cursors = OrderedDict()
        self._dialog_offsets = OrderedDict()
        self._restorable = True
        self._floors = {}
        self._revision = 0
        self._shared_version = -1

    def _now(self):
        if self._closed:
            raise RuntimeError("Signed-out recommendation engine")
        now = self._clock()
        if not timestamp(now):
            raise ValueError("Expected an epoch-millisecond clock")
        return now

    @property
    def reset_marker(self):
        """Store with account state; never accept a lower generation at restore."""
        return self._generation, self._floor

    @property
    def boundaries(self):
        """Keep these per-source watermarks even when deleting a checkpoint."""
        return self._floors.copy()

    def port(self):
        from .bridge import JimiPort
        self._now()
        return JimiPort(self, self._lease)

    def restore_device_status(self, access: Access):
        """Rebind a freshly deserialized checkpoint before any live inputs."""
        from dataclasses import replace
        if (self._closed or self._restorable or self._revision or self._pending
                or self._access != replace(access, installed=self._access.installed,
                                           usage=self._access.usage, usage_since=self._access.usage_since,
                                           weather=self._access.weather)):
            raise ValueError("Expected an unused checkpoint with matching account choices")
        self._lease = object()
        self._access = access

    def set_access(self, access: Access, *, device_recheck=False):
        now = self._now()
        if not isinstance(access, Access):
            raise TypeError("Expected effective grants")
        old = self._access
        if old == access:
            return
        if device_recheck and access.adds_device_sources(old):
            # Still-authorized work and feedback stay valid on a pure grant.
            self._lease = object()
            self._access = access
            self._restorable = False
            self._revision += 1
            return
        # Drop derived state as well as the source. An interaction weight can
        # reflect multiple permissions and is not safely separable after fitting.
        self._lease = object()
        self._pending.clear()
        self._ranker = Ranker(self._policy, self._scorer, self._seed)
        self._profile.change_access(old, access)
        for k in _INPUTS:
            # The mobile host enforces the real grant watermark at query time.
            # A queued permission callback can run after its native snapshot.
            if device_recheck and k in ("installed", "usage", "weather"):
                continue
            if not getattr(old, k) and getattr(access, k) and k in self._floors:
                # Don't backfill the interval in which consent was absent.
                self._floors[k] = max(now, self._floors[k])
            if getattr(old, k) and not getattr(access, k):
                self._floors[k] = max(now, self._floors.get(k, 0))
                if k == "chat":
                    self._cursors.clear()
                    self._dialog_offsets.clear()
                for event_key, source in tuple(self._seen.items()):
                    if source == k:
                        del self._seen[event_key]
        if not access.chat or not access.search or not access.public or not access.tools:
            # Synced aggregates have no per-source provenance. They cannot be
            # disentangled reliably when one contributing source is revoked.
            self._profile.shared.clear()
            self._floors["shared"] = max(now, self._floors.get("shared", 0))
        self._access = access
        self._restorable = False
        self._revision += 1

    def reset(self, *, generation=None, through_ms=None):
        now = self._now()
        new = self._generation + 1 if generation is None else generation
        through = now if through_ms is None else through_ms
        if (type(new) is not int or new <= self._generation or not timestamp(through)
                or through < self._floor or through > now):
            raise ValueError("Invalid or stale reset")
        # A reset made on a second device can arrive late. It must never move
        # a newer local permission boundary back, even with a larger generation.
        newer = {k: stamp for k, stamp in self._floors.items() if stamp > through}
        self._generation, self._floor = new, through
        self._initialize()
        self._floors = newer

    def close(self):
        if not self._closed:
            self._initialize()
            self._access = Access()
            self._owner = self._actor = self._scope = None
            self._closed = True

    def _boundary(self, origin):
        # 清空画像是全局下限，撤回某项授权是该来源自己的下限。取较晚的一个，
        # 这样重放历史不会跨过任意一条边界。时间统一按毫秒，恰在边界的记录也排除。
        return max(self._floor, self._floors.get(origin, 0))

    def _admit(self, lease, origin, at):
        if self._closed or lease is not self._lease or not getattr(self._access, origin):
            return False
        now = self._now()
        return timestamp(at) and max(self._boundary(origin), now - self._policy.action_window) < at <= now

    def _remember(self, origin, key):
        self._seen[key] = origin
        if len(self._seen) > self._policy.max_seen:
            self._seen.popitem(last=False)
        self._revision += 1

    def _record(self, lease, origin, at, event, action, clue):
        # 去重键取自来源和稳定事件标识。同一次提交被历史扫描再次读到时要用同一个 ID；
        # 两次实际提交的文本即使相同也应有不同 ID。这里的有界缓存只负责本机重复投递。
        if not self._admit(lease, origin, at) or not isinstance(event, str) or not 0 < len(event) <= 320:
            return False
        key = fingerprint(f"{origin}/{event}")
        if key in self._seen or not self._profile.record(origin, clue, action, at):
            return False
        self._remember(origin, key)
        return True

    def profile(self):
        """Local diagnostic view. Do not send this structure to a server."""
        return tuple(self._profile.view(self._now()).ordered())

    def describe(self):
        """Summarize supported observations without inventing a person's identity."""
        from .portrait import describe
        return describe(self._profile.view(self._now()))

    def recommendation_interests(self) -> InterestScores:
        """Drop-in return shape for JIMI's existing local feed scorer."""
        return self._feed_scores(self.profile())

    @staticmethod
    def _feed_scores(ordered: Iterable[Interest]) -> InterestScores:
        return tuple((i.category, i.name, min(100., round(i.score * 6, 2))) for i in ordered)

    def prompt_batch(self, areas: list[str] | tuple[str, ...], *,
                     offers: list[Prompt] | tuple[Prompt, ...] = (),
                     anime: bool = True) -> tuple[dict[str, Slate], InterestScores]:
        """Rank the phone's two prompt surfaces from one consistent, short-lived view."""
        # 两处提示共用同一时刻的兴趣和时段，避免在一轮刷新里重复衰减、查表、排序。
        # 先取首页分数再过滤提示词，禁止把这个可变 view 缓存到下一轮或其他账号。
        if (not isinstance(areas, (list, tuple)) or len(areas) > 2
                or any(area not in ("assistant", "search") for area in areas)
                or not isinstance(offers, (list, tuple)) or len(offers) > 192):
            raise ValueError("Invalid prompt batch")
        now = self._now()
        lease, revision = self._lease, self._revision
        view = self._profile.view(now)
        # Category exclusions are specific to prompts, not the host's feed
        # scorer. This view is never shared with a future request or account.
        interests = self._feed_scores(view.ordered())
        if not anime:
            view.muted.add("anime")
            view.interests = {k: v for k, v in view.interests.items() if v.category not in view.muted}
        slates = {}
        for area in areas:
            slates[area] = self._present(view, now, area, 3 if area == "assistant" else 6,
                                         (), offers if anime else (), False)
            if self._closed or lease is not self._lease or revision != self._revision:
                return {}, ()
        return slates, interests

    def _public(self):
        # Do not let a recent game, city visit or chat even change the order
        # of the optional allowlisted summary that may leave this engine.
        interests = self._profile.view(self._now(), public_only=True).interests.values()
        ordered = sorted(interests, key=lambda i: (-i.public_score, i.topic))
        return public_interest_summary(i.topic for i in ordered if i.topic in PUBLIC and i.public_score > 0)

    def ai_context(self):
        """Optional, public, stable preferences only. Does not call any provider."""
        self._now()
        if not self._access.ai_context:
            return ""
        labels = [r["label"] for r in self._public()["interests"][:3]]
        return "可选的回答偏好：" + "、".join(labels) + "。仅在与当前问题有关时参考。" if labels else ""

    def function_summary(self, *, granted_for_this_launch=False):
        """The host must independently verify the mini-function grant on every call."""
        self._now()
        return self._public() if granted_for_this_launch is True else {"interests": []}

    def recommend(self, surface: str, *, count=None, rows=(), offers=(), defer_semantics=False,
                  excluded_categories=()) -> Slate:
        """When deferred, rank now with cached semantics and call warm() later.

        Exclusions apply to question/query retrieval. A feed must already
        consist of host-approved rows so the index permutation stays lossless.
        """
        now = self._now()
        if surface not in SURFACES:
            raise ValueError("Unknown recommendation surface")
        if (not isinstance(excluded_categories, (set, frozenset, list, tuple))
                or any(type(k) is not str or k not in BASE_LABELS for k in excluded_categories)
                or (surface == "feed" and excluded_categories)):
            raise ValueError("Exclude known prompt categories, pre-filter feed rows in the host")
        if surface == "feed" and (not isinstance(rows, (list, tuple)) or len(rows) > 128):
            raise ValueError("Pass at most 128 as-yet unseen feed rows")
        if (not isinstance(offers, (list, tuple)) or len(offers) > 192
                or (offers and surface == "feed")):
            raise ValueError("Pass at most 192 public prompts to search or assistant")
        if count is None:
            count = len(rows) if surface == "feed" else 3 if surface == "assistant" else 6
        if type(count) is not int or not 0 <= count <= (128 if surface == "feed" else 16):
            raise ValueError("Invalid recommendation count")
        view = self._profile.view(now)
        if excluded_categories:
            view.muted.update(excluded_categories)
            view.interests = {k: item for k, item in view.interests.items()
                              if item.category not in view.muted}
        return self._present(view, now, surface, count, rows, offers, defer_semantics)

    def _present(self, view, now, surface, count, rows, offers, defer_semantics):
        lease, version = self._lease, self._revision
        slate = self._ranker.rank(view, surface, count, now, self._access, rows, offers, defer_semantics)
        if self._closed or lease is not self._lease or version != self._revision:
            return Slate(surface, (), 0)
        # Mobile may prefetch further pages while an older card is still
        # selected. Retain only the ranking and its feedback state, never the
        # input posts. Prompt surfaces can overlap two previous transitions.
        limit = (64 if surface == "feed" else 3) if self._retain_presentations else 1
        pending = self._pending.setdefault(surface, OrderedDict())
        while pending:
            oldest = next(iter(pending.values()))
            if len(pending) < limit and 0 <= now - oldest.at < self._policy.feedback_ttl:
                break
            pending.popitem(last=False)
        pending[id(slate)] = _Presentation(slate, now, view.context)
        return slate

    async def warm(self):
        """Fill missing embeddings in the background without moving visible items.

        On the UI owner loop this only schedules up to one request per surface.
        Workers neither access the session nor publish scores directly. Late
        results cannot survive consent, session or account changes.
        """
        if self._warming or self._closed or not self._access.semantic:
            return 0
        self._warming = True
        ranker, lease = self._ranker, self._lease
        accepted = 0
        try:
            for area in tuple(ranker.jobs):
                if self._lease is not lease:
                    break
                job = ranker.jobs.pop(area, None)
                if job is None:
                    continue
                values = await asyncio.to_thread(ranker.compute, *job)
                if self._lease is not lease:
                    break
                ranker.cache(values)
                accepted += len(values)
            return accepted
        finally:
            self._warming = False

    def _presentation(self, slate):
        # 同一组文案可能先后展示多次。按本轮返回对象的身份和存活时间匹配，
        # 避免把上个页面迟到的点击算在这轮，或用只有相同内容的副本伪造曝光。
        if self._closed or not isinstance(slate, Slate):
            return None
        active = self._pending.get(slate.surface, {}).get(id(slate))
        if (not active or active.slate is not slate
                or not 0 <= self._now() - active.at < self._policy.feedback_ttl):
            return None
        return active

    def current(self, slate):
        return self._presentation(slate) is not None

    def shown(self, slate: Slate, keys: str | Iterable[str] | None = None) -> int:
        """A UI calls this after painting. A prefetch is never a training signal."""
        active = self._presentation(slate)
        if not active:
            return 0
        newly = 0
        if keys is not None:
            keys = {keys} if isinstance(keys, str) else set(keys)
        for item in slate.items:
            if item.key in active.seen or (keys is not None and item.key not in keys):
                continue
            active.seen.add(item.key)
            self._restorable = False
            newly += 1
            # Only ephemeral cooldowns, never a positive interest or a label.
            self._ranker.remember(slate.surface, item, self._now())
        return newly

    def react(self, slate: Slate, key: str, action: str):
        """One final, explicit reaction per exposure. No implicit 'ignored = dislike'."""
        if not self._access.feedback or action not in ("choose", "helpful", "dislike"):
            return False
        active = self._presentation(slate)
        if not active or key not in active.seen or key in active.reacted:
            return False
        item = next((x for x in slate.items if x.key == key), None)
        if not item:
            return False
        active.reacted.add(key)
        self._ranker.learn(slate.surface, item, active.context, action != "dislike", self._now())
        self._revision += 1
        return True

    def checkpoint(self) -> str:
        from .storage import write_state
        return write_state(self)

    def restore(self, payload: str) -> bool:
        from .storage import load_state
        return load_state(self, payload)
