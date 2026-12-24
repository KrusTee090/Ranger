
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from core.event_log_store import (
    _open,
    backfill_application_error_evidence,
)


def make_event(record_id=109151, app_name="Cloudflare WARP.exe"):
    return f"""<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event">
      <System>
        <Provider Name="Application Error"/>
        <EventID>1000</EventID>
        <Level>2</Level>
        <TimeCreated SystemTime="2026-12-17T15:54:14.0446999Z"/>
        <EventRecordID>{record_id}</EventRecordID>
        <Channel>Application</Channel>
      </System>
      <EventData>
        <Data Name="AppName">{app_name}</Data>
        <Data Name="AppVersion">2026.6.850.0</Data>
        <Data Name="ModuleName">flutter_windows.dll</Data>
        <Data Name="ExceptionCode">0xc0000005</Data>
        <Data Name="ProcessId">0x347C</Data>
        <Data Name="ProcessCreationTime">0x1DD8E3EA6272DBC</Data>
      </EventData>
    </Event>"""


class FakeReader:
    def __init__(self, records):
        self.records = records

    def lookup(self, channel, record_id):
        return self.records.get((channel, record_id))


class BackfillTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "test_events.db"

        # Create and seed the temporary database.
        with closing(_open(self.db_path)) as db:
            db.execute("""
                INSERT INTO win_events
                (channel, record_id, provider, event_id, source_time,
                 level, occurred_at, evidence)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                "Application",
                109151,
                "Application Error",
                1000,
                "2026-12-17T15:54:14.0446999Z",
                2,
                1797522854.044699,
                "{}"
            ))
            db.commit()

    def tearDown(self):
        self.temp.cleanup()

    def test_backfill_updates_only_evidence(self):
        reader = FakeReader({
            ("Application", 109151): make_event()
        })

        with closing(_open(self.db_path, True)) as before:
            original = dict(before.execute(
                "SELECT * FROM win_events"
            ).fetchone())

        result = backfill_application_error_evidence(
            reader, self.db_path
        )

        with closing(_open(self.db_path, True)) as after:
            updated = dict(after.execute(
                "SELECT * FROM win_events"
            ).fetchone())

        self.assertEqual(result["examined"], 1)
        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["skipped"], 0)

        evidence = json.loads(updated["evidence"])

        self.assertEqual(
            evidence["application_name"],
            "Cloudflare WARP.exe"
        )

        # Every database field except evidence must remain unchanged.
        for key in original:
            if key != "evidence":
                self.assertEqual(updated[key], original[key])

    def test_mismatched_record_is_skipped(self):
        reader = FakeReader({
            ("Application", 109151): make_event(record_id=999999)
        })

        result = backfill_application_error_evidence(
            reader, self.db_path
        )

        self.assertEqual(result["examined"], 1)
        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["skipped"], 1)

        with closing(_open(self.db_path, True)) as db:
            row = db.execute(
                "SELECT evidence FROM win_events"
            ).fetchone()

        self.assertEqual(json.loads(row["evidence"]), {})

    def test_missing_record_is_skipped(self):
        reader = FakeReader({})

        result = backfill_application_error_evidence(
            reader, self.db_path
        )

        self.assertEqual(result["examined"], 1)
        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["skipped"], 1)

    def test_second_backfill_is_idempotent(self):
        reader = FakeReader({
            ("Application", 109151): make_event()
        })

        first = backfill_application_error_evidence(
            reader, self.db_path
        )

        second = backfill_application_error_evidence(
            reader, self.db_path
        )

        self.assertEqual(first["updated"], 1)
        self.assertEqual(second["updated"], 0)
        self.assertEqual(second["unchanged"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
