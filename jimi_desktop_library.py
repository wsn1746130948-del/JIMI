"""Account-local Windows search favorites and web search preferences."""

from __future__ import annotations

import hashlib
from pathlib import Path
from threading import RLock
from urllib.parse import urlencode, urlsplit

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)

from jimi_update_client import atomic_json, read_json


_ENGINES = (("baidu", "百度"), ("bing", "必应"))
_ENGINE_IDS = frozenset(key for key, _ in _ENGINES)
_MAX_FAVORITES = 256
_MAX_URL = 4096
_STORAGE_LOCK = RLock()


def _valid_url(value):
    if not isinstance(value, str) or not 0 < len(value) <= _MAX_URL:
        return ""
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value) or "\\" in value:
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username is not None:
            return ""
        parsed.port  # Reject ports that the browser could interpret differently.
        return value
    except ValueError:
        return ""


class DesktopLibrary:
    # 本地收藏和搜索引擎共用一份按账号区分的文件。scope 仅用于定位文件，
    # 不作登录凭据。新增字段要在 _read 中处理缺省值，否则读旧版后再写可能丢字段。
    def __init__(self, data_root, account):
        if not str(account or "").strip():
            raise ValueError("请先登录")
        self.scope = hashlib.sha256(str(account).strip().encode("utf-8")).hexdigest()
        self._path = Path(data_root) / "desktop-library" / f"{self.scope}.json"

    def _read(self):
        value = read_json(self._path, default={}, limit=5 * 1024 * 1024)
        if not isinstance(value, dict):
            value = {}
        engine = value.get("engine")
        rows = value.get("favorites")
        favorites = {}
        if isinstance(rows, list):
            for item in rows[:_MAX_FAVORITES]:
                if isinstance(item, dict) and (url := _valid_url(item.get("url"))):
                    favorites.setdefault(url, str(item.get("title") or url)[:200])
        return {
            "engine": engine if isinstance(engine, str) and engine in _ENGINE_IDS else "baidu",
            "favorites": [{"title": title, "url": url} for url, title in favorites.items()],
        }

    def favorites(self):
        with _STORAGE_LOCK:
            return self._read()["favorites"]

    def add_favorite(self, title, url):
        if not _valid_url(url):
            raise ValueError("只能收藏有效的 HTTP 或 HTTPS 链接")
        with _STORAGE_LOCK:
            data = self._read()
            rows = data["favorites"]
            if any(row["url"] == url for row in rows):
                return False
            if len(rows) >= _MAX_FAVORITES:
                raise ValueError("收藏已满，请先移除一些旧收藏")
            rows.insert(0, {"title": str(title or "").strip()[:200] or url[:200], "url": url})
            atomic_json(self._path, data)
        return True

    def remove_favorite(self, url):
        with _STORAGE_LOCK:
            data = self._read()
            rows = [row for row in data["favorites"] if row["url"] != url]
            if len(rows) == len(data["favorites"]):
                return False
            data["favorites"] = rows
            atomic_json(self._path, data)
        return True

    def engine(self):
        with _STORAGE_LOCK:
            return self._read()["engine"]

    def set_engine(self, engine):
        if engine not in _ENGINE_IDS:
            raise ValueError("未知的搜索引擎")
        with _STORAGE_LOCK:
            data = self._read()
            if data["engine"] != engine:
                data["engine"] = engine
                atomic_json(self._path, data)

    def search_url(self, query):
        if not isinstance(query, str) or not query.strip() or len(query) > 4096:
            raise ValueError("请输入搜索内容（最多 4096 个字符）")
        if self.engine() == "bing":
            return "https://cn.bing.com/search?" + urlencode({"q": query.strip()})
        return "https://www.baidu.com/s?" + urlencode({"wd": query.strip()})

    def _dialog(self, parent, name, title):
        object_name = f"jimi-desktop-{name}-{self.scope}"
        existing = parent.findChild(QDialog, object_name)
        if existing is not None and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            return existing, None
        dialog = QDialog(parent)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle(title)
        dialog.setObjectName(object_name)
        layout = QVBoxLayout(dialog)
        return dialog, layout

    def show_favorites(self, parent, *, still_current=None):
        dialog, layout = self._dialog(parent, "favorites", "搜索收藏")
        if layout is None:
            return dialog
        dialog.resize(530, 360)
        items = QListWidget(dialog)
        layout.addWidget(items, 1)
        status = QLabel(dialog)
        status.setTextFormat(Qt.TextFormat.PlainText)
        status.setWordWrap(True)
        layout.addWidget(status)
        buttons = QHBoxLayout()
        open_button = QPushButton("在浏览器打开", dialog)
        delete_button = QPushButton("移除收藏", dialog)
        close_button = QPushButton("关闭", dialog)
        buttons.addWidget(open_button)
        buttons.addWidget(delete_button)
        buttons.addStretch()
        buttons.addWidget(close_button)
        layout.addLayout(buttons)

        def current():
            if still_current is not None and not still_current():
                dialog.close()
                return ""
            item = items.currentItem()
            return item.data(Qt.ItemDataRole.UserRole) if item else ""

        def select():
            url = current()
            open_button.setEnabled(bool(url))
            delete_button.setEnabled(bool(url))
            status.setText(url or ("暂无收藏" if items.count() == 0 else ""))

        def refresh():
            items.clear()
            for row in self.favorites():
                item = QListWidgetItem(row["title"], items)
                item.setData(Qt.ItemDataRole.UserRole, row["url"])
            if items.count():
                items.setCurrentRow(0)
            select()

        def open_selected():
            if (url := _valid_url(current())):
                if not QDesktopServices.openUrl(QUrl(url, QUrl.ParsingMode.StrictMode)):
                    status.setText("无法打开默认浏览器")

        def delete_selected():
            if not (url := current()):
                return
            try:
                self.remove_favorite(url)
            except OSError:
                status.setText("无法保存收藏，请检查 Windows 存储权限")
            else:
                refresh()

        items.itemSelectionChanged.connect(select)
        items.itemDoubleClicked.connect(open_selected)
        open_button.clicked.connect(open_selected)
        delete_button.clicked.connect(delete_selected)
        close_button.clicked.connect(dialog.close)
        refresh()
        dialog.show()
        return dialog

    def show_search_preferences(self, parent, *, still_current=None):
        dialog, layout = self._dialog(parent, "search-preferences", "搜索偏好")
        if layout is None:
            return dialog
        dialog.resize(370, 155)
        layout.addWidget(QLabel("默认联网搜索引擎", dialog))
        selector = QComboBox(dialog)
        for key, label in _ENGINES:
            selector.addItem(label, key)
        selector.setCurrentIndex(selector.findData(self.engine()))
        layout.addWidget(selector)
        status = QLabel(dialog)
        layout.addWidget(status)
        save = QPushButton("保存", dialog)
        layout.addWidget(save)

        def apply():
            if still_current is not None and not still_current():
                dialog.close()
                return
            try:
                self.set_engine(selector.currentData())
            except OSError:
                status.setText("无法保存搜索偏好，请检查 Windows 存储权限")
            else:
                dialog.accept()

        save.clicked.connect(apply)
        dialog.show()
        return dialog
