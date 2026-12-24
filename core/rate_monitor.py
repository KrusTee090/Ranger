
import psutil
import time
from datetime import datetime


class RateMonitor:

    def __init__(self):

        self.previous = self.collect_counters()

    @staticmethod
    def collect_counters():

        return {
            "time": time.monotonic(),

            "disk": psutil.disk_io_counters(
                perdisk=True
            ) or {},

            "network": psutil.net_io_counters(
                pernic=True
            ) or {}
        }

    @staticmethod
    def calculate_rate(current, previous, elapsed):

        if elapsed <= 0 or current < previous:
            return None

        return round(
            (current - previous) / elapsed / (1024 ** 2),
            3
        )

    @staticmethod
    def total_rate(devices, metric):

        values = [
            device[metric]
            for device in devices.values()
            if device[metric] is not None
        ]

        return round(sum(values), 3) if values else None

    def get_rates(self):

        current = self.collect_counters()

        elapsed = (
            current["time"] - self.previous["time"]
        )

        disk_rates = {}
        network_rates = {}

        # Calculate individual disk speeds
        for name, counters in current["disk"].items():

            old = self.previous["disk"].get(name)

            disk_rates[name] = {

                "read_mib_s": self.calculate_rate(
                    counters.read_bytes,
                    old.read_bytes,
                    elapsed
                ) if old else None,

                "write_mib_s": self.calculate_rate(
                    counters.write_bytes,
                    old.write_bytes,
                    elapsed
                ) if old else None
            }

        # Calculate individual network adapter speeds
        for name, counters in current["network"].items():

            old = self.previous["network"].get(name)

            network_rates[name] = {

                "upload_mib_s": self.calculate_rate(
                    counters.bytes_sent,
                    old.bytes_sent,
                    elapsed
                ) if old else None,

                "download_mib_s": self.calculate_rate(
                    counters.bytes_recv,
                    old.bytes_recv,
                    elapsed
                ) if old else None
            }

        # Detect newly observed and removed devices
        added_disks = sorted(
            current["disk"].keys()
            - self.previous["disk"].keys()
        )

        removed_disks = sorted(
            self.previous["disk"].keys()
            - current["disk"].keys()
        )

        added_adapters = sorted(
            current["network"].keys()
            - self.previous["network"].keys()
        )

        removed_adapters = sorted(
            self.previous["network"].keys()
            - current["network"].keys()
        )

        self.previous = current

        return {
            "timestamp": datetime.now().astimezone().isoformat(),
            "sample_interval_seconds": round(elapsed, 3),

            "disk": {

                "total_read_mib_s": self.total_rate(
                    disk_rates, "read_mib_s"
                ),

                "total_write_mib_s": self.total_rate(
                    disk_rates, "write_mib_s"
                ),

                "devices": disk_rates,
                "added_devices": added_disks,
                "removed_devices": removed_disks
            },

            "network": {

                "total_upload_mib_s": self.total_rate(
                    network_rates, "upload_mib_s"
                ),

                "total_download_mib_s": self.total_rate(
                    network_rates, "download_mib_s"
                ),

                "adapters": network_rates,
                "added_adapters": added_adapters,
                "removed_adapters": removed_adapters
            }
        }
