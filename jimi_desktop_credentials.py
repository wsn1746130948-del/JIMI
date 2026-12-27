"""Remember a desktop login using the current Windows user's DPAPI key."""
import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import tempfile
import threading


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data, *, decrypt):
    if os.name != "nt":
        raise OSError("Windows data protection unavailable")
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    operation.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    operation.restype = wintypes.BOOL
    release = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    release.argtypes = [ctypes.c_void_p]
    release.restype = ctypes.c_void_p
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, result = _Blob(len(data), buffer), _Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN. Omitting LOCAL_MACHINE binds the blob to the OS user.
        if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(buffer, 0, len(buffer))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            release(result.data)


def _pair(record):
    if isinstance(record, dict) and set(record) == {"phone", "password"}:
        phone, password = record["phone"], record["password"]
        if isinstance(phone, str) and phone.strip() and isinstance(password, str) and password:
            return phone, password
    return None


def _read(path):
    with path.open("rb") as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("Invalid login record")
    return json.loads(data)


class DesktopLoginStore:
    def __init__(self, path, legacy_paths=()):
        self.path = Path(path).absolute()
        self.legacy = tuple(dict.fromkeys(Path(p).absolute() for p in legacy_paths if Path(p).absolute() != self.path))
        self.lock = threading.RLock()

    def _write(self, record):
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".jimi-login-", delete=False) as stream:
                temp = Path(stream.name)
                json.dump(record, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, self.path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def _remove_legacy(self):
        # Only remove known old login records from the former configuration locations.
        for path in self.legacy:
            try:
                if _pair(_read(path)):
                    path.unlink()
            except (OSError, ValueError):
                pass

    def save(self, phone, password):
        record = {"phone": phone, "password": password}
        if not _pair(record):
            raise ValueError("Invalid login record")
        data = json.dumps(record, ensure_ascii=False).encode("utf-8")
        with self.lock:
            blob = _dpapi(data, decrypt=False)
            self._write({"version": 1, "protected": base64.b64encode(blob).decode("ascii")})
            self._remove_legacy()

    def forget(self):
        with self.lock:
            # Keeps a read-only legacy installation from reimporting a login on restart.
            self._write({"version": 1, "signed_out": True})
            self._remove_legacy()

    def load(self):
        # 新位置优先，只有文件不存在才继续查旧位置。主动退出的标记或解密失败
        # 都要停止尝试，防止用户已经退出却被安装目录残留配置再次自动登录。
        with self.lock:
            for path in (self.path, *self.legacy):
                try:
                    record = _read(path)
                except FileNotFoundError:
                    continue
                except (OSError, ValueError):
                    return None
                try:
                    if path == self.path and isinstance(record, dict) and "version" in record:
                        if type(record["version"]) is not int or record["version"] != 1:
                            return None
                        if record.get("signed_out") is True:
                            self._remove_legacy()
                            return None
                        blob = base64.b64decode(record["protected"], validate=True)
                        pair = _pair(json.loads(_dpapi(blob, decrypt=True)))
                        if pair:
                            self._remove_legacy()
                        return pair
                    pair = _pair(record)
                    if pair:
                        self.save(*pair)
                    return pair
                except (OSError, ValueError, KeyError, TypeError):
                    return None
            return None
