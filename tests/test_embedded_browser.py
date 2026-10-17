"""Offline browser integration; no real website/server/AI calls are made."""
import asyncio
import json
import unittest
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, labels, walk
import jimi_browser as browser
import jimi_compose_ui as compose


class EmbeddedBrowserTests(unittest.TestCase):
    def setUp(self):
        fixtures.LiquidContactsTests.setUp(self)
        app.liquid_design.native_controls()  # Same package present in a real APK.
    make_ui = fixtures.LiquidContactsTests.make_ui

    def open_browser(self, ui, query="中文 + 空格"):
        ui.show_primary("search", animate=False)
        ui._native_scene_motion = True
        ui._embedded_browser_ready = True
        with patch.object(ui, "dismiss_search_input", new_callable=AsyncMock):
            asyncio.run(browser.open_search(ui, query))
        controller = ui._embedded_browser
        self.assertIsNotNone(controller)
        self.assertTrue(controller.current())
        return controller

    def test_query_is_encoded_as_text_and_unsafe_locations_rejected(self):
        query = "javascript:alert(1) 中文 & + #"
        url = urlsplit(browser.search_url(query))
        self.assertEqual(url.netloc, "www.baidu.com")
        self.assertEqual(parse_qs(url.query)["wd"], [query])
        for value in ("", " ", "x" * 4097, None):
            with self.assertRaises(ValueError):
                browser.search_url(value)
        for value in ("javascript:alert(1)", "file:///data/a", "intent://x", "data:text/html,x",
                      "https://user:pass@example.invalid", "https://example.invalid:bad",
                      "https://example.invalid\\@evil.invalid", "https://example.invalid\n"):
            self.assertEqual(browser.safe_web_url(value), "", value)
        self.assertEqual(browser.safe_web_url("https://example.invalid/path"), "https://example.invalid/path")

    def test_footer_reuses_search_button_and_is_full_width_inside_result_list(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                with patch.object(ui, "primary_button", wraps=ui.primary_button) as button:
                    footer = browser.footer(ui, "原始查询")
                self.assertEqual(button.call_args.args[0], "联网搜索")
                self.assertEqual(button.call_args.kwargs, {"icon": ft.Icons.SEARCH_ROUNDED})
                self.assertEqual(footer.content.horizontal_alignment, ft.CrossAxisAlignment.STRETCH)
                self.assertEqual(footer.padding.left, 0)
                self.assertEqual(footer.padding.right, 0)
                button.call_args.args[1](None)
                handler, args, _ = ui.page.scheduled[-1]
                self.assertIs(handler, browser.open_search)
                self.assertEqual(args, (ui, "原始查询"))
        self.urlopen.assert_not_called()

    def test_empty_error_and_populated_search_all_offer_opt_in_footer(self):
        ui = self.make_ui("legacy")
        ui.show_primary("search", animate=False)
        for results in ([], [{"title": "测试", "url": "https://example.invalid"}]):
            ui.render_normal_search_results("测试", results)
            viewport = ui.search_result_host.content
            self.assertIsInstance(viewport, ft.ListView)
            self.assertIn("联网搜索", labels(viewport.controls[-1]))
        error = ui._normal_search_error_content("测试", "未连接")
        self.assertIn("联网搜索", labels(error.controls[-1]))
        self.assertIsNone(ui._embedded_browser)
        self.urlopen.assert_not_called()

    def test_all_styles_open_live_platform_page_and_keep_search_state(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui.show_primary("search", animate=False)
                host, input_control = ui.search_result_host, ui.aurora_input
                controller = self.open_browser(ui)
                self.assertIs(ui.search_result_host, host)
                self.assertIs(ui.aurora_input, input_control)
                self.assertEqual(controller.entry["kind"], "web_search")
                self.assertTrue(controller.entry["surface"].platform_content)
                self.assertIn(controller.browser, list(walk(controller.root)))
                self.assertNotIn("联网搜索", labels(controller.root))
                ui._pop_secondary_now()
                self.assertIsNone(ui._embedded_browser)
                self.assertTrue(controller.detached)
                self.assertIs(ui.search_result_host, host)
                self.assertEqual(ui.active_tab, "search")
        self.urlopen.assert_not_called()

    def test_old_clients_previews_and_restricted_sessions_fail_closed(self):
        ui = self.make_ui()
        with patch.object(ui, "show_snack") as snack:
            ui.page.platform = ft.PagePlatform.IOS
            asyncio.run(browser.open_search(ui, "测试"))
            self.assertIn("Android", snack.call_args.args[0])
            ui.page.platform = ft.PagePlatform.ANDROID
            service = SimpleNamespace(motion_capabilities=AsyncMock(return_value={}))
            with patch.object(ui, "_motion_service", return_value=service):
                asyncio.run(browser.open_search(ui, "测试"))
            self.assertIn("APK", snack.call_args.args[0])
        for field in ("_stopped", "_ui_switch_pending", "_full_account_ban", "_secondary_closing"):
            with patch.object(ui, field, True):
                asyncio.run(browser.open_search(ui, "测试"))
                self.assertIsNone(ui._embedded_browser)
        self.assertFalse(ui._browser_opening)

    def test_slow_probe_cannot_open_over_another_page_or_account(self):
        ui = self.make_ui()
        async def probe(**_):
            ui.open_account_page()
            return {"embedded_browser": True}
        with patch.object(ui, "_motion_service", return_value=SimpleNamespace(motion_capabilities=probe)):
            asyncio.run(browser.open_search(ui, "测试"))
        self.assertIsNone(ui._embedded_browser)
        self.assertEqual(ui._secondary_stack[-1]["kind"], "account")
        self.assertFalse(ui._browser_opening)

    def test_duplicate_open_and_back_are_coalesced_and_history_precedes_close(self):
        ui = self.make_ui()
        controller = self.open_browser(ui)
        asyncio.run(browser.open_search(ui, "第二次"))
        self.assertEqual(len(ui._secondary_stack), 1)
        with patch.object(controller.browser, "go_back", new_callable=AsyncMock, return_value=True):
            before = len(ui.page.scheduled)
            ui.go_back()
            ui.go_back()
            self.assertEqual(len(ui.page.scheduled), before + 1)
            asyncio.run(controller.back())
            self.assertFalse(controller.closing)
            self.assertFalse(ui._secondary_closing)
        with patch.object(controller.browser, "go_back", new_callable=AsyncMock, return_value=False):
            asyncio.run(controller.back())
        self.assertTrue(controller.closing)
        self.assertTrue(ui._secondary_closing)

    def test_state_validation_and_late_callbacks_do_not_mutate_detached_pages(self):
        ui = self.make_ui()
        controller = self.open_browser(ui)
        with patch.object(controller.root, "update"):
            controller.state(SimpleNamespace(payload=json.dumps({"url": "http://example.invalid/x",
                "progress": 0.6, "error": ""})))
            self.assertEqual(controller.progress.value, 0.6)
            for payload in ("[1]", "broken", '{"progress":NaN,"url":"file:///private"}'):
                controller.state(SimpleNamespace(payload=payload))
            self.assertEqual(controller.progress.value, 0.6)
            self.assertFalse(any("example.invalid" in str(text) for text in labels(controller.root)))
            controller.state(SimpleNamespace(payload='{"error":"暂时离线"}'))
            self.assertTrue(controller.error.visible)
            self.assertFalse(controller.progress.visible)
            browser.detach(ui)
            controller.state(SimpleNamespace(payload='{"error":"changed"}'))
            self.assertEqual(controller.error_text.value, "暂时离线")

    def test_browser_chrome_is_one_compact_row_with_inline_plain_refresh(self):
        ui = self.make_ui()
        controller = self.open_browser(ui)
        self.assertEqual(len(controller.root.content.controls), 3)
        self.assertIs(controller.root.content.controls[0], controller.toolbar)
        controls = controller.toolbar.content.controls
        self.assertEqual(len(controls), 2)
        self.assertEqual(controls[0].icon, ft.Icons.ARROW_BACK_IOS_NEW_ROUNDED)
        self.assertIs(controls[1], controller.input)
        self.assertEqual(controller.input.suffix_icon.icon, ft.Icons.REFRESH_ROUNDED)
        self.assertEqual(controller.input.suffix_icon.style.bgcolor, "#00000000")
        self.assertEqual(controller.input.on_submit, controller.submit)
        for text in labels(controller.root):
            self.assertNotIn("baidu.com", str(text))
            self.assertNotEqual(text, "联网搜索")
        self.assertFalse(any(isinstance(node, ft.IconButton) and node.icon == ft.Icons.CLOSE_ROUNDED
                             for node in walk(controller.root)))

    def test_scroll_toolbar_state_is_optional_and_focus_reveals_without_navigation(self):
        ui = self.make_ui()
        controller = self.open_browser(ui)
        with patch.object(controller.root, "update"), \
             patch.object(controller.browser, "show_toolbar", new_callable=AsyncMock) as reveal, \
             patch.object(controller.browser, "navigate", new_callable=AsyncMock) as navigate:
            controller.state(SimpleNamespace(payload='{"toolbar_hidden":true}'))
            self.assertEqual((controller.toolbar.height, controller.toolbar.opacity), (0, 0))
            controller.state(SimpleNamespace(payload='{"url":"https://example.invalid","error":""}'))
            self.assertTrue(controller.toolbar_hidden)
            controller.state(SimpleNamespace(payload='{"toolbar_hidden":"not-a-bool"}'))
            self.assertTrue(controller.toolbar_hidden)
            asyncio.run(controller.show_toolbar())
            self.assertEqual((controller.toolbar.height, controller.toolbar.opacity), (64, 1))
            reveal.assert_awaited_once()
            navigate.assert_not_awaited()
            reveal.side_effect = RuntimeError("Older APK has no toolbar command")
            asyncio.run(controller.show_toolbar())
            self.assertFalse(controller.toolbar_hidden)

    def test_navigation_uses_explicit_commands_not_model_url_resets(self):
        ui = self.make_ui()
        controller = self.open_browser(ui)
        original = controller.browser.url
        with patch.object(controller.root, "update"), \
             patch.object(controller.browser, "navigate", new_callable=AsyncMock) as navigate, \
             patch.object(controller.browser, "reload", new_callable=AsyncMock) as reload:
            controller.input.value = "另一个问题"
            asyncio.run(controller.submit())
            navigate.assert_awaited_once_with(browser.search_url("另一个问题"))
            asyncio.run(controller.reload())
            reload.assert_awaited_once()
        self.assertEqual(controller.browser.url, original)

    def test_compose_footer_action_uses_completed_query_and_rejects_stale_results(self):
        ui = self.make_ui()
        ui._compose_primary_ready = True
        ui.show_primary("search", animate=False)
        compose.search_results(ui, "原始查询", [])
        controller = ui._compose_primary
        async def send(**payload):
            await controller.action(SimpleNamespace(payload=json.dumps({"generation": controller.generation,
                "name": "web_search", "payload": payload})))
        with patch.object(ui, "open_network_search", new_callable=AsyncMock) as opened:
            asyncio.run(send(query="原始查询", result_generation=controller.result_generation - 1))
            asyncio.run(send(query="被替换", result_generation=controller.result_generation))
            opened.assert_not_awaited()
            ui.search_draft = "未搜索的新输入"
            asyncio.run(send(query="原始查询", result_generation=controller.result_generation))
            opened.assert_awaited_once_with("原始查询")


if __name__ == "__main__":
    unittest.main()
