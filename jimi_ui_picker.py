# 外观设置的弹出选择器与玻璃表面适配。
# 每次展开冻结宿主、布局和弹层上下文；选择在关闭动画完成后提交，避免重建 UI 打断退出动画。

"""Anchored appearance menu matching the supplied mobile settings recording.

Only animation endpoints cross the Python/client boundary. Two fixed-size
native translation carriers trace a curved path while the panel reveals its
fixed text plane. The client also interpolates press/rebound, opacity and blur.
"""

from __future__ import annotations

import asyncio
from typing import Any

import flet as ft
from jimi_feature_flags_ui import allowed


UI_VERSION_CHOICES = (
    ("legacy", "经典"),
    ("new", "简约"),
    ("millennium", "千禧年"),
    ("liquid", "液态玻璃"),
)
SELECTION_BLUE = "#3478C8"
ROW_PADDING = 18.0
ARROW_SIZE = 17.0
COMPACT_DRAWN_SIZE = 24.0
COMPACT_SCALE = 0.96
OPEN_MS = 360
CLOSE_MS = 320
MENU_ROW_HEIGHT = 60.0
MENU_PADDING = 8.0


def appearance_section(ui: Any, content: ft.Control, *,
                       padding: int | ft.Padding = 18,
                       height: float | None = None, feature: str = "", **kwargs: Any) -> ft.Container:
    # 根据可用原生能力选择设置项表面；传入内容与回调不在此改写。
    """The style row's borderless surface, also for always-open settings."""
    if feature and not allowed(ui, feature):
        return ft.Container(visible=False)
    options = dict(data="appearance-section", bgcolor=ui.palette.card,
                   border_radius=18, border=None, padding=padding, height=height)
    options.update(kwargs)
    if not getattr(ui, "liquid_ui", False):
        return ft.Container(content=content, **options)
    from jimi_liquid_ui import liquid_surface, native_controls
    if getattr(ui, "oxygen_active", False):
        return liquid_surface(ui, content, **options)
    options.setdefault("dark", bool(ui.dark))
    options.setdefault("advanced_material", bool(getattr(ui, "advanced_material_active", False)))
    return native_controls()[0](content=content, **options)


class StylePicker:
    """One row's transient menu, with no storage or application imports."""

    def __init__(self, ui: Any, *, title: str = "界面风格",
                 choices=UI_VERSION_CHOICES, get_value=None, on_select=None,
                 is_busy=None) -> None:
        self.ui = ui
        self.choices = tuple(choices)
        self.get_value = get_value or (lambda: getattr(ui, "ui_version", "new"))
        self.on_select = on_select or ui.change_ui_version
        self.is_busy = is_busy or (lambda: bool(getattr(ui, "_ui_switch_pending", False)))
        self.page = ui.page
        self.width: float | None = None
        self.height = 56.0
        self.anchor: dict[str, float] = {}
        self.items: list[ft.Container] = []
        self.overlay: ft.Stack | None = None
        self.panel: ft.Container | None = None
        self.x_carrier: ft.Container | None = None
        self.y_carrier: ft.Container | None = None
        self.content_plane: ft.Container | None = None
        self.blur_layer: ft.Container | None = None
        self.menu_width = 196.0
        self.menu_height = 2 * MENU_PADDING + MENU_ROW_HEIGHT * len(self.choices)
        self.collapsed_scale = COMPACT_SCALE
        self.collapsed_size = COMPACT_DRAWN_SIZE / COMPACT_SCALE
        self.arrow_center = (0.0, 0.0)
        self.path_dx, self.path_dy = 10.0, 14.0
        self._row_pressed = False
        self._press_alignment = ft.Alignment.CENTER
        self.host: Any = None
        self.is_open = False
        self.closing = False
        self.generation = 0
        self._opened_generation = -1
        self.context: Any = None
        self.original_version = "new"
        self._native_panel: Any = None
        self._pending_choice: str | None = None
        p = ui.palette
        current = dict(self.choices).get(self.get_value(), self.choices[0][1])
        self.value_text = ft.Text(current, size=14, color=p.subtext)
        # An explicit box makes the morph origin independent of icon glyph
        # metrics and of where the user taps the (still fully clickable) row.
        self.arrow = ft.Container(
            width=ARROW_SIZE, height=ARROW_SIZE,
            content=ft.Icon(ft.Icons.UNFOLD_MORE_ROUNDED, size=ARROW_SIZE, color=p.subtext),
        )
        self.row = appearance_section(ui, ft.Row(spacing=8, controls=[
                ft.Text(title, size=14.5, color=p.text, expand=True),
                self.value_text,
                self.arrow,
            ]),
            height=56,
            padding=ft.Padding(ROW_PADDING, 0, ROW_PADDING, 0),
            animate=ft.Animation(90, ft.AnimationCurve.EASE_OUT_CUBIC),
            scale=ft.Scale(scale=1.0, alignment=ft.Alignment.CENTER),
            animate_scale=ft.Animation(100, ft.AnimationCurve.EASE_OUT_CUBIC),
            offset=ft.Offset(0, 0),
            animate_offset=ft.Animation(100, ft.AnimationCurve.EASE_OUT_CUBIC),
        )
        self.detector = ft.GestureDetector(
            content=self.row,
            disabled=self.is_busy(),
            mouse_cursor=ft.MouseCursor.CLICK,
            on_tap_down=self._pointer_down,
            on_tap_up=self._release_press,
            on_tap_cancel=self._cancel_press,
            on_tap=self.open,
            on_size_change=self._resized,
        )
        self.control = ft.Container(data="ui-version-selector", content=self.detector)
        if self._advanced():
            self.row.interactive = True
            self.row.animate = self.row.animate_scale = self.row.animate_offset = None

    def _advanced(self) -> bool:
        return bool(getattr(self.ui, "advanced_material_active", False))

    def refresh_value(self) -> None:
        self.value_text.value = dict(self.choices).get(self.get_value(), self.choices[0][1])
        self.detector.disabled = self.is_busy()

    def _update(self, control: ft.Control | None = None) -> None:
        if control is None:
            self.page.update()
        elif callable(getattr(self.ui, "_update_transition_layer", None)):
            self.ui._update_transition_layer(control)
        else:
            try:
                control.update()
            except (AssertionError, RuntimeError):
                self.page.update()

    def _viewport(self) -> tuple[float, float]:
        return (float(getattr(self.page, "width", None) or 390),
                float(getattr(self.page, "height", None) or 844))

    def _resized(self, event: Any) -> None:
        old_width, old_height = self.width, self.height
        width, height = getattr(event, "width", None), getattr(event, "height", None)
        if width is not None and width > 0:
            self.width = float(width)
        if height is not None and height > 0:
            self.height = float(height)
        if self.is_open and old_width is not None and (
            abs((self.width or old_width) - old_width) > 1
            or abs(self.height - old_height) > 1
        ):
            self.close()

    def _capture_anchor(self, event: Any) -> None:
        local, position = getattr(event, "local_position", None), getattr(event, "global_position", None)
        if local is not None and position is not None:
            width, _ = self._viewport()
            self.anchor = {
                "left": float(position.x - local.x),
                "top": float(position.y - local.y),
                "width": self.width or max(1.0, width - 40.0),
                "height": self.height,
            }

    def _layout_menu(self, anchor: dict[str, float], width: float, height: float) -> tuple[float, float]:
        # 根据锚点、视口与选项数量计算菜单位置，并将菜单约束在可见区域内。
        """Lay out both endpoints around the chevron, including spring bounds."""
        gutter = min(16.0, width / 4.0, height / 4.0)
        # Scalar .96 -> 1 with Flutter easeOutBack peaks below 1.004.
        # Fit the actual rows instead of forcing every choice list into a square.
        peak_scale = 1.004
        menu_width = max(1.0, min(196.0, (width - 2 * gutter) / peak_scale))
        menu_height = max(1.0, min(2 * MENU_PADDING + MENU_ROW_HEIGHT * len(self.choices),
                                  (height - 2 * gutter) / peak_scale))
        self.collapsed_size = min(COMPACT_DRAWN_SIZE / COMPACT_SCALE,
                                  menu_width, menu_height)
        half = self.collapsed_size * self.collapsed_scale / 2
        arrow_x = anchor["left"] + anchor["width"] - ROW_PADDING - ARROW_SIZE / 2
        arrow_y = anchor["top"] + anchor["height"] / 2
        # A stale/offscreen row can occur during resize. Its compact endpoint
        # must be visible as well as the full popup endpoint.
        arrow_x = max(gutter + half, min(arrow_x, width - gutter - half))
        arrow_y = max(gutter + half, min(arrow_y, height - gutter - half))
        start_top = arrow_y - half
        min_top = (gutter + 0.10 * start_top) / 1.10
        # A short/landscape viewport needs room for the actual upward recoil,
        # not merely the final rectangle. Limit its height, never the origin.
        menu_height = max(1.0, min(menu_height, (height - gutter - min_top) / peak_scale))
        self.menu_width, self.menu_height = menu_width, menu_height
        self.collapsed_size = min(self.collapsed_size, menu_height)
        half = self.collapsed_size * self.collapsed_scale / 2
        self.arrow_center = (arrow_x, arrow_y)
        start_right, start_top = arrow_x + half, arrow_y - half
        settled_right = max(gutter + menu_width * peak_scale,
                            min(start_right - 10.0, width - gutter))
        # Press down, then lift into place with a tiny upward recoil, matching
        # the recording. This is +Y -> 0, not the old downward-moving -Y -> 0.
        # Reserve 10% of the ACTUAL travel for edge-clamped long movements.
        min_top = (gutter + 0.10 * start_top) / 1.10
        max_top = max(gutter, height - menu_height * peak_scale - gutter)
        top = max(gutter, min(max(start_top - 14.0, min_top), max_top))
        self.path_dx = start_right - settled_right
        self.path_dy = start_top - top
        return settled_right - menu_width, top

    def _pointer_down(self, event: Any) -> None:
        if (self.is_busy() or self.closing
                or getattr(self.ui, "_stopped", False)):
            return
        self._capture_anchor(event)
        if self._advanced():
            return  # Native Listener owns the press spring, not a delayed patch.
        if getattr(self.ui, "liquid_ui", False):
            self.row.track_transform = True
        local = getattr(event, "local_position", None)
        if local is not None:
            width, _ = self._viewport()
            row_width = self.width or max(1.0, width - 40.0)
            self._press_alignment = ft.Alignment(
                max(-1.0, min(1.0, 2 * float(local.x) / row_width - 1)),
                max(-1.0, min(1.0, 2 * float(local.y) / self.height - 1)),
            )
        self._row_pressed = True
        self.row.animate = ft.Animation(90, ft.AnimationCurve.EASE_OUT_CUBIC)
        self.row.bgcolor = self.ui.palette.pressed
        self.row.animate_scale = ft.Animation(100, ft.AnimationCurve.EASE_OUT_CUBIC)
        self.row.scale = ft.Scale(scale=0.976, alignment=self._press_alignment)
        self.row.animate_offset = ft.Animation(100, ft.AnimationCurve.EASE_OUT_CUBIC)
        self.row.offset = ft.Offset(0, 2.0 / self.height)
        self._update(self.row)

    def _release_press(self, _: Any = None, *, update: bool = True) -> None:
        if not self._row_pressed:
            return
        self._row_pressed = False
        self.row.animate_scale = ft.Animation(360, ft.AnimationCurve.EASE_OUT_BACK)
        self.row.scale = ft.Scale(scale=1.0, alignment=self._press_alignment)
        self.row.animate_offset = ft.Animation(320, ft.AnimationCurve.EASE_OUT_BACK)
        self.row.offset = ft.Offset(0, 0)
        self.row.bgcolor = self.ui.palette.pressed if self.is_open else self.ui.palette.card
        if getattr(self.ui, "liquid_ui", False) and not getattr(self.ui, "_stopped", False):
            self.page.run_task(self._settle_glass_press)
        if update:
            self._update(self.row)

    async def _settle_glass_press(self) -> None:
        await asyncio.sleep(0.40)
        if not self._row_pressed and not getattr(self.ui, "_stopped", False):
            self.row.track_transform = False
            self._update(self.row)

    def _cancel_press(self, event: Any = None) -> None:
        self._release_press(event, update=not getattr(self.ui, "_stopped", False))

    def _same_context(self) -> bool:
        # 异步展开/关闭期间检查宿主身份，防止旧弹层继续操作重建后的页面。
        stack = getattr(self.ui, "_secondary_stack", ())
        return (stack[-1] if stack else None) is self.context

    def _mounted(self) -> bool:
        if self.overlay is None:
            return False
        controls = self.host.controls if self.host is not None else self.page.overlay
        return any(control is self.overlay for control in controls)

    def open(self, event: Any = None) -> None:
        # 只允许一个活动选择器；记录打开上下文，按原生能力选择菜单实现和关闭路径。
        # 菜单尚在缩回时再次展开，原生端直接沿当前轨迹反向。递增 motion_epoch 并撤销待提交值，
        # 否则旧的关闭回调会把刚打开的菜单销毁，甚至提交用户已取消的选择。
        if self._native_panel is not None and self.closing and self._mounted():
            if self.is_busy() or getattr(self.ui, "_stopped", False):
                return
            self.closing = False
            self._pending_choice = None
            self._native_panel.motion_epoch += 1
            self._native_panel.opened = True
            self._update(self._native_panel)
            return
        if (self.closing or self.is_busy()
                or getattr(self.ui, "_stopped", False)):
            self._release_press(update=not getattr(self.ui, "_stopped", False))
            return
        if self.is_open:
            self.close()
            return
        active = getattr(self.ui, "_active_ui_picker", None)
        if active is not None and active is not self and active.is_open:
            active.close()
            return
        self._capture_anchor(event)
        # A direct/keyboard tap can omit tap_up; send the same release endpoint
        # in the mount patch instead of leaving the row physically depressed.
        self._release_press(update=False)
        width, height = self._viewport()
        anchor = self.anchor or {
            "left": 20.0, "top": min(120.0, height * 0.18),
            "width": self.width or max(1.0, width - 40.0), "height": self.height,
        }
        left, top = self._layout_menu(anchor, width, height)
        menu_width, menu_height = self.menu_width, self.menu_height
        p = self.ui.palette
        self.original_version = self.get_value()
        self.items = []
        for index, (value, label) in enumerate(self.choices):
            selected = value == self.original_version
            self.items.append(ft.Container(
                data=value,
                height=MENU_ROW_HEIGHT,
                padding=ft.Padding(20, 0, 20, 0),
                alignment=ft.Alignment.CENTER,
                opacity=0.0,
                animate_opacity=ft.Animation(100 + index * 25, ft.AnimationCurve.EASE_OUT_CUBIC),
                on_click=lambda _, version=value: self.close(version),
                content=ft.Row(spacing=12, controls=[
                    ft.Text(label, size=14.5, expand=True, max_lines=1, no_wrap=True,
                            overflow=ft.TextOverflow.ELLIPSIS,
                            color=SELECTION_BLUE if selected else p.text),
                    ft.Text("✓", size=19, color=SELECTION_BLUE, width=18)
                    if selected else ft.Container(width=18),
                ]),
            ))
        if self._advanced():
            self._open_native(left, top, width, height)
            return
        self.blur_layer = ft.Container(
            data="ui-version-picker-blur",
            left=0, top=0, right=0, bottom=0,
            bgcolor="#01000000",
            border_radius=20,
            blur=ft.Blur(6, 6),
            ignore_interactions=True,
            opacity=0.0,
            animate_opacity=ft.Animation(110, ft.AnimationCurve.EASE_OUT_CUBIC),
        )
        self.content_plane = ft.Container(
            left=0, top=0, width=menu_width, height=menu_height,
            content=ft.Stack(clip_behavior=ft.ClipBehavior.HARD_EDGE, controls=[
                ft.Column(left=0, top=MENU_PADDING, right=0, bottom=MENU_PADDING, spacing=0,
                          scroll=ft.ScrollMode.AUTO, controls=self.items),
                # BackdropFilter samples text painted immediately before it.
                self.blur_layer,
            ]),
        )
        surface_type = ft.Container
        if getattr(self.ui, "liquid_ui", False):
            from jimi_liquid_ui import native_controls
            surface_type = native_controls()[0]
        self.panel = surface_type(
            data="ui-version-picker-panel",
            width=self.collapsed_size, height=self.collapsed_size,
            top=0, right=0,
            bgcolor=p.card, border_radius=8,
            animate=ft.Animation(OPEN_MS, ft.AnimationCurve.EASE_OUT_CUBIC),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            shadow=ft.BoxShadow(blur_radius=24, spread_radius=1,
                                color="#14000000", offset=ft.Offset(0, 5)),
            # Flet 0.86.5's animate_scale tweens only Scale.scale; passing
            # scale_x/y leaves its scalar at 1 and Flutter ignores both axes.
            # Animate width/height for the reveal, with scalar-only spring motion.
            scale=ft.Scale(scale=self.collapsed_scale, alignment=ft.Alignment.TOP_RIGHT,
                           filter_quality=ft.FilterQuality.MEDIUM),
            animate_scale=ft.Animation(OPEN_MS, ft.AnimationCurve.EASE_OUT_BACK),
            opacity=0.0,
            animate_opacity=ft.Animation(160, ft.AnimationCurve.EASE_OUT_CUBIC),
            # Keep this wrapper topology invariant. Flet conditionally inserts
            # IgnorePointer: toggling it replaces AnimatedContainer and skips
            # the size morph. close()/closing already guard repeated choices.
            ignore_interactions=False,
            # Keep text layout fixed, while its left edge follows the growing
            # panel. Right-anchoring the text plane clips Chinese glyphs in half.
            content=ft.Stack(clip_behavior=ft.ClipBehavior.HARD_EDGE,
                             controls=[self.content_plane]),
        )
        if getattr(self.ui, "liquid_ui", False):
            self.panel.dark = bool(self.ui.dark)
            self.panel.track_transform = True
        barrier = ft.GestureDetector(
            data="ui-version-picker-barrier",
            left=0, top=0, right=0, bottom=0,
            content=ft.Container(bgcolor="#00000000"),
            on_tap=lambda _: self.close(),
        )
        # Each fractional translation uses an invariant W×H layout box. Different
        # axis curves/durations make the geometric trajectory bend; easing one
        # diagonal Offset alone would still travel along a straight segment.
        self.y_carrier = ft.Container(
            data="ui-version-picker-motion-y",
            width=menu_width, height=menu_height,
            offset=ft.Offset(0, self.path_dy / menu_height),
            animate_offset=ft.Animation(OPEN_MS, ft.AnimationCurve.EASE_OUT_BACK),
            clip_behavior=ft.ClipBehavior.NONE,
            content=ft.Stack(clip_behavior=ft.ClipBehavior.NONE, controls=[self.panel]),
        )
        self.x_carrier = ft.Container(
            data="ui-version-picker-motion-x",
            width=menu_width, height=menu_height,
            top=top, right=max(0.0, width - left - menu_width),
            offset=ft.Offset(self.path_dx / menu_width, 0),
            animate_offset=ft.Animation(280, ft.AnimationCurve.EASE_OUT_CUBIC),
            clip_behavior=ft.ClipBehavior.NONE,
            content=self.y_carrier,
        )
        self.overlay = ft.Stack(
            data="ui-version-picker-overlay",
            left=0, top=0, right=0, bottom=0,
            fit=ft.StackFit.EXPAND, clip_behavior=ft.ClipBehavior.NONE,
            controls=[barrier, self.x_carrier],
        )
        self.host = getattr(self.ui, "_scene_host", None)
        controls = self.host.controls if self.host is not None else self.page.overlay
        controls.append(self.overlay)
        stack = getattr(self.ui, "_secondary_stack", ())
        self.context = stack[-1] if stack else None
        self.is_open, self.closing = True, False
        self.generation += 1
        self.ui._active_ui_picker = self
        self.row.bgcolor = p.pressed
        self._update()
        self.page.run_task(self._animate_open, self.generation)

    def _open_native(self, left: float, top: float, width: float, height: float) -> None:
        """One retained morph surface, driven and retired by native spring events."""
        from jimi_liquid_ui import liquid_surface, page_frame

        for item in self.items:
            item.opacity = 1.0
            item.animate_opacity = None
        content = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, controls=self.items)
        self.panel = liquid_surface(self.ui, content, role="picker", expand=True,
            border_radius=20, padding=MENU_PADDING, data="ui-version-picker-panel")
        # page_frame 使用相对整个可用区域的四边比例。右、下两个值是到屏幕边缘的留距，
        # 不能直接拿像素坐标当比例。改对齐方式时需同时复核 _layout_menu 的边缘约束。
        ax, ay = self.arrow_center
        half = COMPACT_DRAWN_SIZE / 2
        frame = page_frame(content=self.panel, opened=True, advanced_material=True,
            left=0, right=0, top=0, bottom=0, expand=True,
            source_left=(ax-half)/width, source_right=(width-ax-half)/width,
            source_top=(ay-half)/height, source_bottom=(height-ay-half)/height,
            source_radius=8, target_left=left/width, target_top=top/height,
            target_right=max(0, (width-left-self.menu_width)/width),
            target_bottom=max(0, (height-top-self.menu_height)/height),
            target_radius=20, bgcolor="#00000000", dark=bool(self.ui.dark))
        self._native_panel = frame
        self._pending_choice = None
        frame.on_settled = lambda event: self._native_settled(frame, event)
        barrier = ft.GestureDetector(data="ui-version-picker-barrier",
            left=0, top=0, right=0, bottom=0,
            content=ft.Container(bgcolor="#00000000"), on_tap=lambda _: self.close())
        self.overlay = ft.Stack(data="ui-version-picker-overlay", left=0, top=0,
            right=0, bottom=0, fit=ft.StackFit.EXPAND,
            clip_behavior=ft.ClipBehavior.NONE, controls=[barrier, frame])
        self.host = getattr(self.ui, "_scene_host", None)
        controls = self.host.controls if self.host is not None else self.page.overlay
        controls.append(self.overlay)
        stack = getattr(self.ui, "_secondary_stack", ())
        self.context = stack[-1] if stack else None
        self.is_open, self.closing = True, False
        self.generation += 1
        self.ui._active_ui_picker = self
        self._update()

    def _native_settled(self, frame: Any, event: Any) -> None:
        # 原生关闭完成回调到达时再核对挂载与上下文，然后提交仍有效的选择。
        if frame is not self._native_panel or not self.is_open or not self._mounted():
            return
        epoch = getattr(event, "motion_epoch", -1)
        if epoch != -1 and epoch != frame.motion_epoch:
            return
        if getattr(event, "opened", True) or frame.opened or not self.closing:
            return  # Ignore a stale opening event after an interrupted reversal.
        version = self._pending_choice
        apply_choice = (version in dict(self.choices) and self._same_context()
            and self.get_value() == self.original_version and not self.is_busy()
            and not getattr(self.ui, "_stopped", False))
        self.dispose()
        if apply_choice:
            self.on_select(version)

    async def _animate_open(self, generation: int) -> None:
        if self._native_panel is not None:
            return
        await asyncio.sleep(0.018)
        if generation != self.generation or self.closing or not self._mounted():
            return
        if getattr(self.ui, "_stopped", False):
            self.dispose(update=False)
            return
        if self._opened_generation == generation:
            return
        if not self._same_context() or self.is_busy():
            self.close()
            return
        self._opened_generation = generation
        self.x_carrier.offset = ft.Offset(0, 0)
        self.y_carrier.offset = ft.Offset(0, 0)
        self.panel.width, self.panel.height = self.menu_width, self.menu_height
        self.panel.border_radius = 20
        self.panel.scale = ft.Scale(scale=1.0,
                                    alignment=ft.Alignment.TOP_RIGHT,
                                    filter_quality=ft.FilterQuality.MEDIUM)
        self.panel.opacity = 1.0
        self._update(self.overlay)
        # At 160ms the panel can reveal the fixed text rows.
        # Reveal only then, avoiding half-cropped Chinese glyphs while opening.
        # This is one content endpoint, not a Python-driven animation loop.
        await asyncio.sleep(0.16)
        if (generation != self.generation or self.closing or not self._mounted()
                or getattr(self.ui, "_stopped", False)):
            return
        if not self._same_context() or self.is_busy():
            self.close()
            return
        for item in self.items:
            item.opacity = 1.0
        self._update(self.overlay)
        if getattr(self.ui, "liquid_ui", False):
            await asyncio.sleep(0.22)
            if (generation == self.generation and not self.closing and self._mounted()
                    and not getattr(self.ui, "_stopped", False)):
                self.panel.track_transform = False
                self._update(self.panel)

    async def open_menu(self, event: Any = None) -> None:
        """Await the opening endpoint, useful for native previews and tests."""
        if not self.is_open:
            self.open(event)
        if self.is_open and not self.closing:
            await self._animate_open(self.generation)

    def close(self, version: str | None = None) -> None:
        if self._native_panel is not None and self.is_open:
            self._pending_choice = version
            self.closing = True
            if self._native_panel.opened:
                self._native_panel.motion_epoch += 1
            self._native_panel.opened = False
            self._update(self._native_panel)
            return
        if not self.is_open or self.closing:
            return
        self.closing = True
        self.generation += 1
        self.page.run_task(self._finish_close, version)

    async def close_menu(self, version: str | None = None) -> None:
        """Close directly without scheduling another coroutine."""
        if self._native_panel is not None:
            self.close(version)
            return  # Client completion, never wall-clock delays, retires it.
        if not self.is_open or self.closing:
            return
        self.closing = True
        self.generation += 1
        await self._finish_close(version)

    async def _finish_close(self, version: str | None = None) -> None:
        # 退出动画后移除覆盖层再调用选择回调；页面已离开时只收尾，不回写新页面。
        if not self.is_open:
            return
        generation = self.generation
        if self.panel is not None and self._mounted():
            if getattr(self.ui, "liquid_ui", False):
                self.panel.track_transform = True
            # When screen edges force a long travel, move and shrink together:
            # their convex interpolation cannot sweep outside either endpoint.
            # A roomy row retains the independently eased curved return.
            edge_clamped = abs(self.path_dx) > 16.0 or abs(self.path_dy) > 24.0
            self.x_carrier.animate_offset = ft.Animation(
                CLOSE_MS if edge_clamped else 280, ft.AnimationCurve.EASE_IN_OUT_CUBIC)
            self.y_carrier.animate_offset = ft.Animation(
                CLOSE_MS, ft.AnimationCurve.EASE_IN_OUT_CUBIC if edge_clamped
                else ft.AnimationCurve.EASE_IN_OUT_QUAD)
            self.x_carrier.offset = ft.Offset(self.path_dx / self.menu_width, 0)
            self.y_carrier.offset = ft.Offset(0, self.path_dy / self.menu_height)
            self.panel.animate = ft.Animation(CLOSE_MS, ft.AnimationCurve.EASE_IN_OUT_CUBIC)
            self.panel.width = self.panel.height = self.collapsed_size
            self.panel.border_radius = 8
            self.panel.animate_scale = ft.Animation(CLOSE_MS, ft.AnimationCurve.EASE_IN_OUT_CUBIC)
            self.panel.scale = ft.Scale(scale=self.collapsed_scale,
                                        alignment=ft.Alignment.TOP_RIGHT,
                                        filter_quality=ft.FilterQuality.MEDIUM)
            # Fade in step with the square morph, so its compact endpoint is
            # already invisible rather than a bright strip removed in one cut.
            self.panel.animate_opacity = ft.Animation(CLOSE_MS, ft.AnimationCurve.EASE_IN_OUT_CUBIC)
            self.panel.opacity = 0.0
            self.blur_layer.opacity = 1.0
            for item in self.items:
                item.animate_opacity = ft.Animation(110, ft.AnimationCurve.EASE_OUT_CUBIC)
                item.opacity = 0.0
            # Restore the unchanged source row during the return, not after
            # removing the popup. Both endpoints are sent in one client patch.
            self.row.animate = ft.Animation(CLOSE_MS, ft.AnimationCurve.EASE_OUT_CUBIC)
            self.row.bgcolor = self.ui.palette.card
            self._update()
            await asyncio.sleep((CLOSE_MS + 20) / 1000)
        if generation != self.generation or not self.is_open:
            return
        controls = self.host.controls if self.host is not None else self.page.overlay
        for index, control in enumerate(controls):
            if control is self.overlay:
                controls.pop(index)
                break
        self.is_open, self.closing = False, False
        if getattr(self.ui, "_active_ui_picker", None) is self:
            self.ui._active_ui_picker = None
        self._release_press(update=False)
        self.row.bgcolor = self.ui.palette.card
        self._update()
        # 关闭动画期间列表选项或外部设置可能已经变化。和 _native_settled 一样，必须在移除
        # 浮层后核对原值与当前页面，防止过期选择盖掉别处刚保存的设置。
        if (version in dict(self.choices) and self._same_context()
                and self.get_value() == self.original_version
                and not self.is_busy()
                and not getattr(self.ui, "_stopped", False)):
            self.on_select(version)

    def dispose(self, *, update: bool = True) -> None:
        # 立即解除弹层和活动引用，用于卸载/切换账号；此路径不提交尚未确认的选项。
        """Remove immediately; disconnected scene teardown can skip transport."""
        self.generation += 1
        controls = self.host.controls if self.host is not None else self.page.overlay
        for index, control in enumerate(controls):
            if control is self.overlay:
                controls.pop(index)
                break
        self.is_open, self.closing = False, False
        self._native_panel = None
        self._pending_choice = None
        if getattr(self.ui, "_active_ui_picker", None) is self:
            self.ui._active_ui_picker = None
        self._release_press(update=False)
        self.row.bgcolor = self.ui.palette.card
        if update:
            self._update()


def ui_version_selector(ui: Any) -> ft.Container:
    if not allowed(ui, "ui_style"):
        return ft.Container(visible=False)
    return StylePicker(ui).control


def dismiss_active_picker(ui: Any) -> bool:
    """Consume a back/resize action when it belongs to the transient menu."""
    picker = getattr(ui, "_active_ui_picker", None)
    if isinstance(picker, StylePicker) and picker.is_open:
        picker.close()
        return True
    return False


def dispose_active_picker(ui: Any, *, update: bool = True) -> bool:
    """Clear a menu before replacing or destroying its owning scene."""
    picker = getattr(ui, "_active_ui_picker", None)
    if isinstance(picker, StylePicker) and picker.is_open:
        picker.dispose(update=update)
        return True
    return False


__all__ = ["ui_version_selector", "dismiss_active_picker", "dispose_active_picker",
           "StylePicker", "UI_VERSION_CHOICES", "appearance_section"]
