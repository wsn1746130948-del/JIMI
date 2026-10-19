"""Optional, local-only first-use film; never changes login or access gates."""

import asyncio
from pathlib import Path


# Stable across release numbers: normal updates must not replay a 40-second film.
WELCOME_EDITION = "jimi-welcome"


async def show_startup_welcome(ui, *, replay: bool = False) -> bool:
    """Attach Android's video overlay, then let the existing startup run below it.

    The native renderer owns playback, lifecycle, the real button, and the
    completed flag. An older APK or a source preview simply proceeds normally.
    No account setting, agreement acceptance, or update state is changed here.
    """
    if "android" not in str(ui.page.platform).lower() or getattr(ui, "_stopped", False):
        return False
    if getattr(ui, "_welcome_attempted", False) and not replay:
        return False
    ui._welcome_attempted = True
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
            method(str(path.resolve()), WELCOME_EDITION, replay=replay), timeout=2.0,
        )
        return isinstance(result, dict) and result.get("shown") is True
    except Exception:
        # A promotional asset is optional; it must never strand startup.
        return False
