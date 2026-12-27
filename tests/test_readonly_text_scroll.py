# 测试阅读说明：本文件覆盖“文本不产生独立嵌套滚动”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline regressions for copyable text that must scroll with its page."""

import copy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import ft, walk


STYLES = ("legacy", "new", "millennium", "liquid")
LONG_TEXT = "完整正文：文字应随内容框一起移动，保留选择和复制。\n" * 180
LONG_URL = "https://example.invalid/" + "long-path/" * 90


class ReadOnlyTextScrollTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def copyable(self, root, value):
        matches = [node for node in walk(root)
                   if isinstance(node, ft.Text) and node.value == value]
        self.assertEqual(len(matches), 1, "The complete text must be rendered once")
        text = matches[0]
        areas = [node for node in walk(root)
                 if isinstance(node, ft.SelectionArea) and node.content is text]
        self.assertEqual(len(areas), 1, "Long-press copying must remain available")
        self.assertFalse(text.selectable, "SelectableText adds an inner Scrollable")
        self.assertFalse(text.no_wrap)
        self.assertIsNone(text.max_lines)
        self.assertIsNone(getattr(text, "height", None))
        self.assertFalse(any(isinstance(node, (ft.ListView, ft.TextField))
                             or getattr(node, "scroll", None)
                             for node in walk(areas[0])))
        return text, areas[0]

    def one_page_scroll(self, root):
        scrolls = [node for node in walk(root)
                   if isinstance(node, ft.ListView)
                   or isinstance(node, ft.Column) and node.scroll is not None]
        self.assertEqual(len(scrolls), 1)
        self.assertFalse(any(isinstance(node, ft.Text) and node.selectable
                             for node in walk(root)))

    async def test_long_announcements_keep_copying_and_refresh_the_retained_text(self):
        for style in STYLES:
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui.announcement_cache = LONG_TEXT
                ui.show_primary("search", animate=False)
                root = ui._primary_panes["search"]
                text, area = self.copyable(root, LONG_TEXT)
                self.assertIs(text, ui.announcement_text)
                replacement = LONG_TEXT + "更新后仍显示完整正文。"
                with patch.object(ui, "call_api", new=AsyncMock(return_value={"text": replacement})):
                    await ui.refresh_announcement()
                self.assertIs(text, ui.announcement_text)
                self.assertIs(area.content, text)
                self.assertEqual(text.value, replacement)
                self.assertEqual(ui.store.read_announcement(ui.api.base_url), replacement)
                self.copyable(root, replacement)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_policy_documents_share_the_page_scroll_and_remain_copyable(self):
        formatted = ("请阅读 **这段重点**\n\n| 项目 | 用途 |\n| --- | --- |\n| 通知 | 消息 |\n\n"
                     "![流程图](https://example.invalid/flow.png)\n\n"
                     "[说明附件](https://example.invalid/policy.pdf)")
        for style in STYLES:
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui.policy_document = {"agreement": LONG_TEXT, "privacy": formatted,
                                      "version": "policy-v1",
                                      "published_at": "2026-11-01T20:30:00+00:00"}
                before = copy.deepcopy(ui.policy_document)
                with patch.object(ui, "_policy_pending", return_value=False):
                    ui.open_policies_page()
                root = ui._secondary_stack[-1]["body"]
                self.one_page_scroll(root)
                documents = [node for node in walk(root) if isinstance(node, ft.Markdown)]
                self.assertEqual([node.value for node in documents], [LONG_TEXT, formatted])
                for node in documents:
                    self.assertTrue(node.selectable and node.shrink_wrap and node.soft_line_break)
                    self.assertEqual(node.extension_set, ft.MarkdownExtensionSet.GITHUB_FLAVORED)
                    self.assertEqual(node.md_style_sheet.strong_text_style.weight, ft.FontWeight.W_700)
                    self.assertIsInstance(node.image_error_content, ft.Text)
                self.assertTrue(any(isinstance(node, ft.Text) and node.value == "发布时间：2026-11-02 04:30:00"
                                    for node in walk(root)))
                with patch.object(ui, "show_dialog") as dialog:
                    ui.show_policy_consent(registration=True)
                consent_body = dialog.call_args.args[1]
                self.one_page_scroll(consent_body)
                self.assertEqual([node.value for node in walk(consent_body) if isinstance(node, ft.Markdown)],
                                 [LONG_TEXT, formatted])
                self.assertEqual(ui.policy_document, before)

    async def test_policy_attachment_links_open_web_urls_by_tap(self):
        ui = self.make_ui("new")
        body = ui._policy_contents({"privacy": "[说明](https://example.invalid/policy.pdf)"})
        markdown = [node for node in walk(body[-1]) if isinstance(node, ft.Markdown)][0]
        with patch.object(ft.UrlLauncher, "launch_url", new_callable=AsyncMock) as launch:
            self.assertFalse(markdown.auto_follow_links)
            await markdown.on_tap_link(SimpleNamespace(data="https://example.invalid/policy.pdf"))
            await markdown.on_tap_link(SimpleNamespace(data="file:///sdcard/policy.pdf"))
            launch.assert_awaited_once_with("https://example.invalid/policy.pdf",
                                            mode=ft.LaunchMode.EXTERNAL_APPLICATION)

    def test_favorite_message_ai_and_result_details_do_not_scroll_inside_text(self):
        records = (
            {"kind": "message", "payload": {"message": {"msg": LONG_TEXT}}},
            {"kind": "ai", "payload": {"content": LONG_TEXT}},
            {"kind": "result", "payload": {"title": "收藏结果", "snippet": LONG_TEXT,
                                               "url": LONG_URL}},
        )
        for style in STYLES:
            for record in records:
                with self.subTest(style=style, kind=record["kind"]):
                    ui = self.make_ui(style)
                    before = copy.deepcopy(record)
                    ui.open_favorite_detail(record)
                    root = ui._secondary_stack[-1]["body"]
                    self.one_page_scroll(root)
                    self.copyable(root, LONG_TEXT)
                    if record["kind"] == "result":
                        self.copyable(root, LONG_URL)
                        self.assertTrue(any(isinstance(node, ft.TextButton) and node.url == LONG_URL
                                            for node in walk(root)))
                    self.assertEqual(record, before)

    def test_history_queries_links_and_saved_ai_answers_follow_one_page_scroll(self):
        records = (
            {"query": LONG_TEXT, "results": [{"title": "搜索结果", "url": LONG_URL}]},
            {"type": "ai", "query": "保存的问题", "messages": [
                {"role": "assistant", "content": LONG_TEXT}]},
        )
        for style in STYLES:
            for record in records:
                with self.subTest(style=style, kind=record.get("type", "normal")):
                    ui = self.make_ui(style)
                    before = copy.deepcopy(record)
                    ui.open_history_detail(record)
                    root = ui._secondary_stack[-1]["body"]
                    self.one_page_scroll(root)
                    self.copyable(root, LONG_TEXT)
                    if "results" in record:
                        self.copyable(root, LONG_URL)
                    self.assertEqual(record, before)

    async def test_account_uid_retains_copying_after_in_place_profile_refresh(self):
        for style in STYLES:
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui.session["uid"] = "00001"
                ui.open_account_page()
                root = ui._secondary_stack[-1]["body"]
                text, area = self.copyable(root, "UID：00001")
                fields = [node for node in walk(root) if isinstance(node, ft.TextField)]
                self.assertTrue(fields)
                self.assertTrue(all(not field.read_only for field in fields))
                with patch.object(ui, "call_api", new=AsyncMock(return_value={"uid": "00008"})):
                    await ui.refresh_account_uid(text, ui._cache_scope(), ui.phone)
                self.assertIs(area.content, text)
                self.assertEqual(text.value, "UID：00008")
                self.copyable(root, "UID：00008")
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
