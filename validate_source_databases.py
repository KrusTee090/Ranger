import sqlite3
from pathlib import Path

databases = [
    Path("data/windows_events.db"),
    Path("data/monitoring.db"),
]

for path in databases:
    uri = path.resolve().as_uri() + "?mode=ro"

    connection = sqlite3.connect(uri, uri=True)

    try:
        result = connection.execute("PRAGMA quick_check").fetchone()[0]
        print(f"{path} | {result}")
    finally:
        connection.close()
