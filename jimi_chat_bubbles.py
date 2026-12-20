"""普通私聊和群聊的气泡工厂。消息归属和事件校验仍由当前 MobileUI 会话决定。

这里不持有控件缓存、不创建新会话。每个回调仅捕获相应操作需要的快照，
避免一个重试按钮或头像把整批消息留在内存里。
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

import flet as ft

from jimi_ui_tokens import _with_opacity

if TYPE_CHECKING:
    from jimitalk_phone import MobileUI


AI_THINKING_TEXT = "正在哈气中…"


class ChatSender(NamedTuple):
    profile: dict[str, Any]
    name: str
    own: bool
    ai: bool


class _Body(NamedTuple):
    content: ft.Control
    width: int | None
    voice: bool = False


class SharePreview(NamedTuple):
    kind: Literal["function", "oxygen_post", "anime_subject", "url"]
    label: str
    hint: str
    identifier: str = ""


def share_preview(shared: dict[str, Any]) -> SharePreview:
    """只对格式正确的内部标识生成应用内操作，普通链接保留原先的跳转路径。"""
    kind = shared.get("kind")
    if kind == "function":
        identifier = str(shared.get("function_id") or "")
        if re.fullmatch(r"[a-z][a-z0-9-]{0,47}", identifier):
            return SharePreview("function", "JIMI 小功能", "点击打开或下载", identifier)
    elif kind == "oxygen_post":
        identifier = str(shared.get("post_id") or "")
        if re.fullmatch(r"[1-9][0-9]{0,18}", identifier):
            return SharePreview("oxygen_post", "Oxygen 帖子", "点击查看帖子", identifier)
    elif kind == "anime_subject":
        return SharePreview("anime_subject", "番剧", "点击观看")
    return SharePreview("url", "分享记录", str(shared.get("url") or ""))


def message_snapshot(message: dict[str, Any]) -> dict[str, Any] | str:
    """用内容而非消息对象身份判断是否可以复用原控件。

    普通文本只需复制一层字典，字符串和整型时间戳均不可变，不必反复编码整段正文。
    附件、分享等有嵌套字段，仍需独立快照，才能检测原地编辑。限定精确类型也能
    避免字典比较把 True、1 和 1.0 视为相同的值。
    """
    for value in message.values():
        if type(value) is not str and type(value) is not int and value is not None:
            return json.dumps(message, ensure_ascii=False, sort_keys=True)
    return message.copy()


def _share_card(ui: MobileUI, shared: dict[str, Any], own: bool, text_color: str) -> ft.Container:
    preview = share_preview(shared)
    icon = ft.Icons.LINK_ROUNDED
    handler = None
    if preview.kind == "function":
        icon = ft.Icons.EXTENSION_ROUNDED
        handler = lambda _, identifier=preview.identifier: ui._functions.open_shared(identifier)
    elif preview.kind == "oxygen_post":
        from jimi_oxygen_feed import open_shared
        handler = lambda _, identifier=preview.identifier: open_shared(ui, identifier)
    elif preview.kind == "anime_subject":
        from jimi_oxygen_feed import open_shared_anime
        icon = ft.Icons.LIVE_TV_ROUNDED
        handler = lambda _, card=shared: open_shared_anime(ui, card)

    return ft.Container(
        url=None if handler else str(shared.get("url") or ""),
        on_click=handler,
        padding=10,
        border_radius=12,
        bgcolor=_with_opacity(0.10, "#FFFFFF") if own else ui.palette.input,
        content=ft.Column(
            tight=True,
            spacing=5,
            controls=[
                ft.Row(
                    controls=[
                        ft.Icon(icon, size=18, color=text_color),
                        ft.Text(preview.label, size=11, weight=ft.FontWeight.W_700, color=text_color),
                    ],
                    spacing=6,
                ),
                ft.Text(
                    str(shared.get("title") or shared.get("query") or "搜索结果"),
                    size=14, weight=ft.FontWeight.W_600, color=text_color,
                    max_lines=2, overflow=ft.TextOverflow.ELLIPSIS,
                ),
                ft.Text(
                    preview.hint, size=10.5, color=_with_opacity(0.78, text_color),
                    max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                ),
            ],
        ),
    )


def _photo_preview(ui: MobileUI, message: dict[str, Any], bubble_width: int) -> ft.Control:
    image_url = str(message.get("_local_image") or "") or ui.api.absolute_media_url(str(message.get("media_url")))
    body = ft.Container(
        width=bubble_width - 18,
        height=180,
        border_radius=13,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        on_click=lambda _, item=dict(message): ui.open_chat_image_viewer(item),
        content=ft.Image(
            src=ui._media_source(image_url),
            width=bubble_width - 18,
            height=180,
            fit=ft.BoxFit.COVER,
            # Decode this small scrolling preview below the original
            # photo size. Flet's two-axis resize forces an exact ratio;
            # leave height unset so portraits keep their proportions.
            # The fullscreen viewer still uses the unchanged source.
            cache_width=768,
            gapless_playback=True,
        ),
    )
    return ui._photo_thumbnail_source(body)


def _message_body(
    ui: MobileUI, message: dict[str, Any], message_type: str, own: bool, text_color: str, max_width: int,
) -> _Body:
    if message_type == "ai_typing":
        body = ft.Row(
            tight=True, spacing=8,
            controls=[
                ft.ProgressRing(width=18, height=18, stroke_width=2.2, color=ui.palette.accent),
                ft.Text(AI_THINKING_TEXT, size=13, italic=True, color=ui.palette.accent),
            ],
        )
        return _Body(body, min(max_width, 152))
    if message_type == "image" and (message.get("media_url") or message.get("_local_image")):
        return _Body(_photo_preview(ui, message, max_width), max_width)
    if message_type in {"file", "audio", "video"}:
        media = ui._chat_media.render(message, own)
        attachment = message.get("attachment")
        voice = message_type == "audio" and isinstance(attachment, dict) and bool(attachment.get("voice"))
        return _Body(media, min(max_width, int(media.width) + 14) if voice else max_width, voice)
    if message_type == "share" and isinstance(message.get("share_data"), dict):
        return _Body(_share_card(ui, message["share_data"], own, text_color), max_width)

    raw_text = str(message.get("msg") or "")
    # Let Flutter measure the actual font (including system text scaling).
    # The bounded side column still makes long messages wrap; guessing
    # character widths here can squeeze even three Chinese characters.
    return _Body(ft.Text(raw_text, size=14, color=text_color, selectable=False, no_wrap=False), None)


def _bubble(
    ui: MobileUI, message: dict[str, Any], message_type: str, sender: ChatSender, max_width: int,
) -> ft.Control:
    own, ai = sender.own, sender.ai
    text_color = ui.palette.on_accent if own else ui.palette.text
    bubble_color = (
        ui.palette.accent
        if own
        else _with_opacity(0.13, ui.palette.accent)
        if ai
        else ui.palette.card
    )
    body, bubble_width, voice_message = _message_body(ui, message, message_type, own, text_color, max_width)
    bubble = ft.Container(
        data="chat-message-bubble",
        width=bubble_width,
        padding=(ft.Padding(6, 4, 8, 4) if voice_message
                 else 6 if message_type == "image" else 10),
        border_radius=ft.BorderRadius(
            top_left=17 if own else 7,
            top_right=7 if own else 17,
            bottom_left=17,
            bottom_right=17,
        ),
        bgcolor=bubble_color,
        border=None
        if own
        else ft.Border.all(
            1,
            _with_opacity(0.28, ui.palette.accent)
            if ai
            else ui.palette.border,
        ),
        content=ft.Column(
            tight=True,
            intrinsic_width=bubble_width is None,
            spacing=6,
            horizontal_alignment=ft.CrossAxisAlignment.END if own else ft.CrossAxisAlignment.START,
            controls=[
                body,
                *([ft.Text(
                    str(message.get("time") or ""),
                    size=9.5,
                    # The timestamp must contribute its full single-line
                    # width to the bubble, even for a one-character message.
                    no_wrap=True,
                    color=_with_opacity(0.70, text_color),
                )] if message_type == "text" else []),
            ],
        ),
    )
    if message_type == "ai_typing" or message.get("_send_state") == "sending":
        return bubble
    chat_snapshot = dict(ui.active_chat or {})

    async def long_press(_: Any) -> None:
        await ui.open_message_actions(dict(message), chat_snapshot)

    return ft.GestureDetector(content=bubble, on_long_press=long_press)


def _sender_avatar(ui: MobileUI, message: dict[str, Any], author: ChatSender) -> ft.Control:
    sender_profile, sender_name, own, ai = author
    sender = str(message.get("sender") or "")
    avatar = ft.Container(
        width=36,
        height=36,
        border_radius=18,
        on_click=(
            None
            if ai or not sender
            else lambda _, profile=dict(sender_profile): ui.open_user_profile(profile)
        ),
        content=ui.avatar(
            sender_name,
            str(sender_profile.get("avatar") or ""),
            radius=18,
            is_group=False,
        ),
    )
    if avatar.on_click:
        avatar = ui._press_feedback(avatar, avatar.on_click)
    if sender and not own and (ui.active_chat or {}).get("type") == "group":
        mention_epoch, mention_scope = ui.chat_epoch, ui._cache_scope()
        mention_input = ui.chat_input

        def same_group_input() -> bool:
            return (
                mention_epoch == ui.chat_epoch
                and mention_scope == ui._cache_scope()
                and mention_input is ui.chat_input
                and (ui.active_chat or {}).get("type") == "group"
                and bool(ui._secondary_stack)
                and ui._secondary_stack[-1]["kind"] == "chat"
            )

        async def mention_sender(_: Any) -> None:
            if not same_group_input():
                return
            await ui._avatar_press_feedback()
            # A delayed haptic response must not write into a different chat.
            if same_group_input():
                await ui._insert_group_mention(dict(sender_profile))

        if isinstance(avatar.content, ft.GestureDetector):
            avatar.content.on_long_press = mention_sender
        else:
            return ft.GestureDetector(content=avatar, on_long_press=mention_sender)
    return avatar


def _with_delivery_status(ui: MobileUI, message: dict[str, Any], bubble: ft.Control) -> ft.Row:
    # 发送失败的重试仍使用当时的消息和会话，不能在点击时重新取当前会话。
    if message.get("_send_state") == "sending":
        indicator = ft.Container(
            width=18, height=18,
            content=ft.ProgressRing(width=18, height=18, stroke_width=2, color=ui.palette.subtext),
        )
    else:
        saved, chat = dict(message), dict(ui.active_chat or {})

        async def retry(_: Any) -> None:
            await ui.retry_outgoing(saved, chat)

        indicator = ft.Container(
            width=18, height=24, alignment=ft.Alignment.CENTER,
            tooltip="发送失败，点击重试", on_click=retry,
            content=ft.Icon(ft.Icons.ERROR_OUTLINE_ROUNDED, color=ui.palette.danger, size=18),
        )
    bubble.expand = True
    bubble.expand_loose = True
    return ft.Row(
        tight=True, spacing=6, alignment=ft.MainAxisAlignment.END,
        vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=[indicator, bubble],
    )


def build_message_row(
    ui: MobileUI, message: dict[str, Any], message_type: str, author: ChatSender,
) -> ft.Row:
    """按头像方向组合一行；主题归一化由调用方选择在单行或整棵树上执行。"""
    own, sender_name = author.own, author.name
    max_bubble_width = max(188, min(274, int((ui.page.width or 390) - 106)))
    bubble = _bubble(ui, message, message_type, author, max_bubble_width)
    avatar = _sender_avatar(ui, message, author)
    send_state = message.get("_send_state") if own else None
    if send_state:
        bubble = _with_delivery_status(ui, message, bubble)
    side = ft.Column(
        width=max_bubble_width + (24 if send_state else 0),
        tight=True,
        spacing=3,
        horizontal_alignment=ft.CrossAxisAlignment.END if own else ft.CrossAxisAlignment.START,
        controls=[
            ft.Text(
                "我" if own else sender_name,
                size=10.5,
                color=ui.palette.subtext,
            ),
            bubble,
        ],
    )
    controls = [side, avatar] if own else [avatar, side]
    return ft.Row(
        controls=controls,
        spacing=7,
        alignment=ft.MainAxisAlignment.END if own else ft.MainAxisAlignment.START,
        vertical_alignment=ft.CrossAxisAlignment.START,
    )
