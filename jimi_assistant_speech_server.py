"""Administrator-selected cloud narration. Only this server holds speech keys."""
import base64
from collections import OrderedDict, deque
from hashlib import sha256
import http.client
import json
from pathlib import Path
import re
import threading
import time
from urllib.parse import urlsplit

from flask import Blueprint, Response, jsonify, request

from jimi_feature_flags import effective_enabled
from jimi_oxygen_server import OxygenError
from jimi_secure_groups_server import transport_peer, VaultError


MAX_AUDIO = 8 * 1024 * 1024
DASH_PATH = "/services/aigc/multimodal-generation/generation"


def _profile(values, previous=None):
    result = {}
    for key, limit in (("id", 80), ("name", 80), ("base_url", 2048), ("model", 160),
                       ("voice", 512), ("api_key", 8192)):
        item = values.get(key, "")
        if not isinstance(item, str) or len(item) > limit or not item.strip().isprintable():
            raise ValueError("语音模型字段格式或长度不正确")
        result[key] = item.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", result["id"]):
        raise ValueError("语音模型编号无效")
    if not result["name"] or not result["model"]:
        raise ValueError("请填写展示名称和模型 ID")
    address = result["base_url"].rstrip("/")
    try:
        url = urlsplit(address)
        valid = (url.scheme == "https" and url.hostname and url.username is None
                 and url.port != 0 and address.isascii() and not re.search(r"[\s\\?#]", address))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("请填写不含登录信息和查询参数的 HTTPS 接口地址")
    result["base_url"] = address
    voices = [part.strip() for part in result["voice"].replace("，", ",").split(",")]
    if (len(voices) > 12 or len(set(voices)) != len(voices)
            or any(not voice or len(voice) > 100 for voice in voices)):
        raise ValueError("请填写 1 至 12 个不重复的音色 ID，以逗号分隔")
    result["voice"] = ",".join(voices)
    # 编辑时不把旧密钥回填给管理页面。空白仅代表“沿用原地址的凭据”，更换地址时哪怕
    # 只是路径发生变化也要重新填写，避免把原供应商密钥意外发给另一接口。
    if not result["api_key"] and previous and address == previous["base_url"]:
        result["api_key"] = previous["api_key"]
    if not re.fullmatch(r"[!-~]+", result["api_key"]):
        raise ValueError("请填写 API Key，更换接口地址时必须重新填写")
    return result


class SpeechServices:
    """Keep the chat model publication and paid speech credentials separate."""

    def __init__(self, path, lock, save_db):
        self.path, self.lock, self.save_db = path, lock, save_db

    def _read(self):
        try:
            store = json.loads(Path(self.path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"schema": 1, "profiles": [], "active_id": ""}
        if (not isinstance(store, dict) or store.get("schema") != 1
                or not isinstance(store.get("profiles"), list)
                or not all(isinstance(p, dict) for p in store["profiles"])):
            raise ValueError("语音模型配置损坏")
        profiles = [_profile(p) for p in store["profiles"]]
        ids = {p["id"] for p in profiles}
        active = store.get("active_id")
        if len(ids) != len(profiles) or not isinstance(active, str) or (active and active not in ids):
            raise ValueError("语音模型编号冲突或当前模型不存在")
        return {"schema": 1, "profiles": profiles, "active_id": active}

    def load(self):
        with self.lock:
            return self._read()

    # save 修改配置内容，select 单独改变 active_id。新建一项不会自动切换。编辑当前项时，
    # 下一次 active() 就会读到新值。删除当前项会停用朗读，避免自动换到另一个付费供应商。
    def save(self, profile):
        with self.lock:
            store = self._read()
            profiles = store["profiles"]
            old = next((p for p in profiles if p["id"] == profile.get("id")), None)
            new = _profile(profile, old)
            if old:
                profiles[profiles.index(old)] = new
            else:
                profiles.append(new)
            self.save_db(self.path, store)
            return new

    def select(self, identifier):
        with self.lock:
            store = self._read()
            if identifier != "" and not any(p["id"] == identifier for p in store["profiles"]):
                raise ValueError("语音模型已不存在，请刷新")
            store["active_id"] = identifier
            self.save_db(self.path, store)

    def delete(self, identifier):
        with self.lock:
            store = self._read()
            remaining = [p for p in store["profiles"] if p["id"] != identifier]
            if len(remaining) == len(store["profiles"]):
                raise ValueError("语音模型已不存在，请刷新")
            store["profiles"] = remaining
            if store["active_id"] == identifier:
                store["active_id"] = ""
            self.save_db(self.path, store)

    def active(self):
        store = self.load()
        return next((p for p in store["profiles"] if p["id"] == store["active_id"]), None)

    # 这里只向手机列出展示名称与音色。调用凭据和提供商地址保留在服务端，
    # 排查手机没有音色选项时先确认管理端已经选中一条有效配置。
    def public_config(self):
        try:
            profile = self.active()
        except (ValueError, OSError, RecursionError):
            return None  # A damaged speech catalog must not disable chat.
        if profile:
            return {"name": profile["name"], "voices": profile["voice"].split(",")}
        return None


def _fetch(url, *, payload=None, key=None, limit=MAX_AUDIO):
    """Never follow redirects or attach a provider token to a signed audio URL."""
    conn = http.client.HTTPSConnection(url.hostname, url.port, timeout=25)
    try:
        path = url.path + ("?" + url.query if url.query else "")
        if payload is None:
            conn.request("GET", path)
        else:
            conn.request("POST", path, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                         {"Content-Type": "application/json", "Authorization": "Bearer " + key})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("provider unavailable")
        content = response.read(limit + 1)
        if len(content) > limit:
            raise ValueError("response too large")
        return content
    finally:
        conn.close()


def synthesize(profile, text, voice):
    address = profile["base_url"]
    # 协议由接口路径决定。DashScope 的响应可能是内嵌 Base64，也可能只给短期下载地址。
    # 后者必须先检查来源，下载时不附带生成请求的 API Key。其他地址使用兼容音频接口。
    if address.endswith(DASH_PATH):
        payload = {"model": profile["model"],
                   "input": {"text": text, "voice": voice, "language_type": "Auto"}}
        raw = _fetch(urlsplit(address), payload=payload, key=profile["api_key"], limit=MAX_AUDIO*4//3 + 4096)
        audio = json.loads(raw)["output"]["audio"]
        if audio.get("data"):
            content = base64.b64decode(audio["data"], validate=True)
        else:
            url = urlsplit(audio["url"])
            if (url.scheme not in ("https", "http") or url.username is not None
                    or url.port not in (None, 443) or not url.path.startswith("/")
                    or not re.fullmatch(r"dashscope-result[-a-z0-9]*\.oss[-a-z0-9]+\.aliyuncs\.com",
                                        url.hostname or "")):
                raise ValueError("untrusted audio location")
            content = _fetch(url._replace(scheme="https"))
    else:
        if not address.endswith("/audio/speech"):
            address += "/audio/speech"
        content = _fetch(urlsplit(address), key=profile["api_key"],
                         payload={"model": profile["model"], "voice": voice,
                                  "input": text, "response_format": "mp3"})
    # 供应商有可能用 HTTP 200 返回错误 JSON。按文件头检查常见封装，避免把这类错误
    # 当声音交给播放器。这里没有做完整解码，新增格式时还要确认手机客户端能够播放。
    if 44 < len(content) <= MAX_AUDIO:
        if content.startswith(b"RIFF") and content[8:12] == b"WAVE":
            return content, "audio/wav"
        if content.startswith(b"ID3") or (content[0] == 255 and content[1] & 0xe0 == 0xe0):
            return content, "audio/mpeg"
    raise ValueError("invalid audio")


class _SpeechBudget:
    """Bound concurrent audio buffers and repeated paid requests per signed-in account."""

    def __init__(self):
        self.lock = threading.Lock()
        self.recent = OrderedDict()

    def allow(self, uid):
        with self.lock:
            now = time.monotonic()
            calls = self.recent.setdefault(uid, deque())
            self.recent.move_to_end(uid)
            while len(self.recent) > 4096:
                self.recent.popitem(last=False)
            while calls and calls[0] < now - 60:
                calls.popleft()
            if len(calls) >= 30:
                return False
            calls.append(now)
            return True


def install_assistant_speech(app, oxygen=None, services=None):
    bp = Blueprint("jimi_speech", __name__)
    slots = threading.BoundedSemaphore(4)
    budget = _SpeechBudget()

    @bp.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @bp.post("/api/oxygen/assistant/speech")
    def retired_assistant_speech():
        # Never forward an old client request made under different consent.
        return jsonify(status="error", code="LOCAL_SPEECH_REQUIRED",
                       msg="请更新 JIMI 后使用新版朗读。"), 410

    @bp.post("/api/oxygen/assistant/speech/clip")
    def clip():
        def error(code, status):
            return jsonify(status="error", code=code), status

        # 新端把一段回答拆为多个 clip 请求。每段先查可信传输路径，再检查登录主体及功能开关。
        # HTTPS 条件不满足、管理员未选模型、服务商返回异常分别对应不同错误，排查时先看错误码。
        try:
            transport_peer()
        except VaultError:
            return error("SPEECH_HTTPS_REQUIRED", 403)
        if not request.content_length or request.content_length > 8192:
            return error("INVALID_SPEECH", 413)
        try:
            data = request.get_json(silent=True)
        except RecursionError:
            return error("INVALID_SPEECH", 400)
        if not isinstance(data, dict) or not isinstance(data.get("phone"), str):
            return error("INVALID_SPEECH", 400)
        text, voice = data.get("text"), data.get("voice", "")
        if (not isinstance(text, str) or not text.strip() or len(text) > 300
                or not isinstance(voice, str) or len(voice) > 100):
            return error("INVALID_SPEECH", 400)
        if oxygen is None or services is None:
            return error("SPEECH_UNAVAILABLE", 503)
        try:
            _, uid, _, flags = oxygen.owner(data, "oxygen_assistant")
            if not effective_enabled(flags, "ai_search"):
                return error("FEATURE_DISABLED", 403)
        except OxygenError as exc:
            return error(exc.code, exc.status)
        try:
            profile = services.active()
        except (OSError, ValueError, RecursionError):
            profile = None
        if not profile:
            return error("SPEECH_UNAVAILABLE", 503)
        # Do not silently send later parts of an answer to a different provider.
        # 首段允许省略 revision，成功后通过响应头返回。后续段携带同一值。若服务商、模型
        # 或可选音色列表已切换，返回 409 让客户端结束本轮。这个值不包含密钥，也不是登录凭据。
        revision = sha256(json.dumps([profile[k] for k in ("id", "base_url", "model", "voice")])
                          .encode("utf-8")).hexdigest()[:24]
        if data.get("revision", revision) != revision:
            return error("SPEECH_CHANGED", 409)
        # 同一时刻可占用的推理槽位和单个 UID 的调用预算是两层限制。都可能返回 SPEECH_BUSY，
        # 检查并发时还要考虑每个回答会切成几段。所有拿到槽位的分支均由 finally 释放。
        if not slots.acquire(blocking=False):
            return error("SPEECH_BUSY", 429)
        try:
            if not budget.allow(uid):
                return error("SPEECH_BUSY", 429)
            voices = profile["voice"].split(",")
            content, mime = synthesize(profile, text, voice if voice in voices else voices[0])
            return Response(content, mimetype=mime, headers={"X-Jimi-Speech-Revision": revision})
        except (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException, RecursionError):
            # Provider errors may include key fragments, signed URLs or user text.
            return error("SPEECH_PROVIDER_ERROR", 502)
        finally:
            slots.release()

    app.register_blueprint(bp)
