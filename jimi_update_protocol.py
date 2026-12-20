"""Bounded, standard-library update primitives shared by publisher and phone.

Envelope signatures are RSA PKCS#1 v1.5 / SHA-256 over ``canonical_json(payload)``.
An APK delta copies exact byte ranges, including unchanged regions inside changed
members. New bytes are DEFLATE-compressed in the transport only; APK members are
never re-encoded. Applying a delta reproduces the signed APK byte for byte, using
the original schema-1 copy/literal commands understood by existing phones.
"""
from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import hmac
import io
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import tempfile
import tomllib
import zipfile
import zlib

# 发布器与手机共用纯本地协议：不联网、不执行 APK 内代码，所有归档读取都受数量/大小/路径约束。
# native_id 表示不可热替换部分的内容兼容性，bundle_fingerprint 表示完整 UI 快照；均不是版本号。
# 接手导航：server 负责发布，client 负责下载/计划，boot 在导入热更新代码前验证并选择槽。
# 这三份更新核心固定在 APK 中；“普通 Python 可以热更新”不能推广到本模块本身。
# 修改归档边界/兼容指纹前看 docs/ARCHITECTURE.md 与 HYBRID_UPDATES.md，并用旧包兼容测试确认。
MAX_FILE_SIZE = 32 * 1024 * 1024
MAX_BUNDLE_SIZE = 256 * 1024 * 1024
MAX_FILES = 2000
MAX_PATH_LENGTH = 240
MAX_APK_SIZE = 1024 * 1024 * 1024
MAX_PATCH_SIZE = MAX_APK_SIZE
MAX_ZIP_MEMBERS = 20000
MAX_ZIP_TOTAL = 2 * MAX_APK_SIZE
MAX_COMMANDS = 20000
MAX_MANIFEST_SIZE = 8 * 1024 * 1024
CURRENT_CHALLENGE_HEADER = "X-JIMI-Update-Challenge"
MAX_LITERAL_SIZE = 16 * 1024 * 1024
_BLOCK = 1024 * 1024
# Publisher-only bounded matching. Content anchors survive insertions/removals
# and do not depend on the member's offset in the rebuilt APK. Search runs in C
# (bytes/regex); never scan a large library one Python iteration per byte.
_MATCH_MAX_MEMBER = 64 * 1024 * 1024
_MATCH_ANCHOR = re.compile(b"[\x11\x22\x33\x44\x55\x66\x77\x88\x99\xaa\xbb\xcc\xdd\xee\xff]\x00")
_MATCH_KEY = 32
_MATCH_MIN = 256
_MATCH_LIMIT = 4000
_MATCH_SCAN_LIMIT = 262144
_HASH = re.compile(r"^[0-9a-f]{64}$")
_MODULE = re.compile(r"^jimi_[a-z0-9_]+\.(?:py|pyc)$")
_CORE = ("jimi_update_protocol", "jimi_update_client", "jimi_update_boot")
_DIGEST_INFO_SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")
_ANDROID_NAMESPACE = "http://schemas.android.com/apk/res/android"
_ANDROID_VERSIONS = {"versionCode": 0x0101021B, "versionName": 0x0101021C,
                     "versionCodeMajor": 0x01010576}
_RUNTIME_ZIPS = frozenset(("assets/stdlib.zip", "assets/sitepackages.zip", "assets/extract.zip"))
_ART_PROFILES = frozenset(("assets/dexopt/baseline.prof", "assets/dexopt/baseline.profm"))
_EXECUTABLE_SUFFIXES = frozenset((
    ".py", ".pyc", ".pyo", ".so", ".dll", ".exe", ".dex", ".apk",
    ".zip", ".whl", ".sh", ".bat", ".cmd", ".ps1", ".js", ".jar",
))


def canonical_json(value) -> bytes:
    # 签名双方必须生成完全相同字节；排序键并拒绝 NaN、非字符串键和过深结构，消除解释歧义。
    """Return deterministic UTF-8 JSON; reject ambiguous/non-JSON input types."""
    def check(item, depth=0):
        if depth > 64:
            raise ValueError("JSON nesting is too deep")
        if item is None or type(item) in (str, bool, int):
            return
        if type(item) is float and math.isfinite(item):
            return
        if type(item) is list:
            for child in item:
                check(child, depth + 1)
            return
        if type(item) is dict:
            for key, child in item.items():
                if type(key) is not str:
                    raise ValueError("JSON object keys must be strings")
                check(child, depth + 1)
            return
        raise ValueError("Unsupported JSON value")
    check(value)
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ValueError("Invalid canonical JSON") from exc


def _public_numbers(public_key):
    if type(public_key) is not dict or set(public_key) != {"n", "e"}:
        raise ValueError("Public key must contain n and e")
    encoded = public_key["n"]
    if (type(encoded) is not str or len(encoded) > 2048
            or not re.fullmatch(r"[0-9a-fA-F]+", encoded)):
        raise ValueError("Invalid RSA modulus")
    n = int(encoded, 16)
    e = public_key["e"]
    if type(e) is not int or e != 65537 or not 2048 <= n.bit_length() <= 8192 or n % 2 == 0:
        raise ValueError("Unsupported RSA public key")
    return n, e


def key_id(public_key) -> str:
    n, e = _public_numbers(public_key)
    return hashlib.sha256(canonical_json({"n": format(n, "x"), "e": e})).hexdigest()


def verify_envelope(envelope, public_key) -> dict:
    # 只按固定公钥验证严格 PKCS#1 v1.5/SHA-256 编码，完整比较填充块；不接受响应自带的新公钥。
    # 验签返回 payload 后，调用方还要验证具体业务字段和发布状态，不能直接当作可执行清单。
    """Return the authenticated schema-1 payload, or raise ``ValueError``."""
    n, e = _public_numbers(public_key)
    if type(envelope) is not dict or set(envelope) != {"payload", "signature", "key_id"}:
        raise ValueError("Invalid signed envelope")
    payload = envelope["payload"]
    if type(payload) is not dict or type(payload.get("schema")) is not int or payload["schema"] != 1:
        raise ValueError("Unsupported envelope schema")
    if (type(envelope["key_id"]) is not str or not _HASH.fullmatch(envelope["key_id"])
            or not hmac.compare_digest(envelope["key_id"], key_id(public_key))):
        raise ValueError("Untrusted signing key")
    signature = envelope["signature"]
    size = (n.bit_length() + 7) // 8
    if type(signature) is not str or len(signature) > 4 * ((size + 2) // 3):
        raise ValueError("Invalid signature encoding")
    try:
        raw = base64.b64decode(signature, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Invalid signature encoding") from exc
    if len(raw) != size or int.from_bytes(raw, "big") >= n:
        raise ValueError("Invalid signature size")
    digest = _DIGEST_INFO_SHA256 + hashlib.sha256(canonical_json(payload)).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    actual = pow(int.from_bytes(raw, "big"), e, n).to_bytes(size, "big")
    if not hmac.compare_digest(actual, expected):
        raise ValueError("Invalid envelope signature")
    return payload


def current_proof_payload(nonce, envelope):
    """Bind a client's fresh challenge to the exact signed publication (or no release)."""
    if not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{32}", nonce):
        raise ValueError("Invalid update challenge")
    signature = "" if envelope is None else envelope["signature"]
    if envelope is not None and (not isinstance(signature, str) or not signature):
        raise ValueError("Invalid publication signature")
    return {"schema": 1, "purpose": "jimi.mobile-update.current.v1",
            "nonce": nonce, "manifest_signature": signature}


def _hash_stream(stream, limit=None):
    digest, count = hashlib.sha256(), 0
    while True:
        block = stream.read(_BLOCK)
        if not block:
            break
        count += len(block)
        if limit is not None and count > limit:
            raise ValueError("File exceeds size limit")
        digest.update(block)
    return digest.hexdigest(), count


def sha256_file(path) -> str:
    with open(path, "rb") as stream:
        return _hash_stream(stream)[0]


def safe_relative_path(path) -> str:
    # 同时满足 Android/POSIX 与 Windows 的安全子路径要求，拒绝上跳、盘符、保留名及尾空格。
    """Validate an archive/update path without touching the filesystem."""
    if (type(path) is not str or not path or len(path) > MAX_PATH_LENGTH
            or any(char in path for char in '\\:*?"<>|') or path.startswith("/")
            or any(ord(char) < 32 or ord(char) == 127 for char in path)):
        raise ValueError("Unsafe relative path")
    pieces = path.split("/")
    if any(part in ("", ".", "..") or part.endswith((".", " ")) for part in pieces):
        raise ValueError("Unsafe relative path")
    for part in pieces:
        if re.fullmatch(r"(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", part):
            raise ValueError("Reserved relative path")
    return path


def is_hot_path(path) -> bool:
    # 输入为 app.zip 中相对手机入口的路径。顶层 jimi_reco_mobile.py 可热替换，
    # 它导入的 jimi_reco/engine.py 却属于子包，变化会影响 native_id。
    # 排查“明明只改了 Python 为什么还要安装”时，检查变更涉及的每个文件。
    # 热替换边界只允许入口、非更新核心 jimi 模块和非可执行 assets；原生代码/依赖/信任根留在 APK。
    try:
        safe_relative_path(path)
    except ValueError:
        return False
    if path in ("jimitalk_phone.py", "jimitalk_phone.pyc"):
        return True
    if "/" not in path and _MODULE.fullmatch(path) and not path.startswith("jimi_update_"):
        return True
    if path.startswith("assets/"):
        pieces = path.split("/")
        return (not any(part.startswith(".") for part in pieces)
                and PurePosixPath(path).suffix.lower() not in _EXECUTABLE_SUFFIXES)
    return False


def _zip_infos(archive, *, app=False, apk=False):
    # 外层 APK 不解包，可保留合法大小写差异；会落盘的 app 快照按 casefold 去重避免跨平台覆盖。
    # 逐项检查压缩方式、文件类型与展开比例，再累加总量，阻止归档炸弹或链接成员进入更新目录。
    infos = archive.infolist()
    if len(infos) > (MAX_FILES if app else MAX_ZIP_MEMBERS):
        raise ValueError("Archive contains too many files")
    seen, total = set(), 0
    maximum = MAX_FILE_SIZE if app else MAX_BUNDLE_SIZE
    for info in infos:
        name = info.filename[:-1] if info.is_dir() else info.filename
        # Kotlin's Android module names may contain a group/artifact colon.
        # These exact outer APK entries stay inside the APK and are never
        # extracted as Windows paths. App/runtime/patch ZIPs remain strict.
        if (apk and not info.is_dir()
                and re.fullmatch(r"META-INF/[A-Za-z0-9][A-Za-z0-9_.-]*:[A-Za-z0-9][A-Za-z0-9_.-]*\.kotlin_module", name)):
            safe_relative_path(name.replace(":", "-"))
        else:
            safe_relative_path(name)
        # Android resource names can legitimately differ only by case. Outer
        # APK members are never extracted; app snapshots reject such collisions.
        collision = name.casefold() if app else name
        if collision in seen:
            raise ValueError("Duplicate archive path")
        seen.add(collision)
        mode = info.external_attr >> 16
        if mode and stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise ValueError("Archive member is not a regular file")
        if info.flag_bits & 1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError("Unsupported ZIP member")
        if info.file_size < 0 or info.compress_size < 0 or info.file_size > maximum:
            raise ValueError("Archive member exceeds size limit")
        if info.file_size > _BLOCK and info.file_size > 500 * max(1, info.compress_size):
            raise ValueError("Suspicious ZIP expansion ratio")
        total += info.file_size
        if total > (MAX_BUNDLE_SIZE if app else MAX_ZIP_TOTAL):
            raise ValueError("Archive exceeds expanded size limit")
    return infos


def _read_member(archive, info, maximum=MAX_FILE_SIZE):
    if info.file_size > maximum:
        raise ValueError("Archive member exceeds size limit")
    with archive.open(info) as stream:
        data = stream.read(maximum + 1)
    if len(data) != info.file_size or len(data) > maximum:
        raise ValueError("Incorrect archive member size")
    return data


def _dependency_bytes(data):
    # 发布版本文字不会影响运行兼容；Python 依赖、构建系统与原生插件配置仍参与指纹计算。
    """Project release versions do not change the dependency compatibility ID."""
    try:
        config = tomllib.loads(data.decode("utf-8"))
        project = config.get("project", {})
        if type(project) is not dict:
            raise ValueError("Invalid project dependency table")
        selected = {name: project[name] for name in
                    ("requires-python", "dependencies", "optional-dependencies", "dynamic")
                    if name in project}
        if "build-system" in config:
            selected["build-system"] = config["build-system"]
        flet = config.get("tool", {}).get("flet", {})
        if type(flet) is not dict:
            raise ValueError("Invalid native package configuration")
        selected["native-packages"] = {name: flet[name] for name in
                                       ("dev_packages", "flutter", "android", "ios", "macos", "windows", "linux")
                                       if name in flet}
        # TOML dates cannot appear in relevant package configuration; reject
        # unsupported values instead of constructing a misleading fingerprint.
        return canonical_json(selected)
    except (ValueError, UnicodeError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid Python dependency configuration") from exc


def _normalized_code(path, data):
    if path.endswith(".pyc"):
        if len(data) < 16:
            raise ValueError("Truncated Python bytecode")
        # Preserve the interpreter magic, ignore timestamp/hash/size headers.
        return data[:4] + data[16:]
    return data


def _app_fingerprint_member(path):
    # Build housekeeping bundled by older Flet builds has no runtime meaning.
    # Unknown executable/dependency files are retained conservatively.
    parts = path.split("/")
    if any(part in (".git", ".pytest_cache", "__pycache__", "tests") for part in parts):
        return False
    if PurePosixPath(path).suffix.lower() in (".md", ".txt"):
        return PurePosixPath(path).name in ("requirements.txt", "constraints.txt")
    return path not in (".gitignore", "AGENTS.md")


def _runtime_record_fingerprint(path, data, member_names):
    # 只归一化已明确未打包的 Windows 启动器哈希；不理解的 RECORD 格式按原字节影响兼容性。
    """Ignore only absent pip-generated Windows console launcher digests.

    Cross-building Android wheels on Windows rewrites ../../bin/*.exe on
    every pip installation. RECORD retains those host launcher hashes even
    though the launchers are outside the packaged site-packages ZIP. All
    actual runtime members, other RECORD fields and unknown formats remain
    compatibility inputs. No executable bytes or Python marshal are parsed.
    """
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.dist-info/RECORD", path):
        return data
    try:
        if b"\0" in data:
            return data
        rows, normalized = [], False
        reader = csv.reader(io.StringIO(data.decode("utf-8"), newline=""), strict=True)
        for row in reader:
            if len(rows) >= MAX_ZIP_MEMBERS or len(row) != 3:
                return data
            name, digest, size = row
            if (re.fullmatch(r"\.\./\.\./bin/[A-Za-z0-9_][A-Za-z0-9_.-]*\.exe", name)
                    and name not in member_names and name[6:] not in member_names
                    and re.fullmatch(r"sha256=[A-Za-z0-9_-]{43}", digest)
                    and re.fullmatch(r"[0-9]{1,20}", size)):
                row = [name, "JIMI-EXTERNAL-WINDOWS-CONSOLE", ""]
                normalized = True
            rows.append(row)
        if normalized:
            return b"JIMI-RUNTIME-RECORD-SEMANTICS-1\0" + canonical_json(rows)
    except (UnicodeError, csv.Error, ValueError):
        pass
    # A malformed or unrecognized record remains byte-for-byte significant.
    return data


def _runtime_zip_fingerprint(data):
    # 比较运行库实际路径/内容而非 ZIP 时间戳；识别为 ZIP 却损坏时拒绝，不把损坏结构当普通字节。
    """Fingerprint known runtime archives by paths and actual module contents.

    SeriousPython rewrites these stored ZIPs on every Gradle build using current
    ZIP timestamps. Directory/file names and content remain compatibility inputs;
    ZIP container metadata and pyc timestamp headers do not. Unknown non-ZIP
    payloads retain their raw bytes; recognizable malformed ZIPs are rejected.
    """
    if not data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return data
    records, total = {}, 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = _zip_infos(archive)
            member_names = {info.filename for info in infos}
            for info in infos:
                total += info.file_size
                if info.file_size > MAX_FILE_SIZE or total > MAX_BUNDLE_SIZE:
                    raise ValueError("Runtime archive exceeds expanded content limits")
                if info.is_dir():
                    records[info.filename] = {"directory": True}
                    continue
                if info.filename.endswith(".pyc"):
                    normalized = _normalized_code(info.filename, _read_member(archive, info))
                    digest, actual = hashlib.sha256(normalized).hexdigest(), len(normalized)
                elif info.filename.endswith(".dist-info/RECORD"):
                    normalized = _runtime_record_fingerprint(
                        info.filename, _read_member(archive, info), member_names)
                    digest, actual = hashlib.sha256(normalized).hexdigest(), len(normalized)
                else:
                    with archive.open(info) as stream:
                        digest, actual = _hash_stream(stream, MAX_FILE_SIZE)
                    if actual != info.file_size:
                        raise ValueError("Incorrect runtime archive member size")
                records[info.filename] = {"sha256": digest, "size": actual}
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError) as exc:
        raise ValueError("Invalid runtime ZIP archive") from exc
    return b"JIMI-RUNTIME-ZIP-SEMANTICS-1\0" + canonical_json(records)


def android_manifest_fingerprint(data: bytes) -> bytes:
    # 仅忽略根 manifest 的发布版本属性；权限、组件、资源引用等语义改变仍要求安装完整 APK。
    """Canonicalize bounded Android binary XML, preserving runtime semantics.

    Only the root manifest's three Android release version attributes are
    removed, after namespace, attribute name and framework resource ID agree.
    String-pool indices are resolved lazily: unused/version strings and their
    offsets do not affect this fingerprint. Unknown or malformed structures
    retain their original bytes, conservatively requiring an APK installation.
    Layout follows AOSP androidfw/ResourceTypes.h (ResXMLTree/ResStringPool).
    """
    try:
        return _android_manifest_semantics(data)
    except (ValueError, IndexError, struct.error, UnicodeError, OverflowError):
        return data


def _android_manifest_semantics(data):
    # 手工解析 AXML 时每个偏移、字符串展开与节点数都有上界；不识别结构交给上层保守保留原文。
    if type(data) is not bytes or not 8 <= len(data) <= 4 * 1024 * 1024:
        raise ValueError("Unsupported Android XML size")
    def chunk(offset, end):
        if offset + 8 > end:
            raise ValueError("Truncated Android XML chunk")
        kind, header, size = struct.unpack_from("<HHI", data, offset)
        if header < 8 or header > size or size % 4 or offset + size > end:
            raise ValueError("Invalid Android XML chunk")
        return kind, header, size
    kind, header, size = chunk(0, len(data))
    if kind != 3 or header != 8 or size != len(data):
        raise ValueError("Unknown Android XML document")
    position, pool, offsets, resource_ids, decoded = 8, None, None, [], {}
    text_budget = 8 * 1024 * 1024
    events, elements, namespaces, root_seen, nodes, attributes_seen = [], [], [], False, 0, 0
    def string(index):
        nonlocal text_budget
        if index == 0xFFFFFFFF:
            return None
        if pool is None or index >= len(offsets):
            raise ValueError("Invalid Android string reference")
        if index in decoded:
            value = decoded[index]
            text_budget -= 6 * len(value)
            if text_budget < 0:
                raise ValueError("Android XML semantic expansion exceeds limit")
            return value
        start, end, utf8 = pool
        cursor = start + offsets[index]
        if not start <= cursor < end:
            raise ValueError("Invalid Android string offset")
        def length8(cursor):
            if cursor >= end:
                raise ValueError("Truncated UTF-8 string length")
            first = data[cursor]
            cursor += 1
            if first & 0x80:
                if cursor >= end:
                    raise ValueError("Truncated UTF-8 string length")
                return ((first & 0x7F) << 8) | data[cursor], cursor + 1
            return first, cursor
        if utf8:
            characters, cursor = length8(cursor)
            byte_count, cursor = length8(cursor)
            if byte_count > 32768 or cursor + byte_count >= end or data[cursor + byte_count] != 0:
                raise ValueError("Invalid UTF-8 string size")
            value = data[cursor:cursor + byte_count].decode("utf-8")
            if len(value.encode("utf-16-le")) // 2 != characters:
                raise ValueError("Incorrect Android UTF-8 character count")
        else:
            if cursor + 2 > end:
                raise ValueError("Truncated UTF-16 string length")
            characters = struct.unpack_from("<H", data, cursor)[0]
            cursor += 2
            if characters & 0x8000:
                if cursor + 2 > end:
                    raise ValueError("Truncated UTF-16 string length")
                characters = ((characters & 0x7FFF) << 16) | struct.unpack_from("<H", data, cursor)[0]
                cursor += 2
            byte_count = characters * 2
            if byte_count > 32768 or cursor + byte_count + 2 > end or data[cursor + byte_count:cursor + byte_count + 2] != b"\0\0":
                raise ValueError("Invalid UTF-16 string size")
            value = data[cursor:cursor + byte_count].decode("utf-16-le")
        decoded[index] = value
        text_budget -= 6 * len(value)
        if text_budget < 0:
            raise ValueError("Android XML semantic expansion exceeds limit")
        return value
    def typed(offset):
        value_size, reserved, value_type, value = struct.unpack_from("<HBBI", data, offset)
        if value_size != 8 or reserved or value_type not in (*range(0, 9), *range(0x10, 0x20)):
            raise ValueError("Unknown Android typed value")
        return [value_type, string(value) if value_type == 3 else value]
    while position < size:
        nodes += 1
        if nodes > 10000:
            raise ValueError("Too many Android XML chunks")
        kind, header, length = chunk(position, size)
        end, extension = position + length, position + header
        if kind == 1:
            if pool is not None or events or header != 28 or length < 28:
                raise ValueError("Invalid Android string pool")
            count, styles, flags, strings_start, styles_start = struct.unpack_from("<5I", data, position + 8)
            if (count > 20000 or styles or styles_start or flags & ~0x101
                    or strings_start < header + count * 4 or strings_start >= length):
                raise ValueError("Unsupported Android string pool")
            offsets = struct.unpack_from(f"<{count}I", data, position + header)
            pool = (position + strings_start, end, bool(flags & 0x100))
        elif kind == 0x180:
            if pool is None or events or resource_ids or header != 8 or (length - 8) // 4 > len(offsets):
                raise ValueError("Invalid Android resource map")
            resource_ids = list(struct.unpack_from(f"<{(length - 8) // 4}I", data, extension))
        else:
            if pool is None or header != 16:
                raise ValueError("Unknown Android XML node")
            if kind in (0x100, 0x101):
                if length != 24:
                    raise ValueError("Invalid namespace node")
                prefix, uri = (string(value) for value in struct.unpack_from("<II", data, extension))
                if kind == 0x100:
                    namespaces.append((prefix, uri))
                elif not namespaces or namespaces.pop() != (prefix, uri):
                    raise ValueError("Unbalanced Android namespaces")
                events.append([kind, prefix, uri])
            elif kind == 0x102:
                if length < 36:
                    raise ValueError("Truncated Android element")
                ns, name, start, item_size, count, id_index, class_index, style_index = struct.unpack_from("<II6H", data, extension)
                namespace, element_name = string(ns), string(name)
                if start != 20 or item_size != 20 or count > 512 or extension + start + count * item_size != end:
                    raise ValueError("Unsupported Android attributes")
                attributes_seen += count
                if attributes_seen > 10000 or len(elements) >= 128:
                    raise ValueError("Android XML exceeds structure limit")
                root = not elements and not root_seen
                if root and (namespace is not None or element_name != "manifest"):
                    raise ValueError("Android XML root is not manifest")
                if not elements and root_seen:
                    raise ValueError("Multiple Android XML roots")
                root_seen = True
                attrs, identities, seen = [], [], set()
                for index in range(count):
                    offset = extension + start + index * item_size
                    attr_ns, attr_name, raw = struct.unpack_from("<III", data, offset)
                    attr_namespace, attr_label = string(attr_ns), string(attr_name)
                    resource = resource_ids[attr_name] if attr_name < len(resource_ids) else 0
                    identity = (attr_namespace, attr_label, resource)
                    if identity[:2] in seen:
                        raise ValueError("Duplicate Android attribute")
                    seen.add(identity[:2])
                    # Match all three independent identifiers before omitting.
                    ignored = (root and attr_namespace is not None and attr_namespace == _ANDROID_NAMESPACE
                               and _ANDROID_VERSIONS.get(attr_label) == resource)
                    identities.append(None if ignored else list(identity))
                    raw_value, typed_value = string(raw), typed(offset + 12)
                    if not ignored:
                        attrs.append([attr_namespace, attr_label, resource, raw_value, typed_value])
                indexes = []
                for index in (id_index, class_index, style_index):
                    if index > count or (index and identities[index - 1] is None):
                        raise ValueError("Invalid Android special attribute index")
                    indexes.append(identities[index - 1] if index else None)
                attrs.sort(key=lambda item: (item[0] or "", item[1] or "", item[2]))
                events.append([kind, namespace, element_name, attrs, indexes])
                elements.append((namespace, element_name))
            elif kind == 0x103:
                if length != 24:
                    raise ValueError("Invalid Android end element")
                identity = tuple(string(value) for value in struct.unpack_from("<II", data, extension))
                if not elements or elements.pop() != identity:
                    raise ValueError("Unbalanced Android elements")
                events.append([kind, *identity])
            elif kind == 0x104:
                if length != 28 or not elements:
                    raise ValueError("Invalid Android text node")
                events.append([kind, string(struct.unpack_from("<I", data, extension)[0]), typed(extension + 4)])
            else:
                raise ValueError("Unknown Android XML chunk")
        position = end
    if not root_seen or elements or namespaces:
        raise ValueError("Incomplete Android XML document")
    return b"JIMI-AXML-SEMANTICS-1\0" + canonical_json(events)


def apk_inventory(path) -> dict:
    # 清单只读归档，热更新需同时具备固定核心、公钥、依赖描述、原生运行库及唯一入口才能启用。
    # 前后两次整体哈希排除分析期间被替换的 APK；签名信息等容器差异不能冒充原生行为变化。
    """Inspect an APK; unsafe archives fail and unsupported layouts disable hot.

    ``files`` is a complete hot snapshot, including its entry module. It is empty
    until immutable update code, pinned trust, dependency config and native
    Python runtime are all present. Native compatibility hashes APK runtime
    members and immutable/dependency members inside the application archive.
    """
    source = Path(path)
    size = source.stat().st_size
    if not 0 < size <= MAX_APK_SIZE:
        raise ValueError("APK exceeds size limit")
    original_hash = sha256_file(source)
    native, app_members, candidates = {}, {}, []
    try:
        with zipfile.ZipFile(source) as apk:
            infos = _zip_infos(apk, apk=True)
            for info in infos:
                if info.is_dir():
                    continue
                name = info.filename
                if name.startswith("assets/") and PurePosixPath(name).name == "app.zip":
                    candidates.append(info)
                    continue
                if name.upper().startswith("META-INF/"):
                    continue
                if name.startswith("assets/") and PurePosixPath(name).name == "app.zip.hash":
                    continue
                if name == "AndroidManifest.xml":
                    manifest = android_manifest_fingerprint(_read_member(apk, info, MAX_BUNDLE_SIZE))
                    native["apk/" + name] = {"sha256": hashlib.sha256(manifest).hexdigest(), "size": len(manifest)}
                    continue
                if name in _RUNTIME_ZIPS:
                    runtime_zip = _runtime_zip_fingerprint(_read_member(apk, info, MAX_BUNDLE_SIZE))
                    native["apk/" + name] = {"sha256": hashlib.sha256(runtime_zip).hexdigest(), "size": len(runtime_zip)}
                    continue
                with apk.open(info) as stream:
                    digest, actual = _hash_stream(stream, MAX_BUNDLE_SIZE)
                if actual != info.file_size:
                    raise ValueError("Incorrect APK member size")
                # These exact AndroidX baseline-profile assets only guide ART
                # optimization. Read/validate them above, but do not confuse
                # regenerated hotness hints with changed executable runtime.
                # Actual DEX, native libraries, permissions and unknown assets
                # still contribute their full compatibility hashes.
                if name in _ART_PROFILES:
                    continue
                native["apk/" + name] = {"sha256": digest, "size": actual}
            if len(candidates) == 1:
                info = candidates[0]
                data = _read_member(apk, info, MAX_BUNDLE_SIZE)
                with zipfile.ZipFile(io.BytesIO(data)) as app:
                    app_infos = _zip_infos(app, app=True)
                    roots = {i.filename.rsplit("/", 1)[0] + "/" if "/" in i.filename else ""
                             for i in app_infos if PurePosixPath(i.filename).name
                             in ("jimitalk_phone.py", "jimitalk_phone.pyc")}
                    if len(roots) == 1:
                        root = roots.pop()
                        relative_names = set()
                        for member in app_infos:
                            if member.is_dir():
                                continue
                            name = member.filename[len(root):] if member.filename.startswith(root) else member.filename
                            safe_relative_path(name)
                            folded = name.casefold()
                            if folded in relative_names:
                                raise ValueError("Ambiguous application root")
                            relative_names.add(folded)
                            app_members[name] = _read_member(app, member)
                    else:
                        native["apk/" + info.filename] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            elif candidates:
                # Multiple possible application archives cannot identify a safe
                # entry root, but still contribute to APK compatibility.
                for info in candidates:
                    with apk.open(info) as stream:
                        digest, actual = _hash_stream(stream, MAX_BUNDLE_SIZE)
                    native["apk/" + info.filename] = {"sha256": digest, "size": actual}
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError) as exc:
        raise ValueError("Invalid APK archive") from exc
    # 到这里已完成 APK 外层扫描，现在将 app.zip 的内容分流。完整 APK 的 sha256
    # 用作差分基准，native_id 判断手机可否直接运行目标快照，bundle_fingerprint
    # 比较目标快照内容。这三者回答的问题不同，不能只用其中一个判断是否需要更新。
    hot = {}
    for name, data in app_members.items():
        if is_hot_path(name):
            if name.endswith(".pyc"):
                if len(data) < 16:
                    raise ValueError("Truncated hot Python bytecode")
                # SourcelessFileLoader uses the magic and marshalled code, not
                # timestamp/hash/size metadata. Stable headers let unchanged
                # modules be reused across separate APK compilations.
                data = data[:4] + b"\0" * 12 + data[16:]
            hot[name] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "data": data}
        elif _app_fingerprint_member(name):
            # 运行依赖按实际打包的字节参与计算。_normalized_code 对普通 .py 原样返回，
            # 所以这里的文件即便只改注释，也可能改变后续发行包的兼容指纹。
            normalized = _dependency_bytes(data) if PurePosixPath(name).name == "pyproject.toml" else _normalized_code(name, data)
            native["app/" + name] = {"sha256": hashlib.sha256(normalized).hexdigest(), "size": len(normalized)}
    has_core = all(any(core + ext in app_members for ext in (".py", ".pyc")) for core in _CORE)
    has_entry = any(name in hot for name in ("jimitalk_phone.py", "jimitalk_phone.pyc"))
    has_native = (any(name.startswith("apk/lib/") and name.endswith(".so") for name in native)
                  and any(re.fullmatch(r"apk/classes(?:\d+)?\.dex", name) for name in native))
    has_config = "pyproject.toml" in app_members
    has_trust = bool(app_members.get("jimi_update_trust.json"))
    if not (has_core and has_entry and has_native and has_config and has_trust):
        hot = {}
    records = {name: {"sha256": entry["sha256"], "size": entry["size"]} for name, entry in hot.items()}
    if source.stat().st_size != size or sha256_file(source) != original_hash:
        raise ValueError("APK changed during inventory")
    return {"sha256": original_hash, "size": size,
            "native_id": hashlib.sha256(canonical_json(native)).hexdigest(),
            "bundle_fingerprint": hashlib.sha256(canonical_json(records)).hexdigest(), "files": hot}


def _hash_range(stream, offset, length):
    stream.seek(offset)
    digest = hashlib.sha256()
    while length:
        block = stream.read(min(_BLOCK, length))
        if not block:
            raise ValueError("Truncated APK range")
        digest.update(block)
        length -= len(block)
    return digest.hexdigest()


def _raw_spans(path):
    # 差分直接复用 ZIP 中已压缩字节，先校验本地头偏移与区间不重叠，不通过解压重打包重建 APK。
    size = Path(path).stat().st_size
    if not 0 < size <= MAX_APK_SIZE:
        raise ValueError("APK exceeds size limit")
    spans = []
    try:
        with zipfile.ZipFile(path) as archive, open(path, "rb") as stream:
            infos = _zip_infos(archive, apk=True)
            for info in infos:
                if info.header_offset < 0:
                    raise ValueError("Invalid ZIP header offset")
                stream.seek(info.header_offset)
                header = stream.read(30)
                if len(header) != 30 or header[:4] != b"PK\x03\x04":
                    raise ValueError("Invalid local ZIP header")
                fields = struct.unpack("<4s5H3L2H", header)
                offset = info.header_offset + 30 + fields[-2] + fields[-1]
                end = offset + info.compress_size
                if offset > archive.start_dir or end > archive.start_dir or end > size:
                    raise ValueError("ZIP member extends beyond local data")
                if info.compress_size:
                    identity = (info.filename, info.compress_type, info.file_size, info.CRC,
                                info.compress_size, _hash_range(stream, offset, info.compress_size))
                    spans.append((offset, info.compress_size, identity))
            spans.sort()
            previous = 0
            for offset, length, _ in spans:
                if offset < previous:
                    raise ValueError("Overlapping ZIP members")
                previous = offset + length
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError) as exc:
        raise ValueError("Invalid APK archive") from exc
    return size, spans


def _different_paths(output, *inputs):
    resolved = str(Path(output).resolve()).casefold()
    for source in inputs:
        if resolved == str(Path(source).resolve()).casefold():
            raise ValueError("Output must not replace an input file")
        if Path(output).exists() and os.path.samefile(output, source):
            raise ValueError("Output must not replace an input file")


def _temporary_output(output):
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".jimi-update-", suffix=".tmp", dir=destination.parent)
    return destination, descriptor, Path(temporary)


def _common_bytes(left, right, a, b, maximum, *, backward=False):
    """Length of an exact common range; comparisons execute in bounded C slices."""
    matched = 0
    def same(count):
        if backward:
            return left[a - matched - count:a - matched] == right[b - matched - count:b - matched]
        return left[a + matched:a + matched + count] == right[b + matched:b + matched + count]
    while matched < maximum:
        amount = min(64 * 1024, maximum - matched)
        if same(amount):
            matched += amount
            continue
        low, high = 0, amount
        while high - low > 1:
            middle = (low + high) // 2
            if same(middle):
                low = middle
            else:
                high = middle
        return matched + low
    return matched


def _member_matches(old, new, *, limit=_MATCH_LIMIT):
    # 有界锚点搜索只影响压缩率；匹配遗漏可退回 literal，正确性最终由目标整包哈希保证。
    """Return disjoint (new offset, old offset, length) exact byte ranges.

    A small number of alternative anchors handles repeated machine instructions.
    The match budget bounds manifest size and adversarial repeated input. Missing
    an anchor only increases transport size; output correctness is hash checked.
    """
    prefix = _common_bytes(old, new, 0, 0, min(len(old), len(new)))
    suffix = _common_bytes(old, new, len(old), len(new), min(len(old), len(new)) - prefix,
                           backward=True)
    matches = [(0, 0, prefix)] if prefix >= _MATCH_MIN else []
    begin = prefix if matches else 0
    end_old, end_new = len(old) - suffix, len(new) - suffix
    index, cursor = {}, begin
    while cursor + _MATCH_KEY <= end_old:
        anchor = _MATCH_ANCHOR.search(old, cursor, end_old - _MATCH_KEY + 2)
        if anchor is None:
            break
        position = anchor.start()
        key = old[position:position + _MATCH_KEY]
        positions = index.setdefault(key, [])
        if len(positions) < 4:
            positions.append(position)
        cursor = position + 128
    cursor, consumed, scans = begin, begin, 0
    while (index and cursor + _MATCH_KEY <= end_new and len(matches) < limit
           and scans < _MATCH_SCAN_LIMIT):
        anchor = _MATCH_ANCHOR.search(new, cursor, end_new - _MATCH_KEY + 2)
        if anchor is None:
            break
        scans += 1
        position = anchor.start()
        best = None
        for old_position in index.get(new[position:position + _MATCH_KEY], ()):
            before = _common_bytes(old, new, old_position, position,
                                   min(old_position, position - consumed), backward=True)
            after = _common_bytes(old, new, old_position, position,
                                  min(end_old - old_position, end_new - position))
            length = before + after
            if length >= _MATCH_MIN and (best is None or length > best[2]):
                best = (position - before, old_position - before, length)
        if best:
            matches.append(best)
            consumed = best[0] + best[2]
            cursor = consumed
        else:
            cursor = position + 1
    if suffix >= _MATCH_MIN:
        matches.append((end_new, end_old, suffix))
    return matches


def _xor_bytes(left, right):
    # Big-int XOR is implemented in C; callers bound each buffer to <=1 MiB.
    if len(left) != len(right):
        raise ValueError("Incorrect residual source size")
    return (int.from_bytes(left, "little") ^ int.from_bytes(right, "little")).to_bytes(len(left), "little")


def create_apk_delta(old_path, new_path, output_path, *, residual=False) -> dict:
    # 目标是还原构建机产出的已签名 APK，连 ZIP 目录、偏移与签名区都要一致。
    # 因此以原始字节区间寻找重复内容。不能把相同文件解压再压回去替代复制，
    # 即使解压后的内容相同，压缩字节变化也会导致 apply_apk_delta 的整包校验失败。
    # schema 1 复制/直写兼容旧端，schema 2 可对相近字节做 XOR 残差；不能覆盖任何输入文件。
    # 补丁写临时文件且再次核对输入哈希后才改名；发布器只保留值得节省流量的差分。
    _different_paths(output_path, old_path, new_path)
    old_size, old_spans = _raw_spans(old_path)
    new_size, new_spans = _raw_spans(new_path)
    old_hash, new_hash = sha256_file(old_path), sha256_file(new_path)
    lookup = {identity: (offset, length) for offset, length, identity in old_spans}
    by_name = {identity[0]: (offset, length) for offset, length, identity in old_spans}
    ranges = []
    def append(op, offset, length, sources=()):
        if not length:
            return
        if (ranges and not sources and not ranges[-1][3]
                and ranges[-1][0] == op and ranges[-1][1] + ranges[-1][2] == offset):
            previous = ranges.pop()
            length += previous[2]
            offset = previous[1]
        ranges.append((op, offset, length, sources))
    cursor = 0
    with open(old_path, "rb") as original, open(new_path, "rb") as target:
        for member_index, (offset, length, identity) in enumerate(new_spans):
            append("literal", cursor, offset - cursor)
            if identity in lookup:
                old_offset, old_length = lookup[identity]
                append("copy", old_offset, old_length)
            else:
                candidate = by_name.get(identity[0])
                matches = []
                # Leave space for headers, remaining ZIP members and literal
                # splitting; extreme inputs fall back to compressed literals.
                match_budget = min(_MATCH_LIMIT, (MAX_COMMANDS - len(ranges)
                    - 2 * (len(new_spans) - member_index) - MAX_APK_SIZE // _BLOCK - 16) // 2)
                if (candidate and min(length, candidate[1]) >= _MATCH_MIN
                        and max(length, candidate[1]) <= _MATCH_MAX_MEMBER
                        and match_budget > 0):
                    original.seek(candidate[0])
                    target.seek(offset)
                    matches = _member_matches(original.read(candidate[1]), target.read(length), limit=match_budget)
                within = 0
                previous_delta = 0
                for new_start, old_start, amount in matches:
                    source_offsets = ()
                    if residual and candidate:
                        source_offsets = tuple(dict.fromkeys(
                            candidate[0] + within + shift
                            for shift in (previous_delta, old_start - new_start, 0)
                            if 0 <= within + shift
                            and within + shift + new_start - within <= candidate[1]))
                    append("literal", offset + within, new_start - within, source_offsets)
                    append("copy", candidate[0] + old_start, amount)
                    within = new_start + amount
                    previous_delta = old_start - new_start
                source_offsets = ()
                if residual and candidate:
                    source_offsets = tuple(dict.fromkeys(
                        candidate[0] + within + shift for shift in (previous_delta, candidate[1] - length, 0)
                        if 0 <= within + shift and within + shift + length - within <= candidate[1]))
                append("literal", offset + within, length - within, source_offsets)
            cursor = offset + length
    append("literal", cursor, new_size - cursor)
    destination, descriptor, temporary = _temporary_output(output_path)
    os.close(descriptor)
    commands = []
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED,
                             compresslevel=9, allowZip64=True) as patch, open(new_path, "rb") as source, \
                open(old_path, "rb") as original:
            for op, offset, length, sources in ranges:
                if op == "copy":
                    commands.append({"op": op, "offset": offset, "length": length})
                    continue
                source.seek(offset)
                consumed = 0
                while length:
                    # <=1 MiB keeps even a zero-filled literal inside old
                    # clients' expansion-ratio limits; unchanged decoder works.
                    amount = min(length, MAX_LITERAL_SIZE, _BLOCK)
                    data = source.read(amount)
                    if len(data) != amount:
                        raise ValueError("APK changed while making delta")
                    encoded, residual_offset = data, None
                    if sources and amount >= _MATCH_MIN:
                        best_size = len(zlib.compress(data, 9))
                        for start in sources:
                            original.seek(start + consumed)
                            candidate = _xor_bytes(original.read(amount), data)
                            compressed_size = len(zlib.compress(candidate, 9))
                            if compressed_size + 64 < best_size:
                                encoded, residual_offset, best_size = candidate, start + consumed, compressed_size
                    name = f"chunks/{len(commands):06d}.bin"
                    patch.writestr(name, encoded)
                    command = {"op": "literal" if residual_offset is None else "xor", "path": name,
                               "length": amount, "sha256": hashlib.sha256(encoded).hexdigest()}
                    if residual_offset is not None:
                        command["offset"] = residual_offset
                    commands.append(command)
                    length -= amount
                    consumed += amount
            if len(commands) > MAX_COMMANDS:
                raise ValueError("Delta has too many commands")
            manifest = {"schema": 2 if residual else 1,
                        "format": "jimi-apk-byte-delta" if residual else "jimi-apk-member-delta", "from_sha256": old_hash,
                        "to_sha256": new_hash, "from_size": old_size, "output_size": new_size,
                        "commands": commands}
            encoded = canonical_json(manifest)
            if len(encoded) > MAX_MANIFEST_SIZE:
                raise ValueError("Delta manifest is too large")
            patch.writestr("manifest.json", encoded)
        if temporary.stat().st_size > MAX_PATCH_SIZE:
            raise ValueError("Delta exceeds size limit")
        if sha256_file(old_path) != old_hash or sha256_file(new_path) != new_hash:
            raise ValueError("APK changed while making delta")
        result = {"from_sha256": old_hash, "to_sha256": new_hash,
                  "size": temporary.stat().st_size, "sha256": sha256_file(temporary), "output_size": new_size}
        os.replace(temporary, destination)
        return result
    finally:
        if temporary.exists():
            temporary.unlink()


def _json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate manifest key")
        result[key] = value
    return result


def _positive(value, maximum):
    return type(value) is int and 0 < value <= maximum


def _require_hash(value):
    if type(value) is not str or not _HASH.fullmatch(value):
        raise ValueError("Invalid SHA-256 value")
    return value


def apply_apk_delta(old_path, patch_path, output_path, expected_sha256=None) -> Path:
    # 调用者应先验证签名清单给出的补丁哈希；这里再验证命令全集、原包与重建目标，不自动联网。
    # 所有 copy/XOR 源区间和 literal 长度先校验，失败删除临时输出，保留原安装包与既有完成文件。
    """Reconstruct into a temporary file and atomically publish after verification.

    The caller must authenticate the downloaded patch hash from a signed release
    manifest. Failure leaves both the original APK and any previous output intact.
    """
    _different_paths(output_path, old_path, patch_path)
    if expected_sha256 is not None:
        _require_hash(expected_sha256)
    if not 0 < Path(patch_path).stat().st_size <= MAX_PATCH_SIZE:
        raise ValueError("Patch exceeds size limit")
    temporary = None
    try:
        with zipfile.ZipFile(patch_path) as patch, open(old_path, "rb") as old:
            infos = _zip_infos(patch)
            members = {info.filename: info for info in infos}
            if "manifest.json" not in members or any(info.is_dir() for info in infos):
                raise ValueError("Missing delta manifest")
            encoded = _read_member(patch, members["manifest.json"], MAX_MANIFEST_SIZE)
            try:
                manifest = json.loads(encoded.decode("utf-8"), object_pairs_hook=_json_object)
            except (ValueError, UnicodeError, RecursionError) as exc:
                raise ValueError("Invalid delta manifest") from exc
            canonical_json(manifest)
            required = {"schema", "format", "from_sha256", "to_sha256", "from_size", "output_size", "commands"}
            if (type(manifest) is not dict or set(manifest) != required
                    or type(manifest["schema"]) is not int
                    or (manifest["schema"], manifest["format"]) not in (
                        (1, "jimi-apk-member-delta"), (2, "jimi-apk-byte-delta"))):
                raise ValueError("Unsupported delta format")
            from_hash = _require_hash(manifest["from_sha256"])
            to_hash = _require_hash(manifest["to_sha256"])
            if expected_sha256 is not None and to_hash != expected_sha256:
                raise ValueError("Delta target does not match release")
            if not _positive(manifest["from_size"], MAX_APK_SIZE) or not _positive(manifest["output_size"], MAX_APK_SIZE):
                raise ValueError("Invalid APK size")
            commands = manifest["commands"]
            if type(commands) is not list or not 0 < len(commands) <= MAX_COMMANDS:
                raise ValueError("Invalid delta command count")
            total, used = 0, {"manifest.json"}
            for command in commands:
                if type(command) is not dict or not _positive(command.get("length"), MAX_APK_SIZE):
                    raise ValueError("Invalid delta command length")
                length = command["length"]
                total += length
                if total > manifest["output_size"]:
                    raise ValueError("Delta exceeds declared output size")
                if command.get("op") == "copy":
                    if (set(command) != {"op", "offset", "length"}
                            or type(command["offset"]) is not int or command["offset"] < 0
                            or command["offset"] + length > manifest["from_size"]):
                        raise ValueError("Copy range is outside the original APK")
                elif command.get("op") in ("literal", "xor"):
                    residual_command = command["op"] == "xor"
                    expected = {"op", "path", "length", "sha256"}
                    if residual_command:
                        expected.add("offset")
                        if (manifest["schema"] != 2 or type(command.get("offset")) is not int
                                or command["offset"] < 0 or command["offset"] + length > manifest["from_size"]
                                or length > _BLOCK):
                            raise ValueError("Residual range is outside the original APK")
                    if set(command) != expected or length > MAX_LITERAL_SIZE:
                        raise ValueError("Invalid literal command")
                    name = safe_relative_path(command["path"])
                    if not re.fullmatch(r"chunks/[0-9]{6}\.bin", name) or name in used or name not in members:
                        raise ValueError("Invalid delta chunk path")
                    _require_hash(command["sha256"])
                    if members[name].file_size != length:
                        raise ValueError("Incorrect delta chunk size")
                    used.add(name)
                else:
                    raise ValueError("Unknown delta command")
            if total != manifest["output_size"] or set(members) != used:
                raise ValueError("Delta contents do not match manifest")
            original_hash, original_size = _hash_stream(old, MAX_APK_SIZE)
            if original_size != manifest["from_size"] or original_hash != from_hash:
                raise ValueError("Original APK does not match delta")
            destination, descriptor, temporary = _temporary_output(output_path)
            digest = hashlib.sha256()
            with os.fdopen(descriptor, "wb") as output:
                for command in commands:
                    remaining = command["length"]
                    literal_digest = hashlib.sha256()
                    if command["op"] == "copy":
                        old.seek(command["offset"])
                        source = old
                    else:
                        source = patch.open(members[command["path"]])
                        if command["op"] == "xor":
                            old.seek(command["offset"])
                    try:
                        while remaining:
                            data = source.read(min(_BLOCK, remaining))
                            if not data:
                                raise ValueError("Truncated delta data")
                            literal_digest.update(data)
                            if command["op"] == "xor":
                                data = _xor_bytes(old.read(len(data)), data)
                            output.write(data)
                            digest.update(data)
                            remaining -= len(data)
                        if command["op"] in ("literal", "xor"):
                            if source.read(1) or literal_digest.hexdigest() != command["sha256"]:
                                raise ValueError("Delta chunk digest mismatch")
                    finally:
                        if source is not old:
                            source.close()
                output.flush()
                os.fsync(output.fileno())
            old.seek(0)
            if _hash_stream(old, MAX_APK_SIZE) != (from_hash, original_size):
                raise ValueError("Original APK changed during delta application")
            if digest.hexdigest() != to_hash:
                raise ValueError("Reconstructed APK digest mismatch")
            os.replace(temporary, destination)
            return destination
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError) as exc:
        raise ValueError("Invalid delta archive or inaccessible file") from exc
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
