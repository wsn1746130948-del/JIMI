# 测试阅读说明：本文件覆盖“手机启动时获取远程功能开关”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline feature synchronization and the actual mobile presentation entry points."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, children, ft
from jimi_feature_flags import DEFAULT_FLAGS
from jimi_feature_flags_ui import FeatureSwitches
from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL


def visible_labels(root):
    if getattr(root, "visible", True) is False:
        return []
    result = [root.value] if isinstance(root, ft.Text) else []
    for child in children(root):
        result.extend(visible_labels(child))
    return result


class MobileFeatureTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    async def test_snapshot_survives_offline_restart_and_is_scoped_to_server(self):
        ui = self.make_ui("legacy")
        state = ui._feature_flags
        with patch.object(ui, "_apply_feature_switches") as apply:
            await state.receive({"flags": {"ai_search": False, "favorites": False}, "revision": "one"})
            apply.assert_called_once()
        fresh = FeatureSwitches(ui, app._atomic_json_write)
        self.assertFalse(fresh.enabled("ai_search"))
        self.assertFalse(fresh.enabled("favorites"))
        with patch.object(ui, "call_api", new=AsyncMock(side_effect=app.ApiError("offline"))):
            await fresh.refresh()
        self.assertFalse(fresh.enabled("ai_search"))
        ui.api.base_url = "http://other.invalid"
        another = FeatureSwitches(ui, app._atomic_json_write)
        self.assertTrue(another.enabled("ai_search"))
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    async def test_edition_switch_sync_and_cache_survive_switching_server_routes(self):
        ui = self.make_ui("legacy")
        ui.api.base_url = LEGACY_SERVER_URL
        state = ui._feature_flags = FeatureSwitches(ui, app._atomic_json_write)
        ui._startup_access_ready = True
        ui.show_primary("mine", animate=False)
        self.assertIn("切换至 JIMI Oxygen", visible_labels(ui.screen_host))

        async def respond_on_direct(_):
            ui.api.route.url = DIRECT_SERVER_URL
            return {"flags": {"edition_switch": False}, "revision": "from-vps"}

        with patch.object(ui, "call_api", side_effect=respond_on_direct):
            await state.refresh()
        self.assertFalse(state.enabled("edition_switch"))
        self.assertNotIn("切换至 JIMI Oxygen", visible_labels(ui.screen_host))
        self.assertFalse(FeatureSwitches(ui, app._atomic_json_write).enabled("edition_switch"))
        app._atomic_json_write(state.path, {"server": DIRECT_SERVER_URL, "flags": {"edition_switch": False}})
        ui.api.route.url = LEGACY_SERVER_URL
        self.assertFalse(FeatureSwitches(ui, app._atomic_json_write).enabled("edition_switch"))
        await state.receive({"flags": {"edition_switch": True}, "revision": "from-tunnel"})
        self.assertIn("切换至 JIMI Oxygen", visible_labels(ui.screen_host))

    async def test_returning_from_account_repaints_the_mine_switch(self):
        ui = self.make_ui("legacy")
        ui._startup_access_ready = True
        ui.show_primary("mine", animate=False)
        ui.show_secondary(ft.Text("账号详情"), kind="account", animate=False)
        entry = ui._secondary_stack[-1]
        await ui._feature_flags.receive({"flags": {"edition_switch": False}})
        self.assertIs(ui._secondary_stack[-1], entry)
        self.assertTrue(ui._pop_secondary_now())
        self.assertNotIn("切换至 JIMI Oxygen", visible_labels(ui.screen_host))

    async def test_old_entry_response_cannot_undo_newer_entry_switches(self):
        ui = self.make_ui("legacy")
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(*_):
            entered.set()
            await release.wait()
            return {"flags": DEFAULT_FLAGS, "revision": "old"}

        with patch.object(ui, "call_api", new=AsyncMock(side_effect=delayed)), patch.object(ui, "_apply_feature_switches"):
            pending = asyncio.create_task(ui._feature_flags.refresh())
            await entered.wait()
            ui._feature_flags.stop()
            with patch.object(ui, "call_api", new=AsyncMock(return_value={"flags": {"chat": False}, "revision": "new"})):
                await ui._feature_flags.refresh()
            release.set()
            await pending
        self.assertFalse(ui.feature_enabled("chat"))
        self.assertFalse(ui.feature_enabled("friends"))
        self.assertEqual("new", ui._feature_flags.revision)

    async def test_unchanged_and_invalid_snapshots_do_not_rebuild_or_write(self):
        ui = self.make_ui("legacy")
        state = ui._feature_flags
        state.write_json = Mock()
        with patch.object(ui, "_apply_feature_switches") as apply:
            for payload in ({"flags": DEFAULT_FLAGS}, None, [], {"flags": "invalid"},
                            {"flags": {"chat": "false"}}):
                await state.receive(payload)
            apply.assert_not_called()
        state.write_json.assert_not_called()
        self.assertTrue(ui.feature_enabled("chat"))

    async def test_backgrounded_or_server_changed_response_is_discarded(self):
        ui = self.make_ui("legacy")
        state = ui._feature_flags
        state.write_json = Mock()
        with patch.object(ui, "_apply_feature_switches") as apply:
            ui._stopped = True
            await state.receive({"flags": {"chat": False}})
            ui._stopped = False
            ui.api.base_url = "http://different.invalid"
            await state.receive({"flags": {"chat": False}})
            apply.assert_not_called()
        self.assertTrue(state.enabled("chat"))
        state.write_json.assert_not_called()

    async def test_start_is_single_flight_stop_releases_task_and_resume_works(self):
        ui = self.make_ui("legacy")
        entered = asyncio.Event()

        async def pending_request(*_):
            entered.set()
            await asyncio.Event().wait()

        with (patch.object(ui.page, "run_task", side_effect=lambda fn: asyncio.create_task(fn())) as schedule,
              patch.object(ui, "call_api", new=AsyncMock(side_effect=pending_request))):
            for _ in range(10):
                ui._feature_flags.start()
            await entered.wait()
            self.assertEqual(1, schedule.call_count)
            pending = ui._feature_flags._task
            ui._feature_flags.stop()
            with self.assertRaises(asyncio.CancelledError):
                await pending
            self.assertIsNone(ui._feature_flags._task)
            with patch.object(ui, "call_api", new=AsyncMock(return_value={"flags": DEFAULT_FLAGS})):
                ui._feature_flags.start()
                await ui._feature_flags._task
            self.assertEqual(2, schedule.call_count)

    async def test_fixed_tabs_stay_available_but_disabled_page_is_empty_in_every_theme(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui._feature_flags.flags["search"] = False
                blank = ui._primary_view("search")
                self.assertIsInstance(blank, ft.Container)
                self.assertIsNone(blank.content)
                ui.build_bottom_navigation()
                self.assertEqual(("chat", "search", "mine"), ui._nav_tabs)

    async def test_disabled_cards_and_stale_callbacks_are_suppressed(self):
        ui = self.make_ui("legacy")
        ui._feature_flags.flags.update(appearance=False, favorites=False, feedback=False)
        labels = visible_labels(ui.build_mine_page())
        self.assertNotIn("外观", labels)
        self.assertNotIn("收藏", labels)
        self.assertNotIn("意见与反馈", labels)
        self.assertIn("账号", labels)
        with patch.object(ui, "show_secondary") as open_page:
            ui.open_appearance_page()
            ui.open_favorites_page()
            open_page.assert_not_called()

    async def test_heartbeat_and_business_errors_do_not_replace_entry_snapshot(self):
        ui = self.make_ui("legacy")
        payload = {"status": "success", "features": {"flags": {"ai_search": False}, "revision": "heartbeat"}}
        state = ui._feature_flags
        state.write_json = Mock()
        with patch.object(app.ApiClient, "request", return_value=payload) as request, patch.object(ui, "_apply_feature_switches") as apply:
            first = await ui.call_api(ui.api.heartbeat, ui.phone)
            self.assertIs(first, payload)
            self.assertTrue(ui.feature_enabled("ai_search"))
            request.assert_called_once()
            self.assertEqual("/api/heartbeat", request.call_args.args[1])
            for _ in range(5):
                await ui.call_api(ui.api.heartbeat, ui.phone)
            apply.assert_not_called()
            state.write_json.assert_not_called()
            request.side_effect = app.ApiError("closed", code="FEATURE_DISABLED", details=payload)
            with self.assertRaises(app.ApiError):
                await ui.call_api(ui.api.heartbeat, ui.phone)
            self.assertTrue(ui.feature_enabled("ai_search"))
            apply.assert_not_called()
            state.write_json.assert_not_called()
        self.urlopen.assert_not_called()

    async def test_completed_entry_request_is_not_repeated_until_real_background_return(self):
        ui = self.make_ui("legacy")
        state = ui._feature_flags
        permission_checks = []
        async def resume(*, check_app_permissions):
            permission_checks.append(check_app_permissions)
            state.start()
        with (patch.object(ui.page, "run_task", side_effect=lambda fn: asyncio.create_task(fn())),
              patch.object(ui, "_resume_online_tasks", new=AsyncMock(side_effect=resume)),
              patch.object(ui._background_messages, "schedule"),
              patch.object(ui._performance, "suspend"),
              patch.object(ui, "call_api", new=AsyncMock(return_value={"flags": DEFAULT_FLAGS})) as request):
            state.start()
            await state._task
            for event in (ft.AppLifecycleState.INACTIVE, ft.AppLifecycleState.RESUME,
                          ft.AppLifecycleState.SHOW):
                await ui._handle_online_lifecycle(SimpleNamespace(state=event))
            for _ in range(5):
                state.start()  # Theme rebuilds and duplicate foreground events.
            self.assertEqual(1, request.await_count)
            await ui._handle_online_lifecycle(SimpleNamespace(state=ft.AppLifecycleState.HIDE))
            await ui._handle_online_lifecycle(SimpleNamespace(state=ft.AppLifecycleState.PAUSE))
            await ui._handle_online_lifecycle(SimpleNamespace(state=ft.AppLifecycleState.SHOW))
            await state._task
            await ui._handle_online_lifecycle(SimpleNamespace(state=ft.AppLifecycleState.RESUME))
            self.assertEqual(2, request.await_count)
            self.assertEqual(permission_checks, [True, False, False, True])

    async def test_failed_entry_request_keeps_cache_without_retry_until_next_entry(self):
        ui = self.make_ui("legacy")
        state = ui._feature_flags
        state.flags["ai_search"] = False
        with (patch.object(ui.page, "run_task", side_effect=lambda fn: asyncio.create_task(fn())),
              patch.object(ui, "call_api", new=AsyncMock(side_effect=app.ApiError("offline"))) as request):
            state.start()
            await state._task
            state.start()
            self.assertEqual(1, request.await_count)
            self.assertFalse(state.enabled("ai_search"))
            state.stop()
            state.start()
            await state._task
            self.assertEqual(2, request.await_count)

    async def test_future_catalog_keys_do_not_prevent_applying_known_switches(self):
        ui = self.make_ui("legacy")
        with patch.object(ui, "_apply_feature_switches"):
            await ui._feature_flags.receive({"flags": {"favorites": False, "future_feature_v2": True}})
        self.assertFalse(ui.feature_enabled("favorites"))
        self.assertTrue(ui.feature_enabled("chat"))
        self.assertNotIn("future_feature_v2", ui._feature_flags.flags)

    async def test_disabling_friend_or_group_closes_current_chat_and_rejects_old_entry(self):
        for group in (False, True):
            with self.subTest(group=group):
                ui = self.make_ui("legacy")
                key = "groups" if group else "friends"
                item = ui.groups[0] if group else ui.friends[0]
                ui.open_chat(item, is_group=group)
                self.assertTrue(ui._secondary_stack)
                self.assertIsNotNone(ui.active_chat)
                await ui._feature_flags.receive({"flags": {key: False}})
                self.assertFalse(ui._secondary_stack)
                self.assertIsNone(ui.active_chat)
                with patch.object(ui, "show_secondary") as open_page:
                    ui.open_chat(item, is_group=group)
                    open_page.assert_not_called()
                    self.assertIsNone(ui.active_chat)

    async def test_unrelated_switch_keeps_inflight_ai_context_and_generation(self):
        ui = self.make_ui("legacy")
        original = [{"role": "user", "content": "pending question"}]
        ui.ai_context = original
        generation = ui.ai_request_generation
        await ui._feature_flags.receive({"flags": {"appearance": False}})
        self.assertEqual(generation, ui.ai_request_generation)
        self.assertIs(original, ui.ai_context)

    async def test_private_chat_switch_clears_native_session_and_blocks_new_invites(self):
        ui = self.make_ui("legacy")
        ui._startup_access_ready = True
        native = SimpleNamespace(private_chat_configure=AsyncMock(return_value={"available": True}),
                                 private_chat_invite=AsyncMock(return_value={"available": True}))
        ui._native_updater = native
        ui._apply_account_ban(None)
        ui._private_chat.contacts_checked(ui.friends)
        await ui._private_chat.sync()
        self.assertEqual(ui.phone, native.private_chat_configure.await_args.kwargs["account"])
        await ui._feature_flags.receive({"flags": {"private_chat": False}})
        await ui._private_chat.sync()
        self.assertEqual("", native.private_chat_configure.await_args.kwargs["account"])
        await ui._private_chat.invite(ui.friends[0]["phone"], lambda: True)
        native.private_chat_invite.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
