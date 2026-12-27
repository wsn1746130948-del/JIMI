# 服务器维度的功能快照与 UI 入口守卫。
# 每次前台进入可触发一次刷新；sequence 令牌淘汰停用前的异步返回，缓存写盘失败不撤销已生效开关。

"""Server-scoped feature snapshot fetched once per foreground app entry."""
from __future__ import annotations

import asyncio
from functools import wraps
import inspect

import flet as ft

from jimi_feature_flags import DEFAULT_FLAGS, effective_enabled, normalize_flags
from jimi_server_connection import server_storage_url


MENU_FEATURES = {"账号": "account", "外观": "appearance", "搜索偏好": "search_preferences",
    "功能管理": "functions", "搜索记录": "history", "收藏": "favorites", "存储清理": "storage_cleanup",
    "软件更新": "updates", "后台收信": "background_messages", "JIMI Plus": "plus",
    "用户协议与隐私政策": "policies", "意见与反馈": "feedback"}
DETAIL_FEATURES = {"ai": "ai_search", "profile": "friends", "favorite_detail": "favorites",
    "personalization": "search_preferences",
    "history_detail": "history", "feedback_new": "feedback", "feedback_detail": "feedback"}


def allowed(ui, key):
    state = getattr(ui, "_feature_flags", None)
    return state.enabled(key) if state is not None else True


def feature_action(key):
    # 装饰同步及异步事件入口；每次点击都重新判断，而非仅依赖按钮构建时的可见性。
    """Guard existing callbacks, including stale buttons after a remote change."""
    def decorate(function):
        if inspect.iscoroutinefunction(function):
            @wraps(function)
            async def run(ui, *args, **kwargs):
                if allowed(ui, key):
                    return await function(ui, *args, **kwargs)
        else:
            @wraps(function)
            def run(ui, *args, **kwargs):
                if allowed(ui, key):
                    return function(ui, *args, **kwargs)
        return run
    return decorate


def feature_view(key):
    # 禁用时返回不可见占位控件，保持调用者的布局类型约定。
    def decorate(function):
        @wraps(function)
        def build(ui, *args, **kwargs):
            if not allowed(ui, key):
                return ft.Container(visible=False)
            return function(ui, *args, **kwargs)
        return build
    return decorate


class FeatureSwitches:
    # 构造时先读取同一服务器的缓存，让首屏不必等待网络。start 每轮只安排一次
    # 拉取，直到 stop 才重置。排查“服务器上刚关掉，手机还看得见”时先确认刷新
    # 是否已完成，再看 _apply_feature_switches 有没有处理对应页面与旧回调。
    def __init__(self, ui, write_json):
        self.ui, self.write_json = ui, write_json
        # The VPS and tunnel are two routes to the same configuration store.
        self.server = server_storage_url(ui.api.base_url)
        self.path = ui.store.root / "mobile-feature-flags.json"
        cached = ui.store._read(self.path, {})
        cached_server = cached.get("server") if isinstance(cached, dict) else None
        self.flags = (normalize_flags(cached.get("flags"))
                      if isinstance(cached_server, str) and server_storage_url(cached_server) == self.server
                      else dict(DEFAULT_FLAGS))
        self.revision = ""
        self.sequence = 0
        self._task = None
        self._requested = False
        self._lock = asyncio.Lock()

    def enabled(self, key):
        return effective_enabled(self.flags, key)

    def effective(self):
        return {key: self.enabled(key) for key in DEFAULT_FLAGS}

    def start(self):
        if not self._requested:
            self._requested = True
            self._task = self.ui.page.run_task(self.refresh)

    def stop(self):
        # 取消本轮任务并增加序号；即使底层同步请求仍完成，其结果也不能覆盖新一轮状态。
        self._requested = False
        self.sequence += 1
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def refresh(self):
        sequence = self.sequence
        try:
            payload = await self.ui.call_api(self.ui.api.mobile_features)
        except (OSError, ValueError, RuntimeError):
            return  # Offline or older servers retain the last known snapshot.
        if sequence == self.sequence:
            await self.receive(payload, expected_sequence=sequence)

    async def receive(self, payload, *, expected_sequence=None):
        # 先校验服务器快照，再在锁内核对服务器和序号；先通知 UI 撤销失效页面，再异步持久化。
        if not isinstance(payload, dict) or not isinstance(payload.get("flags"), dict):
            return
        try:
            flags = normalize_flags({key: value for key, value in payload["flags"].items()
                                     if key in DEFAULT_FLAGS}, strict=True)
        except (ValueError, TypeError):
            return
        ui = self.ui
        async with self._lock:
            if (ui._stopped or server_storage_url(ui.api.base_url) != self.server
                    or (expected_sequence is not None and expected_sequence != self.sequence)):
                return
            self.sequence += 1
            if flags == self.flags:
                return
            previous = self.flags
            # 落盘和传入 UI 对比的都是原始选择。若把 effective() 的结果写回缓存，
            # 父项暂时关闭后，用户下次启用就无法还原原来独立设置的子项。
            self.flags = flags
            self.revision = str(payload.get("revision") or "")
            ui._apply_feature_switches(previous)
            try:
                await asyncio.to_thread(self.write_json, self.path,
                    {"server": self.server, "flags": flags})
            except OSError:
                pass  # Applied state stays live if the device storage is full.
