# 测试阅读说明：本文件覆盖“服务端管理页面分类导航”的回归场景。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Exercise the real console widgets without starting Flask or opening server data."""
import ast
from pathlib import Path
import tkinter
import unittest

import customtkinter as ctk


class ConsoleNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "123.py"
        builder = next(node for node in ast.parse(path.read_text(encoding="utf-8")).body
                       if isinstance(node, ast.FunctionDef) and node.name == "build_console_navigation")
        env = {"customtkinter": ctk}
        exec(compile(ast.Module(body=[builder], type_ignores=[]), str(path), "exec"), env)
        try:
            cls.window = ctk.CTk()
        except tkinter.TclError as error:
            raise unittest.SkipTest(str(error))
        cls.addClassCleanup(cls.window.destroy)
        cls.window.attributes("-alpha", 0)
        cls.build_navigation = staticmethod(env["build_console_navigation"])

    def setUp(self):
        for child in self.window.winfo_children():
            child.destroy()
        self.window.geometry("850x680")
        self.pages = self.build_navigation(self.window)
        self.window.update()
        bar = self.window.winfo_children()[0]
        self.groups = next(child for child in bar.winfo_children() if isinstance(child, ctk.CTkSegmentedButton))
        self.selector = next(child for child in bar.winfo_children() if isinstance(child, ctk.CTkOptionMenu))

    def select(self, widget, value):
        widget.set(value)
        widget.cget("command")(value)
        self.window.update()

    def visible(self):
        return [name for name, page in self.pages.items() if page.winfo_ismapped()]

    def test_all_pages_reachable_and_edits_survive_switches(self):
        self.assertEqual(self.visible(), ["服务器总览"])
        self.assertFalse(self.selector.winfo_ismapped())
        reached = {"服务器总览"}
        for group in self.groups.cget("values")[1:]:
            self.select(self.groups, group)
            for name in self.selector.cget("values"):
                self.select(self.selector, name)
                self.assertEqual(self.visible(), [name])
                reached.add(name)
        self.assertEqual(reached, {"服务器总览", "实时审查中心", "强推全网公告", "视频库管理", "功能管理", "功能开关", "更新发布",
                                   "状态监测", "AI 服务", "Plus开通状况", "远程管理", "Oxygen 帖子"})
        self.select(self.groups, "内容与发布")
        self.select(self.selector, "强推全网公告")
        draft = ctk.CTkEntry(self.pages["强推全网公告"])
        draft.pack()
        draft.insert(0, "尚未发布的公告")
        self.select(self.groups, "AI 与会员")
        self.select(self.groups, "内容与发布")
        self.assertEqual(self.visible(), ["强推全网公告"])
        self.assertEqual(self.selector.get(), "强推全网公告")
        self.assertEqual(draft.get(), "尚未发布的公告")

    def test_narrow_window_reflows_without_changing_current_page(self):
        self.select(self.groups, "审查与运维")
        self.select(self.selector, "远程管理")
        self.assertEqual(int(self.selector.grid_info()["row"]), 0)
        self.window.geometry("360x680")
        self.window.update()
        self.assertEqual(int(self.selector.grid_info()["row"]), 1)
        self.assertGreaterEqual(self.selector.winfo_rooty(),
                                self.groups.winfo_rooty() + self.groups.winfo_height())
        self.assertLessEqual(self.groups.winfo_rootx() + self.groups.winfo_width(),
                             self.window.winfo_rootx() + self.window.winfo_width())
        self.window.geometry("850x680")
        self.window.update()
        self.assertEqual(int(self.selector.grid_info()["row"]), 0)
        self.assertEqual(self.visible(), ["远程管理"])
