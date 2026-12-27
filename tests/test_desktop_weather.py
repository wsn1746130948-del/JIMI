"""Offline desktop weather tests. No production account, GPS, or weather service."""
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from jimi_desktop_weather import REGIONS, _forecast, find_place, get_report, remember_place, saved_places


class DesktopWeatherTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "places.json"

    def test_catalogue_selection_and_custom_places(self):
        self.assertEqual(len(REGIONS), 34)
        self.assertGreater(sum(map(len, REGIONS.values())), 450)
        self.assertEqual(find_place("南通", "江苏省"), ("江苏省", "南通市"))
        self.assertEqual(find_place("巴黎", ""), ("", "巴黎"))
        self.assertIn("台中市", REGIONS["台湾省"])
        with patch.dict(REGIONS, {"测试省": {"和平区": (1, 2)}}), self.assertRaisesRegex(ValueError, "同名"):
            find_place("和平区", "")
        with self.assertRaises(ValueError):
            find_place("https://invalid.test", "")
        places = []
        for n in range(12):
            places = remember_place(self.file, places, ("", f"Region {n}"))
        self.assertEqual(saved_places(self.file), places)
        self.assertEqual(len(places), 8)
        self.file.write_text('{"places":[["bad",{}],42]}')
        self.assertEqual(saved_places(self.file), [])

    def test_coordinate_outage_uses_dated_forecast_and_only_rounded_cache(self):
        start = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        packet = {"init": start.strftime("%Y%m%d%H"), "product": "civil",
                  "dataseries": [{"timepoint": 0, "temp2m": 15, "weather": "rainday"}]}
        with patch("jimi_weather.fetch_weather", side_effect=OSError), \
             patch("jimi_desktop_weather._read_weather_json", return_value=packet) as download:
            for _ in range(2):
                report = get_report(("", ""), self.file, (32.040123, 118.790123))
                self.assertTrue(report["forecast"])
                self.assertTrue(report["valid_at"])
                self.assertEqual(report["description"], "雨")
            self.assertEqual(download.call_count, 1)
            self.assertEqual(download.call_args.args[1]["lon"], 118.79)
            self.assertNotIn("790123", self.file.with_name("forecast.json").read_text())
        packet.update(init=(start - timedelta(days=5)).strftime("%Y%m%d%H"))
        with patch("jimi_desktop_weather._read_weather_json", return_value=packet), self.assertRaisesRegex(ValueError, "过期"):
            _forecast((0, 0), self.file, "")

    def test_free_text_uses_named_search_on_submission(self):
        packet = {"current_condition": [{"temp_C": "10", "humidity": "50", "windspeedKmph": "18",
                                         "weatherCode": "113"}],
                  "weather": [{"mintempC": "5", "maxtempC": "15"}]}
        with patch("jimi_desktop_weather._read_weather_json", return_value=packet) as query:
            report = get_report(("", "New York"), self.file)
        self.assertEqual(report["region"], "New York")
        self.assertEqual(report["temp"], 10)
        self.assertTrue(query.call_args.args[0].endswith("/New%20York"))

    def test_manual_position_and_cancelled_position_request(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtPositioning import QGeoPositionInfoSource
        from PySide6.QtWidgets import QApplication, QMessageBox
        from jimi_desktop_oxygen import DesktopOxygenLife

        app = QApplication.instance() or QApplication([])
        class Source(QObject):
            positionUpdated = Signal(object)
            errorOccurred = Signal(object)

            def requestUpdate(self, timeout):
                self.timeout = timeout

        source = Source()
        future = Future()
        with patch("jimi_desktop_oxygen._POOL.submit", return_value=future) as submit, \
             patch.object(QGeoPositionInfoSource, "createSource", return_value=source) as gps, \
             patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as consent:
            view = DesktopOxygenLife(None, self.file.parent, account="local-a")
            view.activate()
            view._locate_once()
            gps.assert_not_called()
            view._province.setCurrentText("江苏省")
            view._city.setEditText("南通")
            view._lookup()
            self.assertEqual(submit.call_args.args[1], ("江苏省", "南通市"))
            future.set_result({"forecast": True, "region": "南通市", "temp": 21, "description": "晴",
                               "valid_at": "08-01 08:00"})
            app.processEvents()
            self.assertIn("预报", view._details.text())
            other = DesktopOxygenLife(None, self.file.parent, account="local-b")
            self.assertEqual(other._recent, [])
            restored = DesktopOxygenLife(None, self.file.parent, account="local-a")
            self.assertEqual(restored._city.currentText(), "南通市")
            consent.return_value = QMessageBox.StandardButton.Yes
            view._locate_once()
            gps.assert_called_once_with("winrt", view)
            self.assertEqual(source.timeout, 12000)
            source.errorOccurred.emit(QGeoPositionInfoSource.Error.AccessError)
            self.assertIn("权限", view._status.text())
            self.assertFalse(view._settings.isHidden())
            future = Future()
            self.assertTrue(future.set_running_or_notify_cancel())
            submit.return_value = future
            gps.return_value = Source()
            pin = Mock()
            pin.coordinate.return_value.isValid.return_value = True
            pin.coordinate.return_value.latitude.return_value = 29.5
            pin.coordinate.return_value.longitude.return_value = 106.5
            view._locate_once()
            gps.return_value.positionUpdated.emit(pin)
            self.assertEqual(submit.call_args.args[-1], (29.5, 106.5))
            view.deactivate()
            future.set_result({"forecast": True, "region": "不会显示", "temp": 0, "description": "", "valid_at": ""})
            app.processEvents()
            self.assertEqual(view._place.text(), "南通市")
            for widget in (view, other, restored):
                widget.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
