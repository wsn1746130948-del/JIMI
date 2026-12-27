"""Callbacks may survive a modal, an account change or replacement with an identical route."""
import unittest
from unittest.mock import patch

import test_search_suggestions as fixtures


class PersonalizationEntryTests(unittest.TestCase):
    setUp = fixtures.SearchSuggestionTests.setUp
    open_more = fixtures.SearchSuggestionTests.open_more

    def test_permission_confirmation_belongs_to_one_session_and_entry(self):
        self.open_more()
        ui = self.ui
        entry = ui._secondary_stack[-1]
        entry["request_app_permission"]("installed", True)
        dialog = next(c for c in reversed(ui.page._dialogs.controls) if c.open)
        agree = next(c for c in dialog.actions if c.content == "同意")
        with patch.object(ui, "_save_recommendation_choice") as save:
            with patch.object(ui, "session", dict(ui.session)):
                agree.on_click(None)
            ui._secondary_stack[-1] = dict(entry)
            try:
                agree.on_click(None)
            finally:
                ui._secondary_stack[-1] = entry
            entry["closing"] = True
            agree.on_click(None)
            save.assert_not_called()
            entry["closing"] = False
            self.assertTrue(dialog.open)
            agree.on_click(None)
            save.assert_called_once_with("installed", True)

    def test_permission_shortcut_and_refresh_ignore_covered_page(self):
        self.open_more()
        ui = self.ui
        entry = ui._secondary_stack[-1]
        ui._secondary_stack.append({"kind": "policies"})
        try:
            with patch.object(ui, "show_dialog") as dialog, patch.object(ui, "card") as card:
                entry["request_app_permission"]("installed", False)
                entry["refresh_personalization"]()
                dialog.assert_not_called()
                card.assert_not_called()
        finally:
            ui._secondary_stack.pop()
