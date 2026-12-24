"""Unit tests using fully synthetic providers; never access Windows hardware."""
import json
import threading
import unittest
from unittest.mock import Mock

from core.monitoring_engine import MonitoringEngine


class Clock:
    def __init__(self):
        self.value = 0.0
    def __call__(self):
        return self.value
    def advance(self, seconds):
        self.value += seconds


class FakeProvider:
    def __init__(self, method, payload):
        self.collect = Mock(return_value=payload)
        setattr(self, method, self.collect)
        self.close = Mock()


def payloads():
    return dict(
        system={"cpu": {"usage_percent": 20}, "memory": {"usage_percent": 40}},
        gpu=[{"name": "Synthetic GPU", "usage_percent": 18}],
        processes={"total_processes": 123, "started_pids": [12], "stopped_pids": []},
        rates={"disk": {"total_read_mib_s": 1.5, "total_write_mib_s": 0},
               "network": {"total_upload_mib_s": 0, "total_download_mib_s": 0.1}},
        sensors={"valid_sensors": 1, "temperatures": [
            {"hardware_type": "Cpu", "hardware_id": "/cpu/0", "sensor_name": "Core (Tctl/Tdie)",
             "usable": True, "value": 51.25}], "warnings": [], "errors": []},
        hardware={"cpu": [{"name": "Synthetic CPU"}], "errors": []},
        storage={"provider_available": True, "drives": [
            {"device": "/dev/sda", "model": "Synthetic HDD", "collection_status": "COMPLETE",
             "health_status": "NO_ALERTS_REPORTED"}], "errors": []},
    )


class EngineTests(unittest.TestCase):
    def make(self):
        self.clock = Clock()
        self.samples = {n: FakeProvider(m, payloads()[n])
                        for n, (_, _, m) in MonitoringEngine.PROVIDERS.items()}
        self.factories = {n: Mock(return_value=obj) for n, obj in self.samples.items()}
        e = MonitoringEngine(factories=self.factories, clock=self.clock)
        self.addCleanup(e.close)
        return e

    def test_all_providers_and_json(self):
        e = self.make()
        s = e.poll()
        self.assertEqual(s["provider_counts"]["OK"], 7)
        self.assertEqual(s["overview"]["cpu_temperature_c"]["value"], 51.25)
        self.assertEqual(s["overview"]["disk_write_mib_s"]["value"], 0)
        json.dumps(s, allow_nan=False)
        self.samples["processes"].collect.assert_called_once_with(limit=5)

    def test_scheduled_refresh(self):
        e = self.make()
        e.poll()
        self.clock.advance(1)
        s = e.poll()
        self.assertTrue(s["providers"]["system"]["fresh"])
        self.assertFalse(s["providers"]["sensors"]["fresh"])
        self.assertFalse(s["providers"]["storage"]["fresh"])
        self.clock.advance(1)
        self.assertTrue(e.poll()["providers"]["sensors"]["fresh"])
        self.clock.advance(58)
        self.assertTrue(e.poll()["providers"]["hardware"]["fresh"])
        self.clock.advance(240)
        self.assertTrue(e.poll()["providers"]["storage"]["fresh"])
        self.assertEqual(self.samples["storage"].collect.call_count, 2)

    def test_force_inventory_does_not_resample_fast(self):
        e = self.make()
        e.poll()
        s = e.poll(refresh_inventory=True)
        self.assertTrue(s["providers"]["storage"]["fresh"])
        self.assertTrue(s["providers"]["hardware"]["fresh"])
        self.assertFalse(s["providers"]["rates"]["fresh"])

    def test_fail_isolation_and_stale_cache(self):
        e = self.make()
        e.poll()
        self.samples["system"].collect.side_effect = RuntimeError("simulated failure")
        self.clock.advance(1)
        s = e.poll()
        self.assertEqual(s["providers"]["system"]["status"], "ERROR")
        self.assertTrue(s["providers"]["system"]["stale"])
        self.assertEqual(s["providers"]["system"]["data"]["cpu"]["usage_percent"], 20)
        self.assertIsNone(s["overview"]["cpu_usage_percent"]["value"])
        self.assertEqual(s["providers"]["gpu"]["status"], "OK")
        self.assertTrue(s["providers"]["gpu"]["fresh"])

    def test_recovery_after_failure(self):
        e = self.make()
        self.factories["gpu"].side_effect = [ImportError("missing"), self.samples["gpu"]]
        self.assertEqual(e.poll()["providers"]["gpu"]["status"], "ERROR")
        self.clock.advance(1)
        self.assertEqual(e.poll()["providers"]["gpu"]["status"], "OK")

    def test_partial_storage_and_sensor(self):
        e = self.make()
        self.samples["storage"].collect.return_value["drives"][0]["collection_status"] = "PARTIAL"
        self.samples["sensors"].collect.return_value["warnings"] = ["restricted"]
        s = e.poll()
        self.assertEqual(s["providers"]["storage"]["status"], "DEGRADED")
        self.assertEqual(s["providers"]["sensors"]["status"], "DEGRADED")

    def test_storage_missing(self):
        e = self.make()
        self.samples["storage"].collect.return_value = {"provider_available": False, "drives": []}
        s = e.poll()
        self.assertEqual(s["providers"]["storage"]["status"], "UNAVAILABLE")
        self.assertIsNone(s["overview"]["storage_health"])

    def test_events_once(self):
        e = self.make()
        self.assertEqual(e.poll()["process_events"]["started_pids"], [12])
        self.assertIsNone(e.poll()["process_events"])
        self.clock.advance(1)
        self.samples["processes"].collect.return_value["started_pids"] = []
        self.assertEqual(e.poll()["process_events"]["started_pids"], [])

    def test_device_events_once(self):
        e = self.make()
        self.samples["rates"].collect.return_value["disk"]["added_devices"] = ["fake USB"]
        self.assertEqual(e.poll()["device_events"]["added_disks"], ["fake USB"])
        self.assertIsNone(e.poll()["device_events"])

    def test_detached_snapshot(self):
        e = self.make()
        s = e.poll()
        s["providers"]["system"]["data"]["cpu"]["usage_percent"] = 999
        self.assertEqual(e.poll()["overview"]["cpu_usage_percent"]["value"], 20)

    def test_reject_non_json(self):
        e = self.make()
        self.samples["gpu"].collect.return_value = [{"usage_percent": float("nan")}]
        self.assertEqual(e.poll()["providers"]["gpu"]["status"], "ERROR")

    def test_temperature_rejection_and_no_cross_cpu_guess(self):
        e = self.make()
        p = self.samples["sensors"].collect.return_value
        p["temperatures"][0]["usable"] = False
        self.assertIsNone(e.poll()["overview"]["cpu_temperature_c"]["value"])
        p["temperatures"][0]["usable"] = True
        p["temperatures"].append(dict(p["temperatures"][0], hardware_id="/cpu/1", value=48))
        self.clock.advance(2)
        self.assertIsNone(e.poll()["overview"]["cpu_temperature_c"]["value"])

    def test_cleanup_and_closed(self):
        e = self.make()
        e.poll()
        e.close()
        e.close()
        for obj in self.samples.values():
            obj.close.assert_called_once()
        with self.assertRaises(RuntimeError):
            e.poll()

    def test_thread_ownership(self):
        e = self.make()
        errors = []
        def attempt():
            try:
                e.poll()
            except RuntimeError as exc:
                errors.append(str(exc))
        t = threading.Thread(target=attempt)
        t.start()
        t.join()
        self.assertEqual(len(errors), 1)

    def test_slow_scan_stales_earlier_fast_data(self):
        e = self.make()
        def slow():
            self.clock.advance(5)
            return payloads()["storage"]
        self.samples["storage"].collect.side_effect = slow
        s = e.poll()
        self.assertTrue(s["providers"]["system"]["stale"])
        self.assertIsNone(s["overview"]["cpu_usage_percent"]["value"])
        self.assertIsNotNone(e.poll()["overview"]["cpu_usage_percent"]["value"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
