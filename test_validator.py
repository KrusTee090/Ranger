"""Hardware-independent regression tests for SensorMonitor V1.2."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.sensor_monitor import SensorMonitor
from core.sensor_validator import SensorValidator


class ValidatorTests(unittest.TestCase):
    def test_original_and_new_rules(self):
        cases = [
            ("Temperature", 52.5, "Cpu", "Core (Tctl/Tdie)", 67.16, "VALID"),
            ("Temperature", 0, "Cpu", "Core (Tctl/Tdie)", 67.16, "SUSPICIOUS"),
            ("Power", 0, "Cpu", "Package", 67.16, "SUSPICIOUS"),
            ("Clock", 0, "Cpu", "Cores (Average)", 67.16, "SUSPICIOUS"),
            ("Load", 67.16, "Cpu", "CPU Total", 67.16, "VALID"),
            ("Fan", 0, "GpuNvidia", "GPU Fan", None, "VALID"),
            ("Clock", None, "Cpu", "Core #1", 67.16, "UNAVAILABLE"),
            ("Load", 150, "Cpu", "CPU Total", None, "INVALID"),
            ("Fan", -500, "Motherboard", "CPU Fan", None, "INVALID"),
            ("Temperature", float("nan"), "Cpu", "CPU Temperature", None, "INVALID"),
            ("Temperature", 65, "GpuNvidia", "GPU Core", None, "VALID"),
            ("Temperature", 200, "Cpu", "CPU Temperature", None, "SUSPICIOUS"),
            ("Power", 0, "Cpu", "Package", 2, "SUSPICIOUS"),
            ("Clock", 0, "Cpu", "Cores (Average)", 2, "SUSPICIOUS"),
            ("Clock", 0, "Cpu", "Cores (Average Effective)", 2, "VALID"),
            ("Clock", 0, "Cpu", "Core #1 (Effective)", 2, "VALID"),
            ("Temperature", float("inf"), "Cpu", "CPU Temperature", None, "INVALID"),
        ]
        for kind, value, hw, name, load, expected in cases:
            with self.subTest(kind=kind, name=name, value=value, load=load):
                result = SensorValidator.validate(kind, value, hw, name, load)
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["usable"], expected == "VALID")


def cpu_frame(temp, power, clock, hw_id="/amdcpu/0"):
    fields = [
        ("Temperature", "Core (Tctl/Tdie)", temp),
        ("Power", "Package", power),
        ("Clock", "Cores (Average)", clock),
        ("Clock", "Cores (Average Effective)", 0),
        ("Voltage", "Core VID", 1.55),
        ("Load", "CPU Total", 2),
    ]
    return [
        dict(hardware_name="Simulated CPU", hardware_type="Cpu",
             hardware_id=hw_id, sensor_name=name, sensor_id=f"{hw_id}/{i}",
             sensor_type=kind, raw_value=value)
        for i, (kind, name, value) in enumerate(fields)
    ]


class MonitorTests(unittest.TestCase):
    def make_monitor(self, admin=False):
        # No real hardware providers or elevation are used.
        with patch.object(SensorMonitor, "check_admin", return_value=admin), \
             patch.object(SensorMonitor, "initialize_lhm"), \
             patch.object(SensorMonitor, "initialize_nvml"):
            monitor = SensorMonitor()
        self.addCleanup(monitor.close)
        return monitor

    def scan(self, monitor, frame, load=2):
        with patch.object(monitor, "collect_lhm_sensors", return_value=frame), \
             patch("core.sensor_monitor.psutil.cpu_percent", return_value=load), \
             patch("core.sensor_monitor.psutil.cpu_freq",
                   return_value=SimpleNamespace(current=3500)), \
             patch("core.sensor_monitor.psutil.virtual_memory",
                   return_value=SimpleNamespace(percent=42)):
            data = monitor.get_sensor_summary()
        json.dumps(data, allow_nan=False)
        return data

    def test_standard_idle_failure_and_fallback(self):
        monitor = self.make_monitor()
        data = self.scan(monitor, cpu_frame(0, 0, 0))
        self.assertEqual(data["monitoring_mode"], "STANDARD")
        self.assertTrue(data["cpu_access_suspect"])
        self.assertFalse(data["capabilities"]["cpu_temperature"])
        self.assertFalse(data["capabilities"]["cpu_package_power"])
        self.assertFalse(data["capabilities"]["cpu_voltage"])
        self.assertTrue(data["capabilities"]["cpu_frequency"])
        record = next(s for s in data["temperatures"])
        self.assertEqual(record["raw_value"], 0)
        self.assertIsNone(record["value"])
        self.assertIsNone(record["average"])
        self.assertEqual(record["rejected_samples"], 1)
        self.assertTrue(any(s["source"] == "psutil" and s["sensor_type"] == "Clock"
                            for s in data["clocks"]))

    def test_persistence_and_recovery(self):
        monitor = self.make_monitor()
        self.assertTrue(self.scan(monitor, cpu_frame(0, 0, 0), 67)["cpu_access_suspect"])
        self.assertTrue(self.scan(monitor, cpu_frame(0, 0, 0), 2)["cpu_access_suspect"])
        self.assertTrue(self.scan(monitor, [], 0)["cpu_access_suspect"])
        self.assertTrue(self.scan(monitor, cpu_frame(51.25, 23.6, 3499))["cpu_access_suspect"])
        self.assertTrue(self.scan(monitor, [], 0)["cpu_access_suspect"])
        self.assertTrue(self.scan(monitor, cpu_frame(51.25, 23.6, 3499))["cpu_access_suspect"])
        data = self.scan(monitor, cpu_frame(52, 24, 3500))
        self.assertFalse(data["cpu_access_suspect"])
        record = data["temperatures"][0]
        self.assertEqual(record["value"], 52)
        self.assertEqual(record["average"], 52)
        self.assertEqual(record["samples"], 1)
        self.assertEqual(record["rejected_samples"], 4)

    def test_advanced_valid_idle(self):
        monitor = self.make_monitor(admin=True)
        data = self.scan(monitor, cpu_frame(51.25, 23.6, 3499))
        self.assertEqual(data["monitoring_mode"], "ADVANCED")
        self.assertFalse(data["cpu_access_suspect"])
        self.assertTrue(data["capabilities"]["cpu_temperature"])
        self.assertTrue(data["capabilities"]["cpu_package_power"])
        self.assertTrue(data["capabilities"]["cpu_frequency"])
        self.assertEqual(data["temperatures"][0]["value"], 51.25)
        effective = next(s for s in data["clocks"] if "Effective" in s["sensor_name"])
        self.assertEqual(effective["value"], 0)

    def test_cpu_groups_are_independent(self):
        monitor = self.make_monitor()
        data = self.scan(monitor, cpu_frame(0, 0, 0) + cpu_frame(50, 20, 3000, "/cpu/1"))
        self.assertEqual(data["cpu_access_suspect_ids"], ["/amdcpu/0"])
        valid = next(s for s in data["temperatures"] if s["hardware_id"] == "/cpu/1")
        self.assertEqual(valid["value"], 50)

    def test_provider_unavailable(self):
        monitor = self.make_monitor()
        data = self.scan(monitor, [])
        self.assertFalse(data["providers"]["LibreHardwareMonitor"])
        self.assertFalse(data["capabilities"]["cpu_temperature"])
        self.assertTrue(data["capabilities"]["cpu_frequency"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
