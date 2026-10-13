import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from jimi_update_native import UpdateNative


class UpdateNativeContractTests(unittest.TestCase):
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
