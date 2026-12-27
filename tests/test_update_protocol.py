# 测试阅读说明：本文件覆盖“更新包清单、哈希、签名及归档限制”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline protocol tests. APK fixtures are synthetic ZIPs, never installed.

The public/private RSA numbers below are a disposable public test fixture; no
production signing key or cryptography dependency is used by this test suite.
"""
import base64
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import random
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import jimi_update_protocol as protocol


_N = "9b7e142370b5e78627296d861b1914f173cef0d412947056196360314f27e5a873af2c567c96f1e3569e3ecefafb0f387c6244d5c04bbe170b3c474951987609ad5af6d3a05a7a2ba06bb9f23802177af06ff37fc6d5e4cf42310b2e7e8ef86399f6f18fd74b354e50e51fbaeb2f67b6cfca6147c06d8727042ee16cab072a1f658b99cc2559a57f0ae0d3bca0a51192b8d9b8efbdb2508b122b2d7a67ed2e296191843b85a418e9289b1d3493db7d1b4f127fcd63ff1cb268389c044c364bfd319c149f209aaad506a2460cba5eb4fad69bff26b0bdf5ea04ad1f173d5585ce2d399e720c8aabec48ea3af45eb53a2d47ca35d4e3def2f7b61412870e9d2347"
_D = "97a7f09c60620ade9d739a8f21fee49e5b058b7e4c60daf01ef2fdef19f51fd99c7b4e134c912c7b3f1038d2479876cff1012782137bcc7b4d4a0d7d45481e5871ec36b151c4ed437fc39228dcd7ad6f0af325db8a633437b1a783f0651facc3f8771243e90841859100e861b6e115970833ab8dfff0d3d10a136f6a3da54f3eaa81cfc5aa9540154ea2ac0942396c5bcc956484fa2167d3004f7d06534ba8b3688cdd13753c630ae4e0798000e32d5246afb25431b0d8da4b0df7300ae76e5bf68a8be88e6f2eaa787ef54dfa749ad2a091fb7f7ddce25ccde634520191c20e36a1a4408cf8c6bc18d5700fb321b7eb11fdc4d2e300e182840f74ff9a7b679"
_PUBLIC = {"n": _N, "e": 65537}


def signed(payload):
    digest = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(protocol.canonical_json(payload)).digest()
    block = b"\x00\x01" + b"\xff" * (256 - len(digest) - 3) + b"\x00" + digest
    signature = pow(int.from_bytes(block, "big"), int(_D, 16), int(_N, 16)).to_bytes(256, "big")
    return {"payload": payload, "key_id": protocol.key_id(_PUBLIC), "signature": base64.b64encode(signature).decode("ascii")}


def app_files(**changes):
    result = {
        "jimitalk_phone.py": b"print('old')\n",
        "jimi_liquid_ui.py": b"UI = 'old'\n",
        "jimi_update_protocol.py": b"IMMUTABLE = 1\n",
        "jimi_update_client.py": b"IMMUTABLE = 1\n",
        "jimi_update_boot.py": b"IMMUTABLE = 1\n",
        "jimi_update_trust.json": b'{"schema":1,"keys":[]}',
        "pyproject.toml": b'[project]\nname="jimi"\nversion="1.0"\nrequires-python=">=3.12"\ndependencies=["flet==0.86.5"]\n',
        "assets/icon.png": b"png bytes",
    }
    result.update(changes)
    return result


def zip_bytes(files, compression=zipfile.ZIP_STORED):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=compression) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()


def runtime_zip(files, timestamp=(2026, 10, 1, 12, 0, 0), reverse=False):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        entries = list(files.items())
        for name, data in reversed(entries) if reverse else entries:
            info = zipfile.ZipInfo(name, date_time=timestamp)
            archive.writestr(info, data)
    return output.getvalue()


def axml_manifest(version="1.0", code=1, major=0, permission="android.permission.INTERNET", *, utf8=False,
                  version_resource=0x0101021C, version_namespace="http://schemas.android.com/apk/res/android",
                  extra_unused="unused build string", child_version=None):
    """Build a minimal real binary-XML fixture with a string pool/resource map."""
    strings = ["android", "http://schemas.android.com/apk/res/android", "manifest", "package", "com.flet.jimi",
               "versionCode", "versionName", "versionCodeMajor", version, "uses-permission", "name", permission,
               extra_unused, version_namespace]
    if child_version is not None:
        strings.append(child_version)
    def length8(value):
        return bytes([value]) if value < 128 else bytes([0x80 | (value >> 8), value & 255])
    values, offsets = bytearray(), []
    for value in strings:
        offsets.append(len(values))
        count = len(value.encode("utf-16-le")) // 2
        if utf8:
            encoded = value.encode("utf-8")
            values.extend(length8(count) + length8(len(encoded)) + encoded + b"\0")
        else:
            values.extend(struct.pack("<H", count) + value.encode("utf-16-le") + b"\0\0")
    values.extend(b"\0" * (-len(values) % 4))
    pool_start = 28 + 4 * len(strings)
    pool = (struct.pack("<HHI5I", 1, 28, pool_start + len(values), len(strings), 0,
                        0x100 if utf8 else 0, pool_start, 0)
            + struct.pack(f"<{len(offsets)}I", *offsets) + values)
    resources = [0] * len(strings)
    resources[5], resources[6], resources[7], resources[10] = 0x0101021B, version_resource, 0x01010576, 0x01010003
    resource_map = struct.pack("<HHI", 0x180, 8, 8 + 4 * len(resources)) + struct.pack(f"<{len(resources)}I", *resources)
    none = 0xFFFFFFFF
    def node(kind, extension):
        return struct.pack("<HHIII", kind, 16, 16 + len(extension), 1, none) + extension
    def attr(namespace, name, raw, kind, data):
        return struct.pack("<IIIHBBI", namespace, name, raw, 8, 0, kind, data)
    root_attributes = [attr(none, 3, 4, 3, 4), attr(1, 5, none, 0x10, code),
                       attr(13, 6, 8, 3, 8), attr(1, 7, none, 0x10, major)]
    def start(name, attributes):
        return node(0x102, struct.pack("<II6H", none, name, 20, 20, len(attributes), 0, 0, 0) + b"".join(attributes))
    def end(name):
        return node(0x103, struct.pack("<II", none, name))
    child_attributes = [attr(1, 10, 11, 3, 11)]
    if child_version is not None:
        child_attributes.append(attr(1, 6, len(strings) - 1, 3, len(strings) - 1))
    chunks = (pool + resource_map + node(0x100, struct.pack("<II", 0, 1)) + start(2, root_attributes)
              + start(9, child_attributes) + end(9) + end(2) + node(0x101, struct.pack("<II", 0, 1)))
    return struct.pack("<HHI", 3, 8, 8 + len(chunks)) + chunks


def make_apk(path, files=None, *, native=None, app_path="assets/app.zip", root="", signing=b"signing-block-old"):
    files = app_files() if files is None else files
    members = {
        "classes.dex": b"dex native runtime 1",
        "lib/arm64-v8a/libpython3.12.so": random.Random(77).randbytes(128 * 1024),
        "assets/flutter_assets/shaders/effect.frag": b"native shader 1",
        "assets/stdlib.zip": b"fixed Python runtime structure",
        "AndroidManifest.xml": b"package com.flet.jimi minSdk23",
        app_path: zip_bytes({root + name: data for name, data in files.items()}),
        "assets/app.zip.hash": hashlib.sha256(zip_bytes(files)).hexdigest().encode("ascii"),
    }
    if native:
        members.update(native)
    raw = zip_bytes(members)
    # Insert a fake APK signing region before the central directory. A ZIP
    # reader can still open the fixture; deltas must preserve this opaque region.
    eocd = raw.rfind(b"PK\x05\x06")
    central = struct.unpack_from("<L", raw, eocd + 16)[0]
    result = bytearray(raw[:central] + signing + raw[central:])
    struct.pack_into("<L", result, eocd + len(signing) + 16, central + len(signing))
    path.write_bytes(result)
    return bytes(result)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        temp_root = "D:/" if os.name == "nt" and Path("D:/").is_dir() else None
        self.temp = tempfile.TemporaryDirectory(prefix="jimi-protocol-test-", dir=temp_root)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_canonical_json_and_stable_key_identity(self):
        self.assertEqual(protocol.canonical_json({"z": "你好", "a": [True, None, 2]}), '{"a":[true,null,2],"z":"你好"}'.encode())
        self.assertEqual(protocol.key_id(_PUBLIC), protocol.key_id({"n": "000" + _N.upper(), "e": 65537}))
        for value in ({1: "bad"}, (1, 2), float("nan"), float("inf"), {"a": b"bad"}):
            with self.subTest(value=str(value)), self.assertRaises(ValueError):
                protocol.canonical_json(value)
        recursive = []
        recursive.append(recursive)
        with self.assertRaises(ValueError):
            protocol.canonical_json(recursive)

    def test_rsa_signature_accepts_valid_envelope(self):
        payload = {"schema": 1, "sequence": 8, "notes": "离线测试", "hot": None}
        self.assertEqual(protocol.verify_envelope(signed(payload), _PUBLIC), payload)
        disabled = {"schema": 1, "enabled": False, "apk": None, "hot": None}
        self.assertEqual(protocol.verify_envelope(signed(disabled), _PUBLIC), disabled)

    def test_rsa_signature_rejects_bad_signatures_keys_and_schemas(self):
        valid = signed({"schema": 1, "sequence": 8})
        invalid = []
        body_changed = copy.deepcopy(valid)
        body_changed["payload"]["sequence"] = 9
        invalid.append(body_changed)
        for field, value in (("signature", "!not-base64!"), ("signature", base64.b64encode(b"x" * 256).decode()),
                             ("key_id", "0" * 64), ("key_id", "汉字")):
            changed = copy.deepcopy(valid)
            changed[field] = value
            invalid.append(changed)
        for schema in (True, 2, "1"):
            invalid.append(signed({"schema": schema}))
        for envelope in invalid:
            with self.subTest(envelope=envelope), self.assertRaises(ValueError):
                protocol.verify_envelope(envelope, _PUBLIC)
        for key in ({"n": "f", "e": 65537}, {"n": _N, "e": 3}, {"n": "f" * 512 + "0", "e": 65537}, {"n": _N, "e": True}):
            with self.subTest(key=key), self.assertRaises(ValueError):
                protocol.verify_envelope(valid, key)
        different = {"n": format(int(_N, 16) + 2, "x"), "e": 65537}
        with self.assertRaises(ValueError):
            protocol.verify_envelope(valid, different)

    def test_relative_path_and_hot_allowlist(self):
        for path in ("jimitalk_phone.py", "jimitalk_phone.pyc", "jimi_ui_picker.py", "assets/bg/image.png"):
            self.assertTrue(protocol.is_hot_path(path), path)
        for path in ("../a", "/a", "a\\b", "C:/a", "a//b", "a/./b", "a/../b", "a/CON.txt", "a/evil:stream", "a/evil?name", "a/space ", "x" * 241, "a\x00b"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                protocol.safe_relative_path(path)
        for path in ("jimi_update_client.py", "jimi_update_other.pyc", "jimi_update_trust.json", "JIMI_UI.py", "sub/jimi_ui.py", "assets/evil.py", "assets/evil.SO", "assets/a.zip", "assets/.hidden/a.png"):
            self.assertFalse(protocol.is_hot_path(path), path)

    def test_inventory_only_python_changes_keep_native_id(self):
        old, new = self.root / "old.apk", self.root / "new.apk"
        make_apk(old)
        changed = app_files()
        changed["jimitalk_phone.py"] = b"print('new business code')\n"
        changed["jimi_liquid_ui.py"] = b"UI = 'new'\n"
        changed["assets/icon.png"] = b"new png bytes"
        changed["pyproject.toml"] = changed["pyproject.toml"].replace(b'version="1.0"', b'version="1.1"').replace(b'name="jimi"', b'name="display name"')
        changed[".git/HEAD"] = b"ignored build housekeeping"
        make_apk(new, changed, signing=b"different signing block")
        first, second = protocol.apk_inventory(old), protocol.apk_inventory(new)
        self.assertEqual(first["native_id"], second["native_id"])
        self.assertNotEqual(first["bundle_fingerprint"], second["bundle_fingerprint"])
        self.assertEqual(second["sha256"], hashlib.sha256(new.read_bytes()).hexdigest())
        self.assertEqual(second["size"], new.stat().st_size)
        self.assertEqual(set(first["files"]), {"jimitalk_phone.py", "jimi_liquid_ui.py", "assets/icon.png"})
        records = {name: {"sha256": value["sha256"], "size": value["size"]} for name, value in second["files"].items()}
        self.assertEqual(second["bundle_fingerprint"], hashlib.sha256(protocol.canonical_json(records)).hexdigest())

    def test_android_binary_xml_versions_are_ignored_permissions_are_bound(self):
        original = axml_manifest()
        changed = axml_manifest(version="2026.10.7-秋季长版本", code=9001, major=7, extra_unused="changed unused string")
        first, second = protocol.android_manifest_fingerprint(original), protocol.android_manifest_fingerprint(changed)
        self.assertTrue(first.startswith(b"JIMI-AXML-SEMANTICS-1\0"))
        self.assertEqual(first, second)
        self.assertEqual(first, protocol.android_manifest_fingerprint(axml_manifest(utf8=True)))
        self.assertNotEqual(first, protocol.android_manifest_fingerprint(axml_manifest(permission="android.permission.CAMERA")))
        old, new, native = (self.root / name for name in ("v1.apk", "v2.apk", "permission.apk"))
        make_apk(old, native={"AndroidManifest.xml": original})
        make_apk(new, native={"AndroidManifest.xml": changed})
        make_apk(native, native={"AndroidManifest.xml": axml_manifest(permission="android.permission.CAMERA")})
        self.assertEqual(protocol.apk_inventory(old)["native_id"], protocol.apk_inventory(new)["native_id"])
        self.assertNotEqual(protocol.apk_inventory(old)["native_id"], protocol.apk_inventory(native)["native_id"])

    def test_android_version_omission_requires_root_namespace_and_resource_id(self):
        for option in ({"version_resource": 0x01010001}, {"version_namespace": "urn:not-android"}):
            with self.subTest(option=option):
                self.assertNotEqual(protocol.android_manifest_fingerprint(axml_manifest(**option)),
                                    protocol.android_manifest_fingerprint(axml_manifest(version="2.0", **option)))
        self.assertNotEqual(protocol.android_manifest_fingerprint(axml_manifest(child_version="one")),
                            protocol.android_manifest_fingerprint(axml_manifest(child_version="two")))

    def test_android_binary_xml_unknown_and_malformed_formats_preserve_raw_bytes(self):
        original = axml_manifest()
        variants = [b"plain unknown manifest", original[:-4], original + b"trailing", b"\0" * 100]
        bad_offset = bytearray(original)
        struct.pack_into("<I", bad_offset, 8 + 28 + 2 * 4, 0xFFFFFFFF)
        variants.append(bytes(bad_offset))
        excessive_pool = bytearray(original)
        struct.pack_into("<I", excessive_pool, 8 + 8, 20001)
        variants.append(bytes(excessive_pool))
        unknown = bytearray(original)
        pool_size = struct.unpack_from("<I", original, 8 + 4)[0]
        resource_size = struct.unpack_from("<I", original, 8 + pool_size + 4)[0]
        struct.pack_into("<H", unknown, 8 + pool_size + resource_size, 0x199)
        variants.append(bytes(unknown))
        for raw in variants:
            with self.subTest(size=len(raw)):
                self.assertEqual(protocol.android_manifest_fingerprint(raw), raw)

    def test_runtime_archives_ignore_zip_metadata_order_and_pyc_header_noise(self):
        files = {"runtime/module.pyc": b"MAGC" + b"a" * 12 + b"compiled runtime body",
                 "runtime/data.json": b'{"dependency":"one"}', "runtime/": b""}
        changed = dict(files)
        changed["runtime/module.pyc"] = b"MAGC" + b"b" * 12 + b"compiled runtime body"
        first = runtime_zip(files)
        second = runtime_zip(changed, timestamp=(2026, 10, 7, 16, 20, 32), reverse=True)
        self.assertNotEqual(first, second)
        for name in ("assets/stdlib.zip", "assets/sitepackages.zip", "assets/extract.zip"):
            old, new = self.root / "old.apk", self.root / "new.apk"
            make_apk(old, native={name: first})
            make_apk(new, native={name: second})
            with self.subTest(name=name):
                self.assertEqual(protocol.apk_inventory(old)["native_id"], protocol.apk_inventory(new)["native_id"])

    def test_absent_pip_windows_launcher_records_do_not_disable_python_hot_updates(self):
        record_path = "flet-0.86.5.dist-info/RECORD"
        def files(digest):
            return {
                "runtime/module.pyc": b"MAGC" + b"a" * 12 + b"fixed dependency code",
                record_path: (f"../../bin/flet.exe,sha256={digest * 43},108361\n"
                              "runtime/module.pyc,sha256=preserved-runtime-record,99\n"
                              f"{record_path},,\n").encode(),
                "flet-0.86.5.dist-info/METADATA": b"Name: flet\nVersion: 0.86.5\n",
            }
        old, new = self.root / "old-record.apk", self.root / "new-record.apk"
        changed = app_files()
        changed["jimitalk_phone.py"] = b"print('only changed app feature')\n"
        changed["assets/icon.png"] = b"only changed artwork"
        make_apk(old, native={"assets/sitepackages.zip": runtime_zip(files("A"))})
        make_apk(new, changed, native={"assets/sitepackages.zip": runtime_zip(files("B"))})
        first, second = protocol.apk_inventory(old), protocol.apk_inventory(new)
        self.assertEqual(first["native_id"], second["native_id"])
        self.assertNotEqual(first["bundle_fingerprint"], second["bundle_fingerprint"])
        self.assertTrue(first["files"] and second["files"])
        # The launcher's metadata is ignored, never actual packaged files.
        for index, changes in enumerate((
                {"runtime/module.pyc": b"MAGC" + b"a" * 12 + b"changed dependency code"},
                {"bin/flet.exe": b"an actual packaged executable"},
                {"flet-0.86.5.dist-info/METADATA": b"Name: flet\nVersion: 9.0\n"})):
            candidate = self.root / f"runtime-change-{index}.apk"
            make_apk(candidate, native={"assets/sitepackages.zip": runtime_zip(dict(files("A"), **changes))})
            self.assertNotEqual(first["native_id"], protocol.apk_inventory(candidate)["native_id"])

    def test_only_known_art_baseline_hints_are_excluded_from_native_compatibility(self):
        old, new = self.root / "old-profile.apk", self.root / "new-profile.apk"
        profiles = {"assets/dexopt/baseline.prof": b"old hot methods",
                    "assets/dexopt/baseline.profm": b"old metadata"}
        make_apk(old, native=profiles)
        make_apk(new, native={name: data + b" regenerated ART hints" for name, data in profiles.items()})
        first = protocol.apk_inventory(old)["native_id"]
        self.assertEqual(first, protocol.apk_inventory(new)["native_id"])
        for index, changes in enumerate((
                {"classes.dex": b"genuinely changed runtime methods"},
                {"lib/arm64-v8a/libapp.so": b"changed Dart AOT code"},
                {"assets/dexopt/custom.prof": b"unknown profile asset"},
                {"assets/custom/baseline.prof": b"unknown profile location"},
                {"assets/dexopt/Baseline.prof": b"case-sensitive unknown asset"})):
            candidate = self.root / f"native-profile-{index}.apk"
            make_apk(candidate, native=dict(profiles, **changes))
            self.assertNotEqual(first, protocol.apk_inventory(candidate)["native_id"])

    def test_art_profile_exclusion_does_not_skip_archive_limits_or_crc_validation(self):
        candidate = self.root / "profile-limit.apk"
        # A profile larger than the outer member bound still fails, even when
        # it is otherwise irrelevant to native compatibility.
        make_apk(candidate, native={"assets/dexopt/baseline.prof": b"x" * (256 * 1024)})
        with patch.object(protocol, "MAX_BUNDLE_SIZE", 192 * 1024), self.assertRaises(ValueError):
            protocol.apk_inventory(candidate)
        members = {"assets/dexopt/baseline.prof": b"profile checksum must be verified"}
        raw = bytearray(zip_bytes(members))
        position = raw.index(members["assets/dexopt/baseline.prof"])
        raw[position] ^= 1
        candidate.write_bytes(raw)
        with self.assertRaises(ValueError):
            protocol.apk_inventory(candidate)

    def test_runtime_record_normalization_preserves_unknown_and_real_member_metadata(self):
        path = "flet-0.86.5.dist-info/RECORD"
        launcher = f"../../bin/flet.exe,sha256={'A' * 43},108361\n"
        base = (launcher + "runtime/module.pyc,sha256=actual,99\n").encode()
        first = protocol._runtime_record_fingerprint(path, base, {path, "runtime/module.pyc"})
        self.assertTrue(first.startswith(b"JIMI-RUNTIME-RECORD-SEMANTICS-1\0"))
        for other in ("runtime/module.pyc,sha256=changed,99\n", "runtime/module.pyc,sha256=actual,100\n",
                      "../../bin/flet,sha256=other,108361\n", "../../../bin/flet.exe,sha256=other,108361\n",
                      "../../bin/flet.dll,sha256=other,108361\n"):
            changed = (launcher + other).encode()
            self.assertNotEqual(first, protocol._runtime_record_fingerprint(path, changed, {path, "runtime/module.pyc"}))
        # A launcher with a matching packaged member is no longer housekeeping.
        self.assertEqual(base, protocol._runtime_record_fingerprint(path, base, {path, "bin/flet.exe"}))
        for record_name in ("RECORD", "unknown/RECORD", "nested/flet-0.86.5.dist-info/RECORD"):
            self.assertEqual(base, protocol._runtime_record_fingerprint(record_name, base, set()))

    def test_malformed_runtime_records_fall_back_to_exact_raw_bytes(self):
        path = "flet-0.86.5.dist-info/RECORD"
        valid = f"../../bin/flet.exe,sha256={'A' * 43},108361\n".encode()
        variants = [b"\xffinvalid-utf8", valid + b'"unclosed quote', valid + b"bad,column,count,extra\n",
                    valid + b"embedded\0nul,hash,size\n", valid + b"\n"]
        for raw in variants:
            with self.subTest(raw=raw[:40]):
                self.assertEqual(raw, protocol._runtime_record_fingerprint(path, raw, set()))
        # Unknown hash formats and paths are not granted the launcher exception.
        for raw in (b"../../bin/flet.exe,sha256=short,108361\n",
                    f"../../bin/flet.exe,sha256={'A' * 43},unknown-size\n".encode()):
            self.assertEqual(raw, protocol._runtime_record_fingerprint(path, raw, set()))

    def test_runtime_archive_fingerprints_bind_dependency_contents_paths_and_magic(self):
        files = {"runtime/module.pyc": b"MAGC" + b"a" * 12 + b"compiled runtime body",
                 "runtime/data.json": b'{"dependency":"one"}'}
        original = self.root / "original.apk"
        make_apk(original, native={"assets/sitepackages.zip": runtime_zip(files)})
        first = protocol.apk_inventory(original)["native_id"]
        variants = [dict(files, **{"runtime/data.json": b'{"dependency":"two"}'}),
                    dict(files, **{"runtime/module.pyc": b"MAGC" + b"a" * 12 + b"changed runtime body"}),
                    dict(files, **{"runtime/module.pyc": b"NEWC" + b"a" * 12 + b"compiled runtime body"}),
                    {"renamed/module.pyc": files["runtime/module.pyc"], "runtime/data.json": files["runtime/data.json"]}]
        for index, candidate in enumerate(variants):
            destination = self.root / f"dependency-{index}.apk"
            make_apk(destination, native={"assets/sitepackages.zip": runtime_zip(candidate)})
            with self.subTest(index=index):
                self.assertNotEqual(first, protocol.apk_inventory(destination)["native_id"])
        unknown = self.root / "unknown.apk"
        other = self.root / "other.apk"
        make_apk(unknown, native={"assets/sitepackages.zip": b"unknown dependency archive one"})
        make_apk(other, native={"assets/sitepackages.zip": b"unknown dependency archive two"})
        self.assertNotEqual(protocol.apk_inventory(unknown)["native_id"], protocol.apk_inventory(other)["native_id"])
        # Arbitrary nested ZIP assets retain their original bytes; only the three
        # named Python runtime archive formats receive semantic normalization.
        make_apk(unknown, native={"assets/custom.zip": runtime_zip(files)})
        make_apk(other, native={"assets/custom.zip": runtime_zip(files, timestamp=(2026, 10, 7, 12, 0, 0))})
        self.assertNotEqual(protocol.apk_inventory(unknown)["native_id"], protocol.apk_inventory(other)["native_id"])

    def test_runtime_archives_reject_malformed_unsafe_and_bomb_content(self):
        cases = [b"PK\x03\x04truncated", zip_bytes({"../outside.py": b"bad"}),
                 zip_bytes({"runtime/bomb": b"0" * (2 * 1024 * 1024)}, zipfile.ZIP_DEFLATED),
                 zip_bytes({"runtime/bad.pyc": b"truncated"})]
        for index, data in enumerate(cases):
            candidate = self.root / f"bad-runtime-{index}.apk"
            make_apk(candidate, native={"assets/sitepackages.zip": data})
            with self.subTest(index=index), self.assertRaises(ValueError):
                protocol.apk_inventory(candidate)

    def test_inventory_native_dependencies_and_immutable_code_changes(self):
        old = self.root / "old.apk"
        make_apk(old)
        original = protocol.apk_inventory(old)["native_id"]
        variants = [({"classes.dex": b"different dex"}, None),
                    ({"lib/arm64-v8a/libpython3.12.so": b"different runtime"}, None),
                    ({"assets/flutter_assets/shaders/effect.frag": b"shader 2"}, None)]
        for name in ("jimi_update_boot.py", "jimi_update_client.py", "jimi_update_protocol.py", "jimi_update_trust.json", "pyproject.toml"):
            files = app_files()
            files[name] = files[name].replace(b"0.86.5", b"0.87.0") if name == "pyproject.toml" else files[name] + b"\n# changed"
            variants.append((None, files))
        for index, (native, files) in enumerate(variants):
            candidate = self.root / f"changed-{index}.apk"
            make_apk(candidate, files, native=native)
            with self.subTest(index=index):
                self.assertNotEqual(original, protocol.apk_inventory(candidate)["native_id"])

    def test_immutable_pyc_timestamps_are_ignored_but_magic_is_bound(self):
        files = app_files()
        files.pop("jimi_update_boot.py")
        files["jimi_update_boot.pyc"] = b"MAGC" + b"a" * 12 + b"compiled immutable code"
        first, second, third = (self.root / name for name in ("one.apk", "two.apk", "three.apk"))
        make_apk(first, files)
        files["jimi_update_boot.pyc"] = b"MAGC" + b"b" * 12 + b"compiled immutable code"
        make_apk(second, files)
        files["jimi_update_boot.pyc"] = b"NEWC" + b"b" * 12 + b"compiled immutable code"
        make_apk(third, files)
        self.assertEqual(protocol.apk_inventory(first)["native_id"], protocol.apk_inventory(second)["native_id"])
        self.assertNotEqual(protocol.apk_inventory(first)["native_id"], protocol.apk_inventory(third)["native_id"])

    def test_hot_pyc_headers_are_stable_but_code_body_changes_bundle(self):
        files = app_files()
        files.pop("jimitalk_phone.py")
        files.pop("jimi_liquid_ui.py")
        entry_body, helper_body = b"compiled application body", b"compiled unchanged UI body"
        files["jimitalk_phone.pyc"] = b"MAGC" + b"a" * 12 + entry_body
        files["jimi_liquid_ui.pyc"] = b"MAGC" + b"a" * 12 + helper_body
        first, second, changed = (self.root / name for name in ("one.apk", "two.apk", "changed.apk"))
        make_apk(first, files)
        files["jimitalk_phone.pyc"] = b"MAGC" + b"b" * 12 + entry_body
        files["jimi_liquid_ui.pyc"] = b"MAGC" + b"c" * 12 + helper_body
        make_apk(second, files)
        files["jimitalk_phone.pyc"] = b"MAGC" + b"d" * 12 + b"compiled changed application body"
        make_apk(changed, files)
        a, b, c = map(protocol.apk_inventory, (first, second, changed))
        self.assertEqual(a["native_id"], b["native_id"])
        self.assertEqual(a["native_id"], c["native_id"])
        self.assertEqual(a["bundle_fingerprint"], b["bundle_fingerprint"])
        self.assertNotEqual(a["bundle_fingerprint"], c["bundle_fingerprint"])
        for name, body in (("jimitalk_phone.pyc", entry_body), ("jimi_liquid_ui.pyc", helper_body)):
            self.assertEqual(a["files"][name], b["files"][name])
            self.assertEqual(a["files"][name]["data"], b"MAGC" + b"\0" * 12 + body)
        self.assertEqual(a["files"]["jimi_liquid_ui.pyc"], c["files"]["jimi_liquid_ui.pyc"])
        self.assertNotEqual(a["files"]["jimitalk_phone.pyc"]["sha256"], c["files"]["jimitalk_phone.pyc"]["sha256"])

    def test_inventory_disables_hot_without_bootstrap_trust_dependencies_or_native(self):
        for missing in ("jimi_update_boot.py", "jimi_update_client.py", "jimi_update_protocol.py", "jimi_update_trust.json", "pyproject.toml", "jimitalk_phone.py"):
            files = app_files()
            files.pop(missing)
            candidate = self.root / (missing.replace(".", "-") + ".apk")
            make_apk(candidate, files)
            with self.subTest(missing=missing):
                self.assertEqual(protocol.apk_inventory(candidate)["files"], {})
        no_native = self.root / "no-native.apk"
        no_native.write_bytes(zip_bytes({"assets/app.zip": zip_bytes(app_files())}))
        self.assertEqual(protocol.apk_inventory(no_native)["files"], {})

    def test_inventory_accepts_alternate_asset_and_application_root(self):
        candidate = self.root / "alternate.apk"
        make_apk(candidate, app_path="assets/flutter_assets/python/app.zip", root="app/")
        self.assertIn("jimitalk_phone.py", protocol.apk_inventory(candidate)["files"])

    def test_inventory_accepts_case_sensitive_android_resources(self):
        candidate = self.root / "case-resources.apk"
        make_apk(candidate, native={"res/RV.png": b"first", "res/Rv.png": b"second"})
        self.assertIn("jimitalk_phone.py", protocol.apk_inventory(candidate)["files"])

    def test_kotlin_module_colons_are_allowed_only_in_outer_apk_metadata(self):
        name = "META-INF/me.him188.ani:app-data.kotlin_module"
        candidate = self.root / "kotlin-metadata.apk"
        make_apk(candidate, native={name: b"Kotlin module metadata"})
        self.assertIn("jimitalk_phone.py", protocol.apk_inventory(candidate)["files"])
        with self.assertRaises(ValueError):
            protocol.safe_relative_path(name)
        self.assertFalse(protocol.is_hot_path(name))
        with self.assertRaises(ValueError):
            protocol._runtime_zip_fingerprint(zip_bytes({name: b"metadata"}))
        files = app_files()
        files[name] = b"metadata must never become a local snapshot path"
        make_apk(candidate, files)
        with self.assertRaises(ValueError):
            protocol.apk_inventory(candidate)

    def test_kotlin_metadata_exception_does_not_allow_other_unsafe_apk_paths(self):
        candidate = self.root / "unsafe-metadata.apk"
        for name in (
            "META-INF/a:b.kotlin_module:extra", "META-INF/a:b.txt",
            "META-INF/a:b.kotlin_module/", "META-INF/a:b/c.kotlin_module",
            "META-INF/a:b.kotlin_module/../outside", "META-INF/../a:b.kotlin_module",
            "META-INF/C:/a.kotlin_module", "assets/a:b.kotlin_module",
            "META-INF/a:b.kotlin_module ", "META-INF/a:b\x00.kotlin_module",
        ):
            with self.subTest(name=name):
                make_apk(candidate, native={name: b"invalid"})
                with self.assertRaises(ValueError):
                    protocol.apk_inventory(candidate)

    def test_kotlin_metadata_apk_delta_roundtrip_preserves_exact_bytes(self):
        name = "META-INF/me.him188.ani:app-data.kotlin_module"
        old, new = self.root / "metadata-old.apk", self.root / "metadata-new.apk"
        make_apk(old, native={name: b"old module metadata"})
        files = app_files()
        files["jimitalk_phone.py"] = b"print('new')\n"
        target = make_apk(new, files, native={name: b"new module metadata"}, signing=b"exact signing block")
        for residual in (False, True):
            with self.subTest(residual=residual):
                patch = self.root / f"metadata-{residual}.patch"
                output = self.root / f"metadata-{residual}.apk"
                metadata = protocol.create_apk_delta(old, new, patch, residual=residual)
                protocol.apply_apk_delta(old, patch, output, expected_sha256=metadata["to_sha256"])
                self.assertEqual(output.read_bytes(), target)
                altered = self.rewrite_patch(patch, extra={name: b"not a patch chunk"})
                with self.assertRaises(ValueError):
                    protocol.apply_apk_delta(old, altered, output)

    def test_inventory_refuses_input_changes_during_inspection(self):
        candidate = self.root / "unstable.apk"
        make_apk(candidate)
        with patch.object(protocol, "sha256_file", side_effect=["a" * 64, "b" * 64]), self.assertRaises(ValueError):
            protocol.apk_inventory(candidate)

    def test_inventory_rejects_zip_slip_collisions_symlinks_and_bombs(self):
        for bad in ({"../outside": b"bad"}, {"assets/Icon.png": b"bad"}, {"jimi_update_boot.pyc": b"tiny"}):
            files = app_files()
            files.update(bad)
            candidate = self.root / "bad.apk"
            make_apk(candidate, files)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                protocol.apk_inventory(candidate)
        candidate = self.root / "bomb.apk"
        files = app_files()
        files["assets/bomb.txt"] = b"0" * (2 * 1024 * 1024)
        make_apk(candidate, native={"assets/app.zip": zip_bytes(files, zipfile.ZIP_DEFLATED)})
        with self.assertRaises(ValueError):
            protocol.apk_inventory(candidate)
        nested = io.BytesIO()
        with zipfile.ZipFile(nested, "w") as archive:
            for name, data in app_files().items():
                archive.writestr(name, data)
            info = zipfile.ZipInfo("assets/link.png")
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, b"../../outside")
        make_apk(candidate, native={"assets/app.zip": nested.getvalue()})
        with self.assertRaises(ValueError):
            protocol.apk_inventory(candidate)

    def test_inventory_rejects_case_collision_after_removing_application_root(self):
        files = {"src/" + name: data for name, data in app_files().items()}
        files["assets/ICON.png"] = b"ambiguous"
        candidate = self.root / "ambiguous-root.apk"
        make_apk(candidate, files)
        with self.assertRaisesRegex(ValueError, "Ambiguous application root"):
            protocol.apk_inventory(candidate)

    def test_inventory_rejects_file_and_bundle_limits(self):
        candidate = self.root / "limits.apk"
        make_apk(candidate)
        for name, value in (("MAX_FILES", 2), ("MAX_FILE_SIZE", 16), ("MAX_BUNDLE_SIZE", 64)):
            with self.subTest(name=name), patch.object(protocol, name, value), self.assertRaises(ValueError):
                protocol.apk_inventory(candidate)

    def delta_fixture(self):
        old, new = self.root / "old.apk", self.root / "new.apk"
        original = make_apk(old)
        files = app_files()
        files["jimitalk_phone.py"] = b"print('new application')\n"
        target = make_apk(new, files, signing=b"new APK signature bytes retained exactly")
        delta = self.root / "update.patch"
        metadata = protocol.create_apk_delta(old, new, delta)
        return old, new, delta, original, target, metadata

    def rewrite_patch(self, source, *, edit=None, extra=None, compression=zipfile.ZIP_STORED):
        with zipfile.ZipFile(source) as archive:
            members = {info.filename: archive.read(info) for info in archive.infolist()}
        manifest = json.loads(members["manifest.json"])
        if edit:
            edit(manifest)
        members["manifest.json"] = protocol.canonical_json(manifest)
        if extra:
            members.update(extra)
        altered = self.root / "altered.patch"
        altered.write_bytes(zip_bytes(members, compression))
        return altered

    def test_delta_exact_signed_apk_roundtrip_and_size_reduction(self):
        old, new, delta, original, target, metadata = self.delta_fixture()
        output = self.root / "result.apk"
        output.write_bytes(b"old output is replaced only on success")
        result = protocol.apply_apk_delta(old, delta, output, expected_sha256=metadata["to_sha256"])
        self.assertEqual(result, output)
        self.assertEqual(output.read_bytes(), target)
        self.assertEqual(old.read_bytes(), original)
        self.assertEqual(new.read_bytes(), target)
        self.assertLess(metadata["size"], len(target) // 4)
        self.assertEqual(metadata["sha256"], protocol.sha256_file(delta))
        with zipfile.ZipFile(delta) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertTrue(any(command["op"] == "copy" for command in manifest["commands"]))
        with zipfile.ZipFile(output) as archive:
            self.assertIn("classes.dex", archive.namelist())

    def test_delta_wrong_base_and_target_hash_do_not_replace_output(self):
        old, new, delta, original, target, metadata = self.delta_fixture()
        wrong = self.root / "wrong.apk"
        make_apk(wrong, signing=b"different old signature")
        output = self.root / "result.apk"
        output.write_bytes(b"preserve")
        for source, expected in ((wrong, None), (old, "0" * 64)):
            with self.subTest(source=source), self.assertRaises(ValueError):
                protocol.apply_apk_delta(source, delta, output, expected)
            self.assertEqual(output.read_bytes(), b"preserve")
        self.assertEqual(old.read_bytes(), original)

    def test_delta_rejects_out_of_bounds_commands_sizes_and_zip_slip(self):
        old, new, delta, original, target, metadata = self.delta_fixture()
        output = self.root / "result.apk"
        output.write_bytes(b"preserve")
        def copy_outside(manifest):
            next(c for c in manifest["commands"] if c["op"] == "copy")["offset"] = manifest["from_size"]
        def negative_offset(manifest):
            next(c for c in manifest["commands"] if c["op"] == "copy")["offset"] = -1
        def negative_length(manifest):
            manifest["commands"][0]["length"] = -1
        def excessive_output(manifest):
            manifest["output_size"] = protocol.MAX_APK_SIZE + 1
        def extra_output(manifest):
            manifest["output_size"] -= 1
        def unknown_op(manifest):
            manifest["commands"][0]["op"] = "exec"
        def bad_path(manifest):
            next(c for c in manifest["commands"] if c["op"] == "literal")["path"] = "../outside"
        for edit in (copy_outside, negative_offset, negative_length, excessive_output, extra_output, unknown_op, bad_path):
            malformed = self.rewrite_patch(delta, edit=edit)
            with self.subTest(edit=edit.__name__), self.assertRaises(ValueError):
                protocol.apply_apk_delta(old, malformed, output)
            self.assertEqual(output.read_bytes(), b"preserve")
        for extra in ({"../outside": b"bad"}, {"unused": b"bad"}):
            malformed = self.rewrite_patch(delta, extra=extra)
            with self.assertRaises(ValueError):
                protocol.apply_apk_delta(old, malformed, output)
        with patch.object(protocol, "MAX_COMMANDS", 1), self.assertRaises(ValueError):
            protocol.apply_apk_delta(old, delta, output)
        self.assertEqual(old.read_bytes(), original)
        self.assertFalse(list(self.root.glob(".jimi-update-*.tmp")))

    def test_delta_rejects_corrupt_chunk_and_final_target_hash(self):
        old, new, delta, original, target, metadata = self.delta_fixture()
        with zipfile.ZipFile(delta) as archive:
            name = next(name for name in archive.namelist() if name.startswith("chunks/"))
            data = archive.read(name)
        malformed = self.rewrite_patch(delta, extra={name: bytes([data[0] ^ 1]) + data[1:]})
        output = self.root / "result.apk"
        output.write_bytes(b"preserve")
        with self.assertRaises(ValueError):
            protocol.apply_apk_delta(old, malformed, output)
        malformed = self.rewrite_patch(delta, edit=lambda manifest: manifest.update(to_sha256="0" * 64))
        with self.assertRaises(ValueError):
            protocol.apply_apk_delta(old, malformed, output)
        self.assertEqual(output.read_bytes(), b"preserve")
        self.assertFalse(list(self.root.glob(".jimi-update-*.tmp")))

    def test_delta_rejects_compression_bomb_and_input_overwrite(self):
        old, new, delta, original, target, metadata = self.delta_fixture()
        malformed = self.rewrite_patch(delta, extra={"chunks/999999.bin": b"0" * (2 * 1024 * 1024)}, compression=zipfile.ZIP_DEFLATED)
        with self.assertRaises(ValueError):
            protocol.apply_apk_delta(old, malformed, self.root / "result.apk")
        for output in (old, delta):
            with self.subTest(output=output), self.assertRaises(ValueError):
                protocol.apply_apk_delta(old, delta, output)
        for output in (old, new):
            with self.subTest(output=output), self.assertRaises(ValueError):
                protocol.create_apk_delta(old, new, output)
        self.assertEqual(old.read_bytes(), original)
        self.assertEqual(new.read_bytes(), target)

    def test_delta_identical_apk_still_reconstructs_exactly(self):
        old = self.root / "same.apk"
        expected = make_apk(old)
        delta = self.root / "same.patch"
        metadata = protocol.create_apk_delta(old, old, delta)
        result = protocol.apply_apk_delta(old, delta, self.root / "same-output.apk")
        self.assertEqual(result.read_bytes(), expected)
        self.assertEqual(metadata["from_sha256"], metadata["to_sha256"])


if __name__ == "__main__":
    unittest.main()
