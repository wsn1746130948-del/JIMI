# 测试阅读说明：本文件覆盖“test_service”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from jimi_update_native import UpdateNative


class UpdateNativeContractTests(unittest.TestCase):
    def test_assistant_playback_sends_only_the_clip_path_and_command(self):
        service = UpdateNative()
        path = "/private/chat_media/assistant_speech/clip.wav"
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.return_value = {"available": True, "playing": True}
            for action in ("open", "pause", "play", "state", "stop"):
                with self.subTest(action=action):
                    state = asyncio.run(service.assistant_audio(path, action))
                    self.assertTrue(state["available"])
                    invoke.assert_awaited_with("assistant_audio", {"path": path, "action": action}, timeout=5)
            with self.assertRaises(ValueError):
                asyncio.run(service.assistant_audio(path, "synthesize"))
            self.assertEqual(invoke.await_count, 5)

    def test_missing_assistant_audio_does_not_block_chat_playback_or_dictation(self):
        service = UpdateNative()
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.side_effect = [TimeoutError(), {"playing": True}, {"text": "测试"}]
            self.assertFalse(asyncio.run(service.assistant_audio("/clip.wav", "open"))["available"])
            self.assertTrue(asyncio.run(service.chat_audio_open("/message.wav"))["playing"])
            self.assertEqual(asyncio.run(service.voice_transcribe("/message.wav"))["text"], "测试")
            self.assertEqual([call.args[0] for call in invoke.await_args_list],
                             ["assistant_audio", "chat_audio_open", "voice_transcribe"])

    def test_local_question_bridge_passes_one_plain_prompt_and_falls_back(self):
        service = UpdateNative()
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            model = "models/minimind2/Q4-MiniMind2.gguf"
            self.assertEqual(asyncio.run(service.generate_local_question("/arbitrary.gguf", "动漫续集", 7)), "")
            self.assertEqual(asyncio.run(service.generate_local_question(model, "漫" * 641, 7)), "")
            invoke.assert_not_awaited()
            invoke.return_value = {"text": " 下一季有什么看点？ "}
            self.assertEqual(asyncio.run(service.generate_local_question(model, "动漫续集", 7, "下一季")),
                             "下一季有什么看点？")
            invoke.assert_awaited_once_with("minimind_generate", {
                "model_path": model, "prompt": "动漫续集", "seed": 7, "prefix": "下一季", "choices": []}, timeout=45)
            invoke.return_value = {"choice": 1, "text": ""}
            choices = ["有哪些歌曲？", "下一季有什么看点？"]
            self.assertEqual(asyncio.run(service.rank_local_question(model, "动漫续集", choices, 7)), {"choice": 1, "text": ""})
            invoke.return_value = {"available": False}
            self.assertEqual(asyncio.run(service.generate_local_question(model, "动漫续集", 7)), "")
            invoke.side_effect = TimeoutError()
            self.assertEqual(asyncio.run(service.generate_local_question(model, "动漫续集", 7)), "")

    def test_installed_app_system_access_keeps_prompt_status_and_settings_separate(self):
        service = UpdateNative()
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            self.assertEqual(asyncio.run(service.request_installed_app_access(consent=False)), "unavailable")
            invoke.assert_not_awaited()
            for status in ("granted", "not_required", "denied", "blocked", "unavailable"):
                with self.subTest(status=status):
                    invoke.return_value = {"status": status}
                    self.assertEqual(asyncio.run(service.installed_app_access_status()), status)
                    self.assertEqual(invoke.await_args.args, ("installed_app_access_status",))
                    self.assertEqual(asyncio.run(service.request_installed_app_access(consent=True)), status)
                    self.assertEqual(invoke.await_args.args, ("request_installed_app_access", {"consent": True}))
            invoke.return_value = {"opened": True}
            self.assertTrue(asyncio.run(service.open_installed_app_settings()))
            self.assertEqual(invoke.await_args.args, ("open_installed_app_settings",))
            for response in (None, {"available": False}, {"opened": "true"}, {"status": "ok"}):
                with self.subTest(response=response):
                    invoke.return_value = response
                    self.assertEqual(asyncio.run(service.installed_app_access_status()), "unavailable")
                    self.assertFalse(asyncio.run(service.open_installed_app_settings()))
            invoke.side_effect = RuntimeError("old shell")
            self.assertEqual(asyncio.run(service.installed_app_access_status()), "unavailable")
            self.assertEqual(asyncio.run(service.request_installed_app_access(consent=True)), "unavailable")
            self.assertFalse(asyncio.run(service.open_installed_app_settings()))

    def test_installed_app_scan_is_independent_and_distinguishes_unavailable_from_empty(self):
        service = UpdateNative()
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            self.assertIsNone(asyncio.run(service.installed_app_preferences(consent=False)))
            invoke.assert_not_awaited()
            invoke.return_value = {"scores": {"games": .4, "game_moba": .25, "game_honor_of_kings": .5,
                                               "private.package": 1, "game_unknown_title": 1, "music": True}}
            self.assertEqual(asyncio.run(service.installed_app_preferences(consent=True)),
                             {"games": .4, "game_moba": .25, "game_honor_of_kings": .5})
            invoke.assert_awaited_once_with("installed_app_preferences", {"consent": True}, timeout=5)
            invoke.return_value = {"scores": {}}
            self.assertEqual(asyncio.run(service.installed_app_preferences(consent=True)), {})
            invoke.return_value = {"available": False}
            self.assertIsNone(asyncio.run(service.installed_app_preferences(consent=True)))

    def test_app_usage_access_requires_consent_and_exposes_only_category_scores(self):
        service = UpdateNative()
        since = 1_797_000_000_000
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            self.assertEqual(asyncio.run(service.app_usage_preferences(consent=False, since_ms=since)), {})
            self.assertEqual(asyncio.run(service.app_usage_preferences(consent=True)), {})
            invoke.assert_not_awaited()
            invoke.return_value = {
                "games": .4, "music": float("nan"), "video": True, "package_name": "private.app",
                "slot:evening:app_weread": .6, "slot:19:14:app_weread": 1, "slot:morning:private.app": .9,
                "slot:morning:app_weread": float("inf"), "slot:night:app_weread": False,
            }
            self.assertEqual(asyncio.run(service.app_usage_preferences(consent=True, since_ms=since)),
                             {"games": .4, "slot:evening:app_weread": .6})
            invoke.assert_awaited_once_with("app_usage_preferences", {"consent": True, "since_ms": since}, timeout=15)
            invoke.return_value = {"scores": {"slot:evening:app_weread": .6, "app_weread": .3}}
            self.assertEqual(asyncio.run(service.installed_app_preferences(consent=True)), {"app_weread": .3})
            invoke.return_value = {"status": "granted"}
            self.assertEqual(asyncio.run(service.app_usage_status()), "granted")
            invoke.return_value = {"opened": True}
            self.assertTrue(asyncio.run(service.open_app_usage_settings()))
            invoke.return_value = {}
            self.assertEqual(asyncio.run(service.app_usage_preferences(consent=True, since_ms=since)), {})
            invoke.return_value = {"available": False}
            self.assertIsNone(asyncio.run(service.app_usage_preferences(consent=True, since_ms=since)))
            invoke.return_value = {"available": False, "status": "denied"}
            with self.assertRaises(PermissionError):
                asyncio.run(service.app_usage_preferences(consent=True, since_ms=since))
            invoke.side_effect = RuntimeError("old shell")
            self.assertEqual(asyncio.run(service.app_usage_status()), "unavailable")
            self.assertIsNone(asyncio.run(service.app_usage_preferences(consent=True, since_ms=since)))
            self.assertFalse(asyncio.run(service.open_app_usage_settings()))

    def test_recent_app_bridge_filters_expired_private_and_preconsent_topics(self):
        since = 5_000_000
        with patch("jimi_update_native.service.time.time", return_value=6000), \
                patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.return_value = {"games": .5, "recent": {"game_honor_of_kings": 5_700_000,
                "music": 4_990_000, "video": 6_000_001, "private.package": 5_900_000}}
            result = asyncio.run(UpdateNative().app_usage_preferences(consent=True, since_ms=since, recent_only=True))
            self.assertEqual(result, {"recent": {"game_honor_of_kings": 5_700_000}})
            invoke.assert_awaited_once_with("app_usage_preferences",
                                            {"consent": True, "since_ms": since, "recent_only": True}, timeout=15)

    def test_attachment_viewer_and_composer_capabilities_fall_back_on_old_clients(self):
        service = UpdateNative()
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.return_value = {"available": True, "revision": 1}
            self.assertTrue(asyncio.run(service.chat_composer_capabilities())["available"])
            self.assertEqual(invoke.call_args.kwargs, {"timeout": 1})
            invoke.return_value = {"available": True, "opened": True}
            self.assertTrue(asyncio.run(service.chat_attachment_open("/private/chat_media/a.wav", "audio/wav", "语音"))["opened"])
            self.assertEqual(invoke.call_args.args, ("chat_attachment_open", {
                "path": "/private/chat_media/a.wav", "mime": "audio/wav", "title": "语音"}))
            invoke.side_effect = RuntimeError("old client")
            self.assertFalse(asyncio.run(service.chat_composer_capabilities())["available"])
            self.assertFalse(asyncio.run(service.chat_attachment_open("/private/a", "text/plain", "name"))["available"])
            self.assertFalse(asyncio.run(service.chat_attachment_stop())["available"])

    def test_private_channel_only_configures_account_or_starts_an_invitation(self):
        service = UpdateNative()
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.return_value = {"available": True}
            self.assertEqual(asyncio.run(service.private_chat_configure(server_url="http://fixture.invalid",
                account="100", nickname="诗", friends={"200":"云"}, credential="scoped")), {"available":True})
            self.assertEqual(invoke.call_args.args, ("private_chat_configure", {
                "server_url":"http://fixture.invalid", "account":"100", "nickname":"诗",
                "friends":{"200":"云"}, "credential":"scoped"}))
            self.assertTrue(asyncio.run(service.private_chat_invite("200"))["available"])
            self.assertEqual(invoke.call_args.args, ("private_chat_invite", {"peer":"200"}))
            invoke.return_value = {"available": "yes"}
            self.assertFalse(asyncio.run(service.private_chat_invite("200"))["available"])

    def test_background_receipt_passes_only_explicit_scoped_configuration(self):
        service = UpdateNative()
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.return_value = {"available": True, "credential_ready": True, "enabled": False}
            result = asyncio.run(service.background_messages_configure(
                False, base_url="http://127.0.0.1:5000/", phone="000",
                token="opaque-read-only-credential", cursor="17",
                active_conversation="friend:222", visible=True))
            self.assertTrue(result["credential_ready"])
            self.assertEqual(invoke.call_args.args, ("background_messages_configure", {
                "enabled": False, "base_url": "http://127.0.0.1:5000", "phone": "000",
                "token": "opaque-read-only-credential", "cursor": "17",
                "active_conversation": "friend:222", "visible": True, "clear": False,
            }))
            asyncio.run(service.background_messages_configure(False, clear=True))
            self.assertNotIn("token", invoke.call_args.args[1])
            self.assertTrue(invoke.call_args.args[1]["clear"])
            invoke.reset_mock()
            for arguments in (
                {"enabled": 1}, {"enabled": True}, {"enabled": True, "clear": True},
                {"enabled": False, "base_url": "http://user:password@host"},
                {"enabled": False, "base_url": "http://host:invalid"},
                {"enabled": False, "token": "credential\nheader"},
                {"enabled": False, "cursor": 23},
            ):
                with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                    asyncio.run(service.background_messages_configure(**arguments))
            invoke.assert_not_awaited()

    def test_background_receipt_handles_older_native_clients_and_settings(self):
        service = UpdateNative()
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.side_effect = RuntimeError("method unavailable")
            for call in (service.background_messages_state,
                         service.background_messages_request_permission,
                         service.background_messages_pending_click):
                self.assertFalse(asyncio.run(call())["available"])
            invoke.side_effect = None
            invoke.return_value = {"available": True, "opened": True}
            for kind in ("notifications", "incoming", "service", "autostart", "battery"):
                self.assertTrue(asyncio.run(service.background_messages_open_settings(kind))["opened"])
                self.assertEqual(invoke.call_args.args, ("background_messages_open_settings", {"kind": kind}))
            invoke.reset_mock()
            with self.assertRaises(ValueError):
                asyncio.run(service.background_messages_open_settings("unrelated"))
            invoke.assert_not_awaited()

    def test_cache_info_is_read_only_and_validates_android_roots_and_counts(self):
        service = UpdateNative()
        valid = {"available": True, "cache_roots": ["/data/user/0/com.jimi/cache", "/storage/emulated/0/Android/data/com.jimi/cache"],
                 "total_bytes": 12345, "failed_files": 0}
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.return_value = valid
            self.assertEqual(asyncio.run(service.cache_storage_info()), valid)
            self.assertEqual(invoke.call_args.args, ("cache_storage_info",))
            self.assertEqual(invoke.call_args.kwargs, {"timeout": 15})
            invalid = [None, {}, {"available": 1}, {"available": True},
                       {**valid, "cache_roots": ["/"]}, {**valid, "cache_roots": ["relative/cache"]},
                       {**valid, "cache_roots": ["/cache/../files"]}, {**valid, "cache_roots": ["/cache/./images"]},
                       {**valid, "cache_roots": ["/cache\\images"]}, {**valid, "cache_roots": ["/cache\0bad"]},
                       {**valid, "cache_roots": ["/cache/"]}, {**valid, "cache_roots": ["//cache"]},
                       {**valid, "cache_roots": ["/cache", "/cache"]}, {**valid, "cache_roots": [None]},
                       {**valid, "cache_roots": "/cache"}, {**valid, "cache_roots": []},
                       {**valid, "cache_roots": [f"/cache/{n}" for n in range(33)]}, {**valid, "total_bytes": -1},
                       {**valid, "total_bytes": True}, {**valid, "total_bytes": 1.5},
                       {**valid, "failed_files": False}, {**valid, "failed_files": -1}]
            for value in invalid:
                with self.subTest(value=value):
                    invoke.return_value = value
                    self.assertEqual(asyncio.run(service.cache_storage_info()),
                                     {"available": False, "reason": "invalid_native_result"})
            invoke.return_value = {"available": False, "reason": "native_plugin_missing"}
            self.assertEqual(asyncio.run(service.cache_storage_info()), invoke.return_value)
            invoke.side_effect = RuntimeError("older Flutter service has no method")
            self.assertFalse(asyncio.run(service.cache_storage_info())["available"])

    def test_welcome_is_local_optional_and_validates_native_success(self):
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.return_value = {"available": True, "shown": True}
            self.assertTrue(asyncio.run(UpdateNative().show_welcome("/private/film.mp4", "jimi-welcome"))["shown"])
            self.assertEqual(invoke.call_args.args, ("show_welcome", {
                "path": "/private/film.mp4", "edition": "jimi-welcome", "replay": False}))
            for value in (None, {}, {"available": True}, {"available": True, "shown": "yes"}):
                invoke.return_value = value
                self.assertFalse(asyncio.run(UpdateNative().show_welcome("/private/film.mp4", "jimi-welcome"))["available"])
            invoke.reset_mock()
            for path, edition, replay in (("", "jimi", False), ("/p.mp4", "", False), ("/p.mp4", "jimi", 1)):
                with self.assertRaises(ValueError):
                    asyncio.run(UpdateNative().show_welcome(path, edition, replay=replay))
            invoke.assert_not_awaited()

    def test_browser_cache_uses_only_explicit_resource_cache_method_and_no_guessed_bytes(self):
        service = UpdateNative()
        valid = {"available": True, "cache_cleared": True,
                 "bytes_measured": False, "reclaimed_bytes": 0}
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.return_value = valid
            self.assertEqual(asyncio.run(service.clear_browser_cache()), valid)
            self.assertEqual(invoke.call_args.args, ("clear_browser_cache",))
            self.assertEqual(invoke.call_args.kwargs, {"timeout": 15})
            for result in (None, {}, {"available": True},
                           {**valid, "reclaimed_bytes": 1024},
                           {**valid, "bytes_measured": True},
                           {**valid, "reclaimed_bytes": False}):
                invoke.return_value = result
                self.assertEqual(asyncio.run(service.clear_browser_cache()),
                                 {"available": False, "reason": "invalid_native_result"})
            invoke.return_value = {"available": False, "reason": "native_plugin_missing"}
            self.assertEqual(asyncio.run(service.clear_browser_cache()), invoke.return_value)

    def test_service_methods_and_hash_normalization(self):
        service = UpdateNative()
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.return_value = {"available": True, "source_path": "/data/app/base.apk"}
            self.assertTrue(asyncio.run(service.installed_package())["available"])
            self.assertEqual(invoke.call_args.args, ("installed_package",))
            invoke.return_value = {"status": "submitted", "session_id": 1}
            self.assertEqual(asyncio.run(service.install_apk("/private.apk", "A" * 64))["status"], "submitted")
            self.assertEqual(invoke.call_args.args[1]["expected_sha256"], "a" * 64)
            invoke.return_value = {"available": True, "status": "success"}
            self.assertEqual(asyncio.run(service.install_status())["status"], "success")

    def test_install_cannot_claim_completion(self):
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.return_value = {"status": "success"}
            value = asyncio.run(UpdateNative().install_apk("/private.apk", "a" * 64))
            self.assertEqual(value, {"status": "unsupported", "reason": "invalid_native_result"})

    def test_invalid_hash_never_reaches_native(self):
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            for value in ["", "a" * 63, "g" * 64, None]:
                with self.assertRaises(ValueError):
                    asyncio.run(UpdateNative().install_apk("/private.apk", value))
            invoke.assert_not_called()

    def test_launcher_selection_reads_actual_native_state_and_preserves_failures(self):
        service = UpdateNative()
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            invoke.return_value = {"available": True, "icon": "cat", "consistent": True}
            self.assertEqual(asyncio.run(service.launcher_icon_state())["icon"], "cat")
            self.assertEqual(invoke.call_args.args, ("launcher_icon_state",))
            invoke.return_value = {"available": True, "icon": "classic", "changed": True}
            self.assertTrue(asyncio.run(service.set_launcher_icon("classic"))["changed"])
            self.assertEqual(invoke.call_args.args, ("set_launcher_icon", {"icon": "classic"}))
            invoke.return_value = {"available": False, "reason": "launcher_aliases_missing"}
            self.assertEqual(asyncio.run(service.set_launcher_icon("cat")), invoke.return_value)

    def test_invalid_launcher_selection_never_reaches_native(self):
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            for value in ["", "new", None, 1, []]:
                with self.assertRaises(ValueError):
                    asyncio.run(UpdateNative().set_launcher_icon(value))
            invoke.assert_not_called()

    def test_malformed_native_launcher_result_cannot_claim_success(self):
        with patch.object(UpdateNative, "_invoke_method", new_callable=AsyncMock) as invoke:
            for value in [None, "cat", {}, {"available": True, "icon": "unknown"},
                          {"available": True, "icon": []}]:
                invoke.return_value = value
                self.assertEqual(asyncio.run(UpdateNative().launcher_icon_state()),
                                 {"available": False, "reason": "invalid_native_result"})


if __name__ == "__main__":
    unittest.main()
