"""Real signed catalog and public ZIP endpoints, connected to a local phone store."""
import asyncio
import io
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
import unittest
from unittest.mock import AsyncMock, patch

import test_functions_publication as publication
import test_ui_versions as mobile
from jimi_functions_client import FunctionLibrary


class FunctionLibraryTests(unittest.TestCase):
    setUpClass = classmethod(publication.FeaturePublicationTests.setUpClass.__func__)
    setUp = publication.FeaturePublicationTests.setUp
    pack = publication.FeaturePublicationTests.pack

    def phone(self):
        def fetch(req, **kwargs):
            with self.client.get(urlsplit(req.full_url).path) as response:
                self.assertEqual(response.status_code, 200)
                return io.BytesIO(response.data)
        return FunctionLibrary(self.root / "phone", "1" * 64, "http://localhost", self.public,
                               opener=SimpleNamespace(open=fetch))

    def refresh(self, phone):
        phone.apply_catalog(self.client.get("/api/functions/catalog").json["catalog"])

    def test_install_reorder_hide_reopen_offline_repair_and_uninstall(self):
        phone = self.phone()
        for identifier in ["calc", "clock"]:
            self.publisher.publish(self.pack(identifier))
        self.refresh(phone)
        for identifier in ["calc", "clock"]:
            phone.install(identifier)
        phone.reorder(["clock", "calc"])
        phone.remove("calc")
        reopened = self.phone()
        self.assertEqual([r["id"] for r in reopened.installed()], ["clock"])
        reopened.add("calc")
        self.assertEqual([r["id"] for r in reopened.installed()], ["clock", "calc"])
        original = Path(reopened.opening("calc")["root"])
        (original / "index.html").write_bytes(b"broken")
        with self.assertRaises(ValueError):
            reopened.opening("calc")
        reopened.install("calc")
        self.assertEqual(reopened.opening("calc")["entry"], "index.html")
        self.publisher.publish(self.pack("calc", version="1.1.0"))
        self.refresh(reopened)
        reopened.install("calc")
        self.assertFalse(original.exists())
        current = Path(reopened.opening("calc")["root"])
        reopened.remove("calc", uninstall=True)
        self.assertFalse(current.exists())
        self.assertEqual([r["id"] for r in reopened.installed()], ["clock"])

    def test_invalid_update_preserves_the_last_usable_offline_version(self):
        phone = self.phone()
        self.publisher.publish(self.pack("clock"))
        self.refresh(phone)
        phone.install("clock")
        before = phone.opening("clock")
        self.publisher.publish(self.pack("clock", version="2.0.0"))
        self.refresh(phone)
        phone.opener = SimpleNamespace(open=lambda *args, **kwargs: io.BytesIO(b"corrupt"))
        with self.assertRaises(ValueError):
            phone.install("clock")
        self.assertEqual(before, self.phone().opening("clock"))


class FunctionManagementTests(unittest.TestCase):
    setUp = mobile.UIVersionTests.setUp
    make_ui = mobile.UIVersionTests.make_ui

    def test_each_flutter_theme_embeds_grid_inside_the_search_page_animation(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui._functions_grid_ready = True
                view = ui._primary_view("search")
                self.assertEqual(view._c, "JimiFunctionsScene")
                children = ui.search_result_host.content.controls
                self.assertIn(ui.announcement_text, list(mobile.walk(children[0])))
                self.assertTrue(any(getattr(c, "_c", "") == "JimiFunctionsGrid"
                                    for c in mobile.walk(children[1])))

    def test_entry_and_catalog_error_work_offline(self):
        ui = self.make_ui("new")
        ui._functions_grid_ready = True
        panel = ui._functions.panel()
        self.assertTrue(any(getattr(c, "_c", "") == "JimiFunctionsGrid" for c in mobile.walk(panel)))
        with patch.object(ui, "call_api", AsyncMock(side_effect=OSError("offline"))):
            ui._functions.open_management()
            entry = ui._secondary_stack[-1]
            self.assertEqual(entry["kind"], "functions")
            handler, args, kwargs = ui.page.scheduled[-1]
            asyncio.run(handler(*args, **kwargs))
            self.assertTrue(any("offline" in str(getattr(c, "value", "")) for c in mobile.walk(entry["body"])))
