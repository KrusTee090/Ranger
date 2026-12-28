
import json
import tempfile
import unittest

from datetime import datetime, timezone
from pathlib import Path

from core.incident_report import (
    build_incident_report,
    save_incident_report,
)


class IncidentReportTests(unittest.TestCase):

    def setUp(self):
        self.analysis = {
            "schema_version": 1,
            "analyzer": "PC Health Monitor Crash Analyzer",
            "generated_at_utc": "2026-12-25T00:00:00+00:00",
            "read_only": True,
            "source_databases": {
                "windows_events": "windows_events.db",
                "monitoring": "monitoring.db",
            },
            "limitations": [
                "Temporal proximity does not establish causation."
            ],
            "incidents": [
                {
                    "incident_id": "INC-0001",
                    "incident_type": "application_crash",
                    "title": "Application crash",
                    "summary": "Windows recorded an application fault.",
                    "start_timestamp": 1000.0,
                    "start_utc": "1970-01-01T00:16:40+00:00",
                    "end_timestamp": 1000.0,
                    "end_utc": "1970-01-01T00:16:40+00:00",
                    "correlation_window_seconds": 120.0,
                    "classification_confidence": "high",
                    "root_cause_assessment": "undetermined",
                    "root_cause_confidence": "not_established",
                    "assessment": {
                        "classification": {
                            "confidence": "high",
                            "basis": "Recognized Windows event.",
                        },
                        "evidence": {
                            "coverage": "partial",
                        },
                        "root_cause": {
                            "status": "not_established",
                        },
                    },
                    "windows_events": [
                        {
                            "channel": "Application",
                            "record_id": 10,
                            "provider": "Application Error",
                            "event_id": 1000,
                            "source_time": "2026-01-01T00:00:00Z",
                            "occurred_at": 1000.0,
                            "category": "application_crash",
                            "evidence_data": {
                                "application_name": "example.exe",
                                "exception_code": "0xC0000005",
                            },
                        },
                        {
                            "channel": "System",
                            "record_id": 11,
                            "provider": "EventLog",
                            "event_id": 6005,
                            "source_time": "2026-01-01T00:01:00Z",
                            "occurred_at": 1060.0,
                            "category": "eventlog_context",
                            "evidence_data": {},
                        },
                    ],
                    "timeline": [
                        {
                            "timestamp": 1000.0,
                            "timestamp_utc": (
                                "1970-01-01T00:16:40+00:00"
                            ),
                            "source": "windows_event_log",
                            "event_type": "application_crash",
                        }
                    ],
                    "monitoring_context": {
                        "sessions": [{"id": "s1"}],
                        "samples": [],
                        "metrics": [],
                        "monitoring_events": [],
                    },
                    "evidence_notes": [
                        "No metric samples are available."
                    ],
                    "recommendations": [
                        "Review the full Windows event details."
                    ],
                    "scope_note": (
                        "Time proximity is correlation only."
                    ),
                }
            ],
        }

    # ---------------------------------------------------------
    # Report builder tests
    # ---------------------------------------------------------

    def test_builds_selected_incident_report(self):
        report = build_incident_report(
            self.analysis,
            "INC-0001",
        )

        self.assertEqual(
            report["incident_overview"]["incident_id"],
            "INC-0001",
        )
        self.assertEqual(
            report["report_type"],
            "incident_diagnostic_report",
        )

    def test_separates_primary_and_contextual_evidence(self):
        report = build_incident_report(
            self.analysis,
            "INC-0001",
        )

        self.assertEqual(
            report["confirmed_evidence"]["windows_event_count"],
            1,
        )
        self.assertEqual(
            report["contextual_evidence"]["windows_event_count"],
            1,
        )
        self.assertEqual(
            report["confirmed_evidence"]["records"][0]["evidence_role"],
            "primary",
        )
        self.assertEqual(
            report["contextual_evidence"]["records"][0]["evidence_role"],
            "context",
        )

    def test_preserves_original_event_references(self):
        report = build_incident_report(
            self.analysis,
            "INC-0001",
        )

        event = report["confirmed_evidence"]["records"][0]

        self.assertEqual(event["channel"], "Application")
        self.assertEqual(event["record_id"], 10)
        self.assertEqual(event["provider"], "Application Error")
        self.assertEqual(event["event_id"], 1000)
        self.assertEqual(
            event["source_time"],
            "2026-01-01T00:00:00Z",
        )

    def test_preserves_existing_timeline(self):
        report = build_incident_report(
            self.analysis,
            "INC-0001",
        )

        self.assertEqual(
            report["timeline"],
            self.analysis["incidents"][0]["timeline"],
        )

    def test_preserves_monitoring_evidence(self):
        report = build_incident_report(
            self.analysis,
            "INC-0001",
        )

        self.assertEqual(
            report["monitoring_evidence"]["sessions"],
            [{"id": "s1"}],
        )

    def test_recommendations_are_labelled_as_suggestions(self):
        report = build_incident_report(
            self.analysis,
            "INC-0001",
        )

        self.assertEqual(
            report["recommendations"]["classification"],
            "suggestions",
        )

    def test_root_cause_remains_unestablished(self):
        report = build_incident_report(
            self.analysis,
            "INC-0001",
        )

        self.assertEqual(
            report["diagnostic_assessment"]["root_cause_confidence"],
            "not_established",
        )

    def test_missing_incident_rejected(self):
        with self.assertRaises(ValueError):
            build_incident_report(
                self.analysis,
                "INC-9999",
            )

    def test_empty_incident_id_rejected(self):
        with self.assertRaises(ValueError):
            build_incident_report(
                self.analysis,
                "",
            )

    def test_does_not_mutate_source_report(self):
        original = repr(self.analysis)

        build_incident_report(
            self.analysis,
            "INC-0001",
        )

        self.assertEqual(repr(self.analysis), original)

    # ---------------------------------------------------------
    # Incident report export tests
    # ---------------------------------------------------------

    def test_saves_explicit_json_report(self):
        report = build_incident_report(
            self.analysis,
            "INC-0001",
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "incident.json"

            saved_path = save_incident_report(
                report,
                destination,
            )

            self.assertEqual(saved_path, destination)
            self.assertTrue(destination.exists())

            with destination.open(encoding="utf-8") as stream:
                loaded = json.load(stream)

            self.assertEqual(loaded, report)

    def test_explicit_export_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "incident.json"

            destination.write_text(
                "original",
                encoding="utf-8",
            )

            with self.assertRaises(FileExistsError):
                save_incident_report(
                    {"test": True},
                    destination,
                )

            self.assertEqual(
                destination.read_text(encoding="utf-8"),
                "original",
            )

    def test_rejects_non_json_extension(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "incident.txt"

            with self.assertRaises(ValueError):
                save_incident_report(
                    {"test": True},
                    destination,
                )

    def test_automatic_export_uses_timestamped_filename(self):
        fixed_time = datetime(
            2026, 12, 25, 12, 30, 45,
            tzinfo=timezone.utc,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            saved_path = save_incident_report(
                {"test": True},
                temp_dir,
                automatic=True,
                now=fixed_time,
            )

            self.assertEqual(
                saved_path.name,
                "incident_diagnostic_report_20261225_123045.json",
            )
            self.assertTrue(saved_path.exists())

    def test_automatic_export_handles_filename_collision(self):
        fixed_time = datetime(
            2026, 12, 25, 12, 30, 45,
            tzinfo=timezone.utc,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            first = (
                Path(temp_dir)
                / "incident_diagnostic_report_20261225_123045.json"
            )

            first.write_text(
                "existing",
                encoding="utf-8",
            )

            saved_path = save_incident_report(
                {"test": True},
                temp_dir,
                automatic=True,
                now=fixed_time,
            )

            self.assertEqual(
                saved_path.name,
                "incident_diagnostic_report_20261225_123045_01.json",
            )

            self.assertEqual(
                first.read_text(encoding="utf-8"),
                "existing",
            )

    def test_export_rejects_nan_values(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "invalid.json"

            with self.assertRaises(ValueError):
                save_incident_report(
                    {"invalid": float("nan")},
                    destination,
                )

            self.assertFalse(destination.exists())

    def test_export_rejects_non_dictionary_report(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = Path(temp_dir) / "invalid.json"

            with self.assertRaises(TypeError):
                save_incident_report(
                    [],
                    destination,
                )

            self.assertFalse(destination.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
