"""Bounded chat attachment storage; no routes, GUI, or database side effects."""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import secrets
import unicodedata
import wave


MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024
ATTACHMENT_TYPES = frozenset({"file", "audio", "video"})
_TOKEN = re.compile(r"[a-f0-9]{48}\Z")
_PREFIX = "/api/chat_attachment/"
_MEDIA = {
    ".wav": ("audio", "audio/wav"), ".mp3": ("audio", "audio/mpeg"),
    ".m4a": ("audio", "audio/mp4"), ".aac": ("audio", "audio/aac"),
    ".ogg": ("audio", "audio/ogg"), ".flac": ("audio", "audio/flac"),
    ".mp4": ("video", "video/mp4"), ".mov": ("video", "video/quicktime"),
    ".webm": ("video", "video/webm"), ".mkv": ("video", "video/x-matroska"),
}


# 保留展示用途的 basename 并清理控制字符；真正磁盘文件名由随机令牌生成。
def safe_attachment_name(value: object) -> str:
    name = str(value or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if not unicodedata.category(c).startswith("C"))
    name = re.sub(r'[<>:"/\\|?*]', "_", name).strip(" .")
    if len(name) > 160:
        suffix = Path(name).suffix[:12]
        name = name[:160 - len(suffix)] + suffix
    return name or "附件"


# 扩展名加文件头只是容器初筛，不代表对整个音视频流做完整解码验证。
def _media_signature(suffix: str, head: bytes) -> bool:
    if suffix == ".wav":
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    if suffix in {".mp4", ".mov", ".m4a"}:
        return head[4:8] == b"ftyp"
    if suffix in {".webm", ".mkv"}:
        return head[:4] == b"\x1aE\xdf\xa3"
    if suffix == ".ogg":
        return head[:4] == b"OggS"
    if suffix == ".flac":
        return head[:4] == b"fLaC"
    if suffix in {".mp3", ".aac"}:
        return (suffix == ".mp3" and head[:3] == b"ID3") or (
            len(head) > 1 and head[0] == 0xff and head[1] & 0xe0 == 0xe0)
    return False


# 普通文件也可能实际装着音频、视频或图片。这里按有限前缀识别常见容器，供功能开关
# 交叉判断。空字符串只表示未识别。首部特征不足以证明文件可完整播放或解码。
def detected_media_category(head: bytes) -> str:
    """Classify common media formats in generic uploads from a bounded prefix."""
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in {b"avif", b"avis", b"heic", b"heix", b"mif1", b"msf1"}:
            return "image"
        if brand in {b"M4A ", b"M4B ", b"F4A "}:
            return "audio"
        if brand in {b"isom", b"iso2", b"mp41", b"mp42", b"avc1", b"dash", b"qt  ", b"M4V "}:
            return "video"
    if (head.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a",
                         b"II*\x00", b"MM\x00*"))
            or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")):
        return "image"
    if _media_signature(".wav", head) or head.startswith((b"fLaC", b"OggS")):
        return "audio"
    if head.startswith(b"ID3") and len(head) >= 10 and head[3] in (2, 3, 4):
        return "audio"
    if head.startswith(b"\x1aE\xdf\xa3") or (head[:4] == b"RIFF" and head[8:12] == b"AVI "):
        return "video"
    return ""


# 分块读取并限制总字节；随机 token 关联二进制文件及发送者/会话元数据。
# 语音 WAV 单独验证采样参数、实际帧数与时长；任一失败会清理本次两个文件。
def save_attachment(root, upload, *, sender, receiver, target_type, kind,
                    duration=0, voice=False):
    if kind not in ATTACHMENT_TYPES or upload is None:
        raise ValueError("请选择有效的文件、音频或视频")
    name = safe_attachment_name(upload.filename)
    suffix = Path(name).suffix.lower()
    mime = "application/octet-stream"
    if kind != "file":
        media = _MEDIA.get(suffix)
        if not media or media[0] != kind:
            raise ValueError("不支持这种音视频格式，请通过文件发送")
        mime = media[1]
    try:
        duration = float(duration or 0)
    except (TypeError, ValueError):
        raise ValueError("音视频时长无效") from None
    if not math.isfinite(duration) or not 0 <= duration <= 86400:
        raise ValueError("音视频时长无效")
    if voice and (kind != "audio" or suffix != ".wav"):
        raise ValueError("语音录音格式无效")
    directory = Path(root)
    directory.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(24)
    path = directory / (token + ".bin")
    metadata_path = directory / (token + ".json")
    try:
        size = 0
        head = b""
        with path.open("xb") as destination:
            while True:
                # 每次最多读取一小块，接近限制后只多读一个字节。这样恰好等于上限时仍可检查 EOF，
                # 超出上限时立即退出，不依赖客户端声明的 Content-Length。
                chunk = upload.stream.read(min(64 * 1024, MAX_ATTACHMENT_BYTES + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_ATTACHMENT_BYTES:
                    raise ValueError("附件不能超过 32MB")
                if len(head) < 64:
                    head += chunk[:64 - len(head)]
                destination.write(chunk)
        if not size:
            raise ValueError("不能发送空文件")
        if kind != "file" and not _media_signature(suffix, head):
            raise ValueError("音视频内容与文件格式不符")
        if voice:
            try:
                with wave.open(str(path), "rb") as recording:
                    frames, rate = recording.getnframes(), recording.getframerate()
                    frame_bytes = recording.getnchannels() * recording.getsampwidth()
                    if (not 8000 <= rate <= 48000 or recording.getnchannels() not in (1, 2)
                            or recording.getsampwidth() not in (1, 2, 3, 4)
                            or frames * frame_bytes > MAX_ATTACHMENT_BYTES):
                        raise ValueError("语音录音格式无效")
                    duration = frames / rate
                    if not 0 < duration <= 60.25:
                        raise ValueError("语音录音应在 60 秒以内")
                    block_frames = 65536 // frame_bytes
                    for start in range(0, frames, block_frames):
                        count = min(block_frames, frames - start)
                        if len(recording.readframes(count)) != count * frame_bytes:
                            raise ValueError("语音录音不完整")
            except (wave.Error, EOFError, ZeroDivisionError) as exc:
                raise ValueError("语音录音无法读取") from exc
        metadata = {"name": name, "size": size, "mime": mime,
                    "duration": round(duration, 2), "voice": bool(voice)}
        media_category = detected_media_category(head) or (upload.mimetype or "").partition("/")[0]
        if kind == "file" and media_category in ("image", "audio", "video"):
            metadata["source_mime"] = media_category + "/*"
        record = {"sender": sender, "receiver": receiver, "target_type": target_type,
                  "kind": kind, "attachment": metadata}
        metadata_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        return {"media_url": _PREFIX + token, "attachment": metadata}
    except BaseException:
        path.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        raise


# 固定 token 语法阻止路径注入；此函数只读取，账号访问权由路由层检查。
def read_attachment(root, token):
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise ValueError("附件地址无效")
    directory = Path(root)
    try:
        record = json.loads((directory / (token + ".json")).read_text(encoding="utf-8"))
        path = directory / (token + ".bin")
        if not path.is_file():
            raise ValueError("附件不存在")
        return path, record
    except (OSError, ValueError) as exc:
        raise ValueError("附件不存在或已过期") from exc


# 发送消息时重新核对上传记录的发送者、目标及类型，不能把其他会话附件直接换绑。
def validate_attachment(root, media_url, *, sender, receiver, target_type, kind):
    """Only previously uploaded content owned by this sender/room can be sent."""
    if not isinstance(media_url, str) or not media_url.startswith(_PREFIX):
        raise ValueError("附件地址无效，请重新上传")
    path, record = read_attachment(root, media_url[len(_PREFIX):])
    if any(record.get(key) != value for key, value in {
        "sender": sender, "receiver": receiver, "target_type": target_type, "kind": kind,
    }.items()):
        raise ValueError("附件不属于当前会话，请重新上传")
    attachment = dict(record["attachment"])
    # 普通文件走上传、发送两次权限判断。补出的 source_mime 会交给 123.py 的 send_msg
    # 重新检查具体媒体开关，防止历史附件在管理员更改策略后仍沿用旧判断。
    if kind == "file" and not attachment.get("source_mime"):
        # Earlier versions did not record the container class on generic files.
        with path.open("rb") as stream:
            category = detected_media_category(stream.read(64))
        if category:
            attachment["source_mime"] = category + "/*"
    return attachment
