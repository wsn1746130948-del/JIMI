"""Offline vault checks. No real accounts, cameras, or network."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import flet as ft
from jimi_secure_groups_ui import SecureGroups, vault_endpoint
from jimi_server_connection import LEGACY_SERVER_URL, DIRECT_SERVER_URL
from jimi_ui_tokens import ThemePalette


class SecureGroupsUiTests(unittest.TestCase):
    def test_known_legacy_route_uses_verified_tls_origin(self):
        self.assertEqual(vault_endpoint(LEGACY_SERVER_URL), DIRECT_SERVER_URL)
        for url in ("http://example.org", "https://user@example.org", "https://example.org?route=abc"):
            with self.assertRaises(ValueError):
                vault_endpoint(url)

    def test_only_logout_marks_erase_and_waits_for_native_ack(self):
        ui = Mock()
        ui.store.settings = {"secure_group_scope": "account-login-key"}
        ui.session = {"uid": "test"}
        ui._cache_scope.return_value = "test-scope"
        ui.phone = "fixture"
        ui._stopped = False
        controller = SecureGroups(ui)
        self.assertNotIn("secure_group_erasing", ui.store.settings)
        self.assertTrue(controller.begin_logout())
        self.assertTrue(controller.begin_logout())
        self.assertTrue(ui.store.settings["secure_group_erasing"])
        ui.page.run_task.assert_called_once()
        native = ui._app_icon_service.return_value
        native.secure_groups = AsyncMock(return_value={"available": False})
        asyncio.run(controller._erase("account-login-key"))
        ui._finish_logout.assert_not_called()
        native.secure_groups.return_value = {"available": True}
        controller.begin_logout()
        asyncio.run(controller._erase("account-login-key"))
        ui._finish_logout.assert_called_once()

    def test_residual_cleanup_only_after_confirmation_for_same_account(self):
        ui = Mock(phone="fixture")
        ui._startup_access_ready = True
        ui._full_account_ban = ui._policy_gate_visible = False
        ui._policy_pending.return_value = False
        ui.page._dialogs.controls = []
        ui.session = {"uid": "test"}
        ui._cache_scope.return_value = "scope"
        ui._stopped = False
        vault = SecureGroups(ui)
        native = ui._app_icon_service.return_value
        native.secure_groups = AsyncMock(return_value={"available": True, "bytes": 0})
        asyncio.run(vault.check_residue(ui.session))
        ui.show_dialog.assert_not_called()
        native.secure_groups.return_value = {"available": True, "bytes": 137, "ticket": "state"}
        asyncio.run(vault.check_residue(ui.session))
        _, content, actions = ui.show_dialog.call_args.args
        self.assertIn("137", content.value)
        ui.session = {"uid": "another"}
        asyncio.run(actions[1].on_click(None))
        self.assertEqual(native.secure_groups.await_count, 2)

    def test_failed_logout_intent_save_preserves_keys_and_allows_retry(self):
        ui = Mock()
        scope = "a1" * 32
        ui.store.settings = {"secure_group_scope": scope}
        ui.store.save_settings.side_effect = OSError("fixture storage busy")
        vault = SecureGroups(ui)
        self.assertTrue(vault.begin_logout())
        self.assertEqual(ui.store.settings, {"secure_group_scope": scope})
        self.assertFalse(vault.erasing)
        ui.page.run_task.assert_not_called()
        ui.store.save_settings.side_effect = None
        self.assertTrue(vault.begin_logout())
        ui.page.run_task.assert_called_once_with(vault._erase, scope)

    def test_entry_android_only_and_no_cross_account_rows(self):
        ui = Mock(phone="phone")
        vault = SecureGroups(ui)
        ui.page.platform = ft.PagePlatform.WINDOWS
        self.assertFalse(vault.visible)
        ui.page.platform = ft.PagePlatform.ANDROID
        self.assertTrue(vault.visible)
        ui.phone = ""
        self.assertFalse(vault.visible)

    def test_signed_apk_and_hot_update_reopen_the_original_login_scope(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from jimitalk_phone import LocalStore, MobileUI
        from jimi_update_boot import select_slot
        from test_update_client import Fixture, REPOSITORY

        signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        for hot in (True, False):
            with self.subTest(hot=hot), tempfile.TemporaryDirectory(dir=REPOSITORY.anchor) as tmp:
                fixture = Fixture(tmp, signing_key)
                with patch.dict(os.environ, {"FLET_APP_STORAGE_DATA": str(Path(tmp) / "data")}):
                    old_store = LocalStore()
                    scope = "a7" * 32
                    old_store.settings.update(phone="fixture", server_url=LEGACY_SERVER_URL, secure_group_scope=scope)
                    if hot:
                        old_store.settings["secure_group_erasing"] = "false"
                    old_store.save_settings()
                    saved = old_store.settings_path.read_bytes()
                    _, new, release = fixture.setup(**({} if hot else {"native": b"new host"}))
                    if hot:
                        fixture.engine.stage_hot(release)
                        self.assertTrue(select_slot(fixture.engine, fixture.engine.state()["runtime"]).is_file())
                    else:
                        self.assertEqual(fixture.engine.prepare_apk(release).read_bytes(), new.read_bytes())
                        fixture.engine.set_runtime(new)

                    ui = Mock(phone="fixture")
                    ui.page.platform = ft.PagePlatform.ANDROID
                    ui._stopped = ui._full_account_ban = False
                    ui.store = LocalStore()
                    ui.session = dict(ui.store.settings)
                    ui.api.base_url = LEGACY_SERVER_URL
                    ui._cache_scope.side_effect = lambda: MobileUI._cache_scope(ui)
                    vault = SecureGroups(ui)
                    initial_owner = vault.owner()
                    ui.session["uid"] = "now-synced"
                    ui.api.base_url = DIRECT_SERVER_URL
                    native = ui._app_icon_service.return_value
                    native.secure_groups = AsyncMock(return_value={"available": True})
                    ui.input_field.return_value.value = "fixture-password"
                    vault.open()
                    actions = ui.show_dialog.call_args.args[2]
                    asyncio.run(actions[-1].on_click(None))
                    ui.logout.assert_not_called()
                    self.assertEqual([c.args for c in native.secure_groups.await_args_list], [("supported",), ("open", scope)])
                    params = native.secure_groups.await_args.kwargs
                    self.assertEqual(params["account"], vault.owner())
                    self.assertNotEqual(params["account"], initial_owner)
                    self.assertEqual(params["legacy_owner"], initial_owner)
                    self.assertEqual(ui.store.settings_path.read_bytes(), saved)
                    asyncio.run(vault.check_residue(ui.session))
                    self.assertEqual(native.secure_groups.await_args.kwargs, {"login_scope": scope, "legacy_owner": initial_owner})

    def test_invalid_existing_scope_does_not_replace_old_keys(self):
        ui = Mock(phone="fixture")
        ui.page.platform = ft.PagePlatform.ANDROID
        ui._stopped = ui._full_account_ban = False
        ui.session = {"uid": "fixture"}
        ui.api.base_url = DIRECT_SERVER_URL
        ui.store.settings = {"secure_group_scope": ""}
        ui.input_field.return_value.value = "fixture-password"
        native = ui._app_icon_service.return_value
        native.secure_groups = AsyncMock(return_value={"available": True})
        SecureGroups(ui).open()
        asyncio.run(ui.show_dialog.call_args.args[2][-1].on_click(None))
        native.secure_groups.assert_awaited_once_with("supported")
        ui.store.save_settings.assert_not_called()
        self.assertEqual(ui.store.settings["secure_group_scope"], "")
        self.assertIn("保留应用数据", ui.show_snack.call_args.args[0])

    def test_entry_passes_current_shared_palette(self):
        ui = Mock(phone="fixture")
        ui.page.platform = ft.PagePlatform.ANDROID
        ui._stopped = ui._full_account_ban = False
        ui.session = {"uid": "fixture"}
        ui._cache_scope.return_value = "test-scope"
        ui.api.base_url = DIRECT_SERVER_URL
        ui.store.settings = {"secure_group_scope": "a" * 64}
        ui.input_field.return_value.value = "fixture-password"
        ui.palette = ThemePalette(True, "#DB4B88", liquid=True)
        native = ui._app_icon_service.return_value
        native.secure_groups = AsyncMock(return_value={"available": True})
        vault = SecureGroups(ui)

        # A queued second tap must not orphan the first password prompt. An async
        # success closes that prompt by identity even if another dialog is now on top.
        dialog = ui.show_dialog.return_value
        dialog.open = True
        vault.open()
        vault.open()
        ui.show_dialog.assert_called_once()
        _, _, actions = ui.show_dialog.call_args.args
        asyncio.run(actions[-1].on_click(None))
        self.assertFalse(dialog.open)
        dialog.update.assert_called_once()
        ui.close_dialog.assert_not_called()

        opened = native.secure_groups.await_args
        self.assertEqual(opened.args, ("open", "a" * 64))
        self.assertEqual(opened.kwargs["appearance"], {
            "dark": True,
            "bg": ui.palette.bg, "card": ui.palette.card, "input": ui.palette.input,
            "text": ui.palette.text, "subtext": ui.palette.subtext, "border": ui.palette.border,
            "accent": ui.palette.accent, "on_accent": ui.palette.on_accent,
            "pressed": ui.palette.pressed, "active": ui.palette.active,
        })
