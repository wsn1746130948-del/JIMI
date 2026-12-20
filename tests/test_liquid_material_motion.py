# 测试阅读说明：本文件覆盖“材质随交互变化的规则”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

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

    def test_native_primary_dialog_uses_matching_live_wallpaper_only(self):
        for dark in (False, True):
            ui = self.make_ui(dark=dark)
            ui._compose_primary = SimpleNamespace(current=lambda: True)
            field = ui.input_field("保留输入")
            field.value = "草稿"
            action = ft.TextButton("继续", on_click=lambda _: None)
            with patch.object(ui, "_wallpaper_path", return_value=""):
                dialog = ui.show_dialog("弹窗", field, [action])
            self.assertEqual(dialog.backdrop._liquid_role, "wallpaper")
            self.assertEqual(dialog.backdrop.content.gradient.colors,
                             app.liquid_design.wallpaper_colors(ui))
            self.assertIs(dialog.content, field)
            self.assertIs(dialog.actions[0], action)
            self.assertEqual(field.value, "草稿")
            ui.close_dialog()
            with patch.object(ui, "_wallpaper_path", return_value="offline-wallpaper.jpg"):
                dialog = ui.show_dialog("自定义背景", ft.Text("内容"))
            image = next(c for c in walk(dialog.backdrop) if isinstance(c, ft.Image))
            self.assertEqual(image.src, "offline-wallpaper.jpg")
            self.assertTrue(dialog.backdrop.ignore_interactions)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_flutter_dialog_keeps_its_existing_live_backdrop(self):
        ui = self.make_ui()
        self.assertIsNone(ui.show_dialog("原有路径", ft.Text("内容")).backdrop)
        ui.close_dialog()
        ui._compose_primary = SimpleNamespace(current=lambda: False)
        self.assertIsNone(ui.show_dialog("旧主界面", ft.Text("内容")).backdrop)
        ui.close_dialog()
        ui._compose_primary = SimpleNamespace(current=lambda: True)
        ui._secondary_stack = [{"surface": ft.Container()}]
        self.assertIsNone(ui.show_dialog("二级页面", ft.Text("内容")).backdrop)
        ui._secondary_stack = []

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
        for host, contacts in ((ui.friends_list_host, ui.friends), (ui.groups_list_host, ui.groups)):
            rows = host.content.controls
            has_vault = host is ui.groups_list_host and ui._secure_groups.visible
            self.assertEqual(len(rows), len(contacts) + int(has_vault))
            for row in rows[:len(contacts)]:
                self.assertEqual([c.backdrop_grouped for c in walk(row) if isinstance(c, glass_type)], [True])
            if has_vault:
                self.assertTrue(any(isinstance(c, ft.Text) and c.value == "加密群" for c in walk(rows[-1])))
                self.assertEqual([c.backdrop_grouped for c in walk(rows[-1]) if isinstance(c, glass_type)], [False])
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

    def test_native_page_retains_tree_until_client_confirms_return(self):
        ui = self.make_ui()
        ui._liquid_native_page_motion = True
        contacts = ui.contacts_tabs
        ui.open_account_page()
        entry = ui._secondary_stack[-1]
        frame = entry["surface"]
        self.assertEqual(frame._c, "JimiLiquidPageFrame")
        self.assertFalse(entry["ready"].is_set())
        self.assertFalse(any(getattr(c, "track_transform", False) for c in walk(frame)))
        body = entry["body"]
        self.assertIsNone(body.animate_position)
        asyncio.run(frame.on_settled(SimpleNamespace(opened=True)))
        self.assertTrue(entry["ready"].is_set())
        ui.show_secondary(ft.Container(content=ft.Text("更新后的账号内容")), replace=True)
        self.assertIs(ui._secondary_stack[-1], entry)
        self.assertIs(entry["body"], body)

        async def close():
            task = asyncio.create_task(ui._animate_secondary_out())
            await asyncio.sleep(0)
            self.assertFalse(frame.opened)
            self.assertFalse(task.done())
            self.assertIs(ui._secondary_stack[-1], entry)
            # A late entry acknowledgement must not override a pending return.
            await frame.on_settled(SimpleNamespace(opened=True))
            self.assertFalse(task.done())
            await frame.on_settled(SimpleNamespace(opened=False))
            await asyncio.wait_for(task, 1)
        asyncio.run(close())
        self.assertFalse(ui._secondary_stack)
        self.assertFalse(ui._secondary_closing)
        self.assertIs(ui.contacts_tabs, contacts)
        # Events from disposed native pages are ignored.
        asyncio.run(frame.on_settled(SimpleNamespace(opened=False)))
        self.assertFalse(ui._secondary_stack)

    def test_native_nested_page_and_clear_release_pending_returns(self):
        ui = self.make_ui()
        ui._liquid_native_page_motion = True
        ui.open_account_page()
        parent = ui._secondary_stack[-1]
        ui.open_appearance_page()
        child = ui._secondary_stack[-1]
        asyncio.run(child["surface"].on_settled(SimpleNamespace(opened=True)))
        async def back():
            task = asyncio.create_task(ui._animate_secondary_out())
            await asyncio.sleep(0)
            await child["surface"].on_settled(SimpleNamespace(opened=False))
            await asyncio.wait_for(task, 1)
        asyncio.run(back())
        self.assertIs(ui._secondary_stack[-1], parent)
        self.assertTrue(parent["surface"].opened)
        asyncio.run(parent["surface"].on_settled(SimpleNamespace(opened=True)))
        self.assertTrue(parent["ready"].is_set())
        async def clear():
            task = asyncio.create_task(ui._animate_secondary_out())
            await asyncio.sleep(0)
            ui._clear_secondary_views()
            await asyncio.wait_for(task, 1)
        asyncio.run(clear())
        self.assertFalse(ui._secondary_stack)
        self.assertFalse(ui._secondary_closing)

    def test_old_native_client_keeps_compatible_page_controls(self):
        ui = self.make_ui()
        self.assertFalse(ui._liquid_native_page_motion)
        ui.open_account_page()
        self.assertNotIn("native_frame", ui._secondary_stack[-1])

    def test_native_friend_and_group_chat_survive_nested_profile_return(self):
        for group in (False, True):
            ui = self.make_ui()
            ui._liquid_native_page_motion = True
            contacts = ui.contacts_tabs
            ui.open_chat(ui.groups[0] if group else ui.friends[0], is_group=group)
            chat = ui._secondary_stack[-1]
            messages, field = ui.chat_list, ui.chat_input
            field.value = "未发送草稿"
            asyncio.run(chat["surface"].on_settled(SimpleNamespace(opened=True)))
            ui.open_user_profile(ui.friends[0])
            profile = ui._secondary_stack[-1]
            async def close_profile():
                task = asyncio.create_task(ui._animate_secondary_out())
                await asyncio.sleep(0)
                await profile["surface"].on_settled(SimpleNamespace(opened=False))
                await asyncio.wait_for(task, 1)
            asyncio.run(close_profile())
            self.assertIs(ui._secondary_stack[-1], chat)
            self.assertIs(ui.chat_list, messages)
            self.assertIs(ui.chat_input, field)
            self.assertEqual(field.value, "未发送草稿")
            async def close_chat():
                task = asyncio.create_task(ui._animate_secondary_out())
                await asyncio.sleep(0)
                await chat["surface"].on_settled(SimpleNamespace(opened=False))
                await asyncio.wait_for(task, 1)
            asyncio.run(close_chat())
            self.assertFalse(ui._secondary_stack)
            self.assertIs(ui.contacts_tabs, contacts)
            self.assertIsNone(ui.active_chat)


if __name__ == "__main__":
    unittest.main()
