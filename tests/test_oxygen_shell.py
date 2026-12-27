"""Offline navigation and reading regressions on a real Flet control tree."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, labels, walk
from jimi_oxygen import DockChange, OxygenDock
from flet.controls.control_event import get_event_field_type


class OxygenShellTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def test_native_liquid_slide_sends_shell_first_without_losing_pending_page_changes(self):
        import msgpack
        from flet.controls.object_patch import ObjectPatch
        from flet.messaging.protocol import configure_encode_object_for_msgpack

        ui = self.make_ui("liquid")
        ui._native_direct_primary_motion = ui._oxygen_dock_ready = True
        ui.switch_edition()
        state = ui._oxygen_scenes
        slots = {name: state.panes[name].content for name in ("search", "mine", "chat")}
        for name, slot in slots.items():
            ui.show_primary(name, animate=False)
            slot.content = ft.Column(controls=[ft.Text(name)])

        def publish(old, new):
            patch_data, _, _ = ObjectPatch.from_diff(old, new, ft.BaseControl)
            message = patch_data.to_message()
            msgpack.packb(message, default=configure_encode_object_for_msgpack(ft.BaseControl))
            return [op[2:] for op in message[1:]]

        publish(None, state.host)
        publish(None, ui.bottom_nav)
        for name, slot in slots.items():
            slot.content.controls[0].value = f"{name}-changed"
        sent = {}

        def update(*controls):
            for control in controls:
                sent[control] = publish(control, control)

        with patch.object(ui.page, "update", side_effect=update):
            ui.show_primary("mine")
            self.assertEqual(list(sent), [state.host, ui.bottom_nav, slots["mine"], slots["chat"]])
            self.assertIn(["selected_index", 4], sent[state.host])
            self.assertIn(["selected_index", 4], sent[ui.bottom_nav])
            self.assertCountEqual([op[1] for op in sent[state.host] if op[0] == "hidden"], [True, False])
            self.assertEqual(sent[slots["mine"]], [["value", "mine-changed"]])
            self.assertEqual(sent[slots["chat"]], [["value", "chat-changed"]])
            state.host.on_settled(SimpleNamespace(control=state.host, index=4))
            sent.clear()
            replacement = slots["chat"].content = ft.Text("new page")
            ui.show_primary("search")
            self.assertEqual(sent[slots["search"]], [["value", "search-changed"]])
            self.assertIn(["content", replacement], sent[state.host])
            self.assertIs(replacement.parent, slots["chat"])

        # A normal parent diff must still reach parked pages after a slide.
        replacement.value = "ordinary update"
        self.assertIn(["value", "ordinary update"], publish(state.host, state.host))

    def test_failed_slide_patch_does_not_leave_the_page_isolated(self):
        ui = self.make_ui("liquid")
        ui._native_direct_primary_motion = ui._oxygen_dock_ready = True
        ui.switch_edition()
        state = ui._oxygen_scenes
        with patch.object(ui.page, "update", side_effect=RuntimeError("offline test")):
            with self.assertRaisesRegex(RuntimeError, "offline test"):
                state.publish_slide(ui, "chat")
        self.assertFalse(state.panes["home"].content.is_isolated())

    def test_liquid_chat_target_is_committed_before_cold_content_and_refresh_waits_for_settle(self):
        ui = self.make_ui("liquid")
        ui._native_direct_primary_motion = ui._oxygen_dock_ready = True
        ui.switch_edition()
        state = ui._oxygen_scenes
        ui.page.scheduled.clear()
        ui.show_primary("chat")
        self.assertEqual(state.host.selected_index, 3)
        self.assertIsNone(state.panes["chat"].content.content)
        self.assertTrue(ui._navigation_transitioning)
        ui.bottom_nav.content.on_change(SimpleNamespace(index=4))
        self.assertEqual(ui.active_tab, "chat")
        load, args, kwargs = next(t for t in ui.page.scheduled if t[0] == state.load_selected)
        asyncio.run(load(*args, **kwargs))
        self.assertIsNotNone(state.panes["chat"].content.content)
        self.assertFalse(any(t[0] == ui.refresh_contacts for t in ui.page.scheduled))
        state.host.on_settled(SimpleNamespace(index=3, control=state.host))
        self.assertFalse(ui._navigation_transitioning)
        self.assertEqual(sum(t[0] == ui.refresh_contacts for t in ui.page.scheduled), 1)

    def test_liquid_cold_destinations_start_slide_before_build_and_warm_search_is_reused(self):
        for tab in ("search", "life", "home"):
            with self.subTest(tab=tab):
                ui = self.make_ui("liquid")
                ui._native_direct_primary_motion = ui._oxygen_dock_ready = True
                ui.switch_edition()
                ui.show_primary("mine", animate=False)
                state = ui._oxygen_scenes
                ui.page.scheduled.clear()
                ui.show_primary(tab)
                slot = state.panes[tab].content
                self.assertIsNone(slot.content)
                self.assertTrue(ui._navigation_transitioning)
                self.assertEqual(state.host.selected_index, list(state.panes).index(tab))
                load, args, kwargs = next(t for t in ui.page.scheduled if t[0] == state.load_selected)
                with patch.object(ui, "_sync_search_ai_focus", wraps=ui._sync_search_ai_focus) as sync_focus:
                    asyncio.run(load(*args, **kwargs))
                self.assertIsNotNone(slot.content)
                state.host.on_settled(SimpleNamespace(control=state.host, index=state.host.selected_index))
                if tab == "search":
                    sync_focus.assert_called_once_with(tab="search")
                    search = slot.content
                    ui.show_primary("mine", animate=False)
                    ui.page.scheduled.clear()
                    ui.show_primary("search")
                    self.assertIs(slot.content, search)
                    self.assertFalse(any(task[0] == state.load_selected for task in ui.page.scheduled))
                ui.switch_edition()

    def test_superseded_cold_destination_cannot_mount_over_new_page(self):
        ui = self.make_ui("liquid")
        ui._native_direct_primary_motion = ui._oxygen_dock_ready = True
        ui.switch_edition()
        state = ui._oxygen_scenes
        ui.show_primary("life")
        load, args, kwargs = next(t for t in ui.page.scheduled if t[0] == state.load_selected)
        ui.show_primary("search", animate=False)
        asyncio.run(load(*args, **kwargs))
        self.assertIsNone(state.panes["life"].content.content)
        self.assertIsNotNone(state.panes["search"].content.content)

    def test_native_five_page_track_retains_controls_and_releases_media_after_slide(self):
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui = self.make_ui(theme)
                ui._native_direct_primary_motion = ui._oxygen_dock_ready = True
                ui.switch_edition()
                state = ui._oxygen_scenes
                track = ui.screen_host.content
                self.assertEqual(track._c, "JimiPrimaryPages")
                self.assertIsNone(ui._primary_stack)  # Three-page preloader must not fill these slots.
                self.assertEqual(ui._primary_motion_scopes, {})
                self.assertEqual(len(track.controls), 5)
                home = state.panes["home"].content.content
                ui.show_primary("chat")
                self.assertIs(ui.screen_host.content, track)
                self.assertEqual(track.selected_index, 3)
                self.assertTrue(track.animate)
                self.assertTrue(ui._navigation_transitioning)
                self.assertIs(state.panes["home"].content.content, home)
                track.on_settled(SimpleNamespace(control=track, index=2))
                self.assertTrue(ui._navigation_transitioning)  # Stale target.
                track.on_settled(SimpleNamespace(control=track, index=3))
                self.assertFalse(ui._navigation_transitioning)
                self.assertIsNone(state.panes["home"].content.content)
                self.assertIsNone(ui._oxygen_feed.panel)
                ui.show_primary("search", animate=False)
                search = state.panes["search"].content.content
                ui.show_primary("mine", animate=False)
                self.assertTrue(ui._normal_search_current(ui._normal_search_generation,
                    ui._cache_scope(), ui.search_result_host))
                self.assertTrue(ui._defer_search_paint())
                ui.show_primary("search", animate=False)
                self.assertFalse(ui._defer_search_paint())
                self.assertIs(state.panes["search"].content.content, search)
                self.assertEqual(len(track.controls), 5)
                ui.switch_edition()

    def test_retained_tabs_do_not_resave_detached_home_or_repeat_settlement(self):
        ui = self.make_ui("liquid")
        ui._native_direct_primary_motion = ui._oxygen_dock_ready = True
        ui.switch_edition()
        state = ui._oxygen_scenes
        feed = ui._oxygen_feed
        with patch.object(feed, "remember_feed") as save:
            ui.show_primary("chat")
            done = SimpleNamespace(control=state.host, index=3)
            state.host.on_settled(done)
            self.assertIsNone(state.panes["home"].content.content)
            save.assert_called_once_with(force=True)
            with patch.object(state, "settle", wraps=state.settle) as settle:
                state.host.on_settled(done)
                settle.assert_not_called()
            ui.show_primary("mine")
            state.host.on_settled(SimpleNamespace(control=state.host, index=4))
            save.assert_called_once_with(force=True)

    def test_theme_switch_replaces_old_scene_and_ignores_its_completion(self):
        ui = self.make_ui("new")
        ui._native_scene_motion = ui._native_direct_primary_motion = True
        ui.switch_edition()
        old = ui._oxygen_scenes.host
        ui.ui_version, ui._liquid_ready = "liquid", True
        ui.palette = ui._make_palette()
        ui.show_primary("chat", animate=False)
        self.assertIsNot(ui.screen_host.content, old)
        self.assertTrue(ui.contacts_tabs.edge_to_edge_pages)
        self.assertTrue(ui._scene_host.liquid_scroll)
        self.assertFalse(ui._scene_host.platform_primary)
        ui.show_primary("mine")
        old.on_settled(SimpleNamespace(control=old, index=4))
        self.assertTrue(ui._navigation_transitioning)
        ui._oxygen_scenes.host.on_settled(SimpleNamespace(control=ui._oxygen_scenes.host, index=4))
        self.assertFalse(ui._navigation_transitioning)

    def test_life_header_reserves_system_inset_on_both_capability_paths(self):
        for native in (False, True):
            with self.subTest(native=native):
                ui = self.make_ui("new")
                ui._header_viewport_ready = native
                ui.switch_edition()
                ui.show_primary("life", animate=False)
                view = ui._oxygen_scenes.panes["life"].content.content
                if native:
                    self.assertEqual(view.content._c, "JimiHeaderViewport")
                    self.assertIn("生活", labels(view.content.header))
                    self.assertFalse(ui._root_safe_area.avoid_intrusions_top)
                else:
                    self.assertIsInstance(view, ft.SafeArea)
                    self.assertTrue(view.avoid_intrusions_top)
                ui.switch_edition()

    def test_compatibility_slide_moves_whole_pages_and_parks_outgoing_page(self):
        ui = self.make_ui("new")
        ui.switch_edition()
        ui.show_primary("chat")
        state = ui._oxygen_scenes
        self.assertFalse(state.native)
        self.assertEqual(state.panes["chat"].offset.x, 1)
        self.assertEqual(state.panes["home"].offset.x, 0)
        self.assertTrue(state.blocker.visible)
        with patch("jimi_oxygen.asyncio.sleep", new=AsyncMock()):
            asyncio.run(state.slide(ui, "home", "chat", 1, state.generation))
        self.assertEqual(state.panes["chat"].offset.x, 0)
        self.assertEqual(state.panes["home"].offset.x, 2)
        self.assertFalse(state.blocker.visible)
        self.assertIsNone(state.panes["home"].content.content)

    def test_compatibility_slide_coalesces_repeated_destinations_without_snapping(self):
        ui = self.make_ui("new")
        ui.switch_edition()
        ui.show_primary("chat")
        state = ui._oxygen_scenes
        generation = state.generation
        ui.show_primary("life")
        ui.show_primary("mine")
        self.assertEqual(ui.active_tab, "chat")
        self.assertEqual(state.generation, generation)
        self.assertEqual(state.pending, "mine")
        self.assertEqual(state.panes["chat"].offset.x, 1)
        with patch("jimi_oxygen.asyncio.sleep", new=AsyncMock()):
            asyncio.run(state.slide(ui, "home", "chat", 1, generation))
        self.assertEqual(ui.active_tab, "mine")
        self.assertEqual(state.generation, generation + 1)
        self.assertIsNone(state.pending)
        with patch("jimi_oxygen.asyncio.sleep", new=AsyncMock()):
            asyncio.run(state.slide(ui, "chat", "mine", 1, state.generation))
        self.assertFalse(ui._navigation_transitioning)

    def test_roundtrip_all_themes_preserves_identity_and_settings(self):
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui = self.make_ui(theme)
                session = ui.session
                ui.switch_edition()
                self.assertTrue(ui.oxygen_active)
                self.assertEqual(app.LocalStore().settings["edition"], "oxygen")
                self.assertEqual(ui.active_tab, "home")
                self.assertEqual(labels(ui.bottom_nav), ["生活", "搜索", "首页", "聊天", "我的"])
                ui.show_primary("life", animate=False)
                self.assertIn("生活", labels(ui.screen_host))
                self.assertIn("开启定位后查看所在地区的天气", labels(ui.screen_host))
                ui.show_primary("search", animate=False)
                self.assertIsNotNone(ui._oxygen_search)
                ui._oxygen_search._select(1)
                self.assertTrue(ui._oxygen_page_back())
                self.assertEqual(ui._oxygen_search.pane, 2)
                ui.show_primary("chat", animate=False)
                ui.show_primary("mine", animate=False)
                self.assertIn("切换至 JIMI Hydrogen", labels(ui.screen_host))
                ui.open_favorites_page()
                self.assertIn("我的收藏", labels(ui._secondary_stack[-1]["body"]))
                self.assertIn("搜索收藏", labels(ui._secondary_stack[-1]["body"]))
                ui.return_to_primary("mine")
                ui.switch_edition()
                self.assertFalse(ui.oxygen_active)
                self.assertEqual(app.LocalStore().settings["edition"], "hydrogen")
                self.assertEqual(ui.active_tab, "mine")
                self.assertIs(ui.session, session)
                self.assertEqual(ui.ui_version, theme)
                self.assertNotIn("生活", labels(ui.bottom_nav))

    def test_both_oxygen_favorite_tabs_space_liquid_cards(self):
        ui = self.make_ui("liquid")
        ui.switch_edition()
        scope = ui._cache_scope()
        fixtures_data = (
            ("message", {"message": {"msg": "聊天收藏"}}, "聊天收藏"),
            ("history", {"query": "搜索收藏测试"}, "搜索收藏测试"),
        )
        for kind, payload, _ in fixtures_data:
            key = ui._favorite_key(kind, payload)
            ui.store.set_favorite(scope, key, {"kind": kind, "payload": payload, "id": key})
        ui.open_favorites_page()
        body = ui._secondary_stack[-1]["body"]
        for tab, (_, _, title) in zip(("我的收藏", "搜索收藏"), fixtures_data):
            button = next(control for control in walk(body) if isinstance(control, ft.Container)
                          and isinstance(control.content, ft.Text) and control.content.value == tab)
            button.on_click(None)
            listing = next(control for control in walk(body) if isinstance(control, ft.ListView))
            self.assertEqual(listing.spacing, 12)
            self.assertIn(title, labels(listing))

    def test_life_music_is_below_weather_and_only_on_available_oxygen_hosts(self):
        from jimi_liquid_glass import LifeMusic
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui = self.make_ui(theme)
                ui._life_music_ready = ui._native_direct_primary_motion = True
                if ui.oxygen_active:  # 构造器会读取上一子用例保存在同一临时目录的偏好。
                    ui.switch_edition()
                self.assertFalse(any(isinstance(c, LifeMusic) for c in walk(ui.screen_host)))
                ui.switch_edition()
                ui.show_primary("life", animate=False)
                listing = next(c for c in walk(ui.screen_host) if isinstance(c, ft.ListView))
                self.assertIs(listing.controls[0], ui._oxygen_weather.panel)
                card = listing.controls[1]
                self.assertIsInstance(card, LifeMusic)
                self.assertEqual(card.cache_scope, ui._cache_scope())
                self.assertEqual(ui._oxygen_scenes.host.music_scope, card.cache_scope)
                for pane in ui._oxygen_scenes.panes.values():
                    self.assertEqual(pane.content.visible, pane.content.content is not None)
                ui._oxygen_weather.paint(update=False)
                self.assertIs(listing.controls[1], card)
                ui._feature_flags.flags["oxygen_music"] = False
                ui.show_primary("life", animate=False)
                self.assertFalse(any(isinstance(c, LifeMusic) for c in walk(ui.screen_host)))
                self.assertTrue(any(c is ui._oxygen_weather.panel for c in walk(ui.screen_host)))
                self.assertEqual(ui._oxygen_scenes.host.music_scope, "")
                ui._life_music_ready = False
                ui._feature_flags.flags["oxygen_music"] = True
                ui.show_primary("life", animate=False)
                self.assertFalse(any(isinstance(c, LifeMusic) for c in walk(ui.screen_host)))

    def test_oxygen_song_results_use_full_text_but_never_change_catalog_history(self):
        from jimi_liquid_glass import LifeMusic, MusicHost
        ui = self.make_ui("new")
        ui._life_music_ready = True
        self.assertIsNone(ui._music_matches("蓝色小站"))
        ui.switch_edition()
        ui.show_primary("search", animate=False)
        self.assertIsInstance(ui._oxygen_scenes.host, MusicHost)
        results = [{"title": "别的内容", "url": "https://example.invalid/"}]
        ui.render_normal_search_results("蓝色小站 第二季", results)
        rows = ui.search_result_host.content.controls
        self.assertIsInstance(rows[0], LifeMusic)
        self.assertEqual(rows[0].query, "蓝色小站 第二季")
        self.assertIsNone(rows[0].empty_state)
        self.assertEqual(ui._compose_last_search[2], results)
        ui.render_normal_search_results("蓝色小站", [])
        self.assertIsNotNone(ui.search_result_host.content.controls[0].empty_state)
        self.assertIsInstance(ui._normal_search_error_content("蓝色小站", "离线").controls[0], LifeMusic)
        ui._feature_flags.flags["oxygen_music"] = False
        self.assertIsNone(ui._music_matches("蓝色小站"))
        ui._feature_flags.flags["oxygen_music"] = True
        ui._feature_flags.flags["oxygen_life"] = False
        self.assertIsNone(ui._music_matches("蓝色小站"))

    def test_remote_gate_rebuilds_native_dock_and_restores_preference(self):
        ui = self.make_ui("new")
        ui._oxygen_dock_ready = ui._startup_access_ready = True
        ui.switch_edition()
        self.assertIsInstance(ui.bottom_nav.content, OxygenDock)
        dock = ui.bottom_nav.content
        self.assertIs(get_event_field_type(dock, "on_change"), DockChange)
        ui.page.offline_session.index = {dock._i: dock}
        ui.page.offline_session.after_event = AsyncMock()
        asyncio.run(dock._trigger_event("change", {"index": 0}))
        self.assertEqual(ui.active_tab, "life")
        ui._feature_flags.flags["oxygen_life"] = False
        ui.show_primary("life")
        self.assertEqual(labels(ui.screen_host), [])
        previous = dict(ui._feature_flags.flags)
        ui._feature_flags.flags["oxygen"] = False
        ui._apply_feature_switches(previous)
        self.assertFalse(ui.oxygen_active)
        self.assertNotIsInstance(ui.bottom_nav.content, OxygenDock)
        self.assertEqual(ui.store.settings["edition"], "oxygen")
        previous = dict(ui._feature_flags.flags)
        ui._feature_flags.flags["oxygen"] = True
        ui._apply_feature_switches(previous)
        self.assertEqual(ui.active_tab, "home")
        self.assertIsInstance(ui.bottom_nav.content, OxygenDock)

    def test_remote_edition_button_hides_in_both_modes_and_can_be_restored(self):
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui = self.make_ui(theme)
                ui._startup_access_ready = True
                session = ui.session
                for edition, target in (("hydrogen", "Oxygen"), ("oxygen", "Hydrogen")):
                    button = f"切换至 JIMI {target}"
                    ui.show_primary("mine", animate=False)
                    self.assertIn(button, labels(ui.screen_host))

                    asyncio.run(ui._feature_flags.receive({"flags": {"edition_switch": False}}))
                    self.assertNotIn(button, labels(ui.screen_host))
                    ui.switch_edition()  # A callback queued before hiding must also be ignored.
                    self.assertEqual(ui.store.settings.get("edition", "hydrogen"), edition)
                    self.assertEqual(ui.oxygen_active, edition == "oxygen")
                    self.assertEqual(ui.active_tab, "mine")
                    self.assertIs(ui.session, session)

                    asyncio.run(ui._feature_flags.receive({"flags": {"edition_switch": True}}))
                    self.assertIn(button, labels(ui.screen_host))
                    ui.switch_edition()

    def test_grant_is_account_scoped_and_is_never_written_in_settings(self):
        ui = self.make_ui("legacy")
        bridge = AsyncMock()
        with patch.object(ui, "_app_icon_service", return_value=bridge):
            asyncio.run(ui._remember_oxygen_token("test-grant"))
            scope = ui._oxygen_grant_scope()
            bridge.oxygen_grant.assert_awaited_once_with(scope, "save", "test-grant")
            self.assertNotIn("oxygen_token", app.LocalStore().settings)
            ui.session.pop("oxygen_token")
            bridge.oxygen_grant.return_value = "restored-grant"
            self.assertEqual(asyncio.run(ui._load_oxygen_token()), "restored-grant")
            ui.session["phone"] = "different"
            self.assertNotEqual(scope, ui._oxygen_grant_scope())
            ui.store.clear_session()
            self.assertEqual("", ui._oxygen_grant_scope())

    def test_entering_oxygen_and_loading_public_home_does_not_ask_for_password(self):
        ui = self.make_ui("new")
        self.assertNotIn("oxygen_token", ui.session)
        with patch.object(ui, "show_dialog") as dialog, \
                patch.object(ui, "_load_oxygen_token", new=AsyncMock(return_value="")), \
                patch("jimi_animeko.browse_recommended_anime", return_value=([], None)), \
                patch.object(ui, "call_api", new=AsyncMock(return_value={"items": [], "next_cursor": None})) as api:
            ui.switch_edition()
            self.assertTrue(ui.oxygen_active)
            self.assertEqual(ui.active_tab, "home")
            asyncio.run(ui._oxygen_feed.load())
            self.assertTrue(ui._oxygen_feed.loaded)
            dialog.assert_not_called()
            self.assertEqual(api.await_args.args[3], "")

    def test_read_long_gallery_image_to_full_width_then_restore(self):
        ui = self.make_ui("new")
        ui.open_image_viewer("first", gallery=[("first", False), ("second", True)])
        page = next(c for c in walk(ui._secondary_stack[-1]["body"]) if isinstance(c, ft.PageView))
        first, second = page.controls
        zoom = first.content
        self.assertIsInstance(zoom, ft.InteractiveViewer)
        self.assertIsNone(first.on_long_press)
        self.assertIsNotNone(second.on_long_press)
        first.on_double_tap(None)
        self.assertIsInstance(first.content, ft.ListView)
        self.assertEqual(first.content.padding, 0)
        self.assertEqual(first.content.controls[0].fit, ft.BoxFit.FIT_WIDTH)
        self.assertIsInstance(second.content, ft.InteractiveViewer)
        first.on_double_tap(None)
        self.assertIs(first.content, zoom)
