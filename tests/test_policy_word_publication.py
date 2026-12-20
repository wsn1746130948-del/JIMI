"""Exercise real publication routes without loading the production server or Tk console."""
import ast
from copy import deepcopy
from pathlib import Path
import tempfile
import threading
import time
import unittest
import uuid

from flask import Flask, jsonify, send_file
from PIL import Image

from jimi_policy_documents import PolicyDocuments, PolicyImportError, draft_values


class PolicyPublicationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.store = {"draft": {"privacy": "旧隐私", "agreement": "旧协议"}, "acceptances": {}, "published": None}
        self.lock = threading.RLock()
        self.documents = PolicyDocuments(self.root / "pages", self.lock, lambda: deepcopy(self.store),
                                         self.save, renderer=self.render)
        self.app = Flask(__name__)
        self.server = dict(DB_LOCK=self.lock, POLICY_DB=None, policy_documents=self.documents,
                           load_policy_store=lambda: deepcopy(self.store), save_db=lambda _, data: self.save(data),
                           PolicyImportError=PolicyImportError, draft_values=draft_values,
                           time=time, uuid=uuid, app=self.app, jsonify=jsonify, send_file=send_file)
        names = {"_check_policy_editor", "save_policy_draft", "publish_policies", "get_policies", "get_policy_page"}
        source = Path(__file__).resolve().parents[1] / "123.py"
        parsed = ast.parse(source.read_text(encoding="utf-8-sig"))
        functions = [node for node in parsed.body if isinstance(node, ast.FunctionDef) and node.name in names]
        self.assertEqual({node.name for node in functions}, names)
        exec(compile(ast.Module(functions, []), str(source), "exec"), self.server)
        self.client = self.app.test_client()

    def save(self, data):
        self.store = deepcopy(data)

    @staticmethod
    def render(source, output):
        for number in (1, 2):
            with Image.new("RGB", (3, 3), color=(source.stat().st_size, number, 0)) as image:
                image.save(output / f"{number}.png")
        return "数值 123.45"

    def upload(self, data, kind="agreement"):
        source = self.root / "fixture.docx"
        source.write_bytes(data)
        return self.documents.import_word(kind, source, expected_value=draft_values(self.store)[kind])

    def publish(self):
        return self.server["publish_policies"](**draft_values(self.store))

    def test_public_only_after_publish_then_retires_old_pages(self):
        first = self.upload(b"first design")
        url = f"/api/policies/assets/{first['id']}/2.png"
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertIsNone(self.client.get("/api/policies").json["published"])
        version = self.publish()["version"]
        self.assertEqual(self.publish()["version"], version)
        parsed = self.client.get("/api/policies").json["published"]
        self.assertEqual((parsed["agreement"], parsed["privacy"]), ("数值 123.45", "旧隐私"))
        self.assertEqual(parsed["word_documents"], {"agreement": first})
        with self.client.get(url) as page:
            self.assertEqual(page.mimetype, "image/png")
            self.assertTrue(page.data.startswith(b"\x89PNG"))
            etag = page.headers["ETag"]
        with self.client.get(url, headers={"If-None-Match": etag}) as cached:
            self.assertEqual(cached.status_code, 304)
        replacement = self.upload(b"new design with identical words")
        with self.client.get(url) as page:
            self.assertEqual(page.status_code, 200)
        self.assertNotEqual(self.publish()["version"], version)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertFalse((self.documents.folder / first["id"]).exists())
        del self.store["draft"]
        self.assertEqual(draft_values(self.store)["agreement"], f"[[jimi-word:{replacement['id']}]]")

    def test_edit_during_conversion_and_unreadable_page_leave_published_intact(self):
        self.publish()
        published = deepcopy(self.store["published"])
        def concurrent_edit(source, output):
            self.store["draft"]["privacy"] = "另一管理员保存"
            return self.render(source, output)
        self.documents.renderer = concurrent_edit
        with self.assertRaisesRegex(PolicyImportError, "修改"):
            self.upload(b"old version", kind="privacy")
        self.assertEqual(self.store["draft"]["privacy"], "另一管理员保存")
        self.assertEqual(self.store["published"], published)
        self.documents.renderer = self.render
        descriptor = self.upload(b"recover")
        (self.documents.folder / descriptor["id"] / "2.png").unlink()
        with self.assertRaisesRegex(PolicyImportError, "缺失"):
            self.publish()
        self.assertEqual(self.store["published"], published)
        self.assertEqual(self.upload(b"recover"), descriptor)
        self.assertEqual(self.publish()["word_documents"]["agreement"], descriptor)
