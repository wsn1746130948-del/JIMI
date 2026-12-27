"""Offline tests of the server's built-in Word renderer and publication boundary."""
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image

import jimi_policy_render as render


def make_word(path, extra_link=""):
    """One native Word table containing bold text, numeric data, PNG and chart."""
    rel = "http://schemas.openxmlformats.org/package/2006/relationships"
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    drawing = "http://schemas.openxmlformats.org/drawingml/2006"
    word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    text = '<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Policy 123.45</w:t></w:r></w:p>'
    picture = """<pic:pic><pic:nvPicPr><pic:cNvPr id="0" name="Diagram"/><pic:cNvPicPr/></pic:nvPicPr>
      <pic:blipFill><a:blip r:embed="rPic"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>
      <pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="300000"/></a:xfrm>
      <a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>"""

    def inline(content, uri, number, width, height):
        return f"""<w:p><w:r><w:drawing><wp:inline><wp:extent cx="{width}" cy="{height}"/>
          <wp:docPr id="{number}" name="Figure {number}"/><a:graphic><a:graphicData uri="{drawing}/{uri}">
          {content}</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"""

    doc = f"""<w:document xmlns:w="{word}" xmlns:r="{office}" xmlns:a="{drawing}/main"
     xmlns:wp="{drawing}/wordprocessingDrawing" xmlns:pic="{drawing}/picture" xmlns:c="{drawing}/chart">
     <w:body><w:tbl><w:tblPr><w:tblW w:w="8000" w:type="dxa"/></w:tblPr>
     <w:tblGrid><w:gridCol w:w="8000"/></w:tblGrid><w:tr><w:tc>
     {text}{inline(picture, "picture", 1, 914400, 300000)}
     {inline('<c:chart r:id="rChart"/>', "chart", 2, 3500000, 1800000)}
     </w:tc></w:tr></w:tbl><w:p/><w:sectPr><w:pgSz w:w="11907" w:h="16840"/></w:sectPr></w:body></w:document>"""
    chart = f"""<c:chartSpace xmlns:c="{drawing}/chart" xmlns:a="{drawing}/main">
      <c:chart><c:plotArea><c:layout/><c:pieChart><c:varyColors val="0"/><c:ser>
      <c:idx val="0"/><c:order val="0"/><c:spPr><a:solidFill><a:srgbClr val="25974E"/></a:solidFill></c:spPr>
      <c:dPt><c:idx val="0"/><c:spPr><a:solidFill><a:srgbClr val="25974E"/></a:solidFill></c:spPr></c:dPt>
      <c:dPt><c:idx val="1"/><c:spPr><a:solidFill><a:srgbClr val="FF8000"/></a:solidFill></c:spPr></c:dPt>
      <c:cat><c:strRef><c:f>Sheet1!$A$1:$A$2</c:f><c:strCache><c:ptCount val="2"/>
      <c:pt idx="0"><c:v>Reviewed</c:v></c:pt><c:pt idx="1"><c:v>Pending</c:v></c:pt></c:strCache></c:strRef></c:cat>
      <c:val><c:numRef><c:f>Sheet1!$B$1:$B$2</c:f><c:numCache><c:formatCode>General</c:formatCode><c:ptCount val="2"/>
      <c:pt idx="0"><c:v>42</c:v></c:pt><c:pt idx="1"><c:v>58</c:v></c:pt></c:numCache></c:numRef></c:val></c:ser></c:pieChart></c:plotArea>
      <c:plotVisOnly val="1"/></c:chart></c:chartSpace>"""
    image = BytesIO()
    Image.new("RGB", (80, 24), "#414DE3").save(image, "PNG")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
          <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
          <Default Extension="png" ContentType="image/png"/>
          <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
          <Override PartName="/word/charts/chart1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/></Types>""")
        archive.writestr("_rels/.rels", f'<Relationships xmlns="{rel}"><Relationship Id="r1" Type="{office}/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr("word/document.xml", doc)
        archive.writestr("word/charts/chart1.xml", chart)
        archive.writestr("word/media/picture.png", image.getvalue())
        archive.writestr("word/_rels/document.xml.rels", f"""<Relationships xmlns="{rel}">
          <Relationship Id="rPic" Type="{office}/image" Target="media/picture.png"/>
          <Relationship Id="rChart" Type="{office}/chart" Target="charts/chart1.xml"/>{extra_link}</Relationships>""")


class WordRenderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.source = self.work / "protocol.docx"

    def test_reject_external_image_before_launch(self):
        make_word(self.source, '<Relationship TargetMode="External" Type="image" Target="https://example.org/sample.png"/>')
        with self.assertRaisesRegex(ValueError, "外部引用"):
            render.render_word(self.source, self.work / "pages")

    def test_pdf_upload_is_not_a_word_document(self):
        pdf = self.work / "upload.pdf"
        pdf.write_bytes(b"%PDF-1.7")
        with self.assertRaisesRegex(ValueError, "请选择 DOCX"):
            render.render_word(pdf, self.work / "pages")

    def test_convert_error_leaves_no_pages(self):
        make_word(self.source)

        def fail(source, work):
            self.assertTrue(source.is_file())
            self.assertFalse(work.is_relative_to(self.work))
            self.converter_temp = work
            raise ValueError("转换失败")

        with patch.object(render, "_run_worker", side_effect=fail):
            with self.assertRaisesRegex(ValueError, "转换失败"):
                render.render_word(self.source, self.work / "pages")
        self.assertEqual(list((self.work / "pages").iterdir()), [])
        self.assertFalse(self.converter_temp.exists())

    def test_partial_page_copy_is_removed(self):
        make_word(self.source)
        output = self.work / "pages"
        copy_fileobj = render.shutil.copyfileobj

        def pages(_, work):
            (work / "1.png").write_bytes(b"page one")
            (work / "2.png").write_bytes(b"page two")
            return "Policy"

        def interrupted(source, destination, *args):
            if Path(source.name).suffix == ".png" and any(p.stat().st_size for p in output.glob("*.png")):
                destination.write(b"partial page")
                raise OSError("full disk")
            return copy_fileobj(source, destination, *args)

        with (patch.object(render, "_run_worker", side_effect=pages),
              patch.object(render.shutil, "copyfileobj", side_effect=interrupted)):
            with self.assertRaisesRegex(OSError, "full disk"):
                render.render_word(self.source, output)
        self.assertEqual(list(output.iterdir()), [])

    def test_native_word_image_and_chart_inside_cell_survive_conversion(self):
        make_word(self.source)
        # A deployed remote import can be several levels below the service's installation.
        folder = self.work / ("portable-server-" * 4) / "policy-documents" / ".import-deep-path" / "pages"
        text = render.render_word(self.source, folder)
        self.assertIn("123.45", text)
        self.assertEqual([page.name for page in folder.iterdir()], ["1.png"])
        with Image.open(folder / "1.png") as image:
            colors = image.convert("RGB").getcolors(maxcolors=2_000_000)
            counts = {rgb: count for count, rgb in colors}
            self.assertGreater(counts.get((65, 77, 227), 0), 500)  # The source picture.
            self.assertGreater(counts.get((255, 128, 0), 0), 500)  # The native chart.
