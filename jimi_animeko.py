"""Phone-side Bangumi catalogue and Animeko JSON API subscription adapter.

Supports the declarative GET/POST search, grouped or flat episode lists, and
play stages from Animeko's json-api source type. No source-supplied scripts
run here. The subscription/configuration is cached briefly, never the
provider's expiring stream address. No JIMI session headers enter this module.
"""

import ipaddress
import json
import math
import re
import time
import unicodedata
from collections import OrderedDict
from datetime import date, timedelta
from functools import lru_cache
from http.client import HTTPException
from pathlib import Path
from threading import BoundedSemaphore, RLock
from typing import TypeAlias, TypedDict
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


DEFAULT_SUBSCRIPTION = "https://sub.creamycake.org/v1/css1.json"
_BANGUMI = "https://api.bgm.tv/v0/"
_AGENT = "JIMI/2.0 (Android; Oxygen)"
_MAX_JSON = 2 * 1024 * 1024
_PAGE = 40
_SEARCH_PAGE = 12
_RECOMMENDATION_PAGE = 20
_MAX_COVER = 2 * 1024 * 1024
_COVER_CACHE_BYTES = 4 * 1024 * 1024
_COVER_BUDGET_SECONDS = 20
_cover_cache = OrderedDict()
_thumbnail_cache = OrderedDict()
_THUMBNAIL_CACHE_BYTES = 1536 * 1024
_THUMBNAIL_MAX = 96 * 1024
_subject_cache = OrderedDict()
_cover_cache_lock = RLock()
_cover_download_slots = BoundedSemaphore(2)
_COVER_PATH = re.compile(r"/(?:r/[0-9]{1,4}/)?pic/cover/[lcmsg]/[a-zA-Z0-9_/.-]+\.(?:jpe?g|png|webp)\Z", re.IGNORECASE)
_FIELD = re.compile(r"\.([\w-]+)|\[\*\]")
_VARIABLE = re.compile(r"\{([a-zA-Z][a-zA-Z0-9]*)\}")


CoverSource: TypeAlias = bytes | str  # 解码器接受图片字节或原生组件返回的本地路径。


class CatalogStats(TypedDict, total=False):
    air_date: str
    score: float
    collection_count: int


class AnimeItem(CatalogStats, total=False):
    """公开目录快照。无效收藏返回空字典，非空快照一定带作品编号和标题。"""

    subject_id: int
    title: str
    text: str
    cover_url: str
    genres: list[str]
    recommendation_source: str
    nsfw: bool
    requires_reveal: bool  # 只对本次原生搜索有效，不能写回收藏。
    id: str
    kind: str
    episode_id: int | None


class Episode(TypedDict, total=False):
    id: int
    subject_id: int
    sort: float | None
    ep: float | None
    name: str
    type: int


class SourceError(ValueError):
    """A presentable catalogue, configuration or provider error."""


def _https(raw):
    if not isinstance(raw, str) or len(raw) > 8192 or re.search(r"[\s\\\x00-\x1f\x7f]", raw):
        raise SourceError("片源地址无效")
    try:
        parsed = urlsplit(raw)
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
        if (parsed.scheme != "https" or not host or parsed.username is not None
                or parsed.password is not None or port == 0 or "%" in parsed.netloc):
            raise ValueError
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if ("." not in host or host.endswith((".localhost", ".local", ".internal"))
                    or re.fullmatch(r"[\d.]+", host)):
                raise ValueError
        else:
            if not address.is_global:
                raise ValueError
    except ValueError as exc:
        raise SourceError("请使用公开的 HTTPS 片源地址") from exc
    return raw


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _https(newurl)
        if req.origin_req_host != urlsplit(newurl).netloc or req.data is not None:
            raise SourceError("片源接口重定向到了不同地址，请更新订阅")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read(url, *, body=None, headers=None, timeout=7):
    request = Request(_https(url), data=body, headers={"User-Agent": _AGENT, "Accept": "application/json", **(headers or {})})
    try:
        with build_opener(_Redirect()).open(request, timeout=timeout) as response:
            data = response.read(_MAX_JSON + 1)
        if len(data) > _MAX_JSON:
            raise SourceError("片源接口返回的数据过大")
        return json.loads(data)
    except HTTPError as exc:
        exc.close()
        raise SourceError(f"片源接口返回 HTTP {exc.code}") from None
    except (URLError, OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise SourceError("暂时无法读取片源接口，请重试") from None


def episodes(subject_id: int, offset: int = 0) -> tuple[list[Episode], int | None]:
    """Fetch one page of the work's main episodes, keeping the actual Bangumi IDs."""
    subject_id, offset = int(subject_id), max(0, int(offset))
    if subject_id <= 0:
        raise SourceError("番剧缺少有效的条目编号")
    query = urlencode({"subject_id": subject_id, "type": 0, "limit": _PAGE, "offset": offset})
    data = _read(_BANGUMI + "episodes?" + query)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise SourceError("番剧目录暂时无法读取")
    rows: list[Episode] = []
    for row in data["data"][:_PAGE]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), int) or row["id"] < 1:
            continue
        rows.append({"id": row["id"], "subject_id": subject_id, "sort": row.get("sort"), "ep": row.get("ep"),
                     "name": str(row.get("name_cn") or row.get("name") or "")[:250], "type": row.get("type", 0)})
    end = offset + min(len(data["data"]), _PAGE)
    total = data.get("total")
    more = end > offset and (end < total if isinstance(total, int) else end == offset + _PAGE)
    return rows, end if more else None


@lru_cache(maxsize=40)
def _names(subject_id: int, hour: int) -> tuple[str, ...]:
    data = _read(_BANGUMI + f"subjects/{subject_id}")
    if not isinstance(data, dict):
        return ()
    return tuple(dict.fromkeys(s.strip() for s in (data.get("name_cn"), data.get("name")) if isinstance(s, str) and s.strip()))


def subject_names(subject_id: int) -> tuple[str, ...]:
    """Canonical display and original titles for a recommendation with a custom name."""
    return _names(int(subject_id), int(time.monotonic() // 3600))


def cover_url(value: object) -> str:
    """Allow only HTTPS catalogue covers hosted on Bangumi's own image CDN."""
    if not isinstance(value, str) or len(value) > 1024 or not value.startswith("https://lain.bgm.tv/"):
        return ""
    path = value.removeprefix("https://lain.bgm.tv")
    if _COVER_PATH.fullmatch(path) and not any(part in (".", "..") for part in path.split("/")):
        return value
    return ""


def _cover_address(value: str, width: int = 800) -> str:
    address = cover_url(value)
    if not address:
        raise SourceError("封面地址无效")
    path = address.removeprefix("https://lain.bgm.tv")
    path = re.sub(r"^/r/[0-9]{1,4}", "", path)
    return f"https://lain.bgm.tv/r/{width}" + path


def _static_medium_cover(address: str) -> str:
    path = urlsplit(address).path
    return "https://lain.bgm.tv" + re.sub(r"^(?:/r/[0-9]{1,4})?/pic/cover/[lcmsg]/", "/pic/cover/m/", path)


def _cover_key(value: int | str) -> int | str | None:
    if type(value) is int and value > 0:
        return value
    return _cover_address(value) if cover_url(value) else None


def _cached_poster(cache, key):
    with _cover_cache_lock:
        data = cache.get(key)
        if isinstance(data, str) and not Path(data).is_file():
            cache.pop(key, None)
            return None
        if data is not None:
            cache.move_to_end(key)
        return data


def cached_cover(url_or_subject: int | str) -> CoverSource | None:
    """Return an available local poster without initiating a request."""
    return _cached_poster(_cover_cache, _cover_key(url_or_subject))


def invalidate_cover(url_or_subject: int | str) -> None:
    """Discard a cover rejected by the device decoder so retry downloads it."""
    address = _cover_key(url_or_subject)
    with _cover_cache_lock:
        _cover_cache.pop(address, None)


def _remember_cover(key: int | str, data: CoverSource) -> None:
    # 同时限制条目数与字节总量。只控张数时几张大图就能挤占大量内存；
    # 插入、刷新最近使用顺序和淘汰必须在同一把锁里完成，搜索与首页会并发访问。
    with _cover_cache_lock:
        _cover_cache[key] = data
        _cover_cache.move_to_end(key)
        while len(_cover_cache) > 16 or sum(map(len, _cover_cache.values())) > _COVER_CACHE_BYTES:
            _cover_cache.popitem(last=False)


def is_native_poster(data: object, limit: int) -> bool:
    if isinstance(data, str):
        return Path(data).is_absolute() and Path(data).is_file()
    if not isinstance(data, bytes) or not 4 < len(data) <= limit:
        return False
    return (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")
            or data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"IEND\xae\x42\x60\x82")
            or len(data) >= 20 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
            and int.from_bytes(data[4:8], "little") + 8 == len(data))


def remember_animeko_cover(subject: int, data: CoverSource) -> CoverSource | None:
    if type(subject) is not int or subject <= 0 or not is_native_poster(data, 180 * 1024):
        return None
    _remember_cover(subject, data)
    return data


def cached_thumbnail(subject: int) -> CoverSource | None:
    return _cached_poster(_thumbnail_cache, subject)


def remember_thumbnail(subject: int, data: CoverSource) -> CoverSource:
    with _cover_cache_lock:
        _thumbnail_cache[subject] = data
        _thumbnail_cache.move_to_end(subject)
        while len(_thumbnail_cache) > 64 or sum(map(len, _thumbnail_cache.values())) > _THUMBNAIL_CACHE_BYTES:
            _thumbnail_cache.popitem(last=False)
    return data


def invalidate_thumbnail(subject: int) -> None:
    with _cover_cache_lock:
        _thumbnail_cache.pop(subject, None)


class _CoverRedirect(HTTPRedirectHandler):
    """The subject-image API redirects to its CDN, including a generic icon when no art exists."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not cover_url(newurl):
            raise SourceError("番剧没有可用的封面")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def load_thumbnail(subject: int, url: str) -> CoverSource:
    """Fetch the small catalogue variant on this device, including for older saved items without a URL."""
    if type(subject) is not int or not 0 < subject <= 2147483647:
        raise SourceError("番剧编号无效")
    hit = cached_thumbnail(subject)
    if hit is not None:
        return hit
    subject_image = f"{_BANGUMI}subjects/{subject}/image?type="
    # The small subject-image redirect can reach the same dynamic resizer as /r/200.
    # Offer the static CDN path its own time budget before doing another lookup by ID.
    if cover_url(url):
        candidates = (_cover_address(url, 200), _static_medium_cover(url), subject_image + "small")
    else:
        candidates = (subject_image + "small", subject_image + "medium")
    deadline = time.monotonic() + 12
    for index, address in enumerate(candidates):
        attempt_deadline = min(deadline, time.monotonic() + 4) if index < len(candidates) - 1 else deadline
        try:
            data = _read_cover(address, attempt_deadline, limit=_THUMBNAIL_MAX)
            return remember_thumbnail(subject, data)
        except SourceError as exc:
            failure = exc
    raise failure


def load_subject_cover(subject: int) -> tuple[bytes, str]:
    """Resolve a full feed poster by ID in one public image request, without reading the synopsis."""
    if type(subject) is not int or not 0 < subject <= 2147483647:
        raise SourceError("番剧编号无效")
    deadline = time.monotonic() + _COVER_BUDGET_SECONDS
    endpoint = f"{_BANGUMI}subjects/{subject}/image?type="
    try:
        data, url = _read_cover(endpoint + "medium", deadline, include_url=True)
    except SourceError:
        data, url = _read_cover(endpoint + "common", deadline, include_url=True)
    _remember_cover(subject, data)
    return data, url


def load_cover(url: str) -> CoverSource:
    """Read a bounded image from Bangumi's own CDN, without account headers."""
    address = _cover_address(url)
    hit = cached_cover(address)
    if hit is not None:
        return hit
    with _cover_download_slots:
        return _download_cover(address)


def _download_cover(address: str) -> CoverSource:
    hit = cached_cover(address)
    if hit is not None:
        return hit
    # Match Animeko's standard size first. The static variant skips the CDN resizer.
    deadline = time.monotonic() + _COVER_BUDGET_SECONDS
    candidates = (_cover_address(address, 400), _static_medium_cover(address), address)
    for index, candidate in enumerate(candidates):
        attempt_deadline = min(deadline, time.monotonic() + 6) if index < len(candidates) - 1 else deadline
        try:
            data = _read_cover(candidate, attempt_deadline)
            break
        except SourceError as exc:
            failure = exc
    else:
        raise SourceError(f"{failure}，可点击重试") from None
    _remember_cover(address, data)
    return data


def _read_cover(address, deadline, *, limit=_MAX_COVER, include_url=False):
    headers = {"User-Agent": _AGENT, "Accept": "image/jpeg,image/png,image/webp",
               "Accept-Encoding": "identity", "Referer": "https://bgm.tv/"}
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SourceError("封面下载超时")
        with build_opener(_CoverRedirect()).open(Request(address, headers=headers), timeout=min(8, remaining)) as response:
            final_url = cover_url(response.geturl())
            if not final_url:
                raise SourceError("封面重定向地址无效")
            content_type = response.headers.get_content_type()
            if content_type not in {"image/jpeg", "image/jpg", "image/png", "image/webp"}:
                raise SourceError("封面接口没有返回图片")
            length = response.headers.get("Content-Length")
            if length is not None:
                if not re.fullmatch(r"[0-9]{1,8}", length) or not 0 < int(length) <= limit:
                    raise SourceError("封面图片大小无效")
                length = int(length)
            chunks, size = [], 0
            # HTTPResponse.read1 performs one underlying read, allowing the
            # deadline to be checked between socket reads even on a slow stream.
            while True:
                if time.monotonic() >= deadline:
                    raise SourceError("封面下载超时")
                chunk = response.read1(min(64 * 1024, limit + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise SourceError("封面图片大小无效")
                chunks.append(chunk)
            data = b"".join(chunks)
            if length is not None and len(data) != length:
                raise SourceError("封面图片下载不完整")
        if not data or len(data) > limit:
            raise SourceError("封面图片大小无效")
        jpeg = data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9")
        png = data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"\x49\x45\x4e\x44\xae\x42\x60\x82")
        webp = (len(data) >= 20 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
                and int.from_bytes(data[4:8], "little") + 8 == len(data))
        if not ((jpeg and content_type in {"image/jpeg", "image/jpg"})
                or (png and content_type == "image/png") or (webp and content_type == "image/webp")):
            raise SourceError("封面图片格式无效")
    except HTTPError as exc:
        exc.close()
        raise SourceError(f"封面接口返回 HTTP {exc.code}") from None
    except (URLError, OSError, HTTPException):
        raise SourceError("封面暂时无法下载") from None
    return (data, final_url) if include_url else data


def catalog_stats(air_date: object = None, score: object = None, collection_count: object = None) -> CatalogStats:
    """Only carry real catalogue metrics. Older records simply omit them."""
    stats: CatalogStats = {}
    if isinstance(air_date, str) and (date := re.fullmatch(r"([1-9]\d{3})-(\d{1,2})(?:-\d{1,2})?", air_date)):
        month = int(date[2])
        if 1 <= month <= 12:
            stats["air_date"] = f"{date[1]}-{month:02d}"
    try:
        rating = float(score)
    except (TypeError, ValueError, OverflowError):
        rating = 0
    if not isinstance(score, bool) and 0 < rating <= 10:
        stats["score"] = round(rating, 1)
    if type(collection_count) is int and collection_count > 0:
        stats["collection_count"] = collection_count
    return stats


# 收藏的是作品入口，跨页面依靠 subject_id 定位。分享、搜索和推荐流可能给同一作品
# 不同的标题或帖子编号，不能拿这些可变字段做收藏去重键。
def favorite_payload(post: object) -> AnimeItem:
    """Keep the public title snapshot independently of post IDs and player accounts."""
    from jimi_interest_catalog import catalog_genres

    if not isinstance(post, dict):
        return {}
    subject = post.get("subject_id")
    if type(subject) is not int or not 0 < subject <= 2147483647:
        return {}
    title, text = post.get("title"), post.get("text")
    genres = catalog_genres(post.get("genres") or post.get("tags"))
    return {
        "subject_id": subject,
        "title": (title.strip() if isinstance(title, str) else "")[:200] or "番剧",
        "text": text.strip()[:700] if isinstance(text, str) else "",
        **({"nsfw": True} if post.get("nsfw") is True else {}),
        **({"genres": list(genres)} if genres else {}),
        "cover_url": cover_url(post.get("cover_url")),
        **catalog_stats(post.get("air_date"), post.get("score"), post.get("collection_count")),
        **({"recommendation_source": "shared_card"} if post.get("recommendation_source") == "shared_card" else {}),
    }


def _catalog_item(row: object) -> AnimeItem | None:
    if not isinstance(row, dict) or type(row.get("id")) is not int or not 0 < row["id"] <= 2147483647:
        return None
    if row.get("type") != 2 or row.get("nsfw") is True:
        return None
    title = next((v.strip() for v in (row.get("name_cn"), row.get("name"))
                  if isinstance(v, str) and v.strip()), "")
    if not title:
        return None
    images = row.get("images")
    cover = ""
    if isinstance(images, dict):
        cover = next((url for key in ("large", "common", "medium", "small")
                      if (url := cover_url(images.get(key)))), "")
    text = row.get("summary")
    rating, collection = row.get("rating"), row.get("collection")
    totals = [collection.get(k) for k in ("wish", "collect", "doing", "on_hold", "dropped")] if isinstance(collection, dict) else []
    count = sum(n for n in totals if type(n) is int and n >= 0)
    from jimi_interest_catalog import catalog_genres
    genres = tuple(dict.fromkeys((*catalog_genres(row.get("meta_tags")), *catalog_genres(row.get("tags")))))[:4]
    return {"subject_id": row["id"], "title": title[:200],
            "text": text.strip()[:700] if isinstance(text, str) else "", "cover_url": cover,
            **({"genres": list(genres)} if genres else {}),
            **catalog_stats(row.get("date"), rating.get("score") if isinstance(rating, dict) else None, count)}


def _catalog_subject(subject_id: int, hour: int) -> AnimeItem | None:
    key = subject_id, hour
    with _cover_cache_lock:
        item = _subject_cache.get(key)
        if item is not None:
            _subject_cache.move_to_end(key)
            return item
    item = _catalog_item(_read(_BANGUMI + f"subjects/{subject_id}"))
    # A temporary partial response must not pin an empty cover for an hour.
    if item and item.get("cover_url"):
        with _cover_cache_lock:
            _subject_cache[key] = item
            _subject_cache.move_to_end(key)
            while len(_subject_cache) > 72:
                _subject_cache.popitem(last=False)
    return item


def subject_metadata(subject_id: int) -> AnimeItem:
    """Cover and synopsis for one public anime, cached as a small record."""
    if type(subject_id) is not int or not 0 < subject_id <= 2147483647:
        return {}
    item = _catalog_subject(subject_id, int(time.monotonic() // 3600))
    return dict(item) if item and item["subject_id"] == subject_id else {}


def search_subjects(keyword: str) -> list[AnimeItem]:
    """Search public Bangumi anime and return safe, launchable subject IDs."""
    # 这里只按给定关键词查询公共目录。若点“第二季”实际提交成了第一季，
    # 先比对搜索框 accept 的值，再查这里的入参。结果按条目 ID 去重，不能按片名折叠。
    keyword = keyword.strip() if isinstance(keyword, str) else ""
    if not keyword or len(keyword) > 100 or "\0" in keyword:
        return []
    payload = json.dumps({"keyword": keyword, "sort": "match", "filter": {"type": [2], "nsfw": False}},
                         ensure_ascii=False).encode("utf-8")
    result = _read(_BANGUMI + f"search/subjects?limit={_SEARCH_PAGE}", body=payload,
                   headers={"Content-Type": "application/json"})
    if not isinstance(result, dict) or not isinstance(result.get("data"), list):
        raise SourceError("番剧搜索结果暂时无法读取")
    items = {}
    for row in result["data"][:_SEARCH_PAGE]:
        item = _catalog_item(row)
        if item:
            items.setdefault(item["subject_id"], item)
    return list(items.values())


@lru_cache(maxsize=16)
def _recommendation_page(source, offset, today, _cache_window):
    # Bangumi accepts an empty keyword for a filtered browse. Recent titles
    # are ordered by interest so last night's shorts do not dominate the pool.
    filters = {"type": [2], "nsfw": False, "air_date": [f"<{today + timedelta(days=1)}"]}
    if source == "recent":
        filters["air_date"].insert(0, f">={today - timedelta(days=120)}")
        sort = "heat"
    else:
        filters.update(rating=[">=8"], rating_count=[">=100"])
        sort = "score"
    query = urlencode({"limit": _RECOMMENDATION_PAGE, "offset": offset})
    payload = json.dumps({"keyword": "", "sort": sort, "filter": filters}).encode("utf-8")
    result = _read(_BANGUMI + "search/subjects?" + query, body=payload,
                   headers={"Content-Type": "application/json"})
    if not isinstance(result, dict) or not isinstance(result.get("data"), list):
        raise SourceError("番剧推荐目录暂时无法读取")

    raw_items = result["data"][:_RECOMMENDATION_PAGE]
    items = {}
    for row in raw_items:
        item = _catalog_item(row)
        if item and row.get("nsfw") is False and item["cover_url"]:
            items.setdefault(item["subject_id"], item)
    # Offsets refer to upstream records, including entries discarded above.
    end = offset + len(raw_items)
    total = result.get("total")
    more = bool(raw_items) and (end < total if type(total) is int else len(raw_items) == _RECOMMENDATION_PAGE)
    return tuple(items.values()), end if more else None


def browse_recommended_anime(source: str, offset: int = 0) -> tuple[list[AnimeItem], int | None]:
    """Return one local discovery page of recently aired or highly rated Animeko entries."""
    # recent 和 ranked 各自分页。日期和半小时窗口都参与缓存键，翻页应沿用返回的
    # next_offset；下方复制每条记录，避免首页增添收藏状态时污染缓存里的公共目录。
    if source not in ("recent", "ranked") or type(offset) is not int or offset < 0:
        raise SourceError("番剧推荐分页无效")
    rows, next_offset = _recommendation_page(source, offset, date.today(), int(time.monotonic() // 1800))
    return [dict(row) for row in rows], next_offset


@lru_cache(maxsize=3)
def _manifest(url, period):
    data = _read(url)
    if not isinstance(data, dict) or data.get("schemaVersion") != 2 or not isinstance(data.get("mediaSources"), list):
        raise SourceError("订阅格式不受支持，请使用 v2 数据源订阅")
    return data


def subscription_document(url: str = DEFAULT_SUBSCRIPTION) -> dict:
    """Read-only cached catalogue shared by JSON and HTML source adapters."""
    return _manifest(_https(url), int(time.monotonic() // 900))


def _subscription(data):
    sources = []
    for source in data["mediaSources"][:120]:
        if not isinstance(source, dict) or source.get("factoryId") != "json-api" or source.get("version", 1) != 1:
            continue
        args = source.get("arguments", {})
        if not isinstance(args, dict):
            continue
        config = args.get("searchConfig")
        if isinstance(config, dict) and all(isinstance(config.get(k), dict) for k in ("search", "subject")):
            sources.append((str(args.get("name") or source.get("id") or "播放源")[:100], config))
    if not sources:
        raise SourceError("该订阅没有可用的 JSON API 数据源")
    return tuple(sources[:4])


def _select(obj, path):
    """Small, non-executable JSONPath subset: $, $.key, $.list[*], $[*].key."""
    if not isinstance(path, str) or not path.startswith("$") or len(path) > 200:
        raise SourceError("数据源使用了暂不支持的字段规则")
    values = [obj]
    pos = 1
    while pos < len(path):
        step = _FIELD.match(path, pos)
        if not step:
            raise SourceError("数据源使用了暂不支持的字段规则")
        key = step.group(1)
        if key is None:
            values = [item for value in values if isinstance(value, list) for item in value][:4000]
        else:
            values = [value[key] for value in values if isinstance(value, dict) and key in value]
        pos = step.end()
    return values


def _value(obj, path):
    values = _select(obj, path)
    if values and isinstance(values[0], (str, int, float)) and not isinstance(values[0], bool):
        return str(values[0]).strip()
    return ""


def _items(obj, path):
    selected = _select(obj, path)
    if len(selected) == 1 and isinstance(selected[0], list):
        return selected[0]
    return selected


def _fill(template, variables, transform):
    def replace(match):
        key = match[1]
        if key not in variables:
            raise SourceError("片源配置引用了不支持的参数")
        return transform(str(variables[key]))
    return _VARIABLE.sub(replace, str(template))


class _Calls:
    """Bound one user action and honour each provider's declared request interval."""
    def __init__(self, deadline, config):
        self.deadline = deadline
        self.last = 0.
        self.remaining = 12
        self.config = config

    def stage(self, stage, variables):
        spec = stage.get("request") or {}
        base = _https(self.config.get("baseUrl", ""))
        if not spec.get("url"):
            raise SourceError("片源请求地址为空")
        url = _https(urljoin(base, _fill(spec["url"], variables, lambda s: quote(s, safe=""))))
        if urlsplit(base).netloc != urlsplit(url).netloc:
            raise SourceError("跨站片源请求需要单独的配置")
        interval = float(self.config.get("requestInterval", 1000)) / 1000
        if not math.isfinite(interval) or interval > 8:
            raise SourceError("片源请求间隔超出限制")
        pause = max(0, self.last + interval - time.monotonic())
        remaining = self.deadline - time.monotonic() - pause
        if self.remaining <= 0 or remaining < .2:
            raise SourceError("片源查询超时，请重试")
        if pause:
            time.sleep(pause)
        self.last = time.monotonic()
        self.remaining -= 1
        headers = {}
        for header in (self.config.get("headers", ""), spec.get("headers", "")):
            for line in str(header).splitlines():
                key, sep, value = line.partition(":")
                if sep and key.strip().lower() in {"authorization", "apikey", "x-api-key", "origin", "referer", "accept"}:
                    value = _fill(value.strip(), variables, str)
                    if "\n" in value or "\r" in value:
                        raise SourceError("片源请求头无效")
                    headers[key.strip()] = value
        method = spec.get("method", "GET")
        body = None
        if method == "POST":
            json_body = _fill(spec.get("body") or "{}", variables, lambda s: json.dumps(s, ensure_ascii=False)[1:-1])
            body = json.dumps(json.loads(json_body), ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"
        elif method != "GET":
            raise SourceError("片源请求方式不受支持")
        return _read(url, body=body, headers=headers, timeout=min(7, remaining))


def _title(name):
    return "".join(c for c in unicodedata.normalize("NFKC", str(name)).casefold() if c.isalnum())


def _find_subject(calls, search, titles):
    wanted = {_title(title) for title in titles}
    for title in titles:
        result = calls.stage(search, {"keyword": title, "page": 1, "pageSize": min(100, int(search.get("pageSize", 20)))})
        matches = {}
        for row in _items(result, search.get("selectItems", "$[*]")):
            primary_name = _value(row, search.get("selectName", "$.title"))
            names = [primary_name]
            if search.get("selectAliases"):
                for value in _select(row, search["selectAliases"]):
                    names.extend(value if isinstance(value, list) else [value])
            if any(isinstance(name, str) and _title(name) in wanted for name in names):
                identifier = _value(row, search.get("selectId", "$.id"))
                if identifier:
                    url = _fill(search.get("subjectUrlTemplate", ""), {"id": identifier}, str)
                    matches[identifier] = {"id": identifier, "name": primary_name, "url": url}
        if len(matches) == 1:
            return next(iter(matches.values()))
    return None


def _channels(subject, detail):
    how = subject.get("channelFormatId", "none")
    if how == "grouped":
        group = subject.get("channelFormatGrouped", {})
        return [(_value(channel, group.get("selectChannelName", "$.name")), channel)
                for channel in _items(detail, group.get("selectChannels", "$.lines[*]"))]
    if how in ("none", "no-channel"):
        return [("", detail)]
    raise SourceError("片源线路格式暂不支持")


def _same_episode(row, fields, episode):
    raw = _value(row, fields.get("selectSort", "$.episode_number"))
    kind = _value(row, fields["selectType"]) if fields.get("selectType") else ""
    if kind:
        mapping = dict(line.split("=", 1) for line in fields.get(
            "typeMapping", "main=MainStory\nsp=SP\nova=OVA\nmovie=MainStory"
        ).splitlines() if "=" in line)
        if mapping.get(kind.lower(), kind).casefold() != "mainstory":
            return False
    try:
        return math.isfinite(float(raw)) and float(raw) == float(episode["sort"])
    except (KeyError, TypeError, ValueError):
        return False


def _candidates(answer, play):
    rows = _items(answer, play["selectCandidates"]) if play.get("selectCandidates") else [answer]
    channel_path = play.get("selectCandidateChannel")
    return [(_value(item, channel_path).casefold() if channel_path else "", _value(item, play.get("selectVideoUrl", "$.url")))
            for item in rows[:64]]


def _streams(name, config, calls, selected, episode):
    subject = config["subject"]
    detail = calls.stage(subject, selected)
    fields = subject.get("episodes", {})
    play = config.get("play", {})
    output, replies = {}, {}
    for channel, group in _channels(subject, detail)[:12]:
        for row in _items(group, fields.get("selectEpisodes", "$[*]")):
            if not _same_episode(row, fields, episode):
                continue
            episode_id = _value(row, fields.get("selectId", "$.id"))
            if not episode_id:
                continue
            url = _value(row, fields["selectVideoUrl"]) if fields.get("selectVideoUrl") else ""
            raw_name = _value(row, fields.get("selectName", "$.title"))
            variables = {"id": episode_id, "subjectId": selected["id"], "subjectName": selected["name"],
                         "subjectUrl": selected["url"], "channel": channel, "channelMatch": channel}
            variables["url"] = _fill(fields.get("episodeUrlTemplate", ""), variables, str)
            variables["name"] = _fill(fields.get("nameTemplate", "{sort} {name}"),
                                      {"sort": episode["sort"], "name": raw_name, "id": episode_id}, str).strip()
            if not url and play.get("request"):
                key = (episode_id, channel) if "{channel" in str(play["request"]) else (episode_id, "")
                if key not in replies:
                    replies[key] = _candidates(calls.stage(play, variables), play)
                candidates = replies[key]
                if channel and play.get("selectCandidateChannel"):
                    matched = [item for item in candidates if item[0] == channel.casefold()]
                    candidates = matched or (candidates if play.get("fallbackToFirstCandidate", True) else [])
                if candidates:
                    url = candidates[0][1]
            if url:
                try:
                    url = _https(url)
                    referer = _https(_fill(play["referer"], variables, str)) if play.get("referer") else ""
                except SourceError:
                    continue
                source = {"name": " · ".join(filter(None, [name, channel])), "url": url}
                if referer:
                    source["referer"] = referer
                output.setdefault(url, source)
            break
    return list(output.values())


def discover(title: str, episode: Episode, subscription_url: str = DEFAULT_SUBSCRIPTION, *,
             aliases: tuple[str, ...] = ()) -> list[dict[str, str]]:
    """Resolve fresh streams when an episode is chosen; never return a different season."""
    titles = tuple(dict.fromkeys(s.strip()[:180] for s in (title, *aliases) if isinstance(s, str) and _title(s)))[:3]
    if not titles or not isinstance(episode, dict) or episode.get("type", 0) != 0:
        return []
    deadline = time.monotonic() + 22
    sources = _subscription(subscription_document(subscription_url))
    streams = {}
    error = None
    completed = False
    for name, config in sources:
        calls = _Calls(deadline, config)
        try:
            selected = _find_subject(calls, config["search"], titles)
            if selected:
                for stream in _streams(name, config, calls, selected, episode):
                    streams.setdefault(stream["url"], stream)
            completed = True
        except SourceError as exc:
            error = exc
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            error = SourceError("该片源配置不兼容")
        if time.monotonic() >= deadline:
            break
    if not streams and error and not completed:
        raise error
    return list(streams.values())
