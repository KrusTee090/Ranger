import copy
import unittest

from core.health_evaluator import evaluate_health
from core.health_rules import (
    HEALTHY,
    WARNING,
    CRITICAL,
    INSUFFICIENT_DATA,
    NOT_EVALUATED,
)


def metric(value, eligible=True):
    return {
        "value": value,
        "unit": "%",
        "source": "test_provider",
        "collected_at": "2026-12-27T00:00:00+00:00",
        "available": value is not None,
        "eligible_for_current_assessment": eligible,
    }


def cpu_sensor(value, hardware_type="Cpu", eligible=True):
    return {
        "hardware_type": hardware_type,
        "hardware_name": hardware_type,
        "sensor_type": "Temperature",
        "sensor_name": "Package",
        "unit": "°C",
        "source": "test_sensor",
        "value": value,
        "usable": True,
        "eligible_for_current_assessment": eligible,
        "collected_at": "2026-12-27T00:00:00+00:00",
    }


def gpu(name, temperature, eligible=True):
    return {
        "index": 0,
        "name": name,
        "temperature_c": {
            "value": temperature,
            "unit": "°C",
            "source": "test_gpu",
            "collected_at": "2026-12-27T00:00:00+00:00",
            "available": temperature is not None,
            "eligible_for_current_assessment": eligible,
        },
    }


def complete_storage():
    return {
        "provider": "smartctl",
        "provider_available": True,
        "total_devices": 1,
        "drives": [{
            "device": "/dev/test",
            "model": "Test Drive",
            "collection_status": "COMPLETE",
            "smart_passed": True,
            "health_status": "NO_ALERTS_REPORTED",
            "findings": [],
            "metrics": {},
        }],
        "errors": [],
    }


def snapshot():
    return {
        "timestamp": "2026-12-27T00:00:00+00:00",
        "providers": {},
        "measurements": {
            "cpu_usage_percent": metric(25),
            "memory_usage_percent": metric(40),
        },
        "gpus": [gpu("Test GPU", 55)],
        "sensors": [cpu_sensor(55)],
        "storage": complete_storage(),
    }


class HealthEvaluatorTests(unittest.TestCase):

    def test_missing_data_is_not_healthy(self):
        result = evaluate_health({
            "timestamp": None,
            "providers": {},
            "measurements": {},
            "gpus": [],
            "sensors": [],
            "storage": {},
        })

        subsystems = result["subsystems"]

        for name in ("cpu", "gpu", "memory", "thermal", "storage"):
            self.assertEqual(
                subsystems[name]["status"],
                INSUFFICIENT_DATA,
                name,
            )

        self.assertEqual(
            subsystems["reliability"]["status"],
            NOT_EVALUATED,
        )

    def test_cpu_usage_warning_threshold(self):
        data = snapshot()
        data["measurements"]["cpu_usage_percent"] = metric(90)

        result = evaluate_health(data)
        cpu = result["subsystems"]["cpu"]

        self.assertEqual(cpu["status"], WARNING)
        self.assertTrue(any(
            finding["rule_id"] == "CPU_USAGE_HIGH"
            for finding in cpu["findings"]
        ))

    def test_cpu_usage_critical_threshold(self):
        data = snapshot()
        data["measurements"]["cpu_usage_percent"] = metric(98)

        result = evaluate_health(data)

        self.assertEqual(
            result["subsystems"]["cpu"]["status"],
            CRITICAL,
        )

    def test_stale_cpu_metric_is_not_used(self):
        data = snapshot()
        data["measurements"]["cpu_usage_percent"] = metric(
            99, eligible=False
        )

        result = evaluate_health(data)
        cpu = result["subsystems"]["cpu"]

        self.assertFalse(any(
            finding["rule_id"] == "CPU_USAGE_HIGH"
            for finding in cpu["findings"]
        ))
        self.assertEqual(cpu["status"], INSUFFICIENT_DATA)

    def test_cpu_temperature_uses_cpu_sensor_only(self):
        data = snapshot()
        data["sensors"] = [
            cpu_sensor(99, hardware_type="Motherboard")
        ]

        result = evaluate_health(data)
        cpu = result["subsystems"]["cpu"]

        self.assertFalse(any(
            finding["rule_id"] == "CPU_TEMPERATURE_HIGH"
            for finding in cpu["findings"]
        ))
        self.assertTrue(any(
            "CPU temperature" in item
            for item in cpu["limitations"]
        ))

    def test_cpu_temperature_warning(self):
        data = snapshot()
        data["sensors"] = [cpu_sensor(85)]

        result = evaluate_health(data)
        cpu = result["subsystems"]["cpu"]

        self.assertTrue(any(
            finding["rule_id"] == "CPU_TEMPERATURE_HIGH"
            and finding["severity"] == "WARNING"
            for finding in cpu["findings"]
        ))

    def test_cpu_temperature_critical(self):
        data = snapshot()
        data["sensors"] = [cpu_sensor(95)]

        result = evaluate_health(data)

        self.assertEqual(
            result["subsystems"]["cpu"]["status"],
            CRITICAL,
        )

    def test_memory_critical_threshold(self):
        data = snapshot()
        data["measurements"]["memory_usage_percent"] = metric(97)

        result = evaluate_health(data)

        self.assertEqual(
            result["subsystems"]["memory"]["status"],
            CRITICAL,
        )

    def test_gpu_devices_are_evaluated_individually(self):
        data = snapshot()
        data["gpus"] = [
            gpu("GPU A", 70),
            {
                **gpu("GPU B", 96),
                "index": 1,
            },
        ]

        result = evaluate_health(data)
        gpu_result = result["subsystems"]["gpu"]

        self.assertEqual(gpu_result["status"], CRITICAL)
        self.assertEqual(len(gpu_result["evidence"]), 2)
        self.assertEqual(len(gpu_result["findings"]), 1)
        self.assertEqual(
            gpu_result["findings"][0]["observed_value"],
            96,
        )

    def test_missing_gpu_temperature_is_insufficient(self):
        data = snapshot()
        data["gpus"] = [gpu("Test GPU", None)]

        result = evaluate_health(data)

        self.assertEqual(
            result["subsystems"]["gpu"]["status"],
            INSUFFICIENT_DATA,
        )

    def test_thermal_does_not_duplicate_findings(self):
        data = snapshot()
        data["sensors"] = [cpu_sensor(96)]

        result = evaluate_health(data)

        self.assertEqual(
            result["subsystems"]["cpu"]["status"],
            CRITICAL,
        )
        self.assertEqual(
            result["subsystems"]["thermal"]["status"],
            CRITICAL,
        )
        self.assertEqual(
            result["subsystems"]["thermal"]["findings"],
            [],
        )

    def test_complete_storage_without_alerts(self):
        result = evaluate_health(snapshot())

        self.assertEqual(
            result["subsystems"]["storage"]["status"],
            HEALTHY,
        )

    def test_storage_critical_finding_is_preserved(self):
        data = snapshot()
        data["storage"]["drives"][0].update({
            "health_status": "CRITICAL",
            "findings": [{
                "code": "smart_failed",
                "severity": "CRITICAL",
                "message": "Drive reports a failing SMART status.",
                "recommendation": "Back up important files.",
            }],
        })

        result = evaluate_health(data)
        storage = result["subsystems"]["storage"]

        self.assertEqual(storage["status"], CRITICAL)
        self.assertEqual(len(storage["findings"]), 1)
        self.assertEqual(
            storage["findings"][0]["evidence"][0]["original_code"],
            "smart_failed",
        )
        self.assertEqual(
            storage["findings"][0]["recommendations"],
            ["Back up important files."],
        )

    def test_incomplete_storage_is_not_healthy(self):
        data = snapshot()
        data["storage"]["drives"][0]["collection_status"] = "PARTIAL"

        result = evaluate_health(data)

        self.assertEqual(
            result["subsystems"]["storage"]["status"],
            INSUFFICIENT_DATA,
        )

    def test_unknown_storage_health_is_not_healthy(self):
        data = snapshot()
        data["storage"]["drives"][0]["health_status"] = "UNKNOWN"
        data["storage"]["drives"][0]["smart_passed"] = None

        result = evaluate_health(data)

        self.assertEqual(
            result["subsystems"]["storage"]["status"],
            INSUFFICIENT_DATA,
        )

    def test_crash_incident_is_reliability_warning_not_hardware_failure(self):
        report = {
            "recognized_event_count": 1,
            "limitations": ["Test limitation."],
            "incidents": [{
                "incident_id": "INC-0001",
                "incident_type": "application_crash",
                "title": "Application crash detected",
                "classification_confidence": "high",
                "root_cause_assessment": "undetermined",
                "root_cause_confidence": "not_established",
                "assessment": {
                    "evidence": {
                        "coverage": "partial",
                        "windows_event_count": 1,
                        "monitoring_session_count": 0,
                        "metric_sample_count": 0,
                    }
                },
            }],
        }

        result = evaluate_health(
            snapshot(),
            crash_report=report,
        )

        reliability = result["subsystems"]["reliability"]

        self.assertEqual(reliability["status"], WARNING)
        self.assertEqual(len(reliability["findings"]), 1)
        self.assertIn(
            "This finding does not prove a hardware fault.",
            reliability["findings"][0]["limitations"],
        )
        self.assertEqual(
            reliability["evidence"][0]["root_cause_assessment"],
            "undetermined",
        )

    def test_reliability_without_report_is_not_evaluated(self):
        result = evaluate_health(snapshot())

        self.assertEqual(
            result["subsystems"]["reliability"]["status"],
            NOT_EVALUATED,
        )

    def test_malformed_crash_report_limitations_are_handled(self):
        report = {
            "recognized_event_count": 0,
            "incidents": [],
            "limitations": "malformed limitations",
        }

        result = evaluate_health(
            snapshot(),
            crash_report=report,
        )

        reliability = result["subsystems"]["reliability"]

        self.assertEqual(reliability["status"], HEALTHY)
        self.assertIn(
            "Crash Analyzer limitations were malformed.",
            reliability["limitations"],
        )

    def test_history_gate_is_preserved(self):
        history = {
            "cpu_usage_percent": {
                "sessions": [{
                    "session_id": "session-a",
                    "gate": {
                        "eligible": False,
                        "status": "insufficient_history",
                    },
                    "observations": [{"value": 50}],
                    "coverage": {},
                }],
                "limitations": ["Not enough elapsed time."],
            }
        }

        result = evaluate_health(snapshot(), history=history)

        self.assertEqual(
            result["historical_evidence"]["cpu_usage_percent"]["status"],
            "insufficient_history",
        )

    def test_sufficient_history_gate_is_preserved(self):
        history = {
            "cpu_usage_percent": {
                "sessions": [{
                    "session_id": "session-a",
                    "gate": {
                        "eligible": True,
                        "status": "sufficient_history",
                    },
                    "observations": [{"value": 50}] * 10,
                    "coverage": {},
                }],
                "limitations": [],
            }
        }

        result = evaluate_health(snapshot(), history=history)

        self.assertEqual(
            result["historical_evidence"]["cpu_usage_percent"]["status"],
            "sufficient_history",
        )

    def test_threshold_override(self):
        data = snapshot()
        data["measurements"]["cpu_usage_percent"] = metric(80)

        result = evaluate_health(
            data,
            thresholds={
                "cpu_usage_percent": {
                    "warning": 75,
                    "critical": 95,
                }
            },
        )

        self.assertEqual(
            result["subsystems"]["cpu"]["status"],
            WARNING,
        )

    def test_invalid_threshold_override_is_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_health(
                snapshot(),
                thresholds={
                    "cpu_usage_percent": {
                        "warning": 99,
                        "critical": 90,
                    }
                },
            )

    def test_input_data_is_not_mutated(self):
        data = snapshot()
        original = copy.deepcopy(data)

        evaluate_health(data)

        self.assertEqual(data, original)

    def test_overall_status_is_not_part_of_phase_14_2(self):
        result = evaluate_health(snapshot())

        self.assertNotIn("overall_status", result)
        self.assertNotIn("overall", result)

    def test_non_finite_metric_is_rejected(self):
        data = snapshot()
        data["measurements"]["cpu_usage_percent"] = metric(float("nan"))

        result = evaluate_health(data)

        self.assertFalse(any(
            finding["rule_id"] == "CPU_USAGE_HIGH"
            for finding in result["subsystems"]["cpu"]["findings"]
        ))


if __name__ == "__main__":
    unittest.main(verbosity=2)