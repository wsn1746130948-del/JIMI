"""手机二级页的视图构建和非原生转场。路由、返回和原生帧回调仍归 MobileUI。

同一次打开只捕获一次入口几何。页面构建延迟、替换内容和退出时不得再消费点击。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

import flet as ft

import jimi_liquid_ui as liquid_design
import jimi_millennium_ui as millennium_design
import jimi_modern_ui as modern_design
from jimi_ui_tokens import _with_opacity

if TYPE_CHECKING:
    from jimitalk_phone import MobileUI


_Bounds = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class PageContent:
    view: ft.Control
    wrapped: ft.Control
    wallpaper: str
    wallpaper_friend_id: str | None
    chat_wallpaper: ft.Container | None
    frame_background: ft.Control | None


def prepare(ui: MobileUI, view: ft.Control, *, kind: str, fullscreen: bool,
            animate: bool, replace: bool) -> PageContent:
    ui._hide_detail_scrollbars(view)
    if ui.liquid_ui and kind != "image":
        view = liquid_design.normalize_tree(ui, view)
        liquid_design.track_motion(view, animate and not replace
                                   and not ui._liquid_native_page_motion)
    elif ui.modern_ui and kind != "image":
        modern_design.normalize_tree(ui, view)
    elif ui.millennium_ui and kind != "image":
        millennium_design.normalize_tree(ui, view)
    wallpaper = getattr(view, "_scene_wallpaper_path", ui._wallpaper_path())
    wallpaper_friend_id = getattr(view, "_scene_wallpaper_friend_id", None)
    chat_wallpaper = getattr(view, "_scene_wallpaper_layer", None) if kind == "chat" else None
    if chat_wallpaper is not None:
        # Move before the first mount: the same image must not appear both
        # in a scaled page snapshot and in its stationary transition frame.
        view.content.controls.remove(chat_wallpaper)
        view.bgcolor = "#00000000"
        chat_wallpaper.left = chat_wallpaper.top = chat_wallpaper.right = chat_wallpaper.bottom = None
        chat_wallpaper.expand = True
        chat_wallpaper.bgcolor = ui.palette.bg
        frame_background = chat_wallpaper
    else:
        frame_background = ui._secondary_wallpaper_background(wallpaper, kind)
    # Chat/profile already inset their foreground over a full-window
    # personal wallpaper. Insetting that whole canvas cuts off its photo
    # at the status bar and exposes the frame's flat fallback colour.
    wrapped = view if fullscreen or kind in {"chat", "profile"} else ft.SafeArea(content=view, expand=True)
    if (wallpaper or ui.liquid_ui or ui.millennium_ui) and not fullscreen and kind not in {"chat", "image", "profile"}:
        if isinstance(view, ft.Container):
            view.bgcolor = "#00000000"
        # Wallpaper covers status/camera and gesture safe areas as well.
        # Only the foreground is inset, avoiding a flat white outer band.
        wrapped = ft.Stack(expand=True, fit=ft.StackFit.EXPAND, controls=[
            ft.Container(bgcolor=ui.palette.bg, ignore_interactions=True,
                         content=ui._wallpaper_art(wallpaper)), wrapped,
        ])
    return PageContent(view, wrapped, wallpaper, wallpaper_friend_id, chat_wallpaper, frame_background)


def replace_content(ui: MobileUI, page: PageContent, kind: str) -> None:
    # 换肤、AI 回答和资料加载都只更新原页面，不再重复播放入场。
    entry = ui._secondary_stack[-1]
    if kind == "group_settings" and hasattr(page.view, "_group_settings_list"):
        entry["group_settings_view"] = page.view
        entry["group_settings_data"] = page.view._group_settings_data
    entry["wallpaper_friend_id"] = page.wallpaper_friend_id
    entry["chat_wallpaper"] = page.chat_wallpaper
    entry["body"].content = page.wrapped
    entry["surface"].bgcolor = ui.palette.bg
    if entry.get("native_frame"):
        entry["surface"].dark = ui.dark
        entry["surface"].advanced_material = ui.advanced_material_active
        entry["surface"].background = page.frame_background
        entry["surface"].background_image = page.wallpaper if page.frame_background is not None else ""
        entry["surface"].background_colors = (
            liquid_design.wallpaper_colors(ui) if ui.liquid_ui and page.frame_background is None else [])
    elif entry.get("frame_backdrop") is not None:
        entry["frame_backdrop"].content = page.frame_background
    ui._update_transition_layer(entry["wrapper"])


@dataclass(frozen=True, slots=True, kw_only=True)
class _Motion:
    """仅用于构建一次回退动画。持续中的可变状态留在原栈条目。"""

    width: float
    height: float
    bounds: _Bounds
    radius: float
    source_control: ft.Control | None
    photo: bool
    chat: bool
    miniature: bool
    animate: bool
    source_width: float
    source_height: float
    initial_scale: float
    reveal_anchor: ft.Alignment
    content_anchor: ft.Alignment
    duration: int
    curve: ft.AnimationCurve


def _motion(ui: MobileUI, origin: ft.Alignment, fullscreen: bool, kind: str, animate: bool,
            source_geometry: tuple | None) -> _Motion:
    width, height = float(ui.page.width or 390), float(ui.page.height or 844)
    bounds, radius, source_control = source_geometry or ui._transition_source(origin, fullscreen)
    photo_transition = kind == "image"
    chat_transition = kind == "chat"
    miniature_entry = animate and not photo_transition
    source_width = max(1.0, width - bounds[0] - bounds[2])
    source_height = max(1.0, height - bounds[1] - bounds[3])
    initial_scale = min(source_width / width, source_height / height)
    # 以真实入口区域的中心作为内容缩放支点，而非从页面中心/右下角滑入。
    reveal_anchor = ft.Alignment(
        (bounds[0] - bounds[2]) / width,
        (bounds[1] - bounds[3]) / height,
    )
    content_anchor = ft.Alignment.CENTER if miniature_entry else reveal_anchor
    reveal_ms = 460 if chat_transition else 340 if photo_transition else 420
    reveal_curve = (
        ft.AnimationCurve.EASE_OUT_QUART if chat_transition
        else ft.AnimationCurve.EASE_IN_OUT_CUBIC if photo_transition
        else ft.AnimationCurve.EASE_OUT_CUBIC
    )
    if ui.modern_ui and not photo_transition:
        reveal_ms = 360 if chat_transition else 380
        reveal_curve = ft.AnimationCurve.EASE_OUT_QUART
    return _Motion(
        width=width, height=height, bounds=bounds, radius=radius, source_control=source_control,
        photo=photo_transition, chat=chat_transition, miniature=miniature_entry, animate=animate,
        source_width=source_width, source_height=source_height, initial_scale=initial_scale,
        reveal_anchor=reveal_anchor, content_anchor=content_anchor, duration=reveal_ms, curve=reveal_curve,
    )


def _body(ui: MobileUI, wrapped: ft.Control, motion: _Motion) -> ft.Container:
    return ft.Container(
        # Full-size layout + uniform centered transform shows the ENTIRE
        # page miniature, instead of cropping a full-size page into a card.
        left=(motion.source_width - motion.width) / 2 if motion.miniature else 0,
        top=(motion.source_height - motion.height) / 2 if motion.miniature else 0,
        width=motion.width if motion.miniature else None,
        height=motion.height if motion.miniature else None,
        right=None if motion.miniature else 0,
        bottom=None if motion.miniature else 0,
        animate_position=None if motion.photo else ft.Animation(motion.duration, motion.curve),
        opacity=0.0 if motion.animate and not motion.photo and (not ui.liquid_ui or motion.chat) else 1.0,
        animate_opacity=None if motion.photo else ft.Animation(0 if ui.liquid_ui else 160, ft.AnimationCurve.EASE_OUT_CUBIC),
        scale=None if motion.photo else ft.Scale(
            scale=motion.initial_scale if motion.miniature else 1.0,
            alignment=motion.content_anchor),
        # Shared monotone geometry keeps the complete canvas inside its
        # moving frame; a tiny separate frame spring supplies soft recoil.
        animate_scale=None if motion.photo else ft.Animation(motion.duration, motion.curve),
        content=wrapped,
    )


def _surface(ui: MobileUI, motion: _Motion, body: ft.Container, frost: ft.Container,
             frame_backdrop: ft.Container) -> ft.Container:
    return ft.Container(
        left=motion.bounds[0] if motion.animate else 0, top=motion.bounds[1] if motion.animate else 0,
        right=motion.bounds[2] if motion.animate else 0, bottom=motion.bounds[3] if motion.animate else 0,
        # 必须在首次挂载时创建动画层；退出时新建会直接以 opacity=0 起步。
        opacity=1.0,
        animate_opacity=None if motion.photo else ft.Animation(420, ft.AnimationCurve.EASE_IN_CUBIC),
        border_radius=motion.radius if motion.animate else 0,
        bgcolor="#000000" if motion.photo else ui.palette.bg,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        # 边界与正文同轨迹；微量视觉回弹单独缩放，避免裁切完整缩略页。
        animate_position=ft.Animation(motion.duration, motion.curve),
        animate=ft.Animation(motion.duration, motion.curve if motion.photo else ft.AnimationCurve.EASE_OUT_CUBIC),
        scale=None if motion.photo else ft.Scale(
            scale=0.99 if motion.animate else 1.0, alignment=ft.Alignment.CENTER),
        animate_scale=None if motion.photo else ft.Animation(
            motion.duration, ft.AnimationCurve.EASE_OUT_QUART if ui.modern_ui else ft.AnimationCurve.EASE_OUT_BACK),
        content=ft.Stack(expand=True, clip_behavior=ft.ClipBehavior.NONE,
                         controls=[frame_backdrop, body, frost]),
    )


def _landing(ui: MobileUI, motion: _Motion) -> ft.Container | None:
    if not motion.chat or motion.source_control is None:
        return None
    visual = ui._copy_transition_visual(motion.source_control)
    visual.scale = ft.Scale(scale=1.0)
    visual.animate_scale = visual.animate_opacity = None
    # Only the fixed-size source card is painted. An opaque card-colour
    # landing stretched with the frame used to blank the user list.
    # The real source stays mounted and painted underneath the frame.
    return ft.Container(
        left=0, top=0, right=0, bottom=0, alignment=ft.Alignment.CENTER,
        bgcolor="#00000000", opacity=1.0, ignore_interactions=False,
        # The visible cover also blocks taps into the fading chat.
        # Offset moves its hit region out with it when parked.
        on_click=lambda _: None,
        # Park outside the enclosing clip instead of toggling visible:
        # both the preview and message list keep their native state.
        offset=ft.Offset(0 if motion.animate else 2, 0),
        content=ft.Container(
            width=motion.width - motion.bounds[0] - motion.bounds[2],
            height=motion.height - motion.bounds[1] - motion.bounds[3], content=visual,
            opacity=1.0 if motion.animate else 0.0,
            animate_opacity=ft.Animation(70, ft.AnimationCurve.EASE_OUT_CUBIC),
            scale=ft.Scale(scale=1.0),
            animate_scale=ft.Animation(204,
                ft.AnimationCurve.EASE_OUT_CUBIC if ui.modern_ui else ft.AnimationCurve.EASE_OUT_BACK)),
    )


def mount_fallback(ui: MobileUI, page: PageContent, *, origin: ft.Alignment, kind: str,
                   fullscreen: bool, animate: bool, source_geometry: tuple | None) -> None:
    ui._secondary_serial += 1
    motion = _motion(ui, origin, fullscreen, kind, animate, source_geometry)
    underlay = ui._scene_host.controls[-1]
    # 不切换底层 Container.ignore_interactions：Flet 会增删 IgnorePointer
    # 包装，导致聊天 ListView 重新挂载并丢失滚动位置。由本层遮罩挡住触摸。
    scrim = ft.Container(
        left=0, top=0, right=0, bottom=0, bgcolor="#152033",
        opacity=0.0, ignore_interactions=False,
        on_click=lambda _: None,
        animate_opacity=None if motion.photo else ft.Animation(420, ft.AnimationCurve.EASE_OUT_CUBIC),
    )
    body = _body(ui, page.wrapped, motion)
    frost = ft.Container(
        left=0, top=0, right=0, bottom=0,
        bgcolor=_with_opacity(0.04, ui.palette.card),
        blur=None if ui.liquid_ui or motion.photo or motion.chat else ft.Blur(3, 3),
        opacity=0.0, ignore_interactions=True,
        animate_opacity=None if motion.photo else ft.Animation(420, ft.AnimationCurve.EASE_IN_CUBIC),
    )
    frame_backdrop = ft.Container(left=0, top=0, right=0, bottom=0,
                                 ignore_interactions=True, content=page.frame_background)
    surface = _surface(ui, motion, body, frost, frame_backdrop)
    chat_landing = _landing(ui, motion)
    if chat_landing is not None:
        surface.content.controls.append(chat_landing)
    host = ft.Container(
        left=0, top=0, right=0, bottom=0,
        clip_behavior=ft.ClipBehavior.HARD_EDGE,
        content=ft.Stack(expand=True, controls=[scrim, surface]),
    )
    entry = dict(
        kind=kind, origin=origin, wrapper=host, frame_backdrop=frame_backdrop,
        wallpaper_friend_id=page.wallpaper_friend_id,
        fullscreen=fullscreen, surface=surface, body=body, frost=frost,
        reveal_ms=motion.duration, reveal_anchor=motion.reveal_anchor,
        content_anchor=motion.content_anchor, miniature_entry=motion.miniature,
        underlay=underlay, source_control=motion.source_control,
        scrim=scrim, bounds=motion.bounds, radius=motion.radius, closing=False, ready=asyncio.Event(),
        photo_viewport=(motion.width, motion.height),
        chat_landing=chat_landing,
        chat_wallpaper=page.chat_wallpaper,
        chat_content="source" if chat_landing is not None and motion.animate else "body",
    )
    if page.chat_wallpaper is not None:
        ui._align_chat_wallpaper(entry, motion.bounds if motion.animate else None, ft.Animation(motion.duration, motion.curve))
    ui._scene_host.controls.append(host)
    ui._secondary_stack.append(entry)
    if motion.chat:
        ui._update_transition_layer(ui._scene_host)
    else:
        ui.page.update()
    if motion.animate:
        ui.page.run_task(ui._animate_secondary_in, entry)
    else:
        entry["ready"].set()
