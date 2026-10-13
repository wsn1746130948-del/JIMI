"""Android package metadata, system installation and selectable launcher icons."""

from typing import Any

import flet as ft


@ft.control("JimiUpdateNative")
class UpdateNative(ft.Service):
    """Use Android package metadata, PackageInstaller and launcher alias settings.

    ``submitted`` means the verified APK reached a system installation session.
    It does not mean installation finished. Reconcile ``install_status`` with
    the actual installed package and its source hash after the app next opens.
    """

    async def installed_package(self) -> dict[str, Any]:
        result = await self._invoke_method("installed_package", timeout=15)
        if not isinstance(result, dict):
            return {"available": False, "reason": "invalid_native_result"}
        return result

    async def install_apk(self, path: str, expected_sha256: str) -> dict[str, Any]:
        if not isinstance(path, str) or not path:
            raise ValueError("path must be a non-empty string")
        if (not isinstance(expected_sha256, str) or len(expected_sha256) != 64
                or any(c not in "0123456789abcdefABCDEF" for c in expected_sha256)):
            raise ValueError("expected_sha256 must contain exactly 64 hex digits")
        result = await self._invoke_method("install_apk", {
            "path": path, "expected_sha256": expected_sha256.lower(),
        }, timeout=600)
        if not isinstance(result, dict) or result.get("status") not in {
            "submitted", "permission_required", "unsupported",
        }:
            return {"status": "unsupported", "reason": "invalid_native_result"}
        return result

    async def install_status(self) -> dict[str, Any]:
        result = await self._invoke_method("install_status", timeout=15)
        if not isinstance(result, dict):
            return {"available": False, "reason": "invalid_native_result"}
        return result

    async def launcher_icon_state(self) -> dict[str, Any]:
        """Read Android's persisted launcher alias selection, without changing it."""
        result = await self._invoke_method("launcher_icon_state", timeout=15)
        return self._launcher_result(result)

    async def set_launcher_icon(self, icon: str) -> dict[str, Any]:
        """Select ``classic`` or ``cat`` without restarting the application."""
        if not isinstance(icon, str) or icon not in {"classic", "cat"}:
            raise ValueError("icon must be classic or cat")
        result = await self._invoke_method("set_launcher_icon", {"icon": icon}, timeout=15)
        return self._launcher_result(result)

    @staticmethod
    def _launcher_result(result: Any) -> dict[str, Any]:
        if (not isinstance(result, dict)
                or not isinstance(result.get("available"), bool)
                or (result.get("available") and (not isinstance(result.get("icon"), str)
                    or result.get("icon") not in {"classic", "cat"}))):
            return {"available": False, "reason": "invalid_native_result"}
        return result
