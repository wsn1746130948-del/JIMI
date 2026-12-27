"""Foreground weather for Oxygen Life, using wttr.in's documented JSON API.

Only one rounded location and one weather report are cached. No location
history, account credentials or background tracking enter this module.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
from pathlib import Path
import threading
import time
from urllib import error, parse, request

import flet as ft

SOURCE_URLS = ("https://wttr.in", "https://wttr.is")
MIN_CACHE_SECONDS = 30 * 60
_HTTP_LIMIT = 512 * 1024
_FETCH_LOCK = threading.Lock()


def _number(value, low, high):
    if isinstance(value, bool):
        raise ValueError("天气数据格式暂时不可用")
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("天气数据格式暂时不可用") from None
    if not math.isfinite(number) or not low <= number <= high:
        raise ValueError("天气数据格式暂时不可用")
    return number


def _stamp(value):
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()


def summarize(entries, *, now=None):
    """Validate the one cached report and reject stale values before painting."""
    now = time.time() if now is None else now
    if not isinstance(entries, list) or len(entries) != 1:
        raise ValueError("天气数据格式暂时不可用")
    current = entries[0]
    if abs(_stamp(current["time"]) - now) > 6 * 3600:
        raise ValueError("天气数据已过期，请重新获取")
    return {**current, "temp": _number(current["temp"], -100, 70),
        "humidity": _number(current["humidity"], 0, 100), "wind": _number(current["wind"], 0, 150),
        "minimum": _number(current["minimum"], -100, 70), "maximum": _number(current["maximum"], -100, 70)}


def _first_record(rows):
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0]
    return {}


def _entries(payload):
    if not isinstance(payload, dict):
        raise ValueError("天气数据暂时不可用")
    current = _first_record(payload.get("current_condition"))
    today = _first_record(payload.get("weather"))
    if not current or not today:
        raise ValueError("天气数据暂时不可用")
    description = str(_first_record(current.get("lang_zh")).get("value") or "")[:48]
    return [{"time": datetime.now(timezone.utc).isoformat(), "temp": _number(current["temp_C"], -100, 70),
        "humidity": _number(current["humidity"], 0, 100),
        "wind": _number(current["windspeedKmph"], 0, 540) / 3.6,
        "code": str(current["weatherCode"])[:8], "description": description,
        "minimum": _number(today["mintempC"], -100, 70), "maximum": _number(today["maxtempC"], -100, 70)}]


def _read_cache(path):
    try:
        with path.open("rb") as stream:
            raw = stream.read(80 * 1024 + 1)
        if len(raw) > 80 * 1024:
            return None
        value = json.loads(raw)
        if not isinstance(value, dict) or not isinstance(value.get("expires"), (int, float)):
            return None
        summarize(value["entries"])
        return value
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None


def fetch_weather(latitude, longitude, cache_path):
    """Bounded HTTPS read with one replaceable cache and an official fallback host."""
    latitude = round(_number(latitude, -90, 90), 2)
    longitude = round(_number(longitude, -180, 180), 2)
    if not _FETCH_LOCK.acquire(blocking=False):
        raise ValueError("天气仍在获取中，请稍后重试")
    try:
        cached = _read_cache(cache_path)
        now = time.time()
        if cached and (cached.get("latitude"), cached.get("longitude")) == (latitude, longitude) and cached["expires"] > now:
            return cached
        suffix = f"/{latitude:.2f},{longitude:.2f}?" + parse.urlencode({"format": "j1", "lang": "zh"})
        for base in SOURCE_URLS:
            try:
                req = request.Request(base + suffix, headers={"Accept": "application/json", "User-Agent": "JIMI-Android/3.2.0"})
                with request.urlopen(req, timeout=10) as response:
                    deadline = time.monotonic() + 14
                    raw = bytearray()
                    while True:
                        chunk = response.read(min(8192, _HTTP_LIMIT + 1 - len(raw)))
                        raw.extend(chunk)
                        if len(raw) > _HTTP_LIMIT or time.monotonic() > deadline:
                            raise ValueError("天气服务响应超时，请稍后重试")
                        if not chunk:
                            break
                    expires = now + MIN_CACHE_SECONDS
                    try:
                        expires = max(expires, parsedate_to_datetime(response.headers.get("Expires", "")).timestamp())
                    except (TypeError, ValueError, OverflowError):
                        pass
                payload = json.loads(raw)
                entries = _entries(payload)
                summarize(entries)
                break
            except (OSError, ValueError, KeyError, TypeError) as exc:
                if isinstance(exc, error.HTTPError):
                    exc.close()
                if base == SOURCE_URLS[-1]:
                    raise
        area = _first_record(payload.get("nearest_area"))
        region = str(_first_record(area.get("areaName")).get("value") or "")[:48]
        result = {"latitude": latitude, "longitude": longitude, "expires": min(expires, now + 3600),
            "fetched": now, "entries": entries, "region": region}
        temporary = cache_path.with_suffix(".tmp")
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(result, ensure_ascii=False), "utf-8")
            temporary.replace(cache_path)
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
        return result
    finally:
        _FETCH_LOCK.release()


def _condition(code):
    if code in {"200", "386", "389", "392", "395"}:
        return "雷雨", ft.Icons.THUNDERSTORM_OUTLINED
    if code in {"179", "182", "185", "227", "230", "281", "284", "311", "314", "317", "320", "323", "326", "329", "332", "335", "338", "350", "362", "365", "368", "371", "374", "377"}:
        return "降雪或雨夹雪", ft.Icons.AC_UNIT
    if code in {"176", "263", "266", "293", "296", "299", "302", "305", "308", "353", "356", "359"}:
        return "有雨", ft.Icons.WATER_DROP_OUTLINED
    if code in {"143", "248", "260"}:
        return "雾", ft.Icons.CLOUD_OUTLINED
    if code == "113":
        return "晴", ft.Icons.WB_SUNNY_OUTLINED
    if code == "122":
        return "阴", ft.Icons.CLOUD_OUTLINED
    return "多云", ft.Icons.CLOUD_OUTLINED


class Weather:
    def __init__(self, ui):
        self.ui = ui
        self.scope = ui._cache_scope()
        self.panel = None
        self.task = None
        self.revision = 0
        self.data = None
        self.region = "所在地区"
        self.message = "开启定位后查看所在地区的天气"
        self.reason = "permission_required"
        self.cache_path = Path(ui.store.root) / "weather_cache.json"

    def current(self):
        ui = self.ui
        return (getattr(ui, "_oxygen_weather", None) is self and self.scope == ui._cache_scope()
            and not ui._stopped and ui.oxygen_active and ui.active_tab == "life"
            and not ui._full_account_ban and not ui._policy_pending()
            and ui.feature_enabled("oxygen_life"))

    def paint(self, *, update=True):
        if self.panel is None:
            return
        ui = self.ui
        rows = [ft.Row(alignment=ft.MainAxisAlignment.SPACE_BETWEEN, controls=[
            ft.Text(self.region, size=19, weight=ft.FontWeight.W_600, color=ui.palette.text),
            ft.IconButton(ft.Icons.REFRESH_ROUNDED, tooltip="刷新天气", disabled=self.task is not None,
                on_click=lambda _: self.start())])]
        if self.data:
            try:
                weather = summarize(self.data["entries"])
                text, icon = _condition(weather["code"])
                rows.extend([ft.Row(controls=[ft.Text(f"{weather['temp']:.0f}°", size=52,
                    weight=ft.FontWeight.W_600, color=ui.palette.text), ft.Icon(icon, size=44, color=ui.palette.accent)]),
                    ft.Text(weather.get("description") or text, color=ui.palette.text, size=18),
                    ft.Text(f"今日 {weather['minimum']:.0f}°—{weather['maximum']:.0f}°", color=ui.palette.subtext),
                    ft.Text(f"湿度 {weather['humidity']:.0f}%   风速 {weather['wind']:.1f} 米/秒", color=ui.palette.subtext)])
            except (ValueError, KeyError, TypeError):
                self.data = None
        if self.task is not None:
            rows.append(ft.Row(controls=[ft.ProgressRing(width=18, height=18, stroke_width=2),
                ft.Text(self.message, color=ui.palette.subtext)]))
        elif self.message:
            rows.append(ft.Text(self.message, color=ui.palette.subtext))
        if self.reason in {"permission_required", "permission_denied", "location_disabled"} and self.task is None:
            label = "开启定位天气" if self.reason == "permission_required" else "检查定位设置"
            rows.append(ui.primary_button(label, lambda _: self.consent() if self.reason == "permission_required"
                else ui.page.run_task(self.open_settings)))
        self.panel.content = ui.card(ft.Column(controls=rows, spacing=12, tight=True), padding=20, radius=26)
        if update and self.current():
            try:
                self.panel.update()
            except RuntimeError:
                pass

    async def open_settings(self):
        await self.ui._app_icon_service().weather_location_settings(location_service=self.reason == "location_disabled")

    def consent(self):
        ui = self.ui
        def agree(_):
            ui.close_dialog()
            previous = ui.store.settings.get("weather_location_consent", False)
            ui.store.settings["weather_location_consent"] = True
            try:
                ui.store.save_settings()
            except OSError:
                ui.store.settings["weather_location_consent"] = previous
                ui.show_snack("无法保存天气设置，请检查剩余存储空间", True)
                return
            self.start(permission=True)
        ui.show_dialog("所在地区天气", ft.Text("使用约略位置获取地区天气，位置会发送给天气服务。只在打开生活页面时获取。"),
            [ft.TextButton("取消", on_click=lambda _: ui.close_dialog()), ft.TextButton("同意并继续", on_click=agree)])

    def start(self, *, permission=False):
        if self.task is None and self.current():
            self.task = self.ui.page.run_task(self.refresh, permission, self.revision)
            self.paint()

    async def refresh(self, permission=False, revision=None):
        revision = self.revision if revision is None else revision
        try:
            if not self.current() or revision != self.revision:
                return
            if not self.ui.store.settings.get("weather_location_consent"):
                self.reason = "permission_required"
                return
            self.message = "正在获取所在地区…"
            self.paint()
            # A previous page's cancellation can finish before this fresh fix starts.
            # Awaiting it keeps a rapid leave/re-enter from cancelling the new fix.
            cancellation = getattr(self.ui, "_weather_location_cancellation", None)
            if cancellation is not None:
                try:
                    await asyncio.wrap_future(cancellation)
                except (asyncio.CancelledError, RuntimeError):
                    pass
                if not self.current() or revision != self.revision:
                    return
            location = await self.ui._app_icon_service().weather_location(request_permission=permission)
            if not self.current() or revision != self.revision:
                return
            if not location.get("available"):
                self.reason = location.get("reason", "location_unavailable")
                self.message = {"permission_required": "请允许 JIMI 获取约略位置", "permission_denied": "定位权限未开启，可在系统设置中允许",
                    "location_disabled": "请开启手机定位服务后重试", "location_timeout": "暂未获取到位置，请稍后重试",
                    "native_unavailable": "天气定位需要新版安卓客户端"}.get(self.reason, "暂时无法获取位置，请重试")
                return
            self.region = str(location.get("region") or "所在地区")[:48]
            # 查天气和用城市改进推荐是两个用途。前者在下方使用坐标查询预报，
            # 后者只传可用的地区名称，由 record_weather 单独判断用户是否授权。
            if self.region != "所在地区":
                from jimi_personalization import record_weather
                record_weather(self.ui, self.region)
            self.message = "正在获取天气…"
            self.paint()
            data = await asyncio.to_thread(fetch_weather, location["latitude"], location["longitude"], self.cache_path)
            if not self.current() or revision != self.revision:
                return
            self.data, self.reason = data, ""
            if self.region == "所在地区":
                self.region = data.get("region") or self.region
            self.message = "更新于 " + datetime.fromtimestamp(data["fetched"]).strftime("%H:%M")
        except asyncio.CancelledError:
            raise
        except (OSError, ValueError, KeyError, TypeError, TimeoutError):
            if self.current() and revision == self.revision:
                self.message, self.reason = "天气获取失败，请检查网络后重试", "fetch_failed"
        finally:
            if revision == self.revision:
                self.task = None
                self.paint()

    def build(self):
        self.panel = ft.Container()
        self.paint(update=False)
        self.start()
        ui = self.ui
        header = ui.page_header("生活")
        # 天气授权、网络请求和重绘只更新 panel。音乐是独立的兄弟控件，
        # 否则刷新天气或拒绝定位会重建播放器、丢掉当前歌词位置。
        cards = [self.panel]
        if getattr(ui, "_life_music_ready", False) and self.current() and ui.feature_enabled("oxygen_music"):
            from jimi_liquid_glass import LifeMusic
            cards.append(LifeMusic(cache_scope=self.scope, dark=ui.dark))
        listing = ft.ListView(expand=True, controls=cards, spacing=14)
        if ui._header_viewport_ready:
            # The root intentionally paints through the status bar. Like the
            # other primary pages, the measured header reserves its own inset.
            return ft.Container(expand=True,
                content=ui._primary_header_viewport(header, listing, top_gap=4))
        listing.padding = ft.Padding(0, 8, 0, ui._primary_navigation_clearance() + 18)
        return ft.SafeArea(expand=True, avoid_intrusions_bottom=False,
            content=ft.Container(expand=True, padding=ft.Padding(16, 0, 16, 0),
                content=ft.Column(expand=True, controls=[header, listing])))

    def leave(self):
        self.revision += 1
        if self.task is not None:
            self.task.cancel()
            self.task = None
            try:
                self.ui._weather_location_cancellation = self.ui.page.run_task(self.ui._app_icon_service().weather_location_cancel)
            except RuntimeError:
                # Android also cancels the fix on Activity/engine teardown.
                self.ui._weather_location_cancellation = None
        self.panel = None


def build(ui):
    weather = getattr(ui, "_oxygen_weather", None)
    if weather is None or weather.scope != ui._cache_scope():
        if weather is not None:
            weather.leave()
        weather = ui._oxygen_weather = Weather(ui)
    return weather.build()


def leave(ui):
    weather = getattr(ui, "_oxygen_weather", None)
    if weather is not None:
        weather.leave()


def dispose(ui):
    leave(ui)
    ui._oxygen_weather = None
