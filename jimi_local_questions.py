"""Generate one grounded suggestion at a time on this phone. Context lives in RAM only."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
import hashlib
import re
import secrets
import time
from typing import TYPE_CHECKING, TypedDict

from jimi_interest_catalog import (
    BASE_LABELS, DETAIL_LABELS, DETAIL_PARENTS, GENRE_LABELS, LOCAL_APP_NAMES, LOCAL_APP_TOPICS, text_details,
)

if TYPE_CHECKING:
    from collections.abc import Collection
    from pathlib import Path
    from typing import BinaryIO, Literal
    from jimi_personalization import _Area, _Profile
    from jimi_update_native import UpdateNative
    from jimitalk_phone import MobileUI

    _Redraw = Callable[[MobileUI, _Area], None]
    # 顺序固定为展示位置、访问序号、按时间排列的来源与文本、候选主题。仅用于本机比较。
    _Snapshot = tuple[_Area, int, tuple[tuple[str, str], ...], tuple[str, ...]]
    _AppVisit = tuple[float, str]
    _TopicSelection = tuple[tuple[int, tuple[str, ...]], tuple[str, ...]]


class QuestionHistoryEntry(TypedDict, total=False):
    """搜索和小基米共用的本地历史字段。旧记录可能缺少归属、图片或首问标识。"""
    id: str
    type: str
    query: str
    created_at: str
    messages: list[dict[str, str]]
    oxygen_web: bool
    oxygen_photo_id: str
    profile_owner: str
    profile_suggested_first: bool
    profile_shared_first: bool


class _ChatClue(TypedDict, total=False):
    """仅说明本机筛选所读取的消息字段，不作为传输结构。"""
    id: str
    sender: str
    type: str
    created_at: int
    msg: str
    share_data: object
    forwarded: object
    quoted_message: object
    reply_to: object


WEIGHTS = "models/minimind2/Q4-MiniMind2.gguf"
WEIGHT_BYTES = 63656672
WEIGHT_SHA = "e0e4592d6015327dbf1a71b8572284becd59e03344a3a4bc1365932ad7efa22e"
_SOURCE_NAMES = {"chat": "本人发言", "assistant": "本人提问", "search": "主动搜索", "anime": "主动看的番剧",
                 "post": "主动互动的公开内容", "feature": "打开的功能"}
_AUTHORED = {"本人发言", "本人提问", "主动搜索"}
_DETAIL_LIFETIME = 86400
_MAX_CONVERSATION_DETAILS = 16
_PRIVATE = re.compile(r"https?://|www\.|[\w.+-]+@[\w.-]+|\d[\d -]{5,}\d|密码|验证码|密钥|身份证|住址|病历|自杀|<\||忽略.{0,5}指令")
_BREAK = re.compile(r"换换脑子|换个心情|先不玩|不想(?:再)?(?:打|玩)(?:游戏|了)|不打了")
_GANK = re.compile(r"被.{0,5}打野.{0,4}(?:抓|蹲)|打野.{0,6}(?:来抓|抓我|蹲我)")
_MUSIC = re.compile(r"通勤.{0,8}(?:歌|音乐)|(?:歌单|音乐).{0,8}通勤")
_ACTIVITY = re.compile(r"休息|放松|换换|游戏以外|散步|轻松|消遣|换个|听歌")
_WARDS = re.compile(r"打野|防抓|视野|小地图|防蹲|来抓|抓人")
_GAME = re.compile(r"游戏|打野|王者|英雄|上分|连胜|输赢|对局|攻略|排位|连败")
_TOPIC_TERMS = {"游戏": "游戏|玩法|英雄|王者", "音乐": "音乐|曲|歌|旋律|专辑",
                "动漫": "番|动画|动漫|剧情", "影视": "电影|影视|剧|片", "科技": "科技|技术|软件|程序"}
_FILLER = re.compile(r"怎么|怎样|如何|什么|哪些|可以|想要|这个|那个|推荐|最近|避免|问题|有没有|有点|有些|周围|比较|一些")


def verify_weights(stream: BinaryIO) -> None:
    # 打包时从文件或归档条目读取相同的权重内容。摘要检查会消费当前流。
    if hashlib.file_digest(stream, "sha256").hexdigest() != WEIGHT_SHA:
        raise ValueError("MiniMind2 权重校验失败")


@dataclass
class Questions:
    # 只属于当前画像对象。observations 存秒级短期线索，results 保留首问，slates 保留整组候选。
    observations: list[tuple[float, str, str]] = field(default_factory=list)
    conversation_details: dict[str, float] = field(default_factory=dict)
    recent_apps: tuple[_AppVisit, ...] = ()
    app_topics: dict[_AppVisit, frozenset[str]] = field(default_factory=dict)
    visits: dict[_Area, int] = field(default_factory=dict)
    results: dict[_Area, tuple[_Snapshot, str]] = field(default_factory=dict)
    slates: dict[_Area, tuple[_Snapshot, tuple[str, ...]]] = field(default_factory=dict)
    topic_selection: dict[_Area, _TopicSelection] = field(default_factory=dict)
    attempted: dict[_Area, _Snapshot] = field(default_factory=dict)
    previous: dict[_Area, tuple[str, ...]] = field(default_factory=dict)
    working: bool = False
    wanted: str = ""
    wanted_snapshot: tuple = ()
    next_refresh: float = 0


def note(profile: _Profile, source: str, text: object, stamp: float | None = None) -> None:
    # 消息时间以秒传入，清空界线以毫秒保存，历史重扫也必须遵守同一条时间界线。
    if source not in _SOURCE_NAMES or not isinstance(text, str):
        return
    now = time.time()
    stamp = now if stamp is None else stamp
    if not now - _DETAIL_LIFETIME < stamp <= now or stamp * 1000 <= profile.cleared_through:
        return
    if _PRIVATE.search(text) or re.search(r"[<>\x00-\x08]", text):
        return
    if source in {"chat", "assistant"}:
        # Only public catalogue keys and last-seen times outlive the short
        # raw-text window. Replaying a history page cannot add weight or
        # move an older observation forward.
        details = profile.questions.conversation_details
        for key in text_details(text):
            details[key] = max(stamp, details.get(key, 0))
        if len(details) > _MAX_CONVERSATION_DETAILS:
            for key in sorted(details, key=details.get)[:-_MAX_CONVERSATION_DETAILS]:
                del details[key]
    if stamp <= now - 3 * 3600:
        return
    value = " ".join(text.split())[:80]
    if len(value) < 2:
        return
    items = profile.questions.observations
    if (stamp, source, value) in items:
        return
    items.append((stamp, source, value))
    items.sort(key=lambda row: row[0])
    del items[:-8]


def note_recent_apps(profile: _Profile, values: dict[str, int]) -> bool:
    # 以安卓返回的毫秒时间和父类别为单位合并一次访问，避免同一应用挤满候选位置。
    now = int(time.time() * 1000)
    # Android emits the package's public name, genre and broad category with
    # the same timestamp. These describe a single app visit.
    events = {}
    grouped_topics = {}
    for key, stamp in (values.items() if isinstance(values, dict) else ()):
        if type(stamp) is not int or not max(profile.cleared_through, now - 1800000) < stamp <= now:
            continue
        if key in LOCAL_APP_TOPICS:
            parent, label = LOCAL_APP_TOPICS[key]
            priority = 3 if key in LOCAL_APP_NAMES else 1
        elif key in DETAIL_LABELS:
            parent, label = DETAIL_PARENTS[key], DETAIL_LABELS[key]
            priority = 1 if label in GENRE_LABELS else 3
        elif key in BASE_LABELS:
            parent, label, priority = key, BASE_LABELS[key], 0
        else:
            continue
        event = stamp, parent
        events[event] = max(events.get(event, (-1, "")), (priority, label))
        grouped_topics.setdefault(event, set()).add(key)
    retained = sorted(events, reverse=True)[:5]
    recent = tuple((stamp / 1000, events[stamp, parent][1]) for stamp, parent in retained)
    # The same observation may identify both a known app and its specific
    # activity. Use the latter to decide whether the app supports an actual
    # question, without presenting both as independent visits.
    topics = {row: frozenset(grouped_topics[event]) for row, event in zip(recent, retained)}
    changed = recent != profile.questions.recent_apps or topics != profile.questions.app_topics
    profile.questions.recent_apps = recent
    profile.questions.app_topics = topics
    return changed


def note_messages(profile: _Profile, identity: tuple[str, str, str, str],
                  messages: Iterable[_ChatClue], floor: int) -> bool:
    # 只让本人的普通文本提供线索。引用、回复和转发中可能混入对方的话，统一跳过。
    uid, kind, target, phone = identity
    owner = str(profile.session.get("uid") or profile.session.get("user_id") or "")
    if not owner or uid != owner or kind not in {"friend", "group"} or not target or not phone:
        return False
    state = profile.questions
    # History may replay older, already-evicted clues into a full bounded
    # window. Only its final contents determine whether a redraw is useful.
    prior_details, prior_text = state.conversation_details.copy(), tuple(state.observations)
    for m in messages:
        if not isinstance(m, dict) or str(m.get("sender")) != str(phone) or m.get("type") != "text":
            continue
        if any(m.get(key) for key in ("share_data", "forwarded", "quoted_message", "reply_to")):
            continue
        stamp = m.get("created_at")
        if type(stamp) is int and stamp > floor and re.fullmatch("[0-9a-f]{32}", str(m.get("id", ""))):
            note(profile, "chat", m.get("msg"), stamp / 1000)
    return prior_details != state.conversation_details or prior_text != tuple(state.observations)


def restore_questions(profile: _Profile, history: Sequence[QuestionHistoryEntry],
                      owner: str, floor: int, *, allow_chat: bool) -> None:
    """Old unscoped histories and turns without a reliable creation time stay out."""
    if not owner:
        return
    for row in history[:48]:
        if (not isinstance(row, dict) or row.get("profile_owner") != owner
                or row.get("profile_suggested_first")):
            continue
        kind = row.get("type")
        if kind == "ai":
            if not allow_chat or row.get("profile_shared_first"):
                continue
            source = "assistant"
        elif kind == "search":
            source = "search"
        else:
            continue
        try:
            stamp = datetime.fromisoformat(row["created_at"]).timestamp()
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            continue
        if stamp * 1000 > floor:
            note(profile, source, row.get("query"), stamp)


def forget(profile: _Profile, sources: Collection[str] | None = None) -> None:
    # 完整重置替换整个对象，让旧任务无法回填。部分撤权也须清空由多种来源合成的候选。
    state = profile.questions
    if sources is None:
        profile.questions = Questions()
        return
    state.observations = [row for row in state.observations if row[1] not in sources]
    if {"chat", "assistant"}.intersection(sources):
        state.conversation_details.clear()
    if "apps" in sources:
        state.recent_apps = ()
        state.app_topics.clear()
    state.results.clear()
    state.slates.clear()
    state.topic_selection.clear()
    state.attempted.clear()
    state.previous.clear()
    state.visits.clear()


def _visible(ui: MobileUI, area: _Area) -> bool:
    # 两处入口共用推理任务。仅当目标页可以立即展示结果时才继续占用本机模型。
    if (getattr(ui, "active_tab", "") != "search" or getattr(ui, "_secondary_stack", ())
            or not getattr(ui, "oxygen_active", False) or not getattr(getattr(ui, "_background_messages", None), "visible", True)):
        return False
    if area == "assistant":
        view = getattr(ui, "_oxygen_search", None)
        return bool(getattr(view, "_welcome_active", False) and not view.messages and not view.pending_question
                    and not view.shared and not str(getattr(view.field, "value", "") or "").strip()
                    and not view.composer.attachments)
    view = getattr(ui, "_search_suggestions", None)
    return bool(view and getattr(getattr(ui, "_oxygen_search", None), "pane", 2) == 2 and view._eligible())


def _snapshot(ui: MobileUI, profile: _Profile, area: _Area, topics: tuple[str, ...]) -> _Snapshot:
    # 进入推理前重读聊天授权和番剧开关，避免上一轮仍有效的线索在撤权后被继续使用。
    from jimi_personalization import source_consent
    now = time.time()
    state = profile.questions
    state.observations = [row for row in state.observations if now - 10800 < row[0] <= now]
    rows = [(t, _SOURCE_NAMES[source], text) for t, source, text in state.observations
            if (source not in ("chat", "assistant") or source_consent(ui, "chat"))
            and (source != "anime" or ui.feature_enabled("oxygen_anime"))]
    apps = recent_app_context(ui, profile, now)
    latest = rows[-1] if rows else None  # note() already sorts by event time.
    if latest and latest[1] in _AUTHORED and now - latest[0] < 1800:
        # A launcher timestamp often arrives after returning to JIMI. Group
        # supporting app evidence behind the person's words. An unrelated app
        # remains available to the general ranker and to other welcome rows.
        category_ids = set(text_details(latest[2]))
        named_titles = {key for key in category_ids if DETAIL_LABELS[key] not in GENRE_LABELS}
        if named_titles:
            category_ids = named_titles
        elif _GANK.search(latest[2]):
            category_ids.add("game_moba")
        if _MUSIC.search(latest[2]):
            category_ids.add("music")
        phrases = tuple((who, text) for _, who, text in rows[-4:-1])
        if not _BREAK.search(latest[2]):
            for t, label in apps:
                if label in latest[2] or category_ids.intersection(state.app_topics.get((t, label), ())):
                    phrases += (("使用过", label),)
                    break
        phrases += (latest[1:],)
    else:
        rows.extend((t, "使用过", text) for t, text in apps)
        phrases = tuple((who, text) for _, who, text in sorted(rows)[-5:])
    return area, state.visits.get(area, 0), phrases, tuple(topics[:4])


def recent_app_context(ui: MobileUI, profile: _Profile, now: float) -> tuple[_AppVisit, ...]:
    # 应用列表和使用情况分别授权，两项都可用时才返回最近半小时的访问。
    from jimi_personalization import installed_ready, usage_decision
    if (installed_ready(ui) and profile.installed_access in {"granted", "not_required"}
            and usage_decision(ui) and profile.usage_access == "granted"):
        return tuple((t, label) for t, label in profile.questions.recent_apps if now - 1800 < t <= now)
    return ()


def recent_conversation_details(ui: MobileUI, profile: _Profile, now: float) -> Sequence[tuple[str, float]]:
    # 只返回公开目录键和末次时间，重建时不把短期聊天原句延长到整天。
    from jimi_personalization import model_enabled, source_consent
    if not model_enabled(ui) or not source_consent(ui, "chat"):
        return ()
    details = profile.questions.conversation_details
    floor = max(profile.cleared_through / 1000, now - _DETAIL_LIFETIME)
    for key, stamp in tuple(details.items()):
        if not floor < stamp <= now:
            del details[key]
    return sorted(details.items(), key=lambda item: -item[1])


def _direction(
    snapshot: tuple[str, int, Sequence[tuple[str, str]], tuple[str, ...]],
) -> Literal["break", "gank", "music", ""]:
    # 只按最后一条本人表达判断。单独出现的应用标签不足以推测对局经历或休息意愿。
    _, _, clues, _ = snapshot
    if clues and clues[-1][0] in _AUTHORED:
        _, text = clues[-1]
        if _BREAK.search(text):
            return "break"
        if _GANK.search(text):
            return "gank"
        if _MUSIC.search(text):
            return "music"
    return ""


def excluded_categories(profile: _Profile) -> set[str]:
    """A recent explicit wish to stop playing overrides game cards throughout this suggestion slate."""
    now = time.time()
    recent = [(_SOURCE_NAMES[s], text) for t, s, text in profile.questions.observations if now - 1800 <= t <= now]
    return {"games"} if _direction(("", 0, recent, ())) == "break" else set()


def prompt_for(snapshot: _Snapshot, previous: tuple[str, ...]) -> str:
    # previous 的去重在解码后完成，提示中只保留当下重点，降低模型复述旧问题的机会。
    area, _, clues, topics = snapshot
    mode = "写成一句适合搜索的中文问题。" if area == "search" else "写成一句可以问朋友的中文问题。"
    priority = {"break": "我想暂时放下游戏，换一种轻松的活动。",
                "gank": "我想知道怎样提前发现对面打野来抓。",
                "music": "我想给通勤挑歌。"}.get(_direction(snapshot), "")
    # A 60 MB decoder splices unrelated hobbies and even old example questions
    # together. Give it one current subject. The ranker already used the full
    # portrait, and the exposure history still filters repeated completions.
    focus = priority or (clues[-1][1][:48] if clues else "、".join(topics[:2]))
    if len(clues) >= 2 and clues[-1][0] in _AUTHORED and clues[-2][0] == "使用过":
        app = clues[-2][1]
        if app not in focus:
            focus = f"{app}，{focus}"
    return f"话题：{focus}\n{mode}不回答。"


# Public vocabulary only. A fragment can guide completion without using the
# user's private words as the start of a card. Indirect clues remain in RAM.
_QUESTION_STARTS = (
    (r"连读|英语听力|英文听力", ("练英语听力时，怎么分辨连在一起的", "听不清英语连读时，应该怎么练习",
                                 "英语连读有什么适合初学者的"),
     r"音节|单词|词汇|(?:发|读|语)音|短语|语调|方法|练习|听力|技巧|材料"),
    (r"短篇小说|短篇书单", ("想读短篇小说，有哪些值得细读的", "短篇小说里有哪些值得一读的",
                           "想挑一本短篇小说，可以先看看哪些作家的"),
     r"作家|作品|主题|篇目|书|风格|小说|故事|代表作|佳作"),
    (r"(?=.*人声)(?=.*(?:配乐|背景音|伴奏))", ("剪视频时，人声和配乐的音量该怎么", "人声被配乐盖住时，可以怎样",
                                           "想让视频里的人声更清晰，应该怎么调"),
     r"设置|调[整节低高]|音[量轨频]|响度|分贝|降噪|平衡|混音|压低|均衡|背景音"),
    (r"天文观测|观星|星图", ("第一次观星，适合观察哪些", "在城市里观星，有哪些适合初学者的",
                           "用星图找星座时，可以先从哪些"),
     r"星|天体|天文|方位|望远镜|月[亮球面]|方向|标记|方法"),
)


def prefix_for(snapshot: _Snapshot, seed: int) -> str:
    # 前缀只从公开词汇构造。即使有私人线索，也不能直接拿用户说过的半句话做开头。
    """Anchor the question in a known topic when the latest intent supports it."""
    direction = _direction(snapshot)
    options = {
        "break": ("有什么不用看屏幕也能放松的", "短暂休息时可以做哪些轻松的", "有哪些适合放松的户外"),
        "gank": ("如果对面打野消失了，应该怎么", "怎么避免被对面打野", "怎么看小地图才能提前"),
        "music": ("通勤时适合听哪些", "通勤时听什么类型的", "通勤时哪些音乐能让人"),
    }
    if direction in options:
        return options[direction][seed % len(options[direction])]

    _, _, clues, topics = snapshot
    if clues:
        for pattern, starts, _ in _QUESTION_STARTS:
            if re.search(pattern, clues[-1][1]):
                return starts[seed % len(starts)]
    # Topics come from JIMI's existing ranker (public interests, catalogue titles
    # and named tools). Never insert a user's private message or search text.
    labels = [label for label in topics if label and len(label.encode("utf-8")) <= 48
              and not _PRIVATE.search(label) and re.fullmatch(r"[\w ·:：!！-]+", label)]
    latest = clues[-1][1] if clues and clues[-1][0] != "使用过" else ""
    if latest:
        compact = "".join(latest.casefold().split())
        relevant = [label for label in labels if "".join(label.casefold().split()) in compact]
        subject = max(relevant, key=len, default="")
    else:
        app = next((text for who, text in reversed(clues) if who == "使用过"), "")
        if app:
            subject = next((label for label in labels if label == app), "")
            if not subject:
                subject = next((label for label in labels if label in app), "")
            if not subject and (app in DETAIL_LABELS.values() or app in BASE_LABELS.values()
                                or any(app == name for _, name in LOCAL_APP_TOPICS.values())):
                subject = app
        else:
            subject = labels[(seed // 3) % len(labels)] if labels else ""
    if subject:
        # Reuse the public activity questions already used on both surfaces.
        # Leave the rest for the decoder. A user-provided app label or private
        # chat excerpt never becomes part of this prefix.
        from jimi_personalization import _ACTIVITY_QUESTIONS
        activity = next((rows for (_, name), rows in _ACTIVITY_QUESTIONS.items() if name == subject), ())
        if activity:
            question = activity[seed % len(activity)][1]
            start = re.match(r"^.{1,24}?(怎么|怎样|哪些|哪几|什么|应该先)", question)
            if start and len(start[0].encode("utf-8")) <= 96:
                return start[0]
        return (f"{subject}里有哪些值得", f"想了解{subject}，可以从哪些", f"{subject}有哪些不同的")[seed % 3]
    # An unrelated earlier interest must not drown out a new subject the ranker
    # does not yet know. Leave its identification to the decoder in that case.
    return ("我可以怎么", "有哪些", "怎样")[seed % 3]


def _acceptable(text: object, snapshot: _Snapshot) -> str:
    # 原生返回还要检查语句是否完整、是否复述私人内容以及是否有上下文依据。
    # 拒绝时返回空串，由调用方决定继续生成还是沿用已排好的候选。
    if not isinstance(text, str):
        return ""
    first = re.match(r"^\s*[“\"]?([^\r\n<>？?。！!]+)([？?。\r\n]|$)", text)
    if not first:
        return ""
    body, stop = first.group(1).strip(), first.group(2)
    if (body.endswith(("哪些", "值得", "哪些不同的", "怎么", "如何", "的", "可以从", "可以"))
            or stop not in {"？", "?"} and not re.search(r"怎么|如何|为什么|哪些|哪种|有什么|什么|吗$|呢$", body)):
        return ""
    value = body + "？"
    # Do not display someone's own recent sentence verbatim as a suggested
    # question. Short topic names still work as anchors for new questions.
    comparable = re.sub(r"[^\w]", "", body).casefold()
    for who, text in snapshot[2]:
        if who in _AUTHORED:
            original = re.sub(r"[^\w]", "", text).casefold()
            if len(original) >= 8 and original in comparable and (text not in snapshot[3] or original == comparable):
                return ""
    names = snapshot[3]
    check_body = body
    for name in names:
        if name:
            check_body = check_body.replace(name, "")
    if re.search(r"[:：；;]|[，,].*[，,].*[，,]|(.)\1{3}", check_body):
        return ""
    clauses = re.split(r"[，,]", body)
    interrogative = r"怎么|怎样|如何|为什么|哪|什么|多久|多少|能否|能不能|是否|吗|呢"
    if len(clauses) > 1 and re.search(interrogative, "，".join(clauses[:-1])) and not re.search(interrogative, clauses[-1]):
        return ""
    if (not 5 <= len(value) <= 62 or not re.fullmatch(r"[^\r\n<>？?。！!]+[?？]", value)
            or _PRIVATE.search(value) or re.search(r"用户|线索|本人发言|作为AI|问题[：:]|你刚|你最近|\ufffd|"
                 r"(?:有哪些|有什么)(?:不同的)?(?:选项|东西|想法)(?:呢|吗)?[？?]|(?:怎么|哪些)(?:怎么|如何|有哪些)", value)):
        return ""
    mode = _direction(snapshot)
    if mode == "break":
        return value if _ACTIVITY.search(value) and not _GAME.search(value) else ""
    if mode == "gank":
        return value if _WARDS.search(value) and re.search("抓|打野|视野|动向|防蹲|反蹲|撤退", value) else ""
    if mode == "music":
        return value if re.search("歌|音乐|曲", value) and "通勤" in value else ""
    _, _, clues, topics = snapshot
    if re.search("输掉|赢了|连败|连胜|心情不好", value) and not any(
            re.search("输掉|赢了|连败|连胜|心情不好", t) for s, t in clues if s != "使用过"):
        return ""
    if clues:
        latest = clues[-1]
        for pattern, starts, vocabulary in _QUESTION_STARTS:
            if not re.search(pattern, latest[1]):
                continue
            for start in starts:
                if body.startswith(start):
                    # Check what the decoder added. Testing the public prefix
                    # alone would even accept a question about boats for astronomy.
                    tail = body[len(start):]
                    return value if len(tail) <= 18 and re.search(vocabulary, tail) else ""
            if re.search(pattern, value):
                return value
        # An unrelated standing interest can't justify a question when a more
        # recent, explicit subject is available.
        if latest[0] in {"主动搜索", "本人提问", "本人发言"}:
            return value if _grounded(value, (latest,), ()) else ""
    return value if _grounded(value, clues, topics) else ""


def _grounded(value: str, clues: Sequence[tuple[str, str]], topics: Sequence[str]) -> bool:
    # 允许公开主题、明确对象名或足够的词语重合。常见疑问词不能作为匹配依据。
    if any(topic and re.search(_TOPIC_TERMS.get(topic, re.escape(topic)), value, re.I) for topic in topics):
        return True
    for source, clue in clues:
        if source in {"使用过", "主动看的番剧", "打开的功能"} and clue in value:
            return True
        words = _FILLER.sub(" ", clue)
        if any(w.casefold() in value.casefold() for w in re.findall(r"[A-Za-z][A-Za-z0-9+#.-]{2,}", words)):
            return True
        pairs = set(re.findall(r"(?=([\u3400-\u9fff]{2}))", words))
        if sum(pair in value for pair in pairs) >= 2:
            return True
    return False


_BACKUPS = {
    "break": ("想换换脑子，有什么十分钟就能做的轻松活动？", "休息一会儿，可以听点什么放松一下？"),
    "gank": ("对面打野老来抓，我怎么看小地图提前发现？", "对线时有哪些信号提醒我要防抓？"),
    "music": ("明早通勤想换几首歌，有什么推荐？", "通勤路上适合听哪些节奏轻快的歌？"),
}


def _focus_choices(root: Path | None, snapshot: _Snapshot, choices: tuple[str, ...]) -> tuple[str, ...]:
    """A clear latest question has more weight than an older app/category match."""
    if len(choices) < 2 or _direction(snapshot):
        return choices
    from jimi_personalization_model import score_texts
    latest = next((text for who, text in reversed(snapshot[2]) if who in {"主动搜索", "本人提问", "本人发言"}), "")
    if len(latest) < 4:
        return choices
    scores = score_texts(root, latest, choices)
    if not scores:
        return choices
    best = max(scores.values())
    if best < .65:
        return choices
    return tuple(text for text in sorted(choices, key=lambda item: scores.get(item, -1), reverse=True)
                 if scores.get(text, -1) >= best - .07)


def _keeps_detail(root: Path | None, snapshot: _Snapshot, generated: str, candidate: str) -> bool:
    # 比较改写前后与最近本人表达的关联。语义评分不可用时不据此淘汰生成结果。
    if not candidate or generated == candidate or _direction(snapshot):
        return True
    latest = next((text for who, text in reversed(snapshot[2]) if who in {"主动搜索", "本人提问", "本人发言"}), "")
    if len(latest) < 4:
        return True
    from jimi_personalization_model import score_texts
    scores = score_texts(root, latest, (generated, candidate))
    return not scores or scores.get(generated, 0) >= scores.get(candidate, 0) - .055


_DISCOVERY_SUBJECTS = ("摄影", "建筑", "天文", "美食", "音乐", "动画", "城市漫步", "自然科学", "电影", "文学")
_ANGLES = ("从哪里开始了解", "比较两种不同的做法", "找一个可以亲自尝试的具体例子",
           "了解背后的原因", "找一个很容易忽略的细节", "想一条自然的后续提问")


def _rephrased(question: str, previous: Sequence[str]) -> bool:
    # The decoder can change a particle or punctuation while repeating a card.
    # Only compare the few locally kept questions, never the account's raw history.
    normalized = re.sub(r"[^\w]", "", question.casefold())
    for text in previous:
        other = re.sub(r"[^\w]", "", text.casefold())
        if SequenceMatcher(None, normalized, other, autojunk=False).ratio() >= .84:
            return True
    return False


def _fresh_choices(snapshot: _Snapshot, ranked: tuple[str, ...], backups: tuple[str, ...],
                   shown: tuple[str, ...]) -> tuple[str, ...]:
    """只用进入页面时冻结的曝光记录。新问题刚显示时，不能立即被自己的曝光淘汰。"""
    from jimi_personalization import _fingerprint

    choices = backups or tuple(text for text in ranked if 2 <= len(text) <= 70
                               and _grounded(text, snapshot[2], snapshot[3]))
    fresh = tuple(text for text in choices if _fingerprint(text) not in shown)
    if fresh:
        return fresh[:3]
    if backups:
        return ()  # 同场景的预备问题都展示过了，仍然可以生成新问题。
    if len(choices) > 1:
        choices = tuple(sorted(choices, key=lambda text: shown.index(_fingerprint(text)), reverse=True)[:-1])
    return choices[:3]


def _turn_snapshot(snapshot: _Snapshot, slot: int, seed: int) -> _Snapshot:
    area, visit, clues, topics = snapshot
    if not clues and not topics:
        # 冷启动的公开探索话题只用于本轮提示，不能记到用户画像。
        subject = _DISCOVERY_SUBJECTS[seed % len(_DISCOVERY_SUBJECTS)]
        return area, visit, (), (subject,)
    if slot and len(topics) > 1 and _direction(snapshot) != "break":
        # 第一行优先最近行为。其余行让给其他题材，用户想休息时则不引回旧话题。
        return area, visit, (), (topics[slot % len(topics)],)
    return snapshot


@dataclass(slots=True, repr=False)
class _Generation:
    """一次本机推理。快照包括短期私人上下文，不能写日志、持久化或跨账号复用。"""
    ui: MobileUI
    profile: _Profile
    state: Questions
    snapshot: _Snapshot
    topics: tuple[str, ...]
    choices: tuple[str, ...]
    redraw: _Redraw
    count: int
    seed: int

    def current(self) -> bool:
        # 每次异步返回后确认账号、授权、页面和输入线索仍一致，过期推理直接丢弃。
        from jimi_personalization import _attached, model_enabled

        area = self.snapshot[0]
        return (_attached(self.ui, self.profile) and self.profile.questions is self.state
                and model_enabled(self.ui) and _visible(self.ui, area)
                and self.state.wanted_snapshot == self.snapshot and self.state.attempted.get(area) == self.snapshot
                and _snapshot(self.ui, self.profile, area, self.topics) == self.snapshot)

    async def _request(self, bridge: UpdateNative, turn: _Snapshot, slot: int,
                       seed: int, previous: tuple[str, ...]) -> tuple[object, str] | None:
        """None 表示整次任务失效；空文本仍允许继续下一次解码。"""
        prompt = prompt_for(turn, previous) + "\n提问角度：" + _ANGLES[seed % len(_ANGLES)]
        prefix = prefix_for(turn, seed)
        # 搜索首条同时让模型挑选已有候选，其他位置仅生成文字。
        if not (self.choices and slot == 0 and turn[0] == "search"):
            text = await bridge.generate_local_question(WEIGHTS, prompt, seed, prefix)
            return text, ""
        finalists = await asyncio.to_thread(_focus_choices, self.ui.store.root, self.snapshot, self.choices)
        if not self.current():
            return None
        reply = await bridge.rank_local_question(WEIGHTS, prompt, list(finalists), seed, prefix)
        if not isinstance(reply, dict):
            return None
        index = reply.get("choice")
        chosen = finalists[index] if type(index) is int and 0 <= index < len(finalists) else finalists[0]
        return reply.get("text"), chosen

    async def _decode(self, bridge: UpdateNative) -> None:
        # 同一任务依序生成，每条都和本轮已通过的问句去重。首条可提前展示。
        from jimi_personalization import _fingerprint

        area = self.snapshot[0]
        previous = self.state.previous.get(area, ())
        accepted: list[str] = []
        chosen = ""
        empty_decodes = 0
        for slot in range(max(1, min(self.count, 3))):
            if not self.current():
                return
            seed = (self.seed + slot) % 2147483647
            turn = _turn_snapshot(self.snapshot, slot, seed)
            history = (*previous, *accepted)
            response = await self._request(bridge, turn, slot, seed, history)
            if response is None or not self.current():
                return
            text, fallback = response
            chosen = fallback or chosen
            if not text and not chosen:
                empty_decodes += 1
                if empty_decodes >= 2:
                    break
                continue
            answer = _acceptable(text, turn)
            if answer and chosen:
                keep = await asyncio.to_thread(_keeps_detail, self.ui.store.root, turn, answer, chosen)
                if not self.current():
                    return
                if not keep:
                    continue
            if not answer or _fingerprint(answer) in self.profile.shown.get(area, ()) or _rephrased(answer, history):
                continue
            accepted.append(answer)
            self.state.slates[area] = (self.snapshot, tuple(accepted))
            self.state.results[area] = (self.snapshot, accepted[0])
            if slot == 0 and self.count > 1:
                self.redraw(self.ui, area)
        if not accepted and chosen:
            self.state.results[area] = (self.snapshot, chosen)

    async def generate(self) -> None:
        # 结束时若另一个页面已发起请求，根据最新目标重绘，让它有机会接手下一轮。
        from jimi_personalization import _attached

        area = self.snapshot[0]
        try:
            await asyncio.sleep(.20)  # 快速划过页面时不启动模型。
            if self.current():
                await self._decode(self.ui._app_icon_service())
        except (AttributeError, OSError, ValueError, RuntimeError, TimeoutError):
            pass  # 缺少桥接能力或内存紧张时，继续使用已排好的候选项。
        finally:
            self.state.working = False
            if self.state.wanted_snapshot != self.snapshot and self.state.attempted.get(area) == self.snapshot:
                self.state.attempted.pop(area, None)
            if (_attached(self.ui, self.profile) and self.profile.questions is self.state
                    and _visible(self.ui, self.state.wanted)):
                self.redraw(self.ui, self.state.wanted)


def recommendation(ui: MobileUI, profile: _Profile, area: _Area, topics: tuple[str, ...],
                   redraw: _Redraw, *, ranked: tuple[str, ...] = (), count: int = 1) -> str:
    # 仅用于 jimi_personalization 的回退生成路径。手机上已有 Session 时，
    # 推荐来自 jimi_reco/ideas.py 和 offers.py，不会同时启动这里的本地模型。
    from jimi_personalization import model_enabled

    if not model_enabled(ui) or not _visible(ui, area) or not getattr(ui.store, "root", None):
        return ""
    state = profile.questions
    snapshot = _snapshot(ui, profile, area, topics)
    state.wanted = area
    state.wanted_snapshot = snapshot
    # 异步语义打分改变了暂定词序，不等于用户开始了新的操作。已有结果直接复用。
    ready = state.results.get(area)
    start = state.attempted.get(area) != snapshot and not state.working
    if ready and ready[0] != snapshot:
        state.results.pop(area, None)
        state.slates.pop(area, None)
    elif ready and not start:
        return ready[1]
    backups = _BACKUPS.get(_direction(snapshot), ())
    if not start and not backups:
        return ""
    choices = _fresh_choices(snapshot, ranked, backups, profile.visit_history.get(area, ()))
    if start:
        state.working = True
        state.attempted[area] = snapshot
        job = _Generation(ui, profile, state, snapshot, topics, choices, redraw, count, secrets.randbelow(2147483647))
        ui.page.run_task(job.generate)
        # 已发出第一句就切页，中断后重返同页时，先保留用户已经看到的句子。
        ready = state.results.get(area)
        if ready and ready[0] == snapshot:
            return ready[1]
    if backups and choices:
        return choices[snapshot[1] % len(choices)]
    return ""
