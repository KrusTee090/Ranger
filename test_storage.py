"""Live read-only storage snapshot."""
import argparse
import json
from core.storage_monitor import StorageMonitor

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--smartctl", help="Full path to trusted smartctl executable")
    args = parser.parse_args()
    monitor = StorageMonitor(args.smartctl)
    print("SMART provider:", monitor.smartctl_path or "NOT FOUND")
    data = monitor.get_all_storage_health()
    print(json.dumps(data, indent=2, ensure_ascii=False))
    print("\nSTORAGE HEALTH SUMMARY")
    for drive in data["drives"]:
        print(f"{drive['model'] or drive['device']}: {drive['health_status']} "
              f"({drive['collection_status']})")
        for finding in drive["findings"]:
            print(f"  {finding['severity']}: {finding['message']}")
            print(f"    {finding['recommendation']}")
    if not data["drives"]:
        print("No devices returned. This does not mean that no storage devices exist.")
    if data["errors"]:
        print("Discovery errors:", data["errors"])

if __name__ == "__main__":
    main()
