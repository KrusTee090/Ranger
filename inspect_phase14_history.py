import sqlite3
from pathlib import Path
from datetime import datetime, timezone

db = Path("data/monitoring.db")
con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)

def show_time(value):
    if value is None:
        return "N/A"

    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(
            value, timezone.utc
        ).isoformat()

    if isinstance(value, str):
        try:
            return datetime.fromisoformat(
                value.replace("Z", "+00:00")
            ).isoformat()
        except ValueError:
            return value

    return str(value)

try:
    con.execute("PRAGMA query_only = ON")

    print("\n=== MONITORING SESSIONS ===")
    for row in con.execute("""
        SELECT id, started_at, ended_at, mode
        FROM sessions ORDER BY started_at
    """):
        print(
            row[0],
            "| started:", show_time(row[1]),
            "| ended:", show_time(row[2]),
            "| mode:", row[3]
        )

    print("\n=== SAMPLE PROVIDER COVERAGE ===")
    for row in con.execute("""
        SELECT provider, status, COUNT(*),
               MIN(collected_at), MAX(collected_at)
        FROM samples
        GROUP BY provider, status
        ORDER BY provider, status
    """):
        print(
            row[0], "|", row[1], "| count:", row[2],
            "| first:", show_time(row[3]),
            "| latest:", show_time(row[4])
        )

    print("\n=== AVAILABLE METRICS ===")
    for row in con.execute("""
        SELECT provider, name, unit, COUNT(*),
               MIN(collected_at), MAX(collected_at)
        FROM metrics
        GROUP BY provider, name, unit
        ORDER BY provider, name
    """):
        print(
            row[0], "|", row[1], "|", row[2],
            "| count:", row[3],
            "| first:", show_time(row[4]),
            "| latest:", show_time(row[5])
        )

    print("\n=== HOURLY METRIC COVERAGE ===")
    for row in con.execute("""
        SELECT name, unit, COUNT(*), MIN(hour_start), MAX(hour_start)
        FROM hourly
        GROUP BY name, unit
        ORDER BY name
    """):
        print(
            row[0], "|", row[1], "| buckets:", row[2],
            "| first:", show_time(row[3]),
            "| latest:", show_time(row[4])
        )

finally:
    con.close()
