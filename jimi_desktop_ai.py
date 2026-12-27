"""Published AI models and account-scoped question allowances for Windows."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time
from urllib.parse import urlsplit

from PySide6.QtCore import QLockFile, Qt, Signal
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
import requests

import jimi_ai
from jimi_ai_attachments import describe_attachment, validate_attachments
from jimi_desktop_account import _dialog_style
from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL, server_storage_url


_USER_AGENT = "JIMI-Refresh"
_HEX_ID = re.compile(r"[0-9a-f]{32}")
_MAX_REPLY = 256 * 1024


def _failure(message, code="AI_CONFIG_UNAVAILABLE"):
    return jimi_ai.AIError(message, code)


def _secure_config_url(server_url):
    url = str(server_url).rstrip("/")
    if url == LEGACY_SERVER_URL:
        url = DIRECT_SERVER_URL
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise _failure("AI 模型配置地址无效") from exc
    if (parsed.scheme != "https" or not parsed.hostname or port == 0 or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment
            or parsed.path not in ("", "/") or "\\" in url or any(c.isspace() for c in url)):
        raise _failure("AI 模型配置只能通过受信任的 HTTPS 服务端读取")
    return url


def _read_local(path):
    try:
        with path.open("rb") as stream:
            raw = stream.read(4097)
    except FileNotFoundError:
        return None
    if not raw or len(raw) > 4096:
        raise ValueError("Invalid local data length")
    return json.loads(raw)


def _atomic_json(path, data):
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".jimi-ai-", delete=False) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


@contextmanager
def _lock_file(path, message, timeout=0):
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)
    if not lock.tryLock(timeout):
        raise _failure(message, "PLUS_COUNTER_UNAVAILABLE")
    try:
        yield
    finally:
        lock.unlock()


def prepare_ai_attachments(paths):
    """Produce transient request descriptors after validating local documents/images."""
    return validate_attachments([describe_attachment(path) for path in paths])


class DesktopAI:
    """One client per login, with provider credentials only in memory."""

    def __init__(self, data_root, phone, server_url, *, still_current=lambda: True):
        self._phone = str(phone or "").strip()
        identity = f"{server_storage_url(str(server_url).rstrip('/'))}\n{self._phone}"
        self._scope = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        self._directory = Path(data_root) / "desktop_ai"
        self._server_url = str(server_url)
        self._current = still_current
        self._guard = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._release = None
        self._status = None
        self._status_at = 0.0
        self._device_id = None
        self._counter = None
        self._choice_path = self._directory / f"{self._scope}-model.json"

    def _check_account(self):
        if not self._phone or not self._current():
            raise _failure("账号或服务器已切换，请重新打开此页面", "AI_CONTEXT_CHANGED")

    def _device(self):
        with self._guard:
            if self._counter is not None:
                return self._device_id, self._counter
            try:
                self._directory.mkdir(parents=True, exist_ok=True)
                path = self._directory / "device.json"
                with _lock_file(path.with_suffix(".lock"), "本机 AI 状态暂时无法保存", 1000):
                    saved = _read_local(path)
                    if saved is None:
                        saved = {"id": secrets.token_hex(16), "counter_key": secrets.token_hex(32)}
                        _atomic_json(path, saved)
                    if not isinstance(saved, dict) or not _HEX_ID.fullmatch(saved.get("id", "")):
                        raise ValueError("Invalid device ID")
                    key = bytes.fromhex(saved["counter_key"])
                    if len(key) != 32:
                        raise ValueError("Invalid local counter key")
                self._counter = jimi_ai.QuestionCounter(self._directory, key, _atomic_json)
                self._device_id = saved["id"]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise _failure("本机 AI 额度记录无法读取或保存", "PLUS_COUNTER_UNAVAILABLE") from exc
            return self._device_id, self._counter

    def _exchange(self, method, path, **kwargs):
        self._check_account()
        url = _secure_config_url(self._server_url) + path
        headers = {"X-Jimi-Account": self._phone, "Accept": "application/json", "User-Agent": _USER_AGENT}
        try:
            with requests.request(method, url, headers=headers, timeout=(4, 6), stream=True,
                                  allow_redirects=False, **kwargs) as response:
                if response.status_code != 200:
                    raise _failure("暂时无法同步 AI 模型和提问额度")
                raw = bytearray()
                deadline = time.monotonic() + 8
                for chunk in response.iter_content(32768):
                    if len(raw) + len(chunk) > _MAX_REPLY or time.monotonic() > deadline:
                        raise _failure("AI 配置响应过大或已超时")
                    raw.extend(chunk)
                data = json.loads(raw)
        except (requests.RequestException, ValueError) as exc:
            raise _failure("暂时无法通过 HTTPS 同步 AI 模型和提问额度") from exc
        self._check_account()
        if not isinstance(data, dict) or data.get("status") != "success":
            raise _failure("AI 服务没有返回可用的配置或额度")
        return data

    def _remember_status(self, raw):
        try:
            status = jimi_ai.validate_plus_status(raw)
        except (ValueError, TypeError, OverflowError):
            return False
        if status["phone"] != self._phone:
            return False
        with self._guard:
            if self._status is None or self._status["server_time"] <= status["server_time"]:
                self._status = status
                self._status_at = time.monotonic()
        return True

    def refresh(self):
        with self._refresh_lock:
            self._check_account()
            device, _ = self._device()
            with self._guard:
                revision = (self._release or {}).get("revision", "")
            reply = self._exchange("GET", "/api/ai_config", params={
                "schema": "2", "plus": "1", "device_id": device, "revision": revision})
            try:
                if reply.get("configured") is False:
                    released = None
                elif reply.get("configured") is True and reply.get("updated") is True:
                    released = jimi_ai.validate_release(reply.get("config"))
                elif (reply.get("configured") is True and reply.get("updated") is False
                      and revision and reply.get("revision") == revision):
                    released = self._release
                else:
                    raise ValueError("Invalid model configuration update")
            except (ValueError, TypeError) as exc:
                raise _failure("AI 服务的模型配置不正确，请联系管理员") from exc
            with self._guard:
                self._release = released
            self._remember_status(reply.get("plus_status"))
            return self.models()

    def models(self):
        with self._guard:
            return [{**{key: profile[key] for key in ("id", "name", "provider", "model")},
                     "plus_only": bool(profile.get("plus_only")),
                     "attachments": jimi_ai.supports_attachments(profile)}
                    for profile in jimi_ai.release_profiles(self._release)]

    def _selected(self):
        try:
            record = _read_local(self._choice_path)
        except (OSError, ValueError):
            return ""
        choice = record.get("model") if isinstance(record, dict) else None
        return choice if isinstance(choice, str) else ""

    def selected_model(self):
        with self._guard:
            profile = jimi_ai.select_profile(self._release, self._selected())
            return profile["id"] if profile else ""

    def select_model(self, model_id):
        self._check_account()
        with self._guard:
            if model_id not in {item["id"] for item in self.models()}:
                raise _failure("此模型已不在服务端发布清单中")
            try:
                _atomic_json(self._choice_path, {"model": model_id})
            except (OSError, ValueError) as exc:
                raise _failure("无法保存本机的 AI 模型偏好") from exc

    def _profile(self, model_id=None):
        with self._guard:
            if model_id is not None:
                return next((profile for profile in jimi_ai.release_profiles(self._release)
                             if profile["id"] == model_id), None)
            return jimi_ai.select_profile(self._release, self._selected())

    def _status_source(self):
        with self._guard:
            status = self._status
            now = status["server_time"] + max(0, time.monotonic() - self._status_at) if status else time.time()
            return status, now

    def _quota(self, profile):
        limited = bool(profile and profile.get("plus_only"))
        status, now = self._status_source()
        paid = bool(status and jimi_ai.is_plus_active(status, now))
        result = {"limited": limited, "is_plus": paid, "remaining": None, "total": None,
                  "reset_at": None, "needs_sync": False}
        if not limited:
            return result
        limit = status.get("plus_question_limit" if paid else "free_question_limit") if status else None
        if limit is None:
            result["needs_sync"] = True
            return result
        _, counter = self._device()
        window, reset_at = jimi_ai.quota_window(status, now, plus=paid)
        observed, _ = jimi_ai.quota_window(status, status["server_time"], plus=paid)
        server_used = status.get("plus_used" if paid else "used", 0) if window == observed else 0
        device_used = status.get("plus_device_used" if paid else "device_used", 0) if window == observed else 0
        return {**result, "window_id": window, "reset_at": reset_at, "server_used": server_used,
                "server_device_used": device_used,
                **counter.snapshot(self._scope, limit, window, server_used=server_used,
                                   server_device_used=device_used)}

    def quota(self, model_id=None):
        return self._quota(self._profile(model_id))

    def _sync_usage(self, device, counter):
        status, now = self._status_source()
        report = None
        if status is not None:
            regular, _ = jimi_ai.quota_window(status, now)
            paid, _ = jimi_ai.quota_window(status, now, plus=True)
            report = {"device_id": device, "window_id": regular, "used": counter.used(self._scope, regular),
                      "plus_used": counter.used(self._scope, paid)}
        reply = self._exchange("POST", "/api/plus_sync", json={
            "phone": self._phone, "device_id": device, "plus_usage": report})
        if not self._remember_status(reply.get("plus_status")):
            raise _failure("暂时无法验证此账号的 AI 提问额度", "PLUS_STATUS_UNAVAILABLE")

    def ask(self, messages, *, system_prompt, model_id=None, attachments=None):
        # 本次提问串起账号检查、刷新模型配置、额度预约和发送。文件锁按账号隔离，
        # 防止两个桌面窗口同时针对同一份剩余额度发问；单个按钮的忙碌状态做不到这一点。
        self._check_account()
        history = [{"role": item["role"], "content": item["content"].strip()[:12000]}
                   for item in list(messages)[-40:] if isinstance(item, dict)
                   and item.get("role") in ("user", "assistant")
                   and isinstance(item.get("content"), str) and item["content"].strip()]
        if not history and attachments:
            history = [{"role": "user", "content": "请阅读并分析这些附件。"}]
        if not history or history[-1]["role"] != "user":
            raise _failure("请输入要询问小基米的内容", "AI_EMPTY_QUERY")
        payload = {"messages": [{"role": "system", "content": str(system_prompt)}, *history], "stream": False}
        device, counter = self._device()
        path = self._directory / f"{self._scope}-request.lock"
        with _lock_file(path, "另一窗口正在处理这个账号的提问，请稍后再试"):
            # Refresh the policy before dispatch rather than use a stale unrestricted release.
            self.refresh()
            profile = self._profile(model_id)
            if profile is None:
                raise _failure("当前模型未发布，请到设置中选择可用的 AI 模型")
            if profile.get("plus_only") or attachments:
                self._sync_usage(device, counter)
            quota = self._quota(profile)
            if quota["needs_sync"]:
                raise _failure("请先同步 AI 提问额度，或联系管理员", "PLUS_STATUS_UNAVAILABLE")
            status, now = self._status_source()
            reservation = None
            try:
                if quota["limited"]:
                    reservation = counter.reserve(self._scope, quota["total"], quota["window_id"],
                                                  server_used=quota["server_used"],
                                                  server_device_used=quota["server_device_used"])
                self._check_account()
                response = jimi_ai.request_completion(
                    profile, payload, user_agent=_USER_AGENT, attachments=attachments,
                    plus_status=status, now=now, cancelled=lambda: not self._current())
                answer = response["choices"][0]["message"]["content"]
                if not isinstance(answer, str) or not answer.strip():
                    raise _failure("AI 没有返回有效的回答", "AI_INVALID_RESPONSE")
                self._check_account()
                if reservation is not None:
                    counter.commit(reservation)
            except (KeyError, TypeError, ValueError, IndexError) as exc:
                raise _failure("AI 服务没有返回可用的回答", "AI_INVALID_RESPONSE") from exc
            finally:
                if reservation is not None:
                    counter.release(reservation)
            pending = False
            if reservation is not None:
                try:
                    self._sync_usage(device, counter)
                except jimi_ai.AIError:
                    pending = True  # The durable count is uploaded before the next limited request.
            return {"answer": answer.strip(), "model": response.get("model", profile["model"]),
                    "sources": response.get("jimi_sources", []), "search_status": response.get("jimi_search_status"),
                    "quota": self._quota(profile), "usage_sync_pending": pending}


class _ModelPreferences(QDialog):
    loaded = Signal(object, object)

    def __init__(self, parent, ai):
        super().__init__(parent)
        self.ai = ai
        self.setObjectName("jimiAccountDialog")
        self.setWindowTitle("AI 模型")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setStyleSheet(_dialog_style(parent))
        self.resize(470, 230)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 19, 23, 18)
        title = QLabel("AI 模型")
        title.setObjectName("accountTitle")
        layout.addWidget(title)
        subtitle = QLabel("选择基米思考使用的模型")
        subtitle.setObjectName("accountSubtitle")
        layout.addWidget(subtitle)
        self.choice = QComboBox()
        layout.addWidget(self.choice)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.notice, 1)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.reload = QPushButton("刷新清单")
        self.reload.clicked.connect(self.refresh)
        actions.addWidget(self.reload)
        actions.addStretch()
        close = QPushButton("取消")
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        self.save = QPushButton("保存")
        self.save.setProperty("role", "primary")
        self.save.clicked.connect(self.save_choice)
        actions.addWidget(self.save)
        self.loaded.connect(self.render, Qt.ConnectionType.QueuedConnection)
        self.choice.currentIndexChanged.connect(self.update_detail)

    def refresh(self):
        self.save.setEnabled(False)
        self.reload.setEnabled(False)
        self.notice.setText("正在获取模型清单…")

        def work():
            try:
                models = self.ai.refresh()
                result = (models, "")
            except jimi_ai.AIError as exc:
                result = ([], str(exc))
            try:
                self.loaded.emit(*result)
            except RuntimeError:
                pass

        threading.Thread(target=work, daemon=True).start()

    def render(self, models, error):
        self.choice.blockSignals(True)
        self.choice.clear()
        for item in models:
            label = item["name"] + (" · Plus" if item["plus_only"] else "")
            self.choice.addItem(label, item["id"])
        index = self.choice.findData(self.ai.selected_model())
        if index >= 0:
            self.choice.setCurrentIndex(index)
        self.choice.blockSignals(False)
        self.reload.setEnabled(True)
        self.save.setEnabled(bool(models))
        if models:
            self.update_detail()
        else:
            self.notice.setText(error or "服务端尚未发布可用的 AI 模型")

    def update_detail(self):
        model = self.choice.currentData()
        try:
            quota = self.ai.quota(model)
        except jimi_ai.AIError as exc:
            self.notice.setText(str(exc))
            return
        if not quota["limited"]:
            self.notice.setText("")
        elif quota["needs_sync"]:
            self.notice.setText("提问额度尚未同步")
        else:
            name = "Plus 提问额度" if quota["is_plus"] else "体验提问额度"
            self.notice.setText(f"{name} {quota['remaining']} / {quota['total']}")

    def save_choice(self):
        try:
            self.ai.select_model(self.choice.currentData())
        except jimi_ai.AIError as exc:
            self.notice.setText(str(exc))
        else:
            self.accept()


def show_desktop_ai_preferences(parent, ai):
    existing = parent.findChild(_ModelPreferences)
    if existing is not None and existing.ai is ai:
        existing.raise_()
        existing.activateWindow()
        return existing
    dialog = _ModelPreferences(parent, ai)
    dialog.open()
    dialog.refresh()
    return dialog
