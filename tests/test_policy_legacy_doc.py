"""Check the actual binary reader on the upstream BSD Word 97 test fixture."""
from pathlib import Path
import os
import tempfile
import unittest
from xml.etree import ElementTree
import zipfile

from jimi_policy_legacy import convert_doc
from jimi_policy_render import _validate_word
from tools.policy_doc.prepare import DEST, REV, WORK


@unittest.skipUnless(os.name == "nt" and (DEST / "doc2x.exe").is_file(),
                     "run tools/policy_doc/prepare.py on the Windows build machine")
class LegacyWordTests(unittest.TestCase):
    def test_binary_reader_preserves_formatted_content(self):
        source = WORK / ("b2xtranslator-" + REV) / "UnitTests/files/simple.doc"
        _validate_word(source)
        with tempfile.TemporaryDirectory() as stage:
            result = convert_doc(source, Path(stage))
            _validate_word(result)
            with zipfile.ZipFile(result) as archive:
                body = ElementTree.fromstring(archive.read("word/document.xml"))
                text = "".join(n.text or "" for n in body.findall(".//{*}t"))
                self.assertIn("Heading 1", text)
                self.assertIn("Bold italic strike underline", text)
                self.assertTrue(body.findall(".//{*}b"))
                self.assertTrue(body.findall(".//{*}i"))
                self.assertTrue(body.findall(".//{*}u"))
                self.assertFalse(any("/embeddings/" in name for name in archive.namelist()))

    def test_corrupted_input_is_an_import_error(self):
        with tempfile.TemporaryDirectory() as stage:
            fake = Path(stage) / "wrong.doc"
            fake.write_bytes(b"not a Word document")
            with self.assertRaisesRegex(ValueError, "无法读取"):
                convert_doc(fake, Path(stage))
