"""Run a verified JIMI HTML package in an account-scoped Windows WebEngine profile."""

import hashlib
import json
import mimetypes
from pathlib import Path
import re
import threading
import time

from PySide6.QtCore import QByteArray, QBuffer, QFile, QIODevice, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import (QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings, QWebEngineUrlRequestInterceptor,
                                    QWebEngineUrlRequestJob, QWebEngineUrlScheme, QWebEngineUrlSchemeHandler)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout

from jimi_functions_client import FunctionLibrary
from jimi_functions_protocol import FUNCTION_CATALOG_PATH, FUNCTION_PERMISSIONS, SDK_METHOD_PERMISSIONS, package_path
from jimi_update_boot import public_key
from jimi_update_client import atomic_json, read_json


_SCHEME = "jimi-function"
_HOST = "package"
_METHODS = {"account.get", "ui.appearance.get", "storage.get", "storage.set", "storage.remove", "personalization.get"}
_CSP = (b'<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="'
        b"default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        b"img-src 'self' data: blob:; font-src 'self' data:; media-src 'self' data: blob:; "
        b"connect-src 'self'; frame-src 'none'; worker-src 'none'; form-action 'none'; base-uri 'none'\x22>")
_SDK = """
(() => {
  if (window.JIMI) return;
  const channel = new Promise(resolve =>
    new QWebChannel(qt.webChannelTransport, c => resolve(c.objects.jimiHost)));
  let pending = 0;
  function invoke(method, params) {
    if (pending >= 8) return Promise.reject(Object.assign(new Error('请求过多'), {code: 'busy'}));
    let payload;
    try { payload = JSON.stringify({method, params}); }
    catch (error) { return Promise.reject(error); }
    pending++;
    return channel.then(host => new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(Object.assign(new Error('请求超时'), {code: 'timeout'})), 95000);
      host.invoke(payload, raw => {
        clearTimeout(timer);
        try {
          const response = JSON.parse(raw);
          if (response.ok) resolve(response.value);
          else reject(Object.assign(new Error(response.message), {code: response.code}));
        } catch (error) { reject(error); }
      });
    })).finally(() => pending--);
  }
  window.JIMI = Object.freeze({version: 1, request: (method, params = {}) => invoke(method, params)});
  channel.then(() => window.dispatchEvent(new Event('jimiready')));
})();
""".encode("utf-8")


def register_function_scheme():
    if QWebEngineUrlScheme.schemeByName(_SCHEME.encode()).name():
        return
    scheme = QWebEngineUrlScheme(_SCHEME.encode())
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    scheme.setFlags(QWebEngineUrlScheme.Flag.SecureScheme | QWebEngineUrlScheme.Flag.FetchApiAllowed)
    QWebEngineUrlScheme.registerScheme(scheme)


def _local(url):
    return url.scheme() == _SCHEME and url.host() == _HOST and not url.userInfo() and url.port() == -1


class _Requests(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        url = info.requestUrl()
        info.block(not (_local(url) or url.scheme() in {"data", "blob"}))


class _Package(QWebEngineUrlSchemeHandler):
    def __init__(self, directory, parent):
        super().__init__(parent)
        self.directory = Path(directory).resolve()

    def requestStarted(self, job):
        url = job.requestUrl()
        if not _local(url) or bytes(job.requestMethod()) != b"GET":
            job.fail(QWebEngineUrlRequestJob.Error.RequestDenied)
            return
        relative = url.path().removeprefix("/")
        try:
            if relative == "__jimi__/sdk.js":
                resource = QFile(":/qtwebchannel/qwebchannel.js")
                if not resource.open(QIODevice.OpenModeFlag.ReadOnly):
                    raise OSError("功能 SDK 组件缺失")
                data, mime = bytes(resource.readAll()) + b"\n" + _SDK, "text/javascript"
            else:
                path = self.directory / package_path(relative)
                if not path.resolve().is_relative_to(self.directory) or path.is_symlink() or path.stat().st_size > 8 * 1024 * 1024:
                    raise OSError("功能文件无效")
                mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                data = path.read_bytes()
                if mime == "text/html":
                    # Insert before any package script but after the doctype when present.
                    data = data.removeprefix(b"\xef\xbb\xbf")
                    doc = re.match(rb"\s*<!DOCTYPE\s+[^>]*>", data, re.I)
                    split = doc.end() if doc else 0
                    data = data[:split] + _CSP + data[split:]
        except (OSError, ValueError):
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        buffer = QBuffer(job)
        buffer.setData(QByteArray(data))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        job.reply(mime.encode(), buffer)


class _Page(QWebEnginePage):
    def acceptNavigationRequest(self, url, _kind, main_frame):
        return _local(url) and main_frame

    def createWindow(self, _kind):
        return None

    def chooseFiles(self, *_):
        return []


class _Bridge(QObject):
    recommendation_granted = Signal(bool)

    def __init__(self, dialog, spec, storage, account, appearance, current, personalization=None):
        super().__init__(dialog)
        self.dialog, self.spec, self.storage = dialog, spec, storage
        self.account, self.appearance, self.current = account, appearance, current
        self.personalization = personalization
        self.decisions = {}
        self.window = 0
        self.calls = 0
        self.prompting = False
        self.alive = True
        dialog.finished.connect(self._closed)

    def _closed(self, _result):
        self.alive = False
        self.decisions.clear()

    def revoke_recommendation(self):
        self.decisions["personalization.read"] = False
        self.recommendation_granted.emit(False)

    def _reply(self, payload):
        if not isinstance(payload, dict):
            return {"code": "INVALID_ARGUMENTS", "message": "参数无效"}
        method, params = payload["method"], payload.get("params", {})
        if not isinstance(method, str) or not isinstance(params, dict):
            return {"code": "INVALID_ARGUMENTS", "message": "参数无效"}
        declarations = set(self.spec["permissions"])
        if method == "capabilities":
            return {"ok": True, "value": {"sdk_version": 1, "permissions": sorted(declarations),
                             "methods": sorted(m for m in _METHODS if SDK_METHOD_PERMISSIONS[m] in declarations),
                             "scopes": {}}}
        if method == "runtime.close":
            QTimer.singleShot(0, self.dialog.close)
            return {"ok": True, "value": {}}
        permission = SDK_METHOD_PERMISSIONS.get(method)
        if permission not in declarations:
            return {"code": "permission_undeclared", "message": "功能未声明此权限"}
        if method not in _METHODS:
            return {"code": "DATA_UNAVAILABLE", "message": "Windows 版暂不提供此接口"}
        if permission not in self.decisions:
            self.prompting = True
            try:
                prompt = QMessageBox(self.dialog)
                prompt.setWindowTitle("功能权限")
                prompt.setTextFormat(Qt.TextFormat.PlainText)
                prompt.setText(f"是否允许「{self.spec['name']}」{FUNCTION_PERMISSIONS[permission]}？")
                if permission == "personalization.read":
                    prompt.setInformativeText("此功能可用最多 8 个兴趣标签为你推荐内容。你可以在本窗口撤回授权。")
                prompt.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                prompt.setDefaultButton(QMessageBox.StandardButton.No)
                allowed = prompt.exec() == QMessageBox.StandardButton.Yes
                prompt.deleteLater()
                if self.alive:
                    self.decisions[permission] = allowed
                    if permission == "personalization.read":
                        self.recommendation_granted.emit(allowed)
            finally:
                self.prompting = False
        if not self.alive or not self.current():
            return {"code": "closed", "message": "账号已切换"}
        if not self.decisions[permission]:
            return {"code": "permission_denied", "message": "用户未允许此权限"}
        return {"ok": True, "value": self._perform(method, params)}

    def _perform(self, method, params):
        # 此处负责执行已分发的方法。若扩展 SDK，同步检查 _reply 使用的 _METHODS、
        # 授权询问与关闭时撤销。personalization.get 只能返回宿主准备好的摘要，
        # 不能让网页传入账号、文件路径或任意查询条件来读取其他数据。
        if method == "personalization.get":
            if params:
                raise ValueError("此接口无需参数")
            return self.personalization() if self.personalization else {"interests": []}
        if method == "account.get":
            return dict(self.account)
        if method == "ui.appearance.get":
            return self.appearance()
        key = params.get("key")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", key):
            raise ValueError("存储键无效")
        state = read_json(self.storage, {})
        if not isinstance(state, dict):
            raise ValueError("功能存储无效")
        if method == "storage.get":
            return {"value": state.get(key)}
        if method == "storage.set":
            state[key] = params["value"]
        else:
            state.pop(key, None)
        if len(json.dumps(state, ensure_ascii=False).encode()) > 128 * 1024:
            raise ValueError("功能存储已满")
        atomic_json(self.storage, state)
        return {"ok": True}

    @Slot(str, result=str)
    def invoke(self, raw):
        now = int(time.monotonic())
        if now != self.window:
            self.window, self.calls = now, 0
        self.calls += 1
        if not self.alive or not self.current():
            response = {"code": "closed", "message": "功能会话已结束"}
        elif self.prompting or self.calls > 16:
            response = {"code": "busy", "message": "请求过多，请稍后重试"}
        else:
            try:
                if len(raw.encode()) > 16 * 1024:
                    raise ValueError("请求过大")
                response = self._reply(json.loads(raw))
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                response = {"code": "INVALID_ARGUMENTS", "message": "功能请求或存储无效"}
        return json.dumps(response, ensure_ascii=False)


def _run_package(parent, library, spec, account, appearance, current, on_open, personalization=None):
    dialog = QDialog(parent)
    dialog.setWindowTitle(spec["name"])
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.resize(1000, 680)
    layout = QVBoxLayout(dialog)
    toolbar = QHBoxLayout()
    close = QPushButton("返回")
    close.clicked.connect(dialog.close)
    toolbar.addWidget(close)
    toolbar.addStretch()
    layout.addLayout(toolbar)
    profile = QWebEngineProfile(dialog)
    interceptor = _Requests(profile)
    handler = _Package(spec["root"], profile)
    profile.setUrlRequestInterceptor(interceptor)
    profile.installUrlSchemeHandler(_SCHEME.encode(), handler)
    view = QWebEngineView(profile, dialog)
    page = _Page(profile, view)
    view.setPage(page)
    view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
    for attribute in (QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls,
                      QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls,
                      QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows):
        page.settings().setAttribute(attribute, False)
    page.settings().setUnknownUrlSchemePolicy(QWebEngineSettings.UnknownUrlSchemePolicy.DisallowUnknownUrlSchemes)
    page.permissionRequested.connect(lambda permission: permission.deny())
    profile.downloadRequested.connect(lambda download: download.cancel())
    channel = QWebChannel(page)
    bridge = _Bridge(dialog, spec, library.root / "storage" / f'{spec["id"]}.json',
                     account, appearance, current, personalization)
    if "personalization.read" in spec["permissions"]:
        revoke = QPushButton("撤回推荐数据授权", dialog)
        revoke.hide()
        revoke.clicked.connect(bridge.revoke_recommendation)
        bridge.recommendation_granted.connect(revoke.setVisible)
        toolbar.addWidget(revoke)
    channel.registerObject("jimiHost", bridge)
    page.setWebChannel(channel)
    restrict = QWebEngineScript()
    restrict.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    restrict.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    restrict.setRunsOnSubFrames(True)
    restrict.setSourceCode("""
        for (const name of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel']) {
            Object.defineProperty(globalThis, name, {value: undefined, writable: false, configurable: false});
        }
    """)
    page.scripts().insert(restrict)
    dialog.finished.connect(lambda *_: (page.setWebChannel(None), view.deleteLater()))
    layout.addWidget(view, 1)
    if on_open:
        def loaded(success):
            if success and current():
                view.loadFinished.disconnect(loaded)
                on_open(spec["name"], spec["id"])
        view.loadFinished.connect(loaded)
    view.setUrl(QUrl(f"{_SCHEME}://{_HOST}/{spec['entry']}"))
    dialog.show()
    return dialog


class _LibraryDialog(QDialog):
    result = Signal(object, object, object)

    def __init__(self, parent, library, request, account, appearance, current, on_open, personalization=None):
        super().__init__(parent)
        self.library, self.request, self.account, self.appearance, self.current = library, request, account, appearance, current
        self.on_open = on_open
        self.personalization = personalization
        self.setWindowTitle("功能管理")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(560, 460)
        layout = QVBoxLayout(self)
        self.list = QListWidget(self)
        self.status = QLabel("", self)
        self.status.setWordWrap(True)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.status)
        bar = QHBoxLayout()
        self.buttons = []
        for text, slot in (("刷新目录", self.refresh), ("下载", self.install), ("打开", self.open), ("卸载", self.remove)):
            button = QPushButton(text, self)
            button.clicked.connect(slot)
            bar.addWidget(button)
            self.buttons.append(button)
        layout.addLayout(bar)
        self.result.connect(self._completed)
        self.list.itemDoubleClicked.connect(lambda *_: self.open())
        self.render()

    def _selected(self):
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else ""

    def render(self):
        selected = self._selected()
        self.list.clear()
        installed = {row["id"]: row for row in self.library.installed(include_hidden=True)}
        rows = {row["id"]: row for row in self.library.catalog}
        for identifier, row in {**rows, **installed}.items():
            item = QListWidgetItem(f'{row["name"]}  ·  {row["version"]}' +
                                   ("   已下载" if identifier in installed else ""))
            item.setData(Qt.ItemDataRole.UserRole, identifier)
            self.list.addItem(item)
            if selected == identifier:
                self.list.setCurrentItem(item)

    def _work(self, fn, done, status):
        if not self.current() or not self.buttons[0].isEnabled():
            return
        for button in self.buttons:
            button.setEnabled(False)
        self.status.setText(status)

        def worker():
            try:
                data, error = fn(), ""
            except (OSError, ValueError, TypeError, RuntimeError, KeyError, AttributeError) as exc:
                data, error = None, str(exc)[:240] or "功能请求失败"
            try:
                self.result.emit(data, error, done)
            except RuntimeError:
                pass  # The window closed before the worker returned.

        threading.Thread(target=worker, daemon=True).start()

    def _completed(self, data, error, done):
        if not self.current():
            self.close()
            return
        for button in self.buttons:
            button.setEnabled(True)
        self.status.setText(error)
        if not error:
            done(data)

    def refresh(self):
        def fetch():
            reply = self.request("GET", FUNCTION_CATALOG_PATH)
            data = reply.json()
            if reply.status_code != 200 or data.get("status") != "success":
                raise RuntimeError("功能目录暂不可用")
            if self.current():
                self.library.apply_catalog(data["catalog"])
        self._work(fetch, lambda _: self.render(), "正在获取功能目录…")

    def install(self):
        if identifier := self._selected():
            self._work(lambda: self.library.install(identifier), lambda _: self.render(), "正在下载并校验…")

    def open(self):
        if identifier := self._selected():
            self._work(lambda: self.library.opening(identifier),
                       lambda spec: _run_package(self.parentWidget(), self.library, spec, self.account,
                                                 self.appearance, self.current, self.on_open,
                                                 self.personalization), "正在校验功能文件…")

    def remove(self):
        identifier = self._selected()
        if identifier and QMessageBox.question(self, "卸载功能", "卸载所选功能？",
                                               defaultButton=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self._work(lambda: self.library.remove(identifier, uninstall=True), lambda _: self.render(), "正在卸载…")


def show_desktop_functions(parent, root, server, request, account, *, current, appearance, on_open=None,
                           personalization=None):
    scope = hashlib.sha256(f'{server}\0{account["account"]}'.encode()).hexdigest()
    dialog = _LibraryDialog(parent, FunctionLibrary(root, scope, server, public_key()), request,
                            account, appearance, current, on_open, personalization)
    dialog.show()
    if not dialog.library.catalog:
        dialog.refresh()
    return dialog
