# Flet 聊天输入框与 Android 原生语音/附件输入器之间的事件桥。
# 原生层拥有录音与手势，Python 只处理完整动作；session_key 绑定每次挂载，防止旧控件投递事件。

"""Chat-only bridge to the native input/recording gestures.

No audio frames or animation ticks cross Python. A room-scoped result is the
only event allowed to update a draft or create an outgoing message.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass

import flet as ft


@dataclass
class ComposerAction(ft.Event["NativeChatComposer"]):
    payload: str = "{}"


@ft.control("JimiChatComposer")
class NativeChatComposer(ft.LayoutControl):
    input: ft.Control
    mention: ft.Control | None = None
    text_value: str = ""
    session_key: str = ""
    active: bool = True
    allow_images: bool = True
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
        self.ready = False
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
            self.ready = isinstance(result, dict) and result.get("available") is True
        except Exception:
            # Old installed native renderers must never receive unknown widgets.
            self.ready = False

    def build(self, field, mention=None):
        # 重建前停用旧控件，再增加挂载序号；同一个 chat_epoch 下的重建也必须拥有新 session_key。
        self.detach()
        self._serial += 1
        ui = self.ui
        session = f"{ui.chat_epoch}:{self._serial}"
        self.control = NativeChatComposer(
            input=field, mention=mention, text_value=str(field.value or ""),
            session_key=session, allow_images=ui.feature_enabled("chat_images"),
            voice_intro_seen=ui.store.settings.get("voice_input_intro_seen") is True,
            accent=ui.palette.accent, on_accent=ui.palette.on_accent,
            text_color=ui.palette.text, subtext=ui.palette.subtext,
            surface_color=ui.palette.card, dark=bool(ui.dark),
            on_action=self.handle,
        )
        field.on_change = self.changed
        return self.control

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
            await ui._chat_media.pick(action)
        elif action == "voice":
            path = value.get("path")
            duration = value.get("duration_ms")
            if (isinstance(path, str) and isinstance(duration, (int, float))
                    and not isinstance(duration, bool) and 0 < duration <= 61000):
                await ui._chat_media.send_recording(path, duration / 1000)
            else:
                await ui._chat_media.discard_recording(path)
        elif action in {"text", "send"}:
            text = value.get("text")
            if not isinstance(text, str) or len(text) > 100000:
                return
            token = (control.session_key, text)
            if action == "send" and token in self._sending:
                return
            # The widget reads EditableText directly; Python change events can
            # arrive later than a quick tap on Send.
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
