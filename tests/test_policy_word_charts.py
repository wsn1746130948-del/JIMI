"""Word-native chart data must survive protocol upload without Office or network."""
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from PIL import Image

from jimi_policy_word_charts import render_chart_png
from test_policy_word_render import make_word


class WordChartTests(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "policy.docx"
            make_word(source)
            with ZipFile(source) as doc:
                self.pie = doc.read("word/charts/chart1.xml")

    def test_native_pie_retains_two_data_colors_and_relative_sizes(self):
        with Image.open(BytesIO(render_chart_png(self.pie))) as image:
            counts = {color: count for count, color in image.getcolors(image.width*image.height)}
        green, orange = counts[(37,151,78)], counts[(255,128,0)]
        self.assertAlmostEqual(green/(green+orange), .42, delta=.01)

    def test_bar_and_line_render_negative_numeric_data(self):
        for kind in (b"barChart", b"lineChart"):
            data = self.pie.replace(b"pieChart", kind).replace(b">42<", b">-42<")
            for attr in (b'<c:barDir val="bar"/>', b'<c:barDir val="col"/>') if kind == b"barChart" else (b"",):
                with self.subTest(kind=kind, attr=attr):
                    xml = data.replace(b"<c:ser>", attr+b"<c:ser>")
                    with Image.open(BytesIO(render_chart_png(xml, 320, 190))) as image:
                        colors = {color for _, color in image.getcolors(100000)}
                    self.assertIn((37,151,78), colors)
                    self.assertIn((255,128,0), colors)

    def test_missing_cache_and_unrenderable_charts_are_reported(self):
        cases = ((self.pie.replace(b"pieChart", b"radarChart"), "类型"),
                 (self.pie.replace(b"numCache", b"unused").replace(b"<c:pt idx=", b"<c:unused idx=").replace(b"</c:pt>", b"</c:unused>"), "没有保存"),
                 (self.pie.replace(b">42<", b">nan<"), "超出范围"),
                 (self.pie.replace(b'idx="1"', b'idx="999999"'), "编号"))
        for xml, text in cases:
            with self.subTest(reason=text), self.assertRaisesRegex(ValueError, text):
                render_chart_png(xml)
