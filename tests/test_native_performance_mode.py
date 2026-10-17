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
