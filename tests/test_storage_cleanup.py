# 测试阅读说明：本文件覆盖“缓存识别、保留规则和实际删除”的回归场景。
# 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
# 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
# 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

"""Storage tests use disposable D-drive fixtures only, never real app data."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
import jimi_storage_cleanup as cleanup
from unittest.mock import Mock, patch

from jimi_storage_cleanup import StorageCleaner, maintain_storage, protect_cache_path


class CacheLeaseTests(unittest.TestCase):
    def test_large_gallery_sweeps_once_per_interval_and_preserves_renewal(self):
        class Leases(dict):
            scans = 0
            def items(self):
                self.scans += 1
                return super().items()

        leases = Leases({str(i): 101 for i in range(4100)})
        with patch.object(cleanup, "_leases", leases), patch.object(cleanup, "_next_lease_sweep", 0), \
             patch.object(cleanup.time, "monotonic", return_value=100) as clock:
            for i in range(50):
                protect_cache_path(f"avatar-{i}", seconds=300)
            self.assertEqual(leases.scans, 1)
            clock.return_value = 162
            protect_cache_path("avatar-0", seconds=10)
            self.assertEqual(leases.scans, 2)
            self.assertEqual(len(leases), 50)
            self.assertEqual(leases[os.path.abspath("avatar-0")], 172)


class StorageCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent,
                                                prefix="storage-cleanup-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "data"
        self.root.mkdir()
        self.cache = Path(self.temp.name) / "cache"
        self.cache.mkdir()
        self.base = "http://127.0.0.1:1"
        self.scope = hashlib.sha256((self.base + "\n13800000000").encode()).hexdigest()
        self.settings = {"server_url": self.base, "phone": "13800000000"}
        self.write_json("settings.json", self.settings)

    def write_json(self, name, value):
        (self.root / name).write_text(json.dumps(value), encoding="utf-8")

    def file(self, name, data=b"disposable", *, root=None, age=2 * 86400):
        path = (root or self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        timestamp = time.time() - age
        os.utime(path, (timestamp, timestamp))
        return path

    def media(self, url, scope=None):
        return self.file(f"chat_media/{scope or self.scope}/{hashlib.sha256(url.encode()).hexdigest()}.img")

    def record(self, value, scope=None, name="chat:friend"):
        db = sqlite3.connect(self.root / "chat_cache.sqlite3")
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS cache (scope TEXT, name TEXT, payload TEXT)")
            db.execute("INSERT INTO cache VALUES (?,?,?)", (scope or self.scope, name, json.dumps(value)))
        db.close()

    def cleaner(self, **kwargs):
        return StorageCleaner(self.root, cache_roots=[self.cache], **kwargs)

    def test_orphans_removed_but_data_and_referenced_images_preserved(self):
        photo_url = self.base + "/api/media/chat.jpg"
        photo = self.media(photo_url)
        orphan = self.media(self.base + "/api/media/old.jpg")
        outgoing = self.file(f"outgoing_images/{self.scope}/{'a' * 32}.img")
        failed = self.file(f"outgoing_images/{self.scope}/{'b' * 32}.img")
        self.record({"messages": [{"media_url": "/api/media/chat.jpg"},
                                  {"_local_image": str(failed), "_send_state": "failed"}]})
        self.write_json("search_history.json", [{"query": "keep"}])
        self.write_json("favorites.json", {})
        for name in ("policies/policy.json", "announcements/notice.json", "unknown.txt"):
            self.file(name)
        originals = {path: path.read_bytes() for path in self.root.rglob("*")
                     if path.is_file() and path not in (orphan, outgoing)}
        result = self.cleaner().clean()
        self.assertEqual(result.deleted_files, 2)
        self.assertEqual(result.reclaimed_bytes, len(b"disposable") * 2)
        self.assertFalse(orphan.exists())
        self.assertFalse(outgoing.exists())
        self.assertTrue(photo.exists())
        for path, data in originals.items():
            self.assertEqual(path.read_bytes(), data)

    def test_attachment_orphans_removed_but_failed_sends_and_referenced_downloads_kept(self):
        url = self.base + "/api/chat_attachment/" + "a" * 48
        downloaded = self.file(f"chat_media/{self.scope}/{hashlib.sha256(url.encode()).hexdigest()}.wav")
        orphan = self.file(f"chat_media/{self.scope}/{'b' * 64}.mp4")
        sent = self.file(f"outgoing_media/{self.scope}/{'c' * 32}.pdf")
        failed = self.file(f"outgoing_media/{self.scope}/{'d' * 32}.wav")
        self.record({"messages": [{"type": "audio", "media_url": url},
            {"_local_attachment": str(failed), "_send_state": "failed"}]})
        result = self.cleaner(manual=False).clean()
        self.assertEqual(result.deleted_files, 2)
        self.assertTrue(downloaded.exists())
        self.assertTrue(failed.exists())
        self.assertFalse(orphan.exists())
        self.assertFalse(sent.exists())

    def test_old_download_partials_are_cleaned_in_protected_scopes(self):
        digest = "b" * 64
        prefix = f"chat_media/{self.scope}/{digest}"
        old = self.file(prefix + ".partial")
        orphan = self.file(prefix + "-" + "a" * 32 + ".partial")
        fresh = self.file(prefix + "-" + "c" * 32 + ".partial", age=120)
        leased = self.file(prefix + "-" + "d" * 32 + ".partial")
        complete = self.file(prefix + ".wav")
        protect_cache_path(leased)
        result = self.cleaner(protected_media_scopes=(self.scope,)).clean()
        self.assertEqual(result.deleted_files, 2)
        self.assertFalse(old.exists() or orphan.exists())
        self.assertTrue(fresh.exists() and leased.exists() and complete.exists())

    def test_manual_cleanup_removes_redownloadable_audio_without_removing_photos(self):
        audio_url = self.base + "/api/chat_attachment/" + "e" * 48
        audio = self.file(f"chat_media/{self.scope}/{hashlib.sha256(audio_url.encode()).hexdigest()}.wav")
        photo_url = self.base + "/api/media/keep.png"
        photo = self.media(photo_url)
        self.record({"messages": [{"type": "audio", "media_url": audio_url},
                                  {"type": "image", "media_url": photo_url}]})
        self.assertEqual(self.cleaner().clean().deleted_files, 1)
        self.assertFalse(audio.exists())
        self.assertTrue(photo.exists())

    def test_favorites_other_accounts_and_unknown_relative_scope_are_kept(self):
        scope = "d" * 64
        favorite = self.media(self.base + "/api/media/favorite.png")
        unknown = self.media("http://other.invalid/api/media/old.jpg", scope)
        self.write_json("favorites.json", {self.scope: [{"payload": {
            "message": {"media_url": "/api/media/favorite.png"}}}]})
        self.record({"avatar": "/api/media/old.jpg"}, scope)
        self.cleaner().clean()
        self.assertTrue(favorite.exists())
        self.assertTrue(unknown.exists())

    def test_downloaded_chat_images_need_explicit_manual_account_scoped_choice(self):
        url = self.base + "/api/media/offline.jpg"
        photo = self.media(url)
        self.record({"messages": [{"type": "image", "media_url": url}]})
        before = (self.root / "chat_cache.sqlite3").read_bytes()
        for kwargs in ({}, {"clear_downloaded_chat_media": True},
                       {"clear_downloaded_chat_media": True, "downloaded_media_scope": "f" * 64},
                       {"clear_downloaded_chat_media": True, "downloaded_media_scope": self.scope,
                        "manual": False}):
            self.assertEqual(self.cleaner(**kwargs).clean().deleted_files, 0)
            self.assertTrue(photo.exists())
        result = self.cleaner(clear_downloaded_chat_media=True,
                              downloaded_media_scope=self.scope).clean()
        self.assertFalse(photo.exists())
        self.assertEqual(result.deleted_files, 1)
        self.assertEqual(result.reclaimed_bytes, len(b"disposable"))
        self.assertEqual((self.root / "chat_cache.sqlite3").read_bytes(), before)

    def test_explicit_download_removal_preserves_favorites_local_sources_and_other_accounts(self):
        other_scope = "d" * 64
        urls = {name: self.base + "/api/media/" + name + ".jpg" for name in (
            "favorite", "local", "current", "leased", "other", "contacts", "remove")}
        photos = {name: self.media(url, other_scope if name == "other" else None)
                  for name, url in urls.items()}
        self.write_json("favorites.json", {self.scope: [{"payload": {"media_url": urls["favorite"]}}]})
        messages = [{"type": "image", "media_url": url} for name, url in urls.items()
                    if name not in {"other", "contacts"}]
        messages[1]["_local_image"] = str(photos["local"])
        self.record({"messages": messages})
        self.record({"messages": [{"type": "image", "media_url": urls["other"]}]}, other_scope)
        self.record({"friends": [{"avatar": urls["contacts"]}]}, name="contacts")
        protect_cache_path(photos["leased"])
        result = self.cleaner(clear_downloaded_chat_media=True, downloaded_media_scope=self.scope,
                              protected_paths=[photos["current"]]).clean()
        self.assertEqual(result.deleted_files, 1)
        self.assertFalse(photos["remove"].exists())
        self.assertTrue(all(photo.exists() for name, photo in photos.items() if name != "remove"))

    def test_scoped_histories_protect_media_and_corruption_fails_closed(self):
        photo = self.media(self.base + "/api/media/in-history.jpg")
        orphan = self.media(self.base + "/orphan.jpg")
        directory = self.root / "search_history"
        directory.mkdir()
        history = directory / (self.scope + ".json")
        history.write_text(json.dumps([{"image": str(photo)}]), encoding="utf-8")
        self.cleaner().clean()
        self.assertTrue(photo.exists())
        self.assertFalse(orphan.exists())
        orphan = self.media(self.base + "/orphan.jpg")
        history.write_text("broken", encoding="utf-8")
        self.assertGreater(self.cleaner().clean().skipped_files, 0)
        self.assertTrue(orphan.exists())

    def test_scoped_history_change_after_plan_preserves_candidates(self):
        photo = self.media(self.base + "/api/media/race.jpg")
        directory = self.root / "search_history"
        directory.mkdir()
        history = directory / (self.scope + ".json")
        history.write_text("[]", encoding="utf-8")
        cleaner = self.cleaner()
        original = cleaner._plan

        def plan():
            result = original()
            history.write_text(json.dumps([{"image": str(photo)}]), encoding="utf-8")
            return result

        with patch.object(cleaner, "_plan", side_effect=plan):
            self.assertEqual(cleaner.clean().skipped_files, 1)
        self.assertTrue(photo.exists())

    def test_unsaved_account_scope_survives_logout_and_explicit_download_cleanup(self):
        photo = self.media(self.base + "/api/media/unsaved.png")
        self.settings.update(server_url="https://new-server.invalid", phone="13911111111")
        self.write_json("settings.json", self.settings)
        for manual in (True, False):
            with self.subTest(manual=manual):
                orphan = self.media(self.base + f"/orphan-{manual}.png", "f" * 64)
                result = self.cleaner(protected_media_scopes=[self.scope], manual=manual,
                                      clear_downloaded_chat_media=True,
                                      downloaded_media_scope=self.scope).clean()
                self.assertTrue(photo.exists())
                self.assertFalse(orphan.exists())
                self.assertEqual(result.deleted_files, 1)

    def test_all_configured_wallpapers_including_disabled_are_kept(self):
        active = self.file(f"wallpapers/{self.scope}/{'a' * 64}.jpg")
        disabled = self.file(f"wallpapers/{'e' * 64}/{'b' * 64}.png")
        unused = self.file(f"wallpapers/{self.scope}/{'c' * 64}.webp")
        self.settings["wallpapers"] = {self.scope: {"app": {"path": str(active), "enabled": True}},
            "e" * 64: {"friends": {"friend": {"path": str(disabled), "enabled": False}}}}
        self.write_json("settings.json", self.settings)
        self.cleaner().clean()
        self.assertTrue(active.exists())
        self.assertTrue(disabled.exists())
        self.assertFalse(unused.exists())

    def test_media_url_whitespace_matches_client_normalization(self):
        relative = self.media(self.base + "/api/media/relative.png")
        absolute = self.media(self.base + "/api/media/absolute.png")
        self.record({"messages": [{"media_url": "  /api/media/relative.png  "},
                                  {"media_url": "  " + self.base + "/api/media/absolute.png  "}]})
        self.cleaner().clean()
        self.assertTrue(relative.exists())
        self.assertTrue(absolute.exists())

    def test_old_picker_copies_and_crashed_install_snapshots_only(self):
        doomed = [self.file("file_picker/1234567890000/photo.jpg", root=self.cache),
                  self.file("IMAGE_20261016_160000_1234.jpeg", root=self.cache),
                  self.file("jimi-update-1234.apk", root=self.cache)]
        keep = [self.file("file_picker/unknown/photo.jpg", root=self.cache),
                self.file("runtime/python.so", root=self.cache),
                self.file("user.log", root=self.cache),
                self.file("download.apk", root=self.cache),
                self.file("IMAGE_20261016_160000_new.png", root=self.cache, age=5)]
        result = self.cleaner().clean()
        self.assertEqual(result.deleted_files, 3)
        self.assertTrue(all(not path.exists() for path in doomed))
        self.assertTrue(all(path.exists() for path in keep))

    def test_manual_plugin_cleanup_uses_five_minutes_but_automatic_keeps_a_day(self):
        for manual in (False, True):
            with self.subTest(manual=manual):
                tag = "manual" if manual else "automatic"
                cache = self.cache / tag
                names = [f"file_picker/1234567890000/{tag}.jpg",
                         f"IMAGE_20261016_160000_{tag}.jpeg",
                         f"jimi-update-{tag}.apk"]
                recent = [self.file(name, root=cache, age=600) for name in names]
                fresh = [self.file(name.replace(tag, tag + "-new"), root=cache, age=299)
                         for name in names]
                stale = [self.file(name.replace(tag, tag + "-old"), root=cache,
                                   age=86401) for name in names]
                result = StorageCleaner(self.root, cache_roots=[cache], manual=manual).clean()
                self.assertEqual(result.deleted_files, 6 if manual else 3)
                self.assertTrue(all(path.exists() for path in fresh))
                self.assertTrue(all(not path.exists() for path in stale))
                self.assertEqual([path.exists() for path in recent], [not manual] * 3)

    def test_recent_manual_plugin_cleanup_preserves_references_leases_and_installer(self):
        selected = self.file("file_picker/123/selected.jpg", root=self.cache, age=600)
        displayed = self.file("IMAGE_20261016_160000_displayed.png", root=self.cache, age=600)
        leased = self.file("file_picker/124/leased.jpg", root=self.cache, age=600)
        snapshot = self.file("jimi-update-live.apk", root=self.cache, age=600)
        unused = self.file("file_picker/125/unused.jpg", root=self.cache, age=600)
        self.record({"_local_image": str(selected)})
        protect_cache_path(leased)
        result = self.cleaner(native_installing=True, protected_paths=[displayed]).clean()
        self.assertEqual(result.deleted_files, 1)
        self.assertFalse(unused.exists())
        self.assertTrue(all(path.exists() for path in (selected, displayed, leased, snapshot)))

    def test_busy_picker_preserves_all_import_sources_without_blocking_other_cleanup(self):
        for manual in (True, False):
            with self.subTest(manual=manual):
                cache = self.cache / str(manual)
                selected = self.file("file_picker/123/selected.jpg", root=cache)
                compressed = self.file("IMAGE_20261016_160000_compressed.png", root=cache)
                snapshot = self.file("jimi-update-unused.apk", root=cache)
                result = StorageCleaner(self.root, cache_roots=[cache], manual=manual,
                                        picker_busy=True).clean()
                self.assertEqual(result.deleted_files, 1)
                self.assertTrue(selected.exists())
                self.assertTrue(compressed.exists())
                self.assertFalse(snapshot.exists())
                self.assertEqual(StorageCleaner(self.root, cache_roots=[cache], manual=manual,
                                               picker_busy=False).clean().deleted_files, 2)

    def test_confirmed_internal_external_and_overlapping_cache_roots_count_once(self):
        external = self.cache.parent / "external-app-cache"
        external.mkdir()
        nested = self.cache / "file_picker" / "123"
        internal_copy = self.file("file_picker/123/IMAGE_20261016_160000_copy.jpg",
                                  b"internal", root=self.cache, age=600)
        external_copy = self.file("IMAGE_20261016_160000_external.png", b"external",
                                  root=external, age=600)
        events = []
        result = StorageCleaner(self.root, cache_roots=[nested, self.cache, external,
                                                       self.cache / ".", external]).clean(events.append)
        self.assertEqual(result.deleted_files, 2)
        self.assertEqual(result.reclaimed_bytes, len(b"internalexternal"))
        self.assertEqual(result.skipped_files, 0)
        self.assertFalse(internal_copy.exists())
        self.assertFalse(external_copy.exists())
        self.assertEqual([event.fraction for event in events], sorted(event.fraction for event in events))

    def test_unproven_image_directories_databases_web_data_and_runtime_are_preserved(self):
        # Directory names alone do not establish an owner or prove that all
        # files beneath them are disposable in this installed client.
        names = [f"{name}/preview.jpg" for name in (
            "image_picker", "image_cropper", "flutter_image_compress", "thumbnails",
            "thumbnail_cache", "image_cache", "libCachedImageData")]
        names += ["image_cache/index.sqlite", "thumbnails/index.db-wal",
                  "app_webview/Default/Cookies", "app_webview/Default/Cache/data_0",
                  "runtime/python.so", "flutter_engine/shader_cache", "code_cache/gpu.bin",
                  "unknown/IMAGE_20261016_160000_keep.png"]
        keep = [self.file(name, root=self.cache) for name in names]
        disposable = self.file("file_picker/123/copy.jpg", root=self.cache, age=600)
        result = self.cleaner().clean()
        self.assertEqual(result.deleted_files, 1)
        self.assertFalse(disposable.exists())
        self.assertTrue(all(path.exists() for path in keep))

    def test_cache_roots_must_not_overlap_durable_storage(self):
        image = self.file("IMAGE_20261016_160000_saved.png")
        nested = self.root / "saved"
        nested_image = self.file("IMAGE_20261016_160000_nested.png", root=nested)
        cleaner = StorageCleaner(self.root, cache_roots=[self.root, nested, self.root.parent])
        self.assertEqual(cleaner.cache_roots, [])
        self.assertEqual(cleaner.clean().deleted_files, 0)
        self.assertTrue(image.exists())
        self.assertTrue(nested_image.exists())

    def test_cache_symlink_and_changed_import_are_preserved(self):
        outside = self.cache.parent / "outside-picker"
        outside.mkdir()
        victim = self.file("saved.jpg", root=outside)
        link = self.cache / "file_picker" / "123"
        link.parent.mkdir()
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Symlink creation unavailable on this host")
        changed = self.file("IMAGE_20261016_160000_changed.png", root=self.cache, age=600)
        cleaner = self.cleaner()
        original = cleaner._plan

        def plan():
            result = original()
            changed.write_bytes(b"replacement still in use")
            return result

        with patch.object(cleaner, "_plan", side_effect=plan):
            result = cleaner.clean()
        self.assertEqual(result.deleted_files, 0)
        self.assertEqual(result.skipped_files, 1)
        self.assertEqual(victim.read_bytes(), b"disposable")
        self.assertEqual(changed.read_bytes(), b"replacement still in use")

    def test_plugin_unlink_permission_failure_is_reported_without_claiming_bytes(self):
        blocked = self.file("file_picker/123/locked.jpg", root=self.cache, age=600)
        removed = self.file("IMAGE_20261016_160000_unused.png", root=self.cache, age=600)
        original = Path.unlink

        def unlink(path, *args, **kwargs):
            if path == blocked:
                raise PermissionError("fixture locked")
            return original(path, *args, **kwargs)

        with patch.object(Path, "unlink", unlink):
            result = self.cleaner().clean()
        self.assertEqual(result.failed_files, 1)
        self.assertEqual(result.deleted_files, 1)
        self.assertEqual(result.reclaimed_bytes, len(b"disposable"))
        self.assertTrue(blocked.exists())
        self.assertFalse(removed.exists())

    def test_only_stale_inactive_launcher_log_in_private_cache_is_removed(self):
        old_log = self.file("console.log", b"old diagnostic output", root=self.cache)
        keep = [self.file("console.log", root=self.root),
                self.file("logs/console.log", root=self.cache),
                self.file("console.log.1", root=self.cache),
                self.file("jimitalk_runtime.log", root=self.cache),
                self.file("user-export.log", root=self.cache)]
        with patch.dict("os.environ", {"FLET_APP_CONSOLE": ""}):
            result = self.cleaner().clean()
        self.assertEqual(result.reclaimed_bytes, len(b"old diagnostic output"))
        self.assertEqual(result.deleted_files, 1)
        self.assertFalse(old_log.exists())
        self.assertTrue(all(path.exists() for path in keep))

    def test_active_recent_referenced_and_unknown_output_logs_are_retained(self):
        log = self.file("console.log", root=self.cache)
        with patch.dict("os.environ", {"FLET_APP_CONSOLE": str(log)}):
            self.assertEqual(self.cleaner().clean().deleted_files, 0)
        with patch.dict("os.environ", {"FLET_APP_CONSOLE": ""}), \
                log.open("a", encoding="utf-8") as stream, \
                patch("jimi_storage_cleanup.sys.stdout", stream):
            self.assertEqual(self.cleaner().clean().deleted_files, 0)
        with patch("jimi_storage_cleanup.os.fstat", side_effect=OSError("unknown stream")):
            self.assertEqual(self.cleaner().clean().deleted_files, 0)
        self.assertEqual(self.cleaner(protected_paths=[log]).clean().deleted_files, 0)
        self.record({"attachment": str(log)})
        self.assertEqual(self.cleaner().clean().deleted_files, 0)
        (self.root / "chat_cache.sqlite3").unlink()
        self.file("console.log", root=self.cache, age=5)
        self.assertEqual(self.cleaner().clean().deleted_files, 0)
        self.assertTrue(log.exists())

    def test_shared_temp_console_log_is_never_included(self):
        log = self.file("console.log", root=self.cache)
        with patch.dict("os.environ", {"FLET_APP_STORAGE_CACHE": "",
                        "FLET_APP_STORAGE_TEMP": str(self.cache), "FLET_APP_CONSOLE": ""}):
            result = StorageCleaner(self.root).clean()
        self.assertEqual(result.deleted_files, 0)
        self.assertTrue(log.exists())

    def test_log_activated_after_planning_is_rechecked_before_delete(self):
        log = self.file("console.log", root=self.cache)
        cleaner = self.cleaner()
        original = cleaner._plan

        def plan():
            result = original()
            os.environ["FLET_APP_CONSOLE"] = str(log)
            return result

        with patch.dict("os.environ", {"FLET_APP_CONSOLE": ""}), \
                patch.object(cleaner, "_plan", side_effect=plan):
            result = cleaner.clean()
        self.assertEqual(result.reclaimed_bytes, 0)
        self.assertEqual(result.skipped_files, 1)
        self.assertTrue(log.exists())

    def test_reference_errors_preserve_logs_and_cache(self):
        log = self.file("console.log", root=self.cache)
        orphan = self.media(self.base + "/old.jpg")
        for value in ("broken", '{"invalid": "history shape"}'):
            with self.subTest(value=value):
                (self.root / "search_history.json").write_text(value, encoding="utf-8")
                result = self.cleaner().clean()
                self.assertGreater(result.skipped_files, 0)
                self.assertEqual(result.reclaimed_bytes, 0)
                self.assertTrue(log.exists())
                self.assertTrue(orphan.exists())

    def test_active_install_and_pending_picker_path_preserved(self):
        snapshot = self.file("jimi-update-old.apk", root=self.cache)
        selected = self.file("file_picker/123/photo.jpg", root=self.cache)
        self.record({"_local_image": str(selected)})
        self.cleaner(native_installing=True).clean()
        self.assertTrue(snapshot.exists())
        self.assertTrue(selected.exists())

    def test_new_current_and_leased_files_are_not_deleted(self):
        fresh = self.file(f"outgoing_images/{self.scope}/{'a' * 32}.img", age=1)
        current = self.media(self.base + "/current.jpg")
        leased = self.media(self.base + "/leased.jpg")
        protect_cache_path(leased)
        self.cleaner(protected_paths=[current]).clean()
        self.assertTrue(all(p.exists() for p in (fresh, current, leased)))

    def test_malformed_json_or_database_fails_closed(self):
        for name in ("favorites.json", "chat_cache.sqlite3"):
            with self.subTest(name=name):
                orphan = self.media(self.base + "/old.jpg")
                (self.root / name).write_text("broken", encoding="utf-8")
                result = self.cleaner().clean()
                self.assertTrue(orphan.exists())
                self.assertGreater(result.skipped_files, 0)
                (self.root / name).unlink()

    def test_reference_change_during_cleanup_stops_remaining_asset_deletes(self):
        first = self.media(self.base + "/one.jpg")
        second = self.media(self.base + "/two.jpg")
        def progress(value):
            if value.phase == "cleaning":
                self.write_json("favorites.json", {"now": "changed"})
        result = self.cleaner().clean(progress)
        self.assertEqual(result.deleted_files, 1)
        self.assertEqual(result.skipped_files, 1)
        self.assertEqual(sum(path.exists() for path in (first, second)), 1)

    def test_changed_file_between_plan_and_delete_is_skipped(self):
        item = self.media(self.base + "/one.jpg")
        cleaner = self.cleaner()
        original = cleaner._plan
        def plan():
            result = original()
            item.write_bytes(b"just replaced and now being used")
            return result
        with patch.object(cleaner, "_plan", side_effect=plan):
            result = cleaner.clean()
        self.assertTrue(item.exists())
        self.assertEqual(result.skipped_files, 1)

    def test_symlink_escape_is_never_followed(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        victim = outside / ("a" * 64 + ".img")
        victim.write_bytes(b"never delete")
        linked = self.root / "chat_media" / self.scope
        linked.parent.mkdir(parents=True)
        try:
            linked.symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("Symlink creation unavailable on this host")
        self.cleaner().clean()
        self.assertEqual(victim.read_bytes(), b"never delete")

    def test_android_alias_parent_canonicalizes_cache_and_protected_paths(self):
        alias = Path(self.temp.name) / "android-user-alias"
        real_parent = Path(self.temp.name) / "android-data"
        real_parent.mkdir()
        try:
            alias.symlink_to(real_parent, target_is_directory=True)
        except OSError:
            self.skipTest("Symlink creation unavailable on this host")
        cache = real_parent / "cache"
        cache.mkdir()
        keep = self.file("file_picker/1234/keep.jpg", root=cache)
        remove = self.file("file_picker/1234/remove.jpg", root=cache)
        cleaner = StorageCleaner(self.root, cache_roots=[alias / "cache"],
                                 protected_paths=[alias / "cache/file_picker/1234/keep.jpg"])
        cleaner.clean()
        self.assertTrue(keep.exists())
        self.assertFalse(remove.exists())

    def test_delete_failures_reported_and_not_counted_as_freed(self):
        item = self.media(self.base + "/locked.jpg")
        original = Path.unlink
        def unlink(path, *args, **kwargs):
            if path == item:
                raise PermissionError("locked")
            return original(path, *args, **kwargs)
        with patch.object(Path, "unlink", unlink):
            result = self.cleaner().clean()
        self.assertEqual(result.failed_files, 1)
        self.assertEqual(result.reclaimed_bytes, 0)
        self.assertTrue(item.exists())

    def test_update_cleanup_delegates_with_monotonic_progress(self):
        self.media(self.base + "/orphan.jpg")
        engine = Mock()
        def cleanup(progress, **kwargs):
            self.assertTrue(kwargs["manual"])
            progress(0, 100)
            progress(100, 100)
            return {"freed_bytes": 100, "deleted_files": 2, "failed_files": 0}
        engine.cleanup_cache.side_effect = cleanup
        events = []
        result = self.cleaner(update_client=engine).clean(events.append)
        self.assertEqual(result.reclaimed_bytes, 110)
        self.assertEqual(result.deleted_files, 3)
        self.assertEqual([e.fraction for e in events], sorted(e.fraction for e in events))
        self.assertEqual(events[0].phase, "scanning")
        self.assertEqual(events[-1].fraction, 1)

    def test_busy_update_is_skipped_not_deleted(self):
        engine = Mock()
        engine.cleanup_cache.return_value = {"busy": True, "skipped_files": 1}
        result = self.cleaner(update_client=engine).clean()
        self.assertEqual(result.skipped_files, 1)
        self.assertEqual(result.deleted_files, 0)

    def test_automatic_cleanup_daily_throttle_and_longer_grace(self):
        recent = self.file(f"outgoing_images/{self.scope}/{'b' * 32}.img", age=600)
        old = self.file(f"outgoing_images/{self.scope}/{'c' * 32}.img")
        result = maintain_storage(self.root, cache_roots=[self.cache])
        self.assertEqual(result.deleted_files, 1)
        self.assertTrue(recent.exists())
        self.assertFalse(old.exists())
        self.assertIsNone(maintain_storage(self.root, cache_roots=[self.cache]))

    def test_missing_storage_metadata_does_not_delete_unknown_files(self):
        self.file("some-user-document.txt")
        self.file("jimi_updates/release-needed.py")
        with patch("jimi_update_boot.public_key", side_effect=AssertionError("key lookup")):
            self.cleaner().clean()
        self.assertTrue((self.root / "some-user-document.txt").exists())
        self.assertTrue((self.root / "jimi_updates/release-needed.py").exists())


if __name__ == "__main__":
    unittest.main()
