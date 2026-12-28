"""GUI and service-layer tests. Run: python -m unittest test_gui"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from gui import services
from gui.main_window import MainWindow
from gui.worker import MonitorWorker

app = QApplication.instance() or QApplication([])


class ServiceTests(unittest.TestCase):
    def test_missing_readings_are_not_zero(self):
        view = services.build_view({"providers": {}, "overview": {}}, {})
        self.assertTrue(all(card[0] == "Unavailable" for card in view["cards"]))
        self.assertTrue(all(value is None for value in view["history"].values()))
        self.assertTrue(all(row[1] == "Not evaluated" for row in view["health"]))

    def test_stale_data_is_not_shown_as_current(self):
        snapshot = {"providers": {"gpu": {"status": "OK", "stale": True,
                                          "data": [{"usage_percent": 40}]}}}
        view = services.build_view(snapshot, {})
        self.assertEqual(view["cards"][2][0], "Unavailable")
        self.assertIn(("Graphics", "Stale"), view["providers"])

    def test_export_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "report.json"
            services.write_new(path, {"n": 1})
            with self.assertRaises(FileExistsError):
                services.write_new(path, {"n": 2})
            self.assertEqual(json.loads(path.read_text("utf-8")), {"n": 1})


class WindowTests(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(MonitorWorker, "start"):  # no hardware access in tests
            self.window = MainWindow()
        self.window.show()

    def tearDown(self):
        self.window.close()

    def test_every_tab_opens_at_minimum_size(self):
        self.window.resize(1000, 650)
        for name in self.window.names:
            self.window.go(name)
            app.processEvents()
            page = self.window.stack.currentWidget()
            self.assertIs(page, self.window.pages[name])
            self.assertLessEqual(page.widget().minimumSizeHint().width(), page.viewport().width())

    def test_empty_data_displays(self):
        view = services.build_view({"providers": {}, "overview": {}}, {})
        self.window.show_view(view)
        self.assertEqual(self.window.pages["Storage"].drives.rowCount(), 0)
        self.window.show_crashes(None, "No data")
        self.assertFalse(self.window.pages["Reports"].buttons["Incident report"].isEnabled())

    def test_long_incident_list_keeps_selection(self):
        page = self.window.pages["Reliability"]
        data = [((f"INC-{i:04d}", "t", "title", "high"), [], "notes") for i in range(500)]
        page.show_incidents(data, "500")
        page.incidents.selectRow(321)
        page.show_incidents(data, "500")
        self.assertEqual(page.selected_id(), "INC-0321")


if __name__ == "__main__":
    unittest.main()
