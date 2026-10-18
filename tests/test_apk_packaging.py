import contextlib
import io
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock
import zipfile

import build_apk


def browser_manifest(*, include=True, enabled=None, application_enabled=None,
                     exported=False, theme=0x7F010001, parent="application",
                     component="activity", relative=False):
    """Small compiled AXML fixture with real typed values/resource identities."""
    strings = ["manifest", "application", "activity", "activity-alias", "queries",
               "name", "enabled", "exported", "theme", "package", "android",
               "http://schemas.android.com/apk/res/android", "com.jimi.liquidglass",
               ".NativeBrowserActivity", "com.jimi.liquidglass.NativeBrowserActivity"]
    indexes = {value: index for index, value in enumerate(strings)}
    absent = 0xFFFFFFFF

    def chunk(kind, payload, header=8):
        return struct.pack("<HHI", kind, header, 8 + len(payload)) + payload

    encoded, offsets = b"", []
    for value in strings:
        offsets.append(len(encoded))
        text = value.encode("utf-16-le")
        encoded += struct.pack("<H", len(text) // 2) + text + b"\0\0"
    encoded += b"\0" * (-len(encoded) % 4)
    pool = chunk(1, struct.pack("<5I", len(strings), 0, 0, 28 + len(strings) * 4, 0)
                 + struct.pack(f"<{len(offsets)}I", *offsets) + encoded, 28)
    resources = [0] * len(strings)
    for name, identity in {"name": 0x01010003, "enabled": 0x0101000E,
                           "exported": 0x01010010, "theme": 0x01010000}.items():
        resources[indexes[name]] = identity
    resource_map = chunk(0x180, struct.pack(f"<{len(resources)}I", *resources))
    uri = indexes["http://schemas.android.com/apk/res/android"]

    def attr(name, kind, value, namespace=uri):
        typed = indexes[value] if kind == 3 else value
        raw = typed if kind == 3 else absent
        return struct.pack("<IIIHBBI", namespace, indexes[name], raw, 8, 0, kind, typed)

    def start(name, attrs=()):
        return chunk(0x102, struct.pack("<II", 1, absent)
                     + struct.pack("<II6H", absent, indexes[name], 20, 20, len(attrs), 0, 0, 0)
                     + b"".join(attrs), 16)

    def end(name):
        return chunk(0x103, struct.pack("<4I", 1, absent, absent, indexes[name]), 16)

    namespace = struct.pack("<4I", 1, absent, indexes["android"], uri)
    nodes = [chunk(0x100, namespace, 16),
             start("manifest", [attr("package", 3, "com.jimi.liquidglass", absent)])]
    parent_attrs = [] if application_enabled is None else [attr("enabled", 0x12, int(application_enabled))]
    nodes.append(start(parent, parent_attrs))
    if include:
        attrs = [attr("name", 3, ".NativeBrowserActivity" if relative
                      else "com.jimi.liquidglass.NativeBrowserActivity")]
        if enabled is not None:
            attrs.append(attr("enabled", 0x12, int(enabled)))
        if exported is not None:
            attrs.append(attr("exported", 0x12, int(exported)))
        if theme is not None:
            attrs.append(attr("theme", 1, theme))
        nodes.extend([start(component, attrs), end(component)])
    nodes.extend([end(parent), end("manifest"), chunk(0x101, namespace, 16)])
    return chunk(3, pool + resource_map + b"".join(nodes))


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in build_apk.REQUIRED_APP_FILES:
            (self.root / name).write_text("test", encoding="utf-8")
        (self.root / "pyproject.toml").write_text(
            '[tool.flet.app]\nexclude = [".git", "tests"]\n', encoding="utf-8"
        )
        (self.root / "assets").mkdir()

    def test_expands_patterns_and_keeps_plugin_sources_out_of_app_zip(self):
        for name in ("extensions", "previews"):
            (self.root / name).mkdir()
        for name in ("jimitalk(refresh).before-test.py", "signing.pem", "serve plus.spec", ".env.local"):
            (self.root / name).touch()
        excluded = build_apk.packaging_exclusions(self.root)
        for name in ("extensions", "previews", "signing.pem", ".env.local", "serve plus.spec",
                     "jimitalk(refresh).before-test.py", ".git", "tests"):
            self.assertIn(name, excluded)
        self.assertNotIn("jimi_update_trust.json", excluded)
        self.assertFalse(any("*" in name for name in excluded))
        self.assertFalse(set(build_apk.REQUIRED_APP_FILES) & set(excluded))

    def test_rejects_missing_hot_update_core_before_build(self):
        (self.root / "jimi_update_protocol.py").unlink()
        with self.assertRaisesRegex(ValueError, "jimi_update_protocol.py"):
            build_apk.packaging_exclusions(self.root)

    def test_check_only_does_not_start_a_build(self):
        with mock.patch.object(build_apk, "ROOT", self.root), \
             mock.patch.object(build_apk.subprocess, "run") as run, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build_apk.main(["--check-only"]), 0)
            run.assert_not_called()

    def test_command_preserves_saved_build_flags_and_exact_exclusions(self):
        command = build_apk.build_command("0.5.7", 23, ["extensions", "previews", "serve plus.spec"])
        self.assertIn("--no-rich-output", command)
        self.assertIn("--skip-flutter-doctor", command)
        self.assertIn("-v", command)
        self.assertEqual(command[command.index("--build-number") + 1], "23")
        self.assertEqual(command[command.index("--exclude") + 1:],
                         ["extensions", "previews", "serve plus.spec"])

    def test_post_build_validation_explains_leaked_cache(self):
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as app:
            app.writestr("extensions/plugin/build/test_cache/cache.dill", b"cache")
        # A tiny zip fixture, not an Android APK/build artifact.
        archive = self.root / "package-fixture.zip"
        with zipfile.ZipFile(archive, "w") as outer:
            outer.writestr("assets/app.zip", inner.getvalue())
        with self.assertRaisesRegex(ValueError, "Build/source directory leaked"):
            build_apk.verify_apk(archive)

    def test_compiled_native_browser_registration_is_accepted(self):
        for options in ({}, {"enabled": True}, {"relative": True}):
            with self.subTest(options=options):
                build_apk.verify_native_browser_manifest(browser_manifest(**options))

    def test_class_name_without_launchable_activity_does_not_pass(self):
        for options in ({"include": False}, {"parent": "queries"},
                        {"component": "activity-alias"}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "declaration"):
                build_apk.verify_native_browser_manifest(browser_manifest(**options))

    def test_disabled_exported_or_unthemed_browser_is_rejected(self):
        for options in ({"enabled": False}, {"application_enabled": False},
                        {"exported": True}, {"exported": None},
                        {"theme": None}, {"theme": 0}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "enabled, non-exported"):
                build_apk.verify_native_browser_manifest(browser_manifest(**options))

    def test_invalid_manifest_cannot_masquerade_as_canonical_axml(self):
        for data in (b"<manifest/>", browser_manifest()[:-4], b"JIMI-AXML-SEMANTICS-1\0[]"):
            with self.subTest(data=data[:30]), self.assertRaisesRegex(ValueError, "invalid compiled"):
                build_apk.verify_native_browser_manifest(data)

    def test_post_build_checks_final_manifest_before_passing_inventory(self):
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as app:
            for name in build_apk.REQUIRED_APP_FILES:
                app.writestr(name, b"test")
        archive = self.root / "manifest-fixture.zip"
        for include in (False, True):
            with zipfile.ZipFile(archive, "w") as outer:
                outer.writestr("assets/app.zip", inner.getvalue())
                outer.writestr("AndroidManifest.xml", browser_manifest(include=include))
            with mock.patch.object(build_apk, "apk_inventory", return_value={"files": {"main.py": {}}}) as inventory:
                if include:
                    self.assertTrue(build_apk.verify_apk(archive)["files"])
                    inventory.assert_called_once_with(archive)
                else:
                    with self.assertRaisesRegex(ValueError, "NativeBrowserActivity"):
                        build_apk.verify_apk(archive)
                    inventory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
