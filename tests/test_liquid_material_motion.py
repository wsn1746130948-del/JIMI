"""Offline glass-style/route regressions, retaining real controls and callbacks."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_liquid_contacts as contact_fixtures
from test_ui_versions import app, ft, walk


class LiquidMaterialMotionTests(unittest.TestCase):
    setUp = contact_fixtures.LiquidContactsTests.setUp
    make_ui = contact_fixtures.LiquidContactsTests.make_ui

    def test_dialogs_have_native_shell_and_retain_live_inputs_and_actions(self):
        ui = self.make_ui()
        field = ui.input_field("已有输入")
        field.value = "保留草稿"
        action = ft.TextButton("继续", on_click=lambda _: None)
        dialog = ui.show_dialog("本地弹窗", ft.Column(controls=[field]), [action])
        self.assertIsInstance(dialog, ft.AlertDialog)
        self.assertEqual(dialog._c, "JimiLiquidDialog")
        self.assertIs(dialog.content.controls[0], field)
        self.assertIs(dialog.actions[0], action)
        self.assertEqual(field.value, "保留草稿")
        self.assertEqual(field.bgcolor, "#00000000")
        self.assertEqual(action.style.overlay_color, "#00000000")
        for opener in (ui.open_add_friend_dialog, ui.open_create_group_dialog):
            ui.close_dialog()
            opener()
            native = ui.page._dialogs.controls[-1]
            self.assertEqual(native._c, "JimiLiquidDialog")
            self.assertTrue(any(isinstance(c, ft.TextField) for c in walk(native)))
            self.assertTrue(native.actions)

    def test_plain_styles_still_use_the_original_dialog(self):
        for version in ("new", "legacy", "millennium"):
            ui = self.make_ui(version)
            dialog = ui.show_dialog("原有弹窗", ft.Text("内容"))
            self.assertIs(type(dialog), ft.AlertDialog)

    def test_passive_glass_does_not_receive_parent_press_lighting(self):
        ui = self.make_ui()
        passive = app.liquid_design.card(ui, ft.Text("容器"))
        active = app.liquid_design.card(ui, ft.Text("按钮"), on_click=lambda _: None)
        self.assertFalse(passive.interactive)
        self.assertTrue(active.content.content.interactive)
        passive.gradient = ft.LinearGradient(colors=["#FF0000", "#0000FF"])
        passive.shadow = ft.BoxShadow(color="#FF0000", blur_radius=30)
        app.liquid_design.normalize_tree(ui, passive)
        self.assertIsNone(passive.gradient)
        self.assertIsNone(passive.shadow)

    def test_only_spaced_contact_leaf_cards_opt_into_scoped_gpu_source_sharing(self):
        ui = self.make_ui()
        glass_type, _, _ = app.liquid_design.native_controls()
        for host in (ui.friends_list_host, ui.groups_list_host):
            surfaces = [c for c in walk(host) if isinstance(c, glass_type)]
            self.assertEqual(len(surfaces), 1)
            self.assertTrue(surfaces[0].backdrop_grouped)
            self.assertEqual(host.content.spacing, 9)
        # A shared source is unsafe for overlapping/nested optical surfaces.
        self.assertFalse(app.liquid_design.card(ui, ft.Text("容器")).backdrop_grouped)
        self.assertFalse(app.liquid_design.icon_button(ui, ft.Icons.ADD, lambda _: None)
                         .content.content.backdrop_grouped)
        menu = app.liquid_design.mine_menu(ui, "账号", "", ft.Icons.PERSON, lambda _: None)
        self.assertTrue(all(not c.backdrop_grouped for c in walk(menu)
                            if isinstance(c, glass_type)))

    def test_primary_transition_never_fades_the_live_glass_backdrop(self):
        ui = self.make_ui()
        ui.show_primary("mine", animate=True)
        self.assertEqual(ui._primary_panes["mine"].opacity, 1.0)
        self.assertEqual(ui._primary_panes["mine"].offset.x, 1.0)
        async def finish():
            with patch.object(app.asyncio, "sleep", new=self.instant_sleep):
                await ui._animate_primary_in(ui._primary_panes["mine"],
                    ui._primary_panes["chat"], 1, ui._navigation_generation)
        asyncio.run(finish())
        self.assertTrue(all(pane.opacity == 1.0 for pane in ui._primary_panes.values()))
        self.assertTrue(all(pane.animate_opacity.duration == 0 for pane in ui._primary_panes.values()))

    @staticmethod
    async def instant_sleep(_):
        return

    def test_fast_primary_reversal_queues_only_latest_tab_without_three_canvases(self):
        ui = self.make_ui()
        ui.show_primary("search", animate=True)
        asyncio.run(ui.navigate_primary("mine"))
        asyncio.run(ui.navigate_primary("chat"))
        self.assertEqual(ui.active_tab, "search")
        self.assertEqual(ui._liquid_primary_target, "chat")
        self.assertIn("mine", ui._primary_parked)
        async def finish():
            with patch.object(app.asyncio, "sleep", new=self.instant_sleep):
                await ui._animate_primary_in(ui._primary_panes["search"],
                    ui._primary_panes["chat"], 1, ui._navigation_generation)
        asyncio.run(finish())
        queued = [task for task in ui.page.scheduled if task[0].__name__ == "navigate_primary"]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0][1], ("chat",))
        asyncio.run(queued[0][0](*queued[0][1], **queued[0][2]))
        self.assertEqual(ui.active_tab, "chat")
        self.assertEqual(set(ui._primary_panes) - ui._primary_parked, {"chat", "search"})
        self.assertEqual(ui._primary_panes["chat"].offset.x, -1.0)

    def test_secondary_entry_and_return_keep_native_material_until_handoff(self):
        ui = self.make_ui()
        retained_contacts = ui.contacts_tabs
        ui.open_account_page()
        entry = ui._secondary_stack[-1]
        self.assertEqual(entry["body"].opacity, 1.0)
        self.assertEqual(entry["body"].animate_opacity.duration, 0)
        self.assertIsNone(entry["frost"].blur)
        samples = []
        async def observed_sleep(_):
            samples.append((entry["body"].opacity, entry["frost"].opacity,
                           entry["surface"].opacity))
        async def back():
            with patch.object(app.asyncio, "sleep", new=observed_sleep):
                await ui._animate_secondary_out()
        asyncio.run(back())
        self.assertTrue(samples)
        self.assertTrue(all(sample == (1.0, 0.0, 1.0) for sample in samples))
        self.assertFalse(ui._secondary_stack)
        self.assertIs(ui.contacts_tabs, retained_contacts)

    def test_native_selection_does_not_ack_with_an_extra_full_page_patch(self):
        ui = self.make_ui()
        navigation = ui._liquid_navigation
        async def navigate(tab):
            ui.active_tab = tab
            ui._set_navigation_selection(tab)
        with patch.object(ui, "navigate_primary", new=navigate), patch.object(ui.page, "update") as update:
            asyncio.run(navigation.on_change(SimpleNamespace(index=2)))
        update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
