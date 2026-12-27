# UI 调色板和主题色常量；只计算显示数据，不读取账号、持久化或网络。
# ThemePalette 根据风格优先级选择完整配色，供同一页面的组件共享。

"""Shared presentation tokens, independent of the application controller."""

from __future__ import annotations

from dataclasses import dataclass, field

import flet as ft

import jimi_liquid_ui as liquid_design
import jimi_millennium_ui as millennium_design
import jimi_modern_ui as modern_design


def _mix_hex(a: str, b: str, amount: float) -> str:
    # 按 RGB 通道线性混合，先约束比例到 0..1；调用方提供六位十六进制颜色。
    amount = max(0.0, min(1.0, amount))
    left = a.lstrip("#")
    right = b.lstrip("#")
    values = [
        round(int(left[i : i + 2], 16) * (1 - amount) + int(right[i : i + 2], 16) * amount)
        for i in (0, 2, 4)
    ]
    return "#" + "".join(f"{value:02X}" for value in values)


def _with_opacity(opacity: float, color: str) -> str:
    return ft.Colors.with_opacity(max(0.0, min(1.0, opacity)), color)


@dataclass
class ThemePalette:
    dark: bool
    accent: str
    modern: bool = False
    millennium: bool = False
    liquid: bool = False
    bg: str = field(init=False)
    card: str = field(init=False)
    input: str = field(init=False)
    text: str = field(init=False)
    subtext: str = field(init=False)
    border: str = field(init=False)
    pressed: str = field(init=False)
    active: str = field(init=False)
    danger: str = "#EF4444"
    success: str = "#22C55E"
    on_accent: str = "#FFFFFF"

    def __post_init__(self) -> None:
        # 特殊风格自行填齐色板后立即返回；经典风格根据深浅模式和强调色派生状态颜色。
        # 四套主题共享同一个字段集合。增加颜色时要在经典的明暗分支和三个 apply_palette
        # 中一起给出初值，因为其余主题在此提前返回，不会使用下面的经典默认值。
        if self.liquid:
            liquid_design.apply_palette(self)
            return
        if self.millennium:
            millennium_design.apply_palette(self)
            return
        if self.modern:
            modern_design.apply_palette(self)
            return
        if self.dark:
            self.bg = "#0E1116"
            self.card = "#181C23"
            self.input = "#20252E"
            self.text = "#F5F7FA"
            self.subtext = "#AAB2C0"
            self.border = "#2A303A"
            self.pressed = "#242A34"
            self.active = _mix_hex("#101B2A", self.accent, 0.22)
        else:
            self.bg = "#F1F4F8"
            self.card = "#FCFDFE"
            self.input = "#F7F9FC"
            self.text = "#111827"
            self.subtext = "#667085"
            self.border = "#C5D0DF"
            self.pressed = "#EDF1F7"
            self.active = _mix_hex("#FFFFFF", self.accent, 0.11)


ACCENT_CHOICES = {
    "海蓝": "#2563EB",
    "天空蓝": "#0EA5E9",
    "靛青": "#4F46E5",
    "青绿": "#0F9D88",
    "薄荷": "#14B8A6",
    "翡翠": "#10B981",
    "紫罗兰": "#7C3AED",
    "薰衣草": "#A855F7",
    "樱粉": "#DB4B88",
    "玫瑰红": "#E11D48",
    "中国红": "#D7000F",
    "暖橙": "#EA7B24",
    "琥珀金": "#D97706",
}


# 这是主界面与独立功能窗口间的视觉约定。调整弹窗圆角或内距时一起检查 Android 的
# FunctionChrome.kt；旧版 APK 可能只认识已有字段，调用侧需保留对应的默认表现。
def dialog_tokens(palette: ThemePalette) -> dict:
    """主程序与独立原生窗口共用的弹窗外观；不含账号或权限状态。"""
    return {"bgcolor": palette.card, "text": palette.text, "subtext": palette.subtext,
            "accent": palette.accent, "barrier_color": _with_opacity(0.45, "#000000"),
            "title_size": 20, "radius": 28, "inset": 18}


__all__ = ["ThemePalette", "ACCENT_CHOICES", "dialog_tokens", "_mix_hex", "_with_opacity"]
