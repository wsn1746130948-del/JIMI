"""Analyse one consenting account's aggregate interests on its device."""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
import math
import re
from typing import Literal

from jimi_interest_catalog import BASE_LABELS, DETAIL_LABELS, DETAIL_PARENTS, GENRE_LABELS, LOCAL_APP_NAMES, LOCAL_APP_TOPICS
from jimi_personalization_model import portrait_affinities


InterestStage = Literal["stable", "developing", "recent"]
InterestSource = Literal["jimi", "synced", "app_usage", "recent_visit"]


@dataclass(frozen=True)
class Evidence:
    slug: str
    name: str
    parent: str
    local_score: float = 0
    observations: int = 0
    days: int = 0
    shared_score: float = 0
    installed: float = 0
    usage: float = 0
    short: bool = False
    periods: tuple[tuple[str, float], ...] = ()
    shared_stable: bool = False


@dataclass(frozen=True)
class PortraitInterest:
    """A device-local conclusion backed by bounded, aggregate evidence."""

    slug: str
    parent: str
    name: str
    relevance: float
    strength: float
    stage: InterestStage
    sources: tuple[InterestSource, ...]
    periods: tuple[tuple[str, float], ...]
    usual_period: str


@dataclass(frozen=True)
class LocalPortrait:
    status: str
    summary: str
    themes: tuple[tuple[str, str, float], ...] = ()
    interests: tuple[PortraitInterest, ...] = ()

    def matching_strength(self, labels: Collection[str], *, stable_only: bool = True) -> float:
        """Match declared public topic IDs, with stable evidence required by default.

        Overlapping labels can describe the same activity. Use the strongest
        match so a title and its genre do not inflate a recommendation score.
        """
        return max((item.strength for item in self.interests if item.slug in labels
                    and (not stable_only or item.stage == "stable")), default=0.)


_PERIODS = {"morning": "上午", "afternoon": "下午", "evening": "晚间", "night": "凌晨"}
_TOPICS = {**{slug: (slug, name) for slug, name in BASE_LABELS.items()},
           **{slug: (DETAIL_PARENTS[slug], name) for slug, name in DETAIL_LABELS.items()},
           **LOCAL_APP_TOPICS}
# These model prototypes are public vocabulary, independent of every account.
_DESCRIPTIONS = {slug: f"{name}，{BASE_LABELS[parent]}相关内容" for slug, (parent, name) in _TOPICS.items()}
_DESCRIPTIONS.update({
    "game_open_world": "开放世界游戏，自由探索、地图冒险和支线任务",
    "game_moba": "团队竞技游戏，多人组队对战、英雄技能和团队配合",
    "game_strategy": "策略游戏，战术决策、布阵和资源管理",
    "anime_scifi": "科幻番剧，时间旅行、宇宙和未来科技的故事",
    "anime_mystery": "悬疑番剧，谜团、推理线索与剧情反转",
    "app_ebook_reading": "电子书阅读，书架、读书笔记和阅读器",
    "app_digital_drawing": "数字绘画，手绘插画、画笔和色彩",
    "app_music_creation": "音乐创作，编曲、录音与乐器演奏",
    "app_video_editing": "视频剪辑，素材编排、镜头和转场",
    "app_photo_editing": "照片编辑，构图、裁切、色调和修图",
    "app_instrument_practice": "乐器练习，节拍器、调音和练习曲",
    "app_podcasts": "播客收听，声音节目、访谈和专题",
    "app_stargazing": "天文观测，星图、星座和望远镜",
    "app_office_documents": "文档排版，标题层级、表格和页面布局",
})


def _bounded(value, ceiling):
    if type(value) not in (int, float) or not 0 < value or value == math.inf:
        return 0.
    return float(min(value, ceiling))


def _name(row):
    known = _TOPICS.get(row.slug)
    if known:
        return known[1] if known[0] == row.parent else ""
    # The only free-form names allowed here are titles previously validated by
    # the public anime catalogue adapter. Never accept general user text or packages.
    if (row.parent == "anime" and re.fullmatch(r"subject:[1-9][0-9]{0,9}", row.slug)
            and isinstance(row.name, str) and re.fullmatch(r"[^\x00-\x1f\x7f<>]{1,80}", row.name)):
        return row.name.strip()
    return ""


def _strength(row):
    # The shared score already includes some actions from this device.
    own = math.log1p(max(_bounded(row.local_score, 100), _bounded(row.shared_score, 100)))
    if _stable(row):
        own *= 1.25
    usage = _usage(row)
    # Foreground use implies an installation, so these are alternative signals.
    device = 4 * usage if usage else .25 * _bounded(row.installed, 1)
    return own + device + .25 * bool(row.short)


def _usage(row):
    # Android emits a time bucket only after qualified foreground use on two
    # separate local dates. The daily UsageStats buckets may have expired.
    return max(_bounded(row.usage, 1), max((_bounded(v, 1) for k, v in row.periods if k in _PERIODS), default=0.))


def _is_work(row):
    return row.parent in {"anime", "games"} and (row.slug.startswith("subject:") or (
        row.slug in DETAIL_LABELS and DETAIL_LABELS[row.slug] not in GENRE_LABELS))


def _app_phrase(row, name):
    if row.slug in LOCAL_APP_NAMES:
        return f"使用{name}"
    if _is_work(row) and row.parent == "games":
        return f"玩《{name}》"
    return f"使用{name}类应用"


def _usual_period(row):
    scores = sorted(((score, key) for key, score in _period_evidence(row)), reverse=True)
    return scores[0][1] if scores and (len(scores) == 1 or scores[0][0] > scores[1][0]) else ""


def _period_evidence(row):
    weights = {}
    for key, value in row.periods:
        if key in _PERIODS and (score := _bounded(value, 1)):
            weights[key] = max(score, weights.get(key, 0.))
    return tuple((key, weights[key]) for key in _PERIODS if key in weights)


def _stable(row):
    return ((_bounded(row.local_score, 100) >= 7 and row.days >= 2 and row.observations >= 3)
            or (row.shared_stable is True and _bounded(row.shared_score, 100) >= 7))


def _interest(row, name, relevance, strength):
    sources: list[InterestSource] = []
    if _bounded(row.local_score, 100):
        sources.append("jimi")
    if _bounded(row.shared_score, 100):
        sources.append("synced")
    if _usage(row):
        sources.append("app_usage")
    stage: InterestStage = "stable" if _stable(row) else "developing" if sources else "recent"
    if row.short:
        sources.append("recent_visit")
    # An absolute bounded scale, independent of this user's other interests.
    # Relevance below still reflects the other candidates and current time.
    return PortraitInterest(row.slug, row.parent, name, min(1., relevance), -math.expm1(-strength / 4),
                            stage, tuple(sources), _period_evidence(row), _usual_period(row))


def _summary(ranked, names, strengths):
    used_rows = [r for r in ranked if _usage(r)]
    most_usage = max((_usage(r) for r in used_rows), default=0.)
    # A named app is more useful than its duplicate genre. A much weaker app
    # should not displace the activity with the strongest observed usage.
    used_rows.sort(key=lambda r: (_usage(r) < .6 * most_usage,
                                  r.slug not in LOCAL_APP_NAMES and not _is_work(r), -_usage(r)))
    used = next(iter(used_rows), None)
    interacted = next((r for r in ranked if r.local_score > 0 and r.observations > 0), None)
    sentences = []
    mentioned = set()
    if used:
        period = _usual_period(used)
        when = "在" + _PERIODS[period] if period else ""
        phrase = f"近几天，你多次{when}{_app_phrase(used, names[used.slug])}"
        mentioned.add(used.slug)
        if period:
            other = next((r for r in used_rows if (r.parent != used.parent or r.slug in LOCAL_APP_NAMES)
                          and _usual_period(r)
                          and _usual_period(r) != period and _usage(r) >= .5 * _usage(used)), None)
            if other:
                phrase += f"，也常在{_PERIODS[_usual_period(other)]}{_app_phrase(other, names[other.slug])}"
                mentioned.add(other.slug)
        sentences.append(phrase + "。")
    if interacted:
        name = names[interacted.slug]
        subject = f"《{name}》" if _is_work(interacted) else f"{name}相关内容"
        if interacted.local_score >= 7 and interacted.days >= 2 and interacted.observations >= 3:
            sentences.append(f"你在 JIMI 里也持续关注{subject}。" if sentences else f"你在 JIMI 里持续关注{subject}。")
        else:
            sentences.append(f"你在 JIMI 里主动关注过{subject}。")
        mentioned.add(interacted.slug)
    if not sentences:
        first = ranked[0]
        origin = "已同步的兴趣" if first.shared_score else "现有的兴趣记录"
        sentences.append(f"{origin}中，{names[first.slug]}比较突出。")
        mentioned.add(first.slug)
    mentioned_parents = {r.parent for r in ranked if r.slug in mentioned}
    other = next((r for r in ranked if r.parent not in mentioned_parents
                  and strengths[r.slug] >= strengths[ranked[0].slug] * .45), None)
    if other:
        sentences.append(f"推荐内容还可以优先考虑{names[other.slug]}。")
    return "".join(sentences)


def analyze(root, evidence: tuple[Evidence, ...], *, current_period=None) -> LocalPortrait:
    """Return grounded prose and reusable local recommendation weights in [0, 1]."""
    # 同一 slug 可能由多个入口提供。保留强证据再推断关联度，避免多入口重复描述。
    # 这里的本地强度与后台同步的标签分数口径不同，不能直接用来替换后者。
    rows = {}
    names = {}
    strengths = {}
    for row in evidence:
        name = _name(row)
        if not name:
            continue
        strength = _strength(row)
        if strength > strengths.get(row.slug, 0):
            rows[row.slug], names[row.slug], strengths[row.slug] = row, name, strength
    eligible = {slug for slug, row in rows.items()
                if _bounded(row.local_score, 100) or _bounded(row.shared_score, 100) or _usage(row)}
    recent = tuple(_interest(rows[slug], names[slug], 0., .25) for slug in sorted(rows.keys() - eligible)
                   if rows[slug].short)[:8]
    if not eligible:
        if recent or any(row.installed > 0 for row in rows.values()):
            return LocalPortrait("insufficient", "目前只有应用安装或短暂浏览的线索。多些实际使用或主动互动后，才能判断你更关注什么。",
                                 interests=recent)
        return LocalPortrait("insufficient", "目前还没有足够的使用或互动记录来判断你的兴趣。")

    # A single click on a game can identify the game, two genres and the
    # parent. Allocate one evidence budget per domain rather than four votes.
    evidence_weights = []
    for parent in BASE_LABELS:
        domain = [r for r in rows.values() if r.parent == parent and r.slug in eligible]
        if not domain:
            continue
        detailed_max = max((strengths[r.slug] for r in domain if r.slug != parent), default=0.)
        budget = max(strengths[r.slug] for r in domain)
        adjusted = [(r, max(0., strengths[r.slug] - detailed_max) if r.slug == parent else strengths[r.slug])
                    for r in domain]
        total = sum(value for _, value in adjusted)
        evidence_weights.extend((names[r.slug], budget * value / total) for r, value in adjusted if value > 0)
    evidence_weights.sort(key=lambda pair: (-pair[1], pair[0]))
    semantic = portrait_affinities(root, tuple(evidence_weights[:96]), _DESCRIPTIONS)
    if not semantic:
        return LocalPortrait("unavailable", "本地分析模型暂时无法读取，当前还不能生成兴趣介绍。")

    # Claim only supported subjects. The model selects which ones fit together;
    # a nearby vector on its own cannot establish an unobserved interest.
    detailed_parents = {rows[k].parent for k in eligible if k != rows[k].parent}
    candidates = [rows[k] for k in eligible if k not in detailed_parents]
    maximum = max(strengths[r.slug] for r in candidates)
    def relevance(row):
        affinity = semantic.get(row.slug, semantic.get(row.parent, 0.))
        specific = row.slug in LOCAL_APP_NAMES or _is_work(row)
        # Reserve score headroom for time of day. Clipping after adding a bonus
        # made strong but distinct recommendations indistinguishable.
        return (.50 * strengths[row.slug] / maximum + .28 * max(0., min(1., affinity))
                + .07 * specific)

    scores = {row.slug: relevance(row) for row in candidates}
    ordered = sorted(candidates, key=lambda row: (-scores[row.slug], not _is_work(row), row.slug))
    summary = _summary(ordered, names, strengths)
    if current_period in _PERIODS:
        for row in ordered:
            period_weight = max((_bounded(weight, 1) for period, weight in row.periods
                                 if period == current_period), default=0.)
            scores[row.slug] += .15 * period_weight
        ordered.sort(key=lambda row: (-scores[row.slug], not _is_work(row), row.slug))
    themes = []
    seen = set()
    for row in ordered:
        identity = row.parent, names[row.slug]
        if identity not in seen:
            themes.append((*identity, min(1., scores[row.slug])))
            seen.add(identity)
        if len(themes) == 5:
            break
    interests = tuple(_interest(row, names[row.slug], scores[row.slug], strengths[row.slug])
                      for row in ordered[:16])
    return LocalPortrait("ready", summary, tuple(themes), (*interests, *recent))
