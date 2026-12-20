"""Windows Oxygen feed and Bangumi catalogue using the shared service contract."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from functools import partial
import hashlib
from io import BytesIO
from pathlib import Path
import re
import time
from urllib.parse import urlsplit
import uuid

from PIL import Image
from PySide6.QtCore import QEvent, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QSizePolicy, QTextEdit, QVBoxLayout, QWidget,
)
import requests

from jimi_animeko import browse_recommended_anime, cover_url, episodes, load_thumbnail, search_subjects, subject_metadata
from jimi_chat_media_server import MAX_ATTACHMENT_BYTES
from jimi_server_connection import server_storage_url
from jimi_update_client import atomic_json, read_json


_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="jimi-oxygen")
_POST_ID = re.compile(r"[1-9][0-9]{0,18}")
_PREVIEW_LIMIT = 8 * 1024 * 1024
_MAX_ROWS = 120
_MAX_FAVORITES = 256
_ROUTES = {"image": ("选择图片", "图片 (*.jpg *.jpeg *.png *.webp *.gif)"),
           "video": ("选择视频", "视频 (*.mp4 *.webm *.mov *.mkv)")}
_LABELS = {"text": "帖子", "image": "图片", "video": "视频", "anime": "番剧"}


class OxygenError(ValueError):
    def __init__(self, message, code=""):
        super().__init__(message)
        self.code = code


def _identifier(value):
    return value if type(value) is int and 0 < value <= 2147483647 else None


def _post_identifier(value):
    if isinstance(value, (int, str)) and _POST_ID.fullmatch(str(value)):
        return str(value)
    return ""


def _label(text="", parent=None):
    label = QLabel(text, parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _heading(text, parent, *, large=False):
    label = _label(text, parent)
    font = label.font()
    font.setPointSize(22 if large else 14)
    font.setBold(True)
    label.setFont(font)
    return label


def _theme(widget, dark, accent):
    background, panel, ink, line, hover = (
        ("#182336", "#202d43", "#eff3fc", "#394c69", "#304462") if dark
        else ("#eff5fc", "#ffffff", "#263351", "#d8e3f4", "#e3edfb")
    )
    accent = accent if isinstance(accent, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", accent) else "#4778cc"
    widget.setObjectName("oxygenSurface")
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    widget.setStyleSheet(f"""
        #oxygenSurface {{ background: {background}; border-radius: 20px; }}
        QLabel {{ color: {ink}; background: transparent; }}
        QListWidget, QLineEdit, QTextEdit, QComboBox {{
            color: {ink}; background: {panel}; border: 1px solid {line};
            padding: 8px; border-radius: 13px; selection-color: {ink};
            selection-background-color: {hover};
        }}
        QListWidget::item {{ padding: 9px; border-radius: 8px; }}
        QListWidget::item:selected {{ background: {hover}; color: {ink}; }}
        QPushButton {{
            color: {ink}; background: {panel}; border: 1px solid {line};
            border-radius: 12px; padding: 8px 15px;
        }}
        QPushButton:hover, QLineEdit:focus {{ border-color: {accent}; }}
        QPushButton:disabled {{ color: {line}; }}
        #feedTabs {{ background: {hover}; border-radius: 15px; }}
        #feedTabs QPushButton {{ background: transparent; border: 0; padding: 7px 13px; border-radius: 11px; font-size: 14px; }}
        #feedTabs QPushButton:checked {{ background: {ink}; font-weight: 700; color: {panel}; }}
        #feedTabs QPushButton:focus {{ border: 1px solid {accent}; }}
        #feedPublish {{ background: {ink}; color: {panel}; border: 0; font-weight: 600; padding: 7px 14px; }}
        #feedStage {{ background: {panel}; border: 1px solid {line}; border-radius: 19px; }}
        #feedArtwork {{ background: {background}; border-radius: 12px; }}
        #feedArtist, #feedStatus {{ color: {"#acbad0" if dark else "#52627a"}; }}
        #feedBody {{ font-size: 15px; }}
        #feedTitle {{ font-size: 24px; font-weight: 700; }}
        #feedAction {{ padding: 5px 10px; border-radius: 9px; }}
        #feedPrevious, #feedNext {{ padding: 2px; font-size: 19px; border-radius: 10px; }}
        #feedStage QPushButton:focus, #feedPrevious:focus, #feedNext:focus {{ border-color: {accent}; }}
        QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{
            background: transparent;
        }}
    """)


def _http_data(response):
    try:
        data = response.json()
    except ValueError as exc:
        raise OxygenError(f"Oxygen 暂时无法连接（HTTP {response.status_code}）") from exc
    if not isinstance(data, dict):
        raise OxygenError("服务端返回的数据无效")
    if response.status_code != 200 or data.get("status") != "success":
        code = str(data.get("code") or "")
        message = "登录凭据已过期，请重新登录" if code == "OXYGEN_AUTH_REQUIRED" else data.get("msg")
        raise OxygenError(str(message or "Oxygen 服务暂时不可用")[:300], code)
    return data


def _clean_anime(row):
    if not isinstance(row, dict) or not _identifier(row.get("subject_id")):
        return None
    result = {"kind": "anime", "subject_id": row["subject_id"],
              "title": str(row.get("title") or "番剧")[:200], "text": str(row.get("text") or "")[:700],
              "cover_url": cover_url(row.get("cover_url"))}
    if episode := _identifier(row.get("episode_id")):
        result["episode_id"] = episode
    for key in ("air_date", "score", "collection_count"):
        value = row.get(key)
        if isinstance(value, str):
            result[key] = value[:40]
        elif type(value) in (int, float):
            result[key] = value
    return result


def _preview(base, post):
    with requests.get(base + f"/api/oxygen/media/{post}?preview=1", timeout=(5, 12),
                      stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            return b""
        deadline = time.monotonic() + 15
        raw = bytearray()
        for chunk in response.iter_content(64 * 1024):
            raw.extend(chunk)
            if len(raw) > _PREVIEW_LIMIT:
                raise OxygenError("预览图片过大")
            if time.monotonic() > deadline:
                raise OxygenError("读取图片超时")
        return bytes(raw)


def _small_image(raw):
    if not raw:
        return QImage()
    with Image.open(BytesIO(raw), formats=("JPEG", "WEBP", "PNG", "GIF")) as image:
        if image.width * image.height > 16_000_000:
            raise OxygenError("图片像素过大")
        image.thumbnail((960, 640), Image.Resampling.LANCZOS)
        rgba = image.convert("RGBA")
        width, height = rgba.size
        return QImage(rgba.tobytes(), width, height, width * 4, QImage.Format.Format_RGBA8888).copy()


class _FeedArtwork(QLabel):
    """Scale the original preview to the available stage, preserving its proportions."""

    _art = None

    def paintEvent(self, event):
        super().paintEvent(event)
        image = self._art
        if image is None or image.isNull():
            return
        target = QRectF(image.rect())
        target.setSize(target.size().scaled(QRectF(self.contentsRect()).size(), Qt.AspectRatioMode.KeepAspectRatio))
        target.moveCenter(QRectF(self.contentsRect()).center())
        painter = QPainter(self)
        bounds = QPainterPath()
        bounds.addRoundedRect(QRectF(self.contentsRect()), 12, 12)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setClipPath(bounds)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(target, image, QRectF(image.rect()))

    def set_artwork(self, pixmap=None, text=""):
        self._art = pixmap
        self.setText(text)
        self.update()


class DesktopOxygenFeed(QWidget):
    """Own the feed state per desktop login. No network runs until activation."""

    _delivery = Signal(object, object, object, object)

    def __init__(self, parent, phone, request, *, open_anime=None, share=None, enabled=None,
                 token="", base_url="", data_root=None, on_interest=None):
        super().__init__(parent)
        self._phone = phone
        self._request = request
        self._token = str(token or "")
        base_url = base_url.rstrip("/")
        parsed = urlsplit(base_url)
        self._base = (base_url if parsed.scheme in ("http", "https") and parsed.hostname
                      and parsed.username is None and not (parsed.path or parsed.query or parsed.fragment) else "")
        self._open_anime = open_anime
        self._share = share
        self._on_interest = on_interest
        self._enabled = enabled or (lambda _: True)
        self._active = False
        self._loaded = False
        self._generation = 0
        self._selection_generation = 0
        self._fetch_pending = False
        self._fetch_job = None
        self._busy_post = None
        self._server_cursor = None
        self._catalog_cursor = {"recent": 0, "ranked": 0}
        self._rows = {}
        self._selected = None
        self._has_more = False
        self._advance_on_delivery = False
        self._skip_pages = 0
        self._wheel_total = 0
        self._wheel_completed = False
        self._wheel_time = 0.0
        self._jobs = set()
        self._preview_job = None
        self._shared_job = None
        self._publish_dialog = None
        self._favorites = {}
        self._favorites_path = None
        if data_root is not None and phone:
            scope = hashlib.sha256((server_storage_url(self._base) + "\0" + phone).encode()).hexdigest()
            self._favorites_path = Path(data_root) / "desktop-oxygen" / f"{scope}.json"
            self._load_local_favorites()
        self._delivery.connect(self._finish_work, Qt.ConnectionType.QueuedConnection)
        self._build()
        self.set_theme()

    def set_theme(self, dark=False, accent=None):
        _theme(self, dark, accent)

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(9)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._header = QGridLayout()
        self._header.setHorizontalSpacing(6)
        self._header.setVerticalSpacing(9)
        self._wide_header = None
        tabs = QFrame(self)
        tabs.setObjectName("feedTabs")
        strip = QHBoxLayout(tabs)
        strip.setContentsMargins(3, 3, 3, 3)
        strip.setSpacing(1)
        self._mode = QButtonGroup(tabs)
        for label, key in (("首页", "feed"), ("番剧", "anime"), ("收藏", "saved")):
            button = QPushButton(label, tabs)
            button.setProperty("feedMode", key)
            button.setAccessibleName(label)
            button.setCheckable(True)
            self._mode.addButton(button)
            button.setChecked(key == "feed")
            strip.addWidget(button)
        self._mode.buttonToggled.connect(lambda _, checked: self._reset() if checked else None)
        self._header.addWidget(tabs, 0, 0)
        self._header.setColumnStretch(1, 1)
        self._refresh = QPushButton("刷新", self)
        self._refresh.clicked.connect(self._reset)
        self._header.addWidget(self._refresh, 0, 2)
        self._compose = QPushButton("发布", self)
        self._compose.setObjectName("feedPublish")
        self._compose.clicked.connect(self._open_publish)
        self._header.addWidget(self._compose, 0, 3)
        layout.addLayout(self._header)

        self._query = QLineEdit(self)
        self._query.setMaxLength(100)
        self._query.setClearButtonEnabled(True)
        self._query.setPlaceholderText("搜索帖子、作者或番剧")
        self._query.setMinimumHeight(38)
        self._search_timer = QTimer(self)
        self._search_timer.setInterval(450)
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self._reset)
        self._query.textChanged.connect(lambda _: self._search_timer.start())
        self._query.returnPressed.connect(self._reset)
        self._layout_header()

        self._detail = QFrame(self)
        self._detail.setObjectName("feedStage")
        detail_layout = QVBoxLayout(self._detail)
        detail_layout.setContentsMargins(18, 15, 18, 14)
        detail_layout.setSpacing(7)
        self._title = _heading("", self._detail)
        self._title.setObjectName("feedTitle")
        self._byline = _label("", self._detail)
        self._byline.setObjectName("feedArtist")
        self._image = _FeedArtwork(self._detail)
        self._image.setObjectName("feedArtwork")
        self._image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image.setMinimumHeight(36)
        self._image.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self._body = _label("", self._detail)
        self._body.setObjectName("feedBody")
        self._body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        detail_layout.addWidget(self._byline)
        detail_layout.addWidget(self._image, 3)
        self._text_top = QWidget(self._detail)
        self._text_bottom = QWidget(self._detail)
        detail_layout.addWidget(self._text_top, 1)
        copy = QWidget(self._detail)
        copy.setMaximumWidth(580)
        copy_layout = QVBoxLayout(copy)
        copy_layout.setContentsMargins(0, 0, 0, 0)
        copy_layout.setSpacing(6)
        copy_layout.addWidget(self._title)
        copy_layout.addWidget(self._body)
        self._reading_column = QHBoxLayout()
        self._reading_column.setSpacing(0)
        self._reading_column.addStretch(1)
        self._reading_column.addWidget(copy, 1000)
        self._reading_column.addStretch(1)
        detail_layout.addLayout(self._reading_column)
        self._expand = QPushButton("展开全文", self._detail)
        self._expand.setObjectName("feedAction")
        self._expand.clicked.connect(self._read_text)
        copy_layout.addWidget(self._expand, 0, Qt.AlignmentFlag.AlignLeft)
        detail_layout.addWidget(self._text_bottom, 1)
        self._actions = QGridLayout()
        self._actions.setHorizontalSpacing(5)
        self._actions.setVerticalSpacing(3)
        self._actions.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self._action_columns = 0
        self._open_button = QPushButton("观看", self._detail)
        self._open_button.clicked.connect(self._open_selected)
        self._episodes_button = QPushButton("选集", self._detail)
        self._episodes_button.clicked.connect(self._select_episodes)
        self._like_button = QPushButton("点赞", self._detail)
        self._like_button.clicked.connect(partial(self._react, "like"))
        self._favorite_button = QPushButton("收藏", self._detail)
        self._favorite_button.clicked.connect(partial(self._react, "favorite"))
        self._share_button = QPushButton("分享", self._detail)
        self._share_button.clicked.connect(self._share_selected)
        self._action_buttons = (self._open_button, self._episodes_button, self._like_button,
                                self._favorite_button, self._share_button)
        for button in self._action_buttons:
            button.setObjectName("feedAction")
        detail_layout.addLayout(self._actions)
        layout.addWidget(self._detail, 1)

        footer = QHBoxLayout()
        self._status = _label("", self)
        self._status.setObjectName("feedStatus")
        self._status.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        footer.addWidget(self._status, 1)
        self._previous = QPushButton("↑", self)
        self._next = QPushButton("↓", self)
        for button, step, name in ((self._previous, -1, "上一条"), (self._next, 1, "下一条")):
            button.setObjectName("feedPrevious" if step < 0 else "feedNext")
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setFixedSize(34, 30)
            button.clicked.connect(partial(self._step, step))
            footer.addWidget(button)
        layout.addLayout(footer)
        self._empty = _heading("", self)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.insertWidget(layout.indexOf(self._detail), self._empty, 1)
        self._show_empty("正在加载…")
        # Scope navigation to the feed surface. Dialogs and the search editor own their input.
        for widget in [self, self._detail, *self._detail.findChildren(QWidget), *self._mode.buttons(),
                       self._refresh, self._compose, self._previous, self._next]:
            widget.installEventFilter(self)

    def _menu_mode(self):
        return self._mode.checkedButton().property("feedMode")

    def _show_empty(self, message):
        self._empty.setText(message)
        self._empty.show()
        self._detail.hide()
        self._update_paging()

    def _update_paging(self):
        keys = list(self._rows)
        index = keys.index(self._selected) if self._selected in self._rows else -1
        self._previous.setEnabled(index > 0)
        self._next.setEnabled(index + 1 < len(keys) or self._has_more)

    def _step(self, direction, *_):
        # 预取和翻页要分开。临近结尾可以先取下一批，但只有用户已经翻过末尾时
        # 才记录 _advance_on_delivery，否则网络响应一到就会抢走正在读的帖子。
        if not self._active:
            return
        keys = list(self._rows)
        index = keys.index(self._selected) if self._selected in self._rows else -1
        target = index + direction
        self._advance_on_delivery = False
        if 0 <= target < len(keys):
            self._select(keys[target])
            if direction > 0 and len(keys) - target <= 3 and self._has_more:
                self._fetch()
        elif direction > 0 and self._has_more:
            self._advance_on_delivery = True
            self._skip_pages = 2
            self._fetch()

    def eventFilter(self, watched, event):
        kind = event.type()
        # 先让输入框、菜单和模态窗口有机会处理方向键与滚轮，再决定是否切帖。
        # 页面可能仍挂在主窗口下，隐藏状态也必须停止消费其他页面的事件。
        if kind not in (QEvent.Type.KeyPress, QEvent.Type.Wheel) or not self._active or not self.isVisible():
            return False
        if QApplication.activeModalWidget() or QApplication.activePopupWidget() or event.modifiers():
            return False
        if kind == QEvent.Type.KeyPress:
            if event.key() not in (Qt.Key.Key_Up, Qt.Key.Key_Down) or self._query.hasFocus():
                return False
            if not event.isAutoRepeat():
                self._step(-1 if event.key() == Qt.Key.Key_Up else 1)
        else:
            if (event.buttons() or not self._detail.isVisible()
                    or not self._detail.rect().contains(self._detail.mapFromGlobal(event.globalPosition().toPoint()))):
                return False
            phase = event.phase()
            now = time.monotonic()
            if phase == Qt.ScrollPhase.ScrollBegin or now - self._wheel_time > 0.25:
                self._wheel_total = 0
                self._wheel_completed = False
            self._wheel_time = now
            pixel = event.pixelDelta()
            distance = pixel if not pixel.isNull() else event.angleDelta()
            if abs(distance.x()) > abs(distance.y()):
                return False
            if phase == Qt.ScrollPhase.ScrollEnd:
                self._wheel_total = 0
                self._wheel_completed = False
            elif not self._wheel_completed and phase != Qt.ScrollPhase.ScrollMomentum:
                delta = distance.y()
                if delta * self._wheel_total < 0:
                    self._wheel_total = 0
                self._wheel_total += delta
                if abs(self._wheel_total) >= (48 if not pixel.isNull() else 120):
                    self._step(1 if self._wheel_total < 0 else -1)
                    self._wheel_total = 0
                    # Trackpad momentum belongs to the same gesture; a precise mouse notch stands alone.
                    self._wheel_completed = not pixel.isNull() or phase != Qt.ScrollPhase.NoScrollPhase
        event.accept()
        return True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_action_buttons"):
            self._layout_header()
            self._layout_actions()

    def _layout_header(self):
        wide = self.width() >= 640
        if wide != self._wide_header:
            self._wide_header = wide
            for button in self._mode.buttons():
                button.setMinimumWidth(80 if wide else 48)
            if wide:
                self._header.addWidget(self._query, 0, 1)
            else:
                self._header.addWidget(self._query, 1, 0, 1, 4)

    def _layout_actions(self, *, force=False):
        columns = 3 if self.width() < 460 else len(self._action_buttons)
        if force or columns != self._action_columns:
            self._action_columns = columns
            visible = (button for button in self._action_buttons if not button.isHidden())
            for index, button in enumerate(visible):
                self._actions.addWidget(button, index // columns, index % columns)

    def _read_text(self):
        _, row = self._current()
        if row is None:
            return
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setWindowTitle(str(row.get("title") or "帖子全文")[:100])
        layout = QVBoxLayout(dialog)
        body = QTextEdit(dialog)
        body.setReadOnly(True)
        body.setPlainText(str(row.get("text") or ""))
        layout.addWidget(body)
        dialog.resize(480, 360)
        dialog.show()

    def activate(self):
        entering = not self._active
        self._active = True
        self._compose.setVisible(self._enabled("oxygen_publish"))
        for button in self._mode.buttons():
            flag = {"feed": "oxygen_feed", "anime": "oxygen_anime", "saved": "oxygen_favorites"}[button.property("feedMode")]
            button.setVisible(self._enabled(flag))
        first = next((button for button in self._mode.buttons() if not button.isHidden()), None)
        if first is None:
            self._generation += 1
            self._selection_generation += 1
            self._rows.clear()
            self._selected = None
            self._loaded = self._fetch_pending = self._has_more = False
            self._query.hide()
            self._refresh.hide()
            self._status.clear()
            self._show_empty("当前没有可浏览的内容")
            return
        self._refresh.show()
        if self._mode.checkedButton().isHidden():
            first.setChecked(True)
        if entering:
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        self._update_query()
        if not self._loaded and not self._fetch_pending:
            self._reset()
        elif entering and self._selected is not None and self._image.isVisible() and self._image._art is None:
            self._select(self._selected)

    def deactivate(self):
        self._active = False
        self._advance_on_delivery = False
        self._wheel_completed = False
        self._wheel_total = 0
        self._search_timer.stop()
        if self._preview_job is not None:
            self._preview_job.cancel()
        if self._shared_job is not None:
            self._shared_job.cancel()
            self._shared_job = None

    def _submit(self, work, handler):
        future = _POOL.submit(work)
        self._jobs.add(future)

        def completed(result):
            try:
                value, error = result.result(), None
            except Exception as exc:
                value, error = None, exc
            try:
                self._delivery.emit(result, handler, value, error)
            except RuntimeError:
                pass  # The account window owning the signal was destroyed.

        future.add_done_callback(completed)
        return future

    def _finish_work(self, future, handler, value, error):
        self._jobs.discard(future)
        if not future.cancelled():
            handler(value, error)

    def _api(self, method, path, **kwargs):
        headers = {"X-JIMI-Oxygen-Token": self._token} if self._token else {}
        return _http_data(self._request(method, "/api/oxygen/" + path, headers=headers, **kwargs))

    def _load_local_favorites(self):
        rows = read_json(self._favorites_path, default=[], limit=512 * 1024)
        if isinstance(rows, list):
            for raw in rows[:_MAX_FAVORITES]:
                if item := _clean_anime(raw):
                    self._favorites[item["subject_id"]] = item

    def _reset(self, *_):
        if not self._active:
            return
        self._search_timer.stop()
        if self._fetch_job is not None:
            self._fetch_job.cancel()
        self._generation += 1
        self._loaded = self._fetch_pending = False
        self._server_cursor = None
        self._catalog_cursor = {"recent": 0, "ranked": 0}
        self._rows.clear()
        self._selected = None
        self._has_more = self._advance_on_delivery = False
        self._selection_generation += 1
        if self._preview_job is not None:
            self._preview_job.cancel()
        self._image.set_artwork()
        self._show_empty("正在加载…")
        self._status.clear()
        self._update_query()
        self._fetch()

    def _update_query(self):
        mode = self._menu_mode()
        self._query.setReadOnly(mode == "saved")
        self._query.setVisible(mode == "anime" or (mode == "feed" and self._enabled("oxygen_feed_search")))

    def _fetch(self, *_):
        if not self._active or self._fetch_pending:
            return
        self._fetch_pending = True
        if self._advance_on_delivery:
            self._status.setText("正在加载下一条…")
        mode = self._menu_mode()
        query = (self._query.text().strip() if mode == "anime"
                 or (mode == "feed" and self._enabled("oxygen_feed_search")) else "")
        serial = self._generation
        initial = not self._loaded
        server_cursor = self._server_cursor
        previous_sources = self._catalog_cursor.copy()
        sources = previous_sources.copy()
        anime = self._enabled("oxygen_anime")
        can_feed = self._enabled("oxygen_feed")
        can_saved = self._enabled("oxygen_favorites")
        local_saved = tuple(self._favorites.values())

        def work():
            rows, notes = [], []
            next_cursor = None
            if mode in ("feed", "saved") and (initial or server_cursor) and (can_saved if mode == "saved" else can_feed):
                params = {"phone": self._phone, "limit": 10}
                if server_cursor:
                    params["cursor"] = server_cursor
                if mode == "saved":
                    params["saved"] = "1"
                elif query:
                    params["q"] = query
                else:
                    params.update(ranked="1", anime_mode="local")
                try:
                    data = self._api("GET", "feed", params=params)
                    items = data.get("items")
                    if isinstance(items, list):
                        rows.extend(item for item in items[:10] if isinstance(item, dict))
                    next_cursor = data.get("next_cursor")
                except (requests.RequestException, RuntimeError, ValueError) as exc:
                    next_cursor = server_cursor
                    notes.append(str(exc) if isinstance(exc, OxygenError) else "帖子暂时无法读取")
            if mode == "saved" and initial and anime and can_saved:
                rows.extend(local_saved)
            elif anime and ((mode == "anime") or (mode == "feed" and can_feed)):
                try:
                    if query and initial:
                        rows.extend(search_subjects(query))
                    elif not query and (mode == "anime" or len(rows) < 5):
                        group = min((key for key, cursor in sources.items() if cursor is not None),
                                    key=sources.__getitem__, default=None)
                        if group is not None:
                            found, sources[group] = browse_recommended_anime(group, sources[group])
                            rows.extend(found)
                except (OSError, ValueError):
                    notes.append("番剧目录暂时无法读取")
            return rows, next_cursor, sources, notes

        def done(result, error):
            if self._generation != serial:
                return
            self._fetch_pending = False
            advance = self._advance_on_delivery
            self._advance_on_delivery = False
            if error:
                if not self._rows:
                    self._show_empty("暂时无法加载，请刷新重试")
                else:
                    self._status.setText("暂时无法加载下一条，请重试")
                return
            rows, self._server_cursor, self._catalog_cursor, notes = result
            self._loaded = True
            first_added = None
            for row in rows:
                added = self._append(row)
                if first_added is None and added is not None:
                    first_added = added
            catalog_more = (anime and (mode == "anime" or mode == "feed" and can_feed) and not query and
                            any(value is not None for value in self._catalog_cursor.values()))
            self._has_more = bool(self._server_cursor or catalog_more)
            if not self._rows:
                empty = "还没有收藏" if mode == "saved" else "没有找到相关内容" if query else "暂时没有内容"
                self._show_empty(" · ".join(notes) or empty)
                return
            if first_added and (self._selected is None or advance):
                self._select(first_added)
            self._update_paging()
            self._status.setText(" · ".join(notes))
            if (self._active and advance and first_added is None and self._has_more and self._skip_pages > 0
                    and (server_cursor != self._server_cursor or previous_sources != self._catalog_cursor)):
                self._advance_on_delivery = True
                self._skip_pages -= 1
                self._fetch()

        self._fetch_job = self._submit(work, done)

    def _append(self, raw):
        pid = _post_identifier(raw.get("id"))
        if raw.get("kind") == "anime" or raw.get("subject_id") and not pid:
            anime = _clean_anime(raw)
            if not anime or not self._enabled("oxygen_anime"):
                return
            row = {**raw, **anime} if pid else anime
            key = f"anime:{anime['subject_id']}"
        elif pid and raw.get("kind") in _LABELS:
            row = dict(raw)
            key = f"post:{pid}"
        else:
            return
        if key in self._rows:
            return
        # Bound the sliding window without stopping pagination when it fills up.
        limit = _MAX_FAVORITES + 10 if self._menu_mode() == "saved" else _MAX_ROWS
        if len(self._rows) >= limit:
            oldest = next(item for item in self._rows if item != self._selected)
            del self._rows[oldest]
        self._rows[key] = row
        return key

    def open_shared(self, post_id):
        post = _post_identifier(post_id)
        if not post or not self._enabled("oxygen_feed"):
            return False
        if not self._active:
            self.activate()
        if self._shared_job is not None:
            self._shared_job.cancel()
        self._status.setText("正在读取分享的帖子…")
        serial = self._generation

        def done(result, error):
            if not self._active or self._shared_job is not job or serial != self._generation:
                return
            self._shared_job = None
            if error:
                self._status.setText(str(error) if isinstance(error, OxygenError) else "分享的帖子暂时无法查看")
                return
            row = result.get("post")
            if not isinstance(row, dict) or _post_identifier(row.get("id")) != post:
                self._status.setText("分享的帖子暂时无法查看")
                return
            self._append(row)
            key = f"anime:{row['subject_id']}" if row.get("kind") == "anime" and _identifier(row.get("subject_id")) else f"post:{post}"
            if key in self._rows:
                self._advance_on_delivery = False
                self._select(key)
                self._status.clear()
                return
            self._status.setText("分享的帖子暂时无法查看")

        job = self._submit(lambda: self._api("GET", f"posts/{post}", params={"phone": self._phone}), done)
        self._shared_job = job
        return True

    def _current(self):
        return self._selected, self._rows.get(self._selected)

    def _select(self, key):
        # 取消 Future 不能终止已经开始的图片下载。每次选择都更新代次，哪怕
        # 用户从 A 切到 B 又返回 A，也能把第一次 A 的迟到预览与当前预览区分开。
        changed = self._selected != key
        self._selected = key
        _, row = self._current()
        self._selection_generation += 1
        marker = self._selection_generation
        if self._preview_job is not None:
            self._preview_job.cancel()
            self._preview_job = None
        if row is None:
            return
        self._empty.hide()
        self._detail.show()
        self._update_paging()
        kind, post, subject = row["kind"], _post_identifier(row.get("id")), _identifier(row.get("subject_id"))
        if changed and self._active and self._on_interest and kind in {"text", "image"}:
            self._on_interest("dwell", row)
        text = str(row.get("text") or "").strip()
        title = str(row.get("title") or "").strip()
        if not title and kind == "text" and len(text) <= 64 and len(text.splitlines()) <= 2:
            title, text = text, ""
        single_line = " ".join(text.split())
        abbreviated = len(single_line) > 110 or len(text.splitlines()) > 3
        self._title.setText(title[:64] + ("…" if len(title) > 64 else ""))
        self._title.setVisible(bool(title))
        self._body.setText(single_line[:110] + "…" if abbreviated else text)
        self._body.setVisible(bool(text))
        self._expand.setVisible(abbreviated)
        byline = str(row.get("author_name") or ("Bangumi" if subject else "JIMI"))[:100]
        self._byline.setText(f"{byline}   ·   {_LABELS[kind]}")
        media = bool(subject or self._base and post and kind in ("image", "video"))
        self._image.set_artwork(text="正在加载预览…" if media else "")
        self._image.setVisible(media)
        self._text_top.setVisible(not media)
        self._text_bottom.setVisible(not media)
        self._reading_column.setStretch(0, 0 if media else 1)
        self._open_button.setText("看图" if kind == "image" else "观看")
        self._open_button.setVisible(bool(subject and self._open_anime or post and self._base and kind in ("video", "image")))
        self._episodes_button.setVisible(bool(subject and self._open_anime))
        self._like_button.setVisible(bool(post and self._enabled("oxygen_likes")))
        self._like_button.setText(f"{'取消点赞' if row.get('liked') else '点赞'} · {row.get('like_count', 0)}")
        favorite = bool(row.get("favorited")) if post else subject in self._favorites
        self._favorite_button.setVisible(bool(self._enabled("oxygen_favorites") and (post or subject and self._favorites_path)))
        self._favorite_button.setText("取消收藏" if favorite else "收藏")
        self._share_button.setVisible(bool(self._share and self._enabled("oxygen_share")))
        self._layout_actions(force=True)
        if not self._active or not media:
            return

        def work():
            if subject:
                address = row.get("cover_url") or subject_metadata(subject).get("cover_url", "")
                raw = load_thumbnail(subject, address)
                if isinstance(raw, str):
                    with Path(raw).open("rb") as image:
                        raw = image.read(_PREVIEW_LIMIT + 1)
            else:
                raw = _preview(self._base, post)
            return _small_image(raw) if len(raw) <= _PREVIEW_LIMIT else QImage()

        def loaded(image, error):
            if not self._active or marker != self._selection_generation:
                return
            if error or image is None or image.isNull():
                self._image.set_artwork(text="暂无预览")
            else:
                self._image.set_artwork(QPixmap.fromImage(image))
        self._preview_job = self._submit(work, loaded)

    def _open_selected(self):
        _, row = self._current()
        if row is None:
            return
        if subject := _identifier(row.get("subject_id")):
            self._play(subject, _identifier(row.get("episode_id")), str(row.get("title") or ""))
        elif self._base and (post := _post_identifier(row.get("id"))):
            route = {"video": "watch", "image": "media"}.get(row["kind"])
            if route:
                QDesktopServices.openUrl(QUrl(self._base + f"/api/oxygen/{route}/{post}"))

    def _play(self, subject, episode, title):
        if not self._open_anime or not self._enabled("oxygen_anime"):
            return
        try:
            self._open_anime(subject, episode, title)
        except (OSError, RuntimeError, ValueError) as exc:
            self._status.setText(str(exc) or "番剧播放器无法打开")

    def _share_selected(self):
        _, row = self._current()
        if row is not None and self._share and self._enabled("oxygen_share"):
            self._share(dict(row))

    def _select_episodes(self):
        _, row = self._current()
        if not row or not (subject := _identifier(row.get("subject_id"))):
            return
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setWindowTitle(str(row.get("title") or "番剧"))
        dialog.resize(435, 490)
        title = str(row.get("title") or "")
        layout = QVBoxLayout(dialog)
        layout.addWidget(_heading("选择剧集", dialog))
        choices = QListWidget(dialog)
        layout.addWidget(choices, 1)
        message = _label("正在读取集数…", dialog)
        layout.addWidget(message)
        more = QPushButton("加载更多", dialog)
        more.hide()
        layout.addWidget(more)
        cursor = 0
        alive = True

        def play(item):
            episode = _identifier(item.data(Qt.ItemDataRole.UserRole))
            if episode:
                dialog.close()
                self._play(subject, episode, title)

        def closed(*_):
            nonlocal alive
            alive = False

        def page():
            offset = cursor
            more.setEnabled(False)
            self._submit(lambda: episodes(subject, offset), fetched)

        def fetched(result, error):
            nonlocal cursor
            if not alive:
                return
            more.setEnabled(True)
            if error:
                more.setText("重试")
                more.show()
                message.setText("剧集列表暂不可用")
                return
            rows, cursor = result
            for entry in rows:
                if episode := _identifier(entry.get("id")):
                    name = entry.get("name") or title
                    label = f"第 {entry.get('sort') or entry.get('ep') or choices.count() + 1} 集  ·  {name}"
                    item = QListWidgetItem(label)
                    item.setData(Qt.ItemDataRole.UserRole, episode)
                    choices.addItem(item)
            more.setText("加载更多")
            more.setVisible(cursor is not None and choices.count() < 200)
            message.setText("" if choices.count() else "暂时没有剧集")

        choices.itemActivated.connect(play)
        dialog.finished.connect(closed)
        more.clicked.connect(page)
        dialog.show()
        page()

    def _react(self, action, *_):
        key, row = self._current()
        if not row or not self._enabled("oxygen_likes" if action == "like" else "oxygen_favorites"):
            return
        post = _post_identifier(row.get("id"))
        if not post:
            if action == "favorite":
                self._react_local(row)
            return
        if self._busy_post is not None:
            return
        self._busy_post = post
        flag = "liked" if action == "like" else "favorited"
        payload = {"phone": self._phone, "action": action, "enabled": not row.get(flag)}
        serial = self._generation

        def done(result, error):
            self._busy_post = None
            if serial != self._generation:
                return
            if error:
                self._status.setText(str(error) if isinstance(error, OxygenError) else "操作失败，请稍后重试")
                return
            item = result.get("post")
            if isinstance(item, dict) and key in self._rows:
                self._rows[key].update({field: item[field] for field in
                                        ("liked", "like_count", "favorited", "favorite_count") if field in item})
                if self._on_interest and payload["enabled"] and self._rows[key].get(flag):
                    self._on_interest(action, row)
            if self._menu_mode() == "saved" and action == "favorite" and not payload["enabled"]:
                self._reset()
            elif self._current()[0] == key:
                self._like_button.setText(f"{'取消点赞' if row.get('liked') else '点赞'} · {row.get('like_count', 0)}")
                self._favorite_button.setText("取消收藏" if row.get("favorited") else "收藏")

        self._submit(lambda: self._api("POST", f"posts/{post}/reaction", json=payload), done)

    def _react_local(self, row):
        if self._favorites_path is None or not (item := _clean_anime(row)):
            return
        items = dict(self._favorites)
        subject = item["subject_id"]
        if subject in items:
            del items[subject]
        elif len(items) >= _MAX_FAVORITES:
            self._status.setText("收藏已满，请先移除旧收藏")
            return
        else:
            items[subject] = item
        try:
            atomic_json(self._favorites_path, list(items.values()))
        except OSError:
            self._status.setText("本机收藏暂时无法保存")
            return
        self._favorites = items
        if self._on_interest and subject in items:
            self._on_interest("favorite", row)
        if self._menu_mode() == "saved":
            self._reset()
        else:
            self._favorite_button.setText("取消收藏" if subject in items else "收藏")

    def _open_publish(self):
        if not self._active or not self._enabled("oxygen_publish"):
            return
        if self._publish_dialog is not None:
            self._publish_dialog.raise_()
            return
        dialog = QDialog(self)
        self._publish_dialog = dialog
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setWindowTitle("发布帖子")
        dialog.resize(485, 290)
        layout = QVBoxLayout(dialog)
        layout.addWidget(_heading("发布帖子", dialog))
        content = QTextEdit(dialog)
        content.setAcceptRichText(False)
        content.setPlaceholderText("正文（最多 2000 字）")
        layout.addWidget(content, 1)
        attachment_path = None
        attachment_kind = "text"
        pending = False
        draft_id = uuid.uuid4().hex
        status = _label("", dialog)
        layout.addWidget(status)
        actions = QHBoxLayout()
        image = QPushButton("图片", dialog)
        video = QPushButton("视频", dialog)
        remove = QPushButton("移除附件", dialog)
        submit = QPushButton("发布", dialog)
        for button in (image, video, remove, submit):
            actions.addWidget(button)
        video.setVisible(self._enabled("oxygen_publish_video") and self._enabled("chat_video"))
        remove.hide()
        actions.addStretch()
        layout.addLayout(actions)

        def changed():
            nonlocal draft_id
            draft_id = uuid.uuid4().hex

        def choose(kind):
            nonlocal attachment_path, attachment_kind
            title, filters = _ROUTES[kind]
            filename, _ = QFileDialog.getOpenFileName(dialog, title, "", filters)
            if filename:
                attachment_path, attachment_kind = Path(filename), kind
                changed()
                status.setText(attachment_path.name)
                remove.show()

        def clear():
            nonlocal attachment_path, attachment_kind
            attachment_path, attachment_kind = None, "text"
            changed()
            remove.hide()
            status.clear()

        def closed(*_):
            self._publish_dialog = None

        def start():
            nonlocal pending
            if pending or not self._active or not self._enabled("oxygen_publish"):
                return
            text = content.toPlainText().strip()
            if len(text) > 2000 or not text and attachment_path is None:
                status.setText("请输入 1 至 2000 字正文，或选择附件")
                return
            path, kind = attachment_path, attachment_kind
            if kind == "video" and not (self._enabled("oxygen_publish_video") and self._enabled("chat_video")):
                status.setText("视频上传暂未开放")
                return
            pending = True
            for widget in (content, image, video, remove, submit):
                widget.setEnabled(False)
            status.setText("正在发布…")
            payload = {"phone": self._phone, "kind": kind, "text": text, "request_id": draft_id}

            def work():
                if path is None:
                    return self._api("POST", "posts", json=payload)
                with path.open("rb") as stream:
                    maximum = MAX_ATTACHMENT_BYTES if kind == "video" else _PREVIEW_LIMIT
                    data = stream.read(maximum + 1)
                if not 0 < len(data) <= maximum:
                    raise OxygenError(f"附件不能为空或大于 {maximum // (1024 * 1024)} MB")
                return self._api("POST", "posts", data=payload, files={"file": (path.name, data)}, timeout=(5, 45))

            def sent(_result, error):
                nonlocal pending
                if self._publish_dialog is not dialog:
                    return
                pending = False
                if error:
                    status.setText(str(error) if isinstance(error, OxygenError) else "发布失败，请稍后重试")
                    for widget in (content, image, video, remove, submit):
                        widget.setEnabled(True)
                else:
                    if self._on_interest:
                        self._on_interest("publish", {"kind": kind, "text": text, "id": draft_id})
                    dialog.accept()
                    self._reset()

            self._submit(work, sent)

        content.textChanged.connect(changed)
        image.clicked.connect(partial(choose, "image"))
        video.clicked.connect(partial(choose, "video"))
        remove.clicked.connect(clear)
        submit.clicked.connect(start)
        dialog.finished.connect(closed)
        dialog.show()


class DesktopOxygenLife(QWidget):
    """Foreground weather: browse offline, save a place, or request one Windows location."""

    _done = Signal(int, object, str)

    def __init__(self, parent, data_root, *, enabled=None, account=""):
        from PySide6.QtWidgets import QCompleter, QFrame, QGridLayout
        from jimi_desktop_weather import saved_places
        from jimi_desktop_weather_regions import REGIONS

        super().__init__(parent)
        self._enabled = enabled or (lambda _: True)
        owner = hashlib.sha256(str(account).encode("utf-8")).hexdigest()
        folder = Path(data_root) / "desktop-oxygen" / owner
        self._cache = folder / "weather.json"
        self._preferences = folder / "weather-places.json"
        self._recent = saved_places(self._preferences)
        self._active = False
        self._generation = 0
        self._future = None
        self._source = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 16, 22, 14)
        layout.setSpacing(10)
        self._heading = _heading("生活", self, large=True)
        layout.addWidget(self._heading)
        self._card = QFrame(self)
        self._card.setObjectName("weatherCard")
        card = QVBoxLayout(self._card)
        card.setContentsMargins(20, 14, 20, 16)
        card.setSpacing(4)
        title = QHBoxLayout()
        self._place = _heading("地区天气", self._card)
        title.addWidget(self._place, 1)
        self._locate = QPushButton("使用当前位置", self._card)
        self._locate.clicked.connect(self._locate_once)
        title.addWidget(self._locate)
        card.addLayout(title)
        self._temperature = _heading("—°", self._card, large=True)
        self._temperature.setObjectName("weatherTemperature")
        self._details = _label("选择城市或使用当前位置", self._card)
        card.addWidget(self._temperature)
        card.addWidget(self._details)
        layout.addWidget(self._card)

        self._chooser = QWidget(self)
        form = QGridLayout(self._chooser)
        form.setContentsMargins(0, 2, 0, 0)
        form.setHorizontalSpacing(8)
        form.addWidget(_label("地区", self._chooser), 0, 0)
        self._province = QComboBox(self._chooser)
        self._province.setAccessibleName("省份或已保存的地区")
        self._province.addItem("全部地区", "")
        self._province.addItem("已保存的地区", "recent")
        for province in REGIONS:
            self._province.addItem(province, province)
        form.addWidget(self._province, 0, 1)
        form.addWidget(_label("城市", self._chooser), 1, 0)
        self._city = QComboBox(self._chooser)
        self._city.setAccessibleName("选择或输入城市")
        self._city.setEditable(True)
        self._city.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._city.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._city.setMinimumContentsLength(6)
        self._city.lineEdit().setMaxLength(80)
        self._city.lineEdit().setPlaceholderText("选择城市，或输入地点名称")
        self._city.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._city.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        form.addWidget(self._city, 1, 1)
        self._fetch = QPushButton("保存并查询", self._chooser)
        self._fetch.clicked.connect(self._lookup)
        form.addWidget(self._fetch, 1, 2)
        form.setColumnStretch(1, 1)
        self._province.currentIndexChanged.connect(self._populate)
        self._city.editTextChanged.connect(self._controls)
        self._city.lineEdit().returnPressed.connect(self._lookup)
        layout.addWidget(self._chooser)
        self._status = _label("", self)
        layout.addWidget(self._status)
        self._settings = QPushButton("打开 Windows 定位设置", self)
        self._settings.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("ms-settings:privacy-location")))
        self._settings.hide()
        layout.addWidget(self._settings, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        self._done.connect(self._show_report)
        if self._recent:
            self._province.setCurrentIndex(1)
        self._populate()
        self.set_theme()

    def _populate(self, *_):
        from jimi_desktop_weather_regions import REGIONS
        province = self._province.currentData()
        if province == "recent":
            choices = self._recent
        else:
            choices = [(p, city) for p, cities in REGIONS.items() if not province or province == p
                       for city in cities]
        self._city.blockSignals(True)
        self._city.clear()
        for p, city in choices:
            self._city.addItem(city, (p, city))
        self._city.setCurrentIndex(0 if choices and province else -1)
        self._city.blockSignals(False)
        self._controls()

    def set_theme(self, dark=False, accent=None):
        _theme(self, dark, accent)
        left, right, line = ("#293e5a", "#203247", "#3e566d") if dark else ("#e1effa", "#f3f8fb", "#c7dce9")
        self.setStyleSheet(self.styleSheet() + f"""
            QFrame#weatherCard {{ border: 1px solid {line}; border-radius: 18px;
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {left}, stop:1 {right}); }}
            QLabel#weatherTemperature {{ font-size: 38px; font-weight: 600; }}
        """)

    def activate(self):
        self._active = True
        available = self._enabled("oxygen_life")
        for widget in (self._heading, self._card, self._chooser, self._status):
            widget.setVisible(available)
        if not available:
            self._settings.hide()
        self._controls()

    def deactivate(self):
        self._active = False
        self._generation += 1
        self._clear_source()
        if self._future is not None:
            self._future.cancel()
        self._settings.hide()
        self._status.clear()

    def _controls(self, *_):
        ready = self._active and self._enabled("oxygen_life") and self._future is None and self._source is None
        self._chooser.setEnabled(ready)
        self._locate.setEnabled(ready)
        self._fetch.setEnabled(ready and bool(self._city.currentText().strip()))

    def _can_start(self):
        return self._active and self._enabled("oxygen_life") and self._future is None and self._source is None

    def _lookup(self):
        from jimi_desktop_weather import find_place, remember_place
        if not self._can_start():
            return
        try:
            place = find_place(self._city.currentText(), self._province.currentData(), self._city.currentData())
            self._recent = remember_place(self._preferences, self._recent, place)
        except ValueError as error:
            self._status.setText(str(error))
            return
        except OSError:
            self._status.setText("地点保存失败，请检查存储空间后重试")
            return
        if self._province.currentData() == "recent":
            self._populate()
        self._start_weather(place)

    def _start_weather(self, place, coordinates=None):
        from jimi_desktop_weather import get_report
        self._settings.hide()
        self._status.setText("正在查询天气…")
        self._generation += 1
        generation = self._generation
        self._future = _POOL.submit(get_report, place, self._cache, coordinates)
        self._controls()

        def finished(future):
            report, message = None, ""
            if not future.cancelled():
                try:
                    report = future.result()
                except (ImportError, OSError, ValueError, TypeError, KeyError):
                    message = "天气暂时无法获取，请检查地区名称或网络后重试"
            try:
                self._done.emit(generation, report, message)
            except RuntimeError:
                pass  # The account or its desktop window was closed.

        self._future.add_done_callback(finished)

    def _show_report(self, generation, report, message):
        self._future = None
        self._controls()
        if not self._active or generation != self._generation or not self._enabled("oxygen_life"):
            return
        self._status.setText(message)
        if report:
            self._place.setText(report["region"])
            self._temperature.setText(f"{report['temp']:g}°")
            if report.get("forecast"):
                self._details.setText(f"{report['valid_at']} 预报　{report['description']}".strip())
                return
            condition = report.get("description") or "当前天气"
            self._details.setText(
                f"{condition}　最低 {report['minimum']:g}° / 最高 {report['maximum']:g}°\n"
                f"湿度 {report['humidity']:g}%　风速 {report['wind']:.1f} 米/秒")
            self._status.setText(f"更新于 {report['updated']}")

    def _locate_once(self):
        # 定位属于一次天气操作。切页和失败时检查 _clear_source，确保本次定位
        # 不再回写用户后来手选的城市；省市名称的匹配规则在 jimi_desktop_weather。
        from PySide6.QtWidgets import QMessageBox
        from PySide6.QtPositioning import QGeoPositionInfoSource
        if not self._can_start():
            return
        generation = self._generation
        choice = QMessageBox.question(self, "当前位置天气",
            "允许 JIMI 使用本次 Windows 定位查询天气吗？约略坐标将发送给天气服务。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if choice != QMessageBox.StandardButton.Yes or generation != self._generation or not self._can_start():
            return
        self._settings.hide()
        self._status.setText("正在获取当前位置…")
        source = QGeoPositionInfoSource.createSource("winrt", self)
        if source is None:
            self._location_error("Windows 定位未开启或不可用，也可以手动选择城市")
            return
        self._source = source
        self._controls()

        def positioned(info):
            if self._source is not source:
                return
            coordinate = info.coordinate()
            self._clear_source()
            if not coordinate.isValid():
                self._location_error("暂时无法确定位置，请重试或手动选择城市")
            elif self._can_start():
                self._start_weather(("", ""), (coordinate.latitude(), coordinate.longitude()))

        def failed(error):
            if self._source is not source:
                return
            self._clear_source()
            reason = ("Windows 定位权限未开启，可在系统设置中允许"
                      if error == QGeoPositionInfoSource.Error.AccessError else
                      "暂未获取到位置，请检查 Windows 定位服务或手动选择城市")
            self._location_error(reason)

        source.positionUpdated.connect(positioned)
        source.errorOccurred.connect(failed)
        source.requestUpdate(12000)

    def _clear_source(self):
        source, self._source = self._source, None
        if source is not None:
            source.deleteLater()

    def _location_error(self, message):
        self._settings.show()
        self._status.setText(message)
        self._controls()
