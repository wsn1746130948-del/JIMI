"""Permissions, timing and scoring policy shared by all input adapters.

All wall clocks are epoch milliseconds. No network, platform or UI imports.
A host must pass current grants, not infer them from the existence of data.
"""
from __future__ import annotations

from dataclasses import dataclass, fields, replace
import math
from types import MappingProxyType

MINUTE = 60_000
HOUR = 60 * MINUTE
DAY = 24 * HOUR
SLOTS = ("night", "morning", "afternoon", "evening")
SURFACES = ("assistant", "search", "feed")


def timestamp(value: object) -> bool:
    return type(value) is int and 0 < value < 4_102_444_800_000  # 2100-01-01


def number(value: object, maximum: float = 1.0) -> bool:
    return type(value) in (int, float) and 0 < value <= maximum and math.isfinite(value)


def decay(amount: float, age: int, half_life: int) -> float:
    return amount * math.exp2(-max(0, age) / half_life)


@dataclass(frozen=True, slots=True)
class Access:
    """Effective grants. All sources fail closed, including unknown Android states."""
    basic: bool = False
    enhanced: bool = False
    installed: bool = False
    usage: bool = False
    chat: bool = False
    weather: bool = False
    search: bool = False
    public: bool = False
    tools: bool = False
    shared: bool = False
    feedback: bool = False
    semantic: bool = False
    ai_context: bool = False
    usage_since: int = 0

    def __post_init__(self):
        for f in fields(self):
            if f.name != "usage_since" and type(getattr(self, f.name)) is not bool:
                raise TypeError("Grant must be a boolean")
        if type(self.usage_since) is not int or self.usage_since < 0:
            raise ValueError("Bad usage consent boundary")
        if self.usage and not (self.installed and timestamp(self.usage_since)):
            raise ValueError("Usage requires installed-app permission and a consent boundary")
        if not self.enhanced and any((self.installed, self.usage, self.chat, self.weather,
                                      self.search, self.public, self.tools, self.shared,
                                      self.feedback, self.semantic)):
            raise ValueError("Enhanced consent is required for these sources")

    def adds_device_sources(self, previous):
        """A pure grant, never a revocation or change of active usage window."""
        return (not (previous.installed and not self.installed)
                and not (previous.weather and not self.weather)
                and not (previous.usage and (not self.usage or self.usage_since != previous.usage_since))
                and self == replace(previous, installed=self.installed, usage=self.usage,
                                    usage_since=self.usage_since, weather=self.weather))

    @classmethod
    def from_jimi(cls, choices: dict, *, installed_status="", usage_status="",
                  location_granted=False, signed_in=False):
        """Translate one current account's JIMI settings and runtime status.

        The host has already picked its account-specific settings dictionary.
        No permissions are requested here. Retain explicit refusals on upgrade.
        """
        if signed_in is not True or not isinstance(choices, dict):
            return cls()
        enabled = choices.get("enabled") is True
        # 保存的选择只代表意愿。应用列表还要确认读取成功，使用情况在此基础上
        # 另查系统授权和起始时间；升级、系统撤权和再授权都要重新走这个交集。
        model = enabled and choices.get("use_model", True) is True
        installed = (enabled and choices.get("installed_apps") is True
                     and choices.get("installed_read") is True
                     and installed_status in ("granted", "not_required"))
        since = choices.get("usage_since")
        usage = (installed and choices.get("app_usage") is True and usage_status == "granted"
                 and timestamp(since) and not choices.get("usage_interrupted"))
        return cls(
            basic=choices.get("basic_enabled", True) is True, enhanced=enabled,
            installed=installed, usage=usage, usage_since=since if usage else 0,
            chat=enabled and choices.get("chat") is True,
            weather=enabled and choices.get("weather") is True and location_granted is True,
            search=enabled, public=enabled, tools=enabled,
            shared=enabled and choices.get("detail_sync") is True,
            feedback=model, semantic=model,
            ai_context=choices.get("ai_context", True) is True,
        )


@dataclass(frozen=True, slots=True)
class Policy:
    """One place to tune learning and resource limits, without changing any UI."""
    fast_half: int = 42 * MINUTE
    # 半衰期决定证据保留多久，stable_* 决定能否晋升。调其中一组无法代替另一组。
    # 先用固定时钟验证单次强互动、跨天重复和冷却三个场景，再调整候选的排序权重。
    slow_half: int = 21 * DAY
    routine_half: int = 14 * DAY
    stable_days: int = 2
    stable_actions: int = 3
    stable_strength: float = 5.0
    expiry: float = .12
    recent_app_ttl: int = 30 * MINUTE
    snapshot_ttl: int = 6 * HOUR
    action_window: int = 120 * DAY
    min_watch_ms: int = 30_000
    dwell_ms: int = 1800
    max_seen: int = 4096
    max_exposures: int = 180
    feedback_ttl: int = 30 * MINUTE
    model_limit: int = 1200
    model_half: int = 30 * DAY
    slot_boost: float = 1.85
    installation: float = .48
    habitual: float = 2.7
    recent: float = 5.2
    contextual: float = 5.4
    routine_bonus: float = 2.8
    transition_bonus: float = 2.3
    semantic_bonus: float = .75
    hint_ttl: int = 45 * MINUTE
    hint_bonus: float = 2.6
    learned_bonus: float = 3.4
    exploration: float = .32

    def __post_init__(self):
        for f in fields(self):
            value = getattr(self, f.name)
            if type(f.default) is int and (type(value) is not int or value <= 0):
                raise ValueError(f"Expected a positive integer for {f.name}")
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"Invalid policy value for {f.name}")
        if (self.model_limit > 1500 or self.max_exposures > 360
                or self.stable_days > 12 or self.max_seen > 32768):
            raise ValueError("Policy exceeds on-device state budget")


# Short-lived actions are deliberately absent from long-term scoring.
WEIGHTS = MappingProxyType({
    "dwell": (.65, 0.), "open": (2.2, 0.), "search": (3.2, 2.),
    "ask": (3.3, 2.), "message": (2.65, 2.), "feature": (1.75, 1.3),
    "like": (2.5, 2.5), "share": (3.4, 3.), "favorite": (4.3, 4.),
    "publish": (3.2, 3.), "watch": (2.8, 2.5),
})
