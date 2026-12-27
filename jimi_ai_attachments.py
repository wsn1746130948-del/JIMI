"""Bounded temporary DeepSeek uploads; no provider IDs or source paths in history.

The API parses documents during POST /files. Cancellation cannot undo a request
already accepted by the provider: delete every known ID and request the shortest
supported expiry (one hour) as a fallback for lost responses or offline cleanup.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import http.client
import os
from pathlib import Path
import re
import stat
import time
from typing import Literal, TypedDict
import urllib.error
import urllib.request
import uuid

from jimi_ai import AIError, _read_json, _redact

MAX_ATTACHMENTS = 4
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})
DOCUMENT_EXTENSIONS = frozenset({".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx",
                                 ".txt", ".md", ".csv", ".json", ".epub", ".mobi"})
_PARSED_DOCUMENTS = frozenset({".pdf", ".doc", ".docx", ".ppt", ".pptx"})
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
         ".gif": "image/gif", ".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/markdown",
         ".csv": "text/csv", ".json": "application/json"}
_FILES_URL = "https://api.deepseek.com/files"
_FILE_ID = re.compile(r"file-[A-Za-z0-9_-]{1,160}\Z")


def check_cancelled(cancelled=None):
    if cancelled is not None and cancelled():
        raise AIError("本次提问已取消", "AI_CANCELLED")


class Attachment(TypedDict):
    """Temporary local input descriptor. Never persist paths in the chat history."""
    path: str
    name: str
    kind: Literal["image", "document"]
    mime: str
    size: int


def describe_attachment(path: str | os.PathLike[str], name: str = "") -> Attachment:
    """Validate one user-selected local file without uploading or copying it."""
    try:
        source = Path(path)
        if source.is_symlink() or not source.is_file():
            raise ValueError
        file_stat = source.stat()
        if not 0 < file_stat.st_size <= MAX_ATTACHMENT_BYTES:
            raise AIError("每个附件需大于 0 字节且不超过 20 MB", "AI_ATTACHMENT_SIZE")
        label = name or source.name
        if (not isinstance(label, str) or not 1 <= len(label) <= 180
                or Path(label).name != label or any(c in label for c in '/\\"')
                or any(ord(c) < 32 or ord(c) == 127 for c in label)):
            raise ValueError
        extension = Path(label).suffix.lower()
        if extension not in IMAGE_EXTENSIONS | DOCUMENT_EXTENSIONS:
            raise AIError("暂不支持这种附件，请选择图片或常见文档", "AI_ATTACHMENT_TYPE")
        with source.open("rb") as file:
            head = file.read(16)
        if extension in IMAGE_EXTENSIONS:
            actual = ("image/png" if head.startswith(b"\x89PNG\r\n\x1a\n") else
                      "image/jpeg" if head.startswith(b"\xff\xd8\xff") else
                      "image/gif" if head.startswith((b"GIF87a", b"GIF89a")) else
                      "image/webp" if head[:4] == b"RIFF" and head[8:12] == b"WEBP" else "")
            if not actual or actual != _MIME[extension]:
                raise AIError("图片内容与文件类型不一致，请重新选择图片", "AI_ATTACHMENT_TYPE")
        elif extension == ".pdf" and not head.startswith(b"%PDF-"):
            raise AIError("PDF 文件内容无效", "AI_ATTACHMENT_TYPE")
        elif extension in {".docx", ".pptx", ".xlsx", ".epub"} and not head.startswith(b"PK\x03\x04"):
            raise AIError("文档内容与文件类型不一致", "AI_ATTACHMENT_TYPE")
        return {"path": str(source.resolve()), "name": label,
                "kind": "image" if extension in IMAGE_EXTENSIONS else "document",
                "mime": _MIME.get(extension, "application/octet-stream"), "size": file_stat.st_size}
    except AIError:
        raise
    except (TypeError, ValueError, OSError):
        raise AIError("附件已不可读取，请重新选择", "AI_ATTACHMENT_UNAVAILABLE") from None


def validate_attachments(values) -> list[dict]:
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_ATTACHMENTS:
        raise AIError("一次最多添加 4 个图片或文档", "AI_ATTACHMENT_COUNT")
    checked = []
    for value in values:
        if not isinstance(value, dict) or set(value) - {"path", "name", "kind", "mime", "size"}:
            raise AIError("附件信息无效，请重新选择", "AI_ATTACHMENT_UNAVAILABLE")
        # Never trust the UI's cached size/type: the file may have changed since selection.
        checked.append(describe_attachment(value.get("path"), value.get("name", "")))
    return checked


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if fp is not None:
            fp.close()
        raise AIError("附件接口发生跳转，已停止上传", "AI_REDIRECT_ERROR")


def _open(request, timeout):
    # A redirected request must not copy an attachment or its credentials to another host.
    return urllib.request.build_opener(_NoRedirect()).open(request, timeout=timeout)


def _exchange(request, *, token, timeout):
    request.add_unredirected_header("Authorization", "Bearer " + token)
    try:
        with _open(request, max(0.1, timeout)) as response:
            final_url = response.geturl() if callable(getattr(response, "geturl", None)) else request.full_url
            if final_url != request.full_url:
                raise AIError("附件接口发生跳转，已停止上传", "AI_REDIRECT_ERROR")
            result = _read_json(response)
        if isinstance(result.get("error"), dict):
            raise AIError("附件处理失败：" + _redact(str(result["error"].get("message") or "请稍后重试"), (token,)),
                          "AI_ATTACHMENT_HTTP_ERROR")
        return result
    except urllib.error.HTTPError as exc:
        message = ""
        try:
            detail = _read_json(exc)
            error = detail.get("error")
            message = error.get("message", "") if isinstance(error, dict) else detail.get("message", "")
        except (AIError, OSError, http.client.HTTPException):
            pass
        finally:
            exc.close()
        safe = _redact(str(message), (token,))
        raise AIError(f"附件处理失败（{exc.code}）" + (f"：{safe}" if safe else ""),
                      "AI_ATTACHMENT_HTTP_ERROR") from None
    except (TimeoutError, urllib.error.URLError, OSError, http.client.HTTPException):
        raise AIError("附件上传或处理未完成，请检查网络后重试", "AI_ATTACHMENT_CONNECTION_ERROR") from None


def _upload(attachment, *, token, user_agent, deadline, cancelled):
    boundary = "JIMI" + uuid.uuid4().hex
    suffix = Path(attachment["name"]).suffix.lower()
    purpose = "rich_layout_recognition" if suffix in _PARSED_DOCUMENTS else "user_data"
    # Purpose precedes file as required by the DeepSeek document parsing API.
    fields = (("purpose", purpose), ("expires_after[anchor]", "created_at"), ("expires_after[seconds]", "3600"))
    prefix = b"".join((f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n").encode()
                      for key, value in fields)
    # A random ASCII upload name avoids leaking the user's directory/name in provider logs.
    prefix += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"jimi-{uuid.uuid4().hex}{suffix}\"\r\n"
               f"Content-Type: {attachment['mime']}\r\n\r\n").encode()
    tail = f"\r\n--{boundary}--\r\n".encode()

    def body():
        try:
            with open(attachment["path"], "rb") as file:
                current = os.fstat(file.fileno())
                if not stat.S_ISREG(current.st_mode) or current.st_size != attachment["size"]:
                    raise AIError("附件已变化，请重新选择", "AI_ATTACHMENT_UNAVAILABLE")
                yield prefix
                remaining = attachment["size"]
                while remaining:
                    check_cancelled(cancelled)
                    if time.monotonic() >= deadline:
                        raise AIError("附件处理超时，请稍后重试", "AI_TIMEOUT")
                    chunk = file.read(min(64 * 1024, remaining))
                    if not chunk:
                        raise AIError("附件已变化，请重新选择", "AI_ATTACHMENT_UNAVAILABLE")
                    remaining -= len(chunk)
                    yield chunk
                if file.read(1):
                    raise AIError("附件已变化，请重新选择", "AI_ATTACHMENT_UNAVAILABLE")
                yield tail
        except OSError:
            raise AIError("附件已不可读取，请重新选择", "AI_ATTACHMENT_UNAVAILABLE") from None

    check_cancelled(cancelled)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise AIError("附件处理超时，请稍后重试", "AI_TIMEOUT")
    stream = body()
    request = urllib.request.Request(_FILES_URL, data=stream, method="POST", headers={
        "Content-Type": "multipart/form-data; boundary=" + boundary,
        "Content-Length": str(len(prefix) + attachment["size"] + len(tail)),
        "Accept": "application/json", "User-Agent": user_agent})
    try:
        response = _exchange(request, token=token, timeout=min(240, remaining))
    finally:
        stream.close()
    file_id = response.get("id")
    if not isinstance(file_id, str) or not _FILE_ID.fullmatch(file_id):
        raise AIError("附件接口没有返回有效文件编号，请重试", "AI_INVALID_RESPONSE")
    return file_id


@dataclass
class UploadedAttachments:
    blocks: list
    cleanup_pending: int = 0


@contextmanager
def temporary_uploads(attachments, *, token, user_agent, deadline, cancelled=None):
    """Yield temporary content blocks and always delete all successfully returned IDs.

    No retry of POST: retrying can duplicate paid parsing. DELETE cleanup has a
    short shared budget; remaining provider files retain their one-hour expiry.
    """
    identifiers = []
    uploaded = UploadedAttachments([])
    try:
        for attachment in attachments:
            identifier = _upload(attachment, token=token, user_agent=user_agent,
                                 deadline=deadline, cancelled=cancelled)
            identifiers.append(identifier)
            # 上传刚完成就可能收到取消请求。必须先登记已分配的 ID，再检查取消，
            # 这样部分成功或中途离开时，finally 仍能找到此前已经上传的文件。
            check_cancelled(cancelled)
            uploaded.blocks.append({"type": "file", "file_id": identifier})
        yield uploaded
    finally:
        cleanup_deadline = time.monotonic() + 8
        for identifier in dict.fromkeys(identifiers):
            try:
                remaining = cleanup_deadline - time.monotonic()
                if remaining <= 0:
                    raise AIError("附件稍后自动过期", "AI_TIMEOUT")
                request = urllib.request.Request(_FILES_URL + "/" + identifier, method="DELETE",
                                                 headers={"Accept": "application/json", "User-Agent": user_agent})
                response = _exchange(request, token=token, timeout=min(2, remaining))
                if response.get("deleted") is not True:
                    uploaded.cleanup_pending += 1
            except AIError:
                uploaded.cleanup_pending += 1
