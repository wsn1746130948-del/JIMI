"""Exercise self-deletion with inert Flet controls and a deferred response."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_ui_versions as support


class MobileAccountDeletionTests(unittest.IsolatedAsyncioTestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    def test_api_posts_to_configured_https_or_builtin_direct_route(self):
        for endpoint, host, port, path in (
                ("https://offline.invalid:8443/sub", "offline.invalid", 8443, "/sub/api/delete_account"),
                (support.app.LEGACY_SERVER_URL, support.app.urllib.parse.urlsplit(support.app.DIRECT_SERVER_URL).hostname,
                 None, "/api/delete_account")):
            api = support.app.ApiClient(endpoint)
            with self.subTest(endpoint=endpoint), patch("http.client.HTTPSConnection") as connect:
                conn = connect.return_value
                reply = conn.getresponse.return_value.__enter__.return_value
                reply.status, reply.read.return_value = 200, b'{"status":"success"}'
                self.assertEqual(api.delete_account("fixture", " pwd "), {"status": "success"})
                connect.assert_called_once_with(host, port=port, timeout=api.timeout)
                self.assertEqual(conn.request.call_args.args, ("POST", path))
                self.assertEqual(json.loads(conn.request.call_args.kwargs["body"]), {"phone": "fixture", "password": " pwd "})
                conn.close.assert_called_once()

    def test_api_rejects_untrusted_routes_and_never_forwards_a_redirect(self):
        with patch("http.client.HTTPSConnection") as connect:
            for url in ("http://offline.invalid", "https://user@offline.invalid", "https://offline.invalid?key=1"):
                with self.subTest(url=url), self.assertRaises(support.app.ApiError):
                    support.app.ApiClient(url).delete_account("fixture", "temporary-password")
            connect.assert_not_called()
            api = support.app.ApiClient(support.app.LEGACY_SERVER_URL)
            conn = connect.return_value
            for status in (301, 302, 303, 307, 308):
                with self.subTest(status=status):
                    conn.reset_mock()
                    reply = conn.getresponse.return_value.__enter__.return_value
                    reply.status = status
                    reply.getheader.return_value = "http://elsewhere.invalid"
                    with self.assertRaisesRegex(support.app.ApiError, "跳转"):
                        api.delete_account("fixture", "temporary-password")
                    self.assertEqual(conn.request.call_count, 1)
                    conn.close.assert_called_once()
            conn.reset_mock()
            conn.request.side_effect = TimeoutError()
            with patch.object(api.route, "fallback") as fallback, self.assertRaises(support.app.ApiError):
                api.delete_account("fixture", "temporary-password")
            fallback.assert_not_called()
            self.assertEqual(conn.request.call_count, 1)

    async def test_current_confirmation_is_required_and_only_uses_its_password_once(self):
        ui = self.make_ui(seeded=True)
        ui.call_api = AsyncMock(side_effect=[support.app.ApiError("密码错误"), {}])
        ui.logout, ui.show_snack = Mock(), Mock()
        source = ui.input_field("旧密码", value="first", password=True)
        ui.page.attach(source)
        ui.confirm_delete_account(source)
        dialog = ui.page._dialogs.controls[-1]
        password = next(c for c in support.walk(dialog) if isinstance(c, support.ft.TextField))
        confirm = dialog.actions[-1].on_click
        self.assertTrue(password.password)
        self.assertEqual(source.value, "")
        await confirm(None)
        self.assertEqual(password.value, "")
        ui.show_snack.assert_called_with("密码错误", True)
        ui.logout.assert_not_called()
        await confirm(None)
        self.assertEqual(ui.call_api.await_count, 1)
        password.value = "second"
        await confirm(None)
        self.assertEqual([c.args for c in ui.call_api.await_args_list], [
            (ui.api.delete_account, ui.phone, "first"), (ui.api.delete_account, ui.phone, "second")])
        ui.logout.assert_called_once()

    async def test_duplicate_confirm_and_late_response_after_relogin(self):
        ui = self.make_ui(seeded=True)
        ui.logout = Mock()
        started, finish = asyncio.Event(), asyncio.Event()

        async def deferred(*args):
            started.set()
            await finish.wait()
            return {}

        ui.call_api = AsyncMock(side_effect=deferred)
        ui.confirm_delete_account()
        dialog = ui.page._dialogs.controls[-1]
        password = next(c for c in support.walk(dialog) if isinstance(c, support.ft.TextField))
        password.value = "single-confirmation"
        confirm = dialog.actions[-1].on_click
        task = asyncio.create_task(confirm(None))
        await started.wait()
        await confirm(None)
        self.assertEqual(ui.call_api.await_count, 1)
        ui.session = dict(ui.session)
        finish.set()
        await task
        ui.logout.assert_not_called()
        password.value = "stale"
        await confirm(None)
        self.assertEqual(ui.call_api.await_count, 1)
