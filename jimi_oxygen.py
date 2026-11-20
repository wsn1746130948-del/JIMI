"""Oxygen's five destinations. Hydrogen continues to own its original three-tab shell."""
from dataclasses import dataclass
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
    def select(tab):
        if ui.oxygen_active and not ui._secondary_stack and not ui._stopped and tab != ui.active_tab:
            ui.show_primary(tab)

    if ui._oxygen_dock_ready:
        dock = OxygenDock(selected_index=_index(ui), dark=ui.dark, accent=ui.palette.accent,
            liquid=ui.liquid_ui, style=ui.ui_version, expand=True,
            on_change=lambda e: select(TABS[e.index]) if 0 <= e.index < len(TABS) else None)
        return ft.Container(left=0, right=0, bottom=0, height=64, content=dock)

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


def show(ui, tab):
    if tab not in TABS:
        tab = "home"
    previous = ui.active_tab
    if previous == "life":
        from jimi_weather import leave
        leave(ui)
    if previous == "home":
        from jimi_oxygen_feed import leave_home
        leave_home(ui)
    elif previous == "search" and tab != previous:
        if ui.aurora_input is not None:
            ui.search_draft = str(ui.aurora_input.value or "")
        ui.set_aurora_focus(False)
        if ui._oxygen_search is not None:
            ui._oxygen_search.detach()
    if tab != "chat" and previous == "chat":
        ui.chat_epoch += 1
    ui.active_tab = tab
    ui._sync_search_ai_focus(tab=tab)
    ui._navigation_transitioning = False
    ui._last_press_source = None
    flag = {"life": "oxygen_life", "home": "oxygen_feed"}.get(tab, tab)
    if not ui.feature_enabled(flag):
        view = ft.Container(expand=True)
    elif tab == "home":
        from jimi_oxygen_feed import build
        view = build(ui)
    elif tab == "life":
        from jimi_weather import build as build_weather
        view = build_weather(ui)
    elif tab == "search":
        search = ui._primary_view(tab)
        view = assistant(ui).build(search) if ui.feature_enabled("oxygen_assistant") else search
    else:
        view = ui._primary_view(tab)
    ui.screen_host.content = view
    ui._sync_global_wallpaper(sync_compose=False)
    update_dock(ui, ui.bottom_nav)
    ui.bottom_nav.visible = True
    ui.page.update()
    if tab == "chat":
        ui.page.run_task(ui.refresh_contacts, False)
