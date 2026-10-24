"""Offline Plus allowance presentation; UI reads snapshots but never consumes."""

from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

import flet as ft
import test_ui_versions as support
from test_ai_catalog_mobile import catalog


def limited_state(**changes):
    return {"limited": True, "is_plus": False, "remaining": 8, "total": 10,
            "used": 2, "reset_at": 1900000000, "expires_at": None,
            "needs_sync": False, "error": None, **changes}


class PlusMobileUITests(unittest.TestCase):
    setUp = support.UIVersionTests.setUp
    make_ui = support.UIVersionTests.make_ui

    def configured_ui(self, version="legacy", **state_changes):
        ui = self.make_ui(version, seeded=True)
        ui._ai_release = catalog()
        ui._ai_release["profiles"][1]["plus_only"] = True
        state = limited_state(**state_changes)

        def snapshot(profile_id=None):
            selected = profile_id or ui._selected_ai_model_id()
            if selected != "deepseek-pro":
                return dict(state, limited=False)
            return dict(state, limited=not state["is_plus"])

        ui._plus_quota_state = Mock(side_effect=snapshot)
        return ui, state

    def preferences(self, ui):
        with patch.object(ui, "show_secondary", wraps=ui.show_secondary) as opened:
            ui.open_search_preferences_page()
        view = opened.call_args.args[0]
        groups = [control for control in support.walk(view) if isinstance(control, ft.RadioGroup)]
        return view, groups[0], groups[1]

    @staticmethod
    def choose(group, value):
        group.value = value
        group.on_change(SimpleNamespace(control=group))

    def test_four_themes_show_plus_tag_and_selecting_a_limited_model_opens_count_hint(self):
        for version in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(version=version):
                ui, _ = self.configured_ui(version)
                _, engines, models = self.preferences(ui)
                radios = [control for control in support.walk(models) if isinstance(control, ft.Radio)]
                self.assertEqual([radio.label for radio in radios], ["日常助手", "深度思考 · Plus专享"])
                self.assertTrue(all(radio.data is None for radio in radios))
                with patch.object(ui, "show_dialog") as show, patch.object(ui, "_run_ai") as infer:
                    self.choose(models, "deepseek-pro")
                self.assertEqual(engines.value, "baidu")
                self.assertEqual(ui._selected_ai_model_id(), "deepseek-pro")
                self.assertEqual(show.call_args.args[0], "Plus 专享")
                content_labels = support.labels(show.call_args.args[1])
                self.assertIn("8 / 10", content_labels)
                self.assertIn("剩余提问次数", content_labels)
                self.assertTrue(any("下次重置：" in value for value in content_labels))
                self.assertFalse(any("%" in value for value in content_labels))
                infer.assert_not_called()
                self.urlopen.assert_not_called()

    def test_plus_users_and_ordinary_models_have_no_allowance_prompt_or_notice(self):
        ui, state = self.configured_ui()
        _, _, models = self.preferences(ui)
        with patch.object(ui, "show_dialog") as show:
            self.choose(models, "fixture-deepseek")
            self.assertFalse(ui._build_ai_quota_notice(register=False).visible)
            state.update(is_plus=True, expires_at=time.time() + 86400)
            self.choose(models, "deepseek-pro")
            ui._show_plus_quota_hint()
            self.assertFalse(ui._build_ai_quota_notice(register=False).visible)
        show.assert_not_called()

    def test_zero_remaining_and_reset_time_are_explicit(self):
        ui, _ = self.configured_ui(remaining=0, used=10)
        self.assertTrue(ui._select_ai_model("deepseek-pro"))
        with patch.object(ui, "show_dialog") as show:
            ui._show_plus_quota_hint()
        labels = support.labels(show.call_args.args[1])
        self.assertIn("0 / 10", labels)
        self.assertIn("本周期体验次数已用完", labels)
        self.assertTrue(any(value.startswith("下次重置：") for value in labels))

    def test_unknown_or_corrupt_state_does_not_invent_zero_counts(self):
        ui, state = self.configured_ui(remaining=None, total=None, needs_sync=True)
        ui._select_ai_model("deepseek-pro")
        with patch.object(ui, "show_dialog") as show:
            ui._show_plus_quota_hint()
        labels = support.labels(show.call_args.args[1])
        self.assertIn("请联网同步体验次数", labels)
        self.assertFalse(any("/" in value for value in labels))
        state.update(needs_sync=False, error="本地次数记录暂不可读")
        with patch.object(ui, "show_dialog") as show:
            ui._show_plus_quota_hint()
        self.assertIn(state["error"], support.labels(show.call_args.args[1]))
        self.assertEqual(ui._build_ai_quota_notice(register=False).content.value, state["error"])

    def test_ai_loading_error_and_conversation_show_and_refresh_the_same_allowance(self):
        ui, state = self.configured_ui()
        ui._select_ai_model("deepseek-pro")
        ui.ai_context = [{"role": "user", "content": "测试"}, {"role": "assistant", "content": "回答喵"}]
        for display in (lambda: ui.show_ai_loading("测试"), lambda: ui.show_ai_error("测试错误"), ui.show_ai_conversation):
            with self.subTest(display=display):
                display()
                self.assertTrue(ui._ai_quota_notice.visible)
                self.assertIn("8 / 10", ui._ai_quota_label.value)
                state["remaining"] = 7
                ui._refresh_plus_quota_ui()
                self.assertIn("7 / 10", ui._ai_quota_label.value)
                state.update(is_plus=True, expires_at=time.time() + 86400)
                ui._refresh_plus_quota_ui()
                self.assertFalse(ui._ai_quota_notice.visible)
                self.assertFalse(ui._ai_quota_label.visible)
                state.update(is_plus=False, expires_at=None, remaining=8)

    def test_preference_refresh_hides_quota_when_plus_is_granted(self):
        ui, state = self.configured_ui()
        ui._select_ai_model("deepseek-pro")
        view, _, _ = self.preferences(ui)
        notice = next(control for control in support.walk(view)
                      if isinstance(control, ft.Container) and isinstance(control.content, ft.Text)
                      and "8 / 10" in str(control.content.value))
        self.assertTrue(notice.visible)
        state.update(is_plus=True, expires_at=time.time() + 86400)
        ui._refresh_plus_quota_ui()
        self.assertFalse(notice.visible)

    def test_granting_plus_dismisses_only_the_tracked_allowance_dialog(self):
        ui, state = self.configured_ui()
        ui._select_ai_model("deepseek-pro")
        dialog = SimpleNamespace(open=True, update=Mock())
        with patch.object(ui, "show_dialog", return_value=dialog):
            ui._show_plus_quota_hint()
        state.update(is_plus=True, expires_at=time.time() + 86400)
        with patch.object(ui, "close_dialog") as close:
            ui._refresh_plus_quota_ui()
        self.assertFalse(dialog.open)
        dialog.update.assert_called_once()
        close.assert_not_called()

    def test_expiring_plus_restores_quota_and_clears_validity_in_all_themes(self):
        for version in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(version=version):
                ui, state = self.configured_ui(version, is_plus=True, expires_at=time.time() + 86400)
                ui._select_ai_model("deepseek-pro")
                view, _, _ = self.preferences(ui)
                validity = next(control for control in support.walk(view)
                                if isinstance(control, ft.Text) and str(control.value).startswith("Plus有效期至 "))
                self.assertTrue(validity.visible)
                self.assertEqual(validity.size, 12)
                self.assertFalse(ui._build_ai_quota_notice(register=False).visible)
                with patch.object(ui, "show_dialog") as show:
                    ui._show_plus_quota_hint()
                show.assert_not_called()

                state.update(is_plus=False, expires_at=time.time() - 1, remaining=4, used=6)
                ui._refresh_plus_quota_ui()
                self.assertFalse(validity.visible)
                self.assertEqual(validity.value, "")
                notice = next(control for control in support.walk(view)
                              if isinstance(control, ft.Container) and isinstance(control.content, ft.Text)
                              and "4 / 10" in str(control.content.value))
                self.assertTrue(notice.visible)
                with patch.object(ui, "show_dialog") as show:
                    ui._show_plus_quota_hint()
                labels = support.labels(show.call_args.args[1])
                self.assertIn("4 / 10", labels)
                self.assertFalse(any(value.startswith("Plus有效期至 ") for value in labels))
                self.assertIn("联系管理员开通Plus，有效期内可不限次数使用。", labels)

    def test_missing_plus_expiry_does_not_leave_a_validity_message(self):
        ui, state = self.configured_ui(is_plus=True, expires_at=time.time() + 86400)
        ui._select_ai_model("deepseek-pro")
        view, _, _ = self.preferences(ui)
        validity = next(control for control in support.walk(view)
                        if isinstance(control, ft.Text) and str(control.value).startswith("Plus有效期至 "))
        # The core returns non-Plus for legacy enabled records without an expiry.
        state.update(is_plus=False, expires_at=None)
        ui._refresh_plus_quota_ui()
        self.assertFalse(validity.visible)
        self.assertEqual(validity.value, "")
        self.assertTrue(ui._build_ai_quota_notice(register=False).visible)
        with patch.object(ui, "show_dialog") as show:
            ui._show_plus_quota_hint()
        self.assertIn("8 / 10", support.labels(show.call_args.args[1]))

    def test_failed_selection_and_stale_controls_do_not_open_quota_hints(self):
        ui, _ = self.configured_ui()
        _, _, models = self.preferences(ui)
        with patch.object(ui, "_select_ai_model", return_value=False), \
                patch.object(ui, "show_dialog") as show, patch.object(ui, "show_snack") as snack:
            self.choose(models, "deepseek-pro")
        show.assert_not_called()
        snack.assert_called_once()
        self.assertEqual(models.value, "fixture-deepseek")
        ui._secondary_stack[-1]["closing"] = True
        with patch.object(ui, "_select_ai_model") as select, patch.object(ui, "show_dialog") as show:
            self.choose(models, "deepseek-pro")
        select.assert_not_called()
        show.assert_not_called()

    def test_closing_or_other_account_ai_notice_is_not_refreshed(self):
        ui, state = self.configured_ui()
        ui._select_ai_model("deepseek-pro")
        ui.show_ai_loading("测试")
        original = ui._ai_quota_label.value
        state["remaining"] = 2
        ui._secondary_stack[-1]["closing"] = True
        ui._refresh_plus_quota_ui()
        self.assertEqual(ui._ai_quota_label.value, original)
        ui._secondary_stack[-1]["closing"] = False
        ui.session["phone"] = "another-account"
        ui._refresh_plus_quota_ui()
        self.assertEqual(ui._ai_quota_label.value, original)


if __name__ == "__main__":
    unittest.main()
