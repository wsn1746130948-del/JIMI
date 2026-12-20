# 两个预设入口通向同一台服务端，切换线路时沿用旧入口的账号缓存命名空间。

"""Service entry and publication time display shared by JIMI interfaces."""
import asyncio
from datetime import datetime, timedelta, timezone
import http.client
import json
import logging
import os
import threading
import time
from urllib.parse import urlsplit


LEGACY_SERVER_URL = "http://relay.example.invalid:5000"
DIRECT_SERVER_URL = "https://192.0.2.10"
DEFAULT_SERVER_URL = os.environ.get("JIMITALK_SERVER_URL", LEGACY_SERVER_URL).rstrip("/")
GATEWAY_ERRORS = frozenset({502, 503, 504})
DIRECT_ROUTE_LOST = "DIRECT_ROUTE_LOST"
DIRECT_PROBE_SECONDS = 5.0
ROUTE_RECHECK_SECONDS = 30.0

_BEIJING_TIME = timezone(timedelta(hours=8))


def server_storage_url(url: str) -> str:
    """Both routes to the same JIMI installation share existing local data."""
    # 这里生成的是本地数据归属标识。两条已知线路对应同一个服务，否则每次故障
    # 切换都可能让本地记录看似丢失。真正的请求地址由 ServerRoute.url 决定。
    url = url.rstrip("/")
    return LEGACY_SERVER_URL if url == DIRECT_SERVER_URL else url


def _probe_direct() -> bool:
    # HTTPSConnection validates the IP certificate and never follows redirects.
    connection = http.client.HTTPSConnection(
        urlsplit(DIRECT_SERVER_URL).hostname, timeout=DIRECT_PROBE_SECONDS)
    try:
        connection.request("GET", "/api/ping", headers={"Accept": "application/json"})
        response = connection.getresponse()
        return response.status == 200 and json.loads(response.read(1024)) == {"status": "ok"}
    except (OSError, http.client.HTTPException, ValueError) as exc:
        logging.getLogger(__name__).info("VPS HTTPS probe failed (%s)", type(exc).__name__)
        return False
    finally:
        connection.close()


class ServerRoute:
    """Prefer HTTPS, sharing one health check across callers on the UI event loop."""

    def __init__(self, url: str) -> None:
        self.url = url
        self._started = False
        self._probe = None
        self._retry_at = 0.0
        self._revision = 0
        self._lock = threading.Lock()

    def start_probe(self):
        # Only the initial selection is optimistic. Subsequent probes leave a
        # working backup in service until HTTPS actually answers.
        with self._lock:
            if server_storage_url(self.url) != LEGACY_SERVER_URL:
                return None
            if self._probe is not None and not self._probe.done():
                return self._probe
            if self._started and (self.url == DIRECT_SERVER_URL or time.monotonic() < self._retry_at):
                return None
            if not self._started:
                self.url = DIRECT_SERVER_URL
                self._started = True
            self._probe = asyncio.create_task(self._check(self._revision))
            return self._probe

    async def _check(self, revision):
        # 健康检查在工作线程上运行，先发出的探测可能晚于真实请求结束。
        # reached 和 fallback 会递增代次，让更早的检查结果无法推翻当前线路。
        try:
            direct = await asyncio.wait_for(asyncio.to_thread(_probe_direct), DIRECT_PROBE_SECONDS + .5)
        except (OSError, http.client.HTTPException, ValueError):
            direct = False
        with self._lock:
            if revision == self._revision:
                self.url = DIRECT_SERVER_URL if direct else LEGACY_SERVER_URL
                self._retry_at = time.monotonic() + ROUTE_RECHECK_SECONDS

    async def prepare(self) -> None:
        # 多个页面可能等同一个探测任务。一个页面销毁只取消自己的等待，
        # 不能连带取消其他调用者仍在使用的共享任务。
        task = self.start_probe()
        if task is not None:
            await asyncio.shield(task)

    def refresh_in_background(self):
        if self._started:
            return self.start_probe()
        return None

    def reached(self, url):
        # A real API response is stronger evidence than an older health check.
        if url == DIRECT_SERVER_URL:
            with self._lock:
                if self.url == url:
                    self._revision += 1

    def fallback(self, failed_url: str) -> bool:
        with self._lock:
            if failed_url != DIRECT_SERVER_URL or server_storage_url(self.url) != LEGACY_SERVER_URL:
                return False
            if self.url == DIRECT_SERVER_URL:
                self._revision += 1
                self._started = True
                self._retry_at = time.monotonic() + ROUTE_RECHECK_SECONDS
                self.url = LEGACY_SERVER_URL
            return True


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
