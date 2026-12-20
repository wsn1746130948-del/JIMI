"""Windows chat attachment transport, shared with the existing mobile API."""

from __future__ import annotations

import mimetypes
import os
from pathlib import Path
import re
import tempfile
import time

import requests

from jimi_chat_media_server import MAX_ATTACHMENT_BYTES, safe_attachment_name


MEDIA_CHOICES = {
    "image": ("选择图片", "图片 (*.jpg *.jpeg *.png *.gif *.webp)"),
    "audio": ("选择音频", "音频 (*.wav *.mp3 *.m4a *.aac *.ogg *.flac)"),
    "video": ("选择视频", "视频 (*.mp4 *.mov *.webm *.mkv)"),
    "file": ("选择文件", "所有文件 (*)"),
}
_IMAGE_LIMIT = 8 * 1024 * 1024
_ATTACHMENT_URL = re.compile(r"/api/chat_attachment/[0-9a-f]{48}")
_IMAGE_URL = re.compile(r"/api/media/[a-zA-Z0-9_.-]+\.(?:png|jpg|gif|webp)")
_WINDOWS_DEVICE_NAME = re.compile(r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]", re.IGNORECASE)


def attachment_filename(metadata):
    """Suggest a Windows-safe name without trusting a path from a message."""
    name = safe_attachment_name(metadata.get("name") if isinstance(metadata, dict) else None)
    if _WINDOWS_DEVICE_NAME.fullmatch(name.split(".", 1)[0].rstrip()):
        name = "_" + name
    return name


def _headers(account, headers):
    if not account:
        raise ValueError("请先登录")
    return {**(headers or {}), "X-Jimi-Account": account}


def _json_error(response, fallback):
    # Redirects are deliberately not followed. Requests must stay on the configured
    # JIMI server, especially when they include the account header or user files.
    if 300 <= response.status_code < 400:
        return RuntimeError("服务器返回了意外的跳转")
    try:
        data = response.json()
    except ValueError:
        data = None
    message = data.get("msg") if isinstance(data, dict) else None
    return RuntimeError(str(message) if message else f"{fallback}（HTTP {response.status_code}）")


def upload_chat_media(base_url, account, target, target_type, kind, path, *, headers=None):
    """Upload one bounded file for the account and conversation chosen in the UI."""
    if kind not in MEDIA_CHOICES or target_type not in {"friend", "group"} or not target:
        raise ValueError("请先选择会话和有效附件")
    request_headers = _headers(account, headers)
    source = Path(path)
    is_image = kind == "image"
    limit = _IMAGE_LIMIT if is_image else MAX_ATTACHMENT_BYTES
    with source.open("rb") as stream:
        content = stream.read(limit + 1)
    if not content or len(content) > limit:
        raise ValueError(f"附件不能为空且不能超过 {limit // (1024 * 1024)} MB")
    name = attachment_filename({"name": source.name})
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    endpoint, field = "upload_chat_image", "image"
    data = {"sender": account}
    if not is_image:
        endpoint, field = "upload_chat_attachment", "file"
        data.update(receiver=target, target_type=target_type, kind=kind)
    with requests.post(
        f"{base_url.rstrip('/')}/api/{endpoint}",
        headers=request_headers,
        data=data,
        files={field: (name, content, mime)},
        allow_redirects=False,
        timeout=(5, 40),
    ) as response:
        if response.status_code != 200:
            raise _json_error(response, "附件上传失败")
        try:
            result = response.json()
        except ValueError as exc:
            raise RuntimeError("服务器未返回附件信息") from exc
        if not isinstance(result, dict):
            raise RuntimeError("服务器未返回附件信息")
        if result.get("status") != "success":
            raise RuntimeError(str(result.get("msg") or "附件上传失败"))
        valid_url = _IMAGE_URL if is_image else _ATTACHMENT_URL
        if not valid_url.fullmatch(str(result.get("media_url") or "")):
            raise RuntimeError("服务器返回的附件地址无效")
        if not is_image and not isinstance(result.get("attachment"), dict):
            raise RuntimeError("服务器未返回附件信息")
        return result


def save_chat_attachment(base_url, account, media_url, destination, *, headers=None, still_current=None):
    # 下载中途可能退出登录。先写临时文件，完整性与会话检查通过后才替换目标，
    # 超时或超限不能留下一个同名但已损坏、看似可以打开的附件。
    """Save a private attachment atomically to a user-selected destination."""
    if not isinstance(media_url, str) or not _ATTACHMENT_URL.fullmatch(media_url):
        raise ValueError("附件地址无效")
    request_headers = _headers(account, headers)
    request_headers["Accept-Encoding"] = "identity"
    output = Path(destination)
    temporary = None
    deadline = time.monotonic() + 120
    try:
        with requests.get(
            base_url.rstrip("/") + media_url,
            headers=request_headers,
            stream=True,
            allow_redirects=False,
            timeout=(5, 25),
        ) as response:
            if response.status_code != 200:
                raise _json_error(response, "附件下载失败")
            # The server returns an identity-length response. Enforce the byte
            # bound again while reading because the header can also be absent.
            declared = response.headers.get("Content-Length")
            if declared is not None:
                try:
                    declared = int(declared)
                except ValueError as exc:
                    raise RuntimeError("附件长度无效") from exc
                if not 0 < declared <= MAX_ATTACHMENT_BYTES:
                    raise RuntimeError("附件大小超限或内容为空")
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    declared = None
            size = 0
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=output.parent, prefix=".jimi-download-", suffix=".part", delete=False
            ) as stream:
                temporary = Path(stream.name)
                for chunk in response.iter_content(64 * 1024):
                    if time.monotonic() > deadline:
                        raise RuntimeError("附件下载超时")
                    size += len(chunk)
                    if size > MAX_ATTACHMENT_BYTES:
                        raise RuntimeError("附件超过 32 MB")
                    stream.write(chunk)
        if not size or (declared is not None and size != declared):
            raise RuntimeError("附件下载不完整")
        if still_current is not None and not still_current():
            raise RuntimeError("账号或会话已切换")
        os.replace(temporary, output)
        return output
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
