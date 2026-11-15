# 测试阅读说明：本文件覆盖“帧耗时诊断收集与上限”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Opt-in native timing bridge contracts, without a device or network IO."""
import asyncio
import math
import unittest
from unittest.mock import AsyncMock, patch

from test_ui_versions import app


class LiquidFrameMetricsTests(unittest.TestCase):
    def setUp(self):
        _, _, self.service_type = app.liquid_design.native_controls()
        self.service = self.service_type()

    def test_start_and_stop_are_explicit_one_shot_native_requests(self):
        async def exercise():
            with patch.object(self.service_type, "_invoke_method", new_callable=AsyncMock,
                              return_value={"sample_count": 0}) as invoke:
                result = await self.service.start_frame_metrics(120, 600, timeout=5)
                self.assertEqual(result, {"sample_count": 0})
                invoke.assert_awaited_once_with("start_frame_metrics", {
                    "target_hz": 120, "max_samples": 600}, timeout=5)
                invoke.reset_mock()
                await self.service.frame_metrics()
                invoke.assert_awaited_once_with("frame_metrics", {"stop": True}, timeout=3.5)
                invoke.reset_mock()
                await self.service.frame_metrics(stop=False, timeout=4)
                invoke.assert_awaited_once_with("frame_metrics", {"stop": False}, timeout=4)
        asyncio.run(exercise())

    def test_invalid_arguments_never_cross_to_native(self):
        async def exercise():
            with patch.object(self.service_type, "_invoke_method", new_callable=AsyncMock) as invoke:
                for target in (True, None, "120", 0, -1, 241, math.nan, math.inf):
                    with self.subTest(target=target), self.assertRaises(ValueError):
                        await self.service.start_frame_metrics(target_hz=target)
                for size in (True, None, "240", 1.5, 0, 601):
                    with self.subTest(size=size), self.assertRaises(ValueError):
                        await self.service.start_frame_metrics(max_samples=size)
                for timeout in (True, None, "3.5", 0, -1, math.nan, math.inf):
                    with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                        await self.service.start_frame_metrics(timeout=timeout)
                    with self.assertRaises(ValueError):
                        await self.service.frame_metrics(timeout=timeout)
                with self.assertRaises(ValueError):
                    await self.service.frame_metrics(stop=1)
                invoke.assert_not_awaited()
        asyncio.run(exercise())

    def test_invalid_client_reply_is_unmeasured_not_success(self):
        async def exercise():
            for reply in (None, [], "120fps"):
                with patch.object(self.service_type, "_invoke_method", new_callable=AsyncMock,
                                  return_value=reply):
                    with self.assertRaises(RuntimeError):
                        await self.service.start_frame_metrics()
                    with self.assertRaises(RuntimeError):
                        await self.service.frame_metrics()
        asyncio.run(exercise())
