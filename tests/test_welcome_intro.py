# 测试阅读说明：本文件覆盖“首次使用欢迎视频和开始使用交接”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""First-use film is optional; no production account/server is involved."""
import asyncio
import hashlib
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import ft, walk

from jimi_welcome import WELCOME_EDITION, show_startup_welcome


class WelcomeIntroTests(unittest.TestCase):
    def make_ui(self, platform="android"):
        native = SimpleNamespace(show_welcome=AsyncMock(return_value={"available": True, "shown": True}))
        ui = SimpleNamespace(page=SimpleNamespace(platform=platform), _stopped=False,
            phone="13800000000", server="http://127.0.0.1:1", _startup_access_ready=True,
            _full_account_ban=None, _policy_gate_visible=False, _policy_pending=lambda: False,
            _app_icon_service=lambda: native, native=native)
        ui._cache_scope = lambda: hashlib.sha256(f"{ui.server}\n{ui.phone}".encode()).hexdigest()
        return ui

    def test_first_use_requests_local_movie_with_release_and_private_account_key(self):
        ui = self.make_ui()
        with patch("jimi_update_boot.asset_path", return_value="D:/private/intro/jimi-welcome.mp4"), \
                patch("jimi_welcome.Path.is_file", return_value=True):
            self.assertTrue(asyncio.run(show_startup_welcome(ui)))
            self.assertFalse(asyncio.run(show_startup_welcome(ui)))
            ui.native.show_welcome.assert_awaited_once()
            edition = ui.native.show_welcome.call_args.args[1]
            self.assertEqual(edition, f"{WELCOME_EDITION}_{ui._cache_scope()[:24]}")
            self.assertNotIn(ui.phone, edition)
            self.assertRegex(edition, r"^[a-zA-Z0-9_-]{1,64}$")
            self.assertNotEqual(edition, "jimi-welcome", "Old preview completion cannot hide the 1.0.0 welcome")
            self.assertEqual(ui.native.show_welcome.call_args.kwargs, {"replay": False})
            self.assertTrue(asyncio.run(show_startup_welcome(ui, replay=True)))

    def test_new_account_has_own_welcome_and_restart_uses_same_completion_key(self):
        ui = self.make_ui()
        with patch("jimi_welcome.Path.is_file", return_value=True):
            asyncio.run(show_startup_welcome(ui))
            first = ui.native.show_welcome.call_args.args[1]
            ui.phone = "13900000000"
            asyncio.run(show_startup_welcome(ui))
            second = ui.native.show_welcome.call_args.args[1]
            self.assertNotEqual(first, second)
            ui.server = "http://127.0.0.1:2"
            asyncio.run(show_startup_welcome(ui))
            self.assertNotEqual(second, ui.native.show_welcome.call_args.args[1])
            restarted = self.make_ui()
            restarted.native.show_welcome.return_value = {"available": True, "shown": False, "reason": "already_seen"}
            self.assertFalse(asyncio.run(show_startup_welcome(restarted)))
            self.assertEqual(first, restarted.native.show_welcome.call_args.args[1])

    def test_auth_policy_and_ban_gates_do_not_consume_first_run(self):
        changes = ({"phone": ""}, {"_startup_access_ready": False},
                   {"_full_account_ban": {"mode": "full"}},
                   {"_policy_pending": lambda: True}, {"_policy_gate_visible": True})
        for change in changes:
            with self.subTest(change=change):
                ui = self.make_ui()
                for name, value in change.items():
                    setattr(ui, name, value)
                self.assertFalse(asyncio.run(show_startup_welcome(ui)))
                ui.native.show_welcome.assert_not_awaited()
                for name in change:
                    setattr(ui, name, getattr(self.make_ui(), name))
                with patch("jimi_welcome.Path.is_file", return_value=True):
                    self.assertTrue(asyncio.run(show_startup_welcome(ui)))

    def test_duplicate_mount_tasks_do_not_restart_the_movie(self):
        ui = self.make_ui()
        async def scenario():
            return await asyncio.gather(show_startup_welcome(ui), show_startup_welcome(ui))
        with patch("jimi_welcome.Path.is_file", return_value=True):
            self.assertEqual(asyncio.run(scenario()), [True, False])
        ui.native.show_welcome.assert_awaited_once()

    def test_busy_native_window_does_not_consume_another_account_welcome(self):
        ui = self.make_ui()
        ui.native.show_welcome.return_value = {"available": True, "shown": False, "reason": "welcome_in_progress"}
        with patch("jimi_welcome.Path.is_file", return_value=True):
            self.assertFalse(asyncio.run(show_startup_welcome(ui)))
            ui.native.show_welcome.return_value = {"available": True, "shown": True}
            self.assertTrue(asyncio.run(show_startup_welcome(ui)))

    def test_missing_asset_and_desktop_leave_original_startup_usable(self):
        for platform, exists in (("android", False), ("windows", True), ("ios", True)):
            ui = self.make_ui(platform)
            with patch("jimi_welcome.Path.is_file", return_value=exists):
                self.assertFalse(asyncio.run(show_startup_welcome(ui)))
            ui.native.show_welcome.assert_not_awaited()

    def test_unavailable_or_failed_native_player_does_not_break_startup(self):
        for value in ({"available": False}, {"available": True, "shown": False}, None):
            ui = self.make_ui()
            ui.native.show_welcome.return_value = value
            with patch("jimi_welcome.Path.is_file", return_value=True):
                self.assertFalse(asyncio.run(show_startup_welcome(ui)))
        for error in (TimeoutError(), RuntimeError("old native APK")):
            ui = self.make_ui()
            ui.native.show_welcome.side_effect = error
            with patch("jimi_welcome.Path.is_file", return_value=True):
                self.assertFalse(asyncio.run(show_startup_welcome(ui)))
        ui = self.make_ui()
        del ui.native.show_welcome
        with patch("jimi_welcome.Path.is_file", return_value=True):
            self.assertFalse(asyncio.run(show_startup_welcome(ui)))

    def test_stopped_ui_never_mounts_a_late_window(self):
        ui = self.make_ui()
        ui._stopped = True
        self.assertFalse(asyncio.run(show_startup_welcome(ui)))
        ui.native.show_welcome.assert_not_awaited()


class WelcomeEntryTests(unittest.TestCase):
    """Exercise actual cached-login, registration and access-gate entry paths."""
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def test_startup_wait_page_is_local_and_readable_in_each_theme(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            for dark in (False, True):
                with self.subTest(style=style, dark=dark):
                    ui = self.make_ui(style, dark=dark)
                    before = len(ui.page.scheduled)
                    screen = ui.build_startup_screen()
                    nodes = list(walk(screen))
                    texts = [node.value for node in nodes if isinstance(node, ft.Text)]
                    self.assertEqual(screen.data, "startup-wait-screen")
                    self.assertEqual(texts, ["JIMI", "正在准备"])
                    self.assertTrue(any(isinstance(node, ft.ProgressRing) for node in nodes))
                    self.assertFalse(any(isinstance(node, ft.Image) for node in nodes))
                    self.assertFalse(any(isinstance(node, ft.Icon) for node in nodes))
                    self.assertFalse(any(getattr(node, "gradient", None) is not None for node in nodes))
                    self.assertNotIn(ui.phone, texts)
                    self.assertEqual(len(ui.page.scheduled), before)

    def test_account_gate_shows_brand_page_until_existing_check_finishes(self):
        ui = self.make_ui("new")
        ui._startup_access_ready = False
        ui._startup_access_checking = False
        ui.call_api = AsyncMock(return_value={})
        ui.mount_shell = Mock()
        ui.page.scheduled.clear()
        ui.mount()
        self.assertTrue(any(getattr(node, "data", None) == "startup-wait-screen"
                            for node in walk(ui.page)))
        ui.mount_shell.assert_not_called()
        checks = [task for task in ui.page.scheduled if task[0].__name__ == "_check_startup_account"]
        self.assertEqual(len(checks), 1)
        asyncio.run(checks[0][0](*checks[0][1], **checks[0][2]))
        self.assertTrue(ui._startup_access_ready)
        ui.mount_shell.assert_called_once_with()

    def test_all_themes_paint_before_awaiting_log_and_native_preparation(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui.page.clean()
                visible = []
                def record(*_):
                    visible.append(any(getattr(node, "data", None) == "startup-wait-screen"
                                       for node in walk(ui.page)))
                ui.prepare_saved_ui = AsyncMock(side_effect=record)
                ui.prepare_page_motion = AsyncMock(side_effect=record)
                ui.mount = Mock()
                with patch.object(fixtures.app, "MobileUI", return_value=ui), \
                        patch.object(fixtures.app, "capture_flet_errors"), \
                        patch.object(fixtures.app.FeedbackLog, "started", side_effect=record):
                    asyncio.run(fixtures.app.main(ui.page))
                self.assertEqual(visible, [True, True])
                ui.mount.assert_called_once_with()

    @staticmethod
    def welcome_tasks(ui):
        return [task for task in ui.page.scheduled if task[0] is show_startup_welcome]

    def test_cached_login_prepares_main_before_scheduling_welcome(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui.call_api = AsyncMock(return_value={})
                self.assertFalse(self.welcome_tasks(ui))
                asyncio.run(ui._check_startup_account())
                self.assertTrue(ui._startup_access_ready)
                self.assertEqual(ui.active_tab, "chat")
                self.assertIsNotNone(ui.screen_host.content)
                self.assertTrue(ui._recommendation_banner.visible)
                self.assertEqual(len(self.welcome_tasks(ui)), 1)
                self.assertIs(self.welcome_tasks(ui)[0][1][0], ui)

    def test_registration_waits_for_successful_login_then_shows_new_account_film(self):
        ui = self.make_ui("new")
        ui.session = {"phone": "", "nickname": "", "avatar": "", "uid": ""}
        ui.policy_document = {"version": "offline-policy"}
        ui._registration_policy_version = "offline-policy"
        ui.show_snack = Mock()
        callbacks = {}
        original_button = ui.primary_button
        def remember_button(label, callback, **kwargs):
            callbacks[label] = callback
            return original_button(label, callback, **kwargs)
        with patch.object(ui, "primary_button", side_effect=remember_button):
            auth = ui.build_auth_screen()
            ui.page.clean()
            ui.page.add(auth)
            fields = {control.hint_text: control for control in walk(auth) if isinstance(control, ft.TextField)}
            fields["手机号"].value = "13900000001"
            fields["密码"].value = "offline-test-password"
            fields["昵称（注册时填写）"].value = "离线测试账号"
            toggle = next(control for control in walk(auth) if isinstance(control, ft.TextButton)
                          and control.content == "还没有账号？立即注册")
            toggle.on_click(None)
            ui.call_api = AsyncMock(side_effect=[{}, {
                "phone": "13900000001", "nickname": "离线测试账号", "uid": "offline-new-user",
                "policy_version": "offline-policy", "policy_required": False}])
            asyncio.run(callbacks["注册账号"]())
            self.assertFalse(self.welcome_tasks(ui), "Registration alone must not cover the login screen")
            fields["密码"].value = "offline-test-password"
            asyncio.run(callbacks["登录"]())
        self.assertEqual(ui.phone, "13900000001")
        self.assertTrue(ui._startup_access_ready)
        self.assertEqual(ui.active_tab, "chat")
        self.assertTrue(ui._recommendation_banner.visible)
        self.assertEqual(len(self.welcome_tasks(ui)), 1)
        native = SimpleNamespace(show_welcome=AsyncMock(return_value={"available": True, "shown": True}))
        with patch.object(ui, "_app_icon_service", return_value=native), \
                patch("jimi_welcome.Path.is_file", return_value=True):
            handler, args, kwargs = self.welcome_tasks(ui)[0]
            self.assertTrue(asyncio.run(handler(*args, **kwargs)))
        self.assertEqual(native.show_welcome.call_args.args[1], f"{WELCOME_EDITION}_{ui._cache_scope()[:24]}")

    def test_policy_gate_defers_welcome_until_main_is_accessible(self):
        ui = self.make_ui("new")
        ui._startup_access_ready = True
        ui._policy_target_version = "new-policy"
        ui._policy_accepted_version = ""
        ui.mount_shell()
        self.assertTrue(ui._policy_gate_visible)
        self.assertFalse(ui._recommendation_banner.visible)
        self.assertFalse(self.welcome_tasks(ui))
        ui._policy_accepted_version = "new-policy"
        ui.mount_shell()
        self.assertFalse(ui._policy_gate_visible)
        self.assertTrue(ui._recommendation_banner.visible)
        self.assertEqual(len(self.welcome_tasks(ui)), 1)
