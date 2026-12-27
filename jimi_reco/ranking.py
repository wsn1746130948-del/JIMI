"""Retrieve, score and diversify fresh suggestions and unseen feed batches."""
from __future__ import annotations

from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass
from heapq import heapify, heappop, heapreplace
from itertools import chain
import math
import secrets
from typing import Callable

from .android import GAME_GENRES
from .ideas import Candidate, starters
from .offers import eligible
from .learning import OnlineRanker, features, fingerprint
from .policy import DAY, HOUR, MINUTE, number, timestamp, decay
from .semantics import bundled_semantic
from .topics import BASE_LABELS, LABELS, PUBLIC, WORKS, post_clue, city_name, parent

SemanticScorer = Callable[[str, tuple[str, ...]], dict[str, float]]


@dataclass(frozen=True, slots=True)
class Recommendation:
    key: str
    text: str
    topic: str
    category: str
    intent: str
    score: float
    factors: tuple[tuple[str, float], ...]
    # Feed entries are returned as offsets into the caller's original list;
    # the ranker does not retain post text, media URLs, or author details.
    position: int = -1

    @property
    def reasons(self):
        return tuple(k for k, v in self.factors if v > .01 and k not in ("探索", "发现位"))[:4]


@dataclass(frozen=True, slots=True)
class Slate:
    surface: str
    items: tuple[Recommendation, ...]
    semantic_count: int

    @property
    def texts(self):
        return tuple(x.text for x in self.items)


def feed_candidates(rows, view, now, public_cache):
    # 候选必须保留原始位置。手机用它还原完整的帖子和播放器参数，标题相同的两集
    # 或多个同名作品不能合并。内容准入与分页由宿主完成，这里只负责本批次的排序。
    for index, post in enumerate(rows):
        if not isinstance(post, dict):
            raise TypeError("Expected a batch of JIMI post dictionaries")
        clue = post_clue(post, public_cache=public_cache)
        topic = max(clue.topics, key=lambda k: (
            k.startswith("subject:") or k in WORKS, k not in BASE_LABELS,
            view.interests[k].score if k in view.interests else 0,
        ), default="")
        sid = post.get("subject_id")
        kind = "anime" if type(sid) is int and sid > 0 else (
            "video" if post.get("kind") == "video" else "post")
        item_id = sid if kind == "anime" else post.get("id")
        if not ((type(item_id) is str and 1 <= len(item_id) <= 128)
                or (type(item_id) is int and 0 <= item_id < 10**128)):
            item_id = f"row-{index}"
        key = fingerprint(f"feed/{kind}/{item_id}")
        likes = post.get("like_count", 0)
        saves = post.get("favorite_count", 0)
        heat = math.log1p((likes if number(likes, 1e9) else 0) +
                          2 * (saves if number(saves, 1e9) else 0))
        ts = post.get("created_at")
        fresh = decay(.4, now - ts, 2 * DAY) if timestamp(ts) and 0 <= now - ts <= 90 * DAY else 0
        score = min(.85, .11 * heat) + fresh + .45 / (1 + index)
        # Pass only an approved category to the local encoder. Match city only
        # on a structured, deliberate city field, never an address substring.
        related = tuple(k for k in clue.topics if k != topic)
        if view.nearby and city_name(post.get("city")) == view.nearby:
            related += ("@near",)
        yield Candidate(key, topic, kind, LABELS.get(topic, ""), related, index, score)


def _goal(task):
    return {"gank_route": "gank", "commute_alt": "commute"}.get(task, task)


def _feed_order(pool, count):
    """Exact greedy diversity order without rescanning all remaining posts.

    All posts in a category have the same dynamic category penalty, so only
    that category's highest item can win. Repeated IDs are demoted lazily at
    most once each. The original pool index breaks ties just as in a full scan.
    """
    queues = defaultdict(list)
    for index, (_, item, factors) in enumerate(pool):
        base = sum(factors.values())
        queues[item.family].append((-base, index, 0., base))
    for queue in queues.values():
        heapify(queue)
    categories, seen = Counter(), set()
    previous = ""
    for _ in range(min(len(pool), count)):
        best_score, best_index = -math.inf, len(pool)
        for family, queue in queues.items():
            if not queue:
                continue
            _, index, duplicate, base = queue[0]
            while not duplicate and pool[index][1].key in seen:
                heapreplace(queue, (30. - base, index, 30., base))
                _, index, duplicate, base = queue[0]
            penalty = 1.15 * categories[family] if family else 0.
            if family and previous == family:
                penalty += 1.5
            penalty += duplicate
            score = base - penalty
            if score > best_score or (score == best_score and index < best_index):
                best_score, best_index = score, index
                best_family, best_penalty = family, penalty
        heappop(queues[best_family])
        _, item, factors = pool[best_index]
        seen.add(item.key)
        previous = best_family
        categories[best_family] += 1
        yield item, factors, best_score, best_penalty


def _prompt_order(pool, count):
    """Choose a small slate of different activities, including cross-topic prompts."""
    prepared = []
    # 对同屏已选内容动态降权。一条跨主题问题可能同时覆盖作品和工具两个方向，
    # 只按文字去重会再次选中“同一个问题换个说法”，所以还比较题材、意图和关联主题。
    for _, item, factors in pool:
        related = (item.topic, *item.related, *GAME_GENRES.get(item.topic, ()))
        group = item.family, _goal(item.intent)
        prepared.append((sum(factors.values()), item, factors, group, related))
    categories, topics, intents = Counter(), Counter(), Counter()
    picked_tasks, covered = set(), set()
    for _ in range(min(len(prepared), count)):
        best_score = -math.inf
        for index, (base, item, _, group, related) in enumerate(prepared):
            penalty = 7.6 * categories[group[0]] + 3.4 * topics[item.topic] + 1.1 * intents[item.intent]
            # One question about editing anime already uses the editing slot.
            if not covered.isdisjoint(related):
                penalty += 6.
            if group in picked_tasks:
                penalty += 50.
            score = base - penalty
            if score > best_score:
                best_score, best_index, best_penalty = score, index, penalty
        _, item, factors, group, related = prepared.pop(best_index)
        categories[group[0]] += 1
        topics[item.topic] += 1
        intents[item.intent] += 1
        covered.update(related)
        picked_tasks.add(group)
        yield item, factors, best_score, best_penalty


class Ranker:
    def __init__(self, policy, scorer: SemanticScorer | None, seed):
        self.policy = policy
        self.model = OnlineRanker(policy)
        self.scorer = scorer
        self._semantic = OrderedDict()
        self._public_tags = OrderedDict()
        self.jobs = {}
        self._seed = secrets.token_hex(12) if seed is None else str(seed)
        self.shown = OrderedDict()  # (surface, id) -> (time, category, intent)
        self.negative = OrderedDict()
        self.round = 0

    def remember(self, surface, item, at):
        key = surface, item.key
        self.shown[key] = at, item.category, item.intent
        self.shown.move_to_end(key)
        if len(self.shown) > self.policy.max_exposures:
            # A long feed session must not evict all recent question IDs.
            # Reserve a small minimum per surface, lending unused slots.
            keep = min(32, self.policy.max_exposures // 3)
            sizes = Counter(k[0] for k in self.shown)
            victim = next(k for k in self.shown if sizes[k[0]] > keep)
            del self.shown[victim]
        self.round += 1

    def learn(self, surface, item, context, like, now):
        if not like:
            self.negative[item.key] = now
            self.negative.move_to_end(item.key)
            if len(self.negative) > 128:
                self.negative.popitem(last=False)
        if item.category:
            self.model.learn(features(surface, item.category, item.topic, item.intent, context), like, now)

    def compute(self, anchor, missing):
        """Only this bounded, stateless call is allowed on the warm-up thread."""
        try:
            raw = self.scorer(anchor, missing)
            if not isinstance(raw, dict):
                return {}
            return {(fingerprint(anchor), fingerprint(t)): float(raw[t]) for t in missing
                    if type(raw.get(t)) in (int, float) and -1 <= raw[t] <= 1}
        except (ImportError, OSError, ValueError, RuntimeError, TypeError, AttributeError):
            return {}

    def cache(self, values):
        self._semantic.update(values)
        while len(self._semantic) > 512:
            self._semantic.popitem(last=False)

    def _similarities(self, pool, view, enabled, surface, defer):
        self.jobs.pop(surface, None)
        if not enabled or not self.scorer:
            return {}
        # Local-only, catalog names only. Never send a sentence, exact timestamp,
        # city, user-defined title, package name, or the installed-app inventory.
        anchor = " ".join(x.name for x in view.ordered()[:6]
                          if x.topic in LABELS and x.stage != "仅安装")
        if not anchor:
            return {}
        representatives, extras = {}, []
        for _, item, _ in pool:
            if item.topic in LABELS and item.display:
                if item.topic not in representatives:
                    representatives[item.topic] = item
                else:
                    extras.append(item)
        # Cold-start cost is bounded, and changing slate order doesn't rerun
        # the entire encoder. The cache is local to the account and its grants.
        batch = tuple(chain(representatives.values(), extras))[:48]
        anchor_hash = fingerprint(anchor)
        keys = {item.display: (anchor_hash, fingerprint(item.display)) for item in batch}
        missing = tuple(t for t, k in keys.items() if k not in self._semantic)
        if missing and defer:
            self.jobs[surface] = (anchor, missing)
        elif missing:
            self.cache(self.compute(anchor, missing))
        result = {}
        for item in batch:
            key = keys[item.display]
            if key in self._semantic:
                self._semantic.move_to_end(key)
                result[item.key] = self._semantic[key]
        return result

    def _base(self, surface, candidate, view, now, learning, recent):
        # 先算单个候选的各项贡献，再交给 _prompt_order 或 _feed_order 做整批取舍。
        # 排查“为什么排第一”时先看 Recommendation.reasons，再看同屏惩罚与最近曝光，
        # 单条基础分最高不保证经过多样性调整之后仍在第一位。
        p = self.policy
        key, family, task = candidate.topic, candidate.family, candidate.intent
        direct = view.interests.get(key)
        general = view.interests.get(family)
        parts = {}
        if direct:
            parts.update(direct.components)
        if key != family and general:
            parts["相关题材"] = min(.88, general.score * .18)
        if key == family and recent.get(("specific", family)):
            parts["宽泛主题降权"] = -min(2.0, (general.score if general else 0) * .3)
        grounded = direct and direct.stage != "仅安装"
        if key in WORKS or key.startswith("subject:"):
            parts["具体作品"] = .8 if grounded else 0.
        elif key and key != family and grounded:
            parts["具体活动"] = .43
        period, follow = view.forecasts.get(key, (0., 0.))
        if period:
            parts["此时常做"] = period * p.slot_boost
        if follow:
            parts["常见下一步"] = follow * p.transition_bonus
        if candidate.related:
            adjacent = max((view.interests[k].score for k in candidate.related
                            if k in view.interests and k != family), default=0)
            if adjacent:
                if surface == "feed":
                    # A game, its genre and parent usually describe the same
                    # evidence. Only count the excess when the title is known.
                    parts["同类内容"] = max(0., min(5., adjacent * .9) -
                                         (direct.score if direct else 0.))
                else:
                    parts["交叉兴趣"] = min(3.5, .4 + .46 * adjacent)
            if "@near" in candidate.related:
                parts["同城"] = 4.6
        if surface == "feed":
            parts["内容热度与新鲜度"] = candidate.prior
        else:
            if candidate.prior:
                parts["内容候选"] = candidate.prior
            match = view.tasks.get((family, task), 0.)
            if task.endswith("_alt") or task == "gank_route":
                match = max(match, .68 * view.tasks.get((family, task.split("_")[0]), 0.))
            if match:
                parts["当前意图"] = p.contextual * match
                if key == view.context.last_app and key in WORKS:
                    parts["意图与应用吻合"] = 3.2 * match
            habit = view.goals.get((family, task), 0.)
            if habit:
                parts["多日重复需求"] = p.routine_bonus * habit
            if task in ("gank", "gank_route") and not match:
                # An installed game alone says nothing about a match result.
                return None
            if task == "commute_alt" and not match:
                return None
        if family in view.muted or key in view.muted:
            parts["暂不推荐"] = -100.
        if learning and family and self.model.weights:
            predicted, uncertainty = self.model.predict(features(surface, family, key, task, view.context), now)
            parts["反馈学习"] = p.learned_bonus * (2 * predicted - 1)
            parts["探索"] = p.exploration * uncertainty
        if candidate.key in self.negative:
            elapsed = now - self.negative[candidate.key]
            if 0 <= elapsed < 21 * DAY:
                parts["明确拒绝"] = -150.
        last = self.shown.get((surface, candidate.key))
        if last and 0 <= now - last[0] < 3 * DAY:
            age = now - last[0]
            # Once a small offline catalogue runs out, recover the oldest
            # ideas first. A flat all-seen penalty would pin the same winner.
            distance = recent[("distance", candidate.key)]
            if surface != "feed" and age < 2 * HOUR and 0 < distance <= 30:
                parts["已展示"] = -60.
            else:
                tired = decay(22., age, 4 * HOUR)
                if surface != "feed" and distance:
                    tired *= .5 ** (max(0, distance - 30) / 15)
                parts["已展示"] = -max(3., tired)
        if surface != "feed":
            other = "assistant" if surface == "search" else "search"
            previous = self.shown.get((other, candidate.key))
            if previous and 0 <= now - previous[0] < HOUR:
                parts["跨页面降重"] = -35.
            group = _goal(task)
            if recent[("task", family, group)]:
                parts["同类问题降重"] = -15. if group in ("gank", "commute", "relax") else -2.4
            if recent[("cross", family, group)]:
                parts["相同意图降重"] = -22. if group in ("gank", "commute", "relax") else -4.5
        if recent[("category", family)]:
            parts["近期曝光"] = -min(2.5, .68 * recent[("category", family)])
        # Bounded deterministic tie-breaking: repainting a pending slate never
        # shuffles it; a new choice is possible after actual exposure.
        bit = fingerprint(f"{self._seed}/{self.round}/{surface}/{candidate.key}")[:8]
        parts["探索"] = parts.get("探索", 0.) + (int(bit, 16) / 2**32) * p.exploration
        return parts

    def rank(self, view, surface, count, now, access, rows=(), offers=(), defer_semantics=False):
        feed = surface == "feed"
        if not count:
            return Slate(surface, (), 0)
        if feed and not (access.enhanced or access.basic):
            # No text inspection, counters, content IDs or reorder without consent.
            return Slate(surface, tuple(Recommendation(fingerprint(f"plain/{i}"), "", "", "", "",
                                                       0., (), i) for i in range(min(count, len(rows)))), 0)
        candidates = feed_candidates(rows, view, now, self._public_tags) if feed else chain(
            starters(view, surface), eligible(offers, view, surface, now))
        recent = Counter()
        # 搜索词与小基米问句可能源自同一个任务，因此需要跨入口降重。刷到帖子
        # 与读到问题的含义不同，首页单独统计，不能因滑过封面就压低相关提问。
        distance = 0
        history = 0
        for (area, key), (at, category, aim) in reversed(self.shown.items()):
            if (area == "feed") != feed:
                continue
            if area == surface and not feed:
                distance += 1
                recent[("distance", key)] = distance
            history += 1
            if history > 32 or now - at > 4 * HOUR:
                continue
            if now < at:
                continue
            if area == surface:
                recent[("category", category)] += 1
                recent[("task", category, _goal(aim))] += 1
            elif not feed and area != "feed" and now - at <= HOUR:
                recent[("cross", category, _goal(aim))] += 1
        for k, row in view.interests.items():
            # An unused metronome must not suppress a music player the user
            # actually opened. Prefer specifics only with comparable evidence.
            broad = view.interests.get(row.category)
            if (k != row.category and row.stage != "仅安装"
                    and (broad is None or row.score >= .45 * broad.score)):
                recent[("specific", row.category)] = 1
        pool = []
        keys, texts = set(), set()
        for item in candidates:
            if not feed and (item.key in keys or item.display in texts):
                continue
            keys.add(item.key)
            texts.add(item.display)
            parts = self._base(surface, item, view, now, access.feedback, recent)
            if parts is not None and (feed or "明确拒绝" not in parts):
                pool.append((sum(parts.values()), item, parts))
        pool.sort(key=lambda x: -x[0])
        sem = self._similarities(pool, view, access.semantic, surface, defer_semantics)
        for _, candidate, parts in pool:
            if candidate.key in sem:
                parts["语义匹配"] = self.policy.semantic_bonus * max(0., sem[candidate.key] - .2)
        if feed and not (view.interests or view.nearby or view.muted or self.model.weights or self.negative):
            # No basis for changing the server's existing discovery order.
            pool.sort(key=lambda x: x[1].order)
            return Slate(surface, tuple(Recommendation(x.key, "", x.topic, x.family, x.intent, 0., (), x.order)
                                        for _, x, _ in pool[:count]), 0)
        order = _feed_order if feed else _prompt_order
        chosen = []
        for item, parts, best_score, penalty in order(pool, count):
            if penalty:
                parts["本组多样性"] = -penalty
            factors = tuple(sorted(((k, round(v, 3)) for k, v in parts.items() if abs(v) >= .001),
                                   key=lambda x: -x[1]))
            chosen.append(Recommendation(item.key, "" if feed else item.display, item.topic, item.family,
                                         item.intent, round(best_score, 3), factors, item.order))
        return Slate(surface, tuple(chosen), len(sem))
