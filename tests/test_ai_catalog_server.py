# 测试阅读说明：本文件覆盖“服务端AI模型目录发布”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Multiple published AI choices through isolated server functions and UI callbacks."""

import copy
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_ai_provider_server import isolated_server, profile


class AICatalogServerTests(unittest.TestCase):
    def setUp(self):
        self.server, self.files, self.databases, self.client = isolated_server()
        guard = patch("urllib.request.urlopen", side_effect=AssertionError("No live AI requests"))
        guard.start()
        self.addCleanup(guard.stop)
        self.first = dict(profile("fast", "offline-fast-key"), name="快速模型")
        self.second = dict(profile("deep", "offline-deep-key"), name="深度模型")
        self.backup = dict(profile("backup", "never-published-key", "zhipu"), name="备用服务")
        for item in (self.first, self.second, self.backup):
            self.server["save_ai_service_profile"](item)

    def publish(self, identifiers=None, **kwargs):
        return self.server["publish_ai_services"](["fast", "deep"] if identifiers is None else identifiers, **kwargs)

    def published(self):
        return self.server["load_ai_service_store"]()["published"]

    def test_only_checked_services_and_their_display_names_are_published(self):
        release = self.publish()
        response = self.client.get("/api/ai_config", query_string={"schema": "2"})
        self.assertEqual(response.json["config"], release)
        self.assertEqual(release["schema"], 2)
        self.assertEqual([item["name"] for item in release["profiles"]], ["快速模型", "深度模型"])
        self.assertNotIn("never-published-key", response.get_data(as_text=True))
        unchanged = self.client.get("/api/ai_config", query_string={"schema": "2", "revision": release["revision"]})
        self.assertFalse(unchanged.json["updated"])
        self.assertNotIn("api_key", unchanged.get_data(as_text=True))
        self.assertIn("no-store", unchanged.headers["Cache-Control"])

    def test_drafts_are_isolated_and_identical_publication_is_idempotent(self):
        first = self.publish()
        self.assertEqual(self.publish(), first)
        self.server["save_ai_service_profile"](dict(self.second, name="深度模型新版", api_key="rotated-key"))
        self.assertEqual(self.published(), first)
        newer = self.publish()
        self.assertNotEqual(newer["revision"], first["revision"])
        self.assertEqual(newer["profiles"][1]["name"], "深度模型新版")
        self.assertEqual(newer["profiles"][1]["api_key"], "rotated-key")
        self.assertEqual(first["profiles"][1]["api_key"], "offline-deep-key")

    def test_order_and_default_are_validated_without_mutating_previous_release(self):
        release = self.publish(default_id="deep")
        reordered = self.publish(["deep", "fast"])
        self.assertEqual(reordered["default_id"], "deep")
        self.assertEqual([item["id"] for item in reordered["profiles"]], ["deep", "fast"])
        for identifiers, options in ((["missing"], {}), (["fast", "fast"], {}),
                                     (["fast"], {"default_id": "deep"}), (None, {})):
            with self.subTest(identifiers=identifiers, options=options):
                saved = copy.deepcopy(self.files)
                with self.assertRaises(ValueError):
                    self.server["publish_ai_services"](identifiers, **options)
                self.assertEqual(self.files, saved)
        self.assertEqual(release["default_id"], "deep")

    def test_legacy_projection_has_distinct_revision_so_upgrade_fetches_catalog(self):
        release = self.publish(default_id="deep")
        legacy = self.client.get("/api/ai_config").json["config"]
        self.assertEqual(legacy["schema"], 1)
        self.assertEqual(legacy["profile"], self.second)
        self.assertEqual(legacy["revision"], release["revision"] + ":legacy")
        same = self.client.get("/api/ai_config", query_string={"revision": legacy["revision"]})
        self.assertFalse(same.json["updated"])
        upgraded = self.client.get("/api/ai_config", query_string={"schema": "2", "revision": legacy["revision"]})
        self.assertTrue(upgraded.json["updated"])
        self.assertEqual(upgraded.json["config"], release)

    def test_legacy_single_release_remains_readable_without_data_migration(self):
        release = self.server["publish_ai_service"]("fast")
        saved = copy.deepcopy(self.files)
        response = self.client.get("/api/ai_config", query_string={"schema": "2"})
        self.assertEqual(response.json["config"], release)
        self.assertEqual(response.json["config"]["schema"], 1)
        self.assertEqual(self.files, saved)

    def test_delete_published_default_removes_key_and_preserves_other_published_snapshots(self):
        release = self.publish()
        self.server["save_ai_service_profile"](dict(self.second, api_key="unpublished-replacement"))
        self.server["delete_ai_service"]("fast")
        current = self.published()
        self.assertNotEqual(current["revision"], release["revision"])
        self.assertEqual(current["default_id"], "deep")
        self.assertEqual(current["profiles"], [self.second])
        response = self.client.get("/api/ai_config", query_string={"schema": "2"})
        self.assertNotIn("offline-fast-key", response.get_data(as_text=True))
        self.assertNotIn("unpublished-replacement", response.get_data(as_text=True))
        self.server["delete_ai_service"]("backup")
        self.assertEqual(self.published(), current)

    def test_empty_catalog_disables_ai_without_reactivating_bundled_credentials(self):
        self.publish()
        empty = self.publish([])
        self.assertEqual(empty["profiles"], [])
        self.assertEqual(empty["default_id"], "")
        response = self.client.get("/api/ai_config", query_string={"schema": "2"})
        self.assertTrue(response.json["configured"])
        self.assertEqual(response.json["config"], empty)
        self.assertFalse(self.client.get("/api/ai_config").json["configured"])
        search = self.client.post("/api/ai/search", json={"query": "不应发送"})
        group = self.client.post("/api/group_ai_ask", json={"requester": "fixture", "group_id": "group",
                                                          "prompt": "@小基米 不应发送"})
        self.assertEqual(search.status_code, 503)
        self.assertEqual(group.status_code, 503)
        self.server["create_zhipu_client"].assert_not_called()
        self.assertEqual(self.databases["chats"], {})

    def test_failed_publication_does_not_change_stored_release(self):
        self.publish()
        original = copy.deepcopy(self.files)
        with patch.dict(self.server, {"save_db": Mock(side_effect=OSError("storage unavailable"))}):
            with self.assertRaises(OSError):
                self.publish(["deep"])
        self.assertEqual(self.files, original)


class AICatalogAdminTests(unittest.TestCase):
    def test_checkboxes_survive_editing_and_each_row_can_delete_a_service(self):
        server, _, _, _ = isolated_server()
        widgets = []

        class Widget:
            def __init__(self, kind, *args, **options):
                self.kind, self.options = kind, dict(options)
                self.value = options.get("value", (options.get("values") or [""])[0])
                self.children, self.destroyed = [], False
                self.parent = args[0] if args else None
                if hasattr(self.parent, "children"):
                    self.parent.children.append(self)
                widgets.append(self)

            def pack(self, **kwargs): pass
            def grid(self, **kwargs): pass
            def grid_columnconfigure(self, *args, **kwargs): pass
            def configure(self, **options): self.options.update(options)
            def set(self, value): self.value = value
            def get(self): return self.value
            def delete(self, *args): self.value = ""
            def insert(self, index, value): self.value = str(value)
            def winfo_children(self): return [child for child in self.children if not child.destroyed]
            def destroy(self):
                self.destroyed = True
                for child in self.children:
                    child.destroy()

        kinds = ("CTkScrollableFrame", "CTkLabel", "CTkFrame", "CTkOptionMenu", "CTkEntry",
                 "CTkSwitch", "CTkButton", "CTkCheckBox", "BooleanVar")
        server["customtkinter"] = SimpleNamespace(**{
            kind: (lambda *args, kind=kind, **kwargs: Widget(kind, *args, **kwargs)) for kind in kinds})
        server["messagebox"] = Mock()
        server["messagebox"].askyesno.return_value = True
        server["build_ai_services_tab"](object())
        default_row = next(item.parent for item in widgets
                           if item.kind == "CTkLabel" and item.options.get("text") == "群助手默认模型")
        default_picker = next(item for item in default_row.children if item.kind == "CTkOptionMenu")
        self.assertEqual(default_picker.options["state"], "disabled")

        def widget(kind, text):
            return next(item for item in reversed(widgets)
                        if item.kind == kind and item.options.get("text") == text and not item.destroyed)

        def click(text):
            widget("CTkButton", text).options["command"]()

        name, _, _, api_key = [item for item in widgets if item.kind == "CTkEntry"]
        self.assertEqual(api_key.options["show"], "•")
        name.set("快速模型")
        api_key.set("offline-fast-key")
        click("保存服务")
        widget("CTkCheckBox", "快速模型").options["variable"].set(True)
        click("新增服务")
        name.set("深度模型")
        api_key.set("offline-deep-key")
        click("保存服务")
        self.assertTrue(widget("CTkCheckBox", "快速模型").options["variable"].get())
        widget("CTkCheckBox", "深度模型").options["variable"].set(True)
        click("发布勾选服务")
        self.assertEqual([item["name"] for item in server["load_ai_service_store"]()["published"]["profiles"]],
                         ["快速模型", "深度模型"])
        initial = server["load_ai_service_store"]()["published"]
        self.assertEqual(initial["default_id"], initial["profiles"][0]["id"])
        default_picker.set("2. 深度模型")
        default_picker.options["command"]("2. 深度模型")
        # Selecting is only a draft until the administrator explicitly publishes.
        self.assertEqual(server["load_ai_service_store"]()["published"], initial)
        click("发布勾选服务")
        active = server["get_published_ai_profile"]()
        self.assertEqual(active["name"], "深度模型")
        self.assertTrue(any("群助手当前使用：深度模型" in item.options.get("text", "")
                            for item in widgets if item.kind == "CTkLabel"))

        fast_row = widget("CTkCheckBox", "快速模型").parent
        next(item for item in fast_row.children if item.options.get("text") == "编辑").options["command"]()
        name.set("快速模型新版")
        click("保存服务")
        self.assertTrue(widget("CTkCheckBox", "深度模型").options["variable"].get())
        self.assertEqual(default_picker.get(), "2. 深度模型")
        click("发布勾选服务")
        self.assertEqual(server["get_published_ai_profile"]()["name"], "深度模型")
        deep_row = widget("CTkCheckBox", "深度模型").parent
        next(item for item in deep_row.children if item.options.get("text") == "删除").options["command"]()
        current = server["load_ai_service_store"]()
        self.assertEqual([item["name"] for item in current["profiles"]], ["快速模型新版"])
        self.assertEqual([item["name"] for item in current["published"]["profiles"]], ["快速模型新版"])
        self.assertEqual(default_picker.get(), "1. 快速模型新版")
        self.assertEqual(server["get_published_ai_profile"]()["name"], "快速模型新版")
        widget("CTkCheckBox", "快速模型新版").options["variable"].set(False)
        widget("CTkCheckBox", "快速模型新版").options["command"]()
        self.assertEqual(default_picker.options["state"], "disabled")
        click("发布勾选服务")
        self.assertEqual(server["load_ai_service_store"]()["published"]["profiles"], [])
        server["messagebox"].showerror.assert_not_called()
        for item in widgets:
            if item.kind == "CTkLabel":
                self.assertNotIn("offline-fast-key", item.options.get("text", ""))
                self.assertNotIn("offline-deep-key", item.options.get("text", ""))


if __name__ == "__main__":
    unittest.main()
