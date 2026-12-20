"""Exercise the desktop Oxygen stage with synthetic posts, an in-memory cursor and Qt events."""

from concurrent.futures import Future
from importlib.util import find_spec
import os
import unittest
from unittest.mock import patch


@unittest.skipUnless(find_spec("PySide6"), "Requires the Windows desktop client dependencies")
class DesktopFeedStageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from jimi_desktop_oxygen import DesktopOxygenFeed
        self.requests = []
        self.jobs = []
        self.feed = DesktopOxygenFeed(None, "fixture", self.fail,
                                      enabled=lambda flag: flag != "oxygen_anime")
        self.addCleanup(self.close_feed)
        self.feed._submit = self.queue
        self.feed._api = self.answer
        self.feed.resize(690, 490)
        self.feed.show()
        self.feed.activate()
        self.complete()
        self.app.processEvents()

    def close_feed(self):
        self.feed.deactivate()
        self.feed.close()
        self.feed.deleteLater()
        self.app.processEvents()

    def queue(self, work, done):
        self.jobs.append((work, done))
        return Future()

    def complete(self):
        work, done = self.jobs.pop(0)
        done(work(), None)

    def answer(self, method, path, *, params):
        self.requests.append((path, params))
        if "saved" in params:
            return {"items": []}
        first = int(params.get("cursor", 1))
        return {"items": [{"kind": "text", "id": i, "author_name": "小林", "text": f"合成帖子 {i}"}
                          for i in range(first, first + 4)],
                "next_cursor": str(first + 4) if first < 9 else None}

    def wheel(self, target, delta=-120, *, pixel=0, phase=None):
        from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        pos = target.rect().center()
        event = QWheelEvent(QPointF(pos), QPointF(target.mapToGlobal(pos)), QPoint(0, pixel),
                            QPoint(0, delta), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            phase or Qt.ScrollPhase.NoScrollPhase, False)
        self.assertEqual(event.type(), QEvent.Type.Wheel)
        self.app.sendEvent(target, event)

    def test_wheel_keys_and_end_of_page_share_one_selection(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QListWidget
        self.assertFalse(self.feed.findChildren(QListWidget))
        self.assertEqual(self.feed._selected, "post:1")
        self.wheel(self.feed._title)
        self.assertEqual(self.feed._selected, "post:2")
        QTest.keyClick(self.feed, Qt.Key.Key_Down)
        QTest.keyClick(self.feed, Qt.Key.Key_Down)
        QTest.keyClick(self.feed, Qt.Key.Key_Down)
        self.assertEqual(self.feed._selected, "post:4")
        self.assertEqual(len(self.jobs), 1, "Only one page may be pending")
        self.complete()
        self.assertEqual(self.feed._selected, "post:5")
        QTest.keyClick(self.feed, Qt.Key.Key_Up)
        self.assertEqual(self.feed._selected, "post:4")

    def test_key_hold_and_modifier_preserve_position(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent
        for automatic, modifiers in ((True, Qt.KeyboardModifier.NoModifier),
                                     (False, Qt.KeyboardModifier.ControlModifier)):
            key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, modifiers, "", automatic, 1)
            self.app.sendEvent(self.feed, key)
            self.assertEqual(self.feed._selected, "post:1")

    def test_trackpad_momentum_query_and_modal_do_not_skip_posts(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog
        for phase in (Qt.ScrollPhase.ScrollBegin, Qt.ScrollPhase.ScrollUpdate,
                      Qt.ScrollPhase.ScrollMomentum, Qt.ScrollPhase.ScrollEnd):
            self.wheel(self.feed._detail, pixel=-60, phase=phase)
        self.assertEqual(self.feed._selected, "post:2")
        self.feed._query.setFocus()
        QTest.keyClick(self.feed._query, Qt.Key.Key_Down)
        self.wheel(self.feed._query)
        self.assertEqual(self.feed._selected, "post:2")
        dialog = QDialog(self.feed)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.show()
        self.app.processEvents()
        self.wheel(self.feed._detail)
        self.assertEqual(self.feed._selected, "post:2")
        dialog.close()

    def test_segment_switch_and_long_text(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QDialog, QTextEdit
        self.feed.set_theme(True)
        self.feed.resize(370, 450)
        self.app.processEvents()
        key = self.feed._append({"kind": "text", "id": 47, "text": "读书笔记。"*90})
        self.feed._select(key)
        self.assertTrue(self.feed._expand.isVisible())
        self.feed._expand.click()
        dialog = self.feed.findChild(QDialog)
        self.assertEqual(dialog.findChild(QTextEdit).toPlainText(), "读书笔记。"*90)
        dialog.close()
        saved = next(button for button in self.feed._mode.buttons() if button.text() == "收藏")
        QTest.mouseClick(saved, Qt.MouseButton.LeftButton)
        self.complete()
        self.assertTrue(saved.isChecked())
        self.assertEqual(self.feed._empty.text(), "还没有收藏")
        self.assertFalse(self.feed._query.isVisible())
