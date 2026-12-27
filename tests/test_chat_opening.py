"""Check identity and data continuity while handing a pending snapshot to a new view."""
import marshal
import unittest

import test_chat_preview as preview


class ChatOpeningTests(unittest.IsolatedAsyncioTestCase):
    setUp = preview.ChatPreviewHydrationTests.setUp
    make_ui = preview.ChatPreviewHydrationTests.make_ui
    prepared = preview.ChatPreviewHydrationTests.prepared

    async def test_pending_prefix_preserves_scroll_offset_and_tombstones(self):
        ui, item, records, scope, name = self.prepared()
        previous = ui._chat_cache_loading = {"host": object()}
        pending = ui._chat_cache_pending[scope, name] = {
            "scope": scope, "name": name, "dirty": True,
            "value": marshal.dumps({"messages": records[80:96], "next_index": 122}),
            "deleted": {ui._message_cache_id(records[84])},
        }
        epoch = ui.chat_epoch
        ui.open_chat(item, False)
        self.assertIsNone(previous["host"])
        self.assertIs(ui._chat_cache_loading, pending)
        self.assertIs(pending["host"], ui.chat_list)
        self.assertEqual(pending["epoch"], epoch + 1)
        self.assertEqual(pending["history_count"], 119)
        self.assertEqual(ui.chat_next_index, 122)
        self.assertEqual(ui._chat_record_offset, 80)
        self.assertEqual([row["id"] for row in ui.chat_messages],
                         [row["id"] for row in records[80:] if row["id"] != "saved-84"])
