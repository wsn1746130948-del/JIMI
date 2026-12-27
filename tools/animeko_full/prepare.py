"""Stage the upstream Android phone build with JIMI as the launcher (no APK).

Run stage_flutter.py, export the release plugin AARs with export_flutter.gradle,
then run this file. Only an empty output directory is accepted. The original
checkout and the normal JIMI package remain independent of this optional host.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tomllib
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from build_apk import REQUIRED_APP_FILES, verify_no_local_tts
from tools.animeko_full.runtime_overlay import prepare_host

REVISION = "0aec07af6b4e04ff2a500170ea93368a7ee7ac25"
LEGACY_PLAYER = "com/jimi/liquidglass/AnimePlayerActivity"
MUSIC_SERVICE = "com.jimi.liquidglass.MusicPlaybackService"
MUSIC_PERMISSIONS = {
    "android.permission.FOREGROUND_SERVICE",
    "android.permission.FOREGROUND_SERVICE_MEDIA_PLAYBACK",
    "android.permission.WAKE_LOCK",
}
LEGACY_MEDIA = {"org.openani.mediamp:mediamp-api-android:0.1.2", "org.openani.mediamp:mediamp-exoplayer:0.1.2"}
OLD_KOTLIN_EXTENSIONS = "org.jetbrains.kotlin:kotlin-android-extensions-runtime:1.9.22"
# These Java-only MLS artifacts are explicitly requested as @jar by the phone
# plugin. The flattened runtime export contains the resolved versions but omits
# Gradle's artifact selector. Reapplying it avoids resolving another platform
# variant of crypto and upgrading the full host's Kotlin runtime through its POM.
VAULT_JAR_MODULES = {"com.vitorpamplona.mls:mls-jvm", "com.vitorpamplona.crypto:crypto-jvm"}
# QuickJS 3.2.3 ships a global keep rule for every class with native methods.
# In this combined app it roots JNA's unused desktop window adapters (AWT).
# Replace only that AAR's rules, keeping its complete JNI surface by name.
QUICKJS_MODULE = "wang.harlon.quickjs:wrapper-android"
QUICKJS_KEEP = "-keep class com.whl.quickjs.** { *; }"
RELEASE_PARCELIZE = '''// Kotlin 2.4 Parcelize supplies the eight parcel classes from the old
// Kotlin Android Extensions runtime. This app does not use its view synthetics.
configurations.matching { it.name in setOf("defaultReleaseCompileClasspath", "defaultReleaseRuntimeClasspath") }.configureEach {
    exclude(group = "org.jetbrains.kotlin", module = "kotlin-android-extensions-runtime")
}
'''
SHERPA_ORT_NAME = "libjimi_sherpa.so"
OTHER_SHERPA_ABIS = {
    "sherpa_onnx_android_armeabi.aar": "armeabi-v7a",
    "sherpa_onnx_android_x86.aar": "x86",
    "sherpa_onnx_android_x86_64.aar": "x86_64",
}
# These are the actual arm64 libraries in sherpa_onnx_android_arm64 2.0.1.
# Their dependency uses the versioned OrtGetApiBase@VERS_1.28.2; Animeko's
# Microsoft Java JNI requires the independently packaged VERS_1.22.0 runtime.
SHERPA_LIBRARIES = {
    "libonnxruntime.so": "33847ad43bffe204699fd4a27f7f3603452a8cdaf2f9a44983a0bc31ffcf2da1",
    "libsherpa-onnx-c-api.so": "8523d8044fb7336b945c8662821165f782103e4200a660b0ef097f6a41230e32",
    "libsherpa-onnx-cxx-api.so": "8f6778ca342515ff3fe05b0aa67d65bef1612974ce98379d0256e1c185438c1c",
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def replace_once(content, old, new):
    if content.count(old) != 1:
        raise ValueError(f"Unexpected upstream Gradle layout at {old!r}")
    return content.replace(old, new)


def unpack_revision(original, stage):
    """Use a separate Git index. This also works with Windows symlinks off."""
    cmd = ["git", "-C", str(original)]
    if subprocess.check_output([*cmd, "rev-parse", "HEAD"], text=True).strip() != REVISION:
        raise ValueError("Use the pinned upstream 6.4.1 commit " + REVISION)
    subprocess.run([*cmd, "diff", "--quiet", "HEAD", "--"], check=True)
    with TemporaryDirectory(dir=stage.parent) as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        subprocess.run([*cmd, "read-tree", REVISION], env=env, check=True)
        subprocess.run([*cmd, "checkout-index", "--all", f"--prefix={stage.as_posix()}/"],
                       env=env, check=True)


def plugin_sources(source):
    """Compare the exported plugin against sources shipped by its local wheel."""
    expected = {"pubspec.yaml"}
    for pattern in ("android/*.gradle", "android/*.kts", "lib/**/*", "shaders/**/*", "assets/**/*", "android/upstream/**/*",
                    "android/src/main/**/*", "android/src/androidMain/**/*", "android/src/commonMain/**/*"):
        expected.update(p.relative_to(source).as_posix() for p in source.glob(pattern) if p.is_file())
    # Archived offline narration files can still exist in the working copy.
    # Use the wheel's exclusions so missing active plugin files still fail validation.
    project = tomllib.loads((source.parents[2] / "pyproject.toml").read_text("utf-8"))
    excludes = project["tool"]["setuptools"].get("exclude-package-data", {})
    for pattern in excludes.get("flutter." + source.name, ()):
        expected.difference_update(p.relative_to(source).as_posix() for p in source.glob(pattern))
    return expected


def validate_music_assets(archive):
    """Reject a cached plugin or APK missing the offline music or source adapters."""
    folder = ROOT / "extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/main/assets/jimi_music"
    required = {"lx_host.js", "lx_builtin.js", "provider_host.js", "jimi-duru.js", "DURU-CC0.m3u"}
    for catalog in ("open-lofi.json", "open-vocals.json"):
        required.add(catalog)
        for row in json.loads((folder / catalog).read_text("utf-8"))["tracks"]:
            if row.get("asset") or row.get("genre") == "opera":
                required.add(row["file"])
            if row.get("genre") == "opera":
                required.add(Path(row["file"]).stem + ".lrc")
    for name in sorted(required):
        member = "assets/jimi_music/" + name
        if Path(name).name != name or member not in archive.namelist() or (
                archive.read(member) != (folder / name).read_bytes()):
            raise ValueError(f"Missing or stale JIMI music resource: {name}")


def validate_music_service(manifest):
    """The Flutter AAR supplies a private same-process Android media service."""
    namespace = "{http://schemas.android.com/apk/res/android}"
    permissions = {node.get(namespace + "name") for node in manifest.findall("uses-permission")}
    services = [node for node in manifest.findall("application/service")
                if node.get(namespace + "name") == MUSIC_SERVICE]
    if not MUSIC_PERMISSIONS <= permissions or len(services) != 1:
        raise ValueError("Missing JIMI media playback service or permissions")
    service = services[0]
    if (service.get(namespace + "exported") != "false" or service.get(namespace + "process") or
            service.get(namespace + "foregroundServiceType") != "mediaPlayback" or
            service.get(namespace + "stopWithTask") != "true"):
        raise ValueError("Unexpected JIMI media playback service configuration")


def validate_runtime(directory):
    metadata = json.loads((directory / "runtime.json").read_text("utf-8"))
    names = set(metadata["local"])
    if not {"serious_python_android.aar", "jimi_liquid_glass.aar", "jimi_update_native.aar"} <= names:
        raise ValueError("Incomplete release Flutter plugin export")
    if any(not re.fullmatch(r"[\w.-]+\.aar", name) or not (directory / name).is_file() for name in names):
        raise ValueError("Invalid or missing Flutter plugin AAR")
    for gav in metadata["external"]:
        if not re.fullmatch(r"[\w.-]+:[\w.-]+:[\w.+-]+", gav):
            raise ValueError(f"Invalid dependency coordinate {gav!r}")
    if not any(dep.startswith("io.flutter:arm64_v8a_release:") for dep in metadata["external"]):
        raise ValueError("Missing Flutter arm64 release engine")
    for name in ("jimi_liquid_glass", "jimi_update_native"):
        source = ROOT / "extensions" / name.replace("_", "-") / "src/flutter" / name
        expected = plugin_sources(source)
        fingerprints = metadata.get("plugins", {}).get(name, {})
        if fingerprints.keys() != expected or any(
            digest(source / p).hex() != fingerprints[p] for p in expected
        ):
            raise ValueError(f"Exported {name} differs from the current extension. Refresh stage_flutter and export.")
    modules = {gav.rsplit(":", 1)[0] for gav in metadata["external"]}
    if missing := VAULT_JAR_MODULES - modules:
        raise ValueError(f"Missing secure group runtime dependencies: {', '.join(sorted(missing))}. Refresh the Flutter export.")
    with ZipFile(directory / "jimi_update_native.aar") as plugin:
        verify_no_local_tts(plugin)
    with ZipFile(directory / "serious_python_android.aar") as aar:
        with ZipFile(io.BytesIO(aar.read("assets/app.zip"))) as payload:
            if not set(REQUIRED_APP_FILES).issubset(payload.namelist()):
                raise ValueError("Flet app.zip is missing a required JIMI module")
            for member in payload.infolist():
                if member.is_dir():
                    continue
                name = member.filename
                source = (ROOT / name).resolve()
                if not source.is_relative_to(ROOT) or not source.is_file() or payload.read(member) != source.read_bytes():
                    raise ValueError(f"Flet app.zip is stale at {name}. Refresh stage_flutter and export.")
    with ZipFile(directory / "jimi_liquid_glass.aar") as plugin:
        validate_music_service(ET.fromstring(plugin.read("AndroidManifest.xml")))
        validate_music_assets(plugin)
        with ZipFile(io.BytesIO(plugin.read("classes.jar"))) as classes:
            if MUSIC_SERVICE.replace(".", "/") + ".class" not in classes.namelist():
                raise ValueError("Missing JIMI media playback service class")
            bridge = classes.read("com/jimi/liquidglass/FullAnimeko.class")
            dispatch = classes.read("com/jimi/liquidglass/JimiLiquidGlassPlugin.class")
            if b"com.jimi.oxygen.animeko.FullAnimekoActivity" not in bridge or b"openFullAnimeko" not in dispatch:
                raise ValueError("The native Android plugin does not contain the full Animeko bridge")
    for key, correct_type in (("aot", "file"), ("assets", "dir")):
        path = Path(metadata[key])
        if not path.resolve().is_relative_to((ROOT / "build/flutter/build/app").resolve()):
            raise ValueError("Expected Dart AOT and assets from the current Flet project")
        if not (path.is_file() if correct_type == "file" else path.is_dir()):
            raise ValueError(f"Missing Flutter {key}")
    if b"openFullAnimeko" not in Path(metadata["aot"]).read_bytes():
        raise ValueError("Flutter Dart AOT does not contain the full Animeko method channel")
    # Gradle cannot obtain Maven license metadata for the local Flutter AARs.
    # Read to EOF to verify the gzip checksum for the notices assembled by Flutter.
    with gzip.open(Path(metadata["assets"]) / "NOTICES.Z", "rb") as notice:
        if not notice.read():
            raise ValueError("Missing Flutter third-party license notices")
    rules = metadata.get("proguard", {})
    shell_rules = (ROOT / "build/flutter/android/app/proguard-rules.pro").read_text("utf-8")
    if set(rules) != {"proguard-rules.pro", "flutter_proguard_rules.pro"} or rules["proguard-rules.pro"].splitlines() != shell_rules.splitlines():
        raise ValueError("The JIMI or Flutter release shrinker rules are missing or stale")
    return metadata


def install_flutter(directory, android):
    runtime = json.loads((directory / "runtime.json").read_text("utf-8"))
    local = android / "jimiRuntime"
    local.mkdir()
    for name in runtime["local"]:
        if name == "jimi_liquid_glass.aar":
            install_host_glass(directory / name, local / name, android)
        elif name == "sherpa_onnx_android_arm64.aar":
            install_host_sherpa(directory / name, local / name)
        elif name in OTHER_SHERPA_ABIS:
            keep_sherpa_plugin_metadata(directory / name, local / name, OTHER_SHERPA_ABIS[name])
        else:
            shutil.copyfile(directory / name, local / name)
    assets = local / "assets"
    shutil.copytree(runtime["assets"], assets / "flutter_assets")
    libs = local / "jniLibs/arm64-v8a"
    libs.mkdir(parents=True)
    shutil.copyfile(runtime["aot"], libs / "libapp.so")
    native = Path(runtime["aot"]).parents[1] / "native_assets"
    for binary in native.rglob("*.so"):
        if "arm64-v8a" in binary.parts:
            shutil.copyfile(binary, libs / binary.name)
    dependencies = ['    "defaultImplementation"("androidx.startup:startup-runtime:1.2.0")']
    # The full host replaces the shell's legacy player with a Media3 player
    # using Animeko's version catalog below.
    for gav in runtime["external"]:
        if gav in LEGACY_MEDIA or gav == OLD_KOTLIN_EXTENSIONS or gav.startswith("androidx.media3:"):
            continue
        coordinate = gav + "@jar" if gav.rsplit(":", 1)[0] in VAULT_JAR_MODULES else gav
        dependencies.append(f'    "defaultImplementation"("{coordinate}")')
    dependencies.extend(f'    "defaultImplementation"(files("jimiRuntime/{name}"))' for name in runtime["local"])
    return "\n".join(dependencies)


def keep_sherpa_plugin_metadata(source, target, abi):
    """AGP checks JNI collisions before abiFilters. Keep plugin code/metadata only."""
    with ZipFile(source) as plugin, ZipFile(target, "w") as full:
        expected = "jni/" + abi + "/"
        for item in plugin.infolist():
            if item.filename.startswith("jni/"):
                if not item.is_dir() and not item.filename.startswith(expected):
                    raise ValueError(f"Unexpected native architecture in {source.name}: {item.filename}")
                continue
            full.writestr(item, plugin.read(item))


def install_host_sherpa(source, target):
    """Give the JIMI speech engine its own library name in the combined app.

    The upstream Flutter FFI opens libsherpa-onnx-c-api.so. Its DT_NEEDED and
    GNU version requirement reference the same ELF .dynstr entry. The runtime's
    DT_SONAME and base version definition similarly share a string. Changing
    these equal-length names keeps all instructions, mappings and alignments.
    The Microsoft runtime and the normal JIMI speech artifacts remain intact.
    """
    old = b"libonnxruntime.so\0"
    new = SHERPA_ORT_NAME.encode("ascii") + b"\0"
    with ZipFile(source) as original, ZipFile(target, "w") as full:
        native = {p.rsplit("/", 1)[-1] for p in original.namelist() if p.endswith(".so")}
        if native != SHERPA_LIBRARIES.keys():
            raise ValueError("Recheck the Sherpa Android native library set before building")
        for member in original.infolist():
            data = original.read(member)
            if member.filename.endswith(".so"):
                name = member.filename.rsplit("/", 1)[-1]
                if (member.filename != "jni/arm64-v8a/" + name or hashlib.sha256(data).hexdigest() != SHERPA_LIBRARIES[name]
                        or data.count(old) != 1 or len(new) != len(old)):
                    raise ValueError(f"Unexpected Sherpa ELF layout for {name}; recheck its ABI")
                data = data.replace(old, new)
                if name == "libonnxruntime.so":
                    member.filename = "jni/arm64-v8a/" + SHERPA_ORT_NAME
                    # Elf64_Verdef.vd_hash for its base (SONAME) is an ELF
                    # SysV hash. Locate it from section type SHT_GNU_verdef;
                    # verify all header fields before replacing only this hash.
                    section_table = struct.unpack_from("<Q", data, 40)[0]
                    entsize, count = struct.unpack_from("<HH", data, 58)
                    verdefs = [struct.unpack_from("<Q", data, pos + 24)[0] for pos
                               in range(section_table, section_table + entsize * count, entsize)
                               if struct.unpack_from("<I", data, pos + 4)[0] == 0x6FFFFFFD]
                    if len(verdefs) != 1 or struct.unpack_from("<HHHHI", data, verdefs[0]) != (1, 1, 1, 1, 0x0FEE26AF):
                        raise ValueError("Unexpected Sherpa GNU version definition for libonnxruntime.so")
                    h = verdefs[0] + 8
                    data = data[:h] + struct.pack("<I", 0x0CDBB56F) + data[h + 4:]
            full.writestr(member, data)


def install_host_glass(source, target, android):
    """Remove the stable player's incompatible 0.1.2 ABI only in the full host.

    The full host supplies a source replacement using its existing Media3.
    Keep the private manifest component, method descriptor and all other
    plugin assets intact.
    """
    with ZipFile(source) as aar, ZipFile(target, "w") as full:
        jar_out = io.BytesIO()
        with ZipFile(io.BytesIO(aar.read("classes.jar"))) as jar, ZipFile(jar_out, "w") as keep:
            if LEGACY_PLAYER + ".class" not in jar.namelist():
                raise ValueError("The stable player class layout has changed")
            for member in jar.infolist():
                if member.filename == LEGACY_PLAYER + ".class" or member.filename.startswith(LEGACY_PLAYER + "$"):
                    continue
                data = jar.read(member)
                if member.filename.endswith(".class") and b"org/openani/mediamp/" in data:
                    raise ValueError(f"Unadapted MediaMP bytecode in the Flutter plugin: {member.filename}")
                keep.writestr(member, data)
        manifest = ET.fromstring(aar.read("AndroidManifest.xml"))
        app = manifest.find("application")
        namespace = "{http://schemas.android.com/apk/res/android}"
        activities = [e for e in app.findall("activity") if e.get(namespace + "name") == LEGACY_PLAYER.replace("/", ".")]
        if len(activities) != 1 or activities[0].get(namespace + "exported") != "false":
            raise ValueError("Unexpected or exposed private stream player manifest registration")
        for item in aar.infolist():
            full.writestr(item, jar_out.getvalue() if item.filename == "classes.jar" else aar.read(item))
    player = android / ("src/main/java/" + LEGACY_PLAYER + ".java")
    player.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(HERE / "runtime/AnimePlayerActivity.java", player)


def configure_checked_in_api(stage):
    """Compile 6.4.1's committed Android API client without its manual spec generator."""
    module = stage / "client"
    generated = module / "src/commonMain/gen"
    if sum(1 for _ in generated.rglob("*.kt")) != 233:
        raise ValueError("Incomplete checked-in Animeko 6.4.1 API client")
    script = module / "build.gradle.kts"
    text = script.read_text("utf-8")
    boundary = 'val apiServer = getPropertyOrNull("ani.api.server")'
    if text.count(boundary) != 1 or not text.rstrip().endswith(
        'tasks.register("generateOpenApiForAnimeko") {\n    dependsOn(copyGeneratedToSrc)\n}'
    ):
        raise ValueError("Unexpected upstream OpenAPI generator layout")
    text = text[:text.index(boundary)].rstrip() + "\n"
    for fragment in (
        "import de.undercouch.gradle.tasks.download.Download\n",
        "import org.openapitools.generator.gradle.plugin.tasks.GenerateTask\n",
        "    alias(libs.plugins.openapi.generator)\n",
        "    // 本脚本用了它的 Download 任务类型 (downloadSpec), 必须自己声明.\n",
        "    alias(libs.plugins.undercouch.download)\n",
        'val generatedRoot = "generated/openapi"\n',
    ):
        text = replace_once(text, fragment, "")
    root = stage / "build.gradle.kts"
    root_text = replace_once(root.read_text("utf-8"), "    alias(libs.plugins.undercouch.download) apply false\n", "")
    # A local developer may verify with a hardlinked copy. Replacing a file
    # preserves the original checkout and any independent stage that shares it.
    for path, content in ((script, text), (root, root_text)):
        temp = path.with_name(path.name + ".jimi-stage-tmp")
        temp.write_text(content, "utf-8")
        temp.replace(path)


def configure_mobile_notices(stage):
    """Export notices from the shipping app graph, including its Android-only modules.

    AboutLibraries 15.0.4 otherwise visits each KMP compile/runtime classpath in
    :app:shared, including Desktop. Its collector reads the configuration's
    resolutionResult and dependency POMs; it does not build the shared AAR.
    """
    shared = stage / "app/shared/build.gradle.kts"
    app = stage / "app/android/build.gradle.kts"
    script = shared.read_text("utf-8")
    plugin = "    alias(libs.plugins.aboutlibraries)\n"
    script = replace_once(script, plugin, "")
    old_output = 'layout.buildDirectory.file("generated/aboutLibrariesExport/aboutlibraries.json")'
    output = 'rootProject.layout.buildDirectory.file("jimiMobileNotices/aboutlibraries.json")'
    script = replace_once(script, old_output, output)
    script = replace_once(script, 'dependsOn("exportLibraryDefinitions")', 'dependsOn(":app:android:exportLibraryDefinitions")')
    section = script.index("aboutLibraries {\n")
    end = script.index("// RESOURCES", section)
    about = script[section:end]
    script = script[:section] + script[end:]
    # In 15.0.4, collect.all uses substring filtering on configuration names.
    # Use the entire release RuntimeClasspath name to exclude compile-only and
    # test dependencies. Data from additional_libraries.json stays in resources.
    about = replace_once(about, "aboutLibraries {\n", '''aboutLibraries {
    collect {
        all.set(true)
        filterVariants.set(setOf("defaultReleaseRuntimeClasspath"))
    }
''')
    about = replace_once(about, "outputFile = aboutLibrariesExportedJson", "outputFile = " + output)
    android = replace_once(app.read_text("utf-8"), "plugins {\n", "plugins {\n" + plugin)
    for path, text in ((shared, script), (app, android.rstrip() + "\n\n" + about.rstrip() + "\n")):
        temp = path.with_name(path.name + ".jimi-stage-tmp")
        temp.write_text(text, "utf-8")
        temp.replace(path)


def configure_host(stage, version, build_number, target_sdk, dependencies):
    android = stage / "app/android"
    gradle_file = android / "build.gradle.kts"
    gradle = gradle_file.read_text("utf-8")
    replacements = {
        '            isMinifyEnabled = true': (
            '            isMinifyEnabled = true\n'
            f'            optimization.keepRules {{ ignoreFrom("{QUICKJS_MODULE}") }}'
        ),
        'applicationId = "me.him188.ani"': 'applicationId = "com.flet.jimi"',
        'versionCode = getIntProperty("android.version.code")': f'versionCode = {build_number}',
        'targetSdk = getIntProperty("android.compile.sdk")': f'targetSdk = {target_sdk}',
        'versionName = project.version.toString()': f'versionName = "{version}"',
        'useLegacyPackaging = true': 'useLegacyPackaging = true\n            pickFirsts.add("**/libc++_shared.so")',
        'abiFilters += archs': 'abiFilters += "arm64-v8a"',
        'isEnable = true': 'isEnable = false',
        '    signingConfigs {': '''    sourceSets.getByName("main").assets.srcDir("jimiRuntime/assets")
    sourceSets.getByName("main").jniLibs.srcDir("jimiRuntime/jniLibs")
    androidResources.noCompress += "zip"
    signingConfigs {
        System.getenv("FLET_ANDROID_SIGNING_KEY_STORE")?.let { path ->
            create("jimiRelease") {
                storeFile = file(path)
                storePassword = System.getenv("FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD")
                keyAlias = System.getenv("FLET_ANDROID_SIGNING_KEY_ALIAS")
                keyPassword = System.getenv("FLET_ANDROID_SIGNING_KEY_PASSWORD")
            }
        }''',
        'signingConfig = signingConfigs.findByName("release")': 'signingConfig = signingConfigs.findByName("jimiRelease")',
        '                *sharedAndroidProguardRules(),': '                *sharedAndroidProguardRules(),\n                file("jimi-proguard.pro"),',
        'dependencies {': '''dependencies {
    "defaultImplementation"(libs.androidx.media3.exoplayer)
    "defaultImplementation"(libs.androidx.media3.exoplayer.hls)
    "defaultImplementation"(libs.androidx.media3.ui)
''' + dependencies,
    }
    for old, new in replacements.items():
        gradle = replace_once(gradle, old, new)
    gradle += '''
androidComponents {
    beforeVariants { variant ->
        variant.enable = variant.name == "defaultRelease"
    }
}
tasks.matching { it.name == "processDefaultReleaseGoogleServices" }.configureEach { enabled = false }
tasks.matching { it.name == "packageDefaultRelease" || it.name == "signDefaultReleaseBundle" }.configureEach {
    doFirst {
        val keys = listOf("KEY_STORE", "KEY_STORE_PASSWORD", "KEY_ALIAS", "KEY_PASSWORD")
        check(keys.all { !System.getenv("FLET_ANDROID_SIGNING_" + it).isNullOrBlank() }) {
            "Full host release requires the existing JIMI signing identity."
        }
    }
}
'''
    gradle_file.write_text(gradle + "\n" + RELEASE_PARCELIZE, "utf-8")
    settings = stage / "settings.gradle.kts"
    text = replace_once(settings.read_text("utf-8"), "        mavenLocal()\n",
                        '        mavenLocal()\n        maven("https://storage.googleapis.com/download.flutter.io") { content { includeGroup("io.flutter") } }\n')
    settings.write_text(text, "utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", required=True, type=Path)
    parser.add_argument("--stage", required=True, type=Path)
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--build-number", required=True, type=int)
    args = parser.parse_args()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", args.version) or args.build_number < 1:
        parser.error("Invalid JIMI version or build number")
    stage = args.stage.resolve()
    original = args.upstream.resolve(strict=True)
    runtime = args.runtime.resolve(strict=True)
    if ROOT.is_relative_to(stage) or (stage.is_relative_to(ROOT) and not stage.is_relative_to((ROOT / "build/animeko-full").resolve())):
        parser.error("Stage inside build/animeko-full or a dedicated directory outside the JIMI repository")
    if any(stage.is_relative_to(p) or p.is_relative_to(stage) for p in (original, runtime)):
        parser.error("Use an independent empty directory outside the upstream source and runtime export")
    if stage.exists() and any(stage.iterdir()):
        parser.error("Staging directory must be empty")
    metadata = validate_runtime(runtime)
    if metadata["version"] != args.version or metadata["buildNumber"] != args.build_number:
        parser.error(f"Flutter exported {metadata['version']} (build {metadata['buildNumber']}), "
                     f"but this build requires {args.version} (build {args.build_number}). "
                     "Rerun the build command without --resume to refresh the export.")
    target_sdk = metadata.get("targetSdk")
    if not isinstance(target_sdk, int) or not 27 <= target_sdk <= 37:
        parser.error("Invalid Android target SDK in the JIMI Flutter release")
    stage.mkdir(parents=True, exist_ok=True)
    unpack_revision(original, stage)
    shell = ROOT / "build/flutter/android"
    prepare_host(original, stage, shell / "app/src/main")
    # Upstream's release CI stamps these two properties from the tag. The raw checkout
    # still identifies itself as a development snapshot; JIMI's APK version is separate.
    properties = stage / "gradle.properties"
    build_info = replace_once(properties.read_text("utf-8"), "version.name=4.9.0-dev", "version.name=6.4.1")
    properties.write_text(replace_once(build_info, "package.version=5.0.0", "package.version=6.4.1"), "utf-8")
    dependencies = install_flutter(runtime, stage / "app/android")
    configure_checked_in_api(stage)
    configure_host(stage, args.version, args.build_number, target_sdk, dependencies)
    configure_mobile_notices(stage)
    (stage / "app/android/jimi-proguard.pro").write_text(
        "\n".join([*metadata["proguard"].values(), QUICKJS_KEEP,
                   "-keep class io.flutter.plugins.GeneratedPluginRegistrant { *; }\n"]),
        "utf-8")
    licenses = stage / "app/android/jimiRuntime/assets/licenses"
    licenses.mkdir(parents=True)
    shutil.copyfile(stage / "LICENSE.txt", licenses / "Animeko-AGPL-3.0.txt")
    sdk = [line for line in (shell / "local.properties").read_text("utf-8").splitlines() if line.startswith("sdk.dir=")]
    if sdk:
        (stage / "local.properties").write_text(sdk[0] + "\n", "utf-8")
    print(f"Prepared JIMI + Animeko 6.4.1 Android sources at {stage}")


if __name__ == "__main__":
    main()
