"""Offline reference-preservation tests for the fourth presentation."""

from __future__ import annotations

import copy
import sys
import unittest
from dataclasses import fields, is_dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import flet as ft
import jimi_liquid_ui as design
import test_liquid_contacts as contact_fixtures


def walk(root):
    pending, seen = [root], set()
    while pending:
        node = pending.pop()
        if not isinstance(node, ft.BaseControl) or id(node) in seen:
            continue
        seen.add(id(node))
        yield node
        if is_dataclass(node):
            for item in fields(node):
                if not item.init or item.name.startswith(("_", "on_")) or item.name in {"data", "key", "ref"}:
                    continue
                child = getattr(node, item.name, None)
                if isinstance(child, ft.BaseControl):
                    pending.append(child)
                elif isinstance(child, (list, tuple)):
                    pending.extend(value for value in child if isinstance(value, ft.BaseControl))


class PresentationUI:
    """Only local controls and callback recording; no application startup."""

    def __init__(self, dark=False):
        self.dark = dark
        self.palette = design.apply_palette(SimpleNamespace(dark=dark, accent="#2563EB"))
        self.events = []
        self.page = SimpleNamespace(width=390, height=844, run_task=self.run_task)
        self.session = {"nickname": "现有昵称", "avatar": "", "phone": "offline"}
        self.phone = "offline"
        self.navigation_style = "orb"
        self.search_draft = "保留现有输入"
        self.aurora_generation = 4
        self.aurora_active = False
        self._aurora_phase = 0.2
        self.ai_context = [{"role": "user", "content": "现有问题"}]
        self.current_ai_record = {"id": "existing"}

    def run_task(self, handler, *args):
        self.events.append(("task", handler, args))

    def _press_feedback(self, surface, action):
        return ft.Container(content=ft.GestureDetector(content=surface, on_tap=action),
                            on_click=action)

    def _primary_navigation_clearance(self):
        return 112

    def avatar(self, name, path, radius=24, is_group=False):
        return ft.Container(width=radius * 2, height=radius * 2, content=ft.Text(name))

    def _chat_display_name(self, item):
        return item.get("nickname") or "用户"

    def open_chat(self, item, is_group):
        self.events.append(("chat", item, is_group))

    def open_account_page(self, _=None):
        self.events.append("account")

    def open_appearance_page(self, _=None):
        self.events.append("appearance")

    def open_history_page(self, _=None):
        self.events.append("history")

    def open_favorites_page(self, _=None):
        self.events.append("favorites")

    def open_storage_cleanup(self, _=None):
        self.events.append("cleanup")

    def open_policies_page(self, _=None):
        self.events.append("policies")

    async def check_mobile_update(self, _=None):
        pass

    def activate_search_input(self, _=None):
        self.events.append("focus")

    async def dismiss_search_input(self, _=None):
        pass

    def set_aurora_focus(self, active):
        self.events.append(("aurora", active))

    async def perform_normal_search(self, _=None):
        pass

    async def perform_ai_search(self, _=None):
        pass

    def aurora_gradient(self, phase):
        return ft.SweepGradient(colors=["#2563EB", "#22D3EE", "#A765FF", "#2563EB"],
                                rotation=phase)

    def _ui_version_selector(self):
        return ft.Container(data="existing-style-selector", content=ft.Text("界面风格"))

    def wallpaper_settings_card(self):
        return ft.Container(data="existing-wallpaper-settings", content=ft.Text("应用照片背景"))

    def app_icon_settings_card(self):
        return ft.Container(data="existing-icon-settings", content=ft.Text("应用图标"))

    def change_dark_mode(self, value):
        self.events.append(("dark", value))

    def change_accent(self, value):
        self.events.append(("accent", value))

    def change_navigation_style(self, value):
        self.events.append(("navigation", value))

    def go_back(self, _=None):
        self.events.append("back")

    def show_secondary(self, view, **kwargs):
        self.secondary = view, kwargs


class LiquidPresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.glass, cls.tabs, cls.capability = design.native_controls()

    def test_mine_profile_path_and_existing_actions_survive(self):
        ui = PresentationUI()
        root = design.mine_page(ui, "offline-version")
        self.assertIsInstance(ui._mine_profile_card, self.glass)
        profile = ui._mine_profile_card
        self.assertIsInstance(profile.content, ft.Row)
        profile.content.controls[0] = ui.avatar("新昵称", "", radius=32)
        profile.content.controls[1].content.controls[0].value = "新昵称"
        self.assertIn("新昵称", [control.value for control in walk(root) if isinstance(control, ft.Text)])
        menus = [control for control in walk(root) if isinstance(control, ft.Container)
                 and callable(control.on_click)
                 and isinstance(control.content, ft.GestureDetector)]
        for control in menus:
            control.on_click(SimpleNamespace(control=control))
        self.assertIn("account", ui.events)
        self.assertIn("appearance", ui.events)
        self.assertIn("history", ui.events)
        self.assertIn("favorites", ui.events)
        self.assertIn("cleanup", ui.events)
        self.assertTrue(any(event[0] == "task" for event in ui.events if isinstance(event, tuple)))

    def test_search_decoration_keeps_all_input_and_focus_objects(self):
        ui = PresentationUI()
        field = ft.TextField(value="业务草稿", on_focus=ui.activate_search_input,
                             on_submit=lambda _: ui.run_task(ui.perform_normal_search))
        glow = ft.Container(gradient=ui.aurora_gradient(0.0))
        inner = ft.Container(content=field, bgcolor=ui.palette.input)
        shell = ft.Container(height=62, border_radius=21,
                             content=ft.Stack(controls=[glow, inner]))
        box = ft.Container(content=shell)
        ui.aurora_input, ui.aurora_border, ui.aurora_color_border = field, shell, glow
        focus, submit = field.on_focus, field.on_submit
        self.assertIs(design.decorate_search_box(ui, box), box)
        self.assertIs(ui.aurora_border, shell)
        self.assertIs(ui.aurora_input, field)
        self.assertIs(ui.aurora_color_border, glow)
        self.assertIs(field.on_focus, focus)
        self.assertIs(field.on_submit, submit)
        self.assertEqual(field.value, "业务草稿")
        self.assertIs(shell.content.controls[0], glow)
        self.assertIsInstance(shell.content.controls[1], self.glass)
        self.assertIsNone(shell.content.controls[1].blur)
        self.assertEqual(shell.content.controls[1].left, 3)
        self.assertEqual(shell.content.controls[1].border_radius, 18)
        design.decorate_search_box(ui, box)
        self.assertEqual(len(shell.content.controls), 3)
        field.on_focus(SimpleNamespace(control=field))
        field.on_submit(SimpleNamespace(control=field))
        self.assertIn("focus", ui.events)
        self.assertEqual(ui.events[-1][1], ui.perform_normal_search)

    def test_message_normalization_preserves_data_handlers_and_children(self):
        ui = PresentationUI()
        text, stamp = ft.Text("原消息\n第二行"), ft.Text("12:30", size=9.5, no_wrap=True)
        callback = lambda _: ui.events.append("message-action")
        message_data = {"id": "saved", "type": "text"}
        bubble = ft.Container(key="existing-anchor", data=message_data, bgcolor=ui.palette.card,
            padding=10, border_radius=ft.BorderRadius(17, 17, 17, 7), on_long_press=callback,
            content=ft.Column(controls=[text, stamp]))
        image = ft.Image(src="offline.png")
        field = ft.TextField(value="现有聊天草稿")
        list_view = ft.ListView(controls=[bubble, image])
        root = ft.Container(expand=True, content=ft.Column(controls=[list_view, field]))
        self.assertIs(design.normalize_tree(ui, root), root)
        converted = list_view.controls[0]
        self.assertIsInstance(converted, self.glass)
        self.assertIs(converted.content, bubble.content)
        self.assertIs(converted.content.controls[0], text)
        self.assertIs(converted.content.controls[1], stamp)
        self.assertIs(converted.data, message_data)
        self.assertIs(converted.on_long_press, callback)
        self.assertEqual(converted.key, "existing-anchor")
        self.assertIs(list_view.controls[1], image)
        self.assertIs(root.content.controls[1], field)
        self.assertEqual(field.value, "现有聊天草稿")
        self.assertEqual(text.value, "原消息\n第二行")
        converted.on_long_press(SimpleNamespace(control=converted))
        self.assertEqual(ui.events, ["message-action"])
        design.normalize_tree(ui, root)
        self.assertIs(list_view.controls[0], converted)

    def test_appearance_preserves_preference_callbacks_and_wallpaper_row(self):
        ui = PresentationUI()
        before_context, before_record = ui.ai_context, ui.current_ai_record
        design.appearance_page(ui, replace=True, accent_choices={"海蓝": "#2563EB", "紫色": "#7C3AED"})
        root, options = ui.secondary
        self.assertEqual(options["kind"], "appearance")
        self.assertTrue(options["replace"])
        self.assertFalse(options["animate"])
        self.assertIs(ui.ai_context, before_context)
        self.assertIs(ui.current_ai_record, before_record)
        controls = list(walk(root))
        self.assertTrue(any(control.data == "existing-wallpaper-settings" for control in controls))
        self.assertTrue(any(control.data == "existing-style-selector" for control in controls))
        labels = [control.value for control in controls if isinstance(control, ft.Text)]
        for navigation_label in ("底部导航栏样式", "悬浮方块", "独立圆球"):
            self.assertNotIn(navigation_label, labels)
        switch = next(control for control in controls if isinstance(control, ft.Switch))
        switch.value = True
        switch.on_change(SimpleNamespace(control=switch))
        self.assertIn(("dark", True), ui.events)
        for control in controls:
            if isinstance(control, ft.Container) and control.tooltip == "紫色":
                control.on_click(SimpleNamespace(control=control))
        self.assertIn(("accent", "#7C3AED"), ui.events)
        self.assertFalse(any(isinstance(event, tuple) and event[0] == "navigation"
                             for event in ui.events))
        self.assertEqual(ui.navigation_style, "orb")

    def test_contact_snapshot_and_native_surface_keep_original_payload(self):
        ui = PresentationUI()
        item = {"phone": "offline-friend", "nickname": "好友", "last_msg": "现有消息",
                "unread_count": 3, "mention_count": 2}
        original = dict(item)
        control = design.contact_card(ui, item, False)
        self.assertEqual(item, original)
        self.assertIsInstance(control.content.content, self.glass)
        control.on_click(SimpleNamespace(control=control))
        self.assertEqual(ui.events[-1], ("chat", original, False))
        self.assertIsNot(ui.events[-1][1], item)

    def test_palette_and_wallpaper_do_not_change_saved_accent_or_font(self):
        for dark in (False, True):
            with self.subTest(dark=dark):
                ui = PresentationUI(dark)
                text = ft.Text("中文文字", font_family="existing-font")
                design.normalize_tree(ui, text)
                self.assertEqual(text.font_family, "existing-font")
                self.assertEqual(ui.palette.accent, "#2563EB")
                self.assertEqual(ui.palette.bg, "#121212" if dark else "#FAFAFA")
                artwork = design.wallpaper_art(ui)
                self.assertFalse(any(isinstance(control, self.glass) for control in walk(artwork)))
                self.assertTrue(any(isinstance(control, ft.Container) and control.gradient is not None
                                    for control in walk(artwork)))


class LiquidAppearanceNavigationTests(unittest.TestCase):
    """Real controller regressions with temporary D: storage and blocked IO."""

    setUp = contact_fixtures.LiquidContactsTests.setUp
    make_ui = contact_fixtures.LiquidContactsTests.make_ui

    def test_liquid_appearance_omits_navigation_options_without_rewriting_preferences(self):
        for dark in (False, True):
            for saved_style in ("dock", "orb"):
                with self.subTest(dark=dark, navigation_style=saved_style):
                    ui = self.make_ui(dark=dark)
                    ui.navigation_style = saved_style
                    ui.store.settings["navigation_style"] = saved_style
                    ui.store.save_settings()
                    session = ui.session
                    before = copy.deepcopy((ui.session, ui.store.settings))
                    persisted = ui.store.settings_path.read_bytes()
                    with patch.object(ui.store, "save_settings", wraps=ui.store.save_settings) as save:
                        for replace in (False, True):
                            ui.open_appearance_page(replace=replace)
                            root = ui._secondary_stack[-1]["body"]
                            labels = [control.value for control in walk(root)
                                      if isinstance(control, ft.Text)]
                            for title in ("底部导航栏样式", "悬浮方块", "独立圆球"):
                                self.assertNotIn(title, labels)
                            self.assertIn("深色模式", labels)
                            self.assertIn("界面风格", labels)
                        save.assert_not_called()
                    self.assertIs(ui.session, session)
                    self.assertEqual((ui.session, ui.store.settings), before)
                    self.assertEqual(ui.store.settings_path.read_bytes(), persisted)
                    self.assertEqual(ui.navigation_style, saved_style)
                    self.assertEqual(ui.ui_version, "liquid")
                    self.urlopen.assert_not_called()
                    self.connect.assert_not_called()

    def test_legacy_appearance_retains_saved_navigation_selection_and_callback(self):
        for saved_style, selected_title, next_style, next_title in (
            ("dock", "悬浮方块", "orb", "独立圆球"),
            ("orb", "独立圆球", "dock", "悬浮方块"),
        ):
            with self.subTest(navigation_style=saved_style):
                ui = self.make_ui("legacy")
                ui.navigation_style = saved_style
                ui.store.settings["navigation_style"] = saved_style
                ui.store.save_settings()
                before = copy.deepcopy((ui.session, ui.store.settings))
                persisted = ui.store.settings_path.read_bytes()
                ui.open_appearance_page()
                root = ui._secondary_stack[-1]["body"]
                controls = list(walk(root))
                labels = [control.value for control in controls if isinstance(control, ft.Text)]
                self.assertIn("底部导航栏样式", labels)
                choices = {}
                for control in controls:
                    if isinstance(control, ft.Container) and callable(control.on_click):
                        titles = [child.value for child in walk(control) if isinstance(child, ft.Text)]
                        for title in (selected_title, next_title):
                            if titles == [title]:
                                choices[title] = control
                self.assertEqual(set(choices), {selected_title, next_title})
                selected_icons = [control.icon for control in walk(choices[selected_title])
                                  if isinstance(control, ft.Icon)]
                self.assertIn(ft.Icons.CHECK_CIRCLE_ROUNDED, selected_icons)
                self.assertEqual((ui.session, ui.store.settings), before)
                self.assertEqual(ui.store.settings_path.read_bytes(), persisted)
                choices[next_title].on_click(SimpleNamespace(control=choices[next_title]))
                expected = copy.deepcopy(before[1])
                expected["navigation_style"] = next_style
                self.assertEqual(ui.session, before[0])
                self.assertEqual(ui.store.settings, expected)
                self.assertEqual(contact_fixtures.app.LocalStore().settings, expected)
                self.assertEqual(ui.navigation_style, next_style)
                self.assertEqual(ui.ui_version, "legacy")
                self.urlopen.assert_not_called()
                self.connect.assert_not_called()

    def test_new_and_millennium_keep_their_existing_appearance_and_preferences(self):
        for version in ("new", "millennium"):
            for saved_style in ("dock", "orb"):
                with self.subTest(version=version, navigation_style=saved_style):
                    ui = self.make_ui(version)
                    ui.navigation_style = saved_style
                    ui.store.settings["navigation_style"] = saved_style
                    ui.store.save_settings()
                    session = ui.session
                    before = copy.deepcopy((ui.session, ui.store.settings))
                    persisted = ui.store.settings_path.read_bytes()
                    with patch.object(ui.store, "save_settings", wraps=ui.store.save_settings) as save:
                        ui.open_appearance_page()
                        ui.open_appearance_page(replace=True)
                        save.assert_not_called()
                    root = ui._secondary_stack[-1]["body"]
                    labels = [control.value for control in walk(root) if isinstance(control, ft.Text)]
                    self.assertIn("界面风格", labels)
                    # These existing templates never offered the navigation choices.
                    for title in ("底部导航栏样式", "悬浮方块", "独立圆球"):
                        self.assertNotIn(title, labels)
                    for title in ("深色模式", "应用照片背景"):
                        if version == "new":
                            self.assertIn(title, labels)
                        else:
                            self.assertNotIn(title, labels)
                    self.assertIs(ui.session, session)
                    self.assertEqual((ui.session, ui.store.settings), before)
                    self.assertEqual(ui.store.settings_path.read_bytes(), persisted)
                    self.assertEqual(ui.navigation_style, saved_style)
                    self.assertEqual(ui.ui_version, version)
                    self.urlopen.assert_not_called()
                    self.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
