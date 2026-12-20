"""Hand off a Bangumi subject or episode to the bundled Windows Animeko."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time


BRIDGE_MARKER = "jimi-animeko-bridge.txt"
BRIDGE_VERSION = "JIMI-ANIMEKO-WINDOWS-1"
MUTEX_NAME = "JimiAnimekoCompanionV1"
_launch_lock = threading.Lock()
_process: subprocess.Popen | None = None


class AnimekoUnavailable(RuntimeError):
    pass


def _companion_executable(companion_root=None):
    root = companion_root or os.environ.get("JIMI_ANIMEKO_DESKTOP_DIR")
    if not root:
        application = Path(sys.executable if getattr(sys, "frozen", False) else __file__)
        root = application.resolve().parent / "Animeko"
    root = Path(root).resolve()
    marker, executable = root / BRIDGE_MARKER, root / "Ani.exe"
    try:
        with marker.open("r", encoding="ascii") as stream:
            ready = stream.read(64).strip() == BRIDGE_VERSION
    except (OSError, UnicodeError):
        ready = False
    return executable if ready and executable.is_file() else None


def companion_available(companion_root=None):
    """Check that a bridge-enabled build was installed alongside JIMI."""
    return _companion_executable(companion_root) is not None


def _request_file():
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return local / "JimiTalk" / "AnimekoBridge" / "open-v1.txt"


def _running():
    # Open an existing mutex only. Creating one here would keep Animeko from starting.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_mutex = kernel.OpenMutexW
    open_mutex.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    open_mutex.restype = wintypes.HANDLE
    handle = open_mutex(0x00100000, False, MUTEX_NAME)  # SYNCHRONIZE
    if not handle:
        return False
    close_handle = kernel.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    close_handle(handle)
    return True


def launch_animeko(subject_id, episode_id=None, *, companion_root=None):
    """Queue a single navigation and open Animeko if it is not already running.

    The input is the numeric Bangumi identity. Only the IDs and a short-lived
    timestamp cross the process boundary. Repeated clicks replace the pending
    selection so the viewer opens the most recent choice.
    """
    if type(subject_id) is not int or not 0 < subject_id <= 2_147_483_647:
        raise ValueError("番剧条目编号无效")
    if episode_id is not None and (type(episode_id) is not int or not 0 < episode_id <= 2_147_483_647):
        raise ValueError("剧集编号无效")
    if sys.platform != "win32":
        raise AnimekoUnavailable("此看番入口需要 Windows")
    executable = _companion_executable(companion_root)
    if executable is None:
        raise AnimekoUnavailable("当前安装包缺少 Animeko 看番组件，请使用包含番剧功能的 Windows 安装包")

    global _process
    request = _request_file()
    # 桌面版通过外部配套进程打开条目，安卓同包 Activity 不走这条路径。
    # 写请求和检查进程在一把锁内，避免连续点击时重复拉起窗口或读到半份请求。
    with _launch_lock:
        temporary = None
        try:
            request.parent.mkdir(parents=True, exist_ok=True)
            try:
                with tempfile.NamedTemporaryFile(
                    dir=request.parent, prefix=".next-", suffix=".tmp", delete=False, mode="wb"
                ) as stream:
                    temporary = Path(stream.name)
                    stream.write(f"{int(time.time())} {subject_id} {episode_id or 0}\n".encode("ascii"))
                os.replace(temporary, request)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)

            if not ((_process is not None and _process.poll() is None) or _running()):
                env = {key: value for key, value in os.environ.items()
                       if not key.startswith(("ANIMEKO_DESKTOP_TEST_", "ANIMEKO_MEDIA_TRACE_", "JIMITALK_"))}
                _process = subprocess.Popen([str(executable)], cwd=executable.parent, env=env)
        except OSError as exc:
            raise AnimekoUnavailable("暂时无法打开 Animeko，请检查 Windows 安装包") from exc
