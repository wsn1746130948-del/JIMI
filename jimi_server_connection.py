"""Service entry and publication time display shared by JIMI interfaces."""
from datetime import datetime, timedelta, timezone
import os


DEFAULT_SERVER_URL = os.environ.get(
    "JIMITALK_SERVER_URL", "http://relay.example.invalid:5000"
).rstrip("/")

_BEIJING_TIME = timezone(timedelta(hours=8))


def publication_time_label(value: object) -> str:
    """Display zoned server timestamps in Beijing time; keep legacy wall times."""
    if not isinstance(value, str) or not value:
        return ""
    try:
        instant = datetime.fromisoformat(value)
        if instant.tzinfo is not None:
            return instant.astimezone(_BEIJING_TIME).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError):
        pass
    return value
