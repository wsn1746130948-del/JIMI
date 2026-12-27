# 测试阅读说明：本文件覆盖“好友群聊选择条磨砂背景完整性”的回归场景。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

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
    def test_selection_keeps_the_complete_frost_over_the_surrounding_page(self):
        source = SOURCE.read_text(encoding="utf-8")
        self.assertRegex(source, r"val frostedRail\s*=\s*rememberLayerBackdrop\(\)")
        surfaces = re.findall(
            r"\.drawBackdrop\(\s*backdrop\s*=\s*(\w+)(.*?)(?=\.drawBackdrop\(|\Z)",
            source,
            flags=re.S,
        )
        self.assertEqual(2, len(surfaces))
        rail_input, rail = surfaces[0]
        lens_input, lens = surfaces[1]
        self.assertEqual("backdrop", rail_input)
        self.assertIn("blur(16.dp.toPx())", rail)
        self.assertIn("Highlight.Default.copy", rail)
        self.assertIn("alpha = .18f", rail)
        # The capture must include the rail's reflection: drawBackdrop's export
        # records surface fill but skips its separate HighlightElement.
        self.assertIn("Box(Modifier.fillMaxSize().layerBackdrop(frostedRail).drawBackdrop(", source)
        self.assertNotIn("exportedBackdrop = frostedRail", rail)
        self.assertEqual("selectorBackdrop", lens_input)
        self.assertIn("val selectorBackdrop = rememberCombinedBackdrop(backdrop, frostedRail)", source)
        self.assertIn("lens(", lens)
        self.assertNotIn("blur(", lens, "Reuse the already frosted capture, not a second blur pass")

    def test_old_style_foreground_is_captured_before_the_optical_lens(self):
        source = SOURCE.read_text(encoding="utf-8")
        rail = source.index(".layerBackdrop(frostedRail)")
        lens = source.index(".drawBackdrop(backdrop = selectorBackdrop")
        labels = source.index("FlatContactLabels(pager, press")
        self.assertLess(rail, labels)
        self.assertLess(labels, lens)
        # The requested old optics include fixed-layout glyphs in the frosted
        # capture, allowing the moving glass to refract those glyphs as well.
        self.assertEqual(source.count("FlatContactLabels(pager, press"), 1)
        self.assertEqual(source.count(".layerBackdrop("), 1)

    def test_moving_lens_uses_backdrop_transform_compensation(self):
        source = SOURCE.read_text(encoding="utf-8")
        lens = source[source.index(".drawBackdrop(backdrop = selectorBackdrop"):]
        self.assertIn("layerBlock = {", lens)
        self.assertIn("translationX =", lens)
        self.assertIn("scaleX =", lens)
        self.assertIn("scaleX = (1f + .04f * stretch).coerceIn(.96f, 1.09f)", lens)
        self.assertIn("scaleY = (1f + .075f * verticalExpansion.value).coerceIn(.96f, 1.12f)", lens)
        self.assertIn("contactSelectorOffset(slot, progress(), stretch, ltr)", lens)
        self.assertNotIn(".graphicsLayer", source)

    def test_selector_keeps_058_refraction_and_the_complete_old_press_deformation(self):
        source = SOURCE.read_text(encoding="utf-8")
        lens = source[source.index(".drawBackdrop(backdrop = selectorBackdrop"):]
        self.assertIn("lens((8.dp + 2.dp * active).toPx(), (12.dp + 2.dp * active).toPx()", lens)
        self.assertIn("chromaticAberration = true", lens)
        self.assertIn("depthEffect = false", lens)
        self.assertIn("alpha = .45f", lens)
        self.assertIn("Color.White.copy(alpha = if (dark) .06f else .12f)", lens)
        self.assertIn("spring(dampingRatio = .6f, stiffness = 250f)", source)
        self.assertIn("spring(dampingRatio = .7f, stiffness = 250f)", source)
        self.assertNotIn("longPressTimeoutMillis", source)
        # Direct seeks can hold a fractional page while isScrollInProgress is
        # false; that handoff must not briefly turn off the interactive optics.
        self.assertRegex(source, r"val pageMoving by remember\(pager\)\s*\{\s*derivedStateOf\s*\{")
        self.assertIn("pager.isScrollInProgress || abs(pager.currentPageOffsetFraction) > .001f", source)
        self.assertIn("if (pressed || dragging || pageMoving) 1f else 0f", source)

    def test_header_does_not_paint_a_partial_white_blur_panel(self):
        source = SOURCE.with_name("ContactHeaderLayout.kt").read_text(encoding="utf-8")
        self.assertNotIn("ContactHeaderMaterial", source)
        self.assertNotIn("subcompose(\"material\")", source)
        self.assertNotIn("drawBackdrop", source)
        self.assertNotIn("blur(", source)
        self.assertNotIn("drawRect", source)
        self.assertIn("header(input)", source)
        self.assertIn(".layerBackdrop(list)", source)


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
