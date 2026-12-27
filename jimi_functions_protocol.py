# 接手导航：包作者规范见“功能开发文档.txt”，宿主链路见 docs/ARCHITECTURE.md。
# 新增 SDK 方法不能只改这个字典：还需原生逐项授权、Python 数据/效果处理及退出清理。
# 服务端与客户端共同调用校验器；签名证明包的来源，不代替用户授权，也不能扩大文件白名单。
"""Bounded, data-only HTML feature packs shared by JIMI phone and publisher."""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile

MAX_PACKAGE_SIZE = 16 * 1024 * 1024
MAX_EXPANDED_SIZE = 32 * 1024 * 1024
MAX_FILE_SIZE = 8 * 1024 * 1024
MAX_FILES = 500
MAX_FUNCTIONS = 100
CATALOG_TYPE = "jimi-functions-v1"
# 查询参数表示客户端认识 personalization.read 这个权限名，不代表用户已同意。
# 遇到“旧版本功能库一片空白”时检查服务端 catalog_for_client 的目录筛选与签名。
# 旧客户端可能因一个未知权限拒绝整份目录，新增权限时也要考虑这种兼容路径。
FUNCTION_CATALOG_PATH = "/api/functions/catalog?personalization=1"
SDK_VERSION = 1
# 权限是签名清单的一部分；不得由网页运行时自行扩大。旧包没有声明时保持零权限。
FUNCTION_PERMISSIONS = {
    "account.read": "读取当前账号基本资料",
    "personalization.read": "读取你的个性化推荐兴趣标签",
    "search.history.read": "读取当前账号搜索记录",
    "chat.history.read": "读取当前账号普通聊天记录",
    "ai.history.read": "读取当前账号 AI 对话记录",
    "ai.usage.read": "读取当前账号 AI 使用额度",
    "ui.appearance.read": "读取 JIMI 外观设置",
    "ui.appearance.write": "修改 JIMI 外观设置",
    "ui.motion.write": "修改 JIMI 动画参数",
    "ui.decorate": "在 JIMI 内显示界面装饰",
    "pet.show": "在 JIMI 内显示桌宠",
    "storage.read": "读取此功能的独立存储",
    "storage.write": "写入此功能的独立存储",
}
# 网页只能调用这里列出的语义操作；没有 SQL、任意路径、eval 或任意宿主对象入口。
# 新增读取方法需要同时加入 jimi_function_access.DATA_METHODS 和 dispatch 的处理表。
# Functions._pump 依据 DATA_METHODS 分流，未列入的数据方法会被送到效果处理器。
SDK_METHOD_PERMISSIONS = {
    "account.get": "account.read",
    "personalization.get": "personalization.read",
    "search.history.list": "search.history.read",
    "chat.conversations.list": "chat.history.read",
    "chat.messages.list": "chat.history.read",
    "ai.history.list": "ai.history.read",
    "ai.usage.get": "ai.usage.read",
    "ui.appearance.get": "ui.appearance.read",
    "ui.appearance.set": "ui.appearance.write",
    "ui.appearance.reset": "ui.appearance.write",
    "ui.motion.set": "ui.motion.write",
    "ui.motion.reset": "ui.motion.write",
    "ui.decorate.set": "ui.decorate",
    "ui.decorate.clear": "ui.decorate",
    "pet.show": "pet.show",
    "pet.hide": "pet.show",
    "storage.get": "storage.read",
    "storage.set": "storage.write",
    "storage.remove": "storage.write",
}
_ID = re.compile(r"[a-z][a-z0-9-]{0,47}\Z")
_VERSION = re.compile(r"\d{1,6}\.\d{1,6}\.\d{1,6}(?:-[a-zA-Z0-9.-]{1,32})?\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_EXTENSIONS = {".html", ".htm", ".css", ".js", ".json", ".txt", ".png", ".jpg", ".jpeg",
               ".webp", ".gif", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".otf"}
_ICONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?\Z", re.I)


# ZIP 内路径使用可移植白名单；拒绝绝对路径、隐藏段及 Windows 保留设备名。
def package_path(value: str) -> str:
    """A portable URL-relative archive path; never a host filesystem path."""
    if (not isinstance(value, str) or not 1 <= len(value) <= 160
            or not re.fullmatch(r"[A-Za-z0-9_./-]+", value) or value.startswith("/")):
        raise ValueError("功能包文件路径无效")
    pieces = value.split("/")
    if any(not p or p.startswith(".") or p.endswith(".") or _RESERVED.fullmatch(p) for p in pieces):
        raise ValueError("功能包文件路径无效")
    return value


def _text(value, *, limit, required=False):
    if (not isinstance(value, str) or len(value) > limit or (required and not value.strip())
            or any(ord(c) < 32 and c not in "\n\t" for c in value)):
        raise ValueError("功能名称或介绍格式无效")
    return value.strip()


# 规范功能 ID、版本、入口和图标路径；只保留协议允许的描述字段。
def validate_manifest(value) -> dict:
    if not isinstance(value, dict) or not isinstance(value.get("id"), str) or not _ID.fullmatch(value["id"]):
        raise ValueError("功能 ID 需以小写字母开头，仅含小写字母、数字和连字符，最多 48 位")
    version = value.get("version")
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise ValueError("功能版本格式应为 1.0.0")
    entry = package_path(value.get("entry"))
    if PurePosixPath(entry).suffix.lower() not in {".html", ".htm"}:
        raise ValueError("功能入口必须是 HTML 文件")
    icon = value.get("icon", "")
    if icon and PurePosixPath(package_path(icon)).suffix.lower() not in _ICONS:
        raise ValueError("功能图标仅支持 PNG、JPG、WebP 或 GIF")
    if not isinstance(icon, str):
        raise ValueError("功能图标路径无效")
    # 旧包可省略权限字段，默认只运行静态页面。声明过权限的包需要宿主认识
    # 全部名称，防止安装时静默丢掉一项，运行后用户才发现交互不可用。
    sdk = value.get("sdk_version", SDK_VERSION)
    permissions = value.get("permissions", [])
    if type(sdk) is not int or sdk != SDK_VERSION:
        raise ValueError("功能需要不支持的 SDK 版本，请更新 JIMI")
    if (not isinstance(permissions, list) or len(permissions) > len(FUNCTION_PERMISSIONS)
            or any(not isinstance(item, str) or item not in FUNCTION_PERMISSIONS for item in permissions)
            or len(set(permissions)) != len(permissions)):
        raise ValueError("功能权限声明无效，必须使用受支持且不重复的权限名称")
    return {"id": value["id"], "name": _text(value.get("name"), limit=40, required=True),
            "version": version, "entry": entry, "icon": icon,
            "description": _text(value.get("description", ""), limit=300),
            "sdk_version": sdk, "permissions": list(permissions)}


# 逐项校验大小、数量、路径、类型和 CRC；拒绝链接、重复路径与目录文件冲突。
# 验证期间仅流式读取 ZIP，不执行网页脚本，也不解压到宿主目录。
def inspect_package(path) -> dict:
    path = Path(path)
    if path.is_symlink() or not 0 < path.stat().st_size <= MAX_PACKAGE_SIZE:
        raise ValueError("功能包应为不超过 16 MB 的 ZIP 文件")
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if not 1 <= len(members) <= MAX_FILES:
                raise ValueError("功能包文件数量超过限制")
            total, seen, files = 0, set(), {}
            manifest_bytes = None
            for member in members:
                # ZipInfo normalizes Windows backslashes on input. Reject them
                # before using its normalized filename across Android/Windows.
                package_path(member.orig_filename.rstrip("/") if member.is_dir() else member.orig_filename)
                name = package_path(member.filename.rstrip("/") if member.is_dir() else member.filename)
                if name.casefold() in seen:
                    raise ValueError("功能包包含重复路径或大小写冲突")
                seen.add(name.casefold())
                mode = member.external_attr >> 16
                if (stat.S_ISLNK(mode) or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
                        or member.flag_bits & 1 or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                    raise ValueError("功能包包含链接、加密文件或不支持的压缩方式")
                if member.is_dir():
                    if member.file_size:
                        raise ValueError("功能包目录数据无效")
                    continue
                if PurePosixPath(name).suffix.lower() not in _EXTENSIONS:
                    raise ValueError("功能包只能包含网页、图片和字体资源")
                total += member.file_size
                if member.file_size > MAX_FILE_SIZE or total > MAX_EXPANDED_SIZE:
                    raise ValueError("功能包展开大小超过限制")
                files[name] = member
                # Reading all files verifies their CRC and bounded decompression before publication.
                with archive.open(member) as stream:
                    if name == "function.json":
                        manifest_bytes = stream.read(65537)
                        if len(manifest_bytes) > 65536:
                            raise ValueError("功能说明文件过大")
                    else:
                        remaining = member.file_size
                        while chunk := stream.read(min(65536, remaining + 1)):
                            remaining -= len(chunk)
                            if remaining < 0:
                                raise ValueError("功能资源大小无效")
                if name != "function.json" and remaining != 0:
                    raise ValueError("功能资源大小无效")
            # A regular file cannot also be an ancestor directory of another entry.
            file_names = {name.casefold() for name in files}
            if any(str(parent).casefold() in file_names for name in files
                   for parent in PurePosixPath(name).parents if str(parent) != "."):
                raise ValueError("功能包包含文件与目录路径冲突")
            if manifest_bytes is None:
                raise ValueError("ZIP 根目录必须有 function.json")
            value = validate_manifest(json.loads(manifest_bytes.decode("utf-8")))
            # 入口和图标按实际文件名精确核对。Windows 上仅大小写不同也可能打开，
            # 发到区分大小写的 Android 文件系统后会表现为图标缺失或整个页面空白。
            if value["entry"] not in files or (value["icon"] and value["icon"] not in files):
                raise ValueError("功能入口或图标文件不存在")
            return value
    except (zipfile.BadZipFile, UnicodeError, KeyError, json.JSONDecodeError, RuntimeError) as exc:
        raise ValueError("功能 ZIP 文件损坏或说明文件无效") from exc


# 目录最多一百项；下载地址必须与 SHA-256 摘要完全对应，不能任意跳转。
def validate_catalog(value) -> dict:
    if (not isinstance(value, dict) or type(value.get("schema")) is not int or value["schema"] != 1
            or value.get("type") != CATALOG_TYPE or not isinstance(value.get("items"), list)):
        raise ValueError("功能目录格式无效")
    if len(value["items"]) > MAX_FUNCTIONS:
        raise ValueError("功能目录数量超过限制")
    result, ids = [], set()
    for row in value["items"]:
        item = validate_manifest(row)
        digest, size = row.get("sha256"), row.get("size")
        if (not isinstance(digest, str) or not _HASH.fullmatch(digest) or type(size) is not int
                or not 0 < size <= MAX_PACKAGE_SIZE or row.get("url") != f"/api/functions/package/{digest}"):
            raise ValueError("功能下载信息无效")
        if item["id"] in ids:
            raise ValueError("功能目录中有重复 ID")
        ids.add(item["id"])
        result.append(dict(item, sha256=digest, size=size, url=row["url"]))
    return {"schema": 1, "type": CATALOG_TYPE, "items": result}
