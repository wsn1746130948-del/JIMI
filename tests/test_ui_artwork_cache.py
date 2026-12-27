"""Immutable artwork reuse must preserve the existing bytes and independent controls."""
import hashlib
import json
import unittest

import flet as ft
import jimi_modern_ui as modern
import jimi_millennium_ui as millennium


class ArtworkCacheTests(unittest.TestCase):
    def tearDown(self):
        modern._line_icon_source.cache_clear()
        millennium._glossy_icon_source.cache_clear()

    def test_all_existing_icon_and_palette_bytes_match_pre_cache_baseline(self):
        colors = ["#FFFFFF", "#4B6D87", "#769DBC", "#CE443A", "#3979D4", None]
        # Captured from all original source outputs before extracting the cache.
        cases = [(modern.line_icon, modern._ICON_PATHS,
                  "06c811f09cb1a76a41495c3497c1d30206d54acdf67d1426d80210089c0a1a14"),
                 (millennium.glossy_icon, millennium._ICON_SHAPES,
                  "c7da139e6dc8abb4ec45527d14b9e6e0c3fc52e2a79625420c2790c75d5d98dd")]
        for render, shapes, expected in cases:
            with self.subTest(render=render.__name__):
                rows = [(name, color, render(name, color=color).src) for name in sorted(shapes) for color in colors]
                raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), expected)

    def test_same_art_reuses_only_source_and_keeps_size_and_control_independent(self):
        for render in (modern.line_icon, millennium.glossy_icon):
            with self.subTest(render=render.__name__):
                one, two = render("search", 22, "#FFFFFF"), render("search", 38, "#FFFFFF")
                self.assertIsNot(one, two)
                self.assertIs(one.src, two.src)
                self.assertEqual((one.width, two.width), (22, 38))
                self.assertTrue(one.exclude_from_semantics)
                self.assertTrue(one.gapless_playback)
                original_opacity = two.opacity
                one.opacity = .4
                self.assertEqual(two.opacity, original_opacity)
                self.assertNotEqual(one.src, render("search", 22, "#CE443A").src)
                self.assertIs(one.src, render("search", 22, "#FFFFFF").src)

    def test_bounded_cache_does_not_grow_with_arbitrary_theme_colors(self):
        for color in range(400):
            modern.line_icon("search", color=f"#{color:06X}")
            millennium.glossy_icon("search", color=f"#{color:06X}")
        self.assertEqual(modern._line_icon_source.cache_info().currsize, 128)
        self.assertLessEqual(millennium._glossy_icon_source.cache_info().currsize, 128)

    def test_unknown_native_icons_keep_original_fallback(self):
        for render in (modern.line_icon, millennium.glossy_icon):
            result = render(ft.Icons.ACCESSIBILITY_NEW_ROUNDED, 27, "#234567")
            self.assertIsInstance(result, ft.Icon)
            self.assertEqual(result.size, 27)
            self.assertEqual(result.color, "#234567")


if __name__ == "__main__":
    unittest.main()
