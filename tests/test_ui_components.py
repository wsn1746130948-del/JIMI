# 测试阅读说明：本文件覆盖“共用UI组件结构”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline integration checks for the shared UI factory and live skin data.

The real MobileUI, controls, existing callbacks and four presentation adapters
are exercised without a server, a native client or production account data.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import inspect
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, labels, walk

import jimi_ui_components as components
import jimi_ui_picker as picker
from jimi_ui_skins import SkinRuntime
import jimi_ui_tokens as tokens
import jimi_update_protocol as update_protocol


class UIComponentIntegrationTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    @staticmethod
    def tap(control):
        gesture = next(child for child in walk(control)
                       if isinstance(child, ft.GestureDetector) and callable(child.on_tap))
        event = SimpleNamespace(control=gesture)
        result = gesture.on_tap(event)
        if inspect.isawaitable(result):
            asyncio.run(result)
        return event

    def test_existing_controller_entry_points_forward_all_component_arguments(self):
        ui = self.make_ui("legacy")
        content, title, action = ft.Text("body"), ft.Text("title"), Mock()
        actions = [ft.Container(width=9)]
        cases = [
            ("card", "card", (content,), dict(padding=ft.Padding(1, 2, 3, 4),
                radius=23, height=71, on_click=action, border_color="#13579B")),
            ("round_icon_button", "icon_button", (ft.Icons.ADD, action),
                dict(color="#123456", bgcolor="#ABCDE0", size=53, tooltip="添加")),
            ("primary_button", "primary_button", ("继续", action),
                dict(icon=ft.Icons.CHECK, expand=True, height=51, danger=True, disabled=True)),
            ("input_field", "input_field", ("输入",), dict(value="草稿", password=True,
                multiline=True, prefix_icon=ft.Icons.SEARCH, on_submit=action)),
            ("avatar", "avatar", ("昵称", "/avatar.png"), dict(radius=37, is_group=True)),
            ("page_header", "header", ("页面",), dict(back=action, actions=actions,
                subtitle="说明", title_control=title)),
            ("empty_state", "empty_state", (ft.Icons.SEARCH, "暂无", "提示"), dict(expand=False)),
        ]
        for public_name, factory_name, args, kwargs in cases:
            with self.subTest(component=public_name):
                result = ft.Container()
                with patch.object(ui._ui_components, factory_name, return_value=result) as factory:
                    self.assertIs(getattr(ui, public_name)(*args, **kwargs), result)
                    factory.assert_called_once_with(*args, **kwargs)

    def test_style_order_and_shared_tokens_keep_existing_public_identifiers(self):
        self.assertEqual(tuple(components.SKINS), ("legacy", "new", "millennium", "liquid"))
        self.assertEqual(tuple((key, adapter.name) for key, adapter in components.SKINS.items()),
                         picker.UI_VERSION_CHOICES)
        self.assertIs(app.ThemePalette, tokens.ThemePalette)
        self.assertIs(app.ACCENT_CHOICES, tokens.ACCENT_CHOICES)
        self.assertIs(app._mix_hex, tokens._mix_hex)
        self.assertIs(app._with_opacity, tokens._with_opacity)

    def test_all_four_styles_retain_business_content_and_press_callbacks(self):
        for version in components.SKINS:
            with self.subTest(version=version):
                ui = self.make_ui(version)
                original_shell, original_contacts = ui.root_stack, ui.contacts_tabs
                original_friends = ui.friends_list_host.content
                submitted = Mock()
                field = ui.input_field("输入", value="未发送草稿", multiline=True,
                                       on_submit=submitted)
                rows = ft.ListView(controls=[ft.Text("第一条"), ft.Text("第二条")])
                content = ft.Column(controls=[field, rows])
                action = Mock()
                card = ui.card(content, padding=13, radius=21, height=180, on_click=action)
                surface = components.UIComponents.surface(card)
                self.assertIs(surface.content, content)
                self.assertIs(content.controls[0], field)
                self.assertIs(content.controls[1], rows)
                self.assertEqual(field.value, "未发送草稿")
                self.assertIs(field.on_submit, submitted)
                self.assertEqual(surface.padding, 13)
                self.assertEqual(surface.height, 180)
                ui.page.add(card)
                event = self.tap(card)
                action.assert_called_once_with(event)
                self.assertIs(ui.root_stack, original_shell)
                self.assertIs(ui.contacts_tabs, original_contacts)
                self.assertIs(ui.friends_list_host.content, original_friends)
                self.urlopen.assert_not_called()
                self.connect.assert_not_called()

    def test_icon_primary_and_disabled_actions_keep_existing_interaction_contract(self):
        for version in components.SKINS:
            with self.subTest(version=version):
                ui = self.make_ui(version)
                clicked_icon, clicked_primary, blocked_action = Mock(), Mock(), Mock()
                icon = ui.round_icon_button(ft.Icons.ADD, clicked_icon, size=48, tooltip="添加")
                primary = ui.primary_button("继续", clicked_primary, icon=ft.Icons.CHECK,
                                            expand=True, height=52)
                disabled = ui.primary_button("不可用", blocked_action, disabled=True)
                ui.page.add(ft.Column(controls=[icon, primary, disabled]))
                clicked_icon.assert_not_called()
                clicked_primary.assert_not_called()
                icon_event = self.tap(icon)
                primary_event = self.tap(primary)
                clicked_icon.assert_called_once_with(icon_event)
                clicked_primary.assert_called_once_with(primary_event)
                self.assertEqual(components.UIComponents.surface(icon).width, 48)
                self.assertEqual(components.UIComponents.surface(icon).height, 48)
                self.assertEqual(components.UIComponents.surface(primary).height, 52)
                self.assertIn("继续", labels(primary))
                self.assertFalse(any(callable(getattr(control, name, None))
                    for control in walk(disabled) for name in ("on_click", "on_tap")))
                blocked_action.assert_not_called()

    def test_headers_inputs_and_avatar_keep_controller_owned_references(self):
        for version in components.SKINS:
            with self.subTest(version=version):
                ui = self.make_ui(version)
                title = ft.Text("实时标题")
                action = ft.Container(content=ft.Text("操作"))
                back = Mock()
                header = ui.page_header("占位标题", back=back, actions=[action],
                                        subtitle="说明", title_control=title)
                nodes = list(walk(header))
                self.assertTrue(any(node is title for node in nodes))
                self.assertTrue(any(node is action for node in nodes))
                self.assertIn("说明", labels(header))
                field = ui.input_field("密码", value="local-draft", password=True)
                self.assertTrue(field.password)
                self.assertTrue(field.can_reveal_password)
                self.assertEqual(field.value, "local-draft")
                with patch.object(ui, "_media_source", return_value="D:/offline-avatar.png") as media:
                    avatar = ui.avatar("好友", "/uploads/avatar.png", radius=28)
                media.assert_called_once_with(ui.api.absolute_media_url("/uploads/avatar.png"))
                if version == "millennium":
                    photo = next(node for node in walk(avatar) if isinstance(node, ft.Image))
                    self.assertEqual(photo.src, "D:/offline-avatar.png")
                    self.assertEqual((avatar.width, avatar.height), (56, 56))
                else:
                    native_avatar = next(node for node in walk(avatar) if isinstance(node, ft.CircleAvatar))
                    self.assertEqual(native_avatar.foreground_image_src, "D:/offline-avatar.png")
                    self.assertEqual(native_avatar.radius, 28)
                with patch.object(ui, "_media_source", return_value=""):
                    fallback = ui.avatar("好友", radius=28)
                self.assertIn("好", labels(fallback))
                empty = ui.empty_state(ft.Icons.SEARCH, "没有内容", "稍后再试", expand=False)
                self.assertEqual(empty.height, 230)
                self.assertEqual(labels(empty), ["没有内容", "稍后再试"])

    @staticmethod
    def skin_assets(ui, version):
        assets = Path(ui.store.root) / "component-test-assets"
        directory = assets / "skins"
        directory.mkdir(parents=True, exist_ok=True)
        config = directory / f"{version}.json"
        config.write_text(json.dumps({"schema": 1, "style": version}), encoding="utf-8")
        ui._ui_components.skins = SkinRuntime(asset_resolver=lambda relative: str(assets / relative))
        return directory, config

    def test_explicit_skin_reload_preserves_page_business_and_animation_objects(self):
        for version in components.SKINS:
            with self.subTest(version=version):
                ui = self.make_ui(version)
                _, config = self.skin_assets(ui, version)
                submitted, clicked = Mock(), Mock()
                field = ui.input_field("输入", value="编辑中的草稿", on_submit=submitted)
                rows = ft.ListView(controls=[ft.Text("已有记录")])
                content = ft.Column(controls=[field, rows])
                card = ui.card(content, height=180, on_click=clicked)
                icon = ui.round_icon_button(ft.Icons.SEARCH, Mock())
                primary = ui.primary_button("继续", Mock())
                mounted = ft.Column(controls=[card, icon, primary])
                ui.page.add(mounted)
                surfaces = [components.UIComponents.surface(control) for control in (card, icon, primary)]
                states = (ui.session, ui.friends, ui.groups, ui.chat_messages, ui.ai_context,
                          ui.root_stack, ui._primary_stack, ui.bottom_nav, ui.contacts_tabs,
                          ui.friends_list_host.content, ui.groups_list_host.content)
                state_values = copy.deepcopy((ui.session, ui.friends, ui.groups,
                                              ui.chat_messages, ui.ai_context))
                motion_fields = ("animate_scale", "animate_offset", "animate_position", "animate_opacity",
                                 "scale", "offset", "opacity", "width", "height", "padding",
                                 "on_click", "on_tap", "on_tap_down", "on_tap_up", "on_tap_cancel")
                animations = [(node, {name: getattr(node, name, None) for name in motion_fields})
                              for node in walk(mounted)]
                colors = {"card": "#DFE9F5", "icon_button": "#C5D7E9", "primary_button": "#376BA3"}
                config.write_text(json.dumps({"schema": 1, "style": version,
                    "light": {"components": {role: {"bgcolor": color, "border_radius": 19,
                        "border_color": "#4278A9"} for role, color in colors.items()}}}), encoding="utf-8")
                with patch.object(ui, "rebuild_shell", side_effect=AssertionError("skin rebuilds shell")), \
                     patch.object(ui, "show_primary", side_effect=AssertionError("skin resets page")), \
                     patch.object(ui, "build_bottom_navigation", side_effect=AssertionError("skin resets navigation")), \
                     patch.object(ui.page, "update", wraps=ui.page.update) as updated:
                    self.assertTrue(ui.refresh_ui_skin())
                    updated.assert_called_once()
                    self.assertEqual({id(control) for control in updated.call_args.args},
                                     {id(control) for control in surfaces})
                    self.assertFalse(ui.refresh_ui_skin())
                    updated.assert_called_once()
                for surface, color in zip(surfaces, colors.values()):
                    self.assertEqual(surface.bgcolor, color)
                    self.assertEqual(surface.border_radius, 19)
                    self.assertEqual(surface.border.top.color, "#4278A9")
                for node, snapshot in animations:
                    for name, original in snapshot.items():
                        self.assertIs(getattr(node, name, None), original, (version, name))
                current = (ui.session, ui.friends, ui.groups, ui.chat_messages, ui.ai_context,
                           ui.root_stack, ui._primary_stack, ui.bottom_nav, ui.contacts_tabs,
                           ui.friends_list_host.content, ui.groups_list_host.content)
                for before, after in zip(states, current):
                    self.assertIs(before, after)
                self.assertEqual(state_values, (ui.session, ui.friends, ui.groups, ui.chat_messages, ui.ai_context))
                self.assertIs(surfaces[0].content, content)
                self.assertIs(content.controls[0], field)
                self.assertIs(content.controls[1], rows)
                self.assertEqual(field.value, "编辑中的草稿")
                self.assertIs(field.on_submit, submitted)
                clicked.assert_not_called()
                clicked.assert_called_once_with(self.tap(card))
                self.urlopen.assert_not_called()
                self.connect.assert_not_called()

    def test_reload_icon_art_keeps_the_button_wrapper_and_normalizer_keeps_skin_overrides(self):
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a/1sAAAAASUVORK5CYII=")
        for version in components.SKINS:
            with self.subTest(version=version):
                ui = self.make_ui(version)
                directory, config = self.skin_assets(ui, version)
                art = directory / "search.png"
                art.write_bytes(png)
                clicked = Mock()
                button = ui.round_icon_button(ft.Icons.SEARCH, clicked)
                surface = components.UIComponents.surface(button)
                old_art = surface.content
                gesture = next(node for node in walk(button) if isinstance(node, ft.GestureDetector))
                old_tap = gesture.on_tap
                card_content = ft.Text("仍是原内容")
                card = ui.card(card_content)
                ui.page.add(ft.Column(controls=[button, card]))
                config.write_text(json.dumps({"schema": 1, "style": version,
                    "light": {"components": {"card": {"bgcolor": "#D0E3F0", "border_radius": 17}},
                              "icons": {"SEARCH": "skins/search.png"}}}), encoding="utf-8")
                self.assertTrue(ui.refresh_ui_skin())
                self.assertIsInstance(surface.content, ft.Image)
                self.assertEqual(Path(surface.content.src), art)
                self.assertIs(surface.content.error_content, old_art)
                self.assertIs(components.UIComponents.surface(button), surface)
                self.assertIs(gesture.on_tap, old_tap)
                clicked.assert_called_once_with(self.tap(button))
                normalize = getattr(components.SKINS[version].module, "normalize_tree", None)
                if normalize is not None:
                    normalize(ui, card)
                self.assertIs(card.content, card_content)
                self.assertEqual(card.bgcolor, "#D0E3F0")
                self.assertEqual(card.border_radius, 17)

    def test_skin_reload_waits_for_active_navigation_and_secondary_motion(self):
        ui = self.make_ui("legacy")
        _, config = self.skin_assets(ui, "legacy")
        card = ui.card(ft.Text("existing"))
        ui.page.add(card)
        old_color = card.bgcolor
        config.write_text(json.dumps({"schema": 1, "style": "legacy",
            "light": {"components": {"card": {"bgcolor": "#D0E3F0"}}}}), encoding="utf-8")
        for flag in ("_navigation_transitioning", "_ui_switch_pending", "_secondary_closing",
                     "_nav_dragging", "_nav_pressed"):
            setattr(ui, flag, True)
            with patch.object(ui._ui_components.skins, "reload", wraps=ui._ui_components.skins.reload) as reload:
                self.assertFalse(ui.refresh_ui_skin())
                reload.assert_not_called()
            self.assertEqual(card.bgcolor, old_color)
            setattr(ui, flag, False)
        self.assertTrue(ui.refresh_ui_skin())
        self.assertEqual(card.bgcolor, "#D0E3F0")

    def test_ui_module_and_skin_files_fit_existing_signed_hot_update_allowlist(self):
        for path in ("jimi_ui_components.py", "jimi_ui_tokens.py", "jimi_ui_skins.py",
                     "jimi_classic_ui.py", "assets/skins/legacy.json", "assets/skins/liquid.json",
                     "assets/skins/icons/chat.png"):
            self.assertTrue(update_protocol.is_hot_path(path), path)
        for path in ("jimi_update_client.py", "jimi_update_boot.py", "jimi_update_protocol.py",
                     "jimi_update_trust.json", "assets/skins/execute.py", "assets/skins/.hidden/x.json"):
            self.assertFalse(update_protocol.is_hot_path(path), path)

    def test_classic_menu_and_primary_icons_use_assets_without_changing_buttons(self):
        ui = self.make_ui("legacy")
        directory, config = self.skin_assets(ui, "legacy")
        (directory / "holiday.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><path d="M1 1L20 20"/></svg>')
        config.write_text(json.dumps({"schema": 1, "style": "legacy", "light": {"icons": {
            "PALETTE_OUTLINED": "skins/holiday.svg", "CHECK": "skins/holiday.svg",
            "PERSON_OUTLINE_ROUNDED": "skins/holiday.svg", "GROUPS_OUTLINED": "skins/holiday.svg",
        }}}), encoding="utf-8")
        ui._ui_components.skins.reload("legacy", False)
        click = Mock()
        menu = ui.mine_menu_card("外观", "", ft.Icons.PALETTE_OUTLINED, click)
        button = ui.primary_button("继续", click, icon=ft.Icons.CHECK)
        menu_surface, button_surface = map(components.UIComponents.surface, (menu, button))
        self.assertEqual((menu_surface.height, menu_surface.border_radius), (76, 17))
        self.assertEqual((button_surface.height, button_surface.border_radius), (46, 14))
        self.assertIsInstance(menu_surface.content.controls[0].content, ft.Image)
        self.assertEqual(menu_surface.content.controls[0].content.color, ui.palette.accent)
        self.assertIsInstance(button_surface.content.controls[0], ft.Image)
        self.assertEqual(button_surface.content.controls[0].color, "#FFFFFF")
        for semantic_state in ({"danger": True}, {"disabled": True}):
            semantic_button = ui.primary_button("继续", click, icon=ft.Icons.CHECK, **semantic_state)
            semantic_icon = components.UIComponents.surface(semantic_button).content.controls[0]
            self.assertIsInstance(semantic_icon, ft.Icon)
            self.assertEqual((semantic_icon.icon, semantic_icon.color, semantic_icon.size),
                             (ft.Icons.CHECK, "#FFFFFF", 19))
        ui.page.add(ft.Column(controls=[menu, button]))
        self.tap(menu)
        self.tap(button)
        self.assertEqual(click.call_count, 2)
        tabs = ui.build_contact_segment()
        # Their colors are inherited from TabBar; preserve its native tint motion.
        self.assertFalse(any(isinstance(node, ft.Image) for node in walk(tabs)))
        self.assertEqual(len([node for node in walk(tabs) if isinstance(node, ft.Icon)]), 2)

    def test_classic_dock_and_orb_recolor_resource_icons_with_existing_selection(self):
        ui = self.make_ui("legacy")
        directory, config = self.skin_assets(ui, "legacy")
        (directory / "holiday.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><path d="M1 1L20 20"/></svg>')
        baseline = ui.build_bottom_navigation()
        icon_names = {node.icon.name for node in walk(baseline) if isinstance(node, ft.Icon)}
        # Orb uses SEARCH_ROUNDED and two standard navigation glyphs.
        ui.navigation_style = "orb"
        baseline_orb = ui.build_bottom_navigation()
        icon_names.update(node.icon.name for node in walk(baseline_orb) if isinstance(node, ft.Icon))
        config.write_text(json.dumps({"schema": 1, "style": "legacy", "light": {
            "icons": {name: "skins/holiday.svg" for name in icon_names}}}), encoding="utf-8")
        ui._ui_components.skins.reload("legacy", False)
        ui.navigation_style = "dock"
        dock = ui.build_bottom_navigation()
        self.assertTrue(any(isinstance(node, ft.Image) for node in walk(dock)))
        selector, animation = ui._nav_selector, ui._nav_selector.animate_position
        ui._paint_navigation(2.0)
        self.assertIs(ui._nav_selector, selector)
        self.assertIs(ui._nav_selector.animate_position, animation)
        ui.navigation_style = "orb"
        orb = ui.build_bottom_navigation()
        orb_image = ui._orb_icon
        self.assertIsInstance(orb_image, ft.Image)
        for tab in ("search", "mine", "chat"):
            ui._set_orb_navigation_selection(tab)
            self.assertIs(ui._orb_icon, orb_image)
            for name, (highlight, icon, label) in ui._nav_visuals.items():
                self.assertIsInstance(icon, ft.Image)
                self.assertEqual(icon.color, ui.palette.accent if name == tab else ui.palette.subtext)
                self.assertEqual(icon.color, label.color)
                self.assertEqual(icon.color_blend_mode, ft.BlendMode.SRC_IN)
        self.assertEqual(orb.height, baseline_orb.height)
        self.assertEqual(dock.height, baseline.height)


if __name__ == "__main__":
    unittest.main()
