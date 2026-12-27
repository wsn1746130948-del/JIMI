# 测试阅读说明：本文件覆盖“原生玻璃能力缺失后的恢复”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Cold renderer failures must be retried and diagnosed, not called previews."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures


class LiquidCapabilityRecoveryTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def probe(self, *replies):
        ui = self.make_ui(prepared=False)
        ui._liquid_capability_service = SimpleNamespace(capabilities=AsyncMock(side_effect=replies))
        return ui, ui._liquid_capability_service.capabilities

    def test_cold_timeout_then_success_restores_saved_style(self):
        ui, probe = self.probe(TimeoutError("first shader compilation"),
                              {"available": True, "shader_ready": True})
        asyncio.run(ui.prepare_saved_ui())
        self.assertTrue(ui._liquid_ready)
        self.assertEqual(ui.ui_version, "liquid")
        self.assertEqual(probe.await_count, 2)
        self.assertEqual(ui._liquid_unavailable_reason, "")
        self.assertEqual(ui.store.settings["ui_version"], "liquid")
        self.urlopen.assert_not_called()

    def test_explicit_transient_failure_retries_once(self):
        ui, probe = self.probe(
            {"available": False, "shader_ready": False, "retryable": True, "reason": "GPU busy"},
            {"available": True, "shader_ready": True})
        self.assertTrue(asyncio.run(ui._ensure_liquid_renderer()))
        self.assertEqual(probe.await_count, 2)

    def test_definitive_failure_preserves_real_reason_without_retry(self):
        ui, probe = self.probe({"available": False, "shader_ready": False,
                               "retryable": False, "reason": "当前客户端没有启用 Impeller shader image filter"})
        self.assertFalse(asyncio.run(ui._ensure_liquid_renderer()))
        self.assertEqual(probe.await_count, 1)
        self.assertIn("Impeller", ui._liquid_unavailable_reason)
        self.assertNotIn("预览", ui._liquid_unavailable_reason)
        self.assertEqual(ui.ui_version, "new")

    def test_repeated_timeouts_are_bounded_and_keep_preferences(self):
        ui, probe = self.probe(TimeoutError(), TimeoutError())
        before = dict(ui.store.settings)
        asyncio.run(ui.prepare_saved_ui())
        self.assertEqual(probe.await_count, 2)
        self.assertIn("超时", ui._liquid_unavailable_reason)
        self.assertNotIn("预览", ui._liquid_unavailable_reason)
        self.assertFalse(ui._liquid_ready)
        self.assertEqual(ui.store.settings, before)

    def test_bridge_exception_is_not_misreported_as_unsupported_preview(self):
        ui, probe = self.probe(RuntimeError("Unknown service JimiLiquidCapability"))
        ui._compose_primary_ready = ui._compose_edge_to_edge_ready = True
        self.assertFalse(asyncio.run(ui._ensure_liquid_renderer()))
        self.assertEqual(probe.await_count, 1)
        self.assertIn("Unknown service", ui._liquid_unavailable_reason)
        self.assertNotIn("预览", ui._liquid_unavailable_reason)
        self.assertFalse(ui._compose_primary_ready)
        self.assertFalse(ui._compose_edge_to_edge_ready)

    def test_failed_probe_can_succeed_on_next_selection_and_clears_old_reason(self):
        ui, probe = self.probe({"available": False, "shader_ready": False, "reason": "GPU busy"},
                              {"available": True, "shader_ready": True})
        self.assertFalse(asyncio.run(ui._ensure_liquid_renderer()))
        self.assertTrue(ui._liquid_unavailable_reason)
        asyncio.run(ui.prepare_saved_ui())
        self.assertEqual(ui.ui_version, "liquid")
        self.assertEqual(ui._liquid_unavailable_reason, "")

    def test_invalid_reply_is_diagnosed_without_enabling_visuals(self):
        ui, probe = self.probe(None)
        self.assertFalse(asyncio.run(ui._ensure_liquid_renderer()))
        self.assertIn("渲染能力", ui._liquid_unavailable_reason)
        self.assertFalse(ui._liquid_ready)

    def test_native_probe_has_room_for_cold_shader_initialization(self):
        ui = self.make_ui(prepared=False)
        _, _, capability_type = fixtures.app.liquid_design.native_controls()
        service = capability_type()
        with patch.object(service, "_invoke_method", new_callable=AsyncMock,
                          return_value={"available": True, "shader_ready": True}) as invoke:
            asyncio.run(service.capabilities())
        self.assertGreaterEqual(invoke.await_args.kwargs["timeout"], 10)


if __name__ == "__main__":
    unittest.main()
