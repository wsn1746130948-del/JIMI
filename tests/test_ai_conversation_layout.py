# 测试阅读说明：本文件覆盖“基米思考消息与输入框布局”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline AI conversation scrolling, text selection and async race regressions."""

import copy
import unittest
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, walk


class AIConversationLayoutTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def conversation(self, style="legacy", *, long=False):
        ui = self.make_ui(style)
        answer = ("完整回答：" + "长段落需要随整个对话滚动。\n" * 160) if long else "第一段回答"
        ui.ai_context = [
            {"role": "user", "content": "第一个问题"},
            {"role": "assistant", "content": answer},
        ]
        ui.current_ai_record = None
        ui._ai_history_scope = ui._cache_scope()
        ui.show_ai_conversation()
        return ui

    def contents(self, ui):
        """Read message text without depending on a theme's surface wrapper."""
        result = []
        for message in ui.ai_messages_list.controls:
            areas = [node for node in walk(message) if isinstance(node, ft.SelectionArea)]
            self.assertEqual(len(areas), 1)
            texts = [node for node in walk(areas[0]) if isinstance(node, ft.Text)]
            self.assertEqual(len(texts), 1)
            result.append(texts[0].value)
        return result

    async def test_four_themes_keep_latest_at_bottom_when_viewport_shrinks(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.conversation(style, long=True)
                original_context = copy.deepcopy(ui.ai_context)
                self.assertTrue(ui.ai_messages_list.reverse)
                self.assertEqual(self.contents(ui), [item["content"] for item in reversed(original_context)])
                self.assertEqual(ui.ai_context, original_context)
                self.assertIsNotNone(ui.followup_input)
                # Keyboard-driven constraints change the existing reversed
                # viewport; no page remount or backend request is needed.
                original_list = ui.ai_messages_list
                with patch.object(ui, "show_secondary") as remount:
                    ui.page.height = 500
                    ui._handle_page_resize(type("Resize", (), {"height": 500})())
                self.assertIs(ui.ai_messages_list, original_list)
                self.assertEqual(self.contents(ui), [item["content"] for item in reversed(original_context)])
                remount.assert_not_called()
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    async def test_long_answers_are_selectable_without_a_nested_scrolling_text_field(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.conversation(style, long=True)
                assistant = ui.ai_messages_list.controls[0]
                area = next(node for node in walk(assistant) if isinstance(node, ft.SelectionArea))
                text = next(node for node in walk(area) if isinstance(node, ft.Text))
                self.assertEqual(text.value, ui.ai_context[-1]["content"])
                self.assertFalse(text.selectable)
                self.assertFalse(text.no_wrap)
                self.assertIsNone(text.max_lines)
                self.assertFalse(any(isinstance(node, (ft.ListView, ft.TextField)) for node in walk(assistant)))
                self.assertFalse(any(getattr(node, "scroll", None) for node in walk(assistant)))
                self.assertEqual(self.contents(ui)[0], ui.ai_context[-1]["content"])
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    async def test_followup_appears_immediately_and_success_keeps_request_context_chronological(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.conversation(style)
                before = copy.deepcopy(ui.ai_context)
                query, answer = "继续说明", "第二段回答"
                complete = before + [{"role": "user", "content": query},
                                     {"role": "assistant", "content": answer}]

                async def infer(_method, actual_query, context):
                    self.assertEqual(actual_query, query)
                    self.assertEqual(context, before)
                    self.assertEqual(self.contents(ui), [query, before[1]["content"], before[0]["content"]])
                    return {"answer": answer, "messages": complete}

                ui.followup_input.value = query
                with patch.object(ui, "call_api", new=AsyncMock(side_effect=infer)), \
                     patch.object(ui, "_assert_plus_quota"), \
                     patch.object(ui, "_scroll_ai_bottom", new=AsyncMock()):
                    await ui.perform_ai_followup()
                self.assertEqual(ui.ai_context, complete)
                self.assertEqual(self.contents(ui), [item["content"] for item in reversed(complete)])
                self.assertFalse(ui.followup_input.disabled)
                self.assertEqual(ui.followup_thinking.height, 0)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    async def test_failed_followup_stays_next_to_its_question_at_the_latest_end(self):
        ui = self.conversation("liquid")
        before = copy.deepcopy(ui.ai_context)
        ui.followup_input.value = "失败的问题"
        with patch.object(ui, "call_api", new=AsyncMock(side_effect=app.ApiError("离线测试"))), \
             patch.object(ui, "_assert_plus_quota"), \
             patch.object(ui, "_scroll_ai_bottom", new=AsyncMock()):
            await ui.perform_ai_followup()
        self.assertEqual(ui.ai_context[:2], before)
        self.assertEqual(ui.ai_context[-2]["content"], "失败的问题")
        self.assertIn("离线测试", ui.ai_context[-1]["content"])
        self.assertEqual(self.contents(ui), [item["content"] for item in reversed(ui.ai_context)])
        self.assertFalse(ui.followup_input.disabled)
        self.urlopen.assert_not_called()

    async def test_bottom_scroll_targets_zero_and_ignores_replaced_or_covered_conversations(self):
        ui = self.conversation()
        current = ui.ai_messages_list
        with patch.object(app.asyncio, "sleep", new=AsyncMock()), \
             patch.object(current, "scroll_to", new=AsyncMock()) as scroll:
            await ui._scroll_ai_bottom(current)
            scroll.assert_awaited_once_with(offset=0, duration=220)
        ui.show_ai_conversation()
        replacement = ui.ai_messages_list
        with patch.object(app.asyncio, "sleep", new=AsyncMock()), \
             patch.object(current, "scroll_to", new=AsyncMock()) as old_scroll, \
             patch.object(replacement, "scroll_to", new=AsyncMock()) as new_scroll:
            await ui._scroll_ai_bottom(current)
            old_scroll.assert_not_awaited()
            new_scroll.assert_not_awaited()
        for entry_state in ({"kind": "appearance"}, {"closing": True}):
            with self.subTest(entry_state=entry_state), \
                 patch.dict(ui._secondary_stack[-1], entry_state), \
                 patch.object(app.asyncio, "sleep", new=AsyncMock()), \
                 patch.object(replacement, "scroll_to", new=AsyncMock()) as scroll:
                await ui._scroll_ai_bottom(replacement)
                scroll.assert_not_awaited()
        self.urlopen.assert_not_called()

    async def test_view_replaced_during_scroll_delay_is_not_scrolled(self):
        ui = self.conversation()
        current = ui.ai_messages_list
        replacement = ft.ListView(reverse=True)

        async def replaced_during_delay(_duration):
            ui.ai_messages_list = replacement

        with patch.object(app.asyncio, "sleep", new=replaced_during_delay), \
             patch.object(current, "scroll_to", new=AsyncMock()) as old_scroll, \
             patch.object(replacement, "scroll_to", new=AsyncMock()) as new_scroll:
            await ui._scroll_ai_bottom(current)
            old_scroll.assert_not_awaited()
            new_scroll.assert_not_awaited()
        self.urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
