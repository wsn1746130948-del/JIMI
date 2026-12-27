"""Render static, cached Word chart data on the server with Pillow."""
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
import math
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw, ImageFont


_C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_PALETTE = ("#4472C4", "#ED7D31", "#A5A5A5", "#FFC000", "#5B9BD5", "#70AD47")
_INK = "#333333"
_MAX_POINTS = 256


def _value(element, name, default=""):
    child = element.find(_C + name)
    return child.get("val", default) if child is not None else default


def _color(style, default):
    if style is not None:
        for fill in (style.find(_A + "solidFill"), style.find(f"{_A}ln/{_A}solidFill")):
            if fill is None:
                continue
            rgb = fill.find(_A + "srgbClr")
            if rgb is not None and re.fullmatch(r"[0-9A-Fa-f]{6}", rgb.get("val", "")):
                return "#" + rgb.get("val")
            scheme = fill.find(_A + "schemeClr")
            if scheme is not None and re.fullmatch(r"accent[1-6]", scheme.get("val", "")):
                return _PALETTE[int(scheme.get("val")[-1]) - 1]
    return default


def _points(parent):
    """Use point indices, not XML order: blank cells often have no <pt> entry."""
    if parent is None:
        return {}
    result = {}
    for node in parent.iter(_C + "pt"):
        idx = node.get("idx", "")
        if not idx.isascii() or not idx.isdigit() or len(idx) > 3 or int(idx) >= _MAX_POINTS:
            raise ValueError("Word 图表数据点过多或编号无效，请将该图表转为图片后导入")
        index = int(idx)
        if index in result:
            raise ValueError("此 Word 图表的多级数据标签暂不支持，请将图表转为图片后导入")
        result[index] = (node.findtext(_C + "v") or "").strip()
    return result


@dataclass
class _Series:
    name: str
    color: str
    labels: dict
    values: dict
    colors: dict


# 只读取 Word 已保存的图表数据点，不请求外部工作簿。空值和 #N/A 表示缺项，
# 不能补成零，也不能把后面的数值往前移，否则分类标签会对应到错误数据。
def _series(node, index):
    name_node = node.find(_C + "tx")
    name = "" if name_node is None else next((v.text for v in name_node.iter(_C + "v") if v.text), "")
    color = _color(node.find(_C + "spPr"), _PALETTE[index % len(_PALETTE)])
    values = {}
    for idx, raw in _points(node.find(_C + "val")).items():
        if not raw or raw == "#N/A":
            continue
        try:
            number = float(raw)
        except ValueError as exc:
            raise ValueError("Word 图表含有非数值数据，请检查图表后重试") from exc
        if not math.isfinite(number) or abs(number) > 1e100:
            raise ValueError("Word 图表数值超出范围")
        values[idx] = number
    if not values:
        raise ValueError("Word 图表没有保存可读的绘图数据，请在 Word 中刷新、保存图表或将其转为图片")
    colors = {}
    for point in node.findall(_C + "dPt"):
        idx = _value(point, "idx")
        if idx.isascii() and idx.isdigit() and len(idx) <= 3:
            colors[int(idx)] = _color(point.find(_C + "spPr"), color)
    return _Series(name or f"系列 {index+1}", color, _points(node.find(_C + "cat")), values, colors)


@lru_cache(maxsize=32)
def _font(size):
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    for name in ("msyh.ttc", "simhei.ttf", "NotoSansCJK-Regular.ttc",
                 root / "fonts/JimiPolicyCJK.ttf", root / "build/server-word-assets/fonts/JimiPolicyCJK.ttf",
                 "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _fit(draw, text, font, space):
    text = str(text)[:96].replace("\n", " ")
    if draw.textlength(text, font=font) <= space:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if draw.textlength(text[:mid] + "…", font=font) <= space:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "…"


def _pie(draw, series, bounds, font, flags):
    indices = sorted(series.values)
    values = [series.values[i] for i in indices]
    total = sum(values)
    if min(values) < 0 or total <= 0:
        raise ValueError("饼图数据应为非负数且合计大于零，请检查该图表")
    x0, y0, x1, y1 = bounds
    cx, cy = (x0+x1)/2, (y0+y1)/2
    r = max(1, int(min(x1-x0, y1-y0)/2))
    box = (cx-r, cy-r, cx+r, cy+r)
    angle = -90.0
    for i in indices:
        val = series.values[i]
        end = angle + 360 * val / total
        if val:
            color = series.colors.get(i, _PALETTE[i % len(_PALETTE)])
            draw.pieslice(box, angle, end, fill=color)
        angle = end
    angle = -90.0
    for i in indices:
        val = series.values[i]
        span = 360 * val / total
        parts = []
        if "showCatName" in flags:
            parts.append(series.labels.get(i, str(i+1)))
        if "showVal" in flags:
            parts.append(f"{val:g}")
        if "showPercent" in flags:
            parts.append(f"{val/total:.0%}")
        if span >= 12 and parts:
            rad = math.radians(angle + span/2)
            draw.text((cx + .62*r*math.cos(rad), cy + .62*r*math.sin(rad)),
                      _fit(draw, " ".join(parts), font, r*.75), anchor="mm", font=font, fill=_INK)
        angle += span


def _cartesian(draw, kind, horizontal, series, bounds, font, flags):
    x0, y0, x1, y1 = bounds
    labels = {}
    numbers = []
    for data in series:
        labels.update(data.labels)
        numbers.extend(data.values.values())
    count = max(max(max(data.values), max(data.labels, default=0)) for data in series) + 1
    low, high = min(0, min(numbers)), max(0, max(numbers))
    if high == low:
        high = 1
    x0 += min((x1-x0)*.24, 85 if horizontal else 55)
    y1 -= min((y1-y0)*.15, 30)
    length = (y1-y0) if horizontal else (x1-x0)
    slot = length / count
    def point(idx, value):
        progress = (value-low) / (high-low)
        if horizontal:
            return x0 + progress*(x1-x0), y0 + (idx+.5)*slot
        return x0 + (idx+.5)*slot, y1 - progress*(y1-y0)
    for tick in range(5):
        val = low + (high-low)*tick/4
        x, y = point(0, val)
        if horizontal:
            draw.line((x, y0, x, y1), fill="#DDDDDD")
            pos, anchor = (x, y1+3), "mt"
        else:
            draw.line((x0, y, x1, y), fill="#DDDDDD")
            pos, anchor = (x0-4, y), "rm"
        draw.text(pos, f"{val:.3g}", font=font, fill=_INK, anchor=anchor)
    stride = max(1, math.ceil((font.size*(1.3 if horizontal else 3.3))/slot))
    for idx in range(0, count, stride):
        x, y = point(idx, low)
        pos, anchor = ((x0-4, y), "rm") if horizontal else ((x, y1+3), "mt")
        draw.text(pos, _fit(draw, labels.get(idx, str(idx+1)), font, x0-8 if horizontal else slot*stride),
                  font=font, fill=_INK, anchor=anchor)
    bar = slot*.78/len(series)
    for order, data in enumerate(series):
        previous = None
        for idx, val in sorted(data.values.items()):
            x, y = point(idx, val)
            color = data.colors.get(idx, data.color)
            if kind == "lineChart":
                if previous and previous[0] == idx-1:
                    draw.line((previous[1], previous[2], x, y), fill=data.color, width=3)
                draw.ellipse((x-2, y-2, x+2, y+2), fill=color)
                previous = idx, x, y
            else:
                shift = -.39*slot + order*bar
                bx, by = point(idx, 0)
                if horizontal:
                    y += shift
                    rect = (min(x,bx), y, max(x,bx), y+bar*.94)
                else:
                    x += shift
                    rect = (x, min(y,by), x+bar*.94, max(y,by))
                draw.rectangle(rect, fill=color)
            if "showVal" in flags and idx % stride == 0:
                draw.text((x, y), f"{val:g}", anchor="mm", fill=_INK, font=font)


def render_chart_png(chart_xml: bytes, width: int = 820, height: int = 420) -> bytes:
    """Render common embedded charts using only cached data, without opening linked workbooks."""
    if len(chart_xml) > 2*1024*1024 or b"<!DOCTYPE" in chart_xml.upper():
        raise ValueError("Word 图表超出可处理范围，请将图表转为图片后导入")
    try:
        chart = ET.fromstring(chart_xml).find(_C + "chart")
    except ET.ParseError as exc:
        raise ValueError("Word 图表内容损坏") from exc
    plot = chart.find(_C + "plotArea") if chart is not None else None
    # 这里先限定支持的图表结构，再交给下方绘图函数。组合或堆积图不能只取第一条系列
    # 近似绘制，那会改变数据含义。扩展类型时应同时检查分组方式和数据系列数量。
    plots = [] if plot is None else [node for node in plot
                                     if node.tag.startswith(_C) and node.tag.endswith("Chart")]
    if len(plots) != 1 or plots[0].tag not in {_C+"pieChart", _C+"barChart", _C+"lineChart"}:
        raise ValueError("暂不支持此类型或组合的 Word 图表，请在 Word 中将该图表转为图片后导入")
    node = plots[0]
    kind = node.tag[len(_C):]
    if _value(node, "grouping") not in ("", "standard", "clustered"):
        raise ValueError("暂不支持堆积 Word 图表，请将该图表转为图片后导入")
    nodes = node.findall(_C+"ser")
    if not 1 <= len(nodes) <= 24 or (kind == "pieChart" and len(nodes) != 1):
        raise ValueError("Word 图表数据系列数量超出可处理范围")
    series = [_series(item, i) for i, item in enumerate(nodes)]
    width, height = max(280, min(1400, int(width))), max(180, min(1100, int(height)))
    size = max(11, min(22, height//21, width//22))
    font = _font(size)
    with Image.new("RGB", (width, height), "white") as image:
        draw = ImageDraw.Draw(image)
        top = size
        title = chart.find(_C+"title")
        if title is not None:
            text = "".join(t.text or "" for t in title.iter(_A+"t"))
            if not text:
                text = next((v.text for v in title.iter(_C+"v") if v.text), "")
            if text:
                title_font = _font(size+3)
                draw.text((width/2, top), _fit(draw, text, title_font, width-2*size),
                          font=title_font, anchor="mt", fill=_INK)
                top += size*2
        bottom = height - size
        if chart.find(_C+"legend") is not None:
            if kind == "pieChart":
                data = series[0]
                legend = [(data.labels.get(i, str(i+1)), data.colors.get(i, _PALETTE[i % len(_PALETTE)]))
                          for i in sorted(data.values)]
            else:
                legend = [(data.name, data.color) for data in series]
            columns = max(1, min(len(legend), width//(size*6)))
            rows = math.ceil(len(legend)/columns)
            if rows*(size+5) > height*.38:
                raise ValueError("Word 图表的图例过多，请将图表转为图片后导入")
            bottom -= rows*(size+5)
            for i, (label, color) in enumerate(legend):
                col_width = (width-2*size)/columns
                x, y = size+(i%columns)*col_width, bottom+(i//columns)*(size+5)+3
                draw.rectangle((x, y+2, x+size*.7, y+size*.8), fill=color)
                draw.text((x+size, y), _fit(draw, label, font, col_width-size-2), font=font, fill=_INK, anchor="lt")
        flags = {key for key in ("showVal", "showPercent", "showCatName")
                 if any(_value(group, key) in {"1", "true"} for group in node.iter(_C+"dLbls"))}
        bounds = (size, top, width-size, bottom)
        if kind == "pieChart":
            _pie(draw, series[0], bounds, font, flags)
        else:
            _cartesian(draw, kind, _value(node, "barDir") == "bar", series, bounds, font, flags)
        result = BytesIO()
        image.save(result, format="PNG")
        return result.getvalue()
