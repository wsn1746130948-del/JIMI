# Flet 聊天输入框与 Android 原生语音/附件输入器之间的事件桥。
# 原生层拥有录音与手势，Python 只处理完整动作；session_key 绑定每次挂载，防止旧控件投递事件。

"""Chat-only bridge to the native input/recording gestures.

No audio frames or animation ticks cross Python. A room-scoped result is the
only event allowed to update a draft or create an outgoing message.
"""
# Flet 0.86.5 reads handler annotations at runtime; postponed strings cannot
# resolve on_action. Keep the control's event types evaluated at definition time.

import asyncio
import json
from dataclasses import dataclass

import flet as ft
from jimi_feature_flags import CHAT_UPLOAD_FLAGS


@dataclass
class ComposerAction(ft.Event["NativeChatComposer"]):
    payload: str = "{}"


@ft.control("JimiChatComposer")
class NativeChatComposer(ft.LayoutControl):
    # 类型名、字段和 action 载荷对应 jimi-update-native 的 extension.dart/chat_composer.dart；
    # 同时改两端时仍要保留 prepare() 的能力门禁，Python 热更新无法新增旧 APK 缺少的 Dart 控件。
    input: ft.Control
    mention: ft.Control | None = None
    text_value: str = ""
    session_key: str = ""
    active: bool = True
    allow_images: bool = True
    allow_audio: bool = True
    allow_video: bool = True
    allow_files: bool = True
    allow_dictation: bool = True
    mode: str = "chat"
    has_attachments: bool = False
    voice_intro_seen: bool = False
    dark: bool = False
    accent: str = "#0088FF"
    on_accent: str = "#FFFFFF"
    text_color: str = "#16191F"
    subtext: str = "#666C75"
    surface_color: str = "#F4F5F8"
    on_action: ft.EventHandler[ComposerAction] | None = None


class ChatComposer:
    def __init__(self, ui):
        self.ui = ui
        self.control: NativeChatComposer | None = None
        self.legacy_image_button: ft.IconButton | None = None
        self.ready = False
        self.supports_search = False
        self.supports_oxygen = False
        self.supports_suggestion_flight = False
        self._checked = False
        self._sending: set[tuple[str, str]] = set()
        self._serial = 0

    async def prepare(self):
        # 仅探测一次原生能力；失败时继续使用旧输入路径，不能向旧 APK 下发未知控件类型。
        if self._checked:
            return
        self._checked = True
        try:
            result = await asyncio.wait_for(
                self.ui._app_icon_service().chat_composer_capabilities(), timeout=1.5)
            # 原生输入器按功能分别协商。设备能录音，不代表它也能显示搜索框、Oxygen 滑页和推荐气泡动画。
            # 新增动作时先检查返回的能力，再构建对应控件。兼容路径仍应能直接打字和发送。
            self.ready = isinstance(result, dict) and result.get("available") is True
            self.supports_search = self.ready and result.get("search_ai") is True
            self.supports_oxygen = self.ready and result.get("oxygen") is True
            self.supports_suggestion_flight = self.supports_oxygen and result.get("oxygen_suggestion_flight") is True
        except Exception:
            # Old installed native renderers must never receive unknown widgets.
            self.ready = False
        if self.supports_search:
            for name in ("_search_composer", "_ai_composer"):
                bridge = getattr(self.ui, name, None)
                if bridge is not None:
                    bridge.upgrade_if_ready()
        if self.ready:
            # 语音模型在后台提前准备：用户第一次按麦克风时不再弹出“请先下载模型”。
            self.ui.page.run_task(self._prepare_voice_model)

    async def _prepare_voice_model(self):
        try:
            await self.ui._app_icon_service().voice_prepare_model(True)
        except Exception:
            pass  # 离线或旧客户端保留按需下载路径。

    def build(self, field, mention=None):
        # 重建前停用旧控件，再增加挂载序号；同一个 chat_epoch 下的重建也必须拥有新 session_key。
        self.detach()
        self._serial += 1
        ui = self.ui
        session = f"{ui.chat_epoch}:{self._serial}"
        self.control = NativeChatComposer(
            input=field, mention=mention, text_value=str(field.value or ""),
            session_key=session, allow_images=ui.feature_enabled("chat_images"),
            allow_audio=ui.feature_enabled(CHAT_UPLOAD_FLAGS["audio"]),
            allow_video=ui.feature_enabled(CHAT_UPLOAD_FLAGS["video"]),
            allow_files=ui.feature_enabled(CHAT_UPLOAD_FLAGS["file"]),
            voice_intro_seen=ui.store.settings.get("voice_input_intro_seen") is True,
            accent=ui.palette.accent, on_accent=ui.palette.on_accent,
            text_color=ui.palette.text, subtext=ui.palette.subtext,
            surface_color=ui.palette.card, dark=bool(ui.dark),
            on_action=self.handle,
        )
        field.on_change = self.changed
        field.on_selection_change = self.remember_selection
        return self.control

    # MobileUI._apply_feature_switches 只改变在场输入器的附件权限，避免重建时丢失光标和草稿。
    # 这些字段控制入口，handle 和 jimi_chat_media 在处理实际动作时还会重新判断是否允许。
    def refresh_upload_policy(self):
        control = self.control
        image_enabled = self.ui.feature_enabled("chat_images")
        if control is not None:
            control.allow_images = image_enabled
            control.allow_audio = self.ui.feature_enabled(CHAT_UPLOAD_FLAGS["audio"])
            control.allow_video = self.ui.feature_enabled(CHAT_UPLOAD_FLAGS["video"])
            control.allow_files = self.ui.feature_enabled(CHAT_UPLOAD_FLAGS["file"])
            self._update(control)
        elif self.legacy_image_button is not None:
            self.legacy_image_button.visible = image_enabled
            self._update(self.legacy_image_button)

    @staticmethod
    def remember_selection(event):
        # Flet only keeps its local selection current when this handler exists.
        # Track the user's caret without sending another update back to the IME.
        # 只记录选区，不要在这里同步 update。用户拖动光标会连续触发选区事件，
        # 较早一帧若从 Python 回送到输入法，就会把光标拉回旧位置。
        event.control.selection = event.selection

    def changed(self, _=None):
        ui, control = self.ui, self.control
        if control is not None and ui.chat_input is control.input:
            value = str(ui.chat_input.value or "")
            if control.text_value != value:
                control.text_value = value
                self._update(control)

    @staticmethod
    def _update(control):
        try:
            control.update()
        except (RuntimeError, AssertionError):
            pass  # A route can unmount before a final async result arrives.

    def set_active(self, active):
        if self.control is not None and self.control.active != bool(active):
            self.control.active = bool(active)
            self._update(self.control)

    def detach(self):
        # 停用原生动作并释放 Python 控件引用；已完成录音仍可能迟到，由 handle 校验归属。
        self.set_active(False)
        self.control = None
        self.legacy_image_button = None
        self._sending.clear()

    async def handle(self, event):
        # 先处理设备级说明确认，再检查控件、账号会话与功能开关；过期语音事件只清理临时录音。
        # 发送动作从原生事件读取最终文字，并按 UTF-16 单元设置光标，以匹配 Flutter 对非 BMP 字符的索引。
        ui, control = self.ui, self.control
        try:
            value = json.loads(event.payload)
        except (AttributeError, TypeError, ValueError):
            return
        if isinstance(value, dict) and value.get("action") == "voice_intro_ack":
            # This device-wide preference remains valid even if the user leaves
            # the room immediately after pressing the explanation's button.
            if ui.store.settings.get("voice_input_intro_seen") is not True:
                ui.store.settings["voice_input_intro_seen"] = True
                try:
                    ui.store.save_settings()
                except OSError:
                    ui.show_snack("使用说明已关闭，暂时无法保存确认状态", True)
            if control is not None:
                control.voice_intro_seen = True
                self._update(control)
            return
        # 先前的房间可能在松手和收到录音结果之间就被关闭。丢弃过期动作时仍需释放临时录音，
        # 不能让新房间继承上个房间的 WAV，也不能把设备级说明确认一起作废。
        if (not isinstance(value, dict) or control is None or not control.active
                or value.get("session_key") != control.session_key or ui._stopped
                or ui.chat_input is not control.input or not ui.active_chat
                or not ui.feature_enabled("send_messages")):
            if isinstance(value, dict) and value.get("action") == "voice":
                await ui._chat_media.discard_recording(value.get("path"))
            return
        action = value.get("action")
        if action == "image":
            if ui.feature_enabled("chat_images"):
                ui.open_chat_image_options()
        elif action in {"file", "audio", "video"}:
            if ui.feature_enabled(CHAT_UPLOAD_FLAGS[action]):
                await ui._chat_media.pick(action)
            else:
                ui.show_snack("管理员已关闭这类附件上传", True)
        elif action == "voice":
            path = value.get("path")
            duration = value.get("duration_ms")
            if (ui.feature_enabled(CHAT_UPLOAD_FLAGS["voice"])
                    and isinstance(path, str) and isinstance(duration, (int, float))
                    and not isinstance(duration, bool) and 0 < duration <= 61000):
                await ui._chat_media.send_recording(path, duration / 1000)
            else:
                await ui._chat_media.discard_recording(path)
        elif action in {"text", "send"}:
            text = value.get("text")
            if not isinstance(text, str) or len(text) > 100000:
                return
            if action == "text" and value.get("client_applied") is True:
                # New native clients already called the original field's
                # onChanged. Replaying that snapshot can erase newer typing.
                return
            token = (control.session_key, text)
            if action == "send" and token in self._sending:
                return
            # The widget reads EditableText directly; Python change events can
            # arrive later than a quick tap on Send.
            if ui.chat_input.value != text:
                ui.chat_input.value = text
                end = len(text.encode("utf-16-le")) // 2
                ui.chat_input.selection = ft.TextSelection(base_offset=end, extent_offset=end)
                self._update(ui.chat_input)
            self.changed()
            if action == "send" and text.strip():
                self._sending.add(token)
                try:
                    await ui.send_chat_message()
                finally:
                    self._sending.discard(token)
        elif action in {"error", "info"}:
            message = value.get("message")
            if isinstance(message, str) and message:
                ui.show_snack(message[:300], action == "error")


class SearchAIComposer:
    """Reuse native dictation/menu motion without giving search chat permissions.

    The draft and pending attachment descriptors belong to this exact field and
    account. No selected file is copied into history or uploaded by the picker.
    """
    def __init__(self, ui, mode, owner=None):
        if mode not in {"ai", "search", "oxygen"}:
            raise ValueError("unsupported composer mode")
        self.ui, self.mode, self.owner = ui, mode, owner
        self.control = self.field = self.strip = self.body_host = None
        self.attachments = []
        self.scope = ""
        self._login_session = None
        self._serial = 0
        self._picking = self._sending = False

    def _current(self):
        ui = self.ui
        if self.mode == "oxygen":
            return (self.owner.can_type() and self.field is not None and not self.field.disabled
                    and self.scope == ui._cache_scope() and self._login_session is ui.session)
        # 同账号重新登录会得到相同 scope，但 session 对象已换；这两道检查分别隔离账号数据和登录生命周期。
        expected = ui.followup_input if self.mode == "ai" else ui.aurora_input
        entry = ui._secondary_stack[-1] if ui._secondary_stack else None
        route = bool(entry and entry.get("kind") == "ai" and not entry.get("closing")) if self.mode == "ai" else (
            not entry and ui.active_tab == "search")
        return (not ui._stopped and self.scope == ui._cache_scope() and self._login_session is ui.session and expected is self.field
                and self.field is not None and not self.field.disabled and route)

    def _visible(self):
        return (not self.ui._stopped
                and getattr(getattr(self.ui,"_background_messages",None),"visible",True)
                and getattr(getattr(self.ui,"_functions",None),"_active",None) is None)

    def _native(self, field):
        ui = self.ui
        return NativeChatComposer(input=field, mode=self.mode,
            allow_dictation=self.mode != "oxygen" or ui.feature_enabled("oxygen_voice"),
            session_key=f"{self.mode}:{self._serial}", text_value=str(field.value or ""),
            active=self._current() and self._visible(), has_attachments=bool(self.attachments),
            voice_intro_seen=ui.store.settings.get("search_voice_intro_seen") is True,
            accent=ui.palette.accent, on_accent=ui.palette.on_accent,
            text_color=ui.palette.text, subtext=ui.palette.subtext,
            surface_color=ui.palette.card, dark=bool(ui.dark), on_action=self.handle)

    def upgrade_if_ready(self):
        # A delayed renderer probe upgrades the existing field in place; it
        # must not rebuild the AI transcript, clear a draft, or require restart.
        if (self.control is not None or self.field is None or self.body_host is None
                or not self.ui._chat_composer.supports_search
                or self.scope != self.ui._cache_scope() or self._login_session is not self.ui.session):
            return
        self._serial += 1
        self.control = self._native(self.field)
        self.body_host.content = self.control
        ChatComposer._update(self.body_host)

    def build(self, field):
        self.detach()
        self.field, self.scope = field, self.ui._cache_scope()
        self._login_session = self.ui.session
        self._serial += 1
        ui = self.ui
        native = (ui._chat_composer.supports_oxygen if self.mode == "oxygen" else
                  ui._chat_composer.ready and ui._chat_composer.supports_search)
        if native:
            self.control = self._native(field)
            body = self.control
        else:
            def unavailable(_):
                ui.show_snack("本地语音输入需使用包含新语音组件的 Android 安装包", neutral=True)
            actions = ([] if self.mode == "search" else [ft.IconButton(icon=ft.Icons.ADD_ROUNDED,
                icon_color=ui.palette.subtext, on_click=self.open_menu, tooltip="添加照片或文档")])
            actions.extend([field, ft.IconButton(
                icon=ft.Icons.MIC_NONE_ROUNDED if self.mode == "search" else ft.Icons.SEND_ROUNDED,
                icon_color=ui.palette.subtext if self.mode == "search" else ui.palette.on_accent,
                bgcolor="#00000000" if self.mode == "search" else ui.palette.accent,
                on_click=unavailable if self.mode == "search" else self._send,
                tooltip="语音输入" if self.mode == "search" else "发送")])
            body = ft.Row(controls=actions, spacing=2,
                          vertical_alignment=ft.CrossAxisAlignment.CENTER)
        field.on_change = self.changed
        field.on_selection_change = ChatComposer.remember_selection
        self.body_host = ft.Container(content=body,expand=self.mode == "search")
        if self.mode == "search":
            return self.body_host
        self.strip = ft.Row(controls=[], wrap=True, spacing=6, run_spacing=4, visible=False)
        return ft.Column(tight=True, spacing=4, controls=[self.strip, self.body_host])

    def changed(self, _=None):
        if self.field is None:
            return
        if self.mode == "search":
            self.ui.search_draft = str(self.field.value or "")
            suggestions = getattr(self.ui, "_search_suggestions", None)
            if suggestions is not None:
                suggestions.refresh()
        if self.control is not None:
            self.control.text_value = str(self.field.value or "")
            self.control.has_attachments = bool(self.attachments)
            ChatComposer._update(self.control)

    def set_active(self, active):
        if self.mode == "search":
            suggestions = getattr(self.ui, "_search_suggestions", None)
            if suggestions is not None:
                suggestions.set_active(bool(active) and self._visible() and self._current())
        elif self.mode == "oxygen":
            self.owner.set_welcome_active(bool(active) and self._visible() and self._current())
        if self.control is not None:
            active = (bool(active) and self._visible() and self.field is not None and not self.field.disabled
                      and self.scope == self.ui._cache_scope() and self._login_session is self.ui.session)
            if self.control.active and not active:
                # Reject a final recognition event that was already queued
                # before pause/cover, even if foreground resumes immediately.
                self._serial += 1
                self.control.session_key = f"{self.mode}:{self._serial}"
            self.control.active = active
            ChatComposer._update(self.control)

    def detach(self):
        self.set_active(False)
        if self.mode == "search":
            suggestions = getattr(self.ui, "_search_suggestions", None)
            if suggestions is not None:
                suggestions.detach()
        self.control = self.field = self.strip = self.body_host = None
        self.attachments = []

    def _paint_attachments(self):
        if self.strip is not None:
            def chip(item):
                def remove(_):
                    if item in self.attachments:
                        self.attachments.remove(item)
                        self._paint_attachments()
                return ft.Container(border_radius=12, bgcolor=self.ui.palette.input, padding=4,
                    content=ft.Row(tight=True, spacing=4, controls=[
                        ft.Icon(ft.Icons.IMAGE_OUTLINED if item["kind"] == "image" else ft.Icons.DESCRIPTION_OUTLINED, size=16),
                        ft.Text(item["name"], size=12, max_lines=1, width=115, overflow=ft.TextOverflow.ELLIPSIS),
                        ft.IconButton(icon=ft.Icons.CLOSE_ROUNDED, icon_size=15, width=28, height=28,
                                      padding=3, on_click=remove, tooltip="移除附件")]))
            self.strip.controls = [chip(item) for item in self.attachments]
            self.strip.visible = bool(self.attachments)
            ChatComposer._update(self.strip)
        self.changed()

    def clear_attachments(self):
        self.attachments = []
        self._paint_attachments()

    def open_menu(self, _=None):
        from jimi_plus_ui import badge
        ui = self.ui
        def choose(kind):
            def clicked(_):
                ui.close_dialog()
                ui.page.run_task(self.pick, kind)
            return clicked
        ui.show_dialog("添加附件", ft.Row(controls=[
            ft.Container(expand=True, padding=14, border_radius=18, bgcolor=ui.palette.input,
                on_click=choose(kind), content=ft.Column(tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[ft.Icon(icon, color=ui.palette.accent), ft.Text(label), badge(ui,font_size=10)]))
            for kind,label,icon in (("image","照片",ft.Icons.IMAGE_OUTLINED),
                                    ("file","文档",ft.Icons.DESCRIPTION_OUTLINED))]),
            [ft.TextButton("取消",on_click=lambda _:ui.close_dialog())])

    def attachment_allowed(self):
        import jimi_ai
        ui = self.ui
        if not ui._plus_quota_state().get("is_plus"):
            ui.show_snack("照片与文档分析仅限 Plus 用户", neutral=True)
            return False
        profile = jimi_ai.select_profile(ui._current_ai_release(),ui._selected_ai_model_id())
        if not jimi_ai.supports_attachments(profile):
            ui.show_snack("请先选择支持照片与文档的 DeepSeek 官方 Flash 模型", neutral=True)
            return False
        return True

    async def pick(self, kind):
        # 同一个附件选择器也供 Oxygen 使用。两条发送入口分别是 perform_ai_followup 和
        # jimi_oxygen_search 中会话的 send，最终都经过 _run_ai，所以这里不提前扣次。
        # 这里只登记本地附件描述；真正上传和额度预约由 perform_ai_followup -> _run_ai 统一处理。
        # 文件选择器跨 await 返回时，原输入框可能已卸载，因此每次读完文件仍需核对宿主和账号。
        if kind not in {"image","file"} or self._picking or not self._current() or not self.attachment_allowed():
            return
        if len(self.attachments) >= 4:
            self.ui.show_snack("每次最多添加 4 个附件", neutral=True)
            return
        from jimi_ai_attachments import IMAGE_EXTENSIONS, DOCUMENT_EXTENSIONS, describe_attachment
        from jimi_storage_cleanup import protect_cache_path
        self._picking = True
        field, scope = self.field, self.scope
        turn = self.owner.ticket if self.mode == "oxygen" else None
        def current():
            return (self._current() and field is self.field and scope == self.scope
                    and (self.mode != "oxygen" or self.owner.ticket == turn))
        try:
            options = {"dialog_title":"选择照片" if kind == "image" else "选择文档",
                "allow_multiple":True,"with_data":False,"file_type":ft.FilePickerFileType.CUSTOM,
                "allowed_extensions":[ext.lstrip(".") for ext in sorted(IMAGE_EXTENSIONS if kind == "image" else DOCUMENT_EXTENSIONS)]}
            files = await ft.FilePicker().pick_files(**options)
            if not files or not current():
                return
            available = 4 - len(self.attachments)
            for item in files[:available]:
                if not item.path:
                    raise ValueError("无法读取所选文件，请换一个文件重试")
                descriptor = await asyncio.to_thread(describe_attachment,item.path,item.name)
                if not current():
                    return
                protect_cache_path(item.path, seconds=600)
                if not any(old["path"] == descriptor["path"] for old in self.attachments):
                    self.attachments.append(descriptor)
            self._paint_attachments()
            if len(files) > available:
                self.ui.show_snack("每次最多添加 4 个附件", neutral=True)
        except Exception as exc:
            if current():
                self.ui.show_snack(str(exc), True)
        finally:
            self._picking = False

    async def handle(self,event):
        try:
            value = json.loads(event.payload)
        except (AttributeError, TypeError, ValueError):
            return
        control = self.control
        if (not isinstance(value,dict) or control is None or not control.active
                or value.get("session_key") != control.session_key or not self._current() or not self._visible()):
            return
        action = value.get("action")
        if action == "voice_intro_ack":
            self.ui.store.settings["search_voice_intro_seen"] = True
            self.ui.store.save_settings()
            control.voice_intro_seen = True
            ChatComposer._update(control)
        elif action in {"image","file"} and self.mode in {"ai","oxygen"}:
            await self.pick(action)
        elif action in {"text","send"}:
            text = value.get("text")
            if not isinstance(text,str) or len(text) > 100000:
                return
            # 客户端已经写入文本时，迟到的 text 回调只表示编辑曾发生，不再写回。
            # send 事件仍以此次提交携带的正文为准，避免紧接语音识别按下发送时漏掉末尾几个字。
            if action == "text" and value.get("client_applied") is True:
                return
            if self.field.value != text:
                self.field.value = text
                end = len(text.encode("utf-16-le")) // 2
                self.field.selection = ft.TextSelection(base_offset=end,extent_offset=end)
                ChatComposer._update(self.field)
            self.changed()
            if action == "send" and self.mode == "oxygen":
                # Oxygen owns its own per-conversation busy guard. A reply in
                # an older conversation must not block the new composer.
                await self.owner.send()
            elif action == "send" and self.mode == "ai" and not self._sending:
                self._sending = True
                try:
                    await self._send()
                finally:
                    self._sending = False
        elif action in {"error","info"} and isinstance(value.get("message"),str):
            self.ui.show_snack(value["message"][:300], action == "error")

    async def _send(self, _=None):
        if self.mode == "oxygen":
            await self.owner.send()
        else:
            await self.ui.perform_ai_followup()


def search_composer(ui, field):
    bridge = getattr(ui,"_search_composer",None)
    if bridge is None:
        bridge = ui._search_composer = SearchAIComposer(ui,"search")
    field.expand = True
    content = bridge.build(field)
    suggestions = getattr(ui, "_search_suggestions", None)
    if suggestions is not None and ui.oxygen_active:
        return suggestions.attach(field, content, left=48 if field.prefix_icon else 0,
                                  size=field.hint_style.size)
    return content


def ai_composer(ui, field):
    bridge = getattr(ui,"_ai_composer",None)
    if bridge is None:
        bridge = ui._ai_composer = SearchAIComposer(ui,"ai")
    return bridge.build(field)
