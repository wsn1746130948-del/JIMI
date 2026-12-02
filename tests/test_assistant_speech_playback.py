"""Isolated, genuinely async answer playback with a synthetic WAV sink."""
import asyncio
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from jimi_assistant_speech import AssistantSpeech, speech_chunks


class NativePlayer:
    def __init__(self):
        self.path = None
        self.playing = False
        self.completed = False
        self.calls = []
        self.fetches, self.cancelled, self.released = [], [], []
        self.allow_fetch = asyncio.Event()
        self.allow_fetch.set()

    async def assistant_speech_synthesize(self, text, voice, output, job_id):
        self.fetches.append((voice, text, job_id))
        await self.allow_fetch.wait()
        if job_id in self.cancelled:
            return {"ok": False}
        Path(output).write_bytes(b"RIFF0000WAVEfixture")
        return {"ok": True}

    async def assistant_speech_cancel(self, job_id):
        self.cancelled.append(job_id)
        self.allow_fetch.set()

    async def assistant_speech_release(self, job_id):
        self.released.append(job_id)

    async def assistant_audio(self, path, action):
        self.calls.append((path, action))
        if action == "open":
            assert Path(path).stat().st_size > 0
            self.path, self.playing = path, True
            self.completed = False
        elif path != self.path:
            return {"available": False}
        elif action == "stop":
            self.path, self.playing = None, False
        elif action in ("pause", "play"):
            self.playing = action == "play"
        return {"available": True, "ready": True, "playing": self.playing, "completed": self.completed}


class PlaybackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.native = NativePlayer()
        self.jobs, self.errors = [], []
        self.fetches = self.native.fetches
        def schedule(fn, *args):
            job = asyncio.create_task(fn(*args))
            self.jobs.append(job)
            return job
        self.ui = SimpleNamespace(
            page=SimpleNamespace(run_task=schedule), phone="test", session={},
            _cache_scope=lambda: "test",
            store=SimpleNamespace(root=Path(directory.name), settings={}, save_settings=lambda: None),
            _app_icon_service=lambda: self.native, show_snack=lambda text, error: self.errors.append(text),
        )
        self.controller = AssistantSpeech(self.ui, lambda: None)
        self.allow_fetch = self.native.allow_fetch
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline only")))

    async def asyncTearDown(self):
        self.allow_fetch.set()
        self.controller.reset()
        if self.jobs:
            await asyncio.wait_for(asyncio.gather(*self.jobs), 2)
        self.assertEqual(list(self.ui.store.root.rglob("*.wav")), [])

    async def until(self, predicate):
        async with asyncio.timeout(2):
            while not predicate():
                await asyncio.sleep(.01)

    async def test_manual_and_auto_are_independent_and_resume_same_clip(self):
        c = self.controller
        c.finished("1", "自动关闭时不合成")
        self.assertFalse(self.jobs)
        folder = self.ui.store.root / "chat_media" / "test" / "assistant_speech"
        folder.mkdir(parents=True)
        stale = folder / "speech-interrupted.wav"
        stale.write_bytes(b"interrupted")
        os.utime(stale, (0, 0))
        partial = stale.with_suffix(".part")
        partial.write_bytes(b"incomplete")
        os.utime(partial, (0, 0))
        c.toggle("1", "手动试听")
        await self.until(lambda: c.state_for("1") == "playing")
        self.assertFalse(stale.exists())
        self.assertFalse(partial.exists())
        original = self.native.path
        c.toggle("1", "手动试听")
        await self.until(lambda: not self.native.playing)
        self.assertEqual(c.state_for("1"), "paused")
        c.toggle("1", "手动试听")
        await self.until(lambda: c.state_for("1") == "playing")
        self.assertEqual(self.native.path, original)
        self.assertEqual(len(self.fetches), 1)
        c.toggle_auto()
        c.finished("2", "下一条")
        await self.until(lambda: c.state_for("2") == "playing")
        self.assertNotEqual(original, self.native.path)
        c.toggle_auto()
        await self.until(lambda: self.native.path is None)
        self.assertFalse(c.auto_enabled)

    async def test_pause_while_synthesizing_then_reset_skips_late_audio(self):
        self.allow_fetch.clear()
        self.controller.toggle("old", "长回复")
        await self.until(lambda: self.fetches)
        self.controller.toggle("old", "长回复")
        self.assertEqual(self.controller.state_for("old"), "paused")
        self.allow_fetch.set()
        await asyncio.sleep(.03)
        self.assertFalse(self.native.calls)
        self.controller.reset()
        await self.jobs[-1]
        self.assertFalse(self.native.calls)

    async def test_error_and_account_change_do_not_replay(self):
        self.allow_fetch.clear()
        self.controller.toggle("old", "上一个账号")
        await self.until(lambda: self.fetches)
        self.ui.session = {"oxygen_token": "other"}
        self.allow_fetch.set()
        await self.jobs[-1]
        self.assertFalse(self.native.calls)
        self.assertFalse(self.errors)
        with patch.object(self.native, "assistant_speech_synthesize",
                          new=AsyncMock(return_value={"ok": False, "message": "本地存储空间不足"})):
            self.controller.toggle("new", "重试")
            await self.jobs[-1]
        self.assertEqual(self.errors, ["本地存储空间不足"])
        self.assertEqual(self.controller.state_for("new"), "idle")

    async def test_long_replies_use_each_segment_once(self):
        text = "短句开始。" + "下一句。" * 86
        c = self.controller
        c.toggle("long", text)
        chunks = list(speech_chunks(text))
        def opens():
            return sum(action == "open" for path, action in self.native.calls)
        for ix in range(len(chunks)):
            await self.until(lambda: opens() == ix + 1 and self.native.playing)
            self.assertLessEqual(len(self.fetches), ix + 2)
            self.native.playing = False
            self.native.completed = True
        await asyncio.wait_for(self.jobs[-1], 2)
        self.assertEqual([text for _, text, _ in self.fetches], chunks)
        self.assertEqual(set(voice for voice, _, _ in self.fetches), {"Vivian"})
        self.assertEqual(set(job for _, _, job in self.fetches), set(self.native.released))
        self.assertEqual(c.state_for("long"), "idle")

    async def test_prepare_and_transient_idle_do_not_end_playback_or_remove_source(self):
        actual = self.native.assistant_audio
        polls = []
        async def platform(path, action):
            result = await actual(path, action)
            if action in {"open", "state"}:
                self.assertTrue(Path(path).is_file())
                polls.append(action)
                result["playing"] = len(polls) in {3, 5}
                result["completed"] = len(polls) == 6
            return result
        with patch.object(self.native, "assistant_audio", new=platform):
            self.controller.toggle("sample", "测试本机播放")
            await asyncio.wait_for(self.jobs[-1], 2)
        self.assertEqual(len(polls), 6)
        self.assertEqual(self.native.calls[-1][1], "stop")
        self.assertFalse(Path(self.native.calls[-1][0]).exists())
        self.assertFalse(self.errors)

    async def test_switching_answers_cancels_native_job_before_old_result_is_played(self):
        self.allow_fetch.clear()
        self.controller.toggle("old", "第一条")
        await self.until(lambda: self.fetches)
        old = self.fetches[0][2]
        self.controller.toggle("new", "第二条")
        await self.until(lambda: self.controller.state_for("new") == "playing")
        self.assertIn(old, self.native.cancelled)
        self.assertEqual(sum(action == "open" for _, action in self.native.calls), 1)
        self.assertEqual(self.native.released, [old])


class SpeechTextTests(unittest.TestCase):
    def test_skip_fences_links_and_long_url_but_preserve_visible_names(self):
        fence = chr(96) * 3
        text = f"## **标题**\n{fence}python\nprint('hidden')\n{fence}\n[文字](https://hidden.invalid) https://test.invalid/abc。这句话。"
        parts = list(speech_chunks(text))
        self.assertEqual("".join(parts).split(), ["标题", "文字", "。这句话。"])
        long = "山河" * 1001
        segments = list(speech_chunks(long))
        self.assertEqual("".join(segments), long)
        self.assertLessEqual(len(segments[0]), 36)
        self.assertTrue(all(len(part) <= 80 for part in segments))
