# 测试阅读说明：本文件覆盖“服务端价格和收款码上传”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Plus offer/payment-code routes use only synthetic images and temporary files."""

import base64
import builtins
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from test_ai_provider_server import isolated_server
from test_plus_server import admin_widgets


def picture(fmt="PNG", color="blue"):
    output = io.BytesIO()
    with Image.new("RGB", (24, 24), color) as image:
        image.save(output, format=fmt)
    return output.getvalue()


class PlusPaymentServerTests(unittest.TestCase):
    def setUp(self):
        self.server, self.files, self.databases, self.client = isolated_server()
        base = Path(__file__).resolve().parents[1] / ".flet"
        base.mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="plus-payment-test-", dir=base)
        self.folder = Path(temporary.name).resolve()
        self.assertTrue(self.folder.is_relative_to(base.resolve()))
        self.addCleanup(temporary.cleanup)
        self.code = self.folder / "plus_payment_code.bin"
        self.headers = {"X-Jimi-Account": "fixture"}
        self.now = 1800000000.0
        self.server.update(
            PLUS_PAYMENT_CODE=str(self.code), tempfile=tempfile,
            time=SimpleNamespace(time=lambda: self.now, strftime=time.strftime, localtime=time.localtime),
            open=lambda path, *args, **kwargs: io.StringIO(self.files[path])
                if path in {"config", "plus"} else builtins.open(path, *args, **kwargs),
            os=SimpleNamespace(
                path=SimpleNamespace(
                    exists=lambda path: path in self.files if path in {"config", "plus"} else os.path.exists(path),
                    isfile=os.path.isfile, dirname=os.path.dirname, abspath=os.path.abspath),
                makedirs=os.makedirs, fdopen=os.fdopen, fsync=os.fsync, replace=os.replace, remove=os.remove),
        )

    def offer(self):
        return self.client.get("/api/plus_offer", headers=self.headers)

    def image(self, **kwargs):
        return self.client.get("/api/plus_payment_code", headers=self.headers, **kwargs)

    def configured(self):
        self.server["save_plus_offer_price"]("12.50")
        raw = picture()
        self.server["save_plus_payment_code"](raw)
        return raw

    def assert_no_store(self, response):
        self.assertEqual(response.headers["Cache-Control"], "no-store, private")
        self.assertEqual(response.headers["Pragma"], "no-cache")
        self.assertEqual(response.headers["Expires"], "0")
        self.assertNotIn("ETag", response.headers)

    def test_unconfigured_offer_has_no_price_and_image_errors_are_explicit(self):
        offer = self.offer()
        self.assertEqual(offer.json, {"status": "success", "offer": {"price": None, "payment_available": False}})
        self.assert_no_store(offer)
        missing_price = self.image()
        self.assertEqual(missing_price.status_code, 409)
        self.assertEqual(missing_price.json["code"], "PLUS_OFFER_UNAVAILABLE")
        self.assert_no_store(missing_price)
        self.server["save_plus_offer_price"]("5")
        self.assertEqual(self.offer().json["offer"], {"price": "5.00", "payment_available": False})
        missing_code = self.image()
        self.assertEqual(missing_code.status_code, 404)
        self.assertEqual(missing_code.json["code"], "PLUS_PAYMENT_CODE_UNAVAILABLE")
        self.assert_no_store(missing_code)

    def test_price_normalization_preserves_membership_usage_and_other_store_fields(self):
        self.server["save_plus_policy"](3, 0)
        self.server["set_user_plus"]("fixture", True, 3600)
        store = self.server["load_plus_store"]()
        store["unrelated"] = {"keep": True}
        self.files["plus"] = json.dumps(store)
        original = copy.deepcopy(store)
        for source, expected in (("12", "12.00"), ("12.3", "12.30"), ("000.50", "0.50"), (" 0 ", "0.00"),
                                 ("000000012.30", "12.30"), ("999999.99", "999999.99")):
            with self.subTest(source=source):
                self.assertEqual(self.server["save_plus_offer_price"](source), expected)
                self.assertEqual(self.offer().json["offer"]["price"], expected)
        current = self.server["load_plus_store"]()
        self.assertEqual({key: value for key, value in current.items() if key != "offer"}, original)
        before = copy.deepcopy(self.files)
        for invalid in (True, 1, 1.2, "-1", "12.345", "NaN", "Infinity", "1e3", "1,000", "１２.００", "1" * 33,
                        "1000000", "1000000.00", "000001000000.00"):
            with self.subTest(price=invalid), self.assertRaises(ValueError):
                self.server["save_plus_offer_price"](invalid)
        self.assertEqual(self.files, before)
        self.server["save_plus_offer_price"]("")
        self.assertIsNone(self.offer().json["offer"]["price"])
        self.assertTrue(self.server["plus_status_for"]("fixture")["enabled"])

    def test_invalid_image_inputs_do_not_replace_existing_original_bytes(self):
        original = self.configured()
        invalid = [b"", b"not-an-image", b"\x89PNG\r\n\x1a\ninvalid", picture("GIF"),
                   picture("JPEG")[:-20], b"x" * (2 * 1024 * 1024 + 1)]
        frames = io.BytesIO()
        with Image.new("RGB", (24, 24), "red") as first, Image.new("RGB", (24, 24), "green") as second:
            first.save(frames, format="PNG", save_all=True, append_images=[second])
        invalid.append(frames.getvalue())
        for raw in invalid:
            with self.subTest(length=len(raw)), self.assertRaises(ValueError):
                self.server["save_plus_payment_code"](raw)
            self.assertEqual(self.code.read_bytes(), original)
        with patch.dict(self.server, {"PLUS_PAYMENT_MAX_PIXELS": 100}):
            with self.assertRaises(ValueError):
                self.server["save_plus_payment_code"](picture())
        self.assertEqual(self.code.read_bytes(), original)
        self.assertEqual(list(self.folder.glob("*.tmp")), [])

    def test_atomic_replacement_and_failure_preserve_original_and_cleanup_temporary_files(self):
        original = self.configured()
        replacement = picture(color="red")
        observed = []

        def replace(source, target):
            self.assertEqual(target, str(self.code))
            self.assertTrue(Path(source).name.startswith("plus_payment_code."))
            self.assertEqual(self.code.read_bytes(), original)
            self.assertEqual(Path(source).read_bytes(), replacement)
            observed.append(source)
            os.replace(source, target)

        with patch.object(self.server["os"], "replace", side_effect=replace):
            self.server["save_plus_payment_code"](replacement)
        self.assertEqual(len(observed), 1)
        self.assertEqual(self.code.read_bytes(), replacement)
        with patch.object(self.server["os"], "replace", side_effect=OSError("simulated replacement failure")):
            with self.assertRaises(OSError):
                self.server["save_plus_payment_code"](original)
        self.assertEqual(self.code.read_bytes(), replacement)
        self.assertEqual(list(self.folder.glob("*.tmp")), [])
        before = copy.deepcopy(self.files)
        with patch.dict(self.server, {"save_db": Mock(side_effect=OSError("disk full"))}):
            with self.assertRaises(OSError):
                self.server["save_plus_offer_price"]("99")
        self.assertEqual(self.files, before)

    def test_image_is_fetched_only_on_demand_and_replacement_is_never_cached(self):
        original = self.configured()
        original_open = self.server["open"]

        def offer_only(path, *args, **kwargs):
            if path == str(self.code):
                raise AssertionError("offer query must not read image bytes")
            return original_open(path, *args, **kwargs)

        with patch.dict(self.server, {"open": offer_only}):
            metadata = self.offer()
        self.assertTrue(metadata.json["offer"]["payment_available"])
        self.assertNotIn("image_base64", json.dumps(metadata.json))
        self.assert_no_store(metadata)
        for fmt, mime in (("PNG", "image/png"), ("JPEG", "image/jpeg"), ("WEBP", "image/webp")):
            raw = picture(fmt)
            self.server["save_plus_payment_code"](raw)
            response = self.client.get("/api/plus_payment_code", headers={**self.headers,
                "If-None-Match": '"old-code"', "If-Modified-Since": "Wed, 01 Jan 2031 00:00:00 GMT"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["mime_type"], mime)
            self.assertEqual(base64.b64decode(response.json["image_base64"]), raw)
            self.assert_no_store(response)
        self.server["delete_plus_payment_code"]()
        self.server["delete_plus_payment_code"]()  # idempotent admin retry
        self.assertFalse(self.offer().json["offer"]["payment_available"])
        self.assertEqual(self.image().status_code, 404)
        self.assertEqual(self.offer().json["offer"]["price"], "12.50")

    def test_corrupt_files_and_config_fail_without_leaking_paths_or_encoded_content(self):
        self.configured()
        self.code.write_bytes(b"broken-synthetic-image")
        response = self.image()
        self.assertEqual(response.status_code, 503)
        self.assert_no_store(response)
        self.assertNotIn(str(self.folder), response.get_data(as_text=True))
        self.assertNotIn("image_base64", response.json)
        store = self.server["load_plus_store"]()
        store["offer"]["price"] = 1.2
        self.files["plus"] = json.dumps(store)
        original = copy.deepcopy(self.files)
        for route in ("/api/plus_offer", "/api/plus_payment_code"):
            error = self.client.get(route, headers=self.headers)
            self.assertEqual(error.status_code, 503)
            self.assert_no_store(error)
            self.assertNotIn(str(self.folder), error.get_data(as_text=True))
        self.assertEqual(self.files, original)

    def test_registered_accounts_use_existing_ban_and_policy_gates(self):
        self.configured()
        for route in ("/api/plus_offer", "/api/plus_payment_code"):
            for headers in ({}, {"X-Jimi-Account": "unregistered"}):
                rejected = self.client.get(route, headers=headers)
                self.assertEqual(rejected.status_code, 403)
                self.assert_no_store(rejected)
            self.server["account_ban_status"].return_value = {"mode": "full", "message": "封禁", "until": self.now + 3600}
            blocked = self.client.get(route, headers=self.headers)
            self.assertEqual(blocked.status_code, 403)
            self.assertEqual(blocked.json["code"], "ACCOUNT_FULL_BANNED")
            self.assert_no_store(blocked)
            self.server["account_ban_status"].return_value = None
            self.server["policy_status"].return_value = {"policy_required": True}
            blocked = self.client.get(route, headers=self.headers)
            self.assertEqual(blocked.status_code, 403)
            self.assertEqual(blocked.json["code"], "POLICY_REQUIRED")
            self.assert_no_store(blocked)
            self.server["policy_status"].return_value = {"policy_required": False}
            self.assertEqual(self.client.get(route, headers=self.headers).status_code, 200)

    def test_admin_buttons_set_price_upload_replace_and_delete_without_changing_plus(self):
        widgets = admin_widgets(self.server)
        self.server["messagebox"].askyesno.return_value = True
        self.server["build_plus_status_tab"](object())
        buttons = {item.options["text"]: item.options["command"] for item in widgets if item.kind == "CTkButton"}
        self.assertEqual(len([item for item in widgets if item.kind == "CTkEntry"]), 4)
        buttons["设置价格"]()
        price = [item for item in widgets if not item.destroyed and item.kind == "CTkEntry"][-1]
        self.assertEqual(price.get(), "")
        price.set("15.9")
        next(item for item in widgets if item.kind == "CTkButton" and item.options["text"] == "保存价格").options["command"]()
        self.assertEqual(self.offer().json["offer"]["price"], "15.90")
        source = self.folder / "selected-image.png"
        self.server["filedialog"].askopenfilename.return_value = str(source)
        for color in ("red", "blue"):
            raw = picture(color=color)
            source.write_bytes(raw)
            buttons["上传／更换收款码"]()
            self.assertEqual(self.code.read_bytes(), raw)
        self.assertTrue(any("收款码：已配置" in item.options.get("text", "") for item in widgets))
        buttons["删除收款码"]()
        self.assertFalse(self.code.exists())
        self.assertFalse(self.server["plus_status_for"]("fixture")["enabled"])
        self.server["messagebox"].showerror.assert_not_called()


if __name__ == "__main__":
    unittest.main()
