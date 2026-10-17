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
    # Only opt in for non-overlapping leaf cards inside a native BackdropGroup.
    # Nested dialogs/messages/buttons must sample their own painted backdrop.
    backdrop_grouped: bool = False
    advanced_material: bool = False


@dataclass
class LiquidTabChangeEvent(ft.Event["LiquidTabs"]):
    index: int = 0


@dataclass
class LiquidPageSettledEvent(ft.Event["LiquidPageFrame"]):
    opened: bool = True


@ft.control("JimiLiquidPageFrame")
class LiquidPageFrame(ft.LayoutControl):
    """Full-size retained page, transformed and clipped entirely on the client."""

    content: ft.Control
    opened: bool = True
    animate_entry: bool = True
    source_left: float = 0.0
    source_top: float = 0.0
    source_right: float = 0.0
    source_bottom: float = 0.0
    source_radius: float = 24.0
    bgcolor: str = "#FAFAFA"
    # Optional four-stop theme fill for the morph's uncovered letterbox/veil.
    # An empty list retains the existing flat-color behavior for other themes.
    background_colors: list[str] = field(default_factory=list)
    dark: bool = False
    advanced_material: bool = False
    # Android platform views cannot be copied into a Flutter image texture.
    platform_content: bool = False
    target_left: float = 0.0
    target_top: float = 0.0
    target_right: float = 0.0
    target_bottom: float = 0.0
    target_radius: float = 0.0
    on_settled: Optional[ft.EventHandler[LiquidPageSettledEvent]] = None


@ft.control("JimiSceneStack")
class SceneStack(ft.Stack):
    """Retain hidden pages, freezing only the immediate return destination."""

    advanced_material: bool = False
    platform_primary: bool = False


@ft.control("JimiPrimaryPages")
class PrimaryPages(ft.LayoutControl):
    """Retained primary pages; interrupted motion is resolved on the client."""

    controls: list[ft.Control] = field(default_factory=list)
    selected_index: int = 0
    animate: bool = True
    advanced_material: bool = False
    on_settled: Optional[ft.EventHandler[LiquidTabChangeEvent]] = None


@ft.control("JimiPrimaryMotionScope")
class PrimaryMotionScope(ft.LayoutControl):
    """Notify native glass of a moving retained page without patching its leaves."""

    content: ft.Control
    moving: bool = False


@ft.control("JimiLiquidTabs")
class LiquidTabs(ft.LayoutControl):
    """Three-layer glass tabs; pointer tracking and springs run inside Flutter."""

    selected_index: int = 0
    dark: bool = False
    accent: str = "#0088FF"
    labels: list[str] = field(default_factory=lambda: ["聊天", "搜索", "我的"])
    transition_copy: bool = False
    track_transform: bool = False
    advanced_material: bool = False
    on_change: Optional[ft.EventHandler[LiquidTabChangeEvent]] = None


@dataclass
class ComposeActionEvent(ft.Event["ComposePrimary"]):
    payload: str = "{}"


@ft.control("JimiComposePrimary")
class ComposePrimary(ft.LayoutControl):
    """Original Compose/Backdrop primary UI; business actions only cross the bridge."""

    model: str = "{}"
    legacy_content: Optional[ft.Control] = None
    on_action: Optional[ft.EventHandler[ComposeActionEvent]] = None


@dataclass
class BrowserStateEvent(ft.Event["EmbeddedBrowser"]):
    payload: str = "{}"


@ft.control("JimiEmbeddedBrowser")
class EmbeddedBrowser(ft.LayoutControl):
    """Android system WebView; check motion_capabilities.embedded_browser first.

    The URL is a navigation command: do not copy state URLs back into this field.
    No browser chrome, downloads, external-app handoffs or JavaScript bridge are
    exposed. State includes url/title/progress/can_go_back/error; newer native
    builds add the optional toolbar_hidden flag on scroll-direction changes.
    """

    url: str = ""
    dark: bool = False
    bgcolor: str = "#FFFFFF"
    on_state: Optional[ft.EventHandler[BrowserStateEvent]] = None

    async def go_back(self) -> bool:
        return await self._invoke_method("go_back") is True

    async def reload(self) -> None:
        await self._invoke_method("reload")

    async def navigate(self, url: str) -> None:
        """Navigate even when the requested URL equals the original URL field."""
        await self._invoke_method("navigate", {"url": url})

    async def stop(self) -> None:
        await self._invoke_method("stop")

    async def show_toolbar(self) -> None:
        """Reveal browser chrome without navigating or resetting web history."""
        await self._invoke_method("show_toolbar")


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
    advanced_material: bool = False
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

    async def motion_capabilities(self, timeout: float = 1.0) -> dict[str, Any]:
        result = await self._invoke_method("motion_capabilities", timeout=timeout)
        return result if isinstance(result, dict) else {}

    async def set_performance_mode(self, enabled: bool, *,
                                   warm_glass: bool = False,
                                   timeout: float = 3.5) -> dict[str, Any]:
        """Request foreground latency/refresh hints without running idle frames.

        Native lifecycle handling releases the hints in the background. Optional
        glass warm-up is once-only and does not block this method's response.
        Older clients may reject the method; the caller can keep Python-side
        bounded page preloading without the optional native preference.
        """
        if type(enabled) is not bool or type(warm_glass) is not bool:
            raise ValueError("enabled and warm_glass must be booleans")
        self._validate_metrics_timeout(timeout)
        result = await self._invoke_method("set_performance_mode", {
            "enabled": enabled, "warm_glass": warm_glass,
        }, timeout=timeout)
        return result if isinstance(result, dict) else {"supported": False}

    async def capabilities(self, timeout: float = 10.0) -> dict[str, Any]:
        result = await self._invoke_method("capabilities", timeout=timeout)
        if not isinstance(result, dict):
            return {
                "available": False,
                "shader_ready": False,
                "reason": "液态玻璃原生客户端未返回有效能力信息",
            }
        return result

    async def start_frame_metrics(self, target_hz: float = 120,
                                  max_samples: int = 240,
                                  timeout: float = 3.5) -> dict[str, Any]:
        """Explicitly record native Flutter UI/raster costs, not phone FPS.

        Starting resets the previous bounded recording. Only the most recent
        max_samples timings are retained; the absolute limit is 600.
        """
        from math import isfinite

        if (isinstance(target_hz, bool)
                or not isinstance(target_hz, (int, float))
                or not isfinite(target_hz) or not 0 < target_hz <= 240):
            raise ValueError("target_hz must be finite and in (0, 240]")
        if type(max_samples) is not int or not 1 <= max_samples <= 600:
            raise ValueError("max_samples must be an integer in 1..600")
        self._validate_metrics_timeout(timeout)
        result = await self._invoke_method("start_frame_metrics", {
            "target_hz": target_hz, "max_samples": max_samples,
        }, timeout=timeout)
        if not isinstance(result, dict):
            raise RuntimeError("native client returned invalid frame metrics")
        return result

    async def frame_metrics(self, stop: bool = True,
                            timeout: float = 3.5) -> dict[str, Any]:
        """Return bounded timing percentiles; stop sampling by default.

        An empty sample is unmeasured. Display refresh rate is reported when
        available and does not establish achieved animation frame rate.
        """
        if type(stop) is not bool:
            raise ValueError("stop must be a boolean")
        self._validate_metrics_timeout(timeout)
        result = await self._invoke_method("frame_metrics", {"stop": stop},
                                           timeout=timeout)
        if not isinstance(result, dict):
            raise RuntimeError("native client returned invalid frame metrics")
        return result

    @staticmethod
    def _validate_metrics_timeout(timeout: float) -> None:
        from math import isfinite

        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not isfinite(timeout) or timeout <= 0):
            raise ValueError("timeout must be finite and positive")
