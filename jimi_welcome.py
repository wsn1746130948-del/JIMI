# 已登录账号首次进入主界面时播放本地欢迎片的调度入口。
# 播放完成标志由 Android 原生层记录；Python 的 attempts 只用于避免同次运行重复发起。

"""Local 1.0.0 welcome film, completed separately for each signed-in account."""

import asyncio
from pathlib import Path


# Deliberately independent of future patch versions. Upgrading to 1.0.0 gets a
# fresh welcome, but 1.0.1 and later updates do not replay it for the same account.
WELCOME_EDITION = "jimi_welcome_v1_0_0"


async def show_startup_welcome(ui, *, replay: bool = False) -> bool:
    # 启动排查分两层：是否允许此刻展示看这里，跳到片尾和“开始使用”交互看原生播放页。
    # 不要把“发起播放成功”写成已完成，否则系统打断后用户将永远错过引导。
    # 先满足账号、协议和启动检查再尝试播放；资源缺失、旧 APK 或调用超时均允许正常进入主界面。
    """Cover the prepared main screen with Android's local welcome film.

    The native renderer owns playback, lifecycle, the real button, and the
    completed flag. An older APK or a source preview simply proceeds normally.
    Login and access gates must finish before this is scheduled. Android records
    completion only when the real "开始使用" button is pressed, not at playback
    start, so an interrupted first run is offered again on the next launch.
    """
    if "android" not in str(ui.page.platform).lower() or getattr(ui, "_stopped", False):
        return False
    if (not ui.phone or not ui._startup_access_ready or ui._full_account_ban
            or ui._policy_pending() or ui._policy_gate_visible):
        return False
    edition = f"{WELCOME_EDITION}_{ui._cache_scope()[:24]}"
    attempts = getattr(ui, "_welcome_attempted_editions", None)
    if attempts is None:
        attempts = ui._welcome_attempted_editions = set()
    if edition in attempts and not replay:
        return False
    attempts.add(edition)
    try:
        from jimi_update_boot import asset_path
        path = Path(asset_path("intro/jimi-welcome.mp4"))
        if not path.is_file():
            return False
        native = ui._app_icon_service()  # The already-packaged Android service.
        method = getattr(native, "show_welcome", None)
        if method is None:
            return False
        result = await asyncio.wait_for(
            method(str(path.resolve()), edition, replay=replay), timeout=2.0,
        )
        if isinstance(result, dict) and result.get("reason") == "welcome_in_progress":
            attempts.discard(edition)
        return isinstance(result, dict) and result.get("shown") is True
    except Exception:
        # A promotional asset is optional; it must never strand startup.
        return False
