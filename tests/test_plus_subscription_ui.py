# 测试阅读说明：本文件覆盖“订阅页与收款码下载提示”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Isolated subscription presentation; no real API, QR, file picker, or payment."""

import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

import flet as ft
import jimi_plus_ui as plus
import test_liquid_contacts as fixtures
from test_ui_versions import labels, walk


class PlusSubscriptionUITests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def configured(self, theme="legacy"):
        ui = self.make_ui(theme)
        ui._plus_quota_state = Mock(return_value={"is_plus": False})
        ui.api.plus_offer = Mock(name="plus_offer")
        ui.api.plus_payment_code = Mock(name="plus_payment_code")
        ui.call_api = AsyncMock(return_value={"offer": {"price": "12.50", "payment_available": True}})
        return ui

    def opened(self, ui):
        plus.open_page(ui)
        return ui._plus_subscription_page

    def ready(self, ui):
        state = self.opened(ui)
        asyncio.run(state.load_offer())
        return state

    @staticmethod
    def invalidate(ui, state, reason):
        if reason == "account":
            ui.session["phone"] = "13911111111"
        elif reason == "server":
            ui.api.base_url = "http://changed.invalid"
        elif reason == "closing":
            ui._secondary_closing = True
        elif reason == "popped":
            ui._secondary_stack.pop()
        elif reason == "ban":
            ui._full_account_ban = True
        elif reason == "policy":
            ui._policy_pending = Mock(return_value=True)
        elif reason == "stopped":
            ui._stopped = True
        elif reason == "unmounted":
            state.view.will_unmount()

    def test_four_themes_keep_gray_badge_and_refresh_only_membership_visibility(self):
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui = self.configured(theme)
                title = ft.Text("用户昵称")
                row = plus.name_row(ui, title)
                marker = ui._mine_plus_badge
                self.assertIs(ui._mine_profile_name, title)
                self.assertTrue(title.expand)
                self.assertTrue(title.expand_loose)
                self.assertEqual(title.max_lines, 1)
                self.assertEqual(title.overflow, ft.TextOverflow.ELLIPSIS)
                self.assertEqual(row.controls, [title, marker])
                self.assertEqual(marker.bgcolor, "#D9DADF")
                self.assertEqual(marker.content.color, "#202124")
                self.assertEqual(marker.border_radius, 8)
                self.assertFalse(marker.visible)
                with patch.object(marker, "update") as update, \
                        patch.object(ui, "show_primary") as rebuild:
                    plus.refresh_membership(ui)
                    update.assert_not_called()
                    ui._plus_quota_state.return_value = {"is_plus": True}
                    plus.refresh_membership(ui)
                    plus.refresh_membership(ui)
                    self.assertTrue(marker.visible)
                    self.assertEqual(update.call_count, 1)
                    ui._plus_quota_state.return_value = {"is_plus": False}
                    plus.refresh_membership(ui)
                    self.assertFalse(marker.visible)
                    rebuild.assert_not_called()
                ui.call_api.assert_not_awaited()

    def test_menu_is_centered_brand_only_with_existing_card_press_handler(self):
        ui = self.configured()
        with patch.object(ui, "card", wraps=ui.card) as card, \
                patch.object(ui, "open_plus_page", create=True) as open_page:
            control = plus.menu_card(ui)
            card.call_args.kwargs["on_click"](None)
        self.assertEqual(labels(control), ["JIMI", "Plus"])
        self.assertFalse(any(isinstance(child, ft.Icon) for child in walk(control)))
        self.assertEqual(card.call_args.args[0].alignment, ft.Alignment.CENTER)
        self.assertEqual(card.call_args.kwargs["height"], 76)
        open_page.assert_called_once_with()
        self.assertTrue(next(child for child in walk(control)
                             if isinstance(child, ft.Text) and child.value == "Plus").visible)
        self.assertEqual(next(child for child in walk(control)
                              if isinstance(child, ft.Text) and child.value == "Plus").style.size, 13)

    def test_opening_all_themes_uses_one_secondary_and_fetches_offer_without_a_payment_image(self):
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui = self.configured(theme)
                state = self.opened(ui)
                plus.open_page(ui)
                self.assertEqual(sum(entry.get("kind") == "plus" for entry in ui._secondary_stack), 1)
                self.assertEqual(sum(task[0] == state.load_offer for task in ui.page.scheduled), 1)
                self.assertTrue(state.subscribe_button.disabled)
                self.assertIsNone(state.qr_bytes)
                asyncio.run(state.load_offer())
                ui.call_api.assert_awaited_once_with(ui.api.plus_offer)
                self.assertEqual(state.price.value, "¥12.50")
                self.assertFalse(state.subscribe_button.disabled)
                self.assertFalse(state.payment.visible)
                self.assertTrue(state.subscribe_button.expand)
                self.assertTrue(any(isinstance(child, ft.Row) and child.controls == [state.subscribe_button]
                                    for child in walk(state.view)))
                big_title = next(child for child in walk(state.view)
                                 if isinstance(child, ft.Text) and child.value == "Plus")
                self.assertEqual(big_title.style.size, 48)
                self.assertEqual(big_title.style.weight, ft.FontWeight.W_800)

    def test_active_members_see_confirmation_immediately_even_with_no_quota_or_network(self):
        for theme in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(theme=theme):
                ui = self.configured(theme)
                ui._plus_quota_state.return_value = {"is_plus": True, "remaining": 0, "total": 300}
                state = self.opened(ui)
                self.assertEqual(state.member_message.value, "你已经是 PLUS 会员")
                self.assertTrue(state.member_message.visible)
                self.assertFalse(state.price.visible)
                self.assertFalse(state.subscribe_row.visible)
                self.assertFalse(state.subscribe_button.visible)
                self.assertFalse(state.spinner.visible)
                self.assertFalse(state.payment.visible)
                self.assertFalse(any(task[0] == state.load_offer for task in ui.page.scheduled))
                with patch("jimi_plus_ui.ft.FilePicker.save_file", new=AsyncMock()) as save:
                    asyncio.run(state.load_offer())
                    asyncio.run(state.subscribe())
                    asyncio.run(state.download())
                    save.assert_not_awaited()
                ui.call_api.assert_not_awaited()

    def test_granted_membership_clears_open_payment_and_expiry_restores_subscription(self):
        ui = self.configured()
        state = self.ready(ui)
        ui.call_api.return_value = {"content": b"memory-qr", "extension": "png"}
        asyncio.run(state.subscribe())
        previous_image = state.qr_image
        original_view = state.view
        ui._plus_quota_state.return_value = {"is_plus": True}
        plus.refresh_membership(ui)
        self.assertIs(state.view, original_view)
        self.assertTrue(state.member_message.visible)
        self.assertFalse(state.payment.visible)
        self.assertEqual(previous_image.src, b"")
        self.assertIsNone(state.qr_bytes)
        self.assertIsNone(state.qr_image)
        self.assertIsNone(state.payment.content)
        with patch("jimi_plus_ui.ft.FilePicker.save_file", new=AsyncMock()) as save:
            asyncio.run(state.download())
            save.assert_not_awaited()
        scheduled_before = sum(task[0] == state.load_offer for task in ui.page.scheduled)
        ui._plus_quota_state.return_value = {"is_plus": False, "expires_at": 1}
        plus.refresh_membership(ui)
        self.assertFalse(state.member_message.visible)
        self.assertTrue(state.price.visible)
        self.assertTrue(state.subscribe_row.visible)
        self.assertTrue(state.subscribe_button.visible)
        self.assertTrue(state.subscribe_button.disabled)
        self.assertEqual(sum(task[0] == state.load_offer for task in ui.page.scheduled), scheduled_before + 1)
        ui.call_api.return_value = {"offer": {"price": "6", "payment_available": True}}
        asyncio.run(state.load_offer())
        self.assertEqual(state.price.value, "¥6.00")
        self.assertFalse(state.subscribe_button.disabled)

    def test_late_purchase_results_cannot_restore_price_or_qr_after_member_grant(self):
        for operation in ("offer", "payment"):
            for expire_again in (False, True):
                with self.subTest(operation=operation, expire_again=expire_again):
                    ui = self.configured()
                    state = self.ready(ui) if operation == "payment" else self.opened(ui)

                    async def scenario():
                        entered, release = asyncio.Event(), asyncio.Event()

                        async def response(*_):
                            entered.set()
                            await release.wait()
                            return ({"content": b"late-qr", "extension": "png"} if operation == "payment"
                                    else {"offer": {"price": "99.99", "payment_available": True}})

                        ui.call_api.side_effect = response
                        worker = asyncio.create_task(state.subscribe() if operation == "payment" else state.load_offer())
                        await entered.wait()
                        ui._plus_quota_state.return_value = {"is_plus": True}
                        plus.refresh_membership(ui)
                        if expire_again:
                            ui._plus_quota_state.return_value = {"is_plus": False}
                            plus.refresh_membership(ui)
                        release.set()
                        await worker

                    asyncio.run(scenario())
                    self.assertEqual(state.member_message.visible, not expire_again)
                    self.assertIsNone(state.qr_bytes)
                    self.assertFalse(state.payment.visible)
                    self.assertTrue(state.subscribe_button.disabled)
                    self.assertNotEqual(state.price.value, "¥99.99")

    def test_missing_price_and_failed_offer_are_explicit_and_retryable_without_invented_price(self):
        for first in ({"offer": {"price": None, "payment_available": False}},
                      RuntimeError("private-request-detail")):
            with self.subTest(first=first):
                ui = self.configured()
                ui.call_api.side_effect = [first, {"offer": {"price": "9", "payment_available": True}}]
                state = self.ready(ui)
                self.assertTrue(state.subscribe_button.disabled)
                self.assertTrue(state.retry.visible)
                self.assertNotIn("¥", state.price.value)
                self.assertNotIn("private-request-detail", " ".join(labels(state.view)))
                asyncio.run(state.load_offer())
                self.assertEqual(state.price.value, "¥9.00")
                self.assertFalse(state.subscribe_button.disabled)
                self.assertFalse(state.retry.visible)

    def test_subscribe_reloads_each_time_and_never_persists_or_automatically_grants_membership(self):
        ui = self.configured()
        state = self.ready(ui)
        before = {str(path.relative_to(ui.store.root)): path.read_bytes()
                  for path in ui.store.root.rglob("*") if path.is_file()}
        ui.call_api.side_effect = [{"content": b"first-fake-qr", "extension": "png"},
                                   {"content": b"second-fake-qr", "extension": "webp"}]
        with patch("jimi_plus_ui.ft.FilePicker.save_file", new=AsyncMock()) as save:
            asyncio.run(state.subscribe())
            old_image = state.qr_image
            self.assertIsInstance(old_image.src, bytes)
            self.assertEqual(old_image.src, b"first-fake-qr")
            self.assertIn("下载", labels(state.payment))
            self.assertTrue(any(isinstance(child, ft.Row) and len(child.controls) == 1
                                and child.controls[0].expand and "下载" in labels(child)
                                for child in walk(state.payment)))
            asyncio.run(state.subscribe())
            self.assertEqual(old_image.src, b"")
            self.assertEqual(state.qr_image.src, b"second-fake-qr")
            save.assert_not_awaited()
        self.assertEqual([call.args for call in ui.call_api.await_args_list],
                         [(ui.api.plus_offer,), (ui.api.plus_payment_code,), (ui.api.plus_payment_code,)])
        after = {str(path.relative_to(ui.store.root)): path.read_bytes()
                 for path in ui.store.root.rglob("*") if path.is_file()}
        self.assertEqual(after, before)
        self.assertFalse(ui._plus_quota_state()["is_plus"])
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_repeated_subscribe_taps_share_the_inflight_request_and_failures_can_retry(self):
        ui = self.configured()
        state = self.ready(ui)

        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()

            async def response(*_):
                entered.set()
                await release.wait()
                return {"content": b"fake-qr", "extension": "png"}

            ui.call_api.side_effect = response
            ui.call_api.reset_mock()
            worker = asyncio.create_task(state.subscribe())
            await entered.wait()
            await asyncio.gather(*(state.subscribe() for _ in range(10)))
            self.assertEqual(ui.call_api.await_count, 1)
            self.assertTrue(state.subscribe_button.disabled)
            release.set()
            await worker
            self.assertFalse(state.subscribe_button.disabled)
            ui.call_api.side_effect = RuntimeError("private-payment-detail")
            await state.subscribe()
            self.assertIsNone(state.qr_bytes)
            self.assertFalse(state.payment.visible)
            self.assertIn("收款码加载失败", state.status.value)
            self.assertNotIn("private-payment-detail", state.status.value)
            self.assertFalse(state.subscribe_button.disabled)

        asyncio.run(scenario())

    def test_inflight_offer_and_payment_results_are_discarded_after_context_changes(self):
        reasons = ("account", "server", "closing", "popped", "ban", "policy", "stopped", "unmounted")
        for operation in ("offer", "payment"):
            for reason in reasons:
                with self.subTest(operation=operation, reason=reason):
                    ui = self.configured()
                    state = self.ready(ui) if operation == "payment" else self.opened(ui)

                    async def scenario():
                        entered, release = asyncio.Event(), asyncio.Event()

                        async def response(*_):
                            entered.set()
                            await release.wait()
                            return ({"content": b"stale-qr", "extension": "png"} if operation == "payment"
                                    else {"offer": {"price": "99.99", "payment_available": True}})

                        ui.call_api.side_effect = response
                        worker = asyncio.create_task(state.subscribe() if operation == "payment" else state.load_offer())
                        await entered.wait()
                        self.invalidate(ui, state, reason)
                        release.set()
                        await worker

                    asyncio.run(scenario())
                    self.assertIsNone(state.qr_bytes)
                    self.assertFalse(state.payment.visible)
                    self.assertNotEqual(state.price.value, "¥99.99")
                    ui._stopped = False  # Let fixture cleanup shut down its executor.

    def test_return_preserves_outgoing_image_until_unmount_then_releases_all_qr_references(self):
        ui = self.configured()
        state = self.ready(ui)
        ui.call_api.return_value = {"content": b"memory-only-qr", "extension": "jpg"}
        asyncio.run(state.subscribe())
        image = state.qr_image
        state.leave()
        self.assertFalse(state.active)
        self.assertTrue(ui._secondary_closing)
        self.assertEqual(image.src, b"memory-only-qr")
        with patch("jimi_plus_ui.ft.FilePicker.save_file", new=AsyncMock()) as save:
            asyncio.run(state.download())
            save.assert_not_awaited()
        state.view.will_unmount()
        self.assertEqual(image.src, b"")
        self.assertIsNone(state.qr_bytes)
        self.assertIsNone(state.qr_image)
        self.assertIsNone(state.payment.content)
        self.assertIsNone(ui._plus_subscription_page)

    def test_explicit_download_saves_original_bytes_and_only_success_shows_gray_alipay_snackbar(self):
        for outcome in ("D:/fake-selected-folder/JIMI_Plus.png", None, RuntimeError("private-path")):
            with self.subTest(outcome=outcome):
                ui = self.configured()
                state = self.ready(ui)
                ui.call_api.return_value = {"content": b"original-qr-bytes", "extension": "png"}
                asyncio.run(state.subscribe())
                saved = AsyncMock(side_effect=outcome if isinstance(outcome, Exception) else None,
                                  return_value=None if isinstance(outcome, Exception) else outcome)
                with patch("jimi_plus_ui.ft.FilePicker.save_file", new=saved), \
                        patch.object(ui.page, "show_dialog") as show, patch.object(ui, "show_snack") as error:
                    asyncio.run(state.download())
                self.assertEqual(saved.await_args.kwargs["src_bytes"], b"original-qr-bytes")
                self.assertEqual(saved.await_args.kwargs["allowed_extensions"], ["png"])
                if isinstance(outcome, str):
                    error.assert_called_once_with("请打开支付宝扫码付款", neutral=True)
                show.assert_not_called()
                if isinstance(outcome, Exception):
                    error.assert_called_once_with("收款码保存失败，请重试", True)

    def test_download_ignores_rapid_taps_and_does_not_toast_into_a_closed_view(self):
        ui = self.configured()
        state = self.ready(ui)
        ui.call_api.return_value = {"content": b"fake-qr", "extension": "png"}
        asyncio.run(state.subscribe())

        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()

            async def save_file(**_):
                entered.set()
                await release.wait()
                return "D:/fake-selected-file.png"

            with patch("jimi_plus_ui.ft.FilePicker.save_file", new=AsyncMock(side_effect=save_file)) as save, \
                    patch.object(ui.page, "show_dialog") as show:
                worker = asyncio.create_task(state.download())
                await entered.wait()
                await asyncio.gather(*(state.download() for _ in range(5)))
                self.assertEqual(save.await_count, 1)
                state.leave()
                release.set()
                await worker
                show.assert_not_called()

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
