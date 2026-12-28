"""Turns backend results into the plain values the pages display (Phase 16).

No widgets here. Missing or stale readings stay None or say so; never zero.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

# A packaged build keeps the databases next to the executable, not inside the bundle.
ROOT = (Path(sys.executable).parent if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent)
STATUS_WORDS = {"healthy": "Healthy", "warning": "Warning", "critical": "Critical",
                "insufficient_data": "Insufficient data", "not_evaluated": "Not evaluated"}
PROVIDER_WORDS = {"OK": "OK", "DEGRADED": "Degraded", "UNAVAILABLE": "Unavailable",
                  "ERROR": "Error", "NOT_COLLECTED": "Waiting"}
SUBSYSTEMS = ("cpu", "gpu", "memory", "thermal", "storage", "reliability")


def database(name):
    for path in (ROOT / "data" / name, ROOT / name):
        if path.exists():
            return path
    return None


def analyze_crashes():
    """Return (report or None, message). Both source databases are opened read-only."""
    events, monitoring = database("windows_events.db"), database("monitoring.db")
    if not events or not monitoring:
        return None, "Crash analysis needs windows_events.db and monitoring.db."
    from core.crash_analyzer import analyze
    report = analyze(events, monitoring)
    return report, f"{report['incident_count']} incident(s) from the stored records."


def incident_rows(report):
    """Newest first: (table row, timeline rows, notes)."""
    out = []
    for i in sorted(report.get("incidents", []), key=lambda x: x["start_timestamp"],
                    reverse=True):
        timeline = [(datetime.fromtimestamp(t["timestamp"]).strftime("%d %b %H:%M:%S"),
                     t.get("source", "").replace("_", " "), t.get("title", ""))
                    for t in i.get("timeline", [])
                    if t.get("event_type") not in ("metric", "sensor_sample")]
        notes = [i.get("summary", ""),
                 i.get("assessment", {}).get("root_cause", {}).get("explanation", "")]
        notes += i.get("evidence_notes", [])
        notes += [f"Suggestion: {r}" for r in i.get("recommendations", [])]
        out.append(((i["incident_id"], datetime.fromtimestamp(i["start_timestamp"])
                     .strftime("%d %b %Y, %H:%M"), i.get("title", ""),
                     i.get("classification_confidence", "")),
                    timeline, "\n".join(f"• {n}" for n in notes if n)))
    return out


def write_new(path, data):
    """Save JSON without ever replacing an existing file."""
    text = json.dumps(data, indent=2, ensure_ascii=False, default=str)
    with open(path, "x", encoding="utf-8") as stream:
        stream.write(text)


def text(value):
    if value is None or value == "":
        return "Not reported"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple)):
        return ", ".join(map(text, value)) or "None"
    return str(value)


def inventory(hardware):
    """Flatten the hardware provider into {section: [(item, property, value)]}."""
    out = {}
    for key, title in (("cpu", "Processor"), ("gpu", "Graphics"),
                       ("motherboard", "Motherboard"), ("memory", "Memory"),
                       ("bios", "BIOS"), ("operating_system", "Operating system"),
                       ("usb_devices", "USB devices")):
        value = (hardware or {}).get(key)
        if key == "memory" and isinstance(value, dict):
            value = [dict(total_installed_gib=value.get("total_installed_gib"))] + \
                value.get("modules", [])
        rows = []
        for number, item in enumerate(value or [], 1):
            name = item.get("name") or item.get("model") or item.get("slot") or f"{title} {number}"
            if key == "usb_devices":
                rows.append((name, text(item.get("device_class")), text(item.get("status"))))
            else:
                rows += [(name, k.replace("_", " ").capitalize(), text(v))
                         for k, v in item.items() if k not in ("name", "device_id")]
        out[title] = rows
    return out


def drive_views(storage):
    words = {"NO_ALERTS_REPORTED": "No alerts reported", "WARNING": "Warning",
             "CRITICAL": "Critical", "UNKNOWN": "Unknown"}
    historical = ("unsafe_shutdowns", "interface_crc_errors", "power_cycles", "power_on_hours")
    out = []
    for d in (storage or {}).get("drives", []):
        metrics = d.get("metrics", {})
        temp, size = metrics.get("temperature_c"), d.get("capacity_gib")
        smart = {True: "Passed", False: "Failed"}.get(d.get("smart_passed"), "Unavailable")
        row = (d.get("model") or d.get("device"), d.get("media_type", "UNKNOWN"),
               "Not reported" if size is None else f"{size:.0f} GiB", smart,
               "Unavailable" if temp is None else f"{temp} °C",
               words.get(d.get("health_status"), "Unknown"))
        attributes = [(k.replace("_", " ").capitalize(),
                       "Unavailable" if v is None else str(v),
                       "Not collected" if v is None else
                       "Historical, informational" if k in historical else "Current")
                      for k, v in metrics.items()]
        findings = [(f["severity"].capitalize(), f["message"], f["recommendation"])
                    for f in d.get("findings", [])]
        out.append((row, attributes, findings))
    return out


def health_details(health):
    subsystems = health.get("subsystems", {})
    coverage, findings, limitations = [], [], []
    for name, result in subsystems.items():
        title = "CPU" if name == "cpu" else "GPU" if name == "gpu" else name.capitalize()
        coverage.append((title, STATUS_WORDS.get(result.get("status"), "Not evaluated"),
                         str(result.get("coverage", "unknown")).replace("_", " ").capitalize()))
        for f in result.get("findings", []):
            findings.append((str(f.get("severity", "")).capitalize(), title,
                             f.get("title") or f.get("message"), text(f.get("observed_value")),
                             text(f.get("threshold")), text(f.get("rule_id"))))
        limitations += [(title, str(x)) for x in result.get("limitations", [])]
    return coverage, findings, limitations


def assess(snapshot, crash_report=None):
    from core.health_evaluator import evaluate_health
    from core.health_normalizer import normalize_snapshot
    from core.health_report import build_health_report
    return build_health_report(evaluate_health(normalize_snapshot(snapshot),
                                               crash_report=crash_report))


def load_events(limit=50):
    """Return (rows, message). Reads stored events only; never writes."""
    for path in (ROOT / "data" / "windows_events.db", ROOT / "windows_events.db"):
        if path.exists():
            from core.event_log_store import history
            rows = [(datetime.fromtimestamp(e["occurred_at"]).strftime("%d %b %Y, %H:%M"),
                     e.get("title", "Windows event"), f"{e.get('provider')} {e.get('event_id')}",
                     e.get("level_name", "Other"))
                    for e in history(path, limit=limit)["records"]
                    if e.get("category") != "context"]
            return rows, f"Stored Windows events from {path.name}."
    return [], "No stored Windows event database was found."


def build_view(snapshot, health):
    providers = snapshot.get("providers", {})

    def current(name):
        p = providers.get(name, {})
        usable = p.get("status") in ("OK", "DEGRADED") and not p.get("stale")
        return p.get("data") if usable else None

    def state(name):
        p = providers.get(name, {})
        if p.get("stale"):
            return "Stale"
        return PROVIDER_WORDS.get(p.get("status"), "Waiting")

    def percent(value):
        return "Unavailable" if value is None else f"{value:.0f}%"

    overview = snapshot.get("overview", {})
    reading = lambda name: overview.get(name, {}).get("value")
    cpu, temp = reading("cpu_usage_percent"), reading("cpu_temperature_c")
    memory = (current("system") or {}).get("memory", {})
    gpus = current("gpu") or []
    gpu = gpus[0] if gpus else {}
    storage = current("storage")
    drives = (storage or {}).get("drives", [])
    passed = sum(d.get("smart_passed") is True for d in drives)
    unread = sum(d.get("smart_passed") is None for d in drives)

    subsystems = health.get("subsystems", {})
    health_rows = [("CPU" if n == "cpu" else "GPU" if n == "gpu" else n.capitalize(),
                    STATUS_WORDS.get(subsystems.get(n, {}).get("status"), "Not evaluated"))
                   for n in SUBSYSTEMS]
    by_name = dict(health_rows)

    sensors = current("sensors") or {}
    sensor_rows = []
    for s in sensors.get("all_sensors") or sensors.get("sensors", []):
        value = s.get("value")
        sensor_rows.append((
            f"{s.get('sensor_name')} ({s.get('sensor_type')})", s.get("hardware_name"),
            "Unavailable" if value is None else f"{value} {s.get('unit', '')}",
            "OK" if s.get("usable") else str(s.get("status", "Unavailable")).capitalize()))

    return {
        "host": (current("system") or {}).get("system", {}).get("hostname"),
        "cards": [  # value, note, status
            (percent(cpu), "Temperature unavailable" if temp is None else f"{temp:.0f} °C",
             by_name["CPU"]),
            (percent(reading("memory_usage_percent")),
             f"{memory['used_gb']:.1f} of {memory['total_gb']:.1f} GB" if memory
             else "No current reading", by_name["Memory"]),
            (percent(gpu.get("usage_percent")), gpu.get("name") or "No NVIDIA reading",
             by_name["GPU"]),
            (f"{passed} of {len(drives)}" if drives else "Unavailable",
             (f"passed SMART; {unread} not readable" if unread else "passed SMART") if drives
             else "No current SMART data", by_name["Storage"]),
        ],
        "history": {"CPU usage": cpu, "Memory usage": reading("memory_usage_percent"),
                    "GPU usage": gpu.get("usage_percent"), "CPU temperature": temp},
        "health": health_rows,
        "providers": [(label, state(key)) for label, key in
                      (("System", "system"), ("Sensors", "sensors"), ("Graphics", "gpu"),
                       ("Storage", "storage"), ("Processes", "processes"), ("Rates", "rates"),
                       ("Hardware", "hardware"))],
        "sensors": sensor_rows,
        "inventory": inventory(current("hardware")),
        "inventory_state": state("hardware"),
        "drives": drive_views(storage),
        "storage_state": state("storage"),
        "health_details": health_details(health),
        "raw": {"health": health, "snapshot": snapshot},
    }
