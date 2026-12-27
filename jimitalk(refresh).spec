# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import os
import re
from PyInstaller.utils.win32.versioninfo import FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo

# PySide6 分析钩子负责 QtWebEngineProcess、Qt WebEngine 资源与语言包。
# 小功能验签只需要公开信任文件。不收集应用数据目录或更新私钥。
root = Path(SPECPATH)
entry = root / "jimitalk(refresh).py"
display_version = re.search(r'^BUILTIN_APP_VERSION = "([0-9]+\.[0-9]+\.[0-9]+)"$', entry.read_text(encoding="utf-8"), re.M)[1]
file_version = tuple(map(int, display_version.split("."))) + (0,)
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=file_version, prodvers=file_version, OS=0x40004, fileType=1),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("FileDescription", "JIMI Refresh"),
            StringStruct("ProductName", "JIMI Refresh"),
            StringStruct("FileVersion", display_version),
            StringStruct("ProductVersion", display_version),
        ])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)
datas = [(str(root / "jimi_update_trust.json"), ".")]
hiddenimports = [
    "PySide6.QtWebChannel",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
]

def external_host_dependency(path):
    parts = str(path).replace("\\", "/").lower().split("/")
    return "dependencies" in parts and any(part.startswith("openai.codexprimaryruntime") for part in parts)


# PyInstaller searches PATH when collecting Windows imports. The build host's
# third-party ICU names collide with the Windows ICU used by the Qt wheel.
os.environ["PATH"] = os.pathsep.join(
    path for path in os.environ.get("PATH", "").split(os.pathsep) if path and not external_host_dependency(path)
)

a = Analysis(
    [str(entry)],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
if any(external_host_dependency(path) for _, path, _ in [*a.binaries, *a.datas]):
    raise ValueError("Windows client build collected DLLs from the host's isolated dependency directories")
a.binaries = [row for row in a.binaries if row[0].lower() != "icuuc.dll"]
pyz = PYZ(a.pure)

# 无控制台窗口的单文件程序；运行时业务数据应写外部数据目录，不能依赖临时解包目录保存。

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='jimitalk(refresh)',
    version=version_info,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
