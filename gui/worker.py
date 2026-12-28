"""Monitoring thread (Phase 17). The engine is created, polled and closed here only."""
import ctypes
import sys
import time

from PySide6.QtCore import QThread, Signal

from . import services


class MonitorWorker(QThread):
    updated = Signal(dict)
    events_loaded = Signal(list, str)
    failed = Signal(str)
    crashes_loaded = Signal(object, str)

    def __init__(self, interval=3):
        super().__init__()
        self.interval = interval
        self.crash_report = None

    def set_interval(self, seconds):
        self.interval = seconds

    def run(self):
        com = False
        if sys.platform == "win32":  # WMI needs COM on non-GUI threads
            com = ctypes.windll.ole32.CoInitialize(None) in (0, 1)
        try:
            from core.monitoring_engine import MonitoringEngine
            self.load_events()
            events_at, crashes_at = time.monotonic(), None
            with MonitoringEngine(intervals={"processes": 3.0, "sensors": 3.0}) as engine:
                while not self.isInterruptionRequested():
                    started = time.monotonic()
                    snapshot = engine.poll()
                    if crashes_at is None or time.monotonic() - crashes_at > 300:
                        self.load_crashes()
                        crashes_at = time.monotonic()
                    try:
                        health = services.assess(snapshot, self.crash_report)
                    except Exception as exc:
                        health = {}
                        self.failed.emit(f"Health evaluation failed: {exc}")
                    self.updated.emit(services.build_view(snapshot, health))
                    if time.monotonic() - events_at > 60:
                        self.load_events()
                        events_at = time.monotonic()
                    while (time.monotonic() - started < self.interval
                           and not self.isInterruptionRequested()):
                        self.msleep(100)
        except Exception as exc:
            self.failed.emit(f"Monitoring stopped: {type(exc).__name__}: {exc}")
        finally:
            if com:
                ctypes.windll.ole32.CoUninitialize()

    def load_crashes(self):
        try:
            self.crash_report, note = services.analyze_crashes()
        except Exception as exc:
            self.crash_report, note = None, f"Crash analysis failed: {exc}"
        self.crashes_loaded.emit(self.crash_report, note)

    def load_events(self):
        try:
            self.events_loaded.emit(*services.load_events())
        except Exception as exc:
            self.events_loaded.emit([], f"Event database could not be read: {exc}")
