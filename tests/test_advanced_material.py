# 测试阅读说明：本文件覆盖“高级玻璃材质与动画开关”的回归场景。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Advanced UI scope and native picker lifecycle; entirely offline."""
import unittest
from types import SimpleNamespace

import jimi_liquid_ui as design
from jimi_ui_picker import StylePicker
import test_liquid_contacts as fixtures
from test_ui_versions import ft, walk


class AdvancedMaterialTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def advanced_ui(self):
        ui = self.make_ui()
        ui._advanced_material_ready = True
        ui._liquid_native_page_motion = True
        ui.change_performance_mode(True)
        return ui

    def test_native_navigation_and_contacts_only_opt_in_together(self):
        ui = self.advanced_ui()
        self.assertTrue(ui.contacts_tabs.advanced_material)
        self.assertTrue(ui._liquid_navigation.advanced_material)
        ui.change_performance_mode(False)
        self.assertFalse(ui.contacts_tabs.advanced_material)
        self.assertFalse(ui._liquid_navigation.advanced_material)
        self.assertFalse(ui.advanced_material_active)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_messages_and_document_cards_not_realtime_glass(self):
        ui = self.advanced_ui()
        card = design.liquid_surface(ui, ft.Text("内容"), role="card")
        self.assertTrue(card.advanced_material)
        self.assertFalse(card.glass_enabled)
        button = design.liquid_surface(ui, ft.Text("操作"), role="button")
        self.assertTrue(button.glass_enabled)
        message = ft.Container(bgcolor="#2563EB", content=ft.Column(controls=[
            ft.Text("消息"), ft.Text("12:30", size=9.5, no_wrap=True)]))
        result = design.normalize_tree(ui, message)
        self.assertIs(result, message)
        self.assertIs(type(result), ft.Container)

    def test_retained_card_restores_normal_paint_after_advanced_is_disabled(self):
        ui = self.make_ui()
        card = design.liquid_surface(ui, ft.Text("保留的搜索结果"))
        initial = card.bgcolor, card.border
        ui._advanced_material_ready = True
        ui.performance_mode = True
        self.assertIs(design.normalize_tree(ui, card), card)
        self.assertFalse(card.glass_enabled)
        self.assertIsNone(card.border)
        ui.performance_mode = False
        self.assertIs(design.normalize_tree(ui, card), card)
        self.assertEqual((card.bgcolor, card.border), initial)
        self.assertTrue(card.glass_enabled)

    def test_advanced_focus_uses_quiet_edge_not_rotating_rainbow(self):
        ui = self.advanced_ui()
        ui.show_primary("search", animate=False)
        ui.page.scheduled.clear()
        design.set_search_focus(ui, True)
        self.assertIsNone(ui.aurora_color_border.gradient)
        self.assertIsNone(ui.aurora_color_border.shadow)
        self.assertEqual(ui.aurora_color_border.opacity, 1)
        self.assertFalse(any(task[0] == ui.rotate_aurora for task in ui.page.scheduled))
        design.set_search_focus(ui, False)
        self.assertEqual(ui.aurora_color_border.opacity, 0)

    def test_dialog_keeps_one_material_and_existing_actions(self):
        ui = self.advanced_ui()
        action = design.primary_button(ui, "确定", lambda _: None)
        dialog = ui.show_dialog("操作", ft.Column(controls=[action]))
        self.assertTrue(dialog.advanced_material)
        self.assertTrue(any(c is action for c in walk(dialog)))
        self.assertTrue(all(not c.glass_enabled for c in walk(dialog)
                            if getattr(c, "_c", "") == "JimiLiquidGlass"))

    def test_picker_retargets_in_place_and_retires_only_on_native_completion(self):
        ui = self.advanced_ui()
        ui.open_appearance_page()
        picked = []
        picker = StylePicker(ui, title="应用图标", choices=(("one", "一"), ("two", "二")),
            get_value=lambda: "one", on_select=picked.append)
        ui.page.scheduled.clear()
        picker.open()
        frame = picker._native_panel
        self.assertIsNotNone(frame)
        self.assertTrue(frame.advanced_material)
        self.assertGreater(frame.target_top, 0)
        self.assertEqual(frame.target_radius, 20)
        self.assertFalse(ui.page.scheduled)
        picker.close("two")
        self.assertFalse(frame.opened)
        self.assertTrue(picker._mounted())
        frame.on_settled(SimpleNamespace(opened=True))
        self.assertTrue(picker._mounted())
        picker.open()
        self.assertIs(picker._native_panel, frame)
        self.assertTrue(frame.opened)
        frame.on_settled(SimpleNamespace(opened=False))
        self.assertTrue(picker._mounted())
        self.assertEqual(picked, [])
        picker.close("two")
        frame.on_settled(SimpleNamespace(opened=False))
        self.assertFalse(picker._mounted())
        self.assertEqual(picked, ["two"])
        frame.on_settled(SimpleNamespace(opened=False))
        self.assertEqual(picked, ["two"])
        self.assertFalse(ui.page.scheduled)

    def test_normal_picker_retains_existing_animation(self):
        ui = self.make_ui()
        picker = StylePicker(ui)
        picker.open()
        self.assertIsNone(picker._native_panel)
        self.assertIsNotNone(picker.x_carrier)
        self.assertTrue(ui.page.scheduled)
        picker.dispose()

    def test_native_picker_ignores_previous_close_epoch_after_reopen(self):
        ui = self.advanced_ui()
        ui.open_appearance_page()
        picked = []
        picker = StylePicker(ui, title="应用图标", choices=(("one", "一"), ("two", "二")),
            get_value=lambda: "one", on_select=picked.append)
        picker.open()
        frame = picker._native_panel
        picker.close("two")
        first = frame.motion_epoch
        picker.open()
        picker.close("two")
        self.assertGreater(frame.motion_epoch, first)
        frame.on_settled(SimpleNamespace(opened=False, motion_epoch=first))
        self.assertTrue(picker._mounted())
        self.assertEqual(picked, [])
        frame.on_settled(SimpleNamespace(opened=False, motion_epoch=frame.motion_epoch))
        self.assertEqual(picked, ["two"])
        self.assertFalse(picker._mounted())

    def test_toggling_material_updates_existing_appearance_frame_without_reentry(self):
        ui = self.make_ui()
        ui._advanced_material_ready = True
        ui._native_scene_motion = True
        ui._native_primary_motion_scope = True
        ui._mount_scene_host()
        ui.open_appearance_page()
        entry = ui._secondary_stack[-1]
        frame = entry["surface"]
        for enabled in (True, False, True, False):
            ui.change_performance_mode(enabled)
            self.assertIs(ui._secondary_stack[-1], entry)
            self.assertIs(entry["surface"], frame)
            self.assertEqual(frame.advanced_material, enabled)
            self.assertEqual(ui._scene_host.advanced_material, enabled)
            self.assertEqual(ui._liquid_navigation.advanced_material, enabled)


if __name__ == "__main__":
    unittest.main()
