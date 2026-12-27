"""Immutable bootstrap: authenticate a complete slot before importing its code.

If a new slot failed before UI startup confirmation, the next launch restores the
previous verified slot. Neither rollback nor staging touches chat/account data.
"""
from __future__ import annotations
import contextlib
import importlib.util
import os
from pathlib import Path
import sys

import jimi_update_client as update_client
import jimi_update_protocol  # Pin both immutable modules before changing sys.path.

# 启动器及验签模块固定来自 APK；热更新只在下次启动切换白名单 UI 代码，不覆盖启动信任根。
_BUNDLE_ROOT = Path(__file__).resolve().parent
_DISPATCHING = False
_ENGINE = None
_ACTIVE_ASSETS = None


def storage_root():
    root = os.environ.get("FLET_APP_STORAGE_DATA")
    if root:
        return Path(root)
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "JimiTalkMobile" if local else Path.home() / ".jimitalk_mobile"


def public_key():
    value = update_client.read_json(_BUNDLE_ROOT / "jimi_update_trust.json")
    if not isinstance(value, dict):
        raise update_client.UpdateError("更新公钥缺失，需要重新安装官方APK")
    return value


def asset_path(relative):
    """Absolute asset path also works with Flutter's fixed original assetsDir."""
    update_client.safe_hot_path("assets/" + relative)
    return str((_ACTIVE_ASSETS or (_BUNDLE_ROOT / "assets")) / relative)


def _current_runtime(state):
    # 缓存的 APK 清单必须仍对应 Android 当前安装路径及文件戳，桌面预览不激活手机热更新槽。
    runtime = state.get("runtime", {})
    path = Path(runtime.get("source_path", ""))
    try:
        # Android APK sourceDir changes on installation. Do not inherit a hot slot
        # into a newer native/core package or use one in desktop developer preview.
        if sys.platform != "android" and not hasattr(sys, "getandroidapilevel"):
            return None
        if not str(path).startswith("/data/app/"):
            return None
        # Old install directories may linger after an APK update. Bind the
        # cached inventory to this process's actual installed native directory.
        prefix = os.environ.get("ANDROID_APK_NATIVE_PREFIX", "")
        native_dir = os.environ.get("ANDROID_NATIVE_LIBRARY_DIR", "")
        current_folder = (str(Path(prefix.split("!", 1)[0]).parent) if prefix else
                          native_dir.split("/lib/", 1)[0] if "/lib/" in native_dir else "")
        if not current_folder or str(path.parent) != current_folder:
            return None
        if update_client.runtime_stamp(path) != runtime.get("stamp"):
            return None
        return runtime
    except OSError:
        return None


def select_slot(engine, runtime):
    # pending -> launched/active -> confirm_started；未确认即退出时，下次选择回滚并记住失败批次。
    # 状态转换在共享锁内原子保存，实际代码导入前必须逐文件验签清单与哈希。
    """Pure selection plus an atomic launch transaction; exposed for offline tests."""
    with engine.lock:
        state = engine.state()
        if "pending_base" in state:
            # 特例是服务端重新发布了本机已有的 APK，但当前有热快照盖在上面。
            # stage_bundled_if_needed 留下恢复标记。核对批次和实包后清除覆盖层即可，
            # 避免让用户重新下载和安装同一份 APK。
            request = state.pop("pending_base")
            if (runtime and isinstance(request, dict) and request.get("release_id")
                    and request["release_id"] == state.get("current_release_id")
                    and request.get("base_sha256") == runtime["sha256"]):
                # The currently published release is the physical Android APK.
                # Retire overlays together so a previous slot cannot resurface.
                for key in ("pending", "active", "previous", "launched"):
                    state.pop(key, None)
                state["notice"] = "updated"
                engine._save(state)
                return None
            engine._save(state)
        if not runtime:
            return None
        if state.get("launched"):
            failed = state.pop("launched")
            state["active"] = failed.get("previous")
            state.pop("pending", None)
            state["notice"] = "rollback"
            blocked = state.setdefault("failed_release_ids", [])
            release_id = failed.get("record", {}).get("slot")
            if release_id and release_id not in blocked:
                blocked.append(release_id)
            state["failed_release_ids"] = blocked[-32:]
            engine._save(state)
        for key in ("pending", "active", "previous"):
            # 先试待启用快照，再试当前和上一次快照。手机在两次启动间可能安装了
            # 其他 APK，所以既要核对安装包归属和兼容性，也要复查磁盘中的快照是否完整。
            record = state.get(key)
            if not isinstance(record, dict) or record.get("base_sha256") != runtime.get("sha256"):
                continue
            if record.get("native_id") != runtime.get("native_id"):
                continue
            if update_client.hot_release_failed(state, record.get("slot"), record.get("hot_id")):
                continue
            payload = engine.verify_slot(record)
            if not payload:
                continue
            if key == "pending":
                # Older installs may already have a verified pending slot but
                # no saved publication ID. Only a known replacement cancels it.
                if "current_release_id" in state and state["current_release_id"] != payload["release_id"]:
                    state.pop("pending", None)
                    engine._save(state)
                    continue
                previous = state.get("active")
                state["launched"] = {"record": record, "previous": previous}
                state["previous"] = previous
                state["active"] = record
                state.pop("pending", None)
                engine._save(state)
            elif record != state.get("active"):
                state["active"] = record
                state["notice"] = "rollback"
                engine._save(state)
            engine.protect_runtime_slot(record)
            return engine.root / "releases" / record["slot"] / payload["hot"]["entry"]
        return None


def dispatch_if_active(base_entry):
    # 此阶段只读取私有本地更新目录；验证失败退回 APK 入口，不在启动路径联网补救。
    global _DISPATCHING, _ENGINE, _ACTIVE_ASSETS
    if _DISPATCHING:
        return False
    # No files are created and no network is accessed on a first/base launch.
    state_path = storage_root() / "jimi_updates" / "state.json"
    if not state_path.is_file():
        return False
    try:
        _ENGINE = update_client.HybridUpdateClient(storage_root(), "http://localhost", public_key())
        runtime = _current_runtime(_ENGINE.state())
        entry = select_slot(_ENGINE, runtime)
    except (OSError, ValueError, TypeError):
        return False
    if entry is None:
        return False
    # Both source and sourceless pyc loaders are supported by Android's bundle.
    spec = importlib.util.spec_from_file_location("__main__", entry)
    if spec is None or spec.loader is None:
        return False
    try:
        # SourceFileLoader otherwise consults/writes __pycache__, which would
        # both weaken the verified-file contract and invalidate the slot.
        code = (compile(entry.read_bytes(), str(entry), "exec") if entry.suffix == ".py"
                else spec.loader.get_code("__main__"))
    except (OSError, ImportError, ValueError, SyntaxError):
        select_slot(_ENGINE, runtime)  # Roll back the unconfirmed launch now.
        return False
    if code is None:
        return False
    main_module = sys.modules["__main__"]
    original_path = list(sys.path)
    original_bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    _DISPATCHING = True
    # 业务代码和资源需要来自同一份快照。sys.path 决定模块查找顺序，asset_path
    # 则读取这里设置的资源目录。更新后“界面已变但图片还是旧的”可从这两处检查。
    _ACTIVE_ASSETS = entry.parent / "assets"
    sys.path.insert(0, str(entry.parent))
    # An interpreter may be reused by Flet. Only evict the allowlisted UI helper
    # modules; never replace updater/core, Flet, native services or stdlib.
    for name in list(sys.modules):
        if name.startswith("jimi_") and not name.startswith("jimi_update_") and "." not in name:
            with contextlib.suppress(update_client.UpdateError):
                update_client.safe_hot_path(name + ".py")
                sys.modules.pop(name, None)
    main_module.__dict__.update(__file__=str(entry), __spec__=spec,
                                __loader__=spec.loader, __package__="")
    try:
        exec(code, main_module.__dict__)
        return True
    finally:
        _DISPATCHING = False
        _ACTIVE_ASSETS = None
        sys.dont_write_bytecode = original_bytecode
        sys.path[:] = original_path


def confirm_started(storage=None):
    # 只有真实界面挂载后才能清掉 launched；下载完毕或模块成功导入都不足以证明新 UI 可用。
    """Call only after the real UI mounted, not when bytes were downloaded."""
    global _ENGINE
    root = Path(storage) if storage is not None else storage_root()
    if not (root / "jimi_updates" / "state.json").is_file():
        return ""
    try:
        engine = _ENGINE or update_client.HybridUpdateClient(root, "http://localhost", public_key())
        with engine.lock:
            state = engine.state()
            notice = state.pop("notice", "")
            if state.pop("launched", None):
                notice = "updated"
            engine._save(state)
        engine.prune_cache()
        return "更新已完成" if notice == "updated" else ("更新启动异常，已恢复可用版本" if notice == "rollback" else "")
    except (OSError, ValueError):
        return ""
