"""Windows UI for JIMI's transient peer-to-peer TLS relay."""

import base64
import ctypes
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import io
from pathlib import Path
from queue import Empty, Full, Queue
import re
import secrets
import struct
import sys
import threading
import time
from uuid import uuid4

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QImage, QKeySequence, QPixmap
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QVBoxLayout)


_PHOTO_ID = "JIMI ephemeral photo peer v1"
_MAGIC = b"JSC1"
_CHUNK = 16384
_TEXT = 8192
_PHOTO = 1024 * 1024
_ID = re.compile(r"[0-9a-f]{32}\Z")


class _RelayFailure(OSError):
    def __init__(self, code):
        super().__init__("Private relay request failed")
        self.code = code


def _valid_account(value):
    if not isinstance(value, str) or not value or re.search(r"[\x00-\x1f\x7f-\x9f]", value):
        return False
    try:
        return len(value.encode("utf-8")) <= 128 and len(value.encode("utf-16-le")) <= 128
    except UnicodeEncodeError:
        return False


def _wipe(data):
    if isinstance(data, bytearray):
        data[:] = b"\0" * len(data)


def _digest(domain, *parts):
    result = sha256(domain.encode("ascii"))
    for part in parts:
        result.update(struct.pack("!I", len(part)))
        result.update(part)
    return result.digest()


def _new_tls(initiator):
    # OpenSSL's memory BIO and cryptography objects never create a key or PEM file.
    from OpenSSL import SSL
    from cryptography import x509
    from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, _PHOTO_ID)])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now)
        .not_valid_after(now + timedelta(days=1)).sign(key, hashes.SHA256())
    )

    def trust(_connection, peer, error, depth, _preverified):
        if depth != 0 or error not in (0, 9, 10, 18):  # Ephemeral certs use the SAS as their identity check.
            return False
        try:
            actual = peer.to_cryptography()
            public_key = actual.public_key()
            actual.verify_directly_issued_by(actual)
            return isinstance(public_key, ec.EllipticCurvePublicKey) and isinstance(public_key.curve, ec.SECP256R1)
        except (TypeError, ValueError, InvalidSignature, UnsupportedAlgorithm):
            return False

    context = SSL.Context(SSL.TLS_METHOD)
    context.set_min_proto_version(SSL.TLS1_2_VERSION)
    context.set_options(SSL.OP_NO_TICKET | SSL.OP_NO_RENEGOTIATION)
    context.set_session_cache_mode(SSL.SESS_CACHE_OFF)
    context.set_verify(SSL.VERIFY_PEER | SSL.VERIFY_FAIL_IF_NO_PEER_CERT, trust)
    context.use_certificate(certificate)
    context.use_privatekey(key)
    context.check_privatekey()
    connection = SSL.Connection(context, None)
    (connection.set_connect_state if initiator else connection.set_accept_state)()
    return connection, certificate, SSL


class _Session:
    def __init__(self, post, publish, owner, peer, identifier, initiator):
        self.post, self.publish = post, publish
        self.owner, self.peer, self.identifier, self.initiator = owner, peer, identifier, initiator
        self.stop = threading.Event()
        self.intent = threading.Event()
        self.ready = threading.Event()
        self.queue = Queue(maxsize=8)
        self.input = bytearray()
        self.output = None
        self.confirmed = False
        self.photos = False
        self.incoming_consent = False
        self.read_index = self.write_index = 0
        self._unavailable_since = None
        self.tls = self.ssl = None

    def tell(self, phase, value=None):
        self.publish(self, phase, value)

    def relay(self, route, **payload):
        if self.stop.is_set():
            raise InterruptedError
        return self.post(route, session=self.identifier, **payload)

    def step(self, deadline):
        if self.stop.is_set():
            raise InterruptedError
        if time.monotonic() > deadline:
            raise TimeoutError
        progress = False
        try:
            if self.output is None:
                try:
                    self.output = self.tls.bio_read(_CHUNK)
                except self.ssl.WantReadError:
                    pass
            if self.output is not None:
                try:
                    result = self.relay("write", index=self.write_index,
                                        data=base64.b64encode(self.output).decode("ascii"))
                    if result.get("next") != self.write_index + 1:
                        raise OSError("Invalid relay acknowledgement")
                    self.write_index += 1
                    self.output = None
                    progress = True
                except _RelayFailure as exc:
                    if exc.code != 429:
                        raise
                    # Read the other direction while its bounded pipe is full.
            reply = self.relay("read", index=self.read_index)
            data = reply.get("data")
            if reply.get("index") != self.read_index or not isinstance(data, str) or len(data) > 21848:
                raise OSError("Invalid relay chunk")
            if data:
                chunk = base64.b64decode(data, validate=True)
                if not 0 < len(chunk) <= _CHUNK:
                    raise OSError("Invalid relay chunk length")
                self.tls.bio_write(chunk)
                self.read_index += 1
                progress = True
            self._unavailable_since = None
        except _RelayFailure as exc:
            if exc.code != 429 and exc.code < 500:
                raise
            now = time.monotonic()
            if self._unavailable_since is None:
                self._unavailable_since = now
            elif now - self._unavailable_since > 12:
                raise
        if not progress:
            self.stop.wait(.035 if not self.ready.is_set() else .25)

    def send(self, data, deadline):
        offset = 0
        while offset < len(data):
            try:
                offset += self.tls.send(memoryview(data)[offset:offset + _CHUNK])
            except (self.ssl.WantReadError, self.ssl.WantWriteError):
                pass
            self.step(deadline)

    def receive(self, size, deadline):
        while not self.stop.is_set():
            try:
                return self.tls.recv(size)
            except (self.ssl.WantReadError, self.ssl.WantWriteError):
                self.step(deadline)
        raise InterruptedError

    def exact(self, size, deadline):
        value = bytearray()
        while len(value) < size:
            chunk = self.receive(size - len(value), deadline)
            if not chunk:
                raise OSError("Peer closed")
            value.extend(chunk)
        return value

    def hello(self, deadline):
        def pack(account):
            raw = account.encode("utf-8")
            return struct.pack("!H", len(raw)) + raw

        def unpack():
            size = struct.unpack("!H", self.exact(2, deadline))[0]
            if not 0 < size <= 128:
                raise ValueError("Invalid peer account")
            return self.exact(size, deadline).decode("utf-8")

        message = _MAGIC + pack(self.owner) + pack(self.peer)
        if self.initiator:
            self.send(message, deadline)
        if self.exact(4, deadline) != _MAGIC or unpack() != self.peer or unpack() != self.owner:
            raise ValueError("Peer identity mismatch")
        if not self.initiator:
            self.send(message, deadline)

    def compare(self, certificate, deadline):
        from cryptography.hazmat.primitives.serialization import Encoding
        other = self.tls.get_peer_certificate(as_cryptography=True)
        if other is None:
            raise ValueError("Peer certificate missing")
        one, two = certificate.public_bytes(Encoding.DER), other.public_bytes(Encoding.DER)
        a, b = self.owner.encode(), self.peer.encode()
        if not self.initiator:
            one, two, a, b = two, one, b, a
        binding = _digest("jimi.private.sas.v1", one, two, a, b)
        role, remote_role = ("initiator", "recipient") if self.initiator else ("recipient", "initiator")
        nonce = bytearray(secrets.token_bytes(32))
        theirs = None
        try:
            self.send(_digest(role, binding, nonce), deadline)
            commitment = self.exact(32, deadline)
            self.send(nonce, deadline)
            theirs = self.exact(32, deadline)
            if not hmac.compare_digest(commitment, _digest(remote_role, binding, theirs)):
                raise ValueError("Peer commitment mismatch")
            local, remote = (nonce, theirs) if self.initiator else (theirs, nonce)
            code = _digest("compare", binding, local, remote)[:6].hex().upper()
            return "-".join(code[index:index + 4] for index in (0, 4, 8))
        finally:
            _wipe(nonce)
            _wipe(theirs)

    def messages(self):
        deadline = time.monotonic() + 90
        remote = False
        events = []
        while not self.stop.is_set():
            if not self.confirmed and self.intent.is_set():
                self.send(b"\x01", deadline)
                self.confirmed = True
            if remote and self.confirmed and not self.ready.is_set():
                self.ready.set()
                self.tell("ready", self.photos)
            now = time.monotonic()
            if not self.ready.is_set() and now > deadline:
                raise TimeoutError
            if self.ready.is_set():
                try:
                    frame, echoed = self.queue.get_nowait()
                except Empty:
                    pass
                else:
                    try:
                        self.send(frame, now + 30)
                        self.tell("sent", echoed)
                        echoed = None
                    finally:
                        _wipe(frame)
                        _wipe(echoed)
            # Read whatever OpenSSL has after a single bidirectional relay step.
            self.step(time.monotonic() + 12)
            try:
                self.input.extend(self.tls.recv(_CHUNK))
            except (self.ssl.WantReadError, self.ssl.WantWriteError):
                continue
            while self.input:
                tag = self.input[0]
                if tag == 1 and not remote:
                    remote = True
                    del self.input[0]
                    continue
                if tag not in (2, 3) or not (remote and self.confirmed) or (tag == 3 and not self.photos):
                    raise ValueError("Unexpected private frame")
                header = 3 if tag == 2 else 5
                if len(self.input) < header:
                    break
                size = int.from_bytes(self.input[1:header], "big")
                if not 0 < size <= (_TEXT if tag == 2 else _PHOTO):
                    raise ValueError("Invalid private frame length")
                if len(self.input) < header + size:
                    break
                events = [stamp for stamp in events if now - stamp < 60]
                if len(events) >= 60:
                    raise ValueError("Private message rate limit")
                events.append(now)
                body = self.input[header:header + size]
                self.input[:header + size] = b"\0" * (header + size)
                del self.input[:header + size]
                try:
                    if tag == 2:
                        body.decode("utf-8")
                    elif not _jpeg(body):
                        raise ValueError("Invalid private photo")
                    self.tell("text" if tag == 2 else "photo", body)
                    body = None
                finally:
                    _wipe(body)

    def run(self):
        try:
            if self.initiator:
                state = self.relay("invite", peer=self.peer)
                until = time.monotonic() + 65
                while state.get("state") == "outgoing" and time.monotonic() < until and not self.stop.wait(.35):
                    state = self.post("poll")
            else:
                self.incoming_consent = True
                state = self.relay("accept")
            if (state.get("state"), state.get("session"), state.get("peer")) != ("accepted", self.identifier, self.peer):
                raise ValueError("Private chat invitation ended")
            self.tell("connecting")
            self.tls, certificate, self.ssl = _new_tls(self.initiator)
            until = time.monotonic() + 24
            while not self.stop.is_set():
                try:
                    self.tls.do_handshake()
                    break
                except (self.ssl.WantReadError, self.ssl.WantWriteError):
                    self.step(until)
            from cryptography.x509 import Name, NameAttribute
            from cryptography.x509.oid import NameOID
            other = self.tls.get_peer_certificate(as_cryptography=True)
            self.photos = other is not None and other.subject == Name([NameAttribute(NameOID.COMMON_NAME, _PHOTO_ID)])
            self.hello(until)
            self.tell("verify", self.compare(certificate, until))
            self.messages()
        except Exception:
            if not self.stop.is_set():
                self.tell("error")
        finally:
            self.stop.set()
            self.ready.clear()
            _wipe(self.input)
            self.input.clear()
            while not self.queue.empty():
                try:
                    frame, echoed = self.queue.get_nowait()
                    _wipe(frame)
                    _wipe(echoed)
                except Empty:
                    break
            self.tls = self.ssl = self.output = None
            if self.initiator or self.incoming_consent:
                try:
                    self.post("leave", session=self.identifier)
                except Exception:
                    pass
            self.tell("end")

    def enqueue(self, tag, payload):
        if self.stop.is_set() or not self.ready.is_set():
            return False
        length = len(payload)
        frame = bytearray([tag])
        frame.extend(length.to_bytes(2 if tag == 2 else 4, "big"))
        frame.extend(payload)
        try:
            self.queue.put_nowait((frame, bytearray(payload)))
            return True
        except Full:
            _wipe(frame)
            return False


def _jpeg(data):
    return len(data) >= 4 and data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9"


def _protect(dialog):
    if sys.platform != "win32":
        return False
    try:
        api = ctypes.WinDLL("user32", use_last_error=True)
        set_affinity = api.SetWindowDisplayAffinity
        get_affinity = api.GetWindowDisplayAffinity
    except (OSError, AttributeError):
        return False
    set_affinity.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    set_affinity.restype = ctypes.c_int
    get_affinity.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
    get_affinity.restype = ctypes.c_int
    hwnd = int(dialog.winId())
    level = ctypes.c_uint32()
    return bool(set_affinity(hwnd, 0x11) and get_affinity(hwnd, ctypes.byref(level)) and level.value == 0x11)


class _PrivateInput(QLineEdit):
    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Copy) or event.matches(QKeySequence.StandardKey.Cut):
            event.accept()
        else:
            super().keyPressEvent(event)


class _PrivateDialog(QDialog):
    def __init__(self, controller, session):
        super().__init__(controller.parent())
        self.controller, self.session = controller, session
        self.setWindowTitle("临时加密聊天")
        self.resize(560, 600)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setModal(False)
        self.finished.connect(self._finished)
        layout = QVBoxLayout(self)
        self.status = QLabel(self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.code = QLabel(self)
        self.code.setTextFormat(Qt.TextFormat.PlainText)
        self.code.setStyleSheet("font-size: 23px; font-weight: 700; padding: 8px")
        layout.addWidget(self.code)
        self.confirm = QPushButton("安全码一致", self)
        self.confirm.clicked.connect(self._confirm)
        layout.addWidget(self.confirm)
        watermark = QLabel(f"临时加密聊天   ·   {controller.name}   ·   {controller.owner}", self)
        watermark.setTextFormat(Qt.TextFormat.PlainText)
        watermark.setStyleSheet("color: palette(mid); padding: 6px")
        layout.addWidget(watermark)
        self.history = QListWidget(self)
        self.history.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.history.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.history.itemDoubleClicked.connect(self._show_image)
        self.history.setWordWrap(True)
        layout.addWidget(self.history, 1)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.photo_view = QLabel(self.scroll)
        self.photo_view.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.scroll.setWidget(self.photo_view)
        layout.addWidget(self.scroll)
        self.back = QPushButton("返回聊天", self)
        self.back.clicked.connect(self._hide_image)
        layout.addWidget(self.back)
        bar = QHBoxLayout()
        self.message = _PrivateInput(self)
        self.message.setPlaceholderText("输入临时消息")
        self.message.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.message.setDragEnabled(False)
        self.message.setMaxLength(_TEXT)
        self.message.returnPressed.connect(self._send)
        self.send = QPushButton("发送", self)
        self.send.clicked.connect(self._send)
        self.photo = QPushButton("照片", self)
        self.photo.clicked.connect(self._choose_photo)
        self.leave = QPushButton("退出密聊", self)
        self.leave.clicked.connect(self.close)
        for widget in (self.message, self.send, self.photo, self.leave):
            bar.addWidget(widget)
        layout.addLayout(bar)
        self._phase = "waiting"
        self._hide_image()
        self.phase("waiting")

    def _finished(self):
        self.history.clear()
        self.photo_view.clear()
        self.message.setText("")
        self.code.clear()
        self.session.stop.set()

    def phase(self, phase, value=None):
        self._phase = phase
        peer = self.session.peer
        labels = {
            "waiting": f"正在等待 {peer} 同意邀请…",
            "connecting": "正在建立加密连接…",
            "verify": f"请通过可信渠道和 {peer} 核对安全码。双方确认前无法收发消息。",
            "confirmed": "已确认，正在等待好友确认安全码…",
            "ready": f"与 {peer} 的临时加密聊天已建立。退出后清除本窗口中的聊天记录。",
        }
        self.status.setText(labels[phase])
        self.code.setText(value if phase == "verify" else "")
        self.confirm.setVisible(phase == "verify")
        self.history.setVisible(phase == "ready")
        self.message.setVisible(phase == "ready")
        self.send.setVisible(phase == "ready")
        self.photo.setVisible(phase == "ready" and value is True)

    def _confirm(self):
        if self._phase == "verify":
            self.session.intent.set()
            self.phase("confirmed")

    def _send(self):
        value = bytearray(self.message.text().encode("utf-8"))
        try:
            if value and len(value) <= _TEXT and self.session.enqueue(2, value):
                self.message.setText("")
        finally:
            _wipe(value)

    def _choose_photo(self):
        # Use the non-native chooser so its top-level window inherits capture protection.
        chooser = QFileDialog(self, "选择图片")
        chooser.setOption(QFileDialog.Option.DontUseNativeDialog, True)
        chooser.setNameFilter("图片 (*.jpg *.jpeg *.png *.webp)")
        if not _protect(chooser) or not chooser.exec():
            return
        files = chooser.selectedFiles()
        if not files or self.session.stop.is_set():
            return
        from PIL import Image, ImageOps
        value = None
        try:
            path = Path(files[0])
            if path.stat().st_size > 24 * 1024 * 1024:
                raise ValueError
            with Image.open(path) as source:
                if source.width * source.height > 32_000_000:
                    raise ValueError
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((2600, 2600), Image.Resampling.LANCZOS)
                for quality in (88, 76, 62):
                    stream = io.BytesIO()
                    image.save(stream, format="JPEG", quality=quality)
                    value = bytearray(stream.getbuffer())
                    if len(value) <= _PHOTO:
                        if self.session.enqueue(3, value):
                            return
                        break
                    _wipe(value)
            self.status.setText("图片暂时无法发送，请缩小图片或稍后再试。")
        except (OSError, ValueError, Image.DecompressionBombError):
            self.status.setText("无法读取图片或图片尺寸过大。")
        finally:
            _wipe(value)

    def add(self, data, mine, photo=False):
        if self.history.count() >= 120:
            self.history.takeItem(0)
        prefix = "我" if mine else self.session.peer
        item = QListWidgetItem()
        if photo:
            from PIL import Image
            try:
                with Image.open(io.BytesIO(data)) as image:
                    if image.width * image.height > 16_000_000:
                        raise ValueError
                decoded = QImage.fromData(data, "JPEG")
            except (OSError, ValueError, Image.DecompressionBombError):
                return
            if decoded.isNull():
                return
            item.setText(f"{prefix}：图片（双击查看）")
            item.setData(Qt.ItemDataRole.UserRole, bytes(data))
            thumb = decoded.scaled(96, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            item.setIcon(QIcon(QPixmap.fromImage(thumb)))
            # Long images stay in memory only. Limit total decoded allocations per window.
            images = [self.history.item(index) for index in range(self.history.count())
                      if self.history.item(index).data(Qt.ItemDataRole.UserRole) is not None]
            while len(images) >= 6:
                old = images.pop(0)
                self.history.takeItem(self.history.row(old))
        else:
            item.setText(f"{prefix}：{data.decode('utf-8')}")
        self.history.addItem(item)
        self.history.scrollToBottom()

    def _show_image(self, item):
        raw = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(raw, bytes):
            image = QImage.fromData(raw, "JPEG")
            if image.isNull():
                return
            self.history.hide()
            self.scroll.show()
            self.back.show()
            width = max(1, min(1440, self.scroll.viewport().width() - 12, 12000 * image.width() // image.height()))
            pixmap = QPixmap.fromImage(image.scaledToWidth(
                width, Qt.TransformationMode.SmoothTransformation))
            self.photo_view.setPixmap(pixmap)
            self.photo_view.setMinimumSize(pixmap.size())
            self.scroll.verticalScrollBar().setValue(0)

    def _hide_image(self):
        self.photo_view.clear()
        self.photo_view.setMinimumSize(0, 0)
        self.scroll.hide()
        self.back.hide()
        self.history.setVisible(self._phase == "ready")


class PrivateChatController(QObject):
    """One foreground Windows private-chat endpoint for a logged-in account."""

    _delivery = Signal(object, str, object)

    def __init__(self, parent, phone, request, token, *, name="", eligible=None, enabled=None):
        super().__init__(parent)
        self.owner, self.name = phone, name
        self._request = request
        self._token = token if isinstance(token, str) and 0 < len(token) <= 2048 else ""
        self._eligible = eligible or (lambda _peer: True)
        self._enabled = enabled or (lambda: True)
        self._device = uuid4().hex
        self._session = None
        self._dialog = None
        self._prompt = None
        self._closed = False
        self._polling = False
        self._declined = ""
        self._delivery.connect(self._handle)
        self._timer = QTimer(self)
        self._timer.setInterval(2600)
        self._timer.timeout.connect(self._poll)
        if self._token and _valid_account(phone) and self._supported():
            self._timer.start()

    @staticmethod
    def _supported():
        try:
            from OpenSSL import SSL
            return sys.platform == "win32" and hasattr(SSL, "TLS1_2_VERSION")
        except (ImportError, OSError, AttributeError, ValueError):
            return False

    def _post(self, route, **payload):
        reply = self._request("POST", "/api/private_chat/" + route,
                              json={"phone": self.owner, "device": self._device, **payload},
                              headers={"Authorization": "Bearer " + self._token,
                                       "Cache-Control": "no-store"}, timeout=(4, 5))
        if reply.status_code != 200:
            raise _RelayFailure(reply.status_code)
        result = reply.json()
        if not isinstance(result, dict) or result.get("status") != "success":
            raise _RelayFailure(502)
        return result

    def _emit(self, session, phase, data=None):
        try:
            self._delivery.emit(session, phase, data)
        except RuntimeError:
            _wipe(data)

    def _poll(self):
        if self._closed or self._polling:
            return
        if not self._enabled():
            if self._dialog is not None:
                self._dialog.close()
            if self._prompt is not None:
                self._prompt.close()
            return
        if self._session is not None:
            return
        self._polling = True

        def work():
            try:
                reply = self._post("poll")
            except Exception:
                reply = None
            self._emit(None, "polled", reply)

        threading.Thread(target=work, daemon=True).start()

    def _handle(self, session, phase, data):
        if self._closed:
            _wipe(data)
            return
        if phase == "polled":
            self._polling = False
            if (self._session is not None or self._prompt is not None or not data
                    or not self._enabled() or data.get("state") != "incoming"):
                return
            peer, identifier = data.get("peer"), data.get("session")
            if (not _valid_account(peer) or peer == self.owner or not self._eligible(peer)
                    or not isinstance(identifier, str) or not _ID.fullmatch(identifier)
                    or identifier == self._declined):
                return
            self._ask(peer, identifier)
            return
        if self._session is not session:
            _wipe(data)
            return
        if phase == "end":
            dialog = self._dialog
            self._dialog = self._session = None
            if dialog is not None:
                dialog.close()
            return
        if self._dialog is None or session.stop.is_set():
            _wipe(data)
        elif phase in ("connecting", "verify", "ready"):
            self._dialog.phase(phase, data)
        elif phase in ("text", "photo", "sent"):
            try:
                self._dialog.add(data, phase == "sent", phase == "photo" or (phase == "sent" and _jpeg(data)))
            finally:
                _wipe(data)
        elif phase == "error":
            self._dialog.status.setText("加密连接已结束，临时消息已清除。")

    def _ask(self, peer, identifier):
        dialog = QMessageBox(self.parent())
        dialog.setWindowTitle("临时加密聊天")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(f"{peer} 邀请你进行临时加密聊天。")
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._prompt = dialog

        def chosen(code):
            self._prompt = None
            self._declined = identifier
            if code == QMessageBox.StandardButton.Yes and not self._closed and self._enabled():
                self._open(peer, identifier, False)
            elif code == QMessageBox.StandardButton.No and not self._closed:
                def leave():
                    try:
                        self._post("leave", session=identifier)
                    except Exception:
                        pass
                threading.Thread(target=leave, daemon=True).start()

        dialog.finished.connect(chosen)
        if _protect(dialog):
            dialog.show()
        else:
            self._declined = identifier
            dialog.deleteLater()
            self._prompt = None

    def _open(self, peer, identifier, initiator):
        if self._session is not None:
            return
        session = _Session(self._post, self._emit, self.owner, peer, identifier, initiator)
        dialog = _PrivateDialog(self, session)
        dialog.finished.connect(lambda: self._detach(dialog))
        if not _protect(dialog):
            dialog.deleteLater()
            QMessageBox.information(self.parent(), "临时加密聊天", "当前 Windows 窗口无法启用截图保护。")
            return
        self._session, self._dialog = session, dialog
        dialog.show()
        threading.Thread(target=session.run, daemon=True).start()

    def _detach(self, dialog):
        # 对话框关闭信号可能晚于下一次邀请到达。只解除发出信号的窗口，
        # 不能因为上一场密聊收尾而清空新窗口的引用。
        if self._dialog is dialog:
            self._dialog = None

    def start(self, peer):
        if self._closed or not self._enabled() or not _valid_account(peer) or peer == self.owner or not self._eligible(peer):
            return
        if not self._token or not _valid_account(self.owner):
            QMessageBox.information(self.parent(), "临时加密聊天", "请重新登录后开启临时加密聊天。")
        elif not self._supported():
            QMessageBox.information(self.parent(), "临时加密聊天", "当前电脑缺少 Windows 加密聊天组件。")
        else:
            self._open(peer, uuid4().hex, True)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        if self._session is not None:
            self._session.stop.set()
        if self._dialog is not None:
            self._dialog.close()
        if self._prompt is not None:
            self._prompt.close()
        self.deleteLater()
