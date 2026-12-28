import sqlite3
import tempfile
import unittest
from pathlib import Path

from core.health_history import (
    read_hourly_history,
    read_short_term_history,
)
from core.storage_engine import SCHEMA


class HealthHistoryTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "history.db"

        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(SCHEMA)
        conn.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def add_session(self, session_id):
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            """
            INSERT INTO sessions (
                id, started_at, ended_at, mode,
                administrator, engine_version, end_reason
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, 1000.0, 50000.0, "ADVANCED", 1, "1.0", None),
        )
        conn.commit()
        conn.close()

    def add_metric(
        self,
        session_id,
        sequence,
        timestamp,
        value,
        status="OK",
        name="cpu_usage_percent",
        unit="%",
    ):
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys=ON")

        conn.execute(
            """
            INSERT INTO samples (
                session_id, sequence, provider,
                collected_at, status, payload
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                sequence,
                "system",
                timestamp,
                status,
                "{}",
            ),
        )

        conn.execute(
            """
            INSERT INTO metrics (
                session_id, sequence, provider,
                name, collected_at, value, unit
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                sequence,
                "system",
                name,
                timestamp,
                value,
                unit,
            ),
        )

        conn.commit()
        conn.close()

    def add_hourly(
        self,
        session_id,
        hour_start,
        name="cpu_usage_percent",
        count=2,
        total=100.0,
        minimum=40.0,
        maximum=60.0,
    ):
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            """
            INSERT INTO hourly (
                session_id, hour_start, name, unit,
                count, total, minimum, maximum
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                hour_start,
                name,
                "%",
                count,
                total,
                minimum,
                maximum,
            ),
        )
        conn.commit()
        conn.close()

    def test_short_term_gate_passes_at_exact_minimum(self):
        self.add_session("session-a")

        for index in range(10):
            timestamp = 1000.0 + index * (300.0 / 9)
            self.add_metric(
                "session-a",
                index + 1,
                timestamp,
                50.0 + index,
            )

        result = read_short_term_history(
            self.db_path,
            "cpu_usage_percent",
        )

        session = result["sessions"][0]

        self.assertTrue(session["eligible"])
        self.assertEqual(session["observed_count"], 10)
        self.assertAlmostEqual(session["observed_span_seconds"], 300.0)
        self.assertEqual(session["observation_count"], 10)

    def test_short_term_gate_fails_below_sample_minimum(self):
        self.add_session("session-a")

        for index in range(9):
            self.add_metric(
                "session-a",
                index + 1,
                1000.0 + index * 40,
                50.0,
            )

        result = read_short_term_history(
            self.db_path,
            "cpu_usage_percent",
        )

        session = result["sessions"][0]

        self.assertFalse(session["eligible"])
        self.assertEqual(session["status"], "insufficient_history")
        self.assertEqual(session["observed_count"], 9)

    def test_short_term_gate_fails_below_time_span(self):
        self.add_session("session-a")

        for index in range(10):
            self.add_metric(
                "session-a",
                index + 1,
                1000.0 + index * 20,
                50.0,
            )

        result = read_short_term_history(
            self.db_path,
            "cpu_usage_percent",
        )

        session = result["sessions"][0]

        self.assertFalse(session["eligible"])
        self.assertEqual(session["observed_count"], 10)
        self.assertEqual(session["observed_span_seconds"], 180.0)

    def test_sessions_are_not_combined_for_short_term_gate(self):
        self.add_session("session-a")
        self.add_session("session-b")

        for index in range(5):
            self.add_metric(
                "session-a",
                index + 1,
                1000.0 + index * 75,
                50.0,
            )
            self.add_metric(
                "session-b",
                index + 1,
                10000.0 + index * 75,
                50.0,
            )

        result = read_short_term_history(
            self.db_path,
            "cpu_usage_percent",
        )

        self.assertEqual(result["sessions_examined"], 2)
        self.assertTrue(
            all(not session["eligible"] for session in result["sessions"])
        )

    def test_degraded_provider_status_is_preserved(self):
        self.add_session("session-a")

        self.add_metric(
            "session-a",
            1,
            1000.0,
            55.0,
            status="DEGRADED",
        )

        result = read_short_term_history(
            self.db_path,
            "cpu_usage_percent",
        )

        observation = result["sessions"][0]["observations"][0]

        self.assertEqual(observation["provider_status"], "DEGRADED")
        self.assertEqual(observation["value"], 55.0)

    def test_hourly_gate_passes_at_six_hour_span(self):
        self.add_session("session-a")

        for index in range(7):
            self.add_hourly(
                "session-a",
                100000 + index * 3600,
            )

        result = read_hourly_history(
            self.db_path,
            "cpu_usage_percent",
        )

        session = result["sessions"][0]

        self.assertTrue(session["eligible"])
        self.assertEqual(session["bucket_count"], 7)
        self.assertEqual(session["observed_count"], 7)
        self.assertEqual(session["observed_span_seconds"], 21600.0)

    def test_hourly_sessions_are_not_combined(self):
        self.add_session("session-a")
        self.add_session("session-b")

        for index in range(3):
            self.add_hourly(
                "session-a",
                100000 + index * 3600,
            )
            self.add_hourly(
                "session-b",
                200000 + index * 3600,
            )

        result = read_hourly_history(
            self.db_path,
            "cpu_usage_percent",
        )

        self.assertEqual(result["sessions_examined"], 2)
        self.assertTrue(
            all(not session["eligible"] for session in result["sessions"])
        )

    def test_invalid_metric_name_is_rejected(self):
        with self.assertRaises(ValueError):
            read_short_term_history(self.db_path, "")

        with self.assertRaises(ValueError):
            read_hourly_history(self.db_path, "")

    def test_invalid_limit_is_rejected(self):
        with self.assertRaises(ValueError):
            read_short_term_history(
                self.db_path,
                "cpu_usage_percent",
                limit=0,
            )

    def test_invalid_time_window_is_rejected(self):
        with self.assertRaises(ValueError):
            read_short_term_history(
                self.db_path,
                "cpu_usage_percent",
                start=2000,
                end=1000,
            )

    def test_unknown_metric_returns_empty_sessions(self):
        result = read_short_term_history(
            self.db_path,
            "unknown_metric",
        )

        self.assertEqual(result["sessions_examined"], 0)
        self.assertEqual(result["sessions"], [])


if __name__ == "__main__":
    unittest.main()
