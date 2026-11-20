import unittest
from unittest.mock import AsyncMock, Mock, patch

import flet as ft
import test_liquid_contacts as fixtures
from jimi_oxygen_search import OxygenSearch, OxygenSearchPager, _post_context


class OxygenSearchTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def open(self, native=True):
        ui = self.make_ui("legacy")
        ui.store.settings["edition"] = "oxygen"
        ui.active_tab = "search"
        ui._chat_composer.supports_oxygen = native
        owner = OxygenSearch(ui)
        ui._oxygen_search = owner
        control = owner.build(ft.Container())
        return ui, owner, control

    async def test_anime_only_passes_title_and_waits_for_question(self):
        ui, owner, pager = self.open()
        self.assertIsInstance(pager, OxygenSearchPager)
        post = {"kind": "anime", "title": "离线测试作品", "text": "供应方注释", "media_url": "/cover"}
        ui.call_api = AsyncMock(return_value={"answer": "答复"})
        owner.open_shared(post)
        self.assertEqual(owner.pane, 1)
        self.assertEqual(owner.shared, ("离线测试作品", ""))
        ui.call_api.assert_not_awaited()
        owner.field.value = "好看吗？"
        await owner.send()
        args = ui.call_api.await_args.args
        self.assertEqual(args[1], "离线测试作品\n\n好看吗？")
        self.assertTrue(args[-1])
        self.assertIsNone(args[4])
        self.assertEqual(ui.store.history[0]["query"], "离线测试作品")
        self.assertIn("未附", owner.status)
        owner._select(0)
        owner._restore(ui.store.history[0])
        self.assertEqual(owner.messages[-1]["content"], "答复")

    def test_non_plus_image_does_not_download_or_switch(self):
        ui, owner, _ = self.open(native=False)
        ui.show_snack = Mock()
        with patch.object(ui, "_plus_quota_state", return_value={"is_plus": False}):
            self.assertFalse(owner.begin_share({"kind":"image","media_url":"/api/oxygen/media/99"}))
        self.assertIn("Plus", ui.show_snack.call_args.args[0])
        self.assertEqual(owner.pane, 2)
        self.urlopen.assert_not_called()
        with self.assertRaises(ValueError):
            _post_context({"kind":"image","media_url":"https://unrelated.invalid/1"})

    def test_history_switch_respects_admin_and_hydrogen_has_no_assistant(self):
        ui, owner, _ = self.open()
        enabled = ui.feature_enabled
        with patch.object(ui, "feature_enabled", side_effect=lambda k: k != "oxygen_ai_history" and enabled(k)):
            self.assertFalse(owner.build(ft.Container()).allow_history)
            owner._select(0)
            self.assertEqual(owner.pane, 2)
        ui.store.settings["edition"] = "hydrogen"
        original = ft.Container()
        self.assertIs(owner.build(original), original)

    def test_home_forward_enters_search_from_normal_mobile_entry(self):
        ui = self.make_ui("liquid")
        ui._chat_composer.supports_oxygen = True
        ui.switch_edition()
        ui.oxygen_share_ai({"kind": "anime", "title": "测试作品", "media_url": "/unused-cover"})
        self.assertEqual(ui.active_tab, "search")
        self.assertEqual(ui._oxygen_search.pane, 1)
        self.assertIsInstance(ui._oxygen_search.pager, OxygenSearchPager)
        self.assertEqual(ui._oxygen_search.shared, ("测试作品", ""))
        self.urlopen.assert_not_called()

    def test_open_assistant_tracks_heartbeat_quota_changes(self):
        ui, owner, _ = self.open()
        owner._select(1)
        state = {"limited": True, "remaining": 2, "total": 5}
        with patch.object(ui, "_plus_quota_state", return_value=state):
            ui._refresh_plus_quota_ui()
        self.assertTrue(owner.quota_notice.visible)
        self.assertIn("2 / 5", owner.quota_notice.content.value)
