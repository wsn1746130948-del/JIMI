# 经典界面的卡片、图标按钮、主按钮和标题栏适配器。
# 仅构造外观；点击反馈统一委托宿主，因此切换外观不会另建账号或请求状态。

"""Classic presentation adapters; controller callbacks and motion stay shared."""

from __future__ import annotations

from typing import Any, Callable

import flet as ft

from jimi_ui_tokens import _with_opacity


def card(
    ui: Any,
    content: ft.Control,
    *,
    padding: int | ft.Padding = 16,
    radius: int = 18,
    height: int | None = None,
    on_click: Callable[..., Any] | None = None,
    border_color: str | None = None,
) -> ft.Container:
    # 可点击卡片使用共享按压反馈，普通内容卡保持纯容器；装饰参数不影响业务回调。
    surface = ft.Container(
        content=content,
        bgcolor=ui.palette.card,
        padding=padding,
        height=height,
        border_radius=radius,
        border=ft.Border.all(0.7, border_color or _with_opacity(0.65, ui.palette.border)),
        shadow=ft.BoxShadow(
            color=_with_opacity(0.075 if not ui.dark else 0.20, "#0F172A"),
            blur_radius=24,
            spread_radius=-7,
            offset=ft.Offset(0, 6),
        ),
        ink=False,
        ink_color=_with_opacity(0.09, ui.palette.accent),
        on_click=on_click,
        animate_scale=ft.Animation(180, ft.AnimationCurve.EASE_OUT_CUBIC),
    )
    # 外层反馈会改变返回控件的层级，jimi_ui_components._build 需要穿过包装层找到真实表面。
    # 调整按压动效结构时同步检查图标按钮和主按钮，以及无回调的纯展示卡片。
    return ui._press_feedback(surface, on_click) if on_click else surface


def icon_button(
    ui: Any,
    icon: Any,
    on_click: Callable[..., Any],
    *,
    color: str | None = None,
    bgcolor: str | None = None,
    size: int = 44,
    tooltip: str | None = None,
) -> ft.Container:
    surface = ft.Container(
        width=size,
        height=size,
        border_radius=14,
        bgcolor=bgcolor or ui.palette.input,
        border=ft.Border.all(1, ui.palette.border),
        alignment=ft.Alignment.CENTER,
        content=ft.Icon(icon, size=21, color=color or ui.palette.text),
        on_click=on_click,
        ink=False,
        ink_color=_with_opacity(0.12, ui.palette.accent),
        tooltip=tooltip,
    )
    return ui._press_feedback(surface, on_click)


def primary_button(
    ui: Any,
    label: str,
    on_click: Callable[..., Any],
    *,
    icon: Any | None = None,
    expand: bool = False,
    height: int = 46,
    danger: bool = False,
    disabled: bool = False,
) -> ft.Container:
    # 禁用按钮移除回调，危险操作使用危险色；普通图标可接受数据皮肤替换。
    color = ui.palette.danger if danger else ui.palette.accent
    controls: list[ft.Control] = []
    if icon is not None:
        controls.append(
            ft.Icon(icon, color="#FFFFFF", size=19) if danger or disabled
            else ui._ui_components.icon(icon, color="#FFFFFF", size=19)
        )
    controls.append(
        ft.Text(label, color="#FFFFFF", size=14, weight=ft.FontWeight.W_600)
    )
    surface = ft.Container(
        expand=expand,
        height=height,
        border_radius=14,
        bgcolor=_with_opacity(0.42, ui.palette.subtext) if disabled else color,
        alignment=ft.Alignment.CENTER,
        content=ft.Row(
            controls=controls,
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=7,
        ),
        ink=False,
        ink_color=_with_opacity(0.18, "#FFFFFF"),
        on_click=None if disabled else on_click,
    )
    return surface if disabled else ui._press_feedback(surface, on_click)


def header(
    ui: Any,
    title: str,
    *,
    back: Callable[..., Any] | None = None,
    actions: list[ft.Control] | None = None,
    subtitle: str | None = None,
    title_control: ft.Text | None = None,
) -> ft.Container:
    # 有返回入口时居中标题，无返回入口时按主页面排版；传入 title_control 可保留实时标题引用。
    # 没有右侧操作时仍留出与左侧返回按钮相同的宽度。若一侧放多个按钮，
    # 标题在剩余空间内居中，长标题还需要保留下面的单行省略策略。
    right_controls = actions or [ft.Container(width=44)]
    title_column = ft.Column(
        controls=[
            title_control or ft.Text(
                title,
                size=27 if not back else 20,
                weight=ft.FontWeight.W_800,
                color=ui.palette.text,
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
            *(
                [
                    ft.Text(
                        subtitle,
                        size=12,
                        color=ui.palette.subtext,
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    )
                ]
                if subtitle
                else []
            ),
        ],
        spacing=1,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER if back else ft.CrossAxisAlignment.START,
    )
    if back:
        row_controls: list[ft.Control] = [
            ui.round_icon_button(
                ft.Icons.ARROW_BACK_IOS_NEW_ROUNDED,
                back,
                size=44,
                tooltip="返回",
            ),
            ft.Container(
                content=title_column,
                expand=True,
                alignment=ft.Alignment.CENTER,
            ),
            ft.Row(controls=right_controls, spacing=8),
        ]
    else:
        row_controls = [
            ft.Container(
                content=title_column,
                expand=True,
                alignment=ft.Alignment.CENTER_LEFT,
            ),
            ft.Row(controls=right_controls, spacing=8),
        ]
    return ft.Container(
        padding=ft.Padding(16, 10, 16, 8),
        content=ft.Row(
            controls=row_controls,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )


__all__ = ["card", "icon_button", "primary_button", "header"]
