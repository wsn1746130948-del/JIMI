"""Account-scoped, on-device interests and suggestion selection for JIMI."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import math
import re
import secrets
import sqlite3
import time
from typing import TYPE_CHECKING, Literal
import jimi_local_questions as local_questions

from jimi_interest_catalog import (
    APP_TIME_SLOTS, BASE_LABELS, DETAIL_LABELS, DETAIL_PARENTS, GENRE_LABELS, LOCAL_APP_TOPICS,
    anime_details, interest_text, public_interest_summary, text_details,
)

if TYPE_CHECKING:
    from jimi_assistant_intents import IntentSignal
    from jimi_reco_mobile import Session
    from jimitalk_phone import MobileUI


_Area = Literal["assistant", "search"]
_Interest = tuple[str, str, float]  # category, public topic, strength
_Pool = dict[str, tuple[float, str, str, str]]  # text -> weight, topic, intent, category


_SETTING = "enhanced_personalization"
_CACHE = "personal_interest_profile"
_HALF_LIFE = 30 * 86400
_RECENT_LIFE = 30 * 60
_ASSISTANT_COOLDOWN = 30 * 60
_ASSISTANT_TASK_LIFE = 12 * 3600
_ASSISTANT_FEEDBACK_LIFE = 24 * 3600
_MAX_LOCAL_TITLES = 48
_MAX_DETAIL_TOPICS = 24
_MAX_SEMANTIC_PROMPTS = 48
_SOURCES = {"chat", "weather"}
_WEIGHTS = {"search": 2, "assistant": 2, "message": 1, "publish": 4,
            "like": 3, "favorite": 5, "share": 5, "watch": 4, "feature": 2}
_WORDS = {
    "anime": ("动漫", "动画", "番剧", "新番", "追番", "声优", "漫改"),
    "games": ("游戏", "电竞", "通关", "攻略", "手游", "主机"),
    "music": ("音乐", "歌单", "演唱会", "专辑", "乐队", "乐器"),
    "video": ("电影", "纪录片", "电视剧", "影视", "导演"),
    "tech": ("编程", "电脑", "手机", "开源", "软件", "科技"),
    "food": ("美食", "菜谱", "烘焙", "做饭", "餐厅"),
    "sports": ("足球", "篮球", "羽毛球", "跑步", "运动"),
    "travel": ("旅游", "旅行", "景点", "行程", "出游"),
    "study": ("学习", "考试", "复习", "课程", "笔记"),
}
_PROMPTS = {
    "anime": ("近期有哪些值得追的新番？", "高评分番剧推荐"),
    "games": ("有哪些适合和好友一起玩的游戏？", "多人联机游戏推荐"),
    "music": ("推荐一些适合放松时听的音乐。", "放松音乐推荐"),
    "video": ("推荐几部适合周末看的电影。", "周末电影推荐"),
    "tech": ("有哪些实用的开源工具？", "实用开源工具"),
    "food": ("有哪些简单的家常菜？", "简单家常菜"),
    "sports": ("新手怎么开始练跑步？", "新手跑步计划"),
    "travel": ("怎么安排一次轻松的周末旅行？", "周末旅行攻略"),
    "study": ("怎么整理一份有效的复习计划？", "学习计划"),
}
_DEFAULT = {
    "assistant": ("帮我把一个想法整理成可执行的计划。", "用简单的例子解释一个新概念。",
                  "帮我列一份周末待办。", "怎样快速读懂一部电影的镜头？",
                  "有哪些不用买器材就能开始的兴趣爱好？", "帮我设计一道有趣的推理题。"),
    "search": ("高评分番剧推荐", "实用开源工具", "周末旅行攻略", "应季家常菜",
               "入门摄影构图", "经典电影配乐", "适合周末的短篇小说"),
}
_MORE_PROMPTS = {
    "anime": ("有哪些一季就能看完的原创动画？", "一季完结的原创动画"),
    "games": ("想试试单人游戏，有哪些短流程作品值得玩？", "短流程单机游戏"),
    "music": ("想从一张专辑了解一种音乐风格，怎么选？", "入门专辑和聆听指南"),
    "video": ("哪些纪录片适合从第一集开始追？", "口碑纪录片片单"),
    "tech": ("哪些日常小事适合用脚本自动完成？", "日常自动化脚本实例"),
    "food": ("怎么用同一份食材做出两种口味？", "一菜两吃做法"),
    "sports": ("运动前怎么安排五分钟的热身？", "五分钟热身动作"),
    "travel": ("去陌生城市怎样规划一条步行路线？", "城市漫步路线规划"),
    "study": ("怎样把笔记做成记得住的练习题？", "笔记转练习题方法"),
}
_TITLE = re.compile(r"^[^\x00-\x1f\x7f<>]{1,80}$")
_APP_LABEL_PARENTS = {**{label: key for key, label in BASE_LABELS.items()},
                      **{label: DETAIL_PARENTS[key] for key, label in DETAIL_LABELS.items()},
                      **{label: parent for parent, label in LOCAL_APP_TOPICS.values()}}


@dataclass(frozen=True)
class _AssistantEvent:
    signal: IntentSignal
    source: str
    weight: int
    started_at: float
    expires_at: float


@dataclass
class _Profile:
    scope: str
    session: object
    entries: dict = field(default_factory=dict)
    # Titles outside our public allowlist are indexed only on this account's device.
    titles: dict = field(default_factory=dict)
    recent: tuple = ()
    short: dict = field(default_factory=dict)
    city: tuple = ()
    visit_city: tuple = ()
    dedup: dict = field(default_factory=dict)
    pending: list = field(default_factory=list)
    loaded: bool = False
    installed: dict = field(default_factory=dict)
    recommender: Session | None = field(default=None, repr=False)
    reco_recent: dict = field(default_factory=dict, repr=False)
    reco_since: int = 0
    installed_task: asyncio.Task | None = None
    installed_checked: float | None = None
    installed_interactive: bool = False
    installed_revision: int = 0
    installed_settings_pending: bool = False
    installed_settings_opening: bool = False
    installed_access: str = "unknown"
    usage: dict = field(default_factory=dict)
    usage_checked: float | None = None
    usage_read_at: float | None = None
    usage_retry_at: float | None = None
    usage_failures: int = 0
    usage_access: str = "unknown"
    usage_opening: bool = False
    usage_return_pending: bool = False
    app_refresh_due: float = 0.0
    model_keys: dict = field(default_factory=dict)
    model_scores: dict = field(default_factory=dict)
    model_workers: dict = field(default_factory=dict)
    # One coalescing inference worker per account. The locally derived description
    # and the usage times that contributed to it never enter the sync journal.
    portrait_result: object = None
    portrait_revision: int = 0
    portrait_applied: int = -1
    portrait_due: float = 0.0
    portrait_period: str = ""
    portrait_working: bool = False
    portrait_inputs: tuple | None = None
    shown: dict = field(default_factory=dict)
    visit_history: dict = field(default_factory=dict)
    visit_seen: dict = field(default_factory=dict)
    assistant_recent: list[_AssistantEvent] = field(default_factory=list)
    assistant_feedback: dict = field(default_factory=dict)
    assistant_impressions: dict = field(default_factory=dict)
    assistant_excluded: frozenset = frozenset()
    assistant_styles: dict = field(default_factory=dict)
    assistant_epoch: object = field(default_factory=object)
    journal: object = None
    shared: dict = field(default_factory=dict)
    shared_active: set = field(default_factory=set)
    sync_started: bool = False
    chat_scan: bool = False
    chat_backlog: bool = False
    chat_revision: int = 0
    conversation_hints: dict = field(default_factory=dict)
    conversation_read: int = 0
    conversation_redraw: int | None = None
    cleared_through: int = 0
    questions: local_questions.Questions = field(default_factory=local_questions.Questions)


def _owner(ui):
    session = getattr(ui, "session", None) or {}
    uid = str(session.get("uid") or "")
    return uid if uid.isascii() and uid.isdigit() else ""


def _settings_scope(ui):
    return f"{ui._cache_scope()}:{_owner(ui)}"


def _choice(ui):
    if not getattr(ui, "phone", None):
        return {}
    rows = ui.store.settings.get(_SETTING)
    result = rows.get(_settings_scope(ui)) if isinstance(rows, dict) else None
    return result if isinstance(result, dict) else {}


def consent(ui) -> bool | None:
    value = _choice(ui).get("enabled")
    return value if type(value) is bool else None


def basic_enabled(ui):
    return bool(getattr(ui, "phone", None) and _owner(ui)
                and _choice(ui).get("basic_enabled", True) is True)


def _write_account_settings(ui, updates):
    """These preferences can exist before the account answers the enhanced-consent prompt."""
    rows = ui.store.settings.get(_SETTING)
    if not isinstance(rows, dict):
        rows = ui.store.settings[_SETTING] = {}
    scope = _settings_scope(ui)
    previous = rows.get(scope)
    rows[scope] = {**(previous if isinstance(previous, dict) else {}), **updates}
    try:
        ui.store.save_settings()
    except OSError:
        if previous is None:
            rows.pop(scope, None)
        else:
            rows[scope] = previous
        raise


def set_account_preference(ui, key, enabled):
    if (key not in {"basic_enabled", "ai_context"} or type(enabled) is not bool
            or not getattr(ui, "phone", None) or not _owner(ui)
            or _choice(ui).get(key) is enabled):
        return
    updates = {key: enabled}
    if key == "basic_enabled" and not enabled:
        updates["basic_bookmarks"] = {}
    _write_account_settings(ui, updates)
    _reconcile(ui)


def set_basic_enabled(ui, enabled):
    if type(enabled) is bool and basic_enabled(ui) != enabled:
        set_account_preference(ui, "basic_enabled", enabled)
        _refresh_suggestion_views(ui)


def clear_basic_bookmarks(ui):
    if getattr(ui, "phone", None) and _owner(ui) and _choice(ui).get("basic_bookmarks"):
        _write_account_settings(ui, {"basic_bookmarks": {}})


def history_owner(settings, scope, kind):
    uid = str(settings.get("uid") or "")
    rows = settings.get(_SETTING)
    if kind not in {"ai", "search"} or not uid.isascii() or not uid.isdigit() or not isinstance(rows, dict):
        return ""
    permission = rows.get(f"{scope}:{uid}")
    if (isinstance(permission, dict) and permission.get("enabled") is True
            and permission.get("use_model", True) is True and (kind == "search" or permission.get("chat") is True)):
        return uid
    return ""


def detail_sync_enabled(ui):
    return consent(ui) is True and _choice(ui).get("detail_sync") is True


def set_detail_sync(ui, enabled):
    if type(enabled) is not bool or consent(ui) is not True or detail_sync_enabled(ui) is enabled:
        return
    settings = _choice(ui)
    previous = settings.copy()
    settings["detail_sync"] = enabled
    _save_choices(ui, settings, previous)
    _reconcile(ui)


def installed_decision(ui) -> bool | None:
    value = _choice(ui).get("installed_apps")
    return value if consent(ui) is True and type(value) is bool else None


def installed_ready(ui) -> bool:
    return installed_decision(ui) is True and _choice(ui).get("installed_read") is True


def _save_choices(ui, settings, previous):
    try:
        ui.store.save_settings()
    except OSError:
        settings.clear()
        settings.update(previous)
        raise


def set_installed_decision(ui, enabled: bool) -> None:
    if consent(ui) is not True or type(enabled) is not bool or installed_decision(ui) is enabled:
        return
    settings = _choice(ui)
    previous = settings.copy()
    settings["installed_apps"] = enabled
    settings.pop("installed_read", None)
    # A restored grant must not backfill app usage from the period it was off.
    if enabled and usage_decision(ui) is True:
        settings["usage_since"] = int(time.time() * 1000)
    _save_choices(ui, settings, previous)
    profile = getattr(ui, "_personal_interest", None)
    if profile is not None and _attached(ui, profile):
        local_questions.forget(profile, {"apps"})
        profile.installed.clear()
        profile.installed_revision += 1
        profile.installed_task = profile.installed_checked = None
        profile.installed_settings_pending = False
        profile.installed_access = profile.usage_access = "unknown"
        _reconcile(ui)
        profile.usage.clear()
        profile.usage_checked = profile.usage_read_at = None
        profile.usage_retry_at, profile.usage_failures = None, 0
        profile.usage_return_pending = False
        _invalidate_model(profile)
        if not enabled:
            _refresh_suggestion_views(ui)


def model_enabled(ui) -> bool:
    return consent(ui) is True and _choice(ui).get("use_model", True) is True


def set_model_enabled(ui, enabled: bool) -> None:
    if consent(ui) is not True or type(enabled) is not bool or model_enabled(ui) is enabled:
        return
    settings = _choice(ui)
    previous = settings.copy()
    settings["use_model"] = enabled
    _save_choices(ui, settings, previous)
    local = getattr(ui, "_personal_interest", None)
    if local is not None and _attached(ui, local):
        local_questions.forget(local)
        if getattr(ui, "mobile_recommendations", False) is True:
            from jimi_reco_mobile import activate
            activate(ui, local, erase=True)
        _invalidate_model(local)
        _refresh_suggestion_views(ui)


def usage_decision(ui) -> bool | None:
    """The account's in-app decision is independent of Android's system grant."""
    settings = _choice(ui)
    if settings.get("enabled") is not True:
        return None
    choice = settings.get("app_usage")
    if type(choice) is bool:
        return choice
    # Older releases set this watermark only after the person tapped the app-usage action.
    since = settings.get("usage_since")
    return True if type(since) is int and since > 0 else None


def set_usage_decision(ui, enabled: bool) -> None:
    if consent(ui) is not True or type(enabled) is not bool:
        return
    settings = _choice(ui)
    if usage_decision(ui) is enabled:
        return
    previous = settings.copy()
    settings["app_usage"] = enabled
    settings.pop("usage_interrupted", None)
    if enabled:
        settings["usage_since"] = int(time.time() * 1000)
    else:
        settings.pop("usage_since", None)
    _save_choices(ui, settings, previous)
    profile = getattr(ui, "_personal_interest", None)
    if profile is not None and _attached(ui, profile):
        local_questions.forget(profile, {"apps"})
        profile.usage_checked = profile.usage_read_at = None
        profile.usage_retry_at, profile.usage_failures = None, 0
        profile.usage_access = "unknown"
        _reconcile(ui)
        profile.usage_return_pending = False
        profile.usage.clear()
        _invalidate_model(profile)
        if not enabled:
            _refresh_suggestion_views(ui)


def set_consent(ui, enabled: bool) -> None:
    if not getattr(ui, "phone", None) or type(enabled) is not bool:
        return
    previous = _choice(ui)
    if previous.get("enabled") is enabled:
        return
    choices = ui.store.settings.get(_SETTING)
    if not isinstance(choices, dict):
        choices = ui.store.settings[_SETTING] = {}
    scope = _settings_scope(ui)
    # Only an explicit master decision applies the disclosed source defaults.
    # Opening an old installation must never widen its stored consent.
    choice = {"enabled": enabled, "detail_sync": enabled}
    for key in ("basic_enabled", "ai_context", "basic_bookmarks"):
        if key in previous:
            choice[key] = previous[key]
    for source in _SOURCES:
        if type(previous.get(source)) is bool:
            choice[source] = previous[source]
        elif enabled:
            choice[source] = True
    for key in ("use_model", "installed_apps", "app_usage"):
        if previous.get(key) is False:
            choice[key] = False
    choices[scope] = choice
    try:
        ui.store.save_settings()
    except OSError:
        choices[scope] = previous
        raise
    if not enabled and previous.get("enabled") is True:
        clear_profile(ui, clear_basic=False)
    elif enabled:
        resume(ui)
    _refresh_suggestion_views(ui)


def source_consent(ui, source):
    return (source in _SOURCES and consent(ui) is True
            and _choice(ui).get(source) is True)


def set_source_consent(ui, source, enabled):
    if source not in _SOURCES or type(enabled) is not bool or consent(ui) is not True:
        return
    settings = _choice(ui)
    previous = settings.get(source, False)
    settings[source] = enabled
    try:
        ui.store.save_settings()
    except OSError:
        settings[source] = previous
        raise
    if not enabled and source == "weather":
        profile = getattr(ui, "_personal_interest", None)
        if profile is not None:
            profile.city = profile.visit_city = ()
            _save_projection(ui, profile)
    _reconcile(ui)
    if source == "chat" and (profile := _profile(ui)) is not None:
        profile.chat_revision += 1
        if enabled:
            ui.page.run_task(_scan_chat, ui, profile)
        else:
            profile.conversation_hints.clear()
            local_questions.forget(profile, {"chat", "assistant"})
            profile.assistant_recent = [event for event in profile.assistant_recent if event.source != "chat"]
            profile.assistant_feedback.clear()
            profile.assistant_styles.clear()
            _invalidate_model(profile)
            _refresh_suggestion_views(ui)
            ui.page.run_task(_stop_chat, profile.journal)


def _reconcile(ui):
    profile = getattr(ui, "_personal_interest", None)
    if profile is not None and _attached(ui, profile):
        if not installed_ready(ui) or profile.usage_access != "granted" or usage_decision(ui) is not True:
            profile.reco_recent.clear()
            profile.reco_since = 0
        if profile.recommender is not None:
            profile.recommender.reconcile()


def _attached(ui, profile):
    return (getattr(ui, "_personal_interest", None) is profile
            and getattr(ui, "session", None) is profile.session and consent(ui) is True
            and _settings_scope(ui) == profile.scope and not getattr(ui, "_stopped", False))


def _profile(ui):
    # 手机、桌面等宿主都从这里取得当前会话的内存对象。_Profile 管理页面状态，
    # Journal 管理待同步修改，手机上的 Session 管理即时排序。这三份状态生命周期不同。
    # 新入口先确认是否允许触发 _load；单纯展示已有摘要可参考 function_recommendation_summary。
    if consent(ui) is not True or getattr(ui, "_stopped", False):
        return None
    profile = getattr(ui, "_personal_interest", None)
    if profile is None or not _attached(ui, profile):
        if getattr(profile, "recommender", None) is not None:
            from jimi_reco_mobile import detach
            detach(ui)
        profile = ui._personal_interest = _Profile(_settings_scope(ui), ui.session)
        if getattr(ui.store, "root", None) is not None:
            profile.journal = _journal(ui)
        ui.page.run_task(_load, ui, profile)
    return profile


async def _load(ui, profile):
    saved = await asyncio.to_thread(ui.store.read_cache, ui._cache_scope(), _projection_key(profile.scope),
                                    max_bytes=64 * 1024)
    floor = None
    if _attached(ui, profile) and model_enabled(ui) and profile.journal is not None:
        try:
            floor = await asyncio.to_thread(profile.journal.analysis_floor)
        except (OSError, ValueError, sqlite3.Error):
            pass
    if not _attached(ui, profile):
        return
    if floor and getattr(ui, "mobile_recommendations", False) is True:
        profile.cleared_through = max(profile.cleared_through, floor)
    values = saved.get("entries")
    titles = saved.get("titles")
    if isinstance(titles, dict):
        profile.titles = {
            key: title for key, title in list(titles.items())[-_MAX_LOCAL_TITLES:]
            if isinstance(key, str) and re.fullmatch(r"subject:[1-9][0-9]{0,9}", key)
            and isinstance(title, str) and _TITLE.fullmatch(title)
        }
    if isinstance(values, dict):
        for category, state in values.items():
            if ((category in BASE_LABELS or category in DETAIL_LABELS or category in profile.titles)
                    and type(state) is list and len(state) == 5
                    and all(type(v) in (int, float) and math.isfinite(v) for v in state)
                    and state[1] * 1000 > profile.cleared_through):
                profile.entries[category] = state
    profile.titles = {key: title for key, title in profile.titles.items() if key in profile.entries}
    city = saved.get("city")
    if (source_consent(ui, "weather") and type(city) is list and len(city) == 4
            and isinstance(city[0], str) and isinstance(city[1], str)
            and type(city[2]) is int and type(city[3]) is int
            and (not profile.cleared_through or city[3] > profile.cleared_through // 86_400_000)):
        profile.city = tuple(city)
    _restore_shown(profile, saved.get("shown"))
    if floor is not None and model_enabled(ui):
        if getattr(ui, "mobile_recommendations", False) is True:
            from jimi_reco_mobile import activate
            activate(ui, profile)
        if profile.recommender is None:
            local_questions.restore_questions(profile, getattr(ui.store, "history", ()), _owner(ui), floor,
                                              allow_chat=source_consent(ui, "chat"))
    profile.loaded = True
    pending, profile.pending = profile.pending, []
    for args in pending:
        _score(ui, profile, *args)
    if not pending and any(profile.visit_seen.values()):
        _save_projection(ui, profile)
    _refresh_suggestion_views(ui)
    _start_sync(ui, profile)
    if source_consent(ui, "chat"):
        await _refresh_conversation_hints(ui, profile, profile.chat_revision)
        await _scan_chat(ui, profile)


def _journal(ui):
    from jimi_personalization_sync import Journal

    return Journal(ui.store.root / "interest_sync.sqlite3", _settings_scope(ui))


def _projection_key(scope):
    return f"{_CACHE}:{scope.rsplit(':', 1)[1]}"


def _save_projection(ui, profile):
    ui._queue_cache(_projection_key(profile.scope), {"entries": profile.entries, "titles": profile.titles,
                                                     "city": list(profile.city), "shown": profile.shown})


def clear_profile(ui, *, rebuild=False, clear_basic=True):
    # “清空”和“从历史重建”共用这条路径。只清 UI 会在下次同步或历史扫描时复活旧标签；
    # 还要保留本地待重置标志、推进使用记录起点，并让旧会话的后台任务失去写回资格。
    if not getattr(ui, "phone", None):
        return
    if clear_basic:
        clear_basic_bookmarks(ui)
    scope = _settings_scope(ui)
    settings = _choice(ui)
    if usage_decision(ui) is True:
        # Keep the account's permission, but never summarize activity before this reset.
        previous = settings.copy()
        settings["usage_since"] = int(time.time() * 1000)
        _save_choices(ui, settings, previous)
    profile = _Profile(scope, ui.session, loaded=True) if consent(ui) is True else None
    if getattr(ui.store, "root", None) is not None:
        journal = _journal(ui)
        # Store the reset barrier before any old chat scan can race the clear.
        journal.queue_reset(rebuild)
        if profile is not None:
            profile.journal = journal
        ui.page.run_task(_flush_reset, ui, journal, ui.session, rebuild)
    if getattr(ui, "mobile_recommendations", False) is True:
        from jimi_reco_mobile import detach, activate
        detach(ui, erase=True)
    ui._personal_interest = profile
    ui._queue_cache(_projection_key(scope), {"entries": {}})
    if profile is not None:
        if getattr(ui, "mobile_recommendations", False) is True:
            activate(ui, profile, erase=True)
        _start_sync(ui, profile)


async def _flush_reset(ui, journal, session, rebuild=False):
    if not hasattr(ui, "_load_oxygen_token"):
        return
    try:
        if not await asyncio.to_thread(journal.pending_reset):
            return
        token = await ui._load_oxygen_token()
        if ui.session is not session or _settings_scope(ui) != journal.scope or not token:
            return
        await asyncio.to_thread(journal.sync, ui.api.base_url, ui.phone, token)
        profile = getattr(ui, "_personal_interest", None)
        if rebuild and profile and _attached(ui, profile) and source_consent(ui, "chat"):
            await _scan_chat(ui, profile)
    except (OSError, ValueError, sqlite3.Error):
        return  # Pending resets are retried on the next connection.


def resume(ui, *, check_permissions=False):
    if consent(ui) is True:
        if (profile := _profile(ui)) is not None:
            _start_sync(ui, profile)
            refresh_app_permissions(ui, check_permissions=check_permissions)
            _schedule_portrait(ui, profile)
    elif getattr(ui, "phone", None) and getattr(ui.store, "root", None) is not None:
        ui.page.run_task(_flush_reset, ui, _journal(ui), ui.session)


def refresh_app_permissions(ui, *, check_permissions=True):
    profile = _profile(ui)
    if profile is None or installed_decision(ui) is not True:
        return
    now = time.monotonic()
    profile.app_refresh_due = now + 3600
    stale = profile.installed_checked is None or now - profile.installed_checked >= 3600
    if profile.installed_task is None and (check_permissions or stale or profile.installed_settings_pending):
        profile.installed_settings_pending = False
        ui.page.run_task(read_installed_apps, ui, ui.session)
    _schedule_usage_read(ui, profile, force=profile.usage_return_pending or check_permissions)
    profile.usage_return_pending = False


def refresh_active_apps(ui):
    """Called on an existing foreground tick. No timer or native read per heartbeat."""
    profile = getattr(ui, "_personal_interest", None)
    if profile is None or not _attached(ui, profile):
        if (basic_enabled(ui) and local_questions._visible(ui, "assistant")
                and time.monotonic() >= getattr(ui, "_basic_suggestion_due", 0)):
            begin_suggestion_visit(ui, "assistant")
            _refresh_suggestion_views(ui, "assistant")
        return
    _schedule_portrait(ui, profile)
    now = time.monotonic()
    if profile.usage_retry_at is not None:
        if profile.usage_read_at is not None and now - profile.usage_read_at >= _USAGE_SNAPSHOT_TTL:
            _interrupt_usage(ui, profile, "unavailable")
        if now >= profile.usage_retry_at:
            _schedule_usage_read(ui, profile)
    if now >= profile.questions.next_refresh:
        profile.questions.next_refresh = now + 75
        for area in ("assistant", "search"):
            if local_questions._visible(ui, area) and (area == "assistant" or model_enabled(ui)):
                begin_suggestion_visit(ui, area)
                _refresh_suggestion_views(ui, area)
                break
    if time.monotonic() >= profile.app_refresh_due:
        if installed_decision(ui) is True:
            refresh_app_permissions(ui, check_permissions=False)


def _start_sync(ui, profile):
    if profile.journal is not None and not profile.sync_started and hasattr(ui, "_load_oxygen_token"):
        profile.sync_started = True
        ui.page.run_task(_sync_loop, ui, profile)


async def _restore_cached_ranking(ui, profile):
    worker = profile.recommender
    if worker is not None:
        snapshot = await asyncio.to_thread(profile.journal.recommendation_snapshot)
        _, _, floor, labels, _ = snapshot
    else:
        floor, labels = await asyncio.to_thread(profile.journal.cached_ranking)
    if not _attached(ui, profile):
        return
    reset = floor > profile.cleared_through
    if reset:
        # The OS still holds usage events after an account-wide reset.
        # Persist the barrier before accepting the reset, also for an
        # offline restart, and invalidate any outstanding native read.
        settings = _choice(ui)
        if usage_decision(ui) is True and _usage_floor(settings) < floor:
            previous = settings.copy()
            settings["usage_since"] = floor
            _save_choices(ui, settings, previous)
        profile.usage.clear()
        profile.reco_recent.clear()
        profile.reco_since = 0
        profile.usage_checked = profile.usage_read_at = None
        profile.usage_retry_at, profile.usage_failures = None, 0
        profile.app_refresh_due = 0
        profile.cleared_through = floor
        profile.entries = {key: value for key, value in profile.entries.items()
                           if value[1] * 1000 > floor}
        profile.titles = {key: name for key, name in profile.titles.items() if key in profile.entries}
        profile.city, profile.recent, profile.visit_city = (), (), ()
        profile.short.clear()
        profile.dedup.clear()
        profile.shown.clear()
        profile.visit_history.clear()
        profile.visit_seen.clear()
        profile.assistant_recent.clear()
        profile.conversation_hints.clear()
        local_questions.forget(profile)
        profile.assistant_feedback.clear()
        profile.assistant_impressions.clear()
        profile.assistant_excluded = frozenset()
        profile.assistant_styles.clear()
        profile.chat_revision += 1
        _save_projection(ui, profile)
    if worker is not None and worker.alive():
        worker.reconcile()
        worker.snapshot_changed(snapshot)
    shared = {label: (score, stamp / 1000) for label, score, stamp, _ in labels}
    active = {label for label, _, _, state in labels if state == "active"}
    if reset or profile.shared != shared or profile.shared_active != active:
        profile.shared = shared
        profile.shared_active = active
        if reset:
            _invalidate_model(profile)
        else:
            _mark_portrait_changed(ui, profile)
        _refresh_suggestion_views(ui)


async def _sync_loop(ui, profile):
    # 网络慢时先提供上一份本地结论。判断结果归属用 _attached，不能只比手机号，
    # 同一用户退出再登录也会有新的会话。断线重试和版本冲突由 Journal.sync 处理。
    try:
        try:
            await _restore_cached_ranking(ui, profile)
        except (OSError, ValueError, sqlite3.Error):
            pass
        while _attached(ui, profile):
            try:
                token = await ui._load_oxygen_token()
                if not _attached(ui, profile):
                    return
                if token:
                    rebuilding = await asyncio.to_thread(profile.journal.pending_rebuild)
                    await asyncio.to_thread(profile.journal.sync, ui.api.base_url, ui.phone, token)
                    if ((rebuilding or profile.chat_backlog) and not profile.chat_scan
                            and not await asyncio.to_thread(profile.journal.pending_reset)
                            and _attached(ui, profile) and source_consent(ui, "chat")):
                        profile.chat_backlog = False
                        ui.page.run_task(_scan_chat, ui, profile)
            except (OSError, ValueError, sqlite3.Error):
                pass  # Cached conclusions remain available when the server is offline.
            try:
                if not _attached(ui, profile):
                    return
                await _restore_cached_ranking(ui, profile)
                await _refresh_conversation_hints(ui, profile, profile.chat_revision)
            except (OSError, ValueError, sqlite3.Error):
                pass
            await asyncio.sleep(60)
    finally:
        profile.sync_started = False


async def _stop_chat(journal):
    if journal is not None:
        def stop():
            if journal.pending_rebuild():
                journal.queue_reset()
            journal.stop_chat()
        try:
            await asyncio.to_thread(stop)
        except (OSError, ValueError, sqlite3.Error):
            pass


def _refresh_conversation_views(ui, profile, revision):
    if (profile.chat_scan or profile.conversation_redraw != revision or revision != profile.chat_revision
            or not _attached(ui, profile) or not source_consent(ui, "chat")):
        return
    profile.conversation_redraw = None
    for area in ("search", "assistant"):
        if local_questions._visible(ui, area):
            _refresh_suggestion_views(ui, area)


async def _refresh_conversation_hints(ui, profile, revision):
    if (profile.journal is None or not _attached(ui, profile) or revision != profile.chat_revision
            or not source_consent(ui, "chat")):
        return
    profile.conversation_read += 1
    request = profile.conversation_read
    try:
        scores = await asyncio.to_thread(profile.journal.pending_conversation_scores)
    except (OSError, ValueError, sqlite3.Error):
        _refresh_conversation_views(ui, profile, revision)
        return
    if (not _attached(ui, profile) or revision != profile.chat_revision or request != profile.conversation_read
            or not source_consent(ui, "chat")):
        return
    if scores != profile.conversation_hints:
        profile.conversation_hints = scores
        profile.conversation_redraw = revision
    _refresh_conversation_views(ui, profile, revision)


def _chat_identity(ui, chat):
    return (str(ui.session.get("uid") or ui.session.get("user_id") or ""),
            str(chat.get("type") or ""), str(chat.get("id") or ""), ui.phone)


def record_chat(ui, chat, messages):
    if not messages or not source_consent(ui, "chat") or (profile := _profile(ui)) is None or profile.journal is None:
        return
    ui.page.run_task(_write_chat, ui, profile, profile.chat_revision, _chat_identity(ui, chat), messages)


async def _write_chat(ui, profile, revision, identity, messages):
    ranked = False
    try:
        for offset in range(0, len(messages), 128):
            if not _attached(ui, profile) or revision != profile.chat_revision:
                return
            chunk = messages[offset:offset + 128]
            # 同一批消息有两个消费方。先让同步日志判断能否接受这批数据，再按账号、
            # 授权与扫描代次决定是否给手机排序器或旧版问句生成器。告警只走本地提示。
            warning, accepted, floor, eligible = await asyncio.to_thread(
                _write_chat_chunk, ui, profile, revision, identity, chunk)
            ranked = ranked or eligible
            if (accepted and _attached(ui, profile) and revision == profile.chat_revision
                    and source_consent(ui, "chat") and model_enabled(ui)):
                if profile.recommender is not None:
                    await profile.recommender.submit("chat", identity[1], identity[2], chunk)
                elif local_questions.note_messages(profile, identity, chunk, floor):
                    profile.conversation_redraw = revision
            if warning and _attached(ui, profile) and source_consent(ui, "chat"):
                ui.show_snack("近期多次出现需要关注的表达。如果你正在经历困难，可以联系信任的人寻求帮助。", True)
            if not accepted:
                profile.chat_backlog = True
                return
            await asyncio.sleep(0)
    except (OSError, ValueError, sqlite3.Error):
        pass
    finally:
        if ranked and not profile.chat_scan:
            await _refresh_conversation_hints(ui, profile, revision)
        else:
            _refresh_conversation_views(ui, profile, revision)


def _write_chat_chunk(ui, profile, revision, identity, messages):
    from jimi_personalization_sync import chat_candidates

    if not _attached(ui, profile) or revision != profile.chat_revision or not source_consent(ui, "chat"):
        return False, True, 0, False
    floor = profile.journal.analysis_floor()
    candidates = chat_candidates(*identity, messages, after=floor)
    accepted, changed = profile.journal.add_chat(candidates, report_change=True)
    own = (message for message in messages if isinstance(message, dict)
           and str(message.get("sender")) == str(identity[3]))
    return profile.journal.observe_risk(own), accepted, floor, changed


async def _scan_chat(ui, profile):
    if profile.chat_scan or profile.journal is None or not hasattr(ui.store, "portrait_chat_keys"):
        return
    profile.chat_scan = True
    revision = profile.chat_revision
    cache_scope = ui._cache_scope()
    try:
        if await asyncio.to_thread(profile.journal.pending_rebuild):
            return
        after = ""
        while _attached(ui, profile) and source_consent(ui, "chat") and revision == profile.chat_revision:
            names = await asyncio.to_thread(ui.store.portrait_chat_keys, cache_scope, after)
            if not names:
                break
            for name in names:
                if not _attached(ui, profile) or revision != profile.chat_revision:
                    return
                _, kind, target = name.split(":", 2)
                cached = await asyncio.to_thread(ui.store.read_cache, cache_scope, name)
                identity = _chat_identity(ui, {"type": kind, "id": target})
                messages = cached.get("messages", ())
                if isinstance(messages, list):
                    await _write_chat(ui, profile, revision, identity, messages)
                    if profile.chat_backlog:
                        return
            after = names[-1]
        if _attached(ui, profile) and source_consent(ui, "chat"):
            rows = tuple(ui.store.history)
            for row in rows:
                if not _attached(ui, profile) or not source_consent(ui, "chat"):
                    return
                if isinstance(row, dict) and row.get("type") == "ai":
                    await _write_ai(ui, profile, profile.chat_revision, row, False)
    except (OSError, ValueError, sqlite3.Error):
        pass
    finally:
        try:
            await _refresh_conversation_hints(ui, profile, revision)
        finally:
            profile.chat_scan = False
            _refresh_conversation_views(ui, profile, revision)


def record_ai(ui, record):
    if source_consent(ui, "chat") and (profile := _profile(ui)) is not None and profile.journal is not None:
        row = dict(record)
        # LocalStore.add_history stamps its own copy. Keep the sanitised live
        # messages (attachments removed), and use only the persisted metadata.
        if not row.get("profile_owner") and row.get("id"):
            stored = next((r for r in getattr(ui.store, "history", ()) if isinstance(r, dict)
                           and r.get("type") == "ai" and r.get("id") == row["id"]), {})
            for name in ("created_at", "profile_owner", "profile_search_recorded",
                         "profile_shared_first", "profile_suggested_first"):
                if name in stored:
                    row[name] = stored[name]
        ui.page.run_task(_write_ai, ui, profile, profile.chat_revision, row, True)


async def _write_ai(ui, profile, revision, row, only_latest):
    captured = int(time.time() * 1000)
    def detect():
        if not _attached(ui, profile) or revision != profile.chat_revision or not source_consent(ui, "chat"):
            return False, False
        owner = row.get("profile_owner")
        if owner is not None and owner != _owner(ui):
            return False, False
        # Older rows have no UID stamp. The store isolates history by server
        # and phone, and deliberately never imports the old global history.
        if not only_latest and not owner and getattr(ui.store, "_history_scope", None) != ui._cache_scope():
            return False, False
        stamp = row.get("created_at")
        try:
            created = int(datetime.fromisoformat(stamp).timestamp() * 1000) if isinstance(stamp, str) else 0
        except (ValueError, OverflowError, OSError):
            return False, False
        messages = row.get("messages")
        if not isinstance(messages, list):
            return False, False
        own = profile.journal.add_ai(row.get("id"), created, messages, only_latest=only_latest,
                                     skip_first=(row.get("profile_search_recorded") is True
                                                 or row.get("profile_suggested_first") is True
                                                 or row.get("profile_shared_first") is True))
        return profile.journal.observe_risk(own), bool(own)

    try:
        warning, observed = await asyncio.to_thread(detect)
        if (profile.recommender is not None and _attached(ui, profile)
                and revision == profile.chat_revision and source_consent(ui, "chat")
                and (not only_latest or observed)):
            await profile.recommender.submit("ai", row, latest_at=captured if only_latest else None)
        if warning and _attached(ui, profile) and source_consent(ui, "chat"):
            ui.show_snack("近期多次出现需要关注的表达。如果你正在经历困难，可以联系信任的人寻求帮助。", True)
        if observed and not profile.chat_scan:
            await _refresh_conversation_hints(ui, profile, revision)
    except (OSError, ValueError, sqlite3.Error):
        pass


def _decayed(score, updated, now):
    value = score * (0.5 ** (max(0, now - updated) / _HALF_LIFE))
    return value if value >= 1 else 0


def _score(ui, profile, categories, action, now, local_title, sync_details):
    if now * 1000 <= profile.cleared_through:
        return
    if local_title:
        key, name = local_title
        profile.titles.pop(key, None)
        profile.titles[key] = name
        if len(profile.titles) > _MAX_LOCAL_TITLES:
            oldest = next(iter(profile.titles))
            del profile.titles[oldest]
            profile.entries.pop(oldest, None)
    day = int(now // 86400)
    points = _WEIGHTS[action]
    for category in categories:
        score, updated, days, last_day, observations = profile.entries.get(category, [0, now, 0, -1, 0])
        score = _decayed(score, updated, now)
        if not score:
            days, last_day, observations = 0, -1, 0
        profile.entries[category] = [min(100, score + points), now,
                                     days + (day != last_day), day, observations + 1]
    _save_projection(ui, profile)
    if profile.journal is not None:
        # One background write per action even when it identifies a work and several genres.
        allowed = tuple(key for key in categories
                        if key in BASE_LABELS or (sync_details and key in DETAIL_LABELS))
        if allowed:
            ui.page.run_task(_queue_categories, ui, profile, allowed, points, int(now * 1000))
    _mark_portrait_changed(ui, profile)


async def _queue_categories(ui, profile, categories, points, stamp):
    if not _attached(ui, profile):
        return
    try:
        allowed = tuple(key for key in categories if key in BASE_LABELS or detail_sync_enabled(ui))
        await asyncio.to_thread(profile.journal.add_categories, allowed, points, stamp)
    except (OSError, ValueError, sqlite3.Error):
        pass


def record(ui, category, action, *, reference=""):
    if category in BASE_LABELS and (profile := _profile(ui)) is not None:
        _record_labels(ui, profile, (category,), action, reference=reference)


def _record_labels(ui, profile, categories, action, *, reference="", local_title=None):
    if action not in _WEIGHTS or not categories:
        return
    now = time.time()
    if reference:
        fingerprint = hashlib.sha256(str(reference).encode("utf-8", "replace")).digest()
        key = categories[0], action, fingerprint
        if profile.dedup.get(key, 0) + 86400 > now:
            return
        profile.dedup[key] = now
        if len(profile.dedup) > 128:
            del profile.dedup[next(iter(profile.dedup))]
    args = categories, action, now, local_title, detail_sync_enabled(ui)
    if profile.loaded:
        _score(ui, profile, *args)
    elif len(profile.pending) < 32:
        profile.pending.append(args)


def text_category(text):
    text = interest_text(text)
    if not text:
        return ""
    category, matches = max(((slug, sum(word in text for word in terms))
                             for slug, terms in _WORDS.items()), key=lambda pair: pair[1])
    if matches:
        return category
    details = text_details(text)
    return DETAIL_PARENTS[details[0]] if details else ""


def record_text(ui, action, text):
    """Consume text in memory. Detailed public labels never include the original wording."""
    if consent(ui) is not True:
        return
    if action in {"assistant", "message"} and not source_consent(ui, "chat"):
        return
    if action == "feature" and getattr(ui, "mobile_recommendations", False) is True:
        from jimi_reco_mobile import feature
        feature(ui, text)
    if action == "search" and getattr(ui, "oxygen_active", False):
        from jimi_assistant_intents import text_signal

        if model_enabled(ui) and (profile := _profile(ui)) is not None:
            local_questions.note(profile, "search", text)
        _record_assistant_event(ui, text_signal(text), "search", weight=4, life=_ASSISTANT_TASK_LIFE)
    elif action in {"like", "favorite", "share"} and getattr(ui, "oxygen_active", False):
        from jimi_assistant_intents import public_interest_signal

        _record_assistant_event(ui, public_interest_signal(text), "public_post", weight=3, life=4 * 3600)
    if action in {"feature", "publish", "like", "favorite", "share", "watch"} and model_enabled(ui):
        if (profile := _profile(ui)) is not None and getattr(ui, "oxygen_active", False):
            local_questions.note(profile, "feature" if action == "feature" else "post", text)
    category = text_category(text)
    if not category or (profile := _profile(ui)) is None:
        return
    details = () if action in {"assistant", "message"} else text_details(text)
    labels = tuple(dict.fromkeys((category, *(DETAIL_PARENTS[key] for key in details), *details)))
    if action == "dwell":
        expires = time.monotonic() + _RECENT_LIFE
        profile.short.update(dict.fromkeys(labels, expires))
        _mark_portrait_changed(ui, profile)
    else:
        _record_labels(ui, profile, labels, action, reference=text[:360])


def record_weather(ui, city):
    if not source_consent(ui, "weather") or (profile := _profile(ui)) is None:
        return
    if not isinstance(city, str) or not re.fullmatch(r"[\w\u3400-\u9fff ·-]{1,32}", city):
        return
    profile.visit_city = (city, time.monotonic())
    if profile.recommender is not None:
        from jimi_reco_mobile import weather
        weather(ui, city)
    home, candidate, days, last = profile.city or ("", "", 0, -1)
    day = int(time.time() // 86400)
    if city == home:
        state = home, "", 0, day
    elif city != candidate:
        state = home, city, 1, day
    elif day <= last:
        return
    elif days < 2:
        state = home, city, days + 1, day
    else:
        state = city, "", 0, day
    profile.city = state
    _save_projection(ui, profile)


def local_city(ui):
    profile = _profile(ui) if source_consent(ui, "weather") else None
    return profile.city[0] if profile is not None and profile.city else ""


def local_discovery_city(ui):
    profile = _profile(ui) if source_consent(ui, "weather") else None
    if profile and profile.visit_city and time.monotonic() - profile.visit_city[1] < 6 * 3600:
        return profile.visit_city[0]
    return profile.city[0] if profile and profile.city else ""


def record_anime(ui, post, action="open"):
    """An explicit open informs this session. Only confirmed interactions score."""
    if (not isinstance(post, dict) or post.get("recommendation_source") == "shared_card"
            or (profile := _profile(ui)) is None):
        return
    subject, title = post.get("subject_id"), post.get("title")
    if type(subject) is not int or not 0 < subject <= 2147483647 or not isinstance(title, str):
        return
    title = title.strip()
    if not _TITLE.fullmatch(title):
        return
    if action in {"open", "watch", "share", "favorite", "like"}:
        profile.recent = (subject, title, time.monotonic())
        if model_enabled(ui):
            local_questions.note(profile, "anime", title)
        from jimi_assistant_intents import anime_signal

        life = 45 * 60 if action == "open" else 4 * 3600
        _record_assistant_event(ui, anime_signal(post, action), "anime",
                                weight=2 if action == "open" else 5, life=life)
    if action in {"watch", "share", "favorite", "like"}:
        details = anime_details(post)
        categories = ("anime", *details)
        local_title = None
        if not any(DETAIL_LABELS[key] not in GENRE_LABELS for key in details):
            key = f"subject:{subject}"
            local_title = (key, title)
            categories = (*categories, key)
        _record_labels(ui, profile, categories, action, reference=subject, local_title=local_title)


def _recent_title(profile):
    if profile.recent and time.monotonic() - profile.recent[2] < _RECENT_LIFE:
        return profile.recent[1]
    return ""


def _record_assistant_event(ui, signal, source, *, weight, life):
    """Keep only a bounded sequence of structured intent signals for this login."""
    if signal is None or (profile := _profile(ui)) is None:
        return
    now = time.monotonic()
    profile.assistant_recent = [
        event for event in profile.assistant_recent
        if event.expires_at > now and (event.signal, event.source) != (signal, source)
    ]
    profile.assistant_recent.append(_AssistantEvent(signal, source, weight, now, now + life))
    del profile.assistant_recent[:-12]


def record_assistant_question(ui, question):
    """Use only successful, user-written assistant turns and current consent."""
    if not source_consent(ui, "chat") or (profile := _profile(ui)) is None:
        return
    from jimi_assistant_intents import text_signal

    if model_enabled(ui):
        local_questions.note(profile, "assistant", question)
    _record_assistant_event(ui, text_signal(question), "chat", weight=5, life=_ASSISTANT_TASK_LIFE)


def set_ai_context(ui, enabled):
    set_account_preference(ui, "ai_context", enabled)


def ai_context_enabled(ui):
    return bool(getattr(ui, "phone", None) and _owner(ui) and _choice(ui).get("ai_context", True) is True)


def ai_preference_context(ui):
    """Read the account's current switch and allowlisted interests immediately before dispatch."""
    if not ai_context_enabled(ui):
        return ""
    names = [item["label"] for item in _public_recommendations(ui, _profile(ui))["interests"][:3]]
    return ("可选的回答偏好：" + "、".join(names) + "。仅在与当前问题直接相关时用来选例子。") if names else ""


def _public_recommendations(ui, profile):
    # AI 回答偏好和扩展的摘要共用白名单，不要把完整本机画像作为“更多信息”返回。
    # 同步与本机可能描述同一个兴趣，取较高分而非累加。扩展授权另在功能桥检查。
    scores = {}
    if profile is not None:
        now = time.time()
        scores = {key: _decayed(*profile.shared[key], now) for key in profile.shared_active
                  if key in profile.shared and (key in BASE_LABELS or key in DETAIL_LABELS)}
        for key, score, _ in _local_long_term_labels(profile, now):
            scores[key] = max(scores.get(key, 0), score)
    ranked = sorted((key for key in scores if scores[key] > 0), key=lambda key: (-scores[key], key))
    if len(ranked) < 8 and basic_enabled(ui):
        ranked.extend(basic_public_labels(ui))
    return public_interest_summary(ranked)


def function_recommendation_summary(ui):
    """Read existing recommendations without starting collection or a model job."""
    profile = getattr(ui, "_personal_interest", None)
    if profile is not None and not _attached(ui, profile):
        profile = None
    return _public_recommendations(ui, profile)


def assistant_context(ui):
    """Checkpoint whose lifetime matches the current account's permission and profile."""
    profile = getattr(ui, "_personal_interest", None)
    if profile is not None and _attached(ui, profile):
        return profile.assistant_epoch, profile.chat_revision
    return None


def assistant_intent(ui, question):
    if assistant_context(ui) is not None:
        return ui._personal_interest.assistant_styles.get(question)
    return None


def remember_assistant_choice(ui, question, intent):
    """Reinforce the chosen follow-up style without scoring its words as user input."""
    profile = getattr(ui, "_personal_interest", None)
    if (not intent or profile is None or not _attached(ui, profile)
            or profile.assistant_styles.get(question) != intent):
        return
    now = time.monotonic()
    profile.assistant_feedback = {key: value for key, value in profile.assistant_feedback.items()
                                  if now - value[1] < _ASSISTANT_FEEDBACK_LIFE}
    previous, _ = profile.assistant_feedback.get(intent, (0, now))
    profile.assistant_feedback[intent] = (min(3, previous + 1), now)


def long_term_labels(ui):
    """Long-term public labels. Device-only catalogue IDs never leave this projection."""
    profile = _profile(ui)
    if profile is None:
        return ()
    return _local_long_term_labels(profile, time.time())


def _local_long_term_labels(profile, now):
    return tuple(sorted((category, round(value), int(updated))
                        for category, (score, updated, days, _, observations) in profile.entries.items()
                        if (category in BASE_LABELS or category in DETAIL_LABELS)
                        and days >= 2 and observations >= 3 and (value := _decayed(score, updated, now)) >= 7))


def _authorized_app_scores(ui, profile):
    list_ok = installed_ready(ui) and profile.installed_access in {"granted", "not_required"}
    installed = profile.installed if list_ok else {}
    usage = profile.usage if list_ok and usage_decision(ui) and profile.usage_access == "granted" else {}
    return installed, usage


def _portrait_evidence(ui, profile):
    """Snapshot coarse and detailed signals, rechecking each Android permission."""
    from jimi_local_portrait import Evidence

    now, monotonic = time.time(), time.monotonic()
    installed, usage = _authorized_app_scores(ui, profile)
    slots = {}
    for key, weight in usage.items():
        if key.startswith("slot:"):
            part, _, topic = key[5:].partition(":")
            if part in APP_TIME_SLOTS and topic:
                slots.setdefault(topic, {})[part] = weight
    keys = (profile.entries.keys() | profile.shared.keys() | profile.short.keys()
            | installed.keys() | usage.keys() | slots.keys())
    for key in sorted(keys):
        parent, title = LOCAL_APP_TOPICS.get(key, ("", ""))
        if not title:
            title = BASE_LABELS.get(key) or DETAIL_LABELS.get(key) or profile.titles.get(key)
            parent = key if key in BASE_LABELS else DETAIL_PARENTS.get(key, "anime")
        if not title:
            continue
        local, shared = profile.entries.get(key), profile.shared.get(key)
        local_score = round(_decayed(local[0], local[1], now), 1) if local else 0
        shared_score = round(_decayed(*shared, now), 1) if shared else 0
        short = profile.short.get(key, 0) > monotonic
        app, used = installed.get(key, 0), usage.get(key, 0)
        periods = tuple(sorted(slots.get(key, {}).items()))
        if local_score or shared_score or short or app or used or periods:
            yield Evidence(slug=key, name=title, parent=parent, local_score=local_score,
                           observations=int(local[4]) if local_score else 0, days=int(local[2]) if local_score else 0,
                           shared_score=shared_score, installed=app, usage=used, short=short, periods=periods,
                           shared_stable=key in profile.shared_active)


def _detail_evidence(ui):
    profile = _profile(ui)
    if profile is None:
        return
    for row in _portrait_evidence(ui, profile):
        if row.slug in BASE_LABELS:
            continue
        # Some Android devices expose repeated foreground events but no daily
        # UsageStats. Those time buckets are evidence of actual use in their own right.
        usage = max(row.usage, max((weight for _, weight in row.periods), default=0))
        score = max(row.local_score, row.shared_score) + 2 * row.short + row.installed * 2 + usage * 5
        if score:
            yield ((row.parent, row.name), min(100, score), row)


def interest_details(ui):
    """Rank identifiable works and genres; permitted device observations are weak local evidence."""
    result = {}
    for identity, score, _ in _detail_evidence(ui):
        result[identity] = max(result.get(identity, 0), score)
    return tuple((parent, title, score) for (parent, title), score in sorted(
        result.items(), key=lambda pair: (-pair[1], pair[0])))


def detail_reasons(ui):
    """Explain signals using aggregate facts only, for this user's local settings."""
    result = {}
    for identity, _, row in _detail_evidence(ui):
        reasons = result.setdefault(identity, [])
        if row.local_score:
            reasons.append(f"本机主动互动 {row.observations} 次，涉及 {row.days} 天")
        if row.short:
            reasons.append("近期短暂浏览")
        if row.shared_score:
            reasons.append("账号已同步的兴趣")
        if row.installed:
            reasons.append("已安装相关应用")
        if row.usage or row.periods:
            reasons.append("近期使用相关应用")
    return {key: tuple(dict.fromkeys(reasons)) for key, reasons in result.items()}


def _mark_portrait_changed(ui, profile):
    profile.portrait_revision += 1
    _schedule_portrait(ui, profile)


def _can_analyze(ui, profile):
    return (profile.loaded and getattr(ui.store, "root", None) is not None
            and _attached(ui, profile) and model_enabled(ui)
            and getattr(getattr(ui, "_background_messages", None), "visible", True))


def _period_now():
    return APP_TIME_SLOTS[time.localtime().tm_hour // 6]


def _schedule_portrait(ui, profile):
    if profile.portrait_working or not _can_analyze(ui, profile):
        return
    if (profile.portrait_applied == profile.portrait_revision and profile.portrait_period == _period_now()
            and time.monotonic() < profile.portrait_due):
        return
    profile.portrait_working = True
    ui.page.run_task(_analyze_portrait, ui, profile)


async def _analyze_portrait(ui, profile):
    from jimi_local_portrait import analyze

    try:
        while _can_analyze(ui, profile):
            # Merge rapid likes, restored cache and Android callbacks into one inference.
            await asyncio.sleep(.25)
            if not _can_analyze(ui, profile):
                return
            revision = profile.portrait_revision
            period = _period_now()
            evidence = tuple(_portrait_evidence(ui, profile))
            inputs = (period, evidence)
            previous = profile.portrait_result
            if inputs == profile.portrait_inputs and previous and previous.status != "unavailable":
                result = previous
            else:
                result = await asyncio.to_thread(analyze, ui.store.root, evidence, current_period=period)
            if not _can_analyze(ui, profile):
                return
            if revision != profile.portrait_revision or period != _period_now():
                continue
            profile.portrait_result, profile.portrait_inputs = result, inputs
            profile.portrait_applied, profile.portrait_period = revision, period
            profile.portrait_due = time.monotonic() + 900
            if previous != result:
                _refresh_suggestion_views(ui)
            if revision == profile.portrait_revision:
                return
    finally:
        profile.portrait_working = False


def local_portrait(ui):
    """Local semantic portrait for this account, or None while it is unavailable/pending."""
    if not model_enabled(ui) or (profile := _profile(ui)) is None:
        return None
    _schedule_portrait(ui, profile)
    return profile.portrait_result


def record_public_bookmark(ui, post, saved):
    """Keep only public topic IDs from confirmed save operations, never the bookmarked body."""
    if type(saved) is not bool or not basic_enabled(ui) or not isinstance(post, dict):
        return
    subject = post.get("subject_id")
    kind = post.get("kind")
    if kind == "anime" and type(subject) is int and 0 < subject <= 2147483647:
        key = f"anime:{subject}"
        labels = ("anime", *anime_details(post)) if saved else ()
    elif kind in {"text", "image", "video"} and re.fullmatch(r"[1-9][0-9]{0,18}", str(post.get("id", ""))):
        key = f"post:{post['id']}"
        snippet = " ".join(value[:240] for field in ("title", "text")
                           if isinstance(value := post.get(field), str))
        details = text_details(snippet) if saved else ()
        category = text_category(snippet) if saved else ""
        labels = tuple(dict.fromkeys(label for label in
            (category, *(DETAIL_PARENTS[detail] for detail in details), *details) if label))
    else:
        return
    previous = _choice(ui).get("basic_bookmarks")
    bookmarks = dict(previous) if isinstance(previous, dict) else {}
    if labels:
        bookmarks.pop(key, None)
        bookmarks[key] = list(labels)
        if len(bookmarks) > 32:
            bookmarks = dict(list(bookmarks.items())[-32:])
    else:
        bookmarks.pop(key, None)
    if bookmarks == (previous or {}):
        return
    try:
        _write_account_settings(ui, {"basic_bookmarks": bookmarks})
    except OSError:
        return  # A completed bookmark must remain usable if preference storage is full.


def _basic_label_counts(ui):
    bookmarks = _choice(ui).get("basic_bookmarks") if basic_enabled(ui) else None
    counts = {}
    if isinstance(bookmarks, dict):
        for labels in list(bookmarks.values())[-32:]:
            if not isinstance(labels, list):
                continue
            for key in {key for key in labels[:24] if isinstance(key, str)}:
                if key in BASE_LABELS or key in DETAIL_LABELS:
                    counts[key] = counts.get(key, 0) + 1
    return counts


def basic_public_labels(ui):
    """A weak one-off bookmark can rank a card, but can't personalize an external AI request."""
    counts = _basic_label_counts(ui)
    ranked = sorted((key for key, count in counts.items() if count >= 2),
                    key=lambda key: (-counts[key], key in BASE_LABELS, key))
    return tuple(ranked[:3])


def recommendation_interests(ui: MobileUI) -> tuple[_Interest, ...]:
    """Merge observed details with a bounded model contribution for eligible content."""
    profile = getattr(ui, "_personal_interest", None)
    worker = getattr(profile, "recommender", None)
    if worker is not None and worker.alive() and worker.slates:
        return worker.interests
    observed = interest_details(ui)
    basic = _basic_label_counts(ui)
    if basic:
        scores = {(parent, name): score for parent, name, score in observed}
        for key, count in basic.items():
            item = (DETAIL_PARENTS[key], DETAIL_LABELS[key]) if key in DETAIL_LABELS else (key, BASE_LABELS[key])
            scores[item] = max(scores.get(item, 0), min(count, 5))
        observed = tuple((*item, score) for item, score in sorted(
            scores.items(), key=lambda row: (-row[1], row[0])))
    portrait = local_portrait(ui)
    if portrait is None or portrait.status != "ready":
        return observed
    scores = {(parent, name): score for parent, name, score in observed}
    # The short list of themes is for summarizing a portrait. The ranker can
    # use every scored interest in its bounded result, including quieter domains.
    for item in portrait.interests:
        if item.relevance > 0:
            key = item.parent, item.name
            scores[key] = min(100, scores.get(key, 0) + 4 * item.relevance)
    return tuple((parent, name, score) for (parent, name), score in sorted(
        scores.items(), key=lambda item: (-item[1], item[0])))


_APP_QUESTIONS = {
    "微信读书": ("想找一本周末能读完的书，微信读书上可以从哪些作品看起？", "微信读书 周末短篇书单"),
    "ibis Paint X": ("怎样用 ibis Paint X 给一张线稿上色？", "ibis Paint X 线稿上色"),
    "BandLab": ("如何用 BandLab 从一段旋律开始编曲？", "BandLab 旋律编曲入门"),
    "CapCut": ("怎样用 CapCut 让剪辑更贴合音乐节拍？", "CapCut 音乐卡点剪辑"),
    "Pydroid 3": ("想在 Pydroid 3 里写个实用小工具，有哪些点子？", "Pydroid 3 Python 小项目"),
    "多邻国": ("有哪些口语练习适合搭配多邻国的课程？", "多邻国 口语练习方法"),
    "Apple Music 古典乐": ("想在 Apple Music 古典乐听室内乐，从哪些曲目开始好？", "Apple Music 古典乐 室内乐入门"),
    "下厨房": ("下厨房上有哪些适合工作日晚餐的快手菜？", "下厨房 快手晚餐"),
    "哔哩哔哩": ("想在哔哩哔哩找制作精良的科普视频，有哪些选题值得看？", "哔哩哔哩 科普视频推荐"),
}
for _player in ("腾讯视频", "爱奇艺"):
    _APP_QUESTIONS[_player] = (f"想在{_player}找一部短剧，有什么值得看的？", f"{_player} 短剧推荐")
for _player in ("QQ音乐", "网易云音乐", "酷狗音乐"):
    _APP_QUESTIONS[_player] = (f"想在{_player}听些新风格，有哪些歌单适合入门？", f"{_player} 入门歌单推荐")


_ACTIVITY_QUESTIONS = {
    LOCAL_APP_TOPICS["app_ebook_reading"]: (
        ("discover", "想找本两三个晚上能读完的书，有什么推荐？", "适合晚上读的短篇书单"),
        ("technique", "读电子书时怎么做笔记，过一阵子还能用得上？", "电子书读书笔记方法")),
    LOCAL_APP_TOPICS["app_digital_drawing"]: (
        ("starter", "刚开始练板绘，用哪几种笔刷比较容易上手？", "板绘入门笔刷选择"),
        ("technique", "画线稿时手容易抖，有什么练线条的小练习？", "板绘线稿练习")),
    LOCAL_APP_TOPICS["app_music_creation"]: (
        ("project", "有一小段旋律，怎么给它配上和弦？", "旋律编配和弦入门"),
        ("technique", "编曲时鼓点听起来太平了，可以怎么改？", "编曲鼓点变化技巧")),
    LOCAL_APP_TOPICS["app_video_editing"]: (
        ("technique", "剪视频时怎么找到适合切镜头的音乐节拍？", "剪视频 音乐节拍切镜头"),
        ("project", "几段零散的手机素材，怎样剪成一个小故事？", "手机短片剪辑叙事")),
    LOCAL_APP_TOPICS["app_photo_editing"]: (
        ("technique", "逆光拍的照片怎么提亮人脸，还能保住天空的颜色？", "逆光照片 局部提亮"),
        ("starter", "修照片时，应该先调曝光还是先调白平衡？", "修图 曝光和白平衡的顺序")),
    LOCAL_APP_TOPICS["app_instrument_practice"]: (
        ("practice", "练一小段总跟不上节拍，怎么用节拍器慢慢提速？", "节拍器 慢练提速"),
        ("technique", "练琴时怎么听出自己是在抢拍还是拖拍？", "练琴 抢拍拖拍练习")),
    LOCAL_APP_TOPICS["app_podcasts"]: (
        ("discover", "想换个口味，有哪些单集半小时左右的中文播客？", "半小时中文播客推荐"),
        ("compare", "想听同一个话题的不同观点，可以从哪些访谈播客开始？", "中文访谈播客推荐")),
    LOCAL_APP_TOPICS["app_stargazing"]: (
        ("starter", "第一次对着星图看夜空，先找哪颗星比较容易？", "观星入门 星图辨认"),
        ("gear", "在城市里观星，用普通双筒望远镜能看到什么？", "城市观星 双筒望远镜")),
    LOCAL_APP_TOPICS["app_office_documents"]: (
        ("technique", "一份长文档怎么排标题，自动目录才不会乱？", "长文档 标题样式 自动目录"),
        ("project", "表格里的数据很多，怎样排版能让人一眼找到重点？", "表格排版 突出重点")),
}


def _detail_questions(parent: str, name: str, genre: bool) -> tuple[tuple[str, str, str], ...]:
    """A work, a genre and an app used to discover works suggest different questions."""
    if prompts := _ACTIVITY_QUESTIONS.get((parent, name)):
        return prompts
    app = _APP_QUESTIONS.get(name)
    if app and (parent, name) in LOCAL_APP_TOPICS.values():
        return (("discover", *app),
                ("technique", f"{name}有哪些容易忽略的实用功能？", f"{name} 使用技巧"))
    if parent == "music":
        return (("listen", f"想听{name}，从哪些曲目开始比较好？", f"{name} 入门歌单"),
                ("listen_for", f"听{name}时有哪些细节值得留意？", f"{name} 聆听指南"))
    if parent == "tech":
        return (("starter", f"想了解{name}，先弄懂哪几个概念？", f"{name} 入门"),
                ("project", f"能给我一个练习{name}的小项目吗？", f"{name} 实践案例"))
    if parent == "food":
        return (("recipe", f"刚学{name}，有什么容易成功的做法？", f"{name} 入门食谱"),
                ("technique", f"做{name}时有哪些常见失误可以提前避免？", f"{name} 制作技巧"))
    if parent == "sports":
        return (("practice", f"{name}入门有哪些适合自己练的基本功？", f"{name} 基础练习"),
                ("watch", f"看{name}比赛时可以关注哪些细节？", f"{name} 观赛指南"))
    if parent == "travel":
        return (("plan", f"怎样把{name}安排进两天的旅行？", f"{name} 周末行程"),
                ("gear", f"为{name}出门前要做哪些准备？", f"{name} 准备清单"))
    if parent == "study":
        return (("plan", f"能帮我安排一周的{name}练习吗？", f"{name} 学习计划"),
                ("technique", f"{name}有哪些适合自学的方法？", f"{name} 自学方法"))
    if parent == "video":
        return (("discover", f"有哪些值得慢慢看的{name}？", f"高口碑{name}"),
                ("production", f"{name}通常怎么拍？能举一个例子吗？", f"{name} 幕后制作"))
    if genre:
        return (("discover", f"有哪些值得一试的{name}？", f"高口碑{name}"),
                ("compare", f"{name}里有哪些风格差别很大的代表作？", f"{name}代表作对比"),
                ("starter", f"第一次接触{name}，从哪部作品开始比较好？", f"{name}入门作品"))
    if parent == "games":
        return (("starter", f"第一次玩《{name}》应该先了解哪些玩法？", f"{name} 新手入门"),
                ("similar", f"有哪些游戏的核心玩法和《{name}》相似？", f"和{name}玩法相近的游戏"),
                ("lore", f"不剧透地介绍一下《{name}》的世界观。", f"{name} 世界观"),
                ("challenge", f"《{name}》有哪些容易错过的小技巧？", f"{name} 实用技巧"))
    has_season = re.search(r"第[\d一二三四五六七八九十]+[季期]|season\s*\d|\s\d+$|剧场版", name, re.I)
    followup = f"{name} 后续消息" if has_season else f"{name} 第二季"
    return (("sequel", f"《{name}》还有后续吗？", followup),
            ("similar", f"有哪些和《{name}》气质相近的番剧？", f"{name} 类似番剧"),
            ("production", f"《{name}》的制作团队还做过哪些作品？", f"{name} 制作团队"),
            ("music", f"《{name}》里有哪些值得听的配乐？", f"{name} 动画原声"))


def _detail_topics(interests: tuple[_Interest, ...], recent: str, anime: bool) -> list[_Interest]:
    """先给每个领域预留一席，再按原始排名补满。候选和临时去重表都限制在预算内。"""
    representatives: dict[str, _Interest] = {}
    strongest: dict[_Interest, None] = {}
    for row in interests:
        parent, name, _ = row
        if name in (recent, BASE_LABELS.get(parent)) or (parent == "anime" and not anime):
            continue
        representatives.setdefault(parent, row)
        if len(representatives) == _MAX_DETAIL_TOPICS:
            break
        if len(strongest) < _MAX_DETAIL_TOPICS:
            strongest[row] = None
    selected = dict.fromkeys(representatives.values())
    selected.update(strongest)
    return [(parent, name, 4 + math.log1p(score)) for parent, name, score in list(selected)[:_MAX_DETAIL_TOPICS]]


@dataclass(slots=True)
class _Topics:
    details: list[_Interest]
    broad: dict[str, float]
    conversation_parents: set[str]
    recent_broad: dict[str, float] = field(default_factory=dict)


def _candidate_topics(ui: MobileUI, profile: _Profile, anime: bool, now: float) -> _Topics:
    recent = _recent_title(profile) if anime else ""
    interests = recommendation_interests(ui)
    conversation = [(DETAIL_PARENTS[key], DETAIL_LABELS[key], 6 + 2 * (1 - (now - stamp) / 86400))
                    for key, stamp in local_questions.recent_conversation_details(ui, profile, now)
                    if DETAIL_PARENTS[key] != "anime" or anime]
    topics = _Topics(
        details=conversation + _detail_topics(interests, recent, anime),
        broad={parent: score for parent, name, score in interests if name == BASE_LABELS.get(parent)},
        conversation_parents={parent for parent, _, _ in conversation},
    )
    # 近期使用可以影响本次排序，不在这里把它晋升为长期画像。
    for stamp, name in local_questions.recent_app_context(ui, profile, now):
        if parent := _APP_LABEL_PARENTS.get(name):
            strength = 5 + 3 * (1 - (now - stamp) / 1800)
            if name == BASE_LABELS[parent]:
                topics.recent_broad[parent] = strength
            else:
                topics.details.append((parent, name, strength))
    if recent:
        topics.details.insert(0, ("anime", recent, 9.5))
    return topics


def _category_scores(ui: MobileUI, profile: _Profile, topics: _Topics,
                     now: float, instant: float) -> list[tuple[str, float]]:
    installed, usage = _authorized_app_scores(ui, profile)
    conversation = profile.conversation_hints if source_consent(ui, "chat") else {}
    # 聊天已提供具体题材时，不再用同一条线索额外抬高所属大类。
    detail_parents = {parent for parent, _, _ in topics.details} - topics.conversation_parents
    categories = []
    for category in _PROMPTS:
        value = profile.entries.get(category)
        score = 0 if value is None else _decayed(value[0], value[1], now)
        if synced := profile.shared.get(category):
            score = max(score, _decayed(*synced, now))
        if category not in topics.conversation_parents and (pending := conversation.get(category)):
            score = max(score, _decayed(*pending, now))
        score += 2 if profile.short.get(category, 0) > instant else 0
        score += installed.get(category, 0) + usage.get(category, 0) * 2
        score += topics.broad.get(category, 0)
        if score or category in topics.recent_broad or category in detail_parents:
            categories.append((category, score))
    return sorted(categories, key=lambda row: -row[1])


@dataclass(slots=True)
class _CandidatePool:
    """仅在本次回退排序期间持有。相同文字保留最高分，平分时沿用先出现的来源。"""
    area: _Area
    anime: bool
    profile: _Profile
    instant: float
    rows: _Pool = field(default_factory=dict)
    context: dict[str, None] = field(default_factory=dict)

    def add(self, text: str, weight: float, topic: str, intent: str, category: str) -> None:
        if self.area == "assistant":
            hits, feedback_at = self.profile.assistant_feedback.get(intent, (0, self.instant))
            weight += .75 * hits * max(0, 1 - (self.instant - feedback_at) / _ASSISTANT_FEEDBACK_LIFE)
        existing = self.rows.get(text)
        if existing is None or existing[0] < weight:
            self.rows[text] = (weight, topic, intent, category)

    def add_intents(self, ui: MobileUI) -> None:
        from jimi_assistant_intents import intent_candidates

        events = [event for event in self.profile.assistant_recent if event.expires_at > self.instant]
        self.profile.assistant_recent = events
        for depth, event in enumerate(reversed(events[-5:])):
            if event.source == "chat" and not source_consent(ui, "chat"):
                continue
            remaining = (event.expires_at - self.instant) / (event.expires_at - event.started_at)
            for index, (question, topic, intent, category) in enumerate(intent_candidates(event.signal)):
                if category == "anime" and not self.anime:
                    continue
                self.add(question, 7 + event.weight * remaining - .55 * index - .75 * depth,
                         topic, intent, category)
                self.context[topic] = None

    def add_details(self, details: list[_Interest]) -> None:
        for parent, name, score in details:
            self.context[name] = None
            choices = _detail_questions(parent, name, name in GENRE_LABELS)
            for index, (intent, question, query) in enumerate(choices):
                self.add(query if self.area == "search" else question, score - index * .18, name, intent, parent)

    def add_category(self, category: str, score: float, recent: float) -> None:
        self.context[_WORDS[category][0]] = None
        weight = max(1.5 + math.log1p(score), recent)
        self.add(_PROMPTS[category][self.area == "search"], weight, category, "discover", category)
        self.add(_MORE_PROMPTS[category][self.area == "search"], weight - .25, category, "starter", category)

    def add_defaults(self) -> None:
        # 公开文案最后才补位，不进入模型上下文或画像。
        for index, prompt in enumerate(_DEFAULT[self.area]):
            self.add(prompt, 0, prompt, f"general{index}", prompt)
        for catalogue in (_PROMPTS, _MORE_PROMPTS):
            for category, pair in catalogue.items():
                if category != "anime" or self.anime:
                    self.add(pair[self.area == "search"], -.25, category, "explore", category)


def _candidates(ui: MobileUI, profile: _Profile, area: _Area) -> tuple[str, _Pool]:
    anime = ui.feature_enabled("oxygen_anime")
    now = time.time()
    topics = _candidate_topics(ui, profile, anime, now)
    pool = _CandidatePool(area, anime, profile, time.monotonic())
    if area == "assistant":
        pool.add_intents(ui)
    pool.add_details(topics.details)
    for category, score in _category_scores(ui, profile, topics, now, pool.instant):
        pool.add_category(category, score, topics.recent_broad.get(category, 0))
    pool.add_defaults()
    return "，".join(pool.context)[:240], pool.rows


def _fingerprint(text):
    return hashlib.blake2s(text.encode("utf-8"), digest_size=12).hexdigest()


def _restore_shown(profile, saved):
    if not isinstance(saved, dict):
        return
    for area in _DEFAULT:
        previous = saved.get(area)
        if not isinstance(previous, list):
            continue
        previous = [v for v in previous[:48] if isinstance(v, str) and re.fullmatch("[0-9a-f]{24}", v)]
        if area in profile.visit_history:
            profile.visit_history[area] = tuple(previous)
        profile.shown[area] = list(dict.fromkeys([*profile.shown.get(area, ()), *previous]))[:48]


def begin_suggestion_visit(ui: MobileUI, area: _Area) -> None:
    # “重新进入一次”与“当前页重绘一次”不同。只在前者推进访问轮次，
    # 否则键盘弹出、主题重绘和异步数据返回都可能让用户刚要点的词换掉。
    if area not in _DEFAULT:
        return
    if (profile := _profile(ui)) is None:
        if basic_enabled(ui):
            session = (_settings_scope(ui), id(ui.session))
            state = getattr(ui, "_basic_suggestion_visits", None)
            if state is None or state[0] != session:
                state = ui._basic_suggestion_visits = (session, {})
            visit = state[1].get(area)
            counter = visit[0] + 1 if visit else secrets.randbelow(1 << 30)
            previous = tuple(dict.fromkeys((*visit[2], *visit[1])))[:24] if visit else ()
            state[1][area] = (counter, previous, ())
            if area == "assistant":
                ui._basic_suggestion_due = time.monotonic() + 75
    else:
        profile.questions.visits[area] = profile.questions.visits.get(area, 0) + 1
        if profile.recommender is not None:
            profile.recommender.refresh(area)
        profile.questions.next_refresh = time.monotonic() + 75
        profile.visit_history[area] = tuple(profile.shown.get(area, ()))
        profile.visit_seen[area] = set()
        if area == "assistant":
            now = time.monotonic()
            profile.assistant_impressions = {key: expires for key, expires in profile.assistant_impressions.items()
                                             if expires > now}
            profile.assistant_excluded = frozenset(profile.assistant_impressions)


def advance_search_slate(ui: MobileUI) -> None:
    """Rank the next three placeholders without starting another decode per slide."""
    profile = _profile(ui)
    if profile is None:
        begin_suggestion_visit(ui, "search")
    else:
        if profile.recommender is not None:
            profile.recommender.refresh("search")
        profile.visit_history["search"] = tuple(profile.shown.get("search", ()))
        profile.visit_seen["search"] = set()


def remember_suggestions(ui: MobileUI, area: _Area, texts: tuple[str, ...] | list[str]) -> None:
    profile = getattr(ui, "_personal_interest", None)
    if profile is None or not _attached(ui, profile):
        basic = getattr(ui, "_basic_suggestion_visits", None)
        if basic and basic[0] == (_settings_scope(ui), id(ui.session)) and area in basic[1] and basic_enabled(ui):
            visit, previous, seen = basic[1][area]
            shown = tuple(_fingerprint(text) for text in texts if text)
            basic[1][area] = (visit, previous, tuple(dict.fromkeys((*shown, *seen)))[:24])
        return
    if profile.recommender is not None and area in _DEFAULT:
        profile.recommender.visible(area, texts)
    if area not in profile.visit_seen:
        return
    seen = profile.visit_seen[area]
    new = [_fingerprint(text) for text in texts if text]
    new = [key for key in new if key not in seen]
    if not new:
        return
    ready = profile.questions.results.get(area)
    if ready and ready[1] in texts:
        previous = profile.questions.previous.get(area, ())
        replies = profile.questions.slates.get(area)
        displayed = [text for text in replies[1] if text in texts] if replies and replies[0] == ready[0] else [ready[1]]
        profile.questions.previous[area] = tuple(dict.fromkeys((*previous, *displayed)))[-8:]
    # One visit may last hours; bound both memory and the local projection.
    seen.update(new)
    if area == "assistant":
        expires = time.monotonic() + _ASSISTANT_COOLDOWN
        profile.assistant_impressions.update(dict.fromkeys(new, expires))
        while len(profile.assistant_impressions) > 48:
            del profile.assistant_impressions[next(iter(profile.assistant_impressions))]
    profile.shown[area] = list(dict.fromkeys([*new, *profile.shown.get(area, ())]))[:48]
    if len(seen) > 48:
        profile.visit_seen[area] = set(profile.shown[area])
    if profile.loaded:
        _save_projection(ui, profile)


def _rank(pool: _Pool, model_scores: dict[str, float], previous: tuple[str, ...]) -> tuple[str, ...]:
    # Only impressions from a completed visit/rotation affect this slate.
    # Rebuilding the widget or finishing inference cannot consume a suggestion.
    age = {key: index for index, key in enumerate(previous)}
    recency = {text: age.get(_fingerprint(text)) for text in pool}
    topic_exposure = {}
    for text, index in recency.items():
        if index is not None and index < 9:
            topic = pool[text][1]
            topic_exposure[topic] = topic_exposure.get(topic, 0) + (9 - index) / 5
    # The Chinese candidates naturally have tightly clustered cosine scores.
    # Scale their relative differences, with a floor to avoid amplifying ties.
    semantic = {}
    if model_scores:
        low, high = min(model_scores.values()), max(model_scores.values())
        span, middle = max(high - low, .12), (high + low) / 2
        semantic = {text: 4 * (score - middle) / span for text, score in model_scores.items()}
    weights = {text: row[0] + semantic.get(text, 0) - topic_exposure.get(row[1], 0)
               for text, row in pool.items()}
    selected = []
    topics = []
    while weights and len(selected) < 3:
        # A single recent favourite can dominate by raw score. Reserve at least
        # one row for another interest/intent when the slate has alternatives.
        fresh = [text for text in weights if recency[text] is None]
        # Defaults can be semantically similar to almost any context. Keep
        # them for the point where the device has run out of grounded options.
        grounded = [text for text in fresh if pool[text][0] > 0]
        if grounded:
            fresh = grounded
        available = fresh or list(weights)
        eligible = [text for text in available if topics.count(pool[text][1]) < 2]
        if fresh:
            best = max(eligible or available, key=weights.get)
        else:
            best = max(eligible or available, key=lambda text: (recency[text], weights[text]))
        selected.append(best)
        del weights[best]
        _, topic, intent, category = pool[best]
        topics.append(topic)
        for text in weights:
            _, other_topic, other_intent, other_category = pool[text]
            weights[text] -= ((4 if topic == other_topic else 0) + (1.7 if intent == other_intent else 0)
                              + (1.3 if category == other_category else 0))
    return tuple(selected)


def _basic_suggestions(ui: MobileUI, area: _Area) -> tuple[str, ...]:
    # Basic suggestions reuse the public catalogue's wording; this path opens
    # neither the profile journal nor the local model or Android permission APIs.
    anime = ui.feature_enabled("oxygen_anime")
    pool: _Pool = {}
    for parent, name, score in recommendation_interests(ui):
        if parent == "anime" and not anime:
            continue
        if name == BASE_LABELS.get(parent):
            choices = (("discover", *_PROMPTS[parent]), ("starter", *_MORE_PROMPTS[parent]))
        else:
            choices = _detail_questions(parent, name, name in GENRE_LABELS)
        for index, (intent, question, query) in enumerate(choices):
            pool[query if area == "search" else question] = (
                score + (2 if name != BASE_LABELS.get(parent) else 0) - .1 * index, name, intent, parent)
    for text in _DEFAULT[area]:
        pool.setdefault(text, (0, text, text, text))
    state = getattr(ui, "_basic_suggestion_visits", None)
    if state and state[0] == (_settings_scope(ui), id(ui.session)) and area in state[1]:
        # Basic mode uses only a public catalogue and a volatile visit counter.
        public = [pair[area == "search"] for catalog in (_PROMPTS, _MORE_PROMPTS)
                  for category, pair in catalog.items() if category != "anime" or anime]
        visit, previous, _ = state[1][area]
        for index in range(3):
            text = public[(visit * 3 + index) % len(public)]
            pool.setdefault(text, (.3 - index * .05, text, text, text))
        return _rank(pool, {}, previous)
    return _rank(pool, {}, ())


def _semantic_candidates(pool: _Pool) -> tuple[str, ...]:
    """Model2Vec 每批最多 48 句，先保证不同主题都有机会，再用同主题的变体补齐。"""
    representatives: dict[str, str] = {}
    for text, (_, topic, _, _) in pool.items():
        representatives.setdefault(topic, text)
        if len(representatives) == _MAX_SEMANTIC_PROMPTS:
            return tuple(representatives.values())
    chosen = dict.fromkeys(representatives.values())
    for text in pool:
        chosen[text] = None
        if len(chosen) == _MAX_SEMANTIC_PROMPTS:
            break
    return tuple(chosen)


def _decoder_topics(profile: _Profile, area: _Area, context: str, pool: _Pool,
                    selected: tuple[str, ...]) -> tuple[str, ...]:
    # 在新一轮访问中优先尝试本轮选中的兴趣。同次访问的异步重绘复用顺序，避免反复解码。
    interests = tuple(filter(None, context.split("，")))
    selection = (profile.questions.visits.get(area, 0), interests)
    cached = profile.questions.topic_selection.get(area)
    if cached is None or cached[0] != selection:
        selected_topics = (pool[text][1] for text in selected if pool[text][1] in interests)
        cached = selection, tuple(dict.fromkeys((*selected_topics, *interests)))
        profile.questions.topic_selection[area] = cached
    return cached[1]


def _fallback_suggestions(ui: MobileUI, profile: _Profile, area: _Area) -> tuple[str, ...]:
    context, pool = _candidates(ui, profile, area)
    if excluded := local_questions.excluded_categories(profile):
        pool = {text: row for text, row in pool.items() if row[3] not in excluded}
    if area == "assistant" and profile.assistant_excluded:
        pool = {text: row for text, row in pool.items() if _fingerprint(text) not in profile.assistant_excluded}
    _schedule_usage_read(ui, profile)
    _schedule_model(ui, profile, area, context, _semantic_candidates(pool))
    selected = _rank(pool, profile.model_scores.get(area, {}), profile.visit_history.get(area, ()))
    topics = _decoder_topics(profile, area, context, pool, selected)
    generated = local_questions.recommendation(
        ui, profile, area, topics, _refresh_suggestion_views, ranked=selected, count=3 if area == "assistant" else 1)
    if area == "assistant":
        profile.assistant_styles = {text: pool[text][2] for text in selected}
    if not generated:
        return selected
    replies = profile.questions.slates.get(area)
    ready = profile.questions.results.get(area)
    matched = ready and replies and replies[0] == ready[0] and generated == ready[1]
    generated_rows = replies[1] if matched else (generated,)
    if area == "search":
        previous = profile.visit_history.get(area, ())
        generated_rows = tuple(text for text in generated_rows if _fingerprint(text) not in previous)
    if area == "assistant":
        profile.assistant_styles.update(dict.fromkeys(generated_rows, "local_followup"))
    return tuple(dict.fromkeys((*generated_rows, *selected)))[:3]


def suggestions(ui: MobileUI, area: _Area) -> tuple[str, ...]:
    """手机端只读已完成的排序批次。基础模式和未挂接 Session 的宿主走各自的独立路径。"""
    if area not in _DEFAULT or not getattr(ui, "oxygen_active", False):
        return ()
    profile = _profile(ui)
    if profile is None:
        return _basic_suggestions(ui, area) if basic_enabled(ui) else ()
    if (worker := profile.recommender) is not None and worker.alive():
        _schedule_usage_read(ui, profile)
        slate = worker.slates.get(area)
        if slate and slate.items:
            if area == "assistant":
                profile.assistant_styles = {item.text: item.intent for item in slate.items}
            return slate.texts
        # A cold engine is warming on the worker. Don't start another model
        # on the UI thread and don't flash another account's results.
        if ui.feature_enabled("oxygen_anime"):
            return _DEFAULT[area]
        return tuple(q for q in _DEFAULT[area] if "番剧" not in q)
    return _fallback_suggestions(ui, profile, area)


def _app_category_scores(values, *, usage=False):
    from jimi_interest_catalog import APP_TIME_SLOTS, LOCAL_APP_TOPICS

    checked = {}
    for key, value in values.items():
        if not isinstance(key, str) or type(value) not in (int, float) or not 0 < value <= 1:
            continue
        topic = key
        if key.startswith("slot:"):
            parts = key.split(":", 2)
            if not usage or len(parts) != 3 or parts[1] not in APP_TIME_SLOTS:
                continue
            topic = parts[2]
        if (topic in {"games", "music", "video", "tech_programming", "study_languages", "music_classical",
                      "food_home", "food_baking", "sports_football", "sports_basketball", "travel_hiking"}
                or topic in LOCAL_APP_TOPICS or DETAIL_PARENTS.get(topic) == "games"):
            checked[key] = value
    return checked


def app_access_status(ui, source):
    profile = getattr(ui, "_personal_interest", None)
    if profile is None or not _attached(ui, profile):
        return "unknown"
    return profile.installed_access if source == "installed" else profile.usage_access


def _update_access_view(ui):
    if refresh := getattr(ui, "_sync_recommendation_banner", None):
        refresh()


async def open_installed_settings(ui, expected_session):
    """A settings visit is not a grant. Re-read the device result on foreground return."""
    if ui.session is not expected_session or installed_decision(ui) is not True:
        return
    profile = _profile(ui)
    if profile is None or profile.installed_settings_opening:
        return
    revision = profile.installed_revision
    profile.installed_settings_opening = True
    profile.installed_settings_pending = True
    profile.installed_checked = None
    try:
        opened = await ui._app_icon_service().open_installed_app_settings()
    except (AttributeError, RuntimeError, OSError, ValueError):
        opened = False
    finally:
        profile.installed_settings_opening = False
    if not opened and _attached(ui, profile) and revision == profile.installed_revision:
        profile.installed_settings_pending = False
        ui.show_snack("请长按桌面的 JIMI 图标，选择「应用信息 → 权限」，查找「读取应用列表」或「获取已安装的应用」。",
                      neutral=True)


async def read_installed_apps(ui, expected_session, *, request_access=False) -> bool:
    """Read visible app categories once for concurrent callers, scoped to this grant."""
    if ui.session is not expected_session or installed_decision(ui) is not True:
        return False
    profile = _profile(ui)
    if profile is None:
        return False
    if request_access and profile.installed_task is not None and not profile.installed_interactive:
        # A silent foreground check can already be running when the user taps Allow.
        revision = profile.installed_revision
        if await asyncio.shield(profile.installed_task):
            return True
        if not _attached(ui, profile) or profile.installed_revision != revision:
            return False
    if profile.installed_task is None:
        profile.installed_interactive = request_access
        profile.installed_task = asyncio.create_task(_read_installed(ui, profile, request_access))
    return await asyncio.shield(profile.installed_task)


async def _read_installed(ui, profile, request_access):
    task = asyncio.current_task()

    def current():
        return (profile.installed_task is task and _attached(ui, profile)
                and (request_access or getattr(getattr(ui, "_background_messages", None), "visible", True))
                and installed_decision(ui) is True)

    try:
        if not current():
            return False
        bridge = ui._app_icon_service()
        status = await bridge.installed_app_access_status()
        if not current():
            return False
        requested = request_access and status in ("denied", "unavailable")
        if requested:
            status = await bridge.request_installed_app_access(consent=True)
            if not current():
                return False
        previous_status = profile.installed_access
        profile.installed_access = status
        if status not in ("granted", "not_required"):
            _reconcile(ui)
            ready = installed_ready(ui)
            if ready or profile.questions.recent_apps:
                local_questions.forget(profile, {"apps"})
            profile.installed.clear()
            profile.usage.clear()
            profile.installed_checked = profile.usage_read_at = profile.usage_checked = None
            profile.usage_retry_at, profile.usage_failures = None, 0
            _invalidate_model(profile)
            if ready:
                settings = _choice(ui)
                previous = settings.copy()
                settings.pop("installed_read", None)
                if status in ("denied", "blocked") and usage_decision(ui) is True:
                    settings["usage_interrupted"] = True
                _save_choices(ui, settings, previous)
            if ready or previous_status != status:
                _update_access_view(ui)
                _refresh_suggestion_views(ui)
            return False
        if (not request_access and installed_ready(ui) and profile.installed_checked is not None
                and time.monotonic() - profile.installed_checked < 3600):
            return True
        values = await bridge.installed_app_preferences(consent=True)
        if values is None and requested and status == "granted" and current():
            # Android can deliver the permission callback just before the host resumes.
            await asyncio.sleep(0.25)
            if current():
                values = await bridge.installed_app_preferences(consent=True)
        if not current() or not isinstance(values, dict):
            return False
        first = not installed_ready(ui)
        if first:
            settings = _choice(ui)
            previous = settings.copy()
            settings["installed_read"] = True
            _save_choices(ui, settings, previous)
        profile.installed_checked = time.monotonic()
        scores = _app_category_scores(values)
        if profile.installed != scores:
            profile.installed = scores
            _invalidate_model(profile)
            _refresh_suggestion_views(ui)
        if profile.recommender is not None:
            profile.recommender.refresh_apps()
        if first or previous_status != status:
            _update_access_view(ui)
        _schedule_usage_read(ui, profile)
        return True
    except (AttributeError, RuntimeError, OSError, ValueError):
        return False
    finally:
        if profile.installed_task is task:
            profile.installed_task = None
            profile.installed_interactive = False


_USAGE_SNAPSHOT_TTL = 2 * 3600
_USAGE_RETRY_DELAYS = (30, 120, 600, 3600)


def _schedule_usage_read(ui, profile, *, force=False):
    if (not installed_ready(ui) or usage_decision(ui) is not True
            or profile.installed_access in ("denied", "blocked", "unavailable")
            or not getattr(getattr(ui, "_background_messages", None), "visible", True)):
        return
    now = time.monotonic()
    retry_due = profile.usage_retry_at is not None and now >= profile.usage_retry_at
    if not force and not retry_due and profile.usage_checked is not None and now - profile.usage_checked < 3600:
        return
    if retry_due:
        profile.usage_retry_at = None
    profile.usage_checked = now
    ui.page.run_task(_read_app_usage, ui, profile, now)


async def _usage_status(bridge):
    try:
        return await bridge.app_usage_status()
    except (AttributeError, RuntimeError, OSError, ValueError):
        return "unavailable"


def _usage_floor(settings):
    # 授权时间按毫秒存储。这里的 0 代表缺失有效起点，调用方还要结合系统状态
    # 与清空画像的边界判断，不能据此把读取范围扩大到全部历史。
    since = settings.get("usage_since")
    return since if type(since) is int and since > 0 else 0


def _interrupt_usage(ui, profile, status):
    """Remember an observed system revocation even if the process restarts."""
    profile.usage_access = status
    _reconcile(ui)
    if profile.usage or profile.questions.recent_apps:
        local_questions.forget(profile, {"apps"})
        profile.usage.clear()
        _invalidate_model(profile)
        _refresh_suggestion_views(ui)
    profile.usage_read_at = None
    settings = _choice(ui)
    if status == "denied" and not settings.get("usage_interrupted"):
        previous = settings.copy()
        settings["usage_interrupted"] = True
        _save_choices(ui, settings, previous)


async def open_app_usage(ui, expected_session=None, force_settings=False):
    if ((expected_session is not None and ui.session is not expected_session)
            or not installed_ready(ui) or usage_decision(ui) is not True):
        return
    profile = _profile(ui)
    if profile is None or profile.usage_opening:
        return
    since = _choice(ui).get("usage_since")
    def current():
        return (_attached(ui, profile) and installed_ready(ui) and usage_decision(ui) is True
                and _choice(ui).get("usage_since") == since)

    profile.usage_opening = True
    try:
        bridge = ui._app_icon_service()
        status = await _usage_status(bridge)
        if not current():
            return
        if profile.usage_access != status:
            profile.usage_access = status
            _update_access_view(ui)
        if status != "granted":
            _interrupt_usage(ui, profile, status)
        if status == "granted" and not force_settings:
            _schedule_usage_read(ui, profile, force=True)
            return
        profile.usage_return_pending = True
        if not await bridge.open_app_usage_settings():
            raise RuntimeError
    except (AttributeError, RuntimeError, OSError, ValueError):
        profile.usage_return_pending = False
        if current():
            ui.show_snack("请打开系统设置，搜索「使用情况访问」，选择 JIMI 并授权", neutral=True)
    finally:
        profile.usage_opening = False


async def _read_app_usage(ui, profile, scheduled):
    from jimi_local_questions import note_recent_apps

    def current():
        return (_attached(ui, profile) and installed_ready(ui) and usage_decision(ui) is True
                and getattr(getattr(ui, "_background_messages", None), "visible", True)
                and profile.installed_access not in ("denied", "blocked", "unavailable")
                and profile.usage_checked == scheduled)

    def retry():
        delay = _USAGE_RETRY_DELAYS[min(profile.usage_failures, len(_USAGE_RETRY_DELAYS) - 1)]
        profile.usage_retry_at = time.monotonic() + delay
        profile.usage_failures = min(profile.usage_failures + 1, len(_USAGE_RETRY_DELAYS))

    if not current():
        return
    bridge = None
    recent_only = False
    try:
        bridge = ui._app_icon_service()
        status = await _usage_status(bridge)
        if not current():
            return
        if profile.usage_access != status:
            profile.usage_access = status
            _update_access_view(ui)
        if status != "granted":
            _interrupt_usage(ui, profile, status)
            if status == "unavailable":
                retry()
            else:
                profile.usage_retry_at, profile.usage_failures = None, 0
            return
        if profile.usage_retry_at is not None and time.monotonic() < profile.usage_retry_at:
            return  # A foreground permission recheck does not bypass read backoff.
        settings = _choice(ui)
        if settings.get("usage_interrupted") or not _usage_floor(settings):
            previous = settings.copy()
            settings.pop("usage_interrupted", None)
            settings["usage_since"] = int(time.time() * 1000)
            _save_choices(ui, settings, previous)
        since = max(profile.cleared_through, _usage_floor(settings))
        recent_only = profile.usage_read_at is not None and time.monotonic() - profile.usage_read_at < 3600
        if recent_only:
            values = await bridge.app_usage_preferences(consent=True, since_ms=since, recent_only=True)
        else:
            values = await bridge.app_usage_preferences(consent=True, since_ms=since)
        if not current():
            return
        if not isinstance(values, dict):
            raise OSError("App usage snapshot unavailable")
        profile.usage_retry_at, profile.usage_failures = None, 0
        # Recent use is session-local. Never mix timestamps into portrait scores or sync.
        now = int(time.time() * 1000)
        raw = values.get("recent", {})
        allowed = _app_category_scores({key: 1 for key in raw}) if isinstance(raw, dict) else {}
        recent = {key: raw[key] for key in allowed if type(raw[key]) is int
                  and max(since, now - 30 * 60_000) <= raw[key] <= now}
        recent_changed = note_recent_apps(profile, recent)
        profile.reco_recent, profile.reco_since = recent, since
        if recent_only:
            if profile.recommender is not None:
                profile.recommender.refresh_apps(recent, recent_only=True, since=since)
            if recent_changed:
                _refresh_suggestion_views(ui)
            return
        if current():
            profile.usage_read_at = time.monotonic()
    except (AttributeError, RuntimeError, OSError, ValueError) as exc:
        if not current():
            return
        # Permissions may have changed while Android queried its usage service.
        # The installed-list reader also checks the live grant on a cache hit.
        list_allowed = await read_installed_apps(ui, profile.session)
        if not current():
            return
        status = await _usage_status(bridge)
        if not current():
            return
        if isinstance(exc, PermissionError) and status == "granted":
            status = "denied"
        if profile.usage_access != status:
            profile.usage_access = status
            _update_access_view(ui)
        if (not list_allowed or status != "granted" or profile.usage_read_at is None
                or time.monotonic() - profile.usage_read_at >= _USAGE_SNAPSHOT_TTL):
            _interrupt_usage(ui, profile, status)
        if status == "denied":
            profile.usage_retry_at, profile.usage_failures = None, 0
        elif recent_only and list_allowed and status == "granted" and profile.usage_read_at is not None:
            # Some devices provide daily totals but always return null for events.
            # Retry at the next normal full read, instead of polling their event stream.
            profile.usage_retry_at = profile.usage_read_at + 3600
        else:
            retry()
        return
    if current() and isinstance(values, dict):
        scores = _app_category_scores(values, usage=True)
        if profile.usage != scores:
            profile.usage = scores
            _invalidate_model(profile)
            _refresh_suggestion_views(ui)
        elif recent_changed:
            _refresh_suggestion_views(ui)
        if profile.recommender is not None:
            profile.recommender.refresh_apps(recent, since=since)


def _invalidate_model(profile):
    profile.model_keys.clear()
    profile.model_scores.clear()
    # An Android source can be revoked while a worker has a copy. Drop the
    # displayed result immediately and discard the old worker's reply by revision.
    profile.portrait_revision += 1
    profile.portrait_result = profile.portrait_inputs = None
    profile.portrait_due = 0


def _refresh_suggestion_views(ui: MobileUI, area: _Area | None = None) -> None:
    if area is None:
        if (profile := getattr(ui, "_personal_interest", None)) is not None:
            _schedule_portrait(ui, profile)
    if area in (None, "search") and (search := getattr(ui, "_search_suggestions", None)) is not None:
        search.refresh_ranked()
    if area in (None, "assistant") and (assistant := getattr(ui, "_oxygen_search", None)) is not None:
        assistant.refresh_welcome()


def _schedule_model(ui: MobileUI, profile: _Profile, area: _Area,
                    context: str, candidates: tuple[str, ...]) -> None:
    if not model_enabled(ui):
        return
    from jimi_personalization_model import model_ready

    root = getattr(ui.store, "root", None)
    key = context, candidates
    if profile.model_keys.get(area) == key:
        return
    profile.model_keys[area] = key
    profile.model_scores.pop(area, None)
    if not context or root is None or area in profile.model_workers or not model_ready(root):
        return
    token = object()
    profile.model_workers[area] = token

    async def run():
        from jimi_personalization_model import score_texts

        try:
            while _attached(ui, profile) and model_enabled(ui):
                wanted = profile.model_keys.get(area)
                if not wanted or not wanted[0]:
                    return
                values = await asyncio.to_thread(score_texts, root, *wanted)
                if not _attached(ui, profile) or not model_enabled(ui):
                    return
                if profile.model_keys.get(area) != wanted:
                    continue  # Coalesce context changes while this area's worker was running.
                profile.model_scores[area] = values
                _refresh_suggestion_views(ui, area)
                if profile.model_keys.get(area) == wanted:
                    return
        finally:
            if profile.model_workers.get(area) is token:
                profile.model_workers.pop(area)

    ui.page.run_task(run)


