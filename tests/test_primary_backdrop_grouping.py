# 测试阅读说明：本文件覆盖“主页面卡片背景采样分组”的回归场景。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline opt-in contract for independent primary-page glass cards."""

import unittest

import flet as ft
import jimi_liquid_ui as design
from test_liquid_presentation import PresentationUI, walk


class PrimaryBackdropGroupingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.glass, _, _ = design.native_controls()

    def test_profile_and_all_spaced_mine_entries_opt_in(self):
        for dark in (False, True):
            with self.subTest(dark=dark):
                ui = PresentationUI(dark=dark)
                page = design.mine_page(ui, "offline")
                surfaces = [node for node in walk(page)
                            if isinstance(node, self.glass)]
                self.assertEqual(len(surfaces), 11)  # Profile, eight functions, edition switch and Plus.
                self.assertTrue(all(node.backdrop_grouped for node in surfaces))
                self.assertTrue(ui._mine_profile_card.backdrop_grouped)
                lists = [node for node in walk(page) if isinstance(node, ft.ListView)]
                self.assertEqual(len(lists), 1)
                self.assertEqual(lists[0].spacing, 11)
                self.assertIs(lists[0].controls[0], ui._mine_profile_card)

    def test_generic_cards_buttons_and_external_menus_do_not_opt_in(self):
        ui = PresentationUI()
        controls = [
            design.card(ui, ft.Text("content")),
            design.icon_button(ui, ft.Icons.HOME, lambda _: None),
            design.mine_menu(ui, "outside", "", ft.Icons.HOME, lambda _: None),
        ]
        for control in controls:
            surfaces = [node for node in walk(control) if isinstance(node, self.glass)]
            self.assertTrue(surfaces)
            self.assertFalse(any(node.backdrop_grouped for node in surfaces))

    def test_nested_button_keeps_preceding_parent_input(self):
        ui = PresentationUI()
        inner = design.icon_button(ui, ft.Icons.HOME, lambda _: None)
        outer = design.card(ui, inner, backdrop_grouped=True)
        self.assertTrue(outer.backdrop_grouped)
        nested = [node for node in walk(inner) if isinstance(node, self.glass)]
        self.assertFalse(any(node.backdrop_grouped for node in nested))


if __name__ == "__main__":
    unittest.main()
