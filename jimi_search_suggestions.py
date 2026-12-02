"""Account-scoped suggestions for the empty search field."""

import asyncio
import time

import flet as ft


class SearchSuggestions:
    interval = 4
    transition_ms = 220

    def __init__(self, ui):
        self.ui = ui
        self.field = self.host = self.viewport = None
        self.cards = ()
        self.active = False
        self.task = None
        self.rotation = None
        self.scope = self.session = None
        self.default_hint = None
        self.index = 0
        self.visible_choice = ""
        self.transition = None
        self.new_visit = True
        self.preparing_slide = False

    def attach(self, field, input_control, *, left, size):
        self.detach()
        self.field = field
        self.scope, self.session = self.ui._cache_scope(), self.ui.session
        self.default_hint = field.hint_text
        self.cards = tuple(
            ft.Container(
                left=0, right=0, top=0, bottom=0,
                alignment=ft.Alignment.CENTER_LEFT,
                offset=ft.Offset(0, 0),
                content=ft.Text("", size=size, color=self.ui.palette.subtext,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            )
            for _ in range(2)
        )
        self.viewport = ft.Stack(clip_behavior=ft.ClipBehavior.HARD_EDGE,
                                 controls=list(self.cards))
        self.host = ft.TransparentPointer(left=left, right=48, top=0, bottom=0,
                                          visible=False, content=self.viewport)
        return ft.Stack(expand=True, height=56, fit=ft.StackFit.EXPAND,
                        controls=[input_control, self.host])

    def _eligible(self):
        ui = self.ui
        if not (self.active and self.host is not None and self.field is ui.aurora_input
                and self.scope == ui._cache_scope() and self.session is ui.session
                and not ui.aurora_active and not ui._stopped and not ui.search_query()
                and ui.oxygen_active and ui.feature_enabled("local_search")):
            return False
        from jimi_personalization import basic_enabled, consent

        return basic_enabled(ui) or consent(ui) is True

    @staticmethod
    def _update(control):
        try:
            control.update()
            return True
        except (AssertionError, RuntimeError):
            return False  # The parent may not have mounted or may have detached.

    def _cancel(self):
        self.rotation = None
        if self.task is not None:
            self.task.cancel()
            self.task = None
        self.transition = None
        self.preparing_slide = False

    def detach(self):
        self._cancel()
        self.active = False
        self.field = self.host = self.viewport = self.scope = self.session = None
        self.cards = ()
        self.visible_choice = ""
        self.new_visit = True

    def set_active(self, active):
        if self.active != active:
            self.active = active
            self.new_visit = True
            self.refresh()

    def _display(self, text, *, update=True):
        if not self.host:
            return
        first, second = self.cards
        first.content.value = text
        first.animate_offset = second.animate_offset = None
        first.offset, second.offset = ft.Offset(0, 0), ft.Offset(0, 1)
        self.index = 0
        self.visible_choice = text
        self.field.hint_text = "" if text else self.default_hint
        self.host.visible = bool(text)
        if update:
            self._update(self.field)
            self._update(self.host)
        if text:
            from jimi_personalization import remember_suggestions
            remember_suggestions(self.ui, "search", (text,))

    def refresh_ranked(self):
        """Apply late local evidence without interrupting a slide or a typed draft."""
        if self.task is None or not self._eligible():
            self.refresh()
        elif self.transition is None and not self.preparing_slide:
            from jimi_personalization import suggestions
            choices = suggestions(self.ui, "search")
            if choices and self.visible_choice != choices[0]:
                self._display(choices[0])

    def refresh(self):
        if not self._eligible():
            if self.task is not None or self.visible_choice:
                self._cancel()
                self._display("")
            return
        if self.task is not None:
            return
        from jimi_personalization import begin_suggestion_visit, suggestions

        if self.new_visit:
            begin_suggestion_visit(self.ui, "search")
            self.new_visit = False
        items = suggestions(self.ui, "search")
        if not items:
            if self.visible_choice:
                self._display("")
            return
        if self.visible_choice not in items:
            self._display(items[0])
        if len(items) > 1:
            self.rotation = object()
            self.task = self.ui.page.run_task(self._rotate, self.rotation)

    def query(self):
        if not self._eligible() or not self.host.visible:
            return ""
        if self.transition is not None:
            target, midpoint = self.transition
            if time.monotonic() >= midpoint:
                return target
        return self.visible_choice

    async def _rotate(self, rotation):
        from jimi_personalization import remember_suggestions, suggestions

        host = self.host
        try:
            while self._eligible() and host is self.host and rotation is self.rotation:
                await asyncio.sleep(self.interval)
                if not self._eligible() or rotation is not self.rotation:
                    return
                choices = suggestions(self.ui, "search")
                if len(choices) < 2:
                    self._display(choices[0] if choices else "")
                    return
                current = choices.index(self.visible_choice) if self.visible_choice in choices else -1
                next_choice = choices[(current + 1) % len(choices)]
                old, incoming = self.cards[self.index], self.cards[1 - self.index]
                self.preparing_slide = True
                incoming.animate_offset = None
                incoming.offset = ft.Offset(0, 1)
                incoming.content.value = next_choice
                if not self._update(self.viewport):
                    return
                # Send the off-screen starting position before enabling Flutter's
                # implicit slide. Only this single-line viewport receives patches.
                await asyncio.sleep(0.029)
                if not self._eligible() or rotation is not self.rotation:
                    return
                motion = ft.Animation(self.transition_ms, ft.AnimationCurve.EASE_IN_OUT_CUBIC)
                old.animate_offset = incoming.animate_offset = motion
                old.offset, incoming.offset = ft.Offset(0, -1), ft.Offset(0, 0)
                self.transition = next_choice, time.monotonic() + self.transition_ms / 2000
                self.preparing_slide = False
                if not self._update(self.viewport):
                    return
                await asyncio.sleep(self.transition_ms / 1000)
                if rotation is not self.rotation:
                    return
                self.visible_choice = next_choice
                remember_suggestions(self.ui, "search", (next_choice,))
                self.transition = None
                self.index = 1 - self.index
        finally:
            if rotation is self.rotation:
                self.task = None
                self.transition = None
                self.rotation = None
                self.preparing_slide = False
