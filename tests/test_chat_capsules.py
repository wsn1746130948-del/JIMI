# 测试阅读说明：本文件覆盖“完整聊天页悬浮标题与输入栏”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline contracts for the floating chat chrome and retained conversation."""

import asyncio
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from flet.messaging.connection import Connection
from flet.messaging.session import Session
from flet.pubsub.pubsub_hub import PubSubHub
from flet.utils.validation import validate

import test_liquid_contacts as fixtures
from test_ui_versions import ft, walk


STYLES = ("legacy", "new", "millennium", "liquid")


def tagged(root, tag):
    return next(control for control in walk(root) if getattr(control, "data", None) == tag)


class ChatCapsuleTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def test_media_hides_time_and_voice_uses_a_compact_single_line_in_all_themes(self):
        for style in STYLES:
            for own in (False, True):
                for kind in ("text", "image", "audio", "video", "file"):
                    with self.subTest(style=style, own=own, kind=kind):
                        ui = self.make_ui(style)
                        row = ui.build_message_bubble({
                            "sender": ui.phone if own else ui.friends[0]["phone"],
                            "type": kind, "id": "compact-test", "msg": "正文", "time": "12:34:56",
                            "_local_image": "D:/offline-photo-original.jpg",
                            "attachment": {"voice": kind == "audio", "duration": 3, "name": "notes.txt"},
                        })
                        times = [node for node in walk(row)
                                 if isinstance(node, ft.Text) and node.value == "12:34:56"]
                        self.assertEqual(len(times), 1 if kind == "text" else 0)
                        if kind == "audio":
                            bubble = tagged(row, "chat-message-bubble")
                            self.assertLessEqual(bubble.width, 186)
                            strip = tagged(bubble, "voice-message-strip")
                            self.assertEqual(strip.height, 32)
                            bars = [node for node in walk(bubble) if getattr(node, "data", None) == "voice-waveform-bar"]
                            self.assertEqual(len(bars), 12)
                            self.assertTrue(all(bar.border is None and bar.height == 20 for bar in bars))

    def test_contact_tap_passes_one_shared_avatar_from_row_to_header_in_each_theme(self):
        for style in STYLES:
            for group in (False, True):
                with self.subTest(style=style, group=group):
                    ui = self.make_ui(style)
                    ui._native_scene_motion = ui._chat_avatar_flight_ready = True
                    ui._mount_scene_host()
                    item = ui.groups[0] if group else ui.friends[0]
                    row = ui.build_contact_card(item, group)
                    source, = [c for c in walk(row) if c._c == "JimiChatAvatarAnchor"]
                    self.assertFalse(source.destination)
                    row.on_click(None)
                    frame = ui._secondary_stack[-1]["surface"]
                    target, = [c for c in walk(frame) if c._c == "JimiChatAvatarAnchor"]
                    self.assertTrue(target.destination)
                    self.assertEqual(frame.flight_id, source.flight_id)
                    self.assertEqual(target.flight_id, source.flight_id)
                    self.assertIs(target.content, ui._chat_header_avatar)
        self.urlopen.assert_not_called()

    async def test_older_clients_and_non_row_entries_use_normal_chat(self):
        ui = self.make_ui("legacy")
        item = ui.friends[0]
        ui._liquid_capability_service = SimpleNamespace(motion_capabilities=AsyncMock(
            return_value={"scene_snapshot_motion": True}))
        await ui.prepare_page_motion()
        self.assertFalse(ui._chat_avatar_flight_ready)
        self.assertFalse(any(c._c == "JimiChatAvatarAnchor" for c in walk(ui.build_contact_card(item, False))))
        # A profile or programmatic open has no visible tapped row to fly from.
        ui._chat_avatar_flight_ready = True
        ui._mount_scene_host()
        ui.open_chat(item, False)
        frame = ui._secondary_stack[-1]["surface"]
        self.assertEqual(frame.flight_id, "")
        self.assertFalse(any(c._c == "JimiChatAvatarAnchor" for c in walk(frame)))

    async def test_flight_requires_both_native_support_and_its_python_control(self):
        for bundled_control in (True, False):
            with self.subTest(python_control=bundled_control):
                ui = self.make_ui("legacy")
                ui._liquid_capability_service = SimpleNamespace(motion_capabilities=AsyncMock(
                    return_value={"scene_snapshot_motion": True, "chat_avatar_flight": True}))
                with patch.object(fixtures.app.liquid_design, "supports_chat_avatar_flight",
                                  return_value=bundled_control):
                    await ui.prepare_page_motion()
                self.assertTrue(ui._native_scene_motion)
                self.assertEqual(ui._chat_avatar_flight_ready, bundled_control)

    async def test_floating_chat_is_capability_gated_and_keeps_existing_callbacks(self):
        for style in STYLES:
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui._liquid_capability_service = SimpleNamespace(
                    motion_capabilities=AsyncMock(return_value={"floating_chat": True}))
                await ui.prepare_page_motion()
                root = self.open_local_chat(ui)
                overlay = next(c for c in walk(root) if getattr(c, "_c", "") == "JimiFloatingChat")
                self.assertIs(overlay.content, ui.chat_list)
                self.assertIsNone(ui.chat_list.padding)
                self.assertIsNone(ui.chat_list.on_scroll)
                self.assertFalse(overlay.header.avoid_intrusions_bottom)
                self.assertFalse(overlay.composer.avoid_intrusions_top)
                self.assertIn(ui.chat_input, list(walk(overlay.composer)))
                self.assertEqual(sum(isinstance(c, ft.ListView) for c in walk(overlay)), 1)
                await ui.prepare_page_motion()
                ui._liquid_capability_service.motion_capabilities.return_value = {}
                await ui.prepare_page_motion()
                self.assertFalse(ui._floating_chat_ready)

    def open_local_chat(self, ui, *, group=False):
        target = ui.groups[0] if group else ui.friends[0]
        with patch.object(ui.store, "read_cache", return_value={"messages": []}):
            ui.open_chat(target, group)
        return ui._secondary_stack[-1]["body"].content

    async def test_attachment_switches_update_an_open_chat_without_erasing_its_draft(self):
        for native in (False, True):
            with self.subTest(native=native):
                ui = self.make_ui("liquid")
                ui._chat_composer.ready = native
                self.open_local_chat(ui)
                entry, input_field = ui._secondary_stack[-1], ui.chat_input
                epoch = ui.chat_epoch
                input_field.value = "还没发出的草稿"
                bridge = ui._chat_composer
                control = bridge.control
                image_button = bridge.legacy_image_button
                flags = {"chat_images": False, "chat_video": False}
                await ui._feature_flags.receive({"flags": flags})
                self.assertEqual(ui.chat_epoch, epoch)
                self.assertIs(ui._secondary_stack[-1], entry)
                self.assertIs(ui.chat_input, input_field)
                self.assertEqual(input_field.value, "还没发出的草稿")
                if native:
                    self.assertIs(bridge.control, control)
                    self.assertFalse(control.allow_images)
                    self.assertFalse(control.allow_video)
                    self.assertTrue(control.allow_audio)
                    self.assertTrue(control.allow_files)
                    self.assertTrue(control.allow_dictation)
                else:
                    self.assertFalse(image_button.visible)
                await ui._feature_flags.receive({"flags": {}})
                if native:
                    self.assertTrue(control.allow_images)
                    self.assertTrue(control.allow_video)
                else:
                    self.assertTrue(image_button.visible)

    async def test_photo_switch_applies_when_an_upload_finishes(self):
        ui = self.make_ui("legacy")
        self.open_local_chat(ui)
        chat = dict(ui.active_chat)
        scope, epoch = ui._cache_scope(), ui.chat_epoch
        path = ui.store.root / "fixture.png"
        path.write_bytes(b"fixture")
        outgoing = ui._new_outgoing("", kind="image", _local_image=str(path))
        url = "/offline-fixture/photo.png"

        async def upload(*args):
            await ui._feature_flags.receive({"flags": {"chat_images": False}})
            return {"media_url": url}

        with patch.object(ui, "call_api", new=AsyncMock(side_effect=upload)) as request, \
             patch.object(ui, "show_chat_error") as error:
            await ui._send_outgoing_image(outgoing, chat, scope, epoch)
            self.assertEqual(request.await_count, 1)
            self.assertEqual(ui.active_chat["id"], chat["id"])
            self.assertIn("图片", str(error.call_args.args[0]))
            self.assertEqual(outgoing["_send_state"], "failed")
            self.assertEqual(outgoing["media_url"], url)
            self.assertFalse(ui._sending_ids)

    async def test_disabled_sending_keeps_read_only_chat_valid_and_can_be_reenabled(self):
        # FakePage bypasses Flet validation. Validate the real SafeArea contract
        # explicitly, then exercise mounting/updating in an isolated Session.
        for style in STYLES:
            for group in (False, True):
                for native in (False, True):
                    with self.subTest(style=style, group=group, native=native):
                        ui = self.make_ui(style)
                        ui._floating_chat_ready = native
                        ui._chat_composer.ready = native
                        self.open_local_chat(ui, group=group)
                        old_composer = ui._chat_composer.control
                        ui._feature_flags.flags["send_messages"] = False
                        root = self.open_local_chat(ui, group=group)
                        connection = Connection()
                        connection.loop = asyncio.get_running_loop()
                        connection.pubsubhub = PubSubHub(connection.loop)
                        connection.send_message = Mock()
                        session = Session(connection)
                        try:
                            for control in walk(root):
                                if isinstance(control, ft.SafeArea):
                                    validate(control)
                            session.page.add(root)
                            composer = tagged(root, "chat-floating-composer")
                            self.assertTrue(composer.visible)
                            self.assertEqual(composer.height, 0)
                            self.assertIsNone(composer.content)
                            self.assertIsNone(ui.chat_input)
                            self.assertIsNone(ui._chat_composer.control)
                            if old_composer is not None:
                                self.assertFalse(old_composer.active)
                            self.assertIn(ui.chat_list, list(walk(root)))
                            self.assertIsNotNone(tagged(root, "chat-floating-header"))
                            self.assertFalse(any(isinstance(c, ft.TextField) for c in walk(root)))
                            with patch.object(ui, "call_api", new=AsyncMock()) as request:
                                await ui.send_chat_message()
                                await ui._insert_group_mention(ui.friends[0])
                                request.assert_not_awaited()
                            ui._feature_flags.flags["send_messages"] = True
                            restored = self.open_local_chat(ui, group=group)
                            for control in walk(restored):
                                if isinstance(control, ft.SafeArea):
                                    validate(control)
                            session.page.controls = [restored]
                            session.page.update()
                            self.assertIn(ui.chat_input, list(walk(restored)))
                            self.assertIsNotNone(tagged(restored, "chat-composer-capsule"))
                            if native:
                                self.assertTrue(ui._chat_composer.control.active)
                        finally:
                            session.close()
                            await asyncio.sleep(0)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_all_themes_have_three_separate_header_capsules_and_one_composer(self):
        for style in STYLES:
            for group in (False, True):
                with self.subTest(style=style, group=group):
                    ui = self.make_ui(style, width=320)
                    root = self.open_local_chat(ui, group=group)
                    header = tagged(root, "chat-floating-header")
                    identity = tagged(root, "chat-header-identity")
                    composer = tagged(root, "chat-floating-composer")
                    composer_capsule = tagged(composer, "chat-composer-capsule")
                    self.assertEqual(len(header.content.controls), 3)
                    self.assertIs(header.content.controls[1], identity)
                    self.assertIsNotNone(identity.border_radius)
                    self.assertIsNotNone(composer_capsule.border_radius)
                    self.assertGreater(identity.border_radius, 20)
                    self.assertGreater(composer_capsule.border_radius, 20)
                    self.assertGreater(header.content.spacing, 0)
                    self.assertIsNone(header.bgcolor)
                    self.assertIsNone(composer.bgcolor)
                    self.assertIn(ui._chat_title, list(walk(identity)))
                    self.assertIn(ui._chat_status, list(walk(identity)))
                    self.assertIn(ui._chat_header_avatar, list(walk(identity)))
                    self.assertIn(ui.chat_input, list(walk(composer_capsule)))
                    self.assertFalse(any(isinstance(control, ft.TextField)
                                         for control in walk(header)))
                    self.urlopen.assert_not_called()
                    self.connect.assert_not_called()

    async def test_existing_actions_are_wired_to_the_same_friend_and_group(self):
        for style in STYLES:
            for group in (False, True):
                with self.subTest(style=style, group=group):
                    ui = self.make_ui(style)
                    go_back, details, groups, pictures, mentions = (Mock() for _ in range(5))
                    send = AsyncMock()
                    with patch.object(ui, "go_back", go_back), \
                            patch.object(ui, "open_user_profile", details), \
                            patch.object(ui, "open_group_settings", groups), \
                            patch.object(ui, "open_chat_image_options", pictures), \
                            patch.object(ui, "open_mention_dialog", mentions), \
                            patch.object(ui, "send_chat_message", send):
                        root = self.open_local_chat(ui, group=group)
                        header = tagged(root, "chat-floating-header").content
                        event = object()
                        header.controls[0].on_click(event)
                        go_back.assert_called_once_with(event)
                        header.controls[2].on_click(event)
                        (groups if group else details).assert_called_once_with(
                            ui.groups[0] if group else ui.friends[0])
                        (details if group else groups).assert_not_called()
                        buttons = {control.tooltip: control
                                   for control in walk(tagged(root, "chat-floating-composer"))
                                   if isinstance(control, ft.IconButton)}
                        self.assertEqual(set(buttons),
                                         {"发送图片", "发送", "@ 群成员"} if group else {"发送图片", "发送"})
                        buttons["发送图片"].on_click(event)
                        pictures.assert_called_once_with(event)
                        await buttons["发送"].on_click(event)
                        await ui.chat_input.on_submit(event)
                        self.assertEqual(send.await_count, 2)
                        if group:
                            buttons["@ 群成员"].on_click(event)
                            mentions.assert_called_once_with(event)
                        else:
                            mentions.assert_not_called()
                    self.urlopen.assert_not_called()
                    self.connect.assert_not_called()

    def test_normalization_keeps_transparent_multiline_composer_and_ellipsized_identity(self):
        for style in STYLES:
            for dark in (False, True):
                with self.subTest(style=style, dark=dark):
                    ui = self.make_ui(style, width=320, dark=dark)
                    ui.friends[0]["nickname"] = "这是一个很长的好友昵称" * 8
                    root = self.open_local_chat(ui)
                    field = ui.chat_input
                    self.assertEqual(field.bgcolor, "#00000000")
                    self.assertIn(field.fill_color, (None, "#00000000"))
                    self.assertEqual(field.border, ft.InputBorder.NONE)
                    self.assertGreater(field.border_radius, 20)
                    self.assertTrue(field.multiline)
                    self.assertEqual((field.min_lines, field.max_lines), (1, 5))
                    self.assertEqual(ui._chat_title.max_lines, 1)
                    self.assertEqual(ui._chat_title.overflow, ft.TextOverflow.ELLIPSIS)
                    self.assertEqual(ui._chat_status.controls[1].max_lines, 1)
                    self.assertEqual(ui._chat_status.controls[1].overflow, ft.TextOverflow.ELLIPSIS)
                    composer = tagged(root, "chat-composer-capsule")
                    for button in (control for control in walk(composer) if isinstance(control, ft.IconButton)):
                        self.assertIsInstance(button.style.shape, ft.CircleBorder)

    def test_list_stays_lazy_and_wallpaper_is_shared_behind_floating_controls(self):
        for style in STYLES:
            with self.subTest(style=style):
                ui = self.make_ui(style)
                root = self.open_local_chat(ui)
                self.assertTrue(ui.chat_list.build_controls_on_demand)
                self.assertTrue(ui.chat_list.reverse)
                self.assertFalse(ui.chat_list.auto_scroll)
                self.assertIsNone(ui.chat_list.on_scroll)
                self.assertGreaterEqual(ui.chat_list.cache_extent, 400)
                self.assertLessEqual(ui.chat_list.cache_extent, 1000)
                entry = ui._secondary_stack[-1]
                background = (entry["surface"].background if entry.get("native_frame")
                              else entry["frame_backdrop"].content)
                self.assertIs(background, ui._chat_wallpaper_layer)
                self.assertFalse(any(control is background for control in walk(root)))
                stack = root.content
                self.assertIsInstance(stack, ft.Stack)
                self.assertEqual(len(stack.controls), 1)
                foreground = stack.controls[0]
                self.assertIsInstance(foreground, ft.SafeArea)
                column = foreground.content
                self.assertIsInstance(column, ft.Column)
                self.assertIs(column.controls[1], ui.chat_list)
                self.assertTrue(ui.chat_list.expand)

    async def test_group_avatar_upload_refreshes_existing_chat_header(self):
        for style in STYLES:
            with self.subTest(style=style):
                ui = self.make_ui(style)
                group = ui.groups[0]
                group["owner"] = ui.phone
                self.open_local_chat(ui, group=True)
                header = ui._chat_header_avatar
                previous = header.content
                new_url = "/offline-new-group-avatar.jpg"
                result = {"group": dict(group, avatar=new_url)}
                selected = SimpleNamespace(bytes=b"offline fixture", name="avatar.jpg", path=None)
                with patch.object(ft.FilePicker, "pick_files", AsyncMock(return_value=[selected])), \
                        patch.object(ui, "call_api", AsyncMock(return_value=result)) as request, \
                        patch.object(ui, "avatar", wraps=ui.avatar) as avatar:
                    await ui.pick_group_avatar(group, ft.Container())
                self.assertEqual(request.await_args.args[1], "/api/set_group_avatar")
                self.assertIs(ui._chat_header_avatar, header)
                self.assertIsNot(header.content, previous)
                self.assertEqual(ui.active_chat["avatar"], new_url)
                self.assertEqual(ui.active_chat["raw"]["avatar"], new_url)
                avatar.assert_any_call(group["name"], new_url, radius=20, is_group=True)
                self.urlopen.assert_not_called()
                self.connect.assert_not_called()

    async def test_avatar_picker_and_upload_are_bound_to_the_login_that_started_them(self):
        for target in ("account", "group"):
            for switch_at in ("picker", "upload"):
                with self.subTest(target=target, switch_at=switch_at):
                    ui = self.make_ui("legacy")
                    group = dict(ui.groups[0], owner=ui.phone, avatar="old-avatar")
                    selected = SimpleNamespace(bytes=b"offline fixture", name="avatar.jpg", path=None)
                    def switch_session():
                        ui.session = dict(ui.session, avatar="next-avatar")
                    async def pick(**_):
                        if switch_at == "picker":
                            switch_session()
                        return [selected]
                    async def upload(*_):
                        switch_session()
                        return {"avatar": "stale-avatar", "group": dict(group, avatar="stale-avatar")}
                    with patch.object(ft.FilePicker, "pick_files", side_effect=pick), \
                            patch.object(ui, "call_api", side_effect=upload) as api, \
                            patch.object(ui, "show_snack") as notify:
                        if target == "account":
                            await ui.pick_account_avatar()
                        else:
                            await ui.pick_group_avatar(group, ft.Container())
                    self.assertEqual(api.await_count, int(switch_at == "upload"))
                    self.assertEqual(ui.session["avatar"], "next-avatar")
                    self.assertEqual(group["avatar"], "old-avatar")
                    self.assertNotEqual(ui.store.settings.get("avatar"), "stale-avatar")
                    notify.assert_not_called()

    async def test_room_change_while_saving_selected_image_discards_only_unsent_copy(self):
        ui = self.make_ui("legacy")
        self.open_local_chat(ui)
        source = ui.store.root / "user-selected.jpg"
        source.write_bytes(b"fixture")
        selected = SimpleNamespace(bytes=None, path=str(source), name=source.name)
        write_bytes = Path.write_bytes
        def write_then_leave(path, content):
            result = write_bytes(path, content)
            if path.suffix == ".img":
                ui.chat_epoch += 1
            return result
        with patch.object(ft.FilePicker, "pick_files", AsyncMock(return_value=[selected])), \
                patch.object(Path, "write_bytes", write_then_leave), \
                patch.object(ui, "_send_outgoing_image", AsyncMock()) as send:
            await ui.pick_chat_image()
        send.assert_not_awaited()
        self.assertEqual(list((ui.store.root / "outgoing_images").rglob("*.img")), [])
        self.assertEqual(source.read_bytes(), b"fixture")

    def test_millennium_message_outline_is_uniform_for_rounded_avatar_facing_corners(self):
        ui = self.make_ui("millennium")
        self.open_local_chat(ui)
        portrait = next(control for control in walk(ui._chat_header_avatar)
                        if getattr(control, "_millennium_role", None) == "portrait")
        self.assertEqual(portrait.border.top, portrait.border.right)
        self.assertEqual(portrait.border.top, portrait.border.bottom)
        self.assertEqual(portrait.border.top, portrait.border.left)
        for own in (False, True):
            for kind in ("text", "image", "share", "ai_typing"):
                with self.subTest(own=own, kind=kind):
                    row = ui.build_message_bubble(dict(
                        sender=ui.phone if own else ui.friends[0]["phone"],
                        type=kind, msg="你好", time="12:34:56",
                        _local_image="D:/offline-photo-original.jpg",
                        share_data={"title": "分享内容", "url": ""},
                    ))
                    bubble = tagged(row, "chat-message-bubble")
                    self.assertIsInstance(bubble.border, ft.Border)
                    self.assertEqual(bubble.border.top, bubble.border.right)
                    self.assertEqual(bubble.border.top, bubble.border.bottom)
                    self.assertEqual(bubble.border.top, bubble.border.left)
                    self.assertEqual(bubble.border_radius.top_left, 17 if own else 7)
                    self.assertEqual(bubble.border_radius.top_right, 7 if own else 17)
                    self.assertIsNotNone(bubble.gradient)

    async def test_group_rename_refreshes_title_and_avatar_without_replacing_chat(self):
        for style in STYLES:
            with self.subTest(style=style):
                ui = self.make_ui(style)
                group = ui.groups[0]
                group["owner"] = ui.phone
                # A group without a photograph displays its name's first
                # character, so renaming must refresh that header portrait too.
                group["avatar"] = ""
                self.open_local_chat(ui, group=True)
                ui.open_group_settings(group)
                header, title, messages, draft = (
                    ui._chat_header_avatar, ui._chat_title, ui.chat_list, ui.chat_input)
                previous = header.content
                with patch.object(ui, "show_dialog") as dialog:
                    ui.open_rename_group_dialog(group)
                body, actions = dialog.call_args.args[1:3]
                field = next(control for control in walk(body) if isinstance(control, ft.TextField))
                field.value = "新的群名称"
                result = {"group": dict(group, name=field.value)}
                with patch.object(ui, "call_api", AsyncMock(return_value=result)) as request, \
                        patch.object(ui, "avatar", wraps=ui.avatar) as avatar, \
                        patch.object(ui, "close_dialog"), patch.object(ui, "show_secondary"):
                    await actions[-1].on_click(None)
                self.assertEqual(request.await_args.args[1], "/api/rename_group")
                self.assertEqual(ui.active_chat["name"], "新的群名称")
                self.assertIs(ui._chat_title, title)
                self.assertEqual(title.value, "新的群名称")
                self.assertIs(ui._chat_header_avatar, header)
                self.assertIsNot(header.content, previous)
                self.assertIn("新", [control.value for control in walk(header)
                                    if isinstance(control, ft.Text)])
                self.assertIs(ui.chat_list, messages)
                self.assertIs(ui.chat_input, draft)
                avatar.assert_any_call("新的群名称", group["avatar"], radius=20, is_group=True)
                self.urlopen.assert_not_called()
                self.connect.assert_not_called()


def export_layout_fixtures():
    """Export actual offline Flet trees for the companion Flutter layout test.

    python tests/test_chat_capsules.py --export-layout
    Generated fixtures/screenshots stay under the ignored repository build/.
    """
    import json
    import struct
    import zlib
    from pathlib import Path
    from flet.messaging.protocol import configure_encode_object_for_msgpack

    output = Path(__file__).resolve().parents[1] / "build/chat-layout-check"
    output.mkdir(parents=True, exist_ok=True)
    # A generated, local photographic stand-in has a continuous colour ramp,
    # making a flat status-area band or a restarted Cover crop measurable.
    def png_chunk(kind, value):
        return struct.pack(">I", len(value)) + kind + value + struct.pack(">I", zlib.crc32(kind + value))
    pixels = b"".join(b"\0" + bytes((40, 70 + y // 3, 170)) * 256 for y in range(256))
    photo = output / "wallpaper-fixture.png"
    photo.write_bytes(b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 256, 256, 8, 2, 0, 0, 0))
        + png_chunk(b"IDAT", zlib.compress(pixels)) + png_chunk(b"IEND", b""))
    cases = []
    for style, width in ((s, w) for s in STYLES for w in (390, 320)):
        for group in (False, True):
            fixture = ChatCapsuleTests()
            fixture.setUp()
            try:
                ui = fixture.make_ui(style, dark=group, width=width)
                ui._floating_chat_ready = True
                target = ui.groups[0] if group else ui.friends[0]
                target["name" if group else "nickname"] = "离线测试群聊" if group else "离线测试好友"
                messages = [dict(id=str(i), sender=ui.phone if i % 2 else "13900000000",
                    msg="你好" if i % 3 else "这是一条用于检查聊天排版的离线消息", time="12:30:05")
                    for i in range(100)]
                custom_photo = not group and style != "millennium"
                original_wallpaper = ui._wallpaper_path
                with patch.object(ui.store, "read_cache", return_value={"messages": messages}), \
                        patch.object(ui, "_wallpaper_path", side_effect=lambda friend_id=None:
                                     str(photo) if custom_photo and friend_id else original_wallpaper(friend_id)):
                    ui.open_chat(target, group)
                view = ui._secondary_stack[-1]["body"].content
                ui._chat_status.controls[1].value = "正在获取最新消息…"
                ui.chat_input.value = "第一行\n第二行\n第三行\n第四行\n第五行" if group else ""
                # FakePage deliberately doesn't transport controls; run Flet's
                # real preparation hook so button styles and image slots are
                # exported exactly as they are for a connected Flutter client.
                for control in reversed(list(walk(view))):
                    control.before_update()
                cases.append(dict(name=f"{style}-{'group' if group else 'friend'}",
                    dark=group, width=width, view=view, custom_photo=custom_photo,
                    header=tagged(view, "chat-floating-header")._i,
                    composer=tagged(view, "chat-floating-composer")._i,
                    identity=tagged(view, "chat-header-identity")._i,
                    messages=ui.chat_list._i, input=ui.chat_input._i))
            finally:
                fixture.doCleanups()
    path = output / "controls.json"
    path.write_text(json.dumps(cases, ensure_ascii=False,
        default=configure_encode_object_for_msgpack(ft.BaseControl)), encoding="utf-8")
    print(path)


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--export-layout"]:
        export_layout_fixtures()
    else:
        unittest.main()
