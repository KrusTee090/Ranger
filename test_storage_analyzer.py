"""Synthetic regression cases; never touches physical disks."""
import json
import subprocess
import unittest
from unittest.mock import Mock
from types import SimpleNamespace

from core.storage_monitor import StorageMonitor

ATA = dict(name="/dev/sda", type="ata", protocol="ATA")
NVME = dict(name="/dev/nvme0", type="nvme", protocol="NVMe")

def ata_data(pending=0, crc=0, passed=True):
    return {
        "model_name": "Fixture HDD", "rotation_rate": 5400,
        "smart_status": {"passed": passed},
        "ata_smart_attributes": {"table": [
            {"id": 197, "name": "Current_Pending_Sector", "raw": {"value": pending}},
            {"id": 199, "name": "UDMA_CRC_Error_Count", "raw": {"value": crc}},
        ]},
    }


class StorageTests(unittest.TestCase):
    def norm(self, d, data, status=0, error=None):
        result = StorageMonitor.normalize(d, data, status, error)
        json.dumps(result, allow_nan=False)
        return result

    def test_ata_healthy(self):
        d = self.norm(ATA, ata_data())
        self.assertEqual(d["health_status"], "NO_ALERTS_REPORTED")
        self.assertEqual(d["metrics"]["pending_sectors"], 0)
        self.assertIsNone(d["metrics"]["reallocated_sectors"])

    def test_pending_sectors(self):
        d = self.norm(ATA, ata_data(2))
        self.assertEqual(d["health_status"], "WARNING")

    def test_crc_historical(self):
        d = self.norm(ATA, ata_data(crc=5))
        self.assertEqual(d["health_status"], "NO_ALERTS_REPORTED")
        self.assertIn("crc_errors", [f["code"] for f in d["findings"]])

    def test_smart_failed(self):
        self.assertEqual(self.norm(ATA, ata_data(passed=False), 8)["health_status"], "CRITICAL")

    def test_exit_mask_partial(self):
        d = self.norm(ATA, ata_data(), 4)
        self.assertEqual(d["health_status"], "UNKNOWN")
        self.assertEqual(d["collection_status"], "PARTIAL")
        d = self.norm(ATA, ata_data(), 4 | 8)
        self.assertEqual(d["health_status"], "CRITICAL")

    def test_no_data_is_unknown(self):
        self.assertEqual(self.norm(ATA, {}, 0)["health_status"], "UNKNOWN")
        self.assertEqual(self.norm(ATA, {}, 2)["collection_status"], "UNAVAILABLE")

    def test_ata_vendor_id_not_guessed(self):
        payload = ata_data()
        payload["ata_smart_attributes"]["table"].append(
            {"id": 5, "name": "Vendor_Specific", "raw": {"value": 999}})
        self.assertIsNone(self.norm(ATA, payload)["metrics"]["reallocated_sectors"])

    def test_nvme_units_and_spare(self):
        data = {"nvme_smart_health_information_log": {
            "critical_warning": 0, "available_spare": 100,
            "available_spare_threshold": 10, "percentage_used": 5,
            "data_units_written": 123, "temperature": 41,
        }}
        d = self.norm(NVME, data)
        self.assertEqual(d["health_status"], "NO_ALERTS_REPORTED")
        self.assertEqual(d["metrics"]["lifetime_written_bytes"], 123 * 512000)
        self.assertEqual(d["metrics"]["temperature_c"], 41)
        data["nvme_smart_health_information_log"]["available_spare"] = 9
        self.assertEqual(self.norm(NVME, data)["health_status"], "CRITICAL")

    def test_nvme_endurance_and_critical(self):
        data = {"nvme_smart_health_information_log": {
            "critical_warning": 0, "percentage_used": 103}}
        self.assertEqual(self.norm(NVME, data)["health_status"], "WARNING")
        data["nvme_smart_health_information_log"]["critical_warning"] = 2
        self.assertEqual(self.norm(NVME, data, 8)["health_status"], "CRITICAL")

    def test_runner_and_discovery(self):
        def reply(data, code):
            return SimpleNamespace(stdout=json.dumps(data), returncode=code)
        runner = Mock(side_effect=[reply({"devices": [ATA, ATA, NVME]}, 0),
                                   reply(ata_data(), 0),
                                   reply({"nvme_smart_health_information_log": {"critical_warning": 0}}, 0)])
        monitor = StorageMonitor(runner=runner)
        monitor.smartctl_path = "mock-smartctl"
        output = monitor.get_all_storage_health()
        self.assertEqual(output["total_devices"], 2)
        self.assertEqual(runner.call_args_list[0].args[0], ["mock-smartctl", "-j", "--scan-open"])
        self.assertEqual(runner.call_args_list[1].args[0], ["mock-smartctl", "-j", "-a", "-d", "ata", "/dev/sda"])
        self.assertFalse(runner.call_args.kwargs["shell"])

    def test_timeout_and_bad_json(self):
        runner = Mock(side_effect=subprocess.TimeoutExpired("fake", 1))
        monitor = StorageMonitor(runner=runner)
        monitor.smartctl_path = "mock-smartctl"
        drive = monitor.get_drive_health(ATA)
        self.assertEqual(drive["health_status"], "UNKNOWN")
        self.assertIn("timed out", drive["collection_error"])
        monitor.runner = Mock(return_value=SimpleNamespace(stdout="not json", returncode=0))
        self.assertEqual(monitor.get_drive_health(ATA)["health_status"], "UNKNOWN")

    def test_no_provider(self):
        monitor = StorageMonitor()
        monitor.smartctl_path = None
        data = monitor.get_all_storage_health()
        self.assertFalse(data["provider_available"])
        self.assertTrue(data["errors"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
