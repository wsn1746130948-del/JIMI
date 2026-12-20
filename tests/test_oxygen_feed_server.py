"""Oxygen wire contract using synthetic accounts and disposable SQLite/media."""
import io
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid

from flask import Flask, jsonify
from itsdangerous import TimestampSigner
from PIL import Image

from jimi_feature_flags_server import FeatureFlagStore
from jimi_oxygen_server import LOGIN_GRANT_MAX_AGE, RANKED_FEED_LIFETIME, OxygenFeed
from jimi_remote_admin import install_remote_admin, PREFIX


class OxygenServerTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / "build" / "test-temp"
        root.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(temp.cleanup)
        self.store = FeatureFlagStore(Path(temp.name) / "flags.json")
        self.users = {"alice": "fixture-a", "bob": "fixture-b"}
        self.uids = {"alice": "uid-a", "bob": "uid-b"}
        self.bans, self.policies, self.plus = {}, {}, set()
        self.lock = threading.RLock()
        self.feed = self.make_feed(temp.name)
        self.app = Flask(__name__)
        self.app.testing = True
        @self.app.post("/api/login")
        def login():
            return jsonify(status="success")
        self.feed.install(self.app)
        self.admin = install_remote_admin(self.app, {"BASE_DIR": temp.name, "DB_LOCK": self.lock,
                                                    "oxygen_feed":self.feed, "feature_flags":self.store})
        self.client = self.app.test_client()
        self.client.environ_base["jimi.secure_channel"] = True
        self.headers = {}
        for phone, password in self.users.items():
            response = self.client.post("/api/login", json={"phone":phone, "password":password})
            self.headers[phone] = {"X-JIMI-Account":phone, "X-JIMI-Oxygen-Token":response.json["oxygen_token"]}

    def make_feed(self, root):
        return OxygenFeed(root, lock=self.lock, flags=self.store, users=lambda: self.users,
            uids=lambda: self.uids, nickname=str.title, ban=self.bans.get,
            policy=lambda p: self.policies.get(p, {}), plus=self.plus.__contains__,
            moderate=lambda _p, _room, _id, msg: {"code": "CONTENT_REJECTED", "msg": "违规"}
            if "blocked" in msg["msg"] else None)

    def publish(self, **fields):
        return self.client.post("/api/oxygen/posts", headers=self.headers["alice"],
                                json={"sender":"alice", "text":"正文", **fields})

    def page(self, user="alice", **params):
        return self.client.get("/api/oxygen/feed", headers=self.headers[user], query_string={"phone":user, **params})

    def reaction(self, post, action="favorite", enabled=True):
        return self.client.post(f"/api/oxygen/posts/{post}/reaction", headers=self.headers["alice"],
                                json={"phone":"alice", "action":action, "enabled":enabled})

    def test_auth_restrictions_and_moderation(self):
        self.assertEqual(self.publish(sender="bob").status_code, 401)
        self.assertEqual(self.publish(text="blocked").json["code"], "CONTENT_REJECTED")
        self.assertEqual(self.publish(kind="anime").status_code, 400)
        self.bans["alice"] = {"mode":"chat", "message":"禁言"}
        self.assertEqual(self.publish().status_code, 403)
        self.assertEqual(self.page().status_code, 200)
        self.bans["alice"]["mode"] = "full"
        self.assertEqual(self.page().status_code, 403)
        self.bans.clear()
        self.policies["alice"] = {"policy_required":True}
        self.assertEqual(self.page().json["code"], "POLICY_REQUIRED")
        self.policies.clear()
        self.users["alice"] = "replacement"
        self.assertEqual(self.page(saved="1").status_code, 401)
        self.assertIn("oxygen_token", self.client.post("/api/oxygen/auth",
                       json={"phone":"alice","password":"replacement"}).json)

    def test_public_browsing_needs_no_extra_grant_and_keeps_private_state_scoped(self):
        post = self.publish(request_id="public-read").json["post"]
        self.reaction(post["id"])
        for headers in ({}, {"X-JIMI-Oxygen-Token": "expired-grant"}):
            response = self.client.get("/api/oxygen/feed", headers=headers,
                query_string={"phone": "alice"})
            self.assertEqual(response.status_code, 200)
            item = next(item for item in response.json["items"] if item["id"] == post["id"])
            self.assertFalse(item["favorited"])
            self.assertFalse(item["liked"])
            self.assertEqual(self.client.get("/api/oxygen/posts/" + post["id"],
                headers=headers, query_string={"phone": "alice"}).status_code, 200)
            self.assertEqual(self.client.get("/api/oxygen/feed", headers=headers,
                query_string={"phone": "alice", "saved": "1"}).status_code, 401)
            self.assertEqual(self.client.post("/api/oxygen/posts", headers=headers,
                json={"sender": "alice", "text": "未验证的写入"}).status_code, 401)
        # A stale authenticated client can still browse, with private state omitted.
        self.users["alice"] = "updated-password"
        self.assertEqual(self.page().status_code, 200)
        self.assertEqual(self.page(saved="1").status_code, 401)
        self.bans["alice"] = {"mode": "full", "message": "账号已封禁"}
        self.assertEqual(self.page().status_code, 403)
        self.bans.clear()
        self.policies["alice"] = {"policy_required": True}
        self.assertEqual(self.page().json["code"], "POLICY_REQUIRED")
        self.policies.clear()
        self.store.update({"oxygen": False})
        self.assertEqual(self.page().status_code, 403)

    def test_login_grant_can_publish_after_restart_and_expires(self):
        login_time = 1_700_000_000
        with patch.object(TimestampSigner, "get_timestamp", return_value=login_time):
            logged_in = self.client.post("/api/login", json={"phone": "alice", "password": self.users["alice"]})
        headers = {"X-JIMI-Oxygen-Token": logged_in.json["oxygen_token"]}
        after_restart = Flask("oxygen_restart")
        self.make_feed(self.feed.root.parent).install(after_restart)
        client = after_restart.test_client()

        def post(sender="alice"):
            return client.post("/api/oxygen/posts", headers=headers, json={"sender": sender, "text": "重启后的帖子"})

        with patch.object(TimestampSigner, "get_timestamp", return_value=login_time + LOGIN_GRANT_MAX_AGE - 1):
            self.assertEqual(post().json["post"]["author"], "uid-a")
            self.assertEqual(post("bob").status_code, 401)
            self.uids["alice"] = "new-account-uid"
            self.assertEqual(post().status_code, 401)
            self.uids["alice"] = "uid-a"
            self.users["alice"] = "updated-password"
            self.assertEqual(post().status_code, 401)
            self.users["alice"] = "fixture-a"
        with patch.object(TimestampSigner, "get_timestamp", return_value=login_time + LOGIN_GRANT_MAX_AGE + 1):
            self.assertEqual(post().status_code, 401)

    def test_retries_scroll_and_account_scoped_reactions(self):
        post = self.publish(request_id="retry").json["post"]
        self.assertEqual(post["author"], "uid-a")
        self.assertEqual(post, self.publish(request_id="retry").json["post"])
        self.assertEqual(self.publish(text="不同",request_id="retry").status_code,409)
        for _ in range(11):
            self.publish()
        page = self.page(limit=100).json
        next_page = self.page(cursor=page["next_cursor"]).json
        self.assertEqual(len(page["items"]),10)
        self.assertEqual(len(next_page["items"]),3)
        self.assertFalse(set(r["id"] for r in page["items"]) & set(r["id"] for r in next_page["items"]))
        for _ in range(2):
            self.assertEqual(self.reaction(post["id"]).json["post"]["favorite_count"],1)
            self.assertEqual(self.reaction(post["id"],"like").json["post"]["like_count"],1)
        self.assertEqual(self.page(saved="1").json["items"][0]["id"],post["id"])
        self.assertEqual(self.page("bob",saved="1").json["items"],[])
        self.assertFalse(self.reaction(post["id"],enabled=False).json["post"]["favorited"])
        self.store.update({"oxygen_favorites":False, "oxygen_anime":False})
        self.assertEqual(self.reaction(post["id"]).status_code,403)
        self.assertEqual(self.client.get("/api/oxygen/posts/1?phone=alice", headers=self.headers["alice"]).status_code,404)
        self.store.update({"oxygen":False})
        self.assertEqual(self.publish().status_code,403)
        self.assertEqual(self.page().status_code,403)

    def test_ranked_feed_interleaves_anime_and_keeps_order_across_live_changes(self):
        ordinary = [self.publish(text=f"帖子 {i}").json["post"]["id"] for i in range(12)]
        self.reaction(ordinary[0], "like")
        self.reaction(ordinary[0], "favorite")

        def rest(cursor):
            items = []
            for _ in range(6):
                if not cursor:
                    return items
                response = self.page(ranked=1, limit=5, cursor=cursor)
                self.assertEqual(response.status_code, 200)
                items.extend(response.json["items"])
                cursor = response.json["next_cursor"]
            self.fail("Ranked feed did not reach the end of its snapshot")

        with patch("jimi_oxygen_server.secrets.randbits", side_effect=[5, 17]):
            first = self.page(ranked=1, limit=5).json
            refreshed = self.page(ranked=1, limit=5).json
        self.assertEqual(first["items"][0]["id"], ordinary[0])
        self.assertEqual(first["items"][4]["kind"], "anime")
        self.assertNotEqual([p["id"] for p in first["items"]], [p["id"] for p in refreshed["items"]])
        cursor = first["next_cursor"]
        self.assertEqual(self.page(user="bob", ranked=1, cursor=cursor).json["code"], "FEED_REFRESH_REQUIRED")
        before = rest(cursor)
        all_ids = [p["id"] for p in first["items"] + before]
        self.assertEqual(len(all_ids), len(set(all_ids)))
        self.assertTrue(set(ordinary) <= set(all_ids))
        self.feed.unpublish(before[0]["id"])
        self.reaction(before[1]["id"], "like")
        self.publish(text="快照之后发布")
        after = rest(cursor)
        self.assertEqual([p["id"] for p in after], [p["id"] for p in before[1:]])
        self.assertEqual(after[0]["like_count"], before[1]["like_count"] + 1)
        with patch("jimi_oxygen_server.time.time", return_value=2 * RANKED_FEED_LIFETIME + time.time()):
            self.assertEqual(self.page(ranked=1, cursor=cursor).status_code, 409)

    def test_ranked_sparse_feed_seeds_searchable_anime_and_respects_takedown(self):
        ordinary = self.publish().json["post"]["id"]
        page = self.page(ranked=1, limit=3).json
        self.assertEqual([row["kind"] for row in page["items"]], ["text", "anime", "anime"])
        anime = self.page(q="葬送的芙莉莲").json["items"][0]
        self.assertEqual(anime["subject_id"], 400602)
        self.feed.unpublish(anime["id"])
        self.assertNotIn(anime["id"], {p["id"] for p in self.page(ranked=1).json["items"]})
        self.assertEqual(self.page(q="葬送的芙莉莲").json["items"], [])
        self.store.update({"oxygen_anime": False})
        self.assertEqual([p["id"] for p in self.page(ranked=1).json["items"]], [ordinary])
        self.assertEqual(self.page(ranked=1, cursor=page["next_cursor"]).json["items"], [])

    def test_local_anime_feed_does_not_create_server_recommendations(self):
        self.assertEqual(self.page(ranked=1, anime_mode="local").json["items"], [])
        with self.feed.connection(seed_demo=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM posts").fetchone()[0], 0)
        self.assertTrue(self.page(ranked=1).json["items"])
        self.assertEqual(self.page(ranked=1, anime_mode="local").json["items"], [])

    def test_local_feed_preserves_admin_recommendations_and_legacy_links(self):
        legacy_page = self.page(ranked=1, limit=1).json
        old = self.page(q="葬送的芙莉莲").json["items"][0]
        self.reaction(old["id"])
        ordinary = self.publish().json["post"]["id"]
        admin = str(self.feed.publish_anime(12345, "管理推荐", "自选片单"))
        local = self.page(ranked=1, anime_mode="local").json
        self.assertEqual({p["id"] for p in local["items"]}, {ordinary, admin})
        self.assertEqual(self.page(saved=1).json["items"][0]["id"], old["id"])
        detail = self.client.get("/api/oxygen/posts/" + old["id"] + "?phone=alice", headers=self.headers["alice"])
        self.assertEqual(detail.json["post"]["subject_id"], 400602)
        invalid = self.page(ranked=1, anime_mode="local", cursor=legacy_page["next_cursor"])
        self.assertEqual(invalid.json["code"], "FEED_REFRESH_REQUIRED")

        # Preserve historical admin edits, including ones made before the
        # explicit edited marker existed.
        with self.feed.connection() as db:
            db.execute("UPDATE posts SET text='新片单' WHERE id=?", (old["id"],))
        after_edit = self.page(ranked=1, anime_mode="local").json
        self.assertEqual({p["id"] for p in after_edit["items"]}, {ordinary, admin, old["id"]})

        local_page = self.page(ranked=1, anime_mode="local", limit=1).json
        cursor = local_page["next_cursor"]
        self.assertTrue(cursor)
        tail = self.page(ranked=1, anime_mode="local", cursor=cursor).json["items"]
        self.assertEqual({p["id"] for p in local_page["items"] + tail}, {ordinary, admin, old["id"]})

    def test_bounded_media_duplicate_cleanup_and_takedown(self):
        image = io.BytesIO()
        Image.new("RGB",(8,8)).save(image,format="PNG")
        def upload(data, name, kind, rid="fixture"):
            return self.client.post("/api/oxygen/posts", headers=self.headers["alice"], data={
                "sender":"alice", "file":(io.BytesIO(data),name), "kind":kind,"request_id":rid})
        post = upload(image.getvalue(),"img.png","image").json["post"]
        route = "/api/oxygen/posts/" + post["id"] + "/forward?phone=alice"
        self.assertEqual(self.client.get(route, headers=self.headers["alice"]).json["code"], "PLUS_REQUIRED")
        self.plus.add("alice")
        self.assertEqual(self.client.get(route, headers=self.headers["alice"]).json["post"]["id"], post["id"])
        self.assertEqual(upload(image.getvalue(),"img.png","image").json["post"],post)
        self.assertEqual(len(list(self.feed.root.glob("*.upload"))),1)
        self.assertEqual(upload(b"not a photo","fake.png","image").status_code,400)
        media = self.client.get(post["media_url"],headers={"Range":"bytes=0-7"})
        self.assertEqual((media.status_code,media.data),(206,image.getvalue()[:8]))
        media.close()
        self.store.update({"chat_video":False})
        self.assertEqual(upload(b"x","video.mp4","video").status_code,403)
        self.store.update({"chat_video":True,"oxygen_publish_video":False})
        self.assertEqual(upload(b"x","video.mp4","video").status_code,403)
        self.store.update({"oxygen_publish_video":True,"send_messages":False})
        video = upload(b"\0\0\0\x18ftyp"+bytes(64),"video.mp4","video","video").json["post"]
        watch = "/api/oxygen/watch/" + video["id"]
        response = self.client.get(watch)
        self.assertIn(video["media_url"].encode(), response.data)
        self.assertIn("media-src 'self'", response.headers["Content-Security-Policy"])
        self.feed.unpublish(video["id"])
        self.assertEqual(self.client.get(watch).status_code,404)
        self.assertEqual(self.client.get("/api/oxygen/watch/"+post["id"]).status_code,404)
        self.reaction(post["id"])
        self.feed.unpublish(post["id"])
        self.assertEqual(self.client.get(post["media_url"]).status_code,404)
        self.assertEqual(self.page(saved="1").json["items"],[])
        self.assertEqual(self.reaction(post["id"]).status_code,404)

    def test_image_previews_reduce_transfer_and_revalidate_visibility(self):
        original = io.BytesIO()
        photo = Image.effect_noise((2400, 1600), 90).convert("RGB")
        exif = photo.getexif()
        exif[274] = 6
        photo.save(original, format="JPEG", quality=95, exif=exif)
        photo.close()
        raw = original.getvalue()
        published = self.client.post("/api/oxygen/posts", headers=self.headers["alice"], data={
            "sender":"alice", "file":(io.BytesIO(raw), "camera.jpg"),
            "kind":"image", "request_id":"preview"})
        self.addCleanup(published.request.environ["wsgi.input"].close)
        post = published.json["post"]
        published.close()
        preview_url = post["preview_url"]
        self.assertEqual(preview_url, post["media_url"] + "?preview=1")
        response = self.client.get(preview_url)
        preview, etag = response.data, response.headers["ETag"]
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/jpeg")
        self.assertLess(len(preview), len(raw) // 2)
        self.assertEqual(response.headers["Cache-Control"], "private, max-age=0, must-revalidate")
        self.assertEqual(response.headers["Accept-Ranges"], "bytes")
        response.close()
        with Image.open(io.BytesIO(preview)) as decoded:
            self.assertEqual(decoded.size, (720, 1080))
        with patch("jimi_oxygen_server.Image.open", side_effect=AssertionError("preview decoded twice")):
            cached = self.client.get(preview_url, headers={"If-None-Match": etag})
            self.assertEqual((cached.status_code, cached.data), (304, b""))
            cached.close()
        head = self.client.head(preview_url)
        self.assertEqual((head.status_code, head.content_length, head.data), (200, len(preview), b""))
        head.close()
        partial = self.client.get(preview_url, headers={"Range":"bytes=0-31"})
        self.assertEqual((partial.status_code, partial.data), (206, preview[:32]))
        partial.close()
        full = self.client.get(post["media_url"])
        self.assertEqual(full.data, raw)
        full.close()
        self.feed.unpublish(post["id"])
        hidden = self.client.get(preview_url, headers={"If-None-Match": etag})
        self.assertEqual(hidden.status_code, 404)
        self.assertIn("no-store", hidden.headers["Cache-Control"])

    def test_preview_cache_is_bounded_and_failed_conversion_keeps_original(self):
        with patch("jimi_oxygen_server.PREVIEW_CACHE_FILES", 2):
            for index in range(3):
                source = self.feed.root / f"legacy-{index}.upload"
                with Image.new("RGBA", (1300, 1100), (0, 80, 0, 0)) as image:
                    image.save(source, format="PNG")
                path, mime = self.feed.image_preview(source)
                self.assertEqual(mime, "image/jpeg")
                with Image.open(path) as preview:
                    self.assertEqual(preview.getpixel((0, 0)), (255, 255, 255))
            self.assertEqual(len(list((self.feed.root / "previews").glob("*.jpg"))), 2)
            self.assertEqual(len(list(self.feed.root.glob("legacy-*.upload"))), 3)
        original = io.BytesIO()
        with Image.new("RGB", (20, 20), "red") as image:
            image.save(original, format="PNG")
        post = self.client.post("/api/oxygen/posts", headers=self.headers["alice"], data={
            "sender":"alice", "file":(io.BytesIO(original.getvalue()), "old.png"),
            "kind":"image", "request_id":"old-photo"}).json["post"]
        with patch.object(self.feed, "image_preview", side_effect=OSError("cache unavailable")):
            fallback = self.client.get(post["preview_url"])
            self.assertEqual((fallback.status_code, fallback.data), (200, original.getvalue()))
            fallback.close()
        self.store.update({"oxygen_feed":False})
        self.assertEqual(self.client.get(post["preview_url"]).status_code, 403)

    def test_locked_old_preview_does_not_force_original_photo_transfer(self):
        previews = self.feed.root / "previews"
        previews.mkdir()
        serving = previews / ("0" * 64 + ".jpg")
        serving.write_bytes(b"fixture")
        source = self.feed.root / "photo.png"
        with Image.new("RGB", (1600, 1100), "blue") as photo:
            photo.save(source)
        unlink = Path.unlink
        def locked(path, *args, **kwargs):
            if path == serving:
                raise PermissionError("fixture sharing violation")
            return unlink(path, *args, **kwargs)
        with patch.object(Path, "unlink", locked), patch("jimi_oxygen_server.PREVIEW_CACHE_FILES", 1):
            preview, mime = self.feed.image_preview(source)
        self.assertEqual((preview.parent, mime), (previews, "image/jpeg"))
        self.assertNotEqual(preview, serving)
        self.assertTrue(preview.is_file())
        self.assertTrue(serving.is_file())

    def test_video_range_head_and_cache_validators(self):
        raw = b"\0\0\0\x18ftyp" + bytes(range(256)) * 4096
        published = self.client.post("/api/oxygen/posts", headers=self.headers["alice"], data={
            "sender":"alice", "file":(io.BytesIO(raw), "sample.mp4"),
            "kind":"video", "request_id":"range-video"})
        self.addCleanup(published.request.environ["wsgi.input"].close)
        post = published.json["post"]
        published.close()
        self.assertEqual(post["preview_url"], post["media_url"] + "?preview=1")
        head = self.client.head(post["media_url"])
        self.assertEqual((head.status_code, head.content_length, head.data), (200, len(raw), b""))
        etag = head.headers["ETag"]
        head.close()
        tail = self.client.get(post["media_url"], headers={"Range":"bytes=-32"})
        self.assertEqual((tail.status_code, tail.data), (206, raw[-32:]))
        self.assertEqual(tail.headers["Content-Range"], f"bytes {len(raw)-32}-{len(raw)-1}/{len(raw)}")
        tail.close()
        cached = self.client.get(post["media_url"], headers={"If-None-Match":etag})
        self.assertEqual((cached.status_code, cached.data), (304, b""))
        cached.close()
        self.assertEqual(self.client.get(post["media_url"], headers={"Range":f"bytes={len(raw)}-"}).status_code, 416)
        with self.feed.connection() as db:
            source = self.feed.root / db.execute("SELECT media FROM posts WHERE id=?", (post["id"],)).fetchone()[0]
        key = self.feed._video_key(source)
        key.parent.mkdir(exist_ok=True)
        key.with_suffix(".jpg").write_bytes(b"preview fixture")
        key.with_suffix(".mp4").write_bytes(b"compact fixture")
        with self.client.get(post["preview_url"]) as preview:
            self.assertEqual(preview.mimetype, "image/jpeg")
        view = self.client.get("/api/oxygen/posts/" + post["id"], query_string={"phone": "alice"}).json["post"]
        with self.client.get(view["playback_url"], headers={"Range": "bytes=0-6"}) as compact:
            self.assertEqual((compact.status_code, compact.data), (206, b"compact"))
        with self.client.get(post["media_url"], headers={"Range": "bytes=-32"}) as original:
            self.assertEqual((original.status_code, original.data), (206, raw[-32:]))

    def test_search_matches_visible_posts_by_title_text_and_author(self):
        first = self.publish(text="露营_装备 20%").json["post"]["id"]
        second = self.publish(text="组队露营").json["post"]["id"]
        hidden = self.publish(text="露营地址").json["post"]["id"]
        self.feed.unpublish(hidden)
        season = self.feed.publish_anime(12345, "露营故事", "片单")
        self.assertEqual(self.page(q="%", limit=5).json["items"][0]["id"], first)
        self.assertEqual(len(self.page(q="_").json["items"]), 1)
        self.assertEqual(self.page(q="ALIcE").json["items"][0]["id"], second)
        page = self.page(q="  露营  ", limit=2).json
        self.assertEqual([row["id"] for row in page["items"]], [str(season), second])
        self.assertEqual([row["id"] for row in self.page(q="露营", cursor=page["next_cursor"]).json["items"]], [first])
        self.assertEqual(self.page(q="x"*101).status_code, 400)
        self.store.update({"oxygen_anime": False})
        self.assertEqual(len(self.page(q="露营").json["items"]), 2)
        self.store.update({"oxygen_feed_search": False})
        self.assertEqual(self.page(q="露营").status_code, 403)
        self.assertEqual(self.page().status_code, 200)
        self.bans["alice"] = {"mode": "full", "message": "封禁"}
        self.assertEqual(self.page(q="露营").json["code"], "ACCOUNT_BANNED")

    def test_open_film_and_migrate_old_saved_cards_without_reinterpreting_season_ids(self):
        fresh = self.page().json["items"][0]
        self.assertEqual(fresh["subject_id"], 49696)
        self.assertNotIn("anime_sources", fresh)
        self.assertEqual(self.feed.detail("uid-a", fresh["id"])["anime_sources"][0]["episode_id"], 912433)
        with self.feed.connection() as db:
            db.execute("DROP TABLE anime_catalog")
            db.execute("DELETE FROM posts")
            for key, title, season, request, digest in (
                    (1, "罗小黑战记", 1733, "oxygen-anime-1733", "seed"),
                    (9, "旧管理员推荐", 13603, "old-admin-card", "catalog")):
                db.execute("""INSERT INTO posts(id,uid,author,author_name,kind,title,text,created_at,season_id,request_id,digest)
                    VALUES(?,'','','JIMI','anime',?,'简介',1,?,?,?)""", (key, title, season, request, digest))
            db.execute("INSERT INTO reactions VALUES(9,'uid-a','favorite')")
        self.feed._ready = False
        self.assertEqual(self.feed.detail("", 1)["subject_id"], 13603)
        saved = self.page(saved=1).json["items"]
        self.assertEqual([(p["id"],p["subject_id"]) for p in saved], [("9", None)])
        self.feed.publish_anime(23456, "修正后的片名", "简介", "777 | 测试源 | https://media.example/ep.m3u8", post_id="9")
        self.feed._ready = False
        post = self.feed.detail("uid-a", 9)
        self.assertEqual((post["subject_id"], post["anime_sources"][0]["episode_id"], post["favorited"]), (23456,777,True))
        self.assertEqual(len(self.page().json["items"]), 3)
        with self.assertRaisesRegex(ValueError, "已发布"):
            self.feed.publish_anime(23456, "重复", "简介")
        for bad in ("abc", "777 | 视频 | file:///storage/private/secret", "777 | 片源 | https://name:pw@foo/v",
                    "777 | 片源 | https://host.invalid:abc/v", "777 | 片源 | https://host.invalid/v\tname"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.feed.publish_anime(333, "新片", "简介", bad)

    def test_remote_paged_admin_publish_detail_and_hide(self):
        self.assertNotEqual(self.client.get(PREFIX+"/sections/oxygen_posts").status_code,200)
        self.admin.set_enabled(True)
        self.admin.accounts.create("tester","fixture-control-password")
        admin_headers = {"Authorization":"Bearer "+self.admin.accounts.login("tester","fixture-control-password")["token"]}
        def get(path):
            return self.client.get(PREFIX+path,headers=admin_headers)
        def perform(action, revision, target, values):
            return self.client.post(PREFIX+"/actions/"+action, headers=admin_headers, json={
                "revision":revision,"target_id":target,"values":values,"confirmed":True,
                "request_id":uuid.uuid4().hex})
        forms = get("/manage/oxygen_posts").json
        self.assertEqual(forms["forms"][0]["id"],"oxygen.publish_anime")
        self.assertEqual(perform("oxygen.publish_anime",forms["revision"],"", {
            "subject_id":"12345","title":"测试片","description":"介"*90}).status_code,200)
        for _ in range(10):
            self.publish()
        rows = get("/sections/oxygen_posts").json
        self.assertTrue(rows["has_more"])
        self.assertEqual(len(rows["items"]),10)
        card = get("/sections/oxygen_posts?q=测试片").json["items"][0]
        self.assertEqual(len(card["text"]),64)
        path = "/sections/oxygen_posts/"+card["id"]
        self.assertEqual(len(get(path).json["item"]["text"]),90)
        form = get("/manage/oxygen_posts?target_id="+card["id"]).json
        self.assertEqual([f["id"] for f in form["forms"]], ["oxygen.edit_anime", "oxygen.hide"])
        self.assertEqual(perform("oxygen.edit_anime",form["revision"],card["id"],{
            "subject_id":"12345","title":"测试片","description":"新简介",
            "sources":"3701 | 正片 | https://media.example/episode.mp4"}).status_code,200)
        self.assertEqual(get(path).json["item"]["anime_sources"],[
            {"episode_id":3701,"name":"正片","url":"https://media.example/episode.mp4"}])
        form = get("/manage/oxygen_posts?target_id="+card["id"]).json
        self.assertEqual(perform("oxygen.hide",form["revision"],card["id"],{}).status_code,200)
        self.assertTrue(get(path).json["item"]["hidden"])
