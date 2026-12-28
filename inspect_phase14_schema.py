import sqlite3
from pathlib import Path

for db in (
    Path("data/monitoring.db"),
    Path("data/windows_events.db"),
):
    print(f"\n{'=' * 60}")
    print(f"DATABASE: {db}")
    print(f"{'=' * 60}")

    if not db.exists():
        print("NOT FOUND")
        continue

    uri = db.resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)

    try:
        con.execute("PRAGMA query_only = ON")

        tables = con.execute("""
            SELECT name, sql
            FROM sqlite_master
            WHERE type = 'table'
            ORDER BY name
        """).fetchall()

        for name, sql in tables:
            print(f"\nTABLE: {name}")

            columns = con.execute(
                f'PRAGMA table_info("{name}")'
            ).fetchall()

            for column in columns:
                print(
                    f"  {column[1]} | {column[2]} | "
                    f"NOT NULL={bool(column[3])} | "
                    f"PK={bool(column[5])}"
                )

    finally:
        con.close()
