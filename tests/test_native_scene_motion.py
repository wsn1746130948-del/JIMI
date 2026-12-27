# 测试阅读说明：本文件覆盖“原生页面入栈退栈动画”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline route integration: new clients use retained motion in every theme."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft


class NativeSceneMotionTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def test_all_four_themes_retain_native_page_and_source_until_close_ack(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui._native_scene_motion = True
                ui._mount_scene_host()
                root = ui._root_scene
                self.assertEqual(ui._scene_host._c, "JimiSceneStack")
                self.assertTrue(ui._scene_host._internals["host_positioned"])
                ui.open_account_page()
                entry = ui._secondary_stack[-1]
                frame = entry["surface"]
                self.assertEqual(frame._c, "JimiLiquidPageFrame")
                self.assertEqual(ui.ui_version, style)
                self.assertEqual(ui._scene_host.controls, [root, frame])

                async def reverse():
                    # A return is safe even before entry completion.
                    task = asyncio.create_task(ui._animate_secondary_out())
                    await asyncio.sleep(0)
                    self.assertFalse(task.done())
                    self.assertFalse(frame.opened)
                    await frame.on_settled(SimpleNamespace(opened=True))
                    self.assertFalse(entry["ready"].is_set())
                    await frame.on_settled(SimpleNamespace(opened=False))
                    await asyncio.wait_for(task, 1)

                asyncio.run(reverse())
                self.assertEqual(ui._scene_host.controls, [root])
                self.assertFalse(ui._secondary_closing)

    def test_motion_probe_does_not_load_shaders_or_change_plain_theme(self):
        ui = self.make_ui("legacy")
        ui.page.attach(ui.page._services)
        service = ui._motion_service()
        with patch.object(type(service), "_invoke_method", new=AsyncMock(
                return_value={"native_page_motion": True, "scene_snapshot_motion": True}
        )) as invoke:
            asyncio.run(ui.prepare_page_motion())
            self.assertEqual(invoke.await_args.args[0], "motion_capabilities")
        self.assertTrue(ui._native_scene_motion)
        self.assertFalse(ui._liquid_ready)
        self.assertEqual(ui.ui_version, "legacy")

    def test_late_content_refresh_cannot_replace_a_returning_page(self):
        for style in ("legacy", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui._native_scene_motion = True
                ui._mount_scene_host()
                ui.open_account_page()
                entry = ui._secondary_stack[-1]
                body = entry["body"].content
                ui.go_back()
                with patch.object(ui, "_update_transition_layer") as update:
                    ui.show_secondary(ft.Container(content=ft.Text("late refresh")),
                                      kind="account", replace=True)
                self.assertTrue(entry["body"].content is body, "Returning content must stay mounted")
                update.assert_not_called()

    def test_queued_return_cannot_close_a_newer_route_or_release_its_guard(self):
        ui = self.make_ui("liquid")
        ui._native_scene_motion = True
        ui._mount_scene_host()
        ui.open_account_page()
        ui.go_back()
        old_callback, old_args, old_kwargs = ui.page.scheduled[-1]
        ui._pop_secondary_now()
        ui.open_history_page()
        entry = ui._secondary_stack[-1]
        ui.go_back()
        callback, args, kwargs = ui.page.scheduled[-1]

        async def reverse():
            epoch = entry["surface"].motion_epoch
            await asyncio.wait_for(old_callback(*old_args, **old_kwargs), 1)
            self.assertFalse(entry["surface"].opened)
            self.assertEqual(entry["surface"].motion_epoch, epoch)
            self.assertTrue(ui._secondary_closing)
            task = asyncio.create_task(callback(*args, **kwargs))
            await asyncio.sleep(0)
            await entry["surface"].on_settled(SimpleNamespace(opened=False))
            await asyncio.wait_for(task, 1)

        asyncio.run(reverse())
        self.assertFalse(ui._secondary_stack)

    def test_duplicate_return_task_does_not_restart_the_same_native_frame(self):
        ui = self.make_ui("liquid")
        ui._native_scene_motion = True
        ui._mount_scene_host()
        ui.open_account_page()
        entry = ui._secondary_stack[-1]

        async def reverse():
            with patch.object(ui, "_update_transition_layer", wraps=ui._update_transition_layer) as update:
                task = asyncio.create_task(ui._animate_secondary_out())
                await asyncio.sleep(0)
                writes = update.call_count
                await asyncio.wait_for(ui._animate_secondary_out(), 1)
                self.assertEqual(update.call_count, writes)
                self.assertFalse(task.done())
                await entry["surface"].on_settled(SimpleNamespace(opened=False))
                await asyncio.wait_for(task, 1)

        asyncio.run(reverse())
        self.assertFalse(ui._secondary_closing)

    def test_finished_return_waiter_cannot_unlock_a_newer_return(self):
        ui = self.make_ui("liquid")
        ui._native_scene_motion = True
        ui._mount_scene_host()
        ui.open_account_page()
        old_entry = ui._secondary_stack[-1]

        async def reverse():
            ui.go_back()
            callback, args, kwargs = ui.page.scheduled[-1]
            old_task = asyncio.create_task(callback(*args, **kwargs))
            await asyncio.sleep(0)
            await old_entry["surface"].on_settled(SimpleNamespace(opened=False))
            ui.open_history_page()
            entry = ui._secondary_stack[-1]
            ui.go_back()
            callback, args, kwargs = ui.page.scheduled[-1]
            await asyncio.wait_for(old_task, 1)
            self.assertTrue(ui._secondary_closing)
            task = asyncio.create_task(callback(*args, **kwargs))
            await asyncio.sleep(0)
            await entry["surface"].on_settled(SimpleNamespace(opened=False))
            await asyncio.wait_for(task, 1)

        asyncio.run(reverse())
        self.assertFalse(ui._secondary_closing)

    def test_old_preview_keeps_original_stack_and_compatible_routes(self):
        ui = self.make_ui("new")
        ui.page.attach(ui.page._services)
        service = ui._motion_service()
        with patch.object(type(service), "_invoke_method", new=AsyncMock(
                side_effect=TimeoutError("older client")
        )):
            asyncio.run(ui.prepare_page_motion())
        ui._mount_scene_host()
        self.assertIs(type(ui._scene_host), ft.Stack)
        ui.open_account_page()
        self.assertFalse(ui._secondary_stack[-1].get("native_frame", False))

    def test_advanced_primary_latest_choice_bypasses_python_animation_queue(self):
        ui = self.make_ui("liquid")
        ui._advanced_material_ready = True
        ui.performance_mode = True
        ui._native_scene_motion = True
        ui._native_primary_motion_scope = True
        ui._mount_scene_host()
        ui.show_primary("chat", animate=False)
        stack = ui._primary_stack
        panes = dict(ui._primary_panes)
        self.assertEqual(stack._c, "JimiPrimaryPages")
        self.assertTrue(ui._scene_host.advanced_material)
        self.assertTrue(all(control._c == "JimiPrimaryMotionScope" for control in stack.controls))
        self.assertIsNone(ui._primary_panes["search"].content.content)
        with patch.object(ui, "_animate_primary_in", new=AsyncMock()) as legacy:
            for tab in ("mine", "chat", "search", "mine") * 5:
                asyncio.run(ui.navigate_primary(tab))
                self.assertEqual(ui.active_tab, tab)
                self.assertEqual(stack.selected_index, ("chat", "search", "mine").index(tab))
                self.assertIs(ui._primary_stack, stack)
                self.assertIsNone(ui._liquid_primary_target)
                if tab == "mine":
                    self.assertIsNotNone(ui._primary_panes["search"].content.content)
            legacy.assert_not_called()
        self.assertEqual(ui._primary_panes, panes)
        # A late acknowledgement from an earlier target cannot retire motion.
        ui._advanced_primary_settled(SimpleNamespace(control=stack, index=0))
        self.assertTrue(ui._navigation_transitioning)
        ui._advanced_primary_settled(SimpleNamespace(control=stack, index=2))
        self.assertFalse(ui._navigation_transitioning)

    def test_advanced_secondary_return_waits_for_native_endpoint_without_entry_wait(self):
        ui = self.make_ui("liquid")
        ui._advanced_material_ready = True
        ui.performance_mode = True
        ui._native_scene_motion = True
        ui._mount_scene_host()
        ui.open_account_page()
        entry = ui._secondary_stack[-1]
        frame = entry["surface"]
        self.assertTrue(frame.advanced_material)
        self.assertFalse(entry["ready"].is_set())

        async def reverse():
            task = asyncio.create_task(ui._animate_secondary_out())
            await asyncio.sleep(0)
            self.assertFalse(frame.opened)
            self.assertFalse(task.done())
            await frame.on_settled(SimpleNamespace(opened=False))
            await asyncio.wait_for(task, 1)

        asyncio.run(reverse())
        self.assertEqual(ui._secondary_stack, [])
        self.assertFalse(ui._secondary_closing)

    def test_advanced_reopen_invalidates_a_return_that_has_not_started(self):
        ui = self.make_ui("liquid")
        ui._advanced_material_ready = True
        ui.performance_mode = True
        ui._native_scene_motion = True
        ui._mount_scene_host()
        ui.open_account_page()
        entry = ui._secondary_stack[-1]
        frame, body = entry["surface"], entry["body"].content
        avatar = ui.account_avatar_holder
        ui.go_back()
        queued, args, kwargs = ui.page.scheduled[-1]
        scheduled_count = len(ui.page.scheduled)
        self.assertTrue(entry["closing"])
        ui.open_account_page()
        asyncio.run(queued(*args, **kwargs))
        self.assertIs(ui._secondary_stack[-1], entry)
        self.assertIs(entry["body"].content, body)
        self.assertIs(ui.account_avatar_holder, avatar)
        self.assertEqual(len(ui.page.scheduled), scheduled_count,
                         "reopening must not schedule another UID request")
        self.assertTrue(frame.opened)
        self.assertFalse(entry["closing"])
        self.assertFalse(ui._secondary_closing)

    def test_advanced_appearance_reopen_preserves_picker_references(self):
        ui = self.make_ui("liquid")
        ui._advanced_material_ready = True
        ui.performance_mode = True
        ui._native_scene_motion = True
        ui._mount_scene_host()
        ui.open_appearance_page()
        entry = ui._secondary_stack[-1]
        body, icon_picker = entry["body"].content, ui._app_icon_picker
        ui.go_back()
        with patch.object(ui, "_ui_version_selector", side_effect=AssertionError("rebuild")):
            ui.open_appearance_page()
        self.assertIs(ui._secondary_stack[-1], entry)
        self.assertIs(entry["body"].content, body)
        self.assertIs(ui._app_icon_picker, icon_picker)

    def test_advanced_reopen_retargets_active_native_return_without_stale_pop(self):
        ui = self.make_ui("liquid")
        ui._advanced_material_ready = True
        ui.performance_mode = True
        ui._native_scene_motion = True
        ui._mount_scene_host()
        ui.open_account_page()
        entry = ui._secondary_stack[-1]
        frame, body = entry["surface"], entry["body"].content

        async def reverse_twice():
            ui.go_back()
            callback, args, kwargs = ui.page.scheduled[-1]
            old_close = asyncio.create_task(callback(*args, **kwargs))
            await asyncio.sleep(0)
            self.assertFalse(frame.opened)
            ui.open_account_page()
            await asyncio.wait_for(old_close, 1)
            self.assertTrue(frame.opened)
            await frame.on_settled(SimpleNamespace(opened=False))
            self.assertIs(ui._secondary_stack[-1], entry)
            self.assertIs(entry["body"].content, body)
            await frame.on_settled(SimpleNamespace(opened=True))
            self.assertTrue(entry["ready"].is_set())
            ui.go_back()
            callback, args, kwargs = ui.page.scheduled[-1]
            new_close = asyncio.create_task(callback(*args, **kwargs))
            await asyncio.sleep(0)
            self.assertFalse(new_close.done())
            await frame.on_settled(SimpleNamespace(opened=False))
            await asyncio.wait_for(new_close, 1)

        asyncio.run(reverse_twice())
        self.assertEqual(ui._secondary_stack, [])


    def test_old_epoch_does_not_complete_a_new_close_after_reopen(self):
        ui = self.make_ui("liquid")
        ui._advanced_material_ready = True
        ui.performance_mode = True
        ui._native_scene_motion = True
        ui._mount_scene_host()
        ui.open_account_page()
        entry = ui._secondary_stack[-1]
        frame = entry["surface"]

        async def reverse():
            ui.go_back()
            first_epoch = frame.motion_epoch
            callback, args, kwargs = ui.page.scheduled[-1]
            old_close = asyncio.create_task(callback(*args, **kwargs))
            await asyncio.sleep(0)
            ui.open_account_page()
            reopened_epoch = frame.motion_epoch
            await asyncio.wait_for(old_close, 1)
            ui.go_back()
            current_epoch = frame.motion_epoch
            self.assertGreater(current_epoch, reopened_epoch)
            callback, args, kwargs = ui.page.scheduled[-1]
            close = asyncio.create_task(callback(*args, **kwargs))
            await asyncio.sleep(0)
            await frame.on_settled(SimpleNamespace(opened=False, motion_epoch=first_epoch))
            await frame.on_settled(SimpleNamespace(opened=True, motion_epoch=reopened_epoch))
            self.assertIs(ui._secondary_stack[-1], entry)
            self.assertFalse(close.done())
            self.assertFalse(entry["ready"].is_set())
            await frame.on_settled(SimpleNamespace(opened=False, motion_epoch=current_epoch))
            await asyncio.wait_for(close, 1)
        asyncio.run(reverse())
        self.assertEqual(ui._secondary_stack, [])


if __name__ == "__main__":
    unittest.main()
