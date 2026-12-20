"""Exercise the actual Android control tree against an isolated stub transport."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import flet as ft
import jimi_remote_control as remote


def connected_app():
    page = SimpleNamespace(controls=[], update=Mock())
    app = remote.RemoteControlApp(page, ft)
    app.connected = True
    app.client = Mock()
    app._screen = Mock(wraps=app._screen)
    return app


class ControllerEfficiencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_directory_uses_partial_update_and_disables_both_buttons(self):
        app = connected_app()

        def fetch(path, *, cursor, **params):
            return dict(items=[dict(id=str(i)) for i in range(cursor, cursor + 10)],
                        has_more=True, next_cursor=cursor + 10)

        app.client.get.side_effect = fetch
        await app.show_category("users")
        for _ in range(5):
            await app.load_directory()
        old_status = app._request_status
        _, button, restart = app._pager_controls
        app._screen.reset_mock()
        app.page.update.reset_mock()
        await app.load_directory()
        self.assertEqual(app.page.update.call_args_list[0].args, (old_status, button, restart))
        self.assertTrue(button.disabled and restart.disabled)
        self.assertTrue(old_status.content.controls[0].visible)
        self.assertEqual(app._screen.call_count, 1)
        self.assertFalse(app._pager_controls[1].disabled or app._pager_controls[2].disabled)
        self.assertEqual(len(app.directory.items), remote.MAX_BUFFERED_ITEMS)
        await app.show_category("more")
        self.assertIsNone(app._pager_controls)

    async def test_failed_history_page_preserves_content_and_retry(self):
        app = connected_app()
        app.current_view = "rooms"
        app.client.get.side_effect = [
            dict(items=[dict(id="a", msg="fixture")], next_before="a", has_more=True),
            remote.RemoteError("读取超时"),
        ]
        await app.select_item(dict(id="room"))
        app._screen.reset_mock()
        await app.load_detail()
        self.assertEqual(app._screen.call_count, 1)
        self.assertEqual(app.detail_page.items[0]["id"], "a")
        self.assertEqual(app.message, "读取超时")
        self.assertFalse(app.detail_busy or app._pager_controls[1].disabled)

    async def test_more_job_polls_do_not_rebuild_the_form(self):
        async def publish(count):
            app = connected_app()
            app.current_view = "updates"
            app.choose_form(dict(id="update.publish_url", fields=[]))
            app.client.post.return_value = dict(job=dict(id="test", state="running"))
            app.client.get.side_effect = (
                [dict(job=dict(state="running"))] * (count - 1)
                + [dict(job=dict(state="done", msg="发布完成。")), dict(items=[], has_more=False)]
            )
            with patch("asyncio.sleep", new=AsyncMock()):
                await app.execute_form({}, confirmed=True)
            self.assertEqual(app.client.get.call_count, count + 1)
            self.assertEqual(app.message, "发布完成。")
            self.assertFalse(app.write_busy or app.pending or app.job)
            return app._screen.call_count

        self.assertEqual(await publish(1), await publish(10))
