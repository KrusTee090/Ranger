"""Live Phase 10 verification. Leaves all existing collectors unchanged."""
import argparse
import json
import time
from pathlib import Path
from core.monitoring_engine import MonitoringEngine
from core.storage_engine import StorageEngine, summary, export_metrics, epoch


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--db", type=Path, default=Path(__file__).resolve().parent/"data"/"monitoring.db")
    p.add_argument("--once", action="store_true", help="Run about 7 seconds after baseline")
    p.add_argument("--interval", type=float, default=5)
    p.add_argument("--summary", action="store_true")
    p.add_argument("--export", type=Path)
    p.add_argument("--hourly", action="store_true")
    p.add_argument("--metric")
    p.add_argument("--start", help="ISO timestamp with timezone, inclusive")
    p.add_argument("--end", help="ISO timestamp with timezone, exclusive")
    args = p.parse_args()
    if args.export:
        fmt = args.export.suffix.lower().lstrip(".")
        count = export_metrics(args.db, args.export, fmt, args.metric,
                               epoch(args.start) if args.start else None,
                               epoch(args.end) if args.end else None, args.hourly)
        print(f"Exported {count} rows to {args.export}")
        return
    if not args.summary:
        with MonitoringEngine() as engine:
            with StorageEngine(args.db, engine.monitoring_mode, engine.is_admin,
                               engine.VERSION, sample_interval=args.interval) as store:
                print("Database:", store.path)
                print("Session:", store.session_id, "| Mode:", engine.monitoring_mode)
                try:
                    end = None
                    while True:
                        snapshot = engine.poll()
                        counts = store.submit(snapshot)
                        print("Snapshot", snapshot["sequence"], "| queued:", counts)
                        if args.once:
                            if end is None:
                                end = time.monotonic() + max(7, args.interval+2)
                            elif time.monotonic() >= end:
                                break
                        time.sleep(1)
                except KeyboardInterrupt:
                    print("\nStopping; flushing accepted history...")
        print("Database writer closed; providers closed.")
    print(json.dumps(summary(args.db), indent=2))


if __name__ == "__main__":
    main()
