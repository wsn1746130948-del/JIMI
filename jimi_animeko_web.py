"""Resolve declarative Animeko web-selector episode links on the phone.

Only static search and episode HTML is read. Normal episode links are opened
as the provider's own page; a link explicitly pointing at media is returned
for the native player. No WebView interception or provider scripts run here.
"""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from hashlib import sha256
import json
import math
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import Request, build_opener

from bs4 import BeautifulSoup
from soupsieve import SelectorSyntaxError

import jimi_animeko as ani


_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="animeko-pages")
_SLOTS = threading.BoundedSemaphore(6)
_CACHE = OrderedDict()
_LOCK = threading.Lock()
_MAX_HTML = 480 * 1024
_STREAM = re.compile(r"\.(?:m3u8|mp4|m4v|webm|mov|mkv)$", re.I)

# The subscription is editable by a third party. Interpret supported upstream
# expressions via fixed, trusted patterns only (no unbounded user regexes).
_EP_RULES = {
    "", r"第\s*(?<ep>.+)\s*[话集]", r"第\s*(?<ep>.+)\s*[话話集]", r"第\s*(?<ep>\d+)",
    r"(第\s*(?<ep>.+)\s*[话集])|(\d+)", r"(?<ep>(?:SP\s\d+|\d+))",
    r"^(?:第\s*)?(?<ep>\d+(?:\.\d+)?)(?:\s*[话集])?$", r"(?<ep>\d+)", r"^(?<ep>\d+)$",
}
_EP_NUMBER = re.compile(r"(?:第\s*|EP(?:ISODE)?\.?\s*|#\s*)?(\d{1,5}(?:\.\d{1,2})?)\s*[话話集]?", re.I)


def _cached(key, load):
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] > now:
            _CACHE.move_to_end(key)
            return hit[1]
    result = load()
    with _LOCK:
        _CACHE[key] = (time.monotonic() + 180, result)
        _CACHE.move_to_end(key)
        while len(_CACHE) > 36:
            _CACHE.popitem(last=False)
    return result


def _html(url, deadline):
    remaining = deadline - time.monotonic()
    if remaining < .2:
        raise ani.SourceError("网页片源查询超时")
    req = Request(ani._https(url), headers={"User-Agent": ani._AGENT, "Accept": "text/html, application/xhtml+xml"})
    try:
        with build_opener(ani._Redirect()).open(req, timeout=min(4, remaining)) as reply:
            if reply.headers.get_content_type() not in {"text/html", "application/xhtml+xml"}:
                raise ani.SourceError("网页片源没有返回 HTML")
            encoding = reply.headers.get_content_charset()
            data = bytearray()
            while len(data) <= _MAX_HTML and time.monotonic() < deadline:
                chunk = reply.read1(min(32768, _MAX_HTML + 1 - len(data)))
                if not chunk:
                    return BeautifulSoup(bytes(data), "html.parser", from_encoding=encoding)
                data.extend(chunk)
    except HTTPError as exc:
        exc.close()
        raise ani.SourceError(f"网页片源返回 HTTP {exc.code}") from None
    except (URLError, OSError, LookupError, RecursionError):
        raise ani.SourceError("暂时无法读取网页片源") from None
    raise ani.SourceError("网页片源的响应过大或超时")


def _select(node, css, limit=180):
    if not isinstance(css, str) or len(css) > 430 or not css.strip():
        return []
    # Limit pseudo-class complexity. JSoup also accepts unquoted '#id' attribute
    # values, unlike CSS4, so normalize this common subscription spelling.
    if css.count(" ") + css.count(">") > 40 or "(" in re.sub(r":nth-(?:child|of-type)\(\d{1,3}\)", "", css):
        return []
    css = re.sub(r"(\[[\w-]+(?:[~^$*|])?=)(#[\w-]+)\]", r'\1"\2"]', css)
    try:
        return node.select(css, limit=limit)
    except (SelectorSyntaxError, ValueError, RecursionError, NotImplementedError):
        return []


def _label(tag):
    return tag.get_text(" ", strip=True)[:200]


def _pairs(node, labels, links):
    names = _select(node, labels)
    anchors = _select(node, links) if links else names
    # An index mismatch makes all following pairings ambiguous.
    if len(names) == len(anchors):
        yield from zip(names, anchors)


def _url(base, href):
    if not isinstance(href, str) or not href.strip():
        return ""
    try:
        return ani._https(urljoin(base, href.strip()))
    except (ani.SourceError, ValueError):
        return ""


def _subjects(doc, config, base, wanted):
    indexed = config["subjectFormatId"] == "indexed"
    fields = config["selectorSubjectFormatIndexed" if indexed else "selectorSubjectFormatA"]
    candidate = ""
    for node, anchor in _pairs(doc, fields.get("selectNames" if indexed else "selectLists"), fields.get("selectLinks") if indexed else ""):
        if not any(ani._title(value) in wanted for value in (node.get("title") or "", _label(node)) if value):
            continue
        href = anchor.get("href")
        if not href:
            continue
        template = fields.get("linkTemplate")
        url = _url(base, template.replace("{value}", href) if template else href)
        if url and urlsplit(url).netloc == urlsplit(base).netloc:
            if candidate and candidate != url:
                return ""  # Identical title on different subjects (e.g. remakes).
            candidate = url
    return candidate


def _groups(doc, config):
    if config["channelFormatId"] == "no-channel":
        fields = config["selectorChannelFormatNoChannel"]
        yield "", _pairs(doc, fields.get("selectEpisodes"), fields.get("selectEpisodeLinks")), fields
        return
    fields = config["selectorChannelFormatFlattened"]
    names = _select(doc, fields.get("selectChannelNames"), 16)
    lists = _select(doc, fields.get("selectEpisodeLists"), 16)
    for i, group in enumerate(lists):
        name = _label(names[i]) if i < len(names) else ""
        channel_filter = fields.get("matchChannelName", "")
        # Some providers use a literal quality filter rather than a named group.
        match = re.fullmatch(r"\(\.\*([\w\u4e00-\u9fff]{1,20})\.\*\)", channel_filter)
        if match and match[1] not in name:
            continue
        pairs = _pairs(group, fields.get("selectEpisodesFromList"), fields.get("selectEpisodeLinksFromList"))
        yield name, pairs, fields


def _resolve(name, config, titles, episode, deadline):
    wanted = {ani._title(t) for t in titles}
    template = config.get("searchUrl", "")
    if "{keyword}" not in template:
        return []
    uri = urlsplit(template)
    base = ani._https(config.get("rawBaseUrl") or uri._replace(path="/", query="", fragment="").geturl())
    version = sha256(json.dumps(config, ensure_ascii=False, sort_keys=True).encode()).digest()
    opts = config.get("autoMatch") or config
    interval = float(config.get("requestInterval", 1000)) / 1000
    if not math.isfinite(interval) or not 0 <= interval <= 6:
        return []
    last = 0.

    def fetch(url):
        nonlocal last
        delay = last + interval - time.monotonic()
        if time.monotonic() + max(delay, 0) + .2 >= deadline:
            raise ani.SourceError("网页片源查询超时")
        if delay > 0:
            time.sleep(delay)
        last = time.monotonic()
        return _html(url, deadline)

    subject = ""
    for title in titles[:2]:
        keyword = title.split(maxsplit=1)[0] if opts.get("searchUseOnlyFirstWord") else title
        endpoint = ani._https(template.replace("{keyword}", quote(keyword, safe="")))
        subject = _cached(("subject", version, endpoint, tuple(titles)),
                          lambda: _subjects(fetch(endpoint), config, base, wanted))
        if subject:
            break
    if not subject:
        return []
    doc = fetch(subject)
    number = episode.get("sort") if episode.get("sort") is not None else episode.get("ep")
    try:
        number = float(number)
    except (ValueError, TypeError):
        return []
    hits = []
    for channel, pairs, fields in _groups(doc, config):
        if fields.get("matchEpisodeSortFromName", "") not in _EP_RULES:
            continue
        for node, anchor in pairs:
            label = _label(node) or node.get("title", "")
            match = _EP_NUMBER.fullmatch(label)
            if not ((match and float(match[1]) == number) or (number == 1 and label in {"正片", "高清版", "全集电影"})):
                continue
            url = _url(subject, anchor.get("href"))
            if not url:
                continue
            path = urlsplit(url).path
            if path.lower().endswith(".mpd"):
                continue
            source = {"name": f"{name} · {channel}" if channel else name, "url": url}
            if _STREAM.search(path):
                source["referer"] = subject
            elif urlsplit(url).netloc == urlsplit(subject).netloc:
                source["web"] = True
            else:
                continue
            hits.append(source)
            if len(hits) >= 12:
                return hits
    return hits


def discover_pages(title, episode, subscription_url=ani.DEFAULT_SUBSCRIPTION, *, aliases=()):
    """Find a small selection of static website or direct links for this episode."""
    # 这是按剧集匹配静态页面的路径。作品目录检索走 jimi_animeko.search_subjects，
    # 同包播放器又有自己的选源逻辑。排错先确定当前设备实际走到哪个入口。
    if not isinstance(episode, dict) or episode.get("type", 0) != 0:
        return []
    titles = tuple(dict.fromkeys(t.strip()[:160] for t in (*aliases, title) if isinstance(t, str) and t.strip()))[:3]
    if not titles:
        return []
    sources = ani.subscription_document(subscription_url)["mediaSources"]
    deadline = time.monotonic() + 10
    pending = []
    for source in sources[:120]:
        if not isinstance(source, dict) or source.get("factoryId") != "web-selector" or source.get("version", 1) not in (1, 2):
            continue
        args = source.get("arguments")
        config = args.get("searchConfig") if isinstance(args, dict) else None
        if (not isinstance(config, dict) or config.get("subjectFormatId") not in {"a", "indexed"}
                or config.get("channelFormatId") not in {"no-channel", "index-grouped"}):
            continue
        if len(pending) >= 6 or not _SLOTS.acquire(blocking=False):
            break
        job = _POOL.submit(_resolve, str(args.get("name") or "网页片源")[:80], config, titles, episode, deadline)
        job.add_done_callback(lambda _: _SLOTS.release())
        pending.append(job)
    done, timed_out = wait(pending, timeout=max(0., deadline - time.monotonic()))
    for job in timed_out:
        job.cancel()
    hits, errors = {}, 0
    for job in pending:
        if job in done:
            try:
                for entry in job.result():
                    hits.setdefault(entry["url"], entry)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                errors += 1
    if pending and len(timed_out) + errors == len(pending):
        raise ani.SourceError("暂时无法连接网页片源，请稍后重试")
    return list(hits.values())[:18]
