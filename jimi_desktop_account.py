"""Windows account dialogs using the current JIMI policy and appeal APIs."""

import threading

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from jimi_server_connection import publication_time_label
from jimi_policy_pages import policy_page_paths


def auth_mark(accent):
    """Render the mobile login's rounded blue chat mark at Windows scale."""
    color = QColor(accent)
    image = QPixmap(152, 152)
    image.setDevicePixelRatio(2)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        gradient = QRadialGradient(QPointF(19, 13), 71)
        gradient.setColorAt(0, color.lighter(175))
        gradient.setColorAt(0.55, color)
        gradient.setColorAt(1, color.darker(150))
        painter.setBrush(gradient)
        painter.drawRoundedRect(QRectF(0, 0, 76, 76), 25, 25)
        bubble = QPainterPath()
        bubble.addRoundedRect(QRectF(22, 22, 32, 26), 8, 8)
        tail = QPainterPath(QPointF(24, 41))
        tail.lineTo(24, 53)
        tail.lineTo(36, 45)
        tail.closeSubpath()
        painter.setBrush(Qt.GlobalColor.white)
        painter.drawPath(bubble.united(tail))
    finally:
        painter.end()
    return image


def _dialog_style(parent):
    palette = {
        "bg": "#f0f4fb", "card": "#ffffff", "input": "#f7f9fd", "text": "#111827",
        "subtext": "#55657e", "border": "#d3ddea", "hover": "#e4eefb",
        "accent": "#2463ce", "accent_hover": "#1d54b6",
    }
    source = getattr(parent, "_jimi_account_palette", None)
    if callable(source):
        for key, color in source().items():
            if key in palette and QColor(color).isValid():
                palette[key] = QColor(color).name()
    return """
        QDialog#jimiAccountDialog { background: %(bg)s; color: %(text)s; }
        QLabel { color: %(text)s; background: transparent; }
        QLabel#accountTitle { font-size: 23px; font-weight: 700; }
        QLabel#accountSubtitle, QLabel#accountMetadata { color: %(subtext)s; }
        QLabel#accountNotice { color: %(subtext)s; }
        QLabel#policyHeading { font-size: 16px; font-weight: 700; }
        QFrame#accountCard {
            background: %(card)s; border: 1px solid %(border)s; border-radius: 16px;
        }
        QLineEdit, QPlainTextEdit {
            background: %(input)s; color: %(text)s; border: 1px solid %(border)s;
            border-radius: 12px; padding: 9px; selection-background-color: %(accent)s;
        }
        QLineEdit:focus, QPlainTextEdit:focus { border-color: %(accent)s; }
        QPushButton {
            min-height: 34px; padding: 0 13px; border: 1px solid transparent;
            border-radius: 11px; background: transparent; color: %(accent)s;
        }
        QPushButton:hover { background: %(hover)s; }
        QPushButton:focus { border-color: %(accent)s; }
        QPushButton[role="primary"] { color: white; background: %(accent)s; font-weight: 700; }
        QPushButton[role="primary"]:hover { background: %(accent_hover)s; }
        QPushButton:disabled { color: %(subtext)s; }
        QPushButton[role="primary"]:disabled { background: %(hover)s; }
        QScrollArea, QWidget#policyPage { border: 0; background: transparent; }
        QScrollBar:vertical { background: transparent; width: 9px; margin: 0; }
        QScrollBar::handle:vertical {
            background: %(border)s; border-radius: 4px; min-height: 28px;
        }
        QScrollBar::handle:vertical:hover { background: %(subtext)s; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
    """ % palette


def _label(text="", *, name=""):
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _button(text, action, *, primary=False):
    button = QPushButton(text)
    button.setAutoDefault(False)
    if primary:
        button.setProperty("role", "primary")
    button.clicked.connect(action)
    return button


class _ApiFailure(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class _AccountDialog(QDialog):
    result_ready = Signal(object, object)

    def __init__(self, parent, title, subtitle, request):
        super().__init__(parent)
        self.setObjectName("jimiAccountDialog")
        self.setWindowTitle(title)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(610, 540)
        self.setStyleSheet(_dialog_style(parent))
        self.request = request
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(23, 20, 23, 16)
        self.layout.setSpacing(10)
        self.layout.addWidget(_label(title, name="accountTitle"))
        self.layout.addWidget(_label(subtitle, name="accountSubtitle"))
        self.notice = _label(name="accountNotice")
        self.notice.setVisible(False)
        self.busy = False
        self._closed = False
        self._complete = None
        self.finished.connect(self._discard_request)
        self.result_ready.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def _discard_request(self):
        self._closed = True
        self._complete = None

    def fetch(self, method, path, complete, **kwargs):
        if self.busy or self._closed:
            return
        self.busy = True
        self._complete = complete
        self.update_actions()
        self.notify("正在连接…")

        def work():
            try:
                response = self.request(method, path, **kwargs)
                data = response if isinstance(response, dict) else response.json()
                if not isinstance(data, dict):
                    raise _ApiFailure("服务器返回了无法读取的数据。")
                if data.get("status") != "success" or getattr(response, "status_code", 200) >= 400:
                    raise _ApiFailure(str(data.get("msg") or "请求未完成。")[:1000], data.get("code"))
            except _ApiFailure as exc:
                result = (None, exc)
            except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
                result = (None, _ApiFailure("暂时无法读取服务器响应，请稍后重试。"))
            else:
                result = (data, None)
            try:
                self.result_ready.emit(*result)
            except RuntimeError:
                pass  # The window can be closed while a request is in flight.

        threading.Thread(target=work, daemon=True).start()

    @Slot(object, object)
    def _deliver(self, data, error):
        if self._closed:
            return
        self.busy = False
        complete, self._complete = self._complete, None
        self.notify(str(error) if error else "")
        self.update_actions()
        if complete is not None:
            complete(data, error)

    def notify(self, message):
        self.notice.setText(message)
        self.notice.setVisible(bool(message))


class _PolicyPage(QLabel):
    """Hold a full-resolution page only while its preview is near the viewport."""

    def __init__(self, caption):
        super().__init__(caption)
        self.caption = caption
        self.image = QPixmap()
        self.setAccessibleName(caption)
        self.setToolTip("双击查看原尺寸")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def paint_preview(self):
        if not self.image.isNull():
            self.setPixmap(self.image.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.paint_preview()

    def mouseDoubleClickEvent(self, event):
        if self.image.isNull():
            return super().mouseDoubleClickEvent(event)
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(self.caption)
        dialog.resize(860, 720)
        scroll = QScrollArea()
        image = QLabel()
        image.setPixmap(self.image)
        scroll.setWidget(image)
        QVBoxLayout(dialog).addWidget(scroll)
        dialog.open()


class _PolicyDialog(_AccountDialog):
    image_ready = Signal(object, bytes)

    def __init__(self, parent, request, *, phone=None, registration=False):
        title = "注册须知" if registration else "协议更新提示" if phone is not None else "用户协议与隐私政策"
        subtitle = ("请阅读完整的用户协议和隐私政策，再选择是否同意。"
                    if phone is not None or registration else "查看当前发布的用户协议和隐私政策。")
        super().__init__(parent, title, subtitle, request)
        self.phone = phone
        self.registration = registration
        self.version = ""
        self.reached_end = False
        self.publication = _label(name="accountMetadata")
        self.layout.addWidget(self.publication)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("policyPage")
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 7, 0)
        page_layout.setSpacing(11)
        self.documents = {}
        self.word_sections = {}
        self.word_pages = []
        self.image_inflight = None
        self.image_timer = QTimer(self)
        self.image_timer.setSingleShot(True)
        self.image_timer.timeout.connect(self._load_visible_page)
        self.image_ready.connect(self._display_page, Qt.ConnectionType.QueuedConnection)
        for key, title in (("agreement", "用户协议"), ("privacy", "隐私政策")):
            card = QFrame()
            card.setObjectName("accountCard")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(16, 14, 16, 14)
            card_layout.setSpacing(9)
            card_layout.addWidget(_label(title, name="policyHeading"))
            group = QWidget()
            images = QVBoxLayout(group)
            images.setContentsMargins(0, 0, 0, 0)
            group.hide()
            card_layout.addWidget(group)
            document = _label()
            document.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            document.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                             | Qt.TextInteractionFlag.TextSelectableByKeyboard)
            card_layout.addWidget(document)
            page_layout.addWidget(card)
            self.documents[key] = document
            self.word_sections[key] = images
        self.read_button = _button("已阅读到底部", self.mark_read)
        page_layout.addWidget(self.read_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        page_layout.addStretch(1)
        self.scroll.setWidget(page)
        self.scroll.verticalScrollBar().valueChanged.connect(self.on_scroll)
        self.scroll.verticalScrollBar().valueChanged.connect(lambda: self.image_timer.start(0))
        self.layout.addWidget(self.scroll, 1)
        self.layout.addWidget(self.notice)
        buttons = QHBoxLayout()
        self.layout.addLayout(buttons)
        self.reload_button = _button("重新加载", self.load)
        buttons.addWidget(self.reload_button)
        buttons.addStretch()
        close = _button("不同意" if self.requires_agreement else "关闭", self.reject)
        buttons.addWidget(close)
        self.agree = _button("", self.submit, primary=True)
        buttons.addWidget(self.agree)
        self.agree.setVisible(self.requires_agreement)
        self.update_actions()

    @property
    def requires_agreement(self):
        return self.phone is not None or self.registration

    def update_actions(self):
        self.reload_button.setEnabled(not self.busy)
        self.read_button.setVisible(self.requires_agreement and bool(self.version))
        self.read_button.setEnabled(not self.busy)
        self.agree.setEnabled(not self.busy and bool(self.version) and self.reached_end)
        self.agree.setText("我已仔细阅读并同意" if self.reached_end else "请滑动到底部继续")

    def on_scroll(self, value):
        maximum = self.scroll.verticalScrollBar().maximum()
        if maximum > 0 and value >= maximum - 2:
            self.mark_read()

    def mark_read(self):
        if self.version and not self.busy:
            self.reached_end = True
            self.update_actions()

    def load(self):
        if self.busy:
            return
        self.version = ""
        self.reached_end = False
        self.publication.clear()
        for document in self.documents.values():
            document.clear()
            document.show()
        self.word_pages.clear()
        for section in self.word_sections.values():
            section.parentWidget().hide()
            while section.count():
                section.takeAt(0).widget().deleteLater()
        self.scroll.verticalScrollBar().setValue(0)
        self.fetch("GET", "/api/policies", self._loaded)

    def _loaded(self, data, error):
        if error:
            return
        policy = data.get("published")
        if not isinstance(policy, dict) or not all(
            isinstance(policy.get(key), str) and policy[key].strip()
            for key in ("version", *self.documents)
        ):
            self.notify("管理员尚未发布可阅读的用户协议与隐私政策。")
            return
        for key, document in self.documents.items():
            document.setText(policy[key])
            paths = policy_page_paths(policy, key)
            if paths:
                section = self.word_sections[key]
                document.hide()
                toggle = QPushButton("查看可复制的文字版")
                toggle.setCheckable(True)
                toggle.toggled.connect(document.setVisible)
                section.addWidget(toggle)
                pages = QWidget()
                page_layout = QVBoxLayout(pages)
                page_layout.setContentsMargins(0, 0, 0, 0)
                section.addWidget(pages)
                toggle.toggled.connect(pages.setHidden)
                toggle.toggled.connect(lambda: self.image_timer.start(0))
                for number, path in enumerate(paths, 1):
                    label = _PolicyPage(f"第 {number} / {len(paths)} 页")
                    label.setFixedHeight(self._preview_height())
                    page_layout.addWidget(label)
                    self.word_pages.append((label, path))
                section.parentWidget().show()
        published = publication_time_label(policy.get("published_at"))
        self.publication.setText("发布时间 " + (published or "—"))
        self.scroll.verticalScrollBar().setValue(0)
        self.version = policy["version"]
        self.image_timer.start(0)
        self.update_actions()

    def _near_viewport(self, label):
        viewport = self.scroll.viewport()
        top = label.mapTo(viewport, QPoint(0, 0)).y()
        return label.isVisibleTo(viewport) and top < viewport.height() + 120 and top + label.height() > -120

    def _preview_height(self):
        return max(350, min(1100, int((self.scroll.viewport().width() - 64) / 0.78)))

    def _load_visible_page(self):
        # 文档页数不等于同时驻留的位图数。保留页面占位，移出可见范围只释放像素，
        # 这样长协议滚动位置不会因图片释放而突跳。加载失败的页避免在滚动时无穷重试。
        if self._closed:
            return
        # Keep only visible previews. A long policy should not allocate all of
        # its rasterized pages or queue dozens of HTTP requests on opening.
        candidate = None
        for label, path in self.word_pages:
            if not self._near_viewport(label):
                if not label.image.isNull():
                    label.image = QPixmap()
                    label.setText(label.caption)
            elif candidate is None and label.image.isNull() and not label.property("loadFailed"):
                candidate = (label, path)
        if candidate is None or self.image_inflight is not None:
            return
        self.image_inflight = candidate
        label, path = candidate

        def fetch_page():
            try:
                response = self.request("GET", path)
                data = response.content if response.status_code == 200 else b""
            except (OSError, RuntimeError, ValueError, AttributeError):
                data = b""
            try:
                self.image_ready.emit(label, data)
            except RuntimeError:
                pass  # The window was closed during the request.

        threading.Thread(target=fetch_page, daemon=True).start()

    @Slot(object, bytes)
    def _display_page(self, label, data):
        self.image_inflight = None
        if self._closed:
            return
        if any(item[0] is label for item in self.word_pages) and self._near_viewport(label):
            image = QPixmap()
            width = int.from_bytes(data[16:20], "big")
            height = int.from_bytes(data[20:24], "big")
            if (data.startswith(b"\x89PNG\r\n\x1a\n") and 0 < width <= 2400 and 0 < height <= 2400
                    and image.loadFromData(data, "PNG")):
                label.image = image
                label.paint_preview()
            else:
                label.setProperty("loadFailed", True)
                label.setText("此页暂未加载，可查看文字版或重新加载。")
        self.image_timer.start(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "word_pages", None):
            for label, _ in self.word_pages:
                label.setFixedHeight(self._preview_height())
            self.image_timer.start(0)

    def submit(self):
        if self.busy or not self.version or not self.reached_end:
            return
        if self.registration:
            self.accept()
            return
        self.fetch("POST", "/api/policies/accept", self._accepted,
                   json={"phone": self.phone, "version": self.version, "agreed": True})

    def _accepted(self, data, error):
        if error:
            if error.code == "POLICY_REQUIRED":
                self.version = ""
                self.reached_end = False
                self.update_actions()
                self.notify("协议已更新，请重新加载并阅读。")
        elif data.get("policy_required") is False and data.get("policy_version") == self.version:
            self.accept()
        else:
            self.notify("尚未确认同意状态，请重新加载协议。")


class _AppealsDialog(_AccountDialog):
    def __init__(self, parent, phone, login, request):
        super().__init__(parent, "账号限制与申诉", "查看限制原因、处理结果和剩余申诉次数。", request)
        self.phone = phone
        self.token = login.get("appeal_token") or ""
        self.ban = login.get("account_ban") or {}
        self.appeal = None
        self.can_submit = False
        self.summary = _label()
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card = QFrame()
        card.setObjectName("accountCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.addWidget(self.summary)
        self.layout.addWidget(card)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("当前账号密码")
        self.layout.addWidget(self.password)
        self.reason = QPlainTextEdit()
        self.reason.setPlaceholderText("请填写申诉理由，最多 1000 字")
        self.layout.addWidget(self.reason, 1)
        self.layout.addWidget(self.notice)
        buttons = QHBoxLayout()
        self.layout.addLayout(buttons)
        self.refresh = _button("", self.load)
        buttons.addWidget(self.refresh)
        buttons.addStretch()
        self.send = _button("提交申诉", self.submit, primary=True)
        buttons.addWidget(self.send)
        close = _button("返回", self.reject)
        buttons.addWidget(close)
        self._show_summary()
        self.update_actions()

    def update_actions(self):
        self.refresh.setText("刷新处理进度" if self.token else "验证账号")
        self.refresh.setEnabled(not self.busy)
        self.password.setVisible(not self.token)
        self.password.setEnabled(not self.busy)
        self.reason.setVisible(self.can_submit)
        self.reason.setEnabled(self.can_submit and not self.busy)
        self.send.setVisible(self.can_submit)
        self.send.setEnabled(self.can_submit and not self.busy)

    def _show_summary(self, attempts=""):
        summary = []
        if self.ban:
            restriction = "完全封禁" if self.ban.get("mode") == "full" else "聊天封禁"
            summary.extend((restriction, "原因：" + str(self.ban.get("reason") or "未填写")))
            if self.ban.get("until_text"):
                summary.append("解封时间：" + str(self.ban["until_text"]))
        elif self.token:
            summary.append("当前没有有效封禁。如曾被完全封禁，请返回后重新登录。")
        if self.appeal:
            statuses = {"pending": "待处理", "approved": "已同意", "rejected": "已驳回", "expired": "已过期"}
            summary.append("申诉结果：" + statuses.get(self.appeal.get("status"), "状态待确认"))
            if self.appeal.get("decision_reason"):
                summary.append("处理理由：" + str(self.appeal["decision_reason"]))
        if attempts:
            summary.append(attempts)
        self.summary.setText("\n".join(summary))

    def load(self):
        proof = {"appeal_token": self.token} if self.token else {"password": self.password.text()}
        if not any(proof.values()):
            self.notify("请填写当前账号密码。")
            return
        self.password.clear()
        self.fetch("POST", "/api/ban_appeals/status", self._state,
                   json={"phone": self.phone, **proof})

    def _state(self, data, error):
        if error:
            if error.code == "APPEAL_AUTH_REQUIRED":
                self.token = ""
            if error.code in {"APPEAL_AUTH_REQUIRED", "APPEAL_STALE_BAN"}:
                self.can_submit = False
                self.update_actions()
            return
        self.token = data.get("appeal_token") or self.token
        self.ban = data.get("account_ban") or {}
        self.appeal = data.get("appeal")
        self.can_submit = data.get("can_submit") is True and bool(self.ban.get("ban_id") and self.token)
        self._show_summary(f"已用申诉次数：{data.get('attempts_used', 0)} / {data.get('attempt_limit', 3)}")
        self.update_actions()

    def submit(self):
        if self.busy or not self.can_submit:
            return
        reason = self.reason.toPlainText().strip()
        if not 1 <= len(reason) <= 1000:
            self.notify("请填写 1 至 1000 字的申诉理由。")
            return
        payload = {"phone": self.phone, "appeal_token": self.token, "reason": reason, "ban_id": self.ban["ban_id"]}
        if self.appeal:
            payload["after_appeal_id"] = self.appeal["id"]

        def submitted(data, error):
            self._state(data, error)
            if not error:
                self.reason.clear()

        self.fetch("POST", "/api/ban_appeals/submit", submitted, json=payload)


def show_policies(parent, phone, request):
    """Show the published documents without changing the user's acceptance."""
    dialog = _PolicyDialog(parent, request)
    dialog.open()
    dialog.load()


def agree_registration_policies(parent, request, on_ready):
    """Continue with a specifically accepted version for the registration payload."""
    dialog = _PolicyDialog(parent, request, registration=True)
    dialog.accepted.connect(lambda: on_ready(dialog.version))
    dialog.open()
    dialog.load()


def show_appeals(parent, phone, login, request, on_close=None):
    """Show the current sanction and appeal state using a narrow login grant."""
    dialog = _AppealsDialog(parent, phone, login, request)
    if on_close is not None:
        dialog.finished.connect(lambda _result: on_close())
    dialog.open()
    if dialog.token:
        dialog.load()


def gate_account(parent, phone, login, request, on_ready, on_back):
    """Gate a successful password response before a desktop session starts."""
    ban = login.get("account_ban")
    if isinstance(ban, dict) and ban.get("mode") == "full":
        show_appeals(parent, phone, login, request, on_back)
        return True
    if login.get("policy_required") is not True:
        return False
    dialog = _PolicyDialog(parent, request, phone=phone)
    dialog.accepted.connect(on_ready)
    dialog.rejected.connect(on_back)
    dialog.open()
    dialog.load()
    return True
