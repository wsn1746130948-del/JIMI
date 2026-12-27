"""Prepare and check JIMI's Android host with upstream Animeko. Default tasks do not create an APK."""
import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from build_apk import verify_apk
from jimi_update_protocol import android_manifest_fingerprint
from tools.animeko_full.prepare import MUSIC_PERMISSIONS, MUSIC_SERVICE, validate_music_assets, validate_runtime

ARM = "arm64-v8a"
TAG = "v6.4.1"
RELEASE = ":app:android:"
COMPILE = [RELEASE + task for task in (
    "compileDefaultReleaseJavaWithJavac", "processDefaultReleaseMainManifest",
    "checkDefaultReleaseDuplicateClasses", "mergeDefaultReleaseNativeLibs",
    "mergeDefaultReleaseJavaResource", "mergeDefaultReleaseAssets",
)]


def host_recipe_digest():
    # The player sources, manifests and Gradle configuration are generated from these inputs.
    # Exclude Python caches and other local by-products from the fingerprint.
    digest = hashlib.sha256()
    for path in sorted(HERE.rglob("*")):
        if path.suffix in (".py", ".kt", ".java", ".gradle", ".pro", ".xml"):
            digest.update(path.relative_to(HERE).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def run(command, cwd, env):
    subprocess.run([os.fspath(arg) for arg in command], cwd=cwd, env=env, check=True)


def gradle_env(env, jdk):
    if jdk is None:
        return env
    jdk = jdk.resolve(strict=True)
    java = "java.exe" if os.name == "nt" else "java"
    if not (jdk / "bin" / java).is_file():
        raise ValueError(f"No Java executable under {jdk}")
    return dict(env, JAVA_HOME=str(jdk), PATH=str(jdk / "bin") + os.pathsep + env.get("PATH", ""))


def verify_full_apk(apk):
    verify_apk(apk, architectures=(ARM,))
    with ZipFile(apk) as archive:
        validate_music_assets(archive)
        if not archive.getinfo("assets/flutter_assets/NOTICES.Z").file_size:
            raise ValueError("Missing Flutter license notices")
        license_text = archive.read("assets/licenses/Animeko-AGPL-3.0.txt")
        if b"GNU AFFERO GENERAL PUBLIC LICENSE" not in license_text:
            raise ValueError("Missing Animeko license")
        for name in ("libapp.so", "libanitorrent.so", "libtorrent-rasterbar.so",
                     "libjimi_sherpa.so", "libonnxruntime.so", "libonnxruntime4j_jni.so"):
            if archive.getinfo(f"lib/{ARM}/{name}").file_size == 0:
                raise ValueError(f"Empty native library: {name}")
        manifest = android_manifest_fingerprint(archive.read("AndroidManifest.xml"))
    prefix = b"JIMI-AXML-SEMANTICS-1\0"
    if not manifest.startswith(prefix):
        raise ValueError("Invalid compiled manifest")
    components = {}
    permissions = set()
    for event in json.loads(manifest[len(prefix):]):
        if event[0] == 0x102 and event[2] in ("activity", "activity-alias", "service", "provider", "uses-permission"):
            attrs = {a[1]: a[4][1] for a in event[3] if a[0] == "http://schemas.android.com/apk/res/android"}
            if event[2] == "uses-permission":
                permissions.add(attrs.get("name"))
                continue
            components[attrs.get("name")] = attrs
    media = components.get(MUSIC_SERVICE, {})
    # FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK is 0x02 in compiled Android XML.
    if (not MUSIC_PERMISSIONS <= permissions or media.get("exported") != 0 or "process" in media
            or media.get("foregroundServiceType") != 2 or not media.get("stopWithTask")):
        raise ValueError("Missing or exposed JIMI background music service in the final APK")
    alias = components.get("com.jimi.oxygen.animeko.FullAnimekoActivity", {})
    direct = components.get("com.jimi.liquidglass.AnimePlayerActivity", {})
    if direct.get("exported") != 0 or "process" in direct or "targetActivity" in direct:
        raise ValueError("The private direct HTTPS player is missing or exposed")
    target = components.get(alias.get("targetActivity"), {})
    if target.get("process") != ":jimi_animeko" or target.get("exported") != 0 or alias.get("exported") != 0:
        raise ValueError("The private Animeko player entry is missing or exposed")
    resources = components.get("org.jetbrains.compose.resources.AndroidContextProvider", {})
    if resources.get("process") != target["process"] or resources.get("exported") != 0:
        raise ValueError("Animeko Compose resources must initialize privately in the player UI process")
    for service in ("AniTorrentServiceApiDefault", "AniTorrentServiceApi34"):
        name = "me.him188.ani.app.domain.torrent.service." + service
        entry = components.get(name, {})
        if entry.get("process") != ":animeko_torrent_service" or entry.get("exported") != 0:
            raise ValueError(f"Missing or exposed same-package BT service: {name}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, default=ROOT / "build/animeko-full",
                        help="Intermediate build directory (default: build/animeko-full)")
    parser.add_argument("--version", required=True)
    parser.add_argument("--build-number", required=True, type=int)
    parser.add_argument("--upstream", type=Path, help="Existing clean v6.4.1 checkout; otherwise fetch the official tag")
    parser.add_argument("--flutter-jdk", type=Path, help="JDK for the existing Flet shell")
    parser.add_argument("--animeko-jdk", type=Path, help="JetBrains JDK 21 for the upstream Gradle build")
    parser.add_argument("--proxy-port", type=int)
    parser.add_argument("--resume", action="store_true", help="Retry Gradle against the already prepared sources")
    parser.add_argument("--apk", action="store_true", help="Build and verify a signed APK with the existing JIMI key")
    args = parser.parse_args(argv)
    work = args.work.resolve()
    if ROOT.is_relative_to(work) or (work.is_relative_to(ROOT) and not work.is_relative_to((ROOT / "build/animeko-full").resolve())):
        parser.error("Use build/animeko-full or a dedicated directory outside the repository")
    if os.name == "nt" and not str(work).isascii():
        parser.error(r"Android aapt2 on Windows needs an ASCII build path. For example use --work D:\jimi-build\animeko")
    if args.build_number < 1 or (args.proxy_port is not None and not 1 <= args.proxy_port <= 65535):
        parser.error("Invalid build number or proxy port")
    host = work / "host"
    wrapper = "gradlew.bat" if os.name == "nt" else "gradlew"
    marker = work / "jimi-prepared.json"
    release = {"version": args.version, "build_number": args.build_number, "upstream": TAG,
               "recipe": host_recipe_digest()}
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    if args.proxy_port:
        port = str(args.proxy_port)
        env.update(HTTP_PROXY="http://127.0.0.1:" + port, HTTPS_PROXY="http://127.0.0.1:" + port)
        proxy = " ".join(f"-D{scheme}.proxyHost=127.0.0.1 -D{scheme}.proxyPort={port}" for scheme in ("http", "https"))
        env["GRADLE_OPTS"] = (env.get("GRADLE_OPTS", "") + " " + proxy).strip()
    if args.resume:
        if not marker.is_file() or json.loads(marker.read_text("utf-8")) != release or not (host / wrapper).is_file():
            parser.error("No matching prepared host for this version and native integration")
        if args.apk:
            validate_runtime(work / "flutter-runtime")
    else:
        if host.exists() and any(host.iterdir()):
            parser.error("Use --resume for the same prepared code, or a new --work directory for changed sources")
        work.mkdir(parents=True, exist_ok=True)
        upstream = args.upstream.resolve(strict=True) if args.upstream else work / "animeko"
        if not upstream.exists():
            run(["git", "clone", "--depth", "1", "--branch", TAG, "https://github.com/open-ani/animeko.git", upstream], work, env)
        flutter = gradle_env(env, args.flutter_jdk)
        flutter.update(SERIOUS_PYTHON_APP=str(ROOT / "build/python-app"),
                       SERIOUS_PYTHON_SITE_PACKAGES=str(ROOT / "build/site-packages"))
        version = ["--version", args.version, "--build-number", str(args.build_number)]
        run([sys.executable, HERE / "stage_flutter.py", *version], ROOT, flutter)
        android = ROOT / "build/flutter/android"
        runtime = work / "flutter-runtime"
        run([android / wrapper, "--console=plain", "-I", HERE / "export_flutter.gradle",
             "-PjimiFullRuntimeDir=" + str(runtime), "-Ptarget-platform=android-arm64",
             ":app:exportJimiOxygenRuntime"], android, flutter)
        run([sys.executable, HERE / "prepare.py", "--upstream", upstream, "--stage", host,
             "--runtime", runtime, *version], ROOT, env)
        marker.write_text(json.dumps(release), "utf-8")
    tasks = [RELEASE + "assembleDefaultRelease"] if args.apk else COMPILE
    engine_env = gradle_env(env.copy(), args.animeko_jdk)
    if "GRADLE_USER_HOME" not in engine_env:
        engine_env["GRADLE_USER_HOME"] = str(work / "gradle-cache")
        old_cache = Path.home() / ".gradle/caches"
        if (old_cache / "modules-2").is_dir():
            engine_env.setdefault("GRADLE_RO_DEP_CACHE", str(old_cache))
    run([host / wrapper, "--console=plain", "--configure-on-demand", "-Pani.android.abis=" + ARM, *tasks],
        host, engine_env)
    if args.apk:
        output = host / "app/android/build/outputs/apk/default/release"
        apks = list(output.glob("*.apk"))
        if len(apks) != 1:
            raise ValueError(f"Expected one signed arm64 APK in {output}, got {len(apks)}")
        verify_full_apk(apks[0])
        destination = ROOT / "build/apk/JIMI.apk"
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(".apk.tmp")
        shutil.copyfile(apks[0], temporary)
        temporary.replace(destination)
        with destination.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha1").hexdigest()
        destination.with_suffix(".apk.sha1").write_text(checksum, "ascii")
        print(f"Verified JIMI APK: {destination}")


if __name__ == "__main__":
    main()
