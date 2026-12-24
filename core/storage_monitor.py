"""Read-only smartctl adapter for the PC Health Monitor."""
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from core.storage_analyzer import StorageAnalyzer, integer


def obj(value):
    return value if isinstance(value, dict) else {}


def number(value):
    return value if type(value) in (int, float) and -273.15 <= value <= 1000 else None


# Only interpret familiar ATA attribute names as sector/error counters.
# IDs alone are vendor-specific, especially on SSDs.
ATA_FIELDS = {
    5: ("Reallocated_Sector_Ct", "reallocated_sectors"),
    197: ("Current_Pending_Sector", "pending_sectors"),
    198: ("Offline_Uncorrectable", "uncorrectable_sectors"),
    199: ("UDMA_CRC_Error_Count", "interface_crc_errors"),
}


class StorageMonitor:
    VERSION = "1.0"

    def __init__(self, smartctl_path=None, timeout=25, runner=None):
        self.timeout = timeout
        self.runner = runner or subprocess.run
        self.smartctl_path = self.find_smartctl(smartctl_path)

    @staticmethod
    def find_smartctl(explicit=None):
        if explicit:
            path = Path(explicit).expanduser().resolve()
            return str(path) if path.is_file() else None
        root = Path(__file__).resolve().parent.parent / "libs" / "Smartmontools"
        for directory in (root, root / "bin"):
            for name in ("smartctl.exe", "smartctl"):
                path = directory / name
                if path.is_file():
                    return str(path)
        return shutil.which("smartctl") or shutil.which("smartctl.exe")

    def run_json(self, args):
        if not self.smartctl_path:
            return {}, None, "smartctl executable not found."
        try:
            result = self.runner(
                [self.smartctl_path, *args],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=self.timeout, check=False, shell=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            code = result.returncode
            if not 0 <= code <= 255:
                return {}, None, f"smartctl terminated with unexpected status {code}."
            data = json.loads(result.stdout)
            if not isinstance(data, dict):
                return {}, code, "Unexpected SMART JSON format."
            return data, code, None
        except subprocess.TimeoutExpired:
            return {}, None, "smartctl query timed out."
        except (OSError, ValueError) as error:
            return {}, None, f"smartctl query failed: {type(error).__name__}"

    def scan_devices(self):
        data, status, error = self.run_json(["-j", "--scan-open"])
        errors = [error] if error else []
        if status:
            errors.append(f"Device scan exited with status {status}; discovery may be incomplete.")
        devices, seen = [], set()
        rows = data.get("devices", [])
        for row in rows if isinstance(rows, list) else []:
            row = obj(row)
            name, kind = row.get("name"), row.get("type")
            # Accept only arguments supplied by discovery, never shell input.
            if not isinstance(name, str) or not name or name.startswith("-") or "\x00" in name:
                continue
            if not isinstance(kind, str) or not kind or kind.startswith("-") or "\x00" in kind:
                continue
            key = (name, kind)
            if key not in seen:
                devices.append({"name": name, "type": kind, "protocol": row.get("protocol")})
                seen.add(key)
        return devices, errors

    @staticmethod
    def normalize(device, data, exit_status, error=None):
        data = obj(data)
        info = obj(data.get("device"))
        protocol = str(info.get("protocol") or device.get("protocol") or "UNKNOWN").upper()
        nvme = obj(data.get("nvme_smart_health_information_log"))
        if nvme:
            protocol = "NVME"
        ata = obj(data.get("ata_smart_attributes"))
        if ata and protocol == "UNKNOWN":
            protocol = "ATA"

        passed = obj(data.get("smart_status")).get("passed")
        passed = passed if type(passed) is bool else None
        capacity = integer(obj(data.get("user_capacity")).get("bytes"))
        temp = number(obj(data.get("temperature")).get("current"))
        if temp is None:
            temp = number(nvme.get("temperature"))
        hours = integer(obj(data.get("power_on_time")).get("hours"))
        if hours is None:
            hours = integer(nvme.get("power_on_hours"))
        cycles = integer(data.get("power_cycle_count"))
        if cycles is None:
            cycles = integer(nvme.get("power_cycles"))
        rotation = integer(data.get("rotation_rate"))

        m = dict(temperature_c=temp, power_on_hours=hours, power_cycles=cycles,
                 reallocated_sectors=None, pending_sectors=None, uncorrectable_sectors=None,
                 interface_crc_errors=None, nvme_critical_warning=None,
                 available_spare_percent=None, spare_threshold_percent=None, percentage_used=None,
                 media_errors=None, unsafe_shutdowns=None, error_log_entries=None,
                 lifetime_read_bytes=None, lifetime_written_bytes=None)
        table = ata.get("table", [])
        for attr in table if isinstance(table, list) else []:
            attr = obj(attr)
            mapping = ATA_FIELDS.get(integer(attr.get("id")))
            if mapping and attr.get("name") == mapping[0]:
                m[mapping[1]] = integer(obj(attr.get("raw")).get("value"))

        if nvme:
            for key, name in (
                ("critical_warning", "nvme_critical_warning"),
                ("available_spare", "available_spare_percent"),
                ("available_spare_threshold", "spare_threshold_percent"),
                ("percentage_used", "percentage_used"),
                ("media_errors", "media_errors"),
                ("unsafe_shutdowns", "unsafe_shutdowns"),
                ("num_err_log_entries", "error_log_entries"),
            ):
                m[name] = integer(nvme.get(key))
            # NVMe data units = thousands of 512-byte units.
            for key, name in (("data_units_read", "lifetime_read_bytes"),
                              ("data_units_written", "lifetime_written_bytes")):
                count = integer(nvme.get(key))
                if count is not None:
                    m[name] = count * 512000

        has_health_evidence = passed is not None or any(
            m[k] is not None for k in ("nvme_critical_warning", "reallocated_sectors",
                                     "pending_sectors", "uncorrectable_sectors",
                                     "percentage_used", "media_errors"))
        if error or exit_status is None or exit_status & 7:
            collection_status = "PARTIAL" if has_health_evidence else "UNAVAILABLE"
        elif has_health_evidence:
            collection_status = "COMPLETE"
        else:
            collection_status = "UNAVAILABLE"

        drive = dict(device=device["name"], device_type=device.get("type"),
                     protocol=protocol,
                     model=data.get("model_name") or data.get("model_number") or data.get("product"),
                     firmware=data.get("firmware_version") or data.get("revision"),
                     capacity_bytes=capacity,
                     capacity_gib=round(capacity / 1024**3, 2) if capacity is not None else None,
                     media_type="SSD" if protocol == "NVME" or rotation == 0 else
                                "HDD" if rotation is not None and rotation > 0 else "UNKNOWN",
                     smart_passed=passed, exit_status=exit_status,
                     collection_status=collection_status, collection_error=error,
                     metrics=m)
        drive.update(StorageAnalyzer.analyze(drive))
        return drive

    def get_drive_health(self, device):
        data, code, error = self.run_json(["-j", "-a", "-d", device["type"], device["name"]])
        return self.normalize(device, data, code, error)

    def get_all_storage_health(self):
        devices, errors = self.scan_devices()
        drives = [self.get_drive_health(device) for device in devices]
        return {
            "version": self.VERSION, "timestamp": datetime.now().astimezone().isoformat(),
            "provider": "smartctl", "provider_available": self.smartctl_path is not None,
            "total_devices": len(drives), "drives": drives, "errors": errors,
        }
