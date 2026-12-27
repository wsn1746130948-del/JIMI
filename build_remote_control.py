"""Build the independent Android controller from a minimal source directory."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


# 维护入口见 docs/BUILD_TEST.md。--help 无副作用；--prepare-only 会写源码暂存目录，但不会调用 Flet。
# 管理端与聊天手机端的包标识、依赖和版本参数独立；CONFIG 的 0.1.0 是暂存元数据，不是下次发布号。
# 独立管理端使用最小白名单，和聊天手机端分开打包，避免把服务端数据或签名私钥复制进去。
ROOT = Path(__file__).resolve().parent
PROJECT = ROOT / "build" / "remote-control-source"
OUTPUT = ROOT / "build" / "remote-control-apk"
# 在仓库根目录运行能 import 成功，并不说明暂存后的独立应用也能找到模块。
# 新增依赖时从入口沿 import 核对客户端所需文件。例如画像详情需要共享的公开词表，
# 证书验证需要更新协议和公开信任文件。jimi_remote_admin 等后台实现留在服务器。
# 若修改这份清单，同步检查 test_remote_control_client 的独立目录断言。
CONTROLLER_FILES = ("jimi_remote_control.py", "jimi_remote_transport.py", "jimi_server_connection.py",
                    "jimi_update_protocol.py", "jimi_update_trust.json", "jimi_interest_catalog.py")
CONFIG = '''[project]
name = "jimi-remote-control"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = ["flet==0.86.5", "jimi-device-key==0.1.0"]

[tool.flet.dev_packages]
jimi-device-key = DEVICE_KEY_SOURCE

[tool.flet.app]
path = "."
module = "jimi_remote_control"
exclude = ["build", ".flet", "__pycache__", ".git", ".venv"]

[tool.flet.android]
target_arch = ["arm64-v8a"]

[tool.flet.android.gradle_properties]
# Pub cache and project can be on different Windows drives. Avoid Kotlin's
# cross-drive incremental-cache failure without disabling Gradle caching.
"kotlin.incremental" = "false"

# Current Android plugins generate bindings for JNI 1.1. The Flet 0.86.5
# template pins 1.0.0, which cannot compile those bindings. This override is
# confined to the standalone controller; JIMI's native renderer is separate.
[tool.flet.flutter.pubspec.dependency_overrides]
jni = "1.1.0"
'''


def prepare_project(source: Path = ROOT, destination: Path = PROJECT) -> Path:
    # 拒绝覆盖源码根目录/其祖先；已有构建目录出现非白名单文件时先报错，绝不顺手删除用户文件。
    # 本方法会覆盖 destination 中白名单内的副本；不要在生成目录修源码或放手工维护的文件。
    # 实际限制是「不得为源码或其祖先」，允许独立测试目录；默认位置才是 build/remote-control-source。
    from jimi_update_protocol import key_id
    destination = destination.resolve()
    source = source.resolve()
    if destination == source or source.is_relative_to(destination):
        raise ValueError("Build source must be a separate child directory")
    destination.mkdir(parents=True, exist_ok=True)
    allowed = {*CONTROLLER_FILES, "pyproject.toml", "build", ".flet", "__pycache__"}
    if any(child.name not in allowed for child in destination.iterdir()):
        raise ValueError("Unexpected files in the controller build directory; use a clean separate folder")
    # Validate the public-only trust file before copying anything into the build.
    key_id(json.loads((source / "jimi_update_trust.json").read_text(encoding="utf-8")))
    native = source / "extensions" / "jimi-device-key"
    if not (native / "pyproject.toml").is_file():
        raise ValueError("Missing the Android administrator device-key extension")
    for name in CONTROLLER_FILES:
        shutil.copy2(source / name, destination / name)
    # dev_packages 指向原始扩展的绝对路径，不能只复制暂存目录到别处后假定设备密钥扩展仍可用。
    (destination / "pyproject.toml").write_text(
        CONFIG.replace("DEVICE_KEY_SOURCE", json.dumps(native.as_posix(), ensure_ascii=False)), encoding="utf-8")
    return destination


def main(argv=None) -> int:
    # prepare-only 只准备源码，只有明确版本/构建号才能继续构建；Python 与 Gradle 共用代理端口。
    # 与聊天端允许预发布后缀不同，这里的版本正则只接受 x.y.z；不要合并两套 CLI 语义。
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version")
    parser.add_argument("--build-number", type=int)
    parser.add_argument("--proxy-port", type=int, default=7897)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.proxy_port <= 65535:
        parser.error("--proxy-port must be between 1 and 65535")
    if not args.prepare_only and (not args.version or not re.fullmatch(r"\d+\.\d+\.\d+", args.version)
                                  or args.build_number is None or args.build_number < 1):
        parser.error("Specify --version x.y.z and a positive --build-number")
    try:
        project = prepare_project()
    except (OSError, ValueError) as exc:
        print(f"Unable to prepare controller source: {exc}", file=sys.stderr)
        return 1
    print(f"Standalone controller source: {project}")
    if args.prepare_only:
        print("Prepared source only. No APK build was started.")
        return 0
    env = os.environ.copy()
    env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    proxy = f"http://127.0.0.1:{args.proxy_port}"
    env.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy)
    env["GRADLE_OPTS"] = (
        f"-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort={args.proxy_port} "
        f"-Dhttps.proxyHost=127.0.0.1 -Dhttps.proxyPort={args.proxy_port}")
    command = [sys.executable, "-m", "flet.cli", "build", "apk", "-v",
               "--no-rich-output", "--skip-flutter-doctor",
               "--module-name", "jimi_remote_control.py", "--project", "remotecontrol",
               "--org", "com.jimi", "--bundle-id", "com.jimi.remotecontrol",
               "--product", "JIMI Remote Control",
               "--artifact", "JIMI-Remote-Control", "--build-version", args.version,
               "--build-number", str(args.build_number), "--arch", "arm64-v8a",
               "--output", str(OUTPUT)]
    # 本脚本返回 Flet 退出码，未调用聊天 APK 的 verify_apk；那套 REQUIRED_APP_FILES 不适用管理端。
    # 即使构建成功也没有安装或发布。后续验收应使用此独立 bundle-id 和设备配对流程。
    return subprocess.run(command, cwd=project, env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
