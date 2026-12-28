
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone

from core.crash_analyzer import analyze


class CrashAnalyzerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.events = root / "windows_events.db"
        self.monitoring = root / "monitoring.db"
        self._make_event_db()
        self._make_monitoring_db()

    def tearDown(self):
        self.tmp.cleanup()

    def _make_event_db(self):
        db = sqlite3.connect(self.events)
        db.execute("""CREATE TABLE win_events(
            channel TEXT NOT NULL, record_id INTEGER NOT NULL, provider TEXT NOT NULL,
            event_id INTEGER NOT NULL, source_time TEXT NOT NULL, level INTEGER NOT NULL,
            occurred_at REAL NOT NULL, evidence TEXT NOT NULL,
            PRIMARY KEY(channel,record_id,source_time,provider,event_id))""")

        rows = [
            # Application crash
            ("Application", 1, "Application Error", 1000,
             "2026-01-01T00:00:00Z", 2, 1000.0, "{}"),

            # Unexpected shutdown pair
            ("System", 2, "Microsoft-Windows-Kernel-Power", 41,
             "2026-01-01T00:01:00Z", 1, 1060.0, "{}"),
            ("System", 3, "EventLog", 6008,
             "2026-01-01T00:01:05Z", 2, 1065.0, "{}"),

            # Lifecycle timeline records
            ("System", 5, "User32", 1074,
             "2026-01-01T00:03:00Z", 4, 1180.0, "{}"),
            ("System", 6, "EventLog", 6006,
             "2026-01-01T00:03:05Z", 4, 1185.0, "{}"),
            ("System", 7, "EventLog", 6005,
             "2026-01-01T00:04:00Z", 4, 1240.0, "{}"),

            # Unclassified event
            ("System", 4, "Microsoft-Windows-DistributedCOM", 10016,
             "2026-01-01T00:02:00Z", 3, 1120.0, "{}"),
        ]

        db.executemany(
            "INSERT INTO win_events VALUES (?,?,?,?,?,?,?,?)",
            rows,
        )
        db.commit()
        db.close()

    def _make_monitoring_db(self):
        db = sqlite3.connect(self.monitoring)

        db.executescript("""
        CREATE TABLE sessions(
            id TEXT PRIMARY KEY,
            started_at REAL NOT NULL,
            ended_at REAL,
            mode TEXT NOT NULL,
            administrator INTEGER NOT NULL,
            engine_version TEXT NOT NULL,
            end_reason TEXT
        );

        CREATE TABLE samples(
            session_id TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            provider TEXT NOT NULL,
            collected_at REAL NOT NULL,
            status TEXT NOT NULL,
            payload TEXT NOT NULL,
            PRIMARY KEY(session_id,sequence,provider)
        );

        CREATE TABLE metrics(
            session_id TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            provider TEXT NOT NULL,
            name TEXT NOT NULL,
            collected_at REAL NOT NULL,
            value REAL NOT NULL,
            unit TEXT NOT NULL,
            PRIMARY KEY(session_id,sequence,name)
        );

        CREATE TABLE events(
            id INTEGER PRIMARY KEY,
            session_id TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            occurred_at REAL NOT NULL,
            kind TEXT NOT NULL,
            detail TEXT NOT NULL
        );
        """)

        db.execute(
            "INSERT INTO sessions VALUES "
            "('s1', 1040, 1080, 'ADVANCED', 1, '1.0', 'normal')"
        )

        db.execute(
            "INSERT INTO samples VALUES "
            "('s1', 1, 'sensors', 1055, 'OK', ?)",
            (json.dumps({"cpu": 55}),),
        )

        db.execute(
            "INSERT INTO metrics VALUES "
            "('s1', 1, 'sensors', 'cpu_temperature_c', 1055, 55, '°C')"
        )

        db.execute(
            "INSERT INTO events VALUES "
            "(1, 's1', 1, 1058, 'stopped_pids', '[1234]')"
        )

        db.commit()
        db.close()

    def test_classifies_application_fault(self):
        report = analyze(
            self.events,
            self.monitoring,
            since=990,
            until=1010,
        )

        self.assertEqual(report["incident_count"], 1)

        incident = report["incidents"][0]

        self.assertEqual(
            incident["incident_type"],
            "application_crash",
        )
        self.assertEqual(
            incident["root_cause_assessment"],
            "undetermined",
        )

        assessment = incident["assessment"]

        self.assertEqual(
            assessment["classification"]["confidence"],
            "high",
        )
        self.assertEqual(
            assessment["evidence"]["coverage"],
            "partial",
        )
        self.assertEqual(
            assessment["evidence"]["windows_event_count"],
            1,
        )
        self.assertEqual(
            assessment["evidence"]["structured_evidence_count"],
            0,
        )
        self.assertEqual(
            assessment["evidence"]["monitoring_session_count"],
            1,
        )
        self.assertEqual(
            assessment["evidence"]["metric_sample_count"],
            1,
        )
        self.assertEqual(
            assessment["evidence"]["monitoring_event_count"],
            1,
        )
        self.assertEqual(
            assessment["root_cause"]["status"],
            "not_established",
        )

    def test_correlates_shutdown_pair_and_monitoring(self):
        report = analyze(
            self.events,
            self.monitoring,
            since=1050,
            until=1070,
        )

        self.assertEqual(report["incident_count"], 1)

        incident = report["incidents"][0]

        self.assertEqual(
            incident["incident_type"],
            "unexpected_shutdown",
        )
        self.assertEqual(
            len(incident["windows_events"]),
            2,
        )
        self.assertEqual(
            len(incident["monitoring_context"]["sessions"]),
            1,
        )
        self.assertEqual(
            len(incident["monitoring_context"]["metrics"]),
            1,
        )
        self.assertEqual(
            len(incident["monitoring_context"]["monitoring_events"]),
            1,
        )

        assessment = incident["assessment"]

        self.assertEqual(
            assessment["evidence"]["coverage"],
            "partial",
        )
        self.assertEqual(
            assessment["evidence"]["windows_event_count"],
            2,
        )
        self.assertEqual(
            assessment["evidence"]["monitoring_session_count"],
            1,
        )
        self.assertEqual(
            assessment["evidence"]["metric_sample_count"],
            1,
        )
        self.assertEqual(
            assessment["evidence"]["monitoring_event_count"],
            1,
        )
        self.assertEqual(
            assessment["root_cause"]["status"],
            "not_established",
        )

    def test_assessment_recognizes_structured_application_evidence(self):
        db = sqlite3.connect(self.events)

        db.execute(
            """
            UPDATE win_events
            SET evidence = ?
            WHERE channel = 'Application' AND record_id = 1
            """,
            (
                json.dumps({
                    "application_name": "example.exe",
                    "exception_code": "0xc0000005",
                    "process_id": "1234",
                    "process_creation_time": "2026-01-01T00:00:00Z",
                }),
            ),
        )

        db.commit()
        db.close()

        report = analyze(
            self.events,
            self.monitoring,
            since=990,
            until=1010,
        )

        incident = report["incidents"][0]
        assessment = incident["assessment"]

        self.assertEqual(
            assessment["evidence"]["structured_evidence_count"],
            1,
        )
        self.assertEqual(
            assessment["evidence"]["coverage"],
            "partial",
        )
        self.assertEqual(
            assessment["root_cause"]["status"],
            "not_established",
        )

    def test_ignores_unclassified_dcom_event(self):
        report = analyze(
            self.events,
            self.monitoring,
            since=1110,
            until=1130,
        )

        self.assertEqual(report["incident_count"], 0)

    def test_read_only_report_flag(self):
        report = analyze(
            self.events,
            self.monitoring,
        )

        self.assertTrue(report["read_only"])

        self.assertIn(
            "Temporal proximity does not establish causation.",
            report["limitations"],
        )

    def test_lifecycle_timeline_includes_all_lifecycle_events(self):
        report = analyze(
            self.events,
            self.monitoring,
            since=1170,
            until=1250,
        )

        timeline = report["lifecycle_timeline"]

        self.assertEqual(
            report["lifecycle_timeline_count"],
            3,
        )
        self.assertEqual(
            [event["event_id"] for event in timeline],
            [1074, 6006, 6005],
        )

    def test_lifecycle_timeline_is_chronological(self):
        report = analyze(
            self.events,
            self.monitoring,
            since=1170,
            until=1250,
        )

        timeline = report["lifecycle_timeline"]

        timestamps = [
            event["occurred_at"]
            for event in timeline
        ]

        self.assertEqual(
            timestamps,
            sorted(timestamps),
        )

    def test_lifecycle_events_are_not_standalone_incidents(self):
        report = analyze(
            self.events,
            self.monitoring,
            since=1170,
            until=1250,
        )

        self.assertEqual(
            report["incident_count"],
            0,
        )
        self.assertEqual(
            report["lifecycle_timeline_count"],
            3,
        )

    def test_incident_timeline_includes_all_four_record_types(self):
        report = analyze(
            self.events,
            self.monitoring,
            since=990,
            until=1010,
        )

        incident = report["incidents"][0]
        timeline = incident["timeline"]

        event_types = {
            entry["event_type"]
            for entry in timeline
        }

        self.assertEqual(
            event_types,
            {
                "application_crash",
                "sensor_sample",
                "metric",
                "monitoring_event",
            },
        )

        self.assertEqual(len(timeline), 4)

    def test_incident_timeline_is_chronological(self):
        report = analyze(
            self.events,
            self.monitoring,
            since=990,
            until=1010,
        )

        timeline = report["incidents"][0]["timeline"]

        timestamps = [
            entry["timestamp"]
            for entry in timeline
        ]

        self.assertEqual(
            timestamps,
            sorted(timestamps),
        )

    def test_incident_timeline_timestamps_are_utc(self):
        report = analyze(
            self.events,
            self.monitoring,
            since=990,
            until=1010,
        )

        timeline = report["incidents"][0]["timeline"]

        for entry in timeline:
            parsed = datetime.fromisoformat(
                entry["timestamp_utc"]
            )

            self.assertIsNotNone(parsed.tzinfo)
            self.assertEqual(
                parsed.utcoffset(),
                timezone.utc.utcoffset(parsed),
            )

            self.assertAlmostEqual(
                entry["timestamp"],
                parsed.timestamp(),
            )

    def test_incident_timeline_works_without_monitoring_records(self):
        db = sqlite3.connect(self.monitoring)

        db.execute("DELETE FROM events")
        db.execute("DELETE FROM metrics")
        db.execute("DELETE FROM samples")
        db.execute("DELETE FROM sessions")

        db.commit()
        db.close()

        report = analyze(
            self.events,
            self.monitoring,
            since=990,
            until=1010,
        )

        incident = report["incidents"][0]
        timeline = incident["timeline"]

        self.assertEqual(len(timeline), 1)
        self.assertEqual(
            timeline[0]["source"],
            "windows_event_log",
        )
        self.assertEqual(
            timeline[0]["event_type"],
            "application_crash",
        )

    def test_recognized_event_count_includes_lifecycle_only_records(self):
        report = analyze(
            self.events,
            self.monitoring,
            since=1170,
            until=1250,
        )

        self.assertEqual(report["incident_count"], 0)
        self.assertEqual(report["lifecycle_timeline_count"], 3)
        self.assertEqual(report["recognized_event_count"], 3)

    def test_invalid_window_rejected(self):
        with self.assertRaises(ValueError):
            analyze(
                self.events,
                self.monitoring,
                window_seconds=0,
            )

    def test_missing_database_fails_clearly(self):
        with self.assertRaises(FileNotFoundError):
            analyze(
                self.events,
                Path(self.tmp.name) / "missing.db",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
