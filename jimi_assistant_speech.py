"""Account-scoped cloud narration for Oxygen. The phone only plays signed-in requests."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
import http.client
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import TYPE_CHECKING, Literal, NamedTuple, Protocol, TypedDict
from urllib.parse import urlsplit

from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL

import jimi_assistant_voice_prefs as prefs

if TYPE_CHECKING:
    from jimitalk_phone import MobileUI


class SpeechClip(NamedTuple):
    """保留原来的三元组解包方式，给网络响应的每个位置标明含义。"""

    suffix: str
    content: bytes
    revision: str


class AudioStatus(TypedDict, total=False):
    available: bool
    completed: bool  # 旧原生播放器没有这个字段，按时长和进度判断。
    playing: bool
    duration: int
    position: int


class AudioService(Protocol):
    async def assistant_audio(self, path: str, action: str) -> AudioStatus: ...


PlaybackState = Literal["idle", "loading", "playing", "paused"]


def _spoken_text(text: str) -> str:
    text = re.sub(r"(?ms)^\s*([~\x60]{3,})[^\n]*\n.*?(?:^\s*\1[ \t]*(?=\n|$)|\Z)", " ", text)
    text = re.sub(r"!?\[([^\]\n]*)\]\([^\s)]*\)", r"\1", text)
    text = re.sub(r"https?://[^\s<>\u3000-\u303f\uff00-\uffef]+", "", text)
    text = re.sub(r"(?m)^[ \t]*(?:#{1,6} +|>\s?|[-*+] +)", "", text)
    # AI answers often contain Markdown rules or table alignment rows. They
    # have no spoken content and can otherwise occupy an entire model request.
    text = re.sub(r"(?m)^[ \t]*[-_*|:─—–][ \t\-_*|:─—–]{2,}\r?$", "", text)
    text = text.replace("\x00", " ")
    return re.sub(r"[*_\x60~]{1,3}", "", text).strip()


class SpeechError(ValueError):
    """Local, displayable error. Never echo provider responses or request text."""


_ERRORS = {
    "SPEECH_UNAVAILABLE": "管理员尚未启用云端朗读",
    "SPEECH_HTTPS_REQUIRED": "语音服务需要管理员配置 HTTPS 入口",
    "SPEECH_CHANGED": "管理员已切换语音模型，请重新播放",
    "SPEECH_PROVIDER_ERROR": "云端语音生成失败，请联系管理员检查模型、音色和密钥",
    "SPEECH_BUSY": "云端朗读繁忙，请稍后再试",
    "FEATURE_DISABLED": "小基米朗读已由管理员关闭",
    "OXYGEN_AUTH_REQUIRED": "登录状态已过期，请重新登录再朗读",
    "POLICY_REQUIRED": "请先确认用户协议",
    "ACCOUNT_BANNED": "当前账号无法使用朗读",
}


def _request_clip(base_url: str, phone: str, token: str, voice: str, part: str, revision: str) -> SpeechClip:
    # 手机只向 JIMI 申请当前片段。服务端持有厂商密钥，首段返回的配置版本
    # 会随下一段发回，避免管理员中途切换模型后在同一条回答里混用两套配置。
    # A paid request may already have succeeded even when we lose the response.
    # No automatic retry, redirection or downgrade to the general HTTP fallback.
    url = urlsplit(DIRECT_SERVER_URL if base_url.rstrip("/") == LEGACY_SERVER_URL else base_url)
    if url.scheme != "https" or not url.hostname or url.username or url.query or url.fragment:
        raise SpeechError("请连接受信任的 HTTPS 服务器后使用云端朗读")
    data = {"phone": phone, "voice": voice, "text": part}
    if revision:
        data["revision"] = revision
    conn = http.client.HTTPSConnection(url.hostname, url.port, timeout=55)
    try:
        conn.request("POST", url.path.rstrip("/") + "/api/oxygen/assistant/speech/clip",
                     json.dumps(data, ensure_ascii=False).encode("utf-8"),
                     {"Content-Type": "application/json", "X-JIMI-Oxygen-Token": token})
        response = conn.getresponse()
        if response.status != 200:
            try:
                body = json.loads(response.read(4096))
                code = body.get("code") if isinstance(body, dict) else ""
            except (ValueError, RecursionError):
                code = ""
            fallback = ("请管理员更新 JIMI 服务端后使用朗读" if response.status in (404, 410)
                        else "云端朗读暂时不可用，请稍后再试")
            raise SpeechError(_ERRORS.get(code, fallback) if isinstance(code, str) else fallback)
        mime = response.getheader("Content-Type", "").split(";")[0].lower()
        suffix = {"audio/mpeg": ".mp3", "audio/wav": ".wav"}.get(mime)
        stamp = response.getheader("X-Jimi-Speech-Revision", "")
        if not suffix or not re.fullmatch("[a-f0-9]{24}", stamp) or (revision and stamp != revision):
            raise SpeechError("朗读服务返回格式错误，请更新服务端")
        maximum = 8 * 1024 * 1024
        content = response.read(maximum + 1)
        if not 44 < len(content) <= maximum:
            raise SpeechError("返回的音频无效，请重试")
        return SpeechClip(suffix, content, stamp)
    finally:
        conn.close()


async def _fetch_clip(base_url: str, phone: str, token: str, voice: str, part: str, revision: str) -> SpeechClip:
    try:
        return await asyncio.to_thread(_request_clip, base_url, phone, token, voice, part, revision)
    except (OSError, http.client.HTTPException) as exc:
        raise SpeechError("云端朗读连接失败，请检查网络或 HTTPS 服务") from exc


def speech_chunks(text: str) -> Iterator[str]:
    """Short answers stay together. Longer ones get a brief lead and one clip ahead."""
    text = _spoken_text(text)
    offset, first = 0, True
    # 首段短一些可降低第一次听到声音前的等待，后续段长一些可减少请求和停顿。
    # 调整字符预算还要检查服务端单段限制，并覆盖长句、纯标点和数字中间的逗号。
    while offset < len(text):
        left = len(text) - offset
        size = 100 if first and left > 150 else 300
        piece = text[offset:offset + size]
        if left > size:
            # Prefer the last natural stop without orphaning a short trailing word.
            ceiling = min(size, left - 8)
            for pattern in (r"[。！？；!?\n]|[.](?=\s)", r"[，、：:]|,(?!\d)|\s"):
                ends = [m.end() for m in re.finditer(pattern, piece) if size//3 <= m.end() <= ceiling]
                if ends:
                    ceiling = ends[-1]
                    break
            piece = piece[:ceiling]
        offset += len(piece)
        if any(char.isalnum() for char in piece):
            first = False
            yield piece.strip()


@dataclass(eq=False, slots=True)
class _Reading:
    key: str
    session: dict
    scope: str
    voice: str
    server: str
    phone: str
    revision: str = ""
    pending: asyncio.Task[Path | None] | None = None
    paused: bool = False
    state: PlaybackState = "loading"
    loop: asyncio.AbstractEventLoop | None = None
    event: asyncio.Event = field(default_factory=asyncio.Event)

    def notify(self) -> None:
        if self.loop is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.event.set)


class AssistantSpeech:
    def __init__(self, ui: MobileUI, on_change: Callable[[], None]) -> None:
        self.ui = ui
        self.changed = on_change
        self.current: _Reading | None = None

    @property
    def auto_enabled(self) -> bool:
        return prefs.auto_enabled(self.ui) and bool(prefs.voice_options(self.ui))

    def state_for(self, key: str) -> PlaybackState:
        reading = self.current
        return reading.state if reading and reading.key == key else "idle"

    def toggle_auto(self) -> None:
        enabled = not self.auto_enabled
        if enabled and not prefs.voice_options(self.ui):
            self.ui.show_snack("暂无可用的云端语音模型，请在搜索偏好中查看", True)
            return
        if not prefs.set_auto(self.ui, enabled):
            self.ui.show_snack("朗读设置保存失败，请重试", True)
            return
        if not enabled and self.current is not None:
            self.reset()
        else:
            self.changed()

    def toggle(self, key: str, text: str) -> None:
        # 标题按钮 toggle_auto 管的是以后完成的回答。这里管用户点中的具体一条，
        # 同一条暂停/继续，换一条就结束旧任务，不能在每次暂停后重新请求付费合成。
        reading = self.current
        if reading and reading.key == key and self._valid(reading):
            reading.paused = not reading.paused
            reading.state = "paused" if reading.paused else "loading"
            reading.notify()
            self.changed()
        else:
            self._start(key, text)

    def finished(self, key: str, text: str) -> None:
        if self.auto_enabled and not (self.current and self.current.key == key):
            self._start(key, text)

    def reset(self) -> None:
        reading, self.current = self.current, None
        if reading is not None:
            self._cancel(reading)
            self.changed()

    def _cancel(self, reading: _Reading) -> None:
        reading.notify()
        pending = reading.pending
        if pending is not None and reading.loop is not None and not reading.loop.is_closed():
            # The network thread can finish, but it cannot create a file or play late audio.
            reading.loop.call_soon_threadsafe(pending.cancel)

    def _start(self, key: str, text: str) -> None:
        if not text or not self.ui.phone:
            return
        if not prefs.voice_options(self.ui):
            self.ui.show_snack("暂无可用的云端语音模型，请在搜索偏好中查看", True)
            return
        old = self.current
        reading = _Reading(key, self.ui.session, self.ui._cache_scope(), prefs.get_voice(self.ui),
                           self.ui.api.base_url, self.ui.phone)
        self.current = reading
        if old:
            self._cancel(old)
        self.changed()
        self.ui.page.run_task(self._run, reading, text)

    def _valid(self, reading: _Reading) -> bool:
        # 当前播放任务和当前登录会话都要相同。即使是同一个手机号，重新登录后
        # 旧请求也不应写入新作用域，更不能让旧播放器的结束通知覆盖新状态。
        return (self.current is reading and self.ui.session is reading.session
                and self.ui.phone == reading.phone and self.ui.api.base_url == reading.server
                and self.ui._cache_scope() == reading.scope and not getattr(self.ui, "_stopped", False))

    async def _ready(self, reading: _Reading) -> bool:
        while self._valid(reading) and reading.paused:
            try:
                await asyncio.wait_for(reading.event.wait(), 1)
                reading.event.clear()
            except asyncio.TimeoutError:
                # A host can replace the session without sending a button event.
                # Recheck ownership so a paused producer cannot outlive that account.
                continue
        return self._valid(reading)

    def _state(self, reading: _Reading, next_state: PlaybackState) -> None:
        if self._valid(reading) and reading.state != next_state:
            reading.state = next_state
            self.changed()

    async def _play(self, reading: _Reading, filename: Path, service: AudioService) -> None:
        path = str(filename)
        loop = asyncio.get_running_loop()
        try:
            result = await service.assistant_audio(path, "open")
            paused = False
            ready_at = loop.time() + 10
            while self._valid(reading):
                if not result.get("available"):
                    raise SpeechError("音频暂时无法播放，请确认已更新 JIMI 客户端")
                if reading.paused != paused:
                    paused = reading.paused
                    result = await service.assistant_audio(path, "pause" if paused else "play")
                    ready_at = loop.time() + 10
                    continue
                if paused:
                    if not await self._ready(reading):
                        break
                    continue
                if result.get("completed"):
                    return
                # A resource-only update can run against an older Android shell.
                if ("completed" not in result and not result.get("playing")
                        and result.get("duration", 0) > 0
                        and result.get("position", 0) >= result["duration"] - 1):
                    return
                if result.get("playing"):
                    self._state(reading, "playing")
                    ready_at = loop.time() + 10
                elif loop.time() >= ready_at:
                    raise SpeechError("音频未能开始或继续播放，请重试")
                try:
                    await asyncio.wait_for(reading.event.wait(), .2)
                    reading.event.clear()
                except asyncio.TimeoutError:
                    pass
                if self._valid(reading):
                    result = await service.assistant_audio(path, "state")
        finally:
            # The native layer compares the clip identity, so late cleanup
            # cannot stop a new response or a regular voice message.
            await service.assistant_audio(path, "stop")

    async def _synthesize(self, reading: _Reading, token: str, folder: Path, part: str, staged: set[Path]) -> Path | None:
        if not await self._ready(reading):
            return None
        suffix, content, reading.revision = await _fetch_clip(
            reading.server, reading.phone, token, reading.voice, part, reading.revision)
        if not self._valid(reading):
            return None
        fd, name = tempfile.mkstemp(prefix="speech-", suffix=suffix, dir=folder)
        path = Path(name)
        staged.add(path)
        with os.fdopen(fd, "wb") as output:
            output.write(content)
        return path

    async def _run(self, reading: _Reading, text: str) -> None:
        # 一次朗读维护一个正在播的文件和至多一次预取。staged 从创建文件开始跟踪，
        # 正常播完逐个移除；异常、取消或切会话由收尾路径处理还没播到的文件。
        reading.loop = asyncio.get_running_loop()
        staged: set[Path] = set()
        try:
            if not self._valid(reading):
                return
            parts = speech_chunks(text)
            first = next(parts, None)
            if not first:
                raise SpeechError("这条回答没有可朗读的文字")
            token = reading.session.get("oxygen_token") or await self.ui._load_oxygen_token()
            if not self._valid(reading):
                return
            if not token:
                raise SpeechError(_ERRORS["OXYGEN_AUTH_REQUIRED"])
            service = self.ui._app_icon_service()
            folder = Path(self.ui.store.root) / "chat_media" / reading.scope / "assistant_speech"
            folder.mkdir(parents=True, exist_ok=True)
            # Android can kill the process between synthesis and opening the clip.
            for stale in folder.glob("speech-*"):
                if stale.suffix not in {".wav", ".mp3", ".part"}:
                    continue
                try:
                    if stale.stat().st_mtime < time.time() - 300:
                        stale.unlink(missing_ok=True)
                except OSError:
                    continue
            reading.pending = asyncio.create_task(self._synthesize(reading, token, folder, first, staged))
            while reading.pending is not None:
                filename = await reading.pending
                reading.pending = None
                if filename is None or not await self._ready(reading):
                    return
                # Only get one clip ahead, so a long answer never builds an audio queue.
                part = next(parts, None)
                if part is not None:
                    reading.pending = asyncio.create_task(self._synthesize(reading, token, folder, part, staged))
                await self._play(reading, filename, service)
                filename.unlink(missing_ok=True)
                staged.discard(filename)
                if not self._valid(reading):
                    return
                if reading.pending is not None and not reading.pending.done():
                    self._state(reading, "loading")
        except asyncio.CancelledError:
            if self._valid(reading):
                raise
        except Exception as exc:
            if self._valid(reading):
                self.ui.show_snack(str(exc) if isinstance(exc, SpeechError) else "朗读失败，请重试", True)
        finally:
            try:
                if reading.pending is not None:
                    reading.pending.cancel()
                    await asyncio.gather(reading.pending, return_exceptions=True)
            finally:
                reading.pending = None
                for path in staged:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass  # A later read also cleans interrupted playback.
                if self.current is reading:
                    self.current = None
                    self.changed()
