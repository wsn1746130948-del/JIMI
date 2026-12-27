# 测试阅读说明：本文件覆盖“UI组件独立更新与复用”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Signed, file-level UI updates using local ZIP fixtures, never an APK build.

The real publisher, client, boot transaction and skin parser are exercised.
All temporary keys, release slots and mock transport files stay on D:.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from unittest.mock import patch

import flet as ft
from cryptography.hazmat.primitives.asymmetric import rsa

from test_update_client import Fixture, REPOSITORY
import jimi_update_boot as boot
from jimi_update_protocol import canonical_json, sha256_file
from jimi_ui_skins import SkinRuntime


MODULES = (
    "jimi_ui_components.py", "jimi_ui_tokens.py",
    "jimi_ui_skins.py", "jimi_classic_ui.py",
)
CORE_MODULES = {
    "jimi_update_boot.py", "jimi_update_client.py", "jimi_update_protocol.py",
}
ENTRY = b"MARKER='unchanged entry'\n"
SKIN_PATH = "assets/skins/legacy.json"


def skin(color):
    return canonical_json({
        "schema": 1, "style": "legacy",
        "light": {"components": {"card": {
            "bgcolor": color, "border_radius": 19,
        }}},
        "dark": {},
    })


class UIComponentUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="jimi-ui-update-", dir=REPOSITORY.anchor)
        self.addCleanup(temp.cleanup)
        self.f = Fixture(temp.name, self.key)
        self.transfers = []
        self.transfer_history = []

        def measured_open(request, timeout=None):
            response = self.f.open(request, timeout)
            self.transfers.append((request.full_url, len(response.getvalue())))
            return response

        self.f.engine.opener = measured_open
        self.assets = {name: (REPOSITORY / name).read_bytes() for name in MODULES}
        for version in ("legacy", "new", "millennium", "liquid"):
            self.assets[f"assets/skins/{version}.json"] = canonical_json({
                "schema": 1, "style": version, "light": {}, "dark": {},
            })
        self.assets[SKIN_PATH] = skin("#DDEEFF")
        self.installed = self.f.make_apk("installed-fixture.apk", code=ENTRY, assets=self.assets)
        self.f.publisher.publish(self.installed, "baseline")
        self.runtime = self.f.engine.set_runtime(self.installed)
        self.installed_sha = sha256_file(self.installed)

    def publish_and_stage(self, name, assets, changed_path):
        apk = self.f.make_apk(name + ".apk", code=ENTRY, assets=assets)
        envelope = self.f.publisher.publish(apk, name)
        self.transfers.clear()
        checked = self.f.engine.fetch_manifest()
        manifest_bytes = sum(size for _, size in self.transfers)
        self.assertEqual(checked, envelope)
        self.assertTrue(self.f.engine.can_hot_update(checked["payload"]))
        self.f.calls.clear()
        self.transfers.clear()
        record = self.f.engine.stage_hot(checked)
        descriptors = {item["path"]: item for item in checked["payload"]["hot"]["files"]}
        changed_paths = [changed_path] if isinstance(changed_path, str) else changed_path
        manifest_url = self.f.engine.server_url + "/api/mobile_update/manifest"
        artifact_urls = [self.f.engine.server_url + descriptors[path]["url"] for path in changed_paths]
        self.assertCountEqual([url for url, _ in self.f.calls], [*artifact_urls, manifest_url])
        manifest_bytes += sum(size for url, size in self.transfers if url == manifest_url)
        artifact_bytes = sum(size for url, size in self.transfers if url != manifest_url)
        self.assertEqual(artifact_bytes, sum(descriptors[path]["wire_size"] for path in changed_paths))
        self.transfer_history.append({"release": name, "manifest_bytes": manifest_bytes,
                                      "artifact_bytes": artifact_bytes, "paths": changed_paths})
        self.assertTrue(self.f.engine.verify_slot(record))
        folder = self.f.engine.root / "releases" / record["slot"]
        self.assertEqual({path.relative_to(folder).as_posix()
                          for path in folder.rglob("*") if path.is_file()},
                         set(descriptors) | {"envelope.json"})
        self.assertTrue(CORE_MODULES.isdisjoint(descriptors))
        self.assertEqual((folder / "jimitalk_phone.py").read_bytes(), ENTRY)
        for path, data in assets.items():
            self.assertEqual((folder / path).read_bytes(), data, path)
        self.assertEqual(self.f.engine.state()["runtime"], self.runtime)
        self.assertEqual(sha256_file(self.installed), self.installed_sha)
        return record, folder, checked

    def confirm(self):
        with patch.object(boot, "_ENGINE", self.f.engine):
            self.assertEqual(boot.confirm_started(self.f.engine.root.parent), "更新已完成")
        self.assertNotIn("launched", self.f.engine.state())

    def test_skin_then_component_updates_each_download_only_the_changed_file(self):
        skin_assets = dict(self.assets, **{SKIN_PATH: skin("#91BCE8")})
        first, first_folder, first_manifest = self.publish_and_stage(
            "skin-only", skin_assets, SKIN_PATH)
        self.assertNotIn("active", self.f.engine.state())
        self.assertEqual(self.f.engine.state()["pending"], first)
        self.assertFalse(self.f.engine.is_current(first_manifest["payload"]))

        entry = boot.select_slot(self.f.engine, self.runtime)
        self.assertEqual(entry, first_folder / "jimitalk_phone.py")
        self.assertEqual(self.f.engine.state()["active"], first)
        self.assertTrue(self.f.engine.is_current(first_manifest["payload"]))
        skins = SkinRuntime(asset_resolver=lambda relative: str(entry.parent / "assets" / relative))
        content = ft.Text("retained content")
        surface = ft.Container(content=content, bgcolor="#FFFFFF")
        self.assertIs(skins.bind(surface, "card", version="legacy", dark=False), surface)
        self.assertEqual(surface.bgcolor, "#91BCE8")
        self.assertEqual(surface.border_radius, 19)
        self.assertIs(surface.content, content)
        self.confirm()

        module_assets = dict(skin_assets)
        module_assets["jimi_ui_components.py"] += b"\n# signed component-only fixture release\n"
        second, second_folder, second_manifest = self.publish_and_stage(
            "component-only", module_assets, "jimi_ui_components.py")
        # Staging a complete new snapshot must not mutate the mounted/active one.
        self.assertEqual(self.f.engine.state()["active"], first)
        self.assertEqual(self.f.engine.state()["pending"], second)
        self.assertEqual((first_folder / "jimi_ui_components.py").read_bytes(),
                         self.assets["jimi_ui_components.py"])
        self.assertEqual(skins.reload("legacy", False), [])
        self.assertIs(surface.content, content)
        self.assertEqual(surface.bgcolor, "#91BCE8")
        self.assertFalse(self.f.engine.is_current(second_manifest["payload"]))

        entry = boot.select_slot(self.f.engine, self.runtime)
        self.assertEqual(entry, second_folder / "jimitalk_phone.py")
        self.assertEqual(self.f.engine.state()["active"], second)
        self.assertTrue(self.f.engine.is_current(second_manifest["payload"]))
        self.confirm()

    def test_invalid_signed_skin_keeps_last_valid_surface_and_boot_can_roll_back(self):
        valid_assets = dict(self.assets, **{SKIN_PATH: skin("#8CB4DC")})
        valid, valid_folder, _ = self.publish_and_stage("valid-skin", valid_assets, SKIN_PATH)
        entry = boot.select_slot(self.f.engine, self.runtime)
        self.assertEqual(entry.parent, valid_folder)
        self.confirm()
        active_assets = [valid_folder / "assets"]
        skins = SkinRuntime(asset_resolver=lambda relative: str(active_assets[0] / relative))
        content = ft.Text("existing page")
        surface = skins.bind(ft.Container(content=content), "card", version="legacy", dark=False)
        self.assertEqual(surface.bgcolor, "#8CB4DC")

        invalid_assets = dict(valid_assets, **{SKIN_PATH: b'{"schema":1,"style":'})
        invalid, invalid_folder, _ = self.publish_and_stage("invalid-skin", invalid_assets, SKIN_PATH)
        # A valid signature authenticates bytes, not the data-only skin schema.
        self.assertEqual(self.f.engine.state()["active"], valid)
        self.assertEqual(skins.reload("legacy", False), [])
        self.assertEqual(skins.last_error, "")
        entry = boot.select_slot(self.f.engine, self.runtime)
        self.assertEqual(entry.parent, invalid_folder)
        active_assets[0] = entry.parent / "assets"
        self.assertEqual(skins.reload("legacy", False), [])
        self.assertTrue(skins.last_error)
        self.assertEqual(surface.bgcolor, "#8CB4DC")
        self.assertIs(surface.content, content)
        self.assertTrue(self.f.engine.verify_slot(invalid))

        # Model an unconfirmed startup, not an automatic rollback on parser error.
        # The existing immutable boot transaction restores the previous slot.
        restored = boot.select_slot(self.f.engine, self.runtime)
        self.assertEqual(restored.parent, valid_folder)
        self.assertEqual(self.f.engine.state()["active"], valid)
        self.assertEqual(self.f.engine.state()["notice"], "rollback")
        self.assertIn(invalid["slot"], self.f.engine.state()["failed_release_ids"])
        active_assets[0] = restored.parent / "assets"
        self.assertEqual(skins.reload("legacy", False), [])
        self.assertEqual(skins.last_error, "")
        self.assertIs(surface.content, content)

    def test_classic_icon_update_downloads_config_and_art_then_only_changed_art(self):
        artwork_path = "assets/skins/classic-search.svg"
        icon_config = json.loads(self.assets[SKIN_PATH])
        icon_config["light"]["icons"] = {"SEARCH": "skins/classic-search.svg"}
        artwork = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M1 1L20 20"/></svg>'
        assets = dict(self.assets, **{SKIN_PATH: canonical_json(icon_config), artwork_path: artwork})
        first, folder, _ = self.publish_and_stage("classic-icon", assets, [SKIN_PATH, artwork_path])
        entry = boot.select_slot(self.f.engine, self.runtime)
        self.assertEqual(entry.parent, folder)
        runtime = SkinRuntime(lambda path: str(folder / "assets" / path))
        original = ft.Icon(ft.Icons.SEARCH, color="#6688AA", size=24)
        replaced = runtime.icon(original, version="legacy", dark=False)
        self.assertIsInstance(replaced, ft.Image)
        self.assertEqual(replaced.src, str((folder / artwork_path).resolve()))
        self.assertEqual(replaced.color, original.color)
        self.assertIs(runtime.icon(original, version="new", dark=False), original)
        self.confirm()

        changed_art = dict(assets, **{artwork_path: artwork.replace(b"L20 20", b"L18 20")})
        second, second_folder, _ = self.publish_and_stage("classic-icon-art-only", changed_art, artwork_path)
        self.assertEqual(self.f.engine.state()["active"], first)
        self.assertEqual((folder / artwork_path).read_bytes(), artwork)
        self.assertEqual(boot.select_slot(self.f.engine, self.runtime).parent, second_folder)
        self.confirm()

        # Removing the mapping restores the native Icon on the next launch.
        removed = dict(changed_art, **{SKIN_PATH: self.assets[SKIN_PATH]})
        # This exact default config already exists in the installed bundle.
        _, restored_folder, _ = self.publish_and_stage("classic-icon-restore", removed, [])
        self.assertEqual(self.f.engine.state()["active"], second)
        self.assertEqual(boot.select_slot(self.f.engine, self.runtime).parent, restored_folder)
        restored = SkinRuntime(lambda path: str(restored_folder / "assets" / path))
        self.assertIs(restored.icon(original, version="legacy", dark=False), original)
        self.confirm()


if __name__ == "__main__":
    unittest.main()
