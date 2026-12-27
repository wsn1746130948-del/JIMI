# 测试阅读说明：本文件覆盖“我的页面Plus入口及会员标志”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline membership branding in every mobile presentation and native bridge."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, labels, walk
import jimi_compose_ui as compose


class PlusMineEntryTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    @staticmethod
    def membership(ui, *, enabled=True, expires_at=1900000100):
        ui._plus_states[ui._cache_scope()] = {
            "status": {"schema": 1, "phone": ui.phone, "enabled": enabled,
                       "free_question_limit": 5, "policy_id": "fixture-policy",
                       "reset_seconds": 0, "reset_anchor": None,
                       "server_time": 1900000000, "used": 0, "device_used": 0,
                       "plus_question_limit": 0, "plus_used": 0, "plus_device_used": 0,
                       "expires_at": expires_at},
            "clock_offset": 0,
        }

    def test_four_themes_put_the_brand_entry_after_update_before_version_and_policies(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                self.membership(ui, enabled=False)
                view = ui.build_mine_page()
                values = labels(view)
                self.assertEqual(values.count("JIMI"), 1)
                footer = next(value for value in values if value.startswith("JIMI · "))
                self.assertLess(values.index("软件更新"), values.index("JIMI"))
                self.assertLess(values.index("JIMI"), values.index(footer))
                self.assertLess(values.index(footer), values.index("用户协议与隐私政策"))
                self.assertFalse(any("UID" in value for value in values))
                entry = ui.plus_menu_card()
                self.assertEqual(labels(entry), ["JIMI", "Plus"])
                self.assertFalse(any(isinstance(control, ft.Icon) for control in walk(entry)))
                self.assertEqual(ui._mine_plus_badge.bgcolor.upper(), "#D9DADF")
                self.assertEqual(ui._mine_plus_badge.content.color.upper(), "#202124")
                self.assertFalse(ui._mine_plus_badge.visible)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_four_themes_refresh_badges_at_exact_expiry_without_rebuilding_profile(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style), patch.object(app.time, "time", return_value=1900000000):
                ui = self.make_ui(style)
                self.membership(ui, expires_at=1900000010)
                ui.build_mine_page()
                profile = ui._mine_profile_card
                original_row = profile.content
                original_account = original_row.controls[1].content.controls[1]
                badge = ui._mine_plus_badge
                self.assertTrue(badge.visible)
                ui.session["nickname"] = "昵称已更新"
                with patch.object(profile, "update"):
                    ui._refresh_mine_profile()
                self.assertIs(profile.content, original_row)
                self.assertIs(original_row.controls[1].content.controls[1], original_account)
                self.assertEqual(ui._mine_profile_name.value, "昵称已更新")
                with patch.object(app.time, "time", return_value=1900000010):
                    ui._refresh_plus_quota_ui()
                self.assertIs(ui._mine_plus_badge, badge)
                self.assertFalse(badge.visible)
                self.membership(ui, enabled=False)
                ui._refresh_plus_quota_ui()
                self.assertFalse(badge.visible)
        self.urlopen.assert_not_called()

    def test_brand_entry_uses_the_existing_plus_page_callback(self):
        ui = self.make_ui()
        with patch.object(ui, "open_plus_page") as opened:
            entry = ui.plus_menu_card()
            click = next(control for control in walk(entry)
                         if callable(getattr(control, "on_click", None)))
            click.on_click(SimpleNamespace(control=click))
            opened.assert_called_once_with()

    def test_exhausting_plus_allowance_does_not_hide_a_valid_membership_badge(self):
        with patch.object(app.time, "time", return_value=1900000000):
            ui = self.make_ui()
            self.membership(ui, expires_at=1900000100)
            quota = ui._quota_state_for_profile({"plus_only": True})
            self.assertTrue(quota["limited"])
            self.assertEqual(quota["remaining"], 0)
            ui.build_mine_page()
            self.assertTrue(ui._mine_plus_badge.visible)

    def test_native_model_contains_only_membership_boolean_and_routes_plus_with_bounds(self):
        with patch.object(app.time, "time", return_value=1900000000):
            ui = self.make_ui()
            self.membership(ui, expires_at=1900000010)
            ui._compose_primary_ready = True
            ui._mount_scene_host()
            ui.show_primary("mine", animate=False)
            controller = ui._compose_primary
            model = controller.model()
            self.assertIs(model["plus_active"], True)
            self.assertEqual([key for key in model if key.startswith("plus")], ["plus_active"])
            serialized = json.dumps(model).lower()
            for forbidden in ("api_key", "qr_code", "payment_qr", "expires_at"):
                self.assertNotIn(forbidden, serialized)
            with patch.object(ui, "open_plus_page") as opened:
                asyncio.run(controller.action(SimpleNamespace(payload=json.dumps({
                    "generation": controller.generation, "name": "plus",
                    "payload": {"bounds": [18, 540, 354, 60]},
                }))))
                opened.assert_called_once_with()
            self.assertEqual(ui._last_press_source["top"], 540)
            with patch.object(app.time, "time", return_value=1900000010):
                compose.sync(ui)
                self.assertIs(json.loads(controller.control.model)["plus_active"], False)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
