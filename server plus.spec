# -*- mode: python ; coding: utf-8 -*-
from importlib.metadata import distribution
from pathlib import Path
import runpy

from PyInstaller.utils.hooks import collect_all, collect_data_files

# 另一历史服务端产物名称，仍以 123.py 为入口；不自动替换为其他 spec，避免改变既有打包选择。
# customtkinter 资源由依赖钩子收集，本配置不应收集服务端运行数据库或任何签名私钥。

datas = []
binaries = []
hiddenimports = []
tmp_ret = collect_all('customtkinter')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
datas += collect_data_files("imageio_ffmpeg", includes=["binaries/*"])

# This one-file server carries its own Word converter; the remote phone needs no font or tool.
root = Path(SPECPATH)
fonts = runpy.run_path(str(root / "tools/policy_doc/prepare_fonts.py"))["prepare_fonts"](offline=True)
datas.extend((str(path), "fonts") for path in fonts)
converter = root / "build/server-package-deps/jimi_word_converter"
for name in ("doc2x.exe", "LICENSE.txt", "NOTICE.txt"):
    path = converter / name
    if not path.is_file():
        raise ValueError(f"Missing {path}. Run python tools/policy_doc/prepare.py before packaging.")
    # DATA preserves this managed PE verbatim. All required assemblies
    # other than Windows .NET Framework are compiled into doc2x itself.
    datas.append((str(path), "jimi_word_converter"))

datas += collect_data_files("reportlab", includes=["fonts/Vera*.ttf", "fonts/bitstream-vera-license.txt"])
reportlab_dist = distribution("reportlab")
reportlab_license, = (file for file in reportlab_dist.files if file.as_posix().endswith(".dist-info/licenses/LICENSE"))
datas.append((str(reportlab_dist.locate_file(reportlab_license)), "licenses/reportlab"))


a = Analysis(
    ['123.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 共享画像模块只在 TYPE_CHECKING 中引用 MobileUI。避免 PyInstaller 顺着
    # 类型导入把手机端入口及整套 Flet 桌面运行库带进 CustomTkinter 服务端。
    excludes=['jimitalk_phone'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

# 窗口程序不显示控制台；故障定位依赖应用自己的日志/提示，打包配置不承担业务启动检查。

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='server plus',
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

size = Path(exe.name).stat().st_size
if size >= 100_000_000:
    raise SystemExit(f"Server EXE size {size:,} bytes meets or exceeds the release limit of 100,000,000 bytes.")
