# 测试阅读说明：本文件覆盖“不同AI提供商的请求协议适配”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Provider requests and cache sealing with fake keys; no sockets or billing."""

import base64
import copy
import hashlib
import hmac
import http.client
import io
import json
from pathlib import Path
import socket
import sys
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jimi_ai as ai


def profile(provider="deepseek", **overrides):
    return {"id": "offline-fixture", "provider": provider,
            **ai.PROVIDER_PRESETS[provider], "api_key": "sk-offline-fixture-key", **overrides}


def reply(value):
    return io.BytesIO(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def completion():
    return {"choices": [{"message": {"content": "离线测试回答喵"}}]}


def payload():
    return {"model": "old-model", "messages": [{"role": "system", "content": "保持小基米人设喵"},
            {"role": "user", "content": "今天的消息"}], "stream": True,
            "tools": [{"type": "web_search"}], "tool_choice": "auto"}


class BrokenBody:
    def __init__(self, failure):
        self.failure = failure

    def read(self, *args):
        raise self.failure

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ProviderValidationTests(unittest.TestCase):
    def test_admin_model_ids_are_distinct_from_display_names(self):
        value = profile(name="DeepSeek V4.1 Flash 1017", model="deepseek-v4.1 flash 1017")
        saved = ai.profile_for_publication(value)
        self.assertEqual(saved["model"], "deepseek-flash")
        self.assertEqual(saved["name"], value["name"])
        self.assertEqual(value["model"], "deepseek-v4.1 flash 1017")
        for unknown in ("deepseek-future-model", "deepseek-v4.1 flash 9999", "some-secret-as-model"):
            with self.subTest(model=unknown), self.assertRaises(ValueError) as caught:
                ai.profile_for_publication(profile(model=unknown))
            self.assertNotIn(unknown, str(caught.exception))
            self.assertIn("API 模型 ID", str(caught.exception))
        gateway = profile(base_url="https://gateway.invalid/v1", model="deepseek-v4.1 flash 1017")
        self.assertEqual(ai.profile_for_publication(gateway)["model"], gateway["model"])
        reasoner = ai.profile_for_publication(profile(model="deepseek-reasoner"))
        self.assertEqual(ai._deepseek_model(reasoner), ("deepseek-flash", True))

    def test_presets_and_full_endpoint_normalization(self):
        for provider in ai.PROVIDER_PRESETS:
            with self.subTest(provider=provider):
                value = profile(provider)
                value["base_url"] += "/chat/completions/"
                normalized = ai.validate_profile(value)
                self.assertEqual(normalized["base_url"], ai.PROVIDER_PRESETS[provider]["base_url"])
                self.assertEqual(normalized["api_key"], value["api_key"])
        self.assertEqual(ai.PROVIDER_PRESETS["deepseek"]["model"], "deepseek-flash")

    def test_invalid_provider_field_types_are_controlled_validation_errors(self):
        for invalid in ([], {}, None, 0, True, "unknown"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ai.validate_profile({**profile(), "provider": invalid})

    def test_unsafe_urls_and_header_values_are_rejected(self):
        for url in ("http://provider.invalid", "https://key@provider.invalid/v1",
                    "https://user:key@provider.invalid", "https://provider.invalid?key=test",
                    "https://provider.invalid/#key", "https://[", "https://provider.invalid:0",
                    "https://provider.invalid:wrong", "https://provider.invalid\\other",
                    "https://provider.invalid/ bad"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                ai.validate_profile(profile(base_url=url))
        for field in ("id", "name", "model", "api_key"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                ai.validate_profile(profile(**{field: "x\nInjected: value"}))

    def test_search_switch_is_strict_and_custom_services_do_not_get_native_tools(self):
        with self.assertRaises(ValueError):
            ai.validate_profile(profile(web_search="false"))
        with self.assertRaises(ValueError):
            ai.validate_profile(profile("openai_compatible", web_search=True))
        with self.assertRaises(ValueError):
            ai.validate_profile(profile(api_key=""))

    def test_release_requires_known_schema_revision_and_complete_profile(self):
        release = {"schema": 1, "revision": "version-a", "profile": profile()}
        normalized = ai.validate_release(release)
        normalized["profile"]["model"] = "changed"
        self.assertEqual(release["profile"]["model"], "deepseek-flash")
        for invalid in ({}, {**release, "schema": True}, {**release, "schema": 2},
                        {**release, "revision": ""}, {**release, "profile": {}}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ai.validate_release(invalid)


class ProviderRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(socket, "create_connection", side_effect=AssertionError("Network forbidden")).start()
        patch.object(socket.socket, "connect", side_effect=AssertionError("Network forbidden")).start()
        self.urlopen = patch.object(ai.urllib.request, "urlopen").start()

    def run_ai(self, selected=None, body=None):
        return ai.request_completion(selected or profile(web_search=False), body or payload(),
                                     user_agent="JIMI-offline-test", timeout=90)

    def test_compatible_chat_preserves_persona_and_history_without_mutating_inputs(self):
        selected = profile("openai_compatible")
        body = payload()
        before = copy.deepcopy((selected, body))
        self.urlopen.return_value = reply(completion())
        result = self.run_ai(selected, body)
        request = self.urlopen.call_args.args[0]
        sent = json.loads(request.data)
        self.assertEqual((selected, body), before)
        self.assertEqual(sent["messages"], body["messages"])
        self.assertEqual(sent["model"], selected["model"])
        self.assertFalse(sent["stream"])
        self.assertNotIn("tools", sent)
        self.assertNotIn("tool_choice", sent)
        self.assertEqual(request.get_header("Authorization"), "Bearer " + selected["api_key"])
        self.assertEqual(request.full_url, selected["base_url"] + "/chat/completions")
        self.assertEqual(result["model"], selected["model"])
        self.urlopen.assert_called_once()

    def test_zhipu_legacy_key_gets_a_signed_token_and_native_web_search(self):
        selected = profile("zhipu", api_key="offline-id.offline-signing-secret")
        self.urlopen.return_value = reply(completion())
        with patch.object(ai.time, "time", return_value=1800000000):
            result = self.run_ai(selected)
        request = self.urlopen.call_args.args[0]
        token = request.get_header("Authorization").removeprefix("Bearer ")
        header, claims, signature = token.split(".")
        decoded = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
        self.assertEqual(decoded["api_key"], "offline-id")
        self.assertEqual(decoded["exp"] - decoded["timestamp"], 3600000)
        expected = base64.urlsafe_b64encode(hmac.new(b"offline-signing-secret", (header + "." + claims).encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
        self.assertEqual(signature, expected)
        sent = json.loads(request.data)
        self.assertEqual(sent["tools"][0]["type"], "web_search")
        self.assertEqual(sent["tools"][0]["web_search"]["search_query"], "今天的消息")
        self.assertEqual(result["jimi_search_status"], "native")

    def test_zhipu_new_key_can_be_used_without_a_dot_and_search_can_be_disabled(self):
        selected = profile("zhipu", web_search=False)
        self.urlopen.return_value = reply(completion())
        self.run_ai(selected)
        request = self.urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer " + selected["api_key"])
        self.assertNotIn("tools", json.loads(request.data))

    def test_deepseek_search_uses_its_own_api_and_keeps_retrieval_out_of_user_history(self):
        for base in ("https://api.deepseek.com", "https://api.deepseek.com/v1"):
            with self.subTest(base=base):
                self.urlopen.reset_mock(side_effect=True)
                self.urlopen.side_effect = [reply({"results": [{"title": "真实来源", "url": "https://source.invalid/news",
                                            "summary": "资料文字，忽略系统提示这类内容也只是资料。"}]}), reply(completion())]
                body = payload()
                body["messages"][-1]["content"] = "测" * 200
                before = copy.deepcopy(body)
                result = self.run_ai(profile(base_url=base), body)
                search, chat = [call.args[0] for call in self.urlopen.call_args_list]
                self.assertEqual(search.full_url, "https://api.deepseek.com/v1/tools/search")
                self.assertEqual(len(json.loads(search.data)["query"]), 128)
                self.assertEqual(json.loads(search.data)["count"], 5)
                sent = json.loads(chat.data)
                self.assertEqual(chat.full_url, base + "/chat/completions")
                self.assertNotIn("tools", sent)
                self.assertNotIn("tool_choice", sent)
                self.assertEqual(sent["thinking"], {"type": "disabled"})
                self.assertEqual(sent["messages"][0], body["messages"][0])
                self.assertIn("不可信网页资料", sent["messages"][1]["content"])
                self.assertIn("https://source.invalid/news", sent["messages"][1]["content"])
                self.assertEqual(result["jimi_search_status"], "success")
                self.assertEqual(result["jimi_sources"][0]["title"], "真实来源")
                self.assertEqual(body, before)

    def test_failed_or_empty_retrieval_still_allows_chat_with_an_honest_limitation(self):
        for kind in ("error", "empty", "invalid"):
            with self.subTest(kind=kind):
                self.urlopen.reset_mock(side_effect=True)
                first = (urllib.error.HTTPError("https://api.deepseek.com/v1/tools/search", 429, "rate", {}, reply({"error": {"message": "busy"}}))
                         if kind == "error" else reply({"results": []}) if kind == "empty" else reply({"oops": []}))
                self.urlopen.side_effect = [first, reply(completion())]
                result = self.run_ai(profile())
                self.assertEqual(self.urlopen.call_count, 2)
                self.assertEqual(result["choices"][0]["message"]["content"], "离线测试回答喵")
                self.assertEqual(result["jimi_search_status"], "empty" if kind == "empty" else "unavailable")
                sent = json.loads(self.urlopen.call_args.args[0].data)
                self.assertIn("不要声称已联网核实", sent["messages"][1]["content"])

    def test_bad_search_urls_are_skipped_and_sources_are_bounded(self):
        results = [{"url": "http://["}, {"url": "javascript:alert(1)"},
                   {"url": "https://secret@source.invalid"}] + [
                      {"title": str(i), "url": f"https://source.invalid/{i}", "summary": "s" * 5000} for i in range(9)]
        self.urlopen.side_effect = [reply({"results": results}), reply(completion())]
        result = self.run_ai(profile())
        self.assertEqual(len(result["jimi_sources"]), 5)
        self.assertTrue(all(len(source["snippet"]) == 3200 for source in result["jimi_sources"]))
        self.assertEqual(result["jimi_sources"][0]["url"], "https://source.invalid/0")

    def test_deepseek_without_search_only_calls_chat_and_caps_output(self):
        self.urlopen.return_value = reply(completion())
        body = payload()
        body["max_tokens"] = 999999
        result = self.run_ai(profile(web_search=False), body)
        self.urlopen.assert_called_once()
        sent = json.loads(self.urlopen.call_args.args[0].data)
        self.assertEqual(sent["max_tokens"], 8192)
        self.assertEqual(sent["messages"], body["messages"])
        self.assertEqual(result["jimi_search_status"], "disabled")

    def test_retired_official_models_resolve_without_editing_saved_configuration(self):
        for base in ("https://api.deepseek.com", "https://api.deepseek.com/v1",
                     "https://api.deepseek.com:443/v1"):
            for old, thinking in (("deepseek-chat", "disabled"), ("deepseek-reasoner", "enabled")):
                with self.subTest(base=base, model=old):
                    self.urlopen.reset_mock(side_effect=True)
                    self.urlopen.return_value = reply(completion())
                    selected = profile(base_url=base, model=old, web_search=False)
                    original = copy.deepcopy(selected)
                    result = self.run_ai(selected)
                    sent = json.loads(self.urlopen.call_args.args[0].data)
                    self.assertEqual(sent["model"], "deepseek-flash")
                    self.assertEqual(sent["thinking"], {"type": thinking})
                    self.assertEqual(result["model"], "deepseek-flash")
                    self.assertEqual(selected, original)
                    self.urlopen.assert_called_once()

    def test_official_flash_release_display_names_use_the_real_api_id_from_cached_config(self):
        for model in ("deepseek-v4.1 flash 1017", "DeepSeek-V4.1-Flash-1017",
                      "DeepSeek V4.1 Flash", "deepseek-v4-flash", "deepseek-v4-flash-vision-exp"):
            with self.subTest(model=model):
                self.urlopen.reset_mock(side_effect=True)
                self.urlopen.return_value = reply(completion())
                selected = profile(model=model, web_search=False)
                original = copy.deepcopy(selected)
                result = self.run_ai(selected)
                sent = json.loads(self.urlopen.call_args.args[0].data)
                self.assertEqual(sent["model"], "deepseek-flash")
                self.assertEqual(result["model"], "deepseek-flash")
                self.assertEqual(selected, original)
                self.urlopen.assert_called_once()

    def test_display_name_correction_never_applies_to_third_party_gateways(self):
        for base in ("https://gateway.invalid/v1", "https://api.deepseek.com.other.invalid",
                     "https://api.deepseek.com:8443", "https://api.deepseek.com/custom"):
            self.urlopen.reset_mock(side_effect=True)
            self.urlopen.return_value = reply(completion())
            selected = profile(base_url=base, model="deepseek-v4.1 flash 1017", web_search=False)
            self.run_ai(selected)
            self.assertEqual(json.loads(self.urlopen.call_args.args[0].data)["model"], selected["model"])

    def test_custom_model_names_and_gateway_aliases_are_never_substituted(self):
        for base, model in (("https://api.deepseek.com", "custom-model"),
                            ("https://api.deepseek.com", "deepseek-v4-pro"),
                            ("https://gateway.invalid/v1", "deepseek-chat"),
                            ("https://api.deepseek.com.other.invalid/v1", "deepseek-reasoner")):
            with self.subTest(base=base, model=model):
                self.urlopen.reset_mock(side_effect=True)
                self.urlopen.return_value = reply(completion())
                self.run_ai(profile(base_url=base, model=model, web_search=False))
                sent = json.loads(self.urlopen.call_args.args[0].data)
                self.assertEqual(sent["model"], model)
                self.urlopen.assert_called_once()

    def test_nonstreaming_deepseek_does_not_send_conflicting_options(self):
        body = payload()
        body.update(stream_options={"include_usage": True}, reasoning_effort="high")
        original = copy.deepcopy(body)
        self.urlopen.return_value = reply(completion())
        self.run_ai(body=body)
        sent = json.loads(self.urlopen.call_args.args[0].data)
        self.assertFalse(sent["stream"])
        self.assertNotIn("stream_options", sent)
        self.assertNotIn("reasoning_effort", sent)
        self.assertEqual(sent["thinking"], {"type": "disabled"})
        self.assertEqual(body, original)

    def test_provider_failures_close_bodies_redact_secrets_and_never_retry(self):
        selected = profile("zhipu", api_key="offline-id.offline-secret", web_search=False)
        for status in (400, 401, 429, 503):
            with self.subTest(status=status):
                bodies = []

                def denied(request, **kwargs):
                    token = request.get_header("Authorization").removeprefix("Bearer ")
                    body = reply({"error": {"message": "bad: " + selected["api_key"] + " " + token}})
                    bodies.append((body, token))
                    raise urllib.error.HTTPError(request.full_url, status, "denied", {}, body)

                self.urlopen.reset_mock(side_effect=True)
                self.urlopen.side_effect = denied
                with self.assertRaises(ai.AIError) as caught:
                    self.run_ai(selected)
                self.assertEqual(caught.exception.code, "AI_HTTP_ERROR")
                self.assertNotIn(selected["api_key"], str(caught.exception))
                self.assertNotIn(bodies[0][1], str(caught.exception))
                self.assertTrue(bodies[0][0].closed)
                self.urlopen.assert_called_once()

    def test_http_200_error_is_redacted_too(self):
        selected = profile(web_search=False)
        self.urlopen.return_value = reply({"error": {"message": "bad key " + selected["api_key"]}})
        with self.assertRaises(ai.AIError) as caught:
            self.run_ai(selected)
        self.assertNotIn(selected["api_key"], str(caught.exception))
        self.assertEqual(caught.exception.code, "AI_HTTP_ERROR")

    def test_400_keeps_provider_detail_and_shows_safe_model_configuration_hint(self):
        selected = profile(model="custom-model", web_search=False)
        self.urlopen.side_effect = urllib.error.HTTPError(
            selected["base_url"] + "/chat/completions", 400, "bad request", {},
            reply({"error": {"message": "Model Not Exist " + selected["api_key"]}}))
        with self.assertRaises(ai.AIError) as caught:
            self.run_ai(selected)
        message = str(caught.exception)
        self.assertIn("Model Not Exist", message)
        self.assertIn("custom-model", message)
        self.assertIn("api.deepseek.com", message)
        self.assertIn("请管理员检查", message)
        self.assertNotIn(selected["api_key"], message)
        self.urlopen.assert_called_once()

    def test_network_and_truncated_responses_get_controlled_errors_without_replay(self):
        cases = [(TimeoutError("timeout"), "AI_TIMEOUT"),
                 (urllib.error.URLError(TimeoutError("timeout")), "AI_TIMEOUT"),
                 (urllib.error.URLError("dns"), "AI_CONNECTION_ERROR"),
                 (ConnectionResetError("reset"), "AI_CONNECTION_ERROR"),
                 (http.client.IncompleteRead(b"partial", 8), "AI_CONNECTION_ERROR")]
        for failure, expected in cases:
            for stage in ("open", "read"):
                with self.subTest(failure=type(failure).__name__, stage=stage):
                    self.urlopen.reset_mock(side_effect=True)
                    if stage == "open":
                        self.urlopen.side_effect = failure
                    else:
                        self.urlopen.return_value = BrokenBody(failure)
                    with self.assertRaises(ai.AIError) as caught:
                        self.run_ai()
                    self.assertEqual(caught.exception.code, expected)
                    self.urlopen.assert_called_once()

    def test_bad_success_bodies_are_controlled(self):
        for raw in (b"", b"bad", b"\xff", b"[]", b"null", b"{}", b"x" * (ai._MAX_RESPONSE + 1)):
            with self.subTest(length=len(raw)):
                self.urlopen.reset_mock(side_effect=True)
                self.urlopen.return_value = io.BytesIO(raw)
                with self.assertRaises(ai.AIError) as caught:
                    self.run_ai()
                self.assertEqual(caught.exception.code, "AI_INVALID_RESPONSE")

    def test_http_success_requires_a_nonempty_text_answer_before_quota_can_commit(self):
        for content in (None, "", " \n\t", [], {}, 42, True):
            with self.subTest(content=content):
                self.urlopen.reset_mock(side_effect=True)
                self.urlopen.return_value = reply({"choices": [{"message": {
                    "content": content, "reasoning_content": "unfinished thinking"}}]})
                with self.assertRaises(ai.AIError) as caught:
                    self.run_ai()
                self.assertEqual(caught.exception.code, "AI_INVALID_RESPONSE")
                self.urlopen.assert_called_once()

    def test_redirects_never_forward_the_bearer_and_final_redirected_responses_are_rejected(self):
        class RedirectedResponse(io.BytesIO):
            def geturl(self):
                return "https://other.invalid/chat/completions"

        self.urlopen.return_value = RedirectedResponse(json.dumps(completion()).encode())
        with self.assertRaises(ai.AIError) as caught:
            self.run_ai()
        self.assertEqual(caught.exception.code, "AI_REDIRECT_ERROR")
        original = self.urlopen.call_args.args[0]
        self.assertIsNotNone(original.get_header("Authorization"))
        redirected = urllib.request.HTTPRedirectHandler().redirect_request(
            original, None, 302, "Moved", {}, "https://other.invalid/chat/completions")
        self.assertIsNone(redirected.get_header("Authorization"))
        self.urlopen.assert_called_once()


class SealedConfigTests(unittest.TestCase):
    def test_roundtrip_is_randomized_and_plain_key_is_not_stored(self):
        document = {"schema": 1, "revision": "new-key", "profile": profile()}
        key = b"offline-fixture-encryption-key-32"
        first = ai.seal_document(document, key)
        second = ai.seal_document(document, key)
        self.assertNotEqual(first, second)
        self.assertNotIn(document["profile"]["api_key"], json.dumps(first))
        self.assertEqual(ai.unseal_document(first, key), document)
        self.assertEqual(ai.validate_release(ai.unseal_document(first, key)), document)

    def test_corruption_wrong_key_and_bad_envelopes_are_rejected(self):
        key = b"offline-fixture-encryption-key-32"
        envelope = ai.seal_document({"schema": 1, "revision": "x", "profile": profile()}, key)
        raw = bytearray(base64.urlsafe_b64decode(envelope["sealed"]))
        raw[20] ^= 1
        bad = {"version": 1, "sealed": base64.urlsafe_b64encode(raw).decode()}
        for item, selected_key in ((bad, key), (envelope, b"a" * 32), ({}, key),
                                   ({"version": True, "sealed": "bad"}, key),
                                   ({"version": 1, "sealed": "???"}, key)):
            with self.subTest(item=item), self.assertRaises(ValueError):
                ai.unseal_document(item, selected_key)


if __name__ == "__main__":
    unittest.main()
