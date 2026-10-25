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

    async def show_welcome(self, path: str, edition: str, *, replay: bool = False) -> dict[str, Any]:
        """Show a local first-use movie; Android owns the real start button."""
        if not isinstance(path, str) or not path or not isinstance(edition, str) or not edition:
            raise ValueError("path and edition must be non-empty strings")
        if type(replay) is not bool:
            raise ValueError("replay must be a boolean")
        result = await self._invoke_method("show_welcome", {
            "path": path, "edition": edition, "replay": replay,
        }, timeout=2)
        if (not isinstance(result, dict) or type(result.get("available")) is not bool
                or (result["available"] and type(result.get("shown")) is not bool)):
            return {"available": False, "reason": "invalid_native_result"}
        return result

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

    async def clear_browser_cache(self) -> dict[str, Any]:
        """Explicitly clear shared WebView resource cache, preserving web data.

        Android provides neither a completion callback nor a trustworthy byte
        count. Unmeasured browser bytes must never inflate the storage total.
        """
        result = await self._invoke_method("clear_browser_cache", timeout=15)
        if (not isinstance(result, dict) or type(result.get("available")) is not bool
                or (result["available"] and (result.get("cache_cleared") is not True
                    or result.get("bytes_measured") is not False
                    or type(result.get("reclaimed_bytes")) is not int
                    or result["reclaimed_bytes"] != 0))):
            return {"available": False, "reason": "invalid_native_result"}
        return result

    async def cache_storage_info(self) -> dict[str, Any]:
        """Inspect Android's private cache roots without reading or deleting data.

        File lengths are a changing snapshot, not measured reclaimed space.
        Older installed APKs can lack this optional method after a Python update.
        """
        try:
            result = await self._invoke_method("cache_storage_info", timeout=15)
        except Exception:
            return {"available": False, "reason": "native_cache_unavailable"}
        if not isinstance(result, dict) or type(result.get("available")) is not bool:
            return {"available": False, "reason": "invalid_native_result"}
        if result["available"]:
            roots = result.get("cache_roots")
            valid_roots = (isinstance(roots, list) and 1 <= len(roots) <= 32 and all(
                isinstance(root, str) and root.startswith("/") and "\\" not in root
                and "\0" not in root and all(part not in {"", ".", ".."} for part in root.split("/")[1:])
                for root in roots))
            if (not valid_roots or len(set(roots)) != len(roots)
                    or type(result.get("total_bytes")) is not int or result["total_bytes"] < 0
                    or type(result.get("failed_files")) is not int or result["failed_files"] < 0):
                return {"available": False, "reason": "invalid_native_result"}
        return result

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
