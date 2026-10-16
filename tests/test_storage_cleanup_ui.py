"""Offline cleanup UI contracts; no server, real user files or APK required."""

from __future__ import annotations

import asyncio
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import ft, labels
from jimi_storage_cleanup import CleanupProgress, CleanupResult
from jimi_storage_ui import StorageCleanupUI, format_bytes, protected_media_paths


class StorageCleanupUITests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def test_menu_present_once_in_every_theme_and_starts_without_confirmation(self):
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui = self.make_ui(theme)
                view = ui.build_mine_page()
                self.assertEqual(labels(view).count("内存清理"), 1)
                self.assertIn("软件更新", labels(view))
                ui.open_storage_cleanup()
                cleanup = ui._storage_cleanup_ui
                self.assertTrue(cleanup.running)
                self.assertTrue(cleanup.dialog.open)
                self.assertEqual(cleanup._percent.value, "0%")
                self.assertIsNone(cleanup._ring.value)
                tasks = [item for item in ui.page.scheduled if item[0] == cleanup._run]
                self.assertEqual(len(tasks), 1)
                self.assertEqual(cleanup.dialog.actions[0].content, "后台清理")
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
        self.assertEqual(sum(item[0] == cleanup._run for item in ui.page.scheduled), 1)

    def test_background_ring_has_gray_track_accent_no_text_and_survives_navigation(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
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
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
        other = ui.show_dialog("协议提示", ft.Text("请阅读协议"))
        with patch.object(ui.page, "pop_dialog", side_effect=AssertionError("global dialog pop")):
            cleanup.to_background()
        self.assertTrue(other.open)
        self.assertFalse(cleanup.dialog.open)

    def test_progress_mailbox_coalesces_and_never_rebuilds_page(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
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
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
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
        self.assertEqual(cleanup.dialog.actions[0].content, "完成")

    def test_background_worker_remains_live_and_finishes_without_reopening_dialog(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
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
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner:
            cleaner.return_value.clean.side_effect = OSError("private-device-path")
            asyncio.run(cleanup._run())
        self.assertFalse(cleanup.running)
        self.assertEqual(cleanup._percent.value, "0%")
        self.assertIn("清理未完成", cleanup._status.value)
        self.assertNotIn("private-device-path", cleanup._status.value)

    def test_partial_failure_is_reported_instead_of_success_only(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
        with patch("jimi_storage_cleanup.StorageCleaner") as cleaner:
            cleaner.return_value.clean.return_value = CleanupResult(
                reclaimed_bytes=1024, deleted_files=1, failed_files=2, skipped_files=3)
            asyncio.run(cleanup._run())
        self.assertIn("2 个文件暂未能清理", cleanup._status.value)
        self.assertIn("正在使用或受保护的文件已保留", cleanup._status.value)

    def test_detached_cleanup_does_not_paint_or_show_completion_snackbar(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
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
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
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
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui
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
        ui.open_storage_cleanup()
        with patch("jimi_storage_cleanup.maintain_storage") as maintain, \
                patch("jimi_storage_ui.asyncio.sleep", new=AsyncMock()):
            asyncio.run(ui._storage_cleanup_ui.automatic_once())
            maintain.assert_not_called()

    def test_manual_cleanup_waits_for_existing_automatic_disk_pass(self):
        ui = self.make_ui()
        ui.open_storage_cleanup()
        cleanup = ui._storage_cleanup_ui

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
