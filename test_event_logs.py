"""Phase 12.1 runner. Defaults to read-only preview; no automatic elevation."""
import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path
from core.event_diagnostics import enhance, inspect_local, save_report
from core.windows_event_reader import WindowsEventReader, CHANNELS, DEFAULT_CHANNELS
from core.event_log_store import scan, history, usb_context

DATA=Path(__file__).resolve().parent/"data"


def display(report,show,grouped=False):
    for r in report.get("channels",[]):
        print(" | ".join(f"{k}: {v}" for k,v in r.items()))
        if r.get("cursor_reset"):
            print("  Cursor missing or changed: resumed from recent tail. A history gap is possible.")
    if "integrity" in report:
        print("Phase 12 integrity:",report["integrity"],"| total stored:",report["stored_total"])
    if "usb_context" in report:
        print(report["usb_context"])
    print("Records in this result:",len(report["records"]))
    if grouped:
        print(report["diagnostic_scope"])
        for g in report["diagnostic_groups"][:show]:
            print(f"\n[{g['review_priority']}] {g['channel']} | {g['provider']} | ID {g['event_id']} "
                  f"| {g['level_name']} | {g['record_count']} record(s)")
            print(" ",g["title"])
            print("  Latest:",g["last_utc"],"| record",g["latest_record_id"])
            print("  Next:",g["next_step"])
        return
    for group in report["recurring_in_result"][:5]:
        print(f"  Repeated in this result: {group['channel']} / {group['provider']} / "
              f"ID {group['event_id']}: {group['count']} records")
    for r in report["records"][:show]:
        print(f"\n{r['timestamp_utc']} | {r['channel']} | {r['provider']} | ID {r['event_id']} "
              f"| record {r['record_id']} | {r['level_name']}")
        print(" ",r["category"],"-",r["title"])
        print("  Next:",r["next_step"])
        if r["evidence"]:
            print("  Evidence:",r["evidence"])
        for hit in r.get("nearby_usb_observations",[]):
            print("  Nearby observation:",hit["kind"],f"({hit['offset_seconds']:+.1f}s)")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--preview",action="store_true",help="Read newest events; no database changes (default)")
    mode.add_argument("--sync",action="store_true",help="Save one page per channel and update bookmarks")
    mode.add_argument("--watch",action="store_true",help="Repeat sync until Ctrl+C")
    mode.add_argument("--history",action="store_true",help="Read saved events without querying Windows")
    parser.add_argument("--optional",action="store_true",help="Include CodeIntegrity and DriverFrameworks operational logs")
    parser.add_argument("--channel",choices=CHANNELS)
    parser.add_argument("--event-id",type=int,help="History filter")
    parser.add_argument("--provider",help="Exact provider name, history only")
    parser.add_argument("--db",type=Path,default=DATA/"windows_events.db")
    parser.add_argument("--limit",type=int,default=200,help="1-1000 per channel for live; total for history")
    parser.add_argument("--show",type=int,default=8,help="Maximum records to print")
    parser.add_argument("--interval",type=int,default=30,help="Seconds between watch cycles (minimum 5)")
    parser.add_argument("--usb",action="store_true",help="Read Phase 11 nearby observations")
    parser.add_argument("--monitor-db",type=Path,default=DATA/"monitoring.db")
    parser.add_argument("--window",type=int,default=120,help="USB time window in seconds either side (1-600)")
    parser.add_argument("--grouped",action="store_true",help="Prioritized groups instead of individual rows")
    parser.add_argument("--details",action="store_true",help="Locally re-read up to 20 selected Windows records; console only")
    parser.add_argument("--export",nargs="?",const="AUTO",metavar="PATH.json",help="Use a new filename or omit PATH to auto-name")
    a=parser.parse_args(argv)
    if not 1<=a.limit<=1000 or not 0<=a.show<=1000 or a.interval<5 or not 1<=a.window<=600:
        parser.error("Check --limit, --show, --interval and --window.")
    if not a.history and (a.event_id is not None or a.provider):
        parser.error("Use --history with --event-id or --provider.")
    if a.optional and (a.history or a.channel):
        parser.error("--optional is for live scans without --channel.")
    if a.export is not None and a.watch:
        parser.error("Use --export with a single scan or history, outside --watch.")
    auto = a.export == "AUTO"
    dest = a.db.parent if auto else Path(a.export) if a.export is not None else None
    if a.db.resolve()==a.monitor_db.resolve():
        parser.error("The Phase 12 and monitoring databases must be separate.")
    if dest and not auto:
        if dest.suffix.lower()!=".json":
            parser.error("Export needs a .json filename, or use --export alone.")
        if dest.resolve() in (a.db.resolve(),a.monitor_db.resolve()):
            parser.error("Export cannot target a database.")
        if dest.exists():
            parser.error("Report already exists. Use --export alone for automatic naming.")
    if a.details and (a.watch or a.grouped):
        parser.error("Use --details on individual rows, without --grouped or --watch.")
    channels=(a.channel,) if a.channel else CHANNELS if a.optional else DEFAULT_CHANNELS
    reader=None if a.history and not a.details else WindowsEventReader()
    target=a.db if a.sync or a.watch else None
    if target or a.history:
        print("Event database:",a.db)
    else:
        print("PREVIEW: no database writes.")
    while True:
        if a.history:
            result=history(a.db,a.limit,a.channel,a.event_id,a.provider)
        else:
            result=scan(reader,target,channels,a.limit)
        if a.usb:
            try:
                usb_context(result,a.monitor_db,a.window)
            except (sqlite3.Error,ValueError) as exc:
                result["usb_context"]=f"Unavailable: {exc}. Check --monitor-db."
        result=enhance(result)
        display(result,a.show,a.grouped)
        if a.details:
            print("Local-only details (not saved or exported):")
            for channel,rid,fields in inspect_local(reader,result["records"][:a.show]):
                print(channel,rid,fields or "Unavailable, changed or unsupported fields.")
        if dest is not None:
            print("Exported:",save_report(result,dest,automatic=auto))
        if not a.watch:
            return int(any(r["status"]!="OK" for r in result.get("channels",[]))
                       or result.get("integrity","ok")!="ok"
                       or result.get("usb_context","").startswith("Unavailable:"))
        print(f"Waiting {a.interval}s. Ctrl+C to stop.",flush=True)
        time.sleep(a.interval)


if __name__=="__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nStopped. Completed channel transactions are retained.")
    except (OSError,sqlite3.Error,RuntimeError,ValueError) as exc:
        print("Could not complete:",exc,file=sys.stderr)
        sys.exit(1)
