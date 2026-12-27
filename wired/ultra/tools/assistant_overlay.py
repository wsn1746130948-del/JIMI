"""Add local launcher destinations and draft handoff to the staged JimiRig client."""

if __package__:
    from .panel_avatars import _PanelAvatars
else:
    from panel_avatars import _PanelAvatars

# BEGIN MOBILE
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import struct
import time
from urllib.parse import urlsplit


def _files():
    data = os.environ.get("FLET_APP_STORAGE_DATA")
    if not data or os.environ.get("FLET_PLATFORM") != "android":
        return None
    root = Path(data)
    return root.parent if root.is_absolute() and root.name == "data" else None


def _ready(ui):
    return bool(ui.phone and ui._startup_access_ready and not ui._full_account_ban
                and not ui._policy_pending() and not getattr(ui, "_policy_gate_visible", False))


def _allowed(ui):
    return bool(_ready(ui) and ui.oxygen_active
                and all(ui.feature_enabled(k) for k in ("search", "oxygen_assistant", "ai_search")))


def _identity(ui):
    return ui._cache_scope(), id(ui.session)


def revoke(ui):
    """Forget the session and any outstanding plaintext, including after process restart."""
    ui._rig_recipient = None
    ui._rig_watch = None
    root = _files()
    if root is not None:
        for name in ("rig-session", "rig-prompt.json", "rig-claim.json", "rig-session.tmp"):
            try:
                (root / name).unlink(missing_ok=True)
            except OSError:
                pass


def _take(root, token):
    # Atomically detach this request so concurrent delivery cannot delete its successor.
    claim = root / "rig-claim.json"
    try:
        (root / "rig-prompt.json").replace(claim)
    except FileNotFoundError:
        return None
    try:
        if claim.stat().st_size > 32768:
            return None
        row = json.loads(claim.read_text(encoding="utf-8"))
        if not isinstance(row, dict) or row.get("session") != token:
            return None
        ts = row.get("timestamp")
        text = row.get("text")
        if (type(ts) not in (int, float) or not -3 <= time.time() - ts <= 60
                or not isinstance(text, str) or len(text) > 4096 or not text.strip()
                or "\0" in text):
            return None
        text.encode("utf-8")
        return text
    except (ValueError, OverflowError, RecursionError):
        return None
    finally:
        claim.unlink(missing_ok=True)


def _occupied(target):
    draft = target.field.value if target.field is not None else target.draft
    return (bool(draft) or target.busy or target.shared is not None or target.pending_question
            or target.composer.attachments or target.composer._picking or target.composer._sending)


def _prefill(ui, identity, text):
    if (not _allowed(ui) or identity != _identity(ui) or ui._stopped
            or not ui._background_messages.visible or ui._secondary_stack
            or ui._functions._active is not None or ui._navigation_transitioning):
        return False
    if ui._oxygen_search is not None and _occupied(ui._oxygen_search):
        return False
    ui.show_primary("search", animate=False)
    target = ui._oxygen_search
    if not target or target.identity != identity or target.field is None or _occupied(target):
        return False
    target._select(1)
    if (not target.composer._current() or not _allowed(ui)
            or identity != _identity(ui) or _occupied(target)):
        return False
    target.field.value = text
    target.composer.changed()
    target.field.update()
    return True


def _deliver(ui, root, recipient):
    if not (root / "rig-prompt.json").is_file():
        return
    identity, token = recipient
    text = _take(root, token)
    if text and not _prefill(ui, identity, text) and identity == _identity(ui):
        ui.show_snack("已保留当前页面和草稿，请在小基米中手动粘贴。", neutral=True)


_ROUTES = {"jimi": None, "chat": "chat", "life": "oxygen_life", "video": "oxygen_feed", "anime": "oxygen_anime"}


def logout(ui):
    release_shortcut(ui)
    service = getattr(ui, "_rig_ai", None)
    if service is not None:
        service.close("login")
    revoke(ui)
    root = _files()
    if root is not None:
        try:
            (root / "rig-route.json").unlink(missing_ok=True)
        except OSError:
            pass


def _take_route(root):
    path = root / "rig-route.json"
    if not path.is_file():
        return None
    claim = root / "rig-route-claim.json"
    try:
        path.replace(claim)
    except FileNotFoundError:
        return None
    try:
        if claim.stat().st_size > 1024:
            return None
        row = json.loads(claim.read_text(encoding="utf-8"))
        if isinstance(row, dict):
            ts, route = row.get("timestamp"), row.get("route")
            if (type(ts) in (float, int) and -3 <= time.time() - ts <= 120
                    and isinstance(route, str) and route in _ROUTES):
                return route
    except (ValueError, OverflowError, RecursionError):
        pass
    finally:
        claim.unlink(missing_ok=True)
    return None


def _videos(feed, posts, known):
    from jimi_oxygen_feed import _ID
    for post in posts:
        if not isinstance(post, dict) or post.get("kind") != "video":
            continue
        key = str(post.get("id") or "")
        if _ID.fullmatch(key) and key not in known and feed.media(post):
            known.add(key)
            yield {**post, "id": key}


def _video_page(ui, feed):
    """Read the existing mixed feed without affecting its cursor or autoplay state."""
    import flet as ft
    from jimi_oxygen_feed import _LIMIT

    identity = _identity(ui)
    listing = ft.ListView(expand=True, spacing=12, padding=12)
    known, rows = set(), []
    busy, cursor = False, None

    def append(posts):
        for post in _videos(feed, posts, known):
            # Non-inline cards explicitly require a tap to enter the original player.
            rows.append(ft.Container(height=360, content=feed.card(post, inline=False)))

    def attached():
        return (feed.current() and _ready(ui) and identity == _identity(ui)
                and ui._background_messages.visible and feed.destination() == origin
                and ui._secondary_stack and not ui._secondary_stack[-1].get("closing"))

    def render(error=False):
        controls = list(rows)
        if not rows and not busy:
            controls.append(ft.Text("暂时无法读取视频" if error else "这批推荐里还没有视频"))
        if busy:
            controls.append(ft.Container(content=ft.ProgressRing(), alignment=ft.Alignment.CENTER))
        else:
            label = "重试" if error else ("加载更多" if cursor else "刷新视频")
            controls.append(ft.TextButton(label, on_click=more))
        listing.controls = controls

    async def more(_=None):
        nonlocal cursor, busy
        if busy or not attached():
            return
        query = {"phone": ui.phone, "ranked": 1, "limit": _LIMIT, "anime_mode": "local"}
        if cursor:
            query["cursor"] = cursor
        busy, error = True, False
        render()
        feed.update()
        try:
            result = await feed.api("feed", query=query)
            if attached():
                if not cursor:
                    known.clear()
                    rows.clear()
                append(result.get("items", [])[:_LIMIT])
                nxt = result.get("next_cursor")
                cursor = nxt if nxt and nxt != cursor else None
        except (ValueError, OSError, RuntimeError, TypeError, AttributeError):
            error, cursor = True, None
        finally:
            busy = False
            if attached():
                render(error)
                feed.update()

    feed.stop_inline()
    append(feed.items[:_LIMIT])
    cursor = feed.cursor if len(feed.items) <= _LIMIT else None
    render()
    ui.show_secondary(ft.Column(expand=True, controls=[
        ui.page_header("视频", back=ui.go_back), listing,
    ]), kind="oxygen_feed")
    origin = feed.destination()
    if not rows and attached():
        ui.page.run_task(more)


def _destination_allowed(ui, route):
    if route == "chat":
        return ui.feature_enabled("chat")
    return (ui.feature_enabled("oxygen") and ui.feature_enabled(_ROUTES[route])
            and (route != "anime" or ui.feature_enabled("oxygen_feed")))


class _Shortcut:
    """A scoped secondary page over Hydrogen. The primary shell and edition never change."""
    def __init__(self, ui, route):
        self.owner, self.route, self.identity = ui, route, _identity(ui)
        self.entry = self.feed = self.weather = None

    def __getattr__(self, name):
        return getattr(self.owner, name)

    def current(self):
        ui = self.owner
        return (getattr(ui, "_rig_shortcut", None) is self and _identity(ui) == self.identity
                and _ready(ui) and not ui._stopped and _destination_allowed(ui, self.route)
                and not getattr(ui, "_app_locked", False) and not getattr(ui, "_privacy_locked", False)
                and (self.entry is None or (not self.entry.get("closing")
                     and any(row is self.entry for row in ui._secondary_stack))))

    def show_secondary(self, view, **options):
        if not self.current():
            return
        ui = self.owner
        previous = ui._secondary_stack[-1] if ui._secondary_stack else None
        ui.show_secondary(view, **options)
        if ui._secondary_stack and ui._secondary_stack[-1] is not previous:
            entry = ui._secondary_stack[-1]
            entry["_rig_owner"] = self
            if self.entry is None:
                self.entry = entry

    def open(self):
        host = self
        if self.route == "life":
            import flet as ft
            from jimi_weather import Weather

            class WeatherPage(Weather):
                def current(self):
                    return host.weather is self and host.current() and self.scope == host._cache_scope()

            # The source Weather implementation retains its location consent,
            # permission check, cancellation and cache. Give it a secondary header.
            panel = self.weather = WeatherPage(self.owner)
            panel.panel = ft.Container()
            panel.paint(update=False)
            self.show_secondary(ft.Column(expand=True, controls=[
                self.owner.page_header("生活", back=self.owner.go_back),
                ft.ListView(expand=True, padding=16, controls=[panel.panel]),
            ]), kind="oxygen_life")
            if self.entry is not None:
                panel.start()
            return

        from jimi_oxygen_feed import Feed

        class ShortcutFeed(Feed):
            # Bind the lifetime to this authenticated stack entry, not a primary
            # Oxygen tab. Feed.api and its normal authorization path are inherited.
            def current(self, flag="oxygen_feed"):
                return (host.feed is self and self.scope == host._cache_scope() and host.current()
                        and host.feature_enabled("oxygen_feed") and host.feature_enabled(flag))

        self.feed = ShortcutFeed(self)
        if self.route == "anime":
            from jimi_oxygen_anime import show_library
            show_library(self.feed)
        else:
            _video_page(self, self.feed)


def release_shortcut(ui):
    host = getattr(ui, "_rig_shortcut", None)
    if host is not None:
        ui._rig_shortcut = None
        if host.weather is not None:
            host.weather.leave()
        if host.feed is not None:
            host.feed.stop_inline()


def popped(ui, entry):
    host = getattr(ui, "_rig_shortcut", None)
    if not host or not entry or entry.get("_rig_owner") is not host:
        return
    if entry is host.entry:
        release_shortcut(ui)
    elif host.current() and ui._secondary_stack:
        resume = ui._secondary_stack[-1].get("resume_anime_covers")
        if resume:
            resume()


def _return_to_app(ui):
    host = getattr(ui, "_rig_shortcut", None)
    if host is None:
        return True
    # Never pop the chat, editor or settings screen that was underneath the
    # shortcut. A notification or another overlay can also be on top of it.
    stack = ui._secondary_stack
    while stack and stack[-1].get("_rig_owner") is host:
        if not ui._pop_secondary_now():
            return False
    if any(entry.get("_rig_owner") is host for entry in stack):
        return False
    release_shortcut(ui)
    return True


def _route(ui, root):
    # Keep the request on disk during cold start / normal login. No credentials
    # or message data are accepted from this inbox. The route is single-use.
    if (not (root / "rig-route.json").is_file() or ui._stopped
            or not ui._background_messages.visible or not _ready(ui)
            or ui._navigation_transitioning or getattr(ui, "_secondary_closing", False)
            or getattr(ui, "_app_locked", False) or getattr(ui, "_privacy_locked", False)):
        return
    route = _take_route(root)
    if not route:
        return
    if not _return_to_app(ui) or route == "jimi":
        return
    if not _destination_allowed(ui, route):
        ui.show_snack("此功能暂未开放。", neutral=True)
        return
    if route != "chat" and not ui.oxygen_active and ui._functions._active is None:
        host = ui._rig_shortcut = _Shortcut(ui, route)
        try:
            host.open()
        finally:
            if host.entry is None:
                release_shortcut(ui)
        return
    if (ui._secondary_stack or ui._functions._active is not None
            or (getattr(ui, "active_tab", None) == "search" and ui._oxygen_search
                and _occupied(ui._oxygen_search))):
        ui.show_snack("已保留当前页面，请返回主界面后再打开快捷入口。", neutral=True)
        return
    ui.show_primary(route if route in ("life", "chat") else "home", animate=False)
    if route in ("video", "anime"):
        feed = getattr(ui, "_oxygen_feed", None)
        if not feed or not feed.current() or ui.active_tab != "home":
            ui.show_snack("首页未就绪，请稍后重试。", neutral=True)
            return
        if route == "anime":
            from jimi_oxygen_anime import show_library
            show_library(feed)
        else:
            _video_page(ui, feed)


def _ai_gate(ui):
    if not ui.phone:
        return "login", None
    if ui._full_account_ban or ui._policy_pending() or getattr(ui, "_policy_gate_visible", False):
        return "policy", None
    if ui._stopped or not ui._startup_access_ready:
        return "unavailable", None
    if (not ui.feature_enabled("search") or not ui.feature_enabled("ai_search")
            or ui.oxygen_active and not ui.feature_enabled("oxygen_assistant")):
        return "disabled", None
    model = ui._selected_ai_model_id()
    if not model:
        return "model", None
    return "ready", (_identity(ui), ui.oxygen_active, model)


def _ai_failure(exc):
    # Do not expose raw provider errors, request URLs, account data or prompts.
    code = getattr(exc, "code", "")
    if isinstance(exc, TimeoutError) or code == "AI_TIMEOUT":
        return "AI 服务响应超时，请稍后重试。"
    if code == "AI_HTTP_ERROR":
        status = re.search(r"[（(](\d{3})[）)]", str(exc))
        if status and status[1] in ("401", "403"):
            return "AI 服务拒绝授权，请检查所选模型的服务配置。"
        if status and status[1] == "429":
            return "AI 服务达到调用限制，请稍后重试。"
        return "AI 服务暂时拒绝了请求，请稍后重试或换一个模型。"
    if str(code).startswith("AI_CONFIG"):
        return "当前 AI 模型不可用，请在 Jimi 中检查模型设置。"
    return {
        "PLUS_LIMIT_REACHED": "本周期提问次数已用完，请等待额度重置。",
        "PLUS_COUNTER_UNAVAILABLE": "暂时无法读取提问额度，请检查设备存储空间。",
        "PLUS_STATUS_UNAVAILABLE": "提问额度尚未同步，请在 Jimi 联网同步后再试。",
        "AI_CONNECTION_ERROR": "无法连接所选 AI 服务，请检查网络或切换模型。",
        "AI_INVALID_RESPONSE": "AI 服务没有返回有效回答，请稍后重试。",
        "AI_CONTEXT_CHANGED": "账号或服务已切换，请重新提问。",
        "AI_REDIRECT_ERROR": "AI 服务地址不可用，请检查模型配置。",
        "POLICY_REQUIRED": "请先在 Jimi 确认用户协议。",
    }.get(code, "暂时无法获取 AI 回答，请检查模型设置后重试。")


def _hex(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value) is not None


def _panel_gate(ui):
    if not ui.phone:
        return "login", None
    if ui._full_account_ban or ui._policy_pending() or getattr(ui, "_policy_gate_visible", False):
        return "policy", None
    if (ui._stopped or not ui._startup_access_ready or getattr(ui, "_app_locked", False)
            or getattr(ui, "_privacy_locked", False)):
        return "unavailable", None
    flags = tuple(ui.feature_enabled(key) for key in (
        "chat", "friends", "groups", "send_messages", "favorites", "search",
        "oxygen_anime", "oxygen_favorites", "oxygen", "oxygen_feed", "oxygen_share"))
    if not (flags[4] or (flags[0] and (flags[1] or flags[2])) or (flags[8] and flags[9])):
        return "disabled", None
    return "ready", (_identity(ui), flags, ui.oxygen_active)


def _protected(row):
    return not isinstance(row, dict) or any(row.get(key) for key in (
        "locked", "private", "encrypted", "secure", "hidden", "protected",
        "is_private", "is_locked", "is_encrypted", "is_secure", "secure_group",
        "private_chat", "recalled", "deleted", "requires_unlock", "ciphertext"))


def _display_time(value):
    stamp = str(value or "").replace("T", " ")
    return stamp[:16] if re.fullmatch(r"(?:\d{4}-\d{2}-\d{2} )?\d{1,2}:\d{2}(?::\d{2})?(?:[+-]\d\d:\d\d)?", stamp) else ""


def _panel_item(key, title, text, stamp="", mine=False, unread=0):
    return {"id": key, "title": title[:64], "text": text[:2000], "time": _display_time(stamp),
            "mine": bool(mine), "unread": max(0, min(9999, unread)) if type(unread) is int else 0}


def _video_base(ui):
    # The JIMI server ties every public media path to the same numeric post ID.
    # Never pass arbitrary URLs, playback headers or account data to Android.
    base = ui.api.base_url.rstrip("/")
    parsed = urlsplit(base)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment or "\\" in base or any(c.isspace() for c in base)
            or parsed.path not in ("", "/")):
        return ""
    return base + "/api/oxygen/media/"


def _video_text(value, limit):
    if not isinstance(value, str) or "://" in value or "\0" in value:
        return ""
    return " ".join(value.split())[:limit]


class _LocalPanels:
    """Read ordinary conversations only on demand. Never open a room or advance a read cursor."""
    PAGE = 24

    def __init__(self, ui, root):
        self.ui, self.root = ui, root
        self.scope = self.job = self.opened = None
        self.read_request = None
        self.token = self.state = ""
        self.salt = b""
        self.checked = self.published = self.expires = 0
        self.seen, self.offered = {}, set()
        self.avatars = _PanelAvatars(self)
        self.videos, self.video_cursor, self.video_before = {}, None, 0
        self.before = 0
        self.recalled = set()

    def path(self, name):
        return self.root / ("rig-panel-" + name)

    def write(self, name, row):
        tmp = self.path(name + ".tmp")
        tmp.write_text(json.dumps(dict(row, timestamp=time.time(), session=self.token),
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path(name))

    def reset(self):
        self.avatars.reset()
        self.videos.clear()
        self.read_request = None
        self.video_cursor, self.video_before = None, 0
        self.before = 0
        self.recalled.clear()
        self.opened = self.scope = None
        self.token, self.salt = "", b""
        self.offered.clear()
        self.seen.clear()
        if self.job is not None and not self.job.done():
            self.job.cancel()
        self.job = None
        for name in ("active", "request.json", "claim.json", "reply.json", "reply.json.tmp"):
            try:
                self.path(name).unlink(missing_ok=True)
            except OSError:
                pass

    def sync(self, closing=None):
        state, scope = (closing, None) if closing else _panel_gate(self.ui)
        self.checked = time.monotonic()
        changed = state != self.state or scope != self.scope
        if changed or closing:
            self.reset()
            if scope:
                self.scope, self.token, self.salt = scope, secrets.token_hex(16), secrets.token_bytes(32)
        if changed or self.checked - self.published >= 20:
            self.write("status.json", {"state": state, "pid": os.getpid()})
            self.state, self.published = state, self.checked

    def opaque(self, name):
        return hashlib.blake2s(name.encode("utf-8"), key=self.salt, digest_size=16).hexdigest()

    def active(self, key, token):
        if not token or self.token != token or _panel_gate(self.ui) != ("ready", self.scope):
            return False
        try:
            return self.path("active").read_bytes() == key.encode("ascii")
        except OSError:
            return False

    def take(self):
        claim = self.path("claim.json")
        try:
            self.path("request.json").replace(claim)
            if claim.stat().st_size > 24576:
                return
            row = json.loads(claim.read_text(encoding="utf-8"))
            if not isinstance(row, dict) or row.get("session") != self.token:
                return
            action, key, thread = row.get("action"), row.get("id"), row.get("thread", "")
            ts, text = row.get("timestamp"), row.get("text", "")
            before = row.get("before", 0)
            if (not _hex(key) or key in self.seen or type(ts) not in (float, int)
                    or not -3 <= time.time() - ts <= 15 or not self.active(key, self.token)
                    or action not in ("chats", "messages", "send", "favorites", "anime", "videos", "playVideo")
                    or type(before) is not int or not 0 <= before <= 2147483647
                    or (before and action not in ("messages", "videos"))
                    or (not _hex(thread) if action in ("messages", "send", "playVideo") else thread != "")
                    or not isinstance(text, str) or len(text) > 2000 or "\0" in text
                    or (not text.strip() if action == "send" else text != "")):
                return
            text.encode("utf-8")
            now = time.monotonic()
            self.seen = {k: t for k, t in self.seen.items() if now - t < 30}
            self.seen[key] = now
            return key, self.token, action, thread, text.strip(), before
        except (OSError, ValueError, OverflowError, RecursionError):
            return
        finally:
            claim.unlink(missing_ok=True)

    async def media(self, key, token, action, thread, before, scope):
        ui = self.ui
        if not _destination_allowed(ui, "anime" if action == "anime" else "video"):
            raise PermissionError
        if action == "anime":
            share = (ui.feature_enabled("oxygen_share") and isinstance(scope, str)
                     and re.fullmatch("[a-f0-9]{64}", scope))
            return [], {"shareScope": scope} if share else {}
        if action == "playVideo":
            if thread not in self.videos:
                raise PermissionError
            post_id, title, source = self.videos[thread]
            if not source or _video_base(ui) + post_id != source:
                raise PermissionError
            return [], {"mediaUrl": source, "mediaTitle": title}
        if before and (before != self.video_before or not self.video_cursor):
            raise PermissionError
        if not _video_base(ui):
            raise ConnectionError
        from jimi_oxygen_feed import Feed, _LIMIT

        owner = self

        class PanelFeed(Feed):
            # The launcher is independent of the active Hydrogen/Oxygen tab.
            # Keep Feed.api's token, failover and post-request checks intact.
            def current(self, flag="oxygen_feed"):
                return (owner.active(key, token) and _destination_allowed(ui, "video")
                        and ui.feature_enabled(flag))

        feed = PanelFeed(ui)
        query = {"phone": ui.phone, "ranked": 1, "limit": _LIMIT, "anime_mode": "local"}
        if before:
            query["cursor"] = self.video_cursor
        result = await feed.api("feed", query=query)
        if not feed.current():
            raise PermissionError
        base = _video_base(ui)
        if not base:
            raise ConnectionError
        # Publish a complete page only after the account, flags and request
        # marker have all been revalidated. Never serialize the server cursor.
        offers = self.videos.copy() if before else {}
        items = []
        known = {post_id for post_id, _, _ in offers.values()}
        rows = result.get("items", [])[:_LIMIT]
        public = (row for row in rows if not _protected(row) and not row.get("nsfw"))
        for row in _videos(feed, public, known):
            post_id = row["id"]
            source = base + post_id
            if feed.media(row) != source:
                continue
            title = _video_text(row.get("title"), 190)
            text = _video_text(row.get("text"), 180)
            author = _video_text(row.get("author_name"), 64)
            handle = self.opaque("video:" + post_id)
            offers[handle] = post_id, title or text or "视频", source
            items.append(_panel_item(handle, title or text or "视频", author or (text if title else ""),
                                     row.get("created_at")))
        cursor = result.get("next_cursor")
        if (not isinstance(cursor, str) or not cursor or len(cursor) > 128
                or cursor == query.get("cursor") or len(offers) >= 192):
            cursor = None
        self.videos, self.video_cursor = offers, cursor
        self.video_before = secrets.randbelow(2147483647) + 1 if cursor else 0
        return items, {"hasMore": bool(cursor), "before": self.video_before}

    def favorites(self):
        ui = self.ui
        if not ui.feature_enabled("favorites"):
            raise PermissionError
        results = []
        for entry in ui.store.favorite_records(ui._cache_scope()):
            if _protected(entry):
                continue
            kind, data = entry.get("kind"), entry.get("payload")
            if _protected(data):
                continue
            if kind == "result" and ui.feature_enabled("search"):
                label = "搜索结果"
            elif (kind == "anime" and ui.oxygen_active and ui.feature_enabled("oxygen_anime")
                  and ui.feature_enabled("oxygen_favorites")):
                label = "番剧"
            else:
                continue  # Never surface conversations, AI answers or search history.
            title = data.get("title")
            if not isinstance(title, str) or not title.strip() or "://" in title:
                continue
            key = self.opaque("favorite:" + str(entry.get("id") or title))
            results.append(_panel_item(key, title.strip(), label, entry.get("created_at")))
            if len(results) >= 40:
                break
        return results

    async def rooms(self, scope):
        ui = self.ui
        if not ui.feature_enabled("chat"):
            raise PermissionError
        if ui._contacts_scope == scope:
            contacts = {"friends": list(ui.friends), "groups": list(ui.groups)}
        else:
            # Oxygen may not have mounted its chat tab yet. Use the scope-bound
            # ordinary contacts cache without mounting a tab or fetching contacts.
            contacts = await asyncio.to_thread(ui.store.read_cache, scope, "contacts",
                                               max_bytes=4*1024*1024, raise_errors=True)
        if not self.scope or self.scope[0][0] != scope:
            return {}
        result = {}
        for kind, flag, field in (("friend", "friends", "phone"), ("group", "groups", "id")):
            if not ui.feature_enabled(flag):
                continue
            for row in contacts.get(flag, []):
                if _protected(row) or not row.get(field):
                    continue
                name = ui._chat_display_name(row) if kind == "friend" else str(row.get("name") or "群聊")
                chat = {"type": kind, "id": str(row[field]), "name": name,
                        "avatar": row.get("avatar"), "member_details": row.get("member_details")}
                result[self.opaque(ui._chat_cache_key(chat))] = (chat, row.get("unread_count", 0))
        return result

    def message_id(self, chat, msg, index):
        key = msg.get("id") or msg.get("client_message_id")
        if not key:
            key = f"slot:{index}:{msg.get('sender')}:{msg.get('time')}"
        return self.opaque(f"message:{chat['type']}:{chat['id']}:{key}")

    def message(self, chat, msg, index=0, profiles=None, preview=False):
        if _protected(msg) or msg.get("_send_state") or msg.get("_sync_recall"):
            return None
        kind = msg.get("type") or "text"
        text = msg.get("msg") if kind == "text" else {
            "image": "[图片]", "file": "[文件]", "video": "[视频]",
            "audio": "[语音]" if (isinstance(msg.get("attachment"), dict)
                                 and msg["attachment"].get("voice")) else "[音频]",
            "share": "[分享]",
        }.get(kind)
        if not isinstance(text, str) or not text.strip():
            return None
        key = self.message_id(chat, msg, index)
        if key in self.recalled:
            return None
        sender = str(msg.get("sender") or "")
        mine = sender == self.ui.phone
        title = chat["name"]
        if not mine and chat["type"] == "group":
            name = msg.get("sender_name")
            title = name if isinstance(name, str) and name and name != sender else "群成员"
        item = _panel_item(key, "我" if mine else title, text, msg.get("time"), mine)
        if not preview:
            avatar = self.ui.session.get("avatar") if mine else (profiles or {}).get(sender)
            avatar = avatar or msg.get("avatar") or msg.get("sender_avatar")
            if not mine and chat["type"] == "friend":
                avatar = avatar or chat.get("avatar")
            item["avatar"] = self.avatars.offer(avatar or "")
        return item

    def previews(self, scope, rooms):
        # Use only JIMI's bounded ordinary previews; never touch the private
        # conversation or encrypted group stores and never request their keys.
        result = {}
        for key, (chat, _) in list(rooms.items())[:40]:
            if not self.scope or self.scope[0][0] != scope:
                break
            data = self.ui.store.read_chat_preview(scope, self.ui._chat_cache_key(chat))
            rows = data.get("messages") if not _protected(data) else None
            result[key] = rows[-1] if isinstance(rows, list) and rows else None
        return result

    def chat_list(self, rooms, previews):
        items = []
        for key, last in previews.items():
            if key not in rooms:
                continue
            chat, unread = rooms[key]
            latest = self.message(chat, last, preview=True)
            item = _panel_item(key, chat["name"], latest["text"][:80] if latest else "",
                               latest["time"] if latest else "", unread=unread)
            item["avatar"] = self.avatars.offer(chat.get("avatar") or "")
            items.append(item)
        return items

    def cached_page(self, scope, chat, before):
        # Read a bounded snapshot without replacing Jimi's full history with
        # a partial network page. A preview is still usable for oversized DB rows.
        name = self.ui._chat_cache_key(chat)
        data = self.ui.store.read_cache(scope, name, max_bytes=4*1024*1024, raise_errors=True)
        if not data:
            data = self.ui.store.read_chat_preview(scope, name) or {}
        if _protected(data):
            raise PermissionError
        rows = data.get("messages") or []
        end = max(len(rows), int(data.get("next_index") or 0))
        base = end - len(rows)
        stop = min(before or end, end) - base
        if stop <= 0 or (before and before > end):
            raise ConnectionError
        start = max(0, stop - self.PAGE)
        return rows[start:stop], base + start, start > 0

    async def history(self, key, token, scope, thread, chat, before):
        if before and (self.opened != thread or self.before != before):
            raise PermissionError
        ui = self.ui
        limit = min(before or self.PAGE, self.PAGE)
        offline = False
        try:
            rows, end = await ui.call_api(ui.api.get_messages, ui.phone, chat["id"], chat["type"],
                                          before - limit if before else None, limit, not before)
        except Exception as exc:
            if (not isinstance(exc, (TimeoutError, ConnectionError))
                    and getattr(exc, "code", "") not in ("CONNECTION_ERROR", "TIMEOUT")):
                raise
            if not self.active(key, token):
                raise PermissionError
            offline = True
            rows, start, more = await asyncio.to_thread(self.cached_page, scope, chat, before)
        if not self.active(key, token):
            raise PermissionError
        rooms = await self.rooms(scope)
        if thread not in rooms or not self.active(key, token):
            raise PermissionError
        chat = rooms[thread][0]
        # get_messages appends out-of-window tombstones. They must invalidate
        # older cached copies but never consume pagination slots.
        removed = {self.message_id(chat, row, 0) for row in rows if isinstance(row, dict)
                   and (row.get("type") == "recalled" or row.get("_sync_recall") or row.get("recalled"))
                   and (row.get("id") or row.get("client_message_id"))}
        # Send newly seen tombstones first on chats with long recall histories.
        revoked = list(removed.difference(self.recalled))[:512]
        if len(revoked) < 512:
            revoked.extend(list(removed.intersection(self.recalled))[:512 - len(revoked)])
        self.recalled.update(removed)
        if not offline:
            rows = [row for row in rows if not row.get("_sync_recall")]
            start = max(0, end - len(rows))
            if before:
                if start != before - limit or end < before:
                    raise ValueError("history changed")
                rows = rows[:limit]
            else:
                rows = rows[-limit:]  # Legacy servers can return the entire conversation.
                start = max(0, end - len(rows))
            more = start > 0
        profiles = {}
        if chat["type"] == "group":
            profiles = {c["id"]: c["avatar"] for c, _ in rooms.values() if c["type"] == "friend"}
            for member in chat.get("member_details") or []:
                if not _protected(member) and member.get("phone") and member.get("avatar"):
                    profiles[str(member["phone"])] = member["avatar"]
        items = []
        for index, msg in enumerate(rows, start):
            item = self.message(chat, msg, index, profiles)
            if item:
                items.append(item)
        return items, {"before": start, "hasMore": more, "offline": offline, "recalled": revoked}

    async def send(self, key, token, chat, text, scope):
        ui = self.ui
        if not ui.feature_enabled("send_messages") or not self.active(key, token):
            raise PermissionError
        outgoing = ui._new_outgoing(text, mentions=[])
        # The explicit Android Send id doubles as the existing server's
        # idempotency key. No retry, read acknowledgement or UI manipulation.
        outgoing.update(id="local-" + key, client_message_id=key)
        receipt = await ui.call_api(ui.api.send_message, ui.phone, chat["id"], chat["type"],
                                    text, "text", "", None, [], key)
        if self.token != token or _panel_gate(ui) != ("ready", self.scope):
            return []
        confirmed = receipt.get("message") if isinstance(receipt, dict) else None
        if not isinstance(confirmed, dict) or not confirmed.get("id"):
            raise ValueError
        ui._confirm_outgoing(receipt, outgoing, chat, scope)
        item = self.message(chat, confirmed)
        return [item] if item else []

    async def respond(self, key, token, action, thread, text, before=0):
        if not self.active(key, token):
            return
        ui, scope = self.ui, self.scope[0][0]
        error, items, page = "", [], {}
        try:
            if action == "favorites":
                items = self.favorites()
            elif action in ("anime", "videos", "playVideo"):
                items, page = await self.media(key, token, action, thread, before, scope)
            else:
                rooms = await self.rooms(scope)
                if not self.active(key, token):
                    return
                if thread and (thread not in self.offered or thread not in rooms):
                    raise PermissionError
                if action == "send":
                    if self.opened != thread:
                        raise PermissionError
                    items = await self.send(key, token, rooms[thread][0], text, scope)
                elif action == "messages":
                    items, page = await self.history(key, token, scope, thread, rooms[thread][0], before)
                else:
                    previews = await asyncio.to_thread(self.previews, scope, rooms)
                    rooms = await self.rooms(scope)
                    if not self.active(key, token):
                        return
                    items = self.chat_list(rooms, previews)
        except PermissionError:
            error = "denied"
        except Exception as exc:
            if action == "messages":
                error = ("暂时无法联网，本机没有这段聊天记录。" if isinstance(exc, ConnectionError)
                         else "无法获取聊天记录，请检查会话权限或刷新重试。")
            elif action == "videos":
                error = ("请连接 HTTPS 线路后观看视频。" if isinstance(exc, ConnectionError)
                         else "视频暂时无法加载，请稍后刷新。")
            elif action != "send":
                error = "暂时无法读取本机记录，请稍后再试。"
            elif getattr(exc, "code", "") in ("FEATURE_DISABLED", "MODERATION_UNAVAILABLE",
                    "CONTENT_FULL_BANNED", "ACCOUNT_FULL_BANNED", "POLICY_REQUIRED", "CONTENT_BLOCKED"):
                error = "消息未发送，请在 Jimi 查看权限或内容限制。"
            else:
                error = "发送结果未确认，请先核对聊天记录，避免重复发送。"
        if self.active(key, token):
            if action == "chats":
                self.offered = {item["id"] for item in items}
                self.opened = None
                self.before = 0
            if action == "messages":
                if not error or not before:
                    self.opened = thread if not error else None
                    self.before = page.get("before", 0) if page.get("hasMore") else 0
            self.write("reply.json", {"id": key, "items": items, "error": error, **page})
            self.expires = time.monotonic() + 10

    def tick(self):
        now = time.monotonic()
        pending = self.path("request.json").is_file()
        if pending or now - self.checked >= 5:
            self.sync()
        self.avatars.tick()
        if self.job and self.job.done():
            if not self.job.cancelled():
                self.job.exception()
            self.job = None
        elif self.job and self.read_request and not self.active(*self.read_request):
            # A cancelled read must not hold up the next tab for a whole
            # network timeout. Never abandon an in-flight message send here.
            self.job.cancel()
            self.job = None
        if self.expires and now >= self.expires:
            self.path("reply.json").unlink(missing_ok=True)
            self.expires = 0
        if pending and not self.job and (args := self.take()):
            self.read_request = args[:2] if args[2] != "send" else None
            self.job = asyncio.create_task(self.respond(*args))


class _InboxWake:
    """Wake the existing private inbox reader without polling more often.

    The file protocol is authoritative. Unsupported runtimes, missed events
    and queue overflow all fall back to the normal scheduled tick.
    """
    _WRITE = 0x00000008 | 0x00000080  # IN_CLOSE_WRITE | IN_MOVED_TO
    _CREATE = 0x00000100
    _IGNORED = 0x00008000
    _EVENT = struct.Struct("=iIII")

    def __init__(self, root):
        self.root, self.loop = root, asyncio.get_running_loop()
        self.fd, self.folder, self.session = -1, -1, -1
        self.token, self.event = "", asyncio.Event()
        if not hasattr(os, "O_NONBLOCK") or not hasattr(os, "O_CLOEXEC"):
            return
        try:
            import ctypes
            self.lib = ctypes.CDLL(None)
            self.fd = self.lib.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            if self.fd < 0:
                return
            self.root_watch = self._watch(root)
            if self.root_watch < 0:
                self.close()
                return
            self.loop.add_reader(self.fd, self._read)
        except (ImportError, AttributeError, NotImplementedError, OSError, RuntimeError, ValueError):
            self.close()

    def _watch(self, directory):
        # IN_ONLYDIR | IN_DONT_FOLLOW. No recursive scan of the files area.
        return self.lib.inotify_add_watch(self.fd, os.fsencode(directory),
                                          0x03000000 | self._WRITE | self._CREATE)

    def _avatars(self, token):
        if token != self.token:
            if self.session >= 0:
                self.lib.inotify_rm_watch(self.fd, self.session)
            self.session, self.token = -1, token
        base = self.root / "rig-panel-avatars"
        if self.folder < 0:
            self.folder = self._watch(base)
        if self.folder >= 0 and self.session < 0 and _hex(self.token):
            self.session = self._watch(base / self.token)

    def _read(self):
        try:
            data = os.read(self.fd, 16384)
        except BlockingIOError:
            return
        except OSError:
            self.close()
            return
        offset = 0
        while offset + self._EVENT.size <= len(data):
            wd, mask, _, size = self._EVENT.unpack_from(data, offset)
            offset += self._EVENT.size
            name = data[offset:offset + size].split(b"\0", 1)[0]
            offset += size
            if wd < 0:
                continue
            if mask & self._IGNORED:
                if wd == self.session:
                    self.session = -1
                if wd == self.folder:
                    self.folder = -1
                if wd == self.root_watch:
                    self.close()
                    return
            elif wd == self.root_watch and mask & self._WRITE and name in (
                    b"rig-panel-request.json", b"rig-ai-request.json"):
                self.event.set()
            elif ((wd == self.root_watch and name == b"rig-panel-avatars")
                  or (wd == self.folder and name == self.token.encode("ascii"))):
                # Android creates both directories lazily. Tick once now in
                # case a marker arrived before we could subscribe to its parent.
                self._avatars(self.token)
                self.event.set()
            elif wd == self.session and re.fullmatch(rb"[a-f0-9]{32}\.want", name):
                self.event.set()

    async def wait(self, seconds, token):
        if self.fd < 0:
            await asyncio.sleep(seconds)
            return
        if token != self.token:
            self._avatars(token)
        try:
            await asyncio.wait_for(self.event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass
        self.event.clear()

    def close(self):
        if self.fd >= 0:
            try:
                self.loop.remove_reader(self.fd)
            except (NotImplementedError, RuntimeError):
                pass
            os.close(self.fd)
            self.fd = -1


class _DesktopAI:
    """One live MobileUI, one private inbox. No network work without a Send marker."""
    def __init__(self, ui, root):
        self.ui, self.root = ui, root
        self.panels = _LocalPanels(ui, root)
        self.scope = self.token = self.thread = self.last = self.speech = None
        self.history = []
        self.seen = {}
        self.job = None
        self.state, self.published, self.checked = "", 0.0, 0.0

    def path(self, key):
        return self.root / ("rig-ai-" + key)

    def write(self, name, data):
        dst = self.path(name)
        temp = self.path(name + ".tmp")
        if isinstance(data, dict):
            data = json.dumps(dict(data, timestamp=time.time()), ensure_ascii=False)
        temp.write_text(data, encoding="utf-8")
        temp.replace(dst)

    def reset(self):
        self.scope = self.token = self.thread = self.last = None
        self.history.clear()
        self.seen.clear()
        if self.speech:
            self.speech.reset()
            self.speech = None
        if self.job is not None and not self.job.done():
            self.job.cancel()
        self.job = None
        for name in ("session", "active", "request.json", "claim.json", "reply.json",
                     "session.tmp", "reply.json.tmp"):
            try:
                self.path(name).unlink(missing_ok=True)
            except OSError:
                pass

    def publish(self, state):
        if state != self.state or time.monotonic() - self.published >= 20:
            self.write("status.json", {"state": state})
            self.state, self.published = state, time.monotonic()

    def close(self, state):
        self.ui._rig_ai = None
        self.reset()
        try:
            self.panels.sync(state)
            self.publish(state)
        except OSError:
            pass

    def sync(self):
        self.panels.sync()
        state, scope = _ai_gate(self.ui)
        self.checked = time.monotonic()
        if not self.state or scope != self.scope:
            self.reset()
            if scope:
                token = secrets.token_hex(16)
                self.write("session", token)
                self.scope, self.token = scope, token
        self.publish(state)

    def active(self, key, token):
        if not (token and self.token == token and self.ui._rig_ai is self
                and _ai_gate(self.ui) == ("ready", self.scope)):
            return False
        try:
            return self.path("active").read_bytes() == key.encode("ascii")
        except OSError:
            return False

    def take(self):
        path, claim = self.path("request.json"), self.path("claim.json")
        if not self.token or not path.is_file():
            return
        try:
            path.replace(claim)
            if claim.stat().st_size > 24576:
                return
            row = json.loads(claim.read_text(encoding="utf-8"))
            if not isinstance(row, dict) or row.get("session") != self.token:
                return
            key, thread = row.get("id"), row.get("thread")
            ts, text = row.get("timestamp"), row.get("text")
            if (not _hex(key) or key in self.seen or (thread is not None and not _hex(thread))
                    or type(ts) not in (int, float) or not -3 <= time.time() - ts <= 30
                    or not isinstance(text, str) or not text.strip() or len(text) > 2048
                    or "\x00" in text or not self.active(key, self.token)):
                return
            text.encode("utf-8")
            self.last = key
            now = time.monotonic()
            self.seen = {k: t for k, t in self.seen.items() if now - t <= 40}
            self.seen[key] = now
            return key, self.token, thread, text.strip()
        except (OSError, ValueError, OverflowError, RecursionError):
            return
        finally:
            claim.unlink(missing_ok=True)

    async def answer(self, key, token, thread, text):
        if not self.active(key, token):
            return
        # DeviceBrain reserves the hex prefix "plan" for one-use proposals.
        # Do not mix them with ordinary conversation or auto-narrate commands.
        planning = bool(thread and thread.startswith("706c616e"))
        if not planning and (not thread or self.thread != thread):
            self.thread, self.history = thread, []
        if self.speech and not planning:
            self.speech.reset()
        answer = error = ""
        try:
            # call_api freezes the initiating model and account. _run_ai checks
            # quota, reserves a slot and commits it only on a valid answer.
            history = [] if planning else list(self.history)
            result = await self.ui.call_api(self.ui._run_ai, text, history)
            value = result.get("answer") if isinstance(result, dict) else None
            if isinstance(value, str) and value.strip():
                answer = value.strip()[:12000]
            else:
                error = "AI 服务没有返回有效回答，请稍后重试。"
        except Exception as exc:
            error = _ai_failure(exc)
        if not self.active(key, token):
            return
        reply = {"id": key, "session": token, "answer": answer, "error": error}
        if thread:
            reply["thread"] = thread
        self.write("reply.json", reply)
        if planning:
            return
        if answer and thread:
            self.history = (self.history + [{"role": "user", "content": text},
                                            {"role": "assistant", "content": answer}])[-8:]
        if answer and self.ui.oxygen_active and getattr(self.ui, "_speech_config", None):
            from jimi_assistant_speech import AssistantSpeech
            if not self.speech:
                self.speech = AssistantSpeech(self.ui, on_change=lambda: None)
            # The existing per-account cloud_auto preference defaults to off.
            if self.speech.auto_enabled:
                self.speech.finished(key, answer)

    async def run(self):
        wake = _InboxWake(self.root)
        try:
            await self._serve(wake)
        finally:
            wake.close()

    async def _serve(self, wake):
        # Android HOME covers the JIMI Activity. PAUSE is expected, disconnect
        # and logout are not. No UI, feed, credentials or chat data are polled.
        while self.ui._rig_ai is self:
            if self.ui._stopped:
                self.close("unavailable")
                return
            try:
                self.panels.tick()
            except OSError:
                pass
            try:
                # Only stat the private inbox on idle ticks. Login, logout, mode
                # switches, a new request and reply publication check immediately.
                pending = self.path("request.json").is_file()
                if pending or time.monotonic() - self.checked >= 5:
                    self.sync()
                if self.job and self.job.done():
                    if not self.job.cancelled():
                        self.job.exception()
                    self.job = None
                if self.job and not self.active(self.last, self.token):
                    self.job.cancel()
                    self.job = None
                if pending and self.job is None and (request := self.take()):
                    self.job = asyncio.create_task(self.answer(*request))
                reply = self.path("reply.json")
                try:
                    if self.last and reply.is_file() and time.time() - reply.stat().st_mtime > 30:
                        reply.unlink(missing_ok=True)
                except FileNotFoundError:
                    pass  # The Android reader claimed the reply between checks.
            except Exception:
                self.close("unavailable")
                return
            await wake.wait(1 if self.token or self.panels.token else 6, self.panels.token)


def start(ui):
    root = _files()
    if root is None:
        return
    service = getattr(ui, "_rig_ai", None)
    try:
        if service is None:
            ui._rig_ai = service = _DesktopAI(ui, root)
            service.sync()
            ui.page.run_task(service.run)
        else:
            service.sync()
    except Exception:
        if service:
            service.close("unavailable")


async def _watch(ui, root, watch):
    # Some Android task switches leave the existing foreground activity resumed.
    while ui._rig_watch is watch and not ui._stopped and ui._background_messages.visible:
        await asyncio.sleep(1)
        if ui._rig_watch is not watch or ui._stopped or not ui._background_messages.visible:
            return
        try:
            _route(ui, root)
            recipient = ui._rig_recipient
            if recipient and _identity(ui) == recipient[0] and _allowed(ui):
                _deliver(ui, root, recipient)
            elif recipient:
                activate(ui)
                return
        except Exception:
            # An optional launcher handoff must never disrupt a login or chat.
            revoke(ui)
            return


def activate(ui):
    root = _files()
    if root is None:
        return
    start(ui)
    try:
        identity = _identity(ui)
        recipient = getattr(ui, "_rig_recipient", None)
        if not _allowed(ui):
            revoke(ui)
            recipient = None
        elif not recipient or recipient[0] != identity:
            revoke(ui)
            token = secrets.token_hex(16)
            pending = root / "rig-session.tmp"
            pending.write_text(token, encoding="ascii")
            pending.replace(root / "rig-session")
            ui._rig_recipient = recipient = (identity, token)
        if _ready(ui) and not ui._stopped and ui._background_messages.visible:
            _route(ui, root)
            if recipient:
                _deliver(ui, root, recipient)
            ui._rig_watch = object()
            ui.page.run_task(_watch, ui, root, ui._rig_watch)
    except Exception:
        revoke(ui)

# END MOBILE

import io
import tempfile
from zipfile import ZipFile


def _rewrite_zip(source, destination, updates):
    with ZipFile(source) as original, ZipFile(destination, "w") as patched:
        if len(set(original.namelist())) != len(original.namelist()):
            raise ValueError("Refusing duplicate archive members")
        for item in original.infolist():
            data = updates.pop(item.filename) if item.filename in updates else original.read(item)
            patched.writestr(item, data)
        for name, data in updates.items():
            patched.writestr(name, data, compress_type=8)


def _phone(source):
    if b"import rig_assistant" in source:
        return source
    # Display titles only. Preserve the original client's IDs, data keys,
    # network messages and the two supported launcher icon aliases.
    for label in (b'APP_NAME = "JIMI"', b'APP_TASK_TITLE = "JIMI"',
                  b'ft.Text("JIMI", size=34, weight=ft.FontWeight.W_600'):
        source = source.replace(label, label.replace(b'"JIMI"', b'"Jimi"'))
    hooks = {
        "import jimi_assistant_voice_prefs as voice_prefs": "import rig_assistant",
        "    page.data = ui": "    rig_assistant.revoke(ui)\n    rig_assistant.start(ui)",
        '        self.show_primary("home" if self.oxygen_active else "chat", animate=False)':
            "        rig_assistant.activate(self)",
        "        self.show_primary(current, animate=False)": "        rig_assistant.activate(self)",
        "        self._performance.resume()": "        rig_assistant.activate(self)",
        "    def _clear_secondary_views(self, *, update: bool = True) -> None:":
            "        rig_assistant.release_shortcut(self)",
        "    def _after_secondary_pop(self, entry: dict[str, Any] | None) -> None:":
            "        rig_assistant.popped(self, entry)",
        "    def _finish_logout(self) -> None:": "        rig_assistant.logout(self)",
    }
    lines = source.decode("utf-8").splitlines(keepends=True)
    for line, hook in hooks.items():
        indexes = [i for i, entry in enumerate(lines) if entry.rstrip("\r\n") == line]
        if len(indexes) != 1:
            raise ValueError(f"Check JIMI lifecycle hook: {line}")
        i = indexes[0]
        lines.insert(i + 1, hook + ("\r\n" if lines[i].endswith("\r\n") else "\n"))
    result = "".join(lines).encode("utf-8")
    compile(result, "jimitalk_phone.py", "exec")
    return result


def _speech(source):
    """Signal confirmed playback without sending questions, clips or credentials."""
    if b'rig-playing' in source:
        return source
    hook = b'                    self._state(reading, "playing")'
    if source.count(hook) != 1:
        raise ValueError('Check speech playback event location')
    source = source.replace(hook, hook + b'''
                    cache = os.environ.get("FLET_APP_STORAGE_CACHE")
                    tick = time.monotonic()
                    if cache and tick - getattr(self, "_rig_tick", 0) >= 0.65:
                        self._rig_tick = tick
                        try:
                            (Path(cache) / "rig-playing").touch()
                        except OSError:
                            pass''')
    compile(source, 'jimi_assistant_speech.py', 'exec')
    return source


def mobile_runtime():
    """The complete bridge, kept identical between staging and final APK validation."""
    runtime = Path(__file__).read_text(encoding="utf-8").split("# BEGIN MOBILE\n", 1)[1]
    helpers = Path(__file__).with_name("panel_avatars.py").read_text(encoding="utf-8")
    runtime = (runtime.split("# END MOBILE", 1)[0] + "\n" + helpers + "\n").encode("utf-8")
    compile(runtime, "rig_assistant.py", "exec")
    return runtime


def patch_payload(aar: Path):
    """Atomically overlay only the staged AAR. Keep all other package members."""
    aar = Path(aar).resolve(strict=True)
    if (aar.name != "serious_python_android.aar"
            or aar.is_relative_to(Path(os.environ.get("RIG_JIMI", Path(__file__).resolve().parents[3])).resolve())):
        raise ValueError("Expected a private copy of serious_python_android.aar")
    runtime = mobile_runtime()
    with ZipFile(aar) as archive:
        data = io.BytesIO(archive.read("assets/app.zip"))
    with ZipFile(data) as payload:
        phone = _phone(payload.read("jimitalk_phone.py"))
        updates = {"jimitalk_phone.py": phone, "rig_assistant.py": runtime}
        if "jimi_assistant_speech.py" in payload.namelist():
            updates["jimi_assistant_speech.py"] = _speech(payload.read("jimi_assistant_speech.py"))
        if ("rig_assistant.py" in payload.namelist() and payload.read("rig_assistant.py") == runtime
                and all(payload.read(k) == v for k,v in updates.items())):
            return
    app = io.BytesIO()
    _rewrite_zip(data, app, updates)
    with tempfile.TemporaryDirectory(dir=aar.parent) as folder:
        result = Path(folder) / aar.name
        _rewrite_zip(aar, result, {"assets/app.zip": app.getvalue()})
        result.replace(aar)
