"""Windows JIMI Plus and feedback dialogs backed by the existing account API."""

from __future__ import annotations

import base64
from decimal import Decimal
from pathlib import Path
import re
import threading
import time
import uuid

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QObject, QSize, Qt, Signal
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)
from requests import RequestException

from jimi_ai import is_plus_active, validate_plus_status


_IMAGE_LIMIT = 2 * 1024 * 1024
_CATEGORIES = {"ui": "软件外观", "performance": "流畅度", "bug": "软件问题"}
_STATES = {"new": "已提交", "pending": "待处理", "resolved": "已解决"}


def _label(text="", parent=None):
    label = QLabel(text, parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _time_label(value):
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(value)))
    except (OSError, TypeError, ValueError, OverflowError):
        return ""


class _UserError(ValueError):
    pass


def _json(request, method, endpoint, **kwargs):
    with request(method, "/api/" + endpoint, **kwargs) as response:
        try:
            result = response.json()
        except ValueError:
            raise _UserError("服务端返回了无法读取的内容。") from None
        if not isinstance(result, dict):
            raise _UserError("服务端返回了无法读取的内容。")
        if not response.ok or result.get("status") != "success":
            if result.get("code") == "FEEDBACK_AUTH_REQUIRED":
                raise _UserError("反馈登录已失效，请重新登录后再试。")
            message = result.get("msg")
            raise _UserError(message[:200] if isinstance(message, str) and message else "暂时无法完成请求。")
    return result


def _image_bytes(value):
    if not isinstance(value, str) or not 0 < len(value) <= 2796204:
        raise _UserError("图片数据无效。")
    try:
        data = base64.b64decode(value, validate=True)
    except ValueError:
        raise _UserError("图片数据无效。") from None
    if not 0 < len(data) <= _IMAGE_LIMIT:
        raise _UserError("图片数据无效。")
    return data


def _preview(data, edge=320):
    source = QBuffer()
    source.setData(QByteArray(data))
    source.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(source)
    dimensions = reader.size()
    if (not dimensions.isValid() or dimensions.isEmpty()
            or dimensions.width() * dimensions.height() > 16_000_000):
        return QPixmap()
    if max(dimensions.width(), dimensions.height()) > edge:
        reader.setScaledSize(dimensions.scaled(QSize(edge, edge), Qt.AspectRatioMode.KeepAspectRatio))
    return QPixmap.fromImage(reader.read())


class _Result(QObject):
    ready = Signal(object, str)


# Plus 和反馈弹窗共用一次只收一个结果的约定。关闭时清掉回调，网络任务可以结束，
# 但不能再触碰已销毁的 Qt 控件。若加并行任务，需要为每个结果单独标识接收者。
class _RequestDialog(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self._result = _Result(self)
        self._result.ready.connect(self._receive)
        self._pending = None
        self._busy = ()
        self.finished.connect(self._forget_request)
        self.notice = _label(parent=self)

    def _forget_request(self):
        self._pending = None

    def _receive(self, data, error):
        if self._pending is None:
            return
        callback, self._pending = self._pending, None
        for control, enabled in self._busy:
            control.setEnabled(enabled)
        self._busy = ()
        self.notice.setText(error)
        if not error:
            callback(data)

    def fetch(self, job, done, *busy, label="正在加载…"):
        if self._pending is not None:
            return
        self._pending = done
        self._busy = [(control, control.isEnabled()) for control in busy]
        for control, _ in self._busy:
            control.setEnabled(False)
        self.notice.setText(label)
        channel = self._result

        def work():
            data, error = None, ""
            try:
                data = job()
            except _UserError as exc:
                error = str(exc)
            except (RequestException, OSError, RuntimeError):
                error = "请求未完成，请检查网络或重新登录后再试。"
            except (ValueError, TypeError):
                error = "服务端返回了无法读取的内容。"
            try:
                channel.ready.emit(data, error)
            except RuntimeError:
                pass  # The user closed the dialog while the request was running.

        threading.Thread(target=work, daemon=True).start()


def _plus_status(request, phone):
    result = _json(request, "POST", "plus_sync", json={"phone": phone}, timeout=10)
    state = validate_plus_status(result.get("plus_status"))
    if state["phone"] != phone:
        raise _UserError("暂时无法确认此账号的会员状态。")
    return state, is_plus_active(state, state["server_time"])


def open_plus(parent, phone, request):
    dialog = _RequestDialog(parent, "JIMI Plus")
    dialog.resize(430, 360)
    layout = QVBoxLayout(dialog)
    status = _label("正在查询会员状态…")
    price = _label()
    qr = QLabel()
    qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
    qr.hide()
    subscribe = QPushButton("查看收款码")
    subscribe.hide()
    refresh = QPushButton("刷新会员状态")
    for widget in (status, price, qr, dialog.notice, subscribe, refresh):
        layout.addWidget(widget)
    layout.addStretch()
    headers = {"X-Jimi-Account": phone}

    def load():
        state, active = _plus_status(request, phone)
        offer = None if active else _json(request, "GET", "plus_offer", headers=headers, timeout=8).get("offer")
        if not active and not isinstance(offer, dict):
            raise _UserError("订阅信息暂时无法读取。")
        return state, active, offer

    def show_offer(result):
        state, active, offer = result
        if active:
            subscribe.hide()
            price.clear()
            expiry = _time_label(state["expires_at"])
            status.setText(f"您已经是Plus会员了\n到期时间 {expiry}")
            limit = state.get("plus_question_limit")
            if type(limit) is int:
                price.setText(f"本周期剩余提问次数 {max(0, limit - state['plus_used'])} / {limit}")
            return
        status.setText("当前账号尚未开通 Plus")
        value = offer.get("price")
        available = isinstance(value, str) and re.fullmatch(r"\d{1,6}(?:\.\d{1,2})?", value)
        price.setText(f"订阅价格 ¥{Decimal(value):.2f}" if available else "暂未设置订阅价格")
        subscribe.setVisible(bool(available and offer.get("payment_available") is True))

    def reload():
        if dialog._pending is not None:
            return
        status.clear()
        price.clear()
        qr.clear()
        qr.hide()
        subscribe.hide()
        dialog.fetch(load, show_offer, refresh, subscribe)

    def payment():
        state, active = _plus_status(request, phone)
        if active:
            return state, None
        result = _json(request, "GET", "plus_payment_code", headers=headers, timeout=12)
        return state, _image_bytes(result.get("image_base64"))

    def show_payment(result):
        state, data = result
        if data is None:
            show_offer((state, True, None))
            return
        pixmap = _preview(data)
        if pixmap.isNull():
            dialog.notice.setText("收款码无法显示，请稍后再试。")
            return
        qr.setPixmap(pixmap)
        qr.show()
        dialog.notice.setText("可用手机扫码。会员状态以服务端为准。")

    def request_payment():
        qr.clear()
        qr.hide()
        dialog.fetch(payment, show_payment, refresh, subscribe)

    refresh.clicked.connect(reload)
    subscribe.clicked.connect(request_payment)
    dialog.open()
    reload()
    return dialog


def _feedback_image(path):
    with Path(path).open("rb") as stream:
        data = stream.read(_IMAGE_LIMIT + 1)
    if (not 0 < len(data) <= _IMAGE_LIMIT
            or not (data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n"))
                    or data.startswith(b"RIFF") and data[8:12] == b"WEBP")):
        raise _UserError("请选择 PNG、JPEG 或 WebP 图片，每张不超过 2 MB。")
    return base64.b64encode(data).decode("ascii")


def open_feedback(parent, phone, request, *, token=""):
    dialog = _RequestDialog(parent, "意见与反馈")
    dialog.resize(580, 550)
    layout = QVBoxLayout(dialog)
    tabs = QTabWidget()
    layout.addWidget(tabs)
    layout.addWidget(dialog.notice)
    history = QWidget()
    history_layout = QVBoxLayout(history)
    rows = QListWidget()
    rows.setWordWrap(True)
    history_layout.addWidget(rows)
    history_actions = QHBoxLayout()
    refresh = QPushButton("刷新")
    more = QPushButton("加载更多")
    view = QPushButton("查看")
    for button in (refresh, more, view):
        history_actions.addWidget(button)
    history_layout.addLayout(history_actions)
    more.setEnabled(False)
    view.setEnabled(False)
    tabs.addTab(history, "我的反馈")

    compose = QWidget()
    compose_layout = QVBoxLayout(compose)
    category = QComboBox()
    for key, name in _CATEGORIES.items():
        category.addItem(name, key)
    content = QTextEdit()
    content.setAcceptRichText(False)
    content.setPlaceholderText("请描述发生了什么，以及如何复现。")
    files_status = _label("未附图片")
    choose = QPushButton("选择图片（最多 3 张）")
    clear = QPushButton("清除图片")
    submit = QPushButton("提交反馈")
    for widget in (category, content, files_status, choose, clear, submit):
        compose_layout.addWidget(widget)
    tabs.addTab(compose, "新反馈")
    paths = []
    requested = None
    next_offset = 0

    def fetch(operation, payload, finished, label="正在加载…"):
        proof = {"phone": phone, "feedback_token": token}
        dialog.fetch(lambda: _json(request, "POST", "feedback/" + operation,
                                  json={**payload, **proof}, timeout=40 if operation == "submit" else 12),
                     finished, tabs, label=label)

    def load_page(reset):
        offset = 0 if reset else next_offset

        def received(result):
            nonlocal next_offset
            entries = result.get("items")
            if not isinstance(entries, list):
                dialog.notice.setText("反馈列表无法读取。")
                return
            if reset:
                rows.clear()
            page = entries[:10]
            for item in page:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    continue
                title = _CATEGORIES.get(str(item.get("category")), "反馈")
                state = _STATES.get(str(item.get("status")), "")
                date = _time_label(item.get("created_at"))
                row = QListWidgetItem(f"{title}  {state}  {date}\n{str(item.get('preview') or '')[:64]}")
                row.setData(Qt.ItemDataRole.UserRole, item["id"])
                rows.addItem(row)
            next_offset = offset + len(page)
            more.setEnabled(result.get("has_more") is True and bool(page))
            if not rows.count():
                dialog.notice.setText("还没有提交过反馈。")

        fetch("list", {"offset": offset}, received)

    def show_detail(result):
        item = result.get("feedback")
        if not isinstance(item, dict):
            dialog.notice.setText("这条反馈无法读取。")
            return
        detail = QDialog(dialog)
        detail.setWindowTitle("反馈详情")
        detail.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        detail.resize(540, 440)
        box = QVBoxLayout(detail)
        status = _STATES.get(str(item.get("status")), "")
        box.addWidget(_label(f"{status}  {_time_label(item.get('created_at'))}"))
        description = QTextEdit()
        description.setReadOnly(True)
        explanation = str(item.get("content") or "")[:5000]
        if item.get("resolution"):
            explanation += f"\n\n处理结果\n{str(item['resolution'])[:2000]}"
        description.setPlainText(explanation)
        box.addWidget(description)
        previews = QHBoxLayout()
        if isinstance(item.get("images"), list):
            for encoded in item["images"][:3]:
                try:
                    pixmap = _preview(_image_bytes(encoded), 140)
                except _UserError:
                    continue
                if not pixmap.isNull():
                    image = QLabel()
                    image.setPixmap(pixmap)
                    previews.addWidget(image)
        box.addLayout(previews)
        detail.open()

    def open_selected():
        selected = rows.currentItem()
        if selected is not None:
            fetch("detail", {"id": selected.data(Qt.ItemDataRole.UserRole)}, show_detail)

    def choose_images():
        selected, _ = QFileDialog.getOpenFileNames(dialog, "选择反馈图片", "", "图片 (*.png *.jpg *.jpeg *.webp)")
        if len(selected) > 3:
            dialog.notice.setText("最多可附三张照片。")
        elif selected:
            paths[:] = selected
            files_status.setText("已选择 " + "、".join(Path(path).name for path in paths))
            dialog.notice.clear()

    def clear_images():
        paths.clear()
        files_status.setText("未附图片")

    def send():
        nonlocal requested
        explanation = content.toPlainText().strip()
        if not 1 <= len(explanation) <= 5000 or "\x00" in explanation:
            dialog.notice.setText("请填写 1 至 5000 个字的反馈。")
            return
        try:
            images = [_feedback_image(path) for path in paths]
        except (OSError, _UserError):
            dialog.notice.setText("图片无法读取。请使用不超过 2 MB 的 PNG、JPEG 或 WebP 图片。")
            return
        payload = {"category": category.currentData(), "content": explanation, "images": images}
        # A retry after a lost response must reuse the same submission id.
        if requested is None or requested[0] != payload:
            requested = payload, uuid.uuid4().hex
        identifier = requested[1]

        def sent(result):
            nonlocal requested
            record = result.get("feedback")
            if not isinstance(record, dict) or record.get("request_id") != identifier:
                dialog.notice.setText("尚未收到提交确认，请重试。")
                return
            requested = None
            content.clear()
            clear_images()
            tabs.setCurrentWidget(history)
            load_page(True)

        fetch("submit", dict(payload, request_id=identifier), sent, "正在提交…")

    refresh.clicked.connect(lambda: load_page(True))
    more.clicked.connect(lambda: load_page(False))
    rows.currentItemChanged.connect(lambda selected, _old: view.setEnabled(selected is not None))
    rows.itemDoubleClicked.connect(open_selected)
    view.clicked.connect(open_selected)
    choose.clicked.connect(choose_images)
    clear.clicked.connect(clear_images)
    submit.clicked.connect(send)
    dialog.open()
    load_page(True)
    return dialog
