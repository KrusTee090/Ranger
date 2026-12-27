from contextlib import closing
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from core.crash_analyzer import analyze
from core.event_log_store import SCHEMA as EVENT_SCHEMA
from core.storage_engine import SCHEMA as MONITORING_SCHEMA
from core.health_normalizer import normalize_snapshot
from core.health_evaluator import evaluate_health
from core.health_report import build_health_report

from test_health_integration import make_factories
from core.monitoring_engine import MonitoringEngine


class CrashHealthIntegrationTests(unittest.TestCase):

    EVENT_TIME = 1_800_000_000.0

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

        self.event_db = self.root / "events.db"
        self.monitoring_db = self.root / "monitoring.db"

        self._create_databases()
        self._seed_databases()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _create_databases(self):
        with closing(sqlite3.connect(self.event_db)) as conn, conn:
            conn.executescript(EVENT_SCHEMA)

        with closing(sqlite3.connect(self.monitoring_db)) as conn, conn:
            conn.executescript(MONITORING_SCHEMA)

    def _seed_databases(self):
        event_time = self.EVENT_TIME

        evidence = {
            "application_name": "IntegrationTest.exe",
            "process_id": 1234,
            "process_creation_time": "2027-01-15T10:00:00Z",
            "exception_code": "0xC0000005",
            "faulting_module": "test.dll",
        }

        with closing(sqlite3.connect(self.event_db)) as conn, conn:
            conn.execute(
                """
                INSERT INTO win_events (
                    channel,
                    record_id,
                    provider,
                    event_id,
                    source_time,
                    level,
                    occurred_at,
                    evidence
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "Application",
                    1,
                    "Application Error",
                    1000,
                    "2027-01-15T10:00:00Z",
                    2,
                    event_time,
                    json.dumps(evidence),
                ),
            )

        with closing(sqlite3.connect(self.monitoring_db)) as conn, conn:
            conn.execute(
                """
                INSERT INTO sessions (
                    id,
                    started_at,
                    ended_at,
                    mode,
                    administrator,
                    engine_version,
                    end_reason
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "integration-session",
                    event_time - 60,
                    event_time + 60,
                    "ADVANCED",
                    1,
                    "1.0",
                    "normal",
                ),
            )

            conn.execute(
                """
                INSERT INTO samples (
                    session_id,
                    sequence,
                    provider,
                    collected_at,
                    status,
                    payload
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "integration-session",
                    1,
                    "system",
                    event_time,
                    "OK",
                    json.dumps({
                        "cpu": {"usage_percent": 45.0}
                    }),
                ),
            )

            conn.execute(
                """
                INSERT INTO metrics (
                    session_id,
                    sequence,
                    provider,
                    name,
                    collected_at,
                    value,
                    unit
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "integration-session",
                    1,
                    "system",
                    "cpu_usage_percent",
                    event_time,
                    45.0,
                    "%",
                ),
            )

            conn.execute(
                """
                INSERT INTO events (
                    session_id,
                    sequence,
                    occurred_at,
                    kind,
                    detail
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    "integration-session",
                    1,
                    event_time,
                    "integration_test",
                    "Synthetic monitoring event",
                ),
            )

    @staticmethod
    def _database_dump(path):
        with closing(sqlite3.connect(path)) as conn:
            return list(conn.iterdump())

    def test_real_crash_analyzer_report_integrates_with_health_pipeline(self):
        event_before = self._database_dump(self.event_db)
        monitoring_before = self._database_dump(self.monitoring_db)

        crash_report = analyze(
            self.event_db,
            self.monitoring_db,
            since=self.EVENT_TIME - 120,
            until=self.EVENT_TIME + 120,
            window_seconds=120,
        )

        self.assertTrue(crash_report["read_only"])
        self.assertEqual(crash_report["recognized_event_count"], 1)
        self.assertEqual(crash_report["incident_count"], 1)

        incident = crash_report["incidents"][0]

        self.assertEqual(
            incident["incident_type"],
            "application_crash",
        )
        self.assertEqual(
            incident["title"],
            "Application crash: IntegrationTest.exe",
        )
        self.assertEqual(
            incident["root_cause_assessment"],
            "undetermined",
        )

        self.assertEqual(
            incident["windows_events"][0]["evidence_data"]["exception_code"],
            "0xC0000005",
        )

        monitoring = incident["monitoring_context"]

        self.assertEqual(len(monitoring["sessions"]), 1)
        self.assertGreaterEqual(len(monitoring["samples"]), 1)
        self.assertGreaterEqual(len(monitoring["metrics"]), 1)

        self.assertEqual(
            event_before,
            self._database_dump(self.event_db),
        )
        self.assertEqual(
            monitoring_before,
            self._database_dump(self.monitoring_db),
        )

        engine = MonitoringEngine(
            factories=make_factories(),
        )

        try:
            snapshot = engine.poll()
            normalized = normalize_snapshot(snapshot)

            evaluation = evaluate_health(
                normalized,
                crash_report=crash_report,
            )

            self.assertTrue(evaluation["read_only"])

            reliability = evaluation["subsystems"]["reliability"]

            self.assertEqual(reliability["status"], "warning")

            report = build_health_report(evaluation)

            self.assertTrue(report["read_only"])
            self.assertEqual(
                report["subsystems"]["reliability"]["status"],
                "warning",
            )
            self.assertEqual(
                report["overall_status"],
                "warning",
            )

            self.assertTrue(report["findings"])

        finally:
            engine.close()


if __name__ == "__main__":
    unittest.main()
