"""Server-side conversion of administrator-supplied Word policies to static pages."""
from __future__ import annotations

from contextlib import ExitStack
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from urllib.parse import urlsplit
from xml.etree import ElementTree
import zipfile


MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_PAGES = 60
_MAX_OUTPUT_BYTES = 96 * 1024 * 1024
_MAX_TEXT = 200_000
# Limit each server to one short-lived layout process and one set of staging files.
_CONVERSION = threading.Lock()


# DOCX 和图表内的 XLSX 都是压缩容器。上传文件大小无法代表解压后的内存开销。
# 分别检查每层目录、展开体积和活动内容，内层工作簿不允许继续嵌套。
def _check_parts(doc: zipfile.ZipFile, *, workbook=False) -> None:
    files = doc.infolist()
    if (len(files) > 4000 or sum(entry.file_size for entry in files) > _MAX_OUTPUT_BYTES
            or any(entry.flag_bits & 1 for entry in files)):
        raise ValueError("该 Word 文档已加密或超出解压大小限制")
    main = "xl/workbook.xml" if workbook else "word/document.xml"
    names = set(doc.namelist())
    if len(names) != len(files) or not {"[Content_Types].xml", "_rels/.rels", main} <= names:
        raise ValueError("Word 文档或内嵌图表数据结构不完整")
    for entry in files:
        name = entry.filename.lower()
        if ("vbaproject" in name or "/activex/" in name or "/externallinks/" in name
                or name.endswith("/connections.xml")):
            raise ValueError("请移除宏、活动控件或外部数据连接后重新导入")
        if "/embeddings/" in name and not entry.is_dir():
            if workbook or not name.startswith("word/embeddings/") or not name.endswith(".xlsx"):
                raise ValueError("请将嵌入的活动对象转换为图片或 Word 原生图表后重试")
            # Native Word charts may contain an editable local Excel data table.
            with zipfile.ZipFile(BytesIO(doc.read(entry))) as embedded:
                _check_parts(embedded, workbook=True)
        if name.endswith((".xml", ".rels", ".vml")):
            if entry.file_size > 8 * 1024 * 1024:
                raise ValueError("Word 文档的单个结构超出大小限制")
            instructions = []
            for node in ElementTree.fromstring(doc.read(entry)).iter():
                tag = node.tag.rsplit("}", 1)[-1].lower()
                if tag in {"oleobject", "ddelink", "ddesource", "altchunk", "subdoc"}:
                    raise ValueError("文档包含活动对象或外部文档，请在 Word 中转为静态内容后重试")
                if tag == "instrtext":
                    instructions.append(node.text or "")
                elif tag == "fldsimple":
                    instructions.extend(val for key, val in node.attrib.items() if key.endswith("}instr"))
                if tag == "relationship":
                    target = node.get("Target", "")
                    if (node.get("TargetMode", "").lower() == "external" or urlsplit(target).scheme
                            or target.startswith(("//", "\\"))):
                        if (node.get("Type", "").endswith("/hyperlink")
                                and urlsplit(target).scheme.lower() in {"http", "https", "mailto"}):
                            continue
                        raise ValueError("文档包含外部引用，请将图片、模板或图表数据嵌入文档后重试")
            if re.search(r"\b(?:DDE(?:AUTO)?|INCLUDEPICTURE|INCLUDETEXT|LINK|DATABASE)\b",
                         "".join(instructions), re.IGNORECASE):
                raise ValueError("文档含引用外部数据的 Word 域，请将域转为静态内容后重试")


def _validate_word(path: Path) -> None:
    suffix = path.suffix.lower()
    if not 0 < path.stat().st_size <= MAX_INPUT_BYTES:
        raise ValueError("Word 文件须大于 0 字节且不超过 16 MiB")
    if suffix == ".doc":
        import olefile
        try:
            with olefile.OleFileIO(str(path), raise_defects=olefile.DEFECT_INCORRECT) as doc:
                if not doc.exists("WordDocument") or not (doc.exists("0Table") or doc.exists("1Table")):
                    raise ValueError("请选择 Word 97–2003 文档，其他旧版格式请另存为 DOCX")
                with doc.openstream("WordDocument") as stream:
                    header = stream.read(12)
                if len(header) != 12 or header[:2] != b"\xec\xa5":
                    raise ValueError("无法读取 DOC 格式，请另存为 DOCX 后重试")
                if int.from_bytes(header[10:12], "little") & 0x8100:
                    raise ValueError("请先移除 Word 文档的打开密码后重新导入")
                if any(part.lower() in {"vba", "macros"} for entry in doc.listdir() for part in entry):
                    raise ValueError("请移除文档中的宏，另存后重新导入")
        except OSError as exc:
            raise ValueError("无法读取 DOC 文件，请在 Word 中另存为 DOCX 后重试") from exc
        return
    if suffix != ".docx":
        raise ValueError("请选择 DOCX 或 Word 97–2003 DOC 文件")
    try:
        with zipfile.ZipFile(path) as doc:
            _check_parts(doc)
    except (zipfile.BadZipFile, ElementTree.ParseError, RuntimeError, NotImplementedError) as exc:
        raise ValueError("无法解析 DOCX，请检查文件是否损坏或受密码保护") from exc


def _rasterize(pdf: Path, directory: Path) -> str:
    import pypdfium2 as pdfium

    text = []
    text_size = image_size = 0
    with pdfium.PdfDocument(pdf) as doc:
        if not 1 <= len(doc) <= MAX_PAGES:
            raise ValueError(f"每份协议最多支持 {MAX_PAGES} 页")
        for index in range(len(doc)):
            page = doc[index]
            try:
                width, height = page.get_size()
                if not all(math.isfinite(n) and n > 0 for n in (width, height)):
                    raise ValueError("Word 中存在无效的页面尺寸")
                layer = page.get_textpage()
                try:
                    page_text = layer.get_text_bounded().replace("\r\n", "\n").strip()
                finally:
                    layer.close()
                if page_text:
                    text_size += len(page_text) + (2 if text else 0)
                    if text_size > _MAX_TEXT:
                        raise ValueError("每份协议正文最多支持 20 万字")
                    text.append(page_text)
                bitmap = page.render(scale=min(2.25, 2400 / max(width, height)))
                try:
                    filename = directory / f"{index + 1}.png"
                    with bitmap.to_pil() as image:
                        image.save(filename, format="PNG", compress_level=4)
                finally:
                    bitmap.close()
                image_size += filename.stat().st_size
                if image_size > _MAX_OUTPUT_BYTES:
                    raise ValueError("文档转换后的页面图片太大，请缩小文档内的图片后重试")
            finally:
                page.close()
    return "\n\n".join(text) or "本协议为图形文档，请使用支持 Word 协议页面的新版 JIMI 查看。"


# 导入链路接受 DOC 或 DOCX。旧 DOC 先转成 DOCX 并再次检查。PDF 仅用于内部排版，
# 各端实际读取按页生成的 PNG 和备用文字，不能据此把 PDF 当作可上传格式。
def _render_pages(source: Path, work: Path) -> str:
    _validate_word(source)
    if source.suffix.lower() == ".doc":
        from jimi_policy_legacy import convert_doc
        source = convert_doc(source, work)
        _validate_word(source)
    from jimi_policy_docx_layout import render_docx_to_pdf

    pdf = work / "layout.pdf"
    render_docx_to_pdf(source, pdf)
    if not pdf.is_file() or not 0 < pdf.stat().st_size <= _MAX_OUTPUT_BYTES:
        raise ValueError("Word 排版输出为空或过大，请检查文档中的图片。")
    return _rasterize(pdf, work)


def worker_main(arguments) -> int:
    """The frozen server enters here before initializing admin UI, databases or HTTP."""
    if len(arguments) != 2:
        return 2
    source, work = (Path(value).resolve() for value in arguments)
    if not work.is_dir() or any(work.iterdir()):
        return 2
    try:
        result = {"text": _render_pages(source, work)}
    except (OSError, ValueError, RuntimeError) as exc:
        result = {"error": str(exc)[:500] if isinstance(exc, ValueError)
                  else "排版失败，请检查 Word 文档是否损坏、含有不支持的对象或超出可用空间。"}
    (work / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return int("error" in result)


# 源码运行时直接调用本模块，冻结后由 123.py 的早期参数分支接管。两条路径都要把
# result.json 写到独立工作目录，父进程按退出码和回执共同判断成功，不能只检查第一张图。
def _run_worker(source: Path, work: Path) -> str:
    command = [sys.executable]
    if not getattr(sys, "frozen", False):
        command.append(os.fspath(Path(__file__).resolve()))
    command.extend(["--jimi-render-policy-word", str(source), str(work)])
    # Native parsers and imported font data live only for the duration of this job.
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=os.name != "nt",
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        code = process.wait(timeout=90)
    except subprocess.TimeoutExpired as exc:
        if os.name == "nt":
            killer = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
            subprocess.run([str(killer), "/T", "/F", "/PID", str(process.pid)], timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.kill()
        process.wait(timeout=10)
        raise ValueError("Word 排版超时，请缩小文档或分开上传。") from exc
    receipt = work / "result.json"
    if not receipt.is_file() or receipt.stat().st_size > 1024 * 1024:
        raise ValueError("Word 排版组件未能完成导入，请检查文档并重试。")
    result = json.loads(receipt.read_text(encoding="utf-8"))
    if code or not isinstance(result.get("text"), str):
        raise ValueError(result.get("error") or "Word 排版失败。")
    return result["text"]


def render_word(path: Path, output: Path) -> str:
    """Publish pages only after the isolated worker completes the whole document."""
    source, output = Path(path).resolve(), Path(output).resolve()
    if not _CONVERSION.acquire(blocking=False):
        raise ValueError("服务端正在处理另一份 Word 文档，请稍后重试")
    try:
        output.mkdir(parents=True, exist_ok=True)
        if any(output.glob("*.png")):
            raise ValueError("Word 导入暂存目录已有页面")
        # 只有完整复制后才撤销清理回调。某一页复制失败时删除本轮创建的页面，
        # 不让残缺的输出混进下次导入。真正切换草稿由 PolicyDocuments 在得到全部页面后处理。
        with ExitStack() as rollback:
            with tempfile.TemporaryDirectory(prefix="jimi-word-") as temporary:
                work = Path(temporary)
                text = _run_worker(source, work)
                for page in work.glob("*.png"):
                    target = output / page.name
                    with page.open("rb") as image, target.open("xb") as dest:
                        rollback.callback(target.unlink, missing_ok=True)
                        shutil.copyfileobj(image, dest)
            rollback.pop_all()
            return text
    finally:
        _CONVERSION.release()


if __name__ == "__main__" and sys.argv[1:2] == ["--jimi-render-policy-word"]:
    raise SystemExit(worker_main(sys.argv[2:]))
