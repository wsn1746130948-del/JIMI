# 测试阅读说明：本文件覆盖“Android打包源文件筛选与参数”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import contextlib
import io
from pathlib import Path
import struct
import tempfile
import tomllib
import unittest
from unittest import mock
import zipfile

import build_apk


def browser_manifest(*, include=True, enabled=None, application_enabled=None,
                     exported=False, theme=0x7F010001, parent="application",
                     component="activity", relative=False, package="com.jimi.liquidglass"):
    """Small compiled AXML fixture with real typed values/resource identities."""
    strings = ["manifest", "application", "activity", "activity-alias", "queries",
               "name", "enabled", "exported", "theme", "package", "android",
               "http://schemas.android.com/apk/res/android", package,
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
             start("manifest", [attr("package", 3, package, absent)])]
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
        (self.root / "assets").mkdir()
        for name in build_apk.REQUIRED_APP_FILES:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text("test", encoding="utf-8")
        (self.root / "pyproject.toml").write_text(
            '[tool.flet.app]\nexclude = [".git", "tests", "windows_module_*.py"]\n', encoding="utf-8"
        )
        # 模型本体不进仓库；夹具只验证“打包前必须存在”，内容不参与此处检查。
        for name in build_apk.VOICE_MODEL_FILES:
            model = self.root / build_apk.VOICE_MODEL_DIR / name
            model.parent.mkdir(parents=True, exist_ok=True)
            model.write_text("model-fixture", encoding="utf-8")

    def test_missing_voice_model_stops_packaging_unless_explicitly_allowed(self):
        self.assertEqual(build_apk.missing_voice_model(self.root), [])
        for name in build_apk.VOICE_MODEL_FILES:
            (self.root / build_apk.VOICE_MODEL_DIR / name).unlink()
        self.assertEqual(build_apk.missing_voice_model(self.root), list(build_apk.VOICE_MODEL_FILES))
        with mock.patch.object(build_apk, "ROOT", self.root):
            self.assertEqual(build_apk.main(["--check-only"]), 1)
            self.assertEqual(build_apk.main(["--check-only", "--allow-missing-voice-model"]), 0)

    def test_expands_patterns_and_keeps_plugin_sources_out_of_app_zip(self):
        for name in ("extensions", "previews", "wired"):
            (self.root / name).mkdir(exist_ok=True)
        for name in ("jimitalk(refresh).before-test.py", "signing.pem", "serve plus.spec", ".env.local",
                     "windows_module_demo.py"):
            (self.root / name).touch()
        excluded = build_apk.packaging_exclusions(self.root)
        for name in ("extensions", "previews", "wired", "signing.pem", ".env.local", "serve plus.spec", "windows_module_demo.py",
                     "jimitalk(refresh).before-test.py", ".git", "tests", "jimi_server_runtime.py", "logs"):
            self.assertIn(name, excluded)
        self.assertNotIn("jimi_update_trust.json", excluded)
        self.assertFalse(any("*" in name for name in excluded))
        self.assertFalse(set(build_apk.REQUIRED_APP_FILES) & set(excluded))

    def test_page_and_timeline_dependencies_are_checked_even_before_navigation(self):
        expected = {"jimi_secondary_page.py", "jimi_chat_open.py",
                    "jimi_personalization_page.py", "jimi_search_preferences_page.py",
                    "jimi_feed_timeline.py", "jimi_feed_timeline_ui.py", "jimi_personalization_apps.py"}
        self.assertFalse(expected.difference(build_apk.REQUIRED_APP_FILES))
        (self.root / "jimi_feed_timeline_ui.py").unlink()
        with self.assertRaisesRegex(ValueError, "jimi_feed_timeline_ui.py"):
            build_apk.packaging_exclusions(self.root)

    def test_rejects_missing_hot_update_core_before_build(self):
        (self.root / "jimi_update_protocol.py").unlink()
        with self.assertRaisesRegex(ValueError, "jimi_update_protocol.py"):
            build_apk.packaging_exclusions(self.root)

    def test_android_template_disables_only_cross_drive_kotlin_incremental_cache(self):
        from jinja2 import Environment, StrictUndefined
        project = Path(__file__).resolve().parents[1]
        config = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
        properties = config["tool"]["flet"]["android"]["gradle_properties"]
        template = project / "build_templates/flet-0.86.5/template/{{cookiecutter.out_dir}}/android/gradle.properties"
        rendered = Environment(undefined=StrictUndefined).from_string(template.read_text("utf-8")).render(
            cookiecutter={"options": {"android_gradle_properties": properties}})
        lines = [line.strip() for line in rendered.splitlines() if line.strip() and not line.startswith("#")]
        self.assertIn("kotlin.incremental=false", lines)
        self.assertNotIn("org.gradle.caching=false", lines)
        self.assertNotIn("org.gradle.daemon=false", lines)

    def test_duplicate_launcher_originals_stay_out_of_phone_assets(self):
        originals = "assets/app_icons"
        self.assertIn(originals, build_apk.packaging_exclusions(self.root))
        project = Path(__file__).resolve().parents[1]
        config = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["flet"]
        self.assertIn(originals, config["app"]["exclude"])
        self.assertIn(originals, config["cleanup"]["app_files"])
        # Preserve the user's source art and the resources used by launcher/splash.
        self.assertEqual((project / originals / "cat.png").read_bytes(),
            (project / "extensions/jimi-update-native/src/flutter/jimi_update_native/android/src/main/res/drawable-nodpi/jimi_cat_launcher_art.png").read_bytes())
        self.assertEqual((project / originals / "classic.png").read_bytes(),
            (project / "build_templates/flet-0.86.5/template/{{cookiecutter.out_dir}}/images/icon.png").read_bytes())

    def test_post_build_validation_rejects_duplicate_launcher_asset(self):
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as app:
            app.writestr("assets/app_icons/cat.png", b"duplicate-fixture")
        archive = self.root / "duplicate-asset-fixture.zip"
        with zipfile.ZipFile(archive, "w") as outer:
            outer.writestr("assets/app.zip", inner.getvalue())
        with self.assertRaisesRegex(ValueError, "Duplicate launcher source"):
            build_apk.verify_apk(archive)

    def test_remote_administration_and_its_secret_stay_out_of_mobile_packages(self):
        # The wrapper and direct Flet builds use different exclusion stages.
        # Protect both, including commands that override app.exclude.
        remote_files = {"jimi_remote_admin.py", "jimi_remote_actions.py", "jimi_remote_accounts.py", "jimi_remote_transport.py", "jimi_remote_control.py", "build_remote_control.py",
                        "remote_admin_settings.json", "remote_admin_accounts.sqlite3"}
        for name in remote_files:
            (self.root / name).write_text("fixture", encoding="utf-8")
        self.assertTrue(remote_files <= set(build_apk.packaging_exclusions(self.root)))
        project = Path(__file__).resolve().parents[1] / "pyproject.toml"
        config = tomllib.loads(project.read_text(encoding="utf-8"))["tool"]["flet"]
        self.assertTrue(remote_files <= set(config["app"]["exclude"]))
        self.assertTrue(remote_files <= set(config["cleanup"]["app_files"]))

    def test_background_inbox_server_and_private_journal_stay_out_of_mobile_packages(self):
        config = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
        private = {"jimi_background_inbox.py", "background_messages.sqlite3",
                   "background_messages.sqlite3-wal", "background_messages.sqlite3-shm",
                   "background_messages.sqlite3-journal"}
        self.assertTrue(private <= set(config["tool"]["flet"]["app"]["exclude"]))
        self.assertTrue(private <= set(build_apk.packaging_exclusions(self.root)))
        cleanup = config["tool"]["flet"]["cleanup"]["app_files"]
        self.assertIn("jimi_background_inbox.py", cleanup)
        self.assertIn("background_messages.sqlite3-*", cleanup)

    def test_appeal_screen_ships_without_server_review_data(self):
        config = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text("utf-8"))
        backup = "bans_db.json.history-backup-123.json"
        (self.root / backup).touch()
        exclusions = set(build_apk.packaging_exclusions(self.root))
        private = {"jimi_ban_appeals_server.py", "bans_db.json"}
        self.assertTrue(private | {backup} <= exclusions)
        self.assertTrue(private <= set(config["tool"]["flet"]["app"]["exclude"]))
        self.assertIn("bans_db.json.history-backup-*.json", config["tool"]["flet"]["cleanup"]["app_files"])
        self.assertIn("jimi_ban_appeals_ui.py", build_apk.REQUIRED_APP_FILES)
        self.assertNotIn("jimi_ban_appeals_ui.py", exclusions)

        app_zip = io.BytesIO()
        with zipfile.ZipFile(app_zip, "w") as app:
            app.writestr(backup, "{}")
        apk = self.root / "fixture.apk"
        with zipfile.ZipFile(apk, "w") as archive:
            archive.writestr("assets/app.zip", app_zip.getvalue())
        with self.assertRaisesRegex(ValueError, "Server appeal file"):
            build_apk.verify_apk(apk)

    def test_feedback_phone_ships_without_private_console_or_databases(self):
        config = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text("utf-8"))
        private = {"jimi_feedback_server.py", "jimi_feedback_admin.py", "feedback.sqlite3",
                   "feedback.sqlite3-wal", "feedback-diagnostics.sqlite3"}
        self.assertTrue(private <= set(build_apk.packaging_exclusions(self.root)))
        self.assertTrue(private <= set(config["tool"]["flet"]["app"]["exclude"]))
        self.assertTrue({"jimi_feedback_ui.py", "jimi_feedback_log.py"} <= set(build_apk.REQUIRED_APP_FILES))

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

    def test_default_targets_are_arm64_for_wrapper_and_direct_flet_builds(self):
        root = Path(__file__).resolve().parents[1]
        config = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))
        self.assertEqual(config["tool"]["flet"]["android"]["target_arch"], ["arm64-v8a"])
        self.assertEqual(build_apk.target_architectures(root), ("arm64-v8a",))
        command = build_apk.build_command("0.6.5", 41, ["tests"])
        self.assertEqual(command[command.index("--arch") + 1:command.index("--exclude")],
                         ["arm64-v8a"])

    def test_mobile_dependency_list_keeps_required_renderers_without_unused_pillow(self):
        config = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text("utf-8"))
        self.assertEqual(set(config["project"]["dependencies"]), {
            "flet==0.86.5", "jimi-liquid-glass==0.1.0", "jimi-update-native==0.1.0",
            "beautifulsoup4==4.14.3", "soupsieve==2.8.3",
        })

    def test_target_override_preserves_old_device_and_universal_choices(self):
        self.assertEqual(build_apk.target_architectures(self.root, ["armeabi-v7a"]),
                         ("armeabi-v7a",))
        self.assertEqual(build_apk.target_architectures(self.root, ["arm64-v8a", "arm64-v8a"]),
                         ("arm64-v8a",))
        command = build_apk.build_command("0.6.5", 41, ["tests"],
                                         build_apk.ANDROID_ARCHITECTURES)
        self.assertEqual(command[command.index("--arch") + 1:command.index("--exclude")],
                         list(build_apk.ANDROID_ARCHITECTURES))

    def test_invalid_project_architectures_fail_before_build(self):
        for value in ('[]', '["arm64"]', 'false', '["arm64-v8a", 32]'):
            with self.subTest(value=value):
                (self.root / "pyproject.toml").write_text(
                    f'[tool.flet.app]\nexclude = []\n[tool.flet.android]\ntarget_arch = {value}\n',
                    encoding="utf-8",
                )
                with mock.patch.object(build_apk, "ROOT", self.root), \
                     mock.patch.object(build_apk.subprocess, "run") as run, \
                     contextlib.redirect_stdout(io.StringIO()), \
                     contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(build_apk.main(["--check-only"]), 1)
                    run.assert_not_called()

    def test_check_only_allows_every_target_without_building(self):
        for args, expected in (([], ["arm64-v8a"]),
                               (["--arch", "armeabi-v7a"], ["armeabi-v7a"]),
                               (["--universal"], list(build_apk.ANDROID_ARCHITECTURES))):
            output = io.StringIO()
            with self.subTest(args=args), \
                 mock.patch.object(build_apk, "ROOT", self.root), \
                 mock.patch.object(build_apk.subprocess, "run") as run, \
                 contextlib.redirect_stdout(output):
                self.assertEqual(build_apk.main(["--check-only", *args]), 0)
                self.assertIn("Android architectures: " + ", ".join(expected), output.getvalue())
                run.assert_not_called()

    def test_cli_passes_selected_architectures_to_flet_and_post_build_check(self):
        for args, expected in (([], ("arm64-v8a",)),
                               (["--arch", "armeabi-v7a"], ("armeabi-v7a",)),
                               (["--universal"], build_apk.ANDROID_ARCHITECTURES)):
            with self.subTest(args=args), \
                 mock.patch.object(build_apk, "ROOT", self.root), \
                 mock.patch.object(build_apk.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
                 mock.patch.object(build_apk, "verify_apk", return_value={"size": 1024}) as verify, \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(build_apk.main(["--version", "0.6.5", "--build-number", "41", *args]), 0)
                command = run.call_args.args[0]
                self.assertEqual(command[command.index("--arch") + 1:command.index("--exclude")],
                                 list(expected))
                env = run.call_args.kwargs["env"]
                self.assertEqual(env["HTTP_PROXY"], "http://127.0.0.1:7897")
                self.assertEqual(env["HTTPS_PROXY"], "http://127.0.0.1:7897")
                self.assertIn("-Dhttps.proxyPort=7897", env["GRADLE_OPTS"])
                verify.assert_called_once_with(self.root / "build" / "apk" / "JIMI.apk",
                                               architectures=expected)

    def test_no_proxy_clears_inherited_proxy_environment_before_build(self):
        with mock.patch.object(build_apk, "ROOT", self.root), \
             mock.patch.dict(build_apk.os.environ, {
                 "HTTP_PROXY": "http://127.0.0.1:7897",
                 "https_proxy": "http://127.0.0.1:7897",
                 "GRADLE_OPTS": "-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort=7897"}, clear=False), \
             mock.patch.object(build_apk.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
             mock.patch.object(build_apk, "verify_apk", return_value={"size": 1024}), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build_apk.main(
                ["--version", "2.0.0", "--build-number", "20000", "--no-proxy"]), 0)
            env = run.call_args.kwargs["env"]
            # 没有本地代理时不能让子进程继续等 7897：继承来的代理变量必须清掉。
            self.assertNotIn("HTTP_PROXY", env)
            self.assertNotIn("https_proxy", env)
            self.assertEqual((env["NO_PROXY"], env["no_proxy"]), ("*", "*"))
            self.assertNotIn("GRADLE_OPTS", env)
            self.assertNotIn("--proxy-port", run.call_args.args[0])

    def test_pip_index_url_is_forwarded_to_the_build_environment(self):
        with mock.patch.object(build_apk, "ROOT", self.root), \
             mock.patch.object(build_apk.subprocess, "run", return_value=mock.Mock(returncode=0)) as run, \
             mock.patch.object(build_apk, "verify_apk", return_value={"size": 1024}), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(build_apk.main([
                "--version", "2.0.0", "--build-number", "20000", "--no-proxy",
                "--pip-index-url", "https://pypi.tuna.tsinghua.edu.cn/simple"]), 0)
            env = run.call_args.kwargs["env"]
            self.assertEqual(env["PIP_INDEX_URL"], "https://pypi.tuna.tsinghua.edu.cn/simple")
            self.assertEqual(env["PIP_TRUSTED_HOST"], "pypi.tuna.tsinghua.edu.cn")
            self.assertEqual(env["NO_PROXY"], "*")

    def test_local_model_download_folder_never_enters_the_app_zip(self):
        # 模型下载目录只是 assets 的来源；打进去会重复约 50 MB（原包 + 内层副本）。
        folder = self.root / "sherpa-onnx-fixture"
        folder.mkdir()
        (folder / "model.int8.onnx").write_bytes(b"model")
        excluded = build_apk.packaging_exclusions(self.root)
        self.assertIn("sherpa-onnx-fixture", excluded)

    def test_native_offline_plan_requires_a_previous_cached_build(self):
        plan = build_apk.native_offline_plan(self.root)
        self.assertFalse(plan["ok"])
        self.assertTrue(plan["missing"])

    def test_offline_native_stops_before_build_when_cache_is_missing(self):
        with mock.patch.object(build_apk, "ROOT", self.root), \
             mock.patch.object(build_apk, "native_offline_plan",
                               return_value={"ok": False, "missing": ["cache-file"], "cache": Path("cache")}), \
             mock.patch.object(build_apk.subprocess, "run") as run, \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(build_apk.main([
                "--version", "2.0.0", "--build-number", "20000", "--offline-native"]), 1)
            run.assert_not_called()

    def test_offline_native_init_script_only_disables_the_two_download_tasks(self):
        init = build_apk.OFFLINE_NATIVE_INIT
        self.assertIn("downloadDistArchive_", init)
        self.assertIn("downloadDartBridge_", init)
        # 只改这两个任务，而且必须排在环境变量判断之后。
        self.assertEqual(init.count("enabled = false"), 1)
        self.assertLess(init.index("JIMI_OFFLINE_NATIVE"), init.index("enabled = false"))

    def test_cli_rejects_conflicting_or_unknown_targets_before_build(self):
        for args in (["--universal", "--arch", "arm64-v8a"], ["--arch", "arm64"]):
            with self.subTest(args=args), \
                 mock.patch.object(build_apk.subprocess, "run") as run, \
                 contextlib.redirect_stderr(io.StringIO()), \
                 self.assertRaises(SystemExit):
                build_apk.main(["--check-only", *args])
            run.assert_not_called()

    def test_architecture_validation_rejects_stale_or_incomplete_native_payload(self):
        for found, expected, passes in (
            (["arm64-v8a"], ("arm64-v8a",), True),
            (list(build_apk.ANDROID_ARCHITECTURES), build_apk.ANDROID_ARCHITECTURES, True),
            (list(build_apk.ANDROID_ARCHITECTURES), ("arm64-v8a",), False),
            (["arm64-v8a"], build_apk.ANDROID_ARCHITECTURES, False),
            ([], ("arm64-v8a",), False),
        ):
            data = io.BytesIO()
            with zipfile.ZipFile(data, "w") as archive:
                for arch in found:
                    archive.writestr(f"lib/{arch}/libflutter.so", b"fixture")
            with self.subTest(found=found, expected=expected), zipfile.ZipFile(data) as archive:
                if passes:
                    build_apk.verify_apk_architectures(archive, expected)
                else:
                    with self.assertRaisesRegex(ValueError, "architectures differ"):
                        build_apk.verify_apk_architectures(archive, expected)

    def test_architecture_validation_requires_flutter_not_just_a_plugin(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("lib/arm64-v8a/libplugin.so", b"fixture")
        with zipfile.ZipFile(data) as archive, self.assertRaisesRegex(ValueError, "Flutter runtime"):
            build_apk.verify_apk_architectures(archive, ("arm64-v8a",))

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

    def test_an_apk_with_an_alternate_package_cannot_replace_jimi(self):
        with self.assertRaisesRegex(ValueError, "com.flet.jimi"):
            build_apk.verify_native_browser_manifest(browser_manifest(package="fixture.other"), expected_package="com.flet.jimi")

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
                if name.startswith(f"assets/{build_apk.MODEL_ASSET_DIR}/"):
                    app.write(build_apk.ROOT / name, name)
                else:
                    app.writestr(name, b"test")
        archive = self.root / "manifest-fixture.zip"
        for include in (False, True):
            with zipfile.ZipFile(archive, "w") as outer:
                outer.writestr("assets/app.zip", inner.getvalue())
                outer.writestr("AndroidManifest.xml", browser_manifest(include=include, package="com.flet.jimi"))
                if include:
                    source = build_apk.ROOT / "extensions/jimi-update-native/src/flutter/jimi_update_native/android/src/main/assets"
                    outer.write(source / build_apk.QUESTION_WEIGHTS, f"assets/{build_apk.QUESTION_WEIGHTS}")
            with mock.patch.object(build_apk, "apk_inventory", return_value={"files": {"main.py": {}}}) as inventory:
                if include:
                    self.assertTrue(build_apk.verify_apk(archive)["files"])
                    inventory.assert_called_once_with(archive)
                else:
                    with self.assertRaisesRegex(ValueError, "NativeBrowserActivity"):
                        build_apk.verify_apk(archive)
                    inventory.assert_not_called()

    def test_retired_read_aloud_files_are_rejected_even_after_incremental_builds(self):
        archive = self.root / "stale-speech.zip"
        for name in ("assets/models/qwen3-tts/voice-q4.gguf.0", "lib/arm64-v8a/libjimi_qwen_tts.so",
                     "lib/armeabi-v7a/libjimi_qwen_tts.so", "assets/Qwen3-TTS-0.6B.gguf"):
            with self.subTest(name=name):
                with zipfile.ZipFile(archive, "w") as outer:
                    outer.writestr(name, b"fixture")
                with self.assertRaisesRegex(ValueError, "Retired offline narration"):
                    build_apk.verify_apk(archive)
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, "w") as app:
            app.writestr("models/qwen3-tts/voice-q4.gguf.1", b"fixture")
        with zipfile.ZipFile(archive, "w") as outer:
            outer.writestr("assets/app.zip", inner.getvalue())
        with self.assertRaisesRegex(ValueError, "Retired offline narration"):
            build_apk.verify_apk(archive)


if __name__ == "__main__":
    unittest.main()
