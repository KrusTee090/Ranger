"""SAMPLE DATA for layout work only. None of this describes a real computer."""
import math

HOST = "SAMPLE-PC"


def wave(base, swing, phase=0):
    return [round(base + swing * math.sin(i / 4 + phase) + 3 * math.sin(i * 1.7), 1)
            for i in range(60)]


HISTORY = {  # name: (values, unit, axis maximum)
    "CPU usage": (wave(34, 14), "%", 100),
    "Memory usage": (wave(58, 6, 2), "%", 100),
    "GPU usage": (wave(22, 12, 4), "%", 100),
    "CPU temperature": (wave(56, 8)[:25] + [None] * 8 + wave(56, 8)[33:], "°C", 100),
}

METRICS = [  # title, value, note, state
    ("Processor", "34%", "56 °C", "Healthy"),
    ("Memory", "58%", "9.3 of 16.0 GB", "Healthy"),
    ("Graphics", "22%", "Last reading 45 s ago", "Stale"),
    ("Drives", "1 of 2", "passed SMART; one not readable", "Insufficient data"),
]

HEALTH = [  # subsystem, status, coverage, finding or limitation
    ("CPU", "Healthy", "Partial", "Usage and temperature below sample thresholds"),
    ("GPU", "Insufficient data", "Partial", "Latest GPU reading is stale"),
    ("Memory", "Healthy", "Full", "Usage below sample threshold"),
    ("Thermal", "Warning", "Partial", "Drive temperature above sample threshold"),
    ("Storage", "Insufficient data", "Partial", "SMART unreadable on one drive"),
    ("Reliability", "Not evaluated", "None", "No crash report supplied"),
]

SENSORS = [  # sensor, device, value, status
    ("CPU package temperature", "Processor", "56.0 °C", "OK"),
    ("CPU total load", "Processor", "34.0 %", "OK"),
    ("CPU core clock", "Processor", "4350 MHz", "OK"),
    ("CPU package power", "Processor", "Unavailable", "Degraded"),
    ("GPU core temperature", "Graphics", "47.0 °C", "Stale"),
    ("GPU power", "Graphics", "38.5 W", "Stale"),
    ("Drive temperature", "Drive 2", "63.0 °C", "Warning"),
    ("Fan 1", "Motherboard", "1180 RPM", "OK"),
    ("Fan 2", "Motherboard", "Unavailable", "Degraded"),
]

HARDWARE = {
    "Processor": [("Model", "Sample 8-core processor"), ("Cores / threads", "8 / 16")],
    "Graphics": [("Model", "Sample graphics card"), ("Video memory", "8 GB")],
    "Motherboard": [("Model", "Sample board"), ("BIOS version", "Not reported")],
    "Memory": [("Installed", "16 GB (2 x 8 GB)"), ("Speed", "3200 MT/s")],
}

DEVICES = [("Sample USB drive", "Storage", "Connected"),
           ("Sample keyboard", "Input", "Connected")]

DRIVES = [  # drive, type, capacity, SMART, temperature
    ("Sample NVMe SSD", "NVMe", "931 GiB", "Passed", "44 °C"),
    ("Sample SATA HDD", "SATA", "1863 GiB", "Unavailable", "63 °C"),
]

SMART = [  # attribute table per drive
    [("Percentage used", "4 %", "Current"), ("Available spare", "100 %", "Current"),
     ("Media errors", "0", "Current"), ("Unsafe shutdowns", "12", "Historical, informational")],
    [("Reallocated sectors", "Unavailable", "Not collected"),
     ("Pending sectors", "Unavailable", "Not collected")],
]

INCIDENTS = [  # id, time, title, severity
    ("SAMPLE-002", "26 Dec 2026, 18:42", "Unexpected restart", "Critical"),
    ("SAMPLE-001", "20 Dec 2026, 21:09", "Application crash", "Warning"),
]

TIMELINES = [
    [("18:40:51", "System", "Display driver warning (context only)"),
     ("18:42:07", "Kernel-Power 41", "Restart without clean shutdown"),
     ("18:42:30", "EventLog 6008", "Previous shutdown was unexpected")],
    [("21:09:02", "Application Error 1000", "Sample application stopped working"),
     ("21:09:05", "Windows Error Reporting", "Report queued")],
]

PROVIDERS = [("System", "OK"), ("Sensors", "Degraded"), ("Graphics", "Stale"),
             ("Storage", "Degraded")]

REPORTS = [  # type, generated, scope
    ("Health report", "27 Dec 2026, 20:15", "6 subsystems"),
    ("Incident report", "26 Dec 2026, 19:00", "SAMPLE-002"),
]
