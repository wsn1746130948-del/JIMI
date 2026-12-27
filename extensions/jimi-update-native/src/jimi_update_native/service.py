# 维护说明（职责与约束）
# 系统能力的 Python 异步服务代理，将结构化参数发送给 jimi_update_native 并接收结果。
# 返回值既可能是成功也可能是不可用／取消；上层应区分这些状态，不能将调用完成等同于业务成功。

"""Android package metadata, system installation and selectable launcher icons."""

import time
from typing import Any, TypedDict
from urllib.parse import urlsplit

import flet as ft

# Only predefined content and activity topics can cross from the Android package/usage queries.
# Keep this small explicit set independent of the app's broader interest catalog.
APP_INTEREST_TOPICS = frozenset({
    "games", "video", "music", "game_genshin", "game_honor_of_kings", "game_star_rail",
    "game_minecraft", "game_arknights", "game_peacekeeper", "game_stardew",
    "game_open_world", "game_rpg", "game_moba", "game_turn_based", "game_sandbox",
    "game_strategy", "game_shooter", "game_simulation",
    "app_ebook_reading", "app_digital_drawing", "app_music_creation", "app_video_editing",
    "app_photo_editing", "app_instrument_practice", "app_podcasts", "app_stargazing", "app_office_documents",
    "app_weread", "app_ibispaint", "app_bandlab", "app_capcut", "app_pydroid", "app_duolingo",
    "app_apple_classical", "app_xiachufang", "app_bilibili", "app_qq_video", "app_iqiyi",
    "app_qq_music", "app_netease_music", "app_kugou",
    "tech_programming", "study_languages", "music_classical", "food_home", "food_baking",
    "sports_football", "sports_basketball", "travel_hiking",
})
_APP_USAGE_TOPICS = APP_INTEREST_TOPICS | {
    f"slot:{slot}:{topic}" for slot in ("night", "morning", "afternoon", "evening") for topic in APP_INTEREST_TOPICS
}


class RankedQuestion(TypedDict):
    """Normalized native reply. A choice of -1 leaves selection to the caller."""
    choice: int
    text: str


@ft.control("JimiUpdateNative")
class UpdateNative(ft.Service):
    """Use Android package metadata, PackageInstaller and launcher alias settings.

    ``submitted`` means the verified APK reached a system installation session.
    It does not mean installation finished. Reconcile ``install_status`` with
    the actual installed package and its source hash after the app next opens.
    """

    on_message_click: ft.EventHandler[ft.Event["UpdateNative"]] | None = None

    async def secure_groups(self, action: str, scope: str = "", **options) -> dict:
        if action not in {"supported", "open", "erase", "cancel", "sweep", "residue-scan", "residue-clean"}:
            raise ValueError("未知加密群操作")
        try:
            result = await self._invoke_method("secure_groups", {"action": action, "scope": scope, **options}, timeout=45)
        except Exception:
            return {"available": False}
        return result if isinstance(result, dict) and type(result.get("available")) is bool else {"available": False}

    async def oxygen_grant(self, scope: str, action: str, token: str = "") -> str:
        arguments = {"scope": scope, "action": action, "token": token}
        try:
            result = await self._invoke_method("oxygen_grant", arguments, timeout=5)
            if (action == "load" and isinstance(result, dict)
                    and result.get("available") is False and "token" in result):
                # A temporarily locked keystore keeps the encrypted bytes intact.
                result = await self._invoke_method("oxygen_grant", arguments, timeout=5)
        except Exception:
            return ""
        return result["token"] if isinstance(result, dict) and isinstance(result.get("token"), str) else ""

    async def chat_composer_capabilities(self) -> dict:
        try:
            result = await self._invoke_method("chat_composer_capabilities", timeout=1)
            if isinstance(result, dict) and result.get("available") is True and result.get("revision") == 1:
                return result
        except Exception:
            pass
        return {"available": False, "reason": "chat_composer_unavailable"}

    async def chat_attachment_open(self, path: str, mime: str, title: str) -> dict:
        try:
            result = await self._invoke_method("chat_attachment_open", {
                "path": path, "mime": mime, "title": title}, timeout=30)
            if isinstance(result, dict) and type(result.get("available")) is bool:
                return result
        except Exception:
            pass
        return {"available": False, "reason": "attachment_viewer_unavailable"}

    async def chat_attachment_stop(self) -> dict:
        try:
            result = await self._invoke_method("chat_attachment_stop", timeout=3)
            if isinstance(result, dict):
                return result
        except Exception:
            pass
        return {"available": False}

    async def weather_location(self, request_permission: bool = False) -> dict:
        """Obtain one approximate foreground fix, with explicit permission when requested."""
        try:
            value = await self._invoke_method("weather_location", {"request_permission": request_permission}, timeout=85)
            return value if isinstance(value, dict) else {"available": False, "reason": "native_unavailable"}
        except Exception:
            return {"available": False, "reason": "native_unavailable"}

    async def weather_location_cancel(self) -> None:
        try:
            await self._invoke_method("weather_location_cancel", timeout=3)
        except Exception:
            pass

    async def weather_location_settings(self, location_service: bool = False) -> dict:
        try:
            return await self._invoke_method("weather_location_settings", {"location_service": location_service}, timeout=3)
        except Exception:
            return {"available": False}

    @staticmethod
    def _installed_access_result(value: Any) -> str:
        status = value.get("status") if isinstance(value, dict) else None
        return status if status in ("granted", "not_required", "denied", "blocked", "unavailable") else "unavailable"

    async def installed_app_access_status(self) -> str:
        """Check the device's installed-app permission without opening a prompt."""
        try:
            result = await self._invoke_method("installed_app_access_status", timeout=5)
        except Exception:
            return "unavailable"
        return self._installed_access_result(result)

    async def request_installed_app_access(self, *, consent: bool) -> str:
        """Allow time for the foreground system permission dialog to finish."""
        if consent is not True:
            return "unavailable"
        try:
            result = await self._invoke_method("request_installed_app_access", {"consent": True}, timeout=125)
        except Exception:
            return "unavailable"
        return self._installed_access_result(result)

    async def open_installed_app_settings(self) -> bool:
        """Open this app's permission settings after an explicit user action."""
        try:
            result = await self._invoke_method("open_installed_app_settings", timeout=5)
        except Exception:
            return False
        return isinstance(result, dict) and result.get("opened") is True

    async def installed_app_preferences(self, *, consent: bool) -> dict[str, float] | None:
        """Return on-device category scores, including an empty successful query."""
        if consent is not True:
            return None
        try:
            result = await self._invoke_method("installed_app_preferences", {"consent": True}, timeout=5)
        except Exception:
            return None
        scores = result.get("scores") if isinstance(result, dict) else None
        return self._app_category_scores(scores) if isinstance(scores, dict) else None

    @staticmethod
    def _app_category_scores(values: dict, *, usage=False) -> dict[str, float]:
        return {
            key: float(score)
            for key in (_APP_USAGE_TOPICS if usage else APP_INTEREST_TOPICS)
            if type(score := values.get(key)) in (int, float) and 0 < score <= 1
        }

    async def app_usage_status(self) -> str:
        try:
            value = await self._invoke_method("app_usage_status", timeout=3)
        except Exception:
            return "unavailable"
        status = value.get("status") if isinstance(value, dict) else None
        return status if status in ("granted", "denied") else "unavailable"

    async def open_app_usage_settings(self) -> bool:
        """Launch the Android settings page from an explicit foreground action."""
        try:
            value = await self._invoke_method("open_app_usage_settings", timeout=3)
        except Exception:
            return False
        return isinstance(value, dict) and value.get("opened") is True

    async def app_usage_preferences(self, *, consent: bool, since_ms: int = 0,
                                    recent_only: bool = False) -> dict | None:
        """An empty map is a successful empty read. None means the read failed."""
        if consent is not True or type(since_ms) is not int or since_ms <= 0:
            return {}
        try:
            arguments = {"consent": True, "since_ms": since_ms}
            if recent_only:
                arguments["recent_only"] = True
            value = await self._invoke_method("app_usage_preferences", arguments, timeout=15)
        except Exception:
            return None
        if not isinstance(value, dict):
            return None
        if value.get("available") is False:
            if value.get("status") == "denied":
                raise PermissionError("App usage permission was revoked")
            return None
        scores = {} if recent_only else self._app_category_scores(value, usage=True)
        if isinstance(recent := value.get("recent"), dict):
            now = int(time.time() * 1000)
            floor = max(since_ms, now - 30 * 60_000)
            approved = {topic: stamp for topic, stamp in recent.items() if topic in APP_INTEREST_TOPICS
                        and type(stamp) is int and floor <= stamp <= now}
            if approved:
                scores["recent"] = approved
        return scores

    # 语音气泡的无对话框播放：Python 只发命令并轮询状态，不接收音频帧或进度回调。
    async def chat_audio_open(self, path: str) -> dict:
        result = await self._audio("chat_audio_open", {"path": path}, timeout=5)
        return result

    async def chat_audio_command(self, action: str, position: int = 0) -> dict:
        if action not in {"play", "pause", "seek", "stop"}:
            raise ValueError("不支持的语音播放操作")
        return await self._audio("chat_audio_command", {"action": action, "position": int(position)}, timeout=5)

    async def chat_audio_state(self) -> dict:
        return await self._audio("chat_audio_state", timeout=3)

    async def generate_local_question(self, model_path: str, prompt: str, seed: int, prefix: str = "") -> str:
        """Generate one suggestion on this Android device. An empty result allows fallback."""
        return (await self.rank_local_question(model_path, prompt, [], seed, prefix))["text"]

    async def rank_local_question(self, model_path: str, prompt: str, choices: list[str] | tuple[str, ...],
                                  seed: int, prefix: str = "") -> RankedQuestion:
        """Return the local model's selected candidate index and its independently completed wording."""
        empty: RankedQuestion = {"choice": -1, "text": ""}
        if (model_path != "models/minimind2/Q4-MiniMind2.gguf" or not prompt or len(prompt.encode("utf-8")) > 1920
                or len(prefix.encode("utf-8")) > 96 or not isinstance(choices, (list, tuple)) or len(choices) > 3
                or any(not isinstance(v, str) or not v or len(v.encode("utf-8")) > 288 for v in choices)):
            return empty
        try:
            result = await self._invoke_method("minimind_generate", {
                "model_path": model_path, "prompt": prompt, "choices": list(choices),
                "seed": int(seed) & 0x7fffffff, "prefix": prefix,
            }, timeout=45)
        except Exception:
            return empty
        if not isinstance(result, dict):
            return empty
        text, index = result.get("text"), result.get("choice")
        return {"choice": index if type(index) is int and 0 <= index < len(choices) else -1,
                "text": text.strip() if isinstance(text, str) else ""}

    async def assistant_audio(self, path: str, action: str) -> dict:
        """Control one TTS clip. The path also identifies its playback generation."""
        if action not in {"open", "play", "pause", "stop", "state"}:
            raise ValueError("不支持的朗读操作")
        return await self._audio("assistant_audio", {"path": path, "action": action}, timeout=5)

    async def _audio(self, method: str, arguments: dict | None = None, *, timeout: float = 3) -> dict:
        try:
            result = await self._invoke_method(method, arguments, timeout=timeout)
        except Exception:
            return {"available": False, "reason": "audio_unavailable"}
        return result if isinstance(result, dict) else {"available": False, "reason": "invalid_native_result"}

    # 离线语音模型预热与整段转文字；与录音会话无关，不打断正在进行的语音输入。
    async def voice_prepare_model(self, allow_download: bool = True) -> dict:
        try:
            result = await self._invoke_method(
                "voice_prepare_model", {"allow_download": bool(allow_download)}, timeout=120)
        except Exception:
            return {"available": False, "ready": False, "reason": "model_unavailable"}
        return result if isinstance(result, dict) else {"available": False, "ready": False}

    async def voice_transcribe(self, path: str, timeout: float = 90) -> dict:
        try:
            result = await self._invoke_method("voice_transcribe", {"path": path}, timeout=timeout)
        except Exception:
            return {"available": False, "reason": "transcribe_failed"}
        return result if isinstance(result, dict) else {"available": False, "reason": "invalid_native_result"}

    async def private_chat_configure(self, *, server_url: str, account: str, nickname: str,
                                     friends: dict[str, str], credential: str = "") -> dict:
        return await self._private_chat("private_chat_configure", {
            "server_url": server_url, "account": account, "nickname": nickname,
            "friends": friends, "credential": credential})

    async def private_chat_invite(self, peer: str) -> dict:
        return await self._private_chat("private_chat_invite", {"peer": peer})

    # 审阅说明：Python 桥只配置可达账号和打开会话；聊天内容及安全码留在原生受保护界面中。
    async def _private_chat(self, method: str, arguments: dict) -> dict:
        # This channel only configures reachability and opens the native window.
        # Chat messages, verification codes and session keys never cross it.
        try:
            result = await self._invoke_method(method, arguments, timeout=5)
        except Exception:
            return {"available": False, "reason": "private_chat_unavailable"}
        if not isinstance(result, dict) or type(result.get("available")) is not bool:
            return {"available": False, "reason": "invalid_native_result"}
        return result

    async def _background_messages(self, method: str, arguments: dict | None = None,
                                   *, timeout: float = 15) -> dict[str, Any]:
        try:
            result = await self._invoke_method(method, arguments, timeout=timeout)
        except Exception:
            return {"available": False, "reason": "background_messages_unavailable"}
        if not isinstance(result, dict) or type(result.get("available")) is not bool:
            return {"available": False, "reason": "invalid_native_result"}
        return result

    async def background_messages_state(self) -> dict[str, Any]:
        return await self._background_messages("background_messages_state")

    # 审阅说明：启用前规范账号、服务器、令牌和游标；只有显式提供的字段覆盖原生既有配置。
    async def background_messages_configure(
        self, enabled: bool, *, base_url: str = "", phone: str = "",
        token: str | None = None, active_conversation: str = "", visible: bool = True,
        clear: bool = False, cursor: str | None = None,
    ) -> dict[str, Any]:
        """Hand a read-only inbox credential to Android's encrypted storage."""
        if any(type(value) is not bool for value in (enabled, visible, clear)):
            raise ValueError("enabled, visible and clear must be booleans")
        if not isinstance(phone, str) or len(phone) > 128 or "\n" in phone or "\r" in phone:
            raise ValueError("invalid account")
        if (not isinstance(active_conversation, str) or len(active_conversation) > 256
                or any(c in active_conversation for c in "\r\n\0")):
            raise ValueError("invalid conversation")
        if token is not None and (not isinstance(token, str) or not token
                                  or len(token) > 2048 or any(c in token for c in "\r\n\0")):
            raise ValueError("invalid inbox credential")
        if cursor is not None and (not isinstance(cursor, str) or len(cursor) > 256
                                   or any(c in cursor for c in "\r\n\0")):
            raise ValueError("invalid inbox cursor")
        if not isinstance(base_url, str) or any(c in base_url for c in "\r\n\0"):
            raise ValueError("invalid server address")
        try:
            address = urlsplit(base_url)
            _ = address.port
        except ValueError as exc:
            raise ValueError("invalid server address") from exc
        if base_url and (address.scheme not in {"http", "https"} or not address.hostname
                         or address.username is not None or address.password is not None
                         or address.query or address.fragment):
            raise ValueError("invalid server address")
        if enabled and (not base_url or not phone.strip() or clear):
            raise ValueError("background receipt requires an account and server")
        arguments = {"enabled": enabled, "base_url": base_url.rstrip("/"), "phone": phone.strip(),
                     "active_conversation": active_conversation, "visible": visible, "clear": clear}
        if token is not None:
            arguments["token"] = token
        if cursor is not None:
            arguments["cursor"] = cursor
        return await self._background_messages("background_messages_configure", arguments)

    async def background_messages_open_settings(self, kind: str) -> dict[str, Any]:
        if kind not in {"notifications", "incoming", "service", "autostart", "battery"}:
            raise ValueError("invalid background setting")
        return await self._background_messages("background_messages_open_settings", {"kind": kind})

    async def background_messages_request_permission(self) -> dict[str, Any]:
        return await self._background_messages("background_messages_request_permission", timeout=60)

    async def background_messages_pending_click(self) -> dict[str, Any]:
        return await self._background_messages("background_messages_pending_click")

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

    # 审阅说明：先校验路径非空和摘要格式；原生端继续检查私有目录、包名、签名及完整文件摘要。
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
