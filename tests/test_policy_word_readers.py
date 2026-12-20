"""Read synthetic published Word pages in the actual phone and desktop policy controls."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jimi_policy_pages import policy_page_paths
from test_ui_versions import ft, walk
import test_liquid_contacts as fixtures


def document():
    return {"version": "release", "agreement": "单元格中的数字 15.6", "privacy": "普通正文",
            "word_documents": {"agreement": {"id": "a" * 64, "pages": 3, "name": "测试.docx"}}}


class MobilePolicyPages(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def test_automatic_route_change_displays_and_caches_same_server_release(self):
        from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL

        ui = self.make_ui("new")
        ui.api.set_base_url(DIRECT_SERVER_URL)
        doc = document()

        async def switched_route(_):
            ui.api.set_base_url(LEGACY_SERVER_URL)
            return {"published": doc}

        with patch.object(ui, "call_api", switched_route), patch.object(ui, "_policy_pending", return_value=False):
            asyncio.run(ui.refresh_policies())
        self.assertEqual(ui.policy_document, doc)
        self.assertEqual(ui.store.read_policies(DIRECT_SERVER_URL), doc)
        image = next(n for c in ui._policy_contents(doc) for n in walk(c) if isinstance(n, ft.Image))
        self.assertTrue(image.src.startswith(LEGACY_SERVER_URL + "/api/policies/assets/"))

    def test_published_readers_have_ordered_pages_plain_text_and_zoom(self):
        ui = self.make_ui("liquid")
        ui.policy_document = doc = document()
        ui.api.set_base_url("https://reader.invalid")
        with patch.object(ui, "_policy_pending", return_value=False):
            ui.open_policies_page()
        bodies = [ui._secondary_stack[-1]["body"]]
        with patch.object(ui, "show_dialog") as dialog:
            ui.show_policy_consent(registration=True)
            bodies.append(dialog.call_args.args[1])
        for body in bodies:
            images = [node for node in walk(body) if isinstance(node, ft.Image)]
            self.assertEqual([i.src for i in images], [ui.api.base_url + path for path in policy_page_paths(doc, "agreement")])
            self.assertTrue(all(i.error_content for i in images))
            self.assertTrue(any(isinstance(n, ft.Text) and n.value == doc["agreement"] for n in walk(body)))
            row = next(n for n in walk(body) if isinstance(n, ft.Container) and n.content is images[1])
            with patch.object(ui, "show_dialog") as enlarged:
                row.on_click(None)
            self.assertIsInstance(enlarged.call_args.args[1], ft.InteractiveViewer)
            self.assertEqual(enlarged.call_args.args[1].content.src, images[1].src)
        self.assertFalse(ui._registration_policy_version)

    def test_invalid_metadata_only_renders_original_text(self):
        ui = self.make_ui("new")
        doc = document()
        for identifier, pages in (("../" + "f"*61, 1), ("a"*64, 61), ("a"*64, True)):
            with self.subTest(identifier=identifier, pages=pages):
                doc["word_documents"]["agreement"].update(id=identifier, pages=pages)
                self.assertEqual(policy_page_paths(doc, "agreement"), ())
                self.assertTrue(any(isinstance(n, ft.Markdown) and n.value == doc["agreement"]
                                    for c in ui._policy_contents(doc) for n in walk(c)))


class DesktopPolicyPages(unittest.TestCase):
    def test_reads_visible_page_with_existing_request_and_releases_distant_previews(self):
        try:
            from PySide6.QtWidgets import QApplication, QPushButton
        except ImportError:
            self.skipTest("Desktop PySide6 is not installed")
        from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QElapsedTimer
        from PySide6.QtGui import QColor, QImage
        from jimi_desktop_account import _PolicyDialog

        app = QApplication.instance() or QApplication(["policy-test", "-platform", "offscreen"])
        picture = QImage(40, 60, QImage.Format.Format_RGB32)
        picture.fill(QColor("red"))
        encoded = QByteArray()
        buf = QBuffer(encoded)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        picture.save(buf, "PNG")
        buf.close()
        doc = document()
        paths = []

        def request(method, path):
            self.assertEqual(method, "GET")
            paths.append(path)
            return SimpleNamespace(status_code=200, content=bytes(encoded))

        def wait_for(condition):
            timer = QElapsedTimer()
            timer.start()
            while not condition() and timer.elapsed() < 3000:
                app.processEvents()
            self.assertTrue(condition())

        dialog = _PolicyDialog(None, request, registration=True)
        self.addCleanup(dialog.close)
        dialog.show()
        dialog._loaded({"published": doc}, None)
        first, last = dialog.word_pages[0][0], dialog.word_pages[-1][0]
        wait_for(lambda: not first.image.isNull())
        self.assertEqual(paths[0], policy_page_paths(doc, "agreement")[0])
        self.assertFalse(dialog.agree.isEnabled())
        self.assertTrue(last.image.isNull())
        self.assertTrue(dialog.documents["agreement"].isHidden())
        toggle = dialog.word_sections["agreement"].parentWidget().findChild(QPushButton)
        toggle.click()
        wait_for(lambda: first.image.isNull())
        self.assertTrue(dialog.documents["agreement"].isVisible())
        self.assertEqual(dialog.documents["agreement"].text(), doc["agreement"])
        toggle.click()
        wait_for(lambda: not first.image.isNull())
        dialog.scroll.ensureWidgetVisible(last)
        wait_for(lambda: not last.image.isNull())
        self.assertTrue(first.image.isNull())
