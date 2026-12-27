"""Oxygen 搜索页面。所有回调都归当前页面所有，退出后不再更新已卸载的 Flet 控件。"""
from __future__ import annotations

import asyncio
from collections import deque
import time
from typing import TYPE_CHECKING

import flet as ft

import jimi_animeko as catalog
from jimi_animeko import AnimeItem, CoverSource, favorite_payload
from jimi_feed_search import PostHit, SearchState, native_matches

if TYPE_CHECKING:
    from jimi_oxygen_feed import Feed


class _Thumbnails:
    """每页最多三个请求。滚动或重排时刷新窗口，完成一张只补一个空位。"""

    def __init__(self, view: FeedSearch) -> None:
        self.view = view
        page = view.ui.page
        self.width = max(96, min(154, round(((page.width or 390) - 32) * .36)))
        self.height = round(self.width * 9 / 16)
        self.visible_rows = max(4, int((page.height or 800) / (self.height + 8)) + 1)
        self.pending: set[int] = set()
        self.slots: dict[int, ft.Container] = {}
        self.displayed: set[int] = set()
        self.failed: set[int] = set()
        self.visible: set[int] = set()
        self.queue: deque[int] = deque()
        self.first_row = 0

    def reset(self) -> None:
        # 旧请求还可能占用网络槽，直到其 finally 归还占位。
        self.slots.clear()
        self.displayed.clear()
        self.failed.clear()
        self.visible.clear()
        self.queue.clear()
        self.first_row = 0

    def scrolled(self, event) -> None:
        rows = max(1, int(event.viewport_dimension / (self.height + 8)) + 1)
        fraction = max(0, min(1, event.pixels / event.max_scroll_extent)) if event.max_scroll_extent > 0 else 0
        first = round(max(0, len(self.view.listing.controls) - rows) * fraction)
        if (first, rows) != (self.first_row, self.visible_rows):
            self.first_row, self.visible_rows = first, rows
            self.refresh()

    def refresh(self) -> None:
        if not self.view.attached() or not self.view.feed.current("oxygen_anime"):
            return
        controls = self.view.listing.controls
        window = controls[max(0, self.first_row - 2):self.first_row + self.visible_rows + 4]
        subjects = [row.data["subject_id"] for row in window if isinstance(row, ft.Row)
                    and isinstance(row.data, dict) and "subject_id" in row.data]
        self.visible = set(subjects)
        self.queue.clear()
        for sid in self.displayed - self.visible:
            self.slots[sid].content = None
            self.displayed.remove(sid)
            self.view.ui._update_transition_layer(self.slots[sid])
        for sid in subjects:
            if sid in self.failed or sid in self.pending:
                continue
            slot = self.slots[sid]
            original = catalog.cached_cover(sid) or catalog.cached_cover(slot.data)
            if sid in self.displayed:
                if original is not None and slot.content.src != original:
                    self.show(sid, original)
                continue
            hit = original or catalog.cached_thumbnail(sid)
            if hit is not None:
                self.show(sid, hit)
            else:
                self.queue.append(sid)
        self.fill()

    def fill(self) -> None:
        while self.queue and len(self.pending) < 3:
            sid = self.queue.popleft()
            if sid in self.pending or sid in self.displayed or sid in self.failed:
                continue
            self.pending.add(sid)
            self.view.ui.page.run_task(self.load_image, sid, self.view.state.version)

    def active(self, sid: int, serial: int) -> bool:
        return (sid in self.visible and sid in self.slots and self.view.attached(serial)
                and self.view.feed.current("oxygen_anime"))

    async def load_image(self, sid: int, serial: int) -> None:
        src = None
        try:
            if not self.active(sid, serial):
                return
            src = self.slots[sid].data
            data = await self.view.feed._read_thumbnail(sid, src)
            if self.active(sid, serial) and src == self.slots[sid].data:
                self.show(sid, data)
        except (ValueError, OSError, RuntimeError):
            if self.active(sid, serial) and src == self.slots[sid].data:
                self.failed.add(sid)
                self.slots[sid].content = self.retry_button(sid, serial)
                self.view.ui._update_transition_layer(self.slots[sid])
        finally:
            self.pending.discard(sid)
            if self.view.attached() and self.view.feed.current("oxygen_anime"):
                # 新关键词也包含同一作品时，旧任务不能回填，也不能永久占住新作品的位置。
                if (sid in self.visible and sid not in self.displayed and sid not in self.failed
                        and (serial != self.view.state.version or src != self.slots[sid].data)):
                    self.queue.appendleft(sid)
                self.fill()

    def retry_button(self, sid: int, serial: int) -> ft.IconButton:
        def retry(_) -> None:
            if self.active(sid, serial):
                catalog.invalidate_cover(sid)
                catalog.invalidate_cover(self.slots[sid].data)
                catalog.invalidate_thumbnail(sid)
                self.failed.discard(sid)
                self.displayed.discard(sid)
                self.refresh()
        return ft.IconButton(icon=ft.Icons.REFRESH, tooltip="重新加载封面", on_click=retry)

    def show(self, sid: int, data: CoverSource) -> None:
        slot = self.slots[sid]
        slot.content = ft.Image(src=data, width=self.width, height=self.height, fit=ft.BoxFit.COVER,
            cache_width=480, filter_quality=ft.FilterQuality.MEDIUM,
            gapless_playback=True, error_content=self.retry_button(sid, self.view.state.version))
        self.displayed.add(sid)
        self.view.ui._update_transition_layer(slot)


class FeedSearch:
    def __init__(self, feed: Feed, *, anime_only: bool, view_flag: str, page_size: int) -> None:
        self.feed = feed
        self.ui = feed.ui
        self.anime_only = anime_only
        self.view_flag = view_flag
        self.page_size = page_size
        self.state = SearchState()
        self.origin = None
        self.needs_render = False
        self.cards: dict[int, ft.Row] = {}
        self.tiles: dict[str, ft.ListTile] = {}
        self.covers = _Thumbnails(self)
        self.listing = ft.ListView(expand=True, spacing=8, scroll_interval=100, on_scroll=self.covers.scrolled)
        self.field = self.ui.input_field("搜索番剧" if anime_only else "搜索帖子、番剧或作者", on_submit=self.submit)
        self.field.on_change = self.edited
        self.field.max_length = 100
        self.field.expand = True
        self.typing_revision = 0
        self.last_edit_at = 0.0
        self.auto_search_running = False

    def open(self, initial_query: str) -> None:
        ui = self.ui
        if self.anime_only and isinstance(initial_query, str):
            self.field.value = initial_query.strip()[:100]
        bar = ft.Row(controls=[self.field, ui.round_icon_button(ft.Icons.SEARCH, self.submit, tooltip="搜索")])
        ui.show_secondary(ft.Column(expand=True, controls=[
            ui.page_header("番剧" if self.anime_only else "搜索首页", back=ui.go_back),
            ft.Container(expand=True, padding=16, content=ft.Column(controls=[bar, self.listing])),
        ]), kind=self.view_flag)
        self.origin = self.feed.destination()
        if self.attached():
            ui._secondary_stack[-1]["resume_anime_covers"] = self.resume
            self.render()
            if self.field.value:
                ui.page.run_task(self.submit)

    def attached(self, serial: int | None = None) -> bool:
        entries = self.ui._secondary_stack
        return bool((serial is None or serial == self.state.version) and self.feed.current(self.view_flag)
                    and self.feed.destination() == self.origin and entries
                    and entries[-1].get("kind") == self.view_flag and not entries[-1].get("closing"))

    def alive(self, serial: int) -> bool:
        """打开详情后原搜索页仍在栈中，可收数据，但只能在回到前台时刷新控件。"""
        if serial != self.state.version or not self.feed.current(self.view_flag) or self.origin is None:
            return False
        tab, entry_id = self.origin
        return self.ui.active_tab == tab and any(
            id(entry) == entry_id and entry.get("resume_anime_covers") == self.resume and not entry.get("closing")
            for entry in self.ui._secondary_stack
        )

    def results_changed(self, serial: int) -> None:
        if self.alive(serial):
            self.needs_render = True
            if self.attached(serial):
                self.resume()

    def resume(self) -> None:
        if not self.attached():
            return
        if self.needs_render:
            self.needs_render = False
            self.render()
        else:
            self.covers.refresh()

    def library(self, _) -> None:
        if self.attached() and self.feed.current("oxygen_anime"):
            from jimi_oxygen_anime import show_library
            show_library(self.feed)

    def open_subject(self, item: AnimeItem, serial: int) -> None:
        if self.attached(serial) and self.feed.current("oxygen_anime"):
            self.feed.subject({**item, "kind": "anime"})

    def post_tile(self, post: PostHit) -> ft.ListTile:
        if post.id not in self.tiles:
            serial = self.state.version

            def launch(_) -> None:
                if self.attached(serial):
                    self.ui.page.run_task(self.feed.shared, post.id)

            self.tiles[post.id] = ft.ListTile(
                title=ft.Text(post.title, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                subtitle=ft.Text(post.author), on_click=launch)
        return self.tiles[post.id]

    def favorite(self, post: AnimeItem, *, refresh_saved: bool = False) -> ft.Control | None:
        ui = self.ui
        version = self.state.version
        payload = favorite_payload(post)
        if payload and ui.feature_enabled("oxygen_favorites") and ui.feature_enabled("favorites"):
            button = ui.favorite_button("anime", payload)
            if refresh_saved:
                toggle = button.on_click

                def changed(event) -> None:
                    if self.attached(version):
                        toggle(event)
                        self.render()

                button.on_click = changed
            return button
        return None

    def anime_row(self, item: AnimeItem, *, saved: bool = False) -> ft.Control:
        ui = self.ui
        version = self.state.version
        sid = item["subject_id"]
        if self.state.masked(item):
            def reveal(_, ticket=version) -> None:
                if self.attached(ticket) and self.feed.current("oxygen_anime"):
                    self.state.revealed.add(sid)
                    self.render()
            return ft.ListTile(leading=ft.Icon(ft.Icons.VISIBILITY_OFF_OUTLINED),
                title=ft.Text("此内容不适合展示"), subtitle=ft.Text("点击临时展示"), on_click=reveal)
        entry = self.cards.get(sid)
        if entry is not None and entry.data == item:
            return entry
        src = catalog.cover_url(item.get("cover_url"))
        if entry is None:
            slot = self.covers.slots[sid] = ft.Container(width=self.covers.width, height=self.covers.height, border_radius=10,
                bgcolor=ui.palette.card, alignment=ft.Alignment.CENTER, clip_behavior=ft.ClipBehavior.ANTI_ALIAS)
            detail = ft.ListTile(expand=True, content_padding=0, horizontal_spacing=4)
            entry = self.cards[sid] = ft.Row(controls=[slot, detail], spacing=10)
        else:
            slot, detail = entry.controls
            if src and src != slot.data:
                self.covers.failed.discard(sid)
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
        detail.trailing = self.favorite(item, refresh_saved=saved)
        detail.on_click = slot.on_click = lambda _, ticket=version: self.open_subject(item, ticket)
        return entry

    def post_controls(self, controls: list[ft.Control], anime_enabled: bool) -> bool:
        state = self.state
        has_anime = False
        for post in state.posts.values():
            if post.anime is None:
                controls.append(self.post_tile(post))
            elif anime_enabled and (item := state.merged_anime(post.anime)):
                controls.append(self.anime_row(item))
                has_anime = True
        if state.busy:
            controls.append(ft.ProgressRing(width=24, height=24))
        if state.post_error:
            controls.append(ft.Text(state.post_error))
        if state.post_error or (state.cursor and not state.busy):
            label = "重试搜索帖子" if state.post_error else "加载更多帖子"
            controls.append(ft.TextButton(label, on_click=lambda _, ticket=state.version:
                                          self.ui.page.run_task(self.fetch, ticket)))
        return has_anime

    def catalog_controls(self, controls: list[ft.Control], has_anime: bool) -> None:
        state, palette = self.state, self.ui.palette
        matches = [self.anime_row(item) for sid, item in state.catalog.items() if sid not in state.anime_posts]
        if matches:
            if not self.anime_only:
                controls.append(ft.Text("番剧", weight=ft.FontWeight.W_600, color=palette.text))
            controls.extend(matches)
        if state.catalog_running and state.query:
            controls.append(ft.Text("正在搜索番剧…", color=palette.subtext))
        if state.catalog_failed:
            controls.append(ft.Text("番剧搜索暂不可用，请稍后重试。", color=palette.subtext))
            controls.append(ft.TextButton("重试搜索番剧", on_click=self.retry_catalog))
        elif state.query and not state.catalog_running and not state.catalog and not has_anime:
            controls.append(ft.Text("没有找到匹配的番剧", color=palette.subtext))

    def saved_controls(self, controls: list[ft.Control]) -> None:
        ui = self.ui
        saved = []
        if ui.feature_enabled("oxygen_favorites") and ui.feature_enabled("favorites"):
            for record in ui.store.favorite_records(ui._cache_scope()):
                if record.get("kind") == "anime" and (item := favorite_payload(record.get("payload"))):
                    saved.append(item)
        if saved:
            controls.append(ft.Text("已收藏", weight=ft.FontWeight.W_600, color=ui.palette.text))
            controls.extend(self.anime_row(item, saved=True) for item in saved)
        else:
            controls.append(ft.Text("输入名称搜索番剧", color=ui.palette.subtext))
        kept = {row.data["subject_id"] for row in controls if isinstance(row, ft.Row)}
        for sid in self.cards.keys() - kept:
            self.cards.pop(sid)
            self.covers.slots.pop(sid)
            self.covers.displayed.discard(sid)
            self.covers.failed.discard(sid)

    def render(self) -> None:
        controls: list[ft.Control] = []
        enabled = self.feed.current("oxygen_anime")
        has_anime = self.post_controls(controls, enabled)
        if enabled:
            self.catalog_controls(controls, has_anime)
        if self.state.query and not controls:
            controls.append(ft.Text("没有找到相关帖子或番剧" if enabled else "没有找到相关帖子"))
        if enabled and not self.anime_only:
            controls.append(ft.TextButton("浏览番剧", icon=ft.Icons.MOVIE_OUTLINED, on_click=self.library))
        if self.anime_only and not self.state.query:
            self.saved_controls(controls)
        self.listing.controls = controls
        self.feed.update()
        self.covers.refresh()

    async def fetch(self, serial: int) -> None:
        state = self.state
        if not self.attached(serial) or not state.start_page(serial):
            return
        error = ""
        try:
            self.render()
            page = await self.feed.api("feed", query={
                "phone": self.ui.phone, "q": state.query, "cursor": state.cursor or "", "limit": self.page_size,
            })
            if self.alive(serial):
                state.accept_page(serial, page)
        except (KeyError, RuntimeError, ValueError, OSError) as exc:
            error = str(exc)
        finally:
            state.finish_page(serial, error)
            self.results_changed(serial)

    async def lookup(self, serial: int, keyword: str) -> list[AnimeItem] | None:
        if self.ui.page.platform == ft.PagePlatform.ANDROID:
            try:
                native = await self.ui._motion_service().search_full_animeko(keyword)
            except Exception:
                # 部分旧安装包没有桥接服务。仅在调用不可用时回退，空数组仍是有效结果。
                native = None
            if isinstance(native, list):
                return native_matches(native)
        if self.alive(serial) and self.feed.current("oxygen_anime"):
            return await asyncio.to_thread(catalog.search_subjects, keyword)
        return None

    async def fetch_catalog(self) -> None:
        # 只让一个目录任务运行。输入变更后丢弃旧结果，直接查询最新关键词。
        state = self.state
        try:
            while state.query and self.alive(state.version) and self.feed.current("oxygen_anime"):
                serial = state.version
                try:
                    matches = await self.lookup(serial, state.query)
                except (RuntimeError, ValueError, OSError):
                    if serial != state.version:
                        continue
                    state.catalog_failed = True
                    break
                if serial != state.version:
                    continue
                if matches is not None and self.alive(serial) and self.feed.current("oxygen_anime"):
                    state.accept_catalog(serial, matches)
                break
        finally:
            state.catalog_running = False
            self.results_changed(state.version)

    async def submit(self, _=None, *, automatic: bool = False) -> None:
        if not self.attached():
            return
        state = self.state
        serial = state.begin(self.field.value or "", automatic=automatic)
        if serial is None:
            return
        self.tiles.clear()
        self.cards.clear()
        self.covers.reset()
        if state.query and self.feed.current("oxygen_anime") and not state.catalog_running:
            state.catalog_running = True
            self.ui.page.run_task(self.fetch_catalog)
        if state.query and not self.anime_only:
            await self.fetch(serial)
        else:
            self.render()

    def retry_catalog(self, _) -> None:
        state = self.state
        if self.attached() and state.query and self.feed.current("oxygen_anime") and not state.catalog_running:
            state.catalog_running, state.catalog_failed = True, False
            self.render()
            self.ui.page.run_task(self.fetch_catalog)

    async def auto_search(self) -> None:
        try:
            while self.attached():
                serial = self.typing_revision
                await asyncio.sleep(max(0.0, self.last_edit_at + 0.45 - time.monotonic()))
                if not self.attached():
                    return
                if serial == self.typing_revision:
                    self.ui.page.run_task(self.submit, automatic=True)
                    return
        finally:
            self.auto_search_running = False

    def edited(self, _) -> None:
        self.typing_revision += 1
        self.last_edit_at = time.monotonic()
        if self.attached() and not self.auto_search_running:
            self.auto_search_running = True
            self.ui.page.run_task(self.auto_search)
