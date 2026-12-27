"""Explicit, authenticated business operations for JIMI remote administration.

The service owns validation, optimistic revisions and bounded request receipts.
It never imports the desktop entry point or invokes Tk callbacks.
"""
from __future__ import annotations

from collections import OrderedDict
import base64
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time
import unicodedata
from urllib.parse import urlsplit

from flask import g, jsonify, request
from jimi_functions_protocol import MAX_PACKAGE_SIZE
from jimi_functions_server import MAX_COVER_SIZE
from jimi_feature_flags import FEATURE_SPECS
from jimi_policy_documents import MAX_INPUT as MAX_POLICY_WORD, PolicyImportError, document_id, draft_values


# HTTP 层与本模块共同校验权限：这里只允许显式登记动作，不接受任意函数名或服务端文件路径。
# 表单由服务端生成，revision 防止覆盖陈旧快照，request_id 防止短期重传重复执行。
MAX_UPLOAD = 1024 * 1024 * 1024
CHUNK_SIZE = 4 * 1024 * 1024
UPLOAD_TTL = 3600
_PREVIEW_LIMIT = 2 * 1024 * 1024
_ID = re.compile(r"[0-9a-f]{32}\Z")
# 新增写操作可对照 user.rename 从这里顺着读。操作名映射到分区，_forms 按目标
# 提供表单，_snapshot 决定哪些并发修改需要拦截，execute 在提交时重建表单再校验。
# 普通处理函数用 _do_user_rename 这种名称。耗时的文件发布另走 _start_publication。
# 增加字段类型时同时检查手机端 choose_form、collect_form_values 和这里的 _validate。
_SECTIONS = {
    "user.rename": "users", "user.password": "users", "user.ban": "users",
    "user.unban": "users", "user.plus": "users", "user.delete": "users",
    "message.delete": "rooms", "room.clear": "rooms", "group.rename": "groups",
    "group.disband": "groups", "group.kick": "groups", "group.assistant": "groups",
    "announcement.save": "announcements", "policy.draft": "policies", "policy.publish": "policies",
    "policy.import_word": "policies",
    "ai.save": "ai", "ai.delete": "ai", "ai.publish": "ai",
    "speech.save": "ai", "speech.select": "ai", "speech.delete": "ai",
    "plus.policy": "plus", "plus.price": "plus", "plus.code": "plus", "plus.code_delete": "plus",
    "moderation.words": "moderation", "moderation.save": "moderation", "moderation.history_delete": "moderation",
    "moderation.history_clear": "moderation", "video.save": "videos", "video.delete": "videos",
    "update.publish": "updates", "update.publish_url": "updates", "update.edit": "updates",
    "update.withdraw": "updates",
    "feedback.accept": "feedback", "feedback.resolve": "feedback",
    "appeal.approve": "appeals", "appeal.reject": "appeals",
    "function.publish": "functions", "function.unpublish": "functions",
    "feature_flags.save": "feature_flags",
    "oxygen.hide": "oxygen_posts", "oxygen.publish_anime": "oxygen_posts", "oxygen.edit_anime": "oxygen_posts",
}
_UNITS = [("小时", "小时"), ("天", "天"), ("星期", "星期"), ("月", "月")]
_MODES = [("chat", "聊天封禁"), ("full", "完全封禁")]
_WORD_LEVELS = {"light": "轻度", "medium": "中度", "severe": "严重"}
_CHANNELS = [("mobile", "手机端"), ("desktop", "电脑端"), ("server", "服务端")]


class ActionError(Exception):
    def __init__(self, message="操作未完成，请重试。", status=400, code="INVALID_ACTION"):
        super().__init__(message)
        self.status, self.code = status, code


def _field(name, label, kind="text", value=None, *, required=True, options=None,
           maximum=200, minimum=0, **extra):
    result = {"name": name, "label": label, "type": kind, "required": required,
              "maximum": maximum, "minimum": minimum, **extra}
    if kind != "password" and value is not None:
        result["value"] = value
    if options is not None:
        result["options"] = [{"value": val, "label": title} for val, title in options]
    return result


def _form(identifier, title, fields=(), destructive=False):
    return {"id": identifier, "title": title, "destructive": destructive, "fields": list(fields)}


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


class RemoteActions:
    def __init__(self, service):
        self.service, self.backend = service, service.backend
        self._lock = threading.RLock()
        self._receipts = OrderedDict()
        self._uploads = {}
        self._jobs = OrderedDict()
        self._publishing = False
        self._preview_slots = threading.BoundedSemaphore(2)
        self.upload_dir = Path(self.backend["BASE_DIR"]).resolve() / "updates" / "remote-upload"

    def _read(self, name):
        return self.service._read(name)

    def _save(self, name, value):
        path = self.backend.get(name)
        if not path or not callable(self.backend.get("save_db")):
            raise ActionError("服务端尚不支持此操作，请更新服务端。", 503, "ACTION_UNAVAILABLE")
        self.backend["save_db"](path, value)

    def _call(self, name, *args, **kwargs):
        callback = self.backend.get(name)
        if not callable(callback):
            raise ActionError("服务端尚不支持此操作，请更新服务端。", 503, "ACTION_UNAVAILABLE")
        return callback(*args, **kwargs)

    def _target(self, target, store):
        if not target or target not in store:
            raise ActionError("对应内容已不存在，请刷新列表。", 404, "TARGET_NOT_FOUND")
        return store[target]

    def _snapshot(self, section, target):
        # 乐观锁覆盖会影响动作判断的相关状态；不同分区采用各自的记录/全集，保持与表单读取一致。
        if section == "feature_flags":
            store = self.backend.get("feature_flags")
            if store is None:
                raise ActionError("服务端尚不支持功能开关，请更新服务端。", 503, "ACTION_UNAVAILABLE")
            return store.snapshot()
        if section == "functions":
            return self._function_publisher().catalog()["payload"]["items"]
        if section in ("feedback", "appeals", "oxygen_posts"):
            if not target:
                return {}
            try:
                return self.service.review_record(section, target)
            except (LookupError, ValueError) as exc:
                raise ActionError("找不到对应记录。", 404, "TARGET_NOT_FOUND") from exc
        if section == "users":
            return {name: self._read(name).get(target) for name in
                    ("USER_DB", "PROFILE_DB", "BAN_DB", "FRIEND_DB")} | {
                    "plus": self._read("PLUS_DB"), "groups": self._read("GROUP_DB")}
        if section == "rooms":
            return self._read("CHAT_DB").get(target)
        if section == "groups":
            return self._read("GROUP_DB").get(target)
        if section == "announcements":
            path = self.backend.get("ANNOUNCE_FILE")
            if not path or not Path(path).is_file():
                return ""
            with open(path, encoding="utf-8") as stream:
                return stream.read(200001)
        names = {"policies": "POLICY_DB", "ai": "AI_SERVICES_DB", "plus": "PLUS_DB",
                 "moderation": "MODERATION_CONFIG", "videos": "VIDEO_DB", "updates": "VERSION_FILE"}
        if section not in names:
            raise ActionError("未找到该管理功能。", 404, "NOT_FOUND")
        if section == "ai" and target.startswith("speech:"):
            return self.service.speech_catalog()
        value = self._read(names[section])
        if section == "ai" and not target:
            return {"chat": value, "speech": self.service.speech_catalog()}
        if section == "policies":
            # Readers accepting a published policy do not change the editor's draft.
            return {"draft": value.get("draft"), "version": (value.get("published") or {}).get("version")}
        if section == "moderation":
            return {"rules": value, "bans": self._read("BAN_DB")}
        return value

    def _revision(self, section, target):
        if section == "feature_flags":
            return self._snapshot(section, target)["revision"]
        return hashlib.sha256(_canonical(self._snapshot(section, target))).hexdigest()

    def manage(self, section, target):
        with self.service._db_lock():
            forms = self._forms(section, target)
            return {"status": "success", "forms": forms, "revision": self._revision(section, target)}

    def draft_preview(self, kind, identifier, page):
        # This is a read through the paired administrator channel. Keep its body
        # out of action receipts/audits, and never expose a public draft image URL.
        if not self._preview_slots.acquire(blocking=False):
            raise ActionError("正在生成预览，请稍后再试。", 429, "PREVIEW_BUSY")
        try:
            opened = self.backend["policy_documents"].open_draft_page(kind, identifier, page)
            if opened is None:
                raise ActionError("当前草稿或页码已变更，请刷新编辑页。", 404, "DRAFT_NOT_FOUND")
            source, total = opened
            with source:
                if os.fstat(source.fileno()).st_size <= _PREVIEW_LIMIT:
                    raw = source.read(_PREVIEW_LIMIT + 1)
                else:
                    from PIL import Image
                    with Image.open(source) as image, io.BytesIO() as output:
                        image.thumbnail((1440, 1440), Image.Resampling.LANCZOS)
                        with image.convert("RGB") as rgb:
                            rgb.save(output, format="JPEG", quality=82)
                        raw = output.getvalue()
            if not raw or len(raw) > _PREVIEW_LIMIT:
                raise ActionError("这页预览无法读取，请在服务端检查文档。")
            return {"status": "success", "pages": total, "image": base64.b64encode(raw).decode("ascii")}
        finally:
            self._preview_slots.release()

    def _speech_forms(self, target):
        # 语音和对话模型共用 AI 管理页，但分别读写各自的配置。speech: 前缀只用来
        # 路由管理目标。发送给语音提供商的 model 要从对应配置中取，不能用这个标识。
        store = self.service.speech_catalog()
        profiles = store["profiles"]
        identifier = target.removeprefix("speech:")
        current = next((p for p in profiles if p["id"] == identifier), {})
        if target and not current:
            raise ActionError("语音模型已被删除，请刷新后再试。", 404, "TARGET_NOT_FOUND")
        forms = []
        if profiles:
            # 停用也必须显式选择，缺字段不能误关朗读。冒号不属于合法模型 ID。
            options = [(":off", "停用云端朗读")]
            options.extend((p["id"], f'{p["name"]} · {p["model"]}') for p in profiles)
            forms.append(_form("speech.select", "选择或停用小基米语音模型", [
                _field("active_id", "当前朗读模型", "choice", store["active_id"] or ":off", options=options)
            ], destructive=True))
        fields = [
            _field("name", "语音模型展示名称", value=current.get("name", ""), maximum=80),
            _field("base_url", "HTTPS 接口地址", value=current.get("base_url", ""), maximum=2048,
                   placeholder="OpenAI 兼容根地址（含 /v1）或阿里百炼完整语音接口地址"),
            _field("model", "语音合成模型 ID", value=current.get("model", ""), maximum=160),
            _field("voice", "音色 ID（多个用英文逗号分隔，首个为默认）", value=current.get("voice", ""),
                   placeholder="百炼示例 Cherry,Vivian,Ono Anna", maximum=512),
            _field("api_key", "API Key（留空保留，改地址须重填）" if target else "API Key",
                   "password", required=not target, maximum=8192),
        ]
        active = bool(target and identifier == store["active_id"])
        title = "修改语音模型" if target else "新增语音模型"
        if active:
            title = "修改当前语音模型并生效"
        forms.append(_form("speech.save", title, fields, destructive=active))
        if target:
            forms.append(_form("speech.delete", "删除模型并停用朗读" if active else "删除语音模型",
                               destructive=True))
        return forms

    def _forms(self, section, target):
        # 表单是允许操作的声明，不授予权限；提交时仍重新生成并校验，密码/API key 不填回客户端。
        f = _field
        if section == "oxygen_posts":
            from jimi_oxygen_server import MAX_SOURCE_TEXT, SOURCE_HINT, source_lines
            post = self._snapshot(section, target) if target else {}
            if post.get("hidden"):
                return []
            forms = [_form("oxygen.hide", "下架帖子", destructive=True)] if target else []
            if target and post["kind"] != "anime":
                return forms
            fields = [
                f("subject_id", "Bangumi 条目 ID（subject/ 后的数字）", value=str(post.get("subject_id") or ""), maximum=10),
                f("title", "片名", value=post.get("title", ""), maximum=120),
                f("description", "简介", "textarea", post.get("text", ""), maximum=2000),
                f("sources", "补充片源（可选）", "textarea", source_lines(post.get("anime_sources", [])),
                  required=False, maximum=MAX_SOURCE_TEXT, placeholder=SOURCE_HINT)]
            if target:
                return [_form("oxygen.edit_anime", "编辑番剧和片源", fields), *forms]
            return [_form("oxygen.publish_anime", "发布番剧卡", fields)]
        if section == "feature_flags":
            flags = self._snapshot(section, target)["flags"]
            return [_form("feature_flags.save", "手机功能开关", [
                f(item["key"], item["label"], "boolean", flags.get(item["key"], True),
                  group=item["group"]) for item in FEATURE_SPECS])]
        if section == "functions":
            forms = [_form("function.publish", "上传并发布功能", [f("upload_id", "功能 ZIP", "file",
                maximum=MAX_PACKAGE_SIZE, max_bytes=MAX_PACKAGE_SIZE, transport="chunks", upload=True,
                purpose="function"), f("cover_upload_id", "功能封面图", "file",
                maximum=MAX_COVER_SIZE, max_bytes=MAX_COVER_SIZE, transport="chunks", upload=True,
                purpose="function_cover")], True)]
            if target:
                self._target(target, {row["id"]: row for row in self._snapshot(section, target)})
                forms.append(_form("function.unpublish", "下架功能", [], True))
            return forms
        if section in ("feedback", "appeals"):
            state = self._snapshot(section, target).get("status")
            if state == "new" and section == "feedback":
                return [_form("feedback.accept", "受理反馈")]
            if state == "pending" and section == "feedback":
                return [_form("feedback.resolve", "已解决", [f("resolution", "处理说明", "textarea", maximum=5000)], True)]
            if state == "pending" and section == "appeals":
                field = f("reason", "处理理由", "textarea", maximum=1000)
                return [_form("appeal.approve", "同意并解封", [field], True),
                        _form("appeal.reject", "不同意", [field], True)]
            return []
        if section == "users":
            if not target:
                return []
            self._target(target, self._read("USER_DB"))
            return [
                _form("user.rename", "修改昵称", [f("nickname", "昵称", value=self._read("PROFILE_DB").get(target, ""), maximum=50)]),
                _form("user.password", "重置密码", [f("password", "新密码", "password", maximum=128)], True),
                _form("user.ban", "封禁账号", [f("mode", "封禁类型", "choice", "chat", options=_MODES),
                    f("amount", "封禁时长", "integer", 1, minimum=1, maximum=876000),
                    f("unit", "单位", "choice", "天", options=_UNITS),
                    f("reason", "封禁理由", "textarea", maximum=2000)], True),
                _form("user.unban", "解除封禁", destructive=True),
                _form("user.plus", "开通 / 续期 / 关闭 Plus", [f("enabled", "启用 Plus", "boolean", True),
                    f("amount", "开通或续期时长", "integer", 30, minimum=1, maximum=36525),
                    f("unit", "单位", "choice", "天", options=[("小时", "小时"), ("天", "天"), ("星期", "星期")])], True),
                _form("user.delete", "注销这个用户", destructive=True)]
        if section == "rooms":
            if not target:
                return []
            self._target(target, self._read("CHAT_DB"))
            return [_form("message.delete", "删除指定消息", [f("message_id", "消息编号", maximum=160)], True),
                    _form("room.clear", "清空这个会话的全部记录", destructive=True)]
        if section == "groups":
            if not target:
                return []
            group = self._target(target, self._read("GROUP_DB"))
            return [_form("group.rename", "修改群名称", [f("name", "群名称", value=group.get("name", ""), maximum=30)]),
                    _form("group.kick", "移除群成员", [f("member", "成员账号", maximum=160)], True),
                    _form("group.assistant", "设置群助手", [f("enabled", "启用群助手", "boolean", group.get("ai_enabled", True)),
                        f("name", "群助手名称", value=group.get("ai_name") or "小基米", maximum=20),
                        f("mode", "群助手模式", "choice", group.get("ai_mode", "single"),
                          options=[("single", "单次询问"), ("chat", "聊天模式（群主须有 Plus）")])]),
                    _form("group.disband", "解散这个群聊", destructive=True)]
        if section == "announcements":
            return [_form("announcement.save", "保存并发布公告", [f("content", "公告内容", "textarea",
                          self._snapshot(section, target), required=False, maximum=200000)], True)]
        if section == "policies":
            store = self._read("POLICY_DB")
            draft = draft_values(store)
            kinds = [("agreement", "用户协议"), ("privacy", "隐私政策")]
            fields = []
            word_label = self.backend.get("policy_word_label")
            for key, title in kinds:
                body = draft.get(key, "")
                preview_id = document_id(body)
                try:
                    label = word_label(body) if word_label else ""
                except PolicyImportError:
                    label = "原 Word 排版文件不完整，请重新导入或填写正文"
                    preview_id = None
                if label:
                    fields.append(f(key, f"{title} · {label}", "textarea", "", required=False,
                                    maximum=200000, preview_id=preview_id,
                                    placeholder="留空保留 Word 排版，也可以输入文字替换文档"))
                else:
                    fields.append(f(key, title, "textarea", body, maximum=200000))
            return [_form("policy.import_word", "上传 Word 到协议草稿", [
                        f("kind", "导入到", "choice", target if target in dict(kinds) else "agreement", options=kinds),
                        f("upload_id", "Word 文档（.docx 或 .doc，最多 16 MB）", "file",
                          maximum=MAX_POLICY_WORD, max_bytes=MAX_POLICY_WORD, transport="chunks",
                          upload=True, purpose="policy_word")]),
                    _form("policy.draft", "保存协议草稿", fields), _form("policy.publish", "发布新版协议", fields, True)]
        if section == "ai":
            if target.startswith("speech:"):
                return self._speech_forms(target)
            profiles = self._read("AI_SERVICES_DB").get("profiles", [])
            profile = next((p for p in profiles if p.get("id") == target), {})
            if target and not profile:
                raise ActionError("该 AI 服务已不存在。", 404, "TARGET_NOT_FOUND")
            fields = [f("id", "服务编号（新建可留空）", value=profile.get("id", ""), required=False, maximum=80),
                      f("name", "向用户显示的名称", value=profile.get("name", ""), maximum=80),
                      f("provider", "服务类型", "choice", profile.get("provider", "deepseek"),
                        options=[("deepseek", "DeepSeek"), ("zhipu", "智谱"), ("openai_compatible", "OpenAI 兼容接口")]),
                      f("base_url", "API 地址", value=profile.get("base_url", "https://api.deepseek.com"), maximum=2048),
                      f("model", "模型名称", value=profile.get("model", ""), maximum=160),
                      f("api_key", "API key（编辑时留空保留原 key）", "password", required=False, maximum=8192),
                      f("web_search", "允许模型联网检索", "boolean", profile.get("web_search", False)),
                      f("plus_only", "Plus 专享", "boolean", profile.get("plus_only", False))]
            forms = [_form("ai.save", "保存 AI 服务", fields)]
            if target:
                forms.append(_form("ai.delete", "删除这个 AI 服务", destructive=True))
            published = self._read("AI_SERVICES_DB").get("published") or {}
            active = published.get("profiles", [published.get("profile")])
            identifiers = [p.get("id", "") for p in active if isinstance(p, dict)]
            forms.append(_form("ai.publish", "发布启用的 AI 服务", [
                f("profile_ids", "启用的服务编号（每行一个；留空全部停用）", "textarea", "\n".join(identifiers), required=False, maximum=3000),
                f("default_id", "默认服务编号", value=published.get("default_id", identifiers[0] if identifiers else ""), required=False, maximum=80)], True))
            if not target and callable(self.backend.get("load_speech_service_store")):
                forms.extend(self._speech_forms(target))
            return forms
        if section == "plus":
            store = self._read("PLUS_DB")
            return [_form("plus.policy", "保存 Plus 与普通额度规则", [
                f("free_question_limit", "普通用户总次数", "integer", store.get("free_question_limit") or 0, maximum=1000000000),
                f("plus_question_limit", "Plus 用户总次数", "integer", store.get("plus_question_limit") or 0, maximum=1000000000),
                f("reset_seconds", "自动重置间隔（秒，0 为不自动重置）", "integer", store.get("reset_seconds") or 0, maximum=366 * 86400),
                f("reset_anchor", "首次重置时间（服务器本地时间，例如 2026-11-01 00:00）", value=self._date(store.get("reset_anchor")), required=False, maximum=40)], True),
                _form("plus.price", "设置订阅价格", [f("price", "价格", value=(store.get("offer") or {}).get("price", ""), maximum=80)]),
                _form("plus.code", "更换收款码", [f("image", "收款码图片", "file", maximum=2 * 1024 * 1024, max_bytes=2 * 1024 * 1024)]),
                _form("plus.code_delete", "删除收款码", destructive=True)]
        if section == "moderation":
            rules = self.backend.get("load_moderation_rules", lambda: self._read("MODERATION_CONFIG"))()
            forms = [_form("moderation.words", "编辑违禁词", [
                         f("level", "违规级别", "choice", "light", options=_WORD_LEVELS.items()),
                         f("operation", "操作", "choice", "add", options=[("add", "添加"), ("remove", "移除")]),
                         f("words", "违禁词（每行一个）", "textarea", maximum=5000 * 201)], True),
                     _form("moderation.save", "编辑完整处罚规则（JSON）", [f("rules", "四级规则（JSON）", "json", rules, maximum=2 * 1024 * 1024)], True),
                     _form("moderation.history_delete", "删除一条处罚 / 解禁记录", [f("user_id", "用户账号", value=target, maximum=160),
                         f("index", "记录序号（从 1 开始）", "integer", 1, minimum=1, maximum=1000000000)], True),
                     _form("moderation.history_clear", "清空指定用户的处罚 / 解禁记录", [f("user_id", "用户账号", value=target, maximum=160)], True)]
            return forms
        if section == "videos":
            entries = self._read("VIDEO_DB")
            value = entries.get(target, []) if target else []
            return [_form("video.save", "新增 / 修改信息库条目", [f("entry_id", "关键词 / 条目名称", value=target, maximum=200),
                         f("value", "条目内容（JSON）", "json", value, maximum=1024 * 1024)]),
                    _form("video.delete", "删除信息库条目", [f("entry_id", "关键词 / 条目名称", value=target, maximum=200)], True)]
        if section == "updates":
            channel = target if target in {c[0] for c in _CHANNELS} else "mobile"
            current = self._read("VERSION_FILE").get(channel, {})
            common = [f("channel", "发布渠道", "choice", channel, options=_CHANNELS),
                      f("version", "展示版本", value=current.get("display_version") or current.get("version", ""), maximum=120),
                      f("notes", "更新说明", "textarea", current.get("notes", ""), required=False, maximum=20000),
                      f("allow_hot", "自动生成热更新、差分与压缩下载（手机 APK）", "boolean", True)]
            return [_form("update.publish", "上传文件并发布更新", [*common,
                        f("upload_id", "更新文件", "file", maximum=MAX_UPLOAD, max_bytes=MAX_UPLOAD, transport="chunks", upload=True)], True),
                    _form("update.publish_url", "通过下载地址发布更新", [*common,
                        f("download_url", "完整下载地址", maximum=2048)], True),
                    _form("update.edit", "修改当前更新说明", [f("channel", "渠道", "choice", channel, options=_CHANNELS),
                        f("notes", "更新说明", "textarea", current.get("notes", ""), required=False, maximum=20000)]),
                    _form("update.withdraw", "撤回当前渠道更新", [f("channel", "渠道", "choice", channel, options=_CHANNELS)], True)]
        raise ActionError("未找到该管理功能。", 404, "NOT_FOUND")

    @staticmethod
    def _date(value):
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(value)) if isinstance(value, (int, float)) and value > 0 else ""

    def _validate(self, fields, values):
        # 类型校验拒绝布尔冒充整数、未知字段及越界文件；大文件字段只引用上传编号，不接收路径。
        if not isinstance(values, dict) or set(values) - {f["name"] for f in fields}:
            raise ActionError("表单字段无效，请重新打开操作界面。")
        result = {}
        for field in fields:
            name, kind = field["name"], field["type"]
            value = values.get(name, field.get("value"))
            empty = value is None or value == ""
            if empty and not field["required"]:
                result[name] = ""
                continue
            if empty:
                raise ActionError(f"请填写{field['label']}。")
            if kind == "integer":
                if type(value) is not int:
                    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}", value.strip()):
                        raise ActionError(f"{field['label']}必须是整数。")
                    value = int(value)
                if not field["minimum"] <= value <= field["maximum"]:
                    raise ActionError(f"{field['label']}超出允许范围。")
            elif kind == "boolean":
                if type(value) is not bool:
                    raise ActionError(f"{field['label']}开关值无效。")
            elif kind == "choice":
                if not isinstance(value, str) or value not in {o["value"] for o in field["options"]}:
                    raise ActionError(f"请选择有效的{field['label']}。")
            elif kind == "json":
                if isinstance(value, str):
                    try:
                        value = json.loads(value)
                    except ValueError as exc:
                        raise ActionError(f"{field['label']}不是有效 JSON。") from exc
                if not isinstance(value, (dict, list)) or len(_canonical(value)) > field["maximum"]:
                    raise ActionError(f"{field['label']}格式无效或内容过大。")
            elif kind == "file":
                if field.get("upload"):
                    if not isinstance(value, str) or not _ID.fullmatch(value):
                        raise ActionError(f"{field['label']}尚未上传完成。")
                else:
                    if not isinstance(value, dict) or set(value) - {"name", "base64"} or not isinstance(value.get("base64"), str):
                        raise ActionError("请选择有效的图片。")
                    encoded = value["base64"]
                    if len(encoded) > (field["maximum"] + 2) // 3 * 4:
                        raise ActionError("图片超过大小限制。")
                    try:
                        value = base64.b64decode(encoded, validate=True)
                    except ValueError as exc:
                        raise ActionError("图片编码无效。") from exc
                    if not 0 < len(value) <= field["maximum"]:
                        raise ActionError("图片为空或超过大小限制。")
            else:
                if not isinstance(value, str) or len(value) > field["maximum"] or "\x00" in value:
                    raise ActionError(f"{field['label']}格式无效或长度过长。")
                if kind not in {"textarea", "password"}:
                    value = value.strip()
            result[name] = value
        return result

    def execute(self, action, body):
        # 固定顺序：账号+请求号去重 -> 数据锁内验版本/二次确认/字段 -> 执行业务 -> 缓存结果并审计。
        # 回执仅驻内存且有容量/时效，不能当作永久 exactly-once 保证；不确定失败也缓存避免立即重放。
        if action not in _SECTIONS:
            raise ActionError("未找到该管理操作。", 404, "NOT_FOUND")
        if not isinstance(body, dict) or set(body) - {"request_id", "target_id", "revision", "confirmed", "values"}:
            raise ActionError("请求格式无效。")
        identifier, target = body.get("request_id"), body.get("target_id", "")
        if not isinstance(identifier, str) or not _ID.fullmatch(identifier):
            raise ActionError("操作编号无效，请重新提交。")
        if not isinstance(target, str) or len(target) > 200:
            raise ActionError("操作对象无效。")
        signature = hashlib.sha256(_canonical({"action": action, "body": body})).digest()
        receipt_key = (self._principal(), identifier)
        with self._lock:
            self._clean_receipts()
            if receipt_key in self._receipts:
                # 成功写入会改变 revision，所以回执查询必须在检查当前版本之前。
                # 例如发布已受理但手机没收到响应，原样重试应取回同一个任务号。
                previous = self._receipts[receipt_key]
                if previous[1] != signature:
                    raise ActionError("操作编号已用于其他内容，请重新提交。", 409, "REQUEST_CONFLICT")
                if previous[3] is not None:
                    message, status, code = previous[3]
                    raise ActionError(message, status, code)
                return copy.deepcopy(previous[2])
            section = _SECTIONS[action]
            with self.service._db_lock():
                current = self._revision(section, target)
                if body.get("revision") != current:
                    raise ActionError("内容已被其他操作更改，请刷新后重新提交。", 409, "REVISION_CONFLICT")
                form = next((form for form in self._forms(section, target) if form["id"] == action), None)
                # _SECTIONS 仅说明动作属于哪个分区。当前目标和状态还要允许该动作，
                # 例如某条待处理记录已被另一位管理员解决，不能照旧按钮再次执行。
                if form is None:
                    raise ActionError("请先选择对应的用户、会话或群聊。")
                if form["destructive"] and body.get("confirmed") is not True:
                    raise ActionError("请先确认此操作。", 400, "CONFIRMATION_REQUIRED")
                values = self._validate(form["fields"], body.get("values", {}))
                audit_target = self._operation_target(action, target, values)
                # Keep a readable snapshot before deleting or renaming the object.
                target_label = ""
                if action in {"user.delete", "user.rename", "group.disband", "group.rename", "ai.delete",
                              "speech.delete", "speech.select", "video.delete", "function.unpublish"}:
                    target_label = self.service.audit_target_resolver()(action, audit_target)
                audit = (action, audit_target, identifier, self._audit_actor(), target_label)
                asynchronous = action in {"update.publish", "update.publish_url", "update.withdraw",
                                          "function.publish", "function.unpublish", "policy.import_word"}
                try:
                    if asynchronous:
                        result = self._start_publication(action, values, audit)
                    elif action == "feature_flags.save":
                        # Desktop edits use the same store revision check atomically.
                        try:
                            self.backend["feature_flags"].update(values, expected_revision=current)
                        except ValueError as exc:
                            raise ActionError(str(exc), 409, "REVISION_CONFLICT") from exc
                        result = {"msg": "功能开关已发布，手机联网同步后生效。"}
                    else:
                        result = getattr(self, "_do_" + action.replace(".", "_"))(target, values)
                except Exception as exc:
                    if isinstance(exc, ActionError):
                        failure = (str(exc), exc.status, exc.code)
                    elif isinstance(exc, PolicyImportError):
                        failure = (str(exc), 400, "POLICY_IMPORT_ERROR")
                    elif isinstance(exc, (ValueError, TypeError, KeyError)):
                        failure = ("参数或现有配置无效，请刷新后检查表单。", 400, "INVALID_VALUES")
                    else:
                        failure = ("操作暂时无法完成，请刷新核对结果后重试。", 503, "ACTION_UNAVAILABLE")
                    # Store even failed attempts: a helper may have written part
                    # of a multi-file change before raising. A transport retry
                    # must never run that operation (or audit it) a second time.
                    self._receipts[receipt_key] = (time.monotonic(), signature, None, failure)
                    self._record_operation(audit, False)
                    raise ActionError(*failure) from exc
                result = {"status": "success", "msg": "操作已完成。", **(result or {})}
                self.service._status_until = 0
            self._receipts[receipt_key] = (time.monotonic(), signature, copy.deepcopy(result), None)
            if not asynchronous and not self._record_operation(audit, True):
                result["msg"] += " 管理记录写入失败，请在服务端检查磁盘空间。"
                self._receipts[receipt_key] = (time.monotonic(), signature, copy.deepcopy(result), None)
            return result

    @staticmethod
    def _audit_actor():
        principal = getattr(g, "remote_admin_principal", {})
        return {key: principal[key] for key in ("id", "username", "session_id", "expires_at", "generation")
                if isinstance(principal, dict) and key in principal}

    @staticmethod
    def _operation_target(action, target, values):
        # 审计需要能定位对象，但 values 还可能含密码、密钥、用户正文等私密内容。
        # 新动作在这里提取最小必要标识，再由 RemoteAdminService.audit_target_resolver
        # 转成可读名称。不要将整张表单或上传内容作为管理记录的描述。
        # Explicit identifiers only. Never serialize values, exception text,
        # URLs, entered passwords, API keys, message bodies or policy contents.
        if action.startswith("update."):
            target = values["channel"]
        elif action == "feature_flags.save":
            target = "手机功能开关"
        elif action == "oxygen.publish_anime":
            target = "Bangumi 条目 " + values["subject_id"]
        elif action == "function.publish":
            target = "功能库"
        elif action == "policy.import_word":
            target = values["kind"]
        elif action == "moderation.words":
            verb = "添加" if values["operation"] == "add" else "移除"
            target = verb + _WORD_LEVELS[values["level"]] + "违禁词"
        elif action.startswith("moderation.history_"):
            target = values["user_id"]
            if action.endswith("delete"):
                target += " / " + str(values["index"])
        elif action.startswith("video."):
            target = values["entry_id"]
        elif action == "message.delete":
            target += " / " + values["message_id"]
        elif action == "group.kick":
            target += " / " + values["member"]
        elif action == "ai.save":
            target = target or values["id"] or "新建服务"
        elif action == "speech.select":
            target = "" if values["active_id"] == ":off" else "speech:" + values["active_id"]
        return "".join(c for c in target if not unicodedata.category(c).startswith("C"))[:200]

    def _record_operation(self, audit, success):
        action, target, identifier, actor, label = audit
        try:
            self.service.audit_operation(action, target, success, identifier, actor=actor, target_label=label)
            return True
        except Exception:
            # Do not turn a completed mutation into a retryable failure just
            # because logging failed; the caller reports this separately.
            return False

    def _clean_receipts(self):
        # 时间窗限制旧响应保留时间，数量上限限制短时间高频请求的内存占用。
        # 即使未到超时时间也可能因容量被淘汰，客户端断线后仍需先查操作结果。
        now = time.monotonic()
        for key in list(self._receipts):
            if now - self._receipts[key][0] > 600:
                del self._receipts[key]
        while len(self._receipts) >= 256:
            self._receipts.popitem(last=False)

    def _do_oxygen_hide(self, target, v):
        self.backend["oxygen_feed"].unpublish(target)

    def _do_oxygen_publish_anime(self, target, v):
        self.backend["oxygen_feed"].publish_anime(v["subject_id"], v["title"], v["description"], v["sources"])

    def _do_oxygen_edit_anime(self, target, v):
        self.backend["oxygen_feed"].publish_anime(v["subject_id"], v["title"], v["description"], v["sources"],
                                                  post_id=target)

    def _do_feedback_accept(self, target, v):
        self.backend["feedback_service"].accept(target)

    def _do_feedback_resolve(self, target, v):
        self.backend["feedback_service"].resolve(target, v["resolution"])

    def _do_appeal_approve(self, target, v):
        self._call("review_ban_appeal", target, "approved", v["reason"])

    def _do_appeal_reject(self, target, v):
        self._call("review_ban_appeal", target, "rejected", v["reason"])

    def _do_user_rename(self, target, v):
        self._target(target, self._read("USER_DB"))
        value = v["nickname"]
        if not value or any(unicodedata.category(c).startswith("C") for c in value):
            raise ActionError("昵称不能包含换行或控制字符。")
        profiles = self._read("PROFILE_DB")
        profiles[target] = value
        self._save("PROFILE_DB", profiles)

    def _do_user_password(self, target, v):
        users = self._read("USER_DB")
        self._target(target, users)
        if len(v["password"]) < 6:
            raise ActionError("新密码至少需要 6 个字符。")
        users[target] = v["password"]
        self._save("USER_DB", users)

    def _do_user_ban(self, target, v):
        self._call("set_account_ban", target, v["amount"], v["unit"], mode=v["mode"],
                   reason=v["reason"], source="远程管理员")

    def _do_user_unban(self, target, v):
        self._target(target, self._read("USER_DB"))
        self._call("release_account_ban", target)

    def _do_user_plus(self, target, v):
        seconds = v["amount"] * {"小时": 3600, "天": 86400, "星期": 604800}[v["unit"]]
        self._call("set_user_plus", target, v["enabled"], seconds if v["enabled"] else None)

    def _remove_group(self, group_id, groups, chats, read):
        groups.pop(group_id, None)
        room_id = f"group:{group_id}"
        chats.pop(room_id, None)
        for states in read.values():
            if isinstance(states, dict):
                states.pop(room_id, None)

    def _do_user_delete(self, target, v):
        users = self._read("USER_DB")
        self._target(target, users)
        self._call("delete_account_data", target, users)
        self.backend.get("online_users_map", {}).pop(target, None)

    def _do_message_delete(self, target, v):
        # 管理删除写回撤回占位，不压缩消息数组，以维持增量拉取游标和消息标识的稳定性。
        chats = self._read("CHAT_DB")
        messages = self._target(target, chats)
        message = next((m for m in messages if m.get("id") == v["message_id"]), None)
        if message is None:
            raise ActionError("没有找到该消息，请确认消息编号。", 404, "TARGET_NOT_FOUND")
        # Retain index/id/sender so incremental mobile cursors remain valid.
        message.update(type="recalled", msg="管理员已删除该消息", media_url="", share_data=None,
                       recalled_at=int(time.time() * 1000), recalled_by="__admin__")
        self._save("CHAT_DB", chats)

    def _do_room_clear(self, target, v):
        chats = self._read("CHAT_DB")
        self._target(target, chats)
        chats[target] = []
        read = self._read("READ_DB")
        for states in read.values():
            if isinstance(states, dict):
                states.pop(target, None)
        self._save("CHAT_DB", chats)
        self._save("READ_DB", read)

    def _do_group_rename(self, target, v):
        groups = self._read("GROUP_DB")
        group = self._target(target, groups)
        if not v["name"] or any(ord(c) < 32 for c in v["name"]):
            raise ActionError("群名称不能包含换行或控制字符。")
        group["name"] = v["name"]
        self._save("GROUP_DB", groups)

    def _do_group_disband(self, target, v):
        groups, chats, read = self._read("GROUP_DB"), self._read("CHAT_DB"), self._read("READ_DB")
        self._target(target, groups)
        self._remove_group(target, groups, chats, read)
        self._save("GROUP_DB", groups)
        self._save("CHAT_DB", chats)
        self._save("READ_DB", read)

    def _do_group_kick(self, target, v):
        groups = self._read("GROUP_DB")
        group = self._target(target, groups)
        if v["member"] == group.get("owner"):
            raise ActionError("不能移除群主，请使用解散群聊。")
        if v["member"] not in group.get("members", []):
            raise ActionError("该用户已不在群内。", 404, "TARGET_NOT_FOUND")
        group["members"].remove(v["member"])
        self._save("GROUP_DB", groups)

    def _do_group_assistant(self, target, v):
        # 配置变化推进 ai_revision，让旧回答任务识别过期；关闭时把已显示的等待消息转为终止说明。
        groups, chats = self._read("GROUP_DB"), self._read("CHAT_DB")
        group = self._target(target, groups)
        if "@" in v["name"] or not v["name"] or any(unicodedata.category(c).startswith("C") or unicodedata.category(c) in {"Zl", "Zp"} for c in v["name"]):
            raise ActionError("群助手名称不能含 @、换行或控制字符。")
        if v["mode"] == "chat" and not self._call("plus_status_for", group.get("owner"))["enabled"]:
            raise ActionError("聊天模式需要群主具有有效 Plus 权限。")
        changed = group.get("ai_name", "小基米") != v["name"] or group.get("ai_mode", "single") != v["mode"] or group.get("ai_enabled", True) != v["enabled"]
        group.update(ai_name=v["name"], ai_mode=v["mode"], ai_enabled=v["enabled"])
        if changed:
            group.update(ai_revision=secrets.token_hex(16), ai_chat_active=False,
                         ai_chat_last_interaction=0, ai_chat_silent_rounds=0)
        if not v["enabled"]:
            for message in chats.get(f"group:{target}", []):
                if message.get("sender") == self.backend.get("JIMI_AI_ID", "__jimi_ai__") and message.get("type") == "ai_typing":
                    message.update(type="text", msg="管理员已关闭群助手，本次回答已停止。", ai_cancelled=True,
                                   completed_at=int(time.time() * 1000))
        self._save("GROUP_DB", groups)
        self._save("CHAT_DB", chats)

    def _do_announcement_save(self, target, v):
        path = Path(self.backend["ANNOUNCE_FILE"])
        handle, temp = tempfile.mkstemp(prefix=".announcement-", dir=path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(v["content"])
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.remove(temp)

    def _policy_values(self, values):
        # An empty editor for a Word draft keeps the server-owned reference.
        # The request revision and DB lock protect it across save and publish.
        store = self._read("POLICY_DB")
        draft = draft_values(store)
        return [values[k] or draft.get(k, "") for k in ("agreement", "privacy")]

    def _do_policy_draft(self, target, v):
        self._call("save_policy_draft", *self._policy_values(v))

    def _do_policy_publish(self, target, v):
        self._call("publish_policies", *self._policy_values(v))

    def _do_speech_save(self, target, v):
        identifier = target.removeprefix("speech:") if target else secrets.token_hex(16)
        saved = self._call("save_speech_service_profile", {**v, "id": identifier})
        active = self.service.speech_catalog()["active_id"] == identifier
        return {"id": "speech:" + saved["id"], "msg": "语音模型已更新。" if active else
                "语音模型已保存，请在「选择或停用小基米语音模型」中启用。"}

    def _do_speech_select(self, target, v):
        identifier = "" if v["active_id"] == ":off" else v["active_id"]
        self._call("select_speech_service", identifier)
        return {"msg": "下次朗读时使用选定的语音模型。" if identifier else "云端朗读已停用。"}

    def _do_speech_delete(self, target, v):
        self._call("delete_speech_service", target.removeprefix("speech:"))

    def _do_ai_save(self, target, v):
        # 编辑时空密钥表示保留现有值；保存草稿与发布启用分离，不能在此顺带调用外部 AI 服务。
        previous = next((p for p in self._read("AI_SERVICES_DB").get("profiles", []) if p.get("id") == (target or v["id"])), {})
        profile = dict(v)
        profile["id"] = target or v["id"] or secrets.token_hex(12)
        profile["api_key"] = v["api_key"] or previous.get("api_key", "")
        saved = self._call("save_ai_service_profile", profile)
        return {"id": saved["id"], "msg": "AI 服务已保存；发布后才会同步给用户。"}

    def _do_ai_delete(self, target, v):
        self._call("delete_ai_service", target)

    def _do_ai_publish(self, target, v):
        identifiers = [s.strip() for s in re.split(r"[,，\n]", v["profile_ids"]) if s.strip()]
        if len(identifiers) > 32 or len(identifiers) != len(set(identifiers)):
            raise ActionError("最多选择 32 个不重复的 AI 服务编号。")
        self._call("publish_ai_services", identifiers, v["default_id"] or None)

    def _do_plus_policy(self, target, v):
        anchor = None
        if v["reset_seconds"]:
            try:
                anchor = time.mktime(time.strptime(v["reset_anchor"], "%Y-%m-%d %H:%M"))
            except (ValueError, OverflowError) as exc:
                raise ActionError("请按示例填写首次重置日期和时间。") from exc
        self._call("save_plus_policy", v["free_question_limit"], v["reset_seconds"], anchor,
                   plus_question_limit=v["plus_question_limit"])

    def _do_plus_price(self, target, v):
        self._call("save_plus_offer_price", v["price"])

    def _do_plus_code(self, target, v):
        self._call("save_plus_payment_code", v["image"])

    def _do_plus_code_delete(self, target, v):
        self._call("delete_plus_payment_code")

    def _do_moderation_save(self, target, v):
        clean = self._call("validate_moderation_rules", v["rules"])
        self._save("MODERATION_CONFIG", clean)

    def _do_moderation_words(self, target, v):
        words = dict.fromkeys(line.strip() for line in v["words"].splitlines() if line.strip())
        if not words or len(words) > 5000 or any(len(word) > 200 for word in words):
            raise ActionError("请每行填写一个违禁词，每词最多 200 字，一次最多 5000 个。")
        rules = self._call("load_moderation_rules")
        rule = rules[v["level"]]
        previous = rule["words"]
        if v["operation"] == "add":
            rule["words"] = list(dict.fromkeys([*previous, *words]))
            verb = "添加"
        else:
            rule["words"] = [item for item in previous if item not in words]
            verb = "移除"
        changed = abs(len(rule["words"]) - len(previous))
        if changed:
            self._do_moderation_save(target, {"rules": rules})
        return {"msg": f"已{verb} {changed} 个{_WORD_LEVELS[v['level']]}违禁词。"}

    def _history(self, user_id):
        bans = self._read("BAN_DB")
        record = self._target(user_id, bans)
        if not isinstance(record.get("history", []), list):
            raise ActionError("处罚记录暂时无法读取。", 503, "ACTION_UNAVAILABLE")
        return bans, record

    def _do_moderation_history_delete(self, target, v):
        bans, record = self._history(v["user_id"])
        index = v["index"] - 1
        if index >= len(record.get("history", [])):
            raise ActionError("没有该序号的记录，请刷新核对。", 404, "TARGET_NOT_FOUND")
        del record["history"][index]
        self._save("BAN_DB", bans)

    def _do_moderation_history_clear(self, target, v):
        bans, record = self._history(v["user_id"])
        record["history"] = []
        self._save("BAN_DB", bans)

    def _do_video_save(self, target, v):
        entries = self._read("VIDEO_DB")
        entries[v["entry_id"]] = v["value"]
        self._save("VIDEO_DB", entries)

    def _do_video_delete(self, target, v):
        entries = self._read("VIDEO_DB")
        self._target(v["entry_id"], entries)
        del entries[v["entry_id"]]
        self._save("VIDEO_DB", entries)

    def _do_update_edit(self, target, v):
        # 本入口写旧式版本文件中的说明；签名发布快照为不可变记录，不能直接修改其签名字节。
        if self._publishing:
            raise ActionError("已有更新正在发布，请完成后再修改说明。", 409, "PUBLICATION_RUNNING")
        manifest = self._call("load_update_manifest", migrate=False)
        manifest[v["channel"]]["notes"] = v["notes"]
        self._save("VERSION_FILE", manifest)

    def _do_update_withdraw(self, target, v):
        if v["channel"] == "mobile":
            publisher = self.backend.get("mobile_update_publisher")
            if publisher is None:
                raise ActionError("更新发布器暂不可用。", 503, "ACTION_UNAVAILABLE")
            def commit(_envelope, _path):
                # Called with the publisher lock already held. Read the latest
                # other-channel state here, never before waiting for that lock.
                with self.service._db_lock():
                    previous = self._call("load_update_manifest", migrate=False)
                    manifest = copy.deepcopy(previous)
                    manifest["mobile"]["enabled"] = False
                    self._save("VERSION_FILE", manifest)
                return lambda: self._save("VERSION_FILE", previous)
            publisher.withdraw(commit_callback=commit)
        else:
            with self.service._db_lock():
                manifest = self._call("load_update_manifest", migrate=False)
                manifest[v["channel"]]["enabled"] = False
                self._save("VERSION_FILE", manifest)

    def _principal(self):
        account_id = getattr(g, "remote_admin_account_id", None)
        if account_id:
            return "account:" + str(account_id)
        return "legacy:" + hashlib.sha256(request.headers.get("Authorization", "").encode()).hexdigest()

    def _clean_uploads(self):
        now = time.monotonic()
        for identifier, upload in list(self._uploads.items()):
            if not upload.get("publishing") and now - upload["touched"] > UPLOAD_TTL:
                try:
                    self._drop_upload(identifier)
                except OSError:
                    # Windows can keep a completed file locked. Keep its budget reserved until deletion.
                    continue
        tracked = {upload["path"] for upload in self._uploads.values()}
        cutoff = time.time() - 86400
        try:
            for path in self.upload_dir.iterdir():
                if path in tracked or not re.fullmatch(r"[0-9a-f]{32}\.(?:apk|exe|zip|msi|bin|aab|png|jpg|jpeg|webp|gif|docx?)", path.name):
                    continue
                try:
                    if not path.is_symlink() and path.is_file() and path.stat().st_mtime < cutoff:
                        path.unlink(missing_ok=True)
                except OSError:
                    continue
        except OSError:
            pass  # The staging directory may not have been created yet.

    def _drop_upload(self, identifier):
        value = self._uploads.get(identifier)
        if value:
            path = value["path"]
            if path.parent.resolve() != self.upload_dir.resolve() or path.is_symlink():
                raise ActionError("上传文件位置无效。")
            path.unlink(missing_ok=True)
            self._uploads.pop(identifier, None)

    def begin_upload(self, body):
        # 服务端生成文件名并记录账号/用途/会话归属；容量预算按声明总大小计算，上传本身不发布。
        if not isinstance(body, dict):
            raise ActionError("上传信息无效。")
        name, size = body.get("filename"), body.get("size")
        purpose = body.get("purpose", "update")
        if not isinstance(purpose, str) or purpose not in {"update", "function", "function_cover", "policy_word"}:
            raise ActionError("上传用途无效。")
        if (not isinstance(name, str) or len(name) > 160 or name != Path(name).name
                or "/" in name or "\\" in name or any(ord(c) < 32 for c in name)
                or type(size) is not int or not 0 < size <= MAX_UPLOAD):
            raise ActionError("请选择不超过 1 GB 的有效更新文件。")
        suffix = Path(name).suffix.lower()
        if purpose == "policy_word" and (suffix not in {".doc", ".docx"} or size > MAX_POLICY_WORD):
            raise ActionError("请选择不超过 16 MB 的 DOCX 或 DOC 文档。")
        if purpose == "function" and (suffix != ".zip" or size > MAX_PACKAGE_SIZE):
            raise ActionError("功能请选择不超过 16 MB 的 ZIP 文件。")
        if purpose == "function_cover" and (suffix not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}
                                             or size > MAX_COVER_SIZE):
            raise ActionError("封面请选择不超过 8 MB 的 PNG、JPG、WebP 或 GIF 图片。")
        if purpose == "update" and suffix not in {".apk", ".exe", ".zip", ".msi", ".bin", ".aab"}:
            raise ActionError("此更新文件类型不受支持。")
        with self._lock:
            self._clean_uploads()
            if len(self._uploads) >= 4 or sum(u["size"] for u in self._uploads.values()) + size > 2 * MAX_UPLOAD:
                raise ActionError("已有上传任务，请完成或取消后再上传。", 429, "UPLOAD_LIMIT")
            self.upload_dir.mkdir(parents=True, exist_ok=True)
            identifier = secrets.token_hex(16)
            path = self.upload_dir / (identifier + suffix)
            with path.open("xb"):
                pass
            self._uploads[identifier] = {"path": path, "size": size, "offset": 0,
                "owner": self._principal(), "touched": time.monotonic(), "publishing": False,
                "purpose": purpose, "session": self._upload_session(), "filename": name}
            return {"status": "success", "upload": self._upload_view(identifier)}

    def _upload(self, identifier):
        value = self._uploads.get(identifier)
        if (not value or value["owner"] != self._principal()
                or (not value.get("publishing") and time.monotonic() - value["touched"] > UPLOAD_TTL)
                or (value.get("purpose") in {"function", "function_cover", "policy_word"}
                    and value.get("session") != self._upload_session())):
            raise ActionError("上传任务已过期或不存在，请重新选择文件。", 404, "UPLOAD_NOT_FOUND")
        return value

    def _upload_view(self, identifier):
        value = self._uploads[identifier]
        return {"id": identifier, "offset": value["offset"], "size": value["size"], "chunk_size": CHUNK_SIZE}

    def upload_status(self, identifier):
        with self._lock:
            self._upload(identifier)
            return {"status": "success", "upload": self._upload_view(identifier)}

    def upload_chunk(self, identifier):
        # 只接受当前尾部追加或内容完全一致的已写片段重传；拒绝间隙/部分重叠，避免错误续传拼接。
        offset = request.args.get("offset", "")
        if not re.fullmatch(r"[0-9]{1,12}", offset):
            raise ActionError("上传位置无效。")
        if request.content_length is not None and request.content_length > CHUNK_SIZE:
            raise ActionError("上传分块超过 4 MB。", 413, "UPLOAD_TOO_LARGE")
        raw = request.stream.read(CHUNK_SIZE + 1)
        if not 0 < len(raw) <= CHUNK_SIZE:
            raise ActionError("上传分块为空或超过 4 MB。", 413, "UPLOAD_TOO_LARGE")
        offset = int(offset)
        with self._lock:
            value = self._upload(identifier)
            if value["publishing"] or offset > value["offset"] or offset + len(raw) > value["size"]:
                raise ActionError("上传位置不一致，请查询当前进度后重试。", 409, "UPLOAD_OFFSET")
            if offset < value["offset"]:
                if offset + len(raw) > value["offset"]:
                    raise ActionError("上传位置重叠，请查询进度。", 409, "UPLOAD_OFFSET")
                with value["path"].open("rb") as stream:
                    stream.seek(offset)
                    if stream.read(len(raw)) != raw:
                        raise ActionError("重传分块内容不一致。", 409, "UPLOAD_OFFSET")
            else:
                with value["path"].open("r+b") as stream:
                    stream.seek(offset)
                    stream.write(raw)
                    stream.flush()
                value["offset"] += len(raw)
            value["touched"] = time.monotonic()
            return {"status": "success", "upload": self._upload_view(identifier)}

    def cancel_upload(self, identifier):
        with self._lock:
            value = self._upload(identifier)
            if value["publishing"]:
                raise ActionError("文件正在发布中，不能取消。", 409, "PUBLICATION_RUNNING")
            self._drop_upload(identifier)
        return {"status": "success", "msg": "上传已取消，临时文件已清理。"}

    def _start_publication(self, action, values, audit):
        # 验证完整上传与用途后交给后台任务；业务回调沿用桌面发布服务，不从手机执行任意脚本。
        if self._publishing:
            raise ActionError("已有更新正在发布，请稍后重试。", 409, "PUBLICATION_RUNNING")
        if action == "policy.import_word":
            upload_id, kind = values["upload_id"], values["kind"]
            upload = self._upload(upload_id)
            if (upload["purpose"] != "policy_word" or upload["offset"] != upload["size"]
                    or upload["path"].stat().st_size != upload["size"]):
                raise ActionError("Word 文档尚未完整上传，请重新选择。")
            store = self._read("POLICY_DB")
            previous = draft_values(store)[kind]
            # Word 转换在本次请求结束后仍可能运行。把开始时的草稿交给导入器复核，
            # 防止转换期间的另一次编辑被覆盖。任务完成后还需单独执行发布。
            def import_word():
                self._call("import_policy_word", kind, upload["path"], expected_value=previous,
                           filename=upload["filename"])
            return self._queue_job(import_word, upload_id, audit=audit, public_error=PolicyImportError,
                success_message="Word 已导入草稿。请在「管理操作」中选择「发布新版协议」后向用户生效。",
                failure_message="Word 协议导入失败，请检查文档并重试。",
                start_message="正在导入 Word 文档…")
        if action.startswith("function."):
            publisher = self._function_publisher()
            if action == "function.unpublish":
                return self._queue_job(lambda: publisher.unpublish(audit[1]), audit=audit,
                    success_message="功能已下架。", failure_message="功能下架失败，请刷新功能列表后重试。",
                    start_message="正在下架功能…")
            upload_id = values["upload_id"]
            upload = self._upload(upload_id)
            if (upload.get("purpose") != "function" or upload["size"] > MAX_PACKAGE_SIZE
                    or upload["path"].suffix != ".zip" or upload["offset"] != upload["size"]
                    or upload["path"].stat().st_size != upload["size"]):
                raise ActionError("功能 ZIP 尚未上传完成，请重新选择文件。")
            cover_id = values["cover_upload_id"]
            cover = self._upload(cover_id)
            if (cover.get("purpose") != "function_cover" or cover["size"] > MAX_COVER_SIZE
                    or cover["path"].suffix not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}
                    or cover["offset"] != cover["size"] or cover["path"].stat().st_size != cover["size"]):
                raise ActionError("功能封面图尚未上传完成，请重新选择图片。")
            return self._queue_job(lambda: publisher.publish(upload["path"], cover["path"]), upload_id,
                extra_upload_ids=(cover_id,), audit=audit,
                success_message="功能已签名发布，用户可在功能管理中下载。",
                failure_message="功能发布失败，请检查封面图片、ZIP 结构、function.json 与服务端签名配置。",
                start_message="正在校验并发布功能…")
        if action == "update.withdraw":
            return self._queue_job(lambda: self._do_update_withdraw("", values), audit=audit, success_message="更新已撤回。")
        callback = self.backend.get("perform_update_publication")
        if not callable(callback):
            raise ActionError("服务端尚不支持远程发布，请更新服务端。", 503, "ACTION_UNAVAILABLE")
        upload_id = values.get("upload_id") if action == "update.publish" else None
        upload = self._upload(upload_id) if upload_id else None
        if upload and upload.get("purpose", "update") != "update":
            raise ActionError("功能上传不能用于软件更新，请重新选择文件。")
        if upload and (upload["offset"] != upload["size"] or upload["path"].stat().st_size != upload["size"]):
            raise ActionError("更新文件尚未上传完成。")
        url = values.get("download_url", "")
        if url:
            parsed = urlsplit(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or any(c.isspace() for c in url):
                raise ActionError("请填写有效的 HTTP 或 HTTPS 下载地址。")
        if values["channel"] == "mobile" and upload and upload["path"].suffix != ".apk":
            raise ActionError("手机端更新请选择 APK 文件。")
        def publish():
            return callback(values["channel"], values["version"], values["notes"], url,
                            str(upload["path"]) if upload else "", values["allow_hot"])
        return self._queue_job(publish, upload_id, audit=audit, report_result=True)

    def _function_publisher(self):
        publisher = self.backend.get("function_publisher")
        if publisher is None:
            raise ActionError("服务端尚不支持功能发布，请更新服务端。", 503, "ACTION_UNAVAILABLE")
        return publisher

    @staticmethod
    def _upload_session():
        principal = getattr(g, "remote_admin_principal", {})
        return str(principal.get("session_id") or "") if isinstance(principal, dict) else ""

    def _queue_job(self, callback, upload_id=None, *, audit, extra_upload_ids=(), success_message="更新已发布。",
                   failure_message="更新发布失败，请检查 APK、签名配置或下载地址后重试。",
                   start_message="正在后台发布更新…", report_result=False, public_error=()):
        # 工作线程只带已复制的审计身份，不能访问请求上下文；运行期间锁定临时上传，完成后清理。
        # 任务与回执不持久化，服务重启后客户端需核对实际发布状态，不能把消失的任务直接重试。
        upload_ids = list(dict.fromkeys(([upload_id] if upload_id else []) + list(extra_upload_ids)))
        # 一个任务可同时占用多个上传，例如功能包及封面。统一登记才能在成功、
        # 转换失败及线程无法启动三条路径上同步释放或交还这些文件。
        uploads = [(key, self._upload(key)) for key in upload_ids]
        identifier, owner = secrets.token_hex(16), self._principal()
        while len(self._jobs) >= 32:
            old = next((k for k, j in self._jobs.items() if j["state"] != "running"), None)
            if old is None:
                raise ActionError("发布任务过多，请稍后重试。", 429, "PUBLICATION_LIMIT")
            self._jobs.pop(old)
        self._jobs[identifier] = {"id": identifier, "state": "running", "msg": start_message, "owner": owner}
        self._publishing = True
        for _, upload in uploads:
            upload["publishing"] = True

        def work():
            try:
                result = callback()
                message = result[:4000] if report_result and isinstance(result, str) and result else success_message
                state = "done"
            except public_error as exc:
                state, message = "error", str(exc)[:500]
            except Exception:
                state, message = "error", failure_message
            finally:
                if not self._record_operation(audit, state == "done"):
                    message += " 管理记录写入失败，请在服务端检查磁盘空间。"
                with self._lock:
                    self._publishing = False
                    self._jobs[identifier].update(state=state, msg=message)
                    self.service._status_until = 0
                    for key, upload in uploads:
                        upload["publishing"] = False
                        try:
                            self._drop_upload(key)
                        except OSError:
                            # Retry normal cleanup later if antivirus briefly
                            # holds the completed file; never lose ownership.
                            upload["touched"] = time.monotonic() - UPLOAD_TTL - 1

        try:
            threading.Thread(target=work, name="jimi-remote-publication", daemon=True).start()
        except Exception:
            self._jobs.pop(identifier, None)
            self._publishing = False
            for _, upload in uploads:
                upload["publishing"] = False
            raise
        return {"msg": start_message, "job": {"id": identifier, "state": "running"}}

    def job(self, identifier):
        with self._lock:
            value = self._jobs.get(identifier)
            if value is None or value["owner"] != self._principal():
                raise ActionError("没有找到该发布任务。", 404, "JOB_NOT_FOUND")
            return {"status": "success", "job": {k: value[k] for k in ("id", "state", "msg")}}


def install_remote_actions(blueprint, service):
    """Attach only to the existing authenticated administrator blueprint."""
    manager = RemoteActions(service)

    def respond(callback):
        def wrapped(*args, **kwargs):
            try:
                return jsonify(callback(*args, **kwargs))
            except ActionError as exc:
                return jsonify(status="error", code=exc.code, msg=str(exc)), exc.status
            except (ValueError, TypeError, KeyError):
                return jsonify(status="error", code="INVALID_VALUES", msg="参数或现有配置无效，请刷新后检查表单。"), 400
            except Exception:
                return jsonify(status="error", code="ACTION_UNAVAILABLE", msg="操作暂时无法完成，请稍后重试。"), 503
        return wrapped

    routes = [
        ("/manage/<section>", "manage", lambda section: manager.manage(section, request.args.get("target_id", "")), ["GET"]),
        ("/manage/policies/draft/<kind>/<identifier>/<int:page>", "draft_preview", manager.draft_preview, ["GET"]),
        ("/actions/<action>", "action", lambda action: manager.execute(action, request.get_json(silent=True)), ["POST"]),
        ("/uploads/begin", "begin", lambda: manager.begin_upload(request.get_json(silent=True)), ["POST"]),
        ("/uploads/<identifier>", "upload_status", manager.upload_status, ["GET"]),
        ("/uploads/<identifier>/chunks", "chunk", manager.upload_chunk, ["PUT"]),
        ("/uploads/<identifier>/cancel", "cancel_upload", manager.cancel_upload, ["POST"]),
        ("/manage/jobs/<identifier>", "job", manager.job, ["GET"]),
    ]
    for path, endpoint, callback, methods in routes:
        blueprint.add_url_rule(path, "control_" + endpoint, respond(callback), methods=methods)
    return manager
