"""Android-only bridge between the existing signed-in JIMI UI and jimi_reco.

All engine mutations run in order on a background worker. The Flet thread owns
the short queue and immutable results. No additional network or permission calls.
"""
from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
import sqlite3
import time
from typing import TYPE_CHECKING
import uuid

import jimi_personalization as personal
from jimi_reco import Access, Engine, Prompt, Recommendation, Slate, anime_prompts
from jimi_reco.bridge import _date
from jimi_reco.engine import InterestScores

if TYPE_CHECKING:
    from jimitalk_phone import MobileUI

# 从界面追一次推荐：jimi_personalization 挂接 activate → _load 恢复账号状态 →
# Session.put 收事件 → _apply 写入引擎 → _rank 排序 → _refresh_suggestion_views 换词。
# 如果只有首页顺序异常，直接看 rank_feed / FeedTicket。首页拿回的是原帖子的新顺序，
# 搜索和小基米拿回的是可点选的文字，两者不能用同一套“按文本找到原项”的逻辑。
_ERRORS = (OSError, sqlite3.Error, ValueError, TypeError, AttributeError, KeyError, RuntimeError)
_AREAS = ("assistant", "search")


def _now():
    return time.time_ns() // 1_000_000


def _key(ui):
    return "recommendations_v1:" + personal._owner(ui)


def _active(ui: MobileUI) -> Session | None:
    profile = getattr(ui, "_personal_interest", None)
    worker = getattr(profile, "recommender", None)
    return worker if worker is not None and worker.alive() else None


def detach(ui, *, erase=False):
    # 先断开引用，后结束任务。to_thread 里的工作可能仍在执行，alive() 必须立刻失效。
    # 临时卸载页面与用户主动清除的持久化语义不同，只有 erase 路径写空缓存。
    profile = getattr(ui, "_personal_interest", None)
    worker = getattr(profile, "recommender", None)
    if worker is not None:
        profile.recommender = None
        worker.stop()
    if erase and getattr(ui, "mobile_recommendations", False) is True and personal._owner(ui):
        ui._queue_cache(_key(ui), {})


def _grants(ui, profile):
    # 在这里交汇的是两种事实：账号同意了什么、设备这次实际能读到什么。
    # 调试“已点同意却没推荐”时两个都要查，不能从上次保存的 grants 推断系统授权。
    # Older installs persisted the explicit decision as usage_since alone.
    choices = {**personal._choice(ui), "app_usage": personal.usage_decision(ui)}
    return Access.from_jimi(choices, installed_status=profile.installed_access,
                            usage_status=profile.usage_access, signed_in=bool(personal._owner(ui)),
                            location_granted=bool(profile.visit_city or profile.city))


def _restore(scope, owner, actor, grants, snapshot, saved):
    epoch, _, floor, _, pending = snapshot
    params = dict(actor=actor, access=grants, generation=epoch, floor_ms=floor, retain_presentations=True)
    # Device grants may still be unknown after a cold start. Never infer access
    # from a cache. Revoke old runtime sources before exposing any restored state.
    bounds = saved.get("bounds", {})
    if not isinstance(bounds, dict):
        bounds = {}
    try:
        engine = Engine(scope, owner, **params, boundaries=bounds)
    except ValueError:
        engine = Engine(scope, owner, **params)
    if not pending and saved.get("state"):
        if not engine.restore(saved["state"]):
            previous = saved.get("runtime")
            if type(previous) is dict and set(previous) == {"installed", "usage", "usage_since", "weather"}:
                from dataclasses import replace
                try:
                    old = replace(grants, **previous)
                    backup = Engine(scope, owner, **{**params, "access": old}, boundaries=bounds)
                    if backup.restore(saved["state"]):
                        # A checkpoint contains no sensor, application or
                        # transient inputs. Retain the validated durable state.
                        backup.restore_device_status(grants)
                        engine = backup
                except (ValueError, TypeError):
                    pass
    return engine


def _cache(engine, grants):
    return {"state": engine.checkpoint(), "bounds": engine.boundaries,
            "runtime": {k: getattr(grants, k) for k in ("installed", "usage", "usage_since", "weather")}}


@dataclass(frozen=True, slots=True)
class FeedTicket:
    token: object
    rows: tuple[dict, ...]
    slate: Slate


class Session:
    """One serialized, bounded queue. Detached workers cannot repaint or save."""
    def __init__(self, ui: MobileUI, profile: personal._Profile) -> None:
        self.ui, self.profile = ui, profile
        self.owner, self.actor = personal._owner(ui), str(ui.phone)
        self.grants = _grants(ui, profile)
        self.token = object()
        self.slates: dict[str, Slate] = {}
        self.prior: dict[str, deque[Slate]] = {area: deque(maxlen=2) for area in _AREAS}
        self.exposed: dict[tuple[str, str], tuple[Slate, str]] = {}
        self.jobs = deque()
        self.running = self.ready = False
        self.engine = self.snapshot = None
        self.want = set(_AREAS)
        self.offers: tuple[Prompt, ...] = ()
        self.interests: InterestScores = ()
        self.errors = 0

    def alive(self) -> bool:
        return (self.profile.recommender is self and personal._attached(self.ui, self.profile)
                and personal.model_enabled(self.ui))

    def _invalidate(self):
        self.token = object()
        self.slates.clear()
        self.exposed.clear()
        for items in self.prior.values():
            items.clear()
        self.interests = ()
        self.offers = ()
        self.want = set(_AREAS)

    def stop(self):
        self._invalidate()
        while self.jobs:
            _resolve(self.jobs.popleft()[-1], None)
        if self.engine and not self.running:
            self.engine.close()
        self.ready = False

    def reconcile(self):
        if not self.alive():
            return
        grants = _grants(self.ui, self.profile)
        if self.grants != grants:
            if not grants.adds_device_sources(self.grants):
                self._invalidate()
            self.grants = grants
            self.put("access", grants)

    def snapshot_changed(self, snapshot):
        # version 递增通常只是服务器多了标签。epoch、历史下限或重置状态变化才会
        # 令整批旧结果作废。离线清空尚待确认时，不能先把旧快照当新证据灌回来。
        epoch, version, floor, _, pending = snapshot
        old = self.snapshot
        if old and (epoch, version) < old[:2]:
            return
        if old and old[:3] == snapshot[:3] and old[4] == pending:
            return
        reset = old and (epoch != old[0] or floor != old[2] or pending != old[4])
        self.snapshot = snapshot
        if reset:
            self._invalidate()
            self.put("reset", snapshot, self.grants)
            if not pending and not floor:
                self.import_history()
        self.put("shared", snapshot)

    def import_history(self):
        history = getattr(self.ui.store, "history", ())
        if isinstance(history, (list, tuple)):
            # Newest-first history. Each chunk is traversed oldest-first by the port.
            rows = history[:200]
            for i in range(len(rows), 0, -20):
                self.put("history", tuple(rows[max(0, i - 20):i]))

    def refresh_apps(self, recent=None, *, recent_only=False, since=0):
        self.reconcile()
        if not self.grants.installed:
            return
        usage = None
        if self.grants.usage and since:
            usage = {**self.profile.usage, "recent": dict(recent or {})}
        self.put("apps", at=_now(), installed=dict(self.profile.installed),
                 usage=usage, recent_only=recent_only, since_ms=since)

    def refresh(self, area: str) -> None:
        if area in _AREAS:
            slate = self.slates.get(area)
            if (slate and self.engine.current(slate)
                    and not any(previous[0] is slate for previous in self.exposed.values())):
                return  # First visit can consume the prefetched batch directly.
            self.want.add(area)
            self._start()

    def put(self, op, *args, reply=None, **kwargs):
        # Do not retain an unbounded tail of texts while an archive is scanned.
        if not self.alive() or (len(self.jobs) >= 96 and op not in ("reset", "access", "shared")):
            _resolve(reply, None)
            return
        self.jobs.append((self.token, op, args, kwargs, reply))
        self._start()

    def _start(self):
        if self.ready and not self.running and self.alive():
            self.running = True
            self.ui.page.run_task(self._run)

    async def submit(self, op, *args, **kwargs):
        if not self.ready:
            return self.put(op, *args, **kwargs)
        reply = asyncio.get_running_loop().create_future()
        self.put(op, *args, reply=reply, **kwargs)
        return await reply

    def _bind_exposure(self, area: str, slate: Slate, item: Recommendation) -> bool:
        previous = self.exposed.get((area, item.text))
        if previous and previous[0] is slate:
            return False
        self.exposed[area, item.text] = (slate, item.key)
        return True

    def visible(self, area: str, texts: Iterable[str], action: str | None = None) -> None:
        # 小基米整批展示时，三行按原顺序传给一次 shown。单词轮播、局部展示、
        # 换词中的旧按钮及点击事件仍逐项匹配，预取但未展示的词不能计入曝光。
        current = self.slates.get(area)
        if not action and current and len(current.items) > 1 and texts == current.texts:
            keys = tuple(item.key for item in current.items if self._bind_exposure(area, current, item))
            if keys:
                self.put("shown", current, keys)
            return
        # 滑动换词时，屏幕上可点的仍可能是上一批。先找真实曝光时绑定的 slate 与 key，
        # 再查最近几批；用“当前第几个”会把用户的点击反馈记给刚换上来的另一句话。
        for text in texts:
            if action and (previous := self.exposed.get((area, text))):
                self.put("feedback", *previous, action)
                continue
            for slate in (self.slates.get(area), *self.prior[area]):
                if slate is None:
                    continue
                item = next((r for r in slate.items if r.text == text), None)
                if item:
                    if self._bind_exposure(area, slate, item):
                        self.put("shown", slate, item.key)
                    if action:
                        self.put("feedback", slate, item.key, action)
                    break

    def _apply(self, op, args, kwargs):
        # 在后台串行执行。新增事件先在 JimiPort 定义准入和去重，再由本文件的
        # 模块函数投递固定操作名。不要把页面输入、功能包参数直接用作下面的 getattr 名。
        engine = self.engine
        if op == "reset":
            snap, grants = args
            bounds = engine.boundaries
            engine.close()
            self.engine = _restore(self.profile.scope, self.owner, self.actor, grants,
                                   snap, {"bounds": bounds})
            return True
        if op == "access":
            # Android reads use the actual persisted grant time, not the later
            # instant when this asynchronous worker processes the callback.
            engine.set_access(*args, device_recheck=True)
            return True
        if op == "rank":
            rows, = args
            return engine.recommend("feed", rows=rows), anime_prompts(
                [row for row in rows if row.get("kind") == "anime"
                 and row.get("recommendation_source") != "shared_card"][:64], expires_ms=_now() + 3_600_000)
        if op == "feedback":
            return engine.react(*args)
        if op == "shown":
            return engine.shown(*args)
        port = engine.port()
        if op == "shared":
            (epoch, version, floor, labels, pending), = args
            return not pending and port.shared(labels, owner=self.owner, generation=epoch,
                                               version=version, history_floor=floor)
        return getattr(port, op)(*args, **kwargs)

    def _rank(self, areas: tuple[str, ...], offers: tuple[Prompt, ...],
              anime: bool) -> tuple[dict[str, Slate], InterestScores]:
        return self.engine.prompt_batch(areas, offers=offers, anime=anime)

    async def _drain_jobs(self) -> bool:
        """同一队列严格保留事件顺序。返回本轮是否需要写缓存，退出后释放最后一批原始输入。"""
        persist = False
        while self.jobs and self.alive():
            token, op, args, kwargs, reply = self.jobs.popleft()
            result = None
            try:
                if token is not self.token and op not in ("reset", "access"):
                    continue
                value = await asyncio.to_thread(self._apply, op, args, kwargs)
                if token is not self.token or not self.alive():
                    continue
                if op == "rank":
                    slate, offers = value
                    if offers:
                        self.offers = offers
                    result = FeedTicket(token, tuple(args[0][item.position] for item in slate.items), slate)
                else:
                    result = value
                    # Feed impressions are intentionally memory-only. Serializing
                    # every interest and learned weight on each swipe was a no-op.
                    if op != "shown" or args[0].surface != "feed":
                        persist |= bool(value) or op in ("chat", "ai", "history")
                    if value and op != "shown":
                        self.want.update(_AREAS)
            except _ERRORS:
                self.errors += 1
            finally:
                _resolve(reply, result)
                del args, kwargs
        return persist

    def _publish_slate(self, area: str, slate: Slate) -> None:
        if old := self.slates.get(area):
            self.prior[area].appendleft(old)
        self.slates[area] = slate
        active = (slate, *self.prior[area])
        self.exposed = {k: v for k, v in self.exposed.items()
                        if k[0] != area or any(v[0] is s for s in active)}
        personal._refresh_suggestion_views(self.ui, area)

    async def _refresh_prompts(self, token: object) -> None:
        # 等待同一轮权限回调、历史分片与页面事件。新任务到达时保留 want，先回去处理。
        await asyncio.sleep(.06)
        if self.jobs or token is not self.token or not self.alive():
            return
        areas = tuple(sorted(self.want))
        self.want.clear()
        anime = self.ui.feature_enabled("oxygen_anime")
        try:
            slates, interests = await asyncio.to_thread(self._rank, areas, self.offers, anime)
        except _ERRORS:
            self.errors += 1
            return
        if not slates or token is not self.token or not self.alive():
            return
        self.interests = interests
        for area, slate in slates.items():
            # 上一个区域的同步回调也可能已经使本次会话失效。
            if token is not self.token or not self.alive():
                return
            self._publish_slate(area, slate)

    async def _run(self) -> None:
        # jobs 保存有顺序的行为，want 是待刷新的页面集合。每次 await 后账号、
        # 授权或历史代次都可能变化，回写 UI 和落盘必须各自检查。
        persist = False
        try:
            while self.alive():
                persist |= await self._drain_jobs()
                if not self.alive():
                    break
                token = self.token
                if self.want:
                    await self._refresh_prompts(token)
                if persist and self.alive() and token is self.token and not self.jobs:
                    try:
                        saved = await asyncio.to_thread(_cache, self.engine, self.grants)
                        if token is self.token and self.alive():
                            self.ui._queue_cache(_key(self.ui), saved)
                            persist = False
                    except _ERRORS:
                        self.errors += 1
                if not self.jobs and not self.want:
                    break
        finally:
            self.running = False
            if not self.alive():
                self.stop()
            elif self.jobs or self.want:
                self._start()


def _resolve(reply, value):
    if reply is not None and not reply.done():
        reply.set_result(value)


def activate(ui, profile, *, erase=False):
    if getattr(ui, "mobile_recommendations", False) is not True:
        return
    if not (personal._attached(ui, profile) and personal.model_enabled(ui) and
            personal._owner(ui) and profile.journal is not None):
        if getattr(ui, "_personal_interest", None) is profile:
            detach(ui, erase=erase)
        return
    if profile.recommender:
        profile.recommender.reconcile()
        return
    worker = profile.recommender = Session(ui, profile)
    ui.page.run_task(_load, worker, erase)


async def _load(worker, erase):
    # 本机缓存与同步日志独立读取。等待期间可能先收到较新的在线快照，因此下方
    # 只在 worker 尚无快照时直接采用本轮结果，否则把差异交回同一队列按序处理。
    ui, profile = worker.ui, worker.profile
    try:
        scope, name = ui._cache_scope(), _key(ui)
        snapshot = await asyncio.to_thread(profile.journal.recommendation_snapshot)
        saved = {} if erase else await asyncio.to_thread(
            ui.store.read_cache, scope, name, max_bytes=768 * 1024)
        if not worker.alive():
            return
        worker.reconcile()
        engine = await asyncio.to_thread(_restore, profile.scope, worker.owner, worker.actor,
                                         worker.grants, snapshot, saved if isinstance(saved, dict) else {})
        if not worker.alive():
            engine.close()
            return
        worker.engine = engine
        if worker.snapshot is None:
            worker.snapshot_changed(snapshot)
        elif worker.snapshot[:3] != snapshot[:3]:
            worker.put("reset", worker.snapshot, worker.grants)
            worker.put("shared", worker.snapshot)
        if not worker.snapshot[4]:
            worker.import_history()
        if profile.city and worker.grants.weather:
            worker.put("usual_city", profile.city, owner=worker.owner)
        if worker.grants.installed and profile.installed_checked is not None:
            worker.refresh_apps(profile.reco_recent, since=profile.reco_since if profile.usage_read_at else 0)
        worker.ready = True
        worker._start()
    except _ERRORS:
        if worker.alive():
            detach(ui)


def selected(ui, area, text):
    if area in _AREAS and text and (session := _active(ui)):
        session.visible(area, (text,), "choose")


def search(ui, text, event_id, at, *, suggested=False):
    if not suggested and (session := _active(ui)):
        session.put("search", text, event_id=event_id, at=_date(at, None))


def post(ui, row, action, **kwargs):
    if isinstance(row, dict) and (session := _active(ui)):
        kwargs.setdefault("at", _now())
        session.put("post", dict(row), action, **kwargs)


def feature(ui, public_name):
    if session := _active(ui):
        session.put("feature", public_name, event_id=uuid.uuid4().hex, at=_now())


def weather(ui, city):
    if session := _active(ui):
        session.reconcile()
        session.put("weather", city, at=_now(), from_device=True)


async def rank_feed(ui: MobileUI, rows: list[dict] | tuple[dict, ...]) -> FeedTicket | None:
    # None 表示本轮沿用宿主的排序。空列表则表示这一批没有可展示内容，
    # 调用端若把前者转换成后者，会在冷启动或撤权时误清空正常的信息流。
    if not rows or len(rows) > 128 or not (session := _active(ui)) or not session.ready:
        return None
    return await session.submit("rank", tuple(rows))


def current(ui, ticket):
    session = _active(ui)
    return bool(session and isinstance(ticket, FeedTicket) and ticket.token is session.token
                and session.engine and session.engine.current(ticket.slate))


def _feed(ui, ticket, row, action):
    if not current(ui, ticket):
        return
    for item, target in zip(ticket.slate.items, ticket.rows):
        if target is row:
            session = _active(ui)
            if action:
                session.put("feedback", ticket.slate, item.key, action)
            else:
                session.put("shown", ticket.slate, item.key)
            break


def feed_shown(ui, ticket, row):
    _feed(ui, ticket, row, None)


def feed_feedback(ui, ticket, row, action):
    _feed(ui, ticket, row, action)
