"""Offline fixtures for the declarative HTML subset of Animeko subscriptions."""
import copy
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
import jimi_animeko_web as web


class AnimekoWebTests(unittest.TestCase):
    def setUp(self):
        web._CACHE.clear()
        self.cfg = {
            "searchUrl": "https://provider.example/find/?q={keyword}", "requestInterval": 0,
            "subjectFormatId": "a", "selectorSubjectFormatA": {"selectLists": ".entries > a"},
            "channelFormatId": "index-grouped",
            "selectorChannelFormatFlattened": {
                "selectChannelNames": ".tabs a[href^=#line]",
                "selectEpisodeLists": "#episodes > section", "selectEpisodesFromList": "a",
                "matchEpisodeSortFromName": r"第\s*(?<ep>.+)\s*[话集]"},
        }
        self.source = {"factoryId": "web-selector", "version": 2,
                       "arguments": {"name": "测试站", "searchConfig": self.cfg}}
        self.pages = {
            "https://provider.example/find/?q=Test": """<div class="entries">
                <a href="/other">Test II</a><a title="Test" href="show/one">详情</a></div>""",
            "https://provider.example/show/one": """<div class="tabs">
                <a href="#line1">原站</a><a href="#line2">直连</a></div><div id="episodes">
                <section><a href="10">第10集</a><a href="ep/01">第01话</a><a href="s">SP 1</a></section>
                <section><a href="javascript:void(0)">01</a><a href="https://cdn.example/e1.mp4?key=1">01</a></section>
                </div>""",
        }
        self.calls = []

    def discover(self, **kwargs):
        def fetch(url, deadline):
            self.calls.append(url)
            return BeautifulSoup(self.pages[url], "html.parser")
        with patch.object(web, "_html", side_effect=fetch), patch.object(web.ani, "subscription_document",
                return_value={"mediaSources": [self.source]}):
            return web.discover_pages("Test", {"sort": 1, "type": 0}, "https://sub.example/ani.json", **kwargs)

    def test_grouped_exact_title_episode_and_distinguish_provider_player_from_media(self):
        hits = self.discover()
        self.assertEqual(hits, [
            {"name": "测试站 · 原站", "url": "https://provider.example/show/ep/01", "web": True},
            {"name": "测试站 · 直连", "url": "https://cdn.example/e1.mp4?key=1",
             "referer": "https://provider.example/show/one"}])
        self.assertEqual(len(self.calls), 2)
        self.discover()
        self.assertEqual(len(self.calls), 3)  # search cached; fresh episode URL, including any expiring query
        self.cfg["selectorSubjectFormatA"]["selectLists"] = ".entries a[title]"
        self.discover()
        self.assertEqual(len(self.calls), 5)  # edited rule invalidates its cache

    def test_indexed_and_separate_episode_link_selectors(self):
        self.cfg.update({"subjectFormatId": "indexed",
                         "selectorSubjectFormatIndexed": {"selectNames": ".name", "selectLinks": ".link"},
                         "channelFormatId": "no-channel", "selectorChannelFormatNoChannel": {
                             "selectEpisodes": "ul li b", "selectEpisodeLinks": "ul li a"}})
        self.pages["https://provider.example/find/?q=Test"] = """
            <b class="name">Test</b><a class="link" href="/season/1">进入</a>"""
        self.pages["https://provider.example/season/1"] = """
            <ul><li><b>第11话</b><a href="11">观看</a></li><li><b>01</b><a href="#first">观看</a></li></ul>"""
        self.assertEqual(self.discover(), [{"name": "测试站", "web": True, "url": "https://provider.example/season/1#first"}])
        self.cfg["selectorSubjectFormatIndexed"]["selectNames"] = ".missing"
        self.assertEqual(self.discover(), [])

    def test_unsupported_rules_and_untrusted_href_do_not_run_or_leave_provider(self):
        for target in ("//other.example/embed", "javascript:alert(5)", "file:///tmp/v.mp4", "https://127.0.0.1/v.m3u8",
                       "https://provider.example/stream.MPD?token=1"):
            self.pages["https://provider.example/show/one"] = f'<div id="episodes"><section><a href="{target}">1</a></section></div>'
            self.assertEqual(self.discover(), [])
        self.cfg["selectorChannelFormatFlattened"]["matchEpisodeSortFromName"] = "(a+)+$"
        self.assertEqual(self.discover(), [])
        self.cfg["channelFormatId"] = "flat"
        self.assertEqual(self.discover(), [])

    def test_exact_name_reused_for_a_remake_is_not_a_unique_match(self):
        self.pages["https://provider.example/find/?q=Test"] = """
            <div class="entries"><a href="/old">Test</a><a href="/remake">Test</a></div>"""
        self.assertEqual(self.discover(), [])
        self.assertEqual(len(self.calls), 1)

    def test_unreachable_source_does_not_block_working_source_or_specials(self):
        failed = copy.deepcopy(self.source)
        failed["arguments"]["searchConfig"]["searchUrl"] = "https://dead.example/?q={keyword}"
        def fetch(url, _):
            if url.startswith("https://dead.example/"):
                raise web.ani.SourceError("离线")
            return BeautifulSoup(self.pages[url], "html.parser")
        with patch.object(web, "_html", side_effect=fetch), patch.object(web.ani, "subscription_document",
                return_value={"mediaSources": [failed, self.source]}):
            self.assertEqual(len(web.discover_pages("Test", {"sort": 1})), 2)
            self.assertEqual(web.discover_pages("Test", {"sort": 1, "type": 1}), [])
