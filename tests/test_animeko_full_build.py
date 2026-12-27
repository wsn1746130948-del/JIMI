"""Build-stage checks that run without a Flutter toolchain or a signing key."""
import io
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/animeko_full"))
import prepare


class FullHostTests(unittest.TestCase):
    def test_music_assets_match_and_reject_stale_adapter_or_missing_audio(self):
        from zipfile import ZipFile
        folder = ROOT / "extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/main/assets/jimi_music"
        with io.BytesIO() as data, ZipFile(data, "w") as archive:
            for f in folder.iterdir():
                if f.is_file():
                    archive.writestr("assets/jimi_music/" + f.name, f.read_bytes())
            prepare.validate_music_assets(archive)
            for name in ("lx_builtin.js", "archive-7.mp3", "archive-36.lrc"):
                key = "assets/jimi_music/" + name
                with patch.object(archive, "namelist", return_value=[p for p in archive.namelist() if p != key]):
                    with self.assertRaisesRegex(ValueError, name):
                        prepare.validate_music_assets(archive)
            with patch.object(archive, "read", return_value=b"stale"):
                with self.assertRaisesRegex(ValueError, "stale JIMI music"):
                    prepare.validate_music_assets(archive)

    def test_music_service_requires_media_permissions_and_private_process(self):
        from xml.etree import ElementTree as ET
        path = ROOT / "extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/main/AndroidManifest.xml"
        namespace = "{http://schemas.android.com/apk/res/android}"
        prepare.validate_music_service(ET.parse(path).getroot())
        for field, value in (("exported", "true"), ("process", ":other"),
                             ("foregroundServiceType", "dataSync"), ("stopWithTask", "false")):
            manifest = ET.parse(path).getroot()
            service = next(e for e in manifest.findall("application/service")
                           if e.get(namespace + "name") == prepare.MUSIC_SERVICE)
            service.set(namespace + field, value)
            with self.assertRaisesRegex(ValueError, "playback service"):
                prepare.validate_music_service(manifest)
        for permission in prepare.MUSIC_PERMISSIONS:
            manifest = ET.parse(path).getroot()
            manifest.remove(next(e for e in manifest.findall("uses-permission")
                                 if e.get(namespace + "name") == permission))
            with self.assertRaisesRegex(ValueError, "playback service"):
                prepare.validate_music_service(manifest)

    def test_current_mobile_plugin_keeps_recognition_and_recommendations_without_local_narration(self):
        sources = prepare.plugin_sources(ROOT / "extensions/jimi-update-native/src/flutter/jimi_update_native")
        self.assertIn("android/src/main/assets/models/minimind2/Q4-MiniMind2.gguf", sources)
        self.assertIn("android/src/main/cpp/local_question.cpp", sources)
        self.assertIn("assets/voice_models/README.txt", sources)
        self.assertFalse(any("qwen" in path.lower() or path.endswith("LocalAssistantSpeech.java")
                             for path in sources))

    def test_wrong_upstream_revision_aborts_before_materializing(self):
        with TemporaryDirectory() as tmp, patch("prepare.subprocess.check_output", return_value="bad\n"), \
                patch("prepare.subprocess.run") as run:
            stage = Path(tmp) / "stage"
            with self.assertRaisesRegex(ValueError, "pinned upstream"):
                prepare.unpack_revision(Path(tmp), stage)
            run.assert_not_called()
            self.assertFalse(stage.exists())

    def test_export_does_not_accept_files_outside_the_runtime_directory(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            names = ["serious_python_android.aar", "jimi_liquid_glass.aar", "jimi_update_native.aar"]
            for name in names:
                (base / name).touch()
            (base / "runtime.json").write_text(json.dumps({"local": [*names, "../other.aar"]}), "utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid or missing"):
                prepare.validate_runtime(base)

    def test_an_export_without_the_current_plugin_source_is_rejected(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            names = ["serious_python_android.aar", "jimi_liquid_glass.aar", "jimi_update_native.aar"]
            for name in names:
                (base / name).touch()
            metadata = {"local": names, "external": ["io.flutter:arm64_v8a_release:1"], "plugins": {}}
            (base / "runtime.json").write_text(json.dumps(metadata), "utf-8")
            with self.assertRaisesRegex(ValueError, "differs from the current extension"):
                prepare.validate_runtime(base)

    def test_only_full_host_strips_old_mediamp_activity_and_keeps_flutter_bridge(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            jar = io.BytesIO()
            legacy = prepare.LEGACY_PLAYER
            with ZipFile(jar, "w") as classes:
                classes.writestr(legacy + ".class", b"org/openani/mediamp/old")
                classes.writestr(legacy + "$onStart$1.class", b"org/openani/mediamp/old")
                classes.writestr("com/jimi/liquidglass/FullAnimeko.class", b"the real bridge")
            source = base / "normal.aar"
            with ZipFile(source, "w") as aar:
                aar.writestr("classes.jar", jar.getvalue())
                aar.writestr("AndroidManifest.xml", '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
                             '<application><activity android:name="com.jimi.liquidglass.AnimePlayerActivity" android:exported="false"/>'
                             '<activity android:name="com.jimi.liquidglass.NativeBrowserActivity"/></application></manifest>')
                aar.writestr("res/drawable/sample.xml", b"sample")
            stable_hash = prepare.digest(source)
            target = base / "full.aar"
            prepare.install_host_glass(source, target, base / "app")
            self.assertEqual(prepare.digest(source), stable_hash)
            with ZipFile(target) as full, ZipFile(io.BytesIO(full.read("classes.jar"))) as classes:
                self.assertEqual(classes.namelist(), ["com/jimi/liquidglass/FullAnimeko.class"])
                self.assertEqual(classes.read(classes.namelist()[0]), b"the real bridge")
                self.assertIn(b'AnimePlayerActivity" android:exported="false"', full.read("AndroidManifest.xml"))
                self.assertIn(b"NativeBrowserActivity", full.read("AndroidManifest.xml"))
                self.assertEqual(full.read("res/drawable/sample.xml"), b"sample")
            player = base / ("app/src/main/java/" + legacy + ".java")
            self.assertEqual(player.read_bytes(), (prepare.HERE / "runtime/AnimePlayerActivity.java").read_bytes())
            self.assertIn(b"ExoPlayer.Builder", player.read_bytes())

    def test_sherpa_upgrade_requires_fresh_abi_check(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "normal.aar"
            with ZipFile(source, "w") as archive:
                for name in prepare.SHERPA_LIBRARIES:
                    archive.writestr("jni/arm64-v8a/" + name, b"unexpected future binary")
            with self.assertRaisesRegex(ValueError, "Unexpected Sherpa ELF"):
                prepare.install_host_sherpa(source, Path(tmp) / "full.aar")

    def test_nontarget_sherpa_architectures_keep_java_and_notices_without_duplicate_jni(self):
        with TemporaryDirectory() as tmp:
            for name, abi in prepare.OTHER_SHERPA_ABIS.items():
                source, target = Path(tmp) / name, Path(tmp) / ("full-" + name)
                with ZipFile(source, "w") as original:
                    original.writestr("jni/" + abi + "/libonnxruntime.so", b"other-arch")
                    original.writestr("classes.jar", b"registered-plugin")
                    original.writestr("AndroidManifest.xml", b"<manifest/>")
                    original.writestr("META-INF/NOTICE", b"third-party notice")
                prepare.keep_sherpa_plugin_metadata(source, target, abi)
                with ZipFile(target) as full:
                    self.assertEqual(set(full.namelist()), {"classes.jar", "AndroidManifest.xml", "META-INF/NOTICE"})
                    self.assertEqual(full.read("classes.jar"), b"registered-plugin")
                    self.assertEqual(full.read("META-INF/NOTICE"), b"third-party notice")

    @unittest.skipUnless(os.environ.get("JIMI_FULL_FLUTTER_RUNTIME"), "requires the actual Android runtime export")
    def test_sherpa_runtime_and_both_consumers_are_isolated_from_the_java_onnxruntime(self):
        source = Path(os.environ["JIMI_FULL_FLUTTER_RUNTIME"]) / "sherpa_onnx_android_arm64.aar"
        prefix = "jni/arm64-v8a/"
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "full.aar"
            prepare.install_host_sherpa(source, out)
            with ZipFile(source) as normal, ZipFile(out) as full:
                self.assertNotIn(prefix + "libonnxruntime.so", full.namelist())
                for name in prepare.SHERPA_LIBRARIES:
                    current = prepare.SHERPA_ORT_NAME if name == "libonnxruntime.so" else name
                    before, after = normal.read(prefix + name), full.read(prefix + current)
                    self.assertEqual(len(before), len(after))
                    self.assertNotIn(b"libonnxruntime.so\0", after)
                    self.assertEqual(after.count(b"libjimi_sherpa.so\0"), 1)
                self.assertEqual(normal.read("classes.jar"), full.read("classes.jar"))

    @unittest.skipUnless(os.environ.get("JIMI_ANIMEKO_UPSTREAM"), "requires the pinned Animeko source tree")
    def test_compiles_committed_openapi_sources_without_the_maintenance_plugins(self):
        original = Path(os.environ["JIMI_ANIMEKO_UPSTREAM"])
        with TemporaryDirectory() as tmp:
            stage = Path(tmp)
            (stage / "client").mkdir()
            for path in ("client/build.gradle.kts", "build.gradle.kts"):
                shutil.copyfile(original / path, stage / path)
            with self.assertRaisesRegex(ValueError, "Incomplete checked-in"):
                prepare.configure_checked_in_api(stage)
            generated = Path("client/src/commonMain/gen")
            shutil.copytree(original / generated, stage / generated)
            prepare.configure_checked_in_api(stage)
            client = (stage / "client/build.gradle.kts").read_text("utf-8")
            self.assertIn('kotlin.srcDirs(file("src/commonMain/gen"))', client)
            self.assertIn("implementation(libs.ktor.serialization.kotlinx.json)", client)
            for optional in ("GenerateTask", "val apiServer", "generateOpenApi", "openapi.generator", "undercouch.download"):
                self.assertNotIn(optional, client)
            self.assertNotIn("undercouch.download", (stage / "build.gradle.kts").read_text("utf-8"))
            clients = list((original / generated).rglob("*.kt"))
            self.assertEqual(len(clients), 233)
            for source in clients:
                self.assertEqual(source.read_bytes(), (stage / source.relative_to(original)).read_bytes())

    @unittest.skipUnless(os.environ.get("JIMI_ANIMEKO_UPSTREAM"), "requires the pinned Animeko source tree")
    def test_license_collection_uses_final_android_runtime_and_retains_the_settings_resource(self):
        original = Path(os.environ["JIMI_ANIMEKO_UPSTREAM"])
        with TemporaryDirectory() as tmp:
            stage = Path(tmp)
            for relative in ("app/shared/build.gradle.kts", "app/android/build.gradle.kts"):
                (stage / relative).parent.mkdir(parents=True)
                shutil.copyfile(original / relative, stage / relative)
            prepare.configure_mobile_notices(stage)
            android = (stage / "app/android/build.gradle.kts").read_text("utf-8")
            shared = (stage / "app/shared/build.gradle.kts").read_text("utf-8")
            self.assertNotIn("alias(libs.plugins.aboutlibraries)", shared)
            self.assertIn('dependsOn(":app:android:exportLibraryDefinitions")', shared)
            self.assertIn('from(layout.projectDirectory.dir("src/commonMain/composeResources"))', shared)
            self.assertIn('from(aboutLibrariesExportedJson) { into("files") }', shared)
            self.assertIn('alias(libs.plugins.aboutlibraries)', android)
            self.assertIn('filterVariants.set(setOf("defaultReleaseRuntimeClasspath"))', android)
            output = 'rootProject.layout.buildDirectory.file("jimiMobileNotices/aboutlibraries.json")'
            self.assertIn("outputFile = " + output, android)
            self.assertIn("val aboutLibrariesExportedJson = " + output, shared)

    @unittest.skipUnless(os.environ.get("JIMI_ANIMEKO_UPSTREAM"), "requires the pinned Animeko source tree")
    def test_pinned_gradle_files_keep_jimi_identity_and_both_real_engines(self):
        original = Path(os.environ["JIMI_ANIMEKO_UPSTREAM"])
        with TemporaryDirectory() as tmp:
            stage = Path(tmp)
            (stage / "app/android").mkdir(parents=True)
            for relative in ("app/android/build.gradle.kts", "settings.gradle.kts"):
                shutil.copyfile(original / relative, stage / relative)
            prepare.configure_host(stage, "2.0.1", 20000, 36, '    "defaultImplementation"(files("runtime.aar"))')
            build = (stage / "app/android/build.gradle.kts").read_text("utf-8")
            self.assertIn('optimization.keepRules { ignoreFrom("wang.harlon.quickjs:wrapper-android") }', build)
            self.assertIn('isMinifyEnabled = true', build)
            self.assertEqual(prepare.QUICKJS_KEEP, "-keep class com.whl.quickjs.** { *; }")
            self.assertNotIn("ignoreFromAllExternalDependencies", build)
            for marker in (
                'applicationId = "com.flet.jimi"', 'namespace = "me.him188.ani.android"',
                'implementation(projects.app.shared.application)', 'minSdk = maxOf(27,', 'targetSdk = 36',
                'versionCode = 20000', 'abiFilters += "arm64-v8a"', 'isEnable = false',
                'signingConfig = signingConfigs.findByName("jimiRelease")',
                '"defaultImplementation"(libs.androidx.media3.exoplayer)',
                '"defaultImplementation"(libs.androidx.media3.exoplayer.hls)',
                '"defaultImplementation"(libs.androidx.media3.ui)',
                'exclude(group = "org.jetbrains.kotlin", module = "kotlin-android-extensions-runtime")',
            ):
                self.assertIn(marker, build)
            settings = (stage / "settings.gradle.kts").read_text("utf-8")
            self.assertIn('includeProject(":torrent:anitorrent")', settings)
            self.assertIn('includeProject(":torrent:pikpak")', settings)
            self.assertIn('includeGroup("io.flutter")', settings)
