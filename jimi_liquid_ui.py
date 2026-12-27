# 液态玻璃风格的 Flet 组合层；原生扩展绘制材质，宿主继续拥有业务回调和持久状态。
# 原生类型延迟导入，让未含扩展的旧客户端仍可使用其他界面；风格切换前由宿主检查能力。

"""Liquid-glass presentation adapters for the existing mobile controller.

The native extension supplies the glass pixels.  This module only composes
existing Flet content and forwards the application's existing callbacks; it
does not import the application or perform network/account-storage IO.
Native imports are lazy so the other three presentations remain importable
before a custom Flutter client has been prepared.
"""

from __future__ import annotations

import importlib
import sys
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

import flet as ft
from jimi_feature_flags_ui import allowed, MENU_FEATURES


_CLEAR = "#00000000"
_NATIVE_TYPES: tuple[type, type, type] | None = None
_ACCENT_CHOICES = {
    "海蓝": "#2563EB", "天空蓝": "#0EA5E9", "靛青": "#4F46E5",
    "青绿": "#0F9D88", "薄荷": "#14B8A6", "翡翠": "#10B981",
    "紫罗兰": "#7C3AED", "薰衣草": "#A855F7", "樱粉": "#DB4B88",
    "玫瑰红": "#E11D48", "中国红": "#D7000F", "暖橙": "#EA7B24",
    "琥珀金": "#D97706",
}


def native_controls() -> tuple[type, type, type]:
    # 从项目扩展位置延迟加载并缓存类型；缺能力时明确抛错，由宿主负责回退，不伪装玻璃效果。
    """Load the real, project-local extension without modifying installation.

    Missing native support is reported to the caller, never emulated using a
    Flet blur.  The caller owns the capability gate and switch rollback.
    """
    global _NATIVE_TYPES
    if _NATIVE_TYPES is None:
        source = (Path(__file__).resolve().parent / "extensions" /
                  "jimi-liquid-glass" / "src")
        if (source / "jimi_liquid_glass" / "__init__.py").is_file():
            source_text = str(source)
            if source_text not in sys.path:
                sys.path.insert(0, source_text)
        try:
            native = importlib.import_module("jimi_liquid_glass")
        except ModuleNotFoundError as exc:
            if exc.name != "jimi_liquid_glass":
                raise
            raise RuntimeError("液态玻璃原生组件尚未准备好，请使用包含该组件的客户端。") from exc
        _NATIVE_TYPES = native.LiquidGlass, native.LiquidTabs, native.LiquidCapability
    return _NATIVE_TYPES


def contact_pages_type() -> type:
    native_controls()  # Same lazy project-local import and capability contract.
    return importlib.import_module("jimi_liquid_glass").LiquidContacts


def floating_chat_type() -> type:
    native_controls()
    return importlib.import_module("jimi_liquid_glass").FloatingChat


def supports_chat_avatar_flight() -> bool:
    native_controls()
    extension = importlib.import_module("jimi_liquid_glass")
    frame_fields = getattr(getattr(extension, "LiquidPageFrame", None), "__dataclass_fields__", {})
    return hasattr(extension, "ChatAvatarAnchor") and "flight_id" in frame_fields


def chat_avatar_anchor(avatar: ft.Control, flight_id: str, *, destination: bool = False) -> ft.Control:
    if not flight_id:
        return avatar
    return importlib.import_module("jimi_liquid_glass").ChatAvatarAnchor(
        content=avatar, flight_id=flight_id, destination=destination)


def contact_avatar_action(ui: Any, avatar: ft.Control, item: dict[str, Any], group: bool,
                          flight_id: str) -> tuple[ft.Control, Callable[[Any], None]]:
    # 冻结联系人摘要供点击回调使用；头像飞行动画只传稳定 flight_id，聊天打开仍委托宿主。
    target = dict(item)

    def open_contact(_: Any) -> None:
        if flight_id:
            ui.open_chat(target, group, flight_id=flight_id)
        else:
            ui.open_chat(target, group)

    return chat_avatar_anchor(avatar, flight_id), open_contact


def header_viewport_type() -> type:
    native_controls()
    return importlib.import_module("jimi_liquid_glass").HeaderViewport


def keyboard_fixed_viewport_type() -> type:
    native_controls()
    return importlib.import_module("jimi_liquid_glass").KeyboardFixedViewport


def apply_palette(p: Any) -> Any:
    # 完整设置玻璃风格的语义色，保留用户已选强调色，并关闭其他风格标志。
    """Choose glass-friendly contrast while retaining the saved accent."""
    p.liquid = True
    p.modern = p.millennium = False
    if p.dark:
        p.bg, p.card, p.input = "#121212", "#80212730", "#6B303843"
        p.text, p.subtext = "#F2F5FA", "#B5BFCE"
        p.border, p.pressed, p.active = "#586F8095", "#B13D4756", "#8042679D"
    else:
        p.bg, p.card, p.input = "#FAFAFA", "#A8FFFFFF", "#82F4F8FD"
        p.text, p.subtext = "#171C25", "#596779"
        p.border, p.pressed, p.active = "#BFFFFFFF", "#DAFFFFFF", "#66B6D8FF"
    p.on_accent = "#FFFFFF"
    p.danger, p.success = "#D93843", "#138568"
    return p


def color_scheme(p: Any) -> ft.ColorScheme:
    values = {name: p.text if name.startswith("on_") else p.bg
              for name in ft.ColorScheme.__dataclass_fields__}
    for role in ("primary", "secondary", "tertiary"):
        values[role], values[f"on_{role}"] = p.accent, p.on_accent
    values.update(error=p.danger, on_error="#FFFFFF", surface=p.bg,
                  on_surface=p.text, on_surface_variant=p.subtext,
                  outline=p.subtext, outline_variant=p.border,
                  shadow="#000000", scrim="#000000", surface_tint=_CLEAR,
                  inverse_surface=p.text, on_inverse_surface=p.bg,
                  inverse_primary=p.on_accent)
    return ft.ColorScheme(**values)


def _content_fill(ui: Any, color: Any) -> Any:
    """Keep the original tint without another realtime background filter."""
    value = str(color or ui.palette.card)
    if value.startswith("#") and len(value) in (7, 9):
        # A softly translucent content plane, not an opaque grey replacement
        # for every card. Foreground contrast stays stable above the wallpaper.
        return f"#{'DB' if ui.dark else 'D6'}{value[-6:]}"
    return color or ui.palette.card


# 长列表里的消息与联系人逐行实时折射会随行数线性增加着色器成本：
# 这两类表面固定使用内容填充，玻璃只保留在外壳、卡片、按钮和操作区。
_LIST_ROLES = {"message", "contact"}


def _configure_surface(ui: Any, surface: ft.Container) -> None:
    """Apply the edition's optics both on creation and when reusing a control."""
    # 是否折射由控件角色和当前模式共同决定。这里的 clear_card 只命中 Oxygen 的内容卡和菜单，
    # 调节文字背后的磨砂程度时，无需一起修改底栏、选择器或 Hydrogen 的材质。
    role = getattr(surface, "_liquid_role", "card")
    advanced = bool(getattr(ui, "advanced_material_active", False))
    content_card = role in {"card", "menu"}
    clear_card = content_card and getattr(ui, "oxygen_active", False)
    was_enabled = surface.glass_enabled
    surface.oxygen_content_card = bool(clear_card)
    surface.advanced_material = advanced
    surface.glass_enabled = role not in _LIST_ROLES and (clear_card or not (advanced and role == "card"))
    # 保存初次装配的填色、边框和光学参数，让同一控件切回原模式时可逆。
    # 不能在每次 normalize_tree 时把当前值当初值，否则切走再切回会继承上一次的透明度。
    if not hasattr(surface, "_liquid_regular_paint"):
        surface._liquid_regular_paint = (surface.bgcolor, surface.border)
    color, border = surface._liquid_regular_paint
    if advanced and not surface.glass_enabled:
        surface.bgcolor, surface.border = _content_fill(ui, color), None
    elif not advanced or not was_enabled:
        surface.bgcolor, surface.border = color, border
    if content_card:
        if not hasattr(surface, "_liquid_regular_optics"):
            surface._liquid_regular_optics = (surface.blur_radius, surface.saturation)
        # Oxygen cards keep the live lens and rim over the unblurred backdrop.
        surface.blur_radius, surface.saturation = (
            (0.0, 1.0) if clear_card else surface._liquid_regular_optics
        )


def liquid_surface(ui: Any, content: ft.Control | None = None,
                   *, role: str = "card", **kwargs: Any) -> ft.Container:
    """A native surface with the complete Container/content contract."""
    glass, _, _ = native_controls()
    options = dict(bgcolor=ui.palette.card, border_radius=22,
                   border=ft.Border.all(0.7, ui.palette.border),
                   blur=None, dark=bool(ui.dark), blur_radius=8.0,
                   saturation=1.5, lens_height=24.0, lens_amount=24.0,
                   dispersion=False, transition_copy=False, ink=False)
    options.update(kwargs)
    surface = glass(content=content, **options)
    surface._liquid_role = role
    _configure_surface(ui, surface)
    return surface


def _press(ui: Any, surface: ft.Container, action: Callable[..., Any]) -> ft.Container:
    surface.interactive = True
    return ui._press_feedback(surface, action)


def dialog_type() -> type:
    native_controls()
    return importlib.import_module("jimi_liquid_glass").LiquidDialog


def prepare_dialog(ui: Any, dialog: ft.AlertDialog) -> None:
    # 保留输入框与按钮引用，清理重复的 Material 背景；Compose 主界面弹层需要单独提供匹配壁纸。
    """Keep input/button references, with no second Material color surface."""
    normalize_tree(ui, dialog)
    visited: set[int] = set()

    def visit(control: Any) -> None:
        if not isinstance(control, ft.BaseControl) or id(control) in visited:
            return
        visited.add(id(control))
        if (getattr(ui, "advanced_material_active", False)
                and getattr(control, "_c", "") == "JimiLiquidGlass"):
            # A single outer material owns this transient action group. Its
            # inner actions stay clear/readable, not stacked backdrop lenses.
            control.glass_enabled = False
            control.bgcolor = _CLEAR
        if isinstance(control, ft.TextField):
            control.bgcolor = _CLEAR
        elif isinstance(control, ft.TextButton):
            style = control.style or ft.ButtonStyle()
            style.overlay_color = _CLEAR
            style.shadow_color = _CLEAR
            style.elevation = 0
            control.style = style
        if is_dataclass(control):
            for item in fields(control):
                if not item.init or item.name.startswith(("_", "on_")) or item.name in {"data", "key", "ref"}:
                    continue
                child = getattr(control, item.name, None)
                if isinstance(child, ft.BaseControl):
                    visit(child)
                elif isinstance(child, (list, tuple)):
                    for value in child:
                        visit(value)

    visit(dialog)
    primary = getattr(ui, "_compose_primary", None)
    if (getattr(dialog, "_c", "") == "JimiLiquidDialog"
            and primary is not None and primary.current()
            and not getattr(ui, "_secondary_stack", None)):
        # Android's direct-composed primary is outside Flutter's filter tree.
        # Supply only the matching wallpaper inside this panel; secondary
        # Flutter pages retain their existing live backdrop sampling.
        dialog.backdrop = wallpaper_art(ui, ui._wallpaper_path())


def card(ui: Any, content: ft.Control, *, padding: int | ft.Padding = 16,
         radius: int = 22, height: int | None = None,
         on_click: Callable[..., Any] | None = None,
         border_color: str | None = None, **kwargs: Any) -> ft.Container:
    surface = liquid_surface(ui, normalize_tree(ui, content), padding=padding,
                             border_radius=radius, height=height,
                             border=ft.Border.all(0.7, border_color or ui.palette.border),
                             **kwargs)
    return _press(ui, surface, on_click) if on_click else surface


def icon_button(ui: Any, icon: Any, on_click: Callable[..., Any], *,
                color: str | None = None, bgcolor: str | None = None,
                background: str | None = None, size: int = 44,
                tooltip: str | None = None, **kwargs: Any) -> ft.Container:
    surface = liquid_surface(ui, ft.Icon(icon, size=21, color=color or ui.palette.text),
                             role="button", width=size, height=size,
                             border_radius=size / 2, alignment=ft.Alignment.CENTER,
                             bgcolor=background or bgcolor or ui.palette.card,
                             tooltip=tooltip, **kwargs)
    return _press(ui, surface, on_click)


def primary_button(ui: Any, label: str, on_click: Callable[..., Any], *,
                   icon: Any | None = None, expand: bool = False,
                   width: float | None = None, height: int = 46,
                   danger: bool = False, disabled: bool = False,
                   **kwargs: Any) -> ft.Container:
    p = ui.palette
    tint = p.danger if danger else p.accent
    foreground = (p.danger if danger else p.text) if getattr(ui, "advanced_material_active", False) else p.on_accent
    controls: list[ft.Control] = []
    if icon is not None:
        controls.append(ft.Icon(icon, size=19, color=foreground))
    controls.append(ft.Text(label, size=14, weight=ft.FontWeight.W_600,
                            color=foreground))
    surface = liquid_surface(ui, ft.Row(controls=controls, spacing=7,
        alignment=ft.MainAxisAlignment.CENTER), role="button", width=width,
        expand=expand, height=height, border_radius=height / 2,
        alignment=ft.Alignment.CENTER, disabled=disabled,
        bgcolor=ft.Colors.with_opacity(0.35 if disabled else 0.83, tint),
        **kwargs)
    return surface if disabled else _press(ui, surface, on_click)


def header(ui: Any, title: str, *, back: Callable[..., Any] | None = None,
           actions: list[ft.Control] | None = None, subtitle: str | None = None,
           title_control: ft.Text | None = None, **kwargs: Any) -> ft.Container:
    p = ui.palette
    label = title_control or ft.Text(title, max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS)
    label.color = p.text
    label.size = 20 if back else 28
    label.weight = ft.FontWeight.W_600
    labels = ft.Column(tight=True, spacing=2,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER if back else ft.CrossAxisAlignment.START,
        controls=[label, *([ft.Text(subtitle, size=11.5, color=p.subtext,
                                   max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)]
                           if subtitle else [])])
    controls: list[ft.Control] = []
    if back:
        controls.append(icon_button(ui, ft.Icons.ARROW_BACK_IOS_NEW_ROUNDED,
                                     back, tooltip="返回"))
    controls.extend([ft.Container(expand=True, content=labels,
        alignment=ft.Alignment.CENTER if back else ft.Alignment.CENTER_LEFT),
        ft.Row(spacing=8, controls=actions or [ft.Container(width=44)])])
    return ft.Container(padding=ft.Padding(18, 10 if back else 16, 18, 12),
                        content=ft.Row(spacing=10, controls=controls,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER), **kwargs)


def _preview(item: dict[str, Any]) -> str:
    for key in ("last_msg", "last_message", "latest_message", "last_message_text"):
        value = item.get(key)
        if isinstance(value, dict):
            kind = str(value.get("type") or "")
            if kind == "image":
                return "[图片]"
            if kind == "share":
                return "[分享记录]"
            if kind == "recalled":
                return "消息已撤回"
            value = value.get("msg") or value.get("text") or ""
        if value:
            return str(value).replace("\n", " ")
    return ""


def contact_card(ui: Any, item: dict[str, Any], is_group: bool, *, flight_id: str = "") -> ft.Container:
    # 用同一联系人数据和宿主回调组合头像、未读状态与预览；风格只决定表面和排版。
    p = ui.palette
    name = str(item.get("name") or "群聊") if is_group else ui._chat_display_name(item)
    preview = _preview(item) or (f"{int(item.get('member_count') or len(item.get('members', [])))} 位成员"
                                  if is_group else "暂无消息")
    unread, mention = int(item.get("unread_count") or 0), int(item.get("mention_count") or 0)
    trailing: list[ft.Control] = []
    if unread or mention:
        trailing.append(ft.Container(height=22, border_radius=11,
            padding=ft.Padding(8, 2, 8, 2), bgcolor=p.danger if mention else p.accent,
            alignment=ft.Alignment.CENTER, content=ft.Text(
                f"@ {mention}" if mention else str(min(unread, 99)),
                size=11, color=p.on_accent, weight=ft.FontWeight.W_600)))
    avatar, open_contact = contact_avatar_action(ui,
        ui.avatar(name, str(item.get("avatar") or ""), radius=24, is_group=is_group), item, is_group, flight_id)
    content = ft.Row(spacing=12, controls=[
        avatar,
        ft.Container(expand=True, content=ft.Column(tight=True, spacing=5, controls=[
            ft.Text(name, size=15.5, weight=ft.FontWeight.W_600, color=p.text,
                    max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            ft.Text(preview, size=12, color=p.subtext, max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS)])), *trailing])
    return card(ui, content, padding=ft.Padding(14, 12, 14, 12), height=78,
                # Native contacts scopes each page separately. Spaced leaf
                # cards can share the source GPU texture, never their lenses.
                backdrop_grouped=True,
                on_click=open_contact)


def mine_menu(ui: Any, title: str, subtitle: str, icon: Any,
              on_click: Callable[..., Any], *,
              backdrop_grouped: bool = False) -> ft.Container:
    if not allowed(ui, MENU_FEATURES.get(title, "")):
        return ft.Container(visible=False)
    p = ui.palette
    labels: list[ft.Control] = [ft.Text(title, size=15, color=p.text,
                                       weight=ft.FontWeight.W_500)]
    if subtitle:
        labels.append(ft.Text(subtitle, size=11.5, color=p.subtext,
                              max_lines=1, overflow=ft.TextOverflow.ELLIPSIS))
    return card(ui, ft.Row(spacing=13, controls=[
        ft.Icon(icon, size=22, color=p.accent),
        ft.Column(expand=True, tight=True, spacing=3, controls=labels),
        ft.Icon(ft.Icons.CHEVRON_RIGHT_ROUNDED, size=19, color=p.subtext)]),
        height=66 if subtitle else 60, padding=ft.Padding(18, 10, 16, 10),
        on_click=on_click, backdrop_grouped=backdrop_grouped, role="menu")


def mine_page(ui: Any, version: str = "") -> ft.Control:
    # 从宿主读取账号展示与菜单权限；菜单动作继续走宿主，不在风格层另存登录态。
    p = ui.palette
    # Keep this exact Row/avatar/name path for _refresh_mine_profile().
    profile = card(ui, ft.Row(spacing=16, controls=[
        ui.avatar(ui.session.get("nickname") or ui.phone,
                  ui.session.get("avatar") or "", radius=32),
        ft.Container(expand=True, content=ft.Column(tight=True, spacing=5, controls=[
            ui.plus_name_row(ft.Text(ui.session.get("nickname") or ui.phone, size=20,
                    weight=ft.FontWeight.W_700, color=p.text, max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS)),
            ft.Text(f"账号 {ui.phone}", size=13, color=p.subtext,
                    max_lines=1, no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS)]))]),
        height=112, padding=20, backdrop_grouped=True)
    profile.visible = allowed(ui, "account")
    ui._mine_profile_card = profile
    menus = [
        # These spaced leaf cards sample the same primary-page input.
        # Do not opt in generic cards/buttons or menus used inside other glass.
        mine_menu(ui, "账号", "", ft.Icons.ACCOUNT_CIRCLE_OUTLINED,
                  lambda _: ui.open_account_page(), backdrop_grouped=True),
        mine_menu(ui, "外观", "", ft.Icons.PALETTE_OUTLINED,
                  lambda _: ui.open_appearance_page(), backdrop_grouped=True),
        mine_menu(ui, "搜索偏好", "", ft.Icons.SEARCH_ROUNDED,
                  lambda _: ui.open_search_preferences_page(), backdrop_grouped=True),
        mine_menu(ui, "功能管理", "", ft.Icons.APPS_ROUNDED,
                  ui.open_functions_page, backdrop_grouped=True),
        mine_menu(ui, "搜索记录", "", ft.Icons.HISTORY_ROUNDED,
                  lambda _: ui.open_history_page(), backdrop_grouped=True),
        mine_menu(ui, "收藏", "", ft.Icons.STAR_BORDER_ROUNDED,
                  lambda _: ui.open_favorites_page(), backdrop_grouped=True),
        mine_menu(ui, "存储清理", "", ft.Icons.CLEANING_SERVICES_OUTLINED,
                  ui.open_storage_cleanup, backdrop_grouped=True),
        mine_menu(ui, "软件更新", "", ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED,
                  lambda _: ui.page.run_task(ui.check_mobile_update, False),
                  backdrop_grouped=True),
    ]
    footer = ft.Container(alignment=ft.Alignment.CENTER, padding=ft.Padding(0, 8, 0, 0),
        content=ft.Text(f"JIMI · {version}" if version else "JIMI", size=11,
                        color=p.subtext, text_align=ft.TextAlign.CENTER))
    mine_cards = [profile, *menus, *ui.edition_menu_cards(), ui.plus_menu_card()]
    view = ft.Container(expand=True, bgcolor=_CLEAR,
        padding=ft.Padding(0, 0, 0, ui._primary_navigation_clearance()),
        content=ft.Column(expand=True, spacing=0, controls=[header(ui, "我的"),
            ft.Container(expand=True, padding=ft.Padding(18, 4, 18, 20),
                content=ft.ListView(expand=True, spacing=11,
                    controls=[*mine_cards, footer, *ui._mine_footer_links()]))]))
    return (ui._float_mine_header(view, horizontal_padding=18, bottom_gap=20)
            if getattr(ui, "_header_viewport_ready", False) else view)


def decorate_search_box(ui: Any, box: ft.Container) -> ft.Container:
    """Add native glass to the existing search shell, preserving its identity.

    The controller's original TextField, focus sink, aurora border/glow and
    gesture callbacks remain mounted.  Native glass paints above the aurora
    texture but below the input, retaining the colored rim around the lens.
    """
    shell = getattr(ui, "aurora_border", None)
    if not isinstance(shell, ft.Container) or not isinstance(shell.content, ft.Stack):
        return box
    if getattr(shell, "_liquid_search_decorated", False):
        return box
    p = ui.palette
    field = getattr(ui, "aurora_input", None)
    for child in shell.content.controls:
        if isinstance(child, ft.Container) and child.content is field:
            child.bgcolor = _CLEAR
    background = liquid_surface(ui, role="search", left=3, top=3, right=3, bottom=3,
                                border_radius=18,
                                ignore_interactions=True)
    glow = getattr(ui, "aurora_color_border", None)
    glow_index = next((index for index, child in enumerate(shell.content.controls)
                       if child is glow), -1)
    shell.content.controls.insert(glow_index + 1, background)
    shell.bgcolor, shell.shadow = _CLEAR, None
    shell._liquid_search_decorated = True
    shell._liquid_glass_background = background
    if field is not None:
        field.color, field.cursor_color = p.text, p.accent
    return box


def search_box(ui: Any) -> ft.Container:
    """Standalone search builder using the controller's established contract."""
    p = ui.palette
    ui.aurora_active = False
    ui.aurora_generation += 1
    ui.search_focus_sink = ft.TextButton("", width=1, height=1, opacity=0.0,
                                        left=-96, top=-96)
    ui.aurora_input = ft.TextField(value=ui.search_draft,
        hint_text="搜索内容，或让小基米联网思考", prefix_icon=ft.Icons.SEARCH_ROUNDED,
        border=ft.InputBorder.NONE, height=56, border_radius=18, bgcolor=_CLEAR,
        color=p.text, cursor_color=p.accent,
        hint_style=ft.TextStyle(color=p.subtext, size=14),
        content_padding=ft.Padding(14, 12, 14, 12), always_call_on_tap=True,
        on_click=ui.activate_search_input, on_focus=ui.activate_search_input,
        on_blur=lambda _: ui.set_aurora_focus(False), on_tap_outside=ui.dismiss_search_input,
        on_submit=lambda _: ui.queue_search(ui.perform_normal_search))
    ui.aurora_color_border = ft.Container(left=0, top=0, right=0, bottom=0,
        border_radius=21, gradient=ui.aurora_gradient(ui._aurora_phase), opacity=0.0,
        animate_opacity=ft.Animation(320, ft.AnimationCurve.EASE_OUT_CUBIC),
        shadow=ft.BoxShadow(color=ft.Colors.with_opacity(0.35, p.accent),
                            blur_radius=28, spread_radius=2))
    inner = ft.Container(left=3, top=3, right=3, bottom=3, border_radius=18,
                         bgcolor=_CLEAR, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                         content=ui.aurora_input)
    ui.aurora_border = ft.Container(height=62, border_radius=21,
        clip_behavior=ft.ClipBehavior.NONE, offset=ft.Offset(0, 0),
        animate_offset=ft.Animation(240, ft.AnimationCurve.EASE_OUT_CUBIC),
        content=ft.Stack(expand=True, clip_behavior=ft.ClipBehavior.NONE,
                          controls=[ui.aurora_color_border, inner]))
    box = ft.Container(padding=ft.Padding(10, 5, 10, 2), content=ft.Stack(
        height=94, clip_behavior=ft.ClipBehavior.NONE, controls=[ui.search_focus_sink,
            ft.Container(left=0, right=0, top=17, content=ui.aurora_border)]))
    return decorate_search_box(ui, box)


def set_search_focus(ui: Any, active: bool) -> None:
    """Retarget existing focus endpoints after the controller advances its token."""
    shell, glow = ui.aurora_border, getattr(ui, "aurora_color_border", None)
    if shell is None or glow is None:
        return
    shell.offset = ft.Offset(0, -0.052 if active else 0)
    if getattr(ui, "advanced_material_active", False):
        # The advanced language uses the material edge and a quiet focus ring,
        # not a rainbow/continuous Python-driven light animation.
        glow.gradient = None
        glow.shadow = None
        glow.border = ft.Border.all(1.2, ft.Colors.with_opacity(0.45, ui.palette.accent))
        glow.opacity = 1.0 if active else 0.0
        try:
            shell.update()
            glow.update()
        except (AssertionError, RuntimeError):
            pass
        return
    glow.opacity = 1.0 if active else 0.0
    if active:
        glow.gradient = ui.aurora_gradient(ui._aurora_phase)
        ui.page.run_task(ui.rotate_aurora, ui.aurora_generation)
    try:
        shell.update()
        glow.update()
    except (AssertionError, RuntimeError):
        pass


def search_page(ui: Any) -> ft.Control:
    # 复用宿主搜索控件及结果引用，布局完成后再交给共享生命周期管理。
    p = ui.palette
    ui._primary_search_viewport = None
    # These resets match the existing search-page entry behavior.
    ui.ai_context, ui.current_ai_record = [], None
    ui.announcement_text = ft.Text(ui._announcement_display_text(), size=13.5,
                                    color=p.text, selectable=False, no_wrap=False)
    announcement = card(ui, ft.Column(tight=True, spacing=11, controls=[
        ft.Row(spacing=8, controls=[ft.Icon(ft.Icons.CAMPAIGN_OUTLINED, size=21, color=p.accent),
            ft.Text("公告", size=16, weight=ft.FontWeight.W_600, color=p.text)]),
        ft.SelectionArea(content=ui.announcement_text)]), padding=16)
    ui.search_result_host = ft.Container(expand=True, alignment=ft.Alignment.TOP_CENTER,
        content=ft.ListView(expand=True, spacing=12, padding=ft.Padding(18, 6, 18, 18),
                            controls=[announcement, ui._functions.panel()]))
    ui._search_home_list = ui.search_result_host.content
    controls = [ft.Container(height=0) if getattr(ui, "oxygen_active", False) and ui.feature_enabled("oxygen_assistant") and ui.feature_enabled("ai_search") else header(ui, "搜索"), search_box(ui),
        ft.Container(padding=ft.Padding(18, 0, 18, 12), content=ft.Row(spacing=12, controls=[
            primary_button(ui, "搜索", lambda _: ui.queue_search(ui.perform_normal_search),
                            icon=ft.Icons.SEARCH_ROUNDED, expand=True),
            primary_button(ui, "基米思考", lambda _: ui.queue_search(ui.perform_ai_search),
                            icon=ft.Icons.AUTO_AWESOME_ROUNDED, expand=True)]))]
    ui._legacy_search_controls = controls
    ui._legacy_search_result_host = ui.search_result_host
    ui._legacy_search_scroll = ft.ListView(expand=True, spacing=0)
    ui._legacy_search_column = ft.Column(expand=True, spacing=0)
    ui._legacy_search_compact = None
    ui._sync_legacy_search_layout(update=False)
    view = ft.Container(expand=True, bgcolor=_CLEAR,
        padding=ft.Padding(0, 0, 0, ui._primary_navigation_clearance()),
        content=ui._legacy_search_column)
    return (ui._float_search_header(view, controls, horizontal_padding=18)
            if getattr(ui, "_header_viewport_ready", False) else view)


def appearance_page(ui: Any, *, replace: bool = False,
                     accent_choices: Mapping[str, str] | None = None) -> None:
    # 构建风格、图标、深色、强调色与壁纸选项；液态导航有固定设计，其他风格的导航偏好仍保留。
    from jimi_ui_picker import appearance_section

    # This page creates several pickers. Preserve the actual entrance card
    # before their construction, not after the press-origin freshness window.
    capture = getattr(ui, "_transition_source", None)
    source_geometry = capture(ft.Alignment(-0.68, 0.04), False) if callable(capture) and not replace else None
    p = ui.palette
    switch = ft.Switch(value=ui.dark, adaptive=True, active_color=p.accent,
        on_change=lambda event: ui.change_dark_mode(bool(event.control.value)))
    dark_row = appearance_section(ui, ft.Row(spacing=12, controls=[
        ft.Icon(ft.Icons.DARK_MODE_OUTLINED, color=p.accent),
        ft.Text("深色模式", size=15, color=p.text, expand=True), switch]), padding=16, feature="dark_mode")
    swatches: list[ft.Control] = []
    for name, value in (accent_choices or _ACCENT_CHOICES).items():
        selected = value == p.accent
        swatches.append(ft.Container(width=48, height=48, border_radius=24,
            bgcolor=value, alignment=ft.Alignment.CENTER, tooltip=name,
            border=ft.Border.all(3 if selected else 1, "#FFFFFF"),
            on_click=lambda _, color=value: ui.change_accent(color),
            content=ft.Icon(ft.Icons.CHECK_ROUNDED, color="#FFFFFF", size=24,
                            opacity=1.0 if selected else 0.0)))
    colors = appearance_section(ui, ft.Column(tight=True, spacing=13, controls=[
        ft.Text("主题颜色", size=16, weight=ft.FontWeight.W_600, color=p.text),
        ft.Row(wrap=True, spacing=10, run_spacing=10, controls=swatches)]), padding=16, feature="accent")
    # Liquid navigation has one native design. Keep the saved dock/orb
    # preference for the other themes, without offering ineffective choices here.
    view = ft.Container(expand=True, bgcolor=_CLEAR, content=ft.Column(expand=True,
        spacing=0, controls=[header(ui, "外观", back=ui.go_back),
            ft.Container(expand=True, padding=ft.Padding(18, 4, 18, 20),
                content=ft.ListView(expand=True, spacing=12, controls=[
                    ui._ui_version_selector(), ui.app_icon_settings_card(),
                    ui._floating_shortcuts.settings_card(), dark_row,
                    colors,
                    ui.wallpaper_settings_card()]))]))
    ui.show_secondary(view, origin=ft.Alignment(-0.68, 0.04), kind="appearance",
                       replace=replace, animate=not replace, source_geometry=source_geometry)


def _message_surface(control: ft.Container) -> bool:
    """Recognize the existing chat/AI bubble structures, not layout boxes."""
    # Chat rows move together for every scroll frame. A separate live backdrop
    # lens per row invalidates and samples the scrolling scene repeatedly;
    # retain their translucent fill and reserve optics for the fixed controls.
    if control.data == "chat-message-bubble":
        return False
    if control.data == "ai-message-bubble":
        return True
    if control.bgcolor in (None, _CLEAR) or control.expand or control.image is not None:
        return False
    content = control.content
    if isinstance(content, ft.Column) and content.controls:
        stamp = content.controls[-1]
        if isinstance(stamp, ft.Text) and stamp.size == 9.5 and stamp.no_wrap:
            return True
    return (isinstance(content, ft.Text) and content.selectable
            and control.padding == 13 and control.border_radius == 17
            and control.width is not None)


def normalize_tree(ui: Any, root: ft.Control) -> ft.Control:
    # 只遍历可视子控件，保护宿主持有的输入和结果节点；已识别消息表面可替换，原内容和事件继续复用。
    """Change only explicitly identified message surfaces and visual colors.

    Inputs, lists, images, event handlers, business data and controller-held
    structure stay alive.  Replacement bubbles reuse their original children.
    """
    glass, _, _ = native_controls()
    # 输入框和结果宿主由 MobileUI 持有引用。替换它们会导致更新只写到脱离页面的旧控件。
    # 若新增长期保留的结果容器，先核对它是否会被 _message_surface 识别，再决定是否保护。
    protected = {id(value) for name in ("aurora_border", "aurora_color_border",
        "aurora_input", "search_focus_sink", "search_result_host", "_mine_profile_card")
        if (value := getattr(ui, name, None)) is not None}
    visited: dict[int, Any] = {}

    def walk(control: Any) -> Any:
        if not isinstance(control, ft.BaseControl):
            return control
        if id(control) in visited:
            return visited[id(control)]
        visited[id(control)] = control
        if isinstance(control, ft.Image):
            return control
        if is_dataclass(control):
            for item in fields(control):
                name = item.name
                if not item.init or name.startswith(("_", "on_")) or name in {"data", "key", "ref"}:
                    continue
                value = getattr(control, name, None)
                if isinstance(value, ft.BaseControl):
                    setattr(control, name, walk(value))
                elif isinstance(value, list):
                    for index, child in enumerate(value):
                        if isinstance(child, ft.BaseControl):
                            value[index] = walk(child)
                elif isinstance(value, tuple) and any(isinstance(child, ft.BaseControl) for child in value):
                    setattr(control, name, tuple(walk(child) for child in value))
        if isinstance(control, glass):
            control.dark = bool(ui.dark)
            _configure_surface(ui, control)
            # Legacy card gradients/shadows must not paint a colored opaque
            # panel over the native live backdrop (search glow is protected).
            control.gradient = None
            control.shadow = None
        elif (not getattr(ui, "advanced_material_active", False)
              and type(control) is ft.Container and id(control) not in protected
              and _message_surface(control)):
            options = {item.name: getattr(control, item.name) for item in fields(control)
                       if item.init and not item.name.startswith("_")}
            content = options.pop("content", None)
            # Inherit the bubble's accent/shape/callbacks, but all glass filtering
            # comes from the native shader rather than Container.blur.
            options["blur"] = None
            replacement = liquid_surface(ui, content, role="message", **options)
            visited[id(control)] = replacement
            return replacement
        components = getattr(ui, "_ui_components", None)
        if components is not None:
            components.skins.reapply(control)
        return control

    return walk(root)


def wallpaper_colors(ui: Any) -> list[str]:
    """The same full-window palette for live content and morph letterboxing."""
    return (["#121212", "#17283A", "#211C31", "#121212"] if ui.dark else
            ["#FAFAFA", "#DCEEFF", "#E9E4FA", "#F3FBFC"])


def wallpaper_art(ui: Any, path: str = "", *, chat: bool = False) -> ft.Control:
    """A persistent color veil (or saved photograph) behind native refraction."""
    p = ui.palette
    if path:
        content: ft.Control = ft.Stack(fit=ft.StackFit.EXPAND, controls=[
            ft.Image(src=path, fit=ft.BoxFit.COVER, cache_width=1440, gapless_playback=True,
                     error_content=ft.Container(bgcolor=p.bg)),
            ft.Container(bgcolor=ft.Colors.with_opacity(0.20 if chat else 0.30,
                          "#121212" if ui.dark else "#FAFAFA"))])
    else:
        colors = wallpaper_colors(ui)
        content = ft.Container(gradient=ft.LinearGradient(begin=ft.Alignment.TOP_LEFT,
            end=ft.Alignment.BOTTOM_RIGHT, colors=colors, stops=[0.0, 0.34, 0.70, 1.0]))
    result = ft.Container(expand=True, bgcolor=p.bg, ignore_interactions=True, content=content)
    result._liquid_role = "wallpaper"
    return result


def track_motion(root: Any, moving: bool) -> None:
    # 只在祖先移动期间通知原生跟踪变换，静止后停止帧时钟，不产生 Python 动画事件循环。
    """Recompute screen-anchored lenses only while an ancestor is moving.

    A compositor-only parent transform need not repaint a child. Native glass
    therefore gets a bounded frame clock during route/picker transitions; idle
    cards do not run a permanent animation loop. No events cross into Python.
    """
    visited: set[int] = set()

    def visit(value: Any) -> None:
        if not isinstance(value, ft.BaseControl) or id(value) in visited:
            return
        visited.add(id(value))
        # 新增原生透镜类型时，确认它支持 track_transform 再加入这里。还要核对调用方
        # 是否在动画收尾和中断时都传回 False，避免静止页面一直请求重绘。
        if getattr(value, "_c", "") in {"JimiLiquidGlass", "JimiLiquidTabs", "JimiLiquidContacts"}:
            value.track_transform = bool(moving)
        if is_dataclass(value):
            for item in fields(value):
                if not item.init or item.name.startswith(("_", "on_")) or item.name in {"data", "key", "ref"}:
                    continue
                child = getattr(value, item.name, None)
                if isinstance(child, ft.BaseControl):
                    visit(child)
                elif isinstance(child, (list, tuple)):
                    for node in child:
                        visit(node)

    visit(root)


def page_frame(**kwargs: Any) -> ft.Control:
    native_controls()
    return importlib.import_module("jimi_liquid_glass").LiquidPageFrame(**kwargs)


def supports_primary_motion_scope() -> bool:
    native_controls()
    return hasattr(importlib.import_module("jimi_liquid_glass"), "PrimaryMotionScope")


def primary_motion_scope(**kwargs: Any) -> ft.Control:
    native_controls()
    return importlib.import_module("jimi_liquid_glass").PrimaryMotionScope(**kwargs)


def scene_stack(**kwargs: Any) -> ft.Stack:
    native_controls()
    return importlib.import_module("jimi_liquid_glass").SceneStack(**kwargs)


def primary_pages(**kwargs: Any) -> ft.Control:
    native_controls()
    return importlib.import_module("jimi_liquid_glass").PrimaryPages(**kwargs)


def enable_glass(root: Any, enabled: bool) -> None:
    # 对保留的结果树切换材质，不卸载控制器引用；关闭玻璃时也停止变换跟踪。
    """Restyle retained AI results without unmounting their referenced controls."""
    visited: set[int] = set()

    def visit(value: Any) -> None:
        if not isinstance(value, ft.BaseControl) or id(value) in visited:
            return
        visited.add(id(value))
        if getattr(value, "_c", "") == "JimiLiquidGlass":
            value.glass_enabled = bool(enabled)
            if not enabled:
                value.track_transform = False
        if is_dataclass(value):
            for item in fields(value):
                if not item.init or item.name.startswith(("_", "on_")) or item.name in {"data", "key", "ref"}:
                    continue
                child = getattr(value, item.name, None)
                if isinstance(child, ft.BaseControl):
                    visit(child)
                elif isinstance(child, (list, tuple)):
                    for node in child:
                        visit(node)

    visit(root)


__all__ = ["native_controls", "contact_pages_type", "apply_palette", "color_scheme", "liquid_surface",
    "card", "icon_button", "primary_button", "header", "contact_card", "mine_page",
    "mine_menu", "search_box", "decorate_search_box", "set_search_focus", "search_page",
    "appearance_page", "normalize_tree", "wallpaper_art", "track_motion", "enable_glass",
    "dialog_type", "prepare_dialog"]
