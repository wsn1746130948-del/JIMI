"""Generate one grounded suggestion at a time on this phone. Context lives in RAM only."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import re
import secrets
import time

from jimi_interest_catalog import BASE_LABELS, DETAIL_LABELS, LOCAL_APP_TOPICS

WEIGHTS = "models/minimind2/Q4-MiniMind2.gguf"
WEIGHT_BYTES = 63656672
WEIGHT_SHA = "e0e4592d6015327dbf1a71b8572284becd59e03344a3a4bc1365932ad7efa22e"
_SOURCE_NAMES = {"chat": "本人发言", "assistant": "本人提问", "search": "主动搜索", "anime": "主动看的番剧",
                 "post": "主动互动的公开内容", "feature": "打开的功能"}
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


def verify_weights(stream):
    if hashlib.file_digest(stream, "sha256").hexdigest() != WEIGHT_SHA:
        raise ValueError("MiniMind2 权重校验失败")


@dataclass
class Questions:
    observations: list = field(default_factory=list)
    recent_apps: tuple = ()
    visits: dict = field(default_factory=dict)
    results: dict = field(default_factory=dict)
    slates: dict = field(default_factory=dict)
    attempted: dict = field(default_factory=dict)
    previous: dict = field(default_factory=dict)
    working: bool = False
    wanted: str = ""
    wanted_snapshot: tuple = ()
    next_refresh: float = 0


def note(profile, source, text, stamp=None):
    if source not in _SOURCE_NAMES or not isinstance(text, str):
        return
    now = time.time()
    stamp = now if stamp is None else stamp
    if not now - 3 * 3600 <= stamp <= now or stamp * 1000 <= profile.cleared_through:
        return
    if _PRIVATE.search(text) or re.search(r"[<>\x00-\x08]", text):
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


def note_recent_apps(profile, values):
    now = int(time.time() * 1000)
    labels = {**BASE_LABELS, **DETAIL_LABELS, **{k: v[1] for k, v in LOCAL_APP_TOPICS.items()}}
    rows = sorted(((t / 1000, labels[k]) for k, t in values.items()
                   if k in labels and type(t) is int and max(profile.cleared_through, now - 1800000) < t <= now),
                  reverse=True) if isinstance(values, dict) else []
    recent = tuple(rows[:3])
    changed = recent != profile.questions.recent_apps
    profile.questions.recent_apps = recent
    return changed


def note_messages(profile, identity, messages, floor):
    uid, kind, target, phone = identity
    if not uid or kind not in {"friend", "group"} or not target or not phone:
        return
    for m in messages:
        if not isinstance(m, dict) or str(m.get("sender")) != str(phone) or m.get("type") != "text":
            continue
        if any(m.get(key) for key in ("share_data", "forwarded", "quoted_message", "reply_to")):
            continue
        stamp = m.get("created_at")
        if type(stamp) is int and stamp > floor and re.fullmatch("[0-9a-f]{32}", str(m.get("id", ""))):
            note(profile, "chat", m.get("msg"), stamp / 1000)


def restore_questions(profile, history, owner, floor, *, allow_chat):
    """Old unscoped histories and turns without a reliable creation time stay out."""
    if not owner:
        return
    for row in history[:48]:
        if not isinstance(row, dict) or row.get("profile_owner") != owner:
            continue
        kind = row.get("type")
        if kind == "ai":
            if not allow_chat or row.get("profile_shared_first") or row.get("profile_suggested_first"):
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


def forget(profile, sources=None):
    state = profile.questions
    if sources is None:
        profile.questions = Questions()
        return
    state.observations = [row for row in state.observations if row[1] not in sources]
    if "apps" in sources:
        state.recent_apps = ()
    state.results.clear()
    state.slates.clear()
    state.attempted.clear()
    state.previous.clear()
    state.visits.clear()


def _visible(ui, area):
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


def _snapshot(ui, profile, area, topics):
    from jimi_personalization import installed_ready, source_consent, usage_decision
    now = time.time()
    state = profile.questions
    state.observations = [row for row in state.observations if now - 10800 < row[0] <= now]
    rows = [(t, _SOURCE_NAMES[source], text) for t, source, text in state.observations
            if (source not in ("chat", "assistant") or source_consent(ui, "chat"))
            and (source != "anime" or ui.feature_enabled("oxygen_anime"))]
    if (installed_ready(ui) and profile.installed_access in {"granted", "not_required"}
            and usage_decision(ui) and profile.usage_access == "granted"):
        rows.extend((t, "使用过", text) for t, text in state.recent_apps if now - 1800 < t <= now)
    phrases = tuple((who, text) for _, who, text in sorted(rows)[-5:])
    return area, state.visits.get(area, 0), phrases, tuple(topics[:4])


def _direction(snapshot):
    _, _, clues, _ = snapshot
    for who, text in reversed(clues):
        if who in {"使用过", "主动互动的公开内容", "主动看的番剧", "打开的功能"}:
            if who != "使用过":
                break
            continue
        if _BREAK.search(text):
            return "break"
        if _GANK.search(text):
            return "gank"
        if _MUSIC.search(text):
            return "music"
        # A more recent explicit interest takes priority over earlier specific tasks.
        break
    return ""


def excluded_categories(profile):
    """A recent explicit wish to stop playing overrides game cards throughout this suggestion slate."""
    now = time.time()
    recent = [(_SOURCE_NAMES[s], text) for t, s, text in profile.questions.observations if now - 1800 <= t <= now]
    return {"games"} if _direction(("", 0, recent, ())) == "break" else set()


def prompt_for(snapshot, previous):
    area, _, clues, topics = snapshot
    interests = "、".join(topic[:24] for topic in topics)
    lines = [f"{who}：{text[:48]}" for who, text in clues]
    mode = "写一句我此刻想搜的问题" if area == "search" else "写一句我现在可能想问助手的问题"
    priority = {"break": "我想暂时放下游戏，换一种轻松的活动。",
                "gank": "我想知道怎样提前发现对面打野来抓。",
                "music": "我想给通勤挑歌。"}.get(_direction(snapshot), "")
    return (f"{mode}。用自然的中文，只写一个问句，不回答。\n"
            + ("平时关注：" + interests + "\n" if interests else "")
            + ("近期线索，从早到晚：\n" + "\n".join(lines) + "\n" if lines else "")
            + (priority + "\n" if priority else "") + "本人最新的想法优先。不要猜测输赢、身份或情绪。"
            + ("换个问法，避开：" + "；".join(text[:26] for text in previous[-2:]) if previous else ""))


def prefix_for(snapshot, seed):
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
    # Topics come from JIMI's existing ranker (public interests, catalogue titles
    # and named tools). Never insert a user's private message or search text.
    labels = [label for label in topics if label and len(label.encode("utf-8")) <= 48
              and not _PRIVATE.search(label) and re.fullmatch(r"[\w ·:：!！-]+", label)]
    latest = next((text for who, text in reversed(clues) if who != "使用过"), "")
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
            subject = labels[(seed // 3) % min(2, len(labels))] if labels else ""
    if subject:
        return (f"{subject}里有哪些值得", f"想了解{subject}，可以从哪些", f"{subject}有哪些不同的")[seed % 3]
    # An unrelated earlier interest must not drown out a new subject the ranker
    # does not yet know. Leave its identification to the decoder in that case.
    return ("我可以怎么", "有哪些", "怎样")[seed % 3]


def _acceptable(text, snapshot):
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
    if (not 5 <= len(value) <= 62 or not re.fullmatch(r"[^\r\n<>？?。！!]+[?？]", value)
            or _PRIVATE.search(value) or re.search(r"用户|线索|本人发言|作为AI|问题[：:]|你刚|你最近", value)):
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
    return value.replace("?", "？") if _grounded(value, clues, topics) else ""


def _grounded(value, clues, topics):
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


def _focus_choices(root, snapshot, choices):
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


def _keeps_detail(root, snapshot, generated, candidate):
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


def recommendation(ui, profile, area, topics, redraw, *, ranked=(), count=1):
    from jimi_personalization import _attached, _fingerprint, model_enabled
    if not model_enabled(ui) or not _visible(ui, area) or not getattr(ui.store, "root", None):
        return ""
    state = profile.questions
    snapshot = _snapshot(ui, profile, area, topics)
    state.wanted = area
    state.wanted_snapshot = snapshot
    backups = _BACKUPS.get(_direction(snapshot), ())
    choices = backups or tuple(text for text in ranked if 2 <= len(text) <= 70 and _grounded(text, snapshot[2], snapshot[3]))
    # Freeze the exposure history at entry. Using the live history here would
    # invalidate a result the instant it was painted and restart inference.
    shown = profile.visit_history.get(area, ())
    fresh = tuple(text for text in choices if _fingerprint(text) not in shown)
    if fresh:
        choices = fresh
    elif len(choices) > 1:
        choices = tuple(sorted(choices, key=lambda text: shown.index(_fingerprint(text)), reverse=True)[:-1])
    choices = choices[:3]
    # Semantic ranking finishes asynchronously. A different selection/order of
    # provisional rows is not a new user action and must not discard a decoded slate.
    attempt = snapshot
    ready = state.results.get(area)
    if ready and ready[0] != attempt:
        state.results.pop(area, None)
        state.slates.pop(area, None)
    if state.attempted.get(area) != attempt and not state.working:
        state.working = True
        state.attempted[area] = attempt
        seed = secrets.randbelow(2147483647)

        async def generate():
            def current():
                return (_attached(ui, profile) and profile.questions is state and model_enabled(ui)
                        and _visible(ui, area) and state.wanted_snapshot == snapshot and state.attempted.get(area) == attempt
                        and _snapshot(ui, profile, area, topics) == snapshot)
            try:
                await asyncio.sleep(.20)  # A quick swipe across a pane does not deserve a model load.
                if not current():
                    return
                previous = state.previous.get(area, ())
                bridge = ui._app_icon_service()
                accepted = []
                chosen = ""
                empty_decodes = 0
                for slot in range(max(1, min(count, 3))):
                    if not current():
                        return
                    turn_seed = (seed + slot) % 2147483647
                    turn = snapshot
                    if not snapshot[2] and not snapshot[3]:
                        # A new account has no personal evidence. Use a public
                        # starting subject, never claim the user is interested in it.
                        subject = _DISCOVERY_SUBJECTS[turn_seed % len(_DISCOVERY_SUBJECTS)]
                        turn = (*snapshot[:3], (subject,))
                    elif slot and not _direction(snapshot) and len(snapshot[3]) > 1:
                        # Give the other visible rows a different topic when one
                        # exists. The first row still prioritizes the newest action.
                        subject = snapshot[3][slot % len(snapshot[3])]
                        turn = (area, snapshot[1], (), (subject,))
                    prompt = prompt_for(turn, (*previous, *accepted))
                    prompt += "\n提问角度：" + _ANGLES[turn_seed % len(_ANGLES)]
                    prefix = prefix_for(turn, turn_seed)
                    if choices and slot == 0 and area == "search":
                        finalists = await asyncio.to_thread(_focus_choices, ui.store.root, snapshot, choices)
                        if not current():
                            return
                        reply = await bridge.rank_local_question(WEIGHTS, prompt, list(finalists), turn_seed, prefix)
                        if not isinstance(reply, dict):
                            return
                        index = reply.get("choice")
                        chosen = finalists[index] if type(index) is int and 0 <= index < len(finalists) else finalists[0]
                        text = reply.get("text")
                    else:
                        text = await bridge.generate_local_question(WEIGHTS, prompt, turn_seed, prefix)
                    if not current():
                        return
                    if not text and not chosen:
                        empty_decodes += 1
                        if empty_decodes >= 2:
                            break  # A second empty decode stops this visit, including on older shells.
                        continue
                    answer = _acceptable(text, turn)
                    if answer and chosen and not await asyncio.to_thread(_keeps_detail, ui.store.root, turn, answer, chosen):
                        answer = ""
                    if not current():
                        return
                    if answer and answer not in (*previous, *accepted) and _fingerprint(answer) not in profile.shown.get(area, ()):
                        accepted.append(answer)
                        state.slates[area] = (attempt, tuple(accepted))
                        state.results[area] = (attempt, accepted[0])
                        if slot == 0 and count > 1:
                            redraw(ui, area)
                if not accepted and chosen:
                    state.results[area] = (attempt, chosen)
            except (AttributeError, OSError, ValueError, RuntimeError, TimeoutError):
                pass  # The ranked slate remains usable on older shells and after memory pressure.
            finally:
                state.working = False
                if state.wanted_snapshot != attempt and state.attempted.get(area) == attempt:
                    state.attempted.pop(area, None)
                if _attached(ui, profile) and profile.questions is state and _visible(ui, state.wanted):
                    redraw(ui, state.wanted)
        ui.page.run_task(generate)
    ready = state.results.get(area)
    if ready and ready[0] == attempt:
        return ready[1]
    if backups and choices:
        return choices[snapshot[1] % len(choices)]
    return ""
