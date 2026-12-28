"""Small reusable widgets shared by the pages."""
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel,
                               QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import theme

STATUS_COLORS = {
    "Healthy": theme.GREEN, "OK": theme.GREEN, "Passed": theme.GREEN,
    "Warning": theme.AMBER, "Degraded": theme.AMBER, "Stale": theme.AMBER,
    "Critical": theme.RED, "Error": theme.RED, "Failed": theme.RED,
}


def label(text, name=None, color=None, wrap=False):
    widget = QLabel(str(text))
    if name:
        widget.setObjectName(name)
    if color:
        widget.setStyleSheet(f"color: {color};")
    widget.setWordWrap(wrap)
    return widget


def status(text):
    """Status is written in words, so color is never the only cue."""
    return label(f"●  {text}", color=STATUS_COLORS.get(text, theme.GREY))


def set_status(widget, text):
    widget.setText(f"●  {text}")
    widget.setStyleSheet(f"color: {STATUS_COLORS.get(text, theme.GREY)};")


class Card(QFrame):
    def __init__(self, title=None, note=None):
        super().__init__()
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(16, 14, 16, 14)
        self.body.setSpacing(8)
        if title:
            self.body.addWidget(label(title, "cardTitle"))
        if note:
            self.body.addWidget(label(note, "muted", wrap=True))


class MetricCard(Card):
    def __init__(self, title, value, note, color, state=None):
        super().__init__()
        self.setMinimumWidth(200)
        bar = QFrame()
        bar.setFixedSize(36, 3)
        bar.setStyleSheet(f"background: {color};")
        self.body.addWidget(bar)
        self.body.addWidget(label(title, "muted"))
        self.value = label(value, "value")
        self.note = label(note, "muted", wrap=True)
        self.state = status(state or "Waiting")
        for widget in (self.value, self.note, self.state):
            self.body.addWidget(widget)

    def update_values(self, value, note, state):
        self.value.setText(value)
        self.note.setText(note)
        set_status(self.state, state)


class Chart(QWidget):
    """Line chart. A None in the values leaves a gap, never a zero."""

    def __init__(self, values, unit="%", maximum=100, color=theme.AMBER):
        super().__init__()
        self.values, self.unit, self.maximum, self.color = values, unit, maximum, color
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_data(self, values, unit, maximum):
        self.values, self.unit, self.maximum = values, unit, maximum
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        left, right, top, bottom = 46, self.width() - 6, 10, self.height() - 12
        for i in range(5):
            y = bottom - i * (bottom - top) / 4
            p.setPen(QColor(theme.LINE))
            p.drawLine(QPointF(left, y), QPointF(right, y))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QPointF(0, y + 4), f"{self.maximum * i / 4:.0f}{self.unit}")
        step = (right - left) / max(1, len(self.values) - 1)
        path, drawing = QPainterPath(), False
        for i, value in enumerate(self.values):
            if value is None:
                drawing = False
                continue
            point = QPointF(left + i * step, bottom - value / self.maximum * (bottom - top))
            path.lineTo(point) if drawing else path.moveTo(point)
            drawing = True
        p.setPen(QPen(QColor(self.color), 2))
        p.drawPath(path)


class Table(QTableWidget):
    def __init__(self, headers, rows, stretch=-1):
        super().__init__(len(rows), len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.verticalHeader().hide()
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setWordWrap(False)
        self.set_rows(rows)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(stretch % len(headers), QHeaderView.ResizeMode.Stretch)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.fit()

    def set_rows(self, rows):
        self.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                item = self.item(r, c)
                if item is None:
                    item = QTableWidgetItem()
                    self.setItem(r, c, item)
                if item.text() != str(value):
                    item.setText(str(value))
                    item.setToolTip(str(value))
                    item.setForeground(QColor(STATUS_COLORS.get(str(value), theme.TEXT)))
        self.fit()

    def fit(self):
        self.setFixedHeight(min(360, 40 + 31 * self.rowCount()))  # no empty space below


class TableCard(Card):
    def __init__(self, title, headers, rows, note=None, stretch=-1):
        super().__init__(title, note)
        self.table = Table(headers, rows, stretch)
        self.body.addWidget(self.table)
        self.body.addStretch()


def row(*widgets, stretch=None):
    box = QWidget()
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)
    for i, widget in enumerate(widgets):
        layout.addWidget(widget, stretch[i] if stretch else 1)
    return box
