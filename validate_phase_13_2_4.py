import json
from pathlib import Path
from datetime import datetime

path = Path("data/phase_13_2_4_validation.json")
data = json.loads(path.read_text(encoding="utf-8"))

errors = []
total_timeline = 0
total_windows = 0

for incident in data["incidents"]:
    incident_id = incident.get("incident_id", "UNKNOWN")
    timeline = incident.get("timeline", [])

    total_timeline += len(timeline)
    total_windows += len(incident.get("windows_events", []))

    timestamps = []

    for entry in timeline:
        value = entry.get("timestamp_utc")

        if not value:
            errors.append(f"{incident_id}: missing timestamp")
            continue

        try:
            timestamp = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )

            if timestamp.tzinfo is None or timestamp.utcoffset().total_seconds() != 0:
                errors.append(f"{incident_id}: invalid UTC timestamp")

            timestamps.append(timestamp)

        except (ValueError, TypeError):
            errors.append(f"{incident_id}: malformed timestamp")

    if timestamps != sorted(timestamps):
        errors.append(f"{incident_id}: unordered timeline")

print("Incident count:", len(data["incidents"]))
print("Timeline entries:", total_timeline)
print("Windows event records:", total_windows)
print("Lifecycle timeline count:", data.get("lifecycle_timeline_count"))
print("Errors:", errors)
print("TIMELINE VALIDATION:", "PASS" if not errors else "FAIL")
