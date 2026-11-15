# 服务端入口的环境覆盖与发布时刻显示工具。
# 地址仅在模块导入时读取；格式化函数不联网，有时区的时间统一显示为北京时间，旧格式原样保留。

"""Service entry and publication time display shared by JIMI interfaces."""
from datetime import datetime, timedelta, timezone
import os


DEFAULT_SERVER_URL = os.environ.get(
    "JIMITALK_SERVER_URL", "http://relay.example.invalid:5000"
).rstrip("/")

_BEIJING_TIME = timezone(timedelta(hours=8))


def publication_time_label(value: object) -> str:
    # 只转换带时区的 ISO 时间；无时区字符串缺少来源时区信息，不擅自补偏移。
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
