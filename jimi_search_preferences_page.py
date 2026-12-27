"""Presentation and per-opening event state for the search preferences route."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import flet as ft

import jimi_assistant_voice_prefs as voice_prefs
import jimi_browser as browser_design

if TYPE_CHECKING:
    from typing import TypedDict

    from jimitalk_phone import MobileUI

    # 与 voice_prefs.public_config 的校验结果一致，页面只使用公开名称和音色标识。
    class _SpeechOptions(TypedDict):
        name: str
        voices: list[str]


class SearchPreferencesPage:
    def __init__(self, ui: MobileUI) -> None:
        self.ui = ui
        self.scope = self.ui._cache_scope()
        self.session = self.ui.session
        # 页面成功入栈后才绑定 entry，登录会话和栈项共同决定回调是否仍然有效。
        self.entry: dict[str, object] | None = None
        self.choices = ft.RadioGroup(value=browser_design.preferred_engine(self.ui),
            content=ft.Column(spacing=10, controls=[
                ft.Radio(value=engine, label=label,
                    active_color=self.ui.palette.accent,
                    label_style=ft.TextStyle(size=16, color=self.ui.palette.text))
                for engine, label in browser_design.SEARCH_ENGINES
            ]))
        self.ai_choices = ft.RadioGroup(content=ft.Column(spacing=10))
        # 偏好页单独持有额度控件，避免替换对话页已经登记的控件引用。
        self.quota_notice = self.ui._build_ai_quota_notice(register=False)
        self.quota_notice.padding = 0
        self.plus_validity = ft.Text("", size=12, color=self.ui.palette.subtext, visible=False)
        self.painted_options: tuple[tuple[str, str, bool], ...] | None = None
        self.speech_section: ft.Column | None = None
        self.painted_speech: _SpeechOptions | None = None

    def show(self) -> None:
        # 先用本地配置绘制。后续模型目录更新和额度变化都从同一刷新回调进入。
        self.paint_ai_choices()
        self.ai_choices.on_change = self.select_ai
        self.ui._search_preferences_ai_refresh = self.refresh_ai_choices

        self.choices.on_change = self.select
        sections: list[ft.Control] = [self.ui.card(ft.Column(tight=True, spacing=10, controls=[
            ft.Text(title, size=16, weight=ft.FontWeight.W_700, color=self.ui.palette.text),
            controls,
        ]), padding=14) for title, controls in (("搜索引擎", self.choices),
            ("AI模型", ft.Column(tight=True, spacing=8, controls=[self.ai_choices, self.quota_notice, self.plus_validity])))
            if self.ui.feature_enabled("search_engine" if title == "搜索引擎" else "ai_model")]
        # 音色跟随 Oxygen 助手的可用性。下方推荐入口在两种模式中共用。
        if self.ui.phone and self.ui.oxygen_active and all(
                self.ui.feature_enabled(flag) for flag in ("search", "oxygen_assistant", "ai_search")):
            self.painted_speech = self.ui._speech_config
            self.speech_section = ft.Column(tight=True, spacing=10, controls=self.voice_controls())
            sections.append(self.ui.card(self.speech_section, padding=14))
        if self.ui.phone:
            sections.append(self.ui.card(self.ui._recommendation_summary(
                lambda _: self.ui.open_personalization_page() if self.current() else None), padding=14))
        self.ui.show_secondary(ft.Container(expand=True, bgcolor=self.ui.palette.bg,
            content=ft.Column(expand=True, spacing=0, controls=[
                self.ui.page_header("搜索偏好", back=self.ui.go_back),
                ft.ListView(expand=True, padding=16, spacing=10, controls=sections),
            ])), kind="search_preferences")
        if self.ui._secondary_stack and self.ui._secondary_stack[-1].get("kind") == "search_preferences":
            self.entry = self.ui._secondary_stack[-1]
            if self.speech_section is not None:
                # Reopening preferences picks up administrator changes without restarting JIMI.
                self.ui.page.run_task(self.ui._refresh_ai_config, self.ui.api.base_url)

    def current(self) -> bool:
        # 返回后再次打开同一页，路由名和账号都可能没变，旧请求仍不能操作新控件。
        return not (self.ui._stopped or self.ui._secondary_closing or self.scope != self.ui._cache_scope()
                    or self.session is not self.ui.session
                    or not self.ui._secondary_stack or self.ui._secondary_stack[-1] is not self.entry
                    or self.entry is None or self.entry.get("closing") or self.ui._full_account_ban or self.ui._policy_pending())

    def paint_ai_choices(self) -> tuple[bool, bool, bool]:
        # 只有标识、显示名、Plus 标识或顺序改变才重建选项。切换选中项只改组状态。
        options = self.ui._ai_model_options()
        option_key = tuple((item["id"], item["name"], bool(item.get("plus_only"))) for item in options)
        selected = self.ui._selected_ai_model_id()
        choices_changed = (self.painted_options != option_key or self.ai_choices.value != selected
                           or self.ai_choices.disabled != (not options))
        if self.painted_options != option_key:
            self.ai_choices.content.controls = [
                ft.Radio(value=option["id"], label=option["name"] + (" · Plus专享" if option.get("plus_only") else ""),
                         active_color=self.ui.palette.accent,
                         label_style=ft.TextStyle(size=16, color=self.ui.palette.text))
                for option in options
            ] if options else [ft.Text("暂无可用的AI模型", size=14, color=self.ui.palette.subtext)]
            self.painted_options = option_key
        self.ai_choices.value, self.ai_choices.disabled = selected, not options
        # 额度和会员有效期要来自同一次读取，避免到期时两处显示不同步。
        state = self.ui._plus_quota_state()
        fresh = self.ui._build_ai_quota_notice(register=False, state=state)
        quota_changed = (self.quota_notice.visible != fresh.visible or self.quota_notice.content.value != fresh.content.value
                         or self.quota_notice.content.visible != fresh.visible)
        self.quota_notice.visible = fresh.visible
        self.quota_notice.content.value = fresh.content.value
        self.quota_notice.content.visible = fresh.visible
        expires_at = state.get("expires_at")
        previous_validity = (self.plus_validity.value, self.plus_validity.visible)
        # 时间戳缺失、溢出或会员失效时，不能继续显示上一次成功格式化的日期。
        self.plus_validity.value = ""
        self.plus_validity.visible = False
        if state.get("is_plus") and type(expires_at) in (int, float) and expires_at > 0:
            try:
                self.plus_validity.value = "Plus有效期至 " + time.strftime(
                    "%Y-%m-%d %H:%M", time.localtime(expires_at))
                self.plus_validity.visible = True
            except (OverflowError, OSError, ValueError):
                pass
        return choices_changed, quota_changed, previous_validity != (self.plus_validity.value, self.plus_validity.visible)

    def paint_updates(self) -> None:
        # 与 paint_ai_choices 的三个返回值顺序一致，分别局部刷新模型选项、额度、有效期。
        changes = self.paint_ai_choices()
        for control, changed in zip((self.ai_choices, self.quota_notice, self.plus_validity), changes):
            if changed:
                try:
                    control.update()
                except (AssertionError, RuntimeError):
                    pass

    def refresh_ai_choices(self) -> None:
        if self.current():
            self.paint_updates()
            # 管理员可以只改朗读配置，不能用聊天模型是否更新来推断音色有无变化。
            if self.speech_section is not None and self.painted_speech != self.ui._speech_config:
                self.painted_speech = self.ui._speech_config
                self.speech_section.controls = self.voice_controls()
                try:
                    self.speech_section.update()
                except (AssertionError, RuntimeError):
                    pass

    def select_ai(self, event: Any) -> None:
        if not self.current():
            return
        value = event.control.value
        # 从绘制到点击之间，管理员可能已撤下模型。按最新目录复核，失效选项不落盘。
        if not isinstance(value, str) or value not in {option["id"] for option in self.ui._ai_model_options()}:
            self.ai_choices.value = self.ui._selected_ai_model_id()
            self.ai_choices.update()
            return
        if not self.ui._select_ai_model(value):
            self.ai_choices.value = self.ui._selected_ai_model_id()
            self.ai_choices.update()
            self.ui.show_snack("AI模型偏好保存失败，请检查存储空间", True)
            return
        self.paint_updates()
        if self.ui._plus_quota_state(value).get("limited"):
            self.ui._show_plus_quota_hint()

    def select(self, event: Any) -> None:
        if not self.current():
            return
        value = event.control.value
        if not isinstance(value, str) or value not in {"baidu", "bing"}:
            return
        previous = self.ui.store.settings.get("web_search_engine")
        if value == browser_design.preferred_engine(self.ui):
            return
        self.ui.store.settings["web_search_engine"] = value
        try:
            self.ui.store.save_settings()
        except (OSError, ValueError, TypeError):
            # 缺省值由浏览器模块决定。原来未设置时删除新键，避免把当前默认值写成用户偏好。
            if previous is None:
                self.ui.store.settings.pop("web_search_engine", None)
            else:
                self.ui.store.settings["web_search_engine"] = previous
            self.choices.value = browser_design.preferred_engine(self.ui)
            self.ui.page.update()
            self.ui.show_snack("搜索偏好保存失败，请检查存储空间", True)

    def voice_controls(self) -> list[ft.Control]:
        controls: list[ft.Control] = [
            ft.Text("小基米朗读音色", size=16, weight=ft.FontWeight.W_700, color=self.ui.palette.text)]
        if not self.ui._speech_config:
            controls.append(ft.Text("暂无可用的云端语音模型", size=14, color=self.ui.palette.subtext))
            return controls
        controls.append(ft.Text(f"朗读时，回答文字会发送给云端语音服务「{self.ui._speech_config['name']}」。",
                                size=13, color=self.ui.palette.subtext))
        # 选中值始终使用服务端音色标识，中文显示名可以重名或随版本调整。
        voices = ft.RadioGroup(value=voice_prefs.get_voice(self.ui),
            content=ft.Column(spacing=10, controls=[
                ft.Radio(value=code, label=voice_prefs.VOICE_NAMES.get(code, code),
                         active_color=self.ui.palette.accent,
                         label_style=ft.TextStyle(size=16, color=self.ui.palette.text))
                for code in voice_prefs.voice_options(self.ui)
            ]))

        def select_voice(event) -> None:
            if self.current() and not voice_prefs.set_voice(self.ui, event.control.value):
                voices.value = voice_prefs.get_voice(self.ui)
                voices.update()
                self.ui.show_snack("朗读音色保存失败，请重试", True)

        voices.on_change = select_voice
        return [*controls, voices]
