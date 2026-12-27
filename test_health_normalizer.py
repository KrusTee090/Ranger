
import unittest
from unittest import result

from core.health_normalizer import normalize_snapshot


def make_snapshot():
    return {
        "schema_version": 1,
        "engine_version": "1.0",
        "sequence": 1,
        "timestamp": "2026-12-27T10:00:00+06:00",
        "administrator": True,
        "monitoring_mode": "ADVANCED",
        "providers": {
            "system": {
                "status": "OK",
                "fresh": True,
                "stale": False,
                "data": {
                    "cpu": {"usage_percent": 45.0},
                    "memory": {"usage_percent": 60.0},
                },
                "collected_at": "2026-12-27T10:00:00+06:00",
            },
            "gpu": {
                "status": "DEGRADED",
                "fresh": True,
                "stale": False,
                "data": [{
                    "index": 0,
                    "name": "Test GPU",
                    "usage_percent": 50.0,
                    "temperature_c": 65.0,
                    "driver_version": "test-driver",
                    "vram_total_gb": 12.0,
                    "vram_used_gb": 4.8,
                    "vram_free_gb": 7.2,
                    "vram_usage_percent": 40.0,
                    "power_watts": 180.0,
                    "power_limit_watts": 320.0,
                    "core_clock_mhz": 1800,
                    "memory_clock_mhz": 9500,
                    "fan_speed_percent": 45,
                }],
                "collected_at": "2026-12-27T10:00:00+06:00",
            },
            "sensors": {
                "status": "DEGRADED",
                "fresh": True,
                "stale": False,
                "data": {
                    "administrator": True,
                    "monitoring_mode": "ADVANCED",
                    "cpu_access_suspect": False,
                    "capabilities": {"cpu_temperature": True},
                    "sensors": [
                        {
                            "hardware_name": "Test CPU",
                            "hardware_type": "Cpu",
                            "sensor_name": "CPU Package",
                            "sensor_type": "Temperature",
                            "unit": "°C",
                            "raw_value": 70.0,
                            "value": 70.0,
                            "status": "VALID",
                            "usable": True,
                            "reason": None,
                        },
                        {
                            "hardware_name": "Test Board",
                            "hardware_type": "Motherboard",
                            "sensor_name": "Temperature #1",
                            "sensor_type": "Temperature",
                            "unit": "°C",
                            "raw_value": 45.0,
                            "value": None,
                            "status": "SUSPICIOUS",
                            "usable": False,
                            "reason": "Test rejection",
                        },
                    ],
                    "warnings": ["Some sensors unavailable"],
                    "errors": [],
                },
            },
            "storage": {
                "status": "OK",
                "fresh": True,
                "stale": False,
                "data": {
                    "provider_available": True,
                    "total_devices": 1,
                    "drives": [],
                    "errors": [],
                },
            },
        },
    }


class HealthNormalizerTests(unittest.TestCase):

    def test_normalizes_basic_measurements(self):
        result = normalize_snapshot(make_snapshot())

        self.assertEqual(
            result["measurements"]["cpu_usage_percent"]["value"],
            45.0,
        )
        self.assertEqual(
            result["measurements"]["memory_usage_percent"]["value"],
            60.0,
        )

    def test_missing_readings_remain_missing(self):
        snapshot = make_snapshot()
        snapshot["providers"]["system"]["data"]["cpu"]["usage_percent"] = None

        result = normalize_snapshot(snapshot)

        metric = result["measurements"]["cpu_usage_percent"]
        self.assertIsNone(metric["value"])
        self.assertFalse(metric["available"])

    def test_degraded_provider_can_supply_valid_reading(self):
        result = normalize_snapshot(make_snapshot())

        gpu = result["gpus"][0]["temperature_c"]

        self.assertEqual(gpu["value"], 65.0)
        self.assertTrue(gpu["eligible_for_current_assessment"])
    def test_gpu_vram_fields_match_provider_schema(self):
        result = normalize_snapshot(make_snapshot())
        gpu = result["gpus"][0]

        self.assertEqual(gpu["vram_total_gb"], 12.0)
        self.assertEqual(gpu["vram_used_gb"], 4.8)
        self.assertEqual(gpu["vram_free_gb"], 7.2)
        self.assertEqual(gpu["vram_usage_percent"]["value"], 40.0)
        self.assertTrue(
        gpu["vram_usage_percent"]["eligible_for_current_assessment"]
        )
        self.assertEqual(gpu["driver_version"], "test-driver")
        self.assertEqual(gpu["power_watts"]["value"], 180.0)
    
    def test_stale_provider_is_not_current_evidence(self):
        snapshot = make_snapshot()
        snapshot["providers"]["system"]["stale"] = True

        result = normalize_snapshot(snapshot)

        metric = result["measurements"]["cpu_usage_percent"]
        self.assertEqual(metric["value"], 45.0)
        self.assertFalse(metric["eligible_for_current_assessment"])

    def test_unusable_sensor_value_is_not_exposed_as_valid(self):
        result = normalize_snapshot(make_snapshot())

        valid_sensor, invalid_sensor = result["sensors"]

        self.assertTrue(valid_sensor["usable"])
        self.assertEqual(valid_sensor["value"], 70.0)

        self.assertFalse(invalid_sensor["usable"])
        self.assertIsNone(invalid_sensor["value"])
        self.assertEqual(invalid_sensor["reason"], "Test rejection")

    def test_admin_and_mode_are_preserved(self):
        result = normalize_snapshot(make_snapshot())

        self.assertTrue(result["administrator"])
        self.assertEqual(result["monitoring_mode"], "ADVANCED")

    def test_invalid_snapshot_is_rejected(self):
        with self.assertRaises(TypeError):
            normalize_snapshot(None)


if __name__ == "__main__":
    unittest.main()
