"""Oxygen's vertical feed. The client keeps a bounded window of post metadata."""
from __future__ import annotations

import asyncio
import json
import mimetypes
from pathlib import Path
import re
from urllib import error, parse, request
import uuid

import flet as ft


_LIMIT = 12
_ID = re.compile(r"[1-9][0-9]{0,18}\Z")


class _AuthRequired(ValueError):
    pass


def _multipart(fields, file, kind):
    limit = (8 if kind == "image" else 32) << 20
    total = file.stat().st_size
    if not 0 < total <= limit:
        raise ValueError(f"附件应小于等于 {limit >> 20} MB")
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
        yield suffix
    return chunks(), {"Content-Type": f"multipart/form-data; boundary={boundary}",
                      "Content-Length": str(len(prefix) + total + len(suffix))}


def _http(base, phone, token, route, query, payload, file):
    address = base.rstrip("/") + "/api/oxygen/" + route
    if query:
        address += "?" + parse.urlencode(query)
    headers = {"Accept": "application/json"}
    body = None
    if file:
        body, extra = _multipart(payload, file, payload["kind"])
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
        if exc.code == 401 or isinstance(detail, dict) and detail.get("code") == "OXYGEN_AUTH_REQUIRED":
            raise _AuthRequired(message or "请先验证当前账号") from None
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
        self.full_animeko_available = None

    def current(self, flag="oxygen_feed"):
        ui = self.ui
        return (getattr(ui, "_oxygen_feed", None) is self and self.scope == ui._cache_scope()
                and ui.oxygen_active and not ui._stopped and not ui._full_account_ban
                and not ui._policy_pending() and ui.feature_enabled(flag))

    def destination(self):
        stack = self.ui._secondary_stack
        return self.ui.active_tab, id(stack[-1]) if stack else None

    async def api(self, route, query=None, payload=None, file=None):
        ui = self.ui
        if not self.current():
            raise asyncio.CancelledError
        token = ui.session.get("oxygen_token") or await ui._load_oxygen_token()
        if not self.current():
            raise asyncio.CancelledError
        result = await ui.call_api(_http, ui.api.base_url, ui.phone, token,
                                   route, query, payload, file)
        if not self.current():
            raise asyncio.CancelledError
        return result

    def failed(self, exc, retry=None):
        if self.current():
            if isinstance(exc, _AuthRequired) and retry is not None:
                self.verify(retry)
            else:
                self.ui.show_snack(str(exc), True)

    def verify(self, retry):
        ui = self.ui
        field = ui.input_field("当前账号密码", password=True)
        busy = False
        async def confirm(_):
            nonlocal busy
            if busy or not self.current() or not field.value:
                return
            busy = True
            try:
                password, field.value = field.value, ""
                field.update()
                result = await self.api("auth", payload={"phone": ui.phone, "password": password})
                token = result.get("oxygen_token")
                if not isinstance(token, str) or not token:
                    raise ValueError("身份验证失败")
                if not dialog.open:
                    return
                ui.session["oxygen_token"] = token
                await ui._remember_oxygen_token(token)
                if not self.current() or not dialog.open:
                    return
                ui.close_dialog()
                await retry()
            except (ValueError, OSError, RuntimeError) as exc:
                self.failed(exc)
            finally:
                busy = False
        dialog = ui.show_dialog("验证 Oxygen 账号", field, [
            ft.TextButton("取消", on_click=lambda _: ui.close_dialog()),
            ft.TextButton("验证", on_click=confirm)])

    def media(self, post):
        value = post.get("media_url") or ""
        if not isinstance(value, str):
            return ""
        base = self.ui.api.base_url.rstrip("/")
        relative = value.removeprefix(base + "/") if value.startswith(base + "/") else value.lstrip("/")
        if not re.fullmatch(r"api/oxygen/media/[1-9][0-9]{0,18}", relative):
            return ""
        return base + "/" + relative

    def update(self):
        if self.current():
            self.ui.page.update()

    def build(self):
        self.panel = ft.Container(expand=True)
        self.select_video()
        self.paint()
        if not self.loaded and not self.loading:
            self.ui.page.run_task(self.load)
        return ft.Stack(expand=True, controls=[
            self.panel,
            ft.SafeArea(left=8, top=0, right=8, avoid_intrusions_bottom=False,
                content=ft.Row(alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[ft.IconButton(icon=ft.Icons.SEARCH, tooltip="搜索首页", on_click=lambda _: self.search(),
                                        bgcolor=self.ui.palette.card, visible=self.ui.feature_enabled("oxygen_feed_search")),
                          ft.IconButton(icon=ft.Icons.ADD, tooltip="发布", on_click=lambda _: self.compose(),
                                        bgcolor=self.ui.palette.card, visible=self.ui.feature_enabled("oxygen_publish"))]))])

    def paint(self):
        if self.panel is None:
            return
        if not self.items:
            self.panel.content = ft.Container(alignment=ft.Alignment.CENTER, content=(
                ft.ProgressRing() if not self.loaded or self.loading else ft.TextButton("刷新首页", on_click=lambda _: self.ui.page.run_task(self.load))))
            return
        self.panel.content = ft.PageView(expand=True, horizontal=False, selected_index=self.index,
            key=f"oxygen-feed-{self.items[0]['id']}", controls=[self.card(p, inline=True) for p in self.items],
            on_change=self.changed)

    async def changed(self, e):
        if not self.current() or self.panel is None or self.panel.content is not e.control:
            return
        self.index = max(0, min(e.control.selected_index, len(self.items) - 1))
        if self.select_video():
            self.paint()
            self.update()
        if self.cursor and self.index + 3 >= len(self.items):
            await self.load()

    async def load(self):
        if self.loading or not self.current():
            return
        self.loading = True
        try:
            query = {"phone": self.ui.phone, "limit": _LIMIT}
            if self.cursor:
                query["cursor"] = self.cursor
            result = await self.api("feed", query=query)
            known = {p["id"] for p in self.items}
            new = [p for p in result.get("items", []) if isinstance(p, dict)
                   and p.get("kind") in {"text", "image", "video", "anime"}
                   and _ID.fullmatch(str(p.get("id") or "")) and p.get("id") not in known]
            self.items.extend(new)
            if len(self.items) > 60:
                drop = min(self.index, len(self.items) - 60)
                del self.items[:drop]
                self.index -= drop
            self.cursor = result.get("next_cursor")
            self.select_video()
        except (ValueError, OSError, RuntimeError) as exc:
            if self.panel is not None and self.ui.active_tab == "home" and not self.ui._secondary_stack:
                self.failed(exc, self.load)
        finally:
            self.loaded, self.loading = True, False
            if self.current() and self.panel is not None:
                self.paint()
                self.update()

    def select_video(self):
        current = self.items[self.index] if self.items else {}
        pid = (current.get("id") if current.get("kind") == "video" and self.ui._embedded_browser_ready
            and self.panel is not None and self.ui.active_tab == "home" and self.ui._background_messages.visible
            and not self.ui._secondary_stack else None)
        changed = pid != self.inline_id
        self.inline_id = pid
        return changed

    def stop_inline(self):
        if self.inline_id is not None:
            self.inline_id = None
            self.paint()
            self.update()

    def resume_inline(self):
        if self.current() and self.select_video():
            self.paint()
            self.update()

    def card(self, post, *, inline=False):
        ui, kind = self.ui, post["kind"]
        media = self.media(post)
        controls = []
        surface = None
        ink = "#FFFFFF" if media else ui.palette.text
        secondary_ink = "#C7D1D8" if media else ui.palette.subtext
        if kind == "image" and media:
            surface = ft.Image(src=media, fit=ft.BoxFit.CONTAIN, expand=True, cache_width=1080)
        if kind == "video" and media:
            watch = media.replace("/api/oxygen/media/", "/api/oxygen/watch/")
            if inline and post["id"] == self.inline_id and ui._embedded_browser_ready:
                from jimi_liquid_glass import EmbeddedBrowser
                surface = EmbeddedBrowser(key=f"post-video-{post['id']}", url=watch, dark=ui.dark,
                    bgcolor="#000000", expand=True, feed_gestures=True)
            else:
                def play(_):
                    if inline and ui._embedded_browser_ready and self.current():
                        self.inline_id = post["id"]
                        self.paint()
                        self.update()
                    else:
                        self.player("视频", watch)
                surface = ft.Container(alignment=ft.Alignment.CENTER,
                    content=ui.primary_button("播放视频", play, icon=ft.Icons.PLAY_ARROW))
        if kind == "anime":
            controls.extend([ft.Text(post.get("title") or "番剧", size=32, weight=ft.FontWeight.BOLD),
                             ui.primary_button("更多 · 查看番剧", lambda _: self.subject(post))])
        if post.get("text"):
            controls.append(ft.Text(post["text"], size=24 if kind == "text" else 16, color=ink,
                                    max_lines=3 if media else 10, overflow=ft.TextOverflow.ELLIPSIS,
                                    on_tap=lambda _: self.text_detail(post)))
        controls.append(ft.Text(post.get("author_name") or "", size=14, color=secondary_ink))
        actions = ft.Column(tight=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[])
        for op, key, prop, icon, selected in (
            ("like","oxygen_likes","liked",ft.Icons.FAVORITE_BORDER,ft.Icons.FAVORITE),
            ("favorite","oxygen_favorites","favorited",ft.Icons.STAR_BORDER,ft.Icons.STAR)):
            if self.current(key):
                count = ft.Text(str(post.get(op+"_count",0)), size=12, color=ink, text_align=ft.TextAlign.CENTER)
                toggle = ft.IconButton(icon=selected if post.get(prop) else icon,
                    tooltip="点赞" if op == "like" else "收藏", icon_color=ui.palette.accent if post.get(prop) else ink,
                )
                def paint_reaction(value, *, label=count, button=toggle, lit=selected, dim=icon, flag=prop, name=op):
                    label.value = str(value[name+"_count"])
                    button.icon = lit if value[flag] else dim
                    button.icon_color = ui.palette.accent if value[flag] else ink
                toggle.on_click = lambda _, a=op, redraw=paint_reaction: ui.page.run_task(self.react, post, a, redraw)
                actions.controls.extend([toggle, count])
        if self.current("oxygen_share"):
            actions.controls.append(ft.IconButton(icon=ft.Icons.REPLY, tooltip="转发", icon_color=ink, on_click=lambda _: self.share(post)))
        lower = 70 if inline else 16
        layers = []
        if surface is not None:
            layers.extend([ft.Container(top=0, left=0, right=0, bottom=0, bgcolor="#101416", content=surface),
                ft.Container(left=0, right=0, bottom=0, height=lower+154, ignore_interactions=True,
                    gradient=ft.LinearGradient(begin=ft.Alignment.TOP_CENTER, end=ft.Alignment.BOTTOM_CENTER,
                    colors=["#00000000", "#BF000000"]))])
        caption = ft.Column(tight=True, spacing=7, controls=controls)
        layers.append(ft.Container(left=22, right=74, bottom=lower+8 if surface else lower,
            top=None if surface else 64, alignment=None if surface else ft.Alignment.CENTER_LEFT, content=caption))
        layers.append(ft.Container(right=6, bottom=lower, content=actions))
        return ft.Container(expand=True, content=ft.Stack(expand=True, controls=layers))

    def text_detail(self, post):
        if self.current():
            self.stop_inline()
            self.ui.show_secondary(ft.Column(expand=True, controls=[self.ui.page_header("帖子", back=self.ui.go_back),
                ft.ListView(expand=True, padding=16, controls=[ft.Text(post["text"],size=17)])]), kind="oxygen_feed")

    def search(self):
        if not self.current("oxygen_feed_search"):
            return
        self.stop_inline()
        ui = self.ui
        query = ""
        cursor = None
        version = 0
        busy = False
        results = []
        listing = ft.ListView(expand=True, spacing=3)

        def attached(serial):
            return serial == version and self.current("oxygen_feed_search") and self.destination() == origin

        async def fetch(serial):
            nonlocal busy, cursor
            if busy or not query or not attached(serial):
                return
            busy = True
            listing.controls = [*results, ft.ProgressRing(width=24, height=24)]
            self.update()
            try:
                data = await self.api("feed", query={"phone": ui.phone, "q": query, "cursor": cursor or "", "limit": _LIMIT})
                if not attached(serial):
                    return
                for post in data["items"]:
                    pid = str(post.get("id") or "")
                    if _ID.fullmatch(pid):
                        results.append(ft.ListTile(title=ft.Text(post.get("title") or post.get("text") or "帖子", max_lines=2,
                            overflow=ft.TextOverflow.ELLIPSIS), subtitle=ft.Text(post.get("author_name") or ""),
                            on_click=lambda _, p=pid: ui.page.run_task(self.shared, p)))
                cursor = data.get("next_cursor")
                listing.controls = list(results) or [ft.Text("没有找到相关帖子")]
                if cursor:
                    listing.controls.append(ft.TextButton("加载更多", on_click=lambda _: ui.page.run_task(fetch, serial)))
            except (KeyError, RuntimeError, ValueError, OSError) as exc:
                if attached(serial):
                    listing.controls = [*results, ft.Text(str(exc)), ft.TextButton("重试",
                        on_click=lambda _: ui.page.run_task(fetch, serial))]
                    if isinstance(exc, _AuthRequired):
                        self.verify(lambda: fetch(serial))
            finally:
                if serial == version:
                    busy = False
                    if attached(serial):
                        self.update()

        async def submit(_=None):
            nonlocal query, cursor, busy, version
            version += 1
            query, cursor, busy = (field.value or "").strip(), None, False
            results.clear()
            listing.controls = []
            if not query:
                self.update()
                return
            await fetch(version)

        field = ui.input_field("搜索帖子、番剧或作者", on_submit=submit)
        field.max_length = 100
        field.expand = True
        search_bar = ft.Row(controls=[field, ui.round_icon_button(ft.Icons.SEARCH, submit, tooltip="搜索")])
        ui.show_secondary(ft.Column(expand=True, controls=[ui.page_header("搜索首页", back=ui.go_back),
            ft.Container(expand=True, padding=16, content=ft.Column(controls=[search_bar, listing]))]),
            kind="oxygen_feed_search")
        origin = self.destination()

    def subject(self, post):
        if not self.current("oxygen_anime"):
            return
        if self.ui._secondary_stack and self.ui._secondary_stack[-1]["kind"] == "oxygen_anime":
            return
        from jimi_oxygen_anime import AnimePage
        self.stop_inline()
        AnimePage(self, post).open()

    def player(self, title, url, *, feature="oxygen_feed"):
        if not self.current(feature):
            return
        if not self.ui._embedded_browser_ready:
            self.ui.show_snack("请使用支持站内播放的 Android 客户端", True)
            return
        from jimi_liquid_glass import EmbeddedBrowser
        view = EmbeddedBrowser(url=url, dark=self.ui.dark, bgcolor="#000000", expand=True)
        self.ui.show_secondary(ft.Column(expand=True, controls=[self.ui.page_header(title, back=self.ui.go_back), view]), kind=feature)

    async def react(self, post, action, redraw):
        ui, pid = self.ui, str(post["id"])
        key = "oxygen_likes" if action == "like" else "oxygen_favorites"
        token = pid, action
        if token in self.pending or not self.current(key):
            return
        self.pending.add(token)
        try:
            prop = "liked" if action == "like" else "favorited"
            data = await self.api(f"posts/{pid}/reaction", payload={"phone": ui.phone, "action": action, "enabled": not post.get(prop)})
            value = data["post"]
            for row in [post, *self.items]:
                if str(row["id"]) == pid:
                    row.update({field: value[field] for field in (prop, action+"_count")})
            redraw(post)
            if action == "favorite" and not post[prop] and self.remove_saved:
                self.remove_saved(pid)
            if self.items and not self.inline_id:
                self.paint()
            self.update()
        except (ValueError, OSError, RuntimeError, KeyError) as exc:
            self.failed(exc, lambda: self.react(post, action, redraw))
        finally:
            self.pending.discard(token)

    def can_share(self, post):
        if not self.current("oxygen_share"):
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
        if self.current("oxygen_ai_forward") and ui.feature_enabled("ai_search"):
            async def to_ai(_=None):
                if not self.can_share(post) or not self.current("oxygen_ai_forward"):
                    return
                if _ is not None:
                    ui.close_dialog()
                key = ("forward_ai", post["id"])
                if key in self.pending:
                    return
                self.pending.add(key)
                source = self.destination()
                try:
                    result = await self.api("posts/"+str(post["id"])+"/forward", query={"phone":ui.phone})
                    if source == self.destination() and self.current("oxygen_ai_forward") and self.can_share(result["post"]):
                        ui.oxygen_share_ai(result["post"])
                except (KeyError, ValueError, RuntimeError, OSError) as exc:
                    if source == self.destination():
                        self.failed(exc, to_ai)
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
        key = ("share", post["id"], target["type"], target["id"])
        if (not self.can_share(post) or not self.ui.feature_enabled("send_messages")
                or not self.ui.feature_enabled("groups" if target["type"] == "group" else "friends")
                or key in self.pending):
            return
        ui = self.ui
        self.pending.add(key)
        ui.close_dialog()
        payload = {"kind":"oxygen_post","post_id":str(post["id"]),"query":"Oxygen 首页","url":"",
                   "title": (post.get("title") or post.get("text") or "Oxygen 帖子")[:100], "content":"点击查看帖子"}
        try:
            if await ui._send_outgoing_share(ui._new_outgoing("", "share", share_data=payload), target, self.scope) and self.current():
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
            self.ui.show_secondary(ft.Column(expand=True, controls=[self.ui.page_header("帖子", back=self.ui.go_back),
                self.card(data["post"])]), kind="oxygen_feed")
        except (KeyError, ValueError, OSError, RuntimeError) as exc:
            if source == self.destination():
                self.failed(exc, lambda: self.shared(identifier))

    def compose(self):
        if not self.current("oxygen_publish"):
            return
        self.stop_inline()
        ui = self.ui
        field = ft.TextField(label="内容", multiline=True, min_lines=3, max_lines=7, max_length=2000)
        notice = ft.Text("")
        file = None
        kind = "text"
        request_id = uuid.uuid4().hex
        previous_body = None
        busy = False
        def video_allowed():
            return (self.current("oxygen_publish_video") and
                    getattr(getattr(ui, "_feature_flags", None), "flags", {}).get("chat_video", True))
        async def pick(k):
            nonlocal file,kind,request_id
            if busy or not self.current("oxygen_publish") or (k == "video" and not video_allowed()):
                return
            try:
                options = ["png","jpg","jpeg","webp"] if k=="image" else ["mp4","webm"]
                files = await ft.FilePicker().pick_files(file_type=ft.FilePickerFileType.CUSTOM,allowed_extensions=options)
                if files and self.current("oxygen_publish") and dialog.open:
                    if not files[0].path:
                        raise ValueError("无法读取所选文件")
                    file,kind = Path(files[0].path), k
                    request_id = uuid.uuid4().hex
                    notice.value = file.name
                    notice.update()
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
            try:
                data = await self.api("posts",payload={"sender":ui.phone,"text":body,"kind":kind,"request_id":request_id},file=file)
                incoming = data["post"]
                self.items[:] = [incoming, *(row for row in self.items if row["id"] != incoming["id"])]
                if len(self.items) > 60:
                    del self.items[60:]
                    self.cursor = self.items[-1]["id"]
                self.index = 0
                if dialog.open:
                    ui.close_dialog()
                self.select_video()
                self.paint()
                self.update()
            except (KeyError, OSError, RuntimeError, ValueError) as exc:
                self.failed(exc, submit)
            finally:
                busy = False
        dialog = ui.show_dialog("发布", ft.Column(tight=True, controls=[field,
            ft.Row(controls=[ft.TextButton("图片",on_click=lambda _: ui.page.run_task(pick,"image")),
                             ft.TextButton("视频",visible=video_allowed(),on_click=lambda _: ui.page.run_task(pick,"video"))]),notice]),
            [ft.TextButton("取消",on_click=lambda _:ui.close_dialog()),ft.TextButton("发布",on_click=submit)])

    def saved_view(self, prefix):
        listing = ft.ListView(expand=True, padding=16, controls=list(prefix))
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
                    rows.append(ft.ListTile(data=str(post["id"]), title=ft.Text(post.get("title") or post.get("text") or "帖子",max_lines=2),
                        on_click=lambda _, pid=str(post["id"]): self.ui.page.run_task(self.shared,pid)))
                cursor = result.get("next_cursor")
                render()
                self.update()
            except (ValueError, OSError, RuntimeError) as exc:
                self.failed(exc, more)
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
    return ft.ListView(expand=True, padding=16, controls=list(prefix) or [ft.Text("暂无收藏")])


def open_shared(ui, identifier):
    if not ui.oxygen_active:
        ui.show_snack("切换至 JIMI Oxygen 后即可查看帖子")
        return
    if not ui.feature_enabled("oxygen_feed"):
        ui.show_snack("首页功能已关闭")
        return
    return ui.page.run_task(_feed(ui).shared, str(identifier))


def verify_share(ui, retry):
    if ui.oxygen_active and ui.feature_enabled("oxygen_share"):
        _feed(ui).verify(retry)


def leave_home(ui):
    """Unmount media when the dock changes tabs; retain only this account's bounded feed window."""
    feed = getattr(ui, "_oxygen_feed", None)
    if feed is not None:
        feed.inline_id = None
        feed.panel = None
        if not feed.items and not feed.loading:
            feed.loaded = False


def dispose(ui):
    ui._oxygen_feed = None
