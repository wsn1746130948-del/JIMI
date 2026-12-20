"""Weather place selection and explicit named searches for the Windows client."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
import time
from urllib.parse import quote

import requests

from jimi_desktop_weather_regions import REGIONS
from jimi_update_client import atomic_json, read_json


def valid_query(name):
    return (isinstance(name, str) and 0 < len(name.strip()) <= 80
            and any(c.isalnum() for c in name)
            and all(c.isalnum() or c in " ,，.'’·、-（）()" for c in name))


def saved_places(path):
    data = read_json(path, {}, limit=8192)
    rows = data.get("places", []) if isinstance(data, dict) else []
    if not isinstance(rows, list):
        return []
    return [(row[0], row[1]) for row in rows[:8]
            if isinstance(row, list) and len(row) == 2 and isinstance(row[0], str)
            and valid_query(row[1]) and (not row[0] or row[1] in REGIONS.get(row[0], {}))]


def remember_place(path, previous, place):
    recent = [place, *(p for p in previous if p != place)][:8]
    atomic_json(path, {"places": recent})
    return recent


def find_place(query, province, selected=None):
    """Resolve a typed city locally. Ask before confusing two places of the same name."""
    query = query.strip()
    if not valid_query(query):
        raise ValueError("请输入城市或地区名称")
    if selected and selected[1] == query:
        return selected
    provinces = {province: REGIONS[province]} if province in REGIONS else REGIONS
    # 优先找离线省市表。命中多个同名城市时先让用户缩小范围，未命中则保留
    # 输入文本交给地名查询，避免用户输入区县名时被悄悄替换成其他城市。
    matches = [(p, city) for p, cities in provinces.items() for city in cities
               if query in (city, city.removesuffix("市"), p + city)]
    if len(matches) > 1:
        raise ValueError("有多个同名地区，请先选择省份")
    return matches[0] if matches else ("", query)


def _read_weather_json(url, params):
    from jimi_weather import _HTTP_LIMIT
    deadline = time.monotonic() + 9
    with requests.get(url, params=params, stream=True, timeout=(3, 6), allow_redirects=False) as response:
        if response.status_code != 200:
            raise ValueError("天气服务暂时不可用")
        body = bytearray()
        for chunk in response.iter_content(16384):
            body.extend(chunk)
            if len(body) > _HTTP_LIMIT or time.monotonic() > deadline:
                raise ValueError("天气服务响应超时")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("天气数据格式有误")
    return data


def _named_weather(query):
    """wttr.in also accepts Unicode place names that aren't in the offline catalogue."""
    from jimi_weather import SOURCE_URLS, _entries

    if not valid_query(query):
        raise ValueError("请输入城市或地区名称")
    last_error = None
    for origin in SOURCE_URLS:
        try:
            url = origin + "/" + quote(query, safe="")
            data = _read_weather_json(url, {"format": "j1", "lang": "zh"})
            return {"entries": _entries(data), "fetched": time.time()}
        except (OSError, TypeError, ValueError, KeyError) as exc:
            last_error = exc
    raise ValueError("暂未查到天气，请检查地区名称或稍后重试") from last_error


def _forecast(coordinates, cache, city):
    """7Timer! CIVIL provides forecast slots in UTC, not current observations."""
    latitude, longitude = (round(float(n), 2) for n in coordinates)
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("无效的位置")
    params = {"lat": latitude, "lon": longitude, "product": "civil", "output": "json"}
    now = datetime.now(timezone.utc)
    cached = read_json(cache, {}, limit=64_000)
    if (isinstance(cached, dict) and cached.get("point") == [latitude, longitude]
            and type(cached.get("fetched")) in (int, float)
            and 0 <= now.timestamp() - cached["fetched"] < 1800):
        data = cached["forecast"]
    else:
        # The provider permits free and paid applications: github.com/Yeqzids/7timer-issues/wiki/Wiki#usage
        data = _read_weather_json("https://www.7timer.info/bin/api.pl", params)
        if data.get("product") != "civil":
            raise ValueError("预报暂时不可用")
        try:
            atomic_json(cache, {"point": [latitude, longitude], "fetched": now.timestamp(), "forecast": data})
        except OSError:
            pass
    start = datetime.strptime(data["init"], "%Y%m%d%H").replace(tzinfo=timezone.utc)
    slots = [(start + timedelta(hours=row["timepoint"]), row) for row in data["dataseries"]
             if isinstance(row, dict) and type(row.get("timepoint")) is int and 0 <= row["timepoint"] <= 240
             and type(row.get("temp2m")) in (int, float) and -100 <= row["temp2m"] <= 70]
    if not slots:
        raise ValueError("没有可用的预报")
    target, row = min(slots, key=lambda slot: abs(slot[0] - now))
    if abs(target - now) > timedelta(hours=3):
        raise ValueError("天气预报已过期")
    description = {"clear": "晴", "pcloudy": "晴间多云", "mcloudy": "多云", "cloudy": "阴",
                   "humid": "潮湿", "lightrain": "小雨", "oshower": "阵雨", "ishower": "局地阵雨",
                   "lightsnow": "小雪", "rain": "雨", "snow": "雪", "rainsnow": "雨夹雪",
                   "ts": "雷暴", "tsrain": "雷阵雨"}.get(str(row.get("weather", "")).removesuffix("day").removesuffix("night"), "")
    if not city:
        # The catalogue contains Chinese localities only. Do not label a faraway fix as one.
        scale = math.cos(math.radians(latitude))
        distance, nearest = min((((lat - latitude) ** 2 + ((lon - longitude) * scale) ** 2), name)
                                for places in REGIONS.values() for name, (lat, lon) in places.items())
        city = nearest + "附近" if distance < 0.5 ** 2 else "当前位置"
    return {"forecast": True, "region": city, "temp": row["temp2m"], "description": description,
            "valid_at": target.astimezone().strftime("%m-%d %H:%M")}


def get_report(place, cache, coordinates=None):
    from jimi_weather import fetch_weather, summarize
    province, city = place
    if coordinates is None:
        coordinates = REGIONS.get(province, {}).get(city)
    if coordinates is None:
        data = _named_weather(city)
        report = summarize(data["entries"])
    else:
        try:
            data = fetch_weather(*coordinates, cache)
            report = summarize(data["entries"])
        except (OSError, TypeError, ValueError, KeyError):
            return _forecast(coordinates, cache.with_name("forecast.json"), city)
    report["region"] = city or data.get("region") or "当前位置"
    report["updated"] = datetime.fromtimestamp(data["fetched"]).strftime("%H:%M")
    return report
