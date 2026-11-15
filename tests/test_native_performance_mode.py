# 测试阅读说明：本文件覆盖“原生性能模式能力和状态传递”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Native performance preferences are optional, typed, bounded service calls."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from test_ui_versions import app


class NativePerformanceModeTests(unittest.TestCase):
    def make_service(self):
        return app.liquid_design.native_controls()[2]()

    def test_one_native_call_carries_plain_theme_or_optional_glass_hint(self):
        service = self.make_service()
        for enabled, warm in ((True, False), (True, True), (False, False)):
            with self.subTest(enabled=enabled, warm=warm), patch.object(
                    type(service), "_invoke_method", new=AsyncMock(
                        return_value={"supported": True, "enabled": enabled}
                    )) as invoke:
                result = asyncio.run(service.set_performance_mode(
                    enabled, warm_glass=warm, timeout=1.5))
                self.assertEqual(result["enabled"], enabled)
                invoke.assert_awaited_once_with("set_performance_mode", {
                    "enabled": enabled, "warm_glass": warm,
                }, timeout=1.5)

    def test_invalid_preferences_never_reach_the_native_channel(self):
        service = self.make_service()
        with patch.object(type(service), "_invoke_method", new=AsyncMock()) as invoke:
            for enabled, warm, timeout in (
                (1, False, 1), (False, 1, 1), (True, False, 0),
                (True, False, float("nan")), (True, False, float("inf")),
            ):
                with self.assertRaises(ValueError):
                    asyncio.run(service.set_performance_mode(
                        enabled, warm_glass=warm, timeout=timeout))
            invoke.assert_not_called()

    def test_old_client_response_is_not_a_success_claim(self):
        service = self.make_service()
        with patch.object(type(service), "_invoke_method", new=AsyncMock(
                return_value=None)):
            self.assertEqual(asyncio.run(service.set_performance_mode(True)),
                             {"supported": False})


if __name__ == "__main__":
    unittest.main()
