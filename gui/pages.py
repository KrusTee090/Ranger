"""The eight pages. They only display values prepared by services.py."""
from collections import deque

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFormLayout, QGridLayout, QPushButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget)

from . import theme
from .components import Card, Chart, MetricCard, TableCard, label, row, set_status, status

COLORS = [theme.AMBER, theme.PINK, theme.TEAL, theme.GREEN]


class Page(QScrollArea):
    """Scrolls when the window is too short, so nothing overlaps or clips."""

    def __init__(self, title, note):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(22, 18, 22, 22)
        self.body.setSpacing(12)
        self.body.addWidget(label(title, "title"))
        self.body.addWidget(label(note, "muted", wrap=True))
        self.setWidget(content)

    def add(self, widget):
        self.body.addWidget(widget)
        return widget


class CardGrid(QWidget):
    """Four cards in a row, or two by two when the window is narrow."""

    def __init__(self, cards):
        super().__init__()
        self.cards, self.columns = cards, 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(12)
        self.arrange(2)

    def arrange(self, columns):
        if columns != self.columns:
            self.columns = columns
            for i, card in enumerate(self.cards):
                self.grid.addWidget(card, i // columns, i % columns)

    def resizeEvent(self, event):
        self.arrange(4 if event.size().width() >= 1100 else 2)


UNITS = {"CPU usage": ("%", 100), "Memory usage": ("%", 100),
         "GPU usage": ("%", 100), "CPU temperature": ("°C", 110)}
CARD_TITLES = ("Processor", "Memory", "Graphics", "Drives")
PROVIDER_NAMES = ("System", "Sensors", "Graphics", "Storage", "Processes", "Rates", "Hardware")


class HistoryCard(Card):
    def __init__(self):
        super().__init__()
        self.history = {name: deque(maxlen=120) for name in UNITS}
        self.picker = QComboBox()
        self.picker.addItems(UNITS)
        self.picker.setAccessibleName("Metric shown in the chart")
        self.chart = Chart([], "%", 100)
        self.picker.currentTextChanged.connect(self.redraw)
        self.body.addWidget(row(label("Performance history", "cardTitle"), self.picker,
                                stretch=(1, 0)))
        self.body.addWidget(self.chart, 1)
        self.body.addWidget(label("Last 120 readings. Gaps mean no reading was available.",
                                  "muted", wrap=True))

    def push(self, values):
        for name, value in values.items():
            self.history[name].append(value)
        self.redraw()

    def redraw(self):
        name = self.picker.currentText()
        self.chart.set_data(list(self.history[name]), *UNITS[name])


class OverviewPage(Page):
    def __init__(self, go):
        super().__init__("Overview", "System health and recent Windows events.")
        self.cards = [MetricCard(title, "—", "Waiting for first reading", color)
                      for title, color in zip(CARD_TITLES, COLORS)]
        self.add(CardGrid(self.cards))
        self.history = HistoryCard()
        health = TableCard("Health by subsystem", ["Subsystem", "Status"],
                           [("Waiting", "Not evaluated")])
        self.health = health.table
        button = QPushButton("Open Health")
        button.clicked.connect(lambda: go("Health"))
        health.body.addWidget(button)
        health.body.addStretch()
        self.add(row(self.history, health, stretch=(2, 1)))
        events = TableCard("Recent Windows events", ["Time", "Event", "Source", "Level"], [],
                           stretch=1)
        self.events = events.table
        self.events_note = label("Loading...", "muted", wrap=True)
        events.body.addWidget(self.events_note)
        self.add(events)
        self.body.addStretch()

    def show_view(self, view):
        for card, values in zip(self.cards, view["cards"]):
            card.update_values(*values)
        self.history.push(view["history"])
        self.health.set_rows(view["health"])

    def show_events(self, rows, note):
        self.events.set_rows(rows[:8])
        self.events_note.setText(note)


class MonitoringPage(Page):
    def __init__(self, go):
        super().__init__("Monitoring", "Sensor readings, utilization and provider status.")
        self.history = HistoryCard()
        providers = Card("Providers", "Some sensors may need administrator rights.")
        self.providers = []
        for name in PROVIDER_NAMES:
            state = status("Waiting")
            self.providers.append(state)
            providers.body.addWidget(row(label(name), state))
        providers.body.addStretch()
        self.add(row(self.history, providers, stretch=(3, 1)))
        sensors = TableCard("Sensors", ["Sensor", "Device", "Value", "Status"], [], stretch=0)
        self.sensors = sensors.table
        self.sensors_note = label("Waiting for sensor readings.", "muted", wrap=True)
        sensors.body.addWidget(self.sensors_note)
        self.add(sensors)
        self.body.addStretch()

    def show_view(self, view):
        self.history.push(view["history"])
        for widget, (_, state) in zip(self.providers, view["providers"]):
            set_status(widget, state)
        self.sensors.set_rows(view["sensors"])
        self.sensors_note.setText("" if view["sensors"] else "No current sensor readings.")


class HardwarePage(Page):
    SECTIONS = ("Processor", "Graphics", "Motherboard", "Memory", "BIOS", "Operating system",
                "USB devices")

    def __init__(self, go):
        super().__init__("Hardware", "Static inventory. Live readings are on the Monitoring page.")
        self.note = self.add(label("Waiting for the hardware inventory.", "muted", wrap=True))
        self.tables = {}
        for title in self.SECTIONS:
            headers = (["Device", "Class", "Status"] if title == "USB devices"
                       else ["Item", "Property", "Value"])
            card = TableCard(title, headers, [], stretch=2)
            self.tables[title] = card.table
            self.add(card)
        self.body.addStretch()

    def show_view(self, view):
        for title, table in self.tables.items():
            table.set_rows(view["inventory"].get(title, []))
        self.note.setText(f"Inventory status: {view['inventory_state']}. "
                          "Empty tables mean nothing was reported.")


class StoragePage(Page):
    def __init__(self, go):
        super().__init__("Storage", "Select a drive to see its SMART attributes and findings.")
        self.note = self.add(label("Waiting for SMART data.", "muted", wrap=True))
        drives = TableCard("Drives", ["Drive", "Type", "Capacity", "SMART", "Temperature",
                                      "Assessment"], [], stretch=0)
        self.drives = drives.table
        self.add(drives)
        attributes = TableCard("SMART attributes", ["Attribute", "Value", "Context"], [],
                               stretch=2)
        findings = TableCard("Findings", ["Severity", "Finding", "Suggestion"], [], stretch=2)
        self.attributes, self.findings = attributes.table, findings.table
        self.add(findings)
        self.add(attributes)
        self.data = []
        self.drives.itemSelectionChanged.connect(self.show_drive)
        self.body.addStretch()

    def show_view(self, view):
        self.data = view["drives"]
        self.drives.set_rows([d[0] for d in self.data])
        if self.data and self.drives.currentRow() < 0:
            self.drives.selectRow(0)
        self.note.setText(f"Storage status: {view['storage_state']}." +
                          ("" if self.data else " No current drive data."))
        self.show_drive()

    def show_drive(self):
        index = self.drives.currentRow()
        found = 0 <= index < len(self.data)
        self.attributes.set_rows(self.data[index][1] if found else [])
        self.findings.set_rows(self.data[index][2] if found else [])


class ReliabilityPage(Page):
    def __init__(self, go):
        super().__init__("Reliability", "Select an incident to inspect its timeline. "
                                        "Events close in time do not prove a root cause.")
        self.note = self.add(label("Analyzing stored records...", "muted", wrap=True))
        incidents = TableCard("Incidents", ["ID", "Time", "Incident", "Confidence in type"], [],
                              stretch=2)
        self.incidents = incidents.table
        self.add(incidents)
        detail = Card("Assessment")
        self.detail = label("", wrap=True)
        detail.body.addWidget(self.detail)
        self.add(detail)
        timeline = TableCard("Event timeline", ["Time", "Source", "Event"], [], stretch=2)
        self.timeline = timeline.table
        self.add(timeline)
        self.data = []
        self.incidents.itemSelectionChanged.connect(self.show_incident)
        self.body.addStretch()

    def show_incidents(self, data, note):
        selected = self.selected_id()
        self.data = data
        self.note.setText(note)
        self.incidents.clearSelection()
        self.incidents.set_rows([d[0] for d in data])
        if data:
            ids = [d[0][0] for d in data]
            self.incidents.selectRow(ids.index(selected) if selected in ids else 0)
        self.show_incident()

    def selected_id(self):
        index = self.incidents.currentRow()
        return self.data[index][0][0] if 0 <= index < len(self.data) else None

    def show_incident(self):
        index = self.incidents.currentRow()
        found = 0 <= index < len(self.data)
        self.timeline.set_rows(self.data[index][1] if found else [])
        self.detail.setText(self.data[index][2] if found else "No incident selected.")


class HealthPage(Page):
    def __init__(self, go):
        super().__init__("Health", "Status, coverage and limitations for each subsystem. "
                                   "There is no overall score.")
        coverage = TableCard("Subsystems", ["Subsystem", "Status", "Coverage"], [], stretch=2)
        findings = TableCard("Findings", ["Severity", "Subsystem", "Finding", "Observed",
                                          "Threshold", "Rule"], [], stretch=2)
        limits = TableCard("Limitations", ["Subsystem", "Limitation"], [], stretch=1)
        self.coverage, self.findings, self.limits = coverage.table, findings.table, limits.table
        for card in (coverage, findings, limits):
            self.add(card)
        self.add(label("Insufficient data and Not evaluated do not mean healthy. Thresholds are "
                       "application defaults, not manufacturer limits.", "muted", wrap=True))
        self.body.addStretch()

    def show_view(self, view):
        for table, rows in zip((self.coverage, self.findings, self.limits),
                               view["health_details"]):
            table.set_rows(rows)


class ReportsPage(Page):
    export_requested = Signal(str)

    def __init__(self, go):
        super().__init__("Reports", "Export reports as JSON. Existing files are never replaced.")
        actions = Card("New report", "For an incident report, first select the incident on the "
                                     "Reliability page.")
        self.buttons = {}
        for kind in ("Health report", "Incident report", "Diagnostic export"):
            button = QPushButton(kind)
            button.setEnabled(False)
            button.clicked.connect(lambda checked=False, k=kind: self.export_requested.emit(k))
            self.buttons[kind] = button
        actions.body.addWidget(row(*self.buttons.values()))
        self.result = label("", "muted", wrap=True)
        actions.body.addWidget(self.result)
        actions.body.addWidget(label("Diagnostic exports include hardware identifiers and your "
                                     "PC name. Check them before sharing.", "muted", wrap=True))
        self.add(actions)
        history = TableCard("Exports this session", ["Report", "Time", "File"], [], stretch=2)
        self.history = history.table
        self.exports = []
        self.add(history)
        self.body.addStretch()


class SettingsPage(Page):
    interval_changed = Signal(int)

    def __init__(self, go):
        super().__init__("Settings", "Monitoring preferences.")
        card = Card("Monitoring")
        form = QFormLayout()
        store = QSettings("Ranger", "Ranger")
        self.interval = QSpinBox()
        self.interval.setRange(1, 60)
        self.interval.setValue(store.value("refresh_interval", 3, int))
        self.interval.setSuffix(" s")
        self.interval.setMaximumWidth(120)
        self.interval.valueChanged.connect(self.interval_changed)
        self.interval.valueChanged.connect(lambda v: store.setValue("refresh_interval", v))
        form.addRow("Refresh interval", self.interval)
        card.body.addLayout(form)
        card.body.addWidget(label("Default: 3 seconds. Slow sources such as SMART keep their "
                                  "own longer intervals.", "muted", wrap=True))
        self.add(card)
        self.add(Card("Permissions", "CPU temperature and some other sensors may need Ranger to "
                                     "be run as administrator. Unavailable readings are never "
                                     "shown as zero."))
        self.body.addStretch()


PAGES = {"Overview": OverviewPage, "Monitoring": MonitoringPage, "Hardware": HardwarePage,
         "Storage": StoragePage, "Reliability": ReliabilityPage, "Health": HealthPage,
         "Reports": ReportsPage, "Settings": SettingsPage}
