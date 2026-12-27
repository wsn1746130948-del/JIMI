# 简约风格的组件、主页面与已有业务页视觉归一化。
# 模块只组织展示并转发宿主事件；输入值、聊天记录、账号和请求状态仍由 MobileUI 持有。

"""Neutral mobile presentation helpers; application state stays in MobileUI.

This module has no application imports and performs no network or storage reads.
Every callback is delegated to the existing controller passed by the caller.
"""

# Flet 0.86.5 resolves event annotations directly; do not postpone them to strings.

import base64
import html
from functools import lru_cache
from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any, Callable

import flet as ft
from jimi_feature_flags_ui import allowed, MENU_FEATURES

from jimi_liquid_ui import contact_avatar_action


@ft.control("JimiMinimalTabs")
class MinimalTabs(ft.CupertinoSlidingSegmentedButton):
    """The minimal theme's native sliding control, with a continuous track."""


@ft.control("JimiFunctionsGrid")
class FunctionsGrid(ft.LayoutControl):
    """Locally animated icons. Only completed user actions cross the bridge."""

    items: list[dict[str, str]] = field(default_factory=list)
    accent: str = "#2563EB"
    dark: bool = False
    on_action: ft.EventHandler["FunctionActionEvent"] | None = None


@dataclass
class FunctionActionEvent(ft.Event[FunctionsGrid]):
    payload: str = ""


@ft.control("JimiFunctionsScene")
class FunctionsScene(ft.LayoutControl):
    """Retain the page while native icon editing gives it a recessed scale."""

    content: ft.Control


def apply_palette(p: Any) -> Any:
    # 生成简约风格的中性色语义色板；后续控件共享同一份配色，避免各页自行派生。
    """Apply the new neutral palette while retaining the saved legacy accent."""
    if not getattr(p, "modern", False):
        p.legacy_accent = p.accent
    p.modern = True
    if p.dark:
        p.bg = "#141413"
        p.card = "#20201E"
        p.input = "#292927"
        p.text = "#F3F1ED"
        p.subtext = "#A5A39D"
        p.border = "#393936"
        p.pressed = "#32322F"
        p.active = "#363633"
        p.accent = "#F3F1ED"
        p.on_accent = "#181817"
    else:
        p.bg = "#F4F2EE"
        p.card = "#FFFFFF"
        p.input = "#ECEAE5"
        p.text = "#242422"
        p.subtext = "#77766F"
        p.border = "#DDDAD3"
        p.pressed = "#E5E2DC"
        p.active = "#E9E6DF"
        p.accent = "#242422"
        p.on_accent = "#FFFFFF"
    p.danger = p.accent
    p.success = p.text
    return p


def neutral_color_scheme(p: Any) -> ft.ColorScheme:
    """Do not let Material's generated seed tones introduce an olive tint."""
    values = {
        name: p.text if name.startswith("on_") else p.input
        for name in ft.ColorScheme.__dataclass_fields__
    }
    for role in ("primary", "secondary", "tertiary", "error"):
        values[role] = p.accent
        values[f"on_{role}"] = p.on_accent
    values.update(surface=p.card, on_surface=p.text, on_surface_variant=p.subtext,
                  outline=p.border, outline_variant=p.border, shadow="#000000",
                  scrim="#000000", surface_tint="#00000000",
                  inverse_surface=p.text, on_inverse_surface=p.bg,
                  inverse_primary=p.on_accent)
    return ft.ColorScheme(**values)


# All custom icons share the same 24px grid and 1.8px round line.
_ICON_PATHS = {
    "chat": '<path d="M5 4.5h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9l-5 3v-3a2 2 0 0 1-1-1.7V6.5a2 2 0 0 1 2-2Z"/><path d="M7 9h10M7 13h7"/>',
    "search": '<circle cx="10.7" cy="10.7" r="6.7"/><path d="m16 16 4.5 4.5"/>',
    "user": '<circle cx="12" cy="8" r="3.5"/><path d="M5 21v-2a7 7 0 0 1 14 0v2"/>',
    "group": '<circle cx="9" cy="8" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2M16 5.3a3 3 0 0 1 0 5.4M17 14a5 5 0 0 1 4 5v1"/>',
    "group_add": '<circle cx="8" cy="7.5" r="3"/><path d="M2 20v-2a6 6 0 0 1 12 0v2M14 4.5a3 3 0 0 1 0 6M18 15v6M15 18h6"/>',
    "user_add": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 21v-2a6.5 6.5 0 0 1 13 0v2M19 7v6M16 10h6"/>',
    "user_remove": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 21v-2a6.5 6.5 0 0 1 13 0v2M16 10h6"/>',
    "back": '<path d="m14.5 5-7 7 7 7"/>',
    "chevron": '<path d="m9.5 5 7 7-7 7"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "close": '<path d="m6 6 12 12M18 6 6 18"/>',
    "check": '<path d="m5 12 4.5 4.5L19 7"/>',
    "check_circle": '<circle cx="12" cy="12" r="9"/><path d="m7.5 12 3 3 6-6"/>',
    "circle": '<circle cx="12" cy="12" r="8.5"/>',
    "palette": '<path d="M12 3a9 9 0 0 0 0 18h1a2 2 0 0 0 1.4-3.4 1.4 1.4 0 0 1 1-2.4H18a3 3 0 0 0 3-3 9 9 0 0 0-9-9Z"/><circle cx="7.5" cy="10" r=".7"/><circle cx="10.5" cy="6.8" r=".7"/><circle cx="15" cy="7.4" r=".7"/>',
    "history": '<path d="M3.5 11a8.5 8.5 0 1 1 2.1 6.5M3.5 5v6h6M12 7v5l3 2"/>',
    "star": '<path d="m12 3 2.8 5.7 6.3.9-4.5 4.4 1 6.2L12 17.3l-5.6 2.9 1-6.2L3 9.6l6.2-.9Z"/>',
    "update": '<path d="M8 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-3M12 3h9v9M21 3l-11 11"/>',
    "image": '<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8" cy="8" r="1.4"/><path d="m3 17 5-5 4 4 4-6 5 7"/>',
    "send": '<path d="m3 4 18 8-18 8 3-8-3-8ZM6 12h15"/>',
    "share": '<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="m8.6 10.5 6.8-4M8.6 13.5l6.8 4"/>',
    "link": '<path d="m10 14 4-4M8.5 15.5l-2 2a3.5 3.5 0 0 1-5-5l4-4a3.5 3.5 0 0 1 5 0M13.5 8.5l2-2a3.5 3.5 0 0 1 5 5l-4 4a3.5 3.5 0 0 1-5 0"/>',
    "moon": '<path d="M20.5 13.5a8.5 8.5 0 0 1-10-10 8.5 8.5 0 1 0 10 10Z"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M5 19l1.5-1.5M17.5 6.5 19 5"/>',
    "spark": '<path d="m12 3 2.8 6.2L21 12l-6.2 2.8L12 21l-2.8-6.2L3 12l6.2-2.8Z"/>',
    "announcement": '<path d="M3 10v5h5l11 4V6L8 10H3ZM8 15l2 6H6l-2-6M22 9v7"/>',
    "lock": '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3"/>',
    "phone": '<path d="M5 3h4l2 5-3 2a15 15 0 0 0 6 6l2-3 5 2v4a2 2 0 0 1-2 2A18 18 0 0 1 3 5a2 2 0 0 1 2-2Z"/>',
    "edit": '<path d="m15 4 5 5M4 20l5-1 11-11a2.1 2.1 0 0 0-5-5L4 15v5Z"/>',
    "delete": '<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7"/>',
    "download": '<path d="M12 3v12m-5-5 5 5 5-5M4 17v4h16v-4"/>',
    "logout": '<path d="M10 3H4v18h6M8 12h13m-5-5 5 5-5 5"/>',
    "refresh": '<path d="M20 7a9 9 0 0 0-15-1L3 9M3 4v5h5M4 17a9 9 0 0 0 15 1l2-3M21 20v-5h-5"/>',
    "at": '<circle cx="11" cy="12" r="4"/><path d="M15 8v7a2 2 0 0 0 4 0v-3a8 8 0 1 0-3.3 6.5"/>',
    "dock": '<rect x="3" y="6" width="18" height="12" rx="3"/><path d="M9 6v12M15 6v12"/>',
}

_ICON_NAMES = {
    "chat": ("CHAT_BUBBLE_OUTLINE_ROUNDED", "CHAT_BUBBLE_OUTLINED", "CHAT_OUTLINED", "MESSAGE_OUTLINED"),
    "search": ("SEARCH_ROUNDED", "SEARCH", "SEARCH_OFF_ROUNDED"),
    "user": ("PERSON_OUTLINE_ROUNDED", "PERSON_ROUNDED", "PERSON_OUTLINED", "ACCOUNT_CIRCLE_OUTLINED"),
    "group": ("GROUPS_ROUNDED", "GROUPS_OUTLINED", "GROUP_OUTLINED", "GROUP_ROUNDED"),
    "group_add": ("GROUP_ADD_ROUNDED", "GROUP_ADD_OUTLINED"),
    "user_add": ("PERSON_ADD_ROUNDED", "PERSON_ADD_ALT_1_ROUNDED", "PERSON_ADD_OUTLINED"),
    "user_remove": ("PERSON_REMOVE_OUTLINED", "PERSON_REMOVE_ROUNDED"),
    "back": ("ARROW_BACK_IOS_NEW_ROUNDED", "ARROW_BACK_ROUNDED", "ARROW_BACK"),
    "chevron": ("CHEVRON_RIGHT_ROUNDED", "CHEVRON_RIGHT"),
    "plus": ("ADD_ROUNDED", "ADD"),
    "close": ("CLOSE_ROUNDED", "CLOSE"),
    "check": ("CHECK_ROUNDED", "CHECK"),
    "check_circle": ("CHECK_CIRCLE_ROUNDED", "CHECK_CIRCLE_OUTLINED", "VERIFIED_ROUNDED", "VERIFIED_OUTLINED"),
    "circle": ("RADIO_BUTTON_UNCHECKED", "CIRCLE_OUTLINED"),
    "palette": ("PALETTE_OUTLINED", "PALETTE_ROUNDED"),
    "history": ("HISTORY_ROUNDED", "HISTORY"),
    "star": ("STAR_ROUNDED", "STAR_BORDER_ROUNDED", "STAR_OUTLINED", "STAR_BORDER"),
    "update": ("SYSTEM_UPDATE_ALT_ROUNDED", "SYSTEM_UPDATE_ALT", "OPEN_IN_NEW_ROUNDED", "OPEN_IN_NEW"),
    "image": ("IMAGE_OUTLINED", "PHOTO_OUTLINED", "PHOTO_LIBRARY_OUTLINED", "CAMERA_ALT_OUTLINED"),
    "send": ("SEND_ROUNDED", "SEND_OUTLINED", "SEND"),
    "share": ("SHARE_OUTLINED", "SHARE_ROUNDED"),
    "link": ("LINK_ROUNDED", "LINK"),
    "moon": ("DARK_MODE_OUTLINED", "DARK_MODE_ROUNDED"),
    "sun": ("LIGHT_MODE_OUTLINED", "LIGHT_MODE_ROUNDED"),
    "spark": ("AUTO_AWESOME_ROUNDED", "AUTO_AWESOME_OUTLINED", "PSYCHOLOGY_OUTLINED"),
    "announcement": ("CAMPAIGN_OUTLINED", "CAMPAIGN_ROUNDED"),
    "lock": ("LOCK_OUTLINED", "LOCK_ROUNDED", "PASSWORD_ROUNDED", "PASSWORD_OUTLINED"),
    "phone": ("PHONE_OUTLINED", "PHONE_ROUNDED", "PHONE_ANDROID_OUTLINED"),
    "edit": ("EDIT_OUTLINED", "EDIT_ROUNDED", "DRIVE_FILE_RENAME_OUTLINE_ROUNDED"),
    "delete": ("DELETE_OUTLINE_ROUNDED", "DELETE_OUTLINED", "DELETE_ROUNDED", "DELETE_FOREVER_OUTLINED"),
    "download": ("DOWNLOAD_ROUNDED", "DOWNLOAD_OUTLINED", "FILE_DOWNLOAD_OUTLINED", "SAVE_ALT_ROUNDED"),
    "logout": ("LOGOUT_ROUNDED", "LOGOUT"),
    "refresh": ("REFRESH_ROUNDED", "REFRESH", "SYNC_ROUNDED"),
    "at": ("ALTERNATE_EMAIL_ROUNDED", "ALTERNATE_EMAIL"),
    "dock": ("VIEW_WEEK_ROUNDED", "VIEW_WEEK_OUTLINED"),
}

_ICON_LOOKUP: dict[Any, str] = {}
for _kind, _names in _ICON_NAMES.items():
    for _name in _names:
        _ICON_LOOKUP[_name] = _kind
        _value = getattr(ft.Icons, _name, None)
        if _value is not None:
            _ICON_LOOKUP[_value] = _kind


@lru_cache(maxsize=128)
def _line_icon_source(kind: str, color: str) -> str:
    # 只缓存不可变图形内容；控件/尺寸/事件仍属于各自页面，避免跨页共用控件。
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">'
        f'<g fill="none" stroke="{html.escape(color, quote=True)}" stroke-width="1.8" '
        f'stroke-linecap="round" stroke-linejoin="round">{_ICON_PATHS[kind]}</g></svg>'
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def line_icon(data: Any, size: float = 22, color: str = "#242422") -> ft.Control:
    # 用本地图形替换静态图标，输出保留指定尺寸与前景色的控件。
    """Draw known icons with one SVG line style; retain native unknown icons."""
    # 增加线条图标时同时维护矢量路径和名称映射。调用者有的传 Flet 图标对象，有的只给名称，
    # 识别失败保留系统图标，以免新业务入口在未绘制专用图形时变成空白按钮。
    name = getattr(data, "name", data)
    kind = _ICON_LOOKUP.get(data) or _ICON_LOOKUP.get(name)
    if kind is None and isinstance(name, str):
        kind = name.lower() if name.lower() in _ICON_PATHS else _ICON_LOOKUP.get(name.upper())
    if kind is None:
        return ft.Icon(data, size=size, color=color)
    return ft.Image(
        src=_line_icon_source(kind, str(color)),
        width=size, height=size, fit=ft.BoxFit.CONTAIN, gapless_playback=True,
        exclude_from_semantics=True,
    )


def _press(ui: Any, surface: ft.Container, callback: Callable[..., Any]) -> ft.Container:
    return ui._press_feedback(surface, callback)


def modern_card(
    ui: Any, content: ft.Control, *, padding: int | ft.Padding = 16,
    radius: int = 18, height: int | None = None,
    on_click: Callable[..., Any] | None = None, border_color: str | None = None,
) -> ft.Container:
    # 表面与交互分离：普通卡片直接返回，点击卡片通过宿主的共享按压反馈包装。
    surface = ft.Container(
        content=content, padding=padding, height=height, border_radius=radius,
        bgcolor=ui.palette.card,
        border=ft.Border.all(1, border_color) if border_color else None,
        ink=False,
    )
    normalize_tree(ui, surface)
    return _press(ui, surface, on_click) if on_click else surface


def ui_icon_button(
    ui: Any, icon: Any, on_click: Callable[..., Any], *, color: str | None = None,
    bgcolor: str | None = None, size: int = 44, tooltip: str | None = None,
) -> ft.Container:
    surface = ft.Container(
        width=size, height=size, border_radius=14,
        bgcolor=bgcolor or ui.palette.input, alignment=ft.Alignment.CENTER,
        content=line_icon(icon, 21, color or ui.palette.text), ink=False, tooltip=tooltip,
    )
    return _press(ui, surface, on_click)


def ui_primary_button(
    ui: Any, label: str, on_click: Callable[..., Any], *, icon: Any | None = None,
    expand: bool = False, height: int = 46, danger: bool = False, disabled: bool = False,
) -> ft.Container:
    p = ui.palette
    controls: list[ft.Control] = []
    if icon is not None:
        controls.append(line_icon(icon, 19, p.on_accent))
    controls.append(ft.Text(label, color=p.on_accent, size=14, weight=ft.FontWeight.W_600))
    surface = ft.Container(
        expand=expand, height=height, border_radius=15,
        bgcolor=p.accent, opacity=0.40 if disabled else 1.0,
        alignment=ft.Alignment.CENTER,
        content=ft.Row(controls=controls, alignment=ft.MainAxisAlignment.CENTER, spacing=7),
        ink=False,
    )
    return surface if disabled else _press(ui, surface, on_click)


def ui_header(
    ui: Any, title: str, *, back: Callable[..., Any] | None = None,
    actions: list[ft.Control] | None = None, subtitle: str | None = None,
    title_control: ft.Text | None = None,
) -> ft.Container:
    p = ui.palette
    if title_control is not None:
        title_control.size = 19
        title_control.weight = ft.FontWeight.W_600
        title_control.color = p.text
    title_text = title_control or ft.Text(
        title, size=19 if back else 26, weight=ft.FontWeight.W_600,
        color=p.text, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
    )
    label = ft.Column(
        tight=True, spacing=3,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER if back else ft.CrossAxisAlignment.START,
        controls=[title_text, *([ft.Text(subtitle, size=11.5, color=p.subtext,
                                      max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)] if subtitle else [])],
    )
    right = actions or [ft.Container(width=44)]
    if back:
        controls = [
            ui_icon_button(ui, ft.Icons.ARROW_BACK_IOS_NEW_ROUNDED, back, tooltip="返回"),
            ft.Container(content=label, expand=True, alignment=ft.Alignment.CENTER),
            ft.Row(controls=right, spacing=8),
        ]
    else:
        controls = [ft.Container(content=label, expand=True), ft.Row(controls=right, spacing=8)]
    return ft.Container(
        padding=ft.Padding(20, 15 if not back else 10, 20, 14 if not back else 10),
        content=ft.Row(controls=controls, spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
    )


def _message_preview(item: dict[str, Any]) -> str:
    for key in ("last_msg", "last_message", "latest_message", "last_message_text"):
        value = item.get(key)
        if isinstance(value, dict):
            kind = str(value.get("type") or "text")
            if kind == "image":
                return "[图片]"
            if kind == "recalled":
                return "消息已撤回"
            if kind == "share":
                return "[分享]"
            value = value.get("msg") or value.get("content") or value.get("text")
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())
    return ""


def new_contact_card(ui: Any, item: dict[str, Any], is_group: bool, *, flight_id: str = "") -> ft.Container:
    # 联系人预览与未读数来自宿主数据，点击仍调用共享聊天入口。
    p = ui.palette
    name = str(item.get("name") or "群聊") if is_group else ui._chat_display_name(item)
    preview = _message_preview(item)
    if not preview:
        preview = (f"{int(item.get('member_count') or len(item.get('members', [])))} 位成员"
                   if is_group else "暂无消息")
    unread = int(item.get("unread_count") or 0)
    mention = int(item.get("mention_count") or 0)
    trailing: list[ft.Control] = []
    if unread or mention:
        badge = f"@ {mention}" if mention else str(min(unread, 99))
        trailing.append(ft.Container(
            height=20, padding=ft.Padding(7, 2, 7, 2), border_radius=12,
            bgcolor=p.accent, alignment=ft.Alignment.CENTER,
            content=ft.Text(badge, size=10.5, color=p.on_accent, weight=ft.FontWeight.W_600),
        ))
    avatar, open_contact = contact_avatar_action(ui,
        ui.avatar(name, str(item.get("avatar") or ""), radius=23, is_group=is_group), item, is_group, flight_id)
    content = ft.Row(
        spacing=12,
        controls=[
            avatar,
            ft.Container(expand=True, content=ft.Column(tight=True, spacing=5, controls=[
                ft.Text(name, size=15, color=p.text, weight=ft.FontWeight.W_600,
                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ft.Text(preview, size=12, color=p.subtext, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS),
            ])),
            *trailing,
        ],
    )
    surface = ft.Container(
        content=content, height=76, padding=ft.Padding(4, 12, 4, 12), border_radius=12,
        bgcolor="#00000000", ink=False,
        border=ft.Border(bottom=ft.BorderSide(0.7, p.border)),
    )
    return _press(ui, surface, open_contact)


def new_mine_menu(
    ui: Any, title: str, subtitle: str, icon: Any, on_click: Callable[..., Any],
) -> ft.Container:
    if not allowed(ui, MENU_FEATURES.get(title, "")):
        return ft.Container(visible=False)
    p = ui.palette
    surface = ft.Container(
        height=62, padding=ft.Padding(18, 8, 16, 8), bgcolor="#00000000", ink=False,
        content=ft.Row(spacing=13, controls=[
            line_icon(icon, 21, p.text),
            ft.Text(title, size=14.5, color=p.text, weight=ft.FontWeight.W_500, expand=True),
            line_icon(ft.Icons.CHEVRON_RIGHT_ROUNDED, 17, p.subtext),
        ]),
    )
    return _press(ui, surface, on_click)


def _group(ui: Any, rows: list[ft.Control]) -> ft.Container:
    controls: list[ft.Control] = []
    for index, row in enumerate(row for row in rows if row.visible is not False):
        if index:
            controls.append(ft.Container(
                margin=ft.Margin(18, 0, 18, 0), height=0.7, bgcolor=ui.palette.border,
            ))
        controls.append(row)
    return ft.Container(
        bgcolor=ui.palette.card, border_radius=20,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=ft.Column(tight=True, spacing=0, controls=controls),
    )


def new_mine_page(ui: Any, version: str = "") -> ft.Control:
    # 复用宿主菜单及账号展示引用，依据功能开关决定可见入口。
    p = ui.palette
    version = version or str(getattr(ui, "app_version", ""))
    profile = modern_card(ui, ft.Row(spacing=14, controls=[
        ui.avatar(ui.session.get("nickname") or ui.phone, ui.session.get("avatar") or "", radius=32),
        ft.Container(expand=True, content=ft.Column(tight=True, spacing=5, controls=[
            ui.plus_name_row(ft.Text(ui.session.get("nickname") or ui.phone, size=18,
                    weight=ft.FontWeight.W_600, color=p.text,
                    max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)),
            ft.Text(f"账号 {ui.phone}", size=12, color=p.subtext),
        ])),
    ]), padding=20, radius=20, height=106)
    # _refresh_mine_profile relies on the row/avatar/name positions above.
    profile.visible = allowed(ui, "account")
    ui._mine_profile_card = profile
    menus = [
        new_mine_menu(ui, "账号", "", ft.Icons.ACCOUNT_CIRCLE_OUTLINED, lambda _: ui.open_account_page()),
        new_mine_menu(ui, "外观", "", ft.Icons.PALETTE_OUTLINED, lambda _: ui.open_appearance_page()),
        new_mine_menu(ui, "搜索偏好", "", ft.Icons.SEARCH_ROUNDED, lambda _: ui.open_search_preferences_page()),
        new_mine_menu(ui, "功能管理", "", ft.Icons.APPS_ROUNDED, ui.open_functions_page),
        new_mine_menu(ui, "搜索记录", "", ft.Icons.HISTORY_ROUNDED, lambda _: ui.open_history_page()),
        new_mine_menu(ui, "收藏", "", ft.Icons.STAR_BORDER_ROUNDED, lambda _: ui.open_favorites_page()),
        new_mine_menu(ui, "存储清理", "", ft.Icons.CLEANING_SERVICES_OUTLINED, ui.open_storage_cleanup),
        new_mine_menu(ui, "软件更新", "", ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED,
                      lambda _: ui.page.run_task(ui.check_mobile_update, False)),
    ]
    view = ft.Container(
        expand=True, bgcolor=p.bg,
        content=ft.Column(expand=True, spacing=0, controls=[
            ui_header(ui, "我的"),
            ft.Container(expand=True,
                content=ft.ListView(expand=True, spacing=18,
                    padding=ft.Padding(20, 4, 20, ui._primary_navigation_clearance() + 20),
                    controls=[
                        profile, _group(ui, menus), *ui.edition_menu_cards(), ui.plus_menu_card(),
                        ft.Container(alignment=ft.Alignment.CENTER, padding=ft.Padding(0, 8, 0, 0),
                            content=ft.Text(f"JIMI · {version}" if version else "JIMI", size=11,
                                            color=p.subtext, text_align=ft.TextAlign.CENTER)),
                        *ui._mine_footer_links(),
                    ])),
        ]),
    )
    return (ui._float_mine_header(view, horizontal_padding=20, bottom_gap=20)
            if getattr(ui, "_header_viewport_ready", False) else view)


def new_search_box(ui: Any) -> ft.Container:
    from jimi_chat_composer import search_composer
    # 构建并登记宿主需要保留的输入引用，搜索执行仍由现有回调驱动。
    p = ui.palette
    ui.aurora_active = False
    ui.aurora_generation += 1
    ui.aurora_color_border = None
    ui.search_focus_sink = ft.TextButton("", width=1, height=1, opacity=0.0, left=-96, top=-96)
    ui.aurora_input = ft.TextField(
        value=ui.search_draft, hint_text="搜索内容，或让小基米联网思考",
        border=ft.InputBorder.NONE, height=56, border_radius=18, bgcolor="#00000000",
        color=p.text, cursor_color=p.text, hint_style=ft.TextStyle(color=p.subtext, size=13),
        content_padding=ft.Padding(0, 12, 12, 12), expand=True,
        always_call_on_tap=True, on_click=ui.activate_search_input,
        on_focus=ui.activate_search_input, on_blur=lambda _: ui.set_aurora_focus(False),
        on_tap_outside=ui.dismiss_search_input,
        on_submit=lambda _: ui.queue_search(ui.perform_normal_search),
    )
    ui.aurora_border = ft.Container(
        height=60, border_radius=18, bgcolor=p.card,
        border=ft.Border.all(1, p.border),
        animate=ft.Animation(180, ft.AnimationCurve.EASE_OUT_CUBIC),
        offset=ft.Offset(0, 0), animate_offset=ft.Animation(180, ft.AnimationCurve.EASE_OUT_CUBIC),
        padding=ft.Padding(16, 0, 2, 0),
        content=ft.Row(spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                       controls=[line_icon(ft.Icons.SEARCH_ROUNDED, 21, p.subtext),
                                 search_composer(ui, ui.aurora_input)]),
    )
    return ft.Container(
        padding=ft.Padding(20, 0, 20, 14),
        content=ft.Stack(height=64, clip_behavior=ft.ClipBehavior.NONE, controls=[
            ui.search_focus_sink,
            ft.Container(left=0, right=0, top=2, content=ui.aurora_border),
        ]),
    )


def _secondary_button(ui: Any, label: str, action: Callable[..., Any], icon: Any) -> ft.Container:
    p = ui.palette
    surface = ft.Container(
        expand=True, height=46, border_radius=15, bgcolor=p.card, ink=False,
        alignment=ft.Alignment.CENTER,
        content=ft.Row(alignment=ft.MainAxisAlignment.CENTER, spacing=7,
            controls=[line_icon(icon, 19, p.text), ft.Text(label, size=14, color=p.text, weight=ft.FontWeight.W_600)]),
    )
    result = _press(ui, surface, action)
    result.visible = allowed(ui, "ai_search") if label == "基米思考" else True
    return result


def new_search_page(ui: Any) -> ft.Control:
    # 组合搜索框、公告与结果容器；复用宿主结果区域以便异步查询只更新当前页面。
    p = ui.palette
    ui._primary_search_viewport = None
    ui.ai_context = []
    ui.current_ai_record = None
    ui.announcement_text = ft.Text(
        ui._announcement_display_text(), size=13, color=p.subtext,
        selectable=False, no_wrap=False,
    )
    announcement = modern_card(ui, ft.Column(tight=True, spacing=12, controls=[
        ft.Row(spacing=8, controls=[
            line_icon(ft.Icons.CAMPAIGN_OUTLINED, 20, p.text),
            ft.Text("公告", size=14, weight=ft.FontWeight.W_600, color=p.text),
        ]),
        ft.SelectionArea(content=ui.announcement_text),
    ]), padding=18, radius=20)
    announcement.visible = allowed(ui, "announcement")
    ui._search_home_list = ft.ListView(expand=True, spacing=12,
                                       padding=ft.Padding(20, 4, 20, ui._primary_navigation_clearance() + 18),
                                       controls=[announcement, ui._functions.panel(padding=18, radius=20)])
    ui.search_result_host = ft.Container(
        expand=True, alignment=ft.Alignment.TOP_CENTER,
        content=ui._search_home_list,
    )
    view = ft.Container(
        expand=True, bgcolor=p.bg,
        content=ft.Column(expand=True, spacing=0, controls=[
            ft.Container(height=0) if getattr(ui, "oxygen_active", False) and allowed(ui, "oxygen_assistant") and allowed(ui, "ai_search") else ui_header(ui, "搜索"), new_search_box(ui),
            ft.Container(padding=ft.Padding(20, 0, 20, 20), content=ft.Row(spacing=10, controls=[
                ui_primary_button(ui, "搜索", lambda _: ui.queue_search(ui.perform_normal_search),
                                  icon=ft.Icons.SEARCH_ROUNDED, expand=True) if allowed(ui, "local_search") else ft.Container(visible=False),
                _secondary_button(ui, "基米思考", lambda _: ui.queue_search(ui.perform_ai_search),
                                  ft.Icons.AUTO_AWESOME_ROUNDED),
            ])),
            ui.search_result_host,
        ]),
    )
    return (ui._float_search_header(view, list(view.content.controls[:-1]), horizontal_padding=20)
            if getattr(ui, "_header_viewport_ready", False) else view)


def ui_version_selector(ui: Any) -> ft.Container:
    """Shared video-derived anchored menu across all three presentations."""
    from jimi_ui_picker import ui_version_selector as picker
    return picker(ui)


def new_appearance_page(ui: Any, *, replace: bool = False) -> None:
    # 外观页面只调用宿主的持久化设置入口，重建时沿用二级路由的替换语义。
    from jimi_ui_picker import appearance_section

    p = ui.palette

    def toggle_dark(event: Any) -> None:
        next_dark = bool(event.control.value)
        if next_dark == ui.dark:
            return
        ui.change_dark_mode(next_dark)

    switch = ft.Switch(
        value=ui.dark, adaptive=True, active_color=p.on_accent, active_track_color=p.accent,
        inactive_thumb_color=p.card, inactive_track_color=p.border,
        track_outline_color="#00000000", on_change=toggle_dark,
    )
    dark_row = ft.Container(
        height=64, padding=ft.Padding(18, 8, 12, 8),
        content=ft.Row(spacing=12, controls=[
            line_icon(ft.Icons.DARK_MODE_OUTLINED, 21, p.text),
            ft.Text("深色模式", size=14.5, color=p.text, expand=True), switch,
        ]),
    )
    view = ft.Container(
        expand=True, bgcolor=p.bg,
        content=ft.Column(expand=True, spacing=0, controls=[
            ui_header(ui, "外观", back=ui.go_back),
            ft.Container(expand=True, padding=ft.Padding(20, 8, 20, 20),
                content=ft.Column(expand=True, scroll=ft.ScrollMode.AUTO, spacing=18,
                    horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                    controls=[ui_version_selector(ui), ui.app_icon_settings_card(),
                              ui._floating_shortcuts.settings_card(),
                              appearance_section(ui, dark_row, padding=0, feature="dark_mode"),
                              ui.wallpaper_settings_card()])),
        ]),
    )
    ui.show_secondary(view, origin=ft.Alignment(-0.68, 0.04), kind="appearance",
                      replace=replace, animate=not replace)


def _dark_background(color: Any) -> bool | None:
    if not isinstance(color, str) or not color.startswith("#"):
        return None
    value = color.lstrip("#")
    if len(value) == 8:
        if value[:2] == "00":
            return None
        value = value[2:]
    if len(value) != 6:
        return None
    try:
        channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    except ValueError:
        return None
    return sum(channel * weight for channel, weight in zip(channels, (0.2126, 0.7152, 0.0722))) < 0.48


def _chromatic_color(color: Any) -> bool:
    if not isinstance(color, str) or not color.startswith("#"):
        return False
    value = color.lstrip("#")
    if len(value) == 8:
        value = value[2:]
    if len(value) != 6:
        return False
    try:
        channels = [int(value[i:i + 2], 16) for i in (0, 2, 4)]
    except ValueError:
        return False
    return max(channels) - min(channels) > 20


def normalize_tree(ui: Any, root: ft.Control) -> ft.Control:
    # 递归只访问可视字段，跳过照片与事件；根据父背景校正对比度，输入控件保持原对象。
    """Normalize existing business-page visuals without changing their data/actions.

    Images, message values, phone values, keys, handlers and controller members
    remain untouched. Known static native icons become matching line artwork.
    """
    p = ui.palette
    visited: set[int] = set()

    def walk(control: Any, background: Any = None) -> Any:
        if not isinstance(control, ft.BaseControl) or id(control) in visited:
            return control
        visited.add(id(control))
        # Uploaded photographs and generated line artwork retain their source.
        if isinstance(control, ft.Image):
            return control
        current_bg = getattr(control, "bgcolor", None)
        # Thin translucent surfaces inherit the enclosing canvas's contrast;
        # treating a 14% white avatar as opaque white makes its label disappear.
        translucent = (isinstance(current_bg, str) and current_bg.startswith("#")
                       and len(current_bg) == 9 and int(current_bg[1:3], 16) < 128)
        if current_bg and not translucent:
            background = current_bg
        # 简约主题会在复用业务页面时统一去掉容器的渐变和阴影。若自定义卡片单独构建正常、
        # 进入二级页后装饰却消失，先检查 show_secondary 是否经过了这里，再决定例外范围。
        if isinstance(control, ft.Container):
            control.gradient = None
            control.shadow = None
            if _chromatic_color(control.bgcolor):
                control.bgcolor = p.input
                background = p.input
        light_text = _dark_background(background)
        foreground = "#F3F1ED" if light_text else "#242422" if light_text is False else p.text
        if isinstance(control, ft.Icon):
            # 替换图标时保留占位尺寸、可见性和提示文本。需要在点击后切换图标的控件还应检查
            # 更新代码是否继续持有旧 ft.Icon，避免只替换首帧、后续图形不再响应。
            replacement = line_icon(control.icon, control.size or 22, foreground)
            for name in ("opacity", "visible", "tooltip", "width", "height", "expand"):
                value = getattr(control, name, None)
                if value is not None:
                    setattr(replacement, name, value)
            return replacement
        if isinstance(control, ft.Text):
            if control.color != "#3478C8":
                if control.color == "#FFFFFF":
                    control.color = foreground
                elif control.color is None or _chromatic_color(control.color):
                    control.color = p.text
            if control.weight in (ft.FontWeight.W_700, ft.FontWeight.W_800, ft.FontWeight.W_900):
                control.weight = ft.FontWeight.W_600
            if control.size and control.size > 27:
                control.size = 26
        if isinstance(control, ft.TextField):
            control.color = p.text
            control.cursor_color = p.text
            control.border_color = p.border
            control.focused_border_color = p.text
            control.focused_border_width = 1
        if isinstance(control, ft.IconButton):
            control.color = p.text
            control.highlight_color = ft.Colors.with_opacity(0.06, p.text)
        if isinstance(control, ft.Switch):
            control.adaptive = True
            control.active_color = p.on_accent
            control.active_track_color = p.accent
            control.inactive_thumb_color = p.card
            control.inactive_track_color = p.border
            control.track_outline_color = "#00000000"
            control.track_outline_width = 0
        if not is_dataclass(control):
            return control
        for field in fields(control):
            name = field.name
            if not field.init or name.startswith(("_", "on_")) or name in {"data", "key", "ref"}:
                continue
            value = getattr(control, name, None)
            if isinstance(value, ft.BaseControl):
                setattr(control, name, walk(value, background))
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    if isinstance(child, ft.BaseControl):
                        value[index] = walk(child, background)
        components = getattr(ui, "_ui_components", None)
        if components is not None:
            components.skins.reapply(control)
        return control

    return walk(root)


__all__ = [
    "apply_palette", "neutral_color_scheme", "line_icon", "modern_card", "ui_icon_button", "ui_primary_button",
    "ui_header", "new_contact_card", "new_mine_menu", "new_mine_page", "new_search_page",
    "new_search_box", "new_appearance_page", "ui_version_selector", "normalize_tree",
]
