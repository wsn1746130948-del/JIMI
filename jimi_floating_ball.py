"""App-owned shortcuts. Native code owns the gesture and animation frames."""
from __future__ import annotations

import weakref

import flet as ft

from jimi_ui_picker import appearance_section


MAX_SHORTCUTS = 6
PRIMARY = {
    "life": ("生活", "life", "oxygen_life"),
    "search": ("搜索", "search", "search"),
    "home": ("首页", "home", "oxygen_feed"),
    "chat": ("聊天", "chat", "chat"),
    "mine": ("我的", "person", "mine"),
}
EXTRA = {
    "account": ("账号", "person", "account", "open_account_page"),
    "appearance": ("外观", "palette", "appearance", "open_appearance_page"),
    "history": ("搜索记录", "history", "history", "open_history_page"),
    "favorites": ("收藏", "star", "favorites", "open_favorites_page"),
    "functions": ("功能管理", "apps", "functions", "open_functions_page"),
    "preferences": ("搜索偏好", "settings", "search_preferences", "open_search_preferences_page"),
    "storage": ("存储清理", "delete", "storage_cleanup", "open_storage_cleanup"),
    "plus": ("JIMI Plus", "star", "plus", "open_plus_page"),
    "feedback": ("意见与反馈", "feedback", "feedback", "open_feedback_page"),
}
ICONS = {
    "life": ft.Icons.SPA_OUTLINED, "search": ft.Icons.SEARCH_ROUNDED,
    "home": ft.Icons.HOME_OUTLINED, "chat": ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED,
    "person": ft.Icons.PERSON_OUTLINE_ROUNDED, "palette": ft.Icons.PALETTE_OUTLINED,
    "history": ft.Icons.HISTORY_ROUNDED, "star": ft.Icons.STAR_BORDER_ROUNDED,
    "apps": ft.Icons.APPS_ROUNDED, "settings": ft.Icons.SETTINGS_OUTLINED,
    "delete": ft.Icons.DELETE_OUTLINE_ROUNDED, "feedback": ft.Icons.FEEDBACK_OUTLINED,
}


def shortcut_ids(settings, oxygen):
    """Keep saved choices across mode switches, including an explicitly empty list."""
    raw = settings.get("floating_ball_targets")
    if not isinstance(raw, list):
        return ["life", "search", "home", "chat", "mine"] if oxygen else ["chat", "search", "mine"]
    known = PRIMARY.keys() | EXTRA.keys()
    return list(dict.fromkeys(value for value in raw if isinstance(value, str) and value in known))[:MAX_SHORTCUTS]


class FloatingShortcuts:
    def __init__(self, ui):
        self.ui = weakref.proxy(ui)
        self.control = None

    def available(self):
        ui = self.ui
        tabs = ("life", "search", "home", "chat", "mine") if ui.oxygen_active else ("chat", "search", "mine")
        # Fixed navigation destinations retain their slots when remotely disabled.
        # show_primary applies the normal empty-page policy to their contents.
        return {**{key: PRIMARY[key] for key in tabs},
                **{key: value for key, value in EXTRA.items() if ui.feature_enabled(value[2])}}

    def sync(self, *, update=False):
        ui = self.ui
        if not getattr(ui, "_floating_ball_ready", False):
            return
        if self.control is None:
            from jimi_liquid_ui import native_controls
            native_controls()
            from jimi_liquid_glass import FloatingBall
            self.control = FloatingBall(on_action=self.handle)
        if self.control not in ui.page.overlay:
            ui.page.overlay.append(self.control)
        available = self.available()
        self.control.targets = [{"id": key, "label": available[key][0], "icon": available[key][1]}
            for key in shortcut_ids(ui.store.settings, ui.oxygen_active) if key in available]
        self.control.accent, self.control.dark = ui.palette.accent, ui.dark
        self.control.enabled = bool(ui.store.settings.get("floating_ball_enabled") is True
            and ui.phone and ui._startup_access_ready and not ui._stopped
            and ui.feature_enabled("appearance") and not ui._full_account_ban and not ui._policy_pending())
        if update:
            ui.page.update()

    def detach(self):
        if self.control is not None:
            self.control.enabled = False
            if self.control in self.ui.page.overlay:
                self.ui.page.overlay.remove(self.control)
            self.control = None

    def _save(self, name, value):
        ui = self.ui
        previous = dict(ui.store.settings)
        ui.store.settings[name] = value
        try:
            ui.store.save_settings()
        except OSError:
            ui.store.settings.clear()
            ui.store.settings.update(previous)
            ui.show_snack("设置保存失败，请检查存储空间", True)
            return False
        self.sync()
        return True

    def settings_card(self):
        ui = self.ui
        return ft.GestureDetector(on_tap=lambda _: self.open(), content=appearance_section(ui,
            ft.Row(controls=[ft.Text("悬浮球", size=14.5, expand=True, color=ui.palette.text),
                ft.Text("已开启" if ui.store.settings.get("floating_ball_enabled") is True else "已关闭",
                        size=13, color=ui.palette.subtext),
                ft.Icon(ft.Icons.CHEVRON_RIGHT_ROUNDED, color=ui.palette.subtext, size=20)]),
            height=56, padding=18))

    def handle(self, event):
        ui = self.ui
        action = str(getattr(event, "action", ""))
        if (ui._stopped or not ui.phone or not ui._startup_access_ready
                or ui._full_account_ban or ui._policy_pending() or ui._ui_switch_pending
                or ui._secondary_closing or ui.store.settings.get("floating_ball_enabled") is not True
                or not ui.feature_enabled("appearance")):
            return
        if action != "manage" and action not in self.available():
            return
        if action != "manage" and action not in shortcut_ids(ui.store.settings, ui.oxygen_active):
            return
        ui.close_dialog()
        entries = list(ui._secondary_stack)
        ui._clear_secondary_views(update=False)
        for entry in reversed(entries):
            ui._after_secondary_pop(entry)
        if action in PRIMARY:
            ui.show_primary(action)
        else:
            ui.show_primary("mine", animate=False)
            if action == "manage":
                self.open()
            else:
                getattr(ui, EXTRA[action][3])()

    def open(self, *, replace=False):
        ui = self.ui
        if not ui.feature_enabled("appearance") or ui._stopped:
            return
        selected = shortcut_ids(ui.store.settings, ui.oxygen_active)
        choices = self.available()
        body = ft.ListView(expand=True, spacing=12, padding=ft.Padding(18, 8, 18, 30))

        def enable(event):
            value = bool(event.control.value)
            if value and not getattr(ui, "_floating_ball_ready", False):
                event.control.value = False
                ui.show_snack("请安装包含悬浮球组件的新版客户端")
                ui.page.update()
                return
            if not self._save("floating_ball_enabled", value):
                event.control.value = not value
            ui.page.update()

        toggle = ft.Switch(value=ui.store.settings.get("floating_ball_enabled") is True,
                           active_color=ui.palette.accent, on_change=enable)
        body.controls.append(appearance_section(ui, ft.Row(controls=[
            ft.Text("悬浮球", color=ui.palette.text, expand=True), toggle])))
        body.controls.append(ft.Text("长按右下角悬浮球，拖到目标后松手切换。最下方的加号用于管理快捷入口。",
                                     size=13, color=ui.palette.subtext))

        def change(key, event):
            value = bool(event.control.value)
            chosen = list(shortcut_ids(ui.store.settings, ui.oxygen_active))
            if value:
                if len(chosen) >= MAX_SHORTCUTS:
                    event.control.value = False
                    ui.show_snack("最多添加六个快捷入口，请先移除一个")
                    ui.page.update()
                    return
                chosen.append(key)
            elif key in chosen:
                chosen.remove(key)
            if not self._save("floating_ball_targets", chosen):
                event.control.value = not value
            ui.page.update()

        body.controls.append(ft.Text("快捷入口", size=15, weight=ft.FontWeight.W_600, color=ui.palette.text))
        for key, (label, icon, *_) in choices.items():
            body.controls.append(appearance_section(ui, ft.Row(controls=[
                ft.Icon(ICONS[icon], size=23, color=ui.palette.accent),
                ft.Text(label, color=ui.palette.text, expand=True),
                ft.Switch(value=key in selected, active_color=ui.palette.accent,
                          on_change=lambda event, target=key: change(target, event))]), padding=14))
        ui.show_secondary(ft.Container(expand=True, bgcolor=ui.palette.bg, content=ft.Column(
            expand=True, spacing=0, controls=[ui.page_header("悬浮球", back=ui.go_back), body])),
            kind="appearance", replace=replace)
