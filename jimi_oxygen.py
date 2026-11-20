"""Oxygen's five destinations. Hydrogen continues to own its original three-tab shell."""
from dataclasses import dataclass
import asyncio
import time
import flet as ft

TABS = ("life", "search", "home", "chat", "mine")
LABELS = ("生活", "搜索", "首页", "聊天", "我的")
ICONS = (ft.Icons.SPA_OUTLINED, ft.Icons.SEARCH_ROUNDED, ft.Icons.HOME_OUTLINED,
         ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED, ft.Icons.PERSON_OUTLINE_ROUNDED)


@dataclass
class DockChange(ft.Event["OxygenDock"]):
    index: int = 2


@ft.control("JimiOxygenDock")
class OxygenDock(ft.LayoutControl):
    selected_index: int = 2
    accent: str = "#3478DF"
    dark: bool = False
    liquid: bool = False
    style: str = "legacy"
    on_change: ft.EventHandler[DockChange] | None = None


def _index(ui):
    return TABS.index(ui.active_tab) if ui.active_tab in TABS else 2


def build_dock(ui):
    ui._oxygen_dock_native = bool(ui._oxygen_dock_ready)
    def select(tab):
        if ui.oxygen_active and not ui._secondary_stack and not ui._stopped and tab != ui.active_tab:
            ui.show_primary(tab)

    if ui._oxygen_dock_ready:
        dock = OxygenDock(selected_index=_index(ui), dark=ui.dark, accent=ui.palette.accent,
            liquid=ui.liquid_ui, style=ui.ui_version, expand=True,
            on_change=lambda e: select(TABS[e.index]) if 0 <= e.index < len(TABS) else None)
        ui._oxygen_bottom_nav = ft.Container(left=0, right=0, bottom=0, height=64, content=dock)
        return ui._oxygen_bottom_nav

    # Older runtimes and desktop preview use Flet's client-side implicit animation.
    cells = []
    def tap(tab):
        if time.monotonic() < getattr(ui, "_oxygen_lock_until", 0):
            return
        if (tab == "home") != (ui.active_tab == "home"):
            ui._oxygen_lock_until = time.monotonic() + .22
        select(tab)

    for tab, label, icon in zip(TABS, LABELS, ICONS):
        cells.append(ft.Container(expand=True, alignment=ft.Alignment.CENTER,
            on_click=lambda _, dest=tab: tap(dest), border_radius=24,
            content=ft.Column(tight=True, spacing=1, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[ft.Icon(icon, size=20), ft.Text(label, size=10)])))
    bar = ft.Container(left=0, right=0, bottom=0, height=52,
        animate=ft.Animation(220, ft.AnimationCurve.EASE_OUT_CUBIC),
        content=ft.Row(spacing=0, controls=cells))
    update_dock(ui, bar)
    ui._oxygen_bottom_nav = bar
    return bar


def update_dock(ui, bar):
    if isinstance(bar.content, OxygenDock):
        bar.content.selected_index = _index(ui)
        bar.content.style = ui.ui_version
        bar.content.dark, bar.content.accent, bar.content.liquid = ui.dark, ui.palette.accent, ui.liquid_ui
        return
    flat = ui.active_tab == "home"
    bar.margin = ft.Margin(0, 0, 0, 0) if flat else ft.Margin(12, 0, 12, 9)
    bar.border_radius = 0 if flat else 10 if ui.millennium_ui else 26
    bar.bgcolor = ui.palette.card
    bar.shadow = None if flat else ft.BoxShadow(blur_radius=12, color="#22000000", offset=ft.Offset(0, 3))
    for tab, cell in zip(TABS, bar.content.controls):
        selected = ui.active_tab == tab
        cell.bgcolor = ft.Colors.with_opacity(.12, ui.palette.accent) if selected else None
        for glyph in cell.content.controls:
            glyph.color = ui.palette.accent if selected else ui.palette.text


def detach(ui):
    ui._oxygen_scenes = None
    from jimi_weather import dispose as dispose_weather
    dispose_weather(ui)
    from jimi_oxygen_feed import dispose
    dispose(ui)
    if ui._oxygen_search is not None:
        ui._oxygen_search.detach()
        ui._oxygen_search = None


def assistant(ui):
    if ui._oxygen_search is None:
        from jimi_oxygen_search import OxygenSearch
        ui._oxygen_search = OxygenSearch(ui)
    return ui._oxygen_search


def favorites(ui, chat_cards, search_cards, *, replace):
    from jimi_oxygen_feed import saved_view
    if not replace:
        ui._oxygen_favorites_tab = 0
    selected = getattr(ui, "_oxygen_favorites_tab", 0)
    body = ft.Container(expand=True)
    buttons = []
    pages = {}

    def choose(index, *, refresh=True):
        if index not in pages:
            if index == 0:
                pages[index] = saved_view(ui, prefix=chat_cards)
            else:
                pages[index] = (ft.ListView(expand=True, padding=16, spacing=10, controls=search_cards)
                    if search_cards else ui.empty_state(ft.Icons.STAR_BORDER_ROUNDED, "暂无搜索收藏",
                        "收藏的搜索结果和小基米回答会出现在这里"))
        ui._oxygen_favorites_tab = index
        body.content = pages[index]
        for i, button in enumerate(buttons):
            button.bgcolor = ft.Colors.with_opacity(.12, ui.palette.accent) if i == index else None
            button.content.color = ui.palette.accent if i == index else ui.palette.subtext
        if refresh:
            ui.page.update()

    for i, title in enumerate(("我的收藏", "搜索收藏")):
        buttons.append(ft.Container(expand=True, alignment=ft.Alignment.CENTER, height=42, border_radius=18,
            on_click=lambda _, index=i: choose(index), content=ft.Text(title, weight=ft.FontWeight.W_600)))
    choose(selected, refresh=False)
    return ft.Column(expand=True, spacing=6, controls=[
        ft.Container(padding=ft.Padding(16, 0, 16, 0), content=ft.Row(controls=buttons)), body])


class _Scenes:
    """Five bounded page slots; Flutter owns every animation frame.

    Keep chat/search/mine mounted for their drafts and scroll state. Weather
    and media pages survive the outgoing slide, then release their controls.
    """

    def __init__(self, ui, key, tab):
        from jimi_liquid_ui import primary_pages
        self.key = key
        self.native = ui._native_direct_primary_motion
        self.current = tab
        self.generation = 0
        self.pending = None
        self.mine_key = None
        self.panes = {name: ft.Container(expand=True, content=ft.Semantics(hidden=name != tab),
            offset=None if self.native else ft.Offset(0 if name == tab else 2, 0)) for name in TABS}
        if self.native:
            self.host = primary_pages(expand=True, controls=list(self.panes.values()),
                selected_index=TABS.index(tab), animate=False,
                advanced_material=ui.advanced_material_active,
                on_settled=lambda e: self.settle(ui) if self.live(ui)
                    and e.control is self.host and e.index == TABS.index(ui.active_tab) else None)
        else:
            self.blocker = ft.Container(left=0, top=0, right=0, bottom=0,
                visible=False, bgcolor="#00000000", on_click=lambda _: None)
            self.host = ft.Stack(expand=True, fit=ft.StackFit.EXPAND,
                clip_behavior=ft.ClipBehavior.HARD_EDGE,
                controls=[*self.panes.values(), self.blocker])

    def live(self, ui):
        return (not ui._stopped and ui.oxygen_active and getattr(ui, "_oxygen_scenes", None) is self
                and ui.screen_host.content is self.host)

    def release_inactive(self, ui):
        # Never remove an outgoing canvas before the native slide has finished.
        changed = False
        for name in ("life", "home"):
            if name == ui.active_tab:
                continue
            if name == "life":
                from jimi_weather import leave
                leave(ui)
            else:
                from jimi_oxygen_feed import leave_home
                leave_home(ui)
            changed |= self.panes[name].content.content is not None
            self.panes[name].content.content = None
        return changed

    def settle(self, ui):
        if not self.live(ui):
            return
        ui._navigation_transitioning = False
        changed = not self.native and self.blocker.visible
        if not self.native:
            self.blocker.visible = False
        changed |= self.release_inactive(ui)
        if changed:
            ui.screen_host.update()
        ui._flush_primary_content()
        ui._performance.schedule()
        pending, self.pending = self.pending, None
        if pending and pending != ui.active_tab and not ui._secondary_stack:
            ui.show_primary(pending)

    async def slide(self, ui, old, target, direction, generation):
        # Compatibility clients use Flutter implicit offset animation too;
        # Python sends the endpoints, never individual intermediate frames.
        await asyncio.sleep(.018)
        if not self.live(ui) or generation != self.generation:
            return
        for name, pane in self.panes.items():
            if name in (old, target):
                pane.animate_offset = ft.Animation(330, ft.AnimationCurve.EASE_OUT_QUART)
                pane.offset = ft.Offset(0 if name == target else -direction, 0)
        ui.screen_host.update()
        await asyncio.sleep(.35)
        if not self.live(ui) or generation != self.generation:
            return
        for name, pane in self.panes.items():
            if name != target:
                pane.animate_offset = None
                pane.offset = ft.Offset(2, 0)
        self.settle(ui)


def _scene_key(ui):
    return (id(ui.screen_host), ui._cache_scope(), ui.ui_version, ui.dark, ui.palette.accent,
        ui.advanced_material_active, ui._native_direct_primary_motion,
        ui._header_viewport_ready, tuple(sorted(ui._feature_flags.flags.items())))


def _view(ui, tab):
    flag = {"life": "oxygen_life", "home": "oxygen_feed"}.get(tab, tab)
    if not ui.feature_enabled(flag):
        return ft.Container(expand=True)
    if tab == "home":
        from jimi_oxygen_feed import build
        return build(ui)
    if tab == "life":
        from jimi_weather import build
        return build(ui)
    if tab == "search":
        search = ui._primary_view(tab)
        return assistant(ui).build(search) if ui.feature_enabled("oxygen_assistant") else search
    return ui._primary_view(tab)


def show(ui, tab, *, animate=True):
    if tab not in TABS:
        tab = "home"
    state = getattr(ui, "_oxygen_scenes", None)
    if (animate and state is not None and state.live(ui) and not state.native
            and ui._navigation_transitioning and state.current != tab):
        # Old clients cannot retarget an implicit transform at its exact painted
        # position. Coalesce to one latest destination instead of snapping it.
        state.pending = tab
        return
    previous = ui.active_tab
    if previous == "search" and tab != previous:
        if ui.aurora_input is not None:
            ui.search_draft = str(ui.aurora_input.value or "")
        ui.set_aurora_focus(False)
    if tab != "chat" and previous == "chat":
        ui.chat_epoch += 1
    key = _scene_key(ui)
    state = getattr(ui, "_oxygen_scenes", None)
    reset = state is None or state.key != key or ui.screen_host.content is not state.host
    if reset:
        from jimi_weather import leave
        from jimi_oxygen_feed import leave_home
        leave(ui)
        leave_home(ui)
        if ui._oxygen_search is not None:
            ui._oxygen_search.detach()
        state = ui._oxygen_scenes = _Scenes(ui, key, tab)
        ui._navigation_generation += 1
        ui._primary_stack = None
        ui._primary_motion_scopes = {}
        ui._primary_parked = set()
        ui._primary_blocker = None
        ui._primary_panes = state.panes
        ui._primary_scene_key = None
        ui.screen_host.content = state.host
    old = state.current
    state.pending = None
    ui.active_tab = tab
    pane = state.panes[tab]
    mine_key = (ui.phone, ui.session.get("nickname"), ui.session.get("avatar"))
    if pane.content.content is None or (tab == "mine" and state.mine_key != mine_key):
        pane.content.content = _view(ui, tab)
        if tab == "mine":
            state.mine_key = mine_key
    ui._sync_search_ai_focus(tab=tab)
    moving = bool(animate and not reset and old != tab)
    state.current = tab
    state.generation += 1
    ui._primary_current = pane
    ui._navigation_transitioning = moving
    ui._last_press_source = None
    for name, wrapper in state.panes.items():
        wrapper.content.hidden = name != tab
    direction = 1 if TABS.index(tab) > TABS.index(old) else -1
    if state.native:
        state.host.animate = moving
        state.host.selected_index = TABS.index(tab)
    else:
        state.blocker.visible = moving
        for name, wrapper in state.panes.items():
            wrapper.animate_offset = None
            wrapper.offset = ft.Offset(direction if moving and name == tab else
                0 if name == (old if moving else tab) else 2, 0)
    scene = getattr(ui, "_scene_host", None)
    if getattr(scene, "_c", "") == "JimiSceneStack":
        scene.platform_primary = False
        scene.advanced_material = ui.advanced_material_active
        scene.liquid_scroll = ui.liquid_ui
    ui._sync_global_wallpaper(sync_compose=False)
    if (ui.bottom_nav is not getattr(ui, "_oxygen_bottom_nav", None)
            or bool(getattr(ui, "_oxygen_dock_native", False)) != bool(ui._oxygen_dock_ready)):
        ui.bottom_nav = build_dock(ui)
        ui.root_stack.controls[1] = ui.bottom_nav
    update_dock(ui, ui.bottom_nav)
    ui.bottom_nav.visible = True
    ui.page.update()
    if moving and not state.native:
        ui.page.run_task(state.slide, ui, old, tab, direction, state.generation)
    elif not moving:
        state.settle(ui)
    if tab == "chat":
        ui.page.run_task(ui.refresh_contacts, False)
