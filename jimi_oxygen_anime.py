"""Oxygen episode and source picker. Only the JIMI catalogue request carries account credentials."""
import asyncio
from urllib.parse import urlsplit

import flet as ft

import jimi_animeko as animeko
from jimi_browser import safe_web_url


def _episode_label(episode):
    number, name = episode.get("sort"), episode.get("name")
    if number is None:
        return name or f"剧集 #{episode['id']}"
    number = f"{number:g}" if isinstance(number, float) else str(number)
    return f"第 {number} 集" + (f" · {name}" if name else "")


def _loading(text):
    return ft.Row(controls=[ft.ProgressRing(width=20, height=20), ft.Text(text)])


class AnimePage:
    def __init__(self, feed, post):
        self.feed, self.ui = feed, feed.ui
        self.tab = self.ui.active_tab
        self.post = post
        self.detail = None
        self.title = post.get("title") or "番剧"
        self.episodes = {}
        self.provided = {}
        self.aliases = None
        self.offset = 0
        self.busy = False
        self.opening_full = False
        self.listing = ft.ListView(expand=True, padding=16, spacing=5)

    def active(self, origin):
        return (self.feed.current("oxygen_anime") and self.ui.active_tab == self.tab
                and bool(self.ui._secondary_stack) and self.ui._secondary_stack[-1] is origin
                and not origin.get("closing"))

    def catalog_attached(self):
        return (self.feed.current("oxygen_anime") and self.ui.active_tab == self.tab
                and not self.origin.get("closing") and any(entry is self.origin for entry in self.ui._secondary_stack))

    def open(self):
        self.listing.controls = [_loading("正在读取剧集")]
        self.ui.show_secondary(ft.Column(expand=True, controls=[
            self.ui.page_header(self.title, back=self.ui.go_back), self.listing]), kind="oxygen_anime")
        self.origin = self.ui._secondary_stack[-1]
        self.ui.page.run_task(self.load)

    async def open_full(self, _=None):
        """Only send a public Bangumi ID after the recommendation and its caller are validated."""
        if self.opening_full or not self.active(self.origin):
            return
        self.opening_full = True
        try:
            opened = await self.ui._motion_service().open_full_animeko(self.detail["subject_id"])
            if self.active(self.origin):
                if opened:
                    # The native activity now covers JIMI. Its Back key should return to the card.
                    self.ui.go_back()
                else:
                    self.ui.show_snack("内置 Animeko 未能打开，请重试", True)
        except Exception:
            if self.active(self.origin):
                self.ui.show_snack("内置 Animeko 未能打开，请重试", True)
        finally:
            self.opening_full = False

    async def use_full_host(self):
        if self.feed.full_animeko_available is None:
            try:
                self.feed.full_animeko_available = await self.ui._motion_service().full_animeko_supported()
            except Exception:
                # Older shells do not expose the optional same-package host bridge.
                return False
        return self.feed.full_animeko_available is True

    async def load(self, _=None):
        if self.busy or not self.active(self.origin):
            return
        self.busy = True
        tail = []
        try:
            if self.detail is None:
                result = await self.feed.api(f"posts/{self.post['id']}", query={"phone": self.ui.phone})
                if not self.active(self.origin):
                    return
                detail = result["post"]
                if detail.get("kind") != "anime":
                    raise ValueError("这张番剧卡已不可用")
                self.detail = detail
                for source in detail.get("anime_sources", []):
                    self.provided.setdefault(source["episode_id"], []).append(source)
            subject = self.detail.get("subject_id")
            full_host = await self.use_full_host()
            if not self.active(self.origin):
                return
            if not subject:
                tail = [ft.Text("这张旧推荐卡还没有关联 Bangumi 条目，请管理员补充条目编号。")]
            elif full_host:
                await self.open_full()
                return
            elif self.offset is not None:
                if self.provided:
                    self.render_episodes([_loading("正在读取完整剧集目录")])
                rows, cursor = await asyncio.to_thread(animeko.episodes, subject, self.offset)
                if not self.catalog_attached():
                    return
                self.episodes.update((ep["id"], ep) for ep in rows)
                self.offset = cursor
                if cursor is not None:
                    tail = [ft.TextButton("加载更多剧集", on_click=self.load)]
        except (OSError, KeyError, ValueError, RuntimeError) as exc:
            if not self.catalog_attached():
                return
            tail = [ft.Text("暂时无法读取剧集"), ft.TextButton("重新加载", on_click=self.load)]
            if self.detail is None:
                self.feed.failed(exc, self.load)
        finally:
            self.busy = False
            if self.catalog_attached():
                self.render_episodes(tail)

    def render_episodes(self, tail):
        rows = list(self.episodes.values())
        # A direct source remains available while its catalogue page is pending or offline.
        rows.extend(dict(id=key, sort=None, name="正片" if not self.episodes and len(self.provided) == 1 else "")
                    for key in self.provided if key not in self.episodes)
        controls = []
        description = (self.detail or self.post).get("text")
        if description:
            controls.append(ft.Text(description, color=self.ui.palette.subtext))
        if self.feed.full_animeko_available:
            if self.detail and self.detail.get("subject_id"):
                controls.append(self.ui.primary_button("进入 Animeko 选集和选源", self.open_full))
            self.listing.controls = controls + tail
            self.feed.update()
            return
        controls.append(ft.Text("选集", weight=ft.FontWeight.BOLD))
        controls.extend(ft.ListTile(title=ft.Text(_episode_label(ep)),
            trailing=ft.Icon(ft.Icons.PLAY_ARROW_ROUNDED),
            on_click=lambda _, row=ep: self.sources(row)) for ep in rows)
        self.listing.controls = controls + (tail or ([] if rows else [ft.Text("暂时没有已公布的剧集")]))
        self.feed.update()

    def sources(self, episode):
        if not self.active(self.origin):
            return
        ui = self.ui
        supplied = self.provided.get(episode["id"], [])
        listing = ft.ListView(expand=True, padding=16, spacing=5)
        loading = launching = False
        revision = 0
        results = {}

        async def play(source):
            nonlocal launching
            if launching or not self.active(origin):
                return
            launching = True
            try:
                if source.get("web"):
                    self.feed.player(source["name"], source["url"], feature="oxygen_anime")
                    return
                service = ui._motion_service()
                capabilities = await service.motion_capabilities(timeout=2)
                if not self.active(origin):
                    return
                if not capabilities.get("anime_player"):
                    ui.show_snack("请安装含 Animeko 播放器的新版 JIMI 安卓客户端", True)
                    return
                opened = await service.open_anime_player(source["url"], f"{self.title} · {_episode_label(episode)}",
                                                         source.get("referer") or "")
                if not opened and self.active(origin):
                    ui.show_snack("这条线路暂时无法打开，请选择其他片源", True)
            except Exception:
                if self.active(origin):
                    ui.show_snack("播放器打开失败，请重试或选择其他片源", True)
            finally:
                launching = False

        def render(note=None, *, searching=""):
            by_url = {}
            for source in (*supplied, *results.values()):
                url = safe_web_url(source.get("url"))
                if url.startswith("https://"):
                    by_url.setdefault(url, source)
            tiles = [ft.ListTile(title=ft.Text(s.get("name") or "播放"), leading=ft.Icon(ft.Icons.PLAY_ARROW),
                subtitle=ft.Text("片源网页播放器" if s.get("web") else "Animeko · 内置播放器"),
                on_click=lambda _, item=s: ui.page.run_task(play, item)) for s in by_url.values()]
            if note:
                tiles.append(ft.Text(note, color=ui.palette.subtext))
            if searching:
                tiles.append(_loading(searching))
            elif episode["id"] in self.episodes:
                tiles.append(ft.TextButton("查找其他片源" if by_url else "重新查找片源", on_click=find))
                tiles.append(ft.TextButton("查找网页线路", on_click=lambda _: ui.page.run_task(find, None, True)))
            listing.controls = tiles

        async def find(_=None, web=False):
            nonlocal loading
            if loading or not self.active(origin):
                return
            loading = True
            version = revision
            render(searching="正在查找网页线路" if web else "正在查找可播放的片源")
            self.feed.update()
            try:
                if self.aliases is None:
                    try:
                        self.aliases = await asyncio.to_thread(animeko.subject_names, self.detail["subject_id"])
                    except (ValueError, OSError, RuntimeError):
                        self.aliases = ()
                if not self.active(origin) or revision != version:
                    return
                address = ui.store.settings.get("animeko_subscription") or animeko.DEFAULT_SUBSCRIPTION
                found = []
                direct_error = None
                if not web:
                    try:
                        found = await asyncio.to_thread(animeko.discover, self.title, episode, address, aliases=self.aliases)
                    except animeko.SourceError as exc:
                        direct_error = str(exc)
                if not found and self.active(origin) and revision == version:
                    render(searching="正在查找网页线路")
                    self.feed.update()
                    from jimi_animeko_web import discover_pages
                    found = await asyncio.to_thread(discover_pages, self.title, episode, address, aliases=self.aliases)
                if self.active(origin) and revision == version:
                    results.update((item["url"], item) for item in found)
                    render(None if found else direct_error or "这次查找没有找到匹配这一集的线路")
            except animeko.SourceError as exc:
                if self.active(origin) and revision == version:
                    render(note=str(exc))
            except (ValueError, OSError, RuntimeError):
                if self.active(origin) and revision == version:
                    render(note="暂时无法连接片源订阅，稍后可以重新查找")
            finally:
                if revision == version:
                    loading = False
                    if self.active(origin):
                        self.feed.update()

        def subscription(_):
            if not self.active(origin):
                return
            field = ui.input_field("公开 HTTPS 订阅地址", value=ui.store.settings.get("animeko_subscription") or "")
            field.helper = "留空使用 Animeko 默认订阅"
            def save(_):
                nonlocal revision, loading
                if not self.active(origin):
                    return
                address = (field.value or "").strip()
                try:
                    if address:
                        parts = urlsplit(animeko._https(address))
                        if len(address) > 2048 or parts.query or parts.fragment:
                            raise ValueError
                except ValueError:
                    ui.show_snack("请输入不含账号、查询参数或片段的公开 HTTPS 地址", True)
                    return
                previous = ui.store.settings.pop("animeko_subscription", None)
                if address:
                    ui.store.settings["animeko_subscription"] = address
                try:
                    ui.store.save_settings()
                except OSError:
                    ui.store.settings.pop("animeko_subscription", None)
                    if previous:
                        ui.store.settings["animeko_subscription"] = previous
                    ui.show_snack("订阅未能保存，请重试", True)
                    return
                ui.close_dialog()
                revision += 1
                loading = False
                results.clear()
                ui.page.run_task(find)
            ui.show_dialog("片源订阅", field, [ft.TextButton("取消", on_click=lambda _: ui.close_dialog()),
                                            ft.TextButton("保存", on_click=save)])

        render(searching="" if supplied else "正在查找可播放的片源")
        ui.show_secondary(ft.Column(expand=True, controls=[
            ui.page_header(_episode_label(episode), back=ui.go_back, subtitle=self.title, actions=[
                ft.IconButton(icon=ft.Icons.TUNE, tooltip="片源订阅", on_click=subscription)]), listing]),
            kind="oxygen_anime")
        origin = ui._secondary_stack[-1]
        if not supplied:
            ui.page.run_task(find)
