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
import threading
import time
import urllib.parse
import urllib.request
import uuid

import flet as ft
from jimi_feature_flags import chat_upload_flags
from jimi_storage_cleanup import local_outgoing_attachment, protect_cache_path


MAX_BYTES = 32 * 1024 * 1024
_DOWNLOAD_PUBLISH_LOCK = threading.Lock()
KINDS = frozenset({"file", "audio", "video"})
EXTENSIONS = {"audio": ["wav", "mp3", "m4a", "aac", "ogg", "flac"],
              "video": ["mp4", "mov", "webm", "mkv"]}


def size_label(size):
    size = max(0, int(size or 0))
    return f"{size / (1024 * 1024):.1f} MB" if size >= 1024 * 1024 else f"{max(1, round(size / 1024))} KB"


def message_key(ui, message):
    """本地待发与已确认消息都要落到同一个气泡身份上。"""
    resolver = getattr(ui, "_message_cache_id", None)
    if callable(resolver):
        return resolver(message)
    identifier = str(message.get("id") or "")
    return identifier or f"local:{message.get('client_message_id') or ''}"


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
    # 语音气泡的条形动画只用 5 个固定高度循环；不向 Python 回传每一帧的播放位置。
    VOICE_BARS = (9, 17, 12, 20, 14)

    def __init__(self, ui):
        self.ui = ui
        self._picking = False
        self._opening = False
        self._native_open = False
        self._voice = None
        self._voice_busy = False
        self._voice_generation = 0

    def _require_upload(self, kind, name="", mime=""):
        labels = {"chat_images": "图片", "chat_audio": "音频", "chat_video": "视频", "chat_files": "文件"}
        for flag in chat_upload_flags(kind, name, mime):
            if not self.ui.feature_enabled(flag):
                raise ValueError(f"管理员已关闭{labels[flag]}上传")

    async def pick(self, kind):
        # 选择器期间可能切换账号或房间；选择完成后先校验原 scope/epoch，再创建待发记录。
        ui = self.ui
        if kind not in KINDS or self._picking or not ui.active_chat:
            return
        self._picking = True
        chat, scope, epoch = dict(ui.active_chat), ui._cache_scope(), ui.chat_epoch
        try:
            self._require_upload(kind)
            options = {"dialog_title": {"file": "选择文件", "audio": "选择音频", "video": "选择视频"}[kind],
                       "allow_multiple": False, "with_data": False}
            if kind != "file":
                options.update(file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=EXTENSIONS[kind])
            files = await ft.FilePicker().pick_files(**options)
            if not files or scope != ui._cache_scope() or epoch != ui.chat_epoch:
                return
            selected = files[0]
            self._require_upload(kind, selected.name)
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
            self._require_upload("audio")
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
        self._require_upload(kind, name)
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
            metadata = outgoing["attachment"]
            kind, name, mime = outgoing["type"], metadata.get("name", ""), metadata.get("mime", "")
            # 读文件和网络上传都可能耗时。期间管理员可能关闭某种附件上传，所以读取前、
            # 提交文件前、提交消息前都要重新判断。即使重试已有地址，也不能绕过消息发送前的检查。
            self._require_upload(kind, name, mime)
            if not outgoing.get("media_url"):
                def read_outgoing():
                    source = local_outgoing_attachment(ui.store.root, scope, outgoing.get("_local_attachment"),
                                                       outgoing.get("client_message_id"))
                    if source is None:
                        raise ValueError("待发附件已失效，请重新选择文件")
                    return read_bounded(source)
                content = await asyncio.to_thread(read_outgoing)
                self._require_upload(kind, name, mime)
                uploaded = await ui.call_api(ui.api.upload_bytes, "/api/upload_chat_attachment",
                    {"sender": outgoing["sender"], "receiver": str(chat["id"]),
                     "target_type": str(chat["type"]), "kind": outgoing["type"],
                     "duration": str(metadata.get("duration") or 0), "voice": "1" if metadata.get("voice") else "0"},
                    outgoing["_upload_filename"], content, "file")
                if not uploaded.get("media_url") or not isinstance(uploaded.get("attachment"), dict):
                    raise ValueError("附件上传未完成，请重试")
                # 此时文件已存在于服务器，聊天消息还没有得到确认。先更新待发记录，下次点击重试
                # 可以跳过读文件和上传，沿用同一条消息的 ID 再请求确认。
                outgoing.update(media_url=uploaded["media_url"], attachment=uploaded["attachment"])
                ui._publish_outgoing(chat, scope, outgoing)
                self._require_upload(kind, name, mime)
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
        if voice:
            return self._voice_bubble(message, mine, duration)
        try:
            size = size_label(metadata.get("size"))
        except (TypeError, ValueError, OverflowError):
            size = "附件"
        title = str(metadata.get("name") or "附件")
        subtitle = "点击播放" if kind in {"audio", "video"} else "点击打开或保存"
        color = self.ui.palette.on_accent if mine else self.ui.palette.text
        async def open_attachment(_):
            await self.open(message)
        return ft.Container(padding=6, on_click=open_attachment,
            content=ft.Row(tight=True, spacing=10, controls=[ft.Icon(icon, size=30, color=color),
                ft.Column(tight=True, spacing=3, expand=True, controls=[
                    ft.Text(title, size=14, color=color, max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(f"{size} · {subtitle}", size=11, color=color)])]))

    # ------------------------------------------------------------------ 语音气泡

    def _voice_bubble(self, message, mine, duration):
        """固定高度的单行语音条；波形同时作为拖动进度的区域。"""
        ui = self.ui
        key = message_key(ui, message)
        color = ui.palette.on_accent if mine else ui.palette.text
        total = max(1000, int(round(duration * 1000)))
        playing = self._voice is not None and self._voice["key"] == key and self._voice["playing"]
        play = ft.IconButton(
            icon=ft.Icons.PAUSE_ROUNDED if playing else ft.Icons.PLAY_ARROW_ROUNDED,
            icon_color=color, icon_size=22, width=32, height=32, padding=0,
            tooltip="播放" if not playing else "暂停")
        bars = [ft.Container(width=3.5, height=20, border_radius=2, bgcolor=color, data="voice-waveform-bar",
                             scale=self.VOICE_BARS[index % len(self.VOICE_BARS)] / 20,
                             animate_scale=ft.Animation(260, ft.AnimationCurve.EASE_IN_OUT))
                for index in range(12)]
        for bar in bars:
            # Decorative marks retain their ink and must not acquire an Aero
            # card bevel whose different edge colours cannot be rounded.
            bar._millennium_role = "waveform"
        slider = ft.Slider(min=0, max=total, value=0, height=24, padding=0,
                           active_color="#00000000", inactive_color="#00000000",
                           thumb_color="#00000000", overlay_color="#00000000",
                           tooltip="拖动调节播放进度")
        refs = {"message": message, "key": key, "path": "", "playing": False,
                "duration": total, "play": play, "bars": bars, "slider": slider,
                "phase": 0, "task": None, "scrubbing": False}
        # 波形明暗表示播放进度；拖动期间不让轮询把用户选择的位置拉回。
        def scrubbing(event):
            refs["scrubbing"] = True
            self._voice_progress(refs, float(event.control.value or 0))
            self._voice_paint(refs)
        async def seek_end(event):
            try:
                if self._voice is refs:
                    value = max(0, int(float(event.control.value or 0)))
                    await ui._app_icon_service().chat_audio_command("seek", value)
            except Exception:
                pass
            finally:
                refs["scrubbing"] = False
        async def toggle(_):
            await self.toggle_voice(refs)
        play.on_click = toggle
        slider.on_change = scrubbing
        slider.on_change_end = seek_end
        self._voice_progress(refs, 0)
        # 进度手势由透明滑块捕获，下面的波形只负责显示。保持两层高度不变，播放时调整条形的
        # 缩放和明暗；如果改为动态改变父行高度，整条消息和相邻气泡都会跟着重新排版。
        waveform = ft.Stack(height=24, expand=True, controls=[
            ft.Container(height=24, alignment=ft.Alignment.CENTER,
                content=ft.Row(height=20, spacing=0, alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=bars)), slider])
        strip = ft.Container(height=32, data="voice-message-strip", content=ft.Row(
            spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=[play, waveform]))
        transcript = str(message.get("_transcript") or "").strip()
        body = ft.Column(tight=True, spacing=4, controls=[strip,
            ft.Text(transcript, size=11.5, color=color, selectable=True, max_lines=4)]) if transcript else strip
        return ft.Container(width=min(172, max(116, int(112 + duration))), content=body)

    @staticmethod
    def _voice_progress(refs, position):
        fraction = max(0, min(1, position / max(1, refs["slider"].max)))
        for index, bar in enumerate(refs["bars"]):
            bar.opacity = 1 if index <= fraction * (len(refs["bars"]) - 1) else 0.4

    async def toggle_voice(self, refs):
        """同一条语音再次点击只暂停/继续；换一条时先关掉上一条再打开新文件。"""
        ui = self.ui
        current = self._voice
        if current is not None and current is refs and refs["path"]:
            scope, epoch, generation = ui._cache_scope(), ui.chat_epoch, self._voice_generation
            service = ui._app_icon_service()
            if refs["playing"]:
                state = await service.chat_audio_command("pause")
                if (self._voice is not refs or generation != self._voice_generation
                        or scope != ui._cache_scope() or epoch != ui.chat_epoch):
                    return
                refs["playing"] = False
                self._voice_task_stop(refs)
            else:
                state = await service.chat_audio_command("play")
                if (self._voice is not refs or generation != self._voice_generation
                        or scope != ui._cache_scope() or epoch != ui.chat_epoch):
                    return
                refs["playing"] = bool(state.get("available") and state.get("ready"))
                if refs["playing"]:
                    self._voice_task_start(refs)
            self._voice_icon(refs)
            return
        if self._voice_busy:
            return
        self._voice_busy = True
        scope, epoch, account = ui._cache_scope(), ui.chat_epoch, ui.phone
        generation = self._voice_generation
        try:
            if self._voice is not None:
                await self._voice_stop()
                generation += 1
            if (scope != ui._cache_scope() or epoch != ui.chat_epoch
                    or generation != self._voice_generation):
                return
            path = await asyncio.to_thread(self._download, refs["message"], scope, account)
            if (scope != ui._cache_scope() or epoch != ui.chat_epoch
                    or generation != self._voice_generation):
                return
            service = ui._app_icon_service()
            state = await service.chat_audio_open(str(path))
            if (scope != ui._cache_scope() or epoch != ui.chat_epoch
                    or generation != self._voice_generation):
                # _voice_busy prevents newer opens until this old open is
                # closed, so cleanup cannot stop a new room's voice message.
                await service.chat_audio_command("stop")
                return
            if not state.get("available"):
                # 旧 APK 没有气泡播放接口：退回原来的播放对话框，不能把热更新的 Python 变成不可播。
                if str(state.get("reason") or "") in {
                        "native_plugin_missing", "invalid_native_result", "android_only"}:
                    await self.open(refs["message"])
                    return
                raise ValueError("这条语音暂时无法播放")
            refs.update(path=str(path), playing=True)
            self._voice = refs
            self._voice_icon(refs)
            self._voice_task_start(refs)
        except Exception as exc:
            if scope == ui._cache_scope() and epoch == ui.chat_epoch:
                ui.show_chat_error(exc)
        finally:
            self._voice_busy = False

    def _voice_icon(self, refs):
        refs["play"].icon = ft.Icons.PAUSE_ROUNDED if refs["playing"] else ft.Icons.PLAY_ARROW_ROUNDED
        refs["play"].tooltip = "暂停" if refs["playing"] else "播放"
        if not refs["playing"]:
            for index, bar in enumerate(refs["bars"]):
                bar.scale = self.VOICE_BARS[index % len(self.VOICE_BARS)] / 20
        self._voice_paint(refs)

    def _voice_paint(self, refs):
        for control in (*refs["bars"], refs["play"], refs["slider"]):
            try:
                control.update()
            except (RuntimeError, AssertionError):
                return  # 页面或列表已重建，旧控件不再接收更新。

    def _voice_task_start(self, refs):
        self._voice_task_stop(refs)
        refs["task"] = self.ui.page.run_task(self._voice_poll, refs)

    def _voice_task_stop(self, refs):
        task = refs.get("task")
        refs["task"] = None
        if task is not None and not task.done():
            task.cancel()

    async def _voice_stop(self):
        self._voice_generation += 1
        refs, self._voice = self._voice, None
        if refs is not None:
            self._voice_task_stop(refs)
            refs["playing"] = False
            self._voice_icon(refs)
        elif not self._voice_busy:
            return
        try:
            await self.ui._app_icon_service().chat_audio_command("stop")
        except Exception:
            pass

    async def _voice_poll(self, refs):
        """播放期间每 300ms 取一次位置；条形动画由控件自身补间，不逐帧回传。"""
        service = self.ui._app_icon_service()
        try:
            while self._voice is refs:
                state = await service.chat_audio_state()
                # 获取状态期间可能切换到另一条语音。再次核对 refs 对象而非只比消息编号，
                # 这样同一条消息停止后立即重播，也不会被上一次轮询的结果暂停或清空。
                if self._voice is not refs:
                    return
                if not state.get("available"):
                    break
                ready = bool(state.get("ready"))
                if ready:
                    total = max(1000, int(state.get("duration") or refs["duration"]))
                    position = max(0, int(state.get("position") or 0))
                    if not refs.get("scrubbing"):
                        refs["slider"].max = total
                        refs["slider"].value = min(position, total)
                        self._voice_progress(refs, position)
                    refs["playing"] = bool(state.get("playing"))
                # 异步 prepare 期间保持“正在播放”的外观，避免第一帧就退回播放图标。
                if refs["playing"]:
                    refs["phase"] = (refs["phase"] + 1) % len(self.VOICE_BARS)
                    for index, bar in enumerate(refs["bars"]):
                        bar.scale = self.VOICE_BARS[(index + refs["phase"]) % len(self.VOICE_BARS)] / 20
                self._voice_icon(refs)
                if not refs["playing"]:
                    return
                await asyncio.sleep(.3)
        except (OSError, RuntimeError, TimeoutError):
            pass
        finally:
            if self._voice is refs and not refs["playing"]:
                self._voice = None

    async def transcribe(self, message):
        """长按菜单的“转文字”：复用离线语音模型，结果写回该消息并重新绘制气泡。"""
        ui = self.ui
        scope, epoch, account = ui._cache_scope(), ui.chat_epoch, ui.phone
        key = message_key(ui, message)
        try:
            path = await asyncio.to_thread(self._download, message, scope, account)
            if scope != ui._cache_scope() or epoch != ui.chat_epoch:
                return
            result = await ui._app_icon_service().voice_transcribe(str(path))
            if scope != ui._cache_scope() or epoch != ui.chat_epoch:
                return
            if not result.get("available"):
                raise ValueError({
                    "model_required": "语音模型还没准备好，请联网后再试一次",
                    "unsupported_format": "这条语音的格式暂不支持转文字",
                    "empty_audio": "这条语音里没有可识别的声音",
                    "android_only": "当前版本不支持转文字",
                    "native_plugin_missing": "当前安装包不支持转文字，请安装新版 JIMI",
                    "invalid_native_result": "当前安装包不支持转文字，请安装新版 JIMI",
                }.get(str(result.get("reason")), "暂时无法转文字，请稍后重试"))
            text = str(result.get("text") or "").strip()
            if not text:
                raise ValueError("没有识别出文字，可能环境太吵")
            # 转写内容属于本机显示附注。把它加回当前列表里仍然存在的同一条记录后再保存、重画，
            # 不要另发一条普通文字消息，也不要直接改 await 前保存的旧控件。
            for item in ui.chat_messages:
                if message_key(ui, item) == key:
                    item["_transcript"] = text
            ui._save_current_chat()
            ui.render_chat_messages()
            ui.show_snack("已转成文字")
        except Exception as exc:
            if scope == ui._cache_scope() and epoch == ui.chat_epoch:
                ui.show_chat_error(exc)

    def _download(self, message, scope, account):
        # 只接受服务端附件路径；下载经临时文件及大小校验后原子替换，下载期间拒绝重定向。
        ui = self.ui
        local = local_outgoing_attachment(ui.store.root, scope, message.get("_local_attachment"),
                                          message.get("client_message_id"))
        if local is not None:
            protect_cache_path(local)
            return local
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
        # Playback and transcription can fetch the same message concurrently.
        # Publish only a complete download; one worker must not unlink another's file.
        temporary = path.with_name(f"{path.stem}-{uuid.uuid4().hex}.partial")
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
            # The other consumer may already have opened the complete file.
            # Keep the first verified copy so its active file handle stays valid.
            with _DOWNLOAD_PUBLISH_LOCK:
                if not path.is_file():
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
        # 语音气泡与外部播放器共用原生停止入口；离开房间时先停气泡，再走原有附件收尾。
        await self._voice_stop()
        # 该标志只表示本控制器曾启动原生打开；关闭失败不能阻止页面退出。
        if not self._native_open:
            return
        self._native_open = False
        try:
            await self.ui._app_icon_service().chat_attachment_stop()
        except Exception:
            pass
