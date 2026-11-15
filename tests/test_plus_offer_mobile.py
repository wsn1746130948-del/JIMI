# 测试阅读说明：本文件覆盖“手机订阅价格及收款码展示”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Subscription transport and packaging boundaries, without a live service."""

import base64
import fnmatch
import io
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import Mock, patch
import zipfile

import build_apk
import jimitalk_phone as app


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


class PlusOfferTransportTests(unittest.TestCase):
    def setUp(self):
        self.api = app.ApiClient("https://fixture.invalid")
        self.api.account_phone = "fixture-account"
        self.api.request = Mock()

    def test_offer_is_metadata_only_and_unconfigured_price_stays_unknown(self):
        for price in ("0.00", "19.90", None):
            self.api.request.return_value = {"status": "success", "offer": {
                "price": price, "payment_available": True, "ignored_field": "not persisted"}}
            self.assertEqual(self.api.plus_offer(), {"offer": {"price": price, "payment_available": True}})
        self.api.request.assert_called_with("GET", "/api/plus_offer", timeout=8)

    def test_malformed_offer_does_not_show_a_guessed_or_negative_price(self):
        for offer in (None, {}, {"price": "-1.00", "payment_available": True},
                      {"price": 19.9, "payment_available": True},
                      {"price": "1e3", "payment_available": True},
                      {"price": "１２.００", "payment_available": True},
                      {"price": "19.90", "payment_available": 1}):
            with self.subTest(offer=offer):
                self.api.request.return_value = {"offer": offer}
                with self.assertRaises(app.ApiError):
                    self.api.plus_offer()

    def test_code_is_fetched_each_time_and_decoded_in_memory_without_file_writes(self):
        self.api.request.return_value = {"image_base64": base64.b64encode(PNG).decode(),
                                         "mime_type": "image/png"}
        with patch("builtins.open", side_effect=AssertionError("QR must stay in memory")):
            for _ in range(2):
                self.assertEqual(self.api.plus_payment_code(), {"content": PNG, "extension": "png"})
        self.assertEqual(self.api.request.call_count, 2)
        self.api.request.assert_called_with("GET", "/api/plus_payment_code", timeout=12)

    def test_unsupported_mismatched_empty_and_oversized_images_are_rejected(self):
        cases = [
            {"image_base64": "bad base64!", "mime_type": "image/png"},
            {"image_base64": "", "mime_type": "image/png"},
            {"image_base64": base64.b64encode(PNG).decode(), "mime_type": "image/jpeg"},
            {"image_base64": base64.b64encode(b"<svg></svg>").decode(), "mime_type": "image/svg+xml"},
            {"image_base64": "A" * 2_796_205, "mime_type": "image/png"},
            {"image_base64": base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x" * (2 * 1024 * 1024)).decode(),
             "mime_type": "image/png"},
        ]
        for response in cases:
            with self.subTest(mime=response["mime_type"], size=len(response["image_base64"])):
                self.api.request.return_value = response
                with self.assertRaises(app.ApiError) as caught:
                    self.api.plus_payment_code()
                self.assertEqual(caught.exception.code, "INVALID_RESPONSE")

    def test_subscribe_failure_is_not_replaced_with_an_old_code(self):
        self.api.request.side_effect = app.ApiError("服务端离线", code="CONNECTION_ERROR")
        with self.assertRaises(app.ApiError) as caught:
            self.api.plus_payment_code()
        self.assertEqual(caught.exception.code, "CONNECTION_ERROR")

    def test_actual_server_offer_and_replaced_code_reach_the_phone_without_a_live_socket(self):
        from test_plus_payment_server import PlusPaymentServerTests, picture

        server = PlusPaymentServerTests()
        server.setUp()
        self.addCleanup(server.doCleanups)
        original = server.configured()
        client = app.ApiClient("https://fixture.invalid")
        client.account_phone = "fixture"

        def serve(request, **kwargs):
            path = app.urllib.parse.urlsplit(request.full_url).path
            response = server.client.get(path, headers=dict(request.header_items()))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store, private")
            return io.BytesIO(response.data)

        with patch.object(app.urllib.request, "urlopen", side_effect=serve):
            self.assertEqual(client.plus_offer(), {"offer": {"price": "12.50", "payment_available": True}})
            self.assertEqual(client.plus_payment_code()["content"], original)
            replaced = picture(color="red")
            server.server["save_plus_payment_code"](replaced)
            self.assertNotEqual(original, replaced)
            self.assertEqual(client.plus_payment_code()["content"], replaced)


class PlusPaymentPackagingTests(unittest.TestCase):
    def test_server_payment_images_and_atomic_residue_are_excluded(self):
        root = Path(__file__).resolve().parents[1]
        config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        cleanup = config["tool"]["flet"]["cleanup"]["app_files"]
        for name in ("plus_payment_code.bin", "plus_payment_code.fixture.tmp"):
            self.assertTrue(any(fnmatch.fnmatchcase(name, pattern) for pattern in build_apk.EXCLUDE_PATTERNS))
            self.assertTrue(any(fnmatch.fnmatchcase(name, pattern) for pattern in cleanup))
        self.assertIn("jimi_plus_ui.py", build_apk.REQUIRED_APP_FILES)

    def test_apk_verification_refuses_a_server_payment_code(self):
        root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(dir=root, prefix="plus-package-") as temporary:
            for name in ("plus_payment_code.bin", "plus_payment_code.fixture.tmp"):
                app_bytes = io.BytesIO()
                with zipfile.ZipFile(app_bytes, "w") as source:
                    source.writestr(name, PNG)
                output = Path(temporary) / "fixture.apk"
                with zipfile.ZipFile(output, "w") as apk:
                    apk.writestr("assets/app.zip", app_bytes.getvalue())
                with self.assertRaises(ValueError):
                    build_apk.verify_apk(output)


if __name__ == "__main__":
    unittest.main()
