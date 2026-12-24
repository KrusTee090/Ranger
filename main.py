
import psutil
from PySide6.QtCore import QTimer

from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

app = QApplication([])
window = QWidget()
window.setWindowTitle("PC Health Monitor")
window.resize(320, 140)

cpu_label = QLabel("CPU usage: —")
ram_label = QLabel("RAM usage: —")

layout = QVBoxLayout(window)
layout.addWidget(cpu_label)
layout.addWidget(ram_label)

def update_readings():
    cpu_percent = psutil.cpu_percent(interval=None)
    ram_percent = psutil.virtual_memory().percent

    cpu_label.setText(f"CPU usage: {cpu_percent:.1f}%")
    ram_label.setText(f"RAM usage: {ram_percent:.1f}%")


# Take a starting CPU measurement for the first one-second reading.
psutil.cpu_percent(interval=None)

timer = QTimer(window)
timer.timeout.connect(update_readings)
timer.start(1000)

window.show()
app.exec()