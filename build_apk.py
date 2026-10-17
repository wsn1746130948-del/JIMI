"""Build JIMI with exact exclusions, then validate it for update publishing.

python build_apk.py --version 0.5.7 --build-number 23
python build_apk.py --check-only
No APK is built in check-only mode. No signing keys are generated or changed.
"""

from __future__ import annotations

import argparse
import fnmatch
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import zipfile

from jimi_update_protocol import MAX_FILE_SIZE, apk_inventory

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
    result = apk_inventory(path)
    if not result["files"]:
        raise ValueError("APK is missing files required for automatic hot updates")
    return result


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
