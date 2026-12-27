"""Oxygen's five destinations. Hydrogen continues to own its original three-tab shell."""
from contextvars import ContextVar
from dataclasses import dataclass
import asyncio
import time
import flet as ft

from jimi_ui_components import favorite_list_view

# 三列按位置对应，Dart 的 oxygen_dock.dart 发回的也是下标。改顺序要同步原生端、
# 默认首页下标和滑动方向。业务层用名称，避免把 Hydrogen 的三个位置套到这里。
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


def select_destination(ui, tab):
    if (not ui.oxygen_active or ui._secondary_stack or ui._stopped or tab not in TABS
            or (ui.liquid_ui and ui._navigation_transitioning)):
        return
    if ui.active_tab == "search":
        ui.restore_search_home()
    if tab != ui.active_tab:
        ui.show_primary(tab)


def build_dock(ui):
    ui._oxygen_dock_native = bool(ui._oxygen_dock_ready)
    def select(tab):
        ft.context.mark_update_called()
        select_destination(ui, tab)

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
    if scenes := getattr(ui, "_oxygen_scenes", None):
        scenes.cancel_timeout()
    ui._oxygen_scenes = None
    if prompt := getattr(ui, "_oxygen_grant_prompt", None):
        prompt[2]()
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
        if refresh and ui._oxygen_favorites_tab == index:
            ft.context.mark_update_called()
            return
        if index not in pages:
            if index == 0:
                pages[index] = saved_view(ui, prefix=chat_cards)
            else:
                pages[index] = (favorite_list_view(search_cards)
                    if search_cards else ui.empty_state(ft.Icons.STAR_BORDER_ROUNDED, "暂无搜索收藏",
                        "收藏的搜索结果和小基米回答会出现在这里"))
        ui._oxygen_favorites_tab = index
        body.content = pages[index]
        for i, button in enumerate(buttons):
            button.bgcolor = ft.Colors.with_opacity(.12, ui.palette.accent) if i == index else None
            button.content.color = ui.palette.accent if i == index else ui.palette.subtext
        if refresh:
            ui.page.update(body, *buttons)

    for i, title in enumerate(("我的收藏", "搜索收藏")):
        buttons.append(ft.Container(expand=True, alignment=ft.Alignment.CENTER, height=42, border_radius=18,
            on_click=lambda _, index=i: choose(index), content=ft.Text(title, weight=ft.FontWeight.W_600)))
    choose(selected, refresh=False)
    return ft.Column(expand=True, spacing=6, controls=[
        ft.Container(padding=ft.Padding(16, 0, 16, 0), content=ft.Row(controls=buttons)), body])


_slide_slot_ids = ContextVar("oxygen_slide_slot_ids", default=frozenset())


class _SlideSlot(ft.Semantics):
    """Only stop *parent* diffs at the page boundary during a dock switch."""

    def is_isolated(self):
        return id(self) in _slide_slot_ids.get() or super().is_isolated()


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
        self.refresh_chat = False
        self.settle_timeout = None
        # 每页外层处理位移，内层 Semantics 管读屏与页面内容。局部更新只隔离已经挂载的内层，
        # 这样底栏变化时无需递归比较所有离屏卡片，离屏控件仍保有输入草稿和滚动状态。
        slot_type = _SlideSlot if self.native and ui.liquid_ui else ft.Semantics
        # A hidden accessibility node still builds its child. Empty slots
        # must be invisible until their first real page is ready, otherwise
        # Flet paints an ErrorControl during the slide into an unloaded page.
        self.panes = {name: ft.Container(expand=True, content=slot_type(hidden=name != tab, visible=False),
            offset=None if self.native else ft.Offset(0 if name == tab else 2, 0)) for name in TABS}
        music_enabled = getattr(ui, "_life_music_ready", False) and ui.feature_enabled("oxygen_music")
        if self.native:
            def settled(event):
                # Delayed/duplicate callbacks have no state to publish. Real
                # completions patch their affected slots explicitly in settle().
                ft.context.mark_update_called()
                if (self.live(ui) and ui._navigation_transitioning and event.control is self.host
                        and event.index == TABS.index(ui.active_tab)):
                    self.settle(ui)

            self.host = primary_pages(expand=True, controls=list(self.panes.values()),
                selected_index=TABS.index(tab), animate=False,
                advanced_material=ui.advanced_material_active,
                **({"music_scope": ui._cache_scope()} if music_enabled else {}),
                on_settled=settled)
        else:
            self.blocker = ft.Container(left=0, top=0, right=0, bottom=0,
                visible=False, bgcolor="#00000000", on_click=lambda _: None)
            self.host = ft.Stack(expand=True, fit=ft.StackFit.EXPAND,
                clip_behavior=ft.ClipBehavior.HARD_EDGE,
                controls=[*self.panes.values(), self.blocker])
            if music_enabled:
                from jimi_liquid_glass import MusicHost
                self.host = MusicHost(expand=True, music_scope=ui._cache_scope(), content=self.host)

    def live(self, ui):
        return (not ui._stopped and ui.oxygen_active and getattr(ui, "_oxygen_scenes", None) is self
                and ui.screen_host.content is self.host)

    def publish_slide(self, ui, old):
        # Flet sends one patch per update target in order. Send the new page
        # index, accessibility flags and dock before diffing long lists. Only
        # mounted, unchanged page roots qualify; new roots must mount normally.
        # Never compare Flet dataclasses for equality: that walks the whole tree.
        slots = (pane.content for pane in self.panes.values())
        mounted = frozenset(id(slot) for slot in slots
                            if slot.content is not None and slot.content.parent is slot)
        visible = (self.panes[self.current].content, self.panes[old].content)
        token = _slide_slot_ids.set(mounted)
        try:
            # Direct updates still visit both visible subtrees. Parked pages
            # retain their dirty fields until a normal update or their next slide.
            ui.page.update(self.host, ui.bottom_nav, *(slot for slot in visible if id(slot) in mounted))
        finally:
            _slide_slot_ids.reset(token)

    def needs_content(self, ui, tab):
        if self.panes[tab].content.content is None:
            return True
        return tab == "mine" and self.mine_key != (ui.phone, ui.session.get("nickname"), ui.session.get("avatar"))

    def populate(self, ui, tab):
        if not self.needs_content(ui, tab):
            return False
        self.panes[tab].content.content = _view(ui, tab)
        self.panes[tab].content.visible = True
        if tab == "mine":
            self.mine_key = (ui.phone, ui.session.get("nickname"), ui.session.get("avatar"))
        return True

    def mount_selected(self, ui, tab):
        if not self.populate(ui, tab):
            return False
        if tab == "search":
            ui._sync_search_ai_focus(tab=tab)
        return True

    # show 把首帧让给导航动画后才调这里。切到另一页又切回也可能同名，必须比对代次；
    # 还要核对宿主，切账号或换主题后旧场景仍可能收到上次排队的回调。
    async def load_selected(self, ui, tab, generation):
        if (self.live(ui) and self.current == tab and self.generation == generation
                and self.mount_selected(ui, tab)):
            self.panes[tab].update()

    def cancel_timeout(self):
        if self.settle_timeout is not None:
            self.settle_timeout.cancel()
            self.settle_timeout = None

    # 原生动画结束通常走 settled。宿主若没上报，超时也要解锁交互；
    # 等待期是故障兜底，调整动画时长应先找原生控件，不能靠改这里控制速度。
    async def settle_if_unreported(self, ui, generation):
        await asyncio.sleep(1.2)
        if self.live(ui) and self.generation == generation and ui._navigation_transitioning:
            self.settle_timeout = None
            self.settle(ui)

    def release_inactive(self, ui):
        # Never remove an outgoing canvas before the native slide has finished.
        released = []
        for name in ("life", "home"):
            slot = self.panes[name].content
            if name == ui.active_tab or slot.content is None:
                continue
            if name == "life":
                from jimi_weather import leave
                leave(ui)
            else:
                from jimi_oxygen_feed import leave_home
                leave_home(ui)
            slot.content = None
            slot.visible = False
            released.append(slot)
        return released

    def settle(self, ui):
        if not self.live(ui):
            return
        self.cancel_timeout()
        ui._navigation_transitioning = False
        unblock = not self.native and self.blocker.visible
        if not self.native:
            self.blocker.visible = False
        changed = []
        # 异步装载和动画结束可能先后互换。mount_selected 内的 needs_content 让先到者负责建页，
        # 后到者不重复挂载。此处再回收离场页面，避免媒体画面在滑出途中提前消失。
        if self.mount_selected(ui, ui.active_tab):
            changed.append(self.panes[ui.active_tab].content)
        changed.extend(self.release_inactive(ui))
        if not self.native and (unblock or changed):
            ui.screen_host.update()  # Also commits the compatibility track's final offsets.
        elif changed:
            ui.page.update(*changed)
        ui._flush_primary_content()
        if self.refresh_chat and ui.active_tab == "chat":
            self.refresh_chat = False
            ui.page.run_task(ui.refresh_contacts, False)
        ui._performance.schedule()
        pending, self.pending = self.pending, None
        if pending and pending != ui.active_tab and not ui._secondary_stack:
            ui.show_primary(pending)
        elif ui.active_tab == "home" and getattr(ui, "_oxygen_feed", None) is not None:
            ui._oxygen_feed.select_video()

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


# 这个元组决定整套页面能否复用。增加影响所有页面结构的选项时检查这里；
# 昵称、头像等局部变更走 needs_content 的 mine_key，避免为一张名片重建整个壳。
def _scene_key(ui):
    return (id(ui.screen_host), ui._cache_scope(), ui.ui_version, ui.dark, ui.palette.accent,
        ui.advanced_material_active, ui._native_direct_primary_motion,
        ui._header_viewport_ready, getattr(ui, "_life_music_ready", False),
        tuple(sorted(ui._feature_flags.flags.items())))


# 每个页签都会留一个位置。远程关闭功能时只给空内容，维持底栏、手势及原生索引对应。
# 搜索复用主程序页面，在允许小基米时才额外包上可横滑的会话层。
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
    if state is not None:
        state.cancel_timeout()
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
    moving = bool(animate and not reset and old != tab)
    # 将切换分成两个动作：先发布目标下标和底栏，随后才构造缺失的页面。
    # 只有原生液态滑动走延迟装载；首次建壳及兼容路径要在完整更新前备好页面。
    glass_slide = moving and state.native and ui.liquid_ui
    deferred = glass_slide and state.needs_content(ui, tab)
    if not deferred:
        state.populate(ui, tab)
    if not (deferred and tab == "search"):
        ui._sync_search_ai_focus(tab=tab)
    state.current = tab
    state.refresh_chat = tab == "chat"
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
    if not glass_slide:
        ui._sync_global_wallpaper(sync_compose=False)
    new_dock = (ui.bottom_nav is not getattr(ui, "_oxygen_bottom_nav", None)
                or bool(getattr(ui, "_oxygen_dock_native", False)) != bool(ui._oxygen_dock_ready))
    if new_dock:
        ui.bottom_nav = build_dock(ui)
        ui.root_stack.controls[1] = ui.bottom_nav
    update_dock(ui, ui.bottom_nav)
    ui.bottom_nav.visible = True
    # 首次换上新的导航控件要从页面根挂载。已有底栏才可以仅发送受影响的子树，
    # 否则更新会指向客户端尚未认识的控件。
    partial = glass_slide and not new_dock
    ui._floating_shortcuts.reposition(update=partial)
    if partial:
        state.publish_slide(ui, old)
    else:
        ui.page.update()
    if deferred:
        ui.page.run_task(state.load_selected, ui, tab, state.generation)
    if glass_slide:
        state.settle_timeout = ui.page.run_task(state.settle_if_unreported, ui, state.generation)
    if moving and not state.native:
        ui.page.run_task(state.slide, ui, old, tab, direction, state.generation)
    elif not moving:
        state.settle(ui)
