"""Phase 12.1: read-time rules, compact views and opt-in local inspection."""
import json
import ntpath
import re
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from core.event_log_analyzer import normalize, recurring
from core.windows_event_reader import LogReadError

CI = "Microsoft-Windows-CodeIntegrity/Operational"
CIP = "Microsoft-Windows-CodeIntegrity"
SCM = "Service Control Manager"
UPDATE = "Microsoft-Windows-WindowsUpdateClient"
FW = "Microsoft-Windows-Windows Firewall With Advanced Security"
RANK = {"PRIORITY": 0, "REVIEW": 1, "CONTEXT": 2}
RULES = {
    ("System", UPDATE.casefold(), 20): (
        "windows_update", "A Windows update installation failed",
        "Match the update and error code in Windows Update history; check whether a later retry succeeded."),
    ("System", SCM.casefold(), 7000): (
        "service", "A service failed to start",
        "Check the service name and specific failure in Event Viewer. Compare nearby timeouts for the same service."),
    ("System", SCM.casefold(), 7009): (
        "service", "Service Control Manager timed out waiting for a service",
        "Check the service name against nearby 7000 entries. Matching time alone does not identify the service."),
    ("System", "microsoft-windows-distributedcom", 10016): (
        "dcom", "DCOM permission event",
        "Often expected. Review only with matching symptoms; do not change component permissions based on this ID alone."),
    ("Application", "postgresql", 0): (
        "database", "PostgreSQL logged a message without a specific event ID",
        "Check the PostgreSQL log at the same time for severity and SQLSTATE. ID 0 does not identify a failed database."),
    ("System", FW.casefold(), 2042): (
        "firewall", "Windows Firewall configuration event",
        "Read the local description and check the Windows build. This ID alone does not establish a firewall failure."),
    (CI, CIP.casefold(), 3033): (
        "code_integrity", "A component did not meet signing requirements",
        "Review the process and affected file locally. Keep protections enabled; this record alone does not prove a crash."),
    ("Application", "application error", 1000): (
        "application", "Windows recorded an application fault",
        "Compare the app, module and exception code across reports before identifying a cause."),
}


def source(r):
    return r["channel"], r["provider"].casefold(), r["event_id"]


def assess(r):
    """Retain the native Windows severity; priority is a separate display hint."""
    item = dict(r)
    rule = RULES.get(source(r))
    if rule:
        item.update(category=rule[0], title=rule[1], next_step=rule[2])
    category = item["category"]
    priority = "REVIEW"
    if item["level"] == 1 or category in ("bugcheck", "restart") or source(item) == ("System","disk",7):
        priority = "PRIORITY"
    elif (category == "dcom" and item["level"] == 3) or (
            category in ("context","report","other") and item["level"] == 4):
        priority = "CONTEXT"
    item["review_priority"] = priority
    return item


def enhance(report):
    """No mutation of Phase 12 data. Do not merge records into inferred incidents."""
    rows = [assess(r) for r in report["records"]]
    groups = {}
    for row in rows:
        key = source(row)+(row["level"],)
        group = groups.setdefault(key, {
            k:row[k] for k in ("channel","provider","event_id","level","level_name",
                                "review_priority","category","title","next_step")})
        group["record_count"] = group.get("record_count",0)+1
        ts = row["timestamp_utc"]
        group["first_utc"] = min(group.get("first_utc",ts),ts)
        if "last_utc" not in group or ts > group["last_utc"]:
            group.update(last_utc=ts, latest_record_id=row["record_id"])
    ordered = sorted(groups.values(),key=lambda g:g["last_utc"],reverse=True)
    ordered.sort(key=lambda g:RANK[g["review_priority"]])
    return dict(report,records=rows,recurring_in_result=recurring(rows),diagnostic_groups=ordered,
                diagnostic_scope="Selected rows only. Counts are records, not incidents or confirmed causes.")


def _basename(text):
    # Only plain file names, never paths, command lines or alternate data streams.
    name = ntpath.basename(text.strip())
    if re.fullmatch(r"[\w .()+-]{1,110}\.(?:exe|dll|sys|ocx)",name,re.I):
        return name
    return None


def local_fields(row, xml):
    """Eligible named data only, after verifying the exact stored event identity."""
    if not xml:
        return {}
    actual = normalize(xml,row["channel"])
    if any(row[k]!=actual[k] for k in ("record_id","source_time","event_id","provider")):
        return {}
    fields = {}
    for element in ET.fromstring(xml).findall("./{*}EventData/{*}Data"):
        key = element.get("Name","").casefold()
        fields.setdefault(key,[]).append((element.text or "").strip())
    def one(*keys):
        values = {v for key in keys for v in fields.get(key,[]) if v}
        return values.pop() if len(values)==1 else ""
    result = {}
    key = source(row)
    if key == (CI,CIP.casefold(),3033):
        result["process"] = _basename(one("processname","processnamebuffer"))
        result["component"] = _basename(one("filename","filenamebuffer"))
    elif key == ("Application","application error",1000):
        result["application"] = _basename(one("appname","apppath"))
        if not result["application"]:
            result["application"] = _basename(one("appname")) or _basename(one("apppath"))
        result["module"] = _basename(one("modulename")) or _basename(one("modulepath"))
        value = one("exceptioncode")
        if re.fullmatch(r"(?:0x)?[0-9a-fA-F]{8}",value,re.I):
            result["exception_code"] = "0x"+value[-8:].upper()
    elif key in (("System",SCM.casefold(),7000),("System",SCM.casefold(),7009)):
        value = one("servicename","param1" if key[2]==7000 else "param2")
        if re.fullmatch(r"[\w .()+-]{1,120}",value) and not value.isdigit():
            result["service"] = value
    elif key == ("System",UPDATE.casefold(),20):
        value = one("errorcode")
        if re.fullmatch(r"0x[0-9a-fA-F]{1,8}",value,re.I):
            result["update_error"] = value
        kb = re.search(r"\bKB[0-9]{5,9}\b",one("updatetitle"),re.I)
        if kb:
            result["update"] = kb[0].upper()
    return {k:v for k,v in result.items() if v}


def inspect_local(reader, rows):
    """Separate output for the local console; never merged into reports."""
    eligible = {(CI,CIP.casefold(),3033), ("Application","application error",1000),
                ("System",SCM.casefold(),7000), ("System",SCM.casefold(),7009),
                ("System",UPDATE.casefold(),20)}
    out = []
    for r in rows:
        if source(r) not in eligible:
            continue
        try:
            fields = local_fields(r,reader.lookup(r["channel"],r["record_id"]))
        except (LogReadError, OSError, ValueError, OverflowError):
            fields = {}
        out.append((r["channel"],r["record_id"],fields))
        if len(out) == 20:
            break
    return out


def save_report(report, destination, automatic=False, now=None):
    """Explicit path: never overwrite. Auto: retry exclusive creation on collision."""
    dest = Path(destination)
    if automatic:
        dest.mkdir(parents=True,exist_ok=True)
        stamp = (now or datetime.now().astimezone()).strftime("%Y%m%d_%H%M%S")
        stem = f"windows_event_report_{stamp}"
    elif dest.suffix.lower() != ".json":
        raise ValueError("Choose a .json file.")
    data = json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2)+"\n"
    for i in range(1000):
        suffix = "" if not i else f"_{i:02d}"
        path = dest/f"{stem}{suffix}.json" if automatic else dest
        try:
            stream = path.open("x", encoding="utf-8")
        except FileExistsError:
            if automatic:
                continue
            raise
        with stream:
            stream.write(data)
        return path
    raise FileExistsError("Could not allocate a unique export name. Retry in another second.")
