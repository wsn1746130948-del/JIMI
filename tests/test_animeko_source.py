"""Offline fixtures for public Bangumi and Animeko v2 json-api wire formats."""

import json
import unittest
from datetime import date, timedelta
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import jimi_animeko as ani


def subscription():
    return {"schemaVersion": 2, "mediaSources": [
        {"factoryId": "web-selector", "arguments": {}},
        {"id": "demo", "version": 1, "factoryId": "json-api", "arguments": {
            "name": "动画片库", "searchConfig": {
                "baseUrl": "https://author.example.org", "headers": "ApiKey: publisher", "requestInterval": 0,
                "search": {"request": {"url": "/search", "method": "POST", "body": '{"q":"{keyword}","page":{page}}'},
                           "selectItems": "$.shows[*]", "selectName": "$.title", "selectId": "$.id",
                           "subjectUrlTemplate": "https://website.example.org/show/{id}"},
                "subject": {"request": {"url": "/episodes?id={id}"}, "channelFormatId": "grouped",
                            "channelFormatGrouped": {"selectChannels": "$.sources[*]", "selectChannelName": "$.name"},
                            "episodes": {"selectEpisodes": "$.episodes[*]", "selectSort": "$.episode_number",
                                         "selectType": "$.kind", "selectName": "$.title", "selectId": "$.id",
                                         "episodeUrlTemplate": "https://website.example.org/{subjectId}/{id}"}},
                "play": {"request": {"url": "/play/{id}", "method": "POST", "body": '{"id":"{id}"}'},
                         "selectCandidates": "$.streams[*]", "selectCandidateChannel": "$.channel", "selectVideoUrl": "$.url",
                         "fallbackToFirstCandidate": False, "referer": "{url}"}}}},
    ]}


class AnimekoSourceTests(unittest.TestCase):
    def setUp(self):
        ani._manifest.cache_clear()
        ani._names.cache_clear()
        ani._recommendation_page.cache_clear()
        ani._cover_cache.clear()
        ani._thumbnail_cache.clear()
        ani._subject_cache.clear()
        self.manifest = subscription()
        self.title = 'Test "animation"'
        self.calls = []
        self.reply = {"title": self.title, "id": 19}
        self.episodes = [{"kind": "sp", "episode_number": 1, "id": "special", "title": "花絮"},
                         {"kind": "main", "episode_number": 1, "id": "abc", "title": "正片"}]
        self.streams = [{"channel": "乙", "url": "https://cdn.example.org/b.m3u8"},
                        {"channel": "甲", "url": "https://cdn.example.org/a.mp4"}]
        mock_read = patch.object(ani, "_read", side_effect=self.fetch)
        self.read = mock_read.start()
        self.addCleanup(mock_read.stop)

    def fetch(self, url, *, body=None, headers=None, timeout=7):
        self.calls.append((url, body, headers))
        if url == ani.DEFAULT_SUBSCRIPTION:
            return self.manifest
        path = urlsplit(url).path
        if path == "/search":
            self.assertEqual(json.loads(body)["page"], 1)
            return {"shows": [self.reply]}
        if path == "/episodes":
            self.assertEqual(parse_qs(urlsplit(url).query), {"id": ["19"]})
            return {"sources": [{"name": channel, "episodes": self.episodes} for channel in ("甲", "乙", "丙")]}
        if path == "/play/abc":
            return {"streams": self.streams}
        raise AssertionError(url)

    def test_real_subscription_layout_quoted_title_grouped_channels_fresh_streams(self):
        args = self.title, {"sort": 1, "type": 0}
        result = ani.discover(*args)
        self.assertEqual([row["name"] for row in result], ["动画片库 · 甲", "动画片库 · 乙"])
        self.assertEqual(result[1], {"name": "动画片库 · 乙", "url": self.streams[0]["url"],
                                     "referer": "https://website.example.org/19/abc"})
        self.assertEqual(json.loads(self.calls[1][1])["q"], self.title)
        self.assertEqual(self.calls[-1][2]["ApiKey"], "publisher")
        self.streams[0]["url"] = "https://cdn.example.org/renewed.m3u8"
        self.assertEqual(ani.discover(*args)[1]["url"], self.streams[0]["url"])
        self.assertEqual(sum(url == ani.DEFAULT_SUBSCRIPTION for url, _, _ in self.calls), 1)
        self.assertEqual(sum(url.endswith("/play/abc") for url, _, _ in self.calls), 2)
        self.assertNotIn("publisher", str(result))

    def test_never_picks_wrong_season_or_special(self):
        self.reply["title"] = self.title + " 第二季"
        self.assertEqual(ani.discover(self.title, {"sort": 1}), [])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(ani.discover(self.title, {"sort": 1, "type": 2}), [])
        self.assertEqual(len(self.calls), 2)

    def test_public_catalogue_search_filters_non_anime_and_untrusted_covers(self):
        cover = "https://lain.bgm.tv/r/640/pic/cover/l/12/ab/321_t.jpg"
        item = {"id": 321, "type": 2, "name_cn": "片名", "summary": "简介",
                "images": {"large": "https://lain.bgm.tv.attacker.invalid/pic/cover/l/a.jpg", "common": cover}}
        self.read.side_effect = None
        self.read.return_value = {"data": [item, {**item, "id": 322, "type": 1},
                                          {**item, "id": 323, "nsfw": True}, item]}
        results = ani.search_subjects("片名")
        self.assertEqual(results, [{"subject_id": 321, "title": "片名", "text": "简介", "cover_url": cover}])
        self.assertEqual(json.loads(self.read.call_args.kwargs["body"]),
                         {"keyword": "片名", "sort": "match", "filter": {"type": [2], "nsfw": False}})
        self.assertEqual(ani.cover_url("https://lain.bgm.tv/pic/cover/l/../../other.jpg"), "")
        self.assertEqual(ani.cover_url("https://lain.bgm.tv@attacker.invalid/pic/cover/l/a.jpg"), "")

    def test_metadata_cache_is_bounded_to_normalized_subject_data(self):
        self.read.side_effect = None
        self.read.return_value = {"id": 321, "type": 2, "name": "原名", "summary": "文" * 750, "tags": ["x"],
                                 "images": {"large": "https://lain.bgm.tv/pic/cover/l/ab/321.jpg"}}
        metadata = ani.subject_metadata(321)
        self.assertEqual(len(metadata["text"]), 700)
        self.assertNotIn("tags", metadata)
        metadata["title"] = "卡片临时覆盖"
        self.assertEqual(ani.subject_metadata(321)["title"], "原名")
        self.read.assert_called_once_with("https://api.bgm.tv/v0/subjects/321")

    def test_recommendations_filter_public_anime_and_page_by_upstream_records(self):
        cover = "https://lain.bgm.tv/pic/cover/l/ab/321.jpg"
        item = {"id": 321, "type": 2, "name_cn": "新番", "images": {"large": cover}, "nsfw": False}
        today = date(2026, 11, 21)
        mock_date = patch.object(ani, "date")
        mock_date.start().today.return_value = today
        self.addCleanup(mock_date.stop)
        self.read.side_effect = [
            {"total": 26, "data": [item, item, {**item, "id": 322, "nsfw": True},
                                  {**item, "id": 323, "type": 1},
                                  {**item, "id": 324, "images": {}}]},
            {"total": 26, "data": [{**item, "id": 325, "nsfw": True}]},
            {"total": 26, "data": [{**item, "id": 326, "rating": {"score": 8.7}}]},
        ]
        rows, next_offset = ani.browse_recommended_anime("recent", 0)
        self.assertEqual([row["subject_id"] for row in rows], [321])
        self.assertEqual(next_offset, 5)
        rows[0]["title"] = "不应污染缓存"
        self.assertEqual(ani.browse_recommended_anime("recent", 0)[0][0]["title"], "新番")
        self.assertEqual(ani.browse_recommended_anime("recent", 5), ([], 6))
        rows, next_offset = ani.browse_recommended_anime("ranked", 25)
        self.assertEqual(rows[0]["score"], 8.7)
        self.assertIsNone(next_offset)

        recent, _, ranked = self.read.call_args_list
        self.assertEqual(recent.args, ("https://api.bgm.tv/v0/search/subjects?limit=20&offset=0",))
        self.assertEqual(json.loads(recent.kwargs["body"]), {
            "keyword": "", "sort": "heat", "filter": {"type": [2], "nsfw": False,
                "air_date": [f">={today - timedelta(days=120)}", f"<{today + timedelta(days=1)}"]},
        })
        self.assertTrue(ranked.args[0].endswith("limit=20&offset=25"))
        body = json.loads(ranked.kwargs["body"])
        self.assertEqual(body["sort"], "score")
        self.assertEqual(body["filter"]["rating"], [">=8"])
        self.assertEqual(body["filter"]["rating_count"], [">=100"])

    def test_missing_cover_metadata_does_not_pin_the_partial_response(self):
        art = "https://lain.bgm.tv/pic/cover/l/ab/321.jpg"
        self.read.side_effect = [{"id": 321, "type": 2, "name": "原名"},
                                {"id": 321, "type": 2, "name": "原名", "images": {"large": art}}]
        self.assertEqual(ani.subject_metadata(321)["cover_url"], "")
        self.assertEqual(ani.subject_metadata(321)["cover_url"], art)
        self.assertEqual(self.read.call_count, 2)

    def test_cover_download_is_bounded_cached_and_invalidatable(self):
        original = "https://lain.bgm.tv/pic/cover/l/ab/321.jpg"
        resized = "https://lain.bgm.tv/r/400/pic/cover/l/ab/321.jpg"
        response = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = resized
        response.headers = Message()
        response.headers["Content-Type"] = "image/jpeg"
        picture = b"\xff\xd8\xfftiny-fixture\xff\xd9"
        response.read1.side_effect = [picture, b"", picture, b""]
        with patch.object(ani, "build_opener") as opener:
            opener.return_value.open.return_value = response
            first = ani.load_cover(original)
            self.assertEqual(ani.load_cover(original.replace("/pic/", "/r/800/pic/")), first)
            self.assertEqual(opener.return_value.open.call_count, 1)
            call = opener.return_value.open.call_args
            self.assertEqual(call.args[0].full_url, resized)
            self.assertLessEqual(call.kwargs["timeout"], 8)
            self.assertEqual(response.read1.call_count, 2)
            response.read1.assert_called_with(64 * 1024)
            ani.invalidate_cover(original)
            self.assertEqual(ani.load_cover(original), first)
            self.assertEqual(opener.return_value.open.call_count, 2)

    def test_cover_download_rejects_html_oversize_and_untrusted_redirect(self):
        art = "https://lain.bgm.tv/pic/cover/l/ab/321.jpg"
        response = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = art
        response.headers = Message()
        response.headers["Content-Type"] = "image/jpeg"
        with patch.object(ani, "build_opener") as opener:
            opener.return_value.open.return_value = response
            for invalid in (b"<html>blocked</html>", b"x" * (ani._MAX_COVER + 1)):
                response.read1.side_effect = ([invalid] if len(invalid) > ani._MAX_COVER else [invalid, b""]) * 3
                with self.assertRaises(ani.SourceError):
                    ani.load_cover(art)
                self.assertIsNone(ani.cached_cover(art))
            response.geturl.return_value = "https://attacker.invalid/cover.jpg"
            with self.assertRaises(ani.SourceError):
                ani.load_cover(art)

    def test_cover_falls_back_to_static_medium_when_resizer_times_out(self):
        art = "https://lain.bgm.tv/pic/cover/l/ab/321.jpg"
        fallback = "https://lain.bgm.tv/pic/cover/m/ab/321.jpg"
        picture = b"\xff\xd8\xffmedium-fixture\xff\xd9"
        response = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = fallback
        response.headers = Message()
        response.headers["Content-Type"] = "image/jpeg"
        response.headers["Content-Length"] = str(len(picture))
        response.read1.side_effect = [picture[:6], picture[6:], b""]
        with patch.object(ani, "build_opener") as opener:
            opener.return_value.open.side_effect = [TimeoutError(), response]
            self.assertEqual(ani.load_cover(art), picture)
            requested = [call.args[0].full_url for call in opener.return_value.open.call_args_list]
            self.assertEqual(requested, ["https://lain.bgm.tv/r/400/pic/cover/l/ab/321.jpg", fallback])
            self.assertEqual(ani.cached_cover(art), picture)
            self.assertEqual(ani.load_cover(art), picture)
            self.assertEqual(opener.return_value.open.call_count, 2)

    def test_thumbnail_recovers_by_subject_id_then_reuses_the_small_bytes(self):
        art = "https://lain.bgm.tv/pic/cover/l/ab/321.jpg"
        data = b"\xff\xd8\xffthumbnail\xff\xd9"
        with patch.object(ani, "_read_cover", side_effect=[ani.SourceError("old URL")] * 2 + [data]) as fetch:
            self.assertEqual(ani.load_thumbnail(321, art), data)
            self.assertEqual(ani.load_thumbnail(321, ""), data)
            self.assertEqual([c.args[0] for c in fetch.call_args_list], [
                "https://lain.bgm.tv/r/200/pic/cover/l/ab/321.jpg",
                "https://lain.bgm.tv/pic/cover/m/ab/321.jpg",
                "https://api.bgm.tv/v0/subjects/321/image?type=small"])
            self.assertTrue(all(c.kwargs["limit"] == ani._THUMBNAIL_MAX for c in fetch.call_args_list))
            self.assertIsNone(ani.cached_cover(321))

    def test_thumbnail_without_cover_url_can_use_medium_redirect(self):
        data = b"\xff\xd8\xffthumbnail\xff\xd9"
        with patch.object(ani, "_read_cover", side_effect=[ani.SourceError("resizer unavailable"), data]) as fetch:
            self.assertEqual(ani.load_thumbnail(321, ""), data)
            self.assertEqual([c.args[0] for c in fetch.call_args_list], [
                "https://api.bgm.tv/v0/subjects/321/image?type=small",
                "https://api.bgm.tv/v0/subjects/321/image?type=medium"])

    def test_subject_image_redirect_accepts_only_real_catalogue_covers(self):
        from urllib.request import Request
        req = Request("https://api.bgm.tv/v0/subjects/321/image?type=small")
        redirect = ani._CoverRedirect()
        ok = "https://lain.bgm.tv/r/200/pic/cover/l/ab/321.jpg"
        self.assertEqual(redirect.redirect_request(req, None, 302, "", {}, ok).full_url, ok)
        for bad in ("https://lain.bgm.tv/img/no_icon_subject.png", "https://other.invalid/abc.jpg"):
            with self.assertRaises(ani.SourceError):
                redirect.redirect_request(req, None, 302, "", {}, bad)

    def test_thumbnail_cache_respects_both_memory_and_item_limits(self):
        for sid in range(140):
            ani.remember_thumbnail(sid, bytes(30 * 1024))
        self.assertLessEqual(len(ani._thumbnail_cache), 64)
        self.assertLessEqual(sum(map(len, ani._thumbnail_cache.values())), 1536 * 1024)
        self.assertIsNone(ani.cached_thumbnail(0))
        self.assertIsNotNone(ani.cached_thumbnail(139))

    def test_cover_retry_is_bounded_and_truncated_or_wrong_mime_never_cached(self):
        art = "https://lain.bgm.tv/pic/cover/l/ab/321.jpg"
        picture = b"\xff\xd8\xfftiny-fixture\xff\xd9"
        response = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = art
        response.headers = Message()
        response.headers["Content-Type"] = "image/jpeg"
        response.headers["Content-Length"] = str(len(picture) + 2)
        with patch.object(ani, "build_opener") as opener:
            opener.return_value.open.return_value = response
            response.read1.side_effect = [picture, b""] * 3
            with self.assertRaisesRegex(ani.SourceError, "不完整.*重试"):
                ani.load_cover(art)
            self.assertEqual(opener.return_value.open.call_count, 3)
            self.assertIsNone(ani.cached_cover(art))
            del response.headers["Content-Length"]
            response.headers.replace_header("Content-Type", "image/png")
            response.read1.side_effect = [picture, b""] * 3
            with self.assertRaisesRegex(ani.SourceError, "格式无效"):
                ani.load_cover(art)
            self.assertIsNone(ani.cached_cover(art))

    def test_cover_slow_stream_exhausts_budget_without_unbounded_retry(self):
        art = "https://lain.bgm.tv/pic/cover/l/ab/321.jpg"
        response = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = art
        response.headers = Message()
        response.headers["Content-Type"] = "image/jpeg"
        response.read1.return_value = b"\xff\xd8\xff"
        with patch.object(ani, "build_opener") as opener, \
                patch.object(ani.time, "monotonic", side_effect=[0, 0, 0, 0, 21, 21, 21, 21]):
            opener.return_value.open.return_value = response
            with self.assertRaisesRegex(ani.SourceError, "超时.*重试"):
                ani.load_cover(art)
            self.assertEqual(opener.return_value.open.call_count, 1)
            self.assertEqual(response.read1.call_count, 1)
            self.assertIsNone(ani.cached_cover(art))

    def test_native_original_reference_is_reused_and_dropped_after_eviction(self):
        subject = 321
        with TemporaryDirectory(dir=Path("build").resolve()) as temp:
            path = Path(temp) / "poster.jpg"
            raw = b"\xff\xd8\xff" + b"a" * (220 * 1024) + b"\xff\xd9"
            path.write_bytes(raw)
            self.assertIsNone(ani.remember_animeko_cover(subject, raw))
            self.assertEqual(ani.remember_animeko_cover(subject, str(path)), str(path))
            self.assertEqual(Path(ani.cached_cover(subject)).read_bytes(), raw)
            path.unlink()
            self.assertIsNone(ani.cached_cover(subject))

    def test_aliases_work_direct_source_does_not_issue_play_request(self):
        self.reply["title"] = "原名"
        config = self.manifest["mediaSources"][1]["arguments"]["searchConfig"]
        config["subject"]["episodes"]["selectVideoUrl"] = "$.stream"
        self.episodes[1]["stream"] = "https://media.example.org/open.mp4"
        rows = ani.discover(self.title, {"sort": 1}, aliases=["原名"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], self.episodes[1]["stream"])
        self.assertFalse(any("/play/" in call[0] for call in self.calls))

    def test_duplicate_exact_titles_are_not_guessed(self):
        self.read.side_effect = [self.manifest, {"shows": [self.reply, {**self.reply, "id": 20}]}]
        self.assertEqual(ani.discover(self.title, {"sort": 1}), [])

    def test_bounded_lookup_errors_distinct_from_no_match(self):
        self.read.side_effect = ani.SourceError("片源暂时不可用")
        with self.assertRaisesRegex(ani.SourceError, "暂时不可用"):
            ani.discover(self.title, {"sort": 1})
        self.read.side_effect = self.fetch
        self.manifest["mediaSources"] = [{"factoryId": "web-selector"}]
        with self.assertRaisesRegex(ani.SourceError, "JSON API"):
            ani.discover(self.title, {"sort": 1})

    def test_unsafe_urls_and_cross_origin_credential_forwarding(self):
        for url in ("file:///tmp/key", "http://site.example", "https://user:p@site.example/x",
                    "https://localhost/shutdown", "https://169.254.169.254/metadata"):
            with self.subTest(url=url), self.assertRaises(ani.SourceError):
                ani._https(url)
        config = self.manifest["mediaSources"][1]["arguments"]["searchConfig"]
        config["search"]["request"]["url"] = "https://another.example.org"
        with self.assertRaisesRegex(ani.SourceError, "跨站"):
            ani.discover(self.title, {"sort": 1})
        self.assertEqual(len(self.calls), 1)

    def test_bangumi_catalogue_id_pagination_and_original_name(self):
        rows = [{"id": 912433, "sort": 1, "type": 0, "name": "正片"}]
        self.read.side_effect = [{"data": rows, "total": 3}, {"data": [], "total": 3},
                                 {"name_cn": "大雄兔", "name": "Big Buck BUNNY"}]
        episodes, cursor = ani.episodes(49696)
        self.assertEqual((episodes[0]["id"], cursor), (912433, 1))
        self.assertEqual(ani.episodes(49696, cursor), ([], None))
        self.assertEqual(ani.subject_names(49696), ("大雄兔", "Big Buck BUNNY"))
        self.assertEqual(ani.subject_names(49696), ("大雄兔", "Big Buck BUNNY"))
        self.assertEqual(self.read.call_count, 3)


if __name__ == "__main__":
    unittest.main()
