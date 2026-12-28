"""Colors and the application stylesheet (dark only)."""

BG, NAV, CARD, RAISED, LINE = "#121110", "#171614", "#1b1917", "#22201d", "#2e2a26"
TEXT, MUTED, AMBER = "#f2efea", "#a19a91", "#ffb454"
PINK, TEAL, GREEN, RED, GREY = "#e58fb1", "#7fc8c2", "#9bd67a", "#ff7a66", "#8a837a"

STYLESHEET = f"""
QWidget {{ color: {TEXT}; font-family: "Segoe UI"; font-size: 13px; background: transparent; }}
QMainWindow, #root {{ background: {BG}; }}
#navBar {{ background: {NAV}; border-bottom: 1px solid {LINE}; }}
#brand {{ color: {AMBER}; font-size: 22px; font-weight: 700; }}
#card {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 8px; }}
#title {{ font-size: 24px; font-weight: 600; }}
#cardTitle {{ font-size: 15px; font-weight: 600; }}
#value {{ font-size: 28px; font-weight: 600; }}
#muted {{ color: {MUTED}; }}
#badge {{ color: {AMBER}; border: 1px solid #7a5424; border-radius: 10px; padding: 2px 10px; }}
QPushButton {{ background: {RAISED}; border: 1px solid #3a3530; border-radius: 6px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {AMBER}; }}
QPushButton:focus {{ border: 2px solid {AMBER}; }}
QPushButton:disabled {{ color: {GREY}; border-color: {LINE}; }}
QPushButton#tab {{ background: transparent; border: none; border-bottom: 3px solid transparent;
    border-radius: 0; color: {MUTED}; font-weight: 600; padding: 16px 8px 13px 8px; }}
QPushButton#tab:hover, QPushButton#tab:focus {{ color: {TEXT}; }}
QPushButton#tab:focus {{ border-bottom: 3px solid #7a5424; }}
QPushButton#tab:checked {{ color: {TEXT}; border-bottom: 3px solid {AMBER}; }}
QTableWidget {{ background: {CARD}; border: none; gridline-color: {LINE};
    selection-background-color: #4a3720; selection-color: {TEXT}; }}
QTableWidget:focus {{ border: 1px solid #7a5424; }}
QHeaderView::section {{ background: {RAISED}; color: {MUTED}; border: none; padding: 7px; font-weight: 600; }}
QComboBox, QSpinBox {{ background: {RAISED}; border: 1px solid #3a3530; border-radius: 6px; padding: 6px 10px; }}
QComboBox:focus, QSpinBox:focus {{ border-color: {AMBER}; }}
QComboBox:disabled, QSpinBox:disabled {{ color: {GREY}; }}
QComboBox QAbstractItemView {{ background: {RAISED}; selection-background-color: #7a5424; }}
QScrollArea {{ border: none; }}
QStatusBar {{ background: {NAV}; color: {MUTED}; border-top: 1px solid {LINE}; }}
QScrollBar:vertical, QScrollBar:horizontal {{ background: {BG}; width: 10px; height: 10px; }}
QScrollBar::handle {{ background: #47413a; border-radius: 4px; min-height: 30px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid #3a3530; }}
"""
