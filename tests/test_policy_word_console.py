"""Drive the local policy editor's real Tk controls without starting the server."""

import ast
import copy
from concurrent.futures import Future
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock
import uuid

from jimi_policy_documents import PolicyDocuments, PolicyImportError, document_id, draft_values


def descendants(widget, kind):
    for child in widget.winfo_children():
        if isinstance(child, kind):
            yield child
        yield from descendants(child, kind)


class WordConsoleEditor(unittest.TestCase):
    def test_import_preview_change_to_text_and_publish_separate_drafts(self):
        import customtkinter as ctk
        from PIL import Image
        from tkinter import TclError

        try:
            root = ctk.CTk()
        except TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        root.withdraw()
        def close_fixture():
            # CTk schedules DPI and theme callbacks on the same Tcl interpreter.
            for timer in root.tk.splitlist(root.tk.call("after", "info")):
                root.tk.call("after", "cancel", timer)
            root.destroy()
        self.addCleanup(close_fixture)
        directory = self.enterContext(tempfile.TemporaryDirectory())
        published = {"version": "old", "agreement": "旧协议", "privacy": "旧隐私"}
        store = {"published": published.copy()}
        lock = threading.RLock()
        chooser = Mock()
        messages = Mock()
        messages.askyesno.return_value = True

        # The conversion boundary supplies distinguishable pages and text for both formats.
        # UI callbacks, worker thread, draft storage and publication all run the production code.
        def render(source, output):
            self.assertIsNot(threading.current_thread(), threading.main_thread())
            for page, color in enumerate(("red", "blue"), start=1):
                Image.new("RGB", (100, 70), color).save(output / f"{page}.png")
            return source.read_text(encoding="utf-8")

        def save(updated):
            store.update(copy.deepcopy(updated))

        documents = PolicyDocuments(Path(directory) / "pages", lock, lambda: copy.deepcopy(store),
                                    save, renderer=render)
        env = {
            "customtkinter": ctk, "root": root, "DB_LOCK": lock, "load_policy_store": documents.load,
            "messagebox": messages, "filedialog": chooser, "publication_time_label": lambda date: date or "",
            "draft_values": draft_values, "document_id": document_id, "PolicyImportError": PolicyImportError,
            "policy_documents": documents, "policy_word_label": documents.label,
            "import_policy_word": documents.import_word, "threading": threading, "Future": Future,
            "Image": Image, "uuid": uuid, "time": time, "save_db": lambda _, data: save(data), "POLICY_DB": None,
        }
        # 123.py creates the live server and admin GUI at module scope.
        source = Path(__file__).resolve().parents[1] / "123.py"
        module = ast.parse(source.read_text(encoding="utf-8-sig"))
        names = {"_check_policy_editor", "save_policy_draft", "publish_policies", "open_policy_editor"}
        module.body = [fn for fn in module.body if isinstance(fn, ast.FunctionDef) and fn.name in names]
        exec(compile(module, str(source), "exec"), env)
        env["open_policy_editor"]()
        editor = next(descendants(root, ctk.CTkToplevel))
        editor.withdraw()
        textboxes = list(descendants(editor, ctk.CTkTextbox))
        self.assertEqual(len(textboxes), 2)

        def buttons(window, caption):
            return [button for button in descendants(window, ctk.CTkButton) if button.cget("text") == caption]

        import_buttons = buttons(editor, "导入 Word")
        preview_buttons = buttons(editor, "预览排版")
        text_buttons = buttons(editor, "改用文字")
        self.assertEqual([len(group) for group in (import_buttons, preview_buttons, text_buttons)], [2, 2, 2])
        for index, (kind, filename, text) in enumerate((
            ("agreement", "协议.docx", "协议数字 87"), ("privacy", "隐私.doc", "隐私数字 12")
        )):
            path = Path(directory) / filename
            path.write_text(text, encoding="utf-8")
            chooser.askopenfilename.return_value = str(path)
            import_buttons[index].invoke()
            deadline = time.monotonic() + 7
            while filename not in textboxes[index].get("1.0", "end") and time.monotonic() < deadline:
                root.update()
                if messages.showerror.called:
                    self.fail(str(messages.showerror.call_args))
                time.sleep(.01)
            self.assertIn(filename, textboxes[index].get("1.0", "end"))
            textboxes[index].insert("end", "尝试修改")
            self.assertNotIn("尝试修改", textboxes[index].get("1.0", "end"))
            self.assertIsNotNone(document_id(store["draft"][kind]))
            self.assertEqual(store["published"], published)
            if index == 0:
                self.assertEqual(store["draft"]["privacy"], published["privacy"])

            preview_buttons[index].invoke()
            preview = next(descendants(editor, ctk.CTkToplevel))
            preview.withdraw()
            previous, following = (buttons(preview, label)[0] for label in ("上一页", "下一页"))
            labels = list(descendants(preview, ctk.CTkLabel))
            position = next(label for label in labels if label.cget("text") == "1 / 2")
            image = next(label for label in labels if isinstance(label.cget("image"), ctk.CTkImage))
            self.assertEqual(image.cget("image").cget("light_image").getpixel((0, 0)), (255, 0, 0))
            self.assertEqual(previous.cget("state"), "disabled")
            following.invoke()
            self.assertEqual(position.cget("text"), "2 / 2")
            self.assertEqual(image.cget("image").cget("light_image").getpixel((0, 0)), (0, 0, 255))
            self.assertEqual(following.cget("state"), "disabled")
            previous.invoke()
            self.assertEqual(position.cget("text"), "1 / 2")
            preview.destroy()

        privacy_token = store["draft"]["privacy"]
        text_buttons[0].invoke()
        self.assertEqual(textboxes[0].get("1.0", "end-1c"), "协议数字 87")
        textboxes[0].insert("end", " 已修改")
        buttons(editor, "保存草稿")[0].invoke()
        self.assertEqual(store["draft"], {"agreement": "协议数字 87 已修改", "privacy": privacy_token})
        self.assertEqual(store["published"], published)
        buttons(editor, "发布新版")[0].invoke()
        messages.showerror.assert_not_called()
        self.assertNotEqual(store["published"]["version"], published["version"])
        self.assertEqual(store["published"]["agreement"], "协议数字 87 已修改")
        self.assertEqual(store["published"]["privacy"], "隐私数字 12")
        self.assertEqual(set(store["published"]["word_documents"]), {"privacy"})


if __name__ == "__main__":
    unittest.main()
