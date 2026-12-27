# 测试阅读说明：本文件覆盖“内嵌浏览器打开关闭与搜索”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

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

    def test_bing_queries_are_encoded_and_invalid_engine_settings_fall_back_to_baidu(self):
        query = "中文 & + # https://example.invalid javascript:alert(1)"
        for engine, host, key in (("baidu", "www.baidu.com", "wd"),
                                  ("bing", "cn.bing.com", "q")):
            target = urlsplit(browser.search_url(query, engine))
            self.assertEqual(target.scheme, "https")
            self.assertEqual(target.hostname, host)
            self.assertEqual(parse_qs(target.query), {key: [query]})
            for value in ("", " ", None, "x" * 4097):
                with self.assertRaises(ValueError):
                    browser.search_url(value, engine)
        ui = self.make_ui()
        for value in (None, "unknown", "https://evil.invalid", {"engine": "bing"}, ["bing"]):
            ui.store.settings["web_search_engine"] = value
            self.assertEqual(browser.preferred_engine(ui), "baidu")

    def test_search_preferences_exist_in_every_style_persist_and_do_not_reopen_the_page(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui.store.settings.pop("web_search_engine", None)
                self.assertIn("搜索偏好", labels(ui.build_mine_page()))
                with patch.object(ui, "show_secondary", wraps=ui.show_secondary) as secondary:
                    ui.open_search_preferences_page()
                choices = next(n for n in walk(secondary.call_args.args[0]) if isinstance(n, ft.RadioGroup))
                self.assertEqual(choices.value, "baidu")
                self.assertEqual({n.value for n in walk(choices) if isinstance(n, ft.Radio)}, {"baidu", "bing"})
                entry = ui._secondary_stack[-1]
                with patch.object(ui, "show_secondary") as reopen:
                    choices.value = "bing"
                    choices.on_change(SimpleNamespace(control=choices))
                    self.assertIs(ui._secondary_stack[-1], entry)
                    self.assertEqual(browser.preferred_engine(ui), "bing")
                    self.assertEqual(app.LocalStore().settings["web_search_engine"], "bing")
                    reopen.assert_not_called()
                ui.stop()
        self.urlopen.assert_not_called()

    def test_search_preference_save_failure_rolls_back_and_stale_controls_cannot_save(self):
        ui = self.make_ui()
        ui.store.settings["web_search_engine"] = "bing"
        ui.store.save_settings()
        with patch.object(ui, "show_secondary", wraps=ui.show_secondary) as secondary:
            ui.open_search_preferences_page()
        choices = next(n for n in walk(secondary.call_args.args[0]) if isinstance(n, ft.RadioGroup))
        with patch.object(ui.store, "save_settings", side_effect=OSError("disk full")), \
             patch.object(ui, "show_snack") as snack:
            choices.value = "baidu"
            choices.on_change(SimpleNamespace(control=choices))
            self.assertEqual(browser.preferred_engine(ui), "bing")
            self.assertEqual(choices.value, "bing")
            self.assertEqual(app.LocalStore().settings["web_search_engine"], "bing")
            snack.assert_called_once()
        choices.value = "baidu"
        with patch.object(ui, "_secondary_stack", []), patch.object(ui.store, "save_settings") as save:
            choices.on_change(SimpleNamespace(control=choices))
            save.assert_not_called()
        self.assertEqual(browser.preferred_engine(ui), "bing")

    def test_fallback_browser_keeps_bing_for_resubmits_without_following_result_domains(self):
        ui = self.make_ui()
        ui.store.settings["web_search_engine"] = "bing"
        controller = self.open_browser(ui)
        self.assertEqual(controller.browser.url, browser.search_url("中文 + 空格", "bing"))
        with patch.object(controller.root, "update"), \
             patch.object(controller.browser, "navigate", new_callable=AsyncMock) as navigate:
            controller.state(SimpleNamespace(payload='{"url":"https://www.baidu.com/result","error":""}'))
            ui.store.settings["web_search_engine"] = "baidu"  # Launch choice owns this document.
            controller.input.value = "新的查询"
            asyncio.run(controller.submit())
            navigate.assert_awaited_once_with(browser.search_url("新的查询", "bing"))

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


class NativeBrowserTests(unittest.TestCase):
    setUp = EmbeddedBrowserTests.setUp
    make_ui = EmbeddedBrowserTests.make_ui

    @staticmethod
    def service(session="native-1"):
        return SimpleNamespace(
            motion_capabilities=AsyncMock(return_value={"native_browser": True,
                                                       "embedded_browser": True}),
            open_native_browser=AsyncMock(return_value={"opened": True, "session_id": session}),
            native_browser_state=AsyncMock(return_value={"open": False}),
            close_native_browser=AsyncMock(),
            cancel_native_browser_request=AsyncMock())

    def open_native(self, ui, service=None):
        service = service or self.service()
        ui.show_primary("search", animate=False)
        with patch.object(ui, "_motion_service", return_value=service), \
             patch.object(ui, "dismiss_search_input", new_callable=AsyncMock):
            asyncio.run(browser.open_search(ui, "中文搜索"))
        return ui._embedded_browser, service

    def test_all_four_styles_launch_native_without_secondary_or_search_rebuild(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui.show_primary("search", animate=False)
                ui.render_normal_search_results("已有内容", [{"title": "离线结果"}])
                host, content, field = ui.search_result_host, ui.search_result_host.content, ui.aurora_input
                service = self.service()
                with patch.object(ui, "show_secondary") as secondary, \
                     patch.object(ui, "_motion_service", return_value=service), \
                     patch.object(ui, "dismiss_search_input", new_callable=AsyncMock):
                    asyncio.run(browser.open_search(ui, "中文搜索"))
                controller = ui._embedded_browser
                self.assertIsInstance(controller, browser.NativeBrowserPage)
                self.assertTrue(controller.current())
                secondary.assert_not_called()
                self.assertEqual(ui._secondary_stack, [])
                self.assertIs(ui.search_result_host, host)
                self.assertIs(ui.search_result_host.content, content)
                self.assertIs(ui.aurora_input, field)
                call = service.open_native_browser.await_args
                self.assertEqual(call.args, (browser.search_url("中文搜索"),))
                self.assertEqual(call.kwargs["query"], "中文搜索")
                self.assertEqual(call.kwargs["dark"], ui.dark)
                self.assertEqual(call.kwargs["client_request_id"], controller.client_request_id)
                self.assertRegex(controller.client_request_id, r"^[0-9a-f]{32}$")
                browser.detach(ui)
                asyncio.run(controller.stop())
        self.urlopen.assert_not_called()

    def test_saved_bing_preference_is_applied_to_native_launch_without_new_bridge_arguments(self):
        ui = self.make_ui()
        ui.store.settings["web_search_engine"] = "bing"
        controller, service = self.open_native(ui)
        self.assertIsInstance(controller, browser.NativeBrowserPage)
        self.assertEqual(service.open_native_browser.await_args.args,
                         (browser.search_url("中文搜索", "bing"),))
        self.assertNotIn("engine", service.open_native_browser.await_args.kwargs)
        service.open_native_browser.assert_awaited_once()
        self.urlopen.assert_not_called()

    def test_duplicate_presses_coalesce_and_do_not_reload_an_active_activity(self):
        ui = self.make_ui()
        controller, service = self.open_native(ui)
        asyncio.run(browser.open_search(ui, "另外的问题"))
        self.assertIs(ui._embedded_browser, controller)
        service.open_native_browser.assert_awaited_once()
        service.motion_capabilities.assert_awaited_once()

    def test_distinct_logical_opens_use_distinct_request_tokens(self):
        ui = self.make_ui()
        first, service = self.open_native(ui)
        first_request = first.client_request_id
        browser.detach(ui)
        replacement = browser.NativeBrowserPage(ui, service)
        ui._embedded_browser = replacement
        asyncio.run(replacement.open("新查询", browser.search_url("新查询")))
        self.assertNotEqual(first_request, replacement.client_request_id)
        self.assertEqual(service.open_native_browser.await_args.kwargs["client_request_id"],
                         replacement.client_request_id)

    def test_press_while_native_launch_is_pending_does_not_launch_a_second_activity(self):
        ui = self.make_ui()
        ui.show_primary("search", animate=False)
        service = self.service()

        async def run():
            gate, started = asyncio.Event(), asyncio.Event()
            async def launch(*_, **__):
                started.set()
                await gate.wait()
                return {"opened": True, "session_id": "one-launch"}
            service.open_native_browser.side_effect = launch
            with patch.object(ui, "_motion_service", return_value=service), \
                 patch.object(ui, "dismiss_search_input", new_callable=AsyncMock):
                first = asyncio.create_task(browser.open_search(ui, "第一次"))
                await started.wait()
                await browser.open_search(ui, "第二次")
                gate.set()
                await first
            service.open_native_browser.assert_awaited_once()
            self.assertFalse(ui._browser_opening)
        asyncio.run(run())

    def test_detach_cancels_an_inflight_lifecycle_poll_and_closes_its_session(self):
        ui = self.make_ui()
        controller, service = self.open_native(ui)

        async def run():
            started = asyncio.Event()
            async def state(*_, **__):
                started.set()
                await asyncio.Event().wait()
            service.native_browser_state.side_effect = state
            controller.POLL_INTERVAL = 0
            controller._watch_task = asyncio.create_task(controller.watch())
            waiting = controller._watch_task
            await started.wait()
            browser.detach(ui)
            with self.assertRaises(asyncio.CancelledError):
                await waiting
            self.assertIsNone(controller._watch_task)
            self.assertIsNone(ui._embedded_browser)
            await controller.stop()
            service.close_native_browser.assert_awaited_once_with("native-1", timeout=2)
        asyncio.run(run())

    def test_activity_close_releases_only_lifecycle_without_mutating_search_ui(self):
        ui = self.make_ui()
        controller, service = self.open_native(ui)
        before = ui.page.update_count
        controller.POLL_INTERVAL = 0
        asyncio.run(controller.watch())
        self.assertIsNone(ui._embedded_browser)
        self.assertTrue(controller.detached)
        self.assertEqual(ui.page.update_count, before)
        self.assertEqual(ui.active_tab, "search")
        service.native_browser_state.assert_awaited_once_with("native-1", timeout=2)
        service.close_native_browser.assert_not_awaited()

    def test_detach_cancels_poll_and_late_state_cannot_release_newer_session(self):
        ui = self.make_ui()
        old, service = self.open_native(ui)

        async def run():
            gate = asyncio.Event()
            started = asyncio.Event()
            async def state(*_, **__):
                started.set()
                await gate.wait()
                return {"open": False}
            service.native_browser_state.side_effect = state
            old.POLL_INTERVAL = 0
            waiter = asyncio.create_task(old.watch())
            await started.wait()
            browser.detach(ui)
            replacement = browser.NativeBrowserPage(ui, self.service("native-2"))
            replacement.session_id = "native-2"
            ui._embedded_browser = replacement
            gate.set()
            await waiter
            self.assertIs(ui._embedded_browser, replacement)
            self.assertTrue(old.detached)
            self.assertFalse(replacement.detached)
            service.close_native_browser.assert_awaited_once_with("native-1", timeout=2)
        asyncio.run(run())

    def test_launch_finishing_after_logout_is_closed_without_restoring_old_ui(self):
        ui = self.make_ui()
        ui.show_primary("search", animate=False)
        service = self.service()
        async def launch(*_, **__):
            browser.detach(ui)
            return {"opened": True, "session_id": "late-session"}
        service.open_native_browser.side_effect = launch
        with patch.object(ui, "_motion_service", return_value=service), \
             patch.object(ui, "dismiss_search_input", new_callable=AsyncMock), \
             patch.object(ui, "show_secondary") as secondary:
            asyncio.run(browser.open_search(ui, "问题"))
        self.assertIsNone(ui._embedded_browser)
        service.close_native_browser.assert_awaited_once_with("late-session", timeout=2)
        secondary.assert_not_called()
        self.assertFalse(ui._browser_opening)

    def test_account_policy_stop_and_host_change_close_current_activity(self):
        for change in ("_full_account_ban", "_stopped", "policy", "host"):
            with self.subTest(change=change):
                ui = self.make_ui()
                controller, service = self.open_native(ui)
                if change == "policy":
                    ui._policy_pending = lambda: True
                elif change == "host":
                    ui.screen_host = ft.Container()
                else:
                    setattr(ui, change, True)
                asyncio.run(controller.watch())
                self.assertIsNone(ui._embedded_browser)
                service.close_native_browser.assert_awaited_once_with("native-1", timeout=2)
                service.native_browser_state.assert_not_awaited()

    def test_failed_native_open_reports_failure_without_silently_switching_to_old_browser(self):
        ui = self.make_ui()
        service = self.service()
        service.open_native_browser.side_effect = RuntimeError("WebView provider unavailable")
        with patch.object(ui, "show_snack") as snack:
            controller, _ = self.open_native(ui, service)
        self.assertIsNone(controller)
        self.assertIn("浏览器", snack.call_args.args[0])
        self.assertEqual(ui._secondary_stack, [])
        request = service.open_native_browser.await_args.kwargs["client_request_id"]
        service.cancel_native_browser_request.assert_awaited_once_with(request, timeout=2)

    def test_launch_timeout_tombstones_request_without_knowing_a_session_id(self):
        ui = self.make_ui()
        service = self.service()
        service.open_native_browser.side_effect = TimeoutError("late native launch")
        controller, _ = self.open_native(ui, service)
        self.assertIsNone(controller)
        request = service.open_native_browser.await_args.kwargs["client_request_id"]
        service.cancel_native_browser_request.assert_awaited_once_with(request, timeout=2)
        service.close_native_browser.assert_not_awaited()
        self.assertFalse(ui._browser_opening)

    def test_launch_error_code_is_actionable_without_logging_query_or_exception_text(self):
        ui = self.make_ui()
        service = self.service()
        service.open_native_browser.return_value = {
            "opened": False, "error_code": "native_browser_activity_missing",
            "details": "private search text must not be logged",
        }
        with patch.object(ui, "show_snack") as snack, self.assertLogs("jimi_browser") as logs:
            controller, _ = self.open_native(ui, service)
        self.assertIsNone(controller)
        self.assertIn("组件不完整", snack.call_args.args[0])
        self.assertIn("native_browser_activity_missing", logs.output[0])
        self.assertNotIn("private", logs.output[0])
        self.assertNotIn("中文搜索", logs.output[0])
        self.assertEqual(ui._secondary_stack, [])
        service.cancel_native_browser_request.assert_awaited_once()

    def test_real_service_validates_theme_payload_for_every_style(self):
        # Mock only the transport. Mocking open_native_browser itself misses
        # payload validation failures before the Android Activity is launched.
        for style in ("legacy", "new", "millennium", "liquid"):
            for dark in (False, True):
                with self.subTest(style=style, dark=dark):
                    ui = self.make_ui(style, dark=dark)
                    ui._native_browser_ready = True
                    service = app.liquid_design.native_controls()[2]()
                    with patch.object(service, "_invoke_method", new_callable=AsyncMock,
                                      return_value={"opened": True, "session_id": "native-1"}) as invoke:
                        controller, _ = self.open_native(ui, service)
                        self.assertIsInstance(controller, browser.NativeBrowserPage)
                        self.assertEqual(invoke.await_args.args[0], "open_native_browser")
                        self.assertEqual(invoke.await_args.args[1]["dark"], dark)
                        controller.release()

    def test_cancelling_launch_releases_owner_and_shields_cleanup_from_second_cancel(self):
        ui = self.make_ui()
        ui.show_primary("search", animate=False)
        service = self.service()

        async def run():
            launch_started, cancel_started, cleanup_gate = (asyncio.Event() for _ in range(3))
            cleanup_tasks = []
            async def launch(*_, **__):
                launch_started.set()
                await asyncio.Event().wait()
            async def cancel(*_, **__):
                cleanup_tasks.append(asyncio.current_task())
                cancel_started.set()
                await cleanup_gate.wait()
            service.open_native_browser.side_effect = launch
            service.cancel_native_browser_request.side_effect = cancel
            with patch.object(ui, "_motion_service", return_value=service), \
                 patch.object(ui, "dismiss_search_input", new_callable=AsyncMock):
                opening = asyncio.create_task(browser.open_search(ui, "第一次"))
                await launch_started.wait()
                request = ui._embedded_browser.client_request_id
                opening.cancel()
                await cancel_started.wait()
                opening.cancel()  # Must not propagate into the cleanup invoke.
                with self.assertRaises(asyncio.CancelledError):
                    await opening
                self.assertIsNone(ui._embedded_browser)
                self.assertFalse(ui._browser_opening)
                self.assertFalse(cleanup_tasks[0].cancelled())
                cleanup_gate.set()
                await cleanup_tasks[0]
                service.cancel_native_browser_request.assert_awaited_once_with(request, timeout=2)
                service.close_native_browser.assert_not_awaited()
        asyncio.run(run())

    def test_python_service_validates_and_forwards_native_lifecycle_methods(self):
        service_type = app.liquid_design.native_controls()[2]
        service = service_type()
        with patch.object(service, "_invoke_method", new_callable=AsyncMock,
                          return_value={"opened": True, "session_id": "one"}) as invoke:
            asyncio.run(service.open_native_browser("https://example.invalid", query="中文"))
            self.assertEqual(invoke.await_args.args[0], "open_native_browser")
            self.assertEqual(invoke.await_args.args[1]["query"], "中文")
            self.assertNotIn("client_request_id", invoke.await_args.args[1])
            token = "a" * 32
            asyncio.run(service.open_native_browser("https://example.invalid", client_request_id=token))
            self.assertEqual(invoke.await_args.args[1]["client_request_id"], token)
            for invalid in ({"dark": 1}, {"query": None}, {"accent": "blue"}):
                with self.assertRaises(ValueError):
                    asyncio.run(service.open_native_browser("https://example.invalid", **invalid))
            for url in ("file:///x", "https://u:p@example.invalid", "https://example.invalid\n"):
                with self.assertRaises(ValueError):
                    asyncio.run(service.open_native_browser(url))
            for invalid in ("", "A" * 32, "x" * 32, 12):
                with self.assertRaises(ValueError):
                    asyncio.run(service.open_native_browser("https://example.invalid", client_request_id=invalid))
            for method in (service.native_browser_state, service.close_native_browser):
                for invalid in (None, "", 12, "x" * 201):
                    with self.assertRaises(ValueError):
                        asyncio.run(method(invalid))
            invoke.return_value = {"open": True}
            self.assertEqual(asyncio.run(service.native_browser_state("one")), {"open": True})
            self.assertEqual(invoke.await_args.args, ("native_browser_state", {"session_id": "one"}))
            asyncio.run(service.close_native_browser("one"))
            self.assertEqual(invoke.await_args.args, ("close_native_browser", {"session_id": "one"}))
            asyncio.run(service.cancel_native_browser_request(token))
            self.assertEqual(invoke.await_args.args,
                             ("cancel_native_browser_request", {"client_request_id": token}))
            for invalid in (None, "", "A" * 32, "x" * 32, 12):
                with self.assertRaises(ValueError):
                    asyncio.run(service.cancel_native_browser_request(invalid))


if __name__ == "__main__":
    unittest.main()
