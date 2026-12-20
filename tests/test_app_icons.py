# 测试阅读说明：本文件覆盖“应用图标选择与原生能力”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline launcher-choice integration; no server or real package is touched."""

import asyncio
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock

import test_ui_versions as ui_test_support


class AppIconTests(TestCase):
    def setUp(self):
        ui_test_support.UIVersionTests.setUp(self)
        self.ui = ui_test_support.UIVersionTests.make_ui(self, "legacy", seeded=True)
        self.ui.show_snack = lambda *args: self.notices.append(args)
        self.notices = []
        self.native = SimpleNamespace(
            launcher_icon_state=AsyncMock(return_value={"available": True, "icon": "classic"}),
            set_launcher_icon=AsyncMock(return_value={"available": True, "icon": "cat", "changed": True}),
        )
        self.ui._native_updater = self.native

    def test_all_styles_offer_original_and_supplied_icons(self):
        for version in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(version=version):
                self.ui.ui_version = version
                self.ui.palette = self.ui._make_palette()
                self.ui.open_appearance_page(replace=bool(self.ui._secondary_stack))
                tree = self.ui._scene_host
                text = ui_test_support.labels(tree)
                self.assertIn("应用图标", text)
                self.assertIn("旧图标", text)
                from jimi_ui_picker import StylePicker
                picker = self.ui._app_icon_picker
                self.assertIs(type(picker), StylePicker)
                self.assertEqual(picker.choices, (("classic", "旧图标"), ("cat", "新图标")))
                self.assertTrue(any(node is picker.control for node in ui_test_support.walk(tree)))
                picker.open()
                self.assertEqual([item.data for item in picker.items], ["classic", "cat"])
                self.assertIn("新图标", ui_test_support.labels(picker.overlay))
                picker.dispose()

    def test_only_flet_services_are_mounted_and_the_bridge_is_reused(self):
        registry = self.ui.page._services
        self.ui.page.attach(registry)
        self.assertIs(self.ui._app_icon_service(), self.native)
        self.assertFalse(any(item is self.native for item in registry._services))
        self.ui._native_updater = None
        service = self.ui._app_icon_service()
        self.assertIs(self.ui._app_icon_service(), service)
        self.assertEqual(sum(item is service for item in registry._services), 1)

    def test_success_persists_and_changes_checks_without_reentering_page(self):
        self.ui.open_appearance_page()
        scene = self.ui._secondary_stack[-1]
        before = dict(self.ui.store.settings)
        asyncio.run(self.ui.change_app_icon("cat"))
        self.assertIs(scene, self.ui._secondary_stack[-1])
        self.assertEqual(self.ui.app_icon, "cat")
        self.assertEqual(self.ui.store._read(self.ui.store.settings_path, {})["app_icon"], "cat")
        self.assertEqual(self.ui._app_icon_picker.value_text.value, "新图标")
        self.assertFalse(self.ui._app_icon_picker.detector.disabled)
        after = dict(self.ui.store.settings)
        after.pop("app_icon")
        self.assertEqual(before, after)
        self.native.set_launcher_icon.assert_awaited_once_with("cat")

    def test_shared_popup_selection_calls_icon_switch_not_theme_switch(self):
        self.ui.open_appearance_page()
        picker = self.ui._app_icon_picker
        picker.open()
        asyncio.run(picker.close_menu("cat"))
        self.assertEqual(self.ui.ui_version, "legacy")
        self.assertTrue(any(task[0].__name__ == "change_app_icon" and task[1] == ("cat",)
                            for task in self.ui.page.scheduled))

    def test_original_icon_can_be_restored(self):
        self.ui.app_icon = "cat"
        self.native.set_launcher_icon.return_value = {"available": True, "icon": "classic", "changed": True}
        asyncio.run(self.ui.change_app_icon("classic"))
        self.assertEqual(self.ui.app_icon, "classic")

    def test_missing_native_support_does_not_pretend_success(self):
        self.native.set_launcher_icon.return_value = {"available": False, "reason": "android_only"}
        asyncio.run(self.ui.change_app_icon("cat"))
        self.assertEqual(self.ui.app_icon, "classic")
        self.assertNotIn("app_icon", self.ui.store.settings)
        self.assertTrue(self.notices[-1][1])
        self.assertIsNone(self.ui._app_icon_pending)

    def test_native_state_recovers_selection_after_python_settings_are_cleared(self):
        self.native.launcher_icon_state.return_value = {"available": True, "icon": "cat"}
        asyncio.run(self.ui._load_app_icon())
        self.assertEqual(self.ui.app_icon, "cat")
        self.assertEqual(self.ui.store.settings["app_icon"], "cat")

    def test_old_recent_task_keeps_page_and_choice_until_user_reopens_launcher(self):
        self.ui.open_appearance_page()
        scene = self.ui._secondary_stack[-1]
        session = dict(self.ui.session)
        self.native.set_launcher_icon.return_value = {
            "available": False, "reason": "launcher_entry_refresh_required"}
        asyncio.run(self.ui.change_app_icon("cat"))
        self.assertIs(scene, self.ui._secondary_stack[-1])
        self.assertEqual(self.ui.session, session)
        self.assertEqual(self.ui.app_icon, "classic")
        self.assertNotIn("app_icon", self.ui.store.settings)
        self.assertIsNone(self.ui._app_icon_pending)
        self.assertFalse(self.ui._app_icon_picker.detector.disabled)
        self.assertEqual(self.notices[-1][0], "请先从最近任务划掉 JIMI，再从桌面图标打开一次后切换图标。")

    def test_late_initial_query_cannot_undo_user_selection(self):
        async def exercise():
            started, finish = asyncio.Event(), asyncio.Event()

            async def delayed_state():
                started.set()
                await finish.wait()
                return {"available": True, "icon": "classic"}

            self.native.launcher_icon_state.side_effect = delayed_state
            query = asyncio.create_task(self.ui._load_app_icon())
            await asyncio.wait_for(started.wait(), 3)
            await self.ui.change_app_icon("cat")
            finish.set()
            await query

        asyncio.run(exercise())
        self.assertEqual(self.ui.app_icon, "cat")

    def test_busy_switch_rejects_repeated_requests(self):
        async def exercise():
            started, finish = asyncio.Event(), asyncio.Event()

            async def delayed_switch(icon):
                started.set()
                await finish.wait()
                return {"available": True, "icon": icon, "changed": True}

            self.native.set_launcher_icon.side_effect = delayed_switch
            switch = asyncio.create_task(self.ui.change_app_icon("cat"))
            await asyncio.wait_for(started.wait(), 3)
            await self.ui.change_app_icon("classic")
            finish.set()
            await switch

        asyncio.run(exercise())
        self.native.set_launcher_icon.assert_awaited_once()
        self.assertEqual(self.ui.app_icon, "cat")

    def test_transient_query_failure_can_retry_on_next_appearance(self):
        self.native.launcher_icon_state.side_effect = [
            asyncio.TimeoutError(), {"available": True, "icon": "cat"}]
        asyncio.run(self.ui._load_app_icon())
        self.assertFalse(self.ui._app_icon_checked)
        self.ui.open_appearance_page()
        self.assertTrue(self.ui._app_icon_loading)
        asyncio.run(self.ui._load_app_icon())
        self.assertTrue(self.ui._app_icon_checked)
        self.assertEqual(self.ui.app_icon, "cat")

    def test_switch_timeout_queues_real_state_reconciliation(self):
        self.native.set_launcher_icon.side_effect = asyncio.TimeoutError()
        self.native.launcher_icon_state.return_value = {"available": True, "icon": "cat"}
        asyncio.run(self.ui.change_app_icon("cat"))
        self.assertFalse(self.ui._app_icon_checked)
        self.assertTrue(self.ui._app_icon_loading)
        self.assertTrue(any(task[0].__name__ == "_load_app_icon" for task in self.ui.page.scheduled))
        asyncio.run(self.ui._load_app_icon())
        self.assertEqual(self.ui.app_icon, "cat")
