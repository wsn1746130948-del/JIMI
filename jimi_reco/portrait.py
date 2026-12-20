"""Short, local-only explanations of what is known, with uncertainty retained."""
from __future__ import annotations

from dataclasses import dataclass

from .topics import BASE_LABELS, LABELS, WORKS

SLOT_TEXT = {"morning": "上午", "afternoon": "下午", "evening": "晚间", "night": "夜间"}
TASK_TEXT = {
    "gank": "对线防抓", "team": "阵容搭配", "gear": "装备选择", "practice": "操作练习",
    "commute": "通勤歌单", "relax": "换换脑子", "focus": "专注音乐", "order": "观看顺序",
    "sequel": "续作消息", "soundtrack": "动画配乐", "compare": "相似作品",
    "debug": "问题排查", "review": "复习方法", "quick": "快手菜",
}


@dataclass(frozen=True, slots=True)
class Portrait:
    """Never pass this diagnostic object to external assistants or mini-functions."""
    focus: tuple[str, ...]
    current: tuple[str, ...]
    regular: tuple[str, ...]
    sustained: tuple[str, ...]
    collecting: tuple[str, ...]
    limited: tuple[str, ...]
    slot: str
    summary: str


def describe(view):
    # 本机解释要尽量具体，同一作品命中作品、题材和大类时优先呈现作品。
    # 这里只决定如何描述已有证据；要改分数看 Profile.view，后台展示看 PortraitStore。
    ordered = view.ordered()
    specific = {i.category for i in ordered if i.topic != i.category and i.stage != "仅安装"}
    # One recent game is not three hobbies just because its genre and overall
    # category appeared in the same Android summary.
    def names(predicate, maximum=4):
        rows = [i for i in ordered if predicate(i)]
        works = {i.category for i in rows if i.topic in WORKS or i.topic.startswith("subject:")}
        chosen = []
        for i in rows:
            if i.topic in BASE_LABELS and i.category in specific:
                continue
            if (i.category in works and i.topic not in WORKS
                    and not i.topic.startswith("subject:")):
                continue
            if i.name not in chosen:
                chosen.append(i.name)
            if len(chosen) == maximum:
                break
        return tuple(chosen)

    current = names(lambda i: "刚用过" in dict(i.components), 2)
    regular = names(lambda i: "使用频度" in dict(i.components) or "当前时段" in dict(i.components))
    sustained = names(lambda i: i.stage == "稳定兴趣")
    collecting = names(lambda i: i.stage in ("积累中", "短期线索") and bool(
        {"basic", "public", "search", "tools", "chat", "shared"}.intersection(i.sources)))
    limited = tuple(BASE_LABELS[k] if k in BASE_LABELS else LABELS[k] for k in sorted(view.muted) if k in LABELS)
    goals = view.goals.copy()
    for key, amount in view.tasks.items():
        goals[key] = max(goals.get(key, 0), amount * 1.5)
    focus = tuple(TASK_TEXT[k[1]] for k in sorted(goals, key=lambda k: (-goals[k], k))
                  if goals[k] >= .15 and k[1] in TASK_TEXT)[:3]
    pieces = []
    if limited:
        pieces.append("暂时减少" + "、".join(limited) + "相关内容")
    if current:
        pieces.append("刚用过与" + "、".join(current) + "有关的应用")
    if focus:
        pieces.append("此刻可能想" + (focus[0] if focus == ("换换脑子",) else "了解" + "、".join(focus)))
    if sustained:
        pieces.append("跨天持续关注" + "、".join(sustained))
    elif collecting and not focus:
        pieces.append("近期线索涉及" + "、".join(collecting[:2]) + "，尚未形成稳定兴趣")
    if regular:
        pieces.append("近七天常用的应用涉及" + "、".join(regular[:3]))
    if not pieces:
        if ordered:
            pieces.append("目前只有较弱的线索，暂不判断长期偏好")
        else:
            pieces.append("没有可用的偏好线索，保留通用推荐")
    return Portrait(focus, current, regular, sustained, collecting, limited, SLOT_TEXT[view.context.slot],
                    "。".join(pieces) + "。")
