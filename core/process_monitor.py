
import psutil
import time
from datetime import datetime, timezone


class ProcessMonitor:

    def __init__(self):
        self.logical_cores = psutil.cpu_count(logical=True) or 1

        self.previous = {}
        self.statistics = {}
        self.previous_pids = set()
        self.previous_keys = set()

        self.initialized = False

    # Convert bytes to MiB
    @staticmethod
    def to_mb(value):
        return round(value / (1024 ** 2), 2)

    # Safely convert Windows timestamps
    @staticmethod
    def safe_timestamp(timestamp):

        if timestamp is None or timestamp <= 0:
            return None

        try:
            return datetime.fromtimestamp(
                timestamp,
                tz=timezone.utc
            ).astimezone().isoformat()

        except (
            OSError,
            OverflowError,
            ValueError,
            TypeError
        ):
            return None

    # Safely retrieve process information
    @staticmethod
    def safe_read(function, *args):

        try:
            return function(*args)

        except (
            psutil.NoSuchProcess,
            psutil.AccessDenied,
            psutil.ZombieProcess,
            NotImplementedError,
            OSError
        ):
            return None

    # Calculate transfer rates in MiB/s
    @staticmethod
    def calculate_rate(current, previous, elapsed):

        if current is None or previous is None:
            return None

        if elapsed <= 0 or current < previous:
            return None

        return round(
            (current - previous) / elapsed / (1024 ** 2),
            3
        )

    # Collect and analyze running processes
    def get_processes(self):

        processes = []
        active_keys = set()
        current_pids = set()

        for process in psutil.process_iter():

            pid = process.pid

            try:

                with process.oneshot():

                    name = self.safe_read(process.name)

                    created = self.safe_read(
                        process.create_time
                    )

                    parent_pid = self.safe_read(
                        process.ppid
                    )

                    cpu_times = self.safe_read(
                        process.cpu_times
                    )

                    memory = self.safe_read(
                        process.memory_info
                    )

                    io = self.safe_read(
                        process.io_counters
                    )

                    threads = self.safe_read(
                        process.num_threads
                    )

                    status = self.safe_read(
                        process.status
                    )

            except (
                psutil.NoSuchProcess,
                psutil.AccessDenied,
                psutil.ZombieProcess,
                OSError
            ):
                continue

            current_pids.add(pid)

            now = time.monotonic()

            created_at = self.safe_timestamp(created)

            # Total CPU time consumed by the process
            cpu_total = (
                cpu_times.user + cpu_times.system
                if cpu_times is not None
                else None
            )

            # Current physical memory usage
            memory_mb = (
                self.to_mb(memory.rss)
                if memory is not None
                else None
            )

            # Cumulative I/O counters
            read_bytes = (
                io.read_bytes
                if io is not None
                else None
            )

            write_bytes = (
                io.write_bytes
                if io is not None
                else None
            )

            # PID + creation time prevents mixing
            # statistics when Windows reuses a PID
            key = (
                (pid, created)
                if created_at is not None
                else None
            )

            # Default values for unavailable metrics
            cpu_percent = None
            average_cpu = None
            peak_cpu = None

            peak_memory = None
            memory_growth = None

            read_speed = None
            write_speed = None

            if key is not None:

                active_keys.add(key)

                previous = self.previous.get(key)

                # Initialize statistics for new processes
                if key not in self.statistics:

                    self.statistics[key] = {
                        "first_memory_mb": memory_mb,
                        "peak_memory_mb": memory_mb,
                        "peak_cpu": None,
                        "cpu_seconds": 0.0,
                        "observed_seconds": 0.0
                    }

                stats = self.statistics[key]

                # Compare current and previous samples
                if previous is not None:

                    elapsed = now - previous["time"]

                    # Calculate CPU utilization
                    if (
                        elapsed > 0
                        and cpu_total is not None
                        and previous["cpu_total"] is not None
                    ):

                        cpu_difference = (
                            cpu_total
                            - previous["cpu_total"]
                        )

                        if cpu_difference >= 0:

                            cpu_percent = round(
                                cpu_difference
                                / elapsed
                                / self.logical_cores
                                * 100,
                                2
                            )

                            stats["cpu_seconds"] += (
                                cpu_difference
                            )

                            stats["observed_seconds"] += (
                                elapsed
                            )

                            # Update peak CPU usage
                            if stats["peak_cpu"] is None:

                                stats["peak_cpu"] = (
                                    cpu_percent
                                )

                            else:

                                stats["peak_cpu"] = max(
                                    stats["peak_cpu"],
                                    cpu_percent
                                )

                    # Calculate process I/O read speed
                    read_speed = self.calculate_rate(
                        read_bytes,
                        previous["read_bytes"],
                        elapsed
                    )

                    # Calculate process I/O write speed
                    write_speed = self.calculate_rate(
                        write_bytes,
                        previous["write_bytes"],
                        elapsed
                    )

                # Track memory usage and growth
                if memory_mb is not None:

                    if stats["first_memory_mb"] is None:

                        stats["first_memory_mb"] = (
                            memory_mb
                        )

                    if stats["peak_memory_mb"] is None:

                        stats["peak_memory_mb"] = (
                            memory_mb
                        )

                    else:

                        stats["peak_memory_mb"] = max(
                            stats["peak_memory_mb"],
                            memory_mb
                        )

                    memory_growth = round(
                        memory_mb
                        - stats["first_memory_mb"],
                        2
                    )

                # Calculate session average CPU usage
                if stats["observed_seconds"] > 0:

                    average_cpu = round(
                        stats["cpu_seconds"]
                        / stats["observed_seconds"]
                        / self.logical_cores
                        * 100,
                        2
                    )

                peak_cpu = stats["peak_cpu"]

                peak_memory = stats["peak_memory_mb"]

                # Save the sample for the next cycle
                self.previous[key] = {
                    "time": now,
                    "cpu_total": cpu_total,
                    "read_bytes": read_bytes,
                    "write_bytes": write_bytes
                }

            # Construct process information
            process_data = {
                "pid": pid,
                "parent_pid": parent_pid,
                "name": name or "Unknown",

                "created_at": created_at,

                "status": status,
                "threads": threads,

                "cpu_percent": cpu_percent,
                "average_cpu_percent": average_cpu,
                "peak_cpu_percent": peak_cpu,

                "memory_mb": memory_mb,
                "peak_memory_mb": peak_memory,
                "memory_growth_mb": memory_growth,

                "read_bytes": read_bytes,
                "write_bytes": write_bytes,

                "read_mib_s": read_speed,
                "write_mib_s": write_speed
            }

            processes.append(process_data)

        # Detect process lifecycle changes
        started_pids = []
        stopped_pids = []
        reused_pids = []

        if self.initialized:

            started_pids = sorted(
                current_pids - self.previous_pids
            )

            stopped_pids = sorted(
                self.previous_pids - current_pids
            )

            # Detect PID reuse using creation times
            old_identities = dict(self.previous_keys)
            new_identities = dict(active_keys)

            shared_pids = (
                old_identities.keys()
                & new_identities.keys()
            )

            reused_pids = sorted(
                pid for pid in shared_pids
                if old_identities[pid]
                != new_identities[pid]
            )

            started_pids = sorted(
                set(started_pids) | set(reused_pids)
            )

            stopped_pids = sorted(
                set(stopped_pids) | set(reused_pids)
            )

        # Update lifecycle tracking
        self.previous_pids = current_pids
        self.previous_keys = active_keys
        self.initialized = True

        # Remove cached statistics for missing processes
        for key in list(self.previous):

            if key not in active_keys:

                self.previous.pop(key, None)
                self.statistics.pop(key, None)

        return {
            "timestamp": datetime.now()
            .astimezone().isoformat(),

            "total_processes": len(current_pids),

            "started_pids": started_pids,
            "stopped_pids": stopped_pids,
            "reused_pids": reused_pids,

            "processes": processes
        }

    # Rank processes using a selected metric
    @staticmethod
    def get_top_processes(processes, metric, limit=5):

        available = [
            process
            for process in processes
            if process.get(metric) is not None
        ]

        return sorted(
            available,
            key=lambda process: process[metric],
            reverse=True
        )[:limit]

    # Generate the complete process summary
    def get_process_summary(self, limit=5):

        data = self.get_processes()

        processes = data["processes"]

        return {
            "timestamp": data["timestamp"],

            "total_processes": data["total_processes"],

            "started_pids": data["started_pids"],
            "stopped_pids": data["stopped_pids"],
            "reused_pids": data["reused_pids"],

            "top_cpu_processes": self.get_top_processes(
                processes,
                "cpu_percent",
                limit
            ),

            "top_average_cpu_processes":
                self.get_top_processes(
                    processes,
                    "average_cpu_percent",
                    limit
                ),

            "top_peak_cpu_processes":
                self.get_top_processes(
                    processes,
                    "peak_cpu_percent",
                    limit
                ),

            "top_memory_processes":
                self.get_top_processes(
                    processes,
                    "memory_mb",
                    limit
                ),

            "top_peak_memory_processes":
                self.get_top_processes(
                    processes,
                    "peak_memory_mb",
                    limit
                ),

            "top_memory_growth":
                self.get_top_processes(
                    processes,
                    "memory_growth_mb",
                    limit
                ),

            "top_io_readers": self.get_top_processes(
                processes,
                "read_mib_s",
                limit
            ),

            "top_io_writers": self.get_top_processes(
                processes,
                "write_mib_s",
                limit
            )
        }
