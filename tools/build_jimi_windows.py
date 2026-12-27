"""Build a Windows JIMI release that includes the Animeko companion."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.animeko_desktop.prepare import BRIDGE_MARKER, BRIDGE_VERSION, PINNED_COMMIT, prepare


EXE = "jimitalk(refresh).exe"
SPEC = ROOT / "jimitalk(refresh).spec"
TRUST = ROOT / "jimi_update_trust.json"
COMPANION = "Animeko"
SOURCE_ARCHIVE = "Animeko-6.4.1-JIMI-source.tar.gz"
WINDOWS_MACHINES = {0x8664, 0xAA64}


def _pe_machine(path):
    with path.open("rb") as stream:
        dos = stream.read(64)
        if len(dos) != 64 or dos[:2] != b"MZ":
            raise ValueError(f"不是 Windows PE 文件：{path.name}")
        stream.seek(struct.unpack_from("<I", dos, 0x3C)[0])
        coff = stream.read(6)
        if len(coff) != 6 or coff[:4] != b"PE\0\0":
            raise ValueError(f"不是 Windows PE 文件：{path.name}")
        machine = struct.unpack_from("<H", coff, 4)[0]
        if machine not in WINDOWS_MACHINES:
            raise ValueError(f"不支持的 Windows 架构：{path.name}")
        return machine


def _files(root):
    """Do not follow links or junctions into another directory."""
    if root.is_symlink() or root.is_junction():
        raise ValueError(f"不能分发链接目录：{root}")
    paths = []
    for directory, dirs, filenames in os.walk(root):
        parent = Path(directory)
        for name in (*dirs, *filenames):
            path = parent / name
            if path.is_symlink() or path.is_junction():
                raise ValueError(f"分发目录包含链接：{path.relative_to(root)}")
        paths.extend(parent / name for name in filenames)
    return sorted(paths)


def verify_companion(path):
    _files(path)
    expected = ("Ani.exe", BRIDGE_MARKER, "LICENSE-Animeko.txt", "app/Ani.cfg",
                "runtime/bin/server/jvm.dll", "runtime/bin/jcef_helper.exe",
                "runtime/bin/libcef.dll", "runtime/bin/icudtl.dat", "runtime/bin/v8_context_snapshot.bin")
    missing = [entry for entry in expected if not (path / entry).is_file()]
    if missing or not any((path / "app").glob("*.jar")):
        detail = "，".join(missing) if missing else "app 中的运行库"
        raise ValueError("Animeko 应用镜像不完整，缺少 " + detail)
    with (path / BRIDGE_MARKER).open(encoding="ascii") as marker:
        bridge = marker.read(64).strip()
    if bridge != BRIDGE_VERSION:
        raise ValueError("Animeko 必须包含 JIMI 的 Windows 剧集跳转桥")
    if b"GNU AFFERO GENERAL PUBLIC LICENSE" not in (path / "LICENSE-Animeko.txt").read_bytes():
        raise ValueError("Animeko 授权文件无效")
    machine = _pe_machine(path / "Ani.exe")
    if machine != _pe_machine(path / "runtime/bin/server/jvm.dll"):
        raise ValueError("Animeko 程序与其 Java 运行时架构不一致")
    return machine


def verify_jimi_exe(path):
    from PyInstaller.archive.readers import ArchiveReadError, CArchiveReader

    machine = _pe_machine(path)
    try:
        archive = CArchiveReader(str(path))
        trust = archive.extract("jimi_update_trust.json")
    except (ArchiveReadError, KeyError) as exc:
        raise ValueError("Windows 主程序缺少 PyInstaller 资源或更新信任文件") from exc
    if trust != TRUST.read_bytes():
        raise ValueError("Windows 小功能验签公钥与项目中的公开信任文件不一致")
    members = {name.replace("\\", "/").lower().rsplit("/", 1)[-1] for name in archive.toc}
    if "icuuc.dll" in members:
        raise ValueError("Windows 主程序混入了第三方 ICU，可能导致 QtCore 无法加载")
    qt_files = ("qtwebenginewidgets.pyd", "qtwebengineprocess.exe", "qtwebengine_resources.pak")
    if not set(qt_files).issubset(members):
        raise ValueError("Windows 主程序缺少 Qt WebEngine 运行库或资源")
    return machine


def verify_upstream(path):
    commit = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
    if commit != PINNED_COMMIT:
        raise ValueError("Animeko 上游检出版本与 Windows 适配版本不一致")


def _check_environment():
    if sys.platform != "win32" or sys.version_info < (3, 12) or struct.calcsize("P") != 8:
        raise ValueError("请使用 Windows 64 位 Python 3.12 或更新版本打包")
    # The launcher uses QtWebEngine for signed mini apps. Flet is currently
    # imported by the shared weather module, including on Windows.
    modules = ("PyInstaller", "PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel",
               "cv2", "cryptography", "flet", "OpenSSL", "PIL", "pystray", "requests")
    missing = []
    for module in modules:
        try:
            if importlib.util.find_spec(module) is None:
                missing.append(module)
        except (ImportError, ValueError):
            missing.append(module)
    if missing:
        raise ValueError("请用当前 Python 安装 requirements-desktop.txt。缺少 " + "，".join(missing))
    value = json.loads(TRUST.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or set(value) != {"n", "e"}:
        raise ValueError("Windows 打包只能收集公开的更新信任文件")


def _create_archive(root, output):
    with ZipFile(output, "x", ZIP_DEFLATED, compresslevel=4) as archive:
        for path in _files(root):
            archive.write(path, path.relative_to(root).as_posix())


def _stage(upstream, image, desktop_exe, destination, work):
    if verify_companion(image) != verify_jimi_exe(desktop_exe):
        raise ValueError("JIMI 与 Animeko 必须针对同一 Windows 架构")
    destination.mkdir()
    shutil.copy2(desktop_exe, destination / EXE)
    shutil.copytree(image, destination / COMPANION)
    third_party = destination / "third-party"
    third_party.mkdir()
    source = work / "animeko-source"
    prepare(upstream, source)
    bridge_source = source / "jimi-windows-bridge"
    bridge_source.mkdir()
    for name in ("prepare.py", "JimiDesktopEpisodeBridge.kt", "README.md"):
        shutil.copyfile(ROOT / "tools" / "animeko_desktop" / name, bridge_source / name)
    # The fixed Git source includes relative links. Preserve them as links
    # rather than dereferencing them into the builder's filesystem.
    with tarfile.open(third_party / SOURCE_ARCHIVE, "x:gz", compresslevel=4, dereference=False) as archive:
        archive.add(source, arcname="Animeko-6.4.1-JIMI")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--animeko", type=Path, help="已经生成的 Animeko Windows 应用镜像")
    parser.add_argument("--upstream", type=Path, help="固定版本的 Animeko Git 检出目录")
    parser.add_argument("--desktop-exe", type=Path, help="已有的最新 JIMI 单文件 EXE。未提供则重新构建")
    parser.add_argument("--output", type=Path, help="新的发布目录，同时生成同名 ZIP")
    args = parser.parse_args(argv)
    if not args.check_only and not (args.animeko and args.upstream and args.output):
        parser.error("完整打包需要 --animeko、--upstream 和 --output")
    try:
        output = args.output.absolute() if args.output else None
        image = args.animeko.absolute() if args.animeko else None
        upstream = args.upstream.resolve(strict=True) if args.upstream else None
        desktop_exe = args.desktop_exe.resolve(strict=True) if args.desktop_exe else None
        if image is not None:
            verify_companion(image)
        if upstream is not None:
            verify_upstream(upstream)
        _check_environment()
        if desktop_exe is not None:
            verify_jimi_exe(desktop_exe)
        if args.check_only:
            print("Windows 构建环境及指定输入检查通过")
            return 0
        archive = output.with_name(output.name + ".zip")
        if output.exists() or archive.exists():
            raise ValueError("请使用新的发布目录，保留现有安装包")
        if output.resolve().is_relative_to(image.resolve()) or output.resolve().is_relative_to(upstream):
            raise ValueError("发布目录应独立于 Animeko 应用镜像和源码检出目录")
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".jimi-windows-", dir=output.parent) as temporary:
            work = Path(temporary)
            if desktop_exe is None:
                executable_dir = work / "pyinstaller"
                subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm",
                                "--workpath", str(work / "pyinstaller-work"),
                                "--distpath", str(executable_dir), str(SPEC)], cwd=ROOT, check=True)
                desktop_exe = executable_dir / EXE
            image_root = work / "release"
            _stage(upstream, image, desktop_exe, image_root, work)
            packed = work / "release.zip"
            _create_archive(image_root, packed)
            image_root.rename(output)
            packed.rename(archive)
        print(f"Windows 发布目录：{output}\nWindows 发布 ZIP：{archive}")
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Windows 打包检查失败：{exc}\n")


if __name__ == "__main__":
    sys.exit(main())
