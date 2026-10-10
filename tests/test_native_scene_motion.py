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


if __name__ == "__main__":
    unittest.main()
