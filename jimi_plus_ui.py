# Plus 权益展示、订阅报价与收款码页面。
# 权益来源于宿主同步后的状态；收款码只在当前页面内存中保存，用户显式操作才保存到所选位置。
# 接手导航：会员授予/期限在服务端，次数与同步在 jimi_ai.py/宿主；此模块只消费权益快照。
# 判定会员看 is_plus 而非剩余次数，异步报价/收款码回填还需通过页面和 membership_epoch 检查。

"""Plus entry and subscription UI; payment images live only in the open view."""

from __future__ import annotations

from decimal import Decimal
import re
from typing import Any

import flet as ft


def badge(ui: Any, *, membership: bool = False, font_size: int = 13) -> ft.Container:
    return ft.Container(
        content=ft.Text("Plus", color="#202124",
                        style=ft.TextStyle(size=font_size, weight=ft.FontWeight.W_700)),
        bgcolor="#D9DADF", border_radius=8, padding=ft.Padding(8, 3, 8, 3),
        visible=bool(ui._plus_quota_state().get("is_plus")) if membership else True,
    )


def name_row(ui: Any, label: ft.Text) -> ft.Row:
    ui._mine_profile_name = label
    ui._mine_plus_badge = badge(ui, membership=True)
    label.expand = True
    label.expand_loose = True
    label.max_lines = 1
    label.overflow = ft.TextOverflow.ELLIPSIS
    return ft.Row(tight=True, spacing=7, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                  controls=[label, ui._mine_plus_badge])


def menu_card(ui: Any) -> ft.Control:
    return ui.card(
        ft.Container(alignment=ft.Alignment.CENTER, content=ft.Row(tight=True, spacing=8,
               alignment=ft.MainAxisAlignment.CENTER,
               vertical_alignment=ft.CrossAxisAlignment.CENTER, controls=[
                   ft.Text("JIMI", color=ui.palette.text,
                           style=ft.TextStyle(size=20, weight=ft.FontWeight.W_700)),
                   badge(ui),
               ])), padding=16, radius=20, height=76, backdrop_grouped=True,
        on_click=lambda _: ui.open_plus_page(),
    )


def refresh_membership(ui: Any, *, state: dict[str, Any] | None = None) -> bool:
    # 更新现有徽章和订阅页引用；只刷新当前账号持有的页面，避免重新挂载导致输入丢失。
    if getattr(ui, "_stopped", False):
        return False
    visible = bool((state if state is not None else ui._plus_quota_state()).get("is_plus"))
    display_state = (ui._cache_scope(), visible)
    changed = getattr(ui, "_plus_membership_display_state", None) != display_state
    ui._plus_membership_display_state = display_state
    marker = getattr(ui, "_mine_plus_badge", None)
    if marker is not None and marker.visible != visible:
        marker.visible = visible
        _paint(marker)
    subscription = getattr(ui, "_plus_subscription_page", None)
    if subscription is not None and subscription.current():
        subscription.set_membership(visible)
    return changed


def _paint(control: ft.Control) -> None:
    try:
        control.update()
    except (AssertionError, RuntimeError):
        pass  # Mount/unmount races do not change payment or membership state.


class _MemoryPage(ft.Container):
    def __init__(self, owner: "_SubscriptionPage", content: ft.Control) -> None:
        super().__init__(content=content, expand=True, bgcolor=owner.ui.palette.bg)
        self._owner = owner

    def will_unmount(self) -> None:
        self._owner.release()
        super().will_unmount()


class _SubscriptionPage:
    def __init__(self, ui: Any) -> None:
        self.ui = ui
        self.scope = ui._cache_scope()
        self.server = ui.api.base_url
        self.phone = ui.phone
        self.entry: dict[str, Any] | None = None
        self.active = True
        self.offer_busy = False
        self.payment_busy = False
        self.saving = False
        self.payment_available = False
        self.is_plus = bool(ui._plus_quota_state().get("is_plus"))
        self.membership_epoch = 0
        self.offer_pending = False
        self.qr_bytes: bytes | None = None
        self.qr_extension = ""
        self.qr_image: ft.Image | None = None
        self.price = ft.Text("加载中…", color=ui.palette.text,
                             style=ft.TextStyle(size=26, weight=ft.FontWeight.W_700))
        self.status = ft.Text("", size=13, color=ui.palette.subtext,
                              text_align=ft.TextAlign.CENTER, visible=False)
        self.spinner = ft.ProgressRing(width=24, height=24, stroke_width=2.5,
                                      color=ui.palette.accent)
        self.retry = ft.TextButton("重试", on_click=self.load_offer, visible=False)
        self.subscribe_button = ui.primary_button("订阅", self.subscribe, height=48, expand=True)
        self.subscribe_button.disabled = True
        self.subscribe_button.visible = not self.is_plus
        self.subscribe_row = ft.Row(controls=[self.subscribe_button], visible=not self.is_plus)
        self.member_message = ft.Text("您已经是Plus会员了", color=ui.palette.text,
            text_align=ft.TextAlign.CENTER,
            style=ft.TextStyle(size=18, weight=ft.FontWeight.W_600), visible=self.is_plus)
        self.price.visible = not self.is_plus
        self.spinner.visible = not self.is_plus
        self.payment = ft.Container(visible=False)
        card = ui.card(ft.Column(tight=True, spacing=20,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[
                ft.Text("Plus", color=ui.palette.text,
                        style=ft.TextStyle(size=48, weight=ft.FontWeight.W_800)),
                self.member_message, self.price, self.spinner, self.status, self.retry,
                self.subscribe_row, self.payment,
            ]), padding=24, radius=28)
        self.view = _MemoryPage(self, ft.Column(expand=True, spacing=0, controls=[
            ui.page_header("JIMI Plus", back=self.leave),
            ft.ListView(expand=True, padding=16, controls=[card]),
        ]))

    def current(self) -> bool:
        # 页面栈、账号 scope、协议与封禁共同决定是否可接收异步结果。
        ui = self.ui
        return bool(self.active and not ui._stopped and not ui._secondary_closing
                    and not ui._full_account_ban and not ui._policy_pending()
                    and self.scope == ui._cache_scope() and self.server == ui.api.base_url
                    and self.phone == ui.phone and ui._secondary_stack
                    and ui._secondary_stack[-1] is self.entry and not self.entry.get("closing")
                    and getattr(ui, "_plus_subscription_page", None) is self)

    def leave(self, _: Any = None) -> None:
        if self.current():
            self.active = False
            # Keep the outgoing image intact until the existing return animation
            # unmounts it; no late request or stale download can reuse it.
            self.ui.go_back()

    def release(self) -> None:
        # 离开订阅页立即释放收款码字节和控件引用，避免把支付图片当普通聊天媒体缓存。
        self.active = False
        self.qr_bytes = None
        self.qr_extension = ""
        if self.qr_image is not None:
            self.qr_image.src = b""
        self.qr_image = None
        self.payment.content = None
        if getattr(self.ui, "_plus_subscription_page", None) is self:
            self.ui._plus_subscription_page = None

    def refresh(self) -> None:
        if self.current():
            _paint(self.view)

    def set_membership(self, is_plus: bool) -> None:
        # “会员 → 非会员 → 会员”最终布尔值相同，期间发出的价格或收款码请求
        # 却属于不同购买流程。membership_epoch 用来阻止迟到的结果恢复旧购买按钮。
        # Use entitlement, not remaining quota. Invalidate pending purchase replies
        # when membership changes, including a grant followed by expiry/revocation.
        if self.is_plus == is_plus:
            return
        self.is_plus = is_plus
        self.membership_epoch += 1
        self.offer_pending = not is_plus
        self.member_message.visible = is_plus
        self.price.visible = not is_plus
        self.subscribe_row.visible = not is_plus
        self.subscribe_button.visible = not is_plus
        self.subscribe_button.disabled = True
        self.spinner.visible = False
        self.status.visible = False
        self.retry.visible = False
        self.payment_available = False
        self.qr_bytes = None
        self.qr_extension = ""
        if self.qr_image is not None:
            self.qr_image.src = b""
        self.qr_image = None
        self.payment.content = None
        self.payment.visible = False
        if not is_plus:
            self.price.value = "加载中…"
        self.refresh()
        self.schedule_pending_offer()

    def schedule_pending_offer(self) -> None:
        if (self.offer_pending and self.current() and not self.is_plus
                and not self.offer_busy and not self.payment_busy):
            self.offer_pending = False
            self.ui.page.run_task(self.load_offer)

    def purchasing(self, epoch: int | None = None) -> bool:
        if not self.current():
            return False
        self.set_membership(bool(self.ui._plus_quota_state().get("is_plus")))
        return not self.is_plus and (epoch is None or epoch == self.membership_epoch)

    async def load_offer(self, _: Any = None) -> None:
        # 解析服务器报价并验证金额格式；失败时显示不可用状态，不猜测价格。
        if not self.purchasing() or self.offer_busy or self.payment_busy:
            return
        epoch = self.membership_epoch
        self.offer_pending = False
        self.offer_busy = True
        self.payment_available = False
        self.subscribe_button.disabled = True
        self.spinner.visible = True
        self.retry.visible = False
        self.status.visible = False
        self.price.value = "加载中…"
        self.refresh()
        try:
            result = await self.ui.call_api(self.ui.api.plus_offer)
            if not self.purchasing(epoch):
                return
            offer = result.get("offer") if isinstance(result, dict) else None
            raw_price = offer.get("price") if isinstance(offer, dict) else None
            if raw_price is None:
                self.price.value = "暂未设置价格"
                self.status.value = "暂未开放订阅"
                self.status.visible = True
                self.retry.visible = True
            elif not isinstance(raw_price, str) or not re.fullmatch(r"\d{1,6}(?:\.\d{1,2})?", raw_price):
                raise ValueError("Invalid offer")
            else:
                self.price.value = f"¥{Decimal(raw_price):.2f}"
                self.payment_available = offer.get("payment_available") is True
                self.subscribe_button.disabled = not self.payment_available
                if not self.payment_available:
                    self.status.value = "暂未提供收款码"
                    self.status.visible = True
                    self.retry.visible = True
        except Exception:
            if self.purchasing(epoch):
                self.price.value = "价格暂不可用"
                self.status.value = "暂时无法获取订阅信息，请重试"
                self.status.visible = True
                self.retry.visible = True
        finally:
            self.offer_busy = False
            if self.current():
                self.spinner.visible = False
                self.refresh()
                self.schedule_pending_offer()

    async def subscribe(self, _: Any = None) -> None:
        # 只有显式订阅动作才下载收款码；回填前核对页面仍有效，不落入应用缓存。
        if not self.purchasing() or not self.payment_available or self.offer_busy or self.payment_busy or self.saving:
            return
        epoch = self.membership_epoch
        self.payment_busy = True
        self.subscribe_button.disabled = True
        self.spinner.visible = True
        self.status.visible = False
        self.qr_bytes = None
        self.qr_extension = ""
        if self.qr_image is not None:
            self.qr_image.src = b""
        self.qr_image = None
        self.payment.content = None
        self.payment.visible = False
        self.refresh()
        try:
            result = await self.ui.call_api(self.ui.api.plus_payment_code)
            if not self.purchasing(epoch):
                return
            content = result.get("content") if isinstance(result, dict) else None
            extension = result.get("extension") if isinstance(result, dict) else None
            if not isinstance(content, bytes) or not content or extension not in {"png", "jpg", "webp"}:
                raise ValueError("Invalid payment image")
            self.qr_bytes, self.qr_extension = content, extension
            self.qr_image = ft.Image(src=content, fit=ft.BoxFit.CONTAIN,
                width=min(264, max(120, (self.ui.page.width or 390) - 104)),
                aspect_ratio=1, semantics_label="Plus收款码")
            self.payment.content = ft.Column(tight=True, spacing=16,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER, controls=[
                    self.qr_image, ft.Row(controls=[self.ui.primary_button(
                        "下载", self.download, height=46, expand=True)]),
                ])
            self.payment.visible = True
        except Exception:
            if self.purchasing(epoch):
                self.status.value = "收款码加载失败，请再次点击订阅重试"
                self.status.visible = True
        finally:
            self.payment_busy = False
            if self.current():
                self.subscribe_button.disabled = self.is_plus or not self.payment_available
                self.spinner.visible = False
                self.refresh()
                self.schedule_pending_offer()

    async def download(self, _: Any = None) -> None:
        # 用户主动保存才启动系统文件选择器；使用内存中的图片，保留取消操作的正常路径。
        if not self.purchasing() or self.saving or self.payment_busy or self.qr_bytes is None:
            return
        epoch = self.membership_epoch
        self.saving = True
        try:
            saved = await ft.FilePicker().save_file(
                dialog_title="保存Plus收款码", file_name=f"JIMI_Plus.{self.qr_extension}",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=[self.qr_extension], src_bytes=self.qr_bytes)
            if saved and self.purchasing(epoch):
                self.ui.show_snack("请打开支付宝扫码付款", neutral=True)
        except Exception:
            if self.purchasing(epoch):
                self.ui.show_snack("收款码保存失败，请重试", True)
        finally:
            self.saving = False


def open_page(ui: Any) -> None:
    if (ui._stopped or ui._secondary_closing or ui._full_account_ban
            or ui._policy_pending() or not ui.phone):
        return
    previous = getattr(ui, "_plus_subscription_page", None)
    if previous is not None and previous.current():
        return
    state = _SubscriptionPage(ui)
    ui._plus_subscription_page = state
    ui.show_secondary(state.view, kind="plus")
    if ui._secondary_stack and ui._secondary_stack[-1].get("kind") == "plus":
        state.entry = ui._secondary_stack[-1]
        if not state.is_plus:
            ui.page.run_task(state.load_offer)
    else:
        state.release()


__all__ = ["badge", "name_row", "menu_card", "open_page", "refresh_membership"]
