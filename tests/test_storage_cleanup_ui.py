# 测试阅读说明：本文件覆盖“清理确认、进度与后台清理提示”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline cleanup UI contracts; no server, real user files or APK required."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import marshal
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import ft, labels
from jimi_storage_cleanup import CleanupProgress, CleanupResult
from jimi_storage_ui import StorageCleanupUI, format_bytes, protected_media_paths, protected_media_scopes


class StorageCleanupUITests(unittest.TestCase):
    make_ui = fixtures.LiquidContactsTests.make_ui

    def setUp(self):
        fixtures.LiquidContactsTests.setUp(self)
        interval = patch.object(StorageCleanupUI, "minimum_feedback_seconds", 0)
        interval.start()
        self.addCleanup(interval.stop)

    def open_started(self, ui):
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
        cleanup.dialog.actions[-1].on_click(None)
        return cleanup

    @staticmethod
    def cache_info(ui, total_bytes=1024, failed_files=0, roots=None):
        if roots is None:
            roots = [str(ui.store.root.parent / (ui.store.root.name + "-native-cache"))]
        return {"available": True, "cache_roots": roots,
                "total_bytes": total_bytes, "failed_files": failed_files}

    def test_menu_present_once_in_every_theme_and_waits_for_explicit_start(self):
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui = self.make_ui(theme)
                view = ui.build_mine_page()
                self.assertEqual(labels(view).count("存储清理"), 1)
                self.assertIn("软件更新", labels(view))
                ui.open_storage_cleanup()
                cleanup = ui._storage_cleanup_ui
                self.assertFalse(cleanup.running)
                self.assertTrue(cleanup.dialog.open)
                self.assertIn("存储清理", labels(cleanup.dialog))
                self.assertEqual(cleanup._percent.value, "就绪")
                self.assertEqual(cleanup._ring.value, 0)
                tasks = [item for item in ui.page.scheduled if item[0] == cleanup._run]
                self.assertEqual(tasks, [])
                self.assertEqual([button.content for button in cleanup.dialog.actions],
                                 ["取消", "开始清理"])
                self.assertIsInstance(cleanup.dialog.actions[-1], ft.FilledButton)
                self.assertEqual(cleanup.dialog.actions_alignment, ft.MainAxisAlignment.END)
                self.urlopen.assert_not_called()
                self.connect.assert_not_called()

    def test_repeated_taps_share_one_worker_and_one_open_dialog(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
        original = cleanup.dialog
        ui.open_storage_cleanup()
        ui.open_storage_cleanup()
        self.assertIs(cleanup.dialog, original)
        self.assertEqual(sum(item[0] == cleanup._run for item in ui.page.scheduled), 0)
        start_button = cleanup.dialog.actions[-1]
        with ThreadPoolExecutor(max_workers=4) as taps:
            list(taps.map(start_button.on_click, [None] * 12))
        self.assertTrue(cleanup.running)
        self.assertEqual(cleanup._percent.value, "检测中")
        self.assertIsNone(cleanup._ring.value)
        self.assertEqual([button.content for button in cleanup.dialog.actions], ["后台清理"])
        self.assertEqual(sum(item[0] == cleanup._run for item in ui.page.scheduled), 1)

    def test_idle_cancel_and_dismiss_never_start_cleanup_or_background_indicator(self):
        for dismiss in (False, True):
            with self.subTest(dismiss=dismiss):
                ui = self.make_ui()
                ui.open_storage_cleanup()
                cleanup = ui._storage_cleanup_ui
                stale_start = cleanup.dialog.actions[-1]
                if dismiss:
                    asyncio.run(cleanup.dialog.on_dismiss(
                        SimpleNamespace(data=None, control=cleanup.dialog)))
                else:
                    cleanup.dialog.actions[0].on_click(None)
                stale_start.on_click(None)
                self.assertFalse(cleanup.running)
                self.assertFalse(cleanup.background)
                self.assertFalse(cleanup.indicator.visible)
                self.assertEqual(sum(item[0] == cleanup._run for item in ui.page.scheduled), 0)
                cleanup.open()
                stale_start.on_click(None)
                self.assertFalse(cleanup.running)

    def test_queued_idle_cancel_cannot_hide_a_started_job(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
        cancel, start = cleanup.dialog.actions
        start.on_click(None)
        cancel.on_click(None)
        self.assertTrue(cleanup.running)
        self.assertTrue(cleanup.dialog.open)
        self.assertEqual(cleanup.dialog.actions[0].content, "后台清理")

    def test_background_ring_has_gray_track_accent_no_text_and_survives_navigation(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        cleanup._receive(CleanupProgress("cleaning", 0.37, 4096))
        cleanup._flush()
        cleanup.to_background()
        self.assertFalse(cleanup.dialog.open)
        self.assertIn(cleanup.indicator, ui.page.overlay)
        self.assertTrue(cleanup.indicator.visible)
        self.assertEqual(labels(cleanup.indicator), [])
        self.assertEqual(cleanup._indicator_ring.value, 0.37)
        self.assertEqual(cleanup._indicator_ring.bgcolor, "#A8ADB5")
        self.assertEqual(cleanup._indicator_ring.color, ui.palette.accent)
        for tab in ("search", "mine", "chat"):
            ui.show_primary(tab, animate=False)
            self.assertIn(cleanup.indicator, ui.page.overlay)
            self.assertTrue(cleanup.indicator.visible)
        cleanup.open()
        self.assertTrue(cleanup.dialog.open)
        self.assertFalse(cleanup.indicator.visible)
        self.assertEqual(cleanup._percent.value, "37%")
        self.assertEqual(sum(item[0] == cleanup._run for item in ui.page.scheduled), 1)

    def test_background_action_never_closes_unrelated_dialog(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        other = ui.show_dialog("协议提示", ft.Text("请阅读协议"))
        with patch.object(ui.page, "pop_dialog", side_effect=AssertionError("global dialog pop")):
            cleanup.to_background()
        self.assertTrue(other.open)
        self.assertFalse(cleanup.dialog.open)

    def test_progress_mailbox_coalesces_and_never_rebuilds_page(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        with patch.object(cleanup, "_paint", wraps=cleanup._paint) as paint, \
                patch.object(ui.page, "update", wraps=ui.page.update) as page_update:
            for index in range(500):
                cleanup._receive(CleanupProgress("cleaning", index / 500, index * 100))
            self.assertEqual(paint.call_count, 0)
            cleanup._flush()
            self.assertEqual(paint.call_count, 1)
            cleanup._flush()
            self.assertEqual(paint.call_count, 1)
            self.assertTrue(all(call.args for call in page_update.call_args_list))
        self.assertEqual(cleanup._percent.value, "99%")
        cleanup._receive(CleanupProgress("cleaning", float("nan"), 0))
        cleanup._flush()
        self.assertEqual(cleanup._percent.value, "99%")
        self.assertGreaterEqual(cleanup.refresh_seconds, 0.125)

    def test_disk_work_is_off_loop_and_success_shows_real_reclaimed_bytes(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        ui_thread = threading.get_ident()
        worker_threads = []

        def clean(progress):
            worker_threads.append(threading.get_ident())
            progress(CleanupProgress("cleaning", 0.5, 1024))
            return CleanupResult(reclaimed_bytes=4096, deleted_files=2)

        updater = SimpleNamespace(cancel=threading.Event())
        ui._hybrid_updater = updater
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner:
            cleaner.return_value.clean.side_effect = clean
            asyncio.run(cleanup._run())
            self.assertIs(cleaner.call_args.kwargs["update_client"], updater)
            self.assertEqual(cleaner.call_args.args[0], ui.store.root)
            cleaner.return_value.clean.assert_called_once()
        self.assertNotEqual(worker_threads, [ui_thread])
        self.assertFalse(cleanup.running)
        self.assertEqual(cleanup._percent.value, "100%")
        self.assertIn("4.0 KB", cleanup._status.value)
        self.assertIn("已清理 2 个文件", cleanup._status.value)
        self.assertEqual(cleanup.dialog.actions[0].content, "完成")

    def test_download_removal_is_default_off_explicit_and_reset_for_next_cleanup(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
        self.assertFalse(cleanup._downloaded_media_option.value)
        cleanup._downloaded_media_option.value = True
        cleanup.start()
        self.assertTrue(cleanup._downloaded_media_option.disabled)
        # A late checkbox event cannot broaden the already captured choice.
        cleanup._downloaded_media_option.value = False
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner:
            cleaner.return_value.clean.return_value = CleanupResult()
            asyncio.run(cleanup._run())
        self.assertTrue(cleaner.call_args.kwargs["clear_downloaded_chat_media"])
        self.assertEqual(cleaner.call_args.kwargs["downloaded_media_scope"], ui._cache_scope())
        cleanup.dialog.actions[0].on_click(None)
        cleanup.open()
        self.assertFalse(cleanup._downloaded_media_option.value)

    def test_web_resource_cleanup_runs_after_files_without_inflating_reclaimed_bytes(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        order = []

        def clean(progress):
            order.append("files")
            return CleanupResult(reclaimed_bytes=4096, deleted_files=2)

        async def clear():
            order.append("browser")
            self.assertEqual(cleanup.phase, "browser_cache")
            self.assertIsNone(cleanup._progress_value())
            return {"available": True, "cache_cleared": True,
                    "bytes_measured": False, "reclaimed_bytes": 0}

        native = SimpleNamespace(clear_browser_cache=AsyncMock(side_effect=clear))
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner, \
                patch.object(ui, "_app_icon_service", return_value=native):
            cleaner.return_value.clean.side_effect = clean
            asyncio.run(cleanup._run())
        self.assertEqual(order, ["files", "browser"])
        self.assertEqual(cleanup.reclaimed_bytes, 4096)
        self.assertEqual(cleanup.browser_cache_status, "requested")
        self.assertIn("网页资源缓存，其释放空间未计入", cleanup._status.value)

    def test_native_cache_roots_are_merged_and_totals_are_read_after_file_and_browser_cleanup(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        internal = str(ui.store.root.parent / (ui.store.root.name + "-internal-cache"))
        external = str(ui.store.root.parent / (ui.store.root.name + "-external-cache"))
        temporary = str(ui.store.root.parent / (ui.store.root.name + "-flet-temp"))
        order = []

        async def info():
            order.append("stats")
            return self.cache_info(ui, 8 * 1024 ** 2 if len(order) == 1 else 2 * 1024 ** 2,
                                   roots=[internal, external, internal])

        def clean(progress):
            order.append("files")
            return CleanupResult(reclaimed_bytes=4096, deleted_files=2)

        async def clear():
            order.append("browser")
            return {"available": True, "cache_cleared": True,
                    "bytes_measured": False, "reclaimed_bytes": 0}

        native = SimpleNamespace(cache_storage_info=AsyncMock(side_effect=info),
                                 clear_browser_cache=AsyncMock(side_effect=clear))
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner, \
                patch.object(ui, "_app_icon_service", return_value=native), \
                patch.dict("os.environ", {"FLET_APP_STORAGE_CACHE": internal,
                                           "FLET_APP_STORAGE_TEMP": temporary}):
            cleaner.return_value.clean.side_effect = clean
            asyncio.run(cleanup._run())
        self.assertEqual(order, ["stats", "files", "browser", "stats"])
        self.assertEqual(cleaner.call_args.kwargs["cache_roots"], (internal, temporary, external))
        self.assertEqual(cleanup.app_cache_status, "available")
        self.assertEqual(cleanup.remaining_cache_bytes, 2 * 1024 ** 2)
        self.assertEqual(cleanup.reclaimed_bytes, 4096)
        self.assertEqual(cleanup.browser_cache_status, "requested")
        self.assertIn("已释放 4.0 KB", cleanup._status.value)
        self.assertIn("剩余应用缓存约 2.0 MB（包括正在使用或由系统管理的缓存）", cleanup._status.value)
        self.assertIn("已请求清理网页资源缓存，其释放空间未计入", cleanup._status.value)
        self.assertNotIn("6.0 MB", cleanup._status.value)

    def test_native_extra_cache_root_is_cleaned_without_removing_active_media_or_durable_data(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        tasktemp = tempfile.TemporaryDirectory(prefix="jimi-ui-cache-", dir=ui.store.root.parent)
        self.addCleanup(tasktemp.cleanup)
        cache = Path(tasktemp.name)

        def old_file(relative, content):
            path = cache / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            os.utime(path, (time.time() - 2 * 86400, time.time() - 2 * 86400))
            return path

        obsolete = old_file("jimi-update-old.apk", b"obsolete")
        idle_picker = old_file("file_picker/123/idle.jpg", b"idle")
        active_picker = old_file("file_picker/123/active.jpg", b"active")
        unknown = old_file("user-document.bin", b"keep user file")
        browser = old_file("WebView/Default/Cache/index", b"keep web data")
        ui._outgoing_records = {("scope", "friend"): {"pending": {"local_path": str(active_picker)}}}
        settings = ui.store.root / "settings.json"
        saved_settings = settings.read_bytes()
        native = SimpleNamespace(cache_storage_info=AsyncMock(
            return_value=self.cache_info(ui, roots=[str(cache)])), clear_browser_cache=AsyncMock(
                return_value={"available": True, "cache_cleared": True,
                              "bytes_measured": False, "reclaimed_bytes": 0}))
        with patch.object(ui, "_app_icon_service", return_value=native), \
                patch.dict("os.environ", {"FLET_APP_STORAGE_CACHE": "", "FLET_APP_STORAGE_TEMP": ""}):
            asyncio.run(cleanup._run())
        self.assertFalse(obsolete.exists())
        self.assertFalse(idle_picker.exists())
        self.assertTrue(all(path.exists() for path in (active_picker, unknown, browser)))
        self.assertEqual(settings.read_bytes(), saved_settings)
        self.assertEqual(cleanup.reclaimed_bytes, len(b"obsolete") + len(b"idle"))
        self.assertEqual(cleanup.deleted_files, 2)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_cache_statistics_failure_and_old_native_client_keep_honest_file_results(self):
        cases = (SimpleNamespace(),
                 SimpleNamespace(cache_storage_info=AsyncMock(side_effect=TimeoutError)),
                 SimpleNamespace(cache_storage_info=AsyncMock(return_value={"available": False})))
        for native in cases:
            with self.subTest(native=native):
                ui = self.make_ui()
                cleanup = self.open_started(ui)
                with patch("jimi_storage_cleanup.StorageCleaner") as cleaner, \
                        patch.object(ui, "_app_icon_service", return_value=native):
                    cleaner.return_value.clean.return_value = CleanupResult(reclaimed_bytes=123, deleted_files=1)
                    asyncio.run(cleanup._run())
                self.assertNotIn("cache_roots", cleaner.call_args.kwargs)
                self.assertFalse(cleanup.running)
                self.assertEqual(cleanup.phase, "complete")
                self.assertEqual(cleanup.app_cache_status, "unavailable")
                self.assertIsNone(cleanup.remaining_cache_bytes)
                self.assertEqual(cleanup.reclaimed_bytes, 123)
                self.assertIn("已释放 123 B", cleanup._status.value)
                self.assertIn("应用缓存统计暂不可用", cleanup._status.value)
                self.assertNotIn("剩余应用缓存约", cleanup._status.value)

    def test_failed_final_cache_statistics_do_not_reuse_precleanup_total(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        native = SimpleNamespace(cache_storage_info=AsyncMock(side_effect=[
            self.cache_info(ui, 1024 ** 2), TimeoutError()]))
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner, \
                patch.object(ui, "_app_icon_service", return_value=native):
            cleaner.return_value.clean.return_value = CleanupResult(reclaimed_bytes=10, deleted_files=1)
            asyncio.run(cleanup._run())
        self.assertEqual(native.cache_storage_info.await_count, 2)
        self.assertEqual(cleanup.app_cache_status, "unavailable")
        self.assertIsNone(cleanup.remaining_cache_bytes)
        self.assertEqual(cleanup.reclaimed_bytes, 10)
        self.assertNotIn("剩余应用缓存约", cleanup._status.value)
        self.assertIn("应用缓存统计暂不可用", cleanup._status.value)

    def test_partial_cache_scan_reports_unknown_coverage_without_claiming_an_exact_total(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        native = SimpleNamespace(cache_storage_info=AsyncMock(
            return_value=self.cache_info(ui, 1024 ** 2, failed_files=2)))
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner, \
                patch.object(ui, "_app_icon_service", return_value=native):
            cleaner.return_value.clean.return_value = CleanupResult()
            asyncio.run(cleanup._run())
        self.assertEqual(cleanup.app_cache_status, "available")
        self.assertEqual(cleanup.cache_scan_failed_files, 2)
        self.assertEqual(cleanup.failed_files, 0)
        self.assertEqual(cleanup.reclaimed_bytes, 0)
        self.assertIn("部分应用缓存暂时无法统计", cleanup._status.value)
        self.assertNotIn("剩余应用缓存约", cleanup._status.value)

    def test_cache_info_rejects_unsafe_roots_and_invalid_numbers_without_starting_disk_work(self):
        ui = self.make_ui()
        cleanup = StorageCleanupUI(ui)
        valid = self.cache_info(ui)
        invalid = [dict(valid, cache_roots=roots) for roots in (
            [], ["relative/cache"], [str(ui.store.root.anchor)], [str(ui.store.root)],
            [str(ui.store.root / "cache")], [str(ui.store.root.parent)], ["bad\x00path"],
            [valid["cache_roots"][0], str(ui.store.root)])]
        invalid += [dict(valid, total_bytes=value) for value in (-1, True, 1.5, "1024")]
        invalid += [dict(valid, failed_files=value) for value in (-1, True, None)]
        for reply in invalid:
            with self.subTest(reply=reply):
                native = SimpleNamespace(cache_storage_info=AsyncMock(return_value=reply))
                with patch.object(ui, "_app_icon_service", return_value=native), \
                        patch("jimi_storage_cleanup.StorageCleaner") as cleaner:
                    roots = asyncio.run(cleanup._read_app_cache_info())
                self.assertEqual(roots, ())
                self.assertEqual(cleanup.app_cache_status, "unavailable")
                self.assertIsNone(cleanup.remaining_cache_bytes)
                cleaner.assert_not_called()

    def test_non_android_cleanup_never_requests_native_cache_information(self):
        ui = self.make_ui()
        ui.page.platform = ft.PagePlatform.WINDOWS
        cleanup = self.open_started(ui)
        native = SimpleNamespace(cache_storage_info=AsyncMock(), clear_browser_cache=AsyncMock())
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner, \
                patch.object(ui, "_app_icon_service", return_value=native) as service:
            cleaner.return_value.clean.return_value = CleanupResult()
            asyncio.run(cleanup._run())
        service.assert_not_called()
        native.cache_storage_info.assert_not_awaited()
        native.clear_browser_cache.assert_not_awaited()
        self.assertEqual(cleanup.app_cache_status, "not_applicable")
        self.assertEqual(cleanup.browser_cache_status, "not_applicable")
        self.assertNotIn("cache_roots", cleaner.call_args.kwargs)
        self.assertNotIn("应用缓存统计暂不可用", cleanup._status.value)

    def test_background_progress_remains_visible_while_final_native_statistics_are_pending(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        calls = 0

        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()

            async def info():
                nonlocal calls
                calls += 1
                if calls == 2:
                    entered.set()
                    await release.wait()
                return self.cache_info(ui, 2048)

            native = SimpleNamespace(cache_storage_info=AsyncMock(side_effect=info))
            with patch("jimi_storage_cleanup.StorageCleaner") as cleaner, \
                    patch.object(ui, "_app_icon_service", return_value=native), \
                    patch.object(ui, "show_snack") as snack:
                cleaner.return_value.clean.return_value = CleanupResult(reclaimed_bytes=512, deleted_files=1)
                worker = asyncio.create_task(cleanup._run())
                await asyncio.wait_for(entered.wait(), 2)
                self.assertFalse(worker.done())
                self.assertEqual(cleanup.phase, "finishing")
                cleanup.to_background()
                self.assertFalse(cleanup.dialog.open)
                self.assertTrue(cleanup.indicator.visible)
                self.assertIsNone(cleanup._indicator_ring.value)
                self.assertEqual(labels(cleanup.indicator), [])
                release.set()
                await worker
                snack.assert_called_once()
                self.assertIn("剩余应用缓存约 2.0 KB", snack.call_args.args[0])
            self.assertFalse(cleanup.dialog.open)
            self.assertFalse(cleanup.indicator.visible)
            self.assertFalse(cleanup.running)

        asyncio.run(scenario())

    def test_delayed_worker_keeps_the_account_that_confirmed_download_removal(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
        initiating_scope = ui._cache_scope()
        cleanup._downloaded_media_option.value = True
        cleanup.start()
        ui.session["phone"] = "13911111111"
        self.assertNotEqual(ui._cache_scope(), initiating_scope)
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner:
            cleaner.return_value.clean.return_value = CleanupResult()
            asyncio.run(cleanup._run())
        self.assertEqual(cleaner.call_args.kwargs["downloaded_media_scope"], initiating_scope)

    def test_missing_native_cache_support_and_guessed_bytes_are_reported_separately(self):
        for value in ({"available": False, "reason": "native_plugin_missing"},
                      {"available": True, "cache_cleared": True,
                       "bytes_measured": False, "reclaimed_bytes": 999999}):
            with self.subTest(value=value):
                ui = self.make_ui()
                cleanup = self.open_started(ui)
                native = SimpleNamespace(clear_browser_cache=AsyncMock(return_value=value))
                with patch("jimi_storage_cleanup.StorageCleaner") as cleaner, \
                        patch.object(ui, "_app_icon_service", return_value=native):
                    cleaner.return_value.clean.return_value = CleanupResult(reclaimed_bytes=123)
                    asyncio.run(cleanup._run())
                self.assertEqual(cleanup.reclaimed_bytes, 123)
                self.assertIn("网页资源缓存暂未能清理", cleanup._status.value)

    def test_native_cache_timeout_does_not_discard_file_result_or_leave_running(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        native = SimpleNamespace(clear_browser_cache=AsyncMock(side_effect=TimeoutError))
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner, \
                patch.object(ui, "_app_icon_service", return_value=native):
            cleaner.return_value.clean.return_value = CleanupResult(reclaimed_bytes=123)
            asyncio.run(cleanup._run())
        self.assertFalse(cleanup.running)
        self.assertEqual(cleanup.reclaimed_bytes, 123)
        self.assertEqual(cleanup.phase, "complete")
        self.assertEqual(cleanup.browser_cache_status, "unavailable")

    def test_real_empty_pass_is_visible_responsive_and_completes_with_zero_bytes(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        cleanup.minimum_feedback_seconds = 0.9

        async def scenario():
            started = time.monotonic()
            worker = asyncio.create_task(cleanup._run())
            ticks = 0
            while cleanup.phase != "finishing" and not worker.done():
                await asyncio.sleep(0.01)
                ticks += 1
            self.assertFalse(worker.done())
            self.assertTrue(cleanup.running)
            self.assertEqual(cleanup._percent.value, "汇总中")
            self.assertEqual(cleanup.reclaimed_bytes, 0)
            cleanup.to_background()
            self.assertTrue(cleanup.indicator.visible)
            self.assertIsNone(cleanup._indicator_ring.value)
            cleanup.open()
            self.assertEqual(cleanup._percent.value, "汇总中")
            cleanup.start()
            while not worker.done():
                await asyncio.sleep(0.01)
                ticks += 1
            await worker
            self.assertGreaterEqual(time.monotonic() - started, 0.85)
            self.assertGreater(ticks, 2)

        with patch.dict("os.environ", {"FLET_APP_STORAGE_CACHE": "", "FLET_APP_STORAGE_TEMP": ""}):
            asyncio.run(scenario())
        self.assertFalse(cleanup.running)
        self.assertEqual(cleanup._percent.value, "100%")
        self.assertIn("清理完成", cleanup._status.value)
        self.assertIn("已释放 0 B", cleanup._status.value)
        self.assertIn("未发现可安全删除的闲置文件", cleanup._status.value)
        self.assertNotIn("当前无需清理", cleanup._status.value)
        self.assertEqual(sum(item[0] == cleanup._run for item in ui.page.scheduled), 1)
        cleanup.dialog.actions[0].on_click(None)
        cleanup.open()
        self.assertFalse(cleanup.running)
        self.assertEqual(cleanup.phase, "idle")
        self.assertEqual(cleanup.dialog.actions[-1].content, "开始清理")
        self.assertEqual(sum(item[0] == cleanup._run for item in ui.page.scheduled), 1)

    def test_scheduling_failure_leaves_a_retry_action(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
        with patch.object(ui.page, "run_task", side_effect=RuntimeError("disconnected")):
            cleanup.dialog.actions[-1].on_click(None)
        self.assertFalse(cleanup.running)
        self.assertEqual(cleanup.phase, "failed")
        self.assertIn("清理未能开始", cleanup._status.value)
        cleanup.dialog.actions[-1].on_click(None)
        self.assertTrue(cleanup.running)
        self.assertEqual(sum(item[0] == cleanup._run for item in ui.page.scheduled), 1)

    def test_background_worker_remains_live_and_finishes_without_reopening_dialog(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        entered, release = threading.Event(), threading.Event()

        def clean(progress):
            entered.set()
            release.wait(timeout=2)
            progress(CleanupProgress("cleaning", 0.8, 2048))
            return CleanupResult(reclaimed_bytes=8192, deleted_files=3)

        async def scenario():
            worker = asyncio.create_task(cleanup._run())
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            cleanup.to_background()
            self.assertFalse(worker.done())
            release.set()
            await worker

        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner, patch.object(ui, "show_snack") as snack:
            cleaner.return_value.clean.side_effect = clean
            asyncio.run(scenario())
            self.assertIn("8.0 KB", snack.call_args.args[0])
        self.assertFalse(cleanup.dialog.open)
        self.assertFalse(cleanup.indicator.visible)

    def test_worker_failure_never_claims_full_completion_or_stays_busy(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner:
            cleaner.return_value.clean.side_effect = OSError("private-device-path")
            asyncio.run(cleanup._run())
        self.assertFalse(cleanup.running)
        self.assertEqual(cleanup._percent.value, "未完成")
        self.assertIn("清理未完成", cleanup._status.value)
        self.assertNotIn("private-device-path", cleanup._status.value)
        self.assertEqual(cleanup.dialog.actions[-1].content, "开始清理")

    def test_partial_failure_is_reported_instead_of_success_only(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner:
            cleaner.return_value.clean.return_value = CleanupResult(
                reclaimed_bytes=1024, deleted_files=1, failed_files=2, skipped_files=3)
            asyncio.run(cleanup._run())
        self.assertIn("2 个文件暂未能清理", cleanup._status.value)
        self.assertIn("清理结束", cleanup._status.value)
        self.assertNotIn("清理完成", cleanup._status.value)
        self.assertIn("正在使用或受保护的文件已保留", cleanup._status.value)

    def test_detached_cleanup_does_not_paint_or_show_completion_snackbar(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        cleanup.to_background()
        ui.stop()
        self.assertTrue(cleanup.detached)
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner, patch.object(ui, "show_snack") as snack:
            cleaner.return_value.clean.return_value = CleanupResult(reclaimed_bytes=1024)
            asyncio.run(cleanup._run())
            snack.assert_not_called()
        self.assertFalse(cleanup.running)

    def test_reconnect_restores_same_background_job_and_reports_finished_job_once(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        cleanup._receive(CleanupProgress("cleaning", 0.4, 2048))
        cleanup._flush()
        cleanup.detach()
        cleanup.resume()
        self.assertTrue(cleanup.background)
        self.assertTrue(cleanup.indicator.visible)
        self.assertEqual(cleanup._indicator_ring.value, 0.4)
        self.assertEqual(sum(item[0] == cleanup._run for item in ui.page.scheduled), 1)
        cleanup.detach()
        cleanup.running = False
        cleanup.phase, cleanup.fraction = "complete", 1.0
        cleanup._finish_dialog()
        with patch.object(ui, "show_snack") as snack:
            cleanup.resume()
            cleanup.resume()
            snack.assert_called_once()
        self.assertFalse(cleanup.indicator.visible)

    def test_system_dismissal_keeps_background_progress_and_managed_dialog_cleanup(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)
        dialog = cleanup.dialog
        asyncio.run(dialog.on_dismiss(SimpleNamespace(data=None, control=dialog)))
        self.assertNotIn(dialog, ui.page._dialogs.controls)
        self.assertTrue(cleanup.background)
        self.assertTrue(cleanup.indicator.visible)
        self.assertIsNone(cleanup._indicator_ring.value)
        self.assertEqual(labels(cleanup.indicator), [])

    def test_new_local_and_remote_media_references_are_snapshotted_without_network(self):
        ui = self.make_ui()
        url = "https://example.invalid/new-image.png"
        path = ui.store.root / "outgoing_media" / "pending.img"
        ui.chat_messages = [{"image_url": url}]
        ui.chat_messages.append({"text": "http://[", "avatar": "api/media/new.png"})
        ui._outgoing_records = {("scope", "friend"): {"one": {"local_path": str(path)}}}
        protected = protected_media_paths(ui)
        self.assertIn(ui.store.media_path(ui._cache_scope(), url), protected)
        self.assertIn(path, protected)
        self.assertIn(ui.store.media_path(ui._cache_scope(),
                      ui.api.absolute_media_url("api/media/new.png")), protected)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_pending_snapshots_protect_original_scope_and_local_attachments_after_logout(self):
        ui = self.make_ui()
        original_scope = ui._cache_scope()
        urls = ["https://old-server.invalid/api/media/pending.png",
                "https://old-server.invalid/api/media/second.png"]
        local = ui.store.root / "outgoing_images" / original_scope / ("a" * 32 + ".img")
        for index, url in enumerate(urls):
            ui._chat_cache_pending[(original_scope, f"chat:friend:{index}")] = {
                "value": marshal.dumps({"messages": [{"media_url": url},
                    {"_local_image": str(local)}, {"media_url": "/api/media/relative.png"}]})}
        ui.session["phone"] = ""
        current_scope = ui._cache_scope()
        self.assertNotEqual(original_scope, current_scope)
        protected = protected_media_paths(ui)
        for url in urls:
            self.assertIn(ui.store.media_path(original_scope, url), protected)
            self.assertNotIn(ui.store.media_path(current_scope, url), protected)
        self.assertIn(local, protected)
        self.assertEqual(protected_media_scopes(ui), (original_scope,))
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_both_cleanup_paths_protect_pending_accounts_even_with_unreadable_snapshot(self):
        ui = self.make_ui()
        original_scope = ui._cache_scope()
        ui._chat_cache_pending[(original_scope, "chat:friend:pending")] = {"value": b"\x00"}
        ui.session["phone"] = ""
        cleanup = self.open_started(ui)
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner:
            cleaner.return_value.clean.return_value = CleanupResult()
            asyncio.run(cleanup._run())
        self.assertEqual(cleaner.call_args.kwargs["protected_media_scopes"], (original_scope,))
        automatic = StorageCleanupUI(ui)
        with patch("jimi_storage_cleanup.maintain_storage") as maintain, \
                patch("jimi_storage_ui.asyncio.sleep", new=AsyncMock()):
            asyncio.run(automatic.automatic_once())
        self.assertEqual(maintain.call_args.kwargs["protected_media_scopes"], (original_scope,))

    def test_manual_and_automatic_cleanup_snapshot_picker_busy_state(self):
        ui = self.make_ui()
        ui._chat_image_picker_busy = True
        cleanup = self.open_started(ui)
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner:
            cleaner.return_value.clean.return_value = CleanupResult()
            asyncio.run(cleanup._run())
        self.assertTrue(cleaner.call_args.kwargs["picker_busy"])
        automatic = StorageCleanupUI(ui)
        with patch("jimi_storage_cleanup.maintain_storage") as maintain, \
                patch("jimi_storage_ui.asyncio.sleep", new=AsyncMock()):
            asyncio.run(automatic.automatic_once())
        self.assertTrue(maintain.call_args.kwargs["picker_busy"])

    def test_size_labels_never_overstate_small_or_negative_sizes(self):
        self.assertEqual(format_bytes(-1), "0 B")
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1024 ** 2), "1.0 MB")
        self.assertEqual(format_bytes(1024 ** 3), "1.00 GB")

    def test_automatic_maintenance_is_silent_and_queued_only_once_at_startup(self):
        ui = self.make_ui()
        ui._mark_update_ui_ready()
        ui._mark_update_ui_ready()
        self.assertEqual(sum(item[0] == ui._maintain_storage for item in ui.page.scheduled), 1)
        with patch("jimi_storage_cleanup.maintain_storage") as maintain, \
                patch("jimi_storage_ui.asyncio.sleep", new=AsyncMock()) as sleep:
            asyncio.run(ui._maintain_storage())
            maintain.assert_called_once()
            sleep.assert_awaited_once_with(2)
        cleanup = ui._storage_cleanup_ui
        self.assertIsNone(cleanup.dialog)
        self.assertFalse(cleanup.indicator.visible)
        self.assertNotIn(cleanup.indicator, ui.page.overlay)

    def test_auto_maintenance_skips_when_manual_cleanup_already_claimed(self):
        ui = self.make_ui()
        self.open_started(ui)
        with patch("jimi_storage_cleanup.maintain_storage") as maintain, \
                patch("jimi_storage_ui.asyncio.sleep", new=AsyncMock()):
            asyncio.run(ui._storage_cleanup_ui.automatic_once())
            maintain.assert_not_called()

    def test_idle_dialog_does_not_trigger_pending_automatic_maintenance(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        with patch("jimi_storage_cleanup.maintain_storage") as maintain, \
                patch("jimi_storage_ui.asyncio.sleep", new=AsyncMock()):
            asyncio.run(ui._storage_cleanup_ui.automatic_once())
            maintain.assert_not_called()

    def test_manual_cleanup_waits_for_existing_automatic_disk_pass(self):
        ui = self.make_ui()
        cleanup = self.open_started(ui)

        async def scenario():
            pending = asyncio.Event()
            cleanup._maintenance_worker = asyncio.create_task(pending.wait())
            with patch("jimi_storage_cleanup.StorageCleaner") as cleaner:
                cleaner.return_value.clean.return_value = CleanupResult()
                manual = asyncio.create_task(cleanup._run())
                await asyncio.sleep(0)
                cleaner.assert_not_called()
                pending.set()
                await manual
                cleaner.assert_called_once()

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
