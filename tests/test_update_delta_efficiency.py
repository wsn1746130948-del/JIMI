# 测试阅读说明：本文件覆盖“差分下载是否确实只传变化部分”的回归场景。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Real ZIP/byte fixtures for incremental transfer size and exact APK recovery.

These APK-shaped archives are synthetic, are never installed, and require no
network, production keys or user files. Transfer assertions use deterministic
data, not timing assumptions about the machine running the test suite.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import random
import struct
import tempfile
import unittest
import zipfile

import jimi_update_protocol as protocol


def archive_bytes(members, *, compression=zipfile.ZIP_STORED, signing=b"fixture APK signing bytes"):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=compression, compresslevel=6) as archive:
        for name, value in members.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 10, 17, 12, 0, 0))
            info.compress_type = compression
            archive.writestr(info, value)
    raw = stream.getvalue()
    eocd = raw.rfind(b"PK\x05\x06")
    directory = struct.unpack_from("<L", raw, eocd + 16)[0]
    raw = bytearray(raw[:directory] + signing + raw[directory:])
    struct.pack_into("<L", raw, eocd + len(signing) + 16, directory + len(signing))
    return bytes(raw)


class DeltaEfficiencyTests(unittest.TestCase):
    def setUp(self):
        location = "D:/" if os.name == "nt" and Path("D:/").is_dir() else None
        self.scratch = tempfile.TemporaryDirectory(prefix="jimi-delta-efficiency-", dir=location)
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.old, self.new = self.root / "old.apk", self.root / "new.apk"
        self.output = self.root / "restored.apk"

    def pair(self, old, new, **options):
        self.old.write_bytes(archive_bytes(old, **options))
        self.new.write_bytes(archive_bytes(new, **options))

    def create(self, *, residual=False):
        patch = self.root / ("advanced.jdp" if residual else "compatible.jdp")
        if residual:
            descriptor = protocol.create_apk_delta(self.old, self.new, patch, residual=True)
        else:
            descriptor = protocol.create_apk_delta(self.old, self.new, patch)
        result = protocol.apply_apk_delta(self.old, patch, self.output, descriptor["to_sha256"])
        self.assertEqual(result.read_bytes(), self.new.read_bytes())
        self.assertEqual(descriptor["sha256"], hashlib.sha256(patch.read_bytes()).hexdigest())
        self.assertEqual(descriptor["size"], patch.stat().st_size)
        with zipfile.ZipFile(patch) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        return patch, descriptor, manifest

    def rewrite(self, original, *, edit=None, corrupt=None):
        destination = self.root / "malformed.jdp"
        with zipfile.ZipFile(original) as archive:
            contents = {name: archive.read(name) for name in archive.namelist()}
        manifest = json.loads(contents["manifest.json"])
        if edit:
            edit(manifest)
        if corrupt:
            name = corrupt(manifest)
            contents[name] = bytes([contents[name][0] ^ 1]) + contents[name][1:]
        contents["manifest.json"] = protocol.canonical_json(manifest)
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, value in contents.items():
                archive.writestr(name, value)
        return destination

    def test_insertions_and_deletions_inside_changed_native_member_are_reused(self):
        native = random.Random(7).randbytes(1024 * 1024)
        changed = native[:120000] + b"new feature bytecode" * 600 + native[120000:600000] + native[620000:]
        self.pair({"lib/arm64-v8a/libapp.so": native}, {"lib/arm64-v8a/libapp.so": changed})
        _, descriptor, manifest = self.create()
        self.assertLess(descriptor["size"], self.new.stat().st_size * 0.12)
        self.assertEqual(manifest["schema"], 1)
        self.assertGreater(sum(c["length"] for c in manifest["commands"] if c["op"] == "copy"), 800000)

    def test_real_deflated_member_with_changed_bytes_reconstructs_exactly(self):
        native = random.Random(8).randbytes(1024 * 1024)
        changed = native[:350000] + b"changed source segment" * 400 + native[350010:]
        self.pair({"classes.dex": native}, {"classes.dex": changed}, compression=zipfile.ZIP_DEFLATED)
        _, descriptor, _ = self.create()
        self.assertLess(descriptor["size"], self.new.stat().st_size * 0.60)

    def test_new_compressible_content_is_compressed_without_changing_schema_one(self):
        native = random.Random(9).randbytes(256 * 1024)
        self.pair({"lib/native.so": native},
                  {"lib/native.so": native, "assets/new.dat": b"\0" * (3 * 1024 * 1024)})
        patch, descriptor, manifest = self.create()
        self.assertLess(descriptor["size"], 30000)
        self.assertEqual(manifest["schema"], 1)
        self.assertEqual(manifest["format"], "jimi-apk-member-delta")
        # Independent legacy copy/literal consumer: no schema-2 or new decoder
        # operation is required for an already-installed old phone.
        result = bytearray()
        original = self.old.read_bytes()
        with zipfile.ZipFile(patch) as archive:
            for command in manifest["commands"]:
                self.assertIn(command["op"], ("copy", "literal"))
                if command["op"] == "copy":
                    self.assertEqual(set(command), {"op", "offset", "length"})
                    result.extend(original[command["offset"]:command["offset"] + command["length"]])
                else:
                    self.assertEqual(set(command), {"op", "path", "length", "sha256"})
                    value = archive.read(command["path"])
                    self.assertLessEqual(len(value), 1024 * 1024)
                    self.assertEqual(hashlib.sha256(value).hexdigest(), command["sha256"])
                    result.extend(value)
        self.assertEqual(bytes(result), self.new.read_bytes())

    def test_reordered_members_and_signature_region_remain_byte_exact(self):
        native = random.Random(10).randbytes(300000)
        first = {"lib/native.so": native, "classes.dex": b"old code", "assets/theme.dat": b"theme"}
        second = {"assets/theme.dat": b"new theme", "classes.dex": b"new code", "lib/native.so": native}
        self.old.write_bytes(archive_bytes(first, signing=b"old signing block"))
        self.new.write_bytes(archive_bytes(second, signing=b"totally different signing block and offsets"))
        _, descriptor, _ = self.create()
        self.assertLess(descriptor["size"], 4096)

    def residual_fixture(self):
        native = random.Random(11).randbytes(1024 * 1024)
        changed = bytearray(native)
        # A recompiled native library often changes relocated address bits
        # throughout otherwise-identical machine code, not one contiguous area.
        for index in range(31, len(changed), 64):
            changed[index] ^= 0x11
        self.pair({"lib/arm64-v8a/libapp.so": native}, {"lib/arm64-v8a/libapp.so": bytes(changed)})
        return self.create(residual=True)

    def test_relocation_like_changes_use_small_residual_and_exact_reconstruction(self):
        _, advanced, manifest = self.residual_fixture()
        _, compatible, _ = self.create()
        self.assertEqual(manifest["schema"], 2)
        self.assertEqual(manifest["format"], "jimi-apk-byte-delta")
        self.assertTrue(any(command["op"] == "xor" for command in manifest["commands"]))
        self.assertLess(advanced["size"], self.new.stat().st_size * 0.08)
        self.assertLess(advanced["size"], compatible["size"] * 0.15)

    def test_residual_corruption_never_replaces_previous_output(self):
        patch, _, _ = self.residual_fixture()
        malformed = self.rewrite(patch, corrupt=lambda m: next(c["path"] for c in m["commands"] if c["op"] == "xor"))
        self.output.write_bytes(b"preserve existing installer")
        with self.assertRaises(ValueError):
            protocol.apply_apk_delta(self.old, malformed, self.output)
        self.assertEqual(self.output.read_bytes(), b"preserve existing installer")
        self.assertFalse(list(self.root.glob(".jimi-update-*.tmp")))

    def test_residual_rejects_invalid_old_offsets_and_schema_downgrade(self):
        patch, _, _ = self.residual_fixture()
        def invalid_offset(manifest, value):
            next(c for c in manifest["commands"] if c["op"] == "xor")["offset"] = value
        edits = [lambda m: invalid_offset(m, -1),
                 lambda m: invalid_offset(m, m["from_size"]),
                 lambda m: invalid_offset(m, True),
                 lambda m: m.update(schema=1, format="jimi-apk-member-delta")]
        self.output.write_bytes(b"preserve")
        for edit in edits:
            malformed = self.rewrite(patch, edit=edit)
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                protocol.apply_apk_delta(self.old, malformed, self.output)
            self.assertEqual(self.output.read_bytes(), b"preserve")


if __name__ == "__main__":
    unittest.main()
