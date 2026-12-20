# 测试阅读说明：本文件覆盖“搜索偏好中的模型设置”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline coverage of search preferences and account-scoped model controls."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch

import flet as ft
import jimi_assistant_voice_prefs as speech_prefs
import test_ui_versions as support
from test_ai_catalog_mobile import catalog


class AIModelPreferencesTests(unittest.TestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    def open_preferences(self, version="legacy", configured=True):
        ui = self.make_ui(version, seeded=True)
        if configured:
            ui._ai_release = catalog()
        with patch.object(ui, "show_secondary", wraps=ui.show_secondary) as opened:
            ui.open_search_preferences_page()
        view = opened.call_args.args[0]
        groups = [node for node in support.walk(view) if isinstance(node, ft.RadioGroup)]
        self.assertEqual(len(groups), 2)
        return ui, view, groups[0], groups[1]

    @staticmethod
    def choose(group, value):
        group.value = value
        group.on_change(SimpleNamespace(control=group))

    def test_four_themes_show_named_preference_sections_and_administrator_names(self):
        for version in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(version=version):
                ui, view, engines, models = self.open_preferences(version)
                sections = next(node for node in support.walk(view) if isinstance(node, ft.ListView))
                self.assertEqual(len(sections.controls), 3)
                summary = sections.controls[-1]
                labels = support.labels(summary)
                buttons = [c for c in support.walk(summary) if isinstance(c, ft.TextButton)]
                labels += [c.content for c in buttons if isinstance(c.content, str)]
                self.assertCountEqual(labels, ["增强个性化推荐", "更多"])
                link = next(c for c in support.walk(summary) if isinstance(c, ft.Text) and c.value == "更多")
                red, green, blue = bytes.fromhex(link.color.removeprefix("#"))
                self.assertGreater(blue, max(red, green))
                self.assertFalse(any(isinstance(c, ft.Switch) for c in support.walk(summary)))
                self.assertIn("搜索引擎", support.labels(sections.controls[0]))
                self.assertIn("AI模型", support.labels(sections.controls[1]))
                self.assertEqual([radio.label for radio in support.walk(engines) if isinstance(radio, ft.Radio)],
                                 ["百度", "Edge（必应）"])
                radios = [node for node in support.walk(models) if isinstance(node, ft.Radio)]
                self.assertEqual([radio.label for radio in radios], ["日常助手", "深度思考"])
                self.assertEqual({radio.value for radio in radios}, {"fixture-deepseek", "deepseek-pro"})
                self.assertTrue(all(radio.data is None for radio in radios))
                self.assertNotIn("sk-offline", repr([(radio.label, radio.value, radio.data) for radio in radios]))
                self.assertEqual(models.value, "fixture-deepseek")
                self.urlopen.assert_not_called()

    def test_model_and_engine_choices_persist_independently_without_reopening(self):
        ui, _, engines, models = self.open_preferences()
        entry = ui._secondary_stack[-1]
        with patch.object(ui, "show_secondary") as reopen:
            self.choose(models, "deepseek-pro")
            self.assertEqual(ui._selected_ai_model_id(), "deepseek-pro")
            self.assertEqual(ui.store.settings.get("web_search_engine", "baidu"), "baidu")
            self.choose(engines, "bing")
            self.assertEqual(ui.store.settings["web_search_engine"], "bing")
            self.assertEqual(ui._selected_ai_model_id(), "deepseek-pro")
            self.assertIs(ui._secondary_stack[-1], entry)
            reopen.assert_not_called()
        self.assertEqual(ui.store._read(ui.store.settings_path, {})["ai_model_choices"][ui._cache_scope()],
                         "deepseek-pro")

    def test_model_save_failure_restores_selection_and_reports_it(self):
        ui, _, _, models = self.open_preferences()
        with patch.object(ui.store, "save_settings", side_effect=OSError("disk full")), \
             patch.object(ui, "show_snack") as snack:
            self.choose(models, "deepseek-pro")
        self.assertEqual(models.value, "fixture-deepseek")
        self.assertEqual(ui._selected_ai_model_id(), "fixture-deepseek")
        snack.assert_called_once_with("AI模型偏好保存失败，请检查存储空间", True)

    def test_late_event_for_a_removed_model_cannot_leave_a_stale_selection(self):
        ui, _, _, models = self.open_preferences()
        ui._ai_release = catalog("removed")
        ui._ai_release["profiles"] = ui._ai_release["profiles"][:1]
        with patch.object(ui, "_select_ai_model") as save:
            self.choose(models, "deepseek-pro")
        save.assert_not_called()
        self.assertEqual(models.value, "fixture-deepseek")

    def test_new_catalog_refreshes_only_models_and_empty_catalog_has_a_clear_state(self):
        ui, _, engines, models = self.open_preferences()
        self.choose(engines, "bing")
        entry = ui._secondary_stack[-1]
        updated = catalog("renamed")
        updated["profiles"][0]["name"] = "管理员更名的助手"
        updated["profiles"] = updated["profiles"][:1]
        ui._ai_release = updated
        with patch.object(ui, "show_secondary") as reopen:
            ui._search_preferences_ai_refresh()
            self.assertEqual([radio.label for radio in support.walk(models) if isinstance(radio, ft.Radio)],
                             ["管理员更名的助手"])
            self.assertEqual(engines.value, "bing")
            self.assertIs(ui._secondary_stack[-1], entry)
            ui._ai_release = {"schema": 2, "revision": "empty", "profiles": [], "default_id": ""}
            ui._search_preferences_ai_refresh()
            self.assertIn("暂无可用的AI模型", support.labels(models))
            self.assertTrue(models.disabled)
            self.assertEqual(models.value, "")
            reopen.assert_not_called()

    def test_stale_closed_or_other_account_controls_cannot_save_or_refresh(self):
        for state in ("closing", "closed", "account", "transition", "banned", "stopped"):
            with self.subTest(state=state):
                ui, _, _, models = self.open_preferences()
                if state == "closing":
                    ui._secondary_stack[-1]["closing"] = True
                elif state == "closed":
                    ui._secondary_stack = []
                elif state == "account":
                    ui.session["phone"] = "13900000000"
                elif state == "transition":
                    ui._secondary_closing = True
                elif state == "banned":
                    ui._full_account_ban = {"mode": "full", "message": "封禁"}
                else:
                    ui._stopped = True
                with patch.object(ui, "_select_ai_model") as select, \
                     patch.object(ui, "_ai_model_options") as options:
                    self.choose(models, "deepseek-pro")
                    ui._search_preferences_ai_refresh()
                    select.assert_not_called()
                    options.assert_not_called()

    def test_bundled_provider_is_visible_before_any_configuration_download(self):
        _, _, _, models = self.open_preferences(configured=False)
        radios = [node for node in support.walk(models) if isinstance(node, ft.Radio)]
        self.assertEqual([(radio.value, radio.label) for radio in radios], [("__builtin_zhipu__", "智谱")])
        self.assertEqual(models.value, "__builtin_zhipu__")

    def test_oxygen_voice_chooser_is_independent_and_scoped_to_the_account(self):
        ui = self.make_ui("liquid", seeded=True)
        ui.store.settings["edition"] = "oxygen"
        ui._speech_config = {"name": "语音", "voices": ["Vivian", "Ono Anna", "Cherry"]}
        with patch.object(ui, "show_secondary", wraps=ui.show_secondary) as opened:
            ui.open_search_preferences_page()
        groups = [node for node in support.walk(opened.call_args.args[0]) if isinstance(node, ft.RadioGroup)]
        voices = groups[-1]
        self.assertEqual([(r.value, r.label) for r in voices.content.controls],
                         [("Vivian", "十三"), ("Ono Anna", "小野杏"), ("Cherry", "芊悦")])
        self.assertEqual(voices.value, "Vivian")
        self.assertFalse(speech_prefs.auto_enabled(ui))
        self.choose(voices, "Ono Anna")
        self.assertEqual(speech_prefs.get_voice(ui), "Ono Anna")
        self.assertFalse(speech_prefs.auto_enabled(ui))
        self.assertTrue(speech_prefs.set_auto(ui, True))
        prefs = ui.store._read(ui.store.settings_path, {})["assistant_read_aloud"]
        self.assertEqual(prefs[ui._cache_scope()], {"voice": "Ono Anna", "cloud_auto": True})
        with patch.object(ui.store, "save_settings", side_effect=OSError), patch.object(ui, "show_snack"):
            self.choose(voices, "Vivian")
        self.assertEqual(voices.value, "Ono Anna")
        local = ui.store.settings["assistant_read_aloud"][ui._cache_scope()]
        for old, expected in (("Ono_Anna", "Ono Anna"), ("Cherry", "Cherry"), ("Retired", "Vivian")):
            local["voice"] = old
            self.assertEqual(speech_prefs.get_voice(ui), expected)
        ui.session["phone"] = "13900000000"
        self.choose(voices, "Vivian")
        self.assertEqual(speech_prefs.get_voice(ui), "Vivian")
        self.assertFalse(speech_prefs.auto_enabled(ui))

    def test_unconfigured_cloud_and_switch_refresh_existing_preferences(self):
        ui = self.make_ui("new", seeded=True)
        ui.store.settings["edition"] = "oxygen"
        with patch.object(ui, "show_secondary", wraps=ui.show_secondary) as opened:
            ui.open_search_preferences_page()
        view = opened.call_args.args[0]
        self.assertIn("暂无可用的云端语音模型", support.labels(view))
        self.assertFalse(speech_prefs.set_voice(ui, "Vivian"))
        ui._speech_config = {"name": "朗读服务", "voices": ["nova", "alloy"]}
        ui._search_preferences_ai_refresh()
        radios = [node for node in support.walk(view) if isinstance(node, ft.Radio)]
        self.assertEqual([r.label for r in radios[-2:]], ["nova", "alloy"])
        self.assertEqual(speech_prefs.get_voice(ui), "nova")
        self.assertTrue(speech_prefs.set_voice(ui, "alloy"))
        ui._speech_config = None
        ui._search_preferences_ai_refresh()
        self.assertEqual(speech_prefs.get_voice(ui), "")
        self.assertIn("暂无可用的云端语音模型", support.labels(view))


if __name__ == "__main__":
    unittest.main()
