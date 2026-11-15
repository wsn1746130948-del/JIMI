# 测试阅读说明：本文件覆盖“共用UI组件交互语义”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline semantic and wrapper regressions for retained skin surfaces."""

from __future__ import annotations

import copy
import unittest
from unittest.mock import Mock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import ft, walk

from jimi_ui_components import SKINS, UIComponents
from jimi_ui_skins import SkinRuntime


class UIComponentSemanticsTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    @staticmethod
    def use_skin(ui, color="#2468AC"):
        # Config validation has its own tests. Avoid filesystem/network work
        # while exercising the real factories and exact existing wrappers.
        mode = {"components": {
            "card": {"bgcolor": color, "border_radius": 24},
            "primary_button": {"bgcolor": color, "border_radius": 24,
                               "border_color": "#8642CA"},
        }, "icons": {}}
        config = {"light": copy.deepcopy(mode), "dark": copy.deepcopy(mode)}
        runtime = SkinRuntime(lambda relative: relative)
        runtime._configs[ui.ui_version] = config
        ui._ui_components.skins = runtime
        return runtime, config

    @staticmethod
    def paint(surface):
        values = {name: copy.deepcopy(getattr(surface, name, None))
                  for name in ("bgcolor", "gradient", "border", "border_radius",
                               "opacity", "disabled", "shadow")}
        values["text_colors"] = [control.color for control in walk(surface)
                                 if isinstance(control, ft.Text)]
        return values

    def test_gesture_content_is_not_mistaken_for_a_press_wrapper(self):
        for version in SKINS:
            with self.subTest(version=version):
                ui = self.make_ui(version)
                runtime, config = self.use_skin(ui)
                action = Mock()
                row = ft.Row(controls=[ft.Text("用户自己的手势内容")])
                gesture = ft.GestureDetector(content=row, on_tap=action)
                card = ui.card(gesture, height=92)
                self.assertIs(UIComponents.surface(card), card)
                self.assertIs(card.content, gesture)
                self.assertIs(gesture.content, row)
                self.assertIs(gesture.on_tap, action)
                self.assertEqual(card.bgcolor, "#2468AC")
                self.assertEqual(card.border_radius, 24)
                self.assertFalse(hasattr(row, "_jimi_data_skin_binding"))
                config["light"]["components"]["card"]["bgcolor"] = "#13579B"
                with patch.object(runtime, "_load", return_value=config):
                    self.assertEqual(runtime.reload(version, False), [card])
                self.assertEqual(card.bgcolor, "#13579B")
                self.assertIs(card.content, gesture)
                self.assertEqual(card.height, 92)
                action.assert_not_called()
                self.urlopen.assert_not_called()
                self.connect.assert_not_called()

    def test_nested_gesture_in_clickable_card_keeps_exact_press_surface(self):
        for version in SKINS:
            with self.subTest(version=version):
                ui = self.make_ui(version)
                runtime, config = self.use_skin(ui)
                inner_action, card_action = Mock(), Mock()
                content = ft.GestureDetector(content=ft.Row(controls=[ft.Text("内容")]),
                                             on_tap=inner_action)
                frame = ui.card(content, on_click=card_action)
                surface = UIComponents.surface(frame)
                self.assertIsNot(surface, frame)
                self.assertIs(surface.content, content)
                self.assertIs(UIComponents.surface(surface), surface)
                self.assertIs(frame.content.content, surface)
                self.assertIs(frame.on_click, card_action)
                animation = surface.animate_opacity
                config["light"]["components"]["card"]["bgcolor"] = "#13579B"
                with patch.object(runtime, "_load", return_value=config):
                    self.assertEqual(runtime.reload(version, False), [surface])
                self.assertIs(frame.content.content, surface)
                self.assertIs(surface.content, content)
                self.assertIs(surface.animate_opacity, animation)
                self.assertIs(content.on_tap, inner_action)

    def test_generic_skin_cannot_remove_danger_or_disabled_presentation(self):
        for version in SKINS:
            for dark in (False, True):
                with self.subTest(version=version, dark=dark):
                    ui = self.make_ui(version, dark=dark)
                    runtime, config = self.use_skin(ui)
                    action = Mock()
                    special = []
                    for flags in ({"danger": True}, {"disabled": True},
                                  {"danger": True, "disabled": True}):
                        baseline = SKINS[version].build("primary_button", ui,
                                                        "敏感操作", action, **flags)
                        # Renderer factories still return their original
                        # wrappers; unwrap only when the known state wraps.
                        baseline_surface = (baseline if flags.get("disabled")
                                            else baseline.content.content)
                        result = ui.primary_button("敏感操作", action, **flags)
                        surface = UIComponents.surface(result)
                        expected = self.paint(baseline_surface)
                        self.assertEqual(self.paint(surface), expected)
                        special.append((result, surface, expected, flags))
                    ordinary = ui.primary_button("普通操作", action)
                    ordinary_surface = UIComponents.surface(ordinary)
                    self.assertEqual(ordinary_surface.bgcolor, "#2468AC")
                    for mode in ("light", "dark"):
                        config[mode]["components"]["primary_button"]["bgcolor"] = "#13AC79"
                    with patch.object(runtime, "_load", return_value=config):
                        changed = runtime.reload(version, dark)
                    self.assertIn(ordinary_surface, changed)
                    self.assertEqual(ordinary_surface.bgcolor, "#13AC79")
                    for result, surface, expected, flags in special:
                        self.assertIs(UIComponents.surface(result), surface)
                        self.assertEqual(self.paint(surface), expected)
                        self.assertFalse(any(item is surface for item in changed))
                        if flags.get("disabled"):
                            self.assertFalse(any(callable(getattr(node, event, None))
                                for node in walk(result) for event in ("on_click", "on_tap")))
                    action.assert_not_called()
                    self.urlopen.assert_not_called()
                    self.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
