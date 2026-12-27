"""Isolated cloud narration with a mock transport and a synthetic Android player."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import jimi_assistant_speech as speech
from jimi_assistant_speech import AssistantSpeech, speech_chunks


class ClipTransportTests(unittest.TestCase):
    def setUp(self):
        self.connection = self.enterContext(patch.object(speech.http.client, "HTTPSConnection", autospec=True))
        self.client = self.connection.return_value
        self.response = self.client.getresponse.return_value
        self.response.status = 200
        self.payload = b"ID3" + bytes(90)
        self.response.read.return_value = self.payload
        self.stamp = "a" * 24
        self.headers = {"Content-Type": "audio/mpeg", "X-Jimi-Speech-Revision": self.stamp}
        self.response.getheader.side_effect = self.headers.get

    def request(self, url="https://example.invalid", revision=""):
        return speech._request_clip(url, "test-user", "test-token", "Vivian", "朗读这一句", revision)

    def test_authenticated_post_preserves_clip_type_and_pins_the_next_request(self):
        for mime, suffix in (("audio/mpeg", ".mp3"), ("audio/wav", ".wav")):
            with self.subTest(mime=mime):
                self.headers["Content-Type"] = mime + "; charset=binary"
                revision = self.stamp if suffix == ".wav" else ""
                if suffix == ".wav":
                    self.payload = b"RIFF0000WAVE" + bytes(90)
                    self.response.read.return_value = self.payload
                self.assertEqual(self.request(revision=revision), (suffix, self.payload, self.stamp))
                method, path, body, headers = self.client.request.call_args.args
                self.assertEqual((method, path), ("POST", "/api/oxygen/assistant/speech/clip"))
                self.assertEqual(headers["X-JIMI-Oxygen-Token"], "test-token")
                expected = {"phone": "test-user", "voice": "Vivian", "text": "朗读这一句"}
                if revision:
                    expected["revision"] = revision
                self.assertEqual(json.loads(body), expected)
        self.assertEqual(self.client.close.call_count, 2)

    def test_untrusted_transport_and_mismatched_revision_are_rejected_before_playback(self):
        for url in ("http://example.invalid", "https://user@example.invalid", "https://example.invalid/?q=x"):
            with self.subTest(url=url), self.assertRaises(speech.SpeechError):
                self.request(url)
        self.connection.assert_not_called()
        with self.assertRaises(speech.SpeechError):
            self.request(revision="b" * 24)
        self.response.read.assert_not_called()
        self.client.close.assert_called_once()

    def test_no_redirect_retry_or_raw_provider_error_is_exposed(self):
        self.response.status = 307
        self.headers["Location"] = "https://different.invalid"
        self.response.read.return_value = b'{"message":"sensitive reply or credentials"}'
        with self.assertRaises(speech.SpeechError) as error:
            self.request()
        self.assertNotIn("sensitive", str(error.exception))
        self.connection.assert_called_once()
        self.client.request.assert_called_once()
        self.client.close.assert_called_once()


class NativePlayer:
    def __init__(self):
        self.path = None
        self.playing = False
        self.completed = False
        self.calls = []
        self.opened = []

    async def assistant_audio(self, path, action):
        self.calls.append((path, action))
        if action == "open":
            self.opened.append((Path(path).suffix, Path(path).read_bytes()))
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
        self.jobs, self.errors, self.fetches = [], [], []
        self.allow_fetch = asyncio.Event()
        self.allow_fetch.set()
        self.clip = (".wav", b"RIFF0000WAVEfixture", "model-v1")
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline only")))
        self.fetch = self.enterContext(patch.object(speech, "_fetch_clip", new_callable=AsyncMock))
        self.fetch.side_effect = self.fetch_clip

        def schedule(fn, *args):
            job = asyncio.create_task(fn(*args))
            self.jobs.append(job)
            return job

        self.ui = SimpleNamespace(
            page=SimpleNamespace(run_task=schedule), phone="test", session={"oxygen_token": "test"},
            api=SimpleNamespace(base_url="https://example.invalid"),
            _speech_config={"name": "模型一", "voices": ["Vivian", "Ono_Anna", "Serena"]},
            _cache_scope=lambda: "test",
            store=SimpleNamespace(root=Path(directory.name), settings={}, save_settings=lambda: None),
            _app_icon_service=lambda: self.native, show_snack=lambda text, error: self.errors.append(text),
        )
        self.controller = AssistantSpeech(self.ui, lambda: None)

    async def fetch_clip(self, base_url, phone, token, voice, part, revision):
        self.fetches.append((base_url, phone, token, voice, part, revision))
        await self.allow_fetch.wait()
        return self.clip

    async def asyncTearDown(self):
        self.allow_fetch.set()
        self.controller.reset()
        if self.jobs:
            await asyncio.wait_for(asyncio.gather(*self.jobs), 2)
        self.assertEqual(list(self.ui.store.root.rglob("speech-*")), [])

    async def until(self, predicate):
        async with asyncio.timeout(2):
            while not predicate():
                await asyncio.sleep(.01)

    async def test_old_local_auto_setting_does_not_send_answers_to_cloud(self):
        self.ui.store.settings["assistant_read_aloud"] = {"test": {"auto": True}}
        self.controller.finished("1", "以前只同意了在本机朗读。")
        self.assertFalse(self.controller.auto_enabled)
        self.assertFalse(self.jobs)
        self.fetch.assert_not_awaited()

    async def test_missing_cloud_configuration_blocks_manual_playback_and_activation(self):
        self.ui._speech_config = None
        self.controller.toggle_auto()
        self.assertFalse(self.controller.auto_enabled)
        self.errors.clear()
        self.controller.toggle("1", "这条回答无需发送给未配置的服务。")
        self.assertTrue(self.errors)
        self.assertFalse(self.jobs)
        self.assertEqual(self.controller.state_for("1"), "idle")
        self.fetch.assert_not_awaited()

    async def test_removing_cloud_configuration_silently_skips_new_answers(self):
        self.controller.toggle_auto()
        self.assertTrue(self.controller.auto_enabled)
        self.ui._speech_config = None
        self.controller.finished("1", "已关闭云端服务。")
        self.assertFalse(self.errors or self.jobs or self.native.calls)
        self.fetch.assert_not_awaited()

    async def test_missing_oxygen_token_stops_before_sending_the_answer(self):
        self.ui.session = {}
        self.ui._load_oxygen_token = AsyncMock(return_value="")
        self.controller.toggle("1", "凭据已失效。")
        await self.until(lambda: self.controller.current is None)
        self.ui._load_oxygen_token.assert_awaited_once()
        self.fetch.assert_not_awaited()
        self.assertFalse(self.native.calls)
        self.assertTrue(self.errors)

    async def test_manual_and_auto_are_independent_and_resume_same_clip(self):
        c = self.controller
        c.finished("1", "自动关闭时不合成")
        self.assertFalse(self.jobs)
        folder = self.ui.store.root / "chat_media" / "test" / "assistant_speech"
        folder.mkdir(parents=True)
        for extension in (".wav", ".mp3", ".part"):
            stale = folder / ("speech-interrupted" + extension)
            stale.write_bytes(b"interrupted")
            os.utime(stale, (0, 0))
        unrelated = folder / "unrelated.mp3"
        unrelated.write_bytes(b"other")
        os.utime(unrelated, (0, 0))
        c.toggle("1", "手动试听")
        await self.until(lambda: c.state_for("1") == "playing")
        self.assertFalse(list(folder.glob("speech-interrupted.*")))
        self.assertTrue(unrelated.exists())
        self.assertEqual(self.fetches, [
            ("https://example.invalid", "test", "test", "Vivian", "手动试听", ""),
        ])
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

    async def test_pause_while_fetching_then_reset_skips_late_audio(self):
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
        self.fetch.side_effect = speech.SpeechError("朗读服务暂时不可用")
        self.controller.toggle("new", "重试")
        await self.jobs[-1]
        self.assertEqual(self.errors, ["朗读服务暂时不可用"])
        self.assertEqual(self.controller.state_for("new"), "idle")
        self.assertFalse(self.native.calls)

    async def test_long_replies_use_each_segment_once_and_pin_model_revision(self):
        text = "短句开始。" + "下一句。" * 175
        c = self.controller
        c.toggle("long", text)
        chunks = list(speech_chunks(text))
        self.assertGreater(len(chunks), 2)
        for ix in range(len(chunks)):
            await self.until(lambda: len(self.native.opened) == ix + 1 and self.native.playing)
            self.assertLessEqual(len(self.fetches), ix + 2)
            self.native.playing = False
            self.native.completed = True
        await asyncio.wait_for(self.jobs[-1], 2)
        self.assertEqual(self.fetches, [
            ("https://example.invalid", "test", "test", "Vivian", chunk, "model-v1" if ix else "")
            for ix, chunk in enumerate(chunks)
        ])
        self.assertEqual(c.state_for("long"), "idle")
        self.assertFalse(self.errors)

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

    async def test_switching_answers_discards_the_previous_cloud_result(self):
        self.allow_fetch.clear()
        self.controller.toggle("old", "第一条")
        await self.until(lambda: self.fetches)
        self.controller.toggle("new", "第二条")
        self.allow_fetch.set()
        await self.until(lambda: self.controller.state_for("new") == "playing")
        self.assertEqual([args[4] for args in self.fetches], ["第一条", "第二条"])
        self.assertEqual(len(self.native.opened), 1)
        self.assertFalse(self.errors)

    async def test_three_voices_preserve_returned_clip_type_and_data(self):
        for voice, suffix, payload in (("Vivian", ".mp3", b"ID3fixture"),
                                       ("Ono_Anna", ".wav", b"RIFF0000WAVEfixture"),
                                       ("Serena", ".mp3", b"ID3another")):
            with self.subTest(voice=voice):
                self.clip = (suffix, payload, "model-v1")
                self.assertTrue(speech.prefs.set_voice(self.ui, voice))
                self.controller.toggle(voice, "朗读这一句。")
                await self.until(lambda: self.controller.state_for(voice) == "playing")
                self.assertEqual(self.fetches[-1][3:], (voice, "朗读这一句。", ""))
                self.assertEqual(self.native.opened[-1], (suffix, payload))
                self.native.completed = True
                await self.until(lambda: self.controller.current is None)
        self.assertFalse(self.errors)

    async def test_cloud_error_after_first_clip_never_replays_the_answer(self):
        self.fetch.side_effect = [self.clip, speech.SpeechError("朗读配置已切换")]
        self.controller.toggle("long", "这一段需要多次请求。" * 45)
        await self.until(lambda: self.controller.state_for("long") == "playing")
        self.native.completed = True
        await self.until(lambda: self.controller.current is None)
        self.assertEqual(self.errors, ["朗读配置已切换"])
        self.assertEqual(self.fetch.await_count, 2)
        self.assertEqual(len(self.native.opened), 1)

    async def test_unspeakable_answer_does_not_open_or_submit(self):
        self.controller.toggle("answer", "---\n🎵——")
        await self.until(lambda: self.controller.current is None)
        self.assertEqual(self.errors, ["这条回答没有可朗读的文字"])
        self.fetch.assert_not_awaited()
        self.assertFalse(self.native.calls)

    async def test_account_change_stops_a_paused_clip(self):
        self.controller.toggle("old", "模拟上一账户的语音。")
        await self.until(lambda: self.native.playing)
        self.controller.toggle("old", "模拟上一账户的语音。")
        await self.until(lambda: not self.native.playing)
        self.ui.session = {"oxygen_token": "other"}
        await self.until(lambda: self.controller.current is None)
        self.assertIsNone(self.native.path)
        self.assertFalse(self.errors)


class SpeechTextTests(unittest.TestCase):
    def test_short_answers_stay_in_a_single_request(self):
        for text in ("今天天气不错，我们下午去公园。", "嗯。好，明天一起去吧！", "好。", "山河" * 75):
            self.assertEqual(list(speech_chunks(text)), [text])

    def test_long_answer_keeps_intro_and_tail_with_other_words(self):
        text = "  嗯。好，" + "这段回答还有很多正文" * 15 + "呀。"
        parts = list(speech_chunks(text))
        self.assertEqual("".join(parts), text.strip())
        self.assertIn("正文", parts[0])
        self.assertGreater(sum(c.isalnum() for c in parts[-1]), 2)

    def test_only_speakable_segments_reach_the_service(self):
        text = "---\n|:---|---:|\n" + "—" * 72 + "\n读到这里\x00就好。"
        chunks = list(speech_chunks(text))
        self.assertTrue(all(any(c.isalnum() for c in part) for part in chunks))
        self.assertIn("读到这里 就好。", "".join(chunks))
        self.assertNotIn("|", "".join(chunks))
        self.assertEqual(list(speech_chunks("———\n🎵")), [])
        self.assertEqual(list(speech_chunks("第 2 章：AI")), ["第 2 章：AI"])

    def test_skip_fences_links_and_long_url_but_preserve_visible_names(self):
        fence = chr(96) * 3
        text = f"## **标题**\n{fence}python\nprint('hidden')\n{fence}\n[文字](https://hidden.invalid) https://test.invalid/abc。这句话。"
        parts = list(speech_chunks(text))
        self.assertEqual("".join(parts).split(), ["标题", "文字", "。这句话。"])
        long = "山河" * 1001
        segments = list(speech_chunks(long))
        self.assertEqual("".join(segments), long)
        self.assertLessEqual(len(segments[0]), 100)
        self.assertTrue(all(len(part) <= 300 for part in segments))
