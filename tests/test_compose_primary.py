# 测试阅读说明：本文件覆盖“原生三个主页面的数据投影”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline integration of the native model/action boundary, not an FPS claim."""
import asyncio
import json
import hashlib
from pathlib import Path
import tomllib
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft
import jimi_compose_ui as compose


class ComposePrimaryTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def native_ui(self):
        ui = self.make_ui()
        ui._compose_primary_ready = True
        ui._native_scene_motion = True
        ui._mount_scene_host()
        ui.show_primary("chat", animate=False)
        return ui

    def send(self, ui, name, **payload):
        controller = ui._compose_primary
        return controller.action(SimpleNamespace(payload=json.dumps({
            "generation": controller.generation, "name": name, "payload": payload})))

    def test_mount_replaces_visible_flutter_pages_and_navigation(self):
        ui = self.native_ui()
        self.assertEqual(ui.screen_host.content._c, "JimiComposePrimary")
        self.assertFalse(ui.bottom_nav.visible)
        self.assertTrue(ui._scene_host.platform_primary)
        self.assertFalse(ui._uses_native_primary)
        model = json.loads(ui.screen_host.content.model)
        self.assertEqual(model["phone"], ui.phone)
        self.assertEqual(model["friends"][0]["name"], "Offline friend")
        self.assertNotIn("13900000000", model["friends"][0]["subtitle"])
        self.assertEqual(model["groups"][0]["name"], "Offline group")
        self.assertTrue(all(p.content.content is not None for p in ui._primary_panes.values()))

    def test_remote_edition_button_is_hidden_from_native_mine_and_stale_action(self):
        ui = self.native_ui()
        ui._startup_access_ready = True
        ui.show_primary("mine", animate=False)
        self.assertTrue(json.loads(ui.screen_host.content.model)["edition_switch"])

        asyncio.run(ui._feature_flags.receive({"flags": {"edition_switch": False}}))
        self.assertFalse(json.loads(ui.screen_host.content.model)["edition_switch"])
        asyncio.run(self.send(ui, "oxygen"))
        self.assertFalse(ui.oxygen_active)
        self.assertEqual(ui.active_tab, "mine")
        self.urlopen.assert_not_called()

    def test_tabs_retain_native_view_and_ignore_old_ack(self):
        ui = self.native_ui()
        view = ui.screen_host.content
        content_revision = json.loads(view.model)["content_revision"]
        asyncio.run(self.send(ui, "tab", index=2, serial=2))
        asyncio.run(self.send(ui, "tab", index=1, serial=1))
        self.assertEqual(ui.active_tab, "mine")
        self.assertIs(ui.screen_host.content, view)
        self.assertEqual(json.loads(view.model)["nav_ack"], 2)
        self.assertEqual(json.loads(view.model)["content_revision"], content_revision)
        old = view.model
        compose.sync(ui)
        self.assertEqual(view.model, old)

    def test_keyboard_samples_and_navigation_ack_do_not_rebuild_business_model(self):
        ui = self.native_ui()
        ui._compose_edge_to_edge_ready = True
        controller = ui._compose_primary
        with patch.object(controller, "model", side_effect=AssertionError("full model during IME/tap")), \
             patch.object(controller, "media", side_effect=AssertionError("avatar lookup during IME/tap")), \
             patch.object(ui, "_flush_primary_content") as flush:
            revision = json.loads(controller.control.model)["content_revision"]
            for bottom in (10, 70, 180, 290, 320):
                ui._handle_page_media_change(SimpleNamespace(view_insets=SimpleNamespace(bottom=bottom)))
            asyncio.run(self.send(ui, "tab", index=2, serial=1))
            self.assertEqual(json.loads(controller.control.model)["content_revision"], revision)
            flush.assert_not_called()
        self.assertEqual(ui.active_tab, "mine")

    def test_geometry_only_updates_do_not_change_content_revision(self):
        ui = self.native_ui()
        ui._compose_edge_to_edge_ready = True
        controller = ui._compose_primary
        before = json.loads(controller.control.model)
        with patch.object(compose, "_safe_insets", return_value={"top": 28., "bottom": 0., "left": 0., "right": 0.}), \
             patch.object(controller, "model", side_effect=AssertionError("geometry rebuilt content")):
            compose.sync_geometry(ui)
            after = json.loads(controller.control.model)
            self.assertGreater(after["revision"], before["revision"])
            self.assertEqual(after["content_revision"], before["content_revision"])
            self.assertEqual(after["safe_insets"]["top"], 28.)
            compose.sync_geometry(ui)
            self.assertEqual(json.loads(controller.control.model)["revision"], after["revision"])

    def test_large_contact_lists_do_not_cross_the_bridge_for_tab_or_ime_updates(self):
        ui = self.native_ui()
        ui._compose_shell_model_ready = True
        controller = ui._compose_primary
        ui.friends = [dict(phone=str(i), nickname=f"离线联系人 {i}") for i in range(1000)]
        controller.sync(update=False)
        original = controller.control.model
        ui.active_tab = "mine"
        controller.sync_navigation()
        self.assertIs(controller.control.model, original)
        shell = json.loads(controller.control.shell_model)
        self.assertEqual(shell["content_revision"], json.loads(original)["content_revision"])
        self.assertEqual(shell["tab"], 2)
        self.assertLess(len(controller.control.shell_model.encode()), 300)
        self.assertNotIn("friends", shell)

    def test_native_motion_blocks_preparation_and_coalesces_models_until_settle(self):
        ui = self.native_ui()
        controller = ui._compose_primary
        async def scenario():
            with patch.object(ui, "_flush_primary_content") as flush, \
                 patch.object(ui._performance, "schedule") as prepare, \
                 patch.object(controller, "model", wraps=controller.model) as model:
                await self.send(ui, "tab", index=2, serial=1)
                await self.send(ui, "navigation_motion", serial=1, active=True)
                self.assertTrue(ui._navigation_transitioning)
                self.assertFalse(ui._performance._quiet())
                for _ in range(5):
                    compose.sync(ui)
                model.assert_not_called()
                with patch.object(compose.asyncio, "sleep", new_callable=AsyncMock):
                    await controller.after_navigation(1)
                flush.assert_not_called()
                prepare.assert_not_called()
                await self.send(ui, "navigation_motion", serial=0, active=False)
                self.assertTrue(ui._navigation_transitioning)
                await self.send(ui, "navigation_motion", serial=1, active=False)
                self.assertFalse(ui._navigation_transitioning)
                model.assert_called_once()
                flush.assert_called_once()
                prepare.assert_called_once()
                await self.send(ui, "navigation_motion", serial=1, active=False)
                self.assertEqual(prepare.call_count, 1)
        asyncio.run(scenario())

    def test_motion_end_releases_guard_even_if_secondary_opened(self):
        ui = self.native_ui()
        async def scenario():
            await self.send(ui, "tab", index=2, serial=1)
            await self.send(ui, "navigation_motion", serial=1, active=True)
            ui.open_account_page()
            await self.send(ui, "navigation_motion", serial=1, active=False)
            self.assertFalse(ui._navigation_transitioning)
            self.assertTrue(ui._secondary_stack)
        asyncio.run(scenario())

    def test_delayed_refresh_cannot_update_after_new_navigation_or_logout(self):
        ui = self.native_ui()
        controller = ui._compose_primary
        async def scenario():
            with patch.object(compose.asyncio, "sleep", new_callable=AsyncMock), \
                 patch.object(ui, "refresh_contacts", new_callable=AsyncMock) as refresh, \
                 patch.object(ui, "_flush_primary_content") as flush:
                controller.nav_ack = 2
                await controller.after_navigation(1)
                refresh.assert_not_awaited()
                flush.assert_not_called()
                await controller.after_navigation(2)
                refresh.assert_awaited_once_with(False)
                flush.assert_called_once()
                ui._stopped = True
                await controller.after_navigation(2)
                self.assertEqual(refresh.await_count, 1)
        asyncio.run(scenario())

    def test_actions_use_existing_business_and_source_bounds(self):
        ui = self.native_ui()
        with patch.object(ui, "open_chat") as chat:
            asyncio.run(self.send(ui, "chat", id="13900000000", group=False, bounds=[10, 70, 340, 76]))
            chat.assert_called_once_with(ui.friends[0], is_group=False)
            self.assertEqual(ui._last_press_source["top"], 70)
            asyncio.run(self.send(ui, "chat", id="untrusted", group=False))
            self.assertEqual(chat.call_count, 1)
        for name, method in {"account": "open_account_page", "appearance": "open_appearance_page",
                             "search_preferences": "open_search_preferences_page",
                             "favorites": "open_favorites_page", "add_friend": "open_add_friend_dialog",
                             "create_group": "open_create_group_dialog", "history": "open_history_page",
                             "cleanup": "open_storage_cleanup", "policies": "open_policies_page",
                             "feedback": "open_feedback_page"}.items():
            with patch.object(ui, method) as action:
                asyncio.run(self.send(ui, name))
                action.assert_called_once_with()

    def test_gate_rejects_stale_account_secondary_ban_and_policy(self):
        ui = self.native_ui()
        with patch.object(ui, "open_account_page") as action:
            for field, value in [("_full_account_ban", True), ("_ui_switch_pending", True), ("_secondary_stack", [1])]:
                with patch.object(ui, field, value):
                    asyncio.run(self.send(ui, "account"))
            with patch.object(ui, "_policy_pending", return_value=True):
                asyncio.run(self.send(ui, "account"))
            with patch.object(ui, "_cache_scope", return_value="another-account"):
                asyncio.run(self.send(ui, "account"))
            asyncio.run(ui._compose_primary.action(SimpleNamespace(payload='{"name":"account","generation":"old"}')))
            action.assert_not_called()

    def test_compose_row_flight_matches_the_opened_friend_or_group_header(self):
        for group in (False, True):
            with self.subTest(group=group):
                ui = self.native_ui()
                ui._chat_avatar_flight_ready = True
                compose.sync(ui)
                model = json.loads(ui.screen_host.content.model)
                row = model["groups" if group else "friends"][0]
                self.assertTrue(row["flight_id"])
                self.assertNotEqual(row["flight_id"], model["friends" if group else "groups"][0]["flight_id"])
                asyncio.run(self.send(ui, "chat", id=row["id"], group=group,
                                      bounds=[14, 242, 345, 72], flight_id=row["flight_id"]))
                frame = ui._secondary_stack[-1]["surface"]
                self.assertEqual(frame.flight_id, row["flight_id"])
                self.assertEqual(ui.active_chat["id"], row["id"])
        self.urlopen.assert_not_called()

    def test_only_a_chat_tap_with_a_current_matching_id_can_start_a_flight(self):
        ui = self.native_ui()
        ui._chat_avatar_flight_ready = True
        friend, group = ui.friends[0], ui.groups[0]
        group_flight = ui._chat_avatar_flight_id(group, True)
        with patch.object(ui, "open_chat") as chat, patch.object(ui, "open_user_profile") as profile:
            for extra in ({}, {"flight_id": group_flight}):
                asyncio.run(self.send(ui, "chat", id=friend["phone"], group=False, **extra))
                chat.assert_called_with(friend, is_group=False)
            asyncio.run(self.send(ui, "profile", id=friend["phone"], group=False,
                                  flight_id=ui._chat_avatar_flight_id(friend, False)))
            profile.assert_called_once_with(friend)
            self.assertEqual(chat.call_count, 2)
            asyncio.run(self.send(ui, "profile", id=group["id"], group=True, flight_id=group_flight))
            chat.assert_called_with(group, is_group=True)
            ui._chat_avatar_flight_ready = False
            asyncio.run(self.send(ui, "chat", id=group["id"], group=True, flight_id=group_flight))
            chat.assert_called_with(group, is_group=True)

    def test_real_cached_search_updates_compose_and_favorite(self):
        ui = self.native_ui()
        ui._search_catalogs[ui._cache_scope()] = {"测试": ["https://example.invalid/result"]}
        asyncio.run(self.send(ui, "tab", index=1, serial=1))
        with patch.object(ui, "favorite_button", side_effect=AssertionError("built invisible result card")):
            asyncio.run(self.send(ui, "search", query="测试"))
            asyncio.run(self.send(ui, "navigation_motion", serial=1, active=False))
        model = json.loads(ui.screen_host.content.model)
        self.assertEqual(model["results"][0]["title"], "测试")
        self.assertFalse(model["search_loading"])
        asyncio.run(self.send(ui, "result_favorite", index=0, result_generation=model["result_generation"]))
        self.assertTrue(json.loads(ui.screen_host.content.model)["results"][0]["favorite"])
        with patch.object(ui, "open_share_result_dialog") as share:
            asyncio.run(self.send(ui, "result_share", index=0, result_generation=-1))
            share.assert_not_called()
            asyncio.run(self.send(ui, "result_share", index=0, result_generation=model["result_generation"]))
            share.assert_called_once()
        self.urlopen.assert_not_called()

    def test_search_errors_and_offline_announcement_are_mirrored(self):
        ui = self.native_ui()
        ui.announcement_cache = "离线公告"
        compose.search_error(ui, "暂时无法联网")
        model = json.loads(ui.screen_host.content.model)
        self.assertEqual(model["announcement"], "离线公告")
        self.assertEqual(model["search_error"], "暂时无法联网")
        self.assertTrue(model["searched"])

    def test_leaving_search_results_restores_native_home_and_retains_query(self):
        for action in ("back", "search_home", "leave"):
            with self.subTest(action=action):
                ui = self.native_ui()
                ui.announcement_cache = "离线公告"
                ui.show_primary("search", animate=False)
                ui._search_catalogs[ui._cache_scope()] = {"测试": ["https://example.invalid/result"]}
                asyncio.run(self.send(ui, "search", query="测试"))
                self.assertTrue(compose.has_search_results(ui))
                self.assertIs(ui.search_result_host.content, ui._search_home_list)
                generation = ui._compose_primary.result_generation
                if action == "back":
                    ui.go_back()
                elif action == "search_home":
                    asyncio.run(self.send(ui, "search_home"))
                else:
                    asyncio.run(self.send(ui, "tab", index=2, serial=1))
                    asyncio.run(self.send(ui, "navigation_motion", serial=1, active=False))
                    asyncio.run(self.send(ui, "tab", index=1, serial=2))
                    asyncio.run(self.send(ui, "navigation_motion", serial=2, active=False))
                snapshot = json.loads(ui.screen_host.content.model)
                self.assertFalse(snapshot["searched"])
                self.assertFalse(snapshot["results"])
                self.assertFalse(compose.has_search_results(ui))
                self.assertIsNone(ui._compose_last_search)
                self.assertEqual(snapshot["query"], "测试")
                self.assertEqual(snapshot["announcement"], "离线公告")
                self.assertGreater(snapshot["result_generation"], generation)
                self.urlopen.assert_not_called()

    def test_focus_dismissal_does_not_run_hidden_python_glow(self):
        ui = self.native_ui()
        asyncio.run(self.send(ui, "focus", active=True))
        self.assertTrue(ui.aurora_active)
        with patch.object(ui, "set_aurora_focus") as old:
            asyncio.run(ui.dismiss_search_input())
            old.assert_not_called()
        self.assertFalse(ui.aurora_active)
        self.assertEqual(json.loads(ui.screen_host.content.model)["dismiss_focus"], 1)

    def test_actual_secondary_return_keeps_compose_identity(self):
        ui = self.native_ui()
        view = ui.screen_host.content
        asyncio.run(self.send(ui, "account", bounds=[20, 200, 350, 70]))
        self.assertTrue(ui._secondary_stack)
        self.assertIs(ui.screen_host.content, view)
        ui._pop_secondary_now()
        self.assertFalse(ui._secondary_stack)
        self.assertIs(ui.screen_host.content, view)
        self.assertFalse(ui.bottom_nav.visible)

    def test_old_apk_and_other_styles_do_not_receive_platform_control(self):
        ui = self.make_ui()
        self.assertFalse(compose.enabled(ui))
        self.assertNotEqual(ui.screen_host.content._c, "JimiComposePrimary")
        ui._compose_primary_ready = True
        for style in ("legacy", "new", "millennium"):
            ui.ui_version = style
            self.assertFalse(compose.enabled(ui))

    def test_native_transport_error_returns_to_existing_renderer(self):
        ui = self.native_ui()
        self.assertIsNone(ui.friends_list_host.content)
        with patch.object(ui, "build_contact_card", wraps=ui.build_contact_card) as build:
            ui.friends = [{"phone": str(i), "nickname": f"联系人{i}"} for i in range(100)]
            ui.render_contact_list(update=True)
            build.assert_not_called()
            self.assertEqual(len(json.loads(ui.screen_host.content.model)["friends"]), 100)
            asyncio.run(self.send(ui, "renderer_error", message="invalid_model"))
        self.assertFalse(ui._compose_primary_ready)
        self.assertNotEqual(ui.screen_host.content._c, "JimiComposePrimary")
        self.assertEqual(len(ui.friends_list_host.content.controls), 100)

    def test_only_missing_native_avatars_request_one_batched_refresh(self):
        ui = self.native_ui()
        controller = ui._compose_primary
        urls = [f"https://example.invalid/avatar/{i}" for i in range(25)]
        ui.friends = [{"phone": str(i), "avatar": url} for i, url in enumerate(urls)]
        with patch.object(ui, "_media_source", side_effect=lambda url: url):
            controller.sync()
        loop = Mock()
        with patch.object(compose.asyncio, "get_running_loop", return_value=loop):
            controller.media_ready("https://example.invalid/chat-photo")
            loop.call_later.assert_not_called()
            for url in urls:
                controller.media_ready(url)
            loop.call_later.assert_called_once()
        with patch.object(ui, "_media_source", return_value="/cache/downloaded"):
            loop.call_later.call_args.args[1]()
        self.assertTrue(all(row["avatar"] == "/cache/downloaded" for row in controller._model["friends"]))
        controller.media_ready(urls[0])  # Already current, no event loop needed.

    def test_building_native_profile_badge_does_not_open_the_ai_counter(self):
        ui = self.native_ui()
        with patch.object(ui, "_current_ai_release", side_effect=AssertionError("read AI model for badge")), \
             patch.object(ui.store, "question_counter", side_effect=AssertionError("opened quota file")):
            self.assertFalse(ui._compose_primary.model()["plus_active"])

    def test_theme_changes_retain_view_and_refresh_native_palette(self):
        ui = self.native_ui()
        view = ui.screen_host.content
        asyncio.run(self.send(ui, "appearance"))
        ui.change_dark_mode(True)
        self.assertIs(ui.screen_host.content, view)
        self.assertTrue(json.loads(view.model)["dark"])
        self.assertTrue(ui._secondary_stack)

    def test_native_avatars_use_existing_cache_not_a_second_http_client(self):
        ui = self.native_ui()
        with patch.object(ui, "_media_source", return_value="http://example.invalid/avatar.png"):
            self.assertEqual(ui._compose_primary.media("/avatar.png"), "")
        with patch.object(ui, "_media_source", return_value="/data/jimi/media/avatar.png"):
            self.assertEqual(ui._compose_primary.media("/avatar.png"), "/data/jimi/media/avatar.png")

    def test_vendored_source_hashes_and_wheel_inclusion(self):
        extension = Path(__file__).resolve().parents[1] / "extensions/jimi-liquid-glass"
        root = extension / "src/flutter/jimi_liquid_glass/android/upstream"
        manifest = json.loads((root / "PROVENANCE.json").read_text())
        self.assertEqual(manifest["commit"], "65ab177e90e5c1d8c62e70cf7755841982da65f6")
        self.assertEqual(len(manifest["files"]), 41)
        for path, digest in manifest["files"].items():
            content = (root / path).read_text(encoding="utf-8").rstrip() + "\n"
            self.assertEqual(hashlib.sha256(content.encode()).hexdigest(), digest, path)
        config = tomllib.loads((extension / "pyproject.toml").read_text())
        includes = config["tool"]["setuptools"]["package-data"]["flutter.jimi_liquid_glass"]
        self.assertIn("android/upstream/**/*.kt", includes)
        self.assertIn("android/src/androidMain/kotlin/**/*.kt", includes)
        self.assertIn("android/src/main/res/**/*.xml", includes)


if __name__ == "__main__":
    unittest.main()
