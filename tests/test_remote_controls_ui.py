# 测试阅读说明：本文件覆盖“远控各功能页面布局与入口”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Android control actions exercised without production accounts or a device."""
from __future__ import annotations

import asyncio
import copy
import inspect
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import jimi_remote_control as remote
from jimi_remote_transport import TransportError
from jimi_server_connection import DIRECT_ROUTE_LOST, DIRECT_SERVER_URL, LEGACY_SERVER_URL, ServerRoute


TOKEN = "a" * 64
ROOT = Path(__file__).resolve().parents[1]


class AdminWritesTransportTests(unittest.TestCase):
    def test_writes_require_an_encrypted_connection(self):
        with patch("jimi_remote_transport.build_opener") as opener:
            with self.assertRaisesRegex(remote.RemoteError, "加密管理连接"):
                remote.AdminClient("http://example.invalid", TOKEN).post("actions/user.ban", {"reason": "测试"})
        opener.assert_not_called()

    def test_unknown_write_result_is_not_retried(self):
        channel = Mock()
        channel.request.side_effect = TransportError("操作结果暂时无法确认")
        with self.assertRaisesRegex(remote.RemoteError, "结果暂时无法确认"):
            remote.AdminClient("http://example.invalid", TOKEN, transport=channel).post("actions/user.plus", {})
        self.assertEqual(channel.request.call_count, 1)

    def test_conflict_can_be_handled_without_resubmitting(self):
        channel = Mock()
        channel.request.side_effect = TransportError("请刷新管理表单", status_code=409, code="CONFLICT")
        with self.assertRaisesRegex(remote.RemoteError, "刷新管理表单") as raised:
            remote.AdminClient("http://example.invalid", TOKEN, transport=channel).post("actions/announcement.save", {})
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.code, "CONFLICT")
        self.assertEqual(channel.request.call_count, 1)

    def test_large_update_file_is_sent_in_bounded_chunks_and_can_cancel(self):
        with tempfile.TemporaryDirectory(prefix=".remote-chunks-", dir=ROOT) as folder:
            filename = Path(folder) / "fixture.apk"
            filename.write_bytes(b"x" * (5 * 1024 * 1024 + 31))
            client = remote.AdminClient("http://example.invalid", TOKEN)
            client.post = Mock(return_value={"upload": {"id": "fixture-upload", "chunk_size": 4194304}})
            blocks, progress = [], []
            def put(method, path, **kwargs):
                blocks.append(kwargs["binary"])
                return {"upload": {"offset": kwargs["params"]["offset"] + len(blocks[-1])}}
            client._request = Mock(side_effect=put)
            self.assertEqual(client.upload_file(str(filename), progress=lambda a, b: progress.append((a, b))),
                             "fixture-upload")
            self.assertEqual([len(block) for block in blocks], [4194304, 1048607])
            self.assertEqual(progress[-1], (filename.stat().st_size, filename.stat().st_size))
            with self.assertRaisesRegex(remote.RemoteError, "已取消"):
                client.upload_file(str(filename), cancelled=lambda: True)
            self.assertEqual(client.post.call_args.args[0], "uploads/fixture-upload/cancel")

    def test_invalid_chunk_size_releases_server_allocation(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            path = Path(folder) / "test.apk"
            path.write_bytes(b"x")
            client = remote.AdminClient("http://example.invalid", TOKEN)
            for size in (0, -1, "broken"):
                with self.subTest(size=size):
                    client.post = Mock(return_value={"upload": {"id": "test-upload", "chunk_size": size}})
                    client._request = Mock()
                    with self.assertRaises(remote.RemoteError):
                        client.upload_file(str(path))
                    self.assertEqual(client.post.call_args.args[0], "uploads/test-upload/cancel")
                    client._request.assert_not_called()

    def test_cover_upload_checks_size_and_format_before_transmitting(self):
        with tempfile.TemporaryDirectory(prefix=".cover-upload-", dir=ROOT) as folder:
            path = Path(folder) / "cover.png"
            path.write_bytes(b"fixture")
            client = remote.AdminClient("http://example.invalid", TOKEN)
            client.post = Mock(return_value={"upload": {"id": "cover", "chunk_size": 4194304}})
            client._request = Mock(return_value={"upload": {"offset": 7}})
            self.assertEqual(client.upload_file(str(path), purpose="function_cover"), "cover")
            self.assertEqual(client.post.call_args.args[1]["purpose"], "function_cover")
            client.post.reset_mock()
            with path.open("wb") as stream:
                stream.truncate(8 * 1024 * 1024 + 1)
            with self.assertRaisesRegex(remote.RemoteError, "封面"):
                client.upload_file(str(path), purpose="function_cover")
            bad = Path(folder) / "not-an-image.zip"
            bad.write_bytes(b"fixture")
            with self.assertRaisesRegex(remote.RemoteError, "封面"):
                client.upload_file(str(bad), purpose="function_cover")
            client.post.assert_not_called()


class RemoteControlsUITests(unittest.IsolatedAsyncioTestCase):
    async def test_foreground_review_badges_update_without_rebuilding_page(self):
        app = self.app("more")
        app.level = "directory"
        app._screen()
        wake = asyncio.Event()
        painted = asyncio.Event()
        app.page.update.side_effect = lambda *args: painted.set()
        app.client.get.return_value = {"feedback": {"new": 1, "pending": 2}, "appeals": {"pending": 1}}
        task = asyncio.create_task(app._watch_review_counts(app.client, app.context.session, wake))
        try:
            await asyncio.wait_for(painted.wait(), 3)
            badges = {key: control.badge.label for control, key in app._badge_targets}
            self.assertEqual(badges, {"feedback": "3", "appeals": "1"})
            self.assertEqual(app.review_counts["all"], 4)
            painted.clear()
            app.client.get.return_value = {"feedback": {"new": 0, "pending": 0}, "appeals": {"pending": 0}}
            wake.set()
            await asyncio.wait_for(painted.wait(), 3)
            self.assertTrue(all(control.badge is None for control, _ in app._badge_targets))
            app._render.assert_not_called()
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    def app(self, section="users"):
        import flet as ft
        page = SimpleNamespace(controls=[], update=Mock(), show_dialog=Mock(), pop_dialog=Mock())
        app = remote.RemoteControlApp(page, ft=ft)
        app._render = Mock()
        app.connected, app.current_view = True, section
        app.client = Mock(spec=remote.AdminClient)
        app.selected, app.level = {"id": "fixture-user", "nickname": "测试用户"}, "detail"
        return app

    @staticmethod
    async def deferred(action, *args, **kwargs):
        value = action(*args, **kwargs)
        return await value if inspect.isawaitable(value) else value

    @staticmethod
    def portrait_reply(account, *, version=8, labels=()):
        return {"status": "success", "user": {"phone": account, "nickname": f"昵称 {account}"},
                "portrait": {"version": version, "synced_at": 1700000000000 if labels else None,
                             "labels": list(labels), "raw": "不应出现在画像页的聊天内容"}}

    @staticmethod
    def walk_controls(controls):
        import flet as ft
        for control in controls:
            yield control
            if isinstance(content := getattr(control, "content", None), ft.Control):
                yield from RemoteControlsUITests.walk_controls([content])
            yield from RemoteControlsUITests.walk_controls(getattr(control, "controls", []))

    @staticmethod
    def screen_text(controls):
        import flet as ft
        return [control.value for control in RemoteControlsUITests.walk_controls(controls)
                if isinstance(control, ft.Text)]

    async def test_portrait_opens_only_on_click_for_the_selected_account(self):
        import flet as ft
        app = self.app()
        details = app.detail_data = {"nickname": "测试用户"}
        label = {"category": "interest", "updated_at": 1699000000000}
        app.client.get.return_value = self.portrait_reply("fixture-user", labels=[
            dict(label, label="anime", score=72, state="active"),
            dict(label, label="game_genshin", score=18, state="learning"),
            dict(label, label="tech", score=0, state="zero"),
        ])
        app.client.get.return_value["interest_summary"] = "较稳定的兴趣包括动漫。正在积累的兴趣线索有《原神》。"
        button = next(row for row in app._detail_controls() if isinstance(row, ft.OutlinedButton))
        self.assertEqual(button.content, "用户画像")
        app.client.get.assert_not_called()
        await button.on_click(None)
        app.client.get.assert_called_once_with("users/fixture-user/portrait", detail_version=1)
        self.assertEqual(app.level, "portrait")
        self.assertFalse(app._can_manage())
        self.assertIs(app.detail_data, details)
        controls = app._screen()
        labels = self.screen_text(controls)
        self.assertIn("账号 fixture-user", labels)
        self.assertIn("兴趣介绍", labels)
        self.assertIn(app.client.get.return_value["interest_summary"], labels)
        self.assertIn("画像版本：8", labels)
        self.assertIn("最近同步：" + remote.time_label(1700000000000), labels)
        self.assertIn("更新于 " + remote.time_label(1699000000000), labels)
        self.assertIn("72 分 · 有效", labels)
        self.assertIn("游戏 · 原神", labels)
        self.assertIn("0 分 · 已归零", labels)
        self.assertNotIn("不应出现在画像页的聊天内容", labels)
        self.assertNotIn("raw", app.portrait_data)
        self.assertLess(labels.index("动漫"), labels.index("科技"))
        order = next(row for row in controls if isinstance(row, ft.Dropdown))
        await order.on_select(SimpleNamespace(control=SimpleNamespace(value="low")))
        labels = self.screen_text(app._screen())
        self.assertLess(labels.index("科技"), labels.index("动漫"))
        app.client.get.assert_called_once()
        await app.back()
        self.assertEqual(app.level, "detail")
        self.assertIs(app.detail_data, details)
        self.assertIsNone(app.portrait_data)

    async def test_portrait_has_distinct_unavailable_empty_and_retry_states(self):
        app = self.app()
        app.client.get.side_effect = [
            remote.RemoteError("读取失败", status_code=503),
            self.portrait_reply("other-user"),
            self.portrait_reply("fixture-user", version=0),
        ]
        await app.open_portrait()
        self.assertIn("用户画像加载失败", self.screen_text(app._screen()))
        await app.refresh()
        self.assertIn("所选账号不一致", app.message)
        self.assertIn("用户画像加载失败", self.screen_text(app._screen()))
        await app.refresh()
        self.assertIn("尚未生成画像", self.screen_text(app._screen()))
        self.assertFalse(app.error)

    async def test_late_portrait_cannot_overwrite_another_user_profile(self):
        app = self.app()
        old_profile = asyncio.get_running_loop().create_future()
        second = {"id": "second-user", "nickname": "第二个用户"}
        app.client.get.side_effect = [old_profile, {"user": second}, self.portrait_reply("second-user", version=9)]
        with patch("asyncio.to_thread", new=self.deferred):
            first = asyncio.create_task(app.open_portrait())
            await asyncio.sleep(0)
            self.assertIn("正在读取用户画像…", self.screen_text(app._screen()))
            await app.back()
            await app.select_item(second)
            await app.open_portrait()
            old_profile.set_result(self.portrait_reply("fixture-user", version=3))
            await first
        self.assertEqual(app.selected, second)
        labels = self.screen_text(app._screen())
        self.assertIn("账号 second-user", labels)
        self.assertIn("画像版本：9", labels)
        self.assertNotIn("账号 fixture-user", labels)
        self.assertEqual(app.pending, 0)

    async def test_oxygen_directory_and_selected_post_management(self):
        app = self.app("oxygen_posts")
        app.selected, app.level = None, "directory"
        item = {"id": "7", "title": "", "text": "正文", "author_name": "测试用户",
                "created_at": 1700000000, "hidden": False}
        app.client.get.return_value = {"items": [item], "has_more": False, "next_cursor": None}
        await app.load_directory()
        app.client.get.assert_called_once_with("sections/oxygen_posts", cursor=0, q="")
        self.assertTrue(app._can_manage())
        self.assertTrue(app._screen())
        app.client.get.return_value = {"item": item}
        await app.select_item(item)
        app.client.get.assert_called_with("sections/oxygen_posts/7")
        self.assertTrue(app._can_manage())
        self.assertTrue(app._detail_controls())
        app.detail_data["hidden"] = True
        self.assertFalse(app._can_manage())

    def schema(self, destructive=False):
        return {"id": "user.ban", "title": "封禁用户", "destructive": destructive,
                "fields": [{"name": "reason", "label": "理由", "type": "textarea", "required": True},
                           {"name": "amount", "label": "时长", "type": "integer", "value": 2},
                           {"name": "enabled", "label": "开关", "type": "boolean", "value": True},
                           {"name": "mode", "label": "模式", "type": "choice", "value": "chat",
                            "options": [{"value": "chat", "label": "聊天封禁"}]},
                           {"name": "config", "label": "配置", "type": "json", "value": {"x": 1}},
                           {"name": "password", "label": "密码", "type": "password", "value": "must-not-display"}]}

    async def test_forms_only_load_when_management_is_explicitly_opened(self):
        app = self.app()
        origin = app.detail_page
        app.client.get.return_value = {"forms": [self.schema()], "revision": "fixture-rev"}
        app.client.get.assert_not_called()
        await app.open_manage()
        app.client.get.assert_called_once_with("manage/users", target_id="fixture-user")
        self.assertEqual(app.level, "manage")
        app.choose_form(app.forms[0])
        self.assertEqual(app.form_inputs["password"].value, "")
        app.form_inputs["reason"].value = "测试"
        self.assertEqual(app.collect_form_values(), {"reason": "测试", "amount": 2, "enabled": True,
                                                    "mode": "chat", "config": {"x": 1}, "password": ""})
        self.assertTrue(app._form_screen())
        await app.back()
        await app.back()
        self.assertEqual(app.level, "detail")
        self.assertIs(app.detail_page, origin)
        self.assertEqual(app.client.get.call_count, 1)

    async def test_feature_switch_category_opens_boolean_controls_and_releases_old_form_data(self):
        app = self.app("feedback")
        app.manage_origin = {"detail_data": {"_image": b"previous image"}}
        app.form_files = {"image": b"previous upload"}
        app._submission_uploads = {"image": b"previous upload"}
        schema = {"id": "feature_flags.save", "title": "手机功能开关", "destructive": False,
                  "fields": [{"name": "chat", "label": "聊天", "type": "boolean", "value": True,
                              "group": "主界面"}]}
        app.client.get.return_value = {"forms": [schema], "revision": "fixture-revision"}
        await app.show_category("feature_flags")
        app.client.get.assert_called_once_with("manage/feature_flags", target_id="")
        self.assertEqual(app.level, "form")
        self.assertEqual(app.form_files, {})
        self.assertEqual(app.manage_origin["detail_data"], {})
        app.form_inputs["chat"].value = False
        self.assertEqual(app.collect_form_values(), {"chat": False})
        self.assertTrue(app._form_screen())
        await app.show_category("more")
        self.assertEqual(app.forms, [])
        self.assertEqual(app.form_inputs, {})
        self.assertIsNone(app.manage_origin)

    async def test_feature_coverage_renders_and_submits_only_server_supported_switches(self):
        import flet as ft
        # Current and older server versions expose different fields. The client
        # must preserve the returned schema and the independent values.
        for names in (("send_messages", "chat_images", "chat_audio", "chat_video", "chat_files", "edition_switch"),
                      ("send_messages", "ai_search", "functions", "private_chat", "search"),
                      ("send_messages",), ("chat", "future_feature")):
            with self.subTest(server_fields=names):
                app = self.app("feature_flags")
                schema = {"id": "feature_flags.save", "title": "手机功能开关", "destructive": False,
                    "fields": [{"name": name, "label": name, "type": "boolean", "value": True,
                                "group": "功能"} for name in names]}
                original = copy.deepcopy(schema)
                app.client.get.return_value = {"forms": [schema], "revision": "old-server-revision"}
                await app.show_category("feature_flags")
                controls = list(self.walk_controls(app._form_screen()))
                self.assertEqual(sum(isinstance(c, ft.Switch) for c in controls), len(names))
                descriptions = [c.value for c in controls if isinstance(c, ft.Text)]
                for key, description in remote.FEATURE_SWITCH_COVERAGE.items():
                    self.assertEqual(description in descriptions, key in names)
                self.assertEqual(schema, original)
                values = {name: index % 2 == 0 for index, name in enumerate(reversed(names))}
                for name, value in values.items():
                    app.form_inputs[name].value = value
                app.client.post.return_value = {"status": "success", "msg": "已发布"}
                app.load_directory = AsyncMock()
                await app.submit_form()
                app.client.post.assert_called_once()
                path, body = app.client.post.call_args.args
                self.assertEqual(path, "actions/feature_flags.save")
                self.assertEqual(body["revision"], "old-server-revision")
                self.assertEqual(body["values"], values)

    async def test_feature_switch_cards_group_interleaved_fields_and_keep_unknown_switches(self):
        import flet as ft
        app = self.app("feature_flags")
        specifications = (
            ("oxygen_share", "JIMI Oxygen"),
            ("chat", "主界面"),
            ("oxygen_ai_history", "JIMI Oxygen"),
            ("chat_images", "聊天附件"),
            ("oxygen", "JIMI Oxygen"),
            ("future_grouped", "服务端扩展功能"),
            ("oxygen_feed", "JIMI Oxygen"),
            ("future_ungrouped", None),
            ("oxygen_anime", "JIMI Oxygen"),
            ("oxygen_life", "JIMI Oxygen"),
            ("oxygen_music", "JIMI Oxygen"),
            ("edition_switch", "JIMI Oxygen"),
        )
        schema = {"id": "feature_flags.save", "title": "手机功能开关", "destructive": False,
                  "fields": [{"name": key, "label": key, "type": "boolean", "value": key != "oxygen_share",
                              **({"group": group} if group else {})}
                             for key, group in specifications]}
        app.client.get.return_value = {"forms": [schema], "revision": "grouped-revision"}
        await app.show_category("feature_flags")
        cards = app._form_screen()
        groups = {}
        for card in cards:
            switches = [node for node in self.walk_controls([card]) if isinstance(node, ft.Switch)]
            if switches:
                title = self.screen_text([card])[0]
                self.assertNotIn(title, groups)
                groups[title] = [node.label for node in switches]
                for node in switches:
                    self.assertIs(node, app.form_inputs[node.label])
        expected_groups = {
            "主界面": ["chat"],
            "聊天附件": ["chat_images"],
            "模式与导航": ["oxygen", "edition_switch"],
            "首页与帖子": ["oxygen_share", "oxygen_feed"],
            "小基米": ["oxygen_ai_history"],
            "番剧与生活": ["oxygen_anime", "oxygen_life", "oxygen_music"],
            "服务端扩展功能": ["future_grouped"],
            "其他功能": ["future_ungrouped"],
        }
        self.assertEqual(groups.keys(), expected_groups.keys())
        for title, expected in expected_groups.items():
            self.assertCountEqual(groups[title], expected)
        self.assertFalse(app.form_inputs["oxygen_share"].value)
        app.form_inputs["oxygen_music"].value = False
        app.form_inputs["future_ungrouped"].value = False
        app.client.post.return_value = {"status": "success", "msg": "已发布"}
        app.load_directory = AsyncMock()
        submit = [node for node in self.walk_controls(cards) if isinstance(node, ft.FilledButton)]
        self.assertEqual(len(submit), 1)
        self.assertEqual(submit[0].content, "确认提交")
        await submit[0].on_click(None)
        app.client.post.assert_called_once()
        path, body = app.client.post.call_args.args
        self.assertEqual(path, "actions/feature_flags.save")
        self.assertEqual(body["revision"], "grouped-revision")
        self.assertEqual(body["values"], {
            key: key not in {"oxygen_share", "oxygen_music", "future_ungrouped"} for key, _ in specifications
        })

    async def test_required_and_json_validation_stop_before_any_post(self):
        app = self.app()
        app.choose_form(self.schema())
        await app.submit_form()
        app.client.post.assert_not_called()
        app.form_inputs["reason"].value = "测试"
        app.form_inputs["config"].value = "not JSON"
        await app.submit_form()
        app.client.post.assert_not_called()
        self.assertTrue(app.error)

    async def test_function_publication_uploads_zip_and_cover_once_with_their_own_purpose(self):
        app = self.app("functions")
        self.assertIn("functions", app.MORE)
        app.manage_target, app.manage_revision = "", "function-revision"
        app.choose_form({"id": "function.publish", "title": "发布功能", "destructive": True,
            "fields": [{"name": "upload_id", "label": "功能 ZIP", "type": "file", "required": True,
                        "upload": True, "purpose": "function", "max_bytes": 16 * 1024 * 1024},
                       {"name": "cover_upload_id", "label": "功能封面图", "type": "file", "required": True,
                        "upload": True, "purpose": "function_cover", "max_bytes": 8 * 1024 * 1024}]})
        app.client.upload_file.side_effect = ["f" * 32, "c" * 32]
        app.client.post.side_effect = remote.RemoteError("结果尚未确认")
        values = {"upload_id": {"local_path": "D:/fixture/counter.zip", "name": "counter.zip", "size": 1024},
                  "cover_upload_id": {"local_path": "D:/fixture/cover.png", "name": "cover.png", "size": 200}}
        app.form_files = values
        self.assertTrue(app._form_screen())
        self.assertEqual(app.collect_form_values(), values)
        await app.execute_form(values, confirmed=True)
        await app.execute_form(values, confirmed=True)
        self.assertEqual(app.client.upload_file.call_count, 2)
        self.assertEqual([call.kwargs["purpose"] for call in app.client.upload_file.call_args_list],
                         ["function", "function_cover"])
        self.assertEqual(app.client.post.call_args.args[1]["values"],
                         {"upload_id": "f" * 32, "cover_upload_id": "c" * 32})
        app.form_files.pop("cover_upload_id")
        with self.assertRaisesRegex(remote.RemoteError, "功能封面图"):
            app.collect_form_values()

    async def test_policy_draft_preview_is_opt_in_one_page_and_preserves_edits(self):
        import flet as ft
        app = self.app("policies")
        identifier = "6" * 64
        schema = {"id": "policy.publish", "fields": [
            {"name": "privacy", "type": "textarea", "preview_id": identifier},
            {"name": "agreement", "type": "textarea", "value": "draft"}]}
        app.choose_form(schema)
        app.form_inputs["agreement"].value = "尚未提交"
        app.client.get.side_effect = [{"pages": 2, "image": "YQ=="}, {"pages": 2, "image": "Yg=="}]
        def controls():
            return list(self.walk_controls(app._form_screen()))
        async def press(label):
            button = next(c for c in controls() if getattr(c, "content", None) == label)
            await button.on_click(None)
        def pages():
            return [c.src for c in controls() if isinstance(c, ft.Image)]
        self.assertEqual(pages(), [])
        app.client.get.assert_not_called()
        await press("预览草稿排版")
        self.assertEqual(pages(), [b"a"])
        await press("下一页")
        self.assertEqual(pages(), [b"b"])
        self.assertEqual([call.args[0] for call in app.client.get.call_args_list],
                         [f"manage/policies/draft/privacy/{identifier}/{p}" for p in (1, 2)])
        await press("收起预览")
        self.assertEqual(pages(), [])
        self.assertNotIn("_preview", schema)
        self.assertEqual(app.form_inputs["agreement"].value, "尚未提交")
        app.client.post.assert_not_called()

    async def test_policy_word_reader_requests_only_the_selected_page_and_can_return_to_text(self):
        import flet as ft
        app = self.app("policies")
        app.client.server_url = "https://fixture.example"
        identifier = "6" * 64
        app.client.get.return_value = {"document": {"title": "隐私政策", "content": "可搜索的文字",
            "word_document": {"id": identifier, "name": "政策.docx", "pages": 2}}}
        await app.open_policy("privacy")
        def controls():
            return list(self.walk_controls(app._policy_controls()))
        def press(label):
            button = next(c for c in controls() if getattr(c, "content", None) == label)
            button.on_click(None)
        def pages():
            return [c.src for c in controls() if isinstance(c, ft.Image)]
        self.assertEqual(pages(), [])
        press("查看 Word 原排版")
        self.assertEqual(pages(), [f"https://fixture.example/api/policies/assets/{identifier}/1.png"])
        press("下一页")
        self.assertEqual(pages(), [f"https://fixture.example/api/policies/assets/{identifier}/2.png"])
        press("查看文字")
        self.assertEqual(pages(), [])
        self.assertIn("可搜索的文字", self.screen_text(app._policy_controls()))

    async def test_policy_word_upload_uses_picker_display_name_and_only_imports_draft(self):
        app = self.app("policies")
        app.manage_target, app.manage_revision = "", "policy-revision"
        field = {"name": "upload_id", "label": "Word 文档", "type": "file", "required": True,
                 "upload": True, "purpose": "policy_word", "max_bytes": 16 * 1024 * 1024}
        app.choose_form({"id": "policy.import_word", "fields": [
            {"name": "kind", "label": "导入到", "type": "choice", "value": "privacy",
             "options": [{"value": "privacy", "label": "隐私政策"}]}, field]})
        app._file_picker = Mock()
        app._file_picker.pick_files = AsyncMock(return_value=[
            SimpleNamespace(name="隐私说明.docx", size=123, path="/cache/selected-document")])
        await app.pick_form_file(field)
        self.assertEqual(app._file_picker.pick_files.await_args.kwargs["allowed_extensions"], ["docx", "doc"])
        app.client.upload_file.return_value = "f" * 32
        app.client.post.side_effect = remote.RemoteError("结果尚未确认")
        await app.execute_form(app.collect_form_values(), confirmed=False)
        self.assertEqual(app.client.upload_file.call_args.kwargs["purpose"], "policy_word")
        self.assertEqual(app.client.upload_file.call_args.kwargs["document_name"], "隐私说明.docx")
        self.assertEqual(app.client.post.call_args.args[0], "actions/policy.import_word")
        self.assertEqual(app.client.post.call_args.args[1]["values"], {"kind": "privacy", "upload_id": "f"*32})

    async def test_uncertain_retry_reuses_request_id_and_changed_values_get_a_new_id(self):
        app = self.app()
        app.manage_target, app.manage_revision = "fixture-user", "fixture-rev"
        app.choose_form(self.schema())
        app.client.post.side_effect = remote.RemoteError("结果不确定，请刷新")
        values = {"reason": "same", "amount": 2}
        await app.execute_form(values, confirmed=True)
        await app.execute_form(dict(values), confirmed=True)
        first, second = [call.args[1] for call in app.client.post.call_args_list]
        self.assertEqual(first["request_id"], second["request_id"])
        self.assertEqual(first["target_id"], "fixture-user")
        self.assertEqual(first["revision"], "fixture-rev")
        await app.execute_form({**values, "reason": "changed"}, confirmed=True)
        self.assertNotEqual(first["request_id"], app.client.post.call_args.args[1]["request_id"])
        self.assertFalse(app.write_busy)

    async def test_expired_upload_can_retry_same_file_without_replaying_a_publication(self):
        app = self.app("updates")
        app.choose_form({"id": "update.publish", "fields": [
            {"name": "upload_id", "type": "file", "upload": True}]})
        app.client.upload_file.side_effect = ["a" * 32, "b" * 32]
        app.client.post.side_effect = [
            remote.RemoteError("回执丢失"), remote.RemoteError("上传已过期", code="UPLOAD_NOT_FOUND"),
            remote.RemoteError("回执丢失")]
        values = {"upload_id": {"local_path": "fixture.apk"}}
        for _ in range(3):
            await app.execute_form(values, confirmed=True)
        first, uncertain, retry = [call.args[1] for call in app.client.post.call_args_list]
        self.assertEqual(first, uncertain)
        self.assertNotEqual(first["request_id"], retry["request_id"])
        self.assertEqual(retry["values"]["upload_id"], "b" * 32)
        self.assertEqual(app.client.upload_file.call_count, 2)

    async def test_only_expired_attachment_is_replaced_on_publication_retry(self):
        app = self.app("functions")
        app.choose_form({"id": "function.publish", "fields": [
            {"name": "upload_id", "type": "file", "upload": True, "purpose": "function"},
            {"name": "cover_upload_id", "type": "file", "upload": True, "purpose": "function_cover"}]})
        app.client.upload_file.side_effect = ["a" * 32, "b" * 32, "c" * 32]
        expired = remote.RemoteError("已过期", code="UPLOAD_NOT_FOUND")
        app.client.post.side_effect = [expired, remote.RemoteError("回执丢失")]
        app.client.get.side_effect = [{"upload": {"id": "a" * 32}}, expired]
        values = {"upload_id": {"local_path": "fixture.zip"}, "cover_upload_id": {"local_path": "cover.png"}}
        await app.execute_form(values, confirmed=True)
        await app.execute_form(values, confirmed=True)
        retry = app.client.post.call_args.args[1]
        self.assertEqual(retry["values"], {"upload_id": "a" * 32, "cover_upload_id": "c" * 32})
        self.assertEqual(app.client.upload_file.call_count, 3)

    async def test_failed_function_job_reuploads_both_files_on_retry(self):
        app = self.app("functions")
        app.manage_target, app.manage_revision = "", "fixture-revision"
        app.choose_form({"id": "function.publish", "fields": [
            {"name": "upload_id", "type": "file", "upload": True, "purpose": "function"},
            {"name": "cover_upload_id", "type": "file", "upload": True, "purpose": "function_cover"}]})
        app.client.upload_file.side_effect = ["a" * 32, "b" * 32, "c" * 32, "d" * 32]
        app.client.post.return_value = {"job": {"id": "fixture-job"}}
        app.client.get.return_value = {"job": {"state": "error", "msg": "封面图片无效"}}
        values = {"upload_id": {"local_path": "D:/fixture/counter.zip"},
                  "cover_upload_id": {"local_path": "D:/fixture/cover.png"}}
        with patch("asyncio.sleep", new=AsyncMock()):
            await app.execute_form(values, confirmed=True)
            self.assertEqual(app._submission_uploads, {})
            await app.execute_form(values, confirmed=True)
        self.assertEqual(app.client.upload_file.call_count, 4)
        first, second = [call.args[1] for call in app.client.post.call_args_list]
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual(second["values"], {"upload_id": "c" * 32, "cover_upload_id": "d" * 32})
        self.assertFalse(app.write_busy)

    async def test_failed_apk_job_can_retry_the_same_file(self):
        app = self.app("updates")
        app.choose_form({"id": "update.publish", "fields": [
            {"name": "upload_id", "type": "file", "upload": True}]})
        app.client.upload_file.side_effect = ["a" * 32, "b" * 32]
        app.client.post.return_value = {"job": {"id": "test-job"}}
        app.client.get.return_value = {"job": {"state": "error", "msg": "发布失败"}}
        values = {"upload_id": {"local_path": "test.apk"}}
        with patch("asyncio.sleep", new=AsyncMock()):
            await app.execute_form(values, confirmed=True)
            await app.execute_form(values, confirmed=True)
        first, retry = [call.args[1] for call in app.client.post.call_args_list]
        self.assertNotEqual(first["request_id"], retry["request_id"])
        self.assertEqual([first["values"]["upload_id"], retry["values"]["upload_id"]], ["a" * 32, "b" * 32])

    async def test_revoked_session_clears_detail_on_read_or_background_poll(self):
        for background in (False, True):
            with self.subTest(background=background):
                app = self.app()
                client = app.client
                client.transport = Mock()
                client.get.side_effect = remote.RemoteError("管理凭据无效", status_code=401, code="ADMIN_UNAUTHORIZED")
                app.detail_data = {"nickname": "已加载的用户"}
                app.query_input.value = "之前的查询"
                if background:
                    await asyncio.wait_for(app._watch_review_counts(client, app.context.session, asyncio.Event()), 3)
                else:
                    await app.load_detail()
                self.assertFalse(app.connected)
                self.assertIsNone(app.client)
                self.assertIsNone(app.selected)
                self.assertEqual(app.detail_data, {})
                self.assertEqual(app.query_input.value, "")
                self.assertIn("重新连接", app.message)
                client.transport.close.assert_called_once()
                client.transport.request.assert_not_called()

    async def test_old_confirmation_cannot_submit_different_form_on_same_target(self):
        app = self.app()
        app.choose_form(self.schema(destructive=True))
        app.form_inputs["reason"].value = "原表单的输入"
        await app.submit_form()
        dialog = app.page.show_dialog.call_args.args[0]
        await app.back()
        app.choose_form({"id": "user.delete", "destructive": True, "fields": []})
        await dialog.actions[1].on_click(None)
        app.client.post.assert_not_called()

    async def test_destructive_action_needs_explicit_confirmation_and_busy_blocks_navigation(self):
        app = self.app()
        app.choose_form(self.schema(destructive=True))
        app.form_inputs["reason"].value = "测试"
        app.client.post.side_effect = remote.RemoteError("fixture failed")
        await app.submit_form()
        app.client.post.assert_not_called()
        dialog = app.page.show_dialog.call_args.args[0]
        await dialog.actions[1].on_click(None)
        self.assertTrue(app.client.post.call_args.args[1]["confirmed"])
        app.write_busy = True
        await app.show_category("overview")
        await app.back()
        self.assertEqual(app.current_view, "users")
        self.assertEqual(app.level, "form")
        await app.disconnect()
        self.assertFalse(app.write_busy)
        self.assertEqual(app.form_inputs, {})
        self.assertIsNone(app.client)

    def login_app(self):
        app = self.app()
        app._server_route = ServerRoute("https://fixture.invalid")
        app.connected, app.client = False, None
        app.device_key = AsyncMock()
        app.device_key.identity.return_value = {"name": "测试手机", "public_key": "fixture-public-key"}
        app.device_key.sign.return_value = "fixture-signature"
        return app

    def transport(self):
        transport = Mock()
        transport.token = ""
        def request(method, path, **kwargs):
            if path == "auth/device/challenge":
                return {"challenge": "a" * 64}
            if path == "auth/device/login":
                return {"token": TOKEN, "principal": {"id": "fixture", "nickname": "值班管理员"}}
            if path == "auth/device/claim":
                return {"request_id": "req", "poll_token": "poll", "expires_at": remote.time.time() + 90,
                        "comparison_code": "042568", "nickname": "值班管理员"}
            if path == "auth/device/status":
                return {"state": "approved", "nickname": "值班管理员"}
            if path == "status":
                return {"server": {"registered_users": 2}}
            return {}
        transport.request.side_effect = request
        return transport

    def verified(self, transport):
        wire = self.enterContext(patch("jimi_remote_transport.SecureAdminTransport"))
        wire.fetch_identity.return_value = {"certificate": "fixture"}
        wire.return_value = transport
        return wire

    async def test_unregistered_device_enters_only_code_and_waits_for_matching_comparison(self):
        import flet as ft
        app, transport = self.login_app(), self.transport()
        self.verified(transport)
        request = transport.request.side_effect
        enrolled = False
        def reply(method, path, **kwargs):
            nonlocal enrolled
            if path == "auth/device/challenge" and not enrolled:
                raise TransportError("未登记", status_code=403, code="DEVICE_NOT_ENROLLED")
            if path == "auth/device/status":
                controls = app._screen()[0].content.controls
                self.assertEqual(controls[0].content.value, "测试手机")
                self.assertEqual(controls[1].value, "管理员昵称 · 值班管理员")
                self.assertEqual(controls[3].content.value, "042568")
                self.assertEqual(app.pairing_code.value, "")
                self.assertFalse(app.connected)
                app.device_key.sign.assert_not_awaited()
                enrolled = True
            return request(method, path, **kwargs)
        transport.request.side_effect = reply
        await app.prepare_server()
        controls = app._screen()[0].content.controls
        self.assertEqual([c.label for c in controls if isinstance(c, ft.TextField)], ["六位配对码"])
        app.pairing_code.value = "123abc"
        await app.submit_code()
        self.assertEqual(transport.request.call_count, 1)
        app.pairing_code.value = "032175"
        with patch("asyncio.sleep", new=AsyncMock()):
            await app.submit_code()
        transport.request.assert_any_call("POST", "auth/device/claim", values={
            "code": "032175", "device_name": "测试手机", "public_key": "fixture-public-key"})
        app.device_key.sign.assert_awaited_once_with("JIMI-REMOTE-DEVICE-LOGIN-V1\n" + "a" * 64)
        self.assertTrue(app.connected)
        self.assertEqual(app.principal["nickname"], "值班管理员")

    async def test_registered_device_signs_in_once_and_manual_lock_survives_reconnect(self):
        app, transport = self.login_app(), self.transport()
        self.verified(transport)
        app.lock_pref = AsyncMock()
        app.lock_pref.get.return_value = False
        await asyncio.gather(app.prepare_server(), app.prepare_server())
        await app.disconnect()
        app.lock_pref.set.assert_awaited_with("remote.device.locked", True)
        await app.on_disconnect()
        await app.on_reconnect()
        self.assertFalse(app.connected)
        self.assertEqual(app._screen()[0].content.controls[-1].content, "继续使用此手机")
        app.device_key.sign.assert_awaited_once()
        app.device_key.forget.assert_not_awaited()
        await app.connect()
        self.assertTrue(app.connected)
        app.lock_pref.set.assert_awaited_with("remote.device.locked", False)

    async def test_direct_disconnection_reauthorizes_on_legacy_without_replaying_action(self):
        app, direct, legacy = self.login_app(), self.transport(), self.transport()
        app._server_route = ServerRoute(LEGACY_SERVER_URL)
        self.enterContext(patch("jimi_server_connection._probe_direct", return_value=True))
        wire = self.verified(direct)
        wire.side_effect = [direct, legacy]
        await app.connect()
        self.assertEqual(app.client.server_url, DIRECT_SERVER_URL)

        operation = "actions/announcement.save"
        request = direct.request.side_effect

        def fail_action(method, path, **kwargs):
            if path == operation:
                app._server_route.fallback(DIRECT_SERVER_URL)
                raise TransportError("上次操作结果暂时无法确认，请先核对结果。", code=DIRECT_ROUTE_LOST)
            return request(method, path, **kwargs)

        direct.request.side_effect = fail_action
        original_client = app.client
        self.assertFalse(await app._request(lambda: original_client.post(operation, {}), Mock()))
        self.assertTrue(app.connected)
        self.assertEqual(app.client.server_url, LEGACY_SERVER_URL)
        self.assertIn("核对结果", app.message)
        self.assertFalse(any(call.args[1] == operation for call in legacy.request.call_args_list))
        app.device_key.forget.assert_not_awaited()

    async def test_bad_attestation_or_missing_android_keystore_never_signs_or_pairs(self):
        app, transport = self.login_app(), self.transport()
        wire = self.verified(transport)
        wire.fetch_identity.side_effect = TransportError("未能验证服务器")
        await app.prepare_server()
        self.assertTrue(app.error)
        self.assertNotEqual(app.login_stage, "pair")
        app.device_key.sign.assert_not_awaited()
        wire.assert_not_called()
        wire.fetch_identity.side_effect = None
        app.device_key.identity.side_effect = RuntimeError("unsupported")
        await app.connect()
        self.assertIn("安卓", app.message)
        transport.request.assert_not_called()

    async def test_decline_and_expiry_do_not_attempt_login(self):
        for reply in ("rejected", "expired"):
            with self.subTest(reply=reply):
                app, transport = self.login_app(), self.transport()
                self.verified(transport)
                original = transport.request.side_effect
                transport.request.side_effect = lambda method, path, **kwargs: (
                    {"state": reply} if path == "auth/device/status" else original(method, path, **kwargs))
                app.login_stage = "pair"
                app.pairing_code.value = "123456"
                with patch("asyncio.sleep", new=AsyncMock()):
                    await app.submit_code()
                self.assertTrue(app.error)
                self.assertEqual(app.login_stage, "pair")
                app.device_key.sign.assert_not_awaited()
                self.assertIsNone(app.pairing)

    async def test_cancel_in_flight_poll_ignores_late_approval(self):
        app, transport = self.login_app(), self.transport()
        self.verified(transport)
        original = transport.request.side_effect
        polled, late = asyncio.Event(), asyncio.get_running_loop().create_future()
        def reply(method, path, **kwargs):
            if path == "auth/device/status":
                polled.set()
                return late
            return original(method, path, **kwargs)
        transport.request.side_effect = reply
        app.login_stage, app.pairing_code.value = "pair", "123456"
        with patch("asyncio.to_thread", new=self.deferred), patch("asyncio.sleep", new=AsyncMock()):
            task = asyncio.create_task(app.submit_code())
            await polled.wait()
            await app.cancel_pairing()
            late.set_result({"state": "approved"})
            await task
        self.assertFalse(app.connected)
        app.device_key.sign.assert_not_awaited()
        transport.request.assert_any_call("POST", "auth/device/cancel", values={"request_id": "req", "poll_token": "poll"})

    async def test_late_login_reply_revoked_after_disconnect(self):
        app, transport = self.login_app(), self.transport()
        self.verified(transport)
        original = transport.request.side_effect
        signed, late = asyncio.Event(), asyncio.get_running_loop().create_future()
        def reply(method, path, **kwargs):
            if path == "auth/device/login":
                signed.set()
                return late
            return original(method, path, **kwargs)
        transport.request.side_effect = reply
        with patch("asyncio.to_thread", new=self.deferred):
            task = asyncio.create_task(app.prepare_server())
            await signed.wait()
            await app.on_disconnect()
            late.set_result({"token": TOKEN, "principal": {"nickname": "fixture"}})
            await task
        self.assertFalse(app.connected)
        transport.request.assert_any_call("POST", "auth/logout", values={})
        transport.close.assert_called_once()

    async def test_unbind_requires_two_steps_and_acknowledgement_before_key_deletion(self):
        app = self.app()
        app.device_key = AsyncMock()
        app.device_key.identity.return_value = {"name": "fixture", "public_key": "fixture-key"}
        app._verified_certificate = AsyncMock(side_effect=TransportError("无法验证"))
        app.client.post.side_effect = remote.RemoteError("无法确认解绑")
        await app.confirm_unbind()
        app.client.post.assert_not_called()
        await app.page.show_dialog.call_args.args[0].actions[1].on_click(None)
        confirmation = app.page.show_dialog.call_args.args[0]
        await confirmation.actions[1].on_click(None)
        app.client.post.assert_not_called()
        confirmation.content.value = "解除绑定"
        await confirmation.actions[1].on_click(None)
        app.device_key.forget.assert_not_awaited()
        self.assertTrue(app.connected)
        app.client.post.side_effect = None
        app.client.transport = Mock()
        await app._unbind()
        app.device_key.forget.assert_awaited_once()
        self.assertFalse(app.connected)
        self.assertEqual(app.login_stage, "pair")

    async def test_late_unbind_does_not_unlock_a_different_sessions_pending_write(self):
        app = self.app()
        response = asyncio.get_running_loop().create_future()
        with patch("asyncio.to_thread", new=Mock(return_value=response)):
            task = asyncio.create_task(app._unbind())
            await asyncio.sleep(0)
            self.assertTrue(app.write_busy)
            app.context.change_session()
            app.client = Mock()
            app.write_busy = True
            response.set_result({})
            await task
        self.assertTrue(app.write_busy)
        self.assertTrue(app.connected)

    async def test_unbind_of_server_revoked_device_returns_to_pairing(self):
        app = self.app()
        app.device_key = AsyncMock()
        app.device_key.identity.return_value = {"name": "fixture", "public_key": "fixture-key"}
        app.client.transport = Mock()
        app.client.post.side_effect = remote.RemoteError("会话失效", status_code=401)
        probe = self.transport()
        self.verified(probe)
        probe.request.side_effect = TransportError("未绑定", status_code=403, code="DEVICE_NOT_ENROLLED")
        await app._unbind()
        app.device_key.forget.assert_awaited_once()
        self.assertFalse(app.connected)
        self.assertEqual(app.login_stage, "pair")

    async def test_audit_pages_require_manual_click_and_have_no_management_form(self):
        app = self.app("audit")
        app.level, app.selected = "directory", None
        app.client.get.return_value = {"items": [{"actor": "fixture", "event": "查看了服务器"}],
                                       "next_cursor": 11, "has_more": True}
        await app.load_directory()
        app.client.get.assert_called_once_with("audit", cursor=0, q="")
        self.assertFalse(app._can_manage())
        self.assertTrue(app.directory.has_more)
        self.assertEqual(len(app.directory.items), 1)

    async def test_publish_job_is_polled_before_list_refresh(self):
        app = self.app("updates")
        app.selected, app.level = None, "directory"
        app.choose_form({"id": "update.publish_url", "title": "发布更新", "fields": []})
        app.client.post.return_value = {"job": {"id": "fixture-job", "state": "running"}}
        app.client.get.side_effect = [{"job": {"id": "fixture-job", "state": "running"}},
                                      {"job": {"id": "fixture-job", "state": "done", "msg": "发布完成"}},
                                      {"items": [], "next_cursor": None, "has_more": False}]
        with patch("asyncio.sleep", new=AsyncMock()):
            await app.execute_form({}, confirmed=True)
        self.assertEqual(app.client.get.call_args_list[0].args[0], "manage/jobs/fixture-job")
        self.assertEqual(app.client.get.call_args_list[1].args[0], "manage/jobs/fixture-job")
        self.assertEqual(app.client.get.call_args_list[2].args[0], "sections/updates")
        self.assertFalse(app.write_busy)
        self.assertEqual(app.message, "发布完成")


if __name__ == "__main__":
    unittest.main()
