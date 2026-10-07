from dataclasses import dataclass, field
from typing import Any, Optional

import flet as ft


@ft.control("JimiLiquidGlass")
class LiquidGlass(ft.Container):
    """Container using the current Flutter backdrop as a refractive GPU input.

    This is a native extension, so callers must check LiquidCapability before
    mounting it. Unsupported renderers report an error instead of a blur fallback.
    The normal Container layout, content and interaction properties are retained.
    """

    blur_radius: float = 8.0
    saturation: float = 1.5
    lens_height: float = 24.0
    lens_amount: float = 24.0
    dispersion: bool = False
    dark: bool = False
    transition_copy: bool = False
    track_transform: bool = False
    glass_enabled: bool = True
    interactive: bool = False


@dataclass
class LiquidTabChangeEvent(ft.Event["LiquidTabs"]):
    index: int = 0


@ft.control("JimiLiquidTabs")
class LiquidTabs(ft.LayoutControl):
    """Three-layer glass tabs; pointer tracking and springs run inside Flutter."""

    selected_index: int = 0
    dark: bool = False
    accent: str = "#0088FF"
    labels: list[str] = field(default_factory=lambda: ["聊天", "搜索", "我的"])
    transition_copy: bool = False
    track_transform: bool = False
    on_change: Optional[ft.EventHandler[LiquidTabChangeEvent]] = None


@ft.control("JimiLiquidContacts")
class LiquidContacts(ft.LayoutControl):
    """Native frosted segment and two live pages sharing one scroll position."""

    friend_content: ft.Control
    group_content: ft.Control
    selected_index: int = 0
    dark: bool = False
    accent: str = "#0088FF"
    animation_duration: ft.DurationValue = field(
        default_factory=lambda: ft.Duration(milliseconds=330))
    transition_copy: bool = False
    track_transform: bool = False
    on_change: Optional[ft.EventHandler[ft.Event["LiquidContacts"]]] = None

    async def move_to(self, index: int,
                      animation_curve: ft.AnimationCurve = ft.AnimationCurve.EASE_OUT_CUBIC,
                      animation_duration: Optional[ft.DurationValue] = None):
        if type(index) is not int or not -2 <= index < 2:
            raise IndexError("contact index must be between -2 and 1")
        resolved = index % 2
        if self.selected_index == resolved:
            return
        await self._invoke_method("move_to", {
            "index": resolved, "curve": animation_curve,
            "duration": animation_duration if animation_duration is not None
            else self.animation_duration,
        })


@ft.control("JimiLiquidCapability")
class LiquidCapability(ft.Service):
    """Probe the actual client renderer and warm its packaged glass shader."""

    async def capabilities(self, timeout: float = 3.5) -> dict[str, Any]:
        result = await self._invoke_method("capabilities", timeout=timeout)
        if not isinstance(result, dict):
            return {
                "available": False,
                "shader_ready": False,
                "reason": "液态玻璃原生客户端未返回有效能力信息",
            }
        return result
