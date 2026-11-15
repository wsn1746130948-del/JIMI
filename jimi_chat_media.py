# 聊天附件的选择、持久化待发、重试、下载和原生打开入口。
# 账号 scope 与会话 epoch 在异步操作前冻结；文件留在应用私有目录，UI 只接受当前会话的结果。
# 附件上传与消息确认分成两步，已上传地址会随待发记录保存，重试时无需再次上传。

"""Chat file/audio/video selection, durable sending, and local media opening."""

from __future__ import annotations

import asyncio
import hashlib
import math
import mimetypes
from pathlib import Path
import re
import time
import urllib.parse
import urllib.request

import flet as ft
from jimi_storage_cleanup import protect_cache_path


MAX_BYTES = 32 * 1024 * 1024
KINDS = frozenset({"file", "audio", "video"})
EXTENSIONS = {"audio": ["wav", "mp3", "m4a", "aac", "ogg", "flac"],
              "video": ["mp4", "mov", "webm", "mkv"]}


def size_label(size):
    size = max(0, int(size or 0))
    return f"{size / (1024 * 1024):.1f} MB" if size >= 1024 * 1024 else f"{max(1, round(size / 1024))} KB"


def read_bounded(path):
    # 最多读取上限加一个字节，既识别超限，也避免用户选择的大文件一次占满内存。
    with Path(path).open("rb") as stream:
        content = stream.read(MAX_BYTES + 1)
    if not content:
        raise ValueError("不能发送空文件")
    if len(content) > MAX_BYTES:
        raise ValueError("附件不能超过 32MB")
    return content


class ChatMedia:
    def __init__(self, ui):
        self.ui = ui
        self._picking = False
        self._opening = False
        self._native_open = False

    async def pick(self, kind):
        # 选择器期间可能切换账号或房间；选择完成后先校验原 scope/epoch，再创建待发记录。
        ui = self.ui
        if kind not in KINDS or self._picking or not ui.active_chat:
            return
        self._picking = True
        chat, scope, epoch = dict(ui.active_chat), ui._cache_scope(), ui.chat_epoch
        try:
            options = {"dialog_title": {"file": "选择文件", "audio": "选择音频", "video": "选择视频"}[kind],
                       "allow_multiple": False, "with_data": False}
            if kind != "file":
                options.update(file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=EXTENSIONS[kind])
            files = await ft.FilePicker().pick_files(**options)
            if not files or scope != ui._cache_scope() or epoch != ui.chat_epoch:
                return
            selected = files[0]
            if selected.path:
                protect_cache_path(selected.path)
            if (selected.size or 0) > MAX_BYTES:
                raise ValueError("附件不能超过 32MB")
            content = selected.bytes
            if content is None and selected.path:
                content = await asyncio.to_thread(read_bounded, selected.path)
            if not content:
                raise ValueError("无法读取所选文件")
            await self._queue(content, selected.name, kind, chat, scope, epoch)
        except Exception as exc:
            if scope == ui._cache_scope() and epoch == ui.chat_epoch:
                ui.show_chat_error(exc)
        finally:
            self._picking = False

    async def send_recording(self, path, duration):
        # 录音时长与大小分别校验；无论发送成功与否都收尾录音临时文件，耐久副本由队列持有。
        ui = self.ui
        scope, epoch = ui._cache_scope(), ui.chat_epoch
        try:
            if not ui.active_chat:
                return
            chat = dict(ui.active_chat)
            duration = float(duration)
            if not math.isfinite(duration) or not 0 < duration <= 60.25:
                raise ValueError("语音时长应在 60 秒以内")
            content = await asyncio.to_thread(read_bounded, path)
            await self._queue(content, "语音消息.wav", "audio", chat, scope, epoch,
                              duration=round(duration, 2), voice=True)
        except Exception as exc:
            if scope == ui._cache_scope() and epoch == ui.chat_epoch:
                ui.show_chat_error(exc)
        finally:
            await self.discard_recording(path)

    async def discard_recording(self, path):
        # Only the recorder's private temporary WAV is disposable here.
        # User-selected files never pass through this cleanup path.
        if not isinstance(path, (str, Path)) or not str(path):
            return
        try:
            source = Path(path)
            if source.parent.name == "jimi_voice" and re.fullmatch(r"voice_\d+\.wav", source.name):
                await asyncio.to_thread(source.unlink, missing_ok=True)
        except (OSError, ValueError):
            pass

    async def _queue(self, content, name, kind, chat, scope, epoch, *, duration=0, voice=False):
        # 先把字节保存到账号专属待发目录再发布消息；保存期间离开房间则移除这次尚未发布的副本。
        ui = self.ui
        if not content or len(content) > MAX_BYTES:
            raise ValueError("附件不能超过 32MB，且不能为空")
        if scope != ui._cache_scope() or epoch != ui.chat_epoch:
            return
        name = Path(str(name).replace("\\", "/")).name
        metadata = {"name": name, "size": len(content), "mime": mimetypes.guess_type(name)[0] or "application/octet-stream",
                    "duration": duration, "voice": voice}
        outgoing = ui._new_outgoing("", kind, attachment=metadata, _upload_filename=name)
        suffix = Path(name).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", suffix):
            suffix = ".bin"
        path = ui.store.root / "outgoing_media" / scope / (outgoing["client_message_id"] + suffix)
        protect_cache_path(path)
        def save():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        await asyncio.to_thread(save)
        if scope != ui._cache_scope() or epoch != ui.chat_epoch:
            await asyncio.to_thread(path.unlink, missing_ok=True)
            return
        outgoing["_local_attachment"] = str(path)
        await self._send(outgoing, chat, scope, epoch)

    async def retry(self, outgoing, chat=None):
        ui = self.ui
        chat = dict(chat or ui.active_chat or {})
        if chat and outgoing.get("type") in KINDS:
            await self._send(dict(outgoing), chat, ui._cache_scope(), ui.chat_epoch)

    async def _send(self, outgoing, chat, scope, epoch):
        # 发送令牌按账号、房间和客户端消息 ID 去重；确认或失败最终都释放令牌，重试保留同一消息 ID。
        ui = self.ui
        token = (*ui._outgoing_room(chat, scope), outgoing["client_message_id"])
        if (token in ui._sending_ids or (outgoing.get("_send_state") == "failed"
                and not ui._outgoing_retry_allowed(outgoing, chat, scope))):
            return
        ui._sending_ids.add(token)
        outgoing["_send_state"] = "sending"
        ui._publish_outgoing(chat, scope, outgoing)
        ui.page.run_task(ui._scroll_outgoing_latest, epoch)
        try:
            if not outgoing.get("media_url"):
                content = await asyncio.to_thread(read_bounded, outgoing["_local_attachment"])
                metadata = outgoing["attachment"]
                uploaded = await ui.call_api(ui.api.upload_bytes, "/api/upload_chat_attachment",
                    {"sender": outgoing["sender"], "receiver": str(chat["id"]),
                     "target_type": str(chat["type"]), "kind": outgoing["type"],
                     "duration": str(metadata.get("duration") or 0), "voice": "1" if metadata.get("voice") else "0"},
                    outgoing["_upload_filename"], content, "file")
                if not uploaded.get("media_url") or not isinstance(uploaded.get("attachment"), dict):
                    raise ValueError("附件上传未完成，请重试")
                outgoing.update(media_url=uploaded["media_url"], attachment=uploaded["attachment"])
                ui._publish_outgoing(chat, scope, outgoing)
            result = await ui.call_api(ui.api.send_message, outgoing["sender"], str(chat["id"]),
                str(chat["type"]), "", outgoing["type"], outgoing["media_url"], None, [],
                outgoing["client_message_id"], outgoing["attachment"])
            ui._confirm_outgoing(result, outgoing, chat, scope)
            if epoch == ui.chat_epoch and scope == ui._cache_scope():
                await ui._scroll_chat_to_latest(instant=False, expected_epoch=epoch)
                await ui.load_chat_messages(epoch, initial=False, force_bottom=True)
        except Exception as exc:
            outgoing.update(_send_state="failed", _send_error=str(exc))
            current = ui._publish_outgoing(chat, scope, outgoing)
            if current and current.get("_send_state") == "failed" and epoch == ui.chat_epoch and scope == ui._cache_scope():
                ui.show_chat_error(exc)
        finally:
            ui._finish_outgoing(token)

    def render(self, message, mine):
        metadata = message.get("attachment")
        metadata = metadata if isinstance(metadata, dict) else {}
        kind = message.get("type")
        voice = kind == "audio" and metadata.get("voice")
        icon = ft.Icons.PLAY_ARROW_ROUNDED if kind in {"audio", "video"} else ft.Icons.INSERT_DRIVE_FILE_OUTLINED
        try:
            duration = float(metadata.get("duration") or 0)
            if not math.isfinite(duration) or not 0 <= duration <= 86400:
                duration = 0
        except (TypeError, ValueError):
            duration = 0
        try:
            size = size_label(metadata.get("size"))
        except (TypeError, ValueError, OverflowError):
            size = "附件"
        title = f"语音消息 · {max(1, round(duration))}秒" if voice else str(metadata.get("name") or "附件")
        subtitle = "点击播放" if kind in {"audio", "video"} else "点击打开或保存"
        color = self.ui.palette.on_accent if mine else self.ui.palette.text
        async def open_attachment(_):
            await self.open(message)
        return ft.Container(padding=6, on_click=open_attachment,
            content=ft.Row(tight=True, spacing=10, controls=[ft.Icon(icon, size=30, color=color),
                ft.Column(tight=True, spacing=3, expand=True, controls=[
                    ft.Text(title, size=14, color=color, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(f"{size} · {subtitle}", size=11, color=color)])]))

    def _download(self, message, scope, account):
        # 只接受服务端附件路径；下载经临时文件及大小校验后原子替换，下载期间拒绝重定向。
        ui = self.ui
        local = message.get("_local_attachment")
        if local and Path(local).is_file():
            protect_cache_path(local)
            return Path(local)
        media_url = str(message.get("media_url") or "")
        if not re.fullmatch(r"/api/chat_attachment/[0-9a-f]{48}", media_url):
            raise ValueError("附件地址无效")
        url = ui.api.absolute_media_url(media_url)
        name = str((message.get("attachment") or {}).get("name") or "附件")
        suffix = Path(name).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", suffix):
            suffix = ".bin"
        path = ui.store.root / "chat_media" / scope / (hashlib.sha256(url.encode()).hexdigest() + suffix)
        protect_cache_path(path)
        if path.is_file():
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".partial")
        protect_cache_path(temporary)
        # Only same-server attachment URLs are accepted; account headers never go to arbitrary URLs.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        request = urllib.request.Request(url, headers={"X-Jimi-Account": account})
        started = time.monotonic()
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=35) as response, temporary.open("wb") as output:
                size = 0
                while True:
                    if time.monotonic() - started > 180:
                        raise ValueError("附件下载超时，请重试")
                    chunk = response.read(min(65536, MAX_BYTES + 1 - size))
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError("附件不能超过 32MB")
                    output.write(chunk)
                expected = (message.get("attachment") or {}).get("size")
                if not size or (isinstance(expected, int) and expected != size):
                    raise ValueError("附件下载不完整，请重试")
            temporary.replace(path)
            return path
        finally:
            temporary.unlink(missing_ok=True)

    async def open(self, message):
        # 原生播放器与文件保存器共用单次打开锁；下载返回后重新检查会话归属，避免在新房间弹出旧附件。
        if self._opening:
            return
        ui = self.ui
        self._opening = True
        scope, epoch, account = ui._cache_scope(), ui.chat_epoch, ui.phone
        try:
            path = await asyncio.to_thread(self._download, message, scope, account)
            if scope != ui._cache_scope() or epoch != ui.chat_epoch:
                return
            metadata = message.get("attachment") or {}
            name = str(metadata.get("name") or "附件")
            mime = metadata.get("mime") or mimetypes.guess_type(name)[0] or "application/octet-stream"
            service = ui._app_icon_service()
            self._native_open = True
            result = await service.chat_attachment_open(str(path), mime, name)
            if scope != ui._cache_scope() or epoch != ui.chat_epoch:
                self._native_open = True
                await self.stop()
                return
            if result.get("available") and result.get("opened"):
                return
            self._native_open = False
            content = await asyncio.to_thread(read_bounded, path)
            if scope == ui._cache_scope() and epoch == ui.chat_epoch:
                saved = await ft.FilePicker().save_file(dialog_title="保存附件", file_name=name, src_bytes=content)
                if saved and scope == ui._cache_scope():
                    ui.show_snack("附件已保存到所选位置")
        except Exception as exc:
            if scope == ui._cache_scope() and epoch == ui.chat_epoch:
                ui.show_chat_error(exc)
        finally:
            self._opening = False

    async def stop(self):
        # 该标志只表示本控制器曾启动原生打开；关闭失败不能阻止页面退出。
        if not self._native_open:
            return
        self._native_open = False
        try:
            await self.ui._app_icon_service().chat_attachment_stop()
        except Exception:
            pass
