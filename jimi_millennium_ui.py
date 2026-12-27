# 千禧年 Aero 风格的本地壁纸、矢量装饰与 Flet 视觉适配。
# 业务控件及事件继续复用；装饰角色标记避免遍历时重复包装头像或改写图片查看器。

"""Offline Y2K / Aero presentation helpers for the existing MobileUI controller.

Only visual properties and visual children are handled here.  Application
callbacks, input values, account state and media resolution stay in MobileUI.
The wallpaper is a packaged asset; all interface icons are original SVG art.
"""

from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import flet as ft

from jimi_liquid_ui import contact_avatar_action


_WALLPAPER_ASSET = "backgrounds/millennium-aero-ref-soft.png"
_CLEAR = "#00000000"
_NAVY = "#163B60"
_COBALT = "#175FCC"
_SILVER_EDGE = "#769DBC"


def apply_palette(p: Any) -> Any:
    # 一次生成千禧年完整语义配色；风格切换不在此写账号或设置。
    """Use a fixed daylight palette without changing saved appearance settings."""
    if not getattr(p, "millennium", False):
        p.legacy_accent = p.accent
    p.millennium = True
    p.modern = False
    p.bg = "#D6EEFF"
    p.card = "#DFF4FBFF"
    p.input = "#FFFDEB"
    p.text = _NAVY
    p.subtext = "#4B6D87"
    p.border = _SILVER_EDGE
    p.pressed = "#B9DEFA"
    p.active = "#A9D8F7"
    p.accent = _COBALT
    p.on_accent = "#FFFFFF"
    p.danger = "#CE443A"
    p.success = "#368442"
    return p


def aero_color_scheme(p: Any) -> ft.ColorScheme:
    """Keep generated Material accents in the same blue and silver family."""
    values = {
        name: p.text if name.startswith("on_") else p.input
        for name in ft.ColorScheme.__dataclass_fields__
    }
    for role in ("primary", "secondary", "tertiary"):
        values[role] = p.accent
        values[f"on_{role}"] = p.on_accent
    values.update(
        error=p.danger, on_error="#FFFFFF", surface=p.card,
        on_surface=p.text, on_surface_variant=p.subtext,
        outline=p.border, outline_variant="#B4CBDD",
        shadow="#123B60", scrim="#123B60", surface_tint=_CLEAR,
        inverse_surface=p.text, on_inverse_surface="#F7FCFF",
        inverse_primary="#BCE5FF",
    )
    return ft.ColorScheme(**values)


def fixed_wallpaper_path() -> str:
    # 解析随包提供的背景资源，不在布局过程中联网下载素材。
    """Return the asset's absolute path without depending on the process cwd."""
    return str(Path(__file__).resolve().parent / "assets" / _WALLPAPER_ASSET)


def _mark(control: ft.Control, role: str) -> ft.Control:
    # Do not use Control.data: it can already hold application-owned state.
    control._millennium_role = role
    return control


def wallpaper_art(ui: Any, *, chat: bool = False) -> ft.Control:
    """Reuse a softly rendered bundled image, never a per-frame screen blur.

    All retained pages share the same asset URI/decode hint. Keeping its native
    1024px width avoids upscaling a 1024px image into a larger cached texture.
    """
    return _mark(ft.Stack(fit=ft.StackFit.EXPAND, controls=[
        ft.Image(
            src=_WALLPAPER_ASSET, fit=ft.BoxFit.COVER, cache_width=1024,
            gapless_playback=True, exclude_from_semantics=True,
            error_content=ft.Container(bgcolor=ui.palette.bg),
        ),
        ft.Container(
            bgcolor="#29F4FBFF" if chat else "#1AF4FBFF",
            ignore_interactions=True,
        ),
    ]), "wallpaper")


def _gradient(colors: list[str], stops: list[float] | None = None) -> ft.LinearGradient:
    return ft.LinearGradient(
        begin=ft.Alignment.TOP_CENTER, end=ft.Alignment.BOTTOM_CENTER,
        colors=colors, stops=stops,
    )


def _chrome_gradient() -> ft.LinearGradient:
    return _gradient(
        ["#F2FFFFFF", "#DCF4FAFF", "#CADCECF5", "#EAF4FBFF"],
        [0.0, 0.43, 0.48, 1.0],
    )


def _ice_gradient() -> ft.LinearGradient:
    return _gradient(
        ["#FFFFFF", "#D9F3FF", "#99CCF3", "#CBEAFF"],
        [0.0, 0.43, 0.48, 1.0],
    )


def _cobalt_gradient() -> ft.LinearGradient:
    return _gradient(
        ["#87B9FF", "#317DE8", "#1255C0", "#2878E6"],
        [0.0, 0.16, 0.55, 1.0],
    )


def _bevel(edge: str = _SILVER_EDGE) -> ft.Border:
    return ft.Border(
        top=ft.BorderSide(1.2, "#FAFFFFFF"),
        left=ft.BorderSide(1.1, "#ECFFFFFF"),
        bottom=ft.BorderSide(1.2, edge),
        right=ft.BorderSide(1.1, edge),
    )


def _surface_shadow(blur: float = 9) -> ft.BoxShadow:
    return ft.BoxShadow(
        color="#30194468", blur_radius=blur, spread_radius=-2,
        offset=ft.Offset(0, 3),
    )


# A shared 32px sculpted grid. These shapes are authored here, rather than
# tracing operating-system screenshots, brand marks or raster icon packs.
_ICON_SHAPES = {
    "chat": '<path d="M7 4h16a5 5 0 0 1 5 5v10a5 5 0 0 1-5 5H13l-7 5v-7a5 5 0 0 1-3-4V9a5 5 0 0 1 4-5Z" fill="url(#blue)" stroke="#26649D"/><path d="M7 6h16a3 3 0 0 1 3 3v4H5V9a3 3 0 0 1 2-3Z" fill="#FFFFFF" opacity=".48"/><path d="M9 15h13M9 19h9" stroke="#F4FCFF" stroke-width="2.1" stroke-linecap="round"/>',
    "search": '<path d="m21 20 8 8-3 3-8-8Z" fill="url(#silver)" stroke="#6E8CA6"/><circle cx="13" cy="13" r="10" fill="url(#blue)" stroke="#286399"/><circle cx="13" cy="13" r="7" fill="url(#glass)" stroke="#F5FFFF" stroke-width="1.4"/><path d="M8 12a5 5 0 0 1 7-4" fill="none" stroke="#FFFFFF" stroke-width="2.1" stroke-linecap="round"/>',
    "user": '<path d="M5 27v-3c0-6 4-9 11-9s11 3 11 9v3Z" fill="url(#blue)" stroke="#316CA1"/><path d="M7 23c2-5 16-5 18 0" fill="none" stroke="#C8F4FF" stroke-width="2"/><circle cx="16" cy="10" r="7" fill="url(#silver)" stroke="#809CB4"/><path d="M12 7c1-2 4-3 6-2" fill="none" stroke="#FFFFFF" stroke-width="2" stroke-linecap="round"/>',
    "group": '<path d="M2 26v-3c0-5 3-7 7-7s7 2 7 7v3Z" fill="url(#green)" stroke="#64963A"/><circle cx="9" cy="11" r="5" fill="url(#silver)" stroke="#8299AB"/><path d="M17 26v-3c0-5 3-7 7-7s6 2 6 7v3Z" fill="url(#blue)" stroke="#356B9B"/><circle cx="24" cy="11" r="5" fill="url(#silver)" stroke="#8299AB"/><path d="M9 29v-5c0-5 3-8 7-8s7 3 7 8v5Z" fill="url(#blue)" stroke="#356B9B"/><circle cx="16" cy="9" r="6" fill="url(#silver)" stroke="#8299AB"/>',
    "user_add": '<path d="M3 28v-5c0-5 3-8 9-8s9 3 9 8v5Z" fill="url(#blue)" stroke="#356B9B"/><circle cx="12" cy="9" r="6" fill="url(#silver)" stroke="#8299AB"/><circle cx="24" cy="23" r="7" fill="url(#green)" stroke="#578C32"/><path d="M24 19v8M20 23h8" stroke="#FFFFFF" stroke-width="2.2" stroke-linecap="round"/>',
    "group_add": '<circle cx="9" cy="10" r="5" fill="url(#silver)" stroke="#8299AB"/><circle cx="19" cy="8" r="5" fill="url(#silver)" stroke="#8299AB"/><path d="M2 28v-6c0-5 4-7 9-7s9 2 9 7v6Z" fill="url(#blue)" stroke="#356B9B"/><circle cx="24" cy="23" r="7" fill="url(#green)" stroke="#578C32"/><path d="M24 19v8M20 23h8" stroke="#FFFFFF" stroke-width="2.2" stroke-linecap="round"/>',
    "user_remove": '<path d="M3 28v-5c0-5 3-8 9-8s9 3 9 8v5Z" fill="url(#blue)" stroke="#356B9B"/><circle cx="12" cy="9" r="6" fill="url(#silver)" stroke="#8299AB"/><circle cx="24" cy="23" r="7" fill="url(#red)" stroke="#A9453D"/><path d="M20 23h8" stroke="#FFFFFF" stroke-width="2.2" stroke-linecap="round"/>',
    "back": '<path d="m19 3 5 5-8 8 8 8-5 5L5 16Z" fill="url(#blue)" stroke="#326A9D"/><path d="m18 6 3 2-9 8H8Z" fill="#FFFFFF" opacity=".53"/>',
    "chevron": '<path d="m12 4-4 4 8 8-8 8 4 4 13-12Z" fill="url(#silver)" stroke="#6F96B8"/><path d="m12 6-2 2 9 8h3Z" fill="#FFFFFF" opacity=".72"/>',
    "plus": '<circle cx="16" cy="16" r="13" fill="url(#green)" stroke="#568C34"/><path d="M16 8v16M8 16h16" stroke="#FFFFFF" stroke-width="3" stroke-linecap="round"/><path d="M6 12a11 11 0 0 1 20 0" fill="#FFFFFF" opacity=".36"/>',
    "close": '<rect x="3" y="3" width="26" height="26" rx="6" fill="url(#red)" stroke="#AE463F"/><path d="M6 6h20v8H6Z" fill="#FFFFFF" opacity=".25"/><path d="m10 10 12 12m0-12L10 22" stroke="#FFFFFF" stroke-width="2.7" stroke-linecap="round"/>',
    "check": '<path d="m3 17 7 10L29 8l-5-5-14 15-3-5Z" fill="url(#green)" stroke="#578C32"/><path d="m6 17 4 5L25 6" fill="none" stroke="#E6FFC7" stroke-width="1.8"/>',
    "check_circle": '<circle cx="16" cy="16" r="13" fill="url(#blue)" stroke="#316A9B"/><path d="M5 12a12 12 0 0 1 22 0" fill="#FFFFFF" opacity=".4"/><path d="m9 16 5 5 9-11" fill="none" stroke="#FFFFFF" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>',
    "circle": '<circle cx="16" cy="16" r="12" fill="url(#silver)" stroke="#789BB7"/><circle cx="16" cy="16" r="7" fill="url(#glass)" stroke="#FFFFFF"/>',
    "palette": '<path d="M17 3C8 3 2 9 2 17c0 8 7 13 15 12 5-1 7-5 3-7-3-1-2-4 2-4h4c5 0 6-5 3-9-3-4-7-6-12-6Z" fill="url(#silver)" stroke="#7B9DB8"/><circle cx="9" cy="12" r="3" fill="url(#blue)"/><circle cx="16" cy="8" r="3" fill="url(#green)"/><circle cx="24" cy="11" r="3" fill="url(#amber)"/><circle cx="8" cy="21" r="3" fill="url(#red)"/>',
    "history": '<circle cx="16" cy="16" r="13" fill="url(#blue)" stroke="#316A9B"/><circle cx="16" cy="16" r="10" fill="url(#silver)" stroke="#B8E6FF"/><path d="M16 8v8l6 4" fill="none" stroke="#35668C" stroke-width="2.3" stroke-linecap="round"/><path d="M10 8a10 10 0 0 1 14 0" fill="none" stroke="#FFFFFF" stroke-width="1.8"/><circle cx="16" cy="16" r="1.6" fill="#456C87"/>',
    "star": '<path d="m16 2 4.5 8.5 9.5 1.7-6.8 7.1 1.2 9.5L16 24.5l-8.4 4.3 1.2-9.5L2 12.2l9.5-1.7Z" fill="url(#amber)" stroke="#B88C29"/><path d="m16 5 3.6 7 7.6 1.3H16l-5 5 1.7-6Z" fill="#FFFEE7" opacity=".7"/>',
    "update": '<rect x="3" y="4" width="26" height="19" rx="3" fill="url(#silver)" stroke="#7996AD"/><rect x="5" y="6" width="22" height="14" rx="1" fill="url(#glass)"/><path d="M12 23v5H7v2h18v-2h-5v-5" fill="url(#silver)" stroke="#7996AD"/><path d="M16 5 9 13h4v8h6v-8h4Z" fill="url(#green)" stroke="#669A3D"/>',
    "image": '<rect x="3" y="3" width="26" height="26" rx="3" fill="url(#silver)" stroke="#829AB0"/><rect x="6" y="6" width="20" height="20" fill="url(#glass)"/><circle cx="20" cy="11" r="3" fill="url(#amber)"/><path d="m6 25 7-11 6 7 4-5 3 9Z" fill="url(#green)" stroke="#74A554"/>',
    "send": '<path d="M3 6 29 15 10 20Z" fill="url(#silver)" stroke="#6F97B7"/><path d="M10 20 29 15 16 29Z" fill="url(#blue)" stroke="#316A9B"/><path d="M3 6 14 16l15-1" fill="none" stroke="#FFFFFF" stroke-width="1.5"/>',
    "share": '<path d="m9 16 14-8M9 16l14 8" stroke="#7D9BB3" stroke-width="4"/><circle cx="7" cy="16" r="5" fill="url(#blue)" stroke="#316A9B"/><circle cx="25" cy="7" r="5" fill="url(#green)" stroke="#6F9C42"/><circle cx="25" cy="25" r="5" fill="url(#blue)" stroke="#316A9B"/>',
    "link": '<path d="m12 17-3 3a4 4 0 0 0 6 6l6-6a4 4 0 0 0-2-7" fill="none" stroke="#558FBF" stroke-width="5.5"/><path d="m20 15 3-3a4 4 0 0 0-6-6l-6 6a4 4 0 0 0 2 7" fill="none" stroke="#79C6ED" stroke-width="5.5"/><path d="m12 17 8-8M10 23l7-7" stroke="#E9FBFF" stroke-width="1.3" stroke-linecap="round"/>',
    "moon": '<path d="M23 23A12 12 0 0 1 11 4 13 13 0 1 0 28 20Z" fill="url(#amber)" stroke="#B79036"/><path d="m24 3 1.5 3 3.5 1-3.5 1-1.5 3-1.5-3-3.5-1 3.5-1Z" fill="url(#silver)" stroke="#98B2C5"/>',
    "sun": '<path d="M16 1v4m0 22v4M1 16h4m22 0h4M5 5l3 3m16 16 3 3M5 27l3-3M24 8l3-3" stroke="#D6A93B" stroke-width="2.5" stroke-linecap="round"/><circle cx="16" cy="16" r="9" fill="url(#amber)" stroke="#B79036"/><path d="M9 13a8 8 0 0 1 14 0" fill="#FFFFFF" opacity=".5"/>',
    "spark": '<path d="m16 2 4 10 10 4-10 4-4 10-4-10-10-4 10-4Z" fill="url(#blue)" stroke="#3B78AE"/><path d="m16 5 2.5 9L27 16H16Z" fill="#FFFFFF" opacity=".68"/>',
    "announcement": '<path d="M12 11 28 5v20l-16-6Z" fill="url(#silver)" stroke="#7F9CB3"/><rect x="3" y="10" width="10" height="10" rx="2" fill="url(#blue)" stroke="#316A9B"/><path d="m7 20 3 10h6l-4-10" fill="url(#blue)" stroke="#316A9B"/><path d="M15 12 25 8v6H15Z" fill="#FFFFFF" opacity=".58"/>',
    "lock": '<path d="M9 14V9a7 7 0 0 1 14 0v5" fill="none" stroke="#7F97AA" stroke-width="5"/><path d="M9 14V9a7 7 0 0 1 14 0" fill="none" stroke="#EEF8FF" stroke-width="2"/><rect x="5" y="13" width="22" height="17" rx="3" fill="url(#amber)" stroke="#AD852C"/><path d="M7 15h18v5H7Z" fill="#FFFFFF" opacity=".45"/><path d="M16 21v5" stroke="#8B6C32" stroke-width="2.8" stroke-linecap="round"/>',
    "phone": '<rect x="8" y="2" width="16" height="28" rx="4" fill="url(#silver)" stroke="#7A94AA"/><rect x="10" y="6" width="12" height="17" rx="1" fill="url(#glass)"/><path d="M13 4h6" stroke="#759BB7" stroke-width="1.5" stroke-linecap="round"/><circle cx="16" cy="26" r="1.8" fill="url(#blue)"/>',
    "edit": '<path d="m4 28 2-9L22 3l7 7-16 16Z" fill="url(#amber)" stroke="#B28B36"/><path d="m6 19 7 7-9 2Z" fill="url(#silver)" stroke="#819AAF"/><path d="m20 5 7 7" stroke="#D9F3FF" stroke-width="3"/><path d="m9 19 13-13" stroke="#FFFAD7" stroke-width="2"/>',
    "delete": '<path d="M6 9h20l-2 21H8Z" fill="url(#silver)" stroke="#7997AF"/><path d="M3 7h26v4H3Z" fill="url(#blue)" stroke="#316A9B"/><path d="M11 7V3h10v4" fill="none" stroke="#7997AF" stroke-width="2"/><path d="M12 15v11m8-11v11" stroke="#8DB5D1" stroke-width="2" stroke-linecap="round"/>',
    "download": '<path d="M5 22v7h22v-7h-4v3H9v-3Z" fill="url(#silver)" stroke="#7997AF"/><path d="M12 3h8v12h7L16 25 5 15h7Z" fill="url(#green)" stroke="#69963E"/><path d="M14 5h4v12h5" fill="none" stroke="#EEFFD9" stroke-width="1.5"/>',
    "logout": '<path d="M5 3h16v26H5Z" fill="url(#silver)" stroke="#7997AF"/><path d="M7 5h12v22H7Z" fill="url(#glass)"/><path d="M13 12h10V7l8 9-8 9v-5H13Z" fill="url(#blue)" stroke="#316A9B"/>',
    "refresh": '<path d="M27 11a12 12 0 0 0-21-2L2 6v12h12l-4-4a7 7 0 0 1 12-1Z" fill="url(#blue)" stroke="#316A9B"/><path d="M5 21a12 12 0 0 0 21 2l4 3V14H18l4 4a7 7 0 0 1-12 1Z" fill="url(#green)" stroke="#69963E"/>',
    "at": '<circle cx="16" cy="16" r="13" fill="url(#glass)" stroke="#7BABC9"/><path d="M21 10v11c4 1 6-2 5-6-1-8-12-11-18-5-8 8 1 21 11 15M21 15c0-8-11-6-11 1s11 7 11-1Z" fill="none" stroke="#2A77BC" stroke-width="2.6" stroke-linecap="round"/>',
    "dock": '<rect x="2" y="7" width="28" height="20" rx="4" fill="url(#silver)" stroke="#7997AF"/><rect x="5" y="10" width="6" height="14" rx="2" fill="url(#blue)"/><rect x="13" y="10" width="6" height="14" rx="2" fill="url(#green)"/><rect x="21" y="10" width="6" height="14" rx="2" fill="url(#glass)" stroke="#91BCD8"/>',
    "more": '<rect x="2" y="6" width="28" height="20" rx="5" fill="url(#silver)" stroke="#789BB6"/><circle cx="8" cy="16" r="2.2" fill="url(#blue)"/><circle cx="16" cy="16" r="2.2" fill="url(#blue)"/><circle cx="24" cy="16" r="2.2" fill="url(#blue)"/>',
}


_ICON_NAMES = {
    "chat": ("CHAT_BUBBLE_OUTLINE_ROUNDED", "CHAT_BUBBLE_OUTLINED", "CHAT_OUTLINED", "MESSAGE_OUTLINED"),
    "search": ("SEARCH_ROUNDED", "SEARCH", "PERSON_SEARCH_ROUNDED", "SEARCH_OFF_ROUNDED"),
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
    "more": ("MORE_HORIZ_ROUNDED", "MORE_HORIZ", "MORE_VERT_ROUNDED", "MORE_VERT", "SETTINGS_OUTLINED"),
}
_ICON_LOOKUP: dict[Any, str] = {}
for _kind, _names in _ICON_NAMES.items():
    for _name in _names:
        _ICON_LOOKUP[_name] = _kind
        _value = getattr(ft.Icons, _name, None)
        if _value is not None:
            _ICON_LOOKUP[_value] = _kind


def _svg_defs(color: str | None) -> str:
    blue = ("#C0F4FF", "#53B4ED", "#216DBF")
    if color == "#FFFFFF":
        blue = ("#FFFFFF", "#DCF3FF", "#9AC5EC")
    elif color in ("#4B6D87", "#769DBC"):
        blue = ("#E3F5FF", "#9ABFD8", "#557F9F")
    elif color == "#CE443A":
        blue = ("#FFD7C6", "#F79176", "#CB5143")
    gradients = {
        "blue": blue,
        "silver": ("#FFFFFF", "#E1EDF6", "#A8C2D7"),
        "glass": ("#F9FFFF", "#B7EAFC", "#77BADD"),
        "green": ("#F0FFCA", "#A1DD62", "#5F9F32"),
        "amber": ("#FFFFD1", "#F4D773", "#CFA947"),
        "red": ("#FFE4D1", "#F59B86", "#CF5147"),
    }
    return "<defs>" + "".join(
        f'<linearGradient id="{name}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{colors[0]}"/>'
        f'<stop offset=".48" stop-color="{colors[1]}"/>'
        f'<stop offset="1" stop-color="{colors[2]}"/></linearGradient>'
        for name, colors in gradients.items()
    ) + "</defs>"


@lru_cache(maxsize=128)
def _glossy_icon_source(kind: str, color: str | None) -> str:
    # 大部分颜色共用同一原有色板；有限缓存不保留页面、动画或宿主引用。
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32">'
        + _svg_defs(color)
        + '<ellipse cx="16" cy="29" rx="12" ry="1.8" fill="#5584A3" opacity=".16"/>'
        + '<g stroke-linejoin="round" stroke-linecap="round">'
        + _ICON_SHAPES[kind] + "</g></svg>"
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def glossy_icon(data: Any, size: float = 22, color: str | None = None) -> ft.Control:
    # 生成本地矢量高光图标；装饰图形与业务点击回调由外层控件分开持有。
    """Create polished vector artwork, retaining native unrecognised symbols."""
    name = getattr(data, "name", data)
    kind = _ICON_LOOKUP.get(data) or _ICON_LOOKUP.get(name)
    if kind is None and isinstance(name, str):
        kind = name.lower() if name.lower() in _ICON_SHAPES else _ICON_LOOKUP.get(name.upper())
    if kind is None:
        return ft.Icon(data, size=size, color=color or _COBALT)
    # 图标绘制采用有限几种配色，白色标题栏图标和危险操作有各自的分支。
    # 给业务按钮传入任意颜色不一定直接变成填色，要对照 _glossy_icon_source 的处理。
    palette = ("#FFFFFF" if color == "#FFFFFF" else "#4B6D87" if color in ("#4B6D87", "#769DBC")
               else "#CE443A" if color == "#CE443A" else None)
    return _mark(ft.Image(
        src=_glossy_icon_source(kind, palette),
        width=size, height=size, fit=ft.BoxFit.CONTAIN,
        gapless_playback=True, exclude_from_semantics=True,
    ), "icon")


def portrait_avatar(ui: Any, avatar: ft.Control) -> ft.Control:
    # 给现有头像增加装饰边框并标记角色，保留原始头像内容及其图片加载行为。
    """Frame an existing resolved portrait or initial on a silver square mount."""
    if not isinstance(avatar, ft.CircleAvatar):
        return avatar
    diameter = float(avatar.radius or 24) * 2
    source = avatar.foreground_image_src or avatar.background_image_src
    visual = (ft.Image(src=source, fit=ft.BoxFit.COVER, gapless_playback=True)
              if source else avatar.content)
    if isinstance(visual, ft.Icon):
        visual = glossy_icon(visual.icon, visual.size or diameter * 0.6)
    if isinstance(visual, ft.Text):
        visual.color = ui.palette.accent
    inset = ft.Container(
        expand=True, alignment=ft.Alignment.CENTER, bgcolor="#EFF8FE",
        border_radius=3, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=visual,
    )
    frame = ft.Container(
        width=diameter, height=diameter, padding=3, border_radius=5,
        # Rounded portrait mounts need a uniform border in Flutter; the chrome
        # gradient already supplies the bright top/darker bottom bevel.
        gradient=_chrome_gradient(), border=ft.Border.all(1.1, "#6D96B6"),
        shadow=ft.BoxShadow(color="#201A4667", blur_radius=3, offset=ft.Offset(0, 1)),
        content=inset,
    )
    for name in ("opacity", "visible", "tooltip", "key", "data", "ref"):
        value = getattr(avatar, name, None)
        if value is not None:
            setattr(frame, name, value)
    return _mark(frame, "portrait")


def _press(ui: Any, surface: ft.Container, callback: Callable[..., Any]) -> ft.Container:
    return ui._press_feedback(surface, callback)


def aero_card(
    ui: Any, content: ft.Control, *, padding: int | ft.Padding = 16,
    radius: int = 18, height: int | None = None,
    on_click: Callable[..., Any] | None = None, border_color: str | None = None,
) -> ft.Container:
    # Keep the original content directly on the card: the profile refresh code
    # updates its Row positions in place.
    # 卡片表面提供渐变、边缘和阴影，点击动画仍由共享宿主负责。
    surface = ft.Container(
        content=content, padding=padding, height=height,
        border_radius=min(radius, 10), bgcolor=ui.palette.card,
        gradient=_chrome_gradient(), border=_bevel(border_color or ui.palette.border),
        shadow=_surface_shadow(), ink=False,
    )
    _mark(surface, "card")
    normalize_tree(ui, surface)
    return _press(ui, surface, on_click) if on_click else surface


def _soft_list_card(ui: Any, card: ft.Control) -> ft.Control:
    """Match the appearance selector, only on explicitly selected list cards."""
    surface = card
    if isinstance(card, ft.Container) and isinstance(card.content, ft.GestureDetector):
        surface = card.content.content
    if isinstance(surface, ft.Container) and getattr(surface, "_millennium_role", None) == "card":
        # Keep the press wrapper, contents, heights and callbacks intact.
        surface.bgcolor = ui.palette.card
        surface.border_radius = 18
        surface.gradient = surface.border = surface.shadow = None
    return card


def ui_icon_button(
    ui: Any, icon: Any, on_click: Callable[..., Any], *, color: str | None = None,
    bgcolor: str | None = None, size: int = 44, tooltip: str | None = None,
) -> ft.Container:
    # The back action must paint on the first secondary-page frame. Native
    # Flet SVG loading can lag that frame even when identical artwork is warm.
    artwork = (_mark(ft.Icon(ft.Icons.ARROW_BACK_ROUNDED, size=24,
                            color=color or ui.palette.text), "native-back")
               if icon == "back" else glossy_icon(icon, 25, color or ui.palette.accent))
    surface = ft.Container(
        width=size, height=size, border_radius=7, bgcolor=bgcolor or "#CDE9FC",
        gradient=_ice_gradient(), border=_bevel("#6697BD"),
        alignment=ft.Alignment.CENTER, shadow=_surface_shadow(4),
        content=artwork,
        ink=False, tooltip=tooltip,
    )
    _mark(surface, "button")
    return _press(ui, surface, on_click)


def ui_primary_button(
    ui: Any, label: str, on_click: Callable[..., Any], *, icon: Any | None = None,
    expand: bool = False, height: int = 46, danger: bool = False, disabled: bool = False,
) -> ft.Container:
    controls: list[ft.Control] = []
    if icon is not None:
        controls.append(glossy_icon(icon, 23, ui.palette.danger if danger else ui.palette.accent))
    controls.append(ft.Text(
        label, color="#833C32" if danger else ui.palette.text,
        size=14.5, weight=ft.FontWeight.W_600,
    ))
    surface = ft.Container(
        expand=expand, height=height, border_radius=8,
        gradient=(_gradient(["#FFF6EF", "#FFE6DB", "#EFAF9F", "#FAD8C8"],
                            [0.0, 0.43, 0.48, 1.0]) if danger else _ice_gradient()),
        border=_bevel("#BB796C" if danger else "#6A9FC6"),
        shadow=_surface_shadow(5), opacity=0.42 if disabled else 1.0,
        alignment=ft.Alignment.CENTER, ink=False,
        content=ft.Row(controls=controls, alignment=ft.MainAxisAlignment.CENTER, spacing=8),
    )
    _mark(surface, "button")
    return surface if disabled else _press(ui, surface, on_click)


def ui_header(
    ui: Any, title: str, *, back: Callable[..., Any] | None = None,
    actions: list[ft.Control] | None = None, subtitle: str | None = None,
    title_control: ft.Text | None = None,
) -> ft.Container:
    title_text = title_control or ft.Text(
        title, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
    )
    title_text.size = 20 if back else 23
    title_text.weight = ft.FontWeight.W_600
    title_text.color = "#FFFFFF"
    title_text.style = ft.TextStyle(
        height=1.12, shadow=ft.BoxShadow(
            color="#74123D83", blur_radius=2, offset=ft.Offset(0, 1),
        ),
    )
    labels = ft.Column(tight=True, spacing=3, controls=[
        title_text,
        *([ft.Text(subtitle, size=11.5, color="#DBEDFF", max_lines=1,
                   overflow=ft.TextOverflow.ELLIPSIS)] if subtitle else []),
    ])
    controls: list[ft.Control] = []
    if back:
        controls.append(ui_icon_button(ui, "back", back, size=38, tooltip="返回"))
    else:
        kind = "chat" if title == "聊天" else "search" if title == "搜索" else "user"
        controls.append(glossy_icon(kind, 30, "#FFFFFF"))
    controls.extend([
        ft.Container(expand=True, content=labels),
        ft.Row(controls=actions or [], spacing=7),
    ])
    header = ft.Container(
        margin=ft.Margin(10, 7, 10, 12), padding=ft.Padding(12, 10, 10, 11),
        border_radius=ft.BorderRadius(10, 10, 7, 7),
        gradient=_cobalt_gradient(),
        border=ft.Border(top=ft.BorderSide(1, "#C1DCFF"),
                         left=ft.BorderSide(1, "#5B99F1"),
                         bottom=ft.BorderSide(2, "#174F9D"),
                         right=ft.BorderSide(1, "#1B54A5")),
        shadow=ft.BoxShadow(color="#38153777", blur_radius=7, offset=ft.Offset(0, 3)),
        content=ft.Row(controls=controls, spacing=10,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
    )
    return _mark(header, "titlebar")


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


def contact_card(ui: Any, item: dict[str, Any], is_group: bool, *, flight_id: str = "") -> ft.Container:
    # 复用联系人身份、预览与打开聊天回调；主题包装不能另建联系人状态。
    p = ui.palette
    name = str(item.get("name") or "群聊") if is_group else ui._chat_display_name(item)
    preview = _message_preview(item)
    if not preview and is_group:
        preview = f"{int(item.get('member_count') or len(item.get('members', [])))} 位成员"
    unread = int(item.get("unread_count") or 0)
    mention = int(item.get("mention_count") or 0)
    trailing: list[ft.Control] = []
    if unread or mention:
        badge_text = f"@ {mention}" if mention else str(min(unread, 99))
        badge = ft.Container(
            padding=ft.Padding(7, 2, 7, 2), height=23,
            border_radius=6, alignment=ft.Alignment.CENTER,
            gradient=(_gradient(["#FCA88F", "#D75142"]) if mention
                      else _gradient(["#67ACEF", "#2469C6"])),
            border=ft.Border.all(0.7, "#A43F36" if mention else "#2C63A4"),
            content=ft.Text(badge_text, size=11, color="#FFFFFF", weight=ft.FontWeight.W_600),
        )
        trailing.append(_mark(badge, "badge"))
    trailing.append(glossy_icon("chevron", 18, p.subtext))
    avatar = portrait_avatar(ui, ui.avatar(
        name, str(item.get("avatar") or ""), radius=25, is_group=is_group,
    ))
    avatar, open_contact = contact_avatar_action(ui, avatar, item, is_group, flight_id)
    content = ft.Row(spacing=13, controls=[
        avatar,
        ft.Container(expand=True, content=ft.Column(tight=True, spacing=6, controls=[
            ft.Text(name, size=16, color=p.text, weight=ft.FontWeight.W_600,
                    max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            ft.Text(preview, visible=bool(preview), size=12.5, color=p.subtext,
                    max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
        ])),
        ft.Row(tight=True, spacing=6, controls=trailing),
    ])
    return _soft_list_card(ui, aero_card(
        ui, content, padding=ft.Padding(13, 12, 11, 12), radius=10, height=82,
        on_click=open_contact,
    ))


def decorate_navigation(ui: Any, navigation: ft.Container) -> ft.Container:
    # 对已有导航槽位增加视觉装饰，活动页选择与手势逻辑仍由宿主驱动。
    """Restyle the existing dock, keeping its recognisers and motion objects."""
    navigation.border_radius = 10
    navigation.shadow = _surface_shadow(12)
    inner = navigation.content
    if isinstance(inner, ft.Container):
        inner.border_radius = 9
        inner.bgcolor = "#DCF1F8FD"
        inner.gradient = _chrome_gradient()
        inner.border = _bevel("#638EB1")
        inner.blur = ft.Blur(6, 6)
        _mark(inner, "navigation")
    recoil = getattr(ui, "_nav_recoil", None)
    if isinstance(recoil, ft.Container):
        recoil.border_radius = 7
        recoil.bgcolor = "#B9DCFA"
        recoil.gradient = _ice_gradient()
        recoil.border = _bevel("#6F9DC3")
        recoil.shadow = _surface_shadow(4)
        _mark(recoil, "navigation")
    # 轨道、选中底板和文字是不同层。调整它们的遮挡次序时重排同一批对象，
    # 让主程序保留的 _nav_selector 和回弹动画引用仍指向实际显示的对象。
    track = getattr(ui, "_nav_track", None)
    selector = getattr(ui, "_nav_selector", None)
    if isinstance(track, ft.Stack) and any(control is selector for control in track.controls):
        # Paint the indicator below the labels without replacing any control.
        track.controls = [selector, *[control for control in track.controls if control is not selector]]
    for visual in getattr(ui, "_nav_visuals", {}).values():
        for layer in visual[1:]:
            normalize_tree(ui, layer)
    _mark(navigation, "navigation")
    return navigation


def decorate_primary_view(ui: Any, view: ft.Control, tab: str) -> ft.Control:
    """Soften only mine list cards, keeping its footer text on the wallpaper."""
    if tab != "mine" or not isinstance(view, ft.Container):
        return view
    column = view.content
    if not isinstance(column, ft.Column) or len(column.controls) < 2:
        return view
    listing = column.controls[1]
    if not isinstance(listing, ft.ListView) or len(listing.controls) < 3:
        return view
    for card in listing.controls:
        _soft_list_card(ui, card)
    version, *links = listing.controls[-3:]
    if not isinstance(version, ft.Text) or not all(
            isinstance(link, ft.Container) and isinstance(link.content, ft.TextButton) for link in links):
        return view
    # A tiny text-only halo keeps the small blue link legible over the photo.
    for text in (version, *(link.content.content for link in links)):
        if isinstance(text, ft.Text):
            text.style = ft.TextStyle(height=1.22, shadow=[
                ft.BoxShadow(color="#D9FFFFFF", blur_radius=2, offset=ft.Offset(0, 0)),
            ])
    for link in links:
        link.bgcolor = _CLEAR
        link.gradient = link.border = link.shadow = None
        if link.content.style is not None:
            link.content.style.bgcolor = _CLEAR
    return view


def decorate_search_box(ui: Any, box: ft.Container) -> ft.Container:
    # 改造已登记的搜索外框与光晕，不替换宿主持有的输入控制器。
    """Restyle the existing search field and focus layers in place."""
    border = getattr(ui, "aurora_border", None)
    glow = getattr(ui, "aurora_color_border", None)
    field = getattr(ui, "aurora_input", None)
    if isinstance(border, ft.Container):
        border.border_radius = 8
        border.bgcolor = ui.palette.card
        border.gradient = _chrome_gradient()
        border.border = ft.Border.all(1, "#769DBC")
        border.shadow = _surface_shadow(6)
        _mark(border, "search-shell")
        if isinstance(border.content, ft.Stack):
            for inner in border.content.controls:
                if isinstance(inner, ft.Container) and inner.content is field:
                    inner.border_radius = 5
                    inner.bgcolor = ui.palette.input
                    inner.gradient = None
                    inner.border = ft.Border.all(0.8, "#E3EFF7")
                    _mark(inner, "search-inset")
    if isinstance(glow, ft.Container):
        glow.border_radius = 8
        glow.gradient = _gradient(["#8FCBFF", "#3075CB", "#559BDC"])
        glow.opacity = 0.0
        glow.animate_opacity = ft.Animation(200, ft.AnimationCurve.EASE_OUT_CUBIC)
        glow.shadow = ft.BoxShadow(
            color="#403788D2", blur_radius=12, spread_radius=0,
            offset=ft.Offset(0, 2),
        )
        _mark(glow, "search-focus")
    if isinstance(field, ft.TextField):
        field.border_radius = 5
        field.prefix_icon = _mark(ft.Container(
            width=42, height=42, alignment=ft.Alignment.CENTER,
            content=glossy_icon("search", 23),
        ), "search-symbol")
    if isinstance(box.content, ft.Stack):
        box.padding = ft.Padding(16, 2, 16, 9)
        box.content.height = 74
        for holder in box.content.controls:
            if isinstance(holder, ft.Container) and holder.content is border:
                holder.top = 6
    return box


def millennium_aura_focus(ui: Any, active: bool) -> None:
    """Fade a fixed cobalt focus rim using the existing mounted controls."""
    border = getattr(ui, "aurora_border", None)
    glow = getattr(ui, "aurora_color_border", None)
    if isinstance(border, ft.Container):
        border.border = ft.Border.all(1.3 if active else 1, "#347EC4" if active else "#769DBC")
        border.offset = ft.Offset(0, -0.012 if active else 0)
        border.shadow = (ft.BoxShadow(
            color="#353B82C9", blur_radius=13, spread_radius=-1,
            offset=ft.Offset(0, 3),
        ) if active else _surface_shadow(6))
        try:
            border.update()
        except Exception:
            # The same visual builder is used by isolated unmounted previews.
            pass
    if isinstance(glow, ft.Container):
        glow.opacity = 0.9 if active else 0.0
        try:
            glow.update()
        except Exception:
            pass


def _rgb(color: Any) -> str | None:
    if not isinstance(color, str) or not color.startswith("#"):
        return None
    value = color[1:]
    if len(value) == 8:
        value = value[2:]
    return "#" + value.upper() if len(value) == 6 else None


def _alpha(color: Any) -> int:
    if isinstance(color, str) and color.startswith("#") and len(color) == 9:
        try:
            return int(color[1:3], 16)
        except ValueError:
            pass
    return 255


# These are explicit visual slots, never dataclass-wide or state/data walks.
_SINGLE_CHILDREN = (
    "content", "leading", "trailing", "title", "subtitle", "body", "header",
    "footer", "prefix", "suffix", "label", "error", "helper", "counter",
)
_LIST_CHILDREN = ("controls", "actions", "items", "tabs", "destinations")
_ICON_SLOTS = ("icon", "selected_icon", "prefix_icon", "suffix_icon")


def normalize_tree(ui: Any, root: ft.Control) -> ft.Control:
    # 只走明确的可视属性槽位，跳过输入值、引用和业务 data；聊天气泡保留头像侧圆角及合法边框。
    """Style existing visual controls while preserving their data and handlers.

    Values, text contents, selections, scroll offsets, refs and business state
    are not traversed or rewritten. Text fields and action controls keep their
    identity. Photographs and image-viewer canvases retain their sources.
    """
    p = ui.palette
    visited: set[int] = set()
    old_cards = {"#FCFDFE", "#FFFFFF", "#F4F2EE", "#20201E", "#181C23"}
    old_inputs = {"#F7F9FC", "#ECEAE5", "#20252E", "#292927"}
    old_backgrounds = {"#F1F4F8", "#0E1116", "#141413"}

    def walk(control: Any, foreground: str | None = None) -> Any:
        if not isinstance(control, ft.BaseControl) or id(control) in visited:
            return control
        visited.add(id(control))
        if getattr(control, "data", None) == "ui-version-selector":
            return control
        # 已由 _mark 标出角色的表面按角色处理，未标记的通用容器才按原底色推断风格。
        # 新建带特殊高光的容器应先考虑标记角色，避免第二次遍历时被当成普通卡片重涂。
        role = getattr(control, "_millennium_role", None)
        if role in {"wallpaper", "portrait", "native-back"} or isinstance(control, ft.Image):
            return control
        if isinstance(control, ft.CircleAvatar):
            return portrait_avatar(ui, control)
        if role in {"titlebar", "badge"}:
            foreground = "#FFFFFF"
        elif role in {"card", "button", "navigation"}:
            foreground = p.text
        if isinstance(control, ft.Container) and not role:
            message_radius = (control.border_radius
                              if control.data == "chat-message-bubble" else None)
            bg = _rgb(control.bgcolor)
            opaque = _alpha(control.bgcolor) >= 128
            if bg in {_rgb(p.bg), *old_backgrounds}:
                control.bgcolor = _CLEAR
                control.gradient = None
            elif bg == _rgb(p.accent) and opaque:
                control.gradient = _cobalt_gradient()
                control.border = _bevel("#1956A8")
                control.shadow = _surface_shadow(5)
                if control.border_radius is not None:
                    control.border_radius = 8
                foreground = "#FFFFFF"
            elif bg in {_rgb(p.card), *old_cards}:
                control.bgcolor = p.card
                control.gradient = _chrome_gradient()
                control.border = _bevel(p.border)
                control.shadow = _surface_shadow(7)
                if control.border_radius is not None:
                    control.border_radius = 9
                foreground = p.text
            elif bg in {_rgb(p.input), *old_inputs}:
                control.bgcolor = p.input
                control.gradient = _gradient(["#FFFEEB", "#F3F8F0"])
                control.border = _bevel("#8AA5B7")
                if control.border_radius is not None:
                    control.border_radius = 7
                foreground = p.text
            elif bg == _rgb(p.accent) and not opaque and _alpha(control.bgcolor) > 0:
                control.bgcolor = "#ABD5F1"
                control.gradient = _ice_gradient()
                control.border = _bevel("#87B0CB")
                if control.border_radius is not None:
                    control.border_radius = 7
                foreground = p.text
            elif control.gradient is not None and not control.image:
                control.gradient = _ice_gradient()
                if control.border_radius is not None:
                    control.border_radius = 8
            if message_radius is not None:
                control.border_radius = message_radius
                if isinstance(control.border, ft.Border):
                    # Flutter cannot paint rounded borders whose sides have
                    # different colors. Retain the message's avatar-facing
                    # corners and chrome fill, using the bevel's outer shade
                    # for a single legal outline on this scrolling bubble.
                    edge = control.border.right
                    control.border = ft.Border(top=edge, right=edge, bottom=edge, left=edge)
        if isinstance(control, ft.Icon):
            # Controller-held/referenced icons keep their identity as well.
            if any(getattr(control, name, None) for name in
                   ("key", "ref", "on_size_change", "on_animation_end")):
                control.color = foreground or p.accent
                return control
            replacement = glossy_icon(control.icon, control.size or 22,
                                      foreground or control.color or p.accent)
            for name in ("opacity", "visible", "tooltip", "width", "height", "expand", "disabled", "data"):
                value = getattr(control, name, None)
                if value is not None:
                    setattr(replacement, name, value)
            return replacement
        if isinstance(control, ft.Text):
            color = _rgb(control.color)
            # Keep danger/success/link colours; ordinary text follows the
            # actual surface, including white text on cobalt chat bubbles.
            if foreground == "#FFFFFF":
                if color not in {_rgb(p.danger), _rgb(p.success)}:
                    control.color = "#FFFFFF" if _alpha(control.color) >= 210 else "#DCEBFF"
            elif color == "#FFFFFF" or color in {"#F3F1ED", "#F5F7FA", "#111827", "#242422"}:
                control.color = foreground or p.text
            elif control.color is None:
                control.color = foreground or p.text
            if control.style is None:
                control.style = ft.TextStyle(height=1.22)
        if isinstance(control, ft.TextField) and role != "chat-input":
            # Do not touch value, selection, event handlers or input options.
            control.color = p.text
            control.cursor_color = p.accent
            control.bgcolor = "#FFFEEF"
            control.fill_color = "#FFFEEF"
            control.border_radius = 6
            control.border_color = "#8AA8C0"
            control.focused_border_color = "#347EC4"
            control.focused_border_width = 1.4
            control.hint_style = ft.TextStyle(color=p.subtext, size=13, height=1.2)
        if isinstance(control, ft.IconButton) and role != "chat-inline-action":
            control.icon_color = p.accent
            control.highlight_color = "#33A8DBFF"
            control.hover_color = "#20A8DBFF"
            control.style = ft.ButtonStyle(
                bgcolor="#DDF3FE", color=p.accent,
                side=ft.BorderSide(0.8, "#87ADCA"),
                shape=ft.RoundedRectangleBorder(radius=7),
            )
        if isinstance(control, ft.Switch):
            control.active_color = "#F9FFFF"
            control.active_track_color = "#438BCD"
            control.inactive_thumb_color = "#FCFFFF"
            control.inactive_track_color = "#B8CBD9"
            control.track_outline_color = "#799BB5"
            control.track_outline_width = 0.8
        if isinstance(control, ft.Checkbox):
            control.active_color = p.accent
            control.check_color = "#FFFFFF"
            control.border_side = ft.BorderSide(1, "#799BB5")
        for name in _ICON_SLOTS:
            value = getattr(control, name, None)
            if isinstance(value, ft.BaseControl):
                setattr(control, name, walk(value, foreground))
            elif value is not None and not isinstance(control, (ft.Icon, ft.Image)):
                # IconData slots support Control objects in Flet 0.86.5.
                setattr(control, name, glossy_icon(value, 21, foreground or p.accent))
        for name in _SINGLE_CHILDREN:
            value = getattr(control, name, None)
            if isinstance(value, ft.BaseControl):
                setattr(control, name, walk(value, foreground))
        for name in _LIST_CHILDREN:
            value = getattr(control, name, None)
            if isinstance(value, list):
                for index, child in enumerate(value):
                    if isinstance(child, ft.BaseControl):
                        value[index] = walk(child, foreground)
        if (isinstance(control, ft.Container)
                and getattr(control.content, "_millennium_role", None) == "portrait"):
            # The original chat-avatar click surface has a circular clip. Its
            # callbacks and gesture wrapper stay intact while the mount shows.
            control.border_radius = 5
        components = getattr(ui, "_ui_components", None)
        if components is not None:
            components.skins.reapply(control)
        return control

    return walk(root)


def appearance_page(ui: Any, replace: bool = False) -> None:
    # 外观设置调用共享持久化入口；replace 模式更新当前二级页，不重复播放入场动画。
    """The fixed style needs only the existing UI-version selector."""
    view = ft.Container(
        expand=True, bgcolor=_CLEAR,
        content=ft.Column(expand=True, spacing=0, controls=[
            ui_header(ui, "外观", back=ui.go_back),
            ft.ListView(expand=True, spacing=12, padding=ft.Padding(16, 4, 16, 22),
                        controls=[ui._ui_version_selector(), ui.app_icon_settings_card(),
                                  ui._floating_shortcuts.settings_card()]),
        ]),
    )
    normalize_tree(ui, view)
    ui.show_secondary(view, origin=ft.Alignment(-0.68, 0.04), kind="appearance",
                      replace=replace, animate=not replace)


# Short aliases keep callers free to use either the shared-component names or
# the existing jimi_modern_ui naming convention.
icon_button = ui_icon_button
primary_button = ui_primary_button
header = ui_header

__all__ = [
    "apply_palette", "aero_color_scheme", "fixed_wallpaper_path", "wallpaper_art",
    "glossy_icon", "portrait_avatar", "aero_card", "ui_icon_button",
    "ui_primary_button", "ui_header", "icon_button", "primary_button", "header",
    "contact_card", "decorate_navigation", "normalize_tree", "appearance_page",
    "decorate_primary_view", "decorate_search_box", "millennium_aura_focus",
]
