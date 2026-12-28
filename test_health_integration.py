
import copy
import unittest

from core.monitoring_engine import MonitoringEngine
from core.health_normalizer import normalize_snapshot
from core.health_evaluator import evaluate_health
from core.health_report import build_health_report


class FakeProvider:
    def __init__(self, result):
        self.result = result

    def __getattr__(self, name):
        allowed = {
            "get_all_metrics",
            "get_gpu_info",
            "get_process_summary",
            "get_rates",
            "get_sensor_summary",
            "get_all_hardware",
            "get_all_storage_health",
        }

        if name not in allowed:
            raise AttributeError(name)

        def collect(**kwargs):
            return copy.deepcopy(self.result)

        return collect


class SequencedSystemProvider:
    def __init__(self):
        self.calls = 0

    def get_all_metrics(self):
        self.calls += 1

        if self.calls == 1:
            return {
                "cpu": {"usage_percent": 45.0},
                "memory": {"usage_percent": 60.0},
            }

        raise RuntimeError("Synthetic provider failure.")


def make_factories():
    system = {
        "cpu": {"usage_percent": 45.0},
        "memory": {"usage_percent": 60.0},
    }

    gpu = [{
        "index": 0,
        "name": "Integration Test GPU",
        "usage_percent": 50.0,
        "temperature_c": 65.0,
        "driver_version": "test-driver",
        "vram_total_gb": 12.0,
        "vram_used_gb": 4.0,
        "vram_free_gb": 8.0,
        "vram_usage_percent": 33.3,
        "power_watts": 180.0,
        "power_limit_watts": 320.0,
        "core_clock_mhz": 1800,
        "memory_clock_mhz": 9500,
        "fan_speed_percent": 45,
    }]

    processes = {
        "total_processes": 100,
        "started_pids": [],
        "stopped_pids": [],
        "reused_pids": [],
    }

    rates = {
        "disk": {
            "total_read_mib_s": 1.0,
            "total_write_mib_s": 0.5,
            "added_devices": [],
            "removed_devices": [],
        },
        "network": {
            "total_upload_mib_s": 0.1,
            "total_download_mib_s": 0.2,
            "added_adapters": [],
            "removed_adapters": [],
        },
    }

    sensors = {
        "administrator": True,
        "monitoring_mode": "ADVANCED",
        "cpu_access_suspect": False,
        "valid_sensors": 1,
        "suspicious_sensors": 0,
        "invalid_sensors": 0,
        "unavailable_sensors": 0,
        "capabilities": {"cpu_temperature": True},
        "sensors": [{
            "hardware_name": "Integration Test CPU",
            "hardware_type": "Cpu",
            "sensor_name": "CPU Package",
            "sensor_type": "Temperature",
            "unit": "°C",
            "raw_value": 65.0,
            "value": 65.0,
            "status": "VALID",
            "usable": True,
            "reason": None,
        }],
        "temperatures": [],
        "warnings": [],
        "errors": [],
    }

    hardware = {
        "operating_system": {"name": "Integration Test OS"},
        "cpu": {},
        "motherboard": {},
        "storage": [],
        "errors": [],
    }

    storage = {
        "provider_available": True,
        "total_devices": 1,
        "errors": [],
        "drives": [{
            "device": "test-device",
            "device_type": "SSD",
            "protocol": "SATA",
            "model": "Integration Test Drive",
            "firmware": "1.0",
            "capacity_bytes": 512000000000,
            "capacity_gib": 476.8,
            "media_type": "SSD",
            "smart_passed": True,
            "exit_status": 0,
            "collection_status": "COMPLETE",
            "collection_error": None,
            "metrics": {},
            "health_status": "NO_ALERTS_REPORTED",
            "findings": [],
        }],
    }

    results = {
        "system": system,
        "gpu": gpu,
        "processes": processes,
        "rates": rates,
        "sensors": sensors,
        "hardware": hardware,
        "storage": storage,
    }

    return {
        name: (lambda result=result: FakeProvider(result))
        for name, result in results.items()
    }


class HealthIntegrationTests(unittest.TestCase):

    def test_monitoring_engine_to_health_report_pipeline(self):
        intervals = {
            name: 1.0
            for name in MonitoringEngine.DEFAULT_INTERVALS
        }

        engine = MonitoringEngine(
            intervals=intervals,
            factories=make_factories(),
        )

        try:
            snapshot = engine.poll()

            self.assertEqual(snapshot["sequence"], 1)
            self.assertEqual(
                set(snapshot["providers"]),
                set(MonitoringEngine.PROVIDERS),
            )

            for provider in snapshot["providers"].values():
                self.assertIn(
                    provider["status"],
                    ("OK", "DEGRADED", "UNAVAILABLE", "ERROR"),
                )

            original_snapshot = copy.deepcopy(snapshot)

            normalized = normalize_snapshot(snapshot)

            self.assertIsInstance(normalized, dict)
            self.assertEqual(snapshot, original_snapshot)

            evaluation = evaluate_health(normalized)

            self.assertIsInstance(evaluation, dict)
            self.assertTrue(evaluation["read_only"])

            report = build_health_report(evaluation)

            self.assertIsInstance(report, dict)
            self.assertTrue(report["read_only"])
            self.assertIn(
                report["overall_status"],
                (
                    "healthy",
                    "warning",
                    "critical",
                    "insufficient_data",
                    "not_evaluated",
                ),
            )

            self.assertEqual(
                set(report["subsystems"]),
                {
                    "cpu",
                    "gpu",
                    "memory",
                    "thermal",
                    "storage",
                    "reliability",
                },
            )

            self.assertEqual(
                report["subsystems"]["reliability"]["status"],
                "not_evaluated",
            )

        finally:
            engine.close()

    def test_engine_snapshot_is_detached(self):
        engine = MonitoringEngine(
            factories=make_factories(),
        )

        try:
            first = engine.poll()

            first["providers"]["system"]["data"]["cpu"]["usage_percent"] = 999

            second = engine.poll()

            self.assertNotEqual(
                second["providers"]["system"]["data"]["cpu"]["usage_percent"],
                999,
            )

        finally:
            engine.close()

    def test_failed_provider_preserves_data_but_marks_it_stale(self):
        clock_value = [0.0]

        system_provider = SequencedSystemProvider()

        factories = make_factories()
        factories["system"] = lambda: system_provider

        intervals = {
            name: 1.0
            for name in MonitoringEngine.DEFAULT_INTERVALS
        }

        engine = MonitoringEngine(
            intervals=intervals,
            factories=factories,
            clock=lambda: clock_value[0],
        )

        try:
            first_snapshot = engine.poll()

            self.assertEqual(
                first_snapshot["providers"]["system"]["status"],
                "OK",
            )

            self.assertEqual(system_provider.calls, 1)

            # Advance time so the next collection is due.
            clock_value[0] = 3.0

            second_snapshot = engine.poll()
            system = second_snapshot["providers"]["system"]

            self.assertEqual(system_provider.calls, 2)

            self.assertEqual(system["status"], "ERROR")
            self.assertTrue(system["stale"])
            self.assertFalse(system["fresh"])

            # Previous data must remain available.
            self.assertEqual(
                system["data"]["cpu"]["usage_percent"],
                45.0,
            )

            normalized = normalize_snapshot(second_snapshot)

            normalized_system = normalized["providers"]["system"]

            self.assertEqual(normalized_system["status"], "ERROR")
            self.assertTrue(normalized_system["stale"])
            self.assertFalse(
                normalized_system["eligible_for_current_assessment"]
            )

            cpu_metric = normalized["measurements"]["cpu_usage_percent"]

            self.assertEqual(cpu_metric["value"], 45.0)
            self.assertFalse(
                cpu_metric["eligible_for_current_assessment"]
            )

            evaluation = evaluate_health(normalized)

            self.assertEqual(
                evaluation["subsystems"]["cpu"]["status"],
                "insufficient_data",
            )

            self.assertFalse(any(
                finding["rule_id"] == "CPU_USAGE_HIGH"
                for finding in evaluation["subsystems"]["cpu"]["findings"]
            ))

            report = build_health_report(evaluation)

            self.assertEqual(
                report["subsystems"]["cpu"]["status"],
                "insufficient_data",
            )

        finally:
            engine.close()

    def test_unavailable_gpu_provider_is_not_healthy(self):
        factories = make_factories()
        factories["gpu"] = lambda: FakeProvider([])

        engine = MonitoringEngine(
            factories=factories,
        )

        try:
            snapshot = engine.poll()

            self.assertEqual(
                snapshot["providers"]["gpu"]["status"],
                "UNAVAILABLE",
            )

            normalized = normalize_snapshot(snapshot)

            self.assertFalse(
                normalized["providers"]["gpu"][
                    "eligible_for_current_assessment"
                ]
            )

            evaluation = evaluate_health(normalized)

            self.assertEqual(
                evaluation["subsystems"]["gpu"]["status"],
                "insufficient_data",
            )

            report = build_health_report(evaluation)

            self.assertEqual(
                report["subsystems"]["gpu"]["status"],
                "insufficient_data",
            )

        finally:
            engine.close()
    def test_incomplete_storage_collection_is_not_healthy(self):
        factories = make_factories()

        partial_storage = {
            "provider_available": True,
            "total_devices": 1,
            "errors": [],
            "drives": [{
                "device": "test-device",
                "device_type": "SSD",
                "protocol": "SATA",
                "model": "Integration Test Drive",
                "firmware": "1.0",
                "capacity_bytes": 512000000000,
                "capacity_gib": 476.8,
                "media_type": "SSD",
                "smart_passed": True,
                "exit_status": 4,
                "collection_status": "PARTIAL",
                "collection_error": "Synthetic incomplete collection.",
                "metrics": {},
                "health_status": "NO_ALERTS_REPORTED",
                "findings": [],
            }],
        }

        factories["storage"] = (
            lambda: FakeProvider(partial_storage)
        )

        engine = MonitoringEngine(
            factories=factories,
        )

        try:
            snapshot = engine.poll()

            self.assertEqual(
                snapshot["providers"]["storage"]["status"],
                "DEGRADED",
            )

            normalized = normalize_snapshot(snapshot)

            self.assertEqual(
                normalized["providers"]["storage"]["status"],
                "DEGRADED",
            )

            evaluation = evaluate_health(normalized)

            self.assertEqual(
                evaluation["subsystems"]["storage"]["status"],
                "insufficient_data",
            )

            report = build_health_report(evaluation)

            self.assertEqual(
                report["subsystems"]["storage"]["status"],
                "insufficient_data",
            )

            self.assertNotEqual(
                report["subsystems"]["storage"]["status"],
                "healthy",
            )

        finally:
            engine.close()

if __name__ == "__main__":
    unittest.main()
