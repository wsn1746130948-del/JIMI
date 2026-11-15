# 测试阅读说明：本文件覆盖“原生Compose组件打包配置”的回归场景。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Guard the Flutter 3.44 entry-script/KMP boundary; no SDK or network needed."""
from pathlib import Path
import re
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "extensions/jimi-liquid-glass"
ANDROID = EXTENSION / "src/flutter/jimi_liquid_glass/android"

# FlutterPluginUtils.detectApplyingKotlinGradlePlugin reads only buildFile.
# Its Groovy AGP recognizer accepts imperative and plugins{} declarations.
AGP_DECLARATION = re.compile(
    r"^[ \t]*apply[ \t]+plugin[ \t]*:[ \t]*(['\"])com\.android\.(?:library|application)\1"
    r"|^[ \t]*plugins[ \t]*\{[^{}]*?(?<=[\n{])[ \t]*(?:id|alias)"
    r"(?:[ \t]*\(\s*|[ \t]+)(['\"]com\.android\.(?:library|application)['\"]"
    r"|libs\.plugins\.android\.(?:library|application))(?:\s*\))?(?=[ \t]*(\n|$|\}))",
    re.MULTILINE,
)


class ComposeGradleConfigurationTests(unittest.TestCase):
    def test_entry_does_not_trigger_flutter_android_kotlin_injection(self):
        entry = (ANDROID / "build.gradle").read_text(encoding="utf-8")
        self.assertIsNone(AGP_DECLARATION.search(entry))
        self.assertIn('apply from: "compose-android.gradle"', entry)
        self.assertNotIn('apply plugin: "org.jetbrains.kotlin.android"', entry)
        self.assertNotIn('apply plugin: "kotlin-android"', entry)

    def test_guard_detects_the_previous_inline_failure_and_plugins_dsl(self):
        previous = '''apply plugin: "com.android.library"
apply plugin: "org.jetbrains.kotlin.multiplatform"
'''
        self.assertIsNotNone(AGP_DECLARATION.search(previous))
        self.assertIsNotNone(AGP_DECLARATION.search('plugins {\n    id "com.android.library"\n}'))

    def test_applied_script_keeps_original_source_sets_and_only_one_kotlin_plugin(self):
        script = (ANDROID / "compose-android.gradle").read_text(encoding="utf-8")
        self.assertIsNotNone(AGP_DECLARATION.search(script))
        self.assertEqual(script.count('apply plugin: "org.jetbrains.kotlin.multiplatform"'), 1)
        self.assertIn('apply plugin: "org.jetbrains.kotlin.plugin.compose"', script)
        self.assertNotIn('apply plugin: "org.jetbrains.kotlin.android"', script)
        self.assertNotIn('apply plugin: "kotlin-android"', script)
        for path in ("upstream/backdrop/src/commonMain/kotlin",
                     "upstream/app/src/commonMain/kotlin",
                     "upstream/backdrop/src/androidMain/kotlin"):
            self.assertIn(path, script)
            self.assertTrue((ANDROID / path).is_dir())
        self.assertIn("compileSdk = flutter.compileSdkVersion", script)
        self.assertIn("androidTarget()", script)

    def test_wheel_includes_both_build_scripts(self):
        config = tomllib.loads((EXTENSION / "pyproject.toml").read_text(encoding="utf-8"))
        includes = config["tool"]["setuptools"]["package-data"]["flutter.jimi_liquid_glass"]
        for name in ("build.gradle", "compose-android.gradle"):
            self.assertIn(f"android/{name}", includes)
            self.assertTrue((ANDROID / name).is_file())


if __name__ == "__main__":
    unittest.main()
