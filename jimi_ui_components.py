# 四套界面共享的组件工厂：统一调用约定，同时把业务状态和动画留给宿主 MobileUI。
# 表面标记用来精确定位皮肤可改区域，不能依靠任意控件树形状猜测并替换用户内容。

"""Shared presentation boundary; business state and motion stay on the host.

These root-level modules intentionally fit the existing signed file-update
allowlist. A renderer may change its visual tree, but a small skin update only
patches the registered surface/artwork and never remounts the owning page.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Callable
import weakref

import flet as ft

import jimi_classic_ui as classic
import jimi_modern_ui as modern
import jimi_millennium_ui as millennium
import jimi_liquid_ui as liquid
from jimi_ui_skins import SkinRuntime
from jimi_ui_tokens import _with_opacity


def favorite_list_view(controls: list[ft.Control]) -> ft.ListView:
    return ft.ListView(expand=True, padding=ft.Padding(16, 8, 16, 20), spacing=12,
                       controls=controls)


@dataclass(frozen=True)
class SkinAdapter:
    name: str
    module: Any
    card: str
    icon_button: str
    primary_button: str
    header: str

    def build(self, role: str, host: Any, *args: Any, **kwargs: Any) -> ft.Control:
        # 按角色转发到选定风格的实现，保持按钮回调、内容和尺寸参数由调用方提供。
        return getattr(self.module, getattr(self, role))(host, *args, **kwargs)


# Keep the user-visible order and the existing preference identifiers stable.
SKINS = MappingProxyType({
    "legacy": SkinAdapter("经典", classic, "card", "icon_button", "primary_button", "header"),
    "new": SkinAdapter("简约", modern, "modern_card", "ui_icon_button", "ui_primary_button", "ui_header"),
    "millennium": SkinAdapter("千禧年", millennium, "aero_card", "ui_icon_button", "ui_primary_button", "ui_header"),
    "liquid": SkinAdapter("液态玻璃", liquid, "card", "icon_button", "primary_button", "header"),
})


class UIComponents:
    """One factory/skin registry per UI, without owning lists or request tasks."""

    def __init__(self, host: Any, *, skins: SkinRuntime | None = None):
        self._host = weakref.ref(host)
        self.skins = skins if skins is not None else SkinRuntime()
        self._function_surfaces = weakref.WeakValueDictionary()

    @property
    def host(self) -> Any:
        host = self._host()
        if host is None:
            raise RuntimeError("UI owner has been released")
        return host

    @staticmethod
    def surface(control: ft.Control) -> ft.Control:
        # Do not guess from Container -> GestureDetector: an ordinary card may
        # contain a caller-owned gesture too. Only the factory marks a wrapper.
        return getattr(control, "_jimi_ui_component_surface", control)

    def _build(self, role: str, *args: Any, **kwargs: Any) -> ft.Control:
        # 先由风格构建完整手势树，再登记可装饰表面；危险或禁用按钮保留其语义颜色。
        host = self.host
        adapter = SKINS[host.ui_version]
        control = adapter.build(role, host, *args, **kwargs)
        # _press_feedback 的包装只出现在以下三类交互上。若主题适配器为禁用态或纯展示卡
        # 增加了容器，必须同步检查这里使用的层级，不要意外把颜色写到业务内容上。
        wrapped = (role == "icon_button"
                   or (role == "card" and bool(kwargs.get("on_click")))
                   or (role == "primary_button" and not kwargs.get("disabled")))
        if wrapped:
            # Metadata only; the established press/transition tree and all its
            # animation objects remain untouched.
            control._jimi_ui_component_surface = control.content.content
        if role == "primary_button" and (kwargs.get("disabled") or kwargs.get("danger")):
            # Generic decorative overrides must not disguise an unavailable or
            # destructive operation. Keep these semantic states style-owned.
            return control
        if role in {"card", "icon_button", "primary_button"}:
            self.skins.bind(self.surface(control), role, version=host.ui_version,
                            dark=host.dark, icon_key=args[0] if role == "icon_button" else None)
            surface = self.surface(control)
            surface._jimi_function_role = role
            self._function_surfaces[id(surface)] = surface
            self._apply_function_surface(surface)
        return control

    def _apply_function_surface(self, surface):
        """只覆写注册表面，不遍历或替换业务控件，也不保留已卸载页面。"""
        override = getattr(self.host, "_function_appearance_override", {}) or {}
        desired = override.get("components", {}).get(surface._jimi_function_role, {})
        previous = getattr(surface, "_jimi_function_properties", {})
        current = {}
        # 同时遍历旧键与新键是为了处理撤销。例如小功能仅保留圆角配置时，上一次指定的背景色
        # 仍需被恢复。只迭代新键会让旧颜色一直残留到重新构建页面。
        for name in set(previous) | set(desired):
            value = getattr(surface, name, None)
            baseline, applied = previous.get(name, (value, value))
            # 用户切换主题或组件状态后，不能拿旧基线覆盖新状态。
            if value != applied:
                baseline = value
            if name in desired:
                setattr(surface, name, desired[name])
                current[name] = (baseline, desired[name])
            elif value == applied:
                setattr(surface, name, baseline)
        surface._jimi_function_properties = current

    def refresh_function_surfaces(self):
        for surface in list(self._function_surfaces.values()):
            self._apply_function_surface(surface)

    def card(self, content: ft.Control, *, padding: int | ft.Padding = 16,
             radius: int = 18, height: int | None = None,
             on_click: Callable[..., Any] | None = None,
             border_color: str | None = None, backdrop_grouped: bool = False) -> ft.Container:
        glass = {"backdrop_grouped": True} if backdrop_grouped and self.host.ui_version == "liquid" else {}
        return self._build("card", content, padding=padding, radius=radius,
                           height=height, on_click=on_click, border_color=border_color, **glass)

    def icon_button(self, icon: Any, on_click: Callable[..., Any], *,
                    color: str | None = None, bgcolor: str | None = None,
                    size: int = 44, tooltip: str | None = None) -> ft.Container:
        return self._build("icon_button", icon, on_click, color=color,
                           bgcolor=bgcolor, size=size, tooltip=tooltip)

    def icon(self, icon: Any, **kwargs: Any) -> ft.Control:
        """A replaceable classic glyph; all other styles retain their Icon."""
        host = self.host
        return self.skins.icon(ft.Icon(icon, **kwargs), version=host.ui_version, dark=host.dark)

    def primary_button(self, label: str, on_click: Callable[..., Any], *,
                       icon: Any | None = None, expand: bool = False,
                       height: int = 46, danger: bool = False,
                       disabled: bool = False) -> ft.Container:
        return self._build("primary_button", label, on_click, icon=icon, expand=expand,
                           height=height, danger=danger, disabled=disabled)

    def header(self, title: str, *, back: Callable[..., Any] | None = None,
               actions: list[ft.Control] | None = None, subtitle: str | None = None,
               title_control: ft.Text | None = None) -> ft.Container:
        return self._build("header", title, back=back, actions=actions,
                           subtitle=subtitle, title_control=title_control)

    def input_field(self, hint: str, *, value: str = "", password: bool = False,
                    multiline: bool = False, prefix_icon: Any | None = None,
                    on_submit: Callable[..., Any] | None = None) -> ft.TextField:
        # 统一输入框样式与提交回调；密码、换行和文本值来自业务页面，不在工厂保存账号状态。
        p = self.host.palette
        return ft.TextField(
            value=value, hint_text=hint, password=password,
            can_reveal_password=password, multiline=multiline,
            min_lines=1 if multiline else None, max_lines=5 if multiline else None,
            shift_enter=multiline, border=ft.InputBorder.OUTLINE,
            border_radius=16, border_width=1, border_color=p.border,
            focused_border_width=2, focused_border_color=p.accent,
            bgcolor=p.input, color=p.text, cursor_color=p.accent,
            hint_style=ft.TextStyle(color=p.subtext, size=14), prefix_icon=prefix_icon,
            content_padding=ft.Padding(16, 13, 16, 13), on_submit=on_submit,
        )

    def avatar(self, name: str, avatar_url: str = "", *, radius: int = 24,
               is_group: bool = False) -> ft.Control:
        # 通过宿主解析并缓存头像地址，缺图时显示昵称首字；只有千禧年外观追加装饰。
        host = self.host
        absolute = host.api.absolute_media_url(avatar_url)
        initial = (str(name).strip() or "?")[:1]
        visual = ft.CircleAvatar(
            radius=radius, bgcolor=_with_opacity(0.14, host.palette.accent),
            foreground_image_src=host._media_source(absolute) or None,
            content=ft.Icon(ft.Icons.GROUPS_ROUNDED if is_group else ft.Icons.PERSON_ROUNDED,
                            color=host.palette.accent, size=radius)
            if not initial.strip() else ft.Text(initial, size=max(13, radius * 0.72),
                weight=ft.FontWeight.W_700, color=host.palette.accent),
        )
        return millennium.portrait_avatar(host, visual) if host.millennium_ui else visual

    def empty_state(self, icon: Any, title: str, subtitle: str, *,
                    expand: bool = True) -> ft.Container:
        p = self.host.palette
        return ft.Container(
            expand=expand, height=None if expand else 230,
            alignment=ft.Alignment.CENTER, padding=32,
            content=ft.Column(tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Container(width=70, height=70, border_radius=24,
                        bgcolor=_with_opacity(0.11, p.accent), alignment=ft.Alignment.CENTER,
                        content=ft.Icon(icon, size=34, color=p.accent)),
                    ft.Text(title, size=18, weight=ft.FontWeight.W_700, color=p.text),
                    ft.Text(subtitle, size=13, color=p.subtext, text_align=ft.TextAlign.CENTER),
                ]),
        )
