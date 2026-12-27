"""Offline checks for weather cache, bounded responses and cancelled page results."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import flet as ft
import jimi_weather as weather


def report():
    return {"current_condition": [{"temp_C": "15", "humidity": "60", "windspeedKmph": "18",
        "weatherCode": "113", "lang_zh": [{"value": "晴"}]}],
        "weather": [{"mintempC": "10", "maxtempC": "19"}],
        "nearest_area": [{"areaName": [{"value": "济南"}]}]}


class Response(io.BytesIO):
    headers = {}


class WeatherLifeTests(unittest.TestCase):
    def test_same_rounded_location_uses_one_cached_report_and_converts_wind_units(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "weather_cache.json"
            with patch.object(weather.request, "urlopen", return_value=Response(json.dumps(report()).encode())) as fetch:
                first = weather.fetch_weather(36.6712, 117.0211, path)
                second = weather.fetch_weather(36.6713, 117.0212, path)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(weather.summarize(first["entries"])["wind"], 5)
            self.assertEqual(first, second)
            self.assertEqual(first["region"], "济南")
            self.assertIn("/36.67,117.02?format=j1&lang=zh", fetch.call_args.args[0].full_url)

    def test_bad_primary_response_tries_only_official_fallback(self):
        with TemporaryDirectory() as directory, patch.object(weather.request, "urlopen",
                side_effect=[Response(b"upstream unavailable"), Response(json.dumps(report()).encode())]) as fetch:
            weather.fetch_weather(36, 117, Path(directory) / "weather_cache.json")
        self.assertEqual(fetch.call_count, 2)
        self.assertTrue(fetch.call_args.args[0].full_url.startswith("https://wttr.is/"))

    def test_incomplete_report_retries_and_optional_region_cannot_block_display(self):
        incomplete = dict(report(), weather=[])
        good = dict(report(), nearest_area=[{"areaName": ["invalid"]}])
        good["current_condition"][0]["lang_zh"] = [None]
        with TemporaryDirectory() as directory, patch.object(weather.request, "urlopen",
                side_effect=[Response(json.dumps(item).encode()) for item in (incomplete, good)]) as fetch:
            result = weather.fetch_weather(36, 117, Path(directory) / "weather_cache.json")
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(result["region"], "")
        self.assertEqual(weather.summarize(result["entries"])["temp"], 15)

    def test_corrupt_oversize_or_expired_cache_is_rejected(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "weather_cache.json"
            path.write_text("x" * (80 * 1024 + 1))
            self.assertIsNone(weather._read_cache(path))
            entry = weather._entries(report())
            with self.assertRaises(ValueError):
                weather.summarize(entry, now=weather._stamp(entry[0]["time"]) + 7 * 3600)
            entry[0]["temp"] = float("nan")
            with self.assertRaises(ValueError):
                weather.summarize(entry)

    def test_weather_card_uses_existing_components_and_stops_after_scope_change(self):
        with TemporaryDirectory() as directory:
            ui = SimpleNamespace(store=SimpleNamespace(root=directory), _cache_scope=lambda: "account-a",
                _stopped=False, _full_account_ban=False, _policy_pending=lambda: False,
                oxygen_active=True, active_tab="life", feature_enabled=lambda _: True,
                palette=SimpleNamespace(text="#000000", subtext="#666666", accent="#3366FF"),
                card=lambda content, **kwargs: ft.Container(content=content),
                primary_button=lambda label, on_click: ft.TextButton(label, on_click=on_click))
            model = ui._oxygen_weather = weather.Weather(ui)
            model.panel = ft.Container()
            model.paint(update=False)
            self.assertTrue(model.current())
            self.assertIsInstance(model.panel.content, ft.Container)
            ui._cache_scope = lambda: "account-b"
            self.assertFalse(model.current())
