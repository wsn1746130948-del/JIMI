"""Oxygen episode and source picker. Only the JIMI catalogue request carries account credentials."""
import asyncio
from functools import partial
from urllib.parse import urlsplit

import flet as ft

import jimi_animeko as animeko
from jimi_browser import safe_web_url


# 收藏的是作品入口，跨页面依靠 subject_id 定位。分享、搜索和推荐流可能给同一作品
# 不同的标题或帖子编号，不能拿这些可变字段做收藏去重键。
def favorite_payload(post):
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
        "cover_url": animeko.cover_url(post.get("cover_url")),
        **animeko.catalog_stats(post.get("air_date"), post.get("score"), post.get("collection_count")),
        **({"recommendation_source": "shared_card"} if post.get("recommendation_source") == "shared_card" else {}),
    }


def _episode_label(episode):
    number, name = episode.get("sort"), episode.get("name")
    if number is None:
        return name or f"剧集 #{episode['id']}"
    number = f"{number:g}" if isinstance(number, float) else str(number)
    return f"第 {number} 集" + (f" · {name}" if name else "")


def _loading(text):
    return ft.Row(controls=[ft.ProgressRing(width=20, height=20), ft.Text(text)])


async def _full_available(feed):
    # The independent app can be installed or removed while JIMI is in the background.
    try:
        feed.full_animeko_available = await feed.ui._motion_service().full_animeko_supported()
    except Exception:
        feed.full_animeko_available = False
    return feed.full_animeko_available is True


async def _launch(feed, subject=None, episode=None):
    service = feed.ui._motion_service()
    # A Python-only update may run on an older, subject-only Android bridge.
    if hasattr(service, "take_anime_share"):
        scope = feed.scope if feed.current("oxygen_share") else ""
        return await service.open_full_animeko(subject, episode_id=episode, share_scope=scope)
    return await (service.open_full_animeko(subject) if subject else service.open_full_animeko())


# 从首页进入播放时先尝试宿主能力；只有当前页面仍有效才继续处理回退。
# 原生打开的结果与具体剧集能否播放是两件事，代码中另有 open_full 供详情页重试。
async def watch(feed, post, origin):
    """Use the card's public ID immediately, keeping the originating JIMI screen underneath."""
    def attached():
        stack = feed.ui._secondary_stack
        return (feed.current("oxygen_anime") and feed.destination() == origin
                and not (stack and stack[-1].get("closing")))

    if not attached() or getattr(feed, "_opening_anime", False):
        return
    feed._opening_anime = True
    try:
        subject = favorite_payload(post).get("subject_id")
        if subject:
            try:
                if await _launch(feed, subject, post.get("episode_id")):
                    return
            except Exception:
                pass  # The local picker also works with older Android shells.
        if attached():
            if post.get("nsfw") is True:
                feed.ui.show_snack("番剧库暂时无法打开此条目", True)
                return
            page = AnimePage(feed, post, catalog=not post.get("id"))
            if page.open(schedule_load=False):
                await page.load()
    finally:
        feed._opening_anime = False


async def open_library(feed):
    """Start the on-device library even when there are no feed cards."""
    if not feed.current("oxygen_anime") or getattr(feed, "_opening_animeko_library", False):
        return
    ui, origin = feed.ui, feed.destination()
    feed._opening_animeko_library = True

    def attached():
        return (feed.current("oxygen_anime") and feed.destination() == origin
                and not (ui._secondary_stack and ui._secondary_stack[-1].get("closing")))

    try:
        supported = await _full_available(feed)
        if not attached():
            return
        if (not supported or not await _launch(feed)) and attached():
            ui.show_snack("番剧库暂时无法打开，请稍后重试", True)
    except Exception:
        if attached():
            ui.show_snack("番剧库暂时无法打开，请稍后重试", True)
    finally:
        feed._opening_animeko_library = False


async def play_direct(feed, title, address, referer=""):
    if not feed.current("oxygen_anime") or feed.opening_direct_video:
        return
    ui, origin = feed.ui, feed.destination()
    feed.opening_direct_video = True

    def attached():
        return (feed.current("oxygen_anime") and feed.destination() == origin
                and not (ui._secondary_stack and ui._secondary_stack[-1].get("closing")))

    try:
        address = animeko._https(address)
        service = ui._motion_service()
        capabilities = await service.motion_capabilities(timeout=2)
        if not attached():
            return
        if not capabilities.get("anime_player"):
            ui.show_snack("请安装支持番剧直连播放的新版 JIMI 安卓客户端", True)
            return
        if not await service.open_anime_player(address, title, referer) and attached():
            ui.show_snack("无法打开这条线路，请重试或换源", True)
    except animeko.SourceError as exc:
        if attached():
            ui.show_snack(str(exc), True)
    except Exception:
        if attached():
            ui.show_snack("番剧直连播放器暂时无法启动，请重试", True)
    finally:
        feed.opening_direct_video = False


def show_library(feed):
    if feed.current("oxygen_anime"):
        feed.search(anime_only=True)


class AnimePage:
    def __init__(self, feed, post, *, catalog=False):
        self.feed, self.ui = feed, feed.ui
        self.tab = self.ui.active_tab
        self.post = post
        # A public catalogue hit has a Bangumi subject ID, no JIMI post ID.
        self.detail = dict(post) if catalog else None
        self.title = post.get("title") or "番剧"
        self.episodes = {}
        self.provided = {}
        self.aliases = None
        self.offset = 0
        self.busy = False
        self.opening_full = False
        self.listing = ft.ListView(expand=True, padding=16, spacing=5)

    @property
    def subject_id(self):
        value = (self.detail or {}).get("subject_id") or self.post.get("subject_id")
        return value if type(value) is int and 0 < value <= 2147483647 else None

    def active(self, origin):
        return (self.feed.current("oxygen_anime") and self.ui.active_tab == self.tab
                and bool(self.ui._secondary_stack) and self.ui._secondary_stack[-1] is origin
                and not origin.get("closing"))

    def catalog_attached(self):
        return (self.feed.current("oxygen_anime") and self.ui.active_tab == self.tab
                and not self.origin.get("closing") and any(entry is self.origin for entry in self.ui._secondary_stack))

    def open(self, *, schedule_load=True):
        previous = self.ui._secondary_stack[-1] if self.ui._secondary_stack else None
        actions = []
        payload = favorite_payload(self.detail or self.post)
        if (payload and self.ui.feature_enabled("oxygen_favorites")
                and self.ui.feature_enabled("favorites")):
            actions.append(self.ui.favorite_button("anime", payload))
        if payload and self.feed.current("oxygen_share"):
            actions.append(ft.IconButton(icon=ft.Icons.SHARE_OUTLINED, tooltip="转发番剧",
                on_click=lambda _: self.feed.share({**payload, "kind": "anime"})))
        self.listing.controls = [_loading("正在读取剧集")]
        self.ui.show_secondary(ft.Column(expand=True, controls=[
            self.ui.page_header(self.title, back=self.ui.go_back, actions=actions), self.listing]),
            kind="oxygen_anime")
        if not self.ui._secondary_stack or self.ui._secondary_stack[-1] is previous:
            return
        self.origin = self.ui._secondary_stack[-1]
        if schedule_load:
            self.ui.page.run_task(self.load)
        return True

    async def open_full(self, _=None, *, report_failure=True):
        """Send the public catalogue ID already present on a visible card."""
        subject = self.subject_id
        if not subject or self.opening_full or not self.active(self.origin):
            return False
        self.opening_full = True
        try:
            opened = await _launch(self.feed, subject, self.post.get("episode_id"))
            if not opened and report_failure and self.active(self.origin):
                self.ui.show_snack("播放器暂时无法打开，请重试", True)
            # Android accepting the Intent does not prove the player drew a frame.
            # Retain the title and recovery actions when switching back to JIMI.
            return opened
        except Exception:
            if report_failure and self.active(self.origin):
                self.ui.show_snack("播放器暂时无法打开，请重试", True)
            return False
        finally:
            self.opening_full = False

    # 服务端发布的帖子可以按帖子 ID 补全资料，手机本地目录命中只有作品 ID。
    # 二者都能走剧集查询，不能因为本地目录没有帖子 ID 就请求一个空的 posts 路由。
    async def load(self, _=None, *, supplemental=False):
        if self.busy or not self.active(self.origin):
            return
        self.busy = True
        tail = []
        try:
            full_host = await _full_available(self.feed)
            if not self.active(self.origin):
                return
            if full_host and self.subject_id and not supplemental:
                return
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
            subject = self.subject_id
            if not subject:
                tail = [ft.Text("这张推荐暂缺番剧信息，请稍后重试。")]
            elif full_host:
                if not any(self._configured_web_links()):
                    if supplemental:
                        tail = [ft.Text("这条推荐暂未附带补充线路")]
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
            if supplemental:
                tail = [ft.Text("暂时无法读取补充线路，仍可选择其他播放线路")]
            else:
                tail = [ft.Text("暂时无法读取剧集"), ft.TextButton("重新加载", on_click=self.load)]
            if self.detail is None and not supplemental:
                self.feed.failed(exc)
        finally:
            self.busy = False
            if self.catalog_attached():
                self.render_episodes(tail)

    def _configured_web_links(self):
        """Public HTTPS links supplied in the verified JIMI post detail."""
        seen = set()
        for episode_id, sources in self.provided.items():
            for source in sources:
                try:
                    url = animeko._https(source.get("url"))
                except animeko.SourceError:
                    continue
                identity = episode_id, url
                if identity in seen:
                    continue
                seen.add(identity)
                label = source.get("name") or "播放"
                if len(self.provided) > 1:
                    episode = self.episodes.get(episode_id, {"id": episode_id})
                    label = f"{_episode_label(episode)} · {label}"
                yield label, url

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
            async def direct(_, *, name, url):
                if self.active(self.origin):
                    await play_direct(self.feed, f"{self.title} · {name}", url)

            async def extra(_):
                await self.load(supplemental=True)

            if self.subject_id:
                controls.append(self.ui.primary_button("开始观看", self.open_full,
                    icon=ft.Icons.PLAY_ARROW_ROUNDED))
            if self.detail is None and self.post.get("id"):
                controls.append(ft.TextButton("查看补充线路", on_click=extra))
            links = list(self._configured_web_links())
            if links:
                controls.append(ft.Text("已配置的播放线路", weight=ft.FontWeight.BOLD))
                controls.extend(ft.TextButton(name, icon=ft.Icons.PLAY_ARROW_ROUNDED,
                    on_click=partial(direct, name=name, url=url)) for name, url in links)
            self.listing.controls = controls + tail
            self.feed.update()
            return
        controls.append(ft.Text("选集", weight=ft.FontWeight.BOLD))
        controls.extend(ft.ListTile(title=ft.Text(_episode_label(ep)),
            trailing=ft.Icon(ft.Icons.PLAY_ARROW_ROUNDED),
            on_click=lambda _, row=ep: self.sources(row)) for ep in rows)
        self.listing.controls = controls + (tail or ([] if rows else [ft.Text("暂时没有已公布的剧集")]))
        self.feed.update()

    # 选集后进入来源查询。分集对象要沿用本次点击选择的那一集，切换检索方式时
    # 也应检查异步任务归属，避免上次检索的播放入口落在后来打开的页面。
    def sources(self, episode):
        if not self.active(self.origin):
            return
        ui = self.ui
        supplied = self.provided.get(episode["id"], [])
        listing = ft.ListView(expand=True, padding=16, spacing=5)
        loading = False
        revision = 0
        results = {}

        async def play(source):
            if not self.active(origin):
                return
            if source.get("web"):
                self.feed.player(source["name"], source["url"], feature="oxygen_anime")
                return
            await play_direct(self.feed, f"{self.title} · {_episode_label(episode)}",
                              source["url"], source.get("referer") or "")

        def render(note=None, *, searching=""):
            by_url = {}
            for source in (*supplied, *results.values()):
                url = safe_web_url(source.get("url"))
                if url.startswith("https://"):
                    by_url.setdefault(url, source)
            tiles = [ft.ListTile(title=ft.Text(s.get("name") or "播放"), leading=ft.Icon(ft.Icons.PLAY_ARROW),
                subtitle=ft.Text("片源网页播放器" if s.get("web") else "内置播放器"),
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
                        self.aliases = await asyncio.to_thread(animeko.subject_names, self.subject_id)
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
            field.helper = "留空使用默认订阅"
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
