"""Build JIMI with exact exclusions, then validate it for update publishing.

python build_apk.py --version 0.5.7 --build-number 23
python build_apk.py --version 0.5.7 --build-number 23 --universal
python build_apk.py --check-only
ARM64 phone builds are the default; --universal keeps older-device support.
No APK is built in check-only mode. No signing keys are generated or changed.
"""

from __future__ import annotations

import argparse
import fnmatch
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import zipfile

from jimi_update_protocol import MAX_FILE_SIZE, android_manifest_fingerprint, apk_inventory

# 此模块导入不会开始构建；main 只有显式传版本/构建号且未选 check-only 才调用 Flet。
ROOT = Path(__file__).resolve().parent
ANDROID_ARCHITECTURES = ("arm64-v8a", "armeabi-v7a", "x86_64")
DEFAULT_ARCHITECTURES = ("arm64-v8a",)
EXCLUDE_PATTERNS = (
    "*.md", "*.spec", "*before*", "jimitalk(refresh)*", "*.log",
    "*.pem", "*.key", "*.jks", "*.keystore", ".env*",
    "*.db", "*.sqlite", "*.sqlite3", "*_db.json", "*credentials*",
    "*token*.json", "*cache*.json", "*settings*.json", "*history*.json",
    "*profiles*.json", "*uids*.json", "*.apk", "*.aab", "*.exe", "plus_payment_code.*",
)
REQUIRED_APP_FILES = (
    "jimitalk_phone.py", "jimi_liquid_ui.py", "jimi_millennium_ui.py",
    "jimi_modern_ui.py", "jimi_ui_picker.py", "jimi_update_boot.py",
    "jimi_update_client.py", "jimi_update_protocol.py",
    "jimi_functions_ui.py", "jimi_functions_client.py", "jimi_functions_protocol.py",
    "jimi_function_access.py", "jimi_function_effects.py", "jimi_ai_attachments.py",
    "jimi_feature_flags.py", "jimi_feature_flags_ui.py",
    "jimi_chat_composer.py", "jimi_chat_media.py",
    "jimi_storage_cleanup.py", "jimi_storage_ui.py", "jimi_server_connection.py",
    "jimi_browser.py", "jimi_compose_ui.py", "jimi_ai.py", "jimi_plus_ui.py", "jimi_group_assistant_ui.py",
    "jimi_background_messages.py", "jimi_private_chat_ui.py", "jimi_ban_appeals_ui.py", "jimi_feedback_ui.py", "jimi_feedback_log.py",
    "jimi_update_trust.json", "pyproject.toml",
)


def packaging_exclusions(root: Path) -> list[str]:
    # 先合并项目排除项再展开根目录通配符，保留必需手机模块，并阻断私钥/账号库/构建产物打包。
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    excluded = set(config["tool"]["flet"]["app"].get("exclude", []))
    # CLI --exclude overrides the TOML list. Merge first and expand patterns
    # ourselves; serious_python compares each argument to a literal path.
    excluded.update({"extensions", "previews", "build", "build_apk.py", "assets/app_icons",
                     "jimi_feature_flags_server.py", "jimi_chat_media_server.py", "mobile_features.json",
                     "ai_services_db.json", "ai_services", "ai_question_counts", "plus_state", "plus_payment_code.bin",
                     "jimi_group_assistant.py", "jimi_server_runtime.py", "jimi_remote_admin.py",
                     "jimi_ban_appeals_server.py", "jimi_private_relay.py", "bans_db.json",
                     "jimi_feedback_server.py", "jimi_feedback_admin.py", "feedback.sqlite3",
                     "feedback.sqlite3-journal", "feedback.sqlite3-shm", "feedback.sqlite3-wal",
                     "feedback-diagnostics.sqlite3", "feedback-diagnostics.sqlite3-journal",
                     "feedback-diagnostics.sqlite3-shm", "feedback-diagnostics.sqlite3-wal",
                     "jimi_background_inbox.py", "background_messages.sqlite3", "background_messages.sqlite3-journal",
                     "background_messages.sqlite3-wal", "background_messages.sqlite3-shm",
                     "jimi_remote_control.py", "jimi_remote_actions.py", "jimi_remote_accounts.py", "jimi_remote_transport.py",
                     "build_remote_control.py", "remote_admin_settings.json", "remote_admin_accounts.sqlite3", "remote_admin_accounts.sqlite3-journal", "remote-admin-tls.pem", "logs"})
    for child in root.iterdir():
        if any(fnmatch.fnmatchcase(child.name.lower(), pattern) for pattern in EXCLUDE_PATTERNS):
            excluded.add(child.name)
    for name in REQUIRED_APP_FILES:
        if name in excluded or not (root / name).is_file():
            raise ValueError(f"Required app file missing or excluded: {name}")
    if "assets" in excluded or not (root / "assets").is_dir():
        raise ValueError("Required assets directory missing or excluded")
    for name in excluded:
        if any(char in name for char in "*?[,\r\n"):
            raise ValueError(f"Exclusion must be a literal path without commas: {name}")
    return sorted(excluded)


def target_architectures(root: Path, requested: list[str] | None = None) -> tuple[str, ...]:
    # 显式参数优先于项目默认值；去重但保留顺序，校验产物时要求 ABI 集合完全一致。
    if requested is None:
        config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        requested = config.get("tool", {}).get("flet", {}).get("android", {}).get(
            "target_arch", list(DEFAULT_ARCHITECTURES)
        )
    if isinstance(requested, str):
        requested = [requested]
    if (not isinstance(requested, (list, tuple)) or not requested
            or any(arch not in ANDROID_ARCHITECTURES for arch in requested)):
        raise ValueError("Android architectures must contain only: "
                         + ", ".join(ANDROID_ARCHITECTURES))
    return tuple(dict.fromkeys(requested))


def verify_apk_architectures(apk: zipfile.ZipFile, expected: tuple[str, ...]) -> None:
    # Catch a stale universal build rather than silently publishing a large APK.
    found = {parts[1] for name in apk.namelist()
             if len(parts := name.split("/")) == 3
             and parts[0] == "lib" and parts[2].endswith(".so")}
    if found != set(expected):
        raise ValueError(
            f"APK architectures differ from requested targets: expected {', '.join(expected)}; "
            f"found {', '.join(sorted(found)) or 'none'}"
        )
    names = set(apk.namelist())
    for arch in expected:
        if f"lib/{arch}/libflutter.so" not in names:
            raise ValueError(f"APK is missing the Flutter runtime for {arch}")


def verify_apk(path: Path, *, architectures: tuple[str, ...] | None = None) -> dict:
    # 打包成功不等于可发布：继续检查内嵌源码、原生活动声明与更新清单，避免分发不可启动 APK。
    # Explain leaked build files before the publisher's size-limit exception.
    with zipfile.ZipFile(path) as apk:
        data = apk.read("assets/app.zip")
        with zipfile.ZipFile(io.BytesIO(data)) as app:
            names = set(app.namelist())
            for member in app.infolist():
                if member.filename.startswith("assets/app_icons/"):
                    raise ValueError(f"Duplicate launcher source leaked into APK: {member.filename}")
                if (member.filename in {"jimi_feedback_server.py", "jimi_feedback_admin.py", "feedback.sqlite3"}
                        or member.filename.startswith(("feedback.sqlite3-", "feedback-diagnostics.sqlite3"))):
                    raise ValueError(f"Private feedback file leaked into APK: {member.filename}")
                if (member.filename in {"jimi_ban_appeals_server.py", "bans_db.json"}
                        or member.filename.startswith("bans_db.json.history-backup-")):
                    raise ValueError(f"Server appeal file leaked into APK: {member.filename}")
                if (member.filename == "ai_services_db.json" or member.filename.startswith("plus_payment_code.")
                        or member.filename.startswith(("ai_services/", "ai_question_counts/", "plus_state/"))):
                    raise ValueError(f"Private AI configuration leaked into APK: {member.filename}")
                if member.filename in {"jimi_group_assistant.py", "jimi_private_relay.py"} or member.filename.startswith(("extensions/", "previews/", "tests/")):
                    raise ValueError(f"Build/source directory leaked into APK: {member.filename}")
                if member.file_size > MAX_FILE_SIZE:
                    raise ValueError(
                        f"APK app file exceeds {MAX_FILE_SIZE // (1024 * 1024)} MiB: "
                        f"{member.filename} ({member.file_size:,} bytes)"
                    )
            for name in REQUIRED_APP_FILES:
                if name not in names:
                    raise ValueError(f"Required app file missing from APK: {name}")
        verify_native_browser_manifest(apk.read("AndroidManifest.xml"))
        if architectures is not None:
            verify_apk_architectures(apk, architectures)
    result = apk_inventory(path)
    if not result["files"]:
        raise ValueError("APK is missing files required for automatic hot updates")
    return result


def verify_native_browser_manifest(data: bytes) -> None:
    """Inspect the final compiled manifest, not the plugin's source manifest.

    KMP can compile the browser class while omitting an incorrectly mapped
    Android manifest. Source-file checks and Python inventory cannot detect it.
    The existing bounded AXML parser preserves activity/attribute semantics.
    """
    prefix = b"JIMI-AXML-SEMANTICS-1\0"
    canonical = android_manifest_fingerprint(data)
    if canonical == data or not canonical.startswith(prefix):
        raise ValueError("Cannot verify native browser: invalid compiled Android manifest")
    events = json.loads(canonical[len(prefix):])
    android = "http://schemas.android.com/apk/res/android"
    attribute_ids = {"name": 0x01010003, "enabled": 0x0101000E,
                     "exported": 0x01010010, "theme": 0x01010000}

    def android_value(attrs: list, name: str):
        return next((attr[4] for attr in attrs
                     if attr[:3] == [android, name, attribute_ids[name]]), None)

    def enabled(attrs: list) -> bool:
        value = android_value(attrs, "enabled")
        return value is None or (value[0] == 0x12 and value[1] != 0)

    package = ""
    path = []
    application_enabled = False
    found = 0
    for event in events:
        if event[0] == 0x102:
            _, namespace, name, attrs, _ = event
            if not path:
                package = next((attr[4][1] for attr in attrs
                                if attr[:2] == [None, "package"] and attr[4][0] == 3), "")
            if namespace is None and path == [(None, "manifest")] and name == "application":
                application_enabled = enabled(attrs)
            if (namespace is None and name == "activity"
                    and path == [(None, "manifest"), (None, "application")]):
                value = android_value(attrs, "name")
                activity = value[1] if value is not None and value[0] == 3 else ""
                if activity.startswith("."):
                    activity = package + activity
                elif activity and "." not in activity:
                    activity = package + "." + activity
                if activity == "com.jimi.liquidglass.NativeBrowserActivity":
                    found += 1
                    theme = android_value(attrs, "theme")
                    if (not application_enabled or not enabled(attrs)
                            or android_value(attrs, "exported") != [0x12, 0]
                            or theme is None or theme[0] != 1 or theme[1] == 0):
                        raise ValueError("NativeBrowserActivity must be enabled, non-exported and have a compiled theme")
            path.append((namespace, name))
        elif event[0] == 0x103:
            path.pop()
    if found != 1:
        raise ValueError("APK is missing a unique NativeBrowserActivity application/activity declaration; check Android source-set mapping")


def build_command(version: str, build_number: int, excluded: list[str],
                  architectures: tuple[str, ...] = DEFAULT_ARCHITECTURES) -> list[str]:
    # Use the CLI belonging to this Python environment, not a different PATH flet.
    return [
        sys.executable, "-m", "flet.cli", "build", "apk", "-v",
        "--no-rich-output", "--skip-flutter-doctor",
        "--module-name", "jimitalk_phone.py", "--project", "jimi",
        "--org", "com.flet", "--product", "JIMI", "--artifact", "JIMI",
        "--build-version", version, "--build-number", str(build_number),
        "--arch", *architectures,
        "--exclude", *excluded,
    ]


def main(argv: list[str] | None = None) -> int:
    # Python 下载与 Gradle 使用相同代理；仅检查模式在创建子进程之前返回，不生成或发布 APK。
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version")
    parser.add_argument("--build-number", type=int)
    parser.add_argument("--proxy-port", type=int, default=7897)
    parser.add_argument("--check-only", action="store_true")
    targets = parser.add_mutually_exclusive_group()
    targets.add_argument("--arch", nargs="+", choices=ANDROID_ARCHITECTURES,
                         help="Android CPU targets; default: project ARM64 phone configuration")
    targets.add_argument("--universal", action="store_true",
                         help="Include ARM64, 32-bit ARM and x86_64 compatibility runtimes")
    args = parser.parse_args(argv)
    if not 1 <= args.proxy_port <= 65535:
        parser.error("--proxy-port must be between 1 and 65535")
    if not args.check_only:
        if not args.version or not re.fullmatch(r"\d+\.\d+\.\d+(?:-[\w.-]+)?", args.version):
            parser.error("--version must be specified, for example 0.5.7")
        if args.build_number is None or args.build_number <= 0:
            parser.error("--build-number must be a positive integer")
    try:
        excluded = packaging_exclusions(ROOT)
        architectures = target_architectures(
            ROOT, list(ANDROID_ARCHITECTURES) if args.universal else args.arch
        )
        print("Android architectures:", ", ".join(architectures), flush=True)
        print("Exact packaging exclusions:", ", ".join(excluded), flush=True)
        if args.check_only:
            print("Packaging configuration checked. No build was started.")
            return 0
        env = os.environ.copy()
        env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        proxy = f"http://127.0.0.1:{args.proxy_port}"
        env.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy)
        env["GRADLE_OPTS"] = (
            f"-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort={args.proxy_port} "
            f"-Dhttps.proxyHost=127.0.0.1 -Dhttps.proxyPort={args.proxy_port}"
        )
        command = build_command(args.version, args.build_number, excluded, architectures)
        print(subprocess.list2cmdline(command), flush=True)
        completed = subprocess.run(command, cwd=ROOT, env=env, check=False)
        if completed.returncode:
            return completed.returncode
        apk = ROOT / "build" / "apk" / "JIMI.apk"
        result = verify_apk(apk, architectures=architectures)
        print(f"Update inventory passed: {apk} ({result['size'] / 1024 / 1024:.1f} MiB)")
        print("APK is ready for the existing update publisher. Nothing has been published.")
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        print(f"APK packaging check failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
