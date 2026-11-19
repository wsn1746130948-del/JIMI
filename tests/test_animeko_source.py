"""Offline fixtures for public Bangumi and Animeko v2 json-api wire formats."""

import json
import unittest
from unittest.mock import patch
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
