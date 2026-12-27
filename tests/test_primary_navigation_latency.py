# 测试阅读说明：本文件覆盖“导航响应与页面业务加载隔离”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline primary-navigation latency and retained-state regressions.

No frame-rate assertions depend on this machine's speed.  A representative
retained contact list must avoid rediscovering every glass control on each tap,
and keyboard acknowledgement must not hold up the primary page switch.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from flet.messaging.session import Session

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft


class PrimaryNavigationLatencyTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def make_scoped_ui(self):
        ui = self.make_ui("liquid")
        ui._native_primary_motion_scope = True
        friends = [
            {"phone": f"139{index:08d}", "nickname": f"Offline friend {index}",
             "avatar": "", "last_msg": "Retained local preview"}
            for index in range(60)
        ]
        ui.store.write_cache(ui._cache_scope(), "contacts",
                             json.dumps({"friends": friends, "groups": ui.groups}), 1)
        ui.friends = friends
        ui._primary_scene_key = None
        ui.show_primary("chat", animate=False)
        self.assertEqual(len(ui.friends), 60)
        self.assertEqual(set(ui._primary_motion_scopes), {"chat", "search", "mine"})
        for tab, scope in ui._primary_motion_scopes.items():
            self.assertIs(scope.content, ui._primary_panes[tab])
            self.assertFalse(scope.moving)
        return ui

    @staticmethod
    async def instant_sleep(_):
        return

    def finish(self, ui, target, old, direction, generation=None):
        async def settle():
            with patch.object(app.asyncio, "sleep", new=self.instant_sleep):
                await ui._animate_primary_in(
                    ui._primary_panes[target], ui._primary_panes[old], direction,
                    ui._navigation_generation if generation is None else generation,
                )
        asyncio.run(settle())

    def assert_not_moving(self, ui):
        self.assertTrue(all(not scope.moving for scope in ui._primary_motion_scopes.values()))

    def test_keyboard_geometry_events_do_not_patch_the_retained_page(self):
        ui = self.make_ui("liquid")
        ui._native_direct_primary_motion = ui._oxygen_dock_ready = True
        ui.switch_edition()
        ui.show_primary("chat", animate=False)
        page = ui.page
        session = object.__new__(Session)
        session._Session__page = page
        session._Session__conn = object()
        page.offline_session.components_mode = False
        page.offline_session.index = {page._i: page}
        page.offline_session.after_event = session.after_event

        async def sample(event_name, event):
            await page._trigger_event(event_name, {}, e=event)

        before = page.update_count
        for bottom in (24, 58, 103, 161, 234, 280, 234, 161, 103, 58, 24, 0):
            asyncio.run(sample("media_change", SimpleNamespace(view_insets=SimpleNamespace(bottom=bottom))))
            asyncio.run(sample("resize", SimpleNamespace(height=844 - bottom)))
        self.assertEqual(page.update_count - before, 0)
        self.assertEqual(ui._last_view_inset_bottom, 0)

    def test_cached_large_contact_list_switches_without_recursive_glass_discovery(self):
        ui = self.make_scoped_ui()
        ui.show_primary("mine", animate=False)
        ui.show_primary("chat", animate=False)
        chat_view = ui._primary_panes["chat"].content.content
        mine_view = ui._primary_panes["mine"].content.content
        contacts = ui.contacts_tabs
        friends_list = ui.friends_list_host.content
        groups_list = ui.groups_list_host.content
        scopes = dict(ui._primary_motion_scopes)

        with patch.object(app.liquid_design, "track_motion",
                          side_effect=AssertionError("recursive glass discovery on a native primary switch")):
            for target, old, direction in (("mine", "chat", 1), ("chat", "mine", -1)) * 2:
                ui.show_primary(target, animate=True)
                self.assertTrue(scopes[target].moving)
                self.assertTrue(scopes[old].moving)
                self.assertFalse(scopes["search"].moving)
                self.finish(ui, target, old, direction)
                self.assert_not_moving(ui)

        self.assertIs(ui._primary_panes["chat"].content.content, chat_view)
        self.assertIs(ui._primary_panes["mine"].content.content, mine_view)
        self.assertIs(ui.contacts_tabs, contacts)
        self.assertIs(ui.friends_list_host.content, friends_list)
        self.assertIs(ui.groups_list_host.content, groups_list)
        for tab, scope in scopes.items():
            self.assertIs(ui._primary_motion_scopes[tab], scope)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_all_styles_keep_search_controls_results_and_context_between_tabs(self):
        for version in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(version=version):
                ui = self.make_ui(version)
                ui.show_primary("search", animate=False)
                pane = ui._primary_panes["search"]
                view, input_control, result_host = pane.content.content, ui.aurora_input, ui.search_result_host
                input_control.value = "保留输入"
                context = ui.ai_context = [{"role": "user", "content": "保留上下文"}]
                ui.render_normal_search_results("保留结果", [{"title": "结果", "url": "https://example.invalid"}])
                for target in ("mine", "chat", "search") * 2:
                    ui.show_primary(target, animate=False)
                self.assertIs(pane.content.content, view)
                self.assertIs(ui.aurora_input, input_control)
                self.assertEqual(ui.aurora_input.value, "保留输入")
                self.assertIs(ui.search_result_host, result_host)
                self.assertIs(ui.ai_context, context)
        self.urlopen.assert_not_called()

    def test_nonanimated_reset_cancels_motion_and_stale_finish_cannot_revive_it(self):
        ui = self.make_scoped_ui()
        with patch.object(app.liquid_design, "track_motion",
                          side_effect=AssertionError("unexpected recursive glass discovery")):
            ui.show_primary("mine", animate=True)
            generation = ui._navigation_generation
            self.assertTrue(ui._primary_motion_scopes["mine"].moving)
            ui.show_primary("chat", animate=False)
            self.assert_not_moving(ui)
            self.finish(ui, "mine", "chat", 1, generation)
            self.assert_not_moving(ui)
        self.assertEqual(ui.active_tab, "chat")
        self.assertFalse(ui._navigation_transitioning)
        self.assertEqual(ui._primary_panes["chat"].offset.x, 0)

    def test_queued_liquid_taps_settle_only_the_latest_target_and_stop_motion(self):
        ui = self.make_scoped_ui()
        with patch.object(app.liquid_design, "track_motion",
                          side_effect=AssertionError("unexpected recursive glass discovery")):
            ui.show_primary("mine", animate=True)
            asyncio.run(ui.navigate_primary("search"))
            asyncio.run(ui.navigate_primary("chat"))
            self.assertEqual(ui._liquid_primary_target, "chat")
            self.assertEqual(ui.active_tab, "mine")
            self.assertFalse(ui._primary_motion_scopes["search"].moving)
            self.finish(ui, "mine", "chat", 1)
            self.assert_not_moving(ui)
            queued = [task for task in ui.page.scheduled if task[0].__name__ == "navigate_primary"]
            self.assertEqual(len(queued), 1)
            handler, args, kwargs = queued[0]
            self.assertEqual(args, ("chat",))
            asyncio.run(handler(*args, **kwargs))
            self.assertEqual(ui.active_tab, "chat")
            self.assertTrue(ui._primary_motion_scopes["chat"].moving)
            self.assertTrue(ui._primary_motion_scopes["mine"].moving)
            self.finish(ui, "chat", "mine", -1)
            self.assert_not_moving(ui)
            self.assertIsNone(ui._liquid_primary_target)

    def test_stopping_during_transition_stops_scopes_even_if_client_has_disconnected(self):
        ui = self.make_scoped_ui()
        ui.show_primary("mine", animate=True)
        self.assertTrue(ui._primary_motion_scopes["chat"].moving)
        self.assertTrue(ui._primary_motion_scopes["mine"].moving)
        with patch.object(ui._primary_motion_scopes["chat"], "update",
                          side_effect=RuntimeError("offline client")) as disconnected_update:
            ui.stop()
        disconnected_update.assert_called_once()
        self.assertTrue(ui._stopped)
        self.assert_not_moving(ui)

    def test_scope_requires_strict_native_capability_and_matching_python_control(self):
        for probe in ("motion_capabilities", "capabilities"):
            for native_flag, python_control in ((None, True), (False, True),
                    ("true", True), (1, True), (True, False), (True, True)):
                with self.subTest(probe=probe, native_flag=native_flag, python_control=python_control):
                    ui = self.make_ui("liquid")
                    reply = {"available": True, "shader_ready": True,
                             "scene_snapshot_motion": True}
                    if native_flag is not None:
                        reply["primary_motion_scope"] = native_flag
                    service = SimpleNamespace(
                        motion_capabilities=AsyncMock(return_value=reply),
                        capabilities=AsyncMock(return_value=reply),
                    )
                    ui._liquid_capability_service = service
                    with patch.object(app.liquid_design, "supports_primary_motion_scope",
                                      return_value=python_control):
                        if probe == "motion_capabilities":
                            asyncio.run(ui.prepare_page_motion())
                        else:
                            ui._liquid_ready = False
                            self.assertTrue(asyncio.run(ui._ensure_liquid_renderer()))
                    enabled = native_flag is True and python_control
                    self.assertEqual(ui._native_primary_motion_scope, enabled)
                    if enabled:
                        # Capability is part of the scene key: an already
                        # mounted compatible page gains the new wrapper.
                        old_stack = ui._primary_stack
                        ui.show_primary("chat", animate=False)
                        self.assertIsNot(ui._primary_stack, old_stack)
                        self.assertEqual(len(ui._primary_motion_scopes), 3)
                    else:
                        with patch.object(app.liquid_design, "primary_motion_scope",
                                          side_effect=AssertionError("unknown control sent to older APK")):
                            ui.show_primary("chat", animate=False)
                            ui.show_primary("mine", animate=True)
                        self.assertFalse(ui._primary_motion_scopes)
                    getattr(service, probe).assert_awaited_once()

    @staticmethod
    def deferred_focus(ui, first_task, sink):
        scheduled = [
            task for task in ui.page.scheduled[first_task:]
            if any(argument is sink for argument in task[1])
        ]
        if len(scheduled) != 1:
            raise AssertionError(f"expected one deferred focus task, found {len(scheduled)}")
        return scheduled[0]

    def test_native_focus_acknowledgement_does_not_block_primary_navigation(self):
        for version in ("legacy", "liquid"):
            with self.subTest(version=version):
                ui = self.make_ui(version)
                ui.show_primary("search", animate=False)
                ui.activate_search_input()
                sink = ui.search_focus_sink
                first_task = len(ui.page.scheduled)

                async def scenario():
                    acknowledged = asyncio.Event()
                    entered = asyncio.Event()

                    async def blocked_focus():
                        entered.set()
                        await acknowledged.wait()

                    with patch.object(sink, "focus", new=AsyncMock(side_effect=blocked_focus)) as focus:
                        await asyncio.wait_for(ui.navigate_primary("mine"), timeout=0.25)
                        self.assertEqual(ui.active_tab, "mine")
                        self.assertFalse(ui.aurora_active)
                        self.assertFalse(ui.aurora_input.show_cursor)
                        focus.assert_not_awaited()
                        handler, args, kwargs = self.deferred_focus(ui, first_task, sink)
                        pending = asyncio.create_task(handler(*args, **kwargs))
                        try:
                            await asyncio.wait_for(entered.wait(), timeout=0.25)
                            self.assertFalse(pending.done())
                            self.assertEqual(ui.active_tab, "mine")
                        finally:
                            acknowledged.set()
                            await asyncio.wait_for(pending, timeout=0.25)
                        focus.assert_awaited_once()

                asyncio.run(scenario())

    def test_deferred_focus_does_not_steal_reactivated_or_replaced_input(self):
        for invalidation in ("reactivate", "replace", "stop"):
            with self.subTest(invalidation=invalidation):
                ui = self.make_ui("legacy")
                ui.show_primary("search", animate=False)
                ui.activate_search_input()
                sink = ui.search_focus_sink
                first_task = len(ui.page.scheduled)
                with patch.object(sink, "focus", new_callable=AsyncMock) as focus:
                    asyncio.run(ui.dismiss_search_input(wait_for_focus=False))
                    handler, args, kwargs = self.deferred_focus(ui, first_task, sink)
                    if invalidation == "reactivate":
                        ui.activate_search_input()
                    elif invalidation == "replace":
                        ui.search_focus_sink = ft.TextField()
                    else:
                        ui.stop()
                    asyncio.run(handler(*args, **kwargs))
                    focus.assert_not_awaited()

    def test_normal_outside_tap_still_waits_for_keyboard_dismissal(self):
        ui = self.make_ui("legacy")
        ui.show_primary("search", animate=False)
        ui.activate_search_input()
        sink = ui.search_focus_sink

        async def scenario():
            acknowledged = asyncio.Event()
            entered = asyncio.Event()

            async def blocked_focus():
                entered.set()
                await acknowledged.wait()

            with patch.object(sink, "focus", new=AsyncMock(side_effect=blocked_focus)) as focus:
                pending = asyncio.create_task(ui.dismiss_search_input())
                try:
                    await asyncio.wait_for(entered.wait(), timeout=0.25)
                    self.assertFalse(pending.done())
                    self.assertFalse(ui.aurora_active)
                finally:
                    acknowledged.set()
                    await asyncio.wait_for(pending, timeout=0.25)
                focus.assert_awaited_once()

        asyncio.run(scenario())

    def test_classic_tap_release_does_not_restart_horizontal_tween_and_keeps_drag_chase(self):
        ui = self.make_ui("legacy")

        def event_at(position):
            return SimpleNamespace(control=ui._nav_gestures,
                local_position=ft.Offset((position + 0.5) * ui._nav_track_width / 3, 20))

        ui._navigation_press(event_at(2.0))
        horizontal_tween = ui._nav_selector.animate_offset
        recoil_tween = ui._nav_recoil.animate_offset
        self.assertEqual(horizontal_tween.duration, 330)
        self.assertEqual(recoil_tween.duration, 450)
        self.assertEqual(recoil_tween.curve, ft.AnimationCurve.EASE_IN_OUT_CUBIC)
        target = ui._nav_selector.offset
        asyncio.run(ui._commit_navigation("mine"))
        self.assertIs(ui._nav_selector.animate_offset, horizontal_tween)
        self.assertIs(ui._nav_recoil.animate_offset, recoil_tween)
        self.assertIs(ui._nav_selector.offset, target)
        self.assertEqual(ui.active_tab, "mine")
        ui._navigation_press(event_at(2.0))
        ui._navigation_drag_start(event_at(2.0))
        ui._navigation_drag_update(event_at(0.65))
        self.assertEqual(ui._nav_selector.animate_offset.duration, 90)
        self.assertEqual(ui._nav_recoil.animate_offset.duration, 90)
        self.assertEqual(ui._nav_selector.animate_scale.duration, 110)
        asyncio.run(ui._navigation_drag_end())
        self.assertEqual(ui.active_tab, "search")
        self.assertEqual(ui._nav_selector.animate_offset.duration, 330)


if __name__ == "__main__":
    unittest.main()
