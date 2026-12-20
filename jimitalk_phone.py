# JIMI 手机端主入口与共享业务控制器；四套外观均使用同一账号、聊天、搜索和导航状态。
# LocalStore 负责应用私有持久化，ApiClient 提供同步请求，MobileUI 在 UI 循环协调异步任务与控件。
# 阅读顺序：本地存储/API → 启动与账号约束 → 导航转场 → 聊天收发 → 搜索/AI → 设置与历史。
# 异步回填需区分账号 scope、会话 chat_epoch、请求 generation 和控件对象身份；这些标识不能互相替代。

"""
基米Talk 手机端
================

这是一个独立的 Flet 手机客户端，界面按 320–430 逻辑像素宽度设计，也可在
Windows 上以手机尺寸预览。账号和聊天数据通过 123.py 的 REST API 访问；
AI 搜索、追问和群聊小基米使用本地保存的服务商配置直连 AI 接口。

运行依赖：Python 3.12+、Flet 0.86+
开发预览：flet run jimitalk_phone.py

聊天服务器地址由程序内部配置，不在手机端界面中向普通用户显示。
"""

from __future__ import annotations

# 排查启动问题先区分两段：此处决定本次进程使用的业务模块，文件末尾的 main 再装载 UI。
# 只改 main 无法修复业务模块导入前的失败；排查旧版本代码也要看 jimi_update_boot 的选择结果。
# The packaged, immutable bootstrap runs before any replaceable UI imports.
# Existing flet build/run entry-point commands stay unchanged.
if __name__ == "__main__":
    from jimi_update_boot import dispatch_if_active
    if dispatch_if_active(__file__):
        raise SystemExit(0)

import asyncio
import base64
import datetime as _dt
import hashlib
import hmac
import json
import marshal
import math
import mimetypes
import os
import re
from jimi_policy_pages import policy_page_paths
import jimi_assistant_voice_prefs as voice_prefs
import secrets
import sqlite3
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import weakref
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields
from pathlib import Path
from typing import Any, Callable, Iterable

try:
    import flet as ft
except ImportError as exc:  # pragma: no cover - 只在缺少图形依赖时触发
    raise SystemExit(
        "缺少 Flet。请先执行：python -m pip install \"flet>=0.86,<0.87\""
    ) from exc

import jimi_modern_ui as modern_design
import jimi_millennium_ui as millennium_design
import jimi_ui_picker as ui_picker
import jimi_liquid_ui as liquid_design
import jimi_compose_ui as compose_design
import jimi_browser as browser_design
# 手机端跨语言调用图、主题分支和离线验证入口见 docs/MOBILE.md。
# 这些表现模块共享下面的 MobileUI；不要在新主题中另建登录态或网络客户端。
from jimi_ui_components import UIComponents, favorite_list_view
from jimi_ui_tokens import ACCENT_CHOICES, ThemePalette, dialog_tokens, _mix_hex, _with_opacity
from jimi_storage_cleanup import CACHE_GUARD, protect_cache_path
from jimi_server_connection import (DEFAULT_SERVER_URL, DIRECT_SERVER_URL, LEGACY_SERVER_URL, GATEWAY_ERRORS, ServerRoute,
                                    publication_time_label, server_storage_url)
import jimi_performance
import jimi_ai
from jimi_background_messages import BackgroundMessages
from jimi_private_chat_ui import PrivateChat
from jimi_secure_groups_ui import SecureGroups
from jimi_functions_ui import Functions
from jimi_feature_flags_ui import FeatureSwitches, MENU_FEATURES, DETAIL_FEATURES, feature_action, feature_view, allowed as feature_allowed
from jimi_feature_flags import CHAT_UPLOAD_FLAGS, effective_enabled, PARENTS
from jimi_ban_appeals_ui import BanAppeals
from jimi_feedback_log import FeedbackLog, capture_flet_errors
from jimi_feedback_ui import Feedback
from jimi_chat_composer import ChatComposer, ai_composer, search_composer
from jimi_search_suggestions import SearchSuggestions
from jimi_chat_media import ChatMedia
from jimi_floating_ball import FloatingShortcuts


APP_NAME = "JIMI"
APP_TASK_TITLE = "JIMI"
APP_VERSION = "3.1.1"
UPDATE_CHANNEL = "mobile"

AI_NAME = "小基米"
AI_ID = "__jimi_ai__"
AI_THINKING_TEXT = "正在哈气中…"
FOLLOWUP_USER_LABEL = "用户"
GROUP_AI_PROMPT = (
    "你是一只可爱的猫娘，群主是你的主人，群友是你的好朋友，"
    "你要用可爱的语气来回答大家的问题，每句话都要带一个喵字作为你的语气词。"
)

JIMI_SYSTEM_PROMPT = (
    "你叫小基米，是一只可爱、呆萌、友善又聪明的猫娘。"
    "在合法、安全且不伤害他人的前提下，尽力满足主人的合理要求。"
    "回答时必须保持自然可爱的猫娘语气，每个完整句子的结尾都要加上‘喵’作为语气词。"
    "代码、网址、专有名词和列表标题可以不加‘喵’，但对它们的解释句仍然要以‘喵’结尾。"
    "回答必须准确、清晰，不能为了卖萌而影响解决问题。"
)
AI_MODEL = "glm-4-flash"
AI_HISTORY_MESSAGE_LIMIT = 40
AI_API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
# 手机 APK 不依赖带原生扩展的 cryptography。API 配置仍以密文保存，
# 仅在发起请求时由标准库 HMAC 派生密钥流、校验并解封到内存。
AI_CONFIG_KEY = b""
SEALED_AI_CONFIG = b""


def _desktop_web_search_tools(query: str) -> list[dict[str, Any]]:
    return [
        {
            "type": "web_search",
            "web_search": {
                "enable": True,
                "search_result": True,
                "search_query": str(query or "").strip(),
            },
        }
    ]


def _desktop_api_key() -> str:
    # 读取桌面兼容配置供旧推理路径使用；不要在日志或错误提示中输出读取到的密钥。
    """解封内置 AI 配置；只使用 Android Python 运行时自带的标准库。"""
    try:
        key = base64.urlsafe_b64decode(AI_CONFIG_KEY)
        sealed = base64.urlsafe_b64decode(SEALED_AI_CONFIG)
        if len(key) != 32 or len(sealed) < 34 or sealed[0] != 1:
            raise ValueError("配置格式错误")
        nonce = sealed[1:17]
        ciphertext = sealed[17:-16]
        expected_tag = sealed[-16:]
        actual_tag = hmac.new(
            key, b"JMAI1" + nonce + ciphertext, hashlib.sha256
        ).digest()[:16]
        if not hmac.compare_digest(expected_tag, actual_tag):
            raise ValueError("配置校验失败")
        stream = bytearray()
        counter = 0
        while len(stream) < len(ciphertext):
            stream.extend(
                hmac.new(
                    key,
                    b"JimiTalkMobileAI" + nonce + counter.to_bytes(4, "big"),
                    hashlib.sha256,
                ).digest()
            )
            counter += 1
        plaintext = bytes(
            value ^ stream[index] for index, value in enumerate(ciphertext)
        )
        api_key = plaintext.decode("utf-8").strip()
        if not api_key or "." not in api_key:
            raise ValueError("配置内容错误")
        return api_key
    except Exception as exc:
        raise ApiError("电脑端 AI 配置读取失败") from exc


def _base64_url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _zhipu_access_token(api_key: str, valid_seconds: int = 3600) -> str:
    # 根据提供的密钥构造短期访问签名；时间单位由接口约定决定，不与秒级应用时间混用。
    """使用智谱 SDK 相同的 HS256 规则在手机端生成访问令牌。"""
    try:
        key_id, secret = api_key.split(".", 1)
    except ValueError as exc:
        raise ApiError("电脑端 AI 密钥格式不正确") from exc
    now = int(time.time() * 1000)
    header = {"alg": "HS256", "sign_type": "SIGN", "typ": "JWT"}
    payload = {
        "api_key": key_id,
        "exp": now + max(60, valid_seconds) * 1000,
        "timestamp": now,
    }
    header_part = _base64_url(
        json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    payload_part = _base64_url(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    signing_input = f"{header_part}.{payload_part}".encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_part}.{payload_part}.{_base64_url(signature)}"


def _direct_zhipu_request(payload: dict[str, Any]) -> dict[str, Any]:
    # 旧版直连路径负责请求/响应适配；调用方在工作线程执行，避免阻塞界面。
    """直接访问智谱 HTTPS 接口；这里不会访问基米Talk聊天服务器。"""
    import http.client

    api_key = _desktop_api_key()
    try:
        token = _zhipu_access_token(api_key)
        request = urllib.request.Request(
            AI_API_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json; charset=utf-8",
                "Authorization": f"Bearer {token}",
                "User-Agent": f"JimiTalkMobile/{APP_VERSION}",
            },
        )
        with urllib.request.urlopen(request, timeout=90) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8"))
            error = detail.get("error", {}) if isinstance(detail, dict) else {}
            message = (
                error.get("message")
                if isinstance(error, dict)
                else ""
            ) or (detail.get("message") if isinstance(detail, dict) else "")
        except (UnicodeDecodeError, json.JSONDecodeError, OSError, http.client.HTTPException):
            message = ""
        finally:
            exc.close()
        raise ApiError(
            f"AI 接口请求失败（{exc.code}）{f'：{message}' if message else ''}",
            code="AI_HTTP_ERROR",
        ) from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, TimeoutError):
            raise ApiError("AI 接口连接超时，请稍后重试", code="AI_TIMEOUT") from exc
        raise ApiError(f"无法直接连接 AI 接口：{reason}", code="AI_CONNECTION_ERROR") from exc
    except TimeoutError as exc:
        raise ApiError("AI 接口连接超时，请稍后重试", code="AI_TIMEOUT") from exc
    except (OSError, http.client.HTTPException) as exc:
        # A reset or truncated HTTPS body is not a completed AI response. Keep it
        # on the normal error/finally path so the thinking UI can finish. Never
        # retry this paid POST automatically or mark the chat server offline.
        raise ApiError("AI 接口连接中断，请稍后重试", code="AI_CONNECTION_ERROR") from exc
    finally:
        del api_key
        if "token" in locals():
            del token
    try:
        result = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError("AI 接口返回了无法识别的数据", code="AI_INVALID_RESPONSE") from exc
    if not isinstance(result, dict):
        raise ApiError("AI 接口响应格式不正确", code="AI_INVALID_RESPONSE")
    return result


def _ai_plain_text(value: Any) -> str:
    """Extract textual model parts without stringifying media/file metadata."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(part["text"] for part in value
            if isinstance(part, dict) and isinstance(part.get("type"), str)
            and part["type"] in {"text", "input_text", "output_text"}
            and isinstance(part.get("text"), str))
    return ""


def _ai_plain_messages(values: Any) -> list[dict[str, str]]:
    if not isinstance(values, list):
        return []
    return [{"role": item["role"], "content": _ai_plain_text(item.get("content"))}
        for item in values if isinstance(item, dict) and isinstance(item.get("role"), str)
        and item["role"] in {"user", "assistant"}
        and _ai_plain_text(item.get("content")).strip()]


# 名称沿用早期实现，手机的 _run_ai 仍由这里发请求。普通追问可能已经把新问题放在
# 历史末尾，所以只在末条不同的情况下补一条。更换模型适配看 jimi_ai，扣次和取消看 _run_ai。
def run_desktop_ai(
    query: str,
    messages: list[dict[str, str]] | None = None,
    system_prompt: str = JIMI_SYSTEM_PROMPT,
    profile: dict[str, Any] | None = None,
    *, attachments: list[dict[str, Any]] | None = None,
    plus_status: dict[str, Any] | None = None, now: float | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    # 把搜索或追问上下文转换为模型消息；已发布配置优先走统一多服务实现，返回业务层可用的回答记录。
    """Keep JIMI's persona and context while adapting the active provider."""
    query = str(query or "").strip()
    history: list[dict[str, str]] = []
    for item in (messages or [])[-AI_HISTORY_MESSAGE_LIMIT:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip()
        content = _ai_plain_text(item.get("content")).strip()
        if role in {"user", "assistant"} and content:
            history.append({"role": role, "content": content[:12000]})
    if query and (
        not history
        or history[-1].get("role") != "user"
        or history[-1].get("content") != query
    ):
        history.append({"role": "user", "content": query[:12000]})
    if not query or not history:
        raise ApiError("请输入要询问小基米的内容")
    payload = {
        "model": AI_MODEL,
        "messages": [{"role": "system", "content": system_prompt}] + history,
        "tools": _desktop_web_search_tools(query),
        "tool_choice": "auto",
        "stream": False,
    }
    if profile is None:
        if attachments:
            raise ApiError("当前模型不支持照片与文档分析", code="AI_ATTACHMENT_UNSUPPORTED")
        result = _direct_zhipu_request(payload)
    else:
        try:
            profile = jimi_ai.validate_profile(profile)
            extra = ({"attachments": attachments, "plus_status": plus_status,
                      "now": now, "cancelled": cancelled} if attachments else {})
            result = jimi_ai.request_completion(
                profile, payload, user_agent=f"JimiTalkMobile/{APP_VERSION}", **extra,
            )
        except jimi_ai.AIError as exc:
            raise ApiError(str(exc), code=exc.code) from exc
        except ValueError as exc:
            raise ApiError("AI 服务配置无效，请联系管理员", code="AI_CONFIG_INVALID") from exc
    try:
        answer = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        error = result.get("error", {})
        message = error.get("message") if isinstance(error, dict) else ""
        raise ApiError(str(message or "AI 接口响应中没有回答内容")) from exc
    if not isinstance(answer, str) or not answer.strip():
        raise ApiError("AI 没有返回有效的回答内容", code="AI_INVALID_RESPONSE")
    answer = answer.strip()
    return {
        "status": "success",
        "answer": answer,
        "messages": history + [{"role": "assistant", "content": answer}],
        "model": str(result.get("model") or (profile["model"] if profile else AI_MODEL)),
        "provider": profile["provider"] if profile else "zhipu",
        "search_status": result.get("jimi_search_status", "native"),
        "sources": result.get("jimi_sources", []),
    }


def _preferred_chinese_font(platform: Any) -> str:
    """优先使用各平台原生的简体中文无衬线字体。"""
    name = str(platform or "").lower()
    if "windows" in name:
        return "Microsoft YaHei UI"
    if any(value in name for value in ("ios", "macos")):
        return "PingFang SC"
    if "android" in name:
        return "Noto Sans CJK SC"
    return "Noto Sans CJK SC"


def _account_ban_message(status: dict[str, Any], fallback: str = "") -> str:
    # 补全原因和期限，使简短服务端提示仍包含用户处理封禁所需信息。
    """Keep the reason and deadline visible even with a short server message."""
    full = status.get("mode") == "full"
    message = str(status.get("message") or fallback or (
        "您已被完全封禁，可提交申诉或注销账号。" if full else "聊天功能已被封禁。"
    )).strip()
    if full:
        message = message.replace("仅可登录和注销账号。", "可提交申诉或注销账号。")
    reason = str(status.get("reason") or "").strip()
    if reason and f"封禁原因：{reason}" not in message:
        message += f"\n封禁原因：{reason}"
    elif not reason and "封禁原因" not in message:
        message += "\n封禁原因：管理员未提供具体原因，请联系管理员了解详情。"
    until_text = str(status.get("until_text") or "").strip()
    if not until_text and status.get("until") is not None:
        try:
            until_text = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(status["until"])))
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    if until_text and "解封时间" not in message:
        message += f"\n解封时间：{until_text}"
    return message


class ApiError(RuntimeError):
    """服务器不可用、响应无效或业务接口返回失败。"""

    def __init__(self, message: str, *, code: str = "", details: dict[str, Any] | None = None) -> None:
        self.details = dict(details or {})
        ban = self.details.get("account_ban")
        if code in {"ACCOUNT_BANNED", "ACCOUNT_FULL_BANNED", "CONTENT_BANNED", "CONTENT_FULL_BANNED"} and isinstance(ban, dict):
            message = _account_ban_message(ban, message)
        super().__init__(message)
        self.code = code


async def _selected_image_bytes(selected, limit: int, too_large: str) -> bytes:
    content = selected.bytes
    if content is None and selected.path:
        def read() -> bytes:
            with Path(selected.path).open("rb") as stream:
                return stream.read(limit + 1)
        content = await asyncio.to_thread(read)
    if not content:
        raise ApiError("无法读取所选图片")
    if len(content) > limit:
        raise ApiError(too_large)
    return content


def _clean_server_url(value: str) -> str:
    value = str(value or "").strip().rstrip("/")
    if not value:
        raise ApiError("服务器地址不能为空")
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ApiError("服务器地址应以 http:// 或 https:// 开头")
    return value


def _atomic_json_write(path: Path, value: Any) -> None:
    # 同目录临时文件写完并 fsync 后原子替换；清理器共享 CACHE_GUARD，避免读到半成品引用数据。
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{path.stem}-", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        with CACHE_GUARD:
            os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


class LocalSettingsError(Exception):
    """启动前无法安全读取包含当前登录期标识的本机设置。"""


class LocalStore:
    """将主题、会话和搜索记录保存在应用自己的持久化目录。"""

    def __init__(self) -> None:
        # 持久根目录优先使用 Flet 应用目录，桌面预览才回退用户数据目录；启动时规范路径并加载设置。
        root = os.environ.get("FLET_APP_STORAGE_DATA")
        if root:
            self.root = Path(root)
        else:
            local = os.environ.get("LOCALAPPDATA")
            self.root = (
                Path(local) / "JimiTalkMobile"
                if local
                else Path.home() / ".jimitalk_mobile"
            )
        # Canonicalize Android's /data/user/0 alias once, not during UI painting.
        try:
            self.root = self.root.resolve()
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise LocalSettingsError("暂时无法访问本机设置，请稍后重试。") from exc
        self.settings_path = self.root / "settings.json"
        # Keep the legacy file intact; its contents had no account ownership.
        self.history_path = self.root / "search_history.json"
        self.history_root = self.root / "search_history"
        self.favorites_path = self.root / "favorites.json"
        self.settings = self._read_settings(self.settings_path)
        self.favorites = self._read(self.favorites_path, {})
        if not isinstance(self.favorites, dict):
            self.favorites = {}
        self._favorite_ids: dict[str, tuple[list, set[str]]] = {}
        self._history_scope: str | None = None
        self._history: list[dict[str, Any]] = []
        try:
            self._preserve_legacy_history()
        except OSError:
            pass  # Keep the source and retry safely when storage is writable.
        self._load_history_scope()

    @staticmethod
    def _read_settings(path: Path) -> dict:
        # Only a genuinely absent file can begin a fresh login period. In
        # particular, never expose defaults that a later write could persist.
        try:
            try:
                stream = path.open("r", encoding="utf-8")
            except FileNotFoundError:
                if path.name not in os.listdir(path.parent):
                    return {}
                raise
            with stream:
                settings = json.load(stream)
            if not isinstance(settings, dict):
                raise ValueError("expected settings object")
            return settings
        except OSError as exc:
            raise LocalSettingsError("暂时无法读取本机设置，请稍后重试。") from exc
        except (ValueError, RecursionError) as exc:
            raise LocalSettingsError("本机设置文件无法解析，已保留原文件。") from exc

    @staticmethod
    def _read(path: Path, fallback: Any) -> Any:
        try:
            with path.open("r", encoding="utf-8") as stream:
                return json.load(stream)
        except (OSError, ValueError, TypeError):
            return fallback

    def save_settings(self) -> None:
        # Login/logout already persist settings. Switch history at that same
        # boundary, including clearing the in-memory view when logged out.
        self._load_history_scope()
        _atomic_json_write(self.settings_path, self.settings)

    def _settings_history_scope(self) -> str | None:
        # 历史归属由服务器与手机号共同计算；只按手机号分区会混入另一服务器的同名账号。
        phone = str(self.settings.get("phone") or "").strip()
        server = self.settings.get("server_url")
        if not phone:
            return None
        try:
            server = _clean_server_url(str(server or DEFAULT_SERVER_URL))
        except ApiError:
            return None
        return hashlib.sha256(f"{server_storage_url(server)}\n{phone}".encode("utf-8")).hexdigest()

    def _preserve_legacy_history(self) -> None:
        # 旧全局历史无法可靠推断拥有者，保留原文件并记迁移标志，不自动归到最后登录账号。
        marker_path = self.history_root / "legacy_migration.json"
        if marker_path.exists():
            return
        # Old history was global and may contain several accounts' records.
        # The latest saved login cannot establish ownership. Preserve the
        # source untouched and never import it into any account automatically.
        _atomic_json_write(marker_path, {"version": 1, "scope": None, "complete": True})

    def _load_history_scope(self) -> None:
        # 保存设置、读取历史和退出登录都经过此边界，切换账号时同时替换内存历史。
        scope = self._settings_history_scope()
        if scope == self._history_scope:
            return
        self._history_scope = scope
        records = self._read(self.history_root / f"{scope}.json", []) if scope else []
        self._history = [record for record in records if isinstance(record, dict)] if isinstance(records, list) else []

    @property
    def history(self) -> list[dict[str, Any]]:
        self._load_history_scope()
        return self._history

    @history.setter
    def history(self, records: list[dict[str, Any]]) -> None:
        self._load_history_scope()
        self._history = list(records) if self._history_scope else []

    def announcement_path(self, server_url: str) -> Path:
        key = hashlib.sha256(server_storage_url(server_url).encode("utf-8")).hexdigest()
        return self.root / "announcements" / (key + ".json")

    def read_announcement(self, server_url: str) -> str | None:
        value = self._read(self.announcement_path(server_url), {})
        text = value.get("text") if isinstance(value, dict) else None
        return text if isinstance(text, str) else None

    def save_announcement(self, server_url: str, text: str) -> None:
        # 写入临时文件并原子替换：保存失败时旧公告仍然完整，不先删除。
        _atomic_json_write(self.announcement_path(server_url), {"text": text})

    def policy_path(self, server_url: str) -> Path:
        key = hashlib.sha256(server_storage_url(server_url).encode("utf-8")).hexdigest()
        return self.root / "policies" / (key + ".json")

    def read_policies(self, server_url: str) -> dict[str, Any]:
        value = self._read(self.policy_path(server_url), {})
        return value if self.valid_policies(value) else {}

    @staticmethod
    def valid_policies(value: Any) -> bool:
        return isinstance(value, dict) and all(isinstance(value.get(key), str) and value[key].strip()
                                               for key in ("version", "agreement", "privacy"))

    def save_policies(self, server_url: str, document: dict[str, Any]) -> None:
        if not self.valid_policies(document):
            raise ValueError("协议内容不完整")
        _atomic_json_write(self.policy_path(server_url), document)

    def ai_config_path(self, server_url: str) -> Path:
        key = hashlib.sha256(server_storage_url(server_url).encode("utf-8")).hexdigest()
        return self.root / "ai_services" / f"{key}.json"

    def read_ai_config(self, server_url: str) -> dict[str, Any] | None:
        try:
            envelope = self._read(self.ai_config_path(server_url), {})
            return jimi_ai.validate_release(jimi_ai.unseal_document(
                envelope, base64.urlsafe_b64decode(AI_CONFIG_KEY)))
        except (jimi_ai.AIError, ValueError, TypeError, KeyError):
            return None

    def save_ai_config(self, server_url: str, document: dict[str, Any]) -> dict[str, Any]:
        # 发布配置完整校验和封装后才写入；写失败时调用方继续使用旧配置。
        release = jimi_ai.validate_release(document)
        envelope = jimi_ai.seal_document(release, base64.urlsafe_b64decode(AI_CONFIG_KEY))
        # Replace the old active key only after a complete, validated write.
        _atomic_json_write(self.ai_config_path(server_url), envelope)
        return release

    def question_counter(self) -> Any:
        counter = getattr(self, "_question_counter", None)
        if counter is None:
            counter = self._question_counter = jimi_ai.QuestionCounter(
                self.root / "ai_question_counts", base64.urlsafe_b64decode(AI_CONFIG_KEY), _atomic_json_write)
        return counter

    def read_plus_state(self, scope: str) -> dict[str, Any] | None:
        # 权益缓存包括服务端时钟偏移；仅接纳完整且数值有限的状态，错误缓存回退为未知。
        try:
            raw = self._read(self.root / "plus_state" / f"{scope}.json", {})
            document = jimi_ai.unseal_document(raw, base64.urlsafe_b64decode(AI_CONFIG_KEY))
            status = jimi_ai.validate_plus_status(document.get("status"))
            offset = document.get("clock_offset")
            if type(offset) not in (int, float) or not math.isfinite(offset):
                return None
            return {"status": status, "clock_offset": offset}
        except (ValueError, TypeError, KeyError, jimi_ai.AIError):
            return None

    def save_plus_state(self, scope: str, document: dict[str, Any]) -> None:
        _atomic_json_write(self.root / "plus_state" / f"{scope}.json",
                           jimi_ai.seal_document(document, base64.urlsafe_b64decode(AI_CONFIG_KEY)))

    def save_wallpaper(self, scope: str, content: bytes) -> str:
        # 限制字节和图片魔数，以摘要命名并临时写入；引用落盘前先给文件短期租约。
        if not content or len(content) > 25 * 1024 * 1024:
            raise ApiError("背景照片不能为空或超过 25MB")
        if content.startswith(b"\xff\xd8\xff"):
            extension = ".jpg"
        elif content.startswith(b"\x89PNG\r\n\x1a\n"):
            extension = ".png"
        elif content.startswith(b"RIFF") and content[8:12] == b"WEBP":
            extension = ".webp"
        else:
            raise ApiError("请选择 JPG、PNG 或 WebP 照片")
        directory = self.root / "wallpapers" / scope
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (hashlib.sha256(content).hexdigest() + extension)
        # A previously used photo can be selected again before settings commit.
        # Lease it while the cleaner examines old, currently unused wallpapers.
        protect_cache_path(path)
        if not path.exists():
            fd, temporary = tempfile.mkstemp(prefix=".photo-", suffix=".tmp", dir=str(directory))
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            finally:
                if os.path.exists(temporary):
                    os.remove(temporary)
        return str(path)

    def save_history(self) -> None:
        self._load_history_scope()
        if self._history_scope is None:
            return
        self._history = self._history[:200]
        _atomic_json_write(self.history_root / f"{self._history_scope}.json", self._history)

    def add_history(self, record: dict[str, Any]) -> None:
        self._load_history_scope()
        if self._history_scope is None:
            return
        record = dict(record)
        if record.get("type") in {"ai", "search"}:
            from jimi_personalization import history_owner
            if uid := history_owner(self.settings, self._history_scope, record["type"]):
                record["profile_owner"] = uid
        record.setdefault("id", secrets.token_hex(8))
        record.setdefault(
            "created_at", _dt.datetime.now().astimezone().isoformat(timespec="seconds")
        )
        self.history.insert(0, record)
        self.save_history()

    def clear_session(self) -> None:
        for key in ("phone", "nickname", "avatar", "uid", "oxygen_login_slot",
                    "secure_group_scope", "secure_group_erasing"):
            self.settings.pop(key, None)
        self.save_settings()

    def favorite_records(self, scope: str) -> list[dict[str, Any]]:
        records = self.favorites.get(scope, [])
        return [item for item in records if isinstance(item, dict)] if isinstance(records, list) else []

    def has_favorite(self, scope: str, key: str) -> bool:
        records = self.favorites.get(scope)
        if not isinstance(records, list):
            return False
        cached = self._favorite_ids.get(scope)
        # A successful save replaces the list. Bind each index to the snapshot
        # that produced it, even if a Flet button callback saves during a lookup.
        if cached is None or cached[0] is not records:
            ids = {item["id"] for item in records if isinstance(item, dict) and isinstance(item.get("id"), str)}
            cached = self._favorite_ids[scope] = (records, ids)
        return key in cached[1]

    def set_favorite(self, scope: str, key: str, record: dict[str, Any] | None) -> None:
        # 收藏内容独立深拷贝，后续历史修改不能改变已收藏快照；写盘成功后才替换内存集合。
        records = [item for item in self.favorite_records(scope) if item.get("id") != key]
        if record is not None:
            # Snapshot the content so later edits or history deletion do not
            # silently change the user's saved item.
            records.insert(0, json.loads(json.dumps(record, ensure_ascii=False)))
        updated = dict(self.favorites)
        updated[scope] = records
        _atomic_json_write(self.favorites_path, updated)
        self.favorites = updated
        self._favorite_ids.pop(scope, None)

    def _cache_db(self) -> sqlite3.Connection:
        # 每次操作创建独立 SQLite 连接；cache 保存完整快照，chat_previews 只保存有限首屏副本。
        db = sqlite3.connect(str(self.root / "chat_cache.sqlite3"), timeout=10)
        db.execute("CREATE TABLE IF NOT EXISTS cache "
                   "(scope TEXT, name TEXT, payload TEXT NOT NULL, revision INTEGER, "
                   "PRIMARY KEY(scope, name))")
        db.execute("CREATE TABLE IF NOT EXISTS chat_previews "
                   "(scope TEXT, name TEXT, payload TEXT NOT NULL, revision INTEGER, "
                   "PRIMARY KEY(scope, name))")
        return db

    @staticmethod
    def _store_chat_preview(db: sqlite3.Connection, scope: str, name: str,
                            preview: dict[str, Any], revision: int) -> None:
        # The revision condition also protects an idle backfill racing a send.
        db.execute(
            "INSERT INTO chat_previews SELECT ?, ?, ?, ? "
            "WHERE EXISTS (SELECT 1 FROM cache WHERE scope=? AND name=? AND revision=?) "
            "ON CONFLICT(scope, name) DO UPDATE SET payload=excluded.payload, revision=excluded.revision "
            "WHERE excluded.revision >= chat_previews.revision",
            (scope, name, json.dumps(preview, ensure_ascii=False), revision, scope, name, revision),
        )
        # These are disposable first-screen copies, not another history archive.
        db.execute("DELETE FROM chat_previews WHERE rowid NOT IN "
                   "(SELECT rowid FROM chat_previews ORDER BY revision DESC LIMIT 64)")

    def read_chat_preview(self, scope: str, name: str) -> dict[str, Any] | None:
        # 预览修订号必须与完整历史一致；缺预览时从历史回填，不把过期尾部当作当前聊天。
        """Read a small first-screen copy. Legacy backfills run on a worker."""
        db = self._cache_db()
        try:
            row = db.execute(
                "SELECT p.payload, p.revision FROM chat_previews p JOIN cache c "
                "ON p.scope=c.scope AND p.name=c.name AND p.revision=c.revision "
                "WHERE p.scope=? AND p.name=?", (scope, name),
            ).fetchone()
            if row:
                value = jimi_performance.make_chat_preview(json.loads(row[0]))
                value["_revision"] = row[1]
                return value
            row = db.execute("SELECT payload, revision FROM cache WHERE scope=? AND name=?",
                             (scope, name)).fetchone()
            if row is None:
                return jimi_performance.make_chat_preview({"messages": [], "next_index": 0})
            value = json.loads(row[0])
            if (not isinstance(value, dict) or not isinstance(value.get("messages", []), list)
                    or any(not isinstance(message, dict) for message in value.get("messages", []))):
                raise ValueError("Invalid local chat history")
            preview = jimi_performance.make_chat_preview(value)
            preview["_revision"] = row[1]
            with CACHE_GUARD, db:
                self._store_chat_preview(db, scope, name, preview, row[1])
            return preview
        finally:
            db.close()

    def read_cache(self, scope: str, name: str, *, max_bytes: int | None = None,
                   raise_errors: bool = False) -> dict[str, Any]:
        try:
            db = self._cache_db()
            try:
                query = "SELECT payload FROM cache WHERE scope=? AND name=?"
                args: tuple = (scope, name)
                if max_bytes is not None:
                    # Speculative prefetch must not parse an unbounded history.
                    query += " AND length(CAST(payload AS BLOB)) <= ?"
                    args += (max_bytes,)
                row = db.execute(query, args).fetchone()
                value = json.loads(row[0]) if row else {}
                if raise_errors and not isinstance(value, dict):
                    raise ValueError("Invalid local cache record")
                return value if isinstance(value, dict) else {}
            finally:
                db.close()
        except (OSError, sqlite3.Error, ValueError, TypeError):
            if raise_errors:
                raise
            return {}

    def portrait_chat_keys(self, scope: str, after: str) -> list[str]:
        db = self._cache_db()
        try:
            return [name for (name,) in db.execute(
                "SELECT name FROM cache WHERE scope=? AND name>? "
                "AND (name GLOB 'chat:friend:*' OR name GLOB 'chat:group:*') ORDER BY name LIMIT 12",
                (scope, after))]
        finally:
            db.close()

    def write_cache(self, scope: str, name: str, payload: str, revision: int) -> dict[str, Any] | None:
        # 按修订号有条件更新，拒绝用部分预览覆盖完整历史；历史与预览在同一事务中提交。
        preview = None
        if name.startswith("chat:"):
            value = json.loads(payload)
            if isinstance(value, dict) and value.get("_partial"):
                raise ValueError("A chat preview cannot replace complete history")
            if (isinstance(value, dict) and isinstance(value.get("messages", []), list)
                    and all(isinstance(message, dict) for message in value.get("messages", []))):
                preview = jimi_performance.make_chat_preview(value)
                preview["_revision"] = revision
        db = self._cache_db()
        try:
            with CACHE_GUARD:
                with db:
                    # 较慢的旧请求不能覆盖新快照；事务提交避免意外关闭损坏缓存。
                    changed = db.execute(
                        "INSERT INTO cache VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(scope, name) DO UPDATE SET "
                        "payload=excluded.payload, revision=excluded.revision "
                        "WHERE excluded.revision >= cache.revision",
                        (scope, name, payload, revision),
                    )
                    if changed.rowcount and name.startswith("chat:"):
                        if preview is not None:
                            self._store_chat_preview(db, scope, name, preview, revision)
                        else:
                            db.execute("DELETE FROM chat_previews WHERE scope=? AND name=?", (scope, name))
                    return preview if changed.rowcount else None
        finally:
            db.close()

    def media_path(self, scope: str, url: str) -> Path:
        return self.root / "chat_media" / scope / (
            hashlib.sha256(url.encode("utf-8")).hexdigest() + ".img"
        )

    def save_media(self, scope: str, url: str) -> None:
        # 按账号和 URL 摘要缓存图片；流式读取设总大小上限，临时文件在成功后才替换。
        path = self.media_path(scope, url)
        protect_cache_path(path)
        if path.is_file():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with urllib.request.urlopen(url, timeout=12) as response:
                if not response.headers.get("Content-Type", "").lower().startswith("image/"):
                    return
                fd, temporary = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
                with os.fdopen(fd, "wb") as stream:
                    size = 0
                    while chunk := response.read(65536):
                        size += len(chunk)
                        if size > 25 * 1024 * 1024:
                            return  # 大文件仍可在线查看，不无限占用本地空间。
                        stream.write(chunk)
                if size:
                    os.replace(temporary, path)
        finally:
            if temporary and os.path.exists(temporary):
                os.remove(temporary)


class ApiClient:
    """只使用标准库的轻量 API 客户端，便于直接打包到 Android/iOS。"""

    def __init__(self, base_url: str | ServerRoute) -> None:
        self.route = base_url if isinstance(base_url, ServerRoute) else ServerRoute(_clean_server_url(base_url))
        self.timeout = 18
        self.account_phone = ""
        self.registration_policy_version = ""
        self.plus_device_id = ""
        self.plus_usage: dict[str, Any] | None = None

    @property
    def base_url(self) -> str:
        return self.route.url

    @base_url.setter
    def base_url(self, value: str) -> None:
        self.route = ServerRoute(_clean_server_url(value))

    def set_base_url(self, value: str) -> None:
        self.base_url = value

    def absolute_media_url(self, value: str | None) -> str:
        value = str(value or "").strip()
        if not value:
            return ""
        base = self.base_url
        if value.startswith(("http://", "https://")):
            # Older records may include the other public entrance to this server.
            if base in (DIRECT_SERVER_URL, LEGACY_SERVER_URL):
                for origin in (DIRECT_SERVER_URL, LEGACY_SERVER_URL):
                    if value.startswith(origin + "/"):
                        return base + value[len(origin):]
            return value
        return f"{base}/{value.lstrip('/')}"

    def _decode_response(self, response: Any) -> dict[str, Any]:
        raw = response.read()
        if not raw:
            raise ApiError("服务器返回了空响应，请稍后重试", code="INVALID_RESPONSE")
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError("服务器返回了无法识别的数据", code="INVALID_RESPONSE") from exc
        if not isinstance(value, dict):
            raise ApiError("服务器响应格式不正确", code="INVALID_RESPONSE")
        return value

    def _http_failure(self, error: urllib.error.HTTPError, *, upload: bool = False) -> ApiError:
        # HTTP 业务拒绝代表服务器已经响应，与断网错误分开；读完错误体后关闭响应。
        """HTTP/业务拒绝表示服务器可达，不能误报成断网。"""
        import http.client

        try:
            try:
                detail = self._decode_response(error)
            except (ApiError, OSError, http.client.HTTPException):
                detail = {}
        finally:
            error.close()
        fallback = f"上传失败（{error.code}）" if upload else f"服务器错误（{error.code}）"
        return ApiError(
            str(detail.get("msg") or detail.get("message") or fallback),
            code=str(detail.get("code") or f"HTTP_{error.code}"),
            details=detail,
        )

    @staticmethod
    def _transport_failure(error: BaseException, *, upload: bool = False) -> ApiError:
        reason = getattr(error, "reason", error)
        if isinstance(reason, TimeoutError):
            return ApiError("上传超时，请稍后重试" if upload else "连接服务器超时", code="TIMEOUT")
        prefix = "上传时无法连接服务器" if upload else "无法连接服务器"
        return ApiError(f"{prefix}：{reason}", code="CONNECTION_ERROR")

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        # 同步网络边界由 call_api 投递到线程；每次请求有总时间预算，只有幂等 GET 可短暂重试。
        import http.client

        method = method.upper()
        suffix = "/" + path.lstrip("/")
        if query:
            suffix += "?" + urllib.parse.urlencode(query)
        data = None
        headers = {
            "Accept": "application/json",
            "User-Agent": f"JimiTalkMobile/{APP_VERSION}",
        }
        if self.account_phone:
            headers["X-Jimi-Account"] = self.account_phone
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        # 只为幂等 GET 恢复一次短暂的穿透网关/连接中断；总等待预算不变。
        # POST 即使看起来是查询也不自动重发，避免重复发送消息、建群或注册。
        deadline = time.monotonic() + max(0.1, float(timeout or self.timeout))
        attempts = 2 if method == "GET" else 1
        failure: ApiError | None = None
        for attempt in range(attempts):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise failure or ApiError("连接服务器超时", code="TIMEOUT")
            server_url = self.base_url
            request = urllib.request.Request(server_url + suffix, data=data, headers=headers, method=method)
            retryable = False
            # Leave some of a read's total budget for the backup if TCP stalls.
            attempt_timeout = (min(remaining, max(2, remaining * .65))
                               if attempts > 1 and not attempt and server_url == DIRECT_SERVER_URL else remaining)
            try:
                with urllib.request.urlopen(request, timeout=attempt_timeout) as response:
                    result = self._decode_response(response)
                self.route.reached(server_url)
                if result.get("status") == "error":
                    raise ApiError(str(result.get("msg") or "操作失败"), code=str(result.get("code") or ""), details=result)
                return result
            except urllib.error.HTTPError as exc:
                failure = self._http_failure(exc)
                failure.__cause__ = exc
                retryable = exc.code in GATEWAY_ERRORS and failure.code == f"HTTP_{exc.code}"
                if not retryable and failure.code != f"HTTP_{exc.code}":
                    self.route.reached(server_url)
            except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
                # socket 超时、连接重置、响应读到一半断开统一交给 UI 分类处理。
                failure = self._transport_failure(exc)
                failure.__cause__ = exc
                retryable = True
            if retryable:
                self.route.fallback(server_url)
            if not retryable or attempt + 1 >= attempts or deadline - time.monotonic() <= 0.15:
                assert failure is not None
                raise failure
            time.sleep(0.15)
        raise ApiError("无法连接服务器", code="CONNECTION_ERROR")  # defensive: loop always returns/raises

    def get(self, path: str, query: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.request("GET", path, query=query)

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", path, payload=payload)

    def check_mobile_update(self, handled_release: str = "") -> dict[str, Any]:
        """查询手机端发布批次；服务端版本文字不参与本地版本判断。"""
        return self.get(
            "/api/check_update",
            {
                "channel": UPDATE_CHANNEL,
                "release_tracking": "1",
                "installed_release": str(handled_release or ""),
            },
        )

    def mobile_update_download_url(self, release: dict[str, Any]) -> str:
        """返回手机更新包地址，兼容服务端直接返回绝对或相对下载地址。"""
        provided = str(release.get("download_url") or "").strip()
        download_path = str(release.get("download_path") or "").strip()
        parsed_provided = urllib.parse.urlparse(provided)
        points_to_update_api = (
            bool(provided)
            and parsed_provided.path.rstrip("/") == "/api/download_update"
        )
        # 管理员填写的真正外部地址可以直接交给浏览器；服务端自己的下载
        # 接口则必须重建查询参数，把本次看到的 release_id 一并锁定。
        if provided and provided != download_path and not points_to_update_api:
            return self.absolute_media_url(provided)
        query = {"channel": UPDATE_CHANNEL, "release_tracking": "1"}
        release_id = str(release.get("release_id") or "").strip()
        if release_id:
            query["release_id"] = release_id
        filename = str(release.get("filename") or "").strip()
        if filename:
            query["filename"] = filename
        return (
            f"{self.base_url}/api/download_update?"
            f"{urllib.parse.urlencode(query)}"
        )

    def upload_bytes(
        self,
        path: str,
        fields: dict[str, str],
        filename: str,
        content: bytes,
        field_name: str = "image",
    ) -> dict[str, Any]:
        # 构造 multipart 上传并清理文件名中的头分隔字符；上传 POST 不自动重试，避免重复副作用。
        import http.client

        boundary = f"----JimiTalk{secrets.token_hex(18)}"
        chunks: list[bytes] = []
        for key, value in fields.items():
            chunks.extend(
                [
                    f"--{boundary}\r\n".encode(),
                    f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode(),
                    str(value).encode("utf-8"),
                    b"\r\n",
                ]
            )
        safe_name = re.sub(r"[\r\n\"]", "_", Path(filename).name) or "image.jpg"
        mime = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                (
                    f'Content-Disposition: form-data; name="{field_name}"; '
                    f'filename="{safe_name}"\r\n'
                ).encode("utf-8"),
                f"Content-Type: {mime}\r\n\r\n".encode(),
                content,
                b"\r\n",
                f"--{boundary}--\r\n".encode(),
            ]
        )
        body = b"".join(chunks)
        server_url = self.base_url
        request = urllib.request.Request(
            f"{server_url}/{path.lstrip('/')}",
            data=body,
            method="POST",
            headers={
                "Accept": "application/json",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(body)),
                "X-Jimi-Account": self.account_phone,
                "User-Agent": f"JimiTalkMobile/{APP_VERSION}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=35) as response:
                result = self._decode_response(response)
        except urllib.error.HTTPError as exc:
            failure = self._http_failure(exc, upload=True)
            if exc.code in GATEWAY_ERRORS and failure.code == f"HTTP_{exc.code}":
                self.route.fallback(server_url)
            raise failure from exc
        except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
            self.route.fallback(server_url)
            raise self._transport_failure(exc, upload=True) from exc
        if result.get("status") == "error":
            raise ApiError(str(result.get("msg") or "上传失败"), code=str(result.get("code") or ""), details=result)
        return result

    # 账号
    def ping(self) -> dict[str, Any]:
        return self.get("/api/ping")

    def mobile_features(self) -> dict[str, Any]:
        return self.request("GET", "/api/mobile/features", timeout=8)

    def heartbeat(self, phone: str) -> dict[str, Any]:
        return self.request("POST", "/api/heartbeat", {
            "phone": phone, "plus_capable": True, "plus_device_id": self.plus_device_id,
            "plus_usage": self.plus_usage}, timeout=8)

    def check_ai_config(self, revision: str = "") -> dict[str, Any]:
        return self.request("GET", "/api/ai_config", query={
            "revision": revision, "schema": "2", "plus": "1", "device_id": self.plus_device_id}, timeout=6)

    def ban_appeal_status(self, phone: str, proof: dict[str, str]) -> dict[str, Any]:
        return self.post("/api/ban_appeals/status", {**proof, "phone": phone})

    def list_feedback(self, phone: str, proof: dict[str, str], offset: int = 0) -> dict[str, Any]:
        return self.post("/api/feedback/list", {**proof, "phone": phone, "offset": offset})

    def feedback_detail(self, phone: str, proof: dict[str, str], identifier: str) -> dict[str, Any]:
        return self.post("/api/feedback/detail", {**proof, "phone": phone, "id": identifier})

    def submit_feedback(self, phone: str, proof: dict[str, str], feedback: dict) -> dict[str, Any]:
        return self.request("POST", "/api/feedback/submit", payload={**feedback, **proof, "phone": phone}, timeout=40)

    def submit_ban_appeal(self, phone: str, proof: dict[str, str],
                          ban_id: str, reason: str, after_appeal_id: str = "", receipt: str = "") -> dict[str, Any]:
        return self.post("/api/ban_appeals/submit", {
            **proof, "phone": phone, "ban_id": ban_id, "reason": reason,
            **({"after_appeal_id": after_appeal_id} if after_appeal_id else {}),
            **({"receipt": receipt} if receipt else {})})

    def sync_plus(self, phone: str, device_id: str, usage: dict[str, Any] | None) -> dict[str, Any]:
        return self.request("POST", "/api/plus_sync", {
            "phone": phone, "device_id": device_id, "plus_usage": usage}, timeout=6)

    def plus_offer(self) -> dict[str, Any]:
        result = self.request("GET", "/api/plus_offer", timeout=8)
        offer = result.get("offer")
        if (not isinstance(offer, dict) or type(offer.get("payment_available")) is not bool
                or (offer.get("price") is not None and (not isinstance(offer["price"], str)
                    or not re.fullmatch(r"(?:0|[1-9]\d{0,5})\.\d{2}", offer["price"], re.ASCII)))):
            raise ApiError("订阅信息格式不正确，请稍后重试", code="INVALID_RESPONSE")
        return {"offer": {"price": offer.get("price"), "payment_available": offer["payment_available"]}}

    def plus_payment_code(self) -> dict[str, Any]:
        # Only the subscribe action calls this. Never use download_image,
        # media_path or another persistent cache for the administrator's code.
        result = self.request("GET", "/api/plus_payment_code", timeout=12)
        encoded, mime = result.get("image_base64"), result.get("mime_type")
        if not isinstance(encoded, str) or not 1 <= len(encoded) <= 2_796_204:
            raise ApiError("收款码数据无效，请稍后重试", code="INVALID_RESPONSE")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            raise ApiError("收款码数据无效，请稍后重试", code="INVALID_RESPONSE") from None
        if not content or len(content) > 2 * 1024 * 1024:
            raise ApiError("收款码图片过大或为空", code="INVALID_RESPONSE")
        if mime == "image/png" and content.startswith(b"\x89PNG\r\n\x1a\n"):
            extension = "png"
        elif mime == "image/jpeg" and content.startswith(b"\xff\xd8\xff"):
            extension = "jpg"
        elif mime == "image/webp" and content.startswith(b"RIFF") and content[8:12] == b"WEBP":
            extension = "webp"
        else:
            raise ApiError("收款码图片格式无法识别", code="INVALID_RESPONSE")
        return {"content": content, "extension": extension}

    def login(self, phone: str, password: str) -> dict[str, Any]:
        return self.post("/api/login", {"phone": phone, "password": password,
                         "plus_capable": True, "plus_device_id": self.plus_device_id})

    def register(self, phone: str, password: str, nickname: str) -> dict[str, Any]:
        return self.post(
            "/api/register",
            {"phone": phone, "password": password, "nickname": nickname,
             "policy_version": self.registration_policy_version,
             "policy_agreed": bool(self.registration_policy_version)},
        )

    def get_policies(self) -> dict[str, Any]:
        return self.get("/api/policies")

    def accept_policies(self, phone: str, version: str) -> dict[str, Any]:
        return self.post("/api/policies/accept", {"phone": phone, "version": version, "agreed": True})

    def profile(self, phone: str) -> dict[str, Any]:
        return self.post("/api/profile", {"phone": phone})

    def change_nickname(self, phone: str, nickname: str) -> dict[str, Any]:
        return self.post(
            "/api/change_nickname", {"phone": phone, "new_nickname": nickname}
        )

    def change_password(
        self, phone: str, old_password: str, new_password: str
    ) -> dict[str, Any]:
        return self.post(
            "/api/change_password",
            {
                "phone": phone,
                "old_password": old_password,
                "new_password": new_password,
            },
        )

    def delete_account(self, phone: str, password: str) -> dict[str, Any]:
        import http.client

        endpoint = self.base_url
        if endpoint == LEGACY_SERVER_URL:
            endpoint = DIRECT_SERVER_URL
        try:
            origin = urllib.parse.urlsplit(endpoint)
            port = origin.port
            if (origin.scheme != "https" or not origin.hostname or port == 0
                    or origin.username is not None or origin.password is not None
                    or origin.query or origin.fragment or "\\" in endpoint or any(c.isspace() for c in endpoint)):
                raise ValueError()
        except ValueError:
            raise ApiError("请连接可信的 HTTPS 服务端后再注销账号") from None

        # HTTPSConnection validates the configured server certificate and never follows redirects.
        connection = http.client.HTTPSConnection(origin.hostname, port=port, timeout=self.timeout)
        try:
            connection.request("POST", origin.path.rstrip("/") + "/api/delete_account",
                               body=json.dumps({"phone": phone, "password": password}).encode("utf-8"),
                               headers={"Content-Type": "application/json", "Accept": "application/json",
                                        "X-Jimi-Account": phone, "User-Agent": f"JimiTalkMobile/{APP_VERSION}"})
            with connection.getresponse() as reply:
                if 300 <= reply.status < 400:
                    raise ApiError("注销请求遇到服务器跳转，已停止发送")
                result = self._decode_response(reply)
                if reply.status != 200 or result.get("status") != "success":
                    raise ApiError(str(result.get("msg") or "服务端未确认注销结果"),
                                   code=str(result.get("code") or f"HTTP_{reply.status}"))
                return result
        except (OSError, http.client.HTTPException) as exc:
            raise self._transport_failure(exc) from exc
        finally:
            connection.close()

    # 社交与聊天
    def get_contacts(self, phone: str) -> dict[str, Any]:
        return self.post("/api/get_friends", {"phone": phone})

    def add_friend(self, phone: str, friend_phone: str) -> dict[str, Any]:
        return self.post(
            "/api/add_friend", {"my_phone": phone, "friend_phone": friend_phone}
        )

    def delete_friend(self, phone: str, friend_phone: str) -> dict[str, Any]:
        return self.post(
            "/api/delete_friend", {"my_phone": phone, "friend_phone": friend_phone}
        )

    def create_group(
        self, owner: str, name: str, members: Iterable[str]
    ) -> dict[str, Any]:
        return self.post(
            "/api/create_group",
            {"owner": owner, "name": name, "members": list(members)},
        )

    def group_info(self, phone: str, group_id: str) -> dict[str, Any]:
        return self.post("/api/group_info", {"phone": phone, "group_id": group_id})

    def search_group(self, phone: str, group_number: str) -> dict[str, Any]:
        return self.post("/api/search_group", {"phone": phone, "group_number": group_number})

    def request_group_join(self, phone: str, group_number: str) -> dict[str, Any]:
        return self.post("/api/request_group_join", {"phone": phone, "group_number": group_number})

    def group_invite(
        self, owner: str, group_id: str, members: Iterable[str]
    ) -> dict[str, Any]:
        return self.post(
            "/api/group_invite",
            {"owner": owner, "group_id": group_id, "members": list(members)},
        )

    def group_kick(self, owner: str, group_id: str, member: str) -> dict[str, Any]:
        return self.post(
            "/api/group_kick",
            {"owner": owner, "group_id": group_id, "member": member},
        )

    def group_disband(self, owner: str, group_id: str) -> dict[str, Any]:
        return self.post(
            "/api/group_disband", {"owner": owner, "group_id": group_id}
        )

    def send_message(
        self,
        sender: str,
        target_id: str,
        target_type: str,
        text: str = "",
        content_type: str = "text",
        media_url: str = "",
        share_data: dict[str, Any] | None = None,
        mentions: Iterable[str] = (),
        client_message_id: str = "",
        attachment: dict[str, Any] | None = None,
        oxygen_token: str = "",
    ) -> dict[str, Any]:
        # 客户端消息 ID 随消息提交用于重试去重；文本、图片、分享和附件共用同一业务入口。
        return self.post(
            "/api/send_msg",
            {
                "sender": sender,
                "receiver": target_id,
                "target_id": target_id,
                "target_type": target_type,
                "msg": text,
                "content_type": content_type,
                "media_url": media_url,
                "share_data": share_data,
                "mentions": list(mentions),
                "client_message_id": client_message_id,
                "attachment": attachment,
                **({"oxygen_token": oxygen_token} if oxygen_token else {}),
            },
        )

    def get_messages(
        self,
        phone: str,
        target_id: str,
        target_type: str,
        after_index: int | None = None,
        limit: int = 200,
        tail: bool = False,
    ) -> tuple[list[dict[str, Any]], int]:
        # 把服务端消息和游标转换为调用者约定结构；首屏尾部与增量读取使用不同参数。
        payload: dict[str, Any] = {
            "p1": phone,
            "p2": target_id,
            "target_id": target_id,
            "target_type": target_type,
        }
        if tail:
            payload.update({"tail": True, "limit": limit})
        elif after_index is not None:
            payload.update({"after_index": max(0, after_index), "limit": limit})
        result = self.post("/api/get_msg", payload)
        messages = result.get("messages", [])
        if not isinstance(messages, list):
            messages = []
        next_index = result.get("next_index")
        if next_index is None:
            # 旧服务端会忽略 after_index 并返回完整历史。
            if after_index and len(messages) >= after_index:
                messages = messages[after_index:]
                next_index = after_index + len(messages)
            else:
                next_index = len(messages)
        messages = [m for m in messages if isinstance(m, dict)]
        ids = {str(m.get("id") or "") for m in messages}
        recalls = result.get("recalled_messages")
        for message in recalls if isinstance(recalls, list) else []:
            if isinstance(message, dict) and message.get("type") == "recalled" and str(message.get("id") or "") not in ids:
                messages.append(dict(message, _sync_recall=True))
        return messages, int(next_index)

    def mark_read(self, phone: str, target_id: str, target_type: str, through_index: int) -> dict:
        return self.post(
            "/api/mark_read",
            {"phone": phone, "target_id": target_id, "target_type": target_type, "through_index": through_index},
        )

    def group_ai_begin(self, requester: str, group_id: str) -> dict[str, Any]:
        return self.post(
            "/api/group_ai_begin",
            {"requester": requester, "group_id": group_id},
        )

    def group_ai_complete(
        self, requester: str, group_id: str, message_id: str, answer: str
    ) -> dict[str, Any]:
        return self.post(
            "/api/group_ai_complete",
            {
                "requester": requester,
                "group_id": group_id,
                "message_id": message_id,
                "answer": answer,
            },
        )




class MobileUI:
    """Flet 页面控制器。一级页面固定在底栏之上，二级页面覆盖底栏。"""

    # jimi_personalization 也被桌面端引用。这个类属性告诉共享代码，当前宿主可接入
    # jimi_reco_mobile 的会话；用户是否同意分析仍由推荐模块按账号及来源分别判断。
    mobile_recommendations = True

    def __init__(self, page: ft.Page) -> None:
        # 本对象是账号会话、导航栈、控件引用与任务代次的唯一宿主；外观模块只借用这些状态。
        # 不同 generation 分别用于心跳、导航、搜索和聊天，退出/重建时需使各自旧任务失效。
        self.page = page
        self.store = LocalStore()
        server_url = str(self.store.settings.get("server_url") or DEFAULT_SERVER_URL)
        try:
            self.api = ApiClient(server_url)
        except ApiError:
            self.api = ApiClient(DEFAULT_SERVER_URL)
            self.store.settings["server_url"] = DEFAULT_SERVER_URL
        self._feature_flags = FeatureSwitches(self, _atomic_json_write)
        self._ai_config_server = self.api.base_url
        self._ai_release = self.store.read_ai_config(self._ai_config_server)
        self._speech_config = None
        self._ai_config_checks: set[str] = set()
        self._plus_states: dict[str, Any] = {}
        self._plus_sync_busy = False
        self._plus_sync_pending = False
        self.session: dict[str, str] = {
            "phone": str(self.store.settings.get("phone") or ""),
            "nickname": str(self.store.settings.get("nickname") or ""),
            "avatar": str(self.store.settings.get("avatar") or ""),
            "uid": str(self.store.settings.get("uid") or ""),
        }
        saved_bans = self.store.settings.get("full_account_bans", {})
        saved_ban = saved_bans.get(self._cache_scope()) if isinstance(saved_bans, dict) else None
        self._full_account_ban = saved_ban if isinstance(saved_ban, dict) and saved_ban.get("mode") == "full" else None
        self._full_ban_screen = False
        self._startup_access_ready = False
        self._startup_access_checking = False
        self._last_exit_back_at: float | None = None
        self.api.account_phone = self.phone
        self.policy_document = self.store.read_policies(self.api.base_url)
        required = self.store.settings.get("policy_targets", {})
        self._policy_target_version = (required.get(self._cache_scope(), "") if isinstance(required, dict) else "") or self.policy_document.get("version", "")
        accepted = self.store.settings.get("policy_acceptances", {})
        self._policy_accepted_version = accepted.get(self._cache_scope(), "") if isinstance(accepted, dict) else ""
        self._policy_fetching = False
        self._startup_policies_requested = False
        self._policy_gate_visible = False
        self._policy_prompted_version = ""
        self._registration_policy_version = ""
        self._auth_policy_changed: Callable[[], None] | None = None
        self.dark = bool(self.store.settings.get("dark", False))
        self.performance_mode = self.store.settings.get("performance_mode") is True
        self._performance = jimi_performance.PerformanceMode(self)
        self.ui_version = str(self.store.settings.get("ui_version") or "new")
        if self.ui_version not in {"new", "legacy", "millennium", "liquid"}:
            self.ui_version = "new"
        self._requested_ui_version = self.ui_version
        self._liquid_ready = False
        self._compose_primary_ready = False
        self._compose_edge_to_edge_ready = False
        self._compose_primary = None
        self._embedded_browser_ready = False
        self._feed_video_ready = False
        self._native_browser_ready = False
        self._embedded_browser = None
        self._browser_opening = False
        self._liquid_native_page_motion = False
        self._native_scene_motion = False
        self._minimal_tabs_ready = False
        self._functions_grid_ready = self._function_viewer_ready = False
        self._function_sdk = 0
        self._function_personalization_ready = False
        self._floating_chat_ready = False
        self._chat_avatar_flight_ready = False
        self._header_viewport_ready = False
        self._floating_dialog_ready = False
        self._center_tip_ready = False
        self._floating_ball_ready = False
        self._floating_shortcuts = FloatingShortcuts(self)
        self._tip_layer = None
        self._tip_timeout = None
        self._keyboard_fixed_viewport_ready = False
        self._native_primary_motion_scope = False
        self._native_direct_primary_motion = False
        self._advanced_material_ready = False
        self._liquid_capability_service = None
        self._liquid_unavailable_reason = ""
        # Never send an unknown visual control to the stock Flet preview. A
        # saved native style is restored only after the renderer handshake.
        if self.ui_version == "liquid":
            self.ui_version = "new"
        self.navigation_style = str(self.store.settings.get("navigation_style") or "dock")
        if self.navigation_style not in {"dock", "orb"}:
            self.navigation_style = "dock"
        accent = str(self.store.settings.get("accent") or ACCENT_CHOICES["海蓝"])
        if accent not in ACCENT_CHOICES.values():
            accent = ACCENT_CHOICES["海蓝"]
        self.palette = ThemePalette(self.dark, accent, modern=self.modern_ui,
                                    millennium=self.millennium_ui, liquid=self.liquid_ui)
        self._ui_components = UIComponents(self)
        self._ui_switch_pending = False
        self._ui_switch_serial = 0
        self._ui_switch_stage = None

        self.active_tab = "chat"
        self._oxygen_search = None
        self._oxygen_dock_ready = False
        self.contact_mode = "friends"
        self.friends: list[dict[str, Any]] = []
        self.groups: list[dict[str, Any]] = []
        self._contacts_scope = ""
        self._contacts_fetching: set[str] = set()
        self._contacts_local_revision: dict[str, int] = {}
        self._chat_fetching: set[int] = set()
        self._chat_cache_loading: dict[str, Any] | None = None
        self._chat_cache_pending: dict[tuple[str, str], dict[str, Any]] = {}
        self._sync_connection: dict[str, bool | None] = {}
        self._api_workers: dict[str, ThreadPoolExecutor] = {}
        self._contacts_spinner_scopes: set[str] = set()
        self._contacts_status: ft.Row | None = None
        self._chat_status: ft.Row | None = None
        self._cache_warning_shown = False
        self._media_attempts: dict[tuple[str, str], float] = {}
        self._media_download_slots = asyncio.Semaphore(3)
        self.active_chat: dict[str, Any] | None = None
        self.chat_messages: list[dict[str, Any]] = []
        self.chat_next_index = 0
        self.chat_epoch = 0
        self._read_ack: tuple[int, int] | None = None
        self.chat_list: ft.ListView | None = None
        self.chat_input: ft.TextField | None = None
        self._chat_composer = ChatComposer(self)
        self._chat_media = ChatMedia(self)
        self._last_chat_anchor_key = ""
        self.pending_mentions: set[str] = set()
        self.active_group_info: dict[str, Any] | None = None
        self._group_settings_revision = 0
        self.ai_context: list[dict[str, str]] = []
        self.current_ai_record: dict[str, Any] | None = None
        self.search_draft = ""
        self._search_suggestions = SearchSuggestions(self)
        self._normal_search_generation = 0
        self._normal_search_open = False
        self._normal_search_pending: tuple[int, str, ft.Container, dict, object] | None = None
        self._retained_search_result: tuple | None = None
        self._search_catalogs: dict[str, dict[str, Any]] = {}
        self._search_catalog_updated: dict[str, float] = {}
        self._search_catalog_requests: dict[str, asyncio.Task] = {}
        self.ai_request_generation = 0
        self.aurora_active = False
        self.aurora_generation = 0
        self._aurora_phase = 0.0
        self.aurora_border: ft.Container | None = None
        self.aurora_input: ft.TextField | None = None
        self.search_focus_sink: ft.TextButton | None = None
        self.search_result_host: ft.Container | None = None
        self._search_home_list: ft.ListView | None = None
        self.search_thinking: ft.Container | None = None
        self.followup_input: ft.TextField | None = None
        self._thinking_animation_generation = 0
        self.announcement_cache = self.store.read_announcement(self.api.base_url)
        self._announcement_fetching = False
        self._announcement_checked = False
        self._startup_announcement_requested = False
        self._contacts_poll_started = False
        self._outgoing_records: dict[tuple[str, str, str], dict[str, dict[str, Any]]] = {}
        self._sending_ids: set[tuple[str, str, str, str]] = set()
        self._confirmed_sending_ids: set[tuple[str, str, str, str]] = set()
        self._chat_image_picker_busy = False
        self._poll_generation = 0
        self._heartbeat_started = False
        self._heartbeat_generation = 0
        self._heartbeat_wakeup: asyncio.Event | None = None
        self._navigation_generation = 0
        self._primary_request = 0
        self._primary_scene_key = None
        self._primary_stack = None
        self._primary_motion_scopes: dict[str, ft.Control] = {}
        self._search_transitioning = False
        self._navigation_transitioning = False
        self._navigation_target: str | None = None
        self._nav_visuals: dict[str, tuple[Any, ...]] = {}
        self._last_press_source: dict[str, Any] | None = None
        self._secondary_closing = False
        self._secondary_serial = 0
        self._secondary_stack: list[dict[str, Any]] = []
        self.contacts_tabs: Any = None  # ft.Tabs or the compatible native contact pager.
        self.friends_list_host: ft.Container | None = None
        self.groups_list_host: ft.Container | None = None
        self._startup_update_checked = False
        self._checking_mobile_update = False
        self._hybrid_updater = None
        self._native_updater = None
        self._secure_groups = SecureGroups(self)
        self._background_messages = BackgroundMessages(self)
        self._private_chat = PrivateChat(self)
        self._functions = Functions(self)
        self._ban_appeals = BanAppeals(self)
        self._feedback = Feedback(self)
        self.app_icon = str(self.store.settings.get("app_icon") or "classic")
        if self.app_icon not in {"classic", "cat"}:
            self.app_icon = "classic"
        self._app_icon_checked = False
        self._app_icon_loading = False
        self._app_icon_pending: str | None = None
        self._app_icon_serial = 0
        self._app_icon_picker: Any = None
        self._hybrid_runtime_ready = False
        self._installing_mobile_update = False
        self._update_start_confirmed = False
        self._favorite_stars: weakref.WeakValueDictionary[tuple[str, str, int], ft.IconButton] = weakref.WeakValueDictionary()
        self._favorites_dirty = False
        self._recalling_messages: set[tuple[str, str, str, str]] = set()
        self._contact_removals: set[tuple[str, str, str]] = set()
        self._last_view_inset_bottom = 0.0
        self._stopped = False

        self.screen_host = ft.Container(expand=True, bgcolor=self.palette.bg)
        self.bottom_nav = ft.Container()
        self.root_stack = ft.Stack(
            expand=True,
            clip_behavior=ft.ClipBehavior.NONE,
            controls=[self.screen_host, self.bottom_nav],
        )
        self.configure_page()

    @property
    def modern_ui(self) -> bool:
        return self.ui_version == "new"

    @property
    def millennium_ui(self) -> bool:
        return self.ui_version == "millennium"

    @property
    def liquid_ui(self) -> bool:
        return self.ui_version == "liquid"

    @property
    def advanced_material_active(self) -> bool:
        # A saved preference must never opt other styles or older APKs into
        # unknown native controls. Internal setting name stays migration-safe.
        return bool(self.liquid_ui and self.performance_mode
                    and self._advanced_material_ready)

    @property
    def _uses_native_primary(self) -> bool:
        # Motion efficiency is independent of the optional optical treatment.
        # The new capability prevents hot Python updates from assuming that an
        # older APK supports direct, non-adjacent page transitions.
        return bool(self.liquid_ui and not self.oxygen_active and not compose_design.enabled(self) and (self._native_direct_primary_motion
                    or self.advanced_material_active))

    def _motion_service(self) -> Any:
        if self._liquid_capability_service is None:
            _, _, capability_type = liquid_design.native_controls()
            service = capability_type()
            self._liquid_capability_service = service
            registry = self.page._services
            if not any(item is service for item in registry._services):
                registry.register_service(service)
            self.page.update()
        return self._liquid_capability_service

    async def prepare_page_motion(self) -> None:
        # 启动时探测原生转场能力，能力结果决定后续控件类型；旧客户端沿用兼容路径。
        """Probe packaged scene motion without loading glass shaders in plain UIs."""
        await self._chat_composer.prepare()
        if self._native_scene_motion:
            return
        try:
            # 能力来自已安装的 APK，Python 业务代码可能比它更新。新增原生控件要让宿主报告
            # 对应能力，启动时只接受明确的肯定值，并在构造控件前选好兼容分支。
            # 例如 oxygen_dock 决定底栏，direct_primary_motion 决定页面转场，两项可以独立存在。
            result = await self._motion_service().motion_capabilities(timeout=1.0)
            self._native_scene_motion = result.get("scene_snapshot_motion") is True
            self._minimal_tabs_ready = result.get("minimal_tabs") is True
            self._oxygen_dock_ready = result.get("oxygen_dock") is True
            self._functions_grid_ready = result.get("function_grid") is True
            self._function_viewer_ready = result.get("function_viewer") is True
            self._function_sdk = 1 if result.get("function_sdk") == 1 else 0
            self._function_personalization_ready = result.get("function_personalization") is True
            self._floating_chat_ready = result.get("floating_chat") is True
            self._chat_avatar_flight_ready = (result.get("chat_avatar_flight") is True
                and liquid_design.supports_chat_avatar_flight())
            self._header_viewport_ready = result.get("header_viewport") is True
            self._floating_dialog_ready = result.get("floating_dialog_actions") is True
            self._center_tip_ready = result.get("center_tip") is True
            self._floating_ball_ready = result.get("floating_ball") is True
            self._keyboard_fixed_viewport_ready = result.get("keyboard_fixed_viewport") is True
            self._native_primary_motion_scope = (result.get("primary_motion_scope") is True
                and liquid_design.supports_primary_motion_scope())
            self._advanced_material_ready = result.get("advanced_materials") is True
            self._native_direct_primary_motion = result.get("direct_primary_motion") is True
            self._embedded_browser_ready = result.get("embedded_browser") is True
            self._feed_video_ready = result.get("feed_video") is True
            self._native_browser_ready = result.get("native_browser") is True
        except Exception:
            # Stock previews and older APKs keep their compatible controls.
            self._feed_video_ready = False
            self._native_scene_motion = False
            self._floating_chat_ready = False
            self._chat_avatar_flight_ready = False
            self._header_viewport_ready = False
            self._floating_dialog_ready = False
            self._center_tip_ready = False
            self._floating_ball_ready = False
            self._keyboard_fixed_viewport_ready = False
            self._native_primary_motion_scope = False
            self._advanced_material_ready = False
            self._native_direct_primary_motion = False

    async def _ensure_liquid_renderer(self) -> bool:
        # 玻璃风格必须确认原生渲染能力后才能进入；失败原因供风格切换回滚提示。
        """Warm the native shader before committing a style or any glass node."""
        if self._liquid_ready:
            return True
        self._liquid_unavailable_reason = ""
        try:
            self._motion_service()
            for attempt in range(2):
                try:
                    result = await asyncio.wait_for(
                        self._liquid_capability_service.capabilities(), timeout=12.0)
                except TimeoutError:
                    if attempt:
                        raise
                    # A cold GPU/service bind can outlive the first bridge call.
                    # Reuse that initialization, rather than declaring unsupported.
                    await asyncio.sleep(0)
                    continue
                if isinstance(result, dict) and result.get("retryable") is True and not attempt:
                    await asyncio.sleep(0)
                    continue
                break
            if not isinstance(result, dict):
                raise ValueError("组件没有返回有效的渲染能力信息")
            self._compose_primary_ready = bool(isinstance(result, dict)
                and result.get("compose_primary") is True and result.get("compose_protocol") == 1)
            self._compose_shell_model_ready = self._compose_primary_ready and result.get("compose_shell_model") is True
            self._compose_edge_to_edge_ready = bool(self._compose_primary_ready
                and result.get("compose_edge_to_edge") is True)
            self._embedded_browser_ready = result.get("embedded_browser") is True
            self._feed_video_ready = result.get("feed_video") is True
            self._native_browser_ready = result.get("native_browser") is True
            self._liquid_ready = (isinstance(result, dict)
                and result.get("available") is True and result.get("shader_ready") is True)
            self._liquid_native_page_motion = bool(self._liquid_ready
                and result.get("native_page_motion") is True)
            self._oxygen_dock_ready = result.get("oxygen_dock") is True
            self._advanced_material_ready = bool(self._liquid_ready
                and result.get("advanced_materials") is True)
            self._native_direct_primary_motion = bool(self._liquid_ready
                and result.get("direct_primary_motion") is True)
            self._native_scene_motion = bool(isinstance(result, dict)
                and result.get("scene_snapshot_motion") is True)
            self._minimal_tabs_ready = result.get("minimal_tabs") is True
            self._functions_grid_ready = result.get("function_grid") is True
            self._function_viewer_ready = result.get("function_viewer") is True
            self._function_sdk = 1 if result.get("function_sdk") == 1 else 0
            self._function_personalization_ready = result.get("function_personalization") is True
            self._floating_chat_ready = result.get("floating_chat") is True
            self._chat_avatar_flight_ready = (result.get("chat_avatar_flight") is True
                and liquid_design.supports_chat_avatar_flight())
            self._header_viewport_ready = result.get("header_viewport") is True
            self._floating_dialog_ready = result.get("floating_dialog_actions") is True
            self._center_tip_ready = result.get("center_tip") is True
            self._floating_ball_ready = result.get("floating_ball") is True
            self._keyboard_fixed_viewport_ready = result.get("keyboard_fixed_viewport") is True
            self._native_primary_motion_scope = bool(isinstance(result, dict)
                and result.get("primary_motion_scope") is True
                and liquid_design.supports_primary_motion_scope())
            if not self._liquid_ready:
                self._liquid_unavailable_reason = str(result.get("reason") or
                    "液态玻璃组件未能完成初始化，请重试或重新安装完整安装包")[:240]
        except Exception as exc:
            self._floating_chat_ready = False
            self._chat_avatar_flight_ready = False
            self._header_viewport_ready = False
            self._floating_dialog_ready = False
            self._center_tip_ready = False
            self._floating_ball_ready = False
            self._compose_primary_ready = False
            self._compose_edge_to_edge_ready = False
            self._liquid_ready = False
            self._liquid_native_page_motion = False
            self._advanced_material_ready = False
            self._native_direct_primary_motion = False
            if isinstance(exc, TimeoutError):
                self._liquid_unavailable_reason = "液态玻璃组件初始化超时，请稍后重试"
            else:
                detail = " ".join(str(exc).split())[:180]
                self._liquid_unavailable_reason = (
                    "液态玻璃组件初始化失败，请重试" + (f"（{detail}）" if detail else ""))
        return self._liquid_ready

    async def prepare_saved_ui(self) -> None:
        # 恢复已保存风格前先准备依赖能力；读取偏好不改变登录会话。
        # _requested_ui_version 保留磁盘选择；探测失败只让本次使用兼容 UI，不能覆盖该偏好。
        await self._chat_composer.prepare()
        if self._requested_ui_version == "liquid" and await self._ensure_liquid_renderer():
            self.ui_version = "liquid"
            self.palette = self._make_palette()
            self.configure_page()

    @property
    def effective_navigation_style(self) -> str:
        # Retain the old orb preference without letting it break modern gestures.
        return "dock" if self.oxygen_active or self.modern_ui or self.millennium_ui or self.liquid_ui else self.navigation_style

    def _primary_navigation_clearance(self) -> float:
        """Reserve the whole floating navigation within the shared SafeArea."""
        if self.oxygen_active:
            return 72
        orb = self.effective_navigation_style == "orb"
        height, bottom = (118.0, 0.0) if orb else (70.0, 10.0)
        key = getattr(self, "_nav_palette_key", None)
        if key and key[2] == self.effective_navigation_style:
            height = float(self.bottom_nav.height or height)
            bottom = float(self.bottom_nav.bottom or bottom)
        # The notch starts 4px above the orb wrapper and rises a further
        # 90 * .096px when selected. Reserve that maximum on every primary
        # page, including while selection is animating between pages.
        rise = 0.0
        if orb:
            notch = getattr(self, "_orb_notch", None)
            rise = max(0.0, -float(getattr(notch, "top", None) or -4.0))
            rise += float(getattr(notch, "height", None) or 90.0) * 0.096
        # Root content and navigation already share one native SafeArea;
        # adding system padding here would count the bottom inset twice.
        return max(112.0, math.ceil(height + bottom + rise + 12.0))

    def _make_palette(self) -> ThemePalette:
        accent = str(self.store.settings.get("accent") or ACCENT_CHOICES["海蓝"])
        if accent not in ACCENT_CHOICES.values():
            accent = ACCENT_CHOICES["海蓝"]
        override = getattr(self, "_function_appearance_override", {}) or {}
        accent = override.get("accent", accent)
        palette = ThemePalette(self.dark, accent, modern=self.modern_ui,
                               millennium=self.millennium_ui, liquid=self.liquid_ui)
        if "accent" in override:
            # 简约/千禧年的固定主题色也允许被已授权功能临时覆盖；撤销后重新计算原主题。
            palette.accent = accent
            channels = [int(accent[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            luminance = sum(w * (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4)
                            for c, w in zip(channels, (.2126, .7152, .0722)))
            palette.on_accent = "#111111" if luminance > .45 else "#FFFFFF"
        return palette

    def _refresh_function_effects(self) -> None:
        """功能只能更新声明过的视觉槽；不保存主题，不重建账号或业务状态。"""
        self._functions.refresh_effects()

    def _function_animation(self, duration, curve):
        override = getattr(self, "_function_motion_override", {}) or {}
        curves = {"easeOutCubic": ft.AnimationCurve.EASE_OUT_CUBIC,
                  "easeOutQuart": ft.AnimationCurve.EASE_OUT_QUART, "linear": ft.AnimationCurve.LINEAR}
        return ft.Animation(override.get("duration_ms", duration), curves.get(override.get("curve"), curve))

    @property
    def phone(self) -> str:
        return self.session.get("phone", "")

    @property
    def _feedback_log(self) -> FeedbackLog:
        return FeedbackLog(self.store.root, self._cache_scope(), APP_VERSION)

    def _cache_scope(self) -> str:
        # 账号缓存按服务端和手机号隔离。直连与樱花属于同一台服务端，沿用原有缓存。
        return hashlib.sha256(
            f"{server_storage_url(self.api.base_url)}\n{self.phone}".encode("utf-8")
        ).hexdigest()

    def _wallpaper_spec(self, friend_id: str | None = None) -> dict[str, Any]:
        buckets = self.store.settings.get("wallpapers", {})
        scope = buckets.get(self._cache_scope(), {}) if isinstance(buckets, dict) else {}
        if not isinstance(scope, dict):
            return {}
        friends = scope.get("friends", {})
        value = (friends.get(friend_id, {}) if isinstance(friends, dict) else {}) if friend_id is not None else scope.get("app", {})
        return dict(value) if isinstance(value, dict) else {}

    def _wallpaper_path(self, friend_id: str | None = None) -> str:
        if self.millennium_ui:
            return millennium_design.fixed_wallpaper_path()
        record = self._wallpaper_spec(friend_id)
        path = str(record.get("path") or "")
        return path if record.get("enabled") and path and Path(path).is_file() else ""

    def _set_wallpaper(self, friend_id: str | None, record: dict[str, Any]) -> None:
        # 保存当前作用域的壁纸选择；主界面和聊天背景的配置分别管理。
        if self.millennium_ui:
            return
        previous = self.store.settings.get("wallpapers")
        buckets = dict(previous) if isinstance(previous, dict) else {}
        old_scope = buckets.get(self._cache_scope(), {})
        scoped = dict(old_scope) if isinstance(old_scope, dict) else {}
        if friend_id is None:
            scoped["app"] = dict(record)
        else:
            friends = dict(scoped.get("friends") or {})
            friends[friend_id] = dict(record)
            scoped["friends"] = friends
        buckets[self._cache_scope()] = scoped
        self.store.settings["wallpapers"] = buckets
        try:
            self.store.save_settings()
        except OSError:
            if previous is None:
                self.store.settings.pop("wallpapers", None)
            else:
                self.store.settings["wallpapers"] = previous
            raise

    def _wallpaper_art(self, path: str, *, chat: bool = False) -> ft.Control | None:
        if self.liquid_ui:
            art = liquid_design.wallpaper_art(self, path, chat=chat)
        elif self.millennium_ui:
            art = millennium_design.wallpaper_art(self, chat=chat)
        elif not path:
            return None
        else:
            art = ft.Stack(fit=ft.StackFit.EXPAND, controls=[
                ft.Image(src=path, fit=ft.BoxFit.COVER, cache_width=1440, gapless_playback=True,
                         error_content=ft.Container(bgcolor=self.palette.bg)),
                ft.Container(bgcolor=_with_opacity(0.30 if chat else 0.55,
                                                  "#000000" if self.dark else "#FFFFFF")),
            ])
        if art is not None and self._keyboard_fixed_viewport_ready:
            # Only the wallpaper keeps its unobscured canvas. Inputs, results,
            # dialogs and chat composers still avoid the keyboard normally.
            return liquid_design.keyboard_fixed_viewport_type()(content=art, expand=True)
        return art

    def _sync_global_wallpaper(self, *, sync_compose: bool = True) -> None:
        # 原地更新共享壁纸层，使转场与页面使用同一底图，避免每页重新加载照片。
        safe_area = getattr(self, "_root_safe_area", None)
        if safe_area is not None:
            # Only clients advertising explicit inset support paint through
            # system bars. Older APKs retain this shared SafeArea.
            safe = not (compose_design.enabled(self) and self._compose_edge_to_edge_ready)
            # Flet's left/top/right/bottom are numeric positioning fields.
            # The system-inset switches have separate avoid_intrusions_* names.
            safe_area.avoid_intrusions_left = safe_area.avoid_intrusions_top = safe
            safe_area.avoid_intrusions_right = safe_area.avoid_intrusions_bottom = safe
            # The measured primary header reserves this inset for its controls;
            # its backdrop must still reach behind the status/camera area.
            if self._header_viewport_ready:
                safe_area.avoid_intrusions_top = False
        root = getattr(self, "_root_scene", None)
        if root is not None:
            root.bgcolor = self.palette.bg
        scene = getattr(self, "_scene_host", None)
        if getattr(scene, "_c", "") == "JimiSceneStack":
            scene.liquid_scroll = self.liquid_ui
        path = self._wallpaper_path()
        layer = getattr(self, "_global_wallpaper_layer", None)
        if layer is not None:
            layer.bgcolor = self.palette.bg
        if layer is not None and layer.data != (path, self.dark, self.ui_version):
            layer.data = (path, self.dark, self.ui_version)
            layer.content = self._wallpaper_art(path)
        full_background = bool(path or self.liquid_ui or self.millennium_ui)
        self.screen_host.bgcolor = "#00000000" if full_background else self.palette.bg
        for pane in getattr(self, "_primary_panes", {}).values():
            view = pane.content.content
            if isinstance(view, ft.Container):
                view.bgcolor = "#00000000" if full_background else self.palette.bg
        if sync_compose:
            compose_design.sync(self)

    def _refresh_wallpaper_ui(self, friend_id: str | None) -> None:
        if friend_id is None:
            self._sync_global_wallpaper()
            self.bottom_nav = self.build_bottom_navigation()
            self.root_stack.controls[1] = self.bottom_nav
            if self._secondary_stack and self._secondary_stack[-1]["kind"] == "appearance":
                self.open_appearance_page(replace=True)
        if friend_id is not None:
            profile_background = getattr(self, "_profile_chat_wallpaper", None)
            if profile_background and profile_background[:2] == (self._cache_scope(), friend_id):
                profile_background[2].content = self._wallpaper_art(self._wallpaper_path(friend_id), chat=True)
        for entry in self._secondary_stack:
            if (entry.get("wallpaper_friend_id") != friend_id or entry["kind"] == "image"
                    or entry.get("closing")):
                continue
            path = self._wallpaper_path(friend_id)
            background = entry.get("chat_wallpaper")
            if background is not None:
                # The frame owns this retained canvas; do not create a second
                # independently decoded/scaled copy inside the conversation.
                background.bgcolor = self.palette.bg
                background.content = self._wallpaper_art(path, chat=True)
                if entry.get("native_frame"):
                    entry["surface"].background_image = path
                continue
            background = self._secondary_wallpaper_background(path, entry["kind"])
            if entry.get("native_frame"):
                entry["surface"].background = background
                entry["surface"].background_image = path if background is not None else ""
                entry["surface"].background_colors = (
                    liquid_design.wallpaper_colors(self) if self.liquid_ui and background is None else [])
            elif entry.get("frame_backdrop") is not None:
                entry["frame_backdrop"].content = background
        self.page.update()

    def _secondary_wallpaper_background(self, path: str, kind: str) -> ft.Control | None:
        if not path or kind == "image":
            return None
        return ft.Container(expand=True, bgcolor=self.palette.bg, ignore_interactions=True,
            content=self._wallpaper_art(path, chat=kind in {"chat", "profile"}))

    def wallpaper_settings_card(self, friend_id: str | None = None) -> ft.Control:
        # 设置页只收集用户选择并委托持久化路径；异步文件选择返回后需维护原页面归属。
        if not self.feature_enabled("chat_wallpaper" if friend_id else "wallpaper"):
            return ft.Container(visible=False)
        if self.millennium_ui:
            return ft.Container(height=0, visible=False)
        scope = self._cache_scope()
        visual_serial = self._ui_switch_serial
        visual_version = self.ui_version
        def current() -> bool:
            return (scope == self._cache_scope() and not self.millennium_ui
                    and visual_serial == self._ui_switch_serial and visual_version == self.ui_version)
        setting = self._wallpaper_spec(friend_id)
        switch = ft.Switch(value=bool(self._wallpaper_path(friend_id)), active_color=self.palette.accent)
        choose = ft.TextButton("更换照片" if setting.get("path") else "选择照片")
        picking = False

        async def pick(_: Any = None) -> None:
            nonlocal picking
            if picking or not current() or self._full_account_ban or self._policy_pending():
                return
            picking = True
            try:
                files = await ft.FilePicker().pick_files(dialog_title="选择背景照片", allow_multiple=False,
                    with_data=True, compression_quality=0, file_type=ft.FilePickerFileType.CUSTOM,
                    allowed_extensions=["jpg", "jpeg", "png", "webp"])
                if not files or not current():
                    return
                selected = files[0]
                content = selected.bytes
                if content is None and selected.path:
                    content = await asyncio.to_thread(Path(selected.path).read_bytes)
                if not current():
                    return
                path = await asyncio.to_thread(self.store.save_wallpaper, scope, content or b"")
                if not current() or self._full_account_ban or self._policy_pending():
                    return
                self._set_wallpaper(friend_id, {"path": path, "enabled": True})
                choose.content = "更换照片"
                self._refresh_wallpaper_ui(friend_id)
            except (ApiError, OSError) as exc:
                self.show_snack(str(exc), True)
            finally:
                picking = False
                if current():
                    switch.value = bool(self._wallpaper_path(friend_id))
                    self.page.update()

        async def toggle(event: Any) -> None:
            if not current() or self._full_account_ban or self._policy_pending():
                return
            record = self._wallpaper_spec(friend_id)
            if event.control.value and not (record.get("path") and Path(record["path"]).is_file()):
                await pick()
                return
            try:
                record["enabled"] = bool(event.control.value)
                self._set_wallpaper(friend_id, record)
                self._refresh_wallpaper_ui(friend_id)
            except OSError as exc:
                switch.value = bool(self._wallpaper_path(friend_id))
                self.show_snack(str(exc), True)

        switch.on_change = toggle
        choose.on_click = pick
        content = ft.Column(tight=True, spacing=6, controls=[
            ft.Row(controls=[ft.Icon(ft.Icons.IMAGE_OUTLINED, color=self.palette.accent),
                ft.Text("设置当前聊天背景" if friend_id is not None else "应用照片背景",
                        expand=True, size=15, weight=ft.FontWeight.W_600, color=self.palette.text), switch]),
            choose,
        ])
        if friend_id is None:
            return ui_picker.appearance_section(self, content)
        return self.card(content, padding=14)

    @staticmethod
    def _chat_cache_key(chat: dict[str, Any]) -> str:
        return f"chat:{chat['type']}:{chat['id']}"

    @staticmethod
    def _cached_records(value: Any) -> list[dict[str, Any]]:
        return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []

    def _restore_contacts_cache(self) -> None:
        scope = self._cache_scope()
        if scope != self._contacts_scope:
            cached = self.store.read_cache(scope, "contacts") if self.phone else {}
            self.friends = self._cached_records(cached.get("friends"))
            self.groups = self._cached_records(cached.get("groups"))
            self._contacts_scope = scope

    def _queue_cache(self, name: str, value: dict[str, Any]) -> None:
        # 在调度前冻结账号和数据，退出会话/切换账号不影响已确认消息的落盘。
        # 先冻结账号和数据再调度写盘；冷加载尚未完成时保留待合并尾部，不能覆盖未读完整历史。
        scope = self._cache_scope()
        # Freeze only our own in-memory JSON data using the fast builtin codec.
        # JSON encoding and disk work happen on the worker, never in a tap's
        # event handler. These bytes are never read from a file or the network.
        payload = marshal.dumps(value)
        loading = getattr(self, "_chat_cache_loading", None)
        if loading and loading["scope"] == scope and loading["name"] == name:
            loading["dirty"], loading["value"] = True, payload
            self._chat_cache_pending[(scope, name)] = loading
            self._performance.remember_chat(scope, name, dict(value, _partial=True,
                _history_count=max(loading.get("history_count", 0),
                    getattr(self, "_chat_record_offset", 0) + len(value.get("messages", [])))))
            return  # A cold load must merge history before persisting its tail.
        pending = getattr(self, "_chat_cache_pending", {}).get((scope, name))
        if pending is not None:
            pending["dirty"], pending["value"] = True, payload
        token = self._performance.begin_cache_write(scope, name)
        if token is not None:
            self._performance.remember_chat(scope, name, value)
        try:
            self.page.run_task(self._write_local_cache, scope, name, payload, time.time_ns(), token,
                               self._outgoing_cache_snapshot(scope, name))
        except Exception:
            self._performance.finish_cache_write(token)
            raise

    def _persist_cache_snapshot(self, scope: str, name: str, payload: str | bytes, revision: int) -> dict | None:
        if isinstance(payload, bytes):
            payload = json.dumps(marshal.loads(payload), ensure_ascii=False)
        return self.store.write_cache(scope, name, payload, revision)

    def _local_cache_lock(self, scope: str, name: str) -> asyncio.Lock:
        locks = getattr(self, "_local_cache_locks", None)
        if locks is None:
            locks = self._local_cache_locks = weakref.WeakValueDictionary()
        key = (scope, name)
        lock = locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            locks[key] = lock
        return lock

    async def _write_local_cache(self, scope: str, name: str, payload: str | bytes, revision: int,
                                 performance_token: tuple | None = None,
                                 outgoing_snapshot: tuple = ()) -> None:
        # 同一账号/缓存键串行落盘；只有快照确认写入后才退休对应待发覆盖记录。
        token = performance_token or self._performance.begin_cache_write(scope, name)
        pending = getattr(self, "_chat_cache_pending", {}).get((scope, name))
        preview = None
        try:
            async with self._local_cache_lock(scope, name):
                preview = await asyncio.to_thread(self._persist_cache_snapshot, scope, name, payload, revision)
                self._retire_cached_outgoing(scope, name, outgoing_snapshot)
                if (pending is not None and self._chat_cache_pending.get((scope, name)) is pending
                        and pending.get("value") is payload):
                    self._chat_cache_pending.pop((scope, name), None)
        except (OSError, sqlite3.Error, ValueError, TypeError, EOFError):
            if not self._cache_warning_shown:
                self._cache_warning_shown = True
                self.show_snack("本地记录保存失败，请检查存储空间", True)
        finally:
            self._performance.finish_cache_write(token, preview)

    def _save_current_chat(self) -> None:
        if self.active_chat:
            self._queue_cache(self._chat_cache_key(self.active_chat), {
                "messages": self.chat_messages, "next_index": self.chat_next_index,
            })

    def _media_source(self, url: str) -> str:
        # 优先返回已租约保护的本地图片；缺失时按账号和 URL 限频调度下载，界面可先使用在线地址。
        if not url or urllib.parse.urlparse(url).scheme not in {"http", "https"}:
            return url
        scope = self._cache_scope()
        path = self.store.media_path(scope, url)
        protect_cache_path(path)
        if path.is_file():
            return str(path)
        key = (scope, url)
        now = time.monotonic()
        if self.phone and now - self._media_attempts.get(key, float("-inf")) > 60:
            self._media_attempts[key] = now
            self.page.run_task(self._download_cached_media, scope, url)
        return url

    async def _download_cached_media(self, scope: str, url: str) -> None:
        # 限制并发下载并在工作线程写文件；只对当前账号的 UI 发出刷新。
        try:
            async with self._media_download_slots:
                await asyncio.to_thread(self.store.save_media, scope, url)
            if scope == self._cache_scope():
                controller = compose_design.current(self)
                if controller is not None:
                    controller.media_ready(url)
        except (OSError, ValueError):
            pass  # 媒体下载失败不影响文字记录，也不刷屏提示。

    def _sync_status(self) -> ft.Row:
        return ft.Row(
            height=24, spacing=6, alignment=ft.MainAxisAlignment.CENTER,
            controls=[
                ft.ProgressRing(width=13, height=13, stroke_width=1.6,
                                color=self.palette.accent, visible=False),
                ft.Text("", size=11, color=self.palette.subtext),
            ],
        )

    def _set_sync_status(self, status: ft.Row | None, busy: bool, text: str = "") -> None:
        if status is not None:
            status._network_error_scope = None
            if status.controls[0].visible == busy and status.controls[1].value == text:
                return
            status.controls[0].visible = busy
            status.controls[1].value = text
            compose_design.sync(self)
            try:
                status.update()
            except Exception:
                pass

    @staticmethod
    def _is_connection_error(error: ApiError) -> bool:
        return error.code in {"CONNECTION_ERROR", "TIMEOUT"}

    def _server_reachable(self, scope: str) -> None:
        # A heartbeat proves reachability, not that contacts/messages are fresh.
        # Clear only old transport warnings; keep active sync spinners/business errors.
        if self._stopped or scope != self._cache_scope():
            return
        if self.store.settings.get("secure_group_scope"):
            self.page.run_task(self._secure_groups.sweep)
            self._secure_groups.schedule_residue()
        for status in (self._contacts_status, self._chat_status):
            if status is not None and getattr(status, "_network_error_scope", None) == scope:
                self._set_sync_status(status, False)

    def _show_sync_error(self, status: ft.Row | None, scope: str,
                         error: ApiError, message: str) -> None:
        transport_error = self._is_connection_error(error)
        if transport_error:
            self._sync_connection[scope] = False
        self._set_sync_status(status, False, message if transport_error else str(error))
        if status is not None and transport_error:
            status._network_error_scope = scope

    def _begin_sync_notice(self, scope: str, status: ft.Row | None, text: str) -> dict[str, Any]:
        # 一次程序会话只提示首次同步，不因打开另一个聊天/返回首页重复提示。
        # 同步提示拥有独立令牌，防止前一个慢请求收尾时关闭后一个请求的加载状态。
        first = scope not in self._sync_connection
        if first:
            self._sync_connection[scope] = None
        notice = dict(scope=scope, status=status, text=text,
                      started=time.monotonic() if first else None)
        if first:
            self._set_sync_status(status, True, text)
        return notice

    def _received_sync_notice(self, notice: dict[str, Any]) -> None:
        scope = notice["scope"]
        recovered = self._sync_connection.get(scope) is False
        self._sync_connection[scope] = True
        # 失败期间的定时重试保持安静，收到成功响应才确认已恢复连接。
        if recovered and notice["started"] is None:
            notice["started"] = time.monotonic()
            self._set_sync_status(notice["status"], True, notice["text"])

    async def _finish_sync_notice(self, notice: dict[str, Any], *, failed: bool) -> None:
        if notice["started"] is not None and not failed:
            await asyncio.sleep(max(0.0, 0.25 - (time.monotonic() - notice["started"])))
        if not failed:
            self._set_sync_status(notice["status"], False)

    def configure_page(self) -> None:
        # Android 最近任务和系统后台界面只显示简洁的产品名。
        # 建立窗口、主题、尺寸与系统返回回调；只配置界面壳，不创建另一份账号状态。
        self.page.title = APP_TASK_TITLE
        self.page.padding = 0
        self.page.spacing = 0
        self.page.bgcolor = self.palette.bg
        self.page.theme_mode = ft.ThemeMode.DARK if self.dark else ft.ThemeMode.LIGHT
        if self.millennium_ui:
            self.page.theme_mode = ft.ThemeMode.LIGHT
        platform_text = str(self.page.platform or "").lower()
        self.page.theme = ft.Theme(
            color_scheme_seed=self.palette.accent,
            use_material3=True,
            font_family=_preferred_chinese_font(platform_text),
            # Paint the real scene behind the camera/status area. Android's
            # contrast scrim must not tint a separate strip above the wallpaper.
            system_overlay_style=ft.SystemOverlayStyle(
                status_bar_color="#00000000",
                enforce_system_status_bar_contrast=False,
            ),
            # 自绘卡片展开是唯一的路由转场，不能再叠加平台默认的向上滑入。
            page_transitions=ft.PageTransitionsTheme(
                android=ft.PageTransitionTheme.NONE,
                ios=ft.PageTransitionTheme.NONE,
                windows=ft.PageTransitionTheme.NONE,
                macos=ft.PageTransitionTheme.NONE,
                linux=ft.PageTransitionTheme.NONE,
            ),
        )
        if self.modern_ui:
            self.page.theme.color_scheme = modern_design.neutral_color_scheme(self.palette)
            fonts = dict(self.page.fonts or {})
            # Hot snapshots use their own verified resources; Flutter otherwise
            # keeps the APK's original relative assets directory.
            from jimi_update_boot import asset_path
            fonts["Geist"] = asset_path("fonts/Geist-Regular.ttf")
            self.page.fonts = fonts
            cjk_font = _preferred_chinese_font(platform_text)
            self.page.theme.font_family = "Geist"
            self.page.theme.text_theme = ft.TextTheme(**{
                key: ft.TextStyle(font_family="Geist", font_family_fallback=[cjk_font, "sans-serif"])
                for key in ft.TextTheme.__dataclass_fields__
            })
        self.page.dark_theme = self.page.theme
        if self.millennium_ui:
            self.page.theme.color_scheme = millennium_design.aero_color_scheme(self.palette)
        elif self.liquid_ui:
            self.page.theme.color_scheme = liquid_design.color_scheme(self.palette)
        if any(name in platform_text for name in ("windows", "linux", "macos")):
            self.page.window.width = 390
            self.page.window.height = 844
            self.page.window.min_width = 320
            self.page.window.min_height = 640
        self.page.on_disconnect = lambda _: self.stop()
        self.page.on_close = lambda _: self.stop()
        self.page.on_connect = self._resume_online_tasks
        self.page.on_app_lifecycle_state_change = self._handle_online_lifecycle
        self.page.on_view_pop = self._handle_system_view_pop
        self.page.on_media_change = self._handle_page_media_change
        self.page.on_resize = self._handle_page_resize
        if self.page.views:
            root_view = self.page.views[0]
            root_view.can_pop = False
            root_view.on_confirm_pop = self._handle_root_confirm_pop

    async def _handle_root_confirm_pop(self, event: Any) -> None:
        # 协调系统返回、弹层与退出确认；先让当前二级页面或输入状态消化返回动作。
        """二级页先返回；一级页两秒内连续两次系统返回才退出。"""
        root_view = event.control
        if self._ban_appeals.view is not None:
            await root_view.confirm_pop(False)
            self._ban_appeals.close()
            return
        if self._secondary_stack:
            self._last_exit_back_at = None
            await root_view.confirm_pop(False)
            self.go_back()
            return
        if self._oxygen_page_back():
            self._last_exit_back_at = None
            await root_view.confirm_pop(False)
            return
        if self.active_tab == "search" and self.aurora_active:
            self._last_exit_back_at = None
            await self.dismiss_search_input()
            await root_view.confirm_pop(False)
            return
        if self.active_tab == "search" and self.restore_search_home():
            self._last_exit_back_at = None
            await root_view.confirm_pop(False)
            return
        now = time.monotonic()
        previous = self._last_exit_back_at
        if previous is not None and 0 <= now - previous <= 2.0:
            self._last_exit_back_at = None
            await root_view.confirm_pop(True)
            return
        self._last_exit_back_at = now
        await root_view.confirm_pop(False)
        self.show_snack("再侧滑返回一次退出程序")

    def _handle_page_resize(self, event: Any) -> None:
        # Picker and layout changes send their own patches. A geometry sample
        # with no change must not trigger Flet's automatic page-wide diff.
        ft.context.mark_update_called()
        ui_picker.dismiss_active_picker(self)
        self._sync_legacy_search_layout(height=getattr(event, "height", None))

    def _sync_legacy_search_layout(self, *, height: float | None = None, update: bool = True) -> None:
        """Rearrange the existing search controls when its viewport rotates."""
        if self._header_viewport_ready and getattr(self, "_primary_search_viewport", None) is not None:
            # The native viewport measures/clamps the toolbar locally, retaining
            # the input and result scroll state during rotation and IME frames.
            return
        column = getattr(self, "_legacy_search_column", None)
        if (column is None or self.modern_ui or self._stopped
                or (update and compose_design.enabled(self))):
            return
        compact = float(height or self.page.height or 844) <= 420
        if compact == self._legacy_search_compact:
            return
        self._legacy_search_compact = compact
        scroll = self._legacy_search_scroll
        if compact:
            scroll.controls = self._legacy_search_controls
            column.controls = [scroll, self._legacy_search_result_host]
        else:
            scroll.controls = []
            column.controls = [*self._legacy_search_controls, self._legacy_search_result_host]
        if update and column.parent is not None:
            column.update()

    def _handle_page_media_change(self, media: Any) -> None:
        """覆盖 Android 返回手势先收起软键盘、未触发 View pop 的情况。"""
        ft.context.mark_update_called()
        self._sync_legacy_search_layout()
        # IME animation sends many inset samples. It is geometry, not a reason
        # to serialize every contact/result or look up each cached avatar.
        compose_design.sync_geometry(self)
        try:
            bottom = float(media.view_insets.bottom or 0.0)
        except (AttributeError, TypeError, ValueError):
            return
        was_open = self._last_view_inset_bottom > 0.5
        is_open = bottom > 0.5
        self._last_view_inset_bottom = bottom
        if (
            was_open
            and not is_open
            and self.active_tab == "search"
            and self.aurora_active
        ):
            self.page.run_task(self.dismiss_search_input)

    def feature_enabled(self, key: str) -> bool:
        state = getattr(self, "_feature_flags", None)
        return state.enabled(key) if state is not None else True

    def feature_control(self, key: str, control: ft.Control) -> ft.Control:
        if not self.feature_enabled(key):
            control.visible = False
        return control

    def _apply_feature_switches(self, previous: dict[str, bool]) -> None:
        # 远端开关改变后撤销相关任务与入口，必要时退出受影响二级页；更新现有主界面模型。
        self._background_messages.schedule()
        self._private_chat.schedule()
        self._floating_shortcuts.sync()
        if not self.feature_enabled("web_search"):
            browser_design.detach(self)
        if not self.feature_enabled("functions"):
            self._functions.closed()
            self._functions.shutdown()
        # 看实际可用性才会发现父开关带来的变化。例如发送总开关关闭时，图片等子项自身
        # 即使仍为开启也会失效。增加子开关要对照 PARENTS、DETAIL_FEATURES 和下方清理逻辑。
        changed = {key for key in previous
                   if effective_enabled(previous, key) != self.feature_enabled(key)}
        if "search_preferences" in changed:
            self._sync_recommendation_banner()
        if "local_search" in changed:
            self._normal_search_generation += 1
            self._normal_search_pending = self._retained_search_result = None
        if "ai_search" in changed:
            self.ai_request_generation += 1
        self._primary_scene_key = None
        self._primary_mine_key = None
        stack = list(self._secondary_stack)
        # Attachment policy can update the open composer without discarding a
        # draft or leaving the room. Other switch changes retain their guards.
        upload_flags = set(CHAT_UPLOAD_FLAGS.values())
        if changed & upload_flags:
            self._chat_composer.refresh_upload_policy()
        affected = changed - upload_flags
        for key in changed - upload_flags:
            parent = PARENTS.get(key)
            while parent:
                affected.add(parent)
                parent = PARENTS.get(parent)
        disabled_detail = any(entry.get("kind") != "policies" and
            DETAIL_FEATURES.get(entry.get("kind", ""), entry.get("kind", "")) in affected for entry in stack)
        if self.active_chat and any(key in changed for key in ("friends", "groups", "send_messages")):
            disabled_detail = True
        if disabled_detail:
            self.close_dialog()
            self._clear_secondary_views(update=False)
            for entry in reversed(stack):
                self._after_secondary_pop(entry)
        if not self.feature_enabled("local_search"):
            self._compose_last_search = None
        if not self.feature_enabled("ai_search"):
            self.ai_context = []
            self.stop_thinking_strip_animation()
        if not self.phone or not self._startup_access_ready or self._full_account_ban or self._policy_pending():
            return
        # edition 是用户保存的偏好，oxygen_active 还受服务端功能开关影响。这里只拆旧场景、
        # 重选当前能显示的页签。若同时改写偏好，管理员恢复功能后用户的模式选择会丢失。
        if "oxygen" in changed and self.store.settings.get("edition") == "oxygen":
            from jimi_oxygen import detach
            detach(self)
            self._navigation_generation += 1
            self._primary_panes.clear()
            self._primary_current = self._compose_primary = None
            self.active_tab = "home" if self.oxygen_active else "mine"
            self.rebuild_shell()
            return
        if compose_design.current(self) is not None:
            compose_design.sync(self)
        elif not self._secondary_stack:
            self.show_primary(self.active_tab, animate=False)
        elif self.active_tab == "mine" and "edition_switch" in changed:
            # A secondary transition may still reference its source card.
            self._edition_menu_refresh_pending = True

    def stop(self) -> None:
        # 这是客户端连接停止入口；普通 HIDE/PAUSE 另走 _handle_online_lifecycle，不能等同于 logout。
        # 解除交互、停止原生展示并推进各任务代次；工作线程中的已提交业务操作仍允许完成收尾。
        self._floating_shortcuts.detach()
        if prompt := getattr(self, "_oxygen_grant_prompt", None):
            prompt[2]()
        if self.oxygen_active or self._oxygen_search is not None:
            from jimi_oxygen import detach
            detach(self)
        self._chat_composer.set_active(False)
        self.ai_request_generation += 1
        if self.followup_input is not None:
            self.followup_input.disabled = False
        if getattr(self, "followup_thinking", None) is not None:
            self.followup_thinking.height = 0
            self.followup_thinking.content = None
        self.stop_thinking_strip_animation()
        self._functions.shutdown()
        for name in ("_search_composer", "_ai_composer"):
            bridge = getattr(self, name, None)
            if bridge is not None:
                bridge.set_active(False)
                bridge.clear_attachments()
        self.page.run_task(self._chat_media.stop)
        self._feature_flags.stop()
        self._clear_tip()
        self._background_messages.visible = False
        self._background_messages.schedule()
        browser_design.detach(self)
        self._performance.suspend()
        cleanup = getattr(self, "_storage_cleanup_ui", None)
        if cleanup is not None:
            cleanup.detach()
        ui_picker.dispose_active_picker(self, update=False)
        self._last_exit_back_at = None
        self._stopped = True
        for scope in self._primary_motion_scopes.values():
            if scope.moving:
                scope.moving = False
                try:
                    scope.update()
                except Exception:
                    pass  # The client may already be disconnected/unmounted.
        if self._hybrid_updater is not None:
            self._hybrid_updater.cancel.set()
        self._contacts_poll_started = False
        self._heartbeat_started = False
        self._heartbeat_generation += 1
        self._navigation_generation += 1
        self._primary_request += 1
        self._poll_generation += 1
        self.chat_epoch += 1
        self.aurora_generation += 1
        self._normal_search_generation += 1
        for task in self._search_catalog_requests.values():
            task.cancel()  # Read-only downloads may be restarted safely on resume.
        self._search_catalog_requests.clear()
        for executor in self._api_workers.values():
            # Do not silently discard a queued message/upload/account mutation.
            executor.shutdown(wait=False)
        self._api_workers.clear()

    def _start_heartbeat(self) -> None:
        if self._stopped or not self.phone or self._heartbeat_started:
            return
        self._heartbeat_started = True
        self._heartbeat_generation += 1
        self._heartbeat_wakeup = asyncio.Event()
        self.page.run_task(self.heartbeat_loop, self._heartbeat_generation, self._heartbeat_wakeup)

    async def _resume_online_tasks(self, _: Any = None, *, check_app_permissions=False) -> None:
        # 恢复前台时重启必要轮询和准备工作；只为已有账号恢复在线任务，登录页仍可正常工作。
        self._last_exit_back_at = None
        self._background_messages.visible = True
        self._background_messages.schedule()
        self.page.run_task(self._background_messages.consume_click)
        self.page.run_task(self._background_messages.startup)
        was_stopped = self._stopped
        self._stopped = False
        self._secure_groups.schedule_residue()
        self._floating_shortcuts.sync(update=True)
        if self._functions._pending_theme_refresh:
            self._functions.refresh_effects()
        self._feature_flags.start()
        self._sync_chat_input_focus()
        self._private_chat.resume(reattached=was_stopped)
        self._performance.resume()
        cleanup = getattr(self, "_storage_cleanup_ui", None)
        if cleanup is not None:
            cleanup.resume()
        # Login, policies and update checks must recover even before an account
        # exists. Only account polling depends on a signed-in session.
        if not self.phone:
            return
        from jimi_personalization import resume
        resume(self, check_permissions=check_app_permissions)
        self._sync_recommendation_banner()
        if (was_stopped and self.oxygen_active and self._startup_access_ready
                and not self._full_account_ban and not self._policy_pending()
                and hasattr(self, "_scene_host") and self._root_scene in self._scene_host.controls):
            self.show_primary(self.active_tab, animate=False)
        elif (feed := getattr(self, "_oxygen_feed", None)) is not None and self.active_tab == "home":
            feed.resume_inline()
        if self.oxygen_active and self._startup_access_ready:
            from jimi_oxygen_feed import consume_anime_share
            self.page.run_task(consume_anime_share, self)
        if not self._contacts_poll_started and not self._full_account_ban and not self._policy_pending():
            self._contacts_poll_started = True
            self._poll_generation += 1
            self.page.run_task(self.contacts_poll_loop, self._poll_generation)
        self._start_heartbeat()
        if self._heartbeat_wakeup is not None:
            self._heartbeat_wakeup.set()
        if was_stopped and self.active_chat is not None:
            self.page.run_task(self.chat_poll_loop, self.chat_epoch)
        if was_stopped:
            pending = self._normal_search_pending
            self._normal_search_pending = None
            if (pending is not None and pending[1] == self._cache_scope()
                    and pending[2] is self.search_result_host and self.active_tab == "search"
                    and not self._secondary_stack and not self._full_account_ban
                    and not self._policy_pending() and self.search_query()):
                # Keep the original timestamp and origin on a connection retry.
                # A suggestion copied into the field is not newly authored text.
                _, _, _, record, session = pending
                if self.search_query() == record["query"]:
                    self.page.run_task(self.perform_normal_search, record=record, session=session)
                else:
                    self.queue_search(self.perform_normal_search)

    async def _handle_online_lifecycle(self, event: Any) -> None:
        if event.state in (ft.AppLifecycleState.RESUME, ft.AppLifecycleState.SHOW):
            await self._resume_online_tasks(check_app_permissions=event.state == ft.AppLifecycleState.RESUME)
        else:
            self._chat_composer.set_active(False)
            if self._oxygen_search is not None:
                self._oxygen_search.composer.set_active(False)
                self._oxygen_search.speech.reset()
            feed = getattr(self, "_oxygen_feed", None)
            if feed is not None:
                feed.stop_inline()
            for name in ("_search_composer", "_ai_composer"):
                bridge = getattr(self, name, None)
                if bridge is not None:
                    bridge.set_active(False)
            if event.state in (ft.AppLifecycleState.HIDE, ft.AppLifecycleState.PAUSE,
                               ft.AppLifecycleState.DETACH):
                self._feature_flags.stop()
            self._background_messages.visible = False
            self._background_messages.schedule()
            self._performance.suspend()

    async def heartbeat_loop(self, generation: int, wakeup: asyncio.Event) -> None:
        from jimi_personalization import refresh_active_apps
        # 心跳独立通道避免被大请求阻塞；唤醒事件支持恢复前台时立即刷新，代次控制旧循环退出。
        try:
            while not self._stopped and generation == self._heartbeat_generation and self.phone:
                wakeup.clear()
                if getattr(getattr(self, "_background_messages", None), "visible", False):
                    refresh_active_apps(self)
                try:
                    await self.call_api(self.api.heartbeat, self.phone)
                    if generation == self._heartbeat_generation and not self._stopped:
                        await self._ban_appeals.check_result()
                except ApiError:
                    # Cached membership can expire while the server is offline.
                    self._refresh_plus_quota_ui()
                if self._stopped or generation != self._heartbeat_generation:
                    break
                try:
                    await asyncio.wait_for(wakeup.wait(), timeout=10)
                except asyncio.TimeoutError:
                    pass
        finally:
            if generation == self._heartbeat_generation:
                self._heartbeat_started = False

    def build_startup_screen(self) -> ft.Control:
        """只显示名称与加载状态的本地等待页，不启动额外任务。"""
        dark = self.dark
        ink = "#EEEEEE" if dark else "#222222"
        muted = "#999999" if dark else "#777777"
        return ft.Container(
            data="startup-wait-screen", expand=True,
            bgcolor="#141414" if dark else "#FAFAFA",
            content=ft.SafeArea(expand=True, content=ft.Container(
                alignment=ft.Alignment.CENTER, padding=24,
                content=ft.Column(tight=True, spacing=0, scroll=ft.ScrollMode.HIDDEN,
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Text("JIMI", size=34, weight=ft.FontWeight.W_600, color=ink),
                        ft.Container(height=32),
                        ft.Row(tight=True, spacing=10, alignment=ft.MainAxisAlignment.CENTER,
                            controls=[ft.ProgressRing(width=15, height=15, stroke_width=1.5,
                                          color=muted),
                                      ft.Text("正在准备", size=12, color=muted)]),
                    ]))),
        )

    def mount(self) -> None:
        # 退出时若进程被系统中止，本机可能还有待清理的加密群数据。必须先恢复退出流程，
        # 否则正常登录分支可能重新打开尚在清理的账号。对应标记的收尾看 logout。
        if self.store.settings.get("secure_group_erasing") is True and self.store.settings.get("secure_group_scope"):
            self.page.clean()
            self.page.add(ft.TextButton("继续完成退出登录", on_click=lambda _: self.logout()))
            self.logout()
            return
        # 先选择登录、账号检查或主界面路径；公告、协议和更新检查独立调度，不阻塞首次绘制。
        self._floating_shortcuts.detach()
        self._feature_flags.start()
        self._start_ai_config_sync()
        self._clear_secondary_views(update=False)
        self.page.clean()
        self._full_ban_screen = False
        self._policy_gate_visible = False
        if self.phone:
            if self._startup_access_ready or self._full_account_ban:
                self.mount_shell()
            else:
                self.page.add(self.build_startup_screen())
                if not self._startup_access_checking:
                    self._startup_access_checking = True
                    self.page.run_task(self._check_startup_account)
        else:
            auth = self.build_auth_screen()
            if self.liquid_ui:
                auth = liquid_design.normalize_tree(self, auth)
                auth.bgcolor = "#00000000"
                auth = ft.Stack(expand=True, fit=ft.StackFit.EXPAND, controls=[
                    liquid_design.wallpaper_art(self, self._wallpaper_path()), auth])
            elif self.modern_ui:
                modern_design.normalize_tree(self, auth)
            elif self.millennium_ui:
                millennium_design.normalize_tree(self, auth)
                auth = ft.Stack(expand=True, fit=ft.StackFit.EXPAND, controls=[
                    millennium_design.wallpaper_art(self), auth])
            self.page.add(auth)
        self.page.update()
        if not self.phone or self._startup_access_ready or self._full_account_ban:
            self._mark_update_ui_ready()
        if not self._startup_policies_requested:
            self._startup_policies_requested = True
            self.page.run_task(self.refresh_policies)
        if not self._startup_update_checked:
            self._startup_update_checked = True
            self.page.run_task(self.check_mobile_update, True)
        if not self._startup_announcement_requested:
            self._startup_announcement_requested = True
            self.page.run_task(self.refresh_announcement)

    def mount_shell(self) -> None:
        # 主界面挂载前先处理完全封禁和协议门禁；欢迎片在可用主界面准备后启动。
        self._start_ai_config_sync()
        if self._full_account_ban:
            self._show_full_ban_page()
            self._mark_update_ui_ready()
            self._start_heartbeat()
            return
        if self._policy_pending():
            self._show_policy_gate()
            self._mark_update_ui_ready()
            self._start_heartbeat()
            return
        self._auth_policy_changed = None
        self._policy_gate_visible = False
        self._full_ban_screen = False
        self._private_chat.schedule()
        self._clear_secondary_views(update=False)
        self.page.clean()
        self.page.bgcolor = self.palette.bg
        self.screen_host = ft.Container(expand=True, bgcolor=self.palette.bg)
        self.bottom_nav = self.build_bottom_navigation()
        self.root_stack = ft.Stack(
            expand=True,
            clip_behavior=ft.ClipBehavior.NONE,
            controls=[self.screen_host, self.bottom_nav],
        )
        self._mount_scene_host()
        self._performance.background = False
        self.show_primary("home" if self.oxygen_active else "chat", animate=False)
        # The native welcome slides away onto a ready, signed-in main screen.
        # This path also runs after registration/login and policy acceptance.
        from jimi_welcome import show_startup_welcome
        self.page.run_task(show_startup_welcome, self)
        if self.oxygen_active:
            from jimi_oxygen_feed import consume_anime_share
            self.page.run_task(consume_anime_share, self)
        self.page.run_task(self._background_messages.startup)
        self._mark_update_ui_ready()
        self._secure_groups.schedule_residue()
        self.page.run_task(self._allow_system_orientation)
        from jimi_personalization import resume
        resume(self)
        # mount_shell 也会在登录或通过协议后再次进入。新增长期任务时要像联系人轮询一样
        # 防止同一会话重复启动，并在 stop 中让上次启动的循环失效。
        if not self._contacts_poll_started:
            self._contacts_poll_started = True
            self._poll_generation += 1
            self.page.run_task(self.contacts_poll_loop, self._poll_generation)

        self._start_heartbeat()

    def _start_ai_config_sync(self) -> None:
        server_url = self.api.base_url
        if server_url in self._ai_config_checks:
            return
        self._ai_config_checks.add(server_url)
        if self._ai_config_server != server_url:
            self._ai_config_server = server_url
            self._ai_release = self.store.read_ai_config(server_url)
            self._speech_config = None
        self.page.run_task(self._refresh_ai_config, server_url)

    async def _refresh_ai_config(self, server_url: str) -> None:
        # A separate request lane keeps startup config independent of long AI
        # requests. This never blocks mounting or clears a working offline key.
        # 独立请求通道获取发布快照；离线或校验失败保留上次可用配置，服务器改变时丢弃旧返回。
        revision = str((self._ai_release or {}).get("revision") or "")
        client = ApiClient(server_url)
        client.account_phone = self.phone
        phone, scope = self.phone, self._cache_scope()
        client.plus_device_id = self._plus_device_id()
        try:
            result = await asyncio.get_running_loop().run_in_executor(
                self._request_executor("ai-config"), client.check_ai_config, revision,
            )
            if self._stopped or self.api.base_url != server_url:
                return
            if phone == self.phone and scope == self._cache_scope():
                self._apply_plus_status(result.get("plus_status"))
            # A voice switch does not change the published chat model revision.
            speech = voice_prefs.public_config(result.get("speech"))
            if self._speech_config != speech:
                self._speech_config = speech
                refresh = getattr(self, "_search_preferences_ai_refresh", None)
                if callable(refresh):
                    refresh()
            if result.get("configured") is not True or result.get("updated") is not True:
                return
            release = jimi_ai.validate_release(result.get("config"))
            if release == self._ai_release:
                return
            saved = await asyncio.to_thread(self.store.save_ai_config, server_url, release)
            if not self._stopped and self.api.base_url == server_url:
                self._ai_release = saved
                refresh = getattr(self, "_search_preferences_ai_refresh", None)
                if callable(refresh):
                    refresh()
        except (ApiError, jimi_ai.AIError, OSError, ValueError, TypeError, KeyError):
            pass  # Old servers, offline startups and invalid updates keep the last good key.

    def _current_ai_release(self) -> dict[str, Any] | None:
        server_url = self.api.base_url
        return (self._ai_release if server_url == self._ai_config_server
                else self.store.read_ai_config(server_url))

    def _ai_model_options(self) -> list[dict[str, str]]:
        release = self._current_ai_release()
        if release is None:
            return [{"id": "__builtin_zhipu__", "name": "智谱", "provider": "zhipu", "model": AI_MODEL}]
        # Only display metadata belongs in the UI; never attach a Key to controls.
        return [{**{key: profile[key] for key in ("id", "name", "provider", "model")},
                 **({"plus_only": True} if profile.get("plus_only") else {})}
                for profile in jimi_ai.release_profiles(release)]

    def _selected_ai_model_id(self) -> str:
        release = self._current_ai_release()
        if release is None:
            return "__builtin_zhipu__"
        choices = self.store.settings.get("ai_model_choices", {})
        selected_id = choices.get(self._cache_scope(), "") if isinstance(choices, dict) else ""
        profile = jimi_ai.select_profile(release, selected_id)
        return profile["id"] if profile else ""

    def _select_ai_model(self, profile_id: str) -> bool:
        if (self._stopped or self._full_account_ban or self._policy_pending()
                or not isinstance(profile_id, str)
                or profile_id not in {item["id"] for item in self._ai_model_options()}):
            return False
        previous = self.store.settings.get("ai_model_choices")
        choices = dict(previous) if isinstance(previous, dict) else {}
        if choices.get(self._cache_scope()) == profile_id:
            return True
        choices[self._cache_scope()] = profile_id
        self.store.settings["ai_model_choices"] = choices
        try:
            self.store.save_settings()
        except (OSError, ValueError, TypeError):
            if previous is None:
                self.store.settings.pop("ai_model_choices", None)
            else:
                self.store.settings["ai_model_choices"] = previous
            return False
        return True

    def _plus_device_id(self, *, create: bool = False) -> str:
        with CACHE_GUARD:
            value = self.store.settings.get("plus_device_id")
            if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value):
                return value
            if not create:
                return ""
            value = secrets.token_hex(16)
            previous = self.store.settings.get("plus_device_id")
            self.store.settings["plus_device_id"] = value
            try:
                self.store.save_settings()
            except (OSError, ValueError, TypeError) as exc:
                if previous is None:
                    self.store.settings.pop("plus_device_id", None)
                else:
                    self.store.settings["plus_device_id"] = previous
                raise ApiError("无法保存提问次数，请检查存储空间", code="PLUS_COUNTER_UNAVAILABLE") from exc
            return value

    def _current_plus_state(self, scope: str | None = None) -> dict[str, Any] | None:
        scope = scope or self._cache_scope()
        if scope not in self._plus_states:
            self._plus_states[scope] = self.store.read_plus_state(scope)
        return self._plus_states[scope]

    def _apply_plus_status(self, raw: Any) -> None:
        try:
            status = jimi_ai.validate_plus_status(raw)
            if not self.phone or status["phone"] != self.phone:
                return
            scope = self._cache_scope()
            document = {"status": status, "clock_offset": status["server_time"] - time.time()}
            previous = self._current_plus_state(scope)
            if previous is not None and status["server_time"] < previous["status"]["server_time"]:
                return  # An older heartbeat cannot undo a newer sync/admin change.
            # A heartbeat's time alone does not cause another flash write.
            comparable = lambda item: {key: value for key, value in item["status"].items() if key != "server_time"}
            if previous is None or comparable(previous) != comparable(document):
                self.store.save_plus_state(scope, document)
            self._plus_states[scope] = document
            self._refresh_plus_quota_ui()
        except (ValueError, TypeError, KeyError, OSError, jimi_ai.AIError):
            pass  # Keep known offline rights when status/storage is unavailable.

    def _quota_state_for_profile(self, profile: dict[str, Any] | None,
                                scope: str | None = None) -> dict[str, Any]:
        # 结合本地高水位、服务端已确认用量和校正时间计算额度；跨周期不能复用旧服务器用量。
        scope = scope or self._cache_scope()
        document = self._current_plus_state(scope)
        status = document["status"] if document else None
        now = max(0.0, time.time() + document["clock_offset"]) if document else time.time()
        is_plus = bool(status and jimi_ai.is_plus_active(status, now))
        limited = bool(profile and profile.get("plus_only"))
        result = {"limited": limited, "is_plus": is_plus, "remaining": None, "total": None,
                  "used": 0, "reset_at": None, "needs_sync": False, "error": None,
                  "expires_at": status.get("expires_at") if status else None}
        if not limited:
            return result
        limit = status.get("plus_question_limit" if is_plus else "free_question_limit") if status else None
        if limit is None:
            result["needs_sync"] = True
            return result
        window_id, reset_at = jimi_ai.quota_window(status, now, plus=is_plus)
        observed_window, _ = jimi_ai.quota_window(status, status["server_time"], plus=is_plus)
        server_used = status.get("plus_used" if is_plus else "used", 0) if window_id == observed_window else 0
        device_used = status.get("plus_device_used" if is_plus else "device_used", 0) if window_id == observed_window else 0
        result.update(total=limit, reset_at=reset_at, window_id=window_id,
                      server_used=server_used, server_device_used=device_used)
        try:
            result.update(self.store.question_counter().snapshot(
                scope, limit, window_id,
                server_used=server_used, server_device_used=device_used))
        except jimi_ai.AIError as exc:
            result["error"] = str(exc)
        return result

    def _plus_quota_state(self, profile_id: str | None = None) -> dict[str, Any]:
        release = self._current_ai_release()
        profile = jimi_ai.select_profile(release, profile_id or self._selected_ai_model_id())
        return self._quota_state_for_profile(profile)

    @staticmethod
    def _assert_plus_quota(state: dict[str, Any]) -> None:
        if not state["limited"]:
            return
        if state["error"]:
            raise ApiError(state["error"], code="PLUS_COUNTER_UNAVAILABLE")
        if state["needs_sync"]:
            raise ApiError("请联网同步提问额度，或联系管理员设置后再试", code="PLUS_STATUS_UNAVAILABLE")
        if state["remaining"] <= 0:
            raise ApiError("本周期提问次数已用完，请等待重置或联系管理员调整额度", code="PLUS_LIMIT_REACHED")

    def _plus_usage_report(self) -> dict[str, Any] | None:
        document = self._current_plus_state()
        if (not self.phone or document is None or
                (document["status"].get("free_question_limit") is None
                 and document["status"].get("plus_question_limit") is None)):
            return None
        status = document["status"]
        now = max(0.0, time.time() + document["clock_offset"])
        window_id, _ = jimi_ai.quota_window(status, now)
        plus_window_id, _ = jimi_ai.quota_window(status, now, plus=True)
        counter, scope = self.store.question_counter(), self._cache_scope()
        return {"device_id": self._plus_device_id(create=True), "window_id": window_id,
                "used": counter.used(scope, window_id), "plus_used": counter.used(scope, plus_window_id)}

    def _queue_plus_sync(self) -> None:
        if self._stopped or not self.phone:
            return
        self._plus_sync_pending = True
        if not self._plus_sync_busy:
            self._plus_sync_busy = True
            self.page.run_task(self._sync_plus_usage)

    async def _sync_plus_usage(self) -> None:
        # 合并多次同步意图；每次请求冻结账号和服务器，结果只回填同一 scope。
        try:
            while self._plus_sync_pending and not self._stopped and self.phone:
                self._plus_sync_pending = False
                server_url, phone, scope = self.api.base_url, self.phone, self._cache_scope()
                try:
                    try:
                        report = self._plus_usage_report()
                    except (ApiError, jimi_ai.AIError, OSError, ValueError):
                        report = None
                    client = ApiClient(server_url)
                    client.account_phone = phone
                    result = await asyncio.get_running_loop().run_in_executor(
                        self._request_executor("plus-sync"), client.sync_plus,
                        phone, self._plus_device_id(), report)
                    if scope == self._cache_scope() and phone == self.phone and not self._stopped:
                        self._apply_plus_status(result.get("plus_status"))
                except (ApiError, OSError, ValueError, TypeError):
                    break  # Heartbeats retry the high-water mark on reconnection.
        finally:
            self._plus_sync_busy = False

    async def _plus_question_consumed(self, scope: str) -> None:
        if not self._stopped and scope == self._cache_scope():
            self._refresh_plus_quota_ui()
            self._queue_plus_sync()

    def _ai_request_context(self) -> dict[str, Any]:
        # 投递工作线程前冻结账号、模型与发布版本；一次推理不得混用两个配置快照。
        scope, phone, server = self._cache_scope(), self.phone, self.api.base_url
        login_session = self.session
        release = self._current_ai_release()
        # Resolve the selected ID against this one release snapshot so a
        # concurrent configuration update never mixes a model with another Key.
        choices = self.store.settings.get("ai_model_choices", {})
        selected_id = choices.get(scope, "") if isinstance(choices, dict) else ""
        profile = jimi_ai.select_profile(release, selected_id) if release is not None else None
        if release is not None and profile is None:
            raise ApiError("暂无可用的 AI 模型，请联系管理员", code="AI_CONFIG_UNAVAILABLE")
        quota = self._quota_state_for_profile(profile, scope)
        device_id = self._plus_device_id(create=bool(quota["limited"] and not quota["needs_sync"]
            and not quota["error"] and quota["remaining"] > 0))
        if (scope != self._cache_scope() or phone != self.phone or server != self.api.base_url
                or login_session is not self.session):
            raise ApiError("账号或服务器已切换，请重新提问", code="AI_CONTEXT_CHANGED")
        return {"scope": scope, "phone": phone, "server": server, "release": release, "login_session": login_session,
                "profile": profile, "quota": quota, "device_id": device_id,
                "counter": self.store.question_counter() if quota["limited"] else None}

    def _run_ai(self, query: str, messages: list[dict[str, str]] | None = None,
                system_prompt: str = JIMI_SYSTEM_PROMPT,
                attachments: list[dict[str, Any]] | None = None,
                request_generation: int | None = None, force_web: bool = False, *,
                _context: dict[str, Any] | None = None) -> dict[str, Any]:
        # 工作线程开始时重新核对账号与权益；先预约额度，只有得到非空有效回答后提交，最终释放未提交预约。
        if not str(query or "").strip():
            raise ApiError("请输入要询问小基米的内容")
        context = _context if _context is not None else self._ai_request_context()
        scope, profile = context["scope"], context["profile"]
        if force_web and profile is not None:
            if profile.get("provider") not in {"deepseek", "zhipu"}:
                raise ApiError("当前模型不支持联网，请在搜索偏好中选择支持联网的模型")
            profile = {**profile, "web_search": True}
        if (scope != self._cache_scope() or context["phone"] != self.phone
                or context["server"] != self.api.base_url or self._stopped
                or context.get("login_session", self.session) is not self.session):
            raise ApiError("账号或服务器已切换，请重新提问", code="AI_CONTEXT_CHANGED")
        # Keep account/model identity frozen, but re-evaluate expiry and newer
        # admin rules after time spent waiting for an available worker.
        quota = self._quota_state_for_profile(profile, scope)
        if (scope != self._cache_scope() or context["phone"] != self.phone
                or context["server"] != self.api.base_url):
            raise ApiError("账号或服务器已切换，请重新提问", code="AI_CONTEXT_CHANGED")
        self._assert_plus_quota(quota)
        # Attachments are a separate Plus capability even when the selected
        # model is not quota-limited. Check before reserving usage or uploading.
        plus_document = self._current_plus_state(scope) if attachments else None
        plus_status = plus_document.get("status") if plus_document else None
        attachment_now = (time.time() + plus_document.get("clock_offset", 0)) if plus_document else time.time()
        if attachments and (not plus_status or not jimi_ai.is_plus_active(plus_status, attachment_now)):
            raise ApiError("照片与文档分析仅限 Plus 用户", code="ATTACHMENT_PLUS_REQUIRED")
        if attachments and not jimi_ai.supports_attachments(profile):
            raise ApiError("请先选择支持附件的 DeepSeek 官方 Flash 模型", code="AI_ATTACHMENT_UNSUPPORTED")
        reservation = None
        counter = context["counter"]
        try:
            if quota["limited"]:
                # Pending work occupies a slot, but is never persisted/uploaded
                # as usage. Failed provider requests therefore need no refund
                # against the server's monotonic usage high-water mark.
                reservation = counter.reserve(
                    scope, quota["total"], quota["window_id"],
                    server_used=quota["server_used"], server_device_used=quota["server_device_used"])
            # 读取和解析本地附件会跨过用户返回、切换账号甚至退出登录的时刻。将取消条件交给
            # 实际处理附件的函数，让它在处理途中也能检查归属，避免只在最后丢弃界面结果。
            if attachments:
                def cancelled() -> bool:
                    return (scope != self._cache_scope() or context["phone"] != self.phone
                            or context["server"] != self.api.base_url or self._stopped
                            or context.get("login_session", self.session) is not self.session
                            or (request_generation is not None and request_generation != self.ai_request_generation))
                result = run_desktop_ai(query, messages, system_prompt, profile,
                    attachments=attachments, plus_status=plus_status, now=attachment_now, cancelled=cancelled)
            else:
                result = run_desktop_ai(query, messages, system_prompt, profile)
            if (not isinstance(result, dict) or not isinstance(result.get("answer"), str)
                    or not result["answer"].strip()):
                raise ApiError("AI 没有返回有效的回答内容", code="AI_INVALID_RESPONSE")
            if reservation is not None:
                counter.commit(reservation)
        except jimi_ai.AIError as exc:
            raise ApiError(str(exc), code=exc.code) from exc
        finally:
            if reservation is not None:
                counter.release(reservation)
        if quota["limited"]:
            try:
                self.page.run_task(self._plus_question_consumed, scope)
            except RuntimeError:
                pass  # The successful count survives a closing client.
        return result

    def _mark_update_ui_ready(self) -> None:
        if not self._update_start_confirmed:
            self._update_start_confirmed = True
            self.page.run_task(self._confirm_update_start)
        if not getattr(self, "_storage_maintenance_started", False):
            self._storage_maintenance_started = True
            self.page.run_task(self._maintain_storage)

    async def _maintain_storage(self) -> None:
        from jimi_storage_ui import StorageCleanupUI
        cleanup = getattr(self, "_storage_cleanup_ui", None)
        if cleanup is None:
            cleanup = self._storage_cleanup_ui = StorageCleanupUI(self)
        await cleanup.automatic_once()

    async def _confirm_update_start(self) -> None:
        from jimi_update_boot import confirm_started
        notice = await asyncio.to_thread(confirm_started, self.store.root)
        if notice and not self._stopped:
            self.show_snack(notice)

    def rebuild_shell(self) -> None:
        # 重建视觉壳时保留业务会话；风格或尺寸变化不能隐式执行退出登录。
        if self._full_account_ban:
            self._show_full_ban_page()
            return
        if self._policy_pending():
            self._show_policy_gate()
            return
        current = self.active_tab
        self.configure_page()
        self._clear_secondary_views(update=False)
        self.page.clean()
        self.screen_host = ft.Container(expand=True, bgcolor=self.palette.bg)
        self.bottom_nav = self.build_bottom_navigation()
        self.root_stack = ft.Stack(
            expand=True,
            clip_behavior=ft.ClipBehavior.NONE,
            controls=[self.screen_host, self.bottom_nav],
        )
        self._mount_scene_host()
        self.show_primary(current, animate=False)

    def _mount_scene_host(self) -> None:
        # 一级页面与所有二级页面共用一个稳定的场景树，不跨 View 搬运控件。
        self._global_wallpaper_layer = ft.Container(
            left=0, top=0, right=0, bottom=0, ignore_interactions=True,
            bgcolor=self.palette.bg,
        )
        # 从背向前依次是全屏壁纸、带安全区的交互内容和推荐提示。状态栏下的底色问题先看
        # 壁纸有没有被包进 SafeArea，按钮与摄像头重叠则看前景是否漏了或重复计算安全区。
        self._root_safe_area = ft.SafeArea(content=self.root_stack, expand=True)
        # Keep the prompt in the primary scene: the welcome film, account gates,
        # policy reader and secondary screens naturally take precedence over it.
        self._recommendation_banner = ft.Container(
            left=0, top=0, right=0, bottom=0, visible=False, bgcolor="#66000000")
        self._sync_recommendation_banner(update=False)
        self._root_scene = ft.Container(
            left=0, top=0, right=0, bottom=0,
            bgcolor=self.palette.bg,
            content=ft.Stack(fit=ft.StackFit.EXPAND, controls=[
                self._global_wallpaper_layer,
                self._root_safe_area,
                self._recommendation_banner,
            ]),
        )
        self._sync_global_wallpaper()
        stack_type = liquid_design.scene_stack if self._native_scene_motion else ft.Stack
        self._scene_host = stack_type(
            expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE,
            controls=[self._root_scene],
        )
        if self._native_scene_motion:
            self._scene_host.advanced_material = self.advanced_material_active
            self._scene_host.liquid_scroll = self.liquid_ui
        self.page.add(self._scene_host)
        self._floating_shortcuts.sync()

    async def _allow_system_orientation(self) -> None:
        """手机旋转时让布局跟随系统，图片查看页也能自然横屏。"""
        try:
            await self.page.set_allowed_device_orientations([])
        except Exception:
            # 桌面预览和不支持此能力的平台无需处理。
            pass

    def _clear_tip(self) -> None:
        if self._tip_timeout is not None:
            self._tip_timeout.cancel()
            self._tip_timeout = None
        if self._tip_layer is not None:
            if self._tip_layer in self.page.overlay:
                self.page.overlay.remove(self._tip_layer)
            self._tip_layer = None

    def show_snack(self, message: str, error: bool = False, *, neutral: bool = False) -> None:
        if self._stopped or not message:
            return
        self._clear_tip()
        pill = ft.Container(
            border_radius=22, padding=ft.Padding.symmetric(horizontal=20, vertical=13),
            bgcolor="#D9DADF" if neutral else self.palette.danger if error else "#34373D",
            content=ft.Text(message, size=14, text_align=ft.TextAlign.CENTER,
                            color="#202124" if neutral else "#FFFFFF"),
        )
        if self._center_tip_ready:
            from jimi_liquid_glass import CenterTip
            layer = CenterTip(content=pill)
        else:
            layer = ft.TransparentPointer(top=0, bottom=0, left=0, right=0,
                content=ft.Container(alignment=ft.Alignment.CENTER, padding=16, content=pill))
        self._tip_layer = layer
        self.page.overlay.append(layer)
        self.page._overlay.update()

        async def dismiss():
            await asyncio.sleep(3.5)
            if self._tip_layer is layer:
                self._tip_timeout = None
                self._clear_tip()
                self.page._overlay.update()
        self._tip_timeout = self.page.run_task(dismiss)

    def close_dialog(self) -> None:
        self._refresh_friend_requests_dialog = None
        try:
            self.page.pop_dialog()
        except Exception:
            pass
        self._performance.schedule()

    def show_dialog(
        self,
        title: str,
        content: ft.Control,
        actions: list[ft.Control] | None = None,
        scrollable: bool = False,
        *,
        floating_actions: bool = False,
        on_dismiss: Callable | None = None,
    ) -> ft.AlertDialog:
        # 统一弹窗主题、原生材质与关闭回调；调用方持有的输入引用仍需保持有效。
        self._hide_detail_scrollbars(content)
        visual = dialog_tokens(self.palette)
        native_footer = floating_actions and self._floating_dialog_ready
        dialog_class = liquid_design.dialog_type() if self.liquid_ui or native_footer else ft.AlertDialog
        dialog = dialog_class(
            modal=True,
            title=ft.Text(title, size=visual["title_size"], weight=ft.FontWeight.W_700),
            content=content,
            actions=actions or [],
            scrollable=scrollable,
            bgcolor=visual["bgcolor"],
            barrier_color=visual["barrier_color"],
            inset_padding=visual["inset"],
            on_dismiss=on_dismiss,
        )
        if self.liquid_ui or native_footer:
            dialog.floating_actions = native_footer
            dialog.glass_enabled = bool(self.liquid_ui)
        if self.liquid_ui:
            dialog.dark = bool(self.dark)
            dialog.advanced_material = self.advanced_material_active
            liquid_design.prepare_dialog(self, dialog)
        elif self.modern_ui:
            modern_design.normalize_tree(self, dialog)
        elif self.millennium_ui:
            millennium_design.normalize_tree(self, dialog)
        self.page.show_dialog(dialog)
        return dialog

    def _policy_pending(self) -> bool:
        return bool(self.phone and self._policy_target_version and
                    self._policy_accepted_version != self._policy_target_version)

    def _show_removal_progress(self, message: str) -> ft.AlertDialog:
        self.close_dialog()
        return self.show_dialog("请稍候", ft.Row(tight=True, spacing=16, controls=[
            ft.ProgressRing(width=26, height=26, stroke_width=2.5, color=self.palette.accent),
            ft.Text(message, size=15, color=self.palette.text),
        ]))

    def _close_removal_progress(self, dialog: ft.AlertDialog) -> None:
        # 只关闭本次等待弹窗，保留请求过程中可能出现的封禁/协议提示。
        dialog.open = False
        try:
            dialog.update()
        except Exception:
            pass

    def _save_policy_state(self) -> None:
        if not self.phone:
            return
        for key, value in (("policy_targets", self._policy_target_version),
                           ("policy_acceptances", self._policy_accepted_version)):
            mapping = self.store.settings.get(key, {})
            mapping = dict(mapping) if isinstance(mapping, dict) else {}
            mapping[self._cache_scope()] = value
            self.store.settings[key] = mapping
        self.store.save_settings()

    def _apply_policy_status(self, result: dict[str, Any], *, render: bool = True) -> None:
        version = result.get("policy_version")
        if not self.phone or not isinstance(version, str) or not version:
            return
        before = (self._policy_target_version, self._policy_accepted_version)
        self._policy_target_version = version
        if result.get("policy_required") is False:
            self._policy_accepted_version = version
        elif result.get("policy_required") is True:
            self._policy_accepted_version = ""
        if before != (self._policy_target_version, self._policy_accepted_version):
            self._private_chat.schedule()
            try:
                self._save_policy_state()
            except OSError:
                pass
        if self.policy_document.get("version") != version and not self._policy_fetching:
            self.page.run_task(self.refresh_policies)
        if render and self._policy_pending():
            self._show_policy_gate()
        elif render and self._policy_gate_visible:
            self.close_dialog()
            self._policy_gate_visible = False
            self.mount_shell()

    async def refresh_policies(self) -> None:
        # 获取并缓存当前服务器的协议文档，再协调账号接受版本；离线时依照已知状态显示。
        if self._policy_fetching:
            return
        self._policy_fetching = True
        server_url = self.api.base_url
        target_at_start = self._policy_target_version
        try:
            result = await self.call_api(self.api.get_policies)
            document = result.get("published")
            if document is None:
                return  # 未发布不覆盖旧缓存，更不能把草稿变成正式协议。
            if not self.store.valid_policies(document):
                raise ApiError("服务器协议内容不完整")
            if server_storage_url(server_url) != server_storage_url(self.api.base_url):
                return
            if self._policy_target_version != target_at_start and document["version"] != self._policy_target_version:
                # 心跳已获知更晚的发布版本，不能用较慢的旧请求覆盖它。
                self.page.run_task(self._refresh_policies_again)
                return
            if document["version"] != self.policy_document.get("version"):
                await asyncio.to_thread(self.store.save_policies, server_url, document)
                if server_storage_url(server_url) != server_storage_url(self.api.base_url):
                    return
                self.policy_document = dict(document)
                self._registration_policy_version = ""
            if self._policy_target_version != document["version"]:
                self._policy_target_version = document["version"]
                self._save_policy_state()
        except (ApiError, OSError, ValueError) as exc:
            if self._policy_gate_visible:
                self.show_snack("新版协议暂未获取，请联网后重试", True)
        finally:
            self._policy_fetching = False
            if self._auth_policy_changed:
                self._auth_policy_changed()
        if self._policy_pending():
            self._show_policy_gate()

    async def _refresh_policies_again(self) -> None:
        # 让旧请求的 finally 先释放单飞标记。
        await asyncio.sleep(0)
        await self.refresh_policies()

    def _policy_contents(self, document: dict[str, Any]) -> list[ft.Control]:
        text_style = ft.TextStyle(size=14, color=self.palette.text)
        style = ft.MarkdownStyleSheet(
            p_text_style=text_style,
            strong_text_style=ft.TextStyle(weight=ft.FontWeight.W_700),
            a_text_style=ft.TextStyle(color=self.palette.accent, decoration=ft.TextDecoration.UNDERLINE),
            table_head_text_style=ft.TextStyle(size=13, color=self.palette.text, weight=ft.FontWeight.W_700),
            table_body_text_style=ft.TextStyle(size=13, color=self.palette.text),
            table_cells_padding=ft.Padding(8, 7, 8, 7),
        )
        sections = [ft.Text("发布时间：" + (publication_time_label(document.get("published_at")) or "—"),
                            size=11, color=self.palette.subtext)]
        for key, title in (("agreement", "用户协议"), ("privacy", "隐私政策")):
            heading = ft.Text(title, size=18, weight=ft.FontWeight.W_700, color=self.palette.text)
            paths = policy_page_paths(document, key)
            if not paths:
                body = ft.Markdown(
                    document.get(key) or "管理员尚未发布此内容",
                    extension_set=ft.MarkdownExtensionSet.GITHUB_FLAVORED,
                    md_style_sheet=style,
                    soft_line_break=True, selectable=True, fit_content=False,
                    on_tap_link=self._open_policy_link,
                    image_error_content=ft.Text("此图片暂时无法加载", size=12, color=self.palette.subtext),
                )
                sections.append(self.card(ft.Column(tight=True, spacing=12, controls=[heading, body]), padding=16))
                continue
            # The parent ListView mounts the page images on demand. The text is
            # also available offline and to assistive technology without OCR.
            sections.append(self.card(ft.Column(tight=True, controls=[heading, ft.ExpansionTile(
                title=ft.Text("查看文字版"), controls=[ft.SelectionArea(content=ft.Text(document[key]))],
            )]), padding=12))
            for number, path in enumerate(paths, 1):
                caption = f"{title} · 第 {number} / {len(paths)} 页"
                image = ft.Image(src=self.api.absolute_media_url(path), fit=ft.BoxFit.CONTAIN,
                                 semantics_label=caption, cache_width=900,
                                 error_content=ft.Text("此页暂未加载，可展开上方文字版阅读"))
                sections.append(ft.Container(aspect_ratio=0.78, alignment=ft.Alignment.CENTER,
                    tooltip=f"放大查看{caption}", content=image,
                    on_click=lambda _, p=path, c=caption: self._zoom_policy_page(p, c)))
        return sections

    def _zoom_policy_page(self, path: str, caption: str) -> None:
        # Keep the underlying consent dialog and its reading position mounted.
        image = ft.Image(src=self.api.absolute_media_url(path), fit=ft.BoxFit.CONTAIN,
                         semantics_label=caption, error_content=ft.Text("此页暂未加载，可返回查看文字版"))
        viewer = ft.InteractiveViewer(content=image, min_scale=1, max_scale=5,
            width=min(720, max(160, (self.page.width or 400) - 64)),
            height=min(760, max(160, (self.page.height or 800) * 0.65)))
        self.show_dialog(caption, viewer, [ft.TextButton("返回", on_click=lambda _: self.close_dialog())])

    async def _open_policy_link(self, event: Any) -> None:
        try:
            address = urllib.parse.urlsplit(event.data or "")
            if address.scheme not in {"http", "https"} or not address.hostname or address.username is not None:
                self.show_snack("此协议链接无法打开", True)
                return
            await ft.UrlLauncher().launch_url(address.geturl(), mode=ft.LaunchMode.EXTERNAL_APPLICATION)
        except (OSError, RuntimeError, ValueError):
            self.show_snack("暂时无法打开协议链接", True)

    @feature_action("feedback")
    def open_feedback_page(self, _: Any = None) -> None:
        self._feedback.open()

    def open_policies_page(self, _: Any = None) -> None:
        if self._reopen_advanced_secondary("policies"):
            return
        content = ft.ListView(expand=True, spacing=14, controls=self._policy_contents(self.policy_document))
        if self._policy_pending() or not self.phone or self._full_account_ban:
            content.expand = False
            content.height = min(460, max(220, int((self.page.height or 800) * 0.55)))
            content.width = min(720, max(160, (self.page.width or 400) - 64))
            self.show_dialog("用户协议与隐私政策", content,
                             [ft.TextButton("关闭", on_click=lambda _: self.close_dialog())])
            return
        self.show_secondary(ft.Container(expand=True, bgcolor=self.palette.bg,
            content=ft.Column(expand=True, spacing=0, controls=[
                self.page_header("用户协议与隐私政策", back=self.go_back),
                ft.Container(expand=True, padding=16, content=content),
            ])), kind="policies")

    def _show_policy_gate(self) -> None:
        # 协议待确认时切换到专用门禁页，并使受限业务异步回填失效。
        if not self._policy_pending() or self._full_account_ban:
            return
        self._floating_shortcuts.detach()
        self._private_chat.schedule()
        self._background_messages.schedule()
        self._performance.cancel()
        self._performance.sync_native()
        if not self._policy_gate_visible:
            self._policy_gate_visible = True
            self.chat_epoch += 1
            self.active_chat = None
            self.chat_list = None
            self.ai_request_generation += 1
            self.aurora_generation += 1
            self._thinking_animation_generation += 1
            self._navigation_generation += 1
            self._primary_request += 1
            self._poll_generation += 1
            self._contacts_poll_started = False
            self.close_dialog()
            self._clear_secondary_views(update=False)
            self.page.clean()
            async def review(_: Any = None) -> None:
                # 心跳已确定发布版本；匹配的本地正文可立即阅读，不再等待网络。
                if (self.store.valid_policies(self.policy_document)
                        and self.policy_document.get("version") == self._policy_target_version):
                    self.show_policy_consent()
                    return
                if self._policy_fetching:
                    self.show_snack("正在获取新版协议，下载完成后会自动打开")
                    return
                review_button.disabled = True
                review_button.content = "正在获取新版协议…"
                self.page.update()
                try:
                    # refresh_policies 在正文就绪后统一打开弹窗，避免重复打开。
                    await self.refresh_policies()
                finally:
                    review_button.disabled = False
                    review_button.content = "阅读并选择"
                    if self._policy_gate_visible:
                        self.page.update()
            review_button = ft.FilledButton("阅读并选择", on_click=review)
            self.page.add(ft.Container(expand=True, padding=24, bgcolor=self.palette.bg,
                alignment=ft.Alignment.CENTER, content=ft.Column(tight=True, spacing=18, controls=[
                    ft.Text("用户协议与隐私政策已更新", size=21, weight=ft.FontWeight.W_700),
                    ft.Text("请阅读并同意已发布的最新协议后继续使用。不同意可退出登录或注销账号。"),
                    review_button,
                    ft.TextButton("查看本地协议", on_click=self.open_policies_page),
                    ft.TextButton("退出登录", on_click=lambda _: self.confirm_logout()),
                    ft.TextButton("注销账号", on_click=lambda _: self.confirm_delete_account()),
                ])))
            self.page.update()
        version = self.policy_document.get("version")
        if version == self._policy_target_version and self._policy_prompted_version != version:
            self._policy_prompted_version = version
            self.show_policy_consent()

    def show_policy_consent(self, *, registration: bool = False) -> None:
        # 注册同意与已有账号同意分开处理，确认所读版本后才开放相应提交入口。
        document = dict(self.policy_document)
        version = document.get("version", "")
        if not version or (not registration and version != self._policy_target_version):
            self.show_snack("暂无可同意的最新协议，请联网获取或等待管理员发布", True)
            return
        self.close_dialog()
        read = False
        busy = False
        accept = ft.FilledButton("请滑动到底部继续", disabled=True)

        def reached_bottom(_: Any = None) -> None:
            nonlocal read
            read = True
            accept.disabled = False
            accept.content = "我已仔细阅读并同意"
            self.page.update()

        def scrolled(event: Any) -> None:
            if float(event.max_scroll_extent or 0) > 0 and event.pixels >= event.max_scroll_extent - 4:
                reached_bottom()

        async def agree(_: Any = None) -> None:
            nonlocal busy
            if busy or not read:
                return
            if version != self.policy_document.get("version") or (not registration and version != self._policy_target_version):
                self.close_dialog()
                self.show_snack("协议已有新版本，请重新阅读", True)
                self.show_policy_consent(registration=registration)
                return
            busy = True
            accept.disabled = True
            self.page.update()
            try:
                if registration:
                    self._registration_policy_version = version
                else:
                    scope = self._cache_scope()
                    await self.call_api(self.api.accept_policies, self.phone, version)
                    if scope != self._cache_scope() or not self.phone:
                        return
                    if self._policy_target_version != version:
                        self.show_snack("协议已有新版本，请重新阅读", True)
                        await self.refresh_policies()
                        return
                    self._policy_accepted_version = version
                    self._save_policy_state()
                self.close_dialog()
                if registration:
                    if self._auth_policy_changed:
                        self._auth_policy_changed()
                else:
                    self._policy_gate_visible = False
                    self.mount_shell()
            except (ApiError, OSError) as exc:
                self.show_snack(str(exc), True)
                if getattr(exc, "code", "") == "POLICY_REQUIRED":
                    await self.refresh_policies()
            finally:
                busy = False
                accept.disabled = False

        def refuse(_: Any = None) -> None:
            self.close_dialog()
            if registration:
                self._registration_policy_version = ""
                if self._auth_policy_changed:
                    self._auth_policy_changed()

        accept.on_click = agree
        body = ft.ListView(height=min(460, max(220, int((self.page.height or 800) * 0.55))),
                         width=min(720, max(160, (self.page.width or 400) - 64)),
                         on_scroll=scrolled, spacing=12,
                         controls=[*self._policy_contents(document),
                                   ft.TextButton("已阅读到底部", on_click=reached_bottom)])
        self.show_dialog("注册须知" if registration else "协议更新提示", body,
                         [accept, ft.TextButton("不同意", on_click=refuse)])

    def _request_executor(self, lane: str) -> ThreadPoolExecutor:
        # 按用途保留线程池：普通请求可有限并发，心跳等专用通道串行，避免相互排队。
        executor = self._api_workers.get(lane)
        if executor is None:
            executor = ThreadPoolExecutor(max_workers=4 if lane == "requests" else 1,
                                          thread_name_prefix=f"jimi-{lane}")
            self._api_workers[lane] = executor
        return executor

    async def call_api(self, function: Callable[..., Any], *args: Any) -> Any:
        # 本层固定“请求属于谁”，不判断“结果应画在哪”；调用方仍需在 await 后检查 scope/epoch/宿主。
        # 统一策略门禁、线程调度、请求身份快照与错误分类；服务端方法绑定到独立客户端，避免排队期间账号头改变。
        if self._stopped:
            raise ApiError("程序已暂停请求", code="CLIENT_STOPPED")
        name = getattr(function, "__name__", "")
        allowed = (name in {"login", "delete_account", "heartbeat", "mobile_features", "get_policies", "accept_policies",
                            "check_mobile_update"}
                   or (getattr(function, "__self__", None) is self.api and
                       getattr(function, "__func__", None) in (ApiClient.ban_appeal_status, ApiClient.submit_ban_appeal)))
        if self._policy_pending() and not allowed:
            raise ApiError("请先阅读并同意新版用户协议与隐私政策", code="POLICY_REQUIRED")
        if self._full_account_ban and not allowed:
            raise ApiError(self._full_account_ban["message"], code="ACCOUNT_FULL_BANNED")
        phone = self.phone
        scope = self._cache_scope()
        server_request = getattr(function, "__self__", None) is self.api
        if server_request:
            probe = self.api.route.refresh_in_background()
            # Headers and usage belong to this request, never a shared mutable
            # ApiClient later reused by another account while a worker is queued.
            request_client = ApiClient(self.api.route)
            request_client.timeout = self.api.timeout
            request_client.registration_policy_version = self.api.registration_policy_version
            request_client.account_phone = phone
            request_client.plus_device_id = self._plus_device_id()
            if name == "heartbeat":
                try:
                    request_client.plus_usage = self._plus_usage_report()
                    request_client.plus_device_id = self._plus_device_id()
                except (ApiError, jimi_ai.AIError, OSError, ValueError):
                    request_client.plus_usage = None
            function = function.__func__.__get__(request_client, ApiClient)
        try:
            if server_request and name in ("login", "register") and probe and request_client.base_url == DIRECT_SERVER_URL:
                # Resolve the first route before submitting credentials once.
                await asyncio.shield(probe)
                if self._stopped or scope != self._cache_scope():
                    raise ApiError("登录状态已改变，请重试", code="CLIENT_STOPPED")
            if name == "_run_ai" and getattr(function, "__self__", None) is self:
                # Freeze the initiating account/model before an executor queue
                # can outlive a logout, server switch or model selection.
                context = self._ai_request_context()
                result = await asyncio.to_thread(function, *args, _context=context)
            elif server_request:
                # Do not queue heartbeat/API behind 90s AI, image downloads or
                # update extraction in asyncio's shared default executor.
                lane = "heartbeat" if name == "heartbeat" else "requests"
                executor = self._request_executor(lane)
                result = await asyncio.get_running_loop().run_in_executor(executor, function, *args)
            else:
                result = await asyncio.to_thread(function, *args)
        except ApiError as exc:
            if phone and scope == self._cache_scope():
                await asyncio.to_thread(self._feedback_log.error, name, exc)
            if server_request and not self._is_connection_error(exc):
                self._server_reachable(scope)
            if exc.code == "POLICY_REQUIRED":
                self._registration_policy_version = ""
                if self._auth_policy_changed:
                    self._auth_policy_changed()
                if phone and phone == self.phone:
                    self._policy_accepted_version = ""
                    # 若尚无本地协议版本，也先锁住业务入口再获取正式版本。
                    self._policy_target_version = "pending"
                    try:
                        self._save_policy_state()
                    except OSError:
                        pass
                    self._show_policy_gate()
                self.page.run_task(self.refresh_policies)
            if exc.code in {"ACCOUNT_FULL_BANNED", "CONTENT_FULL_BANNED"} and phone and phone == self.phone:
                status = exc.details.get("account_ban")
                ban = dict(self._full_account_ban or {})
                if isinstance(status, dict):
                    ban.update(status)
                ban.update(mode="full", message=str(exc))
                self._apply_account_ban(ban)
                if exc.code == "CONTENT_FULL_BANNED":
                    self.show_dialog("违规处理", ft.Text(str(exc), color=self.palette.text),
                                     [self._ban_appeals.button(from_dialog=True),
                                      ft.TextButton("我知道了", on_click=lambda _: self.close_dialog())],
                                     scrollable=True)
            raise
        finally:
            if name == "_run_ai" and phone == self.phone and scope == self._cache_scope():
                self._refresh_plus_quota_ui()
                self._queue_plus_sync()
        if server_request:
            self._server_reachable(scope)
        if name == "heartbeat" and phone and scope == self._cache_scope() and isinstance(result, dict) and "account_ban" in result:
            self._apply_account_ban(result["account_ban"])
        if name == "heartbeat" and phone and phone == self.phone and isinstance(result, dict):
            self._apply_policy_status(result)
            if scope == self._cache_scope():
                self._apply_plus_status(result.get("plus_status"))
        # 在途业务返回时若已被封禁，不让其重新填充界面或显示 AI 回答。
        if self._full_account_ban and not allowed:
            raise ApiError(self._full_account_ban["message"], code="ACCOUNT_FULL_BANNED")
        if self._policy_pending() and not allowed:
            raise ApiError("请先阅读并同意新版协议", code="POLICY_REQUIRED")
        return result

    async def _check_startup_account(self) -> None:
        phone = self.phone
        try:
            await self.call_api(self.api.heartbeat, phone)
        except ApiError:
            pass  # 离线时沿用本机已知状态，已知完全封禁绝不能因断网解除。
        finally:
            self._startup_access_checking = False
        if phone == self.phone:
            self._startup_access_ready = True
            self.mount_shell()

    def _apply_account_ban(self, status: Any, *, render: bool = True) -> None:
        # 验证状态后更新当前账号已知封禁，并同步密聊能力；存储失败不能丢弃本次已知约束。
        if status is not None and (not isinstance(status, dict) or status.get("mode") not in {"chat", "full"}):
            return  # 无效状态不能解除已知封禁。
        self._ban_appeals.chat_scope = self._cache_scope() if status and status["mode"] == "chat" else ""
        ban = dict(status) if isinstance(status, dict) and status.get("mode") == "full" else None
        if ban is not None:
            ban["message"] = _account_ban_message(ban)
        previous = self._full_account_ban
        self._full_account_ban = ban
        self._private_chat.account_scope = self._cache_scope()
        self._private_chat.schedule()
        if previous != ban:
            saved = self.store.settings.get("full_account_bans", {})
            saved = dict(saved) if isinstance(saved, dict) else {}
            if ban:
                saved[self._cache_scope()] = ban
            else:
                saved.pop(self._cache_scope(), None)
            self.store.settings["full_account_bans"] = saved
            try:
                self.store.save_settings()
            except OSError:
                pass
        if render and ban:
            self._show_full_ban_page()
        elif render and previous and not ban:
            self._full_ban_screen = False
            self.mount_shell()

    def _show_full_ban_page(self) -> None:
        if not self._full_account_ban:
            return
        self._floating_shortcuts.detach()
        self._background_messages.schedule()
        self._performance.cancel()
        self._performance.sync_native()
        message = _account_ban_message(self._full_account_ban)
        if self._full_ban_screen and getattr(self, "_full_ban_label", None) is not None:
            self._full_ban_label.value = message
            self.page.update()
            return
        self._full_ban_screen = True
        self._policy_gate_visible = False
        self.chat_epoch += 1
        self.active_chat = None
        self.chat_list = None
        self.ai_request_generation += 1
        self.aurora_generation += 1
        self._thinking_animation_generation += 1
        self._navigation_generation += 1
        self._primary_request += 1
        self._poll_generation += 1
        self._contacts_poll_started = False
        self.close_dialog()
        self._clear_secondary_views(update=False)
        self.page.clean()
        self._full_ban_label = ft.Text(message, size=15, color=self.palette.text)
        self.page.add(ft.Container(
            expand=True, padding=28, bgcolor=self.palette.bg, alignment=ft.Alignment.CENTER,
            content=ft.SafeArea(expand=True, content=ft.Column(
                expand=True, scroll=ft.ScrollMode.AUTO, spacing=24,
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
                ft.Icon(ft.Icons.LOCK_OUTLINED, size=48, color=self.palette.danger),
                ft.Text("账号已完全封禁", size=24, weight=ft.FontWeight.W_700),
                self._full_ban_label,
                ft.Text("到期或管理员解除后自动恢复。", color=self.palette.subtext),
                self._ban_appeals.button(),
                ft.OutlinedButton("注销账号", on_click=lambda _: self.confirm_delete_account()),
            ]))))
        self.page.update()

    @staticmethod
    def _update_flag(value: Any) -> bool:
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)

    @staticmethod
    def _running_mobile_bundle_fingerprint() -> str:
        """Return the running Flet app.zip identity when launched from an APK."""
        archive = getattr(globals().get("__loader__"), "archive", None)
        candidates = [archive, *sys.path]
        for candidate in candidates:
            if not candidate:
                continue
            bundle = Path(str(candidate))
            if bundle.name.lower() != "app.zip" or not bundle.is_file():
                continue
            try:
                digest = hashlib.sha256()
                with bundle.open("rb") as source:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(chunk)
                return digest.hexdigest()
            except OSError:
                continue
        # 新版 serious_python 会解压 app.zip，sys.path 不再保留压缩包。
        # 从当前进程映射找到实际安装的 base.apk，而非依赖可被清除的设置。
        try:
            maps = Path("/proc/self/maps").read_text(encoding="utf-8")
        except OSError:
            return ""
        apk_paths = set()
        for line in maps.splitlines():
            fields = line.split(None, 5)
            if len(fields) != 6:
                continue
            mapped = fields[5].removesuffix(" (deleted)")
            if mapped.startswith("/data/app/"):
                if ".apk" in mapped:
                    apk_paths.add(mapped.split(".apk", 1)[0] + ".apk")
                elif "/lib/" in mapped:
                    apk_paths.add(mapped.split("/lib/", 1)[0] + "/base.apk")
        for apk_path in sorted(apk_paths):
            try:
                with zipfile.ZipFile(apk_path) as apk, apk.open("assets/app.zip") as source:
                    digest = hashlib.sha256()
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(chunk)
                    return digest.hexdigest()
            except (OSError, KeyError, zipfile.BadZipFile):
                continue
        return ""

    @feature_action("updates")
    async def check_mobile_update(
        self, silent: bool = False, _: Any = None
    ) -> None:
        """查询手机发布批次；自动检查只提示尚未打开过下载页的批次。"""
        if self._checking_mobile_update:
            if not silent:
                self.show_snack("正在检查更新，请稍候")
            return
        self._checking_mobile_update = True
        try:
            if await self._check_hybrid_mobile_update(silent):
                return
            handled_release_id = str(
                self.store.settings.get("opened_mobile_release")
                or self.store.settings.get("installed_mobile_release") or ""
            ).strip()
            release = await self.call_api(
                self.api.check_mobile_update, handled_release_id
            )
            response_channel = str(
                release.get("channel") or release.get("platform") or ""
            ).strip().lower()
            # 旧服务端只有电脑端单渠道且会忽略 channel 参数；没有明确回传
            # mobile 时不可把桌面 EXE 当成手机更新包。
            if response_channel != UPDATE_CHANNEL:
                if not silent:
                    self.show_snack("服务端暂未启用更新渠道")
                return
            release_id = str(release.get("release_id") or "").strip()
            same_release = bool(release_id and release_id == handled_release_id)

            # If the server hosts the very same Flet program as this installed
            # APK, a newer publication ID alone must not trigger an update.
            published_bundle = str(release.get("bundle_fingerprint") or "").strip().lower()
            running_bundle = (await asyncio.to_thread(self._running_mobile_bundle_fingerprint)
                              if published_bundle else "")
            if published_bundle and running_bundle == published_bundle:
                if release_id and release_id != handled_release_id:
                    self.store.settings["opened_mobile_release"] = release_id
                    self.store.save_settings()
                if not silent:
                    self.show_snack("已经是最新版本")
                return

            # 打开过下载页不代表 APK 已安装。自动检查不重复打扰用户；
            # 手动检查仍提供重新下载入口，避免误报“已经是最新版本”。
            if same_release:
                if not silent:
                    has_package = bool(
                        release.get("filename")
                        or (
                            release.get("download_url")
                            and release.get("download_url") != release.get("download_path")
                        )
                    )
                    if self._update_flag(release.get("enabled", True)) and has_package:
                        self.show_mobile_update_dialog(release, same_release=True)
                    else:
                        self.show_snack("当前没有可下载的更新包")
                return

            available_value = release.get("update_available")
            if available_value is None:
                available_value = release.get("available", release.get("enabled", False))
            available = self._update_flag(available_value)

            if not available:
                if not silent:
                    self.show_snack("已经是最新版本")
                return
            self.show_mobile_update_dialog(release)
        except ApiError as exc:
            if not silent and not self._stopped:
                self.show_snack(f"检查更新失败：{exc}", True)
        except Exception as exc:
            if not silent and not self._stopped:
                self.show_snack(f"检查更新失败：{exc}", True)
        finally:
            self._checking_mobile_update = False

    async def _check_hybrid_mobile_update(self, silent: bool) -> bool:
        """Signed channel first; old servers/developer preview keep legacy behavior."""
        from jimi_update_boot import public_key
        from jimi_update_client import HybridUpdateClient, UpdateError, hot_release_failed
        if self._native_updater is None:
            try:
                from jimi_update_native import UpdateNative
            except ImportError:
                # Source preview without pip installing the local extension.
                import jimi_update_boot
                package = jimi_update_boot._BUNDLE_ROOT / "extensions" / "jimi-update-native" / "src"
                if not package.is_dir():
                    return False
                if str(package) not in sys.path:
                    sys.path.append(str(package))
                from jimi_update_native import UpdateNative
            self._native_updater = UpdateNative()
        if not self._hybrid_runtime_ready:
            try:
                installed = await self._native_updater.installed_package()
            except Exception as exc:
                # A slow native channel is not evidence of an old client. Do
                # not turn a transient probe failure into a legacy full APK.
                raise UpdateError("更新组件暂未就绪，请稍后重新检查") from exc
            if not isinstance(installed, dict):
                raise UpdateError("暂时无法读取安装包信息，请稍后重试")
            if installed.get("available") is not True:
                if (installed.get("available") is False and
                        installed.get("reason") in ("android_only", "native_plugin_missing")):
                    return False  # Explicitly unsupported preview/older client.
                raise UpdateError("暂时无法读取安装包信息，请稍后重试")
            if not isinstance(installed.get("source_path"), str) or not installed["source_path"]:
                raise UpdateError("暂时无法读取安装包信息，请稍后重试")
            self._hybrid_updater = HybridUpdateClient(self.store.root, self.api.base_url, public_key())
            await asyncio.to_thread(self._hybrid_updater.set_runtime, installed["source_path"])
            self._hybrid_runtime_ready = True
            notice = await asyncio.to_thread(self._hybrid_updater.consume_notice)
            if notice:
                self.show_snack(notice)
        updater = self._hybrid_updater
        if self._stopped:
            return True
        updater.cancel.clear()
        updater.server_url = self.api.base_url.rstrip("/")
        envelope = await asyncio.to_thread(updater.fetch_manifest)
        if self._stopped:
            return True
        if envelope is None:
            # HTTP only returns None after verifying a fresh signed empty reply.
            if urllib.parse.urlsplit(updater.server_url).scheme == "http":
                if not silent:
                    self.show_snack("当前没有发布更新")
                return True
            return False
        payload = envelope["payload"]  # Already authenticated and strictly validated.
        if not payload["enabled"]:
            # Only an authenticated external-link publication permits the old
            # download channel. A plain withdrawal still stops here.
            if payload.get("legacy_fallback") is True:
                return False
            if not silent:
                self.show_snack("当前没有发布更新")
            return True
        if await asyncio.to_thread(updater.is_current, payload):
            if not silent and not self._stopped:
                self.show_snack("已经是最新版本")
            return True
        if not payload.get("hot") and await asyncio.to_thread(updater.stage_bundled_if_needed, envelope):
            if not self._stopped:
                self.show_snack("更新已准备好，下次打开生效")
            return True
        if updater.can_hot_update(payload):
            state = updater.state()
            if hot_release_failed(state, payload["release_id"], payload["hot"]["id"]):
                if not silent:
                    self.show_snack("此更新上次启动失败，已回退，等待修复版本", True)
                return True
            if ((state.get("pending") or {}).get("hot_id") == payload["hot"]["id"] and
                    (state.get("pending") or {}).get("slot") == payload["release_id"]):
                if not silent:
                    self.show_snack("更新已准备好，下次打开生效")
                return True
            await asyncio.to_thread(updater.stage_hot, envelope)
            if not self._stopped:
                self.show_snack("更新已准备好，下次打开生效")
        elif not self._stopped and not (
            silent and self.store.settings.get("opened_mobile_release") == payload["release_id"]
        ):
            self.show_hybrid_update_dialog(envelope)
        return True

    def show_hybrid_update_dialog(self, envelope: dict[str, Any]) -> None:
        import jimi_update_client as update_client
        payload = envelope["payload"]
        title = str(payload.get("display_version") or "新版本")
        notes = str(payload.get("notes") or "本次更新需要由系统确认安装。")
        planner = getattr(self._hybrid_updater, "apk_download_plan", None)
        plan = (planner(payload) if callable(planner) else
                {"kind": "full", "download_size": payload["apk"]["size"]})
        estimated_mb = plan["download_size"] / 1_000_000
        download_hint = (
            f"预计下载 {estimated_mb:.2f} MB 更新，随后由系统确认安装。更新失败不会自动下载整包。"
            if plan["kind"] == "delta" else
            f"当前安装包没有可用版本，本次需下载 {estimated_mb:.2f} MB 完整更新包并由系统确认安装。"
        )

        async def install(_: Any = None, *, allow_full: bool = False) -> None:
            if self._installing_mobile_update:
                return
            self._installing_mobile_update = True
            status = ft.Text("正在准备更新…", size=14, expand=True)
            ring = ft.ProgressRing(width=26, height=26, stroke_width=3)
            download_bar = ft.ProgressBar(value=None, height=6, color=self.palette.accent)
            download_size = ft.Text("0.00 MB / -- MB", size=12, color=self.palette.subtext)
            progress_content = ft.Column(
                [ft.Row([ring, status], spacing=14), download_bar, download_size],
                tight=True, spacing=12, horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            )
            try:
                self.close_dialog()
                progress_dialog = self.show_dialog("更新", progress_content, [])
            except Exception:
                self._installing_mobile_update = False
                return
            loop = asyncio.get_running_loop()
            last = [0.0, None, None]
            receiving_progress = True
            needs_full_confirmation = False

            def size_text(done: int, total: int) -> str:
                return f"{done / 1_000_000:.2f} MB / {total / 1_000_000:.2f} MB"

            def paint_progress(done: int, total: int) -> None:
                now = time.monotonic()
                # A different-sized fallback APK, a restarted transfer, and the
                # final chunk must bypass throttling so the display stays true.
                reset = last[1] != total or last[2] is None or done < last[2]
                if not reset and now - last[0] < 0.15 and done != total:
                    return
                last[:] = [now, total, done]
                def paint():
                    if (self._stopped or not self._installing_mobile_update
                            or not receiving_progress or not progress_dialog.open):
                        return
                    fraction = min(1.0, max(0.0, done / total)) if total > 0 else 1.0
                    download_bar.value = fraction
                    download_size.value = size_text(done, total)
                    status.value = ("下载完成，正在校验与准备安装…" if done == total
                                    else f"正在下载更新 {round(fraction * 100)}%")
                    try:
                        progress_content.update()
                    except Exception:
                        pass
                loop.call_soon_threadsafe(paint)

            try:
                # A withdrawn/replaced release must not start a new installation.
                newest = await asyncio.to_thread(self._hybrid_updater.fetch_manifest)
                if not newest or newest["payload"].get("release_id") != payload["release_id"] or not newest["payload"]["enabled"]:
                    raise ValueError("更新发布已改变，请重新检查")
                options = {"allow_full_fallback": True} if allow_full else {}
                path = await asyncio.to_thread(self._hybrid_updater.prepare_apk, newest, paint_progress, **options)
                receiving_progress = False
                download_bar.value = 1.0
                if last[1] is not None:
                    download_size.value = size_text(last[2], last[1])
                else:
                    # A verified installer already exists locally: do not
                    # present its size as newly downloaded network traffic.
                    size = payload["apk"]["size"]
                    download_size.value = "已缓存 " + size_text(size, size)
                status.value = "更新包已就绪，正在确认发布状态…"
                if not self._stopped and progress_dialog.open:
                    progress_content.update()
                latest = await asyncio.to_thread(self._hybrid_updater.fetch_manifest)
                if not latest or not latest["payload"]["enabled"] or latest["payload"].get("release_id") != payload["release_id"]:
                    raise ValueError("下载期间更新发布已改变，请重新检查")
                if self._stopped:
                    return
                status.value = "正在校验更新包与安装权限…"
                status.update()
                await asyncio.to_thread(
                    self._hybrid_updater.record_install_request, payload["apk"]["sha256"], payload["release_id"]
                )
                result = await self._native_updater.install_apk(str(path), payload["apk"]["sha256"])
                if result.get("status") == "submitted":
                    self.store.settings["opened_mobile_release"] = payload["release_id"]
                    self.store.save_settings()
                    self.show_snack("安装请求已提交，请完成系统确认")
                elif result.get("status") == "permission_required":
                    self.show_snack(
                        "请允许 JIMI 安装更新，返回后会自动继续安装"
                        if result.get("permission_resume_supported") is True else
                        "请允许 JIMI 安装更新，返回后再次点击更新即可继续安装已下载的更新包"
                    )
                elif result.get("reason") == "install_in_progress":
                    self.show_snack("正在准备系统安装，请稍候")
                else:
                    self.show_snack(f"无法安装更新：{result.get('reason') or '系统未支持'}", True)
            except Exception as exc:
                if isinstance(exc, getattr(update_client, "FullApkFallbackRequired", ())):
                    needs_full_confirmation = True
                elif not self._stopped:
                    self.show_snack(f"更新未完成：{exc}", True)
            finally:
                receiving_progress = False
                self._installing_mobile_update = False
                self._close_removal_progress(progress_dialog)
            if needs_full_confirmation and not self._stopped:
                async def allow_full_download(event: Any) -> None:
                    await install(event, allow_full=True)

                self.show_dialog(
                    "更新未完成",
                    ft.Text(f"尚未开始下载完整更新包。可以重试更新，或允许在重试仍失败时下载 "
                            f"{payload['apk']['size'] / 1_000_000:.2f} MB 完整包。", size=14),
                    [ft.TextButton("稍后", on_click=lambda _: self.close_dialog()),
                     ft.TextButton("重试更新", on_click=install),
                     ft.FilledButton("允许整包更新", on_click=allow_full_download)],
                )

        self.show_dialog(
            "发现更新",
            ft.Column([ft.Text(title, size=19, weight=ft.FontWeight.BOLD),
                       ft.Text(notes, size=14),
                       ft.Text(download_hint, size=12, color=self.palette.subtext)],
                      tight=True, spacing=10),
            [ft.TextButton("稍后", on_click=lambda _: self.close_dialog()),
             ft.FilledButton("下载并安装", on_click=install)],
        )

    def show_mobile_update_dialog(
        self, release: dict[str, Any], *, same_release: bool = False
    ) -> None:
        release_id = str(release.get("release_id") or "").strip()
        display_version = str(
            release.get("display_version")
            or release.get("version")
            or "新版本"
        ).strip()
        raw_notes = release.get("notes", release.get("description", ""))
        if isinstance(raw_notes, list):
            notes = "\n".join(str(item).strip() for item in raw_notes if str(item).strip())
        else:
            notes = str(raw_notes or "").strip()
        if not notes:
            notes = "更新包已经准备好，点击后将由系统浏览器下载安装。"

        async def open_download(_: Any = None) -> None:
            download_url = self.api.mobile_update_download_url(release)
            self.close_dialog()
            opened = False
            first_error: Exception | None = None
            try:
                await ft.UrlLauncher().launch_url(
                    download_url,
                    mode=ft.LaunchMode.EXTERNAL_APPLICATION,
                )
                opened = True
            except Exception as exc:
                first_error = exc
                # 兼容仍提供 Page.launch_url() 的旧版 Flet 运行环境。
                fallback = getattr(self.page, "launch_url", None)
                if callable(fallback):
                    try:
                        fallback_result = fallback(download_url)
                        if asyncio.iscoroutine(fallback_result):
                            await fallback_result
                        opened = True
                    except Exception as fallback_exc:
                        first_error = fallback_exc
            if not opened:
                self.show_snack(
                    f"无法打开更新下载：{first_error or '系统没有可用的浏览器'}",
                    True,
                )
                return

            # 这里只记录下载页已打开，不能据此宣称 APK 已安装。
            # 服务端显示版本也不能写成应用自身版本。
            if release_id:
                self.store.settings["opened_mobile_release"] = release_id
                self.store.save_settings()
            self.show_snack("已打开更新下载页面")

        status_text = (
            "这个更新包曾打开过下载页；无法确认安装是否完成，可以重新下载。"
            if same_release
            else "发现新的手机端发布批次。"
        )
        self.show_dialog(
            "当前发布批次" if same_release else "发现更新",
            ft.Column(
                tight=True,
                spacing=10,
                controls=[
                    ft.Container(
                        padding=ft.Padding(12, 10, 12, 10),
                        border_radius=14,
                        bgcolor=_with_opacity(0.10, self.palette.accent),
                        content=ft.Row(
                            spacing=10,
                            controls=[
                                ft.Icon(
                                    ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED,
                                    color=self.palette.accent,
                                    size=24,
                                ),
                                ft.Column(
                                    expand=True,
                                    tight=True,
                                    spacing=2,
                                    controls=[
                                        ft.Text(
                                            f"发布版本  {display_version}",
                                            size=16,
                                            weight=ft.FontWeight.W_700,
                                            color=self.palette.text,
                                        ),
                                        ft.Text(
                                            f"本机版本  {APP_VERSION}",
                                            size=11.5,
                                            color=self.palette.subtext,
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ),
                    ft.Text(status_text, size=12.5, color=self.palette.subtext),
                    ft.Text(notes, size=13.5, color=self.palette.text),
                ],
            ),
            [
                ft.TextButton("稍后", on_click=lambda _: self.close_dialog()),
                ft.TextButton(
                    "重新下载" if same_release else "立即更新",
                    on_click=open_download,
                ),
            ],
            scrollable=True,
        )

    # ---------------------------- 通用 UI 组件 ----------------------------
    def _press_feedback(
        self, surface: ft.Container, action: Callable[..., Any], *, source: bool = True
    ) -> ft.Container:
        # 共享按压手势记录转场起点；外观层复用该包装，从而保持点击与动画的业务路径一致。
        """按下压缩、松开轻回弹；记录真实触点供下一级展开使用。"""
        native_press = self.liquid_ui
        frame = ft.Container(
            width=surface.width, height=surface.height, expand=surface.expand,
            on_click=action, ink=False,
        )
        surface.expand = None
        surface.on_click = None
        surface.ink = False
        surface.scale = 1.0
        surface.animate_scale = None if native_press else self._function_animation(140, ft.AnimationCurve.EASE_OUT_CUBIC)
        # 常驻 AnimatedOpacity，返回时只改目标值，不临时更换卡片的控件层级。
        surface.animate_opacity = ft.Animation(420, ft.AnimationCurve.EASE_OUT_CUBIC)
        press: dict[str, Any] = {}
        measured: dict[str, float] = {}

        def resized(event: Any) -> None:
            for key in ("width", "height"):
                value = getattr(event, key, None)
                if value and value > 0:
                    measured[key] = float(value)

        frame.on_size_change = resized if source else None

        def down(event: Any) -> None:
            width = float(measured.get("width") or frame.width or max(240, (self.page.width or 390) - 32))
            height = float(measured.get("height") or frame.height or 76)
            local = getattr(event, "local_position", None)
            global_pos = getattr(event, "global_position", None)
            if local is not None and global_pos is not None:
                press.update(left=global_pos.x - local.x, top=global_pos.y - local.y,
                             width=width, height=height, radius=surface.border_radius or 17)
                anchor = ft.Alignment(
                    max(-1, min(1, 2 * local.x / width - 1)),
                    max(-1, min(1, 2 * local.y / height - 1)),
                )
            else:
                anchor = ft.Alignment.CENTER
            if self.liquid_ui:
                return  # Native Listener owns the spring, Python records only bounds.
            surface.animate_scale = self._function_animation(110, ft.AnimationCurve.EASE_OUT_CUBIC)
            surface.scale = ft.Scale(scale=0.965, alignment=anchor)
            surface.update()

        def release(_: Any = None) -> None:
            if self.liquid_ui:
                return
            # 回弹只发生在按压对象上，整个页面不左右摇晃。
            anchor = getattr(surface.scale, "alignment", None) or ft.Alignment.CENTER
            surface.animate_scale = self._function_animation(300 if self.modern_ui else 340,
                ft.AnimationCurve.EASE_OUT_CUBIC if self.modern_ui else ft.AnimationCurve.EASE_OUT_BACK)
            surface.scale = ft.Scale(scale=1.0, alignment=anchor)
            surface.update()

        async def activate(event: Any) -> None:
            release()
            if source and not press:
                # 某些设备只上报 tap、漏掉 tap_down；仍可用触点还原入口矩形。
                local = getattr(event, "local_position", None)
                global_pos = getattr(event, "global_position", None)
                if local is not None and global_pos is not None:
                    width = float(measured.get("width") or frame.width or max(240, (self.page.width or 390) - 32))
                    height = float(measured.get("height") or frame.height or 76)
                    press.update(left=global_pos.x - local.x, top=global_pos.y - local.y,
                                 width=width, height=height, radius=surface.border_radius or 17)
            if source and press:
                self._last_press_source = dict(
                    press, timestamp=time.monotonic(), control=surface
                )
            if frame.url:
                await ft.UrlLauncher().launch_url(str(frame.url))
            elif callable(frame.on_click):
                result = frame.on_click(event)
                if asyncio.iscoroutine(result):
                    await result

        frame.content = ft.GestureDetector(
            content=surface, mouse_cursor=ft.MouseCursor.CLICK,
            on_tap_down=down, on_tap_up=release, on_tap_cancel=release,
            on_tap=activate,
        )
        return frame

    def _photo_thumbnail_source(self, surface: ft.Container) -> ft.GestureDetector:
        action = surface.on_click
        measured: dict[str, float] = {}
        press: dict[str, Any] = {}
        def resized(event: Any) -> None:
            for key in ("width", "height"):
                value = getattr(event, key, None)
                if value and value > 0:
                    measured[key] = float(value)
        def down(event: Any) -> None:
            press.clear()
            local, position = getattr(event, "local_position", None), getattr(event, "global_position", None)
            if local is not None and position is not None:
                press.update(left=position.x - local.x, top=position.y - local.y,
                             width=measured.get("width") or surface.width,
                             height=measured.get("height") or surface.height,
                             radius=surface.border_radius or 13)
        def activate(event: Any) -> None:
            self._last_press_source = dict(press, control=surface, timestamp=time.monotonic()) if press else None
            if action:
                action(event)
        surface.on_size_change = resized
        surface.on_click = None
        return ft.GestureDetector(content=surface, on_tap_down=down, on_tap=activate)

    def card(
        self, content: ft.Control, *, padding: int | ft.Padding = 16,
        radius: int = 18, height: int | None = None,
        on_click: Callable[..., Any] | None = None,
        border_color: str | None = None, backdrop_grouped: bool = False,
    ) -> ft.Container:
        glass = {"backdrop_grouped": True} if backdrop_grouped else {}
        return self._ui_components.card(content, padding=padding, radius=radius,
            height=height, on_click=on_click, border_color=border_color, **glass)

    def round_icon_button(
        self, icon: Any, on_click: Callable[..., Any], *,
        color: str | None = None, bgcolor: str | None = None,
        size: int = 44, tooltip: str | None = None,
    ) -> ft.Container:
        return self._ui_components.icon_button(icon, on_click, color=color,
            bgcolor=bgcolor, size=size, tooltip=tooltip)

    def primary_button(
        self, label: str, on_click: Callable[..., Any], *,
        icon: Any | None = None, expand: bool = False, height: int = 46,
        danger: bool = False, disabled: bool = False,
    ) -> ft.Container:
        return self._ui_components.primary_button(label, on_click, icon=icon,
            expand=expand, height=height, danger=danger, disabled=disabled)

    def input_field(
        self, hint: str, *, value: str = "", password: bool = False,
        multiline: bool = False, prefix_icon: Any | None = None,
        on_submit: Callable[..., Any] | None = None,
    ) -> ft.TextField:
        return self._ui_components.input_field(hint, value=value, password=password,
            multiline=multiline, prefix_icon=prefix_icon, on_submit=on_submit)

    def avatar(
        self, name: str, avatar_url: str = "", *, radius: int = 24,
        is_group: bool = False,
    ) -> ft.Control:
        return self._ui_components.avatar(name, avatar_url, radius=radius, is_group=is_group)

    def page_header(
        self, title: str, *, back: Callable[..., Any] | None = None,
        actions: list[ft.Control] | None = None, subtitle: str | None = None,
        title_control: ft.Text | None = None,
    ) -> ft.Container:
        return self._ui_components.header(title, back=back, actions=actions,
            subtitle=subtitle, title_control=title_control)

    def _primary_header_viewport(self, header: ft.Control, content: ft.Control, *,
                                 toolbar: ft.Control | None = None,
                                 horizontal_padding: float = 16, top_gap: float = 4,
                                 bottom_gap: float = 18,
                                 blur_boundary_inset: float = 0) -> ft.Control:
        return liquid_design.header_viewport_type()(expand=True, header=header,
            toolbar=toolbar, content=content, horizontal_padding=horizontal_padding,
            top_gap=top_gap, bottom_padding=self._primary_navigation_clearance() + bottom_gap,
            blur_boundary_inset=blur_boundary_inset)

    def _float_mine_header(self, view: ft.Container, *, horizontal_padding: float = 16,
                           bottom_gap: float = 18) -> ft.Container:
        if not self._header_viewport_ready:
            return view
        header, content = view.content.controls
        viewport = content.content if isinstance(content, ft.Container) else content
        viewport.padding = None  # Native measured MediaQuery owns scroll padding.
        view.padding = None
        view.content = self._primary_header_viewport(header, viewport,
            horizontal_padding=horizontal_padding, bottom_gap=bottom_gap)
        return view

    def _float_search_header(self, view: ft.Container, controls: list[ft.Control], *,
                             horizontal_padding: float = 16) -> ft.Container:
        self._primary_search_viewport = None
        if self.oxygen_active and self.feature_enabled("oxygen_assistant") and self.feature_enabled("ai_search"):
            # The Oxygen pager owns the title and its top system inset.
            return view
        if not self._header_viewport_ready:
            return view
        if isinstance(self.search_result_host.content, ft.ListView):
            self.search_result_host.content.padding = None
        view.padding = None
        view.content = self._primary_header_viewport(controls[0], self.search_result_host,
            toolbar=ft.Column(tight=True, spacing=0, controls=controls[1:]),
            horizontal_padding=horizontal_padding, top_gap=6)
        self._primary_search_viewport = view.content
        return view

    def empty_state(
        self, icon: Any, title: str, subtitle: str, *, expand: bool = True,
    ) -> ft.Container:
        return self._ui_components.empty_state(icon, title, subtitle, expand=expand)

    # ---------------------------- 登录 / 注册 ----------------------------
    def build_auth_screen(self) -> ft.Control:
        # 登录/注册共用表单但协议确认只绑定注册版本；登录返回后再保存会话并交接各原生功能凭据。
        phone = self.input_field("手机号", prefix_icon=ft.Icons.PHONE_ANDROID_ROUNDED)
        password = self.input_field(
            "密码", password=True, prefix_icon=ft.Icons.LOCK_OUTLINE_ROUNDED
        )
        nickname = self.input_field(
            "昵称（注册时填写）", prefix_icon=ft.Icons.BADGE_OUTLINED
        )
        nickname.visible = False
        status = ft.Text("", size=13, color=self.palette.danger)
        auth_mode = {"register": False}
        submit_holder = ft.Container()
        toggle_text = ft.TextButton()
        consent = ft.Checkbox(label="我已阅读并同意用户协议与隐私政策", value=False)
        policy_link = ft.TextButton(content=ft.Text("阅读用户协议与隐私政策", size=12, color="#3478C8"))
        consent_area = ft.Column(visible=False, tight=True, spacing=0, controls=[consent, policy_link])

        def update_consent() -> None:
            agreed = bool(self.policy_document.get("version") and
                          self._registration_policy_version == self.policy_document.get("version"))
            consent.value = agreed
            if auth_mode["register"]:
                submit_holder.content = self.primary_button("注册账号", submit,
                    icon=ft.Icons.PERSON_ADD_ALT_1_ROUNDED, expand=True, height=50, disabled=not agreed)
            self.page.update()

        self._auth_policy_changed = update_consent

        async def review_policy(_: Any = None) -> None:
            await self.refresh_policies()
            if auth_mode["register"]:
                self.show_policy_consent(registration=True)

        async def consent_changed(event: Any) -> None:
            if not event.control.value:
                self._registration_policy_version = ""
                update_consent()
                return
            consent.value = False
            update_consent()
            await review_policy()

        consent.on_change = consent_changed
        policy_link.on_click = review_policy

        def apply_mode(registering: bool) -> None:
            auth_mode["register"] = registering
            nickname.visible = registering
            consent_area.visible = registering
            submit_holder.content = self.primary_button(
                "注册账号" if registering else "登录",
                submit,
                icon=ft.Icons.PERSON_ADD_ALT_1_ROUNDED
                if registering
                else ft.Icons.LOGIN_ROUNDED,
                expand=True,
                height=50,
                disabled=registering and not bool(self._registration_policy_version and
                    self._registration_policy_version == self.policy_document.get("version")),
            )
            toggle_text.content = (
                "已有账号，返回登录" if registering else "还没有账号？立即注册"
            )
            self.page.update()
            if registering:
                update_consent()
                self.page.run_task(review_policy)

        async def submit(_: Any = None) -> None:
            status.value = ""
            raw_phone = phone.value.strip()
            raw_password = password.value
            if not raw_phone or not raw_password:
                status.value = "请完整填写手机号和密码"
                self.page.update()
                return
            try:
                if auth_mode["register"]:
                    if not self._registration_policy_version or self._registration_policy_version != self.policy_document.get("version"):
                        raise ApiError("请先阅读并同意用户协议与隐私政策")
                    if not nickname.value.strip():
                        raise ApiError("注册时请填写昵称")
                    self.api.registration_policy_version = self._registration_policy_version
                    await self.call_api(
                        self.api.register,
                        raw_phone,
                        raw_password,
                        nickname.value.strip(),
                    )
                    self.show_snack("注册成功，请登录")
                    apply_mode(False)
                    password.value = ""
                    self.page.update()
                    return
                result = await self.call_api(self.api.login, raw_phone, raw_password)
                self.session = {
                    "phone": str(result.get("phone") or raw_phone),
                    "nickname": str(result.get("nickname") or raw_phone),
                    "avatar": str(result.get("avatar") or ""),
                    "uid": str(result.get("uid") or ""),
                }
                self.store.settings.update(self.session)
                self.store.settings["oxygen_login_slot"] = secrets.token_hex(16)
                if isinstance(result.get("oxygen_token"), str):
                    self.session["oxygen_token"] = result["oxygen_token"]
                self._background_messages.remember_login(result.get("background_messages"))
                self._private_chat.remember_login(result.get("private_chat_token"))
                self._ban_appeals.remember_login(result.get("appeal_token"))
                await asyncio.to_thread(self._feedback_log.started, self.ui_version)
                self._feedback.remember_login(result.get("feedback_token"))
                self.store.save_settings()
                self._startup_access_ready = True
                self.api.account_phone = self.phone
                self._apply_account_ban(result.get("account_ban"), render=False)
                self._apply_plus_status(result.get("plus_status"))
                self._auth_policy_changed = None
                self._apply_policy_status(result, render=False)
                login_session = self.session
                self.mount_shell()
                if login_session.get("oxygen_token"):
                    await self._remember_oxygen_token(login_session["oxygen_token"], login_session)
            except ApiError as exc:
                status.value = str(exc)
                self.page.update()

        def toggle(_: Any = None) -> None:
            apply_mode(not auth_mode["register"])

        toggle_text.content = "还没有账号？立即注册"
        toggle_text.on_click = toggle
        submit_holder.content = self.primary_button(
            "登录",
            submit,
            icon=ft.Icons.LOGIN_ROUNDED,
            expand=True,
            height=50,
        )
        return ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            padding=18,
            alignment=ft.Alignment.CENTER,
            content=ft.Column(
                scroll=ft.ScrollMode.AUTO,
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                controls=[
                    ft.Container(
                        alignment=ft.Alignment.CENTER,
                        content=ft.Column(
                            tight=True,
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Container(
                                    width=86,
                                    height=86,
                                    border_radius=30,
                                    gradient=ft.RadialGradient(
                                        center=ft.Alignment(-0.45, -0.55),
                                        radius=1.15,
                                        colors=[
                                            _mix_hex(self.palette.accent, "#FFFFFF", 0.60),
                                            self.palette.accent,
                                            _mix_hex(self.palette.accent, "#081226", 0.42),
                                        ],
                                        stops=[0.0, 0.54, 1.0],
                                    ),
                                    shadow=ft.BoxShadow(
                                        color=_with_opacity(0.35, self.palette.accent),
                                        blur_radius=32,
                                        spread_radius=2,
                                    ),
                                    alignment=ft.Alignment.CENTER,
                                    content=ft.Icon(ft.Icons.CHAT_BUBBLE_ROUNDED, color="#FFFFFF", size=40),
                                ),
                                ft.Text(APP_NAME, size=30, weight=ft.FontWeight.W_800, color=self.palette.text),
                                ft.Text("", size=13, color=self.palette.subtext),
                            ],
                        ),
                    ),
                    self.card(
                        ft.Column(
                            tight=True,
                            spacing=12,
                            controls=[
                                phone,
                                password,
                                nickname,
                                consent_area,
                                status,
                                submit_holder,
                                ft.Container(content=toggle_text, alignment=ft.Alignment.CENTER),
                            ],
                        ),
                        padding=18,
                        radius=24,
                    ),
                    ft.Text(
                        "注册前请阅读用户协议与隐私政策",
                        size=11,
                        color=self.palette.subtext,
                        text_align=ft.TextAlign.CENTER,
                    ),
                ],
            ),
        )

    # ---------------------------- 底栏与转场 ----------------------------
    def build_bottom_navigation(self) -> ft.Container:
        # Invalidate detached controls before swapping styles; stale callbacks
        # must never animate the new style or revive an old orb loop.
        # 根据当前风格和原生能力选择导航表现；活动 tab 仍由共享控制器持有。
        self._nav_dragging = self._nav_pressed = False
        self._nav_bounce_pending = False
        self._nav_gesture_token = getattr(self, "_nav_gesture_token", 0) + 1
        self._nav_selector = None
        self._orb_flow = self._orb_drift = None
        self._liquid_navigation = None
        self._modern_segment = None
        self._liquid_primary_target = None
        if self.oxygen_active:
            from jimi_oxygen import build_dock
            return build_dock(self)
        if compose_design.enabled(self):
            return ft.Container(visible=False)
        if self.liquid_ui:
            return self._build_liquid_navigation()
        if self.modern_ui and self._native_scene_motion and self._minimal_tabs_ready:
            return self._build_modern_segment()
        if self.effective_navigation_style == "orb":
            return self._build_orb_navigation()
        return self._build_dock_navigation()

    def _build_modern_segment(self) -> ft.Container:
        """Keep pointer tracking, pressed scale and thumb spring in Flutter."""
        p = self.palette
        self._nav_tabs = ("chat", "search", "mine")
        self._nav_palette_key = (self.dark, p.accent, "dock", self.ui_version)
        labels = ("聊天", "搜索", "我的")
        icons = (ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED, ft.Icons.SEARCH_ROUNDED,
                 ft.Icons.PERSON_OUTLINE_ROUNDED)
        glyphs = []
        for tab, label, icon in zip(self._nav_tabs, labels, icons):
            layers = []
            for active in (False, True):
                color = p.accent if active else p.subtext
                layers.append(ft.Container(opacity=float((tab == self.active_tab) == active),
                    animate_opacity=ft.Animation(150, ft.AnimationCurve.EASE_OUT),
                    alignment=ft.Alignment.CENTER,
                    content=ft.Column(tight=True, spacing=3, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[modern_design.line_icon(icon, size=22, color=color),
                                  ft.Text(label, size=11.5, color=color, weight=ft.FontWeight.W_600)])))
            glyphs.append(ft.Semantics(label=label, exclude_semantics=True,
                content=ft.Stack(height=54, controls=layers)))

        async def selected(event: Any) -> None:
            if segment is self._modern_segment and not self._secondary_stack and not self._ui_switch_pending:
                index = int(event.data)
                if 0 <= index < len(self._nav_tabs):
                    await self.navigate_primary(self._nav_tabs[index])

        segment = self._modern_segment = modern_design.MinimalTabs(
            controls=glyphs, selected_index=self._nav_tabs.index(self.active_tab),
            bgcolor="#00000000", thumb_color=p.active, padding=ft.Padding.all(3),
            on_change=selected)
        return ft.Container(left=14, right=14, bottom=10, height=70, padding=4,
            border_radius=28, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            blur=ft.Blur(18, 18), bgcolor=_with_opacity(0.90, p.card),
            border=ft.Border.all(0.5, _with_opacity(0.45, p.border)), content=segment)

    def _build_liquid_navigation(self) -> ft.Container:
        """The reference's springs, hit testing and GPU lenses live in Dart."""
        if not self._liquid_ready:
            raise RuntimeError("Liquid renderer has not completed its capability handshake")
        _, tabs_type, _ = liquid_design.native_controls()
        self._nav_tabs = ("chat", "search", "mine")
        self._nav_visuals = {}
        self._nav_palette_key = (self.dark, self.palette.accent, "dock", self.ui_version)
        token = self._nav_gesture_token
        navigation = tabs_type(selected_index=self._nav_tabs.index(self.active_tab),
            dark=self.dark, accent=self.palette.accent,
            advanced_material=self.advanced_material_active,
            labels=["聊天", "搜索", "我的"], height=64)
        self._liquid_navigation = navigation

        async def select(event: Any) -> None:
            current = (navigation is self._liquid_navigation and self.liquid_ui
                       and token == self._nav_gesture_token and not self._stopped
                       and not self._secondary_stack and not self._ui_switch_pending)
            index = getattr(event, "index", None)
            if current and type(index) is int and 0 <= index < len(self._nav_tabs):
                await self.navigate_primary(self._nav_tabs[index])
            # Reject late callbacks from a detached native tree; only the
            # currently mounted control is allowed to receive a reset.
            if navigation is self._liquid_navigation:
                if getattr(self, "_liquid_primary_target", None) is not None:
                    return  # Keep native feedback on the latest queued choice.
                selected = self._nav_tabs.index(self.active_tab)
                if navigation.selected_index != selected or not current:
                    navigation.selected_index = selected
                    self.page.update(navigation)

        navigation.on_change = select
        dock = ft.Container(left=14, right=14, bottom=10, height=70,
                            alignment=ft.Alignment.CENTER, content=navigation)
        if self._keyboard_fixed_viewport_ready:
            # The Flutter fallback follows the same physical-bottom placement
            # as Compose. Only this non-intercepting dock plane stays full size.
            return ft.Container(left=0, top=0, right=0, bottom=0,
                content=liquid_design.keyboard_fixed_viewport_type()(expand=True,
                    content=ft.Stack(fit=ft.StackFit.EXPAND, controls=[dock])))
        return dock

    def _build_dock_navigation(self) -> ft.Container:
        """磨砂底座 + 唯一可拖动的选中遮罩，不给每个 Tab 单独铺背景。"""
        p = self.palette
        motion = ft.Animation(220, ft.AnimationCurve.EASE_OUT_CUBIC)
        self._nav_palette_key = (self.dark, p.accent, self.effective_navigation_style, self.ui_version)
        self._nav_visuals = {}
        self._nav_semantics = {}
        self._nav_tabs = ("chat", "search", "mine")
        self._nav_track_width = max(180.0, float(self.page.width or 390) - 38)
        self._nav_position = float(self._nav_tabs.index(self.active_tab))
        self._nav_dragging = False
        self._nav_pressed = False
        self._nav_grab_offset = 0.0
        self._nav_bounce_serial = getattr(self, "_nav_bounce_serial", 0) + 1
        self._nav_bounce_pending = False
        self._nav_following = False
        self._nav_bounce_started = 0.0
        self._nav_gesture_token = getattr(self, "_nav_gesture_token", 0) + 1

        def item(tab: str, label: str, icon: Any) -> ft.Container:
            selected = tab == self.active_tab

            def layer(color: str, opacity: float) -> ft.Container:
                return ft.Container(
                    alignment=ft.Alignment.CENTER,
                    opacity=opacity,
                    animate_opacity=motion,
                    content=ft.Column(
                        tight=True,
                        spacing=3,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            modern_design.line_icon(icon, size=22, color=color) if self.modern_ui else self._ui_components.icon(icon, size=22, color=color),
                            ft.Text(label, size=11.5, color=color,
                                    weight=ft.FontWeight.W_600),
                        ],
                    ),
                )

            inactive = layer(p.subtext, 0.0 if selected else 1.0)
            active = layer(p.accent, 1.0 if selected else 0.0)

            async def select(_: Any) -> None:
                await self._commit_navigation(tab)

            semantics = ft.Semantics(
                label=label, button=True, selected=selected, on_tap=select,
                content=ft.Stack(expand=True, alignment=ft.Alignment.CENTER,
                                 controls=[inactive, active]),
            )
            self._nav_semantics[tab] = semantics
            surface = ft.Container(
                expand=True,
                height=60,
                scale=1.0 if selected else 0.96,
                animate_scale=motion,
                ink=False,
                content=semantics,
            )
            self._nav_visuals[tab] = (surface, inactive, active)
            return surface

        slot = self._nav_track_width / 3
        recoil = 4.0 if self._nav_position == 0 else -4.0 if self._nav_position == 2 else 0.0
        self._nav_recoil = ft.Container(
            width=slot - 8, height=54,
            offset=ft.Offset(recoil / (slot - 8), 0),
            animate_offset=ft.Animation(450, ft.AnimationCurve.EASE_IN_OUT_CUBIC),
            border_radius=22, ignore_interactions=True,
            bgcolor=_with_opacity(0.12 if self.dark else 0.085, p.accent),
            gradient=ft.LinearGradient(
                begin=ft.Alignment.TOP_LEFT, end=ft.Alignment.BOTTOM_RIGHT,
                colors=[_with_opacity(0.14 if self.dark else 0.32, "#FFFFFF"),
                        _with_opacity(0.06, p.accent)],
            ),
            border=ft.Border.all(0.8, _with_opacity(0.26, p.accent)),
            shadow=None if self.ui_version == "legacy" else ft.BoxShadow(
                color=_with_opacity(0.12, p.accent), blur_radius=12,
                spread_radius=-3, offset=ft.Offset(0, 3)),
        )
        self._nav_selector = ft.Container(
            left=0, top=3, width=slot - 8, height=54,
            offset=ft.Offset((4 + slot * self._nav_position - recoil) / (slot - 8), 0),
            content=self._nav_recoil, ignore_interactions=True,
            scale=ft.Scale(scale_x=1.0, scale_y=1.0),
            animate_offset=ft.Animation(330, ft.AnimationCurve.EASE_OUT_CUBIC),
            animate_scale=ft.Animation(330, ft.AnimationCurve.EASE_OUT_BACK),
        )
        self._nav_track = ft.Stack(
            expand=True, clip_behavior=ft.ClipBehavior.NONE,
            controls=[
                ft.Row(spacing=0, controls=[
                    item("chat", "聊天", ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED),
                    item("search", "搜索", ft.Icons.SEARCH_ROUNDED),
                    item("mine", "我的", ft.Icons.PERSON_OUTLINE_ROUNDED),
                ]),
                self._nav_selector,
            ],
        )
        self._nav_gestures = ft.GestureDetector(
            content=self._nav_track, drag_interval=16,
            mouse_cursor=ft.MouseCursor.CLICK, exclude_from_semantics=True,
            on_size_change=self._navigation_resized,
            on_tap_down=self._navigation_press,
            on_tap=self._navigation_tap,
            on_tap_cancel=self._navigation_tap_cancel,
            on_horizontal_drag_start=self._navigation_drag_start,
            on_horizontal_drag_update=self._navigation_drag_update,
            on_horizontal_drag_end=self._navigation_drag_end,
            on_horizontal_drag_cancel=self._navigation_drag_cancel,
        )
        navigation = ft.Container(
            left=14, right=14, bottom=10, height=70,
            border_radius=28,
            shadow=ft.BoxShadow(
                color=_with_opacity(0.25 if self.dark else 0.11, "#142238"),
                blur_radius=24, spread_radius=-6, offset=ft.Offset(0, 6),
            ),
            content=ft.Container(
                border_radius=28,
                clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                blur=ft.Blur(24, 24),
                bgcolor=_with_opacity(0.66 if self.dark else 0.60, p.card),
                border=ft.Border.all(0.7, _with_opacity(0.55, p.border)),
                padding=5,
                content=self._nav_gestures,
            ),
        )
        if self.modern_ui:
            # The opaque neutral indicator is a background layer. Keep the
            # icons and labels above it rather than painting over the active tab.
            self._nav_track.controls = [self._nav_selector, self._nav_track.controls[0]]
            self._nav_recoil.gradient = None
            self._nav_recoil.bgcolor = p.active
            self._nav_recoil.border = None
            self._nav_recoil.shadow = None
            self._nav_recoil.offset = ft.Offset(0, 0)
            self._nav_selector.offset = ft.Offset((4 + slot * self._nav_position) / (slot - 8), 0)
            self._nav_selector.animate_scale = ft.Animation(300, ft.AnimationCurve.EASE_OUT_CUBIC)
            navigation.shadow = None
            navigation.content.bgcolor = _with_opacity(0.90, p.card)
            navigation.content.border = ft.Border.all(0.5, _with_opacity(0.45, p.border))
            navigation.content.blur = ft.Blur(18, 18)
        elif self.millennium_ui:
            millennium_design.decorate_navigation(self, navigation)
        return navigation

    def _set_navigation_selection(self, tab: str) -> None:
        if self.modern_ui and self._modern_segment is not None:
            index = self._nav_tabs.index(tab)
            self._modern_segment.selected_index = index
            for i, glyph in enumerate(self._modern_segment.controls):
                inactive, active = glyph.content.controls
                inactive.opacity, active.opacity = float(i != index), float(i == index)
            return
        if self.liquid_ui:
            navigation = getattr(self, "_liquid_navigation", None)
            if navigation is not None:
                navigation.selected_index = self._nav_tabs.index(tab)
            return
        if self.effective_navigation_style == "orb":
            self._set_orb_navigation_selection(tab)
        elif self._nav_selector is not None and not self._nav_dragging:
            self._paint_navigation(float(self._nav_tabs.index(tab)))

    def _paint_navigation(self, position: float, *, follow: bool = False, snap: bool = False) -> None:
        previous = self._nav_position
        self._nav_position = max(0.0, min(2.0, position))
        direct_follow = follow and self.modern_ui
        slot = self._nav_track_width / 3
        width = slot - 8
        target = 4 + slot * self._nav_position
        # 回弹幅度固定，不随横跨距离放大；横移与微回弹在客户端同步运行。
        # 同时把按压伸展限制为每侧最多 3px，横屏宽底栏也不会挤出边框。
        pressed_scale = min(1.025 if self.modern_ui else 1.075, 1.0 + 6.0 / width)
        changed = abs(previous - self._nav_position) > 0.0001
        # Retarget the native paint transform, not AnimatedPositioned (which
        # relayouts the dock each frame). Duplicate selection updates must not
        # restart the running tween when the primary page is built.
        retarget = changed or follow or snap or self._nav_following
        self._nav_following = follow
        if retarget:
            self._nav_bounce_serial += 1
            self._nav_bounce_pending = False
            edge_bounce = not follow and not snap and changed and self._nav_position in (0.0, 2.0)
            # Two simultaneous client-side transforms form one continuous
            # bounded path. The slow 4px correction supplies the final recoil;
            # no completion event / Python round-trip starts a second tween.
            recoil = (4.0 if self._nav_position == 0.0 else -4.0) if edge_bounce and not self.modern_ui else 0.0
            duration = 0 if snap else 90 if follow else 330
            soft_recoil = edge_bounce and not self.modern_ui
            # Held modern gestures use native transforms directly. Even a
            # zero-duration implicit animation keeps animation widgets in the
            # drag path; only taps and release should start a settling tween.
            self._nav_selector.animate_offset = None if direct_follow else ft.Animation(
                duration, ft.AnimationCurve.EASE_OUT_CUBIC,
            )
            self._nav_recoil.animate_offset = None if direct_follow else ft.Animation(
                # easeInCubic ends at nonzero velocity: an 8px correction
                # used to stop abruptly. A slightly longer zero-speed tail
                # retains the small bounded bounce without that final jerk.
                450 if soft_recoil else duration,
                ft.AnimationCurve.EASE_IN_OUT_CUBIC if soft_recoil else ft.AnimationCurve.EASE_OUT_CUBIC,
            )
            self._nav_selector.offset = ft.Offset((target - recoil) / width, 0)
            self._nav_recoil.offset = ft.Offset(recoil / width, 0)
        self._nav_selector.width = width
        self._nav_recoil.width = width
        self._nav_selector.animate_scale = None if direct_follow else ft.Animation(
            110 if self._nav_pressed else 330,
            ft.AnimationCurve.EASE_OUT_CUBIC if self._nav_pressed or self.modern_ui else ft.AnimationCurve.EASE_OUT_BACK,
        )
        self._nav_selector.scale = ft.Scale(
            scale_x=pressed_scale if self._nav_pressed else 1.0,
            scale_y=0.92 if self._nav_pressed else 1.0,
        )
        if self.ui_version == "legacy":
            # The press tint travels with the same rounded surface as the selector.
            opacity = (0.12 if self.dark else 0.085) + (0.05 if self._nav_pressed else 0.0)
            self._nav_recoil.bgcolor = _with_opacity(opacity, self.palette.accent)
        for index, tab in enumerate(self._nav_tabs):
            surface, inactive, active = self._nav_visuals[tab]
            strength = max(0.0, 1.0 - abs(self._nav_position - index))
            # The indicator, icon blend and scale must describe the same
            # finger position; repeatedly retargeting 110ms icon tweens leaves
            # the modern labels visibly behind the immediate indicator.
            blend = None if direct_follow else ft.Animation(110 if follow else 220, ft.AnimationCurve.EASE_OUT_CUBIC)
            inactive.animate_opacity = active.animate_opacity = blend
            inactive.opacity, active.opacity = 1.0 - strength, strength
            surface.animate_scale = blend
            surface.scale = 0.96 + 0.04 * strength
            self._nav_semantics[tab].selected = tab == self.active_tab

    def _navigation_animation_end(self, event: Any) -> None:
        # Ignore a completion notification queued by an older dock instance.
        pass

    def _update_navigation(self) -> None:
        try:
            self._nav_track.update()
        except Exception:
            pass

    def _navigation_resized(self, event: Any) -> None:
        if self._nav_selector is None or self.effective_navigation_style != "dock":
            return
        width = float(getattr(event, "width", 0) or 0)
        if width > 0 and abs(width - self._nav_track_width) > 0.5:
            self._nav_track_width = width
            self._paint_navigation(self._nav_position, snap=True)
            self._nav_selector.animate_scale = ft.Animation(0, ft.AnimationCurve.LINEAR)
            self._update_navigation()

    def _navigation_touch_x(self, event: Any) -> float:
        local = getattr(event, "local_position", None)
        return float(local.x) if local is not None else (self._nav_position + 0.5) * self._nav_track_width / 3

    def _navigation_press(self, event: Any) -> None:
        if self._nav_selector is None or self._secondary_stack or self._stopped:
            return
        self._nav_gesture_token += 1
        self._nav_pressed = True
        slot = self._nav_track_width / 3
        x = self._navigation_touch_x(event)
        index = max(0, min(2, int(x // slot)))
        self._nav_grab_offset = x / slot - 0.5 - index
        self._paint_navigation(float(index))
        self._update_navigation()

    async def _navigation_tap(self, event: Any) -> None:
        if self._nav_selector is None or self._nav_dragging:
            return
        index = max(0, min(2, int(self._navigation_touch_x(event) // (self._nav_track_width / 3))))
        await self._commit_navigation(self._nav_tabs[index])

    def _navigation_drag_start(self, event: Any) -> None:
        if self._nav_selector is None or self._secondary_stack or self._stopped:
            return
        if not self._nav_pressed:
            self._navigation_press(event)
        self._nav_dragging = True
        self._navigation_drag_update(event)

    def _navigation_drag_update(self, event: Any) -> None:
        if not self._nav_dragging:
            return
        position = self._navigation_touch_x(event) / (self._nav_track_width / 3) - 0.5 - self._nav_grab_offset
        if self.modern_ui and self._nav_following and abs(max(0.0, min(2.0, position)) - self._nav_position) <= 0.0001:
            # Repeated samples at the same position (including beyond either
            # bound) cannot change the drag preview or its final selection.
            return
        self._paint_navigation(position, follow=True)
        # One subtree patch keeps the transform and icon blend in the same
        # client update; updating each layer separately emits multiple patches.
        self._update_navigation()

    async def _navigation_drag_end(self, _: Any = None) -> None:
        if self._nav_dragging:
            index = max(0, min(2, int(math.floor(self._nav_position + 0.5))))
            await self._commit_navigation(self._nav_tabs[index])

    async def _navigation_tap_cancel(self, _: Any = None) -> None:
        token = self._nav_gesture_token
        # tap_cancel 也会在横向拖动赢得手势竞争时触发，不能把拖动中的遮罩拉回。
        await asyncio.sleep(0.025)
        if token == self._nav_gesture_token and not self._nav_dragging:
            self._cancel_navigation_gesture()

    def _navigation_drag_cancel(self, _: Any = None) -> None:
        if self._nav_dragging:
            self._cancel_navigation_gesture()

    def _cancel_navigation_gesture(self) -> None:
        if self.liquid_ui:
            self._nav_dragging = self._nav_pressed = False
            self._set_navigation_selection(self.active_tab)
            self.page.update()
            return
        if self._nav_selector is None or self.effective_navigation_style != "dock":
            return
        self._nav_gesture_token += 1
        self._nav_dragging = self._nav_pressed = False
        self._paint_navigation(float(self._nav_tabs.index(self.active_tab)))
        self._update_navigation()

    async def _commit_navigation(self, tab: str) -> None:
        # 把手势选择提交为页面导航；动画中间状态不能提前成为业务活动页。
        if self._nav_selector is None or self.effective_navigation_style != "dock":
            return
        self._nav_gesture_token += 1
        self._nav_dragging = self._nav_pressed = False
        if self._secondary_stack or self._stopped:
            self._cancel_navigation_gesture()
            return
        self._paint_navigation(float(self._nav_tabs.index(tab)))
        self._update_navigation()
        await self.navigate_primary(tab)

    def _build_orb_navigation(self) -> ft.Container:
        """底栏常驻；手势反馈不使用 Material 墨水层。"""
        p = self.palette
        self._nav_visuals = {}
        self._nav_palette_key = (self.dark, p.accent, self.effective_navigation_style, self.ui_version)

        def nav_item(tab: str, label: str, icon: Any) -> ft.Container:
            active = self.active_tab == tab
            icon_control = self._ui_components.icon(icon, size=25, color=p.accent if active else p.subtext)
            label_control = ft.Text(
                label, size=12, weight=ft.FontWeight.W_600,
                color=p.accent if active else p.subtext,
                animate_opacity=ft.Animation(260, ft.AnimationCurve.EASE_OUT_CUBIC),
            )
            highlight = ft.Container(
                width=62, height=34, border_radius=17, alignment=ft.Alignment.CENTER,
                bgcolor=_with_opacity(0.13 if active else 0.0, p.accent),
                animate=ft.Animation(360, ft.AnimationCurve.EASE_OUT_CUBIC),
                content=icon_control,
            )
            surface = ft.Container(
                expand=True, height=66, alignment=ft.Alignment.CENTER,
                content=ft.Column(
                    tight=True, spacing=3,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[highlight, label_control],
                ),
            )
            self._nav_visuals[tab] = (highlight, icon_control, label_control)
            return self._press_feedback(
                surface, lambda _, target=tab: self.navigate_primary(target), source=False,
            )

        selected = self.active_tab == "search"
        # 大于圆形裁切区域的整面色场，旋转时也不会露出未填色的边角。
        # 两层以不同速度流动，外壳、阴影、图标保持静止，不做液态玻璃折射。
        self._orb_flow = ft.Container(
            left=-36, top=-36, width=144, height=144, rotate=0.0,
            animate_rotation=ft.Animation(7400, ft.AnimationCurve.LINEAR),
            on_animation_end=self._continue_orb_flow,
            gradient=ft.SweepGradient(
                center=ft.Alignment(0.20, 0.24),
                colors=["#36BADB", "#5A78E8", "#9562E0", "#E68DB8",
                        "#E7BC89", "#65D3BD", "#36BADB"],
                stops=[0.0, 0.17, 0.34, 0.51, 0.67, 0.83, 1.0],
            ),
        )
        self._orb_drift = ft.Container(
            left=-36, top=-36, width=144, height=144, rotate=0.65,
            animate_rotation=ft.Animation(9800, ft.AnimationCurve.LINEAR),
            on_animation_end=self._continue_orb_flow,
            gradient=ft.RadialGradient(
                center=ft.Alignment(-0.42, 0.30), radius=0.90,
                colors=[_with_opacity(0.50, "#AAF3E8"),
                        _with_opacity(0.25, "#D5B4F8"),
                        _with_opacity(0, "#D5B4F8")],
                stops=[0.0, 0.44, 1.0],
            ),
        )
        self._orb_vivid = ft.Container(
            left=0, right=0, top=0, bottom=0,
            opacity=1.0 if selected else 0.0,
            animate_opacity=ft.Animation(560, ft.AnimationCurve.EASE_OUT_CUBIC),
            content=ft.Stack(
                expand=True, clip_behavior=ft.ClipBehavior.NONE,
                controls=[self._orb_flow, self._orb_drift],
            ),
        )
        self._orb_band = ft.Container(
            left=-22, top=39, width=116, height=48, rotate=-0.48,
            border_radius=28,
            offset=ft.Offset(0.08, -0.56) if selected else ft.Offset(-0.13, 0.68),
            opacity=0.58 if selected else 0.0,
            animate_offset=ft.Animation(560, ft.AnimationCurve.EASE_OUT_CUBIC),
            animate_opacity=ft.Animation(560, ft.AnimationCurve.EASE_OUT_CUBIC),
            gradient=ft.LinearGradient(
                begin=ft.Alignment.CENTER_LEFT, end=ft.Alignment.CENTER_RIGHT,
                stops=[0, 0.23, 0.52, 0.78, 1],
                colors=[_with_opacity(0, "#72D9EB"), "#83DDEB", "#B4A3FF",
                        "#E4AFD4", _with_opacity(0, "#E4AFD4")],
            ),
        )
        self._orb_icon = self._ui_components.icon(
            ft.Icons.SEARCH_ROUNDED, size=28,
            color="#FFFFFF" if selected or self.dark else _mix_hex(p.accent, "#24354D", 0.5),
        )
        self._search_orb = ft.Container(
            width=72, height=72, border_radius=36,
            offset=ft.Offset(0, -0.12) if selected else ft.Offset(0, 0),
            scale=1.035 if selected else 1.0,
            animate_offset=ft.Animation(560, ft.AnimationCurve.EASE_OUT_BACK),
            animate_scale=ft.Animation(560, ft.AnimationCurve.EASE_OUT_BACK),
            animate=ft.Animation(560, ft.AnimationCurve.EASE_OUT_CUBIC),
            shadow=[
                ft.BoxShadow(
                    color=_with_opacity(0.24 if selected else 0.12, p.accent),
                    blur_radius=24, spread_radius=-1, offset=ft.Offset(0, 9),
                ),
                ft.BoxShadow(
                    color=_with_opacity(0.22 if self.dark else 0.09, "#142238"),
                    blur_radius=12, spread_radius=-3, offset=ft.Offset(0, 5),
                ),
            ],
            # 阴影在裁切层外，磨砂和彩带在圆形裁切层内。
            content=ft.Container(
                width=72, height=72,
                border_radius=36, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                # 圆形外缘也属于色场，不用白色边框盖住彩光。
                gradient=ft.RadialGradient(
                    center=ft.Alignment(-0.45, -0.60), radius=1.4,
                    colors=(["#7A8DAF", "#4A5C7B", "#283951"] if self.dark
                            else ["#EDF4FB", "#C2D1E5", "#849ABD"]),
                    stops=[0.0, 0.58, 1.0],
                ),
                content=ft.Stack(
                    expand=True,
                    alignment=ft.Alignment.CENTER,
                    clip_behavior=ft.ClipBehavior.NONE,
                    controls=[
                        self._orb_vivid, self._orb_band,
                        ft.Container(
                            left=0, right=0, top=0, bottom=0,
                            # 轻磨砂仅柔化色场，不用强模糊洗白圆形边缘。
                            blur=ft.Blur(3, 3),
                            bgcolor=_with_opacity(0.06 if self.dark else 0.10, "#FFFFFF"),
                        ),
                        ft.Container(
                            left=0, right=0, top=0, bottom=0,
                            gradient=ft.LinearGradient(
                                begin=ft.Alignment.TOP_LEFT, end=ft.Alignment.BOTTOM_RIGHT,
                                colors=[_with_opacity(0.16, "#FFFFFF"),
                                        _with_opacity(0, "#FFFFFF"),
                                        _with_opacity(0.09, "#182B45")],
                                stops=[0, 0.55, 1],
                            ),
                        ),
                        self._orb_icon,
                    ],
                ),
            ),
        )
        self._orb_label = ft.Text(
            "搜索", size=12, weight=ft.FontWeight.W_600,
            color=p.accent if selected else p.subtext,
        )
        async def search_press(_: Any) -> None:
            await self.navigate_primary("search")

        # 绝对定位的入口使用单一点击层，不再套测量/手势外壳。
        orb_hit = ft.Container(
            width=102, height=98, top=5, alignment=ft.Alignment.TOP_CENTER,
            on_click=search_press, ink=False,
            content=ft.Column(
                tight=True, spacing=4,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[self._search_orb, self._orb_label],
            ),
        )
        # 与圆球同心并同步位移，始终留出约 9 像素的间隔。
        self._orb_notch = ft.Container(
            width=90, height=90, top=-4, border_radius=45,
            bgcolor=_with_opacity(0.30, p.card) if self._wallpaper_path() else p.bg,
            blur=ft.Blur(18, 18) if self._wallpaper_path() else None,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            offset=ft.Offset(0, -0.096) if selected else ft.Offset(0, 0),
            animate_offset=ft.Animation(560, ft.AnimationCurve.EASE_OUT_BACK),
        )
        bar_body = ft.Container(
            left=12, right=12, top=35, height=74, border_radius=26,
            shadow=ft.BoxShadow(
                color=_with_opacity(0.30 if self.dark else 0.10, "#122034"),
                blur_radius=26, spread_radius=-5, offset=ft.Offset(0, 7),
            ),
            content=ft.Container(
                border_radius=26, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                blur=ft.Blur(16, 16),
                bgcolor=_with_opacity((0.70 if self.dark else 0.62) if self._wallpaper_path()
                                      else (0.91 if self.dark else 0.86), p.card),
                border=ft.Border.all(0.7, _with_opacity(0.65, p.border)),
            ),
        )
        items = ft.Container(
            left=18, right=18, top=40, height=66,
            content=ft.Row(
                spacing=0,
                controls=[nav_item("chat", "聊天", ft.Icons.CHAT_BUBBLE_ROUNDED),
                          ft.Container(width=102),
                          nav_item("mine", "我的", ft.Icons.PERSON_OUTLINE_ROUNDED)],
            ),
        )
        self.page.run_task(self._start_orb_flow, self._orb_flow, self._orb_drift)
        return ft.Container(
            left=0, right=0, bottom=0, height=118,
            content=ft.Stack(
                alignment=ft.Alignment.TOP_CENTER, clip_behavior=ft.ClipBehavior.NONE,
                controls=[bar_body, self._orb_notch, items, orb_hit],
            ),
        )

    async def _start_orb_flow(self, flow: ft.Container, drift: ft.Container) -> None:
        # 首次绘制后只发送运动终点；每一帧均由 Flutter 在本地插值。
        await asyncio.sleep(0.06)
        if (self.effective_navigation_style != "orb" or self._stopped or not self.phone or self.active_tab != "search"
                or self._secondary_stack or flow is not getattr(self, "_orb_flow", None)):
            return
        flow.rotate = float(flow.rotate or 0.0) + math.tau
        drift.rotate = float(drift.rotate or 0.0) - math.tau
        flow.update()
        drift.update()

    def _continue_orb_flow(self, event: Any) -> None:
        control = event.control
        if self.effective_navigation_style != "orb" or self._stopped or not self.phone or self.active_tab != "search" or self._secondary_stack or not any(
            control is getattr(self, name, None) for name in ("_orb_flow", "_orb_drift")
        ):
            return
        # 角度持续累加，既不归零跳帧，也不重建圆球打断选中/取消动画。
        direction = 1 if control is self._orb_flow else -1
        control.rotate = float(control.rotate or 0.0) + direction * math.tau
        control.update()

    def _set_orb_navigation_selection(self, tab: str) -> None:
        for name, (highlight, icon, label) in self._nav_visuals.items():
            active = name == tab
            highlight.bgcolor = _with_opacity(0.13 if active else 0.0, self.palette.accent)
            icon.color = label.color = self.palette.accent if active else self.palette.subtext
        selected = tab == "search"
        self._search_orb.offset = ft.Offset(0, -0.12 if selected else 0)
        self._search_orb.scale = 1.035 if selected else 1.0
        self._orb_notch.offset = ft.Offset(0, -0.096 if selected else 0)
        self._orb_band.offset = ft.Offset(0.08, -0.56) if selected else ft.Offset(-0.13, 0.68)
        self._orb_band.opacity = 0.58 if selected else 0.0
        was_selected = self._orb_vivid.opacity > 0.0
        self._orb_vivid.opacity = 1.0 if selected else 0.0
        if selected and not was_selected:
            self.page.run_task(self._start_orb_flow, self._orb_flow, self._orb_drift)
        self._orb_icon.color = (
            "#FFFFFF" if selected or self.dark
            else _mix_hex(self.palette.accent, "#24354D", 0.5)
        )
        self._orb_label.color = self.palette.accent if selected else self.palette.subtext

    async def navigate_primary(self, tab: str) -> None:
        if self.oxygen_active:
            if not self._stopped and not self._secondary_stack:
                from jimi_oxygen import select_destination
                select_destination(self, tab)
            return
        if tab not in {"chat", "search", "mine"} or self._stopped or self._secondary_stack:
            return
        self._primary_request += 1
        request = self._primary_request
        if self.liquid_ui and self._navigation_transitioning and not self._uses_native_primary:
            # Finish the current matched pair before starting the latest choice;
            # a third transparent canvas must never overlap the moving pair.
            self._liquid_primary_target = tab
            return
        if tab == self.active_tab:
            # 再点当前标签：搜索页从结果回到公告与小功能首页。
            if tab == "search":
                self.restore_search_home()
            return
        if self.active_tab == "search" and self.aurora_active:
            # Hide cursor/glow immediately; a native keyboard acknowledgement
            # must not hold the navigation or selected-tab animation hostage.
            await self.dismiss_search_input(wait_for_focus=False)
        if request != self._primary_request or self._stopped or self._secondary_stack:
            return
        if self.active_tab == "search":
            # 离开搜索页时还原首页，回来时仍能看到公告与小功能，而不是停在旧结果。
            self.restore_search_home()
        self._last_press_source = None
        self.show_primary(tab, animate=True)

    def restore_search_home(self) -> bool:
        """把搜索结果覆盖层换回公告与小功能首页；没有可还原的页面时返回 False。"""
        host = self.search_result_host
        home = self._search_home_list
        if host is None or home is None:
            return False
        if (host.content is home and not self._normal_search_open
                and self._retained_search_result is None and not compose_design.has_search_results(self)):
            return False
        # 返回首页也算一次使旧查询失效的操作。既要清理待显示的结果，也要更新代次，
        # 否则目录下载慢时，用户刚看到公告和小功能，就可能又被上次的结果盖住。
        self._normal_search_open = False
        self._normal_search_pending = None
        self._retained_search_result = None
        self._normal_search_generation += 1
        if host.content is not home:
            host.content = home
            if host.parent is not None:
                host.update()
        compose_design.search_home(self)
        return True

    def _primary_view(self, tab: str) -> ft.Control:
        if tab == "search":
            view = self.build_search_page()
        elif tab == "mine":
            view = self.build_mine_page()
        else:
            view = self.build_chat_page()
        if not self.feature_enabled(tab):
            return ft.Container(expand=True)
        view.bgcolor = "#00000000" if self._wallpaper_path() or self.liquid_ui else self.palette.bg
        if self.liquid_ui:
            view = liquid_design.normalize_tree(self, view)
        elif self.modern_ui:
            modern_design.normalize_tree(self, view)
        elif self.millennium_ui:
            view = millennium_design.decorate_primary_view(self, view, tab)
            millennium_design.normalize_tree(self, view)
        if tab == "search" and self._functions_grid_ready and not compose_design.enabled(self):
            view = modern_design.FunctionsScene(expand=True, content=view)
        return view

    def _ensure_primary_scenes(self) -> bool:
        scoped_motion = self.liquid_ui and self._native_primary_motion_scope
        advanced = self.advanced_material_active
        native_primary = self._uses_native_primary
        scene_host = getattr(self, "_scene_host", None)
        if getattr(scene_host, "_c", "") == "JimiSceneStack":
            scene_host.advanced_material = advanced
            scene_host.platform_primary = False
        key = (self._cache_scope(), self.dark, self.palette.accent,
               self.effective_navigation_style, scoped_motion, advanced, native_primary,
               self._feature_flags.revision, self.ui_version)
        if self._primary_scene_key == key and self.screen_host.content is self._primary_stack:
            return False
        self._navigation_generation += 1
        self._primary_scene_key = key
        self._primary_panes = {
            tab: ft.Container(
                expand=True, opacity=1.0 if self.liquid_ui else 0.0, offset=ft.Offset(0 if native_primary else 2, 0),
                animate_opacity=ft.Animation(0 if self.liquid_ui else 330, ft.AnimationCurve.EASE_OUT_QUART),
                animate_offset=ft.Animation(330, ft.AnimationCurve.EASE_OUT_QUART),
                content=ft.Semantics(hidden=True),
            ) for tab in ("chat", "search", "mine")
        }
        self._primary_parked = set(self._primary_panes)
        self._primary_motion_scopes = {
            tab: liquid_design.primary_motion_scope(expand=True, content=pane, moving=False)
            for tab, pane in self._primary_panes.items()
        } if scoped_motion else {}
        self._primary_blocker = ft.Container(
            left=0, top=0, right=0, bottom=0, visible=False,
            bgcolor="#00000000", on_click=lambda _: None,
        )
        # Fixed child order and wrapper identities keep Flutter scroll/focus
        # state mounted. Never toggle IgnorePointer around a retained page.
        self._primary_stack = ft.Stack(
            expand=True, fit=ft.StackFit.EXPAND, clip_behavior=ft.ClipBehavior.HARD_EDGE,
            controls=[*(self._primary_motion_scopes or self._primary_panes).values(),
                      self._primary_blocker],
        )
        if native_primary:
            for pane in self._primary_panes.values():
                pane.animate_offset = pane.animate_opacity = None
            self._primary_stack = liquid_design.primary_pages(
                expand=True,
                controls=list((self._primary_motion_scopes or self._primary_panes).values()),
                selected_index=("chat", "search", "mine").index(self.active_tab),
                advanced_material=advanced, animate=False,
                on_settled=self._advanced_primary_settled,
            )
        self.screen_host.content = self._primary_stack
        self._primary_current = None
        self._primary_mine_key = None
        return True

    def _advanced_primary_settled(self, event: Any) -> None:
        """Ignore stale completions; native physics owns the whole transition."""
        if (not self._uses_native_primary or self._stopped
                or getattr(event, "control", None) is not self._primary_stack
                or getattr(event, "index", -1) != ("chat", "search", "mine").index(self.active_tab)):
            return
        self._navigation_transitioning = False
        self._flush_primary_content()
        self._performance.schedule()

    def _flush_primary_content(self) -> None:
        """Apply a coalesced list change after motion, never postpone its data."""
        if self._stopped or self._secondary_stack or self._navigation_transitioning:
            return
        pending = self._retained_search_result
        if pending is not None and self.active_tab == "search":
            self._retained_search_result = None
            generation, scope, host, query, results, error = pending
            if self._normal_search_current(generation, scope, host):
                if error is None:
                    self.render_normal_search_results(query, results)
                else:
                    host.content = self._normal_search_error_content(query, error)
                    host.update()
        if (getattr(self, "_contacts_render_pending", False)
                and self.active_tab == "chat" and self.active_chat is None
                and not self._secondary_stack and not self._stopped):
            self._contacts_render_pending = False
            self.render_contact_list(update=True)

    def _set_primary_motion(
        self, old: ft.Container | None, wrapper: ft.Container | None, moving: bool,
    ) -> None:
        if not self.liquid_ui:
            return
        for tab, pane in self._primary_panes.items():
            active = bool(moving and (pane is old or pane is wrapper))
            scope = self._primary_motion_scopes.get(tab)
            if scope is not None:
                # Three fixed flags instead of discovering/patching every
                # glass leaf on each tap. Flutter keeps lenses screen-anchored.
                scope.moving = active
            else:
                # Older installed clients must not receive an unknown control.
                liquid_design.track_motion(pane, active)

    def show_primary(self, tab: str, animate: bool = True) -> None:
        # 统一主页面切换、缓存面板与原生表现；保留搜索上下文并清理离开页面的短期交互状态。
        self._last_exit_back_at = None
        if self._full_account_ban or self._policy_pending():
            return
        # 这里先分模式，再选渲染器。Oxygen 的五个目标由 jimi_oxygen.show 统一处理；
        # 下面的 Compose 分支和三页场景属于 Hydrogen。只优化这里的三页动画不会改变五页底栏。
        if self.oxygen_active:
            from jimi_oxygen import show
            show(self, tab, animate=animate)
            return
        if self.active_tab not in {"chat", "search", "mine"}:
            self.active_tab = "chat"
        if tab not in {"chat", "search", "mine"}:
            tab = "chat"
        self._sync_search_ai_focus(tab=tab)
        if compose_design.enabled(self):
            # The native path returns before the Flutter page sync below.
            # Refresh its full-size shell before showing the platform view.
            self._sync_global_wallpaper(sync_compose=False)
        if compose_design.show_primary(self, tab, APP_VERSION):
            return
        reset = self._ensure_primary_scenes()
        previous = self.active_tab
        old = self._primary_current
        self._navigation_generation += 1
        generation = self._navigation_generation
        self.active_tab = tab
        if tab != "chat":
            self.chat_epoch += 1
        wrapper = self._primary_panes[tab]
        mine_key = (self.phone, self.session.get("nickname"), self.session.get("avatar"))
        rebuild = wrapper.content.content is None
        rebuild |= tab == "mine" and self._primary_mine_key != mine_key
        # Keep every style's input/results mounted. Theme/identity changes
        # already invalidate the scene key; tab taps are not data changes.
        if rebuild:
            wrapper.content.content = self._primary_view(tab)
            if tab == "mine":
                self._primary_mine_key = mine_key
        elif tab == "chat" and self.feature_enabled("chat"):
            self.contacts_tabs.selected_index = 0 if self.contact_mode == "friends" else 1
            if self.liquid_ui and self._uses_native_primary and animate and previous != tab:
                self._contacts_render_pending = True
            else:
                self.render_contact_list()
                self._contacts_render_pending = False
        if self._uses_native_primary:
            # The native track can cross an intermediate tab on a long jump.
            # Prepare only missing traversed panes before sending the target;
            # a first quick tap must not sweep an empty, not-yet-warmed page.
            tabs = ("chat", "search", "mine")
            start, end = sorted((tabs.index(previous), tabs.index(tab)))
            if animate and not self._native_direct_primary_motion:
                for transit in tabs[start:end + 1]:
                    pane = self._primary_panes[transit]
                    if pane.content.content is None:
                        pane.content.content = self._primary_view(transit)
                        if transit == "mine":
                            self._primary_mine_key = mine_key
            self._primary_current = wrapper
            self._primary_parked.discard(tab)
            self._liquid_primary_target = None
            self._primary_stack.animate = bool(animate and not reset and old is not None)
            self._primary_stack.selected_index = ("chat", "search", "mine").index(tab)
            self._navigation_transitioning = bool(self._primary_stack.animate and previous != tab)
            for name, pane in self._primary_panes.items():
                pane.content.hidden = name != tab
            self._sync_global_wallpaper()
            if getattr(self, "_nav_palette_key", None) != (self.dark, self.palette.accent, self.effective_navigation_style, self.ui_version):
                self.bottom_nav = self.build_bottom_navigation()
                self.root_stack.controls[1] = self.bottom_nav
            self._set_navigation_selection(tab)
            self.bottom_nav.visible = True
            self.page.update()
            self._flush_primary_content()
            if tab == "chat":
                self.page.run_task(self.refresh_contacts, False)
            self._performance.schedule()
            return
        direction = 1 if ("chat", "search", "mine").index(tab) >= ("chat", "search", "mine").index(previous) else -1
        animate = animate and not reset and old is not None and old is not wrapper
        if animate and tab in self._primary_parked:
            wrapper.animate_offset = ft.Animation(0, ft.AnimationCurve.LINEAR)
            # Glass pages cannot cross-fade without losing their live backdrop.
            # A matched full-width slide keeps the two canvases non-overlapping.
            wrapper.offset = ft.Offset((1.0 if self.liquid_ui else 0.045) * direction, 0)
            wrapper.opacity = 1.0 if self.liquid_ui else 0.0
        self._set_primary_motion(old, wrapper, animate)
        self._primary_parked.discard(tab)
        self._primary_current = wrapper
        self._primary_blocker.visible = animate
        self._navigation_transitioning = animate
        for name, pane in self._primary_panes.items():
            pane.content.hidden = name != tab
            if not animate:
                pane.animate_offset = ft.Animation(0, ft.AnimationCurve.LINEAR)
                pane.animate_opacity = ft.Animation(0, ft.AnimationCurve.LINEAR)
                pane.offset = ft.Offset(0 if name == tab else 2, 0)
                pane.opacity = 1.0 if self.liquid_ui or name == tab else 0.0
                if name != tab:
                    self._primary_parked.add(name)
        self._sync_global_wallpaper()
        if getattr(self, "_nav_palette_key", None) != (self.dark, self.palette.accent, self.effective_navigation_style, self.ui_version):
            self.bottom_nav = self.build_bottom_navigation()
            self.root_stack.controls[1] = self.bottom_nav
        self._set_navigation_selection(tab)
        self.bottom_nav.visible = True
        self.page.update()
        self._flush_primary_content()
        if animate:
            self.page.run_task(self._animate_primary_in, wrapper, old, direction, generation)
        if tab == "chat":
            self.page.run_task(self.refresh_contacts, False)
        self._performance.schedule()

    async def _animate_primary_in(
        self, wrapper: ft.Container, old: ft.Container | None,
        direction: int, generation: int,
    ) -> None:
        await asyncio.sleep(0.018)
        if generation != self._navigation_generation or self._stopped:
            return
        for name, pane in self._primary_panes.items():
            if name in self._primary_parked:
                continue
            # Fractional opacity isolates backdrop filters in an intermediate
            # buffer, changing glass to frost until the final opaque frame.
            pane.animate_opacity = ft.Animation(0 if self.liquid_ui else 330, ft.AnimationCurve.EASE_OUT_QUART)
            pane.animate_offset = ft.Animation(330, ft.AnimationCurve.EASE_OUT_QUART)
            pane.opacity = 1.0 if self.liquid_ui or pane is wrapper else 0.0
            pane.offset = ft.Offset(0 if pane is wrapper else
                                   (-1.0 if self.liquid_ui else -0.026) * direction, 0)
        self.screen_host.update()
        await asyncio.sleep(0.35)
        if generation != self._navigation_generation or self._stopped:
            return
        for name, pane in self._primary_panes.items():
            if pane is not wrapper:
                pane.animate_offset = ft.Animation(0, ft.AnimationCurve.LINEAR)
                pane.offset = ft.Offset(2, 0)
                self._primary_parked.add(name)
        self._primary_blocker.visible = False
        self._navigation_transitioning = False
        self._set_primary_motion(None, None, False)
        self.screen_host.update()
        self._flush_primary_content()

        queued = getattr(self, "_liquid_primary_target", None)
        self._liquid_primary_target = None
        if self.liquid_ui and queued and queued != self.active_tab and not self._secondary_stack:
            self.page.run_task(self.navigate_primary, queued)
        self._performance.schedule()

    def _clear_secondary_views(self, *, update: bool = True) -> None:
        # 释放二级控件、弹层和转场引用，确保旧聊天或浏览器不继续持有页面所有权。
        self._chat_composer.detach()
        feed = getattr(self, "_oxygen_feed", None)
        if feed is not None:
            feed.saved = feed.remove_saved = None
        bridge = getattr(self, "_ai_composer", None)
        if bridge is not None:
            bridge.detach()
        self.page.run_task(self._chat_media.stop)
        browser_design.detach(self)
        ui_picker.dispose_active_picker(self, update=False)
        for entry in self._secondary_stack:
            self._restore_secondary_source(entry)
            entry["closing"] = True
            entry["ready"].set()
            if entry.get("native_done") is not None:
                entry["native_done"].set()
        if hasattr(self, "_scene_host"):
            self._scene_host.controls = [self._root_scene]
        self._secondary_stack.clear()
        self._secondary_closing = False
        self._floating_shortcuts.reposition()
        self._background_messages.schedule()
        if update:
            self.page.update()

    def _after_secondary_pop(self, entry: dict[str, Any] | None) -> None:
        # 新增二级页时同时补齐这里的释放逻辑；只从栈中删除控件不会停止录音、浏览器或迟到回调。
        # 按页面 kind 收尾对应业务 UI；返回路径与主动清空路径都应执行相同生命周期清理。
        compose_design.sync(self)
        if not entry:
            return
        kind = str(entry.get("kind") or "")
        if self.active_tab == "home" and (not self._secondary_stack or self._secondary_stack[-1].get("resume_anime_covers")):
            feed = getattr(self, "_oxygen_feed", None)
            if feed is not None:
                feed.resume_inline()
        if kind == "favorites" and not any(row.get("kind") == kind for row in self._secondary_stack):
            feed = getattr(self, "_oxygen_feed", None)
            if feed is not None:
                feed.saved = feed.remove_saved = None
        if kind == "search_preferences":
            self._search_preferences_ai_refresh = None
        if kind == "functions":
            self._functions.closed()
        elif kind == "web_search":
            browser_design.detach(self)
        elif kind == "chat":
            self.page.run_task(self._chat_media.stop)
            loading = self._chat_cache_loading
            if self.active_chat is not None:
                self._performance.remember_chat(self._cache_scope(), self._chat_cache_key(self.active_chat), {
                    "messages": self.chat_messages, "next_index": self.chat_next_index,
                    "_partial": loading is not None,
                    "_history_count": max(len(self.chat_messages), getattr(self, "_chat_record_offset", 0)
                                          + len(self.chat_messages)),
                })
            if loading is not None:
                loading["host"] = None
                self._chat_cache_loading = None
            self.chat_epoch += 1
            self.active_chat = None
            self.chat_messages = []
            self._chat_bubble_cache = {}
            self.chat_next_index = 0
            self.chat_list = None
            self.chat_input = None
            self._chat_composer.detach()
            self.page.run_task(self.refresh_contacts, True)
        elif kind == "ai":
            self.ai_request_generation += 1
            self.stop_thinking_strip_animation()
            bridge = getattr(self, "_ai_composer", None)
            if bridge is not None:
                bridge.detach()
        self._sync_chat_input_focus()
        if self._favorites_dirty and self._secondary_stack and self._secondary_stack[-1].get("kind") == "favorites":
            self.open_favorites_page(replace=True)
        if not self._secondary_stack and getattr(self, "_edition_menu_refresh_pending", False):
            self._edition_menu_refresh_pending = False
            if self.active_tab == "mine" and self.phone and self._startup_access_ready and not self._stopped:
                self.show_primary("mine", animate=False)

    def _sync_chat_input_focus(self, next_kind: str | None = None) -> None:
        """Covered composers keep their draft, but cannot summon the keyboard."""
        self._floating_shortcuts.reposition(next_kind, update=True)
        self._background_messages.schedule(next_kind=next_kind)
        self._sync_search_ai_focus(next_kind)
        field = self.chat_input
        if field is None:
            return
        top = self._secondary_stack[-1] if self._secondary_stack else None
        exposed = next_kind == "chat" if next_kind is not None else bool(
            top and top.get("kind") == "chat" and not top.get("closing"))
        field.can_request_focus = exposed
        self._chat_composer.set_active(exposed)

    def _sync_search_ai_focus(self, next_kind=None, *, tab=None):
        top = self._secondary_stack[-1] if self._secondary_stack else None
        kind = next_kind if next_kind is not None else (top.get("kind") if top and not top.get("closing") else "")
        search = getattr(self, "_search_composer", None)
        ai = getattr(self, "_ai_composer", None)
        oxygen = getattr(self, "_oxygen_search", None)
        visible = (not self._stopped and self._background_messages.visible
                   and self._functions._active is None)
        if search is not None:
            search.set_active(not kind and not self._secondary_stack and visible
                              and (tab or self.active_tab) == "search"
                              and (not self.oxygen_active or oxygen is None or oxygen.pane == 2))
        if ai is not None:
            ai.set_active(kind == "ai" and visible and ai.field is not None and not ai.field.disabled)
        if oxygen is not None:
            assistant_exposed = visible and not kind and (tab or self.active_tab) == "search" and oxygen.pane == 1
            if not assistant_exposed:
                oxygen.speech.reset()
            oxygen.composer.set_active(assistant_exposed and oxygen.can_type())

    # 真正的出栈点。go_back 可以先启动不同风格的离场动画，动画结束再调用此处。
    # 给二级页增加离场清理时，一并检查 _after_secondary_pop 和批量关闭页面的调用者。
    def _pop_secondary_now(self) -> bool:
        if not self._secondary_stack:
            return False
        entry = self._secondary_stack.pop()
        self._restore_secondary_source(entry)
        entry["closing"] = True
        entry["ready"].set()
        if entry.get("native_done") is not None:
            entry["native_done"].set()
        self._scene_host.controls.remove(entry["wrapper"])
        self._secondary_closing = False
        if (self._secondary_stack and not self._secondary_stack[-1]["ready"].is_set()
                and not self._secondary_stack[-1].get("native_frame")):
            # 在父页面展开途中进入更深一层时，恢复父页面的弹性布局。
            parent = self._secondary_stack[-1]
            self._settle_secondary_canvas(parent)
            parent["surface"].left = parent["surface"].top = 0
            parent["surface"].right = parent["surface"].bottom = 0
            parent["surface"].border_radius = 0
            if parent["kind"] != "image":
                parent["surface"].scale = ft.Scale(scale=1.0, alignment=ft.Alignment.CENTER)
            if parent["kind"] == "chat":
                self._settle_chat_transition(parent)
            parent["ready"].set()
        self._after_secondary_pop(entry)
        self._flush_primary_content()
        if entry["kind"] == "image":
            # Only remove the photo overlay. Do not diff the whole page and
            # its retained conversation at the end of this animation.
            self._scene_host.update()
        elif entry["kind"] == "chat" or entry.get("native_frame"):
            self._update_transition_layer(self._scene_host)
        else:
            self.page.update()
        if not self._secondary_stack and self.effective_navigation_style == "orb":
            self.page.run_task(self._start_orb_flow, self._orb_flow, self._orb_drift)
        self._performance.schedule()
        return True

    def _handle_system_view_pop(self, event: Any = None) -> None:
        if self._ban_appeals.handle_pop(str(getattr(event, "route", ""))):
            return
        if self._oxygen_page_back():
            return
        if not self._secondary_stack and self.active_tab == "search" and self.aurora_active:
            self.page.run_task(self.dismiss_search_input)
        else:
            self.go_back()

    async def _confirm_secondary_pop(self, event: Any) -> None:
        # 系统返回与屏幕返回按钮使用相同的收回轨迹，只处理一次 pop。
        await event.control.confirm_pop(False)
        self.go_back()

    def go_back(self, _: Any = None) -> None:
        # 先让专属组件处理返回，再关闭当前二级页；关闭动画期间避免重复出栈。
        if ui_picker.dismiss_active_picker(self):
            return
        if self._ui_switch_pending:
            return
        if self._full_account_ban:
            return
        if browser_design.intercept_back(self):
            return
        if self._oxygen_page_back():
            return
        if self._secondary_stack and not self._secondary_closing:
            bridge = getattr(self, "_ai_composer", None)
            if bridge is not None:
                bridge.set_active(False)
            self._last_press_source = None
            self._secondary_closing = True
            if self._secondary_stack:
                self._secondary_stack[-1]["closing"] = True
                if self.liquid_ui and not self._secondary_stack[-1].get("native_frame"):
                    liquid_design.track_motion(self._secondary_stack[-1]["wrapper"], True)
            entry = self._secondary_stack[-1]
            if entry.get("kind") == "chat":
                self._chat_composer.set_active(False)
            if entry.get("native_frame"):
                # Claim the close before its queued coroutine can yield to an
                # old native acknowledgement from an earlier close/reopen.
                self._set_secondary_motion_target(entry, False)
            if self.advanced_material_active and entry.get("native_frame"):
                generation = int(entry.get("close_generation", 0)) + 1
                entry["close_generation"] = generation
                self.page.run_task(self._animate_advanced_secondary_out, entry, generation)
            else:
                self.page.run_task(self._animate_secondary_out, entry)
            return
        if not self._secondary_stack and self.active_tab == "search" and self.restore_search_home():
            # 搜索结果层不是二级页面，但返回键应当先回到公告与小功能首页。
            return

    async def _animate_advanced_secondary_out(self, entry: dict[str, Any], generation: int) -> None:
        """A queued return cannot override a newer open of the same route."""
        if (not self._secondary_stack or self._secondary_stack[-1] is not entry
                or entry.get("close_generation") != generation or not entry["closing"]):
            return
        done = entry["native_done"]
        self._set_secondary_motion_target(entry, False)
        self._update_transition_layer(entry["surface"])
        try:
            await done.wait()
        finally:
            if entry.get("close_generation") == generation:
                self._finish_secondary_close(entry)

    def _reopen_advanced_secondary(self, kind: str) -> bool:
        """Retarget an existing singleton before its caller builds new controls."""
        if (kind not in {"account", "appearance", "history", "favorites", "policies"}
                or not self.advanced_material_active or not self._secondary_closing
                or not self._secondary_stack or self._full_account_ban
                or (self._policy_pending() and kind != "policies")):
            return False
        entry = self._secondary_stack[-1]
        if not entry.get("native_frame") or entry.get("kind") != kind:
            return False
        entry["close_generation"] = int(entry.get("close_generation", 0)) + 1
        entry["closing"] = False
        entry["native_done"].set()
        entry["native_done"] = asyncio.Event()
        entry["ready"].clear()
        self._set_secondary_motion_target(entry, True)
        self._secondary_closing = False
        self._last_press_source = None
        self._update_transition_layer(entry["surface"])
        return True

    @staticmethod
    def _set_secondary_motion_target(entry: dict[str, Any], opened: bool) -> None:
        surface = entry["surface"]
        if surface.opened != opened:
            entry["motion_epoch"] = int(entry.get("motion_epoch", 0)) + 1
            surface.motion_epoch = entry["motion_epoch"]
            surface.opened = opened

    def _restore_secondary_source(self, entry: dict[str, Any]) -> None:
        # 转场结束或取消时恢复来源控件，避免头像/卡片在列表中永久隐藏。
        state = entry.pop("source_fade", None)
        if state:
            control, opacity, animation = state
            control.opacity = opacity
            control.animate_opacity = animation

    def _finish_secondary_close(self, entry: dict[str, Any]) -> None:
        self._restore_secondary_source(entry)
        entry.pop("exit_started", None)
        # A late waiter from an already removed route cannot unlock a newer
        # route's return and allow a second animation to start on that page.
        if not self._secondary_stack or self._secondary_stack[-1] is entry:
            self._secondary_closing = False

    def _update_transition_layer(self, control: ft.Control) -> None:
        # Diff only the moving layer, not unrelated contacts, navigation or photos.
        try:
            control.update()
        except (AssertionError, RuntimeError):
            # Also supports the initial mount and the offline preview/test page.
            self.page.update()

    def _chat_return_bounds(self, entry: dict[str, Any]) -> tuple[float, float, float, float]:
        width, height = float(self.page.width or 390), float(self.page.height or 844)
        old_width, old_height = entry["photo_viewport"]
        left, top, right, bottom = entry["bounds"]
        if (width, height) == (old_width, old_height):
            return left, top, right, bottom
        # Keep the card's insets/height rather than shrinking its text on rotation.
        left = max(0.0, min(left, width - 1))
        right = max(0.0, min(right, width - left - 1))
        card_height = max(1.0, min(old_height - top - bottom, height))
        top = max(0.0, min(top, height - card_height))
        return left, top, right, height - top - card_height

    def _settle_secondary_canvas(self, entry: dict[str, Any]) -> None:
        """恢复弹性视口，但不删除 Flutter 的尺寸约束/动画包装。"""
        if entry.get("native_frame"):
            return
        body = entry["body"]
        if self.liquid_ui:
            liquid_design.track_motion(entry["wrapper"], False)
        # 四边为 0 时父层提供有限的紧约束，inf 会被夹到实际可用尺寸。
        # 改成 None 则会移除内部 ConstrainedBox，重新挂载列表与输入控件。
        body.width = body.height = float("inf") if entry.get("miniature_entry") else None
        body.left = body.top = body.right = body.bottom = 0
        body.opacity = 1.0
        if entry["kind"] == "image":
            return
        body.animate_position = ft.Animation(0, ft.AnimationCurve.LINEAR)
        body.animate_opacity = ft.Animation(0, ft.AnimationCurve.LINEAR)
        body.scale = ft.Scale(scale=1.0, alignment=entry.get("content_anchor", entry["reveal_anchor"]))
        self._align_chat_wallpaper(entry, None, ft.Animation(0, ft.AnimationCurve.LINEAR))

    def _align_chat_wallpaper(self, entry: dict[str, Any], bounds: tuple | None,
                              motion: ft.Animation) -> None:
        """Keep the sole wallpaper in viewport coordinates behind a moving clip."""
        if entry.get("native_frame") or entry.get("chat_wallpaper") is None:
            return
        backdrop = entry["frame_backdrop"]
        backdrop.animate_position = motion
        if bounds is None:
            backdrop.width = backdrop.height = float("inf")
            backdrop.left = backdrop.top = backdrop.right = backdrop.bottom = 0
        else:
            backdrop.width, backdrop.height = float(self.page.width or 390), float(self.page.height or 844)
            backdrop.right = backdrop.bottom = None
            backdrop.left, backdrop.top = -bounds[0], -bounds[1]

    def _settle_chat_transition(self, entry: dict[str, Any]) -> None:
        """交接完成后保留正文的原生动画层，不重新挂载消息列表。"""
        self._settle_secondary_canvas(entry)
        landing = entry.get("chat_landing")
        if landing is not None:
            landing.offset = ft.Offset(2, 0)
            landing.content.animate_opacity = ft.Animation(0, ft.AnimationCurve.LINEAR)
            landing.content.opacity = 0.0
        entry["chat_content"] = "body"

    async def _animate_chat_out(self, entry: dict[str, Any]) -> None:
        # 聊天退出动画绑定原页面和 epoch；只在有效的转场阶段移动视觉副本。
        surface, body = entry["surface"], entry["body"]
        width, height = float(self.page.width or 390), float(self.page.height or 844)
        bounds = self._chat_return_bounds(entry)
        duration = 380
        motion = ft.Animation(duration, ft.AnimationCurve.EASE_IN_OUT_CUBIC)
        self._align_chat_wallpaper(entry, bounds, motion)
        landing = entry.get("chat_landing")
        source_only = entry.get("chat_content") == "source"

        def current() -> bool:
            return bool(self._secondary_stack) and self._secondary_stack[-1] is entry and not self._stopped

        # Position and its inverse share one native curve: the full-size canvas
        # stays in screen coordinates while the rounded frame closes around it.
        # Its contents never relayout into a narrow strip or enter diagonally.
        body.width, body.height = width, height
        body.right = body.bottom = None
        body.animate_position = motion
        body.left, body.top = -bounds[0], -bounds[1]
        body.animate_scale = motion
        body.scale = ft.Scale(scale=1.0, alignment=entry.get("content_anchor", entry["reveal_anchor"]))
        if landing is not None:
            preview = landing.content
            preview.width = width - bounds[0] - bounds[2]
            preview.height = height - bounds[1] - bounds[3]
            if source_only:
                # A quick back before the chat appears simply returns its card.
                body.animate_opacity = ft.Animation(0, ft.AnimationCurve.LINEAR)
                body.opacity = 0.0
                landing.offset = ft.Offset(0, 0)
                preview.animate_opacity = ft.Animation(96, ft.AnimationCurve.EASE_OUT_CUBIC)
                preview.opacity = 1.0
            else:
                body.animate_opacity = ft.Animation(80, ft.AnimationCurve.EASE_IN_QUAD)
                body.opacity = 0.0
                landing.offset = ft.Offset(2, 0)
                preview.animate_opacity = ft.Animation(0, ft.AnimationCurve.LINEAR)
                preview.opacity = 0.0
                preview.animate_scale = ft.Animation(204,
                    ft.AnimationCurve.EASE_OUT_CUBIC if self.modern_ui else ft.AnimationCurve.EASE_OUT_BACK)
                preview.scale = ft.Scale(scale=0.98)
        else:
            body.animate_opacity = ft.Animation(0, ft.AnimationCurve.LINEAR)
            body.opacity = 1.0
        surface.animate_position = surface.animate = motion
        surface.left, surface.top, surface.right, surface.bottom = bounds
        surface.border_radius = entry["radius"]
        # A chat's frame stays the same canvas colour throughout entry/exit.
        # Switching to the much lighter card paint here flashes the whole list.
        surface.bgcolor = self.palette.bg
        surface.opacity = 1.0
        entry["scrim"].animate_opacity = motion
        entry["scrim"].opacity = 0.0
        self._update_transition_layer(entry["wrapper"])
        if landing is not None and not source_only:
            # Chat text lives at the screen edges; waiting until the frame is
            # halfway shut clips all of it before the card preview can appear.
            await asyncio.sleep(0.096)
            if not current():
                return
            # Enforce exclusivity in this SAME client commit, even if a busy
            # device has not finished the preceding fade. No two text trees
            # ever crossfade over each other; the outer frame stays opaque.
            body.animate_opacity = ft.Animation(0, ft.AnimationCurve.LINEAR)
            body.opacity = 0.0
            # The chat text is hidden in this same commit before the bounded
            # source preview appears. Never cover the shrinking frame with a
            # full-size white card: the original list remains mounted below.
            landing.offset = ft.Offset(0, 0)
            preview.animate_opacity = ft.Animation(96, ft.AnimationCurve.EASE_OUT_CUBIC)
            preview.opacity = 1.0
            preview.scale = ft.Scale(scale=1.0)
            entry["chat_content"] = "source"
            self._update_transition_layer(entry["wrapper"])
            await asyncio.sleep((duration + 16) / 1000 - 0.096)
        else:
            await asyncio.sleep((duration + 16) / 1000)
        if current():
            self._pop_secondary_now()

    @staticmethod
    def _copy_transition_visual(value: Any) -> Any:
        """复制入口的展示树，不复用已挂载控件、事件或内部客户端标识。"""
        if isinstance(value, ft.BaseControl):
            copied = type(value)(**{
                item.name: MobileUI._copy_transition_visual(getattr(value, item.name))
                for item in fields(value)
                if item.init and not item.name.startswith(("_", "on_"))
                and item.name != "data"
            })
            # Transition thumbnails contain visuals only, not a second active
            # shader gesture controller competing with the real source card.
            if getattr(value, "_c", "") in {"JimiLiquidGlass", "JimiLiquidTabs", "JimiLiquidContacts"}:
                copied.transition_copy = True
                copied.track_transform = True
            return copied
        if isinstance(value, list):
            return [MobileUI._copy_transition_visual(item) for item in value]
        if isinstance(value, tuple):
            return tuple(MobileUI._copy_transition_visual(item) for item in value)
        if isinstance(value, dict):
            return {key: MobileUI._copy_transition_visual(item) for key, item in value.items()}
        return value

    async def _cancel_secondary_miniature(self, entry: dict[str, Any]) -> None:
        """未展开完就返回时，直接反向缩略轨迹，不切换到全尺寸裁切布局。"""
        surface, body = entry["surface"], entry["body"]
        width, height = body.width, body.height
        if not math.isfinite(width) or not math.isfinite(height):
            # 稳定提交与 ready 标记之间的极快返回也不能把 inf 带进位移。
            width, height = float(self.page.width or 390), float(self.page.height or 844)
            body.width, body.height = width, height
            body.right = body.bottom = None
        left, top, right, bottom = self._chat_return_bounds(entry)
        source_width = float(self.page.width or 390) - left - right
        source_height = float(self.page.height or 844) - top - bottom
        duration = 240
        motion = ft.Animation(duration, ft.AnimationCurve.EASE_OUT_CUBIC)
        self._align_chat_wallpaper(entry, (left, top, right, bottom), motion)
        landing = entry.get("chat_landing")
        if landing is None and entry.get("source_control") is not None:
            visual = self._copy_transition_visual(entry["source_control"])
            visual.scale = ft.Scale(scale=1.0)
            visual.animate_scale = visual.animate_opacity = None
            landing = ft.Container(
                left=0, top=0, right=0, bottom=0, alignment=ft.Alignment.CENTER,
                ignore_interactions=True,
                content=ft.Container(width=source_width, height=source_height,
                                     content=visual, opacity=0.0,
                                     animate_opacity=ft.Animation(96, ft.AnimationCurve.EASE_OUT_CUBIC)),
            )
            surface.content.controls.append(landing)
        if landing is not None:
            landing.content.width, landing.content.height = source_width, source_height
        body.animate_position = body.animate_scale = motion
        body.left, body.top = (source_width - width) / 2, (source_height - height) / 2
        body.scale = ft.Scale(scale=min(source_width / width, source_height / height),
                              alignment=ft.Alignment.CENTER)
        surface.animate_position = surface.animate = motion
        surface.left, surface.top, surface.right, surface.bottom = left, top, right, bottom
        surface.border_radius = entry["radius"]
        surface.scale = ft.Scale(scale=1.0, alignment=ft.Alignment.CENTER)
        entry["scrim"].animate_opacity = motion
        entry["scrim"].opacity = 0.0
        source_only = landing is not None and body.opacity == 0
        if landing is not None:
            body.animate_opacity = ft.Animation(0 if source_only else 80, ft.AnimationCurve.EASE_IN_QUAD)
            body.opacity = 0.0
            if source_only:
                landing.offset = ft.Offset(0, 0)
                landing.content.opacity = 1.0
                entry["chat_content"] = "source"
        self._update_transition_layer(entry["wrapper"])
        if landing is not None and not source_only:
            await asyncio.sleep(0.096)
            if not self._secondary_stack or self._secondary_stack[-1] is not entry or self._stopped:
                return
            # 先完全退休正文，再交还原卡片；快速取消同样不能叠两套文字。
            body.animate_opacity = ft.Animation(0, ft.AnimationCurve.LINEAR)
            landing.offset = ft.Offset(0, 0)
            landing.content.opacity = 1.0
            entry["chat_content"] = "source"
            self._update_transition_layer(entry["wrapper"])
        await asyncio.sleep((duration + 16) / 1000 - (0.096 if landing is not None and not source_only else 0))
        if self._secondary_stack and self._secondary_stack[-1] is entry and not self._stopped:
            self._pop_secondary_now()

    async def _animate_liquid_secondary_out(self, entry: dict[str, Any]) -> None:
        """Reverse the full-page miniature without a frosted/opacity buffer."""
        if entry.get("native_frame"):
            self._set_secondary_motion_target(entry, False)
            self._update_transition_layer(entry["surface"])
            await entry["native_done"].wait()
            return
        width, height = float(self.page.width or 390), float(self.page.height or 844)
        left, top, right, bottom = self._chat_return_bounds(entry)
        source_width, source_height = width - left - right, height - top - bottom
        motion = ft.Animation(380, ft.AnimationCurve.EASE_IN_OUT_CUBIC)
        self._align_chat_wallpaper(entry, (left, top, right, bottom), motion)
        surface, body = entry["surface"], entry["body"]
        body.width, body.height = width, height
        body.right = body.bottom = None
        body.animate_position = body.animate_scale = motion
        body.left, body.top = (source_width - width) / 2, (source_height - height) / 2
        body.scale = ft.Scale(scale=min(source_width / width, source_height / height),
                              alignment=ft.Alignment.CENTER)
        body.animate_opacity = ft.Animation(0, ft.AnimationCurve.LINEAR)
        body.opacity = 1.0
        # Keep the only live page visible until geometry reaches its source.
        # The source card is restored atomically by the existing pop path.
        landing = entry.get("chat_landing") or entry.get("landing")
        if landing is not None:
            landing.animate_opacity = ft.Animation(0, ft.AnimationCurve.LINEAR)
            landing.opacity = 0.0
        surface.animate_position = surface.animate = motion
        surface.left, surface.top, surface.right, surface.bottom = left, top, right, bottom
        surface.border_radius = entry["radius"]
        surface.bgcolor = self.palette.bg
        surface.scale = ft.Scale(scale=1.0, alignment=ft.Alignment.CENTER)
        surface.opacity = 1.0
        entry["frost"].opacity = 0.0
        entry["scrim"].animate_opacity = motion
        entry["scrim"].opacity = 0.0
        liquid_design.track_motion(entry["wrapper"], True)
        self._update_transition_layer(entry["wrapper"])
        await asyncio.sleep(0.396)
        if self._secondary_stack and self._secondary_stack[-1] is entry and not self._stopped:
            self._pop_secondary_now()

    async def _animate_secondary_out(self, entry: dict[str, Any] | None = None) -> None:
        # 以当前二级栈条目为生命周期边界，动画收尾前核对请求是否仍有效。
        if entry is None:
            if not self._secondary_stack:
                self._secondary_closing = False
                return
            entry = self._secondary_stack[-1]
        if (not self._secondary_stack or self._secondary_stack[-1] is not entry
                or entry.get("exit_started") or self._stopped):
            return
        entry["exit_started"] = True
        entry["closing"] = True
        if entry["kind"] == "image":
            try:
                await self._animate_photo_out(entry)
            finally:
                self._finish_secondary_close(entry)
            return
        if self.liquid_ui or entry.get("native_frame"):
            try:
                await self._animate_liquid_secondary_out(entry)
            finally:
                self._finish_secondary_close(entry)
            return
        if entry.get("miniature_entry") and not entry["ready"].is_set():
            try:
                await self._cancel_secondary_miniature(entry)
            finally:
                self._finish_secondary_close(entry)
            return
        if entry["kind"] == "chat":
            try:
                await self._animate_chat_out(entry)
            finally:
                self._finish_secondary_close(entry)
            return
        surface, body = entry["surface"], entry["body"]

        def current() -> bool:
            return bool(self._secondary_stack) and self._secondary_stack[-1] is entry

        try:
            width = float(self.page.width or 390)
            body.width = width
            body.height = float(self.page.height or 844)
            body.right = body.bottom = None
            # 快速返回时仍沿入场支点收敛，不能突然改为左上角支点。
            body.animate_scale = ft.Animation(420, ft.AnimationCurve.EASE_IN_OUT_CUBIC)
            body.scale = ft.Scale(scale=1.0, alignment=entry.get("content_anchor", entry.get("reveal_anchor", ft.Alignment.TOP_LEFT)))
            source = entry.get("source_control")
            landing = None
            if source is not None:
                # 原卡片始终保留；不透明外框内用独立展示副本完成内容交接。
                left, top, right, bottom = entry["bounds"]
                visual = self._copy_transition_visual(source)
                visual.scale = ft.Scale(scale=1.0)
                visual.animate_scale = None
                visual.animate_opacity = None
                if entry["kind"] == "chat":
                    # 聊天收回时，头像/文字依附正在收缩的面板中心移动。
                    # 不再反向抵消位移、提前固定在列表卡片的最终坐标。
                    landing = ft.Container(
                        left=0, top=0, right=0, bottom=0,
                        alignment=ft.Alignment.CENTER,
                        content=ft.Container(
                            width=width - left - right,
                            height=float(self.page.height or 844) - top - bottom,
                            content=visual,
                        ),
                        opacity=0.0, ignore_interactions=True,
                        animate_opacity=ft.Animation(420, ft.AnimationCurve.EASE_IN_QUART),
                    )
                else:
                    landing = ft.Container(
                        left=left - surface.left, top=top - surface.top,
                        width=width - left - right,
                        height=float(self.page.height or 844) - top - bottom,
                        content=visual, opacity=0.0, ignore_interactions=True,
                        animate_position=ft.Animation(420, ft.AnimationCurve.EASE_IN_OUT_CUBIC),
                        animate_opacity=ft.Animation(420, ft.AnimationCurve.EASE_IN_CUBIC),
                    )
                entry["landing"] = landing
                surface.content.controls.append(landing)
            # 全屏仍遮住入口时提交初态；下一帧的所有终态由客户端同时插值。
            if entry["kind"] == "image":
                entry["wrapper"].update()
            else:
                self.page.update()
            await asyncio.sleep(0.018)
            if not current():
                return

            duration = 420
            motion = ft.Animation(duration, ft.AnimationCurve.EASE_IN_OUT_CUBIC)
            outgoing = ft.Animation(duration, ft.AnimationCurve.EASE_IN_CUBIC)
            surface.animate_position = motion
            surface.animate = motion
            surface.left, surface.top, surface.right, surface.bottom = entry["bounds"]
            surface.border_radius = entry["radius"]
            surface.bgcolor = self.palette.card
            # 回缩外框全程不透明，清楚显示缩回入口的完整轨迹。
            surface.opacity = 1.0

            # 抵消外框的移动：正文保持屏幕坐标，只做裁切与渐隐。
            body.animate_position = motion
            body.left = -entry["bounds"][0]
            body.top = -entry["bounds"][1]
            body.animate_opacity = outgoing
            body.opacity = 0.0
            entry["frost"].animate_opacity = outgoing
            # A full-resolution photo already fades inside the shrinking
            # frame; an additional animated backdrop blur is expensive and
            # contributes no useful handoff to a source card here.
            entry["frost"].opacity = 0.0 if self.liquid_ui or entry["kind"] == "image" else 0.75
            entry["scrim"].animate_opacity = motion
            entry["scrim"].opacity = 0.0
            if landing is not None:
                # 聊天入口由父面板带回原位；其他二级入口沿用已有交接方式。
                landing.left = landing.top = 0
                landing.opacity = 1.0
            if entry["kind"] == "image":
                entry["wrapper"].update()
            else:
                self.page.update()

            # 到达原卡片后交还显示，避免停留在空白外框上。
            await asyncio.sleep((duration + 16) / 1000)
            if current():
                self._pop_secondary_now()
        finally:
            self._finish_secondary_close(entry)

    async def _animate_photo_out(self, entry: dict[str, Any]) -> None:
        def current() -> bool:
            return bool(self._secondary_stack) and self._secondary_stack[-1] is entry
        surface = entry["surface"]
        for control in entry.get("image_chrome", []):
            control.opacity = 0.0
            control.ignore_interactions = True
        entry["wrapper"].update()
        await asyncio.sleep(0.018)
        if not current():
            return
        # 照片本身跟随边界缩小，正文不做反向位移、透明化或模糊交接。
        width, height = float(self.page.width or 390), float(self.page.height or 844)
        original = entry.get("photo_viewport", (width, height))
        left, top, right, bottom = entry["bounds"]
        surface.left, surface.right = left * width / original[0], right * width / original[0]
        surface.top, surface.bottom = top * height / original[1], bottom * height / original[1]
        motion = ft.Animation(entry["reveal_ms"], ft.AnimationCurve.EASE_IN_OUT_CUBIC)
        surface.animate_position = surface.animate = motion
        surface.border_radius = entry["radius"]
        surface.bgcolor = "#000000"
        surface.opacity = entry["body"].opacity = 1.0
        entry["wrapper"].update()
        await asyncio.sleep((entry["reveal_ms"] + 16) / 1000)
        if current():
            self._pop_secondary_now()


    def return_to_primary(self, tab: str = "chat", *, animate: bool = False) -> None:
        self._chat_composer.detach()
        self.chat_epoch += 1
        self.active_chat = None
        self.chat_messages = []
        self.chat_next_index = 0
        self.pending_mentions.clear()
        self._clear_secondary_views(update=False)
        self.show_primary(tab, animate=animate)

    def _transition_source(self, origin: ft.Alignment, fullscreen: bool) -> tuple[Any, ...]:
        width, height = float(self.page.width or 390), float(self.page.height or 844)
        source = self._last_press_source
        self._last_press_source = None
        valid_source = source is not None and time.monotonic() - source["timestamp"] < 0.85
        if valid_source:
            sw = min(width, float(source["width"]))
            sh = min(height, float(source["height"]))
            left = max(0.0, min(width - sw, float(source["left"])))
            top = max(0.0, min(height - sh, float(source["top"])))
            radius = source["radius"]
        else:
            # 非卡片入口沿已有页面定义的入口方向展开。
            sw = width * (0.84 if fullscreen else 0.74)
            sh = height * 0.72 if fullscreen else 76.0
            left = max(0.0, min(width - sw, (origin.x + 1) * width / 2 - sw / 2))
            top = max(0.0, min(height - sh, (origin.y + 1) * height / 2 - sh / 2))
            radius = 22
        control = source.get("control") if valid_source else None
        return (left, top, width - left - sw, height - top - sh), radius, control

    @staticmethod
    def _hide_detail_scrollbars(root: ft.Control) -> None:
        """Keep touch scrolling and its callbacks, without painting a rail."""
        pending, seen = [root], set()
        while pending:
            control = pending.pop()
            if not isinstance(control, ft.BaseControl) or id(control) in seen:
                continue
            seen.add(id(control))
            if (isinstance(control, (ft.ListView, ft.GridView))
                    or isinstance(control, (ft.Column, ft.Row)) and control.scroll is not None):
                control.scroll = ft.ScrollMode.HIDDEN
            for field in fields(control):
                if (not field.init or field.name.startswith(("_", "on_"))
                        or field.name in {"data", "key", "ref"}):
                    continue
                value = getattr(control, field.name, None)
                if isinstance(value, ft.BaseControl):
                    pending.append(value)
                elif isinstance(value, (list, tuple)):
                    pending.extend(item for item in value if isinstance(item, ft.BaseControl))

    def show_secondary(
        self, view: ft.Control, *, origin: ft.Alignment = ft.Alignment.CENTER,
        kind: str = "secondary", replace: bool = False,
        fullscreen: bool = False, animate: bool = True,
        source_geometry: tuple[Any, ...] | None = None,
        flight_id: str = "",
    ) -> None:
        # 建立页面栈条目、来源几何与返回回调；替换当前页和新压栈具有不同恢复语义。
        """完整二级画布从入口缩略展开；保留已有页面与返回动画。"""
        self._last_exit_back_at = None
        # kind 同时参与功能门禁和页面退出处理。新增详情页要核对 DETAIL_FEATURES 中的映射，
        # 还要保证通过 go_back 和远程关闭入口时都能结束该页任务，不留对已卸载控件的引用。
        if kind != "policies" and not self.feature_enabled(DETAIL_FEATURES.get(kind, kind)):
            return
        if self._full_account_ban or (self._policy_pending() and kind != "policies"):
            return
        if replace and self._secondary_stack and (
                self._secondary_closing or self._secondary_stack[-1].get("closing")):
            # Keep the return's content/texture stable. A late background result
            # must not replace the shrinking page or revive a retiring frame.
            return
        if source_geometry is None and not replace and not self._secondary_closing:
            # Validate/consume the press before traversing a heavy settings tree.
            # Material preparation must not age a real card into the fallback.
            source_geometry = self._transition_source(origin, fullscreen)
        if not replace and not self._secondary_closing:
            self._sync_chat_input_focus(kind)
        self._hide_detail_scrollbars(view)
        if self.liquid_ui and kind != "image":
            view = liquid_design.normalize_tree(self, view)
            liquid_design.track_motion(view, animate and not replace
                                       and not self._liquid_native_page_motion)
        elif self.modern_ui and kind != "image":
            modern_design.normalize_tree(self, view)
        elif self.millennium_ui and kind != "image":
            millennium_design.normalize_tree(self, view)
        wallpaper = getattr(view, "_scene_wallpaper_path", self._wallpaper_path())
        wallpaper_friend_id = getattr(view, "_scene_wallpaper_friend_id", None)
        chat_wallpaper = getattr(view, "_scene_wallpaper_layer", None) if kind == "chat" else None
        if chat_wallpaper is not None:
            # Move before the first mount: the same image must not appear both
            # in a scaled page snapshot and in its stationary transition frame.
            view.content.controls.remove(chat_wallpaper)
            view.bgcolor = "#00000000"
            chat_wallpaper.left = chat_wallpaper.top = chat_wallpaper.right = chat_wallpaper.bottom = None
            chat_wallpaper.expand = True
            chat_wallpaper.bgcolor = self.palette.bg
            frame_background = chat_wallpaper
        else:
            frame_background = self._secondary_wallpaper_background(wallpaper, kind)
        # Chat/profile already inset their foreground over a full-window
        # personal wallpaper. Insetting that whole canvas cuts off its photo
        # at the status bar and exposes the frame's flat fallback colour.
        wrapped = view if fullscreen or kind in {"chat", "profile"} else ft.SafeArea(content=view, expand=True)
        if (wallpaper or self.liquid_ui or self.millennium_ui) and not fullscreen and kind not in {"chat", "image", "profile"}:
            if isinstance(view, ft.Container):
                view.bgcolor = "#00000000"
            # Wallpaper covers status/camera and gesture safe areas as well.
            # Only the foreground is inset, avoiding a flat white outer band.
            wrapped = ft.Stack(expand=True, fit=ft.StackFit.EXPAND, controls=[
                ft.Container(bgcolor=self.palette.bg, ignore_interactions=True,
                             content=self._wallpaper_art(wallpaper)), wrapped,
            ])
        # 例如群详情先展示本地摘要，网络资料回来后只替换栈顶内容。此处不会替调用方判断
        # 是不是原来的群，异步调用者应像 fetch_group_settings 那样先验证对应的栈条目。
        if replace and self._secondary_stack:
            # 换肤、AI 回答和资料加载都只更新原页面，不再重复播放入场。
            entry = self._secondary_stack[-1]
            if kind == "group_settings" and hasattr(view, "_group_settings_list"):
                entry["group_settings_view"] = view
                entry["group_settings_data"] = view._group_settings_data
            entry["wallpaper_friend_id"] = wallpaper_friend_id
            entry["chat_wallpaper"] = chat_wallpaper
            entry["body"].content = wrapped
            entry["surface"].bgcolor = self.palette.bg
            if entry.get("native_frame"):
                entry["surface"].dark = self.dark
                entry["surface"].advanced_material = self.advanced_material_active
                entry["surface"].background = frame_background
                entry["surface"].background_image = wallpaper if frame_background is not None else ""
                entry["surface"].background_colors = (
                    liquid_design.wallpaper_colors(self) if self.liquid_ui and frame_background is None else [])
            elif entry.get("frame_backdrop") is not None:
                entry["frame_backdrop"].content = frame_background
            self._update_transition_layer(entry["wrapper"])
            return
        if self._secondary_closing:
            self._reopen_advanced_secondary(kind)
            return
        if (self._native_scene_motion or (self.liquid_ui and self._liquid_native_page_motion)) and kind != "image":
            self._show_native_liquid_secondary(wrapped, origin=origin, kind=kind,
                fullscreen=fullscreen, animate=animate, source_geometry=source_geometry,
                background=frame_background, background_image=wallpaper if frame_background is not None else "",
                flight_id=flight_id)
            self._secondary_stack[-1]["wallpaper_friend_id"] = wallpaper_friend_id
            self._secondary_stack[-1]["chat_wallpaper"] = chat_wallpaper
            return
        self._secondary_serial += 1
        width, height = float(self.page.width or 390), float(self.page.height or 844)
        bounds, radius, source_control = source_geometry or self._transition_source(origin, fullscreen)
        photo_transition = kind == "image"
        chat_transition = kind == "chat"
        miniature_entry = animate and not photo_transition
        source_width = max(1.0, width - bounds[0] - bounds[2])
        source_height = max(1.0, height - bounds[1] - bounds[3])
        initial_scale = min(source_width / width, source_height / height)
        # 以真实入口区域的中心作为内容缩放支点，而非从页面中心/右下角滑入。
        reveal_anchor = ft.Alignment(
            (bounds[0] - bounds[2]) / width,
            (bounds[1] - bounds[3]) / height,
        )
        content_anchor = ft.Alignment.CENTER if miniature_entry else reveal_anchor
        reveal_ms = 460 if chat_transition else 340 if photo_transition else 420
        reveal_curve = (
            ft.AnimationCurve.EASE_OUT_QUART if chat_transition
            else ft.AnimationCurve.EASE_IN_OUT_CUBIC if photo_transition
            else ft.AnimationCurve.EASE_OUT_CUBIC
        )
        if self.modern_ui and not photo_transition:
            reveal_ms = 360 if chat_transition else 380
            reveal_curve = ft.AnimationCurve.EASE_OUT_QUART
        underlay = self._scene_host.controls[-1]
        # 不切换底层 Container.ignore_interactions：Flet 会增删 IgnorePointer
        # 包装，导致聊天 ListView 重新挂载并丢失滚动位置。由本层遮罩挡住触摸。
        scrim = ft.Container(
            left=0, top=0, right=0, bottom=0, bgcolor="#152033",
            opacity=0.0, ignore_interactions=False,
            on_click=lambda _: None,
            animate_opacity=None if photo_transition else ft.Animation(420, ft.AnimationCurve.EASE_OUT_CUBIC),
        )
        body = ft.Container(
            # Full-size layout + uniform centered transform shows the ENTIRE
            # page miniature, instead of cropping a full-size page into a card.
            left=(source_width - width) / 2 if miniature_entry else 0,
            top=(source_height - height) / 2 if miniature_entry else 0,
            width=width if miniature_entry else None,
            height=height if miniature_entry else None,
            right=None if miniature_entry else 0,
            bottom=None if miniature_entry else 0,
            animate_position=None if photo_transition else ft.Animation(reveal_ms, reveal_curve),
            opacity=0.0 if animate and not photo_transition and (not self.liquid_ui or chat_transition) else 1.0,
            animate_opacity=None if photo_transition else ft.Animation(0 if self.liquid_ui else 160, ft.AnimationCurve.EASE_OUT_CUBIC),
            scale=None if photo_transition else ft.Scale(
                scale=initial_scale if miniature_entry else 1.0,
                alignment=content_anchor),
            # Shared monotone geometry keeps the complete canvas inside its
            # moving frame; a tiny separate frame spring supplies soft recoil.
            animate_scale=None if photo_transition else ft.Animation(reveal_ms, reveal_curve),
            content=wrapped,
        )
        frost = ft.Container(
            left=0, top=0, right=0, bottom=0,
            bgcolor=_with_opacity(0.04, self.palette.card),
            blur=None if self.liquid_ui or photo_transition or chat_transition else ft.Blur(3, 3),
            opacity=0.0, ignore_interactions=True,
            animate_opacity=None if photo_transition else ft.Animation(420, ft.AnimationCurve.EASE_IN_CUBIC),
        )
        frame_backdrop = ft.Container(left=0, top=0, right=0, bottom=0,
                                     ignore_interactions=True, content=frame_background)
        surface = ft.Container(
            left=bounds[0] if animate else 0, top=bounds[1] if animate else 0,
            right=bounds[2] if animate else 0, bottom=bounds[3] if animate else 0,
            # 必须在首次挂载时创建动画层；退出时新建会直接以 opacity=0 起步。
            opacity=1.0,
            animate_opacity=None if photo_transition else ft.Animation(420, ft.AnimationCurve.EASE_IN_CUBIC),
            border_radius=radius if animate else 0,
            bgcolor="#000000" if photo_transition else self.palette.bg,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            # 边界与正文同轨迹；微量视觉回弹单独缩放，避免裁切完整缩略页。
            animate_position=ft.Animation(reveal_ms, reveal_curve),
            animate=ft.Animation(reveal_ms, reveal_curve if photo_transition else ft.AnimationCurve.EASE_OUT_CUBIC),
            scale=None if photo_transition else ft.Scale(
                scale=0.99 if animate else 1.0, alignment=ft.Alignment.CENTER),
            animate_scale=None if photo_transition else ft.Animation(
                reveal_ms, ft.AnimationCurve.EASE_OUT_QUART if self.modern_ui else ft.AnimationCurve.EASE_OUT_BACK),
            content=ft.Stack(expand=True, clip_behavior=ft.ClipBehavior.NONE,
                             controls=[frame_backdrop, body, frost]),
        )
        chat_landing = None
        if chat_transition and source_control is not None:
            visual = self._copy_transition_visual(source_control)
            visual.scale = ft.Scale(scale=1.0)
            visual.animate_scale = visual.animate_opacity = None
            # Only the fixed-size source card is painted. An opaque card-colour
            # landing stretched with the frame used to blank the user list.
            # The real source stays mounted and painted underneath the frame.
            chat_landing = ft.Container(
                left=0, top=0, right=0, bottom=0, alignment=ft.Alignment.CENTER,
                bgcolor="#00000000", opacity=1.0, ignore_interactions=False,
                # The visible cover also blocks taps into the fading chat.
                # Offset moves its hit region out with it when parked.
                on_click=lambda _: None,
                # Park outside the enclosing clip instead of toggling visible:
                # both the preview and message list keep their native state.
                offset=ft.Offset(0 if animate else 2, 0),
                content=ft.Container(
                    width=width - bounds[0] - bounds[2],
                    height=height - bounds[1] - bounds[3], content=visual,
                    opacity=1.0 if animate else 0.0,
                    animate_opacity=ft.Animation(70, ft.AnimationCurve.EASE_OUT_CUBIC),
                    scale=ft.Scale(scale=1.0),
                    animate_scale=ft.Animation(204,
                        ft.AnimationCurve.EASE_OUT_CUBIC if self.modern_ui else ft.AnimationCurve.EASE_OUT_BACK)),
            )
            surface.content.controls.append(chat_landing)
        host = ft.Container(
            left=0, top=0, right=0, bottom=0,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            content=ft.Stack(expand=True, controls=[scrim, surface]),
        )
        entry = dict(
            kind=kind, origin=origin, wrapper=host, frame_backdrop=frame_backdrop,
            wallpaper_friend_id=wallpaper_friend_id,
            fullscreen=fullscreen, surface=surface, body=body, frost=frost,
            reveal_ms=reveal_ms, reveal_anchor=reveal_anchor,
            content_anchor=content_anchor, miniature_entry=miniature_entry,
            underlay=underlay, source_control=source_control,
            scrim=scrim, bounds=bounds, radius=radius, closing=False, ready=asyncio.Event(),
            photo_viewport=(width, height),
            chat_landing=chat_landing,
            chat_wallpaper=chat_wallpaper,
            chat_content="source" if chat_landing is not None and animate else "body",
        )
        if chat_wallpaper is not None:
            self._align_chat_wallpaper(entry, bounds if animate else None, ft.Animation(reveal_ms, reveal_curve))
        self._scene_host.controls.append(host)
        self._secondary_stack.append(entry)
        if chat_transition:
            self._update_transition_layer(self._scene_host)
        else:
            self.page.update()
        if animate:
            self.page.run_task(self._animate_secondary_in, entry)
        else:
            entry["ready"].set()

    def _show_native_liquid_secondary(self, wrapped: ft.Control, *, origin: ft.Alignment,
                                     kind: str, fullscreen: bool, animate: bool,
                                     source_geometry: tuple[Any, ...] | None = None,
                                     background: ft.Control | None = None,
                                     background_image: str = "", flight_id: str = "") -> None:
        """One native clock owns layout-independent entry, reversal and completion."""
        bounds, radius, source = source_geometry or self._transition_source(origin, fullscreen)
        width, height = float(self.page.width or 390), float(self.page.height or 844)
        body = ft.Container(expand=True, content=wrapped)
        entry: dict[str, Any] = {}

        async def settled(event: Any) -> None:
            if not any(item is entry for item in self._secondary_stack) or self._stopped:
                return
            epoch = getattr(event, "motion_epoch", -1)
            if epoch != -1 and epoch != entry.get("motion_epoch", 0):
                return
            if event.opened != entry["surface"].opened:
                return
            if event.opened:
                if not entry["closing"]:
                    entry["ready"].set()
            elif entry["closing"] and self._secondary_stack[-1] is entry:
                self._pop_secondary_now()

        frame = liquid_design.page_frame(
            content=body, background=background, background_image=background_image,
            left=0, top=0, right=0, bottom=0,
            source_left=bounds[0] / width, source_top=bounds[1] / height,
            source_right=bounds[2] / width, source_bottom=bounds[3] / height,
            source_radius=radius, bgcolor=self.palette.bg, dark=self.dark,
            background_colors=liquid_design.wallpaper_colors(self) if self.liquid_ui and background is None else [],
            animate_entry=animate, on_settled=settled,
            advanced_material=self.advanced_material_active,
            platform_content=kind == "web_search",
            **({"flight_id": flight_id} if flight_id else {}),
        )
        entry.update(kind=kind, origin=origin, wrapper=frame, surface=frame, body=body,
                     fullscreen=fullscreen, underlay=self._scene_host.controls[-1],
                     source_control=source, bounds=bounds, radius=radius, closing=False,
                     ready=asyncio.Event(), native_done=asyncio.Event(), native_frame=True,
                     motion_epoch=0,
                     photo_viewport=(width, height), chat_content="body")
        self._secondary_serial += 1
        self._secondary_stack.append(entry)
        self._scene_host.controls.append(frame)
        self._update_transition_layer(self._scene_host)
        if not animate:
            entry["ready"].set()

    async def _animate_secondary_in(self, entry: dict[str, Any]) -> None:
        if entry.get("native_frame"):
            return
        def current() -> bool:
            return (
                bool(self._secondary_stack) and self._secondary_stack[-1] is entry
                and not entry["closing"] and not self._stopped
            )
        await asyncio.sleep(0.018)
        if not current():
            return
        surface, body = entry["surface"], entry["body"]
        if entry["kind"] == "image":
            surface.left = surface.top = surface.right = surface.bottom = 0
            surface.border_radius = 0
            entry["wrapper"].update()
            await asyncio.sleep((entry["reveal_ms"] + 16) / 1000)
            if current():
                for control in entry.get("image_chrome", []):
                    control.opacity = 1.0
                    control.ignore_interactions = False
                entry["wrapper"].update()
                entry["ready"].set()
            return
        if entry["kind"] == "chat":
            surface.left = surface.top = surface.right = surface.bottom = 0
            self._align_chat_wallpaper(entry, (0, 0, 0, 0), surface.animate_position)
            surface.border_radius = 0
            surface.bgcolor = self.palette.bg
            body.left = body.top = 0
            body.scale = ft.Scale(scale=1.0, alignment=entry["content_anchor"])
            surface.scale = ft.Scale(scale=1.0, alignment=ft.Alignment.CENTER)
            landing = entry["chat_landing"]
            if landing is not None:
                # Retire the source preview in the same patch that starts the
                # miniature page. Never hold the old card until late expansion.
                landing.content.animate_opacity = ft.Animation(0, ft.AnimationCurve.LINEAR)
                landing.content.opacity = 0.0
                landing.offset = ft.Offset(2, 0)
            body.opacity = 1.0
            entry["chat_content"] = "body"
            entry["scrim"].opacity = 0.12 if self.dark else 0.055
            self._update_transition_layer(entry["wrapper"])
            await asyncio.sleep((entry["reveal_ms"] + 16) / 1000)
            if current():
                self._settle_chat_transition(entry)
                self._update_transition_layer(entry["wrapper"])
                entry["ready"].set()
            return
        surface.left = surface.top = surface.right = surface.bottom = 0
        body.left = body.top = 0
        body.scale = ft.Scale(scale=1.0, alignment=entry["content_anchor"])
        surface.scale = ft.Scale(scale=1.0, alignment=ft.Alignment.CENTER)
        body.opacity = 1.0
        surface.border_radius = 0
        surface.bgcolor = self.palette.bg
        entry["scrim"].opacity = 0.12 if self.dark else 0.055
        self.page.update()
        # 外框展开、内容缩放和渐显在同一客户端帧启动，不串行播放。
        await asyncio.sleep((entry["reveal_ms"] + 16) / 1000)
        if not current():
            return
        # 稳定后恢复弹性布局，键盘和横竖屏变化仍能正常调整内容尺寸。
        self._settle_secondary_canvas(entry)
        self.page.update()
        entry["ready"].set()

    async def _wait_chat_transition(self, epoch: int) -> bool:
        # 请求可以并发发出，批量控件提交避开进入/返回转场的关键帧。
        # 等待聊天入场稳定并持续检查 epoch；网络结果与滚动不能落到已关闭的聊天控件。
        while self._secondary_stack:
            entry = self._secondary_stack[-1]
            if entry["closing"] or not entry["ready"].is_set():
                await asyncio.sleep(0.025)
            else:
                break
            if self._stopped or epoch != self.chat_epoch or self.active_chat is None:
                return False
        return not self._stopped and epoch == self.chat_epoch and self.active_chat is not None

    # ---------------------------- 聊天首页 ----------------------------
    def pending_friend_requests(self) -> list[dict[str, Any]]:
        if getattr(self, "_friend_requests_scope", None) != self._cache_scope():
            self._friend_requests_scope = self._cache_scope()
            self._friend_requests = self._cached_records(self.store.read_cache(self._cache_scope(), "friend_requests").get("items"))
        return self._friend_requests

    def friend_request_badge(self) -> ft.Control:
        count = len(self.pending_friend_requests())
        self._friend_request_badge = ft.Container(
            right=0, top=0, width=22, height=22, border_radius=11,
            bgcolor=self.palette.accent if self.modern_ui else "#E5484D",
            alignment=ft.Alignment.CENTER, visible=count > 0, ignore_interactions=True,
            content=ft.Text(str(count) if count <= 99 else "99+", size=10, color=self.palette.on_accent))
        return ft.Stack(width=46, height=46, controls=[
            self.round_icon_button(ft.Icons.PERSON_ADD_ALT_1_ROUNDED, self.open_add_friend_dialog, tooltip="添加好友 / 申请入群"),
            self._friend_request_badge])

    def _update_friend_request_badge(self) -> None:
        badge = getattr(self, "_friend_request_badge", None)
        if badge is not None:
            count = len(self.pending_friend_requests())
            badge.visible = count > 0
            badge.content.value = str(count) if count <= 99 else "99+"
        compose_design.sync(self)

    def build_chat_page(self) -> ft.Control:
        self._floating_contact_lists = bool(self._header_viewport_ready
            or (not self.liquid_ui and self._floating_chat_ready))
        self._restore_contacts_cache()
        self._contacts_status = self._sync_status()
        if self._cache_scope() in self._contacts_spinner_scopes:
            self._contacts_status.controls[0].visible = True
            self._contacts_status.controls[1].value = "正在获取最新列表…"
        self.active_chat = None
        self.chat_messages = []
        self.chat_next_index = 0
        self.pending_mentions.clear()
        self.friends_list_host = ft.Container(expand=True)
        self.groups_list_host = ft.Container(expand=True)
        header = self.page_header(
            "聊天",
            actions=[
                self.feature_control("add_friend", self.friend_request_badge()),
                self.round_icon_button(
                    ft.Icons.GROUP_ADD_ROUNDED,
                    self.open_create_group_dialog,
                    tooltip="创建群聊",
                ) if self.feature_enabled("create_group") else ft.Container(visible=False),
            ],
        )
        if isinstance(header.padding, ft.Padding):
            padding = header.padding
            header.padding = ft.Padding(padding.left, max(0, padding.top - 6),
                                        padding.right, padding.bottom)
        # Status belongs to the existing header row, not a separate vertical
        # lane that changes the selector/list position when connectivity fails.
        header_row = header.content
        inline_status = isinstance(header_row, ft.Row) and bool(header_row.controls)
        if inline_status:
            header_row.controls[0].expand = False
            self._contacts_status.expand = True
            self._contacts_status.height = 44
            message = self._contacts_status.controls[1]
            message.expand = True
            message.max_lines = 2
            message.overflow = ft.TextOverflow.ELLIPSIS
            message.text_align = ft.TextAlign.CENTER
            header_row.controls.insert(1, self._contacts_status)
        if self.liquid_ui:
            if not self._liquid_ready:
                raise RuntimeError("液态玻璃原生组件尚未就绪")
            tabs = liquid_design.contact_pages_type()(
                expand=True, friend_content=self.friends_list_host,
                group_content=self.groups_list_host,
                edge_to_edge_pages=self.oxygen_active,
                selected_index=0 if self.contact_mode == "friends" else 1,
                advanced_material=self.advanced_material_active,
                dark=self.dark, accent=self.palette.accent)
            if self._header_viewport_ready:
                tabs.header = header
                tabs.scroll_bottom_padding = self._primary_navigation_clearance() + 16

            def changed(event: Any) -> None:
                index = getattr(event, "data", None)
                if (tabs is not self.contacts_tabs or not self.liquid_ui
                        or self._stopped or self._ui_switch_pending
                        or type(index) is not int or index not in (0, 1)):
                    return
                tabs.selected_index = index
                self._contact_tab_changed(event)

            tabs.on_change = changed
            self.contacts_tabs = tabs
        else:
            segment = self.build_contact_segment()
            if self._floating_contact_lists:
                # Move the margins with each page; padding the whole pager
                # clips moving cards and removes its edge gesture targets.
                for host in (self.friends_list_host, self.groups_list_host):
                    host.padding = ft.Padding(16, 0, 16, 0)
            pager = ft.TabBarView(expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE,
                                  controls=[self.friends_list_host, self.groups_list_host])
            if self._header_viewport_ready:
                contact_layout = self._primary_header_viewport(header, pager,
                    toolbar=segment, horizontal_padding=0, top_gap=0, bottom_gap=16,
                    blur_boundary_inset=(header.padding.bottom + 6
                                         if isinstance(header.padding, ft.Padding) else 14))
            elif self._floating_contact_lists:
                contact_layout = liquid_design.floating_chat_type()(expand=True,
                    content=pager,
                    header=ft.Column(tight=True, spacing=0,
                        controls=[header, *([] if inline_status else [self._contacts_status]), segment]),
                    composer=ft.Container(height=self._primary_navigation_clearance()),
                    horizontal_padding=0, content_top_padding=0, content_bottom_padding=16)
            else:
                contact_layout = ft.Column(expand=True, spacing=0, controls=[segment, pager])
            self.contacts_tabs = ft.Tabs(
                expand=True,
                length=2,
                selected_index=0 if self.contact_mode == "friends" else 1,
                animation_duration=ft.Duration(milliseconds=330),
                on_change=self._contact_tab_changed,
                content=contact_layout,
            )
        self.render_contact_list()
        return ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            padding=(ft.Padding(0, 0, 0, self._primary_navigation_clearance())
                     if self.liquid_ui and not self._header_viewport_ready else None),
            content=self.contacts_tabs if self._floating_contact_lists else ft.Column(
                expand=True,
                spacing=0,
                controls=[header, *([] if inline_status else [self._contacts_status]), self.contacts_tabs],
            ),
        )

    def build_contact_segment(self) -> ft.Container:
        def tab_label(label: str, icon: Any) -> ft.Row:
            # 不给子控件写死颜色，交给 TabBar 的原生动画按滑动进度插值。
            return ft.Row(
                tight=True,
                spacing=6,
                alignment=ft.MainAxisAlignment.CENTER,
                controls=[
                    ft.Icon(icon, size=18),
                    ft.Text(label, size=13.5),
                ],
            )

        return ft.Container(
            margin=ft.Margin(16, 0, 16, 10),
            height=46,
            border_radius=16,
            bgcolor=self.palette.input,
            border=ft.Border.all(1, self.palette.border),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=ft.GestureDetector(
                drag_interval=16,
                on_horizontal_drag_start=self._contact_segment_drag_start,
                on_horizontal_drag_update=self._contact_segment_drag_update,
                on_horizontal_drag_end=self._contact_segment_drag_end,
                on_horizontal_drag_cancel=self._contact_segment_drag_cancel,
                content=ft.TabBar(
                    scrollable=False,
                    tabs=[
                        ft.Tab(label=tab_label("好友", ft.Icons.PERSON_OUTLINE_ROUNDED)),
                        ft.Tab(label=tab_label("群聊", ft.Icons.GROUPS_OUTLINED)),
                    ],
                    label_color=self.palette.accent,
                    unselected_label_color=self.palette.subtext,
                    label_text_style=ft.TextStyle(
                        size=13.5,
                        weight=ft.FontWeight.W_700,
                    ),
                    unselected_label_text_style=ft.TextStyle(
                        size=13.5,
                        weight=ft.FontWeight.W_500,
                    ),
                    divider_height=0,
                    indicator=ft.UnderlineTabIndicator(
                        border_side=ft.BorderSide(40, self.palette.card),
                        insets=ft.Padding(3, 0, 3, 3),
                        border_radius=13,
                    ),
                    indicator_size=ft.TabBarIndicatorSize.TAB,
                    indicator_animation=ft.TabIndicatorAnimation.LINEAR,
                    splash_border_radius=13,
                ),
            ),
        )

    def _contact_segment_drag_start(self, event: Any) -> None:
        position = getattr(event, "local_position", None)
        self._contact_segment_drag_x = float(position.x) if position is not None else None
        self._contact_segment_drag_dx = 0.0

    def _contact_segment_drag_update(self, event: Any) -> None:
        position = getattr(event, "local_position", None)
        start = getattr(self, "_contact_segment_drag_x", None)
        if position is not None and start is not None:
            self._contact_segment_drag_dx = float(position.x) - start
        else:
            self._contact_segment_drag_dx += float(
                getattr(event, "primary_delta", 0.0) or 0.0
            )

    def _contact_segment_drag_end(self, event: Any) -> None:
        self._contact_segment_drag_update(event)
        distance = getattr(self, "_contact_segment_drag_dx", 0.0)
        # 移过单个按钮的一半才切页，避免与普通点击和细小手抖冲突。
        threshold = max(52.0, ((self.page.width or 390) - 32) / 4)
        if distance <= -threshold:
            self.set_contact_mode("groups")
        elif distance >= threshold:
            self.set_contact_mode("friends")
        self._contact_segment_drag_cancel()

    def _contact_segment_drag_cancel(self, _: Any = None) -> None:
        self._contact_segment_drag_x = None
        self._contact_segment_drag_dx = 0.0

    def set_contact_mode(self, mode: str) -> None:
        if mode not in {"friends", "groups"} or mode == self.contact_mode:
            return
        self.page.run_task(self._animate_contact_page, mode)

    async def _animate_contact_page(self, mode: str) -> None:
        tabs = self.contacts_tabs
        if tabs is None:
            return
        try:
            await tabs.move_to(
                0 if mode == "friends" else 1,
                animation_duration=ft.Duration(milliseconds=330),
                animation_curve=ft.AnimationCurve.EASE_OUT_CUBIC,
            )
        except Exception:
            if tabs is not self.contacts_tabs or self._stopped:
                return
            tabs.selected_index = 0 if mode == "friends" else 1
            try:
                tabs.update()
            except Exception:
                pass
            self.contact_mode = mode

    def _contact_tab_changed(self, event: Any) -> None:
        try:
            index = int(getattr(event, "data", 0) or 0)
        except (TypeError, ValueError):
            index = 0
        self.contact_mode = "groups" if index == 1 else "friends"

    @feature_action("announcement")
    async def refresh_announcement(self) -> None:
        if self._announcement_fetching:
            return
        self._announcement_fetching = True
        server_url = self.api.base_url
        try:
            data = await self.call_api(self.api.get, "/api/announcement")
            if not isinstance(data, dict) or not isinstance(data.get("text"), str):
                raise ApiError("公告响应无效")
            text = data["text"]
            if server_url != self.api.base_url:
                return
            if text != self.announcement_cache:
                await asyncio.to_thread(self.store.save_announcement, server_url, text)
                if server_url == self.api.base_url:
                    self.announcement_cache = text
        except (ApiError, RuntimeError, OSError):
            pass  # 断网、无效响应或保存失败都不能清除之前的有效公告。
        finally:
            self._announcement_fetching = False
            self._announcement_checked = True
        announcement_text = getattr(self, "announcement_text", None)
        compose_design.sync(self)
        display = self._announcement_display_text()
        if announcement_text is not None and announcement_text.value != display:
            announcement_text.value = display
            try:
                announcement_text.update()
            except Exception:
                pass

    def _announcement_display_text(self) -> str:
        if self.announcement_cache is not None:
            return self.announcement_cache or "暂无公告"
        return "暂无本地公告，请联网后重新打开程序" if self._announcement_checked else "正在获取公告…"

    async def contacts_poll_loop(self, generation: int) -> None:
        while not self._stopped and generation == self._poll_generation:
            if self.phone and self.active_tab == "chat" and self.active_chat is None:
                await self.refresh_contacts(True)
            await asyncio.sleep(5)

    @feature_action("chat")
    async def refresh_contacts(self, silent: bool = True) -> None:
        # 请求前冻结账号和当前展示目标；返回后合并联系人缓存、未读状态及原生好友权限。
        if not self.phone:
            return
        scope, phone = self._cache_scope(), self.phone
        if scope in self._contacts_fetching:
            return
        self._contacts_fetching.add(scope)
        revision = self._contacts_local_revision.get(scope, 0)
        retry_stale = False
        notice = self._begin_sync_notice(scope, self._contacts_status, "正在获取最新列表…")
        failed = False
        if notice["started"] is not None:
            self._contacts_spinner_scopes.add(scope)
        try:
            result = await self.call_api(self.api.get_contacts, phone)
            if scope != self._cache_scope() or not self.phone:
                return
            if revision != self._contacts_local_revision.get(scope, 0):
                # 接受/拒绝申请后先显示确认结果，丢弃操作前发出的旧列表。
                retry_stale = True
                return
            notice["status"] = self._contacts_status
            self._received_sync_notice(notice)
            if notice["started"] is not None:
                self._contacts_spinner_scopes.add(scope)
            friends = self._cached_records(result.get("friends"))
            groups = self._cached_records(result.get("groups"))
            changed = friends != self.friends or groups != self.groups
            self.friends, self.groups = friends, groups
            self._private_chat.contacts_checked(friends)
            requests = self._cached_records(result.get("friend_requests"))
            requests.extend(dict(record, kind="group") for record in self._cached_records(result.get("group_requests")))
            requests_changed = requests != self.pending_friend_requests()
            self._friend_requests = requests
            if requests_changed:
                self._queue_cache("friend_requests", {"items": requests})
                self._update_friend_request_badge()
            refresh_requests = getattr(self, "_refresh_friend_requests_dialog", None)
            if requests_changed and refresh_requests:
                refresh_requests()
            if requests_changed:
                self.page.update()
            if changed:
                self._queue_cache("contacts", {"friends": friends, "groups": groups})
            if changed and self.active_tab == "chat" and self.active_chat is None:
                if self.liquid_ui and self._navigation_transitioning:
                    self._contacts_render_pending = True
                else:
                    self.render_contact_list(update=True)
            elif changed and self.oxygen_active:
                self._contacts_render_pending = True
        except ApiError as exc:
            failed = True
            if scope == self._cache_scope():
                self._show_sync_error(self._contacts_status, scope, exc,
                                      "列表暂未同步，正在重试…")
        finally:
            await self._finish_sync_notice(notice, failed=failed)
            self._contacts_spinner_scopes.discard(scope)
            if not failed and scope == self._cache_scope():
                self._set_sync_status(self._contacts_status, False)
            self._contacts_fetching.discard(scope)
            compose_design.sync(self)
            if retry_stale and scope == self._cache_scope() and self.phone:
                self.page.run_task(self.refresh_contacts, True)

    def render_contact_list(self, update: bool = False) -> None:
        # 列表展示复用共享联系人数据；重绘不发请求，保持点击目标与当前分段一致。
        if compose_design.enabled(self):
            # The platform view owns these rows, including avatar tap targets.
            # Keep the compatibility hosts for actions, but do not populate
            # them with a second, invisible copy during mount or refresh.
            compose_design.sync(self)
            return
        def content_for(mode: str, host: ft.Container) -> ft.Control:
            if not self.feature_enabled(mode):
                host._contact_cards = {}
                return ft.Container(expand=True)
            items = self.friends if mode == "friends" else self.groups
            is_group = mode == "groups"
            vault_entry = is_group and self._secure_groups.visible
            if not items and not vault_entry:
                host._contact_cards = {}
                return self.empty_state(
                    ft.Icons.GROUPS_OUTLINED
                    if is_group
                    else ft.Icons.PERSON_SEARCH_ROUNDED,
                    "还没有群聊" if is_group else "还没有好友",
                    "点右上角创建一个群聊"
                    if is_group
                    else "点右上角添加一位好友",
                )
            previous_cards = getattr(host, "_contact_cards", {})
            next_cards, controls, occurrences = {}, [], {}
            for item in items:
                identity = str(item.get("id") if is_group else item.get("phone") or "")
                # Malformed/duplicate identifiers must never alias two controls.
                occurrence = occurrences.get(identity, 0)
                occurrences[identity] = occurrence + 1
                key = (identity, occurrence)
                signature = json.dumps(item, ensure_ascii=False, sort_keys=True)
                retained = previous_cards.get(key)
                card = (retained[1] if retained and retained[0] == signature
                        else self.build_contact_card(item, is_group, duplicate=bool(occurrence)))
                next_cards[key] = (signature, card)
                controls.append(card)
            if vault_entry:
                controls.append(self.card(ft.Text("加密群", color=self.palette.text),
                                          on_click=self._secure_groups.open))
            host._contact_cards = next_cards
            if isinstance(host.content, ft.ListView):
                host.content.controls = controls
                return host.content
            return ft.ListView(
                expand=True,
                spacing=9,
                padding=(None if getattr(self, "_floating_contact_lists", False) else
                    ft.Padding(16, 0, 16, 16 + (0 if self.liquid_ui else self._primary_navigation_clearance()))),
                controls=controls,
            )

        if self.friends_list_host is None or self.groups_list_host is None:
            return
        for mode, host, items in (
            ("friends", self.friends_list_host, self.friends),
            ("groups", self.groups_list_host, self.groups),
        ):
            signature = str(self.feature_enabled(mode)) + json.dumps(items, ensure_ascii=False, sort_keys=True)
            if host.content is not None and host.data == signature:
                continue
            host.data = signature
            host.content = content_for(mode, host)
            if update:
                try:
                    host.update()
                except Exception:
                    pass

    @staticmethod
    def _chat_display_name(profile: dict[str, Any]) -> str:
        phone = str(profile.get("phone") or "").strip()
        name = str(profile.get("nickname") or "").strip()
        if phone == AI_ID:
            return name or AI_NAME
        # 旧资料可能把手机号当默认昵称，聊天展示不回退到号码。
        return name if name and name != phone else "用户"

    def _chat_avatar_flight_id(self, item: dict[str, Any], is_group: bool) -> str:
        identity = item.get("id" if is_group else "phone")
        if not self._chat_avatar_flight_ready or identity is None or not str(identity).strip():
            return ""
        return f"{self._cache_scope()}:{'group' if is_group else 'friend'}:{identity}"

    def build_contact_card(
        self, item: dict[str, Any], is_group: bool, *, duplicate: bool = False,
    ) -> ft.Container:
        flight_id = "" if duplicate else self._chat_avatar_flight_id(item, is_group)
        if self.liquid_ui:
            return liquid_design.contact_card(self, item, is_group, flight_id=flight_id)
        if self.millennium_ui:
            return millennium_design.contact_card(self, item, is_group, flight_id=flight_id)
        if self.modern_ui:
            return modern_design.new_contact_card(self, item, is_group, flight_id=flight_id)
        target_id = str(item.get("id") if is_group else item.get("phone") or "")
        name = str(item.get("name") or "群聊") if is_group else self._chat_display_name(item)
        unread = int(item.get("unread_count") or 0)
        mention = int(item.get("mention_count") or 0)
        subtitle = (
            f"{int(item.get('member_count') or len(item.get('members', [])))} 位成员"
            if is_group
            else ""
        )
        badge_text = f"@ {mention}" if mention else (str(min(unread, 99)) if unread else "")
        right_controls: list[ft.Control] = [
            ft.Icon(ft.Icons.CHEVRON_RIGHT_ROUNDED, color=self.palette.subtext, size=22)
        ]
        if badge_text:
            right_controls.insert(
                0,
                ft.Container(
                    width=40 if mention else 24,
                    height=24,
                    padding=ft.Padding(7, 0, 7, 0),
                    border_radius=12,
                    bgcolor=self.palette.danger if mention else self.palette.accent,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Text(
                        badge_text, size=11, weight=ft.FontWeight.W_700, color="#FFFFFF"
                    ),
                ),
            )
        avatar_control = ft.Container(
            width=50,
            height=50,
            # 整张会话卡片处理点击，头像不再截断按压位置和卡片展开的手势。
            content=self.avatar(
                name,
                str(item.get("avatar") or ""),
                radius=25,
                is_group=is_group,
            ),
        )
        avatar_control, open_contact = liquid_design.contact_avatar_action(
            self, avatar_control, item, is_group, flight_id)
        return self.card(
            ft.Row(
                controls=[
                    avatar_control,
                    ft.Container(
                        expand=True,
                        content=ft.Column(
                            tight=True,
                            spacing=3,
                            controls=[
                                ft.Text(
                                    name,
                                    size=16,
                                    weight=ft.FontWeight.W_700,
                                    color=self.palette.text,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                                ft.Text(
                                    subtitle,
                                    visible=bool(subtitle),
                                    size=12.5,
                                    color=self.palette.subtext,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                            ],
                        ),
                    ),
                    ft.Row(tight=True, spacing=5, controls=right_controls),
                ],
                spacing=12,
            ),
            padding=ft.Padding(12, 10, 10, 10),
            radius=17,
            height=72,
            on_click=open_contact,
        )

    def _dialog_member_list(self, controls: list[ft.Control]) -> ft.ListView:
        return ft.ListView(height=192, width=max(160, (self.page.width or 390) - 96),
                           spacing=4, scroll=ft.ScrollMode.HIDDEN,
                           build_controls_on_demand=True, controls=controls)

    @feature_action("add_friend")
    def open_add_friend_dialog(self, _: Any = None) -> None:
        # 好友申请与入群查询由表单状态驱动；异步结果须回填发起它的表单。
        scope = self._cache_scope()
        field = self.input_field(
            "好友手机号", prefix_icon=ft.Icons.PERSON_SEARCH_ROUNDED
        )
        status = ft.Text("", size=12, color=self.palette.danger)
        sending_indicator = ft.ProgressRing(width=18, height=18, stroke_width=2, visible=False,
                                            color=self.palette.accent)
        group_preview = ft.Container(visible=False, padding=12, border_radius=16, bgcolor=self.palette.input)
        mode = "friend"
        submitting = False
        group_requesting = False
        sent_targets: set[str] = set()
        sent_groups: set[str] = set()
        pending_list = self._dialog_member_list([])
        pending_list.spacing = 8

        def request_key(record: dict[str, Any]) -> tuple[str, str]:
            return str(record.get("kind") or "friend"), str(record.get("id") or "")

        def render_requests() -> None:
            if scope != self._cache_scope():
                return
            pending_list.controls = []
            for item in self.pending_friend_requests():
                key = request_key(item)
                waiting = row_busy.get(key)
                visuals = {"spinner": ft.ProgressRing(width=18, height=18, stroke_width=2,
                                                       color=self.palette.accent, visible=bool(waiting))}
                async def respond(event: Any, record=dict(item), controls=visuals) -> None:
                    key = request_key(record)
                    is_group_request = record.get("kind") == "group"
                    if (row_busy.get(key) or scope != self._cache_scope()
                            or not any(request_key(r) == key for r in self.pending_friend_requests())):
                        return
                    decision = event.control.data
                    row_busy[key] = decision
                    for button in controls['buttons']:
                        button.disabled = True
                    controls['spinner'].visible = True
                    status.value = ("正在同意入群…" if is_group_request else "正在添加好友…") if decision == "accept" else "正在处理申请…"
                    status.color = self.palette.subtext
                    self.page.update()
                    try:
                        endpoint = "/api/respond_group_request" if is_group_request else "/api/respond_friend_request"
                        result = await self.call_api(self.api.post, endpoint,
                            {"phone": self.phone, "request_id": record['id'], "decision": decision})
                        if scope != self._cache_scope():
                            return
                        state = result.get('state') or ('accepted' if decision == 'accept' else 'rejected')
                        if state == 'accepted':
                            if is_group_request:
                                group = result.get("group")
                                if isinstance(group, dict) and group.get("id"):
                                    self.groups = [dict(group) if str(g.get("id")) == str(group["id"]) else g for g in self.groups]
                                    if not any(str(g.get("id")) == str(group["id"]) for g in self.groups):
                                        self.groups.append(dict(group))
                                    self._queue_cache("contacts", {"friends": self.friends, "groups": self.groups})
                            else:
                                profile = result.get('friend')
                                profile = dict(profile) if isinstance(profile, dict) else {
                                    key: record.get(key) for key in ('phone', 'nickname', 'avatar', 'uid')}
                                if profile.get('phone') and not any(str(f.get('phone')) == str(profile['phone']) for f in self.friends):
                                    self.friends.append(profile)
                                    self._queue_cache("contacts", {"friends": self.friends, "groups": self.groups})
                            if self.active_tab == "chat" and self.active_chat is None:
                                self.render_contact_list(update=False)
                        self._friend_requests = [r for r in self.pending_friend_requests() if request_key(r) != key]
                        self._contacts_local_revision[scope] = self._contacts_local_revision.get(scope, 0) + 1
                        self._queue_cache("friend_requests", {"items": self._friend_requests})
                        self._update_friend_request_badge()
                        status.value = str(result.get("msg") or "已处理")
                        status.color = self.palette.accent
                        self.page.update()
                        self.page.run_task(self.refresh_contacts, True)
                    except ApiError as exc:
                        status.value = str(exc)
                        status.color = self.palette.danger
                    finally:
                        row_busy.pop(key, None)
                        if scope == self._cache_scope():
                            if getattr(self, "_refresh_friend_requests_dialog", None) is render_requests:
                                render_requests()
                            self.page.update()
                visuals['buttons'] = [ft.TextButton("同意", data="accept", on_click=respond, disabled=bool(waiting)),
                                      ft.TextButton("拒绝", data="reject", on_click=respond, disabled=bool(waiting))]
                description = (
                    f"{self._chat_display_name(item)} 申请加入 {item.get('group_name') or '群聊'}（{item.get('group_number') or ''}）"
                    if item.get("kind") == "group" else
                    f"{item.get('nickname') or item.get('phone')} · {item.get('phone')}"
                )
                pending_list.controls.append(ft.Column(tight=True, spacing=2, controls=[
                    ft.Text(description, size=13, color=self.palette.text),
                    ft.Row(controls=[*visuals['buttons'], visuals['spinner']])]))
            pending_list.height = 192 if pending_list.controls else 28
            if not pending_list.controls:
                pending_list.controls = [ft.Text("暂无待处理的好友或入群申请", size=13, color=self.palette.subtext)]
        row_busy = {}
        self._refresh_friend_requests_dialog = render_requests
        render_requests()

        def current_dialog() -> bool:
            return scope == self._cache_scope() and getattr(self, "_refresh_friend_requests_dialog", None) is render_requests

        def search_changed(_: Any = None) -> None:
            if (current_dialog() and mode == "group"
                    and (group_preview.visible or group_preview.content is not None)):
                group_preview.visible = False
                group_preview.content = None
                group_preview.update()

        field.on_change = search_changed

        def show_group_preview(group: dict[str, Any]) -> None:
            number = str(group.get("group_number") or "")
            member = bool(group.get("is_member"))
            already_sent = number in sent_groups

            async def apply(event: Any) -> None:
                nonlocal group_requesting
                if (submitting or group_requesting or not current_dialog() or mode != "group"
                        or not group_preview.visible or group_preview.content is not preview_content):
                    return
                button = event.control
                if button.disabled or member or number in sent_groups:
                    return
                group_requesting = True
                button.disabled = True
                button.content = "发送中…"
                sending_indicator.visible = True
                status.value = "正在发送入群申请…"
                status.color = self.palette.subtext
                self.page.update()
                try:
                    result = await self.call_api(self.api.request_group_join, self.phone, number)
                    if not current_dialog():
                        return
                    sent_groups.add(number)
                    button.content = "已在群内" if result.get("state") == "member" else "已申请"
                    status.value = str(result.get("msg") or "入群申请已发送，等待群主处理")
                    status.color = self.palette.accent
                    self.page.update()
                    self.page.run_task(self.refresh_contacts, True)
                except ApiError as exc:
                    if current_dialog():
                        status.value = str(exc)
                        status.color = self.palette.danger
                        button.disabled = False
                        button.content = "申请入群"
                finally:
                    group_requesting = False
                    sending_indicator.visible = False
                    if current_dialog():
                        self.page.update()

            join_button = ft.TextButton("已在群内" if member else "已申请" if already_sent else "申请入群",
                                        disabled=member or already_sent, on_click=apply)
            preview_content = ft.Row(spacing=10, controls=[
                self.avatar(str(group.get("name") or "群聊"), str(group.get("avatar") or ""), radius=23, is_group=True),
                ft.Container(expand=True, content=ft.Column(tight=True, spacing=4, controls=[
                    ft.Text(str(group.get("name") or "群聊"), size=14, color=self.palette.text,
                            weight=ft.FontWeight.W_600, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(f"群号 {number} · {group.get('member_count', 0)}人", size=11, color=self.palette.subtext),
                ])), join_button,
            ])
            group_preview.content = preview_content
            group_preview.visible = True

        def switch_mode(event: Any) -> None:
            nonlocal mode
            if submitting or group_requesting or not current_dialog():
                return
            mode = str(event.control.data)
            field.hint_text = "群号" if mode == "group" else "好友手机号"
            field.value = ""
            status.value = ""
            group_preview.visible = False
            group_preview.content = None
            add_button.content = "搜索" if mode == "group" else "添加"
            for button in mode_row.controls:
                button.style = ft.ButtonStyle(
                    color=self.palette.accent if button.data == mode else self.palette.subtext,
                    overlay_color="#00000000" if self.liquid_ui else None)
            self.page.update()

        mode_row = ft.Row(spacing=8, controls=[
            ft.TextButton("添加好友", data="friend", on_click=switch_mode, style=ft.ButtonStyle(color=self.palette.accent)),
            ft.TextButton("搜索群聊", data="group", on_click=switch_mode, style=ft.ButtonStyle(color=self.palette.subtext)),
        ])

        async def confirm(_: Any = None) -> None:
            nonlocal submitting
            if submitting or group_requesting or not current_dialog():
                return
            target = str(field.value or "").strip()
            if not target:
                status.value = "请输入群号" if mode == "group" else "请输入手机号"
                self.page.update()
                return
            if mode == "group" and not re.fullmatch(r"[1-9][0-9]{6}", target):
                status.value = "请输入7位数字群号"
                status.color = self.palette.danger
                self.page.update()
                return
            if mode == "friend" and target in sent_targets:
                status.value = "好友申请已发送，等待对方同意"
                status.color = self.palette.accent
                self.page.update()
                return
            try:
                submitting = True
                add_button.disabled = True
                add_button.content = "搜索中…" if mode == "group" else "发送中…"
                sending_indicator.visible = True
                status.value = "正在搜索群聊…" if mode == "group" else "正在发送好友申请…"
                status.color = self.palette.subtext
                group_preview.visible = False
                self.page.update()
                if mode == "group":
                    result = await self.call_api(self.api.search_group, self.phone, target)
                    if not current_dialog() or str(field.value or "").strip() != target:
                        return
                    group = result.get("group")
                    if not isinstance(group, dict) or not group.get("group_number"):
                        raise ApiError("未找到该群聊")
                    show_group_preview(group)
                    status.value = "你已在该群聊中" if group.get("is_member") else "找到群聊，点击申请入群"
                    status.color = self.palette.accent
                    self.page.update()
                    return
                result = await self.call_api(self.api.add_friend, self.phone, target)
                if scope != self._cache_scope():
                    return
                sent_targets.add(target)
                status.value = str(result.get("msg") or "好友申请已发送，等待对方同意")
                status.color = self.palette.accent
                self.page.update()
                self.page.run_task(self.refresh_contacts, True)
            except ApiError as exc:
                if current_dialog() and (mode != "group" or str(field.value or "").strip() == target):
                    status.value = str(exc)
                    status.color = self.palette.danger
            finally:
                submitting = False
                add_button.disabled = False
                add_button.content = "搜索" if mode == "group" else "添加"
                sending_indicator.visible = False
                if scope == self._cache_scope():
                    self.page.update()

        add_button = ft.TextButton("添加", on_click=confirm)
        self.show_dialog(
            "添加好友与群聊",
            ft.Column(tight=True, spacing=10, controls=[mode_row, field, status, group_preview,
                ft.Text("好友申请 / 入群申请", weight=ft.FontWeight.W_700), pending_list, sending_indicator]),
            [
                ft.TextButton("取消", on_click=lambda _: self.close_dialog()),
                add_button,
            ],
            scrollable=True,
            floating_actions=True,
        )
        self.page.run_task(self.refresh_contacts, True)

    @feature_action("create_group")
    def open_create_group_dialog(self, _: Any = None) -> None:
        # 在当前好友集合上收集建群选择，提交仍走 ApiClient；界面风格不影响成员数据。
        if getattr(self, "_creating_group", False):
            return
        if not self.friends:
            self.show_snack("请先添加好友，再创建群聊", True)
            return
        group_name = self.input_field(
            "群聊名称", prefix_icon=ft.Icons.DRIVE_FILE_RENAME_OUTLINE_ROUNDED
        )
        checks: list[tuple[str, ft.Checkbox]] = []
        chooser_controls: list[ft.Control] = []
        for friend in self.friends:
            phone = str(friend.get("phone") or "")
            name = self._chat_display_name(friend)
            checkbox = ft.Checkbox(
                value=False,
                active_color=self.palette.accent,
                label=ft.Row(
                    controls=[
                        self.avatar(name, str(friend.get("avatar") or ""), radius=19),
                        ft.Column(
                            tight=True,
                            spacing=0,
                            controls=[
                                ft.Text(name, size=14, color=self.palette.text),
                            ],
                        ),
                    ],
                    spacing=9,
                ),
            )
            checks.append((phone, checkbox))
            choice = ft.Container(
                height=60,
                padding=ft.Padding(6, 4, 10, 4),
                border_radius=12,
                bgcolor="#00000000",
                # 整行统一接收点击，方框本身不再重复切换一次。
                content=ft.Container(ignore_interactions=True, content=checkbox),
            )

            def toggle_member(_: Any, box=checkbox, row=choice) -> None:
                box.value = not bool(box.value)
                row.bgcolor = _with_opacity(0.10, self.palette.accent) if box.value else "#00000000"
                row.update()

            choice.on_click = toggle_member
            chooser_controls.append(choice)
        status = ft.Text("", size=12, color=self.palette.danger)

        submitted = False
        async def confirm(_: Any = None) -> None:
            nonlocal submitted
            if submitted or getattr(self, "_creating_group", False):
                return
            selected = [phone for phone, checkbox in checks if checkbox.value]
            if not selected:
                status.value = "请至少选择一位好友"
                status.update()
                return
            submitted = True
            self._creating_group = True
            create_button.disabled = True
            create_button.content = "正在创建…"
            cancel_button.disabled = True
            self.page.update()
            created = False
            try:
                await self.call_api(
                    self.api.create_group,
                    self.phone,
                    group_name.value.strip() or "群聊",
                    selected,
                )
                created = True
                self.close_dialog()
                self.contact_mode = "groups"
                self.show_snack("群聊创建成功")
                await self.refresh_contacts(False)
                self.show_primary("chat", animate=False)
            except ApiError as exc:
                status.value = str(exc)
                if not created:
                    status.update()
            finally:
                self._creating_group = False
                # 成功后旧弹窗排队中的点击也不能再次提交。
                if not created:
                    submitted = False
                    create_button.disabled = False
                    create_button.content = "创建"
                    cancel_button.disabled = False
                    self.page.update()

        create_button = ft.TextButton("创建", on_click=confirm)
        cancel_button = ft.TextButton("取消", on_click=lambda _: self.close_dialog())
        self.show_dialog(
            "创建群聊",
            ft.Column(
                tight=True,
                spacing=10,
                controls=[
                    group_name,
                    ft.Text("选择群成员", size=13, color=self.palette.subtext),
                    self._dialog_member_list(chooser_controls),
                    status,
                ],
            ),
            [
                cancel_button,
                create_button,
            ],
            scrollable=True,
            floating_actions=True,
        )

    @feature_action("friends")
    def open_user_profile(self, friend: dict[str, Any]) -> None:
        # 资料页以打开时的联系人为目标；好友关系变化同步到主列表与密聊成员快照。
        phone = str(friend.get("phone") or "")
        profile_scope = self._cache_scope()
        ban_label = ft.Text("", size=13, color=self.palette.danger, visible=False)
        name = str(friend.get("nickname") or phone)
        is_friend = any(
            str(item.get("phone") or "") == phone for item in self.friends
        )

        def start_private_chat(_: Any = None) -> None:
            if (
                self.active_chat
                and self.active_chat.get("type") == "friend"
                and str(self.active_chat.get("id") or "") == phone
            ):
                self.go_back()
                return
            self.return_to_primary("chat", animate=False)
            self.open_chat(friend, False)

        deleted = False
        async def delete_friend(_: Any = None) -> None:
            nonlocal deleted
            token = (profile_scope, "friend", phone)
            if deleted or token in self._contact_removals or profile_scope != self._cache_scope():
                return
            self._contact_removals.add(token)
            progress = None
            error = None
            try:
                progress = self._show_removal_progress("好友删除中")
                await asyncio.sleep(0)
                await self.call_api(self.api.delete_friend, self.phone, phone)
                deleted = True
                if profile_scope != self._cache_scope():
                    return
                self._private_chat.drop_friend(phone)
                self._contacts_local_revision[profile_scope] = self._contacts_local_revision.get(profile_scope, 0) + 1
                await self.refresh_contacts(True)
            except ApiError as exc:
                error = exc
            finally:
                if progress is not None:
                    self._close_removal_progress(progress)
                self._contact_removals.discard(token)
            if profile_scope == self._cache_scope():
                if error is not None:
                    self.show_snack(str(error), True)
                elif deleted:
                    self.return_to_primary("chat", animate=False)
                    self.show_snack("已删除好友")

        def confirm_delete(_: Any = None) -> None:
            self.show_dialog(
                "删除好友",
                ft.Text(f"确定从好友列表中删除“{name}”吗？", color=self.palette.text),
                [
                    ft.TextButton("取消", on_click=lambda __: self.close_dialog()),
                    ft.TextButton("删除", on_click=delete_friend),
                ],
            )

        actions: list[ft.Control] = []
        if phone and phone not in {self.phone, AI_ID}:
            actions.append(
                self.primary_button(
                    "发送消息",
                    start_private_chat,
                    icon=ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED,
                    expand=True,
                )
            )
        if is_friend and phone not in {self.phone, AI_ID}:
            if self._private_chat.supported and self.feature_enabled("private_chat"):
                def profile_current():
                    return (not self._stopped and profile_scope == self._cache_scope() and self._secondary_stack
                            and self._secondary_stack[-1] is profile_entry and not profile_entry.get("closing"))

                async def invite_encrypted(_):
                    if ban_label.visible:
                        self.show_snack("该好友已被封禁，暂时无法发起密聊。", True)
                        return
                    await self._private_chat.invite(phone, profile_current)

                actions.append(self.card(ft.Column(tight=True, spacing=4, controls=[
                    ft.Text("临时加密聊天", size=15, weight=ft.FontWeight.W_600, color=self.palette.text),
                    ft.Text("可先接通语音，再打开密聊核对安全码；离开密聊画面会结束会话。", size=12, color=self.palette.subtext),
                ]), on_click=invite_encrypted, padding=14, radius=16))
            actions.append(
                self.card(
                    ft.Row(
                        alignment=ft.MainAxisAlignment.CENTER, spacing=8,
                        controls=[
                            ft.Icon(ft.Icons.PERSON_REMOVE_OUTLINED, size=19, color=self.palette.danger),
                            ft.Text("删除好友", size=14, color=self.palette.danger),
                        ],
                    ),
                    on_click=confirm_delete, height=48, padding=12, radius=16,
                    border_color=_with_opacity(0.20, self.palette.danger),
                )
            )

        async def preview_avatar(_: Any = None) -> None:
            await self.preview_avatar_photo(self.api.absolute_media_url(friend.get("avatar")))

        identity = self.card(
            ft.Column(
                tight=True, spacing=12,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.GestureDetector(
                        on_long_press=preview_avatar,
                        content=self.avatar(name, str(friend.get("avatar") or ""), radius=44),
                    ),
                    ft.Text(
                        name, size=23, weight=ft.FontWeight.W_700,
                        color=self.palette.text, text_align=ft.TextAlign.CENTER,
                        max_lines=2, overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Text(f"账号  {phone}", size=13, color=self.palette.subtext),
                ],
            ),
            padding=26, radius=24,
        )
        identity.gradient = ft.LinearGradient(
            begin=ft.Alignment.TOP_LEFT, end=ft.Alignment.BOTTOM_RIGHT,
            colors=[_mix_hex(self.palette.card, self.palette.accent, 0.075), self.palette.card],
        )
        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    self.page_header("用户详情", back=self.go_back),
                    ft.Container(
                        expand=True,
                        padding=16,
                        content=ft.Column(
                            scroll=ft.ScrollMode.AUTO,
                            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                            controls=[
                                identity,
                                ban_label,
                                *([self.wallpaper_settings_card(phone)] if phone and phone != self.phone and phone != AI_ID
                                  and (is_friend or (self.active_chat and self.active_chat.get("type") == "friend"
                                       and str(self.active_chat.get("id")) == phone)) else []),
                                *actions,
                            ],
                        ),
                    ),
                ],
            ),
        )
        # 用户详情展示本机为该好友设置的聊天背景，不继承首页照片。
        profile_background = ft.Container(
            expand=True, bgcolor=self.palette.bg, ignore_interactions=True,
            content=self._wallpaper_art(self._wallpaper_path(phone), chat=True) if phone else None,
        )
        self._profile_chat_wallpaper = (profile_scope, phone, profile_background)
        view.bgcolor = "#00000000"
        profile_canvas = ft.Stack(expand=True, fit=ft.StackFit.EXPAND, controls=[
            profile_background, ft.SafeArea(content=view, expand=True)])
        profile_canvas._scene_wallpaper_path = self._wallpaper_path(phone) if phone else ""
        profile_canvas._scene_wallpaper_friend_id = phone or ""
        self.show_secondary(
            profile_canvas,
            origin=ft.Alignment(0.78, -0.88),
            kind="profile",
        )
        profile_entry = self._secondary_stack[-1] if self._secondary_stack else None
        async def refresh_public_ban() -> None:
            try:
                result = await self.call_api(self.api.profile, phone)
                if (profile_scope != self._cache_scope() or not self._secondary_stack
                        or self._secondary_stack[-1] is not profile_entry or profile_entry.get("closing")):
                    return
                ban = result.get("public_ban")
                ban_label.value = str(ban.get("message") or "该用户已被封禁") if isinstance(ban, dict) else ""
                ban_label.visible = bool(ban_label.value)
                ban_label.update()
            except ApiError:
                pass
        if phone and phone not in {self.phone, AI_ID}:
            self.page.run_task(refresh_public_ban)

    # ---------------------------- 聊天详情 ----------------------------
    @feature_action("chat")
    def open_chat(self, item: dict[str, Any], is_group: bool | None = None, *, flight_id: str = "") -> None:
        # 冻结目标房间，优先使用有限预览并安排完整历史读取；新 epoch 隔离旧房间请求和输入。
        if is_group is None:
            is_group = bool(item.get("id") and not item.get("phone"))
        if not self.feature_enabled("groups" if is_group else "friends"):
            return
        if (flight_id and (self._secondary_stack or self.active_tab != "chat"
                or flight_id != self._chat_avatar_flight_id(item, is_group))):
            flight_id = ""
        target_id = str(item.get("id") if is_group else item.get("phone") or "")
        name = str(item.get("name") or "群聊") if is_group else self._chat_display_name(item)
        self.active_chat = {
            "id": target_id,
            "name": name,
            "type": "group" if is_group else "friend",
            "avatar": str(item.get("avatar") or ""),
            "raw": dict(item),
        }
        self.active_group_info = dict(item) if is_group else None
        # 打开会话时会遇到三份不同时间的数据：磁盘历史、预热的尾部预览、尚未写完的本机消息。
        # 先用已有数据出首屏，再由 _load_chat_cache 合并。不能拿首屏的长度推断历史总量。
        scope, cache_key = self._cache_scope(), self._chat_cache_key(self.active_chat)
        self._performance.note_chat(scope, cache_key)
        pending = self._chat_cache_pending.get((scope, cache_key))
        previous_loading = self._chat_cache_loading
        if previous_loading is not None:
            previous_loading["host"] = None  # Unsaved bytes do not retain a closed control tree.
        cached = self._performance.take_chat(scope, cache_key)
        prepared = cached is not None
        deferred = cached is None and (
            self._native_scene_motion or (self.liquid_ui and self._liquid_native_page_motion)
        )
        if cached is None:
            if deferred:
                cached = {}
            elif pending:
                try:
                    cached = self.store.read_cache(scope, cache_key, raise_errors=True)
                except (OSError, sqlite3.Error, ValueError, TypeError):
                    cached, deferred = {}, True  # Keep unread history protected on recovery too.
            else:
                cached = self.store.read_cache(scope, cache_key)
        deferred = deferred or bool(cached.get("_partial"))
        if pending and isinstance(pending.get("value"), bytes):
            retained = marshal.loads(pending["value"])
            cached = dict(cached)
            offset = max(0, int(cached.get("_history_count") or 0)
                         - len(self._cached_records(cached.get("messages")))) if cached.get("_partial") else 0
            recent = self._cached_records(cached.get("messages"))
            retained_records = self._cached_records(retained.get("messages"))
            recent_keys = {self._message_cache_id(message): index for index, message in enumerate(recent)}
            overlap = next(((index, recent_keys[self._message_cache_id(message)])
                            for index, message in enumerate(retained_records)
                            if self._message_cache_id(message) in recent_keys), None)
            if cached.get("_partial") and overlap and overlap[0] > 0 and overlap[1] == 0:
                # The immutable pending snapshot can contain an older prefix
                # trimmed from the 30-message memory copy. Keep chronology.
                cached["messages"] = self._merge_outgoing_records(retained_records, recent)
                offset = max(0, offset - overlap[0])
            else:
                cached["messages"] = self._merge_outgoing_records(recent, retained_records)
            deleted = pending.get("deleted", set())
            cached["messages"] = [message for message in cached["messages"]
                                  if self._message_cache_id(message) not in deleted]
            cached["_history_count"] = offset + len(cached["messages"])
            try:
                cached["next_index"] = max(int(cached.get("next_index") or 0), int(retained.get("next_index") or 0))
            except (TypeError, ValueError):
                pass
        self.chat_messages = self._cached_records(cached.get("messages"))
        room = self._outgoing_room(self.active_chat, self._cache_scope())
        live = self._outgoing_records.get(room, {})
        for message in self.chat_messages:
            if (message.get("_send_state") == "sending" and message.get("client_message_id") not in live
                    and (*room, message.get("client_message_id")) not in self._sending_ids):
                message.update(_send_state="failed", _send_error="发送未确认，点击重试")
        if live:
            self.chat_messages = self._merge_outgoing_records(self.chat_messages, live.values())
        try:
            self.chat_next_index = max(0, int(cached.get("next_index") or 0))
        except (TypeError, ValueError):
            self.chat_next_index = 0
        self._last_chat_anchor_key = ""
        self._chat_bubble_cache = {}
        # 预览中第 0 条很可能是完整历史的第几百条。保留前面省略的条数，恢复完整历史后
        # render_chat_messages 仍能为同一条尾部消息构造相同的滚动锚点。
        self._chat_record_offset = max(0, int(cached.get("_history_count") or len(self.chat_messages))
                                       - len(self.chat_messages)) if deferred else 0
        self._chat_window_start = max(0, len(self.chat_messages) - 80)
        self._chat_older_control = None
        self.pending_mentions.clear()
        self.chat_epoch += 1
        loading = (pending or dict(scope=scope, name=cache_key, dirty=False)) if deferred else None
        if loading is not None:
            loading.update(epoch=self.chat_epoch, host=None,
                           history_count=int(cached.get("_history_count") or len(self.chat_messages)))
        elif not prepared:
            self._performance.remember_chat(scope, cache_key, cached)
        self._chat_cache_loading = loading
        view = self.build_chat_detail(flight_id=flight_id)
        if loading is not None:
            loading["host"] = self.chat_list
        # The new liquid scene is normalized once by show_secondary below.
        # Normalizing every bubble here as well walks the whole history twice
        # before the native opening animation can even start.
        if loading is not None and not self.chat_messages:
            # The shell opens immediately. Do not flash a loading/empty-state
            # page between the contact row and messages from local storage.
            self.chat_list.controls = []
        else:
            self.render_chat_messages(normalize=not self.liquid_ui)
        self.show_secondary(
            view,
            origin=ft.Alignment(-0.72, -0.18),
            kind="chat",
            flight_id=flight_id,
        )
        if pending and loading is None:
            self._save_current_chat()
        epoch = self.chat_epoch
        self.page.run_task(self.chat_poll_loop, epoch, loading)

    def build_chat_detail(self, *, flight_id: str = "") -> ft.Control:
        # 建立消息列表、输入器、附件入口和返回行为；原生输入器需通过能力探测才挂载。
        chat = self.active_chat or {}
        self._chat_status = self._sync_status()
        # Let the capsule grow with Android's font scale instead of clipping
        # the name/status to a fixed-height bar.
        self._chat_status.height = None
        self._chat_status.alignment = ft.MainAxisAlignment.START
        self._chat_status.controls[1].expand = True
        self._chat_status.controls[1].max_lines = 1
        self._chat_status.controls[1].overflow = ft.TextOverflow.ELLIPSIS
        is_group = chat.get("type") == "group"
        wallpaper = (self._wallpaper_path() if self.millennium_ui else
                     "" if is_group else self._wallpaper_path(str(chat.get("id") or "")))
        self._chat_wallpaper_layer = ft.Container(
            left=0, top=0, right=0, bottom=0, ignore_interactions=True,
            bgcolor=self.palette.bg,
            content=self._wallpaper_art(wallpaper, chat=True),
        )
        info_callback = (
            (lambda _: self.open_group_settings(dict(chat.get("raw") or {})))
            if is_group
            else (lambda _: self.open_user_profile(dict(chat.get("raw") or {})))
        )
        self._chat_title = ft.Text(str(chat.get("name") or "聊天"), size=18,
                                   weight=ft.FontWeight.W_700, color=self.palette.text,
                                   max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)

        def capsule(content: ft.Control, **options: Any) -> ft.Container:
            # Only the four fixed chrome surfaces sample the background. The
            # scrolling conversation keeps ordinary, cacheable message planes.
            paint = dict(border_radius=27, bgcolor=_with_opacity(
                .88 if self.dark else .90, "#212730" if self.dark else "#FFFFFF"),
                border=ft.Border.all(.7, _with_opacity(.12 if self.dark else .65, "#FFFFFF")))
            paint.update(options)
            if self.liquid_ui:
                return liquid_design.liquid_surface(self, content, role="chat_chrome",
                    blur_radius=8, lens_height=7, lens_amount=9, **paint)
            result = ft.Container(content=content, **paint)
            if self.millennium_ui:
                result._millennium_role = "chat-chrome"
            return result

        def header_action(icon: Any, action: Callable[..., Any], tooltip: str) -> ft.Container:
            surface = capsule(ft.Icon(icon, size=25, color=self.palette.text),
                width=52, height=54, alignment=ft.Alignment.CENTER, tooltip=tooltip)
            if self.liquid_ui:
                surface.interactive = True
            return self._press_feedback(surface, action)

        self._chat_header_avatar = ft.Container(
            width=40, height=40,
            content=self.avatar(str(chat.get("name") or "聊天"), str(chat.get("avatar") or ""),
                                radius=20, is_group=is_group))
        identity = capsule(
            ft.Row(spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=[
                liquid_design.chat_avatar_anchor(self._chat_header_avatar, flight_id, destination=True),
                ft.Column(expand=True, tight=True, spacing=0,
                    alignment=ft.MainAxisAlignment.CENTER,
                    controls=[self._chat_title, self._chat_status]),
            ]), expand=True, padding=ft.Padding(6, 7, 12, 7),
            data="chat-header-identity")
        header = ft.Container(data="chat-floating-header", padding=ft.Padding(10, 8, 10, 8),
            content=ft.Row(spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=[
                header_action(ft.Icons.ARROW_BACK_ROUNDED, self.go_back, "返回"),
                identity,
                header_action(ft.Icons.GROUPS_OUTLINED if is_group else ft.Icons.PERSON_OUTLINE_ROUNDED,
                              info_callback, "群设置" if is_group else "好友详情"),
            ]))

        self.chat_list = ft.ListView(
            expand=True,
            # 从消息底部建立懒布局，首次挂载直接显示最新消息，
            # 不依赖长列表尚未测量完整时的 maxScrollExtent。
            reverse=True,
            spacing=8,
            padding=ft.Padding(12, 10, 12, 12),
            auto_scroll=False,
            build_controls_on_demand=True,
            cache_extent=600,
            controls=[
                self.empty_state(
                    ft.Icons.CHAT_BUBBLE_OUTLINE_ROUNDED,
                    "正在连接会话",
                    "消息马上就来",
                    expand=False,
                )
            ],
        )
        # 即使已安装新版原生输入器，发送入口也从 chat_input 获取草稿。改文字、选区或语音
        # 转写时还要看 jimi_chat_composer 的双向事件，避免把较早的 Python 值覆盖到刚输入的字上。
        self.chat_input = ft.TextField(
            hint_text="输入消息…",
            multiline=True,
            min_lines=1,
            max_lines=5,
            shift_enter=True,
            border=ft.InputBorder.NONE,
            border_radius=24,
            bgcolor="#00000000",
            color=self.palette.text,
            cursor_color=self.palette.accent,
            hint_style=ft.TextStyle(color=self.palette.subtext, size=14),
            content_padding=ft.Padding(2, 11, 2, 11),
            on_submit=self.send_chat_message,
            on_selection_change=self._chat_composer.remember_selection,
            expand=True,
        )
        self.chat_input._millennium_role = "chat-input"

        def inline_action(icon: Any, action: Callable[..., Any], tooltip: str,
                          *, send: bool = False) -> ft.IconButton:
            button = ft.IconButton(icon=icon, icon_size=24, width=44, height=44,
                padding=9, icon_color=self.palette.on_accent if send else self.palette.subtext,
                bgcolor=self.palette.accent if send else "#00000000",
                style=ft.ButtonStyle(shape=ft.CircleBorder(),
                    overlay_color=_with_opacity(.08, "#FFFFFF" if send else self.palette.text)),
                tooltip=tooltip, on_click=action)
            button._millennium_role = "chat-inline-action"
            return button

        if self.feature_enabled("send_messages"):
            image_button = inline_action(ft.Icons.IMAGE_OUTLINED, self.open_chat_image_options, "发送图片")
            composer_buttons: list[ft.Control] = [self.feature_control("chat_images", image_button)]
            if is_group:
                composer_buttons.append(
                    inline_action(ft.Icons.ALTERNATE_EMAIL_ROUNDED, self.open_mention_dialog, "@ 群成员")
                )
            composer_buttons.extend([
                self.chat_input,
                inline_action(ft.Icons.SEND_ROUNDED, self.send_chat_message, "发送", send=True),
            ])
            composer_content = (
                self._chat_composer.build(self.chat_input,
                    inline_action(ft.Icons.ALTERNATE_EMAIL_ROUNDED, self.open_mention_dialog, "@ 群成员")
                    if is_group else None)
                if self._chat_composer.ready else ft.Row(controls=composer_buttons, spacing=2,
                    vertical_alignment=ft.CrossAxisAlignment.END)
            )
            if not self._chat_composer.ready:
                self._chat_composer.detach()
                self._chat_composer.legacy_image_button = image_button
            composer = ft.Container(
                data="chat-floating-composer", padding=ft.Padding(10, 6, 10, 10),
                content=capsule(composer_content,
                    padding=5, border_radius=28, data="chat-composer-capsule"),
            )
        else:
            # SafeArea requires a visible child, even for a read-only chat.
            # Keep only its system inset; unmount input/voice and prevent avatar
            # mentions from focusing a field that is no longer on the page.
            self._chat_composer.detach()
            self.chat_input = None
            composer = ft.Container(height=0, data="chat-floating-composer")
        if self._floating_chat_ready:
            # Native automatic SliverPadding reserves only the settled ends of
            # the conversation. Its viewport can still scroll BEHIND both bars.
            self.chat_list.padding = None
            foreground = liquid_design.floating_chat_type()(expand=True,
                content=self.chat_list,
                header=ft.SafeArea(content=header, expand=False, avoid_intrusions_bottom=False),
                composer=ft.SafeArea(content=composer, expand=False, avoid_intrusions_top=False))
        else:
            # Older renderers can't decode the new native layout. Keep their
            # existing usable input/history while they wait for a rebuilt APK.
            foreground = ft.SafeArea(expand=True,
                content=ft.Column(expand=True, spacing=0, controls=[header, self.chat_list, composer]))
        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            # One retained wallpaper spans the gaps around the floating bars.
            # Only the foreground avoids system intrusions; the wallpaper is
            # continuous behind the camera, floating controls and conversation.
            content=ft.Stack(expand=True, fit=ft.StackFit.EXPAND, controls=[
                self._chat_wallpaper_layer,
                foreground,
            ]),
        )
        view._scene_wallpaper_path = wallpaper
        view._scene_wallpaper_friend_id = "" if is_group else str(chat.get("id") or "")
        view._scene_wallpaper_layer = self._chat_wallpaper_layer
        return view

    async def _load_chat_cache(self, epoch: int, loading: dict[str, Any]) -> bool:
        # 同一房间锁覆盖读取与合并；冷加载失败时禁止网络尾部覆盖旧历史，离开房间仍可把待发记录写回原账号。
        scope, name, host = loading["scope"], loading["name"], loading["host"]

        def current() -> bool:
            return (not self._stopped and epoch == self.chat_epoch
                    and scope == self._cache_scope() and host is self.chat_list
                    and self.active_chat is not None
                    and self._chat_cache_key(self.active_chat) == name
                    and self._chat_cache_loading is loading)

        def read_failed() -> bool:
            loading["failed"] = True
            if current() and not self._cache_warning_shown:
                self._cache_warning_shown = True
                self.show_snack("本地记录读取失败，消息暂未保存，请检查存储空间", True)
            return current()

        # Writers retire successful outgoing overlays under this same lock.
        # Reading and merging in one lease cannot miss a just-retired reply.
        async with self._local_cache_lock(scope, name):
            try:
                cached = await asyncio.to_thread(self.store.read_cache, scope, name, raise_errors=True)
            except (OSError, sqlite3.Error, ValueError, TypeError):
                # Keep writes gated until the previous on-disk history can be read;
                # a network tail alone must never replace unread older messages.
                return read_failed()
            if (not isinstance(cached, dict) or not isinstance(cached.get("messages", []), list)
                    or any(not isinstance(message, dict) for message in cached.get("messages", []))):
                return read_failed()
            loading["failed"] = False
            _, kind, target = name.split(":", 2)
            room = (scope, kind, target)
            records = self._cached_records(cached.get("messages"))
            live = self._outgoing_records.get(room, {})
            for message in records:
                client_id = message.get("client_message_id")
                if (message.get("_send_state") == "sending" and client_id not in live
                        and (*room, client_id) not in self._sending_ids):
                    message.update(_send_state="failed", _send_error="发送未确认，点击重试")
            try:
                next_index = max(0, int(cached.get("next_index") or 0))
            except (TypeError, ValueError):
                next_index = 0
            deferred_payload = loading.get("value")
            deferred_value = deferred_payload
            if isinstance(deferred_value, bytes):
                deferred_value = marshal.loads(deferred_value)
            if isinstance(deferred_value, dict):
                records = self._merge_outgoing_records(records, self._cached_records(deferred_value.get("messages")))
                try:
                    next_index = max(next_index, int(deferred_value.get("next_index") or 0))
                except (TypeError, ValueError):
                    pass
            if current() and await self._wait_chat_transition(epoch) and current():
                # New messages can arrive while native entry is settling.
                # The current UI already includes every retained pending snapshot.
                records = self._merge_outgoing_records(records, self.chat_messages)
                records = self._merge_outgoing_records(records, self._outgoing_records.get(room, {}).values())
                deleted = loading.get("deleted", set())
                records = [message for message in records if self._message_cache_id(message) not in deleted]
                visible_count = max(30, len(self.chat_messages) - self._chat_window_start)
                self.chat_messages = records
                self.chat_next_index = max(next_index, self.chat_next_index)
                self._chat_record_offset = 0
                self._chat_window_start = max(0, len(records) - (visible_count if host.controls else 80))
                self._chat_cache_loading = None
                self._performance.remember_chat(scope, name, {
                    "messages": records, "next_index": self.chat_next_index})
                self.render_chat_messages()
                from jimi_personalization import record_chat
                record_chat(self, self.active_chat, records)
                if loading["dirty"]:
                    self._chat_cache_pending[(scope, name)] = loading
                    self._save_current_chat()
                return True
            # A read may finish after this room/account was closed. Persist its
            # deferred sends to the original scope, never to the new UI's history.
            if loading["dirty"]:
                latest = loading.get("value")
                if isinstance(latest, bytes) and latest is not deferred_payload:
                    deferred_value = marshal.loads(latest)
                    records = self._merge_outgoing_records(records, self._cached_records(deferred_value.get("messages")))
                    try:
                        next_index = max(next_index, int(deferred_value.get("next_index") or 0))
                    except (TypeError, ValueError):
                        pass
                records = self._merge_outgoing_records(records, self._outgoing_records.get(room, {}).values())
                deleted = loading.get("deleted", set())
                records = [message for message in records if self._message_cache_id(message) not in deleted]
                payload = marshal.dumps({"messages": records, "next_index": next_index})
                loading["value"] = payload
                self._chat_cache_pending[(scope, name)] = loading
                self.page.run_task(self._write_local_cache, scope, name,
                                   payload,
                                   time.time_ns(), None, self._outgoing_cache_snapshot(scope, name))
            if self._chat_cache_loading is loading and loading["epoch"] == epoch:
                self._chat_cache_loading = None
            return False

    async def chat_poll_loop(self, epoch: int, loading: dict[str, Any] | None = None) -> None:
        # 先呈现本地记录再联网；AI 占位会原地更新，因此有占位时要刷新尾部而非只追新增游标。
        if loading is None:
            candidate = self._chat_cache_loading
            if (candidate is not None and candidate["host"] is self.chat_list
                    and candidate["scope"] == self._cache_scope() and self.active_chat
                    and candidate["name"] == self._chat_cache_key(self.active_chat)):
                loading = candidate
                loading["epoch"] = epoch  # Resume a read interrupted by app backgrounding.
        if loading is not None and not await self._load_chat_cache(epoch, loading):
            return
        # 本地记录先呈现并定位末尾，不等网络超时。
        if self.chat_messages and await self._wait_chat_transition(epoch):
            await self._scroll_chat_to_latest(instant=True)
        if self._stopped or epoch != self.chat_epoch or self.active_chat is None:
            return
        self._chat_has_more = False
        await self.load_chat_messages(
            epoch, initial=self.chat_next_index == 0, force_bottom=True,
        )
        while (
            not self._stopped
            and self.active_chat is not None
            and epoch == self.chat_epoch
        ):
            await asyncio.sleep(2.2)
            if self._stopped or epoch != self.chat_epoch or self.active_chat is None:
                return
            loading = self._chat_cache_loading
            if loading is not None and not await self._load_chat_cache(epoch, loading):
                return
            # AI 占位消息是在原记录上就地改写的，不会增加 next_index。
            # 只要仍有“正在哈气中”，就刷新尾部记录以拿到完成后的同 ID 消息。
            has_ai_placeholder = any(
                str(item.get("type") or "") == "ai_typing"
                for item in self.chat_messages
            )
            await self.load_chat_messages(
                epoch, initial=has_ai_placeholder and not self._chat_has_more,
                force_bottom=False
            )

    async def load_chat_messages(
        self, epoch: int, *, initial: bool, force_bottom: bool
    ) -> None:
        # 按消息标识合并增量、撤回与发送确认；旧 epoch 或 scope 的响应不能改变当前列表。
        chat = self.active_chat
        if not chat or epoch != self.chat_epoch or epoch in self._chat_fetching:
            return
        self._chat_fetching.add(epoch)
        status = self._chat_status
        scope, phone = self._cache_scope(), self.phone
        notice = self._begin_sync_notice(scope, status, "正在获取最新消息…")
        failed = False
        try:
            messages, next_index = await self.call_api(
                self.api.get_messages,
                phone,
                str(chat["id"]),
                str(chat["type"]),
                None if initial else self.chat_next_index,
                300,
                initial,
            )
            if not await self._wait_chat_transition(epoch):
                return
            if scope != self._cache_scope():
                return
            self._received_sync_notice(notice)
            # 刷新尾部用于替换同 ID 的 AI 占位消息，绝不删除较早的本地历史。
            previous_count = len(self.chat_messages)
            changed = False
            known = ({self._message_cache_id(m): i for i, m in enumerate(self.chat_messages)}
                     if messages else {})
            appended: list[dict[str, Any]] = []
            room = self._outgoing_room(chat, scope)
            for message in messages:
                message = dict(message)
                # 撤回补丁可能针对本机从没加载过的早期消息。这种补丁只允许原位替换，不能插到列表末尾。
                # 反过来，已撤回的消息也不能被后来返回的旧副本还原。
                recall_only = message.pop("_sync_recall", False)
                key = self._message_cache_id(message)
                if key in known:
                    if self.chat_messages[known[key]].get("type") == "recalled" and message.get("type") != "recalled":
                        continue
                    if self.chat_messages[known[key]] != message:
                        self.chat_messages[known[key]] = message
                        changed = True
                elif not recall_only:
                    known[key] = len(self.chat_messages)
                    self.chat_messages.append(message)
                    appended.append(message)
                    changed = True
                # 发送请求和轮询可能以任意顺序返回。若轮询先看到自己的消息，就按房间和客户端 ID
                # 确认待发记录。稍后的发送超时不能把已经确认的气泡改回失败状态。
                client_id = message.get("client_message_id")
                if (str(message.get("sender")) == phone and client_id
                        and client_id in self._outgoing_records.get(room, {})):
                    self._outgoing_records[room][client_id] = dict(message)
                    token = (*room, client_id)
                    if token in self._sending_ids:
                        self._confirmed_sending_ids.add(token)
                    changed = True  # Persist confirmation before retiring its registry entry.
            previous_index = self.chat_next_index
            if not previous_count:
                self._chat_window_start = max(0, len(self.chat_messages) - 80)
            # 服务端重置历史后游标可能缩短；从头重新合并而非漏掉新历史。
            self.chat_next_index = 0 if not initial and next_index < previous_index else next_index
            self._chat_has_more = not initial and sum(not m.get("_sync_recall") for m in messages) >= 300
            if changed or previous_index != self.chat_next_index:
                self._save_current_chat()
            if changed:
                self.render_chat_messages()
            if messages:
                from jimi_personalization import record_chat
                record_chat(self, chat, messages)
            if (self._background_messages.visible and self._background_messages.conversation()
                    and self._read_ack != (epoch, next_index)):
                self.page.run_task(self.mark_chat_read_safely, phone, str(chat["id"]),
                                   str(chat["type"]), epoch, next_index)
            own_message_arrived = (not initial) and any(
                str(item.get("sender") or "") == self.phone for item in appended
            )
            if (force_bottom or own_message_arrived) and self.chat_list is not None:
                await self._scroll_chat_to_latest(
                    instant=False, expected_epoch=epoch,
                )
        except ApiError as exc:
            failed = True
            if epoch == self.chat_epoch and scope == self._cache_scope():
                self._show_sync_error(status, scope, exc, "消息暂未同步，正在重试…")
            if not self.chat_messages and await self._wait_chat_transition(epoch):
                loading = self._chat_cache_loading
                local_read_failed = bool(loading and loading.get("failed")
                    and loading.get("scope") == scope and loading.get("host") is self.chat_list)
                self.chat_list.controls = [
                    self.empty_state(
                        ft.Icons.CLOUD_OFF_ROUNDED,
                        "本地记录暂时无法读取" if local_read_failed else "暂无本地聊天记录",
                        "原记录已保留，请稍后重试" if local_read_failed
                            else "联网后会自动获取消息并保存到本机",
                        expand=False,
                    )
                ]
                self.chat_list.update()
        finally:
            await self._finish_sync_notice(notice, failed=failed)
            self._chat_fetching.discard(epoch)

    @staticmethod
    def _message_cache_id(message: dict[str, Any]) -> str:
        if message.get("client_message_id"):
            return "client:" + str(message.get("sender")) + ":" + str(message["client_message_id"])
        if message.get("id"):
            return "id:" + str(message["id"])
        return "legacy:" + json.dumps(message, ensure_ascii=False, sort_keys=True)

    async def mark_chat_read_safely(
        self, phone: str, target_id: str, target_type: str, epoch: int, through_index: int
    ) -> None:
        scope = self._cache_scope()
        if self.phone != phone or self._stopped:
            return
        try:
            result = await self.call_api(self.api.mark_read, phone, target_id, target_type, through_index)
        except ApiError:
            return
        if scope != self._cache_scope() or (self._read_ack and self._read_ack > (epoch, through_index)):
            return
        self._read_ack = (epoch, through_index)
        group = target_type == "group"
        field = "mention_count" if group else "unread_count"
        value = result.get(field, 0)
        self._contacts_local_revision[scope] = self._contacts_local_revision.get(scope, 0) + 1
        for item in self.groups if group else self.friends:
            if str(item.get("id" if group else "phone")) == target_id and item.get(field, 0) != value:
                item[field] = value
                self._queue_cache("contacts", {"friends": self.friends, "groups": self.groups})
                if self.active_tab == "chat":
                    self.render_contact_list(update=self.active_chat is None)
                break

    def render_chat_messages(self, *, normalize: bool = True) -> None:
        # 只构建可见消息窗口并复用气泡缓存；完整历史留在内存/持久化层，不等于当前控件数。
        if self.chat_list is None:
            return
        if not self.chat_messages:
            controls = [
                self.empty_state(
                    ft.Icons.WAVING_HAND_OUTLINED,
                    "从一句问候开始吧",
                    "",
                    expand=False,
                )
            ]
        else:
            controls = []
            previous = getattr(self, "_chat_bubble_cache", {})
            cache = {}
            profiles = None
            theme = (self.ui_version, self.dark, self.palette.accent)
            start = min(max(0, getattr(self, "_chat_window_start", 0)), len(self.chat_messages) - 1)
            self._chat_window_start = start
            for index in range(start, len(self.chat_messages)):
                message = self.chat_messages[index]
                raw_id = str(message.get("id") or f"index-{index}")
                safe_id = re.sub(r"[^0-9A-Za-z_-]", "-", raw_id)
                anchor_key = f"chat-message-{safe_id}-{index + getattr(self, '_chat_record_offset', 0)}"
                sender = str(message.get("sender") or "")
                profile = None
                if message.get("type") != "system":
                    if profiles is None and sender != self.phone:
                        profiles = self._chat_sender_directory()
                    profile = self._message_sender_profile(message, profiles)
                # 锚点回答“它在列表的哪个位置”，签名回答“内容还和上次一样吗”。头像、昵称和群助手名
                # 可独立于消息变化。气泡若新增其他外部展示字段，也要将对应值纳入签名或显式使缓存失效。
                signature = (json.dumps(message, ensure_ascii=False, sort_keys=True), theme,
                             profile.get("nickname") if profile is not None else None,
                             profile.get("avatar") if profile is not None else None,
                             self._group_assistant_name() if sender == AI_ID else None)
                cached = previous.get(anchor_key)
                bubble = (
                    cached[1] if cached and cached[0] == signature else ft.Container(
                        key=anchor_key,
                        content=self.build_message_bubble(message, normalize=normalize, sender_profile=profile),
                    )
                )
                controls.append(bubble)
                cache[anchor_key] = (signature, bubble)
            self._chat_bubble_cache = cache
            self._last_chat_anchor_key = str(controls[-1].key)
            # 数据仍按时间正序保存；倒序交给 reverse ListView，
            # 屏幕上依然是旧消息在上、新消息在下。
            controls.reverse()
            if start:
                older = getattr(self, "_chat_older_control", None)
                if older is None:
                    epoch, chat_list = self.chat_epoch, self.chat_list

                    def load_older(_: Any = None) -> None:
                        if epoch == self.chat_epoch and chat_list is self.chat_list and self.active_chat:
                            self._chat_window_start = max(0, self._chat_window_start - 80)
                            self.render_chat_messages()

                    older = ft.TextButton("加载更早的消息", on_click=load_older)
                    self._chat_older_control = older
                # reverse=True keeps the newest edge fixed as older rows are added.
                controls.append(older)
        # 这里比较控件身份。列表没变时跳过整页更新，避免 Flet 在每轮空轮询后遍历全部气泡。
        # 如果复用了同一控件又改变其内部字段，需要单独更新相应控件。
        if len(controls) == len(self.chat_list.controls) and all(
            new is old for new, old in zip(controls, self.chat_list.controls)
        ):
            return
        self.chat_list.controls = controls
        if not normalize:
            return  # Initial, unmounted liquid scene is committed as one tree.
        try:
            self.chat_list.update()
        except Exception:
            pass

    async def _scroll_chat_to_latest(
        self, *, instant: bool = False, expected_epoch: int | None = None,
    ) -> None:
        # 发送消息只做一次快速缓动；反向列表的底部始终是 0，
        # 不需要再用瞬移校正，也不让确认回包/轮询打断正在进行的滚动。
        # 滚动前后核对 epoch 与列表引用；主动发送和用户阅读位置使用不同定位意图。
        chat_list, epoch = self.chat_list, self.chat_epoch
        if expected_epoch is not None and epoch != expected_epoch:
            return
        token = (id(chat_list), epoch)
        if getattr(self, "_chat_scroll_in_progress", None) == token:
            return
        self._chat_scroll_in_progress = token
        try:
            for delay, duration in (((0.025, 0), (0.11, 0)) if instant else ((0.025, 280),)):
                await asyncio.sleep(delay)
                if (
                    chat_list is None or self.chat_list is not chat_list
                    or epoch != self.chat_epoch
                    or not self._secondary_stack
                    or self._secondary_stack[-1]["kind"] != "chat"
                    or self._secondary_stack[-1]["closing"]
                ):
                    return
                # 反向列表的 0 就是最新一条，和历史长度/图片高度无关。
                await chat_list.scroll_to(
                    offset=0, duration=duration,
                    curve=ft.AnimationCurve.EASE_OUT_CUBIC,
                )
        except Exception:
            pass
        finally:
            if getattr(self, "_chat_scroll_in_progress", None) == token:
                self._chat_scroll_in_progress = None

    @staticmethod
    def _outgoing_room(chat: dict[str, Any], scope: str) -> tuple[str, str, str]:
        return scope, str(chat.get("type") or "friend"), str(chat.get("id") or "")

    def _merge_outgoing(self, records: list[dict[str, Any]], outgoing: dict[str, Any]) -> list[dict[str, Any]]:
        return self._merge_outgoing_records(records, (outgoing,))

    def _merge_outgoing_records(self, records: list[dict[str, Any]], outgoing: Any) -> list[dict[str, Any]]:
        # Reopening merges the unresolved registry in one history pass, even
        # when many failed messages have accumulated while the phone was offline.
        # 合并待发覆盖记录时以确认和撤回状态优先，迟到失败不能把已发送消息重新标成失败。
        pending = [dict(message) for message in outgoing]
        by_key = {self._message_cache_id(message): index for index, message in enumerate(pending)}
        by_id = {message["id"]: index for index, message in enumerate(pending) if message.get("id")}
        merged, found = [], set()
        for record in records:
            index = by_key.get(self._message_cache_id(record))
            if index is None and record.get("id"):
                index = by_id.get(record["id"])
            if index is not None:
                if index not in found:
                    message = pending[index]
                    # 已确认或已撤回的消息不能被迟到的失败响应恢复为待发送状态。
                    keep = record.get("type") == "recalled" or (not record.get("_send_state") and message.get("_send_state"))
                    merged.append(record if keep else message)
                found.add(index)
            else:
                merged.append(record)
        merged.extend(message for index, message in enumerate(pending) if index not in found)
        return merged

    def _outgoing_cache_snapshot(self, scope: str, name: str) -> tuple:
        if not name.startswith("chat:"):
            return ()
        _, kind, target = name.split(":", 2)
        return tuple(self._outgoing_records.get((scope, kind, target), {}).items())

    def _retire_cached_outgoing(self, scope: str, name: str, snapshot: tuple) -> None:
        if not snapshot:
            return
        _, kind, target = name.split(":", 2)
        room = (scope, kind, target)
        registry = self._outgoing_records.get(room, {})
        for client_id, record in snapshot:
            if (registry.get(client_id) is record
                    and (not record.get("_send_state") or scope != self._cache_scope())):
                registry.pop(client_id, None)
        if not registry:
            self._outgoing_records.pop(room, None)

    def _finish_outgoing(self, token: tuple[str, str, str, str]) -> None:
        self._sending_ids.discard(token)
        self._confirmed_sending_ids.discard(token)

    def _outgoing_retry_allowed(self, message: dict[str, Any], chat: dict[str, Any], scope: str) -> bool:
        room = self._outgoing_room(chat, scope)
        token = (*room, message["client_message_id"])
        if token in self._sending_ids or token in self._confirmed_sending_ids:
            return False
        if self.active_chat and self._outgoing_room(self.active_chat, self._cache_scope()) == room:
            key = self._message_cache_id(message)
            current = next((item for item in self.chat_messages if self._message_cache_id(item) == key), None)
            return bool(current and current.get("_send_state") == "failed")
        return False

    def _publish_outgoing(self, chat: dict[str, Any], scope: str, message: dict[str, Any]) -> dict[str, Any] | None:
        # 待发覆盖层按账号和房间持有；离开房间后的发送结果仍写原记录，但不回填当前聊天。
        room = self._outgoing_room(chat, scope)
        client_id = message["client_message_id"]
        token = (*room, client_id)
        if message.get("_send_state") and token in self._confirmed_sending_ids:
            return None
        registry = self._outgoing_records.setdefault(room, {})
        previous = registry.get(client_id)
        if previous and (previous.get("type") == "recalled" or (not previous.get("_send_state") and message.get("_send_state"))):
            message = previous
        if not message.get("_send_state") and token in self._sending_ids:
            self._confirmed_sending_ids.add(token)
        registry[client_id] = dict(message)
        if self.active_chat and self._outgoing_room(self.active_chat, self._cache_scope()) == room:
            self.chat_messages = self._merge_outgoing(self.chat_messages, message)
            key = self._message_cache_id(message)
            effective = next(item for item in self.chat_messages if self._message_cache_id(item) == key
                             or (item.get("id") and item.get("id") == message.get("id")))
            registry[client_id] = dict(effective)
            self.render_chat_messages()
            self._save_current_chat()
        else:
            name = self._chat_cache_key(chat)
            try:
                cached = self.store.read_cache(scope, name, raise_errors=True)
            except (OSError, sqlite3.Error, ValueError, TypeError):
                if not self._cache_warning_shown:
                    self._cache_warning_shown = True
                    self.show_snack("本地记录暂时无法读取，未保存的消息已保留", True)
                return registry.get(client_id)
            records = self._cached_records(cached.get("messages"))
            records = self._merge_outgoing_records(records, registry.values())
            self.page.run_task(self._write_local_cache, scope, name,
                               json.dumps({"messages": records, "next_index": cached.get("next_index", 0)}, ensure_ascii=False), time.time_ns(),
                               None, self._outgoing_cache_snapshot(scope, name))
        return registry.get(client_id)

    def _new_outgoing(self, text: str, kind: str = "text", **extra: Any) -> dict[str, Any]:
        client_id = secrets.token_hex(16)
        return {"id": "local-" + client_id, "client_message_id": client_id,
                "sender": self.phone, "sender_name": self.session.get("nickname") or self.phone,
                "msg": text, "type": kind, "time": time.strftime("%H:%M:%S"),
                "created_at": int(time.time() * 1000), "_send_state": "sending", **extra}

    async def _scroll_outgoing_latest(self, epoch: int) -> None:
        await self._scroll_chat_to_latest(instant=False, expected_epoch=epoch)

    def _confirm_outgoing(self, result: Any, message: dict[str, Any], chat: dict[str, Any], scope: str) -> None:
        # 需要服务端有效消息 ID 才算确认，客户端去重 ID 继续沿用原请求。
        confirmed = result.get("message") if isinstance(result, dict) else None
        if not isinstance(confirmed, dict) or not confirmed.get("id"):
            raise ApiError("服务端未确认发送，请更新服务端后重试")
        confirmed = dict(confirmed)
        confirmed.setdefault("sender", message["sender"])
        confirmed["client_message_id"] = message["client_message_id"]
        self._publish_outgoing(chat, scope, confirmed)
        if scope == self._cache_scope():
            from jimi_personalization import record_chat
            record_chat(self, chat, (confirmed,))
        ban = result.get("recipient_ban")
        if isinstance(ban, dict) and scope == self._cache_scope():
            self.show_dialog("该用户已被封禁",
                             ft.Text(str(ban.get("message") or "该用户暂时无法回复") + "\n\n消息已发送。"),
                             [ft.TextButton("知道了", on_click=lambda _: self.close_dialog())])

    async def retry_outgoing(self, message: dict[str, Any], chat: dict[str, Any]) -> None:
        # 重试分派到原消息类型，并复用 client_message_id；只允许当前房间确实失败的记录进入。
        if not self._outgoing_retry_allowed(message, chat, self._cache_scope()):
            return
        if message.get("type") == "image":
            await self._send_outgoing_image(dict(message), dict(chat), self._cache_scope(), self.chat_epoch)
        elif message.get("type") in {"file", "audio", "video"}:
            await self._chat_media.retry(message, chat)
        elif message.get("type") == "share":
            await self._send_outgoing_share(dict(message), dict(chat), self._cache_scope())
        else:
            await self.send_chat_message(retry_message=dict(message))

    async def _send_outgoing_share(self, outgoing: dict[str, Any], chat: dict[str, Any], scope: str) -> bool:
        from jimi_oxygen_feed import authorize_share
        token = (*self._outgoing_room(chat, scope), outgoing["client_message_id"])
        session = self.session
        if (scope != self._cache_scope() or outgoing["sender"] != self.phone or token in self._sending_ids
                or (outgoing.get("_send_state") == "failed" and not self._outgoing_retry_allowed(outgoing, chat, scope))):
            return False
        self._sending_ids.add(token)
        kind = outgoing["share_data"].get("kind")
        protected = kind in ("oxygen_post", "anime_subject")

        def allowed():
            return (session is self.session and scope == self._cache_scope() and not self._stopped
                    and self.feature_enabled("send_messages") and not self._full_account_ban
                    and (not protected or (self.oxygen_active and self.feature_enabled("oxygen_share")
                        and self.feature_enabled("groups" if chat["type"] == "group" else "friends")
                        and (kind != "anime_subject" or self.feature_enabled("oxygen_anime")))))

        async def send(grant):
            return await self.call_api(self.api.send_message, outgoing["sender"], str(chat["id"]),
                str(chat["type"]), "", "share", "", outgoing["share_data"], [], outgoing["client_message_id"],
                *((None, grant) if protected else ()))

        try:
            if not allowed():
                return False
            grant = await authorize_share(self) if protected else ""
            if (protected and not grant) or not allowed():
                return False
            outgoing["_send_state"] = "sending"
            self._publish_outgoing(chat, scope, outgoing)
            if self.active_chat and self._outgoing_room(self.active_chat, scope) == token[:3]:
                self.page.run_task(self._scroll_outgoing_latest, self.chat_epoch)
            try:
                result = await send(grant)
            except ApiError as exc:
                if not protected or exc.code != "OXYGEN_AUTH_REQUIRED" or not allowed():
                    raise
                # Server explicitly rejected this request before storing it. Keep
                # its recipient and idempotency key through the single retry.
                grant = await authorize_share(self, rejected=grant)
                if not grant or not allowed():
                    outgoing.update(_send_state="failed", _send_error="转发未完成")
                    self._publish_outgoing(chat, scope, outgoing)
                    return False
                result = await send(grant)
            self._confirm_outgoing(result, outgoing, chat, scope)
            return True
        except ApiError as exc:
            outgoing.update(_send_state="failed", _send_error=str(exc))
            current = self._publish_outgoing(chat, scope, outgoing)
            if current and current.get("_send_state") == "failed" and scope == self._cache_scope():
                self.show_chat_error(exc)
            return False
        finally:
            self._finish_outgoing(token)

    def _append_sent_message(self, result: Any, epoch: int) -> None:
        """立即显示服务端确认的本人消息，不等待下一次轮询。"""
        if epoch != self.chat_epoch or self.active_chat is None:
            return
        message = result.get("message") if isinstance(result, dict) else None
        if not isinstance(message, dict):
            return
        sent = dict(message)
        sent.setdefault("sender", self.phone)
        sent.setdefault("sender_name", self.session.get("nickname") or self.phone)
        message_id = str(sent.get("id") or "")
        if message_id and any(
            str(item.get("id") or "") == message_id for item in self.chat_messages
        ):
            return
        self.chat_messages.append(sent)
        self._save_current_chat()
        self.render_chat_messages()

    def _chat_sender_directory(self) -> dict[str, dict[str, Any]]:
        # First match wins: a group's member record overrides the address book.
        profiles = {}
        for directory in (self._group_member_details(), self.friends):
            for candidate in directory:
                profiles.setdefault(str(candidate.get("phone") or ""), candidate)
        if self.active_chat and self.active_chat.get("type") == "friend":
            raw = self.active_chat.get("raw")
            if isinstance(raw, dict):
                profiles.setdefault(str(raw.get("phone") or ""), raw)
        return profiles

    def _message_sender_profile(self, message: dict[str, Any], profiles=None) -> dict[str, Any]:
        sender = str(message.get("sender") or "")
        sender_name = str(message.get("sender_name") or sender)
        if sender == self.phone:
            return {
                "phone": self.phone,
                "nickname": self.session.get("nickname") or sender_name or self.phone,
                "avatar": self.session.get("avatar") or "",
            }
        if profiles is None:
            profiles = self._chat_sender_directory()
        candidate = profiles.get(sender)
        if candidate is not None:
            result = dict(candidate)
            result.setdefault("nickname", sender_name)
            return result
        return {
            "phone": sender,
            "nickname": sender_name,
            "avatar": str(message.get("avatar") or message.get("sender_avatar") or ""),
        }

    def build_message_bubble(
        self, message: dict[str, Any], *, normalize: bool = True, sender_profile: dict[str, Any] | None = None,
    ) -> ft.Control:
        # 根据消息类型选择文本、分享、图片或附件展示；撤回与失败状态的操作仍由共享业务入口控制。
        message_type = str(message.get("type") or "text")
        voice_message = (message_type == "audio" and isinstance(message.get("attachment"), dict)
                         and bool(message["attachment"].get("voice")))
        if message_type == "system":
            return ft.Container(
                alignment=ft.Alignment.CENTER, padding=ft.Padding(16, 8, 16, 8),
                content=ft.Text(str(message.get("msg") or ""), size=11.5,
                                color=self.palette.subtext, text_align=ft.TextAlign.CENTER),
            )
        sender = str(message.get("sender") or "")
        own = sender == self.phone
        ai = sender == AI_ID
        if sender_profile is None:
            sender_profile = self._message_sender_profile(message)
        sender_name = self._group_assistant_name() if ai else self._chat_display_name(sender_profile)
        if message_type == "recalled":
            return ft.Container(
                alignment=ft.Alignment.CENTER, padding=8,
                content=ft.Text(f"{'你' if own else sender_name}撤回了一条消息",
                                size=11.5, color=self.palette.subtext, text_align=ft.TextAlign.CENTER),
            )
        max_bubble_width = max(188, min(274, int((self.page.width or 390) - 106)))
        text_color = self.palette.on_accent if own else self.palette.text
        bubble_color = (
            self.palette.accent
            if own
            else _with_opacity(0.13, self.palette.accent)
            if ai
            else self.palette.card
        )
        if message_type == "ai_typing":
            bubble_width = min(max_bubble_width, 152)
            body: ft.Control = ft.Row(
                tight=True,
                spacing=8,
                controls=[
                    ft.ProgressRing(
                        width=18,
                        height=18,
                        stroke_width=2.2,
                        color=self.palette.accent,
                    ),
                    ft.Text(
                        AI_THINKING_TEXT,
                        size=13,
                        italic=True,
                        color=self.palette.accent,
                    ),
                ],
            )
        elif message_type == "image" and (message.get("media_url") or message.get("_local_image")):
            bubble_width = max_bubble_width
            image_url = str(message.get("_local_image") or "") or self.api.absolute_media_url(str(message.get("media_url")))
            body = ft.Container(
                width=bubble_width - 18,
                height=180,
                border_radius=13,
                clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                on_click=lambda _, item=dict(message): self.open_chat_image_viewer(item),
                content=ft.Image(
                    src=self._media_source(image_url),
                    width=bubble_width - 18,
                    height=180,
                    fit=ft.BoxFit.COVER,
                    # Decode this small scrolling preview below the original
                    # photo size. Flet's two-axis resize forces an exact ratio;
                    # leave height unset so portraits keep their proportions.
                    # The fullscreen viewer still uses the unchanged source.
                    cache_width=768,
                    gapless_playback=True,
                ),
            )
            body = self._photo_thumbnail_source(body)
        elif message_type in {"file", "audio", "video"}:
            bubble_width = max_bubble_width
            body = self._chat_media.render(message, own)
            if voice_message:
                bubble_width = min(max_bubble_width, int(body.width) + 14)
        elif message_type == "share" and isinstance(message.get("share_data"), dict):
            bubble_width = max_bubble_width
            shared = message["share_data"]
            function_id = str(shared.get("function_id") or "")
            is_function = shared.get("kind") == "function" and bool(re.fullmatch(r"[a-z][a-z0-9-]{0,47}", function_id))
            post_id = str(shared.get("post_id") or "")
            is_post = shared.get("kind") == "oxygen_post" and bool(re.fullmatch(r"[1-9][0-9]{0,18}", post_id))
            is_anime = shared.get("kind") == "anime_subject"
            handler = None
            if is_function:
                handler = lambda _, identifier=function_id: self._functions.open_shared(identifier)
            elif is_post:
                from jimi_oxygen_feed import open_shared
                handler = lambda _, identifier=post_id: open_shared(self, identifier)
            elif is_anime:
                from jimi_oxygen_feed import open_shared_anime
                handler = lambda _, card=shared: open_shared_anime(self, card)
            body = ft.Container(
                url=None if handler else str(shared.get("url") or ""),
                on_click=handler,
                padding=10,
                border_radius=12,
                bgcolor=_with_opacity(0.10, "#FFFFFF")
                if own
                else self.palette.input,
                content=ft.Column(
                    tight=True,
                    spacing=5,
                    controls=[
                        ft.Row(
                            controls=[
                                ft.Icon(
                                    ft.Icons.LIVE_TV_ROUNDED if is_anime else ft.Icons.EXTENSION_ROUNDED if is_function else ft.Icons.LINK_ROUNDED,
                                    size=18,
                                    color=text_color,
                                ),
                                ft.Text(
                                    "番剧" if is_anime else "JIMI 小功能" if is_function else "Oxygen 帖子" if is_post else "分享记录",
                                    size=11,
                                    weight=ft.FontWeight.W_700,
                                    color=text_color,
                                ),
                            ],
                            spacing=6,
                        ),
                        ft.Text(
                            str(shared.get("title") or shared.get("query") or "搜索结果"),
                            size=14,
                            weight=ft.FontWeight.W_600,
                            color=text_color,
                            max_lines=2,
                            overflow=ft.TextOverflow.ELLIPSIS,
                        ),
                        ft.Text(
                            "点击观看" if is_anime else "点击打开或下载" if is_function else "点击查看帖子" if is_post else str(shared.get("url") or ""),
                            size=10.5,
                            color=_with_opacity(0.78, text_color),
                            max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS,
                        ),
                    ],
                ),
            )
        else:
            raw_text = str(message.get("msg") or "")
            # Let Flutter measure the actual font (including system text scaling).
            # The bounded side column still makes long messages wrap; guessing
            # character widths here can squeeze even three Chinese characters.
            bubble_width = None
            body = ft.Text(
                raw_text,
                size=14,
                color=text_color,
                selectable=False,
                no_wrap=False,
            )
        bubble = ft.Container(
            data="chat-message-bubble",
            width=bubble_width,
            padding=(ft.Padding(6, 4, 8, 4) if voice_message
                     else 6 if message_type == "image" else 10),
            border_radius=ft.BorderRadius(
                top_left=17 if own else 7,
                top_right=7 if own else 17,
                bottom_left=17,
                bottom_right=17,
            ),
            bgcolor=bubble_color,
            border=None
            if own
            else ft.Border.all(
                1,
                _with_opacity(0.28, self.palette.accent)
                if ai
                else self.palette.border,
            ),
            content=ft.Column(
                tight=True,
                intrinsic_width=bubble_width is None,
                spacing=6,
                horizontal_alignment=ft.CrossAxisAlignment.END if own else ft.CrossAxisAlignment.START,
                controls=[
                    body,
                    *([ft.Text(
                        str(message.get("time") or ""),
                        size=9.5,
                        # The timestamp must contribute its full single-line
                        # width to the bubble, even for a one-character message.
                        no_wrap=True,
                        color=_with_opacity(0.70, text_color),
                    )] if message_type == "text" else []),
                ],
            ),
        )
        if message_type != "ai_typing" and message.get("_send_state") != "sending":
            chat_snapshot = dict(self.active_chat or {})
            async def long_press(_: Any) -> None:
                await self.open_message_actions(dict(message), chat_snapshot)
            bubble = ft.GestureDetector(content=bubble, on_long_press=long_press)
        avatar = ft.Container(
            width=36,
            height=36,
            border_radius=18,
            on_click=(
                None
                if ai or not sender
                else lambda _, profile=dict(sender_profile): self.open_user_profile(
                    profile
                )
            ),
            content=self.avatar(
                sender_name,
                str(sender_profile.get("avatar") or ""),
                radius=18,
                is_group=False,
            ),
        )
        if avatar.on_click:
            avatar = self._press_feedback(avatar, avatar.on_click)
        if sender and not own and (self.active_chat or {}).get("type") == "group":
            mention_epoch, mention_scope = self.chat_epoch, self._cache_scope()
            mention_input = self.chat_input

            def same_group_input() -> bool:
                return (
                    mention_epoch == self.chat_epoch
                    and mention_scope == self._cache_scope()
                    and mention_input is self.chat_input
                    and (self.active_chat or {}).get("type") == "group"
                    and bool(self._secondary_stack)
                    and self._secondary_stack[-1]["kind"] == "chat"
                )

            async def mention_sender(_: Any) -> None:
                if not same_group_input():
                    return
                await self._avatar_press_feedback()
                # A delayed haptic response must not write into a different chat.
                if same_group_input():
                    await self._insert_group_mention(dict(sender_profile))

            if isinstance(avatar.content, ft.GestureDetector):
                avatar.content.on_long_press = mention_sender
            else:
                avatar = ft.GestureDetector(content=avatar, on_long_press=mention_sender)
        send_state = message.get("_send_state") if own else None
        if send_state:
            if send_state == "sending":
                indicator = ft.Container(width=18, height=18, content=ft.ProgressRing(
                    width=18, height=18, stroke_width=2, color=self.palette.subtext))
            else:
                async def retry(_: Any, saved=dict(message), chat=dict(self.active_chat or {})) -> None:
                    await self.retry_outgoing(saved, chat)
                indicator = ft.Container(
                    width=18, height=24, alignment=ft.Alignment.CENTER,
                    tooltip="发送失败，点击重试", on_click=retry,
                    content=ft.Icon(ft.Icons.ERROR_OUTLINE_ROUNDED, color=self.palette.danger, size=18))
            bubble.expand = True
            bubble.expand_loose = True
            bubble = ft.Row(tight=True, spacing=6, alignment=ft.MainAxisAlignment.END,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=[indicator, bubble])
        side = ft.Column(
            width=max_bubble_width + (24 if send_state else 0),
            tight=True,
            spacing=3,
            horizontal_alignment=ft.CrossAxisAlignment.END if own else ft.CrossAxisAlignment.START,
            controls=[
                ft.Text(
                    "我" if own else sender_name,
                    size=10.5,
                    color=self.palette.subtext,
                ),
                bubble,
            ],
        )
        controls = [side, avatar] if own else [avatar, side]
        message_row = ft.Row(
            controls=controls,
            spacing=7,
            alignment=ft.MainAxisAlignment.END if own else ft.MainAxisAlignment.START,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
        if not normalize:
            return message_row
        if self.liquid_ui:
            return liquid_design.normalize_tree(self, message_row)
        if self.millennium_ui:
            return millennium_design.normalize_tree(self, message_row)
        return modern_design.normalize_tree(self, message_row) if self.modern_ui else message_row

    async def open_message_actions(self, message: dict[str, Any], chat: dict[str, Any]) -> None:
        epoch, scope = self.chat_epoch, self._cache_scope()
        try:
            await asyncio.wait_for(ft.HapticFeedback().medium_impact(), timeout=0.35)
        except Exception:
            pass
        if epoch != self.chat_epoch or scope != self._cache_scope() or not self.active_chat:
            return
        if message.get("type") in {"recalled", "ai_typing", "system"}:
            return
        payload = {"message": message, "chat": {
            key: chat.get(key) for key in ("id", "type", "name")}}
        saved = self.is_favorite("message", payload)

        def favorite(_: Any) -> None:
            self.close_dialog()
            if scope == self._cache_scope():
                self.toggle_favorite("message", payload)

        async def recall(_: Any) -> None:
            self.close_dialog()
            if scope == self._cache_scope():
                await self.recall_chat_message(message, chat)

        def delete_failed(_: Any) -> None:
            self.close_dialog()
            if (scope != self._cache_scope() or epoch != self.chat_epoch
                    or not self.active_chat
                    or self._outgoing_room(self.active_chat, scope) != self._outgoing_room(chat, scope)):
                return
            key = self._message_cache_id(message)
            current = next((m for m in self.chat_messages if self._message_cache_id(m) == key), None)
            # 菜单打开后可能已经重试或收到确认，只允许删除仍然失败的本地消息。
            if not current or current.get("_send_state") != "failed" or str(current.get("sender")) != self.phone:
                return
            room = self._outgoing_room(chat, scope)
            client_id = current.get("client_message_id")
            if (*room, client_id) in self._sending_ids:
                return
            self._outgoing_records.get(room, {}).pop(client_id, None)
            loading = self._chat_cache_loading
            if loading is not None and loading["scope"] == scope and loading["name"] == self._chat_cache_key(chat):
                loading.setdefault("deleted", set()).add(key)
            self.chat_messages = [m for m in self.chat_messages if self._message_cache_id(m) != key]
            self._save_current_chat()
            self.render_chat_messages()

        actions = []
        if str(message.get("sender") or "") == self.phone and message.get("id"):
            if message.get("_send_state") == "failed":
                actions.append(ft.ListTile(
                    leading=ft.Icon(ft.Icons.DELETE_OUTLINE_ROUNDED, color=self.palette.danger),
                    title=ft.Text("删除", color=self.palette.danger), on_click=delete_failed))
            elif not message.get("_send_state"):
                actions.append(ft.ListTile(
                    leading=ft.Icon(ft.Icons.UNDO_ROUNDED, color=self.palette.danger),
                    title=ft.Text("撤回", color=self.palette.danger), on_click=recall))
        voice_note = (str(message.get("type") or "") == "audio"
                      and isinstance(message.get("attachment"), dict)
                      and bool(message["attachment"].get("voice")))
        if voice_note:
            async def transcribe(_: Any) -> None:
                self.close_dialog()
                if scope == self._cache_scope():
                    await self._chat_media.transcribe(message)
            actions.append(ft.ListTile(
                leading=ft.Icon(ft.Icons.TRANSCRIBE_ROUNDED, color=self.palette.accent),
                title=ft.Text("转文字", color=self.palette.text), on_click=transcribe))
        actions.append(ft.ListTile(
            leading=ft.Icon(ft.Icons.STAR_ROUNDED if saved else ft.Icons.STAR_BORDER_ROUNDED,
                            color="#F2B544" if saved else self.palette.accent),
            title=ft.Text("取消收藏" if saved else "收藏", color=self.palette.text), on_click=favorite))
        # Text selection used to own the long-press gesture. Keep copying
        # available after handing that gesture to the message menu.
        if message.get("type", "text") != "image" and message.get("msg"):
            async def copy_text(_: Any) -> None:
                self.close_dialog()
                try:
                    await ft.Clipboard().set(str(message["msg"]))
                    self.show_snack("已复制")
                except Exception:
                    self.show_snack("暂时无法复制", True)
            actions.append(ft.ListTile(
                leading=ft.Icon(ft.Icons.CONTENT_COPY_ROUNDED, color=self.palette.subtext),
                title=ft.Text("复制", color=self.palette.text), on_click=copy_text))
        actions.append(ft.TextButton("取消", on_click=lambda _: self.close_dialog()))
        self.page.show_dialog(ft.BottomSheet(
            bgcolor=self.palette.card, show_drag_handle=True, draggable=True,
            shape=ft.RoundedRectangleBorder(radius=24),
            content=ft.SafeArea(content=ft.Container(
                padding=ft.Padding(12, 0, 12, 12),
                content=ft.Column(tight=True, spacing=4, controls=actions))),
        ))

    async def recall_chat_message(self, message: dict[str, Any], chat: dict[str, Any]) -> None:
        # 撤回成功后替换本地记录并持久化；本地缓存合并必须保持撤回状态优先。
        scope, phone = self._cache_scope(), self.phone
        target, kind = str(chat.get("id") or ""), str(chat.get("type") or "friend")
        message_id = str(message.get("id") or "")
        if not target or not message_id or str(message.get("sender") or "") != phone:
            return
        token = (scope, kind, target, message_id)
        if token in self._recalling_messages:
            return
        self._recalling_messages.add(token)
        try:
            result = await self.call_api(self.api.post, "/api/recall_message", {
                "phone": phone, "target_id": target, "target_type": kind, "message_id": message_id})
            recalled = result.get("message")
            if not isinstance(recalled, dict) or recalled.get("type") != "recalled":
                raise ApiError("撤回未完成，请确认服务端已更新")
            active = self.active_chat or {}
            if scope == self._cache_scope() and str(active.get("id")) == target and active.get("type") == kind:
                self.chat_messages = [dict(recalled) if str(m.get("id")) == message_id else m for m in self.chat_messages]
                self._save_current_chat()
                self.render_chat_messages()
            else:
                cache_key = self._chat_cache_key(chat)
                # The visible snapshot can now be only the newest 30 messages.
                # Never use it as full history when the disk read fails.
                def persist_recall() -> dict | None:
                    cached = self.store.read_cache(scope, cache_key, raise_errors=True)
                    records = cached.get("messages", [])
                    if (not isinstance(records, list)
                            or any(not isinstance(record, dict) for record in records)):
                        raise ValueError("Invalid local chat history")
                    cached["messages"] = [dict(recalled) if str(m.get("id")) == message_id else m for m in records]
                    return self.store.write_cache(scope, cache_key, json.dumps(cached, ensure_ascii=False), time.time_ns())

                preview, cache_token = None, self._performance.begin_cache_write(scope, cache_key)
                try:
                    async with self._local_cache_lock(scope, cache_key):
                        preview = await asyncio.to_thread(persist_recall)
                except (OSError, sqlite3.Error, ValueError, TypeError):
                    if scope == self._cache_scope():
                        self.show_snack("消息已撤回，本地记录将在读取恢复后同步", True)
                    return
                finally:
                    self._performance.finish_cache_write(cache_token, preview)
            if scope == self._cache_scope():
                self.show_snack("消息已撤回")
        except ApiError as exc:
            if scope == self._cache_scope():
                self.show_snack(str(exc), True)
        finally:
            self._recalling_messages.discard(token)

    async def _avatar_press_feedback(self) -> None:
        try:
            await asyncio.wait_for(ft.HapticFeedback().medium_impact(), timeout=0.35)
        except Exception:
            pass  # 不支持震动的设备仍然可以查看和保存。

    async def preview_avatar_photo(self, image_url: str) -> None:
        if getattr(self, "_avatar_preview_pending", False):
            return
        self._avatar_preview_pending = True
        entry = self._secondary_stack[-1] if self._secondary_stack else None
        scope = self._cache_scope()
        try:
            await self._avatar_press_feedback()
            if (scope != self._cache_scope() or not entry or entry.get("closing")
                    or not self._secondary_stack or self._secondary_stack[-1] is not entry):
                return
            if not image_url:
                self.show_snack("对方暂未上传头像照片")
                return
            self.open_image_viewer(image_url, allow_save=True, save_label="头像照片")
        finally:
            self._avatar_preview_pending = False

    async def confirm_photo_save(self, image_url: str, label: str = "头像照片") -> None:
        if getattr(self, "_avatar_save_prompt_pending", False):
            return
        self._avatar_save_prompt_pending = True
        entry = self._secondary_stack[-1] if self._secondary_stack else None
        scope = self._cache_scope()
        try:
            await self._avatar_press_feedback()
            if (scope != self._cache_scope() or not entry or entry.get("kind") != "image"
                    or entry.get("closing") or not self._secondary_stack
                    or self._secondary_stack[-1] is not entry):
                return

            async def save(_: Any = None) -> None:
                self.close_dialog()
                if (scope == self._cache_scope() and self._secondary_stack
                        and self._secondary_stack[-1] is entry and not entry.get("closing")):
                    await self.save_photo(image_url, scope, label=label)

            self.show_dialog(
                f"保存{label}",
                ft.Text(f"是否保存这张完整的{label}？", color=self.palette.text),
                [ft.TextButton("取消", on_click=lambda _: self.close_dialog()),
                 ft.TextButton("保存", on_click=save)],
            )
        finally:
            self._avatar_save_prompt_pending = False

    def _read_photo(self, image_url: str, scope: str) -> tuple[bytes, str]:
        # 受限读取并验证图片格式，用户选择的原始文件只用于读取，不纳入临时附件清理。
        path = self.store.media_path(scope, image_url)
        if not path.is_file():
            self.store.save_media(scope, image_url)
        if not path.is_file():
            raise ApiError("未能获取图片，请检查网络后重试")
        with path.open("rb") as file:
            content = file.read(25 * 1024 * 1024 + 1)
        if len(content) > 25 * 1024 * 1024:
            raise ApiError("图片过大，无法保存")
        if content.startswith(b"\x89PNG\r\n\x1a\n"):
            extension = "png"
        elif content.startswith(b"\xff\xd8\xff"):
            extension = "jpg"
        elif content.startswith((b"GIF87a", b"GIF89a")):
            extension = "gif"
        elif content.startswith(b"RIFF") and content[8:12] == b"WEBP":
            extension = "webp"
        else:
            raise ApiError("图片格式无法识别")
        return content, extension

    async def save_photo(self, image_url: str, scope: str, *, label: str = "头像照片") -> None:
        if getattr(self, "_saving_avatar_photo", False) or scope != self._cache_scope():
            return
        self._saving_avatar_photo = True
        try:
            content, extension = await asyncio.to_thread(self._read_photo, image_url, scope)
            if scope != self._cache_scope():
                return
            saved = await ft.FilePicker().save_file(
                dialog_title=f"保存{label}",
                file_name=f"JIMI_{label}_{time.strftime('%Y%m%d_%H%M%S')}.{extension}",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=[extension],
                src_bytes=content,
            )
            if saved and scope == self._cache_scope():
                self.show_snack(f"{label}已保存到所选位置")
        except Exception as exc:
            if scope == self._cache_scope():
                self.show_snack(f"保存失败：{exc}", True)
        finally:
            self._saving_avatar_photo = False

    def open_chat_image_viewer(self, message: dict[str, Any]) -> None:
        gallery = []
        selected = None
        key = self._message_cache_id(message)
        for item in self.chat_messages:
            if item.get("type") != "image":
                continue
            url = str(item.get("_local_image") or "") or self.api.absolute_media_url(str(item.get("media_url") or ""))
            if not url:
                continue
            if self._message_cache_id(item) == key:
                selected = len(gallery)
            gallery.append((url, not bool(item.get("_send_state"))))
        if selected is None:
            url = str(message.get("_local_image") or "") or self.api.absolute_media_url(str(message.get("media_url") or ""))
            if not url:
                return
            selected = len(gallery)
            gallery.append((url, not bool(message.get("_send_state"))))
        self.open_image_viewer(gallery[selected][0], allow_save=gallery[selected][1],
                               gallery=gallery, selected_index=selected)

    def open_image_viewer(self, image_url: str, *, allow_save: bool = True, save_label: str = "图片",
                          gallery: list[tuple[str, bool]] | None = None, selected_index: int = 0) -> None:
        # 查看器持有当前图片序列和来源几何；关闭时恢复来源，保存需要用户明确操作。
        image_url = str(image_url or "").strip()
        if not image_url:
            return
        photos = list(gallery or [(image_url, allow_save)])
        current_index = selected_index if 0 <= selected_index < len(photos) else 0
        download_container = None

        def image_page(url, can_save):
            source = self._media_source(url)
            holder = ft.GestureDetector(expand=True)
            scale = start_scale = 1.0

            def start_zoom(_):
                nonlocal start_scale
                start_scale = scale

            def update_zoom(event):
                nonlocal scale
                scale = max(1.0, min(5.0, start_scale * float(event.scale)))
                if gallery and zoom.pan_enabled != (scale > 1.01):
                    zoom.pan_enabled = scale > 1.01
                    zoom.update()

            zoom = ft.InteractiveViewer(expand=True, min_scale=1, max_scale=5,
                pan_enabled=not gallery, on_interaction_start=start_zoom,
                on_interaction_update=update_zoom,
                content=ft.Container(expand=True, alignment=ft.Alignment.CENTER,
                    content=ft.Image(src=source, fit=ft.BoxFit.CONTAIN, expand=True)))

            def toggle_reading(_):
                nonlocal scale, start_scale
                if holder.content is zoom:
                    # Sliver children get tight screen width and unrestricted height.
                    # Even a panorama taller than 5 viewports can be read to the end.
                    holder.content = ft.ListView(expand=True, padding=0, spacing=0,
                        controls=[ft.Image(src=source, fit=ft.BoxFit.FIT_WIDTH)])
                else:
                    scale = start_scale = 1.0
                    zoom.pan_enabled = not gallery
                    holder.content = zoom
                holder.update()

            async def long_press(_):
                await self.confirm_photo_save(url, save_label)

            holder.content = zoom
            holder.on_double_tap = toggle_reading
            if can_save:
                holder.on_long_press = long_press
            return holder

        pages = [image_page(url, can_save) for url, can_save in photos]
        viewer = pages[current_index]
        if gallery:
            def changed(event: Any) -> None:
                nonlocal current_index
                index = int(event.data)
                if not 0 <= index < len(photos):
                    return
                current_index = index
                if download_container is not None:
                    download_container.visible = photos[index][1]
                self.page.update()
            viewer = ft.PageView(expand=True, controls=pages, selected_index=current_index,
                                 horizontal=True, on_change=changed)
        close_button = ft.Container(
            width=44,
            height=44,
            border_radius=22,
            bgcolor=_with_opacity(0.58, "#000000"),
            alignment=ft.Alignment.CENTER,
            on_click=self.go_back,
            content=ft.Icon(
                ft.Icons.ARROW_BACK_IOS_NEW_ROUNDED,
                color="#FFFFFF",
                size=21,
            ),
        )
        view = ft.Stack(
            expand=True,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            controls=[
                ft.Container(expand=True, bgcolor="#000000", content=viewer),
                ft.Container(
                    left=0,
                    right=0,
                    top=0,
                    content=ft.SafeArea(
                        content=ft.Container(
                            padding=ft.Padding(12, 8, 12, 0),
                            alignment=ft.Alignment.TOP_LEFT,
                            content=close_button,
                        )
                    ),
                ),
            ],
        )
        if allow_save or gallery:
            scope = self._cache_scope()

            async def download_photo(_: Any = None) -> None:
                # 下载按钮直接保存，不再多弹一层确认；长按仍保留确认弹窗。
                url, enabled = photos[current_index]
                if enabled:
                    await self.save_photo(url, scope, label=save_label)

            download_container = ft.Container(
                left=0, bottom=0,
                visible=photos[current_index][1],
                content=ft.SafeArea(content=ft.Container(
                    padding=ft.Padding(16, 0, 0, 16),
                    content=ft.Container(
                        width=48, height=48, border_radius=24,
                        bgcolor=_with_opacity(0.78, "#62626A"),
                        alignment=ft.Alignment.CENTER,
                        tooltip=f"保存{save_label}", on_click=download_photo,
                        content=ft.Icon(ft.Icons.DOWNLOAD_ROUNDED, color="#FFFFFF", size=24),
                    ),
                )),
            )
            view.controls.append(download_container)
        chrome = view.controls[1:]
        for control in chrome:
            control.opacity = 0.0
            control.ignore_interactions = True
            control.animate_opacity = ft.Animation(120, ft.AnimationCurve.EASE_OUT_CUBIC)
        self.show_secondary(
            view,
            origin=ft.Alignment.CENTER,
            kind="image",
            fullscreen=True,
        )
        if self._secondary_stack and self._secondary_stack[-1]["body"].content is view:
            self._secondary_stack[-1]["image_chrome"] = chrome

    def _group_assistant_name(self, group: dict[str, Any] | None = None) -> str:
        if group is None:
            group = self.active_group_info or (self.active_chat or {}).get("raw") or {}
        name = str(group.get("ai_name") or AI_NAME).strip()
        return name or AI_NAME

    def _group_assistant_managed(self) -> bool:
        if (self.active_chat or {}).get("type") != "group":
            return False
        info = self.active_group_info or (self.active_chat or {}).get("raw") or {}
        return info.get("ai_managed") is True

    def _group_member_details(self) -> list[dict[str, Any]]:
        info = self.active_group_info or {}
        details = info.get("member_details", [])
        if isinstance(details, list):
            return [dict(item, nickname=self._group_assistant_name(info))
                    if item.get("phone") == AI_ID else item
                    for item in details if isinstance(item, dict)]
        return []

    def resolve_mentions(self, text: str) -> tuple[list[str], str | None]:
        # 从显示文本与待选成员解析真正成员标识，群助手提示独立提取，不能把昵称直接当账号。
        mentions = set(self.pending_mentions)
        ai_prompt: str | None = None
        for member in self._group_member_details():
            phone = str(member.get("phone") or "")
            # 无昵称成员从选择器记录 pending_mentions，不把“用户”匹配为所有人。
            name = self._group_assistant_name() if phone == AI_ID else str(member.get("nickname") or "").strip()
            if name == phone:
                continue
            if not name:
                continue
            mentioned = bool(re.search(rf"@{re.escape(name)}(?:\s|$|[，。！？,.!?：:])", text))
            if mentioned:
                if phone == AI_ID:
                    mentions.add(AI_ID)
                    match = re.search(
                        rf"@{re.escape(name)}[\s，,:：]*(.*)",
                        text,
                        flags=re.S,
                    )
                    ai_prompt = (match.group(1).strip() if match else "") or text.strip()
                else:
                    mentions.add(phone)
        if AI_ID in self.pending_mentions and ai_prompt is None:
            match = re.search(rf"@{re.escape(self._group_assistant_name())}[\s，,:：]*(.*)", text, flags=re.S)
            if match and re.search(rf"@{re.escape(self._group_assistant_name())}(?:\s|$|[，。！？,.!?：:])", text):
                ai_prompt = match.group(1).strip() or text.strip()
        if ai_prompt is None:
            mentions.discard(AI_ID)
        actual = [phone for phone in mentions if phone and (phone != AI_ID or self._group_assistant_managed())]
        return actual, ai_prompt

    def show_chat_error(self, exc: Exception) -> None:
        code = getattr(exc, "code", "")
        if code in {"PLUS_LIMIT_REACHED", "PLUS_STATUS_UNAVAILABLE", "PLUS_COUNTER_UNAVAILABLE"}:
            self._show_plus_quota_hint()
            self._queue_plus_sync()
            return
        if code in {"ACCOUNT_FULL_BANNED", "CONTENT_FULL_BANNED"}:
            # call_api has already mounted the persistent full-ban explanation.
            return
        if code in {"ACCOUNT_BANNED", "CONTENT_WARNING", "CONTENT_BANNED", "CONTENT_REJECTED", "MODERATION_UNAVAILABLE"}:
            title = {"ACCOUNT_BANNED": "聊天功能已被封禁", "CONTENT_WARNING": "违规警告",
                     "CONTENT_BANNED": "违规处理", "CONTENT_REJECTED": "消息未发送",
                     "MODERATION_UNAVAILABLE": "消息未发送"}[code]
            actions = [ft.TextButton("我知道了", on_click=lambda _: self.close_dialog())]
            if code in {"ACCOUNT_BANNED", "CONTENT_BANNED"}:
                self._ban_appeals.chat_scope = self._cache_scope()
                actions.insert(0, self._ban_appeals.button(from_dialog=True))
            self.show_dialog(
                title,
                ft.Text(str(exc), color=self.palette.text),
                actions=actions,
                scrollable=True,
            )
        else:
            self.show_snack(str(exc), True)

    @feature_action("send_messages")
    async def send_chat_message(self, _: Any = None, *, retry_message: dict[str, Any] | None = None) -> None:
        # 先发布带稳定客户端 ID 的待发消息，再提交服务端；普通消息确认后才进入兼容群 AI 流程。
        chat = self.active_chat
        if not chat or self.chat_input is None:
            return
        text = str(retry_message.get("msg") or "") if retry_message else self.chat_input.value.strip()
        if not text:
            return
        mentions: list[str] = []
        ai_prompt: str | None = None
        if chat["type"] == "group":
            mentions, ai_prompt = self.resolve_mentions(text)
        # Cached group summaries from older releases have no ai_managed flag.
        # Deliver the human message first; the server response selects managed
        # or legacy inference. Legacy _run_ai still checks its own quota.
        # 重发点击使用失败气泡中的文本和原 client_message_id。用户此时可能正在编辑另一条
        # 消息，所以重发不应清空当前草稿，重复点击也要经过下方的发送中集合。
        if not retry_message:
            self.chat_input.value = ""
            self.chat_input.update()
            self._chat_composer.changed()
            self.pending_mentions.clear()
        epoch = self.chat_epoch
        scope, phone, chat = self._cache_scope(), self.phone, dict(chat)
        # epoch 只约束当前页面；发送结果还须落回原 scope/房间，返回或切号不等于撤销已提交的消息。
        outgoing = dict(retry_message) if retry_message else self._new_outgoing(text, mentions=mentions)
        token = (*self._outgoing_room(chat, scope), outgoing["client_message_id"])
        if token in self._sending_ids or (retry_message and not self._outgoing_retry_allowed(outgoing, chat, scope)):
            return
        self._sending_ids.add(token)
        outgoing.update(_send_state="sending")
        self._publish_outgoing(chat, scope, outgoing)
        self.page.run_task(self._scroll_outgoing_latest, epoch)
        try:
            sent_result = await self.call_api(
                self.api.send_message,
                phone,
                str(chat["id"]),
                str(chat["type"]),
                text,
                "text",
                "",
                None,
                mentions,
                outgoing["client_message_id"],
            )
            self._confirm_outgoing(sent_result, outgoing, chat, scope)
            if epoch != self.chat_epoch or scope != self._cache_scope():
                return
            # 自己发言是明确的定位意图：直接到底，再在布局稳定后校正，
            # 不受原先阅读位置或正在进行的滚动动画影响。
            await self._scroll_chat_to_latest(instant=False, expected_epoch=epoch)
            await self.load_chat_messages(epoch, initial=False, force_bottom=True)
            if ai_prompt and chat["type"] == "group" and sent_result.get("group_ai_handled") is not True:
                # 服务端只保存占位与回答；AI 推理与联网搜索由手机端直接完成。
                try:
                    begin = await self.call_api(
                        self.api.group_ai_begin,
                        self.phone,
                        str(chat["id"]),
                    )
                    message_id = str(begin.get("message_id") or "")
                    await self.load_chat_messages(
                        epoch, initial=False, force_bottom=True
                    )
                    try:
                        result = await self.call_api(
                            self._run_ai,
                            ai_prompt,
                            [],
                            GROUP_AI_PROMPT,
                        )
                        answer = str(result.get("answer") or "").strip()
                    except ApiError as exc:
                        if exc.code in {"PLUS_LIMIT_REACHED", "PLUS_STATUS_UNAVAILABLE", "PLUS_COUNTER_UNAVAILABLE"}:
                            self.show_chat_error(exc)
                            answer = "本周期提问次数已用完，请等待重置或联系管理员调整额度喵"
                        else:
                            answer = "小基米这次没有成功回答，请稍后再试喵"
                    except Exception:
                        answer = "小基米这次没有成功回答，请稍后再试喵"
                    if not message_id:
                        raise ApiError("服务端没有返回小基米临时消息编号")
                    complete_error: ApiError | None = None
                    for attempt in range(3):
                        try:
                            await self.call_api(
                                self.api.group_ai_complete,
                                self.phone,
                                str(chat["id"]),
                                message_id,
                                answer,
                            )
                            complete_error = None
                            break
                        except ApiError as exc:
                            complete_error = exc
                            if attempt < 2:
                                await asyncio.sleep(0.55 * (attempt + 1))
                    if complete_error is not None:
                        raise complete_error
                except ApiError as exc:
                    self.show_chat_error(exc)
                # group_ai_complete 会原地修改占位记录，必须重载而不能只拉增量。
                await self.load_chat_messages(epoch, initial=True, force_bottom=True)
        except ApiError as exc:
            outgoing.update(_send_state="failed", _send_error=str(exc))
            current = self._publish_outgoing(chat, scope, outgoing)
            if current and current.get("_send_state") == "failed" and epoch == self.chat_epoch and scope == self._cache_scope():
                self.show_chat_error(exc)
        finally:
            self._finish_outgoing(token)

    @feature_action("chat_images")
    def open_chat_image_options(self, _: Any = None) -> None:
        if not self.active_chat or self._chat_image_picker_busy:
            return
        epoch, phone = self.chat_epoch, self.phone
        # 每次重新打开都默认压缩，不让上一次的原图选项影响下一次发送。
        original = ft.Checkbox(label="原图", value=False)
        choosing = False

        async def choose(_: Any = None) -> None:
            nonlocal choosing
            if choosing:
                return
            choosing = True
            send_original = bool(original.value)
            self.close_dialog()
            if epoch != self.chat_epoch or phone != self.phone:
                return
            await self.pick_chat_image(original=send_original)

        self.show_dialog(
            "发送图片",
            ft.Column(
                tight=True,
                spacing=8,
                controls=[
                    ft.Text("默认压缩发送，节省流量；勾选原图可保留原始文件。",
                            size=14, color=self.palette.subtext),
                    original,
                    ft.Text("单张发送文件不超过 8MB", size=12, color=self.palette.subtext),
                ],
            ),
            [
                ft.TextButton("取消", on_click=lambda _: self.close_dialog()),
                ft.FilledButton("选择图片并发送", on_click=choose),
            ],
        )

    @feature_action("chat_images")
    async def pick_chat_image(self, _: Any = None, *, original: bool = False) -> None:
        # 选择与读取期间冻结账号/房间，先保存待发图片副本，再进入可重试的上传和消息确认流程。
        chat = self.active_chat
        if not chat or self._chat_image_picker_busy:
            return
        self._chat_image_picker_busy = True
        epoch, session, scope = self.chat_epoch, self.session, self._cache_scope()
        def current():
            return (session is self.session and scope == self._cache_scope()
                    and epoch == self.chat_epoch and not self._stopped)
        try:
            files = await ft.FilePicker().pick_files(
                dialog_title="选择聊天图片",
                allow_multiple=False,
                with_data=bool(getattr(self.page, "web", False)),
                # Android 原生选择器在 IO 线程压缩，避免 Python 主线程编码。
                # 0 明确关闭压缩；重试直接复用下方保存的文件，不反复转码。
                compression_quality=0 if original else 82,
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["png", "jpg", "jpeg", "gif", "webp"],
            )
            if not files:
                return
            if not current():
                return
            if not self.feature_enabled("chat_images"):
                raise ApiError("管理员已关闭图片上传")
            selected = files[0]
            content = await _selected_image_bytes(selected, 8 * 1024 * 1024,
                "原图超过 8MB，请取消原图选项后重试" if original else "压缩后的图片仍超过 8MB，请选择较小的图片")
            if not current():
                return
            outgoing = self._new_outgoing("", "image", _upload_filename=selected.name,
                                          _image_original=original)
            path = self.store.root / "outgoing_images" / scope / (outgoing["client_message_id"] + ".img")
            def save_local() -> None:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            try:
                await asyncio.to_thread(save_local)
            except OSError:
                await asyncio.to_thread(path.unlink, missing_ok=True)
                raise
            if not current():
                await asyncio.to_thread(path.unlink, missing_ok=True)
                return
            outgoing["_local_image"] = str(path)
            await self._send_outgoing_image(outgoing, dict(chat), scope, epoch)
        except (ApiError, OSError) as exc:
            if current():
                self.show_chat_error(exc)
        finally:
            self._chat_image_picker_busy = False

    async def _send_outgoing_image(self, outgoing: dict[str, Any], chat: dict[str, Any], scope: str, epoch: int) -> None:
        # 上传成功地址随待发记录保存；消息重试复用既有图片和客户端 ID，finally 释放发送令牌。
        token = (*self._outgoing_room(chat, scope), outgoing["client_message_id"])
        if (token in self._sending_ids
                or (outgoing.get("_send_state") == "failed" and not self._outgoing_retry_allowed(outgoing, chat, scope))):
            return
        self._sending_ids.add(token)
        outgoing["_send_state"] = "sending"
        self._publish_outgoing(chat, scope, outgoing)
        self.page.run_task(self._scroll_outgoing_latest, epoch)
        try:
            if not outgoing.get("media_url"):
                if not self.feature_enabled("chat_images"):
                    raise ApiError("管理员已关闭图片上传")
                content = await asyncio.to_thread(Path(outgoing["_local_image"]).read_bytes)
                if not self.feature_enabled("chat_images"):
                    raise ApiError("管理员已关闭图片上传")
                upload = await self.call_api(
                    self.api.upload_bytes, "/api/upload_chat_image", {"sender": outgoing["sender"]},
                    outgoing.get("_upload_filename") or "image.png", content)
                outgoing["media_url"] = str(upload.get("media_url") or "")
                if not outgoing["media_url"]:
                    raise ApiError("图片上传未完成，请重试")
                self._publish_outgoing(chat, scope, outgoing)
            if not self.feature_enabled("chat_images"):
                raise ApiError("管理员已关闭图片上传")
            sent_result = await self.call_api(
                self.api.send_message,
                outgoing["sender"],
                str(chat["id"]),
                str(chat["type"]),
                "",
                "image",
                outgoing["media_url"],
                None,
                [],
                outgoing["client_message_id"],
            )
            self._confirm_outgoing(sent_result, outgoing, chat, scope)
            if epoch != self.chat_epoch or scope != self._cache_scope():
                return
            await self._scroll_chat_to_latest(instant=False, expected_epoch=epoch)
            await self.load_chat_messages(
                epoch, initial=False, force_bottom=True
            )
        except (ApiError, OSError) as exc:
            outgoing.update(_send_state="failed", _send_error=str(exc))
            current = self._publish_outgoing(chat, scope, outgoing)
            if current and current.get("_send_state") == "failed" and epoch == self.chat_epoch and scope == self._cache_scope():
                self.show_chat_error(exc)
        finally:
            self._finish_outgoing(token)

    async def _insert_group_mention(self, member: dict[str, Any]) -> None:
        field = self.chat_input
        phone = str(member.get("phone") or "")
        if (
            not phone or phone == self.phone or field is None
            or (self.active_chat or {}).get("type") != "group"
            or not self._secondary_stack or self._secondary_stack[-1].get("kind") != "chat"
            or self._secondary_stack[-1].get("closing") or not field.can_request_focus
        ):
            return
        name = self._chat_display_name(member)
        prefix = str(field.value or "")
        separator = " " if prefix and not prefix[-1].isspace() else ""
        self.pending_mentions.add(phone)
        field.value = f"{prefix}{separator}@{name} "
        # Flutter caret offsets use UTF-16, including emoji in drafts/nicknames.
        end = len(field.value.encode("utf-16-le")) // 2
        field.selection = ft.TextSelection(base_offset=end, extent_offset=end)
        field.update()
        self._chat_composer.changed()
        await field.focus()

    def open_mention_dialog(self, _: Any = None) -> None:
        if not self.active_chat or self.active_chat.get("type") != "group":
            return
        members = self._group_member_details()
        if not members:
            self.page.run_task(self.load_group_for_mentions)
            return
        choices: list[ft.Control] = []

        for member in members:
            phone = str(member.get("phone") or "")
            if phone == self.phone:
                continue
            name = self._chat_display_name(member)

            async def select(_: Any, value: dict[str, Any] = dict(member)) -> None:
                self.close_dialog()
                await self._insert_group_mention(value)

            choices.append(
                ft.Container(
                    height=58,
                    padding=ft.Padding(8, 6, 8, 6),
                    border_radius=14,
                    on_click=select,
                    ink=True,
                    ink_color=_with_opacity(0.10, self.palette.accent),
                    content=ft.Row(
                        controls=[
                            self.avatar(name, str(member.get("avatar") or ""), radius=20),
                            ft.Column(
                                tight=True,
                                spacing=1,
                                controls=[
                                    ft.Text(name, size=14, weight=ft.FontWeight.W_600, color=self.palette.text),
                                    ft.Text(
                                        "联网小助手" if phone == AI_ID else "群成员",
                                        size=11,
                                        color=self.palette.accent if phone == AI_ID else self.palette.subtext,
                                    ),
                                ],
                            ),
                        ],
                    ),
                )
            )
        self.show_dialog(
            "@ 群成员",
            ft.Container(
                height=min(360, max(80, len(choices) * 60)),
                content=ft.ListView(spacing=3, controls=choices),
            ),
            [ft.TextButton("取消", on_click=lambda __: self.close_dialog())],
        )

    async def load_group_for_mentions(self) -> None:
        chat = self.active_chat
        if not chat or chat.get("type") != "group":
            return
        scope, epoch, phone, group_id = self._cache_scope(), self.chat_epoch, self.phone, str(chat["id"])

        def current() -> bool:
            return bool(not self._stopped and scope == self._cache_scope() and epoch == self.chat_epoch
                        and self.phone == phone and self.active_chat and self.active_chat.get("type") == "group"
                        and str(self.active_chat.get("id")) == group_id)

        try:
            result = await self.call_api(self.api.group_info, phone, group_id)
            if not current():
                return
            group = dict(result.get("group") or {})
            if str(group.get("id") or "") != group_id:
                raise ApiError("群聊信息不匹配，请重试")
            self.active_group_info = group
            self.open_mention_dialog()
        except ApiError as exc:
            if current():
                self.show_snack(str(exc), True)

    # ---------------------------- 群设置 ----------------------------
    @feature_action("group_assistant")
    def open_group_assistant_settings(self, group: dict[str, Any]) -> None:
        from jimi_group_assistant_ui import open_settings
        open_settings(self, group)

    def _apply_group_assistant_settings(self, group: dict[str, Any], updated: dict[str, Any]) -> None:
        # 把服务器确认的助手设置同步到群摘要和当前群详情，避免列表与详情显示不同状态。
        group_id = str(group.get("id") or "")
        if not group_id or str(updated.get("id") or "") != group_id:
            raise ApiError("群助手设置返回无效，请稍后重试")
        self._group_settings_revision += 1
        group.update(updated)
        for item in self.groups:
            if str(item.get("id") or "") == group_id:
                item.update(updated)
        if str((self.active_group_info or {}).get("id") or "") == group_id:
            self.active_group_info = dict(group)
        if self.active_chat and self.active_chat.get("type") == "group" and str(self.active_chat.get("id")) == group_id:
            self.active_chat["raw"] = dict(group)
            self.render_chat_messages()
        labels = getattr(self, "_group_assistant_labels", None)
        if labels and labels[0] == group_id:
            labels[1].value = self._group_assistant_name(group)
            labels[2].value = (f"开启后可 @{self._group_assistant_name(group)} 提问"
                               if str(group.get("owner") or "") == self.phone else "由群主控制开启和关闭")
            for control in labels[1:]:
                try:
                    control.update()
                except (AssertionError, RuntimeError):
                    pass
        member_labels = getattr(self, "_group_assistant_member_labels", None)
        if member_labels and member_labels[0] == group_id:
            for title, subtitle, holder in member_labels[1]:
                title.value = subtitle.value = self._group_assistant_name(group)
                ai_member = next((item for item in group.get("member_details", [])
                                  if isinstance(item, dict) and item.get("phone") == AI_ID), {})
                holder.content = self.avatar(title.value, str(ai_member.get("avatar") or ""), radius=21)
                for control in (title, subtitle, holder):
                    try:
                        control.update()
                    except (AssertionError, RuntimeError):
                        pass
        self._queue_cache("contacts", {"friends": self.friends, "groups": self.groups})
        self.render_contact_list(update=False)
        compose_design.sync(self)

    @feature_action("group_settings")
    def open_group_settings(self, group: dict[str, Any]) -> None:
        self._group_settings_revision += 1
        group_id = str(group.get("id") or (self.active_chat or {}).get("id") or "")
        if not group_id:
            self.show_snack("群聊信息不完整", True)
            return
        known = self.active_group_info or {}
        data = dict(known) if str(known.get("id") or "") == group_id else {}
        data.update(group)
        data.setdefault("id", group_id)
        if not data.get("member_details"):
            self.show_secondary(
                ft.Container(
                    expand=True,
                    bgcolor=self.palette.bg,
                    content=ft.Column(
                        controls=[
                            self.page_header("群设置", back=self.go_back),
                            self.empty_state(
                                ft.Icons.GROUPS_OUTLINED,
                                "正在读取群设置",
                                "请稍候",
                            ),
                        ],
                        expand=True,
                    ),
                ),
                origin=ft.Alignment(0.78, -0.88),
                kind="group_settings",
            )
            entry = self._secondary_stack[-1]
            entry["group_settings_data"] = data
            self.page.run_task(self.fetch_group_settings, data, entry, self._group_settings_revision)
            return
        self.active_group_info = data
        view = self.build_group_settings_page(data)
        self.show_secondary(
            view,
            origin=ft.Alignment(0.78, -0.88),
            kind="group_settings",
        )
        entry = self._secondary_stack[-1]
        entry.update(group_settings_data=data, group_settings_view=view)
        self.page.run_task(self.fetch_group_settings, data, entry, self._group_settings_revision)

    async def fetch_group_settings(self, fallback: dict[str, Any],
                                   expected_entry: dict[str, Any] | None = None,
                                   expected_revision: int | None = None) -> None:
        # 刷新群详情时保留路由和目标群标识，过期请求不回填后来打开的设置页。
        revision = self._group_settings_revision if expected_revision is None else expected_revision
        scope = self._cache_scope()
        entry = expected_entry if expected_entry is not None else (
            self._secondary_stack[-1] if self._secondary_stack else None)

        def current() -> bool:
            return bool(revision == self._group_settings_revision and scope == self._cache_scope()
                        and entry and self._secondary_stack and self._secondary_stack[-1] is entry
                        and entry.get("kind") == "group_settings" and not entry.get("closing"))

        if not current():
            return
        try:
            result = await self.call_api(
                self.api.group_info, self.phone, str(fallback.get("id") or "")
            )
            group = dict(result.get("group") or fallback)
            if not current():
                return
            self.active_group_info = group
            previous = entry.get("group_settings_data", fallback)
            view = entry.get("group_settings_view")
            # Refreshing identical data must not remount a scroller or its
            # glass layers, even when a network response lands mid-gesture.
            if view is not None and group == previous:
                return
            await entry["ready"].wait()
            if not current():
                return
            replacement = self.build_group_settings_page(group)
            scroll = getattr(view, "_group_settings_list", None)
            new_scroll = getattr(replacement, "_group_settings_list", None)
            if scroll is not None and new_scroll is not None:
                scroll.controls = new_scroll.controls
                self._hide_detail_scrollbars(scroll)
                if self.liquid_ui:
                    liquid_design.normalize_tree(self, scroll)
                elif self.modern_ui:
                    modern_design.normalize_tree(self, scroll)
                elif self.millennium_ui:
                    millennium_design.normalize_tree(self, scroll)
                scroll.update()
            else:
                self.show_secondary(replacement, origin=ft.Alignment(0.78, -0.88),
                                    kind="group_settings", replace=True)
                entry["group_settings_view"] = replacement
            entry["group_settings_data"] = group
        except ApiError as exc:
            if current():
                self.show_snack(str(exc), True)

    def _back_from_group_settings(self, group: dict[str, Any]) -> None:
        self.go_back()

    def build_group_settings_page(self, group: dict[str, Any]) -> ft.Control:
        # 依据服务端成员和群主关系显示操作入口；菜单只负责展示，权限最终仍由服务端验证。
        group_id = str(group.get("id") or "")
        group_number = str(group.get("group_number") or "")
        name = str(group.get("name") or "群聊")
        owner = str(group.get("owner") or "")
        is_owner = owner == self.phone
        assistant_name = self._group_assistant_name(group)
        assistant_title = ft.Text(assistant_name, size=16, weight=ft.FontWeight.W_700, color=self.palette.text)
        assistant_description = ft.Text(f"开启后可 @{assistant_name} 提问" if is_owner else "由群主控制开启和关闭",
                                        size=12, color=self.palette.subtext)
        self._group_assistant_labels = (group_id, assistant_title, assistant_description)
        from jimi_group_assistant_ui import settings_link
        async def change_ai_enabled(event: Any) -> None:
            await self.set_group_ai_enabled(group, event.control)
        ai_switch = ft.Switch(
            value=group.get("ai_enabled", True) is not False,
            disabled=not is_owner, on_change=change_ai_enabled,
        )
        avatar_holder = ft.Container(
            content=self.avatar(name, str(group.get("avatar") or ""), radius=46, is_group=True)
        )

        async def change_avatar(event: Any) -> None:
            button = event.control
            if button.disabled:
                return
            button.disabled = True
            self.page.update()
            try:
                await self.pick_group_avatar(group, avatar_holder)
            finally:
                button.disabled = False
                self.page.update()

        members = [
            item
            for item in group.get("member_details", [])
            if isinstance(item, dict)
        ]
        member_count = sum(str(member.get("phone") or "") != AI_ID for member in members)
        member_cards: list[ft.Control] = []
        assistant_member_labels = []
        self._group_assistant_member_labels = (group_id, assistant_member_labels)
        for member in members:
            phone = str(member.get("phone") or "")
            nickname = assistant_name if phone == AI_ID else self._chat_display_name(member)
            member_avatar = ft.Container(content=self.avatar(
                nickname, str(member.get("avatar") or ""), radius=21))
            member_title = ft.Text(nickname, size=14, weight=ft.FontWeight.W_600,
                                   color=self.palette.text, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
            member_subtitle = ft.Text(assistant_name if phone == AI_ID else "群成员", size=11,
                                      color=self.palette.subtext)
            if phone == AI_ID:
                assistant_member_labels.append((member_title, member_subtitle, member_avatar))
            trailing: ft.Control
            if phone == AI_ID:
                async def change_ai_avatar(event: Any, holder=member_avatar) -> None:
                    button = event.control
                    if button.disabled:
                        return
                    button.disabled = True
                    self.page.update()
                    try:
                        await self.pick_group_avatar(group, holder, ai=True)
                    finally:
                        button.disabled = False
                        self.page.update()

                trailing = ft.TextButton("更换头像", on_click=change_ai_avatar) if is_owner else ft.Container(
                    padding=ft.Padding(8, 4, 8, 4),
                    border_radius=10,
                    bgcolor=_with_opacity(0.12, self.palette.accent),
                    content=ft.Text("联网 AI", size=10.5, color=self.palette.accent),
                )
            elif phone == owner:
                trailing = ft.Container(
                    padding=ft.Padding(8, 4, 8, 4),
                    border_radius=10,
                    bgcolor=_with_opacity(0.11, "#F59E0B"),
                    content=ft.Text("群主", size=10.5, color="#D97706"),
                )
            elif is_owner:
                remove_member = lambda _, value=dict(member): self.confirm_kick_member(group, value)
                if self.liquid_ui:
                    # Repeating live lenses on every scrolling member adds
                    # GPU filters even when the rest of the row is static.
                    trailing = ft.IconButton(
                        ft.Icons.PERSON_REMOVE_OUTLINED, on_click=remove_member,
                        icon_color=self.palette.danger, icon_size=19,
                        width=38, height=38, tooltip="移出群聊",
                    )
                else:
                    trailing = self.round_icon_button(
                        ft.Icons.PERSON_REMOVE_OUTLINED, remove_member,
                        color=self.palette.danger, size=38, tooltip="移出群聊",
                    )
            else:
                trailing = ft.Container(width=38)
            member_cards.append(
                ft.Container(
                    data=f"group-member:{phone}",
                    padding=ft.Padding(10, 8, 10, 8),
                    border_radius=15,
                    bgcolor=self.palette.input,
                    content=ft.Row(
                        controls=[
                            member_avatar,
                            ft.Container(
                                expand=True,
                                content=ft.Column(
                                    tight=True,
                                    spacing=1,
                                    controls=[
                                        member_title,
                                        member_subtitle,
                                    ],
                                ),
                            ),
                            trailing,
                        ],
                        spacing=10,
                    ),
                )
            )
        actions: list[ft.Control] = []
        if is_owner:
            actions.extend(
                [
                    self.primary_button(
                        "邀请成员",
                        lambda _: self.open_group_invite_dialog(group),
                        icon=ft.Icons.PERSON_ADD_ALT_1_ROUNDED,
                        expand=True,
                    ),
                    self.primary_button(
                        "解散群聊",
                        lambda _: self.confirm_disband_group(group),
                        icon=ft.Icons.DELETE_OUTLINE_ROUNDED,
                        expand=True,
                        danger=True,
                    ),
                ]
            )
        # Keep the member section visually continuous while giving each row
        # its own lazy-list child. One giant Column inside a glass card forces
        # Flutter to lay out/paint the entire membership on every scroll.
        section_fill = (_with_opacity(0.84 if self.dark else 0.78, self.palette.card)
                        if self.liquid_ui else self.palette.card)
        section_edge = ft.BorderSide(0.7, self.palette.border)

        def member_section_piece(content: ft.Control | None, *, key: str,
                                 padding: ft.Padding, first: bool = False,
                                 last: bool = False) -> ft.Container:
            piece = ft.Container(
                key=key, data=key, content=content, padding=padding,
                bgcolor=section_fill,
                border=ft.Border(left=section_edge, right=section_edge,
                    top=section_edge if first else ft.BorderSide(0, style=ft.BorderStyle.NONE),
                    bottom=section_edge if last else ft.BorderSide(0, style=ft.BorderStyle.NONE)),
                border_radius=ft.BorderRadius(18 if first else 0, 18 if first else 0,
                                             18 if last else 0, 18 if last else 0),
            )
            # A section is painted once across adjacent rows; applying a new
            # chrome gradient/bevel to every slice creates visible seams.
            piece._millennium_role = "member-section"
            return piece

        member_section = [member_section_piece(
            ft.Text(f"群成员（{member_count}人）", size=16,
                    weight=ft.FontWeight.W_700, color=self.palette.text),
            key="group-members-header", padding=ft.Padding(14, 14, 14, 8), first=True,
        )]
        member_section.extend(member_section_piece(
            row, key=str(row.data), padding=ft.Padding(14, 0, 14, 8),
        ) for row in member_cards)
        member_section.append(member_section_piece(
            None, key="group-members-footer", padding=ft.Padding(0, 0, 0, 18), last=True,
        ))
        scroller = ft.ListView(
            expand=True, spacing=0, scroll=ft.ScrollMode.HIDDEN,
            build_controls_on_demand=True, cache_extent=360,
            controls=[
                self.card(
                    ft.Column(
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            avatar_holder,
                            *([ft.Column(
                                tight=True, spacing=2,
                                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    ft.TextButton("更换群头像", on_click=change_avatar),
                                    ft.TextButton("修改群名称", on_click=lambda _: self.open_rename_group_dialog(group)),
                                ],
                            )] if is_owner else []),
                            ft.Text(name, size=23, weight=ft.FontWeight.W_800,
                                    color=self.palette.text, text_align=ft.TextAlign.CENTER),
                            ft.Text(
                                f"{member_count} 位群成员 · 群号 {group_number}" if re.fullmatch(r"[1-9][0-9]{6}", group_number) else f"{member_count} 位群成员 · 群号待同步",
                                size=12, color=self.palette.subtext, text_align=ft.TextAlign.CENTER),
                        ],
                    ), padding=22, radius=22,
                ),
                ft.Container(height=12),
                *member_section,
                ft.Container(height=12),
                self.card(ft.Row(controls=[
                    ft.Container(expand=True, content=ft.Column(tight=True, spacing=4, controls=[
                        assistant_title, assistant_description, settings_link(self, group),
                    ])), ai_switch,
                ]), padding=14, radius=18) if self.feature_enabled("group_assistant") else ft.Container(visible=False),
                *[ft.Container(content=action, padding=ft.Padding(0, 12, 0, 0)) for action in actions],
            ],
        )
        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    self.page_header(
                        "群设置",
                        back=self.go_back,
                    ),
                    ft.Container(
                        expand=True,
                        padding=ft.Padding(16, 4, 16, 16),
                        content=scroller,
                    ),
                ],
            ),
        )
        view._group_settings_list = scroller
        view._group_settings_data = group
        return view

    @feature_action("group_assistant")
    async def set_group_ai_enabled(self, group: dict[str, Any], control: ft.Switch) -> None:
        # 显式提交群助手开关后再更新群数据，不用界面切换推断后台设置。
        self._group_settings_revision += 1
        previous = group.get("ai_enabled", True) is not False
        if str(group.get("owner") or "") != self.phone:
            control.value = previous
            self.show_snack("只有群主可以开启或关闭小基米", True)
            return
        scope, phone = self._cache_scope(), self.phone
        group_id, enabled = str(group.get("id") or ""), bool(control.value)
        control.disabled = True
        self.page.update()
        try:
            result = await self.call_api(self.api.post, "/api/set_group_ai_enabled", {
                "phone": phone, "group_id": group_id, "enabled": enabled})
            if scope != self._cache_scope():
                return
            updated = result.get("group")
            if not isinstance(updated, dict) or not isinstance(updated.get("ai_enabled"), bool):
                raise ApiError("保存失败，请确认服务端已更新")
            group.update(updated)
            control.value = group["ai_enabled"]
            for item in self.groups:
                if str(item.get("id") or "") == group_id:
                    item.update(group)
            if str((self.active_group_info or {}).get("id") or "") == group_id:
                self.active_group_info = dict(group)
            if self.active_chat and self.active_chat.get("type") == "group" and str(self.active_chat.get("id")) == group_id:
                self.active_chat["raw"] = dict(group)
                if not group["ai_enabled"]:
                    self.pending_mentions.discard(AI_ID)
                self.page.run_task(self.load_chat_messages, self.chat_epoch, initial=True, force_bottom=False)
            self._queue_cache("contacts", {"friends": self.friends, "groups": self.groups})
            self.show_snack("小基米已开启" if group["ai_enabled"] else "小基米已关闭")
        except ApiError as exc:
            control.value = previous
            if scope == self._cache_scope():
                self.show_snack(str(exc), True)
        finally:
            control.disabled = False
            self.page.update()

    async def pick_group_avatar(self, group: dict[str, Any], holder: ft.Container, *, ai: bool = False) -> None:
        label = "小基米头像" if ai else "群头像"
        field = "ai_avatar" if ai else "avatar"
        if str(group.get("owner") or "") != self.phone:
            self.show_snack(f"只有群主可以更换{label}", True)
            return
        scope, phone, session = self._cache_scope(), self.phone, self.session
        def current():
            return session is self.session and scope == self._cache_scope() and not self._stopped
        group_id = str(group.get("id") or "")
        try:
            files = await ft.FilePicker().pick_files(
                dialog_title=f"选择{label}", allow_multiple=False, with_data=bool(getattr(self.page, "web", False)),
                compression_quality=88, file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["png", "jpg", "jpeg", "gif", "webp"],
            )
            if not files or not current():
                return
            selected = files[0]
            content = await _selected_image_bytes(selected, 5 * 1024 * 1024, f"{label}不能超过 5MB")
            if not current():
                return
            result = await self.call_api(
                self.api.upload_bytes, "/api/set_group_ai_avatar" if ai else "/api/set_group_avatar",
                {"phone": phone, "group_id": group_id}, selected.name, content,
            )
            if not current():
                return
            updated = dict(result.get("group") or {})
            avatar_url = str(updated.get(field) or result.get(field) or "")
            if not avatar_url:
                raise ApiError(f"服务器未返回{label}，请确认服务端已更新")
            group.update(updated)
            group[field] = avatar_url
            if ai:
                for member in group.get("member_details", []):
                    if str(member.get("phone") or "") == AI_ID:
                        member["avatar"] = avatar_url
            for item in self.groups:
                if str(item.get("id") or "") == group_id:
                    item.update(group)
            if str((self.active_group_info or {}).get("id") or "") == group_id:
                self.active_group_info = dict(group)
            if self.active_chat and self.active_chat.get("type") == "group" and str(self.active_chat.get("id")) == group_id:
                self.active_chat["raw"] = dict(group)
                if not ai:
                    self.active_chat["avatar"] = avatar_url
                    header_avatar = getattr(self, "_chat_header_avatar", None)
                    if header_avatar is not None:
                        header_avatar.content = self.avatar(
                            str(group.get("name") or "群聊"), avatar_url, radius=20, is_group=True)
            self._queue_cache("contacts", {"friends": self.friends, "groups": self.groups})
            holder.content = self.avatar(
                self._group_assistant_name(group) if ai else str(group.get("name") or "群聊"), avatar_url,
                radius=21 if ai else 46, is_group=not ai)
            if ai and self.active_chat and self.active_chat.get("type") == "group" and str(self.active_chat.get("id")) == group_id:
                self.render_chat_messages()
            self.render_contact_list(update=False)
            self.page.update()
            self.show_snack(f"{label}已更新")
        except (ApiError, OSError) as exc:
            if current():
                self.show_snack(str(exc), True)

    def open_rename_group_dialog(self, group: dict[str, Any]) -> None:
        if str(group.get("owner") or "") != self.phone:
            return
        scope = self._cache_scope()
        entry = self._secondary_stack[-1] if self._secondary_stack else None
        field = self.input_field("群名称")
        field.value = str(group.get("name") or "")
        field.max_length = 30
        status = ft.Text("", color=self.palette.danger, size=12)
        busy = False
        async def save(_: Any = None) -> None:
            nonlocal busy
            if busy:
                return
            name = (field.value or "").strip()
            if not name or len(name) > 30:
                status.value = "请输入 1–30 个字的群名称"
                self.page.update()
                return
            busy = True
            button.disabled = True
            self.page.update()
            try:
                result = await self.call_api(self.api.post, "/api/rename_group",
                    {"phone": self.phone, "group_id": str(group["id"]), "name": name})
                if scope != self._cache_scope():
                    return
                group.update(result["group"])
                for item in self.groups:
                    if str(item.get("id")) == str(group["id"]):
                        item.update(group)
                if self.active_chat and self.active_chat.get("type") == "group" and str(self.active_chat.get("id")) == str(group["id"]):
                    self.active_chat.update(name=group["name"], raw=dict(group))
                    self.active_group_info = dict(group)
                    self._chat_title.value = group["name"]
                    header_avatar = getattr(self, "_chat_header_avatar", None)
                    if header_avatar is not None:
                        header_avatar.content = self.avatar(
                            group["name"], str(self.active_chat.get("avatar") or ""),
                            radius=20, is_group=True)
                self._queue_cache("contacts", {"friends": self.friends, "groups": self.groups})
                self.render_contact_list(update=False)
                self.close_dialog()
                if self._secondary_stack and self._secondary_stack[-1] is entry and not entry.get("closing"):
                    self.show_secondary(self.build_group_settings_page(group), kind="group_settings", replace=True)
                self.page.update()
                self.show_snack("群名称已修改")
            except ApiError as exc:
                status.value = str(exc)
            finally:
                busy = False
                button.disabled = False
                if scope == self._cache_scope():
                    self.page.update()
        button = ft.TextButton("保存", on_click=save)
        self.show_dialog("修改群名称", ft.Column(tight=True, controls=[field, status]),
                         [ft.TextButton("取消", on_click=lambda _: self.close_dialog()), button],
                         scrollable=True, floating_actions=True)

    def open_group_invite_dialog(self, group: dict[str, Any]) -> None:
        current = {str(value) for value in group.get("members", [])}
        candidates = [
            friend
            for friend in self.friends
            if str(friend.get("phone") or "") not in current
        ]
        if not candidates:
            self.show_snack("没有可邀请的新好友")
            return
        checks: list[tuple[str, ft.Checkbox]] = []
        controls: list[ft.Control] = []
        for friend in candidates:
            phone = str(friend.get("phone") or "")
            name = self._chat_display_name(friend)
            checkbox = ft.Checkbox(
                value=False,
                active_color=self.palette.accent,
                label=name,
            )
            checks.append((phone, checkbox))
            controls.append(checkbox)

        async def invite(_: Any = None) -> None:
            selected = [phone for phone, checkbox in checks if checkbox.value]
            if not selected:
                self.show_snack("请至少选择一位好友", True)
                return
            try:
                result = await self.call_api(
                    self.api.group_invite,
                    self.phone,
                    str(group.get("id") or ""),
                    selected,
                )
                self.close_dialog()
                updated = dict(result.get("group") or group)
                self.active_group_info = updated
                self.show_snack("已邀请成员")
                self.show_secondary(
                    self.build_group_settings_page(updated),
                    origin=ft.Alignment(0.78, -0.88),
                    kind="group_settings",
                    replace=True,
                )
            except ApiError as exc:
                self.show_snack(str(exc), True)

        self.show_dialog(
            "邀请成员",
            self._dialog_member_list(controls),
            [
                ft.TextButton("取消", on_click=lambda _: self.close_dialog()),
                ft.TextButton("邀请", on_click=invite),
            ],
            scrollable=True,
            floating_actions=True,
        )

    def confirm_kick_member(
        self, group: dict[str, Any], member: dict[str, Any]
    ) -> None:
        name = str(member.get("nickname") or member.get("phone") or "")

        async def kick(_: Any = None) -> None:
            try:
                result = await self.call_api(
                    self.api.group_kick,
                    self.phone,
                    str(group.get("id") or ""),
                    str(member.get("phone") or ""),
                )
                self.close_dialog()
                updated = dict(result.get("group") or group)
                self.active_group_info = updated
                self.show_snack(f"已将{name}移出群聊")
                self.show_secondary(
                    self.build_group_settings_page(updated),
                    origin=ft.Alignment(0.78, -0.88),
                    kind="group_settings",
                    replace=True,
                )
            except ApiError as exc:
                self.show_snack(str(exc), True)

        self.show_dialog(
            "移出群聊",
            ft.Text(f"确定将“{name}”移出群聊吗？", color=self.palette.text),
            [
                ft.TextButton("取消", on_click=lambda _: self.close_dialog()),
                ft.TextButton("移出", on_click=kick),
            ],
        )

    def confirm_disband_group(self, group: dict[str, Any]) -> None:
        # 解散需要专用确认；成功后清理当前群页面并刷新联系人，避免继续操作已失效群。
        scope = self._cache_scope()
        group_id = str(group.get("id") or "")
        token = (scope, "group", group_id)
        if token in self._contact_removals:
            return
        disbanded = False
        async def disband(_: Any = None) -> None:
            nonlocal disbanded
            if disbanded or token in self._contact_removals or scope != self._cache_scope():
                return
            self._contact_removals.add(token)
            progress = None
            error = None
            try:
                progress = self._show_removal_progress("群聊解散中")
                await asyncio.sleep(0)
                await self.call_api(
                    self.api.group_disband,
                    self.phone,
                    group_id,
                )
                disbanded = True
                if scope != self._cache_scope():
                    return
                await self.refresh_contacts(True)
            except ApiError as exc:
                error = exc
            finally:
                if progress is not None:
                    self._close_removal_progress(progress)
                self._contact_removals.discard(token)
            if scope == self._cache_scope():
                if error is not None:
                    self.show_snack(str(error), True)
                elif disbanded:
                    self.return_to_primary("chat", animate=False)
                    self.show_snack("群聊已解散")

        self.show_dialog(
            "解散群聊",
            ft.Text(
                f"确定解散“{group.get('name') or '群聊'}”吗？聊天记录也会删除。",
                color=self.palette.text,
            ),
            [
                ft.TextButton("取消", on_click=lambda _: self.close_dialog()),
                ft.TextButton("解散", on_click=disband),
            ],
        )

    # ---------------------------- 搜索与 AI ----------------------------
    def aurora_gradient(self, rotation: float = 0.0) -> ft.SweepGradient:
        # 使用不对称的明暗分布，让旋转方向一眼可见；首尾仍保持同色避免断口。
        return ft.SweepGradient(
            center=ft.Alignment.CENTER,
            start_angle=0,
            end_angle=math.tau,
            rotation=rotation,
            stops=[0.0, 0.07, 0.16, 0.31, 0.48, 0.65, 0.81, 0.93, 1.0],
            colors=[
                "#B9E2FF",
                "#4285FF",
                "#16D8E8",
                "#7957FF",
                "#B84CFF",
                "#F149B8",
                "#FF8747",
                "#4B8DFF",
                "#B9E2FF",
            ],
        )

    def build_aurora_search_box(self) -> ft.Container:
        if self.modern_ui:
            return modern_design.new_search_box(self)
        # A replacement input gets its own loop; keep the previous light phase.
        self.aurora_active = False
        self.aurora_generation += 1
        self.search_focus_sink = ft.TextButton(
            "",
            width=1,
            height=1,
            opacity=0.0,
            left=-96,
            top=-96,
        )
        self.aurora_input = ft.TextField(
            value=self.search_draft,
            hint_text="搜索内容，或让小基米联网思考",
            prefix_icon=ft.Icons.SEARCH_ROUNDED,
            border=ft.InputBorder.NONE,
            height=56,
            border_radius=18,
            bgcolor="#00000000",
            color=self.palette.text,
            cursor_color=self.palette.accent,
            hint_style=ft.TextStyle(color=self.palette.subtext, size=14),
            content_padding=ft.Padding(14, 12, 14, 12),
            always_call_on_tap=True,
            on_click=self.activate_search_input,
            on_focus=self.activate_search_input,
            on_blur=lambda _: self.set_aurora_focus(False),
            on_tap_outside=self.dismiss_search_input,
            on_submit=lambda _: self.queue_search(self.perform_normal_search),
        )
        inner = ft.Container(
            left=3,
            top=3,
            right=3,
            bottom=3,
            border_radius=18,
            bgcolor=self.palette.input,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=search_composer(self, self.aurora_input),
        )
        self.aurora_color_border = ft.Container(
            left=0,
            top=0,
            right=0,
            bottom=0,
            border_radius=21,
            gradient=self.aurora_gradient(self._aurora_phase),
            opacity=0.0,
            animate_opacity=ft.Animation(320, ft.AnimationCurve.EASE_OUT_CUBIC),
            shadow=[
                ft.BoxShadow(
                    color=_with_opacity(0.48, self.palette.accent),
                    blur_radius=15,
                    spread_radius=1,
                    offset=ft.Offset(0, 2),
                ),
                ft.BoxShadow(
                    color=_with_opacity(0.29, "#4285F4"),
                    blur_radius=34,
                    spread_radius=3,
                    offset=ft.Offset(-7, 3),
                ),
                ft.BoxShadow(
                    color=_with_opacity(0.28, "#21C7D9"),
                    blur_radius=35,
                    spread_radius=3,
                    offset=ft.Offset(-2, 5),
                ),
                ft.BoxShadow(
                    color=_with_opacity(0.30, "#A765FF"),
                    blur_radius=36,
                    spread_radius=3,
                    offset=ft.Offset(5, 4),
                ),
                ft.BoxShadow(
                    color=_with_opacity(0.27, "#E759B5"),
                    blur_radius=37,
                    spread_radius=3,
                    offset=ft.Offset(8, 6),
                ),
                ft.BoxShadow(
                    color=_with_opacity(0.10, _mix_hex(self.palette.accent, "#A765FF", 0.45)),
                    blur_radius=58,
                    spread_radius=9,
                    offset=ft.Offset(0, 8),
                ),
            ],
        )
        self.aurora_border = ft.Container(
            height=62,
            border_radius=21,
            # 圆角容器默认裁剪子控件，会切掉彩光层向外扩散的阴影。
            # 仅内层输入框保留圆角裁剪，让光晕与边线一起淡入淡出。
            clip_behavior=ft.ClipBehavior.NONE,
            bgcolor=self.palette.border,
            shadow=ft.BoxShadow(
                color=_with_opacity(0.08, "#0F172A"),
                blur_radius=18,
                spread_radius=-3,
                offset=ft.Offset(0, 5),
            ),
            offset=ft.Offset(0, 0),
            animate_offset=ft.Animation(240, ft.AnimationCurve.EASE_OUT_CUBIC),
            content=ft.Stack(
                expand=True,
                clip_behavior=ft.ClipBehavior.NONE,
                controls=[self.aurora_color_border, inner],
            ),
        )
        box = ft.Container(
            padding=ft.Padding(10, 5, 10, 2),
            # 外层预留完整的渐隐区，避免光晕被布局边界突然截断。
            content=ft.Stack(
                height=94,
                clip_behavior=ft.ClipBehavior.NONE,
                controls=[
                    self.search_focus_sink,
                    ft.Container(
                        left=0,
                        right=0,
                        top=17,
                        content=self.aurora_border,
                    )
                ],
            ),
        )
        if self.liquid_ui:
            return liquid_design.decorate_search_box(self, box)
        return millennium_design.decorate_search_box(self, box) if self.millennium_ui else box

    def activate_search_input(self, _: Any = None) -> None:
        if self.aurora_input is not None and self.aurora_input.show_cursor is False:
            self.aurora_input.show_cursor = True
            try:
                self.aurora_input.update()
            except Exception:
                pass
        self.set_aurora_focus(True)

    async def dismiss_search_input(self, _: Any = None, *, wait_for_focus: bool = True) -> None:
        # 处理键盘、搜索焦点与转场协调；布局等待不是搜索任务取消标志。
        """退出搜索输入状态，同时真正转移焦点以收起键盘和光标。"""
        if compose_design.dismiss_focus(self):
            return
        if self.aurora_input is not None:
            self.search_draft = str(self.aurora_input.value or "")
            self.aurora_input.show_cursor = False
            try:
                self.aurora_input.update()
            except Exception:
                pass
        self.set_aurora_focus(False)
        focus_sink = self.search_focus_sink
        if focus_sink is None:
            return
        generation = self.aurora_generation
        if not wait_for_focus:
            self.page.run_task(self._dismiss_search_focus, focus_sink, generation)
            return
        await self._dismiss_search_focus(focus_sink, generation)

    async def _dismiss_search_focus(self, focus_sink: ft.Control, generation: int) -> None:
        # A queued dismissal must not steal focus after returning to search or
        # after its retained input was replaced by a newly built search page.
        if (self._stopped or focus_sink is not self.search_focus_sink
                or self.aurora_active or generation != self.aurora_generation):
            return
        try:
            await focus_sink.focus()
        except Exception:
            pass

    def set_aurora_focus(self, active: bool) -> None:
        # TextField emits both focus and click, then another click for cursor
        # repositioning. Only an actual focus transition should restart a loop.
        if self.aurora_active == active:
            return
        self.aurora_active = active
        self._search_suggestions.refresh()
        self.aurora_generation += 1
        generation = self.aurora_generation
        if self.aurora_border is None:
            return
        if self.millennium_ui:
            millennium_design.millennium_aura_focus(self, active)
            return
        if self.modern_ui:
            self.aurora_border.border = ft.Border.all(1.3 if active else 0.8,
                self.palette.text if active else self.palette.border)
            self.aurora_border.offset = ft.Offset(0, -0.018 if active else 0)
            try:
                self.aurora_border.update()
            except Exception:
                pass
            return
        glow = getattr(self, "aurora_color_border", None)
        if glow is None:
            return
        if active:
            glow.gradient = self.aurora_gradient(self._aurora_phase)
            glow.opacity = 1.0
            self.aurora_border.offset = ft.Offset(0, -0.052)
            self.page.run_task(self.rotate_aurora, generation)
        else:
            glow.opacity = 0.0
            self.aurora_border.offset = ft.Offset(0, 0)
        try:
            self.aurora_border.update()
            glow.update()
        except Exception:
            pass

    async def rotate_aurora(self, generation: int) -> None:
        # 只旋转彩光层；焦点变化由透明度插值，不能用渐变直接替换。
        step_count = 96
        while (
            self.aurora_active
            and generation == self.aurora_generation
            and self.active_tab == "search"
            and not self._stopped
        ):
            glow = getattr(self, "aurora_color_border", None)
            if glow is None:
                return
            self._aurora_phase = (self._aurora_phase + math.tau / step_count) % math.tau
            glow.gradient = self.aurora_gradient(self._aurora_phase)
            try:
                glow.update()
            except Exception:
                return
            await asyncio.sleep(4.8 / step_count)
    def thinking_strip_gradient(self, phase: float) -> ft.LinearGradient:
        """生成与电脑端一致的单向流动彩色高光，而不是静止色块。"""
        start = -2.30 + max(0.0, min(1.0, phase)) * 3.65
        return ft.LinearGradient(
            begin=ft.Alignment(start, 0),
            end=ft.Alignment(start + 1.18, 0),
            stops=[0.0, 0.16, 0.38, 0.52, 0.68, 0.84, 1.0],
            colors=[
                _with_opacity(0.0, "#3B82F6"),
                _with_opacity(0.30, "#3B82F6"),
                _with_opacity(0.74, "#22D3EE"),
                _with_opacity(0.98, "#E0F2FE"),
                _with_opacity(0.82, "#C4B5FD"),
                _with_opacity(0.40, "#F9A8D4"),
                _with_opacity(0.0, "#F9A8D4"),
            ],
        )

    def build_thinking_strip(
        self, thin: bool = False
    ) -> tuple[ft.Control, ft.Container]:
        if self.modern_ui:
            height = 3 if thin else 4
            strip = ft.Container(width=96 if thin else 144, height=height,
                content=ft.ProgressBar(value=None, color=self.palette.text,
                    bgcolor=self.palette.input, bar_height=height, border_radius=height))
            return ft.Container(height=20 if thin else 28,
                alignment=ft.Alignment.CENTER, content=strip), strip
        height = 3 if thin else 5
        strip = ft.Container(
            width=92 if thin else 142,
            height=height,
            border_radius=height,
            bgcolor=_with_opacity(0.70, self.palette.input),
            border=ft.Border.all(
                0.65,
                _with_opacity(0.62, self.palette.border),
            ),
            gradient=self.thinking_strip_gradient(0.0),
            shadow=[
                ft.BoxShadow(
                    color=_with_opacity(0.22, "#22D3EE"),
                    blur_radius=9 if thin else 13,
                    spread_radius=0,
                ),
                ft.BoxShadow(
                    color=_with_opacity(0.18, "#A765FF"),
                    blur_radius=12 if thin else 17,
                    spread_radius=0,
                ),
            ],
        )
        host = ft.Container(
            height=20 if thin else 28,
            alignment=ft.Alignment.CENTER,
            content=strip,
        )
        return host, strip

    def start_thinking_strip_animation(
        self, strip: ft.Container, thin: bool = False
    ) -> None:
        self._thinking_animation_generation += 1
        if self.modern_ui:
            return  # The native indeterminate bar animates without a Python paint loop.
        generation = self._thinking_animation_generation
        self.page.run_task(
            self.animate_thinking_strip,
            strip,
            generation,
            thin,
        )

    def stop_thinking_strip_animation(self) -> None:
        self._thinking_animation_generation += 1

    async def animate_thinking_strip(
        self,
        strip: ft.Container,
        generation: int,
        thin: bool = False,
    ) -> None:
        # 手机端保持约 30 FPS；高光离开右侧后从左侧无缝重新进入。
        # 仅为有效 AI 请求维持等待动画，generation 变化后退出，避免隐藏页面永久占用循环。
        step_count = 48
        frame_delay = (1.30 if thin else 1.45) / step_count
        while generation == self._thinking_animation_generation:
            for step in range(step_count):
                if generation != self._thinking_animation_generation:
                    return
                strip.gradient = self.thinking_strip_gradient(
                    step / max(1, step_count - 1)
                )
                try:
                    strip.update()
                except Exception:
                    return
                await asyncio.sleep(frame_delay)

    def build_search_page(self) -> ft.Control:
        self._normal_search_open = False
        self._primary_search_viewport = None
        if self.modern_ui:
            return modern_design.new_search_page(self)
        self.ai_context = []
        self.current_ai_record = None
        self.announcement_text = ft.Text(
            self._announcement_display_text(),
            size=13.5,
            color=self.palette.text,
            selectable=False,
            no_wrap=False,
        )
        announcement = self.card(
            ft.Column(
                tight=True,
                spacing=11,
                controls=[
                    ft.Row(
                        spacing=8,
                        controls=[
                            ft.Icon(
                                ft.Icons.CAMPAIGN_OUTLINED,
                                color=self.palette.accent,
                                size=21,
                            ),
                            ft.Text(
                                "公告",
                                size=16,
                                weight=ft.FontWeight.W_700,
                                color=self.palette.text,
                            ),
                        ],
                    ),
                    ft.SelectionArea(content=self.announcement_text),
                ],
            ),
            padding=16,
            radius=18,
        )
        announcement.visible = self.feature_enabled("announcement")
        announcement.width = max(288, int((self.page.width or 390) - 32))
        self.search_result_host = ft.Container(
            expand=True,
            alignment=ft.Alignment.TOP_CENTER,
            content=ft.ListView(
                expand=True,
                padding=ft.Padding(16, 6, 16, 18 + (0 if self.liquid_ui else self._primary_navigation_clearance())),
                spacing=12,
                controls=[announcement, self._functions.panel()],
            ),
        )
        # 保留公告与小功能首页本身：搜索结果只是覆盖层，离开或返回时可以还原它。
        self._search_home_list = self.search_result_host.content
        search_box = self.build_aurora_search_box()
        normal_button = self.primary_button(
            "搜索",
            lambda _: self.queue_search(self.perform_normal_search),
            icon=ft.Icons.SEARCH_ROUNDED,
            expand=True,
        )
        ai_button = self.primary_button(
            "基米思考",
            lambda _: self.queue_search(self.perform_ai_search),
            icon=ft.Icons.AUTO_AWESOME_ROUNDED,
            expand=True,
        )
        normal_button.visible = self.feature_enabled("local_search")
        ai_button.visible = self.feature_enabled("ai_search")
        search_controls = [
            ft.Container(height=0) if self.oxygen_active and self.feature_enabled("oxygen_assistant") and self.feature_enabled("ai_search") else self.page_header("搜索"),
            search_box,
            ft.Container(
                padding=ft.Padding(16, 0, 16, 12),
                content=ft.Row(
                    spacing=12,
                    controls=[normal_button, ai_button],
                ),
            ),
        ]
        # Keep these controls alive across rotation: rebuilding this page would
        # reset the input, results and AI context. Only their layout changes.
        self._legacy_search_controls = search_controls
        self._legacy_search_result_host = self.search_result_host
        self._legacy_search_scroll = ft.ListView(expand=True, spacing=0)
        self._legacy_search_column = ft.Column(expand=True, spacing=0)
        self._legacy_search_compact = None
        self._sync_legacy_search_layout(update=False)
        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            padding=ft.Padding(0, 0, 0, self._primary_navigation_clearance()) if self.liquid_ui else None,
            content=self._legacy_search_column,
        )
        return self._float_search_header(view, search_controls)

    def search_query(self) -> str:
        return str(self.aurora_input.value if self.aurora_input else "").strip()

    def _capture_search_record(self, query: str | None = None) -> dict[str, Any]:
        # Timestamp the gesture, not the later network completion. Clearing a
        # profile while the catalogue loads must also exclude this request.
        created_at = _dt.datetime.now().astimezone().isoformat(timespec="milliseconds")
        # None 代表由当前输入框发起请求，只有这时才允许用灰色推荐词补空输入。显式传来的
        # query 保持原样。普通搜索和 AI 搜索都接收同一份点击快照，不能等网络回来再读轮播词。
        typed = self.search_query() if query is None else query
        suggestion = self._search_suggestions.accept() if query is None and not typed else ""
        record = {"id": secrets.token_hex(8), "created_at": created_at, "query": typed or suggestion}
        if suggestion:
            # Turn the visible hint into the draft before the next rotation.
            record["profile_suggested_first"] = True
            self.aurora_input.value = suggestion
            self._search_composer.changed()
        return record

    def queue_search(self, action) -> None:
        self.page.run_task(action, record=self._capture_search_record(), session=self.session)

    def _save_search_record(self, record: dict[str, Any]) -> None:
        self.store.add_history(record)
        from jimi_reco_mobile import search

        search(self, record["query"], record["id"], record["created_at"],
               suggested=bool(record.get("profile_suggested_first")))

    @staticmethod
    def _match_search_catalog(query: str, video_db: dict[str, Any]) -> list[dict[str, str]]:
        def match_key(text: str) -> str:
            # Suggestions include a space before 第二季. Catalogue titles often omit it.
            return re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", text.casefold())

        exact, containing_query, related = [], [], []
        query_key = match_key(query)
        for raw_keywords, raw_urls in video_db.items():
            keywords = [part.strip() for part in re.split(r"[,，]", str(raw_keywords)) if part.strip()]
            keys = [match_key(keyword) for keyword in keywords]
            if query_key in keys:
                matches = exact
            elif any(query_key in key for key in keys):
                matches = containing_query
            elif any(key in query_key for key in keys):
                matches = related
            else:
                continue
            for url in raw_urls if isinstance(raw_urls, list) else [raw_urls]:
                if str(url).strip():
                    matches.append({"title": " / ".join(keywords) or query, "url": str(url).strip()})
        return exact + containing_query + related

    def _normal_search_current(self, generation: int, scope: str, host: ft.Container) -> bool:
        pane = self._primary_panes.get("search") if self.liquid_ui or self.oxygen_active else None
        retained = bool(pane is not None and pane.content.content is not None)
        return (not self._stopped and generation == self._normal_search_generation
                and scope == self._cache_scope() and host is self.search_result_host
                and not self._full_account_ban and not self._policy_pending()
                and (retained or (self.active_tab == "search" and not self._secondary_stack)))

    def _defer_search_paint(self) -> bool:
        return bool((self.liquid_ui or self.oxygen_active) and (self.active_tab != "search"
                    or self._secondary_stack or self._navigation_transitioning))

    async def _get_search_catalog(self, scope: str) -> dict[str, Any]:
        # 同一账号合并并发目录下载；shield 防止一个页面取消连带撤销其他使用者的只读请求。
        task = self._search_catalog_requests.get(scope)
        if task is None:
            async def fetch() -> dict[str, Any]:
                if scope != self._cache_scope():
                    raise ApiError("会话已切换", code="STALE_SESSION")
                data = await self.call_api(self.api.get, "/api/video_db")
                catalog = data.get("video_db")
                if not isinstance(catalog, dict):
                    raise ApiError("搜索数据格式不正确", code="INVALID_RESPONSE")
                if scope == self._cache_scope() and not self._stopped:
                    changed = self._search_catalogs.get(scope) != catalog
                    self._search_catalogs[scope] = catalog
                    self._search_catalog_updated[scope] = time.monotonic()
                    if changed:
                        self._queue_cache("search_catalog", {"video_db": catalog})
                return catalog

            task = asyncio.create_task(fetch())
            self._search_catalog_requests[scope] = task

            def completed(done: asyncio.Task) -> None:
                if self._search_catalog_requests.get(scope) is done:
                    self._search_catalog_requests.pop(scope, None)
                if not done.cancelled():
                    done.exception()  # Observe failures even if the requesting page was closed.

            task.add_done_callback(completed)
        try:
            return await asyncio.shield(task)
        finally:
            if task.done() and self._search_catalog_requests.get(scope) is task:
                self._search_catalog_requests.pop(scope, None)

    async def _refresh_normal_search(self, query: str, generation: int, scope: str,
                                     host: ft.Container, history_id: str | None = None, *, record=None) -> None:
        session = self.session
        if record is None and history_id is None:
            record = self._capture_search_record(query)
        pending = (generation, scope, host, record, session)
        if history_id is None and self._normal_search_current(generation, scope, host):
            self._normal_search_pending = pending
        try:
            catalog = await self._get_search_catalog(scope)
            if session is not self.session or not self._normal_search_current(generation, scope, host):
                return
            results = self._match_search_catalog(query, catalog)
            if history_id is None:
                self._save_search_record({**record, "type": "search", "results": results})
            else:
                record = next((item for item in self.store.history if item.get("id") == history_id), None)
                if record is not None and record.get("results") == results:
                    return  # Unchanged data must not flash or duplicate history.
                if record is not None:
                    record["results"] = results
                    self.store.save_history()
            self.render_normal_search_results(query, results)
        except ApiError as exc:
            if not self._normal_search_current(generation, scope, host):
                return
            if history_id is not None and (self._is_connection_error(exc)
                    or exc.code in {"INVALID_RESPONSE", "HTTP_500", "HTTP_502", "HTTP_503", "HTTP_504"}):
                return  # Keep usable local search results during a tunnel outage.
            if compose_design.search_error(self, str(exc)):
                self._retained_search_result = None
                return
            if self._defer_search_paint():
                self._retained_search_result = (generation, scope, host, query, [], str(exc))
            else:
                host.content = self._normal_search_error_content(query, str(exc))
                host.update()
        except asyncio.CancelledError:
            if self._normal_search_current(generation, scope, host):
                raise
        finally:
            if not self._stopped and self._normal_search_pending is pending:
                self._normal_search_pending = None
                compose_design.sync(self)

    @feature_action("local_search")
    async def perform_normal_search(self, _: Any = None, *, query: str | None = None,
                                    session=None, record=None) -> None:
        # 先显示账号本地内容库结果，过期后后台刷新并更新同一历史记录；无缓存时显示加载状态。
        if session is not None and session is not self.session:
            return
        session = self.session
        if record is None:
            record = self._capture_search_record(query)
        query = record["query"]
        if not query:
            self.show_snack("请输入搜索内容", True)
            return
        if self.search_result_host is None:
            return
        self._normal_search_generation += 1
        generation, scope, host = self._normal_search_generation, self._cache_scope(), self.search_result_host
        if self._policy_pending() or self._full_account_ban:
            self.show_snack("请先处理当前账号或协议提示", True)
            return
        # Disk-cache lookup can yield while the home panels are still visible.
        # Back must invalidate this request as soon as the search is accepted.
        self._normal_search_open = True
        from jimi_personalization import record_text

        if not record.get("profile_suggested_first"):
            record_text(self, "search", query)
        self.search_draft = query
        catalog = self._search_catalogs.get(scope)
        if catalog is None and scope not in self._search_catalog_requests:
            cached = await asyncio.get_running_loop().run_in_executor(
                self._request_executor("local"), self.store.read_cache, scope, "search_catalog")
            if session is not self.session or not self._normal_search_current(generation, scope, host):
                return
            catalog = self._search_catalogs.get(scope)
            if catalog is None and isinstance(cached.get("video_db"), dict):
                catalog = cached["video_db"]
                self._search_catalogs[scope] = catalog
        if catalog is not None:
            results = self._match_search_catalog(query, catalog)
            history_id = record["id"]
            self._save_search_record({**record, "type": "search", "results": results})
            self.render_normal_search_results(query, results)
            if time.monotonic() - self._search_catalog_updated.get(scope, float("-inf")) >= 30:
                self.page.run_task(self._refresh_normal_search, query, generation, scope, host, history_id)
            return
        host.content = ft.Container(
            expand=True,
            alignment=ft.Alignment.CENTER,
            content=ft.Column(
                tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.ProgressRing(
                        width=28,
                        height=28,
                        stroke_width=2.5,
                        color=self.palette.accent,
                    ),
                    ft.Text("正在搜索…", size=13, color=self.palette.subtext),
                ],
            ),
        )
        host.update()
        await self._refresh_normal_search(query, generation, scope, host, record=record)

    def _normal_search_error_content(self, query: str, message: str) -> ft.Control:
        return ft.ListView(expand=True, spacing=10,
            padding=(None if self._header_viewport_ready else
                ft.Padding(16, 2, 16, 18 + (0 if self.liquid_ui else self._primary_navigation_clearance()))),
            controls=[self.empty_state(ft.Icons.CLOUD_OFF_ROUNDED, "搜索失败",
                message, expand=False), browser_design.footer(self, query)])

    @feature_action("web_search")
    async def open_network_search(self, query: str) -> None:
        await browser_design.open_search(self, query)

    def render_normal_search_results(
        self, query: str, results: list[dict[str, str]]
    ) -> None:
        if compose_design.search_results(self, query, results):
            self._retained_search_result = None
            return
        if self.search_result_host is None:
            return
        if self._defer_search_paint():
            self._retained_search_result = (
                self._normal_search_generation, self._cache_scope(),
                self.search_result_host, query, results, None)
            return
        self._retained_search_result = None
        cards: list[ft.Control] = []
        if not results:
            cards.append(self.empty_state(
                ft.Icons.SEARCH_OFF_ROUNDED,
                "暂无内容",
                "暂未找到相关内容，可以试试联网搜索。",
                expand=False,
            ))
        else:
            for index, result in enumerate(results, 1):
                url = str(result.get("url") or "")
                title = str(result.get("title") or query)
                open_button = self.primary_button(
                    "打开",
                    lambda _: None,
                    icon=ft.Icons.OPEN_IN_NEW_ROUNDED,
                    expand=True,
                    height=40,
                )
                open_button.on_click = None
                open_button.url = url
                cards.append(
                    self.card(
                        ft.Column(
                            tight=True,
                            spacing=10,
                            controls=[
                                ft.Row(
                                    controls=[
                                        ft.Container(
                                            width=36,
                                            height=36,
                                            border_radius=12,
                                            bgcolor=_with_opacity(0.12, self.palette.accent),
                                            alignment=ft.Alignment.CENTER,
                                            content=ft.Text(
                                                str(index),
                                                size=13,
                                                weight=ft.FontWeight.W_700,
                                                color=self.palette.accent,
                                            ),
                                        ),
                                        ft.Container(
                                            expand=True,
                                            content=ft.Column(
                                                tight=True,
                                                spacing=2,
                                                controls=[
                                                    ft.Text(
                                                        title,
                                                        size=15,
                                                        weight=ft.FontWeight.W_700,
                                                        color=self.palette.text,
                                                        max_lines=2,
                                                        overflow=ft.TextOverflow.ELLIPSIS,
                                                    ),
                                                    ft.Text(
                                                        urllib.parse.urlparse(url).netloc or url,
                                                        size=11,
                                                        color=self.palette.subtext,
                                                        max_lines=1,
                                                        overflow=ft.TextOverflow.ELLIPSIS,
                                                    ),
                                                ],
                                            ),
                                        ),
                                    ],
                                    spacing=10,
                                ),
                                ft.Row(
                                    spacing=8,
                                    controls=[
                                        open_button,
                                        self.round_icon_button(
                                            ft.Icons.SHARE_OUTLINED,
                                            lambda _, value=dict(result): self.open_share_result_dialog(value),
                                            color=self.palette.accent,
                                            size=40,
                                            tooltip="分享给好友",
                                        ),
                                        self.favorite_button("result", dict(result)),
                                    ],
                                ),
                            ],
                        ),
                        padding=14,
                        radius=16,
                        # Sibling result cards do not overlap. The buttons
                        # inside each card still sample that card separately.
                        backdrop_grouped=True,
                    )
                )
        cards.append(browser_design.footer(self, query))
        content = ft.ListView(
            expand=True,
            spacing=10,
            padding=(None if self._header_viewport_ready else
                ft.Padding(16, 2, 16, 18 + (0 if self.liquid_ui else self._primary_navigation_clearance()))),
            controls=cards,
        )
        self.search_result_host.content = content
        self.search_result_host.update()

    @feature_action("ai_search")
    async def perform_ai_search(self, _: Any = None, *, query: str | None = None,
                                session=None, record=None) -> None:
        # AI 页面请求有独立代次；只有账号和代次仍一致才保存历史与展示回答。
        if session is not None and session is not self.session:
            return
        session = self.session
        if record is None:
            record = self._capture_search_record(query)
        query = record["query"]
        if not query:
            self.show_snack("请输入想让小基米思考的问题", True)
            return
        if self.search_result_host is None:
            return
        try:
            self._assert_plus_quota(self._plus_quota_state())
        except ApiError:
            self._show_plus_quota_hint()
            self._queue_plus_sync()
            return
        # AI has its own secondary scene. A retained search below it must
        # still receive its in-flight result instead of keeping a dead loader.
        if not self.liquid_ui:
            self._normal_search_generation += 1
        self.search_draft = query
        self.ai_request_generation += 1
        generation = self.ai_request_generation
        scope = self._cache_scope()
        self.show_ai_loading(query)
        try:
            from jimi_personalization import record_text

            if not record.get("profile_suggested_first"):
                record_text(self, "search", query)
            result = await self.call_api(self._run_ai, query, [])
            if (session is not self.session or generation != self.ai_request_generation
                    or scope != self._cache_scope() or self._stopped):
                return
            answer = str(result.get("answer") or "").strip()
            messages = result.get("messages", [])
            self.ai_context = _ai_plain_messages(messages) or [
                    {"role": "user", "content": query},
                    {"role": "assistant", "content": answer},
                ]
            self.current_ai_record = {
                **record,
                "type": "ai",
                "messages": _ai_plain_messages(self.ai_context),
                "profile_search_recorded": True,
            }
            self._ai_history_scope = scope
            self._save_search_record(self.current_ai_record)
            self.show_ai_conversation()
        except ApiError as exc:
            if generation != self.ai_request_generation or scope != self._cache_scope() or self._stopped:
                return
            self.show_ai_error(str(exc))
            if exc.code in {"PLUS_LIMIT_REACHED", "PLUS_STATUS_UNAVAILABLE", "PLUS_COUNTER_UNAVAILABLE"}:
                self._show_plus_quota_hint()

    def leave_ai_search(self, _: Any = None) -> None:
        self.ai_request_generation += 1
        self.stop_thinking_strip_animation()
        self.go_back()

    def _build_ai_quota_notice(self, *, register: bool = True,
                               state: dict[str, Any] | None = None) -> ft.Container:
        state = self._plus_quota_state() if state is None else state
        visible = bool(state.get("limited"))
        known_count = type(state.get("remaining")) is int and type(state.get("total")) is int
        if not visible:
            message = ""
        elif state.get("error"):
            message = str(state["error"])
        elif state.get("needs_sync") or not known_count:
            message = "请联网同步额度或联系管理员设置"
        else:
            message = f"剩余 {state.get('remaining', 0)} / {state.get('total', 0)} 次"
            reset_at = state.get("reset_at")
            if isinstance(reset_at, (int, float)) and reset_at > 0:
                message += " · 重置：" + time.strftime("%m-%d %H:%M", time.localtime(reset_at))
        label = ft.Text(message, size=12, color=self.palette.subtext, visible=visible)
        notice = ft.Container(content=label, padding=ft.Padding(16, 0, 16, 8), visible=visible)
        if register:
            self._ai_quota_label = label
            self._ai_quota_notice = notice
            self._ai_quota_scope = self._cache_scope()
            self._ai_quota_entry = None
        return notice

    def _refresh_plus_quota_ui(self) -> None:
        if self._stopped:
            return
        from jimi_plus_ui import refresh_membership
        state = self._plus_quota_state()
        oxygen = getattr(self, "_oxygen_search", None)
        if oxygen is not None:
            oxygen.refresh_quota(state)
        if refresh_membership(self, state=state):
            compose_design.sync(self)
        refresh = getattr(self, "_search_preferences_ai_refresh", None)
        if callable(refresh):
            refresh()
        dialog = getattr(self, "_plus_quota_dialog", None)
        if (dialog is not None and getattr(dialog, "open", False)
                and getattr(self, "_plus_quota_dialog_scope", None) == self._cache_scope()):
            if not state.get("limited"):
                dialog.open = False
                try:
                    dialog.update()
                except (RuntimeError, AssertionError):
                    pass
            else:
                values = self._plus_quota_hint_values(state)
                if values != getattr(self, "_plus_quota_dialog_values", None):
                    title = getattr(dialog, "title", None)
                    if isinstance(title, ft.Text):
                        title.value = values[0]
                    for control, value in zip(getattr(self, "_plus_quota_dialog_fields", ()), values[1:]):
                        control.value, control.visible = value, bool(value)
                    self._plus_quota_dialog_values = values
                    try:
                        dialog.update()
                    except (RuntimeError, AssertionError):
                        pass
        label = getattr(self, "_ai_quota_label", None)
        entry = getattr(self, "_ai_quota_entry", None)
        if (label is None or entry is None or self._secondary_closing
                or getattr(self, "_ai_quota_scope", None) != self._cache_scope()
                or not self._secondary_stack or self._secondary_stack[-1] is not entry
                or entry.get("closing") or self._full_account_ban or self._policy_pending()):
            return
        fresh = self._build_ai_quota_notice(register=False, state=state)
        if (label.value == fresh.content.value and label.visible == fresh.visible
                and self._ai_quota_notice.visible == fresh.visible):
            return
        label.value = fresh.content.value
        label.visible = fresh.visible
        notice = self._ai_quota_notice
        notice.visible = fresh.visible
        try:
            notice.update()
        except (RuntimeError, AssertionError):
            pass  # A view can unmount between checking its entry and updating it.

    def _plus_quota_hint_values(self, state: dict[str, Any]) -> tuple[str, ...]:
        known_count = type(state.get("remaining")) is int and type(state.get("total")) is int
        count, caption, reset = "", "", ""
        if state.get("error"):
            detail = str(state["error"])
        elif state.get("needs_sync") or not known_count:
            detail = "请联网同步额度或联系管理员设置"
        else:
            count = f"{state['remaining']} / {state['total']}"
            caption = "剩余提问次数"
            detail = ("本周期提问次数已用完" if state["remaining"] <= 0 else
                      "每次提问消耗1次，所有Plus专享模型共用。")
            reset_at = state.get("reset_at")
            if isinstance(reset_at, (int, float)) and reset_at > 0:
                reset = "下次重置：" + time.strftime("%m月%d日 %H:%M", time.localtime(reset_at))
        return ("Plus 额度" if state.get("is_plus") else "Plus 专享", count, caption, detail, reset,
                "Plus提问额度由管理员设置，可联系管理员调整。" if state.get("is_plus") else
                "联系管理员开通Plus，使用单独的Plus提问额度。")

    def _show_plus_quota_hint(self) -> None:
        if self._stopped or self._full_account_ban or self._policy_pending():
            return
        state = self._plus_quota_state()
        if not state.get("limited"):
            return
        values = self._plus_quota_hint_values(state)
        controls = [ft.Text(value, size=size, color=self.palette.text if index in {0, 2} else self.palette.subtext,
                            weight=ft.FontWeight.W_700 if index == 0 else None, visible=bool(value))
                    for index, (value, size) in enumerate(zip(values[1:], (36, 14, 14, 13, 13)))]
        self._plus_quota_dialog = self.show_dialog(
            values[0], ft.Column(tight=True, spacing=12, controls=controls),
            [ft.TextButton("知道了", on_click=lambda _: self.close_dialog())], scrollable=True)
        self._plus_quota_dialog_scope = self._cache_scope()
        self._plus_quota_dialog_fields = controls
        self._plus_quota_dialog_values = values

    def show_ai_loading(self, query: str) -> None:
        thinking_host, thinking_strip = self.build_thinking_strip(False)
        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    self.page_header(
                        "基米思考",
                        subtitle="正在思考回答",
                        back=self.leave_ai_search,
                    ),
                    self._build_ai_quota_notice(),
                    ft.Container(
                        expand=True,
                        alignment=ft.Alignment.TOP_CENTER,
                        padding=ft.Padding(16, 34, 16, 16),
                        content=ft.Column(
                            tight=True,
                            spacing=14,
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                thinking_host,
                                ft.Text(
                                    "小基米正在联网思考…",
                                    size=13,
                                    color=self.palette.subtext,
                                ),
                                ft.Text(
                                    query,
                                    size=12,
                                    color=self.palette.subtext,
                                    text_align=ft.TextAlign.CENTER,
                                    max_lines=3,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                            ],
                        ),
                    ),
                ],
            )
        )
        self.show_secondary(
            view,
            origin=ft.Alignment(0.28, 0.44),
            kind="ai",
        )
        self._ai_quota_entry = self._secondary_stack[-1] if self._secondary_stack else None
        self.start_thinking_strip_animation(thinking_strip, False)

    def show_ai_error(self, message: str) -> None:
        self.stop_thinking_strip_animation()
        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    self.page_header(
                        "基米思考",
                        subtitle="本次回答未完成",
                        back=self.leave_ai_search,
                    ),
                    self._build_ai_quota_notice(),
                    self.empty_state(
                        ft.Icons.CLOUD_OFF_ROUNDED,
                        "小基米暂时无法回答",
                        message,
                    ),
                ],
            ),
        )
        self.show_secondary(
            view,
            origin=ft.Alignment(0.28, 0.44),
            kind="ai",
            replace=True,
        )
        self._ai_quota_entry = self._secondary_stack[-1] if self._secondary_stack else None

    def build_ai_message(self, item: dict[str, str]) -> ft.Control:
        role = str(item.get("role") or "")
        user = role == "user"
        label = FOLLOWUP_USER_LABEL if user else AI_NAME
        color = self.palette.on_accent if user else self.palette.text
        message_text = _ai_plain_text(item.get("content"))
        max_bubble_width = max(
            210,
            min(292, int((self.page.width or 390) - 70)),
        )
        if user:
            longest_line = max(message_text.splitlines() or [""], key=len)
            display_units = sum(
                2 if unicodedata.east_asian_width(char) in {"W", "F", "A"} else 1
                for char in longest_line
            )
            # 文字较短时收紧气泡；较长时达到上限后自然换行。
            bubble_width = max(
                72,
                min(max_bubble_width, 30 + int(display_units * 7.6)),
            )
        else:
            bubble_width = max_bubble_width
        return ft.Column(
            tight=True,
            spacing=4,
            horizontal_alignment=ft.CrossAxisAlignment.END if user else ft.CrossAxisAlignment.START,
            controls=[
                ft.Row(tight=True, alignment=ft.MainAxisAlignment.END if user else ft.MainAxisAlignment.START,
                       controls=[ft.Text(label, size=10.5, color=self.palette.subtext),
                                 *([] if user else [self.favorite_button("ai", dict(item))])]),
                ft.Container(
                    data="ai-message-bubble",
                    width=bubble_width,
                    padding=13,
                    border_radius=17,
                    bgcolor=self.palette.accent if user else self.palette.card,
                    border=None if user else ft.Border.all(1, self.palette.border),
                    # SelectableText has its own vertical Scrollable. A
                    # SelectionArea keeps copying while the outer list owns
                    # every vertical drag and lays out the complete answer.
                    content=ft.SelectionArea(content=ft.Text(
                        message_text,
                        size=14,
                        color=color,
                        selectable=False,
                        no_wrap=False,
                    )),
                ),
            ],
        )

    def show_ai_conversation(self) -> None:
        self.stop_thinking_strip_animation()
        self.ai_context = _ai_plain_messages(self.ai_context)
        messages_list = ft.ListView(
            expand=True,
            # Anchor the newest end to the composer. Keyboard/multiline-input
            # resizing then moves messages with the viewport in Flutter,
            # without per-keyboard-frame Python scroll commands.
            reverse=True,
            spacing=13,
            padding=ft.Padding(16, 8, 16, 12),
            build_controls_on_demand=False,
            controls=[self.build_ai_message(item) for item in reversed(self.ai_context)],
        )
        self.ai_messages_list = messages_list
        self.followup_input = ft.TextField(
            hint_text="继续追问…",
            multiline=True,
            min_lines=1,
            max_lines=4,
            shift_enter=True,
            border=ft.InputBorder.NONE,
            border_radius=24,
            bgcolor="#00000000",
            color=self.palette.text,
            cursor_color=self.palette.accent,
            hint_style=ft.TextStyle(color=self.palette.subtext),
            content_padding=ft.Padding(2, 11, 2, 11),
            on_submit=self.perform_ai_followup,
            expand=True,
        )
        self.followup_thinking = ft.Container(height=0)
        composer = ft.Container(
            padding=ft.Padding(16, 5, 16, 10),
            bgcolor=self.palette.bg,
            content=ft.Column(
                tight=True,
                spacing=4,
                controls=[
                    self.followup_thinking,
                    ft.Container(border_radius=28, padding=5, bgcolor=self.palette.input,
                        data="ai-composer-capsule", content=ai_composer(self, self.followup_input)),
                ],
            ),
        )
        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    self.page_header(
                        "基米思考",
                        subtitle="AI 回答 · 可继续追问",
                        back=self.leave_ai_search,
                        actions=[self.favorite_button("history", self.current_ai_record)] if self.current_ai_record else None,
                    ),
                    self._build_ai_quota_notice(),
                    messages_list,
                    composer,
                ],
            ),
        )
        self.show_secondary(
            view,
            origin=ft.Alignment(0.28, 0.44),
            kind="ai",
            replace=True,
        )
        self._ai_quota_entry = self._secondary_stack[-1] if self._secondary_stack else None
        self._sync_search_ai_focus()
        self.page.run_task(self._scroll_ai_bottom, messages_list)

    async def _scroll_ai_bottom(self, expected_list: ft.ListView | None = None) -> None:
        messages = expected_list if expected_list is not None else self.ai_messages_list
        await asyncio.sleep(0.06)
        entry = self._secondary_stack[-1] if self._secondary_stack else None
        if (messages is None or messages is not self.ai_messages_list or self._stopped
                or not entry or entry.get("kind") != "ai" or entry.get("closing")):
            return
        try:
            await messages.scroll_to(offset=0, duration=220)
        except Exception:
            pass

    @feature_action("ai_search")
    async def perform_ai_followup(self, _: Any = None) -> None:
        # 追问必须属于当前账号的 AI 历史；请求结束后只恢复仍有效的输入器和等待动画。
        if self.followup_input is None or self.followup_input.disabled:
            return
        scope = self._cache_scope()
        if getattr(self, "_ai_history_scope", None) != scope:
            return  # A retained conversation cannot follow a different login.
        query = self.followup_input.value.strip()
        bridge = getattr(self, "_ai_composer", None)
        attachments = list(bridge.attachments) if bridge is not None and bridge.field is self.followup_input else []
        if not query and not attachments:
            return
        if attachments and not bridge.attachment_allowed():
            return
        original_query = query
        if attachments:
            query = (query or "请分析这些附件。") + "\n附件：" + "、".join(item["name"] for item in attachments)
        try:
            self._assert_plus_quota(self._plus_quota_state())
        except ApiError:
            self._show_plus_quota_hint()
            self._queue_plus_sync()
            return
        self.ai_request_generation += 1
        generation = self.ai_request_generation
        self.followup_input.value = ""
        self.followup_input.disabled = True
        self.followup_input.update()
        if bridge is not None:
            bridge.set_active(False)
            bridge.changed()
        self.ai_context.append({"role": "user", "content": query})
        self.ai_messages_list.controls.insert(0,
            self.build_ai_message({"role": "user", "content": query})
        )
        thinking_host, thinking_strip = self.build_thinking_strip(True)
        self.followup_thinking.height = 22
        self.followup_thinking.content = thinking_host
        self.page.update()
        self.start_thinking_strip_animation(thinking_strip, True)
        self.page.run_task(self._scroll_ai_bottom, self.ai_messages_list)
        if generation != self.ai_request_generation or scope != self._cache_scope() or self._stopped:
            return
        try:
            context_before_answer = _ai_plain_messages(self.ai_context[:-1])
            if attachments:
                result = await self.call_api(self._run_ai, query, context_before_answer,
                    JIMI_SYSTEM_PROMPT, attachments, generation)
            else:
                result = await self.call_api(self._run_ai, query, context_before_answer)
            if generation != self.ai_request_generation or scope != self._cache_scope() or self._stopped:
                return
            answer = str(result.get("answer") or "").strip()
            if not answer:
                raise ApiError("小基米没有返回有效回答")
            self.ai_context.append({"role": "assistant", "content": answer})
            self.ai_messages_list.controls.insert(0, self.build_ai_message(self.ai_context[-1]))
            if self.current_ai_record is not None:
                self.current_ai_record["messages"] = list(self.ai_context)
                for index, record in enumerate(self.store.history):
                    if record.get("id") == self.current_ai_record.get("id"):
                        self.store.history[index] = dict(self.current_ai_record)
                        break
                self.store.save_history()
                from jimi_personalization import record_ai
                profile_record = dict(self.current_ai_record)
                if attachments and original_query:
                    safe_history = list(self.ai_context)
                    safe_history[-2] = {"role": "user", "content": original_query}
                    profile_record["messages"] = safe_history
                if original_query:
                    record_ai(self, profile_record)
            if attachments and bridge is getattr(self, "_ai_composer", None):
                bridge.clear_attachments()
        except ApiError as exc:
            if generation != self.ai_request_generation or scope != self._cache_scope() or self._stopped:
                return
            self.ai_context.append(
                {
                    "role": "assistant",
                    "content": f"这次没有成功回答，请稍后再试喵\n{exc}",
                }
            )
            self.ai_messages_list.controls.insert(0,
                self.build_ai_message(self.ai_context[-1])
            )
            if attachments:
                self.followup_input.value = original_query
        finally:
            if generation == self.ai_request_generation and scope == self._cache_scope() and not self._stopped:
                self.stop_thinking_strip_animation()
                self.followup_thinking.height = 0
                self.followup_thinking.content = None
                self.followup_input.disabled = False
                if bridge is not None:
                    bridge.set_active(True)
                    bridge.changed()
                self.page.update()

    def open_share_result_dialog(self, result: dict[str, str]) -> None:
        # 分享内容冻结为消息快照，选择的目标交给现有待发/确认机制处理。
        targets: list[tuple[str, str, str]] = []
        targets.extend(
            (
                str(friend.get("phone") or ""),
                str(friend.get("nickname") or friend.get("phone") or ""),
                "friend",
            )
            for friend in self.friends
        )
        targets.extend(
            (
                str(group.get("id") or ""),
                str(group.get("name") or "群聊"),
                "group",
            )
            for group in self.groups
        )
        if not targets:
            self.show_snack("暂时没有可分享的好友或群聊", True)
            return
        choices: list[ft.Control] = []

        async def send(target_id: str, target_type: str, name: str) -> None:
            scope = self._cache_scope()
            outgoing = self._new_outgoing("", "share", share_data={
                "title": str(result.get("title") or "搜索结果"),
                "url": str(result.get("url") or ""), "query": self.search_query()})
            self.close_dialog()
            sent = await self._send_outgoing_share(outgoing, {"id": target_id, "type": target_type, "name": name}, scope)
            if sent and scope == self._cache_scope():
                self.show_snack(f"已分享给{name}")

        for target_id, name, target_type in targets:
            choices.append(
                ft.Container(
                    height=54,
                    padding=10,
                    border_radius=14,
                    on_click=lambda _, tid=target_id, typ=target_type, label=name: self.page.run_task(
                        send, tid, typ, label
                    ),
                    ink=True,
                    ink_color=_with_opacity(0.10, self.palette.accent),
                    content=ft.Row(
                        controls=[
                            self.avatar(name, "", radius=19, is_group=target_type == "group"),
                            ft.Text(name, size=14, color=self.palette.text),
                        ],
                    ),
                )
            )
        self.show_dialog(
            "分享搜索结果",
            ft.Container(
                height=min(360, 56 * len(choices)),
                content=ft.ListView(spacing=3, controls=choices),
            ),
            [ft.TextButton("取消", on_click=lambda _: self.close_dialog())],
        )

    # ---------------------------- 我的 ----------------------------
    @feature_action("storage_cleanup")
    def open_storage_cleanup(self, _: Any = None) -> None:
        from jimi_storage_ui import StorageCleanupUI
        cleanup = getattr(self, "_storage_cleanup_ui", None)
        if cleanup is None:
            cleanup = self._storage_cleanup_ui = StorageCleanupUI(self)
        cleanup.open()

    def plus_name_row(self, label: ft.Text) -> ft.Control:
        from jimi_plus_ui import name_row
        return name_row(self, label)

    @feature_view("plus")
    def plus_menu_card(self) -> ft.Control:
        from jimi_plus_ui import menu_card
        return menu_card(self)

    @property
    def oxygen_active(self) -> bool:
        return self.store.settings.get("edition") == "oxygen" and self.feature_enabled("oxygen")

    def _oxygen_page_back(self):
        assistant = self._oxygen_search
        if self.active_tab == "search" and not self._secondary_stack and assistant and assistant.pane < 2:
            assistant._select(assistant.pane + 1)
            return True
        return False

    def _oxygen_grant_scope(self):
        slot = self.store.settings.get("oxygen_login_slot", "")
        if slot and self.phone:
            return hashlib.sha256(f"{self._cache_scope()}:{slot}".encode()).hexdigest()
        return ""

    async def _oxygen_grant(self, scope, action, token=""):
        if scope and self.page.platform == ft.PagePlatform.ANDROID:
            bridge = getattr(self._app_icon_service(), "oxygen_grant", None)
            if bridge:
                return await bridge(scope, action, token)
        return ""

    async def _load_oxygen_token(self):
        session = self.session
        if not session.get("oxygen_token"):
            token = await self._oxygen_grant(self._oxygen_grant_scope(), "load")
            if token and session is self.session and not session.get("oxygen_token"):
                session["oxygen_token"] = token
        return session.get("oxygen_token", "") if session is self.session else ""

    async def _remember_oxygen_token(self, token, session=None):
        if (session is not None and session is not self.session) or not self.phone:
            return
        self.session["oxygen_token"] = token
        if not self.store.settings.get("oxygen_login_slot"):
            self.store.settings["oxygen_login_slot"] = secrets.token_hex(16)
            self.store.save_settings()
        await self._oxygen_grant(self._oxygen_grant_scope(), "save", token)

    def edition_menu_cards(self):
        if not self.feature_enabled("edition_switch"):
            return []
        label = "切换至 JIMI Hydrogen" if self.oxygen_active else "切换至 JIMI Oxygen"
        if self.liquid_ui:
            return [liquid_design.mine_menu(self, label, "", ft.Icons.SWAP_HORIZ_ROUNDED,
                                            self.switch_edition, backdrop_grouped=True)]
        return [self.mine_menu_card(label, "", ft.Icons.SWAP_HORIZ_ROUNDED, self.switch_edition)]

    def switch_edition(self, _=None):
        if (not self.feature_enabled("edition_switch") or self._secondary_stack or self._stopped
                or self._full_account_ban or self._policy_pending()):
            return
        was_oxygen = self.oxygen_active
        self.store.settings["edition"] = "hydrogen" if was_oxygen else "oxygen"
        try:
            self.store.save_settings()
        except OSError:
            self.store.settings["edition"] = "oxygen" if was_oxygen else "hydrogen"
            self.show_snack("切换失败，请检查存储空间", True)
            return
        if was_oxygen:
            from jimi_oxygen import detach
            detach(self)
        self._navigation_generation += 1
        self._primary_scene_key = self._primary_current = None
        self._primary_panes.clear()
        self._compose_primary = None
        self.active_tab = "mine" if was_oxygen else "home"
        self.rebuild_shell()

    def oxygen_share_ai(self, post):
        if not self.oxygen_active or not all(self.feature_enabled(key) for key in
                ("search", "ai_search", "oxygen_assistant", "oxygen_ai_forward")):
            self.show_snack("小基米暂不可用")
            return
        from jimi_oxygen import assistant
        target = assistant(self)
        if target.begin_share(post):
            self.return_to_primary("search")
            target.open_shared(post)

    @feature_action("plus")
    def open_plus_page(self, _: Any = None) -> None:
        from jimi_plus_ui import open_page
        open_page(self)

    def _mine_footer_links(self) -> list[ft.Container]:
        return [ft.Container(alignment=ft.Alignment.CENTER, content=ft.TextButton(
            content=ft.Text(label, size=11, color="#3478C8"), on_click=action,
            style=ft.ButtonStyle(padding=ft.Padding(4, 0, 4, 0))))
            for label, action in (("用户协议与隐私政策", self.open_policies_page),
                                  ("意见与反馈", self.open_feedback_page))
            if feature_allowed(self, MENU_FEATURES[label])]

    def build_mine_page(self) -> ft.Control:
        if self.liquid_ui:
            return liquid_design.mine_page(self, APP_VERSION)
        if self.modern_ui:
            return modern_design.new_mine_page(self, APP_VERSION)
        profile = self.card(
            ft.Row(
                spacing=14,
                controls=[
                    self.avatar(
                        self.session.get("nickname") or self.phone,
                        self.session.get("avatar") or "",
                        radius=32,
                    ),
                    ft.Container(
                        expand=True,
                        content=ft.Column(
                            tight=True,
                            spacing=3,
                            controls=[
                                self.plus_name_row(ft.Text(
                                    self.session.get("nickname") or self.phone,
                                    size=19,
                                    weight=ft.FontWeight.W_800,
                                    color=self.palette.text,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                )),
                                ft.Text(
                                    f"账号 {self.phone}",
                                    size=12.5,
                                    color=self.palette.subtext,
                                ),
                            ],
                        ),
                    ),
                    ft.Icon(
                        ft.Icons.VERIFIED_ROUNDED,
                        size=21,
                        color=self.palette.accent,
                    ),
                ],
            ),
            padding=16,
            radius=21,
            height=96,
        )
        profile.visible = self.feature_enabled("account")
        self._mine_profile_card = profile
        menus = [
            self.mine_menu_card(
                "账号",
                "头像、昵称、密码与账号管理",
                ft.Icons.ACCOUNT_CIRCLE_OUTLINED,
                lambda _: self.open_account_page(),
            ),
            self.mine_menu_card(
                "外观",
                "深色模式、主题颜色与导航栏样式",
                ft.Icons.PALETTE_OUTLINED,
                lambda _: self.open_appearance_page(),
            ),
            self.mine_menu_card(
                "搜索偏好", "", ft.Icons.SEARCH_ROUNDED,
                lambda _: self.open_search_preferences_page(),
            ),
            self.mine_menu_card("功能管理", "", ft.Icons.APPS_ROUNDED,
                                self.open_functions_page),
            self.mine_menu_card(
                "搜索记录",
                "查看网页搜索、AI 搜索与追问信息",
                ft.Icons.HISTORY_ROUNDED,
                lambda _: self.open_history_page(),
            ),
            self.mine_menu_card(
                "收藏", "聊天消息、搜索记录与搜索内容",
                ft.Icons.STAR_ROUNDED, lambda _: self.open_favorites_page(),
            ),
            self.mine_menu_card(
                "存储清理", "", ft.Icons.CLEANING_SERVICES_OUTLINED,
                self.open_storage_cleanup,
            ),
            self.mine_menu_card(
                "软件更新",
                f"当前版本 {APP_VERSION} · 检查新版本",
                ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED,
                lambda _: self.page.run_task(self.check_mobile_update, False),
            ),
            *self.edition_menu_cards(), self.plus_menu_card(),
        ]
        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    self.page_header("我的"),
                    ft.ListView(
                        expand=True,
                        padding=ft.Padding(16, 4, 16, 18 + self._primary_navigation_clearance()),
                        spacing=10,
                        controls=[
                            profile,
                            ft.Container(height=2),
                            *menus,
                            ft.Container(height=6),
                            ft.Text(
                                f"JIMI · {APP_VERSION}",
                                size=11,
                                color=self.palette.subtext,
                                text_align=ft.TextAlign.CENTER,
                            ),
                            *self._mine_footer_links(),
                        ],
                    ),
                ],
            ),
        )

        return self._float_mine_header(view)

    @feature_action("functions")
    def open_functions_page(self, _=None):
        self._functions.open_management()

    _APP_PERMISSION_PROMPTS = {
        "installed": ("读取应用列表", "允许 JIMI 读取本机可见、可从桌面打开的应用，用于增强个性化推荐吗？"
                      "在本机识别部分游戏、阅读、音乐及创作应用，用于分析兴趣。应用列表和包名不会上传。部分手机会再弹出系统授权框。"),
        "usage": ("读取应用使用情况", "还要让 JIMI 参考部分应用的使用情况吗？同意后可在安卓设置中授权。"
                  "手机会将可识别应用的前台使用按当地时段汇总。多天重复的使用习惯会用于本机推荐。"
                  "逐次打开应用的时间、包名和使用时段都不会上传。"),
    }
    _RECOMMENDATION_NOTICE = ("首次同意增强个性化推荐后，默认在本机分析普通聊天内容，并使用天气页已获授权的"
                              "城市定位来推荐内容。搜索和公开内容互动可形成具体作品和类型兴趣，"
                              "如「原神」「开放世界游戏」。首次开启也会同步长期兴趣，授权管理员可查看已同步的兴趣介绍、标签、分数和更新时间。"
                              "「小基米回答参考我的兴趣」开启时，提问会向所选 AI 提供最多三个公开兴趣标签。"
                              "另行允许读取应用列表和使用情况后，手机会结合最近用过的应用、常用时段和本人近期表达，在本机生成建议问题。"
                              "应用使用记录、聊天原文和搜索词不进入画像同步。你可以分别关闭各项授权。")

    def _app_permission_text(self, source):
        from jimi_personalization import consent

        title, notice = self._APP_PERMISSION_PROMPTS[source]
        if source == "installed" and consent(self) is not True:
            notice += " 同意也会开启增强个性化推荐。" + self._RECOMMENDATION_NOTICE
        return title, notice

    def _recommendation_summary(self, on_more):
        return ft.Column(tight=True, spacing=0, controls=[
            ft.Text("增强个性化推荐", size=16, weight=ft.FontWeight.W_700, color=self.palette.text),
            ft.TextButton(content=ft.Text("更多", size=13, color="#3478C8"), on_click=on_more,
                          style=ft.ButtonStyle(padding=ft.Padding(4, 0, 4, 0))),
        ])

    def _recommendation_step(self):
        from jimi_personalization import consent, installed_decision, installed_ready, usage_decision

        if consent(self) is False:
            return None
        if installed_decision(self) is None:
            return "installed"
        if installed_ready(self) and usage_decision(self) is None:
            return "usage"
        return None

    def _save_recommendation_choice(self, source, allow):
        from jimi_personalization import (
            consent, open_app_usage, set_consent, set_installed_decision, set_usage_decision,
        )

        try:
            if source == "installed":
                if allow or consent(self) is None:
                    set_consent(self, allow)
                set_installed_decision(self, allow)
            elif source == "usage":
                set_usage_decision(self, allow)
            else:
                set_consent(self, allow)
        except (OSError, ValueError, TypeError, sqlite3.Error):
            self.show_snack("推荐偏好保存失败，请重试", True)
            self._sync_recommendation_banner()
            return
        self._sync_recommendation_banner()
        self._search_suggestions.refresh()
        if allow and source == "installed":
            self.page.run_task(self._read_recommendation_apps, self.session)
        elif allow and source == "usage":
            self.page.run_task(open_app_usage, self, self.session)

    async def _read_recommendation_apps(self, session):
        from jimi_personalization import app_access_status, installed_decision, open_installed_settings, read_installed_apps

        scope = self._cache_scope()
        entry = self._secondary_stack[-1] if self._secondary_stack else None
        # 应用内同意、系统许可和实际读取成功分别判断。权限页会让应用失去焦点，回来时先核对
        # 账号、用户选择与当前页面。只有列表读取成功后，才考虑提示申请使用情况访问。
        success = await read_installed_apps(self, session, request_access=True)
        if (self.session is not session or self._cache_scope() != scope or self._stopped
                or self._policy_pending() or self._full_account_ban or installed_decision(self) is not True):
            return
        self._sync_recommendation_banner()
        if not success:
            def current():
                top = self._secondary_stack[-1] if self._secondary_stack else None
                return (self.session is session and self._cache_scope() == scope and top is entry
                        and not self._stopped and not self._full_account_ban and not self._policy_pending()
                        and self.feature_enabled("search_preferences") and installed_decision(self) is True)

            if not current() or any(d.open for d in self.page._dialogs.controls):
                return
            status = app_access_status(self, "installed")
            notice = ("系统尚未允许读取应用列表。" if status in ("blocked", "denied")
                      else "这次没有读到应用列表。")

            def go_to_settings(_):
                if current() and dialog.open:
                    self.close_dialog()
                    self.page.run_task(open_installed_settings, self, session)

            dialog = self.show_dialog("应用列表权限", ft.Text(notice + self._APP_LIST_SETTINGS_HELP),
                [ft.TextButton("稍后", on_click=lambda _: self.close_dialog() if current() and dialog.open else None),
                 ft.FilledButton("打开系统设置", on_click=go_to_settings)])
        elif (entry and self._secondary_stack and self._secondary_stack[-1] is entry
              and entry.get("kind") == "personalization" and self._recommendation_step() == "usage"
              and not any(d.open for d in self.page._dialogs.controls)):
            entry["request_app_permission"]("usage", True)

    def _sync_recommendation_banner(self, *, update=True):
        from jimi_personalization import consent

        if update and self._secondary_stack:
            refresh = self._secondary_stack[-1].get("refresh_personalization")
            if refresh:
                refresh()
        host = getattr(self, "_recommendation_banner", None)
        if host is None:
            return

        def eligible():
            return (self.page.platform == ft.PagePlatform.ANDROID and bool(self.phone)
                    and self._startup_access_ready and not self._stopped and self._background_messages.visible
                    and not self._full_account_ban
                    and not self._policy_pending() and not self._policy_gate_visible
                    and self.feature_enabled("search_preferences"))

        step = self._recommendation_step() if eligible() else None
        visible = step is not None
        # RESUME/SHOW and a permissions result can arrive together. Keep the
        # actual controls (and their scroll position) for the same pending choice.
        key = (id(self.session), self._cache_scope(), self.session.get("uid"), consent(self), step) if visible else None
        if host.visible == visible and host.data == key:
            return
        host.data = key
        host.visible = visible
        host.content = None
        if visible:
            session, scope, uid = self.session, self._cache_scope(), self.session.get("uid")

            def current():
                return (host is self._recommendation_banner and host.visible and eligible()
                        and session is self.session and scope == self._cache_scope()
                        and uid == self.session.get("uid") and not self._secondary_stack
                        and any(c is self._scene_host for c in self.page.controls)
                        and not any(d.open for d in self.page._dialogs.controls)
                        and self._recommendation_step() == step)

            def choose(allow):
                if current():
                    self._save_recommendation_choice(step, allow)

            def read_policy(event):
                if current():
                    self.open_policies_page(event)

            title, notice = self._app_permission_text(step)
            body = ft.Column(tight=True, scroll=ft.ScrollMode.AUTO, spacing=10, controls=[
                ft.Text("增强个性化推荐", size=20, weight=ft.FontWeight.W_700, color=self.palette.text),
                ft.Text(title, size=16, weight=ft.FontWeight.W_600, color=self.palette.text),
                ft.Text(notice, size=14, color=self.palette.subtext),
                ft.TextButton("用户协议与隐私政策", on_click=read_policy),
                ft.Row(wrap=True, alignment=ft.MainAxisAlignment.END, controls=[
                    ft.TextButton("不同意", on_click=lambda _: choose(False)),
                    ft.FilledButton("同意", on_click=lambda _: choose(True)),
                ]),
            ])
            host.content = ft.SafeArea(content=ft.Container(
                alignment=ft.Alignment.CENTER, padding=16, content=ft.Container(
                    content=body, width=400, padding=20, border_radius=20,
                    bgcolor=self.palette.card, border=ft.Border.all(1, self.palette.border))))
        if update and any(control is getattr(self, "_scene_host", None) for control in self.page.controls):
            self._root_scene.content.update()

    _APP_LIST_SETTINGS_HELP = ("在系统设置中选择 JIMI，进入「权限」或「其他权限」，查找「读取应用列表」"
                               "或「获取已安装的应用」。部分系统没有单独的开关。")

    @feature_action("search_preferences")
    def open_personalization_page(self, _=None) -> None:
        from jimi_personalization import (
            app_access_status, clear_profile, consent, detail_sync_enabled, installed_decision, installed_ready, set_detail_sync,
            ai_context_enabled, basic_enabled, set_ai_context, set_basic_enabled,
            model_enabled, open_app_usage, open_installed_settings, refresh_app_permissions, set_model_enabled, set_source_consent,
            source_consent, usage_decision,
        )

        if (not self.phone or self._full_account_ban or self._policy_pending()
                or self._reopen_advanced_secondary("personalization")):
            return
        session, scope = self.session, self._cache_scope()
        entry = None
        android = self.page.platform == ft.PagePlatform.ANDROID

        def current():
            return (bool(entry) and self.session is session and self._cache_scope() == scope
                    and not self._stopped and not self._secondary_closing and not entry.get("closing")
                    and not self._policy_pending() and not self._full_account_ban
                    and self.feature_enabled("search_preferences")
                    and self._secondary_stack and self._secondary_stack[-1] is entry)

        def request_app_permission(source, allow):
            if not current() or (source == "usage" and allow and not installed_ready(self)):
                return
            title, notice = self._app_permission_text(source)
            if not allow:
                title = "撤回" + ("应用列表授权" if source == "installed" else "应用使用情况授权")
                notice = ("撤回后，JIMI 会停止读取应用列表，清除本机的应用分类结果。"
                          if source == "installed" else
                          "撤回后，JIMI 会停止读取应用使用情况，清除对应的分类结果。"
                          "如需同时关闭安卓系统授权，可在系统设置中关闭 JIMI 的使用情况访问权限。")

            def decide(value):
                if dialog.open and current():
                    self.close_dialog()
                    self._save_recommendation_choice(source, value)

            def cancel(_):
                if dialog.open and current():
                    self.close_dialog()

            def policy(event):
                if dialog.open and current():
                    self.close_dialog()
                    self.open_policies_page(event)

            dialog = self.show_dialog(title, ft.Column(tight=True, controls=[
                ft.Text(notice), ft.TextButton("用户协议与隐私政策", on_click=policy)]),
                [ft.TextButton("不同意", on_click=lambda _: decide(False)),
                 ft.FilledButton("同意", on_click=lambda _: decide(True))] if allow else
                [ft.TextButton("取消", on_click=cancel), ft.FilledButton("撤回", on_click=lambda _: decide(False))])

        def confirm_change(*, rebuild=False):
            def clicked(_):
                if not current():
                    return
                self.show_dialog("重建推荐画像" if rebuild else "清除推荐画像",
                    ft.Text("将重新分析这台设备已经保存的普通聊天。继续？" if rebuild else
                            "清除本机及已同步的推荐画像？清除后只会用新行为积累。"),
                    [ft.TextButton("取消", on_click=lambda _: self.close_dialog()),
                     ft.TextButton("重建" if rebuild else "清除", on_click=change)])

            def change(_):
                self.close_dialog()
                if not current():
                    return
                try:
                    clear_profile(self, rebuild=rebuild)
                except (OSError, ValueError, TypeError, sqlite3.Error):
                    self.show_snack("无法更新推荐画像，请重试", True)
                    return
                self._search_suggestions.refresh()
                refresh()
                self.show_snack("已请求重建推荐画像" if rebuild else "已清除本机画像，联网后同步清除", neutral=True)

            return clicked

        def rebuild_button(_):
            if not current():
                return
            if source_consent(self, "chat"):
                confirm_change(rebuild=True)(_)
            else:
                self.show_snack("请先开启聊天内容用于个性化推荐", neutral=True)

        def source_switch(source, label):
            def change(event):
                if not current() or consent(self) is not True:
                    return
                try:
                    set_source_consent(self, source, bool(event.control.value))
                except (OSError, ValueError, TypeError):
                    self.show_snack("推荐偏好保存失败，请重试", True)
                event.control.value = source_consent(self, source)
                event.control.update()

            return ft.Switch(label=label, value=source_consent(self, source), on_change=change,
                             active_color=self.palette.accent)

        def toggle_master(event):
            if not current():
                return
            allow = bool(event.control.value)
            refresh()
            if allow:
                def decline(_):
                    if current() and dialog.open:
                        self.close_dialog()
                        self._save_recommendation_choice("master", False)

                def agree(_):
                    if current() and dialog.open:
                        self.close_dialog()
                        self._save_recommendation_choice("master", True)
                        if android and self._recommendation_step() == "installed":
                            request_app_permission("installed", True)
                dialog = self.show_dialog("开启增强个性化推荐", ft.Text(self._RECOMMENDATION_NOTICE),
                    [ft.TextButton("不同意", on_click=decline),
                     ft.FilledButton("同意", on_click=agree)])
            else:
                def stop(_):
                    if current() and dialog.open:
                        self.close_dialog()
                        self._save_recommendation_choice("master", False)
                dialog = self.show_dialog("关闭增强个性化推荐",
                    ft.Text("关闭后会停止增强分析并清除推荐画像。基础推荐可单独关闭。"),
                    [ft.TextButton("取消", on_click=lambda _: self.close_dialog()),
                     ft.FilledButton("关闭", on_click=stop)])

        def app_switch(source, label, value, disabled=False):
            def change(event):
                if current():
                    # The switch reflects the saved choice until the dialog is confirmed.
                    allow = bool(event.control.value)
                    refresh()
                    request_app_permission(source, allow)
            return ft.Switch(label=label, value=value, disabled=disabled, on_change=change,
                             active_color=self.palette.accent)

        def toggle_model(event):
            if current() and consent(self) is True:
                try:
                    set_model_enabled(self, bool(event.control.value))
                except (OSError, ValueError, TypeError):
                    self.show_snack("推荐偏好保存失败，请重试", True)
                refresh()
                self._search_suggestions.refresh()

        def toggle_ai_context(event):
            if current():
                try:
                    set_ai_context(self, bool(event.control.value))
                except OSError:
                    self.show_snack("推荐偏好保存失败，请重试", True)
                refresh()

        def toggle_basic(event):
            if current():
                try:
                    set_basic_enabled(self, bool(event.control.value))
                except OSError:
                    self.show_snack("推荐偏好保存失败，请重试", True)
                refresh()
                self._search_suggestions.refresh()

        def system_settings(_):
            if current() and installed_ready(self) and usage_decision(self) is True:
                self.page.run_task(open_app_usage, self, session, force_settings=True)

        def retry_list(_):
            if current() and installed_decision(self) is True:
                self.page.run_task(self._read_recommendation_apps, session)

        def list_settings(_):
            if current() and installed_decision(self) is True:
                self.page.run_task(open_installed_settings, self, session)

        def enable_details(_):
            if current() and consent(self) is True:
                try:
                    set_detail_sync(self, True)
                except OSError:
                    self.show_snack("推荐偏好保存失败，请重试", True)
                refresh()

        def contents():
            active = consent(self) is True
            items = [ft.Text(self._RECOMMENDATION_NOTICE, size=13, color=self.palette.subtext),
                     ft.Switch(label="增强个性化推荐", value=active, active_color=self.palette.accent,
                               on_change=toggle_master)]
            if android:
                listed, ready, usage = installed_decision(self) is True, installed_ready(self), usage_decision(self) is True
                items.append(app_switch("installed", "应用列表", listed))
                if listed:
                    list_status = app_access_status(self, "installed")
                    list_detail = {"denied": "系统尚未授权", "blocked": "需要在系统应用权限中开启",
                                   "unavailable": "暂时无法确认系统权限"}.get(list_status)
                    items.append(ft.Text(list_detail or ("已读取本机可见的应用" if ready else "等待读取应用列表"),
                                         size=13, color=self.palette.subtext))
                    items.append(ft.TextButton("打开系统应用列表权限设置", on_click=list_settings))
                if listed and not ready:
                    items.append(ft.Text(self._APP_LIST_SETTINGS_HELP, size=13, color=self.palette.subtext))
                    items.append(ft.TextButton("重新读取应用列表", on_click=retry_list))
                items.append(app_switch("usage", "应用使用情况", usage, disabled=not ready and not usage))
                if ready and usage:
                    usage_detail = {"granted": "系统已授权", "denied": "系统尚未授权",
                                    "unavailable": "暂时无法确认系统权限"}.get(app_access_status(self, "usage"),
                                                                          "正在核对系统授权")
                    items.append(ft.Text(usage_detail, size=13, color=self.palette.subtext))
                    items.append(ft.TextButton("打开系统使用情况访问设置", on_click=system_settings))
            items.append(ft.TextButton("用户协议与隐私政策", on_click=self.open_policies_page))
            if active and not detail_sync_enabled(self):
                items.append(ft.TextButton("同意同步作品与类型标签", on_click=enable_details))
            basic_controls = [
                ft.Switch(label="基础个性化推荐", value=basic_enabled(self), on_change=toggle_basic,
                          active_color=self.palette.accent),
                ft.Text("根据你收藏的公开帖子和番剧推荐相关主题。关闭会清除基础推荐记录，保留收藏。",
                        size=13, color=self.palette.subtext),
                ft.Switch(label="小基米回答参考我的兴趣", value=ai_context_enabled(self),
                          on_change=toggle_ai_context, active_color=self.palette.accent),
                ft.Text("有明确兴趣时，提问会向所选 AI 提供最多三个公开标签，例如科幻番剧。",
                        size=13, color=self.palette.subtext),
            ]
            cards = [self.card(ft.Column(tight=True, spacing=4, controls=basic_controls), padding=14),
                     self.card(ft.Column(tight=True, spacing=4, controls=items), padding=14)]
            if active:
                cards.append(self.card(ft.Column(tight=True, spacing=4, controls=[
                    ft.Switch(label="本地推荐模型", value=model_enabled(self), on_change=toggle_model,
                              active_color=self.palette.accent),
                    source_switch("chat", "聊天内容用于个性化推荐"),
                    source_switch("weather", "天气定位用于本机推荐"),
                    ft.TextButton("清除推荐画像", on_click=confirm_change()),
                    ft.TextButton("重建推荐画像", on_click=rebuild_button),
                ]), padding=14))
            return cards

        def refresh():
            if current():
                listing.controls = contents()
                listing.update()

        listing = ft.ListView(expand=True, padding=16, spacing=10, controls=contents())
        self.show_secondary(ft.Container(expand=True, bgcolor=self.palette.bg, content=ft.Column(
            expand=True, spacing=0, controls=[self.page_header("增强个性化推荐", back=self.go_back),
                                             listing])), kind="personalization")
        if self._secondary_stack and self._secondary_stack[-1].get("kind") == "personalization":
            entry = self._secondary_stack[-1]
            entry["refresh_personalization"] = refresh
            entry["request_app_permission"] = request_app_permission
            if android:
                refresh_app_permissions(self)

    @feature_action("search_preferences")
    def open_search_preferences_page(self) -> None:
        scope = self._cache_scope()
        session = self.session
        entry: dict[str, Any] | None = None
        choices = ft.RadioGroup(value=browser_design.preferred_engine(self),
            content=ft.Column(spacing=10, controls=[
                ft.Radio(value=engine, label=label,
                    active_color=self.palette.accent,
                    label_style=ft.TextStyle(size=16, color=self.palette.text))
                for engine, label in browser_design.SEARCH_ENGINES
            ]))
        ai_choices = ft.RadioGroup(content=ft.Column(spacing=10))
        quota_notice = self._build_ai_quota_notice(register=False)
        quota_notice.padding = 0
        plus_validity = ft.Text("", size=12, color=self.palette.subtext, visible=False)
        painted_options: tuple[Any, ...] | None = None

        def current() -> bool:
            return not (self._stopped or self._secondary_closing or scope != self._cache_scope()
                        or session is not self.session
                        or not self._secondary_stack or self._secondary_stack[-1] is not entry
                        or entry.get("closing") or self._full_account_ban or self._policy_pending())

        def paint_ai_choices() -> tuple[bool, bool, bool]:
            nonlocal painted_options
            options = self._ai_model_options()
            option_key = tuple((item["id"], item["name"], bool(item.get("plus_only"))) for item in options)
            selected = self._selected_ai_model_id()
            choices_changed = (painted_options != option_key or ai_choices.value != selected
                               or ai_choices.disabled != (not options))
            if painted_options != option_key:
                ai_choices.content.controls = [
                    ft.Radio(value=option["id"], label=option["name"] + (" · Plus专享" if option.get("plus_only") else ""),
                             active_color=self.palette.accent,
                             label_style=ft.TextStyle(size=16, color=self.palette.text))
                    for option in options
                ] if options else [ft.Text("暂无可用的AI模型", size=14, color=self.palette.subtext)]
                painted_options = option_key
            ai_choices.value, ai_choices.disabled = selected, not options
            state = self._plus_quota_state()
            fresh = self._build_ai_quota_notice(register=False, state=state)
            quota_changed = (quota_notice.visible != fresh.visible or quota_notice.content.value != fresh.content.value
                             or quota_notice.content.visible != fresh.visible)
            quota_notice.visible = fresh.visible
            quota_notice.content.value = fresh.content.value
            quota_notice.content.visible = fresh.visible
            expires_at = state.get("expires_at")
            previous_validity = (plus_validity.value, plus_validity.visible)
            plus_validity.value = ""
            plus_validity.visible = False
            if state.get("is_plus") and type(expires_at) in (int, float) and expires_at > 0:
                try:
                    plus_validity.value = "Plus有效期至 " + time.strftime(
                        "%Y-%m-%d %H:%M", time.localtime(expires_at))
                    plus_validity.visible = True
                except (OverflowError, OSError, ValueError):
                    pass
            return choices_changed, quota_changed, previous_validity != (plus_validity.value, plus_validity.visible)

        def paint_updates() -> None:
            changes = paint_ai_choices()
            for control, changed in zip((ai_choices, quota_notice, plus_validity), changes):
                if changed:
                    try:
                        control.update()
                    except (AssertionError, RuntimeError):
                        pass

        speech_section = None
        painted_speech = None

        def refresh_ai_choices() -> None:
            nonlocal painted_speech
            if current():
                paint_updates()
                if speech_section is not None and painted_speech != self._speech_config:
                    painted_speech = self._speech_config
                    speech_section.controls = voice_controls()
                    try:
                        speech_section.update()
                    except (AssertionError, RuntimeError):
                        pass

        def select_ai(event: Any) -> None:
            if not current():
                return
            value = event.control.value
            if not isinstance(value, str) or value not in {option["id"] for option in self._ai_model_options()}:
                ai_choices.value = self._selected_ai_model_id()
                ai_choices.update()
                return
            if not self._select_ai_model(value):
                ai_choices.value = self._selected_ai_model_id()
                ai_choices.update()
                self.show_snack("AI模型偏好保存失败，请检查存储空间", True)
                return
            paint_updates()
            if self._plus_quota_state(value).get("limited"):
                self._show_plus_quota_hint()

        paint_ai_choices()
        ai_choices.on_change = select_ai
        self._search_preferences_ai_refresh = refresh_ai_choices

        def select(event: Any) -> None:
            if not current():
                return
            value = event.control.value
            if not isinstance(value, str) or value not in {"baidu", "bing"}:
                return
            previous = self.store.settings.get("web_search_engine")
            if value == browser_design.preferred_engine(self):
                return
            self.store.settings["web_search_engine"] = value
            try:
                self.store.save_settings()
            except (OSError, ValueError, TypeError):
                if previous is None:
                    self.store.settings.pop("web_search_engine", None)
                else:
                    self.store.settings["web_search_engine"] = previous
                choices.value = browser_design.preferred_engine(self)
                self.page.update()
                self.show_snack("搜索偏好保存失败，请检查存储空间", True)

        choices.on_change = select
        sections = [self.card(ft.Column(tight=True, spacing=10, controls=[
            ft.Text(title, size=16, weight=ft.FontWeight.W_700, color=self.palette.text),
            controls,
        ]), padding=14) for title, controls in (("搜索引擎", choices),
            ("AI模型", ft.Column(tight=True, spacing=8, controls=[ai_choices, quota_notice, plus_validity])))
            if self.feature_enabled("search_engine" if title == "搜索引擎" else "ai_model")]
        if self.phone and self.oxygen_active and all(self.feature_enabled(flag) for flag in
                                                    ("search", "oxygen_assistant", "ai_search")):
            def voice_controls():
                controls = [ft.Text("小基米朗读音色", size=16, weight=ft.FontWeight.W_700,
                                    color=self.palette.text)]
                if not self._speech_config:
                    controls.append(ft.Text("暂无可用的云端语音模型", size=14, color=self.palette.subtext))
                    return controls
                controls.append(ft.Text(f"朗读时，回答文字会发送给云端语音服务「{self._speech_config['name']}」。",
                                        size=13, color=self.palette.subtext))
                voices = ft.RadioGroup(value=voice_prefs.get_voice(self),
                    content=ft.Column(spacing=10, controls=[
                        ft.Radio(value=code, label=voice_prefs.VOICE_NAMES.get(code, code),
                                 active_color=self.palette.accent,
                                 label_style=ft.TextStyle(size=16, color=self.palette.text))
                        for code in voice_prefs.voice_options(self)
                    ]))

                def select_voice(event):
                    if current() and not voice_prefs.set_voice(self, event.control.value):
                        voices.value = voice_prefs.get_voice(self)
                        voices.update()
                        self.show_snack("朗读音色保存失败，请重试", True)

                voices.on_change = select_voice
                return [*controls, voices]

            painted_speech = self._speech_config
            speech_section = ft.Column(tight=True, spacing=10, controls=voice_controls())
            sections.append(self.card(speech_section, padding=14))
        if self.phone:
            sections.append(self.card(self._recommendation_summary(
                lambda _: self.open_personalization_page() if current() else None), padding=14))
        self.show_secondary(ft.Container(expand=True, bgcolor=self.palette.bg,
            content=ft.Column(expand=True, spacing=0, controls=[
                self.page_header("搜索偏好", back=self.go_back),
                ft.ListView(expand=True, padding=16, spacing=10, controls=sections),
            ])), kind="search_preferences")
        if self._secondary_stack and self._secondary_stack[-1].get("kind") == "search_preferences":
            entry = self._secondary_stack[-1]
            if speech_section is not None:
                # Reopening preferences picks up administrator changes without restarting JIMI.
                self.page.run_task(self._refresh_ai_config, self.api.base_url)

    def mine_menu_card(
        self,
        title: str,
        subtitle: str,
        icon: Any,
        on_click: Callable[..., Any],
    ) -> ft.Container:
        if not self.feature_enabled(MENU_FEATURES.get(title, "")):
            return ft.Container(visible=False)
        if self.liquid_ui:
            return liquid_design.mine_menu(self, title, subtitle, icon, on_click)
        if self.modern_ui:
            return modern_design.new_mine_menu(self, title, subtitle, icon, on_click)
        return self.card(
            ft.Row(
                controls=[
                    ft.Container(
                        width=38,
                        height=38,
                        border_radius=13,
                        bgcolor=_with_opacity(0.12, self.palette.accent),
                        alignment=ft.Alignment.CENTER,
                        content=self._ui_components.icon(icon, size=22, color=self.palette.accent),
                    ),
                    ft.Container(
                        expand=True,
                        content=ft.Column(
                            tight=True,
                            spacing=2,
                            controls=[
                                ft.Text(
                                    title,
                                    size=15.5,
                                    weight=ft.FontWeight.W_700,
                                    color=self.palette.text,
                                ),
                            ],
                        ),
                    ),
                    ft.Icon(
                        ft.Icons.CHEVRON_RIGHT_ROUNDED,
                        size=22,
                        color=self.palette.subtext,
                    ),
                ],
                spacing=12,
            ),
            padding=ft.Padding(13, 10, 11, 10),
            radius=17,
            height=76,
            on_click=on_click,
        )

    def _refresh_mine_profile(self) -> None:
        compose_design.sync(self)
        profile = getattr(self, "_mine_profile_card", None)
        if profile is None:
            return
        name = self.session.get("nickname") or self.phone
        profile.content.controls[0] = self.avatar(name, self.session.get("avatar") or "", radius=32)
        label = getattr(self, "_mine_profile_name", None)
        if isinstance(label, ft.Text):
            label.value = name
        else:
            profile.content.controls[1].content.controls[0].value = name
        self._primary_mine_key = (self.phone, self.session.get("nickname"), self.session.get("avatar"))
        profile.update()

    @feature_action("account")
    def open_account_page(self) -> None:
        # 资料修改入口继续使用当前账号请求；页面持有的展示引用与异步刷新需一起核对。
        if self._reopen_advanced_secondary("account"):
            return
        appeal_entries = []
        if self._ban_appeals.chat_scope == self._cache_scope():
            appeal_entries.append(self._ban_appeals.button())
        elif self._ban_appeals.has_record():
            appeal_entries.append(self.mine_menu_card("封禁申诉", "", ft.Icons.HISTORY_ROUNDED,
                                                      self._ban_appeals.open))
        uid_label = ft.Text(
            f"UID：{self.session.get('uid') or '待同步'}",
            size=13, color=self.palette.subtext, selectable=False,
        )
        nickname = self.input_field(
            "昵称",
            value=self.session.get("nickname") or "",
            prefix_icon=ft.Icons.EDIT_OUTLINED,
        )
        old_password = self.input_field(
            "旧密码", password=True, prefix_icon=ft.Icons.LOCK_OUTLINE_ROUNDED
        )
        account_session = self.session
        new_password = self.input_field(
            "新密码", password=True, prefix_icon=ft.Icons.PASSWORD_ROUNDED
        )
        self.account_avatar_holder = ft.Container(
            content=self.avatar(
                self.session.get("nickname") or self.phone,
                self.session.get("avatar") or "",
                radius=44,
            )
        )
        async def save_nickname(_: Any = None) -> None:
            value = nickname.value.strip()
            if not value:
                self.show_snack("昵称不能为空", True)
                return
            try:
                await self.call_api(self.api.change_nickname, self.phone, value)
                self.session["nickname"] = value
                self._private_chat.schedule()
                self.store.settings["nickname"] = value
                self.store.save_settings()
                self._refresh_mine_profile()
                self.show_snack("昵称已更新")
            except ApiError as exc:
                self.show_snack(str(exc), True)

        async def save_password(_: Any = None) -> None:
            if not old_password.value or not new_password.value:
                self.show_snack("请完整填写旧密码和新密码", True)
                return
            if len(new_password.value) < 6:
                self.show_snack("新密码至少需要 6 位", True)
                return
            try:
                await self.call_api(
                    self.api.change_password,
                    self.phone,
                    old_password.value,
                    new_password.value,
                )
                old_password.value = ""
                new_password.value = ""
                self.page.update()
                self.show_snack("密码已修改")
            except ApiError as exc:
                self.show_snack(str(exc), True)

        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    self.page_header("账号", back=self.go_back),
                    ft.Container(
                        expand=True,
                        padding=ft.Padding(16, 4, 16, 18),
                        content=ft.Column(
                            expand=True,
                            scroll=ft.ScrollMode.AUTO,
                            spacing=12,
                            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                            controls=[
                                self.card(
                                    ft.Column(
                                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                        spacing=10,
                                        controls=[
                                            self.account_avatar_holder,
                                            ft.Text(
                                                self.phone,
                                                size=12,
                                                color=self.palette.subtext,
                                            ),
                                            self.primary_button(
                                                "更换头像",
                                                self.pick_account_avatar,
                                                icon=ft.Icons.ADD_A_PHOTO_OUTLINED,
                                                height=42,
                                            ),
                                        ],
                                    ),
                                    padding=18,
                                    radius=21,
                                ),
                                self.card(
                                    ft.Column(
                                        tight=True,
                                        spacing=10,
                                        controls=[
                                            ft.Text(
                                                "个人资料",
                                                size=16,
                                                weight=ft.FontWeight.W_700,
                                                color=self.palette.text,
                                            ),
                                            nickname,
                                            ft.SelectionArea(content=uid_label),
                                            self.primary_button(
                                                "保存昵称",
                                                save_nickname,
                                                icon=ft.Icons.SAVE_OUTLINED,
                                                expand=True,
                                            ),
                                        ],
                                    ),
                                    padding=14,
                                ),
                                self.card(
                                    ft.Column(
                                        tight=True,
                                        spacing=10,
                                        controls=[
                                            ft.Text(
                                                "修改密码",
                                                size=16,
                                                weight=ft.FontWeight.W_700,
                                                color=self.palette.text,
                                            ),
                                            old_password,
                                            new_password,
                                            self.primary_button(
                                                "修改密码",
                                                save_password,
                                                icon=ft.Icons.LOCK_RESET_ROUNDED,
                                                expand=True,
                                            ),
                                        ],
                                    ),
                                    padding=14,
                                ),
                                self.mine_menu_card(
                                    "后台收信", "", ft.Icons.NOTIFICATIONS_OUTLINED,
                                    lambda _: self.page.run_task(self._background_messages.open_page),
                                ),
                                *appeal_entries,
                                self.primary_button(
                                    "退出登录",
                                    lambda _: self.confirm_logout(),
                                    icon=ft.Icons.LOGOUT_ROUNDED,
                                    expand=True,
                                ),
                                self.primary_button(
                                    "注销账号",
                                    lambda _: self.confirm_delete_account(old_password) if self.session is account_session else None,
                                    icon=ft.Icons.DELETE_FOREVER_OUTLINED,
                                    expand=True,
                                    danger=True,
                                ),
                            ],
                        ),
                    ),
                ],
            ),
        )
        self.show_secondary(
            view,
            origin=ft.Alignment(-0.68, -0.22),
            kind="account",
        )
        self.page.run_task(self.refresh_account_uid, uid_label, self._cache_scope(), self.phone)

    async def refresh_account_uid(self, label: ft.Text, scope: str, phone: str) -> None:
        try:
            profile = await self.call_api(self.api.profile, phone)
            if scope != self._cache_scope() or phone != self.phone:
                return
            uid = str(profile.get("uid") or "")
            if not uid or not uid.isascii() or not uid.isdigit():
                return
            changed = self.session.get("uid") != uid
            self.session["uid"] = uid
            self.store.settings["uid"] = uid
            self.store.save_settings()
            if changed:
                self._sync_recommendation_banner()
            label.value = f"UID：{uid}"
            # 只刷新文字，不重建账号页或重新播放切入动画。
            try:
                label.update()
            except Exception:
                pass
        except ApiError:
            pass  # 离线时继续展示上次同步的 UID。

    async def pick_account_avatar(self, _: Any = None) -> None:
        session, scope, phone = self.session, self._cache_scope(), self.phone
        def current():
            return session is self.session and scope == self._cache_scope() and not self._stopped
        try:
            files = await ft.FilePicker().pick_files(
                dialog_title="选择头像",
                allow_multiple=False,
                with_data=bool(getattr(self.page, "web", False)),
                compression_quality=88,
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["png", "jpg", "jpeg", "gif", "webp"],
            )
            if not files or not current():
                return
            selected = files[0]
            content = await _selected_image_bytes(selected, 5 * 1024 * 1024, "头像不能超过 5MB")
            if not current():
                return
            result = await self.call_api(
                self.api.upload_bytes,
                "/api/set_avatar",
                {"phone": phone},
                selected.name,
                content,
            )
            if not current():
                return
            avatar_url = str(result.get("avatar") or "")
            self.session["avatar"] = avatar_url
            self.store.settings["avatar"] = avatar_url
            self.store.save_settings()
            self.account_avatar_holder.content = self.avatar(
                self.session.get("nickname") or self.phone,
                avatar_url,
                radius=44,
            )
            try:
                self.account_avatar_holder.update()
            except RuntimeError:
                pass  # The account page may have closed while its upload was in flight.
            self._refresh_mine_profile()
            self.show_snack("头像已更新")
        except (ApiError, OSError) as exc:
            if current():
                self.show_snack(str(exc), True)

    def logout(self) -> None:
        if self._secure_groups.begin_logout():
            return
        self._finish_logout()

    def confirm_logout(self) -> None:
        if not self.store.settings.get("secure_group_scope"):
            self.logout()
            return
        self.show_dialog("退出登录", ft.Text("退出后，本机加密群历史将永久清除，重新登录也无法恢复。"),
                         [ft.TextButton("取消", on_click=lambda _: self.close_dialog()),
                          ft.TextButton("退出登录", on_click=self._accept_logout)])

    def _accept_logout(self, _):
        self.close_dialog()
        self.logout()

    def _finish_logout(self) -> None:
        # 先撤销各功能授权与任务，再清空登录态和控件；保留原账号待落盘发送快照，不删除历史数据。
        from jimi_reco_mobile import detach
        detach(self)
        grant_scope = self._oxygen_grant_scope()
        if grant_scope:
            self.page.run_task(self._oxygen_grant, grant_scope, "clear")
        self._private_chat.reset()
        self._feedback.reset()
        self._ban_appeals.reset()
        self.page.run_task(self._background_messages.clear, self.phone, self.api.base_url)
        self.stop()
        for pending in self._chat_cache_pending.values():
            pending["host"] = None
        self._chat_cache_loading = None
        self.store.clear_session()
        self.session = {"phone": "", "nickname": "", "avatar": "", "uid": ""}
        self._full_account_ban = None
        self._full_ban_screen = False
        self._startup_access_ready = False
        self.api.account_phone = ""
        self._policy_accepted_version = ""
        self._policy_gate_visible = False
        self._policy_prompted_version = ""
        self._registration_policy_version = ""
        self._auth_policy_changed = None
        self.friends = []
        self.groups = []
        self.chat_messages = []
        # Queued writes and send replies still need this account-scoped overlay.
        # A durable write retires it without exposing it to another login.
        self._chat_bubble_cache = {}
        self._chat_older_control = None
        self.ai_request_generation += 1
        self.ai_context = []
        self.current_ai_record = None
        self._ai_history_scope = None
        self.search_draft = ""
        self._normal_search_pending = None
        self._normal_search_open = False
        self._retained_search_result = None
        self._search_catalogs.clear()
        self._search_catalog_updated.clear()
        self.aurora_active = False
        self.aurora_border = None
        self.aurora_input = None
        self.search_focus_sink = None
        self.search_result_host = None
        self._search_home_list = None
        self.search_thinking = None
        self._thinking_animation_generation += 1
        self.followup_input = None
        self.ai_messages_list = None
        self.followup_thinking = None
        self._contacts_scope = ""
        self.active_chat = None
        self._stopped = False
        self._contacts_poll_started = False
        self.mount()

    def confirm_delete_account(self, password_source: ft.TextField | None = None) -> None:
        phone, session, scope = self.phone, self.session, self._cache_scope()
        if not phone:
            return
        password = self.input_field("当前账号密码", password=True)
        if password_source is not None and password_source.value:
            password.value, password_source.value = password_source.value, ""
            password_source.update()
        busy = False

        def current():
            return self.session is session and self.phone == phone and self._cache_scope() == scope

        def dismiss(_):
            password.value = ""

        def cancel(_):
            if not busy:
                dismiss(None)
                self._close_removal_progress(dialog)

        async def delete(_: Any = None) -> None:
            nonlocal busy
            if busy or not dialog.open or not current():
                return
            if not password.value:
                self.show_snack("请输入当前账号密码", True)
                return
            supplied, password.value = password.value, ""
            busy = confirm_button.disabled = cancel_button.disabled = True
            dialog.update()
            try:
                await self.call_api(self.api.delete_account, phone, supplied)
            except ApiError as exc:
                if current() and dialog.open:
                    self.show_snack(str(exc), True)
            else:
                if current():
                    self._close_removal_progress(dialog)
                    self.logout()
            finally:
                busy = False
                if current() and dialog.open:
                    confirm_button.disabled = cancel_button.disabled = False
                    dialog.update()

        confirm_button = ft.TextButton("确认注销", on_click=delete)
        cancel_button = ft.TextButton("取消", on_click=cancel)
        dialog = self.show_dialog(
            "注销账号",
            ft.Column(tight=True, controls=[
                ft.Text("账号、好友关系和所在群聊将被清理，此操作不可恢复。", color=self.palette.text),
                password,
            ]),
            [cancel_button, confirm_button],
            on_dismiss=dismiss,
        )

    @feature_view("ui_style")
    def _ui_version_selector(self) -> ft.Control:
        return modern_design.ui_version_selector(self)

    @feature_action("ui_style")
    def change_ui_version(self, version: str) -> None:
        # 调度前预留切换事务，连续点击不能启动多个重建；只在允许的页面发起。
        if (version not in {"new", "legacy", "millennium", "liquid"} or version == self.ui_version
                or self._secondary_closing or self._ui_switch_pending or self._stopped):
            return
        if self._secondary_stack and self._secondary_stack[-1].get("kind") != "appearance":
            return
        # Reserve the transaction before queueing it: fast repeated selections
        # cannot rebuild the UI twice or commit an older selection afterwards.
        self._ui_switch_pending = True
        self._ui_switch_serial += 1
        self.page.run_task(self._switch_ui_version, version, self._ui_switch_serial)

    async def _switch_ui_version(self, version: str, serial: int) -> None:
        # 先显示过渡遮罩，再准备新风格并保存偏好；失败恢复旧风格，始终保留账号和 AI 上下文。
        old_version = self.ui_version
        previous_setting = self.store.settings.get("ui_version")
        old_palette = self.palette
        stage = ft.Container(
            left=0, top=0, right=0, bottom=0, alignment=ft.Alignment.CENTER,
            bgcolor=_with_opacity(0.68, self.palette.bg), blur=ft.Blur(12, 12),
            on_click=lambda _: None,
            animate_opacity=ft.Animation(160, ft.AnimationCurve.EASE_OUT_CUBIC),
            content=ft.Container(width=80, height=80, border_radius=24,
                bgcolor=_with_opacity(0.94, self.palette.card),
                border=ft.Border.all(1, _with_opacity(0.36, "#FFFFFF")),
                shadow=ft.BoxShadow(color="#24224672", blur_radius=28, offset=ft.Offset(0, 8)),
                alignment=ft.Alignment.CENTER,
                content=ft.ProgressRing(width=38, height=38, stroke_width=3,
                    color="#2587E8", bgcolor="#308BBEE9")),
        )
        self._ui_switch_stage = stage
        host = getattr(self, "_scene_host", None)
        if host is not None:
            host.controls.append(stage)
        else:
            self.page.overlay.append(stage)
        self.page.update()
        context, record = self.ai_context, self.current_ai_record
        result_content = self.search_result_host.content if self.search_result_host is not None else None
        if self.aurora_input is not None:
            self.search_draft = str(self.aurora_input.value or "")
        try:
            # The native popup finishes its reverse transition and the native
            # indeterminate ring gets a painted frame BEFORE costly rebuilding.
            await asyncio.sleep(0.20)
            if self._stopped or serial != self._ui_switch_serial:
                return
            if version == "liquid" and not await self._ensure_liquid_renderer():
                raise RuntimeError(self._liquid_unavailable_reason)
            self.store.settings["ui_version"] = version
            self.store.save_settings()
            self.aurora_generation += 1
            self.aurora_active = False
            self.stop_thinking_strip_animation()
            self.ui_version = version
            self.palette = self._make_palette()
            self._last_press_source = None
            # 换肤前的入口可能不再存在。恢复其可见状态并断开旧控件引用，随后就地刷新外观页。
            # 搜索结果如果沿用原控件，还要根据新主题重新处理材质，不能重新发送上次的 AI 请求。
            for entry in self._secondary_stack:
                self._restore_secondary_source(entry)
                entry["source_control"] = None
            if self._secondary_stack:
                self.refresh_appearance_in_place()
            else:
                self.configure_page()
                self.show_primary(self.active_tab, animate=False)
            self.ai_context, self.current_ai_record = context, record
            if result_content is not None and self.active_tab == "search" and self.search_result_host is not None:
                liquid_design.enable_glass(result_content, self.liquid_ui)
                if self.liquid_ui:
                    result_content = liquid_design.normalize_tree(self, result_content)
                elif self.millennium_ui:
                    millennium_design.normalize_tree(self, result_content)
                elif self.modern_ui:
                    modern_design.normalize_tree(self, result_content)
                self.search_result_host.content = result_content
            self.page.update()
            # Let the client lay out the new chrome and decode the packaged
            # scenery while the cover stays opaque; no network fetch is needed.
            await asyncio.sleep(0.28 if self.millennium_ui else 0.10)
            stage.opacity = 0.0
            self.page.update()
            await asyncio.sleep(0.18)
        except Exception:
            self.ui_version, self.palette = old_version, old_palette
            if previous_setting is None:
                self.store.settings.pop("ui_version", None)
            else:
                self.store.settings["ui_version"] = previous_setting
            try:
                self.store.save_settings()
                if self._secondary_stack:
                    self.refresh_appearance_in_place()
            except Exception:
                pass
            self.show_snack(self._liquid_unavailable_reason
                if version == "liquid" and not self._liquid_ready else "界面切换失败，请重试", True)
        finally:
            self.ai_context, self.current_ai_record = context, record
            if host is not None and stage in host.controls:
                host.controls.remove(stage)
            elif stage in self.page.overlay:
                self.page.overlay.remove(stage)
            self._ui_switch_stage = None
            if serial == self._ui_switch_serial:
                self._ui_switch_pending = False
            # Build the final selector with interaction enabled only after the
            # transaction, without another appearance-page entry animation.
            if not self._stopped and self._secondary_stack and self._secondary_stack[-1].get("kind") == "appearance":
                self.open_appearance_page(replace=True)
            if not self._stopped:
                self.page.update()

    @feature_action("dark_mode")
    def change_dark_mode(self, dark: bool) -> None:
        if bool(dark) == self.dark:
            return
        self.dark = bool(dark)
        self.store.settings["dark"] = self.dark
        self.store.save_settings()
        self.palette = self._make_palette()
        self.refresh_appearance_in_place()

    def change_performance_mode(self, enabled: bool) -> None:
        # 性能模式改变只影响视觉准备和原生材质租约，不更改账号、网络或聊天业务状态。
        if not self.liquid_ui:
            return
        if enabled and not self._advanced_material_ready:
            self.show_snack("性能模式需要安装包含新版原生组件的客户端", True)
            return
        if bool(enabled) == self.performance_mode:
            return
        if self.aurora_input is not None:
            self.search_draft = str(self.aurora_input.value or "")
        self.performance_mode = bool(enabled)
        self.store.settings["performance_mode"] = self.performance_mode
        self.store.save_settings()
        self._performance.cancel()
        self._nav_palette_key = None
        if self._secondary_stack and self._secondary_stack[-1].get("kind") == "appearance":
            self.refresh_appearance_in_place()
        else:
            self.show_primary(self.active_tab, animate=False)
        self._performance.schedule()

    @feature_view("app_icon")
    def app_icon_settings_card(self) -> ft.Control:
        """Reuse the style row, arrow anchor and popup animation unchanged."""
        from jimi_ui_picker import StylePicker
        self._app_icon_picker = StylePicker(
            self, title="应用图标", choices=(("classic", "旧图标"), ("cat", "新图标")),
            get_value=lambda: self.app_icon,
            on_select=lambda icon: self.page.run_task(self.change_app_icon, icon),
            is_busy=lambda: self._app_icon_pending is not None or self._ui_switch_pending,
        )
        if not self._app_icon_checked and not self._app_icon_loading:
            self._app_icon_loading = True
            self.page.run_task(self._load_app_icon)
        return self._app_icon_picker.control

    @feature_view("navigation_style")
    def navigation_style_settings_card(self) -> ft.Control:
        """The same anchored picker and motion as UI style and launcher icon."""
        self._navigation_style_picker = ui_picker.StylePicker(
            self, title="底部导航栏样式",
            choices=(("dock", "悬浮方块"), ("orb", "独立圆球")),
            get_value=lambda: self.navigation_style,
            on_select=self.change_navigation_style,
            is_busy=lambda: self._ui_switch_pending or self._secondary_closing,
        )
        return self._navigation_style_picker.control

    def _app_icon_service(self) -> Any:
        # 复用原生扩展服务实例；页面重建时不要重复持有多个服务桥。
        if self._native_updater is None:
            try:
                from jimi_update_native import UpdateNative
            except ImportError:
                import jimi_update_boot
                package = jimi_update_boot._BUNDLE_ROOT / "extensions" / "jimi-update-native" / "src"
                if str(package) not in sys.path:
                    sys.path.append(str(package))
                from jimi_update_native import UpdateNative
            self._native_updater = UpdateNative()
        registry = getattr(self.page, "_services", None)
        if (registry is not None and isinstance(self._native_updater, ft.Service)
                and not any(item is self._native_updater for item in registry._services)):
            registry.register_service(self._native_updater)
        return self._native_updater

    def _update_app_icon_choices(self) -> None:
        picker = getattr(self, "_app_icon_picker", None)
        if picker is not None:
            picker.refresh_value()
        if not self._stopped:
            self.page.update()

    async def _load_app_icon(self) -> None:
        serial = self._app_icon_serial
        completed = False
        try:
            result = await asyncio.wait_for(self._app_icon_service().launcher_icon_state(), timeout=3)
            completed = isinstance(result, dict) and isinstance(result.get("available"), bool)
            if (self._stopped or serial != self._app_icon_serial
                    or not isinstance(result, dict) or result.get("available") is not True):
                return
            icon = result.get("icon")
            if icon in {"classic", "cat"}:
                # Android's persisted component state is authoritative even if
                # the user cleared the Python settings or switched accounts.
                self.app_icon = icon
                self._cache_app_icon()
                self._update_app_icon_choices()
        except Exception:
            pass  # Ordinary Flet previews have no Android launcher bridge.
        finally:
            self._app_icon_loading = False
            self._app_icon_checked = self._app_icon_checked or completed

    @feature_action("app_icon")
    async def change_app_icon(self, icon: str) -> None:
        # 调用原生图标切换后同步本地选择；原生不支持时保留兼容状态。
        if (icon not in {"classic", "cat"} or self._app_icon_pending is not None
                or self._stopped):
            return
        self._app_icon_serial += 1
        self._app_icon_pending = icon
        self._update_app_icon_choices()
        try:
            result = await asyncio.wait_for(self._app_icon_service().set_launcher_icon(icon), timeout=8)
            if (isinstance(result, dict) and result.get("available") is False
                    and result.get("reason") == "launcher_entry_refresh_required"):
                if not self._stopped:
                    self.show_snack("请先从最近任务划掉 JIMI，再从桌面图标打开一次后切换图标。")
                return
            if (not isinstance(result, dict) or result.get("available") is not True
                    or result.get("icon") != icon):
                raise RuntimeError("launcher_unavailable")
            self.app_icon = icon
            self._app_icon_checked = True
            self._cache_app_icon()
            if not self._stopped and result.get("changed"):
                self.show_snack("图标已切换，桌面可能需要稍等片刻刷新。")
        except asyncio.TimeoutError:
            # A timed-out transport cannot cancel an Android component change.
            # Reconcile the real state rather than caching a false failure.
            self._app_icon_checked = False
            if not self._stopped:
                self.show_snack("桌面图标正在刷新，稍后会确认当前图标。")
                self._app_icon_loading = True
                self.page.run_task(self._load_app_icon)
        except Exception:
            if not self._stopped:
                self.show_snack("暂时无法切换桌面图标，请使用包含此功能的安卓安装包。", True)
        finally:
            self._app_icon_pending = None
            self._update_app_icon_choices()

    def _cache_app_icon(self) -> None:
        self.store.settings["app_icon"] = self.app_icon
        try:
            self.store.save_settings()
        except OSError:
            pass  # The Android component choice survives independently.

    @feature_action("appearance")
    def open_appearance_page(self, *, replace: bool = False) -> None:
        if not replace and self._reopen_advanced_secondary("appearance"):
            return
        if self.liquid_ui:
            liquid_design.appearance_page(self, replace=replace, accent_choices=ACCENT_CHOICES)
            return
        if self.millennium_ui:
            millennium_design.appearance_page(self, replace=replace)
            return
        if self.modern_ui:
            modern_design.new_appearance_page(self, replace=replace)
            return
        dark_switch = ft.Switch(
            value=self.dark,
            adaptive=True,
            active_color=self.palette.accent,
        )

        def toggle_dark(event: Any) -> None:
            next_dark = bool(event.control.value)
            if next_dark == self.dark:
                return
            self.dark = next_dark
            self.store.settings["dark"] = self.dark
            self.store.save_settings()
            self.palette = self._make_palette()
            self.refresh_appearance_in_place()

        dark_switch.on_change = toggle_dark
        swatches: list[ft.Control] = []
        for name, value in ACCENT_CHOICES.items():
            selected = value == self.palette.accent
            swatches.append(
                ft.Container(
                    width=58,
                    height=58,
                    border_radius=19,
                    bgcolor=value,
                    border=ft.Border.all(3 if selected else 1, "#FFFFFF" if selected else _with_opacity(0.25, "#FFFFFF")),
                    shadow=ft.BoxShadow(
                        color=_with_opacity(0.30 if selected else 0.12, value),
                        blur_radius=18 if selected else 8,
                        spread_radius=1 if selected else 0,
                    ),
                    alignment=ft.Alignment.CENTER,
                    tooltip=name,
                    on_click=lambda _, color=value: self.change_accent(color),
                    ink=True,
                    content=ft.Icon(
                        ft.Icons.CHECK_ROUNDED,
                        color="#FFFFFF",
                        size=24,
                        opacity=1 if selected else 0,
                    ),
                )
            )
        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    self.page_header("外观", back=self.go_back),
                    ft.Container(
                        expand=True,
                        padding=ft.Padding(16, 4, 16, 18),
                        content=ft.Column(
                            expand=True,
                            scroll=ft.ScrollMode.AUTO,
                            spacing=12,
                            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                            controls=[
                                self._ui_version_selector(),
                                self.app_icon_settings_card(),
                                self.navigation_style_settings_card(),
                                self._floating_shortcuts.settings_card(),
                                ui_picker.appearance_section(self,
                                    ft.Row(
                                        controls=[
                                            ft.Container(
                                                width=40,
                                                height=40,
                                                border_radius=14,
                                                bgcolor=_with_opacity(0.12, self.palette.accent),
                                                alignment=ft.Alignment.CENTER,
                                                content=ft.Icon(
                                                    ft.Icons.DARK_MODE_OUTLINED,
                                                    color=self.palette.accent,
                                                ),
                                            ),
                                            ft.Container(
                                                expand=True,
                                                content=ft.Column(
                                                    tight=True,
                                                    spacing=2,
                                                    controls=[
                                                        ft.Text(
                                                            "深色模式",
                                                            size=15.5,
                                                            weight=ft.FontWeight.W_700,
                                                            color=self.palette.text,
                                                        ),
                                                        ft.Text(
                                    "柔和的深色背景，夜间使用更舒适",
                                                            size=11.5,
                                                            color=self.palette.subtext,
                                                        ),
                                                    ],
                                                ),
                                            ),
                                            dark_switch,
                                        ],
                                        spacing=11,
                                    ),
                                    padding=18, feature="dark_mode",
                                ),
                                ui_picker.appearance_section(self,
                                    ft.Column(
                                        tight=True,
                                        spacing=13,
                                        controls=[
                                            ft.Text(
                                                "主题颜色",
                                                size=16,
                                                weight=ft.FontWeight.W_700,
                                                color=self.palette.text,
                                            ),
                                            ft.Row(
                                                wrap=True,
                                                spacing=10,
                                                run_spacing=10,
                                                controls=swatches,
                                            ),
                                            ft.Text(
                                                "主题色会同步应用到导航栏、发光输入框、按钮和未读提醒。",
                                                size=11.5,
                                                color=self.palette.subtext,
                                            ),
                                        ],
                                    ),
                                    padding=18, feature="accent",
                                ),
                                self.wallpaper_settings_card(),
                            ],
                        ),
                    ),
                ],
            ),
        )
        self.show_secondary(
            view,
            origin=ft.Alignment(-0.68, 0.04),
            kind="appearance",
            replace=replace,
            animate=not replace,
        )

    @feature_action("navigation_style")
    def change_navigation_style(self, style: str) -> None:
        if style not in {"dock", "orb"} or style == self.navigation_style:
            return
        self.navigation_style = style
        self.store.settings["navigation_style"] = style
        self.store.save_settings()
        self.refresh_appearance_in_place()

    def refresh_appearance_in_place(self) -> None:
        """更新主题但保留当前二级页层级，避免退出再进入造成闪烁。"""
        self.configure_page()
        self._floating_shortcuts.sync()
        # 二级页覆盖在根页面上方，根页面可以在用户无感知时同步换肤。
        self.show_primary(self.active_tab, animate=False)
        self.open_appearance_page(replace=True)

    def refresh_ui_skin(self) -> bool:
        # 显式刷新数据皮肤并只更新受影响表面，不重新挂载登录态或页面控制器。
        """Apply a data-only skin revision without rebuilding any page or route.

        This reads the active packaged/verified asset slot, never downloads or
        activates pending Python code. Cross-renderer theme switches retain
        their existing rebuild path. Call explicitly while idle; a caller must
        retry later if motion is active. No lifecycle/per-frame disk polling.
        """
        if (self._stopped or self._ui_switch_pending or self._navigation_transitioning
                or self._secondary_closing
                or getattr(self, "_nav_dragging", False) or getattr(self, "_nav_pressed", False)
                or any(not entry["ready"].is_set() for entry in self._secondary_stack)):
            return False
        changed = self._ui_components.skins.reload(self.ui_version, self.dark)
        mounted = []
        for control in changed:
            try:
                if control.page is self.page:
                    mounted.append(control)
            except (AssertionError, RuntimeError):
                pass
        if mounted:
            self.page.update(*mounted)
        return bool(changed)

    @feature_action("accent")
    def change_accent(self, color: str) -> None:
        if color not in ACCENT_CHOICES.values():
            return
        if color == self.palette.accent:
            return
        self.store.settings["accent"] = color
        self.store.save_settings()
        self.palette = self._make_palette()
        self.refresh_appearance_in_place()

    # ---------------------------- 搜索记录（位于“我的”内） ----------------------------
    @staticmethod
    def _favorite_key(kind: str, payload: dict[str, Any]) -> str:
        identity: Any = payload
        if kind == "message":
            chat, message = payload.get("chat", {}), payload.get("message", {})
            identity = [chat.get("type"), chat.get("id"), message.get("id") or message]
        elif kind == "history":
            identity = payload.get("id") or payload
        elif kind == "result":
            identity = payload.get("url") or payload
        elif kind == "anime":
            identity = payload.get("subject_id")
            if type(identity) is not int or not 0 < identity <= 2147483647:
                raise ValueError("番剧缺少有效编号")
        return kind + ":" + hashlib.sha256(
            json.dumps(identity, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    def is_favorite(self, kind: str, payload: dict[str, Any]) -> bool:
        if kind == "anime":
            subject = payload.get("subject_id")
            if type(subject) is not int or not 0 < subject <= 2147483647:
                return False
        return self.store.has_favorite(self._cache_scope(), self._favorite_key(kind, payload))

    @feature_view("favorites")
    def favorite_button(self, kind: str, payload: dict[str, Any]) -> ft.IconButton:
        if kind == "anime":
            from jimi_oxygen_anime import favorite_payload
            payload = favorite_payload(payload)
            if (not payload or not self.oxygen_active or not self.feature_enabled("oxygen_anime")
                    or not self.feature_enabled("oxygen_favorites")):
                return ft.Container(visible=False)
        scope = self._cache_scope()
        key = self._favorite_key(kind, payload)
        saved = self.store.has_favorite(scope, key)
        def toggle(_: Any) -> None:
            if scope == self._cache_scope():
                self.toggle_favorite(kind, payload)
        button = ft.IconButton(
            icon=ft.Icons.STAR_ROUNDED if saved else ft.Icons.STAR_BORDER_ROUNDED,
            icon_color=(self.palette.text if self.modern_ui else "#F2B544") if saved else self.palette.subtext,
            icon_size=22, tooltip="取消收藏" if saved else "收藏", on_click=toggle,
        )
        self._favorite_stars[(scope, key, id(button))] = button
        return button

    @feature_action("favorites")
    def toggle_favorite(self, kind: str, payload: dict[str, Any]) -> None:
        # 收藏写入独立内容快照；先确认持久化成功，再更新当前按钮与相关页面。
        if kind == "anime":
            from jimi_oxygen_anime import favorite_payload
            payload = favorite_payload(payload)
            if (not payload or not self.oxygen_active or not self.feature_enabled("oxygen_anime")
                    or not self.feature_enabled("oxygen_favorites")):
                return
        if not self.phone:
            self.show_snack("请先登录后收藏", True)
            return
        scope, key = self._cache_scope(), self._favorite_key(kind, payload)
        saved = self.store.has_favorite(scope, key)
        record = None if saved else {
            "id": key, "kind": kind, "payload": payload,
            "created_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        try:
            self.store.set_favorite(scope, key, record)
        except (OSError, ValueError, TypeError):
            self.show_snack("收藏保存失败，请检查存储空间", True)
            return
        # 落盘成功后才发送兴趣反馈。收藏和取消都要通知已展示过该内容的推荐会话，
        # 否则星标已经熄灭，后续推荐仍可能按上次收藏处理。
        if kind == "anime":
            from jimi_personalization import record_anime, record_public_bookmark

            record_public_bookmark(self, {**payload, "kind": "anime"}, not saved)
            from jimi_reco_mobile import post
            post(self, {**payload, "kind": "anime"}, "favorite" if not saved else "unfavorite")
            if not saved:
                record_anime(self, payload, "favorite")
        self._favorites_dirty = True
        for (owner, favorite, _), button in self._favorite_stars.items():
            if owner == scope and favorite == key:
                button.icon = ft.Icons.STAR_BORDER_ROUNDED if saved else ft.Icons.STAR_ROUNDED
                button.icon_color = self.palette.subtext if saved else self.palette.text if self.modern_ui else "#F2B544"
                button.tooltip = "收藏" if saved else "取消收藏"
        if self._secondary_stack and self._secondary_stack[-1].get("kind") == "favorites":
            self.open_favorites_page(replace=True)
        else:
            self.page.update()
        self.show_snack("已取消收藏" if saved else "已收藏")

    @staticmethod
    def _favorite_title(record: dict[str, Any]) -> str:
        payload, kind = record.get("payload", {}), record.get("kind")
        if kind == "message":
            message = payload.get("message", {})
            if message.get("type") == "image":
                return "[图片]"
            if message.get("type") == "share":
                return str((message.get("share_data") or {}).get("title") or "分享内容")
            return str(message.get("msg") or "聊天消息")
        return str(payload.get("query") or payload.get("title") or payload.get("content") or payload.get("url") or "收藏内容")

    @feature_action("favorites")
    def open_favorites_page(self, *, replace: bool = False) -> None:
        if not replace and self._reopen_advanced_secondary("favorites"):
            return
        self._favorites_dirty = False
        records = self.store.favorite_records(self._cache_scope())
        labels = {"message": "聊天消息", "history": "搜索记录", "result": "搜索结果", "ai": "AI 回答",
                  "anime": "番剧"}
        cards = []
        chat_cards, search_cards = [], []
        for record in records:
            kind, payload = str(record.get("kind") or ""), record.get("payload", {})
            if not isinstance(payload, dict):
                continue
            if kind == "anime":
                from jimi_oxygen_anime import favorite_payload
                payload = favorite_payload(payload)
                if (not payload or not self.oxygen_active or not self.feature_enabled("oxygen_anime")
                        or not self.feature_enabled("oxygen_favorites")):
                    continue
                record = {**record, "payload": payload}
            cards.append(self.card(
                ft.Row(spacing=8, controls=[
                    ft.Container(expand=True, content=ft.Column(tight=True, spacing=5, controls=[
                        ft.Text(self._favorite_title(record), size=14.5, color=self.palette.text,
                                max_lines=3, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(f"{labels.get(kind, '收藏')} · {str(record.get('created_at') or '').replace('T', ' ')[:16]}",
                                size=11, color=self.palette.subtext),
                    ])),
                    self.favorite_button(kind, payload),
                ]), padding=14, radius=18,
                on_click=lambda _, value=record: self.open_favorite_detail(value),
            ))
            (chat_cards if kind in {"message", "anime"} else search_cards).append(cards[-1])
        if self.oxygen_active:
            from jimi_oxygen import favorites
            body = favorites(self, chat_cards, search_cards, replace=replace)
        else:
            body = (favorite_list_view(cards) if cards else self.empty_state(
                ft.Icons.STAR_BORDER_ROUNDED, "还没有收藏", "长按聊天消息，或点击搜索内容旁的星星即可收藏"))
        self.show_secondary(ft.Container(
            expand=True, bgcolor=self.palette.bg,
            content=ft.Column(expand=True, spacing=0, controls=[
                self.page_header("收藏", back=self.go_back), body,
            ])), kind="favorites", replace=replace)

    @feature_action("favorites")
    def open_favorite_detail(self, record: dict[str, Any]) -> None:
        payload, kind = record.get("payload", {}), str(record.get("kind") or "")
        if kind == "anime":
            from jimi_oxygen_anime import favorite_payload
            from jimi_oxygen_feed import _feed
            payload = favorite_payload(payload)
            if (payload and self.oxygen_active and self.feature_enabled("oxygen_anime")
                    and self.feature_enabled("oxygen_favorites")):
                _feed(self).subject({**payload, "kind": "anime"})
            return
        if kind == "history":
            self.open_history_detail(payload)
            return
        controls: list[ft.Control] = []
        if kind == "message":
            message, chat = payload.get("message", {}), payload.get("chat", {})
            shared = message.get("share_data")
            if message.get("type") == "share" and isinstance(shared, dict) and shared.get("kind") == "anime_subject":
                from jimi_oxygen_feed import open_shared_anime
                open_shared_anime(self, shared)
                return
            controls.append(ft.Text(
                f"{chat.get('name') or '聊天消息'} · {message.get('sender_name') or ''} {message.get('time') or ''}",
                size=12, color=self.palette.subtext))
            if message.get("type") == "image" and message.get("media_url"):
                url = self.api.absolute_media_url(str(message["media_url"]))
                controls.append(ft.Container(
                    on_click=lambda _: self.open_image_viewer(url),
                    content=ft.Image(src=self._media_source(url), fit=ft.BoxFit.CONTAIN, height=300)))
            else:
                controls.append(ft.SelectionArea(content=ft.Text(
                    str(message.get("msg") or self._favorite_title(record)),
                    size=15, color=self.palette.text, selectable=False)))
            link = str((message.get("share_data") or {}).get("url") or "")
        else:
            controls.append(ft.SelectionArea(content=ft.Text(
                "小基米的回答" if kind == "ai" else self._favorite_title(record), size=18,
                weight=ft.FontWeight.W_600, color=self.palette.text, selectable=False)))
            text = str(payload.get("content") or payload.get("description") or payload.get("snippet") or "")
            if text and (kind == "ai" or text != self._favorite_title(record)):
                controls.append(ft.SelectionArea(content=ft.Text(
                    text, size=15, color=self.palette.text, selectable=False)))
            link = str(payload.get("url") or "")
        if link:
            controls.append(ft.SelectionArea(content=ft.Text(
                link, size=12, color=self.palette.accent, selectable=False)))
            controls.append(ft.TextButton("打开链接", url=link))
        self.show_secondary(ft.Container(
            expand=True, bgcolor=self.palette.bg,
            content=ft.Column(expand=True, spacing=0, controls=[
                self.page_header("收藏详情", back=self.go_back, actions=[self.favorite_button(kind, payload)]),
                ft.ListView(expand=True, padding=18, spacing=14, controls=controls),
            ])), kind="favorite_detail")

    @feature_action("history")
    def open_history_page(self, *, replace: bool = False) -> None:
        # 按当前账号的历史快照构建列表；删除记录不应影响已独立保存的收藏。
        if not replace and self._reopen_advanced_secondary("history"):
            return
        scope = self._cache_scope()
        records = list(self.store.history)
        if not records:
            body: ft.Control = self.empty_state(
                ft.Icons.HISTORY_TOGGLE_OFF_ROUNDED,
                "还没有搜索记录",
                "普通搜索、AI 搜索和追问会出现在这里",
            )
            clear_action: list[ft.Control] = []
        else:
            cards: list[ft.Control] = []
            for record in records:
                record_type = str(record.get("type") or "search")
                is_ai = record_type == "ai"
                query = str(record.get("query") or "未命名搜索")
                created = str(record.get("created_at") or "").replace("T", " ")[:16]
                count = (
                    len(record.get("messages", []))
                    if is_ai
                    else len(record.get("results", []))
                )
                cards.append(
                    self.card(
                        ft.Row(
                            controls=[
                                ft.Container(
                                    width=42,
                                    height=42,
                                    border_radius=14,
                                    bgcolor=_with_opacity(0.12, self.palette.accent),
                                    alignment=ft.Alignment.CENTER,
                                    content=ft.Icon(
                                        ft.Icons.AUTO_AWESOME_ROUNDED
                                        if is_ai
                                        else ft.Icons.SEARCH_ROUNDED,
                                        color=self.palette.accent,
                                        size=22,
                                    ),
                                ),
                                ft.Container(
                                    expand=True,
                                    content=ft.Column(
                                        tight=True,
                                        spacing=2,
                                        controls=[
                                            ft.Text(
                                                query,
                                                size=14.5,
                                                weight=ft.FontWeight.W_700,
                                                color=self.palette.text,
                                                max_lines=2,
                                                overflow=ft.TextOverflow.ELLIPSIS,
                                            ),
                                            ft.Text(
                                                f"{created} · {count} 条"
                                                if created
                                                else f"{count} 条",
                                                size=11,
                                                color=self.palette.subtext,
                                            ),
                                        ],
                                    ),
                                ),
                                self.round_icon_button(
                                    ft.Icons.DELETE_OUTLINE_ROUNDED,
                                    lambda _, rid=str(record.get("id") or ""), owner=scope: self.delete_history_record(rid, scope=owner),
                                    color=self.palette.danger,
                                    size=38,
                                    tooltip="删除记录",
                                ),
                                self.favorite_button("history", record),
                                ft.Icon(
                                    ft.Icons.CHEVRON_RIGHT_ROUNDED,
                                    color=self.palette.subtext,
                                    size=21,
                                ),
                            ],
                            spacing=9,
                        ),
                        padding=11,
                        radius=16,
                        on_click=lambda _, value=dict(record), owner=scope: self.open_history_detail(value, scope=owner),
                    )
                )
            body = ft.ListView(
                expand=True,
                spacing=9,
                padding=ft.Padding(16, 4, 16, 18),
                controls=cards,
            )
            clear_action = [
                self.round_icon_button(
                    ft.Icons.DELETE_SWEEP_OUTLINED,
                    lambda _, owner=scope: self.confirm_clear_history(scope=owner),
                    color=self.palette.danger,
                    tooltip="清空记录",
                )
            ]
        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    self.page_header(
                        "搜索记录",
                        back=self.go_back,
                        actions=clear_action or None,
                    ),
                    body,
                ],
            ),
        )
        self.show_secondary(
            view,
            origin=ft.Alignment(-0.68, 0.34),
            kind="history",
            replace=replace,
        )

    def delete_history_record(self, record_id: str, *, scope: str | None = None) -> None:
        if scope is not None and scope != self._cache_scope():
            return
        self.store.history = [
            item
            for item in self.store.history
            if str(item.get("id") or "") != record_id
        ]
        self.store.save_history()
        self.open_history_page(replace=True)
        self.show_snack("记录已删除")

    def confirm_clear_history(self, *, scope: str | None = None) -> None:
        scope = scope or self._cache_scope()
        if scope != self._cache_scope():
            return
        def clear(_: Any = None) -> None:
            self.close_dialog()
            if scope != self._cache_scope():
                return
            self.store.history = []
            self.store.save_history()
            self.open_history_page(replace=True)
            self.show_snack("搜索记录已清空")

        self.show_dialog(
            "清空搜索记录",
            ft.Text("确定删除所有普通搜索和 AI 对话记录吗？", color=self.palette.text),
            [
                ft.TextButton("取消", on_click=lambda _: self.close_dialog()),
                ft.TextButton("清空", on_click=clear),
            ],
        )

    @feature_action("history")
    def open_history_detail(self, record: dict[str, Any], *, scope: str | None = None) -> None:
        # 历史详情根据记录类型恢复展示或 AI 上下文，不能借此跳过当前账号和额度检查。
        if scope is not None and scope != self._cache_scope():
            return
        is_ai = str(record.get("type") or "") == "ai"
        query = str(record.get("query") or "搜索详情")
        controls: list[ft.Control] = [
            self.card(
                ft.Column(
                    tight=True,
                    spacing=4,
                    controls=[
                        ft.Text(
                            "搜索内容",
                            size=11,
                            color=self.palette.subtext,
                        ),
                        ft.SelectionArea(content=ft.Text(
                            query,
                            size=18,
                            weight=ft.FontWeight.W_700,
                            color=self.palette.text,
                            selectable=False,
                        )),
                    ],
                ),
                padding=14,
            )
        ]
        if is_ai:
            messages = record.get("messages", [])
            controls.extend(
                self.build_ai_message(item)
                for item in messages
                if isinstance(item, dict)
            )
        else:
            results = record.get("results", [])
            if results:
                for result in results:
                    if not isinstance(result, dict):
                        continue
                    url = str(result.get("url") or "")
                    controls.append(
                        self.card(
                            ft.Column(
                                tight=True,
                                spacing=5,
                                controls=[
                                    ft.Row(controls=[
                                        ft.Container(expand=True, content=ft.Text(
                                            str(result.get("title") or "搜索结果"),
                                            size=14.5, weight=ft.FontWeight.W_700,
                                            color=self.palette.text)),
                                        self.favorite_button("result", dict(result)),
                                    ]),
                                    ft.SelectionArea(content=ft.Text(
                                        url,
                                        size=11,
                                        color=self.palette.accent,
                                        selectable=False,
                                    )),
                                ],
                            ),
                            padding=13,
                            on_click=lambda _, link=url: None,
                        )
                    )
                    controls[-1].url = url
            else:
                controls.append(
                    self.empty_state(
                        ft.Icons.SEARCH_OFF_ROUNDED,
                        "当时没有搜索结果",
                        "记录仍保留了搜索词",
                        expand=False,
                    )
                )
        view = ft.Container(
            expand=True,
            bgcolor=self.palette.bg,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    self.page_header(
                        "AI 搜索记录" if is_ai else "搜索记录详情",
                        back=self.go_back,
                        actions=[self.favorite_button("history", record)],
                    ),
                    ft.ListView(
                        expand=True,
                        spacing=12,
                        padding=ft.Padding(16, 6, 16, 18),
                        controls=controls,
                    ),
                ],
            ),
        )
        self.show_secondary(
            view,
            origin=ft.Alignment(-0.42, -0.10),
            kind="history_detail",
        )


async def main(page: ft.Page) -> None:
    # 创建本地存储与共享控制器，准备原生能力后挂载界面；Flet 生命周期回调负责暂停和恢复。
    try:
        ui = MobileUI(page)
    except LocalSettingsError as exc:
        async def retry(_):
            if retry_button.disabled:
                return
            retry_button.disabled = True
            page.clean()
            await main(page)

        retry_button = ft.TextButton("重新读取", on_click=retry)
        page.add(ft.SafeArea(expand=True, content=ft.Container(
            alignment=ft.Alignment.CENTER, padding=24,
            content=ft.Column(tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[ft.Text("JIMI", size=34, weight=ft.FontWeight.W_600),
                          ft.Text(str(exc), text_align=ft.TextAlign.CENTER), retry_button]))))
        return
    page.data = ui
    capture_flet_errors(ui)
    page.on_error = lambda event: ui._feedback_log.page_error(event.data) if ui.phone else None
    # 所有主题都先给出本地等待画面，再等待原生能力；账号门禁复用相同画面。
    page.add(ui.build_startup_screen())
    ui.api.route.start_probe()
    if ui.phone:
        await asyncio.to_thread(ui._feedback_log.started, ui.ui_version)
    if ui._requested_ui_version == "liquid":
        await ui.prepare_saved_ui()
    else:
        await ui.prepare_page_motion()
    ui.mount()
    if ui._requested_ui_version == "liquid" and not ui._liquid_ready:
        ui.show_snack(ui._liquid_unavailable_reason, True)


if __name__ == "__main__":
    ft.run(main)
