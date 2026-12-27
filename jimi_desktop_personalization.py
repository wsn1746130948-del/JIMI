"""Qt bindings for the account-scoped on-device recommendation journal."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sqlite3
import threading
import time
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout,
)

from jimi_interest_catalog import anime_details, public_interest_summary, text_details
from jimi_personalization import _WEIGHTS, _decayed, text_category
from jimi_personalization_sync import Journal, chat_candidates
from jimi_server_connection import server_storage_url
from jimi_update_client import atomic_json, read_json


class DesktopPersonalization(QObject):
    """A login owns one timer and one bounded worker, never shared between accounts."""

    changed = Signal()
    risk_detected = Signal()
    _synced = Signal(int, bool, object, bool, bool, object)
    _SYNC_INTERVAL_MS = 60_000
    _MAX_WAITING = 24
    _CHAT_BATCH_SIZE = 96

    def __init__(self, parent, root, server, phone, uid, token, *, is_current, chat_history):
        super().__init__(parent)
        self._root = Path(root)
        self.phone, self.uid, self._token = phone, uid, token
        self._is_current, self._chat_history = is_current, chat_history
        self._scope = hashlib.sha256(
            f"{server_storage_url(server)}\0{uid or phone}".encode("utf-8")).hexdigest()
        self._prefs = self._root / "personalization" / f"{self._scope}.json"
        server_parts = urlsplit(server)
        self._endpoint = server.rstrip("/") if (server_parts.scheme == "https" and server_parts.hostname
                         and server_parts.username is None and server_parts.path in ("", "/")
                         and not (server_parts.query or server_parts.fragment)) else ""
        data = read_json(self._prefs, {}, limit=4096)
        self._choices = ({key: value for key, value in data.items()
                         if key in {"enabled", "chat", "detail_sync"} and type(value) is bool}
                         if isinstance(data, dict) else {})
        self._lock = threading.RLock()
        self._pool = None
        self._journal = None
        self._stopped = False
        self._epoch = 0
        self._history_floor = 0
        self._chat_epoch = 0
        self._waiting = 0
        self._syncing = False
        self._pending_clear = False
        self._pending_rebuild = False
        self._check_for_pending_clear = (self._root / "personalization.sqlite3").is_file()
        self._positions = {}
        self._chat_backlog = False
        self._observed = {}
        self._short = {}
        self._function_interests = ()
        self._timer = QTimer(self)
        self._timer.setInterval(self._SYNC_INTERVAL_MS)
        self._timer.timeout.connect(self._sync_tick)
        self._synced.connect(self._sync_complete)
        self._update_timer()

    @property
    def consent(self):
        with self._lock:
            return self._choices.get("enabled")

    @property
    def pending_clear(self):
        with self._lock:
            return self._pending_clear

    @property
    def pending_rebuild(self):
        with self._lock:
            return self._pending_rebuild

    @property
    def chat_allowed(self):
        with self._lock:
            return self.consent is True and self._choices.get("chat") is True

    @property
    def detail_sync_enabled(self):
        with self._lock:
            return self.consent is True and self._choices.get("detail_sync") is True

    def enable_detail_sync(self):
        with self._lock:
            if self.consent is not True or self.detail_sync_enabled:
                return
            self._save({**self._choices, "detail_sync": True})
        self.changed.emit()

    def _save(self, choices):
        atomic_json(self._prefs, choices)
        self._choices = choices

    def set_enabled(self, enabled):
        with self._lock:
            if self.consent is enabled:
                return
            choices = {**self._choices, "enabled": enabled, "detail_sync": enabled}
            if not enabled:
                if self.consent is True:
                    self._queue_clear()
                choices.pop("chat", None)
            self._save(choices)
            if not enabled:
                self._discard()
        self._update_timer()
        self.changed.emit()

    def set_chat(self, enabled):
        with self._lock:
            if self.consent is not True or self.chat_allowed is enabled:
                return
            self._save({**self._choices, "chat": enabled})
            self._invalidate_chat()
            if not enabled and self.pending_rebuild:
                self._queue_clear()
                self._discard()
            epoch = self._epoch
        if enabled and not self.pending_clear:
            self.scan_cached_chat()
        elif not enabled:
            self._submit(lambda: self._database().stop_chat() if self._current() and self._epoch == epoch else None,
                         force=True)
        self.changed.emit()

    def clear(self):
        self._request_reset(rebuild=False)

    def rebuild(self):
        self._request_reset(rebuild=True)

    def _request_reset(self, *, rebuild):
        with self._lock:
            if not self._allowed(chat_epoch=self._chat_epoch if rebuild else None):
                return
            self._queue_clear(rebuild=rebuild)
            self._discard()
        self._update_timer()
        self.changed.emit()

    def _invalidate_chat(self):
        self._chat_epoch += 1
        self._positions.clear()
        self._chat_backlog = False

    def _discard(self):
        self._epoch += 1
        self._invalidate_chat()
        self._observed.clear()
        self._short.clear()
        self._function_interests = ()

    def function_summary(self):
        """Read the current account's public labels without database work on the Qt thread."""
        with self._lock:
            if not self._allowed():
                return public_interest_summary(())
            now = time.time()
            scores = ((key, _decayed(score, stamp / 1000, now))
                      for key, score, stamp in self._function_interests)
            ranked = sorted(((key, score) for key, score in scores if score > 0),
                            key=lambda row: (-row[1], row[0]))
            return public_interest_summary(key for key, _ in ranked)

    def _queue_clear(self, *, rebuild=False):
        # Persist the reset in the journal so a restart or a lost reply
        # cannot manufacture a replacement request with a new identifier.
        self._database().queue_reset(rebuild=rebuild)
        self._pending_clear = True
        self._pending_rebuild = rebuild

    def stop(self):
        self._timer.stop()
        with self._lock:
            self._stopped = True
            self._discard()
            if self._pool is not None:
                self._pool.shutdown(wait=False, cancel_futures=True)
                self._pool = None
        self.deleteLater()

    def _current(self):
        return not self._stopped and self._is_current()

    def _submit(self, job, *, force=False):
        """Protect the chat UI and bound lists retained by the worker."""
        with self._lock:
            if not self._current() or (not force and self._waiting >= self._MAX_WAITING):
                return False
            if self._pool is None:
                self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jimi-personalization")
            self._waiting += 1

            def run():
                try:
                    job()
                except (OSError, ValueError, RuntimeError, sqlite3.Error):
                    # Profile I/O is optional for the existing UI. The periodic
                    # sync retries unacknowledged writes using the same journal.
                    pass
                finally:
                    with self._lock:
                        self._waiting -= 1

            self._pool.submit(run)
            return True

    def _database(self):
        if self._journal is None:
            self._journal = Journal(self._root / "personalization.sqlite3", self._scope)
        return self._journal

    def _update_timer(self):
        if self.consent is True or self.pending_clear or self._check_for_pending_clear:
            if not self._timer.isActive():
                self._timer.start()
            self._sync_tick()
        else:
            self._timer.stop()

    def _sync_tick(self):
        if self._syncing or not self._current():
            return
        clearing = self.pending_clear
        checking = self._check_for_pending_clear
        online = bool(self._endpoint and self._token)
        if not checking and (not online or not (clearing or self.consent is True)):
            return
        epoch = self._epoch

        def work():
            pending = clearing
            history_floor = 0
            rebuilding = self.pending_rebuild
            rebuilt = False
            interests = None
            try:
                if not self._current() or self._epoch != epoch:
                    return
                journal = self._database()
                if checking:
                    pending = journal.pending_reset()
                    rebuilding = pending and journal.pending_rebuild()
                if online and (pending or self.consent is True):
                    journal.sync(self._endpoint, self.phone, self._token)
                    if pending:
                        pending = journal.pending_reset()
                        rebuilt = rebuilding and not pending
                history_floor = journal.history_floor()
                if not pending and self.consent is True:
                    rows = journal.labels(include_state=True)
                    interests = tuple((key, score, stamp)
                                      for key, score, stamp, status in rows if status == "active")
            finally:
                if self._current():
                    self._synced.emit(epoch, pending, history_floor, rebuilding and pending, rebuilt, interests)

        self._syncing = self._submit(work, force=True)

    def _sync_complete(self, epoch, pending, history_floor, rebuilding=False, rebuilt=False, interests=None):
        # _current 核对账号会话，_epoch 核对本地工作轮次。同步中途发生清空或撤权，
        # 即使账号未变，旧结果也不能覆盖新状态。跨设备版本冲突另由 Journal 处理。
        self._syncing = False
        if not self._current():
            return
        if epoch != self._epoch:
            self._sync_tick()
            return
        self._check_for_pending_clear = False
        changed = self.pending_clear != pending or self.pending_rebuild != rebuilding
        with self._lock:
            self._pending_clear = pending
            self._pending_rebuild = rebuilding
            if history_floor > self._history_floor:
                self._history_floor = history_floor
                self._discard()
            if interests is not None and self._allowed():
                self._function_interests = interests
        if not self.consent and not pending:
            self._timer.stop()
        if changed:
            self.changed.emit()
        if (rebuilt or self._chat_backlog) and self._allowed(chat_epoch=self._chat_epoch):
            self._chat_backlog = False
            self.scan_cached_chat()

    def _allowed(self, epoch=None, chat_epoch=None):
        return (self._current() and self.consent is True and not self.pending_clear
                and not self._check_for_pending_clear
                and (epoch is None or epoch == self._epoch)
                and (chat_epoch is None or chat_epoch == self._chat_epoch and self.chat_allowed))

    def record(self, action, content="", *, category="", reference=None, details=()):
        """Classify a recent action on the worker. No text enters the journal."""
        is_chat = action == "assistant"
        if not self._allowed(chat_epoch=self._chat_epoch if is_chat else None):
            return
        if not category and not isinstance(content, str):
            return
        bounded = content[:360] if isinstance(content, str) else ""
        if reference is None and bounded and action != "dwell":
            reference = hashlib.sha256(bounded.encode("utf-8", "replace")).digest()
        epoch, chat_epoch, at = self._epoch, self._chat_epoch if is_chat else None, time.time()
        include_details = self.detail_sync_enabled and action not in {"assistant", "message"}

        def work():
            chosen = category or text_category(bounded)
            if not chosen and not is_chat:
                return
            with self._lock:
                if not self._allowed(epoch, chat_epoch):
                    return
                if is_chat and self._database().observe_risk(
                        [{"type": "text", "msg": bounded, "created_at": int(at * 1000)}]):
                    self.risk_detected.emit()
                if not chosen:
                    return
                labels = (chosen, *(details or text_details(bounded))) if include_details else (chosen,)
                if action == "dwell":
                    self._short.update(dict.fromkeys(labels, at + 1800))
                elif points := _WEIGHTS.get(action):
                    if reference is not None:
                        marker = (chosen, action, reference)
                        if self._observed.get(marker, 0) + 86400 > at:
                            return
                        self._observed[marker] = at
                        if len(self._observed) > 256:
                            del self._observed[next(iter(self._observed))]
                    self._database().add_categories(labels, points, at=int(at * 1000))

        self._submit(work)

    def feed(self, action, row):
        kind = row.get("kind")
        if kind == "anime":
            if action in {"like", "share", "favorite"}:
                self.record(action, category="anime", reference=row.get("subject_id"), details=anime_details(row))
        elif kind in {"text", "image", "video"} and (kind != "video" or action != "dwell"):
            title, content = str(row.get("title") or "")[:120], str(row.get("text") or "")[:240]
            self.record(action, f"{title} {content}",
                        reference=row.get("id"))

    def scan_cached_chat(self):
        """Use only records already available to this login."""
        for kind, target, rows in self._chat_history():
            self.observe_chat(kind, target, rows)

    def observe_chat(self, kind, target, rows, *, confirmed=False):
        if not rows or not isinstance(rows, (list, tuple)):
            return
        epoch, chat_epoch = self._epoch, self._chat_epoch
        if not self._allowed(epoch, chat_epoch):
            return
        recipient = (kind, str(target))

        def work():
            with self._lock:
                if not self._allowed(epoch, chat_epoch):
                    return
                previous = self._positions.get(recipient)
            end = len(rows)
            start = 0
            if not confirmed and previous:
                count, last_id = previous
                if 0 < count <= end and rows[count - 1].get("id") == last_id:
                    start = count
            for offset in range(start, end, self._CHAT_BATCH_SIZE):
                # Check between bounded chunks; revoke/logout stop the scan.
                if not self._allowed(epoch, chat_epoch):
                    return
                batch = rows[offset:offset + self._CHAT_BATCH_SIZE]
                with self._lock:
                    if not self._allowed(epoch, chat_epoch):
                        return
                    journal = self._database()
                    candidates = chat_candidates(self.uid, kind, target, self.phone, batch,
                                                 after=journal.analysis_floor())
                    accepted = journal.add_chat(candidates)
                    own_messages = (item for item in batch if isinstance(item, dict)
                                    and str(item.get("sender")) == str(self.phone))
                    if journal.observe_risk(own_messages):
                        self.risk_detected.emit()
                    if not accepted:
                        self._chat_backlog = True
                        return
            if not confirmed and start != end:
                with self._lock:
                    if self._allowed(epoch, chat_epoch):
                        self._positions[recipient] = (end, rows[-1].get("id"))
                        if len(self._positions) > 128:
                            del self._positions[next(iter(self._positions))]

        if not self._submit(work):
            self._chat_backlog = True


class _Preferences(QDialog):
    def __init__(self, parent, profile, policies):
        super().__init__(parent)
        self._profile = profile
        self.setWindowTitle("增强个性化推荐")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        detail = QLabel(
            "搜索和公开内容互动可形成具体作品和类型兴趣，例如「原神」「开放世界游戏」。"
            "同意后，目录内的标签、分数和更新时间会同步到当前账号，"
            "授权管理员可以在用户详情查看这些结论。聊天分析需要单独同意。", self)
        detail.setWordWrap(True)
        layout.addWidget(detail)
        policy_link = QLabel('<a href="policy">用户协议与隐私政策</a>', self)
        policy_link.linkActivated.connect(lambda _: policies(self))
        layout.addWidget(policy_link)
        choices = QHBoxLayout()
        self._enable = QPushButton("同意", self)
        self._disable = QPushButton("不同意", self)
        choices.addWidget(self._disable)
        choices.addWidget(self._enable)
        layout.addLayout(choices)
        self._enable.clicked.connect(lambda: self._change(profile.set_enabled, True))
        self._disable.clicked.connect(lambda: self._change(profile.set_enabled, False))
        self._chat = QCheckBox("允许分析普通聊天与 AI 对话中的本人发言", self)
        self._chat.toggled.connect(lambda enabled: self._change(profile.set_chat, enabled))
        layout.addWidget(self._chat)
        self._details = QPushButton("同意同步作品与类型标签", self)
        self._details.clicked.connect(lambda: self._change(profile.enable_detail_sync))
        layout.addWidget(self._details)
        weather = QLabel("位置画像单独授权。Windows 天气只按手选城市查询，当前没有定位画像来源。", self)
        weather.setWordWrap(True)
        layout.addWidget(weather)
        self._clear = QPushButton("清除画像", self)
        self._clear.clicked.connect(self._confirm_clear)
        layout.addWidget(self._clear)
        self._rebuild = QPushButton("重建推荐画像", self)
        self._rebuild.clicked.connect(self._confirm_rebuild)
        layout.addWidget(self._rebuild)
        self._status = QLabel("", self)
        layout.addWidget(self._status)
        profile.changed.connect(self._render)
        self._render()

    def _change(self, action, *args):
        try:
            action(*args)
        except (OSError, sqlite3.Error):
            self._render()
            QMessageBox.warning(self, self.windowTitle(), "本机暂时无法保存设置，请稍后重试")

    def _render(self):
        state = self._profile.consent
        self._enable.setEnabled(state is not True)
        self._disable.setEnabled(state is not False)
        self._chat.blockSignals(True)
        self._chat.setEnabled(state is True)
        self._chat.setChecked(self._profile.chat_allowed)
        self._chat.blockSignals(False)
        self._details.setVisible(state is True and not self._profile.detail_sync_enabled)
        self._clear.setEnabled(state is True and not self._profile.pending_clear)
        self._rebuild.setVisible(self._profile.chat_allowed)
        self._rebuild.setEnabled(not self._profile.pending_clear)
        status = {None: "尚未选择", True: "已同意", False: "已关闭"}[state]
        if self._profile.pending_rebuild:
            status = "待同步后从本机已有的普通聊天重建"
        elif self._profile.pending_clear:
            status = "已暂停分析，待连接服务端同步清除"
        self._status.setText(status)

    def _confirm_clear(self):
        if QMessageBox.question(
                self, "清除画像", "清除本机与服务器的长期推荐画像？",
                buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self._change(self._profile.clear)

    def _confirm_rebuild(self):
        if QMessageBox.question(
                self, "重建推荐画像", "清除当前的推荐画像，再重新分析本机已有的普通好友和群聊记录？",
                buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self._change(self._profile.rebuild)


def show_desktop_personalization(parent, profile, policies):
    dialog = _Preferences(parent, profile, policies)
    dialog.show()
