"""Ranger main window: navigation shell around the page layouts."""
import ctypes
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QHBoxLayout, QMainWindow,
                               QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from . import services, theme
from .components import label
from .pages import PAGES
from .worker import MonitorWorker

ASSETS = Path(__file__).resolve().parent / "assets"


def brand_logo(screen_ratio, height=34):
    """The Ranger logo, scaled sharply for the screen's pixel density."""
    widget = label("", "brand")
    image = QPixmap(str(ASSETS / "logo.png"))
    if image.isNull():  # never leave the corner empty
        widget.setText("Ranger")
        return widget
    image = image.scaledToHeight(round(height * screen_ratio),
                                 Qt.TransformationMode.SmoothTransformation)
    image.setDevicePixelRatio(screen_ratio)
    widget.setPixmap(image)
    widget.setAccessibleName("Ranger")
    return widget


class ExportTask(QThread):
    """Writes one report away from the GUI thread."""
    done = Signal(str, str, str)  # kind, path, error

    def __init__(self, kind, path, data):
        super().__init__()
        self.kind, self.path, self.data = kind, path, data

    def run(self):
        try:
            services.write_new(self.path, self.data)
            self.done.emit(self.kind, self.path, "")
        except FileExistsError:
            self.done.emit(self.kind, self.path, "That file already exists. Choose another name.")
        except Exception as exc:
            self.done.emit(self.kind, self.path, str(exc))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Ranger | System Intelligence")
        self.resize(1280, 800)
        self.setMinimumSize(1000, 650)
        QApplication.instance().setStyleSheet(theme.STYLESHEET)
        if sys.platform == "win32":  # otherwise the taskbar shows the Python icon
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Ranger.Monitor")
        icon = QIcon(str(ASSETS / "icon.png"))
        self.setWindowIcon(icon)
        QApplication.instance().setWindowIcon(icon)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        bar = QWidget()
        bar.setObjectName("navBar")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        nav = QHBoxLayout(bar)
        nav.setContentsMargins(20, 0, 20, 0)
        nav.setSpacing(6)
        nav.addWidget(brand_logo(self.devicePixelRatioF()), 0, Qt.AlignmentFlag.AlignVCenter)
        nav.addSpacing(18)

        self.stack = QStackedWidget()
        self.tabs = QButtonGroup(self)
        self.names = list(PAGES)
        self.pages = {}
        for index, (name, build) in enumerate(PAGES.items()):
            tab = QPushButton(name)
            tab.setObjectName("tab")
            tab.setCheckable(True)
            tab.clicked.connect(lambda checked=False, n=name: self.go(n))
            self.tabs.addButton(tab, index)
            nav.addWidget(tab)
            self.pages[name] = build(self.go)
            self.stack.addWidget(self.pages[name])
        nav.addStretch()
        self.badge = label("Live", "badge")
        nav.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)
        nav.addSpacing(8)
        self.host = label("", "muted")
        nav.addWidget(self.host)

        layout.addWidget(bar)
        layout.addWidget(self.stack, 1)
        self.statusBar().showMessage("Starting monitoring...")

        self.last_update, self.problem = None, ""
        self.worker = MonitorWorker(self.pages["Settings"].interval.value())
        self.raw, self.crash_report, self.export_task = None, None, None
        self.worker.crashes_loaded.connect(self.show_crashes)
        self.pages["Reports"].export_requested.connect(self.export)
        self.worker.updated.connect(self.show_view)
        self.worker.events_loaded.connect(self.pages["Overview"].show_events)
        self.worker.failed.connect(self.show_problem)
        self.pages["Settings"].interval_changed.connect(self.worker.set_interval)
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.show_freshness)
        self.clock.start(1000)
        self.go("Overview")
        self.worker.start()

    def show_view(self, view):
        self.last_update = (time.monotonic(), time.strftime("%H:%M:%S"))
        self.host.setText(view["host"] or "")
        self.raw = view["raw"]
        for name in ("Overview", "Monitoring", "Hardware", "Storage", "Health"):
            self.pages[name].show_view(view)
        self.enable_exports()
        self.show_freshness()

    def show_crashes(self, report, note):
        self.crash_report = report
        data = services.incident_rows(report) if report else []
        self.pages["Reliability"].show_incidents(data, note)
        self.enable_exports()

    def enable_exports(self):
        buttons = self.pages["Reports"].buttons
        busy = self.export_task is not None and self.export_task.isRunning()
        ready = self.raw is not None and not busy
        buttons["Health report"].setEnabled(ready and bool(self.raw["health"]))
        buttons["Diagnostic export"].setEnabled(ready)
        buttons["Incident report"].setEnabled(
            not busy and bool(self.crash_report and self.crash_report["incidents"]))

    def export_data(self, kind):
        if kind == "Health report":
            return self.raw["health"]
        if kind == "Incident report":
            from core.incident_report import build_incident_report
            selected = self.pages["Reliability"].selected_id()
            return build_incident_report(self.crash_report, selected)
        return {"snapshot": self.raw["snapshot"], "health": self.raw["health"],
                "crash_analysis": self.crash_report}

    def export(self, kind):
        page = self.pages["Reports"]
        name = f"ranger_{kind.lower().replace(' ', '_')}_{datetime.now():%Y%m%d_%H%M%S}.json"
        path, _ = QFileDialog.getSaveFileName(
            self, f"Save {kind.lower()}", name, "JSON (*.json)",
            options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        try:
            data = self.export_data(kind)
        except Exception as exc:
            page.result.setText(f"Export failed: {exc}")
            return
        self.export_task = ExportTask(kind, path, data)
        self.export_task.done.connect(self.export_done)
        self.enable_exports()
        self.export_task.start()

    def export_done(self, kind, path, error):
        page = self.pages["Reports"]
        if error:
            page.result.setText(f"Export failed: {error}")
        else:
            page.result.setText(f"Saved {path}")
            page.exports.insert(0, (kind, time.strftime("%H:%M:%S"), path))
            page.history.set_rows(page.exports)
        self.export_task.wait()
        self.enable_exports()

    def show_problem(self, message):
        self.problem = message
        self.show_freshness()

    def show_freshness(self):
        if self.last_update is None:
            text = "Collecting the first readings..."
        else:
            age = time.monotonic() - self.last_update[0]
            text = f"Last update {self.last_update[1]}"
            if age > max(10, self.worker.interval * 3):
                text = f"Readings are stale. {text} ({age:.0f} s ago)"
        self.statusBar().showMessage(f"{self.problem}   {text}".strip())

    def closeEvent(self, event):
        self.clock.stop()
        self.worker.requestInterruption()
        self.worker.wait()
        if self.export_task:
            self.export_task.wait()
        super().closeEvent(event)

    def go(self, name):
        index = self.names.index(name)
        self.stack.setCurrentIndex(index)
        self.tabs.button(index).setChecked(True)
