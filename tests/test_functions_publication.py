# 测试阅读说明：本文件覆盖“功能包封面和两种管理端发布”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Feature packages and real signed Flask routes, using disposable D: fixtures."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from flask import Flask
from PIL import Image, PngImagePlugin

from jimi_functions_protocol import FUNCTION_CATALOG_PATH, inspect_package, validate_catalog, validate_manifest
from jimi_functions_server import (FunctionPublisher, install_function_routes, create_example_package,
                                   MAX_COVER_SIZE)
from jimi_update_protocol import verify_envelope
from jimi_update_server import HybridPublisher


class FeaturePublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = cls.key.public_key().public_numbers()
        cls.public = {"n": format(public.n, "x"), "e": public.e}

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "build")
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        keyfile = self.root / "update-signing-private.pem"
        keyfile.write_bytes(self.key.private_bytes(serialization.Encoding.PEM,
                           serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.signer = HybridPublisher(self.root / "updates", keyfile, self.public)
        self.publisher = FunctionPublisher(self.root / "functions", self.signer)
        self.app = Flask(__name__)
        install_function_routes(self.app, self.publisher)
        self.client = self.app.test_client()

    def pack(self, identifier="calculator", *, version="1.0.0", additions=None, permissions=()):
        archive = self.root / f"{identifier}-{version}.zip"
        manifest = {"id": identifier, "name": "计算器", "version": version, "entry": "index.html", "icon": "icon.png"}
        if permissions:
            manifest["permissions"] = list(permissions)
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
            output.writestr("function.json", json.dumps(manifest))
            output.writestr("index.html", "<html><body>calculator</body></html>")
            output.writestr("icon.png", b"fixture-raster")
            for name, value in (additions or {}).items():
                member = zipfile.ZipInfo()
                member.filename = name
                member.orig_filename = name
                output.writestr(member, value)
        return archive

    def test_publish_replace_restart_and_unpublish_are_signed_and_portable(self):
        archive = self.pack()
        item = self.publisher.publish(archive)
        response = self.client.get("/api/functions/catalog")
        envelope = response.json["catalog"]
        payload = validate_catalog(verify_envelope(envelope, self.public))
        self.assertEqual(payload["items"], [item])
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        download = self.client.get(item["url"])
        self.addCleanup(download.close)
        self.assertEqual(hashlib.sha256(download.data).hexdigest(), item["sha256"])
        self.assertEqual(len(download.data), item["size"])
        download.close()
        replacement = self.publisher.publish(self.pack(version="1.0.1"))
        self.assertNotEqual(replacement["sha256"], item["sha256"])
        self.assertIsNone(self.publisher.artifact(item["sha256"]))
        self.assertFalse((self.publisher.packages / (item["sha256"] + ".zip")).exists())
        restarted = FunctionPublisher(self.publisher.root, self.signer)
        self.assertEqual(restarted.catalog()["payload"]["items"], [replacement])
        restarted.unpublish(item["id"])
        self.assertEqual(self.publisher.catalog()["payload"]["items"], [])
        self.assertEqual(self.client.get(replacement["url"]).status_code, 404)

    def test_recommendation_packages_require_capable_clients_and_preserve_both_signed_views(self):
        basic = self.publisher.publish(self.pack())
        specific = self.publisher.publish(self.pack("reader", permissions=["personalization.read"]))
        def items(path):
            envelope = self.client.get(path).json["catalog"]
            return validate_catalog(verify_envelope(envelope, self.public))["items"]
        legacy = "/api/functions/catalog"
        self.assertEqual(items(FUNCTION_CATALOG_PATH), [basic, specific])
        self.assertEqual(items(legacy), [basic])
        self.assertEqual(items(legacy), [basic])
        self.publisher.unpublish(basic["id"])
        self.assertEqual(items(legacy), [])
        self.assertEqual(items(FUNCTION_CATALOG_PATH), [specific])

    def test_failed_signing_preserves_previous_catalog_and_artifact(self):
        old = self.publisher.publish(self.pack())
        before = self.publisher.catalog_file.read_bytes()
        with patch.object(self.signer, "_signing_key", side_effect=ValueError("missing key")):
            with self.assertRaises(ValueError):
                self.publisher.publish(self.pack(version="2.0.0"))
            with self.assertRaises(ValueError):
                self.publisher.unpublish(old["id"])
        self.assertEqual(self.publisher.catalog_file.read_bytes(), before)
        self.assertTrue(self.publisher.artifact(old["sha256"]).is_file())

    def cover_image(self, name="cover.png", color="#2563eb", size=(1200, 800)):
        path = self.root / name
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("private-note", "must not be published")
        with Image.new("RGB", size, color) as image:
            image.save(path, pnginfo=metadata)
        return path

    def test_cover_is_sanitized_embedded_before_signing_and_available_offline(self):
        archive = self.pack()
        original = archive.read_bytes()
        row = self.publisher.publish(archive, cover=self.cover_image())
        package_path = self.publisher.artifact(row["sha256"])
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual(hashlib.sha256(package_path.read_bytes()).hexdigest(), row["sha256"])
        self.assertEqual(package_path.stat().st_size, row["size"])
        self.assertEqual(verify_envelope(self.publisher.catalog(), self.public)["items"], [row])
        with zipfile.ZipFile(package_path) as package:
            manifest = json.loads(package.read("function.json"))
            self.assertEqual(manifest["icon"], row["icon"])
            self.assertNotEqual(row["icon"], "icon.png")
            self.assertEqual(package.read("icon.png"), b"fixture-raster")
            self.assertEqual(package.read("index.html"), b"<html><body>calculator</body></html>")
            raw = package.read(row["icon"])
        with Image.open(io.BytesIO(raw)) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.width, 512)
            self.assertLessEqual(image.height, 512)
            self.assertNotIn("private-note", image.info)
        response = self.client.get(f'/api/functions/cover/{row["sha256"]}')
        self.addCleanup(response.close)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/png")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.data, raw)

    def test_cover_replacement_and_unpublish_remove_old_cover_files(self):
        archive = self.pack()
        old = self.publisher.publish(archive, cover=self.cover_image())
        old_cover = self.publisher.cover(old["sha256"])
        replacement = self.publisher.publish(archive, cover=self.cover_image("other.png", "#ef4444"))
        self.assertNotEqual(old["sha256"], replacement["sha256"])
        self.assertFalse(old_cover.exists())
        self.assertIsNone(self.publisher.cover(old["sha256"]))
        self.assertEqual(self.client.get(f'/api/functions/cover/{old["sha256"]}').status_code, 404)
        restarted = FunctionPublisher(self.publisher.root, self.signer)
        current_cover = restarted.cover(replacement["sha256"])
        self.assertTrue(current_cover.is_file())
        restarted.unpublish(replacement["id"])
        self.assertFalse(current_cover.exists())
        self.assertEqual(self.client.get(f'/api/functions/cover/{replacement["sha256"]}').status_code, 404)
        self.assertEqual(self.client.get('/api/functions/cover/invalid').status_code, 404)

    def test_invalid_or_oversized_cover_preserves_previous_publication(self):
        archive = self.pack()
        old = self.publisher.publish(archive, cover=self.cover_image())
        before = self.publisher.catalog_file.read_bytes()
        broken = self.root / "broken.png"
        broken.write_bytes(b"not an image")
        large = self.root / "large.png"
        with large.open("wb") as stream:
            stream.truncate(MAX_COVER_SIZE + 1)
        pixels = self.cover_image("pixels.png", size=(4001, 4000))
        for cover in (broken, large, pixels):
            with self.subTest(cover=cover.name), self.assertRaises(ValueError):
                self.publisher.publish(archive, cover=cover)
            self.assertEqual(self.publisher.catalog_file.read_bytes(), before)
            self.assertTrue(self.publisher.artifact(old["sha256"]).is_file())
            self.assertTrue(self.publisher.cover(old["sha256"]).is_file())
            self.assertFalse(list(self.publisher.packages.glob(".*")))

    def test_signing_failure_with_cover_keeps_existing_files(self):
        archive = self.pack()
        old = self.publisher.publish(archive, cover=self.cover_image())
        before = self.publisher.catalog_file.read_bytes()
        files = sorted(path.name for path in self.publisher.covers.iterdir())
        with patch.object(self.signer, "_signing_key", side_effect=ValueError("missing key")):
            with self.assertRaises(ValueError):
                self.publisher.publish(archive, cover=self.cover_image("replacement.png", "#000000"))
        self.assertEqual(self.publisher.catalog_file.read_bytes(), before)
        self.assertEqual(sorted(path.name for path in self.publisher.covers.iterdir()), files)
        self.assertTrue(self.publisher.artifact(old["sha256"]).is_file())

    def test_same_cover_publication_is_stable(self):
        archive, cover = self.pack(), self.cover_image()
        first = self.publisher.publish(archive, cover=cover)
        self.assertEqual(self.publisher.publish(archive, cover=cover), first)

    def test_failed_cover_or_catalog_write_does_not_leave_orphan_files(self):
        archive, cover = self.pack(), self.cover_image()
        old = self.publisher.publish(archive, cover=cover)
        catalog = self.publisher.catalog_file.read_bytes()
        original_cover = self.publisher.cover(old["sha256"]).read_bytes()
        changed = self.cover_image("other.png", "#ef4444")
        for method in ("_write_cover", "_write_signed"):
            for candidate_cover in (changed, cover):
                with self.subTest(method=method, same=candidate_cover == cover):
                    with patch.object(self.publisher, method, side_effect=OSError("disk write failed")):
                        with self.assertRaises(OSError):
                            self.publisher.publish(archive, cover=candidate_cover)
                    self.assertEqual(self.publisher.catalog_file.read_bytes(), catalog)
                    self.assertEqual(sorted(p.name for p in self.publisher.packages.iterdir()), [old["sha256"] + ".zip"])
                    self.assertEqual(sorted(p.name for p in self.publisher.covers.iterdir()), [old["sha256"] + ".png"])
                    self.assertEqual(self.publisher.cover(old["sha256"]).read_bytes(), original_cover)

    def test_parallel_publications_do_not_lose_other_functions(self):
        packages = [self.pack(identifier) for identifier in ("calendar", "calculator")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(self.publisher.publish, packages))
        self.assertEqual({row["id"] for row in self.publisher.catalog()["payload"]["items"]}, {"calendar", "calculator"})

    def test_validation_rejects_archive_path_and_resource_attacks(self):
        for name in ("../escape.js", "a\\b.js", "/absolute.js", "CON.js", "a/%2e.html", "native.py", ".hidden.js", "x/.folder/a.js",
                     "x.exe", "a.js", "INDEX.HTML"):
            with self.subTest(name=name):
                additions = {name: b"x"}
                if name == "a.js":
                    additions["A.JS/inside.html"] = b"x"
                if name == "INDEX.HTML":
                    # Case-fold collision with the existing index.html.
                    pass
                with self.assertRaises(ValueError):
                    inspect_package(self.pack(additions=additions))
        package = self.pack()
        link = zipfile.ZipInfo("linked.js")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        with zipfile.ZipFile(package, "a") as output:
            output.writestr(link, "../../outside")
        with self.assertRaises(ValueError):
            inspect_package(package)

    def test_manifest_and_catalog_reject_missing_entry_and_fake_downloads(self):
        archive = self.pack()
        manifest = inspect_package(archive)
        for changed in ({"id": "../escape"}, {"entry": "remote.js"}, {"icon": "icon.svg"}, {"name": "x" * 41}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                validate_manifest(dict(manifest, **changed))
        metadata = dict(manifest, sha256="a" * 64, size=10, url="https://evil.invalid/payload.zip")
        with self.assertRaises(ValueError):
            validate_catalog({"type": "jimi-functions-v1", "items": [metadata]})
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("function.json", json.dumps(manifest))
        with self.assertRaises(ValueError):
            inspect_package(archive)
        self.assertEqual(self.client.get("/api/functions/package/garbage").status_code, 404)

    def test_catalog_tampering_is_not_served(self):
        self.publisher.publish(self.pack())
        doc = json.loads(self.publisher.catalog_file.read_text(encoding="utf-8"))
        doc["payload"]["items"][0]["name"] = "changed"
        self.publisher.catalog_file.write_text(json.dumps(doc), encoding="utf-8")
        self.assertEqual(self.client.get("/api/functions/catalog").status_code, 503)

    def test_console_example_can_be_published_as_an_offline_function(self):
        path = self.root / "counter.zip"
        create_example_package(path)
        self.assertEqual(inspect_package(path)["id"], "counter")
        row = self.publisher.publish(path)
        self.assertEqual(row["name"], "计数器")
        self.assertLess(row["size"], 4096)
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(set(archive.namelist()), {"function.json", "index.html"})
