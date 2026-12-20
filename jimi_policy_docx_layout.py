"""Render a validated Word document to printable pages without a desktop office suite."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path
import posixpath
import re
import sys
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
import zipfile

from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.pdfgen.textobject import PDFTextObject
from reportlab.platypus import (
    BaseDocTemplate, Frame, Image, LongTable, PageBreak, PageTemplate,
    Paragraph, Spacer, TableStyle,
)
from reportlab.platypus.doctemplate import LayoutError

from jimi_policy_word_charts import render_chart_png


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
ALIGN = {"left": TA_LEFT, "start": TA_LEFT, "center": TA_CENTER, "right": TA_RIGHT,
         "end": TA_RIGHT, "both": TA_JUSTIFY, "distribute": TA_JUSTIFY}
MAX_CHARS = 200_000
MAX_PAGES = 60
_SYNTHETIC_BOLD = "JimiPolicyOutline"


def _number(value, default, lo, hi):
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError, OverflowError):
        return default


def _attr(node, name="val", default=None):
    return node.get(W + name, default) if node is not None else default


def _color(value):
    return value if value and re.fullmatch(r"[a-fA-F0-9]{6}", value) else None


def _register_fonts():
    if "JimiPolicy" in pdfmetrics.getRegisteredFontNames():
        return
    # The release supplies an Apache-licensed Chinese font. Source runs may use the build's
    # prepared font directory or a local Windows installation with Chinese fonts.
    resources = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    assets = resources / "fonts"
    if not (assets / "JimiPolicyCJK.ttf").is_file():
        assets = resources / "build/server-word-assets/fonts"
    regular = assets / "JimiPolicyCJK.ttf"
    bold = assets / "JimiPolicyCJKBold.ttf"
    if not regular.is_file():
        import os
        windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        regular, bold = windows_fonts / "msyh.ttc", windows_fonts / "msyhbd.ttc"
    if not regular.is_file():
        raise ValueError("缺少协议排版所需的中文字体，请更新服务端。")
    pdfmetrics.registerFont(TTFont("JimiPolicy", str(regular)))
    name = "JimiPolicyBold" if bold.is_file() else _SYNTHETIC_BOLD
    pdfmetrics.registerFont(TTFont(name, str(bold if bold.is_file() else regular)))
    pdfmetrics.registerFontFamily("JimiPolicy", normal="JimiPolicy", bold=name,
                                  italic="JimiPolicy", boldItalic=name)


class _WordText(PDFTextObject):
    def _formatText(self, text):
        commands = super()._formatText(text)
        if self._fontname != _SYNTHETIC_BOLD:
            return commands
        # Stroke the same contours in the current text colour. The text remains selectable
        # and the regular weight file is embedded only once as a TTF subset.
        color = getattr(self, "_fillColorObj", getattr(self._canvas, "_fillColorObj", colors.black))
        rgb = color.rgb() if isinstance(color, colors.Color) else (0, 0, 0)
        return (f"{rgb[0]:.4f} {rgb[1]:.4f} {rgb[2]:.4f} RG {self._fontsize * .035:.4f} w "
                f"2 Tr {commands} 0 Tr")


class _WordCanvas(Canvas):
    def beginText(self, x=0, y=0, direction=None):
        return _WordText(self, x, y, direction=direction)


def _properties(node, result):
    if node is None:
        return result
    for child in node:
        name = child.tag.removeprefix(W)
        if name in {"b", "i", "u", "strike", "vanish", "pageBreakBefore"}:
            result[name] = _attr(child, default="1") not in {"0", "false", "off", "none"}
        elif name in {"sz", "szCs", "color", "jc", "vertAlign", "highlight"}:
            result[name] = _attr(child)
        elif name in {"spacing", "ind"}:
            for key, value in child.attrib.items():
                result[name + "." + key.removeprefix(W)] = value
        elif name == "numPr":
            for key in ("numId", "ilvl"):
                if (value := _attr(child.find(W + key))) is not None:
                    result[key] = value
    return result


class _Layout:
    def __init__(self, doc):
        self.doc = doc
        self.body = ET.fromstring(doc.read("word/document.xml")).find(W + "body")
        if self.body is None:
            raise ValueError("Word 文档缺少正文。")
        self.styles = {}
        self.defaults = {}
        if "word/styles.xml" in doc.namelist():
            styles = ET.fromstring(doc.read("word/styles.xml"))
            for node in styles.findall(W + "style"):
                self.styles[_attr(node, "styleId")] = node
            for name in ("pPr", "rPr"):
                path = f"{W}docDefaults/{W}{name}Default/{W}{name}"
                _properties(styles.find(path), self.defaults)
        self.characters = self.cell_count = self.drawings = self.image_pixels = self.block_count = 0
        self.image_cache = {}
        self.rels = self._relationships("word/document.xml")
        self.numbering = {}
        self.counters = {}
        if "word/numbering.xml" in doc.namelist():
            numbering = ET.fromstring(doc.read("word/numbering.xml"))
            templates = {_attr(el, "abstractNumId"): {
                _attr(level, "ilvl"): level for level in el.findall(W + "lvl")}
                for el in numbering.findall(W + "abstractNum")}
            for inst in numbering.findall(W + "num"):
                abstract = _attr(inst.find(W + "abstractNumId"))
                self.numbering[_attr(inst, "numId")] = (templates.get(abstract, {}), {
                    _attr(override, "ilvl"): override for override in inst.findall(W + "lvlOverride")})
        section = self.body.find(W + "sectPr")
        size = section.find(W + "pgSz") if section is not None else None
        self.width = _number(_attr(size, "w"), 11906, 2880, 31680) / 20
        self.height = _number(_attr(size, "h"), 16838, 2880, 31680) / 20
        margins = section.find(W + "pgMar") if section is not None else None
        self.left, self.right, self.top, self.bottom = (
            min(_number(_attr(margins, side), 1440, 0, 8000) / 20, dimension * .32)
            for side, dimension in (("left", self.width), ("right", self.width),
                                    ("top", self.height), ("bottom", self.height)))
        self.page_parts = {"header": {}, "footer": {}}
        self.different_first = section is not None and section.find(W + "titlePg") is not None
        self.different_even = False
        if "word/settings.xml" in doc.namelist():
            option = ET.fromstring(doc.read("word/settings.xml")).find(W + "evenAndOddHeaders")
            self.different_even = option is not None and _attr(option) not in {"false", "0", "off"}
        if section is not None:
            for kind, variants in self.page_parts.items():
                for ref in section.findall(W + kind + "Reference"):
                    part = self.rels.get(ref.get(R + "id"))
                    if part and part in doc.namelist():
                        variants[_attr(ref, "type", "default")] = list(self.blocks(
                            ET.fromstring(doc.read(part)), self.width - self.left - self.right,
                            self._relationships(part)))

    def paint_page(self, canvas, _document):
        num = canvas.getPageNumber()
        if num > MAX_PAGES:
            raise ValueError(f"每份协议最多支持 {MAX_PAGES} 页。")
        variant = "first" if num == 1 and self.different_first else "even" if num % 2 == 0 and self.different_even else "default"
        for kind, variants in self.page_parts.items():
            content = variants.get(variant, [])
            limit = self.top if kind == "header" else self.bottom
            width = self.width - self.left - self.right
            pieces = [(part, part.wrapOn(canvas, width, limit)[1]) for part in content
                      if not isinstance(part, PageBreak)]
            total = sum(size for _, size in pieces)
            if total > limit:
                raise ValueError("页眉或页脚超出页边距，请缩小后重新导入。")
            y = self.height - (limit - total) / 2 if kind == "header" else (limit + total) / 2
            for part, size in pieces:
                y -= size
                part.drawOn(canvas, self.left, y)

    def list_prefix(self, props):
        key = props.get("numId")
        if key in (None, "0") or key not in self.numbering:
            return ""
        levels, overrides = self.numbering[key]
        level = _number(props.get("ilvl"), 0, 0, 8)
        def definition(index):
            lvl, override = levels.get(str(index)), overrides.get(str(index))
            if override is not None and override.find(W + "lvl") is not None:
                lvl = override.find(W + "lvl")
            data = {child.tag: _attr(child) for child in lvl} if lvl is not None else {}
            if override is not None and override.find(W + "startOverride") is not None:
                data[W + "start"] = _attr(override.find(W + "startOverride"))
            return data
        current = self.counters.get(key, [])[:level + 1]
        while len(current) <= level:
            start = _number(definition(len(current)).get(W + "start"), 1, 0, 1000000)
            current.append(start if len(current) < level else start - 1)
        current[level] += 1
        self.counters[key] = current
        data = definition(level)
        fmt = data.get(W + "numFmt")
        if fmt == "none":
            return ""
        if fmt == "bullet":
            return "• "
        def substitute(match):
            i = int(match[1]) - 1
            if i >= len(current):
                return ""
            number = current[i]
            fmt = definition(i).get(W + "numFmt")
            if fmt in {"lowerLetter", "upperLetter"} and 0 < number < 10000:
                letters = ""
                while number:
                    number, digit = divmod(number - 1, 26)
                    letters = chr(65 + digit) + letters
                return letters.lower() if fmt == "lowerLetter" else letters
            return str(number)
        pattern = data.get(W + "lvlText") or f"%{level + 1}."
        return re.sub(r"%([1-9])", substitute, pattern) + " "

    def _relationships(self, part):
        key = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
        if key not in self.doc.namelist():
            return {}
        refs = {}
        for rel in ET.fromstring(self.doc.read(key)):
            target = unquote(rel.get("Target", ""))
            if rel.get("TargetMode", "").lower() == "external":
                continue
            path = posixpath.normpath(target.lstrip("/") if target.startswith("/")
                                      else posixpath.join(posixpath.dirname(part), target))
            if path.startswith("word/"):
                refs[rel.get("Id")] = path
        return refs

    # Word 样式通过 basedOn 指向父样式。先沿引用找到祖先，再从基础样式往下覆盖，
    # 否则父级的默认字号等属性会反向盖掉子级。seen 与长度上限处理循环或过深的继承链。
    def inherit(self, style_id, props):
        chain = []
        seen = set()
        while style_id in self.styles and style_id not in seen and len(chain) < 32:
            seen.add(style_id)
            node = self.styles[style_id]
            chain.append(node)
            style_id = _attr(node.find(W + "basedOn"))
        for node in reversed(chain):
            _properties(node.find(W + "pPr"), props)
            _properties(node.find(W + "rPr"), props)

    def text(self, raw, props):
        self.characters += len(raw)
        if self.characters > MAX_CHARS:
            raise ValueError("每份协议正文最多支持 20 万字。")
        if props.get("vanish"):
            return ""
        size = _number(props.get("sz") or props.get("szCs"), 22, 10, 180) / 2
        attributes = [f'size="{size:g}"']
        if col := _color(props.get("color")):
            attributes.append(f'color="#{col}"')
        # PDF standard Latin fonts expose real italic faces. Use embedded fonts
        # for all other scripts so Chinese glyphs survive on a minimal VPS.
        # 排查“英文加粗但中文看不出”时要分开看字体路径。中文优先找登记的粗体字库，
        # 缺少独立粗体时再走 _SYNTHETIC_BOLD。还要确认上游是否保留了当前文字片段的 b 属性。
        font = "Helvetica" if raw.isascii() else "JimiPolicy"
        if font == "Helvetica":
            bold, italic = props.get("b"), props.get("i")
            if bold or italic:
                font += "-" + ("Bold" if bold else "") + ("Oblique" if italic else "")
        elif props.get("b"):
            font = ("JimiPolicyBold" if "JimiPolicyBold" in pdfmetrics.getRegisteredFontNames()
                    else _SYNTHETIC_BOLD)
        attributes.append(f'name="{font}"')
        s = escape(raw)
        if s.startswith(" "):
            s = "&#160;" * (len(s) - len(s.lstrip(" "))) + s.lstrip(" ")
        if s.endswith(" "):
            s = s.rstrip(" ") + "&#160;" * (len(s) - len(s.rstrip(" ")))
        for prop, tag in (("u", "u"), ("strike", "strike")):
            if props.get(prop):
                s = f"<{tag}>{s}</{tag}>"
        if props.get("vertAlign") in {"superscript", "subscript"}:
            tag = "super" if props["vertAlign"] == "superscript" else "sub"
            s = f"<{tag}>{s}</{tag}>"
        return "<font " + " ".join(attributes) + ">" + s + "</font>"

    def picture(self, node, available, rels):
        extent = node.find(".//{*}extent")
        if extent is None:
            extent = node.find(".//{*}ext")
        width = _number(extent.get("cx") if extent is not None else None, 0, 0, 91440000) / 12700
        height = _number(extent.get("cy") if extent is not None else None, 0, 0, 91440000) / 12700
        shape = node.find(".//{*}shape")
        if shape is not None and not (width and height):
            units = {"pt": 1, "px": .75, "in": 72, "cm": 72 / 2.54, "mm": 72 / 25.4}
            sizes = re.findall(r"(?:^|;)\s*(width|height)\s*:\s*(\d{1,5}(?:\.\d{1,6})?)\s*(pt|px|in|cm|mm)\s*(?=;|$)",
                               shape.get("style", "").lower())
            measures = {key: float(value) * units[unit] for key, value, unit in sizes}
            width = width or measures.get("width", 0)
            height = height or measures.get("height", 0)
        # 图表和位图在正文 XML 中都只是关系标识。先在所属部件的 rels 中解析资源，
        # 再按资源类别读取，图表的数据与绘制规则见 jimi_policy_word_charts。
        chart = node.find(".//{*}chart")
        blip = node.find(".//{*}blip")
        if blip is None:
            blip = node.find(".//{*}imagedata")
        image_id = blip.get(R + "embed") or blip.get(R + "id") if blip is not None else None
        part = rels.get(chart.get(R + "id") if chart is not None else image_id)
        if not part or part not in self.doc.namelist():
            raise ValueError("文档中的图形没有可用的内嵌图片，请在 Word 中将该图形另存为图片后重新导入。")
        self.drawings += 1
        if self.drawings > 500:
            raise ValueError("协议内的图形过多，请拆分文档。")
        if part not in self.image_cache:
            raw = self.doc.read(part)
            if chart is not None:
                raw = render_chart_png(raw)
            try:
                with PILImage.open(BytesIO(raw)) as source:
                    w, h = source.size
                    if w * h > 20_000_000:
                        raise ValueError("协议中的图片分辨率过高，请缩小后重新导入。")
                    source.thumbnail((1800, 2400))
                    self.image_pixels += source.width * source.height
                    if self.image_pixels > 25_000_000:
                        raise ValueError("协议的图片总分辨率过高，请压缩后重新导入。")
                    image_format = "JPEG" if source.format == "JPEG" else "PNG"
                    with source.convert("RGB" if image_format == "JPEG" else "RGBA") as raster:
                        data = BytesIO()
                        raster.save(data, format=image_format)
                        self.image_cache[part] = data.getvalue(), w, h
            except (OSError, PILImage.DecompressionBombError) as exc:
                raise ValueError("无法读取 Word 内嵌图形，请在 Word 中改用 PNG 或 JPEG 图片。") from exc
        data, w, h = self.image_cache[part]
        width = width or (height * w / h if height else w * .75)
        height = height or width * h / w
        ratio = min(1, available / width, (self.height - self.top - self.bottom) * .88 / height)
        return Image(BytesIO(data), width=width * ratio, height=height * ratio)

    def paragraph(self, node, width, rels, in_cell):
        ppr = node.find(W + "pPr")
        props = self.defaults.copy()
        self.inherit(_attr(ppr.find(W + "pStyle")) if ppr is not None and ppr.find(W + "pStyle") is not None else "Normal", props)
        _properties(ppr, props)
        size = _number(props.get("sz"), 22, 10, 180) / 2
        indent = lambda field: _number(props.get("ind." + field), 0, 0, 4800) / 20
        style = ParagraphStyle("word", fontName="JimiPolicy", fontSize=size, leading=size * 1.22,
                               autoLeading="max", wordWrap="CJK", alignment=ALIGN.get(props.get("jc"), TA_LEFT),
                               leftIndent=min(indent("left"), width * .25), rightIndent=min(indent("right"), width * .25),
                               firstLineIndent=indent("firstLine") - indent("hanging"),
                               spaceBefore=_number(props.get("spacing.before"), 0, 0, 2400) / 20,
                               spaceAfter=_number(props.get("spacing.after"), 45, 0, 2400) / 20)
        markup = []
        result = []
        def flush():
            if markup:
                result.append(Paragraph("".join(markup), style))
                markup.clear()
        if props.get("pageBreakBefore") and not in_cell:
            result.append(PageBreak())
        prefix = self.list_prefix(props)
        if prefix:
            markup.append(self.text(prefix, props))
        runs = []
        def collect(parent):
            for item in parent:
                if item.tag == W + "r":
                    runs.append(item)
                elif item.tag in {W + t for t in ("hyperlink", "ins", "fldSimple", "sdt", "sdtContent", "smartTag", "customXml")}:
                    collect(item)
                elif item.tag.endswith("}AlternateContent"):
                    fallback = item.find("{*}Fallback")
                    if fallback is not None:
                        collect(fallback)
        collect(node)
        for run in runs:
            rpr = run.find(W + "rPr")
            rp = props.copy()
            if rpr is not None:
                self.inherit(_attr(rpr.find(W + "rStyle")), rp)
            _properties(rpr, rp)
            for item in run:
                if item.tag == W + "t":
                    for fragment in re.findall(r"[ -~]+|[^ -~]+", item.text or ""):
                        markup.append(self.text(fragment, rp))
                elif item.tag in {W + "br", W + "cr"}:
                    if _attr(item, "type") == "page" and not in_cell:
                        flush()
                        result.append(PageBreak())
                    else:
                        markup.append("<br/>")
                elif item.tag == W + "tab":
                    markup.append("&#160;" * 4)
                elif item.tag in {W + "drawing", W + "pict", W + "object"}:
                    flush()
                    visual = self.picture(item, width, rels)
                    visual.hAlign = {TA_CENTER: "CENTER", TA_RIGHT: "RIGHT"}.get(style.alignment, "LEFT")
                    result.append(visual)
        flush()
        return result or [Spacer(1, style.leading)]

    def table(self, node, width, rels, depth):
        rows = node.findall(W + "tr")
        if not rows:
            return None
        if len(rows) > 2000 or depth > 5:
            raise ValueError("协议表格过长或嵌套层数过多。")
        grid = node.findall(f"{W}tblGrid/{W}gridCol")
        def cells(row):
            result = []
            for cell in row.findall(W + "tc"):
                span = _number(_attr(cell.find(f"{W}tcPr/{W}gridSpan")), 1, 1, 64)
                result.append((cell, span))
            return result
        # 一个跨列单元格在 XML 中只占一个 tc。用 gridSpan 展开成实际列数，
        # 再把原列宽比例缩放到当前可用宽度。直接数 tc 会让有合并表头的表格错列。
        specs = [cells(row) for row in rows]
        count = max(len(grid), max(sum(span for _, span in row) for row in specs))
        if not count:
            return None
        self.cell_count += count * len(rows)
        if count > 64 or self.cell_count > 6000:
            raise ValueError("协议表格的列数或单元格数量超出限制。")
        proportions = [_number(_attr(col, "w"), 1, 1, 31680) for col in grid]
        if len(proportions) != count:
            proportions = [1] * count
        total = sum(proportions)
        widths = [width * p / total for p in proportions]
        borders = node.find(f"{W}tblPr/{W}tblBorders")
        rules = [("VALIGN", (0, 0), (-1, -1), "TOP")]
        for key in ("LEFTPADDING", "RIGHTPADDING", "TOPPADDING", "BOTTOMPADDING"):
            rules.append((key, (0, 0), (-1, -1), 2))
        if borders is None or any(_attr(edge) not in {"none", "nil"} for edge in borders):
            rules.append(("GRID", (0, 0), (-1, -1), .5, colors.HexColor("#666666")))
        data, merges = [], {}
        def finish_merge(key):
            start, stop = merges.pop(key)
            if stop > start or key[1] > 1:
                rules.append(("SPAN", (key[0], start), (key[0] + key[1] - 1, stop)))
        for y, row in enumerate(specs):
            values = [""] * count
            x = 0
            for cell, span in row:
                merge = cell.find(f"{W}tcPr/{W}vMerge")
                if merge is not None and _attr(merge) != "restart" and (x, span) in merges:
                    merges[x, span][1] = y
                else:
                    if (x, span) in merges:
                        finish_merge((x, span))
                    if merge is not None:
                        merges[x, span] = [y, y]
                    values[x] = list(self.blocks(cell, max(1, sum(widths[x:x + span]) - 4), rels, depth))
                    if span > 1 and merge is None:
                        rules.append(("SPAN", (x, y), (x + span - 1, y)))
                fill = _color(_attr(cell.find(f"{W}tcPr/{W}shd"), "fill"))
                if fill:
                    rules.append(("BACKGROUND", (x, y), (x + span - 1, y), colors.HexColor("#" + fill)))
                x += span
            data.append(values)
            for key, bounds in list(merges.items()):
                if bounds[1] < y or y == len(specs) - 1:
                    finish_merge(key)
        repeated = 0
        for row in rows:
            if row.find(f"{W}trPr/{W}tblHeader") is None:
                break
            repeated += 1
        return LongTable(data, colWidths=widths, style=TableStyle(rules), hAlign="LEFT",
                         repeatRows=repeated if repeated < len(rows) else 0, splitInRow=1)

    # 正文与表格内的段落共用这个分派器。新增 Word 元素时要保留遍历顺序、嵌套深度和
    # 文档级计数限制，尤其不能把外层表格的可用宽度直接传给内层表格。
    def blocks(self, node, width, rels, depth=0):
        for child in node:
            self.block_count += 1
            if self.block_count > 16000:
                raise ValueError("文档结构过于复杂，请拆分后重新导入。")
            if child.tag == W + "p":
                yield from self.paragraph(child, width, rels, in_cell=bool(depth))
            elif child.tag == W + "tbl":
                table = self.table(child, width, rels, depth + 1)
                if table is not None:
                    yield table
            elif child.tag in {W + "sdtContent", W + "sdt", W + "customXml", W + "ins"}:
                yield from self.blocks(child, width, rels, depth)


def render_docx_to_pdf(source: Path, out_pdf: Path) -> None:
    """Lay out Word body, formatted runs, tables and inline drawings to a private intermediate."""
    _register_fonts()
    with zipfile.ZipFile(source) as archive:
        layout = _Layout(archive)
        width = layout.width - layout.left - layout.right
        height = layout.height - layout.top - layout.bottom
        frame = Frame(layout.left, layout.bottom, width, height, leftPadding=0, rightPadding=0,
                      topPadding=0, bottomPadding=0)
        doc = BaseDocTemplate(str(out_pdf), pagesize=(layout.width, layout.height), pageCompression=1)
        doc.addPageTemplates([PageTemplate("word", [frame], onPage=layout.paint_page)])
        story = list(layout.blocks(layout.body, width, layout.rels))
        try:
            doc.build(story or [Spacer(1, 1)], canvasmaker=_WordCanvas)
        except LayoutError as exc:
            raise ValueError("部分表格或图形超出页面可用范围，请缩小后重新导入。") from exc
