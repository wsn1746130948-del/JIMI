"""Exercise the real Windows shell offscreen, with a disposable synthetic account."""
from importlib.util import find_spec
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "win32" and
                     all(find_spec(name) for name in ("PySide6", "cv2", "pystray")),
                     "Requires the Windows desktop client dependencies")
class DesktopNavigationLayoutTests(unittest.TestCase):
    def test_desktop_shell(self):
        # The entry owns global Qt state and normally starts background workers.
        # A separate process keeps its QApplication and timers out of other tests.
        with tempfile.TemporaryDirectory(prefix="jimi-desktop-layout-") as temp:
            env = dict(os.environ, LOCALAPPDATA=temp, APPDATA=temp, QT_QPA_PLATFORM="offscreen",
                       PYTHONUTF8="1", PYTHONIOENCODING="utf-8", JIMITALK_SERVER_URL="http://127.0.0.1:1")
            result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--probe"],
                                    cwd=temp, env=env, capture_output=True, timeout=75,
                                    encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def probe():
    import runpy
    import time
    from contextlib import ExitStack
    from PySide6.QtCore import QPoint, QPropertyAnimation, Qt
    from PySide6.QtGui import QColor
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QSplitter, QWidget

    sys.path.insert(0, str(REPO))
    temp = Path(os.environ["LOCALAPPDATA"])
    preferences = temp / "JimiTalk"
    preferences.mkdir()
    # Pre-existing fixture files suppress legacy migration from the install directory.
    (preferences / "jimitalk_theme.json").write_text("{}", encoding="utf-8")
    (preferences / "hakimi_history.json").write_text("[]", encoding="utf-8")
    inspector = unittest.TestCase()

    def wait_for(predicate):
        deadline = time.monotonic() + 5
        while not predicate():
            if time.monotonic() >= deadline:
                raise AssertionError("The desktop transition did not settle")
            QTest.qWait(20)
        QApplication.processEvents()

    with ExitStack() as isolated:
        for forbidden in ("socket.socket.connect", "requests.sessions.Session.send", "cv2.VideoCapture", "PIL.ImageGrab.grab"):
            isolated.enter_context(patch(forbidden, side_effect=AssertionError(forbidden)))
        isolated.enter_context(patch("threading.Thread.start"))
        isolated.enter_context(patch("concurrent.futures.ThreadPoolExecutor.submit"))
        isolated.enter_context(patch.object(QApplication, "exec", return_value=0))
        entry = runpy.run_path(str(REPO / "jimitalk(refresh).py"), run_name="desktop_layout_probe")
        live = entry["show_main_app"].__globals__
        live["finish_startup_and_check_update"] = lambda *_: None
        live["finish_desktop_login"]("fixture-self", "", {"nickname": "测试用户"}, live["DESKTOP_SESSION"])
        root = live["root"]
        rail = root.findChild(QWidget, "jimiDesktopNavigation")
        body = root.findChild(QWidget, "jimiDesktopBody")
        inspector.assertIsNotNone(rail, "Missing the left navigation pane")
        inspector.assertIsNotNone(body, "Missing the independently sized content area")
        buttons = {b.text(): b for b in live["nav_buttons"]}
        visible = lambda: {label for label, b in buttons.items() if b.isVisibleTo(root)}
        inspector.assertEqual(visible(), {"搜索", "聊天", "搜索记录", "我的"})
        inspector.assertIsNone(live["desktop_feed_view"])
        inspector.assertIsNone(live["desktop_life_view"])
        inspector.assertFalse(live["desktop_assistant_button"].isVisibleTo(root))
        for target in ("desktop_feed_frame", "desktop_life_frame", "ai_frame"):
            live["navigate_to"](live[target])
        live["open_desktop_assistant"]("不应打开")
        inspector.assertIs(live["current_frame"], live["home_frame"])
        inspector.assertFalse(live["is_animating"])
        # The original AI search continues to render its result and follow-up in Hydrogen.
        live["home_search_box"].setText("测试问题")
        launch = live["launch_desktop_ai"]
        live["launch_desktop_ai"] = lambda *unused: None
        live["start_ask_ai"]()
        live["show_ai_chat_result"]("测试回答")
        live["launch_desktop_ai"] = launch
        wait_for(lambda: live["current_frame"] is live["ai_frame"] and not live["is_animating"])
        inspector.assertEqual(live["ai_page_title"].text(), "基米思考")
        inspector.assertIn("测试回答", live["ai_textbox"].toPlainText())
        live["switch_desktop_edition"]()
        wait_for(lambda: not live["is_animating"] and live["desktop_oxygen_active"]())
        inspector.assertEqual(visible(), {"生活", "搜索", "首页", "聊天", "搜索记录", "我的"})
        inspector.assertIsNotNone(live["desktop_feed_view"])
        inspector.assertIsNone(live["desktop_life_view"])

        root.resize(1180, 760)
        QTest.qWait(100)
        buttons["首页"].setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(buttons["首页"], Qt.Key.Key_Tab)
        inspector.assertTrue(buttons["搜索"].hasFocus())
        buttons["搜索"].setFocus(Qt.FocusReason.TabFocusReason)
        inspector.assertTrue(buttons["搜索"].hasFocus())
        QTest.keyClick(buttons["搜索"], Qt.Key.Key_Space)
        wait_for(lambda: live["current_frame"] is live["home_frame"] and not live["is_animating"])
        history = buttons["搜索记录"]
        history.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(history, Qt.Key.Key_Return)
        wait_for(lambda: live["current_frame"] is live["history_frame"] and not live["is_animating"])
        live["open_ai_history"]({"title": "阅读计划", "messages": []})
        root.resize(960, 680)
        wait_for(lambda: live["current_frame"] is live["history_detail_frame"] and not live["is_animating"])
        inspector.assertIs(live["active_nav_button"], history)
        inspector.assertEqual(live["current_frame"].size(), live["glass_card"].size())
        QTest.mouseClick(buttons["聊天"], Qt.MouseButton.LeftButton)
        wait_for(lambda: live["current_frame"] is live["social_frame"] and not live["is_animating"])
        friends = [{"phone": "fixture-lin", "nickname": "林夏"}, {"phone": "fixture-chen", "nickname": "陈澈"}]
        live["render_friends_ui"](friends, [{"id": "fixture-group", "name": "读书小组", "member_count": 3}])
        live["select_chat"]("fixture-lin", "林夏")
        live["render_chat_messages"]([
            {"id": "msg-1", "sender": "fixture-lin", "type": "text", "msg": "周末一起去看展吗？"},
            {"id": "msg-2", "sender": "fixture-self", "type": "text", "msg": "好呀，周六下午见。"}])

        editor = live["chat_input_box"]
        splitter = live["social_frame"].findChild(QSplitter)
        inspector.assertIsNotNone(splitter, "The conversation list must be resizable with a mouse")

        def icon_bounds(button):
            # Tag only the vector ink so text, focus rings and the rail background
            # cannot make a static icon pass the scale/lift check.
            paint_icon = live["_paint_navigation_icon"]

            def mark(painter, role, center, color, *args):
                paint_icon(painter, role, center, QColor("magenta"), *args)

            with patch.dict(live, _paint_navigation_icon=mark):
                image = button.grab().toImage()
            pixels = []
            for y in range(image.height()):
                for x in range(image.width()):
                    color = image.pixelColor(x, y)
                    if color.red() > 170 and color.blue() > 170 and color.green() < 90:
                        pixels.append((x, y))
            inspector.assertTrue(pixels, "Vector navigation icon did not paint")
            xs, ys = zip(*pixels)
            return max(xs) - min(xs) + 1, (min(ys) + max(ys)) / 2

        rail_widths = {}
        for name, width, height in (("wide", 1180, 760), ("narrow", 760, 540)):
            root.resize(width, height)
            QTest.qWait(140)
            inspector.assertEqual((root.width(), root.height()), (width, height))
            rail_origin = rail.mapTo(root, QPoint())
            body_origin = body.mapTo(root, QPoint())
            indicator = live["status_lbl"]
            inspector.assertIs(indicator.parentWidget(), root)
            inspector.assertTrue(root.rect().contains(indicator.geometry()))
            inspector.assertLess(indicator.geometry().bottom(), live["glass_card"].mapTo(root, QPoint()).y())
            inspector.assertTrue(indicator.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
            inspector.assertLessEqual(rail_origin.x() + rail.width(), body_origin.x())
            inspector.assertGreater(rail.height(), rail.width() * 2)
            rail_widths[name] = rail.width()
            inspector.assertTrue(all(b.isVisibleTo(root) and b.isEnabled() for b in buttons.values()))
            ordered = sorted((b.mapTo(rail, QPoint()).y(), b.height()) for b in buttons.values())
            for (y, h), (next_y, _) in zip(ordered, ordered[1:]):
                inspector.assertLessEqual(y + h, next_y)
            search = buttons["搜索"]
            QTest.mouseMove(editor, editor.rect().center())
            wait_for(lambda: search.getHoverGlow() == 0)
            rest_width, rest_center = icon_bounds(search)
            hit_rects = [button.geometry() for button in buttons.values()]
            search_animation, = search.findChildren(QPropertyAnimation)
            for _ in range(3):
                QTest.mouseMove(search, search.rect().center())
                QTest.qWait(20)
                QTest.mouseMove(editor, editor.rect().center())
                QTest.qWait(20)
            QTest.mouseMove(search, search.rect().center())
            wait_for(lambda: search.getHoverGlow() == 1)
            hover_width, hover_center = icon_bounds(search)
            inspector.assertGreater(hover_width, rest_width)
            inspector.assertLess(hover_center, rest_center)
            inspector.assertEqual([button.geometry() for button in buttons.values()], hit_rects)
            inspector.assertIs(live["current_frame"], live["social_frame"])
            inspector.assertIs(live["active_nav_button"], buttons["聊天"])
            QTest.mouseMove(editor, editor.rect().center())
            wait_for(lambda: search.getHoverGlow() == 0)
            inspector.assertEqual(icon_bounds(search), (rest_width, rest_center))
            inspector.assertEqual(search.findChildren(QPropertyAnimation), [search_animation])
            input_end = editor.mapTo(root, editor.rect().bottomRight())
            if output := os.environ.get("JIMI_DESKTOP_LAYOUT_SCREENSHOTS"):
                folder = Path(output)
                folder.mkdir(parents=True, exist_ok=True)
                inspector.assertTrue(root.grab().save(str(folder / f"desktop-{name}.png")))
            geometry = [(w.objectName() or type(w).__name__, w.mapTo(root, QPoint()).toTuple(),
                         w.size().toTuple()) for w in (rail, body, live["glass_card"], live["social_frame"],
                                                      splitter, splitter.widget(1), editor)]
            inspector.assertTrue(root.rect().contains(input_end), f"Clipped input at {name}: {geometry}")
            inspector.assertGreater(editor.width(), 75)
            if name == "wide":
                text_bubbles = splitter.findChildren(live["ChatTextLabel"])
                inspector.assertEqual(len(text_bubbles), 2)
                for label in text_bubbles:
                    inspector.assertGreaterEqual(label.contentsRect().width(),
                                                 label.fontMetrics().horizontalAdvance(label.text()))
                editor.setText("草稿")
                handle = splitter.handle(1)
                start = handle.rect().center()
                before = splitter.sizes()
                QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=start)
                QTest.mouseMove(handle, start + QPoint(42, 0))
                QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=start + QPoint(42, 0))
                inspector.assertNotEqual(before[0], splitter.sizes()[0])
                inspector.assertEqual(editor.text(), "草稿")
                editor.clear()
        inspector.assertLess(rail_widths["narrow"], rail_widths["wide"])
        editor.setFocus()
        QTest.keyClick(editor, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        wait_for(lambda: live["current_frame"] is live["home_frame"] and
                 not live["is_animating"] and live["home_search_box"].hasFocus())
        actions = dict(live["desktop_feature_widgets"])
        for key in ("local_search", "ai_search", "web_search", "oxygen_assistant"):
            button = actions[key]
            inspector.assertTrue(button.isVisibleTo(root))
            for corner in (button.rect().topLeft(), button.rect().bottomRight()):
                inspector.assertTrue(root.rect().contains(button.mapTo(root, corner)), key)
                parent = button.parentWidget()
                inspector.assertTrue(parent.rect().contains(button.mapTo(parent, corner)), key)
        actions["oxygen_assistant"].click()
        wait_for(lambda: live["current_frame"] is live["ai_frame"] and not live["is_animating"])
        inspector.assertEqual(live["ai_page_title"].text(), "小基米")
        from unittest.mock import Mock
        ai_service = Mock()
        ai_service.ask.return_value = {"answer": "延迟的助手回复"}
        live["get_desktop_ai"] = lambda: ai_service
        with patch.object(live["threading"], "Thread") as runner:
            live["ai_followup_box"].setText("测试延迟回复")
            live["start_followup_ai"]()
            deliver_answer = runner.call_args.kwargs["target"]
        inspector.assertIsNotNone(live["desktop_ai_pending"])
        live["navigate_to"](live["desktop_life_frame"])
        inspector.assertIsNotNone(live["desktop_life_view"])
        live["navigate_to"](live["desktop_feed_frame"])  # Queued behind the weather transition.
        live["switch_desktop_edition"]()
        deliver_answer()
        QTest.qWait(550)
        inspector.assertFalse(live["desktop_oxygen_active"]())
        inspector.assertFalse(live["is_animating"])
        inspector.assertIsNone(live["pending_frame"])
        inspector.assertIs(live["current_frame"], live["home_frame"])
        inspector.assertFalse(live["desktop_life_frame"].isVisibleTo(root))
        inspector.assertFalse(live["desktop_feed_frame"].isVisibleTo(root))
        inspector.assertFalse(live["desktop_assistant_button"].isVisibleTo(root))
        inspector.assertEqual(visible(), {"搜索", "聊天", "搜索记录", "我的"})
        inspector.assertIsNone(live["desktop_ai_origin"])
        inspector.assertIsNone(live["desktop_ai_pending"])
        inspector.assertNotIn("延迟的助手回复", live["ai_textbox"].toPlainText())
        inspector.assertEqual(live["ai_page_title"].text(), "基米思考")
        inspector.assertEqual(live["_read_theme_settings"]().get("edition"), "hydrogen")
        live["logout_from_account"]()
        QTest.qWait(100)
        inspector.assertEqual(indicator.geometry().top(), 1)
        live["DESKTOP_SESSION"] = object()
        live["finish_desktop_login"]("fixture-second", "", {"nickname": "第二账号"}, live["DESKTOP_SESSION"])
        inspector.assertIsNone(live["desktop_feed_view"])
        inspector.assertIsNone(live["desktop_life_view"])
        inspector.assertIs(live["current_frame"], live["home_frame"])
        root.hide()


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        probe()
    else:
        unittest.main()
