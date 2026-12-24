"""Live Phase 11 test: integrated Phase 09/10 plus optional external provider."""
import argparse
import json
import time
from pathlib import Path
from core.external_device_monitor import ExternalDeviceMonitor
from core.external_device_history import device_history
from core.monitoring_engine import MonitoringEngine
from core.storage_engine import StorageEngine, summary


def show(provider,events):
    print("\nExternal provider:",provider["status"],"| attempts:",provider["attempts"])
    if provider["error"]:
        print("  Error:",provider["error"])
    if provider["fresh"]:
        data=provider["data"]
        print("USB storage devices:",data["total_devices"])
        for d in data["devices"]:
            size=d["capacity_bytes"]
            print(f"  Disk {d['disk_number']}: {d['name']} | {size/MIB/1024:.2f} GiB" if size is not None
                  else f"  Disk {d['disk_number']}: {d['name']} | capacity N/A")
            print("    ID:",d["device_id"],"|",d["identity_quality"])
            print("    Windows reported:",d["reported_health"],"| Assessment:",d["health_assessment"])
            for v in d["volumes"]:
                print("    Volume:",v["letter"] or "(no drive letter)",v["filesystem"],"| Used:",v["used_percent"],"%")
            print("    Performance:",d["performance_status"],d["performance"])
            print("    Reliability:",d["reliability"])
            for f in d["findings"]:
                print("    "+f["severity"]+":",f["message"],f["recommendation"])
    for kind,items in events.items():
        if kind.startswith("external_"):
            print("  Event:",kind,items)


MIB=1024**2


def standalone(once,interval):
    with ExternalDeviceMonitor(interval=interval) as ext:
        completed=0
        try:
            while True:
                p,events=ext.poll()
                if p["attempted"]:
                    show(p,events)
                    completed+=1
                    if once and completed>=2:
                        break
                time.sleep(.5)
        except KeyboardInterrupt:
            print("\nStopping.")
    print("USB worker closed.")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--db",type=Path,default=Path(__file__).resolve().parent/"data"/"monitoring.db")
    parser.add_argument("--once",action="store_true",help="Wait for two completed USB scans.")
    parser.add_argument("--standalone",action="store_true",help="Test only USB provider; no DB writes.")
    parser.add_argument("--interval",type=float,default=5,help="Minimum delay between completed scans.")
    parser.add_argument("--history",action="store_true",help="Read historical USB data without polling hardware.")
    parser.add_argument("--device-id")
    parser.add_argument("--records",action="store_true",help="Include individual timestamped device records.")
    parser.add_argument("--export",type=Path,help="Write history JSON to a new file (requires --history).")
    parser.add_argument("--limit",type=int,default=100)
    args=parser.parse_args()
    if args.history:
        result=json.dumps(device_history(args.db,args.limit,args.device_id,args.records),indent=2,ensure_ascii=False)
        if args.export:
            with args.export.open("x",encoding="utf-8") as out:
                out.write(result+"\n")
            print("Exported USB history:",args.export)
        else:
            print(result)
        return
    if args.export:
        parser.error("--export requires --history")
    if args.standalone:
        standalone(args.once,args.interval)
        return
    with MonitoringEngine() as engine:
        with StorageEngine(args.db,engine.monitoring_mode,engine.is_admin,engine.VERSION) as store:
            with ExternalDeviceMonitor(interval=args.interval) as ext:
                print("Mode:",engine.monitoring_mode,"| Database:",store.path)
                completed=0
                try:
                    while True:
                        snapshot=ext.enrich(engine.poll())
                        p=snapshot["providers"]["external_devices"]
                        counts=store.submit(snapshot)
                        if p["attempted"]:
                            show(p,snapshot["device_events"] or {})
                            print("Queued:",counts)
                            completed+=1
                            if args.once and completed>=2:
                                break
                        time.sleep(1)
                except KeyboardInterrupt:
                    print("\nStopping; waiting for USB worker and flushing accepted history...")
    print("Workers and monitoring providers closed.")
    print(json.dumps(summary(args.db),indent=2))


if __name__=="__main__":
    main()
