# 测试阅读说明：本文件覆盖“经典主题图标皮肤的运行时加载”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline skin data validation and retained-control regression tests."""
from __future__ import annotations

import gc
import json
from pathlib import Path
import sys
import tempfile
import unittest
import weakref
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import flet as ft
from jimi_ui_skins import MAX_ART_BYTES, SkinRuntime


class SkinTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="skin-test-", dir="D:/JIMI测试输出")
        self.assets = Path(self.folder.name)
        (self.assets / "skins").mkdir()
        self.runtime = SkinRuntime(lambda relative: str(self.assets / relative))
        for version in ("legacy", "new", "millennium", "liquid"):
            self.write(version)

    def tearDown(self):
        self.folder.cleanup()

    def write(self, version="legacy", *, light=None, dark=None, **extra):
        config = dict(schema=1, style=version, light=light or {}, dark=dark or {}, **extra)
        (self.assets / "skins" / f"{version}.json").write_text(json.dumps(config), encoding="utf-8")

    def bind(self, surface=None, role="card", version="legacy", dark=False, **kwargs):
        surface = surface if surface is not None else ft.Container(bgcolor="#112233", border_radius=17)
        return self.runtime.bind(surface, role, version=version, dark=dark, **kwargs)

    def test_empty_four_skins_preserve_controls_handlers_and_motion(self):
        handler = lambda _: None
        for version in ("legacy", "new", "millennium", "liquid"):
            for role in ("card", "icon_button", "primary_button"):
                with self.subTest(version=version, role=role):
                    content = ft.Icon(ft.Icons.SEARCH, size=23)
                    animation = ft.Animation(330, ft.AnimationCurve.EASE_OUT_CUBIC)
                    border = ft.Border.all(0.7, "#224466")
                    surface = ft.Container(content=content, on_click=handler, width=111, height=42,
                        bgcolor="#112233", border_radius=17, border=border, animate_scale=animation)
                    self.assertIs(self.bind(surface, role, version, icon_key=ft.Icons.SEARCH), surface)
                    self.assertEqual(self.runtime.reload(version, False), [])
                    self.assertIs(surface.content, content)
                    self.assertIs(surface.on_click, handler)
                    self.assertIs(surface.animate_scale, animation)
                    self.assertIs(surface.border, border)
                    self.assertEqual((surface.width, surface.height, surface.border_radius), (111, 42, 17))

    def test_repository_defaults_are_valid_and_empty(self):
        runtime = SkinRuntime(lambda relative: str(ROOT / "assets" / relative))
        for version in ("legacy", "new", "millennium", "liquid"):
            self.assertEqual(runtime.reload(version, False), [])
            self.assertEqual(runtime.last_error, "")

    def test_reload_only_changes_matching_style_and_mode_in_place(self):
        first = self.bind()
        other = self.bind(version="new")
        self.write(light={"components": {"card": {"bgcolor": "#335577", "border_radius": 22}}},
                   dark={"components": {"card": {"bgcolor": "#AA335577"}}})
        self.assertEqual(self.runtime.reload("legacy", False), [first])
        self.assertEqual((first.bgcolor, first.border_radius), ("#335577", 22))
        self.assertEqual(other.bgcolor, "#112233")
        self.assertEqual(self.runtime.reload("legacy", True), [first])
        self.assertEqual((first.bgcolor, first.border_radius), ("#AA335577", 17))

    def test_missing_and_malformed_initial_config_are_safe(self):
        (self.assets / "skins/legacy.json").unlink()
        surface = self.bind()
        self.assertEqual(surface.bgcolor, "#112233")
        self.assertTrue(self.runtime.last_error)
        self.write(light={"components": {"card": {"bgcolor": "#345678"}}})
        self.runtime.reload("legacy", False)
        self.assertEqual(surface.bgcolor, "#345678")

    def test_cached_config_requires_explicit_reload(self):
        surface = self.bind()
        self.write(light={"components": {"card": {"bgcolor": "#345678"}}})
        self.runtime.reapply(surface)
        self.assertEqual(surface.bgcolor, "#112233")
        self.runtime.reload("legacy", False)
        self.assertEqual(surface.bgcolor, "#345678")

    def test_normalizer_reapply_and_override_removal_restore_latest_baseline(self):
        self.write(light={"components": {"card": {"bgcolor": "#345678"}}})
        surface = self.bind()
        surface.bgcolor, surface.border_radius = "#778899", 31
        self.runtime.reapply(surface)
        self.assertEqual((surface.bgcolor, surface.border_radius), ("#345678", 31))
        self.write()
        self.runtime.reload("legacy", False)
        self.assertEqual((surface.bgcolor, surface.border_radius), ("#778899", 31))

    def test_removal_does_not_clobber_a_later_business_change(self):
        self.write(light={"components": {"card": {"bgcolor": "#345678"}}})
        surface = self.bind()
        surface.bgcolor = "#AABBCC"
        self.write()
        self.runtime.reload("legacy", False)
        self.assertEqual(surface.bgcolor, "#AABBCC")

    def test_border_color_preserves_all_widths_and_restores_original(self):
        border = ft.Border(top=ft.BorderSide(0.7, "#112233"), bottom=ft.BorderSide(2, "#223344"))
        surface = ft.Container(border=border)
        self.write(light={"components": {"card": {"border_color": "#FFFFFF"}}})
        self.bind(surface)
        self.assertEqual((surface.border.top.width, surface.border.bottom.width), (0.7, 2))
        self.assertEqual(surface.border.top.color, "#FFFFFF")
        self.assertEqual(border.top.color, "#112233")
        self.write()
        self.runtime.reload("legacy", False)
        self.assertEqual(surface.border, border)

    def test_art_only_replaces_icon_leaf_and_restores_same_original(self):
        (self.assets / "skins/search.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="21" height="21"><path d="M0 0L1 1"/></svg>',
            encoding="utf-8")
        self.write(light={"icons": {"SEARCH": "skins/search.svg"}})
        original, handler = ft.Icon(ft.Icons.SEARCH, size=25), lambda _: None
        surface = ft.Container(content=original, on_click=handler, width=44, height=44)
        self.bind(surface, "icon_button", icon_key=ft.Icons.SEARCH)
        self.assertIsInstance(surface.content, ft.Image)
        self.assertEqual((surface.content.width, surface.content.height), (25, 25))
        self.assertTrue(surface.content.gapless_playback)
        self.assertTrue(surface.content.exclude_from_semantics)
        self.assertIs(surface.on_click, handler)
        image = surface.content
        self.runtime.reapply(surface)
        self.assertIs(surface.content, image)
        self.write()
        self.runtime.reload("legacy", False)
        self.assertIs(surface.content, original)

    def test_classic_icon_resource_keeps_layout_motion_and_dynamic_tint(self):
        art = self.assets / "skins/search.svg"
        art.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"><path d="M1 1L20 20"/></svg>')
        self.write(light={"icons": {"SEARCH": "skins/search.svg"}})
        animation = ft.Animation(330, ft.AnimationCurve.EASE_OUT_CUBIC)
        original = ft.Icon(ft.Icons.SEARCH, size=28, color="#123456", opacity=0.7,
                           scale=ft.Scale(0.9), animate_scale=animation,
                           semantics_label="联网搜索", tooltip="搜索")
        image = self.runtime.icon(original, version="legacy", dark=False)
        self.assertIsInstance(image, ft.Image)
        self.assertEqual((image.width, image.height), (28, 28))
        self.assertEqual(image.color, original.color)
        self.assertEqual(image.color_blend_mode, ft.BlendMode.SRC_IN)
        self.assertIs(image.animate_scale, animation)
        self.assertIs(image.scale, original.scale)
        self.assertEqual(image.opacity, original.opacity)
        self.assertEqual(image.semantics_label, original.semantics_label)
        self.assertEqual(image.tooltip, original.tooltip)
        self.assertIs(image.error_content, original)
        with patch.object(self.runtime, "_read", side_effect=AssertionError("animation must not read disk")):
            image.color = "#FFFFFF"
            image.scale = ft.Scale(1.02)
            image.opacity = 1
            self.runtime.icon(ft.Icon(ft.Icons.SEARCH, color="#ABCDEF"), version="legacy", dark=False)
        self.assertEqual(image.color, "#FFFFFF")

    def test_standalone_icons_only_apply_to_classic_and_preserve_inherited_tab_color(self):
        art = self.assets / "skins/search.svg"
        art.write_text('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L1 1"/></svg>')
        for version in ("legacy", "new", "millennium", "liquid"):
            self.write(version, light={"icons": {"SEARCH": "skins/search.svg"}})
            original = ft.Icon(ft.Icons.SEARCH, size=18, color="#123456")
            result = self.runtime.icon(original, version=version, dark=False)
            if version == "legacy":
                self.assertIsInstance(result, ft.Image)
            else:
                self.assertIs(result, original)
        inherited = ft.Icon(ft.Icons.SEARCH, size=18)
        self.assertIs(self.runtime.icon(inherited, version="legacy", dark=False), inherited)
        unmapped = ft.Icon(ft.Icons.CHECK, size=21, color="#123456")
        self.assertIs(self.runtime.icon(unmapped, version="legacy", dark=False), unmapped)

    def test_icon_resource_removal_restores_next_page_and_does_not_break_retained_references(self):
        art = self.assets / "skins/search.svg"
        art.write_text('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L1 1"/></svg>')
        self.write(light={"icons": {"SEARCH": "skins/search.svg"}})
        original = ft.Icon(ft.Icons.SEARCH, size=24, color="#445566")
        image = self.runtime.icon(original, version="legacy", dark=False)
        self.write()
        self.runtime.reload("legacy", False)
        self.assertEqual(image.src, str(art.resolve()))
        self.assertIs(self.runtime.icon(original, version="legacy", dark=False), original)
        # A bad later asset cannot erase the last valid icon mapping.
        self.write(light={"icons": {"SEARCH": "skins/missing.svg"}})
        self.runtime.reload("legacy", False)
        self.assertTrue(self.runtime.last_error)
        self.assertIs(self.runtime.icon(original, version="legacy", dark=False), original)

    def test_unknown_fields_bad_values_and_external_paths_reject_entire_reload(self):
        surface = self.bind()
        cases = [
            {"components": {"card": {"height": 100}}},
            {"components": {"card": {"on_click": "do_something()"}}},
            {"components": {"card": {"animate_scale": 42}}},
            {"components": {"card": {"bgcolor": "red"}}},
            {"components": {"card": {"border_radius": True}}},
            {"components": {"card": {"border_radius": float("inf")}}},
            {"components": {"card": {"border_radius": -1}}},
            {"components": {"other_role": {}}},
            {"icons": {"UNKNOWN_JIMI_ICON": "skins/search.svg"}},
            *({"icons": {"SEARCH": path}} for path in (
                "skins/../private.svg", "https://example.invalid/a.svg", "C:/secret.svg",
                "skins//image.svg", "skins/a.py", "skins/a%2fb.svg", "skins/a\\b.svg")),
        ]
        for light in cases:
            with self.subTest(light=light):
                self.write(light=light)
                self.assertEqual(self.runtime.reload("legacy", False), [])
                self.assertTrue(self.runtime.last_error)
                self.assertEqual(surface.bgcolor, "#112233")

    def test_same_art_filename_reload_bypasses_old_image_cache(self):
        artwork = self.assets / "skins/search.svg"
        artwork.write_text('<svg width="21" height="21"/>', encoding="utf-8")
        self.write(light={"icons": {"SEARCH": "skins/search.svg"}})
        surface = self.bind(ft.Container(content=ft.Icon(ft.Icons.SEARCH)),
                            "icon_button", icon_key=ft.Icons.SEARCH)
        original_image = surface.content
        artwork.write_text('<svg width="23" height="23"/>', encoding="utf-8")
        self.assertEqual(self.runtime.reload("legacy", False), [surface])
        self.assertIsNot(surface.content, original_image)
        self.assertEqual(surface.content.src, artwork.read_bytes())
        fresh_image = surface.content
        self.runtime.reapply(surface)
        self.assertIs(surface.content, fresh_image)

    def test_duplicate_keys_oversized_config_and_style_mismatch(self):
        surface = self.bind()
        for raw in ('{"schema":1,"schema":1,"style":"legacy"}', " " * 65537,
                    '{"schema":1,"style":"liquid"}'):
            (self.assets / "skins/legacy.json").write_text(raw, encoding="utf-8")
            self.assertEqual(self.runtime.reload("legacy", False), [])
            self.assertTrue(self.runtime.last_error)
            self.assertEqual(surface.bgcolor, "#112233")

    def test_unsafe_svg_missing_asset_and_large_asset_retain_last_valid_config(self):
        self.write(light={"components": {"card": {"bgcolor": "#445566"}}})
        surface = self.bind()
        self.write(light={"components": {"card": {"bgcolor": "#FFFFFF"}},
                          "icons": {"SEARCH": "skins/search.svg"}})
        for payload in (None, b"x" * (MAX_ART_BYTES + 1),
                b'<svg><image href="https://example.invalid/p.png"/></svg>',
                b'<!DOCTYPE svg><svg/>', b'<svg><script>bad()</script></svg>',
                b'<svg><path fill="url(https://example.invalid/p.svg)"/></svg>'):
            path = self.assets / "skins/search.svg"
            if payload is not None:
                path.write_bytes(payload)
            self.assertEqual(self.runtime.reload("legacy", False), [])
            self.assertEqual(surface.bgcolor, "#445566")
            surface.bgcolor = "#AABBCC"
            self.runtime.reapply(surface)
            self.assertEqual(surface.bgcolor, "#445566")

    def test_closed_page_trees_and_original_art_are_not_retained(self):
        (self.assets / "skins/search.svg").write_text('<svg/>', encoding="utf-8")
        self.write(light={"icons": {"SEARCH": "skins/search.svg"}})
        original = ft.Icon(ft.Icons.SEARCH)
        surface = self.bind(ft.Container(content=original), "icon_button", icon_key=ft.Icons.SEARCH)
        root_ref, original_ref = weakref.ref(surface), weakref.ref(original)
        del surface, original
        gc.collect()
        self.assertIsNone(root_ref())
        self.assertIsNone(original_ref())
        self.assertEqual(len(self.runtime._surfaces), 0)

    def test_failed_commit_rolls_back_every_surface_and_keeps_old_config(self):
        class RejectColor(ft.Container):
            def __setattr__(self, name, value):
                if name == "bgcolor" and value == "#BADBAD":
                    raise RuntimeError("Simulated property rejection")
                super().__setattr__(name, value)
        first = self.bind()
        second = self.bind(RejectColor(bgcolor="#112233"), "primary_button")
        self.write(light={"components": {"card": {"bgcolor": "#FFFFFF"},
                                         "primary_button": {"bgcolor": "#BADBAD"}}})
        self.assertEqual(self.runtime.reload("legacy", False), [])
        self.assertEqual(first.bgcolor, "#112233")
        self.assertEqual(second.bgcolor, "#112233")
        self.runtime.reapply(first)
        self.assertEqual(first.bgcolor, "#112233")


if __name__ == "__main__":
    unittest.main()
