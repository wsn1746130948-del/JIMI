"""Account-scoped, offline Oxygen narration using the bundled Android voice model."""
import asyncio
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import tempfile
import time
import uuid

import jimi_assistant_voice_prefs as prefs


def speech_chunks(text):
    """Start with a short spoken phrase, then use sentence boundaries for later clips."""
    text = re.sub(r"(?ms)^\s*([~\x60]{3,})[^\n]*\n.*?(?:^\s*\1[ \t]*(?=\n|$)|\Z)", " ", text)
    text = re.sub(r"!?\[([^\]\n]*)\]\([^\s)]*\)", r"\1", text)
    text = re.sub(r"https?://[^\s<>\u3000-\u303f\uff00-\uffef]+", "", text)
    text = re.sub(r"(?m)^[ \t]*(?:#{1,6} +|>\s?|[-*+] +)", "", text)
    text = re.sub(r"[*_\x60~]{1,3}", "", text).strip()
    offset = 0
    while offset < len(text):
        limit = 20 if offset == 0 else 64
        piece = text[offset:offset + limit]
        if offset + limit < len(text):
            endings = list(re.finditer(r"[。！？；!?\n]|[.](?=\s)", piece))
            if not endings:
                endings = list(re.finditer(r"[，、,：:\s]", piece))
            if endings:
                # A short, complete first phrase gets audio to the speaker sooner.
                cut = next((m for m in endings if m.end() >= 5), endings[-1]) if offset == 0 else endings[-1]
                piece = piece[:cut.end()]
        offset += len(piece)
        if piece.strip():
            yield piece.strip()


@dataclass(eq=False)
class _Reading:
    key: str
    session: dict
    scope: str
    voice: str
    job_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    paused: bool = False
    state: str = "loading"
    loop: object = None
    event: object = None

    def notify(self):
        if self.event is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.event.set)


class AssistantSpeech:
    def __init__(self, ui, on_change):
        self.ui = ui
        self.changed = on_change
        self.current = None
        self.synthesis_slot = asyncio.Lock()

    @property
    def auto_enabled(self):
        return prefs.auto_enabled(self.ui)

    def state_for(self, key):
        reading = self.current
        return reading.state if reading and reading.key == key else "idle"

    def toggle_auto(self):
        enabled = not self.auto_enabled
        if not prefs.set_auto(self.ui, enabled):
            self.ui.show_snack("朗读设置保存失败，请重试", True)
            return
        if not enabled and self.current is not None:
            self.reset()
        else:
            self.changed()

    def toggle(self, key, text):
        reading = self.current
        if reading and reading.key == key and self._valid(reading):
            reading.paused = not reading.paused
            reading.state = "paused" if reading.paused else "loading"
            reading.notify()
            self.changed()
        else:
            self._start(key, text)

    def finished(self, key, text):
        if self.auto_enabled and not (self.current and self.current.key == key):
            self._start(key, text)

    def reset(self):
        reading, self.current = self.current, None
        if reading is not None:
            self._cancel(reading)
            self.changed()

    def _cancel(self, reading):
        reading.notify()
        if reading.loop is not None:
            self.ui.page.run_task(self.ui._app_icon_service().assistant_speech_cancel, reading.job_id)

    def _start(self, key, text):
        if not text or not self.ui.phone:
            return
        old = self.current
        reading = _Reading(key, self.ui.session, self.ui._cache_scope(), prefs.get_voice(self.ui))
        self.current = reading
        if old:
            self._cancel(old)
        self.changed()
        self.ui.page.run_task(self._run, reading, text)

    def _valid(self, reading):
        return (self.current is reading and self.ui.session is reading.session
                and self.ui._cache_scope() == reading.scope and not getattr(self.ui, "_stopped", False))

    async def _ready(self, reading):
        while self._valid(reading) and reading.paused:
            await reading.event.wait()
            reading.event.clear()
        return self._valid(reading)

    def _state(self, reading, next_state):
        if self._valid(reading) and reading.state != next_state:
            reading.state = next_state
            self.changed()

    async def _play(self, reading, filename, service):
        path = str(filename)
        try:
            result = await service.assistant_audio(path, "open")
            paused = False
            ready_at = reading.loop.time() + 10
            while self._valid(reading):
                if not result.get("available"):
                    raise ValueError("音频暂时无法播放，请确认已更新 JIMI 客户端")
                if reading.paused != paused:
                    paused = reading.paused
                    result = await service.assistant_audio(path, "pause" if paused else "play")
                    ready_at = reading.loop.time() + 10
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
                    ready_at = reading.loop.time() + 10
                elif reading.loop.time() >= ready_at:
                    raise ValueError("音频未能开始或继续播放，请重试")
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

    async def _synthesize(self, reading, service, folder, part, staged):
        async with self.synthesis_slot:
            if not await self._ready(reading):
                return None
            fd, name = tempfile.mkstemp(prefix="speech-", suffix=".wav", dir=folder)
            os.close(fd)
            path = Path(name)
            staged.add(path)
            result = await service.assistant_speech_synthesize(part, reading.voice, name, reading.job_id)
            if not self._valid(reading):
                return None
            if result.get("ok") is not True:
                # A Flutter timeout can arrive while native inference is still running.
                await service.assistant_speech_cancel(reading.job_id)
                raise ValueError(result.get("message") or "手机上的朗读模型暂时无法合成语音")
            if path.stat().st_size == 0:
                raise ValueError("手机上的朗读模型没有生成音频")
            return path

    async def _run(self, reading, text):
        reading.loop = asyncio.get_running_loop()
        reading.event = asyncio.Event()
        service = None
        pending = None
        staged = set()
        try:
            if not self._valid(reading):
                return
            parts = speech_chunks(text)
            first = next(parts, None)
            if first is None:
                raise ValueError("这条回答没有可朗读的文字")
            service = self.ui._app_icon_service()
            folder = Path(self.ui.store.root) / "chat_media" / reading.scope / "assistant_speech"
            folder.mkdir(parents=True, exist_ok=True)
            # Android can kill the process between synthesis and opening the clip.
            for stale in folder.glob("speech-*"):
                if stale.suffix not in {".wav", ".part"}:
                    continue
                try:
                    if stale.stat().st_mtime < time.time() - 300:
                        stale.unlink(missing_ok=True)
                except OSError:
                    continue
            pending = asyncio.create_task(self._synthesize(reading, service, folder, first, staged))
            while pending is not None:
                filename = await pending
                pending = None
                if filename is None or not await self._ready(reading):
                    return
                # Only get one clip ahead, so a long answer never builds an audio queue.
                part = next(parts, None)
                if part is not None:
                    pending = asyncio.create_task(self._synthesize(reading, service, folder, part, staged))
                await self._play(reading, filename, service)
                filename.unlink(missing_ok=True)
                staged.discard(filename)
                if not self._valid(reading):
                    return
                if pending is not None and not pending.done():
                    self._state(reading, "loading")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if self._valid(reading):
                self.ui.show_snack(str(exc) if isinstance(exc, ValueError) else "朗读失败，请重试", True)
        finally:
            try:
                if service is not None:
                    if pending is not None:
                        if not pending.done():
                            await service.assistant_speech_cancel(reading.job_id)
                            pending.cancel()
                        await asyncio.gather(pending, return_exceptions=True)
                    await service.assistant_speech_release(reading.job_id)
            finally:
                for path in staged:
                    path.unlink(missing_ok=True)
                if self.current is reading:
                    self.current = None
                    self.changed()
