"""Layering contracts for the top contact selector's two optical surfaces.

GPU refraction cannot be pixel-validated by the JVM's software renderer. Keep
its capture graph explicit here, alongside native layout/lifecycle tests, so a
future optics change cannot make the lens bypass the frosted rail again.
"""
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / (
    "extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/"
    "src/androidMain/kotlin/com/jimi/liquidglass/FlatContactTabs.kt"
)


class ContactFrostIntegrityTests(unittest.TestCase):
    def test_selection_refracts_the_exported_frost_not_the_unfiltered_list(self):
        source = SOURCE.read_text(encoding="utf-8")
        self.assertRegex(source, r"val frostedRail\s*=\s*rememberLayerBackdrop\(\)")
        surfaces = re.findall(
            r"\.drawBackdrop\(\s*backdrop\s*=\s*(\w+)(.*?)(?=\.drawBackdrop\(|// Foreground)",
            source,
            flags=re.S,
        )
        self.assertEqual(2, len(surfaces))
        rail_input, rail = surfaces[0]
        lens_input, lens = surfaces[1]
        self.assertEqual("backdrop", rail_input)
        self.assertIn("blur(16.dp.toPx())", rail)
        self.assertIn("exportedBackdrop = frostedRail", rail)
        self.assertEqual("frostedRail", lens_input)
        self.assertIn("lens(", lens)
        self.assertNotIn("blur(", lens, "Reuse the already frosted capture, not a second blur pass")

    def test_fixed_labels_are_not_part_of_the_lens_capture(self):
        source = SOURCE.read_text(encoding="utf-8")
        rail = source.index("exportedBackdrop = frostedRail")
        lens = source.index(".drawBackdrop(backdrop = frostedRail")
        labels = source.index("FlatContactLabels(pager, press")
        self.assertLess(rail, lens)
        self.assertLess(lens, labels)
        # Exporting the complete selector would also capture its labels and
        # duplicate/magnify them as the selected optical shell moves.
        self.assertNotIn(".layerBackdrop(", source)


class ContactStatusRowTests(unittest.TestCase):
    def test_all_styles_keep_sync_status_in_header_not_a_separate_row(self):
        import test_liquid_contacts as fixtures
        from test_ui_versions import ft
        case = fixtures.LiquidContactsTests()
        case.setUp()
        try:
            for style in ("legacy", "new", "millennium", "liquid"):
                ui = case.make_ui(style)
                view = ui._primary_panes["chat"].content.content
                header = view.content.controls[0]
                self.assertEqual(len(view.content.controls), 2)
                self.assertIsInstance(header.content, ft.Row)
                self.assertIn(ui._contacts_status, header.content.controls)
                self.assertEqual(ui._contacts_status.controls[1].max_lines, 2)
                self.assertEqual(ui._contacts_status.height, 44)
                self.assertIs(view.content.controls[-1], ui.contacts_tabs)
        finally:
            case.doCleanups()


if __name__ == "__main__":
    unittest.main()
