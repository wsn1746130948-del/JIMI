"""Configuration refreshes and selection events must stay bound to the original entry."""
import unittest
from unittest.mock import patch

import test_ai_model_preferences as fixtures


class SearchPreferenceEntryTests(unittest.TestCase):
    setUp = fixtures.AIModelPreferencesTests.setUp
    make_ui = fixtures.AIModelPreferencesTests.make_ui
    open_preferences = fixtures.AIModelPreferencesTests.open_preferences
    choose = staticmethod(fixtures.AIModelPreferencesTests.choose)

    def test_old_handlers_do_not_act_on_same_kind_entry_or_replaced_session(self):
        ui, _, browser, ai = self.open_preferences()
        engine = "bing" if browser.value == "baidu" else "baidu"
        refresh = ui._search_preferences_ai_refresh
        entry = ui._secondary_stack[-1]
        with patch.object(ui.store, "save_settings") as save, patch.object(ui, "_ai_model_options") as models:
            with patch.object(ui, "session", dict(ui.session)):
                refresh()
                self.choose(browser, engine)
                self.choose(ai, ai.value)
            ui._secondary_stack[-1] = dict(entry)
            try:
                refresh()
                self.choose(browser, engine)
                self.choose(ai, ai.value)
            finally:
                ui._secondary_stack[-1] = entry
            models.assert_not_called()
            save.assert_not_called()
            self.choose(browser, engine)
            save.assert_called_once_with()
