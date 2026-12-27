"""Oxygen 首页卡片。媒体槽和回调仍绑定原卡片对象，宿主负责卸载和请求。"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

import flet as ft

from jimi_feed_timeline import FeedPost, PublishDraft, UploadProgress, attachment_size, local_anime

if TYPE_CHECKING:
    from jimi_oxygen_feed import Feed


# 时间线先登记槽位，等滑到附近再取图。独立详情不参与滑动窗口，需要直接加载。
def _image(feed: Feed, post: FeedPost, media: str, inline: bool) -> ft.Container:
    surface = ft.Container(expand=True,
        content=feed._media_placeholder(ft.Icons.IMAGE_OUTLINED, "正在加载图片…"))
    if inline:
        feed.image_slots[post["id"]] = surface
    else:
        feed._show_photo(surface, media)
    return surface


def _video(feed: Feed, post: FeedPost, media: str, inline: bool) -> ft.Container:
    ui = feed.ui
    poster = feed.media_variant(post, "preview_url", "preview=1")
    playback = feed.media_variant(post, "playback_url", "stream=1") or media

    def play(_) -> None:
        if inline and feed._inline_video_supported():
            if feed._video_candidate() == post["id"] and not ui._navigation_transitioning:
                feed._play_inline(post["id"], user_initiated=True)
        else:
            feed.player("视频", playback, post_media=True, poster=poster, original=media, post=post)
    layers = [feed._media_placeholder(ft.Icons.MOVIE_OUTLINED)]
    if poster:
        layers.append(ft.Image(src=feed._cached_feed_picture(poster) or poster,
                               fit=ft.BoxFit.CONTAIN, expand=True, cache_width=720))
    layers.append(ft.Container(alignment=ft.Alignment.CENTER,
        content=ui.primary_button("播放视频", play, icon=ft.Icons.PLAY_ARROW)))
    standby = ft.Stack(fit=ft.StackFit.EXPAND, controls=layers)
    surface = ft.Container(expand=True, content=standby)
    if inline:
        feed.video_slots[post["id"]] = surface, playback, standby, poster, media
    return surface


# 槽位按帖子编号登记，缩略图按作品编号复用，避免同一作品的两张卡片共用控件。
def _anime(feed: Feed, post: FeedPost, inline: bool) -> ft.Container:
    from jimi_animeko import cached_cover, cached_thumbnail, cover_url
    art = cover_url(post.get("cover_url"))
    preview = cached_thumbnail(post.get("subject_id"))
    placeholder = feed._cover_preview(preview) if preview else ft.Container(alignment=ft.Alignment.CENTER,
        content=ft.Icon(ft.Icons.LIVE_TV_ROUNDED, color="#526079", size=64))
    data = cached_cover(post.get("subject_id")) or (cached_cover(art) if art else None)
    if post.get("subject_id") in feed.cover_errors:
        placeholder = feed._cover_error(post["subject_id"], art, keep_preview=True)
    surface = ft.Container(expand=True, bgcolor="#171C2B",
        content=feed._cover(data, post.get("subject_id"), art) if data else placeholder)
    if inline:
        feed.cover_slots[post["id"]] = surface
    return surface


# 本地补入的番剧没有服务端帖子编号，收藏走作品入口。
def _actions(feed: Feed, post: FeedPost, ink: str, inline: bool) -> ft.Column:
    ui = feed.ui
    actions = ft.Column(tight=True, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[])
    local = local_anime(post)
    if local and feed.current("oxygen_favorites") and ui.feature_enabled("favorites"):
        actions.controls.append(ui.favorite_button("anime", post))
    for op, key, prop, icon, selected in (
        ("like","oxygen_likes","liked",ft.Icons.FAVORITE_BORDER,ft.Icons.FAVORITE),
        ("favorite","oxygen_favorites","favorited",ft.Icons.STAR_BORDER,ft.Icons.STAR)):
        if not local and feed.current(key):
            count = ft.Text(str(post.get(op+"_count",0)), size=12, color=ink, text_align=ft.TextAlign.CENTER)
            toggle = ft.IconButton(icon=selected if post.get(prop) else icon,
                tooltip="点赞" if op == "like" else "收藏", icon_color=ui.palette.accent if post.get(prop) else ink,
            )
            # 默认参数绑定本轮按钮和计数，避免异步返回时点赞更新到收藏控件上。
            def paint_reaction(value: FeedPost, *, label: ft.Text = count, button: ft.IconButton = toggle,
                               lit: ft.IconData = selected, dim: ft.IconData = icon,
                               flag: str = prop, name: str = op) -> None:
                label.value = str(value[name+"_count"])
                button.icon = lit if value[flag] else dim
                button.icon_color = ui.palette.accent if value[flag] else ink
            toggle.on_click = lambda _, a=op, redraw=paint_reaction: ui.page.run_task(feed.react, post, a, redraw)
            if inline:
                feed.reaction_views.setdefault(post["id"], {})[op] = paint_reaction
            actions.controls.extend([toggle, count])
    if feed.current("oxygen_share"):
        actions.controls.append(ft.IconButton(icon=ft.Icons.REPLY, tooltip="转发", icon_color=ink, on_click=lambda _: feed.share(post)))
    return actions


def build_card(feed: Feed, post: FeedPost, *, inline: bool) -> ft.Container:
    ui, kind = feed.ui, post["kind"]
    media = feed.media(post)
    controls = []
    surface = None
    visual = bool(media or kind == "anime")
    ink = "#FFFFFF" if visual else ui.palette.text
    secondary_ink = "#C7D1D8" if visual else ui.palette.subtext
    if kind == "image" and media:
        surface = _image(feed, post, media, inline)
    elif kind == "video" and media:
        surface = _video(feed, post, media, inline)
    elif kind == "anime":
        surface = _anime(feed, post, inline)
        controls.extend([ft.Text(post.get("title") or "番剧", size=32, weight=ft.FontWeight.BOLD, color=ink),
                         ui.primary_button("观看", lambda _: feed.subject(post))])
    if post.get("text"):
        controls.append(ft.Text(post["text"], size=24 if kind == "text" else 16, color=ink,
                                max_lines=3 if visual else 10, overflow=ft.TextOverflow.ELLIPSIS,
                                on_tap=lambda _: feed.text_detail(post)))
    controls.append(ft.Text(post.get("author_name") or "", size=14, color=secondary_ink))
    actions = _actions(feed, post, ink, inline)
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
        feed._mount_detail_cover(post, surface, root)
    return root


class PublishDialog:
    """一次发布弹窗只拥有一份草稿。选取、重试、进度显示共用它的忙碌状态。"""

    def __init__(self, feed: Feed) -> None:
        self.feed = feed
        self.ui = feed.ui
        self.draft = PublishDraft()
        self.field = ft.TextField(label="内容", multiline=True, min_lines=3, max_lines=7, max_length=2000)
        self.notice = ft.Text("")
        self.status = ft.Text("", visible=False)
        self.upload_bar = ft.ProgressBar(value=0, visible=False)
        self.remove_file = ft.TextButton("移除附件", visible=False, on_click=self.remove)
        self.actions = ft.Row(wrap=True, controls=[
            ft.TextButton("图片", on_click=lambda _: self.ui.page.run_task(self.pick, "image")),
            ft.TextButton("视频", visible=self.video_allowed(), on_click=lambda _: self.ui.page.run_task(self.pick, "video")),
            self.remove_file])
        self.cancel = ft.TextButton("取消", on_click=lambda _: self.ui.close_dialog())
        self.publish = ft.TextButton("发布", on_click=self.submit)

    def open(self) -> None:
        self.dialog = self.ui.show_dialog("发布", ft.Column(tight=True,
            controls=[self.field, self.actions, self.notice, self.upload_bar, self.status]), [self.cancel, self.publish])

    # 选择文件和提交前都要检查，文件选择器打开期间功能开关可能改变。
    def video_allowed(self) -> bool:
        return (self.feed.current("oxygen_publish_video") and
                getattr(getattr(self.ui, "_feature_flags", None), "flags", {}).get("chat_video", True))

    def remove(self, _) -> None:
        if self.draft.busy:
            return
        self.draft.set_attachment(None, "text")
        self.notice.value = ""
        self.remove_file.visible = self.status.visible = self.upload_bar.visible = False
        self.ui.page.update()

    async def pick(self, kind: str) -> None:
        if self.draft.busy or not self.feed.current("oxygen_publish") or (kind == "video" and not self.video_allowed()):
            return
        try:
            options = ["png","jpg","jpeg","webp"] if kind == "image" else ["mp4","webm"]
            files = await ft.FilePicker().pick_files(file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=options)
            if files and not self.draft.busy and self.feed.current("oxygen_publish") and self.dialog.open:
                if not files[0].path:
                    raise ValueError("无法读取所选文件")
                selected = Path(files[0].path)
                size = attachment_size(selected, kind)
                self.draft.set_attachment(selected, kind)
                self.notice.value = f"{selected.name} · {size / (1 << 20):.1f} MB"
                self.remove_file.visible = True
                self.status.visible = self.upload_bar.visible = False
                self.ui.page.update()
        except (RuntimeError, OSError, ValueError) as exc:
            self.feed.failed(exc)

    def _set_busy(self, busy: bool) -> None:
        self.draft.busy = busy
        self.field.disabled = self.actions.disabled = self.cancel.disabled = self.publish.disabled = busy

    # 只在进度快照变化时更新两个控件。字节全部送出后还要等待服务端确认发布。
    async def display_progress(self, progress: UploadProgress) -> None:
        last = None
        while self.dialog.open and self.feed.current("oxygen_publish"):
            if progress.latest is not None and progress.latest != last:
                last = progress.latest
                sent, total = last
                self.upload_bar.value = sent / total
                count = f"{sent / (1 << 20):.1f} / {total / (1 << 20):.1f} MB"
                self.status.value = f"{count} · 已上传，正在发布…" if sent >= total else f"{count} · {sent * 100 // total}%"
                self.ui.page.update(self.upload_bar, self.status)
            await asyncio.sleep(.10)

    async def submit(self, _=None) -> None:
        draft = self.draft
        if draft.busy or not self.feed.current("oxygen_publish") or not self.dialog.open:
            return
        if draft.kind == "video" and not self.video_allowed():
            self.ui.show_snack("视频上传已关闭", True)
            return
        body = (self.field.value or "").strip()
        if not body and not draft.file:
            self.ui.show_snack("请填写文字或选择附件", True)
            return
        draft.begin(body)
        self._set_busy(True)
        self.status.value, self.status.visible = ("正在准备上传…" if draft.file else "正在发布…"), True
        self.upload_bar.value, self.upload_bar.visible = 0, bool(draft.file)
        self.ui.page.update()
        progress = UploadProgress()
        clock = asyncio.create_task(self.display_progress(progress)) if draft.file else None
        try:
            await self.feed._publish_post(draft, body, progress)
            if self.dialog.open:
                self.ui.close_dialog()
            self.feed.select_video()
            self.feed.paint()
            self.feed.update()
        except (KeyError, OSError, RuntimeError, ValueError) as exc:
            self.status.value = "发布失败，可以重试。"
            self.feed.failed(exc)
        finally:
            if clock is not None:
                clock.cancel()
            self._set_busy(False)
            if self.dialog.open and self.feed.current("oxygen_publish"):
                self.ui.page.update()
