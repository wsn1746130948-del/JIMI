"""Build JIMI with exact exclusions, then validate it for update publishing.

python build_apk.py --version 0.5.7 --build-number 23
python build_apk.py --check-only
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

ROOT = Path(__file__).resolve().parent
EXCLUDE_PATTERNS = (
    "*.md", "*.spec", "*before*", "jimitalk(refresh)*", "*.log",
    "*.pem", "*.key", "*.jks", "*.keystore", ".env*",
    "*.db", "*.sqlite", "*.sqlite3", "*_db.json", "*credentials*",
    "*token*.json", "*cache*.json", "*settings*.json", "*history*.json",
    "*profiles*.json", "*uids*.json", "*.apk", "*.aab", "*.exe",
)
REQUIRED_APP_FILES = (
    "jimitalk_phone.py", "jimi_liquid_ui.py", "jimi_millennium_ui.py",
    "jimi_modern_ui.py", "jimi_ui_picker.py", "jimi_update_boot.py",
    "jimi_update_client.py", "jimi_update_protocol.py",
    "jimi_storage_cleanup.py", "jimi_storage_ui.py",
    "jimi_browser.py", "jimi_compose_ui.py",
    "jimi_update_trust.json", "pyproject.toml",
)


def packaging_exclusions(root: Path) -> list[str]:
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    excluded = set(config["tool"]["flet"]["app"].get("exclude", []))
    # CLI --exclude overrides the TOML list. Merge first and expand patterns
    # ourselves; serious_python compares each argument to a literal path.
    excluded.update({"extensions", "previews", "build", "build_apk.py"})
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


def verify_apk(path: Path) -> dict:
    # Explain leaked build files before the publisher's size-limit exception.
    with zipfile.ZipFile(path) as apk:
        data = apk.read("assets/app.zip")
        with zipfile.ZipFile(io.BytesIO(data)) as app:
            names = set(app.namelist())
            for member in app.infolist():
                if member.filename.startswith(("extensions/", "previews/", "tests/")):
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


def build_command(version: str, build_number: int, excluded: list[str]) -> list[str]:
    # Use the CLI belonging to this Python environment, not a different PATH flet.
    return [
        sys.executable, "-m", "flet.cli", "build", "apk", "-v",
        "--no-rich-output", "--skip-flutter-doctor",
        "--module-name", "jimitalk_phone.py", "--project", "jimi",
        "--org", "com.flet", "--product", "JIMI", "--artifact", "JIMI",
        "--build-version", version, "--build-number", str(build_number),
        "--exclude", *excluded,
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version")
    parser.add_argument("--build-number", type=int)
    parser.add_argument("--proxy-port", type=int, default=7897)
    parser.add_argument("--check-only", action="store_true")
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
        command = build_command(args.version, args.build_number, excluded)
        print(subprocess.list2cmdline(command), flush=True)
        completed = subprocess.run(command, cwd=ROOT, env=env, check=False)
        if completed.returncode:
            return completed.returncode
        apk = ROOT / "build" / "apk" / "JIMI.apk"
        result = verify_apk(apk)
        print(f"Update inventory passed: {apk} ({result['size'] / 1024 / 1024:.1f} MiB)")
        print("APK is ready for the existing update publisher. Nothing has been published.")
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        print(f"APK packaging check failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
