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
from functools import lru_cache
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


DEFAULT_SUBSCRIPTION = "https://sub.creamycake.org/v1/css1.json"
_BANGUMI = "https://api.bgm.tv/v0/"
_AGENT = "JIMI/2.0 (Android; Oxygen)"
_MAX_JSON = 2 * 1024 * 1024
_PAGE = 40
_FIELD = re.compile(r"\.([\w-]+)|\[\*\]")
_VARIABLE = re.compile(r"\{([a-zA-Z][a-zA-Z0-9]*)\}")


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


def episodes(subject_id, offset=0):
    """Fetch one page of the work's main episodes, keeping the actual Bangumi IDs."""
    subject_id, offset = int(subject_id), max(0, int(offset))
    if subject_id <= 0:
        raise SourceError("番剧缺少有效的 Bangumi 条目编号")
    query = urlencode({"subject_id": subject_id, "type": 0, "limit": _PAGE, "offset": offset})
    data = _read(_BANGUMI + "episodes?" + query)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise SourceError("Bangumi 剧集目录格式异常")
    rows = []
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
def _names(subject_id, hour):
    data = _read(_BANGUMI + f"subjects/{subject_id}")
    if not isinstance(data, dict):
        return ()
    return tuple(dict.fromkeys(s.strip() for s in (data.get("name_cn"), data.get("name")) if isinstance(s, str) and s.strip()))


def subject_names(subject_id):
    """Canonical display and original titles for a recommendation with a custom name."""
    return _names(int(subject_id), int(time.monotonic() // 3600))


@lru_cache(maxsize=3)
def _manifest(url, period):
    data = _read(url)
    if not isinstance(data, dict) or data.get("schemaVersion") != 2 or not isinstance(data.get("mediaSources"), list):
        raise SourceError("订阅格式不受支持，需要 Animeko v2 数据源订阅")
    return data


def subscription_document(url=DEFAULT_SUBSCRIPTION):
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
        raise SourceError("该订阅没有可用的 Animeko JSON API 数据源")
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


def discover(title, episode, subscription_url=DEFAULT_SUBSCRIPTION, *, aliases=()):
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
            error = SourceError("该 Animeko 片源配置不兼容")
        if time.monotonic() >= deadline:
            break
    if not streams and error and not completed:
        raise error
    return list(streams.values())
