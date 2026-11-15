# 测试阅读说明：本文件覆盖“主题切换后的边缘残留”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Offline checks for full-size theme backgrounds and one safe-inset owner."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import test_liquid_contacts as fixtures
from test_ui_versions import app, ft, labels, walk


REAL_SLEEP = asyncio.sleep


async def fast_sleep(_):
    await REAL_SLEEP(0)


class ThemeEdgeCleanupTests(unittest.TestCase):
    setUp = fixtures.LiquidContactsTests.setUp
    make_ui = fixtures.LiquidContactsTests.make_ui

    def media(self, ui, *, top=24, left=0, right=0, bottom=34, keyboard=0):
        ui.page.media = ft.PageMediaData(
            padding=ft.Padding(left, top, right, bottom),
            view_padding=ft.Padding(left, top, right, 34),
            view_insets=ft.Padding(0, 0, 0, keyboard), device_pixel_ratio=3,
            orientation=ft.Orientation.PORTRAIT)
        return ui.page.media

    def native_ui(self):
        ui = self.make_ui()
        self.media(ui)
        ui._compose_primary_ready = True
        ui._compose_edge_to_edge_ready = True
        ui.show_primary("chat", animate=False)
        return ui

    def switch(self, ui, version):
        ui.change_ui_version(version)
        index = next(index for index, task in enumerate(ui.page.scheduled)
                     if task[0].__name__ == "_switch_ui_version")
        handler, args, kwargs = ui.page.scheduled.pop(index)
        with patch.object(app.asyncio, "sleep", new=fast_sleep):
            asyncio.run(handler(*args, **kwargs))
        self.assertEqual(ui.ui_version, version)
        self.assertFalse(ui._ui_switch_pending)

    def assert_safe_owner(self, ui, *, compose):
        self.assertIs(ui._root_safe_area.content, ui.root_stack)
        for side in ("top", "left", "right", "bottom"):
            self.assertIs(getattr(ui._root_safe_area, "avoid_intrusions_" + side), not compose)
            # LayoutControl's same-named coordinates must stay numeric/None.
            # bool passes Python's number handling but crashes Dart's getDouble.
            self.assertIsNone(getattr(ui._root_safe_area, side))

    def test_cold_start_and_login_mount_all_styles_with_valid_safe_area_fields(self):
        for style, native in (("legacy", False), ("new", False), ("millennium", False),
                              ("liquid", False), ("liquid", True)):
            with self.subTest(style=style, native=native):
                store = app.LocalStore()
                store.settings.update(ui_version=style, phone="13800000000", nickname="Offline user",
                                      server_url="http://127.0.0.1:1")
                store.save_settings()
                ui = app.MobileUI(fixtures.FakePage())
                self.addCleanup(ui.stop)
                if style == "liquid":
                    ui.ui_version, ui._liquid_ready = style, True
                    ui.palette = ui._make_palette()
                ui._compose_primary_ready = ui._compose_edge_to_edge_ready = native
                ui._startup_access_ready = True
                ui.mount()
                self.assert_safe_owner(ui, compose=native)
                # Login uses this same path after obtaining the account details.
                ui.mount_shell()
                self.assert_safe_owner(ui, compose=native)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_style_round_trips_replace_edge_wallpaper_without_replacing_shell(self):
        ui = self.make_ui("legacy")
        self.media(ui)
        ui._liquid_ready = ui._compose_primary_ready = True
        ui._compose_edge_to_edge_ready = True
        ui.open_appearance_page()
        shell = (ui._scene_host, ui._root_scene, ui._root_safe_area, ui.root_stack)
        secondary = ui._secondary_stack[-1]["wrapper"]
        session = dict(ui.session)
        observed = []
        original_update = ui.page.update

        def observe_update(*controls):
            # Every painted native frame already has the new shell and no
            # outer safe padding; the transition cover may then fade away.
            if ui.ui_version == "liquid":
                observed.append(ui._global_wallpaper_layer.data)
                self.assert_safe_owner(ui, compose=True)
                self.assertEqual(ui._root_scene.bgcolor, ui.palette.bg)
            return original_update(*controls)

        with patch.object(ui.page, "update", side_effect=observe_update):
            for version in ("millennium", "liquid", "new", "legacy", "liquid", "millennium"):
                with self.subTest(version=version):
                    self.switch(ui, version)
                    for before, after in zip(shell, (ui._scene_host, ui._root_scene,
                                                    ui._root_safe_area, ui.root_stack)):
                        self.assertIs(before, after)
                    self.assertIs(ui._secondary_stack[-1]["wrapper"], secondary)
                    self.assertEqual(ui.session, session)
                    self.assertEqual(ui._global_wallpaper_layer.data,
                                     (ui._wallpaper_path(), ui.dark, version))
                    self.assertEqual(ui._global_wallpaper_layer.bgcolor, ui.palette.bg)
                    self.assertEqual(ui._root_scene.bgcolor, ui.palette.bg)
                    self.assert_safe_owner(ui, compose=version == "liquid")
                    if version in {"new", "legacy"}:
                        self.assertIsNone(ui._global_wallpaper_layer.content)
        self.assertTrue(observed)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_measured_chat_heading_owns_top_inset_without_clipping_its_blur(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                self.media(ui, top=32)
                baseline = ui.page_header("聊天").padding
                ui._header_viewport_ready = True
                ui._sync_global_wallpaper()
                view = ui.build_chat_page()
                header_host = next(node for node in walk(view)
                                   if getattr(node, "header", None) is not None)
                header = header_host.header
                self.assertEqual(header.padding.top, max(0, baseline.top - 6))
                self.assertEqual(header.padding.bottom, baseline.bottom)
                self.assertFalse(ui._root_safe_area.avoid_intrusions_top)
                for side in ("left", "right", "bottom"):
                    self.assertTrue(getattr(ui._root_safe_area, "avoid_intrusions_" + side))
                if style != "liquid":
                    self.assertEqual(header_host.blur_boundary_inset, baseline.bottom + 6)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_native_primary_is_full_size_but_secondary_keeps_its_safe_area(self):
        ui = self.native_ui()
        self.assert_safe_owner(ui, compose=True)
        model = json.loads(ui.screen_host.content.model)
        self.assertEqual(model["safe_insets"], {"top": 24, "left": 0, "right": 0, "bottom": 34})
        ui.open_appearance_page()
        secondary = ui._secondary_stack[-1]["body"].content
        self.assertIsInstance(secondary, ft.Stack)
        self.assertTrue(secondary.controls[0].ignore_interactions)
        secondary = secondary.controls[1]
        self.assertIsInstance(secondary, ft.SafeArea)
        self.assertIsNot(secondary, ui._root_safe_area)
        self.assertIsNone(secondary.top)
        self.assertIsNone(secondary.bottom)
        self.assert_safe_owner(ui, compose=True)
        ui._pop_secondary_now()
        self.assertEqual(sum(isinstance(control, ft.SafeArea)
                             for control in walk(ui._root_scene)), 1)

    def test_palette_changes_refresh_edges_and_retain_native_surface(self):
        ui = self.native_ui()
        view, safe_area, scene = ui.screen_host.content, ui._root_safe_area, ui._root_scene
        ui.open_appearance_page()
        ui.change_dark_mode(True)
        self.assertIs(ui.screen_host.content, view)
        self.assertIs(ui._root_scene, scene)
        self.assertIs(ui._root_safe_area, safe_area)
        self.assertEqual(ui._global_wallpaper_layer.data, (ui._wallpaper_path(), True, "liquid"))
        self.assertEqual(ui._root_scene.bgcolor, ui.palette.bg)
        self.assertEqual(ui._global_wallpaper_layer.bgcolor, ui.palette.bg)
        self.assertTrue(json.loads(view.model)["dark"])
        self.assert_safe_owner(ui, compose=True)
        self.urlopen.assert_not_called()

    def test_appearance_keeps_real_card_origin_through_slow_picker_construction(self):
        ui = self.native_ui()
        ui._native_scene_motion = True
        now = [100.0]
        ui._last_press_source = {"left": 18., "top": 220., "width": 354., "height": 64.,
            "radius": 22., "timestamp": now[0], "control": None}
        original = ui._ui_version_selector
        def slow_picker():
            now[0] += 2.0
            return original()
        with patch.object(time, "monotonic", side_effect=lambda: now[0]), \
             patch.object(ui, "_ui_version_selector", side_effect=slow_picker):
            ui.open_appearance_page()
        frame = ui._secondary_stack[-1]["surface"]
        self.assertTrue(frame.animate_entry)
        self.assertAlmostEqual(frame.source_left, 18 / ui.page.width)
        self.assertAlmostEqual(frame.source_top, 220 / ui.page.height)
        self.assertAlmostEqual(frame.source_bottom, (ui.page.height - 284) / ui.page.height)
        self.assertIsNone(ui._last_press_source)

    def test_secondary_background_covers_safe_edges_but_controls_remain_inset(self):
        for dark in (False, True):
            ui = self.make_ui(dark=dark)
            ui._native_scene_motion = True
            ui.open_account_page()
            canvas = ui._secondary_stack[-1]["body"].content
            self.assertIsInstance(canvas, ft.Stack)
            background, foreground = canvas.controls
            self.assertTrue(background.ignore_interactions)
            self.assertIsInstance(foreground, ft.SafeArea)
            self.assertIsNotNone(background.content)
            self.assertNotIsInstance(background.content, ft.SafeArea)
            self.assertEqual(foreground.content.bgcolor, "#00000000")
            frame = ui._secondary_stack[-1]["surface"]
            self.assertEqual(frame.background_colors,
                             app.liquid_design.wallpaper_colors(ui))

    def test_wallpaper_frame_tracks_personal_photo_and_live_replacement_in_all_themes(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            for native in (False, True):
                with self.subTest(style=style, native=native):
                    ui = self.make_ui(style)
                    ui._native_scene_motion = native
                    ui._liquid_native_page_motion = native
                    friend = ui.friends[0]
                    phone = friend["phone"]
                    paths = {None: "home.jpg", phone: "friend.jpg"}
                    def art(path, *, chat=False):
                        return ft.Container(data=(path, chat), bgcolor="#182838") if path else None
                    def wallpaper_path(key=None):
                        # Millennium has one fixed artwork for home and chats.
                        return paths[phone] if style == "millennium" else paths.get(key, "")
                    def frame_art(entry):
                        return (entry["surface"].background if entry.get("native_frame")
                                else entry["frame_backdrop"].content)
                    with patch.object(ui, "_wallpaper_path", side_effect=wallpaper_path), \
                         patch.object(ui, "_wallpaper_art", side_effect=art), \
                         patch.object(ui.store, "read_cache", return_value={"messages": []}):
                        ui.open_account_page()
                        account = ui._secondary_stack[-1]
                        self.assertEqual(frame_art(account).content.data, (wallpaper_path(), False))
                        ui._pop_secondary_now()
                        ui.open_chat(friend, False)
                        chat = ui._secondary_stack[-1]
                        retained_chat_background = frame_art(chat)
                        self.assertIs(retained_chat_background, ui._chat_wallpaper_layer)
                        self.assertFalse(any(control is retained_chat_background
                                             for control in walk(chat["body"])))
                        ui.open_user_profile(friend)
                        profile = ui._secondary_stack[-1]
                        for entry in (chat, profile):
                            self.assertEqual(frame_art(entry).content.data, ("friend.jpg", True))
                            self.assertEqual(frame_art(entry).bgcolor, ui.palette.bg)
                        paths[phone] = "new-friend.jpg"
                        ui._refresh_wallpaper_ui(phone)
                        for entry in (chat, profile):
                            self.assertEqual(frame_art(entry).content.data, ("new-friend.jpg", True))
                        paths[phone] = ""
                        ui._refresh_wallpaper_ui(phone)
                        self.assertIs(frame_art(chat), retained_chat_background)
                        self.assertEqual(frame_art(chat).bgcolor, ui.palette.bg)
                        self.assertIsNone(frame_art(chat).content)
                        self.assertIsNone(frame_art(profile))

    def test_detail_scrollbars_are_hidden_without_disabling_scroll_or_callbacks(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            ui = self.make_ui(style)
            callback = lambda _: None
            items = ft.ListView(controls=[ft.Text(str(i)) for i in range(40)],
                                on_scroll=callback)
            nested = ft.Column(scroll=ft.ScrollMode.AUTO, controls=[ft.Text("Nested")])
            ui.show_secondary(ft.Column(controls=[items, nested]), kind="account", animate=False)
            self.assertEqual(items.scroll, ft.ScrollMode.HIDDEN)
            self.assertEqual(nested.scroll, ft.ScrollMode.HIDDEN)
            self.assertIs(items.on_scroll, callback)
            self.assertEqual(len(items.controls), 40)
            content = ft.Column(scroll=ft.ScrollMode.AUTO, controls=[ft.Text("Dialog")])
            ui.show_dialog("Dialog", content)
            self.assertEqual(content.scroll, ft.ScrollMode.HIDDEN)

    def test_liquid_scroll_scope_follows_theme_without_enabling_it_for_other_themes(self):
        ui = self.make_ui("legacy")
        ui._native_scene_motion = True
        ui._mount_scene_host()
        self.assertEqual(ui._scene_host._c, "JimiSceneStack")
        for style in ("liquid", "new", "legacy", "millennium", "liquid"):
            ui.ui_version = style
            ui.palette = ui._make_palette()
            ui._sync_global_wallpaper(sync_compose=False)
            self.assertEqual(ui._scene_host.liquid_scroll, style == "liquid")

    def test_measured_header_viewports_cover_all_main_tabs_and_themes(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui._header_viewport_ready = True
                view = ui.build_chat_page()
                self.assertIsNone(view.padding)
                if style == "liquid":
                    self.assertEqual(view.content._c, "JimiLiquidContacts")
                    self.assertIn("聊天", labels(view.content.header))
                    self.assertGreaterEqual(view.content.scroll_bottom_padding,
                                            ui._primary_navigation_clearance())
                else:
                    frame = view.content.content
                    self.assertEqual(frame._c, "JimiHeaderViewport")
                    self.assertIn("聊天", labels(frame.header))
                    self.assertIn("好友", labels(frame.toolbar))
                    self.assertIsInstance(frame.content, ft.TabBarView)
                for host in (ui.friends_list_host, ui.groups_list_host):
                    self.assertIsNone(host.content.padding)
                mine = ui.build_mine_page()
                self.assertEqual(mine.content._c, "JimiHeaderViewport")
                self.assertIn("我的", labels(mine.content.header))
                self.assertIsNone(mine.content.content.padding)
                self.assertGreaterEqual(mine.content.bottom_padding,
                                        ui._primary_navigation_clearance() + 18)
                self.assertIn("用户协议与隐私政策", labels(mine.content.content))
                search = ui.build_search_page()
                self.assertEqual(search.content._c, "JimiHeaderViewport")
                self.assertIn("搜索", labels(search.content.header))
                self.assertIn(ui.aurora_input, list(walk(search.content.toolbar)))
                self.assertIs(search.content.content, ui.search_result_host)
                self.assertIsNone(ui.search_result_host.content.padding)
        self.urlopen.assert_not_called()

    def test_search_header_keeps_input_results_and_auto_padding_through_rotation(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            ui = self.make_ui(style)
            ui._header_viewport_ready = True
            view = ui.build_search_page()
            frame, field, host = view.content, ui.aurora_input, ui.search_result_host
            ui.page.add(view)
            field.value = "保留输入"
            ui.render_normal_search_results("结果", [{"title": "测试", "url": "https://example.invalid"}])
            viewport = host.content
            self.assertIsNone(viewport.padding)
            for height in (390, 844, 320, 844):
                ui._sync_legacy_search_layout(height=height)
                self.assertIs(view.content, frame)
                self.assertIs(ui.aurora_input, field)
                self.assertEqual(field.value, "保留输入")
                self.assertIs(host.content, viewport)
            failed = ui._normal_search_error_content("结果", "离线")
            self.assertIsNone(failed.padding)
            self.assertIn("联网搜索", labels(failed))

    def test_header_viewport_requires_explicit_packaged_capability(self):
        for supported in (None, False, 1, "true", True):
            ui = self.make_ui("legacy")
            ui._liquid_capability_service = SimpleNamespace(motion_capabilities=AsyncMock(return_value={
                "scene_snapshot_motion": True, "header_viewport": supported}))
            asyncio.run(ui.prepare_page_motion())
            self.assertIs(ui._header_viewport_ready, supported is True)
            view = ui.build_mine_page()
            self.assertEqual(view.content._c == "JimiHeaderViewport", supported is True)

    def test_all_theme_status_bars_reveal_the_same_canvas_without_contrast_scrim(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            for dark in (False, True):
                with self.subTest(style=style, dark=dark):
                    ui = self.make_ui(style, dark=dark)
                    ui.configure_page()
                    overlay = ui.page.theme.system_overlay_style
                    self.assertEqual(overlay.status_bar_color, "#00000000")
                    self.assertIs(overlay.enforce_system_status_bar_contrast, False)
                    self.assertEqual(ui.page.dark_theme.system_overlay_style, overlay)
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_millennium_primary_pages_reveal_the_full_window_fixed_wallpaper(self):
        ui = self.make_ui("millennium")
        self.media(ui)
        root_wallpaper = ui._global_wallpaper_layer
        fixed = app.millennium_design.fixed_wallpaper_path()
        self.assertEqual(root_wallpaper.data, (fixed, ui.dark, "millennium"))
        self.assertIsNotNone(root_wallpaper.content)
        self.assertFalse(any(isinstance(control, ft.SafeArea)
                             for control in walk(root_wallpaper)))
        for tab in ("chat", "search", "mine"):
            with self.subTest(tab=tab):
                ui.show_primary(tab, animate=False)
                ui._sync_global_wallpaper()
                self.assertIs(ui._global_wallpaper_layer, root_wallpaper)
                self.assertEqual(ui.screen_host.bgcolor, "#00000000")
                view = ui._primary_panes[tab].content.content
                self.assertEqual(view.bgcolor, "#00000000")
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_personal_chat_and_profile_wallpaper_are_full_canvas_with_one_foreground_inset(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                self.media(ui)
                friend = ui.friends[0]
                phone = friend["phone"]
                personal_path = "D:/offline-personal-chat-wallpaper.jpg"
                app_path = "D:/offline-home-wallpaper.jpg"

                def wallpaper_path(friend_id=None):
                    if style == "millennium":
                        return personal_path
                    return personal_path if friend_id == phone else app_path

                def wallpaper_art(path, *, chat=False):
                    # A synthetic image plane avoids filesystem/image IO while
                    # exercising the real builders, normalizers and route host.
                    return ft.Container(expand=True, bgcolor="#182838",
                                        data=("offline-wallpaper", path, chat))

                with patch.object(ui, "_wallpaper_path", side_effect=wallpaper_path), \
                        patch.object(ui, "_wallpaper_art", side_effect=wallpaper_art), \
                        patch.object(ui.store, "read_cache", return_value={"messages": []}):
                    ui.open_chat(friend, False)
                    chat_entry = ui._secondary_stack[-1]
                    chat_root = chat_entry["body"].content
                    self.assertIsInstance(chat_root, ft.Container)
                    chat_canvas = chat_root.content
                    background = (chat_entry["surface"].background if chat_entry.get("native_frame")
                                  else chat_entry["frame_backdrop"].content)
                    self.assertEqual(len(chat_canvas.controls), 1)
                    foreground = chat_canvas.controls[0]
                    self.assertIs(background, ui._chat_wallpaper_layer)
                    self.assertFalse(any(control is background for control in walk(chat_root)))
                    self.assertEqual(background.content.data,
                                     ("offline-wallpaper", personal_path, True))
                    self.assertFalse(any(isinstance(control, ft.SafeArea)
                                         for control in walk(background)))
                    self.assertIsInstance(foreground, ft.SafeArea)
                    self.assertEqual(sum(isinstance(control, ft.SafeArea)
                                         for control in walk(chat_root)), 1)
                    self.assertIn(ui.chat_list, list(walk(foreground)))
                    self.assertIn(ui.chat_input, list(walk(foreground)))
                    retained = (background, ui.chat_list, ui.chat_input)
                    ui.chat_input.value = "未发送的草稿"

                    ui.open_user_profile(friend)
                    profile_root = ui._secondary_stack[-1]["body"].content
                    self.assertIsInstance(profile_root, ft.Stack)
                    profile_background, profile_foreground = profile_root.controls
                    self.assertEqual(profile_background.content.data,
                                     ("offline-wallpaper", personal_path, True))
                    self.assertFalse(any(isinstance(control, ft.SafeArea)
                                         for control in walk(profile_background)))
                    self.assertIsInstance(profile_foreground, ft.SafeArea)
                    self.assertEqual(sum(isinstance(control, ft.SafeArea)
                                         for control in walk(profile_root)), 1)
                    self.assertEqual(profile_foreground.content.bgcolor, "#00000000")
                    self.assertTrue(ui._pop_secondary_now())
                    self.assertIs(ui._secondary_stack[-1], chat_entry)
                    self.assertIs(chat_entry["body"].content, chat_root)
                    self.assertIs(ui._chat_wallpaper_layer, retained[0])
                    self.assertIs(ui.chat_list, retained[1])
                    self.assertIs(ui.chat_input, retained[2])
                    self.assertEqual(ui.chat_input.value, "未发送的草稿")
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_millennium_account_background_extends_outside_its_foreground_safe_area(self):
        ui = self.make_ui("millennium")
        self.media(ui)
        ui.open_account_page()
        canvas = ui._secondary_stack[-1]["body"].content
        self.assertIsInstance(canvas, ft.Stack)
        background, foreground = canvas.controls
        self.assertTrue(background.ignore_interactions)
        self.assertIsNotNone(background.content)
        self.assertFalse(any(isinstance(control, ft.SafeArea)
                             for control in walk(background)))
        self.assertIsInstance(foreground, ft.SafeArea)
        self.assertEqual(foreground.content.bgcolor, "#00000000")
        self.assertEqual(sum(isinstance(control, ft.SafeArea)
                             for control in walk(canvas)), 1)
        self.assertTrue(any(isinstance(control, ft.Image)
                            and control.src == app.millennium_design._WALLPAPER_ASSET
                            for control in walk(background)))
        self.urlopen.assert_not_called()
        self.connect.assert_not_called()

    def test_rotation_and_keyboard_send_logical_safe_insets_once(self):
        ui = self.native_ui()
        view = ui.screen_host.content
        original = json.loads(view.model)
        media = self.media(ui, top=0, left=30, right=12, bottom=20)
        ui._handle_page_media_change(media)
        rotated = json.loads(view.model)
        self.assertIs(ui.screen_host.content, view)
        self.assertEqual(rotated["safe_insets"], {"top": 0, "left": 30, "right": 12, "bottom": 20})
        self.assertGreater(rotated["revision"], original["revision"])
        # Insets update geometry outside retained page content; a rotation/IME
        # must not rebuild every contact and result just to move the safe edge.
        self.assertEqual(rotated["content_revision"], original["content_revision"])
        media = self.media(ui, top=24, bottom=0, keyboard=300)
        ui._handle_page_media_change(media)
        self.assertEqual(json.loads(view.model)["safe_insets"],
                         {"top": 24, "left": 0, "right": 0, "bottom": 0})
        self.assert_safe_owner(ui, compose=True)

    def test_missing_and_invalid_safe_insets_never_break_native_json(self):
        ui = self.native_ui()
        for padding in (None, SimpleNamespace(top=float("nan"), left=-5,
                                             right=float("inf"), bottom="invalid")):
            ui.page.media = SimpleNamespace(padding=padding)
            ui._compose_primary.sync()
            self.assertEqual(json.loads(ui.screen_host.content.model)["safe_insets"],
                             {"top": 0, "left": 0, "right": 0, "bottom": 0})

    def test_new_native_keyboard_layout_retains_system_bottom_padding_without_rebuilding_pages(self):
        ui = self.native_ui()
        ui._keyboard_fixed_viewport_ready = True
        view = ui.screen_host.content
        before = json.loads(view.model)
        for keyboard in (1, 60, 150, 300, 150, 0):
            media = self.media(ui, bottom=0 if keyboard else 34, keyboard=keyboard)
            ui._handle_page_media_change(media)
            current = json.loads(view.model)
            self.assertEqual(current["safe_insets"]["bottom"], 34)
            self.assertEqual(current["content_revision"], before["content_revision"])
            self.assertEqual(current["revision"], before["revision"])
            self.assertIs(ui.screen_host.content, view)
        self.assertFalse(ui.bottom_nav.visible)

    def test_only_wallpaper_receives_fixed_viewport_and_old_clients_keep_plain_controls(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                path = "D:/offline-wallpaper.jpg"
                ui._keyboard_fixed_viewport_ready = False
                old = ui._wallpaper_art(path)
                self.assertNotEqual(getattr(old, "_c", ""), "JimiKeyboardFixedViewport")
                ui._keyboard_fixed_viewport_ready = True
                art = ui._wallpaper_art(path)
                self.assertEqual(art._c, "JimiKeyboardFixedViewport")
                self.assertIsNotNone(art.content)
                self.assertFalse(any(isinstance(control, ft.TextField) for control in walk(art)))
                # The root SafeArea and input layouts still resize normally.
                self.assertIs(ui._root_safe_area.content, ui.root_stack)
                self.assertNotEqual(ui._root_safe_area._c, "JimiKeyboardFixedViewport")

    def test_wallpaper_capability_is_available_without_selecting_liquid_theme(self):
        ui = self.make_ui("legacy")
        ui._liquid_capability_service = SimpleNamespace(motion_capabilities=AsyncMock(return_value={
            "scene_snapshot_motion": True, "keyboard_fixed_viewport": True}))
        asyncio.run(ui.prepare_page_motion())
        self.assertTrue(ui._keyboard_fixed_viewport_ready)
        self.assertEqual(ui.ui_version, "legacy")

    def test_liquid_fallback_dock_is_fixed_without_wrapping_page_inputs(self):
        ui = self.make_ui("liquid")
        ui._keyboard_fixed_viewport_ready = True
        ui._compose_primary_ready = False
        dock = ui.build_bottom_navigation()
        self.assertEqual((dock.left, dock.top, dock.right, dock.bottom), (0, 0, 0, 0))
        self.assertEqual(dock.content._c, "JimiKeyboardFixedViewport")
        inner = dock.content.content.controls[0]
        self.assertIs(inner.content, ui._liquid_navigation)
        self.assertEqual((inner.height, inner.bottom), (70, 10))
        self.assertNotIn(ui.screen_host, list(walk(dock)))
        ui.ui_version = "legacy"
        self.assertFalse(any(control._c == "JimiKeyboardFixedViewport"
                             for control in walk(ui.build_bottom_navigation())))

    def test_native_renderer_fallback_restores_shared_safe_area(self):
        ui = self.native_ui()
        view = ui.screen_host.content
        asyncio.run(ui._compose_primary.action(SimpleNamespace(payload=json.dumps({
            "generation": ui._compose_primary.generation, "name": "renderer_error",
            "payload": {"message": "invalid_model"}}))))
        self.assertIsNot(ui.screen_host.content, view)
        self.assertFalse(ui._compose_edge_to_edge_ready)
        self.assert_safe_owner(ui, compose=False)
        self.assertEqual(ui._root_scene.bgcolor, ui.palette.bg)

    def test_protocol_one_without_explicit_insets_keeps_the_shared_safe_area(self):
        ui = self.make_ui()
        self.media(ui)
        self.assertFalse(ui._compose_edge_to_edge_ready)
        ui._liquid_ready = False
        ui._liquid_capability_service = SimpleNamespace(capabilities=AsyncMock(return_value={
            "available": True, "shader_ready": True, "compose_primary": True,
            "compose_protocol": 1}))
        self.assertTrue(asyncio.run(ui._ensure_liquid_renderer()))
        self.assertTrue(ui._compose_primary_ready)
        self.assertFalse(ui._compose_edge_to_edge_ready)
        ui.show_primary("chat", animate=False)
        self.assertEqual(ui.screen_host.content._c, "JimiComposePrimary")
        self.assert_safe_owner(ui, compose=False)
        self.assertEqual(json.loads(ui.screen_host.content.model)["safe_insets"],
                         {"top": 0, "left": 0, "right": 0, "bottom": 0})
        self.urlopen.assert_not_called()

    def test_explicit_inset_capability_requires_strict_true_and_clears_on_failure(self):
        ui = self.make_ui()
        for supported in (None, False, 1, "true", True):
            ui._liquid_ready = False
            ui._liquid_capability_service = SimpleNamespace(capabilities=AsyncMock(return_value={
                "available": True, "shader_ready": True, "compose_primary": True,
                "compose_protocol": 1, "compose_edge_to_edge": supported}))
            self.assertTrue(asyncio.run(ui._ensure_liquid_renderer()))
            self.assertEqual(ui._compose_edge_to_edge_ready, supported is True)
        ui._liquid_ready = False
        ui._liquid_capability_service.capabilities = AsyncMock(side_effect=RuntimeError("no client"))
        self.assertFalse(asyncio.run(ui._ensure_liquid_renderer()))
        self.assertFalse(ui._compose_primary_ready)
        self.assertFalse(ui._compose_edge_to_edge_ready)

    def test_uid_is_absent_from_native_mine_but_remains_on_account_page(self):
        ui = self.native_ui()
        ui.session["uid"] = "12345678"
        ui.show_primary("mine", animate=False)
        self.assertNotIn("uid", json.loads(ui.screen_host.content.model))
        ui.open_account_page()
        self.assertIn("UID：12345678", labels(ui._secondary_stack[-1]["body"].content))
        self.assertEqual(ui.session["uid"], "12345678")
        self.urlopen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
