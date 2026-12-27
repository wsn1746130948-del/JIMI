# 测试阅读说明：本文件覆盖“APK 差分下载量诊断工具”的输出契约。
# 只用临时构造的小 ZIP 夹具；不代表真实 APK 的压缩率或线上发布结果。

"""Delta report tool prints both patch formats and the member breakdown."""

import contextlib
import io
from pathlib import Path
import tempfile
import unittest
import zipfile

import apk_delta_report as report


class DeltaReportTests(unittest.TestCase):
    def test_reports_patch_sizes_and_names_the_changed_member(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old, new = root / "old.apk", root / "new.apk"
            # 随机内容不可压缩，压缩流大小接近原始字节，便于把“改动的字节”归到具体成员。
            import os

            blob = os.urandom(40000)
            edited = blob[:20000] + os.urandom(64) + blob[20064:]
            with zipfile.ZipFile(old, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("assets/app.zip", blob)
                archive.writestr("lib/arm64-v8a/libapp.so", b"b" * 4096)
            with zipfile.ZipFile(new, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("assets/app.zip", edited)
                archive.writestr("lib/arm64-v8a/libapp.so", b"b" * 4096)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(report.report(old, new), 0)
            text = output.getvalue()
            self.assertIn("兼容差分", text)
            self.assertIn("二进制残差", text)
            self.assertIn("assets/app.zip", text)
            # 未变化的大文件不应出现在下载来源里。
            self.assertNotIn("libapp.so", text.split("主要下载来源")[1])

    def test_missing_input_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(report.report(Path(folder) / "missing.apk",
                                               Path(folder) / "missing2.apk"), 2)


if __name__ == "__main__":
    unittest.main()
