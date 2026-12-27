# 测试阅读说明：本文件覆盖“桌面图标别名和启动模板”的回归场景。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Render the actual pinned app shell without building or installing an APK."""
from pathlib import Path
import tempfile
import tomllib
import unittest
import re
from xml.etree import ElementTree as ET

from cookiecutter.main import cookiecutter


ROOT = Path(__file__).resolve().parents[1]
ANDROID = "{http://schemas.android.com/apk/res/android}"
TOOLS = "{http://schemas.android.com/tools}"


class LauncherTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
        cls.template = cls.config["tool"]["flet"]["template"]
        cls.source = ROOT / cls.template["url"]
        scratch = Path(ROOT.anchor) / "JIMI测试输出" / "launcher-template"
        scratch.mkdir(parents=True, exist_ok=True)
        cls.output = tempfile.TemporaryDirectory(prefix="render-", dir=scratch)
        cls.addClassCleanup(cls.output.cleanup)

    def render(self, name, *, options=None):
        settings = {
            "android_permissions": {"android.permission.INTERNET": True},
            "android_features": {},
            "android_meta_data": {},
            "android_providers": {},
            "android_gradle_properties": {"android.useAndroidX": "true"},
            "android_proguard_rules": [],
            "android_legacy_packaging": False,
            "android_excluded_abis": [],
            "android_signing": False,
            "target_arch": ["arm64-v8a"],
            "deep_linking": {"scheme": None, "host": None},
            "info_plist": {},
            "macos_entitlements": {},
            "config_platform": "android",
        }
        settings.update(options or {})
        return Path(cookiecutter(
            str(self.source),
            checkout=self.template["ref"],
            no_input=True,
            output_dir=self.output.name,
            extra_context={
                "out_dir": name,
                "project_name": "jimi",
                "project_name_slug": "jimi",
                "product_name": "JIMI",
                "bundle_id": "com.flet.jimi",
                "org_name": "com.flet",
                "python_module_name": "jimitalk_phone",
                "project_description": "JIMI launcher template regression",
                "flutter": {"dependencies": []},
                "boot_screen": {"name": "", "options_b64": "e30="},
                "options": settings,
                "pyproject": self.config,
            },
        ))

    def test_complete_shell_renders_from_local_path_with_cache_revision(self):
        shell = self.render("complete")
        for path in (
            "android/app/build.gradle.kts", "ios/Runner/Info.plist",
            "windows/runner/main.cpp", "macos/Runner/Info.plist",
            "linux/my_application.cc", "web/index.html", "lib/main.dart",
        ):
            with self.subTest(path=path):
                self.assertTrue((shell / path).is_file())
        pubspec = (shell / "pubspec.yaml").read_text("utf-8")
        self.assertIn("flet: 0.86.5", pubspec)
        generated = (shell / "lib/flet_generated.dart").read_text("utf-8")
        self.assertIn('pythonModuleName = "jimitalk_phone"', generated)

    def test_launcher_aliases_follow_target_and_have_one_default(self):
        shell = self.render("aliases")
        application = ET.parse(
            shell / "android/app/src/main/AndroidManifest.xml"
        ).getroot().find("application")
        activity = application.find("activity")
        self.assertEqual(activity.get(ANDROID + "name"), ".MainActivity")
        self.assertEqual(len(application.findall("activity")), 2)
        self.assertEqual(activity.get(ANDROID + "theme"), "@style/JimiLauncherTheme")
        self.assertFalse(activity.findall("intent-filter/action[@" + ANDROID +
                                        "name='android.intent.action.MAIN']"))
        aliases = application.findall("activity-alias")
        self.assertEqual(len(aliases), 2)
        for alias, expected_name, enabled, icon in zip(aliases,
                ("JimiClassicIcon", "JimiCatIcon"), ("true", "false"),
                ("@mipmap/ic_launcher", "@mipmap/jimi_cat_launcher")):
            with self.subTest(alias=expected_name):
                self.assertLess(list(application).index(activity),
                                list(application).index(alias))
                self.assertEqual(alias.get(ANDROID + "name"),
                                 "${applicationId}." + expected_name)
                self.assertEqual(alias.get(ANDROID + "targetActivity"),
                                 "com.jimi.updatenative.LauncherEntryActivity")
                self.assertEqual(alias.get(ANDROID + "enabled"), enabled)
                self.assertEqual(alias.get(ANDROID + "exported"), "true")
                self.assertEqual(alias.get(ANDROID + "label"), "JIMI")
                self.assertEqual(alias.get(ANDROID + "icon"), icon)
                filters = alias.findall("intent-filter")
                self.assertEqual(len(filters), 1)
                self.assertEqual(filters[0].find("action").get(ANDROID + "name"),
                                 "android.intent.action.MAIN")
                self.assertEqual({c.get(ANDROID + "name")
                                  for c in filters[0].findall("category")}, {
                    "android.intent.category.LAUNCHER",
                    "android.intent.category.LEANBACK_LAUNCHER",
                })

    def test_switchable_aliases_have_no_live_flutter_task_or_extra_splash(self):
        shell = self.render("stable-task")
        application = ET.parse(shell / "android/app/src/main/AndroidManifest.xml").getroot().find("application")
        main, entry = application.findall("activity")
        self.assertEqual(main.get(ANDROID + "name"), ".MainActivity")
        self.assertEqual(main.get(ANDROID + "taskAffinity"), "")
        self.assertEqual(entry.get(ANDROID + "name"), "com.jimi.updatenative.LauncherEntryActivity")
        self.assertEqual(entry.get(ANDROID + "taskAffinity"), "${applicationId}.launcher")
        self.assertEqual(entry.get(ANDROID + "exported"), "false")
        self.assertEqual(entry.get(ANDROID + "noHistory"), "true")
        self.assertEqual(entry.get(ANDROID + "excludeFromRecents"), "true")
        self.assertEqual(entry.get(ANDROID + "theme"), "@android:style/Theme.NoDisplay")
        self.assertEqual(entry.find("meta-data").get(ANDROID + "value"), "com.flet.jimi.MainActivity")
        for alias in application.findall("activity-alias"):
            self.assertLess(list(application).index(entry), list(application).index(alias))
        self.assertNotEqual(self.template["ref"], "jimi-icons-3")

    def test_deep_links_and_custom_manifest_configuration_survive(self):
        shell = self.render("configured", options={
            "deep_linking": {"scheme": "jimi", "host": "learn"},
            "android_permissions": {
                "android.permission.INTERNET": True,
                "android.permission.CAMERA": False,
            },
            "android_features": {"android.hardware.camera": False},
            "android_meta_data": {"jimi.test.flag": "value"},
        })
        root = ET.parse(shell / "android/app/src/main/AndroidManifest.xml").getroot()
        application = root.find("application")
        deep_link = application.find("activity/intent-filter/data")
        self.assertEqual(deep_link.get(ANDROID + "scheme"), "jimi")
        self.assertEqual(deep_link.get(ANDROID + "host"), "learn")
        permissions = {p.get(ANDROID + "name"): p for p in root.findall("uses-permission")}
        self.assertEqual(permissions["android.permission.CAMERA"].get(TOOLS + "node"),
                         "remove")
        self.assertEqual(root.find("uses-feature").get(ANDROID + "required"), "false")
        self.assertEqual(application.find("provider").get(ANDROID + "authorities"),
                         "${applicationId}.provider")
        metadata = {m.get(ANDROID + "name"): m.get(ANDROID + "value")
                    for m in application.findall("meta-data")}
        self.assertEqual(metadata["jimi.test.flag"], "value")
        self.assertEqual(metadata["flutterEmbedding"], "2")

    def test_chat_attachment_provider_does_not_merge_with_general_file_sharing(self):
        shell = self.render("attachment-provider")
        host = ET.parse(shell / "android/app/src/main/AndroidManifest.xml").getroot()
        native = ROOT / "extensions/jimi-update-native/src/flutter/jimi_update_native/android"
        plugin = ET.parse(native / "src/main/AndroidManifest.xml").getroot()
        general = host.find("application/provider")
        attachment = plugin.find("application/provider")
        # Manifest merger matches providers by android:name, not authority.
        # Distinct names must retain both URI contracts without tools:replace.
        self.assertNotEqual(general.get(ANDROID + "name"), attachment.get(ANDROID + "name"))
        self.assertEqual(general.get(ANDROID + "authorities"), "${applicationId}.provider")
        self.assertEqual(attachment.get(ANDROID + "authorities"), "${applicationId}.jimi.chatattachments")
        self.assertEqual(attachment.get(ANDROID + "exported"), "false")
        self.assertEqual(attachment.get(ANDROID + "grantUriPermissions"), "true")
        self.assertEqual(attachment.find("meta-data").get(ANDROID + "resource"), "@xml/chat_attachment_paths")
        self.assertIsNone(attachment.get(TOOLS + "replace"))
        source = native / "src/main/java" / (attachment.get(ANDROID + "name").replace(".", "/") + ".java")
        self.assertTrue(source.is_file(), "The separately named provider must be shipped in the extension")
        paths = ET.parse(native / "src/main/res/xml/chat_attachment_paths.xml").getroot()
        self.assertEqual([(p.tag, p.get("path")) for p in paths],
                         [("cache-path", "jimi_chat_attachments/")])

    def test_icon_generator_cannot_overwrite_alternate_alias(self):
        shell = self.render("icon-rewrite")
        manifest = (shell / "android/app/src/main/AndroidManifest.xml").read_text("utf-8")
        # flutter_launcher_icons 0.14.4 rewrites all literal android:icon values,
        # including aliases, not just application. Exercise that build step.
        rewritten = re.sub(r'android:icon="[^"]*"',
                           'android:icon="@mipmap/ic_launcher"', manifest)
        aliases = ET.fromstring(rewritten).find("application").findall("activity-alias")
        self.assertEqual([alias.get(ANDROID + "icon") for alias in aliases],
                         ["@mipmap/ic_launcher", "@mipmap/jimi_cat_launcher"])

    def test_launch_theme_uses_alias_icon_until_android_persists_selection(self):
        shell = self.render("splash-themes")
        resources = shell / "android/app/src/main/res"
        base = ET.parse(resources / "values/jimi_launch_themes.xml").getroot()
        theme = base.find("style[@name='JimiLauncherTheme']")
        self.assertEqual(theme.get("parent"), "@style/LaunchTheme")
        self.assertEqual({item.get("name"): item.text for item in theme}, {
            "android:windowBackground": "@color/jimi_launcher_background",
        })
        api31 = ET.parse(resources / "values-v31/jimi_launch_themes.xml").getroot()
        base31 = api31.find("style[@name='JimiLauncherTheme']")
        attrs = {item.get("name"): item.text for item in base31}
        self.assertEqual(attrs["android:windowSplashScreenAnimatedIcon"], "@null")
        for name, icon in (("JimiClassicSplashTheme", "@mipmap/ic_launcher"),
                           ("JimiCatSplashTheme", "@mipmap/jimi_cat_launcher")):
            with self.subTest(theme=name):
                selected = api31.find(f"style[@name='{name}']")
                self.assertEqual(selected.get("parent"), "@style/JimiLauncherTheme")
                self.assertEqual({item.get("name"): item.text for item in selected}, {
                    "android:windowSplashScreenAnimatedIcon": icon,
                })

    def test_launch_background_follows_system_brightness_without_classic_bitmap(self):
        shell = self.render("splash-colors")
        resources = shell / "android/app/src/main/res"
        for folder, expected in (("values", "#ffffff"), ("values-night", "#222222")):
            with self.subTest(folder=folder):
                root = ET.parse(resources / folder / "jimi_launch_themes.xml").getroot()
                self.assertEqual(root.find("color[@name='jimi_launcher_background']").text,
                                 expected)
                if folder == "values-night":
                    # A night-only style would outrank values-v31 and leak the
                    # generator's classic icon. Override the color, not style.
                    self.assertEqual(root.findall("style"), [])

    def test_generated_splash_rewrite_does_not_replace_jimi_launch_themes(self):
        shell = self.render("splash-generator")
        resources = shell / "android/app/src/main/res"
        # flutter_native_splash rewrites files named styles.xml. Our separate
        # files override the fixed generated icon without touching its timing.
        for folder in ("values", "values-night", "values-v31"):
            path = resources / folder / "jimi_launch_themes.xml"
            self.assertTrue(path.is_file())
            self.assertNotEqual(path.name, "styles.xml")
            self.assertNotIn("AnimationDuration", path.read_text("utf-8"))
        self.assertNotEqual(self.template["ref"], "jimi-icons-2")

    def test_android_phone_boot_shows_live_status_and_keeps_flet_error_fallback(self):
        shell = self.render("boot-overlay")
        source = (shell / "lib/main.dart").read_text("utf-8")
        screen = (shell / "lib/jimi_boot_screen.dart").read_text("utf-8")
        self.assertIn("defaultTargetPlatform == TargetPlatform.android", source)
        self.assertIn("pythonModuleName == 'jimitalk_phone'", source)
        self.assertIn("bootScreenName == 'flet'", source)
        self.assertIn("JimiBootScreen(status: widget.status, errorBuilder: fallback)", source)
        self.assertIn("=> resolveBootScreen(", source)
        self.assertIn("return fallback(context)", source)
        self.assertIn("Text('JIMI'", screen)
        self.assertIn("CircularProgressIndicator(", screen)
        self.assertIn("if (current.error != null) return errorBuilder(context)", screen)
        self.assertNotIn("Image.asset(", source + screen)


if __name__ == "__main__":
    unittest.main()
