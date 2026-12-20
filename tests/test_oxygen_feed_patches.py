"""Native PageView callbacks, using real Flet diffs and no network or player."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import flet as ft
from flet.controls.object_patch import ObjectPatch
from flet.messaging.protocol import configure_encode_object_for_msgpack
from flet.messaging.session import patch_dataclass
import msgpack

import jimi_oxygen_feed as feed
import test_ui_versions as fixtures


class FeedPatches(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.UIVersionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.ui = fixture.make_ui(seeded=True)
        self.ui.store.settings["edition"] = "oxygen"
        self.ui.active_tab = "home"
        self.feed = feed._feed(self.ui)
        self.feed.items = [dict(id=str(i), kind="text", text="普通帖子") for i in range(1, 61)]
        self.feed.index = 30
        self.feed.loaded = True
        self.updates = []

    @staticmethod
    def publish(old, new):
        diff, _, _ = ObjectPatch.from_diff(old, new, ft.BaseControl)
        msgpack.packb(diff.to_message(), default=configure_encode_object_for_msgpack(ft.BaseControl))
        return diff.to_message()

    def mount(self):
        self.feed.build()
        self.pager = self.feed.panel.content
        self.publish(None, self.feed.panel)

        def update(target):
            self.updates.append(target)
            self.publish(target, target)
        self.ui._update_transition_layer = update

    def swipe(self, index):
        self.updates.clear()
        patch_dataclass(self.pager, {"selected_index": index})
        asyncio.run(self.feed.changed(SimpleNamespace(control=self.pager)))
        self.assertLessEqual(len(self.publish(self.feed.panel, self.feed.panel)), 1,
                             "No descendant updates should remain unsent")

    def test_adjacent_swipes_patch_two_slots_and_duplicates_do_nothing(self):
        self.mount()
        slots = tuple(self.pager.controls)
        for index in (31, 30, 31):
            self.swipe(index)
            self.assertEqual({id(control) for control in self.updates}, {id(slots[28]), id(slots[33])})
            self.assertEqual([i for i, item in enumerate(slots) if item.content], list(range(index-2, index+3)))
            self.assertTrue(all(a is b for a, b in zip(slots, self.pager.controls)))
        self.swipe(31)
        self.assertFalse(self.updates)

    def test_large_jump_and_insert_reconcile_pager(self):
        self.mount()
        self.swipe(13)
        self.assertIs(self.updates[0], self.feed.panel)
        self.feed.items.insert(14, dict(id="100", kind="text", text="刚插入的帖子"))
        self.swipe(14)
        self.assertIs(self.updates[0], self.feed.panel)
        self.assertIs(self.pager.controls[14], self.feed.cards["100"])

    def test_image_now_in_range_is_published_without_sending_entire_pager(self):
        self.feed.items[32].update(kind="image", media_url="/api/oxygen/media/33")
        with patch.object(self.feed, "_schedule_media_prefetch"):
            self.mount()
            image = self.feed.image_slots["33"]
            self.swipe(31)
        self.assertIsInstance(image.content, ft.Stack)
        self.assertTrue(any(item is image for item in self.updates))
        self.assertFalse(any(item is self.feed.panel for item in self.updates))

    def test_video_start_and_stop_patch_only_player_slot(self):
        self.feed.items[30].update(kind="video", media_url="/api/oxygen/media/31")
        self.mount()
        slot, _, standby, *_ = self.feed.video_slots["31"]
        with patch.object(self.feed, "_make_video", return_value=ft.Text("player")):
            self.feed._play_inline("31")
            self.assertIsNot(slot.content, standby)
            self.feed.stop_inline()
        self.assertIs(slot.content, standby)
        self.assertEqual([id(item) for item in self.updates], [id(slot)] * 2)
        self.assertLessEqual(len(self.publish(self.feed.panel, self.feed.panel)), 1)
