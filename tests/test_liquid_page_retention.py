# 测试阅读说明：本文件覆盖“玻璃页面保留与资源释放”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline regressions for material-independent page work and list reuse."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import jimi_performance as performance
import jimi_liquid_ui as design
import test_liquid_contacts as fixtures
from test_ui_versions import app, labels


class LiquidPageRetentionTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def direct_ui(self):
        ui = self.make_ui("liquid")
        ui._native_direct_primary_motion = True
        ui.show_primary("chat", animate=False)
        return ui

    def test_direct_chat_mine_never_constructs_transit_search(self):
        for advanced in (False, True):
            with self.subTest(advanced=advanced):
                ui = self.direct_ui()
                ui._advanced_material_ready = True
                ui.performance_mode = advanced
                ui.show_primary("chat", animate=False)
                with patch.object(ui, "_primary_view", wraps=ui._primary_view) as build:
                    ui.show_primary("mine")
                    self.assertEqual([c.args[0] for c in build.call_args_list], ["mine"])
                self.assertIsNone(ui._primary_panes["search"].content.content)
                self.assertEqual(ui._primary_stack._c, "JimiPrimaryPages")
                self.assertEqual(ui._primary_stack.advanced_material, advanced)

    def test_ordinary_material_native_navigation_retargets_without_python_queue(self):
        ui = self.direct_ui()
        stack = ui._primary_stack
        with patch.object(ui, "_animate_primary_in", new=AsyncMock()) as old_animation:
            for tab in ("mine", "chat", "mine", "search") * 5:
                asyncio.run(ui.navigate_primary(tab))
                self.assertEqual(ui.active_tab, tab)
                self.assertIs(ui._primary_stack, stack)
                self.assertIsNone(ui._liquid_primary_target)
            old_animation.assert_not_called()
        ui._advanced_primary_settled(SimpleNamespace(control=stack, index=0))
        self.assertTrue(ui._navigation_transitioning)
        ui._advanced_primary_settled(SimpleNamespace(control=stack, index=1))
        self.assertFalse(ui._navigation_transitioning)

    def test_ordinary_search_retains_input_results_and_context(self):
        ui = self.direct_ui()
        ui.show_primary("search", animate=False)
        field, host = ui.aurora_input, ui.search_result_host
        field.value = "不丢失的搜索"
        ui.show_primary("mine", animate=False)
        with patch.object(ui, "build_search_page", side_effect=AssertionError("rebuild")):
            ui.show_primary("search", animate=False)
        self.assertIs(ui.aurora_input, field)
        self.assertIs(ui.search_result_host, host)
        self.assertEqual(field.value, "不丢失的搜索")

    def test_ordinary_preparation_does_not_enable_expensive_optics_lease(self):
        ui = self.direct_ui()
        self.assertFalse(ui._performance.allowed())
        self.assertTrue(ui._performance.preparation_allowed())
        self.assertEqual(ui._performance.native_desired, (False, False))
        token = ui._performance.pending
        self.assertIsNotNone(token)
        with patch.object(performance.asyncio, "sleep", new=AsyncMock()):
            asyncio.run(ui._performance._prepare(token))
        self.assertTrue(all(p.content.content is not None for p in ui._primary_panes.values()))
        self.assertFalse(ui.performance_mode)
        self.assertEqual(ui.active_tab, "chat")
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_contact_change_reuses_list_and_unchanged_rows(self):
        ui = self.direct_ui()
        first = dict(ui.friends[0])
        second = dict(first, phone="13700000000", nickname="Second")
        ui.friends = [first, second]
        ui.render_contact_list()
        listing = ui.friends_list_host.content
        row_a, row_b = listing.controls
        ui.friends = [dict(second, last_msg="New preview"), first]
        with patch.object(ui, "build_contact_card", wraps=ui.build_contact_card) as build:
            ui.render_contact_list()
            self.assertEqual(build.call_count, 1)
        self.assertIs(ui.friends_list_host.content, listing)
        self.assertIs(listing.controls[1], row_a)
        self.assertIsNot(listing.controls[0], row_b)

    def test_contact_update_during_motion_is_coalesced_until_settled(self):
        ui = self.direct_ui()
        ui.show_primary("mine", animate=False)
        ui.show_primary("chat", animate=True)
        updated = [dict(ui.friends[0], last_msg="Arrived during transition")]
        result = {"friends": updated, "groups": ui.groups}
        with patch.object(ui, "call_api", new=AsyncMock(return_value=result)), \
                patch.object(ui, "render_contact_list", wraps=ui.render_contact_list) as render:
            asyncio.run(ui.refresh_contacts(True))
            self.assertEqual(ui.friends, updated)
            render.assert_not_called()
            self.assertTrue(ui._contacts_render_pending)
            ui._advanced_primary_settled(SimpleNamespace(control=ui._primary_stack, index=0))
            render.assert_called_once_with(update=True)
        self.assertFalse(ui._contacts_render_pending)

    def test_advanced_content_keeps_tint_without_live_glass(self):
        ui = self.direct_ui()
        ui._advanced_material_ready = ui.performance_mode = True
        card = design.liquid_surface(ui, bgcolor="#A8456789")
        self.assertFalse(card.glass_enabled)
        self.assertEqual(card.bgcolor, "#D6456789")
        self.assertIsNone(card.border)
        design.normalize_tree(ui, card)
        self.assertEqual(card.bgcolor, "#D6456789")
        ui.performance_mode = False
        design.normalize_tree(ui, card)
        self.assertEqual(card.bgcolor, "#A8456789")

    def test_pending_contacts_flush_after_secondary_return(self):
        ui = self.direct_ui()
        ui.show_primary("mine", animate=False)
        ui.show_primary("chat", animate=True)
        ui.friends = [dict(ui.friends[0], last_msg="After secondary return")]
        ui._contacts_render_pending = True
        ui.open_account_page()
        with patch.object(ui, "render_contact_list", wraps=ui.render_contact_list) as render:
            ui._advanced_primary_settled(SimpleNamespace(control=ui._primary_stack, index=0))
            render.assert_not_called()
            ui._pop_secondary_now()
            render.assert_called_once_with(update=True)
        self.assertFalse(ui._contacts_render_pending)
        self.assertIn("After secondary return", labels(ui.friends_list_host))

    def test_hidden_search_completion_and_error_are_shown_on_return(self):
        for fails in (False, True):
            with self.subTest(fails=fails):
                ui = self.direct_ui()
                ui.show_primary("search", animate=False)
                ui.aurora_input.value = "测试"
                host = ui.search_result_host

                async def scenario():
                    entered, release = asyncio.Event(), asyncio.Event()

                    async def fetch(_):
                        entered.set()
                        await release.wait()
                        if fails:
                            raise app.ApiError("离线", code="CONNECTION_ERROR")
                        return {}

                    with patch.object(ui, "_get_search_catalog", side_effect=fetch):
                        request = asyncio.create_task(ui.perform_normal_search())
                        await asyncio.wait_for(entered.wait(), 2)
                        ui.show_primary("mine", animate=False)
                        release.set()
                        await asyncio.wait_for(request, 2)
                    self.assertIsNone(ui._normal_search_pending)
                    self.assertIsNotNone(ui._retained_search_result)
                    self.assertIn("正在搜索…", labels(host))
                    ui.show_primary("search", animate=False)

                asyncio.run(scenario())
                self.assertIs(ui.search_result_host, host)
                self.assertIsNone(ui._retained_search_result)
                self.assertNotIn("正在搜索…", labels(host))
                self.assertIn("搜索失败" if fails else "暂无内容", labels(host))

    def test_normal_search_completes_beneath_ai_secondary(self):
        ui = self.direct_ui()
        ui.show_primary("search", animate=False)
        ui.aurora_input.value = "测试"
        host = ui.search_result_host

        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()
            ai_entered, ai_release = asyncio.Event(), asyncio.Event()

            async def catalog(_):
                entered.set()
                await release.wait()
                return {}

            async def ai(*_):
                ai_entered.set()
                await ai_release.wait()
                return {"answer": "离线测试回答"}

            with patch.object(ui, "_get_search_catalog", side_effect=catalog), \
                    patch.object(ui, "call_api", side_effect=ai):
                normal = asyncio.create_task(ui.perform_normal_search())
                await asyncio.wait_for(entered.wait(), 2)
                generation = ui._normal_search_generation
                request = asyncio.create_task(ui.perform_ai_search())
                await asyncio.wait_for(ai_entered.wait(), 2)
                self.assertEqual(ui._normal_search_generation, generation)
                self.assertTrue(ui._secondary_stack)
                release.set()
                await asyncio.wait_for(normal, 2)
                self.assertIsNotNone(ui._retained_search_result)
                self.assertIn("正在搜索…", labels(host))
                ai_release.set()
                await asyncio.wait_for(request, 2)
                self.assertTrue(ui._secondary_stack)
                ui._pop_secondary_now()

        asyncio.run(scenario())
        self.assertIs(ui.search_result_host, host)
        self.assertIsNone(ui._retained_search_result)
        self.assertNotIn("正在搜索…", labels(host))
        self.assertIn("暂无内容", labels(host))


if __name__ == "__main__":
    unittest.main()
