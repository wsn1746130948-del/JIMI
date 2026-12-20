"""Opt-in adapter for an already-created JIMI UpdateNative service.

No platform object is created or imported here. Call this only from an
authorized foreground worker. It never asks for permissions or opens settings.
"""
from __future__ import annotations

from dataclasses import replace

from .policy import DAY

_LIST_OK = ("granted", "not_required")


# 给需要自行发起读取的宿主使用。JIMI 主程序已经在权限流程里拿到原生摘要，
# 此时走 Session.refresh_apps 复用结果，以免重复读取或让两个异步回包互相覆盖。
async def refresh_native(port, service, *, recent_only=False) -> str:
    """Read the minimum permitted JIMI summary and discard stale completions.

    Prefer port.apps() when JIMI has already performed these operations. Return
    values are deliberately small status codes, never raw data or exceptions.
    Concurrent requests on the same event loop return "busy" rather than
    reading the same device state twice. Reacquire the port after a revocation.
    """
    if not port.valid:
        return "stale"
    engine = port._engine
    grants = engine._access
    if not grants.installed:
        return "disabled"
    if engine._native_read is engine._lease:
        return "busy"
    token = engine._native_read = engine._lease
    try:
        return await _refresh(port, service, recent_only, engine, grants)
    finally:
        if engine._native_read is token:
            engine._native_read = None


async def _refresh(port, service, recent_only, engine, grants):

    def revoke(level):
        if not port.valid:
            return "stale"
        engine.set_access(replace(grants, installed=level != "installed",
                                  usage=False, usage_since=0))
        return level + "_unavailable"

    async def check():
        if not port.valid:
            return "stale"
        try:
            status = await service.installed_app_access_status()
        except (PermissionError, OSError, RuntimeError):
            status = "unavailable"
        if not port.valid:
            return "stale"
        if status not in _LIST_OK:
            return revoke("installed")
        if grants.usage:
            try:
                status = await service.app_usage_status()
            except (PermissionError, OSError, RuntimeError):
                status = "unavailable"
            if not port.valid:
                return "stale"
            if status != "granted":
                return revoke("usage")
        return ""

    failure = await check()
    if failure:
        return failure
    at = engine._now()
    if at <= engine._boundary("installed"):
        return "stale"
    previous = engine._profile.apps
    quick = bool(recent_only is True and grants.usage and previous.installed_at
                 and previous.usage_at and at - min(previous.installed_at, previous.usage_at)
                 < engine._policy.snapshot_ttl)
    installed = usage = None
    if not quick:
        try:
            installed = await service.installed_app_preferences(consent=True)
        except PermissionError:
            return revoke("installed")
        except (OSError, RuntimeError):
            return "unavailable" if port.valid else "stale"
        if not port.valid:
            return "stale"
        if not isinstance(installed, dict):
            return (await check()) or "unavailable"

    since = max(engine._boundary("usage"), engine._boundary("installed"), grants.usage_since,
                at - 7 * DAY)
    if grants.usage and since < at:
        try:
            usage = await service.app_usage_preferences(consent=True, since_ms=since, recent_only=quick)
        except PermissionError:
            return revoke("usage")
        except (OSError, RuntimeError):
            usage = None
        if not port.valid:
            return "stale"
    failure = await check()
    if failure:
        return failure
    if usage is None and grants.usage and previous.usage_at:
        # A failed read is not a confirmed empty result. Do not replace the
        # previous good summary with empty interests. Its own TTL still applies.
        return "unavailable"
    # A different, more recent host snapshot may have been delivered while
    # awaiting the Android service. Compare on read start, not callback time.
    accepted = port.apps(at=at, installed=installed, usage=usage,
                         since_ms=since, recent_only=quick)
    if not accepted:
        return "stale"
    return "updated" if not grants.usage or usage is not None else "inventory_only"
