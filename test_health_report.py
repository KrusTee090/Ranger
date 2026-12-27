import copy
import unittest

from core.health_report import build_health_report
from core.health_rules import (
    HEALTHY,
    WARNING,
    CRITICAL,
    INSUFFICIENT_DATA,
    NOT_EVALUATED,
    REQUIRED_SUBSYSTEMS,
)


def subsystem(
    status=HEALTHY,
    findings=None,
    evidence=None,
    coverage="complete",
    limitations=None,
):
    return {
        "status": status,
        "coverage": coverage,
        "findings": findings or [],
        "evidence": evidence or [],
        "limitations": limitations or [],
    }


def evaluation(status=HEALTHY):
    return {
        "schema_version": 1,
        "evaluator": "Test Evaluator",
        "evaluator_version": "1.0",
        "policy_version": "1.0",
        "source_timestamp": "2026-12-27T00:00:00+00:00",
        "read_only": True,
        "subsystems": {
            name: subsystem(status)
            for name in REQUIRED_SUBSYSTEMS
        },
        "historical_evidence": {},
        "provider_coverage": [],
        "policy": {"test_policy": True},
        "limitations": ["Test limitation."],
    }


class HealthReportTests(unittest.TestCase):

    def test_all_healthy_produces_healthy_overall(self):
        report = build_health_report(evaluation())

        self.assertEqual(report["overall_status"], HEALTHY)
        self.assertEqual(
            report["summary"]["required_subsystem_count"],
            len(REQUIRED_SUBSYSTEMS),
        )

    def test_critical_takes_precedence_over_warning(self):
        source = evaluation()
        source["subsystems"]["cpu"] = subsystem(CRITICAL)
        source["subsystems"]["memory"] = subsystem(WARNING)

        report = build_health_report(source)

        self.assertEqual(report["overall_status"], CRITICAL)

    def test_warning_takes_precedence_over_insufficient_data(self):
        source = evaluation()
        source["subsystems"]["cpu"] = subsystem(WARNING)
        source["subsystems"]["gpu"] = subsystem(INSUFFICIENT_DATA)

        report = build_health_report(source)

        self.assertEqual(report["overall_status"], WARNING)

    def test_insufficient_data_prevents_false_healthy(self):
        source = evaluation()
        source["subsystems"]["gpu"] = subsystem(INSUFFICIENT_DATA)

        report = build_health_report(source)

        self.assertEqual(
            report["overall_status"],
            INSUFFICIENT_DATA,
        )

    def test_not_evaluated_required_subsystem_prevents_healthy(self):
        source = evaluation()
        source["subsystems"]["reliability"] = subsystem(
            NOT_EVALUATED,
            coverage="not_evaluated",
        )

        report = build_health_report(source)

        self.assertEqual(
            report["overall_status"],
            INSUFFICIENT_DATA,
        )

    def test_all_not_evaluated_produces_not_evaluated(self):
        source = evaluation(NOT_EVALUATED)

        report = build_health_report(source)

        self.assertEqual(
            report["overall_status"],
            NOT_EVALUATED,
        )

    def test_missing_required_subsystem_is_insufficient(self):
        source = evaluation()
        del source["subsystems"]["gpu"]

        report = build_health_report(source)

        self.assertEqual(
            report["subsystems"]["gpu"]["status"],
            INSUFFICIENT_DATA,
        )
        self.assertEqual(
            report["overall_status"],
            INSUFFICIENT_DATA,
        )

    def test_invalid_subsystem_status_is_insufficient(self):
        source = evaluation()
        source["subsystems"]["cpu"]["status"] = "unknown_status"

        report = build_health_report(source)

        self.assertEqual(
            report["subsystems"]["cpu"]["status"],
            INSUFFICIENT_DATA,
        )

    def test_findings_are_aggregated(self):
        source = evaluation()
        source["subsystems"]["cpu"] = subsystem(
            WARNING,
            findings=[{
                "rule_id": "CPU_USAGE_HIGH",
                "severity": "WARNING",
                "title": "CPU utilization elevated",
            }],
        )

        report = build_health_report(source)

        self.assertEqual(report["summary"]["finding_count"], 1)
        self.assertEqual(len(report["findings"]), 1)
        self.assertEqual(
            report["findings"][0]["subsystem"],
            "cpu",
        )

    def test_evidence_is_aggregated(self):
        source = evaluation()
        source["subsystems"]["memory"] = subsystem(
            evidence=[{"metric": "Memory utilization", "value": 92}],
        )

        report = build_health_report(source)

        self.assertEqual(report["summary"]["evidence_count"], 1)
        self.assertEqual(
            report["evidence"][0]["subsystem"],
            "memory",
        )

    def test_info_finding_uses_healthy_status(self):
        source = evaluation()
        source["subsystems"]["storage"] = subsystem(
            findings=[{
                "rule_id": "STORAGE_EXISTING_FINDING",
                "severity": "INFO",
                "status": "info",
                "title": "Informational storage finding",
            }],
        )

        report = build_health_report(source)

        self.assertEqual(
            report["findings"][0]["severity"],
            "INFO",
        )
        self.assertEqual(
            report["findings"][0]["status"],
            HEALTHY,
        )

    def test_report_is_read_only(self):
        source = evaluation()
        original = copy.deepcopy(source)

        report = build_health_report(source)

        self.assertEqual(source, original)
        self.assertIs(report["read_only"], True)

    def test_report_has_version_metadata(self):
        report = build_health_report(evaluation())

        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["report_version"], "1.0")
        self.assertEqual(report["metadata"]["evaluator_version"], "1.0")
        self.assertEqual(report["metadata"]["policy_version"], "1.0")

    def test_coverage_counts_are_present(self):
        source = evaluation()
        source["subsystems"]["gpu"] = subsystem(
            INSUFFICIENT_DATA,
            coverage="partial",
        )

        report = build_health_report(source)

        self.assertEqual(
            report["coverage"]["subsystem_counts"]["complete"],
            len(REQUIRED_SUBSYSTEMS) - 1,
        )
        self.assertEqual(
            report["coverage"]["subsystem_counts"]["partial"],
            1,
        )

    def test_provider_and_history_evidence_are_preserved(self):
        source = evaluation()
        source["provider_coverage"] = [
            {"provider": "psutil", "status": "OK"}
        ]
        source["historical_evidence"] = {
            "cpu_usage_percent": {
                "status": "insufficient_history"
            }
        }

        report = build_health_report(source)

        self.assertEqual(
            report["provider_coverage"][0]["provider"],
            "psutil",
        )
        self.assertEqual(
            report["historical_evidence"]["cpu_usage_percent"]["status"],
            "insufficient_history",
        )

    def test_malformed_findings_are_omitted(self):
        source = evaluation()
        source["subsystems"]["cpu"] = subsystem(
            findings=["invalid finding"],
        )

        report = build_health_report(source)

        self.assertEqual(report["summary"]["finding_count"], 0)
        self.assertTrue(report["limitations"])

    def test_non_mapping_evaluation_rejected(self):
        with self.assertRaises(TypeError):
            build_health_report([])

    def test_malformed_subsystems_container_is_not_healthy(self):
        source = evaluation()
        source["subsystems"] = None

        report = build_health_report(source)

        self.assertEqual(
            report["overall_status"],
            INSUFFICIENT_DATA,
        )


if __name__ == "__main__":
    unittest.main()
