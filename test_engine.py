"""Live unified snapshot/continuous test. No changes to main.py."""
import argparse
import json
import time
from pathlib import Path

from core.monitoring_engine import MonitoringEngine


def show(snapshot):
    print("\n" + "=" * 78)
    print(f"UNIFIED ENGINE {snapshot['engine_version']} | Snapshot {snapshot['sequence']}")
    print("Time:", snapshot["timestamp"], "| Mode:", snapshot["monitoring_mode"])
    print("Administrator:", snapshot["administrator"])
    print(f"Collection time: {snapshot['collection_duration_seconds']:.3f}s")
    for name, provider in snapshot["providers"].items():
        mode = "refresh" if provider["fresh"] else "cached"
        if provider["stale"]:
            mode = "STALE"
        if provider["error"]:
            mode = "failed"
        age = provider["age_seconds"]
        age_text = "N/A" if age is None else f"{age:.2f}s"
        print(f"{name:12} | {provider['status']:14} | {mode:8} | age {age_text}")
        if provider["error"]:
            print("  Error:", provider["error"])
        data = provider["data"]
        if isinstance(data, dict):
            for err in data.get("errors", []):
                print("  Provider message:", err)
            if name == "sensors":
                for warning in data.get("warnings", []):
                    print("  Warning:", warning)
    print("\nOVERVIEW")
    for name, value in snapshot["overview"].items():
        if isinstance(value, dict):
            reading = value["value"]
            print(f"{name:25}: " + ("N/A" if reading is None else
                  f"{reading} {value['unit']} ({value['source']})"))
        elif name == "gpus" and value:
            for gpu in value:
                print("GPU:", gpu.get("name"), "| Load:", gpu.get("usage_percent"),
                      "% | Temperature:", gpu.get("temperature_c"), "°C")
        elif name == "storage_health" and value:
            for drive in value:
                print("Drive:", drive["model"] or drive["device"], "|", drive["health_status"],
                      "|", drive["collection_status"])
        elif value is None:
            print(f"{name}: N/A")
    print("New process events:", snapshot["process_events"])
    print("New device events:", snapshot["device_events"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true",
                        help="Collect a baseline and one follow-up snapshot.")
    parser.add_argument("--json", action="store_true", help="Print complete JSON snapshot.")
    parser.add_argument("--save", type=Path, help="Write the latest full snapshot to this file.")
    args = parser.parse_args()

    engine = MonitoringEngine()
    try:
        print("Initializing providers; first collection may take several seconds...")
        baseline = engine.poll()
        if not args.once:
            show(baseline)
        time.sleep(2)
        while True:
            snapshot = engine.poll()
            if args.json:
                print(json.dumps(snapshot, ensure_ascii=False, indent=2, allow_nan=False))
            else:
                show(snapshot)
            if args.save:
                args.save.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2,
                                                allow_nan=False), encoding="utf-8")
            if args.once:
                break
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nMonitoring stopped.")
    finally:
        engine.close()
        print("Engine closed.")
        for error in engine.cleanup_errors:
            print("Cleanup warning:", error)
        if not engine.cleanup_errors:
            print("Provider cleanup completed.")


if __name__ == "__main__":
    main()
