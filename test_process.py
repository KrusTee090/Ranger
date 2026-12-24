
from core.process_monitor import ProcessMonitor
import time


# Safely format numerical values
def format_value(value, decimals=2, signed=False):

    if value is None:
        return "N/A"

    if signed:
        return f"{value:+.{decimals}f}"

    return f"{value:.{decimals}f}"


monitor = ProcessMonitor()

# Establish the initial measurements
monitor.get_process_summary()

print("=" * 85)
print("ADVANCED PROCESS MONITOR V2.1")
print("=" * 85)
print("Monitoring started.")
print("Press Ctrl+C to stop.")


try:

    while True:

        time.sleep(1)

        data = monitor.get_process_summary(limit=5)

        print("\n" + "=" * 85)
        print("TIME:", data["timestamp"])
        print("TOTAL PROCESSES:", data["total_processes"])

        # Current CPU utilization
        print("\nTOP CPU PROCESSES")
        print("-" * 85)

        for process in data["top_cpu_processes"]:

            cpu = format_value(
                process["cpu_percent"]
            )

            average = format_value(
                process["average_cpu_percent"]
            )

            peak = format_value(
                process["peak_cpu_percent"]
            )

            print(
                f'{process["name"]:25} '
                f'PID: {process["pid"]:6} | '
                f'CPU: {cpu:>7}% | '
                f'AVG: {average:>7}% | '
                f'PEAK: {peak:>7}%'
            )

        # Current memory utilization
        print("\nTOP MEMORY PROCESSES")
        print("-" * 85)

        for process in data["top_memory_processes"]:

            memory = format_value(
                process["memory_mb"]
            )

            peak_memory = format_value(
                process["peak_memory_mb"]
            )

            growth = format_value(
                process["memory_growth_mb"],
                signed=True
            )

            print(
                f'{process["name"]:25} '
                f'RAM: {memory:>10} MiB | '
                f'PEAK: {peak_memory:>10} MiB | '
                f'GROWTH: {growth:>10} MiB'
            )

        # Memory growth
        print("\nTOP MEMORY GROWTH")
        print("-" * 85)

        for process in data["top_memory_growth"]:

            growth = format_value(
                process["memory_growth_mb"],
                signed=True
            )

            print(
                f'{process["name"]:25} '
                f'Growth: {growth:>10} MiB'
            )

        # Process I/O read activity
        print("\nTOP I/O READERS")
        print("-" * 85)

        for process in data["top_io_readers"]:

            speed = format_value(
                process["read_mib_s"],
                decimals=3
            )

            print(
                f'{process["name"]:25} '
                f'Read: {speed:>10} MiB/s'
            )

        # Process I/O write activity
        print("\nTOP I/O WRITERS")
        print("-" * 85)

        for process in data["top_io_writers"]:

            speed = format_value(
                process["write_mib_s"],
                decimals=3
            )

            print(
                f'{process["name"]:25} '
                f'Write: {speed:>10} MiB/s'
            )

        # Process lifecycle events
        print("\nPROCESS LIFECYCLE")
        print("-" * 85)

        print(
            "Newly detected PIDs:",
            data["started_pids"]
        )

        print(
            "Disappeared PIDs:",
            data["stopped_pids"]
        )

        print(
            "Reused PIDs:",
            data["reused_pids"]
        )

except KeyboardInterrupt:

    print("\n" + "=" * 85)
    print("Monitoring stopped successfully.")
    print("=" * 85)
