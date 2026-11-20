"""Prepare the regular JIMI Android inputs for the full host without producing an APK."""
import argparse
import os
import re
import sys
from importlib.metadata import version
from pathlib import Path

from flet_cli.commands.build import Command
from flet_cli.commands.build_base import BaseBuildCommand, console
from rich.console import Group
from rich.live import Live

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import build_apk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--build-number", required=True, type=int)
    parser.add_argument("--proxy-port", type=int)
    args = parser.parse_args()
    if args.build_number < 1 or not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", args.version):
        parser.error("Invalid JIMI version or build number")
    if args.proxy_port is not None:
        if not 1 <= args.proxy_port <= 65535:
            parser.error("Invalid proxy port")
        os.environ.update(HTTP_PROXY=f"http://127.0.0.1:{args.proxy_port}",
                          HTTPS_PROXY=f"http://127.0.0.1:{args.proxy_port}")
    if version("flet-cli") != "0.86.5":
        parser.error("This source staging sequence requires flet-cli 0.86.5")
    if build_apk.missing_voice_model(ROOT):
        parser.error("The existing JIMI offline voice model is missing")
    os.chdir(ROOT)
    flags = build_apk.build_command(args.version, args.build_number,
                                    build_apk.packaging_exclusions(ROOT), ("arm64-v8a",))[4:]
    marker = ROOT / "build" / ".python-version"
    if marker.is_file():
        # Changing this version instructs Flet to wipe its entire build directory.
        bundled = marker.read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"3\.\d+", bundled):
            parser.error("Existing Flet build has an unrecognised Python version")
        flags += ["--python-version", bundled]
    flet_parser = argparse.ArgumentParser()
    command = Command(flet_parser)
    options = flet_parser.parse_args(flags)
    BaseBuildCommand.handle(command, options)
    command.status = console.status("Preparing JIMI Flutter sources")
    with Live(Group(command.status, command.progress), console=console) as command.live:
        command.initialize_command()
        command.validate_target_platform()
        command.validate_entry_point()
        command.setup_template_data()
        command.create_flutter_project()
        command.package_python_app()
        command.register_flutter_extensions()
        if command.create_flutter_project(second_pass=True):
            command.update_flutter_dependencies()
        command.customize_icons()
        command.customize_splash_images()
        # The custom Gradle export skips the normal Flutter build that writes
        # versionName and versionCode into android/local.properties.
        flutter_args = [command.flutter_exe]
        command.add_flutter_command_args(flutter_args)
        flutter_args.extend(["--config-only", "--no-pub", "--no-version-check", "--suppress-analytics"])
        result = command.run(flutter_args, cwd=str(command.flutter_dir), capture_output=False)
        if result.returncode:
            parser.exit(result.returncode, "Flutter could not configure the Android release.\n")
    print("Prepared JIMI Flutter project and Python payload.")


if __name__ == "__main__":
    main()
