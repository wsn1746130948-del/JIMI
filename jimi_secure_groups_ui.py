"""Android vault entry. This bridge carries no group names, records or keys."""
import hashlib
import re
import secrets
import time
from urllib.parse import urlsplit

import flet as ft

from jimi_server_connection import DIRECT_SERVER_URL, LEGACY_SERVER_URL


def vault_endpoint(server):
    base = server.rstrip("/")
    url = urlsplit(DIRECT_SERVER_URL if base == LEGACY_SERVER_URL else base)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("加密群需要可信的 HTTPS 服务端地址")
    return url.geturl()


class SecureGroups:
    def __init__(self, ui):
        self.ui = ui
        self.attempt = None
        self.erasing = False
        self.next_sweep = 0
        self.sweeping = False
        self.residue_session = None
        self.next_residue = 0
        self.last_residue = None

    def can_prompt(self):
        ui = self.ui
        dialogs = getattr(getattr(ui.page, "_dialogs", None), "controls", ())
        return (not self.attempt and not ui._stopped and not ui._full_account_ban
                and not ui._policy_gate_visible and not ui._policy_pending()
                and ui._startup_access_ready and not any(d.open for d in dialogs))

    def owner(self):
        # 这里确定本机密钥归属。普通升级不应改变归属，改动 _cache_scope 或 uid 来源时
        # 必须检查历史别名的迁移路径，避免把同一账号的旧归档误当成无法恢复的残留。
        return hashlib.sha256((self.ui._cache_scope() + ":" + str(self.ui.session.get("uid") or "")).encode()).hexdigest()

    def legacy_owner_options(self, scope):
        # Before the first profile sync, older clients recorded the same login
        # with an empty UID. Native code accepts this alias only for its original scope.
        if self.ui.session.get("uid") and isinstance(scope, str) and re.fullmatch("[0-9a-f]{64}", scope):
            return {"legacy_owner": hashlib.sha256((self.ui._cache_scope() + ":").encode()).hexdigest()}
        return {}

    def schedule_residue(self):
        ui = self.ui
        if (not self.visible or not ui.session.get("uid") or self.erasing or not self.can_prompt()
                or (self.residue_session is ui.session and time.monotonic() < self.next_residue)):
            return
        if self.residue_session is not ui.session:
            self.last_residue = None
        self.residue_session = ui.session
        self.next_residue = time.monotonic() + 120
        ui.page.run_task(self.check_residue, ui.session)

    async def check_residue(self, session, *, leaving=False):
        ui = self.ui
        owner = self.owner()
        scope = ui.store.settings.get("secure_group_scope")
        options = self.legacy_owner_options(scope)
        if options:
            options["login_scope"] = scope

        def current():
            return (ui.session is session and (leaving or not ui._stopped) and bool(ui.phone)
                    and owner == self.owner() and self.erasing == leaving
                    and ui.store.settings.get("secure_group_scope") == scope)

        def finish():
            if leaving and current():
                self.erasing = False
                ui._finish_logout()

        try:
            native = ui._app_icon_service()
            state = await native.secure_groups("residue-scan", owner, **options)
        except Exception:
            finish()
            return
        if (not current() or not state.get("available") or not state.get("bytes")
                or (not leaving and (not self.can_prompt() or state.get("ticket") == self.last_residue))):
            finish()
            return
        busy = False

        def show(snapshot):
            size, ticket = snapshot["bytes"], snapshot["ticket"]
            self.last_residue = ticket
            decided = False

            def dismissed(_):
                if not decided:
                    finish()

            def later(_):
                nonlocal decided
                if not busy and current():
                    decided = True
                    ui.close_dialog()
                    finish()

            async def clear(_):
                nonlocal busy, decided
                if busy or not current():
                    return
                busy = True
                try:
                    result = await native.secure_groups("residue-clean", owner, ticket=ticket, **options)
                    if not current():
                        return
                    decided = True
                    ui.close_dialog()
                    if result.get("available") and result.get("changed") and result.get("bytes"):
                        show(result)
                        return
                    if not result.get("available") or result.get("bytes"):
                        ui.show_snack("部分本机密文未能清理，下次登录可重试", True)
                    else:
                        ui.show_snack(f"已清理 {result.get('removed', 0):,} 字节")
                    finish()
                except Exception:
                    if current():
                        decided = True
                        ui.close_dialog()
                        ui.show_snack("本机存储暂时不可用，下次登录可重试", True)
                        finish()
                finally:
                    busy = False

            if size >= 1024 ** 2:
                display = f"{size / 1024 ** 2:.2f} MiB（{size:,} 字节）"
            elif size >= 1024:
                display = f"{size / 1024:.1f} KiB（{size:,} 字节）"
            else:
                display = f"{size:,} 字节"
            ui.show_dialog("清理本机加密群残留", ft.Text(
                f"当前账号有 {display} 的本机加密群文件已失去解密密钥。仅清理这些无法读取的文件。"),
                [ft.TextButton("稍后", on_click=later), ft.TextButton("清理", on_click=clear)], on_dismiss=dismissed)

        show(state)

    async def sweep(self):
        ui = self.ui
        scope = ui.store.settings.get("secure_group_scope")
        if (not scope or not self.visible or self.erasing or self.sweeping or
                time.monotonic() < self.next_sweep):
            return
        self.sweeping = True
        try:
            await ui._app_icon_service().secure_groups("sweep", scope, endpoint=vault_endpoint(ui.api.base_url))
        except (ValueError, AttributeError):
            pass
        finally:
            self.next_sweep = time.monotonic() + 15
            self.sweeping = False

    @property
    def visible(self):
        return self.ui.page.platform == ft.PagePlatform.ANDROID and bool(self.ui.phone)

    def open(self, _=None):
        # Python 负责入口、账号检查和原生交接。attempt 绑定本次弹窗，session 绑定登录，
        # 两者任一改变都需要丢弃旧结果。原生群列表与普通群详情不共享消息视图。
        ui = self.ui
        if self.attempt is not None or not self.visible or not ui.feature_enabled("groups") or self.erasing:
            return
        if ui.store.settings.get("secure_group_erasing") is True:
            ui.logout()
            return
        session = ui.session
        attempt = self.attempt = object()
        field = ui.input_field("账号密码", password=True)
        busy = False
        previous_key = ""

        def current():
            return (attempt is self.attempt and ui.session is session and not self.erasing
                    and not ui._stopped and not ui._full_account_ban and ui.feature_enabled("groups"))

        def cancel(_=None):
            if self.attempt is attempt:
                self.attempt = None
                if busy:
                    ui.page.run_task(ui._app_icon_service().secure_groups, "cancel")
            field.value = ""

        def close(_):
            cancel()
            if dialog.open:
                dialog.open = False
                dialog.update()

        async def enter(_):
            nonlocal busy, previous_key
            if busy or not current() or not field.value:
                return
            busy = True
            try:
                password, field.value = field.value, ""
                field.update()
                native = ui._app_icon_service()
                if not (await native.secure_groups("supported")).get("available"):
                    raise ValueError("请更新安卓客户端以使用加密群")
                if not current():
                    return
                endpoint = vault_endpoint(ui.api.base_url)
                # Random per continuous login. A later login cannot address the
                # previous archive even when the same phone number is reused.
                if "secure_group_scope" not in ui.store.settings:
                    scope = hashlib.sha256((ui._cache_scope() + secrets.token_hex(32)).encode()).hexdigest()
                    ui.store.settings["secure_group_scope"] = scope
                    try:
                        ui.store.save_settings()  # persist before creating any native key
                    except OSError:
                        ui.store.settings.pop("secure_group_scope", None)
                        raise
                else:
                    scope = ui.store.settings["secure_group_scope"]
                    if not isinstance(scope, str) or not re.fullmatch("[0-9a-f]{64}", scope):
                        raise ValueError("本机加密群登录信息暂时无法读取，请保留应用数据后重试")
                owner = self.owner()
                palette = ui.palette
                appearance = {name: getattr(palette, name) for name in (
                    "bg", "card", "input", "text", "subtext", "border",
                    "accent", "on_accent", "pressed", "active", "dark",
                )}
                result = await native.secure_groups("open", scope, account=owner,
                    phone=ui.phone, endpoint=endpoint, password=password, previous_key=previous_key,
                    appearance=appearance, **self.legacy_owner_options(scope))
                del password
                # The protected Activity may have already paused the Flet host.
                # Retire only this dialog so it cannot reappear after locking.
                if result.get("available") and self.attempt is attempt and ui.session is session:
                    busy = False
                    close(None)
                    return
                if not current():
                    return
                if result.get("reason") == "already_bound" and result.get("previous_key"):
                    previous_key = result["previous_key"]
                    field.label = "重新输入密码以停用旧设备"
                    confirm.content = "停用旧设备并绑定本机"
                    warning.value = "旧设备将失去访问权。本机需重新加入群聊，无法恢复旧消息。"
                    ui.page.update()
                    return
                if not result.get("available"):
                    raise ValueError({"already_bound": "此账号已绑定其他加密群设备",
                                      "device_key_unavailable": "暂时无法读取本机原有的加密群设备密钥，请解锁手机后重试",
                                      "hardware_required": "本机缺少受硬件保护的加密密钥",
                                      "account_denied": "账号或设备验证未通过",
                                      "rate_limit": "验证次数过多，请稍后重试"}.get(
                                      result.get("reason"), "加密群安全连接失败，请检查 HTTPS 服务端与网络"))
            except OSError:
                if current():
                    ui.show_snack("无法安全连接加密群验证服务", True)
            except (ValueError, AttributeError) as exc:
                if current():
                    ui.show_snack(str(exc) if isinstance(exc, ValueError) else "请更新安卓客户端", True)
            finally:
                busy = False

        confirm = ft.TextButton("验证", on_click=enter)
        warning = ft.Text("")
        dialog = ui.show_dialog("进入加密群", ft.Column([field, warning], tight=True),
                                [ft.TextButton("取消", on_click=close), confirm], on_dismiss=cancel)

    def begin_logout(self):
        """Return True if teardown must wait for acknowledged key destruction."""
        # 返回 True 时外层要暂缓完成退登，让原生层先确认清除。删除标记还负责
        # 进程中途被杀后的续做，不能在刚发出清除命令时就提前复位。
        self.attempt = None
        ui = self.ui
        scope = ui.store.settings.get("secure_group_scope")
        if not scope:
            return False
        if not self.erasing:
            if ui.store.settings.get("secure_group_erasing") is not True:
                ui.store.settings["secure_group_erasing"] = True
                try:
                    ui.store.save_settings()
                except OSError:
                    ui.store.settings.pop("secure_group_erasing", None)
                    ui.show_snack("暂时无法保存退出状态，请稍后重试。加密群密钥仍保留在本机。", True)
                    return True
            self.erasing = True
            ui.page.run_task(self._erase, scope)
        return True

    async def _erase(self, scope):
        ui = self.ui
        try:
            if not (await ui._app_icon_service().secure_groups("erase", scope)).get("available"):
                raise OSError()
        except Exception:
            self.erasing = False
            ui.show_snack("加密群本机密钥清除未完成，请重新点击退出登录", True)
            return
        await self.check_residue(ui.session, leaving=True)
