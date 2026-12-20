"""Bounded server execution and small, credential-safe diagnostic logs.

This module owns no database or account state. Runtime output stays beside the
server executable through the base directory supplied by the launcher.
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from functools import lru_cache
import math
from pathlib import Path
import socket
import sys
import threading
import time
import traceback
from typing import Any

from werkzeug.serving import ThreadedWSGIServer, WSGIRequestHandler


_LOGGER_NAME = "jimi.server.runtime"
_RESOURCE_KEYS = frozenset({
    "threads", "rss_bytes", "private_bytes", "monitor_images", "monitor_messages",
    "online_entries", "location_entries", "command_entries", "chat_db_bytes",
    "http_active", "http_peak", "http_rejected", "group_queue", "group_seen",
})
_BUSY_BODY = b"Server busy. Please retry shortly.\n"
_BUSY_DRAIN_SECONDS = 0.05
_BUSY_DRAIN_BYTES = 64 * 1024
_BUSY_RESPONSE = (
    b"HTTP/1.1 503 Service Unavailable\r\n"
    b"Connection: close\r\nRetry-After: 1\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n"
    + f"Content-Length: {len(_BUSY_BODY)}\r\n\r\n".encode("ascii")
    + _BUSY_BODY
)


# 只保留异常类别和栈位置，故意排除异常值、局部变量和请求内容。
def _exception_frames(info: tuple | None) -> str:
    if not info or not info[0]:
        return ""
    result = info[0].__name__
    for frame in traceback.extract_tb(info[2]):
        result += f"\n  {frame.filename}:{frame.lineno} in {frame.name}"
    return result


class _SafeFormatter(logging.Formatter):
    """Do not serialize request text, exception values, args or local variables."""

    # 日志事件与计数均使用白名单；外部库的 message/args 不直接序列化。
    def format(self, record: logging.LogRecord) -> str:
        event = getattr(record, "jimi_event", "server_log")
        # Only our fixed event names are emitted. Other libraries' messages may
        # contain URLs, response bodies or API keys, so ignore msg/args entirely.
        if event not in {
            "process_exception", "thread_exception", "tk_callback_exception",
            "http_request_exception", "http_handler_error", "http_start_failed",
            "resource_snapshot",
            "update_signing_not_ready", "gui_refresh_failed", "monitor_refresh_failed",
        }:
            event = "server_log"
        result = f"{self.formatTime(record)} {record.levelname} {event}"
        # 新增内存诊断指标时需要同时修改采样端和 _RESOURCE_KEYS。只接收非负整数，
        # 缺失字段不会自动补零。监控解析端应区分“没有采样”和“占用确实为零”。
        if event == "resource_snapshot":
            for name, value in sorted(getattr(record, "jimi_counts", {}).items()):
                if name in _RESOURCE_KEYS and type(value) is int and value >= 0:
                    result += f" {name}={value}"
        frames = (getattr(record, "jimi_safe_trace", "") if event != "server_log" else "")
        frames = frames or _exception_frames(record.exc_info)
        if frames:
            result += f" {frames}"
        return result


# 同目录日志采用固定轮转上限；重配时关闭旧句柄，避免每次初始化泄漏文件。
def configure_runtime_logging(base_dir: str | Path, *, app: Any = None) -> logging.Logger:
    """Use logs/server.log, limited to 2 MiB plus three rotated files.

    Optional Flask/Werkzeug errors use the same safe formatter. Calling this
    again closes our previous file handler rather than leaking open handles.
    """
    directory = Path(base_dir).resolve() / "logs"
    directory.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(_LOGGER_NAME)
    previous = tuple(logger.handlers)
    handler = RotatingFileHandler(directory / "server.log", maxBytes=2 * 1024 * 1024,
                                  backupCount=3, encoding="utf-8", delay=True)
    handler.setFormatter(_SafeFormatter())
    logger.handlers[:] = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False
    targets = [logging.getLogger("werkzeug")]
    if app is not None:
        targets.append(app.logger)
    for target in targets:
        target.handlers[:] = [handler]
        target.setLevel(logging.ERROR)
        target.propagate = False
    for old in previous:
        if old is not handler:
            old.close()
    return logger


# 交给 logging 前先脱敏栈，避免调用方另有控制台 handler 时打印异常敏感值。
def _report(logger: logging.Logger, event: str, info: tuple) -> None:
    frames = _exception_frames(info)
    # Sanitize before handing the event to logging, so even a caller's existing
    # console handler cannot accidentally print exception values via exc_info.
    logger.error("%s%s", event, f" {frames}" if frames else "",
                 extra={"jimi_event": event, "jimi_safe_trace": frames})


@lru_cache(maxsize=1)
# 缓存 Windows DLL 与结构定义，周期采样不重复创建这些运行时对象。
def _windows_memory_api():
    """Load DLL handles and the structure type once, not once per sample."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in (
                    "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                    "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                    "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        return kernel, psapi, Counters
    except (OSError, AttributeError, ImportError, ValueError):
        return None


# 读当前进程资源计数；平台不支持时省略指标，不影响服务器功能。
def _process_memory() -> dict[str, int]:
    """Windows process counters without psutil; unavailable platforms omit them."""
    try:
        import ctypes
        api = _windows_memory_api()
        if api is None:
            return {}
        kernel, psapi, Counters = api
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        if psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return {"rss_bytes": int(counters.WorkingSetSize), "private_bytes": int(counters.PrivateUsage)}
    except (OSError, AttributeError, ImportError, ValueError):
        pass
    return {}


# 调用者决定采样频率，模块不再创建监控线程；只接受固定名称非负整数。
def record_resource_snapshot(logger: logging.Logger, counts: dict[str, int] | None = None) -> None:
    """One caller-scheduled sample; log only approved counter names and integers."""
    safe = {name: value for name, value in (counts or {}).items()
            if name in _RESOURCE_KEYS and type(value) is int and value >= 0}
    safe.update(_process_memory())
    safe["threads"] = threading.active_count()
    # Fixed names and integer values also remain safe with a caller's console
    # handler. No account IDs, request content or dictionary repr is logged.
    display = " ".join(f"{name}={value}" for name, value in sorted(safe.items()))
    logger.info("resource_snapshot %s", display,
                extra={"jimi_event": "resource_snapshot", "jimi_counts": safe})


# 统一覆盖进程、线程及 Tk 未捕获异常出口，只记录安全诊断信息。
def install_exception_hooks(logger: logging.Logger, *, root: Any = None) -> None:
    """Capture uncaught process/thread/Tk errors without exception messages."""
    def process_error(kind, value, trace):
        _report(logger, "process_exception", (kind, value, trace))

    def thread_error(args):
        _report(logger, "thread_exception", (args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = process_error
    threading.excepthook = thread_error
    if root is not None:
        def callback_error(kind, value, trace):
            _report(logger, "tk_callback_exception", (kind, value, trace))
        root.report_callback_exception = callback_error


class _SafeRequestHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-") -> None:
        # URLs can contain user searches and credentials; no request access log.
        pass

    def log(self, kind: str, message: str, *args: Any) -> None:
        if kind == "error":
            _report(self.server.runtime_logger, "http_handler_error", sys.exc_info())


class BoundedThreadedWSGIServer(ThreadedWSGIServer):
    """Keep HTTP workers bounded; overload fails quickly rather than queueing RAM."""

    # 槽位限制约束本 HTTP 服务的同时处理数，不覆盖 AI、发布任务或 Tk 回调线程。
    # socket_timeout 是 socket I/O 超时，不是业务函数、数据库锁或外部 AI 调用的总执行期限。
    def __init__(self, host: str, port: int, app: Any, *, max_workers: int = 16,
                 socket_timeout: float = 30, logger: logging.Logger | None = None):
        if type(max_workers) is not int or not 1 <= max_workers <= 256:
            raise ValueError("max_workers must be an integer between 1 and 256")
        if (type(socket_timeout) not in (int, float) or not math.isfinite(socket_timeout)
                or not 0 < socket_timeout <= 120):
            raise ValueError("socket_timeout must be between 0 and 120 seconds")
        self._worker_slots = threading.BoundedSemaphore(max_workers)
        self._metrics_lock = threading.Lock()
        self._active_workers = self._peak_workers = self._rejected_requests = 0
        self.max_workers = max_workers
        self.socket_timeout = float(socket_timeout)
        self.runtime_logger = logger or logging.getLogger(_LOGGER_NAME)
        super().__init__(host, port, app, handler=_SafeRequestHandler)

    def worker_counts(self) -> dict[str, int]:
        """Cheap opt-in counters; no diagnostic polling thread or stored history."""
        with self._metrics_lock:
            return {"active": self._active_workers, "peak": self._peak_workers,
                    "limit": self.max_workers, "rejected": self._rejected_requests}

    def _release_worker(self) -> None:
        with self._metrics_lock:
            self._active_workers -= 1
        self._worker_slots.release()

    # 先取得有限线程槽才创建 HTTP 工作线程；满载直接返回 503 并关闭连接。
    def process_request(self, request, client_address) -> None:
        try:
            request.settimeout(self.socket_timeout)
        except OSError:
            self.shutdown_request(request)
            return
        # 这里占用的是 HTTP 工作线程配额。长轮询等待时仍占一个槽位。调整并发上限时
        # 一并核对 BackgroundInbox 的 max_waiters，给短请求留出空间。
        if not self._worker_slots.acquire(blocking=False):
            with self._metrics_lock:
                self._rejected_requests += 1
            try:
                request.settimeout(min(1.0, self.socket_timeout))
                request.sendall(_BUSY_RESPONSE)
                # A close with unread input can reset TCP before Windows peers
                # see the 503. Send FIN first, then briefly drain without
                # parsing or retaining a rejected request on the accept thread.
                request.shutdown(socket.SHUT_WR)
                deadline = time.monotonic() + min(_BUSY_DRAIN_SECONDS, self.socket_timeout)
                remaining = _BUSY_DRAIN_BYTES
                while remaining:
                    timeout = deadline - time.monotonic()
                    if timeout <= 0:
                        break
                    request.settimeout(timeout)
                    block = request.recv(min(8192, remaining))
                    if not block:
                        break
                    remaining -= len(block)
            except OSError:
                pass
            finally:
                self.close_request(request)
            return
        with self._metrics_lock:
            self._active_workers += 1
            self._peak_workers = max(self._peak_workers, self._active_workers)
        # 工作线程启动前由当前线程负责释放。父类调用成功后，槽位转交 process_request_thread
        # 直至请求结束。此处用 finally 无条件释放，会让仍在工作的线程不计入上限。
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._release_worker()
            self.shutdown_request(request)
            raise

    # 工作线程无论正常或异常退出都释放槽位，避免容量永久下降。
    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._release_worker()

    # 请求失败只记录安全栈，不打印请求 URL、账号信息或传入正文。
    def handle_error(self, request, client_address) -> None:
        _report(self.runtime_logger, "http_request_exception", sys.exc_info())


# 单进程有界线程服务，不启用调试重载；启动失败留日志并向启动线程传播。
def serve(app: Any, *, host: str = "0.0.0.0", port: int = 5000,
          max_workers: int = 16, socket_timeout: float = 30,
          logger: logging.Logger | None = None) -> None:
    """Run from the existing server thread; no reloader or child processes."""
    runtime_logger = logger or logging.getLogger(_LOGGER_NAME)
    try:
        # 上下文退出会关闭监听资源；serve_forever 正常停止仍需别处调用 shutdown。
        # 123.py 当前未持有此 server 实例，不能把 Tk 窗口退出等同于已排空 HTTP 请求。
        with BoundedThreadedWSGIServer(host, port, app, max_workers=max_workers,
                                      socket_timeout=socket_timeout, logger=runtime_logger) as server:
            server.serve_forever(poll_interval=0.5)
    except BaseException:
        _report(runtime_logger, "http_start_failed", sys.exc_info())
        raise
