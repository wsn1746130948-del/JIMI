# 测试阅读说明：本文件覆盖“下载量、进度和完整包确认提示”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline update integration: real phone controller and dialogs, fake native/runtime."""

import asyncio
import copy
from pathlib import Path
import socket
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY))
sys.path.insert(0, str(REPOSITORY / "tests"))

import jimitalk_phone as app
import jimi_update_boot as boot
import jimi_update_client as update_client
from test_ui_versions import FakePage


def envelope(*, enabled=True, hot=False):
    payload = {"schema": 1, "release_id": "b" * 32, "sequence": 2, "enabled": enabled,
               "display_version": "离线测试版", "notes": "测试更新",
               "native_id": "c" * 64, "apk": {"sha256": "d" * 64, "size": 64,
               "bundle_fingerprint": "e" * 64, "url": "/api/mobile_update/artifact/" + "b" * 32 + "/mobile.apk"},
               "deltas": [], "hot": {"id": "e" * 64} if hot else None}
    return {"payload": payload, "key_id": "f" * 64, "signature": "fake-for-UI-mock-only"}


class UpdateUITests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="jimi-update-ui-tests-", dir=REPOSITORY.anchor)
        self.addCleanup(self.scratch.cleanup)
        environment = patch.dict("os.environ", {"FLET_APP_STORAGE_DATA": self.scratch.name,
                                                 "JIMITALK_SERVER_URL": "http://127.0.0.1:1"})
        environment.start()
        self.addCleanup(environment.stop)
        self.network = patch("urllib.request.urlopen", side_effect=AssertionError("UI test attempted network IO"))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.sockets = patch.object(socket, "create_connection", side_effect=AssertionError("UI test attempted socket IO"))
        self.sockets.start()
        self.addCleanup(self.sockets.stop)
        store = app.LocalStore()
        store.settings.update(ui_version="new", server_url="http://127.0.0.1:1", phone="", nickname="")
        store.save_settings()
        self.page = FakePage()
        self.ui = app.MobileUI(self.page)
        self.ui._mount_scene_host()
        self.ui.show_primary("chat", animate=False)
        self.addCleanup(self.ui.stop)
        self.ui.show_snack = MagicMock()
        self.ui.call_api = AsyncMock(return_value={"channel": "mobile", "update_available": False})
        self.updater = SimpleNamespace(cancel=threading.Event(), server_url="http://127.0.0.1:1",
            fetch_manifest=MagicMock(return_value=envelope()), is_current=MagicMock(return_value=False),
            stage_bundled_if_needed=MagicMock(return_value=False),
            can_hot_update=MagicMock(return_value=False), state=MagicMock(return_value={}),
            stage_hot=MagicMock(), prepare_apk=MagicMock(return_value=Path(self.scratch.name) / "prepared.apk"),
            record_install_request=MagicMock(), set_runtime=MagicMock(), consume_notice=MagicMock(return_value=""))
        self.native = SimpleNamespace(installed_package=AsyncMock(return_value={
                                          "available": False, "reason": "native_plugin_missing"}),
                                      install_apk=AsyncMock(return_value={"status": "submitted"}))
        self.ui._native_updater = self.native
        self.ui._hybrid_updater = self.updater
        self.ui._hybrid_runtime_ready = True

    def run_check(self, *, silent=False):
        asyncio.run(self.ui.check_mobile_update(silent=silent))
        self.assertFalse(self.ui._checking_mobile_update)

    def install_action(self, value=None):
        self.ui.show_hybrid_update_dialog(value or envelope())
        dialog = self.page._dialogs.controls[-1]
        return dialog.actions[-1].on_click

    def test_missing_https_signed_endpoint_falls_back_to_legacy(self):
        self.ui.api.base_url = "https://fixture.invalid"
        self.updater.fetch_manifest.return_value = None
        self.run_check()
        self.ui.call_api.assert_awaited_once()
        self.ui.show_snack.assert_called_with("已经是最新版本")

    def test_signed_empty_http_publication_does_not_open_unsigned_legacy_channel(self):
        self.updater.fetch_manifest.return_value = None
        self.run_check()
        self.ui.call_api.assert_not_awaited()
        self.ui.show_snack.assert_called_once_with("当前没有发布更新")

    def test_native_unavailable_falls_back_to_legacy(self):
        self.ui._hybrid_runtime_ready = False
        self.run_check()
        self.native.installed_package.assert_awaited_once()
        self.ui.call_api.assert_awaited_once()
        self.updater.fetch_manifest.assert_not_called()

    def test_transient_native_probe_failure_does_not_switch_to_full_legacy_update(self):
        self.ui._hybrid_runtime_ready = False
        self.native.installed_package.side_effect = RuntimeError("native extension unavailable")
        self.run_check()
        self.ui.call_api.assert_not_awaited()
        self.updater.fetch_manifest.assert_not_called()
        self.assertIn("稍后重新检查", self.ui.show_snack.call_args.args[0])

    def test_invalid_native_metadata_does_not_switch_to_legacy(self):
        for installed in ({"available": False, "reason": "invalid_native_result"},
                          {"available": True, "source_path": ""}, None, {},
                          {"available": 0}, {"available": False, "reason": ""},
                          {"available": 1, "source_path": "/data/app/fixture/base.apk"}):
            with self.subTest(installed=installed):
                self.ui._hybrid_runtime_ready = False
                self.native.installed_package.return_value = installed
                self.run_check()
                self.ui.call_api.assert_not_awaited()
                self.assertIn("安装包信息", self.ui.show_snack.call_args.args[0])

    def test_explicit_missing_native_plugin_still_supports_legacy_clients(self):
        self.ui._hybrid_runtime_ready = False
        self.native.installed_package.return_value = {
            "available": False, "reason": "native_plugin_missing"}
        self.run_check()
        self.ui.call_api.assert_awaited_once()

    def test_signature_failure_never_falls_back_to_unsigned_api(self):
        self.updater.fetch_manifest.side_effect = update_client.UpdateError("更新签名或内容校验失败")
        self.run_check()
        self.ui.call_api.assert_not_awaited()
        self.ui.show_snack.assert_called_once()
        self.assertIn("签名", self.ui.show_snack.call_args.args[0])

    def test_unavailable_signed_publication_is_not_treated_as_missing_old_server(self):
        self.updater.fetch_manifest.side_effect = update_client.UpdateError("更新服务器返回 503")
        self.run_check()
        self.ui.call_api.assert_not_awaited()
        self.native.install_apk.assert_not_awaited()
        self.updater.prepare_apk.assert_not_called()
        self.assertIn("503", self.ui.show_snack.call_args.args[0])

    def test_signed_cancellation_and_current_apk_do_not_open_legacy(self):
        self.updater.fetch_manifest.return_value = envelope(enabled=False)
        self.run_check()
        self.ui.call_api.assert_not_awaited()
        self.ui.show_snack.assert_called_with("当前没有发布更新")
        self.updater.fetch_manifest.return_value = envelope()
        self.updater.is_current.return_value = True
        self.run_check()
        self.ui.show_snack.assert_called_with("已经是最新版本")

    def test_signed_external_link_cancellation_allows_legacy_download(self):
        value = envelope(enabled=False)
        value["payload"]["legacy_fallback"] = True
        self.updater.fetch_manifest.return_value = value
        self.run_check()
        self.ui.call_api.assert_awaited_once()
        self.native.install_apk.assert_not_awaited()

    def test_hot_update_stages_without_installation_or_changing_user_data(self):
        value = envelope(hot=True)
        self.updater.fetch_manifest.return_value = value
        self.updater.can_hot_update.return_value = True
        before_settings = copy.deepcopy(self.ui.store.settings)
        self.run_check(silent=True)
        self.updater.stage_hot.assert_called_once_with(value)
        self.native.install_apk.assert_not_awaited()
        self.ui.call_api.assert_not_awaited()
        self.assertEqual(self.ui.store.settings, before_settings)
        self.ui.show_snack.assert_called_with("更新已准备好，下次打开生效")

    def test_pending_and_failed_hot_snapshot_is_not_repeated(self):
        value = envelope(hot=True)
        self.updater.fetch_manifest.return_value = value
        self.updater.can_hot_update.return_value = True
        self.updater.state.return_value = {"pending": {"hot_id": value["payload"]["hot"]["id"],
                                                         "slot": value["payload"]["release_id"]}}
        self.run_check(silent=True)
        self.updater.stage_hot.assert_not_called()
        failed_release = value["payload"]["release_id"]
        self.updater.state.return_value = {"current_release_id": failed_release, "failed_release_ids": [failed_release]}
        self.run_check()
        self.updater.stage_hot.assert_not_called()
        self.assertIn("启动失败", self.ui.show_snack.call_args.args[0])
        republished = copy.deepcopy(value)
        republished["payload"].update(release_id="a" * 32, sequence=1)
        self.updater.fetch_manifest.return_value = republished
        self.updater.state.return_value = {"current_release_id": republished["payload"]["release_id"],
                                           "failed_release_ids": [failed_release]}
        self.run_check()
        self.updater.stage_hot.assert_called_once_with(republished)

    def test_republished_installed_apk_can_restore_bundled_code_from_a_hot_overlay(self):
        value = envelope()
        self.updater.fetch_manifest.return_value = value
        self.updater.stage_bundled_if_needed.return_value = True
        with patch.object(self.ui, "show_hybrid_update_dialog") as dialog:
            self.run_check()
            dialog.assert_not_called()
        self.updater.stage_bundled_if_needed.assert_called_once_with(value)
        self.ui.show_snack.assert_called_with("更新已准备好，下次打开生效")

    def test_runtime_is_initialized_using_native_installed_source(self):
        self.ui._hybrid_runtime_ready = False
        self.native.installed_package.return_value = {"available": True, "source_path": "/data/app/fixture/base.apk"}
        self.updater.fetch_manifest.return_value = None
        with patch.object(update_client, "HybridUpdateClient", return_value=self.updater) as constructor, \
                patch.object(boot, "public_key", return_value={"n": "b" * 512, "e": 65537}):
            self.run_check()
        constructor.assert_called_once()
        self.updater.set_runtime.assert_called_once_with("/data/app/fixture/base.apk")
        self.assertTrue(self.ui._hybrid_runtime_ready)

    def test_native_install_status_does_not_claim_actual_installation(self):
        for native_result, expected_notice in (
            ({"status": "submitted"}, "安装请求已提交，请完成系统确认"),
            ({"status": "permission_required"},
             "请允许 JIMI 安装更新，返回后再次点击更新即可继续安装已下载的更新包"),
            ({"status": "permission_required", "permission_resume_supported": True},
             "请允许 JIMI 安装更新，返回后会自动继续安装"),
            ({"status": "unsupported", "reason": "install_in_progress"}, "正在准备系统安装，请稍候"),
            ({"status": "unsupported", "reason": "fixture"}, "无法安装更新：fixture"),
        ):
            with self.subTest(status=native_result["status"]):
                self.ui.store.settings.pop("opened_mobile_release", None)
                self.native.install_apk.return_value = native_result
                before = copy.deepcopy(self.ui.store.settings)
                action = self.install_action()
                asyncio.run(action(None))
                self.assertFalse(self.ui._installing_mobile_update)
                self.updater.record_install_request.assert_called_with("d" * 64, "b" * 32)
                if native_result["status"] == "submitted":
                    before["opened_mobile_release"] = envelope()["payload"]["release_id"]
                self.assertEqual(self.ui.store.settings, before)
                self.assertEqual(self.ui.show_snack.call_args.args[0], expected_notice)
        self.assertEqual(self.native.install_apk.await_count, 5)

    def test_submitted_batch_still_allows_manual_retry_and_a_new_batch_with_same_apk(self):
        original = envelope()
        self.ui.store.settings["opened_mobile_release"] = original["payload"]["release_id"]
        self.updater.fetch_manifest.return_value = original
        with patch.object(self.ui, "show_hybrid_update_dialog") as dialog:
            self.run_check(silent=True)
            dialog.assert_not_called()
            self.run_check()
            dialog.assert_called_once_with(original)
            published = copy.deepcopy(original)
            published["payload"].update(release_id="a" * 32, sequence=1)
            self.updater.fetch_manifest.return_value = published
            self.run_check(silent=True)
            self.assertEqual(dialog.call_count, 2)
            dialog.assert_called_with(published)

    def test_changed_release_does_not_download_or_install(self):
        action = self.install_action()
        self.updater.fetch_manifest.return_value = envelope(enabled=False)
        asyncio.run(action(None))
        self.updater.prepare_apk.assert_not_called()
        self.native.install_apk.assert_not_awaited()
        self.assertFalse(self.ui._installing_mobile_update)
        self.assertIn("发布已改变", self.ui.show_snack.call_args.args[0])

    def test_equal_sequence_replacement_after_download_never_reaches_android(self):
        original = envelope()
        published = copy.deepcopy(original)
        published["payload"]["release_id"] = "a" * 32
        action = self.install_action(original)
        self.updater.fetch_manifest.side_effect = [original, published]
        asyncio.run(action(None))
        self.updater.prepare_apk.assert_called_once()
        self.updater.record_install_request.assert_not_called()
        self.native.install_apk.assert_not_awaited()
        self.assertIn("发布已改变", self.ui.show_snack.call_args.args[0])

    def test_progress_dialog_failure_releases_install_guard(self):
        action = self.install_action()
        with patch.object(self.ui, "show_dialog", side_effect=RuntimeError("page disconnected")):
            try:
                asyncio.run(action(None))
            except RuntimeError:
                pass
        self.assertFalse(self.ui._installing_mobile_update)
        self.updater.prepare_apk.assert_not_called()

    def test_download_progress_bar_sizes_fallback_and_install_phase(self):
        action = self.install_action()
        snapshots = []
        callbacks = []

        async def run():
            loop = asyncio.get_running_loop()

            def prepare(_envelope, progress):
                callbacks.append(progress)
                for done, total in ((2_000_000, 8_000_000), (8_000_000, 8_000_000),
                                    (3_000_000, 20_000_000), (20_000_000, 20_000_000)):
                    progress(done, total)
                    painted = threading.Event()

                    def snapshot():
                        content = shown.call_args.args[1]
                        snapshots.append((content.controls[1].value, content.controls[2].value))
                        painted.set()

                    loop.call_soon_threadsafe(snapshot)
                    self.assertTrue(painted.wait(2), "Progress did not reach the UI loop")
                return Path(self.scratch.name) / "prepared.apk"

            async def install(*_):
                content = shown.call_args.args[1]
                self.assertEqual(content.controls[1].value, 1.0)
                self.assertEqual(content.controls[2].value, "20.00 MB / 20.00 MB")
                # A stale callback cannot replace the native installation status.
                status = content.controls[0].controls[1].value
                callbacks[0](1, 8_000_000)
                await asyncio.sleep(0)
                self.assertEqual(content.controls[0].controls[1].value, status)
                self.assertEqual(content.controls[1].value, 1.0)
                return {"status": "submitted"}

            self.updater.prepare_apk.side_effect = prepare
            self.native.install_apk.side_effect = install
            with patch.object(self.ui, "show_dialog", wraps=self.ui.show_dialog) as shown, \
                    patch.object(app.time, "monotonic", return_value=100.0):
                await action(None)

        asyncio.run(run())
        self.native.install_apk.assert_awaited_once()
        self.assertEqual(snapshots, [
            (0.25, "2.00 MB / 8.00 MB"), (1.0, "8.00 MB / 8.00 MB"),
            (0.15, "3.00 MB / 20.00 MB"), (1.0, "20.00 MB / 20.00 MB")])

    def test_cached_update_reports_cached_size_without_fake_download(self):
        value = envelope()
        value["payload"]["apk"]["size"] = 30_000_000
        self.updater.fetch_manifest.return_value = value
        action = self.install_action(value)

        async def install(*_):
            content = shown.call_args.args[1]
            self.assertEqual(content.controls[1].value, 1.0)
            self.assertEqual(content.controls[2].value, "已缓存 30.00 MB / 30.00 MB")
            return {"status": "submitted"}

        self.native.install_apk.side_effect = install
        with patch.object(self.ui, "show_dialog", wraps=self.ui.show_dialog) as shown:
            asyncio.run(action(None))
        self.native.install_apk.assert_awaited_once()

    def test_download_failure_closes_progress_and_does_not_install(self):
        action = self.install_action()
        self.updater.prepare_apk.side_effect = ValueError("连接中断")
        asyncio.run(action(None))
        self.native.install_apk.assert_not_awaited()
        self.assertFalse(self.ui._installing_mobile_update)
        self.assertIn("连接中断", self.ui.show_snack.call_args.args[0])

    def test_delta_size_is_shown_before_download_and_failure_requires_separate_consent(self):
        value = envelope()
        value["payload"]["apk"]["size"] = 20_000_000
        self.updater.fetch_manifest.return_value = value
        self.updater.apk_download_plan = MagicMock(return_value={
            "kind": "delta", "download_size": 3_000_000, "apk_size": 20_000_000})
        action = self.install_action(value)
        dialog = self.page._dialogs.controls[-1]
        self.assertIn("3.00 MB 更新", dialog.content.controls[-1].value)
        self.updater.prepare_apk.assert_not_called()
        self.updater.prepare_apk.side_effect = [
            update_client.FullApkFallbackRequired(20_000_000),
            Path(self.scratch.name) / "prepared.apk"]
        asyncio.run(action(None))
        self.native.install_apk.assert_not_awaited()
        self.assertFalse(self.ui._installing_mobile_update)
        self.assertEqual(self.updater.prepare_apk.call_count, 1)
        self.assertEqual(self.updater.prepare_apk.call_args.kwargs, {})
        fallback = self.page._dialogs.controls[-1]
        self.assertEqual(fallback.title.value, "更新未完成")
        self.assertIn("尚未开始", fallback.content.value)
        self.assertIn("20.00 MB", fallback.content.value)
        self.assertEqual([button.content for button in fallback.actions],
                         ["稍后", "重试更新", "允许整包更新"])
        asyncio.run(fallback.actions[-1].on_click(None))
        self.assertEqual(self.updater.prepare_apk.call_count, 2)
        self.assertEqual(self.updater.prepare_apk.call_args.kwargs,
                         {"allow_full_fallback": True})
        self.native.install_apk.assert_awaited_once()

    def test_full_plan_discloses_full_size_before_download(self):
        self.updater.apk_download_plan = MagicMock(return_value={
            "kind": "full", "download_size": 120_000_000, "apk_size": 120_000_000})
        self.install_action()
        dialog = self.page._dialogs.controls[-1]
        self.assertIn("120.00 MB 完整更新包", dialog.content.controls[-1].value)
        self.updater.prepare_apk.assert_not_called()

    def test_first_publication_with_compatible_runtime_uses_real_hot_path_not_installer(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from test_update_client import Fixture
        directory = Path(self.scratch.name) / "first-publication"
        directory.mkdir()
        fixture = Fixture(directory, rsa.generate_private_key(public_exponent=65537, key_size=2048))
        installed = fixture.make_apk("installed.apk")
        fixture.engine.set_runtime(installed)
        target = fixture.make_apk("new.apk", code=b"MARKER='new UI only'\n")
        published = fixture.publisher.publish(target, "first-publication")
        self.ui.api.base_url = fixture.engine.server_url
        self.ui._hybrid_updater = fixture.engine
        self.run_check(silent=True)
        self.native.install_apk.assert_not_awaited()
        self.ui.call_api.assert_not_awaited()
        self.assertEqual(fixture.engine.state()["pending"]["hot_id"],
                         published["payload"]["hot"]["id"])
        downloads = [url for url, _ in fixture.calls if "/artifact/" in url]
        self.assertEqual(len(downloads), 1)
        self.assertFalse(any(url.endswith((".apk", ".jdp")) for url in downloads))

    def test_disconnect_during_manifest_fetch_never_shows_dialog_or_snackbar(self):
        def disconnect():
            self.ui.stop()
            return envelope(enabled=False)
        self.updater.fetch_manifest.side_effect = disconnect
        self.run_check()
        self.ui.show_snack.assert_not_called()
        self.ui.call_api.assert_not_awaited()

    def test_main_does_not_confirm_logged_in_placeholder_as_successful_hot_start(self):
        self.ui.session["phone"] = "13800000000"
        self.ui._startup_access_ready = False
        self.ui._startup_access_checking = False

        async def run():
            task = asyncio.create_task(app.main(self.page))
            try:
                await asyncio.sleep(0.03)
                confirm.assert_not_called()
                self.assertTrue(any(handler.__name__ == "_check_startup_account"
                                    for handler, _args, _kwargs in self.page.scheduled))
                self.assertFalse(any(handler.__name__ == "_confirm_update_start"
                                     for handler, _args, _kwargs in self.page.scheduled))
                startup = next(task for task in self.page.scheduled
                               if task[0].__name__ == "_check_startup_account")
                await startup[0](*startup[1], **startup[2])
                confirmation = next(task for task in self.page.scheduled
                                    if task[0].__name__ == "_confirm_update_start")
                await confirmation[0](*confirmation[1], **confirmation[2])
                confirm.assert_called_once_with(self.ui.store.root)
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        with patch.object(app, "MobileUI", return_value=self.ui), \
                patch.object(boot, "confirm_started", return_value="") as confirm:
            asyncio.run(run())

    def test_main_confirms_auth_ui_after_real_mount(self):
        with patch.object(app, "MobileUI", return_value=self.ui), \
                patch.object(boot, "confirm_started", return_value="") as confirm:
            asyncio.run(app.main(self.page))
            confirm.assert_not_called()
            confirmation = next(task for task in self.page.scheduled
                                if task[0].__name__ == "_confirm_update_start")
            asyncio.run(confirmation[0](*confirmation[1], **confirmation[2]))
        confirm.assert_called_once_with(self.ui.store.root)
        self.assertTrue(self.page.controls)


if __name__ == "__main__":
    unittest.main()
