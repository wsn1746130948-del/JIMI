"""Convert private, validated Word 97-2003 inputs using the bundled Windows reader."""
from pathlib import Path
import os
import subprocess
import sys


def convert_doc(source: Path, directory: Path) -> Path:
    """Return a passive OOXML document in the caller's per-import staging directory."""
    if os.name != "nt":
        raise ValueError("旧版 DOC 协议需要使用 Windows 版 JIMI 服务端导入。")
    # 转换器是随服务端交付的组件。冻结版本在 PyInstaller 解包目录找它，源码运行用构建依赖目录。
    # 这两个目录都不保存协议正文，转换结果只放到调用方提供的独立工作目录。
    if getattr(sys, "frozen", False):
        tools = Path(sys._MEIPASS) / "jimi_word_converter"
    else:
        tools = Path(__file__).resolve().parent / "build/server-package-deps/jimi_word_converter"
    program = tools / "doc2x.exe"
    if not program.is_file():
        raise ValueError("服务端缺少内置 DOC 读取组件，请重新打包或更换完整的服务端程序。")
    directory = directory.resolve(strict=True)
    result = directory / "legacy-converted.docx"
    if result.exists():
        raise ValueError("旧版 DOC 转换目录已被使用。")
    try:
        child = subprocess.run([str(program), str(source.resolve(strict=True)), str(result)],
                               cwd=directory, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("旧版 DOC 排版超时，请检查文件或在 Word 中另存为 DOCX 后重试。") from exc
    except OSError as exc:
        raise ValueError("无法运行内置 DOC 读取组件，请检查服务端文件是否完整。") from exc
    if child.returncode or not result.is_file() or not 0 < result.stat().st_size <= 16 * 1024 * 1024:
        raise ValueError("无法读取这份旧版 DOC，请检查文档或在 Word 中另存为 DOCX 后重试。")
    return result
