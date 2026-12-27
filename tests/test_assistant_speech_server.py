"""Cloud narration through disposable Oxygen accounts and a fake HTTPS provider."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from flask import Flask, Request

import jimi_assistant_speech as mobile
import jimi_assistant_speech_server as speech
from jimi_oxygen_server import OxygenFeed


ROUTE = "/api/oxygen/assistant/speech/clip"
TEXT = "仅供离线测试的回答。"
MP3 = b"ID3" + bytes(100)
WAV = b"RIFF" + bytes(4) + b"WAVE" + bytes(100)
OPENAI = dict(id="open", name="朗读一", base_url="https://voice.example/v1",
              model="test-tts", voice="alloy, nova", api_key="private-voice-key")
DASH = dict(id="dash", name="朗读二", base_url="https://dash.example/api/v1" + speech.DASH_PATH,
            model="test-qwen", voice="Cherry，Vivian", api_key="private-dash-key")


class RetiredSpeechRouteTests(unittest.TestCase):
    def test_legacy_request_stays_local_to_the_route(self):
        app = Flask(__name__)
        app.testing = True
        speech.install_assistant_speech(app)
        with app.test_client() as client, \
                patch.object(Request, "get_data", side_effect=AssertionError("read answer")), \
                patch("socket.socket.connect", side_effect=AssertionError("outbound connection")):
            response = client.post("/api/oxygen/assistant/speech",
                                   json={"voice": "Cherry", "text": "private fixture"})
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.json["code"], "LOCAL_SPEECH_REQUIRED")
        self.assertNotIn("private fixture", response.get_data(as_text=True))
        self.assertIn("no-store", response.headers["Cache-Control"])


class CloudSpeechTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "speech_services_db.json"
        lock = threading.RLock()
        self.services = speech.SpeechServices(self.path, lock, self.save)
        self.services.save(OPENAI)
        self.services.select("open")
        self.flags = {}
        self.passwords = {"alice": "fixture-a", "bob": "fixture-b"}
        feed = OxygenFeed(temp.name, lock=lock, users=lambda: self.passwords,
                          uids=lambda: {"alice": "uid-a", "bob": "uid-b"},
                          nickname=str.title, ban=lambda _: None, policy=lambda _: {},
                          plus=lambda _: False, moderate=None,
                          flags=Mock(snapshot=lambda: {"flags": self.flags}))
        self.tokens = {user: feed.proof.authenticate({"phone": user, "password": password})[2]
                       for user, password in self.passwords.items()}
        self.app = Flask(__name__)
        self.app.testing = True
        speech.install_assistant_speech(self.app, feed, self.services)
        self.client = self.app.test_client()
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("real network")))
        self.https = self.enterContext(patch.object(speech.http.client, "HTTPSConnection"))
        self.connection = self.https.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = MP3

    @staticmethod
    def save(path, data):
        Path(path).write_text(json.dumps(data), encoding="utf-8")

    def clip(self, user="alice", **fields):
        return self.client.post(ROUTE, base_url="https://jimi.test",
                                headers={"X-JIMI-Oxygen-Token": self.tokens[user]},
                                json={"phone": user, "text": TEXT, **fields})

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.json, {"status": "error", "code": code})
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_catalog_round_trip_keeps_credentials_on_server_and_disables_on_delete(self):
        self.assertEqual(self.services.public_config(), {"name": "朗读一", "voices": ["alloy", "nova"]})
        self.services.save(dict(OPENAI, api_key="", name="改名"))
        self.assertEqual(self.services.active()["api_key"], OPENAI["api_key"])
        self.services.save(DASH)
        self.assertEqual(self.services.active()["name"], "改名")
        self.services.select("dash")
        self.assertEqual(self.services.public_config(), {"name": "朗读二", "voices": ["Cherry", "Vivian"]})
        self.services.delete("dash")
        self.assertIsNone(self.services.public_config())
        self.assert_error(self.clip(), 503, "SPEECH_UNAVAILABLE")
        self.services.select("open")
        self.services.select("")
        self.assert_error(self.clip(), 503, "SPEECH_UNAVAILABLE")
        with self.assertRaises(ValueError):
            self.services.select("dash")
        self.path.write_text("broken JSON", encoding="utf-8")
        self.assertIsNone(self.services.public_config())
        self.assert_error(self.clip(), 503, "SPEECH_UNAVAILABLE")
        self.https.assert_not_called()

    def test_bad_profiles_never_replace_saved_settings_or_reuse_keys_at_another_host(self):
        original = self.path.read_bytes()
        for changes in (dict(base_url="http://voice.example"), dict(base_url="https://user@voice.example"),
                        dict(base_url="https://voice.example/?token=x"), dict(id="../x"), dict(model=" "),
                        dict(voice="a,a"), dict(voice="a,,b"), dict(api_key="x\r\nInvalid: y"),
                        dict(base_url="https://other.example/v1", api_key="")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.services.save(dict(OPENAI, **changes))
        self.assertEqual(original, self.path.read_bytes())

    def test_https_login_scope_and_feature_switches_gate_every_request(self):
        refused = self.client.post(ROUTE, headers={"X-Forwarded-Proto": "https"},
                                   json={"phone": "alice", "text": TEXT})
        self.assert_error(refused, 403, "SPEECH_HTTPS_REQUIRED")
        no_grant = self.client.post(ROUTE, base_url="https://jimi.test",
                                    json={"phone": "alice", "password": "fixture-a", "text": TEXT})
        self.assert_error(no_grant, 401, "OXYGEN_AUTH_REQUIRED")
        self.assert_error(self.clip(phone="bob"), 401, "OXYGEN_AUTH_REQUIRED")
        self.passwords["alice"] = "new-password"
        self.assert_error(self.clip(), 401, "OXYGEN_AUTH_REQUIRED")
        for flag in ("oxygen", "oxygen_assistant", "search", "ai_search"):
            with self.subTest(flag=flag):
                self.flags = {flag: False}
                self.assert_error(self.clip("bob"), 403, "FEATURE_DISABLED")
        self.https.assert_not_called()

    def test_bad_input_never_reaches_the_provider(self):
        for changes in (dict(text=" "), dict(text=["a"]), dict(text="字" * 301),
                        dict(voice="v" * 101), dict(voice=123), dict(phone=[])):
            with self.subTest(changes=changes):
                self.assert_error(self.clip(**changes), 400, "INVALID_SPEECH")
        self.assert_error(self.clip(text="x" * 8200), 413, "INVALID_SPEECH")
        for raw in (b"not-json", b"[" * 1100 + b"]" * 1100):
            result = self.client.post(ROUTE, data=raw, base_url="https://jimi.test",
                                      content_type="application/json")
            self.assert_error(result, 400, "INVALID_SPEECH")
        self.https.assert_not_called()

    def test_mobile_to_trusted_proxy_to_dashscope_preserves_ono_anna_and_revision(self):
        # Exercise the actual phone wire format and Flask gate without a socket or real key.
        self.services.save(dict(DASH, voice="Cherry,Vivian,Ono Anna"))
        self.services.select("dash")
        proxy = Mock()
        credential = "a" * 48

        def forward(method, path, data, headers):
            self.assertEqual((method, path), ("POST", ROUTE))
            self.assertNotIn("Authorization", headers)
            result = self.client.post(path, data=data, headers={
                **headers, "X-Jimi-Tls-Proxy": credential, "X-Forwarded-Proto": "https"})
            proxy.getresponse.return_value = Mock(
                status=result.status_code, getheader=result.headers.get, read=Mock(return_value=result.data))

        proxy.request.side_effect = forward
        self.https.side_effect = lambda host, *a, **kw: proxy if host == "jimi.test" else self.connection
        self.response.read.return_value = json.dumps({"output": {"audio": {
            "data": base64.b64encode(WAV).decode("ascii")}}}).encode()
        with patch.dict(os.environ, JIMI_VAULT_TLS_PROXY_TOKEN=credential):
            token = self.tokens["alice"]
            suffix, audio, revision = mobile._request_clip(
                "https://jimi.test", "alice", token, "Ono Anna", TEXT, "")
            self.assertEqual((suffix, audio), (".wav", WAV))
            sent = json.loads(self.connection.request.call_args.args[2])
            self.assertEqual(sent["input"]["voice"], "Ono Anna")
            self.assertNotIn(token, str(self.connection.request.call_args))
            self.services.select("open")
            with self.assertRaisesRegex(mobile.SpeechError, "切换"):
                mobile._request_clip("https://jimi.test", "alice", token, "Ono Anna", TEXT, revision)
            self.connection.request.assert_called_once()

    def test_openai_forwards_only_expected_fields_and_blocks_mid_answer_switch(self):
        result = self.clip(voice="nova", api_key="client-key", model="unsafe", password="private")
        self.assertEqual((result.status_code, result.data, result.mimetype), (200, MP3, "audio/mpeg"))
        self.assertIn("no-store", result.headers["Cache-Control"])
        revision = result.headers["X-Jimi-Speech-Revision"]
        self.https.assert_called_once_with("voice.example", None, timeout=25)
        method, path, body, headers = self.connection.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/audio/speech"))
        self.assertEqual(json.loads(body), {"model": "test-tts", "input": TEXT,
                                           "voice": "nova", "response_format": "mp3"})
        self.assertEqual(headers, {"Content-Type": "application/json",
                                   "Authorization": "Bearer " + OPENAI["api_key"]})
        self.response.read.assert_called_once_with(speech.MAX_AUDIO + 1)
        self.connection.close.assert_called_once()
        self.assertEqual(self.clip(revision=revision, voice="removed").status_code, 200)
        self.assertEqual(json.loads(self.connection.request.call_args.args[2])["voice"], "alloy")
        self.services.save(DASH)
        self.services.select("dash")
        self.assert_error(self.clip(revision=revision), 409, "SPEECH_CHANGED")
        self.assertEqual(self.https.call_count, 2)

    def test_dashscope_inline_and_signed_audio_never_forward_authorization_to_storage(self):
        self.services.save(DASH)
        self.services.select("dash")
        inline = {"data": base64.b64encode(WAV).decode("ascii")}
        url = "http://dashscope-result-sh.oss-cn-shanghai.aliyuncs.com/tmp/clip?Signature=fake"
        self.response.read.side_effect = [json.dumps({"output": {"audio": audio}}).encode()
                                          for audio in (inline, {"url": url})] + [WAV]
        for _ in range(2):
            result = self.clip(voice="Vivian")
            self.assertEqual((result.status_code, result.data, result.mimetype), (200, WAV, "audio/wav"))
        method, path, body, headers = self.connection.request.call_args_list[0].args
        self.assertEqual((method, path), ("POST", "/api/v1" + speech.DASH_PATH))
        self.assertEqual(headers["Authorization"], "Bearer " + DASH["api_key"])
        self.assertEqual(json.loads(body), {"model": DASH["model"],
                         "input": {"text": TEXT, "voice": "Vivian", "language_type": "Auto"}})
        self.assertEqual(self.https.call_args.args[0], "dashscope-result-sh.oss-cn-shanghai.aliyuncs.com")
        self.connection.request.assert_called_with("GET", "/tmp/clip?Signature=fake")
        self.assertEqual(self.connection.close.call_count, 3)

    def test_untrusted_or_redirected_audio_cannot_trigger_a_second_request(self):
        self.services.save(DASH)
        self.services.select("dash")
        for host in ("untrusted.example", "dashscope-result.oss-cn-shanghai.aliyuncs.com.example",
                     "user@dashscope-result.oss-cn-shanghai.aliyuncs.com", "127.0.0.1"):
            self.response.read.return_value = json.dumps({"output": {"audio": {
                "url": f"https://{host}/clip?Signature=secret"}}}).encode()
            self.assert_error(self.clip(), 502, "SPEECH_PROVIDER_ERROR")
        self.response.status = 302
        self.assert_error(self.clip(), 502, "SPEECH_PROVIDER_ERROR")
        self.assertEqual(self.https.call_count, 5)
        self.assertEqual(self.connection.close.call_count, 5)

    def test_provider_errors_release_slots_and_redact_credentials_and_text(self):
        self.response.read.side_effect = [OSError(OPENAI["api_key"] + TEXT + "?Signature=private"),
                                          b"<html>service error</html>", b"ID3", bytes(64),
                                          MP3 + bytes(speech.MAX_AUDIO), MP3]
        with self.assertNoLogs(self.app.logger, level="WARNING"):
            for _ in range(5):
                self.assert_error(self.clip(), 502, "SPEECH_PROVIDER_ERROR")
            self.assertEqual(self.clip().data, MP3)
        self.assertEqual(self.connection.close.call_count, 6)

    def test_paid_requests_are_rate_limited_per_authenticated_account(self):
        with patch.object(speech.time, "monotonic", return_value=1000) as now:
            for _ in range(30):
                self.assertEqual(self.clip().status_code, 200)
            self.assert_error(self.clip(), 429, "SPEECH_BUSY")
            self.assertEqual(self.clip("bob").status_code, 200)
            now.return_value += 61
            self.assertEqual(self.clip().status_code, 200)
        self.assertEqual(self.https.call_count, 32)

    def test_concurrent_requests_have_bounded_audio_buffers_and_release_them(self):
        started = threading.Barrier(5, timeout=5)
        finish = threading.Event()

        def wait_for_release(*_args):
            started.wait()
            self.assertTrue(finish.wait(5))
            return MP3

        def send():
            return self.app.test_client().post(ROUTE, base_url="https://jimi.test",
                headers={"X-JIMI-Oxygen-Token": self.tokens["alice"]},
                json={"phone": "alice", "text": TEXT})

        self.response.read.side_effect = wait_for_release
        with ThreadPoolExecutor(max_workers=4) as pool:
            requests = [pool.submit(send) for _ in range(4)]
            try:
                started.wait()
                self.assert_error(self.clip("bob"), 429, "SPEECH_BUSY")
                self.assertEqual(self.https.call_count, 4)
            finally:
                finish.set()
            for job in requests:
                self.assertEqual(job.result().data, MP3)
        self.response.read.side_effect = None
        self.assertEqual(self.clip("bob").data, MP3)
