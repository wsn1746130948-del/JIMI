"""Feature packages and real signed Flask routes, using disposable D: fixtures."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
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

from jimi_functions_protocol import inspect_package, validate_catalog, validate_manifest
from jimi_functions_server import FunctionPublisher, install_function_routes, create_example_package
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

    def pack(self, identifier="calculator", *, version="1.0.0", additions=None):
        archive = self.root / f"{identifier}-{version}.zip"
        manifest = {"id": identifier, "name": "计算器", "version": version, "entry": "index.html", "icon": "icon.png"}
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
        doc = json.loads(self.publisher.catalog_file.read_text())
        doc["payload"]["items"][0]["name"] = "changed"
        self.publisher.catalog_file.write_text(json.dumps(doc))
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
