# 测试阅读说明：本文件覆盖“离线功能包格式、下载、安装与运行入口”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Real signed catalog and public ZIP endpoints, connected to a local phone store."""
import asyncio
import io
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
import unittest
from unittest.mock import AsyncMock, patch

import test_functions_publication as publication
import test_ui_versions as mobile
from jimi_functions_client import FunctionLibrary


class FunctionLibraryTests(unittest.TestCase):
    setUpClass = classmethod(publication.FeaturePublicationTests.setUpClass.__func__)
    setUp = publication.FeaturePublicationTests.setUp
    pack = publication.FeaturePublicationTests.pack

    def phone(self):
        def fetch(req, **kwargs):
            with self.client.get(urlsplit(req.full_url).path) as response:
                self.assertEqual(response.status_code, 200)
                return io.BytesIO(response.data)
        return FunctionLibrary(self.root / "phone", "1" * 64, "http://localhost", self.public,
                               opener=SimpleNamespace(open=fetch))

    def refresh(self, phone):
        phone.apply_catalog(self.client.get("/api/functions/catalog").json["catalog"])

    def test_install_reorder_hide_reopen_offline_repair_and_uninstall(self):
        phone = self.phone()
        for identifier in ["calc", "clock"]:
            self.publisher.publish(self.pack(identifier))
        self.refresh(phone)
        for identifier in ["calc", "clock"]:
            phone.install(identifier)
        phone.reorder(["clock", "calc"])
        phone.remove("calc")
        reopened = self.phone()
        self.assertEqual([r["id"] for r in reopened.installed()], ["clock"])
        reopened.add("calc")
        self.assertEqual([r["id"] for r in reopened.installed()], ["clock", "calc"])
        original = Path(reopened.opening("calc")["root"])
        (original / "index.html").write_bytes(b"broken")
        with self.assertRaises(ValueError):
            reopened.opening("calc")
        reopened.install("calc")
        self.assertEqual(reopened.opening("calc")["entry"], "index.html")
        self.publisher.publish(self.pack("calc", version="1.1.0"))
        self.refresh(reopened)
        reopened.install("calc")
        self.assertFalse(original.exists())
        current = Path(reopened.opening("calc")["root"])
        reopened.remove("calc", uninstall=True)
        self.assertFalse(current.exists())
        self.assertEqual([r["id"] for r in reopened.installed()], ["clock"])

    def test_invalid_update_preserves_the_last_usable_offline_version(self):
        phone = self.phone()
        self.publisher.publish(self.pack("clock"))
        self.refresh(phone)
        phone.install("clock")
        before = phone.opening("clock")
        self.publisher.publish(self.pack("clock", version="2.0.0"))
        self.refresh(phone)
        phone.opener = SimpleNamespace(open=lambda *args, **kwargs: io.BytesIO(b"corrupt"))
        with self.assertRaises(ValueError):
            phone.install("clock")
        self.assertEqual(before, self.phone().opening("clock"))

    def test_cover_downloads_with_signed_function_and_survives_offline_reopen(self):
        from PIL import Image
        cover = self.root / "cover.png"
        Image.new("RGB", (32, 24), (30, 100, 220)).save(cover)
        published = self.publisher.publish(self.pack("calc"), cover=cover)
        phone = self.phone()
        self.refresh(phone)
        remote = phone.cover_source(phone.catalog[0])
        self.assertEqual(remote, "http://localhost/api/functions/cover/" + published["sha256"])
        with self.client.get(urlsplit(remote).path) as response:
            self.assertEqual(response.status_code, 200)
        phone.install("calc")
        installed = phone.installed()[0]
        local = phone.cover_source(installed)
        self.assertEqual(local, installed["icon"])
        self.assertTrue(Path(local).is_file())
        reopened = self.phone()
        with patch.object(reopened.opener, "open", side_effect=AssertionError("offline")):
            self.assertEqual(reopened.cover_source(reopened.installed()[0]), local)
            self.assertEqual(reopened.opening("calc")["entry"], "index.html")
        # A newly published cover must not display the old installed thumbnail.
        Image.new("RGB", (32, 24), (220, 100, 30)).save(cover)
        changed = self.publisher.publish(self.pack("calc", version="1.1.0"), cover=cover)
        self.refresh(reopened)
        self.assertEqual(reopened.cover_source(reopened.catalog[0]),
                         "http://localhost/api/functions/cover/" + changed["sha256"])
        reopened.install("calc")
        self.assertFalse(Path(local).exists())
        self.assertTrue(Path(reopened.cover_source(reopened.installed()[0])).is_file())


class FunctionManagementTests(unittest.TestCase):
    setUp = mobile.UIVersionTests.setUp
    make_ui = mobile.UIVersionTests.make_ui

    def test_each_flutter_theme_embeds_grid_inside_the_search_page_animation(self):
        for style in ("legacy", "new", "millennium", "liquid"):
            with self.subTest(style=style):
                ui = self.make_ui(style)
                ui._functions_grid_ready = True
                view = ui._primary_view("search")
                self.assertEqual(view._c, "JimiFunctionsScene")
                children = ui.search_result_host.content.controls
                self.assertIn(ui.announcement_text, list(mobile.walk(children[0])))
                self.assertTrue(any(getattr(c, "_c", "") == "JimiFunctionsGrid"
                                    for c in mobile.walk(children[1])))
                self.assertGreaterEqual(ui.search_result_host.content.spacing, 12)
                self.assertNotIn("管理", mobile.labels(children[1]))
                mine = ui.build_mine_page()
                self.assertEqual(mobile.labels(mine).count("功能管理"), 1)

    def test_leaving_search_results_restores_announcement_and_functions_home(self):
        import flet as ft
        ui = self.make_ui("liquid")
        ui._functions_grid_ready = True
        ui.show_primary("search", animate=False)
        home = ui._search_home_list
        self.assertIsNotNone(home)
        self.assertIs(ui.search_result_host.content, home)
        self.assertIn(ui.announcement_text, list(mobile.walk(home)))
        # 模拟搜索结果覆盖首页：必须能还原，而不是要重启应用。
        ui.search_result_host.content = ft.Container()
        self.assertTrue(ui.restore_search_home())
        self.assertIs(ui.search_result_host.content, home)
        self.assertFalse(ui.restore_search_home())

    def test_entry_and_catalog_error_work_offline(self):
        ui = self.make_ui("new")
        ui._functions_grid_ready = True
        panel = ui._functions.panel()
        self.assertTrue(any(getattr(c, "_c", "") == "JimiFunctionsGrid" for c in mobile.walk(panel)))
        with patch.object(ui, "call_api", AsyncMock(side_effect=OSError("offline"))):
            ui._functions.open_management()
            entry = ui._secondary_stack[-1]
            self.assertEqual(entry["kind"], "functions")
            handler, args, kwargs = ui.page.scheduled[-1]
            asyncio.run(handler(*args, **kwargs))
            self.assertTrue(any("offline" in str(getattr(c, "value", "")) for c in mobile.walk(entry["body"])))
