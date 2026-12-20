"""Offline lifecycle/permission/visual integration; no user accounts or network."""
import asyncio
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import unittest

import flet as ft
import test_ui_versions as mobile
from jimi_function_access import FunctionAccessError


class FunctionRuntimeTests(unittest.TestCase):
    setUp = mobile.UIVersionTests.setUp
    def make_ui(self, style):
        return mobile.UIVersionTests.make_ui(self, style, seeded=True)

    def opening(self):
        return {"id": "demo", "version": "1.2.3", "sha256": "a" * 64, "root": "fixture", "entry": "index.html", "name": "示例",
                "sdk_version": 1, "permissions": ["account.read", "ui.appearance.write", "ui.motion.write", "pet.show"]}

    def test_appearance_restore_preserves_settings_routes_and_button_actions(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                before = copy.deepcopy(ui.store.settings)
                action = lambda _: None
                card = ui.card(ft.Text("内容"), on_click=action, radius=18)
                surface = ui._ui_components.surface(card)
                original = surface.border_radius
                opening = self.opening()
                session = ui._functions.access.begin(opening)
                with patch.object(ui.page, "update"):
                    ui._functions.effects.dispatch(session, opening, "ui.appearance.set",
                        {"components": {"card": {"border_radius": 30}}}, ["ui.appearance.write"])
                    self.assertEqual(surface.border_radius, 30)
                    self.assertIs(card.on_click, action)
                    self.assertEqual(ui._secondary_stack, [])
                    ui._functions.effects.restore()
                self.assertEqual(surface.border_radius, original)
                self.assertEqual(before, ui.store.settings)

    def test_native_permission_revocation_during_read_never_returns_account(self):
        ui = self.make_ui("new")
        host = ui._functions
        session = host.access.begin(self.opening())
        event = {"id": "r1", "method": "account.get", "params": {}}
        service = SimpleNamespace(function_events=AsyncMock(side_effect=[
            {"active": True, "events": [event], "granted": ["account.read"]},
            {"active": True, "events": [], "granted": []},
            {"active": False, "events": []}]),
            function_result=AsyncMock(), close_function=AsyncMock())
        active = {"id": "fixture", "session": session, "opening": self.opening(), "service": service}
        host._active = active
        asyncio.run(host._pump(active))
        response = service.function_result.call_args.kwargs
        self.assertEqual(response["error"]["code"], "PERMISSION_DENIED")
        self.assertNotIn("result", response)
        self.assertTrue(session.closed)
        self.assertIsNone(host._active)

    def test_personalization_is_read_only_after_live_native_grant_is_rechecked(self):
        for still_allowed in (True, False):
            with self.subTest(still_allowed=still_allowed):
                ui = self.make_ui("new")
                host = ui._functions
                opening = dict(self.opening(), permissions=["personalization.read"])
                session = host.access.begin(opening)
                event = {"id": "r1", "method": "personalization.get", "params": {}}
                service = SimpleNamespace(function_events=AsyncMock(side_effect=[
                    {"active": True, "events": [event], "granted": ["personalization.read"]},
                    {"active": True, "events": [], "granted": ["personalization.read"] if still_allowed else []},
                    {"active": False, "events": []}]), function_result=AsyncMock(), close_function=AsyncMock())
                active = {"id": "fixture", "session": session, "opening": opening, "service": service}
                host._active = active
                result = {"interests": [{"category": "music", "label": "音乐"}]}
                with patch("jimi_personalization.function_recommendation_summary", return_value=result) as read:
                    asyncio.run(host._pump(active))
                response = service.function_result.call_args.kwargs
                if still_allowed:
                    read.assert_called_once_with(ui)
                    self.assertEqual(response, {"result": result})
                else:
                    read.assert_not_called()
                    self.assertEqual(response["error"]["code"], "PERMISSION_DENIED")

    def test_all_theme_accents_apply_temporarily_and_restore(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                before = ui.palette.accent
                settings = copy.deepcopy(ui.store.settings)
                opening = self.opening()
                session = ui._functions.access.begin(opening)
                ui._functions.effects.dispatch(session, opening, "ui.appearance.set", {"accent": "#009988"},
                                              ["ui.appearance.write"])
                self.assertEqual(ui.palette.accent, "#009988")
                ui._functions.revoke()
                self.assertEqual(ui.palette.accent, before)
                self.assertEqual(ui.store.settings, settings)

    def test_overlay_can_be_closed_without_retaining_fullscreen_hit_area(self):
        from PIL import Image
        ui = self.make_ui("new")
        source = ui.store.root / "pet.png"
        Image.new("RGBA", (24, 24), (0, 100, 200, 255)).save(source)
        opening = dict(self.opening(), root=str(ui.store.root), permissions=["pet.show", "ui.decorate"])
        session = ui._functions.access.begin(opening)
        ui._functions.effects.dispatch(session, opening, "pet.show", {"asset": "pet.png"}, ["pet.show"])
        overlay = ui._functions._overlay
        self.assertIn(overlay, ui.page.overlay)
        close = next(node for node in mobile.walk(overlay) if isinstance(node, ft.IconButton))
        close.on_click(None)
        self.assertNotIn(overlay, ui.page.overlay)
        self.assertIsNone(ui._functions._overlay)
        ui._functions.effects.dispatch(session, opening, "ui.decorate.set",
            {"asset": "pet.png", "slot": "top_right"}, ["ui.decorate"])
        self.assertIsInstance(ui._functions._overlay.controls[0], ft.TransparentPointer)
        ui._functions.shutdown()
        self.assertIsNone(ui._functions._overlay)

    def test_close_read_session_does_not_erase_consented_effect_until_revoke(self):
        ui = self.make_ui("new")
        host = ui._functions
        opening = self.opening()
        session = host.access.begin(opening)
        host.effects.dispatch(session, opening, "ui.motion.set", {"duration_ms": 220, "curve": "linear"},
                              ["ui.motion.write"])
        session.close()
        self.assertEqual(ui._function_animation(100, ft.AnimationCurve.EASE_OUT_CUBIC).duration, 220)
        with self.assertRaises(FunctionAccessError):
            session.dispatch("account.get", granted=["account.read"])
        host.revoke("demo")
        self.assertEqual(ui._function_animation(100, ft.AnimationCurve.EASE_OUT_CUBIC).duration, 100)

    def test_open_rechecks_remote_disable_after_package_verification(self):
        ui = self.make_ui("new")
        ui._function_viewer_ready = True
        ui._function_sdk = 1
        host = ui._functions
        lib = host.library()
        service = SimpleNamespace(open_function=AsyncMock())
        with patch.object(lib, "opening", return_value=self.opening()), \
                patch("jimi_functions_ui.allowed", side_effect=[True, False]), \
                patch.object(ui, "_motion_service", return_value=service):
            asyncio.run(host.open_function("demo"))
        service.open_function.assert_not_called()

    def test_function_window_receives_main_dialog_appearance_for_each_theme(self):
        from jimi_ui_tokens import dialog_tokens
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui._function_viewer_ready = True
                ui._function_sdk = 1
                host = ui._functions
                async def opened(**kwargs):
                    return {"opened": True, "session_id": kwargs["session_id"]}
                service = SimpleNamespace(open_function=AsyncMock(side_effect=opened), close_function=AsyncMock())
                with patch.object(host.library(), "opening", return_value=self.opening()), \
                        patch.object(ui, "_motion_service", return_value=service):
                    asyncio.run(host.open_function("demo"))
                visual = service.open_function.call_args.kwargs["appearance"]
                self.assertEqual(dialog_tokens(ui.palette), visual)
                self.assertEqual(ui.palette.text, visual["text"])
                self.assertEqual(ui.palette.card, visual["bgcolor"])
                self.assertNotIn("permissions", visual)
                self.assertFalse(host._active["session"].closed)
                host.revoke()

    def test_share_stale_dialog_cannot_send_after_account_changes(self):
        ui = self.make_ui("new")
        ui.friends = [{"phone": "222", "nickname": "朋友"}]
        with patch.object(ui, "show_dialog") as dialog:
            ui._functions.share(self.opening())
        listview = dialog.call_args.args[1].content
        listview.controls[0].on_click(None)
        callback, args, kwargs = ui.page.scheduled[-1]
        ui.session = dict(ui.session, phone="333")
        with patch.object(ui, "_send_outgoing_share", AsyncMock()) as send:
            asyncio.run(callback(*args, **kwargs))
        send.assert_not_called()

    def test_shared_card_never_uses_external_url_or_installs_automatically(self):
        ui = self.make_ui("new")
        message = {"id": "share", "type": "share", "sender": "222", "time": "12:00", "msg": "",
            "share_data": {"kind": "function", "function_id": "demo", "title": "功能", "url": "https://evil.invalid"}}
        body = ui.build_message_bubble(message)
        self.assertIn("JIMI 小功能", mobile.labels(body))
        self.assertFalse(any(getattr(c, "url", None) == "https://evil.invalid" for c in mobile.walk(body)))


if __name__ == "__main__":
    unittest.main()
