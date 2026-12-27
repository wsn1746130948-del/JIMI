# 维护说明（职责与约束）
# 液态玻璃与页面宿主的 Flet 控件声明，定义 Python 到 Flutter 的属性／事件协议。
# 这里只描述控件数据，不启动网络或绘制循环；新增字段需同时实现对应原生解析并考虑旧客户端能力。

from dataclasses import dataclass, field
import base64
import binascii
import json
from typing import Any, Optional

import flet as ft


@ft.control("JimiCenterTip")
class CenterTip(ft.Container):
    """Display content at the center of the root Flutter overlay."""


@dataclass
class FloatingBallActionEvent(ft.Event["FloatingBall"]):
    action: str = ""


@ft.control("JimiFloatingBall")
class FloatingBall(ft.LayoutControl):
    """Application-owned shortcut overlay. Dragging and animation remain native.

    Mount once in Page.overlay, then update targets when permissions, the
    account, or the Hydrogen/Oxygen mode changes. Each target has id, label,
    and a semantic icon name. The native menu adds its management button.
    """

    enabled: bool = False
    targets: list[dict[str, str]] = field(default_factory=list)
    accent: str = "#3478DF"
    dark: bool = False
    bottom_offset: float = 96.0
    on_action: Optional[ft.EventHandler[FloatingBallActionEvent]] = None


@ft.control("JimiLiquidGlass")
# 属性名按 Flet 协议发送到同名 Dart 控件；光学参数是逻辑像素，原生绘制时统一换算 DPR。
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
    oxygen_content_card: bool = False
    advanced_material: bool = False


@dataclass
class LiquidTabChangeEvent(ft.Event["LiquidTabs"]):
    index: int = 0


@dataclass
class LiquidPageSettledEvent(ft.Event["LiquidPageFrame"]):
    # motion_epoch 回传上层导航意图，动画迟到完成不能据此销毁已重新打开的页面。
    opened: bool = True
    motion_epoch: int = -1


@ft.control("JimiChatAvatarAnchor")
class ChatAvatarAnchor(ft.LayoutControl):
    """One endpoint of a contact-row to conversation-header flight."""

    content: ft.Control
    flight_id: str
    destination: bool = False


@ft.control("JimiLiquidPageFrame")
# 页面变形保留业务子树，platform_content 告知原生视图不能被 Flutter 纹理截图捕获。
class LiquidPageFrame(ft.LayoutControl):
    """Full-size retained page, transformed and clipped entirely on the client."""

    content: ft.Control
    opened: bool = True
    motion_epoch: int = 0
    flight_id: str = ""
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
    # Actual route wallpaper, used for the morph's uncovered area and veil.
    # Plain routes retain their existing color/gradient fill.
    background: Optional[ft.Control] = None
    # Same local image source/cache size as the wallpaper, warmed before capture.
    background_image: str = ""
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
    liquid_scroll: bool = False
    oxygen_speech_motion: bool = False


@ft.control("JimiPrimaryPages")
class PrimaryPages(ft.LayoutControl):
    """Retained primary pages; interrupted motion is resolved on the client."""

    controls: list[ft.Control] = field(default_factory=list)
    selected_index: int = 0
    animate: bool = True
    advanced_material: bool = False
    music_scope: str = ""
    on_settled: Optional[ft.EventHandler[LiquidTabChangeEvent]] = None


@ft.control("JimiPrimaryMotionScope")
class PrimaryMotionScope(ft.LayoutControl):
    """Notify native glass of a moving retained page without patching its leaves."""

    content: ft.Control
    moving: bool = False


@ft.control("JimiFloatingChat")
class FloatingChat(ft.LayoutControl):
    """Full-height history under measured floating chrome, with native insets."""

    content: ft.Control
    header: ft.Control
    composer: ft.Control
    horizontal_padding: float = 12.0
    content_top_padding: float = 10.0
    content_bottom_padding: float = 12.0
    # Optional message-only fade below a floating title; ordinary chats opt out.
    header_fade_extent: float = 0.0
    header_fade_inset: float = 0.0


@ft.control("JimiKeyboardFixedViewport")
class KeyboardFixedViewport(ft.LayoutControl):
    """Keep wallpaper/native primary geometry fixed while the keyboard opens.

    Requires motion_capabilities.keyboard_fixed_viewport. Wrap backgrounds or
    the primary dock scene, never a chat composer or arbitrary dialog contents.
    """

    content: ft.Control


@ft.control("JimiHeaderViewport")
class HeaderViewport(ft.LayoutControl):
    """Full-height scrolling beneath a measured, progressively blurred heading."""

    header: ft.Control
    content: ft.Control
    toolbar: Optional[ft.Control] = None
    horizontal_padding: float = 0.0
    bottom_padding: float = 0.0
    top_gap: float = 0.0
    fade_extent: float = 28.0
    blur_sigma: float = 12.0
    blur_boundary_inset: float = 0.0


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
# model 是内容模型，shell_model 是较轻壳模型；选择/打开事件走 on_action，不把每帧状态回送 Python。
class ComposePrimary(ft.LayoutControl):
    """Original Compose/Backdrop primary UI; business actions only cross the bridge."""

    model: str = "{}"
    shell_model: str = ""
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
    # An inline feed player gives vertical drags to its enclosing pager.
    feed_gestures: bool = False
    on_state: Optional[ft.EventHandler[BrowserStateEvent]] = None

    async def go_back(self) -> bool:
        return await self._invoke_method("go_back") is True

    async def reload(self) -> None:
        await self._invoke_method("reload")

    async def navigate(self, url: str) -> None:
        # 显式 navigate 即使 URL 与入口一致也要导航；普通 url 属性回显则可能形成重复加载循环。
        """Navigate even when the requested URL equals the original URL field."""
        await self._invoke_method("navigate", {"url": url})

    async def stop(self) -> None:
        await self._invoke_method("stop")

    async def show_toolbar(self) -> None:
        """Reveal browser chrome without navigating or resetting web history."""
        await self._invoke_method("show_toolbar")


@ft.control("JimiLifeMusic")
class LifeMusic(ft.LayoutControl):
    """Scoped Android music card. Audio, artwork and lyrics stay on the phone."""

    cache_scope: str = ""
    query: str = ""
    dark: bool = False
    empty_state: Optional[ft.Control] = None


@ft.control("JimiMusicHost")
class MusicHost(ft.LayoutControl):
    """Lifetime owner for Oxygen shells without native primary page motion."""

    content: ft.Control
    music_scope: str = ""


@ft.control("JimiFeedVideo")
class FeedVideo(ft.LayoutControl):
    """One Android decoder painted as a Flutter texture for the active post."""

    url: str = ""
    poster_url: str = ""
    poster_path: str = ""
    fallback_url: str = ""
    cache_scope: str = ""
    active: bool = True
    watch_enabled: bool = False
    user_initiated: bool = False
    on_watch: Optional[ft.EventHandler[ft.Event["FeedVideo"]]] = None


@ft.control("JimiLiquidContacts")
class LiquidContacts(ft.LayoutControl):
    """Native frosted segment and two live pages sharing one scroll position."""

    friend_content: ft.Control
    group_content: ft.Control
    header: Optional[ft.Control] = None
    scroll_bottom_padding: float = 0.0
    selected_index: int = 0
    dark: bool = False
    accent: str = "#0088FF"
    animation_duration: ft.DurationValue = field(
        default_factory=lambda: ft.Duration(milliseconds=330))
    transition_copy: bool = False
    track_transform: bool = False
    advanced_material: bool = False
    # Oxygen keeps the swipe viewport full width; cards retain their own inset.
    # False preserves the established Hydrogen contact layout and highlights.
    edge_to_edge_pages: bool = False
    on_change: Optional[ft.EventHandler[ft.Event["LiquidContacts"]]] = None

    async def move_to(self, index: int,
                      animation_curve: ft.AnimationCurve = ft.AnimationCurve.EASE_OUT_CUBIC,
                      animation_duration: Optional[ft.DurationValue] = None):
        # 两页索引支持 Python 风格负值，拒绝 bool 冒充整数；原生层负责连续手势与动画打断。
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

    async def prefetch_feed_videos(self, entries: list[str], *, cache_scope: str) -> bool:
        """Replace or cancel native warmups for the current feed and account."""
        from re import fullmatch

        if (not isinstance(cache_scope, str) or not fullmatch(r"[0-9a-f]{64}", cache_scope)
                or not isinstance(entries, list) or len(entries) > 2
                or not all(isinstance(url, str) and 0 < len(url) <= 2048 for url in entries)):
            return False
        return await self._invoke_method("prefetch_feed_videos", {
            "cache_scope": cache_scope, "urls": entries,
        }, timeout=1.5) is True

    async def open_anime_player(self, url: str, title: str, referer: str = "",
                                timeout: float = 3.5) -> bool:
        """Play an episode with MediaMP in an Activity owned by JIMI."""
        args = {"url": url, "title": title, "referer": referer}
        return await self._invoke_method("open_anime_player", args, timeout=timeout) is True

    async def full_animeko_supported(self) -> bool:
        return await self._invoke_method("full_animeko_supported", timeout=1.5) is True

    async def open_full_animeko(self, subject_id: Optional[int] = None, *,
                                episode_id: Optional[int] = None, share_scope: str = "") -> bool:
        """Prefer the bundled player, which can hand a public reference back to this user."""
        if subject_id is not None and (type(subject_id) is not int or not 0 < subject_id <= 2147483647):
            return False
        if episode_id is not None and (not subject_id or type(episode_id) is not int or not 0 < episode_id <= 2147483647):
            return False
        args = {"subject_id": subject_id or 0, "episode_id": episode_id, "share_scope": share_scope}
        return await self._invoke_method("open_full_animeko", args, timeout=4) is True

    async def take_anime_share(self, scope: str):
        return await self._invoke_method("take_anime_share", {"scope": scope}, timeout=2)

    async def search_full_animeko(self, query: str):
        raw = await self._invoke_method("search_full_animeko", {"query": query}, timeout=16)
        return json.loads(raw) if isinstance(raw, str) and len(raw) < 65536 else None

    async def recommended_full_animeko(self, source: str, offset: int) -> dict | None:
        """Read an embedded catalog page. None signals unavailable and can fall back to other sources."""
        if source not in ("recent", "ranked") or type(offset) is not int or not 0 <= offset < 1000:
            return None
        try:
            raw = await self._invoke_method("recommended_full_animeko", {"source": source, "offset": offset}, timeout=8)
            result = json.loads(raw) if isinstance(raw, str) and len(raw) < 65536 else None
        except (TimeoutError, ValueError, RuntimeError):
            return None
        if not isinstance(result, dict) or not isinstance(items := result.get("items"), list) or len(items) > 20:
            return None
        next_offset = result.get("next_offset")
        if next_offset is not None and (type(next_offset) is not int or not offset < next_offset < 1000):
            return None
        return {"items": items, "next_offset": next_offset}

    async def full_animeko_cover(self, subject_id: int, *, cover_url: str = "", thumbnail: bool = False) -> bytes | str | None:
        if type(subject_id) is not int or not 0 < subject_id <= 2147483647:
            return None
        args = {"subject_id": subject_id, "thumbnail": thumbnail, "cover_url": cover_url}
        raw = await self._invoke_method("full_animeko_cover", args, timeout=14 if thumbnail else 20)
        if not isinstance(raw, str) or len(raw) > 240 * 1024:
            return None
        if raw.startswith("file:/") and len(raw) <= 1024:
            return raw.removeprefix("file:")
        try:
            return base64.b64decode(raw, validate=True)
        except binascii.Error:
            return None

    async def open_function(self, *, root: str, entry: str, name: str,
                            session_id: Optional[str] = None, function_id: Optional[str] = None,
                            version: Optional[str] = None, digest: Optional[str] = None,
                            permissions: Optional[list[str]] = None, sdk_version: int = 1,
                            appearance: Optional[dict[str, Any]] = None,
                            timeout: float = 3.0) -> dict[str, Any]:
        # 只传已安装功能的位置；真正路径归属与入口安全检查仍由 Android 层执行，不在此运行脚本。
        if not all(isinstance(value, str) and value for value in (root, entry, name)):
            raise ValueError("root, entry and name must be nonempty strings")
        args = {"root": root, "entry": entry, "name": name, "sdk_version": sdk_version}
        for key, value in {"session_id": session_id, "function_id": function_id,
                             "version": version, "digest": digest, "permissions": permissions,
                             "appearance": appearance}.items():
            if value is not None:
                args[key] = value
        result = await self._invoke_method("open_function", args, timeout=timeout)
        return result if isinstance(result, dict) else {}

    async def function_events(self, session_id: str, timeout: float = 3.0) -> dict[str, Any]:
        result = await self._invoke_method("function_events", {"session_id": session_id}, timeout=timeout)
        return result if isinstance(result, dict) else {"active": False, "events": []}

    async def function_result(self, session_id: str, id: str, *, result: Any = None,
                              error: Optional[dict[str, Any]] = None, timeout: float = 3.0) -> dict[str, Any]:
        args = {"session_id": session_id, "id": id}
        args.update({"error": error} if error is not None else {"result": result})
        reply = await self._invoke_method("function_result", args, timeout=timeout)
        return reply if isinstance(reply, dict) else {}

    async def close_function(self, session_id: str, timeout: float = 3.0) -> dict[str, Any]:
        reply = await self._invoke_method("close_function", {"session_id": session_id}, timeout=timeout)
        return reply if isinstance(reply, dict) else {}

    async def open_native_browser(self, url: str, *, query: str = "",
                                  dark: bool = False, bgcolor: str = "#FFFFFF",
                                  accent: str = "#0088FF", text_color: str = "#15171B",
                                  client_request_id: Optional[str] = None,
                                  timeout: float = 3.5) -> dict[str, Any]:
        # 请求 ID 与返回会话 ID 分开：超时但原生已排队时可按请求取消，成功后按确切会话关闭。
        """Open one Android Activity without mounting/rebuilding a platform view.

        Available on API 24+ independently of glass/shader support. The Activity
        owns history and all web progress; only a bounded session id is returned.
        """
        from re import fullmatch
        from urllib.parse import urlsplit

        self._validate_metrics_timeout(timeout)
        if (not isinstance(url, str) or not url or len(url) > 16384
                or "\\" in url or any(ord(char) < 32 for char in url)):
            raise ValueError("browser URL must be an HTTP(S) URL")
        try:
            parsed = urlsplit(url)
            if (parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname
                    or parsed.username is not None or parsed.password is not None):
                raise ValueError("browser URL must be an HTTP(S) URL")
            parsed.port
        except ValueError as exc:
            raise ValueError("browser URL must be an HTTP(S) URL") from exc
        if not isinstance(query, str) or len(query) > 4096:
            raise ValueError("query must be a string with at most 4096 characters")
        if type(dark) is not bool:
            raise ValueError("dark must be a boolean")
        for color in (bgcolor, accent, text_color):
            if not isinstance(color, str) or not fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", color):
                raise ValueError("browser colors must be #RRGGBB or #AARRGGBB")
        args = {
            "url": url, "query": query, "dark": dark, "bgcolor": bgcolor,
            "accent": accent, "text_color": text_color,
        }
        if client_request_id is not None:
            if (not isinstance(client_request_id, str)
                    or not fullmatch(r"[0-9a-f]{32}", client_request_id)):
                raise ValueError("client_request_id must contain 32 lowercase hexadecimal characters")
            args["client_request_id"] = client_request_id
        result = await self._invoke_method("open_native_browser", args, timeout=timeout)
        if not isinstance(result, dict):
            raise RuntimeError("native browser returned invalid launch information")
        return result

    async def native_browser_state(self, session_id: str,
                                   timeout: float = 2.0) -> dict[str, Any]:
        # 状态查询只返回生命周期 open，不拉取网页正文或每帧进度，避免桥接参与浏览器渲染。
        self._validate_browser_session(session_id)
        self._validate_metrics_timeout(timeout)
        result = await self._invoke_method("native_browser_state", {
            "session_id": session_id,
        }, timeout=timeout)
        if not isinstance(result, dict) or type(result.get("open")) is not bool:
            raise RuntimeError("native browser returned invalid lifecycle information")
        return result

    async def close_native_browser(self, session_id: str,
                                   timeout: float = 2.0) -> None:
        self._validate_browser_session(session_id)
        self._validate_metrics_timeout(timeout)
        await self._invoke_method("close_native_browser", {
            "session_id": session_id,
        }, timeout=timeout)

    async def cancel_native_browser_request(self, client_request_id: str,
                                            timeout: float = 2.0) -> None:
        # 取消适用于尚无 session_id 的在途启动；它不等价于取消其他已打开的浏览会话。
        """Cancel a queued launch even before it has returned a session id."""
        from re import fullmatch

        if (not isinstance(client_request_id, str)
                or not fullmatch(r"[0-9a-f]{32}", client_request_id)):
            raise ValueError("client_request_id must contain 32 lowercase hexadecimal characters")
        self._validate_metrics_timeout(timeout)
        await self._invoke_method("cancel_native_browser_request", {
            "client_request_id": client_request_id,
        }, timeout=timeout)

    @staticmethod
    def _validate_browser_session(session_id: str) -> None:
        if (not isinstance(session_id, str) or not session_id or len(session_id) > 200
                or any(ord(char) < 32 for char in session_id)):
            raise ValueError("session_id must be a nonempty bounded string")

    async def set_performance_mode(self, enabled: bool, *,
                                   warm_glass: bool = False,
                                   timeout: float = 3.5) -> dict[str, Any]:
        # 仅向前台原生层申请调度/刷新偏好；旧客户端可返回不支持，不能因此修改账号或网络状态。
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
        # 调试数据只接受有界样本数/有限帧率；不允许 bool、NaN 或无限超时进入原生诊断。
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
