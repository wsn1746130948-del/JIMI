"""Bounded, standard-library update primitives shared by publisher and phone.

Envelope signatures are RSA PKCS#1 v1.5 / SHA-256 over ``canonical_json(payload)``.
An APK delta copies *compressed member bytes*, never re-encodes APK members: all
local headers, descriptors, signing blocks and central directories are literals.
Consequently applying a delta reproduces the signed APK byte for byte.
"""
from __future__ import annotations

import base64
import binascii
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
MAX_LITERAL_SIZE = 16 * 1024 * 1024
_BLOCK = 1024 * 1024
_HASH = re.compile(r"^[0-9a-f]{64}$")
_MODULE = re.compile(r"^jimi_[a-z0-9_]+\.(?:py|pyc)$")
_CORE = ("jimi_update_protocol", "jimi_update_client", "jimi_update_boot")
_DIGEST_INFO_SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")
_ANDROID_NAMESPACE = "http://schemas.android.com/apk/res/android"
_ANDROID_VERSIONS = {"versionCode": 0x0101021B, "versionName": 0x0101021C,
                     "versionCodeMajor": 0x01010576}
_RUNTIME_ZIPS = frozenset(("assets/stdlib.zip", "assets/sitepackages.zip", "assets/extract.zip"))
_EXECUTABLE_SUFFIXES = frozenset((
    ".py", ".pyc", ".pyo", ".so", ".dll", ".exe", ".dex", ".apk",
    ".zip", ".whl", ".sh", ".bat", ".cmd", ".ps1", ".js", ".jar",
))


def canonical_json(value) -> bytes:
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


def _zip_infos(archive, *, app=False):
    infos = archive.infolist()
    if len(infos) > (MAX_FILES if app else MAX_ZIP_MEMBERS):
        raise ValueError("Archive contains too many files")
    seen, total = set(), 0
    maximum = MAX_FILE_SIZE if app else MAX_BUNDLE_SIZE
    for info in infos:
        name = safe_relative_path(info.filename[:-1] if info.is_dir() else info.filename)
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


def _runtime_zip_fingerprint(data):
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
            infos = _zip_infos(apk)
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
                        for member in app_infos:
                            if member.is_dir():
                                continue
                            name = member.filename[len(root):] if member.filename.startswith(root) else member.filename
                            safe_relative_path(name)
                            if name.casefold() in {p.casefold() for p in app_members}:
                                raise ValueError("Ambiguous application root")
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
    size = Path(path).stat().st_size
    if not 0 < size <= MAX_APK_SIZE:
        raise ValueError("APK exceeds size limit")
    spans = []
    try:
        with zipfile.ZipFile(path) as archive, open(path, "rb") as stream:
            infos = _zip_infos(archive)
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


def create_apk_delta(old_path, new_path, output_path) -> dict:
    _different_paths(output_path, old_path, new_path)
    old_size, old_spans = _raw_spans(old_path)
    new_size, new_spans = _raw_spans(new_path)
    old_hash, new_hash = sha256_file(old_path), sha256_file(new_path)
    lookup = {identity: (offset, length) for offset, length, identity in old_spans}
    ranges = []
    def append(op, offset, length):
        if not length:
            return
        if ranges and ranges[-1][0] == op and ranges[-1][1] + ranges[-1][2] == offset:
            previous = ranges.pop()
            length += previous[2]
            offset = previous[1]
        ranges.append((op, offset, length))
    cursor = 0
    for offset, length, identity in new_spans:
        append("literal", cursor, offset - cursor)
        if identity in lookup:
            old_offset, old_length = lookup[identity]
            append("copy", old_offset, old_length)
        else:
            append("literal", offset, length)
        cursor = offset + length
    append("literal", cursor, new_size - cursor)
    destination, descriptor, temporary = _temporary_output(output_path)
    os.close(descriptor)
    commands = []
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as patch, open(new_path, "rb") as source:
            for op, offset, length in ranges:
                if op == "copy":
                    commands.append({"op": op, "offset": offset, "length": length})
                    continue
                source.seek(offset)
                while length:
                    amount = min(length, MAX_LITERAL_SIZE)
                    data = source.read(amount)
                    if len(data) != amount:
                        raise ValueError("APK changed while making delta")
                    name = f"chunks/{len(commands):06d}.bin"
                    patch.writestr(name, data)
                    commands.append({"op": "literal", "path": name, "length": amount,
                                     "sha256": hashlib.sha256(data).hexdigest()})
                    length -= amount
            if len(commands) > MAX_COMMANDS:
                raise ValueError("Delta has too many commands")
            manifest = {"schema": 1, "format": "jimi-apk-member-delta", "from_sha256": old_hash,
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
                    or type(manifest["schema"]) is not int or manifest["schema"] != 1
                    or manifest["format"] != "jimi-apk-member-delta"):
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
                elif command.get("op") == "literal":
                    if set(command) != {"op", "path", "length", "sha256"} or length > MAX_LITERAL_SIZE:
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
                    try:
                        while remaining:
                            data = source.read(min(_BLOCK, remaining))
                            if not data:
                                raise ValueError("Truncated delta data")
                            output.write(data)
                            digest.update(data)
                            literal_digest.update(data)
                            remaining -= len(data)
                        if command["op"] == "literal":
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
