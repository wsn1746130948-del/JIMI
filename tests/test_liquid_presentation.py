# 测试阅读说明：本文件覆盖“玻璃主题与其他主题切换”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline reference-preservation tests for the fourth presentation."""

from __future__ import annotations

import asyncio
import copy
import sys
import unittest
from dataclasses import fields, is_dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import flet as ft
import jimi_liquid_ui as design
import jimi_ui_picker as picker_module
from jimi_floating_ball import FloatingShortcuts
from jimitalk_phone import MobileUI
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
    _mine_footer_links = MobileUI._mine_footer_links
    edition_menu_cards = MobileUI.edition_menu_cards
    feature_enabled = MobileUI.feature_enabled
    liquid_ui = True
    oxygen_active = False

    def switch_edition(self, _=None):
        self.events.append("edition")

    def open_feedback_page(self, _=None):
        self.events.append("feedback")

    def open_functions_page(self, _=None):
        self.events.append("functions")

    """Only local controls and callback recording; no application startup."""

    def __init__(self, dark=False):
        self.dark = dark
        self._floating_shortcuts = FloatingShortcuts(self)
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

    def _plus_quota_state(self):
        return {"is_plus": False}

    def plus_name_row(self, name):
        return contact_fixtures.app.MobileUI.plus_name_row(self, name)

    def plus_menu_card(self):
        return contact_fixtures.app.MobileUI.plus_menu_card(self)

    def card(self, content, **kwargs):
        return design.card(self, content, **kwargs)

    def open_plus_page(self):
        self.events.append("plus")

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

    def open_search_preferences_page(self, _=None):
        self.events.append("search_preferences")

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
        ui._mine_profile_name.value = "新昵称"
        self.assertIn("新昵称", [control.value for control in walk(root) if isinstance(control, ft.Text)])
        menus = [control for control in walk(root) if isinstance(control, ft.Container)
                 and callable(control.on_click)
                 and isinstance(control.content, ft.GestureDetector)]
        for control in menus:
            control.on_click(SimpleNamespace(control=control))
        self.assertIn("account", ui.events)
        self.assertIn("appearance", ui.events)
        self.assertIn("edition", ui.events)
        self.assertIn("functions", ui.events)
        self.assertIn("history", ui.events)
        self.assertIn("favorites", ui.events)
        self.assertIn("cleanup", ui.events)
        self.assertTrue(any(event[0] == "task" for event in ui.events if isinstance(event, tuple)))

    def test_oxygen_mine_scroll_cards_keep_live_lenses_with_one_filter(self):
        ui = PresentationUI()
        hydrogen = [node for node in walk(design.mine_page(ui)) if isinstance(node, self.glass)]
        ui.oxygen_active = True
        oxygen = [node for node in walk(design.mine_page(ui)) if isinstance(node, self.glass)]
        self.assertGreater(len(oxygen), 8)
        self.assertEqual(len(oxygen), len(hydrogen))
        for regular, scrolling in zip(hydrogen, oxygen):
            self.assertFalse(regular.oxygen_content_card)
            self.assertTrue(scrolling.oxygen_content_card)
            self.assertEqual((regular.blur_radius, regular.saturation), (8.0, 1.5))
            self.assertEqual((scrolling.blur_radius, scrolling.saturation), (0.0, 1.0))
            self.assertTrue(scrolling.backdrop_grouped)
            self.assertTrue(scrolling.glass_enabled)
            self.assertGreater(scrolling.lens_height, 0)
            self.assertEqual(scrolling.lens_amount, regular.lens_amount)

    def test_generic_cards_reuse_mine_optics_and_restore_hydrogen_on_rebind(self):
        for dark in (False, True):
            for advanced in (False, True):
                with self.subTest(dark=dark, advanced=advanced):
                    ui = PresentationUI(dark=dark)
                    ui.advanced_material_active = advanced
                    ui.oxygen_active = True
                    panel = design.card(ui, ft.Text("公告"))
                    menu = design.mine_menu(ui, "收藏", "", ft.Icons.STAR, lambda _: None)
                    reference = next(c for c in walk(menu) if isinstance(c, self.glass))
                    for control in (panel, reference):
                        self.assertTrue(control.glass_enabled)
                        self.assertEqual((control.blur_radius, control.saturation), (0.0, 1.0))
                        self.assertEqual(control.lens_amount, 24.0)
                        self.assertEqual(control.bgcolor, ui.palette.card)
                    button = design.icon_button(ui, ft.Icons.ADD, lambda _: None)
                    action = next(c for c in walk(button) if isinstance(c, self.glass))
                    self.assertEqual((action.blur_radius, action.saturation), (8.0, 1.5))
                    ui.oxygen_active = False
                    design.normalize_tree(ui, panel)
                    self.assertEqual((panel.blur_radius, panel.saturation), (8.0, 1.5))
                    self.assertEqual(panel.glass_enabled, not advanced)
                    self.assertFalse(panel.oxygen_content_card)
                    ui.oxygen_active = True
                    design.normalize_tree(ui, panel)
                    self.assertTrue(panel.glass_enabled)
                    self.assertTrue(panel.oxygen_content_card)
                    self.assertEqual((panel.blur_radius, panel.saturation), (0.0, 1.0))
                    self.assertEqual(panel.bgcolor, ui.palette.card)
                    self.assertIsNotNone(panel.border)

    def test_appearance_picker_row_has_edition_material_before_mount(self):
        ui = PresentationUI()
        ui.advanced_material_active = True
        for oxygen in (True, False):
            ui.oxygen_active = oxygen
            picker = picker_module.StylePicker(ui, get_value=lambda: "liquid",
                                                on_select=lambda _: None)
            self.assertTrue(picker.row.glass_enabled)
            self.assertIsNone(picker.row.border)
            self.assertIs(picker.detector.content, picker.row)
            self.assertEqual((picker.row.blur_radius, picker.row.saturation),
                             (0.0, 1.0) if oxygen else (8.0, 1.5))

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
        dark_row = next(control for control in controls if isinstance(control, ft.Row)
                        and any(isinstance(child, ft.Text) and child.value == "深色模式"
                                for child in control.controls))
        switch = next(control for control in dark_row.controls if isinstance(control, ft.Switch))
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

    def open_navigation_picker(self, ui):
        picker = ui._navigation_style_picker
        picker.detector.on_size_change(SimpleNamespace(width=350, height=56))
        event = SimpleNamespace(local_position=ft.Offset(170, 20),
                                global_position=ft.Offset(190, 450))
        picker.detector.on_tap_down(event)
        picker.detector.on_tap(event)
        handler, args, kwargs = ui.page.scheduled[-1]
        with patch.object(picker_module.asyncio, "sleep", new=AsyncMock()):
            asyncio.run(handler(*args, **kwargs))
        self.assertIs(ui._active_ui_picker, picker)
        return picker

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
                entry, depth = ui._secondary_stack[-1], len(ui._secondary_stack)
                active_tab = ui.active_tab
                root = ui._secondary_stack[-1]["body"]
                labels = [control.value for control in walk(root) if isinstance(control, ft.Text)]
                self.assertIn("底部导航栏样式", labels)
                self.assertIn(selected_title, labels)
                self.assertNotIn(next_title, labels)
                picker = self.open_navigation_picker(ui)
                self.assertIs(type(picker), picker_module.StylePicker)
                self.assertIs(type(picker), type(ui._app_icon_picker))
                self.assertEqual(picker.choices, (("dock", "悬浮方块"), ("orb", "独立圆球")))
                self.assertEqual(picker.panel.height, 136)
                self.assertEqual(picker.arrow_center, (343.5, 458))
                choices = {item.data: item for item in picker.items}
                self.assertEqual(set(choices), {"dock", "orb"})
                self.assertEqual([child.value for child in walk(choices[saved_style])
                                  if isinstance(child, ft.Text)][::-1], [selected_title, "✓"])
                self.assertEqual((ui.session, ui.store.settings), before)
                self.assertEqual(ui.store.settings_path.read_bytes(), persisted)
                choices[next_style].on_click(SimpleNamespace(control=choices[next_style]))
                # Selection commits only after the shared return animation.
                self.assertEqual(ui.store.settings, before[1])
                handler, args, kwargs = ui.page.scheduled[-1]
                with patch.object(picker_module.asyncio, "sleep", new=AsyncMock()):
                    asyncio.run(handler(*args, **kwargs))
                expected = copy.deepcopy(before[1])
                expected["navigation_style"] = next_style
                self.assertEqual(ui.session, before[0])
                self.assertEqual(ui.store.settings, expected)
                self.assertEqual(contact_fixtures.app.LocalStore().settings, expected)
                self.assertEqual(ui.navigation_style, next_style)
                self.assertEqual(ui.ui_version, "legacy")
                self.assertEqual(ui.active_tab, active_tab)
                self.assertEqual(len(ui._secondary_stack), depth)
                self.assertIs(ui._secondary_stack[-1], entry)
                self.assertEqual(ui._navigation_style_picker.value_text.value, next_title)
                self.assertIsNone(ui._active_ui_picker)
                self.assertFalse(any(control is picker.overlay for control in ui._scene_host.controls))
                self.urlopen.assert_not_called()
                self.connect.assert_not_called()

    def test_cancel_navigation_picker_returns_to_arrow_without_leaving_appearance(self):
        ui = self.make_ui("legacy")
        ui.open_appearance_page()
        entry, depth = ui._secondary_stack[-1], len(ui._secondary_stack)
        before = copy.deepcopy((ui.session, ui.store.settings))
        persisted = ui.store.settings_path.read_bytes()
        picker = self.open_navigation_picker(ui)
        with patch.object(picker_module.asyncio, "sleep", new=AsyncMock()):
            asyncio.run(picker.close_menu())
        self.assertIs(ui._secondary_stack[-1], entry)
        self.assertEqual(len(ui._secondary_stack), depth)
        self.assertEqual((ui.session, ui.store.settings), before)
        self.assertEqual(ui.store.settings_path.read_bytes(), persisted)
        self.assertIsNone(ui._active_ui_picker)
        self.assertFalse(picker.is_open)
        self.assertFalse(any(control is picker.overlay for control in ui._scene_host.controls))
        # The compact painted endpoint must return to the row's actual arrow,
        # not its lower-right corner or a zero-height white strip.
        half = picker.panel.width * picker.panel.scale.scale / 2
        center_x = (ui.page.width - picker.x_carrier.right
                    + picker.x_carrier.offset.x * picker.x_carrier.width - half)
        center_y = (picker.x_carrier.top
                    + picker.y_carrier.offset.y * picker.y_carrier.height + half)
        self.assertAlmostEqual(center_x, picker.arrow_center[0])
        self.assertAlmostEqual(center_y, picker.arrow_center[1])
        self.assertEqual(picker.row.bgcolor, ui.palette.card)

    def test_inline_appearance_sections_remain_borderless_and_interactive(self):
        for version in ("legacy", "new", "liquid"):
            with self.subTest(version=version):
                ui = self.make_ui(version)
                ui.open_appearance_page()
                root = ui._secondary_stack[-1]["body"]
                sections = [control for control in walk(root)
                            if isinstance(control, ft.Container)
                            and control.data == "appearance-section"]
                wanted = ["深色模式", "应用照片背景"]
                if version != "new":
                    wanted.append("主题颜色")
                selected = {}
                for title in wanted:
                    section = next(control for control in sections if title in
                                   [child.value for child in walk(control) if isinstance(child, ft.Text)])
                    selected[title] = section
                    self.assertIsNone(section.border)
                    self.assertIsNone(section.gradient)
                    self.assertIsNone(section.on_click)
                    self.assertNotIsInstance(section.content, ft.GestureDetector)
                switch = next(control for control in walk(selected["深色模式"])
                              if isinstance(control, ft.Switch))
                with patch.object(ui, "refresh_appearance_in_place") as refresh:
                    switch.value = not ui.dark
                    switch.on_change(SimpleNamespace(control=switch))
                    self.assertEqual(ui.dark, switch.value)
                    self.assertEqual(contact_fixtures.app.LocalStore().settings["dark"], switch.value)
                    refresh.assert_called_once_with()
                if version != "new":
                    swatch = next(control for control in walk(selected["主题颜色"])
                                  if isinstance(control, ft.Container) and callable(control.on_click)
                                  and control.bgcolor != ui.palette.accent)
                    with patch.object(ui, "refresh_appearance_in_place") as refresh:
                        swatch.on_click(SimpleNamespace(control=swatch))
                        self.assertEqual(contact_fixtures.app.LocalStore().settings["accent"], swatch.bgcolor)
                        refresh.assert_called_once_with()
                choose = next(control for control in walk(selected["应用照片背景"])
                              if isinstance(control, ft.TextButton))
                before = copy.deepcopy(ui.store.settings)
                with patch.object(ft.FilePicker, "pick_files", new=AsyncMock(return_value=[])) as pick:
                    asyncio.run(choose.on_click(SimpleNamespace(control=choose)))
                    pick.assert_awaited_once()
                self.assertEqual(ui.store.settings, before)
                self.urlopen.assert_not_called()
                self.connect.assert_not_called()

    def test_appearance_surface_change_does_not_replace_friend_wallpaper_card(self):
        for version in ("legacy", "new", "liquid"):
            with self.subTest(version=version):
                ui = self.make_ui(version)
                with patch.object(ui, "card", wraps=ui.card) as card:
                    global_wallpaper = ui.wallpaper_settings_card()
                    card.assert_not_called()
                    friend_wallpaper = ui.wallpaper_settings_card("13900000000")
                    card.assert_called_once()
                self.assertIsNone(global_wallpaper.border)
                self.assertNotEqual(friend_wallpaper.data, "appearance-section")
                self.assertEqual(card.call_args.kwargs, {"padding": 14})
                labels = [control.value for control in walk(friend_wallpaper) if isinstance(control, ft.Text)]
                self.assertIn("设置当前聊天背景", labels)
                self.assertNotIn("应用照片背景", labels)
                switch = next(control for control in walk(friend_wallpaper) if isinstance(control, ft.Switch))
                self.assertTrue(callable(switch.on_change))
                self.assertEqual(ui._wallpaper_spec("13900000000"), {})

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
