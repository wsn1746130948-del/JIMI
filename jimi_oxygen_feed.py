"""Oxygen's vertical feed. The client keeps a bounded window of post metadata."""
from __future__ import annotations

import asyncio
from functools import lru_cache
import hashlib
import http.client
import json
import logging
import mimetypes
import os
from pathlib import Path
import random
import re
import tempfile
import time
from urllib import error, parse, request
import uuid

import flet as ft

from jimi_anime_card import anime_card
from jimi_server_connection import GATEWAY_ERRORS
from jimi_storage_cleanup import CACHE_GUARD, protect_cache_path
from jimi_ui_components import favorite_list_view

_LIMIT = 12
_PREFETCH_REMAINING = 6
_POST_RECHECK_SECONDS = 60
_ANIME_RECHECK_SECONDS = 15
_ANIME_CACHE_NAME = "oxygen_anime_recommendations"
_ANIME_CACHE_LIMIT = 64
_ANIME_CACHE_BYTES = 160 * 1024
_POSTS_BEFORE_RECOMMENDATIONS = 3
_LOCAL_PREVIEW_DELAY = .45
_FEED_CACHE_NAME = "oxygen_feed"
_FEED_CACHE_LIFETIME = 24 * 60 * 60
_PICTURE_MAX_BYTES = 3 * 1024 * 1024
_PICTURE_CACHE_BYTES = 32 * 1024 * 1024
_CARD_RADIUS = 2
_VIDEO_START_DELAY = .32
_POST_DWELL_DELAY = 1.8
_ID = re.compile(r"[1-9][0-9]{0,18}\Z")
LOGIN_REQUIRED = "当前登录凭据不可用，请重新登录 JIMI 后再试。"
_LOG = logging.getLogger(__name__)


def _local_anime(post):
    return post.get("kind") == "anime" and str(post.get("id", "")).startswith("anime:")


# A known editor or reader can also match posts about the activity it supports.
# General media players do not establish which shows or music the user prefers.
_APP_POST_PURPOSES = (
    (("app_weread", "app_ebook_reading"), ("电子书", "读书笔记", "书单", "阅读器")),
    (("app_ibispaint", "app_digital_drawing"), ("数字绘画", "板绘", "线稿上色", "数位板绘画")),
    (("app_bandlab", "app_music_creation"), ("音乐创作", "编曲", "录音混音")),
    (("app_capcut", "app_video_editing"), ("视频剪辑", "剪辑转场", "卡点剪辑")),
    (("app_pydroid",), ("python开发", "python编程", "python 编程")),
    (("app_duolingo",), ("外语学习", "外语听力", "口语练习")),
    (("app_apple_classical",), ("古典音乐", "交响乐", "室内乐")),
    (("app_xiachufang",), ("菜谱", "家常菜", "快手菜")),
)


# 这里只为本次取回的帖子做局部调整，范围限定在每五条中的前四条。下游 _rank_unread
# 还可以根据推荐引擎返回的新顺序重排，所以排查最终次序要看这两步以及 load 的混排。
def _interest_order(ui, rows):
    """Gently reorder an unread batch only; keep discovery slots and pagination stable."""
    from jimi_interest_catalog import (BASE_LABELS, DETAIL_LABELS, DETAIL_PARENTS, LOCAL_APP_TOPICS,
                                       anime_details, interest_text, text_details)
    from jimi_personalization import local_discovery_city, recommendation_interests, text_category

    if len(rows) < 2:
        return rows
    scores = {(parent, name): score for parent, name, score in recommendation_interests(ui)}
    nearby = local_discovery_city(ui)
    if not scores and not nearby:
        return rows
    broad = {parent: score for (parent, name), score in scores.items() if name == BASE_LABELS.get(parent)}
    app_scores = {key: scores[topic] for key, topic in LOCAL_APP_TOPICS.items() if topic in scores}
    app_terms = {LOCAL_APP_TOPICS[key][1].casefold(): score for key, score in app_scores.items()}
    for keys, terms in _APP_POST_PURPOSES:
        # The exact app is stronger evidence than a related topic.
        related = .65 * max((app_scores.get(key, 0) for key in keys), default=0)
        if related:
            for term in terms:
                app_terms[term] = max(app_terms.get(term, 0), related)
    patterns = [(re.compile((r"(?<![a-z0-9])" if term[0].isascii() else "") + re.escape(term)
                            + (r"(?![a-z0-9])" if term[-1].isascii() else "")), score)
                for term, score in app_terms.items()]

    def affinity(row):
        if row.get("subject_id"):
            labels = anime_details(row)
            parent = "anime"
            exact = scores.get(("anime", row.get("title")), 0) if isinstance(row.get("title"), str) else 0
        else:
            snippet = f"{str(row.get('title') or '')[:120]} {str(row.get('text') or '')[:240]}"
            labels = text_details(snippet)
            parent = text_category(snippet) if broad or nearby else ""
            exact = 0
            if patterns:
                content = interest_text(snippet)
                exact = max((score for pattern, score in patterns if pattern.search(content)), default=0)
            if nearby and (row.get("city") == nearby or (parent in {"travel", "food", "sports"} and nearby in snippet)):
                exact = max(exact, 3)
        return max(exact, broad.get(parent, 0), max((scores.get((DETAIL_PARENTS[tag], DETAIL_LABELS[tag]), 0)
                               for tag in labels), default=0))

    ordered = list(rows)
    for start in range(0, len(rows), 5):
        # Leave the fifth card at its original discovery position.
        ordered[start:start + 4] = sorted(rows[start:start + 4], key=affinity, reverse=True)
    return ordered


def _anime_metadata(rows):
    from jimi_oxygen_anime import favorite_payload

    if not isinstance(rows, list):
        return {}
    items = {}
    for row in rows[-_ANIME_CACHE_LIMIT:]:
        item = favorite_payload(row)
        if item and not item.get("nsfw") and item["cover_url"]:
            del item["text"]
            items[item["subject_id"]] = item
    return items


@lru_cache(maxsize=1)
def _bundled_anime(path):
    try:
        with Path(path).open("rb") as file:
            data = file.read(_ANIME_CACHE_BYTES + 1)
        if len(data) > _ANIME_CACHE_BYTES:
            return {}
        catalogue = json.loads(data)
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(catalogue, dict):
        return {}
    return {**_anime_metadata(catalogue.get("recent")), **_anime_metadata(catalogue.get("ranked"))}


def _download_feed_picture(path, url):
    """Publish only complete preview files and keep disk use bounded across accounts."""
    if path.is_file():
        return
    deadline = time.monotonic() + 9
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with request.urlopen(url, timeout=7) as response:
            if response.headers.get_content_type() not in {"image/jpeg", "image/png", "image/webp", "image/gif"}:
                return
            length = response.headers.get("Content-Length")
            if length is not None and not 0 < int(length) <= _PICTURE_MAX_BYTES:
                return
            with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".partial", delete=False) as stream:
                temporary = Path(stream.name)
                size = 0
                while chunk := response.read1(65536):
                    size += len(chunk)
                    if size > _PICTURE_MAX_BYTES or time.monotonic() > deadline:
                        return
                    stream.write(chunk)
        if size == 0 or (length is not None and size != int(length)):
            return
        with CACHE_GUARD:
            os.replace(temporary, path)
            candidates = []
            used = 0
            count = 0
            for entry in path.parents[1].glob("*/*.img"):
                try:
                    stat = entry.stat()
                except FileNotFoundError:
                    continue
                used += stat.st_size
                count += 1
                if entry != path:
                    candidates.append((stat.st_mtime, stat.st_size, entry))
            for _, amount, entry in sorted(candidates):
                if used <= _PICTURE_CACHE_BYTES and count <= 128:
                    break
                try:
                    entry.unlink()
                except OSError:
                    continue
                used -= amount
                count -= 1
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class _AuthRequired(ValueError):
    pass


class _FeedRefreshRequired(ValueError):
    pass


class _FeedGatewayUnavailable(ConnectionError):
    pass


# 同一会话可能从多处发起转发。已有有效凭据直接复用，服务端拒绝过的值排除在外。
# 多个等待者共用一次验证弹窗，单个调用者页面返回不能连带取消别人的验证。
async def authorize_share(ui, rejected=None):
    """Restore this login's grant, sharing one recovery dialog across pending forwards."""
    session = ui.session
    scope = ui._cache_scope()

    def current():
        return (session is ui.session and scope == ui._cache_scope() and not ui._stopped
                and ui.oxygen_active and ui.feature_enabled("oxygen_share"))

    grant = session.get("oxygen_token") or await ui._load_oxygen_token()
    if not current():
        return ""
    if grant and grant != rejected:
        return grant
    pending = getattr(ui, "_oxygen_grant_prompt", None)
    if pending is not None and pending[0] is session:
        return await asyncio.shield(pending[1])

    result = asyncio.get_running_loop().create_future()
    password = ui.input_field("当前账号密码", password=True)
    status = ft.Text("", color=ui.palette.danger)
    checking = False

    def finish(value=""):
        password.value = ""
        if not result.done():
            result.set_result(value)
        if getattr(ui, "_oxygen_grant_prompt", None) is prompt:
            ui._oxygen_grant_prompt = None

    def close(value=""):
        finish(value)
        if dialog.open:
            dialog.open = False
            if dialog.parent is not None:
                dialog.update()

    async def verify(_=None):
        nonlocal checking
        if checking or result.done() or not current():
            return
        secret, password.value = password.value or "", ""
        if not secret:
            status.value = "请输入当前账号密码"
            ui.page.update()
            return
        checking = True
        status.value = "正在验证…"
        ui.page.update()
        try:
            reply = await ui.call_api(ui.api.post, "/api/oxygen/auth", {"phone": ui.phone, "password": secret})
            if result.done() or not current():
                return
            token = reply.get("oxygen_token")
            if not isinstance(token, str) or not 0 < len(token) <= 2048:
                raise ValueError("服务端未返回授权，请检查服务端版本")
            await ui._remember_oxygen_token(token, session)
            if current() and not result.done():
                close(token)
        except (RuntimeError, ValueError, OSError) as exc:
            if current() and not result.done():
                status.value = str(exc)
                ui.page.update()
        finally:
            checking = False

    prompt = (session, result, close)
    dialog = ui.show_dialog("验证后继续转发", ft.Column(tight=True, controls=[
        ft.Text("验证当前账号后，会自动继续本次转发。"), password, status]),
        [ft.TextButton("取消", on_click=lambda _: close()),
         ft.FilledButton("验证并继续", on_click=verify)], on_dismiss=lambda _: finish())
    ui._oxygen_grant_prompt = prompt
    return await asyncio.shield(result)


def _attachment_size(file, kind):
    limit = (8 if kind == "image" else 32) << 20
    total = file.stat().st_size
    if not 0 < total <= limit:
        raise ValueError(f"附件应小于等于 {limit >> 20} MB")
    return total


def _multipart(fields, file, kind, progress=None):
    total = _attachment_size(file, kind)
    boundary = uuid.uuid4().hex
    mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
    filename = "upload" + re.sub(r"[^a-zA-Z0-9.]", "", file.suffix[:12])
    prefix = "".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                     for k, v in fields.items())
    prefix = (prefix + f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"'
              f'\r\nContent-Type: {mime}\r\n\r\n').encode()
    suffix = f"\r\n--{boundary}--\r\n".encode()

    def chunks():
        yield prefix
        remaining = total
        with file.open("rb") as stream:
            while remaining:
                chunk = stream.read(min(128 << 10, remaining))
                if not chunk:
                    raise ValueError("所选文件已改变，请重新选择")
                remaining -= len(chunk)
                yield chunk
                # urllib pulls the next chunk after writing the last one.
                if progress is not None:
                    progress(total - remaining, total)
        yield suffix
    return chunks(), {"Content-Type": f"multipart/form-data; boundary={boundary}",
                      "Content-Length": str(len(prefix) + total + len(suffix))}


def _http(base, phone, token, route, query, payload, file, progress=None):
    address = base.rstrip("/") + "/api/oxygen/" + route
    if query:
        address += "?" + parse.urlencode(query)
    headers = {"Accept": "application/json"}
    body = None
    if file:
        body, extra = _multipart(payload, file, payload["kind"], progress)
        headers.update(extra)
    elif payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        headers["Content-Type"] = "application/json"
    req = request.Request(address, data=body, headers=headers)
    req.add_unredirected_header("X-JIMI-Account", phone)
    if token:
        req.add_unredirected_header("X-JIMI-Oxygen-Token", token)
    try:
        with request.urlopen(req, timeout=45 if file else 12) as response:
            raw = response.read((1 << 20) + 1)
    except error.HTTPError as exc:
        with exc:
            try:
                detail = json.loads(exc.read(8192))
            except (ValueError, UnicodeError):
                detail = {}
        message = detail.get("msg") if isinstance(detail, dict) else ""
        if exc.code in GATEWAY_ERRORS and not (isinstance(detail, dict) and detail.get("code")):
            raise _FeedGatewayUnavailable(f"连接服务端失败（{exc.code}）") from None
        if exc.code == 401 or isinstance(detail, dict) and detail.get("code") == "OXYGEN_AUTH_REQUIRED":
            raise _AuthRequired(LOGIN_REQUIRED) from None
        if isinstance(detail, dict) and detail.get("code") == "FEED_REFRESH_REQUIRED":
            raise _FeedRefreshRequired(message or "推荐列表已过期，请刷新首页") from None
        raise ValueError(message or f"请求失败（{exc.code}）") from None
    if len(raw) > 1 << 20:
        raise ValueError("服务器返回的内容过大")
    result = json.loads(raw)
    if not isinstance(result, dict) or result.get("status") != "success":
        raise ValueError("服务器暂未提供此内容")
    return result


class Feed:
    def __init__(self, ui):
        self.ui = ui
        self.scope = ui._cache_scope()
        self.items = []
        self.cursor = None
        self.index = 0
        self.loaded = self.loading = False
        self.pending = set()
        self.panel = None
        self.saved = None
        self.remove_saved = None
        self.inline_id = None
        self._video_ticket = self._video_task = None
        self._dwell_post = self._dwell_task = None
        self.full_animeko_available = None
        self.opening_direct_video = False
        self.cards = {}
        self.video_slots = {}
        self.image_slots = {}
        self.cover_slots = {}
        self.reaction_views = {}
        self.cover_pending = set()
        self.cover_attempted = {}
        self.cover_errors = set()
        self._post_recheck_at = 0
        self._seen_posts = {}
        self._seen_anime = {}
        # Identity, not the server ID: a refresh can replace a card with the
        # same ID. Never put recommendation state into the cached post rows.
        self._feed_tickets = {}
        self._visible_ticket_row = None
        self._anime_pages = {"recent": 0, "ranked": 0}
        self._anime_native_pages = self._anime_pages.copy()
        self._anime_primary_retry_at = {}
        self._anime_pool = {"recent": [], "ranked": []}
        self._anime_archive = None
        self._anime_retry_at = {}
        self._anime_turn = 0
        self._anime_serial = 0
        self._snapshot_time = 0
        self._saved_at = 0
        self._picture_jobs = set()
        self._picture_retry = {}
        self._video_prefetch = ()

    def current(self, flag="oxygen_feed"):
        ui = self.ui
        return (getattr(ui, "_oxygen_feed", None) is self and self.scope == ui._cache_scope()
                and ui.oxygen_active and not ui._stopped and not ui._full_account_ban
                and not ui._policy_pending() and ui.feature_enabled(flag))

    def _recommendations_missing(self):
        return (self.current("oxygen_anime")
                and not any(_local_anime(post) for post in self.items[self.index:])
                and any(time.monotonic() >= self._anime_retry_at.get(source, 0)
                        for source in self._anime_pool))

    def destination(self):
        stack = self.ui._secondary_stack
        return self.ui.active_tab, id(stack[-1]) if stack else None

    async def api(self, route, query=None, payload=None, file=None, progress=None):
        ui = self.ui
        if not self.current():
            raise asyncio.CancelledError
        token = ui.session.get("oxygen_token") or await ui._load_oxygen_token()
        if not self.current():
            raise asyncio.CancelledError
        routes = ui.api.route
        routes.refresh_in_background()
        base = routes.url
        try:
            result = await ui.call_api(_http, base, ui.phone, token, route, query, payload, file, progress)
        except (error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
            if not routes.fallback(base) or payload is not None or file is not None or not self.current():
                raise
            result = await ui.call_api(_http, routes.url, ui.phone, token, route, query, None, None, progress)
        else:
            routes.reached(base)
        if not self.current():
            raise asyncio.CancelledError
        return result

    def failed(self, exc):
        if self.current():
            self.ui.show_snack(str(exc), True)

    def media(self, post):
        value = post.get("media_url") or ""
        if not isinstance(value, str):
            return ""
        base = self.ui.api.base_url.rstrip("/")
        source = self.ui.api.absolute_media_url(value)
        if not source.startswith(base + "/") or not re.fullmatch(r"/api/oxygen/media/[1-9][0-9]{0,18}", source[len(base):]):
            return ""
        return source

    def media_variant(self, post, field, parameter):
        media = self.media(post)
        if not media:
            return ""
        expected = media + "?" + parameter
        return expected if self.ui.api.absolute_media_url(post.get(field)) == expected else ""

    def update(self):
        if self.current():
            self.ui.page.update()

    def remember_feed(self, *, force=False):
        if not self.current() or not self._snapshot_time:
            return
        now = time.monotonic()
        if force or now - self._saved_at >= 3:
            self._saved_at = now
            self.ui._queue_cache(_FEED_CACHE_NAME, {"timestamp": self._snapshot_time,
                "current": self.items[self.index]["id"] if self.items else None,
                "cursor": self.cursor, "rows": self.items[-60:]})

    # 冷启动可以先展示本账号的快照。快照里的分页游标只负责向下取新数据，
    # 页面的当前位置和播放状态仍由 Feed 管理，不能序列化原生播放器或 Flet 控件。
    async def _restore_or_load(self):
        if self.loaded or self.loading or not self.current():
            return
        self.loading = True
        try:
            saved = await asyncio.to_thread(self.ui.store.read_cache, self.scope, _FEED_CACHE_NAME,
                                            max_bytes=384 * 1024)
            if not self.current():
                return
            stamp, rows = saved.get("timestamp"), saved.get("rows")
            if (type(stamp) in (int, float) and 0 <= time.time() - stamp < _FEED_CACHE_LIFETIME
                    and isinstance(rows, list)):
                kept = {}
                for row in rows[-60:]:
                    if not isinstance(row, dict) or row.get("kind") not in {"text", "image", "video", "anime"}:
                        continue
                    pid = row.get("id")
                    if not isinstance(pid, str) or (row["kind"] == "anime" and not self.current("oxygen_anime")):
                        continue
                    local = _local_anime(row) and re.fullmatch(r"anime:[1-9][0-9]{0,11}", pid)
                    if local:
                        self._anime_serial = max(self._anime_serial, int(pid[6:]))
                    if local or _ID.fullmatch(pid):
                        kept[pid] = row
                if kept:
                    self.index = next((index for index, pid in enumerate(kept) if pid == saved.get("current")), 0)
                    self._append_items(list(kept.values()))
                    self._snapshot_time = stamp
                    cursor = saved.get("cursor")
                    self.cursor = cursor if isinstance(cursor, str) and 0 < len(cursor) <= 128 else None
                    # Older snapshots lack a continuation. Check for one when the reader
                    # approaches the end, while keeping the restored first screen offline.
                    if "cursor" in saved and not self.cursor:
                        self._post_recheck_at = time.monotonic() + _POST_RECHECK_SECONDS
                    self.loaded = True
                    if self.panel is not None:
                        self.paint()
                        self.ui._update_transition_layer(self.panel)
        finally:
            self.loading = False
        if self.loaded and self.panel is not None:
            if (self.index + _PREFETCH_REMAINING >= len(self.items)
                    or self._recommendations_missing()):
                self._post_recheck_at = 0
                self.ui.page.run_task(self.load)
            return
        if self.panel is not None and self.current():
            await self.load()

    def build(self):
        self._cancel_video_start()
        self._cancel_dwell()
        self.inline_id = None
        self.panel = ft.Container(expand=True)
        self.release_cards()
        self.select_video()
        self.paint()
        if not self.loaded and not self.loading:
            self.ui.page.run_task(self._restore_or_load)
        elif not self.loading and self._recommendations_missing():
            self.ui.page.run_task(self.load)
        from jimi_oxygen_anime import show_library
        return ft.Stack(expand=True, controls=[
            self.panel,
            ft.SafeArea(left=8, top=0, right=8, avoid_intrusions_bottom=False,
                content=ft.Row(alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[ft.IconButton(icon=ft.Icons.SEARCH, tooltip="搜索首页", on_click=lambda _: self.search(),
                                        bgcolor=self.ui.palette.card, visible=self.ui.feature_enabled("oxygen_feed_search")),
                          ft.Row(spacing=4, controls=[
                              ft.IconButton(icon=ft.Icons.AUTORENEW_ROUNDED, tooltip="刷新推荐",
                                  bgcolor=self.ui.palette.card, on_click=lambda _: self.ui.page.run_task(self.load, True)),
                              ft.IconButton(icon=ft.Icons.LIVE_TV_ROUNDED, tooltip="浏览番剧",
                                  bgcolor=self.ui.palette.card, visible=self.ui.feature_enabled("oxygen_anime"),
                                  on_click=lambda _: show_library(self)),
                              ft.IconButton(icon=ft.Icons.ADD, tooltip="发布", on_click=lambda _: self.compose(),
                                  bgcolor=self.ui.palette.card, visible=self.ui.feature_enabled("oxygen_publish")),
                          ])]))])

    def release_cards(self):
        self.cards.clear()
        self.video_slots.clear()
        self.image_slots.clear()
        self.cover_slots.clear()
        self.reaction_views.clear()

    # 移出渲染窗口时保留用于翻页的空槽，移除该卡片的所有反向索引。
    # 新增以帖子 ID 为键的控件引用时，这里和 release_cards 两条释放路径都要清理。
    def _clear_card(self, pid, slot):
        slot.content = None
        self.video_slots.pop(pid, None)
        self.image_slots.pop(pid, None)
        self.cover_slots.pop(pid, None)
        self.reaction_views.pop(pid, None)

    def _window(self, index):
        return self.items[max(0, index - _CARD_RADIUS):index + _CARD_RADIUS + 1]

    def paint(self):
        if self.panel is None:
            return
        if not self.items:
            self.panel.content = ft.Container(alignment=ft.Alignment.CENTER, content=(
                ft.ProgressRing() if not self.loaded or self.loading else ft.TextButton(
                    "刷新首页", on_click=lambda _: self.ui.page.run_task(self.load, True))))
            return
        # PageView needs a stable slot for every post, but opening Home should
        # only mount media, buttons and labels within a few swipes of the user.
        nearby = {post["id"] for post in self._window(self.index)}
        ids = {post["id"] for post in self.items}
        for pid, slot in tuple(self.cards.items()):
            if pid not in nearby and slot.content is not None:
                self._clear_card(pid, slot)
            if pid not in ids:
                del self.cards[pid]
        for post in self.items:
            pid = post["id"]
            if pid not in self.cards:
                # The slot's object identity stays stable while this feed is mounted.
                # Reusing an explicit Flet key across fresh mounts freezes the new slot.
                self.cards[pid] = ft.Container(expand=True)
            slot = self.cards[pid]
            if pid in nearby and slot.content is None:
                slot.content = self.card(post, inline=True)
        controls = [self.cards[post["id"]] for post in self.items]
        pager = self.panel.content
        if isinstance(pager, ft.PageView):
            if len(pager.controls) != len(controls) or any(a is not b for a, b in zip(pager.controls, controls)):
                pager.controls = controls
            pager.selected_index = self.index
        else:
            self.panel.content = ft.PageView(expand=True, horizontal=False,
                selected_index=self.index, controls=controls, on_change=self.changed)
        self._sync_media()

    def _sync_media(self):
        dirty = self._sync_video_slots()
        self._schedule_media_prefetch()
        for post in self.items[self.index:self.index + 2]:
            image = self.image_slots.get(post["id"])
            if image is not None and not isinstance(image.content, ft.Stack):
                media = self.media(post)
                if media and self._picture_path(media + "?preview=1") not in self._picture_jobs:
                    self._show_photo(image, media)
                    dirty[post["id"]] = image
        self._schedule_covers()
        self._note_visible()
        return dirty

    # 相邻滑动不会改变条目顺序，原生端也已经完成翻页，因此只更新窗口两端和变化的媒体。
    # 快速跳页、插入或重新排序时，若槽位关系无法验证就返回 False，让 changed 改走整页协调。
    def _paint_swipe(self, pager, previous):
        # PageView already performed the swipe. Only patch the entering and
        # leaving slots and any media that changed inside the overlap. A
        # refresh, insertion or eviction must still reconcile the whole pager.
        old = self._window(previous)
        new = self._window(self.index)
        if (abs(self.index - previous) != 1 or pager.selected_index != self.index
                or len(pager.controls) != len(self.items)):
            return False
        for index, rows in ((previous, old), (self.index, new)):
            for position, row in enumerate(rows, start=max(0, index - _CARD_RADIUS)):
                if pager.controls[position] is not self.cards.get(row["id"]):
                    return False
        nearby = {row["id"] for row in new}
        dirty = {}
        for row in old:
            pid = row["id"]
            if pid not in nearby:
                self._clear_card(pid, self.cards[pid])
                dirty[pid] = self.cards[pid]
        for row in new:
            pid = row["id"]
            slot = self.cards[pid]
            if slot.content is None:
                slot.content = self.card(row, inline=True)
                dirty[pid] = slot
        # Newly created media will be mounted with its enclosing card.
        for pid, media in self._sync_media().items():
            dirty.setdefault(pid, media)
        for control in dirty.values():
            self.ui._update_transition_layer(control)
        return True

    async def changed(self, e):
        # All necessary updates are explicit, including the case where a
        # duplicate native page event leaves the visible window unchanged.
        ft.context.mark_update_called()
        if not self.current() or self.panel is None or self.panel.content is not e.control:
            return
        index = max(0, min(e.control.selected_index, len(self.items) - 1))
        if index != self.index:
            previous = self.index
            self.index = index
            self.select_video()
            if not self._paint_swipe(e.control, previous):
                self.paint()
                self.ui._update_transition_layer(self.panel)
            self.remember_feed()
        if self.index + _PREFETCH_REMAINING >= len(self.items) and (
                self.cursor or self.current("oxygen_anime") or time.monotonic() >= self._post_recheck_at):
            await self.load()

    async def _read_posts(self, refresh):
        if not refresh and time.monotonic() < self._post_recheck_at:
            return []
        query = {"phone": self.ui.phone, "limit": _LIMIT, "ranked": 1, "anime_mode": "local"}
        if not refresh and self.cursor:
            query["cursor"] = self.cursor
        try:
            try:
                result = await self.api("feed", query=query)
            except _FeedRefreshRequired:
                if not query.get("cursor"):
                    raise
                self.cursor = None
                del query["cursor"]
                result = await self.api("feed", query=query)
        except (ValueError, OSError, RuntimeError):
            self._post_recheck_at = time.monotonic() + _POST_RECHECK_SECONDS
            raise
        cursor = result.get("next_cursor")
        self.cursor = cursor if cursor != query.get("cursor") else None
        self._post_recheck_at = 0 if self.cursor else time.monotonic() + _POST_RECHECK_SECONDS
        known = set() if refresh else {p["id"] for p in self.items} | self._seen_posts.keys()
        new = []
        for post in result.get("items", [])[:_LIMIT]:
            if (not isinstance(post, dict) or post.get("kind") not in {"text", "image", "video", "anime"}
                    or not _ID.fullmatch(pid := str(post.get("id") or "")) or pid in known
                    or (post["kind"] == "anime" and not self.current("oxygen_anime"))):
                continue
            known.add(pid)
            new.append({**post, "id": pid})
        return _interest_order(self.ui, new)

    async def _rank_unread(self, rows):
        """Order a new, already filtered batch. Never move mounted cards or the cache cursor."""
        if not rows or not self.current():
            return rows
        from jimi_reco_mobile import current, rank_feed

        try:
            ticket = await rank_feed(self.ui, rows)
        except (OSError, RuntimeError, ValueError):
            # Local scoring is optional. It cannot turn a valid server page
            # into an empty page after its pagination cursor already advanced.
            return rows
        if ticket is None or not self.current() or not current(self.ui, ticket):
            return rows
        ranked = list(ticket.rows)
        # 票据与原行对象绑定。即使字典内容完全相同，重新构造的副本也无法通过 id(row)
        # 关联曝光和点赞，所以只接受保留原行的完整排列，避免误把筛选当作排序。
        if len(ranked) != len(rows) or {id(row) for row in ranked} != {id(row) for row in rows}:
            return rows
        self._feed_tickets.update((id(row), ticket) for row in rows)
        return ranked

    def _prune_tickets(self):
        live = {id(row) for row in self.items}
        self._feed_tickets = {key: ticket for key, ticket in self._feed_tickets.items() if key in live}
        if self._visible_ticket_row not in live:
            self._visible_ticket_row = None

    def _note_visible(self):
        # PageView also mounts neighbors for instant swipes. Only the selected
        # foreground card can enter the local recommendation cooldown.
        if (not self._feed_tickets or not self.items or not self._foreground_home()
                or self.ui._navigation_transitioning):
            return
        row = self.items[self.index]
        ticket = self._feed_tickets.get(id(row))
        if ticket is None or self._visible_ticket_row == id(row):
            return
        from jimi_reco_mobile import current, feed_shown

        if current(self.ui, ticket):
            feed_shown(self.ui, ticket, row)
            self._visible_ticket_row = id(row)

    def _post_signal(self, row, action, **kwargs):
        from jimi_reco_mobile import current, feed_feedback, post

        post(self.ui, row, action, **kwargs)
        ticket = self._feed_tickets.get(id(row))
        if ticket is None or not current(self.ui, ticket):
            return
        if action in ("like", "favorite", "share"):
            feed_feedback(self.ui, ticket, row, "helpful")
        elif action in ("open", "watch"):
            feed_feedback(self.ui, ticket, row, "choose")

    # 每个推荐来源维护自己的进度。Python 目录请求与 Android 宿主查询的游标格式可能不同，
    # 分别使用 _anime_pages 和 _anime_native_pages，不能把一个来源的偏移量接到另一个来源。
    async def _refill_anime_pool(self, source):
        from jimi_animeko import SourceError, browse_recommended_anime
        rows = []
        can_continue = False
        if time.monotonic() >= self._anime_primary_retry_at.get(source, 0):
            try:
                rows, next_offset = await asyncio.to_thread(browse_recommended_anime, source, self._anime_pages[source])
            except (OSError, SourceError) as exc:
                # SourceError descriptions contain no request URL or credentials.
                reason = str(exc) if isinstance(exc, SourceError) else type(exc).__name__
                _LOG.info("Oxygen anime %s: Bangumi unavailable (%s)", source, reason)
                self._anime_primary_retry_at[source] = time.monotonic() + _ANIME_RECHECK_SECONDS
            else:
                self._anime_pages[source] = next_offset or 0
                can_continue = next_offset is not None
                if not rows and next_offset is None:
                    self._anime_primary_retry_at[source] = time.monotonic() + _ANIME_RECHECK_SECONDS
        if not rows and self.current("oxygen_anime") and self.ui.page.platform == ft.PagePlatform.ANDROID:
            from jimi_oxygen_anime import favorite_payload

            try:
                result = await self.ui._motion_service().recommended_full_animeko(source, self._anime_native_pages[source])
            except Exception:  # Older or unavailable Android bridge.
                result = None
            if isinstance(result, dict) and isinstance(items := result.get("items"), list):
                rows = [item for row in items[:20]
                        if (item := favorite_payload(row)) and not item.get("nsfw") and item["cover_url"]]
                offset = result.get("next_offset")
                self._anime_native_pages[source] = offset if type(offset) is int and 0 < offset < 1000 else 0
                can_continue = can_continue or self._anime_native_pages[source] > 0
        if self.current("oxygen_anime"):
            self._anime_retry_at[source] = (0 if rows or can_continue
                                           else time.monotonic() + _ANIME_RECHECK_SECONDS)
            if rows:
                random.shuffle(rows)
                self._anime_pool[source].extend(reversed(_interest_order(self.ui, rows)))

    async def _recommended_anime(self, count, posts):
        if count <= 0 or not self.current("oxygen_anime"):
            return []
        # Current cards and real posts from the incoming page take priority.
        blocked = {p.get("subject_id") for p in [*self.items[-24:], *posts] if p["kind"] == "anime"}
        sources = tuple(self._anime_pool)
        selected = []
        repeats = {}
        for _ in range(2):
            now = time.monotonic()
            await asyncio.gather(*(self._refill_anime_pool(source) for source in sources
                if len(self._anime_pool[source]) < (count + 1) // 2
                and now >= self._anime_retry_at.get(source, 0)))
            if not self.current("oxygen_anime"):
                return []
            while len(selected) < count and any(self._anime_pool.values()):
                pool = self._anime_pool[sources[self._anime_turn]]
                self._anime_turn = 1 - self._anime_turn
                if not pool:
                    continue
                row = pool.pop()
                subject = row["subject_id"]
                if subject not in blocked:
                    if subject in self._seen_anime:
                        repeats.setdefault(subject, row)
                    else:
                        blocked.add(subject)
                        selected.append(row)
            if len(selected) == count:
                break
        # A small catalogue can wrap. Keep repeats away from the visible window.
        selected.extend([row for subject, row in repeats.items() if subject not in blocked][:count - len(selected)])
        if selected:
            archive = await self._load_anime_archive()
            if not self.current("oxygen_anime"):
                return []
            recent = _anime_metadata(selected)
            if any(archive.get(sid) != row for sid, row in recent.items()):
                for subject in recent:
                    archive.pop(subject, None)
                archive.update(recent)
                while len(archive) > _ANIME_CACHE_LIMIT:
                    del archive[next(iter(archive))]
                self.ui._queue_cache(_ANIME_CACHE_NAME, {"rows": list(archive.values())})
        return self._anime_cards(selected)

    async def _load_anime_archive(self):
        if self._anime_archive is None:
            data = await asyncio.to_thread(self.ui.store.read_cache, self.scope, _ANIME_CACHE_NAME,
                                           max_bytes=_ANIME_CACHE_BYTES)
            self._anime_archive = _anime_metadata(data.get("rows"))
        return self._anime_archive

    async def _offline_anime(self, count, posts):
        from jimi_update_boot import asset_path

        # Keep offline recommendations away from the last 24 visible topics,
        # including any curated anime posts from this server page.
        blocked = {p.get("subject_id") for p in [*self.items[-24:], *posts] if p["kind"] == "anime"}
        archive = await self._load_anime_archive()
        if not self.current("oxygen_anime"):
            return []
        selected = [row for subject, row in archive.items() if subject not in blocked]
        random.shuffle(selected)
        if len(selected) < count:
            bundled = await asyncio.to_thread(_bundled_anime, asset_path("oxygen_anime_seed.json"))
            if not self.current("oxygen_anime"):
                return []
            blocked.update(row["subject_id"] for row in selected)
            available = [row for subject, row in bundled.items() if subject not in blocked]
            random.shuffle(available)
            selected.extend(_interest_order(self.ui, available)[:count - len(selected)])
        return self._anime_cards(_interest_order(self.ui, selected)[:count])

    def _anime_cards(self, rows):
        cards = []
        for row in rows:
            self._anime_serial += 1
            cards.append({**row, "kind": "anime", "id": f"anime:{self._anime_serial}"})
        return cards

    async def _show_local_preview(self, panel):
        # Leave fast online results in charge. Once the wait is visible, show
        # a few real local titles while both network requests continue.
        await asyncio.sleep(_LOCAL_PREVIEW_DELAY)
        def missing():
            return (self.panel is panel and self.current("oxygen_anime")
                    and not any(row.get("kind") == "anime" for row in self.items[self.index:]))
        if not missing():
            return
        rows = await self._offline_anime(3, ())
        if rows and missing():
            rows = await self._rank_unread(rows)
        if rows and missing():
            self._append_items(rows, insert_at=self.index + _POSTS_BEFORE_RECOMMENDATIONS)
            self._snapshot_time = time.time()
            self.paint()
            self.ui._update_transition_layer(panel)

    def _append_items(self, rows, *, insert_at=None):
        position = len(self.items) if insert_at is None else insert_at
        self.items[position:position] = rows
        for post in rows:
            if not _local_anime(post):
                self._seen_posts[post["id"]] = None
            if post["kind"] == "anime" and (subject := post.get("subject_id")):
                self._seen_anime.pop(subject, None)
                self._seen_anime[subject] = None
        for seen in (self._seen_posts, self._seen_anime):
            while len(seen) > 192:
                seen.pop(next(iter(seen)))
        if len(self.items) > 60:
            drop = min(self.index, len(self.items) - 60)
            del self.items[:drop]
            self.index -= drop
        self.select_video()

    async def load(self, refresh=False):
        if self.loading or not self.current():
            return
        if refresh:
            self._anime_retry_at.clear()
            self._anime_primary_retry_at.clear()
        previous_anime = [post for post in self.items if _local_anime(post)] if refresh else []
        self.loading = True
        error = None
        did_refresh = False
        preview = None
        # 三条时间线可能同时推进：本地预览先占位、服务端准备真实帖子、手机补番剧。
        # 正常刷新遇到网络错误时保留旧窗口。真正替换数据时再由 append 一次性清索引并重置位置。
        if (not refresh and self.panel is not None and self.current("oxygen_anime")
                and not any(row.get("kind") == "anime" for row in self.items[self.index:])):
            preview = asyncio.create_task(self._show_local_preview(self.panel))

        def append(rows, *, insert_at=None):
            nonlocal did_refresh
            if refresh and error is None and not did_refresh:
                self.items.clear()
                self._seen_posts.clear()
                self.cover_attempted.clear()
                self.cover_errors.clear()
                self.release_cards()
                self.index = 0
                did_refresh = True
            self._append_items(rows, insert_at=insert_at)
            if rows or did_refresh:
                self._snapshot_time = time.time()

        try:
            try:
                posts = await self._read_posts(refresh)
            except (ValueError, OSError, RuntimeError) as exc:
                posts, error = [], exc
            if not self.current():
                return
            posts = await self._rank_unread(posts)
            if not self.current():
                return
            posts_mounted = bool(posts and (refresh or not self.items))
            if posts_mounted:
                append(posts)
                if self.panel is not None:
                    self.paint()
                    self.ui._update_transition_layer(self.panel)
            # 真实帖子越少，补充的番剧越多。目录不足时再考虑前一页和离线内容，避免把暂时没取到
            # 远端推荐误判为没有可浏览的条目。关闭番剧功能则在异步操作后再次剔除。
            anime_count = max(2, _LIMIT - len(posts))
            anime = await self._recommended_anime(anime_count, posts)
            reused = 0
            if not self.current():
                return
            if len(anime) < anime_count and self.current("oxygen_anime"):
                if not anime and error is None and previous_anime:
                    topics = {post.get("subject_id") for post in posts}
                    anime = [post for post in previous_anime if post.get("subject_id") not in topics][:anime_count]
                    reused = len(anime)
                if len(anime) < anime_count:
                    anime.extend(await self._offline_anime(anime_count - len(anime), [*posts, *anime]))
                if not self.current():
                    return
                if not self.current("oxygen_anime"):
                    anime = []
            # Keep the post/anime slot pattern independent of model scores.
            # Finish the preview before yielding again so it cannot insert
            # a second copy of a title selected for the actual page.
            if preview is not None:
                preview.cancel()
            if len(anime) > reused:
                anime[reused:] = await self._rank_unread(anime[reused:])
                if not self.current():
                    return
                if not self.current("oxygen_anime"):
                    anime = []
            if anime and self.items and (posts_mounted or (
                    self.index + _PREFETCH_REMAINING < len(self.items)
                    and not any(_local_anime(post) for post in self.items[self.index:]))):
                # Keep the currently visible page and the next two swipe targets
                # stable while filling recommendations into the unread cards.
                start = self.index + _POSTS_BEFORE_RECOMMENDATIONS
                append(anime[:2], insert_at=start)
                anime = anime[2:]
            if not posts_mounted:
                # Space genuine posts between recommendations on later pages.
                merged = []
                for post in posts:
                    merged.append(post)
                    merged.extend(anime[:2])
                    del anime[:2]
                if merged or anime or (refresh and error is None):
                    append([*merged, *anime])
            elif anime:
                append(anime)
            if error is not None and not self.items and self.panel is not None and not self.ui._secondary_stack:
                self.failed(error)
        finally:
            if preview is not None:
                preview.cancel()
                await asyncio.gather(preview, return_exceptions=True)
            self._prune_tickets()
            self.loaded, self.loading = True, False
            self.remember_feed(force=True)
            if self.current() and self.panel is not None:
                self.paint()
                self.ui._update_transition_layer(self.panel)

    def _foreground_home(self):
        ui = self.ui
        return (self.current() and self.panel is not None and ui.active_tab == "home"
                and ui._background_messages.visible and not ui._secondary_stack)

    def _dwell_candidate(self):
        if not self.items or not self._foreground_home() or self.ui._navigation_transitioning:
            return None
        from jimi_personalization import consent

        post = self.items[self.index]
        if post.get("kind") in ("text", "image") and post.get("text") and consent(self.ui) is True:
            return post
        return None

    def _cancel_dwell(self):
        self._dwell_post = None
        if self._dwell_task is not None:
            self._dwell_task.cancel()
            self._dwell_task = None

    def _select_dwell(self):
        post = self._dwell_candidate()
        if post is self._dwell_post:
            return
        self._cancel_dwell()
        if post is not None:
            self._dwell_post = post
            self._dwell_task = self.ui.page.run_task(self._finish_dwell, post)

    async def _finish_dwell(self, post):
        await asyncio.sleep(_POST_DWELL_DELAY)
        if self._dwell_post is post:
            self._dwell_task = None
            if self._dwell_candidate() is post:
                from jimi_personalization import record_text

                record_text(self.ui, "dwell", post.get("text"))
                self._post_signal(post, "dwell", foreground=True, active_ms=round(_POST_DWELL_DELAY * 1000))
            else:
                self._dwell_post = None

    def _video_candidate(self):
        current = self.items[self.index] if self.items else {}
        if (current.get("kind") == "video" and self._inline_video_supported()
                and self._foreground_home() and self.media(current)):
            return current["id"]
        return None

    def _cancel_video_start(self):
        self._video_ticket = None
        if self._video_task is not None:
            self._video_task.cancel()
            self._video_task = None

    # 预加载媒体只准备数据，创建播放器要等选中项稳定、首页在前台且切换结束。
    # 这解释了为什么 _Scenes.settle 还要再次调用 select_video，不能只在滑动事件里调。
    def select_video(self):
        self._select_dwell()
        pid = self._video_candidate()
        changed = self.inline_id is not None and self.inline_id != pid
        if changed:
            self.inline_id = None
        if pid is None or pid == self.inline_id or self.ui._navigation_transitioning:
            self._cancel_video_start()
        elif self._video_ticket is None or self._video_ticket[0] != pid:
            self._cancel_video_start()
            # Publish the feed first. Only a card still selected after this
            # idle window should create a native player or a WebView.
            ticket = self._video_ticket = (pid, object())
            self._video_task = self.ui.page.run_task(self._start_inline, ticket, self.panel)
        return changed

    async def _start_inline(self, ticket, panel):
        await asyncio.sleep(_VIDEO_START_DELAY)
        if self._video_ticket is not ticket:
            return
        self._video_ticket = self._video_task = None
        if (self.panel is panel and self._video_candidate() == ticket[0]
                and not self.ui._navigation_transitioning):
            self._play_inline(ticket[0])

    def _play_inline(self, pid, *, user_initiated=False):
        self._cancel_video_start()
        self.inline_id = pid
        for slot in self._sync_video_slots(user_initiated=user_initiated).values():
            self.ui._update_transition_layer(slot)

    def _inline_video_supported(self):
        return bool(getattr(self.ui, "_feed_video_ready", False) or self.ui._embedded_browser_ready)

    def _make_video(self, media, key, poster="", original="", *, on_watch=None, user_initiated=False):
        current_url = self.ui.api.absolute_media_url
        media = current_url(media)
        if getattr(self.ui, "_feed_video_ready", False):
            from jimi_liquid_glass import FeedVideo
            from jimi_personalization import consent

            tracking = on_watch is not None and consent(self.ui) is True
            poster = current_url(poster)
            return FeedVideo(url=media, poster_url=poster, poster_path=self._cached_feed_picture(poster),
                             fallback_url=current_url(original), cache_scope=self.scope,
                             watch_enabled=tracking, user_initiated=tracking and user_initiated,
                             on_watch=on_watch if tracking else None,
                             active=True, key=key, expand=True)
        from jimi_liquid_glass import EmbeddedBrowser
        watch = media.replace("/api/oxygen/media/", "/api/oxygen/watch/")
        return EmbeddedBrowser(key=key, url=watch, dark=self.ui.dark, bgcolor="#202B3B",
            expand=True, feed_gestures=True)

    def _record_video_watch(self, post):
        from jimi_personalization import consent, record, record_text, text_category

        if consent(self.ui) is not True:
            return
        record(self.ui, "video", "watch", reference=post["id"])
        self._post_signal(post, "watch", foreground=True, user_initiated=True, native_watched=True)
        text = post.get("text")
        if text_category(text) not in ("", "video"):
            record_text(self.ui, "watch", text)

    def _inline_watched(self, pid, event):
        ft.context.mark_update_called()
        if (self._video_candidate() != pid or self.inline_id != pid
                or self.ui._navigation_transitioning):
            return
        target = self.video_slots.get(pid)
        if target is not None and target[0].content is event.control:
            self._record_video_watch(self.items[self.index])

    def _sync_video_slots(self, *, user_initiated=False):
        dirty = {}
        for pid, (slot, media, standby, poster, original) in self.video_slots.items():
            if pid == self.inline_id:
                if slot.content is standby:
                    def watched(event, identifier=pid):
                        self._inline_watched(identifier, event)

                    slot.content = self._make_video(media, f"post-video-{pid}", poster, original,
                                                    on_watch=watched, user_initiated=user_initiated)
                    dirty[pid] = slot
            elif slot.content is not standby:
                slot.content = standby
                dirty[pid] = slot
        return dirty

    def _picture_path(self, url):
        # Scope ties the public post to the current account and server. Both
        # configured routes to the same server share the relative media URL.
        address = parse.urlsplit(url)
        name = hashlib.sha256((address.path + "?" + address.query).encode()).hexdigest()
        return self.ui.store.root / "oxygen_media" / self.scope / (name + ".img")

    def _cached_feed_picture(self, url):
        if url:
            path = self._picture_path(url)
            if path.is_file():
                protect_cache_path(path)
                return str(path)
        return ""

    def _schedule_media_prefetch(self):
        ui = self.ui
        if (not self.current() or self.panel is None or ui.active_tab != "home"
                or not ui._background_messages.visible or ui._secondary_stack):
            return
        now = time.monotonic()
        if len(self._picture_retry) > 40:
            self._picture_retry = {path: until for path, until in self._picture_retry.items() if until > now}
        videos = []
        for position, post in enumerate(self.items[self.index:self.index + 3]):
            media = self.media(post)
            if not media:
                continue
            if post["kind"] == "image":
                preview = media + "?preview=1"
            elif post["kind"] == "video":
                preview = self.media_variant(post, "preview_url", "preview=1")
                if position:
                    videos.append(self.media_variant(post, "playback_url", "stream=1") or media)
            else:
                continue
            if preview and len(self._picture_jobs) < 2:
                path = self._picture_path(preview)
                if not path.is_file() and path not in self._picture_jobs and self._picture_retry.get(path, 0) <= now:
                    self._picture_jobs.add(path)
                    ui.page.run_task(self._prefetch_feed_picture, path, preview)
        if getattr(ui, "_feed_video_ready", False):
            self._set_video_prefetch(tuple(videos))

    async def _prefetch_feed_picture(self, path, preview):
        try:
            if self.current() and self.panel is not None:
                await asyncio.to_thread(_download_feed_picture, path, preview)
        except (OSError, ValueError, http.client.HTTPException):
            pass  # Display can still retry through its normal image path.
        finally:
            self._picture_jobs.discard(path)
        if not path.is_file():
            self._picture_retry[path] = time.monotonic() + 45
        if self.current() and self.panel is not None:
            for post in self.items[self.index:self.index + 3]:
                if ((slot := self.image_slots.get(post["id"])) is not None
                        and self._picture_path(self.media(post) + "?preview=1") == path):
                    self._show_photo(slot, self.media(post))
                    self.ui._update_transition_layer(slot)
            self._schedule_media_prefetch()

    def _set_video_prefetch(self, urls):
        if urls != self._video_prefetch:
            self._video_prefetch = urls
            self.ui.page.run_task(self._apply_video_prefetch, urls)

    async def _apply_video_prefetch(self, urls):
        if urls != self._video_prefetch or (urls and not self.current()):
            return
        try:
            await self.ui._motion_service().prefetch_feed_videos(list(urls), cache_scope=self.scope)
        except (AttributeError, RuntimeError, TimeoutError, ValueError):
            pass

    def _covers_visible(self):
        return (self.current("oxygen_anime") and self.panel is not None and self.ui.active_tab == "home"
                and self.ui._background_messages.visible and not self.ui._secondary_stack)

    def _schedule_covers(self):
        from jimi_animeko import cached_cover, cached_thumbnail, cover_url
        if not self._covers_visible():
            return
        now = time.monotonic()
        # Only load the current card and its closest neighbors, never the
        # whole feed on each scroll. Dedupe across swipes and delay retries.
        if len(self.cover_attempted) > 120:
            self.cover_attempted = {key: value for key, value in self.cover_attempted.items()
                if now - value < 60}
            self.cover_errors.intersection_update(self.cover_attempted)
        for index in (self.index, self.index + 1, self.index - 1, self.index + 2):
            if not 0 <= index < len(self.items):
                continue
            post = self.items[index]
            sid = post.get("subject_id")
            art = cover_url(post.get("cover_url"))
            slot = self.cover_slots.get(post["id"])
            image = slot.content if slot is not None and isinstance(slot.content, ft.Image) else None
            ready = image is not None and image.data != "thumbnail" and isinstance(image.src, (bytes, str))
            if post["kind"] != "anime" or type(sid) is not int or sid <= 0 or slot is None or ready:
                continue
            data = cached_cover(sid) or (cached_cover(art) if art else None)
            if data is not None:
                slot.content = self._cover(data, sid, art)
                self.ui._update_transition_layer(slot)
                continue
            if image is None and sid not in self.cover_errors and (preview := cached_thumbnail(sid)):
                slot.content = self._cover_preview(preview)
                self.ui._update_transition_layer(slot)
            if (len(self.cover_pending) >= 2 or sid in self.cover_pending
                    or now - self.cover_attempted.get(sid, -float("inf")) < 60):
                continue
            self.cover_pending.add(sid)
            self.cover_attempted[sid] = now
            self.ui.page.run_task(self._load_cover, sid, self.panel)

    # 首页大背景与搜索列表缩略图分别走 _read_cover、_read_thumbnail。
    # 排查清晰度时先确认对应调用路径和缓存命中，避免为列表每一行都下载首页大图。
    async def _read_cover(self, sid, art):
        from jimi_animeko import cached_cover, load_cover, load_subject_cover, remember_animeko_cover
        cached = cached_cover(sid) or (cached_cover(art) if art else None)
        if cached:
            return cached, art
        if getattr(self.ui, "_motion_service", None):
            try:
                service = self.ui._motion_service()
                data = await (service.full_animeko_cover(sid, cover_url=art) if art else service.full_animeko_cover(sid))
            except (AttributeError, TypeError, TimeoutError, RuntimeError, ValueError):
                data = None
            if remember_animeko_cover(sid, data):
                return data, art
        if not art:
            return await asyncio.to_thread(load_subject_cover, sid)
        return await asyncio.to_thread(load_cover, art), art

    async def _read_thumbnail(self, sid, art):
        from jimi_animeko import cached_cover, cached_thumbnail, is_native_poster, load_thumbnail, remember_thumbnail
        data = cached_cover(sid) or cached_cover(art) or cached_thumbnail(sid)
        if data is not None:
            return data
        if self.ui.page.platform == ft.PagePlatform.ANDROID:
            try:
                data = await self.ui._motion_service().full_animeko_cover(sid, cover_url=art, thumbnail=True)
            except (AttributeError, TypeError, TimeoutError, RuntimeError, ValueError):
                data = None
            if is_native_poster(data, 64 * 1024):
                return remember_thumbnail(sid, data)
        return await asyncio.to_thread(load_thumbnail, sid, art)

    async def _load_cover(self, sid, panel=None):
        from jimi_animeko import cover_url
        panel = self.panel if panel is None else panel
        post = next((post for post in self.items if post.get("subject_id") == sid), None)
        art = cover_url(post.get("cover_url")) if post else ""
        try:
            data, art = await self._read_cover(sid, art)
            # The catalogue can supply a missing URL while the user is away.
            # Keep it with this account's post so resume can attach the cached bytes.
            if art and self.current("oxygen_anime"):
                for item in self.items:
                    if item.get("subject_id") == sid:
                        item["cover_url"] = art
            if not self._covers_visible() or self.panel is not panel:
                return
            self.cover_errors.discard(sid)
            self.cover_attempted.pop(sid, None)
            for post in self.items:
                if post.get("subject_id") != sid:
                    continue
                slot = self.cover_slots.get(post["id"])
                if slot is not None:
                    slot.content = self._cover(data, sid, art)
                    self.ui._update_transition_layer(slot)
        except (ValueError, OSError, RuntimeError):
            if self._covers_visible() and self.panel is panel:
                self.cover_errors.add(sid)
                for post in self.items:
                    if post.get("subject_id") == sid and (slot := self.cover_slots.get(post["id"])) is not None:
                        slot.content = self._cover_error(sid, art, keep_preview=True)
                        self.ui._update_transition_layer(slot)
        finally:
            self.cover_pending.discard(sid)
            self._schedule_covers()

    def _cover_error(self, sid, art, *, keep_preview=False):
        from jimi_animeko import cached_thumbnail
        retry = ft.Container(alignment=ft.Alignment.CENTER, content=ft.TextButton(
            "封面暂时无法加载，点击重试", on_click=lambda _: self._retry_cover(sid, art)))
        if keep_preview and (preview := cached_thumbnail(sid)):
            return ft.Stack(fit=ft.StackFit.EXPAND, controls=[
                ft.Image(src=preview, fit=ft.BoxFit.COVER), retry])
        return retry

    def _retry_cover(self, sid, art):
        from jimi_animeko import cached_thumbnail, invalidate_cover
        if not self._covers_visible() or sid in self.cover_pending:
            return
        invalidate_cover(sid)
        if art:
            invalidate_cover(art)
        self.cover_attempted.pop(sid, None)
        self.cover_errors.discard(sid)
        for post in self.items:
            if post.get("subject_id") == sid and (slot := self.cover_slots.get(post["id"])) is not None:
                preview = cached_thumbnail(sid)
                slot.content = self._cover_preview(preview) if preview else ft.Container(
                    alignment=ft.Alignment.CENTER, content=ft.ProgressRing(width=26, height=26, stroke_width=2))
                self.ui._update_transition_layer(slot)
        self._schedule_covers()

    def _cover(self, data, sid, art):
        return ft.Image(src=data, expand=True, fit=ft.BoxFit.COVER, cache_width=1440, filter_quality=ft.FilterQuality.MEDIUM,
            error_content=self._cover_error(sid, art))

    @staticmethod
    def _cover_preview(data):
        return ft.Image(src=data, data="thumbnail", expand=True, fit=ft.BoxFit.COVER,
                        cache_width=480, filter_quality=ft.FilterQuality.MEDIUM)

    def _mount_detail_cover(self, post, slot, root):
        from jimi_animeko import cached_cover, cover_url, invalidate_cover
        ui = self.ui
        sid = post.get("subject_id")
        art = cover_url(post.get("cover_url"))
        busy = False

        def attached():
            stack = ui._secondary_stack
            if not self.current("oxygen_anime") or not ui._background_messages.visible or not stack:
                return None
            entry = stack[-1]
            node = root
            while node is not None and not entry.get("closing"):
                if node is entry.get("body"):
                    return entry
                node = node.parent
            return None

        async def read(_=None):
            nonlocal art, busy
            origin = attached()
            if busy or origin is None:
                return
            busy = True
            slot.content = ft.Column(tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[ft.ProgressRing(width=26, height=26, stroke_width=2),
                          ft.TextButton("重新加载封面", on_click=reload)])
            ui._update_transition_layer(slot)
            try:
                data, art = await self._read_cover(sid, art)
                if attached() is origin:
                    post["cover_url"] = art
                    slot.content = ft.Image(src=data, expand=True, fit=ft.BoxFit.COVER,
                        cache_width=1440, filter_quality=ft.FilterQuality.MEDIUM, error_content=retry)
                    ui._update_transition_layer(slot)
            except (ValueError, OSError, RuntimeError):
                if attached() is origin:
                    slot.content = retry
                    ui._update_transition_layer(slot)
            finally:
                busy = False

        async def reload(_):
            if attached() is None or busy:
                return
            invalidate_cover(sid)
            if art:
                invalidate_cover(art)
            await read()

        retry = ft.TextButton("封面暂时无法加载，点击重试", on_click=reload)
        data = cached_cover(sid) or (cached_cover(art) if art else None)
        if data is not None:
            slot.content = ft.Image(src=data, expand=True, fit=ft.BoxFit.COVER, cache_width=1440,
                filter_quality=ft.FilterQuality.MEDIUM,
                error_content=retry)
        else:
            ui.page.run_task(read)

    def stop_inline(self):
        self._cancel_dwell()
        self._cancel_video_start()
        if self.inline_id is not None:
            self.inline_id = None
            changed = self._sync_video_slots()
            if self.current():
                for slot in changed.values():
                    self.ui._update_transition_layer(slot)

    def resume_inline(self):
        if self.current():
            if self.ui._secondary_stack:
                resume = self.ui._secondary_stack[-1].get("resume_anime_covers")
                if resume:
                    resume()
                    return
            self.cover_attempted.clear()
            self._video_prefetch = ()
            if self.select_video():
                self.paint()
                self.update()
            self._schedule_covers()
            self._schedule_media_prefetch()
            self._note_visible()

    def _show_photo(self, slot, media, attempt=0):
        # The URL is already constrained to this JIMI server's media route.
        # Older servers serve the original when they don't recognize preview.
        def retry(_):
            if self.current() and slot.parent is not None:
                self._show_photo(slot, media, attempt + 1)
                self.ui._update_transition_layer(slot)

        url = self.ui.api.absolute_media_url(media) + "?preview=1" + (f"&retry={attempt}" if attempt else "")
        source = (self._cached_feed_picture(url) if not attempt else "") or url
        image = ft.Image(src=source, fit=ft.BoxFit.CONTAIN, expand=True, cache_width=1080,
            error_content=ft.Container(alignment=ft.Alignment.CENTER, content=ft.TextButton(
                "图片加载失败，点击重试", on_click=retry)))
        slot.content = ft.Stack(fit=ft.StackFit.EXPAND, controls=[
            self._media_placeholder(ft.Icons.IMAGE_OUTLINED, "正在加载图片…"), image])

    @staticmethod
    def _media_placeholder(icon, text=None):
        return ft.Container(expand=True, alignment=ft.Alignment.CENTER,
            gradient=ft.LinearGradient(colors=["#304055", "#1A2636"],
                                       begin=ft.Alignment.TOP_CENTER, end=ft.Alignment.BOTTOM_CENTER),
            content=ft.Column(tight=True, spacing=9, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[ft.Icon(icon, size=38, color="#B6C6DD")]
                         + ([ft.Text(text, color="#E7EFFC", size=13)] if text else [])))

    def card(self, post, *, inline=False):
        from jimi_animeko import cover_url
        ui, kind = self.ui, post["kind"]
        media = self.media(post)
        controls = []
        surface = None
        visual = bool(media or kind == "anime")
        ink = "#FFFFFF" if visual else ui.palette.text
        secondary_ink = "#C7D1D8" if visual else ui.palette.subtext
        if kind == "image" and media:
            surface = ft.Container(expand=True,
                content=self._media_placeholder(ft.Icons.IMAGE_OUTLINED, "正在加载图片…"))
            if inline:
                self.image_slots[post["id"]] = surface
            else:
                self._show_photo(surface, media)
        if kind == "video" and media:
            poster = self.media_variant(post, "preview_url", "preview=1")
            playback = self.media_variant(post, "playback_url", "stream=1") or media

            def play(_):
                if inline and self._inline_video_supported():
                    if self._video_candidate() == post["id"] and not ui._navigation_transitioning:
                        self._play_inline(post["id"], user_initiated=True)
                else:
                    self.player("视频", playback, post_media=True, poster=poster, original=media, post=post)
            layers = [self._media_placeholder(ft.Icons.MOVIE_OUTLINED)]
            if poster:
                layers.append(ft.Image(src=self._cached_feed_picture(poster) or poster,
                                       fit=ft.BoxFit.CONTAIN, expand=True, cache_width=720))
            layers.append(ft.Container(alignment=ft.Alignment.CENTER,
                content=ui.primary_button("播放视频", play, icon=ft.Icons.PLAY_ARROW)))
            standby = ft.Stack(fit=ft.StackFit.EXPAND, controls=layers)
            surface = ft.Container(expand=True, content=standby)
            if inline:
                self.video_slots[post["id"]] = surface, playback, standby, poster, media
        if kind == "anime":
            from jimi_animeko import cached_cover, cached_thumbnail
            art = cover_url(post.get("cover_url"))
            preview = cached_thumbnail(post.get("subject_id"))
            placeholder = self._cover_preview(preview) if preview else ft.Container(alignment=ft.Alignment.CENTER,
                content=ft.Icon(ft.Icons.LIVE_TV_ROUNDED, color="#526079", size=64))
            data = cached_cover(post.get("subject_id")) or (cached_cover(art) if art else None)
            if post.get("subject_id") in self.cover_errors:
                placeholder = self._cover_error(post["subject_id"], art, keep_preview=True)
            surface = ft.Container(expand=True, bgcolor="#171C2B",
                content=self._cover(data, post.get("subject_id"), art) if data else placeholder)
            if inline:
                self.cover_slots[post["id"]] = surface
            controls.extend([ft.Text(post.get("title") or "番剧", size=32, weight=ft.FontWeight.BOLD, color=ink),
                             ui.primary_button("观看", lambda _: self.subject(post))])
        if post.get("text"):
            controls.append(ft.Text(post["text"], size=24 if kind == "text" else 16, color=ink,
                                    max_lines=3 if visual else 10, overflow=ft.TextOverflow.ELLIPSIS,
                                    on_tap=lambda _: self.text_detail(post)))
        controls.append(ft.Text(post.get("author_name") or "", size=14, color=secondary_ink))
        actions = ft.Column(tight=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[])
        local = _local_anime(post)
        if local and self.current("oxygen_favorites") and ui.feature_enabled("favorites"):
            actions.controls.append(ui.favorite_button("anime", post))
        for op, key, prop, icon, selected in (
            ("like","oxygen_likes","liked",ft.Icons.FAVORITE_BORDER,ft.Icons.FAVORITE),
            ("favorite","oxygen_favorites","favorited",ft.Icons.STAR_BORDER,ft.Icons.STAR)):
            if not local and self.current(key):
                count = ft.Text(str(post.get(op+"_count",0)), size=12, color=ink, text_align=ft.TextAlign.CENTER)
                toggle = ft.IconButton(icon=selected if post.get(prop) else icon,
                    tooltip="点赞" if op == "like" else "收藏", icon_color=ui.palette.accent if post.get(prop) else ink,
                )
                def paint_reaction(value, *, label=count, button=toggle, lit=selected, dim=icon, flag=prop, name=op):
                    label.value = str(value[name+"_count"])
                    button.icon = lit if value[flag] else dim
                    button.icon_color = ui.palette.accent if value[flag] else ink
                toggle.on_click = lambda _, a=op, redraw=paint_reaction: ui.page.run_task(self.react, post, a, redraw)
                if inline:
                    self.reaction_views.setdefault(post["id"], {})[op] = paint_reaction
                actions.controls.extend([toggle, count])
        if self.current("oxygen_share"):
            actions.controls.append(ft.IconButton(icon=ft.Icons.REPLY, tooltip="转发", icon_color=ink, on_click=lambda _: self.share(post)))
        lower = 70 if inline else 16
        # Leave a slot for the floating ball below the right-side actions.
        # This keeps the share hit target reachable when the shortcut is enabled.
        action_bottom = lower
        if actions.controls and ui._floating_shortcuts.enabled():
            view_kind = "" if inline else "oxygen_feed"
            action_bottom = max(lower, ui._floating_shortcuts.bottom_offset(view_kind) + 48 + 8)
        layers = []
        if surface is not None:
            layers.extend([ft.Container(top=0, left=0, right=0, bottom=0, bgcolor="#202B3B", content=surface),
                ft.Container(left=0, right=0, bottom=0, height=action_bottom+154, ignore_interactions=True,
                    gradient=ft.LinearGradient(begin=ft.Alignment.TOP_CENTER, end=ft.Alignment.BOTTOM_CENTER,
                    colors=["#00000000", "#BF000000"]))])
        caption = ft.Column(tight=True, spacing=7, controls=controls)
        layers.append(ft.Container(left=22, right=74, bottom=lower+8 if surface else lower,
            top=None if surface else 64, alignment=None if surface else ft.Alignment.CENTER_LEFT, content=caption))
        layers.append(ft.Container(right=6, bottom=action_bottom, content=actions))
        root = ft.Container(expand=True, content=ft.Stack(expand=True, controls=layers))
        if kind == "anime" and not inline:
            self._mount_detail_cover(post, surface, root)
        return root

    def text_detail(self, post):
        if self.current():
            self.stop_inline()
            self.ui.show_secondary(ft.Column(expand=True, controls=[self.ui.page_header("帖子", back=self.ui.go_back),
                ft.ListView(expand=True, padding=16, controls=[ft.Text(post["text"],size=17)])]), kind="oxygen_feed")
            if post.get("kind") in ("text", "image"):
                self._post_signal(post, "open", user_initiated=True)

    def search(self, *, anime_only=False, initial_query=""):
        view_flag = "oxygen_anime" if anime_only else "oxygen_feed_search"
        if not self.current(view_flag):
            return
        from jimi_animeko import cached_cover, cached_thumbnail, cover_url, invalidate_cover, invalidate_thumbnail, search_subjects
        from jimi_oxygen_anime import favorite_payload, show_library

        self.stop_inline()
        ui = self.ui
        query = ""
        cursor = None
        version = 0
        busy = catalog_running = catalog_failed = False
        typing_revision = 0
        last_edit_at = 0.0
        auto_search_running = False
        post_error = ""
        posts, catalog, anime_posts = {}, {}, {}
        listing = ft.ListView(expand=True, spacing=8, scroll_interval=100)
        cards, slots = {}, {}
        pending, failed, displayed = set(), set(), set()
        revealed = set()
        first_row = 0
        cover_width = max(96, min(154, round(((ui.page.width or 390) - 32) * .36)))
        cover_height = round(cover_width * 9 / 16)
        visible_rows = max(4, int((ui.page.height or 800) / (cover_height + 8)) + 1)

        # 用请求序号排除同一页的上次查询，destination 和栈顶检查排除已离开的页面。
        # 慢查询、封面下载和重试回调都应在回填前确认 attached，防止旧关键词覆盖新结果。
        def attached(serial):
            entries = ui._secondary_stack
            return (serial == version and self.current(view_flag) and self.destination() == origin
                    and entries and entries[-1].get("kind") == view_flag and not entries[-1].get("closing"))

        def retry_button(sid, serial):
            def retry(_):
                if attached(serial) and sid in slots and sid in visible_subjects():
                    invalidate_cover(sid)
                    invalidate_cover(slots[sid].data)
                    invalidate_thumbnail(sid)
                    failed.discard(sid)
                    displayed.discard(sid)
                    schedule_thumbnails()
            return ft.IconButton(icon=ft.Icons.REFRESH, tooltip="重新加载封面", on_click=retry)

        def show_thumbnail(sid, data):
            slots[sid].content = ft.Image(src=data, width=cover_width, height=cover_height, fit=ft.BoxFit.COVER,
                cache_width=480, filter_quality=ft.FilterQuality.MEDIUM,
                gapless_playback=True, error_content=retry_button(sid, version))
            displayed.add(sid)
            ui._update_transition_layer(slots[sid])

        async def load_image(sid, serial):
            src = None
            try:
                if attached(serial) and sid in slots and sid in visible_subjects():
                    src = slots[sid].data
                    data = await self._read_thumbnail(sid, src)
                    if attached(serial) and sid in slots and sid in visible_subjects():
                        show_thumbnail(sid, data)
            except (ValueError, OSError, RuntimeError):
                if attached(serial) and sid in slots and sid in visible_subjects() and src == slots[sid].data:
                    failed.add(sid)
                    slots[sid].content = retry_button(sid, serial)
                    ui._update_transition_layer(slots[sid])
            finally:
                pending.discard(sid)
                schedule_thumbnails()

        def visible_subjects():
            # Include a few following rows so a short swipe already has artwork.
            window = listing.controls[max(0, first_row - 2):first_row + visible_rows + 4]
            return [row.data["subject_id"] for row in window if isinstance(row, ft.Row)
                    and isinstance(row.data, dict) and "subject_id" in row.data]

        def schedule_thumbnails():
            if not attached(version) or not self.current("oxygen_anime"):
                return
            subjects = visible_subjects()
            for sid in displayed.difference(subjects):
                slots[sid].content = None
                displayed.remove(sid)
                ui._update_transition_layer(slots[sid])
            for sid in subjects:
                if sid in failed or sid in pending:
                    continue
                original = cached_cover(sid) or cached_cover(slots[sid].data)
                if sid in displayed:
                    if original is not None and slots[sid].content.src != original:
                        show_thumbnail(sid, original)
                    continue
                hit = original or cached_thumbnail(sid)
                if hit is not None:
                    show_thumbnail(sid, hit)
                elif len(pending) < 3:
                    pending.add(sid)
                    ui.page.run_task(load_image, sid, version)

        def scrolled(event):
            nonlocal first_row, visible_rows
            visible_rows = max(1, int(event.viewport_dimension / (cover_height + 8)) + 1)
            fraction = max(0, min(1, event.pixels / event.max_scroll_extent)) if event.max_scroll_extent > 0 else 0
            first_row = round(max(0, len(listing.controls) - visible_rows) * fraction)
            schedule_thumbnails()

        listing.on_scroll = scrolled

        def open_post(post, serial):
            if not attached(serial):
                return
            if post.get("kind") == "anime":
                self.subject(post)
            else:
                ui.page.run_task(self.shared, post["id"])

        def open_subject(item, serial):
            if attached(serial) and self.current("oxygen_anime"):
                self.subject({**item, "kind": "anime"})

        def library(_):
            if attached(version) and self.current("oxygen_anime"):
                show_library(self)

        def favorite(post, *, refresh_saved=False):
            payload = favorite_payload(post)
            if payload and ui.feature_enabled("oxygen_favorites") and ui.feature_enabled("favorites"):
                button = ui.favorite_button("anime", payload)
                if refresh_saved:
                    toggle = button.on_click
                    def changed(event):
                        toggle(event)
                        if attached(version):
                            render()
                    button.on_click = changed
                return button
            return None

        def anime_row(item, *, saved=False):
            sid = item["subject_id"]
            if item.get("nsfw") is True and catalog.get(sid, {}).get("requires_reveal") is not False and sid not in revealed:
                def reveal(_, ticket=version):
                    if attached(ticket) and self.current("oxygen_anime"):
                        revealed.add(sid)
                        render()
                return ft.ListTile(leading=ft.Icon(ft.Icons.VISIBILITY_OFF_OUTLINED),
                    title=ft.Text("此内容不适合展示"), subtitle=ft.Text("点击临时展示"), on_click=reveal)
            entry = cards.get(sid)
            if entry is not None and entry.data == item:
                return entry
            src = cover_url(item.get("cover_url"))
            if entry is None:
                slot = slots[sid] = ft.Container(width=cover_width, height=cover_height, border_radius=10,
                    bgcolor=ui.palette.card, alignment=ft.Alignment.CENTER, clip_behavior=ft.ClipBehavior.ANTI_ALIAS)
                detail = ft.ListTile(expand=True, content_padding=0, horizontal_spacing=4)
                entry = cards[sid] = ft.Row(controls=[slot, detail], spacing=10)
            else:
                slot, detail = entry.controls
                if src and src != slot.data:
                    failed.discard(sid)
            slot.data = src
            entry.data = item
            stats = []
            if date := item.get("air_date"):
                year, month = date.split("-")
                stats.append(f"{year} 年 {int(month)} 月")
            details = []
            if count := item.get("collection_count"):
                number = f"{count / 10000:.1f}".removesuffix(".0") + " 万" if count >= 10000 else str(count)
                details.append(f"{number} 收藏")
            if score := item.get("score"):
                details.append(f"{score:.1f} 分")
            if details:
                stats.append(" · ".join(details))
            subtitle = "\n".join(stats) or item.get("text")
            detail.title = ft.Text(item["title"], max_lines=2, weight=ft.FontWeight.W_600,
                                   overflow=ft.TextOverflow.ELLIPSIS)
            detail.subtitle = (ft.Text(subtitle, size=12, color=ui.palette.subtext,
                                       max_lines=2, overflow=ft.TextOverflow.ELLIPSIS) if subtitle else None)
            detail.trailing = favorite(item, refresh_saved=saved)
            detail.on_click = slot.on_click = lambda _, ticket=version: open_subject(item, ticket)
            return entry

        def render():
            anime_enabled = self.current("oxygen_anime")
            has_anime_post = False
            controls = []
            for post in posts.values():
                if isinstance(post, ft.ListTile):
                    controls.append(post)
                elif anime_enabled and not catalog_running:
                    match = catalog.get(post["subject_id"], {})
                    # Only the host catalogue can grant temporary display of a marked post.
                    if post.get("nsfw") is True and not match:
                        continue
                    item = {**match, **post, "cover_url": post["cover_url"] or match.get("cover_url", ""),
                            "text": post["text"] or match.get("text", "")}
                    if match.get("nsfw") is True:
                        item["nsfw"] = True
                    controls.append(anime_row(item))
                    has_anime_post = True
            if busy:
                controls.append(ft.ProgressRing(width=24, height=24))
            if post_error:
                controls.extend([ft.Text(post_error), ft.TextButton("重试搜索帖子",
                    on_click=lambda _, serial=version: ui.page.run_task(fetch, serial))])
            elif cursor and not busy:
                controls.append(ft.TextButton("加载更多帖子", on_click=lambda _, serial=version: ui.page.run_task(fetch, serial)))
            if anime_enabled:
                matches = [anime_row(item) for subject, item in catalog.items() if subject not in anime_posts]
                if matches:
                    if not anime_only:
                        controls.append(ft.Text("番剧", weight=ft.FontWeight.W_600, color=ui.palette.text))
                    controls.extend(matches)
                if catalog_running and query:
                    controls.append(ft.Text("正在搜索番剧…", color=ui.palette.subtext))
                if catalog_failed:
                    controls.append(ft.Text("番剧搜索暂不可用，请稍后重试。", color=ui.palette.subtext))
                    controls.append(ft.TextButton("重试搜索番剧", on_click=retry_catalog))
                elif query and not catalog_running and not catalog and not has_anime_post:
                    controls.append(ft.Text("没有找到匹配的番剧", color=ui.palette.subtext))
            if query and not controls:
                controls.append(ft.Text("没有找到相关帖子或番剧" if anime_enabled else "没有找到相关帖子"))
            if anime_enabled and not anime_only:
                controls.append(ft.TextButton("浏览番剧", icon=ft.Icons.MOVIE_OUTLINED, on_click=library))
            if anime_only and not query:
                saved = [favorite_payload(record.get("payload")) for record in
                         ui.store.favorite_records(ui._cache_scope()) if record.get("kind") == "anime"]
                saved = [item for item in saved if item]
                if saved and ui.feature_enabled("oxygen_favorites") and ui.feature_enabled("favorites"):
                    controls.append(ft.Text("已收藏", weight=ft.FontWeight.W_600, color=ui.palette.text))
                    controls.extend(anime_row(item, saved=True) for item in saved)
                else:
                    controls.append(ft.Text("输入名称搜索番剧", color=ui.palette.subtext))
            listing.controls = controls
            if anime_only and not query:
                kept = {row.data["subject_id"] for row in controls if isinstance(row, ft.Row)}
                for sid in cards.keys() - kept:
                    cards.pop(sid)
                    slots.pop(sid)
                    displayed.discard(sid)
                    failed.discard(sid)
            self.update()
            schedule_thumbnails()

        # 搜索框驱动两个独立数据源：这里分页查服务端帖子，fetch_catalog 在手机查番剧目录。
        # 它们经 render 合并展示，任一方超时都不应清空另一方已经显示的结果。
        async def fetch(serial):
            nonlocal busy, cursor, post_error
            if busy or not query or not attached(serial):
                return
            busy = True
            post_error = ""
            render()
            try:
                data = await self.api("feed", query={"phone": ui.phone, "q": query, "cursor": cursor or "", "limit": _LIMIT})
                if not attached(serial):
                    return
                for post in data["items"]:
                    pid = str(post.get("id") or "")
                    if not _ID.fullmatch(pid) or pid in posts:
                        continue
                    anime = post.get("kind") == "anime"
                    subject = post.get("subject_id")
                    if anime and subject and subject in anime_posts:
                        continue
                    if anime and (item := favorite_payload(post)):
                        anime_posts[subject] = pid
                        posts[pid] = {**item, "id": pid, "kind": "anime", "episode_id": post.get("episode_id")}
                        continue
                    if anime and not self.current("oxygen_anime"):
                        continue
                    posts[pid] = ft.ListTile(title=ft.Text(post.get("title") or post.get("text") or "帖子",
                        max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                        subtitle=ft.Text("番剧" if anime else post.get("author_name") or ""),
                        on_click=lambda _, p={**post, "id": pid}: open_post(p, serial))
                cursor = data.get("next_cursor")
            except (KeyError, RuntimeError, ValueError, OSError) as exc:
                if attached(serial):
                    post_error = str(exc)
            finally:
                if serial == version:
                    busy = False
                    if attached(serial):
                        render()

        async def fetch_catalog():
            nonlocal catalog_running, catalog_failed
            serial = version
            try:
                # A blocked external lookup cannot delay regular post results.
                # Coalesce rapid submissions into one active catalogue worker.
                while attached(version) and query and self.current("oxygen_anime"):
                    serial = version
                    try:
                        matches = None
                        if ui.page.platform == ft.PagePlatform.ANDROID:
                            try:
                                native = await ui._motion_service().search_full_animeko(query)
                            except Exception:
                                native = None
                            if isinstance(native, list):
                                matches = []
                                for row in native[:20]:
                                    if item := favorite_payload(row):
                                        # Display is the host's current search preference, never a saved permission.
                                        if item.get("nsfw") and row.get("requires_reveal") is False:
                                            item["requires_reveal"] = False
                                        matches.append(item)
                        if serial != version:
                            continue
                        if matches is None and attached(serial) and self.current("oxygen_anime"):
                            matches = await asyncio.to_thread(search_subjects, query)
                        if matches is None:
                            break
                    except (RuntimeError, ValueError, OSError):
                        if serial != version:
                            continue
                        catalog_failed = True
                        break
                    if serial != version:
                        continue
                    if attached(serial) and self.current("oxygen_anime"):
                        for item in matches:
                            sid = item["subject_id"]
                            if sid not in catalog or (item.get("nsfw") and
                                    (not catalog[sid].get("nsfw") or item.get("requires_reveal") is not False)):
                                catalog[sid] = item
                    break
            finally:
                catalog_running = False
                if attached(version):
                    render()

        async def submit(_=None, *, automatic=False):
            nonlocal query, cursor, busy, version, catalog_running, catalog_failed, post_error, first_row
            keyword = (field.value or "").strip()
            # IME submission and the input debounce may complete together.
            if keyword == query and (automatic or busy or catalog_running):
                return
            version += 1
            query, cursor, busy = keyword, None, False
            posts.clear()
            catalog.clear()
            anime_posts.clear()
            cards.clear()
            slots.clear()
            failed.clear()
            displayed.clear()
            revealed.clear()
            first_row = 0
            catalog_failed, post_error = False, ""
            serial = version
            if not attached(serial):
                return
            if query and self.current("oxygen_anime") and not catalog_running:
                catalog_running = True
                ui.page.run_task(fetch_catalog)
            if query and not anime_only:
                await fetch(serial)
            else:
                render()

        def retry_catalog(_):
            nonlocal catalog_running, catalog_failed
            if attached(version) and query and self.current("oxygen_anime") and not catalog_running:
                catalog_running, catalog_failed = True, False
                render()
                ui.page.run_task(fetch_catalog)

        async def auto_search():
            nonlocal auto_search_running
            try:
                while attached(version):
                    serial = typing_revision
                    await asyncio.sleep(max(0.0, last_edit_at + 0.45 - time.monotonic()))
                    if not attached(version):
                        return
                    if serial == typing_revision:
                        # Submit runs independently so a slow post request
                        # cannot postpone the user's next completed keyword.
                        ui.page.run_task(submit, automatic=True)
                        return
            finally:
                auto_search_running = False

        def edited(_):
            nonlocal typing_revision, last_edit_at, auto_search_running
            typing_revision += 1
            last_edit_at = time.monotonic()
            if attached(version) and not auto_search_running:
                auto_search_running = True
                ui.page.run_task(auto_search)

        field = ui.input_field("搜索番剧" if anime_only else "搜索帖子、番剧或作者", on_submit=submit)
        if anime_only and isinstance(initial_query, str):
            field.value = initial_query.strip()[:100]
        field.on_change = edited
        field.max_length = 100
        field.expand = True
        search_bar = ft.Row(controls=[field, ui.round_icon_button(ft.Icons.SEARCH, submit, tooltip="搜索")])
        ui.show_secondary(ft.Column(expand=True, controls=[ui.page_header("番剧" if anime_only else "搜索首页", back=ui.go_back),
            ft.Container(expand=True, padding=16, content=ft.Column(controls=[search_bar, listing]))]),
            kind=view_flag)
        origin = self.destination()
        if attached(version):
            ui._secondary_stack[-1]["resume_anime_covers"] = schedule_thumbnails
            render()
            if field.value:
                ui.page.run_task(submit)

    def subject(self, post):
        if not self.current("oxygen_anime"):
            return
        from jimi_oxygen_anime import AnimePage, favorite_payload, watch
        if _local_anime(post):
            # Local cards have a UI key but use the catalogue path even if native launch fails.
            post = {key: value for key, value in post.items() if key != "id"}
        self.stop_inline()
        if payload := favorite_payload(post):
            from jimi_personalization import record_anime

            if payload.get("recommendation_source") == "shared_card":
                # The sender controls the card text. Use the catalogue's title
                # for recommendation only when it is already available locally.
                if cached := (self._anime_archive or {}).get(payload["subject_id"]):
                    record_anime(self.ui, cached)
            else:
                record_anime(self.ui, post)
            self.ui.page.run_task(watch, self, post, self.destination())
        else:
            AnimePage(self, post).open()

    def player(self, title, url, *, feature="oxygen_feed", post_media=False, poster="", original="", post=None):
        if not self.current(feature):
            return
        if post_media and getattr(self.ui, "_feed_video_ready", False):
            self.stop_inline()
            destination = None

            def watched(event):
                ft.context.mark_update_called()
                stack = self.ui._secondary_stack
                if (self.current(feature) and self.ui._background_messages.visible
                        and self.destination() == destination and stack and not stack[-1].get("closing")
                        and event.control is view):
                    self._record_video_watch(post)

            view = self._make_video(url, "oxygen-detail-video", poster, original,
                                    on_watch=watched if post is not None else None, user_initiated=True)
            self.ui.show_secondary(ft.Column(expand=True, controls=[
                self.ui.page_header(title, back=self.ui.go_back), view]), kind=feature)
            destination = self.destination()
            return
        if not self.ui._embedded_browser_ready:
            self.ui.show_snack("请使用支持站内播放的 Android 客户端", True)
            return
        if post_media:
            url = url.replace("/api/oxygen/media/", "/api/oxygen/watch/")
        from jimi_liquid_glass import EmbeddedBrowser
        view = EmbeddedBrowser(url=url, dark=self.ui.dark, bgcolor="#202B3B" if post_media else "#000000",
                               expand=True)
        self.ui.show_secondary(ft.Column(expand=True, controls=[self.ui.page_header(title, back=self.ui.go_back), view]), kind=feature)

    async def react(self, post, action, redraw):
        if _local_anime(post):
            return
        ui, pid = self.ui, str(post["id"])
        key = "oxygen_likes" if action == "like" else "oxygen_favorites"
        token = pid, action
        if token in self.pending or not self.current(key):
            return
        self.pending.add(token)
        session = ui.session
        try:
            prop = "liked" if action == "like" else "favorited"
            data = await self.api(f"posts/{pid}/reaction", payload={"phone": ui.phone, "action": action, "enabled": not post.get(prop)})
            if ui.session is not session or not self.current(key):
                return
            value = data["post"]
            if action == "favorite":
                from jimi_personalization import record_public_bookmark

                record_public_bookmark(ui, value, value.get(prop))
            if value.get(prop) and self.current(key):
                from jimi_personalization import record_anime, record_text

                if post.get("kind") == "anime":
                    record_anime(ui, post, action)
                else:
                    record_text(ui, action, post.get("text"))
            for row in [post, *self.items]:
                if str(row["id"]) == pid:
                    row.update({field: value[field] for field in (prop, action+"_count")})
            self._post_signal(post, action if post[prop] else "un" + action)
            redraw(post)
            feed_redraw = self.reaction_views.get(pid, {}).get(action)
            if feed_redraw is not None and feed_redraw is not redraw:
                feed_redraw(post)
            if action == "favorite" and not post[prop] and self.remove_saved:
                self.remove_saved(pid)
            self.remember_feed(force=True)
            self.update()
        except (ValueError, OSError, RuntimeError, KeyError) as exc:
            self.failed(exc)
        finally:
            self.pending.discard(token)

    def can_share(self, post):
        if not self.current("oxygen_share"):
            return False
        if post.get("kind") == "anime" and not self.current("oxygen_anime"):
            return False
        if post.get("kind") == "image" and not self.ui._plus_quota_state().get("is_plus"):
            self.ui.show_snack("这个功能涉及到图片，仅限 Plus 用户使用")
            return False
        return True

    def share(self, post):
        if not self.can_share(post):
            return
        self.stop_inline()
        ui, choices = self.ui, []
        if self.current("oxygen_ai_forward") and all(ui.feature_enabled(key)
                for key in ("search", "ai_search", "oxygen_assistant")):
            async def to_ai(_=None):
                if not self.can_share(post) or not self.current("oxygen_ai_forward"):
                    return
                if _ is not None:
                    ui.close_dialog()
                if post.get("kind") == "anime":
                    title = str(post.get("title") or "").strip()[:200]
                    if title:
                        ui.oxygen_share_ai({"kind": "anime", "title": title})
                    return
                key = ("forward_ai", post["id"])
                if key in self.pending:
                    return
                self.pending.add(key)
                source = self.destination()
                try:
                    route = "posts/"+str(post["id"])+"/forward"
                    try:
                        result = await self.api(route, query={"phone":ui.phone})
                    except _AuthRequired:
                        if (source != self.destination() or not self.can_share(post)
                                or not await authorize_share(ui, rejected=ui.session.get("oxygen_token") or "")
                                or source != self.destination() or not self.can_share(post)):
                            return
                        result = await self.api(route, query={"phone":ui.phone})
                    if source == self.destination() and self.current("oxygen_ai_forward") and self.can_share(result["post"]):
                        ui.oxygen_share_ai(result["post"])
                except (KeyError, ValueError, RuntimeError, OSError) as exc:
                    if source == self.destination():
                        self.failed(exc)
                finally:
                    self.pending.discard(key)
            choices.append(ft.ListTile(title=ft.Text("发给小基米"), on_click=to_ai))
        if ui.feature_enabled("send_messages"):
            for label, group, rows in (("好友", False, ui.friends), ("群聊", True, ui.groups)):
                if not ui.feature_enabled("groups" if group else "friends"):
                    continue
                for row in rows:
                    target = {"id":str(row.get("id" if group else "phone") or ""),
                              "type":"group" if group else "friend", "name": row.get("name" if group else "nickname") or label}
                    if not target["id"]:
                        continue
                    choices.append(ft.ListTile(title=ft.Text(target["name"]), subtitle=ft.Text(label),
                        on_click=lambda _, who=target: ui.page.run_task(self.send_share, post, who)))
        if choices:
            ui.show_dialog("转发", ft.ListView(height=min(350,len(choices)*68), controls=choices),
                           [ft.TextButton("取消", on_click=lambda _:ui.close_dialog())])
        else:
            ui.show_snack("暂无可转发的对象")

    async def send_share(self, post, target):
        # 手机自动补入的番剧没有可供好友读取的服务端帖子。此时发送作品卡片；
        # 真实帖子则传 post_id，由接收端打开时再查询。不要把本机内部卡片 ID 当作远端帖子 ID。
        catalog = post.get("kind") == "anime" and (_local_anime(post) or not post.get("id"))
        key = ("share", post.get("kind"), post.get("subject_id") if catalog else post.get("id"), target["type"], target["id"])
        if (not self.can_share(post) or not self.ui.feature_enabled("send_messages")
                or not self.ui.feature_enabled("groups" if target["type"] == "group" else "friends")
                or key in self.pending):
            return
        ui = self.ui
        payload = anime_card(post) if catalog else {"kind":"oxygen_post","post_id":str(post["id"]),"query":"Oxygen 首页","url":"",
                   "title": (post.get("title") or post.get("text") or "Oxygen 帖子")[:100], "content":"点击查看帖子"}
        if payload is None:
            ui.show_snack("番剧分享内容无效", True)
            return
        self.pending.add(key)
        ui.close_dialog()
        try:
            if await ui._send_outgoing_share(ui._new_outgoing("", "share", share_data=payload), target, self.scope) and self.current():
                from jimi_personalization import record_anime, record_text

                if post.get("kind") == "anime":
                    record_anime(ui, post, "share")
                else:
                    record_text(ui, "share", post.get("text"))
                self._post_signal(post, "share")
                ui.show_snack("已转发")
        finally:
            self.pending.discard(key)

    async def shared(self, identifier):
        if not self.current() or not _ID.fullmatch(identifier):
            return
        source = self.destination()
        try:
            data = await self.api("posts/"+identifier, query={"phone":self.ui.phone})
            if source != self.destination():
                return
            if data["post"].get("kind") == "anime":
                self.subject(data["post"])
                return
            self.ui.show_secondary(ft.Column(expand=True, controls=[self.ui.page_header("帖子", back=self.ui.go_back),
                self.card(data["post"])]), kind="oxygen_feed")
        except (KeyError, ValueError, OSError, RuntimeError) as exc:
            if source == self.destination():
                self.failed(exc)

    def compose(self):
        if not self.current("oxygen_publish"):
            return
        self.stop_inline()
        ui = self.ui
        field = ft.TextField(label="内容", multiline=True, min_lines=3, max_lines=7, max_length=2000)
        notice = ft.Text("")
        status = ft.Text("", visible=False)
        upload_bar = ft.ProgressBar(value=0, visible=False)
        file = None
        kind = "text"
        request_id = uuid.uuid4().hex
        previous_body = None
        busy = False
        def video_allowed():
            return (self.current("oxygen_publish_video") and
                    getattr(getattr(ui, "_feature_flags", None), "flags", {}).get("chat_video", True))

        def remove(_):
            nonlocal file, kind, request_id
            if busy:
                return
            file, kind, request_id = None, "text", uuid.uuid4().hex
            notice.value = ""
            remove_file.visible = status.visible = upload_bar.visible = False
            ui.page.update()

        async def pick(k):
            nonlocal file,kind,request_id
            if busy or not self.current("oxygen_publish") or (k == "video" and not video_allowed()):
                return
            try:
                options = ["png","jpg","jpeg","webp"] if k=="image" else ["mp4","webm"]
                files = await ft.FilePicker().pick_files(file_type=ft.FilePickerFileType.CUSTOM,allowed_extensions=options)
                if files and not busy and self.current("oxygen_publish") and dialog.open:
                    if not files[0].path:
                        raise ValueError("无法读取所选文件")
                    selected = Path(files[0].path)
                    size = _attachment_size(selected, k)
                    file, kind = selected, k
                    request_id = uuid.uuid4().hex
                    notice.value = f"{file.name} · {size / (1 << 20):.1f} MB"
                    remove_file.visible = True
                    status.visible = upload_bar.visible = False
                    ui.page.update()
            except (RuntimeError, OSError, ValueError) as exc:
                self.failed(exc)
        async def submit(_=None):
            nonlocal busy, previous_body, request_id
            if busy or not self.current("oxygen_publish") or not dialog.open:
                return
            if kind == "video" and not video_allowed():
                ui.show_snack("视频上传已关闭", True)
                return
            body = (field.value or "").strip()
            if not body and not file:
                ui.show_snack("请填写文字或选择附件", True)
                return
            if previous_body is not None and previous_body != body:
                request_id = uuid.uuid4().hex
            previous_body = body
            busy = True
            field.disabled = actions.disabled = cancel.disabled = publish.disabled = True
            status.value, status.visible = ("正在准备上传…" if file else "正在发布…"), True
            upload_bar.value, upload_bar.visible = 0, bool(file)
            ui.page.update()
            latest = None

            def progress(sent, total):
                # The HTTP worker reports bytes without updating controls.
                nonlocal latest
                latest = sent, total

            async def display_progress():
                last = None
                while dialog.open and self.current("oxygen_publish"):
                    if latest is not None and latest != last:
                        last = latest
                        sent, total = last
                        upload_bar.value = sent / total
                        count = f"{sent / (1 << 20):.1f} / {total / (1 << 20):.1f} MB"
                        status.value = f"{count} · 已上传，正在发布…" if sent >= total else f"{count} · {sent * 100 // total}%"
                        ui.page.update(upload_bar, status)
                    await asyncio.sleep(.10)

            clock = asyncio.create_task(display_progress()) if file else None
            try:
                data = await self.api("posts", payload={"sender":ui.phone,"text":body,"kind":kind,"request_id":request_id},
                                      file=file, progress=progress if file else None)
                incoming = data["post"]
                if self.current("oxygen_publish"):
                    from jimi_personalization import record_text

                    record_text(ui, "publish", incoming.get("text"))
                    self._post_signal(incoming, "publish")
                self.items[:] = [incoming, *(row for row in self.items if row["id"] != incoming["id"])]
                if len(self.items) > 60:
                    del self.items[60:]
                self._prune_tickets()
                self.index = 0
                if dialog.open:
                    ui.close_dialog()
                self.select_video()
                self.paint()
                self.update()
            except (KeyError, OSError, RuntimeError, ValueError) as exc:
                status.value = "发布失败，可以重试。"
                self.failed(exc)
            finally:
                if clock is not None:
                    clock.cancel()
                busy = False
                field.disabled = actions.disabled = cancel.disabled = publish.disabled = False
                if dialog.open and self.current("oxygen_publish"):
                    ui.page.update()
        remove_file = ft.TextButton("移除附件", visible=False, on_click=remove)
        actions = ft.Row(wrap=True, controls=[ft.TextButton("图片", on_click=lambda _: ui.page.run_task(pick, "image")),
            ft.TextButton("视频", visible=video_allowed(), on_click=lambda _: ui.page.run_task(pick, "video")), remove_file])
        cancel = ft.TextButton("取消", on_click=lambda _: ui.close_dialog())
        publish = ft.TextButton("发布", on_click=submit)
        dialog = ui.show_dialog("发布", ft.Column(tight=True,
            controls=[field, actions, notice, upload_bar, status]), [cancel, publish])

    def saved_view(self, prefix):
        listing = favorite_list_view(list(prefix))
        self.saved = listing
        cursor, busy = None, False
        rows = []
        def render():
            listing.controls = [*prefix, *rows] or [ft.Text("暂无收藏")]
            if cursor:
                listing.controls.append(ft.TextButton("加载更多",on_click=more))
        def remove(pid):
            rows[:] = [c for c in rows if c.data != pid]
            render()
        self.remove_saved = remove
        async def more(_=None):
            nonlocal cursor, busy
            if busy or not self.current("oxygen_favorites") or self.saved is not listing:
                return
            busy = True
            try:
                result = await self.api("feed", query={"phone":self.ui.phone,"limit":_LIMIT,"saved":1, "cursor":cursor or ""})
                if self.saved is not listing:
                    return
                for post in result.get("items",[]):
                    pid = str(post["id"])
                    title = ft.Text(post.get("title") or post.get("text") or "帖子", size=14.5,
                                    color=self.ui.palette.text, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS)
                    card = self.ui.card(title, padding=14, radius=18,
                                        on_click=lambda _, pid=pid: self.ui.page.run_task(self.shared, pid))
                    card.data = pid
                    rows.append(card)
                cursor = result.get("next_cursor")
                render()
                self.update()
            except (ValueError, OSError, RuntimeError) as exc:
                self.failed(exc)
                listing.controls = [*prefix, *rows, ft.TextButton("重新加载",on_click=more)]
                self.update()
            finally:
                busy = False
        self.ui.page.run_task(more)
        return listing


def _feed(ui):
    feed = getattr(ui,"_oxygen_feed",None)
    if feed is None or feed.scope != ui._cache_scope():
        feed = ui._oxygen_feed = Feed(ui)
    return feed


def build(ui):
    return _feed(ui).build() if ui.feature_enabled("oxygen_feed") else ft.Container(expand=True)


def saved_view(ui, *, prefix=()):
    if ui.feature_enabled("oxygen_favorites"):
        return _feed(ui).saved_view(tuple(prefix))
    return favorite_list_view(list(prefix) or [ft.Text("暂无收藏")])


def open_shared(ui, identifier):
    if not ui.oxygen_active:
        ui.show_snack("切换至 JIMI Oxygen 后即可查看帖子")
        return
    if not ui.feature_enabled("oxygen_feed"):
        ui.show_snack("首页功能已关闭")
        return
    return ui.page.run_task(_feed(ui).shared, str(identifier))


def open_shared_anime(ui, source):
    card = anime_card(source)
    if not card:
        ui.show_snack("番剧卡片无效", True)
    elif not ui.oxygen_active:
        ui.show_snack("切换至 JIMI Oxygen 后即可观看")
    elif not ui.feature_enabled("oxygen_anime"):
        ui.show_snack("番剧功能已关闭")
    else:
        _feed(ui).subject({**card, "kind": "anime", "recommendation_source": "shared_card"})


async def consume_anime_share(ui):
    """Returning from the embedded player only opens a picker. The user chooses the recipient."""
    if (not ui.oxygen_active or not ui.phone or not ui._background_messages.visible
            or ui._stopped or ui._full_account_ban or ui._policy_pending()):
        return
    scope = ui._cache_scope()
    try:
        result = await ui._motion_service().take_anime_share(scope)
    except Exception:
        return  # Standalone/older shells have no native inbox.
    card = anime_card(result)
    if card and scope == ui._cache_scope() and ui.oxygen_active and ui._background_messages.visible:
        _feed(ui).share({**card, "kind": "anime"})


# 普通切页和彻底丢弃状态是两级释放。前者停止计时、预取、播放并解除控件引用，
# 后者由 dispose 再移除 Feed 实例。增加常驻媒体任务时，一起检查这两条退出路径。
def leave_home(ui):
    """Unmount media when the dock changes tabs; retain only this account's bounded feed window."""
    feed = getattr(ui, "_oxygen_feed", None)
    if feed is not None:
        feed._cancel_dwell()
        feed._cancel_video_start()
        feed.remember_feed(force=True)
        feed._set_video_prefetch(())
        feed.inline_id = None
        feed.panel = None
        feed.release_cards()
        if not feed.items and not feed.loading:
            feed.loaded = False


def dispose(ui):
    leave_home(ui)
    ui._oxygen_feed = None
