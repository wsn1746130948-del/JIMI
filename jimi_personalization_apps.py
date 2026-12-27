"""设备应用授权与扫描。原生返回的是本地主题分数和近期使用时间，不送入同步日志。

应用本身的授权、系统读取结果和撤权后的起算时间分别保存。账号和推荐状态仍由
jimi_personalization 管理，在操作入口按需取得，避免在导入时创建会话或加载 UI。
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
import time
from typing import TYPE_CHECKING, Protocol, TypedDict

from jimi_interest_catalog import DETAIL_PARENTS
import jimi_local_questions as local_questions

if TYPE_CHECKING:
    from jimi_personalization import _Profile
    from jimitalk_phone import MobileUI


class AccountChoices(TypedDict, total=False):
    """账号设置的已有字段，旧版可能缺值。读取时仍需执行运行时校验。"""

    enabled: bool
    basic_enabled: bool
    basic_bookmarks: dict[str, list[str]]
    ai_context: bool
    use_model: bool
    detail_sync: bool
    chat: bool
    weather: bool
    installed_apps: bool
    installed_read: bool
    app_usage: bool
    usage_since: int
    usage_interrupted: bool


class AppBridge(Protocol):
    async def open_installed_app_settings(self) -> bool: ...
    async def open_app_usage_settings(self) -> bool: ...
    async def installed_app_access_status(self) -> str: ...
    async def request_installed_app_access(self, *, consent: bool) -> str: ...
    async def installed_app_preferences(self, *, consent: bool) -> dict[str, float] | None: ...
    async def app_usage_status(self) -> str: ...
    async def app_usage_preferences(
        self, *, consent: bool, since_ms: int, recent_only: bool = False,
    ) -> dict[str, float | dict[str, int]] | None: ...


_SETTING = "enhanced_personalization"


def _owner(ui: MobileUI) -> str:
    session = getattr(ui, "session", None) or {}
    uid = str(session.get("uid") or "")
    return uid if uid.isascii() and uid.isdigit() else ""


def _settings_scope(ui: MobileUI) -> str:
    # 基础缓存已按服务端与手机号分区。附加 UID，避免同一号码重新注册后继承旧授权。
    return f"{ui._cache_scope()}:{_owner(ui)}"


def _choice(ui: MobileUI) -> AccountChoices:
    if not getattr(ui, "phone", None):
        return {}
    rows = ui.store.settings.get(_SETTING)
    result = rows.get(_settings_scope(ui)) if isinstance(rows, dict) else None
    return result if isinstance(result, dict) else {}


def _save_choices(ui: MobileUI, settings: AccountChoices, previous: AccountChoices) -> None:
    # 设置字典被账号配置持有。写盘失败要原地恢复，让手里仍有引用的界面读到旧值。
    try:
        ui.store.save_settings()
    except OSError:
        settings.clear()
        settings.update(previous)
        raise


def _attached(ui: MobileUI, profile: _Profile) -> bool:
    # 同一账号重新登录也会换会话对象。异步读取回来必须同时验证会话、画像对象和当前授权。
    from jimi_personalization import consent

    return (getattr(ui, "_personal_interest", None) is profile
            and getattr(ui, "session", None) is profile.session and consent(ui) is True
            and _settings_scope(ui) == profile.scope and not getattr(ui, "_stopped", False))


def installed_decision(ui: MobileUI) -> bool | None:
    from jimi_personalization import consent

    value = _choice(ui).get("installed_apps")
    return value if consent(ui) is True and type(value) is bool else None


def installed_ready(ui: MobileUI) -> bool:
    # 勾选同意和实际成功读取是两个阶段，后续的使用情况读取必须等第二步完成。
    return installed_decision(ui) is True and _choice(ui).get("installed_read") is True


def usage_decision(ui: MobileUI) -> bool | None:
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


def _reconcile(ui: MobileUI) -> None:
    # 先丢弃失去授权的本机会话信号，再让排序器核对其持有的副本。
    profile = getattr(ui, "_personal_interest", None)
    if profile is not None and _attached(ui, profile):
        if not installed_ready(ui) or profile.usage_access != "granted" or usage_decision(ui) is not True:
            profile.reco_recent.clear()
            profile.reco_since = 0
        if profile.recommender is not None:
            profile.recommender.reconcile()


def set_installed_decision(ui: MobileUI, enabled: bool) -> None:
    from jimi_personalization import _invalidate_model, _refresh_suggestion_views, consent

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


def _app_category_scores(values: Mapping[str, object], *, usage: bool = False) -> dict[str, float]:
    # 原生桥返回的数据先按已知主题和数值范围筛选。只有使用情况允许附带时段。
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


def app_access_status(ui: MobileUI, source: str) -> str:
    profile = getattr(ui, "_personal_interest", None)
    if profile is None or not _attached(ui, profile):
        return "unknown"
    return profile.installed_access if source == "installed" else profile.usage_access


def _update_access_view(ui: MobileUI) -> None:
    if refresh := getattr(ui, "_sync_recommendation_banner", None):
        refresh()


async def open_installed_settings(ui: MobileUI, expected_session: object) -> None:
    """A settings visit is not a grant. Re-read the device result on foreground return."""
    from jimi_personalization import _profile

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


async def read_installed_apps(ui: MobileUI, expected_session: object, *, request_access: bool = False) -> bool:
    """Read visible app categories once for concurrent callers, scoped to this grant."""
    # 页面关闭可能取消当前调用方。shield 保留其他页面正在等的同一次系统读取。
    from jimi_personalization import _profile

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


def _forget_installed(ui: MobileUI, profile: _Profile, status: str, previous_status: str) -> None:
    # 应用列表授权失效也会使依赖它的使用情况和问句缓存失效，两条入口需要一起清理。
    from jimi_personalization import _invalidate_model, _refresh_suggestion_views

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


async def _installed_values(bridge: AppBridge, requested: bool, status: str,
                            current: Callable[[], bool]) -> dict[str, float] | None:
    values = await bridge.installed_app_preferences(consent=True)
    if values is None and requested and status == "granted" and current():
        # Android can deliver the permission callback just before the host resumes.
        await asyncio.sleep(0.25)
        if current():
            values = await bridge.installed_app_preferences(consent=True)
    return values


def _apply_installed(ui: MobileUI, profile: _Profile, values: dict[str, float],
                     status: str, previous_status: str) -> None:
    from jimi_personalization import _invalidate_model, _refresh_suggestion_views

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


async def _read_installed(ui: MobileUI, profile: _Profile, request_access: bool) -> bool:
    task = asyncio.current_task()

    def current() -> bool:
        # 授权弹窗返回前可能已撤权或发起新请求。旧任务不能写入新结果，也不能在 finally 中清除新任务。
        return (profile.installed_task is task and _attached(ui, profile)
                and (request_access or getattr(getattr(ui, "_background_messages", None), "visible", True))
                and installed_decision(ui) is True)

    try:
        if not current():
            return False
        bridge: AppBridge = ui._app_icon_service()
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
            _forget_installed(ui, profile, status, previous_status)
            return False
        if (not request_access and installed_ready(ui) and profile.installed_checked is not None
                and time.monotonic() - profile.installed_checked < 3600):
            return True
        values = await _installed_values(bridge, requested, status, current)
        if not current() or not isinstance(values, dict):
            return False
        _apply_installed(ui, profile, values, status, previous_status)
        return True
    except (AttributeError, RuntimeError, OSError, ValueError):
        return False
    finally:
        if profile.installed_task is task:
            profile.installed_task = None
            profile.installed_interactive = False


def set_usage_decision(ui: MobileUI, enabled: bool) -> None:
    from jimi_personalization import _invalidate_model, _refresh_suggestion_views, consent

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


def refresh_app_permissions(ui: MobileUI, *, check_permissions: bool = True) -> None:
    from jimi_personalization import _profile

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


_USAGE_SNAPSHOT_TTL = 2 * 3600
_USAGE_RETRY_DELAYS = (30, 120, 600, 3600)


def _schedule_usage_read(ui: MobileUI, profile: _Profile, *, force: bool = False) -> None:
    # usage_checked 同时用于限频和识别最近一次调度。等待原生桥期间如有新调度，旧结果即作废。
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


async def _usage_status(bridge: AppBridge | None) -> str:
    if bridge is None:
        return "unavailable"
    try:
        return await bridge.app_usage_status()
    except (AttributeError, RuntimeError, OSError, ValueError):
        return "unavailable"


def _usage_floor(settings: AccountChoices) -> int:
    # 授权时间按毫秒存储。这里的 0 代表缺失有效起点，调用方还要结合系统状态
    # 与清空画像的边界判断，不能据此把读取范围扩大到全部历史。
    since = settings.get("usage_since")
    return since if type(since) is int and since > 0 else 0


def _interrupt_usage(ui: MobileUI, profile: _Profile, status: str) -> None:
    """Remember an observed system revocation even if the process restarts."""
    from jimi_personalization import _invalidate_model, _refresh_suggestion_views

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


async def open_app_usage(ui: MobileUI, expected_session: object = None, force_settings: bool = False) -> None:
    from jimi_personalization import _profile

    if ((expected_session is not None and ui.session is not expected_session)
            or not installed_ready(ui) or usage_decision(ui) is not True):
        return
    profile = _profile(ui)
    if profile is None or profile.usage_opening:
        return
    since = _choice(ui).get("usage_since")

    def current() -> bool:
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


@dataclass(frozen=True, slots=True)
class _UsageScan:
    """只在本轮读取有效。系统权限查询或重查应用列表期间，都可能切换账号或收到更新的任务。"""

    ui: MobileUI
    profile: _Profile
    scheduled: float

    def current(self) -> bool:
        ui, profile = self.ui, self.profile
        return (_attached(ui, profile) and installed_ready(ui) and usage_decision(ui) is True
                and getattr(getattr(ui, "_background_messages", None), "visible", True)
                and profile.installed_access not in ("denied", "blocked", "unavailable")
                and profile.usage_checked == self.scheduled)

    def retry(self) -> None:
        profile = self.profile
        delay = _USAGE_RETRY_DELAYS[min(profile.usage_failures, len(_USAGE_RETRY_DELAYS) - 1)]
        profile.usage_retry_at = time.monotonic() + delay
        profile.usage_failures = min(profile.usage_failures + 1, len(_USAGE_RETRY_DELAYS))

    def allows_read(self, status: str) -> bool:
        # 系统权限检查与扫描重试各有节奏。暂时不可用允许延后重试，明确拒绝时要等权限变化。
        ui, profile = self.ui, self.profile
        if profile.usage_access != status:
            profile.usage_access = status
            _update_access_view(ui)
        if status != "granted":
            _interrupt_usage(ui, profile, status)
            if status == "unavailable":
                self.retry()
            else:
                profile.usage_retry_at, profile.usage_failures = None, 0
            return False
        if profile.usage_retry_at is not None and time.monotonic() < profile.usage_retry_at:
            return False  # A foreground permission recheck does not bypass read backoff.
        return True

    async def recover(self, bridge: AppBridge | None, recent_only: bool, exc: Exception) -> None:
        ui, profile = self.ui, self.profile
        if not self.current():
            return
        # Permissions may have changed while Android queried its usage service.
        # The installed-list reader also checks the live grant on a cache hit.
        list_allowed = await read_installed_apps(ui, profile.session)
        if not self.current():
            return
        status = await _usage_status(bridge)
        if not self.current():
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
            self.retry()


def _usage_since(ui: MobileUI, profile: _Profile) -> int:
    # 系统撤权后再次同意，从恢复时刻重新开始。清空画像的时间若更晚，还要以清空时间为准。
    settings = _choice(ui)
    if settings.get("usage_interrupted") or not _usage_floor(settings):
        previous = settings.copy()
        settings.pop("usage_interrupted", None)
        settings["usage_since"] = int(time.time() * 1000)
        _save_choices(ui, settings, previous)
    return max(profile.cleared_through, _usage_floor(settings))


def _recent_apps(values: Mapping[str, object], since: int) -> dict[str, int]:
    # Recent use is session-local. Never mix timestamps into portrait scores or sync.
    now = int(time.time() * 1000)
    raw = values.get("recent", {})
    if not isinstance(raw, dict):
        return {}
    allowed = _app_category_scores({key: 1 for key in raw})
    return {key: raw[key] for key in allowed if type(raw[key]) is int
            and max(since, now - 30 * 60_000) <= raw[key] <= now}


def _apply_usage(ui: MobileUI, profile: _Profile, values: Mapping[str, object],
                 recent: dict[str, int], since: int, recent_changed: bool) -> None:
    # 新近使用的应用可能变了，但累计分数没变。此时只刷新问句，保留已有模型分数。
    from jimi_personalization import _invalidate_model, _refresh_suggestion_views

    scores = _app_category_scores(values, usage=True)
    if profile.usage != scores:
        profile.usage = scores
        _invalidate_model(profile)
        _refresh_suggestion_views(ui)
    elif recent_changed:
        _refresh_suggestion_views(ui)
    if profile.recommender is not None:
        profile.recommender.refresh_apps(recent, since=since)


async def _read_app_usage(ui: MobileUI, profile: _Profile, scheduled: float) -> None:
    from jimi_local_questions import note_recent_apps
    from jimi_personalization import _refresh_suggestion_views

    scan = _UsageScan(ui, profile, scheduled)
    if not scan.current():
        return
    bridge: AppBridge | None = None
    recent_only = False
    try:
        bridge = ui._app_icon_service()
        status = await _usage_status(bridge)
        if not scan.current():
            return
        if not scan.allows_read(status):
            return
        since = _usage_since(ui, profile)
        # 完整快照仍新鲜时只取近期信号。部分响应没有累计分数，不能交给 _apply_usage 覆盖旧快照。
        recent_only = profile.usage_read_at is not None and time.monotonic() - profile.usage_read_at < 3600
        if recent_only:
            values = await bridge.app_usage_preferences(consent=True, since_ms=since, recent_only=True)
        else:
            values = await bridge.app_usage_preferences(consent=True, since_ms=since)
        if not scan.current():
            return
        if not isinstance(values, dict):
            raise OSError("App usage snapshot unavailable")
        profile.usage_retry_at, profile.usage_failures = None, 0
        recent = _recent_apps(values, since)
        recent_changed = note_recent_apps(profile, recent)
        profile.reco_recent, profile.reco_since = recent, since
        if recent_only:
            if profile.recommender is not None:
                profile.recommender.refresh_apps(recent, recent_only=True, since=since)
            if recent_changed:
                _refresh_suggestion_views(ui)
            return
        if scan.current():
            profile.usage_read_at = time.monotonic()
    except (AttributeError, RuntimeError, OSError, ValueError) as exc:
        await scan.recover(bridge, recent_only, exc)
        return
    if scan.current() and isinstance(values, dict):
        _apply_usage(ui, profile, values, recent, since, recent_changed)
