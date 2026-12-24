"""Live hardware smoke test; use --once for a single initialized scan."""
import argparse
import time

from core.sensor_monitor import SensorMonitor


def fmt(value):
    return "N/A" if value is None else f"{value:.2f}"


def show(data):
    print("\n" + "=" * 110)
    print(f"PC HEALTH MONITOR | SENSOR ENGINE V{data['version']}")
    print("Time:", data["timestamp"])
    print("Administrator:", data["administrator"])
    print("Monitoring mode:", data["monitoring_mode"])
    print("CPU access suspect:", data["cpu_access_suspect"])
    print("Suspect CPU IDs:", data["cpu_access_suspect_ids"])
    print(
        f"Sensors: {data['total_sensors']} | Valid: {data['valid_sensors']} | "
        f"Suspicious: {data['suspicious_sensors']} | Invalid: {data['invalid_sensors']} | "
        f"Unavailable: {data['unavailable_sensors']} | Fallback: {data['fallback_sensors']}"
    )

    print("\nPROVIDERS")
    for name, available in data["providers"].items():
        print(f"  {name}: {'AVAILABLE' if available else 'UNAVAILABLE'}")

    for category in ("temperatures", "fans", "power", "voltages", "clocks", "loads", "controls"):
        print("\n" + category.upper())
        print("-" * 110)
        if not data[category]:
            print("  No supported sensors detected.")
        for sensor in data[category]:
            print(
                f"{sensor['hardware_name'][:23]:23} | "
                f"{sensor['sensor_name'][:25]:25} | "
                f"{fmt(sensor['value']):>8} {sensor['unit']:4} | "
                f"{sensor['status']:12} | {sensor['source']}"
            )
            print(
                f"  MIN {fmt(sensor['minimum'])} | MAX {fmt(sensor['maximum'])} | "
                f"AVG {fmt(sensor['average'])} | Samples: {sensor['samples']} | "
                f"Rejected: {sensor['rejected_samples']}"
            )
            if not sensor["usable"]:
                print(f"  Raw: {sensor['raw_value']} | {sensor['reason']}")
            if sensor["fallback"]:
                print(f"  Fallback for: {sensor['fallback_for']}")

    print("\nHARDWARE CAPABILITIES")
    for name, available in data["capabilities"].items():
        print(f"  {name}: {'AVAILABLE' if available else 'UNAVAILABLE'}")

    print("\nWARNINGS")
    for warning in data["warnings"]:
        print("  " + warning)
    if not data["warnings"]:
        print("  None")

    print("\nPROVIDER ERRORS")
    for error in data["errors"]:
        print(f"  {error['source']}: {error['error']}")
    if not data["errors"]:
        print("  None")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true",
                        help="Print one initialized snapshot and quit.")
    args = parser.parse_args()
    monitor = None
    try:
        monitor = SensorMonitor()
        print("Initializing sensor counters...")
        time.sleep(1)
        while True:
            show(monitor.get_sensor_summary())
            if args.once:
                break
            time.sleep(2)
    except KeyboardInterrupt:
        print("\nMonitoring stopped by user.")
    finally:
        if monitor is not None:
            monitor.close()
            print("Hardware resources released.")


if __name__ == "__main__":
    main()
