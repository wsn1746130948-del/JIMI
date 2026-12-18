"""Decode the packaged animation offline. No Android or root access required."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_STORED, ZipFile

import numpy as np
from PIL import Image

if __package__:
    from . import build_boot as boot
else:
    import build_boot as boot


class BootAnimationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        boot.BUILD.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(dir=boot.BUILD)
        cls.addClassCleanup(temp.cleanup)
        cls.archive, cls.preview = boot.build(Path(temp.name))

    def test_magisk_is_a_file_only_overlay(self):
        with ZipFile(boot.module(self.archive)) as archive:
            path = "system/product/media/bootanimation.zip"
            self.assertEqual(archive.namelist(), ["module.prop", path])
            self.assertIn(b"id=jimi_os_boot\n", archive.read("module.prop"))
            self.assertEqual(archive.read(path), self.archive.read_bytes())

    def test_aosp_order_trim_and_decoded_budget(self):
        with ZipFile(self.archive) as z:
            self.assertIsNone(z.testzip())
            self.assertTrue(all(f.compress_type == ZIP_STORED for f in z.infolist()))
            self.assertEqual(z.read("desc.txt"), b"1080 2160 8\np 0 0 part0 #000000\n")
            names = [f"part0/{i:04d}.png" for i in range(18)]
            self.assertEqual(z.namelist(), ["desc.txt", "part0/trim.txt", *names])
            trim = z.read("part0/trim.txt").decode("ascii").splitlines()
            self.assertEqual(trim, ["384x1024+348+996"] * len(names))
            decoded = 0
            for name in names:
                with Image.open(BytesIO(z.read(name))) as tile:
                    self.assertEqual(tile.format, "PNG")
                    self.assertEqual(tile.mode, "RGB")
                    self.assertEqual(tile.size, (384, 1024))
                    decoded += tile.width * tile.height * 4
                    tile.verify()
            self.assertEqual(decoded, boot.TEXTURE_BYTES)
            self.assertLess(decoded, 30_000_000)
        self.assertLess(self.archive.stat().st_size, 1_000_000)

    def test_only_wordmark_and_exact_static_signature(self):
        self.assertEqual(boot.SIGNATURE, "power by Wired Ultra")
        with ZipFile(self.archive) as z, Image.open(self.preview) as screen:
            self.assertEqual(screen.size, (1080, 2160))
            first = Image.open(BytesIO(z.read("part0/0000.png")))
            full = Image.new("RGB", screen.size)
            full.paste(first, (348, 996))
            self.assertEqual(full.tobytes(), screen.tobytes())
            data = np.asarray(screen)
            y, x = np.where(data[:1300, :, 0] > 128)
            self.assertAlmostEqual((x.max() + x.min()) / 2, 540, delta=1)
            self.assertAlmostEqual((y.max() + y.min()) / 2, 1080, delta=1)
            self.assertFalse(data[:996].any())
            self.assertFalse(data[1164:1940].any())
            self.assertTrue(data[1940:2010].any())
            self.assertFalse(data[2010:].any())

    def test_loop_is_smooth_including_end_to_start(self):
        bands = []
        with ZipFile(self.archive) as z:
            for name in z.namelist():
                if not name.endswith(".png"):
                    continue
                with Image.open(BytesIO(z.read(name))) as frame:
                    data = np.asarray(frame)
                    self.assertFalse(data[:, [0, -1]].any())
                    self.assertFalse(data[[0, -1], :].any())
                    if not bands:
                        footer = data[168:].copy()
                    else:
                        np.testing.assert_array_equal(data[168:], footer)
                    bands.append(data[:168].copy())
        pixels = np.asarray(bands, dtype=np.int16)
        deltas = np.abs(pixels - np.roll(pixels, 1, axis=0))
        # Also checks that the last frame does not duplicate the first.
        maxima = deltas.max(axis=(1, 2, 3))
        self.assertGreater(maxima.min(), 0)
        self.assertLessEqual(maxima.max(), 10)
        self.assertGreater(np.ptp(pixels, axis=0).max(), 18)


if __name__ == "__main__":
    unittest.main()
