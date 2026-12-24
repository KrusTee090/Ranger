"""Read Phase 11 history from the existing Phase 10 database, without migration."""
import json
import math
from core.storage_engine import connect, iso


def device_history(path, limit=500, device_id=None, include_records=False):
    """Summarize the most recent N USB provider snapshots and N USB event rows.

    No guessed cross-device joins. Aggregates are sample-weighted descriptive
    observations, not benchmark results. Reads are bounded and read-only.
    """
    if type(limit) is not int or not 1 <= limit <= 10000:
        raise ValueError("limit must be between 1 and 10000")
    conn=connect(path,readonly=True)
    devices={}
    events=[]
    records=[]
    try:
        # One read transaction provides a consistent view while the writer runs.
        conn.execute("BEGIN")
        rows=conn.execute("""SELECT session_id,collected_at,payload FROM samples
            WHERE provider='external_devices' ORDER BY collected_at DESC,sequence DESC LIMIT ?""",(limit,)).fetchall()
        for sid,ts,payload in reversed(rows):
            for device in json.loads(payload).get("devices",[]):
                key=device["device_id"]
                if device_id and key!=device_id:
                    continue
                if include_records:
                    records.append({"timestamp":iso(ts),"session_id":sid,"device":device})
                d=devices.setdefault(key,{"device_id":key,"identity_quality":device["identity_quality"],
                    "name":device["name"],"first_observed":iso(ts),"last_observed":iso(ts),
                    "sample_count":0,"sessions":set(),"performance":{},"latest_assessment":None,
                    "latest_findings":[]})
                d["sample_count"]+=1
                d["sessions"].add(sid)
                d["last_observed"]=iso(ts)
                d["latest_assessment"]=device["health_assessment"]
                d["latest_findings"]=device["findings"]
                for metric,value in device["performance"].items():
                    if type(value) in (float,int) and math.isfinite(value):
                        p=d["performance"].setdefault(metric,{"samples":0,"total":0.0,"peak":0.0})
                        p["samples"]+=1
                        p["total"]+=value
                        p["peak"]=max(p["peak"],value)
        for d in devices.values():
            d["sessions"]=len(d["sessions"])
            for p in d["performance"].values():
                p["average"]=round(p.pop("total")/p["samples"],3)
        for ts,sid,kind,detail in conn.execute("""SELECT occurred_at,session_id,kind,detail FROM events
            WHERE kind GLOB 'external_*' ORDER BY occurred_at DESC,id DESC LIMIT ?""",(limit,)):
            items=json.loads(detail)
            if device_id:
                items=[i for i in items if i.get("device_id")==device_id]
            if items:
                events.append({"timestamp":iso(ts),"session_id":sid,"kind":kind,"details":items})
        result={"scope":"latest USB provider snapshots and event rows (independent limits)",
                "limit":limit,"provider_snapshots_examined":len(rows),
                "devices":list(devices.values()),"events":events}
        if include_records:
            result["records"]=records
        return result
    finally:
        conn.close()
