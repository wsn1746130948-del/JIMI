# 测试阅读说明：本文件覆盖“居中圆角提示框”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Centered tips remain separate from modal navigation and do not absorb input."""
import unittest
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, labels


class CenterTips(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    async def test_single_preview_tip_replaces_old_tip_and_preserves_dialog(self):
        ui = self.make_ui("legacy")
        dialog = ui.show_dialog("确认", ft.Text("保留"))
        ui.show_snack("第一条")
        first = ui.page.scheduled[-1][0]
        ui.show_snack("第二条", True)
        current = ui._tip_layer
        self.assertIsInstance(current, ft.TransparentPointer)
        self.assertEqual(current.content.alignment, ft.Alignment.CENTER)
        self.assertEqual(current.content.content.bgcolor, ui.palette.danger)
        self.assertIn("第二条", labels(current))
        with patch.object(app.asyncio, "sleep", new=AsyncMock()):
            await first()
            self.assertIn(current, ui.page.overlay)
            await ui.page.scheduled[-1][0]()
            self.assertNotIn(current, ui.page.overlay)
        self.assertIs(ui.page._dialogs.controls[-1], dialog)

    async def test_native_neutral_tip_owns_no_dialog_and_is_removed_on_stop(self):
        ui = self.make_ui("liquid")
        app.liquid_design.native_controls()
        ui._center_tip_ready = True
        ui.show_snack("请打开支付宝扫码付款", neutral=True)
        tip = ui._tip_layer
        self.assertEqual(tip._c, "JimiCenterTip")
        self.assertEqual(tip.content.border_radius, 22)
        self.assertEqual(tip.content.bgcolor, "#D9DADF")
        ui.stop()
        self.assertNotIn(tip, ui.page.overlay)
