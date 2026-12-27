# 服务端真实入口：模块顶层会初始化磁盘服务、创建 Tk 窗口并启动 HTTP 线程。
# 测试不可直接 import 此文件；隔离方式见 tests/test_server_monitor.py 的 AST 函数提取。
# 业务依赖、数据迁移与远程管理调用链见 docs/SERVER_REMOTE.md。
import os
import sys
# 同一个 EXE 还承担 Word 渲染子进程。这里必须先分流并退出，避免解析一份协议时
# 又初始化业务库、打开管理窗口或占用 HTTP 端口。参数约定见 jimi_policy_render._run_worker。
if __name__ == "__main__" and sys.argv[1:2] == ["--jimi-render-policy-word"]:
    from jimi_policy_render import worker_main
    raise SystemExit(worker_main(sys.argv[2:]))

import json
import threading
from concurrent.futures import Future
import time
import logging
import shutil
import sqlite3
import base64
import io
import atexit
import hashlib
import math
import re
import tempfile
import uuid
import zipfile
import calendar
import getpass
import unicodedata
from datetime import datetime, timedelta
from urllib.parse import unquote, urlparse
from flask import Flask, request, jsonify, send_from_directory, send_file, redirect
from jimi_update_server import HybridPublisher, install_update_routes
from jimi_server_connection import publication_time_label
from jimi_background_inbox import install_background_inbox
from jimi_ban_appeals_server import BanAppeals
from jimi_feedback_server import FeedbackService
from jimi_private_relay import PrivateRelay, RelayDirectory
from jimi_secure_groups_server import SecureGroups
from jimi_functions_server import FunctionPublisher, install_function_routes, build_functions_tab
from jimi_feature_flags_server import FeatureFlagStore, install_feature_flag_routes, build_feature_flags_tab
from jimi_oxygen_server import OxygenError, OxygenFeed, build_oxygen_admin
import jimi_assistant_speech_server as assistant_speech
from jimi_profile_server import PORTRAIT_LABELS, PortraitStore, install_portraits
from jimi_policy_documents import PolicyDocuments, PolicyImportError, document_id, draft_values
from jimi_interest_catalog import BASE_LABELS, DETAIL_PARENTS
import jimi_chat_media_server as chat_media
import jimi_server_runtime as server_runtime
import jimi_ai as ai_runtime
import jimi_group_assistant as group_ai_runtime
from jimi_remote_admin import install_remote_admin, build_remote_admin_tab
import customtkinter
from tkinter import messagebox, filedialog
from PIL import Image, ImageOps, ImageTk

# =====================================================================
# 【1. 服务器底层与数据库配置】
# =====================================================================
# 找功能时从路由名或下面的 install_* 调用开始，界面布局从 build_console_navigation 开始。
# 排查操作是否真正落盘，再追到具体模块的 save_db、SQLite 事务或更新发布器。
# 例如群助手发言依次经过 send_msg、queue_group_assistant 和 run_group_assistant，
# 其中只有第一步完成才代表普通群消息已写入。后台推理和手机读取都有独立的失败路径。
app = Flask(__name__)

log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)

# 数据根与程序一起迁移：冻结版取 EXE 目录，源码版取本文件目录，不取 cwd 或 _MEIPASS。
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

runtime_logger = server_runtime.configure_runtime_logging(BASE_DIR, app=app)
server_runtime.install_exception_hooks(runtime_logger)
# Bound request-body memory; an 8 MB multipart chat image still fits.
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024


@app.before_request
# 附件上传单独放宽请求体上限；必须早于解析 multipart 的钩子运行。
def bound_chat_attachment_request():
    # Set the per-request bound before any hook parses multipart form data.
    # Existing routes retain their original, smaller body limit.
    if request.endpoint == "upload_chat_attachment":
        request.max_content_length = chat_media.MAX_ATTACHMENT_BYTES + 1024 * 1024

USER_DB = os.path.join(BASE_DIR, "users_db.json")
UID_DB = os.path.join(BASE_DIR, "uids_db.json")
BAN_DB = os.path.join(BASE_DIR, "bans_db.json")
MODERATION_CONFIG = os.path.join(BASE_DIR, "moderation_rules.json")
POLICY_DB = os.path.join(BASE_DIR, "policies_db.json")
FRIEND_DB = os.path.join(BASE_DIR, "friends_db.json")
FRIEND_REQUEST_DB = os.path.join(BASE_DIR, "friend_requests_db.json")
CHAT_DB = os.path.join(BASE_DIR, "chat_db.json")
ANNOUNCE_FILE = os.path.join(BASE_DIR, "announcement.txt")
VIDEO_DB = os.path.join(BASE_DIR, "video_db.json")
PROFILE_DB = os.path.join(BASE_DIR, "profiles_db.json")
AVATAR_DB = os.path.join(BASE_DIR, "avatars_db.json")
GROUP_DB = os.path.join(BASE_DIR, "groups_db.json")
GROUP_NUMBER_DB = os.path.join(BASE_DIR, "group_numbers_db.json")
GROUP_REQUEST_DB = os.path.join(BASE_DIR, "group_requests_db.json")
READ_DB = os.path.join(BASE_DIR, "read_state_db.json")

UPDATE_DIR = os.path.join(BASE_DIR, "updates")
VERSION_FILE = os.path.join(BASE_DIR, "version.json")
# 同一发布器给手机更新、功能包及远程 TLS 身份签名；信任根变更会影响三个消费端。
# portable 只保留与既有公钥匹配的原私钥，不能以生成新密钥作为启动故障的修复手段。
mobile_update_publisher = HybridPublisher(
    UPDATE_DIR,
    os.environ.get("JIMI_UPDATE_SIGNING_KEY") or os.path.join(BASE_DIR, "update-signing-private.pem"),
    portable=True,
)
try:
    mobile_update_publisher.prepare_portable_signing_identity()
except (ValueError, OSError):
    # Chat remains usable before the administrator configures update signing.
    runtime_logger.warning("update_signing_not_ready", extra={"jimi_event": "update_signing_not_ready"})
install_update_routes(app, mobile_update_publisher)
function_publisher = FunctionPublisher(os.path.join(BASE_DIR, "functions"), mobile_update_publisher)
install_function_routes(app, function_publisher)
feature_flags = FeatureFlagStore(os.path.join(BASE_DIR, "mobile_features.json"))
install_feature_flag_routes(app, feature_flags)
COMPLIANCE_DIR = os.path.join(BASE_DIR, "uploads", "compliance")
MEDIA_DIR = os.path.join(BASE_DIR, "uploads", "media")
CHAT_ATTACHMENT_DIR = os.path.join(BASE_DIR, "uploads", "chat_attachments")

UPDATE_CHANNELS = ("desktop", "mobile", "server")
UPDATE_CHANNEL_LABELS = {
    "desktop": "电脑端",
    "mobile": "手机端",
    "server": "服务端",
}
UPDATE_CHANNEL_ALIASES = {
    "desktop": "desktop",
    "pc": "desktop",
    "windows": "desktop",
    "win": "desktop",
    "电脑端": "desktop",
    "mobile": "mobile",
    "phone": "mobile",
    "android": "mobile",
    "手机端": "mobile",
    "server": "server",
    "service": "server",
    "服务端": "server",
}

for d in [UPDATE_DIR, COMPLIANCE_DIR, MEDIA_DIR]:
    if not os.path.exists(d):
        os.makedirs(d)

online_users_map = {}
user_locations_map = {}
compliance_commands = {}
# 手机每 10 秒发送轻量心跳，容忍数次丢包，不能按用户是否点击来判断在线。
ONLINE_TIMEOUT = 45
# 同一请求可能带着锁调用另一个也要读库的函数，因此使用可重入锁。它仅约束本进程内
# 使用同一把锁的线程，不能让两个并行运行的服务端安全地共写同一组 JSON 文件。
DB_LOCK = threading.RLock()
JIMI_AI_ID = "__jimi_ai__"
JIMI_AI_NAME = "小基米"
AI_MODEL = "glm-4-flash"
AI_KEY_FILE = os.path.join(BASE_DIR, "zhipuai_api_key.txt")
AI_SERVICES_DB = os.path.join(BASE_DIR, "ai_services_db.json")
SPEECH_SERVICES_DB = os.path.join(BASE_DIR, "speech_services_db.json")
PLUS_DB = os.path.join(BASE_DIR, "plus_db.json")
PLUS_PAYMENT_CODE = os.path.join(BASE_DIR, "plus_payment_code.bin")
PLUS_PAYMENT_MAX_BYTES = 2 * 1024 * 1024
PLUS_PAYMENT_MAX_PIXELS = 16_000_000
_GROUP_ASSISTANT_ENGINE = None
_GROUP_ASSISTANT_LOCKS = {}
_GROUP_AI_RESERVATION_SESSION = uuid.uuid4().hex
AI_TYPING_TIMEOUT_MS = 120000
server_http_state = "starting"


# 只修复遗留占位的显示状态；不重新调用 AI、不重复扣除群主额度。
def finalize_stale_ai_typing(messages, now_ms=None):
    """把异常中断后遗留的 AI 占位转成可重试提示，避免永久显示哈气中。"""
    current_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    changed = False
    for message in messages:
        if (message.get("sender") != JIMI_AI_ID
                or message.get("type") != "ai_typing"):
            continue
        try:
            created_at = int(message.get("created_at") or 0)
        except (TypeError, ValueError):
            created_at = 0
        if created_at and current_ms - created_at < AI_TYPING_TIMEOUT_MS:
            continue
        message["type"] = "text"
        message["msg"] = "小基米这次没有成功回答，请稍后再试喵"
        message["completed_at"] = current_ms
        changed = True
    return changed


class ChatHistoryUnavailable(OSError):
    """Abort a chat operation if the existing history cannot be read."""


@app.errorhandler(ChatHistoryUnavailable)
def chat_history_unavailable(error):
    return jsonify(status="error", code="CHAT_HISTORY_UNAVAILABLE",
                   msg="服务端暂时无法读取聊天记录，请稍后重试。"), 503


# 新服务端在启动时显式建立聊天库；之后读失败不能当成空历史继续覆盖原文件。
# 单次读写有锁不等于读—改—写事务，跨步骤更新仍需由调用者持有 DB_LOCK。
def load_db(file_name, default_type=None):
    if default_type is None: default_type = {}
    with DB_LOCK:
        try:
            with open(file_name, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError, RecursionError) as exc:
            if file_name == CHAT_DB:
                raise ChatHistoryUnavailable() from exc
            return default_type
        if file_name == CHAT_DB and not isinstance(data, dict):
            raise ChatHistoryUnavailable()
        return data


# 先持久化临时文件，再原子替换正式 JSON；后台通知索引只在主数据提交后更新。
# 通知索引失败不回滚已提交聊天，避免客户端重试产生重复发送。
def save_db(file_name, data):
    """同目录临时文件原子替换，避免并发请求写坏 JSON。"""
    with DB_LOCK:
        directory = os.path.dirname(os.path.abspath(file_name))
        os.makedirs(directory, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix=".jimitalk-db-", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, file_name)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        # 新增会影响通知的 JSON 数据时，这里的文件名映射、background_inbox_snapshot 的键名
        # 以及 BackgroundInbox.database_saved 的处理分支要一起看，否则重启前后收信结果可能不同。
        inbox = globals().get("background_message_inbox")
        if inbox is not None:
            kind = {USER_DB: "users", BAN_DB: "bans", POLICY_DB: "policies", FRIEND_DB: "friends",
                    GROUP_DB: "groups", CHAT_DB: "chats", READ_DB: "reads"}.get(file_name)
            if kind:
                try:
                    inbox.database_saved(kind, data)
                except Exception:
                    # The chat write has already committed. A failed optional
                    # inbox index must not turn it into a failed send/retry.
                    runtime_logger.exception("background_inbox_commit_failed")


# 公开群号登记与内部群 ID 分离；迁移、补号和计数更新统一在数据库锁内完成。
def ensure_group_numbers(groups=None):
    """公开群号只追加；内部群 ID 不变，解散后的号码和计数也不回收。"""
    with DB_LOCK:
        groups = load_db(GROUP_DB) if groups is None else groups
        if os.path.exists(GROUP_NUMBER_DB):
            # 群号登记损坏时拒绝重新分配，避免旧号码被分给另一个群。
            with open(GROUP_NUMBER_DB, "r", encoding="utf-8") as stream:
                state = json.load(stream)
            numbers = state.get("groups") if isinstance(state, dict) else None
            if (not isinstance(numbers, dict)
                    or not all(isinstance(gid, str) and isinstance(number, str)
                               and number.isascii() and number.isdigit()
                               and 0 < int(number) <= 9999999 and number == str(int(number))
                               for gid, number in numbers.items())
                    or len(set(numbers.values())) != len(numbers)):
                raise ValueError("群号登记无效或重复，请恢复 group_numbers_db.json，不能重新分号")
            try:
                next_id = int(state["next_id"])
            except (KeyError, TypeError, ValueError):
                raise ValueError("群号计数无效，请恢复 group_numbers_db.json")
        else:
            numbers, next_id = {}, 1000001
            state = {"groups": numbers, "next_id": next_id}
        legacy = {gid: number for gid, number in numbers.items() if len(number) < 7}
        if legacy:
            # 保留内部群 ID 和已解散群的登记；旧 10001 对应新 1000001。
            # 先备份，且不能覆盖已经存在的七位群号。
            reserved = {number for number in numbers.values() if len(number) == 7}
            migrated = dict(numbers)
            for gid in sorted(legacy, key=lambda key: int(legacy[key])):
                number = max(1000001, int(legacy[gid]) + 990000)
                while str(number) in reserved:
                    number += 1
                if number > 9999999:
                    raise ValueError("七位群号已用完，不能分配新号码")
                migrated[gid] = str(number)
                reserved.add(str(number))
            save_db(GROUP_NUMBER_DB + f".before-seven-digits-{time.time_ns()}.json", state)
            numbers = migrated
            state["groups"] = numbers
            if next_id < 1000000:
                next_id += 990000
        next_id = max(next_id, 1000001, max((int(n) + 1 for n in numbers.values()), default=1000001))
        changed = bool(legacy) or state["next_id"] != next_id
        # 排序只影响首次补号；后续读写不会改变已发出的群号。
        for group_id in sorted(groups):
            if group_id not in numbers:
                if next_id > 9999999:
                    raise ValueError("七位群号已用完，不能分配新号码")
                numbers[group_id] = str(next_id)
                next_id += 1
                changed = True
        state["next_id"] = next_id
        if changed or not os.path.exists(GROUP_NUMBER_DB):
            save_db(GROUP_NUMBER_DB, state)
        return state


# 公开输入限定为七位 ASCII 数字，避免 Unicode 数字和前导零产生多个同义群号。
def normalize_group_number(value):
    number = str(value or "").strip()
    if not number.isascii() or not number.isdigit() or len(number) != 7 or number[0] == "0":
        return ""
    return str(int(number))


# 只通过登记表查询现存群；历史保留号码不会自动复活已经解散的群。
def find_group_by_number(number, groups=None):
    groups = load_db(GROUP_DB) if groups is None else groups
    numbers = ensure_group_numbers(groups)["groups"]
    for group_id, group in groups.items():
        if numbers.get(group_id) == number:
            return group_id, group
    return None, None


# 搜索结果仅投影基础资料及查看者的成员状态，不返回聊天内容。
def group_preview(group_id, group, viewer):
    members = list(dict.fromkeys(group.get("members", [])))
    return {"id": group_id, "group_number": ensure_group_numbers()["groups"][group_id],
            "name": str(group.get("name") or "群聊"), "avatar": str(group.get("avatar") or ""),
            "member_count": len(members), "is_member": viewer in members}


# 入群申请包含幂等处理状态，损坏时抛错而不是覆盖为空集合。
def load_group_requests():
    """申请数据库损坏不能静默清空，否则会丢失待处理申请和幂等状态。"""
    if not os.path.exists(GROUP_REQUEST_DB):
        return {}
    with open(GROUP_REQUEST_DB, "r", encoding="utf-8") as stream:
        records = json.load(stream)
    if not isinstance(records, dict) or not all(isinstance(r, dict) for r in records.values()):
        raise ValueError("入群申请数据库格式错误")
    return records


# 兼容客户端平台别名；未知值返回 None，由路由决定是否拒绝。
def normalize_update_channel(value, default="desktop"):
    """把新旧客户端使用的渠道名称统一成服务端内部名称。"""
    text = str(value or "").strip().lower()
    if not text:
        return default
    return UPDATE_CHANNEL_ALIASES.get(text)


# 构造每个更新渠道的独立空记录，避免共享可变默认配置。
def empty_update_entry():
    return {
        "display_version": "",
        "version": "",
        "release_id": "",
        "filename": "",
        "download_url": "",
        "notes": "",
        "published_at": "",
        "enabled": False,
        "bundle_fingerprint": "",
        "hybrid_release_id": "",
    }


# 旧记录没有发布批次时按内容生成稳定标识，使读取兼容且不反复触发同一更新。
def normalize_update_entry(value, channel):
    """补齐更新记录字段，并为旧版单渠道记录生成稳定的发布批次编号。"""
    source = value if isinstance(value, dict) else {}
    entry = empty_update_entry()
    display_version = str(source.get("display_version", source.get("version", "")) or "").strip()
    filename = str(source.get("filename", "") or "").strip()
    download_url = str(source.get("download_url", "") or "").strip()
    release_id = str(source.get("release_id", "") or "").strip()
    enabled_value = source.get("enabled")
    enabled = bool(filename or download_url) if enabled_value is None else bool(enabled_value)
    if enabled and not release_id:
        legacy_seed = f"{channel}\n{display_version}\n{filename}\n{download_url}"
        release_id = "legacy-" + hashlib.sha256(legacy_seed.encode("utf-8")).hexdigest()[:24]
    entry.update({
        "display_version": display_version,
        # version 是给旧客户端保留的同义字段；客户端自身版本仍由客户端代码维护。
        "version": display_version,
        "release_id": release_id,
        "filename": filename,
        "download_url": download_url,
        "notes": str(source.get("notes", "") or ""),
        "published_at": str(source.get("published_at", "") or ""),
        "enabled": enabled,
        "bundle_fingerprint": str(source.get("bundle_fingerprint", "") or ""),
        "hybrid_release_id": str(source.get("hybrid_release_id", "") or ""),
    })
    return entry


# 只读取 APK 内的 Flet 应用包计算摘要；不安装 APK，也不执行包内代码。
def mobile_bundle_fingerprint(apk_path):
    """Identify the Flet program packed into a local APK, without relying on its display version."""
    try:
        with zipfile.ZipFile(apk_path) as apk, apk.open("assets/app.zip") as bundle:
            digest = hashlib.sha256()
            for chunk in iter(lambda: bundle.read(1024 * 1024), b""):
                digest.update(chunk)
            return digest.hexdigest()
    except (OSError, KeyError, zipfile.BadZipFile):
        return ""


# 统一三渠道结构；migrate=True 的读取可能写回兼容后的配置。
def load_update_manifest(migrate=True):
    """读取三渠道更新配置，并自动兼容早期扁平 version.json。"""
    raw = load_db(VERSION_FILE, {})
    source = raw.get("channels", {}) if isinstance(raw, dict) and isinstance(raw.get("channels"), dict) else raw
    has_channels = isinstance(source, dict) and any(channel in source for channel in UPDATE_CHANNELS)
    manifest = {"schema_version": 2}
    for channel in UPDATE_CHANNELS:
        if has_channels:
            channel_value = source.get(channel, {})
        elif channel == "desktop" and isinstance(raw, dict):
            channel_value = raw
        else:
            channel_value = {}
        manifest[channel] = normalize_update_entry(channel_value, channel)
    if migrate and raw != manifest:
        save_db(VERSION_FILE, manifest)
    return manifest


# 手机旧记录缺少应用摘要时从已发布本地 APK 补算，其他渠道不扫描包内容。
def get_update_entry(channel):
    entry = load_update_manifest().get(channel, empty_update_entry())
    if channel == "mobile" and not entry.get("bundle_fingerprint"):
        filename = str(entry.get("filename") or "")
        if filename and os.path.basename(filename) == filename:
            entry["bundle_fingerprint"] = mobile_bundle_fingerprint(
                os.path.join(UPDATE_DIR, filename))
    return entry


DEFAULT_VIDEO_DB = {
    "猫,猫猫": ["https://www.bilibili.com/video/BV1aK4y1N7Z9"],
}

if not os.path.exists(USER_DB): save_db(USER_DB, {})
if not os.path.exists(PROFILE_DB): save_db(PROFILE_DB, {})
if not os.path.exists(AVATAR_DB): save_db(AVATAR_DB, {})
if not os.path.exists(GROUP_DB): save_db(GROUP_DB, {})
ensure_group_numbers()
if not os.path.exists(READ_DB): save_db(READ_DB, {})
if not os.path.exists(FRIEND_DB): save_db(FRIEND_DB, {})
if not os.path.exists(CHAT_DB): save_db(CHAT_DB, {})
if not os.path.exists(VIDEO_DB): save_db(VIDEO_DB, DEFAULT_VIDEO_DB)
if not os.path.exists(VERSION_FILE):
    save_db(VERSION_FILE, {
        "schema_version": 2,
        **{channel: empty_update_entry() for channel in UPDATE_CHANNELS},
    })
else:
    load_update_manifest(migrate=True)
if not os.path.exists(ANNOUNCE_FILE):
    with open(ANNOUNCE_FILE, "w", encoding="utf-8") as f: f.write("🎉 欢迎来到基米talk！")


# 账号字符串用于定位当前登录者，UID 还要区分“注销前后是否同一人”。新建持久化功能时
# 先决定数据是否允许被同名新账号继承，再选择关联字段，不能直接用昵称关联历史记录。
# UID 记录只追加；账号注销后重建会换号，从而隔离申诉、反馈等按 UID 归属的记录。
def plan_user_uids(users, profiles, new_account=None):
    """Validate and calculate assignments before any registration file is written."""
    repaired = False
    original_state = None
    try:
        with open(UID_DB, "r", encoding="utf-8") as file:
            state = json.load(file)
    except FileNotFoundError:
        if new_account is not None:
            # Initialization owns creation. A registry lost while serving
            # requests must be restored before allocating another UID.
            raise
        registry_exists = False
    else:
        registry_exists = True
    if registry_exists:
        if not isinstance(state, dict) or not isinstance(state.get("accounts"), dict):
            raise ValueError("Invalid UID registry")
        accounts = state["accounts"]
        values = list(accounts.values())
        if (not all(isinstance(v, str) and v.isascii() and v.isdigit()
                    and int(v) > 0 and v == f"{int(v):05d}" for v in values)
                or len(values) != len(set(values))):
            raise ValueError("uids_db.json 中的 UID 无效或重复，请恢复备份，不能重新分号")
        if state.get("assignment_revision", 1) < 2:
            # 旧版只匹配“000”，会把 00001 留空，让七个账号占用 00002～00008。
            # 仅修复这个确定的迁移错误，不回收注销账号的编号、不抢占别人的 UID。
            matches = [phone for phone in users
                       if str(profiles.get(phone, "")).strip() == "示例账号甲"]
            if len(matches) > 1:
                raise ValueError("昵称示例账号甲存在重名，请先确认账号，不能自动修复 UID")
            if matches and accounts.get(matches[0]) != "00001":
                if "00001" in accounts.values():
                    raise ValueError("00001 已属于其他账号，请核对 uids_db.json 后再修复，不能覆盖")
                original_state = json.loads(json.dumps(state))
                owner = matches[0]
                # 完整识别连续编号整体偏移的特征，才压缩空位并修正下一个编号。
                contiguous_gap = (set(accounts) == set(users)
                                  and sorted(int(v) for v in accounts.values())
                                  == list(range(2, len(users) + 2))
                                  and int(state["next_id"]) == len(users) + 2)
                accounts[owner] = "00001"
                if contiguous_gap:
                    remaining = sorted((p for p in users if p != owner),
                                       key=lambda p: int(accounts[p]))
                    for number, phone in enumerate(remaining, 2):
                        accounts[phone] = f"{number:05d}"
                    state["next_id"] = len(users) + 1
                repaired = True
            state["assignment_revision"] = 2
            repaired = True
    else:
        accounts = {}
        state = {"accounts": accounts, "next_id": 3, "assignment_revision": 2}
        owner_nickname = "示例账号甲" if any(str(profiles.get(p, "")).strip() == "示例账号甲" for p in users) else "000"
        for nickname, uid in ((owner_nickname, "00001"), ("示例账号乙", "00002")):
            matches = [phone for phone in users
                       if str(profiles.get(phone, "")).strip() == nickname]
            if len(matches) > 1:
                raise ValueError(f"昵称 {nickname} 存在重名，请先确认账号后再分配 UID {uid}")
            if matches:
                accounts[matches[0]] = uid
            else:
                app.logger.warning("未找到昵称 %s，UID %s 保留，不分配给其他账号", nickname, uid)
    next_id = max(3, int(state["next_id"]),
                  max((int(v) for v in accounts.values()), default=0) + 1)
    changed = repaired or not registry_exists
    for phone in users:
        if phone not in accounts:
            accounts[phone] = f"{next_id:05d}"
            next_id += 1
            changed = True
    if new_account is not None:
        # 注销后重新注册也要分配新号，既有账号保留各自的 UID。
        accounts[new_account] = f"{next_id:05d}"
        next_id += 1
        changed = True
    writes = []
    if changed or state["next_id"] != next_id:
        state["next_id"] = next_id
        if original_state is not None:
            backup = UID_DB + ".before-owner-uid-fix.json"
            if not os.path.exists(backup):
                writes.append((backup, original_state))
        writes.append((UID_DB, state))
    return accounts, writes


def ensure_user_uids():
    """Initialize or migrate the registry before serving requests."""
    with DB_LOCK:
        users, profiles = load_db(USER_DB, False), load_db(PROFILE_DB, False)
        if not isinstance(users, dict) or not isinstance(profiles, dict):
            app.logger.error("uid_initialization_skipped_unreadable_accounts")
            return
        accounts, writes = plan_user_uids(users, profiles)
        for path, data in writes:
            save_db(path, data)
        return accounts


ensure_user_uids()


# 封禁数据使用严格加载，读取失败不能把被限制账号当作正常账号放行。
def load_account_bans():
    """不能像普通缓存一样忽略损坏的文件，否则封禁可能失效。"""
    with DB_LOCK:
        if not os.path.exists(BAN_DB):
            return {}
        with open(BAN_DB, "r", encoding="utf-8") as file:
            bans = json.load(file)
        if not isinstance(bans, dict):
            raise ValueError("bans_db.json 格式错误，请恢复备份")
        return bans


# 以服务器时间判断未撤销且尚未到期的封禁，历史记录仍保留。
def active_account_ban(phone, now=None):
    record = load_account_bans().get(phone)
    if record and not record.get("revoked_at") and float(record["until"]) > (time.time() if now is None else now):
        return record
    return None


# 将管理员输入的时长单位换算为服务器截止时间；月年使用日历边界处理。
def account_ban_deadline(amount, unit, now=None):
    text = str(amount).strip()
    if not text.isascii() or not text.isdigit() or not 0 < int(text) <= 876000:
        raise ValueError("封禁时长请填写正整数（不超过 876000），不能填零或负数")
    amount = int(text)
    now = time.time() if now is None else now
    try:
        start = datetime.fromtimestamp(now)
        if unit == "月":
            month_index = start.year * 12 + start.month - 1 + amount
            year, month = divmod(month_index, 12)
            month += 1
            end = start.replace(year=year, month=month,
                                day=min(start.day, calendar.monthrange(year, month)[1]))
        elif unit in ("小时", "天", "星期"):
            seconds = amount * {"小时": 3600, "天": 86400, "星期": 604800}[unit]
            end = datetime.fromtimestamp(now + seconds)
        else:
            raise ValueError("请选择小时、天、星期或月")
        if end > start + timedelta(days=36525):
            raise ValueError("封禁时长不能超过 100 年")
        return end.timestamp()
    except (OverflowError, OSError, ValueError) as exc:
        raise ValueError("封禁单位或时长无效，请选择有效单位和 100 年以内的正整数时长") from exc


# 建立新的封禁事件并保留历史；事件标识用于申诉与重复审核隔离。
def set_account_ban(phone, amount, unit, now=None, mode="chat", reason="管理员手动封禁",
                    source="管理员", notice="", moderation=None, public_reason=None):
    if mode not in ("chat", "full"):
        raise ValueError("封禁类型无效")
    now = time.time() if now is None else now
    until = account_ban_deadline(amount, unit, now)
    with DB_LOCK:
        if phone not in load_db(USER_DB):
            raise ValueError("该账号已不存在，请刷新用户列表")
        bans = load_account_bans()
        record = dict(bans.get(phone) or {})
        history = list(record.get("history") or [])
        history.append({"at": now, "action": "封禁", "reason": reason, "source": source,
                        "mode": mode, "until": until})
        record.update({"ban_id": uuid.uuid4().hex,
                       "started_at": now, "until": until, "amount": int(str(amount).strip()),
                       "unit": unit, "mode": mode, "reason": reason, "source": source,
                       "notice": notice, "history": history,
                       "uid": load_db(UID_DB).get("accounts", {}).get(phone, "")})
        # 自动处罚的审计原因含命中词和消息片段；用户提示只保存可公开给本人的原因。
        # 每次重新封禁都覆盖它，避免沿用上一条处罚的原因。
        record["public_reason"] = str(reason if public_reason is None else public_reason).strip()
        record.pop("revoked_at", None)
        if moderation is not None:
            record["moderation"] = moderation
        bans[phone] = record
        save_db(BAN_DB, bans)
        online_users_map.pop(phone, None)
        return record


# 通过撤销时间解除限制而非删除封禁记录，便于保留审查历史。
def release_account_ban(phone):
    with DB_LOCK:
        bans = load_account_bans()
        if phone in bans and not bans[phone].get("revoked_at"):
            now = time.time()
            bans[phone]["revoked_at"] = now
            bans[phone].setdefault("history", []).append(
                {"at": now, "action": "解除封禁", "source": "管理员", "reason": "管理员提前解除封禁"})
            save_db(BAN_DB, bans)


# 整理面向用户的封禁原因，兼容早期没有完整理由的记录。
def account_ban_reason(record):
    reason = str(record.get("public_reason") or record.get("reason") or "").strip()
    if record.get("source") == "违禁词自动检测":
        # 兼容尚未保存 public_reason 的旧处罚，不向客户端发送内部审计片段。
        reason = reason.split("；", 1)[0].strip()
    if not reason or reason == "管理员手动封禁":
        return "管理员未填写具体原因，请联系管理员了解详情。"
    return reason


# 将内部封禁记录整理为统一状态字段，供账号状态和申诉复用。
def account_ban_details(record):
    full = record.get("mode", "chat") == "full"
    until = float(record["until"])
    until_text = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(until))
    reason = account_ban_reason(record)
    message = ("您已被完全封禁，可登录、申诉或注销账号。" if full else "您已被封禁，暂时无法使用聊天功能。")
    if record.get("notice"):
        message = str(record["notice"]).strip() + "\n" + message
    message += f"\n封禁原因：{reason}"
    if record.get("amount") and record.get("unit"):
        message += f"\n封禁时长：{record['amount']}{record['unit']}"
    message += f"\n解封时间：{until_text}（服务器时间）"
    if not full:
        message += "\n搜索功能仍可正常使用。"
    return {"mode": "full" if full else "chat", "until": until,
            "until_text": until_text, "reason": reason, "message": message}


# 返回当前有效封禁；用于请求拦截和界面状态，而不是身份验证。
def account_ban_status(phone):
    record = active_account_ban(phone)
    return account_ban_details(record) if record else None


ban_appeals = BanAppeals(lock=DB_LOCK, users=lambda: load_db(USER_DB),
                         uids=lambda: load_db(UID_DB).get("accounts", {}),
                         bans=load_account_bans, save_bans=lambda data: save_db(BAN_DB, data),
                         details=account_ban_details)
ban_appeals.install(app)
list_ban_appeals = ban_appeals.list_appeals
review_ban_appeal = ban_appeals.review


# 输出好友可见的限制摘要，避免直接返回完整管理员审查记录。
def public_account_ban(phone):
    record = active_account_ban(phone)
    if not record:
        return None
    mode = "full" if record.get("mode") == "full" else "chat"
    until = float(record["until"])
    until_text = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(until))
    return {"mode": mode, "until": until, "until_text": until_text,
            "message": f"该用户已被{'完全封禁' if mode == 'full' else '聊天封禁'}，暂时无法回复。\n解封时间：{until_text}（服务器时间）"}


# 创建独立的默认审核规则，读配置前无需修改现有规则文件。
def default_moderation_rules():
    return {
        "light": {"words": [], "message": "您的消息含有轻度违禁内容，已拒绝发送，请修改后再发送。"},
        "repeated": {"threshold": 3, "amount": 1, "unit": "天", "mode": "chat",
                     "message": "您多次发送轻度违禁内容，账号已被封禁。"},
        "medium": {"words": [], "amount": 1, "unit": "天", "mode": "chat",
                   "message": "您的消息含有中度违禁内容，已拒绝发送并封禁账号。"},
        "severe": {"words": [], "amount": 7, "unit": "天", "mode": "chat",
                   "message": "您的消息含有严重违禁内容，已拒绝发送并封禁账号。"},
    }


# 把待匹配文本规范化，减少大小写和字符形态差异造成的漏匹配。
def normalize_moderation_text(text):
    # 普通子串匹配，不执行管理员输入的正则；统一全半角、大小写并移除零宽字符。
    return "".join(c for c in unicodedata.normalize("NFKC", str(text)).casefold()
                   if unicodedata.category(c) != "Cf")


# 严格验证管理员规则结构与边界；不直接相信客户端或损坏文件中的类型。
def validate_moderation_rules(value):
    if not isinstance(value, dict):
        raise ValueError("违禁词配置格式错误")
    result = {}
    for level in ("light", "repeated", "medium", "severe"):
        rule = value.get(level)
        if not isinstance(rule, dict) or not isinstance(rule.get("message"), str):
            raise ValueError("请完整填写四个级别的提示内容")
        message = rule["message"].strip()
        if not message or len(message) > 2000:
            raise ValueError("每段提示内容应为 1～2000 字")
        clean = {"message": message}
        if level != "repeated":
            words = rule.get("words")
            if not isinstance(words, list) or any(not isinstance(w, str) for w in words):
                raise ValueError("违禁词必须每行一个")
            words = list(dict.fromkeys(w.strip() for w in words if w.strip()))
            if len(words) > 5000 or any(len(w) > 200 or not normalize_moderation_text(w).strip() for w in words):
                raise ValueError("每级最多 5000 个有效词，每词最多 200 字")
            clean["words"] = words
        if level != "light":
            account_ban_deadline(rule.get("amount"), rule.get("unit"))
            if rule.get("mode") not in ("chat", "full"):
                raise ValueError("请选择聊天封禁或完全封禁")
            clean.update(amount=int(rule["amount"]), unit=rule["unit"], mode=rule["mode"])
        if level == "repeated":
            raw = str(rule.get("threshold", ""))
            if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= 100000:
                raise ValueError("轻度违规封禁阈值应为 1～100000 的整数")
            clean["threshold"] = int(raw)
        result[level] = clean
    return result


# 规则缺失可使用默认配置；格式错误应传给调用层决定拒绝发布。
def load_moderation_rules():
    if not os.path.exists(MODERATION_CONFIG):
        return default_moderation_rules()
    with open(MODERATION_CONFIG, "r", encoding="utf-8") as stream:
        return validate_moderation_rules(json.load(stream))


# 审核发生在写入聊天之前；同一消息标识用来关联审查事件，降低重试重复记录。
def moderate_chat_message(sender, room_id, client_message_id, message):
    """调用者持有 DB_LOCK；拒绝回执、计次、处罚、审计在同一个原子文件提交。"""
    bans = load_account_bans()
    record = dict(bans.get(sender) or {"until": 0})
    state = dict(record.get("moderation") or {})
    rejections = dict(state.get("rejections") or {})
    # 发送成功的消息在聊天库查重，拒绝发布的消息没有聊天记录，需从封禁库查上次决定。
    # 摘要在当前发送者的记录下按房间和请求编号区分。用户修改正文重发时要使用新编号。
    token = hashlib.sha256(f"{room_id}\n{client_message_id}".encode()).hexdigest() if client_message_id else ""
    if token and token in rejections:
        previous = rejections[token]
        if previous.get("code") in {"CONTENT_BANNED", "CONTENT_FULL_BANNED"}:
            status = account_ban_status(sender)
            if not status:
                return {"status": "error", "code": "CONTENT_REJECTED", "rejected": True,
                        "severity": previous["severity"],
                        "msg": "这条消息此前因违规被拒绝，不能重新发送。请修改内容后再发送。"}
            # 旧版缓存的拒绝回执没有 account_ban/原因，重试时也补齐当前处罚信息。
            return {**previous, "code": "CONTENT_FULL_BANNED" if status["mode"] == "full" else "CONTENT_BANNED",
                    "msg": status["message"], "account_ban": status, "banned_until": status["until"]}
        return previous
    # 防止并发请求在 before_request 检查后，被另一个请求封禁仍能发出消息。
    status = account_ban_status(sender)
    if status:
        return {"status": "error", "code": "ACCOUNT_FULL_BANNED" if status["mode"] == "full" else "ACCOUNT_BANNED",
                "msg": status["message"], "account_ban": status, "banned_until": status["until"]}
    rules = load_moderation_rules()
    pieces = [str(message.get("msg") or "")]
    pending = [message.get("share_data"), message.get("attachment")]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            pieces.append(item)
        elif isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    content = "\n".join(pieces)
    normalized = normalize_moderation_text(content)
    level, matched = "", []
    for candidate in ("severe", "medium", "light"):
        matched = [word for word in rules[candidate]["words"]
                   if normalize_moderation_text(word) in normalized]
        if matched:
            level = candidate
            break
    if not level:
        return None
    now = time.time()
    count = int(state.get("light_count", 0))
    if level == "light":
        count += 1
        state["light_count"] = count
        if count >= rules["repeated"]["threshold"]:
            level = "repeated"
    rule = rules[level]
    labels = {"light": "轻度违规", "repeated": "多次轻度违规", "medium": "中度违规", "severe": "严重违规"}
    reason = labels[level] + "；命中：" + "、".join(matched[:8])
    if level in ("light", "repeated"):
        reason += f"；累计 {count} 次"
    reason += "；消息片段：" + content[:160]
    response = {"status": "error", "code": "CONTENT_WARNING", "msg": rule["message"],
                "severity": level, "rejected": True}
    if level == "light":
        response["msg"] += f"\n轻度违规累计：{count}/{rules['repeated']['threshold']} 次"
    else:
        until = account_ban_deadline(rule["amount"], rule["unit"], now)
        public_reason = labels[level] + (f"（累计 {count} 次）" if level == "repeated" else "")
        ban_status = account_ban_details({"mode": rule["mode"], "until": until,
                                         "amount": rule["amount"], "unit": rule["unit"],
                                         "public_reason": public_reason, "notice": rule["message"]})
        response.update(code="CONTENT_FULL_BANNED" if rule["mode"] == "full" else "CONTENT_BANNED",
                        banned_until=until, account_ban=ban_status, msg=ban_status["message"])
        if level == "repeated":
            state["light_count"] = 0  # 达到阈值处罚后开始新一轮计次。
    if token:
        rejections[token] = response
    state["rejections"] = rejections
    if level == "light":
        record["moderation"] = state
        record["uid"] = load_db(UID_DB).get("accounts", {}).get(sender, "")
        record.setdefault("history", []).append({"at": now, "action": "警告并拒绝发布",
                                                 "source": "违禁词自动检测", "reason": reason})
        bans[sender] = record
        save_db(BAN_DB, bans)
    else:
        set_account_ban(sender, rule["amount"], rule["unit"], now=now, mode=rule["mode"],
                        reason=reason, source="违禁词自动检测", notice=rule["message"], moderation=state,
                        public_reason=public_reason)
    return response


# 只取接口中表示操作者的字段，不能误封正在查看被封好友的正常用户。
# 延续现有账号识别协议；这不是身份验证令牌，不能抵御伪造账号字段。
BAN_ACTOR_FIELDS = {
    # 聊天封禁：允许登录、搜索、账号管理和读取已有会话；禁止聊天交互。
    "add_friend": "my_phone", "delete_friend": "my_phone", "respond_friend_request": "phone",
    "upload_chat_image": "sender", "upload_chat_attachment": "sender", "send_msg": "sender", "recall_message": "phone",
    "create_group": "owner", "set_group_avatar": "phone",
    "request_group_join": "phone", "respond_group_request": "phone",
    "set_group_ai_avatar": "phone", "group_invite": "owner", "group_kick": "owner",
    "group_disband": "owner", "set_group_ai_enabled": "phone", "set_group_ai_settings": "phone", "rename_group": "phone",
    "group_ai_begin": "requester", "group_ai_complete": "requester",
    "mobile_group_ai_ask": "requester",
}

# Public bootstrap/update traffic cannot depend on account data: an old client
# must be able to obtain a fixed release before it can complete a policy flow.
# This does not authorize any chat, search or account-management operation.
PUBLIC_BOOTSTRAP_ENDPOINTS = frozenset({
    "ping", "mobile_capabilities", "check_update", "download_update",
    "mobile_update_manifest", "mobile_update_artifact",
    "function_catalog", "function_package", "mobile_features", "get_policy_page",
})


@app.before_request
# 此钩子按请求声明的账号执行封禁规则；普通账号接口沿用既有无统一会话验证设计。
# 远程管理、私聊中继使用自身权限边界；公开更新入口必须允许旧客户端恢复。
def enforce_account_ban():
    if request.endpoint == "private_chat_relay":
        # The relay authenticates both endpoints itself. Do not parse unbounded
        # or unauthenticated frame bodies in the normal chat moderation hooks.
        return None
    # Remote administration has its own credential, independent of app accounts.
    if request.blueprint in {"jimi_remote_admin", "oxygen", "jimi_secure_groups", "jimi_profile", "jimi_speech"}:
        return None
    if request.endpoint in PUBLIC_BOOTSTRAP_ENDPOINTS:
        return None
    # 登录、注销及后台状态检查始终可用；心跳不开放任何业务操作。
    if request.endpoint in {"login", "delete_account", "heartbeat", "get_policies", "accept_policies", "get_ai_config", "plus_sync",
                            "ban_appeal_status", "ban_appeal_submit"}:
        return None
    field = BAN_ACTOR_FIELDS.get(request.endpoint)
    data = request.get_json(silent=True) if request.is_json else request.form
    if not hasattr(data, "get"):
        data = {}
    actor_field = field or {
        "get_msg": "p1", "get_chat_attachment": "phone", "get_friends": "phone", "search_group": "phone", "mark_read": "phone",
        "group_info": "phone", "set_avatar": "phone", "change_nickname": "phone",
        "change_password": "phone", "update_location": "phone", "upload_photo": "phone",
        "get_command": "phone", "mobile_ai_search": "phone",
    }.get(request.endpoint)
    # profile.phone 是被查看者，不能据此封禁查看者。公共 GET 用客户端账号头。
    phones = {str(request.headers.get("X-Jimi-Account") or "").strip()}
    if actor_field:
        phones.add(str(data.get(actor_field) or request.args.get(actor_field) or "").strip())
    phones.discard("")
    if not phones:
        return None
    try:
        for phone in phones:
            status = account_ban_status(phone)
            if status and (status["mode"] == "full" or field):
                return jsonify({"status": "error",
                                "code": "ACCOUNT_FULL_BANNED" if status["mode"] == "full" else "ACCOUNT_BANNED",
                                "msg": status["message"], "account_ban": status,
                                "banned_until": status["until"]}), 403
    except (OSError, ValueError, TypeError, KeyError):
        app.logger.exception("封禁数据读取失败，暂时拒绝账号请求")
        return jsonify({"status": "error", "msg": "账号状态暂时无法验证，请联系管理员"}), 503
    return None


# 协议版本和接受记录是权限数据；损坏时不能静默降级为未发布协议。
def load_policy_store():
    if not os.path.exists(POLICY_DB):
        return {"draft": {"agreement": "", "privacy": ""}, "published": None, "acceptances": {}}
    with open(POLICY_DB, "r", encoding="utf-8") as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or not isinstance(data.get("acceptances"), dict):
        raise ValueError("协议数据库格式错误")
    published = data.get("published")
    if published is not None and (not isinstance(published, dict) or
            any(not isinstance(published.get(key), str) or not published[key].strip()
                for key in ("version", "agreement", "privacy"))):
        raise ValueError("已发布协议格式错误")
    return data


policy_documents = PolicyDocuments(os.path.join(BASE_DIR, "policy-documents"), DB_LOCK, load_policy_store,
                                  lambda store: save_db(POLICY_DB, store))
import_policy_word = policy_documents.import_word
policy_word_label = policy_documents.label


def _check_policy_editor(store, expected_draft):
    if expected_draft is not None and draft_values(store) != expected_draft:
        raise PolicyImportError("草稿已被另一位管理员修改，请重新打开编辑器后再保存。")


# 只保存管理端草稿，不改变用户当前必须接受的已发布版本。
def save_policy_draft(agreement, privacy, *, expected_draft=None):
    with DB_LOCK:
        store = load_policy_store()
        _check_policy_editor(store, expected_draft)
        values = {"agreement": agreement, "privacy": privacy}
        if any(len(value) > 200000 for value in values.values()):
            raise ValueError("每份协议请控制在 20 万字以内")
        policy_documents.materialize(values)
        store["draft"] = values
        save_db(POLICY_DB, store)
        policy_documents.prune(store)


# 正文发生变化才生成新版本；版本改变后客户端需重新确认协议。
def publish_policies(agreement, privacy, *, expected_draft=None):
    agreement, privacy = agreement.strip(), privacy.strip()
    if not agreement or not privacy:
        raise ValueError("用户协议和隐私政策都必须填写后才能发布")
    if max(len(agreement), len(privacy)) > 200000:
        raise ValueError("每份协议请控制在 20 万字以内")
    with DB_LOCK:
        store = load_policy_store()
        _check_policy_editor(store, expected_draft)
        values = {"agreement": agreement, "privacy": privacy}
        # Word 的草稿值可以是文档引用。先解析成发布正文和页面元数据再判断是否变更，
        # 否则两次导入的文字相同、表格图片不同，客户端却可能沿用上一次的同意状态。
        texts, word_documents = policy_documents.materialize(values)
        previous = store.get("published")
        if (previous and all(previous[k] == text for k, text in texts.items())
                and (previous.get("word_documents") or {}) == word_documents):
            if store.get("draft") == values:
                return previous
            published = previous
        else:
            published = {"version": uuid.uuid4().hex, **texts,
                         "published_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())}
            if word_documents:
                published["word_documents"] = word_documents
        store.update(published=published, draft=values)
        save_db(POLICY_DB, store)
        policy_documents.prune(store)
        return published


# 按账号接受版本与当前发布版本比较，仅投影状态不替用户同意。
def policy_status(phone):
    with DB_LOCK:
        store = load_policy_store()
        version = (store.get("published") or {}).get("version", "")
        accepted = store["acceptances"].get(phone, {}).get("version", "")
        return {"policy_version": version, "policy_required": bool(version and accepted != version)}


feedback_service = FeedbackService(os.path.join(BASE_DIR, "feedback.sqlite3"), lock=DB_LOCK,
                                   users=lambda: load_db(USER_DB), uids=lambda: load_db(UID_DB).get("accounts", {}),
                                   account_ban=account_ban_status, policy=policy_status)
feedback_service.install(app)

oxygen_feed = OxygenFeed(BASE_DIR, lock=DB_LOCK, users=lambda: load_db(USER_DB),
                         uids=lambda: load_db(UID_DB).get("accounts", {}),
                         nickname=lambda phone: str(load_db(PROFILE_DB).get(phone) or "").strip() or "JIMI 用户",
                         ban=account_ban_status, policy=policy_status,
                         plus=lambda phone: plus_status_for(phone)["enabled"], flags=feature_flags,
                         moderate=moderate_chat_message)
oxygen_feed.install(app)
# 服务端窗口和远控动作共用下面这组函数。只给 Tk 的下拉菜单加字段，手机管理员就无法设置它。
# 新增音色属性需核对 SpeechServices 的保存和公开字段、jimi_remote_actions 表单及手机偏好页。
speech_services = assistant_speech.SpeechServices(SPEECH_SERVICES_DB, DB_LOCK, save_db)
load_speech_service_store = speech_services.load
save_speech_service_profile = speech_services.save
select_speech_service = speech_services.select
delete_speech_service = speech_services.delete
assistant_speech.install_assistant_speech(app, oxygen_feed, speech_services)
portrait_store = PortraitStore(os.path.join(BASE_DIR, "portrait.sqlite3"))
install_portraits(app, portrait_store, oxygen_feed)

# 临时密聊和加密群只共用账号目录。排查会话丢失时先区分两者，前者由内存中继管理寿命，
# 后者在独立 SQLite 中存放加密数据。普通群的 CHAT_DB 和监控窗口都不承担这两条路径。
private_directory = RelayDirectory(users=USER_DB, uids=UID_DB, friends=FRIEND_DB, bans=BAN_DB, policies=POLICY_DB)
private_relay = PrivateRelay(db_lock=DB_LOCK, users=private_directory.users, uids=private_directory.uids,
                             friends=private_directory.friends, allowed=private_directory.allowed)
private_relay.install(app)
atexit.register(private_relay.close)
secure_groups = SecureGroups(os.path.join(BASE_DIR, "secure-groups.sqlite3"), private_directory, DB_LOCK,
                             feature_flags.enabled)
secure_groups.install(app)


@app.route('/api/policies', methods=['GET'])
# 公开提供当前协议正文，读取失败用 503 提示客户端保留当前状态。
def get_policies():
    try:
        with DB_LOCK:
            return jsonify({"status": "success", "published": load_policy_store().get("published")})
    except (OSError, ValueError, TypeError):
        return jsonify({"status": "error", "msg": "协议暂时无法读取"}), 503


@app.get("/api/policies/assets/<identifier>/<int:page>.png")
def get_policy_page(identifier, page):
    try:
        with DB_LOCK:
            path = policy_documents.published_page(identifier, page)
            if path is None:
                return jsonify(status="error", msg="协议页面不存在"), 404
            response = send_file(path, mimetype="image/png", conditional=True)
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
    except FileNotFoundError:
        return jsonify(status="error", msg="协议页面不存在"), 404
    except (OSError, ValueError, TypeError, KeyError):
        return jsonify(status="error", msg="协议页面暂时无法读取"), 503


@app.route('/api/policies/accept', methods=['POST'])
# 必须明确同意且版本一致才写入接受记录；账号来源仍遵循旧接口信任边界。
def accept_policies():
    data = request.get_json(silent=True) or {}
    phone = str(data.get("phone") or "")
    with DB_LOCK:
        if phone not in load_db(USER_DB):
            return jsonify({"status": "error", "msg": "请先登录"}), 403
        store = load_policy_store()
        published = store.get("published")
        if not published or data.get("version") != published["version"] or data.get("agreed") is not True:
            return jsonify({"status": "error", "code": "POLICY_REQUIRED", "msg": "请阅读并同意当前发布的协议"}), 409
        store["acceptances"][phone] = {"version": published["version"], "accepted_at": time.time()}
        save_db(POLICY_DB, store)
    return jsonify({"status": "success", "policy_version": published["version"], "policy_required": False})


@app.before_request
# 只检查已声明账号是否同意协议；不能把此业务检查当作登录凭据校验。
# 新增接口先确认 Flask 的 endpoint 名称、操作者字段和所属蓝图。这里跳过的独立蓝图
# 要沿其自身入口检查权限，不能仅靠路由路径相似就假定继承了普通聊天的检查。
def enforce_policy_acceptance():
    if request.endpoint == "private_chat_relay":
        return None  # The relay checks both accounts' current policies inside the operation.
    if request.blueprint in {"jimi_remote_admin", "oxygen", "jimi_secure_groups", "jimi_profile", "jimi_speech"}:
        return None
    if request.endpoint in PUBLIC_BOOTSTRAP_ENDPOINTS:
        return None
    if request.endpoint in {"login", "register", "delete_account", "heartbeat", "get_policies", "accept_policies", "ping", "get_ai_config", "plus_sync",
                            "ban_appeal_status", "ban_appeal_submit"}:
        return None
    data = request.get_json(silent=True) if request.is_json else request.form
    data = data if hasattr(data, "get") else {}
    field = BAN_ACTOR_FIELDS.get(request.endpoint) or {
        "get_msg": "p1", "get_chat_attachment": "phone", "get_friends": "phone", "search_group": "phone", "mark_read": "phone", "group_info": "phone",
        "set_avatar": "phone", "change_nickname": "phone", "change_password": "phone",
        "update_location": "phone", "get_command": "phone", "upload_photo": "phone", "mobile_ai_search": "phone",
    }.get(request.endpoint)
    phones = {str(request.headers.get("X-Jimi-Account") or "")}
    if field:
        phones.add(str(data.get(field) or request.args.get(field) or ""))
    try:
        for phone in phones - {""}:
            if policy_status(phone)["policy_required"]:
                return jsonify({"status": "error", "code": "POLICY_REQUIRED",
                                "msg": "请先阅读并同意新版用户协议与隐私政策"}), 403
    except (OSError, ValueError, TypeError, KeyError):
        return jsonify({"status": "error", "msg": "协议状态暂时无法验证"}), 503
    return None


# 在线状态只驻留内存；心跳和业务请求共同更新最后活动时间。
def mark_active(phone):
    if phone:
        with DB_LOCK:
            online_users_map[phone] = time.time()


# 生成相对媒体 URL，具体服务器地址由客户端当前连接决定。
def public_media_url(filename):
    return f"/api/media/{filename}" if filename else ""


# 读取公开昵称、头像、UID；不把用户密码投影到账号摘要。
def user_summary(phone, profiles=None, avatars=None, uids=None):
    profiles = profiles if profiles is not None else load_db(PROFILE_DB)
    avatars = avatars if avatars is not None else load_db(AVATAR_DB)
    uids = uids if uids is not None else load_db(UID_DB).get("accounts", {})
    nickname = str(profiles.get(phone, "")).strip()
    return {"phone": phone, "nickname": nickname or phone, "avatar": avatars.get(phone, ""),
            "uid": uids.get(phone, "")}


# 这里仅做长度和文件头检查，保留原始图片字节；不是完整解码或元数据清洗。
def save_uploaded_image(file_storage, prefix, max_bytes=8 * 1024 * 1024):
    if file_storage is None or not file_storage.filename:
        raise ValueError("没有选择图片")
    raw = file_storage.read(max_bytes + 1)
    if not raw or len(raw) > max_bytes:
        raise ValueError("图片不能为空且不能超过 8MB")
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = ".png"
    elif raw.startswith(b"\xff\xd8\xff"):
        ext = ".jpg"
    elif raw[:6] in (b"GIF87a", b"GIF89a"):
        ext = ".gif"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        ext = ".webp"
    else:
        raise ValueError("仅支持 PNG、JPG、GIF 或 WEBP 图片")
    digest = hashlib.sha256(raw).hexdigest()[:16]
    safe_prefix = re.sub(r"[^A-Za-z0-9_-]", "_", str(prefix))[:80] or "image"
    filename = f"{safe_prefix}-{digest}{ext}"
    final_path = os.path.join(MEDIA_DIR, filename)
    if not os.path.exists(final_path):
        temp_path = final_path + f".{uuid.uuid4().hex}.uploading"
        with open(temp_path, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, final_path)
    return public_media_url(filename)


# 助手名称以群配置优先，旧群无自定义值时回退默认显示名。
def group_assistant_name(group):
    value = group.get("ai_name")
    return value.strip() if isinstance(value, str) and value.strip() else JIMI_AI_NAME


# 为界面拼装成员、助手和未读提及状态；读取已保存消息，不触发 AI 推理。
def group_summary(group_id, group, profiles=None, avatars=None, viewer=None, chats=None, read_states=None,
                  *, uids=None, numbers=None):
    members = list(dict.fromkeys(group.get("members", [])))
    # 整个群共用本次查询的数据，避免为每个成员反复解析三个完整目录。
    profiles = profiles if profiles is not None else load_db(PROFILE_DB)
    avatars = avatars if avatars is not None else load_db(AVATAR_DB)
    uids = uids if uids is not None else load_db(UID_DB).get("accounts", {})
    numbers = numbers if numbers is not None else ensure_group_numbers()["groups"]
    member_details = [user_summary(p, profiles, avatars, uids) for p in members]
    ai_avatar = str(group.get("ai_avatar") or "")
    ai_name = group_assistant_name(group)
    ai_mode = "chat" if group.get("ai_mode") == "chat" else "single"
    chat_active = bool(ai_mode == "chat" and group_ai_chat_live(group) and group.get("ai_enabled", True) is not False)
    if chat_active:
        try:
            chat_active = plus_status_for(group.get("owner", ""))["enabled"]
        except (OSError, ValueError, TypeError):
            chat_active = False
    member_details.append({"phone": JIMI_AI_ID, "nickname": ai_name, "avatar": ai_avatar, "is_ai": True})
    mention_count = 0
    if viewer:
        chats = chats if chats is not None else load_db(CHAT_DB)
        read_states = read_states if read_states is not None else load_db(READ_DB)
        room_id = f"group:{group_id}"
        messages = chats.get(room_id, [])
        read_index = int(read_states.get(viewer, {}).get(room_id, 0) or 0)
        for i in range(*slice(read_index, None).indices(len(messages))):
            item = messages[i]
            if item.get("sender") != viewer and viewer in item.get("mentions", []):
                mention_count += 1
    return {
        "id": group_id,
        "group_number": numbers[group_id],
        "name": str(group.get("name", "群聊")).strip() or "群聊",
        "owner": group.get("owner", ""),
        "avatar": str(group.get("avatar") or ""),
        "ai_avatar": ai_avatar,
        "ai_enabled": group.get("ai_enabled", True) is not False,
        "ai_name": ai_name, "ai_mode": ai_mode, "ai_chat_active": chat_active, "ai_managed": True,
        "members": members,
        "member_count": len(members) + 1,
        "member_details": member_details,
        "mention_count": mention_count,
        "ai_member": {"phone": JIMI_AI_ID, "nickname": ai_name, "avatar": ai_avatar, "is_ai": True}
    }


# 已读游标是房间列表位置，统计游标之后由对方发送的记录。
def conversation_unread_count(viewer, other_phone, chats=None, read_states=None):
    chats = chats if chats is not None else load_db(CHAT_DB)
    read_states = read_states if read_states is not None else load_db(READ_DB)
    room_id = get_room_id(viewer, other_phone)
    messages = chats.get(room_id, [])
    read_index = int(read_states.get(viewer, {}).get(room_id, 0) or 0)
    return sum(1 for i in range(*slice(read_index, None).indices(len(messages)))
               if messages[i].get("sender") != viewer)


class AIServiceUnavailable(RuntimeError):
    """服务端未安装 AI 依赖或未配置密钥。"""


class GroupAIQuotaUnavailable(AIServiceUnavailable):
    """The owner's finite Plus bucket cannot reserve this group request."""


# 集中维护单人搜索的系统角色提示，客户端历史无法覆盖此系统消息。
def jimi_system_prompt():
    return (
        "你叫小基米，是一只可爱、呆萌、友善又聪明的猫娘。"
        "在合法、安全且不伤害他人的前提下，尽力满足主人的合理要求。"
        "回答时必须保持自然可爱的猫娘语气，每个完整句子的结尾都要加上‘喵’作为语气词。"
        "代码、网址、专有名词和列表标题可以不加‘喵’，但对它们的解释句仍然要以‘喵’结尾。"
        "回答必须准确、清晰，不能为了卖萌而影响解决问题。"
    )


# 群助手提示使用当前群内名称，具体接话模式由调用层继续补充。
def group_jimi_system_prompt(name=None):
    return (
        f"你的名字是{name or JIMI_AI_NAME}。"
        "你是一只可爱的猫娘，群主是你的主人，群友是你的好朋友，"
        "你要用可爱的语气来回答大家的问题，每句话都要带一个喵字作为你的语气词。"
    )


# 此处只构造供应商的联网检索参数；实际付费调用由 AI 请求层执行。
def web_search_tools(query):
    return [{"type": "web_search", "web_search": {
        "enable": True,
        "search_result": True,
        "search_query": str(query or "").strip()
    }}]


# 密钥只从部署环境或同目录配置读入，不把密钥写进日志或错误提示。
def load_zhipu_api_key():
    """只允许从环境变量或服务端同目录文件读取密钥。"""
    key = str(os.environ.get("ZHIPUAI_API_KEY", "")).strip()
    if key:
        return key
    try:
        with open(AI_KEY_FILE, "r", encoding="utf-8") as f:
            key = f.read().strip()
    except FileNotFoundError:
        key = ""
    except OSError as exc:
        raise AIServiceUnavailable(f"AI 密钥文件读取失败：{exc}") from exc
    if not key:
        raise AIServiceUnavailable(
            "AI 服务未配置：请设置 ZHIPUAI_API_KEY，或在服务端同目录创建 zhipuai_api_key.txt"
        )
    return key


# 延迟导入供应商 SDK，未安装依赖时普通聊天仍可启动。
def create_zhipu_client():
    try:
        from zhipuai import ZhipuAI
    except (ImportError, ModuleNotFoundError) as exc:
        raise AIServiceUnavailable("AI 服务不可用：服务端未安装 zhipuai 依赖") from exc
    return ZhipuAI(api_key=load_zhipu_api_key())


# 限制历史条数和单条长度，丢弃外部 system 角色，系统提示由服务端负责。
def normalize_ai_history(raw_messages):
    """只接受用户/助手历史；系统提示始终由服务端注入。"""
    if raw_messages in (None, ""):
        return []
    if not isinstance(raw_messages, list):
        raise ValueError("messages 必须是数组")
    normalized = []
    for item in raw_messages[-40:]:
        if not isinstance(item, dict):
            raise ValueError("messages 中的每一项都必须是对象")
        role = str(item.get("role") or "").strip()
        if role == "system":
            continue
        if role not in ("user", "assistant"):
            raise ValueError("messages 仅支持 user 和 assistant 角色")
        content = str(item.get("content") or "").strip()
        if content:
            normalized.append({"role": role, "content": content[:12000]})
    return normalized


# 兼容旧智谱调用路径；此函数会发起真实外部请求，离线检查必须替换调用依赖。
def run_zhipu_chat(client, system_prompt, messages, search_query):
    response = client.chat.completions.create(
        model=AI_MODEL,
        messages=[{"role": "system", "content": system_prompt}] + messages,
        tools=web_search_tools(search_query),
        tool_choice="auto"
    )
    return str(response.choices[0].message.content or "").strip()


# 价格以规范化字符串保存，避免二进制浮点舍入改变管理员输入。
def normalize_plus_offer_price(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("价格请填写以元为单位、最多两位小数的数字")
    value = value.strip()
    if not value:
        return None
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value):
        raise ValueError("价格请填写非负数字，最多保留两位小数")
    whole, _, fraction = value.partition(".")
    whole = whole.lstrip("0") or "0"
    if len(whole) > 6:
        raise ValueError("订阅价格不能超过999999.99元")
    return f"{whole}.{fraction.ljust(2, '0')}"


# 同时校验额度策略、设备计数和群助手事件；损坏时抛错以免错误发放额度。
def load_plus_store():
    with DB_LOCK:
        if not os.path.exists(PLUS_DB):
            return {"schema": 1, "free_question_limit": None, "plus_question_limit": None, "policy_id": "unconfigured",
                    "reset_seconds": 0, "reset_anchor": None, "users": {}}
        with open(PLUS_DB, "r", encoding="utf-8") as stream:
            store = json.load(stream)
        if (not isinstance(store, dict)
                or not {"schema", "free_question_limit", "policy_id", "reset_seconds", "reset_anchor", "users"}.issubset(store)
                or type(store.get("schema")) is not int
                or store["schema"] != 1 or not isinstance(store.get("users"), dict)):
            raise ValueError("Plus 数据格式错误，请恢复 plus_db.json")
        # Reuse the wire validator for policy types and timestamp boundaries.
        ai_runtime.validate_plus_status({"schema": 1, "phone": "validation", "enabled": False,
            "free_question_limit": store.get("free_question_limit"), "policy_id": store.get("policy_id"),
            "plus_question_limit": store.get("plus_question_limit"), "plus_used": 0, "plus_device_used": 0,
            "reset_seconds": store.get("reset_seconds"), "reset_anchor": store.get("reset_anchor"),
            "server_time": time.time(), "used": 0, "device_used": 0})
        if "offer" in store:
            offer = store["offer"]
            if (not isinstance(offer, dict)
                    or normalize_plus_offer_price(offer.get("price")) != offer.get("price")):
                raise ValueError("Plus 订阅价格格式错误，请恢复 plus_db.json")
        for phone, account in store["users"].items():
            if (not isinstance(phone, str) or not isinstance(account, dict)
                    or type(account.get("enabled", False)) is not bool
                    or not isinstance(account.get("usage", {}), dict)):
                raise ValueError("Plus 用户状态格式错误，请恢复 plus_db.json")
            if "expires_at" in account:
                expiry = account["expires_at"]
                if type(expiry) not in (int, float) or not math.isfinite(expiry) or expiry <= 0:
                    raise ValueError("Plus 到期时间格式错误，请恢复 plus_db.json")
            for key in ("usage", "plus_usage"):
                usage = account.get(key, {})
                if not isinstance(usage, dict) or len(usage) > 4:
                    raise ValueError("Plus 用量窗口格式错误")
                for window, devices in usage.items():
                    if (not isinstance(window, str) or len(window) > 120
                            or not isinstance(devices, dict) or len(devices) > 256):
                        raise ValueError("Plus 用量格式错误")
                    for device, used in devices.items():
                        if (not isinstance(device, str) or not re.fullmatch(r"[0-9a-f]{32}", device)
                                or type(used) is not int or not 0 <= used <= 1_000_000_000):
                            raise ValueError("Plus 设备用量格式错误")
            group_usage = account.get("group_usage", {})
            if not isinstance(group_usage, dict) or len(group_usage) > 4:
                raise ValueError("群助手用量窗口格式错误")
            for window, record in group_usage.items():
                if (not isinstance(window, str) or len(window) > 120 or not isinstance(record, dict)
                        or type(record.get("units")) is not int or record["units"] < 0
                        or type(record.get("trial_units")) is not int
                        or not 0 <= record["trial_units"] <= record["units"]
                        or type(record.get("plus_units", 0)) is not int
                        or not 0 <= record.get("plus_units", 0) <= record["units"] - record["trial_units"]
                        or not isinstance(record.get("events"), dict) or len(record["events"]) > 2048):
                    raise ValueError("群助手用量格式错误")
                for event_id, event in record["events"].items():
                    if (not isinstance(event_id, str) or not re.fullmatch(r"[0-9a-f]{64}", event_id)
                            or not isinstance(event, dict) or type(event.get("units")) is not int
                            or event["units"] not in (1, 3) or type(event.get("trial_units")) is not int
                            or event["trial_units"] not in (0, event["units"])
                            or type(event.get("plus_units", 0)) is not int
                            or event.get("plus_units", 0) not in (0, event["units"])
                            or event["trial_units"] + event.get("plus_units", 0) > event["units"]
                            or ("reservation_session" in event and (not isinstance(event["reservation_session"], str)
                                or not re.fullmatch(r"[0-9a-f]{32}", event["reservation_session"])))
                            or event.get("outcome") not in {"running", "complete", "no_reply", "error", "cancelled"}):
                        raise ValueError("群助手计费事件格式错误")
        store.setdefault("plus_question_limit", None)
        return store


# 修改重置窗口会换策略标识并清空设备窗口；单纯修改额度不重置已用次数。
def save_plus_policy(limit, reset_seconds=0, reset_anchor=None, *, plus_question_limit=...):
    if type(limit) is not int or not 0 <= limit <= 1_000_000_000:
        raise ValueError("普通用户体验次数请填写 0 到 1000000000 的整数")
    if (plus_question_limit is not ... and plus_question_limit is not None
            and (type(plus_question_limit) is not int or not 0 <= plus_question_limit <= 1_000_000_000)):
        raise ValueError("Plus总次数请填写0到1000000000的整数；未配置不开放Plus额度")
    if type(reset_seconds) is not int or not 0 <= reset_seconds <= 366 * 86400:
        raise ValueError("重置间隔应为 0 到 366 天；0 表示不自动重置")
    if not reset_seconds:
        if reset_anchor is not None:
            raise ValueError("不自动重置时无需填写首次重置时间")
    elif (type(reset_anchor) not in (int, float) or not math.isfinite(reset_anchor) or reset_anchor <= 0):
        raise ValueError("请填写有效的首次重置时间")
    with DB_LOCK:
        store = load_plus_store()
        changed_window = store["reset_seconds"] != reset_seconds or store["reset_anchor"] != reset_anchor
        store.update(free_question_limit=limit, reset_seconds=reset_seconds, reset_anchor=reset_anchor)
        if plus_question_limit is not ...:
            store["plus_question_limit"] = plus_question_limit
        if changed_window:
            store["policy_id"] = uuid.uuid4().hex
            for account in store["users"].values():
                account["usage"] = {}
                account["plus_usage"] = {}
        save_db(PLUS_DB, store)
        return store


# 有效会员续期从较晚的当前时间或原到期时间累加，避免损失剩余时长。
def set_user_plus(phone, enabled, duration_seconds=None):
    if type(enabled) is not bool:
        raise ValueError("Plus 权限必须为开启或关闭")
    if enabled and (type(duration_seconds) is not int or duration_seconds <= 0):
        raise ValueError("开通或续期Plus时必须填写正整数时长")
    with DB_LOCK:
        if phone not in load_db(USER_DB):
            raise ValueError("该账号不存在，请刷新用户列表")
        store = load_plus_store()
        account = dict(store["users"].get(phone) or {})
        now = time.time()
        if enabled:
            previous = account.get("expires_at", 0)
            start = max(now, previous) if account.get("enabled") else now
            try:
                expires_at = start + duration_seconds
                datetime.fromtimestamp(expires_at)
            except (OverflowError, OSError, ValueError) as exc:
                raise ValueError("开通时长过大，请填写较短时长") from exc
            account["expires_at"] = expires_at
        account.update(enabled=enabled, changed_at=now)
        store["users"][phone] = account
        save_db(PLUS_DB, store)


# 在同一快照内汇总设备用量和群助手费用，适合列表批量展示。
def plus_status_from_store(phone, store, device_id="", now=None):
    """Project an already-validated snapshot without rereading whole DBs per row."""
    account = store["users"].get(phone, {})
    now = time.time() if now is None else now
    status = {"schema": 1, "phone": phone, "enabled": account.get("enabled", False),
            "free_question_limit": store["free_question_limit"], "policy_id": store["policy_id"],
            "plus_question_limit": store.get("plus_question_limit"), "plus_used": 0, "plus_device_used": 0,
            "reset_seconds": store["reset_seconds"], "reset_anchor": store["reset_anchor"],
            "server_time": now, "used": 0, "device_used": 0}
    if "expires_at" in account:
        status["expires_at"] = account["expires_at"]
    status["enabled"] = ai_runtime.is_plus_active(status, now)
    window, _ = ai_runtime.quota_window(status, now)
    devices = account.get("usage", {}).get(window, {})
    plus_devices = account.get("plus_usage", {}).get(window, {})
    group = account.get("group_usage", {}).get(window, {})
    status.update(used=sum(devices.values()) + group.get("trial_units", 0), device_used=devices.get(device_id, 0),
                  plus_used=sum(plus_devices.values()) + group.get("plus_units", 0),
                  plus_device_used=plus_devices.get(device_id, 0))
    return ai_runtime.validate_plus_status(status)


# 先确认账号仍存在，再读取并投影服务端额度状态。
def plus_status_for(phone, device_id=""):
    with DB_LOCK:
        if phone not in load_db(USER_DB):
            raise ValueError("账号不存在")
        return plus_status_from_store(phone, load_plus_store(), device_id)


# 客户端累计计数按最大值合并，重传不会增加次数；只接受当前策略窗口。
def merge_plus_usage(phone, report):
    if (not isinstance(report, dict) or not isinstance(report.get("device_id"), str)
            or not re.fullmatch(r"[0-9a-f]{32}", report["device_id"])
            or not isinstance(report.get("window_id"), str) or len(report["window_id"]) > 120
            or type(report.get("used")) is not int or not 0 <= report["used"] <= 1_000_000_000):
        raise ValueError("本地提问次数上报格式无效")
    if type(report.get("plus_used", 0)) is not int or not 0 <= report.get("plus_used", 0) <= 1_000_000_000:
        raise ValueError("本地Plus提问次数上报格式无效")
    with DB_LOCK:
        if phone not in load_db(USER_DB):
            raise ValueError("账号不存在")
        store = load_plus_store()
        status = plus_status_from_store(phone, store, report["device_id"])
        # 手机重传的是某台设备在一个周期内的累计值。旧周期只回传现状，同周期分别取普通与 Plus
        # 计数的较大值，网络重试和乱序上报才不会让额度多扣或倒退。群助手另走服务端事件结算。
        window, _ = ai_runtime.quota_window(status, status["server_time"])
        if report["window_id"] != window:
            return status
        account = dict(store["users"].get(phone) or {"enabled": False})
        changed = False
        for key, field in (("usage", "used"), ("plus_usage", "plus_used")):
            previous = dict(account.get(key, {}).get(window, {}))
            if report["device_id"] not in previous and len(previous) >= 256 and report.get(field, 0):
                raise ValueError("此账号的设备记录过多，请联系管理员")
            if report.get(field, 0) > previous.get(report["device_id"], 0):
                previous[report["device_id"]] = report[field]
                account[key] = {window: previous}
                changed = True
        if changed:
            store["users"][phone] = account
            save_db(PLUS_DB, store)
        return plus_status_from_store(phone, store, report["device_id"])


# 价格和收款图片可用性一起展示，文件存在并不代表任何支付已经完成。
def current_plus_offer():
    with DB_LOCK:
        price = (load_plus_store().get("offer") or {}).get("price")
        return {"price": price, "payment_available": price is not None and os.path.isfile(PLUS_PAYMENT_CODE)}


# 只更新报价字段，保留会员、额度和历史使用记录。
def save_plus_offer_price(value):
    price = normalize_plus_offer_price(value)
    with DB_LOCK:
        store = load_plus_store()
        offer = dict(store.get("offer") or {})
        offer["price"] = price
        store["offer"] = offer
        save_db(PLUS_DB, store)
    return price


# 先验证格式与像素上限，再完整解码，阻止截断图片进入收款码发布。
def validate_plus_payment_code(raw):
    if not isinstance(raw, bytes) or not raw or len(raw) > PLUS_PAYMENT_MAX_BYTES:
        raise ValueError("收款码图片不能为空，且不能超过2MiB")
    try:
        with Image.open(io.BytesIO(raw)) as image:
            mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}.get(image.format)
            width, height = image.size
            if (mime is None or width <= 0 or height <= 0 or max(width, height) > 8192
                    or width * height > PLUS_PAYMENT_MAX_PIXELS or getattr(image, "is_animated", False)):
                raise ValueError("图片格式或尺寸不受支持")
            image.verify()
        # JPEG verify() alone does not decode pixels or reject all truncated files.
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
    except Exception as exc:
        raise ValueError("请选择完整的PNG、JPEG或WebP静态图片，最多1600万像素、单边不超过8192像素") from exc
    return mime


# 验证成功后在同目录原子替换收款码，失败时原图片继续可用。
def save_plus_payment_code(raw):
    mime = validate_plus_payment_code(raw)
    with DB_LOCK:
        directory = os.path.dirname(os.path.abspath(PLUS_PAYMENT_CODE))
        os.makedirs(directory, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix="plus_payment_code.", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, PLUS_PAYMENT_CODE)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)
    return mime


# 只删除收款图片；缺失视为已删除，报价和会员记录不受影响。
def delete_plus_payment_code():
    with DB_LOCK:
        try:
            os.remove(PLUS_PAYMENT_CODE)
        except FileNotFoundError:
            pass


# AI 草稿和已发布快照分别保存；读取失败不能自动覆盖管理员配置。
def load_ai_service_store():
    """Strict reads preserve damaged configuration instead of replacing it."""
    with DB_LOCK:
        if not os.path.exists(AI_SERVICES_DB):
            return {"schema": 1, "profiles": [], "published": None}
        with open(AI_SERVICES_DB, "r", encoding="utf-8") as stream:
            store = json.load(stream)
        if (not isinstance(store, dict) or type(store.get("schema")) is not int
                or store["schema"] != 1 or not isinstance(store.get("profiles"), list)
                or len(store["profiles"]) > 32):
            raise ValueError("AI 服务配置格式无效，请恢复配置文件")
        profiles = [ai_runtime.validate_profile(item) for item in store["profiles"]]
        if len({item["id"] for item in profiles}) != len(profiles):
            raise ValueError("AI 服务配置标识重复")
        published = store.get("published")
        if published is not None:
            published = ai_runtime.validate_release(published)
        return {"schema": 1, "profiles": profiles, "published": published}


# 编辑只更新草稿列表；发布动作才会切换客户端看到的配置。
def save_ai_service_profile(profile):
    normalized = ai_runtime.profile_for_publication(profile)
    with DB_LOCK:
        store = load_ai_service_store()
        previous = next((item for item in store["profiles"] if item["id"] == normalized["id"]), None)
        if previous is None and len(store["profiles"]) >= 32:
            raise ValueError("最多保存 32 个 AI 服务，请先删除不用的服务")
        store["profiles"] = [normalized if item["id"] == normalized["id"] else item for item in store["profiles"]]
        if previous is None:
            store["profiles"].append(normalized)
        save_db(AI_SERVICES_DB, store)
    return normalized


# 保留单模型发布兼容路径，发布前检查 Plus 体验额度是否已配置。
def publish_ai_service(profile_id):
    with DB_LOCK:
        store = load_ai_service_store()
        profile = next((item for item in store["profiles"] if item["id"] == profile_id), None)
        if profile is None:
            raise ValueError("请先保存要启用的 AI 服务")
        profile = ai_runtime.profile_for_publication(profile)
        if profile.get("plus_only") and load_plus_store()["free_question_limit"] is None:
            raise ValueError("请先在 Plus开通状况 中设置普通用户体验次数")
        if (store["published"] and store["published"]["schema"] == 1
                and store["published"]["profile"] == profile):
            return store["published"]
        release = ai_runtime.validate_release({"schema": 1, "revision": uuid.uuid4().hex,
                                              "profile": dict(profile)})
        store["published"] = release
        save_db(AI_SERVICES_DB, store)
        return release


# 一次发布有序模型列表和默认模型；整份快照原子替换，避免混合新旧模型。
def publish_ai_services(profile_ids, default_id=None):
    """Publish one atomic, ordered catalog; editing drafts never alters it."""
    if (not isinstance(profile_ids, list) or len(profile_ids) > 32
            or any(not isinstance(identifier, str) for identifier in profile_ids)
            or len(set(profile_ids)) != len(profile_ids)):
        raise ValueError("请选择有效且不重复的 AI 服务")
    with DB_LOCK:
        store = load_ai_service_store()
        available = {profile["id"]: profile for profile in store["profiles"]}
        if any(identifier not in available for identifier in profile_ids):
            raise ValueError("选中的 AI 服务已不存在，请刷新后重新选择")
        profiles = [ai_runtime.profile_for_publication(available[identifier]) for identifier in profile_ids]
        if any(profile.get("plus_only") for profile in profiles) and load_plus_store()["free_question_limit"] is None:
            raise ValueError("请先在 Plus开通状况 中设置普通用户体验次数")
        # 同一个后台页面里有三种标识。profile.id 标记管理员保存的配置，profile.model 交给供应商，
        # default_id 则引用已发布配置的 id。改显示名称不应顺带修改请求模型或用户选择。
        previous = store["published"]
        previous_default = (previous.get("default_id", "") if previous and previous["schema"] == 2
                            else previous["profile"]["id"] if previous else "")
        if default_id is None:
            default_id = previous_default if previous_default in profile_ids else (profile_ids[0] if profile_ids else "")
        release = ai_runtime.validate_release({"schema": 2, "revision": uuid.uuid4().hex,
                                              "profiles": profiles, "default_id": default_id})
        if (previous and previous["schema"] == 2 and previous["profiles"] == release["profiles"]
                and previous["default_id"] == release["default_id"]):
            return previous
        store["published"] = release
        save_db(AI_SERVICES_DB, store)
        return release


# 删除已发布模型时同步修正默认模型，防止目录引用不存在的条目。
def delete_ai_service(profile_id):
    with DB_LOCK:
        store = load_ai_service_store()
        published = store["published"]
        if published:
            profiles = ai_runtime.release_profiles(published)
            remaining = [profile for profile in profiles if profile["id"] != profile_id]
            if len(remaining) != len(profiles):
                current_default = ai_runtime.select_profile(published)
                default_id = (current_default["id"] if current_default and current_default["id"] != profile_id
                              else remaining[0]["id"] if remaining else "")
                store["published"] = ai_runtime.validate_release({"schema": 2, "revision": uuid.uuid4().hex,
                                                                  "profiles": remaining, "default_id": default_id})
        store["profiles"] = [item for item in store["profiles"] if item["id"] != profile_id]
        save_db(AI_SERVICES_DB, store)


# 读取已发布默认模型，不把未发布的编辑草稿当作线上配置。
def get_published_ai_profile():
    published = load_ai_service_store()["published"]
    return ai_runtime.select_profile(published)


# 取发布快照后构造供应商请求；群助手可固定同一快照贯穿预留和推理阶段。
def run_configured_ai_chat(system_prompt, messages, search_query, legacy_client=None,
                           *, published_snapshot=None, use_snapshot=False, structured_response=False):
    published = published_snapshot if use_snapshot else load_ai_service_store()["published"]
    profile = ai_runtime.select_profile(published)
    # 要区分“从未配置”与“管理员已明确取消所有模型”。只有前者使用旧版客户端。
    # 已发布的空目录同样代表管理员的选择，不能在停用后悄悄切回历史供应商。
    if profile is None:
        if published is not None:
            raise AIServiceUnavailable("暂未开放 AI 模型，请联系管理员")
        client = legacy_client if legacy_client is not None else create_zhipu_client()
        return run_zhipu_chat(client, system_prompt, messages, search_query), AI_MODEL
    payload = {"model": profile["model"], "messages": [{"role": "system", "content": system_prompt}] + messages,
               "stream": False}
    if structured_response:
        # The group stores visible replies, not protocol envelopes. Keep those
        # examples consistent with the current JSON decision prompt on the wire.
        payload["messages"] = [({**message, "content": json.dumps({"reply": message["content"],
            "end_session": False}, ensure_ascii=False)} if message.get("role") == "assistant" else message)
            for message in payload["messages"]]
        endpoint = urlparse(profile["base_url"])
        official_json = ((profile["provider"] == "deepseek" and endpoint.hostname == "api.deepseek.com")
            or (profile["provider"] == "zhipu" and endpoint.hostname == "open.bigmodel.cn"))
        if official_json and endpoint.port in (None, 443):
            payload["response_format"] = {"type": "json_object"}
    if profile["provider"] == "zhipu" and profile["web_search"]:
        payload.update(tools=web_search_tools(search_query), tool_choice="auto")
    result = ai_runtime.request_completion(profile, payload, user_agent="JimiTalkServer", timeout=90)
    try:
        answer = str(result["choices"][0]["message"]["content"] or "").strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise AIServiceUnavailable("AI 接口响应中没有回答内容") from exc
    if not answer:
        raise AIServiceUnavailable("AI 没有返回内容")
    return answer, str(result.get("model") or profile["model"])


# 位置游标切片有最大条数；撤回使用原位置墓碑，另附撤回列表通知已越过游标的客户端。
def incremental_message_payload(messages, data):
    try:
        after_index = int(data.get("after_index", 0))
        limit = int(data.get("limit", 100))
    except (TypeError, ValueError):
        raise ValueError("after_index 和 limit 必须是整数")
    if after_index < 0:
        raise ValueError("after_index 不能小于 0")
    if limit < 1:
        raise ValueError("limit 必须大于 0")
    limit = min(limit, 500)
    # 这里的游标是房间列表中的位置，与单条消息的 id 无关。例如返回 [20:30] 后，
    # 下一次传 after_index=30。撤回要保留原位置，否则删除靠前的元素会让其他设备漏掉新消息。
    total_count = len(messages)
    if bool(data.get("tail")):
        start_index = max(0, total_count - limit)
    else:
        start_index = min(after_index, total_count)
    next_index = min(start_index + limit, total_count)
    return {
        "status": "success",
        "messages": messages[start_index:next_index],
        # Recall changes an existing slot; send tombstones even when the
        # recipient's incremental cursor has already passed that message.
        "recalled_messages": [m for m in messages if m.get("type") == "recalled"],
        "after_index": start_index,
        "next_index": next_index,
        "total_count": total_count,
        "has_more": next_index < total_count
    }


# =====================================================================
# 【2. Flask 路由接口】
# =====================================================================
@app.route('/api/ping', methods=['GET'])
# 供连接探测使用，不依赖账号数据库或付费 AI 服务。
def ping():
    return jsonify({"status": "ok"})


@app.route('/api/ai_config', methods=['GET'])
# 按客户端兼容能力选择发布目录结构；plus 参数是能力声明，不是会员凭据。
def get_ai_config():
    try:
        published = load_ai_service_store()["published"]
        plus_capable = request.args.get("plus") == "1"
        # 先过滤当前客户端不支持的类别，再为单模型旧端挑默认值，最后比较 revision。
        # 派生目录带各自的版本后缀，保证同一设备升级后可以重新获取完整列表。
        if published and not plus_capable:
            profiles = ai_runtime.release_profiles(published)
            basic = [profile for profile in profiles if not profile.get("plus_only")]
            if len(basic) != len(profiles):
                if not basic:
                    published = None
                else:
                    default = ai_runtime.select_profile(published)
                    default_id = default["id"] if default and default in basic else basic[0]["id"]
                    published = {"schema": 2, "revision": published["revision"] + ":basic",
                                 "profiles": basic, "default_id": default_id}
        if published and published["schema"] == 2 and request.args.get("schema") != "2":
            default_profile = ai_runtime.select_profile(published)
            published = ({"schema": 1, "revision": published["revision"] + ":legacy",
                          "profile": default_profile} if default_profile else None)
        if published is None:
            response = jsonify(status="success", configured=False, updated=False)
        elif request.args.get("revision", "") == published["revision"]:
            response = jsonify(status="success", configured=True, updated=False, revision=published["revision"])
        else:
            response = jsonify(status="success", configured=True, updated=True, config=published)
        if plus_capable:
            phone = str(request.headers.get("X-Jimi-Account") or "").strip()
            status = plus_status_for(phone, request.args.get("device_id", "")) if phone in load_db(USER_DB) else None
            body = response.get_json()
            body["plus_status"] = status
            # Independent of the chat revision. Never publish a speech provider credential.
            body["speech"] = speech_services.public_config()
            response = jsonify(body)
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["Pragma"] = "no-cache"
        return response
    except (OSError, ValueError, TypeError):
        response = jsonify(status="error", msg="AI 服务配置暂时无法读取，继续使用本地配置")
        response.headers["Cache-Control"] = "no-store"
        return response, 503


@app.after_request
# 收款信息不允许中间缓存，避免用户继续看到被管理员撤换的旧图片。
def plus_payment_response_headers(response):
    if request.endpoint in {"get_plus_offer", "get_plus_payment_code"}:
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


@app.route('/api/plus_offer', methods=['GET'])
# 返回公开报价与收款图片状态，不在该接口开通会员。
def get_plus_offer():
    phone = str(request.headers.get("X-Jimi-Account") or "").strip()
    if not phone or phone not in load_db(USER_DB):
        return jsonify(status="error", code="LOGIN_REQUIRED", msg="请先登录后查看Plus订阅"), 403
    try:
        return jsonify(status="success", offer=current_plus_offer())
    except (OSError, ValueError, TypeError):
        return jsonify(status="error", code="PLUS_OFFER_UNAVAILABLE", msg="Plus订阅信息暂时无法读取，请稍后重试"), 503


@app.route('/api/plus_payment_code', methods=['GET'])
# 图片读取和报价检查在同一数据库锁内完成，响应仍需要客户端自行展示。
def get_plus_payment_code():
    phone = str(request.headers.get("X-Jimi-Account") or "").strip()
    if not phone or phone not in load_db(USER_DB):
        return jsonify(status="error", code="LOGIN_REQUIRED", msg="请先登录后查看Plus收款码"), 403
    try:
        with DB_LOCK:
            if (load_plus_store().get("offer") or {}).get("price") is None:
                return jsonify(status="error", code="PLUS_OFFER_UNAVAILABLE", msg="管理员尚未设置Plus订阅价格"), 409
            with open(PLUS_PAYMENT_CODE, "rb") as stream:
                raw = stream.read(PLUS_PAYMENT_MAX_BYTES + 1)
        mime = validate_plus_payment_code(raw)
        return jsonify(status="success", image_base64=base64.b64encode(raw).decode("ascii"), mime_type=mime)
    except FileNotFoundError:
        return jsonify(status="error", code="PLUS_PAYMENT_CODE_UNAVAILABLE", msg="管理员尚未配置收款码"), 404
    except (OSError, ValueError, TypeError):
        return jsonify(status="error", code="PLUS_PAYMENT_CODE_UNAVAILABLE", msg="收款码暂时无法读取，请稍后重试"), 503


@app.route('/api/plus_sync', methods=['POST'])
# 校验设备和窗口计数再合并；请求账号沿用既有普通接口的声明式信任边界。
def plus_sync():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(status="error", msg="同步请求格式无效"), 400
    phone = data.get("phone")
    if not isinstance(phone, str) or phone not in load_db(USER_DB):
        return jsonify(status="error", msg="账号不存在"), 404
    try:
        device_id = data.get("device_id") or ""
        if device_id and (not isinstance(device_id, str) or not re.fullmatch(r"[0-9a-f]{32}", device_id)):
            raise ValueError("设备编号无效")
        report = data.get("plus_usage")
        if report is not None:
            if isinstance(report, dict) and device_id and report.get("device_id") != device_id:
                raise ValueError("设备用量编号不一致")
            status = merge_plus_usage(phone, report)
        else:
            status = plus_status_for(phone, device_id)
        response = jsonify(status="success", plus_status=status)
        response.headers["Cache-Control"] = "no-store, private"
        return response
    except (ValueError, TypeError):
        return jsonify(status="error", msg="Plus 次数同步信息无效，请稍后重试"), 400
    except OSError:
        return jsonify(status="error", msg="Plus 次数暂时无法同步，请稍后重试"), 503


@app.after_request
# 登录或心跳成功后附加额度状态；额度读取失败不撤销已经成功的登录响应。
def attach_plus_status(response):
    if request.endpoint not in {"login", "heartbeat"} or response.status_code >= 400:
        return response
    data = request.get_json(silent=True)
    body = response.get_json(silent=True)
    if (not isinstance(data, dict) or data.get("plus_capable") is not True
            or not isinstance(body, dict) or body.get("status") != "success"):
        return response
    phone = body.get("phone") if request.endpoint == "login" else data.get("phone")
    try:
        if request.endpoint == "heartbeat" and data.get("plus_usage") is not None:
            body["plus_status"] = merge_plus_usage(phone, data["plus_usage"])
        else:
            body["plus_status"] = plus_status_for(phone, data.get("plus_device_id") or "")
    except (OSError, ValueError, TypeError):
        # A damaged quota file must not turn a successful login into a crash.
        # The client keeps its last complete cached entitlement and allowance.
        body["plus_error"] = "Plus 状态暂未同步，请稍后重试"
    response.set_data(json.dumps(body, ensure_ascii=False))
    response.headers["Cache-Control"] = "no-store, private"
    return response


@app.route('/api/heartbeat', methods=['POST'])
# 轻量心跳更新在线时间，封禁和协议状态随响应返回供客户端展示。
def heartbeat():
    data = request.get_json(silent=True)
    phone = str(data.get("phone") or "").strip() if isinstance(data, dict) else ""
    with DB_LOCK:
        if not phone or phone not in load_db(USER_DB):
            return jsonify({"status": "error", "msg": "账号不存在"}), 404
        mark_active(phone)
    # 不读写聊天、好友或位置数据；聊天封禁也不影响登录用户的在线心跳。
    return jsonify({"status": "success", "online_timeout": ONLINE_TIMEOUT,
                    "account_ban": account_ban_status(phone), **policy_status(phone)})


@app.route('/api/mobile/capabilities', methods=['GET'])
# 能力声明用于旧客户端选择兼容路径，不等于当前账号获准使用所有功能。
def mobile_capabilities():
    return jsonify({
        "status": "success",
        "api_version": 1,
        "capabilities": {
            "incremental_messages": True,
            "background_messages": globals().get("background_message_inbox") is not None,
            "server_ai_search": True,
            "server_group_ai": True,
            "web_search": True
        },
        "get_msg": {
            "after_index": True,
            "tail": True,
            "limit": {"default": 100, "maximum": 500}
        },
        "ai": {
            "model": AI_MODEL,
            "search_endpoint": "/api/ai/search",
            "group_endpoint": "/api/group_ai_ask"
        },
        "group_ai_typing_text": "正在哈气中…"
    })


@app.route('/api/register', methods=['POST'])
# 注册写入用户、资料、头像、UID 和协议接受记录；多文件写入并非单一磁盘事务。
def register():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    phone, pwd, nickname = body.get("phone"), body.get("password"), body.get("nickname", "神秘用户")
    if (not isinstance(phone, str) or not phone.strip() or len(phone) > 160
            or not isinstance(nickname, str) or not nickname.strip()
            or not all(password_bytes(value) and "\0" not in value for value in (phone, pwd, nickname))):
        return jsonify(status="error", msg="请填写有效的账号、密码和昵称。"), 400
    with DB_LOCK:
        try:
            policy_store = load_policy_store()
        except (OSError, ValueError):
            return jsonify(status="error", code="ACCOUNT_STORE_UNAVAILABLE", msg="注册资料暂时无法读取，请稍后重试。"), 503
        published = policy_store.get("published")
        if not published:
            return jsonify({"status": "error", "code": "POLICY_REQUIRED", "msg": "管理员尚未发布协议，暂时无法注册"}), 403
        if body.get("policy_agreed") is not True or body.get("policy_version") != published["version"]:
            return jsonify({"status": "error", "code": "POLICY_REQUIRED", "msg": "请先阅读并同意最新用户协议与隐私政策"}), 403
        users, profiles, avatars = [load_db(path, False) for path in (USER_DB, PROFILE_DB, AVATAR_DB)]
        if not all(isinstance(store, dict) for store in (users, profiles, avatars)):
            return jsonify(status="error", code="ACCOUNT_STORE_UNAVAILABLE", msg="注册资料暂时无法读取，请稍后重试。"), 503
        if phone in users: return jsonify({"status": "error", "msg": "该手机号已被注册！"})
        try:
            accounts, uid_writes = plan_user_uids(users, profiles, new_account=phone)
        except (OSError, ValueError, TypeError, KeyError):
            return jsonify(status="error", code="ACCOUNT_STORE_UNAVAILABLE", msg="账号编号暂时无法读取，请稍后重试。"), 503
        users[phone] = pwd
        profiles[phone] = nickname
        avatars.setdefault(phone, "")
        policy_store["acceptances"][phone] = {"version": published["version"], "accepted_at": time.time()}
        # 账号主表放在最后写。前面的资料或 UID 操作若失败，不应提前开放一个资料不全的登录入口。
        # 增加与注册同步创建的文件时，考虑中途失败的残留状态和重试时对已有资料的处理。
        try:
            for path, data in [(PROFILE_DB, profiles), (AVATAR_DB, avatars), (POLICY_DB, policy_store),
                               *uid_writes, (USER_DB, users)]:
                save_db(path, data)
        except OSError:
            return jsonify(status="error", code="ACCOUNT_STORE_UNAVAILABLE", msg="注册尚未完成，请稍后重试。"), 503
    return jsonify({"status": "success", "msg": "注册成功，请登录！", "uid": accounts[phone]})


def password_bytes(value):
    if not isinstance(value, str):
        return b""
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError:
        return b""


def account_password_matches(users, phone, password):
    from hmac import compare_digest

    if not isinstance(phone, str) or not phone:
        return False
    supplied = password_bytes(password)
    stored = password_bytes(users.get(phone))
    return bool(stored and supplied and compare_digest(stored, supplied))


@app.route('/api/login', methods=['POST'])
# 普通登录只比较现有密码；反馈、申诉、密聊等窄作用域凭据由各自响应钩子附加。
def login():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    phone, pwd = body.get('phone'), body.get('password')
    with DB_LOCK:
        users = load_db(USER_DB, False)
        if not isinstance(users, dict):
            return jsonify(status="error", code="ACCOUNT_STORE_UNAVAILABLE", msg="账号数据暂时无法读取，请稍后重试。"), 503
        if account_password_matches(users, phone, pwd):
            mark_active(phone)
            profile = user_summary(phone)
            return jsonify({"status": "success", **profile, "account_ban": account_ban_status(phone), **policy_status(phone)})
    return jsonify({"status": "error", "msg": "手机号或密码错误！"})


@app.route('/api/change_nickname', methods=['POST'])
# 更新昵称需要读—改—写资料文件；这里仍沿用旧接口的声明账号作为目标。
def change_nickname():
    phone, new_nickname = request.json.get('phone'), request.json.get('new_nickname')
    mark_active(phone)
    profiles = load_db(PROFILE_DB)
    profiles[phone] = new_nickname
    save_db(PROFILE_DB, profiles)
    return jsonify({"status": "success"})


@app.route('/api/change_password', methods=['POST'])
# 同一把锁串行核对旧密码和更新账号表，后来的请求必须使用已生效的密码。
def change_password():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    phone, old_pwd, new_pwd = body.get('phone'), body.get('old_password'), body.get('new_password')
    with DB_LOCK:
        users = load_db(USER_DB, False)
        if not isinstance(users, dict):
            return jsonify(status="error", code="ACCOUNT_STORE_UNAVAILABLE", msg="账号数据暂时无法读取，请稍后重试。"), 503
        if account_password_matches(users, phone, old_pwd):
            if not password_bytes(new_pwd):
                return jsonify(status="error", msg="请输入有效的新密码。")
            users[phone] = new_pwd
            save_db(USER_DB, users)
            mark_active(phone)
            return jsonify({"status": "success"})
    return jsonify({"status": "error", "msg": "旧密码错误，拒绝修改！"})


def delete_account_data(phone, users):
    """Clean up a verified account while the caller holds DB_LOCK."""
    paths = (PROFILE_DB, AVATAR_DB, FRIEND_DB, GROUP_DB, CHAT_DB, READ_DB)
    stores = [load_db(path, False) for path in paths]
    profiles, avatars, friends, groups, chats, read_states = stores
    if (not all(isinstance(data, dict) for data in stores)
            or not all(isinstance(peers, list) for peers in friends.values())
            or not all(isinstance(group, dict) and isinstance(group.get("members", []), list) for group in groups.values())
            or not all(isinstance(states, dict) for states in read_states.values())):
        raise ValueError("Invalid account-related store")

    changed = set()
    for path, data in ((PROFILE_DB, profiles), (AVATAR_DB, avatars), (FRIEND_DB, friends), (READ_DB, read_states)):
        if phone in data:
            del data[phone]
            changed.add(path)
    for peer, peers in friends.items():
        if phone in peers:
            friends[peer] = [member for member in peers if member != phone]
            changed.add(FRIEND_DB)
    removed_rooms = set()
    for group_id, group in list(groups.items()):
        members = group.get("members", [])
        if group.get("owner") != phone and phone not in members:
            continue
        changed.add(GROUP_DB)
        group["members"] = [member for member in members if member != phone]
        if group.get("owner") == phone or not group["members"]:
            del groups[group_id]
            removed_rooms.add("group:" + group_id)
    for room in removed_rooms.intersection(chats):
        del chats[room]
        changed.add(CHAT_DB)
    for states in read_states.values():
        for room in removed_rooms.intersection(states):
            del states[room]
            changed.add(READ_DB)

    # Keep group IDs until their chat/read records have been processed,
    # so retry after a failed write can still find every room to remove.
    for path, data in ((CHAT_DB, chats), (READ_DB, read_states), (GROUP_DB, groups),
                       (PROFILE_DB, profiles), (AVATAR_DB, avatars), (FRIEND_DB, friends)):
        if path in changed:
            save_db(path, data)
    # 画像按 UID 归属，注销时先从登记表取本次注册的编号清理，再删除账号本身。
    # 这里只处理显式列出的数据，新增独立业务库时要单独设计注销、保留与重注册的规则。
    if portrait_store.path.is_file():
        uid_registry = load_db(UID_DB, False)
        if not isinstance(uid_registry, dict) or not isinstance(uid_registry.get("accounts"), dict):
            raise ValueError("Invalid account UID registry")
        portrait_store.purge(uid_registry["accounts"].get(phone))
    del users[phone]
    save_db(USER_DB, users)


@app.route('/api/delete_account', methods=['POST'])
# 先确认本人，再读取全部相关记录。账号凭据最后移除，写入中断后仍可验证并重试。
def delete_account():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    phone, password = body.get("phone"), body.get("password")
    if not password_bytes(password):
        return jsonify(status="error", code="ACCOUNT_PASSWORD_REQUIRED",
                       msg="注销账号需要输入当前密码。旧版客户端请更新后重试。"), 403
    with DB_LOCK:
        users = load_db(USER_DB, False)
        if not isinstance(users, dict):
            return jsonify(status="error", code="ACCOUNT_STORE_UNAVAILABLE", msg="账号数据暂时无法读取，请稍后重试。"), 503
        if not account_password_matches(users, phone, password):
            return jsonify(status="error", code="ACCOUNT_PASSWORD_REQUIRED", msg="账号或密码错误，无法注销。"), 403

        try:
            delete_account_data(phone, users)
        except ValueError:
            return jsonify(status="error", code="ACCOUNT_STORE_UNAVAILABLE", msg="账号关联数据暂时无法读取，请稍后重试。"), 503
        except (OSError, sqlite3.Error):
            return jsonify(status="error", code="ACCOUNT_STORE_UNAVAILABLE", msg="注销尚未完成，请稍后重试。"), 503
        return jsonify({"status": "success", "msg": "账号已彻底注销"})


@app.route('/api/add_friend', methods=['POST'])
# 同一方向待处理好友申请幂等复用，已经是好友时直接返回成功。
def add_friend():
    data = request.json or {}
    my_phone, friend_phone = str(data.get('my_phone') or '').strip(), str(data.get('friend_phone') or '').strip()
    mark_active(my_phone)
    users = load_db(USER_DB)
    if my_phone not in users: return jsonify({"status": "error", "msg": "申请账号不存在"}), 403
    if friend_phone not in users: return jsonify({"status": "error", "msg": "该手机号未注册！"})
    if my_phone == friend_phone: return jsonify({"status": "error", "msg": "不能添加自己！"})
    with DB_LOCK:
        friends = load_db(FRIEND_DB)
        if friend_phone in friends.get(my_phone, []):
            return jsonify({"status": "success", "msg": "你们已经是好友"})
        requests = load_db(FRIEND_REQUEST_DB)
        if any(r.get('sender') == my_phone and r.get('recipient') == friend_phone and r.get('state') == 'pending' for r in requests.values()):
            return jsonify({"status": "success", "msg": "申请已发送，请等待对方处理"})
        request_id = uuid.uuid4().hex
        requests[request_id] = {"sender": my_phone, "recipient": friend_phone, "state": "pending", "created_at": time.time()}
        save_db(FRIEND_REQUEST_DB, requests)
    return jsonify({"status": "success", "msg": "好友申请已发送，等待对方同意"})


@app.route('/api/respond_friend_request', methods=['POST'])
# 接受时先补齐双向好友关系，再完成申请状态；重复处理返回既有结果。
def respond_friend_request():
    data = request.json or {}
    phone = str(data.get('phone') or '')
    decision = data.get('decision')
    if decision not in ('accept', 'reject'):
        return jsonify({"status": "error", "msg": "无效操作"}), 400
    with DB_LOCK:
        requests = load_db(FRIEND_REQUEST_DB)
        record = requests.get(str(data.get('request_id') or ''))
        users = load_db(USER_DB)
        if not record or record.get('recipient') != phone or phone not in users:
            return jsonify({"status": "error", "msg": "无权处理此申请"}), 403
        sender = record['sender']
        if record.get('state') != 'pending':
            return jsonify({"status": "success", "msg": "该申请已处理", "state": record.get('state'),
                            "friend": user_summary(sender) if record.get('state') == 'accepted' and sender in users else None})
        if decision == 'accept':
            if sender not in users:
                return jsonify({"status": "error", "msg": "申请账号已注销，请拒绝该申请"}), 400
            friends = load_db(FRIEND_DB)
            for owner, other in ((phone, sender), (sender, phone)):
                if other not in friends.setdefault(owner, []):
                    friends[owner].append(other)
            save_db(FRIEND_DB, friends)
        record.update(state='accepted' if decision == 'accept' else 'rejected', handled_at=time.time())
        if decision == 'accept':
            for other in requests.values():
                if other.get('state') == 'pending' and other.get('sender') == phone and other.get('recipient') == sender:
                    other.update(state='accepted', handled_at=time.time())
        save_db(FRIEND_REQUEST_DB, requests)
        summary = user_summary(sender) if record['state'] == 'accepted' else None
    return jsonify({"status": "success", "msg": "已同意好友申请" if decision == 'accept' else "已拒绝好友申请",
                    "state": record['state'], "friend": summary})


@app.route('/api/delete_friend', methods=['POST'])
# 删除双向好友关系，历史聊天记录保留；后台收信会重新检查当前好友关系。
def delete_friend():
    my_phone, friend_phone = request.json.get('my_phone'), request.json.get('friend_phone')
    mark_active(my_phone)
    friends = load_db(FRIEND_DB)
    if my_phone in friends and friend_phone in friends[my_phone]: friends[my_phone].remove(friend_phone)
    if friend_phone in friends and my_phone in friends[friend_phone]: friends[friend_phone].remove(my_phone)
    save_db(FRIEND_DB, friends)
    return jsonify({"status": "success"})


@app.route('/api/get_friends', methods=['POST'])
# 聚合好友、群、未读数和待处理申请；入群审核权限依照当前群主。
def get_friends():
    my_phone = request.json.get('phone')
    mark_active(my_phone)
    # 列表是高频轮询入口。需要为每位好友或群成员增加展示字段时，优先在循环外读一次目录，
    # 向 user_summary 和 group_summary 传本次数据。不要把跨账号的可变缓存留在模块全局。
    friends, profiles = load_db(FRIEND_DB), load_db(PROFILE_DB)
    avatars, uids = load_db(AVATAR_DB), load_db(UID_DB).get("accounts", {})
    chats, read_states = load_db(CHAT_DB), load_db(READ_DB)
    result = []
    for phone in friends.get(my_phone, []):
        item = user_summary(phone, profiles, avatars, uids)
        item["unread_count"] = conversation_unread_count(my_phone, phone, chats, read_states)
        result.append(item)
    with DB_LOCK:
        pending = [{"id": rid, "created_at": r.get('created_at'),
                    **user_summary(r['sender'], profiles, avatars, uids)}
                   for rid, r in load_db(FRIEND_REQUEST_DB).items()
                   if r.get('recipient') == my_phone and r.get('state') == 'pending']
        # 权限依照当前群主，不依照申请创建时保存的群主快照。
        current_groups = load_db(GROUP_DB)
        users = None
        numbers = ensure_group_numbers(current_groups)["groups"]
        group_pending = []
        for rid, record in load_group_requests().items():
            group_id = record.get("group_id")
            group = current_groups.get(group_id)
            sender = record.get("sender")
            if (record.get("state") != "pending" or not group or group.get("owner") != my_phone
                    or sender in group.get("members", [])):
                continue
            # 只有本群主确实有待审申请，才需校验申请人账号是否仍然存在。
            if users is None:
                users = load_db(USER_DB)
            if sender not in users:
                continue
            group_pending.append({"id": rid, "kind": "group", "created_at": record.get("created_at"),
                                  "group_id": group_id, "group_number": numbers[group_id],
                                  "group_name": str(group.get("name") or "群聊"),
                                  **user_summary(sender, profiles, avatars, uids)})
    # 入群申请和列表取同一份群号与群主快照。成员投影不持有全局写锁。
    group_result = [group_summary(gid, g, profiles, avatars, my_phone, chats, read_states,
                                  uids=uids, numbers=numbers)
                    for gid, g in current_groups.items() if my_phone in g.get("members", [])]
    return jsonify({"status": "success", "friends": result, "groups": group_result,
                    "friend_requests": pending, "group_requests": group_pending})


@app.route('/api/search_group', methods=['POST'])
# 数字群号只用于查找公开群概况，加入仍需单独申请并经群主处理。
def search_group():
    data = request.get_json(silent=True) or {}
    phone, number = str(data.get("phone") or "").strip(), normalize_group_number(data.get("group_number"))
    if not number:
        return jsonify({"status": "error", "msg": "请输入数字群号"}), 400
    with DB_LOCK:
        if phone not in load_db(USER_DB):
            return jsonify({"status": "error", "msg": "请先登录"}), 403
        group_id, group = find_group_by_number(number)
        if not group:
            return jsonify({"status": "error", "msg": "未找到该群号"}), 404
        preview = group_preview(group_id, group, phone)
    mark_active(phone)
    return jsonify({"status": "success", "group": preview})


@app.route('/api/request_group_join', methods=['POST'])
# 已有成员直接返回；相同账号对同一群的待处理申请只保留一份。
def request_group_join():
    data = request.get_json(silent=True) or {}
    phone, number = str(data.get("phone") or "").strip(), normalize_group_number(data.get("group_number"))
    if not number:
        return jsonify({"status": "error", "msg": "请输入数字群号"}), 400
    with DB_LOCK:
        if phone not in load_db(USER_DB):
            return jsonify({"status": "error", "msg": "申请账号不存在"}), 403
        group_id, group = find_group_by_number(number)
        if not group:
            return jsonify({"status": "error", "msg": "该群聊已不存在"}), 404
        preview = group_preview(group_id, group, phone)
        if preview["is_member"]:
            return jsonify({"status": "success", "state": "member", "msg": "你已经在该群聊中", "group": preview})
        records = load_group_requests()
        if not any(record.get("sender") == phone and record.get("group_id") == group_id
                   and record.get("state") == "pending" for record in records.values()):
            records[uuid.uuid4().hex] = {"sender": phone, "group_id": group_id,
                                       "state": "pending", "created_at": time.time()}
            save_db(GROUP_REQUEST_DB, records)
    mark_active(phone)
    return jsonify({"status": "success", "state": "pending", "msg": "入群申请已发送，等待群主同意", "group": preview})


@app.route('/api/respond_group_request', methods=['POST'])
# 当前群主在锁内决定申请；成员先落盘，再提交状态以支持幂等重试。
def respond_group_request():
    data = request.get_json(silent=True) or {}
    phone, request_id = str(data.get("phone") or "").strip(), str(data.get("request_id") or "")
    decision = data.get("decision")
    if decision not in ("accept", "reject"):
        return jsonify({"status": "error", "msg": "无效操作"}), 400
    with DB_LOCK:
        records, users, groups = load_group_requests(), load_db(USER_DB), load_db(GROUP_DB)
        record = records.get(request_id)
        if not record or phone not in users:
            return jsonify({"status": "error", "msg": "无权处理此申请"}), 403
        group_id = record.get("group_id")
        group = groups.get(group_id)
        if not group:
            return jsonify({"status": "error", "msg": "该群聊已解散", "state": "cancelled"}), 404
        if group.get("owner") != phone:
            return jsonify({"status": "error", "msg": "只有当前群主可以处理入群申请"}), 403
        if record.get("state") != "pending":
            state = record.get("state")
            return jsonify({"status": "success", "state": state, "msg": "该申请已处理",
                            "group": group_summary(group_id, group) if state == "accepted" else None})
        sender = record.get("sender")
        if decision == "accept":
            if sender not in users:
                record.update(state="cancelled", handled_at=time.time(), handled_by=phone)
                save_db(GROUP_REQUEST_DB, records)
                return jsonify({"status": "error", "state": "cancelled", "msg": "申请账号已注销"}), 410
            members = group.setdefault("members", [])
            if sender not in members:
                members.append(sender)
                # 先保存成员，失败重试仍可幂等地完成申请状态，不会重复添加。
                save_db(GROUP_DB, groups)
        record.update(state="accepted" if decision == "accept" else "rejected",
                      handled_at=time.time(), handled_by=phone)
        save_db(GROUP_REQUEST_DB, records)
        summary = group_summary(group_id, group) if record["state"] == "accepted" else None
    mark_active(phone)
    return jsonify({"status": "success", "state": record["state"], "group": summary,
                    "msg": "已同意入群申请" if record["state"] == "accepted" else "已拒绝入群申请"})


@app.route('/api/profile', methods=['POST'])
# 查询目标账号的公开资料；目标 phone 不应被误认为访问者身份。
def get_profile():
    phone = request.json.get('phone')
    if phone not in load_db(USER_DB):
        return jsonify({"status": "error", "msg": "账号不存在"})
    return jsonify({"status": "success", **user_summary(phone), "public_ban": public_account_ban(phone)})


@app.route('/api/media/<path:filename>', methods=['GET'])
# 历史媒体路径公开读取；聊天图片与头像共享该路径，不能视作会话级访问控制。
def get_media(filename):
    return send_from_directory(MEDIA_DIR, filename)


@app.route('/api/set_avatar', methods=['POST'])
# 先保存图片再更新头像引用；当前实现未在此步骤回收旧图片。
def set_avatar():
    phone = request.form.get('phone', '').strip()
    if phone not in load_db(USER_DB):
        return jsonify({"status": "error", "msg": "账号不存在"})
    try:
        avatar_url = save_uploaded_image(request.files.get('image'), f"avatar-{phone}", 5 * 1024 * 1024)
    except ValueError as exc:
        return jsonify({"status": "error", "msg": str(exc)})
    avatars = load_db(AVATAR_DB)
    avatars[phone] = avatar_url
    save_db(AVATAR_DB, avatars)
    mark_active(phone)
    return jsonify({"status": "success", "avatar": avatar_url})


@app.route('/api/upload_chat_image', methods=['POST'])
# 图片先独立上传再由消息引用；上传成功不代表消息已经发送。
def upload_chat_image():
    sender = request.form.get('sender', '').strip()
    if sender not in load_db(USER_DB):
        return jsonify({"status": "error", "msg": "账号不存在"})
    try:
        media_url = save_uploaded_image(request.files.get('image'), f"chat-{sender}-{uuid.uuid4().hex[:8]}")
    except ValueError as exc:
        return jsonify({"status": "error", "msg": str(exc)})
    mark_active(sender)
    return jsonify({"status": "success", "media_url": media_url})


@app.route('/api/upload_chat_attachment', methods=['POST'])
# 检查目标会话并保存附件元数据；后续发送时再次绑定发送者和目标。
def upload_chat_attachment():
    sender = str(request.form.get('sender') or '').strip()
    receiver = str(request.form.get('receiver') or '').strip()
    target_type = request.form.get('target_type', 'friend')
    users = load_db(USER_DB)
    if sender not in users:
        return jsonify(status="error", msg="发送账号不存在"), 403
    if target_type == 'group':
        group = load_db(GROUP_DB).get(receiver)
        if not group or sender not in group.get('members', []):
            return jsonify(status="error", msg="你不在该群聊中"), 403
    elif target_type != 'friend' or receiver not in users:
        return jsonify(status="error", msg="接收账号不存在"), 400
    try:
        result = chat_media.save_attachment(CHAT_ATTACHMENT_DIR, request.files.get('file'),
            sender=sender, receiver=receiver, target_type=target_type,
            kind=request.form.get('kind'), duration=request.form.get('duration', '0'),
            voice=request.form.get('voice') == '1')
    except ValueError as exc:
        return jsonify(status="error", msg=str(exc)), 400
    mark_active(sender)
    return jsonify(status="success", **result)


@app.route('/api/chat_attachment/<token>', methods=['GET'])
# 按附件所属会话检查声明账号，固定响应 MIME 并禁止嗅探和页面脚本执行。
def get_chat_attachment(token):
    phone = str(request.headers.get('X-Jimi-Account') or request.args.get('phone') or '').strip()
    if phone not in load_db(USER_DB):
        return jsonify(status="error", msg="账号不存在"), 403
    try:
        path, record = chat_media.read_attachment(CHAT_ATTACHMENT_DIR, token)
    except ValueError as exc:
        return jsonify(status="error", msg=str(exc)), 404
    if record['target_type'] == 'group':
        group = load_db(GROUP_DB).get(record['receiver']) or {}
        allowed = phone in group.get('members', [])
    else:
        allowed = phone in {record['sender'], record['receiver']}
    if not allowed:
        return jsonify(status="error", msg="无权读取此会话附件"), 403
    metadata = record['attachment']
    response = send_file(path, mimetype=metadata['mime'],
        as_attachment=record['kind'] == 'file', download_name=metadata['name'], conditional=True)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
    response.headers['Cache-Control'] = 'private, no-store'
    return response


# 双方账号排序生成稳定私聊键；该编码依赖账号值不会产生下划线组合歧义。
def get_room_id(p1, p2): return f"{min(p1, p2)}_{max(p1, p2)}"


# 同时兼容结构化 mentions 与文字 @名称，词边界避免误识别名称前缀。
def group_ai_mentioned(message, name):
    return (JIMI_AI_ID in message.get("mentions", [])
            or re.search(r"@" + re.escape(name) + r"(?=$|\s|[，。！？,.!?：:])",
                         str(message.get("msg") or "")) is not None)


# 群助手每次检查成员、账号、封禁和协议状态；此函数本身不验证请求凭据。
def group_ai_actor_allowed(phone, group):
    return (phone in group.get("members", []) and phone in load_db(USER_DB)
            and not account_ban_status(phone) and not policy_status(phone).get("policy_required"))


# 聊天模式必须同时满足活动标记、空闲时限和连续静默轮数。
def group_ai_chat_live(group, now=None):
    if not group.get("ai_chat_active"):
        return False
    last = group.get("ai_chat_last_interaction", 0)
    now = time.time() if now is None else now
    return (type(last) in (int, float) and math.isfinite(last)
            and 0 <= now - last < 180 and group.get("ai_chat_silent_rounds", 0) < 3)


# 调用方持有数据库锁；自然退出写一条系统消息并关闭会话，不再推理。
def end_group_assistant_session(group_id, groups, chats):
    """Call under DB_LOCK. Natural exits notify once without another inference."""
    group = groups.get(group_id)
    if not group or not group.get("ai_chat_active"):
        return False
    name = group_assistant_name(group)
    group["ai_chat_active"] = False
    chats.setdefault(f"group:{group_id}", []).append({"id": uuid.uuid4().hex,
        "sender": "__system__", "sender_name": "系统", "type": "system",
        "msg": f"{name}先走啦，再次 @{name} 可以继续聊天", "mentions": [],
        "media_url": "", "share_data": None, "time": time.strftime("%H:%M:%S", time.localtime()),
        "created_at": int(time.time() * 1000)})
    save_db(GROUP_DB, groups)
    save_db(CHAT_DB, chats)
    return True


# 发送成功后发现 AI 无法受理时补系统提示，同一错误事件最多通知一次。
def notify_group_ai_failure(group_id, name, event_id, sources, chats, notice=None):
    """Explicit preflight failures remain visible after send_msg already succeeded."""
    room = chats.setdefault(f"group:{group_id}", [])
    if (any(item.get("ai_error_notified") == event_id for item in sources)
            or any(item.get("ai_error_event_id") == event_id for item in room)):
        return
    for source in sources:
        source["ai_error_notified"] = event_id
    room.append({"id": uuid.uuid4().hex, "sender": "__system__", "sender_name": "系统",
        "type": "system", "msg": notice or f"{name}暂时无法回答：AI服务未开放或群主体验次数不足，请联系群主",
        "ai_error_event_id": event_id, "mentions": [], "media_url": "", "share_data": None,
        "time": time.strftime("%H:%M:%S", time.localtime()), "created_at": int(time.time() * 1000)})
    save_db(CHAT_DB, chats)


# 先在锁内预留事件，阻止同一群主多个群并发超额；成功结束才计入用量。
def reserve_group_ai_usage(owner, event_id, explicit, profile):
    """Reserve atomically across every group owned by the same account."""
    with DB_LOCK:
        store = load_plus_store()
        account = dict(store["users"].get(owner) or {"enabled": False})
        windows = dict(account.get("group_usage", {}))
        for record in windows.values():
            if event_id in record["events"]:
                return False
        status = plus_status_from_store(owner, store)
        window, _ = ai_runtime.quota_window(status, status["server_time"])
        units = group_ai_runtime.EXPLICIT_QUESTION_COST if explicit else group_ai_runtime.AUTO_QUESTION_COST
        paid = units if status["enabled"] else 0
        trial = units if not paid and profile and profile.get("plus_only") else 0
        # Only completed inference is usage. Pending slots still prevent parallel
        # groups spending the same last allowance; a server restart abandons them.
        pending = [event for event in windows.get(window, {}).get("events", {}).values()
                   if event.get("outcome") == "running"
                   and event.get("reservation_session") == _GROUP_AI_RESERVATION_SESSION]
        if paid and (status["plus_question_limit"] is None
                     or status["plus_used"] + sum(event.get("plus_units", 0) for event in pending)
                     + paid > status["plus_question_limit"]):
            raise GroupAIQuotaUnavailable("群主Plus额度未配置或已不足")
        if trial and (status["free_question_limit"] is None
                      or status["used"] + sum(event["trial_units"] for event in pending)
                      + trial > status["free_question_limit"]):
            raise AIServiceUnavailable("群主的Plus模型体验次数不足，请联系群主")
        record = windows.setdefault(window, {"units": 0, "trial_units": 0, "plus_units": 0, "events": {}})
        record["events"][event_id] = {"units": units, "trial_units": trial, "plus_units": paid,
            "outcome": "running", "reservation_session": _GROUP_AI_RESERVATION_SESSION}
        while len(record["events"]) > 2048:
            oldest = next((key for key, event in record["events"].items()
                           if event.get("outcome") != "running"
                           or event.get("reservation_session") != _GROUP_AI_RESERVATION_SESSION), None)
            if oldest is None:
                raise AIServiceUnavailable("群助手正在处理较多请求，请稍后重试")
            del record["events"][oldest]
        windows = {key: value for key, value in list(windows.items())[-4:] if key != window} | {window: record}
        account["group_usage"] = windows
        store["users"][owner] = account
        save_db(PLUS_DB, store)
        return True


# 只结算当前进程预留且仍在运行的事件；完成回调可重复调用而不重复计费。
def finish_group_ai_usage(owner, event_id, outcome):
    if outcome not in {"complete", "no_reply", "error", "cancelled"}:
        raise ValueError("群助手结果无效")
    with DB_LOCK:
        store = load_plus_store()
        account = store["users"].get(owner, {})
        for record in account.get("group_usage", {}).values():
            event = record["events"].get(event_id)
            if event is not None:
                if event["outcome"] != "running":
                    return  # Completion/failure callbacks are idempotent.
                if "reservation_session" in event:
                    if event["reservation_session"] != _GROUP_AI_RESERVATION_SESSION:
                        return
                    # 聊天模式下模型判断无需插话也完成了一次推理，记为 no_reply。接口失败和任务取消
                    # 只更新事件状态。若想变更计费规则，还要核对预留阶段的单位数与并发上限。
                    if outcome in {"complete", "no_reply"}:
                        record["units"] += event["units"]
                        record["trial_units"] += event["trial_units"]
                        record["plus_units"] = record.get("plus_units", 0) + event.get("plus_units", 0)
                event["outcome"] = outcome
                save_db(PLUS_DB, store)
                return


# 复用已有事件结果，仍在推理的占位只返回 pending，不再调用供应商。
def group_ai_existing_result(messages, event_id):
    message = next((dict(item) for item in reversed(messages) if item.get("sender") == JIMI_AI_ID
                    and item.get("ai_event_id") == event_id), None)
    if message and message.get("type") == "text" and not message.get("ai_cancelled"):
        return {"status": "success", "message_id": message["id"],
                "answer": message["msg"], "message": message}, 200
    return {"status": "success", "group_ai_handled": True, "answer": "",
            "pending": bool(message and message.get("type") == "ai_typing")}, 200


# 同群串行：锁内验证并预留，锁外请求 AI，最后锁内复核成员、设置版本并结算。
# 外部推理期间群可能解散、撤回消息或关停助手，因此返回后不能直接追加原快照。
def run_group_assistant(group_id, message_ids, explicit=False, *, requester="", prompt="", nonce=""):
    """Reserve under the DB lock, infer outside it, bill only a valid completed result."""
    if not feature_flags.enabled("group_assistant"):
        return {"status": "error", "code": "FEATURE_DISABLED", "msg": "该功能已由管理员关闭"}, 403
    # Fixed lock stripes also serialize legacy synchronous calls without an unbounded lock registry.
    with DB_LOCK:
        lock = _GROUP_ASSISTANT_LOCKS.setdefault(hash(group_id) % 64, threading.RLock())
    # 同组任务等待的是这把分组锁。先释放 DB_LOCK 再等待，否则正在推理的任务可能
    # 永远拿不到它完成结算。不同群恰好分到同一把锁时也可能排队。
    with lock:
        room_id = f"group:{group_id}"
        message_ids = tuple(dict.fromkeys(message_ids))
        with DB_LOCK:
            groups, chats = load_db(GROUP_DB), load_db(CHAT_DB)
            group, room = groups.get(group_id), chats.get(room_id, [])
            if not group or group.get("ai_enabled", True) is False:
                return {"status": "error", "msg": "群助手已关闭或群聊已解散"}, 403
            owner, name = group.get("owner", ""), group_assistant_name(group)
            mode, revision = group.get("ai_mode", "single"), group.get("ai_revision", "")
            if not group_ai_actor_allowed(owner, group):
                return {"status": "error", "msg": "群主账号暂不能使用聊天功能"}, 403
            status = plus_status_for(owner)
            if mode == "chat" and not status["enabled"]:
                if group.get("ai_chat_active"):
                    group["ai_chat_active"] = False
                    group["ai_revision"] = uuid.uuid4().hex
                    save_db(GROUP_DB, groups)
                return {"status": "error", "code": "PLUS_REQUIRED", "msg": "该功能仅限plus用户"}, 403
            if not explicit and (mode != "chat" or not group_ai_chat_live(group)):
                end_group_assistant_session(group_id, groups, chats)
                return {"status": "error", "msg": "群助手尚未被唤醒"}, 409
            wanted = set(message_ids)
            positions = []
            if wanted:
                for index in range(len(room) - 1, -1, -1):
                    if room[index].get("id") in wanted:
                        positions.append(index)
                        if len(positions) == len(wanted):
                            break
            sources = [room[index] for index in sorted(positions)]
            if message_ids and (len(sources) != len(message_ids)
                    or any(item.get("sender") == JIMI_AI_ID or item.get("type") != "text"
                           or not group_ai_actor_allowed(item.get("sender"), group)
                           or item.get("ai_queued_revision", revision) != revision for item in sources)):
                return {"status": "error", "msg": "原消息已撤回或本次回答已取消"}, 409
            if not sources and not (explicit and requester and prompt and group_ai_actor_allowed(requester, group)):
                return {"status": "error", "msg": "没有可处理的群聊消息"}, 400
            if explicit and sources and (len(sources) != 1 or not group_ai_mentioned(sources[0], name)):
                return {"status": "error", "msg": "原消息没有提及群助手"}, 400
            previous = next((item.get("ai_event_id") for item in sources if item.get("ai_event_id")), None)
            if previous:
                return group_ai_existing_result(room, previous)
            if mode == "chat" and explicit:
                group.update(ai_chat_active=True, ai_chat_last_interaction=time.time(), ai_chat_silent_rounds=0)
                save_db(GROUP_DB, groups)
            cutoff = max(positions, default=len(room) - 1)
            context = group_ai_runtime.prepare_group_context(room, assistant_id=JIMI_AI_ID, end_index=cutoff + 1)
            if not sources:
                context.append({"role": "user", "content": prompt})
            question = str(sources[-1].get("msg") if sources else prompt)
            event_id = hashlib.sha256(json.dumps([group_id, explicit, sorted(message_ids),
                requester if not sources else "", nonce if not sources else ""], ensure_ascii=False).encode()).hexdigest()
            if not sources:
                # Older clients can ask without a visible source row; their prompt must
                # still pass the same server moderation before inference is reserved.
                try:
                    rejection = moderate_chat_message(requester, room_id, "ai_" + event_id,
                        {"id": event_id, "sender": requester, "type": "text", "msg": prompt})
                except (OSError, ValueError, TypeError, KeyError):
                    return {"status": "error", "code": "MODERATION_UNAVAILABLE",
                            "msg": "服务端暂时无法完成内容检查"}, 503
                if rejection:
                    return rejection, 403
            try:
                published = load_ai_service_store()["published"]
                profile = ai_runtime.select_profile(published)
                if published is not None and profile is None:
                    raise AIServiceUnavailable("暂未开放 AI 模型，请联系管理员")
                if not reserve_group_ai_usage(owner, event_id, explicit, profile):
                    return group_ai_existing_result(room, event_id)
            except GroupAIQuotaUnavailable:
                status = plus_status_for(owner)
                window, _ = ai_runtime.quota_window(status, status["server_time"])
                notice_id = hashlib.sha256(json.dumps([group_id, owner, window, "plus-quota",
                    status["plus_question_limit"]]).encode()).hexdigest()
                if mode == "chat" and group.get("ai_chat_active"):
                    group["ai_chat_active"] = False
                    group["ai_revision"] = uuid.uuid4().hex
                    save_db(GROUP_DB, groups)
                notify_group_ai_failure(group_id, name, notice_id, sources, chats,
                    notice=f"{name}已暂停：群主的Plus额度未配置或剩余次数不足，请联系群主")
                return {"status": "error", "code": "PLUS_QUOTA_EXHAUSTED",
                        "msg": "群主的Plus额度未配置或剩余次数不足"}, 403
            except (AIServiceUnavailable, OSError, ValueError, TypeError):
                if explicit and sources:
                    notify_group_ai_failure(group_id, name, event_id, sources, chats)
                return {"status": "error", "msg": "AI服务未开放或群主体验次数不足，请联系群主"}, 503
            for source in sources:
                source["ai_event_id"] = event_id
            placeholder = None
            if explicit:
                placeholder = {"id": uuid.uuid4().hex, "sender": JIMI_AI_ID, "sender_name": name,
                    "msg": "正在哈气中…", "type": "ai_typing", "media_url": "", "share_data": None,
                    "mentions": [], "time": time.strftime("%H:%M:%S", time.localtime()),
                    "created_at": int(time.time() * 1000), "ai_event_id": event_id}
                room.append(placeholder)
            chats[room_id] = room
            save_db(CHAT_DB, chats)
            signature = owner, name, mode, revision
        answer, failure_code, end_session = None, None, False
        try:
            system = group_jimi_system_prompt(name)
            if mode == "chat":
                system += "\n" + group_ai_runtime.conversation_system_prompt(name, automatic=not explicit)
            raw, _ = run_configured_ai_chat(system, context, question,
                published_snapshot=published, use_snapshot=True, structured_response=mode == "chat")
            if mode == "chat":
                answer, end_session = group_ai_runtime.parse_conversation_response(raw, explicit=explicit)
                if end_session:
                    answer = None
            else:
                answer = str(raw).strip()[:16000]
                if not answer:
                    raise AIServiceUnavailable("群助手没有返回回答内容")
        except Exception as exc:
            # Only a fixed diagnostic category reaches logs/messages; provider
            # exceptions can embed API keys, URLs and private response bodies.
            failure_code = (exc.code if isinstance(exc, ai_runtime.AIError) and exc.code in {
                "AI_HTTP_ERROR", "AI_TIMEOUT", "AI_CONNECTION_ERROR", "AI_REDIRECT_ERROR",
                "AI_CONFIG_ERROR", "AI_INVALID_RESPONSE"}
                else "AI_INVALID_RESPONSE" if isinstance(exc, (ValueError, AIServiceUnavailable))
                else "AI_TIMEOUT" if isinstance(exc, TimeoutError)
                else "AI_INTERNAL_ERROR")
            app.logger.warning("群助手调用未完成，错误类型：%s", failure_code)
        with DB_LOCK:
            groups, chats = load_db(GROUP_DB), load_db(CHAT_DB)
            current, room = groups.get(group_id), chats.get(room_id, [])
            valid = bool(feature_flags.enabled("group_assistant") and current and current.get("ai_enabled", True) is not False
                and signature == (current.get("owner", ""), group_assistant_name(current),
                                  current.get("ai_mode", "single"), current.get("ai_revision", "")))
            if valid:
                valid = group_ai_actor_allowed(owner, current)
                if mode == "chat":
                    valid = valid and group_ai_chat_live(current) and plus_status_for(owner)["enabled"]
                if sources:
                    latest = []
                    for index in range(len(room) - 1, -1, -1):
                        if room[index].get("id") in wanted:
                            latest.append(room[index])
                            if len(latest) == len(wanted):
                                break
                    valid = valid and len(latest) == len(message_ids) and all(
                        item.get("type") == "text" and item.get("ai_event_id") == event_id
                        and group_ai_actor_allowed(item.get("sender"), current) for item in latest)
                else:
                    valid = valid and group_ai_actor_allowed(requester, current)
            item = next((item for item in room if item.get("sender") == JIMI_AI_ID
                         and item.get("ai_event_id") == event_id), None)
            valid = valid and not (item and item.get("ai_cancelled"))
            if not valid:
                if item and item.get("type") == "ai_typing":
                    item.update(type="recalled", msg="本次回答已取消", ai_cancelled=True,
                                recalled_at=int(time.time() * 1000))
                    save_db(CHAT_DB, chats)
                finish_group_ai_usage(owner, event_id, "cancelled")
                return {"status": "error", "msg": "本次回答已取消"}, 409
            if failure_code:
                notices = {"AI_HTTP_ERROR": "AI接口拒绝了请求，请管理员检查当前群助手默认模型和接口配置",
                    "AI_TIMEOUT": "AI接口响应超时，请稍后重试",
                    "AI_CONNECTION_ERROR": "服务端暂时无法连接AI接口，请稍后重试",
                    "AI_REDIRECT_ERROR": "AI接口地址发生跳转，请管理员填写最终API地址",
                    "AI_CONFIG_ERROR": "AI服务配置无效，请联系管理员",
                    "AI_INVALID_RESPONSE": "AI没有返回可用的群聊回答，请稍后重试",
                    "AI_INTERNAL_ERROR": "群助手暂时无法回答，请联系管理员"}
                notice = notices[failure_code]
                if item:
                    item.update(type="text", msg=f"{name}：{notice}",
                        completed_at=int(time.time() * 1000), ai_failed=True, ai_error_code=failure_code)
                    save_db(CHAT_DB, chats)
                finish_group_ai_usage(owner, event_id, "error")
                return {"status": "error", "code": failure_code, "msg": notice}, 502
            if answer:
                if item is None:
                    item = {"id": uuid.uuid4().hex, "sender": JIMI_AI_ID, "sender_name": name,
                            "media_url": "", "share_data": None, "mentions": [],
                            "time": time.strftime("%H:%M:%S", time.localtime()),
                            "created_at": int(time.time() * 1000), "ai_event_id": event_id}
                    chats.setdefault(room_id, []).append(item)
                item.update(type="text", msg=answer, completed_at=int(time.time() * 1000))
                save_db(CHAT_DB, chats)
            elif item:
                item.update(type="recalled", msg="本次未接话", ai_cancelled=True,
                            recalled_at=int(time.time() * 1000))
                save_db(CHAT_DB, chats)
            if mode == "chat":
                if answer:
                    current.update(ai_chat_last_interaction=time.time(), ai_chat_silent_rounds=0)
                elif not explicit:
                    current["ai_chat_silent_rounds"] = int(current.get("ai_chat_silent_rounds", 0)) + 1
                if end_session or current.get("ai_chat_silent_rounds", 0) >= 3:
                    end_group_assistant_session(group_id, groups, chats)
                save_db(GROUP_DB, groups)
            finish_group_ai_usage(owner, event_id, "complete" if answer else "no_reply")
            return group_ai_existing_result(chats.get(room_id, []), event_id)


# 调度器回调吞并分类后的失败，不自动重试可能已触发付费请求的事件。
def process_group_assistant(group_id, message_ids, explicit):
    try:
        return run_group_assistant(group_id, message_ids, explicit)
    except Exception:
        # Keep the engine alive without logging provider responses or credentials.
        app.logger.error("群助手处理失败，未重试已保留的计费事件")


# 按需创建固定线程数的调度器；退出时丢弃待处理队列，不重复创建常驻线程。
def group_assistant_engine():
    global _GROUP_ASSISTANT_ENGINE
    with DB_LOCK:
        if _GROUP_ASSISTANT_ENGINE is None:
            _GROUP_ASSISTANT_ENGINE = group_ai_runtime.GroupAssistantEngine(process_group_assistant)
            atexit.register(_GROUP_ASSISTANT_ENGINE.close, wait=False)
        return _GROUP_ASSISTANT_ENGINE


# 只排队有效文本；保存助手设置版本，后续执行可识别已失效的排队请求。
def queue_group_assistant(group_id, message_id):
    if not feature_flags.enabled("group_assistant"):
        return False
    with DB_LOCK:
        groups, chats = load_db(GROUP_DB), load_db(CHAT_DB)
        group = groups.get(group_id)
        if not group or group.get("ai_enabled", True) is False:
            return False
        message = next((item for item in chats.get(f"group:{group_id}", []) if item.get("id") == message_id), None)
        if not message or message.get("sender") == JIMI_AI_ID or message.get("type") != "text":
            return False
        explicit = group_ai_mentioned(message, group_assistant_name(group))
        if group.get("ai_mode") == "chat":
            if not plus_status_for(group.get("owner", ""))["enabled"]:
                if group.get("ai_chat_active"):
                    group["ai_chat_active"] = False
                    group["ai_revision"] = uuid.uuid4().hex
                    save_db(GROUP_DB, groups)
                return False
            if explicit:
                group.update(ai_chat_active=True, ai_chat_last_interaction=time.time(), ai_chat_silent_rounds=0)
                save_db(GROUP_DB, groups)
            elif not group_ai_chat_live(group):
                end_group_assistant_session(group_id, groups, chats)
                return False
        elif not explicit:
            return False
        message["ai_queued_revision"] = group.get("ai_revision", "")
        save_db(CHAT_DB, chats)
    return group_assistant_engine().submit(group_id, message_id, explicit)


@app.route('/api/send_msg', methods=['POST'])
# 校验内容类型、目标和附件归属后，在锁内去重、审核并保存消息。
# 群助手排队发生在消息提交之后，排队失败不改变已发送消息的成功状态。
def send_msg():
    data = request.json or {}
    sender = str(data.get('sender') or '').strip()
    receiver = str(data.get('receiver') or data.get('target_id') or '').strip()
    target_type = data.get('target_type', 'friend')
    msg = str(data.get('msg', ''))
    content_type = data.get('content_type', 'text')
    client_message_id = str(data.get('client_message_id') or '')
    if client_message_id and not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', client_message_id):
        return jsonify({"status": "error", "msg": "消息编号无效"}), 400
    if sender not in load_db(USER_DB):
        return jsonify({"status": "error", "msg": "发送账号不存在"})
    if not receiver:
        return jsonify({"status": "error", "msg": "没有指定接收对象"})
    mark_active(sender)
    if target_type == 'group':
        group = load_db(GROUP_DB).get(receiver)
        if not group or sender not in group.get('members', []):
            return jsonify({"status": "error", "msg": "你不在该群聊中"})
        room_id = f"group:{receiver}"
        allowed_mentions = set(group.get('members', [])) | {JIMI_AI_ID}
    else:
        if receiver not in load_db(USER_DB):
            return jsonify({"status": "error", "msg": "接收账号不存在"})
        room_id = get_room_id(sender, receiver)
        allowed_mentions = set()
    if content_type not in ('text', 'image', 'share', 'file', 'audio', 'video'):
        return jsonify({"status": "error", "msg": "不支持的消息类型"})
    media_url = str(data.get('media_url', '')).strip()
    if content_type == 'image' and not media_url:
        return jsonify({"status": "error", "msg": "图片地址不能为空"})
    share_data = data.get('share_data')
    if content_type == 'share' and not isinstance(share_data, dict):
        return jsonify({"status": "error", "msg": "分享内容不能为空"})
    if content_type == 'share' and share_data.get("kind") in ("oxygen_post", "anime_subject"):
        try:
            if share_data["kind"] == "anime_subject":
                share_data = oxygen_feed.share_anime(sender, share_data, data.get("oxygen_token"))
            else:
                share_data = oxygen_feed.share_card(sender, share_data.get("post_id"), data.get("oxygen_token"))
        except OxygenError as exc:
            return jsonify(status="error", msg=str(exc), code=exc.code), exc.status
        if target_type not in ("friend", "group") or (
            target_type == "friend" and receiver not in load_db(FRIEND_DB).get(sender, [])):
            return jsonify(status="error", msg="请选择好友或已加入的群聊"), 403
    attachment = None
    if content_type in ('file', 'audio', 'video'):
        try:
            attachment = chat_media.validate_attachment(CHAT_ATTACHMENT_DIR, media_url,
                sender=sender, receiver=receiver, target_type=target_type, kind=content_type)
        except ValueError as exc:
            return jsonify(status="error", msg=str(exc)), 400
        if content_type == 'file':
            from flask import g
            from jimi_feature_flags import chat_upload_flags, effective_enabled
            # Recheck stored metadata; the client may be retrying an earlier upload.
            flags = getattr(g, "mobile_feature_flags", {})
            for key in chat_upload_flags("file", attachment["name"], attachment.get("source_mime")):
                if not effective_enabled(flags, key):
                    return jsonify(status="error", code="FEATURE_DISABLED", feature=key,
                                   msg="该功能已由管理员关闭"), 403
    raw_mentions = data.get('mentions', [])
    mentions = [str(phone).strip() for phone in raw_mentions] if isinstance(raw_mentions, list) else []
    mentions = list(dict.fromkeys(phone for phone in mentions if phone in allowed_mentions and phone != sender))
    message = {
        "id": uuid.uuid4().hex,
        "sender": sender,
        "client_message_id": client_message_id,
        "sender_name": user_summary(sender).get("nickname", sender),
        "msg": msg[:12000],
        "type": content_type,
        "media_url": media_url,
        "share_data": share_data if content_type == 'share' else None,
        "mentions": mentions,
        "time": time.strftime("%H:%M:%S", time.localtime()),
        "created_at": int(time.time() * 1000)
    }
    if attachment is not None:
        message['attachment'] = attachment
    with DB_LOCK:
        chats = load_db(CHAT_DB)
        if room_id not in chats:
            chats[room_id] = []
        # 重试复用客户端生成的 client_message_id。只在同一房间、同一发送者下查重，命中直接返回
        # 上次结果，避免重新审核、二次触发助手。无此字段的旧端不能依赖这条去重路径。
        if client_message_id:
            existing = next((m for m in chats[room_id] if m.get('sender') == sender
                             and m.get('client_message_id') == client_message_id), None)
            if existing:
                return jsonify({"status": "success", "message": existing,
                                "group_ai_handled": target_type == 'group',
                                "recipient_ban": public_account_ban(receiver) if target_type != 'group' else None})
        try:
            rejection = moderate_chat_message(sender, room_id, client_message_id, message)
        except (OSError, ValueError, TypeError, KeyError):
            app.logger.exception("消息审核失败，拒绝发布")
            return jsonify({"status": "error", "code": "MODERATION_UNAVAILABLE",
                            "msg": "服务端暂时无法完成内容检查，消息未发送，请稍后重试。"}), 503
        if rejection:
            return jsonify(rejection), 403
        chats[room_id].append(message)
        save_db(CHAT_DB, chats)
    if target_type == 'group':
        try:
            queue_group_assistant(receiver, message["id"])
        except Exception:
            app.logger.error("群消息已发送，但群助手暂时未能加入队列")
    return jsonify({"status": "success", "message": message, "group_ai_handled": target_type == 'group'})


@app.route('/api/recall_message', methods=['POST'])
# 原地写撤回墓碑以保持列表游标稳定；附件引用清空不等于删除磁盘文件。
def recall_message():
    data = request.json or {}
    phone = str(data.get('phone') or '').strip()
    target = str(data.get('target_id') or '').strip()
    target_type = str(data.get('target_type') or 'friend')
    message_id = str(data.get('message_id') or '').strip()
    if not phone or not target or not message_id or phone not in load_db(USER_DB):
        return jsonify({"status": "error", "msg": "消息信息不完整"}), 400
    with DB_LOCK:
        if target_type == 'group':
            group = load_db(GROUP_DB).get(target)
            if not group or phone not in group.get('members', []):
                return jsonify({"status": "error", "msg": "你不在该群聊中"}), 403
            room_id = f"group:{target}"
        elif target_type == 'friend':
            room_id = get_room_id(phone, target)
        else:
            return jsonify({"status": "error", "msg": "不支持的聊天类型"}), 400
        chats = load_db(CHAT_DB)
        message = next((m for m in chats.get(room_id, [])
                        if str(m.get('id') or '') == message_id), None)
        if not message or str(message.get('sender') or '') != phone:
            return jsonify({"status": "error", "msg": "只能撤回自己发送的消息"}), 403
        if message.get('type') != 'recalled':
            message.update(type='recalled', msg='撤回了一条消息', media_url='',
                           share_data=None, attachment=None, mentions=[], recalled_at=int(time.time() * 1000))
            save_db(CHAT_DB, chats)
    return jsonify({"status": "success", "message": message,
                    "recipient_ban": public_account_ban(target) if target_type != 'group' else None})


@app.route('/api/get_msg', methods=['POST'])
# 群聊复核当前成员；私聊按双方键直接读取，沿用既有声明账号的接口模型。
def get_msg():
    data = request.json or {}
    p1, p2 = data.get('p1'), data.get('p2') or data.get('target_id')
    target_type = data.get('target_type', 'friend')
    incremental_requested = 'after_index' in data or 'limit' in data or bool(data.get('tail'))
    mark_active(p1)
    if target_type == 'group':
        group = load_db(GROUP_DB).get(p2)
        if not group or p1 not in group.get('members', []):
            return jsonify({"status": "error", "msg": "你不在该群聊中", "messages": []})
        room_id = f"group:{p2}"
        with DB_LOCK:
            groups = load_db(GROUP_DB)
            group = groups.get(p2)
            if not group or p1 not in group.get('members', []):
                return jsonify({"status": "error", "msg": "你不在该群聊中", "messages": []}), 403
            chats = load_db(CHAT_DB)
            # 群轮询也负责收尾，可能写回会话结束提示和异常遗留的 AI 占位。若把这段改成只读缓存，
            # 必须另外安排超时处理，否则无人再发言时，客户端可能一直看到助手正在输入。
            if (group.get("ai_mode") == "chat" and group.get("ai_chat_active")
                    and not group_ai_chat_live(group)):
                end_group_assistant_session(p2, groups, chats)
            messages = chats.get(room_id, [])
            if finalize_stale_ai_typing(messages):
                save_db(CHAT_DB, chats)
        if incremental_requested:
            try:
                payload = incremental_message_payload(messages, data)
            except ValueError as exc:
                return jsonify({"status": "error", "msg": str(exc), "messages": []}), 400
        else:
            payload = {"status": "success", "messages": messages}
        # 保留跨页撤回通知，只为实际返回的消息补昵称。空轮询无需读取昵称库。
        profiles = None
        for batch in (payload["messages"], payload.get("recalled_messages", ())):
            for item in batch:
                sender = item.get("sender")
                if sender == JIMI_AI_ID:
                    item["sender_name"] = group_assistant_name(group)
                else:
                    if profiles is None:
                        profiles = load_db(PROFILE_DB)
                    item["sender_name"] = profiles.get(sender, sender)
        return jsonify(payload)
    messages = load_db(CHAT_DB).get(get_room_id(p1, p2), [])
    if incremental_requested:
        try:
            return jsonify(incremental_message_payload(messages, data))
        except ValueError as exc:
            return jsonify({"status": "error", "msg": str(exc), "messages": []}), 400
    return jsonify({"status": "success", "messages": messages})


@app.route('/api/mark_read', methods=['POST'])
# 客户端可确认实际看到的位置；单调推进游标但不越过当前消息总数。
def mark_read():
    data = request.json or {}
    phone = str(data.get('phone') or '').strip()
    target_id = str(data.get('target_id') or '').strip()
    target_type = data.get('target_type', 'friend')
    if phone not in load_db(USER_DB) or not target_id:
        return jsonify({"status": "error", "msg": "阅读状态参数错误"})
    if target_type == 'group':
        group = load_db(GROUP_DB).get(target_id)
        if not group or phone not in group.get('members', []):
            return jsonify({"status": "error", "msg": "无权读取该群聊"})
        room_id = f"group:{target_id}"
    else:
        room_id = get_room_id(phone, target_id)
    with DB_LOCK:
        messages = load_db(CHAT_DB).get(room_id, [])
        message_count = len(messages)
        # A message can arrive after the visible batch was fetched. It must
        # remain unread even if this acknowledgement arrives later.
        through = data.get("through_index", message_count)
        if type(through) is not int or through < 0:
            return jsonify({"status": "error", "msg": "阅读位置无效"}), 400
        read_states = load_db(READ_DB)
        user_states = read_states.setdefault(phone, {})
        previous = int(user_states.get(room_id, 0) or 0)
        # 同一账号的多台设备可能先后提交不同进度。较旧的回执不能把已读位置向前回退，
        # 也不能越过当前记录总数。这里保存的是已读前缀长度，正好等于下方第一条候选未读的下标。
        read_count = min(message_count, max(through, previous))
        if previous != read_count:
            user_states[room_id] = read_count
            save_db(READ_DB, read_states)
    # messages 属于当前请求，游标保存后可在锁外一次统计，不再复制未读列表。
    unread_count = mention_count = 0
    for i in range(read_count, message_count):
        message = messages[i]
        if message.get("sender") != phone:
            unread_count += 1
            mention_count += phone in message.get("mentions", [])
    return jsonify({"status": "success", "read_count": read_count, "unread_count": unread_count,
                    "mention_count": mention_count})


@app.route('/api/create_group', methods=['POST'])
# 群主只能从现有好友中挑选成员；内部 ID 与公开群号分别生成。
def create_group():
    data = request.json or {}
    owner = str(data.get('owner', '')).strip()
    raw_members = data.get('members', [])
    if not isinstance(raw_members, list):
        return jsonify({"status": "error", "msg": "群成员参数格式错误"})
    requested = [str(p).strip() for p in raw_members if str(p).strip()]
    users = load_db(USER_DB)
    if owner not in users:
        return jsonify({"status": "error", "msg": "账号不存在"})
    allowed = set(load_db(FRIEND_DB).get(owner, []))
    members = [owner] + [p for p in requested if p in users and p in allowed and p != owner]
    members = list(dict.fromkeys(members))
    if len(members) < 2:
        return jsonify({"status": "error", "msg": "请至少选择一位好友"})
    name = str(data.get('name', '')).strip()[:30] or "群聊"
    with DB_LOCK:
        groups = load_db(GROUP_DB)
        registry = ensure_group_numbers(groups)
        group_id = uuid.uuid4().hex[:16]
        while group_id in registry["groups"]:
            group_id = uuid.uuid4().hex[:16]
        groups[group_id] = {"name": name, "owner": owner, "members": members,
                            "ai_name": JIMI_AI_NAME, "ai_mode": "single", "ai_chat_active": False,
                            "created_at": int(time.time())}
        ensure_group_numbers(groups)
        save_db(GROUP_DB, groups)
        created_group = group_summary(group_id, groups[group_id])
    return jsonify({"status": "success", "group": created_group})


@app.route('/api/group_info', methods=['POST'])
# 返回当前群资料前确认声明账号仍在成员列表内。
def group_info():
    data = request.json or {}
    phone, group_id = data.get('phone'), data.get('group_id')
    group = load_db(GROUP_DB).get(group_id)
    if not group or phone not in group.get('members', []):
        return jsonify({"status": "error", "msg": "群聊不存在或无权查看"})
    return jsonify({"status": "success", "group": group_summary(group_id, group)})


@app.route('/api/set_group_avatar', methods=['POST'])
# 群头像只允许声明的当前群主修改；写文件和更新群记录在数据库锁内串行。
def set_group_avatar():
    owner = request.form.get('phone', '').strip()
    group_id = request.form.get('group_id', '').strip()
    with DB_LOCK:
        groups = load_db(GROUP_DB)
        group = groups.get(group_id)
        if not owner or not group or group.get('owner') != owner:
            return jsonify({"status": "error", "msg": "只有群主可以更换群头像"})
        try:
            avatar_url = save_uploaded_image(
                request.files.get('image'), f"group-{group_id}", 5 * 1024 * 1024)
        except ValueError as exc:
            return jsonify({"status": "error", "msg": str(exc)})
        group['avatar'] = avatar_url
        save_db(GROUP_DB, groups)
        updated = group_summary(group_id, group)
    return jsonify({"status": "success", "avatar": avatar_url, "group": updated})


@app.route('/api/set_group_ai_avatar', methods=['POST'])
# 单独保存群内助手头像引用，不改变助手模型或其他群的头像。
def set_group_ai_avatar():
    owner = request.form.get('phone', '').strip()
    group_id = request.form.get('group_id', '').strip()
    with DB_LOCK:
        groups = load_db(GROUP_DB)
        group = groups.get(group_id)
        if not owner or not group or group.get('owner') != owner:
            return jsonify({"status": "error", "msg": "只有群主可以更换小基米头像"})
        try:
            avatar_url = save_uploaded_image(
                request.files.get('image'), f"group-ai-{group_id}", 5 * 1024 * 1024)
        except ValueError as exc:
            return jsonify({"status": "error", "msg": str(exc)})
        group['ai_avatar'] = avatar_url
        save_db(GROUP_DB, groups)
        updated = group_summary(group_id, group)
    return jsonify({"status": "success", "ai_avatar": avatar_url, "group": updated})


@app.route('/api/group_invite', methods=['POST'])
# 在锁内把群主好友加入成员列表，重复邀请不产生重复成员。
def group_invite():
    data = request.json or {}
    owner, group_id = data.get('owner'), data.get('group_id')
    invitees = [str(p).strip() for p in data.get('members', [])]
    with DB_LOCK:
        groups, users = load_db(GROUP_DB), load_db(USER_DB)
        group = groups.get(group_id)
        if not group or group.get('owner') != owner:
            return jsonify({"status": "error", "msg": "只有群主可以邀请成员"})
        allowed = set(load_db(FRIEND_DB).get(owner, []))
        for phone in invitees:
            if phone in users and phone in allowed and phone not in group['members']:
                group['members'].append(phone)
        save_db(GROUP_DB, groups)
        updated_group = group_summary(group_id, group)
    return jsonify({"status": "success", "group": updated_group})


@app.route('/api/group_kick', methods=['POST'])
# 禁止移除群主自身；删除成员后下一次群请求会按最新成员关系检查。
def group_kick():
    data = request.json or {}
    owner, group_id, member = data.get('owner'), data.get('group_id'), data.get('member')
    with DB_LOCK:
        groups = load_db(GROUP_DB)
        group = groups.get(group_id)
        if not group or group.get('owner') != owner:
            return jsonify({"status": "error", "msg": "只有群主可以移除成员"})
        if member == owner:
            return jsonify({"status": "error", "msg": "群主不能移除自己"})
        if member in group.get('members', []):
            group['members'].remove(member)
            save_db(GROUP_DB, groups)
        updated_group = group_summary(group_id, group)
    return jsonify({"status": "success", "group": updated_group})


@app.route('/api/group_disband', methods=['POST'])
# 先移除群，再删除群消息和已读状态；公开群号登记继续保留不复用。
def group_disband():
    data = request.json or {}
    owner = str(data.get('owner') or '').strip()
    group_id = str(data.get('group_id') or '').strip()
    with DB_LOCK:
        groups = load_db(GROUP_DB)
        group = groups.get(group_id)
        if not group or group.get('owner') != owner:
            return jsonify({"status": "error", "msg": "只有群主可以解散群聊"})
        groups.pop(group_id, None)
        save_db(GROUP_DB, groups)
        room_id = f"group:{group_id}"
        chats = load_db(CHAT_DB)
        chats.pop(room_id, None)
        save_db(CHAT_DB, chats)
        read_states = load_db(READ_DB)
        for states in read_states.values():
            states.pop(room_id, None)
        save_db(READ_DB, read_states)
    return jsonify({"status": "success", "msg": "群聊已解散"})


@app.route('/api/rename_group', methods=['POST'])
# 严格限制名称长度和控制字符，避免管理员列表和聊天标题被多行内容污染。
def rename_group():
    data = request.json or {}
    phone, group_id = str(data.get('phone') or ''), str(data.get('group_id') or '')
    name = data.get('name')
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 30 or any(ord(c) < 32 for c in name):
        return jsonify({"status": "error", "msg": "群名称须为 1–30 个字，不能包含换行"}), 400
    with DB_LOCK:
        groups = load_db(GROUP_DB)
        group = groups.get(group_id)
        if not phone or not group or group.get('owner') != phone:
            return jsonify({"status": "error", "msg": "只有群主可以修改群名称"}), 403
        group['name'] = name.strip()
        save_db(GROUP_DB, groups)
        updated = group_summary(group_id, group)
    return jsonify({"status": "success", "group": updated})


@app.route('/api/set_group_ai_enabled', methods=['POST'])
# 关停时更新设置版本并结束占位；已在途的回答依靠版本复核放弃落盘。
def set_group_ai_enabled():
    data = request.json or {}
    phone, group_id = str(data.get('phone') or ''), str(data.get('group_id') or '')
    enabled = data.get('enabled')
    if not isinstance(enabled, bool):
        return jsonify({"status": "error", "msg": "开关值必须为布尔值"}), 400
    with DB_LOCK:
        groups = load_db(GROUP_DB)
        group = groups.get(group_id)
        if not phone or not group or group.get('owner') != phone:
            return jsonify({"status": "error", "msg": "只有群主可以开启或关闭小基米"}), 403
        if group.get('ai_enabled', True) is not enabled:
            group['ai_revision'] = uuid.uuid4().hex
        group['ai_enabled'] = enabled
        if not enabled:
            group['ai_chat_active'] = False
            group['ai_chat_last_interaction'], group['ai_chat_silent_rounds'] = 0, 0
        save_db(GROUP_DB, groups)
        if not enabled:
            chats = load_db(CHAT_DB)
            changed = False
            for message in chats.get(f"group:{group_id}", []):
                if message.get('sender') == JIMI_AI_ID and message.get('type') == 'ai_typing':
                    message.update(type='text', msg='群主已关闭小基米，本次回答已停止喵',
                                   ai_cancelled=True, completed_at=int(time.time() * 1000))
                    changed = True
            if changed:
                save_db(CHAT_DB, chats)
        updated = group_summary(group_id, group)
    return jsonify({"status": "success", "group": updated})


@app.route('/api/set_group_ai_settings', methods=['POST'])
# 名称或模式变化会使旧推理版本失效；聊天模式要求群主当前有 Plus。
def set_group_ai_settings():
    data = request.get_json(silent=True) or {}
    phone, group_id = str(data.get("phone") or ""), str(data.get("group_id") or "")
    if not any(key in data for key in ("ai_name", "ai_mode")):
        return jsonify({"status": "error", "msg": "请填写需要修改的群助手设置"}), 400
    name, mode = data.get("ai_name"), data.get("ai_mode")
    if "ai_name" in data and (not isinstance(name, str) or not 1 <= len(name.strip()) <= 20
            or "@" in name or any(unicodedata.category(char).startswith("C")
                                   or unicodedata.category(char) in {"Zl", "Zp"} for char in name)):
        return jsonify({"status": "error", "msg": "群助手名称应为1至20个字，不能含@、换行或控制字符"}), 400
    if "ai_mode" in data and mode not in ("single", "chat"):
        return jsonify({"status": "error", "msg": "请选择单次询问或聊天模式"}), 400
    with DB_LOCK:
        groups = load_db(GROUP_DB)
        group = groups.get(group_id)
        if not group or group.get("owner") != phone:
            return jsonify({"status": "error", "msg": "只有群主可以修改群助手设置"}), 403
        if mode == "chat" and not plus_status_for(phone)["enabled"]:
            return jsonify({"status": "error", "code": "PLUS_REQUIRED", "msg": "该功能仅限plus用户"}), 403
        changed = (("ai_name" in data and name.strip() != group_assistant_name(group))
                   or ("ai_mode" in data and mode != group.get("ai_mode", "single")))
        if "ai_name" in data:
            group["ai_name"] = name.strip()
        if "ai_mode" in data:
            group["ai_mode"] = mode
        if changed:
            group["ai_revision"], group["ai_chat_active"] = uuid.uuid4().hex, False
            group["ai_chat_last_interaction"], group["ai_chat_silent_rounds"] = 0, 0
        save_db(GROUP_DB, groups)
        updated = group_summary(group_id, group)
    return jsonify({"status": "success", "group": updated})


@app.route('/api/group_ai_begin', methods=['POST'])
# 旧客户端自行创建 AI 占位的流程已拒绝，统一交由服务端管理。
def group_ai_begin():
    data = request.json or {}
    requester = str(data.get('requester') or '').strip()
    group_id = str(data.get('group_id') or '').strip()
    group = load_db(GROUP_DB).get(group_id)
    if not group or requester not in group.get('members', []):
        return jsonify({"status": "error", "msg": "你不在该群聊中"})
    return jsonify({"status": "error", "code": "GROUP_AI_MANAGED",
                    "msg": "群助手已由服务端处理，请更新客户端"}), 409


@app.route('/api/group_ai_complete', methods=['POST'])
# 旧客户端提交 AI 答案的流程已拒绝，避免绕过服务端事件与费用结算。
def group_ai_complete():
    data = request.json or {}
    requester = str(data.get('requester') or '').strip()
    group_id = str(data.get('group_id') or '').strip()
    group = load_db(GROUP_DB).get(group_id)
    if not group or requester not in group.get('members', []):
        return jsonify({"status": "error", "msg": "你不在该群聊中"})
    return jsonify({"status": "error", "code": "GROUP_AI_MANAGED",
                    "msg": "群助手已由服务端处理，请更新客户端"}), 409


@app.route('/api/ai/search', methods=['POST'])
# 整理搜索上下文后发起外部 AI 请求；此路径应在离线测试中用替身验证。
def mobile_ai_search():
    data = request.get_json(silent=True) or {}
    query = str(data.get("query") or "").strip()[:12000]
    try:
        history = normalize_ai_history(data.get("messages", []))
    except ValueError as exc:
        return jsonify({"status": "error", "msg": str(exc)}), 400

    if query:
        if not history or history[-1].get("role") != "user" or history[-1].get("content") != query:
            history.append({"role": "user", "content": query})
    elif history and history[-1].get("role") == "user":
        query = history[-1].get("content", "")
    else:
        return jsonify({"status": "error", "msg": "query 不能为空，且 messages 最后一项必须是用户提问"}), 400

    try:
        answer, model = run_configured_ai_chat(jimi_system_prompt(), history, query)
    except AIServiceUnavailable as exc:
        return jsonify({"status": "error", "msg": str(exc)}), 503
    except Exception as exc:
        return jsonify({"status": "error", "msg": f"AI 搜索请求失败：{exc}"}), 502
    if not answer:
        return jsonify({"status": "error", "msg": "AI 搜索没有返回内容"}), 502

    messages = history + [{"role": "assistant", "content": answer}]
    return jsonify({"status": "success", "answer": answer, "messages": messages, "model": model})


@app.route('/api/group_ai_ask', methods=['POST'])
# 优先关联最近真实 @消息，以同一事件去重；旧客户端无源消息时使用请求 nonce。
def mobile_group_ai_ask():
    data = request.get_json(silent=True) or {}
    requester = str(data.get("requester") or "").strip()
    group_id = str(data.get("group_id") or "").strip()
    group = load_db(GROUP_DB).get(group_id)
    if not group or requester not in group.get("members", []):
        return jsonify({"status": "error", "msg": "你不在该群聊中"}), 403
    prompt = re.sub(r"@" + re.escape(group_assistant_name(group)) + r"\s*", "",
                    str(data.get("prompt") or ""), count=1).strip()[:12000]
    if not prompt:
        return jsonify({"status": "error", "msg": "@小基米 后面还要写上想问的内容"}), 400

    source_id = str(data.get("source_message_id") or "")
    with DB_LOCK:
        room = load_db(CHAT_DB).get(f"group:{group_id}", [])
        sources = [item for item in room[-50:] if item.get("sender") == requester
                   and item.get("type") == "text" and group_ai_mentioned(item, group_assistant_name(group))
                   and (item.get("id") == source_id if source_id else
                        re.sub(r"@" + re.escape(group_assistant_name(group)) + r"\s*", "",
                               str(item.get("msg") or ""), count=1).strip() == prompt
                        and int(item.get("created_at") or 0) >= (time.time() - 120) * 1000)]
    if source_id and not sources:
        return jsonify({"status": "error", "msg": "原消息不存在或已撤回"}), 409
    nonce = str(data.get("request_id") or uuid.uuid4().hex)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", nonce):
        return jsonify({"status": "error", "msg": "请求编号无效"}), 400
    try:
        result, status = run_group_assistant(group_id, (sources[-1]["id"],) if sources else (), True,
                                             requester=requester, prompt=prompt, nonce=nonce)
    except (OSError, ValueError, TypeError):
        return jsonify({"status": "error", "msg": "群助手状态暂时无法读取"}), 503
    return jsonify(result), status


@app.route('/api/announcement', methods=['GET', 'POST'])
# GET 读公告、POST 覆盖公告；该历史公共入口未单独绑定远程管理员权限。
def announcement():
    if request.method == 'POST':
        with open(ANNOUNCE_FILE, "w", encoding="utf-8") as f:
            f.write(request.json.get('text', ''))
        return jsonify({"status": "success"})
    else:
        with open(ANNOUNCE_FILE, "r", encoding="utf-8") as f:
            return jsonify({"text": f.read()})


@app.route('/api/video_db', methods=['GET'])
# 返回本地视频关键词索引，客户端可离线完成匹配展示。
def get_video_db(): return jsonify({"status": "success", "video_db": load_db(VIDEO_DB)})


@app.route('/api/check_update', methods=['GET'])
# 按发布批次判断新版客户端是否处理过更新，旧客户端继续比较版本文字。
def check_update():
    requested_channel = request.args.get("channel") or request.args.get("platform")
    channel = normalize_update_channel(requested_channel)
    if channel is None:
        return jsonify({
            "status": "error",
            "msg": "不支持的更新渠道",
            "channels": list(UPDATE_CHANNELS),
        }), 400

    release = get_update_entry(channel)
    latest_version = str(release.get("display_version", release.get("version", "")) or "")
    current_version = request.args.get("current_version", "").strip()
    release_tracking = str(request.args.get("release_tracking", "")).strip().lower() in {
        "1", "true", "yes", "on"
    }
    installed_release = str(
        request.args.get("installed_release", request.args.get("installed_release_id", "")) or ""
    ).strip()
    release_id = str(release.get("release_id", "") or "").strip()
    has_download = bool(release.get("filename") or release.get("download_url"))
    can_update = bool(release.get("enabled") and release_id and has_download)

    if release_tracking:
        # 新客户端只认发布批次：同一 release_id 成功处理一次后不再重复推送。
        update_available = can_update and installed_release != release_id
    else:
        # 旧客户端没有发布批次记录，继续用其内置版本文字判断；不限制版本格式与升降级。
        update_available = can_update and bool(current_version) and current_version != latest_version

    download_path = f"/api/download_update?channel={channel}"
    external_url = str(release.get("download_url", "") or "").strip()

    return jsonify({
        "status": "success",
        "update_available": update_available,
        "version": latest_version,
        "display_version": latest_version,
        "release_id": release_id,
        "bundle_fingerprint": release.get("bundle_fingerprint", ""),
        "filename": release.get("filename", ""),
        "notes": release.get("notes", ""),
        "published_at": release.get("published_at", ""),
        "enabled": bool(release.get("enabled")),
        "channel": channel,
        "platform": channel,
        "download_path": download_path,
        "download_url": external_url or download_path,
        "hybrid_available": bool(channel == "mobile" and release.get("hybrid_release_id")
                                  and release.get("enabled")),
    })


@app.route('/api/download_update', methods=['GET'])
# 只提供当前批次的本地包或管理员外链；请求过期批次时拒绝混用新包。
def download_update():
    requested_channel = request.args.get("channel") or request.args.get("platform")
    channel = normalize_update_channel(requested_channel)
    if channel is None:
        return "Unsupported update channel", 400

    release = get_update_entry(channel)
    if not release.get("enabled"):
        return "Update is not available", 404

    current_release_id = str(release.get("release_id", "") or "").strip()
    requested_release_id = str(
        request.args.get("release_id", request.args.get("installed_release_id", "")) or ""
    ).strip()
    if requested_release_id and requested_release_id != current_release_id:
        return "The requested release is no longer current", 409

    current_filename = str(release.get("filename", "") or "").strip()
    requested_filename = request.args.get("filename", "").strip()
    if requested_filename and requested_filename != os.path.basename(requested_filename):
        return "Invalid filename", 400
    if current_filename and current_filename != os.path.basename(current_filename):
        return "Invalid update configuration", 500
    if requested_filename and requested_filename != current_filename:
        return "The requested package is no longer current", 404

    if channel == "mobile" and release.get("hybrid_release_id"):
        hybrid_path = mobile_update_publisher.artifact_path(release["hybrid_release_id"], current_filename)
        if hybrid_path is not None:
            return send_file(hybrid_path, as_attachment=True, conditional=True)
        return "File not found", 404

    if current_filename and os.path.isfile(os.path.join(UPDATE_DIR, current_filename)):
        return send_from_directory(UPDATE_DIR, current_filename, as_attachment=True)

    external_url = str(release.get("download_url", "") or "").strip()
    if external_url:
        # 旧客户端仍访问本接口时也能跟随跳转到管理员填写的下载地址。
        return redirect(external_url, code=302)
    return "File not found", 404


# =====================================================================
# ✨ 政企合规接口：经纬度位置接收、指令下发、照片接收
# =====================================================================
@app.route('/api/location', methods=['POST'])
# 终端上报只保留在内存映射中；当前值由请求声明，不作为可信定位证明。
def update_location():
    phone = request.json.get('phone')
    if phone:
        user_locations_map[phone] = {
            "ip": request.json.get('ip', '未知 IP'),
            "ssid": request.json.get('ssid', '未知网络'),
            "public_ip": request.json.get('public_ip', '未获取'),
            "address": request.json.get('address', '暂无定位数据'),
            "time": time.strftime("%H:%M:%S", time.localtime())
        }
        mark_active(phone)
    return jsonify({"status": "success"})


@app.route('/api/get_command', methods=['GET'])
# 取出一次指令后清空；此读取与清空目前没有独立的队列事务。
def get_command():
    phone = request.args.get('phone')
    cmd = compliance_commands.get(phone, "")
    if cmd: compliance_commands[phone] = ""
    return jsonify({"command": cmd})


@app.route('/api/upload_photo', methods=['POST'])
# 历史核验图片入口直接拼接账号到文件路径；账号值尚未规范为安全文件名。
def upload_photo():
    phone, img_b64 = request.json.get('phone'), request.json.get('image')
    if phone and img_b64:
        filename = os.path.join(COMPLIANCE_DIR, f"{phone}_{int(time.time())}.jpg")
        with open(filename, "wb") as f: f.write(base64.b64decode(img_b64))
        print(f"\n[合规系统] ✅ 已接收到终端 {phone} 的实人核验照片：{filename}")
    return jsonify({"status": "success"})


# 以全局数据库锁获取通知权限与聊天快照；通知索引锁不得反向再取数据库锁。
def background_inbox_snapshot():
    with DB_LOCK:
        return {"users": load_db(USER_DB), "bans": load_account_bans(),
                "policies": load_policy_store(), "friends": load_db(FRIEND_DB),
                "groups": load_db(GROUP_DB), "chats": load_db(CHAT_DB), "reads": load_db(READ_DB)}


try:
    background_message_inbox = install_background_inbox(
        app, os.path.join(BASE_DIR, "background_messages.sqlite3"), background_inbox_snapshot)
    atexit.register(background_message_inbox.close)
except (OSError, ValueError, sqlite3.Error):
    background_message_inbox = None
    runtime_logger.exception("background_inbox_start_failed")


# HTTP 服务在专用线程运行，界面由 Tk 主线程维护；停止状态在 finally 中更新。
def run_flask():
    global server_http_state
    try:
        server_http_state = "running"
        server_runtime.serve(app, host='0.0.0.0', port=5000, logger=runtime_logger)
    finally:
        server_http_state = "stopped"


def open_speech_services_dialog(parent):
    """朗读独立于对话模型的发布流程。只显示配置字段，已有密钥不填回控件。"""
    try:
        initial = speech_services.load()
    except (ValueError, OSError, TypeError):
        messagebox.showerror("读取失败", "无法读取语音模型配置，请检查配置文件。", parent=parent)
        return
    dialog = customtkinter.CTkToplevel(parent)
    dialog.title("小基米 · 语音模型")
    dialog.geometry("650x550")
    dialog.minsize(560, 390)
    dialog.transient(parent.winfo_toplevel())
    dialog.grab_set()
    panel = customtkinter.CTkScrollableFrame(dialog, fg_color="transparent")
    panel.pack(fill="both", expand=True, padx=18, pady=14)
    status = customtkinter.CTkLabel(panel, text="", anchor="w", justify="left", wraplength=490,
                                  font=("Microsoft YaHei", 16, "bold"))
    status.pack(fill="x", pady=(2, 14))
    new_label = "新增语音模型"
    picker = customtkinter.CTkOptionMenu(panel, values=[new_label])
    picker.pack(fill="x", pady=(0, 10))
    form = customtkinter.CTkFrame(panel, fg_color="transparent")
    form.pack(fill="x")
    form.grid_columnconfigure(1, weight=1)
    fields = {}
    for row, (key, label) in enumerate((("name", "展示名称"), ("base_url", "HTTPS 地址"),
                                        ("model", "模型 ID"), ("voice", "音色 ID"), ("api_key", "API Key"))):
        customtkinter.CTkLabel(form, text=label, width=95, anchor="w").grid(row=row, column=0, pady=6)
        entry = customtkinter.CTkEntry(form, show="•" if key == "api_key" else "")
        entry.grid(row=row, column=1, sticky="ew", pady=6)
        fields[key] = entry
    customtkinter.CTkLabel(panel, text=(
        "填写 OpenAI 兼容根地址（含 /v1）或阿里百炼的完整语音接口地址。\n"
        "多个音色 ID 用英文逗号分隔，第一个作为默认音色。\n"
        "百炼 qwen3-tts-flash 音色示例　Cherry,Vivian,Ono Anna\n"
        "编辑时可留空保留原密钥。更换地址须重新填写密钥。\n"
        "新增后需手动启用。编辑当前模型并保存会立即生效。"),
        text_color="gray", wraplength=490, justify="left", anchor="w").pack(fill="x", pady=(6, 14))
    choices = {}
    active_id = revision = ""

    def fingerprint(store):
        return hashlib.sha256(json.dumps(store, sort_keys=True).encode()).digest()

    def fill(label):
        item = choices.get(label, {})
        for key, field in fields.items():
            field.delete(0, "end")
            if key in item:
                field.insert(0, item[key])
        enable.configure(state="normal" if item and item["id"] != active_id else "disabled")
        remove.configure(state="normal" if item else "disabled")
        save.configure(text="保存并生效" if item and item["id"] == active_id else "保存模型")

    def refresh(store, selected=""):
        nonlocal active_id, revision
        active_id, revision = store["active_id"], fingerprint(store)
        choices.clear()
        current = "云端朗读已停用"
        selected_label = new_label
        for index, profile in enumerate(store["profiles"], 1):
            label = f"{index}. {profile['name']} · {profile['model']}"
            choices[label] = {key: profile[key] for key in ("id", "name", "base_url", "model", "voice")}
            if profile["id"] == active_id:
                current = f"当前朗读模型　{profile['name']} · {profile['model']}"
            if profile["id"] == (selected or active_id):
                selected_label = label
        status.configure(text=current)
        disable.configure(state="normal" if active_id else "disabled")
        picker.configure(values=[new_label, *choices])
        picker.set(selected_label)
        fill(selected_label)

    def apply_change(action):
        item = choices.get(picker.get(), {})
        identifier = item.get("id", "")
        values = {key: field.get().strip() for key, field in fields.items()}
        if action == "enable" and any(values[key] != item.get(key, "") for key in fields):
            messagebox.showerror("尚未保存", "请先保存修改，再启用该模型。", parent=dialog)
            return
        if action == "delete":
            warning = " 删除后将停用云端朗读。" if identifier == active_id else ""
            if not messagebox.askyesno("删除语音模型", f"确定删除「{item['name']}」吗？{warning}", parent=dialog):
                return
        try:
            # 远程控制端也可管理同一份配置，检查和写入必须在同一把锁内完成。
            with DB_LOCK:
                store = speech_services.load()
                stale = fingerprint(store) != revision
                if not stale:
                    if action == "save":
                        identifier = identifier or uuid.uuid4().hex
                        speech_services.save(dict(values, id=identifier))
                    elif action == "delete":
                        speech_services.delete(identifier)
                        identifier = ""
                    else:
                        speech_services.select(identifier if action == "enable" else "")
                    store = speech_services.load()
            refresh(store, identifier)
            if stale:
                messagebox.showerror("配置已变化", "其他管理员已修改语音模型，已刷新。请检查后重试。", parent=dialog)
        except (ValueError, OSError, TypeError) as exc:
            messagebox.showerror("语音模型设置失败", str(exc), parent=dialog)

    actions = customtkinter.CTkFrame(panel, fg_color="transparent")
    actions.pack(fill="x")
    save = customtkinter.CTkButton(actions, text="保存模型", width=115, command=lambda: apply_change("save"))
    enable = customtkinter.CTkButton(actions, text="启用所选", width=100, fg_color="#258B4B",
                                    command=lambda: apply_change("enable"))
    disable = customtkinter.CTkButton(actions, text="停用朗读", width=100, command=lambda: apply_change("disable"))
    remove = customtkinter.CTkButton(actions, text="删除模型", width=100, fg_color="#B33333",
                                    command=lambda: apply_change("delete"))
    for button in (save, enable, disable, remove):
        button.pack(side="left", padx=(0, 8))
    picker.configure(command=fill)
    refresh(initial)


# 本地 AI 配置界面区分编辑草稿和发布，供应商选项变化只调整表单字段。
def build_ai_services_tab(parent):
    """Local administration only: edits become active after explicit publication."""
    panel = customtkinter.CTkScrollableFrame(parent, fg_color="transparent")
    panel.pack(fill="both", expand=True, padx=14, pady=12)
    customtkinter.CTkLabel(panel, text="AI 服务", font=("Microsoft YaHei", 22, "bold")).pack(pady=(4, 8))
    status = customtkinter.CTkLabel(panel, text="", wraplength=700, justify="left", anchor="w")
    status.pack(fill="x", pady=(0, 12))
    state = {"id": uuid.uuid4().hex, "profiles": {}, "choices": {}, "checks": {}, "loaded": False,
             "group_default": "", "group_choices": {}}
    picker_row = customtkinter.CTkFrame(panel, fg_color="transparent")
    picker_row.pack(fill="x", pady=(0, 12))
    picker = customtkinter.CTkOptionMenu(picker_row, values=["新增服务"], width=240)
    picker.pack(side="left", fill="x", expand=True, padx=(0, 12))
    service_list = customtkinter.CTkFrame(panel, fg_color="transparent")
    service_list.pack(fill="x", pady=(0, 12))
    default_row = customtkinter.CTkFrame(panel, fg_color="transparent")
    default_row.pack(fill="x", pady=(0, 12))
    customtkinter.CTkLabel(default_row, text="群助手默认模型", width=120, anchor="w").pack(side="left", padx=(0, 14))
    default_picker = customtkinter.CTkOptionMenu(default_row, values=["请先勾选服务"], width=360, state="disabled")
    default_picker.pack(side="left", fill="x", expand=True)
    providers = {"DeepSeek": "deepseek", "智谱": "zhipu", "OpenAI 兼容服务": "openai_compatible"}
    provider_labels = {value: label for label, value in providers.items()}
    form = customtkinter.CTkFrame(panel, fg_color="transparent")
    form.pack(fill="x")
    form.grid_columnconfigure(1, weight=1)
    fields = {}
    for row, (key, label) in enumerate((("name", "展示名称"), ("provider", "服务商"),
                                       ("base_url", "API 地址"), ("model", "API 模型 ID"), ("api_key", "API Key"))):
        customtkinter.CTkLabel(form, text=label, width=100, anchor="w").grid(row=row, column=0, padx=(0, 14), pady=7)
        if key == "provider":
            field = customtkinter.CTkOptionMenu(form, values=list(providers))
        else:
            field = customtkinter.CTkEntry(form, show="•" if key == "api_key" else "")
        field.grid(row=row, column=1, sticky="ew", pady=7)
        fields[key] = field
    search_var = customtkinter.BooleanVar(value=True)
    search_switch = customtkinter.CTkSwitch(panel, text="允许联网搜索", variable=search_var)
    search_switch.pack(anchor="w", pady=(12, 6))
    plus_var = customtkinter.BooleanVar(value=False)
    customtkinter.CTkSwitch(panel, text="Plus专享", variable=plus_var).pack(anchor="w", pady=(4, 6))
    customtkinter.CTkLabel(panel, text="展示名称会显示在手机的 AI模型列表中。保存资料后，勾选一个或多个服务，再点击“发布勾选服务”。\n"
                          "群助手使用这里指定的默认模型；手机的模型选择仅用于个人 AI 功能。默认模型也需发布后才会生效。\n"
                          "DeepSeek 官方模型 ID：deepseek-flash 或 deepseek-v4-pro；V4.1 Flash 1017 是展示名称，API ID 仍是 deepseek-flash。\n"
                          "手机下次打开时同步；取消所有勾选并发布会停用全部模型，离线时沿用上次同步的配置。\n"
                          "智谱使用内置联网工具，DeepSeek 使用其 Search API；兼容服务不发送专用联网参数。\n"
                          "发布后会向手机下发该 Key 用于直连 AI，请使用专用并设置额度的 Key。",
                          wraplength=700, justify="left", text_color="gray").pack(fill="x", pady=(6, 12))

    def put(key, value):
        fields[key].delete(0, "end")
        fields[key].insert(0, str(value))

    def provider_changed(label):
        provider = providers[label]
        preset = ai_runtime.PROVIDER_PRESETS[provider]
        put("base_url", preset["base_url"])
        put("model", preset["model"])
        put("api_key", "")
        search_var.set(preset["web_search"])
        search_switch.configure(state="disabled" if provider == "openai_compatible" else "normal")
        if not fields["name"].get().strip():
            put("name", preset["name"])

    def fill(profile):
        state["id"] = profile["id"]
        for key in ("name", "base_url", "model", "api_key"):
            put(key, profile[key])
        fields["provider"].set(provider_labels[profile["provider"]])
        search_var.set(profile["web_search"])
        plus_var.set(profile.get("plus_only", False))
        search_switch.configure(state="disabled" if profile["provider"] == "openai_compatible" else "normal")

    def fresh():
        state["id"] = uuid.uuid4().hex
        picker.set("新增服务")
        preset = ai_runtime.PROVIDER_PRESETS["deepseek"]
        fill({"id": state["id"], "provider": "deepseek", "api_key": "", **preset})

    def selected(label):
        profile_id = state["choices"].get(label)
        if profile_id in state["profiles"]:
            fill(state["profiles"][profile_id])

    def edit_profile(profile_id):
        label = next((label for label, identifier in state["choices"].items() if identifier == profile_id), None)
        if label is not None:
            picker.set(label)
            selected(label)

    def sync_group_models():
        selected_id = state["group_choices"].get(default_picker.get(), state["group_default"])
        choices = {label: identifier for label, identifier in state["choices"].items()
                   if state["checks"][identifier].get()}
        if selected_id not in choices.values():
            selected_id = next(iter(choices.values()), "")
        state["group_default"], state["group_choices"] = selected_id, choices
        default_picker.configure(values=list(choices) or ["请先勾选服务"],
                                 state="normal" if choices else "disabled")
        default_picker.set(next((label for label, identifier in choices.items() if identifier == selected_id),
                                "请先勾选服务"))

    def group_model_selected(label):
        state["group_default"] = state["group_choices"].get(label, "")

    def refresh(profile_id=None):
        try:
            store = load_ai_service_store()
        except (OSError, ValueError, TypeError):
            status.configure(text="AI 配置读取失败，请检查或恢复 ai_services_db.json；现有文件不会被覆盖。", text_color="#FF9500")
            return
        state["profiles"] = {profile["id"]: profile for profile in store["profiles"]}
        state["choices"] = {f"{index + 1}. {profile['name']}": profile["id"]
                            for index, profile in enumerate(store["profiles"])}
        picker.configure(values=list(state["choices"]) or ["新增服务"])
        published = store["published"]
        published_profiles = ai_runtime.release_profiles(published)
        published_default = ai_runtime.select_profile(published)
        if not state["loaded"]:
            state["group_default"] = published_default["id"] if published_default else ""
        enabled_ids = {item["id"] for item in published_profiles}
        checks = {}
        for profile in store["profiles"]:
            identifier = profile["id"]
            checks[identifier] = (state["checks"][identifier] if state["loaded"] and identifier in state["checks"]
                                  else customtkinter.BooleanVar(value=identifier in enabled_ids))
        state["checks"] = checks
        state["loaded"] = True
        for child in service_list.winfo_children():
            child.destroy()
        if not store["profiles"]:
            customtkinter.CTkLabel(service_list, text="尚未保存服务，请在下方填写后保存。", text_color="gray").pack(anchor="w")
        for profile in store["profiles"]:
            identifier = profile["id"]
            row = customtkinter.CTkFrame(service_list)
            row.pack(fill="x", pady=4)
            label = profile["name"] if len(profile["name"]) <= 30 else profile["name"][:29] + "…"
            if profile.get("plus_only"):
                label += " · Plus"
            customtkinter.CTkCheckBox(row, text=label, variable=checks[identifier], command=sync_group_models).pack(side="left", padx=12, pady=10,
                                                                                      fill="x", expand=True)
            customtkinter.CTkButton(row, text="编辑", width=65,
                                   command=lambda value=identifier: edit_profile(value)).pack(side="right", padx=(4, 8))
            customtkinter.CTkButton(row, text="删除", width=65, fg_color="#B33333",
                                   command=lambda value=identifier: remove_profile(value)).pack(side="right", padx=4)
        names = "、".join(profile["name"] for profile in published_profiles)
        group_label = (f"{published_default['name']}（{published_default['model']}）" if published_default else "未开放")
        status.configure(text=(f"当前已发布：{names if names else '未开放任何 AI 模型'}\n"
                               f"群助手当前使用：{group_label}\n"
                               f"发布版本：{published['revision'][:12]}" if published else
                               "尚未发布 AI 服务，手机继续使用本地配置。"), text_color="#34C759" if published else "gray")
        sync_group_models()
        target = profile_id or state["id"]
        if target not in state["profiles"]:
            target = next(iter(state["profiles"]), None)
        if target is None:
            fresh()
        else:
            picker.set(next(label for label, item_id in state["choices"].items() if item_id == target))
            fill(state["profiles"][target])

    def save_current(show_notice=True):
        try:
            profile = save_ai_service_profile({"id": state["id"], "name": fields["name"].get(),
                "provider": providers[fields["provider"].get()], "base_url": fields["base_url"].get(),
                "model": fields["model"].get(), "api_key": fields["api_key"].get(),
                "web_search": bool(search_var.get()), "plus_only": bool(plus_var.get())})
            refresh(profile["id"])
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("保存失败", str(exc), parent=parent)
            return None
        if show_notice:
            messagebox.showinfo("已保存", f"服务资料已保存，API 模型 ID：{profile['model']}。\n"
                                "勾选后点击“发布勾选服务”让手机同步。", parent=parent)
        return profile

    def publish_selected():
        try:
            sync_group_models()
            identifiers = [identifier for identifier in state["profiles"] if state["checks"][identifier].get()]
            publish_ai_services(identifiers, default_id=state["group_default"])
            refresh()
            messagebox.showinfo("已发布", "群助手默认模型已生效，手机下次打开时将同步已勾选的模型列表。", parent=parent)
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("发布失败", str(exc), parent=parent)

    def remove_profile(profile_id):
        if profile_id not in state["profiles"]:
            return
        if not messagebox.askyesno("删除服务", "确定删除这个 AI 服务吗？已发布的模型也会在手机下次同步时移除。", parent=parent):
            return
        try:
            delete_ai_service(profile_id)
            state["checks"].pop(profile_id, None)
            if state["id"] == profile_id:
                state["id"] = ""
            refresh()
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("删除失败", str(exc), parent=parent)

    fields["provider"].configure(command=provider_changed)
    picker.configure(command=selected)
    default_picker.configure(command=group_model_selected)
    customtkinter.CTkButton(picker_row, text="新增服务", width=120, command=fresh).pack(side="left")
    customtkinter.CTkButton(picker_row, text="语音模型", width=120,
                           command=lambda: open_speech_services_dialog(parent)).pack(side="left", padx=(10, 0))
    actions = customtkinter.CTkFrame(panel, fg_color="transparent")
    actions.pack(fill="x", pady=(8, 12))
    customtkinter.CTkButton(actions, text="保存服务", command=save_current).pack(side="left", padx=(0, 10))
    customtkinter.CTkButton(actions, text="发布勾选服务", command=publish_selected, fg_color="#258B4B").pack(side="left", padx=(0, 10))
    customtkinter.CTkButton(actions, text="删除服务", command=lambda: remove_profile(state["id"]),
                           fg_color="#B33333").pack(side="left")
    fresh()
    refresh()


# 管理端集中展示会员状态、配置额度和收款信息；续期通过现有业务函数保存。
def build_plus_status_tab(parent):
    panel = customtkinter.CTkScrollableFrame(parent, fg_color="transparent")
    panel.pack(fill="both", expand=True, padx=14, pady=12)
    customtkinter.CTkLabel(panel, text="Plus开通状况", font=("Microsoft YaHei", 22, "bold")).pack(pady=(4, 10))
    policy = customtkinter.CTkFrame(panel)
    policy.pack(fill="x", pady=(0, 14))
    policy.grid_columnconfigure(1, weight=1)
    customtkinter.CTkLabel(policy, text="普通用户总提问次数", anchor="w").grid(row=0, column=0, padx=12, pady=8)
    limit = customtkinter.CTkEntry(policy, placeholder_text="填写非Plus用户的体验次数，0为无体验次数")
    limit.grid(row=0, column=1, columnspan=2, sticky="ew", padx=12, pady=8)
    customtkinter.CTkLabel(policy, text="Plus用户总提问次数", anchor="w").grid(row=1, column=0, padx=12, pady=8)
    plus_limit = customtkinter.CTkEntry(policy, placeholder_text="全体Plus用户统一额度；留空为未配置，0为无可用次数")
    plus_limit.grid(row=1, column=1, columnspan=2, sticky="ew", padx=12, pady=8)
    customtkinter.CTkLabel(policy, text="重置间隔", anchor="w").grid(row=2, column=0, padx=12, pady=8)
    interval = customtkinter.CTkEntry(policy, placeholder_text="填写正整数")
    interval.grid(row=2, column=1, sticky="ew", padx=12, pady=8)
    units = {"不自动重置": 0, "秒": 1, "分钟": 60, "小时": 3600, "天": 86400}
    unit = customtkinter.CTkOptionMenu(policy, values=list(units), width=120)
    unit.grid(row=2, column=2, padx=12, pady=8)
    customtkinter.CTkLabel(policy, text="首次重置时间", anchor="w").grid(row=3, column=0, padx=12, pady=8)
    anchor = customtkinter.CTkEntry(policy, placeholder_text="YYYY-MM-DD HH:MM:SS；留空则按当前时间加间隔")
    anchor.grid(row=3, column=1, columnspan=2, sticky="ew", padx=12, pady=8)
    customtkinter.CTkLabel(panel, text="个人使用Plus专享模型：普通用户扣体验额度，Plus用户扣Plus额度，每次1次；普通模型不扣。\n"
                          "群主为Plus时，所有群助手模型都扣群主Plus额度：@提问1次，自动判断3次。\n"
                          "Plus额度留空时不能使用；到期或取消后恢复普通额度，两类用量独立保留。\n"
                          "修改总次数不会清空用量；修改重置规则会开启新计数周期。\n"
                          "手机按本地规则离线计数，联网后上传用量；多设备离线仍属于软限额。",
                          wraplength=700, justify="left", text_color="gray").pack(fill="x", pady=(0, 10))
    status = customtkinter.CTkLabel(panel, text="", anchor="w", justify="left", wraplength=700)
    status.pack(fill="x", pady=(0, 10))
    users_panel = customtkinter.CTkFrame(panel, fg_color="transparent")
    users_panel.pack(fill="x", pady=8)

    payment = customtkinter.CTkFrame(panel)
    payment.pack(fill="x", before=status, pady=(0, 12))
    customtkinter.CTkLabel(payment, text="收款码", font=("Microsoft YaHei", 16, "bold")).pack(
        anchor="w", padx=12, pady=(10, 4))
    payment_status = customtkinter.CTkLabel(payment, text="", anchor="w", justify="left")
    payment_status.pack(fill="x", padx=12, pady=4)
    customtkinter.CTkLabel(payment, text="付款后由管理员核对并手动开通Plus，上传收款码不会自动开通会员。",
                          text_color="gray", wraplength=700, justify="left").pack(fill="x", padx=12, pady=4)

    def refresh_payment():
        try:
            offer = current_plus_offer()
            price = f"¥{offer['price']}" if offer["price"] is not None else "尚未设置"
            configured = os.path.isfile(PLUS_PAYMENT_CODE)
            payment_status.configure(text=f"订阅价格：{price}   ·   收款码：{'已配置' if configured else '未配置'}",
                                     text_color="gray")
        except (OSError, ValueError, TypeError):
            payment_status.configure(text="订阅信息读取失败，请检查plus_db.json；原数据未修改。", text_color="#FF9500")

    def edit_payment_price():
        try:
            previous = current_plus_offer()["price"]
        except (OSError, ValueError, TypeError):
            messagebox.showerror("价格读取失败", "请检查plus_db.json后重试。", parent=parent)
            return
        dialog = customtkinter.CTkToplevel(parent)
        dialog.title("设置Plus订阅价格")
        dialog.geometry("400x220")
        dialog.transient(parent)
        dialog.grab_set()
        customtkinter.CTkLabel(dialog, text="订阅价格（元）", font=("Microsoft YaHei", 16, "bold")).pack(pady=(18, 12))
        price = customtkinter.CTkEntry(dialog, placeholder_text="最多两位小数；留空取消价格设置", width=340)
        price.pack(padx=24, pady=8)
        if previous is not None:
            price.insert(0, previous)

        def save_price():
            try:
                save_plus_offer_price(price.get())
                dialog.destroy()
                refresh_payment()
            except (OSError, ValueError, TypeError) as exc:
                messagebox.showerror("价格保存失败", str(exc), parent=dialog)

        customtkinter.CTkButton(dialog, text="保存价格", command=save_price).pack(pady=12)

    def upload_payment_code():
        selected = filedialog.askopenfilename(parent=parent, title="选择Plus收款码",
            filetypes=[("收款码图片", "*.png *.jpg *.jpeg *.webp"), ("所有文件", "*.*")])
        if not selected:
            return
        try:
            with open(selected, "rb") as stream:
                raw = stream.read(PLUS_PAYMENT_MAX_BYTES + 1)
            save_plus_payment_code(raw)
            refresh_payment()
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("收款码保存失败", str(exc), parent=parent)

    def remove_payment_code():
        if not messagebox.askyesno("删除收款码", "删除后，用户将暂时无法查看订阅收款码。确定删除吗？", parent=parent):
            return
        try:
            delete_plus_payment_code()
            refresh_payment()
        except OSError:
            messagebox.showerror("删除失败", "收款码暂时无法删除，请稍后重试。", parent=parent)

    payment_actions = customtkinter.CTkFrame(payment, fg_color="transparent")
    payment_actions.pack(fill="x", padx=12, pady=(6, 12))
    customtkinter.CTkButton(payment_actions, text="设置价格", width=110, command=edit_payment_price).pack(side="left", padx=(0, 8))
    customtkinter.CTkButton(payment_actions, text="上传／更换收款码", command=upload_payment_code).pack(side="left", padx=(0, 8))
    customtkinter.CTkButton(payment_actions, text="删除收款码", width=110, fg_color="#B33333", command=remove_payment_code).pack(side="left")

    def revoke(phone):
        try:
            set_user_plus(phone, False)
            refresh_users()
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("Plus权限保存失败", str(exc), parent=parent)

    def duration_dialog(phone, nickname):
        dialog = customtkinter.CTkToplevel(parent)
        dialog.title("开通／续期Plus")
        dialog.geometry("420x290")
        dialog.transient(parent)
        dialog.grab_set()
        customtkinter.CTkLabel(dialog, text=f"{nickname}\n账号：{phone}",
                              font=("Microsoft YaHei", 15, "bold")).pack(pady=(18, 12))
        row = customtkinter.CTkFrame(dialog, fg_color="transparent")
        row.pack(fill="x", padx=24)
        amount = customtkinter.CTkEntry(row, placeholder_text="填写正整数时长", width=210)
        amount.pack(side="left", padx=(0, 12))
        periods = {"小时": 3600, "天": 86400, "周": 7 * 86400, "月": 30 * 86400}
        duration_unit = customtkinter.CTkOptionMenu(row, values=list(periods), width=100)
        duration_unit.set("天")
        duration_unit.pack(side="left")
        customtkinter.CTkLabel(dialog, text="1个月按30天计算；未到期续期会延长现有期限。\n"
                              "到期后恢复普通额度，原已用次数保留。",
                              text_color="gray", wraplength=370).pack(pady=14)

        def confirm():
            try:
                raw = amount.get().strip()
                if not raw.isascii() or not raw.isdigit() or int(raw) <= 0:
                    raise ValueError("开通时长请填写正整数")
                set_user_plus(phone, True, int(raw) * periods[duration_unit.get()])
                dialog.destroy()
                refresh_users()
            except (OSError, ValueError, TypeError, OverflowError) as exc:
                messagebox.showerror("Plus权限保存失败", str(exc), parent=dialog)

        actions = customtkinter.CTkFrame(dialog, fg_color="transparent")
        actions.pack(pady=(4, 16))
        customtkinter.CTkButton(actions, text="确认开通／续期", command=confirm).pack(side="left", padx=(0, 12))
        customtkinter.CTkButton(actions, text="取消", fg_color="gray", command=dialog.destroy).pack(side="left")

    def refresh_users():
        try:
            with DB_LOCK:
                store = load_plus_store()
                users, profiles = load_db(USER_DB), load_db(PROFILE_DB)
                now = time.time()
                rows = [(phone, plus_status_from_store(phone, store, now=now)) for phone in users]
        except (OSError, ValueError, TypeError):
            status.configure(text="Plus状态读取失败，请修复或恢复 plus_db.json；现有数据不会被覆盖。",
                             text_color="#FF9500")
            return
        for child in users_panel.winfo_children():
            child.destroy()
        total = store["free_question_limit"]
        paid_total = store.get("plus_question_limit")
        status.configure(text=f"每个周期：普通体验 {total if total is not None else '尚未设置'} 次；"
                              f"Plus统一额度 {paid_total if paid_total is not None else '尚未设置，请填写'} 次；"
                              f"共 {len(rows)} 个账号。",
                         text_color="gray")
        for phone, item in rows:
            row = customtkinter.CTkFrame(users_panel)
            row.pack(fill="x", pady=4)
            nickname = profiles.get(phone) or phone
            account = store["users"].get(phone, {})
            expiry = item.get("expires_at")
            expired = expiry is not None and expiry <= item["server_time"]
            text = f"{nickname}  ·  {phone}\n"
            if item["enabled"]:
                text += (f"Plus已开通 · 剩余 {max(0, paid_total - item['plus_used'])}/{paid_total} 次"
                         if paid_total is not None else "Plus已开通 · Plus额度尚未配置")
            elif expired:
                text += f"Plus已到期 · 本期已用 {item['used']} 次"
            elif account.get("enabled") and expiry is None:
                text += f"待设置Plus时长 · 本期已用 {item['used']} 次"
            else:
                text += f"未开通Plus · 本期已用 {item['used']} 次"
            text += f"\nPlus本期已用 {item['plus_used']} 次；普通体验已用 {item['used']} 次"
            if expiry is not None:
                text += "\n到期时间：" + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(expiry))
            window, _ = ai_runtime.quota_window(item, item["server_time"])
            group_units = account.get("group_usage", {}).get(window, {}).get("units", 0)
            text += f"\n本期群助手用量：{group_units} 次标准询问（计群主；自动判断每轮3次）"
            customtkinter.CTkLabel(row, text=text, anchor="w", justify="left", wraplength=420).pack(
                side="left", fill="x", expand=True, padx=12, pady=10)
            controls = customtkinter.CTkFrame(row, fg_color="transparent")
            controls.pack(side="right", padx=12, pady=8)
            customtkinter.CTkButton(controls, text="续期Plus" if item["enabled"] else "重新开通Plus" if expired else "开通Plus",
                width=100, fg_color="#258B4B", command=lambda p=phone, n=nickname: duration_dialog(p, n)).pack(side="left")
            if item["enabled"]:
                customtkinter.CTkButton(controls, text="取消Plus", width=100, fg_color="#B33333",
                    command=lambda p=phone: revoke(p)).pack(side="left", padx=(8, 0))

    def reload():
        try:
            store = load_plus_store()
            limit.delete(0, "end")
            if store["free_question_limit"] is not None:
                limit.insert(0, str(store["free_question_limit"]))
            plus_limit.delete(0, "end")
            if store.get("plus_question_limit") is not None:
                plus_limit.insert(0, str(store["plus_question_limit"]))
            period = store["reset_seconds"]
            label = next((label for label in ("天", "小时", "分钟") if period and period % units[label] == 0),
                         "秒" if period else "不自动重置")
            unit.set(label)
            interval.delete(0, "end")
            if period:
                interval.insert(0, str(period // units[label]))
            anchor.delete(0, "end")
            if store["reset_anchor"] is not None:
                anchor.insert(0, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(store["reset_anchor"])))
        except (OSError, ValueError, TypeError):
            pass
        refresh_users()

    def save_policy():
        try:
            raw = limit.get().strip()
            if not raw.isascii() or not raw.isdigit():
                raise ValueError("普通用户总次数请填写非负整数")
            paid_raw = plus_limit.get().strip()
            if paid_raw and (not paid_raw.isascii() or not paid_raw.isdigit()):
                raise ValueError("Plus总次数请填写非负整数，留空为未配置")
            multiplier = units[unit.get()]
            if multiplier:
                amount = interval.get().strip()
                if not amount.isascii() or not amount.isdigit() or int(amount) <= 0:
                    raise ValueError("重置间隔请填写正整数")
                period = int(amount) * multiplier
                raw_anchor = anchor.get().strip()
                first = (datetime.strptime(raw_anchor, "%Y-%m-%d %H:%M:%S").timestamp()
                         if raw_anchor else int(time.time()) + period)
            else:
                period, first = 0, None
            save_plus_policy(int(raw), period, first, plus_question_limit=int(paid_raw) if paid_raw else None)
            reload()
            messagebox.showinfo("已保存", "普通体验额度、Plus统一额度和重置规则已保存，手机联网后自动同步。", parent=parent)
        except (OSError, ValueError, TypeError, OverflowError) as exc:
            messagebox.showerror("规则保存失败", str(exc), parent=parent)

    actions = customtkinter.CTkFrame(panel, fg_color="transparent")
    actions.pack(fill="x", before=users_panel, pady=(0, 8))
    customtkinter.CTkButton(actions, text="保存次数与重置规则", command=save_policy).pack(side="left", padx=(0, 10))
    customtkinter.CTkButton(actions, text="刷新用户列表", command=refresh_users).pack(side="left")
    reload()
    refresh_payment()


# =====================================================================
# 【3. 管理员图形化终端】
# =====================================================================
# 注入可调用的业务后端而非导入启动模块；远程动作复用数据函数，不调用 Tk 按钮回调。
# globals() 是活动命名空间，随后定义的 perform_update_publication 也会被后台发布动作取得。
# 要让本地窗口和手机管理员都能执行一项操作，先把读写规则放在与控件无关的函数里，
# 再给远控配置动作、校验和权限。把函数放进全局字典本身不会自动生成管理接口。
remote_admin = install_remote_admin(app, globals())

customtkinter.set_appearance_mode("dark")
customtkinter.set_default_color_theme("blue")
root = customtkinter.CTk()
server_runtime.install_exception_hooks(runtime_logger, root=root)
root.title("⚙️ 基米talk - 中央控制台")
root.geometry("850x680")

# Tk 留在主线程，HTTP 为守护线程；当前没有窗口关闭时排空请求/发布任务的统一停机协议。
threading.Thread(target=run_flask, daemon=True).start()


# 只有一条 after 调度链，单次刷新异常后仍继续；根窗口销毁后停止重新调度。
def schedule_server_refresh(callback, interval):
    # 回调在 Tk 主线程同步执行，下一次从本次完成后再计时。不要在 callback 内另起同类
    # after 循环。新增耗时任务可参考 publish_update，让工作线程产出结果，由界面线程取回。
    """One Tk callback chain; a failed refresh must not permanently stop it."""
    def tick():
        try:
            callback()
        except Exception:
            runtime_logger.error("gui_refresh_failed", exc_info=True, extra={"jimi_event": "gui_refresh_failed"})
        finally:
            try:
                if root.winfo_exists():
                    root.after(interval, tick)
            except Exception:
                # The root interpreter can already be gone during shutdown.
                pass
    tick()

# 页面只创建一次，通过隐藏/显示切换，保留各页输入和当前选项。
def build_console_navigation(parent):
    # 分组决定一级按钮和二级菜单，页面名还用作下方 console_pages 的键。添加页面要同时
    # 登记唯一名称、创建业务控件并绑定事件。重命名时一起改引用，避免启动时查不到页面。
    groups = {
        "总览": ("服务器总览",),
        "内容与发布": ("强推全网公告", "视频库管理", "Oxygen 帖子", "功能管理", "功能开关", "更新发布"),
        "AI 与会员": ("AI 服务", "Plus开通状况"),
        "审查与运维": ("实时审查中心", "状态监测", "远程管理"),
    }
    bar = customtkinter.CTkFrame(parent, fg_color="transparent")
    bar.pack(fill="x", padx=12, pady=(10, 4))
    bar.grid_columnconfigure(0, weight=1)
    host = customtkinter.CTkFrame(parent)
    host.pack(fill="both", expand=True, padx=10, pady=(0, 10))
    host.grid_columnconfigure(0, weight=1)
    host.grid_rowconfigure(0, weight=1)
    pages = {name: customtkinter.CTkFrame(host, fg_color="transparent")
             for names in groups.values() for name in names}
    last_page = {group: names[0] for group, names in groups.items()}
    active = None

    def show_page(name):
        nonlocal active
        if name == active:
            return
        if active is not None:
            pages[active].grid_remove()
        pages[name].grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        active = name
        last_page[group_bar.get()] = name

    # 单页组隐藏下拉菜单。多页组根据控件请求宽度决定是否换行，系统字体或缩放变化时
    # 也能重新布局。这里会反复收到尺寸事件，避免每次触发都创建控件或读取数据库。
    def place_selector(_event=None):
        if len(groups[group_bar.get()]) == 1:
            selector.grid_remove()
            return
        stacked = bar.winfo_width() < group_bar.winfo_reqwidth() + selector.winfo_reqwidth() + 12
        selector.grid(row=1 if stacked else 0, column=0 if stacked else 1,
                      sticky="w" if stacked else "e", pady=(4 if stacked else 0, 0))

    def show_group(group):
        selector.configure(values=list(groups[group]))
        selector.set(last_page[group])
        place_selector()
        show_page(last_page[group])

    group_bar = customtkinter.CTkSegmentedButton(bar, values=list(groups), command=show_group)
    group_bar.grid(row=0, column=0, sticky="w")
    selector = customtkinter.CTkOptionMenu(bar, width=156, dynamic_resizing=False, command=show_page)
    group_bar.set("总览")
    show_group("总览")
    bar.bind("<Configure>", place_selector, add="+")
    return pages


console_pages = build_console_navigation(root)
tab_dashboard = console_pages["服务器总览"]
tab_monitor = console_pages["实时审查中心"]
tab_announce = console_pages["强推全网公告"]
tab_videodb = console_pages["视频库管理"]
tab_update = console_pages["更新发布"]
tab_compliance = console_pages["状态监测"]
tab_ai_services = console_pages["AI 服务"]
build_ai_services_tab(tab_ai_services)
tab_plus_status = console_pages["Plus开通状况"]
build_plus_status_tab(tab_plus_status)
tab_remote_admin = console_pages["远程管理"]
build_remote_admin_tab(tab_remote_admin, remote_admin)
build_functions_tab(console_pages["功能管理"], function_publisher)
build_feature_flags_tab(console_pages["功能开关"], feature_flags)
build_oxygen_admin(console_pages["Oxygen 帖子"], oxygen_feed)

# -----------------------------------------------------------
# 🌐 面板一：服务器总览 (带地理位置树状展示)
# -----------------------------------------------------------
server_status_label = customtkinter.CTkLabel(tab_dashboard, text="服务器正在启动 (端口: 5000)",
                                            font=("Arial", 18, "bold"), text_color="#34C759")
server_status_label.pack(pady=(20, 10))
customtkinter.CTkLabel(tab_dashboard, text=f"数据与更新密钥目录：{BASE_DIR}",
                       text_color="gray", wraplength=760).pack(pady=(0, 5))
stat_frame = customtkinter.CTkFrame(tab_dashboard, fg_color="transparent")
stat_frame.pack(pady=10)

user_row_frame = customtkinter.CTkFrame(stat_frame, fg_color="transparent")
user_row_frame.pack(pady=5)
lbl_user_count = customtkinter.CTkLabel(user_row_frame, text="注册用户总数：0", font=("Arial", 16))
lbl_user_count.pack(side="left", padx=(0, 10))


# 用户详情以定时刷新展示实时封禁状态，修改操作复用封禁业务函数。
def open_users_window():
    top = customtkinter.CTkToplevel(root)
    top.title("🗄️ 用户数据明细")
    top.geometry("600x650")
    top.transient(root)
    customtkinter.CTkLabel(top, text="全网注册用户", font=("Arial", 18, "bold"), text_color="#00E5FF").pack(pady=15)
    scroll = customtkinter.CTkScrollableFrame(top, fg_color="transparent")
    scroll.pack(fill="both", expand=True, padx=15, pady=10)
    status_rows = []

    def refresh_status():
        for phone, label, button in status_rows:
            try:
                ban = active_account_ban(phone)
                if ban:
                    deadline = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ban["until"]))
                    kind = "完全封禁" if ban.get("mode") == "full" else "聊天封禁"
                    label.configure(text=f"{kind} · 到期：{deadline}", text_color="#FF9500")
                    button.configure(state="normal")
                else:
                    label.configure(text="状态正常", text_color="#34C759")
                    button.configure(state="disabled")
            except (OSError, ValueError, TypeError, KeyError):
                label.configure(text="封禁数据读取失败，请检查 bans_db.json", text_color="#FF453A")
                button.configure(state="disabled")

    def unban(phone, nickname):
        if not messagebox.askyesno("解除封禁", f"确定立即解除 {nickname}（{phone}）的封禁吗？", parent=top):
            return
        try:
            release_account_ban(phone)
            refresh_status()
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("解除失败", str(exc), parent=top)

    def ban_dialog(phone, nickname):
        dialog = customtkinter.CTkToplevel(top)
        dialog.title("封禁账号")
        dialog.geometry("420x450")
        dialog.transient(top)
        dialog.grab_set()
        customtkinter.CTkLabel(dialog, text=f"封禁：{nickname}\n账号：{phone}",
                              font=("Microsoft YaHei", 15, "bold")).pack(pady=(18, 12))
        mode = customtkinter.CTkOptionMenu(dialog, values=["聊天封禁", "完全封禁"], width=320)
        mode.set("聊天封禁")
        mode.pack(pady=(0, 12))
        reason = customtkinter.CTkEntry(dialog, placeholder_text="封禁原因（留空记录为管理员手动封禁）", width=350)
        reason.pack(pady=(0, 12))
        row = customtkinter.CTkFrame(dialog, fg_color="transparent")
        row.pack(padx=24, fill="x")
        amount = customtkinter.CTkEntry(row, placeholder_text="填写正整数时长", width=190)
        amount.pack(side="left", padx=(0, 12))
        unit = customtkinter.CTkOptionMenu(row, values=["小时", "天", "星期", "月"], width=100)
        unit.set("天")
        unit.pack(side="left")
        customtkinter.CTkLabel(dialog, text="聊天封禁：仅限制聊天。完全封禁：仅可登录、申诉和注销账号。\n重复封禁重设类型和时长，月按自然月计算。\n到期自动恢复，也可以在用户卡片提前解封。",
                              font=("Microsoft YaHei", 12), text_color="#AAAAAA", wraplength=370).pack(pady=18)

        def confirm():
            try:
                deadline = account_ban_deadline(amount.get(), unit.get())
                end = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(deadline))
                if not messagebox.askyesno("确认封禁", f"{mode.get()} {nickname} 至 {end}（服务器时间）？", parent=dialog):
                    return
                set_account_ban(phone, amount.get(), unit.get(), mode="full" if mode.get() == "完全封禁" else "chat",
                                reason=reason.get().strip() or "管理员手动封禁")
                dialog.destroy()
                refresh_status()
            except (OSError, ValueError, TypeError, KeyError) as exc:
                messagebox.showerror("封禁失败", str(exc), parent=dialog)

        customtkinter.CTkButton(dialog, text="确认封禁", fg_color="#C93434", hover_color="#A82A2A",
                               command=confirm).pack(pady=8)

    def open_portrait(phone):
        try:
            operator = f"本机管理员（{getpass.getuser()}）"
            actor = {"nickname": operator, "username": operator, "id": "local-console", "session_id": "local-console"}
            view = remote_admin.portrait(phone, actor=actor)
        except (OSError, sqlite3.Error, ValueError, LookupError):
            messagebox.showerror("用户画像", "画像暂时无法读取，请稍后重试。", parent=top)
            return

        detail = customtkinter.CTkToplevel(top)
        detail.title("用户画像")
        detail.geometry("560x470")
        detail.transient(top)
        profile, user = view["portrait"], view["user"]
        customtkinter.CTkLabel(detail, text=f"{user['nickname']}（{user['phone']}）",
                               font=("Microsoft YaHei", 16, "bold")).pack(pady=(16, 2))

        def stamp(value):
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value / 1000)) if value else "—"

        customtkinter.CTkLabel(detail, text=f"最近同步：{stamp(profile['synced_at'])}　画像版本：{profile['version']}").pack()
        if not profile["labels"]:
            customtkinter.CTkLabel(detail, text="尚未生成画像").pack(pady=24)
            return

        customtkinter.CTkLabel(detail, text="兴趣介绍", anchor="w",
                               font=("Microsoft YaHei", 14, "bold")).pack(fill="x", padx=18, pady=(10, 0))
        customtkinter.CTkLabel(detail, text=view["interest_summary"], wraplength=510, justify="left",
                               anchor="w").pack(fill="x", padx=18)
        body = customtkinter.CTkScrollableFrame(detail, label_text="兴趣")
        order = customtkinter.CTkOptionMenu(detail, values=["分数从高到低", "分数从低到高"], width=140)
        order.pack(anchor="e", padx=18, pady=(8, 4))
        body.pack(fill="both", expand=True, padx=18, pady=(0, 14))
        states = {"active": "有效", "zero": "已归零", "learning": "学习中"}

        def render_labels(direction):
            for child in body.winfo_children():
                child.destroy()
            for row in sorted(profile["labels"], key=lambda row: row["score"], reverse=direction == "分数从高到低"):
                label = PORTRAIT_LABELS[row["label"]]
                if parent := DETAIL_PARENTS.get(row["label"]):
                    label = f"{BASE_LABELS[parent]} · {label}"
                text = f"{label}　{row['score']} 分　{states[row['state']]}　{stamp(row['updated_at'])}"
                customtkinter.CTkLabel(body, text=text, anchor="w").pack(fill="x", padx=5, pady=1)

        order.configure(command=render_labels)
        render_labels(order.get())

    def render_users():
        status_rows.clear()
        for child in scroll.winfo_children():
            child.destroy()
        users, profiles = load_db(USER_DB), load_db(PROFILE_DB)
        uids = load_db(UID_DB).get("accounts", {})
        for phone, pwd in users.items():
            nickname = profiles.get(phone, phone)
            card = customtkinter.CTkFrame(scroll, fg_color="#1E1E1E", corner_radius=10)
            card.pack(fill="x", pady=6)
            customtkinter.CTkLabel(card, text=f"👤 {nickname} | UID：{uids.get(phone, '待分配')} | 📱 {phone}",
                                   text_color="#FFFFFF", font=("Microsoft YaHei", 14, "bold"),
                                   anchor="w", wraplength=490).pack(padx=15, pady=(8, 0), fill="x")
            customtkinter.CTkLabel(card, text=f"🔑 密码: {pwd}", text_color="#34C759", font=("Arial", 12), anchor="w").pack(
                padx=15, pady=(2, 8), fill="x")
            status = customtkinter.CTkLabel(card, text="", font=("Microsoft YaHei", 12), anchor="w")
            status.pack(padx=15, fill="x")
            actions = customtkinter.CTkFrame(card, fg_color="transparent")
            actions.pack(padx=15, pady=(5, 12), fill="x")
            customtkinter.CTkButton(actions, text="封禁 / 调整时长", width=140, fg_color="#C93434",
                                   command=lambda p=phone, n=nickname: ban_dialog(p, n)).pack(side="left", padx=(0, 10))
            release = customtkinter.CTkButton(actions, text="解除封禁", width=110,
                                              command=lambda p=phone, n=nickname: unban(p, n))
            release.pack(side="left")
            customtkinter.CTkButton(actions, text="用户画像", width=110,
                                   command=lambda p=phone: open_portrait(p)).pack(side="left", padx=(10, 0))
            status_rows.append((phone, status, release))
        refresh_status()

    customtkinter.CTkButton(top, text="刷新用户列表", command=render_users).pack(pady=(0, 12))
    render_users()

    def tick():
        if top.winfo_exists():
            refresh_status()
            root.after(1000, tick)

    root.after(1000, tick)


# 反馈独立窗口复用同一服务实例，避免维护第二份反馈数据。
def open_feedback_window():
    from jimi_feedback_admin import open_window
    open_window(root, feedback_service)


# 本地审核窗口按申诉事件标识提交决定，后端再次判断是否仍为待审核。
def open_ban_appeals_window():
    from tkinter import Listbox

    top = customtkinter.CTkToplevel(root)
    top.title("封禁申述")
    top.geometry("680x620")
    top.minsize(520, 520)
    top.transient(root)
    labels = {"pending": "待处理", "approved": "已同意", "rejected": "未同意", "expired": "已失效"}
    visible = []
    selected_id = None

    def stamp(value):
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(value)) if value else "—"

    toolbar = customtkinter.CTkFrame(top, fg_color="transparent")
    toolbar.pack(fill="x", padx=16, pady=(16, 8))
    tabs = customtkinter.CTkSegmentedButton(toolbar, values=["待处理", "处理记录"], command=lambda _: refresh())
    tabs.pack(side="left")
    tabs.set("待处理")
    customtkinter.CTkButton(toolbar, text="刷新", width=70, command=lambda: refresh()).pack(side="right")
    count = customtkinter.CTkLabel(toolbar, text="")
    count.pack(side="right", padx=12)

    list_frame = customtkinter.CTkFrame(top)
    list_frame.pack(fill="x", padx=16)
    listing = Listbox(list_frame, height=5, exportselection=False, activestyle="none", relief="flat",
                      bg="#252525", fg="#EEEEEE", selectbackground="#246EAA", selectforeground="white")
    scrollbar = customtkinter.CTkScrollbar(list_frame, command=listing.yview)
    scrollbar.pack(side="right", fill="y")
    listing.configure(yscrollcommand=scrollbar.set)
    listing.pack(fill="both", expand=True, padx=4, pady=4)
    details = customtkinter.CTkTextbox(top, wrap="word", height=150)
    details.pack(fill="both", expand=True, padx=16, pady=10)
    customtkinter.CTkLabel(top, text="处理理由（申请人可见）", anchor="w").pack(fill="x", padx=16)
    editor = customtkinter.CTkTextbox(top, height=75, wrap="word")
    editor.pack(fill="x", padx=16, pady=(2, 8))
    actions = customtkinter.CTkFrame(top, fg_color="transparent")
    actions.pack(fill="x", padx=16, pady=(0, 16))
    approve = customtkinter.CTkButton(actions, text="同意", fg_color="#258B4B", command=lambda: decide("approved"))
    approve.pack(side="left")
    reject = customtkinter.CTkButton(actions, text="不同意", fg_color="#B43C3C", command=lambda: decide("rejected"))
    reject.pack(side="left", padx=8)

    def selected():
        index = listing.curselection()
        return visible[index[0]] if index and index[0] < len(visible) else None

    def show_selected(_=None):
        nonlocal selected_id
        item = selected()
        active = bool(item and item["status"] == "pending")
        new_id = item["id"] if item else None
        if new_id != selected_id or not active:
            editor.configure(state="normal")
            editor.delete("1.0", "end")
        selected_id = new_id
        state = "normal" if active else "disabled"
        for control in (editor, approve, reject):
            control.configure(state=state)
        if item:
            mode = "完全封禁" if item.get("mode") == "full" else "聊天封禁"
            text = (f"账号 {item['phone']}  ·  {mode}  ·  {labels.get(item['status'], '未知状态')}\n"
                    f"解封时间：{stamp(item.get('until'))}\n封禁原因：{item.get('ban_reason') or '未填写'}\n\n"
                    f"申诉时间：{stamp(item.get('submitted_at'))}\n申诉理由：{item['reason']}")
            if item.get("reviewed_at"):
                text += f"\n\n处理时间：{stamp(item['reviewed_at'])}\n处理理由：{item.get('decision_reason') or '—'}"
            elif item["status"] == "expired":
                text += "\n\n这条申诉对应的封禁已失效。"
        else:
            text = "暂无待处理申诉。" if tabs.get() == "待处理" else "暂无处理记录。"
        details.configure(state="normal")
        details.delete("1.0", "end")
        details.insert("1.0", text)
        details.configure(state="disabled")

    def refresh():
        try:
            records = list_ban_appeals()
        except (OSError, ValueError, TypeError, KeyError) as exc:
            messagebox.showerror("无法读取申诉", str(exc), parent=top)
            return
        pending = tabs.get() == "待处理"
        visible[:] = [item for item in records if (item["status"] == "pending") == pending]
        listing.delete(0, "end")
        for item in visible:
            listing.insert("end", f"  {item['phone']}    {stamp(item.get('submitted_at'))}    {labels.get(item['status'], '未知状态')}")
        if visible:
            index = next((i for i, item in enumerate(visible) if item["id"] == selected_id), 0)
            listing.selection_set(index)
            listing.see(index)
        count.configure(text=f"{len(visible)} 条")
        show_selected()

    def decide(decision):
        item = selected()
        if not item or item["status"] != "pending" or item["id"] != selected_id:
            return
        reason = editor.get("1.0", "end").strip()
        if not reason:
            messagebox.showwarning("请填写处理理由", "请先写明理由，再提交审核决定。", parent=top)
            editor.focus_set()
            return
        try:
            review_ban_appeal(item["id"], decision, reason)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            messagebox.showerror("处理失败", str(exc), parent=top)
            refresh()
            return
        refresh()
        result = "已同意申诉并解除封禁" if decision == "approved" else "已拒绝申诉，原封禁继续生效"
        messagebox.showinfo("处理完成", f"账号 {item['phone']}：{result}。", parent=top)

    listing.bind("<<ListboxSelect>>", show_selected)
    refresh()


# 规则编辑与审查记录查看共用后端校验，删除记录和修改规则是不同操作。
def open_moderation_window():
    try:
        with DB_LOCK:
            rules = load_moderation_rules()
    except (OSError, ValueError, TypeError) as exc:
        messagebox.showerror("无法读取审核配置", f"请先修复 moderation_rules.json，现有文件不会被覆盖。\n{exc}", parent=root)
        return
    top = customtkinter.CTkToplevel(root)
    top.title("违禁词与封禁管理")
    top.geometry("820x820")
    top.minsize(640, 560)
    top.transient(root)
    customtkinter.CTkLabel(top, text="服务端消息审核", font=("Microsoft YaHei", 22, "bold")).pack(pady=(16, 6))
    customtkinter.CTkLabel(top, text="三个词库、四级处理规则。命中即拒绝发布；同时命中按最高级处理。\n每行一个词，支持全半角及大小写统一，不使用正则。空词库不检测该级别。",
                          wraplength=730, justify="left").pack(padx=20, pady=(0, 10))
    footer = customtkinter.CTkFrame(top, fg_color="transparent")
    footer.pack(side="bottom", fill="x", padx=18, pady=12)
    body = customtkinter.CTkScrollableFrame(top)
    body.pack(fill="both", expand=True, padx=16)
    editors = {}
    titles = {"light": "1 · 轻度违禁：拒绝发送并警告", "repeated": "2 · 多次轻度违规：自动封禁",
              "medium": "3 · 中度违禁：立即封禁", "severe": "4 · 严重违禁：立即封禁"}
    for level in ("light", "repeated", "medium", "severe"):
        rule = rules[level]
        box = customtkinter.CTkFrame(body)
        box.pack(fill="x", padx=8, pady=8)
        customtkinter.CTkLabel(box, text=titles[level], font=("Microsoft YaHei", 16, "bold"),
                              anchor="w").pack(fill="x", padx=14, pady=(12, 8))
        fields = {}
        if level != "repeated":
            words = customtkinter.CTkTextbox(box, height=105)
            words.insert("1.0", "\n".join(rule["words"]))
            words.pack(fill="x", padx=14, pady=5)
            fields["words"] = words
        else:
            customtkinter.CTkLabel(box, text="轻度违规累计达到以下次数时封禁。次数跨重启保留，处罚后从 0 重新计数。",
                                  wraplength=620, justify="left").pack(anchor="w", padx=14)
            threshold = customtkinter.CTkEntry(box, placeholder_text="累计次数", width=180)
            threshold.insert(0, str(rule["threshold"]))
            threshold.pack(anchor="w", padx=14, pady=8)
            fields["threshold"] = threshold
        customtkinter.CTkLabel(box, text="用户弹窗提示内容（管理员填写）", anchor="w").pack(fill="x", padx=14)
        notice = customtkinter.CTkTextbox(box, height=80)
        notice.insert("1.0", rule["message"])
        notice.pack(fill="x", padx=14, pady=(4, 10))
        fields["message"] = notice
        if level != "light":
            row = customtkinter.CTkFrame(box, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=(0, 12))
            customtkinter.CTkLabel(row, text="封禁时长").pack(side="left", padx=(0, 8))
            amount = customtkinter.CTkEntry(row, width=95)
            amount.insert(0, str(rule["amount"]))
            amount.pack(side="left", padx=(0, 8))
            unit = customtkinter.CTkOptionMenu(row, values=["小时", "天", "星期", "月"], width=90)
            unit.set(rule["unit"])
            unit.pack(side="left", padx=(0, 8))
            mode = customtkinter.CTkOptionMenu(row, values=["聊天封禁", "完全封禁"], width=120)
            mode.set("完全封禁" if rule["mode"] == "full" else "聊天封禁")
            mode.pack(side="left")
            fields.update(amount=amount, unit=unit, mode=mode)
        editors[level] = fields
    records_box = customtkinter.CTkFrame(body)
    records_box.pack(fill="x", padx=8, pady=8)
    customtkinter.CTkLabel(records_box, text="5 · 封禁及违规记录", font=("Microsoft YaHei", 16, "bold")).pack(pady=12)
    query = customtkinter.CTkEntry(records_box, placeholder_text="筛选账号、UID、昵称或原因")
    query.pack(fill="x", padx=14, pady=5)
    history = customtkinter.CTkTextbox(records_box, height=320, wrap="word")
    history.pack(fill="x", padx=14, pady=10)
    displayed_records = []
    delete_number = customtkinter.CTkEntry(records_box, placeholder_text="输入记录编号，多个编号用逗号分隔")
    delete_number.pack(fill="x", padx=14, pady=5)

    def refresh_records():
        try:
            with DB_LOCK:
                bans = load_account_bans()
                profiles = load_db(PROFILE_DB)
            rows = []
            needle = query.get().strip().casefold()
            for phone, record in bans.items():
                for index, item in enumerate(record.get("history", [])):
                    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(item["at"]))
                    line = f"[{stamp}] {profiles.get(phone, phone)} · {phone} · UID {record.get('uid', '')}\n"
                    line += f"{item.get('action', '')} / {item.get('source', '')}\n原因：{item.get('reason', '')}"
                    if item.get("until"):
                        end = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(item["until"]))
                        line += f"\n{'完全封禁' if item.get('mode') == 'full' else '聊天封禁'} · 解封时间：{end}"
                    line += f"\n当前轻度累计：{record.get('moderation', {}).get('light_count', 0)} 次"
                    if not needle or needle in line.casefold():
                        rows.append((item["at"], line, phone, index, dict(item)))
            rows.sort(key=lambda row: row[0], reverse=True)
            displayed_records[:] = [(phone, index, item) for _, _, phone, index, item in rows[:500]]
            text = f"匹配 {len(rows)} 条，显示最近 500 条。可按编号删除历史，不影响当前封禁和违规累计。\n\n"
            text += "\n\n".join(f"【编号 {number}】\n{row[1]}" for number, row in enumerate(rows[:500], 1)) or "暂无记录"
            history.configure(state="normal")
            history.delete("1.0", "end")
            history.insert("1.0", text)
            history.configure(state="disabled")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            displayed_records.clear()
            messagebox.showerror("记录读取失败", str(exc), parent=top)

    def delete_records():
        try:
            numbers = {int(value.strip()) for value in delete_number.get().replace("，", ",").split(",")}
            if not numbers or any(n < 1 or n > len(displayed_records) for n in numbers):
                raise ValueError("请输入当前列表中的有效记录编号")
            selected = [displayed_records[n - 1] for n in sorted(numbers)]
            if not messagebox.askyesno("删除历史记录", f"确定删除选中的 {len(selected)} 条记录？\n不会解除封禁或清零违规次数。删除前会保存备份。", parent=top):
                return
            with DB_LOCK:
                bans = load_account_bans()
                for phone, index, item in selected:
                    records = bans.get(phone, {}).get("history", [])
                    if index >= len(records) or records[index] != item:
                        raise ValueError("记录已变化，请刷新列表后重新选择")
                backup = BAN_DB + f".history-backup-{time.time_ns()}.json"
                save_db(backup, bans)
                for phone, index, _ in sorted(selected, key=lambda row: row[1], reverse=True):
                    del bans[phone]["history"][index]
                save_db(BAN_DB, bans)
            delete_number.delete(0, "end")
            refresh_records()
            messagebox.showinfo("已删除", f"历史记录已删除，当前封禁和违规累计未改变。\n可从备份恢复：\n{backup}", parent=top)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            messagebox.showerror("删除失败", str(exc), parent=top)

    def delete_all_records():
        if not messagebox.askyesno("全部删除历史记录",
                "确定删除所有账号的封禁、违规及手动解禁历史记录？\n包括筛选结果以外和未显示的旧记录。\n当前封禁和违规累计次数保持不变，删除前会保存备份。", parent=top):
            return
        try:
            with DB_LOCK:
                bans = load_account_bans()
                for record in bans.values():
                    if not isinstance(record, dict) or not isinstance(record.get("history", []), list):
                        raise ValueError("历史记录格式错误，请检查或恢复备份")
                count = sum(len(record.get("history", [])) for record in bans.values())
                if not count:
                    messagebox.showinfo("暂无记录", "没有可删除的历史记录。", parent=top)
                    return
                backup = BAN_DB + f".history-backup-{time.time_ns()}.json"
                save_db(backup, bans)
                for record in bans.values():
                    if "history" in record:
                        record["history"] = []
                save_db(BAN_DB, bans)
            query.delete(0, "end")
            delete_number.delete(0, "end")
            refresh_records()
            messagebox.showinfo("已全部删除", f"已删除 {count} 条历史记录。\n当前封禁和违规累计未改变。\n可从备份恢复：\n{backup}", parent=top)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            messagebox.showerror("删除失败", str(exc), parent=top)

    def save_rules():
        try:
            value = {}
            for level, fields in editors.items():
                item = {"message": fields["message"].get("1.0", "end-1c")}
                if "words" in fields:
                    item["words"] = fields["words"].get("1.0", "end-1c").splitlines()
                if "threshold" in fields:
                    item["threshold"] = fields["threshold"].get()
                if "amount" in fields:
                    item.update(amount=fields["amount"].get(), unit=fields["unit"].get(),
                                mode="full" if fields["mode"].get() == "完全封禁" else "chat")
                value[level] = item
            validated = validate_moderation_rules(value)
            with DB_LOCK:
                save_db(MODERATION_CONFIG, validated)
            messagebox.showinfo("已保存", "新规则立即生效，无需重启。已生效的封禁不会被修改。", parent=top)
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("保存失败", str(exc), parent=top)

    customtkinter.CTkButton(records_box, text="查询 / 刷新记录", command=refresh_records).pack(pady=(0, 12))
    customtkinter.CTkButton(records_box, text="删除指定编号的记录", command=delete_records).pack(pady=(0, 12))
    customtkinter.CTkButton(records_box, text="一键全部删除历史记录", command=delete_all_records,
                           fg_color="#C84444", hover_color="#AB3333").pack(pady=(0, 12))
    customtkinter.CTkButton(footer, text="保存全部规则", command=save_rules, height=38).pack(side="left", padx=6)
    customtkinter.CTkButton(footer, text="账号手动封禁 / 解封", command=open_users_window, height=38).pack(side="right", padx=6)
    refresh_records()


# 历史导出包含账号密码和聊天正文，是敏感数据副本；保存位置目前由 BASE_DIR 决定。
def export_to_txt():
    try:
        txt_filename = os.path.join(BASE_DIR, "基米talk_数据备份.txt")
        with open(txt_filename, "w", encoding="utf-8") as f:
            f.write(
                "=========================================\n      基米talk 服务器数据备份\n=========================================\n\n")
            f.write("【一】 注册用户账号与密码\n" + "-" * 40 + "\n")
            users = load_db(USER_DB)
            profiles = load_db(PROFILE_DB)
            if not users:
                f.write("暂无用户注册。\n")
            else:
                for phone, pwd in users.items():
                    nickname = profiles.get(phone, phone)
                    f.write(f"昵称: {nickname} \t|\t 账号: {phone} \t|\t 密码: {pwd}\n")
            f.write("\n\n【二】 全网聊天历史记录\n" + "-" * 40 + "\n")
            chats = load_db(CHAT_DB)
            if not chats:
                f.write("暂无聊天记录。\n")
            else:
                for room_id, messages in chats.items():
                    f.write(f"\n>>> 聊天室: {monitor_room_title(room_id)} [{room_id}] <<<\n")
                    for m in messages:
                        n_sender = monitor_sender_name(m, profiles)
                        content_type = str(m.get("type") or m.get("content_type") or "text")
                        if content_type == "image":
                            body = f"[图片] {m.get('media_url', '')}"
                        elif content_type == "share" and isinstance(m.get("share_data"), dict):
                            shared = m["share_data"]
                            body = f"[分享] {shared.get('title', '')}: {shared.get('content', m.get('msg', ''))}"
                        else:
                            body = str(m.get("msg") or "")
                        f.write(f"[{m.get('time')}] {n_sender} 说: {body}\n")
        messagebox.showinfo("备份成功", f"数据已成功导出！\n文件保存在：{txt_filename}")
    except Exception as e:
        messagebox.showerror("备份失败", f"导出数据时发生错误：\n{e}")


view_users_btn = customtkinter.CTkButton(user_row_frame, text="👁️ 查看详情", width=90, height=28,
                                         command=open_users_window).pack(side="left")
moderation_actions = customtkinter.CTkFrame(tab_dashboard, fg_color="transparent")
moderation_actions.pack(pady=6)
customtkinter.CTkButton(moderation_actions, text="违禁词与封禁管理", command=open_moderation_window,
                       height=34).pack(side="left", padx=4)
customtkinter.CTkButton(moderation_actions, text="封禁申述", command=open_ban_appeals_window,
                       height=34).pack(side="left", padx=4)
customtkinter.CTkButton(moderation_actions, text="意见与反馈", command=open_feedback_window,
                       height=34).pack(side="left", padx=4)
export_txt_btn = customtkinter.CTkButton(user_row_frame, text="💾 导出记事本", width=110, height=28, fg_color="#FF9500",
                                         hover_color="#D97D00", command=export_to_txt).pack(side="left", padx=(10, 0))

lbl_chat_count = customtkinter.CTkLabel(stat_frame, text="聊天房间总数：0", font=("Arial", 16))
lbl_chat_count.pack(pady=5)
lbl_online_count = customtkinter.CTkLabel(stat_frame, text="🟢 当前在线人数：0", font=("Arial", 16, "bold"),
                                          text_color="#00E5FF")
lbl_online_count.pack(pady=(15, 5))

online_users_textbox = customtkinter.CTkTextbox(stat_frame, width=720, height=220, font=("Microsoft YaHei", 14),
                                                fg_color="#1E1E1E", text_color="#34C759")
online_users_textbox.pack(pady=5)
online_users_textbox.configure(state="disabled")
dashboard_chat_count = 0


# 在线缓存过期后移除；视图统计不删除用户或聊天历史。
def refresh_dashboard():
    server_status_label.configure(
        text="✅ 服务器正在运行 (端口: 5000)" if server_http_state == "running"
        else "服务器已停止，请检查 logs/server.log 后重启",
        text_color="#34C759" if server_http_state == "running" else "#FF453A",
    )
    users = load_db(USER_DB)
    lbl_user_count.configure(text=f"注册用户总数：{len(users)} 人")
    lbl_chat_count.configure(text=f"活跃聊天室数：{dashboard_chat_count} 个")
    current_time = time.time()
    with DB_LOCK:
        for phone, last_time in tuple(online_users_map.items()):
            if current_time - last_time > 300:
                online_users_map.pop(phone, None)
        active_list = [phone for phone, last_time in online_users_map.items() if current_time - last_time < ONLINE_TIMEOUT]
    lbl_online_count.configure(text=f"🟢 当前在线活跃：{len(active_list)} 人")

    profiles = load_db(PROFILE_DB)
    online_users_textbox.configure(state="normal")
    online_users_textbox.delete("0.0", "end")
    if active_list:
        display_lines = []
        for p in active_list:
            nick = profiles.get(p, p)
            loc = user_locations_map.get(p, {})
            ip = loc.get("ip", "等待核验...")
            ssid = loc.get("ssid", "等待...")
            address = loc.get("address", "等待指令触发采集...")
            pub_ip = loc.get("public_ip", "")

            display_lines.append(f"👤 {nick} (账号: {p})")
            display_lines.append(f"    ├─ 🛜 内网环境: {ip} (WiFi: {ssid})")
            pub_ip_str = f" (公网: {pub_ip})" if pub_ip and pub_ip != "未获取" else ""
            display_lines.append(f"    └─ 📍 定位数据: {address}{pub_ip_str}")
            display_lines.append("")

        online_users_textbox.insert("end", "\n".join(display_lines))
    else:
        online_users_textbox.insert("end", "暂无活跃用户")
    online_users_textbox.configure(state="disabled")


schedule_server_refresh(refresh_dashboard, 2000)

# -----------------------------------------------------------
# 👁️ 面板二：实时审查中心 (满血恢复)
# -----------------------------------------------------------
monitor_layout = customtkinter.CTkFrame(tab_monitor, fg_color="transparent")
monitor_layout.pack(fill="both", expand=True, padx=10, pady=10)
room_list_frame = customtkinter.CTkScrollableFrame(monitor_layout, width=200, corner_radius=10)
room_list_frame.pack(side="left", fill="y", padx=(0, 10))
customtkinter.CTkLabel(room_list_frame, text="📡 活跃会话节点", font=("Arial", 14, "bold")).pack(pady=10)
monitor_right_pane = customtkinter.CTkFrame(monitor_layout, fg_color="transparent")
monitor_right_pane.pack(side="right", fill="both", expand=True)
monitor_header = customtkinter.CTkFrame(monitor_right_pane, fg_color="transparent")
monitor_header.pack(fill="x", pady=(0, 5))
customtkinter.CTkLabel(monitor_header, text="👁️ 实时内容", font=("Arial", 14, "bold")).pack(side="left")
monitor_textbox = customtkinter.CTkTextbox(monitor_right_pane, font=("Microsoft YaHei", 14), wrap="word",
                                           fg_color="#1E1E1E", text_color="#00E5FF")
monitor_textbox.pack(fill="both", expand=True)
monitor_textbox.configure(state="disabled")

active_monitor_room = None
last_monitor_count = 0
monitor_image_refs = []
monitor_rendered_count = 0
monitor_hidden_before = 0
room_widgets = {}
room_empty_label = None
MONITOR_MESSAGE_LIMIT = 200
MONITOR_IMAGE_LIMIT = 24
MONITOR_IMAGE_MAX_PIXELS = 16_000_000


# 房间标题仅用于显示，私聊和群聊的原始存储键保持不变。
def monitor_room_title(room_id, profiles=None, groups=None):
    """把数据库房间编号转换为管理员可读的群名或双方昵称。"""
    profiles = profiles if profiles is not None else load_db(PROFILE_DB)
    if str(room_id).startswith("group:"):
        group_id = str(room_id).split(":", 1)[1]
        groups = groups if groups is not None else load_db(GROUP_DB)
        group = groups.get(group_id, {})
        group_name = str(group.get("name") or "群聊")
        return f"👥 {group_name}（{len(group.get('members', []))} 人）"
    try:
        phone_1, phone_2 = str(room_id).split("_", 1)
        name_1 = profiles.get(phone_1, phone_1)
        name_2 = profiles.get(phone_2, phone_2)
        return f"👤 {name_1} ↔ {name_2}"
    except ValueError:
        return str(room_id)


# 优先使用当前昵称显示，消息记录中的历史名称仅作为回退。
def monitor_sender_name(message, profiles=None):
    """优先显示实时昵称，兼容旧消息和小基米的特殊账号。"""
    sender = str(message.get("sender") or "未知用户")
    if sender == JIMI_AI_ID:
        return JIMI_AI_NAME
    profiles = profiles if profiles is not None else load_db(PROFILE_DB)
    return str(profiles.get(sender) or message.get("sender_name") or sender)


# 仅允许已知媒体 URL 映射到本地媒体目录，管理端不主动下载远程图片。
def local_chat_image_path(media_url):
    """只允许监控窗口读取本服务端媒体目录内的图片。"""
    path = unquote(urlparse(str(media_url or "")).path)
    prefix = "/api/media/"
    if not path.startswith(prefix):
        return ""
    filename = os.path.basename(path[len(prefix):])
    if not filename:
        return ""
    media_root = os.path.abspath(MEDIA_DIR)
    candidate = os.path.abspath(os.path.join(media_root, filename))
    try:
        if os.path.commonpath([media_root, candidate]) != media_root:
            return ""
    except ValueError:
        return ""
    return candidate if os.path.isfile(candidate) else ""


# 限制预览像素并生成缩略图，保留 Tk 图片引用以免界面被垃圾回收清空。
def insert_monitor_image(message):
    """在 CTkTextbox 的底层 Text 中显示图片缩略图，并保留引用避免被回收。"""
    image_path = local_chat_image_path(message.get("media_url"))
    if not image_path:
        monitor_textbox.insert("end", f"🖼️ [图片不可用] {message.get('media_url', '')}\n\n")
        return
    try:
        with Image.open(image_path) as opened:
            if opened.width * opened.height > MONITOR_IMAGE_MAX_PIXELS:
                monitor_textbox.insert("end", "🖼️ [大尺寸图片，预览已跳过，原图仍保留]\n\n")
                return
            opened.draft("RGB", (360, 240))
            opened.thumbnail((360, 240), Image.Resampling.LANCZOS)
            with ImageOps.exif_transpose(opened) as oriented:
                with oriented.convert("RGB") as preview:
                    photo = ImageTk.PhotoImage(preview)
        monitor_image_refs.append(photo)
        monitor_textbox.insert("end", "🖼️ 图片消息\n")
        monitor_textbox._textbox.image_create("end", image=photo, padx=4, pady=6)
        monitor_textbox.insert("end", "\n\n")
    except Exception as exc:
        monitor_textbox.insert("end", f"🖼️ [图片读取失败] {exc}\n\n")


# 正文和分享预览截断只影响控件显示，完整原文仍在聊天数据库中。
def insert_monitor_message(message, profiles=None, *, allow_image=True):
    sender_name = monitor_sender_name(message, profiles)
    sender_phone = str(message.get("sender") or "")
    account_suffix = "" if sender_phone == JIMI_AI_ID else f" · {sender_phone}"
    monitor_textbox.insert(
        "end", f"[{message.get('time', '')}] 👤 {sender_name}{account_suffix}\n"
    )
    content_type = str(message.get("type") or message.get("content_type") or "text")
    if content_type == "image":
        if allow_image:
            insert_monitor_image(message)
        else:
            monitor_textbox.insert("end", "🖼️ [图片消息，原图保留在服务端]\n\n")
    elif content_type == "share" and isinstance(message.get("share_data"), dict):
        shared = message["share_data"]
        title = str(shared.get("title") or "分享内容")
        content = str(shared.get("content") or message.get("msg") or "")
        title = title[:200]
        if len(content) > 12000:
            content = content[:12000] + "\n[预览已截断，完整内容可导出]"
        monitor_textbox.insert("end", f"📎 {title}\n> {content}\n\n")
    else:
        content = str(message.get("msg") or "")
        if len(content) > 12000:
            content = content[:12000] + "\n[预览已截断，完整内容可导出]"
        monitor_textbox.insert("end", f"> {content}\n\n")


# 窗口最多保留最近消息和有限缩略图；清理的是控件及引用，不是持久化聊天。
def render_monitor_window(messages, start=0):
    """Bound only the Tk view; never remove records or images from storage."""
    global monitor_rendered_count
    # 窗口同时受三个位置限制，即本次指定的起点、用户已隐藏的范围和最多渲染的条数。
    # 先取三者中最靠后的下标，再从可见消息中选最近几张图。消息条数和缩略图数量分别受限。
    start = max(int(start), monitor_hidden_before, len(messages) - MONITOR_MESSAGE_LIMIT, 0)
    visible = messages[start:]
    image_indexes = [i for i, message in enumerate(visible)
                     if str(message.get("type") or message.get("content_type") or "text") == "image"]
    preview_indexes = set(image_indexes[-MONITOR_IMAGE_LIMIT:])
    monitor_textbox.configure(state="normal")
    try:
        monitor_textbox.delete("0.0", "end")
        monitor_image_refs.clear()
        monitor_textbox.insert("end", f"=== 正在监听：{monitor_room_title(active_monitor_room)} ===\n"
                               f"[显示最近 {len(visible)} 条；完整记录可导出]\n\n")
        profiles = load_db(PROFILE_DB)
        for index, message in enumerate(visible):
            insert_monitor_message(message, profiles, allow_image=index in preview_indexes)
        monitor_rendered_count = len(visible)
        monitor_textbox.see("end")
    finally:
        monitor_textbox.configure(state="disabled")


# 切换房间时重置视图游标和图片引用，避免串用上一个房间的显示状态。
def select_room_to_monitor(room_id):
    global active_monitor_room, last_monitor_count, monitor_rendered_count, monitor_hidden_before
    active_monitor_room = room_id
    last_monitor_count = 0
    monitor_rendered_count = 0
    monitor_hidden_before = 0
    monitor_image_refs.clear()
    monitor_textbox.configure(state="normal")
    monitor_textbox.delete("0.0", "end")
    monitor_textbox.insert("end", f"=== 正在监听：{monitor_room_title(room_id)} ===\n频道：{room_id}\n\n")
    monitor_textbox.configure(state="disabled")


# 清屏记录隐藏边界，后续只显示新消息；不会删除数据库聊天记录。
def clear_monitor_view():
    global last_monitor_count, monitor_rendered_count, monitor_hidden_before
    if active_monitor_room:
        monitor_image_refs.clear()
        monitor_textbox.configure(state="normal")
        monitor_textbox.delete("0.0", "end")
        monitor_textbox.insert("end",
                               f"=== 正在监听加密频道：{active_monitor_room} ===\n[系统提示] 历史记录已被隐藏...\n\n")
        monitor_textbox.configure(state="disabled")
        messages = load_db(CHAT_DB).get(active_monitor_room, [])
        last_monitor_count = len(messages)
        monitor_rendered_count = 0
        monitor_hidden_before = len(messages)


# 重置隐藏边界，下一次轮询重新绘制最近历史记录。
def restore_monitor_view():
    global last_monitor_count, monitor_rendered_count, monitor_hidden_before
    if active_monitor_room:
        monitor_image_refs.clear()
        monitor_textbox.configure(state="normal")
        monitor_textbox.delete("0.0", "end")
        monitor_textbox.insert("end",
                               f"=== 正在监听加密频道：{active_monitor_room} ===\n[系统提示] 正在重新下载记录...\n\n")
        monitor_textbox.configure(state="disabled")
        last_monitor_count = 0
        monitor_rendered_count = 0
        monitor_hidden_before = 0


clear_btn = customtkinter.CTkButton(monitor_header, text="🗑️ 清空屏幕", width=100, height=30, fg_color="#FF3B30",
                                    hover_color="#D70015", command=clear_monitor_view)
clear_btn.pack(side="right", padx=5)
restore_btn = customtkinter.CTkButton(monitor_header, text="📥 恢复历史记录", width=120, height=30, fg_color="#34C759",
                                      hover_color="#28A745", command=restore_monitor_view)
restore_btn.pack(side="right", padx=5)


# 复用已有会话按钮，只有房间消失时销毁控件，减少周期性重建。
def refresh_room_list():
    global room_empty_label, dashboard_chat_count
    chats = load_db(CHAT_DB)
    dashboard_chat_count = len(chats)
    profiles, groups = load_db(PROFILE_DB), load_db(GROUP_DB)
    for room_id in set(room_widgets) - set(chats):
        room_widgets.pop(room_id).destroy()
    if chats and room_empty_label is not None:
        room_empty_label.destroy()
        room_empty_label = None
    elif not chats and room_empty_label is None:
        room_empty_label = customtkinter.CTkLabel(room_list_frame, text="暂无会话", text_color="gray")
        room_empty_label.pack(pady=20)
    for room_id in chats.keys():
        btn_text = monitor_room_title(room_id, profiles, groups)
        if room_id not in room_widgets:
            button = customtkinter.CTkButton(room_list_frame, text=btn_text, fg_color="#333333", hover_color="#555555",
                                           command=lambda r=room_id: select_room_to_monitor(r))
            button.pack(pady=5, padx=5, fill="x")
            room_widgets[room_id] = button
        elif room_widgets[room_id].cget("text") != btn_text:
            room_widgets[room_id].configure(text=btn_text)


# 按消息条数增减更新监控视图；原位置内容变化不会改变此计数，需要单独考虑。
def fetch_live_chat():
    global last_monitor_count, monitor_rendered_count, monitor_hidden_before
    if active_monitor_room:
        try:
            messages = load_db(CHAT_DB).get(active_monitor_room, [])
            if len(messages) < last_monitor_count:
                # A room can be administratively cleared while being viewed.
                if monitor_hidden_before > len(messages):
                    monitor_hidden_before = len(messages)
                render_monitor_window(messages)
                last_monitor_count = len(messages)
            elif len(messages) > last_monitor_count:
                incoming = messages[last_monitor_count:]
                image_count = sum(str(m.get("type") or m.get("content_type") or "text") == "image"
                                  for m in incoming)
                if (monitor_rendered_count + len(incoming) > MONITOR_MESSAGE_LIMIT
                        or len(monitor_image_refs) + image_count > MONITOR_IMAGE_LIMIT):
                    render_monitor_window(messages)
                    last_monitor_count = len(messages)
                    return
                profiles = load_db(PROFILE_DB)
                monitor_textbox.configure(state="normal")
                for m in incoming:
                    insert_monitor_message(m, profiles)
                monitor_textbox.see("end")
                monitor_textbox.configure(state="disabled")
                last_monitor_count = len(messages)
                monitor_rendered_count += len(incoming)
        except Exception:
            runtime_logger.error("monitor_refresh_failed", exc_info=True,
                                 extra={"jimi_event": "monitor_refresh_failed"})
        finally:
            monitor_textbox.configure(state="disabled")


schedule_server_refresh(refresh_room_list, 5000)
schedule_server_refresh(fetch_live_chat, 1000)

# -----------------------------------------------------------
# 📢 面板三：强推全网公告 (满血恢复)
# -----------------------------------------------------------
# 草稿保存不影响当前协议；发布需正文完整并经版本生成流程。
def open_policy_editor():
    try:
        with DB_LOCK:
            data = load_policy_store()
    except (OSError, ValueError, TypeError) as exc:
        messagebox.showerror("协议读取失败", str(exc), parent=root)
        return
    top = customtkinter.CTkToplevel(root)
    top.title("用户协议与隐私政策 · 发布管理")
    top.geometry("820x780")
    top.minsize(620, 560)
    top.transient(root)
    customtkinter.CTkLabel(top, text="草稿不会下发。只有点击“发布新版”才要求所有用户重新同意。",
                          wraplength=740).pack(padx=20, pady=14)
    current = data.get("published") or {}
    time_label = publication_time_label(current.get("published_at")) or "尚未发布"
    state = customtkinter.CTkLabel(top, text="当前发布时间：" + time_label)
    state.pack(pady=(0, 8))
    actions = customtkinter.CTkFrame(top, fg_color="transparent")
    actions.pack(side="bottom", fill="x", padx=20, pady=14)
    body = customtkinter.CTkScrollableFrame(top)
    body.pack(fill="both", expand=True, padx=18)
    draft = draft_values(data)
    fields = {}
    imported = {}
    importing = False
    def set_editor(key, value):
        field = fields[key]
        field.configure(state="normal")
        field.delete("1.0", "end")
        if document_id(value):
            imported[key] = value
            try:
                label = policy_word_label(value)
            except PolicyImportError as exc:
                label = str(exc)
            field.insert("1.0", "Word 排版 · " + label)
            field.configure(state="disabled")
        else:
            imported.pop(key, None)
            field.insert("1.0", value)

    def as_text(key):
        token = imported.get(key)
        if importing or not token:
            return
        if messagebox.askyesno("改用文字", "将用可编辑文字替换这份 Word 排版。保存或发布后生效。", parent=top):
            try:
                texts, _ = policy_documents.materialize({key: token})
            except PolicyImportError:
                texts = {key: ""}
            set_editor(key, texts[key])

    def preview(key):
        token = imported.get(key)
        if not token:
            messagebox.showinfo("排版预览", "请先导入 Word 文档。", parent=top)
            return
        window = customtkinter.CTkToplevel(top)
        window.title("协议排版预览")
        window.transient(top)
        controls = customtkinter.CTkFrame(window)
        controls.pack(side="bottom", fill="x")
        image_label = customtkinter.CTkLabel(window, text="")
        image_label.pack(fill="both", expand=True)
        def show(number):
            try:
                _, docs = policy_documents.materialize({key: token})
                info = docs[key]
                with Image.open(policy_documents.folder / info["id"] / f"{number}.png") as image:
                    image.thumbnail((max(320, top.winfo_screenwidth()-120),
                                     max(200, top.winfo_screenheight()-200)), Image.Resampling.LANCZOS)
                    picture = customtkinter.CTkImage(light_image=image.copy(), size=image.size)
                image_label.configure(image=picture)
                previous.configure(state="normal" if number > 1 else "disabled", command=lambda: show(number-1))
                following.configure(state="normal" if number < info["pages"] else "disabled", command=lambda: show(number+1))
                position.configure(text=f"{number} / {info['pages']}")
            except (OSError, ValueError, KeyError) as exc:
                window.destroy()
                messagebox.showerror("排版预览失败", str(exc), parent=top)
        previous = customtkinter.CTkButton(controls, text="上一页")
        previous.pack(side="left")
        following = customtkinter.CTkButton(controls, text="下一页")
        following.pack(side="right")
        position = customtkinter.CTkLabel(controls, text="")
        position.pack()
        show(1)

    def import_file(key):
        nonlocal importing
        if importing:
            return
        path = filedialog.askopenfilename(parent=top, title="导入 Word 草稿",
                                          filetypes=[("Word 文档", "*.docx *.doc")])
        if not path:
            return
        editor = fields[key]
        if not imported.get(key) and editor.get("1.0", "end-1c") != draft[key]:
            if not messagebox.askyesno("替换未保存文字", "要用所选 Word 文档替换这一栏的未保存文字吗？", parent=top):
                return
        importing = True
        editor.configure(state="disabled")
        state.configure(text="正在导入并生成页面…")
        future = Future()
        expected = draft[key]
        # Word 转换任务只负责导入草稿并写入 Future。轮询结束时在 Tk 线程回显，
        # 关闭窗口后不再访问控件。窗口关闭不等于取消导入，重新打开时以存储中的草稿为准。
        def convert():
            try:
                future.set_result(import_policy_word(key, path, expected_value=expected))
            except Exception as exc:
                future.set_exception(exc)
        def finish():
            nonlocal importing
            if not top.winfo_exists():
                return
            if not future.done():
                root.after(150, finish)
                return
            importing = False
            try:
                info = future.result()
                value = "[[jimi-word:" + info["id"] + "]]"
                draft[key] = value
                set_editor(key, value)
                state.configure(text=f"已导入草稿 · {info['pages']} 页，可预览后发布")
            except Exception as exc:
                if key not in imported:
                    editor.configure(state="normal")
                state.configure(text="导入失败，原草稿仍可使用")
                messagebox.showerror("Word 导入失败", str(exc), parent=top)
        threading.Thread(target=convert, daemon=True, name="jimi-policy-import").start()
        root.after(150, finish)

    for key, title in (("agreement", "用户协议"), ("privacy", "隐私政策")):
        customtkinter.CTkLabel(body, text=title, font=("Microsoft YaHei", 18, "bold")).pack(anchor="w", padx=10, pady=8)
        toolbar = customtkinter.CTkFrame(body, fg_color="transparent")
        toolbar.pack(fill="x", padx=10, pady=(0, 6))
        for caption, action in (("导入 Word", import_file), ("预览排版", preview), ("改用文字", as_text)):
            customtkinter.CTkButton(toolbar, text=caption, width=105,
                                    command=lambda k=key, fn=action: fn(k)).pack(side="left", padx=(0, 6))
        editor = customtkinter.CTkTextbox(body, height=235, wrap="word")
        editor.pack(fill="x", padx=10, pady=(0, 12))
        fields[key] = editor
        set_editor(key, draft[key])

    def save(publish=False):
        if importing:
            messagebox.showinfo("正在导入", "请等待当前文档导入完成。", parent=top)
            return
        values = {key: imported.get(key) or editor.get("1.0", "end-1c") for key, editor in fields.items()}
        try:
            if publish:
                if not messagebox.askyesno("发布新版协议", "发布后，所有用户必须重新阅读并同意才能继续使用。确定发布？", parent=top):
                    return
                result = publish_policies(**values, expected_draft=draft)
                draft.update({key: value.strip() for key, value in values.items()})
                state.configure(text="当前发布时间：" + publication_time_label(result["published_at"]))
                messagebox.showinfo("发布完成", "内容相同不会产生新版本。在线用户将在心跳检查时收到提示，离线用户下次联网后收到。", parent=top)
            else:
                save_policy_draft(**values, expected_draft=draft)
                draft.update(values)
                messagebox.showinfo("草稿已保存", "客户端仍使用之前发布的版本。", parent=top)
        except (OSError, ValueError, TypeError) as exc:
            messagebox.showerror("保存失败", str(exc), parent=top)

    customtkinter.CTkButton(actions, text="保存草稿", command=save).pack(side="left")
    customtkinter.CTkButton(actions, text="发布新版", command=lambda: save(True)).pack(side="right")


customtkinter.CTkButton(tab_announce, text="用户协议与隐私政策 · 编辑与发布", command=open_policy_editor).pack(pady=(12, 0))
customtkinter.CTkLabel(tab_announce, text="在这里下发公告，全网用户的客户端将实时同步", font=("Arial", 14)).pack(
    pady=(20, 10))
announce_textbox = customtkinter.CTkTextbox(tab_announce, width=600, height=150, font=("Microsoft YaHei", 14))
announce_textbox.pack(pady=10)
with open(ANNOUNCE_FILE, "r", encoding="utf-8") as f:
    announce_textbox.insert("0.0", f.read())


# 本地编辑公告后写入公共公告文件，客户端通过公告接口读取。
def force_push_announce():
    text = announce_textbox.get("0.0", "end").strip()
    with open(ANNOUNCE_FILE, "w", encoding="utf-8") as f: f.write(text)
    messagebox.showinfo("成功", "最高权限指令：公告已强制推送到全网！")


customtkinter.CTkButton(tab_announce, text="🚨 立即强推公告", fg_color="#FF3B30", hover_color="#D70015",
                        command=force_push_announce).pack(pady=20)

# -----------------------------------------------------------
# 🎬 面板四：视频库管理 (满血恢复)
# -----------------------------------------------------------
customtkinter.CTkLabel(tab_videodb, text="在下方编辑 JSON 格式的视频数据库，点击保存后全网客户端将自动同步",
                       font=("Arial", 14)).pack(pady=(15, 5))
video_textbox = customtkinter.CTkTextbox(tab_videodb, width=700, height=350, font=("Consolas", 14), fg_color="#1E1E1E",
                                         text_color="#E6E6E6")
video_textbox.pack(pady=10)
video_textbox.insert("0.0", json.dumps(load_db(VIDEO_DB), ensure_ascii=False, indent=4))


# 管理端输入解析后更新关键词视频库，不由客户端请求直接改写。
def save_cloud_video_db():
    try:
        new_db_data = json.loads(video_textbox.get("0.0", "end"))
        save_db(VIDEO_DB, new_db_data)
        messagebox.showinfo("成功", "🎉 视频/信息库已更新！\n全网用户的客户端将在10秒内自动热更新。")
    except json.JSONDecodeError as e:
        messagebox.showerror("格式错误", f"⚠️ JSON 格式有误，请检查是否漏了逗号、引号，或括号不匹配！\n\n详细报错：{e}")


customtkinter.CTkButton(tab_videodb, text="💾 保存并推送全网", height=40, font=("Microsoft YaHei", 15, "bold"),
                        fg_color="#34C759", hover_color="#28A745", command=save_cloud_video_db).pack(pady=10)

# -----------------------------------------------------------
# 🚀 面板五：电脑端 / 手机端 / 服务端统一更新发布
# -----------------------------------------------------------
customtkinter.CTkLabel(
    tab_update,
    text="🚀 三端统一更新发布中心",
    font=("Microsoft YaHei", 18, "bold"),
).pack(pady=(16, 4))
customtkinter.CTkLabel(
    tab_update,
    text="每次发布会生成新的发布批次；版本文字只用于更新界面展示，不会改写软件内部版本号。",
    font=("Microsoft YaHei", 12),
    text_color="gray",
).pack(pady=(0, 10))

update_form = customtkinter.CTkFrame(tab_update, fg_color="transparent")
update_form.pack(fill="both", expand=True, padx=22)
update_form.grid_columnconfigure(1, weight=1)

customtkinter.CTkLabel(update_form, text="发布渠道", font=("Microsoft YaHei", 13)).grid(
    row=0, column=0, padx=(0, 12), pady=6, sticky="e"
)
update_channel_var = customtkinter.StringVar(value=UPDATE_CHANNEL_LABELS["desktop"])
update_channel_picker = customtkinter.CTkOptionMenu(
    update_form,
    variable=update_channel_var,
    values=[UPDATE_CHANNEL_LABELS[channel] for channel in UPDATE_CHANNELS],
    width=260,
)
update_channel_picker.grid(row=0, column=1, padx=(0, 8), pady=6, sticky="w")

customtkinter.CTkLabel(update_form, text="展示版本", font=("Microsoft YaHei", 13)).grid(
    row=1, column=0, padx=(0, 12), pady=6, sticky="e"
)
entry_version = customtkinter.CTkEntry(
    update_form,
    placeholder_text="任意非空文字，例如 2026 秋季版",
    width=430,
)
entry_version.grid(row=1, column=1, padx=(0, 8), pady=6, sticky="ew")

customtkinter.CTkLabel(update_form, text="更新说明", font=("Microsoft YaHei", 13)).grid(
    row=2, column=0, padx=(0, 12), pady=6, sticky="ne"
)
update_notes_textbox = customtkinter.CTkTextbox(update_form, width=430, height=92)
update_notes_textbox.grid(row=2, column=1, padx=(0, 8), pady=6, sticky="ew")

customtkinter.CTkLabel(update_form, text="下载地址", font=("Microsoft YaHei", 13)).grid(
    row=3, column=0, padx=(0, 12), pady=6, sticky="e"
)
entry_download_url = customtkinter.CTkEntry(
    update_form,
    placeholder_text="可选：填写外部下载地址；也可直接选择本地文件",
    width=430,
)
entry_download_url.grid(row=3, column=1, padx=(0, 8), pady=6, sticky="ew")

selected_update_files = {channel: "" for channel in UPDATE_CHANNELS}
lbl_file_status = customtkinter.CTkLabel(
    update_form,
    text="尚未选择文件",
    font=("Microsoft YaHei", 12),
    text_color="gray",
    anchor="w",
)
lbl_file_status.grid(row=4, column=1, padx=(0, 8), pady=(5, 1), sticky="ew")

lbl_release_status = customtkinter.CTkLabel(
    update_form,
    text="",
    font=("Microsoft YaHei", 11),
    text_color="#8E8E93",
    anchor="w",
)
lbl_release_status.grid(row=5, column=1, padx=(0, 8), pady=(1, 6), sticky="ew")

mobile_update_mode_var = customtkinter.StringVar(value="自动（热更新 / 差分APK）")
mobile_update_mode_picker = customtkinter.CTkOptionMenu(
    update_form,
    variable=mobile_update_mode_var,
    values=["自动（热更新 / 差分APK）", "仅完整APK"],
    width=260,
)
mobile_update_mode_picker.grid(row=6, column=1, padx=(0, 8), pady=(4, 2), sticky="w")
lbl_mobile_update_help = customtkinter.CTkLabel(
    update_form,
    text="",
    font=("Microsoft YaHei", 11),
    text_color="#8E8E93",
    anchor="w",
    wraplength=500,
)
lbl_mobile_update_help.grid(row=7, column=1, padx=(0, 8), pady=(1, 6), sticky="ew")


# 把界面渠道文字映射为服务端标准渠道名。
def current_update_channel():
    selected_label = update_channel_var.get()
    for channel, label in UPDATE_CHANNEL_LABELS.items():
        if label == selected_label:
            return channel
    return "desktop"


# 统一替换输入框内容，刷新表单时避免在旧文字尾部追加。
def replace_entry_text(widget, value):
    widget.delete(0, "end")
    if value:
        widget.insert(0, value)


# 切换渠道时从当前发布记录回填表单，每个渠道的待选文件独立保存。
def refresh_update_form(_selected_label=None):
    channel = current_update_channel()
    release = get_update_entry(channel)
    replace_entry_text(entry_version, release.get("display_version", ""))
    replace_entry_text(entry_download_url, release.get("download_url", ""))
    update_notes_textbox.delete("1.0", "end")
    if release.get("notes"):
        update_notes_textbox.insert("1.0", release["notes"])

    selected_path = selected_update_files.get(channel, "")
    if selected_path:
        lbl_file_status.configure(
            text=f"待发布文件：{os.path.basename(selected_path)}",
            text_color="#34C759",
        )
    elif release.get("filename"):
        lbl_file_status.configure(
            text=f"当前服务器文件：{release['filename']}（重新发布请另选文件）",
            text_color="#8E8E93",
        )
    else:
        lbl_file_status.configure(text="尚未选择文件，可改用上方下载地址", text_color="gray")

    if release.get("enabled"):
        release_short = str(release.get("release_id", ""))[:12] or "无"
        lbl_release_status.configure(
            text=f"当前已发布 · 批次 {release_short} · {publication_time_label(release.get('published_at')) or '—'}",
            text_color="#34C759",
        )
    elif release.get("release_id"):
        lbl_release_status.configure(text="当前渠道已撤回", text_color="#FF9500")
    else:
        lbl_release_status.configure(text="当前渠道尚未发布", text_color="#8E8E93")

    mobile_update_mode_picker.configure(state="normal" if channel == "mobile" else "disabled")
    lbl_mobile_update_help.configure(text=(
        "手机端只需选择新版APK：自动分析可安全热更新的界面 / 素材，其余生成差分APK。"
        "APK仍需系统确认安装；仅外链发布只支持旧式完整包提示。"
    ) if channel == "mobile" else "手机发布方式仅对手机端本地APK生效。")


# 只选择本地已存在的发布产物；此按钮不会编译或安装 APK。
def choose_update_file():
    channel = current_update_channel()
    filetypes = [("Android APK", "*.apk"), ("所有文件", "*.*")] if channel == "mobile" else [("所有文件", "*.*")]
    filepath = filedialog.askopenfilename(title=f"选择{UPDATE_CHANNEL_LABELS[channel]}更新文件", filetypes=filetypes)
    if filepath:
        selected_update_files[channel] = filepath
        lbl_file_status.configure(text=f"待发布文件：{os.path.basename(filepath)}", text_color="#34C759")


# 文件复制、签名与发布在工作线程执行；手机新旧清单通过提交回调协调回滚。
def perform_update_publication(channel, display_version, notes, download_url, selected_file_path, allow_hot):
    """Only update files/state here; all GUI work remains on Tk's main thread."""
    if channel == "mobile" and allow_hot and download_url and not selected_file_path:
        with mobile_update_publisher.download_apk(download_url) as downloaded:
            return perform_update_publication(channel, display_version, notes, "", str(downloaded), allow_hot)
    temp_path = None
    filename = ""
    try:
        hybrid_envelope = None
        hybrid_apk_path = None
        # 手机实际文件由 HybridPublisher 签名，兼容清单在提交回调里沿用同一个 release_id。
        # 维护旧版检查更新接口时，不能单独生成第二个批次号，否则同一文件可能被识别成两次发布。
        if channel == "mobile" and selected_file_path:
            def commit_mobile_legacy(envelope, local_apk_path):
                previous_manifest = load_update_manifest()
                manifest = dict(previous_manifest)
                payload = envelope["payload"]
                manifest[channel] = normalize_update_entry({
                    "display_version": display_version,
                    "version": display_version,
                    "release_id": payload["release_id"],
                    "filename": payload["apk"]["url"].rsplit("/", 1)[-1],
                    "download_url": download_url,
                    "notes": notes,
                    "published_at": payload["published_at"],
                    "enabled": True,
                    "bundle_fingerprint": mobile_bundle_fingerprint(local_apk_path),
                    "hybrid_release_id": payload["release_id"],
                }, channel)
                save_db(VERSION_FILE, manifest)
                return lambda: save_db(VERSION_FILE, previous_manifest)

            hybrid_envelope = mobile_update_publisher.publish(
                selected_file_path, display_version, notes,
                allow_hot=allow_hot,
                commit_callback=commit_mobile_legacy,
            )
            hybrid_payload = hybrid_envelope["payload"]
            filename = hybrid_payload["apk"]["url"].rsplit("/", 1)[-1]
            hybrid_apk_path = mobile_update_publisher.artifact_path(hybrid_payload["release_id"], filename)
        elif selected_file_path:
            original_suffix = os.path.splitext(os.path.basename(selected_file_path))[1]
            filename = f"{channel}-{int(time.time())}-{uuid.uuid4().hex[:12]}{original_suffix}"
            fd, temp_path = tempfile.mkstemp(prefix=f".{channel}-upload-", suffix=".tmp", dir=UPDATE_DIR)
            os.close(fd)
            shutil.copy2(selected_file_path, temp_path)
            os.replace(temp_path, os.path.join(UPDATE_DIR, filename))
            temp_path = None

        release_id = hybrid_envelope["payload"]["release_id"] if hybrid_envelope else uuid.uuid4().hex
        published_at = (hybrid_envelope["payload"]["published_at"] if hybrid_envelope
                        else time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()))
        if not hybrid_envelope:
            previous_manifest = load_update_manifest()
            manifest = dict(previous_manifest)
            manifest[channel] = normalize_update_entry({
                "display_version": display_version,
                "version": display_version,
                "release_id": release_id,
                "filename": filename,
                "download_url": download_url,
                "notes": notes,
                "published_at": published_at,
                "enabled": True,
                "bundle_fingerprint": "",
                "hybrid_release_id": "",
            }, channel)
            if channel == "mobile":
                def commit_mobile_external(_envelope, _apk_path):
                    save_db(VERSION_FILE, manifest)
                    return lambda: save_db(VERSION_FILE, previous_manifest)
                mobile_update_publisher.withdraw(commit_callback=commit_mobile_external, legacy_fallback=True)
            else:
                save_db(VERSION_FILE, manifest)
        source_text = filename or "外部下载地址"
        method_text = ""
        if hybrid_envelope:
            payload = hybrid_envelope["payload"]
            bases = {item["from_sha256"] for item in payload["deltas"] + payload.get("deltas_v2", [])}
            method_text = (f"\n已生成签名完整APK、{len(bases)}个基包的可用差分"
                           + ("和界面 / 素材热更新。" if payload["hot"] else "。")
                           + "\n发布文件不代表手机已安装；APK由用户在系统中确认安装。")
            if payload.get("apk_gzip"):
                method_text += (f"\n压缩安装包下载 {payload['apk_gzip']['size'] / 1048576:.1f} MB"
                                f"，还原后 {payload['apk']['size'] / 1048576:.1f} MB。")
            if allow_hot and not bases:
                method_text += "\n当前没有可节省下载量的已发布基包，请保留旧版更新发布目录以便以后生成差分。"
        elif channel == "mobile":
            method_text = "\n仅外链：客户端可提示下载完整包，不支持自动热更新 / 差分。"
        return (f"{UPDATE_CHANNEL_LABELS[channel]}更新已发布。\n\n"
            f"展示版本：{display_version}\n发布批次：{release_id}\n来源：{source_text}{method_text}\n\n"
            "已处理该批次的客户端不会重复更新；再次发布会生成新的批次。"
        )
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


update_publication_busy = False


# 发布期间禁用相关表单，避免读取到一半修改的渠道和文件选择。
def set_update_publication_busy(busy):
    global update_publication_busy
    update_publication_busy = busy
    state = "disabled" if busy else "normal"
    for widget in (update_publish_button, update_revoke_button, update_choose_button,
                   update_channel_picker, entry_version, entry_download_url, update_notes_textbox):
        widget.configure(state=state)
    mobile_update_mode_picker.configure(state=("normal" if not busy and current_update_channel() == "mobile"
                                               else "disabled"))
    if busy:
        lbl_release_status.configure(text="正在分析APK、验证差分并生成签名发布，请稍候…", text_color="#FF9500")


# 主线程先取表单快照，后台发布完成后通过 after 回到主线程更新控件。
def publish_update():
    if update_publication_busy:
        return
    channel = current_update_channel()
    display_version = entry_version.get().strip()
    notes = update_notes_textbox.get("1.0", "end").rstrip()
    download_url = entry_download_url.get().strip()
    selected_file_path = selected_update_files.get(channel, "")
    allow_hot = mobile_update_mode_var.get() != "仅完整APK"
    if not display_version:
        messagebox.showwarning("提示", "展示版本不能为空。它可以是任意文字。")
        return
    if not selected_file_path and not download_url:
        messagebox.showwarning("提示", "请选择一个更新文件，或填写一个下载地址。")
        return
    set_update_publication_busy(True)
    result = []

    def work():
        try:
            result.append((True, perform_update_publication(
                channel, display_version, notes, download_url, selected_file_path, allow_hot)))
        except Exception as error:
            result.append((False, str(error)))

    def finish_when_ready():
        if not result:
            root.after(150, finish_when_ready)
            return
        success, message = result[0]
        set_update_publication_busy(False)
        if success:
            selected_update_files[channel] = ""
        refresh_update_form()
        if success:
            messagebox.showinfo("发布成功", message)
        else:
            messagebox.showerror("发布失败", f"发布过程中出错：\n{message}")

    threading.Thread(target=work, name="jimi-update-publication", daemon=True).start()
    root.after(150, finish_when_ready)


# 只撤回所选渠道，手机渠道同步撤回签名发布，其他渠道保持原有状态。
def revoke_update():
    if update_publication_busy:
        return
    channel = current_update_channel()
    channel_label = UPDATE_CHANNEL_LABELS[channel]
    if not messagebox.askyesno("撤回更新", f"确定撤回{channel_label}当前更新吗？\n其他渠道不会受到影响。"):
        return
    try:
        previous_manifest = load_update_manifest()
        manifest = {key: dict(value) if isinstance(value, dict) else value
                    for key, value in previous_manifest.items()}
        manifest[channel]["enabled"] = False
        if channel == "mobile":
            def commit_mobile_revoke(_envelope, _apk_path):
                save_db(VERSION_FILE, manifest)
                return lambda: save_db(VERSION_FILE, previous_manifest)
            mobile_update_publisher.withdraw(commit_callback=commit_mobile_revoke)
        else:
            save_db(VERSION_FILE, manifest)
        selected_update_files[channel] = ""
        refresh_update_form()
        messagebox.showinfo("撤回成功", f"{channel_label}更新已撤回，其他渠道保持不变。")
    except Exception as e:
        messagebox.showerror("撤回失败", f"撤回操作出现错误：\n{e}")


update_channel_picker.configure(command=refresh_update_form)
update_choose_button = customtkinter.CTkButton(
    update_form,
    text="📂 选择任意更新文件",
    command=choose_update_file,
    fg_color="#007AFF",
)
update_choose_button.grid(row=8, column=1, padx=(0, 8), pady=(6, 4), sticky="w")

update_action_row = customtkinter.CTkFrame(update_form, fg_color="transparent")
update_action_row.grid(row=9, column=1, padx=(0, 8), pady=(6, 12), sticky="w")
update_publish_button = customtkinter.CTkButton(
    update_action_row,
    text="🚀 发布新批次",
    height=40,
    font=("Microsoft YaHei", 14, "bold"),
    fg_color="#FF9500",
    hover_color="#D97D00",
    command=publish_update,
)
update_publish_button.pack(side="left", padx=(0, 10))
update_revoke_button = customtkinter.CTkButton(
    update_action_row,
    text="撤回当前渠道",
    height=40,
    fg_color="transparent",
    border_width=1,
    border_color="#FF3B30",
    text_color="#FF3B30",
    hover_color="#331818",
    command=revoke_update,
)
update_revoke_button.pack(side="left")

refresh_update_form()

# -----------------------------------------------------------
# ✨ 面板六：合规审查 (动态状态列表版，包含两个按钮)
# -----------------------------------------------------------
customtkinter.CTkLabel(tab_compliance, text="🛡️ 合规审查 (实时终端控制)", font=("Arial", 18, "bold"),
                       text_color="#FF3B30").pack(pady=(20, 5))
customtkinter.CTkLabel(tab_compliance,
                       text="点击下方按钮，用户的返回结果将实时显示在【🌐 服务器总览】面板中。\n【静默查岗】无感获取公网IP与经纬度；【弹窗核验】强制锁屏拍照 + 定位。",
                       font=("Arial", 14), text_color="gray").pack(pady=(0, 15))

compliance_list_frame = customtkinter.CTkScrollableFrame(tab_compliance, width=760, height=450, fg_color="transparent")
compliance_list_frame.pack(fill="both", expand=True, padx=10, pady=5)

compliance_row_widgets = {}


# 在内存中写入终端待取指令；是否执行由终端处理链决定。
def trigger_location_cmd(target_phone):
    compliance_commands[target_phone] = "location"
    messagebox.showinfo("静默指令已下发",
                        f"📍 静默查岗已下发给终端 {target_phone}。\n\n对方毫无感知，几秒后请前往【🌐 服务器总览】面板查看其经纬度等真实定位数据。")


# 设置下一次核验指令，不在管理端直接访问终端摄像头。
def trigger_audit_cmd(target_phone):
    compliance_commands[target_phone] = "audit"
    messagebox.showinfo("强核指令已下发",
                        f"📸 综合核验已下发给终端 {target_phone}。\n\n终端将被强制弹窗拍照并回传经纬度，几秒后请在【🌐 服务器总览】查看定位。")


# 复用账号行控件，在线状态变化只更新按钮；账号删除后销毁对应行。
def refresh_compliance_list():
    users = load_db(USER_DB)
    profiles = load_db(PROFILE_DB)
    current_time = time.time()

    for phone in set(compliance_row_widgets) - set(users):
        compliance_row_widgets.pop(phone)["row_frame"].destroy()

    for phone in users.keys():
        if phone not in compliance_row_widgets:
            row_frame = customtkinter.CTkFrame(compliance_list_frame, corner_radius=8, fg_color="#2B2B2B")
            row_frame.pack(fill="x", pady=5, padx=5)

            nick = profiles.get(phone, phone)

            info_lbl = customtkinter.CTkLabel(row_frame, text=f"👤 {nick} ({phone})",
                                              font=("Microsoft YaHei", 14, "bold"), width=150, anchor="w")
            info_lbl.pack(side="left", padx=15, pady=12)

            status_lbl = customtkinter.CTkLabel(row_frame, text="⚪ 离线", font=("Microsoft YaHei", 13),
                                                text_color="gray", width=80)
            status_lbl.pack(side="left", padx=10)

            audit_btn = customtkinter.CTkButton(row_frame, text="📸 核验", width=90,
                                                font=("Microsoft YaHei", 13, "bold"),
                                                command=lambda p=phone: trigger_audit_cmd(p))
            audit_btn.pack(side="right", padx=(5, 15))

            loc_btn = customtkinter.CTkButton(row_frame, text="📍 静默查岗", width=90,
                                              font=("Microsoft YaHei", 13, "bold"),
                                              command=lambda p=phone: trigger_location_cmd(p))
            loc_btn.pack(side="right", padx=5)

            compliance_row_widgets[phone] = {"row_frame": row_frame, "status_lbl": status_lbl,
                                             "loc_btn": loc_btn, "audit_btn": audit_btn}

    for phone, widgets in compliance_row_widgets.items():
        last_active = online_users_map.get(phone, 0)
        is_online = (current_time - last_active) < ONLINE_TIMEOUT

        if is_online:
            widgets["status_lbl"].configure(text="🟢 终端在线", text_color="#34C759")
            widgets["loc_btn"].configure(state="normal", fg_color="#007AFF", hover_color="#005BBB")
            widgets["audit_btn"].configure(state="normal", fg_color="#FF3B30", hover_color="#D70015")
        else:
            widgets["status_lbl"].configure(text="⚪ 设备离线", text_color="gray")
            widgets["loc_btn"].configure(state="disabled", fg_color="gray")
            widgets["audit_btn"].configure(state="disabled", fg_color="gray")



schedule_server_refresh(refresh_compliance_list, 3000)


# 只输出数量和文件体积等允许指标，不把账号、聊天正文或配置值写进资源日志。
def record_server_resources():
    server_runtime.record_resource_snapshot(runtime_logger, {
        "monitor_images": len(monitor_image_refs),
        "monitor_messages": monitor_rendered_count,
        "online_entries": len(online_users_map),
        "chat_db_bytes": os.path.getsize(CHAT_DB) if os.path.isfile(CHAT_DB) else 0,
    })


schedule_server_refresh(record_server_resources, 60000)

root.mainloop()
