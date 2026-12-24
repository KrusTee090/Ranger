
import psutil
import platform
from datetime import datetime


class SystemMonitor:

    def __init__(self):
        # Initialize CPU measurement
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None, percpu=True)

    @staticmethod
    def to_gb(value):
        return round(value / (1024 ** 3), 2)

    # CPU Monitoring
    def get_cpu_info(self):
        frequency = psutil.cpu_freq()

        return {
            "usage_percent": psutil.cpu_percent(interval=None),
            "physical_cores": psutil.cpu_count(logical=False),
            "logical_cores": psutil.cpu_count(logical=True),
            "frequency_mhz": frequency.current if frequency else None,
            "per_core_usage": psutil.cpu_percent(
                interval=None, percpu=True
            )
        }

    # RAM Monitoring
    def get_memory_info(self):
        memory = psutil.virtual_memory()

        return {
            "total_gb": self.to_gb(memory.total),
            "used_gb": self.to_gb(memory.used),
            "available_gb": self.to_gb(memory.available),
            "usage_percent": memory.percent
        }

    # Swap Monitoring
    def get_swap_info(self):
        swap = psutil.swap_memory()

        return {
            "total_gb": self.to_gb(swap.total),
            "used_gb": self.to_gb(swap.used),
            "free_gb": self.to_gb(swap.free),
            "usage_percent": swap.percent
        }

    # Disk Monitoring
    def get_disk_info(self):
        disks = []

        for partition in psutil.disk_partitions(all=False):
            try:
                usage = psutil.disk_usage(partition.mountpoint)

                disks.append({
                    "device": partition.device,
                    "mountpoint": partition.mountpoint,
                    "filesystem": partition.fstype,
                    "total_gb": self.to_gb(usage.total),
                    "used_gb": self.to_gb(usage.used),
                    "free_gb": self.to_gb(usage.free),
                    "usage_percent": usage.percent
                })

            except OSError:
                continue

        return disks

    # Disk I/O Monitoring
    def get_disk_io(self):
        disk_io = psutil.disk_io_counters()

        if disk_io is None:
            return None

        return {
            "read_count": disk_io.read_count,
            "write_count": disk_io.write_count,
            "read_bytes": disk_io.read_bytes,
            "write_bytes": disk_io.write_bytes
        }

    # Network Monitoring
    def get_network_info(self):
        network = psutil.net_io_counters()

        if network is None:
            return None

        return {
            "bytes_sent": network.bytes_sent,
            "bytes_received": network.bytes_recv,
            "packets_sent": network.packets_sent,
            "packets_received": network.packets_recv
        }

    # System Information
    def get_system_info(self):
        return {
            "hostname": platform.node(),
            "operating_system": platform.system(),
            "os_version": platform.version(),
            "architecture": platform.machine(),
            "processor": platform.processor(),
            "boot_time": datetime.fromtimestamp(
                psutil.boot_time()
            ).isoformat()
        }

    # Collect All Information
    def get_all_metrics(self):
        return {
            "timestamp": datetime.now().astimezone().isoformat(),
            "cpu": self.get_cpu_info(),
            "memory": self.get_memory_info(),
            "swap": self.get_swap_info(),
            "disks": self.get_disk_info(),
            "disk_io": self.get_disk_io(),
            "network": self.get_network_info(),
            "system": self.get_system_info()
        }
